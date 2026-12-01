from __future__ import annotations

from typing import Any
import nexa as ui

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


COMMIT_ACTIONS = ["feat", "fix", "refactor", "docs", "chore", "test", "perf", "style", "ci", "build"]

_lazy_pane: int = 0               # 0=Files, 1=Branches, 2=Commits, 3=Stashes
_diff_split_mode: int = 0         # 0=Split, 1=Inline

# Diff target tracking
_diff_kind: str = "worktree"      # "worktree" | "staged" | "commit" | "stash"
_diff_path: str = ""
_diff_sha: str = ""
_diff_stash_ref: str = ""

# Commit composer state
_act_idx: int = 0
_commit_scope: str = ""
_commit_summary: str = ""
_commit_body: str = ""
_show_commit_body: bool = False
_commit_amend: bool = False

# Branch / Tag / Stash inputs
_new_branch_name: str = ""
_new_tag_name: str = ""
_stash_msg: str = ""
_stash_untracked: bool = True

# Commit graph & DAG state
_selected_graph_row: int = 0
_graph_commit_file_idx: int = 0
_dag_top_down: bool = False
_dag_selected: int = -1

# Node editor state
_node_view = ui.NodeView(0.0, 0.0, 0.95)
_new_arch_node_title: str = ""
_new_arch_node_note: str = ""

# Blame & Terminal state
_blame_file_idx: int = 0
_term_buf: ui.TerminalBuffer | None = None
_term_project_id: str = ""

_lazy_split_ratio: float = 0.44
_graph_split_ratio: float = 0.48


def _ensure_terminal(repo_path: str, proj_id: str) -> ui.TerminalBuffer:
    global _term_buf, _term_project_id
    if _term_buf is None or _term_project_id != proj_id:
        _term_buf = ui.TerminalBuffer()
        _term_project_id = proj_id
        _term_buf.write(
            "\x1b[1;36mHibi Git Console\x1b[0m — type any git subcommand (e.g. `status -sb`, `log -n 5 --oneline`, `branch -vv`)\n"
        )
        _term_buf.write(f"\x1b[90mRepository: {repo_path}\x1b[0m\n")
    return _term_buf


def draw_git_view(state: HibiState) -> None:
    proj = state.active_project
    if not proj:
        return

    repo_path = proj["repo_path"]
    gs = state.git_stats

    with ui.column(width=ui.FILL, height=ui.FILL, pad=20, gap=12, direction=state.direction):
        # --- Top Unified Git Toolbar ---
        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8):
            with ui.column(gap=2, width=ui.GROW()):
                with ui.row(gap=8, align=ui.Align.CENTER):
                    ui.heading(f"{tr(state, 'nav_git')} — {proj['name']}", level=1)
                    if gs.valid:
                        ui.badge(f"⎇ {gs.branch}", tone=ui.Tone.ACCENT)
                        staged_n = sum(1 for f in gs.status_files if f.staged)
                        unstaged_n = sum(1 for f in gs.status_files if f.has_unstaged)
                        ui.badge(
                            f"+{staged_n} staged · ~{unstaged_n} changed",
                            tone=ui.Tone.WARNING if (staged_n or unstaged_n) else ui.Tone.SUCCESS,
                        )
                        if gs.ahead or gs.behind:
                            ui.badge(f"↑{gs.ahead} ↓{gs.behind}", tone=ui.Tone.INFO)

            if gs.valid:
                with ui.id_scope("git_remote_bar"):
                    if ui.button("Fetch", icon=ui.Icon.DOWNLOAD, variant=ui.ButtonVariant.GHOST):
                        ok, msg = git_fetch(repo_path)
                        state.refresh_git()
                        state.notify(msg, ui.Tone.SUCCESS if ok else ui.Tone.DANGER)
                    if ui.button("Pull", icon=ui.Icon.ARROW_DOWN, variant=ui.ButtonVariant.SECONDARY):
                        ok, msg = git_pull(repo_path)
                        state.refresh_git()
                        state.notify(msg, ui.Tone.SUCCESS if ok else ui.Tone.DANGER)
                    if ui.button("Push", icon=ui.Icon.UPLOAD, variant=ui.ButtonVariant.SECONDARY):
                        ok, msg = git_push(repo_path)
                        state.refresh_git()
                        state.notify(msg, ui.Tone.SUCCESS if ok else ui.Tone.DANGER)
                    if ui.button("Refresh", icon=ui.Icon.REFRESH_CW, variant=ui.ButtonVariant.OUTLINE):
                        state.refresh_git()
                        state.notify("Git state refreshed", ui.Tone.ACCENT)

        if not gs.valid:
            ui.empty_state(
                "Not a Git Repository",
                description=f"{repo_path} does not contain a valid .git working tree.",
                icon=ui.Icon.GIT_BRANCH,
            )
            return

        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=10):
            state.git_tab = ui.tabs(
                "git_main_tabs",
                [
                    "LazyGit Workbench",
                    "Commit Graph",
                    "Node Editor Map",
                    "Flow Graph (DAG)",
                    "Blame & Console",
                ],
                state.git_tab,
            )

        if state.git_tab == 0:
            _draw_lazygit_workbench(state, repo_path)
        elif state.git_tab == 1:
            _draw_commit_graph_tab(state, repo_path)
        elif state.git_tab == 2:
            _draw_node_editor_tab(state, proj["id"], repo_path)
        elif state.git_tab == 3:
            _draw_flow_dag_tab(state)
        else:
            _draw_blame_and_console_tab(state, proj["id"], repo_path)


