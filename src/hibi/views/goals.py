from __future__ import annotations

from datetime import date
import nexa as ui

from ..models import Goal, new_id


_title = ""
_desc = ""
_deadline_date: ui.Date = ui.Date.today()
_unit = "%"
_target = 100.0


def draw_goals(state) -> None:
    global _title, _desc, _deadline_date, _unit, _target

    goals = state.data.goals

    with ui.scroll("goals_scroll", width=ui.FILL, height=ui.FILL):
        with ui.column(width=ui.FILL, pad=24, gap=20):
            with ui.column(gap=4):
                ui.heading("Goals", level=1)
                ui.muted("Set measurable milestones and track steady daily progress.")

            with ui.card(width=ui.FILL, pad=18, gap=12):
                ui.heading("New Goal", level=3)
                with ui.row(width=ui.FILL, gap=10, align=ui.Align.CENTER):
                    _title = ui.input("goal_title", _title, placeholder="Goal title...", clearable=True, width=ui.GROW())
                    _deadline_date = ui.date_picker("goal_deadline_dp", _deadline_date, width=165)
                with ui.row(width=ui.FILL, gap=10, align=ui.Align.CENTER):
                    _desc = ui.input("goal_desc", _desc, placeholder="Why this matters (optional)...", width=ui.GROW())
                    _target = ui.number("goal_target", _target, 1.0, 10000.0, step=1.0, width=110)
                    _unit = ui.input("goal_unit", _unit, placeholder="Unit (%, hrs, pages)", width=120)
                    if ui.button("Create Goal", icon=ui.Icon.PLUS, variant=ui.ButtonVariant.PRIMARY):
                        if _title.strip():
                            iso_dl = date(int(_deadline_date.year), int(_deadline_date.month), int(_deadline_date.day)).isoformat()
                            goals.insert(
                                0,
                                Goal(
                                    id=new_id(),
                                    title=_title.strip(),
                                    description=_desc.strip(),
                                    target=max(1.0, float(_target)),
                                    current=0.0,
                                    unit=_unit.strip() or "%",
                                    deadline=iso_dl,
                                ),
                            )
                            _title = ""
                            _desc = ""
                            state.save()
                            state.notify("Goal created", ui.Tone.SUCCESS)

            if not goals:
                ui.empty_state(
                    "No goals yet",
                    description="Define a target above to start tracking long-term progress.",
                    icon=ui.Icon.AWARD,
                )
            else:
                for idx, g in enumerate(list(goals)):
                    ratio = min(1.0, max(0.0, g.current / g.target)) if g.target > 0 else 0.0
                    with ui.id_scope(f"goal_{g.id}"):
                        with ui.card(width=ui.FILL, pad=18, gap=12):
                            with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=10):
                                with ui.column(gap=2, width=ui.GROW()):
                                    with ui.row(gap=8, align=ui.Align.CENTER):
                                        ui.heading(g.title, level=3)
                                        ui.badge(
                                            f"{g.current:g} / {g.target:g} {g.unit}",
                                            tone=ui.Tone.SUCCESS if ratio >= 1.0 else ui.Tone.ACCENT,
                                        )
                                        if g.deadline:
                                            ui.muted(f"Target date: {g.deadline}")
                                    if g.description:
                                        ui.muted(g.description)

                                if ui.confirm_button("Delete", confirm_label="Confirm?"):
                                    goals.pop(idx)
                                    state.save()

                            ui.progress(
                                ratio,
                                width=ui.FILL,
                                show_value=True,
                                tone=ui.Tone.SUCCESS if ratio >= 1.0 else ui.Tone.ACCENT,
                            )

                            new_val = ui.slider(
                                "Progress",
                                g.current,
                                0.0,
                                max(1.0, g.target),
                                step=1.0 if g.target >= 10 else 0.1,
                                show_value=True,
                                width=ui.FILL,
                            )
                            if abs(new_val - g.current) > 1e-6:
                                g.current = round(new_val, 2)
                                state.save()
