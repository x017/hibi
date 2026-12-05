from __future__ import annotations

import time
from typing import Callable, Optional
import nexa as ui

from .customization import (
    BUILTIN_PRESET_THEMES,
    DENSITY_PRESETS,
    RADIUS_PRESETS,
    compile_accent_tokens,
    compile_theme_tokens,
)
from .git_info import git_stage_all
from .i18n import locale_manager, tr
from .markdown_lsp import shutdown_markdown_lsp
from .pomodoro import format_pomo_clock, format_pomo_elapsed_clock, format_pomo_ring
from .state import ACCENT_MAP, HibiState, format_duration
from .views.dashboard import draw_dashboard
from .views.git_view import draw_git_view
from .views.notes import draw_notes
from .views.pomodoro import draw_pomodoro
from .views.settings import draw_settings
from .views.startup import draw_startup
from .views.tasks import draw_tasks
from .views.workspace import draw_workspace


NAV_KEYS: list[tuple[str, str, str]] = [
    ("dashboard", "nav_dashboard", ui.Icon.HOUSE),
    ("pomodoro", "nav_pomodoro", ui.Icon.CLOCK),
    ("tasks", "nav_tasks", ui.Icon.CHECK),
    ("git", "nav_git", ui.Icon.GIT_BRANCH),
    ("notes", "nav_notes", ui.Icon.FILE_TEXT),
    ("workspace", "nav_workspace", ui.Icon.NOTEBOOK_PEN),
    ("settings", "nav_settings", ui.Icon.SETTINGS),
]


