from __future__ import annotations

from pathlib import Path
import struct
import weakref
from typing import Any, Optional, Union

import nexa as ui
from nexa import fonts
from nexa._context_var import get_current_ui


EN_MONTHS = [
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
]
EN_MONTHS_SHORT = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
EN_WEEKDAYS = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"]
EN_WEEKDAYS_SHORT = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]
EN_WEEKDAYS_MIN = ["Su", "Mo", "Tu", "We", "Th", "Fr", "Sa"]

FA_MONTHS = [
    "ژانویه", "فوریه", "مارس", "آوریل", "مه", "ژوئن",
    "ژوئیه", "اوت", "سپتامبر", "اکتبر", "نوامبر", "دسامبر",
]
FA_MONTHS_SHORT = ["ژان", "فور", "مار", "آور", "مه", "ژوئن", "ژوئی", "اوت", "سپت", "اکت", "نوا", "دسا"]
FA_WEEKDAYS = ["یکشنبه", "دوشنبه", "سه‌شنبه", "چهارشنبه", "پنجشنبه", "جمعه", "شنبه"]
FA_WEEKDAYS_SHORT = ["یکش", "دوش", "سه‌ش", "چهار", "پنج", "جمعه", "شنبه"]
FA_WEEKDAYS_MIN = ["ی", "د", "س", "چ", "پ", "ج", "ش"]


PREFERRED_RTL_FAMILIES: tuple[str, ...] = (
    "Vazirmatn",
    "Vazir",
    "Sahel",
    "IRANSans",
    "Shabnam",
    "Noto Sans Arabic",
    "Noto Naskh Arabic",
    "Tahoma",
    "SF Arabic",
    "Arial",
    "DejaVu Sans",
)


GIT_LINK_PREFIXES: list[str] = [
    "https://github.com/",
    "https://gitlab.com/",
    "https://codeberg.org/",
    "https://bitbucket.org/",
]


def split_git_url(url: str) -> tuple[int, str]:
    """Split a full git URL into (prefix_index, slug) for prefixed input fields."""
    raw = (url or "").strip()
    if not raw:
        return 0, ""
    for idx, pfx in enumerate(GIT_LINK_PREFIXES):
        if raw.lower().startswith(pfx):
            return idx, raw[len(pfx):].strip("/")
    if raw.startswith("git@github.com:"):
        slug = raw[len("git@github.com:"):].removesuffix(".git")
        return 0, slug
    return 0, raw


def join_git_url(prefix_idx: int, slug: str) -> str:
    """Combine selected prefix and slug cleanly without duplicating prefixes."""
    clean = (slug or "").strip()
    if not clean:
        return ""
    for pfx in GIT_LINK_PREFIXES:
        if clean.lower().startswith(pfx):
            return clean
    if clean.startswith(("http://", "https://", "git@")):
        return clean
    pfx = GIT_LINK_PREFIXES[prefix_idx] if 0 <= prefix_idx < len(GIT_LINK_PREFIXES) else GIT_LINK_PREFIXES[0]
    return f"{pfx}{clean.lstrip('/')}"


def has_rtl_chars(text: str) -> bool:
    for ch in text:
        cp = ord(ch)
        if (0x0590 <= cp <= 0x08FF) or (0xFB50 <= cp <= 0xFDFF) or (0xFE70 <= cp <= 0xFEFF):
            return True
    return False


