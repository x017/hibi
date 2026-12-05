from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import threading
import time
from typing import Any, Optional
from urllib.parse import unquote, urlparse


class DiagnosticSeverity:
    ERROR = 1
    WARNING = 2
    INFORMATION = 3
    HINT = 4


@dataclass(frozen=True)
class MarkdownDiagnostic:
    line: int          # 1-based line number
    column: int        # 1-based character column
    end_column: int    # 1-based end column (inclusive/exclusive display span)
    severity: int
    code: str
    message: str
    source: str = "hibi-md-lsp"
    quick_fix_kind: str = ""
    quick_fix_arg: str = ""


@dataclass(frozen=True)
class MarkdownCompletionItem:
    label: str
    insert_text: str
    kind: str          # "wikilink" | "heading" | "tag" | "task" | "lang" | "snippet"
    detail: str
    replace_start_byte: int
    replace_end_byte: int
    score: int = 0
    create_note_title: str = ""


@dataclass(frozen=True)
class MarkdownSymbol:
    name: str
    kind: str          # "heading" | "code" | "checklist" | "wikilink"
    level: int         # 1..6 for headings, 0 otherwise
    line: int          # 1-based line
    column: int        # 1-based col
    anchor: str = ""
    detail: str = ""


@dataclass(frozen=True)
class MarkdownHoverInfo:
    title: str
    subtitle: str
    body: str
    kind: str          # "wikilink" | "anchor" | "file" | "tag" | "task" | "url"
    target_note_id: str = ""
    target_line: int = 0
    target_file: str = ""
    missing_note_title: str = ""


@dataclass
class MarkdownDocumentAnalysis:
    diagnostics: list[MarkdownDiagnostic] = field(default_factory=list)
    symbols: list[MarkdownSymbol] = field(default_factory=list)
    headings_by_slug: dict[str, tuple[int, str]] = field(default_factory=dict)
    external_server: str = ""
    external_active: bool = False