def _build_commands(state: HibiState, app: Optional[ui.App] = None) -> tuple[list[ui.Command], list[Callable[[], None]]]:
    commands: list[ui.Command] = []
    handlers: list[Callable[[], None]] = []

    def add(title: str, group: str, icon: str, fn: Callable[[], None], shortcut: Optional[str] = None) -> None:
        commands.append(ui.Command(title=title, group=group, icon=icon, shortcut=shortcut))
        handlers.append(fn)

    if state.active_project:
        add(
            "Daily Workspace: Day in Review & Journal",
            "Navigation",
            ui.Icon.NOTEBOOK_PEN,
            lambda: (setattr(state, "current_view", "workspace"), setattr(state, "workspace_tab", 0)),
            "Ctrl+7",
        )
        add(
            "Daily Workspace: Habits & Task Rhythms",
            "Navigation",
            ui.Icon.NOTEBOOK_PEN,
            lambda: (setattr(state, "current_view", "workspace"), setattr(state, "workspace_tab", 1)),
        )
        add(
            "Daily Workspace: Linked Knowledge & Vault Import",
            "Navigation",
            ui.Icon.NOTEBOOK_PEN,
            lambda: (setattr(state, "current_view", "workspace"), setattr(state, "workspace_tab", 2)),
        )
        add(
            "Daily Workspace: GitHub PRs & Backups",
            "Navigation",
            ui.Icon.NOTEBOOK_PEN,
            lambda: (setattr(state, "current_view", "workspace"), setattr(state, "workspace_tab", 3)),
        )
        add("Go to Dashboard", "Navigation", ui.Icon.HOUSE, lambda: setattr(state, "current_view", "dashboard"), "Ctrl+1")
        add(
            "Go to Pomodoro Timer",
            "Navigation",
            ui.Icon.CLOCK,
            lambda: (setattr(state, "current_view", "pomodoro"), setattr(state, "pomo_tab", 0)),
            "Ctrl+P",
        )
        add(
            "Go to Pomodoro Focus Profile",
            "Navigation",
            ui.Icon.TRENDING_UP,
            lambda: (setattr(state, "current_view", "pomodoro"), setattr(state, "pomo_tab", 1)),
        )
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
            "Go to Git: Changes & Branches",
            "Navigation",
            ui.Icon.GIT_BRANCH,
            lambda: (setattr(state, "current_view", "git"), setattr(state, "git_tab", 0)),
            "Ctrl+3",
        )
        add(
            "Go to Git: Commit Log",
            "Navigation",
            ui.Icon.GIT_BRANCH,
            lambda: (setattr(state, "current_view", "git"), setattr(state, "git_tab", 1)),
        )
        add(
            "Go to Git: Blame & Console",
            "Navigation",
            ui.Icon.TERMINAL,
            lambda: (setattr(state, "current_view", "git"), setattr(state, "git_tab", 2)),
        )
        add(
            "Go to Git: Reflog & Worktrees",
            "Navigation",
            ui.Icon.GIT_BRANCH,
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

        # Pomodoro & Work Time Actions
        if state.pomodoro.is_ringing():
            add(
                "Confirm Ringing Pomodoro / Break",
                "Pomodoro",
                ui.Icon.BELL,
                lambda: state.pomodoro.confirm_ring(),
            )
        elif state.pomodoro.session is None:
            add(
                f"Start {state.pomodoro.work_minutes}m Pomodoro Session",
                "Pomodoro",
                ui.Icon.PLAY,
                lambda: state.start_pomodoro("", tr(state, "project_work"), open_view=True),
            )
            add(
                "Start Open-Ended Blackhole ∞ Session",
                "Pomodoro",
                ui.Icon.ZAP,
                lambda: (
                    setattr(state.pomodoro, "blackhole_mode", True),
                    state.start_pomodoro("", tr(state, "project_work"), open_view=True),
                ),
            )
        elif state.pomodoro.session.is_blackhole:
            add(
                "Stop & Credit Blackhole ∞ Session",
                "Pomodoro",
                ui.Icon.CHECK,
                lambda: state.pomodoro.stop_blackhole(),
            )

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
        add("Refresh Git Status & History", "Git", ui.Icon.REFRESH_CW, lambda: state.start_git_op("refresh"))
        if repo_path:
            add("Git: Pull from Remote", "Git", ui.Icon.ARROW_DOWN, lambda: state.start_git_op("pull"))
            add("Git: Push to Remote", "Git", ui.Icon.UPLOAD, lambda: state.start_git_op("push"))
            add("Git: Fetch All Remotes", "Git", ui.Icon.DOWNLOAD, lambda: state.start_git_op("fetch"))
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
        lambda: state.set_theme("light" if not state.is_light_effective else "dark"),
    )
    add(
        "Customize Themes & Theme Creator",
        "Customization",
        ui.Icon.PALETTE,
        lambda: (setattr(state, "current_view", "settings"), setattr(state, "settings_tab_request", 1)),
    )
    add(
        "Customize System Fonts & Interface",
        "Customization",
        ui.Icon.TYPE,
        lambda: (setattr(state, "current_view", "settings"), setattr(state, "settings_tab_request", 2)),
    )
    for preset_t in list(BUILTIN_PRESET_THEMES) + list(state.custom_themes):
        tid = preset_t.id
        add(
            f"Apply Theme: {preset_t.name}",
            "Themes",
            ui.Icon.PALETTE,
            lambda target=tid: state.set_theme(target),
        )
    add(
        "Increase Font Scale / UI Zoom (+5%)",
        "Preferences",
        ui.Icon.PLUS,
        lambda: state.step_ui_scale(0.05),
        "Ctrl+=",
    )
    add(
        "Decrease Font Scale / UI Zoom (-5%)",
        "Preferences",
        ui.Icon.MINUS,
        lambda: state.step_ui_scale(-0.05),
        "Ctrl+-",
    )
    add(
        "Reset Font Scale / UI Zoom (1.00x)",
        "Preferences",
        ui.Icon.ROTATE_CCW,
        lambda: state.step_ui_scale(None),
        "Ctrl+0",
    )
    if state.active_project:
        add(
            "Notes: Format Markdown Document (LSP)",
            "Notes",
            ui.Icon.CODE,
            lambda: (setattr(state, "current_view", "notes"), setattr(state, "trigger_format_note", True)),
            "Ctrl+Shift+F",
        )
    add(
        "Toggle Fullscreen (F11)",
        "Preferences",
        ui.Icon.MAXIMIZE_2,
        lambda: _toggle_fullscreen(app, state),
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


def _handle_global_shortcuts(ctx: ui.UI, state: HibiState, app: Optional[ui.App] = None) -> None:
    if ctx.shortcut(ui.Mod.NONE, ui.Key.F11):
        _toggle_fullscreen(app, state)

    # Global UI Scale shortcuts: Ctrl/Cmd + (+/=), Ctrl/Cmd + (-/_), Ctrl/Cmd + 0
    if (
        ctx.shortcut(ui.Mod.PRIMARY, ui.Key.EQUAL)
        or ctx.shortcut(ui.Mod.CTRL, ui.Key.EQUAL)
        or ctx.shortcut(ui.Mod.PRIMARY | ui.Mod.SHIFT, ui.Key.EQUAL)
        or ctx.shortcut(ui.Mod.CTRL | ui.Mod.SHIFT, ui.Key.EQUAL)
    ):
        state.step_ui_scale(0.05)
    elif (
        ctx.shortcut(ui.Mod.PRIMARY, ui.Key.MINUS)
        or ctx.shortcut(ui.Mod.CTRL, ui.Key.MINUS)
        or ctx.shortcut(ui.Mod.PRIMARY | ui.Mod.SHIFT, ui.Key.MINUS)
        or ctx.shortcut(ui.Mod.CTRL | ui.Mod.SHIFT, ui.Key.MINUS)
    ):
        state.step_ui_scale(-0.05)
    elif ctx.shortcut(ui.Mod.PRIMARY, ui.Key.NUM_0) or ctx.shortcut(ui.Mod.CTRL, ui.Key.NUM_0):
        state.step_ui_scale(None)

    if ctx.shortcut(ui.Mod.PRIMARY, ui.Key.K) or ctx.shortcut(ui.Mod.CTRL, ui.Key.K):
        state.cmd_palette_open = not state.cmd_palette_open

    if state.active_project:
        if (
            ctx.shortcut(ui.Mod.PRIMARY | ui.Mod.SHIFT, ui.Key.F)
            or ctx.shortcut(ui.Mod.CTRL | ui.Mod.SHIFT, ui.Key.F)
        ) and state.current_view == "notes":
            state.trigger_format_note = True
        if ctx.shortcut(ui.Mod.PRIMARY, ui.Key.S) or ctx.shortcut(ui.Mod.CTRL, ui.Key.S):
            if state.current_view == "git":
                state.trigger_save_git_editor = True
            else:
                state.trigger_save_note = True
        if ctx.shortcut(ui.Mod.PRIMARY, ui.Key.P) or ctx.shortcut(ui.Mod.CTRL, ui.Key.P):
            state.current_view = "pomodoro"
        tab_keys = [
            (ui.Key.NUM_1, "dashboard"),
            (ui.Key.NUM_2, "tasks"),
            (ui.Key.NUM_3, "git"),
            (ui.Key.NUM_4, "notes"),
            (ui.Key.NUM_5, "settings"),
            (ui.Key.NUM_6, "pomodoro"),
            (ui.Key.NUM_7, "workspace"),
        ]
        for key_code, view_key in tab_keys:
            if ctx.shortcut(ui.Mod.PRIMARY, key_code) or ctx.shortcut(ui.Mod.CTRL, key_code):
                state.current_view = view_key


def _draw_sidebar(state: HibiState) -> None:
    proj = state.active_project
    now = time.monotonic()
    p_sess = state.pomodoro.session
    fa = state.is_rtl
    eff_sb_width = round(state.sidebar_width * max(0.9, min(1.30, state.ui_scale)))

    with ui.column(
        width=eff_sb_width,
        height=ui.FILL,
        pad=16,
        gap=8,
        bg=ui.Color.SURFACE,
        border_color=ui.Color.BORDER,
        border=1,
        direction=state.direction,
    ):
        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=10, pad_y=6, pad_x=4):
            ui.icon(ui.Icon.LAYERS, size=20, color=ui.Color.ACCENT)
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

        with ui.scroll("sidebar_scroll", width=ui.FILL, height=ui.GROW()):
            with ui.column(width=ui.FILL, gap=10):
                with ui.column(width=ui.FILL, gap=4):
                    for key, label_key, icon in NAV_KEYS:
                        selected = state.current_view == key
                        if ui.nav_item(tr(state, label_key), icon=icon, selected=selected):
                            state.current_view = key

                # Live Background Git Transfer Pill (visible across all tabs while pulling/pushing)
                if state.git_job is not None:
                    gsnap = state.git_job.snapshot()
                    gkind = gsnap["kind"]
                    s_style = (
                        ui.SpinnerStyle.DOWNLOAD
                        if gkind in ("fetch", "pull")
                        else (ui.SpinnerStyle.UPLOAD if "push" in gkind else ui.SpinnerStyle.ORBIT)
                    )
                    with ui.card(id="sidebar_git_sync_card", width=ui.FILL, pad=10, gap=6):
                        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8):
                            ui.spinner(size=15.0, style=s_style, color=ui.Color.ACCENT)
                            ui.label(gsnap["title"][:20])
                            ui.spacer()
                            if gsnap["progress"] is not None:
                                ui.muted(f"{int(gsnap['progress'] * 100)}%")
                            else:
                                ui.muted(f"{gsnap['elapsed']:.1f}s")
                        ui.progress(
                            value=gsnap["progress"] or 0.0,
                            indeterminate=(gsnap["progress"] is None),
                            tone=ui.Tone.ACCENT,
                            height=3.5,
                            width=ui.FILL,
                        )

                # Live Pomodoro / Work Time Sidebar Card (accent escalation)
                with ui.card(id="sidebar_work_card", width=ui.FILL, pad=14, gap=8):
                    if p_sess is not None:
                        ringing = p_sess.is_ringing(now)
                        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8):
                            ui.icon(
                                ui.Icon.BELL if ringing else ui.Icon.CLOCK,
                                size=15,
                                color=ui.Color.ACCENT,
                            )
                            ui.label(tr(state, "nav_pomodoro"))
                            ui.spacer()
                            ui.badge(
                                "RING" if ringing else ("CHILL" if p_sess.is_break else "LIVE"),
                                tone=ui.Tone.DANGER if ringing else ui.Tone.ACCENT,
                            )

                        # Clocks always read LTR (`+۰۰:۰۴` keeps `+` on the left in RTL)
                        with ui.row(width=ui.FILL, direction=ui.TextDirection.LTR):
                            if ringing:
                                clk = format_pomo_ring(p_sess.ring_elapsed_seconds(now), fa=fa)
                                ui.text(clk, font=ui.FontRole.DISPLAY, size=22.0, color=ui.Color.ACCENT, tabular=True, width=ui.FILL)
                            elif p_sess.is_blackhole:
                                clk = f"∞  {format_pomo_elapsed_clock(p_sess.elapsed_seconds(now), fa=fa)}"
                                ui.text(clk, font=ui.FontRole.DISPLAY, size=19.0, tabular=True, width=ui.FILL)
                            else:
                                clk = format_pomo_clock(p_sess.remaining_seconds(now), fa=fa)
                                ui.text(clk, font=ui.FontRole.DISPLAY, size=22.0, tabular=True, width=ui.FILL)

                        ui.text(
                            p_sess.task_title or tr(state, "project_work"),
                            size=12.0,
                            color=ui.Color.TEXT_MUTED,
                            width=ui.FILL,
                        )
                        with ui.id_scope("sb_pomo_active"):
                            if ringing:
                                if ui.button(
                                    tr(state, "pomo_confirm_work" if not p_sess.is_break else "pomo_continue_work"),
                                    variant=ui.ButtonVariant.PRIMARY,
                                    width=ui.FILL,
                                ):
                                    if p_sess.is_break:
                                        state.pomodoro.continue_after_break(now=now)
                                    else:
                                        state.pomodoro.confirm_ring(now=now)
                                    state.current_view = "pomodoro"
                            else:
                                if ui.button(
                                    tr(state, "nav_pomodoro"),
                                    icon=ui.Icon.EXTERNAL_LINK,
                                    variant=ui.ButtonVariant.SECONDARY,
                                    width=ui.FILL,
                                ):
                                    state.current_view = "pomodoro"
                                    state.pomo_tab = 0
                    elif state.timer.running or state.timer.accumulated > 0:
                        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8):
                            ui.icon(ui.Icon.CLOCK, size=15, color=ui.Color.SUCCESS)
                            ui.label(tr(state, "work_time"))
                            ui.spacer()
                            if state.timer.running:
                                ui.badge(tr(state, "active"), tone=ui.Tone.SUCCESS)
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
                        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8):
                            ui.icon(ui.Icon.CLOCK, size=15, color=ui.Color.TEXT_MUTED)
                            ui.label(tr(state, "nav_pomodoro"))
                        today_secs = state.db.user_today_work_seconds()
                        ui.muted(f"Today: {format_duration(today_secs)}")
                        with ui.id_scope("sb_work_idle"):
                            if ui.button(
                                tr(state, "pomo_start"),
                                icon=ui.Icon.CLOCK,
                                variant=ui.ButtonVariant.SECONDARY,
                                width=ui.FILL,
                            ):
                                state.current_view = "pomodoro"
                                state.pomo_tab = 0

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

                    is_dark = not state.is_light_effective
                    if ui.icon_button(ui.Icon.SUN if is_dark else ui.Icon.MOON):
                        state.set_theme("light" if is_dark else "dark")