STRINGS: dict[str, dict[str, str]] = {
    "en": {
        "app_title": "Hibi — 日々",
        "app_subtitle": "Personal Project, Knowledge & Git Workspace",
        "nav_dashboard": "Dashboard",
        "nav_pomodoro": "Pomodoro",
        "nav_tasks": "Work & Milestones",
        "nav_git": "Git Workbench",
        "nav_notes": "Notes Studio",
        "nav_settings": "Settings",
        "nav_workspace": "Daily Workspace",
        "pomo_timer": "Timer",
        "pomo_profile": "Focus Profile",
        "pomo_pick_task": "Pick a task to focus on",
        "pomo_search_task": "Search tasks...",
        "pomo_new_task": "New task",
        "pomo_add_task": "Create",
        "pomo_start": "Start",
        "pomo_settings": "Timer Settings",
        "pomo_short_break": "Short Chill",
        "pomo_long_break": "Long Chill",
        "pomo_per_cycle": "Pomodoros per Cycle",
        "pomo_cancel_work": "Abandon Pomodoro",
        "pomo_skip_break": "Chill's enough, back to work",
        "pomo_ring_work_title": "Pomodoro Complete!",
        "pomo_ring_work_hint": "Credited to your focus log. Confirm to start your chill break.",
        "pomo_ring_work_hint_nobreak": "Credited to your focus log. You rang through the whole break!",
        "pomo_ring_break_title": "Chill Complete",
        "pomo_ring_break_hint": "Ready for another round?",
        "pomo_confirm_work": "Confirm, start chill",
        "pomo_confirm_work_nobreak": "Confirm, back to work",
        "pomo_continue_work": "Start next Pomodoro",
        "pomo_confirm_break": "Done for now",
        "pomo_blackhole": "Blackhole ∞",
        "pomo_blackhole_hint": "Open-ended deep focus · counts up until you stop & credit",
        "pomo_stop_credit": "Stop & Credit Focus",
        "pomo_discard": "Discard",
        "pomo_focused_hours": "Hours of Focused Work",
        "pomo_daily_focus": "Daily Focus Time",
        "pomo_fast_test": "3s Demo",
        "git_changes": "Changes & Branches",
        "commit_log": "Commit Log",
        "blame_console": "Blame & Console",
        "reflog_worktrees": "Reflog & Worktrees",
        "work_time": "Work Time",
        "start_work": "Start Work Time",
        "pause": "Pause",
        "resume": "Resume",
        "stop_and_log": "Stop & Log",
        "work_logged": "Work time logged",
        "active": "ACTIVE",
        "idle": "IDLE",
        "project_work": "Project Work",
        "switch_project": "Switch Project",
        "command_palette": "Command Palette",
        "refresh_git": "Refresh Git",
        "git_link": "Git Link",
        "save_link": "Save Link",
        "open_link": "Open",
        "edit_link": "Edit Git Link",
        "total_commits": "Total Commits",
        "contributors": "Contributors",
        "tasks_done": "Tasks & Milestones",
        "project_work_time": "Project Work Time",
        "local_work_hours": "Local Work Hours",
        "commit_heatmap": "Commit Calendar Heatmap (52 Weeks)",
        "work_heatmap": "Local Work Hours Heatmap",
        "all_projects": "All Projects",
        "this_project": "This Project",
        "heatmap_color": "Heatmap Color",
        "calendar_view": "Activity & Heatmaps",
        "month_schedule": "Month Schedule",
        "compact_calendar": "Heatmaps & Calendar",
        "selected_day": "Selected Date",
        "log_hours": "Log Work Hours",
        "performance_analysis": "Performance Analysis",
        "polygon_ranking": "Polygon Ranking Star",
        "activity_charts": "Work & Commit Trends",
        "overall_rank": "Overall Rank",
        "recent_commits": "Recent Commits",
        "top_contributors": "Top Contributors",
        "todo_milestones": "Todo & Milestones",
        "kanban_board": "Kanban Board",
        "gantt_chart": "Gantt Timeline",
        "task_calendar": "Calendar",
        "add_task": "Add Task",
        "add_milestone": "Add Milestone",
        "close_composer": "Close Composer",
        "new_task_placeholder": "Add a task or milestone...",
        "todo_item": "Todo",
        "todos_only": "Todos",
        "milestone": "Milestone",
        "milestone_label": "Milestone Label",
        "milestones_only": "Milestones",
        "all": "All",
        "pending": "Pending",
        "completed": "Completed",
        "tags": "Tags",
        "select_tags": "Select tags...",
        "due_date": "Due Date",
        "start_date": "Start Date",
        "connected_progress": "Connected Milestone Progress",
        "synced_from_md": "Synced from Markdown checklist",
        "manual_progress": "Milestone progress",
        "notes_title": "Markdown Notes Studio",
        "notes_subtitle": "Structured folders, multi-tag filtering, formatting toolbar, live GFM preview, and file sync.",
        "new_note": "New Note",
        "save_note": "Save",
        "export_md": "Export .md",
        "import_md": "Import .md",
        "editor": "Editor",
        "split": "Split",
        "reader": "Reader",
        "settings_title": "Workspace Settings",
        "settings_subtitle": "Appearance, Persian RTL language, custom local work-hours heatmap color, tags, and backups.",
        "language": "Language & Layout Direction",
        "theme_mode": "Theme Mode",
        "accent_color": "Accent Palette",
        "daily_goal": "Daily Work Goal (hrs)",
        "add_project": "Add Project / Git Repository",
        "your_projects": "Your Projects",
        "personal_workspace": "Personal Workspace",
        "personal_workspace_desc": "Your own calm space for tasks, notes & focus — no Git repository needed.",
        "browse": "Browse",
        "add_and_open": "Add & Open",
        "open": "Open",
    },
    "fa": {
        "app_title": "هیبی — 日々",
        "app_subtitle": "فضای کاری شخصی پروژه، یادداشت و گیت",
        "nav_dashboard": "داشبورد",
        "nav_pomodoro": "پومودورو",
        "nav_tasks": "کارها و نقاط عطف",
        "nav_git": "میزکار گیت",
        "nav_notes": "استودیو یادداشت",
        "nav_settings": "تنظیمات",
        "nav_workspace": "فضای روزانه",
        "pomo_timer": "تایمر",
        "pomo_profile": "پروفایل",
        "pomo_pick_task": "یه تسک انتخاب کن",
        "pomo_search_task": "بگرد...",
        "pomo_new_task": "تسک جدید",
        "pomo_add_task": "اضافه کن",
        "pomo_start": "شروع",
        "pomo_settings": "تنظیم تایمرها",
        "pomo_short_break": "چیل کوتاه",
        "pomo_long_break": "چیل حسابی",
        "pomo_per_cycle": "پومودورو تا چیل حسابی",
        "pomo_cancel_work": "بی‌خیالش، کنسل",
        "pomo_skip_break": "چیل بسه، بریم پای کار",
        "pomo_ring_work_title": "پومودورو تموم شد!",
        "pomo_ring_work_hint": "حساب شد و رفت تو کارنامه‌ات. بزن تایید تا چیلت شروع شه",
        "pomo_ring_work_hint_nobreak": "حساب شد و رفت تو کارنامه‌ات. انقد طول کشید که چیلتم همین‌جا خوردی",
        "pomo_ring_break_title": "چیل تموم شد",
        "pomo_ring_break_hint": "پایه‌ای بریم یکی دیگه؟",
        "pomo_confirm_work": "تایید، بریم چیل",
        "pomo_confirm_work_nobreak": "تایید، بریم سر کار",
        "pomo_continue_work": "شروع پومودورو بعدی",
        "pomo_confirm_break": "فعلاً بسمه",
        "pomo_blackhole": "سیاه‌چاله ∞",
        "pomo_blackhole_hint": "تمرکز باز بدون سقف زمانی · تا لحظه توقف ثبت می‌شود",
        "pomo_stop_credit": "توقف و ثبت زمان",
        "pomo_discard": "بی‌خیال",
        "pomo_focused_hours": "ساعت کار متمرکز",
        "pomo_daily_focus": "تایم تمرکز روزانه",
        "pomo_fast_test": "۳ ثانیه (تست)",
        "git_changes": "تغییرات و شاخه‌ها",
        "commit_log": "لاگ کامیت‌ها",
        "blame_console": "Blame و کنسول",
        "reflog_worktrees": "ری‌فلاگ و ورک‌تری‌ها",
        "work_time": "زمان کار",
        "start_work": "شروع زمان کار",
        "pause": "توقف موقت",
        "resume": "ادامه",
        "stop_and_log": "پایان و ثبت",
        "work_logged": "زمان کار ثبت شد",
        "active": "فعال",
        "idle": "آماده",
        "project_work": "کار روی پروژه",
        "switch_project": "تغییر پروژه",
        "command_palette": "پالت فرمان",
        "refresh_git": "بروزرسانی گیت",
        "git_link": "لینک گیت",
        "save_link": "ذخیره لینک",
        "open_link": "باز کردن",
        "edit_link": "ویرایش لینک گیت",
        "total_commits": "کل کامیت‌ها",
        "contributors": "مشارکت‌کنندگان",
        "tasks_done": "کارها و نقاط عطف",
        "project_work_time": "زمان کار پروژه",
        "local_work_hours": "ساعات کاری محلی",
        "commit_heatmap": "نقشه حرارتی تقویم کامیت‌ها (۵۲ هفته)",
        "work_heatmap": "نقشه حرارتی ساعات کاری محلی",
        "all_projects": "همه پروژه‌ها",
        "this_project": "همین پروژه",
        "heatmap_color": "رنگ دلخواه نقشه",
        "calendar_view": "تقویم و نقشه‌های فعالیت",
        "month_schedule": "تقویم ماهانه",
        "compact_calendar": "نقشه‌ها و تقویم",
        "selected_day": "تاریخ انتخاب‌شده",
        "log_hours": "ثبت ساعت کاری",
        "performance_analysis": "تحلیل عملکرد",
        "polygon_ranking": "ستاره رتبه‌بندی چندضلعی",
        "activity_charts": "نمودار روند کار و کامیت",
        "overall_rank": "رتبه کل",
        "recent_commits": "آخرین کامیت‌ها",
        "top_contributors": "برترین مشارکت‌کنندگان",
        "todo_milestones": "لیست کارها و نقاط عطف",
        "kanban_board": "تخته کانبان",
        "gantt_chart": "نمودار گانت",
        "task_calendar": "تقویم",
        "add_task": "افزودن کار",
        "add_milestone": "افزودن نقطه عطف",
        "close_composer": "بستن فرم",
        "new_task_placeholder": "عنوان کار یا نقطه عطف جدید...",
        "todo_item": "کار",
        "todos_only": "کارها",
        "milestone": "نقطه عطف",
        "milestone_label": "برچسب نقطه عطف",
        "milestones_only": "نقاط عطف",
        "all": "همه",
        "pending": "در جریان",
        "completed": "تکمیل‌شده",
        "tags": "برچسب‌ها",
        "select_tags": "انتخاب برچسب‌ها...",
        "due_date": "سررسید",
        "start_date": "تاریخ شروع",
        "connected_progress": "پیشرفت متصل نقطه عطف",
        "synced_from_md": "متصل به چک‌لیست مارک‌داون",
        "manual_progress": "درصد پیشرفت نقطه عطف",
        "notes_title": "استودیو یادداشت مارک‌داون",
        "notes_subtitle": "پوشه‌بندی منظم، برچسب‌های چندانتخابی، نوار ابزار قالب‌بندی، پیش‌نمایش زنده و ذخیره فایل.",
        "new_note": "یادداشت جدید",
        "save_note": "ذخیره",
        "export_md": "خروجی .md",
        "import_md": "ورود .md",
        "editor": "ویرایشگر",
        "split": "دوقسمتی",
        "reader": "مطالعه",
        "settings_title": "تنظیمات فضای کاری",
        "settings_subtitle": "ظاهر، پشتیبانی فارسی راست‌به‌چپ (RTL)، رنگ سفارشی نقشه ساعات کاری، برچسب‌ها و پشتیبان‌گیری.",
        "language": "زبان و جهت چیدمان",
        "theme_mode": "حالت پوسته",
        "accent_color": "رنگ اصلی",
        "daily_goal": "هدف کاری روزانه (ساعت)",
        "add_project": "افزودن پروژه / مخزن گیت",
        "your_projects": "پروژه‌های شما",
        "personal_workspace": "ورک‌اسپیس شخصی",
        "personal_workspace_desc": "فضای خودت برای تسک‌ها، یادداشت‌ها و تمرکز — بدون نیاز به مخزن گیت.",
        "browse": "انتخاب پوشه",
        "add_and_open": "افزودن و ورود",
        "open": "ورود",
    },
}


