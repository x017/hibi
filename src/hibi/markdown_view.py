"""CommonMark, GFM & Obsidian/Hibi Markdown renderer built on Nexa UI primitives.

Fixes inline code/punctuation spacing, bold/italic/strikethrough cluster wrapping,
``[[Wiki Links]]`` (including ``[[Target|Alias]]`` inside tables), YAML frontmatter,
HTML comment stripping, GFM callouts/alerts, tight vs. loose list rhythm, RTL
Persian/Arabic layout, and dynamic container width reflow across UI zoom levels.
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
import re
from typing import Optional, Sequence, Union
import weakref

import nexa as ui
from nexa._context_var import get_current_ui

from .i18n import has_rtl_chars, locale_manager


# ---------------------------------------------------------------------------
# Public Result & Helpers
# ---------------------------------------------------------------------------


@dataclass
class MarkdownViewResult:
    """Interaction result returned by :func:`render_markdown`."""

    link: Optional[str] = None
    hovered_link: Optional[str] = None
    is_wikilink: bool = False
    task_toggled: bool = False
    task_line: int = -1
    task_checked: bool = False

    def __bool__(self) -> bool:
        return bool(self.link or self.task_toggled)

    def apply_task(self, markdown_text: str) -> str:
        """Toggle the GFM task checkbox at ``task_line`` (0-based) in ``markdown_text``."""
        if not self.task_toggled or self.task_line < 0:
            return markdown_text
        lines = markdown_text.splitlines(keepends=True)
        if self.task_line >= len(lines):
            return markdown_text
        mark = "x" if self.task_checked else " "
        lines[self.task_line] = re.sub(
            r"^(\s*(?:>\s*)*(?:[-*+]|\d+[.)])\s+\[)[ xX](\])",
            rf"\g<1>{mark}\g<2>",
            lines[self.task_line],
            count=1,
        )
        return "".join(lines)


def markdown_apply_task(markdown_text: str, result: MarkdownViewResult) -> str:
    """Apply a checkbox toggle reported by :func:`render_markdown`."""
    return result.apply_task(markdown_text)


def slugify_heading(text: str) -> str:
    """Convert heading text into a GitHub/Obsidian-compatible anchor slug."""
    plain = _strip_inline_formatting(text).strip().lower()
    plain = re.sub(r"[^\w\s\-]", "", plain, flags=re.UNICODE)
    plain = re.sub(r"[\s_]+", "-", plain).strip("-")
    return plain


def extract_heading_lines(markdown_text: str) -> dict[str, int]:
    """Map lowercased heading titles and anchor slugs to 1-based line numbers."""
    mapping: dict[str, int] = {}
    doc = parse_markdown_document(markdown_text)
    for blk in doc:
        if isinstance(blk, HeadingBlock):
            line_1 = blk.source_line + 1
            raw_low = _strip_inline_formatting(blk.text).strip().lower()
            if raw_low and raw_low not in mapping:
                mapping[raw_low] = line_1
            if blk.slug and blk.slug not in mapping:
                mapping[blk.slug] = line_1
    return mapping


def resolve_wikilink_note(
    raw_target: str,
    notes: Sequence[dict],
) -> tuple[Optional[dict], str]:
    """Resolve ``Target``, ``Folder/Target``, or ``Target#Heading`` against ``notes``."""
    clean = (raw_target or "").strip()
    if clean.startswith("wikilink:"):
        clean = clean[len("wikilink:") :].strip()
    if not clean:
        return None, ""
    if "#" in clean:
        note_part, anchor = clean.split("#", 1)
    else:
        note_part, anchor = clean, ""
    note_part = note_part.strip()
    anchor = anchor.strip()
    if not note_part:
        return None, anchor

    key = note_part.casefold().removesuffix(".md")
    stem_key = Path(note_part).stem.casefold()

    # Prefer exact folder/title match first, then exact title match, then stem match
    for n in notes:
        title = str(n.get("title") or "").strip()
        folder = str(n.get("folder") or "").strip()
        qualified = f"{folder}/{title}".casefold().removesuffix(".md") if folder else ""
        if qualified and qualified == key:
            return n, anchor
    for n in notes:
        title_cf = str(n.get("title") or "").strip().casefold().removesuffix(".md")
        if title_cf == key:
            return n, anchor
    for n in notes:
        title_cf = str(n.get("title") or "").strip().casefold().removesuffix(".md")
        if stem_key and title_cf == stem_key:
            return n, anchor
    return None, anchor


# ---------------------------------------------------------------------------
# Block AST Definitions
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FrontmatterBlock:
    items: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class HeadingBlock:
    level: int
    text: str
    slug: str
    source_line: int


@dataclass(frozen=True)
class ParagraphBlock:
    lines: tuple[str, ...]  # Each element is a hard-break-separated logical line


@dataclass(frozen=True)
class CodeBlock:
    code: str
    lang: str
    source_line: int


@dataclass(frozen=True)
class HrBlock:
    pass


@dataclass(frozen=True)
class ListItemNode:
    marker: str              # "•", "1.", etc. ("" when is_task is True)
    is_task: bool
    checked: bool
    source_line: int         # 0-based line in original markdown
    lead_lines: tuple[str, ...]
    children: tuple["MarkdownBlock", ...] = ()


@dataclass(frozen=True)
class ListBlock:
    items: tuple[ListItemNode, ...]
    ordered: bool
    tight: bool
    depth: int = 0


@dataclass(frozen=True)
class BlockquoteBlock:
    children: tuple["MarkdownBlock", ...]


@dataclass(frozen=True)
class CalloutBlock:
    kind: str                # NOTE, TIP, IMPORTANT, WARNING, CAUTION, INFO, DANGER, ...
    title: str
    children: tuple["MarkdownBlock", ...]


@dataclass(frozen=True)
class TableBlock:
    headers: tuple[str, ...]
    alignments: tuple[str, ...]  # "left" | "center" | "right"
    rows: tuple[tuple[str, ...], ...]


MarkdownBlock = Union[
    FrontmatterBlock,
    HeadingBlock,
    ParagraphBlock,
    CodeBlock,
    HrBlock,
    ListBlock,
    BlockquoteBlock,
    CalloutBlock,
    TableBlock,
]


# ---------------------------------------------------------------------------
# Block Parser (Cached LRU)
# ---------------------------------------------------------------------------

