from __future__ import annotations

from datetime import date
import nexa as ui

from hibi.state import HibiState, format_duration

KANBAN_COLUMNS: list[tuple[str, str]] = [
    ("backlog", "Backlog"),
    ("todo", "Todo"),
    ("in_progress", "In Progress"),
    ("review", "Review"),
    ("done", "Done"),
]
PRIORITIES = ["low", "medium", "high"]


class TasksViewState:
    def __init__(self) -> None:
        self.tab: int = 0  # 0 = Todo, 1 = Kanban, 2 = Gantt
        self.search: str = ""
        self.filter_status: int = 0
        self.new_title: str = ""
        self.new_priority: int = 1
        self.new_due: str = ""
        self.new_category: str = "General"


_tv = TasksViewState()


def draw_tasks(state: HibiState) -> None:
    pid = state.active_project_id
    if not pid:
        state.route = "startup"
        return

    with ui.column(gap=14, pad=20, width=ui.GROW()):
        with ui.row(justify=ui.Justify.BETWEEN, align=ui.Align.CENTER, width=ui.GROW()):
            with ui.column(gap=2):
                ui.text("Project Work", size=22)
                ui.text("Todo list, Kanban board, Gantt timeline, and working time tracker.")
            _tv.tab = ui.tabs("tasks_mode_tabs", ["Todo List", "Kanban Board", "Gantt Chart"], _tv.tab)

        with ui.card(pad=12, width=ui.GROW()):
            with ui.row(gap=8, align=ui.Align.CENTER, width=ui.GROW()):
                _tv.new_title = ui.input("new_task_title", _tv.new_title, placeholder="Add a new task...", width=ui.GROW())
                submitted = ui.submitted()
                _tv.new_priority = ui.select("new_task_prio", ["Low", "Medium", "High"], _tv.new_priority, width=110)
                _tv.new_category = ui.input("new_task_cat", _tv.new_category, placeholder="Category", width=120)
                _tv.new_due = ui.input("new_task_due", _tv.new_due, placeholder="YYYY-MM-DD", width=120)
                if (ui.button("Add Task", icon=ui.Icon.PLUS, variant=ui.ButtonVariant.PRIMARY) or submitted) and _tv.new_title.strip():
                    state.db.add_task(
                        pid,
                        title=_tv.new_title,
                        priority=PRIORITIES[_tv.new_priority],
                        category=_tv.new_category,
                        due_date=_tv.new_due,
                    )
                    _tv.new_title = ""
                    _tv.new_due = ""

        tasks = state.db.list_tasks(pid)
        if _tv.tab == 0:
            _draw_todo_list(state, tasks)
        elif _tv.tab == 1:
            _draw_kanban(state, tasks)
        else:
            _draw_gantt(tasks)