def tr(lang_or_state: Any, key: str, default: str = "") -> str:
    lang = getattr(lang_or_state, "language", lang_or_state)
    lang_code = "fa" if lang == "fa" else "en"
    table = STRINGS.get(lang_code, STRINGS["en"])
    if key in table:
        return table[key]
    return STRINGS["en"].get(key, default or key)


class LocaleFontManager:
    """Initializes JP/RTL fallback fonts, caches font discovery, and hot-swaps UI/Persian/Mono system fonts."""

    def __init__(self) -> None:
        self._applied_lang: "weakref.WeakKeyDictionary[ui.UI, str]" = weakref.WeakKeyDictionary()
        self._applied_fonts: "weakref.WeakKeyDictionary[ui.UI, tuple[str, str, str, str]]" = weakref.WeakKeyDictionary()
        self._ctx_meta: "weakref.WeakKeyDictionary[ui.UI, dict[str, Any]]" = weakref.WeakKeyDictionary()
        self._rtl_font_checked: bool = False
        self._rtl_font_path: Any = None
        self._shaping_supported: bool = False
        self._jp_font_loaded: bool = False

    def _ensure_font_info(self) -> None:
        if not self._rtl_font_checked:
            self._rtl_font_checked = True
            self._rtl_font_path = fonts.find_rtl_font(*PREFERRED_RTL_FAMILIES) or fonts.find_rtl_font()
            self._shaping_supported = bool(fonts.supports_text_shaping())

    @property
    def rtl_font_name(self) -> str:
        self._ensure_font_info()
        return self._rtl_font_path.name if self._rtl_font_path is not None else "System default"

    def active_rtl_label(self, rtl_spec: str = "") -> str:
        clean = (rtl_spec or "").strip()
        if clean:
            from .customization import format_font_spec_label
            return format_font_spec_label(clean, default_label=self.rtl_font_name)
        return f"Auto ({self.rtl_font_name})"

    @property
    def jp_font_path(self) -> Path:
        return Path(__file__).parent / "assets" / "NotoSansJP.ttf"

    @property
    def jp_font_loaded(self) -> bool:
        return self._jp_font_loaded

    @property
    def shaping_supported(self) -> bool:
        self._ensure_font_info()
        return self._shaping_supported

    def rtl_font_for_ctx(self, ctx: Optional[ui.UI] = None) -> Union[ui.FontRole, int]:
        target = ctx if ctx is not None else get_current_ui()
        meta = self._ctx_meta.get(target)
        if meta is not None:
            return meta.get("active_rtl_fid", ui.FontRole.BODY)
        return ui.FontRole.BODY

    def _load_cached_combo(
        self,
        ctx: ui.UI,
        meta: dict[str, Any],
        path_str: str,
        fallbacks: tuple[int, ...],
    ) -> Optional[int]:
        cache: dict[tuple[str, tuple[int, ...]], int] = meta["loaded_combos"]
        key = (path_str, fallbacks)
        if key in cache:
            return cache[key]
        try:
            fid = ctx.font_load_file(path_str)
            if fid < 0:
                return None
            seen_fb: set[int] = {fid}
            for fb_fid in fallbacks:
                if fb_fid >= 0 and fb_fid not in seen_fb:
                    seen_fb.add(fb_fid)
                    ctx.font_add_fallback(fid, fb_fid)
            cache[key] = fid
            return fid
        except Exception:
            return None

    def sync(
        self,
        ctx: ui.UI,
        language: str,
        *,
        ui_font: str = "",
        mono_font: str = "",
        rtl_font: str = "",
    ) -> None:
        if not ctx.raw_handle:
            return
        self._ensure_font_info()
        meta = self._ctx_meta.get(ctx)
        if meta is None:
            jp_fid: Optional[int] = None
            auto_rtl_fid: Optional[int] = None
            defaults = (16, 17, 18, 19)
            # Bundled static TrueType font, OFL licensed. Covers kana, kanji,
            # and the 日々 wordmark without relying on fontconfig or downloads.
            jp = self.jp_font_path
            if jp.is_file():
                try:
                    fid = ctx.font_load_file(jp)
                    if fid >= 5:
                        defaults = (fid - 5, fid - 4, fid - 3, fid - 2)
                    if fid >= 0:
                        self._jp_font_loaded = True
                        jp_fid = fid
                except Exception:
                    pass
            if self._rtl_font_path is not None:
                try:
                    fid = ctx.font_load_file(self._rtl_font_path)
                    if fid >= 5 and jp_fid is None:
                        defaults = (fid - 5, fid - 4, fid - 3, fid - 2)
                    if fid >= 0:
                        auto_rtl_fid = fid
                except Exception:
                    pass
            for fb_fid in (jp_fid, auto_rtl_fid):
                if fb_fid is not None:
                    for base_fid in {0, 1, 2, 3, *defaults}:
                        try:
                            ctx.font_add_fallback(base_fid, fb_fid)
                        except Exception:
                            pass
            meta = {
                "defaults": defaults,
                "jp_fid": jp_fid,
                "auto_rtl_fid": auto_rtl_fid,
                "active_rtl_fid": ui.FontRole.BODY,
                "loaded_combos": {},
            }
            self._ctx_meta[ctx] = meta

        lang_code = "fa" if language == "fa" else "en"
        font_key = (
            lang_code,
            (ui_font or "").strip(),
            (mono_font or "").strip(),
            (rtl_font or "").strip(),
        )
        if self._applied_fonts.get(ctx) != font_key:
            self._applied_fonts[ctx] = font_key
            from .customization import resolve_font_spec

            def_body, def_med, def_disp, def_mono = meta["defaults"]
            jp_fid = meta["jp_fid"]
            auto_rtl_fid = meta["auto_rtl_fid"]
            _, ui_spec, mono_spec, rtl_spec = font_key

            ui_resolved = resolve_font_spec(ui_spec) if ui_spec else None
            rtl_resolved = resolve_font_spec(rtl_spec) if rtl_spec else None

            # Prepare standalone RTL font ID (with Latin UI + JP fallbacks so mixed strings render completely)
            base_latin_fb = def_body
            if ui_resolved is not None:
                latin_only = self._load_cached_combo(
                    ctx,
                    meta,
                    ui_resolved[0],
                    tuple(x for x in (jp_fid,) if x is not None),
                )
                if latin_only is not None:
                    base_latin_fb = latin_only

            chosen_rtl_reg: Optional[int] = auto_rtl_fid
            chosen_rtl_bold: Optional[int] = auto_rtl_fid
            if rtl_resolved is not None:
                rtl_fbs = tuple(x for x in (base_latin_fb, jp_fid) if x is not None)
                r_reg = self._load_cached_combo(ctx, meta, rtl_resolved[0], rtl_fbs)
                r_bold = (
                    self._load_cached_combo(ctx, meta, rtl_resolved[1], rtl_fbs)
                    if rtl_resolved[1] != rtl_resolved[0]
                    else r_reg
                )
                if r_reg is not None:
                    chosen_rtl_reg = r_reg
                    chosen_rtl_bold = r_bold if r_bold is not None else r_reg

            # Expose active Persian/RTL font ID for RTL inputs, textareas & specimen previews
            if rtl_resolved is not None and chosen_rtl_reg is not None:
                meta["active_rtl_fid"] = chosen_rtl_reg
            else:
                meta["active_rtl_fid"] = ui.FontRole.BODY

            # In Persian (RTL) mode with an explicit Persian font chosen, make it the primary UI face
            if lang_code == "fa" and rtl_resolved is not None and chosen_rtl_reg is not None:
                ctx.font_set_role(ui.FontRole.BODY, chosen_rtl_reg)
                ctx.font_set_role(ui.FontRole.MEDIUM, chosen_rtl_bold or chosen_rtl_reg)
                ctx.font_set_role(ui.FontRole.DISPLAY, chosen_rtl_bold or chosen_rtl_reg)
            elif ui_resolved is not None:
                ui_fbs = tuple(x for x in (chosen_rtl_reg, jp_fid) if x is not None)
                reg_fid = self._load_cached_combo(ctx, meta, ui_resolved[0], ui_fbs)
                bold_fid = (
                    self._load_cached_combo(ctx, meta, ui_resolved[1], ui_fbs)
                    if ui_resolved[1] != ui_resolved[0]
                    else reg_fid
                )
                if reg_fid is not None:
                    b_fid = bold_fid if bold_fid is not None else reg_fid
                    ctx.font_set_role(ui.FontRole.BODY, reg_fid)
                    ctx.font_set_role(ui.FontRole.MEDIUM, b_fid)
                    ctx.font_set_role(ui.FontRole.DISPLAY, b_fid)
                else:
                    ctx.font_set_role(ui.FontRole.BODY, def_body)
                    ctx.font_set_role(ui.FontRole.MEDIUM, def_med)
                    ctx.font_set_role(ui.FontRole.DISPLAY, def_med if lang_code == "fa" else def_disp)
            else:
                ctx.font_set_role(ui.FontRole.BODY, def_body)
                ctx.font_set_role(ui.FontRole.MEDIUM, def_med)
                ctx.font_set_role(ui.FontRole.DISPLAY, def_med if lang_code == "fa" else def_disp)

            mono_resolved = resolve_font_spec(mono_spec) if mono_spec else None
            if mono_resolved is not None:
                mono_fbs = tuple(x for x in (chosen_rtl_reg, jp_fid) if x is not None)
                m_fid = self._load_cached_combo(ctx, meta, mono_resolved[0], mono_fbs)
                ctx.font_set_role(ui.FontRole.MONO, m_fid if m_fid is not None else def_mono)
            else:
                ctx.font_set_role(ui.FontRole.MONO, def_mono)

        if self._applied_lang.get(ctx) != lang_code:
            self._applied_lang[ctx] = lang_code
            if lang_code == "fa":
                ctx.set_strings(
                    months=FA_MONTHS,
                    months_short=FA_MONTHS_SHORT,
                    weekdays=FA_WEEKDAYS,
                    weekdays_short=FA_WEEKDAYS_SHORT,
                    weekdays_min=FA_WEEKDAYS_MIN,
                    today="امروز",
                )
            else:
                ctx.set_strings(
                    months=EN_MONTHS,
                    months_short=EN_MONTHS_SHORT,
                    weekdays=EN_WEEKDAYS,
                    weekdays_short=EN_WEEKDAYS_SHORT,
                    weekdays_min=EN_WEEKDAYS_MIN,
                    today="Today",
                )


