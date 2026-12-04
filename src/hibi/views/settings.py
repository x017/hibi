"""Settings & Workspace Preferences — Instant-open macOS System Settings layout."""

from __future__ import annotations

from pathlib import Path

import nexa as ui

from ..db import DEFAULT_TAGS, parse_tags
from ..i18n import GIT_LINK_PREFIXES, join_git_url, locale_manager, rtl_input, split_git_url, tr
from ..state import (
    ACCENT_MAP,
    WORK_HEATMAP_PRESETS,
    HibiState,
    color_to_hex,
    hex_to_color,
)

THEME_MODES: list[str] = ["dark", "light", "system"]
ACCENT_KEYS: list[str] = list(ACCENT_MAP.keys())
ACCENT_LABELS: list[str] = [k.capitalize() for k in ACCENT_KEYS]

_settings_tab: int = 0
_new_tag_name: str = ""
_backup_picker_open: bool = False
_proj_name_buf: str = ""
_proj_host_idx: int = 0
_proj_slug_buf: str = ""
_loaded_proj_id: str = ""


def draw_settings(state: HibiState) -> None:
    global _settings_tab, _new_tag_name, _backup_picker_open
    global _proj_name_buf, _proj_host_idx, _proj_slug_buf, _loaded_proj_id

    proj = state.active_project
    if proj and proj["id"] != _loaded_proj_id:
        _loaded_proj_id = proj["id"]
        _proj_name_buf = proj["name"]
        _proj_host_idx, _proj_slug_buf = split_git_url(proj.get("github_url", ""))

    tab_labels = (
        ["عمومی و زبان", "ظاهر و زمان کار", "پروژه و برچسب‌ها", "ذخیره‌سازی و پشتیبان"]
        if state.is_rtl
        else ["General & Language", "Appearance & Work Time", "Project & Tags", "Storage & Backup"]
    )

    with ui.scroll("settings_scroll", width=ui.FILL, height=ui.FILL):
        with ui.column(width=ui.FILL, align=ui.Align.CENTER, pad=32, gap=24):
            with ui.column(width=ui.FILL, max_width=880, gap=24):
                # Clean Header + Top Category Tabs (macOS System Settings convention)
                with ui.column(width=ui.FILL, gap=6):
                    ui.heading(tr(state, "settings_title"), level=1)
                    ui.muted(tr(state, "settings_subtitle"))

                _settings_tab = ui.tabs("settings_category_tabs", tab_labels, _settings_tab)

                # --- TAB 0: General & Language ---
                if _settings_tab == 0:
                    with ui.card(width=ui.FILL, pad=24, gap=18):
                        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=10):
                            ui.icon(ui.Icon.GLOBE, size=20, color=ui.Color.ACCENT)
                            with ui.column(gap=2):
                                ui.heading(tr(state, "language"), level=3)
                                ui.muted("Switch instantly between English (LTR) and Persian / فارسی (full RTL mirroring).")

                        ui.separator()

                        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=16):
                            with ui.column(gap=4, width=ui.GROW()):
                                ui.label("Interface Language & Direction")
                                ui.muted("Applies immediately across navigation, calendars, inputs, and charts.")
                            lang_idx = 1 if state.language == "fa" else 0
                            new_lang_idx = ui.segmented(
                                "settings_lang_seg",
                                ["English (LTR)", "فارسی · Persian (RTL)"],
                                lang_idx,
                            )
                            if new_lang_idx != lang_idx:
                                state.set_language("fa" if new_lang_idx == 1 else "en")

                        ui.separator()

                        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=12, wrap=True):
                            with ui.column(gap=4, width=ui.GROW()):
                                ui.label("Typography & Complex Script Engine")
                                ui.muted("Bundled Noto Sans JP renders 日々 / 日本語 offline; RTL font discovery is cached at startup.")
                            ui.badge(
                                "JP Font: Noto Sans JP (日々)",
                                tone=ui.Tone.SUCCESS if locale_manager.jp_font_loaded else ui.Tone.INFO,
                            )
                            ui.badge(
                                f"RTL Font: {locale_manager.rtl_font_name}",
                                tone=ui.Tone.INFO,
                            )
                            ui.badge(
                                "HarfBuzz Shaping Ready" if locale_manager.shaping_supported else "Fallback Shaping",
                                tone=ui.Tone.SUCCESS if locale_manager.shaping_supported else ui.Tone.WARNING,
                            )

                # --- TAB 1: Appearance & Work Time ---
                elif _settings_tab == 1:
                    with ui.card(width=ui.FILL, pad=24, gap=18):
                        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=10):
                            ui.icon(ui.Icon.SUN, size=20, color=ui.Color.ACCENT)
                            with ui.column(gap=2):
                                ui.heading("Theme & Brand Accent", level=3)
                                ui.muted("Customize window appearance and semantic accent color.")

                        ui.separator()

                        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=16):
                            with ui.column(gap=4, width=ui.GROW()):
                                ui.label(tr(state, "theme_mode"))
                                ui.muted("Follow OS dark/light appearance or lock a preferred surface theme.")
                            cur_mode_idx = THEME_MODES.index(state.theme) if state.theme in THEME_MODES else 0
                            new_mode_idx = ui.segmented(
                                "settings_theme_seg",
                                ["Dark", "Light", "Auto (OS)"],
                                cur_mode_idx,
                            )
                            if new_mode_idx != cur_mode_idx:
                                state.set_theme(THEME_MODES[new_mode_idx])

                        ui.separator()

                        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=16):
                            with ui.column(gap=4, width=ui.GROW()):
                                ui.label(tr(state, "accent_color"))
                                ui.muted("Highlights active navigation, charts, focus rings, and primary actions.")
                            cur_acc_idx = ACCENT_KEYS.index(state.accent) if state.accent in ACCENT_KEYS else 0
                            with ui.row(gap=8, wrap=True, align=ui.Align.CENTER):
                                for idx, label in enumerate(ACCENT_LABELS):
                                    active = idx == cur_acc_idx
                                    with ui.id_scope(f"acc_btn_{label}"):
                                        if ui.button(
                                            label,
                                            variant=ui.ButtonVariant.PRIMARY if active else ui.ButtonVariant.OUTLINE,
                                            selected=active,
                                        ):
                                            state.set_accent(ACCENT_KEYS[idx])

                        ui.separator()

                        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=16):
                            with ui.column(gap=4, width=ui.GROW()):
                                ui.label("Interface Font Scale")
                                ui.muted("Scale typography comfortably across all views (0.80x – 1.60x).")
                            scale = ui.slider(
                                "Font Scale",
                                state.font_scale,
                                0.8,
                                1.6,
                                step=0.05,
                                show_value=True,
                                format="%.2fx",
                                width=240,
                            )
                            if abs(scale - state.font_scale) > 0.001:
                                state.font_scale = round(scale, 2)
                                state.db.set_setting("font_scale", str(state.font_scale))
                            if abs(state.font_scale - 1.0) > 0.001:
                                if ui.button("1.0x", variant=ui.ButtonVariant.GHOST):
                                    state.font_scale = 1.0
                                    state.db.set_setting("font_scale", "1.0")

                    with ui.card(width=ui.FILL, pad=24, gap=18):
                        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=10):
                            ui.icon(ui.Icon.CLOCK, size=20, color=state.work_heatmap_display_color)
                            with ui.column(gap=2):
                                ui.heading(f"{tr(state, 'work_time')} & Heatmap Palette", level=3)
                                ui.muted("Configure your daily focus target and custom color for the 52-week Work Hours heatmap.")

                        ui.separator()

                        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=16):
                            with ui.column(gap=4, width=ui.GROW()):
                                ui.label(tr(state, "daily_goal"))
                                ui.muted("Used for daily progress rings and productivity velocity benchmarks.")
                            new_goal = ui.slider(
                                "Daily Goal",
                                state.daily_goal_hours,
                                0.5,
                                12.0,
                                step=0.5,
                                show_value=True,
                                format="%.1f hrs",
                                width=260,
                            )
                            if round(new_goal, 1) != state.daily_goal_hours:
                                state.set_daily_goal_hours(new_goal)

                        ui.separator()

                        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=16):
                            with ui.column(gap=4, width=ui.GROW()):
                                ui.label("Work Hours Heatmap Color")
                                ui.muted("Pick any custom hex shade or choose a curated preset below.")
                            picked = ui.color_picker("st_work_hm_picker", state.work_heatmap_color)
                            if color_to_hex(picked).lower() != state.work_heatmap_hex.lower():
                                state.set_work_heatmap_color(picked)

                        with ui.row(width=ui.FILL, gap=8, wrap=True, align=ui.Align.CENTER):
                            for p_lbl, p_hex in WORK_HEATMAP_PRESETS:
                                is_sel = state.work_heatmap_hex.lower() == p_hex.lower()
                                with ui.id_scope(f"st_hm_{p_lbl}"):
                                    if ui.chip(p_lbl, is_sel) and not is_sel:
                                        state.set_work_heatmap_color(hex_to_color(p_hex))

                # --- TAB 2: Project & Tags ---
                elif _settings_tab == 2:
                    if proj:
                        with ui.card(width=ui.FILL, pad=24, gap=18):
                            with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=10):
                                ui.icon(ui.Icon.LINK, size=20, color=ui.Color.ACCENT)
                                with ui.column(gap=2):
                                    ui.heading(f"Active Project — {proj['name']}", level=3)
                                    ui.muted(f"Repository path: {proj['repo_path']}")

                            ui.separator()

                            with ui.column(width=ui.FILL, gap=14):
                                with ui.column(width=ui.FILL, gap=6):
                                    ui.label("Project Display Name")
                                    _proj_name_buf = rtl_input("st_proj_name", _proj_name_buf, width=ui.FILL)

                                with ui.column(width=ui.FILL, gap=6):
                                    ui.label(tr(state, "git_link"))
                                    with ui.row(width=ui.FILL, gap=10, align=ui.Align.CENTER):
                                        _proj_host_idx = ui.select(
                                            "st_proj_host",
                                            ["GitHub", "GitLab", "Codeberg", "Bitbucket"],
                                            _proj_host_idx,
                                            width=140,
                                        )
                                        _proj_slug_buf = rtl_input(
                                            "st_proj_slug",
                                            _proj_slug_buf,
                                            prefix=GIT_LINK_PREFIXES[_proj_host_idx],
                                            placeholder="owner/repository",
                                            clearable=True,
                                            width=ui.GROW(),
                                        )

                                with ui.row(width=ui.FILL, align=ui.Align.CENTER):
                                    ui.spacer()
                                    if ui.button(
                                        "Save Project Details",
                                        icon=ui.Icon.CHECK,
                                        variant=ui.ButtonVariant.PRIMARY,
                                    ):
                                        full_u = join_git_url(_proj_host_idx, _proj_slug_buf)
                                        state.db.update_project(proj["id"], name=_proj_name_buf, github_url=full_u)
                                        state.notify("Project settings updated", ui.Tone.SUCCESS)

                    with ui.card(width=ui.FILL, pad=24, gap=18):
                        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=10):
                            ui.icon(ui.Icon.TAG, size=20, color=ui.Color.ACCENT)
                            with ui.column(gap=2):
                                ui.heading("Workspace Tag Catalog", level=3)
                                ui.muted("Shared tags available in Tasks, Milestones, and Markdown Notes multi-select pickers.")

                        ui.separator()

                        with ui.row(width=ui.FILL, gap=10, align=ui.Align.CENTER):
                            _new_tag_name = rtl_input(
                                "st_new_tag_in",
                                _new_tag_name,
                                placeholder="Create a new tag (e.g. release-v2, frontend)...",
                                clearable=True,
                                width=ui.GROW(),
                            )
                            if ui.button("Add Tag", icon=ui.Icon.PLUS, variant=ui.ButtonVariant.SECONDARY):
                                if _new_tag_name.strip():
                                    state.db.add_tag(_new_tag_name)
                                    _new_tag_name = ""
                                    state.notify("Tag added to catalog", ui.Tone.SUCCESS)

                        custom_tags = parse_tags(state.db.get_setting("custom_tags", "[]"))
                        with ui.row(width=ui.FILL, gap=8, wrap=True):
                            for tg in DEFAULT_TAGS:
                                ui.badge(f"#{tg}", tone=ui.Tone.NEUTRAL)
                            for ctg in custom_tags:
                                with ui.id_scope(f"rm_ctg_{ctg}"):
                                    if not ui.chip(f"#{ctg} ✕", True):
                                        state.db.remove_custom_tag(ctg)

                # --- TAB 3: Storage & Backup ---
                else:
                    with ui.card(width=ui.FILL, pad=24, gap=18):
                        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=10):
                            ui.icon(ui.Icon.FOLDER, size=20, color=ui.Color.ACCENT)
                            with ui.column(gap=2):
                                ui.heading("Local SQLite Storage & JSON Backup", level=3)
                                ui.muted("All projects, tasks, milestones, notes, and work logs are stored locally on your machine.")

                        ui.separator()

                        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=16):
                            with ui.column(gap=4, width=ui.GROW()):
                                ui.label("SQLite Database Path")
                                ui.code(str(state.db.path))
                            if ui.button("Export Full JSON Backup", icon=ui.Icon.DOWNLOAD, variant=ui.ButtonVariant.OUTLINE):
                                _backup_picker_open = True

                        if _backup_picker_open:
                            default_bk = str(Path.home() / "hibi-backup.json")
                            bk_res = ui.file_picker(
                                "st_backup_dlg",
                                default_bk,
                                title="Save Hibi Workspace Backup",
                                save=True,
                                filter=".json",
                            )
                            if bk_res.confirmed:
                                out = state.db.export_backup_json(Path(bk_res.path).expanduser())
                                state.notify(f"Backup written to {out}", ui.Tone.SUCCESS)
                                _backup_picker_open = False
                            elif not bk_res.open:
                                _backup_picker_open = False

                        ui.separator()

                        auto_bk = state.db.get_setting("auto_backup", "0") == "1"
                        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=16):
                            with ui.column(gap=4, width=ui.GROW()):
                                new_auto = ui.checkbox(
                                    "Daily Automatic SQLite Snapshots (keep last 14)",
                                    auto_bk,
                                )
                                if new_auto != auto_bk:
                                    state.db.set_setting("auto_backup", "1" if new_auto else "0")
                                ui.muted(f"Snapshot directory: {state.db.path.parent / 'backups'}")
                            if ui.button("Snapshot SQLite Now", icon=ui.Icon.CHECK, variant=ui.ButtonVariant.SECONDARY):
                                from datetime import date
                                from ..integrations import snapshot
                                out_sq = snapshot(
                                    state.db,
                                    state.db.path.parent / "backups" / f"manual-{date.today().isoformat()}.sqlite3",
                                )
                                state.notify(f"SQLite snapshot saved: {out_sq.name}", ui.Tone.SUCCESS)
