from __future__ import annotations

from datetime import date, timedelta
import nexa as ui

from hibi.git_info import parse_commit_action
from hibi.state import HibiState, format_duration


ACTION_TONES = {
    "feat": ui.Tone.SUCCESS,
    "fix": ui.Tone.DANGER,
    "docs": ui.Tone.INFO,
    "refactor": ui.Tone.ACCENT,
    "perf": ui.Tone.ACCENT,
    "chore": ui.Tone.WARNING,
    "style": ui.Tone.WARNING,
    "test": ui.Tone.WARNING,
}


def draw_dashboard(state: HibiState) -> None:
    proj = state.active_project()
    if not proj:
        state.route = "startup"
        return

    pid = proj["id"]
    git = state.git_stats
    tasks = state.db.list_tasks(pid)
    done_tasks = sum(1 for t in tasks if t["completed"])
    total_work_secs = state.db.project_total_work_seconds(pid) + (
        state.work_timer.elapsed_seconds if state.work_timer.running else 0
    )
    daily_hours = state.db.daily_work_hours(pid, days=7)

    with ui.column(gap=16, pad=24, width=ui.GROW()):
        # Header
        with ui.row(justify=ui.Justify.BETWEEN, align=ui.Align.CENTER, width=ui.GROW()):
            with ui.column(gap=2):
                with ui.row(gap=8, align=ui.Align.CENTER):
                    ui.text(proj["name"], size=24)
                    if git.is_valid and git.branch:
                        ui.badge(git.branch, tone=ui.Tone.ACCENT)
                ui.text(git.remote_url or proj["repo_path"], size=12)
            with ui.row(gap=8):
                if ui.button("Refresh Git", icon=ui.Icon.REFRESH_CW, variant=ui.ButtonVariant.OUTLINE):
                    state.refresh_git()
                    state.notify("Git stats refreshed")
                if ui.button("Switch Project", variant=ui.ButtonVariant.GHOST):
                    state.work_timer.stop_and_save()
                    state.route = "startup"
                    return

        # Live Working Time ("Timeplay") Bar
        with ui.card(pad=14, width=ui.GROW()):
            with ui.row(justify=ui.Justify.BETWEEN, align=ui.Align.CENTER, width=ui.GROW()):
                with ui.row(gap=10, align=ui.Align.CENTER):
                    ui.badge("ACTIVE" if state.work_timer.running else "IDLE", tone=ui.Tone.SUCCESS if state.work_timer.running else ui.Tone.NEUTRAL)
                    ui.text(state.work_timer.task_title or "Project Work", size=14)
                    ui.text(state.work_timer.formatted(), size=18, tabular=True)
                with ui.row(gap=8):
                    if not state.work_timer.running:
                        if ui.button("Start Timeplay", icon=ui.Icon.PLAY, variant=ui.ButtonVariant.PRIMARY):
                            state.work_timer.start("", proj["name"])
                    else:
                        if ui.button("Pause", icon=ui.Icon.PAUSE, variant=ui.ButtonVariant.OUTLINE):
                            state.work_timer.pause()
                        if ui.button("Stop & Log", variant=ui.ButtonVariant.PRIMARY):
                            state.work_timer.stop_and_save()
                            state.notify("Work time logged")

        # Top Metrics
        with ui.row(gap=12, width=ui.GROW()):
            with ui.card(pad=14, width=ui.GROW()):
                ui.metric("Total Commits", str(git.total_commits) if git.is_valid else "—")
            with ui.card(pad=14, width=ui.GROW()):
                ui.metric("Contributors", str(len(git.contributors)) if git.is_valid else "—")
            with ui.card(pad=14, width=ui.GROW()):
                ui.metric("Tasks Done", f"{done_tasks}/{len(tasks)}")
            with ui.card(pad=14, width=ui.GROW()):
                ui.metric("Working Time", format_duration(total_work_secs))

        # Project Commit Heatmap (Full Year: 52 weeks)
        with ui.card(pad=16, width=ui.GROW()):
            with ui.column(gap=10, width=ui.GROW()):
                ui.text("Project Commit Heatmap (Full Year — 52 Weeks)", size=16)
                if not git.is_valid:
                    ui.text(git.error or "No Git repository found at this path.", size=13)
                else:
                    today = date.today()
                    start = today - timedelta(days=52 * 7 - 1)
                    values: list[float] = []
                    for dow in range(7):
                        for week in range(52):
                            d = start + timedelta(days=week * 7 + dow)
                            values.append(float(git.daily_counts.get(d.isoformat(), 0)))
                    ui.heatmap(
                        "proj_commit_heatmap",
                        values,
                        rows=7,
                        cols=52,
                        row_labels=["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"],
                    )

        # Contributors + Overall Performance (7-day work hours)
        with ui.row(gap=12, width=ui.GROW(), align=ui.Align.STRETCH):
            with ui.card(pad=16, width=ui.GROW()):
                with ui.column(gap=10, width=ui.GROW()):
                    ui.text("Contributors", size=16)
                    if not git.is_valid or not git.contributors:
                        ui.text("No contributor data.", size=13)
                    else:
                        max_c = max(c.commits for c in git.contributors) or 1
                        for c in git.contributors[:6]:
                            with ui.id_scope(f"contrib_{c.name}"):
                                with ui.column(gap=4, width=ui.GROW()):
                                    with ui.row(justify=ui.Justify.BETWEEN, width=ui.GROW()):
                                        ui.text(c.name)
                                        ui.text(f"{c.commits} commits", size=12)
                                    ui.progress(c.commits / max_c, tone=ui.Tone.ACCENT)

            with ui.card(pad=16, width=ui.GROW()):
                with ui.column(gap=10, width=ui.GROW()):
                    ui.text("Overall Performance (Last 7 Days Hours)", size=16)
                    max_h = max((h for _, h in daily_hours), default=0.0) or 1.0
                    for day_label, hrs in daily_hours:
                        with ui.id_scope(f"perf_{day_label}"):
                            with ui.row(gap=10, align=ui.Align.CENTER, width=ui.GROW()):
                                ui.text(day_label, width=48, size=12)
                                ui.progress(hrs / max_h if hrs > 0 else 0.0, tone=ui.Tone.SUCCESS, width=ui.GROW())
                                ui.text(f"{hrs:.1f}h", width=44, size=12, tabular=True)

        # Last Commits
        with ui.card(pad=16, width=ui.GROW()):
            with ui.column(gap=8, width=ui.GROW()):
                ui.text("Last Commits", size=16)
                if not git.is_valid or not git.commits:
                    ui.text("No commits found.", size=13)
                else:
                    for cm in git.commits[:10]:
                        action, reason = parse_commit_action(cm.message)
                        with ui.id_scope(f"commit_{cm.sha}"):
                            with ui.row(justify=ui.Justify.BETWEEN, align=ui.Align.CENTER, width=ui.GROW()):
                                with ui.row(gap=8, align=ui.Align.CENTER):
                                    ui.badge(cm.sha, tone=ui.Tone.NEUTRAL)
                                    if action:
                                        ui.badge(action, tone=ACTION_TONES.get(action, ui.Tone.ACCENT))
                                    ui.text(reason)
                                with ui.row(gap=10, align=ui.Align.CENTER):
                                    ui.text(cm.author, size=12)
                                    ui.text(cm.date, size=12)