locale_manager = LocaleFontManager()


# ---------------------------------------------------------------------------
# Connected Persian / Arabic Shaping Wrappers for Text Inputs & Textareas
# ---------------------------------------------------------------------------
# Nexa's native C text-field painter sets `ui->text_unshaped = true` during
# editing, which draws isolated Persian glyphs (`س ل ا م`). When the buffer
# contains RTL characters, these wrappers keep 100% of Nexa's native editing,
# keyboard/IME, undo/redo, and focus behavior while rendering fully connected
# OpenType-shaped Persian/Arabic text (`سلام`) over the field's inner area.


def _read_edit_state(ctx: ui.UI, cid: int) -> tuple[int, int, float, float, float]:
    """Return ``(cursor, anchor, scroll_x, scroll_y, focus)`` from CUI's ``cui_edit_state``."""
    try:
        sb = ctx.state_buffer(cid, 32)
        cursor, anchor, sx, sy, _pref_x, _sel, _hover, focus = struct.unpack_from(
            "<iifffBxxxff", bytes(sb[:32])
        )
        return int(cursor), int(anchor), float(sx), float(sy), float(focus)
    except Exception:
        return 0, 0, 0.0, 0.0, 0.0


def _byte_prefix_str(text: str, byte_offset: int) -> str:
    raw = text.encode("utf-8")
    clamped = max(0, min(len(raw), byte_offset))
    return raw[:clamped].decode("utf-8", errors="ignore")