def _draw_todo_list(state: HibiState, all_tasks: list[dict]) -> None:
    with ui.row(gap=10, align=ui.Align.CENTER, width=ui.GROW()):
        _tv.search = ui.input("todo_search", _tv.search, placeholder="Search tasks...", width=ui.GROW())
        _tv.filter_status = ui.select("todo_filter", ["All", "Pending", "Completed"], _tv.filter_status, width=140)

    q = _tv.search.strip().lower()
    tasks = []
    for t in all_tasks:
        if _tv.filter_status == 1 and t["completed"]:
            continue
        if _tv.filter_status == 2 and not t["completed"]:
            continue
        if q and q not in t["title"].lower() and q not in t["category"].lower():
            continue
        tasks.append(t)

    if not tasks:
        ui.empty_state("No tasks", description="Add a task above to start tracking work.", icon=ui.Icon.CHECK)
        return

    with ui.column(gap=8, width=ui.GROW()):
        for t in tasks:
            with ui.id_scope(f"todo_{t['id']}"):
                with ui.card(pad=12, width=ui.GROW()):
                    with ui.row(justify=ui.Justify.BETWEEN, align=ui.Align.CENTER, gap=10, width=ui.GROW()):
                        with ui.row(gap=10, align=ui.Align.CENTER):
                            checked = ui.checkbox(t["title"], bool(t["completed"]))
                            if checked != bool(t["completed"]):
                                state.db.toggle_task(t["id"])
                            is_active = state.work_timer.running and state.work_timer.task_id == t["id"]
                            logged = t["work_seconds"] + (state.work_timer.elapsed_seconds if is_active else 0)
                            timer_label = state.work_timer.formatted() if is_active else format_duration(logged)
                            ui.badge(timer_label, tone=ui.Tone.SUCCESS if is_active else ui.Tone.NEUTRAL)
                            if t["category"]:
                                ui.badge(t["category"], tone=ui.Tone.NEUTRAL)
                            if t["due_date"]:
                                ui.text(t["due_date"], size=12)
                        with ui.row(gap=8, align=ui.Align.CENTER):
                            if is_active:
                                if ui.button("Stop", icon=ui.Icon.PAUSE, variant=ui.ButtonVariant.OUTLINE):
                                    state.work_timer.stop_and_save()
                            else:
                                if ui.button("Play", icon=ui.Icon.PLAY, variant=ui.ButtonVariant.GHOST):
                                    state.work_timer.start(t["id"], t["title"])
                            tone = (
                                ui.Tone.DANGER
                                if t["priority"] == "high"
                                else (ui.Tone.WARNING if t["priority"] == "medium" else ui.Tone.NEUTRAL)
                            )
                            ui.badge(t["priority"].upper(), tone=tone)
                            if ui.button("", icon=ui.Icon.TRASH, variant=ui.ButtonVariant.GHOST):
                                state.db.delete_task(t["id"])


def _draw_kanban(state: HibiState, tasks: list[dict]) -> None:
    col_keys = [c[0] for c in KANBAN_COLUMNS]
    id_by_num: dict[int, str] = {}

    with ui.kanban("tasks_kanban") as kb:
        for col_key, col_label in KANBAN_COLUMNS:
            col_tasks = [t for t in tasks if t["col"] == col_key]
            with kb.column(col_label, len(col_tasks)):
                for t in col_tasks:
                    num_id = abs(hash(t["id"])) % 1_000_000_000
                    id_by_num[num_id] = t["id"]
                    with kb.card(num_id):
                        with ui.column(gap=4):
                            ui.text(t["title"])
                            with ui.row(justify=ui.Justify.BETWEEN, align=ui.Align.CENTER):
                                tone = (
                                    ui.Tone.DANGER
                                    if t["priority"] == "high"
                                    else (ui.Tone.WARNING if t["priority"] == "medium" else ui.Tone.NEUTRAL)
                                )
                                ui.badge(t["priority"], tone=tone)
                                is_active = state.work_timer.running and state.work_timer.task_id == t["id"]
                                if is_active:
                                    if ui.button("Stop", icon=ui.Icon.PAUSE, variant=ui.ButtonVariant.OUTLINE):
                                        state.work_timer.stop_and_save()
                                else:
                                    if ui.button("Play", icon=ui.Icon.PLAY, variant=ui.ButtonVariant.GHOST):
                                        state.work_timer.start(t["id"], t["title"])

    if kb.move:
        task_id = id_by_num.get(kb.move.card)
        if task_id and 0 <= kb.move.to_column < len(col_keys):
            state.db.move_task_column(task_id, col_keys[kb.move.to_column])


def _draw_gantt(tasks: list[dict]) -> None:
    if not tasks:
        ui.empty_state("No tasks for Gantt", description="Add tasks to view them on the timeline.", icon=ui.Icon.CALENDAR)
        return

    today = date.today()
    origin = ui.Date(today.year, today.month, today.day)
    gantt_tasks = [
        ui.GanttTask(
            name=t["title"][:28],
            start=int(t["start_offset_days"]),
            end=int(t["start_offset_days"]) + max(1, int(t["duration_days"])),
            progress=1.0 if t["completed"] else 0.35,
        )
        for t in tasks[:20]
    ]
    ui.gantt("tasks_gantt", gantt_tasks, origin, days=21, height=420, today=0, read_only=True)