import weakref

_APPLIED_STYLE: "weakref.WeakKeyDictionary[ui.UI, tuple]" = weakref.WeakKeyDictionary()
_COMPILED_THEME_CACHE: tuple[Any, dict[ui.Token, ui.Color]] = (None, {})


# --- Fullscreen (F11) -------------------------------------------------------
# nexa 1.4.0 has no fullscreen API (no exported symbol, no CuiAppDesc field),
# so the toggle goes to the OS window manager through the native window
# handle: EWMH `_NET_WM_STATE` on X11 and user32 styles on Windows. Everything
# is best-effort — failures surface as a toast, never an exception.
_WIN32_FULLSCREEN_SAVE: dict[int, tuple] = {}


def _x11_toggle_fullscreen(xid: int) -> bool:
    """Send an EWMH `_NET_WM_STATE` toggle message for an X11 window."""
    import ctypes

    x11 = ctypes.CDLL("libX11.so.6")
    x11.XOpenDisplay.restype = ctypes.c_void_p
    x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
    x11.XDefaultRootWindow.restype = ctypes.c_ulong
    x11.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
    x11.XInternAtom.restype = ctypes.c_ulong
    x11.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
    x11.XSendEvent.restype = ctypes.c_int
    x11.XSendEvent.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_long, ctypes.c_void_p]
    x11.XFlush.argtypes = [ctypes.c_void_p]
    x11.XCloseDisplay.argtypes = [ctypes.c_void_p]

    dpy = x11.XOpenDisplay(None)
    if not dpy:
        return False
    try:
        root = x11.XDefaultRootWindow(dpy)
        wm_state = x11.XInternAtom(dpy, b"_NET_WM_STATE", 0)
        fs = x11.XInternAtom(dpy, b"_NET_WM_STATE_FULLSCREEN", 0)
        if not wm_state or not fs:
            return False

        # Match Xlib's `union _XEvent` (24 longs = 192 bytes on LP64).
        class XClientMessageEvent(ctypes.Structure):
            _fields_ = [
                ("type", ctypes.c_int),
                ("serial", ctypes.c_ulong),
                ("send_event", ctypes.c_int),
                ("display", ctypes.c_void_p),
                ("window", ctypes.c_ulong),
                ("message_type", ctypes.c_ulong),
                ("format", ctypes.c_int),
                ("data", ctypes.c_long * 5),
            ]

        class XEvent(ctypes.Union):
            _fields_ = [
                ("xclient", XClientMessageEvent),
                ("pad", ctypes.c_long * 24),
            ]

        ev = XEvent()
        ctypes.memset(ctypes.byref(ev), 0, ctypes.sizeof(ev))
        ev.xclient.type = 33  # ClientMessage
        ev.xclient.send_event = 1
        ev.xclient.display = dpy
        ev.xclient.window = ctypes.c_ulong(xid)
        ev.xclient.message_type = wm_state
        ev.xclient.format = 32
        # EWMH _NET_WM_STATE data.l: action 2 = toggle, prop1 = fullscreen, prop2 = 0, source 1 = app, 0
        ev.xclient.data = (ctypes.c_long * 5)(2, int(fs), 0, 1, 0)
        SUBSTRUCTURE_REDIRECT = 1 << 20
        SUBSTRUCTURE_NOTIFY = 1 << 19
        ok = bool(x11.XSendEvent(dpy, root, 0, SUBSTRUCTURE_REDIRECT | SUBSTRUCTURE_NOTIFY, ctypes.byref(ev)))
        x11.XFlush(dpy)
        return ok
    finally:
        x11.XCloseDisplay(dpy)