def _wrap_shaped_lines(
    ctx: ui.UI,
    text: str,
    max_w: float,
    font_size: float,
    font_ref: Union[ui.FontRole, int] = ui.FontRole.BODY,
) -> list[tuple[str, int, int]]:
    """Wrap ``text`` into ``(line_str, byte_start, byte_end)`` tuples using shaped widths."""
    out: list[tuple[str, int, int]] = []
    byte_pos = 0
    paragraphs = text.split("\n")
    for p_idx, para in enumerate(paragraphs):
        p_bytes = len(para.encode("utf-8"))
        if not para or max_w <= 24.0:
            out.append((para, byte_pos, byte_pos + p_bytes))
        else:
            words = para.split(" ")
            cur = words[0]
            cur_start = byte_pos
            for w in words[1:]:
                cand = f"{cur} {w}"
                if ctx.measure_text(cand, size=font_size, font=font_ref).width <= max_w:
                    cur = cand
                else:
                    cur_b = len(cur.encode("utf-8"))
                    out.append((cur, cur_start, cur_start + cur_b))
                    cur_start += cur_b + 1  # +1 for the space
                    cur = w
            cur_b = len(cur.encode("utf-8"))
            out.append((cur, cur_start, cur_start + cur_b))
        byte_pos += p_bytes + (1 if p_idx < len(paragraphs) - 1 else 0)
    return out