def _draw_lazygit_workbench(state: HibiState, repo_path: str) -> None:
    global _lazy_pane, _diff_split_mode, _diff_kind, _diff_path, _diff_sha, _diff_stash_ref
    global _act_idx, _commit_scope, _commit_summary, _commit_body, _show_commit_body, _commit_amend
    global _new_branch_name, _new_tag_name, _stash_msg, _stash_untracked, _lazy_split_ratio

    gs = state.git_stats
    staged_files = [f for f in gs.status_files if f.staged]
    unstaged_files = [f for f in gs.status_files if f.has_unstaged]

    if not _diff_path and not _diff_sha and not _diff_stash_ref:
        if unstaged_files:
            _diff_kind = "worktree"
            _diff_path = unstaged_files[0].path
        elif staged_files:
            _diff_kind = "staged"
            _diff_path = staged_files[0].path
        elif gs.recent_commits:
            _diff_kind = "commit"
            _diff_sha = gs.recent_commits[0].full_sha

    with ui.split("lazygit_split", _lazy_split_ratio, width=ui.FILL, height=ui.GROW()) as sp:
        # ================= LEFT PANE: LazyGit Panels + Commit Composer =================
        with ui.column(width=ui.FILL, height=ui.FILL, gap=10, pad_right=8):
            _lazy_pane = ui.segmented(
                "lazy_pane_seg",
                [
                    f"1:Files ({len(gs.status_files)})",
                    f"2:Branches ({len(gs.branches)})",
                    f"3:Commits ({len(gs.recent_commits)})",
                    f"4:Stashes ({len(gs.stashes)})",
                ],
                _lazy_pane,
            )

            with ui.card(id="lazy_panel_card", width=ui.FILL, height=ui.GROW(), pad=12, gap=8):
                if _lazy_pane == 0:
                    with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=6):
                        ui.heading("Working Tree & Index", level=4)
                        ui.spacer()
                        if ui.button("Stage All", icon=ui.Icon.PLUS, variant=ui.ButtonVariant.SECONDARY):
                            ok, msg = git_stage_all(repo_path)
                            state.refresh_git()
                            state.notify(msg, ui.Tone.SUCCESS if ok else ui.Tone.DANGER)
                        if staged_files:
                            if ui.button("Unstage All", icon=ui.Icon.MINUS, variant=ui.ButtonVariant.GHOST):
                                ok, msg = git_unstage_all(repo_path)
                                state.refresh_git()
                                state.notify(msg, ui.Tone.ACCENT if ok else ui.Tone.DANGER)
                        if gs.status_files:
                            if ui.button("Quick Stash", icon=ui.Icon.ARCHIVE, variant=ui.ButtonVariant.OUTLINE):
                                ok, msg = git_stash_push(repo_path, "Quick stash from Hibi")
                                state.refresh_git()
                                state.notify(msg, ui.Tone.SUCCESS if ok else ui.Tone.DANGER)

                    with ui.scroll("lazy_files_scroll", width=ui.FILL, height=ui.FILL):
                        with ui.column(width=ui.FILL, gap=8):
                            if not gs.status_files:
                                ui.empty_state(
                                    "Working tree clean",
                                    description="All changes are committed. Switch to Branches or Commits to inspect history.",
                                    icon=ui.Icon.CHECK,
                                )
                            else:
                                ui.muted(f"STAGED CHANGES ({len(staged_files)})")
                                if not staged_files:
                                    ui.muted("No staged files.")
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
                                            if ui.button("Unstage", variant=ui.ButtonVariant.OUTLINE):
                                                ok, msg = git_unstage_file(repo_path, sf.path)
                                                state.refresh_git()
                                                state.notify(msg, ui.Tone.ACCENT if ok else ui.Tone.DANGER)

                                ui.separator()
                                ui.muted(f"UNSTAGED / UNTRACKED ({len(unstaged_files)})")
                                if not unstaged_files:
                                    ui.muted("No unstaged modifications.")
                                for idx, uf in enumerate(unstaged_files):
                                    is_active = _diff_kind == "worktree" and _diff_path == uf.path
                                    st_code = "?" if uf.untracked else uf.worktree_status
                                    with ui.id_scope(f"ust_{idx}_{uf.path}"):
                                        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=6):
                                            ui.badge(st_code, tone=ui.Tone.WARNING if not uf.untracked else ui.Tone.INFO)
                                            if ui.button(
                                                uf.path,
                                                variant=ui.ButtonVariant.SECONDARY if is_active else ui.ButtonVariant.GHOST,
                                                selected=is_active,
                                                width=ui.GROW(),
                                            ):
                                                _diff_kind = "worktree"
                                                _diff_path = uf.path
                                            if ui.button("Stage", variant=ui.ButtonVariant.SECONDARY):
                                                ok, msg = git_stage_file(repo_path, uf.path)
                                                state.refresh_git()
                                                state.notify(msg, ui.Tone.SUCCESS if ok else ui.Tone.DANGER)
                                            if ui.confirm_button("Discard", confirm_label="Sure?"):
                                                ok, msg = git_discard_file(repo_path, uf.path, untracked=uf.untracked)
                                                if _diff_path == uf.path:
                                                    _diff_path = ""
                                                state.refresh_git()
                                                state.notify(msg, ui.Tone.WARNING if ok else ui.Tone.DANGER)

                elif _lazy_pane == 1:
                    with ui.row(width=ui.FILL, gap=6, align=ui.Align.CENTER):
                        _new_branch_name = ui.input(
                            "lazy_new_branch",
                            _new_branch_name,
                            placeholder="feature/new-branch...",
                            clearable=True,
                            width=ui.GROW(),
                        )
                        if ui.button("Checkout -b", icon=ui.Icon.GIT_BRANCH, variant=ui.ButtonVariant.PRIMARY):
                            if _new_branch_name.strip():
                                ok, msg = git_create_branch(repo_path, _new_branch_name, checkout=True)
                                if ok:
                                    _new_branch_name = ""
                                state.refresh_git()
                                state.notify(msg, ui.Tone.SUCCESS if ok else ui.Tone.DANGER)

                    with ui.row(width=ui.FILL, gap=6, align=ui.Align.CENTER):
                        _new_tag_name = ui.input(
                            "lazy_new_tag",
                            _new_tag_name,
                            placeholder="v1.0.0 tag at HEAD...",
                            clearable=True,
                            width=ui.GROW(),
                        )
                        if ui.button("+ Tag", icon=ui.Icon.TAG, variant=ui.ButtonVariant.OUTLINE):
                            if _new_tag_name.strip():
                                ok, msg = git_create_tag(repo_path, _new_tag_name)
                                if ok:
                                    _new_tag_name = ""
                                state.refresh_git()
                                state.notify(msg, ui.Tone.SUCCESS if ok else ui.Tone.DANGER)

                    with ui.scroll("lazy_branches_scroll", width=ui.FILL, height=ui.FILL):
                        with ui.column(width=ui.FILL, gap=6):
                            ui.muted("LOCAL & REMOTE BRANCHES")
                            for idx, br in enumerate(gs.branches):
                                with ui.id_scope(f"br_{idx}_{br.name}"):
                                    with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=6):
                                        if br.is_current:
                                            ui.badge("* HEAD", tone=ui.Tone.SUCCESS)
                                        elif br.is_remote:
                                            ui.badge("remote", tone=ui.Tone.INFO)
                                        else:
                                            ui.badge("local", tone=ui.Tone.NEUTRAL)

                                        with ui.column(width=ui.GROW(), gap=1):
                                            ui.label(f"{br.name}  ({br.short_sha})")
                                            if br.subject:
                                                ui.muted(f"{br.track + ' · ' if br.track else ''}{br.subject[:40]}")

                                        if not br.is_current:
                                            if ui.button("Switch", variant=ui.ButtonVariant.SECONDARY):
                                                ok, msg = git_checkout_branch(repo_path, br.name)
                                                state.refresh_git()
                                                state.notify(msg, ui.Tone.SUCCESS if ok else ui.Tone.DANGER)
                                            if ui.button("Merge", variant=ui.ButtonVariant.GHOST):
                                                ok, msg = git_merge_branch(repo_path, br.name)
                                                state.refresh_git()
                                                state.notify(msg, ui.Tone.SUCCESS if ok else ui.Tone.DANGER)
                                            if not br.is_remote:
                                                if ui.confirm_button("Del", confirm_label="Delete?"):
                                                    ok, msg = git_delete_branch(repo_path, br.name)
                                                    state.refresh_git()
                                                    state.notify(msg, ui.Tone.NEUTRAL if ok else ui.Tone.DANGER)

                            if gs.tags:
                                ui.separator()
                                ui.muted("TAGS")
                                for idx, tg in enumerate(gs.tags):
                                    with ui.id_scope(f"tg_{idx}_{tg.name}"):
                                        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=6):
                                            ui.badge(f"🏷 {tg.name}", tone=ui.Tone.WARNING)
                                            ui.muted(f"{tg.short_sha} · {tg.subject[:34]}")
                                            ui.spacer()
                                            if ui.confirm_button("Del", confirm_label="Drop?"):
                                                ok, msg = git_delete_tag(repo_path, tg.name)
                                                state.refresh_git()
                                                state.notify(msg, ui.Tone.NEUTRAL if ok else ui.Tone.DANGER)

                elif _lazy_pane == 2:
                    with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=6):
                        ui.heading("Commit Log", level=4)
                        ui.spacer()
                        if len(gs.recent_commits) >= 2:
                            with ui.id_scope("lazy_undo_head"):
                                if ui.confirm_button("Undo Last (Soft)", confirm_label="Reset HEAD~1?"):
                                    ok, msg = git_undo_last_commit(repo_path)
                                    state.refresh_git()
                                    state.notify(msg, ui.Tone.ACCENT if ok else ui.Tone.DANGER)

                    with ui.scroll("lazy_commits_scroll", width=ui.FILL, height=ui.FILL):
                        with ui.column(width=ui.FILL, gap=6):
                            for idx, cm in enumerate(gs.recent_commits):
                                is_sel = _diff_kind == "commit" and _diff_sha == cm.full_sha
                                with ui.id_scope(f"cm_card_{idx}_{cm.sha}"):
                                    with ui.card(width=ui.FILL, pad=8, gap=4, selected=is_sel):
                                        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=6):
                                            ui.code(cm.sha[:7])
                                            ui.badge(cm.action, tone=ui.Tone.ACCENT)
                                            if cm.refs:
                                                ui.badge(cm.refs[:24], tone=ui.Tone.SUCCESS)
                                            ui.spacer()
                                            ui.muted(cm.date_iso)

                                        ui.label(cm.subject)
                                        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=6):
                                            ui.muted(cm.author)
                                            ui.spacer()
                                            if ui.button(
                                                "Diff",
                                                variant=ui.ButtonVariant.SECONDARY if is_sel else ui.ButtonVariant.OUTLINE,
                                            ):
                                                _diff_kind = "commit"
                                                _diff_sha = cm.full_sha
                                                c_files = git_commit_files(repo_path, cm.full_sha)
                                                _diff_path = c_files[0][1] if c_files else ""
                                            if ui.button("Cherry-Pick", variant=ui.ButtonVariant.GHOST):
                                                ok, msg = git_cherry_pick(repo_path, cm.full_sha)
                                                state.refresh_git()
                                                state.notify(msg, ui.Tone.SUCCESS if ok else ui.Tone.DANGER)
                                            if ui.confirm_button("Revert", confirm_label="Revert?"):
                                                ok, msg = git_revert_commit(repo_path, cm.full_sha)
                                                state.refresh_git()
                                                state.notify(msg, ui.Tone.WARNING if ok else ui.Tone.DANGER)

                else:
                    with ui.row(width=ui.FILL, gap=6, align=ui.Align.CENTER):
                        _stash_msg = ui.input(
                            "lazy_stash_msg",
                            _stash_msg,
                            placeholder="Stash description...",
                            clearable=True,
                            width=ui.GROW(),
                        )
                        with ui.id_scope("stash_u_chk"):
                            _stash_untracked = ui.checkbox("-u", _stash_untracked)
                        if ui.button("Push Stash", icon=ui.Icon.ARCHIVE, variant=ui.ButtonVariant.PRIMARY):
                            ok, msg = git_stash_push(repo_path, _stash_msg, include_untracked=_stash_untracked)
                            if ok:
                                _stash_msg = ""
                            state.refresh_git()
                            state.notify(msg, ui.Tone.SUCCESS if ok else ui.Tone.DANGER)

                    with ui.scroll("lazy_stash_scroll", width=ui.FILL, height=ui.FILL):
                        with ui.column(width=ui.FILL, gap=6):
                            if not gs.stashes:
                                ui.empty_state(
                                    "No stashes saved",
                                    description="Stash dirty working-tree files before switching branches or pulling.",
                                    icon=ui.Icon.ARCHIVE,
                                )
                            for idx, st in enumerate(gs.stashes):
                                is_sel = _diff_kind == "stash" and _diff_stash_ref == st.ref
                                with ui.id_scope(f"stash_{idx}_{st.ref}"):
                                    with ui.card(width=ui.FILL, pad=10, gap=4, selected=is_sel):
                                        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=6):
                                            ui.badge(st.ref, tone=ui.Tone.INFO)
                                            if st.branch:
                                                ui.muted(f"on {st.branch}")
                                            ui.spacer()
                                            if ui.button("Inspect", variant=ui.ButtonVariant.SECONDARY if is_sel else ui.ButtonVariant.GHOST):
                                                _diff_kind = "stash"
                                                _diff_stash_ref = st.ref
                                            if ui.button("Apply", variant=ui.ButtonVariant.OUTLINE):
                                                ok, msg = git_stash_apply(repo_path, st.ref)
                                                state.refresh_git()
                                                state.notify(msg, ui.Tone.SUCCESS if ok else ui.Tone.DANGER)
                                            if ui.button("Pop", variant=ui.ButtonVariant.SECONDARY):
                                                ok, msg = git_stash_pop(repo_path, st.ref)
                                                state.refresh_git()
                                                state.notify(msg, ui.Tone.SUCCESS if ok else ui.Tone.DANGER)
                                            if ui.confirm_button("Drop", confirm_label="Drop?"):
                                                ok, msg = git_stash_drop(repo_path, st.ref)
                                                state.refresh_git()
                                                state.notify(msg, ui.Tone.NEUTRAL if ok else ui.Tone.DANGER)
                                        ui.label(st.message)

            # Conventional Commit Composer
            with ui.card(id="lazy_commit_composer", width=ui.FILL, pad=12, gap=8):
                with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8):
                    ui.icon(ui.Icon.GIT_BRANCH, size=16, color=ui.Color.ACCENT)
                    ui.label("Commit Composer")
                    ui.spacer()
                    with ui.id_scope("cm_composer_flags"):
                        _show_commit_body = ui.checkbox("Body", _show_commit_body)
                        _commit_amend = ui.checkbox("Amend", _commit_amend)

                with ui.row(width=ui.FILL, gap=6, align=ui.Align.CENTER):
                    _act_idx = ui.select("cm_act_sel", COMMIT_ACTIONS, _act_idx, width=100)
                    _commit_scope = ui.input("cm_scope_in", _commit_scope, placeholder="scope", width=90)
                    _commit_summary = ui.input(
                        "cm_summary_in",
                        _commit_summary,
                        placeholder="concise commit reason...",
                        clearable=True,
                        width=ui.GROW(),
                    )
                    if ui.button(
                        f"Commit ({len(staged_files)})",
                        icon=ui.Icon.CHECK,
                        variant=ui.ButtonVariant.PRIMARY,
                    ):
                        act = COMMIT_ACTIONS[_act_idx]
                        scope_part = f"({_commit_scope.strip()})" if _commit_scope.strip() else ""
                        reason = _commit_summary.strip()
                        if not reason:
                            state.notify("Enter a commit summary.", ui.Tone.WARNING)
                        elif not staged_files and not _commit_amend:
                            state.notify("Stage at least one file before committing.", ui.Tone.WARNING)
                        else:
                            full_subj = f"{act}{scope_part}: {reason}"
                            ok, msg = git_commit(
                                repo_path,
                                full_subj,
                                body=_commit_body if _show_commit_body else "",
                                amend=_commit_amend,
                            )
                            if ok:
                                _commit_summary = ""
                                _commit_body = ""
                                _commit_amend = False
                            state.refresh_git()
                            state.notify(msg, ui.Tone.SUCCESS if ok else ui.Tone.DANGER)

                if _show_commit_body:
                    _commit_body = ui.textarea(
                        "cm_body_area",
                        _commit_body,
                        placeholder="Extended commit description / motivation...",
                        width=ui.FILL,
                        height=72.0,
                    )

        sp.next()

        # ================= RIGHT PANE: Side-by-Side / Inline Diff Inspector =================
        with ui.card(id="lazy_diff_card", width=ui.FILL, height=ui.FILL, pad=12, gap=8):
            old_txt, new_txt, lang = "", "", ""
            old_title, new_title = "Before", "After"
            header_title = "Diff Inspector"

            if _diff_kind == "staged" and _diff_path:
                old_txt, new_txt, lang = git_file_diff_pair(repo_path, _diff_path, staged=True)
                old_title, new_title = f"HEAD:{_diff_path}", f"Index (Staged):{_diff_path}"
                header_title = f"Staged · {_diff_path}"
            elif _diff_kind == "worktree" and _diff_path:
                old_txt, new_txt, lang = git_file_diff_pair(repo_path, _diff_path, staged=False)
                old_title, new_title = f"Index:{_diff_path}", f"Working Tree:{_diff_path}"
                header_title = f"Unstaged · {_diff_path}"
            elif _diff_kind == "commit" and _diff_sha:
                c_files = git_commit_files(repo_path, _diff_sha)
                if c_files and (not _diff_path or _diff_path not in [p for _, p in c_files]):
                    _diff_path = c_files[0][1]
                if _diff_path:
                    old_txt, new_txt, lang = git_commit_file_diff_pair(repo_path, _diff_sha, _diff_path)
                    old_title, new_title = f"{_diff_sha[:7]}^:{_diff_path}", f"{_diff_sha[:7]}:{_diff_path}"
                header_title = f"Commit {_diff_sha[:8]} · {_diff_path or 'no files'}"
            elif _diff_kind == "stash" and _diff_stash_ref:
                old_txt, new_txt = git_stash_diff_pair(repo_path, _diff_stash_ref)
                old_title, new_title = f"{_diff_stash_ref} Summary", f"{_diff_stash_ref} Patch"
                header_title = f"Stash · {_diff_stash_ref}"

            with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8):
                ui.icon(ui.Icon.CODE, size=16, color=ui.Color.ACCENT)
                ui.heading(header_title, level=4)
                ui.spacer()
                _diff_split_mode = ui.segmented("lazy_diff_mode", ["Split", "Inline"], _diff_split_mode)

            if _diff_kind == "commit" and _diff_sha:
                c_files = git_commit_files(repo_path, _diff_sha)
                if c_files:
                    with ui.row(width=ui.FILL, gap=6, wrap=True):
                        for f_idx, (f_st, f_path) in enumerate(c_files[:12]):
                            is_f_sel = _diff_path == f_path
                            with ui.id_scope(f"cm_fchip_{f_idx}"):
                                if ui.chip(f"{f_st} {f_path}", is_f_sel) and not is_f_sel:
                                    _diff_path = f_path

            ui.diff_view(
                "lazygit_diff_view",
                old_txt,
                new_txt,
                mode=ui.DiffMode.SPLIT if _diff_split_mode == 0 else ui.DiffMode.INLINE,
                language=lang or None,
                old_title=old_title,
                new_title=new_title,
                width=ui.FILL,
                height=540.0,
            )

    _lazy_split_ratio = sp.ratio


