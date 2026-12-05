"""Daily Workspace: review, recurring work, linked knowledge and integrations."""
from __future__ import annotations

from collections import deque
from datetime import date, timedelta
from pathlib import Path
import json

import nexa as ui
from nexa._context_var import get_current_ui

from ..db import compute_markdown_checklist, parse_iso_date
from ..integrations import fetch_pull_requests, snapshot
from ..i18n import rtl_input
from ..markdown_view import render_markdown, resolve_wikilink_note
from ..state import HibiState

_quick = ''
_habit_title = ''
_cadence = 0
_import_path = ''
_import_picker_open = False
_task_index = 0
_note_index = 0
_graph_mode = 0
_graph_top_down = False
_node_views: dict[str, ui.NodeView] = {}
_node_grid_toggle = ui.CanvasToggle(ui.Icon.GRID_3X3, label='Grid', on=True)
_node_pos_cache: dict[str, dict[str, list[float]]] = {}
_last_ne_selected: dict[str, set[str]] = {}
_github_future = None
_github_project = ''
_github_results: dict[str, list] = {}
_github_error = ''


def _open_note(state: HibiState, nid: str) -> None:
    state.selected_note_id = nid
    state.current_view = 'notes'


def _open_task(state: HibiState, tid: str) -> None:
    state.selected_task_id = tid
    state.tasks_tab = 0
    state.current_view = 'tasks'


def _daily(state: HibiState, pid: str) -> None:
    global _quick
    day = parse_iso_date(state.workspace_day, date.today())
    state.workspace_day = day.isoformat()

    with ui.card(width=ui.FILL, pad=18, gap=12):
        with ui.row(width=ui.FILL, gap=10, align=ui.Align.CENTER, wrap=True):
            ui.icon(ui.Icon.CALENDAR, size=18, color=ui.Color.ACCENT)
            if ui.icon_button(ui.Icon.CHEVRON_LEFT, tooltip='Previous day'):
                day = day - timedelta(days=1)
                state.workspace_day = day.isoformat()
            picked_ui = ui.date_picker('review_day_dp', ui.Date(day.year, day.month, day.day), width=170)
            try:
                picked_py = date(int(picked_ui.year), int(picked_ui.month), int(picked_ui.day))
            except ValueError:
                picked_py = day
            if picked_py != day:
                day = picked_py
                state.workspace_day = day.isoformat()
            if ui.icon_button(ui.Icon.CHEVRON_RIGHT, tooltip='Next day'):
                day = day + timedelta(days=1)
                state.workspace_day = day.isoformat()
            if ui.button('Today', variant=ui.ButtonVariant.GHOST):
                day = date.today()
                state.workspace_day = day.isoformat()
            ui.spacer()
            if ui.button('Open daily journal', icon=ui.Icon.FILE_TEXT, variant=ui.ButtonVariant.PRIMARY):
                _open_note(state, state.workspace.save_review(pid, day, commits=state.git_stats.recent_commits))
            if ui.button('Weekly digest', icon=ui.Icon.NOTEBOOK_PEN, variant=ui.ButtonVariant.SECONDARY):
                _open_note(state, state.workspace.save_review(pid, day, weekly=True, commits=state.git_stats.recent_commits))

    with ui.card(width=ui.FILL, pad=20, gap=12):
        ui.heading('Capture the next small step', level=3)
        with ui.row(width=ui.FILL, gap=10, align=ui.Align.CENTER):
            _quick = rtl_input(
                'workspace_quick',
                _quick,
                width=ui.GROW(),
                clearable=True,
                placeholder='Buy milk tomorrow !high #errand',
            )
            if ui.button('Add task', icon=ui.Icon.PLUS, variant=ui.ButtonVariant.PRIMARY) and _quick.strip():
                tid = state.workspace.quick_add(pid, _quick)
                _quick = ''
                state.selected_task_id = tid
                state.notify('Task captured', ui.Tone.SUCCESS)
        ui.muted('Dates: today · tomorrow · next monday · YYYY-MM-DD · Priorities: !low / !medium / !high / !urgent · Tags: #name')

    with ui.card(width=ui.FILL, pad=20, gap=12):
        ui.heading('When you focus', level=3)
        ui.muted('Last 90 days · hours attributed to log timestamp (not inferred session start). Monday–Sunday, 00–23h.')
        grid = state.workspace.hourly_activity(pid)
        flat_vals = [v for row in grid for v in row]
        ui.heatmap(
            'hourly_productivity',
            flat_vals,
            7,
            24,
            row_labels=['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'],
            col_labels=[f'{i:02d}' if i % 3 == 0 else '' for i in range(24)],
            min_value=0.0,
            max_value=max(0.25, max(flat_vals, default=0.0)),
            color=state.work_heatmap_display_color,
            format='%.2f',
            cell=22,
            width=ui.FILL,
        )

    with ui.card(width=ui.FILL, pad=20, gap=12):
        rev_res = render_markdown(
            'daily_review',
            state.workspace.review(pid, day, day, state.git_stats.recent_commits),
            width=ui.FILL,
            direction=state.direction,
        )
        if rev_res.link:
            if rev_res.link.startswith('task:'):
                _open_task(state, rev_res.link[5:].strip())
            elif rev_res.is_wikilink or rev_res.link.startswith('wikilink:'):
                matched, _ = resolve_wikilink_note(rev_res.link, state.db.list_notes(pid))
                if matched is not None:
                    _open_note(state, matched['id'])
            else:
                ui.open_url(rev_res.link)


