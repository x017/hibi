from __future__ import annotations

from datetime import datetime
from pathlib import Path
import re
from typing import Optional
import nexa as ui
from nexa._context_var import get_current_ui

from ..db import compute_markdown_checklist
from ..i18n import has_rtl_chars, rtl_input, rtl_search, rtl_textarea, tr
from ..markdown_lsp import (
    DiagnosticSeverity,
    MarkdownCompletionItem,
    MarkdownDiagnostic,
    MarkdownDocumentAnalysis,
    MarkdownHoverInfo,
    analyze_markdown,
    apply_completion,
    apply_quick_fix,
    complete_at_cursor,
    extract_heading_map,
    format_markdown,
    get_external_markdown_lsp,
    hover_at_cursor,
    rename_wikilinks_across_project,
    slugify_heading,
)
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
_use_code_editor: bool = True
_new_custom_tag: str = ""
_show_outline: bool = True
_show_note_props: bool = False

_import_picker_open: bool = False
_export_picker_open: bool = False

# Markdown LSP interactive editor state
_ed_cursor_byte: int = 0
_ed_line: int = 1
_ed_col: int = 1
_ed_focused: bool = False
_pending_goto: Optional[tuple[int, int]] = None
_pending_select_byte: Optional[int] = None
_show_lsp_panel: bool = False
_lsp_panel_tab: int = 0  # 0=Diagnostics, 1=Symbols & Outline


def _sync_flags(flags: list[bool], n: int) -> list[bool]:
    if len(flags) < n:
        return flags + [False] * (n - len(flags))
    if len(flags) > n:
        return flags[:n]
    return flags


def _load_note_into_buffer(note: dict, *, goto_line: int = 0) -> None:
    global _loaded_note_id, _loaded_updated_at, _buf_title, _buf_folder, _buf_content, _dirty, _last_saved_label
    global _ed_cursor_byte, _ed_line, _ed_col, _pending_goto
    _loaded_note_id = note["id"]
    _loaded_updated_at = note["updated_at"]
    _buf_title = note["title"]
    _buf_folder = note["folder"]
    _buf_content = note["content"]
    _dirty = False
    _ed_cursor_byte = 0
    _ed_line = max(1, goto_line) if goto_line > 0 else 1
    _ed_col = 1
    if goto_line > 0:
        _pending_goto = (goto_line, 1)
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
    global _buf_content, _dirty, _pending_select_byte
    raw = _buf_content.encode("utf-8")
    if _use_code_editor and not has_rtl_chars(_buf_content) and 0 <= _ed_cursor_byte <= len(raw):
        ins = snippet.encode("utf-8")
        merged = raw[:_ed_cursor_byte] + ins + raw[_ed_cursor_byte:]
        _buf_content = merged.decode("utf-8", errors="replace")
        if snippet == "[[]]":
            _pending_select_byte = _ed_cursor_byte + 2
        else:
            _pending_select_byte = _ed_cursor_byte + len(ins)
    else:
        sep = "" if (not _buf_content or _buf_content.endswith("\n")) else "\n"
        _buf_content = f"{_buf_content}{sep}{snippet}"
    _dirty = True


def _extract_headings(md: str) -> list[tuple[int, str, int]]:
    headings: list[tuple[int, str, int]] = []
    in_fence = False
    for line_no, line in enumerate(md.splitlines(), start=1):
        s = line.lstrip()
        if s.startswith(("```", "~~~")):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        m = re.match(r"^(#{1,4})\s+(.+)$", line.strip())
        if m:
            headings.append((len(m.group(1)), m.group(2).strip(), line_no))
    return headings