def _draw_commit_graph_tab(state: HibiState, repo_path: str) -> None:
    global _selected_graph_row, _graph_commit_file_idx, _diff_split_mode, _graph_split_ratio

    gs = state.git_stats
    rows = gs.commit_graph_rows
    if not rows:
        ui.empty_state("No commit history yet", description="Make your first commit in the LazyGit tab.", icon=ui.Icon.GIT_BRANCH)
        return

    if _selected_graph_row < 0 or _selected_graph_row >= len(rows):
        _selected_graph_row = 0

    with ui.split("commit_graph_split", _graph_split_ratio, vertical=True, width=ui.FILL, height=ui.GROW()) as sp:
        with ui.card(width=ui.FILL, height=ui.FILL, pad=12, gap=8):
            with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8):
                ui.icon(ui.Icon.GIT_BRANCH, size=18, color=ui.Color.ACCENT)
                ui.heading("Branch & Merge Lane Graph", level=3)
                ui.spacer()
                ui.muted(f"Showing {len(rows)} commits across branches & tags · Click any commit node to inspect diff")

            cg_res = ui.commit_graph(
                "hibi_real_commit_graph",
                rows,
                width=ui.FILL,
                height=265.0,
                selected=_selected_graph_row,
            )
            if cg_res.clicked and 0 <= cg_res.selected < len(rows):
                _selected_graph_row = cg_res.selected
                _graph_commit_file_idx = 0

        sp.next()

        sel_cm = rows[_selected_graph_row]
        full_sha = sel_cm["full_sha"]
        changed = git_commit_files(repo_path, full_sha)
        if _graph_commit_file_idx >= len(changed):
            _graph_commit_file_idx = 0

        with ui.card(width=ui.FILL, height=ui.FILL, pad=12, gap=8):
            with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8):
                ui.code(sel_cm["hash"])
                if sel_cm["refs"]:
                    ui.badge(sel_cm["refs"], tone=ui.Tone.SUCCESS)
                ui.label(sel_cm["message"])
                ui.spacer()
                ui.muted(f"{sel_cm['author']} · {sel_cm['date']}")
                _diff_split_mode = ui.segmented("cg_diff_mode", ["Split", "Inline"], _diff_split_mode)

            if changed:
                with ui.row(width=ui.FILL, gap=6, wrap=True):
                    for i, (st_ch, fp) in enumerate(changed[:12]):
                        is_sel_f = i == _graph_commit_file_idx
                        with ui.id_scope(f"cg_file_{i}"):
                            if ui.chip(f"{st_ch} {fp}", is_sel_f) and not is_sel_f:
                                _graph_commit_file_idx = i

                active_fp = changed[_graph_commit_file_idx][1]
                old_t, new_t, lang = git_commit_file_diff_pair(repo_path, full_sha, active_fp)
                ui.diff_view(
                    "cg_commit_diff",
                    old_t,
                    new_t,
                    mode=ui.DiffMode.SPLIT if _diff_split_mode == 0 else ui.DiffMode.INLINE,
                    language=lang or None,
                    old_title=f"{sel_cm['hash']}^:{active_fp}",
                    new_title=f"{sel_cm['hash']}:{active_fp}",
                    width=ui.FILL,
                    height=245.0,
                )
            else:
                ui.muted("Empty commit (no file tree changes).")

    _graph_split_ratio = sp.ratio


