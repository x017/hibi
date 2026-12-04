from __future__ import annotations

from datetime import datetime
from pathlib import Path
import re
import nexa as ui
from nexa._context_var import get_current_ui

from ..db import compute_markdown_checklist
from ..i18n import has_rtl_chars, rtl_input, rtl_search, rtl_textarea, tr
from ..state import HibiState


NOTE_TEMPLATES: list[tuple[str, str, str, list[str]]] = [
    (
        "Project Spec",
        "Architecture",
        "# Project Specification\n\n## Overview\nSummarize the objective and user value.\n\n## Milestones\n- [ ] Architecture & schema\n- [ ] Core implementation\n- [ ] Verification & polish\n\n## Technical Notes\n```python\n# Key interfaces\n```\n",
        ["docs", "design"],
    ),
    (
        "Meeting Notes",
        "Meetings",
        "# Meeting Notes\n\n**Date:** " + datetime.now().strftime("%Y-%m-%d") + "\n\n## Agenda\n- Context & goals\n- Decisions made\n\n## Action Items\n- [ ] Follow up on implementation\n- [ ] Update roadmap milestones\n",
        ["docs"],
    ),
    (
        "Daily Journal",
        "Journal",
        "# Daily Log — " + datetime.now().strftime("%Y-%m-%d") + "\n\n## Focus Today\n- [ ] Primary deliverable\n- [ ] Code review & cleanup\n\n## Reflections\nWhat went well today?\n",
        ["research"],
    ),
    (
        "Bug Investigation",
        "Engineering",
        "# Bug Investigation\n\n## Symptoms\nDescribe reproduction steps.\n\n## Root Cause\nDocument findings.\n\n## Fix Checklist\n- [ ] Reproduce in test\n- [ ] Apply fix\n- [ ] Verify regression suite\n",
        ["bug", "test"],
    ),
]


_open_tab_ids: list[str] = []
_loaded_note_id: str = ""
_loaded_updated_at: str = ""
_loaded_proj_id: str = ""

_buf_title: str = ""
_buf_folder: str = ""
_buf_content: str = ""
_dirty: bool = False
_auto_save: bool = True
_last_saved_label: str = "Saved"

_note_search: str = ""
_filter_tag_flags: list[bool] = []
_folder_open_state: dict[str, bool] = {}
_template_idx: int = 0
_use_code_editor: bool = False
_new_custom_tag: str = ""
_show_outline: bool = True
_show_note_props: bool = False

_import_picker_open: bool = False
_export_picker_open: bool = False


def _sync_flags(flags: list[bool], n: int) -> list[bool]:
    if len(flags) < n:
        return flags + [False] * (n - len(flags))
    if len(flags) > n:
        return flags[:n]
    return flags


def _load_note_into_buffer(note: dict) -> None:
    global _loaded_note_id, _loaded_updated_at, _buf_title, _buf_folder, _buf_content, _dirty, _last_saved_label
    _loaded_note_id = note["id"]
    _loaded_updated_at = note["updated_at"]
    _buf_title = note["title"]
    _buf_folder = note["folder"]
    _buf_content = note["content"]
    _dirty = False
    _last_saved_label = f"Saved · {note['updated_at'][-8:]}"
    if note["id"] not in _open_tab_ids:
        _open_tab_ids.append(note["id"])


def _flush_save(state: HibiState, sync_disk: bool = False) -> None:
    global _dirty, _last_saved_label, _loaded_updated_at
    if not _loaded_note_id:
        return
    state.db.update_note(
        _loaded_note_id,
        title=_buf_title,
        folder=_buf_folder,
        content=_buf_content,
    )
    _dirty = False
    refreshed = state.db.get_note(_loaded_note_id)
    if refreshed:
        _loaded_updated_at = refreshed["updated_at"]
    ts = datetime.now().strftime("%H:%M:%S")
    if sync_disk:
        try:
            saved_path = state.db.save_note_to_disk(_loaded_note_id)
            _last_saved_label = f"Synced {saved_path.name} · {ts}"
            state.notify(f"Saved Markdown file: {saved_path}", ui.Tone.SUCCESS)
        except Exception as exc:
            state.notify(f"Disk save failed: {exc}", ui.Tone.DANGER)
    else:
        note = state.db.get_note(_loaded_note_id)
        if note and note.get("file_path"):
            try:
                Path(note["file_path"]).expanduser().write_text(_buf_content, encoding="utf-8")
                _last_saved_label = f"Saved + Synced · {ts}"
                return
            except Exception:
                pass
        _last_saved_label = f"Saved · {ts}"