def _compute_note_lsp_analysis(
    state: HibiState,
    active_note: dict,
    notes: list[dict],
    tasks: list[dict],
    repo_path: str,
) -> MarkdownDocumentAnalysis:
    if not state.markdown_lsp_enabled:
        return MarkdownDocumentAnalysis()

    linked_path = str(active_note.get("file_path") or "")
    analysis = analyze_markdown(
        _buf_content,
        current_note_id=active_note["id"],
        note_file_path=linked_path,
        repo_path=repo_path,
        project_notes=notes,
        project_tasks=tasks,
    )

    ext_client = get_external_markdown_lsp()
    if ext_client.ensure_started(repo_path or str(Path.cwd()), state.markdown_lsp_cmd):
        analysis.external_server = ext_client.server_name
        analysis.external_active = ext_client.is_running
        doc_uri = (
            Path(linked_path).expanduser().resolve().as_uri()
            if linked_path
            else (Path(repo_path or ".") / f".hibi-note-{active_note['id']}.md").resolve().as_uri()
        )
        ext_diags = ext_client.sync_document(doc_uri, _buf_content)
        seen_keys = {(d.line, d.message) for d in analysis.diagnostics}
        for ed in ext_diags:
            if (ed.line, ed.message) not in seen_keys:
                analysis.diagnostics.append(ed)
                seen_keys.add((ed.line, ed.message))
        analysis.diagnostics.sort(key=lambda d: (d.line, d.column, d.severity))

    return analysis


def _navigate_hover_target(
    state: HibiState,
    hover: MarkdownHoverInfo,
    notes_by_id: dict[str, dict],
    pid: str,
) -> bool:
    global _pending_goto
    if hover.missing_note_title:
        if _dirty and _loaded_note_id:
            _flush_save(state)
        nid = state.db.add_note(
            pid,
            title=hover.missing_note_title,
            folder=_buf_folder or "General",
            content=f"# {hover.missing_note_title}\n\n",
            tags=[],
        )
        created = state.db.get_note(nid)
        if created:
            _load_note_into_buffer(created)
            state.notify(f"Created & opened '{hover.missing_note_title}'", ui.Tone.SUCCESS)
        return True

    if hover.target_note_id and hover.target_note_id in notes_by_id:
        target_ln = max(1, hover.target_line or 1)
        if hover.target_note_id == _loaded_note_id:
            if state.notes_mode == 2:
                state.notes_mode = 1
            _pending_goto = (target_ln, 1)
        else:
            if _dirty and _loaded_note_id:
                _flush_save(state)
            if state.notes_mode == 2:
                state.notes_mode = 1
            _load_note_into_buffer(notes_by_id[hover.target_note_id], goto_line=target_ln)
        return True

    if hover.kind == "url" and hover.target_file:
        ui.open_url(hover.target_file)
        return True

    return False


