from __future__ import annotations

from pathlib import Path
import nexa as ui

from hibi.state import HibiState


class StartupViewState:
    def __init__(self) -> None:
        self.name: str = ""
        self.repo_path: str = str(Path.cwd())
        self.github_url: str = ""
        self.picking_folder: bool = False


_sv = StartupViewState()


def draw_startup(state: HibiState) -> None:
    projects = state.db.list_projects()

    with ui.column(gap=20, pad=32, width=ui.GROW(), height=ui.GROW()):
        with ui.column(gap=4):
            ui.text("Hibi — 日々", size=28)
            ui.text("Personal Project & Git Workspace", size=14)

        with ui.card(pad=18, width=ui.GROW()):
            with ui.column(gap=12, width=ui.GROW()):
                ui.text("Add Project / Git Repository", size=16)
                with ui.row(gap=10, align=ui.Align.CENTER, width=ui.GROW()):
                    _sv.name = ui.input("proj_name", _sv.name, placeholder="Project name (e.g. Hibi)", width=200)
                    _sv.repo_path = ui.input("proj_path", _sv.repo_path, placeholder="/path/to/local/git/repo", width=ui.GROW())
                    if ui.button("Browse", icon=ui.Icon.FOLDER, variant=ui.ButtonVariant.OUTLINE):
                        _sv.picking_folder = True
                    _sv.github_url = ui.input("proj_gh", _sv.github_url, placeholder="GitHub URL (optional)", width=220)
                    if ui.button("Add & Open", icon=ui.Icon.PLUS, variant=ui.ButtonVariant.PRIMARY):
                        name = _sv.name.strip() or Path(_sv.repo_path.strip()).name or "Untitled"
                        if _sv.repo_path.strip():
                            pid = state.db.add_project(name, _sv.repo_path, _sv.github_url)
                            _sv.name = ""
                            _sv.github_url = ""
                            state.open_project(pid)
                            return

                if _sv.picking_folder:
                    fp = ui.file_picker(
                        "proj_folder",
                        _sv.repo_path,
                        title="Select Git Repository",
                        folders=True,
                        start=_sv.repo_path,
                    )
                    if fp.path:
                        _sv.repo_path = fp.path
                        _sv.picking_folder = False
                    elif getattr(fp, "cancelled", False):
                        _sv.picking_folder = False

        with ui.column(gap=10, width=ui.GROW()):
            ui.text("Your Projects", size=16)
            if not projects:
                ui.empty_state(
                    "No projects yet",
                    description="Add a local Git repository above to get started.",
                    icon=ui.Icon.FOLDER,
                )
            else:
                for proj in projects:
                    with ui.id_scope(f"proj_{proj['id']}"):
                        with ui.card(pad=14, width=ui.GROW()):
                            with ui.row(justify=ui.Justify.BETWEEN, align=ui.Align.CENTER, width=ui.GROW()):
                                with ui.column(gap=2):
                                    ui.text(proj["name"], size=16)
                                    ui.text(proj["repo_path"], size=12)
                                    if proj["github_url"]:
                                        ui.text(proj["github_url"], size=12)
                                with ui.row(gap=8):
                                    if ui.button("Open", variant=ui.ButtonVariant.PRIMARY):
                                        state.open_project(proj["id"])
                                        return
                                    if ui.button("", icon=ui.Icon.TRASH, variant=ui.ButtonVariant.GHOST):
                                        state.db.delete_project(proj["id"])
                                        return
