from __future__ import annotations

import nexa as ui

from hibi.state import HibiState


class GoalsViewState:
    def __init__(self) -> None:
        self.tab: int = 0  # 0 = Active, 1 = Completed
        self.new_title: str = ""
        self.new_category: str = "Personal"
        self.new_target: str = ""
        self.milestone_inputs: dict[str, str] = {}


_gv = GoalsViewState()


def draw_goals(state: HibiState) -> None:
    with ui.column(gap=14, pad=20):
        with ui.row(justify=ui.Justify.BETWEEN, align=ui.Align.CENTER):
            with ui.column(gap=2):
                ui.text("Goals", size=22)
                ui.text("Define personal objectives and track milestones.")
            _gv.tab = ui.tabs("goals_tabs", ["Active Goals", "Completed Goals"], _gv.tab)

        with ui.card(pad=12):
            with ui.row(gap=8, align=ui.Align.CENTER):
                _gv.new_title = ui.input("new_goal_title", _gv.new_title, placeholder="New goal title...")
                submitted = ui.submitted()
                _gv.new_category = ui.input("new_goal_cat", _gv.new_category, placeholder="Category", width=130)
                _gv.new_target = ui.input("new_goal_date", _gv.new_target, placeholder="Target YYYY-MM-DD", width=150)
                if (ui.button("Add Goal", icon=ui.Icon.PLUS) or submitted) and _gv.new_title.strip():
                    state.add_goal(_gv.new_title, category=_gv.new_category, target_date=_gv.new_target)
                    _gv.new_title = ""
                    _gv.new_target = ""

        goals = [g for g in state.data.goals if (g.completed if _gv.tab == 1 else not g.completed)]
        if not goals:
            with ui.card(pad=24):
                ui.text("No goals in this view.")
            return

        with ui.column(gap=12):
            for g in goals:
                with ui.id_scope(f"goal_{g.id}"):
                    with ui.card(pad=16):
                        with ui.column(gap=10):
                            with ui.row(justify=ui.Justify.BETWEEN, align=ui.Align.CENTER):
                                with ui.row(gap=8, align=ui.Align.CENTER):
                                    ui.text(g.title, size=16)
                                    ui.badge(g.category, tone=ui.Tone.NEUTRAL)
                                    if g.target_date:
                                        ui.text(f"Target: {g.target_date}", size=12)
                                with ui.row(gap=8, align=ui.Align.CENTER):
                                    ui.badge(f"{g.progress}%", tone=ui.Tone.SUCCESS if g.completed else ui.Tone.ACCENT)
                                    if ui.button("", icon=ui.Icon.TRASH, ):
                                        state.delete_goal(g.id)
                                        return

                            ui.progress(g.progress / 100.0, tone=ui.Tone.SUCCESS if g.completed else ui.Tone.ACCENT)

                            if g.milestones:
                                with ui.column(gap=4):
                                    for m in g.milestones:
                                        with ui.id_scope(f"ms_{m.id}"):
                                            checked = ui.checkbox(m.title, m.completed)
                                            if checked != m.completed:
                                                state.toggle_milestone(g.id, m.id)

                            ms_text = _gv.milestone_inputs.get(g.id, "")
                            with ui.row(gap=8, align=ui.Align.CENTER):
                                ms_text = ui.input(f"add_ms_{g.id}", ms_text, placeholder="Add milestone...")
                                _gv.milestone_inputs[g.id] = ms_text
                                if (ui.button("Add", ) or ui.submitted()) and ms_text.strip():
                                    state.add_milestone(g.id, ms_text)
                                    _gv.milestone_inputs[g.id] = ""
