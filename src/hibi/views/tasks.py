from __future__ import annotations

from datetime import date, timedelta
import zlib
import nexa as ui
from nexa._context_var import get_current_ui

from ..db import parse_iso_date
from ..i18n import rtl_input, rtl_search, rtl_textarea, tr
from ..markdown_view import markdown_apply_task, render_markdown, resolve_wikilink_note
from ..state import HibiState, format_duration, hex_to_color
from ..workspace import has_explicit_priority, parse_quick_add


PRIORITIES = ["low", "medium", "high", "urgent"]
PRIORITY_LABELS = ["Low", "Medium", "High", "Urgent"]
PRIORITY_TONES = {
    "low": ui.Tone.NEUTRAL,
    "medium": ui.Tone.ACCENT,
    "high": ui.Tone.WARNING,
    "urgent": ui.Tone.DANGER,
}

KANBAN_COLS: list[tuple[str, str]] = [
    ("backlog", "Backlog"),
    ("todo", "Todo"),
    ("in_progress", "In Progress"),
    ("review", "Review"),
    ("done", "Done"),
]

KANBAN_COL_FA: dict[str, str] = {
    "backlog": "پشتوانه",
    "todo": "برای انجام",
    "in_progress": "در حال انجام",
    "review": "بازبینی",
    "done": "انجام‌شده",
}

KANBAN_COL_DOTS: dict[str, str] = {
    "backlog": "#64748b",
    "todo": "#3b82f6",
    "in_progress": "#f59e0b",
    "review": "#a855f7",
    "done": "#10b981",
}


_new_title: str = ""
_new_prio_idx: int = 1
_new_col_idx: int = 1
_new_cat: str = "General"
_new_has_due: bool = True
_new_due_date: ui.Date = ui.Date.today()
_new_is_milestone: bool = False
_new_ms_label: str = ""
_new_tag_selected: list[bool] = []
_show_creator_drawer: bool = False

_search_q: str = ""
_filter_idx: int = 0          # 0=All, 1=Todos, 2=Milestones, 3=Pending, 4=Completed
_filter_tag_selected: list[bool] = []

_kb_milestones_only: bool = False
_kb_kind_idx: int = 0         # 0=All, 1=Todos, 2=Milestones
_kb_quick_col: str = ""
_kb_quick_title: str = ""

_insp_pid: str = ""
_insp_task_id: str = ""
_insp_title: str = ""
_insp_cat: str = ""
_insp_ms_label: str = ""
_insp_md: str = ""
_insp_md_mode: int = 2        # 0=Checklist Preview, 1=Edit Markdown, 2=Dual Pane
_insp_step_input: str = ""
_insp_new_tag: str = ""

_task_cal_month_date: ui.Date = ui.Date.today()


def _sync_bool_len(flags: list[bool], length: int) -> list[bool]:
    if len(flags) < length:
        return flags + [False] * (length - len(flags))
    if len(flags) > length:
        return flags[:length]
    return flags


def _ui_to_iso(d: ui.Date) -> str:
    try:
        return date(int(d.year), int(d.month), int(d.day)).isoformat()
    except ValueError:
        return date.today().isoformat()


def _iso_to_ui(iso_str: str) -> ui.Date:
    d = parse_iso_date(iso_str)
    return ui.Date(d.year, d.month, d.day)


def _load_inspector(task: dict) -> None:
    global _insp_task_id, _insp_title, _insp_cat, _insp_ms_label, _insp_md
    _insp_task_id = task["id"]
    _insp_title = task["title"]
    _insp_cat = task.get("category") or "General"
    _insp_ms_label = task.get("milestone_label") or ""
    _insp_md = task.get("description") or ""


def _kanban_col_label(state: HibiState, col_key: str, en_label: str) -> str:
    if state.language == "fa":
        return KANBAN_COL_FA.get(col_key, en_label)
    return en_label


def _task_card_int_id(task_id: str, used: set[int]) -> int:
    cid = (zlib.crc32(task_id.encode("utf-8")) & 0x3FFFFFFF) or 1
    while cid in used:
        cid = (cid + 1) & 0x3FFFFFFF or 1
    used.add(cid)
    return cid