def _draw_node_editor_tab(state: HibiState, project_id: str, repo_path: str) -> None:
    global _node_view, _new_arch_node_title, _new_arch_node_note

    gs = state.git_stats
    saved = state.db.get_repo_graph_state(project_id)
    positions: dict[str, list[float]] = saved.get("positions", {})
    custom_nodes: list[dict[str, Any]] = saved.get("custom_nodes", [])
    custom_links: list[list[int]] = saved.get("custom_links", [])
    positions_dirty = False

    with ui.card(width=ui.FILL, height=ui.GROW(), pad=12, gap=10):
        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8):
            ui.icon(ui.Icon.GIT_BRANCH, size=18, color=ui.Color.ACCENT)
            ui.heading("Interactive Repository Node Editor", level=3)
            ui.muted("Drag nodes · Connect workflow pins · Pan & zoom")
            ui.spacer()

            _new_arch_node_title = ui.input(
                "ne_custom_title",
                _new_arch_node_title,
                placeholder="Custom module / milestone node...",
                width=200,
            )
            _new_arch_node_note = ui.input(
                "ne_custom_note",
                _new_arch_node_note,
                placeholder="Note / owner...",
                width=135,
            )
            if ui.button("Add Node", icon=ui.Icon.PLUS, variant=ui.ButtonVariant.SECONDARY):
                if _new_arch_node_title.strip():
                    custom_nodes.append(
                        {
                            "title": _new_arch_node_title.strip(),
                            "note": _new_arch_node_note.strip() or "Architecture node",
                        }
                    )
                    saved["custom_nodes"] = custom_nodes
                    state.db.set_repo_graph_state(project_id, saved)
                    _new_arch_node_title = ""
                    _new_arch_node_note = ""

            if ui.button("Reset Layout", icon=ui.Icon.REFRESH_CW, variant=ui.ButtonVariant.GHOST):
                saved["positions"] = {}
                positions = {}
                state.db.set_repo_graph_state(project_id, saved)
                _node_view = ui.NodeView(x=15.0, y=15.0, zoom=0.88)

        def _pos(nid: int, default_x: float, default_y: float) -> tuple[float, float]:
            pair = positions.get(str(nid))
            if isinstance(pair, list) and len(pair) == 2:
                return float(pair[0]), float(pair[1])
            return default_x, default_y

        def _track_pos(nid: int, old_x: float, old_y: float, nd: ui.NodeScope) -> None:
            nonlocal positions_dirty
            if abs(nd.x - old_x) > 0.5 or abs(nd.y - old_y) > 0.5:
                positions[str(nid)] = [round(nd.x, 1), round(nd.y, 1)]
                positions_dirty = True

        links_to_draw: list[tuple[int, int, int]] = []
        next_link_id = 9000

        with ui.box(width=ui.FILL, height=560.0):
            with ui.node_editor("hibi_git_node_editor", _node_view, width=ui.FILL, height=560.0) as ed:
                if ed:
                    if gs.remote_url:
                        rx, ry = _pos(100, 24.0, 40.0)
                        with ed.node(100, rx, ry, "Remote: origin", width=205, icon=ui.Icon.GLOBE) as nd:
                            with ed.content():
                                ui.muted(gs.remote_url[:30])
                            ed.output(1001, "fetch / push")
                        _track_pos(100, rx, ry, nd)

                    top_commits = gs.recent_commits[:5]
                    sha_to_idx = {c.full_sha: i for i, c in enumerate(top_commits)}
                    for i, cm in enumerate(top_commits):
                        nid = 400 + i
                        col_idx = len(top_commits) - 1 - i
                        default_x = 40.0 + col_idx * 235.0
                        default_y = 225.0 + (i % 2) * 85.0
                        nx, ny = _pos(nid, default_x, default_y)
                        in_pin = 4000 + i * 2
                        out_pin = 4000 + i * 2 + 1
                        with ed.node(nid, nx, ny, f"[{cm.sha[:7]}] {cm.action}", width=205, icon=ui.Icon.GIT_BRANCH) as nd:
                            ed.input(in_pin, "parent")
                            with ed.content():
                                ui.label(cm.subject[:25])
                                ui.muted(f"{cm.author[:15]} · {cm.date_iso}")
                            ed.output(out_pin, "tree / child")
                        _track_pos(nid, nx, ny, nd)

                        for p_sha in cm.parents[:2]:
                            if p_sha in sha_to_idx:
                                p_idx = sha_to_idx[p_sha]
                                parent_out_pin = 4000 + p_idx * 2 + 1
                                links_to_draw.append((next_link_id, parent_out_pin, in_pin))
                                next_link_id += 1

                    local_branches = [b for b in gs.branches if not b.is_remote][:4]
                    for i, br in enumerate(local_branches):
                        nid = 200 + i
                        bx, by = _pos(nid, 260.0 + i * 225.0, 36.0)
                        in_pin = 2000 + i * 2
                        out_pin = 2000 + i * 2 + 1
                        title_lbl = f"{'★ ' if br.is_current else ''}Branch: {br.name}"
                        with ed.node(nid, bx, by, title_lbl, width=195, icon=ui.Icon.GIT_BRANCH) as nd:
                            ed.input(in_pin, "tip commit")
                            with ed.content():
                                ui.muted(f"HEAD {br.short_sha} {br.track}")
                            ed.output(out_pin, "worktree")
                        _track_pos(nid, bx, by, nd)

                        if gs.remote_url and br.upstream:
                            links_to_draw.append((next_link_id, 1001, in_pin))
                            next_link_id += 1

                        for c_i, cm in enumerate(top_commits):
                            if cm.sha.startswith(br.short_sha) or br.short_sha.startswith(cm.sha):
                                links_to_draw.append((next_link_id, 4000 + c_i * 2 + 1, in_pin))
                                next_link_id += 1
                                break

                    wx, wy = _pos(500, 260.0 + max(1, len(local_branches)) * 225.0, 50.0)
                    staged_cnt = sum(1 for f in gs.status_files if f.staged)
                    dirty_cnt = sum(1 for f in gs.status_files if f.has_unstaged)
                    with ed.node(500, wx, wy, "Working Tree & Index", width=210, icon=ui.Icon.FOLDER) as nd:
                        ed.input(5000, "checked out")
                        with ed.content():
                            ui.muted(f"{staged_cnt} staged · {dirty_cnt} modified")
                            for sf in gs.status_files[:4]:
                                ui.muted(f"{sf.status} {sf.path[:24]}")
                        ed.output(5001, "next commit")
                    _track_pos(500, wx, wy, nd)

                    for i, br in enumerate(local_branches):
                        if br.is_current:
                            links_to_draw.append((next_link_id, 2000 + i * 2 + 1, 5000))
                            next_link_id += 1

                    for i, cnode in enumerate(custom_nodes):
                        nid = 600 + i
                        cx, cy = _pos(nid, 50.0 + i * 225.0, 410.0)
                        in_pin = 6000 + i * 2
                        out_pin = 6000 + i * 2 + 1
                        with ed.node(nid, cx, cy, cnode.get("title", "Node"), width=200, icon=ui.Icon.LAYERS) as nd:
                            ed.input(in_pin, "depends on")
                            with ed.content():
                                ui.muted(cnode.get("note", ""))
                            ed.output(out_pin, "triggers")
                        _track_pos(nid, cx, cy, nd)

                    for lid, src_p, dst_p in links_to_draw:
                        ed.link(lid, src_p, dst_p)
                    for idx, pair in enumerate(custom_links):
                        if len(pair) == 2:
                            ed.link(12000 + idx, int(pair[0]), int(pair[1]))

            _node_view = ed.view
            ui.canvas_controls("git_ne_controls", _node_view)

        if ed.created_links:
            for from_pin, to_pin in ed.created_links:
                pair = [from_pin, to_pin]
                if pair not in custom_links:
                    custom_links.append(pair)
                    positions_dirty = True

        if ed.removed_links:
            for rem_id in ed.removed_links:
                if rem_id >= 12000:
                    del_idx = rem_id - 12000
                    if 0 <= del_idx < len(custom_links):
                        custom_links.pop(del_idx)
                        positions_dirty = True

        if positions_dirty:
            saved["positions"] = positions
            saved["custom_links"] = custom_links
            state.db.set_repo_graph_state(project_id, saved)