def _paint_single_line_rtl(ctx: ui.UI, canvas_rect: ui.Rect, cid: int, area_id: int, shown: str, fsize: float) -> None:
    ar = ctx.get_rect(area_id)
    if ar.w <= 1.0 or ar.h <= 1.0:
        ctx.request_wakeup(0.01)
        return

    fref = locale_manager.rtl_font_for_ctx(ctx)
    cursor, anchor, _sx, _sy, focus = _read_edit_state(ctx, cid)
    m = ctx.measure_text(shown, size=fsize, font=fref)
    fh = (m.ascent - m.descent) if (m.ascent - m.descent) > 0 else fsize * 1.25
    ty = ar.y + (ar.h - fh) * 0.5
    # Right-align inside the input field; if text overflows width, keep the active left end in view
    tx = (ar.x + ar.w - m.width - 2.0) if m.width <= (ar.w - 4.0) else (ar.x + 2.0)

    ctx.pop_clip()
    with ctx.clip_scope(ar):
        # Cover CUI's unshaped caret/selection background cleanly
        ctx.draw_rect(ar, ui.Color.SURFACE)

        if focus > 0.5 and cursor != anchor:
            s0, s1 = min(cursor, anchor), max(cursor, anchor)
            w0 = ctx.measure_text(_byte_prefix_str(shown, s0), size=fsize, font=fref).width
            w1 = ctx.measure_text(_byte_prefix_str(shown, s1), size=fsize, font=fref).width
            sel_x0 = tx + max(0.0, m.width - w1)
            sel_x1 = tx + max(0.0, m.width - w0)
            if sel_x1 > sel_x0:
                ctx.draw_rect((sel_x0, ty - 1.0, sel_x1 - sel_x0, fh + 2.0), ui.Color(59, 130, 246, 68), radius=3.0)

        ctx.draw_text(shown, (tx, ty), ui.Color.FOREGROUND, size=fsize, font=fref)

        if focus > 0.5 and cursor == anchor:
            pw = ctx.measure_text(_byte_prefix_str(shown, cursor), size=fsize, font=fref).width
            cx = max(ar.x + 1.0, min(ar.x + ar.w - 2.0, tx + m.width - pw))
            ctx.draw_rect((cx, ty, 1.5, fh), ui.Color.ACCENT, radius=0.75)
    ctx.push_clip(canvas_rect)