def _append_snippet(snippet: str) -> None:
    global _buf_content, _dirty
    sep = "" if (not _buf_content or _buf_content.endswith("\n")) else "\n"
    _buf_content = f"{_buf_content}{sep}{snippet}"
    _dirty = True


def _extract_headings(md: str) -> list[tuple[int, str]]:
    headings: list[tuple[int, str]] = []
    in_fence = False
    for line in md.splitlines():
        s = line.lstrip()
        if s.startswith(("```", "~~~")):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        m = re.match(r"^(#{1,3})\s+(.+)$", line.strip())
        if m:
            headings.append((len(m.group(1)), m.group(2).strip()))
    return headings


def draw_notes(state: HibiState) -> None:
    global _open_tab_ids, _loaded_note_id, _loaded_proj_id
    global _buf_title, _buf_folder, _buf_content, _dirty, _auto_save
    global _note_search, _filter_tag_flags, _template_idx, _use_code_editor, _new_custom_tag, _show_outline, _show_note_props
    global _import_picker_open, _export_picker_open

    proj = state.active_project
    if not proj:
        return

    pid = proj["id"]
    if _loaded_proj_id != pid:
        _loaded_proj_id = pid
        _open_tab_ids = []
        _loaded_note_id = ""
        _dirty = False

    all_tags = state.db.list_tags(pid)
    _filter_tag_flags = _sync_flags(_filter_tag_flags, len(all_tags))

    notes = state.db.list_notes(pid)
    notes_by_id = {n["id"]: n for n in notes}
    _open_tab_ids = [nid for nid in _open_tab_ids if nid in notes_by_id]

    if state.selected_note_id and state.selected_note_id in notes_by_id:
        if _dirty and _loaded_note_id:
            _flush_save(state)
        _load_note_into_buffer(notes_by_id[state.selected_note_id])
        state.selected_note_id = ""
    elif (not _loaded_note_id or _loaded_note_id not in notes_by_id) and notes:
        _load_note_into_buffer(notes[0])
    elif _loaded_note_id in notes_by_id and not _dirty and notes_by_id[_loaded_note_id]["updated_at"] != _loaded_updated_at:
        _load_note_into_buffer(notes_by_id[_loaded_note_id])

    if state.trigger_save_note:
        state.trigger_save_note = False
        if _loaded_note_id:
            _flush_save(state)
            state.notify("Note saved", ui.Tone.SUCCESS)

    with ui.column(width=ui.FILL, height=ui.FILL, pad=28, gap=18, direction=state.direction):
        # --- Studio Header ---
        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=14):
            with ui.column(gap=4, width=ui.GROW()):
                ui.heading(f"{tr(state, 'notes_title')} — {proj['name']}", level=2)
                ui.muted(tr(state, "notes_subtitle"))

            with ui.id_scope("notes_header_actions"):
                state.notes_mode = ui.segmented(
                    "notes_view_mode_seg",
                    [tr(state, "editor"), tr(state, "split"), tr(state, "reader")],
                    state.notes_mode,
                )

                _auto_save = ui.checkbox("Auto-Save", _auto_save)

                if ui.button(tr(state, "import_md"), icon=ui.Icon.FOLDER_OPEN, variant=ui.ButtonVariant.OUTLINE):
                    _import_picker_open = True

                if ui.button(tr(state, "new_note"), icon=ui.Icon.PLUS, variant=ui.ButtonVariant.PRIMARY):
                    if _dirty and _loaded_note_id:
                        _flush_save(state)
                    nid = state.db.add_note(
                        pid,
                        title="Untitled Note",
                        folder="General",
                        content="# Untitled Note\n\nWrite your thoughts, specs, and `- [ ]` checklists here.\n",
                        tags=["docs"],
                    )
                    fresh = state.db.get_note(nid)
                    if fresh:
                        _load_note_into_buffer(fresh)
                    notes = state.db.list_notes(pid)
                    notes_by_id = {n["id"]: n for n in notes}

        if _import_picker_open:
            imp_res = ui.file_picker(
                "notes_import_md_dlg",
                str(Path(proj["repo_path"])),
                title="Import Markdown File",
                filter=".md",
            )
            if imp_res.confirmed:
                p = Path(imp_res.path).expanduser()
                if p.is_file():
                    if _dirty and _loaded_note_id:
                        _flush_save(state)
                    nid = state.db.import_markdown_file(pid, p)
                    fresh = state.db.get_note(nid)
                    if fresh:
                        _load_note_into_buffer(fresh)
                    state.notify(f"Imported {p.name}", ui.Tone.SUCCESS)
                _import_picker_open = False
            elif not imp_res.open:
                _import_picker_open = False

        if _export_picker_open and _loaded_note_id:
            default_md = str(Path(proj["repo_path"]) / f"{_buf_title.strip().lower().replace(' ', '-') or 'note'}.md")
            exp_res = ui.file_picker(
                "notes_export_md_dlg",
                default_md,
                title="Export Note as Markdown",
                save=True,
                filter=".md",
            )
            if exp_res.confirmed:
                _flush_save(state)
                saved_p = state.db.save_note_to_disk(_loaded_note_id, Path(exp_res.path).expanduser())
                state.notify(f"Exported to {saved_p}", ui.Tone.SUCCESS)
                _export_picker_open = False
            elif not exp_res.open:
                _export_picker_open = False

        # --- Spacious Studio Row (No ui.split Divider Line!) ---
        with ui.row(width=ui.FILL, height=ui.GROW(), gap=24, align=ui.Align.STRETCH):
            # ================= LEFT: Organized Folder & Tag Explorer =================
            with ui.card(id="notes_explorer_card", width=300, height=ui.FILL, pad=20, gap=14):
                _note_search = rtl_search(
                    "notes_search_in",
                    _note_search,
                    placeholder="Search notes, folders, content...",
                    width=ui.FILL,
                )

                _filter_tag_flags = ui.multi_select(
                    "notes_tag_filter_ms",
                    all_tags,
                    _filter_tag_flags,
                    placeholder="Filter by tags...",
                    max_chips=2,
                    width=ui.FILL,
                )

                with ui.row(width=ui.FILL, gap=8, align=ui.Align.CENTER):
                    tpl_names = [t[0] for t in NOTE_TEMPLATES]
                    _template_idx = ui.select("notes_tpl_sel", tpl_names, _template_idx, width=ui.GROW())
                    if ui.button("Template", icon=ui.Icon.PLUS, variant=ui.ButtonVariant.SECONDARY):
                        if _dirty and _loaded_note_id:
                            _flush_save(state)
                        t_title, t_folder, t_body, t_tags = NOTE_TEMPLATES[_template_idx]
                        nid = state.db.add_note(pid, title=t_title, folder=t_folder, content=t_body, tags=t_tags)
                        fresh = state.db.get_note(nid)
                        if fresh:
                            _load_note_into_buffer(fresh)
                        notes = state.db.list_notes(pid)
                        notes_by_id = {n["id"]: n for n in notes}

                active_tag_filter = {tg for tg, flg in zip(all_tags, _filter_tag_flags) if flg}
                q = _note_search.strip().lower()
                filtered_notes: list[dict] = []
                for n in notes:
                    if active_tag_filter and not active_tag_filter.issubset(set(n["tags_list"])):
                        continue
                    if q:
                        hay = f"{n['title']} {n['folder']} {n['content']} {' '.join(n['tags_list'])}".lower()
                        if q not in hay:
                            continue
                    filtered_notes.append(n)

                pinned_notes = [n for n in filtered_notes if n["pinned"]]
                folders_map: dict[str, list[dict]] = {}
                for n in filtered_notes:
                    folders_map.setdefault(n["folder"] or "General", []).append(n)

                ui.separator()
                with ui.scroll("notes_tree_scroll", width=ui.FILL, height=ui.FILL):
                    with ui.column(width=ui.FILL, gap=8):
                        if not filtered_notes:
                            ui.muted("No matching notes.")
                        else:
                            if pinned_notes:
                                ui.muted("PINNED")
                                for pn in pinned_notes:
                                    is_sel = pn["id"] == _loaded_note_id
                                    with ui.id_scope(f"pin_nav_{pn['id']}"):
                                        if ui.nav_item(pn["title"], icon=ui.Icon.STAR, selected=is_sel) and not is_sel:
                                            if _dirty and _loaded_note_id:
                                                _flush_save(state)
                                            _load_note_into_buffer(pn)

                            ui.muted("FOLDERS")
                            for fname in sorted(folders_map.keys()):
                                f_items = folders_map[fname]
                                is_f_open = _folder_open_state.get(fname, True)
                                with ui.id_scope(f"ftree_{fname}"):
                                    with ui.tree(f"{fname} ({len(f_items)})", is_f_open, icon=ui.Icon.FOLDER) as tr_s:
                                        if tr_s:
                                            for n in f_items:
                                                is_sel = n["id"] == _loaded_note_id
                                                lbl = f"{n['title']}{' ●' if (is_sel and _dirty) else ''}"
                                                with ui.id_scope(f"nnav_{n['id']}"):
                                                    if ui.nav_item(lbl, icon=ui.Icon.FILE_TEXT, selected=is_sel) and not is_sel:
                                                        if _dirty and _loaded_note_id:
                                                            _flush_save(state)
                                                        _load_note_into_buffer(n)
                                    _folder_open_state[fname] = tr_s.open

            # ================= RIGHT: Document Tabs, Toolbar, Editor & Live Preview =================
            active_note = notes_by_id.get(_loaded_note_id) if _loaded_note_id else None
            if active_note is None:
                with ui.card(width=ui.GROW(), height=ui.FILL, pad=28, align=ui.Align.CENTER):
                    ui.empty_state(
                        "No Note Open",
                        description="Create a new Markdown note or choose a template on the left to start writing.",
                        icon=ui.Icon.FILE_TEXT,
                    )
            else:
                with ui.column(width=ui.GROW(), height=ui.FILL, gap=14):
                    # 1) Open Document Tabs
                    if _loaded_note_id not in _open_tab_ids:
                        _open_tab_ids.append(_loaded_note_id)
                    cur_tab_idx = _open_tab_ids.index(_loaded_note_id)
                    doc_tab_items = [
                        ui.DocTab(
                            title=(_buf_title if nid == _loaded_note_id else notes_by_id[nid]["title"])[:26],
                            icon=ui.Icon.FILE_TEXT,
                            dirty=(_dirty if nid == _loaded_note_id else False),
                        )
                        for nid in _open_tab_ids
                    ]
                    tab_res = ui.doc_tabs("notes_open_tabs", doc_tab_items, cur_tab_idx)
                    note_closed_all = False
                    if 0 <= tab_res.close < len(_open_tab_ids):
                        closed_id = _open_tab_ids.pop(tab_res.close)
                        if closed_id == _loaded_note_id:
                            if _dirty:
                                _flush_save(state)
                            if _open_tab_ids:
                                _load_note_into_buffer(notes_by_id[_open_tab_ids[-1]])
                                active_note = notes_by_id[_loaded_note_id]
                            else:
                                _loaded_note_id = ""
                                note_closed_all = True
                    elif tab_res.selected != cur_tab_idx and 0 <= tab_res.selected < len(_open_tab_ids):
                        if _dirty:
                            _flush_save(state)
                        _load_note_into_buffer(notes_by_id[_open_tab_ids[tab_res.selected]])
                        active_note = notes_by_id[_loaded_note_id]

                    if not note_closed_all and active_note is not None:
                        # 2) Formatting & File Action Toolbar
                        with ui.toolbar("notes_fmt_toolbar", style=ui.ToolbarStyle.GROUPED):
                            with ui.toolbar_group():
                                if ui.toolbar_primary(
                                    ui.Icon.CHECK,
                                    label=f"{tr(state, 'save_note')}{'*' if _dirty else ''}",
                                    shortcut="Ctrl+S",
                                ):
                                    _flush_save(state)
                                    state.notify("Note saved to workspace database", ui.Tone.SUCCESS)

                                if ui.toolbar_button(ui.Icon.DOWNLOAD, label="Sync", tooltip="Save to ~/.local/share/hibi/notes/*.md"):
                                    _flush_save(state, sync_disk=True)

                                if ui.toolbar_button(ui.Icon.EXTERNAL_LINK, label="Export", tooltip="Export Note as Markdown (.md)"):
                                    _export_picker_open = True

                            ui.toolbar_separator()
                            with ui.toolbar_group():
                                if ui.toolbar_button(label="H1", tooltip="Heading 1"):
                                    _append_snippet("# Heading 1\n")
                                if ui.toolbar_button(label="H2", tooltip="Heading 2"):
                                    _append_snippet("## Heading 2\n")
                                if ui.toolbar_button(label="B", tooltip="Bold"):
                                    _append_snippet("**bold text**")
                                if ui.toolbar_button(label="I", tooltip="Italic"):
                                    _append_snippet("*italic text*")
                                if ui.toolbar_button(label="Code", tooltip="Inline Code"):
                                    _append_snippet("`code`")

                            ui.toolbar_separator()
                            with ui.toolbar_group():
                                if ui.toolbar_button(ui.Icon.CHECK, label="Task", tooltip="Insert Checklist Item"):
                                    _append_snippet("- [ ] Action item\n")
                                if ui.toolbar_button(label="List", tooltip="Bullet List"):
                                    _append_snippet("- List item\n")
                                if ui.toolbar_button(label="Quote", tooltip="Blockquote"):
                                    _append_snippet("> Blockquote note\n")
                                if ui.toolbar_button(ui.Icon.CODE, label="Fence", tooltip="Code Block"):
                                    _append_snippet("```python\n\n```\n")
                                if ui.toolbar_button(label="Table", tooltip="Markdown Table"):
                                    _append_snippet("| Column A | Column B |\n| --- | --- |\n| Value 1 | Value 2 |\n")

                        # 3) Document Header + Progressive-Disclosure Properties Drawer
                        note_deleted = False
                        with ui.row(width=ui.FILL, gap=12, align=ui.Align.CENTER):
                            new_t = rtl_input("note_meta_title", _buf_title, placeholder="Note title", width=ui.GROW())
                            if new_t != _buf_title:
                                _buf_title = new_t
                                _dirty = True

                            ui.badge(f"📁 {_buf_folder or 'General'}", tone=ui.Tone.NEUTRAL)
                            for tg in active_note["tags_list"][:3]:
                                ui.badge(f"#{tg}", tone=ui.Tone.INFO)

                            is_pinned = bool(active_note["pinned"])
                            with ui.id_scope(f"pin_chip_{_loaded_note_id}"):
                                if ui.chip("Pin", is_pinned) != is_pinned:
                                    state.db.update_note(_loaded_note_id, pinned=not is_pinned)

                            if ui.button(
                                "Hide Properties" if _show_note_props else "Properties & Tags",
                                icon=ui.Icon.SLIDERS_HORIZONTAL,
                                variant=ui.ButtonVariant.SECONDARY if _show_note_props else ui.ButtonVariant.OUTLINE,
                            ):
                                _show_note_props = not _show_note_props

                            ui.copy_button("copy_note_md", _buf_content)

                            with ui.id_scope(f"del_note_{_loaded_note_id}"):
                                if ui.confirm_button("Delete", confirm_label="Delete?"):
                                    del_id = _loaded_note_id
                                    if del_id in _open_tab_ids:
                                        _open_tab_ids.remove(del_id)
                                    state.db.delete_note(del_id)
                                    _loaded_note_id = _open_tab_ids[-1] if _open_tab_ids else ""
                                    if _loaded_note_id:
                                        rem = state.db.get_note(_loaded_note_id)
                                        if rem:
                                            _load_note_into_buffer(rem)
                                    state.notify("Note deleted", ui.Tone.NEUTRAL)
                                    note_deleted = True

                        if not note_deleted and _show_note_props:
                            with ui.card(id="note_meta_card", width=ui.FILL, pad=18, gap=12):
                                with ui.row(width=ui.FILL, gap=12, align=ui.Align.CENTER):
                                    ui.muted("Folder:")
                                    new_f = rtl_input("note_meta_folder", _buf_folder, placeholder="Folder", width=170)
                                    if new_f != _buf_folder:
                                        _buf_folder = new_f
                                        _dirty = True

                                    with ui.id_scope("note_ed_engine_chip"):
                                        _use_code_editor = ui.chip("Monospace Code", _use_code_editor)
                                    if state.notes_mode == 2:
                                        with ui.id_scope("note_outline_chip"):
                                            _show_outline = ui.chip("Show Outline", _show_outline)

                                    ui.spacer()

                                    ui.muted(tr(state, "tags") + ":")
                                    note_tag_set = set(active_note["tags_list"])
                                    n_flags = [tg in note_tag_set for tg in all_tags]
                                    new_n_flags = ui.multi_select(
                                        f"note_tags_ms_{_loaded_note_id}",
                                        all_tags,
                                        n_flags,
                                        placeholder=tr(state, "select_tags"),
                                        max_chips=4,
                                        width=260,
                                    )
                                    if new_n_flags != n_flags:
                                        chosen_tgs = [tg for tg, flg in zip(all_tags, new_n_flags) if flg]
                                        state.db.update_note(_loaded_note_id, tags=chosen_tgs)

                                    _new_custom_tag = rtl_input(
                                        "note_new_tag_in",
                                        _new_custom_tag,
                                        placeholder="New tag...",
                                        width=125,
                                    )
                                    with ui.id_scope("add_note_tag_btn"):
                                        if ui.button("Add Tag", icon=ui.Icon.PLUS, variant=ui.ButtonVariant.OUTLINE):
                                            clean_tg = _new_custom_tag.strip().lstrip("#")
                                            if clean_tg:
                                                state.db.add_tag(clean_tg)
                                                merged_tgs = list(active_note["tags_list"])
                                                if clean_tg not in merged_tgs:
                                                    merged_tgs.append(clean_tg)
                                                state.db.update_note(_loaded_note_id, tags=merged_tgs)
                                                _new_custom_tag = ""

                        if not note_deleted:
                            note_chk = compute_markdown_checklist(_buf_content)
                            if note_chk is not None:
                                with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=10):
                                    ui.muted(f"Checklist ({note_chk[0]}/{note_chk[1]}):")
                                    ui.progress(
                                        note_chk[2] / 100.0,
                                        width=ui.GROW(),
                                        show_value=True,
                                        tone=ui.Tone.SUCCESS if note_chk[2] >= 100 else ui.Tone.ACCENT,
                                    )
                                    if ui.button("→ Tasks", icon=ui.Icon.PLUS, size=ui.ControlSize.SM, variant=ui.ButtonVariant.OUTLINE):
                                        if _dirty:
                                            _flush_save(state)
                                        made = state.workspace.checklist_to_tasks(_loaded_note_id)
                                        state.notify(f"Created {made} task(s) from checklist", ui.Tone.SUCCESS)
                                    if ui.button("Sync Status", icon=ui.Icon.REFRESH_CW, size=ui.ControlSize.SM, variant=ui.ButtonVariant.GHOST):
                                        if _dirty:
                                            _flush_save(state)
                                        state.workspace.sync_checklist(_loaded_note_id)
                                        fresh_n = state.db.get_note(_loaded_note_id)
                                        if fresh_n:
                                            _load_note_into_buffer(fresh_n)
                                        state.notify("Checklist synced from linked tasks", ui.Tone.SUCCESS)

                            # Backlinks use the saved document; flush edits before navigation.
                            from .workspace import draw_note_links
                            with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8):
                                with ui.column(width=ui.GROW()):
                                    draw_note_links(state, _loaded_note_id)
                                if ui.button("Knowledge Map", icon=ui.Icon.NOTEBOOK_PEN, size=ui.ControlSize.SM, variant=ui.ButtonVariant.GHOST):
                                    if _dirty:
                                        _flush_save(state)
                                    state.workspace_tab = 2
                                    state.current_view = "workspace"

                            # 4) Editor / Split / Reader Body (Clean Open Gap — No ui.split Divider Line!)
                            vh = float(get_current_ui().viewport_size.y)
                            ed_h = max(310.0, vh - (455.0 if _show_note_props else 375.0))
                            if state.notes_mode == 0:
                                _draw_markdown_input(_loaded_note_id, width=ui.FILL, height=ed_h)
                            elif state.notes_mode == 1:
                                with ui.row(width=ui.FILL, height=ui.GROW(), gap=20, align=ui.Align.STRETCH):
                                    _draw_markdown_input(_loaded_note_id, width=ui.GROW(), height=ed_h)
                                    _draw_markdown_preview(_loaded_note_id, width=ui.GROW(), height=ed_h)
                            else:
                                with ui.row(width=ui.FILL, height=ui.GROW(), gap=20, align=ui.Align.STRETCH):
                                    _draw_markdown_preview(_loaded_note_id, width=ui.GROW(), height=ed_h)
                                    headings = _extract_headings(_buf_content)
                                    if _show_outline and headings:
                                        with ui.card(width=245, height=ed_h, pad=18, gap=10):
                                            ui.heading("Outline", level=4)
                                            ui.separator()
                                            with ui.scroll("note_outline_sc", width=ui.FILL, height=ui.FILL):
                                                with ui.column(width=ui.FILL, gap=8):
                                                    for lvl, h_txt in headings:
                                                        with ui.row(width=ui.FILL, pad_y=2, pad_left=float((lvl - 1) * 10)):
                                                            ui.muted(f"{'• ' if lvl > 1 else ''}{h_txt}")

                            if _auto_save and _dirty:
                                _flush_save(state)

                            # 5) Studio Status Bar
                            words = len(_buf_content.split())
                            lines_cnt = max(1, _buf_content.count("\n") + 1)
                            read_mins = max(1, round(words / 200))
                            linked_path = active_note.get("file_path") or ""
                            with ui.status_bar("notes_status_bar"):
                                ui.status_bar_text(
                                    "● Unsaved changes" if _dirty else f"✓ {_last_saved_label}",
                                    tone=ui.Tone.WARNING if _dirty else ui.Tone.SUCCESS,
                                )
                                if linked_path:
                                    ui.status_bar_text(f"📄 {Path(linked_path).name}")
                                ui.status_bar_spacer()
                                ui.status_bar_text(f"{words} words · {lines_cnt} lines · ~{read_mins} min read")


