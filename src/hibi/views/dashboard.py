from __future__ import annotations

from datetime import date, timedelta
import nexa as ui

from ..git_info import inspect_repo
from ..i18n import GIT_LINK_PREFIXES, join_git_url, split_git_url, tr
from ..state import WORK_HEATMAP_PRESETS, HibiState, color_to_hex, format_duration, hex_to_color


_edit_git_link: bool = False
_edit_git_host_idx: int = 0
_edit_git_slug: str = ""
_loaded_git_proj_id: str = ""

_work_scope_idx: int = 0          # 0 = All Local Work Hours, 1 = Current Project
_cal_view_mode: int = 0           # 0 = Heatmaps + Side Calendar, 1 = Month Event Schedule
_perf_chart_tab: int = 0          # 0 = Area Trend, 1 = Daily Bars, 2 = Task/Commit Donut
_perf_range_idx: int = 1          # 0 = 7d, 1 = 14d, 2 = 30d
_show_hm_palette: bool = False

_selected_date: ui.Date = ui.Date.today()
_month_view_date: ui.Date = ui.Date.today()
_manual_work_date: ui.Date = ui.Date.today()
_manual_hours_val: float = 1.0
_show_manual_log: bool = False
_work_target_task_idx: int = 0


def _ui_date_to_py(d: ui.Date) -> date:
    try:
        return date(int(d.year), int(d.month), int(d.day))
    except ValueError:
        return date.today()


def _py_to_ui_date(d: date) -> ui.Date:
    return ui.Date(d.year, d.month, d.day)


def _compute_streak(daily_map: dict[str, float | int]) -> int:
    today = date.today()
    streak = 0
    cursor = today
    if daily_map.get(cursor.isoformat(), 0) <= 0:
        cursor = today - timedelta(days=1)
    while daily_map.get(cursor.isoformat(), 0) > 0:
        streak += 1
        cursor -= timedelta(days=1)
    return streak


