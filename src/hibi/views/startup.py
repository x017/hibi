from __future__ import annotations

from pathlib import Path
import nexa as ui

from ..db import PERSONAL_PROJECT_ID
from ..git_info import inspect_repo
from ..i18n import GIT_LINK_PREFIXES, join_git_url, rtl_input, split_git_url, tr
from ..platform import is_android
from ..state import HibiState, format_duration


_new_name = ""
_new_path = ""
_git_prefix_idx = 0
_git_slug = ""
_last_autofilled_path = ""
_picker_open = False


def _autofill_from_repo(folder: str) -> None:
    global _new_name, _git_prefix_idx, _git_slug, _last_autofilled_path
    clean = folder.strip()
    if not clean or clean == _last_autofilled_path:
        return
    _last_autofilled_path = clean
    p = Path(clean).expanduser()
    if p.exists():
        if not _new_name.strip():
            _new_name = p.name
        stats = inspect_repo(str(p))
        if stats.valid and stats.remote_url and not _git_slug.strip():
            p_idx, slug = split_git_url(stats.remote_url)
            _git_prefix_idx = p_idx
            _git_slug = slug.removesuffix(".git")


def draw_startup(state: HibiState) -> None:
    global _new_name, _new_path, _git_prefix_idx, _git_slug, _last_autofilled_path, _picker_open

    projects = [p for p in state.db.list_projects() if p["id"] != PERSONAL_PROJECT_ID]
    total_local_work = state.db.user_total_work_seconds()

    with ui.scroll("startup_scroll", width=ui.FILL, height=ui.FILL):
        with ui.column(
            width=ui.FILL,
            pad=44,
            gap=28,
            align=ui.Align.CENTER,
            direction=state.direction,
        ):
            with ui.row(width=920, align=ui.Align.CENTER, gap=14, direction=state.direction):
                with ui.column(gap=4, width=ui.GROW()):
                    ui.heading(tr(state, "app_title"), level=1)
                    ui.muted(tr(state, "app_subtitle"))

                ui.badge(f"{tr(state, 'local_work_hours')}: {format_duration(total_local_work)}", tone=ui.Tone.SUCCESS)

                lang_idx = 1 if state.language == "fa" else 0
                new_lang_idx = ui.segmented("startup_lang", ["EN", "فارسی"], lang_idx)
                if new_lang_idx != lang_idx:
                    state.set_language("fa" if new_lang_idx == 1 else "en")

                is_dark = state.theme != "light"
                with ui.id_scope("startup_theme_btn"):
                    if ui.icon_button(ui.Icon.SUN if is_dark else ui.Icon.MOON):
                        state.set_theme("light" if is_dark else "dark")

            # Add New Project Card (with Git Link Prefix!)
            with ui.card(id="startup_add_card", width=920, pad=26, gap=18):
                with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8):
                    ui.icon(ui.Icon.FOLDER_OPEN, size=18, color=ui.Color.ACCENT)
                    ui.heading(tr(state, "add_project"), level=3)

                with ui.row(width=ui.FILL, gap=12, align=ui.Align.END):
                    with ui.column(gap=6, width=230):
                        ui.label("Project Name" if not state.is_rtl else "نام پروژه")
                        _new_name = rtl_input(
                            "proj_name_in",
                            _new_name,
                            placeholder="e.g. hibi",
                            clearable=True,
                            width=ui.FILL,
                        )
                    with ui.column(gap=6, width=ui.GROW()):
                        ui.label("Local Git Repository Folder" if not state.is_rtl else "مسیر پوشه مخزن گیت محلی")
                        with ui.row(width=ui.FILL, gap=8, align=ui.Align.CENTER):
                            _new_path = rtl_input(
                                "proj_path_in",
                                _new_path,
                                placeholder="/path/to/git-repo",
                                clearable=True,
                                width=ui.GROW(),
                            )
                            # Native folder dialogs do not exist on Android
                            # (nexa is compiled headless there) — hide Browse.
                            if not is_android() and ui.button(
                                tr(state, "browse"),
                                icon=ui.Icon.FOLDER,
                                variant=ui.ButtonVariant.SECONDARY,
                            ):
                                _picker_open = True

                if _picker_open:
                    res = ui.file_picker(
                        "pick_repo_dir",
                        _new_path or str(Path.home()),
                        title="Select Git Repository Folder",
                        folders=True,
                    )
                    if res.confirmed:
                        _new_path = res.path
                        _autofill_from_repo(res.path)
                        _picker_open = False
                    elif not res.open:
                        _picker_open = False

                if _new_path.strip():
                    _autofill_from_repo(_new_path)

                # Git Link Row with Host Prefix!
                with ui.column(gap=4, width=ui.FILL):
                    ui.label(tr(state, "git_link"))
                    with ui.row(width=ui.FILL, gap=8, align=ui.Align.CENTER):
                        host_labels = ["GitHub", "GitLab", "Codeberg", "Bitbucket"]
                        _git_prefix_idx = ui.select("proj_git_host", host_labels, _git_prefix_idx, width=125)
                        active_prefix = GIT_LINK_PREFIXES[_git_prefix_idx]
                        _git_slug = rtl_input(
                            "proj_gh_in",
                            _git_slug,
                            prefix=active_prefix,
                            placeholder="owner/repository",
                            clearable=True,
                            width=ui.GROW(),
                        )
                        if ui.button(
                            tr(state, "add_and_open"),
                            icon=ui.Icon.PLUS,
                            variant=ui.ButtonVariant.PRIMARY,
                        ):
                            rp = _new_path.strip()
                            p = Path(rp).expanduser() if rp else None
                            if not p or not p.exists():
                                state.notify("Please select a valid local folder.", ui.Tone.WARNING)
                            else:
                                pname = _new_name.strip() or p.name
                                full_git_url = join_git_url(_git_prefix_idx, _git_slug)
                                pid = state.db.add_project(pname, str(p.resolve()), full_git_url)
                                _new_name = ""
                                _new_path = ""
                                _git_slug = ""
                                _last_autofilled_path = ""
                                state.select_project(pid)
                                state.current_view = "dashboard"
                                state.notify(f"Opened {pname}", ui.Tone.SUCCESS)

                cwd_repo = Path.cwd()
                if not projects and (cwd_repo / ".git").exists():
                    with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8):
                        ui.muted(f"Detected repository in current folder: {cwd_repo}")
                        ui.spacer()
                        if ui.button("Quick Add Current Repo", icon=ui.Icon.SPARKLES, variant=ui.ButtonVariant.OUTLINE):
                            st = inspect_repo(str(cwd_repo))
                            gh = st.remote_url.removesuffix(".git") if st.remote_url else ""
                            pid = state.db.add_project(cwd_repo.name, str(cwd_repo), gh)
                            state.select_project(pid)
                            state.current_view = "dashboard"

            # Personal Workspace Card — tasks, notes & focus without a Git repo
            with ui.card(id="startup_personal_card", width=920, pad=20, gap=12):
                with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=12):
                    ui.icon(ui.Icon.NOTEBOOK_PEN, size=22, color=ui.Color.ACCENT)
                    with ui.column(gap=3, width=ui.GROW()):
                        ui.heading(tr(state, "personal_workspace"), level=3)
                        ui.muted(tr(state, "personal_workspace_desc"))
                    personal_tasks = state.db.list_tasks(PERSONAL_PROJECT_ID)
                    personal_notes = state.db.list_notes(PERSONAL_PROJECT_ID)
                    personal_secs = state.db.project_total_work_seconds(PERSONAL_PROJECT_ID)
                    ui.badge(
                        f"Tasks {sum(1 for t in personal_tasks if t['completed'])}/{len(personal_tasks)}",
                        tone=ui.Tone.NEUTRAL,
                    )
                    ui.badge(f"Notes {len(personal_notes)}", tone=ui.Tone.NEUTRAL)
                    ui.badge(f"{tr(state, 'work_time')}: {format_duration(personal_secs)}", tone=ui.Tone.ACCENT)
                    if ui.button(tr(state, "open"), icon=ui.Icon.ARROW_RIGHT, variant=ui.ButtonVariant.PRIMARY):
                        state.open_personal_workspace()

            # Existing Projects List
            with ui.column(width=920, gap=14):
                with ui.row(width=ui.FILL, align=ui.Align.CENTER):
                    ui.heading(tr(state, "your_projects"), level=3)
                    ui.spacer()
                    ui.badge(f"{len(projects)}", tone=ui.Tone.NEUTRAL)

                if not projects:
                    ui.empty_state(
                        "No projects added yet" if not state.is_rtl else "هنوز پروژه‌ای اضافه نشده است",
                        description="Select a local Git repository folder above to unlock heatmaps, LazyGit, milestones, and Markdown studio.",
                        icon=ui.Icon.FOLDER,
                    )
                else:
                    for proj in projects:
                        pid = proj["id"]
                        p_tasks = state.db.list_tasks(pid)
                        p_notes = state.db.list_notes(pid)
                        p_secs = state.db.project_total_work_seconds(pid)
                        done_cnt = sum(1 for t in p_tasks if t["completed"])

                        with ui.id_scope(f"proj_card_{pid}"):
                            with ui.card(width=ui.FILL, pad=16, gap=8):
                                with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=12):
                                    ui.avatar(proj["name"][:2].upper(), size=38)
                                    with ui.column(gap=3, width=ui.GROW()):
                                        with ui.row(gap=8, align=ui.Align.CENTER):
                                            ui.heading(proj["name"], level=4)
                                            if proj["github_url"]:
                                                _, slug = split_git_url(proj["github_url"])
                                                ui.badge(slug or proj["github_url"], tone=ui.Tone.INFO)
                                        ui.muted(proj["repo_path"])
                                        with ui.row(gap=8, align=ui.Align.CENTER):
                                            ui.badge(f"Tasks {done_cnt}/{len(p_tasks)}", tone=ui.Tone.NEUTRAL)
                                            ui.badge(f"Notes {len(p_notes)}", tone=ui.Tone.NEUTRAL)
                                            ui.badge(f"{tr(state, 'work_time')}: {format_duration(p_secs)}", tone=ui.Tone.ACCENT)

                                    if proj["github_url"] and not is_android():
                                        if ui.button(
                                            tr(state, "open_link"),
                                            icon=ui.Icon.EXTERNAL_LINK,
                                            variant=ui.ButtonVariant.GHOST,
                                        ):
                                            ui.open_url(proj["github_url"])

                                    if ui.button(
                                        tr(state, "open"),
                                        icon=ui.Icon.ARROW_RIGHT,
                                        variant=ui.ButtonVariant.PRIMARY,
                                    ):
                                        state.select_project(pid)
                                        state.current_view = "dashboard"

                                    if ui.confirm_button(
                                        "Remove" if not state.is_rtl else "حذف",
                                        confirm_label="Confirm?",
                                    ):
                                        state.db.delete_project(pid)
                                        if state.active_project_id == pid:
                                            state.active_project_id = ""
                                        state.notify(f"Removed {proj['name']}", ui.Tone.NEUTRAL)