_HEADING_RE = re.compile(r"^(#{1,6})([ \t]+(.*?))?[ \t]*#*[ \t]*$")
_FENCE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})([^`~]*)$")
_WIKILINK_RE = re.compile(r"\[\[([^\[\]\n]+)\]\]")
_MD_LINK_RE = re.compile(r"(!?)\[([^\[\]\n]*)\]\(([^()\n]*)\)")
_UNCLOSED_LINK_RE = re.compile(r"\[[^\[\]\n]+\]\([^()\n]*$")
_INLINE_TAG_RE = re.compile(r"(?:^|(?<=[\s(]))#([A-Za-z0-9_\-\u0600-\u06FF\u3040-\u30FF\u4E00-\u9FFF]+)")
_TASK_COMMENT_RE = re.compile(r"<!--\s*task:([A-Za-z0-9_\-]+)\s*-->")
_TASK_BRACKET_RE = re.compile(r"\[task:([A-Za-z0-9_\-]+)\]")
_CHECKLIST_RE = re.compile(r"^([ \t]*[-*+])[ \t]+\[([ xX])\][ \t]*(.*)$")
_TABLE_SEP_CELL_RE = re.compile(r"^:?-{2,}:?$")

COMMON_CODE_LANGUAGES: tuple[tuple[str, str], ...] = (
    ("python", "Python script / snippet"),
    ("bash", "Shell / terminal commands"),
    ("typescript", "TypeScript"),
    ("javascript", "JavaScript"),
    ("rust", "Rust"),
    ("go", "Go"),
    ("json", "JSON document"),
    ("yaml", "YAML configuration"),
    ("toml", "TOML configuration"),
    ("sql", "SQL query"),
    ("markdown", "Nested Markdown"),
    ("diff", "Unified Git diff"),
    ("html", "HTML markup"),
    ("css", "CSS stylesheet"),
    ("c", "C source"),
    ("cpp", "C++ source"),
)

EXTERNAL_LSP_CANDIDATES: tuple[tuple[str, list[str]], ...] = (
    ("marksman", ["marksman", "server"]),
    ("markdown-oxide", ["markdown-oxide"]),
    ("remark-language-server", ["remark-language-server", "--stdio"]),
    ("zk", ["zk", "lsp"]),
)


def byte_offset_to_char_index(text: str, byte_offset: int) -> int:
    """Convert a UTF-8 byte offset from ``ui.code_editor`` to a Python ``str`` index."""
    if byte_offset <= 0 or not text:
        return 0
    raw = text.encode("utf-8")
    if byte_offset >= len(raw):
        return len(text)
    # Step back at most 3 bytes if byte_offset lands mid-codepoint.
    for trim in range(4):
        idx = max(0, byte_offset - trim)
        try:
            return len(raw[:idx].decode("utf-8"))
        except UnicodeDecodeError:
            continue
    return len(raw[:byte_offset].decode("utf-8", errors="ignore"))


def char_index_to_byte_offset(text: str, char_index: int) -> int:
    """Convert a Python ``str`` index into a UTF-8 byte offset."""
    if char_index <= 0 or not text:
        return 0
    return len(text[:char_index].encode("utf-8"))


def slugify_heading(title: str) -> str:
    """Convert a Markdown heading title into a GFM/Marksman-compatible anchor slug."""
    cleaned = re.sub(r"`([^`]*)`", r"\1", title)
    cleaned = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", cleaned)
    cleaned = re.sub(r"[*_~]+", "", cleaned).strip().lower()
    cleaned = re.sub(r"[^\w\s\-]", "", cleaned, flags=re.UNICODE)
    cleaned = re.sub(r"[\s]+", "-", cleaned)
    return cleaned.strip("-")


def _mask_inline_code(line: str) -> str:
    """Replace inline ``code`` spans with equal-length spaces so regex offsets stay exact."""
    if "`" not in line:
        return line
    chars = list(line)
    i = 0
    n = len(chars)
    while i < n:
        if chars[i] == "`":
            tick_len = 1
            while i + tick_len < n and chars[i + tick_len] == "`":
                tick_len += 1
            closer = "`" * tick_len
            end = line.find(closer, i + tick_len)
            if end != -1:
                for k in range(i, end + tick_len):
                    chars[k] = " "
                i = end + tick_len
                continue
            i += tick_len
        else:
            i += 1
    return "".join(chars)


def _split_table_cells(line: str) -> Optional[list[str]]:
    stripped = line.strip()
    if "|" not in stripped:
        return None
    if not (stripped.startswith("|") and stripped.endswith("|") and len(stripped) >= 3):
        return None
    inner = stripped[1:-1]
    # Unescaped pipe split
    cells = [c.strip() for c in re.split(r"(?<!\\)\|", inner)]
    return cells if len(cells) >= 1 else None


def _parse_wikilink_inner(raw_inner: str) -> tuple[str, str, str]:
    """Parse ``Target#Heading|Alias`` into ``(target_title, heading_part, alias)``."""
    target_and_anchor, _, alias = raw_inner.partition("|")
    target_title, _, heading_part = target_and_anchor.partition("#")
    return target_title.strip(), heading_part.strip(), alias.strip()


def extract_heading_map(text: str) -> dict[str, tuple[int, str]]:
    """Return ``{slug: (line_1based, raw_title)}`` outside fenced code blocks."""
    result: dict[str, tuple[int, str]] = {}
    slug_counts: dict[str, int] = {}
    in_fence = False
    fence_char = ""
    fence_len = 0

    for line_no, raw_line in enumerate(text.splitlines(), start=1):
        m_fence = _FENCE_RE.match(raw_line)
        if m_fence:
            marker = m_fence.group(1)
            if not in_fence:
                in_fence = True
                fence_char = marker[0]
                fence_len = len(marker)
                continue
            if marker[0] == fence_char and len(marker) >= fence_len and not m_fence.group(2).strip():
                in_fence = False
                continue
        if in_fence:
            continue
        m_h = _HEADING_RE.match(raw_line)
        if not m_h:
            continue
        h_title = (m_h.group(3) or "").strip()
        if not h_title:
            continue
        base_slug = slugify_heading(h_title)
        if not base_slug:
            continue
        seen = slug_counts.get(base_slug, 0)
        slug_counts[base_slug] = seen + 1
        eff_slug = base_slug if seen == 0 else f"{base_slug}-{seen}"
        result[eff_slug] = (line_no, h_title)
    return result


def analyze_markdown(
    text: str,
    *,
    current_note_id: str = "",
    note_file_path: str = "",
    repo_path: str = "",
    project_notes: Optional[list[dict[str, Any]]] = None,
    project_tasks: Optional[list[dict[str, Any]]] = None,
) -> MarkdownDocumentAnalysis:
    """Run full in-process Markdown LSP diagnostics and symbol extraction."""
    notes = project_notes or []
    tasks = project_tasks or []
    notes_by_norm_title: dict[str, dict[str, Any]] = {}
    for n in notes:
        t_norm = str(n.get("title") or "").strip().casefold()
        if t_norm and (t_norm not in notes_by_norm_title or n.get("id") == current_note_id):
            notes_by_norm_title[t_norm] = n

    task_ids = {str(t.get("id") or "") for t in tasks if t.get("id")}

    diagnostics: list[MarkdownDiagnostic] = []
    symbols: list[MarkdownSymbol] = []
    headings_by_slug: dict[str, tuple[int, str]] = {}
    slug_first_line: dict[str, int] = {}
    slug_counts: dict[str, int] = {}

    lines = text.splitlines()
    in_fence = False
    fence_char = ""
    fence_len = 0
    fence_open_line = 0
    prev_heading_level = 0

    # First pass: fences + headings + symbols (so forward #anchor links resolve cleanly)
    fence_ranges: list[tuple[int, int]] = []
    for line_no, raw_line in enumerate(lines, start=1):
        m_fence = _FENCE_RE.match(raw_line)
        if m_fence:
            marker = m_fence.group(1)
            info = m_fence.group(2).strip()
            if not in_fence:
                in_fence = True
                fence_char = marker[0]
                fence_len = len(marker)
                fence_open_line = line_no
                lang_lbl = info.split()[0] if info else "plain"
                symbols.append(
                    MarkdownSymbol(
                        name=f"```{lang_lbl}",
                        kind="code",
                        level=0,
                        line=line_no,
                        column=1,
                        detail=f"Code block ({lang_lbl})",
                    )
                )
                continue
            if marker[0] == fence_char and len(marker) >= fence_len and not info:
                fence_ranges.append((fence_open_line, line_no))
                in_fence = False
                continue

        if in_fence:
            continue

        m_h = _HEADING_RE.match(raw_line)
        if m_h:
            hashes = m_h.group(1)
            lvl = len(hashes)
            h_title = (m_h.group(3) or "").strip()
            if not h_title:
                diagnostics.append(
                    MarkdownDiagnostic(
                        line=line_no,
                        column=1,
                        end_column=max(2, len(raw_line) + 1),
                        severity=DiagnosticSeverity.WARNING,
                        code="MD018/empty-heading",
                        message="Empty Markdown heading — add a section title.",
                        quick_fix_kind="fill_heading",
                        quick_fix_arg=str(line_no),
                    )
                )
                continue

            if prev_heading_level > 0 and lvl > prev_heading_level + 1:
                diagnostics.append(
                    MarkdownDiagnostic(
                        line=line_no,
                        column=1,
                        end_column=len(hashes) + 1,
                        severity=DiagnosticSeverity.INFORMATION,
                        code="MD001/heading-increment",
                        message=f"Heading level jumped from H{prev_heading_level} to H{lvl} (expected H{prev_heading_level + 1}).",
                    )
                )
            prev_heading_level = lvl

            base_slug = slugify_heading(h_title)
            seen = slug_counts.get(base_slug, 0)
            slug_counts[base_slug] = seen + 1
            eff_slug = base_slug if seen == 0 else f"{base_slug}-{seen}"
            if base_slug:
                headings_by_slug[eff_slug] = (line_no, h_title)
                if seen > 0:
                    first_ln = slug_first_line.get(base_slug, 1)
                    diagnostics.append(
                        MarkdownDiagnostic(
                            line=line_no,
                            column=1,
                            end_column=len(raw_line) + 1,
                            severity=DiagnosticSeverity.HINT,
                            code="MD024/duplicate-heading",
                            message=f"Duplicate heading '{h_title}' (first defined on line {first_ln}; anchor '#{eff_slug}').",
                        )
                    )
                else:
                    slug_first_line[base_slug] = line_no

            symbols.append(
                MarkdownSymbol(
                    name=h_title,
                    kind="heading",
                    level=lvl,
                    line=line_no,
                    column=1,
                    anchor=eff_slug,
                    detail=f"H{lvl}",
                )
            )
            continue

        m_chk = _CHECKLIST_RE.match(raw_line)
        if m_chk:
            checked = m_chk.group(2).lower() == "x"
            item_txt = m_chk.group(3).strip() or "(empty checklist item)"
            symbols.append(
                MarkdownSymbol(
                    name=item_txt[:48],
                    kind="checklist",
                    level=0,
                    line=line_no,
                    column=1,
                    detail="Done" if checked else "Todo",
                )
            )

    if in_fence:
        diagnostics.append(
            MarkdownDiagnostic(
                line=fence_open_line,
                column=1,
                end_column=fence_len + 1,
                severity=DiagnosticSeverity.WARNING,
                code="MD031/unclosed-fence",
                message=f"Unclosed code fence ({fence_char * fence_len}) opened on line {fence_open_line}.",
                quick_fix_kind="close_fence",
                quick_fix_arg=fence_char * fence_len,
            )
        )

    def _in_fenced_line(ln: int) -> bool:
        if in_fence and ln >= fence_open_line:
            return True
        return any(lo <= ln <= hi for lo, hi in fence_ranges)

    base_dirs: list[Path] = []
    if note_file_path:
        try:
            base_dirs.append(Path(note_file_path).expanduser().resolve().parent)
        except OSError:
            pass
    if repo_path:
        try:
            rp = Path(repo_path).expanduser().resolve()
            if rp.is_dir() and rp not in base_dirs:
                base_dirs.append(rp)
        except OSError:
            pass

    target_heading_cache: dict[str, dict[str, tuple[int, str]]] = {}

    # Second pass: links, wiki-links, task refs, and pipe tables outside fenced blocks
    table_expected_cols: Optional[int] = None
    table_header_line: int = 0

    for line_no, raw_line in enumerate(lines, start=1):
        if _in_fenced_line(line_no):
            table_expected_cols = None
            continue

        # Pipe table validation
        cells = _split_table_cells(raw_line)
        if cells is not None:
            if table_expected_cols is None:
                # Look ahead to see if next line is a GFM delimiter row
                if line_no < len(lines):
                    next_cells = _split_table_cells(lines[line_no])
                    if next_cells and all(_TABLE_SEP_CELL_RE.match(c) for c in next_cells if c != ""):
                        table_expected_cols = len(cells)
                        table_header_line = line_no
            else:
                if len(cells) != table_expected_cols:
                    diagnostics.append(
                        MarkdownDiagnostic(
                            line=line_no,
                            column=1,
                            end_column=len(raw_line) + 1,
                            severity=DiagnosticSeverity.WARNING,
                            code="MD056/table-column-count",
                            message=(
                                f"Table row has {len(cells)} column(s), expected {table_expected_cols} "
                                f"(matching header on line {table_header_line})."
                            ),
                        )
                    )
        else:
            table_expected_cols = None

        masked = _mask_inline_code(raw_line)

        # Wiki-links: [[Target]], [[Target|Alias]], [[Target#Section|Alias]]
        for m_wl in _WIKILINK_RE.finditer(masked):
            col = m_wl.start() + 1
            end_col = m_wl.end() + 1
            inner_orig = raw_line[m_wl.start() + 2 : m_wl.end() - 2]
            target_title, heading_part, _ = _parse_wikilink_inner(inner_orig)

            if not target_title and heading_part:
                # Intra-note [[#Heading]]
                h_slug = slugify_heading(heading_part)
                if h_slug not in headings_by_slug:
                    diagnostics.append(
                        MarkdownDiagnostic(
                            line=line_no,
                            column=col,
                            end_column=end_col,
                            severity=DiagnosticSeverity.WARNING,
                            code="MD051/broken-anchor",
                            message=f"Heading anchor '#{heading_part}' not found in current note.",
                        )
                    )
                continue

            if not target_title:
                diagnostics.append(
                    MarkdownDiagnostic(
                        line=line_no,
                        column=col,
                        end_column=end_col,
                        severity=DiagnosticSeverity.WARNING,
                        code="hibi/empty-wikilink",
                        message="Empty wiki-link '[[]]' — specify a target note title.",
                    )
                )
                continue

            symbols.append(
                MarkdownSymbol(
                    name=f"[[{target_title}]]",
                    kind="wikilink",
                    level=0,
                    line=line_no,
                    column=col,
                    detail=f"#{heading_part}" if heading_part else "Wiki-link",
                )
            )

            if notes:
                matched_note = notes_by_norm_title.get(target_title.casefold())
                if matched_note is None:
                    diagnostics.append(
                        MarkdownDiagnostic(
                            line=line_no,
                            column=col,
                            end_column=end_col,
                            severity=DiagnosticSeverity.WARNING,
                            code="hibi/unresolved-wikilink",
                            message=f"Unresolved wiki-link '[[{target_title}]]' — note does not exist yet.",
                            quick_fix_kind="create_note",
                            quick_fix_arg=target_title,
                        )
                    )
                elif heading_part:
                    nid = str(matched_note.get("id") or "")
                    if nid == current_note_id:
                        t_headings = headings_by_slug
                    else:
                        if nid not in target_heading_cache:
                            target_heading_cache[nid] = extract_heading_map(str(matched_note.get("content") or ""))
                        t_headings = target_heading_cache[nid]
                    want_slug = slugify_heading(heading_part)
                    raw_titles_cf = {v[1].casefold() for v in t_headings.values()}
                    if want_slug not in t_headings and heading_part.casefold() not in raw_titles_cf:
                        diagnostics.append(
                            MarkdownDiagnostic(
                                line=line_no,
                                column=col,
                                end_column=end_col,
                                severity=DiagnosticSeverity.WARNING,
                                code="hibi/unresolved-wikilink-heading",
                                message=f"Section '#{heading_part}' was not found in note '{matched_note.get('title')}'.",
                            )
                        )

        # Standard Markdown links & images: [label](target) / ![alt](target)
        for m_lnk in _MD_LINK_RE.finditer(masked):
            col = m_lnk.start() + 1
            end_col = m_lnk.end() + 1
            raw_target = raw_line[m_lnk.start(3) : m_lnk.end(3)].strip()
            # Strip optional Markdown link title: (path "title")
            url_part = raw_target.split()[0].strip("<>") if raw_target else ""
            if not url_part:
                diagnostics.append(
                    MarkdownDiagnostic(
                        line=line_no,
                        column=col,
                        end_column=end_col,
                        severity=DiagnosticSeverity.WARNING,
                        code="MD042/no-empty-links",
                        message="Markdown link has an empty target URL or path.",
                    )
                )
                continue

            if url_part.startswith("#"):
                want_anchor = unquote(url_part[1:]).strip().lower()
                if want_anchor and want_anchor not in headings_by_slug and slugify_heading(want_anchor) not in headings_by_slug:
                    diagnostics.append(
                        MarkdownDiagnostic(
                            line=line_no,
                            column=col,
                            end_column=end_col,
                            severity=DiagnosticSeverity.WARNING,
                            code="MD051/link-fragments",
                            message=f"Link fragment '{url_part}' does not match any heading in this document.",
                        )
                    )
                continue

            parsed = urlparse(url_part)
            if parsed.scheme in ("http", "https", "mailto", "tel", "data", "hibi"):
                continue

            rel_path_str = unquote(parsed.path)
            if rel_path_str and base_dirs and not rel_path_str.startswith("/"):
                exists = any((bdir / rel_path_str).exists() for bdir in base_dirs)
                if not exists:
                    # Also allow matching a project note filename/title if linking e.g. `Spec.md`
                    stem_cf = Path(rel_path_str).stem.casefold()
                    if stem_cf not in notes_by_norm_title:
                        diagnostics.append(
                            MarkdownDiagnostic(
                                line=line_no,
                                column=col,
                                end_column=end_col,
                                severity=DiagnosticSeverity.WARNING,
                                code="hibi/missing-file-link",
                                message=f"Linked relative path '{rel_path_str}' does not exist in workspace.",
                            )
                        )

        # Unclosed [label](url at end of line
        m_unclosed = _UNCLOSED_LINK_RE.search(masked)
        if m_unclosed:
            diagnostics.append(
                MarkdownDiagnostic(
                    line=line_no,
                    column=m_unclosed.start() + 1,
                    end_column=len(raw_line) + 1,
                    severity=DiagnosticSeverity.WARNING,
                    code="hibi/unclosed-link",
                    message="Unclosed Markdown link '(' — missing closing ')'.",
                )
            )

        # Task references: <!-- task:id --> or [task:id]
        if tasks:
            for rx in (_TASK_COMMENT_RE, _TASK_BRACKET_RE):
                for m_tr in rx.finditer(raw_line):
                    ref_id = m_tr.group(1)
                    if ref_id not in task_ids:
                        diagnostics.append(
                            MarkdownDiagnostic(
                                line=line_no,
                                column=m_tr.start() + 1,
                                end_column=m_tr.end() + 1,
                                severity=DiagnosticSeverity.INFORMATION,
                                code="hibi/stale-task-ref",
                                message=f"Referenced task '{ref_id}' is not present in the active project.",
                            )
                        )

    return MarkdownDocumentAnalysis(
        diagnostics=diagnostics,
        symbols=symbols,
        headings_by_slug=headings_by_slug,
    )


def complete_at_cursor(
    text: str,
    cursor_byte: int,
    *,
    current_note_id: str = "",
    project_notes: Optional[list[dict[str, Any]]] = None,
    project_tags: Optional[list[str]] = None,
    project_tasks: Optional[list[dict[str, Any]]] = None,
    limit: int = 8,
) -> list[MarkdownCompletionItem]:
    """Compute context-sensitive Markdown LSP completion items at ``cursor_byte``."""
    notes = project_notes or []
    tags = list(dict.fromkeys(project_tags or []))
    tasks = project_tasks or []

    char_idx = byte_offset_to_char_index(text, cursor_byte)
    line_start = text.rfind("\n", 0, char_idx) + 1
    line_end = text.find("\n", char_idx)
    if line_end == -1:
        line_end = len(text)
    before = text[line_start:char_idx]
    after = text[char_idx:line_end]

    items: list[MarkdownCompletionItem] = []

    # 1) Wiki-link completion: `[[query` or `[[Note Title#heading_query`
    open_wl = before.rfind("[[")
    close_wl = before.rfind("]]")
    if open_wl != -1 and open_wl > close_wl:
        query_raw = before[open_wl + 2 :]
        if "\n" not in query_raw and "]" not in query_raw:
            rep_start_char = line_start + open_wl
            # Consume trailing `]]` if editor auto-paired or already closed right after cursor
            consume_after = 2 if after.startswith("]]") else (1 if after.startswith("]") else 0)
            rep_end_char = char_idx + consume_after
            rep_start_b = char_index_to_byte_offset(text, rep_start_char)
            rep_end_b = char_index_to_byte_offset(text, rep_end_char)

            if "#" in query_raw:
                note_part, _, h_query = query_raw.partition("#")
                note_part_clean = note_part.strip()
                hq_cf = h_query.strip().casefold()
                target_content = text
                target_label = "this note"
                if note_part_clean:
                    matched = next(
                        (n for n in notes if str(n.get("title") or "").strip().casefold() == note_part_clean.casefold()),
                        None,
                    )
                    target_content = str(matched.get("content") or "") if matched else ""
                    target_label = str(matched.get("title") or note_part_clean)
                h_map = extract_heading_map(target_content)
                for slug, (ln, h_title) in h_map.items():
                    if not hq_cf or hq_cf in slug.casefold() or hq_cf in h_title.casefold():
                        prefix = f"{note_part_clean}#" if note_part_clean else "#"
                        ins = f"[[{prefix}{slug}]]"
                        items.append(
                            MarkdownCompletionItem(
                                label=f"#{slug}  ({h_title})",
                                insert_text=ins,
                                kind="heading",
                                detail=f"Line {ln} in {target_label}",
                                replace_start_byte=rep_start_b,
                                replace_end_byte=rep_end_b,
                                score=100 if slug.startswith(hq_cf) else 60,
                            )
                        )
                items.sort(key=lambda x: (-x.score, x.label))
                return items[:limit]

            q_cf = query_raw.strip().casefold()
            exact_exists = False
            for n in notes:
                title = str(n.get("title") or "").strip()
                if not title:
                    continue
                t_cf = title.casefold()
                if t_cf == q_cf:
                    exact_exists = True
                if not q_cf or q_cf in t_cf:
                    score = 120 if t_cf.startswith(q_cf) else 80
                    if n.get("id") == current_note_id:
                        score -= 30
                    folder = str(n.get("folder") or "General")
                    words = len(str(n.get("content") or "").split())
                    items.append(
                        MarkdownCompletionItem(
                            label=f"[[{title}]]",
                            insert_text=f"[[{title}]]",
                            kind="wikilink",
                            detail=f"{folder} · {words}w",
                            replace_start_byte=rep_start_b,
                            replace_end_byte=rep_end_b,
                            score=score,
                        )
                    )

            clean_new = query_raw.strip()
            if clean_new and not exact_exists and "|" not in clean_new:
                items.append(
                    MarkdownCompletionItem(
                        label=f"+ Create note [[{clean_new}]]",
                        insert_text=f"[[{clean_new}]]",
                        kind="wikilink",
                        detail="Create new project note & link",
                        replace_start_byte=rep_start_b,
                        replace_end_byte=rep_end_b,
                        score=55,
                        create_note_title=clean_new,
                    )
                )
            items.sort(key=lambda x: (-x.score, x.label))
            return items[:limit]

    # 2) Intra-document link anchor completion: `[text](#query`
    m_anchor = re.search(r"\]\(#([A-Za-z0-9_\-]*)$", before)
    if m_anchor:
        aq = m_anchor.group(1).casefold()
        rep_start_char = line_start + m_anchor.start(1)
        rep_start_b = char_index_to_byte_offset(text, rep_start_char)
        consume_paren = 1 if after.startswith(")") else 0
        rep_end_b = char_index_to_byte_offset(text, char_idx + consume_paren)
        h_map = extract_heading_map(text)
        for slug, (ln, h_title) in h_map.items():
            if not aq or aq in slug.casefold() or aq in h_title.casefold():
                items.append(
                    MarkdownCompletionItem(
                        label=f"#{slug}",
                        insert_text=f"{slug})",
                        kind="heading",
                        detail=f"L{ln} · {h_title}",
                        replace_start_byte=rep_start_b,
                        replace_end_byte=rep_end_b,
                        score=100 if slug.startswith(aq) else 70,
                    )
                )
        items.sort(key=lambda x: (-x.score, x.label))
        return items[:limit]

    # 3) Code fence language completion at line start: ```py
    m_fence_lang = re.match(r"^ {0,3}(`{3,}|~{3,})([A-Za-z0-9_+\-]*)$", before)
    if m_fence_lang and not after.strip():
        marker = m_fence_lang.group(1)
        lq = m_fence_lang.group(2).casefold()
        rep_start_b = char_index_to_byte_offset(text, line_start + m_fence_lang.start(2))
        rep_end_b = cursor_byte
        for lang_id, desc in COMMON_CODE_LANGUAGES:
            if not lq or lang_id.startswith(lq) or lq in lang_id:
                # Auto-close fence if no closing fence follows yet
                ins = f"{lang_id}\n\n{marker}" if marker not in text[char_idx:] else lang_id
                items.append(
                    MarkdownCompletionItem(
                        label=f"```{lang_id}",
                        insert_text=ins,
                        kind="lang",
                        detail=desc,
                        replace_start_byte=rep_start_b,
                        replace_end_byte=rep_end_b,
                        score=110 if lang_id.startswith(lq) else 70,
                    )
                )
        items.sort(key=lambda x: (-x.score, x.label))
        return items[:limit]

    # 4) Inline `#tag` completion (when `#` is preceded by whitespace/start-not-heading or mid-line)
    m_tag = re.search(r"(?:^|(?<=[\s(]))#([A-Za-z0-9_\-]*)$", before)
    if m_tag and not re.match(r"^#{1,6}$", before.strip()):
        # At column 1, only trigger tag completion once at least 1 char is typed (so `# ` heading typing stays clean)
        tq = m_tag.group(1)
        if m_tag.start() > 0 or len(tq) >= 1:
            tq_cf = tq.casefold()
            rep_start_char = line_start + m_tag.start(1) - 1
            rep_start_b = char_index_to_byte_offset(text, rep_start_char)
            for tg in tags:
                clean_tg = tg.strip().lstrip("#")
                if clean_tg and (not tq_cf or tq_cf in clean_tg.casefold()):
                    items.append(
                        MarkdownCompletionItem(
                            label=f"#{clean_tg}",
                            insert_text=f"#{clean_tg} ",
                            kind="tag",
                            detail="Project tag",
                            replace_start_byte=rep_start_b,
                            replace_end_byte=cursor_byte,
                            score=100 if clean_tg.casefold().startswith(tq_cf) else 65,
                        )
                    )
            if items:
                items.sort(key=lambda x: (-x.score, x.label))
                return items[:limit]

    # 5) `@task` completion to embed live linked project tasks
    m_at = re.search(r"(?:^|(?<=\s))@([A-Za-z0-9_\- ]*)$", before)
    if m_at and len(m_at.group(1)) <= 24:
        aq = m_at.group(1).strip().casefold()
        rep_start_char = line_start + m_at.start(1) - 1
        rep_start_b = char_index_to_byte_offset(text, rep_start_char)
        for t in tasks:
            t_title = str(t.get("title") or "").strip()
            t_id = str(t.get("id") or "")
            if not t_title or not t_id:
                continue
            if not aq or aq in t_title.casefold():
                chk_mark = "x" if t.get("completed") else " "
                at_line_start = before[: m_at.start(1) - 1].strip() == ""
                ins = (
                    f"- [{chk_mark}] {t_title} <!-- task:{t_id} -->"
                    if at_line_start
                    else f"[task:{t_id}] ({t_title})"
                )
                items.append(
                    MarkdownCompletionItem(
                        label=f"@{t_title[:32]}",
                        insert_text=ins,
                        kind="task",
                        detail=f"{t.get('priority', 'medium')} · {t.get('col', 'todo')}",
                        replace_start_byte=rep_start_b,
                        replace_end_byte=cursor_byte,
                        score=100 if not t.get("completed") else 50,
                    )
                )
        if items:
            items.sort(key=lambda x: (-x.score, x.label))
            return items[:limit]

    # 6) `/` Slash Markdown snippets at start of line or after whitespace
    m_slash = re.search(r"(?:^|(?<=\s))/([A-Za-z0-9_\-]*)$", before)
    if m_slash:
        sq = m_slash.group(1).casefold()
        rep_start_char = line_start + m_slash.start(1) - 1
        rep_start_b = char_index_to_byte_offset(text, rep_start_char)
        today_iso = date.today().isoformat()
        h_map = extract_heading_map(text)
        toc_lines = [f"- [{h_txt}](#{slug})" for slug, (_, h_txt) in h_map.items()]
        toc_md = "## Table of Contents\n\n" + ("\n".join(toc_lines) if toc_lines else "- [Overview](#overview)") + "\n"

        snippets = [
            ("/todo", "- [ ] ", "Checklist action item"),
            ("/table", "| Column A | Column B | Column C |\n| --- | --- | --- |\n| Value 1 | Value 2 | Value 3 |\n", "3-column GFM table"),
            ("/code", "```python\n\n```\n", "Fenced code block"),
            ("/callout", "> [!NOTE]\n> Key takeaway or context.\n", "GitHub-style Note callout"),
            ("/warning", "> [!WARNING]\n> Important caveat or constraint.\n", "GitHub-style Warning callout"),
            ("/wikilink", "[[]]", "Link another project note"),
            ("/toc", toc_md, "Generate Table of Contents from headings"),
            ("/today", today_iso, f"Insert today's date ({today_iso})"),
            ("/h1", "# ", "Heading 1"),
            ("/h2", "## ", "Heading 2"),
            ("/h3", "### ", "Heading 3"),
        ]
        for trig, ins, desc in snippets:
            if not sq or sq in trig[1:]:
                items.append(
                    MarkdownCompletionItem(
                        label=trig,
                        insert_text=ins,
                        kind="snippet",
                        detail=desc,
                        replace_start_byte=rep_start_b,
                        replace_end_byte=cursor_byte,
                        score=100 if trig[1:].startswith(sq) else 65,
                    )
                )
        items.sort(key=lambda x: (-x.score, x.label))
        return items[:limit]

    return []


def apply_completion(text: str, item: MarkdownCompletionItem) -> tuple[str, int]:
    """Apply ``item`` to ``text`` and return ``(new_text, new_cursor_byte)``."""
    raw = text.encode("utf-8")
    lo = max(0, min(len(raw), item.replace_start_byte))
    hi = max(lo, min(len(raw), item.replace_end_byte))
    ins_bytes = item.insert_text.encode("utf-8")
    merged = raw[:lo] + ins_bytes + raw[hi:]
    new_text = merged.decode("utf-8", errors="replace")
    # Place cursor inside `[[]]` if user picked empty wikilink snippet
    if item.insert_text == "[[]]":
        return new_text, lo + 2
    if item.insert_text.startswith("```") and item.insert_text.endswith("```\n"):
        first_nl = ins_bytes.find(b"\n")
        if first_nl != -1:
            return new_text, lo + first_nl + 1
    return new_text, lo + len(ins_bytes)


def hover_at_cursor(
    text: str,
    cursor_byte: int,
    *,
    current_note_id: str = "",
    note_file_path: str = "",
    repo_path: str = "",
    project_notes: Optional[list[dict[str, Any]]] = None,
    project_tasks: Optional[list[dict[str, Any]]] = None,
) -> Optional[MarkdownHoverInfo]:
    """Return LSP hover & go-to-definition metadata for the symbol under ``cursor_byte``."""
    if not text:
        return None
    notes = project_notes or []
    tasks = project_tasks or []
    char_idx = byte_offset_to_char_index(text, cursor_byte)
    line_start = text.rfind("\n", 0, char_idx) + 1
    line_end = text.find("\n", char_idx)
    if line_end == -1:
        line_end = len(text)
    raw_line = text[line_start:line_end]
    col0 = char_idx - line_start

    # 1) Wiki-link under cursor
    for m_wl in _WIKILINK_RE.finditer(raw_line):
        if m_wl.start() <= col0 <= m_wl.end():
            target_title, heading_part, alias = _parse_wikilink_inner(m_wl.group(1))
            if not target_title and heading_part:
                h_map = extract_heading_map(text)
                slug = slugify_heading(heading_part)
                if slug in h_map:
                    ln, h_txt = h_map[slug]
                    return MarkdownHoverInfo(
                        title=f"#{h_txt}",
                        subtitle=f"Heading in current note · Line {ln}",
                        body=f"Jump directly to section '{h_txt}' on line {ln}.",
                        kind="anchor",
                        target_note_id=current_note_id,
                        target_line=ln,
                    )
            if target_title:
                matched = next(
                    (n for n in notes if str(n.get("title") or "").strip().casefold() == target_title.casefold()),
                    None,
                )
                if matched is not None:
                    nid = str(matched.get("id") or "")
                    content = str(matched.get("content") or "")
                    target_ln = 1
                    if heading_part:
                        th_map = extract_heading_map(content)
                        slug = slugify_heading(heading_part)
                        if slug in th_map:
                            target_ln = th_map[slug][0]
                    excerpt_lines = [
                        ln.strip()
                        for ln in content.splitlines()
                        if ln.strip() and not ln.strip().startswith("#")
                    ]
                    excerpt = " ".join(excerpt_lines[:2])[:140] or "(Empty note)"
                    folder = str(matched.get("folder") or "General")
                    words = len(content.split())
                    sub = f"Note in {folder} · {words} words" + (f" · #{heading_part} (L{target_ln})" if heading_part else "")
                    return MarkdownHoverInfo(
                        title=f"[[{matched.get('title')}]]" + (f" ({alias})" if alias else ""),
                        subtitle=sub,
                        body=excerpt,
                        kind="wikilink",
                        target_note_id=nid,
                        target_line=target_ln,
                    )
                return MarkdownHoverInfo(
                    title=f"[[{target_title}]]",
                    subtitle="Unresolved Wiki-Link",
                    body=f"No note titled '{target_title}' exists in this project yet.",
                    kind="wikilink",
                    missing_note_title=target_title,
                )

    # 2) Standard Markdown link under cursor
    for m_lnk in _MD_LINK_RE.finditer(raw_line):
        if m_lnk.start() <= col0 <= m_lnk.end():
            label = m_lnk.group(2) or "Link"
            raw_target = m_lnk.group(3).strip()
            url_part = raw_target.split()[0].strip("<>") if raw_target else ""
            if url_part.startswith("#"):
                h_map = extract_heading_map(text)
                slug = slugify_heading(unquote(url_part[1:]))
                raw_frag = unquote(url_part[1:]).lower()
                hit = h_map.get(raw_frag) or h_map.get(slug)
                if hit:
                    return MarkdownHoverInfo(
                        title=f"[{label}]({url_part})",
                        subtitle=f"Document Anchor · Line {hit[0]}",
                        body=f"Target heading: {hit[1]}",
                        kind="anchor",
                        target_note_id=current_note_id,
                        target_line=hit[0],
                    )
                return MarkdownHoverInfo(
                    title=f"[{label}]({url_part})",
                    subtitle="Missing Anchor",
                    body=f"No heading matching '{url_part}' in this note.",
                    kind="anchor",
                )

            parsed = urlparse(url_part)
            if parsed.scheme in ("http", "https", "mailto"):
                return MarkdownHoverInfo(
                    title=label,
                    subtitle=f"External Link ({parsed.scheme})",
                    body=url_part,
                    kind="url",
                    target_file=url_part,
                )

            rel_str = unquote(parsed.path)
            if rel_str:
                for base in (
                    Path(note_file_path).expanduser().parent if note_file_path else None,
                    Path(repo_path).expanduser() if repo_path else None,
                ):
                    if base is not None:
                        cand = (base / rel_str).resolve()
                        if cand.exists() and cand.is_file():
                            try:
                                sz = cand.stat().st_size
                                return MarkdownHoverInfo(
                                    title=cand.name,
                                    subtitle=f"Workspace File · {sz} bytes",
                                    body=str(cand),
                                    kind="file",
                                    target_file=str(cand),
                                )
                            except OSError:
                                pass

    # 3) Task reference under cursor (`<!-- task:id -->` or `[task:id]`)
    for rx in (_TASK_COMMENT_RE, _TASK_BRACKET_RE):
        for m_tr in rx.finditer(raw_line):
            if m_tr.start() <= col0 <= m_tr.end():
                tid = m_tr.group(1)
                t_hit = next((t for t in tasks if str(t.get("id") or "") == tid), None)
                if t_hit:
                    status = "Completed" if t_hit.get("completed") else f"Open ({t_hit.get('col', 'todo')})"
                    return MarkdownHoverInfo(
                        title=str(t_hit.get("title") or tid),
                        subtitle=f"Project Task · {status} · {str(t_hit.get('priority', 'medium')).upper()}",
                        body=f"Progress: {t_hit.get('progress', 0)}% · Task ID: {tid}",
                        kind="task",
                    )

    # 4) Inline `#tag` under cursor
    if not _HEADING_RE.match(raw_line):
        for m_tg in _INLINE_TAG_RE.finditer(raw_line):
            if m_tg.start() <= col0 <= m_tg.end():
                tg_name = m_tg.group(1)
                tg_cf = tg_name.casefold()
                n_cnt = sum(
                    1 for n in notes
                    if any(str(x).casefold() == tg_cf for x in (n.get("tags_list") or []))
                    or f"#{tg_cf}" in str(n.get("content") or "").casefold()
                )
                t_cnt = sum(
                    1 for t in tasks
                    if any(str(x).casefold() == tg_cf for x in (t.get("tags_list") or []))
                )
                return MarkdownHoverInfo(
                    title=f"#{tg_name}",
                    subtitle="Workspace Tag",
                    body=f"Referenced in {n_cnt} note(s) and {t_cnt} task(s) in this project.",
                    kind="tag",
                )

    return None


def apply_quick_fix(text: str, diag: MarkdownDiagnostic) -> Optional[str]:
    """Apply an in-document LSP quick fix for ``diag`` if supported."""
    if diag.quick_fix_kind == "close_fence":
        marker = diag.quick_fix_arg or "```"
        sep = "" if (not text or text.endswith("\n")) else "\n"
        return f"{text}{sep}{marker}\n"
    if diag.quick_fix_kind == "fill_heading":
        lines = text.splitlines()
        idx = diag.line - 1
        if 0 <= idx < len(lines):
            m_h = _HEADING_RE.match(lines[idx])
            hashes = m_h.group(1) if m_h else "##"
            lines[idx] = f"{hashes} Section"
            return "\n".join(lines) + ("\n" if text.endswith("\n") else "")
    return None


def _format_table_block(table_lines: list[str]) -> list[str]:
    parsed_rows = [_split_table_cells(ln) for ln in table_lines]
    if any(r is None for r in parsed_rows) or len(parsed_rows) < 2:
        return table_lines
    rows = [r for r in parsed_rows if r is not None]
    col_count = max(len(r) for r in rows)
    if col_count == 0:
        return table_lines
    # Only align if row 1 is a valid GFM delimiter row
    if not all(_TABLE_SEP_CELL_RE.match(c) for c in rows[1] if c != ""):
        return table_lines

    norm_rows: list[list[str]] = []
    for idx, r in enumerate(rows):
        padded = list(r) + [""] * (col_count - len(r))
        norm_rows.append(padded[:col_count])

    widths = [3] * col_count
    for r_idx, r in enumerate(norm_rows):
        if r_idx == 1:
            continue
        for c_idx, cell in enumerate(r):
            widths[c_idx] = max(widths[c_idx], len(cell))

    out: list[str] = []
    for r_idx, r in enumerate(norm_rows):
        if r_idx == 1:
            sep_cells: list[str] = []
            for c_idx, cell in enumerate(r):
                w = widths[c_idx]
                left_c = cell.startswith(":")
                right_c = cell.endswith(":")
                if left_c and right_c:
                    sep_cells.append(":" + "-" * max(1, w - 2) + ":")
                elif left_c:
                    sep_cells.append(":" + "-" * max(2, w - 1))
                elif right_c:
                    sep_cells.append("-" * max(2, w - 1) + ":")
                else:
                    sep_cells.append("-" * w)
            out.append("| " + " | ".join(sep_cells) + " |")
        else:
            fmt_cells = [cell.ljust(widths[c_idx]) for c_idx, cell in enumerate(r)]
            out.append("| " + " | ".join(fmt_cells) + " |")
    return out


def format_markdown(text: str) -> str:
    """Format a Markdown document (align GFM tables, normalize checklists/headings/spacing, preserve code fences)."""
    if not text.strip():
        return text

    lines = text.splitlines()
    out: list[str] = []
    in_fence = False
    fence_char = ""
    fence_len = 0
    table_buf: list[str] = []

    def _flush_table() -> None:
        nonlocal table_buf
        if table_buf:
            out.extend(_format_table_block(table_buf))
            table_buf = []

    for idx, raw_line in enumerate(lines):
        m_fence = _FENCE_RE.match(raw_line)
        if m_fence:
            _flush_table()
            marker = m_fence.group(1)
            info = m_fence.group(2).strip()
            if not in_fence:
                if out and out[-1].strip() != "":
                    out.append("")
                in_fence = True
                fence_char = marker[0]
                fence_len = len(marker)
                out.append(f"{marker}{info}" if info else marker)
                continue
            if marker[0] == fence_char and len(marker) >= fence_len and not info:
                in_fence = False
                out.append(marker)
                continue

        if in_fence:
            out.append(raw_line)
            continue

        if _split_table_cells(raw_line) is not None:
            table_buf.append(raw_line)
            continue
        _flush_table()

        # Normalize checklist spacing: `- [X]   foo` -> `- [x] foo`
        m_chk = _CHECKLIST_RE.match(raw_line)
        if m_chk:
            indent_and_bullet = re.sub(r"[*+]$", "-", m_chk.group(1))
            mark = "x" if m_chk.group(2).lower() == "x" else " "
            body = m_chk.group(3).rstrip()
            out.append(f"{indent_and_bullet} [{mark}] {body}".rstrip())
            continue

        # Normalize ATX headings (`##Heading` stays untouched; `##   Heading  ` -> `## Heading`)
        m_h = _HEADING_RE.match(raw_line)
        if m_h and (m_h.group(3) or "").strip():
            if out and out[-1].strip() != "" and not out[-1].startswith("---"):
                out.append("")
            out.append(f"{m_h.group(1)} {(m_h.group(3) or '').strip()}")
            continue

        # Collapse >2 consecutive blank lines
        cleaned = raw_line.rstrip()
        if cleaned == "":
            if len(out) >= 2 and out[-1] == "" and out[-2] == "":
                continue
            out.append("")
        else:
            out.append(cleaned)

    _flush_table()
    while out and out[-1] == "":
        out.pop()
    return "\n".join(out) + "\n"


def rename_wikilinks_in_text(text: str, old_title: str, new_title: str) -> tuple[str, int]:
    """Rename ``[[old_title]]`` / ``[[old_title#sec|alias]]`` outside code fences."""
    old_cf = old_title.strip().casefold()
    clean_new = new_title.strip()
    if not old_cf or not clean_new or old_cf == clean_new.casefold():
        return text, 0

    count = 0
    in_fence = False
    fence_char = ""
    fence_len = 0
    out_lines: list[str] = []

    def _repl(m: re.Match[str]) -> str:
        nonlocal count
        target_t, heading_part, alias = _parse_wikilink_inner(m.group(1))
        if target_t.casefold() != old_cf:
            return m.group(0)
        count += 1
        rebuilt = clean_new
        if heading_part:
            rebuilt += f"#{heading_part}"
        if alias:
            rebuilt += f"|{alias}"
        return f"[[{rebuilt}]]"

    for raw_line in text.splitlines():
        m_fence = _FENCE_RE.match(raw_line)
        if m_fence:
            marker = m_fence.group(1)
            if not in_fence:
                in_fence = True
                fence_char = marker[0]
                fence_len = len(marker)
            elif marker[0] == fence_char and len(marker) >= fence_len and not m_fence.group(2).strip():
                in_fence = False
            out_lines.append(raw_line)
            continue
        if in_fence:
            out_lines.append(raw_line)
        else:
            out_lines.append(_WIKILINK_RE.sub(_repl, raw_line))

    joined = "\n".join(out_lines) + ("\n" if text.endswith("\n") else "")
    return joined, count


def rename_wikilinks_across_project(db: Any, project_id: str, old_title: str, new_title: str) -> tuple[int, int]:
    """Rename wiki-links across all notes in ``project_id``; returns ``(notes_updated, links_updated)``."""
    notes_updated = 0
    links_updated = 0
    for n in db.list_notes(project_id):
        updated_txt, n_hits = rename_wikilinks_in_text(str(n.get("content") or ""), old_title, new_title)
        if n_hits > 0 and updated_txt != n.get("content"):
            db.update_note(n["id"], content=updated_txt)
            notes_updated += 1
            links_updated += n_hits
    return notes_updated, links_updated


class ExternalMarkdownLspClient:
    """Non-blocking JSON-RPC 2.0 over stdio client for external Markdown language servers."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._proc: Optional[subprocess.Popen[bytes]] = None
        self._server_name: str = ""
        self._root_uri: str = ""
        self._initialized: bool = False
        self._next_id: int = 1
        self._open_versions: dict[str, tuple[int, str]] = {}
        self._diagnostics_by_uri: dict[str, list[MarkdownDiagnostic]] = {}
        self._probe_checked_at: float = 0.0
        self._available_cmd: Optional[tuple[str, list[str]]] = None

    def detect_server(self, custom_cmd: str = "") -> Optional[tuple[str, list[str]]]:
        custom = custom_cmd.strip()
        if custom:
            parts = custom.split()
            exe = shutil.which(parts[0])
            if exe:
                return (Path(parts[0]).name, [exe, *parts[1:]])
            return None

        now = time.monotonic()
        if self._available_cmd is not None or (now - self._probe_checked_at) < 15.0:
            return self._available_cmd
        self._probe_checked_at = now
        for name, argv in EXTERNAL_LSP_CANDIDATES:
            exe = shutil.which(argv[0])
            if exe:
                self._available_cmd = (name, [exe, *argv[1:]])
                return self._available_cmd
        return None

    @property
    def server_name(self) -> str:
        return self._server_name

    @property
    def is_running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def ensure_started(self, workspace_dir: str, custom_cmd: str = "") -> bool:
        found = self.detect_server(custom_cmd)
        if found is None:
            return False
        name, argv = found
        root_path = Path(workspace_dir).expanduser().resolve() if workspace_dir else Path.cwd()
        root_uri = root_path.as_uri()

        with self._lock:
            if self._proc is not None and self._proc.poll() is None and self._root_uri == root_uri:
                return True
            self._stop_locked()
            try:
                self._proc = subprocess.Popen(
                    argv,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    cwd=str(root_path) if root_path.is_dir() else None,
                )
            except OSError:
                self._proc = None
                return False

            self._server_name = name
            self._root_uri = root_uri
            self._initialized = False
            self._open_versions.clear()
            self._diagnostics_by_uri.clear()

            reader = threading.Thread(target=self._reader_loop, args=(self._proc,), daemon=True)
            reader.start()

            init_id = self._next_id
            self._next_id += 1
            self._send_locked(
                {
                    "jsonrpc": "2.0",
                    "id": init_id,
                    "method": "initialize",
                    "params": {
                        "processId": os.getpid(),
                        "rootUri": root_uri,
                        "capabilities": {
                            "textDocument": {
                                "publishDiagnostics": {"relatedInformation": True},
                                "synchronization": {"didSave": True},
                            }
                        },
                    },
                }
            )
            return True

    def sync_document(self, uri: str, text: str) -> list[MarkdownDiagnostic]:
        with self._lock:
            if self._proc is None or self._proc.poll() is not None or not self._initialized:
                return list(self._diagnostics_by_uri.get(uri, []))
            prev = self._open_versions.get(uri)
            if prev is None:
                self._open_versions[uri] = (1, text)
                self._send_locked(
                    {
                        "jsonrpc": "2.0",
                        "method": "textDocument/didOpen",
                        "params": {
                            "textDocument": {
                                "uri": uri,
                                "languageId": "markdown",
                                "version": 1,
                                "text": text,
                            }
                        },
                    }
                )
            elif prev[1] != text:
                ver = prev[0] + 1
                self._open_versions[uri] = (ver, text)
                self._send_locked(
                    {
                        "jsonrpc": "2.0",
                        "method": "textDocument/didChange",
                        "params": {
                            "textDocument": {"uri": uri, "version": ver},
                            "contentChanges": [{"text": text}],
                        },
                    }
                )
            return list(self._diagnostics_by_uri.get(uri, []))

    def _send_locked(self, payload: dict[str, Any]) -> None:
        if self._proc is None or self._proc.stdin is None:
            return
        try:
            body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
            header = f"Content-Length: {len(body)}\r\n\r\n".encode("ascii")
            self._proc.stdin.write(header + body)
            self._proc.stdin.flush()
        except OSError:
            pass

    def _reader_loop(self, proc: subprocess.Popen[bytes]) -> None:
        stdout = proc.stdout
        if stdout is None:
            return
        try:
            while proc.poll() is None:
                content_len = 0
                while True:
                    line = stdout.readline()
                    if not line:
                        return
                    s = line.decode("ascii", errors="ignore").strip()
                    if not s:
                        break
                    if s.lower().startswith("content-length:"):
                        try:
                            content_len = int(s.split(":", 1)[1].strip())
                        except ValueError:
                            content_len = 0
                if content_len <= 0:
                    continue
                raw_body = stdout.read(content_len)
                if not raw_body:
                    return
                try:
                    msg = json.loads(raw_body.decode("utf-8", errors="replace"))
                except json.JSONDecodeError:
                    continue
                self._handle_message(proc, msg)
        except Exception:
            return

    def _handle_message(self, proc: subprocess.Popen[bytes], msg: dict[str, Any]) -> None:
        with self._lock:
            if proc is not self._proc:
                return
            if "id" in msg and "result" in msg and not self._initialized:
                self._initialized = True
                self._send_locked({"jsonrpc": "2.0", "method": "initialized", "params": {}})
                return
            if msg.get("method") == "textDocument/publishDiagnostics":
                params = msg.get("params") or {}
                uri = str(params.get("uri") or "")
                parsed: list[MarkdownDiagnostic] = []
                for d in params.get("diagnostics") or []:
                    rng = d.get("range") or {}
                    st = rng.get("start") or {}
                    en = rng.get("end") or {}
                    ln = int(st.get("line", 0)) + 1
                    col = int(st.get("character", 0)) + 1
                    end_col = max(col + 1, int(en.get("character", col)) + 1)
                    sev = int(d.get("severity", DiagnosticSeverity.WARNING))
                    code = str(d.get("code") or "lsp")
                    message = str(d.get("message") or "").strip()
                    src = str(d.get("source") or self._server_name or "ext-md-lsp")
                    if message:
                        parsed.append(
                            MarkdownDiagnostic(
                                line=ln,
                                column=col,
                                end_column=end_col,
                                severity=sev,
                                code=code,
                                message=message,
                                source=src,
                            )
                        )
                if uri:
                    self._diagnostics_by_uri[uri] = parsed

    def _stop_locked(self) -> None:
        proc = self._proc
        self._proc = None
        self._initialized = False
        if proc is None:
            return
        try:
            if proc.stdin is not None:
                proc.stdin.close()
        except OSError:
            pass
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=0.25)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=0.25)
        except OSError:
            pass
        try:
            if proc.stdout is not None:
                proc.stdout.close()
        except OSError:
            pass

    def stop(self) -> None:
        with self._lock:
            self._stop_locked()


_EXTERNAL_LSP = ExternalMarkdownLspClient()


def get_external_markdown_lsp() -> ExternalMarkdownLspClient:
    return _EXTERNAL_LSP


def shutdown_markdown_lsp() -> None:
    _EXTERNAL_LSP.stop()
