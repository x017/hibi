from __future__ import annotations

from typing import Callable, Optional
import nexa as ui

from .git_info import git_stage_all
from .i18n import locale_manager, tr
from .state import ACCENT_MAP, HibiState, format_duration
from .views.dashboard import draw_dashboard
from .views.git_view import draw_git_view
from .views.notes import draw_notes
from .views.settings import draw_settings
from .views.startup import draw_startup
from .views.tasks import draw_tasks


NAV_KEYS: list[tuple[str, str, str]] = [
    ("dashboard", "nav_dashboard", ui.Icon.HOUSE),
    ("tasks", "nav_tasks", ui.Icon.CHECK),
    ("git", "nav_git", ui.Icon.GIT_BRANCH),
    ("notes", "nav_notes", ui.Icon.FILE_TEXT),
    ("settings", "nav_settings", ui.Icon.SETTINGS),
]


def _build_commands(state: HibiState) -> tuple[list[ui.Command], list[Callable[[], None]]]:
    commands: list[ui.Command] = []
    handlers: list[Callable[[], None]] = []

    def add(title: str, group: str, icon: str, fn: Callable[[], None], shortcut: Optional[str] = None) -> None:
        commands.append(ui.Command(title=title, group=group, icon=icon, shortcut=shortcut))
        handlers.append(fn)

    if state.active_project:
        add("Go to Dashboard", "Navigation", ui.Icon.HOUSE, lambda: setattr(state, "current_view", "dashboard"), "Ctrl+1")
        add(
            "Go to Work: Todo & Milestones",
            "Navigation",
            ui.Icon.CHECK,
            lambda: (setattr(state, "current_view", "tasks"), setattr(state, "tasks_tab", 0)),
            "Ctrl+2",
        )
        add(
            "Go to Work: Kanban Board",
            "Navigation",
            ui.Icon.CHECK,
            lambda: (setattr(state, "current_view", "tasks"), setattr(state, "tasks_tab", 1)),
        )
        add(
            "Go to Work: Gantt Timeline",
            "Navigation",
            ui.Icon.CALENDAR,
            lambda: (setattr(state, "current_view", "tasks"), setattr(state, "tasks_tab", 2)),
        )
        add(
            "Go to Work: Task Calendar",
            "Navigation",
            ui.Icon.CALENDAR,
            lambda: (setattr(state, "current_view", "tasks"), setattr(state, "tasks_tab", 3)),
        )
        add(
            "Go to Git: LazyGit Workbench",
            "Navigation",
            ui.Icon.GIT_BRANCH,
            lambda: (setattr(state, "current_view", "git"), setattr(state, "git_tab", 0)),
            "Ctrl+3",
        )
        add(
            "Go to Git: Commit Lane Graph",
            "Navigation",
            ui.Icon.GIT_BRANCH,
            lambda: (setattr(state, "current_view", "git"), setattr(state, "git_tab", 1)),
        )
        add(
            "Go to Git: Chronological Flow Graph (DAG)",
            "Navigation",
            ui.Icon.GIT_BRANCH,
            lambda: (setattr(state, "current_view", "git"), setattr(state, "git_tab", 2)),
        )
        add(
            "Go to Git: Blame & Console",
            "Navigation",
            ui.Icon.TERMINAL,
            lambda: (setattr(state, "current_view", "git"), setattr(state, "git_tab", 3)),
        )
        add(
            "Go to Notes Studio (Split View)",
            "Navigation",
            ui.Icon.FILE_TEXT,
            lambda: (setattr(state, "current_view", "notes"), setattr(state, "notes_mode", 1)),
            "Ctrl+4",
        )
        add(
            "Go to Notes Studio (Reader Mode)",
            "Navigation",
            ui.Icon.FILE_TEXT,
            lambda: (setattr(state, "current_view", "notes"), setattr(state, "notes_mode", 2)),
        )
        add("Go to Settings", "Navigation", ui.Icon.SETTINGS, lambda: setattr(state, "current_view", "settings"), "Ctrl+5")
        add("Switch Project / Launcher", "Navigation", ui.Icon.FOLDER_OPEN, lambda: state.select_project(""))

        # Work Time Actions
        if state.timer.running:
            add("Pause Work Time", "Work Time", ui.Icon.PAUSE, state.pause_work)
            add("Stop & Log Work Time", "Work Time", ui.Icon.SQUARE, state.stop_and_log_work)
        elif state.timer.accumulated > 0:
            add("Resume Work Time", "Work Time", ui.Icon.PLAY, state.resume_work)
            add("Stop & Log Work Time", "Work Time", ui.Icon.CHECK, state.stop_and_log_work)
        else:
            add("Start Work Time Session", "Work Time", ui.Icon.PLAY, lambda: state.start_work("", tr(state, "project_work")))

        pid = state.active_project["id"]
        repo_path = state.active_project["repo_path"]

        def _quick_note() -> None:
            nid = state.db.add_note(
                pid,
                title="Quick Note",
                folder="General",
                content="# Quick Note\n\n- [ ] Capture key ideas\n",
                tags=["docs"],
            )
            state.selected_note_id = nid
            state.current_view = "notes"

        def _quick_milestone() -> None:
            tid = state.db.add_task(
                pid,
                "New Project Milestone",
                priority="high",
                tags=["milestone"],
                description="### Milestone Steps\n- [ ] Design\n- [ ] Build\n- [ ] Ship\n",
                is_milestone=True,
                milestone_label="Milestone",
            )
            state.selected_task_id = tid
            state.current_view = "tasks"
            state.tasks_tab = 0

        add("Create New Markdown Note", "Actions", ui.Icon.PLUS, _quick_note)
        add("Save Current Note", "Actions", ui.Icon.CHECK, lambda: setattr(state, "trigger_save_note", True), "Ctrl+S")
        add("Create New Milestone Task", "Actions", ui.Icon.FLAG, _quick_milestone)
        add("Refresh Git Status & History", "Git", ui.Icon.REFRESH_CW, state.refresh_git)
        add(
            "Stage All Git Working Changes",
            "Git",
            ui.Icon.PLUS,
            lambda: (git_stage_all(repo_path), state.refresh_git(), state.notify("Staged all changes", ui.Tone.SUCCESS)),
        )

        for note in state.db.list_notes(pid)[:6]:
            nid = note["id"]
            ntitle = note["title"]
            add(
                f"Open Note: {ntitle}",
                "Notes",
                ui.Icon.FILE_TEXT,
                lambda target=nid: (setattr(state, "selected_note_id", target), setattr(state, "current_view", "notes")),
            )

    add(
        "Switch Language: English ↔ فارسی (RTL)",
        "Preferences",
        ui.Icon.GLOBE,
        lambda: state.set_language("en" if state.language == "fa" else "fa"),
    )
    add(
        "Toggle Dark / Light Theme",
        "Preferences",
        ui.Icon.SUN,
        lambda: state.set_theme("light" if state.theme != "light" else "dark"),
    )

    for proj in state.db.list_projects()[:8]:
        p_id = proj["id"]
        p_name = proj["name"]
        add(
            f"Open Project: {p_name}",
            "Projects",
            ui.Icon.FOLDER,
            lambda target=p_id: (state.select_project(target), setattr(state, "current_view", "dashboard")),
        )

    return commands, handlers