def draw_tasks(state: HibiState) -> None:
    global _new_title, _new_prio_idx, _new_col_idx, _new_cat, _new_has_due, _new_due_date
    global _new_is_milestone, _new_ms_label, _new_tag_selected, _show_creator_drawer
    global _search_q, _filter_idx, _filter_tag_selected
    global _insp_pid, _insp_task_id, _insp_title, _insp_cat, _insp_ms_label, _insp_md
    global _insp_md_mode, _insp_step_input, _insp_new_tag

    proj = state.active_project
    if not proj:
        return

    pid = proj["id"]
    if _insp_pid != pid:
        _insp_pid = pid
        _insp_task_id = ""

    all_tags = state.db.list_tags(pid)
    _new_tag_selected = _sync_bool_len(_new_tag_selected, len(all_tags))
    _filter_tag_selected = _sync_bool_len(_filter_tag_selected, len(all_tags))

    tasks = state.db.list_tasks(pid)
    done_cnt = sum(1 for t in tasks if t["completed"])
    milestones = [t for t in tasks if t["is_milestone"]]
    done_ms = sum(1 for m in milestones if m["completed"])
    avg_progress = int(round(sum(t["progress"] for t in tasks) / len(tasks))) if tasks else 0

    if state.selected_task_id:
        match = next((t for t in tasks if t["id"] == state.selected_task_id), None)
        if match:
            _load_inspector(match)
            if _filter_idx == 1 and match["is_milestone"]:
                _filter_idx = 0
            elif _filter_idx == 2 and not match["is_milestone"]:
                _filter_idx = 0
            elif _filter_idx == 3 and match["completed"]:
                _filter_idx = 0
            elif _filter_idx == 4 and not match["completed"]:
                _filter_idx = 0
        state.selected_task_id = ""
    elif not _insp_task_id and tasks:
        _load_inspector(tasks[0])

    ms_kind_lbl = tr(state, "milestone") if state.is_rtl else f"⚑ {tr(state, 'milestone')}"

    with (
        ui.scroll("tasks_scroll", width=ui.FILL, height=ui.FILL),
        ui.column(width=ui.FILL, pad=28, gap=16, direction=state.direction),
    ):
        # --- Header Row (Title + Add Task / Milestone Button) ---
        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=16, wrap=True):
            with ui.column(gap=4, width=ui.GROW()):
                ui.heading(f"{proj['name']} — {tr(state, 'nav_tasks')}", level=2)
                ui.muted(
                    f"{done_cnt}/{len(tasks)} completed · {done_ms}/{len(milestones)} milestones · {avg_progress}% overall progress"
                )

            if ui.button(
                tr(state, "close_composer") if _show_creator_drawer else tr(state, "add_task"),
                icon=ui.Icon.X if _show_creator_drawer else ui.Icon.PLUS,
                variant=ui.ButtonVariant.SECONDARY if _show_creator_drawer else ui.ButtonVariant.PRIMARY,
            ):
                _show_creator_drawer = not _show_creator_drawer
                if _show_creator_drawer and _filter_idx == 2:
                    _new_is_milestone = True
                elif _show_creator_drawer and _filter_idx == 1:
                    _new_is_milestone = False

        # --- Full-Width View Tabs Row (Zero Clipping!) ---
        state.tasks_tab = ui.tabs(
            "work_tabs",
            [
                tr(state, "todo_milestones"),
                tr(state, "kanban_board"),
                tr(state, "gantt_chart"),
                tr(state, "task_calendar"),
            ],
            state.tasks_tab,
        )

        # --- Collapsible Rich Task / Milestone Composer Drawer ---
        if _show_creator_drawer:
            with ui.id_scope("task_composer_scope"):
                with ui.card(id="tasks_creator_card", width=ui.FILL, pad=20, gap=14):
                    with ui.row(width=ui.FILL, gap=12, align=ui.Align.CENTER, wrap=True):
                        kind_idx = ui.segmented(
                            "new_task_kind_seg",
                            [tr(state, "todo_item"), ms_kind_lbl],
                            1 if _new_is_milestone else 0,
                        )
                        _new_is_milestone = kind_idx == 1

                        _new_title = rtl_input(
                            "new_task_title",
                            _new_title,
                            placeholder=tr(state, "new_task_placeholder"),
                            clearable=True,
                            width=ui.GROW(),
                        )
                        col_labels_ui = [_kanban_col_label(state, k, lbl) for k, lbl in KANBAN_COLS]
                        _new_col_idx = ui.select("new_task_col", col_labels_ui, _new_col_idx, width=140)
                        _new_prio_idx = ui.select("new_task_prio", PRIORITY_LABELS, _new_prio_idx, width=120)

                    with ui.row(width=ui.FILL, gap=12, align=ui.Align.CENTER, wrap=True):
                        _new_cat = rtl_input("new_task_cat", _new_cat, placeholder="Category", width=150)
                        if _new_is_milestone:
                            _new_ms_label = rtl_input(
                                "new_task_ms_lbl",
                                _new_ms_label,
                                placeholder=f"{tr(state, 'milestone_label')} (e.g. v1.0)",
                                width=175,
                            )
                        with ui.id_scope("new_task_due_chk"):
                            _new_has_due = ui.checkbox(tr(state, "due_date"), _new_has_due)
                        if _new_has_due:
                            _new_due_date = ui.date_picker("new_task_due_dp", _new_due_date, width=165)

                        _new_tag_selected = ui.multi_select(
                            "new_task_tags_ms",
                            all_tags,
                            _new_tag_selected,
                            placeholder=tr(state, "select_tags"),
                            max_chips=3,
                            width=ui.GROW(),
                        )

                        submit_lbl = tr(state, "add_milestone") if _new_is_milestone else tr(state, "add_task")
                        if ui.button(submit_lbl, icon=ui.Icon.FLAG if _new_is_milestone else ui.Icon.CHECK, variant=ui.ButtonVariant.PRIMARY):
                            if _new_title.strip():
                                try:
                                    parsed = parse_quick_add(_new_title)
                                except ValueError as exc:
                                    state.notify(str(exc), ui.Tone.WARNING)
                                    parsed = None
                                if parsed is not None:
                                    chosen_tags = list(dict.fromkeys([
                                        *(tag for tag, sel in zip(all_tags, _new_tag_selected) if sel),
                                        *parsed["tags"],
                                    ]))
                                    for tg in parsed["tags"]:
                                        state.db.add_tag(tg)
                                    if _new_is_milestone and "milestone" not in chosen_tags:
                                        chosen_tags.append("milestone")
                                    due_str = parsed["due_date"] or (_ui_to_iso(_new_due_date) if _new_has_due else "")
                                    prio_val = parsed["priority"] if has_explicit_priority(_new_title) else PRIORITIES[_new_prio_idx]
                                    target_col = KANBAN_COLS[_new_col_idx][0] if 0 <= _new_col_idx < len(KANBAN_COLS) else "todo"
                                    starter_md = (
                                        f"### {parsed['title']}\n- [ ] Define scope\n- [ ] Implement & verify\n"
                                        if _new_is_milestone
                                        else ""
                                    )
                                    eff_ms_lbl = (
                                        (_new_ms_label.strip() or tr(state, "milestone"))
                                        if _new_is_milestone
                                        else ""
                                    )
                                    was_ms = _new_is_milestone
                                    tid = state.db.add_task(
                                        pid,
                                        parsed["title"],
                                        priority=prio_val,
                                        due_date=due_str,
                                        category=_new_cat,
                                        col=target_col,
                                        tags=chosen_tags,
                                        description=starter_md,
                                        is_milestone=was_ms,
                                        milestone_label=eff_ms_lbl,
                                    )
                                    _new_title = ""
                                    _new_ms_label = ""
                                    _new_is_milestone = False
                                    _new_tag_selected = [False] * len(state.db.list_tags(pid))
                                    _show_creator_drawer = False
                                    if _filter_idx == 1 and was_ms:
                                        _filter_idx = 2
                                    elif _filter_idx == 2 and not was_ms:
                                        _filter_idx = 1
                                    elif _filter_idx == 4:
                                        _filter_idx = 0
                                    tasks = state.db.list_tasks(pid)
                                    created = next((x for x in tasks if x["id"] == tid), None)
                                    if created:
                                        _load_inspector(created)
                                    state.notify("Milestone created" if was_ms else "Task created", ui.Tone.SUCCESS)

        if state.tasks_tab == 0:
            _draw_todo_and_inspector(state, tasks, all_tags)
        elif state.tasks_tab == 1:
            _draw_kanban_tab(state, tasks, all_tags)
        elif state.tasks_tab == 2:
            _draw_gantt_tab(state, tasks)
        else:
            _draw_task_calendar_tab(state, tasks)


