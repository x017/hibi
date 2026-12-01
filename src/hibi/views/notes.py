from __future__ import annotations

import nexa as ui

from hibi.state import HibiState


class NotesViewState:
    def __init__(self) -> None:
        self.selected_id: str = ""
        self.search: str = ""
        self.mode: int = 1  # 0 = Edit, 1 = Split, 2 = Reader


_nv = NotesViewState()


def draw_notes(state: HibiState) -> None:
    pid = state.active_project_id
    if not pid:
        state.route = "startup"
        return

    notes = state.db.list_notes(pid)
    if not _nv.selected_id and notes:
        _nv.selected_id = notes[0]["id"]

    selected = next((n for n in notes if n["id"] == _nv.selected_id), None)
    if selected is None and notes:
        selected = notes[0]
        _nv.selected_id = selected["id"]

    with ui.column(gap=12, pad=20, width=ui.GROW(), height=ui.GROW()):
        with ui.row(justify=ui.Justify.BETWEEN, align=ui.Align.CENTER, width=ui.GROW()):
            with ui.column(gap=2):
                ui.text("Notes", size=22)
                ui.text("Write, preview, and organize Markdown documents.")
            with ui.row(gap=8, align=ui.Align.CENTER):
                _nv.mode = ui.tabs("notes_view_mode", ["Edit", "Split", "Reader"], _nv.mode)
                if ui.button("New Note", icon=ui.Icon.PLUS, variant=ui.ButtonVariant.PRIMARY):
                    nid = state.db.add_note(pid, title="Untitled Note", folder="General", content="# Untitled Note\n\n")
                    _nv.selected_id = nid

        with ui.row(gap=12, align=ui.Align.STRETCH, width=ui.GROW(), height=ui.GROW()):
            with ui.card(pad=12, width=240, height=ui.GROW()):
                with ui.column(gap=8, width=ui.GROW()):
                    _nv.search = ui.input("notes_search", _nv.search, placeholder="Search notes...", width=ui.GROW())
                    q = _nv.search.strip().lower()
                    filtered = [n for n in notes if not q or q in n["title"].lower() or q in n["folder"].lower()]
                    if not filtered:
                        ui.empty_state("No documents", description="Create a note to start.", icon=ui.Icon.FILE_TEXT)
                    else:
                        for n in filtered:
                            with ui.id_scope(f"note_item_{n['id']}"):
                                if ui.nav_item(n["title"], icon=ui.Icon.FILE_TEXT, selected=(n["id"] == _nv.selected_id)):
                                    _nv.selected_id = n["id"]

            with ui.card(pad=16, width=ui.GROW(), height=ui.GROW()):
                if selected is None:
                    ui.empty_state("No note selected", description="Select or create a note.", icon=ui.Icon.FILE_TEXT)
                else:
                    with ui.column(gap=10, width=ui.GROW(), height=ui.GROW()):
                        with ui.row(gap=8, align=ui.Align.CENTER, width=ui.GROW()):
                            new_title = ui.input("note_title", selected["title"], placeholder="Title", width=ui.GROW())
                            new_folder = ui.input("note_folder", selected["folder"], placeholder="Folder", width=150)
                            if ui.button("", icon=ui.Icon.TRASH, variant=ui.ButtonVariant.GHOST):
                                state.db.delete_note(selected["id"])
                                _nv.selected_id = ""
                                return

                        if new_title != selected["title"] or new_folder != selected["folder"]:
                            state.db.update_note(selected["id"], new_title, new_folder, selected["content"])

                        if _nv.mode == 0:
                            new_content = ui.textarea(
                                "note_editor",
                                selected["content"],
                                width=ui.GROW(),
                                height=ui.GROW(),
                                placeholder="Write Markdown...",
                            )
                            if new_content != selected["content"]:
                                state.db.update_note(selected["id"], selected["title"], selected["folder"], new_content)
                        elif _nv.mode == 1:
                            with ui.row(gap=12, align=ui.Align.STRETCH, width=ui.GROW(), height=ui.GROW()):
                                new_content = ui.textarea(
                                    "note_editor_split",
                                    selected["content"],
                                    width=ui.GROW(),
                                    height=ui.GROW(),
                                )
                                if new_content != selected["content"]:
                                    state.db.update_note(selected["id"], selected["title"], selected["folder"], new_content)
                                with ui.scroll("note_md_scroll", width=ui.GROW(), height=ui.GROW()):
                                    ui.markdown("note_md_preview", selected["content"] or "*Empty document*", width=ui.GROW())
                        else:
                            with ui.scroll("note_reader_scroll", width=ui.GROW(), height=ui.GROW()):
                                ui.markdown("note_md_reader", selected["content"] or "*Empty document*", width=ui.GROW())
