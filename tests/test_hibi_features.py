from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
import subprocess
import tempfile
import unittest

import nexa as ui

from hibi.app import render_hibi
from hibi.db import Database, PERSONAL_PROJECT_ID, compute_markdown_checklist, dump_tags, parse_tags
from hibi.git_info import (
    git_checkout_branch,
    git_commit,
    git_commit_file_diff_pair,
    git_commit_files,
    git_create_branch,
    git_create_tag,
    git_discard_file,
    git_file_blame,
    git_file_diff_pair,
    git_run_subcommand,
    git_stage_all,
    git_stage_file,
    git_stash_apply,
    git_stash_drop,
    git_stash_pop,
    git_stash_push,
    git_undo_last_commit,
    git_unstage_file,
    inspect_repo,
)
from hibi.i18n import has_rtl_chars, join_git_url, split_git_url, tr
from hibi.pomodoro import (
    BLACKHOLE_CAP_SECONDS,
    FAST_SESSION_SECONDS,
    PomodoroEngine,
    fa_digits,
    format_focus_hm,
    format_focus_words,
    format_pomo_clock,
    format_pomo_elapsed_clock,
    format_pomo_ring,
)
from hibi.state import HibiState, color_to_hex, hex_to_color


class HibiUpgradeTests(unittest.TestCase):
    def test_git_link_prefix_helpers(self) -> None:
        idx, slug = split_git_url("https://github.com/x017/hibi")
        self.assertEqual(idx, 0)
        self.assertEqual(slug, "x017/hibi")
        self.assertEqual(join_git_url(0, "x017/hibi"), "https://github.com/x017/hibi")
        # Pasting full URL should never duplicate prefix
        self.assertEqual(
            join_git_url(0, "https://github.com/x017/hibi"),
            "https://github.com/x017/hibi",
        )
        self.assertEqual(
            join_git_url(1, "team/core"),
            "https://gitlab.com/team/core",
        )

    def test_markdown_checklist_progress_sync_and_tags(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "test.db")
            pid = db.add_project("Demo", tmp, "https://github.com/x017/hibi")

            md = (
                "# Milestone Plan\n"
                "- [x] Step 1\n"
                "- [ ] Step 2\n"
                "- [x] Step 3\n"
                "- [ ] Step 4\n"
                "```markdown\n- [x] ignored inside code fence\n```\n"
            )
            chk = compute_markdown_checklist(md)
            self.assertEqual(chk, (2, 4, 50))

            tid = db.add_task(
                pid,
                "Ship v2.0",
                priority="high",
                due_date="2026-12-15",
                start_date="2026-12-01",
                tags=["milestone", "feature"],
                description=md,
                is_milestone=True,
                milestone_label="v2.0",
            )
            task = db.get_task(tid)
            self.assertIsNotNone(task)
            assert task is not None
            self.assertTrue(task["is_milestone"])
            self.assertEqual(task["progress"], 50)
            self.assertEqual(task["tags_list"], ["milestone", "feature"])
            self.assertEqual(task["completed"], 0)

            # Check remaining items -> auto 100% and completed!
            all_done_md = md.replace("- [ ]", "- [x]")
            db.update_task(tid, description=all_done_md)
            updated = db.get_task(tid)
            assert updated is not None
            self.assertEqual(updated["progress"], 100)
            self.assertEqual(updated["completed"], 1)

            # Notes with multi-select tags & disk save
            nid = db.add_note(
                pid,
                title="Architecture Guide",
                folder="Specs",
                content="# Architecture\n\n- [x] SQLite migrations\n- [ ] Persian RTL\n",
                tags=["docs", "design"],
                pinned=True,
            )
            saved_md = db.save_note_to_disk(nid, Path(tmp) / "exported_spec.md")
            self.assertTrue(saved_md.exists())
            self.assertIn("# Architecture", saved_md.read_text(encoding="utf-8"))

            # Local work hours across multiple projects
            pid2 = db.add_project("Second", tmp)
            today = date.today().isoformat()
            yesterday = (date.today() - timedelta(days=1)).isoformat()
            db.add_task_work_seconds(pid, tid, 3600, work_date=today)
            db.add_task_work_seconds(pid2, "", 5400, work_date=today)
            db.add_task_work_seconds(pid, "", 1800, work_date=yesterday)

            global_map = db.daily_work_map(project_id=None)
            proj1_map = db.daily_work_map(project_id=pid)
            self.assertAlmostEqual(global_map[today], 2.5, places=2)
            self.assertAlmostEqual(proj1_map[today], 1.0, places=2)
            self.assertAlmostEqual(global_map[yesterday], 0.5, places=2)

    def test_lazygit_operations_on_temp_repo(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(["git", "-C", tmp, "init", "-b", "main"], check=True, capture_output=True)
            subprocess.run(["git", "-C", tmp, "config", "user.name", "Tester"], check=True)
            subprocess.run(["git", "-C", tmp, "config", "user.email", "tester@example.com"], check=True)

            f1 = Path(tmp) / "hello.py"
            f1.write_text("def greet():\n    return 'hi'\n", encoding="utf-8")
            ok, _ = git_stage_file(tmp, "hello.py")
            self.assertTrue(ok)
            ok, _ = git_commit(tmp, "feat: add greet")
            self.assertTrue(ok)

            # Modify file -> inspect unstaged diff -> stage -> commit
            f1.write_text("def greet(name='world'):\n    return f'hi {name}'\n", encoding="utf-8")
            old_t, new_t, lang = git_file_diff_pair(tmp, "hello.py", staged=False)
            self.assertEqual(lang, "python")
            self.assertIn("return 'hi'", old_t)
            self.assertIn("name='world'", new_t)

            # Branch create & checkout
            ok, _ = git_stage_all(tmp)
            self.assertTrue(ok)
            ok, _ = git_commit(tmp, "refactor(core): parameterize greet")
            self.assertTrue(ok)

            ok, _ = git_create_branch(tmp, "feature/stash-test", checkout=True)
            self.assertTrue(ok)
            f1.write_text("# wip\n", encoding="utf-8")
            ok, _ = git_stash_push(tmp, "wip comment")
            self.assertTrue(ok)

            stats = inspect_repo(tmp)
            self.assertTrue(stats.valid)
            self.assertEqual(stats.branch, "feature/stash-test")
            self.assertEqual(len(stats.stashes), 1)
            self.assertGreaterEqual(len(stats.commit_graph_rows), 2)
            self.assertEqual(stats.commit_graph_rows[0]["parent"][0], 1)

            ok, _ = git_stash_pop(tmp, "stash@{0}")
            self.assertTrue(ok)
            ok, _ = git_discard_file(tmp, "hello.py", untracked=False)
            self.assertTrue(ok)

            ok, _ = git_checkout_branch(tmp, "main")
            self.assertTrue(ok)
            ok, _ = git_create_tag(tmp, "v0.1.0", "initial tag")
            self.assertTrue(ok)

            lines, lc, b_commits, b_lang, _ = git_file_blame(tmp, "hello.py")
            self.assertEqual(b_lang, "python")
            self.assertGreaterEqual(len(lines), 2)
            self.assertEqual(len(lines), len(lc))
            self.assertGreaterEqual(len(b_commits), 1)

            c_files = git_commit_files(tmp, stats.recent_commits[0].full_sha)
            self.assertTrue(any(p == "hello.py" for _, p in c_files))
            co_old, co_new, _ = git_commit_file_diff_pair(tmp, stats.recent_commits[0].full_sha, "hello.py")
            self.assertTrue(len(co_new) > 0)

            ok, out = git_run_subcommand(tmp, "status -sb")
            self.assertTrue(ok)
            self.assertIn("main", out)

            ok, _ = git_undo_last_commit(tmp)
            self.assertTrue(ok)
            ok, _ = git_unstage_file(tmp, "hello.py")
            self.assertTrue(ok)

    def test_headless_render_all_views_and_persian_rtl(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "ui_test.db")
            repo_root = str(Path(__file__).resolve().parents[1])
            pid = db.add_project("hibi", repo_root, "https://github.com/x017/hibi")
            db.add_task(
                pid,
                "Complete LazyGit & Node Editor",
                priority="high",
                due_date=date.today().isoformat(),
                tags=["feature", "milestone"],
                description="- [x] Commit graph\n- [x] Node editor\n- [ ] Verify screenshots\n",
                is_milestone=True,
                milestone_label="v1.4",
            )
            db.add_note(
                pid,
                title="Hibi Design Spec",
                folder="Architecture",
                content="# Hibi Design\n\n## Goals\n- [x] Clean UI\n- [ ] Ship v2\n",
                tags=["docs", "design"],
                pinned=True,
            )
            db.add_task_work_seconds(pid, "", 7200, work_date=date.today().isoformat())

            state = HibiState(db=db)
            state.select_project(pid)
            state.work_heatmap_hex = color_to_hex(hex_to_color("#10b981"))

            def run_frames(st: HibiState) -> None:
                app = ui.App("Hibi Headless Verify", width=1320, height=860, theme=ui.ThemeMode.DARK, headless=True)
                try:
                    app.run(lambda ctx: render_hibi(ctx, st, app=app), max_frames=2)
                finally:
                    app.close()

            # Cycle through Startup, Dashboard, all 4 Task tabs, all 4 Git tabs, all 3 Notes modes, Settings, Command Palette, and Persian RTL
            scenarios = [
                ("en", "dashboard", 0, 0, 1, False),
                ("en", "tasks", 0, 0, 1, False),
                ("en", "tasks", 1, 0, 1, False),
                ("en", "tasks", 2, 0, 1, False),
                ("en", "tasks", 3, 0, 1, False),
                ("en", "git", 0, 0, 1, False),
                ("en", "git", 0, 1, 1, False),
                ("en", "git", 0, 2, 1, False),
                ("en", "git", 0, 3, 1, False),
                ("en", "notes", 0, 0, 0, False),
                ("en", "notes", 0, 0, 1, False),
                ("en", "notes", 0, 0, 2, False),
                ("en", "settings", 0, 0, 1, False),
                ("en", "dashboard", 0, 0, 1, True),
                ("fa", "dashboard", 0, 0, 1, False),
                ("fa", "tasks", 1, 0, 1, False),
            ]
            for lang, view, t_tab, g_tab, n_mode, palette in scenarios:
                state.set_language(lang)
                state.current_view = view
                state.tasks_tab = t_tab
                state.git_tab = g_tab
                state.notes_mode = n_mode
                state.cmd_palette_open = palette
                run_frames(state)

            # Also verify Startup screen
            state.select_project("")
            state.set_language("en")
            self.assertEqual(tr(state, "work_time"), "Work Time")
            run_frames(state)

    def test_kanban_board_reorder_and_render(self) -> None:
        import hibi.views.tasks as tasks_mod

        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "kanban_test.db")
            repo_root = str(Path(__file__).resolve().parents[1])
            pid = db.add_project("hibi-kb", repo_root)

            t_backlog = db.add_task(pid, "Backlog spec", col="backlog", priority="low", tags=["docs"])
            t_todo_1 = db.add_task(pid, "First Todo", col="todo", priority="medium", tags=["feature"])
            t_todo_2 = db.add_task(
                pid,
                "Milestone Todo",
                col="todo",
                priority="high",
                tags=["milestone", "urgent"],
                description="- [x] Design\n- [ ] Ship\n",
                is_milestone=True,
                milestone_label="v2.1",
            )
            t_prog = db.add_task(pid, "Active Build", col="in_progress", priority="high")
            t_rev = db.add_task(pid, "PR Review", col="review", priority="medium")
            t_done = db.add_task(pid, "Initial Setup", col="done", priority="low")

            # Verify within-column reordering & cross-column move
            db.reorder_kanban_card(pid, t_todo_1, "todo", 0)
            db.reorder_kanban_card(pid, t_todo_2, "in_progress", 0)
            moved = db.get_task(t_todo_2)
            self.assertIsNotNone(moved)
            self.assertEqual(moved["col"], "in_progress")

            db.reorder_kanban_card(pid, t_prog, "done", 0)
            done_task = db.get_task(t_prog)
            self.assertEqual(done_task["col"], "done")
            self.assertEqual(done_task["completed"], 1)

            state = HibiState(db=db)
            state.select_project(pid)
            state.current_view = "tasks"
            state.tasks_tab = 1
            tasks_mod._kb_quick_col = "in_progress"

            app = ui.App("Kanban Render Test", width=1360, height=880, theme=ui.ThemeMode.DARK, headless=True)
            try:
                app.run(lambda ctx: render_hibi(ctx, state, app=app), max_frames=3)
            finally:
                tasks_mod._kb_quick_col = ""
                app.close()
            self.assertEqual(len({t_backlog, t_todo_1, t_todo_2, t_prog, t_rev, t_done}), 6)

    def test_settings_no_lag_and_all_tabs(self) -> None:
        import time
        from unittest.mock import patch
        from nexa import fonts
        from nexa._context_var import push_current_ui, pop_current_ui
        import hibi.views.settings as settings_mod

        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "settings_perf.db")
            repo_root = str(Path(__file__).resolve().parents[1])
            pid = db.add_project("hibi-perf", repo_root, "https://github.com/x017/hibi")
            state = HibiState(db=db)
            state.select_project(pid)
            state.current_view = "settings"

            app = ui.App("Settings Perf Test", width=1400, height=880, headless=True)
            try:
                ctx = app.ui
                tok = push_current_ui(ctx)
                try:
                    ctx.set_viewport(1400, 880, 1.0)
                    # Warmup frame
                    ctx.begin_frame()
                    render_hibi(ctx, state, app=app)
                    ctx.end_frame()

                    rev_before = db.revision
                    # Verify fonts.find_rtl_font is NEVER called per-frame when rendering Settings!
                    with patch.object(fonts, "find_rtl_font", side_effect=AssertionError("Must not scan fonts per frame")):
                        for tab_idx in range(4):
                            settings_mod._settings_tab = tab_idx
                            t0 = time.perf_counter()
                            ctx.begin_frame()
                            render_hibi(ctx, state, app=app)
                            ctx.end_frame()
                            elapsed_ms = (time.perf_counter() - t0) * 1000.0
                            self.assertLess(elapsed_ms, 25.0)
                    self.assertEqual(db.revision, rev_before)
                finally:
                    settings_mod._settings_tab = 0
                    pop_current_ui(tok)
            finally:
                app.close()

    def test_only_commit_log_graph_in_git_and_no_split_dividers(self) -> None:
        from unittest.mock import patch
        import hibi.app as app_mod
        import hibi.views.git_view as git_view_mod

        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "git_log_repo"
            repo.mkdir()
            subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "dev@hibi.local"], cwd=repo, check=True)
            subprocess.run(["git", "config", "user.name", "Hibi Dev"], cwd=repo, check=True)

            (repo / "a.py").write_text("x = 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-m", "initial commit"], cwd=repo, check=True, capture_output=True)

            (repo / "a.py").write_text("x = 2\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-m", "feat: second step"], cwd=repo, check=True, capture_output=True)

            db = Database(Path(tmp) / "git_log.db")
            pid = db.add_project("git-log-test", str(repo))
            state = HibiState(db=db)
            state.select_project(pid)

            # Verify Node Editor and redundant Flow Graph (DAG) are removed; only Commit Log remains
            cmds, _ = app_mod._build_commands(state)
            self.assertFalse(any("Node Editor" in c.title for c in cmds))
            self.assertFalse(any("Flow Graph" in c.title for c in cmds))
            self.assertTrue(any("Commit Log" in c.title for c in cmds))
            self.assertFalse(hasattr(git_view_mod, "_draw_node_editor_tab"))
            self.assertFalse(hasattr(git_view_mod, "_draw_flow_dag_tab"))

            commit_graph_calls: list[list[dict]] = []
            orig_commit_graph = ui.commit_graph

            def spy_commit_graph(cid, commits, **kwargs):
                commit_graph_calls.append(list(commits))
                return orig_commit_graph(cid, commits, **kwargs)

            # Verify zero ui.split line dividers, zero ui.graph_view, and zero ui.node_editor across views
            with (
                patch.object(ui, "split", side_effect=AssertionError("ui.split divider lines must not be used")),
                patch.object(ui, "graph_view", side_effect=AssertionError("Redundant DAG graph_view must not be used")),
                patch.object(ui, "node_editor", side_effect=AssertionError("node_editor must not be used")),
                patch.object(ui, "metric", side_effect=AssertionError("Double-wrapped ui.metric must not be used")),
                patch.object(ui, "commit_graph", side_effect=spy_commit_graph),
            ):
                for view_name, g_tab in [("dashboard", 0), ("git", 0), ("git", 1), ("git", 2), ("notes", 0), ("tasks", 0)]:
                    state.current_view = view_name
                    state.git_tab = g_tab
                    app = ui.App(f"Verify {view_name} {g_tab}", width=1400, height=880, headless=True)
                    try:
                        app.run(lambda ctx: render_hibi(ctx, state, app=app), max_frames=2)
                    finally:
                        app.close()

            self.assertGreaterEqual(len(commit_graph_calls), 1)
            self.assertEqual(len(commit_graph_calls[0]), 2)

    def test_persian_connected_shaping_in_editable_inputs_and_textareas(self) -> None:
        from nexa._context_var import push_current_ui, pop_current_ui

        self.assertTrue(has_rtl_chars("سلام دنیا"))
        self.assertFalse(has_rtl_chars("Hello world 123"))

        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "fa_test.db")
            repo_root = str(Path(__file__).resolve().parents[1])
            pid = db.add_project("پروژه هیبی", repo_root, "https://github.com/x017/hibi")
            nid = db.add_note(
                pid,
                title="یادداشت‌های روزانه",
                folder="معماری",
                content="# طراحی فارسی\nسلام دنیا — حروف فارسی به‌درستی متصل می‌شوند.\n- [x] تست اول\n",
                tags=["docs"],
            )
            tid = db.add_task(
                pid,
                "بررسی اتصال حروف فارسی در فیلدهای متنی",
                category="طراحی",
                is_milestone=True,
                milestone_label="نسخه ۱.۴",
                description="- [x] ورودی عنوان\n- [ ] ویرایشگر مارک‌داون\n",
            )

            state = HibiState(db=db)
            state.select_project(pid)
            state.set_language("fa")

            sw = ui.SoftwareRenderer()
            ctx = ui.UI(renderer=sw)
            ctx.use_system_font("DejaVu Sans")
            tok = push_current_ui(ctx)
            try:
                for view_name in ("dashboard", "notes", "tasks", "git", "settings"):
                    state.current_view = view_name
                    if view_name == "notes":
                        state.selected_note_id = nid
                    elif view_name == "tasks":
                        state.selected_task_id = tid
                    for _ in range(2):
                        ctx.set_viewport(1400, 900, 1.0)
                        ctx.begin_frame()
                        render_hibi(ctx, state)
                        dd = ctx.end_frame()
                    rgba = sw.render(dd)
                    self.assertEqual(len(rgba), 1400 * 900 * 4)
            finally:
                pop_current_ui(tok)
                ctx.close()
                sw.close()
                db.conn.close()

    def test_diff_viewer_file_switching_and_git_cache(self) -> None:
        from unittest.mock import patch
        import hibi.git_info as git_info_mod
        import hibi.views.git_view as gv

        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "diff_repo"
            repo.mkdir()
            subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "dev@hibi.local"], cwd=repo, check=True)
            subprocess.run(["git", "config", "user.name", "Hibi Dev"], cwd=repo, check=True)

            for i in range(15):
                (repo / f"mod_{i:02d}.py").write_text(f"val = {i}\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-m", "initial 15 files"], cwd=repo, check=True, capture_output=True)

            # Modify 3 files in working tree AND commit another 15-file change so >12 files are selectable!
            for i in range(15):
                (repo / f"mod_{i:02d}.py").write_text(f"val = {i + 100}\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-m", "feat: update all 15 files"], cwd=repo, check=True, capture_output=True)

            (repo / "mod_00.py").write_text("val = 999\n", encoding="utf-8")
            (repo / "mod_01.py").write_text("val = 888\n", encoding="utf-8")

            db = Database(Path(tmp) / "diff.db")
            pid = db.add_project("diff-test", str(repo))
            state = HibiState(db=db)
            state.select_project(pid)

            head_sha = state.git_stats.recent_commits[0].full_sha
            c_files = git_commit_files(str(repo), head_sha)
            self.assertEqual(len(c_files), 15)

            # Verify diff view receives distinct widget IDs & texts when switching files and runs 0 git subprocesses on cached frames
            seen_dv_ids: list[str] = []
            seen_new_texts: list[str] = []
            orig_dv = ui.diff_view

            def spy_dv(dv_id, old_t, new_t, **kw):
                seen_dv_ids.append(dv_id)
                seen_new_texts.append(new_t)
                return orig_dv(dv_id, old_t, new_t, **kw)

            state.current_view = "git"
            state.git_tab = 0
            gv._lazy_subpane = 0
            gv._diff_kind = "worktree"
            gv._diff_path = "mod_00.py"

            app = ui.App("Diff Switch Verify", width=1400, height=880, headless=True)
            try:
                with patch.object(ui, "diff_view", side_effect=spy_dv):
                    app.run(lambda ctx: render_hibi(ctx, state, app=app), max_frames=2)
                self.assertIn("999", seen_new_texts[-1])
                first_dv_id = seen_dv_ids[-1]

                # Second steady-state frame on same file must spawn ZERO git subprocesses!
                app2 = ui.App("Diff Cache Verify", width=1400, height=880, headless=True)
                try:
                    with patch.object(git_info_mod, "_run_git", side_effect=AssertionError("Should hit diff cache")):
                        app2.run(lambda ctx: render_hibi(ctx, state, app=app2), max_frames=2)
                finally:
                    app2.close()

                # Switch to mod_01.py -> widget ID and diff content update immediately!
                gv._diff_path = "mod_01.py"
                app3 = ui.App("Diff Switch File 2", width=1400, height=880, headless=True)
                try:
                    with patch.object(ui, "diff_view", side_effect=spy_dv):
                        app3.run(lambda ctx: render_hibi(ctx, state, app=app3), max_frames=2)
                finally:
                    app3.close()
                self.assertNotEqual(seen_dv_ids[-1], first_dv_id)
                self.assertIn("888", seen_new_texts[-1])

                # Also verify switching to file #15 (mod_14.py, beyond old 12-chip cap) in Commit Graph!
                state.git_tab = 1
                gv._cg_selected_idx = 0
                gv._cg_selected_file = "mod_14.py"
                app4 = ui.App("Commit Graph File 15", width=1400, height=880, headless=True)
                try:
                    with patch.object(ui, "diff_view", side_effect=spy_dv):
                        app4.run(lambda ctx: render_hibi(ctx, state, app=app4), max_frames=2)
                finally:
                    app4.close()
                self.assertIn("114", seen_new_texts[-1])
            finally:
                app.close()

    def test_personal_workspace_seed_guard_and_render(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "personal.db")
            # Auto-seeded exactly once, reserved id, no Git repo attached
            pids = [p["id"] for p in db.list_projects()]
            self.assertIn(PERSONAL_PROJECT_ID, pids)
            personal = next(p for p in db.list_projects() if p["id"] == PERSONAL_PROJECT_ID)
            self.assertEqual(personal["repo_path"], "")
            db.ensure_personal_workspace()
            self.assertEqual(sum(1 for p in db.list_projects() if p["id"] == PERSONAL_PROJECT_ID), 1)
            # The reserved Personal workspace can never be deleted
            db.delete_project(PERSONAL_PROJECT_ID)
            self.assertIn(PERSONAL_PROJECT_ID, [p["id"] for p in db.list_projects()])

            # Startup (no active project) renders the Personal card; opening it
            # must never scrape the CWD repo's Git stats (repo_path is empty)
            db.add_task(PERSONAL_PROJECT_ID, "Buy oat milk", tags=["errand"])
            db.add_note(
                PERSONAL_PROJECT_ID,
                title="Journal",
                folder="Daily",
                content="# Today\n- [x] Walked\n",
                tags=["journal"],
                pinned=True,
            )
            fresh_state = HibiState(db=db)
            self.assertEqual(fresh_state.active_project_id, "")
            app = ui.App("Startup Personal", width=1320, height=860, theme=ui.ThemeMode.DARK, headless=True)
            try:
                app.run(lambda ctx: render_hibi(ctx, fresh_state, app=app), max_frames=2)
                # Persian startup renders the localized Personal card too
                fresh_state.set_language("fa")
                app.run(lambda ctx: render_hibi(ctx, fresh_state, app=app), max_frames=2)
                fresh_state.set_language("en")
            finally:
                app.close()

            fresh_state.open_personal_workspace()
            self.assertEqual(fresh_state.active_project_id, PERSONAL_PROJECT_ID)
            self.assertEqual(fresh_state.current_view, "dashboard")
            self.assertFalse(fresh_state.git_stats.valid)
            self.assertEqual(len(db.list_tasks(PERSONAL_PROJECT_ID)), 1)
            self.assertEqual(len(db.list_notes(PERSONAL_PROJECT_ID)), 1)

            # Every main view renders headless with the personal workspace active
            for view_name in ("dashboard", "pomodoro", "tasks", "git", "notes", "settings"):
                fresh_state.current_view = view_name
                app2 = ui.App(f"Personal {view_name}", width=1400, height=880, theme=ui.ThemeMode.DARK, headless=True)
                try:
                    app2.run(lambda ctx: render_hibi(ctx, fresh_state, app=app2), max_frames=2)
                finally:
                    app2.close()
            fresh_state.current_view = "dashboard"
            db.conn.close()

    def test_f11_fullscreen_toggle_wiring(self) -> None:
        from nexa._context_var import pop_current_ui, push_current_ui

        from hibi.app import _handle_global_shortcuts, _toggle_fullscreen, _x11_toggle_fullscreen

        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "fs.db")
            pid = db.add_project("hibi", str(Path(".").resolve()), "https://github.com/x017/hibi")
            state = HibiState(db=db)
            state.select_project(pid)

            # Headless / offscreen renders: no native window -> pure no-op,
            # never a crash and never a toast.
            _toggle_fullscreen(None, state)
            self.assertIsNone(state.pending_toast)

            # The X11 EWMH path loads libX11, builds the 192-byte event and
            # fails gracefully without an X display (CI/sandbox) -> False.
            result = _x11_toggle_fullscreen(123456)
            self.assertIs(result, False)

            # F11 through the global shortcut pipeline (app=None -> no-op path)
            sw = ui.SoftwareRenderer()
            ctx = ui.UI(renderer=sw)
            ctx.use_system_font("DejaVu Sans")
            tok = push_current_ui(ctx)
            try:
                for _ in range(2):
                    ctx.set_viewport(1200, 800, 1.0)
                    ctx.begin_frame()
                    render_hibi(ctx, state)
                    ctx.end_frame()
                ctx.input_key(ui.Key.F11, True)
                ctx.input_key(ui.Key.F11, False)
                ctx.set_viewport(1200, 800, 1.0)
                ctx.begin_frame()
                render_hibi(ctx, state)  # shortcut fires inside -> no-op toggle
                _handle_global_shortcuts(ctx, state, None)
                ctx.end_frame()
            finally:
                pop_current_ui(tok)
                ctx.close()
                sw.close()
                db.conn.close()


