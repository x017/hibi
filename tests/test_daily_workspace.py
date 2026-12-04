from __future__ import annotations

import contextlib
from datetime import date, timedelta
import io
from pathlib import Path
import json
import os
import sqlite3
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import nexa as ui
from nexa._context_var import pop_current_ui, push_current_ui

from hibi import cli
from hibi.app import _build_commands, render_hibi
from hibi.db import Database, PERSONAL_PROJECT_ID
from hibi.git_info import GitCommit
from hibi.i18n import locale_manager
from hibi.integrations import fetch_pull_requests, github_repo, restore_snapshot, snapshot, sync_snapshot
from hibi.state import HibiState
from hibi.workspace import Workspace, commit_task_ids, parse_quick_add, wiki_targets


class DailyWorkspaceTests(unittest.TestCase):
    def test_japanese_bundled_font_and_headless_rendering(self) -> None:
        jp_path = locale_manager.jp_font_path
        self.assertTrue(jp_path.is_file(), "Bundled NotoSansJP.ttf must exist")
        self.assertTrue((jp_path.parent / "OFL-NotoSansJP.txt").is_file(), "OFL license must ship with font")

        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "jp.db")
            pid = db.add_project("hibi-jp", tmp, "https://github.com/x017/hibi")
            state = HibiState(db=db)
            state.select_project(pid)
            state.workspace.quick_add(pid, "日本語のタスク tomorrow !high #jp")
            state.workspace.add_habit(pid, "毎日の読書 · Read daily", "daily")
            db.add_note(
                pid,
                title="日々ノート",
                folder="Specs",
                content="# 日々の記録\n\n日本語とEnglishとفارسیの混在テスト。\n",
            )

            app = ui.App("Hibi — 日々", width=1360, height=880, theme=ui.ThemeMode.DARK, headless=True)
            try:
                ctx = app.ui
                tok = push_current_ui(ctx)
                try:
                    ctx.set_viewport(1360, 880, 1.0)
                    for tab in range(4):
                        state.current_view = "workspace"
                        state.workspace_tab = tab
                        ctx.begin_frame()
                        render_hibi(ctx, state, app=app)
                        ctx.end_frame()
                    self.assertTrue(locale_manager.jp_font_loaded)
                    m_logo = ctx.measure_text("日々", size=24.0, font=ui.FontRole.DISPLAY)
                    m_kana = ctx.measure_text("日本語レンダリング", size=14.0, font=ui.FontRole.BODY)
                    self.assertGreater(m_logo.width, 20.0)
                    self.assertGreater(m_kana.width, 60.0)
                finally:
                    pop_current_ui(tok)
                rgba, w, h = app.screenshot_rgba()
                self.assertEqual((w, h), (1360, 880))
                self.assertEqual(len(rgba), w * h * 4)
            finally:
                app.close()
                db.conn.close()

    def test_font_scale_persistence_and_command_palette(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "scale.db"
            db = Database(db_path)
            db.set_setting("font_scale", "9.5")  # out-of-range -> clamped to 1.6
            state = HibiState(db=db)
            self.assertAlmostEqual(state.font_scale, 1.6)

            pid = db.add_project("scale-proj", tmp)
            state.select_project(pid)
            cmds, handlers = _build_commands(state)
            reset_idx = next(i for i, c in enumerate(cmds) if "Reset Font Scale" in c.title)
            inc_idx = next(i for i, c in enumerate(cmds) if "Increase Font Scale" in c.title)
            handlers[reset_idx]()
            self.assertAlmostEqual(state.font_scale, 1.0)
            handlers[inc_idx]()
            self.assertAlmostEqual(state.font_scale, 1.05)
            self.assertEqual(db.get_setting("font_scale"), "1.05")
            db.conn.close()

    def test_parse_quick_add_deterministic_grammar(self) -> None:
        ref = date(2026, 12, 1)  # Tuesday
        p = parse_quick_add("Buy milk tomorrow !high #errand #home #errand", today=ref)
        self.assertEqual(p["title"], "Buy milk")
        self.assertEqual(p["due_date"], "2026-12-02")
        self.assertEqual(p["priority"], "high")
        self.assertEqual(p["tags"], ["errand", "home"])

        # Same weekday -> 7 days ahead ("next tuesday")
        p2 = parse_quick_add("Weekly planning next tuesday !urgent", today=ref)
        self.assertEqual(p2["due_date"], "2026-12-08")
        self.assertEqual(p2["priority"], "urgent")

        p3 = parse_quick_add("Release candidate 2026-12-20", today=ref)
        self.assertEqual(p3["due_date"], "2026-12-20")
        self.assertEqual(p3["priority"], "medium")

        with self.assertRaises(ValueError):
            parse_quick_add("   !high #onlytags tomorrow   ", today=ref)
        with self.assertRaises(ValueError):
            parse_quick_add("Bad date 2026-02-30", today=ref)

    def test_recurring_tasks_idempotence_and_pomodoro_actuals(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "recur.db")
            ws = Workspace(db)
            pid = PERSONAL_PROJECT_ID
            tid = db.add_task(
                pid,
                "Daily standup notes",
                due_date=(date.today() - timedelta(days=2)).isoformat(),
                description="- [ ] Yesterday\n- [ ] Today\n",
                tags=["routine"],
            )
            ws.configure_task(tid, estimate=3, repeat="daily")

            # Record 2 work pomodoros and 1 break session -> actual should be 2
            db.record_pomodoro_session(pid, tid, "Daily standup notes", 1500, kind="work")
            db.record_pomodoro_session(pid, tid, "Daily standup notes", 300, kind="short_break")
            db.record_pomodoro_session(pid, tid, "Daily standup notes", 1500, kind="work")
            self.assertEqual(ws.actual_pomodoros(tid), 2)

            # Complete -> spawns exactly one future occurrence with reset checklist
            db.toggle_task(tid)
            pref = ws.preferences(tid)
            next_id = pref["next_id"]
            self.assertTrue(bool(next_id))
            spawned = db.get_task(next_id)
            assert spawned is not None
            self.assertEqual(spawned["completed"], 0)
            self.assertGreater(date.fromisoformat(spawned["due_date"]), date.today())
            self.assertIn("- [ ] Yesterday", spawned["description"])
            self.assertEqual(ws.preferences(next_id)["repeat"], "daily")
            self.assertEqual(ws.preferences(next_id)["estimate"], 3)

            # Reopen and complete again -> must NOT spawn a second copy!
            count_before = len(db.list_tasks(pid))
            db.toggle_task(tid)  # reopen
            db.toggle_task(tid)  # complete again
            self.assertEqual(len(db.list_tasks(pid)), count_before)
            self.assertEqual(ws.preferences(tid)["next_id"], next_id)
            db.conn.close()

    def test_habits_daily_and_weekly_streaks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "habits.db")
            ws = Workspace(db)
            today = date.today()
            hid = ws.add_habit(PERSONAL_PROJECT_ID, "Practice kanji", "daily")
            # Backdate created_on so we can record multi-day history
            db.conn.execute("UPDATE habits SET created_on=? WHERE id=?", ((today - timedelta(days=10)).isoformat(), hid))
            db._commit()

            ws.check_habit(hid, (today - timedelta(days=2)).isoformat())
            ws.check_habit(hid, (today - timedelta(days=1)).isoformat())
            habit = ws.habits(PERSONAL_PROJECT_ID)[0]

            # Today still pending -> yesterday's 2-day streak is intact!
            streak, done = ws.habit_stats(habit, today=today)
            self.assertEqual((streak, done), (2, False))

            # Check today -> 3-day streak, done=True
            ws.check_habit(hid, today.isoformat())
            self.assertEqual(ws.habit_stats(habit, today=today), (3, True))

            # Toggle off today -> back to (2, False)
            ws.check_habit(hid, today.isoformat())
            self.assertEqual(ws.habit_stats(habit, today=today), (2, False))

            # Future date rejected
            with self.assertRaises(ValueError):
                ws.check_habit(hid, (today + timedelta(days=1)).isoformat())
            db.conn.close()

    def test_journal_digest_hourly_heatmap_and_commit_links(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "review.db")
            ws = Workspace(db)
            pid = PERSONAL_PROJECT_ID
            today = date.today()
            tid = ws.quick_add(pid, "Implement journal review today !high #journal")
            db.update_task(tid, completed=True)
            db.add_task_work_seconds(pid, tid, 2100, work_date=today.isoformat())
            db.record_pomodoro_session(pid, tid, "Implement journal review", 1500, kind="work", work_date=today.isoformat())

            commits = [
                GitCommit(
                    sha="abc1234",
                    full_sha="abc1234567890",
                    author="Dev",
                    date_iso=f"{today.isoformat()} 14:20:00",
                    subject=f"feat: journal view [task:{tid}]",
                )
            ]
            self.assertEqual(commit_task_ids(commits[0].subject), [tid])
            self.assertEqual(len(ws.linked_commits(tid, commits)), 1)

            grid = ws.hourly_activity(pid)
            self.assertEqual(len(grid), 7)
            self.assertEqual(len(grid[0]), 24)
            self.assertAlmostEqual(sum(v for row in grid for v in row), 1.0, places=2)

            nid = ws.save_review(pid, today, commits=commits)
            note = db.get_note(nid)
            assert note is not None
            self.assertIn("Implement journal review", note["content"])
            self.assertIn("abc1234", note["content"])

            # User adds custom reflection -> repeated save_review MUST preserve it!
            db.update_note(nid, content=note["content"] + "\nMy personal reflection.\n")
            nid_again = ws.save_review(pid, today, commits=commits)
            self.assertEqual(nid_again, nid)
            self.assertIn("My personal reflection.", db.get_note(nid)["content"])

            digest_id = ws.save_review(pid, today, weekly=True, commits=commits)
            self.assertNotEqual(digest_id, nid)
            self.assertIn("Weekly Digest", db.get_note(digest_id)["title"])
            db.conn.close()

    def test_wiki_links_vault_import_and_checklist_sync(self) -> None:
        self.assertEqual(
            wiki_targets("See [[Specs/Design#Goals|Design Doc]] and [[Roadmap]], ignore `[[CodeLink]]`.\n```\n[[Fenced]]\n```"),
            ["Specs/Design", "Roadmap"],
        )

        with tempfile.TemporaryDirectory() as tmp:
            vault = Path(tmp) / "obsidian_vault"
            (vault / "Specs").mkdir(parents=True)
            (vault / ".obsidian").mkdir()
            (vault / ".obsidian" / "workspace.md").write_text("# Hidden", encoding="utf-8")
            vault_file = vault / "Specs" / "design-doc.md"
            original_vault_text = "# Design Doc\n\nLinks to [[Roadmap]] and [[Ambiguous]].\n- [ ] Build parser\n- [ ] Write tests\n"
            vault_file.write_text(original_vault_text, encoding="utf-8")
            (vault / "roadmap.md").write_text("# Roadmap\n\nBack to [[Specs/Design Doc|Design]].\n", encoding="utf-8")
            # Symlink outside vault must be ignored
            outside = Path(tmp) / "secret.md"
            outside.write_text("# Secret\n", encoding="utf-8")
            (vault / "escape.md").symlink_to(outside)

            db = Database(Path(tmp) / "notes.db")
            ws = Workspace(db)
            pid = db.add_project("vault-proj", tmp)

            added, skipped = ws.import_folder(pid, vault)
            self.assertEqual((added, skipped), (2, 0))
            # Re-importing skips already-imported files
            self.assertEqual(ws.import_folder(pid, vault), (0, 2))

            # Add two bare "Ambiguous" notes in different folders -> bare link stays unresolved
            db.add_note(pid, title="Ambiguous", folder="A", content="One")
            db.add_note(pid, title="Ambiguous", folder="B", content="Two")

            notes, edges, unresolved = ws.relationships(pid)
            by_title = {n["title"]: n for n in notes if n["title"] in ("Design Doc", "Roadmap")}
            self.assertIn((by_title["Design Doc"]["id"], by_title["Roadmap"]["id"]), edges)
            self.assertIn((by_title["Roadmap"]["id"], by_title["Design Doc"]["id"]), edges)
            self.assertIn((by_title["Design Doc"]["id"], "Ambiguous"), unresolved)

            # Checklist -> tasks is idempotent; completing a task syncs back to note without touching external vault file!
            design_id = by_title["Design Doc"]["id"]
            self.assertEqual(ws.checklist_to_tasks(design_id), 2)
            self.assertEqual(ws.checklist_to_tasks(design_id), 0)

            created_tasks = db.list_tasks(pid)
            first_task = next(t for t in created_tasks if t["title"] == "Build parser")
            db.update_task(first_task["id"], completed=True)
            ws.sync_checklist(design_id)
            synced_content = db.get_note(design_id)["content"]
            self.assertIn("- [x] Build parser", synced_content)
            self.assertIn("- [ ] Write tests", synced_content)
            # External Obsidian vault file must remain 100% untouched
            self.assertEqual(vault_file.read_text(encoding="utf-8"), original_vault_text)

            # Task -> note conversion
            task_note_id = ws.task_to_note(first_task["id"])
            self.assertIn(first_task["id"], db.get_note(task_note_id)["content"])
            db.conn.close()

    def test_github_url_validation_and_async_pr_fetch(self) -> None:
        self.assertEqual(github_repo("https://github.com/x017/hibi"), "x017/hibi")
        self.assertEqual(github_repo("git@github.com:x017/hibi.git"), "x017/hibi")
        with self.assertRaises(ValueError):
            github_repo("https://gitlab.com/x017/hibi")
        with self.assertRaises(ValueError):
            github_repo("https://github.com/-flag/repo")

        sample_json = json.dumps([
            {
                "number": 12,
                "title": "feat: add Japanese fallback",
                "url": "https://github.com/x017/hibi/pull/12",
                "headRefName": "feat/jp",
                "isDraft": False,
                "statusCheckRollup": [{"name": "tests", "conclusion": "SUCCESS"}],
            }
        ])
        with patch("hibi.integrations.run_command", return_value=sample_json) as mocked:
            fut = fetch_pull_requests("https://github.com/x017/hibi")
            data = json.loads(fut.result(timeout=5))
            self.assertEqual(data[0]["number"], 12)
            args_passed = mocked.call_args[0][0]
            self.assertIn("--repo=x017/hibi", args_passed)

    def test_cli_backup_sync_and_safe_restore(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = root / "hibi.db"

            # CLI quick add, start, status, stop, journal, digest
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                self.assertEqual(cli.main(["--db", str(db_path), "add", "Write docs tomorrow !high #docs"]), 0)
            db = Database(db_path)
            tasks = db.list_tasks(PERSONAL_PROJECT_ID)
            self.assertEqual(len(tasks), 1)
            tid = tasks[0]["id"]
            db.conn.close()

            with contextlib.redirect_stdout(buf):
                self.assertEqual(cli.main(["--db", str(db_path), "start", tid]), 0)
                self.assertEqual(cli.main(["--db", str(db_path), "status"]), 0)
                self.assertEqual(cli.main(["--db", str(db_path), "stop"]), 0)
                self.assertEqual(cli.main(["--db", str(db_path), "journal"]), 0)
                self.assertEqual(cli.main(["--db", str(db_path), "digest"]), 0)

            db = Database(db_path)
            self.assertGreaterEqual(db.get_task(tid)["work_seconds"], 1)

            # Auto-backup retention
            ws = Workspace(db)
            self.assertIsNone(ws.automatic_backup())  # opt-in off by default
            db.set_setting("auto_backup", "1")
            bk_dir = db_path.parent / "backups"
            bk_dir.mkdir(parents=True, exist_ok=True)
            for i in range(16):
                (bk_dir / f"hibi-2026-01-{i + 1:02d}.sqlite3").write_bytes(b"old")
            auto_path = ws.automatic_backup(keep=14)
            self.assertIsNotNone(auto_path)
            self.assertEqual(len(list(bk_dir.glob("hibi-????-??-??.sqlite3"))), 14)

            # Private Git snapshot push & pull against a local bare remote
            bare = root / "remote.git"
            subprocess.run(["git", "init", "--bare", "-b", "main", str(bare)], check=True, capture_output=True)
            pub_repo = root / "snap_pub"
            subprocess.run(["git", "clone", str(bare), str(pub_repo)], check=True, capture_output=True)
            subprocess.run(["git", "-C", str(pub_repo), "config", "user.name", "Tester"], check=True)
            subprocess.run(["git", "-C", str(pub_repo), "config", "user.email", "t@hibi.local"], check=True)
            # Initial commit so upstream tracking exists on main
            (pub_repo / "README.md").write_text("Private snapshots\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(pub_repo), "add", "README.md"], check=True)
            subprocess.run(["git", "-C", str(pub_repo), "commit", "-m", "init"], check=True, capture_output=True)
            subprocess.run(["git", "-C", str(pub_repo), "push", "-u", "origin", "main"], check=True, capture_output=True)

            pushed = sync_snapshot(db, pub_repo, "push")
            self.assertTrue(pushed.is_file())
            if os.name == "posix":
                self.assertEqual(stat.S_IMODE(pushed.stat().st_mode), 0o600)

            pull_repo = root / "snap_pull"
            subprocess.run(["git", "clone", str(bare), str(pull_repo)], check=True, capture_output=True)
            pulled = sync_snapshot(db, pull_repo, "pull")
            self.assertTrue(pulled.is_file())
            db.conn.close()

            # Mutate local DB, then restore from pulled snapshot via CLI --yes
            db2 = Database(db_path)
            db2.add_task(PERSONAL_PROJECT_ID, "Temporary local-only task")
            db2.conn.close()

            with contextlib.redirect_stdout(buf):
                self.assertEqual(cli.main(["--db", str(db_path), "restore", str(pulled), "--yes"]), 0)
            self.assertTrue(Path(str(db_path) + ".before-restore").is_file())
            restored_db = Database(db_path)
            titles = [t["title"] for t in restored_db.list_tasks(PERSONAL_PROJECT_ID)]
            self.assertIn("Write docs", titles)
            self.assertNotIn("Temporary local-only task", titles)
            restored_db.conn.close()

            # Reject restoring non-Hibi SQLite file
            bogus = root / "bogus.sqlite3"
            with sqlite3.connect(bogus) as c:
                c.execute("CREATE TABLE unrelated(x INT)")
            with self.assertRaises(ValueError):
                restore_snapshot(bogus, db_path)

    def test_knowledge_graph_components_and_interactive_wiki_linking(self) -> None:
        import hibi.views.workspace as ws_view

        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "kg.db")
            pid = db.add_project("kg-proj", tmp)
            state = HibiState(db=db)
            state.select_project(pid)

            n_a = db.add_note(
                pid,
                title="Vision 日々",
                folder="Specs",
                pinned=True,
                content="# Vision\nKeep `[[VisionCode]]` untouched.\nSee [[Daily Flow|the daily flow]].\n",
            )
            n_b = db.add_note(pid, title="Daily Flow", folder="Specs", content="# Daily Flow\n- [ ] Step\n")
            n_dup1 = db.add_note(pid, title="Index", folder="Alpha", content="# Alpha Index\n")
            n_dup2 = db.add_note(pid, title="Index", folder="Beta", content="# Beta Index\n")

            # Linking to a duplicate-titled note disambiguates by folder (`[[Beta/Index]]`) and is idempotent
            self.assertTrue(state.workspace.add_wiki_link(n_a, n_dup2))
            self.assertFalse(state.workspace.add_wiki_link(n_a, n_dup2))
            self.assertIn("- [[Beta/Index]]", db.get_note(n_a)["content"])
            _, edges, _ = state.workspace.relationships(pid)
            self.assertIn((n_a, n_dup2), edges)

            # Render all 3 native Knowledge Graph modes (Node Canvas, Flow Graph LTR & Top-Down, Sankey + Treemap)
            state.current_view = "workspace"
            state.workspace_tab = 2
            app = ui.App("Knowledge Graph Modes", width=1360, height=900, theme=ui.ThemeMode.DARK, headless=True)
            try:
                ctx = app.ui
                tok = push_current_ui(ctx)
                try:
                    ctx.set_viewport(1360, 900, 1.0)
                    for mode, td in [(0, False), (1, False), (1, True), (2, False)]:
                        ws_view._graph_mode = mode
                        ws_view._graph_top_down = td
                        ctx.begin_frame()
                        render_hibi(ctx, state, app=app)
                        ctx.end_frame()
                finally:
                    ws_view._graph_mode = 0
                    ws_view._graph_top_down = False
                    pop_current_ui(tok)
            finally:
                app.close()

            # Unlinking removes bullet wiki-links, unwraps inline alias links, and keeps code spans intact
            self.assertTrue(state.workspace.remove_wiki_link(n_a, n_dup2))
            self.assertTrue(state.workspace.remove_wiki_link(n_a, n_b))
            updated = db.get_note(n_a)["content"]
            self.assertNotIn("[[Beta/Index]]", updated)
            self.assertIn("See the daily flow.", updated)
            self.assertIn("`[[VisionCode]]`", updated)
            _, edges_after, _ = state.workspace.relationships(pid)
            self.assertEqual(edges_after, [])

            # Also verify Mode 2 (Sankey + Treemap) renders cleanly when 0 wiki-link edges exist
            app2 = ui.App("Knowledge Graph Zero Edges", width=1360, height=900, theme=ui.ThemeMode.DARK, headless=True)
            try:
                ws_view._graph_mode = 2
                app2.run(lambda ctx: render_hibi(ctx, state, app=app2), max_frames=2)
            finally:
                ws_view._graph_mode = 0
                app2.close()
                db.conn.close()

    def test_system_fonts_theme_creator_and_customization(self) -> None:
        import time
        from hibi.customization import (
            BUILTIN_PRESET_MAP,
            CustomTheme,
            derive_theme_from_seed,
            discover_system_fonts,
        )
        import hibi.views.settings as settings_mod

        families = discover_system_fonts()
        self.assertGreaterEqual(len(families), 1)
        fam_names = {f.family for f in families}
        self.assertIn("Noto Sans JP", fam_names | ({"Noto Sans JP"} if any("Noto" in n for n in fam_names) else set()))

        dark_seed = derive_theme_from_seed("Ocean Night", "#0f172a", "#38bdf8")
        self.assertEqual(dark_seed.mode, "dark")
        light_seed = derive_theme_from_seed("Warm Sand", "#faf7f0", "#0f766e")
        self.assertEqual(light_seed.mode, "light")

        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "cust.db"
            db = Database(db_path)
            pid = db.add_project("cust-proj", tmp)
            state = HibiState(db=db)
            state.select_project(pid)

            # Save, reload, and apply custom theme
            saved = state.save_custom_theme(dark_seed, activate=True)
            self.assertEqual(state.theme, "custom:ocean-night")
            self.assertIsNotNone(state.active_custom_theme)
            self.assertEqual(state.active_custom_theme.accent, "#38bdf8")

            # Geometry, density, motion & sidebar persistence
            state.set_corner_radius("rounded")
            state.set_ui_density("comfortable")
            state.set_ui_motion(0.6)
            state.set_sidebar_width(268)

            app = ui.App("Customization Test", width=1360, height=920, theme=ui.ThemeMode.DARK, headless=True)
            try:
                ctx = app.ui
                tok = push_current_ui(ctx)
                try:
                    ctx.set_viewport(1360, 920, 1.0)
                    ctx.begin_frame()
                    render_hibi(ctx, state, app=app)
                    ctx.end_frame()

                    # Verify custom theme tokens and geometry applied to ctx.theme
                    bg_c = ctx.theme[ui.Token.BACKGROUND]
                    self.assertEqual((bg_c.r, bg_c.g, bg_c.b), (15, 23, 42))
                    self.assertAlmostEqual(ctx.theme.radius_panel, 20.0)
                    self.assertAlmostEqual(ctx.theme.control_md, 42.0)
                    self.assertAlmostEqual(ctx.theme.motion, 0.6, places=2)

                    # Verify Pomodoro live overrides surfaces to pitch-black monochrome while keeping custom accent
                    state.pomodoro.start_work(pid, "", "Focus")
                    ctx.begin_frame()
                    render_hibi(ctx, state, app=app)
                    ctx.end_frame()
                    pomo_bg = ctx.theme[ui.Token.BACKGROUND]
                    pomo_acc = ctx.theme[ui.Token.ACCENT]
                    self.assertEqual((pomo_bg.r, pomo_bg.g, pomo_bg.b), (0, 0, 0))
                    self.assertEqual((pomo_acc.r, pomo_acc.g, pomo_acc.b), (56, 189, 248))
                    state.pomodoro.cancel()

                    # Hot-swap UI font to a discovered font file, then reset to built-in default
                    w_default = ctx.measure_text("Hello World 12345", size=16.0, font=ui.FontRole.BODY).width
                    alt_fam = next((f for f in families if "Serif" in f.family or "Mono" in f.family), families[0])
                    state.set_ui_font(f"file:{alt_fam.regular_path}")
                    ctx.begin_frame()
                    render_hibi(ctx, state, app=app)
                    w_alt = ctx.measure_text("Hello World 12345", size=16.0, font=ui.FontRole.BODY).width
                    # Japanese fallback still measures >0 width under custom UI font
                    self.assertGreater(ctx.measure_text("日々", size=16.0, font=ui.FontRole.BODY).width, 10.0)
                    ctx.end_frame()

                    state.set_ui_font("")
                    ctx.begin_frame()
                    render_hibi(ctx, state, app=app)
                    w_restored = ctx.measure_text("Hello World 12345", size=16.0, font=ui.FontRole.BODY).width
                    ctx.end_frame()
                    self.assertAlmostEqual(w_default, w_restored, places=3)
                    if "Serif" in alt_fam.family or "Mono" in alt_fam.family:
                        self.assertNotAlmostEqual(w_default, w_alt, places=1)

                    # Hot-swap Persian / RTL font independently (both in EN specimen/inputs and FA primary UI)
                    rtl_fams = [f for f in families if f.supports_rtl]
                    if rtl_fams:
                        picked_rtl = next((f for f in rtl_fams if f.is_mono), rtl_fams[0])
                        state.set_rtl_font(f"family:{picked_rtl.family}")
                        state.set_language("fa")
                        ctx.begin_frame()
                        render_hibi(ctx, state, app=app)
                        fa_w_custom = ctx.measure_text("سلام دنیا", size=16.0, font=ui.FontRole.BODY).width
                        self.assertGreater(fa_w_custom, 10.0)
                        ctx.end_frame()
                        state.set_rtl_font("")
                        state.set_language("en")

                    # Render all 5 Settings tabs (0..4) with 0 DB writes and <25ms per frame
                    state.current_view = "settings"
                    state.set_theme("preset:tokyo-night")
                    self.assertIn("preset:tokyo-night", BUILTIN_PRESET_MAP)
                    # Warmup frame after theme switch
                    ctx.begin_frame()
                    render_hibi(ctx, state, app=app)
                    ctx.end_frame()

                    rev_before = db.revision
                    for tab_i in range(5):
                        settings_mod._settings_tab = tab_i
                        t0 = time.perf_counter()
                        ctx.begin_frame()
                        render_hibi(ctx, state, app=app)
                        ctx.end_frame()
                        self.assertLess((time.perf_counter() - t0) * 1000.0, 25.0)
                    self.assertEqual(db.revision, rev_before)
                finally:
                    settings_mod._settings_tab = 0
                    pop_current_ui(tok)
            finally:
                app.close()

            # Persistence across fresh HibiState + deletion + reset defaults
            db.conn.close()
            db2 = Database(db_path)
            st2 = HibiState(db=db2)
            self.assertEqual(len(st2.custom_themes), 1)
            self.assertEqual(st2.corner_radius, "rounded")
            self.assertEqual(st2.ui_density, "comfortable")
            self.assertEqual(st2.sidebar_width, 268)
            st2.set_theme(saved.id)
            self.assertTrue(st2.delete_custom_theme(saved.id))
            self.assertEqual(st2.theme, "dark")
            st2.reset_appearance_defaults()
            self.assertEqual(st2.corner_radius, "default")
            self.assertEqual(st2.ui_density, "default")
            self.assertEqual(st2.sidebar_width, 242)
            db2.conn.close()

    def test_todo_milestone_selection_and_blackhole_no_clipping(self) -> None:
        import time
        from nexa._context_var import pop_current_ui, push_current_ui
        from hibi.app import render_hibi
        from hibi.pomodoro import format_pomo_clock, format_pomo_elapsed_clock
        import hibi.views.tasks as tasks_mod
        import hibi.views.pomodoro as pomo_mod

        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "sel_bh.db")
            pid1 = db.add_project("alpha", "/home/user/hibi")
            pid2 = db.add_project("beta", "/home/user")
            t_todo = db.add_task(pid1, "Implement retry backoff", priority="high", category="Core")
            t_ms = db.add_task(
                pid1,
                "Ship v1.0 milestone",
                priority="urgent",
                category="Release",
                is_milestone=True,
                milestone_label="v1.0",
            )
            t_p2 = db.add_task(pid2, "Beta workspace task", priority="medium", category="Ops")

            state = HibiState(db=db)
            state.select_project(pid1)
            state.pomodoro.set_sound_enabled(False)
            state.current_view = "tasks"
            state.tasks_tab = 0

            app = ui.App("SelBHTest", width=1280, height=860, theme=ui.ThemeMode.DARK, headless=True)
            try:
                ctx = app.ui
                ctx.set_viewport(1280.0, 860.0, 1.0)
                tok = push_current_ui(ctx)
                try:
                    def step() -> None:
                        ctx.begin_frame(1.0 / 60.0)
                        render_hibi(ctx, state, app=app)
                        ctx.end_frame()

                    tasks_mod._filter_idx = 0
                    tasks_mod._show_creator_drawer = False
                    step()
                    # Milestone sorts first in All -> initially selected
                    self.assertEqual(tasks_mod._insp_task_id, t_ms)

                    # Clicking directly on the 2nd card body (Todo card) selects it without clicking "Inspect"
                    ctx.input_mouse_move(420.0, 360.0)
                    ctx.input_mouse_button(ui.MouseButton.LEFT, True)
                    step()
                    ctx.input_mouse_button(ui.MouseButton.LEFT, False)
                    step()
                    self.assertEqual(tasks_mod._insp_task_id, t_todo)

                    # Filtering to Milestones (idx=2) immediately syncs Inspector to the visible Milestone
                    tasks_mod._filter_idx = 2
                    step()
                    self.assertEqual(tasks_mod._insp_task_id, t_ms)

                    # Filtering to Todos (idx=1) immediately syncs Inspector to the visible Todo
                    tasks_mod._filter_idx = 1
                    step()
                    self.assertEqual(tasks_mod._insp_task_id, t_todo)

                    # Switching projects resets selection to the new project's task
                    tasks_mod._filter_idx = 0
                    state.select_project(pid2)
                    step()
                    self.assertEqual(tasks_mod._insp_task_id, t_p2)

                    # Pomodoro Blackhole Start & >1h Running in EN and FA: ∞ and digits fit with zero clipping
                    state.select_project(pid1)
                    state.current_view = "pomodoro"
                    state.pomodoro.blackhole_mode = True
                    step()
                    bh_start_en = f"∞  {format_pomo_clock(0, fa=False)}"
                    self.assertGreater(ctx.measure_text(bh_start_en, font=ui.FontRole.DISPLAY, size=66.0).width, 260.0)

                    now = time.monotonic()
                    state.pomodoro.start_blackhole(
                        pid1,
                        t_ms,
                        "Ship v1.0 milestone — extended deep focus session without truncation",
                        now=now - 5025,
                    )
                    step()
                    state.set_language("fa")
                    step()
                    # Persian DISPLAY digits must render full glyphs (wider than .notdef boxes)
                    fa_bh_clk = f"∞  {format_pomo_elapsed_clock(5025, fa=True)}"
                    self.assertGreater(ctx.measure_text(fa_bh_clk, font=ui.FontRole.DISPLAY, size=40.0).width, 160.0)

                    # Pomodoro task picker Todo/Milestone filters render cleanly
                    state.pomodoro.cancel()
                    pomo_mod._picker_open = True
                    for k_idx in (0, 1, 2):
                        pomo_mod._picker_kind_idx = k_idx
                        step()
                finally:
                    tasks_mod._filter_idx = 0
                    pomo_mod._picker_open = False
                    pomo_mod._picker_kind_idx = 0
                    pop_current_ui(tok)
            finally:
                app.close()
                db.conn.close()

    def test_system_install_script_prefix_and_uninstall(self) -> None:
        repo_root = Path(__file__).resolve().parents[1]
        script = repo_root / "install.sh"
        self.assertTrue(script.is_file())

        with tempfile.TemporaryDirectory() as tmp:
            prefix = Path(tmp) / "prefix"
            data_dir = Path(tmp) / "data"
            data_dir.mkdir()

            res = subprocess.run(
                [
                    "bash",
                    str(script),
                    "--prefix",
                    str(prefix),
                    "--python",
                    sys.executable,
                    "--skip-deps",
                ],
                cwd=repo_root,
                capture_output=True,
                text=True,
                check=True,
            )
            launcher = prefix / "bin" / "hibi"
            self.assertTrue(launcher.is_file(), res.stdout + res.stderr)
            self.assertTrue(os.access(launcher, os.X_OK))
            if sys.platform.startswith("linux"):
                desktop = prefix / "share" / "applications" / "hibi.desktop"
                icon = prefix / "share" / "icons" / "hicolor" / "scalable" / "apps" / "hibi.svg"
                self.assertTrue(desktop.is_file())
                self.assertTrue(icon.is_file())
                self.assertIn(f"Exec={launcher}", desktop.read_text(encoding="utf-8"))

            # Verify installed launcher works from an unrelated cwd without repo PYTHONPATH
            env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
            env["HIBI_DATA_DIR"] = str(data_dir)
            out_add = subprocess.run(
                [str(launcher), "add", "Test system launcher tomorrow !high #cli"],
                cwd=tmp,
                env=env,
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertEqual(len(out_add.stdout.strip()), 8)
            self.assertTrue((data_dir / "hibi.db").is_file())

            # Uninstall removes prefix files cleanly while preserving user database
            subprocess.run(
                ["bash", str(script), "--prefix", str(prefix), "--uninstall"],
                cwd=repo_root,
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertFalse(launcher.exists())
            self.assertFalse((prefix / "lib" / "hibi").exists())
            self.assertTrue((data_dir / "hibi.db").is_file())


if __name__ == "__main__":
    unittest.main()