def _win32_toggle_fullscreen(xid: int) -> bool:
    """Borderless fullscreen toggle for Win32 HWNDs (user32). Best-effort."""
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32

    class WINDOWPLACEMENT(ctypes.Structure):
        _fields_ = [
            ("length", wintypes.UINT),
            ("flags", wintypes.UINT),
            ("showCmd", wintypes.UINT),
            ("ptMinPosition", wintypes.POINT),
            ("ptMaxPosition", wintypes.POINT),
            ("rcNormalPosition", wintypes.RECT),
        ]

    class MONITORINFO(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("rcMonitor", wintypes.RECT),
            ("rcWork", wintypes.RECT),
            ("dwFlags", wintypes.DWORD),
        ]

    GWLP_STYLE = -16
    WS_POPUP = 0x80000000
    WS_VISIBLE = 0x10000000
    SWP_FLAGS = 0x0004 | 0x0020 | 0x0100  # NOZORDER | FRAMECHANGED | SHOWWINDOW
    MONITOR_DEFAULTTONEAREST = 2

    hwnd = wintypes.HWND(int(xid))
    get_ptr = getattr(user32, "GetWindowLongPtrW", user32.GetWindowLongW)
    set_ptr = getattr(user32, "SetWindowLongPtrW", user32.SetWindowLongW)
    get_ptr.restype = ctypes.c_ssize_t

    saved = _WIN32_FULLSCREEN_SAVE.get(int(xid))
    if saved is None:
        wp = WINDOWPLACEMENT()
        wp.length = ctypes.sizeof(WINDOWPLACEMENT)
        if not user32.GetWindowPlacement(hwnd, ctypes.byref(wp)):
            return False
        style = get_ptr(hwnd, GWLP_STYLE)
        if not style:
            return False
        mi = MONITORINFO()
        mi.cbSize = ctypes.sizeof(MONITORINFO)
        mon = user32.MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST)
        if not user32.GetMonitorInfoW(mon, ctypes.byref(mi)):
            return False
        _WIN32_FULLSCREEN_SAVE[int(xid)] = (style, wp)
        rc = mi.rcMonitor
        set_ptr(hwnd, GWLP_STYLE, (WS_POPUP | WS_VISIBLE) & 0xFFFFFFFF)
        return bool(user32.SetWindowPos(hwnd, None, rc.left, rc.top, rc.right - rc.left, rc.bottom - rc.top, SWP_FLAGS))

    style, wp = saved
    del _WIN32_FULLSCREEN_SAVE[int(xid)]
    set_ptr(hwnd, GWLP_STYLE, style)
    user32.SetWindowPlacement(hwnd, ctypes.byref(wp))
    rc = wp.rcNormalPosition
    return bool(user32.SetWindowPos(hwnd, None, rc.left, rc.top, rc.right - rc.left, rc.bottom - rc.top, SWP_FLAGS))