def _habits(state: HibiState, pid: str) -> None:
    global _habit_title, _cadence, _task_index
    with ui.card(width=ui.FILL, pad=20, gap=12):
        ui.heading('Habits & streaks', level=3)
        with ui.row(width=ui.FILL, gap=10, align=ui.Align.CENTER):
            _habit_title = rtl_input(
                'habit_title',
                _habit_title,
                width=ui.GROW(),
                clearable=True,
                placeholder='Read, walk, practice Japanese (日本語)…',
            )
            _cadence = ui.segmented('habit_cadence', ['Daily', 'Weekly'], _cadence)
            if ui.button('Create habit', icon=ui.Icon.PLUS, variant=ui.ButtonVariant.PRIMARY):
                if _habit_title.strip():
                    state.workspace.add_habit(pid, _habit_title, ['daily', 'weekly'][_cadence])
                    _habit_title = ''
                    state.notify('Habit added', ui.Tone.SUCCESS)
        ui.muted('Check once per day; a weekly habit needs one check per ISO week. Today can still be pending without breaking yesterday’s streak.')
        habits = state.workspace.habits(pid)
        if not habits:
            ui.muted('No habits tracked yet — create a daily or weekly habit above.')
        for h in habits:
            streak, done = state.workspace.habit_stats(h)
            with ui.id_scope(f"hb_{h['id']}"):
                with ui.row(width=ui.FILL, gap=12, align=ui.Align.CENTER):
                    ui.badge('DONE' if done else h['cadence'].upper(), tone=ui.Tone.SUCCESS if done else ui.Tone.NEUTRAL)
                    ui.label(h['title'])
                    unit = ('week' if streak == 1 else 'weeks') if h['cadence'] == 'weekly' else ('day' if streak == 1 else 'days')
                    ui.badge(f'{streak} {unit}', tone=ui.Tone.ACCENT)
                    ui.spacer()
                    if ui.button(
                        'Undo check' if done else 'Check in',
                        icon=ui.Icon.ROTATE_CCW if done else ui.Icon.CHECK,
                        variant=ui.ButtonVariant.GHOST if done else ui.ButtonVariant.SECONDARY,
                    ):
                        if done and h['cadence'] == 'weekly':
                            monday = (date.today() - timedelta(days=date.today().weekday())).isoformat()
                            row = state.db.conn.execute(
                                'SELECT day FROM habit_checks WHERE habit_id=? AND day>=? ORDER BY day DESC LIMIT 1',
                                (h['id'], monday),
                            ).fetchone()
                            if row:
                                state.workspace.check_habit(h['id'], row['day'])
                        else:
                            state.workspace.check_habit(h['id'])

    tasks = state.db.list_tasks(pid)
    with ui.card(width=ui.FILL, pad=20, gap=12):
        ui.heading('Task rhythms & focus estimates', level=3)
        if not tasks:
            ui.muted('Create a task first.')
            return
        _task_index = min(max(0, _task_index), len(tasks) - 1)
        _task_index = ui.select('rhythm_task_sel', [t['title'] for t in tasks], _task_index, width=ui.FILL)
        task = tasks[_task_index]
        pref = state.workspace.preferences(task['id'])
        repeat = ['', 'daily', 'weekly']
        cur_rep_idx = repeat.index(pref['repeat']) if pref['repeat'] in repeat else 0
        with ui.row(width=ui.FILL, gap=14, align=ui.Align.CENTER, wrap=True):
            ui.label('Recurrence')
            ri = ui.segmented('task_repeat', ['Never repeat', 'Daily', 'Weekly'], cur_rep_idx)
            ui.spacer()
            if ui.button('Inspect Task', icon=ui.Icon.EXTERNAL_LINK, variant=ui.ButtonVariant.GHOST):
                _open_task(state, task['id'])
        est = int(round(ui.slider('Estimated pomodoros', float(pref['estimate']), 0.0, 20.0, step=1.0, show_value=True, format='%.0f', width=ui.FILL)))
        if repeat[ri] != pref['repeat'] or est != pref['estimate']:
            state.workspace.configure_task(task['id'], est, repeat[ri])
        actual = state.workspace.actual_pomodoros(task['id'])
        with ui.row(width=ui.FILL, gap=12, align=ui.Align.CENTER):
            ui.badge(f'Focus sessions: {actual} / {est if est > 0 else "unestimated"}', tone=ui.Tone.ACCENT)
            if est > 0:
                ui.progress(min(1.0, actual / float(est)), width=ui.GROW(), show_value=True)
        ui.muted('Completing a repeating task creates its next occurrence once. Reopening it does not create duplicates.')

        ui.separator()
        with ui.row(width=ui.FILL, gap=10, align=ui.Align.CENTER, wrap=True):
            ui.code(f'[task:{task["id"]}]')
            ui.copy_button('copy_task_ref', f'[task:{task["id"]}]')
            ui.muted('Include in a commit subject to link it here.')
            ui.spacer()
            if ui.button('Convert task to note', icon=ui.Icon.FILE_TEXT, variant=ui.ButtonVariant.SECONDARY):
                _open_note(state, state.workspace.task_to_note(task['id']))
        linked = state.workspace.linked_commits(task['id'], state.git_stats.recent_commits)
        for c in linked:
            with ui.row(width=ui.FILL, gap=8, align=ui.Align.CENTER):
                ui.code(c.sha)
                ui.label(c.subject)


