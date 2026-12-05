"""Appearance, Theme Studio & System Font Customization for Hibi."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import json
from pathlib import Path
import re
import struct
from typing import Any, Iterable, Optional, Sequence

import nexa as ui
from nexa import fonts


# ---------------------------------------------------------------------------
# Color Math & Contrast Helpers
# ---------------------------------------------------------------------------

_HEX_RE = re.compile(r"^#?([0-9a-fA-F]{6})$")


def normalize_hex(value: str, fallback: str = "#18181b") -> str:
    raw = (value or "").strip()
    m = _HEX_RE.match(raw)
    if m:
        return f"#{m.group(1).lower()}"
    if len(raw.lstrip("#")) == 3 and all(c in "0123456789abcdefABCDEF" for c in raw.lstrip("#")):
        s = raw.lstrip("#").lower()
        return f"#{s[0]*2}{s[1]*2}{s[2]*2}"
    return fallback.lower()


def parse_hex_rgb(value: str, fallback: tuple[int, int, int] = (24, 24, 27)) -> tuple[int, int, int]:
    hx = normalize_hex(value, "")
    if len(hx) == 7 and hx.startswith("#"):
        return int(hx[1:3], 16), int(hx[3:5], 16), int(hx[5:7], 16)
    return fallback


def rgb_to_hex(r: int, g: int, b: int) -> str:
    return f"#{max(0, min(255, int(r))):02x}{max(0, min(255, int(g))):02x}{max(0, min(255, int(b))):02x}"


def blend_rgb(
    a: tuple[int, int, int],
    b: tuple[int, int, int],
    t: float,
) -> tuple[int, int, int]:
    k = max(0.0, min(1.0, float(t)))
    return (
        int(round(a[0] + (b[0] - a[0]) * k)),
        int(round(a[1] + (b[1] - a[1]) * k)),
        int(round(a[2] + (b[2] - a[2]) * k)),
    )


def _srgb_channel_lum(c: int) -> float:
    v = max(0.0, min(1.0, c / 255.0))
    return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4


def relative_luminance(rgb: tuple[int, int, int]) -> float:
    return (
        0.2126 * _srgb_channel_lum(rgb[0])
        + 0.7152 * _srgb_channel_lum(rgb[1])
        + 0.0722 * _srgb_channel_lum(rgb[2])
    )


def readable_fg_for(rgb: tuple[int, int, int]) -> ui.Color:
    lum = relative_luminance(rgb)
    # Contrast against white (L=1.0) vs near-black (L=0.005)
    contrast_white = 1.05 / (lum + 0.05)
    contrast_dark = (lum + 0.05) / 0.055
    if contrast_white >= contrast_dark:
        return ui.Color(255, 255, 255, 255)
    return ui.Color(12, 12, 14, 255)


def slugify_theme_id(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (name or "custom-theme").strip().lower()).strip("-")
    return f"custom:{slug or 'theme'}"


# ---------------------------------------------------------------------------
# Geometry & Density Presets
# ---------------------------------------------------------------------------

# (radius_control, radius_panel, radius_surface)
RADIUS_PRESETS: dict[str, tuple[float, float, float]] = {
    "sharp": (0.0, 2.0, 4.0),
    "crisp": (6.0, 8.0, 11.0),
    "default": (10.0, 14.0, 18.0),
    "rounded": (14.0, 20.0, 26.0),
}

RADIUS_LABELS: list[tuple[str, str]] = [
    ("sharp", "Sharp"),
    ("crisp", "Crisp"),
    ("default", "Balanced"),
    ("rounded", "Rounded"),
]

# (control_sm, control_md, control_lg)
DENSITY_PRESETS: dict[str, tuple[float, float, float]] = {
    "compact": (26.0, 32.0, 38.0),
    "default": (30.0, 36.0, 44.0),
    "comfortable": (34.0, 42.0, 50.0),
}

DENSITY_LABELS: list[tuple[str, str]] = [
    ("compact", "Compact"),
    ("default", "Default"),
    ("comfortable", "Spacious"),
]


# ---------------------------------------------------------------------------
# Theme Definitions, Presets & Token Compiler
# ---------------------------------------------------------------------------

@dataclass
class CustomTheme:
    id: str
    name: str
    mode: str = "dark"  # "dark" | "light"
    bg: str = "#18181b"
    surface: str = "#1f1f23"
    surface_raised: str = "#27272c"
    surface_muted: str = "#323238"
    fg: str = "#f4f4f5"
    text_secondary: str = "#a1a1aa"
    text_muted: str = "#71717a"
    border: str = "#3f3f46"
    accent: str = "#3b82f6"
    success: str = "#10b981"
    warning: str = "#f59e0b"
    danger: str = "#ef4444"
    info: str = "#38bdf8"
    builtin: bool = False

    def normalized(self) -> "CustomTheme":
        is_light = self.mode == "light"
        return CustomTheme(
            id=self.id or slugify_theme_id(self.name),
            name=(self.name or "Untitled Theme").strip()[:48],
            mode="light" if is_light else "dark",
            bg=normalize_hex(self.bg, "#f8fafc" if is_light else "#18181b"),
            surface=normalize_hex(self.surface, "#ffffff" if is_light else "#1f1f23"),
            surface_raised=normalize_hex(self.surface_raised, "#f1f5f9" if is_light else "#27272c"),
            surface_muted=normalize_hex(self.surface_muted, "#e2e8f0" if is_light else "#323238"),
            fg=normalize_hex(self.fg, "#0f172a" if is_light else "#f4f4f5"),
            text_secondary=normalize_hex(self.text_secondary, "#475569" if is_light else "#a1a1aa"),
            text_muted=normalize_hex(self.text_muted, "#64748b" if is_light else "#71717a"),
            border=normalize_hex(self.border, "#cbd5e1" if is_light else "#3f3f46"),
            accent=normalize_hex(self.accent, "#2563eb" if is_light else "#3b82f6"),
            success=normalize_hex(self.success, "#059669" if is_light else "#10b981"),
            warning=normalize_hex(self.warning, "#d97706" if is_light else "#f59e0b"),
            danger=normalize_hex(self.danger, "#dc2626" if is_light else "#ef4444"),
            info=normalize_hex(self.info, "#0284c7" if is_light else "#38bdf8"),
            builtin=bool(self.builtin),
        )

    def to_export_dict(self) -> dict[str, Any]:
        d = asdict(self.normalized())
        d.pop("builtin", None)
        return d

    @classmethod
    def from_dict(cls, data: dict[str, Any], *, builtin: bool = False) -> "CustomTheme":
        name = str(data.get("name") or "Custom Theme").strip()[:48]
        raw_id = str(data.get("id") or "").strip()
        if not builtin:
            tid = raw_id if raw_id.startswith("custom:") else slugify_theme_id(name)
        else:
            tid = raw_id or f"preset:{name.lower().replace(' ', '-')}"
        return cls(
            id=tid,
            name=name,
            mode="light" if str(data.get("mode", "dark")).lower() == "light" else "dark",
            bg=str(data.get("bg", "#18181b")),
            surface=str(data.get("surface", "#1f1f23")),
            surface_raised=str(data.get("surface_raised", "#27272c")),
            surface_muted=str(data.get("surface_muted", "#323238")),
            fg=str(data.get("fg", "#f4f4f5")),
            text_secondary=str(data.get("text_secondary", "#a1a1aa")),
            text_muted=str(data.get("text_muted", "#71717a")),
            border=str(data.get("border", "#3f3f46")),
            accent=str(data.get("accent", "#3b82f6")),
            success=str(data.get("success", "#10b981")),
            warning=str(data.get("warning", "#f59e0b")),
            danger=str(data.get("danger", "#ef4444")),
            info=str(data.get("info", "#38bdf8")),
            builtin=builtin,
        ).normalized()


BUILTIN_PRESET_THEMES: tuple[CustomTheme, ...] = (
    CustomTheme(
        id="preset:tokyo-night",
        name="Tokyo Night",
        mode="dark",
        bg="#1a1b26",
        surface="#1f2335",
        surface_raised="#24283b",
        surface_muted="#292e42",
        fg="#c0caf5",
        text_secondary="#a9b1d6",
        text_muted="#565f89",
        border="#3b4261",
        accent="#7aa2f7",
        success="#9ece6a",
        warning="#e0af68",
        danger="#f7768e",
        info="#7dcfff",
        builtin=True,
    ),
    CustomTheme(
        id="preset:catppuccin-mocha",
        name="Catppuccin Mocha",
        mode="dark",
        bg="#1e1e2e",
        surface="#181825",
        surface_raised="#313244",
        surface_muted="#45475a",
        fg="#cdd6f4",
        text_secondary="#bac2de",
        text_muted="#7f849c",
        border="#45475a",
        accent="#cba6f7",
        success="#a6e3a1",
        warning="#f9e2af",
        danger="#f38ba8",
        info="#89b4fa",
        builtin=True,
    ),
    CustomTheme(
        id="preset:nord",
        name="Nord Frost",
        mode="dark",
        bg="#2e3440",
        surface="#3b4252",
        surface_raised="#434c5e",
        surface_muted="#4c566a",
        fg="#eceff4",
        text_secondary="#d8dee9",
        text_muted="#9099ab",
        border="#4c566a",
        accent="#88c0d0",
        success="#a3be8c",
        warning="#ebcb8b",
        danger="#bf616a",
        info="#81a1c1",
        builtin=True,
    ),
    CustomTheme(
        id="preset:rose-pine",
        name="Rose Pine",
        mode="dark",
        bg="#191724",
        surface="#1f1d2e",
        surface_raised="#26233a",
        surface_muted="#403d52",
        fg="#e0def4",
        text_secondary="#908caa",
        text_muted="#6e6a86",
        border="#403d52",
        accent="#ebbcba",
        success="#9ccfd8",
        warning="#f6c177",
        danger="#eb6f92",
        info="#31748f",
        builtin=True,
    ),
    CustomTheme(
        id="preset:gruvbox-dark",
        name="Gruvbox Dark",
        mode="dark",
        bg="#1d2021",
        surface="#282828",
        surface_raised="#32302f",
        surface_muted="#3c3836",
        fg="#ebdbb2",
        text_secondary="#d5c4a1",
        text_muted="#928374",
        border="#504945",
        accent="#fabd2f",
        success="#b8bb26",
        warning="#fe8019",
        danger="#fb4934",
        info="#83a598",
        builtin=True,
    ),
    CustomTheme(
        id="preset:dracula",
        name="Dracula",
        mode="dark",
        bg="#282a36",
        surface="#21222c",
        surface_raised="#343746",
        surface_muted="#44475a",
        fg="#f8f8f2",
        text_secondary="#cfd2e6",
        text_muted="#6272a4",
        border="#44475a",
        accent="#bd93f9",
        success="#50fa7b",
        warning="#f1fa8c",
        danger="#ff5555",
        info="#8be9fd",
        builtin=True,
    ),
    CustomTheme(
        id="preset:solarized-light",
        name="Solarized Light",
        mode="light",
        bg="#fdf6e3",
        surface="#eee8d5",
        surface_raised="#f7f0dc",
        surface_muted="#e4ddc8",
        fg="#073642",
        text_secondary="#586e75",
        text_muted="#839496",
        border="#d3cbb7",
        accent="#268bd2",
        success="#859900",
        warning="#b58900",
        danger="#dc322f",
        info="#2aa198",
        builtin=True,
    ),
    CustomTheme(
        id="preset:paper-ink",
        name="Paper & Ink",
        mode="light",
        bg="#f6f4ef",
        surface="#ffffff",
        surface_raised="#efece4",
        surface_muted="#e5e0d5",
        fg="#1c1917",
        text_secondary="#44403c",
        text_muted="#78716c",
        border="#d6d1c4",
        accent="#2f6f4e",
        success="#15803d",
        warning="#b45309",
        danger="#b91c1c",
        info="#0369a1",
        builtin=True,
    ),
)

BUILTIN_PRESET_MAP: dict[str, CustomTheme] = {t.id: t for t in BUILTIN_PRESET_THEMES}


def derive_theme_from_seed(
    name: str,
    bg_hex: str,
    accent_hex: str,
    *,
    theme_id: str = "",
) -> CustomTheme:
    """Auto-harmonize a complete 13-token accessible theme from Background + Accent."""
    bg_rgb = parse_hex_rgb(bg_hex, (24, 24, 27))
    acc_rgb = parse_hex_rgb(accent_hex, (59, 130, 246))
    lum = relative_luminance(bg_rgb)
    is_light = lum > 0.36

    if is_light:
        white = (255, 255, 255)
        ink = blend_rgb((15, 23, 42), acc_rgb, 0.06)
        surf = blend_rgb(bg_rgb, white, 0.65)
        raised = blend_rgb(bg_rgb, ink, 0.04)
        muted = blend_rgb(bg_rgb, ink, 0.09)
        border = blend_rgb(bg_rgb, ink, 0.17)
        fg = ink
        sec = blend_rgb(ink, bg_rgb, 0.34)
        txt_muted = blend_rgb(ink, bg_rgb, 0.52)
        succ, warn, dng, inf = "#059669", "#d97706", "#dc2626", "#0284c7"
    else:
        white = (255, 255, 255)
        surf = blend_rgb(bg_rgb, white, 0.045)
        raised = blend_rgb(bg_rgb, white, 0.085)
        muted = blend_rgb(bg_rgb, white, 0.135)
        border = blend_rgb(bg_rgb, white, 0.19)
        fg = blend_rgb((244, 244, 246), acc_rgb, 0.06)
        sec = blend_rgb(fg, bg_rgb, 0.28)
        txt_muted = blend_rgb(fg, bg_rgb, 0.52)
        succ, warn, dng, inf = "#10b981", "#f59e0b", "#ef4444", "#38bdf8"

    return CustomTheme(
        id=theme_id or slugify_theme_id(name),
        name=name or "Custom Theme",
        mode="light" if is_light else "dark",
        bg=rgb_to_hex(*bg_rgb),
        surface=rgb_to_hex(*surf),
        surface_raised=rgb_to_hex(*raised),
        surface_muted=rgb_to_hex(*muted),
        fg=rgb_to_hex(*fg),
        text_secondary=rgb_to_hex(*sec),
        text_muted=rgb_to_hex(*txt_muted),
        border=rgb_to_hex(*border),
        accent=rgb_to_hex(*acc_rgb),
        success=succ,
        warning=warn,
        danger=dng,
        info=inf,
        builtin=False,
    )


def compile_accent_tokens(accent_hex: str, *, is_light: bool = False) -> dict[ui.Token, ui.Color]:
    acc = parse_hex_rgb(accent_hex, (59, 130, 246))
    strong = blend_rgb(acc, (0, 0, 0) if is_light else (255, 255, 255), 0.16)
    acc_col = ui.Color(acc[0], acc[1], acc[2], 255)
    return {
        ui.Token.ACCENT: acc_col,
        ui.Token.ACCENT_STRONG: ui.Color(strong[0], strong[1], strong[2], 255),
        ui.Token.ACCENT_SUBTLE: ui.Color(acc[0], acc[1], acc[2], 38 if is_light else 46),
        ui.Token.ACCENT_FOREGROUND: readable_fg_for(acc),
        ui.Token.CONTROL_ON: acc_col,
        ui.Token.FOCUS_RING: ui.Color(acc[0], acc[1], acc[2], 220),
    }


def compile_theme_tokens(theme: CustomTheme) -> dict[ui.Token, ui.Color]:
    """Compile a ``CustomTheme`` into a complete ``ui.Token -> ui.Color`` table."""
    t = theme.normalized()
    is_light = t.mode == "light"

    bg = parse_hex_rgb(t.bg)
    surf = parse_hex_rgb(t.surface)
    raised = parse_hex_rgb(t.surface_raised)
    muted = parse_hex_rgb(t.surface_muted)
    fg = parse_hex_rgb(t.fg)
    sec = parse_hex_rgb(t.text_secondary)
    t_muted = parse_hex_rgb(t.text_muted)
    bdr = parse_hex_rgb(t.border)
    acc = parse_hex_rgb(t.accent)
    succ = parse_hex_rgb(t.success)
    warn = parse_hex_rgb(t.warning)
    dng = parse_hex_rgb(t.danger)
    inf = parse_hex_rgb(t.info)

    bdr_sub = blend_rgb(surf, bdr, 0.55)
    bdr_str = blend_rgb(bdr, fg, 0.28)
    track = blend_rgb(muted, bdr, 0.45)
    track_hov = blend_rgb(track, fg, 0.14)
    ser5 = blend_rgb(acc, dng, 0.48)
    ser6 = blend_rgb(succ, inf, 0.5)

    def _c(rgb: tuple[int, int, int], alpha: int = 255) -> ui.Color:
        return ui.Color(rgb[0], rgb[1], rgb[2], alpha)

    tokens: dict[ui.Token, ui.Color] = {
        ui.Token.BACKGROUND: _c(bg),
        ui.Token.SURFACE: _c(surf),
        ui.Token.SURFACE_RAISED: _c(raised),
        ui.Token.SURFACE_MUTED: _c(muted),
        ui.Token.FOREGROUND: _c(fg),
        ui.Token.TEXT_SECONDARY: _c(sec),
        ui.Token.TEXT_MUTED: _c(t_muted),
        ui.Token.BORDER: _c(bdr),
        ui.Token.BORDER_SUBTLE: _c(bdr_sub),
        ui.Token.BORDER_STRONG: _c(bdr_str),
        ui.Token.SUCCESS: _c(succ),
        ui.Token.WARNING: _c(warn),
        ui.Token.DANGER: _c(dng),
        ui.Token.INFO: _c(inf),
        ui.Token.CONTROL_GLYPH: readable_fg_for(acc),
        ui.Token.CONTROL_TRACK: _c(track),
        ui.Token.CONTROL_TRACK_HOVER: _c(track_hov),
        ui.Token.CONTROL_THUMB: ui.Color(255, 255, 255, 255) if is_light else _c(blend_rgb(fg, (255, 255, 255), 0.5)),
        ui.Token.CONTROL_THUMB_ON: ui.Color(255, 255, 255, 255),
        ui.Token.HOVER: _c(fg, 14 if is_light else 18),
        ui.Token.ACTIVE: _c(fg, 24 if is_light else 28),
        ui.Token.SCRIM: ui.Color(0, 0, 0, 110 if is_light else 155),
        ui.Token.SERIES_1: _c(acc),
        ui.Token.SERIES_2: _c(inf),
        ui.Token.SERIES_3: _c(succ),
        ui.Token.SERIES_4: _c(warn),
        ui.Token.SERIES_5: _c(ser5),
        ui.Token.SERIES_6: _c(ser6),
    }
    tokens.update(compile_accent_tokens(t.accent, is_light=is_light))
    return tokens


def parse_custom_themes_json(raw: str) -> list[CustomTheme]:
    try:
        items = json.loads(raw or "[]")
    except Exception:
        return []
    if not isinstance(items, list):
        return []
    out: list[CustomTheme] = []
    seen: set[str] = set()
    for item in items:
        if isinstance(item, dict):
            ct = CustomTheme.from_dict(item, builtin=False)
            if ct.id not in seen:
                seen.add(ct.id)
                out.append(ct)
    return out


def dump_custom_themes_json(themes: Sequence[CustomTheme]) -> str:
    return json.dumps([t.to_export_dict() for t in themes if not t.builtin], ensure_ascii=False)


# ---------------------------------------------------------------------------
# System Font Discovery & TrueType / OpenType Metadata Reader
# ---------------------------------------------------------------------------

_SKIP_SYMBOL_KEYWORDS = (
    "emoji",
    "wingdings",
    "webdings",
    "dingbats",
    "fontawesome",
    "materialicons",
    "symbols nerd",
    "kacst",
    "pothana",
)


_PERSIAN_NATIVE_KEYWORDS = (
    "vazir",
    "iransans",
    "iran sans",
    "yekan",
    "sahel",
    "shabnam",
    "samim",
    "estedad",
    "tanha",
    "parastoo",
    "nahid",
    "gandom",
    "mikhak",
    "lalezar",
    "noto naskh arabic",
    "noto sans arabic",
    "noto kufi arabic",
    "sf arabic",
    "geeza",
    "amiri",
    "cairo",
    "tajawal",
    "almarai",
)


@dataclass(frozen=True)
class SystemFontFamily:
    family: str
    regular_path: str
    bold_path: str
    is_mono: bool
    supports_rtl: bool = False
    is_persian_native: bool = False
    source: str = "system"  # "system" | "bundled"


_CACHED_SYSTEM_FONTS: Optional[list[SystemFontFamily]] = None


def read_sfnt_metadata(path: Path) -> Optional[tuple[str, str, bool, bool]]:
    """Inspect SFNT headers -> ``(family, subfamily, is_mono, supports_rtl)`` or ``None``."""
    try:
        with path.open("rb") as fh:
            head = fh.read(12)
            if len(head) < 12:
                return None
            magic, num_tables = struct.unpack(">4sH", head[:6])
            if magic == b"ttcf":
                ttc_ext = fh.read(4)
                if len(ttc_ext) < 4:
                    return None
                first_offset = struct.unpack(">I", ttc_ext)[0]
                fh.seek(first_offset)
                sfnt = fh.read(12)
                if len(sfnt) < 12:
                    return None
                num_tables = struct.unpack(">H", sfnt[4:6])[0]
            elif magic not in (b"\x00\x01\x00\x00", b"OTTO", b"true"):
                return None

            if num_tables <= 0 or num_tables > 128:
                return None
            raw_dir = fh.read(num_tables * 16)
            tables: dict[bytes, tuple[int, int]] = {}
            for i in range(num_tables):
                chunk = raw_dir[i * 16 : (i + 1) * 16]
                if len(chunk) < 16:
                    break
                tag, _chk, offset, length = struct.unpack(">4sIII", chunk)
                tables[tag] = (offset, length)

            # Exclude bitmap-only color emoji fonts that lack scalable vector outlines
            if not (tables.keys() & {b"glyf", b"CFF ", b"CFF2"}):
                return None

            stem_low = path.stem.lower()
            is_mono = ("mono" in stem_low) or ("code" in stem_low) or ("console" in stem_low)
            if b"post" in tables:
                off, ln = tables[b"post"]
                if ln >= 16:
                    fh.seek(off + 12)
                    post_fixed = fh.read(4)
                    if len(post_fixed) == 4 and struct.unpack(">I", post_fixed)[0] != 0:
                        is_mono = True

            supports_rtl = False
            if b"OS/2" in tables:
                off, ln = tables[b"OS/2"]
                if ln >= 58:
                    fh.seek(off + 42)
                    ur_bytes = fh.read(16)
                    if len(ur_bytes) == 16:
                        ur1, ur2, ur3, _ur4 = struct.unpack(">IIII", ur_bytes)
                        # Bit 13 of ur1 = Arabic (0600-06FF); Presentation Forms B (ur2 bit 31) & A (ur3 bit 3)
                        if (ur1 & (1 << 13)) or (ur2 & (1 << 31)) or (ur3 & (1 << 3)):
                            supports_rtl = True

            family, subfam = "", ""
            pref_fam, pref_sub = "", ""
            if b"name" in tables:
                off, ln = tables[b"name"]
                fh.seek(off)
                nbuf = fh.read(min(ln, 65536))
                if len(nbuf) >= 6:
                    _fmt, count, str_off = struct.unpack(">HHH", nbuf[:6])
                    for i in range(min(count, 220)):
                        rec = nbuf[6 + i * 12 : 6 + (i + 1) * 12]
                        if len(rec) < 12:
                            break
                        pid, eid, lid, nid, rlen, roff = struct.unpack(">HHHHHH", rec)
                        if nid not in (1, 2, 16, 17):
                            continue
                        s_start = str_off + roff
                        raw_s = nbuf[s_start : s_start + rlen]
                        if pid in (0, 3):
                            if pid == 3 and lid not in (0x0409, 0x0000) and (
                                (nid == 1 and family) or (nid == 2 and subfam)
                            ):
                                continue
                            val = raw_s.decode("utf-16-be", errors="ignore").strip("\x00").strip()
                        elif pid == 1 and eid == 0:
                            val = raw_s.decode("mac_roman", errors="ignore").strip("\x00").strip()
                        else:
                            continue
                        if not val:
                            continue
                        if nid == 1:
                            family = val
                        elif nid == 2:
                            subfam = val
                        elif nid == 16:
                            pref_fam = val
                        elif nid == 17:
                            pref_sub = val

            fam_out = (pref_fam or family or path.stem).strip()
            sub_out = (pref_sub or subfam or "Regular").strip()
            if not fam_out or fam_out.startswith("."):
                return None
            if any(k in fam_out.lower() for k in _PERSIAN_NATIVE_KEYWORDS):
                supports_rtl = True
            return fam_out, sub_out, is_mono, supports_rtl
    except OSError:
        return None


def _regular_rank(subfamily: str, stem: str) -> tuple[int, int]:
    low = f"{subfamily} {stem}".lower()
    score = 0
    if any(w in low for w in ("italic", "oblique")):
        score += 20
    if any(w in low for w in ("condensed", "narrow", "compressed")):
        score += 10
    if any(w in low for w in ("bold", "black", "heavy", "extrabold", "light", "thin", "hairline")):
        score += 8
    if any(w in low for w in ("regular", "book", "normal", "roman")):
        score -= 2
    return score, len(stem)


def _bold_rank(subfamily: str, stem: str) -> tuple[int, int]:
    low = f"{subfamily} {stem}".lower()
    score = 0
    if any(w in low for w in ("italic", "oblique")):
        score += 20
    if any(w in low for w in ("condensed", "narrow", "compressed")):
        score += 10
    if any(w in low for w in ("semibold", "demibold", "bold", "medium")):
        score -= 6
    elif any(w in low for w in ("black", "heavy", "extrabold")):
        score -= 2
    else:
        score += 6
    return score, len(stem)


def discover_system_fonts(
    *,
    force_refresh: bool = False,
    dirs: Optional[Iterable[Path]] = None,
) -> list[SystemFontFamily]:
    """Return installed scalable font families (cached once per process unless ``force_refresh=True``)."""
    global _CACHED_SYSTEM_FONTS
    if dirs is None and not force_refresh and _CACHED_SYSTEM_FONTS is not None:
        return _CACHED_SYSTEM_FONTS

    raw_paths = fonts.list_system_fonts(dirs, limit=700)
    buckets: dict[str, dict[str, Any]] = {}

    for p in raw_paths:
        # Prefer .ttf/.otf over .ttc when both exist; CUI's loader handles single-face outlines cleanly
        meta = read_sfnt_metadata(p)
        if meta is None:
            continue
        fam, sub, is_mono, supports_rtl = meta
        fam_low = fam.lower()
        if any(skip in fam_low for skip in _SKIP_SYMBOL_KEYWORDS):
            continue
        is_fa_native = any(k in fam_low for k in _PERSIAN_NATIVE_KEYWORDS)
        ttc_penalty = 4 if p.suffix.lower() == ".ttc" else 0
        r_rank = (_regular_rank(sub, p.stem)[0] + ttc_penalty, len(p.stem))
        b_rank = (_bold_rank(sub, p.stem)[0] + ttc_penalty, len(p.stem))

        entry = buckets.get(fam)
        if entry is None:
            buckets[fam] = {
                "family": fam,
                "reg": (r_rank, str(p)),
                "bold": (b_rank, str(p)),
                "is_mono": is_mono,
                "supports_rtl": supports_rtl,
                "is_persian_native": is_fa_native,
                "source": "system",
            }
        else:
            if r_rank < entry["reg"][0]:
                entry["reg"] = (r_rank, str(p))
            if b_rank < entry["bold"][0]:
                entry["bold"] = (b_rank, str(p))
            if is_mono:
                entry["is_mono"] = True
            if supports_rtl:
                entry["supports_rtl"] = True
            if is_fa_native:
                entry["is_persian_native"] = True

    # Always offer bundled Noto Sans JP as a selectable font even on bare systems
    bundled_jp = Path(__file__).parent / "assets" / "NotoSansJP.ttf"
    if bundled_jp.is_file() and "Noto Sans JP" not in buckets:
        buckets["Noto Sans JP"] = {
            "family": "Noto Sans JP",
            "reg": ((0, 0), str(bundled_jp)),
            "bold": ((0, 0), str(bundled_jp)),
            "is_mono": False,
            "supports_rtl": False,
            "is_persian_native": False,
            "source": "bundled",
        }

    result = [
        SystemFontFamily(
            family=v["family"],
            regular_path=v["reg"][1],
            bold_path=v["bold"][1],
            is_mono=bool(v["is_mono"]),
            supports_rtl=bool(v["supports_rtl"]),
            is_persian_native=bool(v["is_persian_native"]),
            source=v["source"],
        )
        for v in buckets.values()
    ]
    result.sort(key=lambda item: item.family.lower())

    if dirs is None:
        _CACHED_SYSTEM_FONTS = result
    return result


def resolve_font_spec(
    spec: str,
    catalog: Optional[Sequence[SystemFontFamily]] = None,
) -> Optional[tuple[str, str]]:
    """Resolve ``spec`` (``""``, ``"family:..."``, or ``"file:..."``) -> ``(regular_path, bold_path)`` or ``None``."""
    clean = (spec or "").strip()
    if not clean:
        return None
    raw_file = clean[5:].strip() if clean.startswith("file:") else (clean if ("/" in clean or "\\" in clean or clean.lower().endswith((".ttf", ".otf", ".ttc"))) else "")
    if raw_file:
        fp = Path(raw_file).expanduser()
        if fp.is_file():
            meta = read_sfnt_metadata(fp)
            if meta is not None:
                fam_low = meta[0].lower()
                best_bold = fp
                best_rank = _bold_rank(meta[1], fp.stem)
                try:
                    for sib in fp.parent.iterdir():
                        if sib.suffix.lower() in (".ttf", ".otf") and sib.is_file():
                            smeta = read_sfnt_metadata(sib)
                            if smeta is not None and smeta[0].lower() == fam_low:
                                br = _bold_rank(smeta[1], sib.stem)
                                if br < best_rank:
                                    best_rank = br
                                    best_bold = sib
                except OSError:
                    pass
                return str(fp), str(best_bold)
            return str(fp), str(fp)
        if clean.startswith("file:"):
            return None

    fam_name = clean[7:].strip() if clean.startswith("family:") else clean
    if not fam_name:
        return None
    fams = catalog if catalog is not None else discover_system_fonts()
    target = fam_name.lower()
    for item in fams:
        if item.family.lower() == target and Path(item.regular_path).is_file():
            bold_p = item.bold_path if Path(item.bold_path).is_file() else item.regular_path
            return item.regular_path, bold_p

    found = fonts.find_system_font(fam_name)
    if found is not None and found.is_file():
        found_b = fonts.find_system_font(fam_name, bold=True)
        return str(found), str(found_b if (found_b and found_b.is_file()) else found)
    return None


def format_font_spec_label(spec: str, *, default_label: str = "Built-in Default") -> str:
    clean = (spec or "").strip()
    if not clean:
        return default_label
    if clean.startswith("file:"):
        return f"File: {Path(clean[5:].strip()).name}"
    if clean.startswith("family:"):
        return clean[7:].strip() or default_label
    return clean