def _draw_flow_dag_tab(state: HibiState) -> None:
    global _dag_top_down, _dag_selected

    gs = state.git_stats
    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, int]] = []

    remote_idx = -1
    if gs.remote_url:
        remote_idx = len(nodes)
        nodes.append({"label": "origin", "detail": gs.remote_url[:28], "tone": ui.Tone.INFO})

    branch_indices: dict[str, int] = {}
    for br in [b for b in gs.branches if not b.is_remote][:4]:
        b_idx = len(nodes)
        branch_indices[br.short_sha] = b_idx
        nodes.append(
            {
                "label": f"⎇ {br.name}",
                "detail": "HEAD" if br.is_current else br.short_sha,
                "tone": ui.Tone.SUCCESS if br.is_current else ui.Tone.ACCENT,
            }
        )
        if remote_idx >= 0 and br.upstream:
            edges.append({"from": remote_idx, "to": b_idx})

    commit_node_map: dict[str, int] = {}
    top_cm = gs.recent_commits[:8]
    for cm in top_cm:
        c_idx = len(nodes)
        commit_node_map[cm.full_sha] = c_idx
        nodes.append(
            {
                "label": f"{cm.sha[:7]} · {cm.action}",
                "detail": cm.subject[:26],
                "tone": ui.Tone.ACCENT,
            }
        )
        for b_sha, b_node in branch_indices.items():
            if cm.sha.startswith(b_sha) or b_sha.startswith(cm.sha):
                edges.append({"from": b_node, "to": c_idx})

    for cm in top_cm:
        src_c = commit_node_map[cm.full_sha]
        for p_sha in cm.parents[:2]:
            if p_sha in commit_node_map:
                edges.append({"from": src_c, "to": commit_node_map[p_sha]})

    for sf in gs.status_files[:5]:
        f_idx = len(nodes)
        nodes.append(
            {
                "label": sf.path.split("/")[-1],
                "detail": f"Status: {sf.status}",
                "tone": ui.Tone.WARNING if sf.has_unstaged else ui.Tone.SUCCESS,
            }
        )
        if top_cm:
            edges.append({"from": f_idx, "to": commit_node_map[top_cm[0].full_sha]})

    with ui.row(width=ui.FILL, height=ui.GROW(), gap=14):
        with ui.card(width=ui.GROW(), height=ui.FILL, pad=14, gap=10):
            with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8):
                ui.icon(ui.Icon.GIT_BRANCH, size=18, color=ui.Color.ACCENT)
                ui.heading("Repository Topology Graph (DAG)", level=3)
                ui.spacer()
                with ui.id_scope("dag_td_scope"):
                    _dag_top_down = ui.checkbox("Top-Down Layout", _dag_top_down)

            if nodes:
                g_res = ui.graph_view(
                    "hibi_repo_dag",
                    nodes,
                    edges,
                    width=ui.FILL,
                    height=520.0,
                    top_down=_dag_top_down,
                    selected=_dag_selected,
                )
                if g_res.clicked:
                    _dag_selected = g_res.selected
            else:
                ui.muted("No graph nodes available.")

        with ui.card(width=305, height=ui.FILL, pad=14, gap=10):
            ui.heading("Action Distribution", level=3)
            if gs.action_counts:
                vals = [float(v) for v in list(gs.action_counts.values())[:6]]
                lbls = list(gs.action_counts.keys())[:6]
                ui.donut_chart("git_act_donut", vals, lbls, width=260, height=210.0, format="%.0f")
                items = [ui.VizItem(label=k, value=float(v)) for k, v in list(gs.action_counts.items())[:6]]
                ui.bar_list("git_act_barlist", items, width=ui.FILL, format="%.0f")
            else:
                ui.muted("No commits analyzed yet.")


