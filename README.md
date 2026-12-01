# Hibi — 日々

**Personal Productivity Dashboard**

*A personal space to organize your days, manage your work, and track your progress.*

---

## 1. Overview

Hibi is a modular personal productivity application that brings everyday utilities into one unified workspace.

It combines task management, knowledge organization, time tracking, and goal setting in a clean, minimal interface.

Rather than relying on multiple applications for everyday productivity, Hibi provides a centralized environment where users can organize their work, document their thoughts, manage their time, and monitor their progress.

### Product Identity

| Attribute | Description |
|---|---|
| Name | Hibi |
| Japanese | 日々 |
| Category | Personal Productivity |
| Product Type | Desktop Productivity Application |
| Philosophy | Every day, organized. |
| Primary Focus | Simplicity, functionality, and productivity |

---

## 2. Core Features

### 2.1 Todo List

A straightforward task management utility for organizing everyday responsibilities.

**Features:**
- Create, edit, and delete tasks.
- Mark tasks as completed.
- Task priorities.
- Due dates and deadlines.
- Categories and tags.
- Task descriptions.
- Search and filtering.
- Completed task history.

### 2.2 Kanban Board

A visual task management system for organizing projects and workflows.

**Features:**
- Create multiple boards.
- Customizable columns.
- Create, edit, and delete cards.
- Drag-and-drop task management.
- Task descriptions and metadata.
- Priority indicators.
- Due dates.
- Categories and labels.
- Move tasks between columns.

**Default columns:**
- Backlog
- Todo
- In Progress
- Review
- Done

### 2.3 Markdown Editor & Reader

A dedicated environment for writing, reading, and organizing Markdown documents.

**Features:**
- Markdown editor.
- Live preview.
- Split-view editing.
- Syntax highlighting.
- Markdown formatting support.
- Headings, lists, tables, links, and code blocks.
- Document management.
- Folder organization.
- Document search.
- Distraction-free reading mode.

**Supported document format:** `.md`

### 2.4 Pomodoro Timer

A focus timer designed to encourage consistent work sessions and structured breaks.

**Features:**
- Configurable focus duration.
- Configurable short breaks.
- Configurable long breaks.
- Start, pause, and reset controls.
- Automatic session transitions.
- Completed session tracking.
- Daily focus statistics.
- Session history.
- Productivity heatmap.

**Default configuration:**

| Session | Duration |
|---|---:|
| Focus | 25 minutes |
| Short Break | 5 minutes |
| Long Break | 15 minutes |
| Long Break Interval | Every 4 sessions |

All durations should be configurable.

### 2.5 Productivity Heatmap

A visual representation of historical productivity and focus activity.

**Features:**
- Daily focus activity.
- Completed Pomodoro sessions.
- Weekly and monthly statistics.
- Yearly activity overview.
- Intensity-based visualization.
- Historical session data.

The heatmap should provide a quick overview of consistency over time.

### 2.6 Goal Management

A dedicated utility for defining personal objectives and tracking progress.

**Features:**
- Create, edit, and delete goals.
- Goal descriptions.
- Goal categories.
- Target dates.
- Progress tracking.
- Milestones.
- Completion status.
- Goal history.

Goals should support both short-term and long-term objectives.

---

## 3. Dashboard

The dashboard is the central entry point of Hibi.

It should provide an overview of the user's productivity without requiring navigation between individual utilities.

### Dashboard Components

- Daily overview.
- Task completion statistics.
- Pending tasks.
- Upcoming deadlines.
- Active goals.
- Goal progress.
- Pomodoro timer.
- Daily focus duration.
- Recent documents.
- Productivity heatmap.

### Dashboard Principles

- Widgets should be modular.
- Important information should be immediately accessible.
- Avoid unnecessary information density.
- Keep interactions consistent.
- Prioritize frequently used utilities.

---

## 4. Application Navigation

Suggested primary navigation:

```text
Hibi
│
├── Dashboard
│
├── Tasks
│   ├── Todo List
│   └── Kanban Board
│
├── Notes
│   ├── Documents
│   ├── Editor
│   └── Reader
│
├── Focus
│   ├── Pomodoro Timer
│   ├── Session History
│   └── Productivity Heatmap
│
├── Goals
│   ├── All Goals
│   └── Completed Goals
│
└── Settings
    ├── General
    ├── Appearance
    ├── Notifications
    └── Data Management
```

---