def _draw_todo_and_inspector(state: HibiState, tasks: list[dict], all_tags: list[str]) -> None:
    global _search_q, _filter_idx, _filter_tag_selected
    global _insp_task_id, _insp_title, _insp_cat, _insp_ms_label, _insp_md
    global _insp_md_mode, _insp_step_input, _insp_new_tag

    with ui.row(width=ui.FILL, gap=12, align=ui.Align.CENTER, wrap=True):
        _search_q = rtl_search(
            "todo_search",
            _search_q,
            placeholder="Search tasks, markdown, or milestones...",
            width=260,
        )
        ms_seg_label = tr(state, "milestones_only") if state.is_rtl else f"⚑ {tr(state, 'milestones_only')}"
        _filter_idx = ui.segmented(
            "todo_filter_seg",
            [
                tr(state, "all"),
                tr(state, "todos_only"),
                ms_seg_label,
                tr(state, "pending"),
                tr(state, "completed"),
            ],
            _filter_idx if 0 <= _filter_idx <= 4 else 0,
        )
        _filter_tag_selected = ui.multi_select(
            "filter_task_tags_ms",
            all_tags,
            _filter_tag_selected,
            placeholder="Filter by tags...",
            max_chips=2,
            width=230,
        )

    active_filter_tags = {tag for tag, sel in zip(all_tags, _filter_tag_selected) if sel}

    filtered: list[dict] = []
    q = _search_q.strip().lower()
    for t in tasks:
        if _filter_idx == 1 and t["is_milestone"]:
            continue
        if _filter_idx == 2 and not t["is_milestone"]:
            continue
        if _filter_idx == 3 and t["completed"]:
            continue
        if _filter_idx == 4 and not t["completed"]:
            continue
        if active_filter_tags and not active_filter_tags.issubset(set(t["tags_list"])):
            continue
        if q:
            haystack = (
                f"{t['title']} {t['category']} {t.get('milestone_label', '')} "
                f"{t.get('description', '')} {' '.join(t['tags_list'])}"
            ).lower()
            if q not in haystack:
                continue
        filtered.append(t)

    # Keep Inspector strictly synchronized with the visible filtered list!
    selected_task = next((t for t in filtered if t["id"] == _insp_task_id), None)
    if selected_task is None and filtered:
        selected_task = filtered[0]
        _load_inspector(selected_task)

    # Spacious Open-Gap Two-Pane Layout
    vh = float(get_current_ui().viewport_size.y)
    pane_h = max(480.0, vh - (420.0 if _show_creator_drawer else 255.0))
    with ui.row(width=ui.FILL, height=pane_h, gap=24, align=ui.Align.STRETCH):
        # Pane 1: Clickable Task & Milestone Cards
        with ui.scroll("todo_list_scroll", width=ui.GROW(52), height=ui.FILL):
            with ui.column(width=ui.FILL, gap=14, pad_bottom=10):
                if not filtered:
                    with ui.card(width=ui.FILL, pad=28):
                        ui.empty_state(
                            "No matching items",
                            description="Create a todo or milestone above, or switch your filter above.",
                            icon=ui.Icon.FLAG if _filter_idx == 2 else ui.Icon.CHECK,
                        )
                else:
                    for t in filtered:
                        tid = t["id"]
                        done = bool(t["completed"])
                        is_sel = selected_task is not None and selected_task["id"] == tid
                        is_running = state.timer.running and state.timer.task_id == tid
                        live_secs = int(t["work_seconds"]) + (state.timer.elapsed_seconds() if is_running else 0)
                        prog_val = float(t["progress"]) / 100.0
                        chk = t.get("checklist")
                        row_action_clicked = False

                        with ui.id_scope(f"todo_row_{tid}"):
                            with ui.card(
                                id=f"todo_card_{tid}",
                                width=ui.FILL,
                                pad=18,
                                gap=12,
                                hoverable=True,
                                selected=is_sel,
                            ) as card_scope:
                                with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=12):
                                    new_done = ui.checkbox("", done)
                                    if new_done != done:
                                        row_action_clicked = True
                                        state.db.toggle_task(tid)
                                        refreshed = state.db.get_task(tid)
                                        if refreshed and _insp_task_id == tid:
                                            _load_inspector(refreshed)
                                            selected_task = refreshed

                                    with ui.column(gap=6, width=ui.GROW()):
                                        with ui.row(gap=8, align=ui.Align.CENTER, wrap=True):
                                            if t["is_milestone"]:
                                                ms_lbl = t.get("milestone_label") or tr(state, "milestone")
                                                ui.badge(f"⚑ {ms_lbl}", tone=ui.Tone.WARNING)
                                            if done:
                                                ui.muted(t["title"])
                                            else:
                                                ui.label(t["title"])

                                        with ui.row(gap=8, align=ui.Align.CENTER, wrap=True):
                                            ui.badge(
                                                t["priority"].upper(),
                                                tone=PRIORITY_TONES.get(t["priority"], ui.Tone.NEUTRAL),
                                            )
                                            ui.badge(t["category"], tone=ui.Tone.NEUTRAL)
                                            for tg in t["tags_list"][:3]:
                                                ui.badge(f"#{tg}", tone=ui.Tone.INFO)
                                            if t["due_date"]:
                                                ui.muted(str(t["due_date"]))
                                            if chk is not None:
                                                ui.muted(f"☑ {chk[0]}/{chk[1]}")
                                            t_pref = state.workspace.preferences(tid)
                                            t_act = state.workspace.actual_pomodoros(tid)
                                            if t_pref["repeat"]:
                                                ui.badge(f"↻ {t_pref['repeat']}", tone=ui.Tone.NEUTRAL)
                                            if t_pref["estimate"] > 0 or t_act > 0:
                                                est_lbl = f"{t_act}/{t_pref['estimate']}" if t_pref["estimate"] > 0 else str(t_act)
                                                ui.badge(f"🍅 {est_lbl}", tone=ui.Tone.ACCENT)
                                            if live_secs > 0:
                                                ui.badge(format_duration(live_secs), tone=ui.Tone.ACCENT)

                                    if is_running:
                                        if ui.button("Stop", icon=ui.Icon.SQUARE, variant=ui.ButtonVariant.PRIMARY):
                                            row_action_clicked = True
                                            state.stop_and_log_work()
                                    elif not done:
                                        if ui.icon_button(ui.Icon.CLOCK, tooltip=tr(state, "nav_pomodoro")):
                                            row_action_clicked = True
                                            state.start_pomodoro(tid, t["title"], open_view=True)
                                        if ui.icon_button(ui.Icon.PLAY, tooltip=tr(state, "start_work")):
                                            row_action_clicked = True
                                            state.start_work(tid, t["title"])

                                    if ui.button(
                                        "Selected" if is_sel else "Inspect",
                                        icon=ui.Icon.SLIDERS_HORIZONTAL,
                                        variant=ui.ButtonVariant.SECONDARY if is_sel else ui.ButtonVariant.GHOST,
                                    ):
                                        row_action_clicked = True
                                        _load_inspector(t)
                                        selected_task = t

                                ui.progress(
                                    prog_val,
                                    width=ui.FILL,
                                    show_value=True,
                                    tone=ui.Tone.SUCCESS
                                    if t["progress"] >= 100
                                    else (ui.Tone.WARNING if t["is_milestone"] else ui.Tone.ACCENT),
                                )

                            if card_scope.clicked and not row_action_clicked:
                                _load_inspector(t)
                                selected_task = t

        # Pane 2: Task & Milestone Inspector
        with ui.card(id="task_inspector_card", width=ui.GROW(48), height=ui.FILL, pad=24, gap=16):
            if selected_task is None:
                ui.empty_state(
                    "Select a Todo or Milestone",
                    description="Click any card on the left to inspect its type, progress, dates, tags, and checklist.",
                    icon=ui.Icon.CHECK,
                )
            else:
                tid = selected_task["id"]
                if _insp_task_id != tid:
                    _load_inspector(selected_task)

                insp_ms_lbl = tr(state, "milestone") if state.is_rtl else f"⚑ {tr(state, 'milestone')}"

                with ui.scroll("task_inspector_scroll", width=ui.FILL, height=ui.FILL):
                    with ui.id_scope(f"insp_{tid}"):
                        with ui.column(width=ui.FILL, gap=14):
                            with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=10):
                                ui.icon(
                                    ui.Icon.FLAG if selected_task["is_milestone"] else ui.Icon.CHECK,
                                    size=18,
                                    color=ui.Color.WARNING if selected_task["is_milestone"] else ui.Color.ACCENT,
                                )
                                _insp_title = rtl_input("insp_task_title", _insp_title, width=ui.GROW())
                                if _insp_title.strip() and _insp_title.strip() != selected_task["title"]:
                                    state.db.update_task(tid, title=_insp_title)
                                    selected_task = state.db.get_task(tid) or selected_task

                                deleted = False
                                if ui.confirm_button("Delete", confirm_label="Confirm?"):
                                    state.db.delete_task(tid)
                                    _insp_task_id = ""
                                    state.notify("Task deleted", ui.Tone.NEUTRAL)
                                    deleted = True

                            if not deleted:
                                # Explicit Todo vs Milestone Type Selector Row
                                with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=10, wrap=True):
                                    cur_is_ms = bool(selected_task["is_milestone"])
                                    new_kind_idx = ui.segmented(
                                        "insp_task_kind_seg",
                                        [tr(state, "todo_item"), insp_ms_lbl],
                                        1 if cur_is_ms else 0,
                                    )
                                    new_is_ms = new_kind_idx == 1
                                    if new_is_ms != cur_is_ms:
                                        upd_tags = list(selected_task["tags_list"])
                                        if new_is_ms and "milestone" not in upd_tags:
                                            state.db.add_tag("milestone")
                                            upd_tags.append("milestone")
                                        elif not new_is_ms and "milestone" in upd_tags:
                                            upd_tags = [tg for tg in upd_tags if tg != "milestone"]
                                        next_ms_lbl = (
                                            (selected_task.get("milestone_label") or tr(state, "milestone"))
                                            if new_is_ms
                                            else (selected_task.get("milestone_label") or "")
                                        )
                                        state.db.update_task(
                                            tid,
                                            is_milestone=new_is_ms,
                                            milestone_label=next_ms_lbl,
                                            tags=upd_tags,
                                        )
                                        if _filter_idx == 1 and new_is_ms:
                                            _filter_idx = 2
                                        elif _filter_idx == 2 and not new_is_ms:
                                            _filter_idx = 1
                                        selected_task = state.db.get_task(tid) or selected_task
                                        _insp_ms_label = selected_task.get("milestone_label") or ""

                                    if selected_task["is_milestone"]:
                                        _insp_ms_label = rtl_input(
                                            "insp_ms_lbl",
                                            _insp_ms_label,
                                            placeholder=f"{tr(state, 'milestone_label')} (e.g. v1.0)",
                                            width=ui.GROW(),
                                        )
                                        if _insp_ms_label.strip() != (selected_task.get("milestone_label") or ""):
                                            state.db.update_task(tid, milestone_label=_insp_ms_label)
                                            selected_task = state.db.get_task(tid) or selected_task
                                chk = selected_task.get("checklist")
                                cur_prog = int(selected_task["progress"])
                                with ui.card(width=ui.FILL, pad=14, gap=10, muted=True):
                                    with ui.row(width=ui.FILL, align=ui.Align.CENTER):
                                        ui.label(tr(state, "connected_progress"))
                                        ui.spacer()
                                        if chk is not None:
                                            ui.badge(
                                                f"☑ {chk[0]}/{chk[1]} · {chk[2]}%",
                                                tone=ui.Tone.SUCCESS if chk[2] == 100 else ui.Tone.ACCENT,
                                            )
                                        else:
                                            ui.badge(
                                                f"{cur_prog}%",
                                                tone=ui.Tone.SUCCESS if cur_prog == 100 else ui.Tone.ACCENT,
                                            )

                                    ui.progress(
                                        cur_prog / 100.0,
                                        width=ui.FILL,
                                        show_value=True,
                                        tone=ui.Tone.SUCCESS if cur_prog >= 100 else ui.Tone.ACCENT,
                                    )

                                    if chk is None:
                                        new_prog_f = ui.slider(
                                            tr(state, "manual_progress"),
                                            float(cur_prog),
                                            0.0,
                                            100.0,
                                            step=5.0,
                                            show_value=True,
                                            format="%.0f%%",
                                            width=ui.FILL,
                                        )
                                        if int(round(new_prog_f)) != cur_prog:
                                            state.db.update_task(tid, progress=int(round(new_prog_f)))

                                # 2x2 Inspector Metadata Grid
                                with ui.row(width=ui.FILL, gap=14, align=ui.Align.END):
                                    with ui.column(gap=6, width=ui.GROW()):
                                        ui.muted("Priority")
                                        cur_p_idx = PRIORITIES.index(selected_task["priority"]) if selected_task["priority"] in PRIORITIES else 1
                                        new_p_idx = ui.select("insp_prio", PRIORITY_LABELS, cur_p_idx, width=ui.FILL)
                                        if new_p_idx != cur_p_idx:
                                            state.db.update_task(tid, priority=PRIORITIES[new_p_idx])

                                    with ui.column(gap=6, width=ui.GROW()):
                                        ui.muted("Stage")
                                        col_keys = [k for k, _ in KANBAN_COLS]
                                        col_names = [_kanban_col_label(state, k, lbl) for k, lbl in KANBAN_COLS]
                                        cur_c_idx = col_keys.index(selected_task["col"]) if selected_task["col"] in col_keys else 1
                                        new_c_idx = ui.select("insp_col", col_names, cur_c_idx, width=ui.FILL)
                                        if new_c_idx != cur_c_idx:
                                            state.db.move_task_column(tid, col_keys[new_c_idx])

                                with ui.row(width=ui.FILL, gap=14, align=ui.Align.END):
                                    with ui.column(gap=6, width=ui.GROW()):
                                        ui.muted("Category")
                                        _insp_cat = rtl_input("insp_cat_in", _insp_cat, width=ui.FILL)
                                        if _insp_cat.strip() and _insp_cat.strip() != selected_task["category"]:
                                            state.db.update_task(tid, category=_insp_cat)
                                            selected_task = state.db.get_task(tid) or selected_task

                                # Start Date, Due Date & Duration
                                with ui.row(width=ui.FILL, gap=10, align=ui.Align.END):
                                    with ui.column(gap=6, width=ui.GROW()):
                                        ui.muted(tr(state, "start_date"))
                                        cur_s_ui = _iso_to_ui(selected_task.get("start_date") or "")
                                        new_s_ui = ui.date_picker("insp_start_dp", cur_s_ui, width=ui.FILL)
                                        new_s_iso = _ui_to_iso(new_s_ui)
                                        if new_s_iso != (selected_task.get("start_date") or _ui_to_iso(cur_s_ui)):
                                            state.db.update_task(tid, start_date=new_s_iso)

                                    with ui.column(gap=6, width=ui.GROW()):
                                        ui.muted(tr(state, "due_date"))
                                        has_due = bool(selected_task.get("due_date"))
                                        cur_d_ui = _iso_to_ui(selected_task.get("due_date") or "")
                                        new_d_ui = ui.date_picker("insp_due_dp", cur_d_ui, width=ui.FILL)
                                        new_d_iso = _ui_to_iso(new_d_ui)
                                        if has_due and new_d_iso != selected_task.get("due_date"):
                                            state.db.update_task(tid, due_date=new_d_iso)
                                        elif not has_due and new_d_ui != cur_d_ui:
                                            state.db.update_task(tid, due_date=new_d_iso)

                                    if not selected_task.get("due_date"):
                                        if ui.button("Today", variant=ui.ButtonVariant.OUTLINE):
                                            state.db.update_task(tid, due_date=date.today().isoformat())
                                    else:
                                        if ui.button("Clear", variant=ui.ButtonVariant.GHOST):
                                            state.db.update_task(tid, due_date="")

                                    with ui.column(gap=6, width=105):
                                        ui.muted("Duration")
                                        cur_dur = float(selected_task.get("duration_days", 3))
                                        new_dur = ui.number("insp_dur", cur_dur, 1.0, 180.0, step=1.0, suffix="d", width=ui.FILL)
                                        if int(new_dur) != int(cur_dur):
                                            state.db.update_task(tid, duration_days=int(new_dur))

                                # Multi-Select Tags
                                with ui.column(width=ui.FILL, gap=8):
                                    ui.muted(tr(state, "tags"))
                                    task_tag_set = set(selected_task["tags_list"])
                                    sel_flags = [tg in task_tag_set for tg in all_tags]
                                    new_flags = ui.multi_select(
                                        "insp_tags_ms",
                                        all_tags,
                                        sel_flags,
                                        placeholder=tr(state, "select_tags"),
                                        max_chips=5,
                                        width=ui.FILL,
                                    )
                                    if new_flags != sel_flags:
                                        updated_tags = [tg for tg, flg in zip(all_tags, new_flags) if flg]
                                        state.db.update_task(tid, tags=updated_tags)

                                    with ui.row(width=ui.FILL, gap=8, align=ui.Align.CENTER):
                                        _insp_new_tag = rtl_input(
                                            "insp_add_custom_tag",
                                            _insp_new_tag,
                                            placeholder="New custom tag...",
                                            width=175,
                                        )
                                        if ui.button("Add Tag", icon=ui.Icon.PLUS, variant=ui.ButtonVariant.OUTLINE):
                                            clean_tg = _insp_new_tag.strip().lstrip("#")
                                            if clean_tg:
                                                state.db.add_tag(clean_tg)
                                                merged = list(selected_task["tags_list"])
                                                if clean_tg not in merged:
                                                    merged.append(clean_tg)
                                                state.db.update_task(tid, tags=merged)
                                                _insp_new_tag = ""

                                ui.separator()

                                # Rhythm, Pomodoro Estimate vs Actuals & Commit Links
                                t_pref = state.workspace.preferences(tid)
                                t_act = state.workspace.actual_pomodoros(tid)
                                rep_opts = ["", "daily", "weekly"]
                                rep_idx = rep_opts.index(t_pref["repeat"]) if t_pref["repeat"] in rep_opts else 0
                                with ui.row(width=ui.FILL, gap=12, align=ui.Align.END):
                                    with ui.column(gap=6, width=ui.GROW()):
                                        ui.muted("Repeat Rhythm")
                                        new_rep_idx = ui.segmented("insp_repeat_seg", ["Never", "Daily", "Weekly"], rep_idx)
                                    with ui.column(gap=6, width=130):
                                        ui.muted(f"Pomodoros ({t_act} done)")
                                        new_est = ui.number("insp_pomo_est", float(t_pref["estimate"]), 0.0, 20.0, step=1.0, width=ui.FILL)
                                    if rep_opts[new_rep_idx] != t_pref["repeat"] or int(new_est) != t_pref["estimate"]:
                                        state.workspace.configure_task(tid, int(new_est), rep_opts[new_rep_idx])

                                with ui.row(width=ui.FILL, gap=8, align=ui.Align.CENTER, wrap=True):
                                    ui.code(f"[task:{tid}]")
                                    ui.copy_button("insp_copy_task_ref", f"[task:{tid}]")
                                    linked_cms = state.workspace.linked_commits(tid, state.git_stats.recent_commits)
                                    if linked_cms:
                                        ui.badge(f"{len(linked_cms)} commit(s)", tone=ui.Tone.INFO)
                                    ui.spacer()
                                    if ui.button("To Note", icon=ui.Icon.FILE_TEXT, variant=ui.ButtonVariant.GHOST):
                                        nid = state.workspace.task_to_note(tid)
                                        state.selected_note_id = nid
                                        state.current_view = "notes"
                                for lc in linked_cms[:3]:
                                    ui.muted(f"⎇ {lc.sha} · {lc.subject[:56]}")

                                ui.separator()

                                # Task Markdown & Interactive Checklist (Spacious Open Gap — No ui.split Divider!)
                                with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8):
                                    ui.icon(ui.Icon.FILE_TEXT, size=16, color=ui.Color.ACCENT)
                                    ui.heading("Task Notes & Checklist", level=4)
                                    ui.spacer()
                                    _insp_md_mode = ui.segmented(
                                        "insp_md_mode_seg",
                                        ["Preview", "Edit", "Split"],
                                        _insp_md_mode,
                                    )

                                with ui.row(width=ui.FILL, gap=8, align=ui.Align.CENTER):
                                    _insp_step_input = rtl_input(
                                        "insp_step_in",
                                        _insp_step_input,
                                        placeholder="Add checklist step (- [ ] ...)...",
                                        clearable=True,
                                        width=ui.GROW(),
                                    )
                                    if ui.button("Add Step", icon=ui.Icon.PLUS, variant=ui.ButtonVariant.SECONDARY):
                                        step_txt = _insp_step_input.strip()
                                        if step_txt:
                                            prefix_nl = "\n" if _insp_md and not _insp_md.endswith("\n") else ""
                                            _insp_md = f"{_insp_md}{prefix_nl}- [ ] {step_txt}\n"
                                            state.db.update_task(tid, description=_insp_md)
                                            _insp_step_input = ""

                                def _handle_task_md_link(lnk: str, is_wl: bool) -> None:
                                    if lnk.startswith("task:"):
                                        target_tid = lnk[5:].strip()
                                        target_t = state.db.get_task(target_tid) if target_tid else None
                                        if target_t:
                                            _load_inspector(target_t)
                                    elif is_wl or lnk.startswith("wikilink:"):
                                        matched, _ = resolve_wikilink_note(lnk, state.db.list_notes(pid))
                                        if matched is not None:
                                            state.selected_note_id = matched["id"]
                                            state.current_view = "notes"
                                    else:
                                        ui.open_url(lnk)

                                if _insp_md_mode == 0:
                                    with ui.card(width=ui.FILL, pad=16, muted=True):
                                        if not _insp_md.strip():
                                            ui.muted("No Markdown notes or checklist steps yet. Add a step above or switch to Markdown.")
                                        else:
                                            md_res = render_markdown("task_md_prev", _insp_md, width=ui.FILL, direction=state.direction)
                                            if md_res.task_toggled:
                                                _insp_md = markdown_apply_task(_insp_md, md_res)
                                                state.db.update_task(tid, description=_insp_md)
                                            if md_res.link:
                                                _handle_task_md_link(md_res.link, md_res.is_wikilink)
                                elif _insp_md_mode == 1:
                                    new_md = rtl_textarea(
                                        "task_md_edit",
                                        _insp_md,
                                        placeholder="Write Markdown notes and `- [ ]` checklist subtasks...",
                                        width=ui.FILL,
                                        height=210.0,
                                    )
                                    if new_md != _insp_md:
                                        _insp_md = new_md
                                        state.db.update_task(tid, description=_insp_md)
                                else:
                                    with ui.row(width=ui.FILL, gap=16, align=ui.Align.STRETCH):
                                        new_md = rtl_textarea(
                                            "task_md_split_ed",
                                            _insp_md,
                                            placeholder="- [ ] First milestone step\n- [ ] Second step",
                                            width=ui.GROW(),
                                            height=210.0,
                                        )
                                        if new_md != _insp_md:
                                            _insp_md = new_md
                                            state.db.update_task(tid, description=_insp_md)

                                        with ui.card(width=ui.GROW(), height=210.0, pad=14, muted=True):
                                            with ui.scroll("task_md_split_sc", width=ui.FILL, height=ui.FILL):
                                                if _insp_md.strip():
                                                    md_res = render_markdown(
                                                        "task_md_split_pr",
                                                        _insp_md,
                                                        width=ui.FILL,
                                                        compact=True,
                                                        direction=state.direction,
                                                    )
                                                    if md_res.task_toggled:
                                                        _insp_md = markdown_apply_task(_insp_md, md_res)
                                                        state.db.update_task(tid, description=_insp_md)
                                                    if md_res.link:
                                                        _handle_task_md_link(md_res.link, md_res.is_wikilink)
                                                else:
                                                    ui.muted("Live interactive checklist preview")