def _handle_global_shortcuts(ctx: ui.UI, state: HibiState) -> None:
    if ctx.shortcut(ui.Mod.PRIMARY, ui.Key.K) or ctx.shortcut(ui.Mod.CTRL, ui.Key.K):
        state.cmd_palette_open = not state.cmd_palette_open

    if state.active_project:
        if ctx.shortcut(ui.Mod.PRIMARY, ui.Key.S) or ctx.shortcut(ui.Mod.CTRL, ui.Key.S):
            state.trigger_save_note = True
        tab_keys = [
            (ui.Key.NUM_1, "dashboard"),
            (ui.Key.NUM_2, "tasks"),
            (ui.Key.NUM_3, "git"),
            (ui.Key.NUM_4, "notes"),
            (ui.Key.NUM_5, "settings"),
        ]
        for key_code, view_key in tab_keys:
            if ctx.shortcut(ui.Mod.PRIMARY, key_code) or ctx.shortcut(ui.Mod.CTRL, key_code):
                state.current_view = view_key


def _draw_sidebar(state: HibiState) -> None:
    proj = state.active_project
    with ui.column(
        width=242,
        height=ui.FILL,
        pad=16,
        gap=8,
        bg=ui.Color.SURFACE,
        border_color=ui.Color.BORDER,
        border=1,
        direction=state.direction,
    ):
        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=10, pad_y=6, pad_x=4):
            ui.icon(ui.Icon.SPARKLES, size=20, color=ui.Color.ACCENT)
            with ui.column(gap=2, width=ui.GROW()):
                ui.heading((proj["name"] if proj else "Hibi")[:22], level=3)
                ui.muted(tr(state, "app_title"))

        with ui.id_scope("sidebar_cmd"):
            if ui.button(
                f"{tr(state, 'command_palette')}  ⌘K",
                icon=ui.Icon.SEARCH,
                variant=ui.ButtonVariant.OUTLINE,
                width=ui.FILL,
            ):
                state.cmd_palette_open = True

        ui.separator()

        with ui.column(width=ui.FILL, gap=4):
            for key, label_key, icon in NAV_KEYS:
                selected = state.current_view == key
                if ui.nav_item(tr(state, label_key), icon=icon, selected=selected):
                    state.current_view = key

        ui.spacer()

        # Live Work Time Sidebar Card
        with ui.card(id="sidebar_work_card", width=ui.FILL, pad=14, gap=8):
            with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8):
                ui.icon(
                    ui.Icon.CLOCK,
                    size=15,
                    color=ui.Color.SUCCESS if state.timer.running else ui.Color.TEXT_MUTED,
                )
                ui.label(tr(state, "work_time"))
                ui.spacer()
                if state.timer.running:
                    ui.badge(tr(state, "active"), tone=ui.Tone.SUCCESS)

            if state.timer.running or state.timer.accumulated > 0:
                ui.text(format_duration(state.timer.elapsed_seconds()), font=ui.FontRole.MONO, size=19.0, tabular=True)
                ui.muted((state.timer.task_title or tr(state, "project_work"))[:28])
                with ui.id_scope("sb_work_active"):
                    with ui.row(width=ui.FILL, gap=8, align=ui.Align.CENTER):
                        if state.timer.running:
                            if ui.button(tr(state, "pause"), variant=ui.ButtonVariant.SECONDARY, width=ui.GROW()):
                                state.pause_work()
                        else:
                            if ui.button(tr(state, "resume"), variant=ui.ButtonVariant.PRIMARY, width=ui.GROW()):
                                state.resume_work()
                        if ui.icon_button(ui.Icon.SQUARE, tooltip=tr(state, "stop_and_log")):
                            state.stop_and_log_work()
            else:
                today_secs = state.db.user_today_work_seconds()
                ui.muted(f"Today: {format_duration(today_secs)}")
                with ui.id_scope("sb_work_idle"):
                    if ui.button(
                        tr(state, "start_work"),
                        icon=ui.Icon.PLAY,
                        variant=ui.ButtonVariant.SECONDARY,
                        width=ui.FILL,
                    ):
                        state.start_work("", tr(state, "project_work"))

        ui.separator()

        with ui.id_scope("sb_footer"):
            with ui.column(width=ui.FILL, gap=6):
                if ui.button(
                    tr(state, "switch_project"),
                    icon=ui.Icon.FOLDER_OPEN,
                    variant=ui.ButtonVariant.GHOST,
                    width=ui.FILL,
                ):
                    state.select_project("")

                with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8):
                    if ui.button(
                        "فارسی · RTL" if state.language == "en" else "English · LTR",
                        icon=ui.Icon.GLOBE,
                        variant=ui.ButtonVariant.OUTLINE,
                        width=ui.GROW(),
                    ):
                        state.set_language("fa" if state.language == "en" else "en")

                    is_dark = state.theme != "light"
                    if ui.icon_button(ui.Icon.SUN if is_dark else ui.Icon.MOON):
                        state.set_theme("light" if is_dark else "dark")