def draw_notes(state: HibiState) -> None:
    global _open_tab_ids, _loaded_note_id, _loaded_proj_id
    global _buf_title, _buf_folder, _buf_content, _dirty, _auto_save
    global _note_search, _filter_tag_flags, _template_idx, _use_code_editor, _new_custom_tag, _show_outline, _show_note_props
    global _import_picker_open, _export_picker_open
    global _pending_goto, _pending_select_byte, _show_lsp_panel, _lsp_panel_tab

    proj = state.active_project
    if not proj:
        return

    pid = proj["id"]
    repo_path = str(proj.get("repo_path") or "")
    if _loaded_proj_id != pid:
        _loaded_proj_id = pid
        _open_tab_ids = []
        _loaded_note_id = ""
        _dirty = False

    all_tags = state.db.list_tags(pid)
    _filter_tag_flags = _sync_flags(_filter_tag_flags, len(all_tags))

    notes = state.db.list_notes(pid)
    notes_by_id = {n["id"]: n for n in notes}
    tasks = state.db.list_tasks(pid)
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

    if state.trigger_format_note:
        state.trigger_format_note = False
        if _loaded_note_id and _buf_content.strip():
            formatted = format_markdown(_buf_content)
            if formatted != _buf_content:
                _buf_content = formatted
                _dirty = True
                state.notify("Formatted Markdown document (LSP)", ui.Tone.SUCCESS)
            else:
                state.notify("Markdown is already formatted", ui.Tone.INFO)

    ctx = get_current_ui()
    vh = float(ctx.viewport_size.y)
    explorer_h = max(540.0, vh - 170.0)

    with (
        ui.scroll("notes_scroll", width=ui.FILL, height=ui.FILL),
        ui.column(width=ui.FILL, pad=28, gap=18, direction=state.direction),
    ):
        # --- Studio Header ---
        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=14, wrap=True):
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
                str(Path(repo_path or ".")),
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
            default_md = str(Path(repo_path or ".") / f"{_buf_title.strip().lower().replace(' ', '-') or 'note'}.md")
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
        with ui.row(width=ui.FILL, gap=24, align=ui.Align.START):
            # ================= LEFT: Organized Folder & Tag Explorer =================
            with ui.card(id="notes_explorer_card", width=300, height=explorer_h, pad=20, gap=14):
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
                                        if ui.nav_item(pn["title"], icon=ui.Icon.PIN, selected=is_sel) and not is_sel:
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

            # ================= RIGHT: Document Tabs, Toolbar, LSP, Editor & Live Preview =================
            active_note = notes_by_id.get(_loaded_note_id) if _loaded_note_id else None
            if active_note is None:
                with ui.card(width=ui.GROW(), height=explorer_h, pad=28, align=ui.Align.CENTER):
                    ui.empty_state(
                        "No Note Open",
                        description="Create a new Markdown note or choose a template on the left to start writing.",
                        icon=ui.Icon.FILE_TEXT,
                    )
            else:
                with ui.column(width=ui.GROW(), gap=14):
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
                        lsp_analysis = _compute_note_lsp_analysis(state, active_note, notes, tasks, repo_path)
                        diag_cnt = len(lsp_analysis.diagnostics)
                        hover_info = (
                            hover_at_cursor(
                                _buf_content,
                                _ed_cursor_byte,
                                current_note_id=_loaded_note_id,
                                note_file_path=str(active_note.get("file_path") or ""),
                                repo_path=repo_path,
                                project_notes=notes,
                                project_tasks=tasks,
                            )
                            if state.markdown_lsp_enabled and state.notes_mode != 2
                            else None
                        )
                        completions = (
                            complete_at_cursor(
                                _buf_content,
                                _ed_cursor_byte,
                                current_note_id=_loaded_note_id,
                                project_notes=notes,
                                project_tags=all_tags,
                                project_tasks=tasks,
                            )
                            if state.markdown_lsp_enabled and state.notes_mode != 2 and _use_code_editor and not has_rtl_chars(_buf_content)
                            else []
                        )

                        # F12 Go-to-Definition & Ctrl+Space Accept Top Completion
                        if state.markdown_lsp_enabled and state.notes_mode != 2:
                            if ctx.shortcut(ui.Mod.NONE, ui.Key.F12) and hover_info is not None:
                                if _navigate_hover_target(state, hover_info, notes_by_id, pid):
                                    notes = state.db.list_notes(pid)
                                    notes_by_id = {n["id"]: n for n in notes}
                                    active_note = notes_by_id.get(_loaded_note_id, active_note)
                            elif (
                                (ctx.shortcut(ui.Mod.CTRL, ui.Key.SPACE) or ctx.shortcut(ui.Mod.PRIMARY, ui.Key.SPACE))
                                and completions
                            ):
                                _accept_completion_item(state, pid, completions[0])
                                notes = state.db.list_notes(pid)
                                notes_by_id = {n["id"]: n for n in notes}

                        # 2) Formatting, File Action & Markdown LSP Toolbar
                        with ui.toolbar("notes_fmt_toolbar", style=ui.ToolbarStyle.GROUPED):
                            with ui.toolbar_group():
                                if ui.toolbar_primary(
                                    ui.Icon.CHECK,
                                    label=f"Save{'*' if _dirty else ''}",
                                    shortcut="Ctrl+S",
                                ):
                                    _flush_save(state)
                                    state.notify("Note saved to workspace database", ui.Tone.SUCCESS)

                                if ui.toolbar_button(ui.Icon.DOWNLOAD, tooltip="Sync to ~/.local/share/hibi/notes/*.md"):
                                    _flush_save(state, sync_disk=True)

                                if ui.toolbar_button(ui.Icon.EXTERNAL_LINK, tooltip="Export Note as Markdown (.md)"):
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
                                if ui.toolbar_button(label="[[]]", tooltip="Insert Wiki-Link (triggers LSP completion)"):
                                    _append_snippet("[[]]")

                            ui.toolbar_separator()
                            with ui.toolbar_group():
                                if ui.toolbar_button(ui.Icon.CHECK, label="Task", tooltip="Insert Checklist Item"):
                                    _append_snippet("- [ ] Action item\n")
                                if ui.toolbar_button(label="Table", tooltip="Markdown Table"):
                                    _append_snippet("| Column A | Column B |\n| --- | --- |\n| Value 1 | Value 2 |\n")
                                if ui.toolbar_button(ui.Icon.CODE, label="Format", tooltip="Format Markdown Document (Ctrl+Shift+F)"):
                                    formatted = format_markdown(_buf_content)
                                    if formatted != _buf_content:
                                        _buf_content = formatted
                                        _dirty = True
                                        state.notify("Formatted Markdown document", ui.Tone.SUCCESS)
                                    else:
                                        state.notify("Document is already cleanly formatted", ui.Tone.INFO)
                                lsp_lbl = f"LSP ({diag_cnt})" if diag_cnt > 0 else "LSP ✓"
                                lsp_tone = (
                                    ui.Tone.ACCENT
                                    if _show_lsp_panel
                                    else (ui.Tone.WARNING if diag_cnt > 0 else ui.Tone.NEUTRAL)
                                )
                                if ui.toolbar_button(
                                    ui.Icon.SPARKLES,
                                    label=lsp_lbl,
                                    tone=lsp_tone,
                                    tooltip="Toggle Markdown LSP Diagnostics & Document Symbols",
                                ):
                                    _show_lsp_panel = not _show_lsp_panel

                        # 3) Document Header + Progressive-Disclosure Properties & Wiki-Link Rename
                        note_deleted = False
                        saved_title = str(active_note.get("title") or "")
                        with ui.row(width=ui.FILL, gap=12, align=ui.Align.CENTER, wrap=True):
                            new_t = rtl_input("note_meta_title", _buf_title, placeholder="Note title", width=ui.GROW())
                            if new_t != _buf_title:
                                _buf_title = new_t
                                _dirty = True

                            if (
                                state.markdown_lsp_enabled
                                and saved_title.strip()
                                and _buf_title.strip()
                                and saved_title.strip() != _buf_title.strip()
                            ):
                                if ui.button(
                                    "Rename [[Links]]",
                                    icon=ui.Icon.REFRESH_CW,
                                    size=ui.ControlSize.SM,
                                    variant=ui.ButtonVariant.SECONDARY,
                                    tooltip=f"Update [[{saved_title}]] -> [[{_buf_title.strip()}]] across all project notes",
                                ):
                                    _flush_save(state)
                                    n_upd, l_upd = rename_wikilinks_across_project(state.db, pid, saved_title, _buf_title.strip())
                                    notes = state.db.list_notes(pid)
                                    notes_by_id = {n["id"]: n for n in notes}
                                    active_note = notes_by_id.get(_loaded_note_id, active_note)
                                    state.notify(
                                        f"Renamed {l_upd} wiki-link(s) across {n_upd} note(s)",
                                        ui.Tone.SUCCESS if l_upd else ui.Tone.INFO,
                                    )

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
                                with ui.row(width=ui.FILL, gap=12, align=ui.Align.CENTER, wrap=True):
                                    ui.muted("Folder:")
                                    new_f = rtl_input("note_meta_folder", _buf_folder, placeholder="Folder", width=170)
                                    if new_f != _buf_folder:
                                        _buf_folder = new_f
                                        _dirty = True

                                    with ui.id_scope("note_ed_engine_chip"):
                                        _use_code_editor = ui.chip("Monospace Code", _use_code_editor)
                                    with ui.id_scope("note_lsp_chip"):
                                        lsp_toggle = ui.chip("Markdown LSP", state.markdown_lsp_enabled)
                                        if lsp_toggle != state.markdown_lsp_enabled:
                                            state.set_markdown_lsp_enabled(lsp_toggle)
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
                                with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=10, wrap=True):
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
                            with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8, wrap=True):
                                with ui.column(width=ui.GROW()):
                                    draw_note_links(state, _loaded_note_id)
                                if ui.button("Knowledge Map", icon=ui.Icon.NOTEBOOK_PEN, size=ui.ControlSize.SM, variant=ui.ButtonVariant.GHOST):
                                    if _dirty:
                                        _flush_save(state)
                                    state.workspace_tab = 2
                                    state.current_view = "workspace"

                            # --- Live Markdown LSP Completion Strip (triggered at cursor: [[, ](#, #tag, @task, ```, /) ---
                            if completions:
                                _draw_lsp_completion_bar(state, pid, completions)

                            # --- Live Markdown LSP Hover & Go-to-Definition Card ---
                            if hover_info is not None:
                                _draw_lsp_hover_bar(state, hover_info, notes_by_id, pid)

                            # 4) Editor / Split / Reader Body (Clean Open Gap — No ui.split Divider Line!)
                            extra_bars = (
                                (80.0 if _show_note_props else 0.0)
                                + (220.0 if _show_lsp_panel else 0.0)
                                + (56.0 if completions else 0.0)
                                + (56.0 if hover_info is not None else 0.0)
                            )
                            ed_h = max(280.0, vh - 375.0 - extra_bars)
                            if state.notes_mode == 0:
                                _draw_markdown_input(_loaded_note_id, width=ui.FILL, height=ed_h)
                            elif state.notes_mode == 1:
                                with ui.row(width=ui.FILL, height=ed_h, gap=20, align=ui.Align.STRETCH):
                                    _draw_markdown_input(_loaded_note_id, width=ui.GROW(), height=ed_h)
                                    _draw_markdown_preview(state, _loaded_note_id, notes, width=ui.GROW(), height=ed_h)
                            else:
                                with ui.row(width=ui.FILL, height=ed_h, gap=20, align=ui.Align.STRETCH):
                                    _draw_markdown_preview(state, _loaded_note_id, notes, width=ui.GROW(), height=ed_h)
                                    headings = _extract_headings(_buf_content)
                                    if _show_outline and headings:
                                        with ui.card(width=255, height=ed_h, pad=18, gap=10):
                                            ui.heading("Outline", level=4)
                                            ui.separator()
                                            with ui.scroll("note_outline_sc", width=ui.FILL, height=ui.FILL):
                                                with ui.column(width=ui.FILL, gap=6):
                                                    for lvl, h_txt, h_ln in headings:
                                                        with ui.row(width=ui.FILL, pad_left=float((lvl - 1) * 10)):
                                                            with ui.id_scope(f"out_jmp_{h_ln}"):
                                                                if ui.button(
                                                                    f"{'• ' if lvl > 1 else ''}{h_txt[:26]}",
                                                                    size=ui.ControlSize.SM,
                                                                    variant=ui.ButtonVariant.GHOST,
                                                                    tooltip=f"Jump to line {h_ln} in Split Editor",
                                                                ):
                                                                    state.notes_mode = 1
                                                                    _pending_goto = (h_ln, 1)

                            # --- Collapsible Markdown LSP Diagnostics & Document Symbols Panel ---
                            if _show_lsp_panel and state.markdown_lsp_enabled:
                                _draw_lsp_inspector_panel(state, pid, lsp_analysis)

                            if _auto_save and _dirty:
                                _flush_save(state)

                            # 5) Studio Status Bar (with LSP status, cursor Ln/Col & issue count)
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
                                if state.markdown_lsp_enabled:
                                    srv = f"MD-LSP + {lsp_analysis.external_server}" if lsp_analysis.external_server else "MD-LSP"
                                    if diag_cnt > 0:
                                        ui.status_bar_text(f"⚡ {srv} · ⚠ {diag_cnt} issue(s)", tone=ui.Tone.WARNING)
                                    else:
                                        ui.status_bar_text(f"⚡ {srv} · ✓ Clean", tone=ui.Tone.SUCCESS)
                                ui.status_bar_spacer()
                                if _use_code_editor and state.notes_mode != 2 and not has_rtl_chars(_buf_content):
                                    ui.status_bar_text(f"Ln {_ed_line}, Col {_ed_col}")
                                ui.status_bar_text(f"{words} words · {lines_cnt} lines · ~{read_mins} min read")