_FENCE_OPEN_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})([^`~]*)$")
_ATX_HEADING_RE = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+(.*?))?[ \t]*#*[ \t]*$")
_SETEXT_UNDERLINE_RE = re.compile(r"^ {0,3}(=+|-+)[ \t]*$")
_HR_RE = re.compile(r"^ {0,3}(?:(?:-[ \t]*){3,}|(?:\*[ \t]*){3,}|(?:_[ \t]*){3,})$")
_BQ_LINE_RE = re.compile(r"^ {0,3}> ?(.*)$")
_CALLOUT_HEADER_RE = re.compile(
    r"^\[!(NOTE|TIP|IMPORTANT|WARNING|CAUTION|INFO|SUCCESS|DANGER|BUG|EXAMPLE|QUOTE|TODO)\](?:[+-])?(?:[ \t]+(.*))?$",
    re.IGNORECASE,
)
_LIST_ITEM_RE = re.compile(
    r"^([ \t]*)(?:([-*+])|(\d{1,9})([.)]))[ \t]+(?:\[([ xX])\][ \t]+)?(.*)$"
)
_BARE_TASK_ITEM_RE = re.compile(
    r"^([ \t]*)(?:([-*+])|(\d{1,9})([.)]))[ \t]+\[([ xX])\][ \t]*$"
)
_TABLE_DELIM_CELL_RE = re.compile(r"^:?-{1,}:?$")
_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)

_PARSE_CACHE: "OrderedDict[str, tuple[MarkdownBlock, ...]]" = OrderedDict()
_PARSE_CACHE_MAX = 96


def _expand_leading_tabs(line: str) -> tuple[int, str]:
    col = 0
    i = 0
    n = len(line)
    while i < n and line[i] in (" ", "\t"):
        if line[i] == "\t":
            col = (col // 4 + 1) * 4
        else:
            col += 1
        i += 1
    return col, (" " * col) + line[i:]


def _strip_comments_preserving_lines(text: str) -> list[str]:
    """Strip ``<!-- ... -->`` outside fenced and inline code while keeping exact line count."""
    raw_lines = text.splitlines()
    out: list[str] = []
    in_fence = False
    fence_ch = ""
    fence_len = 0
    in_comment = False

    for line in raw_lines:
        if not in_comment:
            m_f = _FENCE_OPEN_RE.match(line)
            if m_f:
                marker = m_f.group(1)
                if not in_fence:
                    in_fence = True
                    fence_ch = marker[0]
                    fence_len = len(marker)
                    out.append(line)
                    continue
                elif marker[0] == fence_ch and len(marker) >= fence_len and not m_f.group(2).strip():
                    in_fence = False
                    out.append(line)
                    continue
        if in_fence:
            out.append(line)
            continue

        # Scan line character-by-character respecting inline backticks and multi-line HTML comments
        buf: list[str] = []
        i = 0
        n = len(line)
        while i < n:
            if in_comment:
                end_idx = line.find("-->", i)
                if end_idx == -1:
                    i = n
                else:
                    in_comment = False
                    i = end_idx + 3
                continue
            if line[i] == "`":
                ticks = 1
                while i + ticks < n and line[i + ticks] == "`":
                    ticks += 1
                close = line.find("`" * ticks, i + ticks)
                if close != -1:
                    buf.append(line[i : close + ticks])
                    i = close + ticks
                    continue
                buf.append(line[i : i + ticks])
                i += ticks
                continue
            if line.startswith("<!--", i):
                end_idx = line.find("-->", i + 4)
                if end_idx == -1:
                    in_comment = True
                    i = n
                else:
                    i = end_idx + 3
                continue
            buf.append(line[i])
            i += 1
        out.append("".join(buf))
    return out


def _split_table_row(line: str) -> list[str]:
    """Split a GFM table row on unescaped ``|`` outside backticks and ``[[wiki|links]]``."""
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|") and not s.endswith(r"\|"):
        s = s[:-1]

    cells: list[str] = []
    cur: list[str] = []
    i = 0
    n = len(s)
    wiki_depth = 0
    while i < n:
        ch = s[i]
        if ch == "\\" and i + 1 < n:
            if s[i + 1] == "|":
                cur.append("|")
            else:
                cur.append(s[i : i + 2])
            i += 2
            continue
        if ch == "`":
            ticks = 1
            while i + ticks < n and s[i + ticks] == "`":
                ticks += 1
            close = s.find("`" * ticks, i + ticks)
            if close != -1:
                cur.append(s[i : close + ticks])
                i = close + ticks
                continue
        if s.startswith("[[", i):
            wiki_depth += 1
            cur.append("[[")
            i += 2
            continue
        if wiki_depth > 0 and s.startswith("]]", i):
            wiki_depth = max(0, wiki_depth - 1)
            cur.append("]]")
            i += 2
            continue
        if ch == "|" and wiki_depth == 0:
            cells.append("".join(cur).strip())
            cur = []
            i += 1
            continue
        cur.append(ch)
        i += 1
    cells.append("".join(cur).strip())
    return cells


def _is_table_Start(lines: list[str], idx: int) -> Optional[tuple[list[str], list[str]]]:
    if idx + 1 >= len(lines):
        return None
    hdr_line = lines[idx].strip()
    delim_line = lines[idx + 1].strip()
    if "|" not in hdr_line or "|" not in delim_line:
        return None
    delim_cells = _split_table_row(delim_line)
    if not delim_cells or not all(_TABLE_DELIM_CELL_RE.match(c) for c in delim_cells):
        return None
    hdr_cells = _split_table_row(hdr_line)
    if len(hdr_cells) != len(delim_cells) and len(hdr_cells) < 1:
        return None
    aligns: list[str] = []
    for dc in delim_cells:
        if dc.startswith(":") and dc.endswith(":"):
            aligns.append("center")
        elif dc.endswith(":"):
            aligns.append("right")
        else:
            aligns.append("left")
    return hdr_cells, aligns


def _match_list_line(line: str) -> Optional[tuple[int, bool, str, bool, bool, str]]:
    """Return ``(indent, ordered, marker_str, is_task, checked, rest)`` or ``None``."""
    _, expanded = _expand_leading_tabs(line)
    m = _LIST_ITEM_RE.match(expanded)
    if m:
        indent = len(m.group(1))
        if m.group(2):
            ordered = False
            marker = m.group(2)
        else:
            ordered = True
            marker = f"{m.group(3)}{m.group(4)}"
        chk = m.group(5)
        is_task = chk is not None
        checked = (chk or "").lower() == "x"
        rest = m.group(6)
        return indent, ordered, marker, is_task, checked, rest

    m2 = _BARE_TASK_ITEM_RE.match(expanded)
    if m2:
        indent = len(m2.group(1))
        ordered = m2.group(2) is None
        marker = m2.group(2) if m2.group(2) else f"{m2.group(3)}{m2.group(4)}"
        checked = m2.group(5).lower() == "x"
        return indent, ordered, marker, True, checked, ""
    return None


def _join_soft_lines(raw_lines: list[str]) -> tuple[str, ...]:
    """Merge soft-broken lines while turning ``  \\n`` and ``\\\\\\n`` into hard breaks."""
    logical_lines: list[str] = []
    cur_parts: list[str] = []

    def _flush() -> None:
        if not cur_parts:
            return
        merged = cur_parts[0]
        for nxt in cur_parts[1:]:
            if not merged:
                merged = nxt
                continue
            if not nxt:
                continue
            # Avoid injecting spaces between adjacent CJK ideographs/kana
            if _is_cjk(merged[-1]) and _is_cjk(nxt[0]):
                merged += nxt
            else:
                merged = f"{merged.rstrip()} {nxt.lstrip()}"
        logical_lines.append(merged.strip())
        cur_parts.clear()

    for idx, ln in enumerate(raw_lines):
        is_last = idx == len(raw_lines) - 1
        hard_spaces = len(ln) - len(ln.rstrip(" ")) >= 2
        hard_slash = ln.rstrip(" ").endswith("\\") and not ln.rstrip(" ").endswith("\\\\")
        if hard_slash:
            cleaned = ln.rstrip(" ")[:-1].strip()
            cur_parts.append(cleaned)
            if not is_last:
                _flush()
        elif hard_spaces:
            cur_parts.append(ln.strip())
            if not is_last:
                _flush()
        else:
            cur_parts.append(ln.strip())
    _flush()
    return tuple(x for x in logical_lines if x) or ("",)


def _is_cjk(ch: str) -> bool:
    cp = ord(ch)
    return (
        (0x3000 <= cp <= 0x30FF)
        or (0x3400 <= cp <= 0x4DBF)
        or (0x4E00 <= cp <= 0x9FFF)
        or (0xF900 <= cp <= 0xFAFF)
        or (0xFF00 <= cp <= 0xFFEF)
    )


def parse_markdown_document(
    text: str,
    *,
    allow_frontmatter: bool = True,
) -> tuple[MarkdownBlock, ...]:
    """Parse ``text`` into an immutable tuple of ``MarkdownBlock`` nodes (LRU-cached)."""
    if not text or not text.strip():
        return ()
    cache_key = f"{'1' if allow_frontmatter else '0'}:{text}"
    cached = _PARSE_CACHE.get(cache_key)
    if cached is not None:
        _PARSE_CACHE.move_to_end(cache_key)
        return cached

    lines = _strip_comments_preserving_lines(text)
    blocks = _parse_lines(lines, 0, len(lines), base_line=0, allow_frontmatter=allow_frontmatter, list_depth=0)
    result = tuple(blocks)
    _PARSE_CACHE[cache_key] = result
    if len(_PARSE_CACHE) > _PARSE_CACHE_MAX:
        _PARSE_CACHE.popitem(last=False)
    return result


def _parse_lines(
    lines: list[str],
    start: int,
    end: int,
    *,
    base_line: int,
    allow_frontmatter: bool,
    list_depth: int,
) -> list[MarkdownBlock]:
    blocks: list[MarkdownBlock] = []
    i = start

    # 1) Optional YAML frontmatter at very top of document
    if allow_frontmatter and i == 0 and i < end and lines[0].strip() == "---":
        close_idx = -1
        for j in range(1, min(end, 65)):
            s = lines[j].strip()
            if s in ("---", "..."):
                close_idx = j
                break
            if not s:
                # Blank line without key: value structure -> likely a thematic break, not YAML
                if j == 1:
                    break
        if close_idx > 0:
            fm_lines = lines[1:close_idx]
            if any(":" in ln for ln in fm_lines) or close_idx == 1:
                items: list[tuple[str, str]] = []
                for ln in fm_lines:
                    if ":" in ln and not ln.lstrip().startswith("#"):
                        k, v = ln.split(":", 1)
                        k_clean = k.strip()
                        v_clean = v.strip().strip("\"'")
                        if v_clean.startswith("[") and v_clean.endswith("]"):
                            v_clean = ", ".join(x.strip().strip("\"'") for x in v_clean[1:-1].split(",") if x.strip())
                        if k_clean and v_clean:
                            items.append((k_clean, v_clean))
                if items:
                    blocks.append(FrontmatterBlock(tuple(items)))
                i = close_idx + 1

    while i < end:
        line = lines[i]
        stripped = line.strip()

        # Skip blank lines
        if not stripped:
            i += 1
            continue

        # 2) Fenced code block (``` or ~~~)
        m_fence = _FENCE_OPEN_RE.match(line)
        if m_fence:
            fence_marker = m_fence.group(1)
            fence_ch = fence_marker[0]
            fence_len = len(fence_marker)
            info = m_fence.group(2).strip()
            lang = info.split()[0] if info else ""
            src_ln = base_line + i
            i += 1
            code_lines: list[str] = []
            while i < end:
                m_close = _FENCE_OPEN_RE.match(lines[i])
                if (
                    m_close
                    and m_close.group(1)[0] == fence_ch
                    and len(m_close.group(1)) >= fence_len
                    and not m_close.group(2).strip()
                ):
                    i += 1
                    break
                code_lines.append(lines[i])
                i += 1
            blocks.append(CodeBlock("\n".join(code_lines), lang, src_ln))
            continue

        # 3) ATX Heading (# .. ######)
        m_atx = _ATX_HEADING_RE.match(line)
        if m_atx:
            lvl = len(m_atx.group(1))
            h_text = (m_atx.group(2) or "").strip()
            blocks.append(HeadingBlock(lvl, h_text, slugify_heading(h_text), base_line + i))
            i += 1
            continue

        # 4) Horizontal Thematic Break (---, ***, ___)
        if _HR_RE.match(line):
            blocks.append(HrBlock())
            i += 1
            continue

        # 5) Blockquote & GFM / Obsidian Callouts (> [!NOTE] ...)
        m_bq = _BQ_LINE_RE.match(line)
        if m_bq:
            bq_lines: list[str] = []
            bq_base = base_line + i
            while i < end:
                m_cur = _BQ_LINE_RE.match(lines[i])
                if m_cur:
                    bq_lines.append(m_cur.group(1))
                    i += 1
                else:
                    break
            first_nonempty = next((idx for idx, s in enumerate(bq_lines) if s.strip()), -1)
            if first_nonempty >= 0:
                m_call = _CALLOUT_HEADER_RE.match(bq_lines[first_nonempty].strip())
                if m_call:
                    kind = m_call.group(1).upper()
                    custom_title = (m_call.group(2) or "").strip()
                    title = custom_title if custom_title else kind.capitalize()
                    rem = bq_lines[first_nonempty + 1 :]
                    children = _parse_lines(
                        rem,
                        0,
                        len(rem),
                        base_line=bq_base + first_nonempty + 1,
                        allow_frontmatter=False,
                        list_depth=list_depth,
                    )
                    blocks.append(CalloutBlock(kind, title, tuple(children)))
                    continue

            children = _parse_lines(
                bq_lines,
                0,
                len(bq_lines),
                base_line=bq_base,
                allow_frontmatter=False,
                list_depth=list_depth,
            )
            blocks.append(BlockquoteBlock(tuple(children)))
            continue

        # 6) GFM Pipe Table
        tbl_start = _is_table_Start(lines, i)
        if tbl_start is not None:
            hdr_cells, aligns = tbl_start
            ncols = len(aligns)
            norm_hdr = (hdr_cells + [""] * ncols)[:ncols]
            i += 2
            rows: list[tuple[str, ...]] = []
            while i < end:
                row_s = lines[i].strip()
                if not row_s or "|" not in row_s:
                    break
                if _FENCE_OPEN_RE.match(lines[i]) or _ATX_HEADING_RE.match(lines[i]) or _BQ_LINE_RE.match(lines[i]):
                    break
                r_cells = _split_table_row(row_s)
                rows.append(tuple((r_cells + [""] * ncols)[:ncols]))
                i += 1
            blocks.append(TableBlock(tuple(norm_hdr), tuple(aligns), tuple(rows)))
            continue

        # 7) Bullet, Ordered, and GFM Task Lists (with recursive nested lists)
        m_list = _match_list_line(line)
        if m_list is not None:
            list_blk, i = _parse_list_block(lines, i, end, base_line=base_line, depth=list_depth)
            blocks.append(list_blk)
            continue

        # 8) Indented code block (4+ leading spaces at top level)
        lead_spaces, expanded = _expand_leading_tabs(line)
        if lead_spaces >= 4 and list_depth == 0:
            src_ln = base_line + i
            ind_lines: list[str] = []
            while i < end:
                if not lines[i].strip():
                    ind_lines.append("")
                    i += 1
                    continue
                ls2, exp2 = _expand_leading_tabs(lines[i])
                if ls2 >= 4:
                    ind_lines.append(exp2[4:])
                    i += 1
                else:
                    break
            while ind_lines and not ind_lines[-1]:
                ind_lines.pop()
            blocks.append(CodeBlock("\n".join(ind_lines), "", src_ln))
            continue

        # 9) Paragraph (or Setext H1 / H2 heading)
        para_lines: list[str] = []
        para_src_line = base_line + i
        setext_level = 0
        while i < end:
            cur = lines[i]
            cur_s = cur.strip()
            if not cur_s:
                break
            if para_lines and _SETEXT_UNDERLINE_RE.match(cur):
                u_ch = cur_s[0]
                setext_level = 1 if u_ch == "=" else 2
                i += 1
                break
            if para_lines and (
                _FENCE_OPEN_RE.match(cur)
                or _ATX_HEADING_RE.match(cur)
                or _HR_RE.match(cur)
                or _BQ_LINE_RE.match(cur)
                or _match_list_line(cur) is not None
                or _is_table_Start(lines, i) is not None
            ):
                break
            para_lines.append(cur)
            i += 1

        if setext_level > 0:
            joined_h = " ".join(x.strip() for x in para_lines if x.strip())
            blocks.append(HeadingBlock(setext_level, joined_h, slugify_heading(joined_h), para_src_line))
        elif para_lines:
            blocks.append(ParagraphBlock(_join_soft_lines(para_lines)))

    return blocks


def _parse_list_block(
    lines: list[str],
    start: int,
    end: int,
    *,
    base_line: int,
    depth: int,
) -> tuple[ListBlock, int]:
    first = _match_list_line(lines[start])
    assert first is not None
    base_indent, list_ordered, _first_marker, _, _, _ = first

    items: list[ListItemNode] = []
    tight = True
    i = start
    bullet_glyphs = ("•", "◦", "▪")
    bullet_glyph = bullet_glyphs[min(depth, len(bullet_glyphs) - 1)]

    while i < end:
        if not lines[i].strip():
            # Look ahead past blank lines to see if the same list continues (making it loose)
            j = i + 1
            while j < end and not lines[j].strip():
                j += 1
            if j >= end:
                i = j
                break
            nxt = _match_list_line(lines[j])
            if nxt is not None and nxt[0] == base_indent and nxt[1] == list_ordered:
                tight = False
                i = j
            else:
                break

        m = _match_list_line(lines[i])
        if m is None:
            break
        indent, ordered, marker_raw, is_task, checked, first_rest = m
        if indent < base_indent:
            break
        if indent == base_indent and ordered != list_ordered and items:
            break

        item_src_line = base_line + i
        display_marker = "" if is_task else (marker_raw if ordered else bullet_glyph)
        i += 1

        lead_raw: list[str] = [first_rest] if first_rest else []
        sub_lines: list[str] = []
        sub_base_line = base_line + i
        in_sub_blocks = False
        saw_blank_in_item = False

        while i < end:
            cur = lines[i]
            if not cur.strip():
                # Peek ahead: does a nested block or continuation belong to this item?
                k = i + 1
                while k < end and not lines[k].strip():
                    k += 1
                if k >= end:
                    break
                ls_k, _ = _expand_leading_tabs(lines[k])
                m_k = _match_list_line(lines[k])
                if (m_k is not None and m_k[0] > base_indent) or (m_k is None and ls_k >= base_indent + 2):
                    saw_blank_in_item = True
                    in_sub_blocks = True
                    if not sub_lines:
                        sub_base_line = base_line + i
                    sub_lines.append("")
                    i += 1
                    continue
                break

            if _HR_RE.match(cur):
                break

            m_sub = _match_list_line(cur)
            if m_sub is not None:
                if m_sub[0] <= base_indent:
                    break
                in_sub_blocks = True
                if not sub_lines:
                    sub_base_line = base_line + i
                sub_lines.append(cur)
                i += 1
                continue

            ls_cur, exp_cur = _expand_leading_tabs(cur)
            if ls_cur < base_indent + 1 and (
                _ATX_HEADING_RE.match(cur) or _FENCE_OPEN_RE.match(cur) or _BQ_LINE_RE.match(cur)
            ):
                break
            if ls_cur == 0 and m_sub is None and saw_blank_in_item:
                break

            strip_n = min(ls_cur, base_indent + 2)
            trimmed = exp_cur[strip_n:]
            if not in_sub_blocks and not _FENCE_OPEN_RE.match(trimmed) and not _BQ_LINE_RE.match(trimmed):
                lead_raw.append(trimmed)
            else:
                in_sub_blocks = True
                if not sub_lines:
                    sub_base_line = base_line + i
                sub_lines.append(trimmed)
            i += 1

        if saw_blank_in_item:
            tight = False

        children: tuple[MarkdownBlock, ...] = ()
        if sub_lines:
            children = tuple(
                _parse_lines(
                    sub_lines,
                    0,
                    len(sub_lines),
                    base_line=sub_base_line,
                    allow_frontmatter=False,
                    list_depth=depth + 1,
                )
            )

        lead_joined = _join_soft_lines(lead_raw) if lead_raw else ()
        items.append(
            ListItemNode(
                marker=display_marker,
                is_task=is_task,
                checked=checked,
                source_line=item_src_line,
                lead_lines=lead_joined,
                children=children,
            )
        )

    return ListBlock(tuple(items), ordered=list_ordered, tight=tight, depth=depth), i


# ---------------------------------------------------------------------------
# Inline Span AST & Parser
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class InlineSpan:
    text: str
    bold: bool = False
    italic: bool = False
    code: bool = False
    strike: bool = False
    link: Optional[str] = None
    is_wikilink: bool = False


_AUTOLINK_RE = re.compile(r"^<(https?://[^>\s]+|mailto:[^>\s]+)>")
_BARE_URL_RE = re.compile(r"^https?://[^\s<>\[\]]+")
_TASK_REF_RE = re.compile(r"^\[task:([^\[\]\s]+)\]")
_ESCAPABLE_CHARS = set(r"\`*_{}[]()#+-.!|~<>")


def _strip_inline_formatting(text: str) -> str:
    spans = parse_inline_spans(text)
    return "".join(sp.text for sp in spans)


def _is_word_char(ch: str) -> bool:
    return ch.isalnum()


def _find_closing_delim(text: str, start: int, delim: str) -> int:
    """Find matching emphasis/strikethrough delimiter respecting escapes and inline backticks."""
    dlen = len(delim)
    dch = delim[0]
    i = start
    n = len(text)
    while i <= n - dlen:
        ch = text[i]
        if ch == "\\" and i + 1 < n:
            i += 2
            continue
        if ch == "`":
            ticks = 1
            while i + ticks < n and text[i + ticks] == "`":
                ticks += 1
            close_bt = text.find("`" * ticks, i + ticks)
            if close_bt != -1:
                i = close_bt + ticks
                continue
            i += ticks
            continue
        if text.startswith(delim, i):
            # Preceding char must not be whitespace for closing emphasis
            if i > start and not text[i - 1].isspace():
                # Underscore intraword rule: cannot close if followed by word char
                if dch == "_" and (i + dlen < n) and _is_word_char(text[i + dlen]):
                    i += 1
                    continue
                # Avoid matching ** when looking for single *
                if dlen == 1 and dch in ("*", "_") and i + 1 < n and text[i + 1] == dch:
                    i += 2
                    continue
                return i
        i += 1
    return -1


def _scan_markdown_link(text: str, start: int) -> Optional[tuple[str, str, int]]:
    """Scan ``[label](url "optional title")`` starting at ``[``; returns ``(label, url, end_pos)``."""
    n = len(text)
    if start >= n or text[start] != "[":
        return None
    depth = 1
    i = start + 1
    while i < n and depth > 0:
        if text[i] == "\\" and i + 1 < n:
            i += 2
            continue
        if text[i] == "`":
            ticks = 1
            while i + ticks < n and text[i + ticks] == "`":
                ticks += 1
            close_bt = text.find("`" * ticks, i + ticks)
            if close_bt != -1:
                i = close_bt + ticks
                continue
        if text[i] == "[":
            depth += 1
        elif text[i] == "]":
            depth -= 1
            if depth == 0:
                break
        i += 1
    if depth != 0 or i + 1 >= n or text[i + 1] != "(":
        return None
    label = text[start + 1 : i]
    j = i + 2
    while j < n and text[j].isspace():
        j += 1
    if j < n and text[j] == "<":
        end_ang = text.find(">", j + 1)
        if end_ang == -1:
            return None
        url = text[j + 1 : end_ang].strip()
        close_p = text.find(")", end_ang + 1)
        if close_p == -1:
            return None
        return label, url, close_p + 1

    p_depth = 1
    url_chars: list[str] = []
    in_title = False
    while j < n and p_depth > 0:
        ch = text[j]
        if ch == "\\" and j + 1 < n:
            if not in_title:
                url_chars.append(text[j + 1])
            j += 2
            continue
        if ch == "(":
            p_depth += 1
            if not in_title:
                url_chars.append(ch)
        elif ch == ")":
            p_depth -= 1
            if p_depth == 0:
                j += 1
                break
            if not in_title:
                url_chars.append(ch)
        elif ch.isspace() and p_depth == 1:
            in_title = True
        elif not in_title:
            url_chars.append(ch)
        j += 1
    if p_depth != 0:
        return None
    return label, "".join(url_chars).strip(), j


def parse_inline_spans(
    text: str,
    *,
    bold: bool = False,
    italic: bool = False,
    strike: bool = False,
    link: Optional[str] = None,
    is_wikilink: bool = False,
) -> list[InlineSpan]:
    """Parse inline CommonMark + GFM + ``[[Wiki Links]]`` into styled ``InlineSpan``s."""
    if not text:
        return []
    spans: list[InlineSpan] = []
    plain: list[str] = []
    i = 0
    n = len(text)

    def _flush_plain() -> None:
        if plain:
            s = "".join(plain)
            plain.clear()
            if spans and (
                spans[-1].bold == bold
                and spans[-1].italic == italic
                and not spans[-1].code
                and spans[-1].strike == strike
                and spans[-1].link == link
                and spans[-1].is_wikilink == is_wikilink
            ):
                prev = spans[-1]
                spans[-1] = InlineSpan(prev.text + s, bold, italic, False, strike, link, is_wikilink)
            else:
                spans.append(InlineSpan(s, bold, italic, False, strike, link, is_wikilink))

    while i < n:
        ch = text[i]

        # 1) Backslash escapes
        if ch == "\\" and i + 1 < n and text[i + 1] in _ESCAPABLE_CHARS:
            plain.append(text[i + 1])
            i += 2
            continue

        # 2) Inline code span (`...` or ``...``)
        if ch == "`":
            ticks = 1
            while i + ticks < n and text[i + ticks] == "`":
                ticks += 1
            close_bt = text.find("`" * ticks, i + ticks)
            if close_bt != -1:
                _flush_plain()
                code_body = text[i + ticks : close_bt]
                if len(code_body) >= 2 and code_body[0] == " " and code_body[-1] == " " and code_body.strip():
                    code_body = code_body[1:-1]
                spans.append(
                    InlineSpan(
                        code_body,
                        bold=bold,
                        italic=italic,
                        code=True,
                        strike=strike,
                        link=link,
                        is_wikilink=is_wikilink,
                    )
                )
                i = close_bt + ticks
                continue
            plain.append("`" * ticks)
            i += ticks
            continue

        # 3) Obsidian / Hibi Wiki-Link: [[Target]], [[Target#Heading]], [[Target|Alias]]
        if link is None and text.startswith("[[", i):
            close_wl = text.find("]]", i + 2)
            if close_wl != -1 and "\n" not in text[i + 2 : close_wl]:
                inner = text[i + 2 : close_wl].strip()
                if inner:
                    _flush_plain()
                    if "|" in inner:
                        target_part, alias_part = inner.split("|", 1)
                        target_part = target_part.strip()
                        display = alias_part.strip() or target_part
                    else:
                        target_part = inner
                        if "#" in target_part:
                            nt, sec = target_part.split("#", 1)
                            display = f"§ {sec.strip()}" if not nt.strip() else f"{nt.strip()} › {sec.strip()}"
                        else:
                            display = target_part
                    dest = target_part if target_part.startswith("#") else f"wikilink:{target_part}"
                    spans.append(
                        InlineSpan(
                            display,
                            bold=bold,
                            italic=italic,
                            code=False,
                            strike=strike,
                            link=dest,
                            is_wikilink=True,
                        )
                    )
                    i = close_wl + 2
                    continue

        # 4) Explicit [task:ID] reference
        if link is None and text.startswith("[task:", i):
            m_tr = _TASK_REF_RE.match(text[i:])
            if m_tr:
                _flush_plain()
                tid = m_tr.group(1)
                spans.append(
                    InlineSpan(
                        f"task:{tid}",
                        bold=bold,
                        italic=italic,
                        code=True,
                        strike=strike,
                        link=f"task:{tid}",
                        is_wikilink=False,
                    )
                )
                i += m_tr.end()
                continue

        # 5) Image syntax ![alt](src)
        if link is None and text.startswith("![", i):
            img_match = _scan_markdown_link(text, i + 1)
            if img_match is not None:
                alt_txt, img_url, end_pos = img_match
                _flush_plain()
                label_txt = f"🖼 {alt_txt.strip() or Path(img_url).name or 'image'}"
                spans.append(
                    InlineSpan(
                        label_txt,
                        bold=bold,
                        italic=italic,
                        code=False,
                        strike=strike,
                        link=img_url or None,
                        is_wikilink=False,
                    )
                )
                i = end_pos
                continue

        # 6) Standard Markdown Link [label](url)
        if link is None and ch == "[":
            lnk_match = _scan_markdown_link(text, i)
            if lnk_match is not None:
                lbl_raw, url_raw, end_pos = lnk_match
                _flush_plain()
                nested = parse_inline_spans(
                    lbl_raw or url_raw or "link",
                    bold=bold,
                    italic=italic,
                    strike=strike,
                    link=url_raw if url_raw else "#",
                    is_wikilink=False,
                )
                spans.extend(nested)
                i = end_pos
                continue

        # 7) Angle-bracket autolink <https://...>
        if link is None and ch == "<":
            m_auto = _AUTOLINK_RE.match(text[i:])
            if m_auto:
                _flush_plain()
                url_auto = m_auto.group(1)
                disp_auto = url_auto.removeprefix("mailto:")
                spans.append(InlineSpan(disp_auto, bold, italic, False, strike, url_auto, False))
                i += m_auto.end()
                continue

        # 8) Bare GFM URL autolink https://...
        if link is None and (text.startswith("https://", i) or text.startswith("http://", i)):
            if i == 0 or not _is_word_char(text[i - 1]):
                m_url = _BARE_URL_RE.match(text[i:])
                if m_url:
                    raw_u = m_url.group(0)
                    # Trim trailing sentence punctuation & unmatched closing parens per GFM spec
                    while raw_u and raw_u[-1] in ".,;:!?":
                        raw_u = raw_u[:-1]
                    while raw_u.endswith(")") and raw_u.count(")") > raw_u.count("("):
                        raw_u = raw_u[:-1]
                    if len(raw_u) > 8:
                        _flush_plain()
                        spans.append(InlineSpan(raw_u, bold, italic, False, strike, raw_u, False))
                        i += len(raw_u)
                        continue

        # 9) Strikethrough ~~...~~
        if text.startswith("~~", i) and i + 2 < n and not text[i + 2].isspace():
            close_s = _find_closing_delim(text, i + 2, "~~")
            if close_s != -1:
                _flush_plain()
                spans.extend(
                    parse_inline_spans(
                        text[i + 2 : close_s],
                        bold=bold,
                        italic=italic,
                        strike=True,
                        link=link,
                        is_wikilink=is_wikilink,
                    )
                )
                i = close_s + 2
                continue

        # 10) Bold+Italic (*** / ___), Bold (** / __), Italic (* / _)
        if ch in ("*", "_"):
            # Underscore intraword rule: cannot open if preceded by a word character
            can_open_u = not (ch == "_" and i > 0 and _is_word_char(text[i - 1]))
            if can_open_u:
                for dlen, add_b, add_i in ((3, True, True), (2, True, False), (1, False, True)):
                    delim = ch * dlen
                    if (
                        text.startswith(delim, i)
                        and i + dlen < n
                        and not text[i + dlen].isspace()
                        and text[i + dlen] != ch
                    ):
                        close_e = _find_closing_delim(text, i + dlen, delim)
                        if close_e != -1:
                            _flush_plain()
                            spans.extend(
                                parse_inline_spans(
                                    text[i + dlen : close_e],
                                    bold=bold or add_b,
                                    italic=italic or add_i,
                                    strike=strike,
                                    link=link,
                                    is_wikilink=is_wikilink,
                                )
                            )
                            i = close_e + dlen
                            break
                else:
                    plain.append(ch)
                    i += 1
                continue

        plain.append(ch)
        i += 1

    _flush_plain()
    return spans


# ---------------------------------------------------------------------------
# Word-Cluster Inline Layout Engine & Canvas Painter
# ---------------------------------------------------------------------------

_TIGHT_PUNCT_BEFORE_CODE = frozenset("([{\"'“‘«/\\-")
_TIGHT_PUNCT_AFTER_CODE = frozenset(".,;:!?)]}\"'”’»،؛؟/\\-")

# Per-(UI, widget_id) last solved canvas width so build-pass height matches paint-pass width
_CANVAS_WIDTH_CACHE: "weakref.WeakKeyDictionary[ui.UI, dict[str, float]]" = weakref.WeakKeyDictionary()


@dataclass(frozen=True)
class _Piece:
    """Measured atomic visual fragment inside a word-cluster."""

    text: str
    font: Union[ui.FontRole, int]
    font_size: float
    width: float             # Total horizontal advance (including inner pill pad + outer margin)
    text_width: float        # Raw glyph run width
    ascent: float
    height: float
    pad_in_x: float = 0.0    # Horizontal padding inside pill background
    margin_l: float = 0.0    # Outer breathing room left of pill
    margin_r: float = 0.0    # Outer breathing room right of pill
    bold: bool = False
    faux_bold: float = 0.0   # >0 when BODY and MEDIUM share a single-weight font file
    italic: bool = False
    code: bool = False
    strike: bool = False
    link: Optional[str] = None
    is_wikilink: bool = False


@dataclass(frozen=True)
class _Cluster:
    """Contiguous non-whitespace run of ``_Piece``s that wraps as an unbreakable unit."""

    pieces: tuple[_Piece, ...]
    width: float
    has_rtl: bool


@dataclass(frozen=True)
class _WrappedLine:
    clusters: tuple[_Cluster, ...]
    space_w: float
    total_w: float
    line_h: float
    baseline_off: float
    has_pill: bool


def _is_single_weight_medium(ctx: ui.UI) -> bool:
    w_body = ctx.measure_text("HibiWeight", font=ui.FontRole.BODY, size=14.0).width
    w_med = ctx.measure_text("HibiWeight", font=ui.FontRole.MEDIUM, size=14.0).width
    return abs(w_med - w_body) < 0.25


def _tokenize_spans_to_clusters(
    ctx: ui.UI,
    spans: Sequence[InlineSpan],
    *,
    base_font_size: float,
    heading_level: int,
    max_line_w: float,
    is_rtl: bool,
    scale: float,
) -> tuple[list[_Cluster], float]:
    """Convert ``InlineSpan``s into ``_Cluster``s separated by single measured spaces.

    Adjacent spans without intervening whitespace (e.g. ``(`code`),`` or ``(**bold**).``)
    stay inside the SAME ``_Cluster`` so punctuation never detaches or receives
    spurious whitespace around inline code/bold/link runs.
    """
    rtl_font = locale_manager.rtl_font_for_ctx(ctx) if is_rtl else ui.FontRole.BODY
    faux_bold_px = round(0.6 * scale, 2) if _is_single_weight_medium(ctx) else 0.0
    space_font = rtl_font if is_rtl else (ui.FontRole.DISPLAY if heading_level in (1, 2) else ui.FontRole.BODY)
    space_w = max(3.0 * scale, ctx.measure_text(" ", font=space_font, size=base_font_size).width)

    # Flatten spans into raw (token_str, span_style, is_space) atoms first
    atoms: list[tuple[str, InlineSpan, bool]] = []
    for sp in spans:
        if not sp.text:
            continue
        if sp.code:
            # Keep inline code intact unless it is wider than an entire line and contains spaces
            mono_sz = round(base_font_size * 0.89, 2)
            full_m = ctx.measure_text(sp.text, font=ui.FontRole.MONO, size=mono_sz)
            pad_x = round(3.8 * scale, 1)
            if full_m.width + 2.0 * pad_x <= max(80.0, max_line_w - 8.0) or " " not in sp.text:
                atoms.append((sp.text, sp, False))
            else:
                parts = re.split(r"([ \t]+)", sp.text)
                for pt in parts:
                    if not pt:
                        continue
                    if pt.isspace():
                        atoms.append((" ", sp, True))
                    else:
                        atoms.append((pt, sp, False))
        elif sp.is_wikilink:
            # Keep [[Wiki Links]] as one unified pill unless wider than an entire line
            wl_font = rtl_font if (has_rtl_chars(sp.text) or is_rtl) else (ui.FontRole.MEDIUM if sp.bold else ui.FontRole.BODY)
            wl_m = ctx.measure_text(sp.text, font=wl_font, size=base_font_size)
            pad_x = round(4.5 * scale, 1)
            if wl_m.width + 2.0 * pad_x <= max(80.0, max_line_w - 8.0) or " " not in sp.text:
                atoms.append((sp.text, sp, False))
            else:
                parts = re.split(r"([ \t]+)", sp.text)
                for pt in parts:
                    if not pt:
                        continue
                    if pt.isspace():
                        atoms.append((" ", sp, True))
                    else:
                        atoms.append((pt, sp, False))
        else:
            parts = re.split(r"([ \t]+)", sp.text)
            for pt in parts:
                if not pt:
                    continue
                if pt.isspace():
                    atoms.append((" ", sp, True))
                else:
                    atoms.append((pt, sp, False))

    # Group contiguous non-space atoms into clusters
    raw_groups: list[list[tuple[str, InlineSpan]]] = []
    cur_group: list[tuple[str, InlineSpan]] = []
    for tok_txt, sp, is_sp in atoms:
        if is_sp:
            if cur_group:
                raw_groups.append(cur_group)
                cur_group = []
        else:
            cur_group.append((tok_txt, sp))
    if cur_group:
        raw_groups.append(cur_group)

    clusters: list[_Cluster] = []
    for grp in raw_groups:
        pieces: list[_Piece] = []
        n_grp = len(grp)
        for idx, (tok_txt, sp) in enumerate(grp):
            prev_txt = grp[idx - 1][0] if idx > 0 else ""
            next_txt = grp[idx + 1][0] if idx + 1 < n_grp else ""

            if sp.code:
                font_ref: Union[ui.FontRole, int] = ui.FontRole.MONO
                fsize = round(base_font_size * 0.89, 2)
                m = ctx.measure_text(tok_txt, font=font_ref, size=fsize)
                pad_in = round(3.8 * scale, 1)
                ml = 0.0
                mr = 0.0
                if prev_txt and not grp[idx - 1][1].code:
                    ml = round(0.5 * scale, 1) if prev_txt[-1] in _TIGHT_PUNCT_BEFORE_CODE else round(1.5 * scale, 1)
                if next_txt and not grp[idx + 1][1].code:
                    mr = round(0.5 * scale, 1) if next_txt[0] in _TIGHT_PUNCT_AFTER_CODE else round(1.5 * scale, 1)
                fb = 0.0
                tot_w = ml + m.width + 2.0 * pad_in + mr
            else:
                piece_bold = sp.bold or heading_level > 0
                if has_rtl_chars(tok_txt) or (is_rtl and rtl_font != ui.FontRole.BODY):
                    font_ref = ui.FontRole.MEDIUM if (piece_bold and rtl_font == ui.FontRole.BODY) else rtl_font
                elif heading_level in (1, 2):
                    font_ref = ui.FontRole.DISPLAY
                elif piece_bold:
                    font_ref = ui.FontRole.MEDIUM
                else:
                    font_ref = ui.FontRole.BODY
                fsize = base_font_size
                m = ctx.measure_text(tok_txt, font=font_ref, size=fsize)
                fb = faux_bold_px if (piece_bold and font_ref in (ui.FontRole.MEDIUM, rtl_font) and faux_bold_px > 0) else 0.0
                pad_in = round(4.5 * scale, 1) if sp.is_wikilink else 0.0
                ml = round(0.5 * scale, 1) if (sp.is_wikilink and prev_txt and prev_txt[-1] in _TIGHT_PUNCT_BEFORE_CODE) else (round(1.0 * scale, 1) if (sp.is_wikilink and prev_txt) else 0.0)
                mr = round(0.5 * scale, 1) if (sp.is_wikilink and next_txt and next_txt[0] in _TIGHT_PUNCT_AFTER_CODE) else (round(1.0 * scale, 1) if (sp.is_wikilink and next_txt) else 0.0)
                tot_w = ml + m.width + fb + 2.0 * pad_in + mr

            pieces.append(
                _Piece(
                    text=tok_txt,
                    font=font_ref,
                    font_size=fsize,
                    width=tot_w,
                    text_width=m.width + fb,
                    ascent=m.ascent,
                    height=m.height,
                    pad_in_x=pad_in,
                    margin_l=ml,
                    margin_r=mr,
                    bold=sp.bold or heading_level > 0,
                    faux_bold=fb,
                    italic=sp.italic,
                    code=sp.code,
                    strike=sp.strike,
                    link=sp.link,
                    is_wikilink=sp.is_wikilink,
                )
            )

        c_width = sum(p.width for p in pieces)
        # Emergency character break if a single unspaced token (e.g. long URL/hash) exceeds max_line_w
        if c_width > max_line_w and max_line_w > 48.0 and len(pieces) == 1 and len(pieces[0].text) > 4:
            p0 = pieces[0]
            sub_buf = ""
            for ch in p0.text:
                cand = sub_buf + ch
                cm = ctx.measure_text(cand, font=p0.font, size=p0.font_size)
                cand_w = p0.margin_l + cm.width + p0.faux_bold + 2.0 * p0.pad_in_x + p0.margin_r
                if sub_buf and cand_w > max_line_w - 4.0:
                    sm = ctx.measure_text(sub_buf, font=p0.font, size=p0.font_size)
                    sw = sm.width + p0.faux_bold + 2.0 * p0.pad_in_x
                    sub_p = _Piece(
                        text=sub_buf,
                        font=p0.font,
                        font_size=p0.font_size,
                        width=sw,
                        text_width=sm.width + p0.faux_bold,
                        ascent=sm.ascent,
                        height=sm.height,
                        pad_in_x=p0.pad_in_x,
                        bold=p0.bold,
                        faux_bold=p0.faux_bold,
                        italic=p0.italic,
                        code=p0.code,
                        strike=p0.strike,
                        link=p0.link,
                        is_wikilink=p0.is_wikilink,
                    )
                    clusters.append(_Cluster((sub_p,), sw, has_rtl_chars(sub_buf)))
                    sub_buf = ch
                else:
                    sub_buf = cand
            if sub_buf:
                sm = ctx.measure_text(sub_buf, font=p0.font, size=p0.font_size)
                sw = sm.width + p0.faux_bold + 2.0 * p0.pad_in_x
                sub_p = _Piece(
                    text=sub_buf,
                    font=p0.font,
                    font_size=p0.font_size,
                    width=sw,
                    text_width=sm.width + p0.faux_bold,
                    ascent=sm.ascent,
                    height=sm.height,
                    pad_in_x=p0.pad_in_x,
                    bold=p0.bold,
                    faux_bold=p0.faux_bold,
                    italic=p0.italic,
                    code=p0.code,
                    strike=p0.strike,
                    link=p0.link,
                    is_wikilink=p0.is_wikilink,
                )
                clusters.append(_Cluster((sub_p,), sw, has_rtl_chars(sub_buf)))
        else:
            c_rtl = any(has_rtl_chars(p.text) for p in pieces)
            clusters.append(_Cluster(tuple(pieces), c_width, c_rtl))

    return clusters, space_w


def _wrap_logical_lines(
    ctx: ui.UI,
    logical_lines: Sequence[str],
    *,
    max_w: float,
    base_font_size: float,
    line_height_mult: float,
    heading_level: int,
    is_rtl: bool,
    scale: float,
    strike_all: bool = False,
) -> list[_WrappedLine]:
    """Wrap one or more hard-break-separated logical lines into ``_WrappedLine``s."""
    eff_w = max(36.0, max_w)
    ref_m = ctx.measure_text("Ag", font=ui.FontRole.BODY, size=base_font_size)
    min_lh = round(base_font_size * line_height_mult, 2)
    base_ascent = ref_m.ascent if ref_m.ascent > 0 else base_font_size * 0.78

    wrapped: list[_WrappedLine] = []
    for raw_ln in logical_lines:
        spans = parse_inline_spans(raw_ln, strike=strike_all)
        if not spans:
            wrapped.append(_WrappedLine((), 4.0 * scale, 0.0, min_lh, base_ascent, False))
            continue
        clusters, sp_w = _tokenize_spans_to_clusters(
            ctx,
            spans,
            base_font_size=base_font_size,
            heading_level=heading_level,
            max_line_w=eff_w,
            is_rtl=is_rtl,
            scale=scale,
        )
        if not clusters:
            wrapped.append(_WrappedLine((), sp_w, 0.0, min_lh, base_ascent, False))
            continue

        cur_list: list[_Cluster] = []
        cur_w = 0.0

        def _emit_line(items: list[_Cluster], width_val: float) -> None:
            has_pill = any(p.code or p.is_wikilink for c in items for p in c.pieces)
            max_asc = max((p.ascent for c in items for p in c.pieces), default=base_ascent)
            max_h = max((p.height for c in items for p in c.pieces), default=ref_m.height)
            pill_extra = round(3.0 * scale, 1) if has_pill else 0.0
            lh = max(min_lh, round(max_h + pill_extra + 2.0 * scale, 2))
            top_pad = max(0.0, (lh - max_h) * 0.5)
            wrapped.append(
                _WrappedLine(
                    clusters=tuple(items),
                    space_w=sp_w,
                    total_w=width_val,
                    line_h=lh,
                    baseline_off=top_pad + max_asc,
                    has_pill=has_pill,
                )
            )

        for cl in clusters:
            needed = cl.width if not cur_list else (cur_w + sp_w + cl.width)
            if cur_list and needed > eff_w + 0.5:
                _emit_line(cur_list, cur_w)
                cur_list = [cl]
                cur_w = cl.width
            else:
                cur_list.append(cl)
                cur_w = needed
        if cur_list:
            _emit_line(cur_list, cur_w)

    return wrapped


def _compute_piece_positions(
    line: _WrappedLine,
    x0: float,
    w: float,
    *,
    align: str,
    is_rtl: bool,
) -> list[tuple[float, _Piece]]:
    """Return ``[(piece_left_x, piece), ...]`` across a single wrapped line."""
    if not line.clusters:
        return []
    out: list[tuple[float, _Piece]] = []
    if is_rtl:
        if align == "center":
            right_x = x0 + w - max(0.0, (w - line.total_w) * 0.5)
        elif align == "left":
            right_x = x0 + min(w, line.total_w)
        else:
            right_x = x0 + w
        cx = right_x
        for c_idx, cl in enumerate(line.clusters):
            if c_idx > 0:
                cx -= line.space_w
            c_left = cx - cl.width
            if cl.has_rtl:
                px = cx
                for p in cl.pieces:
                    px -= p.width
                    out.append((px, p))
            else:
                px = c_left
                for p in cl.pieces:
                    out.append((px, p))
                    px += p.width
            cx = c_left
    else:
        if align == "center":
            cx = x0 + max(0.0, (w - line.total_w) * 0.5)
        elif align == "right":
            cx = x0 + max(0.0, w - line.total_w)
        else:
            cx = x0
        for c_idx, cl in enumerate(line.clusters):
            if c_idx > 0:
                cx += line.space_w
            for p in cl.pieces:
                out.append((cx, p))
                cx += p.width
    return out


def _draw_rich_lines(
    id_str: str,
    logical_lines: Sequence[str],
    result: MarkdownViewResult,
    *,
    base_font_size: float,
    line_height_mult: float = 1.56,
    heading_level: int = 0,
    align: str = "left",
    is_rtl: bool = False,
    muted: bool = False,
    strike_all: bool = False,
    fallback_width: float = 560.0,
) -> float:
    """Lay out & paint rich inline Markdown lines on a self-sizing canvas; returns first-line height."""
    ctx = get_current_ui()
    sc = max(0.75, float(ctx.font_scale))
    w_map = _CANVAS_WIDTH_CACHE.setdefault(ctx, {})
    est_w = w_map.get(id_str, fallback_width)

    lines_est = _wrap_logical_lines(
        ctx,
        logical_lines,
        max_w=est_w,
        base_font_size=base_font_size,
        line_height_mult=line_height_mult,
        heading_level=heading_level,
        is_rtl=is_rtl,
        scale=sc,
        strike_all=strike_all,
    )
    total_h = max(round(base_font_size * line_height_mult, 1), sum(ln.line_h for ln in lines_est))
    first_lh = lines_est[0].line_h if lines_est else total_h

    def _paint(u: ui.UI, r: ui.Rect) -> None:
        if r.w <= 2.0 or r.h <= 1.0:
            return
        prev_w = w_map.get(id_str)
        if prev_w is None or abs(prev_w - r.w) > 0.75:
            w_map[id_str] = r.w
            paint_lines = _wrap_logical_lines(
                u,
                logical_lines,
                max_w=r.w,
                base_font_size=base_font_size,
                line_height_mult=line_height_mult,
                heading_level=heading_level,
                is_rtl=is_rtl,
                scale=sc,
                strike_all=strike_all,
            )
            true_h = max(round(base_font_size * line_height_mult, 1), sum(ln.line_h for ln in paint_lines))
            if abs(true_h - total_h) > 1.0:
                u.request_redraw()
                u.request_wakeup(0.0)
        else:
            paint_lines = lines_est

        th = u.theme
        fg_main = th[ui.Token.TEXT_MUTED if muted else ui.Token.FOREGROUND]
        fg_sec = th[ui.Token.TEXT_SECONDARY]
        acc = th[ui.Token.ACCENT]
        surf_muted = th[ui.Token.SURFACE_MUTED]
        bdr_code = th[ui.Token.BORDER]
        mp = u.mouse_pos

        y = r.y
        for ln in paint_lines:
            baseline_y = y + ln.baseline_off
            for px, p in _compute_piece_positions(ln, r.x, r.w, align=align, is_rtl=is_rtl):
                inner_x = px + p.margin_l
                inner_w = p.width - p.margin_l - p.margin_r
                draw_x = inner_x + p.pad_in_x
                draw_y = baseline_y - p.ascent

                is_hovered_lnk = False
                if p.link is not None:
                    if (inner_x <= mp.x <= inner_x + inner_w) and (y <= mp.y <= y + ln.line_h):
                        is_hovered_lnk = True

                # 1) Pill background for inline `code` or [[Wiki Link]]
                if p.code:
                    pill_h = min(ln.line_h - 1.5 * sc, p.height + 2.2 * sc)
                    pill_y = y + (ln.line_h - pill_h) * 0.5
                    fill_c = ui.Color(acc.r, acc.g, acc.b, 32) if is_hovered_lnk else surf_muted
                    bdr_c = acc if is_hovered_lnk else bdr_code
                    u.draw_rect_border((inner_x, pill_y, inner_w, pill_h), fill_c, bdr_c, 1.0, radius=4.0 * sc)
                elif p.is_wikilink:
                    pill_h = min(ln.line_h - 1.5 * sc, p.height + 2.0 * sc)
                    pill_y = y + (ln.line_h - pill_h) * 0.5
                    fill_a = 44 if is_hovered_lnk else 22
                    bdr_a = 150 if is_hovered_lnk else 68
                    u.draw_rect_border(
                        (inner_x, pill_y, inner_w, pill_h),
                        ui.Color(acc.r, acc.g, acc.b, fill_a),
                        ui.Color(acc.r, acc.g, acc.b, bdr_a),
                        1.0,
                        radius=4.5 * sc,
                    )

                # 2) Text glyph color
                if p.link is not None:
                    txt_col = acc
                elif heading_level == 5:
                    txt_col = fg_sec
                elif heading_level == 6:
                    txt_col = th[ui.Token.TEXT_MUTED]
                elif p.italic and not muted:
                    txt_col = fg_sec
                else:
                    txt_col = fg_main

                u.draw_text(p.text, (draw_x, draw_y), txt_col, size=p.font_size, font=p.font)
                if p.faux_bold > 0:
                    u.draw_text(p.text, (draw_x + p.faux_bold, draw_y), txt_col, size=p.font_size, font=p.font)

                # 3) Link underline (standard links always subtle, full on hover; wiki-links on hover)
                if p.link is not None and not p.code and not p.is_wikilink:
                    ul_y = baseline_y + max(1.5 * sc, 2.0)
                    ul_alpha = 240 if is_hovered_lnk else 125
                    u.draw_line(
                        (draw_x, ul_y),
                        (draw_x + p.text_width, ul_y),
                        ui.Color(acc.r, acc.g, acc.b, ul_alpha),
                        thickness=max(1.0, 1.15 * sc),
                    )

                # 4) Strikethrough line
                if p.strike:
                    st_y = baseline_y - p.ascent * 0.34
                    st_col = ui.Color(fg_sec.r, fg_sec.g, fg_sec.b, 195)
                    u.draw_line(
                        (draw_x, st_y),
                        (draw_x + p.text_width, st_y),
                        st_col,
                        thickness=max(1.0, 1.15 * sc),
                    )
            y += ln.line_h

    cres = ctx.canvas(id_str, ui.FILL, total_h, paint=_paint)

    # Immediate same-frame link hover & click hit-testing
    if (cres.hovered or cres.clicked) and cres.rect.w > 2.0:
        hit_lines = (
            lines_est
            if abs(cres.rect.w - est_w) <= 1.0
            else _wrap_logical_lines(
                ctx,
                logical_lines,
                max_w=cres.rect.w,
                base_font_size=base_font_size,
                line_height_mult=line_height_mult,
                heading_level=heading_level,
                is_rtl=is_rtl,
                scale=sc,
                strike_all=strike_all,
            )
        )
        mx, my = cres.mouse.x, cres.mouse.y
        cy = cres.rect.y
        for ln in hit_lines:
            if cy <= my <= cy + ln.line_h:
                for px, p in _compute_piece_positions(ln, cres.rect.x, cres.rect.w, align=align, is_rtl=is_rtl):
                    if p.link is not None:
                        ix = px + p.margin_l
                        iw = p.width - p.margin_l - p.margin_r
                        if ix <= mx <= ix + iw:
                            result.hovered_link = p.link
                            if cres.clicked:
                                result.link = p.link
                                result.is_wikilink = p.is_wikilink
                            break
                break
            cy += ln.line_h

    return first_lh


# ---------------------------------------------------------------------------
# Block-Level Renderer
# ---------------------------------------------------------------------------

_CALLOUT_TONES: dict[str, tuple[str, ui.Token]] = {
    "NOTE": (ui.Icon.INFO, ui.Token.INFO),
    "INFO": (ui.Icon.INFO, ui.Token.INFO),
    "TODO": (ui.Icon.CHECK, ui.Token.INFO),
    "TIP": (ui.Icon.SPARKLES, ui.Token.SUCCESS),
    "SUCCESS": (ui.Icon.CHECK, ui.Token.SUCCESS),
    "IMPORTANT": (ui.Icon.FLAG, ui.Token.ACCENT),
    "EXAMPLE": (ui.Icon.CODE, ui.Token.ACCENT),
    "QUOTE": (ui.Icon.FILE_TEXT, ui.Token.TEXT_SECONDARY),
    "WARNING": (ui.Icon.TRIANGLE_ALERT, ui.Token.WARNING),
    "CAUTION": (ui.Icon.TRIANGLE_ALERT, ui.Token.DANGER),
    "DANGER": (ui.Icon.TRIANGLE_ALERT, ui.Token.DANGER),
    "BUG": (ui.Icon.TRIANGLE_ALERT, ui.Token.DANGER),
}


def _block_is_rtl(text_sample: str, default_rtl: bool) -> bool:
    if has_rtl_chars(text_sample):
        return True
    if not default_rtl:
        return False
    # In RTL UI language, keep purely Latin technical snippets LTR unless RTL script appears
    has_latin = any(("A" <= c <= "Z") or ("a" <= c <= "z") for c in text_sample)
    return not has_latin


def _draw_task_checkbox(
    chk_id: str,
    checked: bool,
    line_h: float,
    scale: float,
) -> bool:
    """Draw a baseline-centered interactive GFM task checkbox; returns True when clicked."""
    ctx = get_current_ui()
    box_w = round(18.0 * scale, 1)
    sq = round(15.0 * scale, 1)

    def _paint(u: ui.UI, r: ui.Rect) -> None:
        th = u.theme
        acc = th[ui.Token.ACCENT]
        acc_fg = th[ui.Token.ACCENT_FOREGROUND]
        surf = th[ui.Token.SURFACE]
        bdr = th[ui.Token.BORDER_STRONG]
        mp = u.mouse_pos
        hov = (r.x <= mp.x <= r.x + r.w) and (r.y <= mp.y <= r.y + r.h)

        bx = r.x + (r.w - sq) * 0.5
        by = r.y + (r.h - sq) * 0.5
        rad = round(4.0 * scale, 1)

        if checked:
            u.draw_rect((bx, by, sq, sq), acc, radius=rad)
            p1 = (bx + sq * 0.23, by + sq * 0.53)
            p2 = (bx + sq * 0.43, by + sq * 0.73)
            p3 = (bx + sq * 0.78, by + sq * 0.30)
            u.draw_polyline((p1, p2, p3), acc_fg, thickness=max(1.6, 1.85 * scale))
        else:
            stroke = acc if hov else bdr
            fill = ui.Color(acc.r, acc.g, acc.b, 20) if hov else surf
            u.draw_rect_border((bx, by, sq, sq), fill, stroke, max(1.1, 1.25 * scale), radius=rad)

    res = ctx.canvas(chk_id, box_w, line_h, paint=_paint)
    return bool(res.clicked)


def _draw_bullet_marker(
    mk_id: str,
    marker: str,
    ordered: bool,
    line_h: float,
    font_size: float,
    scale: float,
    is_rtl: bool,
) -> None:
    ctx = get_current_ui()
    min_w = round((22.0 if ordered else 16.0) * scale, 1)
    m = ctx.measure_text(marker, font=ui.FontRole.MEDIUM if ordered else ui.FontRole.BODY, size=font_size)
    col_w = max(min_w, round(m.width + 4.0 * scale, 1))

    def _paint(u: ui.UI, r: ui.Rect) -> None:
        sec = u.theme[ui.Token.TEXT_SECONDARY]
        f_role = ui.FontRole.MEDIUM if ordered else ui.FontRole.BODY
        tm = u.measure_text(marker, font=f_role, size=font_size)
        ty = r.y + max(0.0, (r.h - tm.height) * 0.5)
        if ordered:
            tx = (r.x + 1.0) if is_rtl else max(r.x, r.x + r.w - tm.width - 2.0 * scale)
        else:
            tx = r.x + (r.w - tm.width) * 0.5
        u.draw_text(marker, (tx, ty), sec, size=font_size, font=f_role)

    ctx.canvas(mk_id, col_w, line_h, paint=_paint)


def _render_table_block(
    tbl_id: str,
    block: TableBlock,
    result: MarkdownViewResult,
    *,
    compact: bool,
    default_rtl: bool,
    fallback_width: float,
) -> None:
    ctx = get_current_ui()
    sc = max(0.75, float(ctx.font_scale))
    ncols = len(block.headers)
    if ncols == 0:
        return

    cell_fs = round((12.4 if compact else 13.2) * sc, 2)
    pad_x = round((9.0 if compact else 12.0) * sc, 1)
    pad_y = round((6.0 if compact else 8.0) * sc, 1)
    min_col_w = round(64.0 * sc, 1)

    w_map = _CANVAS_WIDTH_CACHE.setdefault(ctx, {})
    probe = ctx.canvas(f"{tbl_id}__probe", ui.FILL, 0.0)
    if probe.rect.w > 20.0:
        avail_w = probe.rect.w
        w_map[f"{tbl_id}__probe"] = avail_w
    else:
        avail_w = w_map.get(f"{tbl_id}__probe", fallback_width)

    # Measure natural column widths across header + rows
    nat_widths: list[float] = []
    all_rows = [block.headers, *block.rows]
    for c in range(ncols):
        w_max = min_col_w
        for r_idx, row in enumerate(all_rows):
            cell_txt = row[c] if c < len(row) else ""
            plain = _strip_inline_formatting(cell_txt)
            f_role = ui.FontRole.MEDIUM if r_idx == 0 else ui.FontRole.BODY
            mw = ctx.measure_text(plain, font=f_role, size=cell_fs).width + 2.0 * pad_x + 10.0 * sc
            if mw > w_max:
                w_max = min(mw, 380.0 * sc)
        nat_widths.append(w_max)

    inner_avail = max(ncols * min_col_w, avail_w - 2.0)
    nat_sum = sum(nat_widths)
    if nat_sum <= inner_avail:
        # Stretch proportionally to fill available card width cleanly
        extra = inner_avail - nat_sum
        col_widths = [nw + extra * (nw / max(1.0, nat_sum)) for nw in nat_widths]
    else:
        # Compress wide columns proportionally down to inner_avail while respecting min_col_w
        flex_pool = max(0.0, inner_avail - ncols * min_col_w)
        excess_weights = [max(1.0, nw - min_col_w) for nw in nat_widths]
        w_sum = sum(excess_weights)
        col_widths = [min_col_w + flex_pool * (ew / max(1.0, w_sum)) for ew in excess_weights]

    needs_hscroll = sum(col_widths) > avail_w + 4.0
    tbl_dir = ui.TextDirection.RTL if (default_rtl and any(has_rtl_chars(h) for h in block.headers)) else ui.TextDirection.LTR

    def _draw_table_grid() -> None:
        total_tbl_w = sum(col_widths) + 2.0
        with ui.column(
            width=total_tbl_w if needs_hscroll else ui.FILL,
            gap=0,
            border=1.0,
            border_color=ui.Color.BORDER_SUBTLE,
            radius=round(7.0 * sc, 1),
            clip=True,
            direction=tbl_dir,
        ):
            # Header row
            with ui.row(
                width=ui.FILL,
                gap=0,
                bg=ui.Color.SURFACE_MUTED,
                align=ui.Align.STRETCH,
                direction=tbl_dir,
            ):
                for c_idx in range(ncols):
                    cw = col_widths[c_idx]
                    al = block.alignments[c_idx] if c_idx < len(block.alignments) else "left"
                    hdr_txt = block.headers[c_idx]
                    c_rtl = _block_is_rtl(hdr_txt, tbl_dir == ui.TextDirection.RTL)
                    eff_al = "right" if (c_rtl and al == "left") else al
                    with ui.box(width=cw, pad_x=pad_x, pad_y=pad_y):
                        _draw_rich_lines(
                            f"{tbl_id}_th_{c_idx}",
                            (hdr_txt,),
                            result,
                            base_font_size=cell_fs,
                            line_height_mult=1.42,
                            heading_level=4,
                            align=eff_al,
                            is_rtl=c_rtl,
                            fallback_width=max(36.0, cw - 2.0 * pad_x),
                        )

            # Data rows
            for r_idx, row in enumerate(block.rows):
                with ui.box(width=ui.FILL, height=1.0, bg=ui.Color.BORDER_SUBTLE):
                    pass
                row_bg = ui.Color.SURFACE if (r_idx % 2 == 0) else None
                with ui.row(
                    width=ui.FILL,
                    gap=0,
                    bg=row_bg,
                    align=ui.Align.STRETCH,
                    direction=tbl_dir,
                ):
                    for c_idx in range(ncols):
                        cw = col_widths[c_idx]
                        al = block.alignments[c_idx] if c_idx < len(block.alignments) else "left"
                        cell_txt = row[c_idx] if c_idx < len(row) else ""
                        c_rtl = _block_is_rtl(cell_txt, tbl_dir == ui.TextDirection.RTL)
                        eff_al = "right" if (c_rtl and al == "left") else al
                        with ui.box(width=cw, pad_x=pad_x, pad_y=pad_y):
                            _draw_rich_lines(
                                f"{tbl_id}_td_{r_idx}_{c_idx}",
                                (cell_txt,),
                                result,
                                base_font_size=cell_fs,
                                line_height_mult=1.45,
                                heading_level=0,
                                align=eff_al,
                                is_rtl=c_rtl,
                                fallback_width=max(36.0, cw - 2.0 * pad_x),
                            )

    if needs_hscroll:
        with ui.scroll(f"{tbl_id}_hsc", width=ui.FILL, horizontal=True):
            _draw_table_grid()
    else:
        _draw_table_grid()


def _render_blocks(
    prefix_id: str,
    blocks: Sequence[MarkdownBlock],
    result: MarkdownViewResult,
    *,
    compact: bool,
    default_rtl: bool,
    fallback_width: float,
) -> None:
    ctx = get_current_ui()
    sc = max(0.75, float(ctx.font_scale))
    body_fs = round((13.0 if compact else 14.0) * sc, 2)
    body_lhm = 1.48 if compact else 1.58

    heading_specs = {
        1: (round((18.5 if compact else 22.5) * sc, 2), 1.28, True),
        2: (round((16.2 if compact else 18.5) * sc, 2), 1.32, True),
        3: (round((14.6 if compact else 15.8) * sc, 2), 1.36, False),
        4: (round((13.6 if compact else 14.5) * sc, 2), 1.40, False),
        5: (round((13.0 if compact else 13.6) * sc, 2), 1.42, False),
        6: (round((12.4 if compact else 13.0) * sc, 2), 1.42, False),
    }

    for idx, blk in enumerate(blocks):
        bid = f"{prefix_id}_b{idx}"
        is_first = idx == 0

        if isinstance(blk, FrontmatterBlock):
            with ui.row(
                width=ui.FILL,
                gap=round(6.0 * sc, 1),
                pad_x=round(10.0 * sc, 1),
                pad_y=round(6.0 * sc, 1),
                bg=ui.Color.SURFACE_MUTED,
                border=1.0,
                border_color=ui.Color.BORDER_SUBTLE,
                radius=round(6.0 * sc, 1),
                wrap=True,
                align=ui.Align.CENTER,
            ):
                for k, v in blk.items[:8]:
                    ui.badge(f"{k}: {v[:42]}", tone=ui.Tone.NEUTRAL)

        elif isinstance(blk, HeadingBlock):
            h_fs, h_lhm, show_rule = heading_specs.get(blk.level, heading_specs[4])
            top_extra = (
                0.0
                if is_first
                else round(((6.0 if compact else 10.0) if blk.level <= 2 else (4.0 if compact else 6.0)) * sc, 1)
            )
            h_rtl = _block_is_rtl(blk.text, default_rtl)
            with ui.column(width=ui.FILL, pad_top=top_extra, gap=round(4.0 * sc, 1)):
                _draw_rich_lines(
                    bid,
                    (blk.text,),
                    result,
                    base_font_size=h_fs,
                    line_height_mult=h_lhm,
                    heading_level=blk.level,
                    align="right" if h_rtl else "left",
                    is_rtl=h_rtl,
                    fallback_width=fallback_width,
                )
                if show_rule and not compact:
                    with ui.box(width=ui.FILL, height=1.0, bg=ui.Color.BORDER_SUBTLE):
                        pass

        elif isinstance(blk, ParagraphBlock):
            sample = " ".join(blk.lines)
            p_rtl = _block_is_rtl(sample, default_rtl)
            _draw_rich_lines(
                bid,
                blk.lines,
                result,
                base_font_size=body_fs,
                line_height_mult=body_lhm,
                heading_level=0,
                align="right" if p_rtl else "left",
                is_rtl=p_rtl,
                fallback_width=fallback_width,
            )

        elif isinstance(blk, CodeBlock):
            ui.code_block(
                bid,
                blk.code,
                lang=blk.lang or None,
                no_header=not bool(blk.lang),
                size=round((12.0 if compact else 12.6) * sc, 2),
            )

        elif isinstance(blk, HrBlock):
            with ui.column(width=ui.FILL, pad_y=round((2.0 if compact else 5.0) * sc, 1)):
                ui.separator()

        elif isinstance(blk, ListBlock):
            item_gap = round(((3.0 if compact else 4.5) if blk.tight else (6.0 if compact else 9.0)) * sc, 1)
            indent_px = round((16.0 * sc) if blk.depth > 0 else 0.0, 1)
            list_sample = " ".join(" ".join(it.lead_lines) for it in blk.items)
            list_rtl = _block_is_rtl(list_sample, default_rtl)
            with ui.column(
                width=ui.FILL,
                gap=item_gap,
                pad_right=indent_px if list_rtl else 0.0,
                pad_left=0.0 if list_rtl else indent_px,
            ):
                for it_idx, item in enumerate(blk.items):
                    it_id = f"{bid}_i{it_idx}"
                    it_sample = " ".join(item.lead_lines)
                    it_rtl = _block_is_rtl(it_sample, list_rtl)
                    row_dir = ui.TextDirection.RTL if it_rtl else ui.TextDirection.LTR
                    first_lh_est = round(body_fs * body_lhm, 2)
                    marker_gutter = round((22.0 if blk.ordered else 18.0) * sc, 1)
                    body_fb_w = max(48.0, fallback_width - indent_px - marker_gutter - 10.0 * sc)

                    with ui.row(
                        width=ui.FILL,
                        gap=round(8.0 * sc, 1),
                        align=ui.Align.START,
                        direction=row_dir,
                    ):
                        if item.is_task:
                            if _draw_task_checkbox(
                                f"{it_id}_chk_{item.source_line}",
                                item.checked,
                                first_lh_est,
                                sc,
                            ):
                                result.task_toggled = True
                                result.task_line = item.source_line
                                result.task_checked = not item.checked
                        else:
                            _draw_bullet_marker(
                                f"{it_id}_mk",
                                item.marker,
                                blk.ordered,
                                first_lh_est,
                                body_fs,
                                sc,
                                it_rtl,
                            )

                        with ui.column(width=ui.GROW(), gap=round(4.0 * sc, 1)):
                            if item.lead_lines:
                                _draw_rich_lines(
                                    f"{it_id}_txt",
                                    item.lead_lines,
                                    result,
                                    base_font_size=body_fs,
                                    line_height_mult=body_lhm,
                                    heading_level=0,
                                    align="right" if it_rtl else "left",
                                    is_rtl=it_rtl,
                                    muted=(item.is_task and item.checked),
                                    strike_all=False,
                                    fallback_width=body_fb_w,
                                )
                            if item.children:
                                _render_blocks(
                                    f"{it_id}_sub",
                                    item.children,
                                    result,
                                    compact=compact,
                                    default_rtl=it_rtl,
                                    fallback_width=body_fb_w,
                                )

        elif isinstance(blk, CalloutBlock):
            icon_glyph, tok = _CALLOUT_TONES.get(blk.kind, (ui.Icon.INFO, ui.Token.ACCENT))
            bar_col = ctx.theme[tok]
            fill_col = ui.Color(bar_col.r, bar_col.g, bar_col.b, 20)
            bdr_col = ui.Color(bar_col.r, bar_col.g, bar_col.b, 72)
            c_rtl = _block_is_rtl(blk.title, default_rtl)
            c_dir = ui.TextDirection.RTL if c_rtl else ui.TextDirection.LTR
            bar_w = max(3.0, round(3.5 * sc, 1))
            pad_in = round((10.0 if compact else 13.0) * sc, 1)

            with ui.row(
                width=ui.FILL,
                gap=0,
                bg=fill_col,
                border=1.0,
                border_color=bdr_col,
                radius=round(7.0 * sc, 1),
                align=ui.Align.STRETCH,
                clip=True,
                direction=c_dir,
            ):
                with ui.box(width=bar_w, height=ui.FILL, bg=bar_col):
                    pass
                with ui.column(
                    width=ui.GROW(),
                    pad=pad_in,
                    gap=round((5.0 if compact else 7.0) * sc, 1),
                    direction=c_dir,
                ):
                    with ui.row(width=ui.FILL, gap=round(7.0 * sc, 1), align=ui.Align.CENTER, direction=c_dir):
                        ui.icon(icon_glyph, size=round(15.0 * sc, 1), color=bar_col)
                        with ui.box(width=ui.GROW()):
                            _draw_rich_lines(
                                f"{bid}_ctitle",
                                (blk.title,),
                                result,
                                base_font_size=body_fs,
                                line_height_mult=1.35,
                                heading_level=4,
                                align="right" if c_rtl else "left",
                                is_rtl=c_rtl,
                                fallback_width=max(48.0, fallback_width - 42.0 * sc),
                            )
                    if blk.children:
                        _render_blocks(
                            f"{bid}_cbody",
                            blk.children,
                            result,
                            compact=compact,
                            default_rtl=c_rtl,
                            fallback_width=max(48.0, fallback_width - 2.0 * pad_in - bar_w),
                        )

        elif isinstance(blk, BlockquoteBlock):
            bar_col = ctx.theme[ui.Token.BORDER_STRONG]
            surf_m = ctx.theme[ui.Token.SURFACE_MUTED]
            fill_col = ui.Color(surf_m.r, surf_m.g, surf_m.b, 115)
            bq_rtl = default_rtl
            for ch_b in blk.children:
                if isinstance(ch_b, ParagraphBlock) and has_rtl_chars(" ".join(ch_b.lines)):
                    bq_rtl = True
                    break
            bq_dir = ui.TextDirection.RTL if bq_rtl else ui.TextDirection.LTR
            bar_w = max(3.0, round(3.0 * sc, 1))
            pad_x = round((11.0 if compact else 14.0) * sc, 1)
            pad_y = round((7.0 if compact else 9.0) * sc, 1)

            with ui.row(
                width=ui.FILL,
                gap=0,
                bg=fill_col,
                radius=round(6.0 * sc, 1),
                align=ui.Align.STRETCH,
                clip=True,
                direction=bq_dir,
            ):
                with ui.box(width=bar_w, height=ui.FILL, bg=bar_col):
                    pass
                with ui.column(
                    width=ui.GROW(),
                    pad_x=pad_x,
                    pad_y=pad_y,
                    gap=round((6.0 if compact else 8.0) * sc, 1),
                    direction=bq_dir,
                ):
                    _render_blocks(
                        f"{bid}_bq",
                        blk.children,
                        result,
                        compact=compact,
                        default_rtl=bq_rtl,
                        fallback_width=max(48.0, fallback_width - 2.0 * pad_x - bar_w),
                    )

        elif isinstance(blk, TableBlock):
            _render_table_block(
                bid,
                blk,
                result,
                compact=compact,
                default_rtl=default_rtl,
                fallback_width=fallback_width,
            )


def render_markdown(
    id: str,
    text: str,
    *,
    width: ui.SizeLike = ui.FILL,
    compact: bool = False,
    direction: ui.TextDirection = ui.TextDirection.INHERIT,
) -> MarkdownViewResult:
    """Render Markdown with accurate inline/block spacing, GFM callouts, tables, wiki-links & RTL."""
    res = MarkdownViewResult()
    if not text or not text.strip():
        return res

    ctx = get_current_ui()
    sc = max(0.75, float(ctx.font_scale))
    blocks = parse_markdown_document(text, allow_frontmatter=True)
    if not blocks:
        return res

    default_rtl = (direction == ui.TextDirection.RTL) or has_rtl_chars(text[:240])
    block_gap = round((6.5 if compact else 10.0) * sc, 1)

    w_map = _CANVAS_WIDTH_CACHE.setdefault(ctx, {})
    root_probe_key = f"{id}__root_w"
    est_root_w = w_map.get(root_probe_key, max(260.0, float(ctx.viewport_size.x) * 0.42))

    with ui.id_scope(id):
        with ui.column(width=width, gap=block_gap, direction=direction):
            probe = ctx.canvas(root_probe_key, ui.FILL, 0.0)
            if probe.rect.w > 20.0:
                w_map[root_probe_key] = probe.rect.w
                est_root_w = probe.rect.w
            _render_blocks(
                id,
                blocks,
                res,
                compact=compact,
                default_rtl=default_rtl,
                fallback_width=est_root_w,
            )

    if res.hovered_link:
        ctx._lib.cui_set_cursor(ctx._ctx, int(ui.Cursor.POINTER))

    return res
