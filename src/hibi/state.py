from __future__ import annotations

from dataclasses import dataclass, field
import time
from typing import Any, Optional

import nexa as ui

from .customization import (
    BUILTIN_PRESET_MAP,
    DENSITY_PRESETS,
    RADIUS_PRESETS,
    CustomTheme,
    dump_custom_themes_json,
    parse_custom_themes_json,
    slugify_theme_id,
)
from .db import Database, PERSONAL_PROJECT_ID
from .git_info import GitAsyncJob, GitStats, inspect_repo, start_git_async_job
from .i18n import tr
from .pomodoro import PomodoroEngine


ACCENT_MAP: dict[str, ui.Accent] = {
    "blue": ui.Accent.BLUE,
    "violet": ui.Accent.VIOLET,
    "green": ui.Accent.GREEN,
    "amber": ui.Accent.AMBER,
    "orange": ui.Accent.ORANGE,
    "coral": ui.Accent.CORAL,
    "rose": ui.Accent.ROSE,
    "neutral": ui.Accent.NEUTRAL,
}


WORK_HEATMAP_PRESETS: list[tuple[str, str]] = [
    ("Emerald", "#10b981"),
    ("Cyan", "#06b6d4"),
    ("Amber", "#f59e0b"),
    ("Violet", "#8b5cf6"),
    ("Rose", "#f43f5e"),
    ("Sky", "#3b82f6"),
]


def color_to_hex(c: ui.Color) -> str:
    return f"#{int(c.r):02x}{int(c.g):02x}{int(c.b):02x}"


def hex_to_color(hex_str: str, fallback: str = "#10b981") -> ui.Color:
    try:
        return ui.Color.hex(hex_str.strip())
    except Exception:
        return ui.Color.hex(fallback)


@dataclass
class WorkTimer:
    """Live Work Time tracker for active tasks and project sessions."""
    running: bool = False
    task_id: str = ""
    task_title: str = ""
    started_at: float = 0.0
    accumulated: float = 0.0

    def elapsed_seconds(self) -> int:
        extra = (time.monotonic() - self.started_at) if self.running else 0.0
        return max(0, int(self.accumulated + extra))