def _accept_completion_item(state: HibiState, pid: str, item: MarkdownCompletionItem) -> None:
    global _buf_content, _dirty, _pending_select_byte
    if item.create_note_title:
        existing = [
            n for n in state.db.list_notes(pid)
            if str(n.get("title") or "").strip().casefold() == item.create_note_title.casefold()
        ]
        if not existing:
            state.db.add_note(
                pid,
                title=item.create_note_title,
                folder=_buf_folder or "General",
                content=f"# {item.create_note_title}\n\n",
                tags=[],
            )
            state.notify(f"Created linked note '{item.create_note_title}'", ui.Tone.SUCCESS)

    new_txt, new_cursor_b = apply_completion(_buf_content, item)
    _buf_content = new_txt
    _dirty = True
    _pending_select_byte = new_cursor_b


def _draw_lsp_completion_bar(state: HibiState, pid: str, items: list[MarkdownCompletionItem]) -> None:
    with ui.card(id="notes_lsp_completions_card", width=ui.FILL, pad=10, gap=8, border_color=ui.Color.ACCENT):
        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8, wrap=True):
            ui.icon(ui.Icon.SPARKLES, size=15, color=ui.Color.ACCENT)
            ui.badge("LSP Complete", tone=ui.Tone.ACCENT)
            for idx, item in enumerate(items[:6]):
                with ui.id_scope(f"md_cmp_{idx}_{item.label}"):
                    if ui.button(
                        item.label[:30],
                        size=ui.ControlSize.SM,
                        variant=ui.ButtonVariant.SECONDARY if idx == 0 else ui.ButtonVariant.OUTLINE,
                        tooltip=f"{item.detail}  (Click or Ctrl+Space for first)",
                    ):
                        _accept_completion_item(state, pid, item)
            ui.spacer()
            ui.muted("Ctrl+Space accepts first · type [[, ](#, #tag, @task, ```, or /")


