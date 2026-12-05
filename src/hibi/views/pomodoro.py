"""Pomodorus-Inspired Pomodoro Studio & Focus Profile View for Hibi.

Brings the iconic monochrome architectural stage of `yazdanctx/pomodorus`
to Hibi:
- Pitch-black `#000000` stage (adapts cleanly to Light Mode), warm `#44403c` 1px borders,
  `0px` sharp corners, giant tabular clocks (`۲۵:۰۰` in Persian / `25:00` in English),
  and the user's own app accent reserved exclusively for live & ringing escalation.
- Seamless Task Picker bar (`یه تسک انتخاب کن`) with search & inline task creation.
- Confirmed transitions: Ringing screen counts up in the accent color (`+۰۰:۰۱`), credits
  nominal work immediately, and deducts ring time from the earned break.
- Open-ended Blackhole (`∞`) focus mode + 3-second Fast Demo mode + 7d/30d/90d Focus Profile.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
import time

import nexa as ui
from nexa._context_var import get_current_ui

from ..i18n import rtl_input, rtl_search, tr
from ..pomodoro import (
    MAX_LONG_MIN,
    MAX_PER_CYCLE,
    MAX_SHORT_MIN,
    MAX_WORK_MIN,
    MIN_LONG_MIN,
    MIN_PER_CYCLE,
    MIN_SHORT_MIN,
    MIN_WORK_MIN,
    PomodoroSession,
    fa_digits,
    format_focus_hm,
    format_focus_words,
    format_pomo_clock,
    format_pomo_elapsed_clock,
    format_pomo_ring,
)
from ..state import HibiState

# --- View-local UI State ---
_picker_open: bool = False
_picker_search: str = ""
_picker_kind_idx: int = 0  # 0=All, 1=Todos, 2=Milestones
_picker_creating: bool = False
_picker_new_title: str = ""
_picker_new_is_ms: bool = False
_settings_open: bool = False

_profile_range_idx: int = 0  # 0=7d, 1=30d, 2=90d
_profile_day_offset: int = 0  # 0=today, -1=yesterday, ...


@dataclass(frozen=True)
class _PomoPalette:
    bg: ui.Color
    surface: ui.Color
    hover: ui.Color
    fg: ui.Color
    muted_fg: ui.Color
    muted_bg: ui.Color
    border: ui.Color
    primary_bg: ui.Color
    primary_hover: ui.Color
    primary_fg: ui.Color
    accent: ui.Color
    accent_dim: ui.Color


def _palette_for(state: HibiState) -> _PomoPalette:
    """Exact Pomodorus tokens in Dark Mode, with a clean high-contrast paper twin in Light Mode.

    While a session is live the whole app adopts the pitch-black monochrome
    style regardless of the user theme, so the view stays on the dark stage too.
    The escalation color follows the user's own app accent, read live from the
    active theme (never a hardcoded rose).
    """
    acc = ui.Color(244, 63, 94, 255)
    ui_ctx = ui.try_get_current_ui()
    if ui_ctx is not None:
        c = ui_ctx.theme[ui.Token.ACCENT]
        acc = ui.Color(c.r, c.g, c.b, 255)
    if state.theme == "light" and not state.pomodoro.is_active:
        return _PomoPalette(
            bg=ui.Color(250, 250, 249, 255),
            surface=ui.Color(255, 255, 255, 255),
            hover=ui.Color(240, 240, 238, 255),
            fg=ui.Color(12, 12, 12, 255),
            muted_fg=ui.Color(115, 115, 115, 255),
            muted_bg=ui.Color(226, 226, 224, 255),
            border=ui.Color(205, 200, 195, 255),
            primary_bg=ui.Color(18, 18, 18, 255),
            primary_hover=ui.Color(42, 42, 42, 255),
            primary_fg=ui.Color(255, 255, 255, 255),
            accent=acc,
            accent_dim=ui.Color(acc.r, acc.g, acc.b, 38),
        )
    # Exact Pomodorus pitch-black palette (`oklch(0 0 0)` + `hsl(24 6% 25%)` + the user's accent)
    return _PomoPalette(
        bg=ui.Color(0, 0, 0, 255),
        surface=ui.Color(8, 8, 8, 255),
        hover=ui.Color(26, 26, 26, 255),
        fg=ui.Color(255, 255, 255, 255),
        muted_fg=ui.Color(163, 163, 163, 255),
        muted_bg=ui.Color(38, 38, 38, 255),
        border=ui.Color(68, 64, 60, 255),
        primary_bg=ui.Color(235, 235, 235, 255),
        primary_hover=ui.Color(255, 255, 255, 255),
        primary_fg=ui.Color(0, 0, 0, 255),
        accent=acc,
        accent_dim=ui.Color(acc.r, acc.g, acc.b, 42),
    )


# ---------------------------------------------------------------------------
# Custom Sharp-Cornered (`radius=0`) Pomodorus Canvas Primitives
# ---------------------------------------------------------------------------

def _fit_text_ellipsis(
    ctx: ui.UI,
    text: str,
    *,
    font: ui.FontRole | int = ui.FontRole.BODY,
    size: float = 14.0,
    max_width: float = 0.0,
) -> str:
    """Truncate ``text`` with ``…`` only when its measured pixel width exceeds ``max_width``."""
    if not text or max_width <= 8.0:
        return text
    if ctx.measure_text(text, font=font, size=size).width <= max_width:
        return text
    ell = "…"
    if ctx.measure_text(ell, font=font, size=size).width >= max_width:
        return ell
    lo, hi = 0, len(text)
    best = ell
    while lo <= hi:
        mid = (lo + hi) // 2
        cand = text[:mid].rstrip() + ell
        if ctx.measure_text(cand, font=font, size=size).width <= max_width:
            best = cand
            lo = mid + 1
        else:
            hi = mid - 1
    return best


def _sharp_button(
    btn_id: str,
    label: str,
    pal: _PomoPalette,
    *,
    width: ui.SizeLike = 160.0,
    height: float = 40.0,
    variant: str = "outline",  # "primary" | "outline" | "ghost" | "accent"
    icon: str = "",
    selected: bool = False,
    disabled: bool = False,
    font_size: float = 14.0,
    align: str = "center",  # "center" | "start"
    is_rtl: bool = False,
) -> bool:
    """Sharp 0px-radius Pomodorus button with dynamic text-width fit so labels & ``∞`` never clip."""
    state_holder: dict[str, bool] = {"hovered": False}
    icon_w = 16.0 if icon else 0.0
    gap = 8.0 if (icon and label) else 0.0

    ctx_now = ui.try_get_current_ui()
    eff_width: ui.SizeLike = width
    eff_height = float(height)
    if ctx_now is not None and label:
        m_pre = ctx_now.measure_text(label, font=ui.FontRole.MEDIUM, size=font_size)
        eff_height = max(eff_height, m_pre.height + 12.0)
        if isinstance(width, (int, float)):
            pad_h = 28.0 if label and len(label) > 2 else 14.0
            eff_width = max(float(width), icon_w + gap + m_pre.width + pad_h)

    def _paint(ctx: ui.UI, r: ui.Rect) -> None:
        hov = state_holder["hovered"] and not disabled
        alpha_mul = 0.38 if disabled else 1.0

        def _fade(c: ui.Color) -> ui.Color:
            return ui.Color(c.r, c.g, c.b, max(1, int(c.a * alpha_mul)))

        if variant == "primary":
            bg = _fade(pal.primary_hover if hov else pal.primary_bg)
            txt_c = _fade(pal.primary_fg)
            ctx.draw_rect(r, bg, radius=0.0)
        elif variant == "accent":
            bg = pal.accent_dim if hov else pal.bg
            bdr = _fade(pal.accent)
            txt_c = _fade(pal.accent)
            ctx.draw_rect_border(r, bg, bdr, 1.0, radius=0.0)
        elif variant == "ghost":
            if hov or selected:
                ctx.draw_rect(r, pal.hover, radius=0.0)
            txt_c = _fade(pal.fg if (hov or selected) else pal.muted_fg)
        else:  # "outline"
            bg = pal.hover if (hov or selected) else pal.bg
            bdr = _fade(pal.fg if selected else pal.border)
            txt_c = _fade(pal.fg)
            ctx.draw_rect_border(r, bg, bdr, 1.0, radius=0.0)

        avail_txt_w = max(12.0, r.w - 24.0 - icon_w - gap)
        draw_lbl = (
            _fit_text_ellipsis(ctx, label, font=ui.FontRole.MEDIUM, size=font_size, max_width=avail_txt_w)
            if label
            else ""
        )
        m = ctx.measure_text(draw_lbl, font=ui.FontRole.MEDIUM, size=font_size) if draw_lbl else None
        tw = m.width if m else 0.0
        th = m.height if m else font_size
        total_w = icon_w + gap + tw

        if align == "start":
            if is_rtl:
                right_x = r.x + r.w - 14.0
                if icon:
                    iy = r.y + (r.h - 16.0) * 0.5
                    ctx.draw_icon(icon, (right_x - 16.0, iy, 16.0, 16.0), txt_c, size=15.0)
                    right_x -= icon_w + gap
                if draw_lbl:
                    ty = r.y + (r.h - th) * 0.5
                    ctx.draw_text(draw_lbl, (max(r.x + 10.0, right_x - tw), ty), txt_c, size=font_size, font=ui.FontRole.MEDIUM)
                return
            sx = r.x + 14.0
        else:
            sx = max(r.x + 8.0, r.x + (r.w - total_w) * 0.5)

        if icon:
            iy = r.y + (r.h - 16.0) * 0.5
            ctx.draw_icon(icon, (sx, iy, 16.0, 16.0), txt_c, size=15.0)
            sx += icon_w + gap
        if draw_lbl:
            ty = r.y + (r.h - th) * 0.5
            ctx.draw_text(draw_lbl, (sx, ty), txt_c, size=font_size, font=ui.FontRole.MEDIUM)

    res = ui.canvas(btn_id, eff_width, eff_height, paint=_paint)
    state_holder["hovered"] = res.hovered
    return bool(res.clicked and not disabled)


def _draw_nav_timer_badge(
    state: HibiState,
    pal: _PomoPalette,
    now: float,
    active: bool,
) -> bool:
    """Exact Pomodorus NavBar timer badge with 3-stage escalation:
    - Idle: `⏱ Timer / تایمر`
    - Running: accent scan frame icon + muted tabular countdown (`24:57` or `∞ 00:12`)
    - Ringing: full accent border + bell + `+00:01` count-up
    """
    pomo = state.pomodoro
    sess = pomo.session
    fa = state.is_rtl

    if sess is None:
        return _sharp_button(
            "pomo_nav_timer_idle",
            tr(state, "pomo_timer"),
            pal,
            width=112.0,
            height=36.0,
            variant="outline",
            icon=ui.Icon.CLOCK,
            selected=active,
            font_size=13.5,
        )

    ringing = sess.is_ringing(now)
    if ringing:
        txt = format_pomo_ring(sess.ring_elapsed_seconds(now), fa=fa)
    elif sess.is_blackhole:
        txt = f"∞  {format_pomo_elapsed_clock(sess.elapsed_seconds(now), fa=fa)}"
    else:
        txt = format_pomo_clock(sess.remaining_seconds(now), fa=fa)

    ctx_now = ui.try_get_current_ui()
    m_pre = ctx_now.measure_text(txt, font=ui.FontRole.MEDIUM, size=13.5) if ctx_now is not None else None
    badge_w = max(132.0, 24.0 + (m_pre.width if m_pre else 72.0) + 28.0)
    badge_h = max(36.0, (m_pre.height if m_pre else 18.0) + 14.0)

    def _paint(ctx: ui.UI, r: ui.Rect) -> None:
        bdr = pal.accent if ringing else (pal.fg if active else pal.border)
        bg = pal.accent_dim if ringing else (pal.hover if active else pal.bg)
        ctx.draw_rect_border(r, bg, bdr, 1.0, radius=0.0)

        m = ctx.measure_text(txt, font=ui.FontRole.MEDIUM, size=13.5)
        total_w = 16.0 + 8.0 + m.width
        sx = max(r.x + 10.0, r.x + (r.w - total_w) * 0.5)
        iy = r.y + (r.h - 14.0) * 0.5

        if ringing:
            ctx.draw_icon(ui.Icon.BELL, (sx, iy, 15.0, 15.0), pal.accent, size=14.0)
            ctx.draw_text(txt, (sx + 23.0, r.y + (r.h - m.height) * 0.5), pal.accent, size=13.5, font=ui.FontRole.MEDIUM)
        else:
            ic = pal.accent
            bx, by, bs = sx + 1.0, iy + 1.0, 12.0
            arm = 3.5
            ctx.draw_line((bx, by), (bx + arm, by), ic, 1.6)
            ctx.draw_line((bx, by), (bx, by + arm), ic, 1.6)
            ctx.draw_line((bx + bs, by), (bx + bs - arm, by), ic, 1.6)
            ctx.draw_line((bx + bs, by), (bx + bs, by + arm), ic, 1.6)
            ctx.draw_line((bx, by + bs), (bx + arm, by + bs), ic, 1.6)
            ctx.draw_line((bx, by + bs), (bx, by + bs - arm), ic, 1.6)
            ctx.draw_line((bx + bs, by + bs), (bx + bs - arm, by + bs), ic, 1.6)
            ctx.draw_line((bx + bs, by + bs), (bx + bs, by + bs - arm), ic, 1.6)

            ctx.draw_text(
                txt,
                (sx + 22.0, r.y + (r.h - m.height) * 0.5),
                pal.fg if active else pal.muted_fg,
                size=13.5,
                font=ui.FontRole.MEDIUM,
            )

    res = ui.canvas("pomo_nav_timer_live", badge_w, badge_h, paint=_paint)
    return res.clicked


def _draw_cycle_dots(count: int, per_cycle: int, pal: _PomoPalette) -> None:
    """Exact Pomodorus `CycleDots`: sharp `8x8px` squares (`rounded-none`), `8px` gap."""
    total = max(1, int(per_cycle))
    lit = min(max(0, int(count)), total)
    dot_size = 8.0
    gap = 8.0
    w = total * dot_size + (total - 1) * gap

    def _paint(ctx: ui.UI, r: ui.Rect) -> None:
        sx = r.x + (r.w - w) * 0.5
        sy = r.y + (r.h - dot_size) * 0.5
        for i in range(total):
            dx = sx + i * (dot_size + gap)
            col = pal.fg if i < lit else pal.muted_bg
            ctx.draw_rect((dx, sy, dot_size, dot_size), col, radius=0.0)

    ui.canvas("pomo_cycle_dots", w + 4.0, 14.0, paint=_paint)


def _draw_progress_bar(ratio: float, is_rtl: bool, pal: _PomoPalette, width: float = 320.0) -> None:
    """Exact Pomodorus `ProgressBar`: `4px` tall monochrome track, fills from right in RTL."""
    clamped = min(1.0, max(0.0, float(ratio)))

    def _paint(ctx: ui.UI, r: ui.Rect) -> None:
        ctx.draw_rect((r.x, r.y, r.w, r.h), pal.muted_bg, radius=0.0)
        fill_w = r.w * clamped
        if fill_w > 0.5:
            fx = (r.x + r.w - fill_w) if is_rtl else r.x
            ctx.draw_rect((fx, r.y, fill_w, r.h), pal.fg, radius=0.0)

    ui.canvas("pomo_progress_bar", width, 4.0, paint=_paint)


def _draw_task_picker_trigger(
    label: str,
    has_selection: bool,
    is_rtl: bool,
    pal: _PomoPalette,
    *,
    is_milestone: bool = False,
) -> bool:
    """Top full-width 44px sharp bordered Task Picker bar (`07-start-screen.png`)."""

    def _paint(ctx: ui.UI, r: ui.Rect) -> None:
        ctx.draw_rect_border(r, pal.bg, pal.border, 1.0, radius=0.0)
        txt_col = pal.fg if has_selection else pal.muted_fg
        icon_pad = 22.0 if is_milestone else 0.0
        avail_w = max(24.0, r.w - 58.0 - icon_pad)
        fitted = _fit_text_ellipsis(ctx, label, font=ui.FontRole.BODY, size=14.0, max_width=avail_w)
        m = ctx.measure_text(fitted, font=ui.FontRole.BODY, size=14.0)
        ty = r.y + (r.h - m.height) * 0.5

        if is_rtl:
            right_edge = r.x + r.w - 18.0
            if is_milestone:
                ctx.draw_icon(ui.Icon.FLAG, (right_edge - 15.0, r.y + (r.h - 15.0) * 0.5, 15.0, 15.0), pal.accent, size=14.0)
                right_edge -= icon_pad
            tx = max(r.x + 36.0, right_edge - m.width)
            chev_x = r.x + 16.0
        else:
            left_edge = r.x + 18.0
            if is_milestone:
                ctx.draw_icon(ui.Icon.FLAG, (left_edge, r.y + (r.h - 15.0) * 0.5, 15.0, 15.0), pal.accent, size=14.0)
                left_edge += icon_pad
            tx = left_edge
            chev_x = r.x + r.w - 28.0

        ctx.draw_text(fitted, (tx, ty), txt_col, size=14.0, font=ui.FontRole.BODY)
        cy = r.y + r.h * 0.5
        ctx.draw_line((chev_x, cy - 2.5), (chev_x + 4.0, cy - 6.5), pal.muted_fg, 1.4)
        ctx.draw_line((chev_x + 4.0, cy - 6.5), (chev_x + 8.0, cy - 2.5), pal.muted_fg, 1.4)
        ctx.draw_line((chev_x, cy + 2.5), (chev_x + 4.0, cy + 6.5), pal.muted_fg, 1.4)
        ctx.draw_line((chev_x + 4.0, cy + 6.5), (chev_x + 8.0, cy + 2.5), pal.muted_fg, 1.4)

    res = ui.canvas("pomo_task_picker_bar", ui.FILL, 44.0, paint=_paint)
    return res.clicked


def _draw_giant_clock(
    clock_id: str,
    text: str,
    color: ui.Color,
    size: float = 72.0,
    *,
    full_width: bool = False,
    min_width: float = 236.0,
) -> None:
    """Centered giant display clock with dynamic sizing so ``∞`` & hours never clip."""
    ctx_now = ui.try_get_current_ui()
    m_pre = ctx_now.measure_text(text, font=ui.FontRole.DISPLAY, size=size) if ctx_now is not None else None
    box_h = max(size + 28.0, (m_pre.height if m_pre else size) + 22.0)
    box_w: ui.SizeLike = (
        ui.FILL
        if full_width
        else max(float(min_width), (m_pre.width if m_pre else 240.0) + 40.0)
    )

    def _paint(ctx: ui.UI, r: ui.Rect) -> None:
        eff_size = size
        m = ctx.measure_text(text, font=ui.FontRole.DISPLAY, size=eff_size)
        if m.width > r.w - 16.0 and m.width > 1.0:
            eff_size = max(28.0, eff_size * ((r.w - 16.0) / m.width))
            m = ctx.measure_text(text, font=ui.FontRole.DISPLAY, size=eff_size)
        tx = max(r.x + 6.0, r.x + (r.w - m.width) * 0.5)
        ty = r.y + (r.h - m.height) * 0.5
        ctx.draw_text(text, (tx, ty), color, size=eff_size, font=ui.FontRole.DISPLAY)

    ui.canvas(clock_id, box_w, box_h, paint=_paint)


# ---------------------------------------------------------------------------
# Main View Entry Point
# ---------------------------------------------------------------------------

def draw_pomodoro(state: HibiState) -> None:
    proj = state.active_project
    if not proj:
        return

    now = time.monotonic()
    state.pomodoro.tick(now=now)
    pal = _palette_for(state)
    sess = state.pomodoro.session

    with ui.column(
        width=ui.FILL,
        height=ui.FILL,
        bg=pal.bg,
        fg=pal.fg,
        align=ui.Align.CENTER,
        direction=state.direction,
    ):
        # Centered architectural frame (`max-w-xl` = 620px with subtle side borders like Pomodorus)
        with ui.column(
            width=ui.FILL,
            max_width=round(640.0 * max(1.0, min(1.35, state.ui_scale))),
            height=ui.FILL,
            border_color=pal.border,
            pad_x=28.0,
            pad_y=18.0,
            gap=16.0,
            direction=state.direction,
        ):
            # --- Pomodorus Top NavBar (`h-14` fixed height) ---
            with ui.row(width=ui.FILL, height=52.0, align=ui.Align.CENTER, gap=10):
                if _draw_nav_timer_badge(state, pal, now, active=(state.pomo_tab == 0)):
                    state.pomo_tab = 0

                if _sharp_button(
                    "pomo_nav_profile",
                    tr(state, "pomo_profile"),
                    pal,
                    width=112.0,
                    height=36.0,
                    variant="outline",
                    selected=(state.pomo_tab == 1),
                    font_size=13.5,
                ):
                    state.pomo_tab = 1

                # Subtle sound toggle button
                snd_icon = ui.Icon.BELL if state.pomodoro.sound_enabled else ui.Icon.VOLUME_X
                if _sharp_button(
                    "pomo_nav_sound",
                    "",
                    pal,
                    width=36.0,
                    height=36.0,
                    variant="ghost",
                    icon=snd_icon,
                    selected=state.pomodoro.sound_enabled,
                ):
                    state.pomodoro.set_sound_enabled(not state.pomodoro.sound_enabled)

                # (Pomodorus tomato emblem removed per user request)

            # --- Active Tab Content ---
            if state.pomo_tab == 1:
                _draw_focus_profile_tab(state, proj["id"], pal, now)
            else:
                _draw_timer_stage_tab(state, proj["id"], pal, now)


# ---------------------------------------------------------------------------
# TAB 0: Pomodorus Stage (Start / Picker / Settings / Running / Ringing)
# ---------------------------------------------------------------------------

def _session_display_label(state: HibiState, sess: PomodoroSession) -> str:
    if sess.kind == "short_break":
        return tr(state, "pomo_short_break")
    if sess.kind == "long_break":
        return tr(state, "pomo_long_break")
    return sess.task_title or tr(state, "project_work")


def _draw_timer_stage_tab(state: HibiState, pid: str, pal: _PomoPalette, now: float) -> None:
    global _picker_open, _settings_open

    pomo = state.pomodoro
    sess = pomo.session
    vh = float(get_current_ui().viewport_size.y)
    stage_pad_y = max(20.0, (vh - 540.0 * state.ui_scale) * 0.42)

    with ui.scroll("pomo_stage_scroll", width=ui.FILL, height=ui.GROW()):
        with ui.column(
            width=ui.FILL,
            pad_y=stage_pad_y,
            align=ui.Align.CENTER,
            justify=ui.Justify.CENTER,
            gap=0.0,
        ):
            if sess is None:
                if _picker_open:
                    _draw_task_picker_dialog(state, pid, pal)
                elif _settings_open:
                    _draw_intervals_dialog(state, pal)
                else:
                    _draw_start_screen(state, pid, pal)
            elif sess.is_ringing(now):
                _draw_ringing_screen(state, sess, pal, now)
            else:
                _draw_running_screen(state, sess, pal, now)


def _draw_start_screen(state: HibiState, pid: str, pal: _PomoPalette) -> None:
    global _picker_open, _settings_open

    pomo = state.pomodoro
    fa = state.is_rtl
    tasks = state.db.list_tasks(pid)
    pending_tasks = [t for t in tasks if not t["completed"]]

    # Resolve currently picked task (`""` = General Project Focus if chosen, or specific task)
    selected_task = next((t for t in pending_tasks if t["id"] == state.pomo_task_id), None)
    if selected_task is None and state.pomo_task_id != "__project__" and pending_tasks:
        selected_task = pending_tasks[0]
        state.pomo_task_id = selected_task["id"]

    if selected_task is not None:
        picked_title = selected_task["title"]
        picked_id = selected_task["id"]
        has_pick = True
    elif state.pomo_task_id == "__project__":
        picked_title = tr(state, "project_work")
        picked_id = ""
        has_pick = True
    else:
        picked_title = tr(state, "pomo_pick_task")
        picked_id = ""
        has_pick = False

    picked_is_ms = bool(selected_task["is_milestone"]) if selected_task is not None else False

    with ui.column(width=ui.FILL, gap=0.0):
        # 1) Top Seamless Task Picker Bar (`07-start-screen.png`)
        if _draw_task_picker_trigger(picked_title, has_pick, fa, pal, is_milestone=picked_is_ms):
            _picker_open = True

        # 2) Main Framed Stage (`border` below picker)
        with ui.column(
            width=ui.FILL,
            bg=pal.bg,
            border_color=pal.border,
            border=1.0,
            radius=0.0,
            pad_x=36.0,
            pad_y=52.0,
            gap=26.0,
            align=ui.Align.CENTER,
        ):
            # Subtle Pomodoro vs Blackhole ∞ mode toggle
            with ui.row(gap=8.0, align=ui.Align.CENTER, wrap=True, justify=ui.Justify.CENTER):
                pomo_lbl = "پومودورو" if fa else "Pomodoro"
                if _sharp_button(
                    "pomo_mode_std",
                    pomo_lbl,
                    pal,
                    width=112.0,
                    height=32.0,
                    variant="outline" if not pomo.blackhole_mode else "ghost",
                    selected=not pomo.blackhole_mode,
                    font_size=12.5,
                ):
                    pomo.blackhole_mode = False

                if _sharp_button(
                    "pomo_mode_bh",
                    tr(state, "pomo_blackhole"),
                    pal,
                    width=132.0,
                    height=32.0,
                    variant="outline" if pomo.blackhole_mode else "ghost",
                    selected=pomo.blackhole_mode,
                    font_size=12.5,
                ):
                    pomo.blackhole_mode = True

            # 3) Clock Stepper (`[ − ]   25:00 / ۲۵:۰۰   [ + ]` — always LTR so minus is on left!)
            if pomo.blackhole_mode:
                with ui.column(width=ui.FILL, align=ui.Align.CENTER, gap=8.0):
                    with ui.row(width=ui.FILL, justify=ui.Justify.CENTER, direction=ui.TextDirection.LTR):
                        bh_txt = f"∞  {format_pomo_clock(0, fa=fa)}"
                        _draw_giant_clock("pomo_bh_start_clk", bh_txt, pal.fg, size=66.0, full_width=True)
                    ui.text(
                        tr(state, "pomo_blackhole_hint"),
                        size=13.0,
                        color=pal.muted_fg,
                        width=ui.FILL,
                        align=ui.TextAlign.CENTER,
                    )
            else:
                with ui.row(
                    align=ui.Align.CENTER,
                    justify=ui.Justify.CENTER,
                    gap=18.0,
                    direction=ui.TextDirection.LTR,
                ):
                    at_min = pomo.work_minutes <= MIN_WORK_MIN
                    at_max = pomo.work_minutes >= MAX_WORK_MIN

                    if _sharp_button(
                        "pomo_step_minus",
                        "−",
                        pal,
                        width=44.0,
                        height=44.0,
                        variant="outline",
                        disabled=at_min,
                        font_size=20.0,
                    ):
                        pomo.step_work_minutes(-1)

                    clk_str = (
                        format_pomo_clock(3, fa=fa)
                        if pomo.fast_mode
                        else format_pomo_clock(pomo.work_minutes * 60, fa=fa)
                    )
                    _draw_giant_clock("pomo_start_clk", clk_str, pal.fg, size=68.0)

                    if _sharp_button(
                        "pomo_step_plus",
                        "+",
                        pal,
                        width=44.0,
                        height=44.0,
                        variant="outline",
                        disabled=at_max,
                        font_size=20.0,
                    ):
                        pomo.step_work_minutes(1)

            # 4) High-Contrast Primary Start Button (`w-40` = 168px)
            start_label = tr(state, "pomo_start")
            if _sharp_button(
                "pomo_start_cta",
                start_label,
                pal,
                width=172.0,
                height=42.0,
                variant="primary",
                icon=ui.Icon.PLAY,
                font_size=15.0,
            ):
                eff_title = picked_title if has_pick else tr(state, "project_work")
                if pomo.blackhole_mode:
                    pomo.start_blackhole(pid, task_id=picked_id, task_title=eff_title)
                else:
                    pomo.start_work(pid, task_id=picked_id, task_title=eff_title)

            # Ambient Cycle Dots + Quiet Timer Settings Trigger (`07-start-screen.png`)
            _draw_cycle_dots(pomo.cycle_count, pomo.per_cycle, pal)

            if _sharp_button(
                "pomo_open_settings",
                tr(state, "pomo_settings"),
                pal,
                width=168.0,
                height=32.0,
                variant="ghost",
                icon=ui.Icon.SLIDERS_HORIZONTAL,
                font_size=13.0,
            ):
                _settings_open = True


def _draw_task_picker_dialog(state: HibiState, pid: str, pal: _PomoPalette) -> None:
    """Exact Pomodorus Task Picker (`08-category-picker.png`) with Todo/Milestone filter & inline creation."""
    global _picker_open, _picker_search, _picker_kind_idx
    global _picker_creating, _picker_new_title, _picker_new_is_ms

    fa = state.is_rtl
    tasks = state.db.list_tasks(pid)
    pending_tasks = [t for t in tasks if not t["completed"]]
    if _picker_kind_idx == 1:
        pending_tasks = [t for t in pending_tasks if not t["is_milestone"]]
    elif _picker_kind_idx == 2:
        pending_tasks = [t for t in pending_tasks if t["is_milestone"]]

    q = _picker_search.strip().lower()
    if q:
        pending_tasks = [
            t
            for t in pending_tasks
            if q in t["title"].lower()
            or q in (t.get("category") or "").lower()
            or q in (t.get("milestone_label") or "").lower()
        ]

    with ui.column(
        width=ui.FILL,
        max_width=520.0,
        bg=pal.bg,
        border_color=pal.border,
        border=1.0,
        radius=0.0,
        pad=26.0,
        gap=16.0,
        direction=state.direction,
    ):
        with ui.row(width=ui.FILL, align=ui.Align.CENTER):
            ui.heading(tr(state, "pomo_pick_task"), level=3)
            ui.spacer()
            if _sharp_button("pomo_pk_close", "✕", pal, width=32.0, height=32.0, variant="ghost"):
                _picker_open = False
                _picker_creating = False

        if not _picker_creating:
            _picker_search = rtl_search(
                "pomo_task_search",
                _picker_search,
                placeholder=tr(state, "pomo_search_task"),
                width=ui.FILL,
            )

            with ui.row(width=ui.FILL, gap=8.0, align=ui.Align.CENTER, wrap=True):
                for k_idx, k_lbl, k_icon in (
                    (0, tr(state, "all"), ""),
                    (1, tr(state, "todos_only"), ""),
                    (2, tr(state, "milestones_only"), ui.Icon.FLAG),
                ):
                    if _sharp_button(
                        f"pomo_pk_kind_{k_idx}",
                        k_lbl,
                        pal,
                        width=96.0,
                        height=30.0,
                        variant="outline" if _picker_kind_idx == k_idx else "ghost",
                        icon=k_icon,
                        selected=(_picker_kind_idx == k_idx),
                        font_size=12.5,
                    ):
                        _picker_kind_idx = k_idx

            with ui.column(
                width=ui.FILL,
                border_color=pal.border,
                border=1.0,
                radius=0.0,
                pad=8.0,
                gap=4.0,
            ):
                with ui.scroll("pomo_picker_scroll", width=ui.FILL, height=230.0):
                    with ui.column(width=ui.FILL, gap=6.0):
                        if _picker_kind_idx == 0:
                            is_proj_sel = state.pomo_task_id == "__project__"
                            if _sharp_button(
                                "pomo_pick_proj_general",
                                tr(state, "project_work"),
                                pal,
                                width=ui.FILL,
                                height=38.0,
                                variant="outline" if is_proj_sel else "ghost",
                                icon=ui.Icon.CLOCK,
                                selected=is_proj_sel,
                                align="start",
                                is_rtl=fa,
                            ):
                                state.pomo_task_id = "__project__"
                                _picker_open = False

                        for idx, t in enumerate(pending_tasks):
                            is_sel = state.pomo_task_id == t["id"]
                            ms_tag = t.get("milestone_label") or tr(state, "milestone")
                            row_lbl = f"[{ms_tag}]  {t['title']}" if t["is_milestone"] else t["title"]
                            if _sharp_button(
                                f"pomo_pick_t_{idx}_{t['id']}",
                                row_lbl,
                                pal,
                                width=ui.FILL,
                                height=38.0,
                                variant="outline" if is_sel else "ghost",
                                icon=ui.Icon.FLAG if t["is_milestone"] else ui.Icon.CHECK,
                                selected=is_sel,
                                align="start",
                                is_rtl=fa,
                            ):
                                state.pomo_task_id = t["id"]
                                _picker_open = False

                        if not pending_tasks and _picker_kind_idx != 0:
                            ui.text(
                                "No matching items in this filter.",
                                color=pal.muted_fg,
                                size=13.0,
                                width=ui.FILL,
                                align=ui.TextAlign.CENTER,
                            )

            with ui.row(width=ui.FILL, align=ui.Align.CENTER):
                if _sharp_button(
                    "pomo_pk_open_new",
                    f"+  {tr(state, 'pomo_new_task')}",
                    pal,
                    width=148.0,
                    height=36.0,
                    variant="ghost",
                ):
                    _picker_creating = True
                    _picker_new_title = _picker_search.strip()
                    _picker_new_is_ms = _picker_kind_idx == 2
        else:
            with ui.row(width=ui.FILL, gap=8.0, align=ui.Align.CENTER):
                if _sharp_button(
                    "pomo_pk_new_kind_todo",
                    tr(state, "todo_item"),
                    pal,
                    width=96.0,
                    height=32.0,
                    variant="outline" if not _picker_new_is_ms else "ghost",
                    selected=not _picker_new_is_ms,
                    font_size=12.5,
                ):
                    _picker_new_is_ms = False
                if _sharp_button(
                    "pomo_pk_new_kind_ms",
                    tr(state, "milestone"),
                    pal,
                    width=116.0,
                    height=32.0,
                    variant="outline" if _picker_new_is_ms else "ghost",
                    icon=ui.Icon.FLAG,
                    selected=_picker_new_is_ms,
                    font_size=12.5,
                ):
                    _picker_new_is_ms = True

            _picker_new_title = rtl_input(
                "pomo_pk_new_title",
                _picker_new_title,
                placeholder=tr(state, "new_task_placeholder"),
                width=ui.FILL,
            )
            with ui.row(width=ui.FILL, gap=10.0, align=ui.Align.CENTER, wrap=True):
                if _sharp_button(
                    "pomo_pk_save_new",
                    tr(state, "add_milestone") if _picker_new_is_ms else tr(state, "pomo_add_task"),
                    pal,
                    width=136.0,
                    height=38.0,
                    variant="primary",
                    disabled=not _picker_new_title.strip(),
                ):
                    try:
                        extra_kw = (
                            {"is_milestone": True, "milestone_label": tr(state, "milestone"), "tags": ["milestone"]}
                            if _picker_new_is_ms
                            else {}
                        )
                        tid = state.workspace.quick_add(pid, _picker_new_title.strip(), **extra_kw)
                    except ValueError as exc:
                        state.notify(str(exc), ui.Tone.WARNING)
                    else:
                        state.pomo_task_id = tid
                        _picker_new_title = ""
                        _picker_new_is_ms = False
                        _picker_creating = False
                        _picker_open = False

                if _sharp_button(
                    "pomo_pk_cancel_new",
                    tr(state, "pomo_discard"),
                    pal,
                    width=110.0,
                    height=38.0,
                    variant="ghost",
                ):
                    _picker_creating = False


def _draw_intervals_dialog(state: HibiState, pal: _PomoPalette) -> None:
    """Exact 3-Row Pomodorus Intervals Dialog (`09-settings-dialog.png`) + Fast 3s Demo."""
    global _settings_open

    pomo = state.pomodoro
    fa = state.is_rtl

    def _fmt_min(m: int) -> str:
        return f"{fa_digits(m)} دقیقه" if fa else f"{m} min"

    def _fmt_cnt(n: int) -> str:
        return f"{fa_digits(n)} تا" if fa else f"{n}x"

    with ui.column(
        width=ui.FILL,
        max_width=480.0,
        bg=pal.bg,
        border_color=pal.border,
        border=1.0,
        radius=0.0,
        pad=28.0,
        gap=22.0,
        direction=state.direction,
    ):
        with ui.row(width=ui.FILL, align=ui.Align.CENTER):
            ui.muted(tr(state, "pomo_settings"))
            ui.spacer()
            if _sharp_button("pomo_st_close", "✕", pal, width=32.0, height=32.0, variant="ghost"):
                _settings_open = False

        # Row 1: Short Chill
        _draw_interval_stepper_row(
            "short_brk",
            tr(state, "pomo_short_break"),
            _fmt_min(pomo.short_break_minutes),
            at_min=(pomo.short_break_minutes <= MIN_SHORT_MIN),
            at_max=(pomo.short_break_minutes >= MAX_SHORT_MIN),
            on_step=pomo.step_short_break,
            pal=pal,
            text_dir=state.direction,
        )

        # Row 2: Long Chill
        _draw_interval_stepper_row(
            "long_brk",
            tr(state, "pomo_long_break"),
            _fmt_min(pomo.long_break_minutes),
            at_min=(pomo.long_break_minutes <= MIN_LONG_MIN),
            at_max=(pomo.long_break_minutes >= MAX_LONG_MIN),
            on_step=pomo.step_long_break,
            pal=pal,
            text_dir=state.direction,
        )

        # Row 3: Pomodoros per Cycle
        _draw_interval_stepper_row(
            "per_cyc",
            tr(state, "pomo_per_cycle"),
            _fmt_cnt(pomo.per_cycle),
            at_min=(pomo.per_cycle <= MIN_PER_CYCLE),
            at_max=(pomo.per_cycle >= MAX_PER_CYCLE),
            on_step=pomo.step_per_cycle,
            pal=pal,
            text_dir=state.direction,
        )

        ui.separator()

        with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=10.0):
            if _sharp_button(
                "pomo_fast_toggle",
                tr(state, "pomo_fast_test"),
                pal,
                width=155.0,
                height=34.0,
                variant="accent" if pomo.fast_mode else "outline",
                icon=ui.Icon.ZAP,
                selected=pomo.fast_mode,
                font_size=12.5,
            ):
                pomo.fast_mode = not pomo.fast_mode

            ui.spacer()

            done_lbl = "باشه" if fa else "Done"
            if _sharp_button("pomo_st_done", done_lbl, pal, width=96.0, height=34.0, variant="primary"):
                _settings_open = False


def _draw_interval_stepper_row(
    row_id: str,
    label: str,
    value_str: str,
    *,
    at_min: bool,
    at_max: bool,
    on_step,
    pal: _PomoPalette,
    text_dir: ui.TextDirection = ui.TextDirection.INHERIT,
) -> None:
    with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=12.0):
        ui.muted(label)
        ui.spacer()
        with ui.row(align=ui.Align.CENTER, gap=10.0, direction=ui.TextDirection.LTR):
            if _sharp_button(
                f"iv_minus_{row_id}",
                "−",
                pal,
                width=36.0,
                height=36.0,
                variant="outline",
                disabled=at_min,
                font_size=18.0,
            ):
                on_step(-1)

            with ui.row(width=96.0, justify=ui.Justify.CENTER, align=ui.Align.CENTER, direction=text_dir):
                ui.label(value_str)

            if _sharp_button(
                f"iv_plus_{row_id}",
                "+",
                pal,
                width=36.0,
                height=36.0,
                variant="outline",
                disabled=at_max,
                font_size=18.0,
            ):
                on_step(1)


# ---------------------------------------------------------------------------
# Running Screen (`10-running-work.png` & `13-running-break.png`)
# ---------------------------------------------------------------------------

def _draw_running_screen(
    state: HibiState,
    sess: PomodoroSession,
    pal: _PomoPalette,
    now: float,
) -> None:
    pomo = state.pomodoro
    fa = state.is_rtl

    with ui.column(width=ui.FILL, align=ui.Align.CENTER, gap=24.0):
        # 1) Full-width wrapped task title (never chopped mid-word!)
        lbl = _session_display_label(state, sess)
        if sess.is_blackhole:
            ui.text(
                tr(state, "pomo_blackhole"),
                size=13.0,
                font=ui.FontRole.MEDIUM,
                color=pal.fg,
                width=ui.FILL,
                align=ui.TextAlign.CENTER,
            )
        ui.text(
            lbl,
            size=14.0,
            color=pal.muted_fg,
            width=ui.FILL,
            align=ui.TextAlign.CENTER,
        )

        # 2) Giant Tabular Countdown (or ∞ + Elapsed in Blackhole mode, full width so ∞ & hours never clip)
        with ui.row(width=ui.FILL, justify=ui.Justify.CENTER, direction=ui.TextDirection.LTR):
            if sess.is_blackhole:
                clk_txt = f"∞  {format_pomo_elapsed_clock(sess.elapsed_seconds(now), fa=fa)}"
            else:
                clk_txt = format_pomo_clock(sess.remaining_seconds(now), fa=fa)
            _draw_giant_clock("pomo_running_clk", clk_txt, pal.fg, size=72.0 if sess.is_blackhole else 76.0, full_width=True)

        # 3) Thin 4px Monochrome Progress Bar (RTL-aware)
        _draw_progress_bar(sess.progress_ratio(now), fa, pal, width=320.0)

        # 4) Square Cycle Dots (`■ ■ □ □`)
        _draw_cycle_dots(pomo.cycle_count, pomo.per_cycle, pal)

        # 5) Calm Session Action
        if sess.is_blackhole:
            with ui.row(gap=12.0, align=ui.Align.CENTER, wrap=True, justify=ui.Justify.CENTER):
                if _sharp_button(
                    "pomo_bh_stop_credit",
                    tr(state, "pomo_stop_credit"),
                    pal,
                    width=204.0,
                    height=40.0,
                    variant="primary",
                    icon=ui.Icon.CHECK,
                ):
                    credited = pomo.stop_blackhole(now=now)
                    if credited > 0:
                        state.notify(
                            f"{tr(state, 'work_logged')}: {format_focus_words(credited, fa=fa)}",
                            ui.Tone.SUCCESS,
                        )

                if _sharp_button(
                    "pomo_bh_discard",
                    f"✕  {tr(state, 'pomo_discard')}",
                    pal,
                    width=120.0,
                    height=40.0,
                    variant="ghost",
                ):
                    pomo.cancel(now=now)
        elif sess.is_break:
            if _sharp_button(
                "pomo_skip_break_btn",
                tr(state, "pomo_skip_break"),
                pal,
                width=220.0,
                height=40.0,
                variant="outline",
                icon=ui.Icon.PLAY,
            ):
                pomo.cancel(now=now)
        else:
            if _sharp_button(
                "pomo_cancel_work_btn",
                f"✕  {tr(state, 'pomo_cancel_work')}",
                pal,
                width=184.0,
                height=36.0,
                variant="ghost",
            ):
                pomo.cancel(now=now)


# ---------------------------------------------------------------------------
# Ringing Screen (`12-ringing-work.png` & `14-ringing-break.png`)
# ---------------------------------------------------------------------------

def _draw_ringing_screen(
    state: HibiState,
    sess: PomodoroSession,
    pal: _PomoPalette,
    now: float,
) -> None:
    pomo = state.pomodoro
    fa = state.is_rtl
    resting = sess.is_break

    with ui.column(width=ui.FILL, align=ui.Align.CENTER, gap=22.0):
        ui.text(
            _session_display_label(state, sess),
            size=14.0,
            color=pal.muted_fg,
            width=ui.FILL,
            align=ui.TextAlign.CENTER,
        )

        # Bell + Bold Ring Headline (`پومودورو تموم شد!` / `Pomodoro Complete!`)
        headline = tr(state, "pomo_ring_break_title") if resting else tr(state, "pomo_ring_work_title")
        with ui.row(align=ui.Align.CENTER, justify=ui.Justify.CENTER, gap=12.0, wrap=True):
            ui.icon(ui.Icon.BELL, size=28, color=pal.muted_fg)
            ui.text(headline, font=ui.FontRole.DISPLAY, size=32.0)

        # Giant accent Count-UP Ring Clock (`+۰۰:۰۱` / `+00:01`)
        with ui.row(width=ui.FILL, justify=ui.Justify.CENTER, direction=ui.TextDirection.LTR):
            ring_txt = format_pomo_ring(sess.ring_elapsed_seconds(now), fa=fa)
            _draw_giant_clock("pomo_ringing_clk", ring_txt, pal.accent, size=76.0, full_width=True)

        # Square Cycle Dots (`■ ■ □ □`)
        _draw_cycle_dots(pomo.cycle_count, pomo.per_cycle, pal)

        # Context Hint
        if resting:
            ui.text(tr(state, "pomo_ring_break_hint"), color=pal.muted_fg, width=ui.FILL, align=ui.TextAlign.CENTER)
        else:
            hint_key = "pomo_ring_work_hint" if pomo.break_survives(now) else "pomo_ring_work_hint_nobreak"
            ui.text(tr(state, hint_key), color=pal.muted_fg, width=ui.FILL, align=ui.TextAlign.CENTER)

        # Confirmed-Transition Actions
        if resting:
            with ui.column(gap=10.0, align=ui.Align.CENTER):
                if _sharp_button(
                    "pomo_continue_next",
                    tr(state, "pomo_continue_work"),
                    pal,
                    width=244.0,
                    height=42.0,
                    variant="outline",
                    icon=ui.Icon.PLAY,
                ):
                    pomo.continue_after_break(now=now)

                if _sharp_button(
                    "pomo_finish_break",
                    tr(state, "pomo_confirm_break"),
                    pal,
                    width=160.0,
                    height=36.0,
                    variant="ghost",
                ):
                    pomo.confirm_ring(now=now)
        else:
            confirm_lbl = (
                tr(state, "pomo_confirm_work")
                if pomo.break_survives(now)
                else tr(state, "pomo_confirm_work_nobreak")
            )
            if _sharp_button(
                "pomo_confirm_work_btn",
                confirm_lbl,
                pal,
                width=236.0,
                height=42.0,
                variant="outline",
            ):
                pomo.confirm_ring(now=now)


# ---------------------------------------------------------------------------
# TAB 1: Pomodorus Focus Profile (`17-profile.png` & `18-profile-day-detail.png`)
# ---------------------------------------------------------------------------

def _draw_pomodorus_focus_chart(
    chart_id: str,
    values: list[float],
    labels: list[str],
    sel_idx: int,
    pal: _PomoPalette,
) -> int | None:
    """Smooth monochrome focus curve (`17-profile.png`).

    1px `#44403c` baseline, 2px `#ffffff` cubic-Bézier through every point
    (Catmull-Rom style), selected-day vertical drop-line + active dot, clean
    date labels. Returns the clicked day index (mouse coords are widget-local)
    or ``None``.
    """
    n = len(values)
    if n == 0:
        return None
    sel = min(max(int(sel_idx), 0), n - 1)
    pad_x = 20.0
    top_pad = 22.0
    label_band = 26.0

    def _paint(ctx: ui.UI, r: ui.Rect) -> None:
        chart_top = r.y + top_pad
        base_y = r.y + r.h - label_band
        chart_h = max(24.0, base_y - chart_top)
        inner_w = max(10.0, r.w - 2.0 * pad_x)
        step_x = inner_w / (n - 1) if n > 1 else 0.0
        xs = [r.x + pad_x + step_x * i for i in range(n)]

        vmax = max(values)
        if vmax <= 0.0:
            vmax = 1.0
        ys = [base_y - (v / vmax) * chart_h for v in values]

        # 1px warm-grey baseline (`hsl(24 6% 25%)` = `#44403c`)
        ctx.draw_line((r.x, base_y), (r.x + r.w, base_y), pal.border, 1.0)

        # Selected-day vertical drop-line down to the baseline
        ctx.draw_line((xs[sel], ys[sel]), (xs[sel], base_y), pal.muted_fg, 1.0)

        # Smooth 2px white cubic-Bézier through the data points
        if n == 1:
            ctx.draw_circle((xs[0], ys[0]), 3.0, pal.fg)
        else:
            for i in range(n - 1):
                j0 = max(i - 1, 0)
                j3 = min(i + 2, n - 1)
                p0 = (xs[j0], ys[j0])
                p1 = (xs[i], ys[i])
                p2 = (xs[i + 1], ys[i + 1])
                p3 = (xs[j3], ys[j3])
                c1 = (p1[0] + (p2[0] - p0[0]) / 6.0, p1[1] + (p2[1] - p0[1]) / 6.0)
                c2 = (p2[0] - (p3[0] - p1[0]) / 6.0, p2[1] - (p3[1] - p1[1]) / 6.0)
                ctx.draw_bezier(p1, c1, c2, p2, pal.fg, thickness=2.0)

        # Active dot on the selected day (ring in bg color for a crisp core)
        ctx.draw_circle((xs[sel], ys[sel]), 5.0, pal.fg)
        ctx.draw_circle((xs[sel], ys[sel]), 2.2, pal.bg)

        # Clean date labels: all on 7d, thinned on 30d/90d
        step = 1 if n <= 8 else max(1, n // 6)
        shown = list(range(0, n, step))
        if (n - 1) not in shown:
            shown.append(n - 1)
        for i in shown:
            txt = labels[i]
            m = ctx.measure_text(txt, font=ui.FontRole.BODY, size=11.0)
            tx = min(max(xs[i] - m.width * 0.5, r.x + 2.0), r.x + r.w - m.width - 2.0)
            col = pal.fg if i == sel else pal.muted_fg
            ctx.draw_text(txt, (tx, base_y + 8.0), col, size=11.0, font=ui.FontRole.BODY)

    res = ui.canvas(chart_id, ui.FILL, 210.0, paint=_paint)
    if not res.clicked or n == 1:
        return None
    # `res.mouse` is widget-local; snap the click x to the nearest day index.
    inner_w = max(10.0, res.rect.w - 2.0 * pad_x)
    local_x = res.mouse.x - pad_x
    idx = int(round(local_x / (inner_w / (n - 1))))
    if 0 <= idx < n and 0.0 <= local_x <= inner_w:
        return idx
    return None


def _draw_focus_profile_tab(
    state: HibiState,
    pid: str,
    pal: _PomoPalette,
    now: float,
) -> None:
    global _profile_range_idx, _profile_day_offset

    fa = state.is_rtl
    today = date.today()
    range_days = (7, 30, 90)[_profile_range_idx]
    if _profile_day_offset > 0:
        _profile_day_offset = 0
    if abs(_profile_day_offset) >= range_days:
        _profile_day_offset = -(range_days - 1)

    daily_map = state.db.daily_work_map(project_id=pid, since_days=max(95, range_days + 5))
    live_extra = state.pomodoro.live_uncredited_focus_seconds(project_id=pid, now=now)
    if state.timer.running or state.timer.accumulated > 0:
        live_extra += state.timer.elapsed_seconds()
    if live_extra > 0:
        t_iso = today.isoformat()
        daily_map[t_iso] = round(daily_map.get(t_iso, 0.0) + live_extra / 3600.0, 2)

    dates = [today - timedelta(days=i) for i in range(range_days - 1, -1, -1)]
    labels = [fa_digits(d.isoformat()[5:]) if fa else d.isoformat()[5:] for d in dates]
    values = [float(daily_map.get(d.isoformat(), 0.0)) for d in dates]

    sel_date = today + timedelta(days=_profile_day_offset)
    sel_iso = sel_date.isoformat()

    breakdown = state.db.daily_task_breakdown(sel_iso, project_id=pid)
    if sel_date == today and live_extra > 0:
        active_lbl = (
            state.pomodoro.session.task_title
            if (state.pomodoro.session and not state.pomodoro.session.is_break)
            else (state.timer.task_title or tr(state, "project_work"))
        )
        merged = dict(breakdown)
        merged[active_lbl] = merged.get(active_lbl, 0) + live_extra
        breakdown = sorted(merged.items(), key=lambda kv: kv[1], reverse=True)

    day_total_secs = sum(secs for _, secs in breakdown)
    day_pomos = state.db.pomodoro_count_for_date(sel_iso, project_id=pid)

    with ui.scroll("pomo_profile_scroll", width=ui.FILL, height=ui.GROW()):
        with ui.column(width=ui.FILL, gap=26.0, pad_bottom=24.0):
            # Range Header (`7d / 30d / 90d` + `تایم تمرکز روزانه`)
            with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=8.0):
                ui.muted(tr(state, "pomo_daily_focus"))
                ui.spacer()
                for idx, n_days in enumerate((7, 30, 90)):
                    r_lbl = f"{fa_digits(n_days)} روز" if fa else f"{n_days}d"
                    if _sharp_button(
                        f"pomo_prof_rng_{n_days}",
                        r_lbl,
                        pal,
                        width=68.0,
                        height=30.0,
                        variant="outline" if _profile_range_idx == idx else "ghost",
                        selected=(_profile_range_idx == idx),
                        font_size=12.5,
                    ):
                        _profile_range_idx = idx
                        if abs(_profile_day_offset) >= n_days:
                            _profile_day_offset = 0

            # Smooth Monochrome Interactive Focus Curve (`17-profile.png`)
            sel_idx = (len(values) - 1) + _profile_day_offset
            clicked_idx = _draw_pomodorus_focus_chart(
                f"pomo_focus_curve_{range_days}",
                values,
                labels,
                sel_idx,
                pal,
            )
            if clicked_idx is not None and 0 <= clicked_idx < len(values):
                _profile_day_offset = clicked_idx - (len(values) - 1)

            # Day Selector + Hero Focused-Hours Readout (`18-profile-day-detail.png`)
            with ui.column(
                width=ui.FILL,
                border_color=pal.border,
                border=1.0,
                radius=0.0,
                pad=26.0,
                gap=20.0,
            ):
                with ui.row(width=ui.FILL, align=ui.Align.CENTER, gap=10.0):
                    with ui.row(gap=8.0, align=ui.Align.CENTER, direction=ui.TextDirection.LTR):
                        if _sharp_button(
                            "pomo_day_prev",
                            "‹",
                            pal,
                            width=32.0,
                            height=32.0,
                            variant="outline",
                            disabled=(abs(_profile_day_offset) >= range_days - 1),
                        ):
                            _profile_day_offset -= 1
                        if _sharp_button(
                            "pomo_day_next",
                            "›",
                            pal,
                            width=32.0,
                            height=32.0,
                            variant="outline",
                            disabled=(_profile_day_offset >= 0),
                        ):
                            _profile_day_offset += 1

                    ui.muted(fa_digits(sel_iso) if fa else sel_iso)
                    ui.spacer()
                    pomo_cnt_lbl = (
                        f"{fa_digits(day_pomos)} پومودورو"
                        if fa
                        else f"{day_pomos} Pomodoro{'s' if day_pomos != 1 else ''}"
                    )
                    ui.muted(pomo_cnt_lbl)

                # Giant `۲:۳۰` + `ساعت کار متمرکز`
                with ui.column(width=ui.FILL, gap=4.0):
                    ui.text(
                        format_focus_hm(day_total_secs, fa=fa),
                        font=ui.FontRole.DISPLAY,
                        size=56.0,
                        tabular=True,
                    )
                    ui.label(tr(state, "pomo_focused_hours"))

                # Monochrome Per-Task Attribution Bars (`درس — ۲ ساعت و ۳۰ دقیقه`)
                if not breakdown:
                    empty_msg = "هنوز زمانی در این روز ثبت نشده." if fa else "No focused sessions recorded on this day yet."
                    ui.muted(empty_msg)
                else:
                    max_task_secs = max(1, breakdown[0][1])
                    with ui.column(width=ui.FILL, gap=14.0):
                        for tidx, (t_name, t_secs) in enumerate(breakdown[:8]):
                            with ui.column(width=ui.FILL, gap=6.0):
                                with ui.row(width=ui.FILL, align=ui.Align.CENTER):
                                    ui.label(t_name[:44])
                                    ui.spacer()
                                    ui.muted(format_focus_words(t_secs, fa=fa))
                                _draw_task_share_bar(
                                    f"pomo_tbar_{tidx}_{sel_iso}",
                                    t_secs / max_task_secs,
                                    fa,
                                    pal,
                                )


def _draw_task_share_bar(bar_id: str, ratio: float, is_rtl: bool, pal: _PomoPalette) -> None:
    clamped = min(1.0, max(0.02, float(ratio)))

    def _paint(ctx: ui.UI, r: ui.Rect) -> None:
        ctx.draw_rect(r, pal.muted_bg, radius=0.0)
        fw = r.w * clamped
        fx = (r.x + r.w - fw) if is_rtl else r.x
        ctx.draw_rect((fx, r.y, fw, r.h), pal.fg, radius=0.0)

    ui.canvas(bar_id, ui.FILL, 4.0, paint=_paint)