def draw_note_links(state: HibiState, note_id: str) -> None:
    """Shared backlinks and outgoing links panel, used inside Notes Studio and Daily Workspace."""
    if not note_id or not state.active_project_id:
        return
    notes, edges, unresolved = state.workspace.relationships(state.active_project_id)
    by_id = {n['id']: n for n in notes}
    outgoing = [target for source, target in edges if source == note_id and target in by_id]
    incoming = [source for source, target in edges if target == note_id and source in by_id]
    missing = [target for source, target in unresolved if source == note_id]

    with ui.row(width=ui.FILL, gap=8, align=ui.Align.CENTER, wrap=True):
        ui.muted('Wiki links:')
        if not outgoing and not incoming and not missing:
            ui.muted('None yet — reference [[Another Note]] or [[Folder/Note|alias]] in saved Markdown.')
            return
        for idx, target in enumerate(outgoing):
            with ui.id_scope(f'wiki_out_{note_id}_{idx}_{target}'):
                if ui.button(f"→ {by_id[target]['title']}", variant=ui.ButtonVariant.OUTLINE, size=ui.ControlSize.SM):
                    state.selected_note_id = target
                    state.current_view = 'notes'
        for idx, source in enumerate(incoming):
            with ui.id_scope(f'wiki_in_{note_id}_{idx}_{source}'):
                if ui.button(f"← {by_id[source]['title']}", variant=ui.ButtonVariant.SECONDARY, size=ui.ControlSize.SM):
                    state.selected_note_id = source
                    state.current_view = 'notes'
        for target in missing:
            ui.badge(f'Unresolved [[{target}]]', tone=ui.Tone.WARNING)


