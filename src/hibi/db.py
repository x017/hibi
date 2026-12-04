from __future__ import annotations

import json
import os
import re
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Optional, Sequence
import uuid


DEFAULT_TAGS: list[str] = [
    "feature",
    "bug",
    "milestone",
    "urgent",
    "design",
    "docs",
    "refactor",
    "test",
    "research",
    "review",
    "backend",
    "frontend",
]

_TASK_LINE_RE = re.compile(r"^\s*(?:[-*+]|\d+\.)\s+\[([ xX])\]\s+")


# Reserved always-available Personal workspace: a project-shaped space with no
# Git repository attached, for everyday tasks, notes, and focus sessions.
PERSONAL_PROJECT_ID = "personal"
PERSONAL_PROJECT_NAME = "Personal"


def new_id() -> str:
    return uuid.uuid4().hex[:8]


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def today_iso() -> str:
    return date.today().isoformat()


def default_db_path() -> Path:
    env_dir = os.environ.get("HIBI_DATA_DIR")
    base = Path(env_dir) if env_dir else (Path.home() / ".local" / "share" / "hibi")
    base.mkdir(parents=True, exist_ok=True)
    return base / "hibi.db"


def parse_tags(raw: Any) -> list[str]:
    if not raw:
        return []
    if isinstance(raw, list):
        return [str(t).strip() for t in raw if str(t).strip()]
    if isinstance(raw, str):
        s = raw.strip()
        if not s:
            return []
        if s.startswith("["):
            try:
                arr = json.loads(s)
                if isinstance(arr, list):
                    return [str(t).strip() for t in arr if str(t).strip()]
            except Exception:
                pass
        return [p.strip() for p in s.split(",") if p.strip()]
    return []


def dump_tags(tags: Sequence[str]) -> str:
    seen: list[str] = []
    for t in tags:
        clean = str(t).strip()
        if clean and clean not in seen:
            seen.append(clean)
    return json.dumps(seen, ensure_ascii=False)


def compute_markdown_checklist(markdown_text: str) -> Optional[tuple[int, int, int]]:
    """Count GFM task items (- [ ] / - [x]) outside fenced code blocks.

    Returns ``(done_count, total_count, percentage_0_to_100)`` or ``None`` if no checklist items exist.
    """
    if not markdown_text:
        return None
    in_fence = False
    done = 0
    total = 0
    for line in markdown_text.splitlines():
        stripped = line.lstrip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        m = _TASK_LINE_RE.match(line)
        if m:
            total += 1
            if m.group(1).lower() == "x":
                done += 1
    if total == 0:
        return None
    pct = int(round((done * 100.0) / total))
    return done, total, max(0, min(100, pct))


def parse_iso_date(iso_str: str, fallback: Optional[date] = None) -> date:
    if iso_str:
        try:
            return date.fromisoformat(iso_str[:10])
        except ValueError:
            pass
    return fallback or date.today()


