"""Daily workflow services. No UI or network work happens at import time."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path
import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .db import Database


SCHEMA = """
CREATE TABLE IF NOT EXISTS task_preferences (
    task_id TEXT PRIMARY KEY, estimate INTEGER NOT NULL DEFAULT 0,
    repeat TEXT NOT NULL DEFAULT '', next_id TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS habits (
    id TEXT PRIMARY KEY, project_id TEXT NOT NULL, title TEXT NOT NULL,
    cadence TEXT NOT NULL DEFAULT 'daily', created_on TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS habit_checks (
    habit_id TEXT NOT NULL, day TEXT NOT NULL, PRIMARY KEY(habit_id, day)
);
CREATE TABLE IF NOT EXISTS checklist_links (
    note_id TEXT NOT NULL, line_no INTEGER NOT NULL, task_id TEXT NOT NULL,
    PRIMARY KEY(note_id, line_no)
);
CREATE TABLE IF NOT EXISTS imported_files (
    project_id TEXT NOT NULL, source_path TEXT NOT NULL, note_id TEXT NOT NULL,
    PRIMARY KEY(project_id, source_path)
);
"""


def has_explicit_priority(text: str) -> bool:
    return bool(re.search(r'(?<!\S)!(low|medium|high|urgent)\b', text or '', re.I))


def parse_quick_add(text: str, today: date | None = None) -> dict:
    """Small, deterministic grammar; no remote NLP or ambiguous date guessing."""
    today = today or date.today()
    tags = re.findall(r'(?<!\S)#([\w/-]+)', text)
    text = re.sub(r'(?<!\S)#[\w/-]+', '', text)
    priority = 'medium'
    m = re.search(r'(?<!\S)!(low|medium|high|urgent)\b', text, re.I)
    if m:
        priority = m[1].lower()
        text = text[:m.start()] + text[m.end():]
    due = ''
    pattern = r'(?<!\S)(today|tomorrow|next (?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)|\d{4}-\d{2}-\d{2})(?!\S)'
    m = re.search(pattern, text, re.I)
    if m:
        token = m[1].lower()
        if token in ('today', 'tomorrow'):
            target = today + timedelta(days=int(token == 'tomorrow'))
        elif token.startswith('next '):
            weekday = ['monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday'].index(token[5:])
            target = today + timedelta(days=(weekday - today.weekday()) % 7 or 7)
        else:
            target = date.fromisoformat(token)
        due = target.isoformat()
        text = text[:m.start()] + text[m.end():]
    title = ' '.join(text.split())
    if not title:
        raise ValueError('Enter a task title.')
    return dict(title=title, tags=list(dict.fromkeys(tags)), priority=priority, due_date=due)


def wiki_targets(content: str) -> list[str]:
    """Obsidian-style title/path links, optional heading and display alias."""
    # Ignore fenced code and inline code when extracting note relationships.
    content = re.sub(r'```.*?```|~~~.*?~~~|`[^`]*`', '', content, flags=re.S)
    return list(dict.fromkeys(
        m.split('|', 1)[0].split('#', 1)[0].strip()
        for m in re.findall(r'\[\[([^\]\n]+)\]\]', content)
        if m.split('|', 1)[0].split('#', 1)[0].strip()
    ))


def commit_task_ids(subject: str) -> list[str]:
    """Extract explicit [task:ID] markers from a commit subject."""
    return list(dict.fromkeys(re.findall(r'\[task:([^\[\]\s]+)\]', subject or '')))


class Workspace:
    def __init__(self, db: Database):
        self.db = db

    def quick_add(self, project_id: str, text: str, **overrides) -> str:
        data = parse_quick_add(text)
        merged_tags = list(dict.fromkeys([*data['tags'], *overrides.pop('extra_tags', ())]))
        for tg in merged_tags:
            self.db.add_tag(tg)
        data['tags'] = merged_tags
        data.update(overrides)
        return self.db.add_task(project_id, **data)

    def preferences(self, task_id: str) -> dict:
        row = self.db.conn.execute('SELECT * FROM task_preferences WHERE task_id=?', (task_id,)).fetchone()
        return dict(row) if row else dict(task_id=task_id, estimate=0, repeat='', next_id='')

    def configure_task(self, task_id: str, estimate: int = 0, repeat: str = '') -> None:
        if repeat not in ('', 'daily', 'weekly'):
            raise ValueError('Repeat must be daily, weekly, or empty.')
        if not self.db.get_task(task_id):
            raise ValueError('Task not found.')
        self.db.conn.execute(
            '''INSERT INTO task_preferences(task_id,estimate,repeat) VALUES(?,?,?)
               ON CONFLICT(task_id) DO UPDATE SET estimate=excluded.estimate,repeat=excluded.repeat''',
            (task_id, max(0, min(100, int(estimate))), repeat),
        )
        self.db._commit()

    def on_complete(self, task_id: str) -> str:
        """Spawn the next occurrence atomically once, even if the old task is reopened."""
        from .db import compute_markdown_checklist, dump_tags, new_id, now_iso, parse_iso_date

        task = self.db.get_task(task_id)
        pref = self.preferences(task_id)
        if not task or not pref['repeat'] or pref['next_id']:
            return ''
        today = date.today()
        step = timedelta(days=1 if pref['repeat'] == 'daily' else 7)
        due = parse_iso_date(task['due_date'] or today.isoformat(), today) + step
        while due <= today:
            due += step
        # Keep the source's markdown, resetting checked boxes for the new instance.
        description = re.sub(r'(?m)^(\s*[-*+] )\[[xX]\]', r'\1[ ]', task['description'] or '')
        chk = compute_markdown_checklist(description)
        pct = chk[2] if chk is not None else 0
        due_iso = due.isoformat()
        offset_days = (due - today).days
        next_tid = new_id()

        with self.db.conn:
            claimed = self.db.conn.execute(
                "UPDATE task_preferences SET next_id=? WHERE task_id=? AND repeat != '' AND next_id=''",
                (next_tid, task_id),
            )
            if claimed.rowcount != 1:
                return ''
            self.db.conn.execute(
                """INSERT INTO tasks
                   (id, project_id, title, description, priority, due_date, start_date, category, tags,
                    col, completed, progress, is_milestone, milestone_label, start_offset_days, duration_days, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'todo', 0, ?, ?, ?, ?, ?, ?)""",
                (
                    next_tid,
                    task['project_id'],
                    task['title'],
                    description,
                    task['priority'],
                    due_iso,
                    due_iso,
                    task['category'],
                    dump_tags(task['tags_list']),
                    pct,
                    1 if task['is_milestone'] else 0,
                    task.get('milestone_label', ''),
                    offset_days,
                    max(1, int(task.get('duration_days', 1))),
                    now_iso(),
                ),
            )
            self.db.conn.execute(
                'INSERT INTO task_preferences(task_id,estimate,repeat,next_id) VALUES(?,?,?,?)',
                (next_tid, pref['estimate'], pref['repeat'], ''),
            )
        self.db._commit()
        return next_tid

    def actual_pomodoros(self, task_id: str) -> int:
        return self.db.conn.execute(
            "SELECT COUNT(*) FROM pomodoro_sessions WHERE task_id=? AND kind='work'",
            (task_id,),
        ).fetchone()[0]

    def add_habit(self, project_id: str, title: str, cadence: str = 'daily') -> str:
        from .db import new_id
        if not title.strip() or cadence not in ('daily', 'weekly'):
            raise ValueError('A title and daily/weekly cadence are required.')
        hid = new_id()
        self.db.conn.execute(
            'INSERT INTO habits VALUES(?,?,?,?,?)',
            (hid, project_id, title.strip(), cadence, date.today().isoformat()),
        )
        self.db._commit()
        return hid

    def habits(self, project_id: str) -> list[dict]:
        return [
            dict(r)
            for r in self.db.conn.execute(
                'SELECT * FROM habits WHERE project_id=? ORDER BY created_on,title',
                (project_id,),
            )
        ]

    def check_habit(self, hid: str, day: str | None = None) -> None:
        day = day or date.today().isoformat()
        target = date.fromisoformat(day)
        habit = self.db.conn.execute('SELECT * FROM habits WHERE id=?', (hid,)).fetchone()
        if not habit or target > date.today() or day < habit['created_on']:
            raise ValueError('Choose an existing habit and a date between creation and today.')
        exists = self.db.conn.execute(
            'SELECT 1 FROM habit_checks WHERE habit_id=? AND day=?',
            (hid, day),
        ).fetchone()
        if exists:
            self.db.conn.execute('DELETE FROM habit_checks WHERE habit_id=? AND day=?', (hid, day))
        else:
            self.db.conn.execute('INSERT INTO habit_checks VALUES(?,?)', (hid, day))
        self.db._commit()

    def habit_stats(self, habit: dict, today: date | None = None) -> tuple[int, bool]:
        today = today or date.today()
        days = {
            date.fromisoformat(r[0])
            for r in self.db.conn.execute('SELECT day FROM habit_checks WHERE habit_id=?', (habit['id'],))
        }
        if habit['cadence'] == 'weekly':
            days = {d - timedelta(days=d.weekday()) for d in days}
            cursor, step = today - timedelta(days=today.weekday()), timedelta(days=7)
        else:
            cursor, step = today, timedelta(days=1)
        done = cursor in days
        if not done:
            cursor -= step  # a not-yet-completed current period doesn't break yesterday's streak
        streak = 0
        while cursor in days:
            streak += 1
            cursor -= step
        return streak, done

    def review(self, project_id: str, start: date, end: date, commits=()) -> str:
        a, b = start.isoformat(), end.isoformat()
        logs = self.db.conn.execute(
            'SELECT * FROM work_logs WHERE project_id=? AND date BETWEEN ? AND ?',
            (project_id, a, b),
        ).fetchall()
        tasks = self.db.conn.execute(
            "SELECT * FROM tasks WHERE project_id=? AND substr(completed_at,1,10) BETWEEN ? AND ? AND completed=1",
            (project_id, a, b),
        ).fetchall()
        sessions = self.db.conn.execute(
            "SELECT COUNT(*) FROM pomodoro_sessions WHERE project_id=? AND kind='work' AND date BETWEEN ? AND ?",
            (project_id, a, b),
        ).fetchone()[0]
        days = {r['date'] for r in logs if r['seconds'] > 0}
        cursor, streak = end, 0
        while cursor.isoformat() in days:
            streak += 1
            cursor -= timedelta(days=1)
        lines = [
            f'# Review · {a}' + (f' — {b}' if a != b else ''),
            '',
            f'- Work logged: {sum(r["seconds"] for r in logs) / 3600:.2f} hours',
            f'- Focus sessions: {sessions}',
            f'- Tasks completed: {len(tasks)}',
            f'- Active days: {len(days)} · streak ending on review date: {streak}',
            '',
            '## Completed tasks',
        ]
        lines += [f'- [x] {t["title"]} (`{t["id"]}`)' for t in tasks] or ['- None recorded.']
        lines += ['', '## Work log']
        lines += [f'- {r["date"]} · {r["seconds"] / 60:.0f} min · {r["task_id"] or "Project work"}' for r in logs] or ['- No work logged.']
        lines += ['', '## Commits (loaded repository history)']
        lines += [f'- `{c.sha}` {c.subject}' for c in commits if a <= c.date_iso[:10] <= b] or ['- None in loaded history.']
        lines += ['', '## Reflections', '', 'What went well? What would you change?', '']
        return '\n'.join(lines)

    def save_review(self, project_id: str, day: date, weekly=False, commits=()) -> str:
        start = day - timedelta(days=6) if weekly else day
        title = ('Weekly Digest · ' if weekly else 'Journal · ') + day.isoformat()
        # Existing journals are never overwritten; users can keep their reflections.
        existing = next(
            (n for n in self.db.list_notes(project_id) if n['title'] == title and n['folder'] == 'Journal'),
            None,
        )
        return existing['id'] if existing else self.db.add_note(
            project_id,
            title=title,
            folder='Journal',
            content=self.review(project_id, start, day, commits),
            tags=['journal', 'digest' if weekly else 'daily'],
        )

    def hourly_activity(self, project_id: str, days: int = 90) -> list[list[float]]:
        """7×24 hours attributed to logged_at (not inferred session start times)."""
        grid = [[0.0] * 24 for _ in range(7)]
        since = (date.today() - timedelta(days=days - 1)).isoformat()
        for row in self.db.conn.execute(
            'SELECT seconds,logged_at FROM work_logs WHERE project_id=? AND date>=?',
            (project_id, since),
        ):
            try:
                ts = datetime.fromisoformat(row['logged_at'])
                grid[ts.weekday()][ts.hour] += row['seconds'] / 3600
            except (ValueError, TypeError):
                continue
        return grid

    def relationships(self, project_id: str) -> tuple[list[dict], list[tuple[str, str]], list[tuple[str, str]]]:
        notes = self.db.list_notes(project_id)
        # Folder-qualified names resolve duplicates; bare duplicates remain unresolved.
        index: dict[str, list[str]] = {}
        for n in notes:
            for name in {n['title'], n['folder'] + '/' + n['title']}:
                index.setdefault(name.casefold().removesuffix('.md'), []).append(n['id'])
        edges, unresolved = [], []
        for n in notes:
            for target in wiki_targets(n['content']):
                matches = index.get(target.casefold().removesuffix('.md'), [])
                if len(matches) == 1:
                    edges.append((n['id'], matches[0]))
                else:
                    unresolved.append((n['id'], target))
        return notes, edges, unresolved

    def add_wiki_link(self, source_id: str, target_id: str) -> bool:
        """Append a wiki-link from source note to target note (disambiguated by folder when needed)."""
        if source_id == target_id:
            return False
        src = self.db.get_note(source_id)
        dst = self.db.get_note(target_id)
        if not src or not dst or src['project_id'] != dst['project_id']:
            raise ValueError('Select two notes in the same project.')
        notes, edges, _ = self.relationships(src['project_id'])
        if (source_id, target_id) in edges:
            return False
        same_title = [
            n for n in notes
            if n['title'].casefold().removesuffix('.md') == dst['title'].casefold().removesuffix('.md')
        ]
        ref = f"{dst['folder']}/{dst['title']}" if len(same_title) > 1 else dst['title']
        body = src['content'] or ''
        sep = '' if not body else ('\n' if body.endswith('\n') else '\n\n')
        self.db.update_note(source_id, content=f'{body}{sep}- [[{ref}]]\n')
        return True

    def remove_wiki_link(self, source_id: str, target_id: str) -> bool:
        """Unlink target note from source note while preserving surrounding prose."""
        src = self.db.get_note(source_id)
        dst = self.db.get_note(target_id)
        if not src or not dst:
            return False
        valid_keys = {
            dst['title'].casefold().removesuffix('.md'),
            f"{dst['folder']}/{dst['title']}".casefold().removesuffix('.md'),
        }

        def _strip_match(match: re.Match[str]) -> str:
            inner = match.group(1)
            target_part, *alias_part = inner.split('|', 1)
            base = target_part.split('#', 1)[0].strip().casefold().removesuffix('.md')
            if base not in valid_keys:
                return match.group(0)
            return alias_part[0].strip() if alias_part else target_part.split('#', 1)[0].strip()

        # Only transform outside fenced/inline code spans.
        parts = re.split(r'(```.*?```|~~~.*?~~~|`[^`]*`)', src['content'] or '', flags=re.S)
        for idx in range(0, len(parts), 2):
            # Remove standalone bullet lines `- [[Target]]` cleanly first, then inline links.
            lines = []
            for ln in parts[idx].splitlines(keepends=True):
                m_line = re.match(r'^\s*[-*+]\s+\[\[([^\]\n]+)\]\]\s*\r?\n?$', ln)
                if m_line:
                    base = m_line.group(1).split('|', 1)[0].split('#', 1)[0].strip().casefold().removesuffix('.md')
                    if base in valid_keys:
                        continue
                lines.append(re.sub(r'\[\[([^\]\n]+)\]\]', _strip_match, ln))
            parts[idx] = ''.join(lines)
        updated = ''.join(parts)
        if updated == (src['content'] or ''):
            return False
        self.db.update_note(source_id, content=updated)
        return True

    def import_folder(self, project_id: str, root: Path) -> tuple[int, int]:
        root = root.expanduser().resolve(strict=True)
        if not root.is_dir():
            raise ValueError('Choose a folder.')
        existing = {n['file_path'] for n in self.db.list_notes(project_id) if n['file_path']}
        existing |= {
            r[0]
            for r in self.db.conn.execute(
                'SELECT source_path FROM imported_files WHERE project_id=?',
                (project_id,),
            )
        }
        count = skipped = 0
        for path in sorted(root.rglob('*.md')):
            # No symlink traversal outside the selected vault or hidden metadata.
            resolved = path.resolve()
            if not resolved.is_relative_to(root) or any(p.startswith('.') for p in path.relative_to(root).parts):
                continue
            resolved_str = str(resolved)
            if resolved_str in existing:
                skipped += 1
                continue
            if resolved.stat().st_size > 2_000_000:
                skipped += 1
                continue
            text = resolved.read_text(encoding='utf-8', errors='replace')
            title = resolved.stem.replace('-', ' ').replace('_', ' ').strip() or 'Imported Note'
            for line in text.splitlines():
                if line.startswith('# ') and line[2:].strip():
                    title = line[2:].strip()
                    break
            rel_parent = str(path.relative_to(root).parent)
            folder = 'Imported' if rel_parent == '.' else rel_parent
            # Keep file_path empty so editing in Hibi never mutates external vault files.
            nid = self.db.add_note(
                project_id,
                title=title,
                folder=folder,
                content=text,
                file_path='',
                tags=['docs'],
            )
            self.db.conn.execute(
                'INSERT OR REPLACE INTO imported_files VALUES(?,?,?)',
                (project_id, resolved_str, nid),
            )
            self.db._commit()
            existing.add(resolved_str)
            count += 1
        return count, skipped

    def checklist_to_tasks(self, note_id: str) -> int:
        note = self.db.get_note(note_id)
        if not note:
            raise ValueError('Note not found.')
        made = 0
        fenced = False
        for i, line in enumerate(note['content'].splitlines()):
            if line.lstrip().startswith(('```', '~~~')):
                fenced = not fenced
            m = re.match(r'^\s*[-*+] \[ \] (.+)$', line)
            if fenced or not m or not m[1].strip():
                continue
            # Persistent mapping makes repeated conversion idempotent.
            old = self.db.conn.execute(
                'SELECT task_id FROM checklist_links WHERE note_id=? AND line_no=?',
                (note_id, i),
            ).fetchone()
            if old:
                continue
            tid = self.db.add_task(
                note['project_id'],
                m[1].strip(),
                tags=['from-note'],
                description=f'From [[{note["title"]}]]',
            )
            self.db.conn.execute('INSERT INTO checklist_links VALUES(?,?,?)', (note_id, i, tid))
            self.db._commit()
            made += 1
        return made

    def sync_checklist(self, note_id: str) -> None:
        note = self.db.get_note(note_id)
        if not note:
            return
        lines = note['content'].splitlines()
        changed = False
        for link in self.db.conn.execute('SELECT * FROM checklist_links WHERE note_id=?', (note_id,)):
            task = self.db.get_task(link['task_id'])
            i = link['line_no']
            if task and i < len(lines) and re.match(r'^\s*[-*+] \[[ xX]\]', lines[i]):
                # Don't apply a stale line mapping after the note is rearranged.
                if re.sub(r'^\s*[-*+] \[[ xX]\]\s*', '', lines[i]).strip() == task['title']:
                    updated = re.sub(r'\[[ xX]\]', '[x]' if task['completed'] else '[ ]', lines[i], count=1)
                    if updated != lines[i]:
                        lines[i] = updated
                        changed = True
        if changed:
            self.db.update_note(note_id, content='\n'.join(lines))

    def task_to_note(self, task_id: str) -> str:
        task = self.db.get_task(task_id)
        if not task:
            raise ValueError('Task not found.')
        return self.db.add_note(
            task['project_id'],
            title=task['title'],
            folder='Tasks',
            content=(
                f'# {task["title"]}\n\n'
                f'- [{"x" if task["completed"] else " "}] {task["title"]}\n\n'
                f'{task["description"]}\n\n'
                f'Task ID: `{task_id}`'
            ),
            tags=task['tags_list'],
        )

    def linked_commits(self, task_id: str, commits) -> list:
        # Explicit [task:ID] references avoid matching unrelated short hashes.
        marker = f'[task:{task_id}]'
        return [c for c in commits if marker in (c.subject or '')]

    def automatic_backup(self, keep: int = 14) -> Path | None:
        if self.db.get_setting('auto_backup', '0') != '1':
            return None
        from .integrations import snapshot

        folder = self.db.path.parent / 'backups'
        target = folder / f'hibi-{date.today().isoformat()}.sqlite3'
        if target.exists():
            return target
        snapshot(self.db, target)
        for old in sorted(folder.glob('hibi-????-??-??.sqlite3'), reverse=True)[keep:]:
            old.unlink(missing_ok=True)
        return target