def _auto_layout_notes(notes: list[dict], edges: list[tuple[str, str]]) -> dict[str, list[float]]:
    """Arrange notes into readable left-to-right topological columns."""
    ids = [n['id'] for n in notes]
    id_set = set(ids)
    out_adj: dict[str, list[str]] = {nid: [] for nid in ids}
    in_deg: dict[str, int] = {nid: 0 for nid in ids}
    for a, b in edges:
        if a in id_set and b in id_set and a != b and b not in out_adj[a]:
            out_adj[a].append(b)
            in_deg[b] += 1

    connected = [nid for nid in ids if out_adj[nid] or in_deg[nid] > 0]
    isolated = [nid for nid in ids if not out_adj[nid] and in_deg[nid] == 0]

    layer: dict[str, int] = {}
    roots = [nid for nid in connected if in_deg[nid] == 0]
    if not roots and connected:
        roots = [max(connected, key=lambda k: len(out_adj[k]) - in_deg[k])]

    queue = deque(roots)
    for r in roots:
        layer[r] = 0
    while queue:
        cur = queue.popleft()
        for nxt in out_adj[cur]:
            if nxt not in layer:
                layer[nxt] = min(5, layer[cur] + 1)
                queue.append(nxt)
    for nid in connected:
        if nid not in layer:
            layer[nid] = 0

    columns: dict[int, list[str]] = {}
    for nid in connected:
        columns.setdefault(layer[nid], []).append(nid)

    positions: dict[str, list[float]] = {}
    for col_idx in sorted(columns):
        for row_idx, nid in enumerate(columns[col_idx]):
            positions[nid] = [36.0 + col_idx * 276.0, 26.0 + row_idx * 130.0]

    base_y = (max((p[1] for p in positions.values()), default=-90.0) + 140.0) if positions else 26.0
    for idx, nid in enumerate(isolated):
        col_i = idx % 3
        row_i = idx // 3
        positions[nid] = [36.0 + col_i * 276.0, base_y + row_i * 126.0]
    return positions


def _get_project_positions(state: HibiState, pid: str, visible: list[dict], edges: list[tuple[str, str]]) -> dict[str, list[float]]:
    if pid not in _node_pos_cache:
        try:
            raw = json.loads(state.db.get_setting(f'graph_pos:{pid}', '{}'))
            _node_pos_cache[pid] = {
                str(k): [float(v[0]), float(v[1])]
                for k, v in raw.items()
                if isinstance(v, (list, tuple)) and len(v) == 2
            }
        except Exception:
            _node_pos_cache[pid] = {}
    saved = _node_pos_cache[pid]
    defaults = _auto_layout_notes(visible, edges)
    for n in visible:
        if n['id'] not in saved:
            saved[n['id']] = defaults[n['id']]
    return saved