## 5. Design Philosophy

Hibi should have a minimal, refined, and functional interface.

### Visual Direction

- Minimalist interface.
- Clean typography.
- Consistent spacing.
- Subtle borders and separators.
- Restrained use of colors.
- Clear visual hierarchy.
- Smooth but subtle animations.
- Functional interactions without unnecessary decoration.

### UX Principles

1. **Simplicity:** Every feature should be understandable without documentation.
2. **Consistency:** Components should behave consistently throughout the application.
3. **Accessibility:** Keyboard navigation and accessible contrast should be supported.
4. **Efficiency:** Common actions should require minimal interaction.
5. **Customization:** Users should be able to configure their workspace.
6. **Focus:** The interface should avoid unnecessary distractions.

---

## 6. Technical and Architectural Principles

The implementation technology is intentionally left open.

The architecture should follow these principles regardless of the selected stack.

### Modularity

Each utility should be independently maintainable.

The Todo List, Kanban Board, Markdown Editor, Pomodoro Timer, and Goal Manager should not be tightly coupled.

### Shared Data Layer

Utilities should share relevant information where appropriate.

Examples:

- Tasks can be associated with goals.
- Kanban cards can share task information.
- Pomodoro sessions can contribute to productivity statistics.
- Markdown documents can be associated with projects or goals.
- Dashboard widgets should consume data from their respective utilities.

### Data Persistence

- Persist user data locally.
- Avoid unnecessary network dependencies.
- Protect against accidental data loss.
- Support data export and backup.
- Keep the data model extensible.

### Performance

- Fast application startup.
- Low memory consumption.
- Responsive interactions.
- Efficient data loading.
- Avoid unnecessary background processes.

---

## 7. Development Roadmap

Development should proceed incrementally, prioritizing functional completeness over feature quantity.

### Phase 1 — Foundation

- [ ] Application structure.
- [ ] Main navigation.
- [ ] Dashboard layout.
- [ ] Settings.
- [ ] Shared UI components.
- [ ] Local data persistence.

### Phase 2 — Task Management

- [ ] Todo List.
- [ ] Task priorities.
- [ ] Due dates.
- [ ] Categories and tags.
- [ ] Kanban Board.
- [ ] Drag-and-drop functionality.

### Phase 3 — Knowledge Management

- [ ] Markdown Editor.
- [ ] Live Preview.
- [ ] Split View.
- [ ] Markdown Reader.
- [ ] Document management.
- [ ] Folder organization.
- [ ] Search.

### Phase 4 — Time Management

- [ ] Pomodoro Timer.
- [ ] Configurable intervals.
- [ ] Session tracking.
- [ ] Session history.
- [ ] Productivity Heatmap.
- [ ] Focus statistics.

### Phase 5 — Goal Management

- [ ] Goal List.
- [ ] Goal categories.
- [ ] Progress tracking.
- [ ] Milestones.
- [ ] Goal completion history.
- [ ] Task and goal relationships.

### Phase 6 — Refinement

- [ ] Dashboard customization.
- [ ] Keyboard shortcuts.
- [ ] Notifications.
- [ ] Data export.
- [ ] Backup and restore.
- [ ] Performance optimization.
- [ ] Accessibility improvements.

---

## 8. Future Possibilities

These features are outside the initial development scope but may be considered later.

- [ ] Calendar integration.
- [ ] Habit tracker.
- [ ] Daily journal.
- [ ] Weekly and monthly reviews.
- [ ] Statistics and productivity reports.
- [ ] Global search.
- [ ] Quick capture utility.
- [ ] Recurring tasks.
- [ ] Cross-device synchronization.
- [ ] Custom dashboard widgets.
- [ ] Time tracking beyond Pomodoro.
- [ ] Personal knowledge graph.

---

## 9. Non-Goals

Hibi is not intended to become:

- An enterprise project management platform.
- A collaborative workspace.
- A social productivity network.
- A complex business management application.
- An AI-dependent productivity tool.

The initial focus is a reliable, personal, single-user productivity environment.

---

## 10. Product Philosophy

Hibi is built around a simple idea:

**Your everyday life deserves an organized space.**

It should provide the tools necessary to manage responsibilities, organize knowledge, dedicate time to meaningful work, and track personal progress.

The objective is not to maximize the number of features.

The objective is to make everyday productivity simpler, more consistent, and more intentional.

---

**Hibi — 日々**

*Every day, organized.*