@dataclass
class HibiState:
    db: Database = field(default_factory=Database)
    active_project_id: str = ""
    current_view: str = "dashboard"
    theme: str = "dark"          # "dark" | "light" | "system"
    accent: str = "blue"
    language: str = "en"         # "en" | "fa"
    work_heatmap_hex: str = "#10b981"
    daily_goal_hours: float = 4.0

    git_stats: GitStats = field(default_factory=GitStats)
    timer: WorkTimer = field(default_factory=WorkTimer)
    pomodoro: PomodoroEngine = field(init=False)

    workspace_day: str = ""
    workspace_tab: int = 0
    font_scale: float = 1.0
    ui_font: str = ""
    rtl_font: str = ""
    mono_font: str = ""
    corner_radius: str = "default"
    ui_density: str = "default"
    ui_motion: float = 1.0
    sidebar_width: int = 242
    custom_themes: list[CustomTheme] = field(default_factory=list)
    preview_theme: Optional[CustomTheme] = None
    settings_tab_request: int = -1

    # Sub-view navigation targets (addressable from Command Palette)
    pomo_tab: int = 0            # 0=Pomodoro Stage, 1=Focus Profile
    pomo_task_id: str = ""       # Selected task ID on Pomodoro Start Screen
    tasks_tab: int = 0           # 0=Todo, 1=Kanban, 2=Gantt, 3=Calendar
    git_tab: int = 0             # 0=Changes & Branches, 1=Commit Log, 2=Blame & Console
    notes_mode: int = 1          # 0=Editor, 1=Split, 2=Reader
    selected_note_id: str = ""
    selected_task_id: str = ""

    # Command palette & cross-view triggers
    cmd_palette_open: bool = False
    trigger_save_note: bool = False
    trigger_format_note: bool = False
    trigger_save_git_editor: bool = False

    # Markdown LSP preferences
    markdown_lsp_enabled: bool = True
    markdown_lsp_cmd: str = ""

    # Non-blocking Git network/refresh state (Fetch / Pull / Push)
    git_job: Optional[GitAsyncJob] = None
    git_last_sync: Optional[tuple[str, bool, float, str]] = None
    git_console_events: list[tuple[str, bool, str]] = field(default_factory=list)

    pending_toast: Optional[tuple[str, ui.Tone]] = None

    def __post_init__(self) -> None:
        from .workspace import Workspace
        self.workspace = Workspace(self.db)
        try:
            self.font_scale = max(0.8, min(1.6, float(self.db.get_setting("font_scale", "1.0"))))
        except ValueError:
            self.font_scale = 1.0
        self.ui_font = self.db.get_setting("ui_font", "")
        self.rtl_font = self.db.get_setting("rtl_font", "")
        self.mono_font = self.db.get_setting("mono_font", "")
        cr = self.db.get_setting("corner_radius", "default")
        self.corner_radius = cr if cr in RADIUS_PRESETS else "default"
        dn = self.db.get_setting("ui_density", "default")
        self.ui_density = dn if dn in DENSITY_PRESETS else "default"
        try:
            self.ui_motion = max(0.0, min(1.6, float(self.db.get_setting("ui_motion", "1.0"))))
        except ValueError:
            self.ui_motion = 1.0
        try:
            self.sidebar_width = max(200, min(310, int(float(self.db.get_setting("sidebar_width", "242")))))
        except ValueError:
            self.sidebar_width = 242
        self.markdown_lsp_enabled = self.db.get_setting("markdown_lsp_enabled", "1") != "0"
        self.markdown_lsp_cmd = self.db.get_setting("markdown_lsp_cmd", "")
        self.custom_themes = parse_custom_themes_json(self.db.get_setting("custom_themes", "[]"))

        self.pomodoro = PomodoroEngine(self.db)
        raw_theme = self.db.get_setting("theme", "dark")
        known_custom = {t.id for t in self.custom_themes}
        if raw_theme in ("dark", "light", "system") or raw_theme in BUILTIN_PRESET_MAP or raw_theme in known_custom:
            self.theme = raw_theme
        else:
            self.theme = "dark"
        self.accent = self.db.get_setting("accent", "blue")
        self.language = self.db.get_setting("language", "en")
        self.work_heatmap_hex = self.db.get_setting("work_heatmap_color", "#10b981")
        try:
            self.daily_goal_hours = max(0.5, min(16.0, float(self.db.get_setting("daily_goal_hours", "4.0"))))
        except ValueError:
            self.daily_goal_hours = 4.0

        last_proj = self.db.get_setting("active_project_id", "")
        projects = self.db.list_projects()
        valid_ids = {p["id"] for p in projects}
        if last_proj in valid_ids:
            self.select_project(last_proj)

    @property
    def active_custom_theme(self) -> Optional[CustomTheme]:
        if self.preview_theme is not None:
            return self.preview_theme
        if self.theme in BUILTIN_PRESET_MAP:
            return BUILTIN_PRESET_MAP[self.theme]
        for ct in self.custom_themes:
            if ct.id == self.theme:
                return ct
        return None

    @property
    def is_light_effective(self) -> bool:
        ct = self.active_custom_theme
        if ct is not None:
            return ct.mode == "light"
        return self.theme == "light"

    @property
    def is_rtl(self) -> bool:
        return self.language == "fa"

    @property
    def direction(self) -> ui.TextDirection:
        return ui.TextDirection.RTL if self.is_rtl else ui.TextDirection.LTR

    @property
    def work_heatmap_color(self) -> ui.Color:
        return hex_to_color(self.work_heatmap_hex)

    @property
    def work_heatmap_display_color(self) -> ui.Color:
        """Display variant of the work-heatmap color for decorative reads.

        While a Pomodoro session is live the whole app goes Pomodorus
        monochrome, so every decorative color read (KPI sparks, card icons,
        heatmap cells, chart series) collapses to grey. The real
        user-chosen color stays available for the pickers/presets.
        """
        if self.pomodoro.is_active:
            return ui.Color(163, 163, 163, 255)
        return self.work_heatmap_color

    def set_work_heatmap_color(self, c: ui.Color) -> None:
        hx = color_to_hex(c)
        if hx != self.work_heatmap_hex:
            self.work_heatmap_hex = hx
            self.db.set_setting("work_heatmap_color", hx)

    def set_language(self, lang: str) -> None:
        code = "fa" if lang == "fa" else "en"
        if code != self.language:
            self.language = code
            self.db.set_setting("language", code)

    def set_theme(self, mode: str) -> None:
        known_custom = {t.id for t in self.custom_themes}
        if mode in ("dark", "light", "system") or mode in BUILTIN_PRESET_MAP or mode in known_custom:
            self.preview_theme = None
            if mode != self.theme:
                self.theme = mode
                self.db.set_setting("theme", mode)

    def save_custom_theme(self, theme: CustomTheme, *, activate: bool = True) -> CustomTheme:
        norm = theme.normalized()
        tid = norm.id if norm.id.startswith("custom:") else slugify_theme_id(norm.name)
        saved = CustomTheme.from_dict({**norm.to_export_dict(), "id": tid}, builtin=False)
        updated = False
        new_list: list[CustomTheme] = []
        for existing in self.custom_themes:
            if existing.id == saved.id:
                new_list.append(saved)
                updated = True
            else:
                new_list.append(existing)
        if not updated:
            new_list.append(saved)
        self.custom_themes = new_list
        self.db.set_setting("custom_themes", dump_custom_themes_json(self.custom_themes))
        self.preview_theme = None
        if activate:
            self.theme = saved.id
            self.db.set_setting("theme", saved.id)
        return saved

    def delete_custom_theme(self, theme_id: str) -> bool:
        before = len(self.custom_themes)
        self.custom_themes = [t for t in self.custom_themes if t.id != theme_id]
        if len(self.custom_themes) == before:
            return False
        self.db.set_setting("custom_themes", dump_custom_themes_json(self.custom_themes))
        if self.preview_theme is not None and self.preview_theme.id == theme_id:
            self.preview_theme = None
        if self.theme == theme_id:
            self.theme = "dark"
            self.db.set_setting("theme", "dark")
        return True

    def set_ui_font(self, spec: str) -> None:
        clean = (spec or "").strip()
        if clean != self.ui_font:
            self.ui_font = clean
            self.db.set_setting("ui_font", clean)

    def set_rtl_font(self, spec: str) -> None:
        clean = (spec or "").strip()
        if clean != self.rtl_font:
            self.rtl_font = clean
            self.db.set_setting("rtl_font", clean)

    def set_mono_font(self, spec: str) -> None:
        clean = (spec or "").strip()
        if clean != self.mono_font:
            self.mono_font = clean
            self.db.set_setting("mono_font", clean)

    def set_corner_radius(self, preset: str) -> None:
        if preset in RADIUS_PRESETS and preset != self.corner_radius:
            self.corner_radius = preset
            self.db.set_setting("corner_radius", preset)

    def set_ui_density(self, preset: str) -> None:
        if preset in DENSITY_PRESETS and preset != self.ui_density:
            self.ui_density = preset
            self.db.set_setting("ui_density", preset)

    def set_ui_motion(self, value: float) -> None:
        clamped = round(max(0.0, min(1.6, float(value))), 2)
        if abs(clamped - self.ui_motion) > 0.005:
            self.ui_motion = clamped
            self.db.set_setting("ui_motion", str(clamped))

    @property
    def ui_scale(self) -> float:
        return self.font_scale

    @ui_scale.setter
    def ui_scale(self, value: float) -> None:
        self.set_ui_scale(value, toast=False)

    def set_ui_scale(self, value: float, *, toast: bool = False) -> float:
        clamped = round(max(0.8, min(1.6, float(value))), 2)
        if abs(clamped - self.font_scale) > 0.001:
            self.font_scale = clamped
            self.db.set_setting("font_scale", str(clamped))
        if toast:
            pct = int(round(self.font_scale * 100))
            self.notify(f"UI Scale: {pct}% ({self.font_scale:.2f}x)", ui.Tone.ACCENT)
        return self.font_scale

    def step_ui_scale(self, delta: Optional[float], *, toast: bool = True) -> float:
        target = 1.0 if delta is None else (self.font_scale + float(delta))
        return self.set_ui_scale(target, toast=toast)

    def set_markdown_lsp_enabled(self, enabled: bool) -> None:
        val = bool(enabled)
        if val != self.markdown_lsp_enabled:
            self.markdown_lsp_enabled = val
            self.db.set_setting("markdown_lsp_enabled", "1" if val else "0")

    def set_markdown_lsp_cmd(self, cmd: str) -> None:
        clean = (cmd or "").strip()
        if clean != self.markdown_lsp_cmd:
            self.markdown_lsp_cmd = clean
            self.db.set_setting("markdown_lsp_cmd", clean)

    def set_sidebar_width(self, px: int) -> None:
        clamped = max(200, min(310, int(px)))
        if clamped != self.sidebar_width:
            self.sidebar_width = clamped
            self.db.set_setting("sidebar_width", str(clamped))

    def reset_appearance_defaults(self) -> None:
        self.preview_theme = None
        self.set_theme("dark")
        self.set_accent("blue")
        self.set_ui_font("")
        self.set_rtl_font("")
        self.set_mono_font("")
        self.set_corner_radius("default")
        self.set_ui_density("default")
        self.set_ui_motion(1.0)
        self.set_sidebar_width(242)
        if abs(self.font_scale - 1.0) > 0.001:
            self.font_scale = 1.0
            self.db.set_setting("font_scale", "1.0")

    def set_accent(self, acc: str) -> None:
        if acc in ACCENT_MAP:
            self.accent = acc
            self.db.set_setting("accent", acc)

    def set_daily_goal_hours(self, hrs: float) -> None:
        clamped = round(max(0.5, min(16.0, float(hrs))), 1)
        if clamped != self.daily_goal_hours:
            self.daily_goal_hours = clamped
            self.db.set_setting("daily_goal_hours", str(clamped))

    @property
    def active_project(self) -> Optional[dict[str, Any]]:
        if not self.active_project_id:
            return None
        for p in self.db.list_projects():
            if p["id"] == self.active_project_id:
                return p
        return None

    def select_project(self, project_id: str) -> None:
        if self.timer.running or self.timer.accumulated > 0:
            self.stop_and_log_work()
        if self.pomodoro.session is not None and self.pomodoro.session.is_blackhole:
            self.pomodoro.stop_blackhole()
        self.active_project_id = project_id
        self.pomo_task_id = ""
        self.selected_note_id = ""
        self.selected_task_id = ""
        self.db.set_setting("active_project_id", project_id)
        if project_id:
            self.db.touch_project(project_id)
            self.refresh_git()
        else:
            self.git_stats = GitStats()

    def refresh_git(self) -> None:
        proj = self.active_project
        # Empty repo_path (the Personal workspace) must never inspect the CWD —
        # Path("") resolves to "." and would scrape whatever folder Hibi launched in.
        if proj and proj["repo_path"]:
            self.git_stats = inspect_repo(proj["repo_path"])
        else:
            self.git_stats = GitStats()

    def start_git_op(
        self,
        kind: str,
        *,
        rebase: bool = False,
        upstream_branch: str = "",
    ) -> bool:
        """Start a non-blocking Git network/refresh operation so the UI never freezes."""
        if self.git_job is not None and not self.git_job.is_done():
            return False
        proj = self.active_project
        if not proj or not proj["repo_path"]:
            return False
        self.git_last_sync = None
        self.git_job = start_git_async_job(
            kind,
            proj["id"],
            proj["repo_path"],
            rebase=rebase,
            upstream_branch=upstream_branch,
        )
        return True

    def cancel_git_op(self) -> None:
        if self.git_job is not None:
            self.git_job.cancel()

    def poll_git_job(self) -> bool:
        """Poll active background Git job on the UI thread; returns True while animating."""
        now = time.monotonic()
        if self.git_job is not None:
            snap = self.git_job.snapshot()
            if not snap["done"]:
                return True
            self.git_job = None
            if not snap["cancelled"] and snap["fresh_stats"] is not None and self.active_project_id == snap["project_id"]:
                self.git_stats = snap["fresh_stats"]
            if snap["command_display"]:
                body = snap["log_output"] or snap["message"]
                self.git_console_events.append((snap["command_display"], bool(snap["ok"]), body))
                if len(self.git_console_events) > 24:
                    self.git_console_events = self.git_console_events[-24:]
            if snap["cancelled"]:
                self.notify(snap["message"], ui.Tone.INFO)
            else:
                self.git_last_sync = (snap["kind"], bool(snap["ok"]), now, snap["message"])
                self.notify(snap["message"], ui.Tone.SUCCESS if snap["ok"] else ui.Tone.DANGER)
                return True
            return False

        if self.git_last_sync is not None:
            _, _, finished_at, _ = self.git_last_sync
            if now - finished_at < 2.2:
                return True
            self.git_last_sync = None
        return False

    def open_personal_workspace(self) -> None:
        """Open the reserved Personal workspace (seeding it if needed)."""
        self.db.ensure_personal_workspace()
        self.select_project(PERSONAL_PROJECT_ID)
        self.current_view = "dashboard"

    # --- Work Time Tracker ---
    def start_work(self, task_id: str = "", task_title: str = "") -> None:
        if self.timer.running and self.timer.task_id == task_id:
            return
        if self.timer.running or self.timer.accumulated > 0:
            self.stop_and_log_work()
        label = task_title or tr(self, "project_work")
        self.timer = WorkTimer(
            running=True,
            task_id=task_id,
            task_title=label,
            started_at=time.monotonic(),
            accumulated=0.0,
        )

    def pause_work(self) -> None:
        if self.timer.running:
            self.timer.accumulated += time.monotonic() - self.timer.started_at
            self.timer.running = False

    def resume_work(self) -> None:
        if not self.timer.running:
            if not self.timer.task_title:
                self.timer.task_title = tr(self, "project_work")
            self.timer.started_at = time.monotonic()
            self.timer.running = True

    def stop_and_log_work(self) -> None:
        secs = self.timer.elapsed_seconds()
        if secs > 0 and self.active_project_id:
            self.db.add_task_work_seconds(self.active_project_id, self.timer.task_id, secs)
            self.notify(f"{tr(self, 'work_logged')}: {format_duration(secs)}", ui.Tone.SUCCESS)
        self.timer = WorkTimer()

    def start_pomodoro(self, task_id: str = "", task_title: str = "", open_view: bool = True) -> None:
        if not self.active_project_id:
            return
        if self.pomodoro.session is None:
            label = task_title or tr(self, "project_work")
            self.pomo_task_id = task_id
            if self.pomodoro.blackhole_mode:
                self.pomodoro.start_blackhole(self.active_project_id, task_id=task_id, task_title=label)
            else:
                self.pomodoro.start_work(self.active_project_id, task_id=task_id, task_title=label)
        if open_view:
            self.pomo_tab = 0
            self.current_view = "pomodoro"

    def notify(self, message: str, tone: ui.Tone = ui.Tone.ACCENT) -> None:
        self.pending_toast = (message, tone)


def format_duration(seconds: int) -> str:
    hrs, rem = divmod(max(0, int(seconds)), 3600)
    mins, secs = divmod(rem, 60)
    if hrs > 0:
        return f"{hrs}h {mins:02d}m {secs:02d}s"
    return f"{mins:02d}:{secs:02d}"
