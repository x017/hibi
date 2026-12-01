from __future__ import annotations

import os
import sqlite3
from datetime import date, datetime
from pathlib import Path
from typing import Any, Optional
import uuid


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


class Database:
    def __init__(self, path: Optional[Path] = None) -> None:
        self.path = path or default_db_path()
        self.conn = sqlite3.connect(str(self.path))
        self.conn.row_factory = sqlite3.Row
        self._init_schema()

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
                category TEXT NOT NULL DEFAULT 'General',
                col TEXT NOT NULL DEFAULT 'todo',
                work_seconds INTEGER NOT NULL DEFAULT 0,
                start_offset_days INTEGER NOT NULL DEFAULT 0,
                duration_days INTEGER NOT NULL DEFAULT 3,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS notes (
                id TEXT PRIMARY KEY,
                project_id TEXT NOT NULL,
                title TEXT NOT NULL,
                folder TEXT NOT NULL DEFAULT 'General',
                content TEXT NOT NULL DEFAULT '',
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

            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            """
        )
        self.conn.commit()

    # --- Projects ---
    def list_projects(self) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM projects ORDER BY last_opened_at DESC"
        ).fetchall()
        return [dict(r) for r in rows]

    def add_project(self, name: str, repo_path: str, github_url: str = "") -> str:
        pid = new_id()
        ts = now_iso()
        self.conn.execute(
            "INSERT INTO projects (id, name, repo_path, github_url, created_at, last_opened_at) VALUES (?, ?, ?, ?, ?, ?)",
            (pid, name.strip(), repo_path.strip(), github_url.strip(), ts, ts),
        )
        self.conn.commit()
        return pid

    def touch_project(self, project_id: str) -> None:
        self.conn.execute(
            "UPDATE projects SET last_opened_at = ? WHERE id = ?",
            (now_iso(), project_id),
        )
        self.conn.commit()

    def delete_project(self, project_id: str) -> None:
        self.conn.execute("DELETE FROM tasks WHERE project_id = ?", (project_id,))
        self.conn.execute("DELETE FROM notes WHERE project_id = ?", (project_id,))
        self.conn.execute("DELETE FROM work_logs WHERE project_id = ?", (project_id,))
        self.conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))
        self.conn.commit()

    # --- Tasks ---
    def list_tasks(self, project_id: str) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM tasks WHERE project_id = ? ORDER BY created_at DESC",
            (project_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    def add_task(
        self,
        project_id: str,
        title: str,
        priority: str = "medium",
        due_date: str = "",
        category: str = "General",
        col: str = "todo",
        duration_days: int = 3,
    ) -> str:
        tid = new_id()
        self.conn.execute(
            """INSERT INTO tasks
               (id, project_id, title, priority, due_date, category, col, completed, duration_days, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (tid, project_id, title.strip(), priority, due_date.strip(), category.strip() or "General", col, 1 if col == "done" else 0, max(1, duration_days), now_iso()),
        )
        self.conn.commit()
        return tid

    def toggle_task(self, task_id: str) -> None:
        row = self.conn.execute("SELECT completed FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if not row:
            return
        new_done = 0 if row["completed"] else 1
        new_col = "done" if new_done else "todo"
        self.conn.execute("UPDATE tasks SET completed = ?, col = ? WHERE id = ?", (new_done, new_col, task_id))
        self.conn.commit()

    def move_task_column(self, task_id: str, col: str) -> None:
        done = 1 if col == "done" else 0
        self.conn.execute("UPDATE tasks SET col = ?, completed = ? WHERE id = ?", (col, done, task_id))
        self.conn.commit()

    def add_task_work_seconds(self, project_id: str, task_id: str, seconds: int) -> None:
        if seconds <= 0:
            return
        if task_id:
            self.conn.execute(
                "UPDATE tasks SET work_seconds = work_seconds + ? WHERE id = ?",
                (seconds, task_id),
            )
        self.conn.execute(
            "INSERT INTO work_logs (id, project_id, task_id, seconds, date, logged_at) VALUES (?, ?, ?, ?, ?, ?)",
            (new_id(), project_id, task_id, seconds, today_iso(), now_iso()),
        )
        self.conn.commit()

    def delete_task(self, task_id: str) -> None:
        self.conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
        self.conn.commit()

    # --- Notes ---
    def list_notes(self, project_id: str) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM notes WHERE project_id = ? ORDER BY updated_at DESC",
            (project_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    def add_note(self, project_id: str, title: str = "Untitled", folder: str = "General", content: str = "") -> str:
        nid = new_id()
        self.conn.execute(
            "INSERT INTO notes (id, project_id, title, folder, content, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
            (nid, project_id, title.strip() or "Untitled", folder.strip() or "General", content, now_iso()),
        )
        self.conn.commit()
        return nid

    def update_note(self, note_id: str, title: str, folder: str, content: str) -> None:
        self.conn.execute(
            "UPDATE notes SET title = ?, folder = ?, content = ?, updated_at = ? WHERE id = ?",
            (title.strip() or "Untitled", folder.strip() or "General", content, now_iso(), note_id),
        )
        self.conn.commit()

    def delete_note(self, note_id: str) -> None:
        self.conn.execute("DELETE FROM notes WHERE id = ?", (note_id,))
        self.conn.commit()

    # --- Work Logs / Performance ---
    def project_total_work_seconds(self, project_id: str) -> int:
        row = self.conn.execute(
            "SELECT COALESCE(SUM(seconds), 0) AS total FROM work_logs WHERE project_id = ?",
            (project_id,),
        ).fetchone()
        return int(row["total"]) if row else 0

    def daily_work_hours(self, project_id: str, days: int = 7) -> list[tuple[str, float]]:
        rows = self.conn.execute(
            """SELECT date, COALESCE(SUM(seconds), 0) AS secs
               FROM work_logs
               WHERE project_id = ?
               GROUP BY date
               ORDER BY date DESC
               LIMIT ?""",
            (project_id, days),
        ).fetchall()
        by_date = {r["date"]: round(r["secs"] / 3600.0, 2) for r in rows}
        from datetime import timedelta
        today = date.today()
        out = []
        for i in range(days - 1, -1, -1):
            d = (today - timedelta(days=i)).isoformat()
            out.append((d[5:], by_date.get(d, 0.0)))
        return out

    # --- Settings ---
    def get_setting(self, key: str, default: str = "") -> str:
        row = self.conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else default

    def set_setting(self, key: str, value: str) -> None:
        self.conn.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )
        self.conn.commit()