def _knowledge(state: HibiState, pid: str) -> None:
    global _import_path, _import_picker_open, _note_index, _graph_mode, _graph_top_down
    with ui.card(width=ui.FILL, pad=20, gap=12):
        ui.heading('Bring your Markdown / Obsidian vault with you', level=3)
        with ui.row(width=ui.FILL, gap=10, align=ui.Align.CENTER):
            _import_path = rtl_input(
                'vault_folder',
                _import_path,
                placeholder='Path to an Obsidian vault or Markdown folder',
                clearable=True,
                width=ui.GROW(),
            )
            if ui.button('Browse', icon=ui.Icon.FOLDER, variant=ui.ButtonVariant.SECONDARY):
                _import_picker_open = True
            if ui.button('Import folder', icon=ui.Icon.DOWNLOAD, variant=ui.ButtonVariant.PRIMARY):
                if _import_path.strip():
                    added, skipped = state.workspace.import_folder(pid, Path(_import_path.strip()))
                    state.notify(f'Imported {added} · skipped {skipped} existing/oversized files', ui.Tone.SUCCESS)
        if _import_picker_open:
            res = ui.file_picker(
                'pick_vault_dir',
                _import_path or str(Path.home()),
                title='Select Obsidian Vault or Markdown Folder',
                folders=True,
            )
            if res.confirmed:
                _import_path = res.path
                _import_picker_open = False
            elif not res.open:
                _import_picker_open = False
        ui.muted('Recursive .md import, folder hierarchy preserved. Existing imported files are skipped; external vault files are never modified.')

    notes, edges, unresolved = state.workspace.relationships(pid)
    with ui.card(width=ui.FILL, pad=20, gap=14):
        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=10, wrap=True):
            ui.heading('Knowledge graph', level=3)
            ui.badge(f'{len(notes)} notes · {len(edges)} links', tone=ui.Tone.ACCENT)
            if unresolved:
                ui.badge(f'{len(unresolved)} unresolved', tone=ui.Tone.WARNING)
            ui.spacer()
            _graph_mode = ui.segmented(
                'knowledge_graph_mode',
                ['Node Canvas', 'Flow Graph', 'Link Flow & Map'],
                _graph_mode,
            )

        if not notes:
            ui.muted('Create or import notes to start linking.')
            return

        _note_index = min(max(0, _note_index), len(notes) - 1)
        visible = notes[:40]
        idx_by_id = {n['id']: i for i, n in enumerate(visible)}
        vis_edges = [
            (a, b)
            for a, b in dict.fromkeys(edges)
            if a in idx_by_id and b in idx_by_id and a != b
        ]
        out_counts: dict[str, int] = {n['id']: 0 for n in visible}
        in_counts: dict[str, int] = {n['id']: 0 for n in visible}
        unresolved_by_src: dict[str, int] = {n['id']: 0 for n in visible}
        for a, b in vis_edges:
            out_counts[a] += 1
            in_counts[b] += 1
        for src, _ in unresolved:
            if src in unresolved_by_src:
                unresolved_by_src[src] += 1

        ctx = get_current_ui()

        if _graph_mode == 0:
            # --- Mode 0: Interactive Pan/Zoom Node Editor + Floating Canvas Controls ---
            view = _node_views.setdefault(pid, ui.NodeView(24.0, 20.0, 1.0))
            pos_map = _get_project_positions(state, pid, visible, vis_edges)
            with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=10):
                ui.muted('Drag note cards to arrange spatially · drag from Links out → Backlinks to add a [[Wiki Link]].')
                ui.spacer()
                if ui.button('Reset layout', icon=ui.Icon.ROTATE_CCW, size=ui.ControlSize.SM, variant=ui.ButtonVariant.GHOST):
                    fresh = _auto_layout_notes(visible, vis_edges)
                    _node_pos_cache[pid] = fresh
                    pos_map = fresh
                    state.db.set_setting(f'graph_pos:{pid}', json.dumps(fresh))
                    view.x, view.y, view.zoom = 24.0, 20.0, 1.0

            xs = [pos_map[n['id']][0] for n in visible]
            ys = [pos_map[n['id']][1] for n in visible]
            bounds = ui.Rect(
                min(xs, default=0.0) - 24.0,
                min(ys, default=0.0) - 24.0,
                (max(xs, default=260.0) - min(xs, default=0.0)) + 260.0,
                (max(ys, default=140.0) - min(ys, default=0.0)) + 150.0,
            )

            moved_any = False
            cur_selected_ids: set[str] = set()
            with ui.column(width=ui.FILL, gap=0):
                with ctx.node_editor(
                    f'knowledge_node_editor_{pid}',
                    view,
                    width=ui.FILL,
                    height=440.0,
                    no_grid=not _node_grid_toggle.on,
                ) as ed:
                    if ed:
                        for i, n in enumerate(visible):
                            nid = n['id']
                            nx, ny = pos_map[nid]
                            n_icon = ui.Icon.PIN if n.get('pinned') else ui.Icon.FILE_TEXT
                            with ed.node(i + 1, nx, ny, n['title'][:26], width=228.0, icon=n_icon) as ns:
                                ed.input(10_000 + i, f'Backlinks ({in_counts[nid]})')
                                with ed.content():
                                    words = len((n.get('content') or '').split())
                                    chk = compute_markdown_checklist(n.get('content') or '')
                                    meta = f"{n['folder']} · {words}w"
                                    if chk is not None:
                                        meta += f' · ☑ {chk[0]}/{chk[1]}'
                                    ui.muted(meta)
                                ed.output(20_000 + i, f'Links out ({out_counts[nid]})')
                            if abs(ns.x - nx) > 0.5 or abs(ns.y - ny) > 0.5:
                                pos_map[nid] = [round(ns.x, 1), round(ns.y, 1)]
                                moved_any = True
                            if ns.selected:
                                cur_selected_ids.add(nid)
                        for e_idx, (src_id, dst_id) in enumerate(vis_edges):
                            ed.link(30_000 + e_idx, 20_000 + idx_by_id[src_id], 10_000 + idx_by_id[dst_id])
                ctx.canvas_controls(
                    f'knowledge_canvas_rail_{pid}',
                    view,
                    content=bounds,
                    toggles=[_node_grid_toggle],
                )

            if moved_any:
                state.db.set_setting(f'graph_pos:{pid}', json.dumps(pos_map))

            prev_sel = _last_ne_selected.get(pid, set())
            newly_sel = cur_selected_ids - prev_sel
            _last_ne_selected[pid] = cur_selected_ids
            if newly_sel:
                picked_nid = next(iter(newly_sel))
                if picked_nid in idx_by_id:
                    _note_index = idx_by_id[picked_nid]

            for pin_a, pin_b in ed.created_links:
                src_i = dst_i = -1
                if 20_000 <= pin_a < 20_000 + len(visible) and 10_000 <= pin_b < 10_000 + len(visible):
                    src_i, dst_i = pin_a - 20_000, pin_b - 10_000
                elif 20_000 <= pin_b < 20_000 + len(visible) and 10_000 <= pin_a < 10_000 + len(visible):
                    src_i, dst_i = pin_b - 20_000, pin_a - 10_000
                if 0 <= src_i < len(visible) and 0 <= dst_i < len(visible) and src_i != dst_i:
                    if state.workspace.add_wiki_link(visible[src_i]['id'], visible[dst_i]['id']):
                        state.notify(f"Linked [[{visible[dst_i]['title']}]]", ui.Tone.SUCCESS)

            for removed_lid in ed.removed_links:
                e_idx = removed_lid - 30_000
                if 0 <= e_idx < len(vis_edges):
                    src_id, dst_id = vis_edges[e_idx]
                    if state.workspace.remove_wiki_link(src_id, dst_id):
                        state.notify('Removed wiki-link', ui.Tone.INFO)

        elif _graph_mode == 1:
            # --- Mode 1: Native Dependency / Reference Flow Graph (ui.graph_view) ---
            with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=10):
                ui.muted('Click a node to inspect · double-click to open directly in Notes Studio.')
                ui.spacer()
                orient_idx = 1 if _graph_top_down else 0
                _graph_top_down = ui.segmented('knowledge_flow_dir', ['Left → Right', 'Top → Down'], orient_idx) == 1

            gv_nodes = []
            for i, n in enumerate(visible):
                nid = n['id']
                if i == _note_index or n.get('pinned'):
                    tone = 'accent'
                elif unresolved_by_src[nid] > 0:
                    tone = 'warning'
                elif compute_markdown_checklist(n.get('content') or '') is not None:
                    tone = 'success'
                elif out_counts[nid] + in_counts[nid] > 0:
                    tone = 'info'
                else:
                    tone = 'neutral'
                gv_nodes.append({
                    'label': n['title'][:28],
                    'detail': f"{n['folder']} · {out_counts[nid]} out · {in_counts[nid]} in",
                    'tone': tone,
                })
            gv_edges = [{'from': idx_by_id[a], 'to': idx_by_id[b]} for a, b in vis_edges]
            gv_res = ui.graph_view(
                f'knowledge_flow_graph_{pid}',
                gv_nodes,
                gv_edges,
                width=ui.FILL,
                height=350.0,
                top_down=_graph_top_down,
                selected=min(_note_index, len(visible) - 1),
            )
            if 0 <= gv_res.selected < len(visible) and gv_res.selected != _note_index:
                _note_index = gv_res.selected
            if 0 <= gv_res.activated < len(visible):
                _open_note(state, visible[gv_res.activated]['id'])

        else:
            # --- Mode 2: Reference Flow Sankey + Note Weight Treemap ---
            if vis_edges:
                ui.muted('Reference flow (outgoing notes → referenced notes) · click a bar or tile to select.')
                src_ids = list(dict.fromkeys(a for a, _ in vis_edges))
                dst_ids = list(dict.fromkeys(b for _, b in vis_edges))
                sk_labels = (
                    [f"{visible[idx_by_id[sid]]['title'][:22]} ↗" for sid in src_ids]
                    + [f"↘ {visible[idx_by_id[did]]['title'][:22]}" for did in dst_ids]
                )
                sk_owner_idx = [idx_by_id[sid] for sid in src_ids] + [idx_by_id[did] for did in dst_ids]
                src_pos = {sid: i for i, sid in enumerate(src_ids)}
                dst_pos = {did: len(src_ids) + i for i, did in enumerate(dst_ids)}
                sk_links = [ui.SankeyLink(src_pos[a], dst_pos[b], 1.0) for a, b in vis_edges]
                sk_clicked = ui.sankey(
                    f'knowledge_sankey_{pid}',
                    sk_labels,
                    sk_links,
                    width=ui.FILL,
                    height=205.0,
                    format='%.0f',
                )
                if 0 <= sk_clicked < len(sk_owner_idx):
                    _note_index = sk_owner_idx[sk_clicked]
            else:
                ui.muted('No wiki-links between notes yet — add [[Note Title]] or connect pins in Node Canvas to see reference flow.')

            ui.muted('Knowledge density map (sized by link degree & word count):')
            tm_items = [
                ui.VizItem(
                    n['title'][:24],
                    float(1 + 2 * (out_counts[n['id']] + in_counts[n['id']]) + max(1, len((n.get('content') or '').split()) // 80)),
                )
                for n in visible
            ]
            tm_clicked = ui.treemap(
                f'knowledge_treemap_{pid}',
                tm_items,
                width=ui.FILL,
                height=215.0,
                format='%.0f',
            )
            if 0 <= tm_clicked < len(visible):
                _note_index = tm_clicked

        with ui.row(width=ui.FILL, gap=10, align=ui.Align.CENTER):
            _note_index = ui.select('linked_note_sel', [n['title'] for n in notes], _note_index, width=ui.GROW())
            note = notes[_note_index]
            if ui.button('Open in Notes Studio', icon=ui.Icon.EXTERNAL_LINK, variant=ui.ButtonVariant.SECONDARY):
                _open_note(state, note['id'])

        draw_note_links(state, note['id'])

        with ui.row(width=ui.FILL, gap=10, align=ui.Align.CENTER, wrap=True):
            if ui.button('Checklist → tasks', icon=ui.Icon.CHECK, variant=ui.ButtonVariant.PRIMARY):
                count = state.workspace.checklist_to_tasks(note['id'])
                state.notify(f'Created {count} task(s)', ui.Tone.SUCCESS)
            if ui.button('Sync task status → checklist', icon=ui.Icon.REFRESH_CW, variant=ui.ButtonVariant.SECONDARY):
                state.workspace.sync_checklist(note['id'])
                state.notify('Checklist updated from linked tasks', ui.Tone.SUCCESS)
        ui.muted('Conversion reads saved notes. Repeated conversion skips already-linked lines; syncing skips lines whose titles changed.')


def _connections(state: HibiState, pid: str) -> None:
    global _github_future, _github_project, _github_error
    proj = state.active_project or {}
    with ui.card(width=ui.FILL, pad=20, gap=12):
        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=10):
            ui.icon(ui.Icon.GIT_BRANCH, size=18, color=ui.Color.ACCENT)
            ui.heading('GitHub · Open Pull Requests & CI', level=3)
            ui.spacer()
            if ui.button('Refresh pull requests', icon=ui.Icon.REFRESH_CW, disabled=_github_future is not None):
                _github_future = fetch_pull_requests(proj.get('github_url', ''))
                _github_project = pid
                _github_error = ''
        ui.muted('Read-only, explicit opt-in. Uses authenticated GitHub CLI (gh) on this machine; no token is stored in Hibi.')
        if _github_future is not None and _github_future.done():
            try:
                _github_results[_github_project] = json.loads(_github_future.result())
                _github_error = ''
            except Exception as exc:
                _github_error = str(exc)
            _github_future = None
        if _github_future is not None:
            get_current_ui().request_wakeup(0.2)
            ui.muted('Loading pull requests from GitHub…')
        if _github_error:
            ui.alert('GitHub request failed', description=_github_error, tone=ui.Tone.WARNING)
        prs = _github_results.get(pid, [])
        for pr in prs:
            with ui.id_scope(f"gh_pr_{pr['number']}"):
                with ui.card(width=ui.FILL, pad=14, gap=8):
                    with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8, wrap=True):
                        ui.badge(f"#{pr['number']}", tone=ui.Tone.ACCENT)
                        if pr.get('isDraft'):
                            ui.badge('Draft', tone=ui.Tone.NEUTRAL)
                        if pr.get('headRefName'):
                            ui.code(pr['headRefName'])
                        ui.label(pr.get('title', ''))
                        ui.spacer()
                        if pr.get('url') and ui.button('Open PR', icon=ui.Icon.EXTERNAL_LINK, variant=ui.ButtonVariant.GHOST):
                            ui.open_url(pr['url'])
                    checks = pr.get('statusCheckRollup') or []
                    summary = ' · '.join(
                        f'{c.get("name") or c.get("context") or "CI"}: {c.get("conclusion") or c.get("state") or c.get("status") or "pending"}'
                        for c in checks
                    )
                    ui.muted(summary or 'No CI checks reported')

    with ui.card(width=ui.FILL, pad=20, gap=12):
        ui.heading('Local backups & deliberate sync', level=3)
        enabled = state.db.get_setting('auto_backup', '0') == '1'
        new_enabled = ui.checkbox('Daily automatic SQLite backups (retain last 14 snapshots)', enabled)
        if new_enabled != enabled:
            state.db.set_setting('auto_backup', '1' if new_enabled else '0')
        ui.muted(f'Backup folder: {state.db.path.parent / "backups"}')
        with ui.row(width=ui.FILL, gap=10, align=ui.Align.CENTER):
            if ui.button('Back up SQLite snapshot now', icon=ui.Icon.DOWNLOAD, variant=ui.ButtonVariant.SECONDARY):
                target = snapshot(
                    state.db,
                    state.db.path.parent / 'backups' / f'manual-{date.today().isoformat()}.sqlite3',
                )
                state.notify(f'Backup saved: {target}', ui.Tone.SUCCESS)
        render_markdown(
            'sync_instructions',
            '''**Private Git snapshot exchange** (explicit single-writer; no live SQLite merging):

1. Create or clone a separate **private** Git repository.
2. `hibi sync /path/to/private-repo push` to publish a consistent SQLite snapshot.
3. On another machine: `hibi sync /path/to/private-repo pull`.
4. Close Hibi everywhere, then `hibi restore /path/to/private-repo/hibi.sqlite3 --yes`.

Snapshots include notes and local project paths — only push to a private repository you control. Restore always saves a `.before-restore` safety copy first.''',
            width=ui.FILL,
            direction=state.direction,
        )
        ui.separator()
        ui.heading('Global quick capture & CLI', level=4)
        ui.muted('Tray & global hotkey (Ctrl+Alt+H on X11/Windows/macOS): install pystray Pillow pynput and run hibi tray. On Wayland, bind hibi capture in your desktop shortcut settings.')
        ui.muted('Headless CLI: hibi add "Buy milk tomorrow !high #errand" · hibi start [task-id] · hibi stop · hibi status · hibi journal · hibi digest.')


def draw_workspace(state: HibiState) -> None:
    pid = state.active_project_id
    if not pid:
        return
    with ui.scroll('workspace_scroll', width=ui.FILL, height=ui.FILL):
        with ui.column(width=ui.FILL, pad=28, gap=20, direction=state.direction):
            with ui.column(width=ui.FILL, gap=4):
                ui.heading('Daily Workspace · 日々', level=1)
                ui.muted('Reflect on each day, keep streaks & task rhythms, link notes, and manage snapshots.')
            state.workspace_tab = min(max(0, state.workspace_tab), 3)
            state.workspace_tab = ui.tabs(
                'workspace_sections',
                ['Day in review', 'Habits & focus', 'Linked knowledge', 'Connections & backup'],
                state.workspace_tab,
            )
            try:
                [_daily, _habits, _knowledge, _connections][state.workspace_tab](state, pid)
            except (ValueError, OSError, RuntimeError) as exc:
                ui.alert('Could not complete action', description=str(exc), tone=ui.Tone.WARNING)
