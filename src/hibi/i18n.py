from __future__ import annotations

from typing import Any
import nexa as ui
from nexa import fonts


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
        "nav_tasks": "Work & Milestones",
        "nav_git": "Git Workbench",
        "nav_notes": "Notes Studio",
        "nav_settings": "Settings",
        "lazygit": "LazyGit Workbench",
        "commit_graph": "Commit Graph",
        "flow_dag": "Flow Graph (DAG)",
        "blame_console": "Blame & Console",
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
        "work_heatmap": "User Local Work Hours Heatmap",
        "all_projects": "All Projects",
        "this_project": "This Project",
        "heatmap_color": "Heatmap Color",
        "calendar_view": "Activity Calendar",
        "month_schedule": "Month Schedule",
        "compact_calendar": "Compact Calendar",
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
        "new_task_placeholder": "Add a task or milestone...",
        "milestone": "Milestone",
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
        "browse": "Browse",
        "add_and_open": "Add & Open",
        "open": "Open",
    },
    "fa": {
        "app_title": "هیبی — 日々",
        "app_subtitle": "فضای کاری شخصی پروژه، یادداشت و گیت",
        "nav_dashboard": "داشبورد",
        "nav_tasks": "کارها و نقاط عطف",
        "nav_git": "میزکار گیت",
        "nav_notes": "استودیو یادداشت",
        "nav_settings": "تنظیمات",
        "lazygit": "میزکار LazyGit",
        "commit_graph": "گراف کامیت‌ها",
        "flow_dag": "نمودار جریان (DAG)",
        "blame_console": "Blame و کنسول",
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
        "work_heatmap": "نقشه حرارتی ساعات کاری محلی کاربر",
        "all_projects": "همه پروژه‌ها",
        "this_project": "همین پروژه",
        "heatmap_color": "رنگ دلخواه نقشه",
        "calendar_view": "تقویم فعالیت",
        "month_schedule": "تقویم ماهانه",
        "compact_calendar": "تقویم فشرده",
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
        "new_task_placeholder": "عنوان کار یا نقطه عطف جدید...",
        "milestone": "نقطه عطف",
        "milestones_only": "فقط نقاط عطف",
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
        "notes_title": "استودیو حرفه‌ای مارک‌داون",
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


import weakref


class LocaleFontManager:
    """Initializes RTL fallback fonts once per UI instance and caches font/shaping discovery once per process."""

    def __init__(self) -> None:
        self._applied_lang: "weakref.WeakKeyDictionary[ui.UI, str]" = weakref.WeakKeyDictionary()
        self._rtl_font_checked: bool = False
        self._rtl_font_path: Any = None
        self._shaping_supported: bool = False

    def _ensure_font_info(self) -> None:
        if not self._rtl_font_checked:
            self._rtl_font_checked = True
            self._rtl_font_path = fonts.find_rtl_font()
            self._shaping_supported = bool(fonts.supports_text_shaping())

    @property
    def rtl_font_name(self) -> str:
        self._ensure_font_info()
        return self._rtl_font_path.name if self._rtl_font_path is not None else "System default"

    @property
    def shaping_supported(self) -> bool:
        self._ensure_font_info()
        return self._shaping_supported

    def sync(self, ctx: ui.UI, language: str) -> None:
        if not ctx.raw_handle:
            return
        self._ensure_font_info()
        if ctx not in self._applied_lang:
            if self._rtl_font_path is not None:
                try:
                    fid = ctx.font_load_file(self._rtl_font_path)
                    # Attach RTL glyph shaping fallback to default BODY (0), MEDIUM (1), DISPLAY (2) fonts
                    for base_fid in (0, 1, 2):
                        ctx.font_add_fallback(base_fid, fid)
                except Exception:
                    pass

        lang_code = "fa" if language == "fa" else "en"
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