def _draw_lsp_hover_bar(
    state: HibiState,
    hover: MarkdownHoverInfo,
    notes_by_id: dict[str, dict],
    pid: str,
) -> None:
    is_missing = bool(hover.missing_note_title)
    with ui.card(
        id="notes_lsp_hover_card",
        width=ui.FILL,
        pad=10,
        gap=6,
        border_color=ui.Color.WARNING if is_missing else ui.Color.BORDER,
        muted=True,
    ):
        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=10, wrap=True):
            ui.badge("LSP Hover", tone=ui.Tone.WARNING if is_missing else ui.Tone.INFO)
            ui.label(hover.title)
            ui.muted(f"— {hover.subtitle}")
            if hover.body:
                ui.muted(f"· {hover.body[:78]}")
            ui.spacer()
            with ui.id_scope("lsp_hover_actions"):
                if is_missing:
                    if ui.button(
                        f"Create '{hover.missing_note_title[:22]}'",
                        icon=ui.Icon.PLUS,
                        size=ui.ControlSize.SM,
                        variant=ui.ButtonVariant.PRIMARY,
                    ):
                        _navigate_hover_target(state, hover, notes_by_id, pid)
                elif hover.target_note_id or hover.kind == "url":
                    btn_lbl = "Jump to Section (F12)" if hover.target_note_id == _loaded_note_id else "Open Definition (F12)"
                    if hover.kind == "url":
                        btn_lbl = "Open URL"
                    if ui.button(
                        btn_lbl,
                        icon=ui.Icon.EXTERNAL_LINK,
                        size=ui.ControlSize.SM,
                        variant=ui.ButtonVariant.OUTLINE,
                    ):
                        _navigate_hover_target(state, hover, notes_by_id, pid)


