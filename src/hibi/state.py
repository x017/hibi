from __future__ import annotations

import time
from typing import Optional

import nexa as ui

from hibi.db import Database
from hibi.git_info import GitRepoStats, inspect_repo


ACCENT_MAP = {
    "blue": ui.Accent.BLUE,
    "violet": ui.Accent.VIOLET,
    "rose": ui.Accent.ROSE,
    "coral": ui.Accent.CORAL,
    "orange": ui.Accent.ORANGE,
    "amber": ui.Accent.AMBER,
    "green": ui.Accent.GREEN,
    "neutral": ui.Accent.NEUTRAL,
}


class WorkTimer:
    """Live working-hours timer ('timeplay') for a project or specific task."""

    def __init__(self, state: HibiState) -> None:
        self.state = state
        self.running: bool = False
        self.task_id: str = ""
        self.task_title: str = ""
        self.elapsed_seconds: int = 0
        self.last_tick: float = time.monotonic()

    def start(self, task_id: str = "", task_title: str = "") -> None:
        if self.running and self.task_id == task_id:
            return
        if self.elapsed_seconds > 0:
            self.flush()
        self.task_id = task_id
        self.task_title = task_title or "Project Work"
        self.elapsed_seconds = 0
        self.running = True
        self.last_tick = time.monotonic()

    def pause(self) -> None:
        self.tick()
        self.running = False

    def stop_and_save(self) -> None:
        self.tick()
        self.running = False
        self.flush()

    def flush(self) -> None:
        if self.elapsed_seconds > 0 and self.state.active_project_id:
            self.state.db.add_task_work_seconds(
                self.state.active_project_id,
                self.task_id,
                self.elapsed_seconds,
            )
            self.elapsed_seconds = 0

    def tick(self) -> None:
        if not self.running:
            return
        now = time.monotonic()
        delta = int(now - self.last_tick)
        if delta >= 1:
            self.last_tick += delta
            self.elapsed_seconds += delta

    def formatted(self) -> str:
        hrs, rem = divmod(self.elapsed_seconds, 3600)
        mins, secs = divmod(rem, 60)
        return f"{hrs:02d}:{mins:02d}:{secs:02d}"


def format_duration(seconds: int) -> str:
    hrs, rem = divmod(max(0, seconds), 3600)
    mins = rem // 60
    if hrs > 0:
        return f"{hrs}h {mins}m"
    return f"{mins}m"


class HibiState:
    def __init__(self, db: Optional[Database] = None) -> None:
        self.db = db or Database()
        self.route: str = "startup"
        self.active_project_id: str = ""
        self.git_stats: GitRepoStats = GitRepoStats()
        self.work_timer = WorkTimer(self)
        self.toast_message: Optional[str] = None

    @property
    def theme(self) -> str:
        return self.db.get_setting("theme", "dark")

    @theme.setter
    def theme(self, value: str) -> None:
        self.db.set_setting("theme", value)

    @property
    def accent(self) -> str:
        return self.db.get_setting("accent", "blue")

    @accent.setter
    def accent(self, value: str) -> None:
        self.db.set_setting("accent", value)

    def notify(self, message: str) -> None:
        self.toast_message = message

    def active_project(self) -> Optional[dict]:
        if not self.active_project_id:
            return None
        for p in self.db.list_projects():
            if p["id"] == self.active_project_id:
                return p
        return None

    def open_project(self, project_id: str) -> None:
        self.work_timer.stop_and_save()
        self.active_project_id = project_id
        self.db.touch_project(project_id)
        proj = self.active_project()
        if proj:
            self.git_stats = inspect_repo(proj["repo_path"])
        else:
            self.git_stats = GitRepoStats()
        self.route = "dashboard"

    def refresh_git(self) -> None:
        proj = self.active_project()
        if proj:
            self.git_stats = inspect_repo(proj["repo_path"])
