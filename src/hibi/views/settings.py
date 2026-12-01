from __future__ import annotations

from pathlib import Path
import nexa as ui
from nexa import fonts

from ..db import DEFAULT_TAGS, parse_tags
from ..i18n import GIT_LINK_PREFIXES, join_git_url, split_git_url, tr
from ..state import ACCENT_MAP, WORK_HEATMAP_PRESETS, HibiState, hex_to_color


ACCENT_KEYS = list(ACCENT_MAP.keys())
ACCENT_LABELS = [k.capitalize() for k in ACCENT_KEYS]

_new_tag_name: str = ""
_proj_name_buf: str = ""
_proj_host_idx: int = 0
_proj_slug_buf: str = ""
_loaded_settings_pid: str = ""
_backup_picker_open: bool = False


def draw_settings(state: HibiState) -> None:
    global _new_tag_name, _proj_name_buf, _proj_host_idx, _proj_slug_buf, _loaded_settings_pid, _backup_picker_open

    proj = state.active_project
    if proj and _loaded_settings_pid != proj["id"]:
        _loaded_settings_pid = proj["id"]
        _proj_name_buf = proj["name"]
        _proj_host_idx, _proj_slug_buf = split_git_url(proj.get("github_url", ""))
        _proj_slug_buf = _proj_slug_buf.removesuffix(".git")

    with ui.scroll("settings_scroll", width=ui.FILL, height=ui.FILL):
        with ui.column(width=ui.FILL, pad=24, gap=18, direction=state.direction):
            with ui.column(gap=4):
                ui.heading(tr(state, "settings_title"), level=1)
                ui.muted(tr(state, "settings_subtitle"))

            # 1) Language & Persian RTL Layout
            with ui.card(width=ui.FILL, pad=18, gap=12):
                with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8):
                    ui.icon(ui.Icon.GLOBE, size=18, color=ui.Color.ACCENT)
                    ui.heading(tr(state, "language"), level=3)

                with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=12):
                    ui.label("Interface Language & Direction")
                    ui.spacer()
                    lang_idx = 1 if state.language == "fa" else 0
                    new_lang = ui.segmented(
                        "settings_lang_seg",
                        ["English (LTR)", "فارسی — Persian (RTL)"],
                        lang_idx,
                    )
                    if new_lang != lang_idx:
                        state.set_language("fa" if new_lang == 1 else "en")
                        state.notify(
                            "زبان فارسی و چیدمان راست‌به‌چپ فعال شد" if new_lang == 1 else "Switched to English (LTR)",
                            ui.Tone.ACCENT,
                        )

                rtl_font = fonts.find_rtl_font()
                shaping_ok = fonts.supports_text_shaping()
                ui.muted(
                    f"OpenType shaping: {'Enabled' if shaping_ok else 'Unavailable'} · RTL font: {rtl_font.name if rtl_font else 'System default'}"
                )

            # 2) Appearance (Theme & Accent)
            with ui.card(width=ui.FILL, pad=18, gap=12):
                with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8):
                    ui.icon(ui.Icon.SUN, size=18, color=ui.Color.ACCENT)
                    ui.heading("Appearance", level=3)

                with ui.row(width=ui.FILL, align=ui.Align.CENTER):
                    ui.label(tr(state, "theme_mode"))
                    ui.spacer()
                    modes = ["dark", "light", "system"]
                    cur_m = modes.index(state.theme) if state.theme in modes else 0
                    new_m = ui.segmented("settings_theme_seg", ["Dark", "Light", "System"], cur_m)
                    if new_m != cur_m:
                        state.set_theme(modes[new_m])

                with ui.row(width=ui.FILL, align=ui.Align.CENTER):
                    ui.label(tr(state, "accent_color"))
                    ui.spacer()
                    cur_acc = ACCENT_KEYS.index(state.accent) if state.accent in ACCENT_KEYS else 0
                    new_acc = ui.select("settings_acc_sel", ACCENT_LABELS, cur_acc, width=190)
                    if new_acc != cur_acc:
                        state.set_accent(ACCENT_KEYS[new_acc])

            # 3) Local Work Hours & Custom Heatmap Color
            with ui.card(width=ui.FILL, pad=18, gap=12):
                with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8):
                    ui.icon(ui.Icon.CLOCK, size=18, color=state.work_heatmap_color)
                    ui.heading(tr(state, "local_work_hours"), level=3)

                with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=10, wrap=True):
                    ui.label(tr(state, "heatmap_color"))
                    picked = ui.color_picker("settings_hm_color", state.work_heatmap_color)
                    state.set_work_heatmap_color(picked)
                    for p_lbl, p_hex in WORK_HEATMAP_PRESETS:
                        is_sel = state.work_heatmap_hex.lower() == p_hex.lower()
                        with ui.id_scope(f"st_hm_{p_lbl}"):
                            if ui.chip(p_lbl, is_sel) and not is_sel:
                                state.set_work_heatmap_color(hex_to_color(p_hex))

                with ui.row(width=ui.FILL, align=ui.Align.CENTER):
                    ui.label(tr(state, "daily_goal"))
                    ui.spacer()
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

            # 4) Active Project & Prefixed Git Link
            if proj:
                with ui.card(width=ui.FILL, pad=18, gap=12):
                    with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8):
                        ui.icon(ui.Icon.LINK, size=18, color=ui.Color.ACCENT)
                        ui.heading(f"Project Settings — {proj['name']}", level=3)

                    with ui.row(width=ui.FILL, gap=10, align=ui.Align.END):
                        with ui.column(gap=4, width=220):
                            ui.muted("Project Display Name")
                            _proj_name_buf = ui.input("st_proj_name", _proj_name_buf, width=ui.FILL)
                        with ui.column(gap=4, width=ui.GROW()):
                            ui.muted(tr(state, "git_link"))
                            with ui.row(width=ui.FILL, gap=8, align=ui.Align.CENTER):
                                _proj_host_idx = ui.select(
                                    "st_proj_host",
                                    ["GitHub", "GitLab", "Codeberg", "Bitbucket"],
                                    _proj_host_idx,
                                    width=120,
                                )
                                _proj_slug_buf = ui.input(
                                    "st_proj_slug",
                                    _proj_slug_buf,
                                    prefix=GIT_LINK_PREFIXES[_proj_host_idx],
                                    placeholder="owner/repository",
                                    clearable=True,
                                    width=ui.GROW(),
                                )
                        if ui.button("Save Project", icon=ui.Icon.CHECK, variant=ui.ButtonVariant.PRIMARY):
                            full_u = join_git_url(_proj_host_idx, _proj_slug_buf)
                            state.db.update_project(proj["id"], name=_proj_name_buf, github_url=full_u)
                            state.notify("Project settings updated", ui.Tone.SUCCESS)

            # 5) Tag Catalog Manager
            with ui.card(width=ui.FILL, pad=18, gap=12):
                with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8):
                    ui.icon(ui.Icon.TAG, size=18, color=ui.Color.ACCENT)
                    ui.heading("Workspace Tag Catalog", level=3)

                with ui.row(width=ui.FILL, gap=8, align=ui.Align.CENTER):
                    _new_tag_name = ui.input(
                        "st_new_tag_in",
                        _new_tag_name,
                        placeholder="Create new tag for tasks & notes...",
                        clearable=True,
                        width=280,
                    )
                    if ui.button("Add Tag", icon=ui.Icon.PLUS, variant=ui.ButtonVariant.SECONDARY):
                        if _new_tag_name.strip():
                            state.db.add_tag(_new_tag_name)
                            _new_tag_name = ""
                            state.notify("Tag added to multi-select catalog", ui.Tone.SUCCESS)

                custom_tags = parse_tags(state.db.get_setting("custom_tags", "[]"))
                with ui.row(width=ui.FILL, gap=6, wrap=True):
                    for tg in DEFAULT_TAGS:
                        ui.badge(f"#{tg}", tone=ui.Tone.NEUTRAL)
                    for ctg in custom_tags:
                        with ui.id_scope(f"rm_ctg_{ctg}"):
                            if not ui.chip(f"#{ctg} ✕", True):
                                state.db.remove_custom_tag(ctg)

            # 6) Database & Backup
            with ui.card(width=ui.FILL, pad=18, gap=10):
                ui.heading("SQLite Storage & Backup", level=3)
                ui.muted(f"Database file: {state.db.path}")
                with ui.row(gap=10, align=ui.Align.CENTER):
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