def rtl_input(id: str, value: str, **kwargs: Any) -> str:
    """Drop-in replacement for ``ui.input`` that joins Persian/Arabic letters while typing."""
    if not has_rtl_chars(value):
        return ui.input(id, value, **kwargs)

    ctx = get_current_ui()
    width = kwargs.pop("width", ui.FILL)
    size_ctrl = kwargs.get("size", ui.ControlSize.MD)
    fsize = 12.0 if size_ctrl == ui.ControlSize.SM else 13.0
    cid = ctx.make_id(id)
    area_id = cid ^ 0xED17

    with ui.column(width=width, gap=0):
        res = ui.input(id, value, width=ui.FILL, text_color=ui.Color(0, 0, 0, 1), **kwargs)
        shown = res
        ui.canvas(
            f"{id}__rtlov",
            0,
            0,
            paint=lambda c, r: _paint_single_line_rtl(c, r, cid, area_id, shown, fsize),
        )
    return res


def rtl_search(id: str, value: str, **kwargs: Any) -> str:
    """Drop-in replacement for ``ui.search`` that joins Persian/Arabic letters while typing."""
    if not has_rtl_chars(value):
        return ui.search(id, value, **kwargs)

    ctx = get_current_ui()
    width = kwargs.pop("width", ui.FILL)
    size_ctrl = kwargs.get("size", ui.ControlSize.MD)
    fsize = 12.0 if size_ctrl == ui.ControlSize.SM else 13.0
    cid = ctx.make_id(id)
    area_id = cid ^ 0xED17

    with ui.column(width=width, gap=0):
        res = ui.search(id, value, width=ui.FILL, text_color=ui.Color(0, 0, 0, 1), **kwargs)
        shown = res
        ui.canvas(
            f"{id}__rtlov",
            0,
            0,
            paint=lambda c, r: _paint_single_line_rtl(c, r, cid, area_id, shown, fsize),
        )
    return res


