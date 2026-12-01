from __future__ import annotations

from dataclasses import dataclass, field, asdict
from datetime import datetime, date, timedelta
from typing import Any
import uuid


def new_id() -> str:
    return uuid.uuid4().hex[:8]


def today_iso() -> str:
    return date.today().isoformat()


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


KANBAN_COLUMNS: list[tuple[str, str]] = [
    ("backlog", "Backlog"),
    ("todo", "Todo"),
    ("in_progress", "In Progress"),
    ("review", "Review"),
    ("done", "Done"),
]

PRIORITIES: list[str] = ["low", "medium", "high"]


@dataclass
class Task:
    id: str = field(default_factory=new_id)
    title: str = ""
    description: str = ""
    completed: bool = False
    priority: str = "medium"
    due_date: str = ""
    category: str = "General"
    tags: list[str] = field(default_factory=list)
    column: str = "todo"
    goal_id: str = ""
    created_at: str = field(default_factory=now_iso)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Task:
        return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})


@dataclass
class Note:
    id: str = field(default_factory=new_id)
    title: str = "Untitled"
    folder: str = "General"
    content: str = ""
    updated_at: str = field(default_factory=now_iso)
    goal_id: str = ""

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Note:
        return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})


@dataclass
class FocusSession:
    id: str = field(default_factory=new_id)
    kind: str = "focus"  # focus | short_break | long_break
    duration_minutes: int = 25
    completed_at: str = field(default_factory=now_iso)
    date: str = field(default_factory=today_iso)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> FocusSession:
        return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})


@dataclass
class Milestone:
    id: str = field(default_factory=new_id)
    title: str = ""
    completed: bool = False

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Milestone:
        return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})


@dataclass
class Goal:
    id: str = field(default_factory=new_id)
    title: str = ""
    description: str = ""
    category: str = "Personal"
    target_date: str = ""
    progress: int = 0
    completed: bool = False
    milestones: list[Milestone] = field(default_factory=list)
    created_at: str = field(default_factory=now_iso)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Goal:
        raw_ms = data.get("milestones", [])
        milestones = [Milestone.from_dict(m) for m in raw_ms]
        filtered = {k: v for k, v in data.items() if k in cls.__dataclass_fields__ and k != "milestones"}
        return cls(**filtered, milestones=milestones)


@dataclass
class Settings:
    theme: str = "dark"
    accent: str = "blue"
    focus_minutes: int = 25
    short_break_minutes: int = 5
    long_break_minutes: int = 15
    long_break_interval: int = 4
    notifications_enabled: bool = True

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Settings:
        return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})


@dataclass
class HibiData:
    tasks: list[Task] = field(default_factory=list)
    notes: list[Note] = field(default_factory=list)
    sessions: list[FocusSession] = field(default_factory=list)
    goals: list[Goal] = field(default_factory=list)
    settings: Settings = field(default_factory=Settings)

    def to_dict(self) -> dict[str, Any]:
        return {
            "tasks": [asdict(t) for t in self.tasks],
            "notes": [asdict(n) for n in self.notes],
            "sessions": [asdict(s) for s in self.sessions],
            "goals": [asdict(g) for g in self.goals],
            "settings": asdict(self.settings),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> HibiData:
        return cls(
            tasks=[Task.from_dict(t) for t in data.get("tasks", [])],
            notes=[Note.from_dict(n) for n in data.get("notes", [])],
            sessions=[FocusSession.from_dict(s) for s in data.get("sessions", [])],
            goals=[Goal.from_dict(g) for g in data.get("goals", [])],
            settings=Settings.from_dict(data.get("settings", {})),
        )


def create_default_data() -> HibiData:
    today = date.today()
    tomorrow = (today + timedelta(days=1)).isoformat()
    next_week = (today + timedelta(days=7)).isoformat()

    goal1 = Goal(
        id="g1",
        title="Launch Hibi v1.0",
        description="Complete core productivity modules and polish daily workflows.",
        category="Work",
        target_date=next_week,
        progress=60,
        milestones=[
            Milestone(id="m1", title="Foundation & Navigation", completed=True),
            Milestone(id="m2", title="Tasks & Kanban", completed=True),
            Milestone(id="m3", title="Notes, Focus & Goals", completed=False),
        ],
    )
    goal2 = Goal(
        id="g2",
        title="Read 12 Books This Year",
        description="Dedicate 30 minutes every evening to reading.",
        category="Learning",
        target_date=(today + timedelta(days=30)).isoformat(),
        progress=33,
        milestones=[
            Milestone(id="m4", title="Finish 4 books in Q1", completed=True),
            Milestone(id="m5", title="Finish 4 books in Q2", completed=False),
        ],
    )

    tasks = [
        Task(
            id="t1",
            title="Review daily priorities",
            description="Check upcoming deadlines and plan focus blocks.",
            completed=True,
            priority="high",
            due_date=today.isoformat(),
            category="Planning",
            tags=["daily"],
            column="done",
            goal_id="g1",
        ),
        Task(
            id="t2",
            title="Write weekly reflection note",
            description="Summarize key wins and lessons learned.",
            completed=False,
            priority="medium",
            due_date=tomorrow,
            category="Journal",
            tags=["writing"],
            column="todo",
            goal_id="g1",
        ),
        Task(
            id="t3",
            title="Deep work: Architecture & UI polish",
            description="Refine spacing, keyboard shortcuts, and empty states.",
            completed=False,
            priority="high",
            due_date=today.isoformat(),
            category="Work",
            tags=["focus", "design"],
            column="in_progress",
            goal_id="g1",
        ),
        Task(
            id="t4",
            title="Read 25 pages of current book",
            description="Evening reading session before bed.",
            completed=False,
            priority="low",
            due_date=tomorrow,
            category="Personal",
            tags=["reading"],
            column="backlog",
            goal_id="g2",
        ),
    ]

    notes = [
        Note(
            id="n1",
            title="Welcome to Hibi — 日々",
            folder="Getting Started",
            content=(
                "# Welcome to Hibi — 日々\n\n"
                "**Every day, organized.**\n\n"
                "Hibi brings your daily essentials into one calm, focused workspace:\n\n"
                "- **Tasks**: Manage your Todo List and Kanban Board.\n"
                "- **Notes**: Write and organize Markdown documents.\n"
                "- **Focus**: Run Pomodoro sessions and track your heatmap.\n"
                "- **Goals**: Track milestones and long-term progress.\n"
            ),
            goal_id="g1",
        ),
        Note(
            id="n2",
            title="Weekly Focus Template",
            folder="Templates",
            content=(
                "# Weekly Focus\n\n"
                "## Top 3 Priorities\n"
                "1. Ship core milestone\n"
                "2. Maintain daily focus streak\n"
                "3. Keep inbox zero\n\n"
                "## Notes\n"
                "Stay consistent and keep sessions distraction-free.\n"
            ),
        ),
    ]

    sessions = [
        FocusSession(
            id=f"s{i}",
            kind="focus",
            duration_minutes=25,
            date=(today - timedelta(days=d)).isoformat(),
            completed_at=f"{(today - timedelta(days=d)).isoformat()}T10:00:00",
        )
        for i, d in enumerate([0, 0, 1, 2, 2, 2, 4, 5, 6, 8, 10, 12])
    ]

    return HibiData(
        tasks=tasks,
        notes=notes,
        sessions=sessions,
        goals=[goal1, goal2],
        settings=Settings(),
    )