import weakref

_APPLIED_STYLE: "weakref.WeakKeyDictionary[ui.UI, tuple[str, str]]" = weakref.WeakKeyDictionary()


def render_hibi(ctx: ui.UI, state: HibiState, app: Optional[ui.App] = None) -> None:
    """Render one frame of Hibi into ``ctx``."""
    locale_manager.sync(ctx, state.language)

    has_native_app = app is not None and getattr(app, "_app", None) is not None
    style_key = (state.theme, state.accent)
    if _APPLIED_STYLE.get(ctx) != style_key:
        _APPLIED_STYLE[ctx] = style_key
        if state.theme == "system" and has_native_app:
            assert app is not None
            app.follow_system_theme(True)
        else:
            if has_native_app:
                assert app is not None
                app.follow_system_theme(False)
            ctx.set_theme(ui.ThemeMode.LIGHT if state.theme == "light" else ui.ThemeMode.DARK)
        ctx.set_accent(ACCENT_MAP.get(state.accent, ui.Accent.BLUE))

    if state.timer.running and has_native_app:
        ctx.request_wakeup(0.5)

    if state.pending_toast is not None:
        msg, tone = state.pending_toast
        ctx.toast(msg, tone=tone)
        state.pending_toast = None

    _handle_global_shortcuts(ctx, state)

    if not state.active_project:
        with ui.column(
            width=ui.FILL,
            height=ui.FILL,
            bg=ui.Color.BACKGROUND,
            direction=state.direction,
        ):
            draw_startup(state)
    else:
        with ui.row(
            width=ui.FILL,
            height=ui.FILL,
            bg=ui.Color.BACKGROUND,
            direction=state.direction,
        ):
            _draw_sidebar(state)
            with ui.column(width=ui.GROW(), height=ui.FILL, direction=state.direction):
                if state.current_view == "dashboard":
                    draw_dashboard(state)
                elif state.current_view == "tasks":
                    draw_tasks(state)
                elif state.current_view == "git":
                    draw_git_view(state)
                elif state.current_view == "notes":
                    draw_notes(state)
                elif state.current_view == "settings":
                    draw_settings(state)
                else:
                    draw_dashboard(state)

    if state.cmd_palette_open:
        commands, handlers = _build_commands(state)
        is_open, chosen = ui.command_palette(state.cmd_palette_open, commands)
        state.cmd_palette_open = is_open
        if 0 <= chosen < len(handlers):
            handlers[chosen]()


def main() -> None:
    state = HibiState()
    app = ui.App(
        "Hibi — 日々",
        width=1400,
        height=880,
        theme=ui.ThemeMode.LIGHT if state.theme == "light" else ui.ThemeMode.DARK,
        accent=ACCENT_MAP.get(state.accent, ui.Accent.BLUE),
    )

    def draw(ctx: ui.UI) -> None:
        render_hibi(ctx, state, app=app)

    try:
        app.run(draw)
    finally:
        if state.timer.running or state.timer.accumulated > 0:
            state.stop_and_log_work()
        app.close()


if __name__ == "__main__":
    main()