def _draw_lsp_inspector_panel(state: HibiState, pid: str, analysis: MarkdownDocumentAnalysis) -> None:
    global _lsp_panel_tab, _buf_content, _dirty, _pending_goto, _show_lsp_panel
    diags = analysis.diagnostics
    syms = analysis.symbols

    with ui.card(id="notes_lsp_inspector_card", width=ui.FILL, pad=16, gap=10):
        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=12, wrap=True):
            ui.icon(ui.Icon.SPARKLES, size=17, color=ui.Color.ACCENT)
            _lsp_panel_tab = ui.segmented(
                "notes_lsp_panel_tabs",
                [f"Diagnostics ({len(diags)})", f"Document Symbols ({len(syms)})"],
                _lsp_panel_tab,
            )
            if analysis.external_server:
                ui.badge(f"stdio: {analysis.external_server}", tone=ui.Tone.SUCCESS)
            else:
                ui.badge("Built-in Workspace MD-LSP", tone=ui.Tone.ACCENT)
            ui.spacer()
            if ui.icon_button(ui.Icon.X, tooltip="Close LSP Panel"):
                _show_lsp_panel = False

        with ui.scroll("notes_lsp_panel_scroll", width=ui.FILL, height=150.0):
            with ui.column(width=ui.FILL, gap=6):
                if _lsp_panel_tab == 0:
                    if not diags:
                        ui.muted("✓ Zero Markdown diagnostics — all links, headings, code fences, and tables are valid.")
                    else:
                        for idx, d in enumerate(diags):
                            tone = (
                                ui.Tone.DANGER
                                if d.severity == DiagnosticSeverity.ERROR
                                else (ui.Tone.WARNING if d.severity == DiagnosticSeverity.WARNING else ui.Tone.INFO)
                            )
                            with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8, wrap=True):
                                ui.badge(f"L{d.line}:{d.column}", tone=tone)
                                ui.label(d.message)
                                ui.muted(f"[{d.code}]")
                                ui.spacer()
                                with ui.id_scope(f"lsp_diag_act_{idx}_{d.line}"):
                                    if d.quick_fix_kind == "create_note" and d.quick_fix_arg:
                                        if ui.button(
                                            f"+ Create '{d.quick_fix_arg[:18]}'",
                                            size=ui.ControlSize.SM,
                                            variant=ui.ButtonVariant.SECONDARY,
                                        ):
                                            state.db.add_note(
                                                pid,
                                                title=d.quick_fix_arg,
                                                folder=_buf_folder or "General",
                                                content=f"# {d.quick_fix_arg}\n\n",
                                                tags=[],
                                            )
                                            state.notify(f"Created missing note '{d.quick_fix_arg}'", ui.Tone.SUCCESS)
                                    elif d.quick_fix_kind in ("close_fence", "fill_heading"):
                                        if ui.button("Quick Fix", size=ui.ControlSize.SM, variant=ui.ButtonVariant.SECONDARY):
                                            fixed = apply_quick_fix(_buf_content, d)
                                            if fixed is not None:
                                                _buf_content = fixed
                                                _dirty = True
                                    if ui.button("Jump", size=ui.ControlSize.SM, variant=ui.ButtonVariant.GHOST):
                                        if state.notes_mode == 2:
                                            state.notes_mode = 1
                                        _pending_goto = (d.line, d.column)
                else:
                    if not syms:
                        ui.muted("No headings, code blocks, checklists, or wiki-links in this document yet.")
                    else:
                        for idx, s in enumerate(syms):
                            indent = float(max(0, s.level - 1) * 12) if s.kind == "heading" else 0.0
                            badge_tone = (
                                ui.Tone.ACCENT
                                if s.kind == "heading"
                                else (ui.Tone.INFO if s.kind == "wikilink" else ui.Tone.NEUTRAL)
                            )
                            with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8, pad_left=indent):
                                ui.badge(s.detail or s.kind, tone=badge_tone)
                                ui.label(s.name)
                                ui.spacer()
                                ui.muted(f"L{s.line}")
                                with ui.id_scope(f"lsp_sym_jmp_{idx}_{s.line}"):
                                    if ui.button("Go", size=ui.ControlSize.SM, variant=ui.ButtonVariant.GHOST):
                                        if state.notes_mode == 2:
                                            state.notes_mode = 1
                                        _pending_goto = (s.line, s.column)


