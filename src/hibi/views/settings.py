"""Settings, Theme Studio & System Font Customization."""

from __future__ import annotations

import json
from pathlib import Path

import nexa as ui

from ..customization import (
    BUILTIN_PRESET_THEMES,
    DENSITY_LABELS,
    RADIUS_LABELS,
    CustomTheme,
    derive_theme_from_seed,
    discover_system_fonts,
    format_font_spec_label,
    slugify_theme_id,
)
from ..db import DEFAULT_TAGS, parse_tags
from ..i18n import GIT_LINK_PREFIXES, join_git_url, locale_manager, rtl_input, split_git_url, tr
from ..markdown_lsp import get_external_markdown_lsp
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

# --- Theme Creator Studio State ---
_creator_theme: CustomTheme = derive_theme_from_seed(
    "Midnight Indigo",
    "#141622",
    "#6366f1",
    theme_id="custom:midnight-indigo",
)
_creator_live_preview: bool = False
_creator_seed: int = 42
_creator_locked: list[bool] = [False, False, False, False, False]
_show_theme_json_io: bool = False
_theme_json_in: str = ""
_theme_import_picker_open: bool = False
_theme_export_picker_open: bool = False

# --- Font Picker Dialog State ---
_ui_font_picker_open: bool = False
_rtl_font_picker_open: bool = False
_mono_font_picker_open: bool = False


def _sync_live_preview(state: HibiState) -> None:
    if _creator_live_preview:
        state.preview_theme = _creator_theme.normalized()


def _load_into_creator(state: HibiState, source: CustomTheme, *, as_clone: bool = False) -> None:
    global _creator_theme
    data = source.to_export_dict()
    if source.builtin or as_clone:
        clone_name = f"{source.name} Custom" if source.builtin else f"{source.name} Copy"
        data["name"] = clone_name[:48]
        data["id"] = slugify_theme_id(clone_name)
    _creator_theme = CustomTheme.from_dict(data, builtin=False)
    _sync_live_preview(state)


def _draw_token_picker(
    state: HibiState,
    picker_id: str,
    label: str,
    field_name: str,
) -> None:
    global _creator_theme
    cur_hex = getattr(_creator_theme, field_name)
    with ui.row(width=262, align=ui.Align.CENTER, gap=10):
        picked = ui.color_picker(picker_id, hex_to_color(cur_hex, "#18181b"))
        new_hex = color_to_hex(picked).lower()
        if new_hex != cur_hex.lower():
            setattr(_creator_theme, field_name, new_hex)
            _sync_live_preview(state)
        ui.label(label)


def _draw_theme_card(
    state: HibiState,
    theme_item: CustomTheme,
    *,
    is_custom: bool = False,
) -> None:
    is_active = state.preview_theme is None and state.theme == theme_item.id
    swatches: list[ui.ColorLike] = [
        theme_item.bg,
        theme_item.surface_raised,
        theme_item.border,
        theme_item.accent,
        theme_item.fg,
    ]
    with ui.card(
        id=f"th_card_{theme_item.id}",
        width=262,
        pad=14,
        gap=10,
        border_color=ui.Color.ACCENT if is_active else ui.Color.BORDER,
    ):
        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8):
            ui.label(theme_item.name)
            ui.spacer()
            ui.badge(
                "ACTIVE" if is_active else theme_item.mode.upper(),
                tone=ui.Tone.ACCENT if is_active else ui.Tone.NEUTRAL,
            )

        with ui.id_scope(f"sw_{theme_item.id}"):
            ui.palette_strip(
                f"{theme_item.bg.upper()} · {theme_item.accent.upper()}",
                swatches,
                no_shuffle=True,
                plain=True,
                height=22.0,
            )

        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=6):
            with ui.id_scope(f"act_{theme_item.id}"):
                if ui.button(
                    "Active" if is_active else "Apply",
                    icon=ui.Icon.CHECK if is_active else None,
                    size=ui.ControlSize.SM,
                    variant=ui.ButtonVariant.PRIMARY if is_active else ui.ButtonVariant.SECONDARY,
                    width=ui.GROW(),
                ):
                    global _creator_live_preview
                    _creator_live_preview = False
                    state.set_theme(theme_item.id)

                if ui.button(
                    "Edit" if is_custom else "Customize",
                    icon=ui.Icon.PALETTE,
                    size=ui.ControlSize.SM,
                    variant=ui.ButtonVariant.OUTLINE,
                ):
                    _load_into_creator(state, theme_item, as_clone=not is_custom)
                    state.notify(f"Loaded '{_creator_theme.name}' into Theme Creator", ui.Tone.INFO)

                if is_custom:
                    if ui.icon_button(
                        ui.Icon.TRASH,
                        size=ui.ControlSize.SM,
                        tooltip="Delete custom theme",
                    ):
                        state.delete_custom_theme(theme_item.id)
                        state.notify(f"Deleted theme '{theme_item.name}'", ui.Tone.NEUTRAL)