def _draw_kanban_tab(state: HibiState, tasks: list[dict], all_tags: list[str]) -> None:
    global _search_q, _filter_tag_selected, _kb_milestones_only, _kb_kind_idx
    global _kb_quick_col, _kb_quick_title, _new_prio_idx, _new_cat

    proj = state.active_project
    if not proj:
        return
    pid = proj["id"]

    if _kb_milestones_only and _kb_kind_idx != 2:
        _kb_kind_idx = 2

    with ui.row(width=ui.FILL, gap=12, align=ui.Align.CENTER, wrap=True):
        _search_q = rtl_search(
            "kb_search",
            _search_q,
            placeholder="Search board cards, categories, or tags...",
            width=260,
        )
        kb_ms_lbl = tr(state, "milestones_only") if state.is_rtl else f"⚑ {tr(state, 'milestones_only')}"
        _kb_kind_idx = ui.segmented(
            "kb_kind_filter_seg",
            [tr(state, "all"), tr(state, "todos_only"), kb_ms_lbl],
            _kb_kind_idx if 0 <= _kb_kind_idx <= 2 else 0,
        )
        _kb_milestones_only = _kb_kind_idx == 2

        _filter_tag_selected = ui.multi_select(
            "kb_filter_tags_ms",
            all_tags,
            _filter_tag_selected,
            placeholder="Filter by tags...",
            max_chips=2,
            width=240,
        )
        ui.spacer()
        ui.muted("Drag cards across columns · Click + on any column header to add")

    active_tag_filter = {tg for tg, flg in zip(all_tags, _filter_tag_selected) if flg}
    q = _search_q.strip().lower()

    board_tasks: list[dict] = []
    for t in tasks:
        if _kb_kind_idx == 1 and t["is_milestone"]:
            continue
        if _kb_kind_idx == 2 and not t["is_milestone"]:
            continue
        if active_tag_filter and not active_tag_filter.issubset(set(t["tags_list"])):
            continue
        if q:
            hay = f"{t['title']} {t['category']} {t.get('milestone_label', '')} {' '.join(t['tags_list'])}".lower()
            if q not in hay:
                continue
        board_tasks.append(t)

    used_card_ids: set[int] = set()
    int_to_task: dict[int, dict] = {}
    deferred_action: tuple[str, str, str] | None = None

    with (
        ui.scroll("tasks_kanban_scroll", width=ui.FILL, horizontal=True),
        ui.kanban("hibi_kanban_board") as kb,
    ):
        for col_idx, (col_key, col_en) in enumerate(KANBAN_COLS):
            col_label = _kanban_col_label(state, col_key, col_en)
            col_tasks = [t for t in board_tasks if t["col"] == col_key]
            dot_hex = KANBAN_COL_DOTS.get(col_key, "#3b82f6")

            # While a Pomodoro session is live the whole app goes Pomodorus
            # monochrome, so the column dots collapse to grey too.
            dot_col = ui.Color(163, 163, 163, 255) if state.pomodoro.is_active else hex_to_color(dot_hex)
            with kb.column(col_label, len(col_tasks), dot=dot_col, width=278.0) as col_scope:
                if col_scope.add_clicked:
                    _kb_quick_col = "" if _kb_quick_col == col_key else col_key
                    _kb_quick_title = ""

                if _kb_quick_col == col_key:
                    with ui.card(width=ui.FILL, pad=12, gap=8):
                        _kb_quick_title = rtl_input(
                            f"kb_q_in_{col_key}",
                            _kb_quick_title,
                            placeholder=f"New card in {col_label}...",
                            width=ui.FILL,
                        )
                        with ui.row(width=ui.FILL, gap=8, align=ui.Align.CENTER):
                            with ui.id_scope(f"kb_q_btns_{col_key}"):
                                if ui.button("Add", icon=ui.Icon.PLUS, size=ui.ControlSize.SM, variant=ui.ButtonVariant.PRIMARY):
                                    if _kb_quick_title.strip():
                                        try:
                                            overrides = {"category": _new_cat, "col": col_key}
                                            if not has_explicit_priority(_kb_quick_title):
                                                overrides["priority"] = PRIORITIES[_new_prio_idx]
                                            tid = state.workspace.quick_add(pid, _kb_quick_title.strip(), **overrides)
                                        except ValueError as exc:
                                            state.notify(str(exc), ui.Tone.WARNING)
                                        else:
                                            created = state.db.get_task(tid)
                                            if created:
                                                _load_inspector(created)
                                            _kb_quick_title = ""
                                            _kb_quick_col = ""
                                            state.notify(f"Added to {col_label}", ui.Tone.SUCCESS)
                                if ui.button("Cancel", size=ui.ControlSize.SM, variant=ui.ButtonVariant.GHOST):
                                    _kb_quick_col = ""
                                    _kb_quick_title = ""

                for t in col_tasks:
                    cid = _task_card_int_id(t["id"], used_card_ids)
                    int_to_task[cid] = t
                    is_working = state.timer.task_id == t["id"] and (
                        state.timer.running or state.timer.accumulated > 0
                    )
                    chk = t.get("checklist")

                    with kb.card(cid) as card_scope:
                        with ui.row(width=ui.FILL, gap=6, align=ui.Align.CENTER, wrap=True):
                            if t["is_milestone"]:
                                ui.badge(
                                    f"⚑ {t['milestone_label'] or tr(state, 'milestone')}",
                                    tone=ui.Tone.WARNING,
                                )
                            ui.badge(
                                t["priority"].upper(),
                                tone=PRIORITY_TONES.get(t["priority"], ui.Tone.NEUTRAL),
                            )
                            ui.spacer()
                            if chk is not None:
                                ui.muted(f"{chk[0]}/{chk[1]}")
                            else:
                                ui.muted(f"{t['progress']}%")

                        ui.label(t["title"])

                        meta_bits: list[str] = []
                        if t.get("category"):
                            meta_bits.append(str(t["category"]))
                        if t.get("due_date"):
                            meta_bits.append(str(t["due_date"]))
                        if int(t.get("work_seconds", 0)) > 0:
                            meta_bits.append(format_duration(int(t["work_seconds"])))
                        if meta_bits:
                            ui.muted(" · ".join(meta_bits))

                        if t["tags_list"]:
                            with ui.row(width=ui.FILL, gap=4, wrap=True):
                                for tg in t["tags_list"][:3]:
                                    ui.badge(f"#{tg}", tone=ui.Tone.ACCENT)

                        ui.progress(
                            t["progress"] / 100.0,
                            width=ui.FILL,
                            tone=ui.Tone.SUCCESS
                            if t["completed"]
                            else (ui.Tone.WARNING if t["is_milestone"] else ui.Tone.ACCENT),
                        )

                        action_triggered = False
                        with ui.row(width=ui.FILL, gap=4, align=ui.Align.CENTER):
                            with ui.id_scope(f"kbc_act_{t['id']}"):
                                if ui.icon_button(
                                    ui.Icon.CHEVRON_LEFT,
                                    size=ui.ControlSize.SM,
                                    disabled=(col_idx == 0),
                                    tooltip="Move to previous column",
                                ):
                                    deferred_action = ("move", t["id"], KANBAN_COLS[col_idx - 1][0])
                                    action_triggered = True
                                if ui.icon_button(
                                    ui.Icon.CHEVRON_RIGHT,
                                    size=ui.ControlSize.SM,
                                    disabled=(col_idx == len(KANBAN_COLS) - 1),
                                    tooltip="Move to next column",
                                ):
                                    deferred_action = ("move", t["id"], KANBAN_COLS[col_idx + 1][0])
                                    action_triggered = True

                                if is_working:
                                    if ui.icon_button(
                                        ui.Icon.SQUARE,
                                        size=ui.ControlSize.SM,
                                        variant=ui.ButtonVariant.PRIMARY,
                                        tooltip="Stop & log Work Time",
                                    ):
                                        deferred_action = ("stop_work", t["id"], "")
                                        action_triggered = True
                                else:
                                    if ui.icon_button(
                                        ui.Icon.PLAY,
                                        size=ui.ControlSize.SM,
                                        tooltip="Start Work Time on card",
                                    ):
                                        deferred_action = ("start_work", t["id"], t["title"])
                                        action_triggered = True

                                ui.spacer()
                                if ui.icon_button(
                                    ui.Icon.SLIDERS_HORIZONTAL,
                                    size=ui.ControlSize.SM,
                                    tooltip="Inspect task & Markdown checklist",
                                ):
                                    deferred_action = ("inspect", t["id"], "")
                                    action_triggered = True

                    if card_scope.clicked and not action_triggered:
                        _load_inspector(t)

    if kb.move is not None:
        mv = kb.move
        moved_task = int_to_task.get(mv.card)
        if moved_task is not None and 0 <= mv.to_column < len(KANBAN_COLS):
            target_col_key, target_col_en = KANBAN_COLS[mv.to_column]
            state.db.reorder_kanban_card(pid, moved_task["id"], target_col_key, mv.to_index)
            if mv.from_column != mv.to_column:
                target_lbl = _kanban_col_label(state, target_col_key, target_col_en)
                state.notify(f"Moved to {target_lbl}", ui.Tone.INFO)
    elif deferred_action is not None:
        kind, act_tid, extra = deferred_action
        if kind == "move":
            state.db.move_task_column(act_tid, extra)
        elif kind == "stop_work":
            state.stop_and_log_work()
        elif kind == "start_work":
            state.start_work(act_tid, extra)
        elif kind == "inspect":
            matched = next((x for x in tasks if x["id"] == act_tid), None)
            if matched:
                _load_inspector(matched)
                state.tasks_tab = 0