def _toggle_fullscreen(app: Optional[ui.App], state: HibiState) -> None:
    """Toggle the OS window's fullscreen state (F11 / command palette)."""
    if app is None or getattr(app, "_app", None) is None:
        return  # headless render (tests / offscreen) — nothing to toggle
    xid = int(app.native_window or 0)
    if not xid:
        state.notify("Fullscreen is unavailable with this window backend.", ui.Tone.WARNING)
        return
    import sys as _sys

    ok = False
    try:
        if _sys.platform.startswith("linux"):
            ok = _x11_toggle_fullscreen(xid)
        elif _sys.platform == "win32":
            ok = _win32_toggle_fullscreen(xid)
    except Exception:
        ok = False
    if ok:
        state.notify("Fullscreen toggled (F11)", ui.Tone.ACCENT)
    else:
        state.notify("Fullscreen is not supported on this platform yet.", ui.Tone.WARNING)

# Full Pomodorus pitch-black monochrome token set, pinned every frame while a
# Pomodoro session is live. nexa's set_theme/set_accent spring-animate the
# whole palette (they would otherwise pull these values back), so the writes
# must happen mid-frame — after begin_frame, before end_frame — where they
# always win. When the session ends the style block's set_theme/set_accent
# springs the palette back to the user's chosen theme/accent.
_POMODORUS_MONO: dict[ui.Token, ui.Color] = {
    ui.Token.BACKGROUND: ui.Color(0, 0, 0, 255),
    ui.Token.SURFACE: ui.Color(8, 8, 8, 255),
    ui.Token.SURFACE_RAISED: ui.Color(17, 17, 17, 255),
    ui.Token.SURFACE_MUTED: ui.Color(38, 38, 38, 255),
    ui.Token.FOREGROUND: ui.Color(255, 255, 255, 255),
    ui.Token.TEXT_SECONDARY: ui.Color(163, 163, 163, 255),
    ui.Token.TEXT_MUTED: ui.Color(115, 115, 115, 255),
    ui.Token.BORDER: ui.Color(68, 64, 60, 255),  # warm #44403c
    ui.Token.BORDER_SUBTLE: ui.Color(45, 42, 40, 255),
    ui.Token.BORDER_STRONG: ui.Color(102, 96, 88, 255),
    # The ACCENT / ACCENT_STRONG / ACCENT_SUBTLE / ACCENT_FOREGROUND /
    # CONTROL_ON / FOCUS_RING tokens are deliberately NOT pinned: they follow
    # the user's own accent (the style block always set_accent()s it), so the
    # accent stays the single hue on the monochrome stage. Every decorative
    # color nexa derives from semantic tones or the series palette is pinned
    # to greys instead.
    ui.Token.SUCCESS: ui.Color(163, 163, 163, 255),
    ui.Token.WARNING: ui.Color(163, 163, 163, 255),
    ui.Token.DANGER: ui.Color(163, 163, 163, 255),
    ui.Token.INFO: ui.Color(163, 163, 163, 255),
    ui.Token.CONTROL_GLYPH: ui.Color(255, 255, 255, 255),
    ui.Token.CONTROL_TRACK: ui.Color(53, 53, 53, 255),
    ui.Token.CONTROL_TRACK_HOVER: ui.Color(64, 64, 64, 255),
    ui.Token.CONTROL_THUMB: ui.Color(245, 245, 245, 255),
    ui.Token.CONTROL_THUMB_ON: ui.Color(255, 255, 255, 255),
    ui.Token.HOVER: ui.Color(242, 242, 242, 13),
    ui.Token.ACTIVE: ui.Color(242, 242, 242, 19),
    ui.Token.SCRIM: ui.Color(0, 0, 0, 140),
    ui.Token.FOCUS_RING: ui.Color(244, 63, 94, 255),
    ui.Token.SERIES_1: ui.Color(230, 230, 230, 255),
    ui.Token.SERIES_2: ui.Color(196, 196, 196, 255),
    ui.Token.SERIES_3: ui.Color(163, 163, 163, 255),
    ui.Token.SERIES_4: ui.Color(138, 138, 138, 255),
    ui.Token.SERIES_5: ui.Color(115, 115, 115, 255),
    ui.Token.SERIES_6: ui.Color(89, 89, 89, 255),
}


