"""Hibi CLI; no GUI/window is initialized unless explicitly requested."""
from __future__ import annotations

import argparse
from datetime import date, datetime, timedelta
import json
from pathlib import Path
import sqlite3
import sys
import time

from .db import Database, PERSONAL_PROJECT_ID, default_db_path, new_id
from .workspace import Workspace


def _project(db: Database, name: str | None) -> str:
    if not name:
        return PERSONAL_PROJECT_ID
    matches = [p['id'] for p in db.list_projects() if p['id'] == name or p['name'] == name]
    if len(matches) != 1:
        raise ValueError('Choose a unique project name or its full ID (hibi projects).')
    return matches[0]


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog='hibi', description='Hibi 日々 · tasks, notes, focus, and daily reflection')
    p.add_argument('--project', help='Project ID or exact name; defaults to Personal')
    p.add_argument('--db', type=Path, default=None, help=argparse.SUPPRESS)
    sub = p.add_subparsers(dest='command')
    sub.add_parser('projects', help='List project IDs and names')
    a = sub.add_parser('add', help='Quick add: "Buy milk tomorrow !high #errand"')
    a.add_argument('text')
    a = sub.add_parser('start', help='Start a persistent CLI work timer')
    a.add_argument('task_id', nargs='?', default='')
    sub.add_parser('stop', help='Stop and log the CLI timer (survives shell exits)')
    sub.add_parser('status', help='Show the CLI timer')
    for cmd in ('journal', 'digest'):
        a = sub.add_parser(cmd, help='Create/open a daily journal or 7-day digest note')
        a.add_argument('--date', default=date.today().isoformat())
    a = sub.add_parser('import', help='Recursively import a Markdown/Obsidian folder')
    a.add_argument('folder', type=Path)
    a = sub.add_parser('backup', help='Consistent SQLite snapshot')
    a.add_argument('target', type=Path)
    a = sub.add_parser('restore', help='Restore snapshot; CLOSE HIBI EVERYWHERE first')
    a.add_argument('source', type=Path)
    a.add_argument('--yes', action='store_true', help='Confirm replacing local data (safety backup retained)')
    a = sub.add_parser('sync', help='Explicit private Git snapshot exchange, no live database merge')
    a.add_argument('folder', type=Path)
    a.add_argument('action', choices=('push', 'pull'))
    sub.add_parser('capture', help='Small quick-capture popup (requires system Tk)')
    sub.add_parser('tray', help='Optional system tray and Ctrl+Alt+H capture (desktop extra)')
    return p


def main(argv=None) -> int:
    args = parser().parse_args(argv)
    if args.command is None:
        from .app import main as gui
        gui()
        return 0
    db_path = args.db or default_db_path()
    if args.command == 'restore':
        if not args.yes:
            parser().error('Restore requires --yes. Close Hibi on every machine first.')
        from .integrations import restore_snapshot
        try:
            restore_snapshot(args.source, db_path)
            print(f'Restored. Previous data: {db_path}.before-restore')
            return 0
        except (ValueError, OSError, sqlite3.Error) as exc:
            print(str(exc), file=sys.stderr)
            return 1
    if args.command == 'tray':
        from .desktop import tray
        return tray()
    if args.command == 'capture':
        from .desktop import capture
        return capture(args.project)
    db = Database(db_path)
    workspace = Workspace(db)
    try:
        pid = _project(db, args.project)
        cmd = args.command
        if cmd == 'projects':
            for p in db.list_projects():
                print(p['id'] + '\t' + p['name'])
        elif cmd == 'add':
            print(workspace.quick_add(pid, args.text))
        elif cmd == 'start':
            if db.get_setting('cli_timer', ''):
                raise ValueError('A CLI timer is already running. Use hibi stop first.')
            if args.task_id:
                task = db.get_task(args.task_id)
                if not task or task['project_id'] != pid:
                    raise ValueError('Task must belong to the selected project.')
            db.set_setting('cli_timer', json.dumps(dict(project_id=pid, task_id=args.task_id, started=time.time())))
            print('Timer started. Run hibi stop to log it.')
        elif cmd in ('stop', 'status'):
            timer = json.loads(db.get_setting('cli_timer', 'null'))
            if not timer:
                raise ValueError('No CLI timer is running.')
            seconds = max(0, int(time.time() - timer['started']))
            print(f'{seconds // 60} min {seconds % 60} sec · {timer["project_id"]}')
            if cmd == 'stop':
                # Split at local midnight so multi-day timers land on the right dates.
                cursor = datetime.fromtimestamp(timer['started'])
                end = datetime.now()
                if end <= cursor:
                    end = cursor + timedelta(seconds=1)
                logged_any = False
                while cursor < end:
                    midnight = datetime.combine(cursor.date() + timedelta(days=1), datetime.min.time())
                    boundary = min(midnight, end)
                    secs = int(boundary.timestamp() - cursor.timestamp())
                    if secs <= 0 and not logged_any and boundary == end:
                        secs = 1
                    if secs > 0:
                        logged_any = True
                        db.conn.execute(
                            'INSERT INTO work_logs VALUES(?,?,?,?,?,?)',
                            (
                                new_id(),
                                timer['project_id'],
                                timer['task_id'],
                                secs,
                                cursor.date().isoformat(),
                                cursor.isoformat(timespec='seconds'),
                            ),
                        )
                        if timer['task_id']:
                            db.conn.execute(
                                'UPDATE tasks SET work_seconds=work_seconds+? WHERE id=?',
                                (secs, timer['task_id']),
                            )
                    cursor = boundary
                db.conn.execute("DELETE FROM settings WHERE key='cli_timer'")
                db._commit()
        elif cmd in ('journal', 'digest'):
            print(workspace.save_review(pid, date.fromisoformat(args.date), weekly=cmd == 'digest'))
        elif cmd == 'import':
            added, skipped = workspace.import_folder(pid, args.folder)
            print(f'Imported {added}; skipped {skipped}.')
        elif cmd == 'backup':
            from .integrations import snapshot
            print(snapshot(db, args.target))
        elif cmd == 'sync':
            from .integrations import sync_snapshot
            print(sync_snapshot(db, args.folder, args.action))
    except (ValueError, OSError, RuntimeError, sqlite3.Error) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    finally:
        db.conn.close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
