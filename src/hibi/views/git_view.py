"""Git Workbench — LazyGit Split Workbench, Commit Graph, Forward Chronological Flow DAG, and Blame + Console."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

import nexa as ui
from nexa._context_var import get_current_ui

from ..git_info import (
    git_checkout_branch,
    git_cherry_pick,
    git_commit,
    git_commit_file_diff_pair,
    git_commit_files,
    git_create_branch,
    git_create_tag,
    git_delete_branch,
    git_delete_tag,
    git_discard_file,
    git_fetch,
    git_file_blame,
    git_file_diff_pair,
    git_merge_branch,
    git_pull,
    git_push,
    git_revert_commit,
    git_run_subcommand,
    git_stage_all,
    git_stage_file,
    git_stash_apply,
    git_stash_diff_pair,
    git_stash_drop,
    git_stash_pop,
    git_stash_push,
    git_undo_last_commit,
    git_unstage_all,
    git_unstage_file,
)
from ..i18n import tr
from ..state import HibiState

# --- View State ---
_lazy_split_ratio: float = 0.42
_lazy_subpane: int = 0  # 0=Files, 1=Branches & Tags, 2=Commits, 3=Stashes
_diff_side_by_side: bool = True
_diff_kind: str = "worktree"  # "worktree" | "staged" | "commit" | "stash"
_diff_path: str = ""
_diff_sha: str = ""
_diff_stash_ref: str = ""

_commit_summary: str = ""
_commit_body: str = ""
_commit_amend: bool = False
_show_commit_body: bool = False

_new_branch_name: str = ""
_new_tag_name: str = ""
_new_stash_msg: str = ""
_stash_untracked: bool = True

_cg_split_ratio: float = 0.44
_cg_stacked_layout: bool = False
_cg_selected_idx: int = 0
_cg_selected_file: str = ""

_dag_selected_node: int = 0
_dag_top_down: bool = False

_blame_file_idx: int = 0
_term_state: Optional[ui.TerminalBuffer] = None
_term_project_id: str = ""


def _ensure_terminal(repo_path: str, project_id: str) -> ui.TerminalBuffer:
    global _term_state, _term_project_id
    if _term_state is None or _term_project_id != project_id:
        _term_state = ui.TerminalBuffer()
        _term_project_id = project_id
        _term_state.write(
            f"\x1b[1;36mHibi Git Console\x1b[0m — bound to \x1b[33m{repo_path}\x1b[0m\n"
            "Type any git subcommand (e.g. `status -sb`, `log --oneline -8`, `branch -vv`).\n\n"
        )
    return _term_state


def _run_and_refresh(state: HibiState, ok: bool, msg: str) -> None:
    state.refresh_git()
    state.notify(msg, ui.Tone.SUCCESS if ok else ui.Tone.DANGER)


def _request_repaint() -> None:
    try:
        ctx = get_current_ui()
        if ctx is not None and ctx.raw_handle:
            ctx.request_wakeup(0.01)
    except Exception:
        pass


def _viewport_h(default: float = 880.0) -> float:
    try:
        return float(get_current_ui().viewport_size.y)
    except Exception:
        return default


def _draw_file_switcher_bar(
    scope_id: str,
    file_entries: list[tuple[str, str, str]],
    active_key: str,
) -> Optional[tuple[str, str, str]]:
    """Render a spacious Prev / Select-All-Files / Next bar + windowed quick-select pills.

    ``file_entries`` items are ``(kind, status_code, file_path)``.
    Returns the newly selected tuple if the user switched files on this frame, else None.
    """
    if not file_entries:
        return None

    cur_idx = 0
    for idx, (k, _, p) in enumerate(file_entries):
        if f"{k}:{p}" == active_key:
            cur_idx = idx
            break

    chosen: Optional[tuple[str, str, str]] = None
    total = len(file_entries)
    options = [f"{i + 1}/{total} · [{st}] {p}" for i, (_, st, p) in enumerate(file_entries)]

    with ui.id_scope(scope_id):
        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8):
            if ui.button(
                "",
                icon=ui.Icon.CHEVRON_LEFT,
                variant=ui.ButtonVariant.OUTLINE,
                disabled=total <= 1,
            ):
                chosen = file_entries[(cur_idx - 1) % total]

            picked_idx = ui.select("file_picker_sel", options, cur_idx, width=ui.GROW())
            if picked_idx != cur_idx and 0 <= picked_idx < total:
                chosen = file_entries[picked_idx]

            if ui.button(
                "",
                icon=ui.Icon.CHEVRON_RIGHT,
                variant=ui.ButtonVariant.OUTLINE,
                disabled=total <= 1,
            ):
                chosen = file_entries[(cur_idx + 1) % total]

        if total > 1:
            win_start = max(0, min(cur_idx - 2, max(0, total - 5)))
            win_end = min(total, win_start + 5)
            with ui.row(width=ui.FILL, gap=6, wrap=False, align=ui.Align.CENTER):
                for idx in range(win_start, win_end):
                    k, st, p = file_entries[idx]
                    is_sel = idx == cur_idx
                    short_name = Path(p).name
                    with ui.id_scope(f"qpill_{idx}_{p}"):
                        if ui.button(
                            f"{st} {short_name}",
                            variant=ui.ButtonVariant.SECONDARY if is_sel else ui.ButtonVariant.GHOST,
                            selected=is_sel,
                        ):
                            if not is_sel:
                                chosen = (k, st, p)
                if total > 5:
                    ui.muted(f"({total} files)")

    return chosen


def draw_git_view(state: HibiState) -> None:
    proj = state.active_project
    if not proj:
        return
    gs = state.git_stats
    repo_path = proj["repo_path"]
    gh_url = proj.get("github_url", "") or gs.remote_url

    # Clamp tab index to 4 tabs (Node Map removed)
    if state.git_tab > 3:
        state.git_tab = 0

    staged_cnt = sum(1 for f in gs.status_files if f.staged)
    unstaged_cnt = sum(1 for f in gs.status_files if f.has_unstaged)

    with ui.column(width=ui.FILL, height=ui.FILL, pad=24, gap=12, direction=state.direction):
        # --- Spacious Single-Row Top Header ---
        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=10):
            with ui.column(gap=4, width=ui.GROW()):
                ui.heading(f"{proj['name']} — {tr(state, 'nav_git')}", level=2)
                with ui.row(align=ui.Align.CENTER, gap=8):
                    if gs.valid:
                        ui.badge(f"⎇ {gs.branch}", tone=ui.Tone.ACCENT)
                        if gs.ahead or gs.behind:
                            ui.badge(f"↑{gs.ahead} ↓{gs.behind}", tone=ui.Tone.INFO)
                        if staged_cnt or unstaged_cnt:
                            ui.badge(
                                f"+{staged_cnt} staged · ~{unstaged_cnt} unstaged",
                                tone=ui.Tone.WARNING,
                            )
                        else:
                            ui.badge("Clean", tone=ui.Tone.SUCCESS)
                    ui.muted(repo_path)

            if gs.valid:
                if ui.button("Fetch", icon=ui.Icon.DOWNLOAD, variant=ui.ButtonVariant.OUTLINE):
                    ok, msg = git_fetch(repo_path)
                    _run_and_refresh(state, ok, msg)
                if ui.button("Pull", icon=ui.Icon.ARROW_DOWN, variant=ui.ButtonVariant.OUTLINE):
                    ok, msg = git_pull(repo_path)
                    _run_and_refresh(state, ok, msg)
                if ui.button("Push", icon=ui.Icon.UPLOAD, variant=ui.ButtonVariant.SECONDARY):
                    ok, msg = git_push(repo_path)
                    _run_and_refresh(state, ok, msg)
            if gh_url:
                if ui.button("Remote", icon=ui.Icon.EXTERNAL_LINK, variant=ui.ButtonVariant.GHOST):
                    ui.open_url(gh_url)
            if ui.button("Refresh", icon=ui.Icon.REFRESH_CW, variant=ui.ButtonVariant.GHOST):
                state.refresh_git()

        if not gs.valid:
            with ui.card(width=ui.FILL, pad=28, gap=12):
                ui.alert(
                    f"'{repo_path}' is not initialized as a Git repository yet.",
                    title="No Git Repository Detected",
                    tone=ui.Tone.WARNING,
                )
            return

        # 4 Focused Git Workbench Tabs (Node Map removed)
        tab_labels = [
            tr(state, "lazygit"),
            tr(state, "commit_graph"),
            tr(state, "flow_dag"),
            tr(state, "blame_console"),
        ]
        state.git_tab = ui.tabs("git_workbench_tabs", tab_labels, state.git_tab)

        if state.git_tab == 0:
            _draw_lazygit_tab(state, repo_path)
        elif state.git_tab == 1:
            _draw_commit_graph_tab(state, repo_path)
        elif state.git_tab == 2:
            _draw_flow_dag_tab(state, repo_path)
        else:
            _draw_blame_and_console_tab(state, proj["id"], repo_path)


# ---------------------------------------------------------------------------
# TAB 0: LazyGit Interactive Split Workbench
# ---------------------------------------------------------------------------

def _draw_lazygit_tab(state: HibiState, repo_path: str) -> None:
    global _lazy_split_ratio, _lazy_subpane, _diff_side_by_side
    global _diff_kind, _diff_path, _diff_sha, _diff_stash_ref
    global _commit_summary, _commit_body, _commit_amend, _show_commit_body
    global _new_branch_name, _new_tag_name, _new_stash_msg, _stash_untracked

    gs = state.git_stats
    staged_files = [f for f in gs.status_files if f.staged]
    unstaged_files = [f for f in gs.status_files if f.has_unstaged]
    vh = _viewport_h()

    with ui.split(
        "lazygit_main_split",
        _lazy_split_ratio,
        vertical=False,
        min_first=320.0,
        min_second=420.0,
        width=ui.FILL,
        height=ui.GROW(),
    ) as sp:
        # ================= LEFT PANE: LazyGit Panels =================
        with ui.column(width=ui.FILL, height=ui.FILL, gap=12):
            prev_sub = _lazy_subpane
            _lazy_subpane = ui.segmented(
                "lazygit_subpane_seg",
                [
                    f"Files ({len(gs.status_files)})",
                    f"Branches ({len(gs.branches)})",
                    f"Log ({len(gs.recent_commits)})",
                    f"Stash ({len(gs.stashes)})",
                ],
                _lazy_subpane,
                full_width=True,
            )

            # Sync diff inspector context cleanly when switching LazyGit sub-panes
            if _lazy_subpane != prev_sub:
                if _lazy_subpane == 0:
                    if unstaged_files:
                        _diff_kind = "worktree"
                        _diff_path = unstaged_files[0].path
                    elif staged_files:
                        _diff_kind = "staged"
                        _diff_path = staged_files[0].path
                elif _lazy_subpane == 2 and gs.recent_commits:
                    _diff_kind = "commit"
                    if not _diff_sha:
                        _diff_sha = gs.recent_commits[0].full_sha
                    c_fs = git_commit_files(repo_path, _diff_sha)
                    _diff_path = c_fs[0][1] if c_fs else ""
                elif _lazy_subpane == 3 and gs.stashes:
                    _diff_kind = "stash"
                    _diff_stash_ref = gs.stashes[0].ref
                _request_repaint()

            # --- SUBPANE 0: Working Tree & Staged Index + Spacious Commit Composer ---
            if _lazy_subpane == 0:
                with ui.card(width=ui.FILL, height=ui.GROW(), pad=16, gap=12):
                    with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8):
                        ui.icon(ui.Icon.GIT_BRANCH, size=16, color=ui.Color.ACCENT)
                        ui.heading("Working Tree & Index", level=4)
                        ui.spacer()
                        if unstaged_files:
                            if ui.button("Stage All", icon=ui.Icon.PLUS, variant=ui.ButtonVariant.SECONDARY):
                                ok, msg = git_stage_all(repo_path)
                                if ok and gs.status_files:
                                    _diff_kind = "staged"
                                    _diff_path = gs.status_files[0].path
                                _run_and_refresh(state, ok, msg)
                        if staged_files:
                            if ui.button("Unstage All", variant=ui.ButtonVariant.GHOST):
                                ok, msg = git_unstage_all(repo_path)
                                if ok and gs.status_files:
                                    _diff_kind = "worktree"
                                    _diff_path = gs.status_files[0].path
                                _run_and_refresh(state, ok, msg)

                    files_sc_h = max(175.0, vh - (545.0 if _show_commit_body else 470.0))
                    with ui.scroll("lazy_files_scroll", width=ui.FILL, height=files_sc_h):
                        with ui.column(width=ui.FILL, gap=12):
                            # Staged section
                            with ui.column(width=ui.FILL, gap=6):
                                with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8):
                                    ui.badge(f"Staged ({len(staged_files)})", tone=ui.Tone.SUCCESS)
                                    ui.muted("Ready to commit")
                                if not staged_files:
                                    ui.muted("No staged files yet.")
                                for idx, sf in enumerate(staged_files):
                                    is_active = _diff_kind == "staged" and _diff_path == sf.path
                                    with ui.id_scope(f"stg_{idx}_{sf.path}"):
                                        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=6):
                                            ui.badge(sf.index_status, tone=ui.Tone.SUCCESS)
                                            if ui.button(
                                                sf.path,
                                                variant=ui.ButtonVariant.SECONDARY if is_active else ui.ButtonVariant.GHOST,
                                                selected=is_active,
                                                width=ui.GROW(),
                                            ):
                                                _diff_kind = "staged"
                                                _diff_path = sf.path
                                                _request_repaint()
                                            if ui.button(
                                                "",
                                                icon=ui.Icon.MINUS,
                                                variant=ui.ButtonVariant.OUTLINE,
                                            ):
                                                ok, msg = git_unstage_file(repo_path, sf.path)
                                                _diff_kind = "worktree"
                                                _diff_path = sf.path
                                                _run_and_refresh(state, ok, msg)

                            ui.separator()

                            # Unstaged section
                            with ui.column(width=ui.FILL, gap=6):
                                with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8):
                                    ui.badge(f"Unstaged ({len(unstaged_files)})", tone=ui.Tone.WARNING)
                                    ui.muted("Modified or untracked in working tree")
                                if not unstaged_files:
                                    ui.muted("Working tree clean — open Commits to inspect history.")
                                for idx, uf in enumerate(unstaged_files):
                                    is_active = _diff_kind == "worktree" and _diff_path == uf.path
                                    st_code = "?" if uf.untracked else uf.worktree_status
                                    tone = ui.Tone.INFO if uf.untracked else ui.Tone.WARNING
                                    with ui.id_scope(f"ust_{idx}_{uf.path}"):
                                        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=6):
                                            ui.badge(st_code, tone=tone)
                                            if ui.button(
                                                uf.path,
                                                variant=ui.ButtonVariant.SECONDARY if is_active else ui.ButtonVariant.GHOST,
                                                selected=is_active,
                                                width=ui.GROW(),
                                            ):
                                                _diff_kind = "worktree"
                                                _diff_path = uf.path
                                                _request_repaint()
                                            if ui.button(
                                                "",
                                                icon=ui.Icon.PLUS,
                                                variant=ui.ButtonVariant.SECONDARY,
                                            ):
                                                ok, msg = git_stage_file(repo_path, uf.path)
                                                _diff_kind = "staged"
                                                _diff_path = uf.path
                                                _run_and_refresh(state, ok, msg)
                                            if ui.button(
                                                "",
                                                icon=ui.Icon.TRASH,
                                                variant=ui.ButtonVariant.GHOST,
                                            ):
                                                ok, msg = git_discard_file(repo_path, uf.path, untracked=uf.untracked)
                                                _run_and_refresh(state, ok, msg)

                # Un-cramped 2-Row Commit Composer Card
                with ui.card(width=ui.FILL, pad=16, gap=10):
                    with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8):
                        ui.heading("Commit Composer", level=4)
                        ui.spacer()
                        if ui.button(
                            "Hide Body" if _show_commit_body else "+ Description",
                            variant=ui.ButtonVariant.GHOST,
                        ):
                            _show_commit_body = not _show_commit_body
                        if gs.recent_commits:
                            if ui.button("Undo HEAD~1", icon=ui.Icon.ROTATE_CCW, variant=ui.ButtonVariant.GHOST):
                                ok, msg = git_undo_last_commit(repo_path)
                                _run_and_refresh(state, ok, msg)

                    _commit_summary = ui.input(
                        "lazy_commit_summary",
                        _commit_summary,
                        placeholder="Write a clear commit summary (e.g. feat: add milestone sync)...",
                        clearable=True,
                        width=ui.FILL,
                    )
                    if _show_commit_body:
                        _commit_body = ui.textarea(
                            "lazy_commit_body",
                            _commit_body,
                            placeholder="Optional extended commit description...",
                            width=ui.FILL,
                            height=68.0,
                        )
                    with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=10):
                        _commit_amend = ui.checkbox("Amend previous", _commit_amend)
                        ui.spacer()
                        if ui.button(
                            f"Commit ({len(staged_files)} staged)",
                            icon=ui.Icon.CHECK,
                            variant=ui.ButtonVariant.PRIMARY,
                            disabled=(not staged_files and not _commit_amend) or not _commit_summary.strip(),
                        ):
                            ok, msg = git_commit(repo_path, _commit_summary, _commit_body, amend=_commit_amend)
                            if ok:
                                _commit_summary = ""
                                _commit_body = ""
                                _commit_amend = False
                            _run_and_refresh(state, ok, msg)

            # --- SUBPANE 1: Branches & Tags ---
            elif _lazy_subpane == 1:
                with ui.card(width=ui.FILL, height=ui.GROW(), pad=16, gap=12):
                    ui.heading("Branches & Tags", level=4)
                    with ui.row(width=ui.FILL, gap=8, align=ui.Align.CENTER):
                        _new_branch_name = ui.input(
                            "lazy_new_branch",
                            _new_branch_name,
                            placeholder="new-branch-name",
                            clearable=True,
                            width=ui.GROW(),
                        )
                        if ui.button("Checkout -b", icon=ui.Icon.PLUS, variant=ui.ButtonVariant.PRIMARY):
                            ok, msg = git_create_branch(repo_path, _new_branch_name, checkout=True)
                            if ok:
                                _new_branch_name = ""
                            _run_and_refresh(state, ok, msg)

                    with ui.row(width=ui.FILL, gap=8, align=ui.Align.CENTER):
                        _new_tag_name = ui.input(
                            "lazy_new_tag",
                            _new_tag_name,
                            placeholder="v1.0.0",
                            clearable=True,
                            width=ui.GROW(),
                        )
                        if ui.button("Create Tag", icon=ui.Icon.TAG, variant=ui.ButtonVariant.SECONDARY):
                            ok, msg = git_create_tag(repo_path, _new_tag_name)
                            if ok:
                                _new_tag_name = ""
                            _run_and_refresh(state, ok, msg)

                    ui.separator()
                    with ui.scroll("lazy_branches_scroll", width=ui.FILL, height=ui.GROW()):
                        with ui.column(width=ui.FILL, gap=8):
                            ui.muted("Branches")
                            for idx, br in enumerate(gs.branches):
                                with ui.id_scope(f"br_row_{idx}_{br.name}"):
                                    with ui.card(width=ui.FILL, pad=12, gap=6):
                                        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8):
                                            ui.badge(
                                                "HEAD" if br.is_current else ("remote" if br.is_remote else "local"),
                                                tone=ui.Tone.ACCENT if br.is_current else ui.Tone.NEUTRAL,
                                            )
                                            ui.label(br.name)
                                            ui.spacer()
                                            ui.code(br.short_sha)
                                        if br.subject:
                                            ui.muted(br.subject[:72])
                                        if not br.is_current:
                                            with ui.row(gap=8):
                                                if ui.button("Checkout", variant=ui.ButtonVariant.SECONDARY):
                                                    ok, msg = git_checkout_branch(repo_path, br.name)
                                                    _run_and_refresh(state, ok, msg)
                                                if not br.is_remote:
                                                    if ui.button("Merge", variant=ui.ButtonVariant.OUTLINE):
                                                        ok, msg = git_merge_branch(repo_path, br.name)
                                                        _run_and_refresh(state, ok, msg)
                                                    if ui.button("", icon=ui.Icon.TRASH, variant=ui.ButtonVariant.GHOST):
                                                        ok, msg = git_delete_branch(repo_path, br.name)
                                                        _run_and_refresh(state, ok, msg)

                            if gs.tags:
                                ui.separator()
                                ui.muted("Tags")
                                for tidx, tg in enumerate(gs.tags):
                                    with ui.id_scope(f"tg_row_{tidx}_{tg.name}"):
                                        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8):
                                            ui.badge(f"🏷 {tg.name}", tone=ui.Tone.INFO)
                                            ui.code(tg.short_sha)
                                            ui.muted(tg.date_iso)
                                            ui.spacer()
                                            if ui.button("", icon=ui.Icon.TRASH, variant=ui.ButtonVariant.GHOST):
                                                ok, msg = git_delete_tag(repo_path, tg.name)
                                                _run_and_refresh(state, ok, msg)

            # --- SUBPANE 2: Commits Log ---
            elif _lazy_subpane == 2:
                with ui.card(width=ui.FILL, height=ui.GROW(), pad=16, gap=10):
                    ui.heading("Commit History", level=4)
                    with ui.scroll("lazy_commits_scroll", width=ui.FILL, height=ui.GROW()):
                        with ui.column(width=ui.FILL, gap=8):
                            for idx, cm in enumerate(gs.recent_commits[:60]):
                                is_sel = _diff_kind == "commit" and _diff_sha == cm.full_sha
                                with ui.id_scope(f"lz_cm_{idx}_{cm.sha}"):
                                    with ui.card(width=ui.FILL, pad=12, gap=6):
                                        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8):
                                            ui.code(cm.sha)
                                            if cm.refs:
                                                ui.badge(cm.refs[:26], tone=ui.Tone.ACCENT)
                                            ui.spacer()
                                            ui.muted(cm.date_iso)
                                        if ui.button(
                                            cm.subject[:68],
                                            variant=ui.ButtonVariant.SECONDARY if is_sel else ui.ButtonVariant.GHOST,
                                            selected=is_sel,
                                            width=ui.FILL,
                                        ):
                                            _diff_kind = "commit"
                                            _diff_sha = cm.full_sha
                                            c_files = git_commit_files(repo_path, cm.full_sha)
                                            _diff_path = c_files[0][1] if c_files else ""
                                            _request_repaint()
                                        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8):
                                            ui.muted(cm.author)
                                            ui.spacer()
                                            if ui.button("Cherry-pick", variant=ui.ButtonVariant.GHOST):
                                                ok, msg = git_cherry_pick(repo_path, cm.full_sha)
                                                _run_and_refresh(state, ok, msg)
                                            if ui.button("Revert", variant=ui.ButtonVariant.GHOST):
                                                ok, msg = git_revert_commit(repo_path, cm.full_sha)
                                                _run_and_refresh(state, ok, msg)

            # --- SUBPANE 3: Stash Manager ---
            else:
                with ui.card(width=ui.FILL, height=ui.GROW(), pad=16, gap=12):
                    ui.heading("Stash Shelf", level=4)
                    with ui.row(width=ui.FILL, gap=8, align=ui.Align.CENTER):
                        _new_stash_msg = ui.input(
                            "lazy_stash_msg",
                            _new_stash_msg,
                            placeholder="WIP stash note...",
                            clearable=True,
                            width=ui.GROW(),
                        )
                        _stash_untracked = ui.checkbox("-u", _stash_untracked)
                        if ui.button("Stash", icon=ui.Icon.ARCHIVE, variant=ui.ButtonVariant.PRIMARY):
                            ok, msg = git_stash_push(repo_path, _new_stash_msg, include_untracked=_stash_untracked)
                            if ok:
                                _new_stash_msg = ""
                            _run_and_refresh(state, ok, msg)

                    ui.separator()
                    with ui.scroll("lazy_stash_scroll", width=ui.FILL, height=ui.GROW()):
                        with ui.column(width=ui.FILL, gap=8):
                            if not gs.stashes:
                                ui.muted("No stashes saved in this repository.")
                            for idx, st in enumerate(gs.stashes):
                                is_sel = _diff_kind == "stash" and _diff_stash_ref == st.ref
                                with ui.id_scope(f"st_row_{idx}_{st.ref}"):
                                    with ui.card(width=ui.FILL, pad=12, gap=6):
                                        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8):
                                            ui.badge(st.ref, tone=ui.Tone.INFO)
                                            if st.branch:
                                                ui.muted(f"on {st.branch}")
                                            ui.spacer()
                                            if ui.button(
                                                "Inspect",
                                                variant=ui.ButtonVariant.SECONDARY if is_sel else ui.ButtonVariant.GHOST,
                                                selected=is_sel,
                                            ):
                                                _diff_kind = "stash"
                                                _diff_stash_ref = st.ref
                                                _request_repaint()
                                        ui.label(st.message)
                                        with ui.row(gap=8):
                                            if ui.button("Apply", variant=ui.ButtonVariant.SECONDARY):
                                                ok, msg = git_stash_apply(repo_path, st.ref)
                                                _run_and_refresh(state, ok, msg)
                                            if ui.button("Pop", variant=ui.ButtonVariant.OUTLINE):
                                                ok, msg = git_stash_pop(repo_path, st.ref)
                                                _run_and_refresh(state, ok, msg)
                                            if ui.button("Drop", icon=ui.Icon.TRASH, variant=ui.ButtonVariant.GHOST):
                                                ok, msg = git_stash_drop(repo_path, st.ref)
                                                _run_and_refresh(state, ok, msg)

        sp.next()

        # ================= RIGHT PANE: Side-by-Side / Inline Diff Inspector =================
        valid_worktree = {f.path for f in unstaged_files}
        valid_staged = {f.path for f in staged_files}
        if _diff_kind == "worktree" and _diff_path not in valid_worktree:
            _diff_path = ""
        elif _diff_kind == "staged" and _diff_path not in valid_staged:
            _diff_path = ""

        if _diff_kind in ("worktree", "staged") and not _diff_path:
            if unstaged_files:
                _diff_kind = "worktree"
                _diff_path = unstaged_files[0].path
            elif staged_files:
                _diff_kind = "staged"
                _diff_path = staged_files[0].path
            elif gs.recent_commits:
                _diff_kind = "commit"
                _diff_sha = gs.recent_commits[0].full_sha
                c_files = git_commit_files(repo_path, _diff_sha)
                _diff_path = c_files[0][1] if c_files else ""

        with ui.card(width=ui.FILL, height=ui.FILL, pad=16, gap=10):
            # Build complete selectable file list BEFORE computing diff text so clicks update on the SAME frame!
            switcher_entries: list[tuple[str, str, str]] = []
            if _diff_kind in ("worktree", "staged"):
                for sf in staged_files:
                    switcher_entries.append(("staged", f"S:{sf.index_status}", sf.path))
                for uf in unstaged_files:
                    st_c = "?" if uf.untracked else uf.worktree_status
                    switcher_entries.append(("worktree", f"U:{st_c}", uf.path))
            elif _diff_kind == "commit" and _diff_sha:
                c_files = git_commit_files(repo_path, _diff_sha)
                if c_files and (_diff_path not in {p for _, p in c_files}):
                    _diff_path = c_files[0][1]
                for st_c, fp in c_files:
                    switcher_entries.append(("commit", st_c, fp))

            # Header row (Mode + Context badge + Split/Inline toggle)
            with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8):
                ui.icon(ui.Icon.CODE, size=18, color=ui.Color.ACCENT)
                if _diff_kind == "commit" and _diff_sha:
                    ui.badge(f"Commit {_diff_sha[:8]}", tone=ui.Tone.ACCENT)
                elif _diff_kind == "staged":
                    ui.badge("Staged Diff", tone=ui.Tone.SUCCESS)
                elif _diff_kind == "stash":
                    ui.badge(f"Stash {_diff_stash_ref}", tone=ui.Tone.INFO)
                else:
                    ui.badge("Working Tree Diff", tone=ui.Tone.WARNING)

                if _diff_path and _diff_kind != "stash":
                    ui.code(_diff_path)

                ui.spacer()

                mode_idx = 0 if _diff_side_by_side else 1
                new_mode = ui.segmented(
                    "lazy_diff_mode_seg",
                    ["Split", "Inline"],
                    mode_idx,
                )
                _diff_side_by_side = new_mode == 0

            # File Switcher Bar (Prev | Dropdown of ALL files | Next + quick pills)
            if switcher_entries:
                picked = _draw_file_switcher_bar(
                    f"lazy_fsw_{_diff_kind}_{_diff_sha[:8]}",
                    switcher_entries,
                    f"{_diff_kind}:{_diff_path}",
                )
                if picked is not None:
                    new_k, _, new_p = picked
                    _diff_kind = new_k
                    _diff_path = new_p
                    _request_repaint()

            # Compute diff pair AFTER file selection so switching files updates immediately!
            old_txt, new_txt, d_lang = "", "", ""
            old_lbl, new_lbl = "Before", "After"
            if _diff_kind == "staged" and _diff_path:
                old_txt, new_txt, d_lang = git_file_diff_pair(repo_path, _diff_path, staged=True)
                old_lbl, new_lbl = f"HEAD:{_diff_path}", f"Index:{_diff_path}"
            elif _diff_kind == "worktree" and _diff_path:
                old_txt, new_txt, d_lang = git_file_diff_pair(repo_path, _diff_path, staged=False)
                old_lbl, new_lbl = f"Index:{_diff_path}", f"Worktree:{_diff_path}"
            elif _diff_kind == "commit" and _diff_sha and _diff_path:
                old_txt, new_txt, d_lang = git_commit_file_diff_pair(repo_path, _diff_sha, _diff_path)
                old_lbl, new_lbl = f"{_diff_sha[:7]}^ · {_diff_path}", f"{_diff_sha[:7]} · {_diff_path}"
            elif _diff_kind == "stash" and _diff_stash_ref:
                old_txt, new_txt = git_stash_diff_pair(repo_path, _diff_stash_ref)
                d_lang = "diff"
                old_lbl, new_lbl = f"{_diff_stash_ref} Summary", f"{_diff_stash_ref} Patch"

            if old_txt or new_txt:
                dv_id = f"lazy_dv_{_diff_kind}_{_diff_sha[:8]}_{_diff_stash_ref}_{_diff_path}"
                diff_h = max(340.0, vh - (340.0 if len(switcher_entries) > 1 else 290.0))
                ui.diff_view(
                    dv_id,
                    old_txt,
                    new_txt,
                    mode=ui.DiffMode.SPLIT if _diff_side_by_side else ui.DiffMode.INLINE,
                    language=d_lang or None,
                    old_title=old_lbl,
                    new_title=new_lbl,
                    width=ui.FILL,
                    height=diff_h,
                )
            else:
                with ui.column(
                    width=ui.FILL,
                    height=ui.GROW(),
                    align=ui.Align.CENTER,
                    justify=ui.Justify.CENTER,
                    gap=8,
                ):
                    ui.icon(ui.Icon.CHECK, size=28, color=ui.Color.SUCCESS)
                    ui.muted("Select any modified file, commit, or stash to inspect its diff.")

    _lazy_split_ratio = sp.ratio


# ---------------------------------------------------------------------------
# TAB 1: Commit Graph + Full-Height Commit Diff Inspector
# ---------------------------------------------------------------------------

def _draw_commit_graph_tab(state: HibiState, repo_path: str) -> None:
    global _cg_split_ratio, _cg_stacked_layout, _cg_selected_idx, _cg_selected_file, _diff_side_by_side

    gs = state.git_stats
    commits_payload = gs.commit_graph_rows[:120]
    vh = _viewport_h()

    if not commits_payload or not gs.recent_commits:
        with ui.card(width=ui.FILL, pad=24):
            ui.muted("No commits found in repository.")
        return

    if _cg_selected_idx >= len(gs.recent_commits):
        _cg_selected_idx = 0

    with ui.split(
        "commit_graph_split",
        _cg_split_ratio,
        vertical=_cg_stacked_layout,
        min_first=260.0,
        min_second=340.0,
        width=ui.FILL,
        height=ui.GROW(),
    ) as sp:
        # Left (or Top): Commit Lane Graph
        with ui.card(width=ui.FILL, height=ui.FILL, pad=16, gap=10):
            with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8):
                ui.icon(ui.Icon.GIT_BRANCH, size=18, color=ui.Color.ACCENT)
                ui.heading("Branch & Merge Lane Graph", level=4)
                ui.spacer()
                lay_idx = 1 if _cg_stacked_layout else 0
                new_lay = ui.segmented(
                    "cg_layout_seg",
                    ["Side-by-Side", "Stacked"],
                    lay_idx,
                )
                _cg_stacked_layout = new_lay == 1

            prev_idx = _cg_selected_idx
            cg_h = max(220.0, (vh * 0.34) if _cg_stacked_layout else (vh - 245.0))
            res = ui.commit_graph(
                "hibi_commit_graph",
                commits_payload,
                selected=_cg_selected_idx,
                width=ui.FILL,
                height=cg_h,
            )
            if res.selected != prev_idx and 0 <= res.selected < len(gs.recent_commits):
                _cg_selected_idx = res.selected
                _cg_selected_file = ""
                _request_repaint()

        sp.next()

        # Right (or Bottom): Spacious Commit Diff Inspector with Full File Switcher
        sel_cm = gs.recent_commits[_cg_selected_idx]
        changed = git_commit_files(repo_path, sel_cm.full_sha)
        valid_paths = {p for _, p in changed}
        if changed and _cg_selected_file not in valid_paths:
            _cg_selected_file = changed[0][1]

        with ui.card(width=ui.FILL, height=ui.FILL, pad=16, gap=10):
            with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8):
                ui.code(sel_cm.sha)
                if sel_cm.refs:
                    ui.badge(sel_cm.refs[:28], tone=ui.Tone.ACCENT)
                ui.label(sel_cm.subject[:56])
                ui.spacer()
                mode_idx = 0 if _diff_side_by_side else 1
                _diff_side_by_side = (
                    ui.segmented("cg_diff_mode", ["Split", "Inline"], mode_idx) == 0
                )

            ui.muted(f"Author: {sel_cm.author} · {sel_cm.date_iso} · {len(changed)} file(s) changed")

            if changed:
                cg_entries = [("commit", st, fp) for st, fp in changed]
                picked = _draw_file_switcher_bar(
                    f"cg_fsw_{sel_cm.sha}",
                    cg_entries,
                    f"commit:{_cg_selected_file}",
                )
                if picked is not None:
                    _, _, _cg_selected_file = picked
                    _request_repaint()

                old_t, new_t, lang = git_commit_file_diff_pair(repo_path, sel_cm.full_sha, _cg_selected_file)
                dv_h = max(210.0, (vh * 0.34) if _cg_stacked_layout else (vh - (345.0 if len(changed) > 1 else 305.0)))
                ui.diff_view(
                    f"cg_dv_{sel_cm.sha}_{_cg_selected_file}",
                    old_t,
                    new_t,
                    mode=ui.DiffMode.SPLIT if _diff_side_by_side else ui.DiffMode.INLINE,
                    language=lang or None,
                    old_title=f"{sel_cm.sha}^ · {_cg_selected_file}",
                    new_title=f"{sel_cm.sha} · {_cg_selected_file}",
                    width=ui.FILL,
                    height=dv_h,
                )
            else:
                ui.muted("No file changes recorded in this commit.")

    _cg_split_ratio = sp.ratio


# ---------------------------------------------------------------------------
# TAB 2: Forward Chronological Flow Graph (DAG)
# ---------------------------------------------------------------------------

def _draw_flow_dag_tab(state: HibiState, _repo_path: str) -> None:
    global _dag_selected_node, _dag_top_down

    gs = state.git_stats
    vh = _viewport_h()
    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []
    node_details: list[tuple[str, str, str]] = []

    # 1) Commits ordered OLDEST -> NEWEST so arrows flow forward chronologically:
    #    initial commit ──▶ child commit ──▶ HEAD commit ──▶ Branch ──▶ Working Tree!
    chronological_commits = list(reversed(gs.recent_commits[:10]))
    commit_node_map: dict[str, int] = {}

    for cm in chronological_commits:
        c_idx = len(nodes)
        commit_node_map[cm.full_sha] = c_idx
        is_root = len(cm.parents) == 0
        is_head = bool(gs.recent_commits and cm.full_sha == gs.recent_commits[0].full_sha)
        tone = ui.Tone.INFO if is_root else (ui.Tone.ACCENT if is_head else ui.Tone.NEUTRAL)
        nodes.append({"label": f"{cm.sha} · {cm.subject[:24]}", "tone": int(tone)})
        role = "Root / Initial Commit" if is_root else ("HEAD Commit" if is_head else "Commit")
        node_details.append((f"{cm.sha} — {cm.subject}", role, f"Author: {cm.author} · {cm.date_iso}"))

    # Forward parent -> child edges (e.g. initial commit points AT the commits that came next!)
    for cm in chronological_commits:
        child_idx = commit_node_map[cm.full_sha]
        for p_sha in cm.parents:
            if p_sha in commit_node_map:
                edges.append({"from": commit_node_map[p_sha], "to": child_idx})

    # 2) Local Branches (Tip Commit ──▶ Branch)
    local_branches = [b for b in gs.branches if not b.is_remote][:6]
    head_branch_idx: Optional[int] = None
    branch_indices: list[tuple[int, Any]] = []

    for br in local_branches:
        b_idx = len(nodes)
        branch_indices.append((b_idx, br))
        tone = ui.Tone.SUCCESS if br.is_current else ui.Tone.ACCENT
        prefix = "★ " if br.is_current else "⎇ "
        nodes.append({"label": f"{prefix}{br.name}", "tone": int(tone)})
        node_details.append(
            (
                f"Branch: {br.name}",
                "Current HEAD Branch" if br.is_current else "Local Branch",
                f"Tip: {br.short_sha} · {br.subject[:60]}",
            )
        )
        if br.is_current:
            head_branch_idx = b_idx

        matched_cm_idx: Optional[int] = None
        for full_sha, cm_idx in commit_node_map.items():
            if full_sha.startswith(br.short_sha) or br.short_sha.startswith(full_sha[:7]):
                matched_cm_idx = cm_idx
                break
        if matched_cm_idx is None and br.is_current and gs.recent_commits:
            matched_cm_idx = commit_node_map.get(gs.recent_commits[0].full_sha)
        if matched_cm_idx is not None:
            edges.append({"from": matched_cm_idx, "to": b_idx})

    # 3) Remote Upstream Node (Tracked Branch ──▶ Remote: origin)
    if gs.remote_url:
        remote_idx = len(nodes)
        nodes.append({"label": "☁ Remote: origin", "tone": int(ui.Tone.INFO)})
        node_details.append(("Remote: origin", "Upstream Remote", gs.remote_url))
        for b_idx, br in branch_indices:
            if br.upstream or br.is_current:
                edges.append({"from": b_idx, "to": remote_idx})

    # 4) Dirty / Staged Working Tree Changes (HEAD Branch ──▶ Next Uncommitted Changes)
    anchor_idx = head_branch_idx
    if anchor_idx is None and gs.recent_commits:
        anchor_idx = commit_node_map.get(gs.recent_commits[0].full_sha)

    for f in gs.status_files[:6]:
        f_idx = len(nodes)
        tone = ui.Tone.SUCCESS if f.staged else ui.Tone.WARNING
        tag = "Staged" if f.staged else "Modified"
        nodes.append({"label": f"✎ {Path(f.path).name}", "tone": int(tone)})
        node_details.append((f.path, f"{tag} in Working Tree", "Uncommitted change flowing from HEAD"))
        if anchor_idx is not None:
            edges.append({"from": anchor_idx, "to": f_idx})

    with ui.row(width=ui.FILL, height=ui.GROW(), gap=18):
        with ui.card(width=ui.GROW(), height=ui.FILL, pad=20, gap=12):
            with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=10):
                ui.icon(ui.Icon.GIT_BRANCH, size=18, color=ui.Color.ACCENT)
                with ui.column(gap=2):
                    ui.heading("Chronological Repository Flow Graph (DAG)", level=3)
                    ui.muted("Arrows flow forward in time: Initial Commit → Subsequent Commits → Branches → Working Tree.")
                ui.spacer()
                dir_idx = 0 if _dag_top_down else 1
                _dag_top_down = (
                    ui.segmented("dag_dir_seg", ["Top → Down", "Left → Right"], dir_idx) == 0
                )

            if nodes:
                if _dag_selected_node >= len(nodes):
                    _dag_selected_node = 0
                gres = ui.graph_view(
                    "hibi_repo_dag",
                    nodes,
                    edges,
                    selected=_dag_selected_node,
                    width=ui.FILL,
                    height=max(360.0, vh - 260.0),
                    top_down=_dag_top_down,
                )
                _dag_selected_node = gres.selected
            else:
                ui.muted("No graph nodes available.")

        with ui.column(width=330, height=ui.FILL, gap=16):
            if nodes and 0 <= _dag_selected_node < len(node_details):
                n_title, n_role, n_meta = node_details[_dag_selected_node]
                with ui.card(width=ui.FILL, pad=18, gap=8):
                    ui.badge(n_role, tone=ui.Tone.ACCENT)
                    ui.heading(n_title[:48], level=4)
                    ui.muted(n_meta)

            with ui.card(width=ui.FILL, height=ui.GROW(), pad=18, gap=12):
                ui.heading("Commit Type Breakdown", level=4)
                if gs.action_counts:
                    vals = [float(v) for v in list(gs.action_counts.values())[:6]]
                    lbls = list(gs.action_counts.keys())[:6]
                    ui.donut_chart("git_act_donut", vals, lbls, width=280, height=190.0, format="%.0f")
                    items = [ui.VizItem(label=k, value=float(v)) for k, v in list(gs.action_counts.items())[:6]]
                    ui.bar_list("git_act_barlist", items, width=ui.FILL, format="%.0f")
                else:
                    ui.muted("No commits analyzed yet.")


# ---------------------------------------------------------------------------
# TAB 3: Git Blame Inspector + Interactive Git Console
# ---------------------------------------------------------------------------

def _draw_blame_and_console_tab(state: HibiState, project_id: str, repo_path: str) -> None:
    global _blame_file_idx

    gs = state.git_stats
    vh = _viewport_h()
    term = _ensure_terminal(repo_path, project_id)

    with ui.column(width=ui.FILL, height=ui.GROW(), gap=16):
        with ui.card(width=ui.FILL, height=ui.GROW(), pad=16, gap=10):
            with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=10):
                ui.icon(ui.Icon.CODE, size=18, color=ui.Color.ACCENT)
                ui.heading("Git Blame Inspector", level=4)
                if gs.tracked_files:
                    if _blame_file_idx >= len(gs.tracked_files):
                        _blame_file_idx = 0
                    _blame_file_idx = ui.combobox(
                        "git_blame_file_cb",
                        gs.tracked_files,
                        _blame_file_idx,
                        width=400,
                    )
                ui.spacer()
                if gs.tracked_files:
                    ui.muted(f"{len(gs.tracked_files)} tracked files")

            if gs.tracked_files:
                target_file = gs.tracked_files[_blame_file_idx]
                b_lines, b_lc, b_commits, b_lang, now_ts = git_file_blame(repo_path, target_file)
                if b_lines and b_commits:
                    ui.blame(
                        f"hibi_git_blame_{target_file}",
                        b_lines,
                        b_lc,
                        b_commits,
                        width=ui.FILL,
                        height=max(260.0, vh - 495.0),
                        lang=b_lang or "",
                        now=now_ts,
                    )
                else:
                    ui.muted(f"Unable to blame {target_file} (binary or uncommitted).")
            else:
                ui.muted("No tracked files in repository yet.")

        with ui.card(width=ui.FILL, pad=16, gap=10):
            with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8):
                ui.icon(ui.Icon.TERMINAL, size=18, color=ui.Color.ACCENT)
                ui.heading("Git Command Console", level=4)
                ui.spacer()
                with ui.id_scope("git_term_quick"):
                    if ui.button("status -sb", variant=ui.ButtonVariant.GHOST):
                        term.write("\x1b[1;32m$ git status -sb\x1b[0m\n")
                        _, out = git_run_subcommand(repo_path, "status -sb")
                        term.write(out + "\n")
                    if ui.button("log --oneline -8", variant=ui.ButtonVariant.GHOST):
                        term.write("\x1b[1;32m$ git log --oneline -8\x1b[0m\n")
                        _, out = git_run_subcommand(repo_path, "log --oneline -8")
                        term.write(out + "\n")
                    if ui.button("branch -vv", variant=ui.ButtonVariant.GHOST):
                        term.write("\x1b[1;32m$ git branch -vv\x1b[0m\n")
                        _, out = git_run_subcommand(repo_path, "branch -vv")
                        term.write(out + "\n")
                    if ui.button("Clear", variant=ui.ButtonVariant.GHOST):
                        term.clear()

            t_res = ui.terminal("hibi_git_term", term, width=ui.FILL, height=190.0, prompt="git> ")
            if t_res.command and t_res.command.strip():
                cmd = t_res.command.strip()
                term.write(f"\x1b[1;32m$ git {cmd.removeprefix('git ').strip()}\x1b[0m\n")
                ok, out = git_run_subcommand(repo_path, cmd)
                color_prefix = "" if ok else "\x1b[31m"
                color_reset = "" if ok else "\x1b[0m"
                term.write(f"{color_prefix}{out}{color_reset}\n")
                state.refresh_git()