class Database:
    def __init__(self, path: Optional[Path] = None) -> None:
        self.path = path or default_db_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.path))
        self.conn.row_factory = sqlite3.Row
        self.revision: int = 0
        self._cache: dict[tuple[Any, ...], Any] = {}
        self._init_schema()
        self._migrate_schema()
        self.ensure_personal_workspace()
        from .workspace import SCHEMA
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def _commit(self) -> None:
        self.conn.commit()
        self.revision += 1
        self._cache.clear()

    def _init_schema(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS projects (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                repo_path TEXT NOT NULL,
                github_url TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                last_opened_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS tasks (
                id TEXT PRIMARY KEY,
                project_id TEXT NOT NULL,
                title TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                completed INTEGER NOT NULL DEFAULT 0,
                priority TEXT NOT NULL DEFAULT 'medium',
                due_date TEXT NOT NULL DEFAULT '',
                start_date TEXT NOT NULL DEFAULT '',
                category TEXT NOT NULL DEFAULT 'General',
                tags TEXT NOT NULL DEFAULT '[]',
                col TEXT NOT NULL DEFAULT 'todo',
                progress INTEGER NOT NULL DEFAULT 0,
                is_milestone INTEGER NOT NULL DEFAULT 0,
                milestone_label TEXT NOT NULL DEFAULT '',
                work_seconds INTEGER NOT NULL DEFAULT 0,
                start_offset_days INTEGER NOT NULL DEFAULT 0,
                duration_days INTEGER NOT NULL DEFAULT 3,
                sort_order INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS notes (
                id TEXT PRIMARY KEY,
                project_id TEXT NOT NULL,
                title TEXT NOT NULL,
                folder TEXT NOT NULL DEFAULT 'General',
                tags TEXT NOT NULL DEFAULT '[]',
                pinned INTEGER NOT NULL DEFAULT 0,
                file_path TEXT NOT NULL DEFAULT '',
                content TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS work_logs (
                id TEXT PRIMARY KEY,
                project_id TEXT NOT NULL,
                task_id TEXT NOT NULL DEFAULT '',
                seconds INTEGER NOT NULL,
                date TEXT NOT NULL,
                logged_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS pomodoro_sessions (
                id TEXT PRIMARY KEY,
                project_id TEXT NOT NULL,
                task_id TEXT NOT NULL DEFAULT '',
                task_title TEXT NOT NULL DEFAULT '',
                kind TEXT NOT NULL DEFAULT 'work',
                seconds INTEGER NOT NULL,
                date TEXT NOT NULL,
                completed_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            """
        )
        self.conn.commit()

    def _table_columns(self, table: str) -> set[str]:
        rows = self.conn.execute(f"PRAGMA table_info({table})").fetchall()
        return {str(r["name"]) for r in rows}

    def _ensure_column(self, table: str, col_name: str, col_ddl: str) -> None:
        if col_name not in self._table_columns(table):
            self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {col_name} {col_ddl}")

    def _migrate_schema(self) -> None:
        self._ensure_column("tasks", "completed_at", "TEXT NOT NULL DEFAULT ''")
        self._ensure_column("tasks", "tags", "TEXT NOT NULL DEFAULT '[]'")
        self._ensure_column("tasks", "progress", "INTEGER NOT NULL DEFAULT 0")
        self._ensure_column("tasks", "is_milestone", "INTEGER NOT NULL DEFAULT 0")
        self._ensure_column("tasks", "milestone_label", "TEXT NOT NULL DEFAULT ''")
        self._ensure_column("tasks", "start_date", "TEXT NOT NULL DEFAULT ''")
        self._ensure_column("tasks", "sort_order", "INTEGER NOT NULL DEFAULT 0")

        self._ensure_column("notes", "tags", "TEXT NOT NULL DEFAULT '[]'")
        self._ensure_column("notes", "pinned", "INTEGER NOT NULL DEFAULT 0")
        self._ensure_column("notes", "file_path", "TEXT NOT NULL DEFAULT ''")
        self._ensure_column("notes", "created_at", "TEXT NOT NULL DEFAULT ''")

        # Sync completed tasks that had 0 progress before migration
        self.conn.execute("UPDATE tasks SET progress = 100 WHERE completed = 1 AND progress = 0")
        self.conn.commit()

    # --- Tags Catalog ---
    def list_tags(self, project_id: Optional[str] = None) -> list[str]:
        ck = ("list_tags", project_id or "")
        if ck in self._cache:
            return list(self._cache[ck])
        raw_custom = self.get_setting("custom_tags", "[]")
        custom = parse_tags(raw_custom)
        merged: list[str] = []
        for t in [*DEFAULT_TAGS, *custom]:
            if t and t not in merged:
                merged.append(t)
        if project_id:
            for row in self.conn.execute("SELECT tags FROM tasks WHERE project_id = ?", (project_id,)).fetchall():
                for t in parse_tags(row["tags"]):
                    if t not in merged:
                        merged.append(t)
            for row in self.conn.execute("SELECT tags FROM notes WHERE project_id = ?", (project_id,)).fetchall():
                for t in parse_tags(row["tags"]):
                    if t not in merged:
                        merged.append(t)
        self._cache[ck] = merged
        return list(merged)

    def add_tag(self, tag: str) -> list[str]:
        clean = tag.strip().lstrip("#")
        if not clean:
            return self.list_tags()
        custom = parse_tags(self.get_setting("custom_tags", "[]"))
        if clean not in custom and clean not in DEFAULT_TAGS:
            custom.append(clean)
            self.set_setting("custom_tags", dump_tags(custom))
        return self.list_tags()

    def remove_custom_tag(self, tag: str) -> None:
        custom = [t for t in parse_tags(self.get_setting("custom_tags", "[]")) if t != tag]
        self.set_setting("custom_tags", dump_tags(custom))

    # --- Projects ---
    def list_projects(self) -> list[dict[str, Any]]:
        ck = ("list_projects",)
        if ck in self._cache:
            return list(self._cache[ck])
        rows = self.conn.execute(
            "SELECT * FROM projects ORDER BY last_opened_at DESC"
        ).fetchall()
        res = [dict(r) for r in rows]
        self._cache[ck] = res
        return list(res)

    def add_project(self, name: str, repo_path: str, github_url: str = "") -> str:
        pid = new_id()
        ts = now_iso()
        self.conn.execute(
            "INSERT INTO projects (id, name, repo_path, github_url, created_at, last_opened_at) VALUES (?, ?, ?, ?, ?, ?)",
            (pid, name.strip(), repo_path.strip(), github_url.strip(), ts, ts),
        )
        self._commit()
        return pid

    def ensure_personal_workspace(self) -> None:
        """Seed the reserved Personal workspace row exactly once (idempotent).

        It lives in the regular ``projects`` table with an empty ``repo_path``
        (no Git repository attached) and a reserved id so every view, the
        command palette, work logs, and Pomodoro sessions treat it like any
        other workspace.
        """
        self.conn.execute(
            "INSERT OR IGNORE INTO projects (id, name, repo_path, github_url, created_at, last_opened_at) VALUES (?, ?, ?, ?, ?, ?)",
            (PERSONAL_PROJECT_ID, PERSONAL_PROJECT_NAME, "", "", now_iso(), now_iso()),
        )
        self._commit()

    def update_project(
        self,
        project_id: str,
        *,
        name: Optional[str] = None,
        repo_path: Optional[str] = None,
        github_url: Optional[str] = None,
    ) -> None:
        row = self.conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
        if not row:
            return
        new_name = name.strip() if name is not None and name.strip() else row["name"]
        new_repo = repo_path.strip() if repo_path is not None and repo_path.strip() else row["repo_path"]
        new_gh = github_url.strip() if github_url is not None else row["github_url"]
        self.conn.execute(
            "UPDATE projects SET name = ?, repo_path = ?, github_url = ? WHERE id = ?",
            (new_name, new_repo, new_gh, project_id),
        )
        self._commit()

    def touch_project(self, project_id: str) -> None:
        self.conn.execute(
            "UPDATE projects SET last_opened_at = ? WHERE id = ?",
            (now_iso(), project_id),
        )
        self._commit()

    def delete_project(self, project_id: str) -> None:
        if project_id == PERSONAL_PROJECT_ID:
            return  # The reserved Personal workspace can never be deleted.
        self.conn.execute("DELETE FROM tasks WHERE project_id = ?", (project_id,))
        self.conn.execute("DELETE FROM notes WHERE project_id = ?", (project_id,))
        self.conn.execute("DELETE FROM work_logs WHERE project_id = ?", (project_id,))
        self.conn.execute("DELETE FROM settings WHERE key LIKE ?", (f"proj:{project_id}:%",))
        self.conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))
        self._commit()

    # --- Tasks & Milestones ---
    def _hydrate_task(self, row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        d["tags_list"] = parse_tags(d.get("tags", "[]"))
        chk = compute_markdown_checklist(d.get("description", ""))
        d["checklist"] = chk  # None or (done, total, pct)
        if chk is not None:
            d["progress"] = chk[2]
        else:
            d["progress"] = max(0, min(100, int(d.get("progress", 0))))
        d["is_milestone"] = bool(d.get("is_milestone", 0))
        return d

    def list_tasks(self, project_id: str) -> list[dict[str, Any]]:
        ck = ("list_tasks", project_id)
        if ck in self._cache:
            return list(self._cache[ck])
        rows = self.conn.execute(
            "SELECT * FROM tasks WHERE project_id = ? ORDER BY is_milestone DESC, completed ASC, created_at DESC",
            (project_id,),
        ).fetchall()
        res = [self._hydrate_task(r) for r in rows]
        self._cache[ck] = res
        return list(res)

    def get_task(self, task_id: str) -> Optional[dict[str, Any]]:
        row = self.conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        return self._hydrate_task(row) if row else None

    def add_task(
        self,
        project_id: str,
        title: str,
        priority: str = "medium",
        due_date: str = "",
        start_date: str = "",
        category: str = "General",
        col: str = "todo",
        duration_days: int = 3,
        tags: Sequence[str] = (),
        description: str = "",
        is_milestone: bool = False,
        milestone_label: str = "",
        progress: int = 0,
    ) -> str:
        tid = new_id()
        done = 1 if col == "done" else 0
        chk = compute_markdown_checklist(description)
        pct = chk[2] if chk is not None else (100 if done else max(0, min(100, int(progress))))
        if chk is not None and chk[0] == chk[1] and chk[1] > 0:
            done = 1
            col = "done"

        today = date.today()
        s_date = start_date.strip() or today.isoformat()
        offset_days = (parse_iso_date(s_date, today) - today).days
        if due_date.strip():
            d_date = parse_iso_date(due_date.strip(), today)
            s_parsed = parse_iso_date(s_date, today)
            if d_date >= s_parsed:
                duration_days = max(1, (d_date - s_parsed).days + 1)

        self.conn.execute(
            """INSERT INTO tasks
               (id, project_id, title, description, priority, due_date, start_date, category, tags,
                col, completed, progress, is_milestone, milestone_label, start_offset_days, duration_days, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                tid,
                project_id,
                title.strip(),
                description,
                priority,
                due_date.strip(),
                s_date,
                category.strip() or "General",
                dump_tags(tags),
                col,
                done,
                pct,
                1 if is_milestone else 0,
                milestone_label.strip(),
                offset_days,
                max(1, int(duration_days)),
                now_iso(),
            ),
        )
        self._commit()
        return tid

    def update_task(self, task_id: str, **fields: Any) -> None:
        row = self.conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if not row:
            return
        cur = dict(row)
        if "title" in fields and str(fields["title"]).strip():
            cur["title"] = str(fields["title"]).strip()
        if "description" in fields:
            cur["description"] = str(fields["description"])
        if "priority" in fields:
            cur["priority"] = str(fields["priority"])
        if "due_date" in fields:
            cur["due_date"] = str(fields["due_date"]).strip()
        if "start_date" in fields:
            cur["start_date"] = str(fields["start_date"]).strip()
            today = date.today()
            cur["start_offset_days"] = (parse_iso_date(cur["start_date"], today) - today).days
        if "category" in fields:
            cur["category"] = str(fields["category"]).strip() or "General"
        if "tags" in fields:
            cur["tags"] = dump_tags(fields["tags"])
        if "is_milestone" in fields:
            cur["is_milestone"] = 1 if fields["is_milestone"] else 0
        if "milestone_label" in fields:
            cur["milestone_label"] = str(fields["milestone_label"]).strip()
        if "duration_days" in fields:
            cur["duration_days"] = max(1, int(fields["duration_days"]))
        if "start_offset_days" in fields:
            cur["start_offset_days"] = int(fields["start_offset_days"])
        if "col" in fields:
            cur["col"] = str(fields["col"])
            cur["completed"] = 1 if cur["col"] == "done" else 0
        if "completed" in fields:
            cur["completed"] = 1 if fields["completed"] else 0
            cur["col"] = "done" if cur["completed"] else (cur["col"] if cur["col"] != "done" else "todo")

        chk = compute_markdown_checklist(cur["description"])
        if chk is not None:
            cur["progress"] = chk[2]
            if "description" in fields:
                if chk[1] > 0 and chk[0] == chk[1]:
                    cur["completed"] = 1
                    cur["col"] = "done"
                elif cur["completed"] and chk[0] < chk[1]:
                    cur["completed"] = 0
                    if cur["col"] == "done":
                        cur["col"] = "in_progress" if chk[0] > 0 else "todo"
        elif "progress" in fields:
            cur["progress"] = max(0, min(100, int(fields["progress"])))
            if cur["progress"] == 100 and not cur["completed"]:
                cur["completed"] = 1
                cur["col"] = "done"
            elif cur["progress"] < 100 and cur["completed"] and "completed" not in fields:
                cur["completed"] = 0
                if cur["col"] == "done":
                    cur["col"] = "in_progress" if cur["progress"] > 0 else "todo"
        elif "completed" in fields or "col" in fields:
            cur["progress"] = 100 if cur["completed"] else min(cur["progress"], 95)

        self.conn.execute(
            """UPDATE tasks
               SET title = ?, description = ?, completed = ?, priority = ?, due_date = ?,
                   start_date = ?, category = ?, tags = ?, col = ?, progress = ?,
                   is_milestone = ?, milestone_label = ?, start_offset_days = ?, duration_days = ?
               WHERE id = ?""",
            (
                cur["title"],
                cur["description"],
                cur["completed"],
                cur["priority"],
                cur["due_date"],
                cur["start_date"],
                cur["category"],
                cur["tags"],
                cur["col"],
                cur["progress"],
                cur["is_milestone"],
                cur["milestone_label"],
                cur["start_offset_days"],
                cur["duration_days"],
                task_id,
            ),
        )
        became_done = bool(cur["completed"]) and not bool(row["completed"])
        if became_done or not cur["completed"]:
            self.conn.execute("UPDATE tasks SET completed_at=? WHERE id=?", (now_iso() if cur["completed"] else '', task_id))
        self._commit()
        if became_done:
            from .workspace import Workspace
            Workspace(self).on_complete(task_id)

    def toggle_task(self, task_id: str) -> None:
        row = self.conn.execute("SELECT completed, description, progress FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if not row:
            return
        new_done = 0 if row["completed"] else 1
        desc = row["description"] or ""
        if compute_markdown_checklist(desc) is not None:
            # Toggle all markdown checkboxes to match completion when master checkbox is clicked
            lines = []
            in_fence = False
            for ln in desc.splitlines():
                if ln.lstrip().startswith(("```", "~~~")):
                    in_fence = not in_fence
                    lines.append(ln)
                    continue
                if not in_fence and _TASK_LINE_RE.match(ln):
                    if new_done:
                        ln = re.sub(r"\[[ xX]\]", "[x]", ln, count=1)
                    else:
                        ln = re.sub(r"\[[ xX]\]", "[ ]", ln, count=1)
                lines.append(ln)
            desc = "\n".join(lines)
        self.update_task(
            task_id,
            completed=bool(new_done),
            description=desc,
            progress=100 if new_done else 0,
        )

    def move_task_column(self, task_id: str, col: str) -> None:
        done = col == "done"
        row = self.conn.execute("SELECT progress FROM tasks WHERE id = ?", (task_id,)).fetchone()
        prog = int(row["progress"]) if row else 0
        if done:
            prog = 100
        elif col == "in_progress" and prog == 0:
            prog = 25
        elif col == "review" and prog < 75:
            prog = 75
        elif col in ("backlog", "todo") and prog == 100:
            prog = 0
        self.update_task(task_id, col=col, completed=done, progress=prog)

    def reorder_kanban_card(self, project_id: str, task_id: str, target_col: str, to_index: int) -> None:
        self.move_task_column(task_id, target_col)
        rows = self.conn.execute(
            """SELECT id FROM tasks
               WHERE project_id = ? AND col = ?
               ORDER BY CASE WHEN sort_order > 0 THEN 0 ELSE 1 END ASC,
                        sort_order ASC, is_milestone DESC, created_at DESC""",
            (project_id, target_col),
        ).fetchall()
        ordered_ids = [str(r["id"]) for r in rows if str(r["id"]) != task_id]
        insert_at = max(0, min(int(to_index), len(ordered_ids)))
        ordered_ids.insert(insert_at, task_id)
        for idx, tid in enumerate(ordered_ids, start=1):
            self.conn.execute("UPDATE tasks SET sort_order = ? WHERE id = ?", (idx, tid))
        self._commit()

    def add_task_work_seconds(self, project_id: str, task_id: str, seconds: int, work_date: Optional[str] = None) -> None:
        if seconds <= 0:
            return
        if task_id:
            self.conn.execute(
                "UPDATE tasks SET work_seconds = work_seconds + ? WHERE id = ?",
                (int(seconds), task_id),
            )
        self.conn.execute(
            "INSERT INTO work_logs (id, project_id, task_id, seconds, date, logged_at) VALUES (?, ?, ?, ?, ?, ?)",
            (new_id(), project_id, task_id, int(seconds), work_date or today_iso(), now_iso()),
        )
        self._commit()

    def delete_task(self, task_id: str) -> None:
        self.conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
        self._commit()

    # --- Notes ---
    def _hydrate_note(self, row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        d["tags_list"] = parse_tags(d.get("tags", "[]"))
        d["pinned"] = bool(d.get("pinned", 0))
        return d

    def list_notes(self, project_id: str) -> list[dict[str, Any]]:
        ck = ("list_notes", project_id)
        if ck in self._cache:
            return list(self._cache[ck])
        rows = self.conn.execute(
            "SELECT * FROM notes WHERE project_id = ? ORDER BY pinned DESC, updated_at DESC",
            (project_id,),
        ).fetchall()
        res = [self._hydrate_note(r) for r in rows]
        self._cache[ck] = res
        return list(res)

    def get_note(self, note_id: str) -> Optional[dict[str, Any]]:
        row = self.conn.execute("SELECT * FROM notes WHERE id = ?", (note_id,)).fetchone()
        return self._hydrate_note(row) if row else None

    def add_note(
        self,
        project_id: str,
        title: str = "Untitled",
        folder: str = "General",
        content: str = "",
        *,
        tags: Sequence[str] = (),
        pinned: bool = False,
        file_path: str = "",
    ) -> str:
        nid = new_id()
        ts = now_iso()
        self.conn.execute(
            """INSERT INTO notes
               (id, project_id, title, folder, tags, pinned, file_path, content, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                nid,
                project_id,
                title.strip() or "Untitled",
                folder.strip() or "General",
                dump_tags(tags),
                1 if pinned else 0,
                file_path.strip(),
                content,
                ts,
                ts,
            ),
        )
        self._commit()
        return nid

    def update_note(
        self,
        note_id: str,
        title: Optional[str] = None,
        folder: Optional[str] = None,
        content: Optional[str] = None,
        *,
        tags: Optional[Sequence[str]] = None,
        pinned: Optional[bool] = None,
        file_path: Optional[str] = None,
    ) -> None:
        row = self.conn.execute("SELECT * FROM notes WHERE id = ?", (note_id,)).fetchone()
        if not row:
            return
        cur = dict(row)
        new_title = (title.strip() or "Untitled") if title is not None else cur["title"]
        new_folder = (folder.strip() or "General") if folder is not None else cur["folder"]
        new_content = content if content is not None else cur["content"]
        new_tags = dump_tags(tags) if tags is not None else cur["tags"]
        new_pinned = (1 if pinned else 0) if pinned is not None else cur["pinned"]
        new_fpath = file_path.strip() if file_path is not None else cur["file_path"]
        self.conn.execute(
            """UPDATE notes
               SET title = ?, folder = ?, tags = ?, pinned = ?, file_path = ?, content = ?, updated_at = ?
               WHERE id = ?""",
            (new_title, new_folder, new_tags, new_pinned, new_fpath, new_content, now_iso(), note_id),
        )
        self._commit()

    def save_note_to_disk(self, note_id: str, target_path: Optional[Path] = None) -> Path:
        note = self.get_note(note_id)
        if not note:
            raise ValueError(f"Note {note_id} not found")
        if target_path is None:
            if note.get("file_path"):
                target_path = Path(note["file_path"]).expanduser()
            else:
                notes_dir = self.path.parent / "notes"
                notes_dir.mkdir(parents=True, exist_ok=True)
                slug = re.sub(r"[^\w\-]+", "-", note["title"].strip().lower()).strip("-") or note["id"]
                target_path = notes_dir / f"{slug}.md"
        target_path.parent.mkdir(parents=True, exist_ok=True)
        target_path.write_text(note["content"], encoding="utf-8")
        self.update_note(note_id, file_path=str(target_path))
        return target_path

    def import_markdown_file(self, project_id: str, source_path: Path, folder: str = "Imported") -> str:
        text = source_path.read_text(encoding="utf-8", errors="replace")
        title = source_path.stem.replace("-", " ").replace("_", " ").strip() or "Imported Note"
        for line in text.splitlines():
            if line.startswith("# "):
                heading = line[2:].strip()
                if heading:
                    title = heading
                break
        return self.add_note(
            project_id,
            title=title,
            folder=folder,
            content=text,
            file_path=str(source_path),
            tags=["docs"],
        )

    def delete_note(self, note_id: str) -> None:
        self.conn.execute("DELETE FROM notes WHERE id = ?", (note_id,))
        self._commit()

    # --- Work Logs & Local Workhours ---
    def project_total_work_seconds(self, project_id: str) -> int:
        ck = ("proj_work_secs", project_id)
        if ck in self._cache:
            return int(self._cache[ck])
        row = self.conn.execute(
            "SELECT COALESCE(SUM(seconds), 0) AS total FROM work_logs WHERE project_id = ?",
            (project_id,),
        ).fetchone()
        val = int(row["total"]) if row else 0
        self._cache[ck] = val
        return val

    def user_total_work_seconds(self) -> int:
        ck = ("user_work_secs",)
        if ck in self._cache:
            return int(self._cache[ck])
        row = self.conn.execute(
            "SELECT COALESCE(SUM(seconds), 0) AS total FROM work_logs"
        ).fetchone()
        val = int(row["total"]) if row else 0
        self._cache[ck] = val
        return val

    def user_today_work_seconds(self) -> int:
        t_iso = today_iso()
        ck = ("user_today_secs", t_iso)
        if ck in self._cache:
            return int(self._cache[ck])
        row = self.conn.execute(
            "SELECT COALESCE(SUM(seconds), 0) AS total FROM work_logs WHERE date = ?",
            (t_iso,),
        ).fetchone()
        val = int(row["total"]) if row else 0
        self._cache[ck] = val
        return val

    def daily_work_map(self, project_id: Optional[str] = None, since_days: int = 370) -> dict[str, float]:
        """Return ISO-date -> hours worked.

        If ``project_id`` is None, aggregates ALL local user work hours across all projects.
        """
        ck = ("daily_work_map", project_id or "", since_days, today_iso())
        if ck in self._cache:
            return dict(self._cache[ck])
        since_iso = (date.today() - timedelta(days=since_days)).isoformat()
        if project_id:
            rows = self.conn.execute(
                """SELECT date, COALESCE(SUM(seconds), 0) AS secs
                   FROM work_logs
                   WHERE project_id = ? AND date >= ?
                   GROUP BY date""",
                (project_id, since_iso),
            ).fetchall()
        else:
            rows = self.conn.execute(
                """SELECT date, COALESCE(SUM(seconds), 0) AS secs
                   FROM work_logs
                   WHERE date >= ?
                   GROUP BY date""",
                (since_iso,),
            ).fetchall()
        res = {str(r["date"]): round(float(r["secs"]) / 3600.0, 2) for r in rows}
        self._cache[ck] = res
        return dict(res)

    def daily_work_hours(self, project_id: Optional[str], days: int = 7) -> list[tuple[str, float]]:
        by_date = self.daily_work_map(project_id=project_id, since_days=max(days + 2, 14))
        today = date.today()
        out: list[tuple[str, float]] = []
        for i in range(days - 1, -1, -1):
            d = (today - timedelta(days=i)).isoformat()
            out.append((d[5:], by_date.get(d, 0.0)))
        return out

    def work_logs_for_date(self, iso_date: str, project_id: Optional[str] = None) -> list[dict[str, Any]]:
        ck = ("work_logs_for_date", iso_date, project_id or "")
        if ck in self._cache:
            return list(self._cache[ck])
        if project_id:
            rows = self.conn.execute(
                "SELECT * FROM work_logs WHERE project_id = ? AND date = ? ORDER BY logged_at DESC",
                (project_id, iso_date),
            ).fetchall()
        else:
            rows = self.conn.execute(
                "SELECT * FROM work_logs WHERE date = ? ORDER BY logged_at DESC",
                (iso_date,),
            ).fetchall()
        res = [dict(r) for r in rows]
        self._cache[ck] = res
        return list(res)

    def record_pomodoro_session(
        self,
        project_id: str,
        task_id: str,
        task_title: str,
        seconds: int,
        kind: str = "work",
        work_date: Optional[str] = None,
    ) -> str:
        """Record a completed Pomodoro or Blackhole focus session and credit work_logs."""
        sid = new_id()
        d_iso = work_date or today_iso()
        secs = max(0, int(seconds))
        self.conn.execute(
            """INSERT INTO pomodoro_sessions
               (id, project_id, task_id, task_title, kind, seconds, date, completed_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (sid, project_id, task_id or "", task_title or "", kind, secs, d_iso, now_iso()),
        )
        if secs > 0 and project_id:
            self.add_task_work_seconds(project_id, task_id or "", secs, work_date=d_iso)
        else:
            self._commit()
        return sid

    def pomodoro_count_for_date(self, iso_date: str, project_id: Optional[str] = None) -> int:
        ck = ("pomo_count_date", iso_date, project_id or "")
        if ck in self._cache:
            return int(self._cache[ck])
        if project_id:
            row = self.conn.execute(
                "SELECT COUNT(*) AS cnt FROM pomodoro_sessions WHERE project_id = ? AND date = ? AND kind = 'work'",
                (project_id, iso_date),
            ).fetchone()
        else:
            row = self.conn.execute(
                "SELECT COUNT(*) AS cnt FROM pomodoro_sessions WHERE date = ? AND kind = 'work'",
                (iso_date,),
            ).fetchone()
        cnt = int(row["cnt"]) if row else 0
        self._cache[ck] = cnt
        return cnt

    def daily_task_breakdown(self, iso_date: str, project_id: Optional[str] = None) -> list[tuple[str, int]]:
        """Return ``[(task_title, total_seconds), ...]`` sorted descending for a given date."""
        ck = ("daily_task_breakdown", iso_date, project_id or "")
        if ck in self._cache:
            return list(self._cache[ck])
        if project_id:
            rows = self.conn.execute(
                """SELECT wl.task_id, COALESCE(t.title, '') AS title, COALESCE(SUM(wl.seconds), 0) AS secs
                   FROM work_logs wl
                   LEFT JOIN tasks t ON t.id = wl.task_id
                   WHERE wl.project_id = ? AND wl.date = ?
                   GROUP BY wl.task_id
                   ORDER BY secs DESC""",
                (project_id, iso_date),
            ).fetchall()
        else:
            rows = self.conn.execute(
                """SELECT wl.task_id, COALESCE(t.title, '') AS title, COALESCE(SUM(wl.seconds), 0) AS secs
                   FROM work_logs wl
                   LEFT JOIN tasks t ON t.id = wl.task_id
                   WHERE wl.date = ?
                   GROUP BY wl.task_id
                   ORDER BY secs DESC""",
                (iso_date,),
            ).fetchall()
        out: list[tuple[str, int]] = []
        for r in rows:
            secs = int(r["secs"])
            if secs <= 0:
                continue
            label = str(r["title"]).strip() or "General Focus"
            out.append((label, secs))
        self._cache[ck] = out
        return list(out)

    # --- Per-Project Node Editor Graph Persistence ---
    def get_repo_graph_state(self, project_id: str) -> dict[str, Any]:
        raw = self.get_setting(f"proj:{project_id}:node_graph", "")
        if raw:
            try:
                data = json.loads(raw)
                if isinstance(data, dict):
                    return data
            except Exception:
                pass
        return {"positions": {}, "custom_nodes": [], "custom_links": []}

    def set_repo_graph_state(self, project_id: str, data: dict[str, Any]) -> None:
        self.set_setting(f"proj:{project_id}:node_graph", json.dumps(data, ensure_ascii=False))

    # --- Settings & Backup ---
    def get_setting(self, key: str, default: str = "") -> str:
        ck = ("setting", key)
        if ck in self._cache:
            val = self._cache[ck]
            return default if val is None else str(val)
        row = self.conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        val = str(row["value"]) if row else None
        self._cache[ck] = val
        return default if val is None else val

    def set_setting(self, key: str, value: str) -> None:
        cur = self.get_setting(key, "__MISSING__")
        if cur == value:
            return
        self.conn.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )
        self._commit()

    def export_backup_json(self, target: Path) -> Path:
        payload = {
            "schema_version": 2,
            **{
                table: [dict(r) for r in self.conn.execute(f"SELECT * FROM {table}")]
                for table in ("task_preferences", "habits", "habit_checks", "checklist_links", "imported_files")
            },
            "exported_at": now_iso(),
            "projects": self.list_projects(),
            "tasks": [dict(r) for r in self.conn.execute("SELECT * FROM tasks").fetchall()],
            "notes": [dict(r) for r in self.conn.execute("SELECT * FROM notes").fetchall()],
            "work_logs": [dict(r) for r in self.conn.execute("SELECT * FROM work_logs").fetchall()],
            "pomodoro_sessions": [dict(r) for r in self.conn.execute("SELECT * FROM pomodoro_sessions").fetchall()],
            "settings": {
                r["key"]: r["value"]
                for r in self.conn.execute("SELECT key, value FROM settings").fetchall()
            },
        }
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        return target