def render_hibi(ctx: ui.UI, state: HibiState, app: Optional[ui.App] = None) -> None:
    """Render one frame of Hibi into ``ctx``."""
    global _COMPILED_THEME_CACHE
    _handle_global_shortcuts(ctx, state, app)
    locale_manager.sync(
        ctx,
        state.language,
        ui_font=state.ui_font,
        mono_font=state.mono_font,
        rtl_font=state.rtl_font,
    )
    ctx.set_font_scale(state.font_scale)
    # Capture/CLI run in other processes: invalidate cached rows when SQLite
    # reports an external commit. Throttled, including daily backup checks.
    now = time.monotonic()
    if now >= getattr(state, '_next_external_check', 0):
        state._next_external_check = now + 2
        version = state.db.conn.execute('PRAGMA data_version').fetchone()[0]
        if version != getattr(state, '_external_version', version):
            state.db._cache.clear()
            state.db.revision += 1
        state._external_version = version
        try:
            state.workspace.automatic_backup()
        except (OSError, RuntimeError) as exc:
            state.notify(f'Automatic backup failed: {exc}', ui.Tone.WARNING)
    if app is not None:
        ctx.request_wakeup(2.0)

    has_native_app = app is not None and getattr(app, "_app", None) is not None
    # While a Pomodoro session is live the whole app adopts the Pomodorus
    # pitch-black monochrome style; when it ends the palette spring-animates
    # back to the user's chosen theme/accent.
    pomo_live = state.pomodoro.is_active
    custom_theme = state.active_custom_theme
    style_key = (
        state.theme,
        state.accent,
        pomo_live,
        custom_theme.id if custom_theme is not None else "",
        custom_theme.mode if custom_theme is not None else "",
    )
    if _APPLIED_STYLE.get(ctx) != style_key:
        _APPLIED_STYLE[ctx] = style_key
        if custom_theme is None and state.theme == "system" and has_native_app:
            assert app is not None
            app.follow_system_theme(True)
        else:
            if has_native_app:
                assert app is not None
                app.follow_system_theme(False)
            target_mode = ui.ThemeMode.LIGHT if state.is_light_effective else ui.ThemeMode.DARK
            # Bounce mode first so CUI resets any directly-written custom/Pomodoro tokens
            ctx.set_theme(ui.ThemeMode.DARK if target_mode == ui.ThemeMode.LIGHT else ui.ThemeMode.LIGHT)
            ctx.set_theme(target_mode)
        # The accent always follows the user's own choice — including while a
        # session is live, where it is the only hue on the Pomodorus
        # monochrome stage (every other decorative token is pinned grey).
        ctx.set_accent(ACCENT_MAP.get(state.accent, ui.Accent.BLUE))

    theme = ctx.theme
    sc = state.ui_scale
    r_ctrl, r_panel, r_surf = RADIUS_PRESETS.get(state.corner_radius, RADIUS_PRESETS["default"])
    theme.radius_control = round(r_ctrl * sc, 1)
    theme.radius_panel = round(r_panel * sc, 1)
    theme.radius_surface = round(r_surf * sc, 1)
    c_sm, c_md, c_lg = DENSITY_PRESETS.get(state.ui_density, DENSITY_PRESETS["default"])
    theme.control_sm = round(c_sm * sc, 1)
    theme.control_md = round(c_md * sc, 1)
    theme.control_lg = round(c_lg * sc, 1)
    theme.motion = state.ui_motion

    if pomo_live:
        if custom_theme is not None:
            for tok, col in compile_accent_tokens(custom_theme.accent, is_light=False).items():
                theme[tok] = col
        for tok, col in _POMODORUS_MONO.items():
            theme[tok] = col
    elif custom_theme is not None:
        cache_sig = (
            custom_theme.id,
            custom_theme.mode,
            custom_theme.bg,
            custom_theme.surface,
            custom_theme.surface_raised,
            custom_theme.surface_muted,
            custom_theme.fg,
            custom_theme.text_secondary,
            custom_theme.text_muted,
            custom_theme.border,
            custom_theme.accent,
            custom_theme.success,
            custom_theme.warning,
            custom_theme.danger,
            custom_theme.info,
        )
        if _COMPILED_THEME_CACHE[0] != cache_sig:
            _COMPILED_THEME_CACHE = (cache_sig, compile_theme_tokens(custom_theme))
        for tok, col in _COMPILED_THEME_CACHE[1].items():
            theme[tok] = col

    state.pomodoro.tick(play_audio=has_native_app)
    git_animating = state.poll_git_job()

    if git_animating and has_native_app:
        ctx.request_wakeup(0.016)
    elif (state.timer.running or state.pomodoro.is_active) and has_native_app:
        ctx.request_wakeup(0.25)

    if state.pending_toast is not None:
        msg, tone = state.pending_toast
        ctx.toast(msg, tone=tone)
        state.pending_toast = None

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
                elif state.current_view == "pomodoro":
                    draw_pomodoro(state)
                elif state.current_view == "tasks":
                    draw_tasks(state)
                elif state.current_view == "git":
                    draw_git_view(state)
                elif state.current_view == "notes":
                    draw_notes(state)
                elif state.current_view == "workspace":
                    draw_workspace(state)
                elif state.current_view == "settings":
                    draw_settings(state)
                else:
                    draw_dashboard(state)

    if state.cmd_palette_open:
        commands, handlers = _build_commands(state, app)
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
        theme=ui.ThemeMode.LIGHT if state.is_light_effective else ui.ThemeMode.DARK,
        accent=ACCENT_MAP.get(state.accent, ui.Accent.BLUE),
    )

    def draw(ctx: ui.UI) -> None:
        render_hibi(ctx, state, app=app)

    try:
        app.run(draw)
    finally:
        shutdown_markdown_lsp()
        state.cancel_git_op()
        state.pomodoro.bell.stop()
        if state.pomodoro.session is not None and state.pomodoro.session.is_blackhole:
            state.pomodoro.stop_blackhole()
        if state.timer.running or state.timer.accumulated > 0:
            state.stop_and_log_work()
        app.close()


if __name__ == "__main__":
    main()