def _draw_themes_and_creator_tab(state: HibiState) -> None:
    global _creator_theme, _creator_live_preview, _creator_seed, _creator_locked
    global _show_theme_json_io, _theme_json_in, _theme_import_picker_open, _theme_export_picker_open

    # --- 1) Core Surface Modes & Brand Accent ---
    with ui.card(width=ui.FILL, pad=24, gap=18):
        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=10):
            ui.icon(ui.Icon.SUN, size=20, color=ui.Color.ACCENT)
            with ui.column(gap=2, width=ui.GROW()):
                ui.heading("Theme Gallery & Brand Accent", level=3)
                ui.muted("Choose a core OS mode, apply a curated developer palette, or select one of your own themes.")
            if state.preview_theme is not None:
                ui.badge("LIVE PREVIEWING DRAFT", tone=ui.Tone.WARNING)

        ui.separator()

        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=16, wrap=True):
            with ui.column(gap=4, width=ui.GROW()):
                ui.label(tr(state, "theme_mode"))
                ui.muted("Core Nexa Dark, Light, or automatic OS surface tracking.")
            cur_mode_idx = THEME_MODES.index(state.theme) if (state.preview_theme is None and state.theme in THEME_MODES) else -1
            with ui.row(gap=8, align=ui.Align.CENTER):
                for idx, m_lbl in enumerate(["Nexa Dark", "Nexa Light", "Auto (OS)"]):
                    active = idx == cur_mode_idx
                    with ui.id_scope(f"core_mode_{idx}"):
                        if ui.button(
                            m_lbl,
                            variant=ui.ButtonVariant.PRIMARY if active else ui.ButtonVariant.OUTLINE,
                            selected=active,
                        ):
                            _creator_live_preview = False
                            state.set_theme(THEME_MODES[idx])

        ui.separator()

        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=16, wrap=True):
            with ui.column(gap=4, width=ui.GROW()):
                ui.label(tr(state, "accent_color"))
                ui.muted("Used by core Dark/Light/OS themes and Pomodoro focus rings.")
            cur_acc_idx = ACCENT_KEYS.index(state.accent) if state.accent in ACCENT_KEYS else 0
            with ui.row(gap=8, wrap=True, align=ui.Align.CENTER):
                for idx, label in enumerate(ACCENT_LABELS):
                    active = idx == cur_acc_idx
                    with ui.id_scope(f"acc_btn_{label}"):
                        if ui.button(
                            label,
                            size=ui.ControlSize.SM,
                            variant=ui.ButtonVariant.PRIMARY if active else ui.ButtonVariant.OUTLINE,
                            selected=active,
                        ):
                            state.set_accent(ACCENT_KEYS[idx])

        ui.separator()

        ui.label("Curated Palette Presets")
        with ui.row(width=ui.FILL, gap=12, wrap=True):
            for preset in BUILTIN_PRESET_THEMES:
                _draw_theme_card(state, preset, is_custom=False)

        if state.custom_themes:
            ui.separator()
            ui.label(f"Your Custom Themes ({len(state.custom_themes)})")
            with ui.row(width=ui.FILL, gap=12, wrap=True):
                for custom_t in list(state.custom_themes):
                    _draw_theme_card(state, custom_t, is_custom=True)

    # --- 2) Interactive Theme Creator Studio ---
    with ui.card(width=ui.FILL, pad=24, gap=18):
        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=10, wrap=True):
            ui.icon(ui.Icon.PALETTE, size=20, color=ui.Color.ACCENT)
            with ui.column(gap=2, width=ui.GROW()):
                ui.heading("Theme Creator Studio", level=3)
                ui.muted("Craft your own dark or light theme, auto-harmonize from 2 colors, preview live, and export JSON.")
            new_live = ui.switch("Live Preview", _creator_live_preview)
            if new_live != _creator_live_preview:
                _creator_live_preview = new_live
                state.preview_theme = _creator_theme.normalized() if new_live else None

        ui.separator()

        with ui.row(width=ui.FILL, align=ui.Align.END, gap=12, wrap=True):
            with ui.column(gap=6, width=ui.GROW()):
                ui.label("Theme Name")
                new_tname = rtl_input(
                    "creator_theme_name",
                    _creator_theme.name,
                    placeholder="e.g. Kyoto Dusk, Solar Espresso...",
                    width=ui.FILL,
                )
                if new_tname != _creator_theme.name:
                    _creator_theme.name = new_tname
                    _sync_live_preview(state)

            with ui.column(gap=6):
                ui.label("Base Contrast")
                pol_idx = 1 if _creator_theme.mode == "light" else 0
                new_pol = ui.segmented("creator_polarity_seg", ["Dark Surface", "Light Surface"], pol_idx)
                if new_pol != pol_idx:
                    _creator_theme.mode = "light" if new_pol == 1 else "dark"
                    _sync_live_preview(state)

            if ui.button("Auto-Harmonize", icon=ui.Icon.REFRESH_CW, variant=ui.ButtonVariant.SECONDARY):
                _creator_theme = derive_theme_from_seed(
                    _creator_theme.name or "Custom Theme",
                    _creator_theme.bg,
                    _creator_theme.accent,
                    theme_id=_creator_theme.id,
                )
                _sync_live_preview(state)
                state.notify("Derived harmonious surfaces, borders & readable contrast from Background + Accent", ui.Tone.INFO)

            if ui.button("New Dark", variant=ui.ButtonVariant.OUTLINE):
                _creator_theme = derive_theme_from_seed("New Dark Theme", "#14161f", "#38bdf8")
                _sync_live_preview(state)

            if ui.button("New Light", variant=ui.ButtonVariant.OUTLINE):
                _creator_theme = derive_theme_from_seed("New Light Theme", "#f6f5f0", "#2563eb")
                _sync_live_preview(state)

        # Interactive 5-color swatch strip (supports locking swatches & shuffling ideas)
        strip_cols: list[ui.ColorLike] = [
            _creator_theme.bg,
            _creator_theme.surface,
            _creator_theme.surface_raised,
            _creator_theme.accent,
            _creator_theme.fg,
        ]
        if ui.palette_strip(
            "Draft Swatches (click to lock · shuffle for inspiration)",
            strip_cols,
            _creator_locked,
            seed=_creator_seed,
            height=30.0,
        ):
            _creator_seed = (_creator_seed + 1) & 0xFFFF
            _creator_theme.bg = str(strip_cols[0])
            _creator_theme.surface = str(strip_cols[1])
            _creator_theme.surface_raised = str(strip_cols[2])
            _creator_theme.accent = str(strip_cols[3])
            _creator_theme.fg = str(strip_cols[4])
            _sync_live_preview(state)

        ui.separator()

        ui.muted("SURFACES & BORDERS")
        with ui.row(width=ui.FILL, gap=14, wrap=True):
            _draw_token_picker(state, "cp_th_bg", "Background", "bg")
            _draw_token_picker(state, "cp_th_surf", "Card Surface", "surface")
            _draw_token_picker(state, "cp_th_raised", "Raised Control", "surface_raised")
            _draw_token_picker(state, "cp_th_muted", "Muted Surface", "surface_muted")
            _draw_token_picker(state, "cp_th_bdr", "Border & Divider", "border")

        ui.muted("TYPOGRAPHY")
        with ui.row(width=ui.FILL, gap=14, wrap=True):
            _draw_token_picker(state, "cp_th_fg", "Primary Text", "fg")
            _draw_token_picker(state, "cp_th_sec", "Secondary Text", "text_secondary")
            _draw_token_picker(state, "cp_th_tm", "Muted Text", "text_muted")

        ui.muted("ACCENT & SEMANTIC TONES")
        with ui.row(width=ui.FILL, gap=14, wrap=True):
            _draw_token_picker(state, "cp_th_acc", "Primary Accent", "accent")
            _draw_token_picker(state, "cp_th_ok", "Success", "success")
            _draw_token_picker(state, "cp_th_warn", "Warning", "warning")
            _draw_token_picker(state, "cp_th_err", "Danger", "danger")
            _draw_token_picker(state, "cp_th_info", "Info", "info")

        ui.separator()

        export_json_str = json.dumps(_creator_theme.to_export_dict(), indent=2, ensure_ascii=False)
        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=10, wrap=True):
            if ui.button("Save & Apply Theme", icon=ui.Icon.CHECK, variant=ui.ButtonVariant.PRIMARY):
                _creator_theme.id = slugify_theme_id(_creator_theme.name)
                saved = state.save_custom_theme(_creator_theme, activate=True)
                _creator_theme = CustomTheme.from_dict(saved.to_export_dict(), builtin=False)
                _creator_live_preview = False
                state.notify(f"Saved & applied '{saved.name}'", ui.Tone.SUCCESS)

            if ui.button("Save as New Copy", icon=ui.Icon.PLUS, variant=ui.ButtonVariant.SECONDARY):
                copy_name = f"{_creator_theme.name} ({len(state.custom_themes) + 1})"[:48]
                copy_t = CustomTheme.from_dict(
                    {**_creator_theme.to_export_dict(), "name": copy_name, "id": slugify_theme_id(copy_name)},
                    builtin=False,
                )
                saved = state.save_custom_theme(copy_t, activate=True)
                _creator_theme = CustomTheme.from_dict(saved.to_export_dict(), builtin=False)
                _creator_live_preview = False
                state.notify(f"Saved new theme '{saved.name}'", ui.Tone.SUCCESS)

            if _creator_live_preview:
                if ui.button("Stop Preview", variant=ui.ButtonVariant.GHOST):
                    _creator_live_preview = False
                    state.preview_theme = None

            ui.spacer()

            ui.copy_button("copy_theme_json_btn", export_json_str)

            if ui.button("Export .json", icon=ui.Icon.DOWNLOAD, variant=ui.ButtonVariant.OUTLINE):
                _theme_export_picker_open = True

            if ui.button(
                "Hide Import" if _show_theme_json_io else "Import JSON",
                icon=ui.Icon.UPLOAD,
                variant=ui.ButtonVariant.OUTLINE,
            ):
                _show_theme_json_io = not _show_theme_json_io

        if _theme_export_picker_open:
            slug = _creator_theme.id.split(":", 1)[-1] or "hibi-theme"
            default_out = str(Path.home() / f"{slug}.json")
            exp_res = ui.file_picker(
                "st_theme_export_dlg",
                default_out,
                title="Export Custom Hibi Theme (.json)",
                save=True,
                filter=".json",
            )
            if exp_res.confirmed:
                out_p = Path(exp_res.path).expanduser()
                out_p.write_text(export_json_str, encoding="utf-8")
                state.notify(f"Exported theme to {out_p}", ui.Tone.SUCCESS)
                _theme_export_picker_open = False
            elif not exp_res.open:
                _theme_export_picker_open = False

        if _show_theme_json_io:
            with ui.card(id="theme_json_import_box", width=ui.FILL, pad=16, gap=10):
                ui.muted("Paste a Hibi theme JSON object below, or browse for a .json theme file:")
                _theme_json_in = ui.textarea(
                    "theme_json_in_ta",
                    _theme_json_in,
                    placeholder='{"name": "My Theme", "mode": "dark", "bg": "#18181b", "accent": "#3b82f6", ...}',
                    height=96.0,
                    width=ui.FILL,
                )
                with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8):
                    if ui.button("Load .json File...", icon=ui.Icon.FOLDER_OPEN, variant=ui.ButtonVariant.OUTLINE):
                        _theme_import_picker_open = True
                    ui.spacer()
                    if ui.button("Import & Save Theme", icon=ui.Icon.CHECK, variant=ui.ButtonVariant.PRIMARY):
                        try:
                            parsed = json.loads(_theme_json_in)
                            if not isinstance(parsed, dict):
                                raise ValueError("Expected a JSON object")
                            imp = CustomTheme.from_dict(parsed, builtin=False)
                            saved = state.save_custom_theme(imp, activate=True)
                            _creator_theme = CustomTheme.from_dict(saved.to_export_dict(), builtin=False)
                            _creator_live_preview = False
                            _theme_json_in = ""
                            _show_theme_json_io = False
                            state.notify(f"Imported & applied '{saved.name}'", ui.Tone.SUCCESS)
                        except Exception as exc:
                            state.notify(f"Invalid theme JSON: {exc}", ui.Tone.DANGER)

                if _theme_import_picker_open:
                    imp_res = ui.file_picker(
                        "st_theme_import_dlg",
                        str(Path.home()),
                        title="Import Hibi Theme (.json)",
                        filter=".json",
                    )
                    if imp_res.confirmed:
                        try:
                            raw_txt = Path(imp_res.path).expanduser().read_text(encoding="utf-8")
                            parsed = json.loads(raw_txt)
                            if not isinstance(parsed, dict):
                                raise ValueError("Expected a JSON object")
                            imp = CustomTheme.from_dict(parsed, builtin=False)
                            saved = state.save_custom_theme(imp, activate=True)
                            _creator_theme = CustomTheme.from_dict(saved.to_export_dict(), builtin=False)
                            _creator_live_preview = False
                            _show_theme_json_io = False
                            state.notify(f"Imported & applied '{saved.name}'", ui.Tone.SUCCESS)
                        except Exception as exc:
                            state.notify(f"Could not import theme file: {exc}", ui.Tone.DANGER)
                        _theme_import_picker_open = False
                    elif not imp_res.open:
                        _theme_import_picker_open = False