def _draw_markdown_input(note_id: str, width: ui.SizeLike = ui.FILL, height: float = 420.0) -> None:
    global _buf_content, _dirty, _ed_cursor_byte, _ed_line, _ed_col, _ed_focused
    global _pending_goto, _pending_select_byte
    # Automatically use shaped rtl_textarea whenever Persian/Arabic text is present so letters always join
    if _use_code_editor and not has_rtl_chars(_buf_content):
        ce_id = f"note_ce_{note_id}"
        ed_res = ui.code_editor(
            ce_id,
            _buf_content,
            lang="markdown",
            width=width,
            height=height,
        )
        if ed_res.changed and ed_res.text != _buf_content:
            _buf_content = ed_res.text
            _dirty = True
        _ed_cursor_byte = int(ed_res.cursor)
        _ed_line = max(1, int(ed_res.line))
        _ed_col = max(1, int(ed_res.column))
        _ed_focused = bool(ed_res.focused)

        if _pending_goto is not None:
            ln, col = _pending_goto
            ui.code_editor_goto(ce_id, max(1, ln), max(1, col))
            _pending_goto = None
        if _pending_select_byte is not None:
            pos = max(0, min(len(_buf_content.encode("utf-8")), _pending_select_byte))
            ui.code_editor_select(ce_id, pos, pos)
            _pending_select_byte = None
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


def _draw_markdown_preview(
    state: HibiState,
    note_id: str,
    notes: list[dict],
    width: ui.SizeLike = ui.FILL,
    height: float = 420.0,
) -> None:
    global _buf_content, _dirty, _pending_goto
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
                    lnk = md_res.link.strip()
                    if lnk.startswith("#"):
                        h_map = extract_heading_map(_buf_content)
                        slug = slugify_heading(lnk[1:])
                        hit = h_map.get(lnk[1:].lower()) or h_map.get(slug)
                        if hit:
                            if state.notes_mode == 2:
                                state.notes_mode = 1
                            _pending_goto = (hit[0], 1)
                    else:
                        stem_cf = Path(lnk).stem.casefold()
                        matched = next(
                            (
                                n for n in notes
                                if str(n.get("title") or "").strip().casefold() in (lnk.casefold(), stem_cf)
                            ),
                            None,
                        )
                        if matched is not None and not lnk.startswith(("http://", "https://", "mailto:")):
                            if _dirty and _loaded_note_id:
                                _flush_save(state)
                            _load_note_into_buffer(matched)
                        else:
                            ui.open_url(lnk)
