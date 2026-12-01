from __future__ import annotations

from datetime import date, timedelta
import nexa as ui

from hibi.state import HibiState


def draw_focus(state: HibiState) -> None:
    timer = state.timer
    focus_sessions = [s for s in state.data.sessions if s.kind == "focus"]
    today_mins = state.today_focus_minutes()
    today_count = state.today_focus_sessions()

    with ui.column(gap=16, pad=20):
        with ui.column(gap=2):
            ui.text("Focus & Pomodoro", size=22)
            ui.text("Stay consistent with structured work sessions and breaks.")

        with ui.row(gap=12, align=ui.Align.STRETCH):
            # Pomodoro Timer Card
            with ui.card(pad=20):
                with ui.column(gap=14, align=ui.Align.CENTER):
                    modes = [("focus", "Focus"), ("short_break", "Short Break"), ("long_break", "Long Break")]
                    mode_idx = [m[0] for m in modes].index(timer.mode)
                    new_idx = ui.tabs("pomo_mode_tabs", [m[1] for m in modes], mode_idx)
                    if new_idx != mode_idx:
                        timer.set_mode(modes[new_idx][0])

                    ui.text(timer.formatted_time(), size=22)
                    total_secs = timer._duration_for(timer.mode) * 60
                    elapsed_pct = 1.0 - (timer.remaining_seconds / total_secs) if total_secs else 0.0
                    ui.progress(elapsed_pct, tone=ui.Tone.ACCENT)

                    with ui.row(gap=10):
                        btn_label = "Pause" if timer.running else "Start"
                        if ui.button(btn_label):
                            timer.toggle()
                        if ui.button("Reset", ):
                            timer.reset()

            # Stats Card
            with ui.card(pad=20):
                with ui.column(gap=12):
                    ui.text("Focus Statistics", size=16)
                    with ui.row(gap=16):
                        with ui.column(gap=2):
                            ui.text("Today", size=12)
                            ui.text(f"{today_mins} min", size=22)
                            ui.text(f"{today_count} sessions", size=12)
                        with ui.column(gap=2):
                            ui.text("All Time", size=12)
                            total_mins = sum(s.duration_minutes for s in focus_sessions)
                            ui.text(f"{total_mins} min", size=22)
                            ui.text(f"{len(focus_sessions)} sessions", size=12)

        # Productivity Heatmap (last 12 weeks = 84 days)
        with ui.card(pad=16):
            with ui.column(gap=10):
                ui.text("Productivity Heatmap (Last 12 Weeks)", size=16)
                counts_by_day: dict[str, int] = {}
                for s in focus_sessions:
                    counts_by_day[s.date] = counts_by_day.get(s.date, 0) + 1

                today = date.today()
                start = today - timedelta(days=83)
                # 7 rows (days of week) x 12 cols (weeks), row-major
                values: list[float] = []
                for dow in range(7):
                    for week in range(12):
                        d = start + timedelta(days=week * 7 + dow)
                        values.append(float(counts_by_day.get(d.isoformat(), 0)))
                ui.heatmap(
                    "focus_heatmap",
                    values,
                    rows=7,
                    cols=12,
                    row_labels=["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"],
                )

        # Recent Session History
        with ui.card(pad=16):
            with ui.column(gap=8):
                ui.text("Recent Sessions", size=16)
                if not focus_sessions:
                    ui.text("No completed sessions yet.")
                else:
                    for s in reversed(focus_sessions[-8:]):
                        with ui.id_scope(f"sess_{s.id}"):
                            with ui.row(justify=ui.Justify.BETWEEN, align=ui.Align.CENTER):
                                ui.text(f"{s.kind.replace('_', ' ').title()} ({s.duration_minutes} min)")
                                ui.text(s.date, size=12)