def _draw_fonts_and_interface_tab(state: HibiState) -> None:
    global _ui_font_picker_open, _rtl_font_picker_open, _mono_font_picker_open

    families = discover_system_fonts()

    # Build UI font options
    ui_specs: list[str] = [""]
    ui_labels: list[str] = ["Nexa Default (Built-in Sans)"]
    for fam in families:
        spec = f"family:{fam.family}"
        tag = " · Bundled" if fam.source == "bundled" else (" · Mono" if fam.is_mono else "")
        ui_specs.append(spec)
        ui_labels.append(f"{fam.family}{tag}")
    if state.ui_font and state.ui_font not in ui_specs:
        ui_specs.append(state.ui_font)
        ui_labels.append(format_font_spec_label(state.ui_font))
    cur_ui_idx = ui_specs.index(state.ui_font) if state.ui_font in ui_specs else 0

    # Build Persian / RTL font options (Persian-native families first, then RTL-capable system fonts)
    rtl_capable = sorted(
        [f for f in families if f.supports_rtl],
        key=lambda f: (0 if f.is_persian_native else 1, 1 if f.is_mono else 0, f.family.lower()),
    )
    rtl_specs: list[str] = [""]
    rtl_labels: list[str] = [f"Auto-Detect System RTL ({locale_manager.rtl_font_name})"]
    for fam in rtl_capable:
        spec = f"family:{fam.family}"
        prefix = "[Persian] " if fam.is_persian_native else "[RTL] "
        mono_tag = " · Mono" if fam.is_mono else ""
        rtl_specs.append(spec)
        rtl_labels.append(f"{prefix}{fam.family}{mono_tag}")
    if state.rtl_font and state.rtl_font not in rtl_specs:
        rtl_specs.append(state.rtl_font)
        rtl_labels.append(format_font_spec_label(state.rtl_font))
    cur_rtl_idx = rtl_specs.index(state.rtl_font) if state.rtl_font in rtl_specs else 0

    # Build Monospace font options (monospace families listed first!)
    mono_sorted = sorted(families, key=lambda f: (0 if f.is_mono else 1, f.family.lower()))
    mono_specs: list[str] = [""]
    mono_labels: list[str] = ["Nexa Mono (Built-in Code)"]
    for fam in mono_sorted:
        spec = f"family:{fam.family}"
        prefix = "[Mono] " if fam.is_mono else ""
        mono_specs.append(spec)
        mono_labels.append(f"{prefix}{fam.family}")
    if state.mono_font and state.mono_font not in mono_specs:
        mono_specs.append(state.mono_font)
        mono_labels.append(format_font_spec_label(state.mono_font))
    cur_mono_idx = mono_specs.index(state.mono_font) if state.mono_font in mono_specs else 0

    fa = state.is_rtl
    # --- 1) System Font Selection & Custom Font Files ---
    with ui.card(width=ui.FILL, pad=24, gap=18):
        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=10, wrap=True):
            ui.icon(ui.Icon.TYPE, size=20, color=ui.Color.ACCENT)
            with ui.column(gap=2, width=ui.GROW()):
                ui.heading("فونت‌های سیستم و تایپوگرافی" if fa else "System Fonts & Typography Roles", level=3)
                ui.muted(
                    "انتخاب مستقل فونت فارسی، فونت انگلیسی/لاتین و فونت کدنویسی (یا بارگذاری فایل .ttf / .otf)."
                    if fa
                    else "Independently choose your Latin UI font, Persian / RTL font, and Monospace code font."
                )
            ui.badge(f"{len(families)} families · {len(rtl_capable)} RTL", tone=ui.Tone.INFO)
            if ui.button(
                "اسکن مجدد" if fa else "Rescan Fonts",
                icon=ui.Icon.REFRESH_CW,
                size=ui.ControlSize.SM,
                variant=ui.ButtonVariant.OUTLINE,
            ):
                refreshed = discover_system_fonts(force_refresh=True)
                state.notify(f"Discovered {len(refreshed)} scalable font families", ui.Tone.SUCCESS)

        ui.separator()

        # Interface Font (BODY + MEDIUM + DISPLAY)
        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=12, wrap=True):
            with ui.column(gap=4, width=ui.GROW()):
                ui.label("فونت رابط انگلیسی و لاتین" if fa else "Interface & Reading Font (English / Latin)")
                ui.muted(
                    "برای متون انگلیسی، تیترها و یادداشت‌های لاتین استفاده می‌شود."
                    if fa
                    else "Used for headings, navigation, tasks, cards, and Markdown prose."
                )
            new_ui_idx = ui.combobox(
                "st_ui_font_combo",
                ui_labels,
                cur_ui_idx,
                placeholder="Search system fonts...",
                width=290,
            )
            if new_ui_idx != cur_ui_idx and 0 <= new_ui_idx < len(ui_specs):
                state.set_ui_font(ui_specs[new_ui_idx])
            if ui.button("فایل .ttf/.otf" if fa else "Load .ttf/.otf", icon=ui.Icon.FOLDER_OPEN, variant=ui.ButtonVariant.OUTLINE):
                _ui_font_picker_open = True
            if state.ui_font:
                if ui.button("پیش‌فرض" if fa else "Reset", variant=ui.ButtonVariant.GHOST):
                    state.set_ui_font("")

        if _ui_font_picker_open:
            uf_res = ui.file_picker(
                "st_ui_font_file_dlg",
                str(Path.home()),
                title="Choose Interface Font (.ttf / .otf)",
                filter=".ttf,.otf",
            )
            if uf_res.confirmed:
                fp = Path(uf_res.path).expanduser()
                if fp.is_file():
                    state.set_ui_font(f"file:{fp}")
                    state.notify(f"Loaded interface font: {fp.name}", ui.Tone.SUCCESS)
                _ui_font_picker_open = False
            elif not uf_res.open:
                _ui_font_picker_open = False

        ui.separator()

        # Persian / RTL Font (فونت فارسی / راست‌به‌چپ)
        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=12, wrap=True):
            with ui.column(gap=4, width=ui.GROW()):
                ui.label("فونت فارسی و راست‌به‌چپ" if fa else "Persian / RTL Font · فونت فارسی")
                ui.muted(
                    "برای محیط فارسی، یادداشت‌ها و ورودی‌های متصل فارسی (مانند Vazirmatn، IRANSans، Sahel، Shabnam)."
                    if fa
                    else "Used across Persian (RTL) mode, mixed Persian notes/inputs, and HarfBuzz connected shaping (e.g. Vazirmatn, IRANSans, Sahel)."
                )
            new_rtl_idx = ui.combobox(
                "st_rtl_font_combo",
                rtl_labels,
                cur_rtl_idx,
                placeholder="Search Persian / RTL fonts...",
                width=290,
            )
            if new_rtl_idx != cur_rtl_idx and 0 <= new_rtl_idx < len(rtl_specs):
                state.set_rtl_font(rtl_specs[new_rtl_idx])
            with ui.id_scope("rtl_fp_scope"):
                if ui.button("فایل .ttf/.otf" if fa else "Load .ttf/.otf", icon=ui.Icon.FOLDER_OPEN, variant=ui.ButtonVariant.OUTLINE):
                    _rtl_font_picker_open = True
                if state.rtl_font:
                    if ui.button("پیش‌فرض" if fa else "Reset", variant=ui.ButtonVariant.GHOST):
                        state.set_rtl_font("")

        if _rtl_font_picker_open:
            rf_res = ui.file_picker(
                "st_rtl_font_file_dlg",
                str(Path.home()),
                title="Choose Persian / RTL Font (.ttf / .otf — e.g. Vazirmatn, IRANSans, Sahel)",
                filter=".ttf,.otf",
            )
            if rf_res.confirmed:
                fp = Path(rf_res.path).expanduser()
                if fp.is_file():
                    state.set_rtl_font(f"file:{fp}")
                    state.notify(f"Loaded Persian / RTL font: {fp.name}", ui.Tone.SUCCESS)
                _rtl_font_picker_open = False
            elif not rf_res.open:
                _rtl_font_picker_open = False

        ui.separator()

        # Monospace Font (MONO)
        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=12, wrap=True):
            with ui.column(gap=4, width=ui.GROW()):
                ui.label("فونت کدنویسی، دیف و تایمر" if fa else "Code, Diff & Timer Monospace Font")
                ui.muted(
                    "برای بلوک‌های کد مارک‌داون، تغییرات گیت و ساعت دیجیتال پومودورو استفاده می‌شود."
                    if fa
                    else "Used in Git diffs, blame, Markdown code blocks, and Pomodoro/Work digital clocks."
                )
            new_mono_idx = ui.combobox(
                "st_mono_font_combo",
                mono_labels,
                cur_mono_idx,
                placeholder="Search monospace fonts...",
                width=290,
            )
            if new_mono_idx != cur_mono_idx and 0 <= new_mono_idx < len(mono_specs):
                state.set_mono_font(mono_specs[new_mono_idx])
            with ui.id_scope("mono_fp_scope"):
                if ui.button("فایل .ttf/.otf" if fa else "Load .ttf/.otf", icon=ui.Icon.FOLDER_OPEN, variant=ui.ButtonVariant.OUTLINE):
                    _mono_font_picker_open = True
                if state.mono_font:
                    if ui.button("پیش‌فرض" if fa else "Reset", variant=ui.ButtonVariant.GHOST):
                        state.set_mono_font("")

        if _mono_font_picker_open:
            mf_res = ui.file_picker(
                "st_mono_font_file_dlg",
                str(Path.home()),
                title="Choose Monospace Font (.ttf / .otf)",
                filter=".ttf,.otf",
            )
            if mf_res.confirmed:
                fp = Path(mf_res.path).expanduser()
                if fp.is_file():
                    state.set_mono_font(f"file:{fp}")
                    state.notify(f"Loaded monospace font: {fp.name}", ui.Tone.SUCCESS)
                _mono_font_picker_open = False
            elif not mf_res.open:
                _mono_font_picker_open = False

        ui.separator()

        # Live Typography Specimen Card
        rtl_preview_font = locale_manager.rtl_font_for_ctx()
        with ui.card(id="font_live_specimen_card", width=ui.FILL, pad=16, gap=8):
            with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8, wrap=True):
                ui.muted("LIVE SPECIMEN PREVIEW")
                ui.spacer()
                ui.badge(f"UI: {format_font_spec_label(state.ui_font, default_label='Nexa Sans')}", tone=ui.Tone.NEUTRAL)
                ui.badge(f"Persian: {locale_manager.active_rtl_label(state.rtl_font)}", tone=ui.Tone.ACCENT if state.rtl_font else ui.Tone.NEUTRAL)
                ui.badge(f"Mono: {format_font_spec_label(state.mono_font, default_label='Nexa Mono')}", tone=ui.Tone.NEUTRAL)
            ui.heading("Hibi — 日々 · Craft calm momentum every single day.", level=3)
            ui.text("The quick brown fox jumps over 0123456789 · 日本語と英語の調和")
            ui.text(
                "نمونه فونت فارسی · برنامه‌ریزی روزانه، تمرکز عمیق و یادداشت‌نویسی — ۰۱۲۳۴۵۶۷۸۹",
                font=rtl_preview_font,
                direction=ui.TextDirection.RTL,
                width=ui.FILL,
            )
            ui.text(
                "def focus_block(task_id: str, minutes: int = 25) -> str:  return f'{task_id} -> 00:{minutes:02d}:00'",
                font=ui.FontRole.MONO,
                size=12.5,
            )

    # --- 2) Scale, Geometry, Density & Motion ---
    with ui.card(width=ui.FILL, pad=24, gap=18):
        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=10):
            ui.icon(ui.Icon.SLIDERS_HORIZONTAL, size=20, color=ui.Color.ACCENT)
            with ui.column(gap=2, width=ui.GROW()):
                ui.heading("Scale, Geometry, Density & Motion", level=3)
                ui.muted("Tune text sizing, corner roundness, control spacing, sidebar width, and animation speed.")
            if ui.button("Reset All Appearance", icon=ui.Icon.ROTATE_CCW, size=ui.ControlSize.SM, variant=ui.ButtonVariant.OUTLINE):
                state.reset_appearance_defaults()
                state.notify("Restored default theme, fonts, scale, geometry & motion", ui.Tone.INFO)

        ui.separator()

        # UI & Font Scale (Ctrl + / Ctrl - / Ctrl 0)
        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=12, wrap=True):
            with ui.column(gap=4, width=ui.GROW()):
                ui.label("UI & Font Scale  (Ctrl + / Ctrl - / Ctrl 0)")
                ui.muted("Scales fonts, buttons, inputs, radii, and sidebar across every tab (0.80x – 1.60x).")
            with ui.id_scope("ui_scale_step_btns"):
                if ui.icon_button(ui.Icon.MINUS, tooltip="Zoom out (Ctrl+-)"):
                    state.step_ui_scale(-0.05)
                if ui.icon_button(ui.Icon.PLUS, tooltip="Zoom in (Ctrl+=)"):
                    state.step_ui_scale(0.05)
            for preset_sc in (0.9, 1.0, 1.15, 1.25):
                active_sc = abs(state.font_scale - preset_sc) < 0.01
                with ui.id_scope(f"sc_chip_{preset_sc}"):
                    if ui.chip(f"{preset_sc:.2f}x", active_sc) and not active_sc:
                        state.set_ui_scale(preset_sc, toast=True)
            scale = ui.slider(
                "UI Scale",
                state.font_scale,
                0.8,
                1.6,
                step=0.05,
                show_value=True,
                format="%.2fx",
                width=195,
            )
            if abs(scale - state.font_scale) > 0.001:
                state.set_ui_scale(scale, toast=False)

        ui.separator()

        # Markdown Language Server (LSP)
        ext_lsp = get_external_markdown_lsp()
        detected_ext = ext_lsp.detect_server(state.markdown_lsp_cmd)
        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=14, wrap=True):
            with ui.column(gap=4, width=ui.GROW()):
                ui.label("Markdown Language Server (LSP)")
                ui.muted(
                    "Live diagnostics, [[wiki-link]] & #heading completions, hover previews, formatting, and optional stdio server bridge."
                )
            ui.badge(
                f"Built-in + {detected_ext[0]}" if detected_ext else "Built-in MD-LSP Active",
                tone=ui.Tone.SUCCESS if state.markdown_lsp_enabled else ui.Tone.NEUTRAL,
            )
            lsp_on = ui.switch("Enable LSP", state.markdown_lsp_enabled)
            if lsp_on != state.markdown_lsp_enabled:
                state.set_markdown_lsp_enabled(lsp_on)
            new_lsp_cmd = rtl_input(
                "st_md_lsp_cmd",
                state.markdown_lsp_cmd,
                placeholder="External stdio cmd (e.g. marksman server)",
                width=245,
            )
            if new_lsp_cmd != state.markdown_lsp_cmd:
                state.set_markdown_lsp_cmd(new_lsp_cmd)

        ui.separator()

        # Corner Radius
        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=16, wrap=True):
            with ui.column(gap=4, width=ui.GROW()):
                ui.label("Corner Radius Style")
                ui.muted("Controls button, input, card, and modal corner curvature.")
            rad_keys = [k for k, _ in RADIUS_LABELS]
            rad_titles = [lbl for _, lbl in RADIUS_LABELS]
            cur_rad_idx = rad_keys.index(state.corner_radius) if state.corner_radius in rad_keys else 2
            new_rad_idx = ui.segmented("st_corner_radius_seg", rad_titles, cur_rad_idx)
            if new_rad_idx != cur_rad_idx and 0 <= new_rad_idx < len(rad_keys):
                state.set_corner_radius(rad_keys[new_rad_idx])

        ui.separator()

        # Control Density
        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=16, wrap=True):
            with ui.column(gap=4, width=ui.GROW()):
                ui.label("Control Density")
                ui.muted("Adjusts button, input, and toolbar row heights.")
            den_keys = [k for k, _ in DENSITY_LABELS]
            den_titles = [lbl for _, lbl in DENSITY_LABELS]
            cur_den_idx = den_keys.index(state.ui_density) if state.ui_density in den_keys else 1
            new_den_idx = ui.segmented("st_ui_density_seg", den_titles, cur_den_idx)
            if new_den_idx != cur_den_idx and 0 <= new_den_idx < len(den_keys):
                state.set_ui_density(den_keys[new_den_idx])

        ui.separator()

        # Motion Speed & Sidebar Width
        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=16, wrap=True):
            with ui.column(gap=4, width=ui.GROW()):
                ui.label("Animation & Spring Motion")
                ui.muted("Set to 0.0x for instant reduced-motion transitions or 1.0x for smooth springs.")
            new_motion = ui.slider(
                "Motion",
                state.ui_motion,
                0.0,
                1.5,
                step=0.1,
                show_value=True,
                format="%.1fx",
                width=230,
            )
            if abs(new_motion - state.ui_motion) > 0.01:
                state.set_ui_motion(new_motion)

        ui.separator()

        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=16, wrap=True):
            with ui.column(gap=4, width=ui.GROW()):
                ui.label("Navigation Sidebar Width")
                ui.muted("Resize left/right workspace navigation rail (200px – 310px).")
            new_sb_w = ui.slider(
                "Sidebar Width",
                float(state.sidebar_width),
                200.0,
                310.0,
                step=2.0,
                show_value=True,
                format="%.0f px",
                width=230,
            )
            if int(round(new_sb_w)) != state.sidebar_width:
                state.set_sidebar_width(int(round(new_sb_w)))