def _draw_gantt_tab(state: HibiState, tasks: list[dict]) -> None:
    if not tasks:
        ui.empty_state(
            "No tasks scheduled yet",
            description="Create tasks or milestones above to visualize and drag their timeline bars.",
            icon=ui.Icon.CALENDAR,
        )
        return

    today = date.today()
    milestone_only = state.db.get_setting("timeline_milestones", "0") == "1"
    only = ui.checkbox("Milestones only", milestone_only)
    if only != milestone_only:
        state.db.set_setting("timeline_milestones", "1" if only else "0")
    if only:
        tasks = [t for t in tasks if t["is_milestone"]]
    origin_py = today - timedelta(days=3)
    origin_ui = ui.Date(origin_py.year, origin_py.month, origin_py.day)

    gantt_items: list[ui.GanttTask] = []
    for t in tasks:
        # Stored offsets become stale after midnight; actual dates are canonical.
        start_idx = (parse_iso_date(t.get("start_date", ""), today) - origin_py).days
        dur = max(1, int(t["duration_days"]))
        end_idx = start_idx + dur
        prog = float(t["progress"]) / 100.0
        tone = (
            ui.Tone.SUCCESS
            if t["completed"]
            else (ui.Tone.WARNING if t["is_milestone"] else PRIORITY_TONES.get(t["priority"], ui.Tone.ACCENT))
        )
        gantt_items.append(
            ui.GanttTask(
                name=f"{'⚑ ' if t['is_milestone'] else ''}{t['title']}",
                start=start_idx,
                end=end_idx,
                owner=t["category"] or "General",
                progress=prog,
                tone=tone,
                milestone=bool(t["is_milestone"]) and dur <= 1,
            )
        )

    vh = float(get_current_ui().viewport_size.y)
    gantt_h = max(420.0, float(len(gantt_items)) * 40.0 + 88.0, vh - 285.0)
    updated_tasks, clicked_idx = ui.gantt(
        "hibi_gantt",
        gantt_items,
        origin_ui,
        35,
        day_width=30.0,
        height=gantt_h,
        today=3,
    )
    for orig_t, upd in zip(tasks, updated_tasks):
        new_offset = int(upd.start) - 3
        new_dur = max(1, int(upd.end) - int(upd.start))
        old_offset = (parse_iso_date(orig_t.get("start_date", ""), today) - today).days
        if new_offset != old_offset or new_dur != int(orig_t["duration_days"]):
            new_start_iso = (today + timedelta(days=new_offset)).isoformat()
            new_due_iso = (today + timedelta(days=new_offset + new_dur - 1)).isoformat()
            state.db.update_task(
                orig_t["id"],
                start_offset_days=new_offset,
                duration_days=new_dur,
                start_date=new_start_iso,
                due_date=new_due_iso,
            )
    if 0 <= clicked_idx < len(tasks):
        _load_inspector(tasks[clicked_idx])
        state.tasks_tab = 0


