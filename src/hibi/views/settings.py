from __future__ import annotations

from pathlib import Path
import nexa as ui

from hibi.models import create_default_data
from hibi.state import ACCENT_MAP, HibiState


def draw_settings(state: HibiState) -> None:
    s = state.data.settings

    with ui.column(gap=16, pad=20):
        ui.text("Settings", size=22)
        ui.text("Customize appearance, Pomodoro intervals, and local data.")

        with ui.card(pad=16):
            with ui.column(gap=12):
                ui.text("Appearance", size=16)
                with ui.row(gap=16, align=ui.Align.CENTER):
                    ui.text("Theme Mode", width=140)
                    themes = ["dark", "light", "system"]
                    idx = themes.index(s.theme) if s.theme in themes else 0
                    new_idx = ui.select("settings_theme", ["Dark", "Light", "System"], idx)
                    if new_idx != idx:
                        s.theme = themes[new_idx]
                        state.save()
                        state.notify(f"Theme set to {s.theme}")

                with ui.row(gap=16, align=ui.Align.CENTER):
                    ui.text("Accent Color", width=140)
                    accents = list(ACCENT_MAP.keys())
                    a_idx = accents.index(s.accent) if s.accent in accents else 0
                    new_a_idx = ui.select("settings_accent", [a.capitalize() for a in accents], a_idx)
                    if new_a_idx != a_idx:
                        s.accent = accents[new_a_idx]
                        state.save()
                        state.notify(f"Accent set to {s.accent}")

        with ui.card(pad=16):
            with ui.column(gap=12):
                ui.text("Pomodoro Timer", size=16)
                with ui.row(gap=12, align=ui.Align.CENTER):
                    ui.text("Focus (min)", width=140)
                    f_str = ui.input("set_focus_min", str(s.focus_minutes), width=80)
                    if ui.changed() and f_str.isdigit() and int(f_str) > 0:
                        s.focus_minutes = int(f_str)
                        state.save()

                with ui.row(gap=12, align=ui.Align.CENTER):
                    ui.text("Short Break (min)", width=140)
                    sb_str = ui.input("set_sb_min", str(s.short_break_minutes), width=80)
                    if ui.changed() and sb_str.isdigit() and int(sb_str) > 0:
                        s.short_break_minutes = int(sb_str)
                        state.save()

                with ui.row(gap=12, align=ui.Align.CENTER):
                    ui.text("Long Break (min)", width=140)
                    lb_str = ui.input("set_lb_min", str(s.long_break_minutes), width=80)
                    if ui.changed() and lb_str.isdigit() and int(lb_str) > 0:
                        s.long_break_minutes = int(lb_str)
                        state.save()

                with ui.row(gap=12, align=ui.Align.CENTER):
                    ui.text("Long Break Interval", width=140)
                    iv_str = ui.input("set_interval", str(s.long_break_interval), width=80)
                    if ui.changed() and iv_str.isdigit() and int(iv_str) > 0:
                        s.long_break_interval = int(iv_str)
                        state.save()

        with ui.card(pad=16):
            with ui.column(gap=12):
                ui.text("Notifications & Data", size=16)
                s.notifications_enabled = ui.switch("Enable session notifications", s.notifications_enabled)
                if ui.changed():
                    state.save()

                ui.text(f"Data file: {state.storage.path}", size=12)
                with ui.row(gap=10):
                    if ui.button("Export Backup JSON", ):
                        export_path = Path.home() / "hibi_backup.json"
                        state.storage.export_json(export_path, state.data)
                        state.notify(f"Exported to {export_path}")
                    if ui.button("Reset to Sample Data"):
                        state.data = create_default_data()
                        state.save()
                        state.notify("Reset to sample data")