def draw_settings(state: HibiState) -> None:
    global _settings_tab, _new_tag_name, _backup_picker_open
    global _proj_name_buf, _proj_host_idx, _proj_slug_buf, _loaded_proj_id

    if state.settings_tab_request >= 0:
        _settings_tab = max(0, min(4, int(state.settings_tab_request)))
        state.settings_tab_request = -1

    proj = state.active_project
    if proj and proj["id"] != _loaded_proj_id:
        _loaded_proj_id = proj["id"]
        _proj_name_buf = proj["name"]
        _proj_host_idx, _proj_slug_buf = split_git_url(proj.get("github_url", ""))

    tab_labels = (
        ["عمومی و زبان", "پوسته‌ها و سازنده", "فونت و رابط", "پروژه و برچسب‌ها", "ذخیره‌سازی و پشتیبان"]
        if state.is_rtl
        else ["General & Focus", "Themes & Creator", "Fonts & Interface", "Project & Tags", "Storage & Backup"]
    )

    with ui.scroll("settings_scroll", width=ui.FILL, height=ui.FILL):
        with ui.column(width=ui.FILL, align=ui.Align.CENTER, pad=32, gap=24):
            with ui.column(width=ui.FILL, max_width=900, gap=24):
                with ui.column(width=ui.FILL, gap=6):
                    ui.heading(tr(state, "settings_title"), level=1)
                    ui.muted(tr(state, "settings_subtitle"))

                _settings_tab = ui.tabs("settings_category_tabs", tab_labels, _settings_tab)

                # --- TAB 0: General, Language & Focus Heatmap ---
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
                                f"Persian / RTL: {locale_manager.active_rtl_label(state.rtl_font)}",
                                tone=ui.Tone.ACCENT if state.rtl_font else ui.Tone.INFO,
                            )
                            ui.badge(
                                "HarfBuzz Shaping Ready" if locale_manager.shaping_supported else "Fallback Shaping",
                                tone=ui.Tone.SUCCESS if locale_manager.shaping_supported else ui.Tone.WARNING,
                            )
                            if ui.button(
                                "Choose Persian Font",
                                icon=ui.Icon.TYPE,
                                size=ui.ControlSize.SM,
                                variant=ui.ButtonVariant.OUTLINE,
                            ):
                                _settings_tab = 2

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

                # --- TAB 1: Themes & Creator ---
                elif _settings_tab == 1:
                    _draw_themes_and_creator_tab(state)

                # --- TAB 2: System Fonts & Interface ---
                elif _settings_tab == 2:
                    _draw_fonts_and_interface_tab(state)

                # --- TAB 3: Project & Tags ---
                elif _settings_tab == 3:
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

                # --- TAB 4: Storage & Backup ---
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