def _draw_blame_and_console_tab(state: HibiState, project_id: str, repo_path: str) -> None:
    global _blame_file_idx

    gs = state.git_stats
    term = _ensure_terminal(repo_path, project_id)

    with ui.column(width=ui.FILL, height=ui.GROW(), gap=12):
        with ui.card(width=ui.FILL, pad=12, gap=8):
            with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8):
                ui.icon(ui.Icon.CODE, size=16, color=ui.Color.ACCENT)
                ui.heading("Git Blame Inspector", level=4)
                if gs.tracked_files:
                    if _blame_file_idx >= len(gs.tracked_files):
                        _blame_file_idx = 0
                    _blame_file_idx = ui.combobox(
                        "git_blame_file_cb",
                        gs.tracked_files,
                        _blame_file_idx,
                        width=360,
                    )

            if gs.tracked_files:
                target_file = gs.tracked_files[_blame_file_idx]
                b_lines, b_lc, b_commits, b_lang, now_ts = git_file_blame(repo_path, target_file)
                if b_lines and b_commits:
                    ui.blame(
                        "hibi_git_blame",
                        b_lines,
                        b_lc,
                        b_commits,
                        width=ui.FILL,
                        height=300.0,
                        lang=b_lang or "",
                        now=now_ts,
                    )
                else:
                    ui.muted(f"Unable to blame {target_file} (binary or uncommitted).")
            else:
                ui.muted("No tracked files in repository yet.")

        with ui.card(width=ui.FILL, pad=10, gap=6):
            with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8):
                ui.icon(ui.Icon.TERMINAL, size=16, color=ui.Color.ACCENT)
                ui.heading("Git Command Console", level=4)
                ui.spacer()
                with ui.id_scope("git_term_quick"):
                    if ui.button("git status -sb", variant=ui.ButtonVariant.GHOST):
                        term.write("\x1b[1;32m$ git status -sb\x1b[0m\n")
                        _, out = git_run_subcommand(repo_path, "status -sb")
                        term.write(out + "\n")
                    if ui.button("git branch -vv", variant=ui.ButtonVariant.GHOST):
                        term.write("\x1b[1;32m$ git branch -vv\x1b[0m\n")
                        _, out = git_run_subcommand(repo_path, "branch -vv")
                        term.write(out + "\n")
                    if ui.button("Clear", variant=ui.ButtonVariant.GHOST):
                        term.clear()

            t_res = ui.terminal("hibi_git_term", term, width=ui.FILL, height=195.0, prompt="git> ")
            if t_res.command and t_res.command.strip():
                cmd = t_res.command.strip()
                term.write(f"\x1b[1;32m$ git {cmd.removeprefix('git ').strip()}\x1b[0m\n")
                ok, out = git_run_subcommand(repo_path, cmd)
                color_prefix = "" if ok else "\x1b[31m"
                color_reset = "" if ok else "\x1b[0m"
                term.write(f"{color_prefix}{out}{color_reset}\n")
                state.refresh_git()
