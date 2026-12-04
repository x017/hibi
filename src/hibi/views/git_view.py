"""Git Workbench — Spacious Changes & Branches, Commit Log (with branch lanes & diff), and Blame & Console."""

from __future__ import annotations

from typing import Optional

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
from ..i18n import rtl_input, rtl_textarea, tr
from ..state import HibiState

# --- View State ---
_lazy_subpane: int = 0  # 0=Files, 1=Branches & Tags, 2=Stashes
_diff_side_by_side: bool = True
_diff_kind: str = "worktree"  # "worktree" | "staged" | "stash"
_diff_path: str = ""
_diff_stash_ref: str = ""

_commit_summary: str = ""
_commit_body: str = ""
_commit_amend: bool = False
_show_commit_body: bool = False
_commit_task_idx: int = 0

_new_branch_name: str = ""
_new_tag_name: str = ""
_new_stash_msg: str = ""
_stash_untracked: bool = True

_cg_selected_idx: int = 0
_cg_selected_file: str = ""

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
    """Render a clean single-row Prev | Select-All-Files | Next file switcher bar.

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
    options = [f"{i + 1}/{total}  ·  [{st}]  {p}" for i, (_, st, p) in enumerate(file_entries)]

    with ui.id_scope(scope_id):
        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=10):
            if ui.icon_button(
                ui.Icon.CHEVRON_LEFT,
                disabled=total <= 1,
                tooltip="Previous file",
            ):
                chosen = file_entries[(cur_idx - 1) % total]

            picked_idx = ui.select("file_picker_sel", options, cur_idx, width=ui.GROW())
            if picked_idx != cur_idx and 0 <= picked_idx < total:
                chosen = file_entries[picked_idx]

            if ui.icon_button(
                ui.Icon.CHEVRON_RIGHT,
                disabled=total <= 1,
                tooltip="Next file",
            ):
                chosen = file_entries[(cur_idx + 1) % total]

    return chosen


def draw_git_view(state: HibiState) -> None:
    proj = state.active_project
    if not proj:
        return
    gs = state.git_stats
    repo_path = proj["repo_path"]
    gh_url = proj.get("github_url", "") or gs.remote_url

    # Clamp tab index to 3 focused tabs (Changes & Branches, Commit Log, Blame & Console)
    if state.git_tab > 2:
        state.git_tab = 0

    staged_cnt = sum(1 for f in gs.status_files if f.staged)
    unstaged_cnt = sum(1 for f in gs.status_files if f.has_unstaged)

    with ui.column(width=ui.FILL, height=ui.FILL, pad=28, gap=18, direction=state.direction):
        # --- Spacious Single-Row Top Header ---
        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=12):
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
                if repo_path:
                    ui.alert(
                        "No Git Repository Detected",
                        description=f"'{repo_path}' is not initialized as a Git repository yet.",
                        tone=ui.Tone.WARNING,
                    )
                else:
                    ui.alert(
                        "Personal Workspace",
                        description="This workspace has no Git repository attached — it is your personal space for tasks, notes & focus.",
                        tone=ui.Tone.INFO,
                    )
            return

        # 3 Practical Git Tabs — Only Commit Log uses a lane graph; no synthetic DAG or Node Map
        tab_labels = [
            tr(state, "git_changes"),
            tr(state, "commit_log"),
            tr(state, "blame_console"),
        ]
        state.git_tab = ui.tabs("git_workbench_tabs", tab_labels, state.git_tab)

        if state.git_tab == 0:
            _draw_changes_and_branches_tab(state, repo_path)
        elif state.git_tab == 1:
            _draw_commit_log_tab(state, repo_path)
        else:
            _draw_blame_and_console_tab(state, proj["id"], repo_path)


# ---------------------------------------------------------------------------
# TAB 0: Changes, Branches & Stashes + Side-by-Side Diff (Open Gap, No Split Line)
# ---------------------------------------------------------------------------

def _draw_changes_and_branches_tab(state: HibiState, repo_path: str) -> None:
    global _lazy_subpane, _diff_side_by_side
    global _diff_kind, _diff_path, _diff_stash_ref
    global _commit_summary, _commit_body, _commit_amend, _show_commit_body, _commit_task_idx
    global _new_branch_name, _new_tag_name, _new_stash_msg, _stash_untracked

    gs = state.git_stats
    staged_files = [f for f in gs.status_files if f.staged]
    unstaged_files = [f for f in gs.status_files if f.has_unstaged]
    vh = _viewport_h()
    if _lazy_subpane > 2:
        _lazy_subpane = 0

    with ui.row(width=ui.FILL, height=ui.GROW(), gap=24, align=ui.Align.STRETCH):
        # ================= LEFT PANE: Files / Branches / Stashes =================
        with ui.column(width=ui.GROW(42), height=ui.FILL, gap=16):
            prev_sub = _lazy_subpane
            _lazy_subpane = ui.segmented(
                "lazygit_subpane_seg",
                [
                    f"Files ({len(gs.status_files)})",
                    f"Branches ({len(gs.branches)})",
                    f"Stash ({len(gs.stashes)})",
                ],
                _lazy_subpane,
                full_width=True,
            )

            if _lazy_subpane != prev_sub:
                if _lazy_subpane == 0:
                    if unstaged_files:
                        _diff_kind = "worktree"
                        _diff_path = unstaged_files[0].path
                    elif staged_files:
                        _diff_kind = "staged"
                        _diff_path = staged_files[0].path
                elif _lazy_subpane == 2 and gs.stashes:
                    _diff_kind = "stash"
                    _diff_stash_ref = gs.stashes[0].ref
                _request_repaint()

            # --- SUBPANE 0: Working Tree & Index + Spacious Commit Composer ---
            if _lazy_subpane == 0:
                with ui.card(width=ui.FILL, height=ui.GROW(), pad=20, gap=14):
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

                    files_sc_h = max(175.0, vh - (580.0 if _show_commit_body else 500.0))
                    with ui.scroll("lazy_files_scroll", width=ui.FILL, height=files_sc_h):
                        with ui.column(width=ui.FILL, gap=14, pad_right=4):
                            # Staged section
                            with ui.column(width=ui.FILL, gap=8):
                                with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8):
                                    ui.badge(f"Staged ({len(staged_files)})", tone=ui.Tone.SUCCESS)
                                    ui.muted("Ready to commit")
                                if not staged_files:
                                    ui.muted("No staged files yet.")
                                for idx, sf in enumerate(staged_files):
                                    is_active = _diff_kind == "staged" and _diff_path == sf.path
                                    with ui.id_scope(f"stg_{idx}_{sf.path}"):
                                        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8):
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
                                            if ui.icon_button(ui.Icon.MINUS, tooltip="Unstage file"):
                                                ok, msg = git_unstage_file(repo_path, sf.path)
                                                _diff_kind = "worktree"
                                                _diff_path = sf.path
                                                _run_and_refresh(state, ok, msg)

                            ui.separator()

                            # Unstaged section
                            with ui.column(width=ui.FILL, gap=8):
                                with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8):
                                    ui.badge(f"Unstaged ({len(unstaged_files)})", tone=ui.Tone.WARNING)
                                    ui.muted("Modified or untracked")
                                if not unstaged_files:
                                    ui.muted("Working tree clean — switch to Commit Log to inspect history.")
                                for idx, uf in enumerate(unstaged_files):
                                    is_active = _diff_kind == "worktree" and _diff_path == uf.path
                                    st_code = "?" if uf.untracked else uf.worktree_status
                                    tone = ui.Tone.INFO if uf.untracked else ui.Tone.WARNING
                                    with ui.id_scope(f"ust_{idx}_{uf.path}"):
                                        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8):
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
                                            if ui.icon_button(ui.Icon.PLUS, tooltip="Stage file"):
                                                ok, msg = git_stage_file(repo_path, uf.path)
                                                _diff_kind = "staged"
                                                _diff_path = uf.path
                                                _run_and_refresh(state, ok, msg)
                                            if ui.icon_button(ui.Icon.TRASH, tooltip="Discard changes"):
                                                ok, msg = git_discard_file(repo_path, uf.path, untracked=uf.untracked)
                                                _run_and_refresh(state, ok, msg)

                # Spacious Commit Composer Card
                with ui.card(width=ui.FILL, pad=20, gap=12):
                    with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8):
                        ui.heading("Commit Composer", level=4)
                        ui.spacer()
                        if ui.button(
                            "Hide Body" if _show_commit_body else "Description",
                            variant=ui.ButtonVariant.GHOST,
                        ):
                            _show_commit_body = not _show_commit_body
                        if gs.recent_commits:
                            if ui.button("Undo", icon=ui.Icon.ROTATE_CCW, variant=ui.ButtonVariant.GHOST, tooltip="Soft reset HEAD~1"):
                                ok, msg = git_undo_last_commit(repo_path)
                                _run_and_refresh(state, ok, msg)

                    _commit_summary = rtl_input(
                        "lazy_commit_summary",
                        _commit_summary,
                        placeholder="Commit summary (e.g. feat: polish dashboard spacing)...",
                        clearable=True,
                        width=ui.FILL,
                    )
                    if _show_commit_body:
                        _commit_body = rtl_textarea(
                            "lazy_commit_body",
                            _commit_body,
                            placeholder="Optional extended commit description...",
                            width=ui.FILL,
                            height=72.0,
                        )
                    proj_tasks = [t for t in state.db.list_tasks(state.active_project_id) if not t["completed"]]
                    if proj_tasks:
                        _commit_task_idx = min(max(0, _commit_task_idx), len(proj_tasks) - 1)
                        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8):
                            _commit_task_idx = ui.select(
                                "lazy_commit_task_sel",
                                [t["title"][:34] for t in proj_tasks],
                                _commit_task_idx,
                                width=ui.GROW(),
                            )
                            chosen_tid = proj_tasks[_commit_task_idx]["id"]
                            if ui.button("Link [task]", icon=ui.Icon.LINK, size=ui.ControlSize.SM, variant=ui.ButtonVariant.OUTLINE):
                                marker = f"[task:{chosen_tid}]"
                                if marker not in _commit_summary:
                                    sep = " " if _commit_summary and not _commit_summary.endswith(" ") else ""
                                    _commit_summary = f"{_commit_summary}{sep}{marker}"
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

            # --- SUBPANE 1: Branches & Tags (No Card-in-Card Clutter!) ---
            elif _lazy_subpane == 1:
                with ui.card(width=ui.FILL, pad=18, gap=12):
                    ui.heading("Create Branch or Tag", level=4)
                    with ui.row(width=ui.FILL, gap=10, align=ui.Align.CENTER):
                        _new_branch_name = rtl_input(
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

                    with ui.row(width=ui.FILL, gap=10, align=ui.Align.CENTER):
                        _new_tag_name = rtl_input(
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

                with ui.scroll("lazy_branches_scroll", width=ui.FILL, height=ui.GROW()):
                    with ui.column(width=ui.FILL, gap=14, pad_bottom=8):
                        for idx, br in enumerate(gs.branches):
                            with ui.id_scope(f"br_row_{idx}_{br.name}"):
                                with ui.card(width=ui.FILL, pad=16, gap=8, selected=br.is_current):
                                    with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8):
                                        ui.badge(
                                            "HEAD" if br.is_current else ("remote" if br.is_remote else "local"),
                                            tone=ui.Tone.ACCENT if br.is_current else ui.Tone.NEUTRAL,
                                        )
                                        ui.label(br.name)
                                        ui.spacer()
                                        ui.code(br.short_sha)
                                    if br.subject:
                                        ui.muted(br.subject[:76])
                                    if not br.is_current:
                                        with ui.row(gap=8, align=ui.Align.CENTER):
                                            if ui.button("Checkout", variant=ui.ButtonVariant.SECONDARY):
                                                ok, msg = git_checkout_branch(repo_path, br.name)
                                                _run_and_refresh(state, ok, msg)
                                            if not br.is_remote:
                                                if ui.button("Merge", variant=ui.ButtonVariant.OUTLINE):
                                                    ok, msg = git_merge_branch(repo_path, br.name)
                                                    _run_and_refresh(state, ok, msg)
                                                ui.spacer()
                                                if ui.icon_button(ui.Icon.TRASH, tooltip="Delete branch"):
                                                    ok, msg = git_delete_branch(repo_path, br.name)
                                                    _run_and_refresh(state, ok, msg)

                        if gs.tags:
                            ui.muted("Tags")
                            for tidx, tg in enumerate(gs.tags):
                                with ui.id_scope(f"tg_row_{tidx}_{tg.name}"):
                                    with ui.card(width=ui.FILL, pad=14, gap=6):
                                        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8):
                                            ui.badge(f"🏷 {tg.name}", tone=ui.Tone.INFO)
                                            ui.code(tg.short_sha)
                                            ui.muted(tg.date_iso)
                                            ui.spacer()
                                            if ui.icon_button(ui.Icon.TRASH, tooltip="Delete tag"):
                                                ok, msg = git_delete_tag(repo_path, tg.name)
                                                _run_and_refresh(state, ok, msg)

            # --- SUBPANE 2: Stash Shelf (No Card-in-Card Clutter!) ---
            else:
                with ui.card(width=ui.FILL, pad=18, gap=12):
                    ui.heading("Stash Working Changes", level=4)
                    with ui.row(width=ui.FILL, gap=10, align=ui.Align.CENTER):
                        _new_stash_msg = rtl_input(
                            "lazy_stash_msg",
                            _new_stash_msg,
                            placeholder="WIP stash note...",
                            clearable=True,
                            width=ui.GROW(),
                        )
                        _stash_untracked = ui.checkbox("Untracked (-u)", _stash_untracked)
                        if ui.button("Stash", icon=ui.Icon.ARCHIVE, variant=ui.ButtonVariant.PRIMARY):
                            ok, msg = git_stash_push(repo_path, _new_stash_msg, include_untracked=_stash_untracked)
                            if ok:
                                _new_stash_msg = ""
                            _run_and_refresh(state, ok, msg)

                with ui.scroll("lazy_stash_scroll", width=ui.FILL, height=ui.GROW()):
                    with ui.column(width=ui.FILL, gap=14, pad_bottom=8):
                        if not gs.stashes:
                            with ui.card(width=ui.FILL, pad=22):
                                ui.muted("No stashes saved in this repository.")
                        for idx, st in enumerate(gs.stashes):
                            is_sel = _diff_kind == "stash" and _diff_stash_ref == st.ref
                            with ui.id_scope(f"st_row_{idx}_{st.ref}"):
                                with ui.card(width=ui.FILL, pad=16, gap=8, selected=is_sel):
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

        # ================= RIGHT PANE: Spacious Diff Inspector =================
        valid_worktree = {f.path for f in unstaged_files}
        valid_staged = {f.path for f in staged_files}
        if _diff_kind == "worktree" and _diff_path not in valid_worktree:
            _diff_path = ""
        elif _diff_kind == "staged" and _diff_path not in valid_staged:
            _diff_path = ""
        elif _diff_kind not in ("worktree", "staged", "stash"):
            _diff_kind = "worktree"
            _diff_path = ""

        if _diff_kind in ("worktree", "staged") and not _diff_path:
            if unstaged_files:
                _diff_kind = "worktree"
                _diff_path = unstaged_files[0].path
            elif staged_files:
                _diff_kind = "staged"
                _diff_path = staged_files[0].path

        with ui.card(width=ui.GROW(58), height=ui.FILL, pad=20, gap=14):
            switcher_entries: list[tuple[str, str, str]] = []
            if _diff_kind in ("worktree", "staged"):
                for sf in staged_files:
                    switcher_entries.append(("staged", f"Staged:{sf.index_status}", sf.path))
                for uf in unstaged_files:
                    st_c = "?" if uf.untracked else uf.worktree_status
                    switcher_entries.append(("worktree", f"Modified:{st_c}", uf.path))

            with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=10):
                ui.icon(ui.Icon.CODE, size=18, color=ui.Color.ACCENT)
                if _diff_kind == "staged":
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

            # Single-row File Switcher (Prev | Dropdown of ALL files | Next) BEFORE computing diff text
            if switcher_entries:
                picked = _draw_file_switcher_bar(
                    f"lazy_fsw_{_diff_kind}",
                    switcher_entries,
                    f"{_diff_kind}:{_diff_path}",
                )
                if picked is not None:
                    new_k, _, new_p = picked
                    _diff_kind = new_k
                    _diff_path = new_p
                    _request_repaint()

            old_txt, new_txt, d_lang = "", "", ""
            old_lbl, new_lbl = "Before", "After"
            if _diff_kind == "staged" and _diff_path:
                old_txt, new_txt, d_lang = git_file_diff_pair(repo_path, _diff_path, staged=True)
                old_lbl, new_lbl = f"HEAD:{_diff_path}", f"Index:{_diff_path}"
            elif _diff_kind == "worktree" and _diff_path:
                old_txt, new_txt, d_lang = git_file_diff_pair(repo_path, _diff_path, staged=False)
                old_lbl, new_lbl = f"Index:{_diff_path}", f"Worktree:{_diff_path}"
            elif _diff_kind == "stash" and _diff_stash_ref:
                old_txt, new_txt = git_stash_diff_pair(repo_path, _diff_stash_ref)
                d_lang = "diff"
                old_lbl, new_lbl = f"{_diff_stash_ref} Summary", f"{_diff_stash_ref} Patch"

            if old_txt or new_txt:
                dv_id = f"lazy_dv_{_diff_kind}_{_diff_stash_ref}_{_diff_path}"
                diff_h = max(340.0, vh - (325.0 if switcher_entries else 275.0))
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
                    gap=10,
                ):
                    ui.icon(ui.Icon.CHECK, size=28, color=ui.Color.SUCCESS)
                    ui.muted("Working tree is clean — open Commit Log to inspect commit diffs.")


# ---------------------------------------------------------------------------
# TAB 1: Commit Log (Branch Lanes + Spacious Commit Diff Inspector, Open Gap)
# ---------------------------------------------------------------------------

def _draw_commit_log_tab(state: HibiState, repo_path: str) -> None:
    global _cg_selected_idx, _cg_selected_file, _diff_side_by_side

    gs = state.git_stats
    commits_payload = gs.commit_graph_rows[:120]
    vh = _viewport_h()

    if not commits_payload or not gs.recent_commits:
        with ui.card(width=ui.FILL, pad=24):
            ui.muted("No commits found in repository.")
        return

    if _cg_selected_idx >= len(gs.recent_commits):
        _cg_selected_idx = 0

    with ui.row(width=ui.FILL, height=ui.GROW(), gap=24, align=ui.Align.STRETCH):
        # Left Card: Commit History & Branch Lanes
        with ui.card(width=490, height=ui.FILL, pad=20, gap=14):
            with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=10):
                ui.icon(ui.Icon.GIT_BRANCH, size=18, color=ui.Color.ACCENT)
                ui.heading(tr(state, "commit_log"), level=4)
                ui.spacer()
                ui.badge(f"{len(gs.recent_commits)} commits", tone=ui.Tone.NEUTRAL)

            prev_idx = _cg_selected_idx
            cg_h = max(320.0, vh - 270.0)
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

        # Right Card: Selected Commit Details + File Switcher + Diff Viewer
        sel_cm = gs.recent_commits[_cg_selected_idx]
        changed = git_commit_files(repo_path, sel_cm.full_sha)
        valid_paths = {p for _, p in changed}
        if changed and _cg_selected_file not in valid_paths:
            _cg_selected_file = changed[0][1]

        with ui.card(width=ui.GROW(), height=ui.FILL, pad=20, gap=14):
            with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=10):
                ui.code(sel_cm.sha)
                if sel_cm.refs:
                    ui.badge(sel_cm.refs[:30], tone=ui.Tone.ACCENT)
                ui.label(sel_cm.subject[:54])
                ui.spacer()
                mode_idx = 0 if _diff_side_by_side else 1
                _diff_side_by_side = (
                    ui.segmented("cg_diff_mode", ["Split", "Inline"], mode_idx) == 0
                )

            with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=10, wrap=True):
                ui.muted(f"{sel_cm.author} · {sel_cm.date_iso} · {len(changed)} file(s) changed")
                from ..workspace import commit_task_ids
                for ref_tid in commit_task_ids(sel_cm.subject):
                    linked_t = state.db.get_task(ref_tid)
                    lbl = f"Task: {linked_t['title'][:24]}" if linked_t else f"[task:{ref_tid[:8]}]"
                    with ui.id_scope(f"cg_tref_{sel_cm.sha}_{ref_tid}"):
                        if ui.button(lbl, icon=ui.Icon.CHECK, size=ui.ControlSize.SM, variant=ui.ButtonVariant.SECONDARY):
                            state.selected_task_id = ref_tid
                            state.tasks_tab = 0
                            state.current_view = "tasks"
                ui.spacer()
                with ui.id_scope(f"cg_act_{sel_cm.sha}"):
                    if ui.button("Cherry-pick", variant=ui.ButtonVariant.OUTLINE):
                        ok, msg = git_cherry_pick(repo_path, sel_cm.full_sha)
                        _run_and_refresh(state, ok, msg)
                    if ui.button("Revert", variant=ui.ButtonVariant.GHOST):
                        ok, msg = git_revert_commit(repo_path, sel_cm.full_sha)
                        _run_and_refresh(state, ok, msg)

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
                dv_h = max(280.0, vh - 355.0)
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


# ---------------------------------------------------------------------------
# TAB 2: Git Blame Inspector + Interactive Git Console
# ---------------------------------------------------------------------------

def _draw_blame_and_console_tab(state: HibiState, project_id: str, repo_path: str) -> None:
    global _blame_file_idx

    gs = state.git_stats
    vh = _viewport_h()
    term = _ensure_terminal(repo_path, project_id)

    with ui.column(width=ui.FILL, height=ui.GROW(), gap=22):
        with ui.card(width=ui.FILL, height=ui.GROW(), pad=20, gap=14):
            with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=12):
                ui.icon(ui.Icon.CODE, size=18, color=ui.Color.ACCENT)
                ui.heading("Git Blame Inspector", level=4)
                if gs.tracked_files:
                    if _blame_file_idx >= len(gs.tracked_files):
                        _blame_file_idx = 0
                    _blame_file_idx = ui.combobox(
                        "git_blame_file_cb",
                        gs.tracked_files,
                        _blame_file_idx,
                        width=420,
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
                        height=max(250.0, vh - 525.0),
                        lang=b_lang or "",
                        now=now_ts,
                    )
                else:
                    ui.muted(f"Unable to blame {target_file} (binary or uncommitted).")
            else:
                ui.muted("No tracked files in repository yet.")

        with ui.card(width=ui.FILL, pad=20, gap=12):
            with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=10):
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

            t_res = ui.terminal("hibi_git_term", term, width=ui.FILL, height=185.0, prompt="git> ")
            if t_res.command and t_res.command.strip():
                cmd = t_res.command.strip()
                term.write(f"\x1b[1;32m$ git {cmd.removeprefix('git ').strip()}\x1b[0m\n")
                ok, out = git_run_subcommand(repo_path, cmd)
                color_prefix = "" if ok else "\x1b[31m"
                color_reset = "" if ok else "\x1b[0m"
                term.write(f"{color_prefix}{out}{color_reset}\n")
                state.refresh_git()
