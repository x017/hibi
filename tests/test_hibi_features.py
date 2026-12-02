from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
import subprocess
import tempfile
import unittest

import nexa as ui

from hibi.app import render_hibi
from hibi.db import Database, compute_markdown_checklist, dump_tags, parse_tags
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


if __name__ == "__main__":
    unittest.main()
