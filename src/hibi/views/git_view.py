from __future__ import annotations

import nexa as ui

from hibi.git_info import (
    git_commit,
    git_pull,
    git_push,
    git_stage_all,
    git_stage_file,
    git_unstage_file,
    parse_commit_action,
)
from hibi.state import HibiState

COMMIT_ACTIONS = ["feat", "fix", "docs", "refactor", "chore", "test", "style", "perf"]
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


class GitViewState:
    def __init__(self) -> None:
        self.action_idx: int = 0
        self.reason: str = ""


_gv = GitViewState()


def draw_git(state: HibiState) -> None:
    proj = state.active_project()
    if not proj:
        state.route = "startup"
        return

    repo_path = proj["repo_path"]
    git = state.git_stats

    with ui.column(gap=14, pad=20, width=ui.GROW()):
        with ui.row(justify=ui.Justify.BETWEEN, align=ui.Align.CENTER, width=ui.GROW()):
            with ui.column(gap=2):
                with ui.row(gap=8, align=ui.Align.CENTER):
                    ui.text("Git Dashboard", size=22)
                    if git.is_valid and git.branch:
                        ui.badge(git.branch, tone=ui.Tone.ACCENT)
                ui.text("Stage, commit with action:reason, push/pull, and inspect the repo map.")
            with ui.row(gap=8):
                if ui.button("Pull", variant=ui.ButtonVariant.OUTLINE):
                    ok, msg = git_pull(repo_path)
                    state.refresh_git()
                    state.notify(msg or ("Pulled" if ok else "Pull failed"))
                if ui.button("Push", variant=ui.ButtonVariant.OUTLINE):
                    ok, msg = git_push(repo_path)
                    state.refresh_git()
                    state.notify(msg or ("Pushed" if ok else "Push failed"))
                if ui.button("Refresh", icon=ui.Icon.REFRESH_CW, variant=ui.ButtonVariant.GHOST):
                    state.refresh_git()

        if not git.is_valid:
            ui.empty_state("Not a Git Repository", description=git.error, icon=ui.Icon.FOLDER)
            return

        # Commit Composer (action: reason)
        with ui.card(pad=14, width=ui.GROW()):
            with ui.column(gap=10, width=ui.GROW()):
                ui.text("Commit (action: reason)", size=16)
                with ui.row(gap=8, align=ui.Align.CENTER, width=ui.GROW()):
                    _gv.action_idx = ui.select("git_action", COMMIT_ACTIONS, _gv.action_idx, width=120)
                    _gv.reason = ui.input("git_reason", _gv.reason, placeholder="describe what & why...", width=ui.GROW())
                    submitted = ui.submitted()
                    if ui.button("Stage All", variant=ui.ButtonVariant.OUTLINE):
                        git_stage_all(repo_path)
                        state.refresh_git()
                    if (ui.button("Commit", variant=ui.ButtonVariant.PRIMARY) or submitted) and _gv.reason.strip():
                        msg = f"{COMMIT_ACTIONS[_gv.action_idx]}: {_gv.reason.strip()}"
                        ok, out = git_commit(repo_path, msg)
                        if ok:
                            _gv.reason = ""
                            state.refresh_git()
                            state.notify(f"Committed: {msg}")
                        else:
                            state.notify(out or "Commit failed")

        with ui.row(gap=12, align=ui.Align.STRETCH, width=ui.GROW()):
            # Working Tree (LazyGit Files pane)
            with ui.card(pad=14, width=ui.GROW()):
                with ui.column(gap=8, width=ui.GROW()):
                    ui.text(f"Working Tree ({len(git.status_files)})", size=16)
                    if not git.status_files:
                        ui.text("Clean working tree.", size=13)
                    else:
                        for f in git.status_files:
                            with ui.id_scope(f"gf_{f.path}"):
                                with ui.row(justify=ui.Justify.BETWEEN, align=ui.Align.CENTER, width=ui.GROW()):
                                    with ui.row(gap=8, align=ui.Align.CENTER):
                                        ui.badge(f.code.strip() or "?", tone=ui.Tone.SUCCESS if f.staged else ui.Tone.WARNING)
                                        ui.text(f.path)
                                    if f.staged:
                                        if ui.button("Unstage", variant=ui.ButtonVariant.GHOST):
                                            git_unstage_file(repo_path, f.path)
                                            state.refresh_git()
                                    else:
                                        if ui.button("Stage", variant=ui.ButtonVariant.OUTLINE):
                                            git_stage_file(repo_path, f.path)
                                            state.refresh_git()

            # Action Breakdown
            with ui.card(pad=14, width=300):
                with ui.column(gap=8, width=ui.GROW()):
                    ui.text("Action Breakdown", size=16)
                    counts: dict[str, int] = {}
                    for cm in git.commits:
                        act, _ = parse_commit_action(cm.message)
                        key = act or "other"
                        counts[key] = counts.get(key, 0) + 1
                    for act, cnt in sorted(counts.items(), key=lambda x: -x[1]):
                        with ui.row(justify=ui.Justify.BETWEEN, align=ui.Align.CENTER, width=ui.GROW()):
                            ui.badge(act, tone=ACTION_TONES.get(act, ui.Tone.NEUTRAL))
                            ui.text(f"{cnt} commits", size=12)

        # Repo Map Graph
        with ui.card(pad=14, width=ui.GROW()):
            with ui.column(gap=6, width=ui.GROW()):
                ui.text("Repo Map Graph", size=16)
                for i, line in enumerate(git.graph_lines[:25]):
                    ui.text(line, font=ui.FontRole.MONO, size=12)