def _draw_markdown_input(note_id: str, width: ui.SizeLike = ui.FILL, height: float = 420.0) -> None:
    global _buf_content, _dirty
    # Automatically use shaped rtl_textarea whenever Persian/Arabic text is present so letters always join
    if _use_code_editor and not has_rtl_chars(_buf_content):
        ed_res = ui.code_editor(
            f"note_ce_{note_id}",
            _buf_content,
            lang="markdown",
            width=width,
            height=height,
        )
        if ed_res.changed and ed_res.text != _buf_content:
            _buf_content = ed_res.text
            _dirty = True
    else:
        new_txt = rtl_textarea(
            f"note_ta_{note_id}",
            _buf_content,
            max_bytes=max(16384, len(_buf_content.encode("utf-8")) * 2 + 2048),
            placeholder="# Start writing in Markdown...",
            width=width,
            height=height,
        )
        if new_txt != _buf_content:
            _buf_content = new_txt
            _dirty = True


def _draw_markdown_preview(note_id: str, width: ui.SizeLike = ui.FILL, height: float = 420.0) -> None:
    global _buf_content, _dirty
    with ui.card(width=width, height=height, pad=22):
        with ui.scroll(f"note_md_prev_sc_{note_id}", width=ui.FILL, height=ui.FILL):
            if not _buf_content.strip():
                ui.muted("Empty note — type Markdown on the left to see live rendered formatting.")
            else:
                md_res = ui.markdown(f"note_md_render_{note_id}", _buf_content, width=ui.FILL)
                if md_res.task_toggled:
                    _buf_content = ui.markdown_apply_task(_buf_content, md_res)
                    _dirty = True
                if md_res.link:
                    ui.open_url(md_res.link)