def _draw_task_calendar_tab(state: HibiState, tasks: list[dict]) -> None:
    global _task_cal_month_date

    events: list[ui.MonthEvent] = []
    event_task_ids: list[str] = []
    for t in tasks:
        target_iso = t.get("due_date") or t.get("start_date")
        if not target_iso:
            continue
        try:
            dp = date.fromisoformat(target_iso[:10])
        except ValueError:
            continue
        tone = (
            ui.Tone.SUCCESS
            if t["completed"]
            else (ui.Tone.WARNING if t["is_milestone"] else PRIORITY_TONES.get(t["priority"], ui.Tone.ACCENT))
        )
        events.append(
            ui.MonthEvent(
                f"{'⚑ ' if t['is_milestone'] else ''}{t['title']} ({t['progress']}%)",
                ui.Date(dp.year, dp.month, dp.day),
                tone=tone,
            )
        )
        event_task_ids.append(t["id"])

    res = ui.month_calendar(
        "tasks_month_cal",
        _task_cal_month_date,
        events,
        cell_height=92.0,
    )
    if res.month is not None:
        _task_cal_month_date = res.month
    if 0 <= res.event < len(event_task_ids):
        matched = state.db.get_task(event_task_ids[res.event])
        if matched:
            _load_inspector(matched)
            state.tasks_tab = 0