class PomodoroEngineTests(unittest.TestCase):
    """PomodoroEngine: credit timing, break math, Blackhole, fast mode, steppers, formatters."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self._tmp.name) / "pomo_engine.db")
        self.pid = self.db.add_project("hibi", "/home/user/hibi", "https://github.com/x017/hibi")
        self.tid = self.db.add_task(self.pid, "Ship Pomodoro Studio")
        self.eng = PomodoroEngine(self.db)
        # Headless-safe: never spawn the chime player from tick()/confirm_ring()
        self.eng.set_sound_enabled(False)

    def tearDown(self) -> None:
        self.db.conn.close()
        self._tmp.cleanup()

    def test_nominal_credit_and_cycle_increment(self) -> None:
        t0 = 1000.0
        s = self.eng.start_work(self.pid, task_id=self.tid, task_title="Focus", minutes=25, now=t0)
        self.assertEqual(s.ends_at, t0 + 1500.0)
        self.eng.tick(now=t0 + 1499.0, play_audio=False)
        self.assertFalse(s.credited)
        self.assertEqual(self.eng.cycle_count, 0)
        # Credit lands exactly at ends_at
        self.eng.tick(now=t0 + 1500.0, play_audio=False)
        self.assertTrue(s.credited)
        self.assertEqual(self.eng.cycle_count, 1)
        # Idempotent second tick: no double credit, exactly one session row
        self.eng.tick(now=t0 + 1501.0, play_audio=False)
        self.assertEqual(self.eng.cycle_count, 1)
        rows = self.db.conn.execute("SELECT kind, seconds FROM pomodoro_sessions").fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["kind"], "work")
        self.assertEqual(rows[0]["seconds"], 1500)

    def test_confirm_ring_break_anchored_at_work_end(self) -> None:
        t0 = 1000.0
        s = self.eng.start_work(self.pid, task_id=self.tid, task_title="Focus", minutes=25, now=t0)
        # Ring for 60s past ends_at, then confirm
        ns = self.eng.confirm_ring(now=t0 + 1560.0)
        self.assertIsNotNone(ns)
        self.assertTrue(ns.is_break)
        self.assertEqual(ns.kind, "short_break")
        # Break anchored at nominal work end, not at confirm time
        self.assertEqual(ns.started_at, t0 + 1500.0)
        self.assertEqual(ns.ends_at, t0 + 1800.0)
        # Surviving break = (ends_at + break) - t
        self.assertAlmostEqual(ns.remaining_seconds(t0 + 1560.0), 240.0)
        # Credit applied by confirm_ring's internal tick
        self.assertTrue(s.credited)
        self.assertTrue(ns.credited)
        self.assertEqual(self.eng.cycle_count, 1)
        rows = self.db.conn.execute("SELECT kind, seconds FROM pomodoro_sessions").fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["seconds"], 1500)

    def test_exhausted_break_drops_idle_and_resets_long_cycle(self) -> None:
        # (a) Short break fully eaten by ringing -> idle, credit kept, cycle NOT reset
        t0 = 1000.0
        s = self.eng.start_work(self.pid, task_id=self.tid, task_title="Focus", minutes=25, now=t0)
        # Short break would end at t0+1800; confirm 1s late
        ns = self.eng.confirm_ring(now=t0 + 1801.0)
        self.assertIsNone(ns)
        self.assertIsNone(self.eng.session)
        self.assertTrue(s.credited)
        self.assertEqual(self.eng.cycle_count, 1)

        # (b) 4th credit triggers the long break; exhausted long break resets the cycle
        self.eng.cycle_count = 3
        s2 = self.eng.start_work(self.pid, task_id=self.tid, task_title="Focus", minutes=25, now=t0)
        # Long break (20min) would end at t0+2700; confirm 1s late
        ns2 = self.eng.confirm_ring(now=t0 + 2701.0)
        self.assertIsNone(ns2)
        self.assertIsNone(self.eng.session)
        self.assertTrue(s2.credited)
        self.assertEqual(self.eng.cycle_count, 0)

    def test_continue_after_break_resumes_task_and_duration(self) -> None:
        t0 = 1000.0
        s = self.eng.start_work(self.pid, task_id=self.tid, task_title="Deep Work", minutes=30, now=t0)
        # ends_at = t0+1800; confirm 10s into ringing -> short break until t0+2100
        br = self.eng.confirm_ring(now=t0 + 1810.0)
        self.assertIsNotNone(br)
        self.assertEqual(s.resume_task_id, self.tid)
        self.assertEqual(s.resume_work_minutes, 30)
        # Break ringing; resume same task + duration
        ns = self.eng.continue_after_break(now=t0 + 2110.0)
        self.assertIsNotNone(ns)
        self.assertEqual(ns.kind, "work")
        self.assertEqual(ns.task_id, self.tid)
        self.assertEqual(ns.task_title, "Deep Work")
        self.assertEqual(ns.resume_task_id, self.tid)
        self.assertEqual(ns.resume_work_minutes, 30)
        self.assertEqual(ns.nominal_work_seconds, 1800)
        self.assertEqual(ns.ends_at - ns.started_at, 1800.0)
        # Only the first Pomodoro is credited so far
        rows = self.db.conn.execute("SELECT kind, seconds FROM pomodoro_sessions").fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["seconds"], 1800)

    def test_blackhole_cap_and_cancel_discard(self) -> None:
        t0 = 1000.0
        s = self.eng.start_blackhole(self.pid, task_id=self.tid, task_title="Deep", now=t0)
        self.assertTrue(s.is_blackhole)
        self.assertEqual(s.ends_at, 0.0)
        # 20h elapsed -> credit capped at the 16h Blackhole cap
        credited = self.eng.stop_blackhole(now=t0 + 20 * 3600)
        self.assertEqual(credited, BLACKHOLE_CAP_SECONDS)
        self.assertIsNone(self.eng.session)
        rows = self.db.conn.execute("SELECT kind, seconds FROM pomodoro_sessions").fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["kind"], "blackhole")
        self.assertEqual(rows[0]["seconds"], BLACKHOLE_CAP_SECONDS)
        # cancel() discards a Blackhole without recording anything
        self.eng.start_blackhole(self.pid, task_id=self.tid, task_title="Deep", now=t0)
        self.eng.cancel(now=t0 + 60.0)
        self.assertIsNone(self.eng.session)
        rows = self.db.conn.execute("SELECT kind, seconds FROM pomodoro_sessions").fetchall()
        self.assertEqual(len(rows), 1)

    def test_fast_mode_three_second_credit_and_break(self) -> None:
        self.eng.fast_mode = True
        t0 = 1000.0
        s = self.eng.start_work(self.pid, task_id=self.tid, task_title="Quick", now=t0)
        self.assertTrue(s.fast)
        self.assertEqual(s.ends_at, t0 + FAST_SESSION_SECONDS)
        self.eng.tick(now=t0 + FAST_SESSION_SECONDS, play_audio=False)
        self.assertTrue(s.credited)
        rows = self.db.conn.execute("SELECT kind, seconds FROM pomodoro_sessions").fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["seconds"], int(FAST_SESSION_SECONDS))
        # Fast break anchored at confirm time, exactly 3s long
        ns = self.eng.confirm_ring(now=t0 + FAST_SESSION_SECONDS)
        self.assertIsNotNone(ns)
        self.assertTrue(ns.fast)
        self.assertTrue(ns.is_break)
        self.assertEqual(ns.started_at, t0 + FAST_SESSION_SECONDS)
        self.assertEqual(ns.ends_at, t0 + 2 * FAST_SESSION_SECONDS)

    def test_formatter_outputs_english_and_persian(self) -> None:
        self.assertEqual(fa_digits(123), "۱۲۳")
        self.assertEqual(format_pomo_clock(1500, fa=False), "25:00")
        self.assertEqual(format_pomo_clock(1500, fa=True), "۲۵:۰۰")
        self.assertEqual(format_pomo_clock(3600, fa=False), "60:00")
        self.assertEqual(format_pomo_ring(4.5, fa=False), "+00:04")
        self.assertEqual(format_pomo_ring(4.5, fa=True), "+۰۰:۰۴")
        self.assertEqual(format_pomo_elapsed_clock(3725, fa=False), "1:02:05")
        self.assertEqual(format_pomo_elapsed_clock(3725, fa=True), "۱:۰۲:۰۵")
        self.assertEqual(format_focus_hm(9000, fa=False), "2:30")
        self.assertEqual(format_focus_hm(9000, fa=True), "۲:۳۰")
        self.assertEqual(format_focus_words(45, fa=False), "45s")
        self.assertEqual(format_focus_words(45, fa=True), "۴۵ ثانیه")
        self.assertEqual(format_focus_words(9000, fa=False), "2h 30m")
        self.assertEqual(format_focus_words(9000, fa=True), "۲ ساعت و ۳۰ دقیقه")

    def test_interval_steppers_clamp_and_persist(self) -> None:
        # Work: 15..60 step 5
        for _ in range(20):
            self.eng.step_work_minutes(-1)
        self.assertEqual(self.eng.work_minutes, 15)
        self.assertEqual(self.db.get_setting("pomo_work_minutes"), "15")
        for _ in range(20):
            self.eng.step_work_minutes(1)
        self.assertEqual(self.eng.work_minutes, 60)
        self.assertEqual(self.db.get_setting("pomo_work_minutes"), "60")
        # Short break: 1..15 step 1
        for _ in range(20):
            self.eng.step_short_break(-1)
        self.assertEqual(self.eng.short_break_minutes, 1)
        self.assertEqual(self.db.get_setting("pomo_short_break_minutes"), "1")
        for _ in range(20):
            self.eng.step_short_break(1)
        self.assertEqual(self.eng.short_break_minutes, 15)
        # Long break: 10..45 step 5
        for _ in range(20):
            self.eng.step_long_break(-1)
        self.assertEqual(self.eng.long_break_minutes, 10)
        self.assertEqual(self.db.get_setting("pomo_long_break_minutes"), "10")
        for _ in range(20):
            self.eng.step_long_break(1)
        self.assertEqual(self.eng.long_break_minutes, 45)
        # Pomodoros per cycle: 2..8 step 1
        for _ in range(20):
            self.eng.step_per_cycle(-1)
        self.assertEqual(self.eng.per_cycle, 2)
        self.assertEqual(self.db.get_setting("pomo_per_cycle"), "2")
        for _ in range(20):
            self.eng.step_per_cycle(1)
        self.assertEqual(self.eng.per_cycle, 8)
        self.assertEqual(self.db.get_setting("pomo_per_cycle"), "8")


class PomodoroHeadlessUITests(unittest.TestCase):
    """Six Pomodoro screens render headlessly in English and Persian, plus chart click."""

    def test_six_pomodoro_screens_render_english_and_persian(self) -> None:
        import time
        from nexa._context_var import push_current_ui, pop_current_ui
        import hibi.views.pomodoro as pomo_view

        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "pomo_ui.db")
            repo_root = str(Path(__file__).resolve().parents[1])
            pid = db.add_project("hibi", repo_root, "https://github.com/x017/hibi")
            tid = db.add_task(pid, "Ship Pomodoro Studio")
            # Seed focus history so the Focus Profile chart has non-zero values
            db.add_task_work_seconds(pid, tid, 5400, work_date=date.today().isoformat())
            db.add_task_work_seconds(
                pid, tid, 3600, work_date=(date.today() - timedelta(days=1)).isoformat()
            )

            state = HibiState(db=db)
            state.select_project(pid)
            # draw_pomodoro ticks with play_audio=True -> kill sound BEFORE any render
            state.pomodoro.set_sound_enabled(False)
            state.current_view = "pomodoro"

            app = ui.App("Pomodoro UI Test", width=1400, height=880, headless=True)
            try:
                ctx = app.ui
                tok = push_current_ui(ctx)
                try:
                    ctx.set_viewport(1400, 880, 1.0)

                    def render_frame() -> None:
                        ctx.begin_frame()
                        render_hibi(ctx, state, app=app)
                        ctx.end_frame()

                    for lang in ("en", "fa"):
                        state.set_language(lang)

                        # 1) Start screen (no session, no dialogs)
                        state.pomodoro.session = None
                        state.pomo_tab = 0
                        pomo_view._settings_open = False
                        pomo_view._picker_open = False
                        render_frame()

                        # 2) Settings dialog
                        pomo_view._settings_open = True
                        render_frame()
                        pomo_view._settings_open = False

                        # 3) Task picker
                        pomo_view._picker_open = True
                        render_frame()
                        pomo_view._picker_open = False

                        # 4) Running — anchor the session to the monotonic clock
                        state.pomodoro.session = None
                        state.pomodoro.start_work(
                            pid, task_id=tid, task_title="Ship Pomodoro Studio",
                            now=time.monotonic(),
                        )
                        render_frame()
                        self.assertIsNotNone(state.pomodoro.session)
                        self.assertFalse(state.pomodoro.session.credited)

                        # 5) Ringing — ends_at 4s in the past (render self-credits)
                        state.pomodoro.session.ends_at = time.monotonic() - 4.0
                        render_frame()
                        self.assertTrue(state.pomodoro.session.credited)

                        # 6) Focus Profile tab
                        state.pomodoro.session = None
                        state.pomo_tab = 1
                        pomo_view._profile_range_idx = 0
                        pomo_view._profile_day_offset = 0
                        render_frame()
                        state.pomo_tab = 0
                finally:
                    state.pomo_tab = 0
                    state.pomodoro.session = None
                    pomo_view._settings_open = False
                    pomo_view._picker_open = False
                    pomo_view._profile_range_idx = 0
                    pomo_view._profile_day_offset = 0
                    pop_current_ui(tok)
            finally:
                app.close()
                db.conn.close()

    def test_focus_chart_click_updates_day_offset(self) -> None:
        from unittest.mock import patch
        from nexa._context_var import push_current_ui, pop_current_ui
        import hibi.views.pomodoro as pomo_view

        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "pomo_chart.db")
            repo_root = str(Path(__file__).resolve().parents[1])
            pid = db.add_project("hibi", repo_root, "https://github.com/x017/hibi")
            tid = db.add_task(pid, "Ship Pomodoro Studio")
            db.add_task_work_seconds(pid, tid, 5400, work_date=date.today().isoformat())

            state = HibiState(db=db)
            state.select_project(pid)
            state.pomodoro.set_sound_enabled(False)
            state.current_view = "pomodoro"
            state.pomo_tab = 1
            pomo_view._profile_range_idx = 0
            pomo_view._profile_day_offset = 0
            pomo_view._settings_open = False
            pomo_view._picker_open = False

            captured: dict = {}
            orig_canvas = ui.canvas

            def spy_canvas(*args, **kwargs):
                res = orig_canvas(*args, **kwargs)
                cid = args[0] if args else kwargs.get("id")
                if isinstance(cid, str) and cid.startswith("pomo_focus_curve"):
                    captured["res"] = res
                return res

            app = ui.App("Pomodoro Chart Test", width=1400, height=880, headless=True)
            try:
                ctx = app.ui
                tok = push_current_ui(ctx)
                try:
                    ctx.set_viewport(1400, 880, 1.0)

                    def render_frame() -> None:
                        ctx.begin_frame()
                        render_hibi(ctx, state, app=app)
                        ctx.end_frame()

                    # Warmup frame first: widget rects are (0,0,0,0) until layout runs once
                    render_frame()
                    # Capture the chart CanvasResult (absolute rect)
                    with patch.object(ui, "canvas", spy_canvas):
                        render_frame()
                    res = captured.get("res")
                    self.assertIsNotNone(res, "focus curve canvas did not render")
                    rect = res.rect

                    # Left edge (pad_x=20 + 1) -> oldest day -> offset = -(7-1)
                    ctx.input_click(rect.x + 21, rect.y + rect.h / 2)
                    render_frame()  # press frame
                    ctx.input_mouse_button(ui.MouseButton.LEFT, False)
                    render_frame()  # release -> clicked
                    render_frame()  # settle
                    self.assertEqual(pomo_view._profile_day_offset, -6)

                    # Right edge -> today -> back to 0
                    ctx.input_click(rect.x + rect.w - 21, rect.y + rect.h / 2)
                    render_frame()
                    ctx.input_mouse_button(ui.MouseButton.LEFT, False)
                    render_frame()
                    render_frame()
                    self.assertEqual(pomo_view._profile_day_offset, 0)
                finally:
                    pomo_view._profile_range_idx = 0
                    pomo_view._profile_day_offset = 0
                    state.pomo_tab = 0
                    pop_current_ui(tok)
            finally:
                app.close()
                db.conn.close()


class LazyGitFullRouteTests(unittest.TestCase):
    def _init_repo(self, path: Path) -> None:
        path.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "-C", str(path), "init", "-b", "main"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(path), "config", "user.name", "Hibi Dev"], check=True)
        subprocess.run(["git", "-C", str(path), "config", "user.email", "dev@hibi.local"], check=True)

    def test_hunk_and_line_staging_and_inline_editor(self) -> None:
        from hibi.git_info import (
            compute_diff_hunks,
            git_discard_hunk,
            git_stage_hunk,
            git_unstage_hunk,
            git_write_worktree_file,
        )
        import hibi.views.git_view as gv

        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "hunk_repo"
            self._init_repo(repo)
            rp = str(repo)

            orig_lines = [f"line_{i:02d} = {i}\n" for i in range(16)]
            calc = repo / "calc.py"
            calc.write_text("".join(orig_lines), encoding="utf-8")
            git_stage_file(rp, "calc.py")
            git_commit(rp, "feat: initial calc")

            # Introduce 2 independent hunks (line 1 and lines 12-13)
            mod_lines = list(orig_lines)
            mod_lines[1] = "line_01 = 101\n"
            mod_lines[12] = "line_12 = 120\nextra_12b = 121\n"
            calc.write_text("".join(mod_lines), encoding="utf-8")

            old_t, new_t, _ = git_file_diff_pair(rp, "calc.py", staged=False)
            hunks = compute_diff_hunks(old_t, new_t)
            self.assertEqual(len(hunks), 2)

            # Stage ONLY Hunk 0 -> file becomes MM (both staged and unstaged changes)
            ok, _ = git_stage_hunk(rp, "calc.py", 0)
            self.assertTrue(ok)
            gs = inspect_repo(rp)
            st_file = next(f for f in gs.status_files if f.path == "calc.py")
            self.assertTrue(st_file.staged)
            self.assertTrue(st_file.has_unstaged)

            _, staged_new, _ = git_file_diff_pair(rp, "calc.py", staged=True)
            self.assertIn("line_01 = 101", staged_new)
            self.assertNotIn("line_12 = 120", staged_new)

            # Partial line staging on remaining worktree hunk (keep old line_12 removal unstaged, stage ONLY extra_12b!)
            wt_old, wt_new, _ = git_file_diff_pair(rp, "calc.py", staged=False)
            rem_hunks = compute_diff_hunks(wt_old, wt_new)
            self.assertEqual(len(rem_hunks), 1)
            # Hunk has 1 removed line (idx 0) and 2 added lines (idx 1, idx 2) -> stage idx {0, 1} only
            ok, _ = git_stage_hunk(rp, "calc.py", 0, line_indices={0, 1})
            self.assertTrue(ok)
            _, staged_after_line, _ = git_file_diff_pair(rp, "calc.py", staged=True)
            self.assertIn("line_12 = 120", staged_after_line)
            self.assertNotIn("extra_12b = 121", staged_after_line)

            # Discard remaining unstaged line (extra_12b)
            ok, _ = git_discard_hunk(rp, "calc.py", 0)
            self.assertTrue(ok)
            self.assertNotIn("extra_12b", calc.read_text(encoding="utf-8"))

            # Unstage first hunk from index
            ok, _ = git_unstage_hunk(rp, "calc.py", 0)
            self.assertTrue(ok)
            _, staged_after_unstage, _ = git_file_diff_pair(rp, "calc.py", staged=True)
            self.assertNotIn("line_01 = 101", staged_after_unstage)
            self.assertIn("line_12 = 120", staged_after_unstage)

            # Untracked file partial-line stage & full unstage back to untracked
            untracked = repo / "fresh.py"
            untracked.write_text("a = 1\nb = 2\n", encoding="utf-8")
            ok, _ = git_stage_hunk(rp, "fresh.py", 0, line_indices={0})
            self.assertTrue(ok)
            _, fresh_idx, _ = git_file_diff_pair(rp, "fresh.py", staged=True)
            self.assertEqual(fresh_idx, "a = 1\n")
            ok, _ = git_unstage_hunk(rp, "fresh.py", 0)
            self.assertTrue(ok)
            gs2 = inspect_repo(rp)
            fresh_st = next(f for f in gs2.status_files if f.path == "fresh.py")
            self.assertTrue(fresh_st.untracked)

            # Headless UI render of Inline Diff Editor (Split Diff+Edit & Full Editor) + Ctrl+S save trigger
            db = Database(Path(tmp) / "hunk_ui.db")
            pid = db.add_project("hunk-ui", rp)
            state = HibiState(db=db)
            state.select_project(pid)
            state.current_view = "git"
            state.git_tab = 0
            gv._lazy_subpane = 0
            gv._open_inline_editor_at(rp, "calc.py", line_1based=2, split_diff=True)
            gv._line_stage_open = True
            gv._editor_buf = gv._editor_buf + "\n# saved from inline diff editor\n"
            state.trigger_save_git_editor = True

            app = ui.App("Inline Diff Editor Test", width=1400, height=880, headless=True)
            try:
                app.run(lambda ctx: render_hibi(ctx, state, app=app), max_frames=2)
                gv._editor_mode = 2
                app.run(lambda ctx: render_hibi(ctx, state, app=app), max_frames=2)
            finally:
                gv._editor_mode = 0
                gv._line_stage_open = False
                app.close()
                db.conn.close()

            self.assertIn("# saved from inline diff editor", calc.read_text(encoding="utf-8"))
            ok, _ = git_write_worktree_file(rp, "../escape.py", "nope")
            self.assertFalse(ok)

    def test_merge_conflict_resolver_and_sequencer(self) -> None:
        from unittest.mock import patch
        import hibi.git_info as git_info_mod
        from hibi.git_info import (
            git_conflict_stages,
            git_merge_branch,
            git_rebase_onto,
            git_sequencer_action,
            git_write_worktree_file,
            parse_conflict_blocks,
            resolve_conflict_block,
        )
        import hibi.views.git_view as gv

        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "conflict_repo"
            self._init_repo(repo)
            rp = str(repo)

            cfg = repo / "app_cfg.py"
            cfg.write_text(
                "HOST = '127.0.0.1'\n"
                " keep_1 = True\n"
                " keep_2 = True\n"
                " keep_3 = True\n"
                " keep_4 = True\n"
                " keep_5 = True\n"
                "PORT = 8000\n",
                encoding="utf-8",
            )
            git_stage_file(rp, "app_cfg.py")
            git_commit(rp, "chore: base config")

            git_create_branch(rp, "feature/ports", checkout=True)
            cfg.write_text(
                "HOST = '0.0.0.0'\n"
                " keep_1 = True\n"
                " keep_2 = True\n"
                " keep_3 = True\n"
                " keep_4 = True\n"
                " keep_5 = True\n"
                "PORT = 9090\n",
                encoding="utf-8",
            )
            git_stage_file(rp, "app_cfg.py")
            git_commit(rp, "feat: bind all interfaces on 9090")

            git_checkout_branch(rp, "main")
            cfg.write_text(
                "HOST = 'localhost'\n"
                " keep_1 = True\n"
                " keep_2 = True\n"
                " keep_3 = True\n"
                " keep_4 = True\n"
                " keep_5 = True\n"
                "PORT = 8080\n",
                encoding="utf-8",
            )
            git_stage_file(rp, "app_cfg.py")
            git_commit(rp, "feat: use localhost:8080")

            # Trigger real 2-block merge conflict
            ok, _ = git_merge_branch(rp, "feature/ports")
            self.assertFalse(ok)

            gs = inspect_repo(rp)
            self.assertTrue(gs.sequencer.active)
            self.assertEqual(gs.sequencer.operation, "merge")
            cf = next(f for f in gs.status_files if f.path == "app_cfg.py")
            self.assertTrue(cf.conflicted)
            self.assertFalse(cf.staged)
            self.assertFalse(cf.has_unstaged)

            base_t, ours_t, theirs_t, wt_t = git_conflict_stages(rp, "app_cfg.py")
            self.assertIn("8000", base_t)
            self.assertIn("8080", ours_t)
            self.assertIn("9090", theirs_t)
            blocks = parse_conflict_blocks(wt_t)
            self.assertEqual(len(blocks), 2)

            # Render Conflict Resolver in all 3 view modes and verify zero subprocesses on cached frame
            db = Database(Path(tmp) / "conflict_ui.db")
            pid = db.add_project("conflict-ui", rp)
            state = HibiState(db=db)
            state.select_project(pid)
            state.current_view = "git"
            state.git_tab = 0
            gv._diff_kind = "conflict"
            gv._diff_path = "app_cfg.py"

            app = ui.App("Conflict Studio Render", width=1400, height=880, headless=True)
            try:
                for mode in (0, 1, 2):
                    gv._conflict_view_mode = mode
                    app.run(lambda ctx: render_hibi(ctx, state, app=app), max_frames=2)

                # Cached steady-state frame spawns zero git subprocesses
                gv._conflict_view_mode = 0
                app.run(lambda ctx: render_hibi(ctx, state, app=app), max_frames=1)
                with patch.object(git_info_mod, "_run_git", side_effect=AssertionError("Should hit conflict cache")):
                    app.run(lambda ctx: render_hibi(ctx, state, app=app), max_frames=1)
            finally:
                gv._conflict_view_mode = 0
                app.close()
                db.conn.close()

            # Resolve conflict block 0 -> theirs ('0.0.0.0') and block 1 -> ours ('8080'), stage, and continue merge!
            step1 = resolve_conflict_block(wt_t, 0, "theirs")
            self.assertEqual(len(parse_conflict_blocks(step1)), 1)
            resolved = resolve_conflict_block(step1, 0, "ours")
            self.assertEqual(parse_conflict_blocks(resolved), [])
            self.assertIn("0.0.0.0", resolved)
            self.assertIn("8080", resolved)

            ok, _ = git_write_worktree_file(rp, "app_cfg.py", resolved, stage=True)
            self.assertTrue(ok)
            ok, _ = git_sequencer_action(rp, "continue")
            self.assertTrue(ok)

            gs_done = inspect_repo(rp)
            self.assertFalse(gs_done.sequencer.active)
            self.assertEqual(gs_done.status_files, [])

            # Also verify conflicting rebase detection + abort
            git_checkout_branch(rp, "feature/ports")
            cfg.write_text("HOST = 'conflict-again'\n", encoding="utf-8")
            git_stage_file(rp, "app_cfg.py")
            git_commit(rp, "feat: conflicting change on branch")
            ok_rb, _ = git_rebase_onto(rp, "main")
            self.assertFalse(ok_rb)
            self.assertEqual(inspect_repo(rp).sequencer.operation, "rebase")
            ok_ab, _ = git_sequencer_action(rp, "abort")
            self.assertTrue(ok_ab)
            self.assertFalse(inspect_repo(rp).sequencer.active)

    def test_noninteractive_rebase_reflog_worktrees_and_remotes(self) -> None:
        from hibi.git_info import (
            git_remote_add,
            git_remote_remove,
            git_remote_set_url,
            git_reset_to_commit,
            git_reword_commit,
            git_rewrite_commit,
            git_worktree_add,
            git_worktree_remove,
        )
        import hibi.views.git_view as gv

        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "history_repo"
            self._init_repo(repo)
            rp = str(repo)

            f = repo / "notes.txt"
            for idx, msg in enumerate(["feat: one", "feat: two", "feat: three", "feat: four"], start=1):
                f.write_text(f"step {idx}\n", encoding="utf-8")
                git_stage_file(rp, "notes.txt")
                git_commit(rp, msg)

            gs = inspect_repo(rp)
            self.assertEqual(len(gs.recent_commits), 4)
            head_sha = gs.recent_commits[0].full_sha
            second_oldest_sha = gs.recent_commits[2].full_sha  # "feat: two"

            # Reword HEAD and reword older ancestor commit non-interactively
            ok, _ = git_reword_commit(rp, head_sha, "feat: four (reworded)")
            self.assertTrue(ok)
            ok, _ = git_reword_commit(rp, second_oldest_sha, "feat: two (reworded)", "Extended body")
            self.assertTrue(ok)

            gs2 = inspect_repo(rp)
            subjects = [c.subject for c in gs2.recent_commits]
            self.assertEqual(subjects[0], "feat: four (reworded)")
            self.assertIn("feat: two (reworded)", subjects)

            # Fixup HEAD into its parent ("feat: three")
            ok, _ = git_rewrite_commit(rp, gs2.recent_commits[0].full_sha, "fixup")
            self.assertTrue(ok)
            gs3 = inspect_repo(rp)
            self.assertEqual(len(gs3.recent_commits), 3)
            self.assertEqual(f.read_text(encoding="utf-8"), "step 4\n")

            # Squash new HEAD into its parent ("feat: two (reworded)")
            ok, _ = git_rewrite_commit(rp, gs3.recent_commits[0].full_sha, "squash")
            self.assertTrue(ok)
            gs4 = inspect_repo(rp)
            self.assertEqual(len(gs4.recent_commits), 2)

            # Drop top commit, then recover previous state from Reflog!
            pre_drop_sha = gs4.recent_commits[0].full_sha
            ok, _ = git_rewrite_commit(rp, pre_drop_sha, "drop")
            self.assertTrue(ok)
            gs5 = inspect_repo(rp)
            self.assertEqual(len(gs5.recent_commits), 1)
            self.assertTrue(any(r.full_sha == pre_drop_sha for r in gs5.reflog))

            ok, _ = git_reset_to_commit(rp, pre_drop_sha, mode="hard")
            self.assertTrue(ok)
            self.assertEqual(len(inspect_repo(rp).recent_commits), 2)

            # Remotes & Linked Worktrees
            ok, _ = git_remote_add(rp, "origin", "https://github.com/x017/hibi.git")
            self.assertTrue(ok)
            ok, _ = git_remote_set_url(rp, "origin", "https://github.com/x017/hibi-mirror.git")
            self.assertTrue(ok)
            self.assertEqual(inspect_repo(rp).remotes[0].fetch_url, "https://github.com/x017/hibi-mirror.git")

            wt_dir = Path(tmp) / "linked_wt"
            ok, _ = git_worktree_add(rp, str(wt_dir), "wt-feature", new_branch=True)
            self.assertTrue(ok)
            gs_wt = inspect_repo(rp)
            self.assertEqual(len(gs_wt.worktrees), 2)

            # Headless render Tab 3 (Reflog, Worktrees, Remotes)
            db = Database(Path(tmp) / "hist_ui.db")
            pid = db.add_project("hist-ui", rp)
            state = HibiState(db=db)
            state.select_project(pid)
            state.current_view = "git"
            state.git_tab = 3
            app = ui.App("Reflog & Worktrees Render", width=1400, height=880, headless=True)
            try:
                for sub in (0, 1, 2):
                    gv._recovery_subpane = sub
                    app.run(lambda ctx: render_hibi(ctx, state, app=app), max_frames=2)
            finally:
                gv._recovery_subpane = 0
                app.close()
                db.conn.close()

            ok, _ = git_worktree_remove(rp, str(wt_dir), force=True)
            self.assertTrue(ok)
            ok, _ = git_remote_remove(rp, "origin")
            self.assertTrue(ok)

    def test_async_git_pull_push_animation_and_cancel(self) -> None:
        import time
        from hibi.git_info import GitAsyncJob, git_remote_add

        with tempfile.TemporaryDirectory() as tmp:
            bare = Path(tmp) / "origin.git"
            bare.mkdir()
            subprocess.run(["git", "-C", str(bare), "init", "--bare", "-b", "main"], check=True, capture_output=True)

            repo_a = Path(tmp) / "repo_a"
            self._init_repo(repo_a)
            git_remote_add(str(repo_a), "origin", str(bare))
            (repo_a / "app.py").write_text("v = 1\n", encoding="utf-8")
            git_stage_file(str(repo_a), "app.py")
            git_commit(str(repo_a), "feat: v1")

            db = Database(Path(tmp) / "async_git.db")
            pid = db.add_project("async-git", str(repo_a))
            state = HibiState(db=db)
            state.select_project(pid)
            state.current_view = "git"

            # Verify animated transfer banner & sidebar pill render cleanly while job is in-flight
            fake_job = GitAsyncJob(
                kind="push",
                project_id=pid,
                repo_path=str(repo_a),
                title="Pushing to remote",
                stage_text="Writing objects: 64% (9/14)",
                progress=0.64,
            )
            state.git_job = fake_job
            app = ui.App("Async Transfer Animation", width=1400, height=880, headless=True)
            try:
                app.run(lambda ctx: render_hibi(ctx, state, app=app), max_frames=2)
                fake_job.cancel()
                self.assertTrue(fake_job.cancelled)
            finally:
                state.git_job = None
                app.close()

            # Real non-blocking push_upstream -> completes in background and updates state.git_stats
            t0 = time.perf_counter()
            started = state.start_git_op("push_upstream", upstream_branch="main")
            elapsed_start_ms = (time.perf_counter() - t0) * 1000.0
            self.assertTrue(started)
            self.assertLess(elapsed_start_ms, 50.0)
            self.assertFalse(state.start_git_op("pull"))  # Concurrent network op blocked while busy

            deadline = time.monotonic() + 10.0
            while state.git_job is not None and time.monotonic() < deadline:
                state.poll_git_job()
                time.sleep(0.02)
            self.assertIsNone(state.git_job)
            self.assertIsNotNone(state.git_last_sync)
            assert state.git_last_sync is not None
            self.assertTrue(state.git_last_sync[1])

            # Commit from clone B into bare origin, then non-blocking pull into repo_a!
            repo_b = Path(tmp) / "repo_b"
            subprocess.run(["git", "clone", str(bare), str(repo_b)], check=True, capture_output=True)
            subprocess.run(["git", "-C", str(repo_b), "config", "user.name", "Bob"], check=True)
            subprocess.run(["git", "-C", str(repo_b), "config", "user.email", "bob@hibi.local"], check=True)
            (repo_b / "app.py").write_text("v = 2\n", encoding="utf-8")
            git_stage_file(str(repo_b), "app.py")
            git_commit(str(repo_b), "feat: v2 from remote")
            subprocess.run(["git", "-C", str(repo_b), "push"], check=True, capture_output=True)

            self.assertTrue(state.start_git_op("pull"))
            deadline = time.monotonic() + 10.0
            while state.git_job is not None and time.monotonic() < deadline:
                state.poll_git_job()
                time.sleep(0.02)
            self.assertEqual(state.git_stats.recent_commits[0].subject, "feat: v2 from remote")

            # Render post-completion banner too
            app2 = ui.App("Sync Done Banner", width=1400, height=880, headless=True)
            try:
                app2.run(lambda ctx: render_hibi(ctx, state, app=app2), max_frames=2)
            finally:
                app2.close()
                db.conn.close()


class UiScaleScrollAndMarkdownLspTests(unittest.TestCase):
    def test_ui_scale_ctrl_plus_minus_and_zero_shortcuts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "scale_keys.db")
            pid = db.add_project("scale-keys", tmp)
            state = HibiState(db=db)
            state.select_project(pid)
            self.assertAlmostEqual(state.ui_scale, 1.0)

            ctx = ui.UI()

            def _send_key(key: ui.Key, mods: ui.Mod) -> None:
                ctx.set_viewport(1280, 800, 1.0)
                ctx.input_key(key, True, mods)
                ctx.begin_frame(1 / 60)
                tok = ui._context_var.push_current_ui(ctx)
                try:
                    render_hibi(ctx, state)
                finally:
                    ui._context_var.pop_current_ui(tok)
                ctx.end_frame()
                ctx.input_key(key, False, mods)

            # Ctrl+= and Ctrl+Shift+= (Ctrl++) both zoom in
            _send_key(ui.Key.EQUAL, ui.Mod.CTRL)
            self.assertAlmostEqual(state.ui_scale, 1.05)
            _send_key(ui.Key.EQUAL, ui.Mod.CTRL | ui.Mod.SHIFT)
            self.assertAlmostEqual(state.ui_scale, 1.10)
            self.assertEqual(db.get_setting("font_scale"), "1.1")
            self.assertAlmostEqual(ctx.theme.font_scale, 1.10, places=2)
            self.assertGreater(ctx.theme.control_md, 32.0)

            # Ctrl+- zooms out
            _send_key(ui.Key.MINUS, ui.Mod.CTRL)
            self.assertAlmostEqual(state.ui_scale, 1.05)

            # Clamp at upper & lower bounds
            state.set_ui_scale(1.58)
            _send_key(ui.Key.EQUAL, ui.Mod.CTRL)
            self.assertAlmostEqual(state.ui_scale, 1.60)
            _send_key(ui.Key.EQUAL, ui.Mod.CTRL)
            self.assertAlmostEqual(state.ui_scale, 1.60)

            state.set_ui_scale(0.82)
            _send_key(ui.Key.MINUS, ui.Mod.CTRL)
            self.assertAlmostEqual(state.ui_scale, 0.80)
            _send_key(ui.Key.MINUS, ui.Mod.CTRL)
            self.assertAlmostEqual(state.ui_scale, 0.80)

            # Ctrl+0 resets to 1.00x
            _send_key(ui.Key.NUM_0, ui.Mod.CTRL)
            self.assertAlmostEqual(state.ui_scale, 1.00)
            self.assertEqual(db.get_setting("font_scale"), "1.0")
            db.conn.close()

    def test_all_tabs_have_scroll_containers_and_scroll_cleanly(self) -> None:
        views_dir = Path(__file__).resolve().parents[1] / "src" / "hibi" / "views"
        for view_file in (
            "startup.py",
            "dashboard.py",
            "pomodoro.py",
            "tasks.py",
            "git_view.py",
            "notes.py",
            "workspace.py",
            "settings.py",
            "goals.py",
        ):
            src_txt = (views_dir / view_file).read_text(encoding="utf-8")
            self.assertIn("ui.scroll(", src_txt, f"{view_file} must provide a scroll container")

        app_txt = (Path(__file__).resolve().parents[1] / "src" / "hibi" / "app.py").read_text(encoding="utf-8")
        self.assertIn('ui.scroll("sidebar_scroll"', app_txt)

        # Render every view & every tab at zoomed 1.35x UI scale on a compact 1024x640 viewport + wheel scroll
        repo_root = str(Path(__file__).resolve().parents[1])
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "scroll_all.db")
            pid = db.add_project("scroll-proj", repo_root)
            db.add_task(pid, "Scroll verification task", priority="high", col="in_progress", due_date="2026-12-05")
            db.add_note(pid, title="Scroll Note", folder="Docs", content="# Scroll\n\n- [ ] Check\n")

            state = HibiState(db=db)
            state.set_ui_scale(1.35)
            state.select_project(pid)

            states_to_visit = [
                ("dashboard", None),
                ("pomodoro", ("pomo_tab", 0)),
                ("pomodoro", ("pomo_tab", 1)),
                ("tasks", ("tasks_tab", 0)),
                ("tasks", ("tasks_tab", 1)),
                ("tasks", ("tasks_tab", 2)),
                ("tasks", ("tasks_tab", 3)),
                ("git", ("git_tab", 0)),
                ("git", ("git_tab", 1)),
                ("git", ("git_tab", 2)),
                ("git", ("git_tab", 3)),
                ("notes", ("notes_mode", 0)),
                ("notes", ("notes_mode", 1)),
                ("notes", ("notes_mode", 2)),
                ("workspace", ("workspace_tab", 0)),
                ("workspace", ("workspace_tab", 1)),
                ("workspace", ("workspace_tab", 2)),
                ("workspace", ("workspace_tab", 3)),
                ("settings", ("settings_tab_request", 0)),
                ("settings", ("settings_tab_request", 1)),
                ("settings", ("settings_tab_request", 2)),
                ("settings", ("settings_tab_request", 3)),
                ("settings", ("settings_tab_request", 4)),
            ]

            app = ui.App("Scroll All Tabs Test", width=1024, height=640, headless=True)
            try:
                for view_name, sub in states_to_visit:
                    state.current_view = view_name
                    if sub is not None:
                        setattr(state, sub[0], sub[1])

                    def _step(ctx: ui.UI) -> None:
                        ctx.input_scroll(0.0, -140.0)
                        render_hibi(ctx, state, app=app)

                    app.run(_step, max_frames=2)
            finally:
                app.close()
                db.conn.close()

    def test_markdown_lsp_diagnostics_completions_hover_format_and_stdio_bridge(self) -> None:
        import sys
        import time
        from hibi.markdown_lsp import (
            ExternalMarkdownLspClient,
            analyze_markdown,
            apply_completion,
            apply_quick_fix,
            char_index_to_byte_offset,
            complete_at_cursor,
            format_markdown,
            hover_at_cursor,
            rename_wikilinks_across_project,
        )
        import hibi.views.notes as notes_view

        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "md_lsp.db")
            pid = db.add_project("lsp-proj", tmp)
            n_spec = db.add_note(
                pid,
                title="Design Spec",
                folder="Architecture",
                content="# Design Spec\n\nCore architecture summary.\n\n## Data Model\nSQLite WAL tables.\n",
                tags=["design"],
            )
            tid = db.add_task(pid, "Implement LSP diagnostics", priority="high", col="todo", tags=["docs"])

            doc = (
                "# Main Doc\n\n"
                "### Skipped Level\n\n"
                "Valid: [[Design Spec#Data Model|Model]] and `[[Ignored In Inline Code]]`.\n"
                "Broken: [[Missing Target]] and [[Design Spec#NoSuchHeading]].\n"
                "Links: [bad frag](#missing-anchor) and [empty]() and [gone](nope.md).\n"
                "Task ref: [task:ghost_task] and [task:" + tid + "].\n\n"
                "| Col1 | Col2 |\n"
                "| --- | --- |\n"
                "| only_one_cell |\n\n"
                "```python\n"
                "# [[Ignored Inside Code Fence]]\n"
                "x = 1\n"
            )
            notes = db.list_notes(pid)
            tasks = db.list_tasks(pid)
            analysis = analyze_markdown(
                doc,
                current_note_id="",
                repo_path=tmp,
                project_notes=notes,
                project_tasks=tasks,
            )
            codes = {d.code for d in analysis.diagnostics}
            self.assertIn("MD001/heading-increment", codes)
            self.assertIn("hibi/unresolved-wikilink", codes)
            self.assertIn("hibi/unresolved-wikilink-heading", codes)
            self.assertIn("MD051/link-fragments", codes)
            self.assertIn("MD042/no-empty-links", codes)
            self.assertIn("hibi/missing-file-link", codes)
            self.assertIn("hibi/stale-task-ref", codes)
            self.assertIn("MD056/table-column-count", codes)
            self.assertIn("MD031/unclosed-fence", codes)
            # Ensure inline code and fenced code wiki-links were NOT reported
            messages = "\n".join(d.message for d in analysis.diagnostics)
            self.assertNotIn("Ignored In Inline Code", messages)
            self.assertNotIn("Ignored Inside Code Fence", messages)

            # Quick-fix closes the unclosed fence
            fence_diag = next(d for d in analysis.diagnostics if d.code == "MD031/unclosed-fence")
            fixed_doc = apply_quick_fix(doc, fence_diag)
            self.assertIsNotNone(fixed_doc)
            assert fixed_doc is not None
            self.assertTrue(fixed_doc.endswith("```\n"))

            # Multi-byte UTF-8 cursor completion: Japanese + Persian prefix before `[[Des`
            utf8_doc = "日々 یادداشت — see [[Des"
            cur_b = char_index_to_byte_offset(utf8_doc, len(utf8_doc))
            cmp_items = complete_at_cursor(
                utf8_doc,
                cur_b,
                project_notes=notes,
                project_tags=["design", "urgent"],
                project_tasks=tasks,
            )
            self.assertTrue(any(it.insert_text == "[[Design Spec]]" for it in cmp_items))
            picked = next(it for it in cmp_items if it.insert_text == "[[Design Spec]]")
            merged, new_cur_b = apply_completion(utf8_doc, picked)
            self.assertEqual(merged, "日々 یادداشت — see [[Design Spec]]")
            self.assertEqual(new_cur_b, len(merged.encode("utf-8")))

            # Heading completion inside `[[Design Spec#`
            sec_doc = "Jump [[Design Spec#dat"
            sec_items = complete_at_cursor(sec_doc, len(sec_doc.encode("utf-8")), project_notes=notes)
            self.assertTrue(any("[[Design Spec#data-model]]" == it.insert_text for it in sec_items))

            # Tag, @task, ```lang, and /slash snippet completions
            tag_items = complete_at_cursor("Tagged #des", len("Tagged #des"), project_tags=["design", "ops"])
            self.assertEqual(tag_items[0].insert_text, "#design ")
            task_items = complete_at_cursor("@Implement", len("@Implement"), project_tasks=tasks)
            self.assertIn(f"<!-- task:{tid} -->", task_items[0].insert_text)
            lang_items = complete_at_cursor("```py", len("```py"))
            self.assertTrue(lang_items[0].label.startswith("```python"))
            slash_items = complete_at_cursor("/tab", len("/tab"))
            self.assertEqual(slash_items[0].label, "/table")

            # Hover & Go-to-Definition resolution
            hover_pos = doc.index("Design Spec#Data Model") + 3
            hv = hover_at_cursor(
                doc,
                char_index_to_byte_offset(doc, hover_pos),
                project_notes=notes,
                project_tasks=tasks,
            )
            self.assertIsNotNone(hv)
            assert hv is not None
            self.assertEqual(hv.target_note_id, n_spec)
            self.assertEqual(hv.target_line, 5)

            # Document formatting aligns GFM tables & normalizes checklists without touching fenced code
            messy = "#   Title  \n* [X]   ship it  \n\n\n\n| A | LongerHeader |\n|---|---|\n| 1 | 2 |\n\n```py\nx =   1\n```\n"
            formatted = format_markdown(messy)
            self.assertIn("# Title\n", formatted)
            self.assertIn("- [x] ship it\n", formatted)
            self.assertIn("| A   | LongerHeader |", formatted)
            self.assertIn("x =   1", formatted)

            # Project-wide wiki-link rename
            n_ref = db.add_note(
                pid,
                title="Referrer",
                folder="Docs",
                content="Check [[Design Spec]] and [[Design Spec#Data Model|Model]]\n```\n[[Design Spec]]\n```\n",
            )
            n_upd, l_upd = rename_wikilinks_across_project(db, pid, "Design Spec", "System Architecture")
            self.assertEqual((n_upd, l_upd), (1, 2))
            updated_ref = db.get_note(n_ref)["content"]
            self.assertIn("[[System Architecture]]", updated_ref)
            self.assertIn("[[System Architecture#Data Model|Model]]", updated_ref)
            # Fenced block inside Referrer remained untouched!
            self.assertIn("```\n[[Design Spec]]\n```", updated_ref)

            # Real JSON-RPC 2.0 over stdio bridge test using a mock stdio LSP script
            mock_srv = Path(tmp) / "mock_md_lsp.py"
            mock_srv.write_text(
                "import json, sys\n"
                "def send(obj):\n"
                "    b = json.dumps(obj).encode('utf-8')\n"
                "    sys.stdout.buffer.write(f'Content-Length: {len(b)}\\r\\n\\r\\n'.encode('ascii') + b)\n"
                "    sys.stdout.buffer.flush()\n"
                "while True:\n"
                "    ln = sys.stdin.buffer.readline()\n"
                "    if not ln: break\n"
                "    n = int(ln.decode().split(':')[1].strip())\n"
                "    sys.stdin.buffer.readline()\n"
                "    msg = json.loads(sys.stdin.buffer.read(n).decode('utf-8'))\n"
                "    if msg.get('method') == 'initialize':\n"
                "        send({'jsonrpc': '2.0', 'id': msg['id'], 'result': {'capabilities': {}}})\n"
                "    elif msg.get('method') in ('textDocument/didOpen', 'textDocument/didChange'):\n"
                "        uri = msg['params']['textDocument']['uri']\n"
                "        send({'jsonrpc': '2.0', 'method': 'textDocument/publishDiagnostics', 'params': {\n"
                "            'uri': uri,\n"
                "            'diagnostics': [{'range': {'start': {'line': 0, 'character': 0}, 'end': {'line': 0, 'character': 5}}, 'severity': 2, 'code': 'ext-01', 'source': 'mock-marksman', 'message': 'External stdio LSP diagnostic'}]\n"
                "        }})\n",
                encoding="utf-8",
            )
            client = ExternalMarkdownLspClient()
            try:
                cmd_str = f"{sys.executable} {mock_srv}"
                self.assertTrue(client.ensure_started(tmp, custom_cmd=cmd_str))
                uri = (Path(tmp) / "doc.md").resolve().as_uri()
                ext_diags = []
                deadline = time.monotonic() + 3.0
                while time.monotonic() < deadline:
                    ext_diags = client.sync_document(uri, "# Test\n")
                    if ext_diags:
                        break
                    time.sleep(0.03)
                self.assertEqual(len(ext_diags), 1)
                self.assertEqual(ext_diags[0].message, "External stdio LSP diagnostic")
                self.assertEqual(ext_diags[0].source, "mock-marksman")
            finally:
                client.stop()

            # Headless UI render of Notes Studio with LSP Inspector Panel open
            state = HibiState(db=db)
            state.select_project(pid)
            state.current_view = "notes"
            state.selected_note_id = n_ref
            notes_view._show_lsp_panel = True
            app = ui.App("Notes LSP UI Test", width=1360, height=860, headless=True)
            try:
                app.run(lambda ctx: render_hibi(ctx, state, app=app), max_frames=2)
                notes_view._lsp_panel_tab = 1
                app.run(lambda ctx: render_hibi(ctx, state, app=app), max_frames=2)
            finally:
                notes_view._show_lsp_panel = False
                notes_view._lsp_panel_tab = 0
                app.close()
                db.conn.close()


if __name__ == "__main__":
    unittest.main()
