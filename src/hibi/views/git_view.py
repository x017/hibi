"""Git Workbench — Full LazyGit Route with Hunk/Line Staging, Inline Diff Code Editor,
Merge Conflict Resolver, Interactive Commit Reword/Squash/Fixup/Drop, Reflog, Worktrees & Remotes.
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import nexa as ui
from nexa._context_var import get_current_ui

from ..git_info import (
    GitConflictBlock,
    GitDiffHunk,
    GitStatusFile,
    compute_diff_hunks,
    detect_lang,
    git_amend_extend_head,
    git_checkout_branch,
    git_checkout_commit,
    git_cherry_pick,
    git_commit,
    git_commit_file_diff_pair,
    git_commit_files,
    git_commit_message,
    git_conflict_stages,
    git_create_branch,
    git_create_tag,
    git_delete_branch,
    git_delete_tag,
    git_discard_file,
    git_discard_hunk,
    git_fast_forward_branch,
    git_fetch,
    git_file_blame,
    git_file_diff_pair,
    git_merge_branch,
    git_pull,
    git_push,
    git_rebase_onto,
    git_remote_add,
    git_remote_remove,
    git_remote_set_url,
    git_rename_branch,
    git_reset_to_commit,
    git_resolve_conflict_side,
    git_revert_commit,
    git_reword_commit,
    git_rewrite_commit,
    git_run_subcommand,
    git_sequencer_action,
    git_stage_all,
    git_stage_file,
    git_stage_hunk,
    git_stash_apply,
    git_stash_branch,
    git_stash_diff_pair,
    git_stash_drop,
    git_stash_pop,
    git_stash_push,
    git_undo_last_commit,
    git_unstage_all,
    git_unstage_file,
    git_unstage_hunk,
    git_worktree_add,
    git_worktree_prune,
    git_worktree_remove,
    git_write_worktree_file,
    parse_conflict_blocks,
    resolve_all_conflicts,
    resolve_conflict_block,
)
from ..i18n import rtl_input, rtl_textarea, tr
from ..state import HibiState

# --- View State (preserving public module attributes used by tests) ---
_lazy_subpane: int = 0          # 0=Files, 1=Branches & Tags, 2=Stashes
_diff_side_by_side: bool = True
_diff_kind: str = "worktree"    # "worktree" | "staged" | "stash" | "conflict"
_diff_path: str = ""
_diff_stash_ref: str = ""

# Hunk & Line-level staging state
_active_hunk_idx: int = 0
_active_hunk_target: str = ""
_line_stage_open: bool = False
_selected_hunk_lines: set[int] = set()

# Inline Diff Code Editor state (0=Diff Only, 1=Split Diff+Editor, 2=Inline Editor)
_editor_mode: int = 0
_editor_buf: str = ""
_editor_disk_snapshot: str = ""
_editor_key: tuple[str, str] = ("", "")
_editor_find_query: str = ""
_pending_editor_goto_line: int = 0

# Merge Conflict Resolver state
_conflict_view_mode: int = 0    # 0=Block Diff + Editor, 1=Full Ours vs Theirs, 2=Editor Only
_conflict_idx: int = 0
_conflict_buf: str = ""
_conflict_disk_snapshot: str = ""
_conflict_key: tuple[str, str] = ("", "")
_pending_conflict_goto_line: int = 0

# Commit Composer state
_commit_summary: str = ""
_commit_body: str = ""
_commit_amend: bool = False
_show_commit_body: bool = False
_commit_task_idx: int = 0

# Branch / Tag / Stash state
_new_branch_name: str = ""
_new_tag_name: str = ""
_pull_rebase: bool = False
_branch_rename_target: str = ""
_branch_rename_value: str = ""
_force_delete_branches: bool = False

_new_stash_msg: str = ""
_stash_untracked: bool = True
_stash_staged_only: bool = False
_stash_keep_index: bool = False
_stash_branch_target: str = ""
_stash_branch_name: str = ""

# Commit Log & Interactive History Rewrite state
_cg_selected_idx: int = 0
_cg_selected_file: str = ""
_cg_filter_query: str = ""
_cg_reword_sha: str = ""
_cg_reword_summary: str = ""
_cg_reword_body: str = ""
_cg_branch_tag_open: bool = False
_cg_new_ref_name: str = ""
_cg_reset_mode_idx: int = 1     # 0=soft, 1=mixed, 2=hard

# Blame & Console state
_blame_file_idx: int = 0
_term_state: Optional[ui.TerminalBuffer] = None
_term_project_id: str = ""

# Reflog, Worktrees & Remotes state
_recovery_subpane: int = 0      # 0=Reflog, 1=Worktrees, 2=Remotes
_reflog_selected_idx: int = 0
_reflog_selected_file: str = ""
_reflog_reset_mode_idx: int = 1
_reflog_new_branch: str = ""

_wt_new_path: str = ""
_wt_new_branch: str = ""
_wt_create_branch: bool = True
_wt_force_remove: bool = False

_rem_name: str = ""
_rem_url: str = ""

# LazyGit Shortcut Cheatsheet Dialog
_keymap_dialog_open: bool = False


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
    global _editor_key, _conflict_key
    _editor_key = ("", "")
    _conflict_key = ("", "")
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


def _sync_inline_editor_buffer(repo_path: str, file_path: str) -> None:
    """Ensure ``_editor_buf`` holds the latest worktree contents for ``(repo_path, file_path)``."""
    global _editor_buf, _editor_disk_snapshot, _editor_key
    if not file_path:
        return
    key = (repo_path, file_path)
    if _editor_key != key:
        _, wt_txt, _ = git_file_diff_pair(repo_path, file_path, staged=False)
        _editor_buf = wt_txt
        _editor_disk_snapshot = wt_txt
        _editor_key = key


def _sync_conflict_buffer(repo_path: str, file_path: str, wt_txt: str) -> None:
    global _conflict_buf, _conflict_disk_snapshot, _conflict_key, _conflict_idx
    key = (repo_path, file_path)
    if _conflict_key != key:
        _conflict_buf = wt_txt
        _conflict_disk_snapshot = wt_txt
        _conflict_key = key
        _conflict_idx = 0


def _open_inline_editor_at(repo_path: str, file_path: str, line_1based: int = 1, split_diff: bool = True) -> None:
    global _diff_kind, _diff_path, _editor_mode, _pending_editor_goto_line
    if not file_path:
        return
    if _diff_kind not in ("worktree", "staged"):
        _diff_kind = "worktree"
    _diff_path = file_path
    _editor_mode = 1 if split_diff else 2
    _sync_inline_editor_buffer(repo_path, file_path)
    _pending_editor_goto_line = max(1, line_1based)
    _request_repaint()


def _draw_file_switcher_bar(
    scope_id: str,
    file_entries: list[tuple[str, str, str]],
    active_key: str,
) -> Optional[tuple[str, str, str]]:
    """Render a single-row Prev | Select-All-Files | Next file switcher bar."""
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


def _handle_lazygit_shortcuts(state: HibiState, repo_path: str) -> None:
    """Handle single-key LazyGit bindings when no input/editor widget owns keyboard focus."""
    global _keymap_dialog_open, _active_hunk_idx, _editor_mode, _pending_editor_goto_line
    global _diff_kind, _diff_path, _cg_selected_idx, _cg_selected_file
    global _reflog_selected_idx, _reflog_selected_file

    try:
        ctx = get_current_ui()
    except Exception:
        ctx = None
    if ctx is None or state.cmd_palette_open:
        return

    # Ctrl+S saves active Git inline or conflict buffer even while focused inside code_editor!
    if state.trigger_save_git_editor:
        state.trigger_save_git_editor = False
        if state.git_tab == 0 and _diff_path:
            if _diff_kind == "conflict" and _conflict_key == (repo_path, _diff_path):
                ok, msg = git_write_worktree_file(repo_path, _diff_path, _conflict_buf, stage=False)
                _run_and_refresh(state, ok, msg)
                return
            if _editor_mode in (1, 2) and _editor_key == (repo_path, _diff_path):
                ok, msg = git_write_worktree_file(repo_path, _diff_path, _editor_buf, stage=False)
                _run_and_refresh(state, ok, msg)
                return

    if ctx.wants_keyboard or _keymap_dialog_open:
        if _keymap_dialog_open and ctx.shortcut(ui.Mod.NONE, ui.Key.ESCAPE):
            _keymap_dialog_open = False
        return

    if ctx.shortcut(ui.Mod.SHIFT, ui.Key.SLASH):
        _keymap_dialog_open = not _keymap_dialog_open
        return

    if ctx.shortcut(ui.Mod.NONE, ui.Key.F):
        state.start_git_op("fetch")
        return
    if ctx.shortcut(ui.Mod.SHIFT, ui.Key.P):
        state.start_git_op("push")
        return

    gs = state.git_stats
    if state.git_tab == 0 and _lazy_subpane == 0:
        conflicted = [f for f in gs.status_files if f.conflicted]
        staged = [f for f in gs.status_files if f.staged]
        unstaged = [f for f in gs.status_files if f.has_unstaged]
        ordered: list[tuple[str, GitStatusFile]] = (
            [("conflict", f) for f in conflicted]
            + [("staged", f) for f in staged]
            + [("worktree", f) for f in unstaged]
        )

        if ordered and (ctx.shortcut(ui.Mod.NONE, ui.Key.J) or ctx.shortcut(ui.Mod.NONE, ui.Key.K)):
            delta = 1 if ctx.key_pressed(ui.Key.J) else -1
            cur_i = 0
            for idx, (k, sf) in enumerate(ordered):
                if k == _diff_kind and sf.path == _diff_path:
                    cur_i = idx
                    break
            nk, nsf = ordered[(cur_i + delta) % len(ordered)]
            _diff_kind = nk
            _diff_path = nsf.path
            _active_hunk_idx = 0
            _request_repaint()
            return

        if _diff_path and _diff_kind in ("worktree", "staged"):
            if ctx.shortcut(ui.Mod.NONE, ui.Key.SPACE):
                if _diff_kind == "worktree":
                    ok, msg = git_stage_file(repo_path, _diff_path)
                    _diff_kind = "staged"
                else:
                    ok, msg = git_unstage_file(repo_path, _diff_path)
                    _diff_kind = "worktree"
                _run_and_refresh(state, ok, msg)
                return

            if ctx.shortcut(ui.Mod.NONE, ui.Key.N) or ctx.shortcut(ui.Mod.NONE, ui.Key.PERIOD):
                _active_hunk_idx += 1
                _request_repaint()
                return
            if ctx.shortcut(ui.Mod.NONE, ui.Key.B) or ctx.shortcut(ui.Mod.NONE, ui.Key.COMMA):
                _active_hunk_idx = max(0, _active_hunk_idx - 1)
                _request_repaint()
                return

            if ctx.shortcut(ui.Mod.NONE, ui.Key.S) and _diff_kind == "worktree":
                ok, msg = git_stage_hunk(repo_path, _diff_path, _active_hunk_idx)
                _run_and_refresh(state, ok, msg)
                return
            if ctx.shortcut(ui.Mod.NONE, ui.Key.U) and _diff_kind == "staged":
                ok, msg = git_unstage_hunk(repo_path, _diff_path, _active_hunk_idx)
                _run_and_refresh(state, ok, msg)
                return
            if ctx.shortcut(ui.Mod.NONE, ui.Key.E):
                if _editor_mode == 0:
                    old_t, new_t, _ = git_file_diff_pair(repo_path, _diff_path, staged=(_diff_kind == "staged"))
                    hunks = compute_diff_hunks(old_t, new_t)
                    ln = (hunks[_active_hunk_idx].new_start + 1) if 0 <= _active_hunk_idx < len(hunks) else 1
                    _open_inline_editor_at(repo_path, _diff_path, line_1based=ln, split_diff=True)
                else:
                    _editor_mode = 0
                    _request_repaint()
                return

    elif state.git_tab == 1 and gs.recent_commits:
        if ctx.shortcut(ui.Mod.NONE, ui.Key.J):
            _cg_selected_idx = min(len(gs.recent_commits) - 1, _cg_selected_idx + 1)
            _cg_selected_file = ""
            _request_repaint()
        elif ctx.shortcut(ui.Mod.NONE, ui.Key.K):
            _cg_selected_idx = max(0, _cg_selected_idx - 1)
            _cg_selected_file = ""
            _request_repaint()

    elif state.git_tab == 3 and gs.reflog:
        if ctx.shortcut(ui.Mod.NONE, ui.Key.J):
            _reflog_selected_idx = min(len(gs.reflog) - 1, _reflog_selected_idx + 1)
            _reflog_selected_file = ""
            _request_repaint()
        elif ctx.shortcut(ui.Mod.NONE, ui.Key.K):
            _reflog_selected_idx = max(0, _reflog_selected_idx - 1)
            _reflog_selected_file = ""
            _request_repaint()


def _git_banners_extra_h(state: HibiState) -> float:
    extra = 76.0 if state.git_stats.sequencer.active else 0.0
    if state.git_job is not None:
        extra += 78.0
    elif state.git_last_sync is not None:
        extra += 52.0
    return extra


def _draw_git_transfer_banner(state: HibiState) -> None:
    """Render live non-blocking Pull / Push / Fetch spinner, shimmer stage, and progress bar."""
    if state.git_job is not None:
        snap = state.git_job.snapshot()
        kind = snap["kind"]
        pct = snap["progress"]
        if kind in ("pull", "fetch"):
            sp_style = ui.SpinnerStyle.DOWNLOAD
            badge_lbl = "⬇ PULL" if kind == "pull" else "⬇ FETCH"
        elif "push" in kind:
            sp_style = ui.SpinnerStyle.UPLOAD
            badge_lbl = "⬆ PUSH"
        else:
            sp_style = ui.SpinnerStyle.ORBIT
            badge_lbl = "⟳ SYNC"

        with ui.card(width=ui.FILL, pad=14, gap=8, border_color=ui.Color.ACCENT):
            with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=10):
                ui.spinner(size=20.0, style=sp_style, color=ui.Color.ACCENT)
                ui.badge(badge_lbl, tone=ui.Tone.ACCENT)
                ui.shimmer_text(f"{snap['title']}  ·  {snap['stage_text']}")
                ui.spacer()
                if pct is not None:
                    ui.badge(f"{int(pct * 100)}%", tone=ui.Tone.INFO)
                ui.muted(f"{snap['elapsed']:.1f}s")
                if ui.button(
                    "Cancel",
                    icon=ui.Icon.X,
                    size=ui.ControlSize.SM,
                    variant=ui.ButtonVariant.GHOST,
                    disabled=bool(snap["cancelled"]),
                ):
                    state.cancel_git_op()

            ui.progress(
                value=pct if pct is not None else 0.0,
                indeterminate=(pct is None),
                tone=ui.Tone.ACCENT,
                height=5.0,
                width=ui.FILL,
            )
        return

    if state.git_last_sync is not None:
        kind, ok, _, msg = state.git_last_sync
        tone = ui.Tone.SUCCESS if ok else ui.Tone.DANGER
        col = ui.Color.SUCCESS if ok else ui.Color.DANGER
        with ui.card(width=ui.FILL, pad=12, gap=6, border_color=col):
            with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=10):
                ui.icon(ui.Icon.CIRCLE_CHECK if ok else ui.Icon.CIRCLE_ALERT, size=17, color=col)
                ui.badge(f"{kind.upper()} {'DONE' if ok else 'FAILED'}", tone=tone)
                ui.label(msg[:96])
                ui.spacer()
                if ui.icon_button(ui.Icon.X, tooltip="Dismiss"):
                    state.git_last_sync = None


def _draw_sequencer_banner(state: HibiState, repo_path: str, conflict_count: int) -> None:
    seq = state.git_stats.sequencer
    if not seq.active:
        return

    tone = ui.Tone.DANGER if conflict_count > 0 else ui.Tone.WARNING
    with ui.card(width=ui.FILL, pad=16, gap=10, border_color=ui.Color.DANGER if conflict_count else ui.Color.WARNING):
        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=10, wrap=True):
            ui.icon(ui.Icon.TRIANGLE_ALERT, size=18, color=ui.Color.DANGER if conflict_count else ui.Color.WARNING)
            ui.badge(seq.operation.upper(), tone=tone)
            ui.label(seq.label or f"{seq.operation.capitalize()} in progress")
            if conflict_count > 0:
                ui.badge(f"{conflict_count} unresolved conflict(s)", tone=ui.Tone.DANGER)
            else:
                ui.badge("All conflicts resolved — ready to continue", tone=ui.Tone.SUCCESS)
            ui.spacer()

            with ui.id_scope(f"seq_bar_{seq.operation}"):
                if seq.operation != "bisect":
                    if ui.button(
                        "Continue",
                        icon=ui.Icon.PLAY,
                        variant=ui.ButtonVariant.PRIMARY,
                        disabled=conflict_count > 0,
                    ):
                        ok, msg = git_sequencer_action(repo_path, "continue")
                        _run_and_refresh(state, ok, msg)
                    if seq.operation in ("rebase", "cherry-pick", "revert"):
                        if ui.button("Skip", icon=ui.Icon.SKIP_FORWARD, variant=ui.ButtonVariant.OUTLINE):
                            ok, msg = git_sequencer_action(repo_path, "skip")
                            _run_and_refresh(state, ok, msg)
                if ui.button(
                    "Reset Bisect" if seq.operation == "bisect" else "Abort",
                    icon=ui.Icon.X,
                    variant=ui.ButtonVariant.GHOST,
                ):
                    ok, msg = git_sequencer_action(repo_path, "abort")
                    _run_and_refresh(state, ok, msg)


def _draw_keymap_dialog() -> None:
    global _keymap_dialog_open
    if not _keymap_dialog_open:
        return
    with ui.dialog("LazyGit Keyboard Shortcuts", _keymap_dialog_open, width=560) as dlg:
        if not dlg.open:
            _keymap_dialog_open = False
            return
        rows = [
            ("j / k", "Move down / up through files, commits, or reflog"),
            ("Space", "Stage or unstage selected file"),
            ("n / b  (or . / ,)", "Next / previous diff hunk"),
            ("s / u", "Stage active hunk (worktree) / Unstage active hunk (staged)"),
            ("e", "Toggle Inline Diff Code Editor jumped to active hunk"),
            ("Ctrl+S", "Save active Inline Diff Editor or Conflict Resolver buffer"),
            ("f / Shift+P", "Fetch all remotes / Push current branch"),
            ("?", "Open or close this shortcuts reference"),
        ]
        with ui.column(width=ui.FILL, gap=10, pad_y=6):
            for key_lbl, desc in rows:
                with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=12):
                    ui.code(key_lbl)
                    ui.spacer()
                    ui.muted(desc)
        with ui.dialog_footer():
            if ui.button("Close", variant=ui.ButtonVariant.PRIMARY):
                _keymap_dialog_open = False


def draw_git_view(state: HibiState) -> None:
    global _pull_rebase, _keymap_dialog_open

    proj = state.active_project
    if not proj:
        return
    gs = state.git_stats
    repo_path = proj["repo_path"]
    gh_url = proj.get("github_url", "") or gs.remote_url

    if state.git_tab > 3 or state.git_tab < 0:
        state.git_tab = 0

    if gs.valid:
        _handle_lazygit_shortcuts(state, repo_path)

    conflicted_cnt = sum(1 for f in gs.status_files if f.conflicted)
    staged_cnt = sum(1 for f in gs.status_files if f.staged)
    unstaged_cnt = sum(1 for f in gs.status_files if f.has_unstaged)

    with (
        ui.scroll("git_scroll", width=ui.FILL, height=ui.FILL),
        ui.column(width=ui.FILL, pad=28, gap=16, direction=state.direction),
    ):
        # --- Top Header ---
        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=10):
            with ui.column(gap=4, width=ui.GROW()):
                ui.heading(f"{proj['name']} — {tr(state, 'nav_git')}", level=2)
                with ui.row(align=ui.Align.CENTER, gap=8, wrap=True):
                    if gs.valid:
                        ui.badge(f"⎇ {gs.branch}", tone=ui.Tone.ACCENT)
                        if gs.ahead or gs.behind:
                            ui.badge(f"↑{gs.ahead} ↓{gs.behind}", tone=ui.Tone.INFO)
                        if conflicted_cnt:
                            ui.badge(f"⚡ {conflicted_cnt} conflict(s)", tone=ui.Tone.DANGER)
                        if staged_cnt or unstaged_cnt:
                            ui.badge(
                                f"+{staged_cnt} staged · ~{unstaged_cnt} unstaged",
                                tone=ui.Tone.WARNING,
                            )
                        elif not conflicted_cnt:
                            ui.badge("Clean", tone=ui.Tone.SUCCESS)
                    ui.muted(repo_path)

            active_job = state.git_job.snapshot() if state.git_job is not None else None
            busy_kind = active_job["kind"] if active_job is not None else ""
            job_running = active_job is not None

            if gs.valid:
                if ui.button(
                    "Fetching…" if busy_kind == "fetch" else "Fetch",
                    icon=ui.Icon.DOWNLOAD,
                    variant=ui.ButtonVariant.OUTLINE,
                    loading=(busy_kind == "fetch"),
                    disabled=(job_running and busy_kind != "fetch"),
                ):
                    state.start_git_op("fetch")
                pull_lbl = "Pulling…" if busy_kind == "pull" else ("Pull (Rebase)" if _pull_rebase else "Pull")
                if ui.button(
                    pull_lbl,
                    icon=ui.Icon.ARROW_DOWN,
                    variant=ui.ButtonVariant.OUTLINE,
                    loading=(busy_kind == "pull"),
                    disabled=(job_running and busy_kind != "pull"),
                ):
                    state.start_git_op("pull", rebase=_pull_rebase)
                is_pushing = busy_kind in ("push", "push_upstream")
                if ui.button(
                    "Pushing…" if is_pushing else "Push",
                    icon=ui.Icon.UPLOAD,
                    variant=ui.ButtonVariant.SECONDARY,
                    loading=is_pushing,
                    disabled=(job_running and not is_pushing),
                ):
                    state.start_git_op("push")
                if gs.ahead > 0 and gs.behind > 0:
                    if ui.button(
                        "Pushing…" if busy_kind == "force_push" else "Force-Lease",
                        icon=ui.Icon.SHIELD,
                        variant=ui.ButtonVariant.GHOST,
                        loading=(busy_kind == "force_push"),
                        disabled=(job_running and busy_kind != "force_push"),
                        tooltip="git push --force-with-lease",
                    ):
                        state.start_git_op("force_push")
            if gh_url:
                if ui.button("Remote", icon=ui.Icon.EXTERNAL_LINK, variant=ui.ButtonVariant.GHOST):
                    ui.open_url(gh_url)
            if gs.valid:
                if ui.icon_button(ui.Icon.KEYBOARD, tooltip="LazyGit Shortcuts (?)"):
                    _keymap_dialog_open = True
            if ui.button(
                "Refreshing…" if busy_kind == "refresh" else "Refresh",
                icon=ui.Icon.REFRESH_CW,
                variant=ui.ButtonVariant.GHOST,
                loading=(busy_kind == "refresh"),
                disabled=(job_running and busy_kind != "refresh"),
            ):
                if gs.valid:
                    state.start_git_op("refresh")
                else:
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

        if state.git_console_events:
            term_buf = _ensure_terminal(repo_path, proj["id"])
            for cmd_disp, ev_ok, ev_body in state.git_console_events:
                term_buf.write(f"\x1b[1;32m$ {cmd_disp}\x1b[0m\n")
                col_pre = "" if ev_ok else "\x1b[31m"
                col_rst = "" if ev_ok else "\x1b[0m"
                term_buf.write(f"{col_pre}{ev_body}{col_rst}\n")
            state.git_console_events.clear()

        _draw_git_transfer_banner(state)
        _draw_sequencer_banner(state, repo_path, conflicted_cnt)
        _draw_keymap_dialog()

        tab_labels = [
            tr(state, "git_changes"),
            tr(state, "commit_log"),
            tr(state, "blame_console"),
            tr(state, "reflog_worktrees"),
        ]
        state.git_tab = ui.tabs("git_workbench_tabs", tab_labels, state.git_tab)

        if state.git_tab == 0:
            _draw_changes_and_branches_tab(state, repo_path)
        elif state.git_tab == 1:
            _draw_commit_log_tab(state, repo_path)
        elif state.git_tab == 2:
            _draw_blame_and_console_tab(state, proj["id"], repo_path)
        else:
            _draw_reflog_and_worktrees_tab(state, repo_path)


# ---------------------------------------------------------------------------
# TAB 0: Changes, Branches & Stashes + Hunk Staging / Inline Diff Editor / Conflict Studio
# ---------------------------------------------------------------------------

def _draw_changes_and_branches_tab(state: HibiState, repo_path: str) -> None:
    global _lazy_subpane, _diff_side_by_side
    global _diff_kind, _diff_path, _diff_stash_ref
    global _active_hunk_idx, _line_stage_open, _selected_hunk_lines
    global _commit_summary, _commit_body, _commit_amend, _show_commit_body, _commit_task_idx
    global _new_branch_name, _new_tag_name, _pull_rebase, _branch_rename_target, _branch_rename_value, _force_delete_branches
    global _new_stash_msg, _stash_untracked, _stash_staged_only, _stash_keep_index, _stash_branch_target, _stash_branch_name

    gs = state.git_stats
    conflicted_files = [f for f in gs.status_files if f.conflicted]
    staged_files = [f for f in gs.status_files if f.staged]
    unstaged_files = [f for f in gs.status_files if f.has_unstaged]
    vh = _viewport_h()
    seq_extra = _git_banners_extra_h(state)
    if _lazy_subpane > 2 or _lazy_subpane < 0:
        _lazy_subpane = 0

    pane_h = max(560.0, vh - 235.0 - seq_extra)
    with ui.row(width=ui.FILL, height=pane_h, gap=24, align=ui.Align.STRETCH):
        # ================= LEFT PANE: Files / Branches / Stashes =================
        with ui.column(width=ui.GROW(40), height=ui.FILL, gap=14):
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
                    if conflicted_files:
                        _diff_kind = "conflict"
                        _diff_path = conflicted_files[0].path
                    elif unstaged_files:
                        _diff_kind = "worktree"
                        _diff_path = unstaged_files[0].path
                    elif staged_files:
                        _diff_kind = "staged"
                        _diff_path = staged_files[0].path
                elif _lazy_subpane == 2 and gs.stashes:
                    _diff_kind = "stash"
                    _diff_stash_ref = gs.stashes[0].ref
                _request_repaint()

            # --- SUBPANE 0: Working Tree, Conflicts, Index & Commit Composer ---
            if _lazy_subpane == 0:
                with ui.card(width=ui.FILL, height=ui.GROW(), pad=18, gap=12):
                    with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8):
                        ui.icon(ui.Icon.GIT_BRANCH, size=16, color=ui.Color.ACCENT)
                        ui.heading("Working Tree & Index", level=4)
                        ui.spacer()
                        if unstaged_files:
                            if ui.button("Stage All", icon=ui.Icon.PLUS, size=ui.ControlSize.SM, variant=ui.ButtonVariant.SECONDARY):
                                ok, msg = git_stage_all(repo_path)
                                if ok and gs.status_files:
                                    _diff_kind = "staged"
                                    _diff_path = gs.status_files[0].path
                                _run_and_refresh(state, ok, msg)
                        if staged_files:
                            if ui.button("Unstage All", size=ui.ControlSize.SM, variant=ui.ButtonVariant.GHOST):
                                ok, msg = git_unstage_all(repo_path)
                                if ok and gs.status_files:
                                    _diff_kind = "worktree"
                                    _diff_path = gs.status_files[0].path
                                _run_and_refresh(state, ok, msg)

                    files_sc_h = max(145.0, vh - (590.0 if _show_commit_body else 510.0) - seq_extra)
                    with ui.scroll("lazy_files_scroll", width=ui.FILL, height=files_sc_h):
                        with ui.column(width=ui.FILL, gap=12, pad_right=4):
                            # Conflicted files section (auto-surfaces on merge/rebase/cherry-pick conflicts)
                            if conflicted_files:
                                with ui.column(width=ui.FILL, gap=8):
                                    with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8):
                                        ui.badge(f"Conflicts ({len(conflicted_files)})", tone=ui.Tone.DANGER)
                                        ui.muted("Click a file to open Conflict Resolver")
                                    for idx, cf in enumerate(conflicted_files):
                                        is_active = _diff_kind == "conflict" and _diff_path == cf.path
                                        with ui.id_scope(f"cnf_{idx}_{cf.path}"):
                                            with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=6):
                                                ui.badge(cf.status, tone=ui.Tone.DANGER)
                                                if ui.button(
                                                    cf.path,
                                                    variant=ui.ButtonVariant.SECONDARY if is_active else ui.ButtonVariant.GHOST,
                                                    selected=is_active,
                                                    width=ui.GROW(),
                                                ):
                                                    _diff_kind = "conflict"
                                                    _diff_path = cf.path
                                                    _request_repaint()
                                                if ui.button("Ours", size=ui.ControlSize.SM, variant=ui.ButtonVariant.OUTLINE, tooltip="Checkout --ours & mark resolved"):
                                                    ok, msg = git_resolve_conflict_side(repo_path, cf.path, "ours")
                                                    _run_and_refresh(state, ok, msg)
                                                if ui.button("Theirs", size=ui.ControlSize.SM, variant=ui.ButtonVariant.OUTLINE, tooltip="Checkout --theirs & mark resolved"):
                                                    ok, msg = git_resolve_conflict_side(repo_path, cf.path, "theirs")
                                                    _run_and_refresh(state, ok, msg)
                                ui.separator()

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
                                                _active_hunk_idx = 0
                                                _request_repaint()
                                            if ui.icon_button(ui.Icon.PENCIL, tooltip="Edit file in Inline Editor"):
                                                _open_inline_editor_at(repo_path, sf.path, line_1based=1)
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
                                if not unstaged_files and not conflicted_files:
                                    ui.muted("Working tree clean — switch to Commit Log to inspect history.")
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
                                                _active_hunk_idx = 0
                                                _request_repaint()
                                            if ui.icon_button(ui.Icon.PENCIL, tooltip="Edit file in Inline Editor"):
                                                _open_inline_editor_at(repo_path, uf.path, line_1based=1)
                                            if ui.icon_button(ui.Icon.PLUS, tooltip="Stage file"):
                                                ok, msg = git_stage_file(repo_path, uf.path)
                                                _diff_kind = "staged"
                                                _diff_path = uf.path
                                                _run_and_refresh(state, ok, msg)
                                            if not uf.untracked and ui.icon_button(ui.Icon.ARCHIVE, tooltip="Stash this file"):
                                                ok, msg = git_stash_push(repo_path, f"file: {uf.path}", include_untracked=False, file_path=uf.path)
                                                _run_and_refresh(state, ok, msg)
                                            if ui.icon_button(ui.Icon.TRASH, tooltip="Discard changes"):
                                                ok, msg = git_discard_file(repo_path, uf.path, untracked=uf.untracked)
                                                _run_and_refresh(state, ok, msg)

                # Commit Composer Card
                with ui.card(width=ui.FILL, pad=18, gap=10):
                    with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8):
                        ui.heading("Commit Composer", level=4)
                        ui.spacer()
                        if ui.button(
                            "Hide Body" if _show_commit_body else "Description",
                            size=ui.ControlSize.SM,
                            variant=ui.ButtonVariant.GHOST,
                        ):
                            _show_commit_body = not _show_commit_body
                        if staged_files and gs.recent_commits:
                            if ui.button(
                                "Extend HEAD",
                                size=ui.ControlSize.SM,
                                variant=ui.ButtonVariant.OUTLINE,
                                tooltip="Amend HEAD with staged changes without changing message",
                            ):
                                ok, msg = git_amend_extend_head(repo_path)
                                _run_and_refresh(state, ok, msg)
                        if gs.recent_commits:
                            if ui.button("Undo", icon=ui.Icon.ROTATE_CCW, size=ui.ControlSize.SM, variant=ui.ButtonVariant.GHOST, tooltip="Soft reset HEAD~1"):
                                ok, msg = git_undo_last_commit(repo_path)
                                _run_and_refresh(state, ok, msg)

                    _commit_summary = rtl_input(
                        "lazy_commit_summary",
                        _commit_summary,
                        placeholder="Commit summary (e.g. feat: add hunk staging)...",
                        clearable=True,
                        width=ui.FILL,
                    )
                    if _show_commit_body:
                        _commit_body = rtl_textarea(
                            "lazy_commit_body",
                            _commit_body,
                            placeholder="Optional extended commit description...",
                            width=ui.FILL,
                            height=68.0,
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
                            disabled=bool(conflicted_files) or ((not staged_files and not _commit_amend) or not _commit_summary.strip()),
                        ):
                            ok, msg = git_commit(repo_path, _commit_summary, _commit_body, amend=_commit_amend)
                            if ok:
                                _commit_summary = ""
                                _commit_body = ""
                                _commit_amend = False
                            _run_and_refresh(state, ok, msg)

            # --- SUBPANE 1: Branches & Tags (Checkout, Merge, Rebase, Rename, FF, Push -u) ---
            elif _lazy_subpane == 1:
                with ui.card(width=ui.FILL, pad=18, gap=10):
                    with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8):
                        ui.heading("Branches & Tags", level=4)
                        ui.spacer()
                        _pull_rebase = ui.checkbox("Pull --rebase", _pull_rebase)
                        _force_delete_branches = ui.checkbox("Force -D", _force_delete_branches)

                    with ui.row(width=ui.FILL, gap=8, align=ui.Align.CENTER):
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

                    with ui.row(width=ui.FILL, gap=8, align=ui.Align.CENTER):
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
                    with ui.column(width=ui.FILL, gap=12, pad_bottom=8):
                        for idx, br in enumerate(gs.branches):
                            with ui.id_scope(f"br_row_{idx}_{br.name}"):
                                with ui.card(width=ui.FILL, pad=14, gap=8, selected=br.is_current):
                                    with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8):
                                        ui.badge(
                                            "HEAD" if br.is_current else ("remote" if br.is_remote else "local"),
                                            tone=ui.Tone.ACCENT if br.is_current else ui.Tone.NEUTRAL,
                                        )
                                        ui.label(br.name)
                                        if br.track:
                                            ui.badge(br.track, tone=ui.Tone.INFO)
                                        ui.spacer()
                                        ui.code(br.short_sha)
                                    if br.subject:
                                        ui.muted(br.subject[:72])

                                    if _branch_rename_target == br.name and not br.is_remote:
                                        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8):
                                            _branch_rename_value = rtl_input(
                                                "br_rename_inp",
                                                _branch_rename_value,
                                                placeholder="new-branch-name",
                                                width=ui.GROW(),
                                            )
                                            if ui.button("Save", size=ui.ControlSize.SM, variant=ui.ButtonVariant.PRIMARY):
                                                ok, msg = git_rename_branch(repo_path, br.name, _branch_rename_value)
                                                if ok:
                                                    _branch_rename_target = ""
                                                _run_and_refresh(state, ok, msg)
                                            if ui.button("Cancel", size=ui.ControlSize.SM, variant=ui.ButtonVariant.GHOST):
                                                _branch_rename_target = ""

                                    with ui.row(gap=6, align=ui.Align.CENTER, wrap=True):
                                        if not br.is_current:
                                            if ui.button("Checkout", size=ui.ControlSize.SM, variant=ui.ButtonVariant.SECONDARY):
                                                ok, msg = git_checkout_branch(repo_path, br.name)
                                                _run_and_refresh(state, ok, msg)
                                            if ui.button("Merge", size=ui.ControlSize.SM, variant=ui.ButtonVariant.OUTLINE):
                                                ok, msg = git_merge_branch(repo_path, br.name)
                                                _run_and_refresh(state, ok, msg)
                                            if ui.button("Rebase Onto", size=ui.ControlSize.SM, variant=ui.ButtonVariant.OUTLINE):
                                                ok, msg = git_rebase_onto(repo_path, br.name)
                                                _run_and_refresh(state, ok, msg)
                                            if ui.button("FF", size=ui.ControlSize.SM, variant=ui.ButtonVariant.GHOST, tooltip="Fast-forward merge --ff-only"):
                                                ok, msg = git_fast_forward_branch(repo_path, br.name)
                                                _run_and_refresh(state, ok, msg)
                                        else:
                                            if not br.upstream and gs.remotes:
                                                is_up_busy = state.git_job is not None and state.git_job.kind == "push_upstream"
                                                if ui.button(
                                                    "Pushing…" if is_up_busy else "Push -u origin",
                                                    size=ui.ControlSize.SM,
                                                    variant=ui.ButtonVariant.OUTLINE,
                                                    loading=is_up_busy,
                                                    disabled=(state.git_job is not None and not is_up_busy),
                                                ):
                                                    state.start_git_op("push_upstream", upstream_branch=br.name)
                                        if not br.is_remote:
                                            if ui.button("Rename", size=ui.ControlSize.SM, variant=ui.ButtonVariant.GHOST):
                                                _branch_rename_target = br.name
                                                _branch_rename_value = br.name
                                            if not br.is_current:
                                                ui.spacer()
                                                if ui.icon_button(ui.Icon.TRASH, tooltip="Delete local branch"):
                                                    ok, msg = git_delete_branch(repo_path, br.name, force=_force_delete_branches)
                                                    _run_and_refresh(state, ok, msg)

                        if gs.tags:
                            ui.muted("Tags")
                            for tidx, tg in enumerate(gs.tags):
                                with ui.id_scope(f"tg_row_{tidx}_{tg.name}"):
                                    with ui.card(width=ui.FILL, pad=12, gap=6):
                                        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8):
                                            ui.badge(f"🏷 {tg.name}", tone=ui.Tone.INFO)
                                            ui.code(tg.short_sha)
                                            ui.muted(tg.date_iso)
                                            ui.spacer()
                                            if ui.button("Checkout", size=ui.ControlSize.SM, variant=ui.ButtonVariant.GHOST):
                                                ok, msg = git_checkout_commit(repo_path, tg.name)
                                                _run_and_refresh(state, ok, msg)
                                            if ui.icon_button(ui.Icon.TRASH, tooltip="Delete tag"):
                                                ok, msg = git_delete_tag(repo_path, tg.name)
                                                _run_and_refresh(state, ok, msg)

            # --- SUBPANE 2: Stash Shelf (All, Staged-Only, Keep-Index, Stash -> Branch) ---
            else:
                with ui.card(width=ui.FILL, pad=18, gap=10):
                    ui.heading("Stash Working Changes", level=4)
                    with ui.row(width=ui.FILL, gap=8, align=ui.Align.CENTER):
                        _new_stash_msg = rtl_input(
                            "lazy_stash_msg",
                            _new_stash_msg,
                            placeholder="WIP stash note...",
                            clearable=True,
                            width=ui.GROW(),
                        )
                        if ui.button("Stash", icon=ui.Icon.ARCHIVE, variant=ui.ButtonVariant.PRIMARY):
                            ok, msg = git_stash_push(
                                repo_path,
                                _new_stash_msg,
                                include_untracked=_stash_untracked,
                                staged_only=_stash_staged_only,
                                keep_index=_stash_keep_index,
                            )
                            if ok:
                                _new_stash_msg = ""
                            _run_and_refresh(state, ok, msg)
                    with ui.row(width=ui.FILL, gap=12, align=ui.Align.CENTER, wrap=True):
                        _stash_untracked = ui.checkbox("Untracked (-u)", _stash_untracked)
                        _stash_staged_only = ui.checkbox("Staged only", _stash_staged_only)
                        _stash_keep_index = ui.checkbox("Keep index", _stash_keep_index)

                with ui.scroll("lazy_stash_scroll", width=ui.FILL, height=ui.GROW()):
                    with ui.column(width=ui.FILL, gap=12, pad_bottom=8):
                        if not gs.stashes:
                            with ui.card(width=ui.FILL, pad=22):
                                ui.muted("No stashes saved in this repository.")
                        for idx, st in enumerate(gs.stashes):
                            is_sel = _diff_kind == "stash" and _diff_stash_ref == st.ref
                            with ui.id_scope(f"st_row_{idx}_{st.ref}"):
                                with ui.card(width=ui.FILL, pad=14, gap=8, selected=is_sel):
                                    with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8):
                                        ui.badge(st.ref, tone=ui.Tone.INFO)
                                        if st.branch:
                                            ui.muted(f"on {st.branch}")
                                        ui.spacer()
                                        if ui.button(
                                            "Inspect",
                                            size=ui.ControlSize.SM,
                                            variant=ui.ButtonVariant.SECONDARY if is_sel else ui.ButtonVariant.GHOST,
                                            selected=is_sel,
                                        ):
                                            _diff_kind = "stash"
                                            _diff_stash_ref = st.ref
                                            _request_repaint()
                                    ui.label(st.message)
                                    if _stash_branch_target == st.ref:
                                        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8):
                                            _stash_branch_name = rtl_input(
                                                "st_br_inp",
                                                _stash_branch_name,
                                                placeholder="branch-from-stash",
                                                width=ui.GROW(),
                                            )
                                            if ui.button("Create", size=ui.ControlSize.SM, variant=ui.ButtonVariant.PRIMARY):
                                                ok, msg = git_stash_branch(repo_path, _stash_branch_name, st.ref)
                                                if ok:
                                                    _stash_branch_target = ""
                                                    _stash_branch_name = ""
                                                _run_and_refresh(state, ok, msg)
                                            if ui.button("Cancel", size=ui.ControlSize.SM, variant=ui.ButtonVariant.GHOST):
                                                _stash_branch_target = ""
                                    with ui.row(gap=8, wrap=True):
                                        if ui.button("Apply", size=ui.ControlSize.SM, variant=ui.ButtonVariant.SECONDARY):
                                            ok, msg = git_stash_apply(repo_path, st.ref)
                                            _run_and_refresh(state, ok, msg)
                                        if ui.button("Pop", size=ui.ControlSize.SM, variant=ui.ButtonVariant.OUTLINE):
                                            ok, msg = git_stash_pop(repo_path, st.ref)
                                            _run_and_refresh(state, ok, msg)
                                        if ui.button("To Branch", size=ui.ControlSize.SM, variant=ui.ButtonVariant.GHOST):
                                            _stash_branch_target = st.ref
                                            _stash_branch_name = f"stash-{idx}"
                                        if ui.button("Drop", icon=ui.Icon.TRASH, size=ui.ControlSize.SM, variant=ui.ButtonVariant.GHOST):
                                            ok, msg = git_stash_drop(repo_path, st.ref)
                                            _run_and_refresh(state, ok, msg)

        # ================= RIGHT PANE: Conflict Studio / Diff & Hunk Stage / Inline Editor =================
        _draw_right_inspector_pane(state, repo_path, conflicted_files, staged_files, unstaged_files)


def _draw_right_inspector_pane(
    state: HibiState,
    repo_path: str,
    conflicted_files: list[GitStatusFile],
    staged_files: list[GitStatusFile],
    unstaged_files: list[GitStatusFile],
) -> None:
    global _diff_kind, _diff_path, _diff_stash_ref, _diff_side_by_side
    global _active_hunk_idx, _active_hunk_target, _line_stage_open, _selected_hunk_lines
    global _editor_mode, _editor_buf, _editor_disk_snapshot, _editor_key, _editor_find_query, _pending_editor_goto_line

    valid_conflict = {f.path for f in conflicted_files}
    valid_worktree = {f.path for f in unstaged_files}
    valid_staged = {f.path for f in staged_files}

    if _diff_kind == "conflict" and _diff_path not in valid_conflict:
        _diff_path = ""
    elif _diff_kind == "worktree" and _diff_path not in valid_worktree:
        _diff_path = ""
    elif _diff_kind == "staged" and _diff_path not in valid_staged:
        _diff_path = ""
    elif _diff_kind not in ("conflict", "worktree", "staged", "stash"):
        _diff_kind = "worktree"
        _diff_path = ""

    if _diff_kind != "stash" and not _diff_path:
        if conflicted_files:
            _diff_kind = "conflict"
            _diff_path = conflicted_files[0].path
        elif unstaged_files:
            _diff_kind = "worktree"
            _diff_path = unstaged_files[0].path
        elif staged_files:
            _diff_kind = "staged"
            _diff_path = staged_files[0].path

    if _diff_kind == "conflict" and _diff_path:
        _draw_conflict_resolver_card(state, repo_path, conflicted_files)
        return

    vh = _viewport_h()
    with ui.card(width=ui.GROW(60), height=ui.FILL, pad=20, gap=12):
        switcher_entries: list[tuple[str, str, str]] = []
        if _diff_kind in ("worktree", "staged"):
            for cf in conflicted_files:
                switcher_entries.append(("conflict", f"Conflict:{cf.status}", cf.path))
            for sf in staged_files:
                switcher_entries.append(("staged", f"Staged:{sf.index_status}", sf.path))
            for uf in unstaged_files:
                st_c = "?" if uf.untracked else uf.worktree_status
                switcher_entries.append(("worktree", f"Modified:{st_c}", uf.path))

        can_edit_file = _diff_kind in ("worktree", "staged") and bool(_diff_path)
        if not can_edit_file and _editor_mode != 0:
            _editor_mode = 0

        # Top header bar
        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8, wrap=True):
            ui.icon(ui.Icon.CODE, size=18, color=ui.Color.ACCENT)
            if _diff_kind == "staged":
                ui.badge("Staged Diff", tone=ui.Tone.SUCCESS)
            elif _diff_kind == "stash":
                ui.badge(f"Stash {_diff_stash_ref}", tone=ui.Tone.INFO)
            else:
                ui.badge("Working Tree Diff", tone=ui.Tone.WARNING)

            if _diff_path and _diff_kind != "stash":
                ui.code(_diff_path)
                if _editor_mode in (1, 2) and _editor_key == (repo_path, _diff_path) and _editor_buf != _editor_disk_snapshot:
                    ui.badge("● Unsaved", tone=ui.Tone.WARNING)

            ui.spacer()

            if can_edit_file:
                prev_ed = _editor_mode
                _editor_mode = ui.segmented(
                    "lazy_editor_mode_seg",
                    ["Diff", "Diff + Edit", "Editor"],
                    _editor_mode,
                )
                if _editor_mode != prev_ed and _editor_mode in (1, 2):
                    _sync_inline_editor_buffer(repo_path, _diff_path)

            if _editor_mode in (0, 1):
                mode_idx = 0 if _diff_side_by_side else 1
                new_mode = ui.segmented(
                    "lazy_diff_mode_seg",
                    ["Split", "Inline"],
                    mode_idx,
                )
                _diff_side_by_side = new_mode == 0

        # File switcher bar BEFORE computing diff text so switching takes effect on this frame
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
                _active_hunk_idx = 0
                _line_stage_open = False
                _selected_hunk_lines.clear()
                _request_repaint()
                if _diff_kind == "conflict":
                    return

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

        if can_edit_file and _editor_mode in (1, 2):
            _sync_inline_editor_buffer(repo_path, _diff_path)

        # Compute hunks in-memory (zero git subprocesses)
        live_new_for_diff = _editor_buf if (can_edit_file and _editor_mode == 1 and _diff_kind == "worktree") else new_txt
        hunks: list[GitDiffHunk] = (
            compute_diff_hunks(old_txt, live_new_for_diff)
            if _diff_kind in ("worktree", "staged") and (old_txt or live_new_for_diff)
            else []
        )

        target_sig = f"{_diff_kind}:{_diff_path}"
        if _active_hunk_target != target_sig:
            _active_hunk_target = target_sig
            _active_hunk_idx = 0
            _line_stage_open = False
            _selected_hunk_lines.clear()
        if hunks:
            _active_hunk_idx = max(0, min(_active_hunk_idx, len(hunks) - 1))
        else:
            _active_hunk_idx = 0

        # --- Hunk & Line-Level Action Bar ---
        if hunks and _diff_kind in ("worktree", "staged") and _editor_mode in (0, 1):
            cur_hunk = hunks[_active_hunk_idx]
            hunk_opts = [f"Hunk {i + 1}/{len(hunks)} · {h.summary}" for i, h in enumerate(hunks)]
            with ui.id_scope(f"hunk_bar_{_diff_kind}_{_diff_path}"):
                with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=6):
                    if ui.icon_button(ui.Icon.CHEVRON_LEFT, disabled=len(hunks) <= 1, tooltip="Previous hunk (b / ,)"):
                        _active_hunk_idx = (_active_hunk_idx - 1) % len(hunks)
                        _selected_hunk_lines.clear()
                    picked_h = ui.select("hunk_picker_sel", hunk_opts, _active_hunk_idx, width=ui.GROW())
                    if picked_h != _active_hunk_idx and 0 <= picked_h < len(hunks):
                        _active_hunk_idx = picked_h
                        _selected_hunk_lines.clear()
                    if ui.icon_button(ui.Icon.CHEVRON_RIGHT, disabled=len(hunks) <= 1, tooltip="Next hunk (n / .)"):
                        _active_hunk_idx = (_active_hunk_idx + 1) % len(hunks)
                        _selected_hunk_lines.clear()

                    is_dirty_buf = _editor_mode == 1 and _editor_buf != _editor_disk_snapshot
                    if _diff_kind == "worktree":
                        if ui.button(
                            "Stage",
                            icon=ui.Icon.PLUS,
                            size=ui.ControlSize.SM,
                            variant=ui.ButtonVariant.SECONDARY,
                            disabled=is_dirty_buf,
                            tooltip="Save unsaved edits first" if is_dirty_buf else "Stage active hunk (s)",
                        ):
                            ok, msg = git_stage_hunk(repo_path, _diff_path, _active_hunk_idx)
                            _run_and_refresh(state, ok, msg)
                        if ui.button(
                            "Lines",
                            icon=ui.Icon.LIST_CHECKS,
                            size=ui.ControlSize.SM,
                            variant=ui.ButtonVariant.SECONDARY if _line_stage_open else ui.ButtonVariant.OUTLINE,
                            selected=_line_stage_open,
                            tooltip="Stage or discard individual lines in this hunk",
                        ):
                            _line_stage_open = not _line_stage_open
                            if _line_stage_open and not _selected_hunk_lines:
                                total_l = len(cur_hunk.removed_lines) + len(cur_hunk.added_lines)
                                _selected_hunk_lines = set(range(total_l))
                        if ui.button(
                            "Discard",
                            icon=ui.Icon.UNDO_2,
                            size=ui.ControlSize.SM,
                            variant=ui.ButtonVariant.GHOST,
                            disabled=is_dirty_buf,
                            tooltip="Discard active hunk in worktree",
                        ):
                            ok, msg = git_discard_hunk(repo_path, _diff_path, _active_hunk_idx)
                            _run_and_refresh(state, ok, msg)
                    else:
                        if ui.button(
                            "Unstage",
                            icon=ui.Icon.MINUS,
                            size=ui.ControlSize.SM,
                            variant=ui.ButtonVariant.SECONDARY,
                            tooltip="Unstage active hunk (u)",
                        ):
                            ok, msg = git_unstage_hunk(repo_path, _diff_path, _active_hunk_idx)
                            _run_and_refresh(state, ok, msg)
                        if ui.button(
                            "Lines",
                            icon=ui.Icon.LIST_CHECKS,
                            size=ui.ControlSize.SM,
                            variant=ui.ButtonVariant.SECONDARY if _line_stage_open else ui.ButtonVariant.OUTLINE,
                            selected=_line_stage_open,
                            tooltip="Unstage individual lines in this hunk",
                        ):
                            _line_stage_open = not _line_stage_open
                            if _line_stage_open and not _selected_hunk_lines:
                                total_l = len(cur_hunk.removed_lines) + len(cur_hunk.added_lines)
                                _selected_hunk_lines = set(range(total_l))

                    if ui.icon_button(
                        ui.Icon.SQUARE_PEN,
                        tooltip="Jump Inline Code Editor to this hunk (e)",
                    ):
                        _open_inline_editor_at(repo_path, _diff_path, line_1based=cur_hunk.new_start + 1, split_diff=True)

            # Optional Per-Line Staging / Unstaging / Discarding Drawer
            if _line_stage_open:
                m_cnt = len(cur_hunk.removed_lines)
                k_cnt = len(cur_hunk.added_lines)
                total_chg = m_cnt + k_cnt
                with ui.card(width=ui.FILL, pad=12, gap=8):
                    with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8, wrap=True):
                        ui.badge(f"{len(_selected_hunk_lines)}/{total_chg} lines selected", tone=ui.Tone.ACCENT)
                        if ui.button("All", size=ui.ControlSize.SM, variant=ui.ButtonVariant.GHOST):
                            _selected_hunk_lines = set(range(total_chg))
                        if ui.button("None", size=ui.ControlSize.SM, variant=ui.ButtonVariant.GHOST):
                            _selected_hunk_lines.clear()
                        ui.spacer()
                        if _diff_kind == "worktree":
                            if ui.button(
                                "Stage Selected Lines",
                                icon=ui.Icon.PLUS,
                                size=ui.ControlSize.SM,
                                variant=ui.ButtonVariant.PRIMARY,
                                disabled=not _selected_hunk_lines,
                            ):
                                ok, msg = git_stage_hunk(repo_path, _diff_path, _active_hunk_idx, set(_selected_hunk_lines))
                                _selected_hunk_lines.clear()
                                _run_and_refresh(state, ok, msg)
                            if ui.button(
                                "Discard Selected",
                                icon=ui.Icon.TRASH,
                                size=ui.ControlSize.SM,
                                variant=ui.ButtonVariant.OUTLINE,
                                disabled=not _selected_hunk_lines,
                            ):
                                ok, msg = git_discard_hunk(repo_path, _diff_path, _active_hunk_idx, set(_selected_hunk_lines))
                                _selected_hunk_lines.clear()
                                _run_and_refresh(state, ok, msg)
                        else:
                            if ui.button(
                                "Unstage Selected Lines",
                                icon=ui.Icon.MINUS,
                                size=ui.ControlSize.SM,
                                variant=ui.ButtonVariant.PRIMARY,
                                disabled=not _selected_hunk_lines,
                            ):
                                ok, msg = git_unstage_hunk(repo_path, _diff_path, _active_hunk_idx, set(_selected_hunk_lines))
                                _selected_hunk_lines.clear()
                                _run_and_refresh(state, ok, msg)

                    with ui.scroll(f"line_stg_sc_{_diff_path}_{_active_hunk_idx}", width=ui.FILL, height=min(140.0, 28.0 * max(2, total_chg))):
                        with ui.column(width=ui.FILL, gap=4):
                            for r_i, r_ln in enumerate(cur_hunk.removed_lines):
                                with ui.id_scope(f"hl_rem_{r_i}"):
                                    chk = ui.checkbox(f"- {r_ln[:96]}", r_i in _selected_hunk_lines)
                                    if chk:
                                        _selected_hunk_lines.add(r_i)
                                    else:
                                        _selected_hunk_lines.discard(r_i)
                            for a_i, a_ln in enumerate(cur_hunk.added_lines):
                                g_idx = m_cnt + a_i
                                with ui.id_scope(f"hl_add_{a_i}"):
                                    chk = ui.checkbox(f"+ {a_ln[:96]}", g_idx in _selected_hunk_lines)
                                    if chk:
                                        _selected_hunk_lines.add(g_idx)
                                    else:
                                        _selected_hunk_lines.discard(g_idx)

        # --- Body: Diff Only (0) | Split Diff + Inline Editor (1) | Full Inline Editor (2) ---
        seq_extra = _git_banners_extra_h(state)
        extra_bars_h = (52.0 if switcher_entries else 0.0) + (46.0 if hunks else 0.0) + (165.0 if _line_stage_open else 0.0) + seq_extra

        if _editor_mode == 0:
            if old_txt or new_txt:
                dv_id = f"lazy_dv_{_diff_kind}_{_diff_stash_ref}_{_diff_path}"
                diff_h = max(240.0, vh - 275.0 - extra_bars_h)
                dv_res = ui.diff_view(
                    dv_id,
                    old_txt,
                    new_txt,
                    mode=ui.DiffMode.SPLIT if _diff_side_by_side else ui.DiffMode.INLINE,
                    language=d_lang or None,
                    old_title=old_lbl,
                    new_title=new_lbl,
                    current=_active_hunk_idx if hunks else None,
                    width=ui.FILL,
                    height=diff_h,
                )
                if dv_res.current_changed and 0 <= dv_res.current < len(hunks):
                    _active_hunk_idx = dv_res.current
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

        elif _editor_mode == 1 and can_edit_file:
            avail_h = max(340.0, vh - 290.0 - extra_bars_h)
            top_diff_h = max(150.0, avail_h * 0.44)
            bot_edit_h = max(175.0, avail_h * 0.52)

            dv_id = f"lazy_dv_live_{_diff_kind}_{_diff_path}"
            dv_res = ui.diff_view(
                dv_id,
                old_txt,
                live_new_for_diff,
                mode=ui.DiffMode.SPLIT if _diff_side_by_side else ui.DiffMode.INLINE,
                language=d_lang or None,
                old_title=old_lbl,
                new_title=f"Live Buffer:{_diff_path}",
                current=_active_hunk_idx if hunks else None,
                width=ui.FILL,
                height=top_diff_h,
            )
            if dv_res.current_changed and 0 <= dv_res.current < len(hunks):
                _active_hunk_idx = dv_res.current

            _draw_inline_code_editor_widget(state, repo_path, _diff_path, d_lang, height=bot_edit_h)

        elif _editor_mode == 2 and can_edit_file:
            full_edit_h = max(300.0, vh - 285.0 - (52.0 if switcher_entries else 0.0) - seq_extra)
            _draw_inline_code_editor_widget(state, repo_path, _diff_path, d_lang, height=full_edit_h)


def _draw_inline_code_editor_widget(
    state: HibiState,
    repo_path: str,
    file_path: str,
    lang: str,
    height: float,
) -> None:
    global _editor_buf, _editor_disk_snapshot, _editor_find_query, _pending_editor_goto_line

    ce_id = f"git_inline_ce_{file_path}"
    is_dirty = _editor_buf != _editor_disk_snapshot

    with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8):
        ui.icon(ui.Icon.SQUARE_PEN, size=16, color=ui.Color.ACCENT)
        ui.label("Inline Editor")
        prev_q = _editor_find_query
        _editor_find_query = ui.input(
            f"ce_find_{file_path}",
            _editor_find_query,
            placeholder="Find...",
            clearable=True,
            width=150.0,
        )
        if _editor_find_query != prev_q:
            ui.code_editor_find(ce_id, _editor_find_query or None)

        ui.spacer()
        if ui.button("Revert", icon=ui.Icon.ROTATE_CCW, size=ui.ControlSize.SM, variant=ui.ButtonVariant.GHOST, disabled=not is_dirty):
            _editor_buf = _editor_disk_snapshot
        if ui.button("Save", icon=ui.Icon.SAVE, size=ui.ControlSize.SM, variant=ui.ButtonVariant.SECONDARY, disabled=not is_dirty, tooltip="Save to disk (Ctrl+S)"):
            ok, msg = git_write_worktree_file(repo_path, file_path, _editor_buf, stage=False)
            _run_and_refresh(state, ok, msg)
        if ui.button("Save & Stage", icon=ui.Icon.CHECK, size=ui.ControlSize.SM, variant=ui.ButtonVariant.PRIMARY):
            ok, msg = git_write_worktree_file(repo_path, file_path, _editor_buf, stage=True)
            _run_and_refresh(state, ok, msg)

    ce_res = ui.code_editor(
        ce_id,
        _editor_buf,
        lang=lang or None,
        width=ui.FILL,
        height=max(150.0, height - 42.0),
    )
    if ce_res.changed:
        _editor_buf = ce_res.text
    if _pending_editor_goto_line > 0:
        ui.code_editor_goto(ce_id, _pending_editor_goto_line, 1)
        _pending_editor_goto_line = 0


def _draw_conflict_resolver_card(
    state: HibiState,
    repo_path: str,
    conflicted_files: list[GitStatusFile],
) -> None:
    """Render the interactive 3-stage / marker Merge Conflict Resolver Studio."""
    global _diff_kind, _diff_path, _diff_side_by_side
    global _conflict_view_mode, _conflict_idx, _conflict_buf, _conflict_disk_snapshot, _pending_conflict_goto_line

    vh = _viewport_h()
    base_txt, ours_txt, theirs_txt, wt_txt = git_conflict_stages(repo_path, _diff_path)
    _sync_conflict_buffer(repo_path, _diff_path, wt_txt)
    d_lang = detect_lang(_diff_path)
    blocks: list[GitConflictBlock] = parse_conflict_blocks(_conflict_buf)
    if blocks:
        _conflict_idx = max(0, min(_conflict_idx, len(blocks) - 1))
    else:
        _conflict_idx = 0

    cur_cf_status = next((f.status for f in conflicted_files if f.path == _diff_path), "UU")

    with ui.card(width=ui.GROW(60), height=ui.FILL, pad=20, gap=12):
        # Header
        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8, wrap=True):
            ui.icon(ui.Icon.TRIANGLE_ALERT, size=18, color=ui.Color.DANGER if blocks else ui.Color.SUCCESS)
            ui.badge(f"Conflict {cur_cf_status}", tone=ui.Tone.DANGER)
            ui.code(_diff_path)
            if blocks:
                ui.badge(f"{len(blocks)} region(s) remaining", tone=ui.Tone.DANGER)
            else:
                ui.badge("0 markers remaining — Ready to stage", tone=ui.Tone.SUCCESS)
            ui.spacer()

            _conflict_view_mode = ui.segmented(
                "conflict_view_mode_seg",
                ["Block + Editor", "Ours vs Theirs", "Editor Only"],
                _conflict_view_mode,
            )
            if _conflict_view_mode in (0, 1):
                _diff_side_by_side = ui.segmented("cf_split_seg", ["Split", "Inline"], 0 if _diff_side_by_side else 1) == 0

        # Conflicted file switcher
        if len(conflicted_files) > 1:
            cf_entries = [("conflict", f.status, f.path) for f in conflicted_files]
            picked = _draw_file_switcher_bar("cf_file_switcher", cf_entries, f"conflict:{_diff_path}")
            if picked is not None:
                _, _, new_p = picked
                _diff_path = new_p
                _request_repaint()
                return

        # Special case: Modify/Delete conflict without inline markers
        if not parse_conflict_blocks(wt_txt) and ("D" in cur_cf_status):
            ui.alert(
                "Modify / Delete Conflict",
                description="One branch modified this file while the other branch deleted it. Choose whether to keep the file or accept deletion.",
                tone=ui.Tone.WARNING,
            )
            with ui.row(gap=10):
                if ui.button("Keep File (git add)", icon=ui.Icon.CHECK, variant=ui.ButtonVariant.PRIMARY):
                    ok, msg = git_resolve_conflict_side(repo_path, _diff_path, "add")
                    _run_and_refresh(state, ok, msg)
                if ui.button("Accept Deletion (git rm)", icon=ui.Icon.TRASH, variant=ui.ButtonVariant.OUTLINE):
                    ok, msg = git_resolve_conflict_side(repo_path, _diff_path, "rm")
                    _run_and_refresh(state, ok, msg)
            surviving = ours_txt or theirs_txt or wt_txt
            ui.diff_view(
                f"cf_del_dv_{_diff_path}",
                base_txt,
                surviving,
                mode=ui.DiffMode.SPLIT if _diff_side_by_side else ui.DiffMode.INLINE,
                language=d_lang or None,
                old_title="Common Base (:1:)",
                new_title="Modified Side",
                width=ui.FILL,
                height=max(260.0, vh - 390.0),
            )
            return

        # Per-Conflict Region Action Toolbar
        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8, wrap=True):
            if blocks:
                cur_blk = blocks[_conflict_idx]
                blk_opts = [
                    f"Conflict {i + 1}/{len(blocks)} · Lines {b.start_line + 1}–{b.end_line}"
                    for i, b in enumerate(blocks)
                ]
                if ui.icon_button(ui.Icon.CHEVRON_LEFT, disabled=len(blocks) <= 1, tooltip="Previous conflict"):
                    _conflict_idx = (_conflict_idx - 1) % len(blocks)
                    _pending_conflict_goto_line = blocks[_conflict_idx].start_line + 1
                sel_b = ui.select("cf_blk_sel", blk_opts, _conflict_idx, width=240.0)
                if sel_b != _conflict_idx and 0 <= sel_b < len(blocks):
                    _conflict_idx = sel_b
                    _pending_conflict_goto_line = blocks[_conflict_idx].start_line + 1
                if ui.icon_button(ui.Icon.CHEVRON_RIGHT, disabled=len(blocks) <= 1, tooltip="Next conflict"):
                    _conflict_idx = (_conflict_idx + 1) % len(blocks)
                    _pending_conflict_goto_line = blocks[_conflict_idx].start_line + 1

                if ui.button("Accept Ours", size=ui.ControlSize.SM, variant=ui.ButtonVariant.SECONDARY):
                    _conflict_buf = resolve_conflict_block(_conflict_buf, _conflict_idx, "ours")
                if ui.button("Accept Theirs", size=ui.ControlSize.SM, variant=ui.ButtonVariant.SECONDARY):
                    _conflict_buf = resolve_conflict_block(_conflict_buf, _conflict_idx, "theirs")
                if ui.button("Both (Ours→Theirs)", size=ui.ControlSize.SM, variant=ui.ButtonVariant.OUTLINE):
                    _conflict_buf = resolve_conflict_block(_conflict_buf, _conflict_idx, "both_ours_first")
                if ui.button("Both (Theirs→Ours)", size=ui.ControlSize.SM, variant=ui.ButtonVariant.OUTLINE):
                    _conflict_buf = resolve_conflict_block(_conflict_buf, _conflict_idx, "both_theirs_first")
                if cur_blk.has_base:
                    if ui.button("Base", size=ui.ControlSize.SM, variant=ui.ButtonVariant.GHOST):
                        _conflict_buf = resolve_conflict_block(_conflict_buf, _conflict_idx, "base")

            ui.spacer()
            if blocks:
                if ui.button("All Ours", size=ui.ControlSize.SM, variant=ui.ButtonVariant.GHOST):
                    _conflict_buf = resolve_all_conflicts(_conflict_buf, "ours")
                if ui.button("All Theirs", size=ui.ControlSize.SM, variant=ui.ButtonVariant.GHOST):
                    _conflict_buf = resolve_all_conflicts(_conflict_buf, "theirs")
            if _conflict_buf != _conflict_disk_snapshot:
                if ui.button("Reset Buffer", icon=ui.Icon.ROTATE_CCW, size=ui.ControlSize.SM, variant=ui.ButtonVariant.GHOST):
                    _conflict_buf = _conflict_disk_snapshot
            if ui.button(
                "Save & Mark Resolved" if not blocks else "Save Draft",
                icon=ui.Icon.CHECK if not blocks else ui.Icon.SAVE,
                size=ui.ControlSize.SM,
                variant=ui.ButtonVariant.PRIMARY if not blocks else ui.ButtonVariant.OUTLINE,
            ):
                ok, msg = git_write_worktree_file(repo_path, _diff_path, _conflict_buf, stage=(len(blocks) == 0))
                _run_and_refresh(state, ok, msg)

        seq_extra = _git_banners_extra_h(state)
        avail_h = max(310.0, vh - 355.0 - seq_extra)
        ce_id = f"cf_ce_{_diff_path}"

        if _conflict_view_mode == 1:
            ui.diff_view(
                f"cf_full_dv_{_diff_path}",
                ours_txt,
                theirs_txt,
                mode=ui.DiffMode.SPLIT if _diff_side_by_side else ui.DiffMode.INLINE,
                language=d_lang or None,
                old_title=f"Ours (:2:{_diff_path})",
                new_title=f"Theirs (:3:{_diff_path})",
                width=ui.FILL,
                height=avail_h,
            )
        elif _conflict_view_mode == 2:
            res = ui.code_editor(ce_id, _conflict_buf, lang=d_lang or None, width=ui.FILL, height=avail_h)
            if res.changed:
                _conflict_buf = res.text
            if _pending_conflict_goto_line > 0:
                ui.code_editor_goto(ce_id, _pending_conflict_goto_line, 1)
                _pending_conflict_goto_line = 0
        else:
            top_h = max(145.0, avail_h * 0.42)
            bot_h = max(180.0, avail_h * 0.54)
            if blocks:
                cb = blocks[_conflict_idx]
                ui.diff_view(
                    f"cf_blk_dv_{_diff_path}_{_conflict_idx}",
                    cb.ours_text,
                    cb.theirs_text,
                    mode=ui.DiffMode.SPLIT if _diff_side_by_side else ui.DiffMode.INLINE,
                    language=d_lang or None,
                    old_title=f"Ours · {cb.ours_label}",
                    new_title=f"Theirs · {cb.theirs_label}",
                    width=ui.FILL,
                    height=top_h,
                )
            else:
                ui.diff_view(
                    f"cf_resolved_preview_{_diff_path}",
                    ours_txt,
                    _conflict_buf,
                    mode=ui.DiffMode.SPLIT if _diff_side_by_side else ui.DiffMode.INLINE,
                    language=d_lang or None,
                    old_title=f"Ours (:2:{_diff_path})",
                    new_title=f"Resolved Result ({_diff_path})",
                    width=ui.FILL,
                    height=top_h,
                )

            res = ui.code_editor(ce_id, _conflict_buf, lang=d_lang or None, width=ui.FILL, height=bot_h)
            if res.changed:
                _conflict_buf = res.text
            if _pending_conflict_goto_line > 0:
                ui.code_editor_goto(ce_id, _pending_conflict_goto_line, 1)
                _pending_conflict_goto_line = 0


# ---------------------------------------------------------------------------
# TAB 1: Commit Log (Branch Lanes + Interactive Reword / Squash / Fixup / Drop / Reset)
# ---------------------------------------------------------------------------

def _draw_commit_log_tab(state: HibiState, repo_path: str) -> None:
    global _cg_selected_idx, _cg_selected_file, _diff_side_by_side
    global _cg_filter_query, _cg_reword_sha, _cg_reword_summary, _cg_reword_body
    global _cg_branch_tag_open, _cg_new_ref_name, _cg_reset_mode_idx

    gs = state.git_stats
    commits_payload = gs.commit_graph_rows[:120]
    vh = _viewport_h()

    if not commits_payload or not gs.recent_commits:
        with ui.card(width=ui.FILL, pad=24):
            ui.muted("No commits found in repository.")
        return

    if _cg_selected_idx >= len(gs.recent_commits):
        _cg_selected_idx = 0

    pane_h = max(560.0, vh - 235.0 - _git_banners_extra_h(state))
    with ui.row(width=ui.FILL, height=pane_h, gap=24, align=ui.Align.STRETCH):
        # Left Card: Commit History & Branch Lanes
        with ui.card(width=490, height=ui.FILL, pad=20, gap=12):
            with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=10):
                ui.icon(ui.Icon.GIT_BRANCH, size=18, color=ui.Color.ACCENT)
                ui.heading(tr(state, "commit_log"), level=4)
                ui.spacer()
                ui.badge(f"{len(gs.recent_commits)} commits", tone=ui.Tone.NEUTRAL)

            _cg_filter_query = rtl_input(
                "cg_search_filter",
                _cg_filter_query,
                placeholder="Jump to commit by message, SHA, or author...",
                clearable=True,
                width=ui.FILL,
            )
            if _cg_filter_query.strip():
                q = _cg_filter_query.strip().lower()
                matches = [
                    (idx, c)
                    for idx, c in enumerate(gs.recent_commits)
                    if q in c.subject.lower() or q in c.sha.lower() or q in c.author.lower()
                ][:6]
                if matches:
                    with ui.row(width=ui.FILL, gap=6, wrap=True):
                        for m_idx, mc in matches:
                            with ui.id_scope(f"cg_qjump_{mc.sha}"):
                                if ui.button(
                                    f"{mc.sha} · {mc.subject[:24]}",
                                    size=ui.ControlSize.SM,
                                    variant=ui.ButtonVariant.SECONDARY if m_idx == _cg_selected_idx else ui.ButtonVariant.OUTLINE,
                                ):
                                    _cg_selected_idx = m_idx
                                    _cg_selected_file = ""

            prev_idx = _cg_selected_idx
            cg_h = max(290.0, vh - (345.0 if _cg_filter_query.strip() else 315.0))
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

        # Right Card: Selected Commit Details + Interactive History Actions + Diff Viewer
        sel_cm = gs.recent_commits[_cg_selected_idx]
        changed = git_commit_files(repo_path, sel_cm.full_sha)
        valid_paths = {p for _, p in changed}
        if changed and _cg_selected_file not in valid_paths:
            _cg_selected_file = changed[0][1]

        with ui.card(width=ui.GROW(), height=ui.FILL, pad=20, gap=12):
            with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=10):
                ui.code(sel_cm.sha)
                if sel_cm.refs:
                    ui.badge(sel_cm.refs[:32], tone=ui.Tone.ACCENT)
                ui.label(sel_cm.subject[:56])
                ui.spacer()
                mode_idx = 0 if _diff_side_by_side else 1
                _diff_side_by_side = (
                    ui.segmented("cg_diff_mode", ["Split", "Inline"], mode_idx) == 0
                )

            with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8, wrap=True):
                ui.muted(f"{sel_cm.author} · {sel_cm.date_iso} · {len(changed)} file(s)")
                from ..workspace import commit_task_ids
                for ref_tid in commit_task_ids(sel_cm.subject):
                    linked_t = state.db.get_task(ref_tid)
                    lbl = f"Task: {linked_t['title'][:22]}" if linked_t else f"[task:{ref_tid[:8]}]"
                    with ui.id_scope(f"cg_tref_{sel_cm.sha}_{ref_tid}"):
                        if ui.button(lbl, icon=ui.Icon.CHECK, size=ui.ControlSize.SM, variant=ui.ButtonVariant.SECONDARY):
                            state.selected_task_id = ref_tid
                            state.tasks_tab = 0
                            state.current_view = "tasks"
                ui.spacer()

                with ui.id_scope(f"cg_act_{sel_cm.sha}"):
                    if ui.button(
                        "Reword",
                        icon=ui.Icon.PENCIL,
                        size=ui.ControlSize.SM,
                        variant=ui.ButtonVariant.SECONDARY if _cg_reword_sha == sel_cm.full_sha else ui.ButtonVariant.OUTLINE,
                    ):
                        if _cg_reword_sha == sel_cm.full_sha:
                            _cg_reword_sha = ""
                        else:
                            _cg_reword_sha = sel_cm.full_sha
                            s_msg, b_msg = git_commit_message(repo_path, sel_cm.full_sha)
                            _cg_reword_summary = s_msg or sel_cm.subject
                            _cg_reword_body = b_msg
                    if ui.button("Squash", size=ui.ControlSize.SM, variant=ui.ButtonVariant.OUTLINE, tooltip="Squash into parent commit"):
                        ok, msg = git_rewrite_commit(repo_path, sel_cm.full_sha, "squash")
                        _run_and_refresh(state, ok, msg)
                    if ui.button("Fixup", size=ui.ControlSize.SM, variant=ui.ButtonVariant.OUTLINE, tooltip="Fixup into parent (discard message)"):
                        ok, msg = git_rewrite_commit(repo_path, sel_cm.full_sha, "fixup")
                        _run_and_refresh(state, ok, msg)
                    if ui.button("Drop", icon=ui.Icon.TRASH, size=ui.ControlSize.SM, variant=ui.ButtonVariant.GHOST, tooltip="Drop commit from branch history"):
                        ok, msg = git_rewrite_commit(repo_path, sel_cm.full_sha, "drop")
                        _run_and_refresh(state, ok, msg)
                    if ui.button("Cherry-pick", size=ui.ControlSize.SM, variant=ui.ButtonVariant.OUTLINE):
                        ok, msg = git_cherry_pick(repo_path, sel_cm.full_sha)
                        _run_and_refresh(state, ok, msg)
                    if ui.button("Revert", size=ui.ControlSize.SM, variant=ui.ButtonVariant.GHOST):
                        ok, msg = git_revert_commit(repo_path, sel_cm.full_sha)
                        _run_and_refresh(state, ok, msg)
                    if ui.button(
                        "Ref / Reset…",
                        size=ui.ControlSize.SM,
                        variant=ui.ButtonVariant.SECONDARY if _cg_branch_tag_open else ui.ButtonVariant.GHOST,
                    ):
                        _cg_branch_tag_open = not _cg_branch_tag_open

            # Inline Commit Reword Drawer
            if _cg_reword_sha == sel_cm.full_sha:
                with ui.card(width=ui.FILL, pad=12, gap=8):
                    _cg_reword_summary = rtl_input(
                        "cg_reword_sum",
                        _cg_reword_summary,
                        placeholder="Updated commit summary...",
                        width=ui.FILL,
                    )
                    _cg_reword_body = rtl_textarea(
                        "cg_reword_body",
                        _cg_reword_body,
                        placeholder="Optional commit body...",
                        width=ui.FILL,
                        height=58.0,
                    )
                    with ui.row(width=ui.FILL, justify=ui.Justify.END, gap=8):
                        if ui.button("Cancel", size=ui.ControlSize.SM, variant=ui.ButtonVariant.GHOST):
                            _cg_reword_sha = ""
                        if ui.button("Apply Reword", icon=ui.Icon.CHECK, size=ui.ControlSize.SM, variant=ui.ButtonVariant.PRIMARY):
                            ok, msg = git_reword_commit(repo_path, sel_cm.full_sha, _cg_reword_summary, _cg_reword_body)
                            if ok:
                                _cg_reword_sha = ""
                            _run_and_refresh(state, ok, msg)

            # Inline Branch / Tag / Reset Drawer
            if _cg_branch_tag_open:
                with ui.card(width=ui.FILL, pad=12, gap=8):
                    with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8, wrap=True):
                        _cg_new_ref_name = rtl_input(
                            "cg_new_ref_inp",
                            _cg_new_ref_name,
                            placeholder="branch-or-tag-name",
                            width=200.0,
                        )
                        if ui.button("Branch Here", icon=ui.Icon.GIT_BRANCH, size=ui.ControlSize.SM, variant=ui.ButtonVariant.SECONDARY):
                            ok, msg = git_create_branch(repo_path, _cg_new_ref_name, checkout=True, start_point=sel_cm.full_sha)
                            if ok:
                                _cg_new_ref_name = ""
                            _run_and_refresh(state, ok, msg)
                        if ui.button("Tag Here", icon=ui.Icon.TAG, size=ui.ControlSize.SM, variant=ui.ButtonVariant.OUTLINE):
                            ok, msg = git_create_tag(repo_path, _cg_new_ref_name, target_ref=sel_cm.full_sha)
                            if ok:
                                _cg_new_ref_name = ""
                            _run_and_refresh(state, ok, msg)
                        if ui.button("Checkout Detached", size=ui.ControlSize.SM, variant=ui.ButtonVariant.GHOST):
                            ok, msg = git_checkout_commit(repo_path, sel_cm.full_sha)
                            _run_and_refresh(state, ok, msg)
                        ui.spacer()
                        reset_modes = ["soft", "mixed", "hard"]
                        _cg_reset_mode_idx = ui.segmented("cg_reset_mode_seg", ["Soft", "Mixed", "Hard"], _cg_reset_mode_idx)
                        if ui.button(
                            f"Reset --{reset_modes[_cg_reset_mode_idx]}",
                            icon=ui.Icon.ROTATE_CCW,
                            size=ui.ControlSize.SM,
                            variant=ui.ButtonVariant.OUTLINE,
                        ):
                            ok, msg = git_reset_to_commit(repo_path, sel_cm.full_sha, mode=reset_modes[_cg_reset_mode_idx])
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
                drawer_extra = (145.0 if _cg_reword_sha == sel_cm.full_sha else 0.0) + (62.0 if _cg_branch_tag_open else 0.0)
                dv_h = max(230.0, vh - 360.0 - drawer_extra)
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

    with ui.column(width=ui.FILL, gap=20):
        with ui.card(width=ui.FILL, pad=20, gap=14):
            target_file = ""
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
                    target_file = gs.tracked_files[_blame_file_idx]
                    if ui.button("Open in Inline Editor", icon=ui.Icon.SQUARE_PEN, size=ui.ControlSize.SM, variant=ui.ButtonVariant.OUTLINE):
                        state.git_tab = 0
                        _open_inline_editor_at(repo_path, target_file, line_1based=1, split_diff=False)
                ui.spacer()
                if gs.tracked_files:
                    ui.muted(f"{len(gs.tracked_files)} tracked files")

            if target_file:
                b_lines, b_lc, b_commits, b_lang, now_ts = git_file_blame(repo_path, target_file)
                if b_lines and b_commits:
                    ui.blame(
                        f"hibi_git_blame_{target_file}",
                        b_lines,
                        b_lc,
                        b_commits,
                        width=ui.FILL,
                        height=max(240.0, vh - 525.0),
                        lang=b_lang or "",
                        now=now_ts,
                    )
                else:
                    ui.muted(f"Unable to blame {target_file} (binary or uncommitted).")
            else:
                ui.muted("No tracked files in repository yet.")

        with ui.card(width=ui.FILL, pad=20, gap=12):
            with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=10, wrap=True):
                ui.icon(ui.Icon.TERMINAL, size=18, color=ui.Color.ACCENT)
                ui.heading("Git Command Console", level=4)
                ui.spacer()
                with ui.id_scope("git_term_quick"):
                    for qcmd in ("status -sb", "log --oneline --graph -10", "branch -vv", "worktree list", "reflog -8"):
                        if ui.button(qcmd, size=ui.ControlSize.SM, variant=ui.ButtonVariant.GHOST):
                            term.write(f"\x1b[1;32m$ git {qcmd}\x1b[0m\n")
                            _, out = git_run_subcommand(repo_path, qcmd)
                            term.write(out + "\n")
                    if ui.button("Clear", size=ui.ControlSize.SM, variant=ui.ButtonVariant.GHOST):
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


# ---------------------------------------------------------------------------
# TAB 3: Reflog Time-Machine, Linked Worktrees & Remotes Manager
# ---------------------------------------------------------------------------

def _draw_reflog_and_worktrees_tab(state: HibiState, repo_path: str) -> None:
    global _recovery_subpane, _reflog_selected_idx, _reflog_selected_file, _reflog_reset_mode_idx, _reflog_new_branch
    global _wt_new_path, _wt_new_branch, _wt_create_branch, _wt_force_remove
    global _rem_name, _rem_url, _diff_side_by_side

    gs = state.git_stats
    vh = _viewport_h()
    if _recovery_subpane > 2 or _recovery_subpane < 0:
        _recovery_subpane = 0

    pane_h = max(540.0, vh - 235.0 - _git_banners_extra_h(state))
    with ui.row(width=ui.FILL, height=pane_h, gap=24, align=ui.Align.STRETCH):
        # Left Column: Reflog | Worktrees | Remotes
        with ui.column(width=ui.GROW(42), height=ui.FILL, gap=14):
            _recovery_subpane = ui.segmented(
                "git_recovery_subpane_seg",
                [
                    f"Reflog ({len(gs.reflog)})",
                    f"Worktrees ({len(gs.worktrees)})",
                    f"Remotes ({len(gs.remotes)})",
                ],
                _recovery_subpane,
                full_width=True,
            )

            if _recovery_subpane == 0:
                with ui.card(width=ui.FILL, height=ui.GROW(), pad=18, gap=10):
                    with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8):
                        ui.icon(ui.Icon.HISTORY, size=18, color=ui.Color.ACCENT)
                        ui.heading("Reflog Recovery Timeline", level=4)
                        ui.spacer()
                        ui.muted("Recover dropped commits or resets")

                    if not gs.reflog:
                        ui.muted("No reflog entries recorded yet.")
                    else:
                        if _reflog_selected_idx >= len(gs.reflog):
                            _reflog_selected_idx = 0
                        with ui.scroll("git_reflog_scroll", width=ui.FILL, height=ui.GROW()):
                            with ui.column(width=ui.FILL, gap=8, pad_right=4):
                                for idx, rl in enumerate(gs.reflog):
                                    is_sel = idx == _reflog_selected_idx
                                    with ui.id_scope(f"rl_row_{idx}_{rl.selector}"):
                                        with ui.card(width=ui.FILL, pad=12, gap=6, selected=is_sel):
                                            with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8):
                                                ui.badge(rl.selector, tone=ui.Tone.ACCENT if is_sel else ui.Tone.NEUTRAL)
                                                ui.badge(rl.action[:18], tone=ui.Tone.INFO)
                                                ui.code(rl.sha)
                                                ui.spacer()
                                                ui.muted(rl.date_iso)
                                            if ui.button(
                                                rl.subject[:66] or rl.sha,
                                                variant=ui.ButtonVariant.SECONDARY if is_sel else ui.ButtonVariant.GHOST,
                                                selected=is_sel,
                                                width=ui.FILL,
                                            ):
                                                _reflog_selected_idx = idx
                                                _reflog_selected_file = ""
                                                _request_repaint()

            elif _recovery_subpane == 1:
                with ui.card(width=ui.FILL, pad=18, gap=10):
                    ui.heading("Add Linked Worktree", level=4)
                    _wt_new_path = rtl_input(
                        "wt_new_path_inp",
                        _wt_new_path,
                        placeholder="../hibi-feature-wt",
                        clearable=True,
                        width=ui.FILL,
                    )
                    with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8):
                        _wt_new_branch = rtl_input(
                            "wt_new_br_inp",
                            _wt_new_branch,
                            placeholder="feature-branch",
                            clearable=True,
                            width=ui.GROW(),
                        )
                        _wt_create_branch = ui.checkbox("New (-b)", _wt_create_branch)
                        if ui.button("Add Worktree", icon=ui.Icon.PLUS, variant=ui.ButtonVariant.PRIMARY):
                            ok, msg = git_worktree_add(repo_path, _wt_new_path, _wt_new_branch, new_branch=_wt_create_branch)
                            if ok:
                                _wt_new_path = ""
                                _wt_new_branch = ""
                            _run_and_refresh(state, ok, msg)

                with ui.card(width=ui.FILL, height=ui.GROW(), pad=18, gap=10):
                    with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8):
                        ui.heading("Active Worktrees", level=4)
                        ui.spacer()
                        _wt_force_remove = ui.checkbox("Force remove", _wt_force_remove)
                        if ui.button("Prune", size=ui.ControlSize.SM, variant=ui.ButtonVariant.GHOST):
                            ok, msg = git_worktree_prune(repo_path)
                            _run_and_refresh(state, ok, msg)

                    with ui.scroll("wt_list_scroll", width=ui.FILL, height=ui.GROW()):
                        with ui.column(width=ui.FILL, gap=10):
                            for w_i, wt in enumerate(gs.worktrees):
                                with ui.id_scope(f"wt_item_{w_i}_{wt.path}"):
                                    with ui.card(width=ui.FILL, pad=14, gap=6, selected=wt.is_main):
                                        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8):
                                            ui.badge("MAIN" if wt.is_main else "LINKED", tone=ui.Tone.ACCENT if wt.is_main else ui.Tone.INFO)
                                            if wt.branch:
                                                ui.badge(f"⎇ {wt.branch}", tone=ui.Tone.SUCCESS)
                                            elif wt.detached:
                                                ui.badge("detached", tone=ui.Tone.WARNING)
                                            ui.spacer()
                                            ui.code(wt.head_sha)
                                        ui.muted(wt.path)
                                        with ui.row(gap=8):
                                            if Path(wt.path).resolve() != Path(repo_path).resolve():
                                                if ui.button("Open in Hibi", icon=ui.Icon.FOLDER_OPEN, size=ui.ControlSize.SM, variant=ui.ButtonVariant.SECONDARY):
                                                    existing = next((p for p in state.db.list_projects() if p["repo_path"] == wt.path), None)
                                                    pid = existing["id"] if existing else state.db.add_project(Path(wt.path).name, wt.path)
                                                    state.select_project(pid)
                                                    return
                                            if not wt.is_main:
                                                if ui.button("Remove", icon=ui.Icon.TRASH, size=ui.ControlSize.SM, variant=ui.ButtonVariant.GHOST):
                                                    ok, msg = git_worktree_remove(repo_path, wt.path, force=_wt_force_remove)
                                                    _run_and_refresh(state, ok, msg)

            else:
                with ui.card(width=ui.FILL, pad=18, gap=10):
                    ui.heading("Add or Update Remote", level=4)
                    with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8):
                        _rem_name = rtl_input("rem_name_inp", _rem_name, placeholder="origin / upstream", width=150.0)
                        _rem_url = rtl_input("rem_url_inp", _rem_url, placeholder="https://github.com/org/repo.git", width=ui.GROW())
                    with ui.row(gap=8):
                        if ui.button("Add Remote", icon=ui.Icon.PLUS, size=ui.ControlSize.SM, variant=ui.ButtonVariant.PRIMARY):
                            ok, msg = git_remote_add(repo_path, _rem_name, _rem_url)
                            if ok:
                                _rem_name, _rem_url = "", ""
                            _run_and_refresh(state, ok, msg)
                        if ui.button("Set URL", size=ui.ControlSize.SM, variant=ui.ButtonVariant.OUTLINE):
                            ok, msg = git_remote_set_url(repo_path, _rem_name, _rem_url)
                            _run_and_refresh(state, ok, msg)

                with ui.card(width=ui.FILL, height=ui.GROW(), pad=18, gap=10):
                    ui.heading("Configured Remotes", level=4)
                    if not gs.remotes:
                        ui.muted("No remotes configured.")
                    for r_i, rm in enumerate(gs.remotes):
                        with ui.id_scope(f"rem_row_{r_i}_{rm.name}"):
                            with ui.card(width=ui.FILL, pad=14, gap=6):
                                with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8):
                                    ui.badge(rm.name, tone=ui.Tone.ACCENT)
                                    ui.code(rm.fetch_url)
                                    ui.spacer()
                                    if ui.button("Edit", size=ui.ControlSize.SM, variant=ui.ButtonVariant.GHOST):
                                        _rem_name = rm.name
                                        _rem_url = rm.fetch_url
                                    if ui.icon_button(ui.Icon.TRASH, tooltip="Remove remote"):
                                        ok, msg = git_remote_remove(repo_path, rm.name)
                                        _run_and_refresh(state, ok, msg)

        # Right Column: Reflog Entry Diff & Recovery Controls
        with ui.card(width=ui.GROW(58), height=ui.FILL, pad=20, gap=12):
            if not gs.reflog:
                ui.muted("No reflog entries available.")
                return

            sel_rl = gs.reflog[min(_reflog_selected_idx, len(gs.reflog) - 1)]
            rl_files = git_commit_files(repo_path, sel_rl.full_sha)
            valid_rl_paths = {p for _, p in rl_files}
            if rl_files and _reflog_selected_file not in valid_rl_paths:
                _reflog_selected_file = rl_files[0][1]

            with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8, wrap=True):
                ui.badge(sel_rl.selector, tone=ui.Tone.ACCENT)
                ui.code(sel_rl.sha)
                ui.label(sel_rl.subject[:54])
                ui.spacer()
                _diff_side_by_side = ui.segmented("rl_diff_mode_seg", ["Split", "Inline"], 0 if _diff_side_by_side else 1) == 0

            with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8, wrap=True):
                if ui.button("Checkout", size=ui.ControlSize.SM, variant=ui.ButtonVariant.OUTLINE):
                    ok, msg = git_checkout_commit(repo_path, sel_rl.full_sha)
                    _run_and_refresh(state, ok, msg)
                if ui.button("Cherry-pick", size=ui.ControlSize.SM, variant=ui.ButtonVariant.OUTLINE):
                    ok, msg = git_cherry_pick(repo_path, sel_rl.full_sha)
                    _run_and_refresh(state, ok, msg)

                _reflog_new_branch = rtl_input(
                    "rl_recover_br",
                    _reflog_new_branch,
                    placeholder="recover-branch",
                    width=145.0,
                )
                if ui.button("Recover to Branch", icon=ui.Icon.GIT_BRANCH, size=ui.ControlSize.SM, variant=ui.ButtonVariant.SECONDARY):
                    bname = _reflog_new_branch.strip() or f"recover-{sel_rl.sha}"
                    ok, msg = git_create_branch(repo_path, bname, checkout=True, start_point=sel_rl.full_sha)
                    if ok:
                        _reflog_new_branch = ""
                    _run_and_refresh(state, ok, msg)

                ui.spacer()
                reset_modes = ["soft", "mixed", "hard"]
                _reflog_reset_mode_idx = ui.segmented("rl_reset_seg", ["Soft", "Mixed", "Hard"], _reflog_reset_mode_idx)
                if ui.button(
                    f"Reset --{reset_modes[_reflog_reset_mode_idx]}",
                    icon=ui.Icon.ROTATE_CCW,
                    size=ui.ControlSize.SM,
                    variant=ui.ButtonVariant.PRIMARY,
                ):
                    ok, msg = git_reset_to_commit(repo_path, sel_rl.full_sha, mode=reset_modes[_reflog_reset_mode_idx])
                    _run_and_refresh(state, ok, msg)

            if rl_files:
                rl_entries = [("reflog", st, fp) for st, fp in rl_files]
                picked = _draw_file_switcher_bar(f"rl_fsw_{sel_rl.sha}", rl_entries, f"reflog:{_reflog_selected_file}")
                if picked is not None:
                    _, _, _reflog_selected_file = picked
                    _request_repaint()

                old_t, new_t, lang = git_commit_file_diff_pair(repo_path, sel_rl.full_sha, _reflog_selected_file)
                ui.diff_view(
                    f"rl_dv_{sel_rl.sha}_{_reflog_selected_file}",
                    old_t,
                    new_t,
                    mode=ui.DiffMode.SPLIT if _diff_side_by_side else ui.DiffMode.INLINE,
                    language=lang or None,
                    old_title=f"{sel_rl.sha}^ · {_reflog_selected_file}",
                    new_title=f"{sel_rl.selector} ({sel_rl.sha}) · {_reflog_selected_file}",
                    width=ui.FILL,
                    height=max(260.0, vh - 355.0),
                )
            else:
                ui.muted("No file diffs recorded on this reflog state.")