def draw_dashboard(state: HibiState) -> None:
    global _edit_git_link, _edit_git_host_idx, _edit_git_slug, _loaded_git_proj_id
    global _work_scope_idx, _cal_view_mode, _perf_chart_tab, _perf_range_idx, _show_hm_palette
    global _selected_date, _month_view_date, _manual_work_date, _manual_hours_val, _show_manual_log, _work_target_task_idx

    proj = state.active_project
    if not proj:
        return

    pid = proj["id"]
    if _loaded_git_proj_id != pid:
        _loaded_git_proj_id = pid
        effective_url = proj.get("github_url") or state.git_stats.remote_url
        _edit_git_host_idx, _edit_git_slug = split_git_url(effective_url)
        _edit_git_slug = _edit_git_slug.removesuffix(".git")
        _edit_git_link = False

    gs = state.git_stats
    tasks = state.db.list_tasks(pid)
    notes = state.db.list_notes(pid)
    done_tasks = sum(1 for t in tasks if t["completed"])
    milestones = [t for t in tasks if t["is_milestone"]]
    done_milestones = sum(1 for m in milestones if m["completed"])

    live_extra = state.timer.elapsed_seconds() if (state.timer.running or state.timer.accumulated > 0) else 0
    proj_work_secs = state.db.project_total_work_seconds(pid) + live_extra
    all_local_work_secs = state.db.user_total_work_seconds() + live_extra

    today = date.today()
    hm_days = 365
    hm_start_py = today - timedelta(days=hm_days - 1)
    hm_start_ui = _py_to_ui_date(hm_start_py)

    commit_vals: list[float] = [
        float(gs.daily_commits.get((hm_start_py + timedelta(days=i)).isoformat(), 0))
        for i in range(hm_days)
    ]

    scoped_pid = None if _work_scope_idx == 0 else pid
    work_daily_map = state.db.daily_work_map(project_id=scoped_pid, since_days=375)
    if live_extra > 0:
        t_iso = today.isoformat()
        work_daily_map[t_iso] = round(work_daily_map.get(t_iso, 0.0) + live_extra / 3600.0, 2)

    work_vals: list[float] = [
        float(work_daily_map.get((hm_start_py + timedelta(days=i)).isoformat(), 0.0))
        for i in range(hm_days)
    ]

    with ui.scroll("dash_scroll", width=ui.FILL, height=ui.FILL):
        with ui.column(width=ui.FILL, pad=28, gap=22, direction=state.direction):
            # --- Project Header ---
            with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=12):
                with ui.column(gap=4, width=ui.GROW()):
                    with ui.row(gap=10, align=ui.Align.CENTER):
                        ui.heading(proj["name"], level=1)
                        if gs.valid and gs.branch:
                            ui.badge(f"⎇ {gs.branch}", tone=ui.Tone.ACCENT)
                        if gs.ahead or gs.behind:
                            ui.badge(f"↑{gs.ahead} ↓{gs.behind}", tone=ui.Tone.INFO)
                    ui.muted(proj["repo_path"])

                if proj.get("github_url"):
                    _, gh_slug = split_git_url(proj["github_url"])
                    if ui.button(
                        gh_slug or tr(state, "open_link"),
                        icon=ui.Icon.LINK,
                        variant=ui.ButtonVariant.OUTLINE,
                    ):
                        ui.open_url(proj["github_url"])
                    ui.copy_button("copy_proj_git", proj["github_url"])

                if ui.button(
                    tr(state, "edit_link"),
                    icon=ui.Icon.LINK,
                    variant=ui.ButtonVariant.SECONDARY if _edit_git_link else ui.ButtonVariant.GHOST,
                ):
                    _edit_git_link = not _edit_git_link

                if ui.button(tr(state, "refresh_git"), icon=ui.Icon.REFRESH_CW, variant=ui.ButtonVariant.SECONDARY):
                    state.git_stats = inspect_repo(proj["repo_path"])
                    state.notify("Git repository refreshed", ui.Tone.ACCENT)

            # --- Prefixed Git Link Bar in Dashboard Menu ---
            if _edit_git_link:
                with ui.card(id="dash_git_link_card", width=ui.FILL, pad=12, gap=8):
                    with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8):
                        ui.icon(ui.Icon.LINK, size=16, color=ui.Color.ACCENT)
                        ui.label(tr(state, "git_link"))
                        host_names = ["GitHub", "GitLab", "Codeberg", "Bitbucket"]
                        _edit_git_host_idx = ui.select("dash_git_host", host_names, _edit_git_host_idx, width=120)
                        _edit_git_slug = ui.input(
                            "dash_git_slug",
                            _edit_git_slug,
                            prefix=GIT_LINK_PREFIXES[_edit_git_host_idx],
                            placeholder="owner/repository",
                            clearable=True,
                            width=ui.GROW(),
                        )
                        if ui.button(tr(state, "save_link"), icon=ui.Icon.CHECK, variant=ui.ButtonVariant.PRIMARY):
                            full_url = join_git_url(_edit_git_host_idx, _edit_git_slug)
                            state.db.update_project(pid, github_url=full_url)
                            _edit_git_link = False
                            state.notify("Saved Git repository link", ui.Tone.SUCCESS)

            # --- Live Work Time Session Bar + Manual Work Hour Logger ---
            with ui.card(id="dash_work_time_card", width=ui.FILL, pad=14, gap=10):
                with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=10):
                    ui.icon(
                        ui.Icon.CLOCK,
                        size=18,
                        color=ui.Color.SUCCESS if state.timer.running else ui.Color.TEXT_MUTED,
                    )
                    ui.badge(
                        tr(state, "active") if state.timer.running else tr(state, "idle"),
                        tone=ui.Tone.SUCCESS if state.timer.running else ui.Tone.NEUTRAL,
                    )

                    pending_tasks = [t for t in tasks if not t["completed"]]
                    task_options = [tr(state, "project_work")] + [
                        f"{'★ ' if t['is_milestone'] else ''}{t['title'][:36]}" for t in pending_tasks
                    ]
                    if _work_target_task_idx >= len(task_options):
                        _work_target_task_idx = 0

                    if state.timer.running or state.timer.accumulated > 0:
                        ui.label(f"{tr(state, 'work_time')}: {state.timer.task_title or tr(state, 'project_work')}")
                        ui.text(format_duration(state.timer.elapsed_seconds()), font=ui.FontRole.MONO, size=18.0, tabular=True)
                    else:
                        _work_target_task_idx = ui.combobox(
                            "dash_work_target",
                            task_options,
                            _work_target_task_idx,
                            width=250,
                        )
                        ui.muted(f"Today: {format_duration(state.db.user_today_work_seconds())} / {state.daily_goal_hours:.1f}h goal")

                    ui.spacer()

                    with ui.id_scope("dash_work_btns"):
                        if state.timer.running:
                            if ui.button(tr(state, "pause"), icon=ui.Icon.PAUSE, variant=ui.ButtonVariant.SECONDARY):
                                state.pause_work()
                            if ui.button(tr(state, "stop_and_log"), icon=ui.Icon.SQUARE, variant=ui.ButtonVariant.PRIMARY):
                                state.stop_and_log_work()
                        elif state.timer.accumulated > 0:
                            if ui.button(tr(state, "resume"), icon=ui.Icon.PLAY, variant=ui.ButtonVariant.PRIMARY):
                                state.resume_work()
                            if ui.button(tr(state, "stop_and_log"), icon=ui.Icon.CHECK, variant=ui.ButtonVariant.SECONDARY):
                                state.stop_and_log_work()
                        else:
                            if ui.button(tr(state, "start_work"), icon=ui.Icon.PLAY, variant=ui.ButtonVariant.PRIMARY):
                                if _work_target_task_idx > 0 and (_work_target_task_idx - 1) < len(pending_tasks):
                                    chosen = pending_tasks[_work_target_task_idx - 1]
                                    state.start_work(chosen["id"], chosen["title"])
                                else:
                                    state.start_work("", tr(state, "project_work"))

                        if ui.button(
                            f"+ {tr(state, 'log_hours')}",
                            icon=ui.Icon.CALENDAR,
                            variant=ui.ButtonVariant.SECONDARY if _show_manual_log else ui.ButtonVariant.OUTLINE,
                        ):
                            _show_manual_log = not _show_manual_log

                if _show_manual_log:
                    ui.separator()
                    with ui.row(width=ui.FILL, align=ui.Align.END, gap=10):
                        with ui.column(gap=4, width=180):
                            ui.muted("Work Date")
                            _manual_work_date = ui.date_picker("manual_work_dt", _manual_work_date, width=ui.FILL)
                        with ui.column(gap=4, width=145):
                            ui.muted("Hours Worked")
                            _manual_hours_val = ui.number(
                                "manual_work_hrs",
                                _manual_hours_val,
                                0.25,
                                16.0,
                                step=0.25,
                                decimals=2,
                                suffix=" h",
                                width=ui.FILL,
                            )
                        if ui.button("Save Local Work Entry", icon=ui.Icon.PLUS, variant=ui.ButtonVariant.PRIMARY):
                            iso_d = _ui_date_to_py(_manual_work_date).isoformat()
                            secs = int(round(_manual_hours_val * 3600))
                            tid = ""
                            if _work_target_task_idx > 0 and (_work_target_task_idx - 1) < len(pending_tasks):
                                tid = pending_tasks[_work_target_task_idx - 1]["id"]
                            state.db.add_task_work_seconds(pid, tid, secs, work_date=iso_d)
                            _selected_date = _manual_work_date
                            _show_manual_log = False
                            state.notify(f"Logged {_manual_hours_val:.2f}h on {iso_d}", ui.Tone.SUCCESS)

            # --- Top KPI Metrics with Sparklines ---
            spark_commits = commit_vals[-14:] if len(commit_vals) >= 14 else commit_vals
            spark_work = work_vals[-14:] if len(work_vals) >= 14 else work_vals
            commit_streak = _compute_streak(gs.daily_commits)
            work_streak = _compute_streak(work_daily_map)

            with ui.row(width=ui.FILL, gap=16, align=ui.Align.STRETCH):
                with ui.card(width=ui.GROW(), height=136, pad=18):
                    ui.metric(
                        tr(state, "total_commits"),
                        str(gs.total_commits),
                        delta_label=f"{commit_streak}d streak" if commit_streak else f"{len(gs.contributors)} authors",
                        spark=spark_commits,
                        icon=ui.Icon.GIT_BRANCH,
                    )
                with ui.card(width=ui.GROW(), height=136, pad=18):
                    ms_txt = f"{done_milestones}/{len(milestones)} milestones" if milestones else "0 milestones"
                    ui.metric(
                        tr(state, "tasks_done"),
                        f"{done_tasks}/{len(tasks)}",
                        delta_label=ms_txt,
                        icon=ui.Icon.CHECK,
                    )
                with ui.card(width=ui.GROW(), height=136, pad=18):
                    ui.metric(
                        tr(state, "project_work_time"),
                        f"{proj_work_secs / 3600.0:.1f}h",
                        delta_label=format_duration(proj_work_secs),
                        icon=ui.Icon.CLOCK,
                    )
                with ui.card(width=ui.GROW(), height=136, pad=18):
                    ui.metric(
                        tr(state, "local_work_hours"),
                        f"{all_local_work_secs / 3600.0:.1f}h",
                        delta_label=f"{work_streak}d streak" if work_streak else "All local projects",
                        spark=spark_work,
                        icon=ui.Icon.ZAP,
                    )

            # --- Dual Calendar Heatmaps + Connected Calendar Section ---
            with ui.card(id="dash_heatmaps_card", width=ui.FILL, pad=22, gap=18):
                with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=10):
                    ui.icon(ui.Icon.CALENDAR, size=18, color=ui.Color.ACCENT)
                    ui.heading(tr(state, "calendar_view"), level=3)
                    ui.spacer()
                    _cal_view_mode = ui.segmented(
                        "dash_cal_mode",
                        [tr(state, "compact_calendar"), tr(state, "month_schedule")],
                        _cal_view_mode,
                    )

                if _cal_view_mode == 0:
                    with ui.row(width=ui.FILL, gap=20, align=ui.Align.START):
                        with ui.column(width=ui.GROW(), gap=16):
                            # 1) Git Commit Calendar Heatmap
                            with ui.card(width=ui.FILL, pad=18, gap=12):
                                with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8):
                                    ui.icon(ui.Icon.GIT_BRANCH, size=16, color=ui.Color.ACCENT)
                                    ui.heading(tr(state, "commit_heatmap"), level=4)
                                    ui.spacer()
                                    active_commit_days = sum(1 for v in commit_vals if v > 0)
                                    ui.muted(f"{int(sum(commit_vals))} commits · {active_commit_days} active days")

                                if gs.valid:
                                    clicked_c = ui.calendar_heatmap(
                                        "git_cal_heatmap",
                                        hm_start_ui,
                                        commit_vals,
                                        cell=10.5,
                                        format="%.0f",
                                        unit="commits",
                                    )
                                    if 0 <= clicked_c < hm_days:
                                        _selected_date = _py_to_ui_date(hm_start_py + timedelta(days=clicked_c))
                                        _month_view_date = _selected_date
                                else:
                                    ui.muted("Folder is not a valid Git repository.")

                            # 2) User Local Work Hours Calendar Heatmap (with Custom User Color!)
                            with ui.card(width=ui.FILL, pad=18, gap=12):
                                with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=10):
                                    ui.icon(ui.Icon.CLOCK, size=16, color=state.work_heatmap_color)
                                    ui.heading(tr(state, "work_heatmap"), level=4)
                                    active_work_days = sum(1 for v in work_vals if v > 0)
                                    ui.muted(f"· {sum(work_vals):.1f} hrs across {active_work_days} days")
                                    ui.spacer()
                                    picked_col = ui.color_picker("work_hm_picker", state.work_heatmap_color)
                                    if color_to_hex(picked_col).lower() != state.work_heatmap_hex.lower():
                                        state.set_work_heatmap_color(picked_col)
                                    if ui.button(
                                        "Presets",
                                        variant=ui.ButtonVariant.SECONDARY if _show_hm_palette else ui.ButtonVariant.GHOST,
                                    ):
                                        _show_hm_palette = not _show_hm_palette
                                    _work_scope_idx = ui.segmented(
                                        "work_hm_scope",
                                        [tr(state, "all_projects"), tr(state, "this_project")],
                                        _work_scope_idx,
                                    )

                                if _show_hm_palette:
                                    with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8, wrap=True):
                                        for preset_name, preset_hex in WORK_HEATMAP_PRESETS:
                                            is_sel = state.work_heatmap_hex.lower() == preset_hex.lower()
                                            with ui.id_scope(f"hm_preset_{preset_name}"):
                                                if ui.chip(preset_name, is_sel) and not is_sel:
                                                    state.set_work_heatmap_color(hex_to_color(preset_hex))

                                clicked_w = ui.calendar_heatmap(
                                    "work_cal_heatmap",
                                    hm_start_ui,
                                    work_vals,
                                    cell=10.5,
                                    color=state.work_heatmap_color,
                                    format="%.1f",
                                    unit="hrs",
                                )
                                if 0 <= clicked_w < hm_days:
                                    _selected_date = _py_to_ui_date(hm_start_py + timedelta(days=clicked_w))
                                    _month_view_date = _selected_date

                        # Connected Interactive Calendar + Selected Date Breakdown
                        with ui.card(width=288, pad=18, gap=12):
                            _selected_date = ui.calendar("dash_activity_cal", _selected_date)
                            sel_iso = _ui_date_to_py(_selected_date).isoformat()
                            day_commits = gs.daily_commits.get(sel_iso, 0)
                            day_work_hrs = work_daily_map.get(sel_iso, 0.0)
                            due_on_day = [t for t in tasks if t.get("due_date") == sel_iso]

                            ui.separator()
                            with ui.row(width=ui.FILL, align=ui.Align.CENTER):
                                ui.label(f"{tr(state, 'selected_day')}: {sel_iso}")
                                ui.spacer()
                                if sel_iso != today.isoformat():
                                    if ui.button("Today", variant=ui.ButtonVariant.GHOST):
                                        _selected_date = ui.Date.today()

                            with ui.row(width=ui.FILL, gap=6, wrap=True):
                                ui.badge(f"{day_commits} commits", tone=ui.Tone.ACCENT if day_commits else ui.Tone.NEUTRAL)
                                ui.badge(f"{day_work_hrs:.2f} hrs", tone=ui.Tone.SUCCESS if day_work_hrs > 0 else ui.Tone.NEUTRAL)
                                if due_on_day:
                                    ui.badge(f"{len(due_on_day)} due", tone=ui.Tone.WARNING)

                            day_commit_objs = [c for c in gs.recent_commits if c.date_iso == sel_iso][:3]
                            for c in day_commit_objs:
                                ui.muted(f"• [{c.sha}] {c.subject[:32]}")

                            for t in due_on_day[:3]:
                                mark = "★" if t["is_milestone"] else ("✓" if t["completed"] else "○")
                                ui.muted(f"{mark} {t['title'][:32]} ({t['progress']}%)")

                            if ui.button(
                                tr(state, "log_hours"),
                                icon=ui.Icon.PLUS,
                                variant=ui.ButtonVariant.OUTLINE,
                                width=ui.FILL,
                            ):
                                _manual_work_date = _selected_date
                                _show_manual_log = True

                else:
                    # Full Month Event Calendar Schedule View
                    month_events: list[ui.MonthEvent] = []
                    for d_iso, cnt in gs.daily_commits.items():
                        if cnt > 0:
                            dp = date.fromisoformat(d_iso)
                            month_events.append(
                                ui.MonthEvent(
                                    f"{cnt} commit{'s' if cnt != 1 else ''}",
                                    _py_to_ui_date(dp),
                                    tone=ui.Tone.ACCENT,
                                )
                            )
                    for d_iso, hrs in work_daily_map.items():
                        if hrs > 0:
                            dp = date.fromisoformat(d_iso)
                            month_events.append(
                                ui.MonthEvent(
                                    f"{hrs:.1f}h work",
                                    _py_to_ui_date(dp),
                                    tone=ui.Tone.SUCCESS,
                                )
                            )
                    for t in tasks:
                        if t.get("due_date"):
                            try:
                                dp = date.fromisoformat(t["due_date"][:10])
                                month_events.append(
                                    ui.MonthEvent(
                                        f"{'★ ' if t['is_milestone'] else ''}{t['title'][:22]}",
                                        _py_to_ui_date(dp),
                                        tone=ui.Tone.WARNING if t["is_milestone"] else ui.Tone.INFO,
                                    )
                                )
                            except ValueError:
                                pass

                    cal_res = ui.month_calendar(
                        "dash_month_cal",
                        _month_view_date,
                        month_events,
                        selected=_selected_date,
                        cell_height=88.0,
                    )
                    if cal_res.month is not None:
                        _month_view_date = cal_res.month

            # --- Performance Analysis: Polygon Ranking Star + Nexa Charts ---
            range_days = [7, 14, 30][_perf_range_idx]
            trend_dates = [today - timedelta(days=i) for i in range(range_days - 1, -1, -1)]
            trend_labels = [d.isoformat()[5:] for d in trend_dates]
            trend_work = [float(work_daily_map.get(d.isoformat(), 0.0)) for d in trend_dates]
            trend_commits = [float(gs.daily_commits.get(d.isoformat(), 0)) for d in trend_dates]

            last7_hrs = sum(work_daily_map.get((today - timedelta(days=i)).isoformat(), 0.0) for i in range(7))
            weekly_goal = max(1.0, state.daily_goal_hours * 7.0)
            score_focus = min(100.0, round((last7_hrs / weekly_goal) * 100.0, 1))

            if tasks:
                avg_task_prog = sum(float(t["progress"]) for t in tasks) / len(tasks)
                done_ratio = (done_tasks * 100.0) / len(tasks)
                score_tasks = min(100.0, round(0.55 * avg_task_prog + 0.45 * done_ratio, 1))
            else:
                score_tasks = 50.0

            if milestones:
                score_milestones = min(100.0, round(sum(float(m["progress"]) for m in milestones) / len(milestones), 1))
            else:
                score_milestones = score_tasks

            commits_14d = sum(gs.daily_commits.get((today - timedelta(days=i)).isoformat(), 0) for i in range(14))
            score_commits = (
                min(100.0, round((commits_14d / 14.0) * 100.0, 1))
                if gs.total_commits == 0
                else min(100.0, max(25.0, round((commits_14d / 12.0) * 100.0, 1)))
            )

            active_14d = sum(
                1
                for i in range(14)
                if gs.daily_commits.get((today - timedelta(days=i)).isoformat(), 0) > 0
                or work_daily_map.get((today - timedelta(days=i)).isoformat(), 0.0) > 0
            )
            score_consistency = min(100.0, round((active_14d / 10.0) * 100.0, 1))

            rich_md_tasks = sum(1 for t in tasks if (t.get("description") or "").strip())
            score_docs = min(100.0, round((len(notes) * 22.0) + (rich_md_tasks * 15.0), 1))

            radar_axes = ["Work Hours", "Tasks", "Milestones", "Commits", "Consistency", "Docs"]
            radar_scores = [score_focus, score_tasks, score_milestones, score_commits, score_consistency, score_docs]
            overall_score = round(sum(radar_scores) / len(radar_scores), 1)

            if overall_score >= 85:
                rank_letter, rank_tone = "S", ui.Tone.SUCCESS
            elif overall_score >= 70:
                rank_letter, rank_tone = "A", ui.Tone.ACCENT
            elif overall_score >= 50:
                rank_letter, rank_tone = "B", ui.Tone.INFO
            else:
                rank_letter, rank_tone = "C", ui.Tone.WARNING
            star_rating = max(1, min(5, int(round(overall_score / 20.0))))

            with ui.row(width=ui.FILL, gap=20, align=ui.Align.STRETCH):
                # Left: Polygon Ranking Star (Radar Chart + Star Rating)
                with ui.card(width=390, pad=22, gap=14, align=ui.Align.CENTER):
                    with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8):
                        ui.icon(ui.Icon.AWARD, size=18, color=ui.Color.ACCENT)
                        ui.heading(tr(state, "polygon_ranking"), level=3)
                        ui.spacer()
                        ui.badge(f"{tr(state, 'overall_rank')} {rank_letter} · {overall_score:.0f}", tone=rank_tone)

                    ui.radar_chart(
                        "perf_polygon_star",
                        [
                            ui.Series("Current", radar_scores, color=state.work_heatmap_color),
                            ui.Series("Benchmark", [75.0] * 6, color=ui.Color(148, 163, 184, 150)),
                        ],
                        radar_axes,
                        size=246,
                        max_value=100.0,
                        format="%.0f",
                    )

                    with ui.row(width=ui.FILL, align=ui.Align.CENTER):
                        ui.rating("perf_star_rating", star_rating, max_stars=5)
                        ui.spacer()
                        ui.muted(f"Goal: {state.daily_goal_hours:.1f}h/day")

                # Right: Multi-Mode Performance Charts
                with ui.card(width=ui.GROW(), pad=22, gap=14):
                    with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8):
                        ui.icon(ui.Icon.TRENDING_UP, size=18, color=ui.Color.ACCENT)
                        ui.heading(tr(state, "performance_analysis"), level=3)
                        ui.spacer()
                        _perf_range_idx = ui.segmented("perf_range_seg", ["7d", "14d", "30d"], _perf_range_idx)
                        _perf_chart_tab = ui.segmented(
                            "perf_chart_mode",
                            ["Area", "Bars", "Mix"],
                            _perf_chart_tab,
                        )

                    if _perf_chart_tab == 0:
                        ui.line_chart(
                            "perf_area_chart",
                            [
                                ui.Series("Local Work (hrs)", trend_work, color=state.work_heatmap_color),
                                ui.Series("Git Commits", trend_commits),
                            ],
                            width=ui.FILL,
                            height=245.0,
                            labels=trend_labels,
                            area=True,
                            smooth=True,
                            format="%.1f",
                            annotations=[
                                ui.ChartAnnotation(
                                    kind=ui.AnnotationKind.Y,
                                    y=state.daily_goal_hours,
                                    label=f"Goal {state.daily_goal_hours:.1f}h",
                                    accent=True,
                                )
                            ],
                        )
                    elif _perf_chart_tab == 1:
                        ui.bar_chart(
                            "perf_bar_chart",
                            [
                                ui.Series("Local Work (hrs)", trend_work, color=state.work_heatmap_color),
                                ui.Series("Git Commits", trend_commits),
                            ],
                            width=ui.FILL,
                            height=245.0,
                            labels=trend_labels,
                            format="%.1f",
                        )
                    else:
                        with ui.row(width=ui.FILL, gap=16, align=ui.Align.CENTER):
                            in_prog_cnt = sum(1 for t in tasks if not t["completed"] and t["progress"] > 0)
                            todo_cnt = max(0, len(tasks) - done_tasks - in_prog_cnt)
                            donut_vals = [float(done_tasks), float(in_prog_cnt), float(todo_cnt)]
                            donut_labels = ["Completed", "In Progress", "Todo"]
                            if sum(donut_vals) == 0:
                                donut_vals = [1.0]
                                donut_labels = ["No Tasks Yet"]
                            ui.donut_chart(
                                "perf_task_donut",
                                donut_vals,
                                donut_labels,
                                width=230,
                                height=220.0,
                                format="%.0f",
                            )
                            with ui.column(width=ui.GROW(), gap=8):
                                ui.heading("Commit Actions", level=4)
                                if gs.action_counts:
                                    viz_items = [
                                        ui.VizItem(label=act, value=float(cnt))
                                        for act, cnt in list(gs.action_counts.items())[:6]
                                    ]
                                    ui.bar_list("perf_act_bars", viz_items, width=ui.FILL, format="%.0f")
                                else:
                                    ui.muted("No conventional commits analyzed yet.")

            # --- Bottom Row: Top Contributors + Recent Commits ---
            with ui.row(width=ui.FILL, gap=16, align=ui.Align.START):
                with ui.card(width=360, pad=18, gap=10):
                    ui.heading(tr(state, "top_contributors"), level=3)
                    if gs.contributors:
                        contrib_items = [
                            ui.VizItem(label=name, value=float(cnt))
                            for name, cnt in gs.contributors[:6]
                        ]
                        ui.bar_list("dash_contrib_list", contrib_items, width=ui.FILL, format="%.0f")
                    else:
                        ui.muted("No contributors found.")

                with ui.card(width=ui.GROW(), pad=18, gap=10):
                    with ui.row(width=ui.FILL, align=ui.Align.CENTER):
                        ui.heading(tr(state, "recent_commits"), level=3)
                        ui.spacer()
                        if ui.button("Open Git Workbench", icon=ui.Icon.GIT_BRANCH, variant=ui.ButtonVariant.GHOST):
                            state.current_view = "git"

                    if not gs.recent_commits:
                        ui.muted("No commits yet.")
                    else:
                        for c in gs.recent_commits[:7]:
                            with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=10):
                                ui.code(c.sha[:7])
                                ui.badge(c.action, tone=ui.Tone.ACCENT)
                                with ui.column(width=ui.GROW(), gap=1):
                                    ui.label(c.subject)
                                    ui.muted(f"{c.author} · {c.date_iso}")