def rtl_textarea(id: str, value: str, **kwargs: Any) -> str:
    """Drop-in replacement for ``ui.textarea`` that joins Persian/Arabic letters across wrapped lines."""
    if not has_rtl_chars(value):
        return ui.textarea(id, value, **kwargs)

    ctx = get_current_ui()
    width = kwargs.pop("width", ui.FILL)
    height = kwargs.get("height", 120.0)
    col_h = height if isinstance(height, ui.Size) else None
    cid = ctx.make_id(id)
    area_id = cid ^ 0xED17

    with ui.column(width=width, height=col_h, gap=0):
        res = ui.textarea(id, value, width=ui.FILL, text_color=ui.Color(0, 0, 0, 1), **kwargs)
        shown = res

        def _paint(c: ui.UI, r: ui.Rect) -> None:
            ar = c.get_rect(area_id)
            if ar.w <= 1.0 or ar.h <= 1.0:
                c.request_wakeup(0.01)
                return

            fref = locale_manager.rtl_font_for_ctx(c)
            cursor, anchor, _sx, scroll_y, focus = _read_edit_state(c, cid)
            fsize = 13.0
            line_h = fsize * 1.5
            m0 = c.measure_text("آ", size=fsize, font=fref)
            fh = (m0.ascent - m0.descent) if (m0.ascent - m0.descent) > 0 else fsize * 1.25
            wrapped = _wrap_shaped_lines(c, shown, ar.w - 6.0, fsize, fref)

            c.pop_clip()
            with c.clip_scope(ar):
                c.draw_rect(ar, ui.Color.SURFACE)
                for idx, (ln, b_start, b_end) in enumerate(wrapped):
                    ly = ar.y - scroll_y + idx * line_h
                    if ly > ar.y + ar.h or ly + line_h < ar.y:
                        continue
                    ty = ly + (line_h - fh) * 0.5
                    line_rtl = has_rtl_chars(ln) or not ln.strip()
                    lm = c.measure_text(ln, size=fsize, font=fref) if ln else m0
                    lw = lm.width if ln else 0.0
                    lx = (ar.x + max(2.0, ar.w - lw - 2.0)) if line_rtl else (ar.x + 2.0)

                    if ln:
                        c.draw_text(ln, (lx, ty), ui.Color.FOREGROUND, size=fsize, font=fref)

                    if focus > 0.5 and cursor == anchor:
                        is_last = idx == len(wrapped) - 1
                        on_line = (b_start <= cursor < b_end) or (
                            cursor == b_end and (is_last or wrapped[idx + 1][1] > b_end)
                        )
                        if on_line:
                            sub_bytes = max(0, cursor - b_start)
                            pw = c.measure_text(
                                _byte_prefix_str(ln, sub_bytes),
                                size=fsize,
                                font=fref,
                            ).width
                            cx = (lx + lw - pw) if line_rtl else (lx + pw)
                            cx = max(ar.x + 1.0, min(ar.x + ar.w - 2.0, cx))
                            c.draw_rect((cx, ty, 1.5, fh), ui.Color.ACCENT, radius=0.75)
            c.push_clip(r)

        ui.canvas(f"{id}__rtlov", 0, 0, paint=_paint)
    return res
