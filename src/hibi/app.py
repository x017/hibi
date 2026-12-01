from __future__ import annotations

import nexa as ui

from hibi.state import ACCENT_MAP, HibiState
from hibi.views.dashboard import draw_dashboard
from hibi.views.git_view import draw_git
from hibi.views.notes import draw_notes
from hibi.views.startup import draw_startup
from hibi.views.tasks import draw_tasks


NAV_ITEMS = [
    ("dashboard", "Dashboard", ui.Icon.HOUSE),
    ("tasks", "Work", ui.Icon.CHECK),
    ("git", "Git", ui.Icon.GIT_BRANCH),
    ("notes", "Notes", ui.Icon.FILE_TEXT),
]


def main() -> None:
    state = HibiState()

    def draw(ctx: ui.UI) -> None:
        if state.theme == "light":
            ctx.theme_mode = ui.ThemeMode.LIGHT
        elif state.theme == "dark":
            ctx.theme_mode = ui.ThemeMode.DARK
        if state.accent in ACCENT_MAP:
            ctx.accent = ACCENT_MAP[state.accent]

        state.work_timer.tick()

        if state.route == "startup" or not state.active_project_id:
            with ui.scroll("startup_scroll", width=ui.GROW(), height=ui.GROW()):
                draw_startup(state)
        else:
            proj = state.active_project()
            with ui.row(width=ui.GROW(), height=ui.GROW(), align=ui.Align.STRETCH):
                with ui.card(width=220, height=ui.GROW(), pad=14):
                    with ui.column(gap=16, height=ui.GROW()):
                        with ui.column(gap=2):
                            ui.text("Hibi — 日々", size=16)
                            ui.text(proj["name"] if proj else "", size=12)

                        with ui.column(gap=4, width=ui.GROW()):
                            for key, label, icon in NAV_ITEMS:
                                if ui.nav_item(label, icon=icon, selected=(state.route == key)):
                                    state.route = key

                        ui.spacer()

                        with ui.card(pad=10, width=ui.GROW()):
                            with ui.column(gap=4):
                                ui.text("Timeplay", size=12)
                                ui.text(state.work_timer.formatted(), size=18, tabular=True)

                        if ui.button("Switch Project", icon=ui.Icon.FOLDER, variant=ui.ButtonVariant.GHOST):
                            state.work_timer.stop_and_save()
                            state.route = "startup"

                with ui.scroll("main_scroll", width=ui.GROW(), height=ui.GROW()):
                    if state.route == "dashboard":
                        draw_dashboard(state)
                    elif state.route == "tasks":
                        draw_tasks(state)
                    elif state.route == "git":
                        draw_git(state)
                    elif state.route == "notes":
                        draw_notes(state)

        if state.toast_message:
            ui.toast(state.toast_message)
            state.toast_message = None

    ui.run(
        draw,
        title="Hibi — 日々",
        width=1180,
        height=780,
        theme=ui.ThemeMode.DARK if state.theme != "light" else ui.ThemeMode.LIGHT,
        accent=ACCENT_MAP.get(state.accent, ui.Accent.BLUE),
    )
