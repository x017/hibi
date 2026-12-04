"""Android host: Kivy drives the window & lifecycle, nexa renders offscreen.

python-for-android packages this app through Kivy's SDL2 bootstrap, but nexa's
desktop windowing (X11/Win32/Cocoa) does not exist on Android. The bridge:

1. compiles nexa headless (``NEXA_PLATFORM=headless``, no windowing, no GL,
   software rasterizer, embedded fonts + Persian text shaping intact) —
   see ``p4a-recipes/nexaui/``;
2. renders every Hibi frame offscreen into an RGBA buffer via
   ``SoftwareRenderer`` (the exact same ``render_hibi`` used on desktop);
3. blits that buffer into a Kivy ``Texture`` each tick;
4. translates Kivy touches / keyboard / back-button into nexa's manual event
   injection API (``input_mouse_move``, ``input_mouse_button``, ``input_key``,
   ``input_text``, ``input_scroll``).

This module imports Kivy **lazily** — only inside :func:`run` — so the pure
bridge logic (:class:`HibiOffscreen`, coordinate/key mapping) is testable on
any desktop without Kivy installed.
"""

from __future__ import annotations

import os
import time
from typing import Dict, Optional, Tuple

import nexa as ui

from .app import render_hibi
from .platform import is_android
from .state import ACCENT_MAP, HibiState


# Kivy window keycodes -> nexa Key (Kivy uses SDL2 scancodes on desktop/Android)
KIVY_KEY_TO_NEXA: Dict[int, ui.Key] = {
    8: ui.Key.BACKSPACE,
    9: ui.Key.TAB,
    13: ui.Key.ENTER,
    27: ui.Key.ESCAPE,
    32: ui.Key.SPACE,
    127: ui.Key.DELETE,
    273: ui.Key.UP,
    274: ui.Key.DOWN,
    275: ui.Key.RIGHT,
    276: ui.Key.LEFT,
    278: ui.Key.HOME,
    279: ui.Key.END,
    280: ui.Key.PAGE_UP,
    281: ui.Key.PAGE_DOWN,
}

# Kivy modifier names -> nexa Mod flags
KIVY_MOD_TO_NEXA: Dict[str, ui.Mod] = {
    "shift": ui.Mod.SHIFT,
    "ctrl": ui.Mod.CTRL,
    "alt": ui.Mod.ALT,
    "meta": ui.Mod.ALT,
}


def map_touch_to_logical(x: float, y: float, win_w: float, win_h: float, vp_w: float, vp_h: float) -> Tuple[float, float]:
    """Kivy touch coords (bottom-left origin) -> nexa logical coords (top-left origin)."""
    sw = max(float(win_w), 1.0)
    sh = max(float(win_h), 1.0)
    lx = (float(x) / sw) * vp_w
    ly = (1.0 - float(y) / sh) * vp_h
    return lx, ly


def map_kivy_modifiers(mods) -> ui.Mod:
    """Kivy ``on_keyboard`` modifier string ("ctrl+shift") -> nexa Mod mask."""
    mask = ui.Mod.NONE
    for token in (mods or "").split("+"):
        token = token.strip().lower()
        if token in KIVY_MOD_TO_NEXA:
            mask |= KIVY_MOD_TO_NEXA[token]
    return mask


class HibiOffscreen:
    """Kivy-free Hibi render host: nexa UI + software rasterizer + input bridge."""

    def __init__(
        self,
        width: int = 1280,
        height: int = 800,
        density: float = 1.0,
        fps: int = 30,
    ) -> None:
        self.state = HibiState()
        self.density = max(float(density), 0.1)
        fps_env = os.environ.get("HIBI_ANDROID_FPS", "")
        try:
            fps = int(fps_env) if fps_env.strip() else fps
        except ValueError:
            fps = fps
        self.target_fps = max(int(fps), 5)
        self.vw = max(int(width), 64)
        self.vh = max(int(height), 64)
        self._buf = bytearray(self.vw * self.vh * 4)
        self.renderer = ui.SoftwareRenderer()
        self.ctx = ui.UI(
            renderer=self.renderer,
            width=self.vw,
            height=self.vh,
            theme=ui.ThemeMode.LIGHT if self.state.theme == "light" else ui.ThemeMode.DARK,
            accent=ACCENT_MAP.get(self.state.accent, ui.Accent.BLUE),
        )
        self._mouse_down = False
        self._last_frame = time.monotonic()

    # --- frame pipeline -----------------------------------------------------
    def resize(self, width: int, height: int, density: float | None = None) -> None:
        """Re-size to the window's physical pixels; ``density`` scales the UI."""
        if density is not None:
            self.density = max(float(density), 0.1)
        self.vw = max(int(width), 64)
        self.vh = max(int(height), 64)
        self._buf = bytearray(self.vw * self.vh * 4)

    def render_frame(self, dt: Optional[float] = None) -> memoryview:
        """Render one Hibi frame into the internal RGBA buffer and return it."""
        from nexa._context_var import pop_current_ui, push_current_ui

        now = time.monotonic()
        step = (now - self._last_frame) if dt is None else float(dt)
        self._last_frame = now
        self.ctx.set_viewport(self.vw, self.vh, self.density)
        self.ctx.begin_frame(step)
        token = push_current_ui(self.ctx)
        try:
            render_hibi(self.ctx, self.state)
            draw_data = self.ctx.end_frame()
        finally:
            pop_current_ui(token)
        self.renderer.render(
            draw_data,
            buffer=self._buf,
            width=self.vw,
            height=self.vh,
        )
        return memoryview(self._buf)

    # --- input bridge -------------------------------------------------------
    def pointer_down(self, lx: float, ly: float) -> None:
        self.ctx.input_mouse_move(lx, ly)
        self.ctx.input_mouse_button(ui.MouseButton.LEFT, True)
        self._mouse_down = True

    def pointer_move(self, lx: float, ly: float) -> None:
        self.ctx.input_mouse_move(lx, ly)

    def pointer_up(self, lx: float, ly: float) -> None:
        self.ctx.input_mouse_move(lx, ly)
        if self._mouse_down:
            self.ctx.input_mouse_button(ui.MouseButton.LEFT, False)
            self._mouse_down = False

    def scroll(self, dx: float, dy: float) -> None:
        self.ctx.input_scroll(dx, dy)

    def key(self, nexa_key: int, down: bool, mods: int = 0) -> None:
        self.ctx.input_key(ui.Key(int(nexa_key)), bool(down), ui.Mod(int(mods)))

    def text(self, txt: str) -> None:
        if txt:
            self.ctx.input_text(txt)

    def focus(self, focused: bool) -> None:
        self.ctx.input_focus(bool(focused))

    # --- lifecycle ----------------------------------------------------------
    def shutdown(self) -> None:
        """Persist state and release native resources (mirrors desktop main())."""
        try:
            self.state.pomodoro.bell.stop()
            if self.state.pomodoro.session is not None and self.state.pomodoro.session.is_blackhole:
                self.state.pomodoro.stop_blackhole()
            if self.state.timer.running or self.state.timer.accumulated > 0:
                self.state.stop_and_log_work()
        finally:
            try:
                self.ctx.close()
            finally:
                self.renderer.close()


def run() -> None:
    """Build the Kivy host app and run the Android event loop.

    Kivy is imported here (not at module import) so desktop tests and the
    headless bridge logic never need it.
    """
    # p4a's PythonActivity exports the app-private files dir; keep the Hibi
    # database out of Path.home() (which is not writable on Android).
    app_path = os.environ.get("ANDROID_APP_PATH")
    if app_path:
        os.environ.setdefault("HIBI_DATA_DIR", app_path)

    from kivy.app import App
    from kivy.clock import Clock
    from kivy.core.window import Window
    from kivy.graphics.texture import Texture
    from kivy.uix.floatlayout import FloatLayout
    from kivy.uix.image import Image

    density = float(getattr(Window, "density", 1.0) or 1.0)

    class BridgeRoot(FloatLayout):
        """Receives every touch (touch events dispatch to widgets, not the App)."""

        def on_touch_down(self, touch) -> bool:
            app = App.get_running_app()
            if app is not None:
                app.touch_down(touch)
            return True

        def on_touch_move(self, touch) -> bool:
            app = App.get_running_app()
            if app is not None:
                app.touch_move(touch)
            return True

        def on_touch_up(self, touch) -> bool:
            app = App.get_running_app()
            if app is not None:
                app.touch_up(touch)
            return True

    class HibiAndroidApp(App):
        def build(self):  # noqa: D102 - Kivy lifecycle
            self.off = HibiOffscreen(
                width=max(int(Window.width) or 1280, 64),
                height=max(int(Window.height) or 800, 64),
                density=density,
            )
            self._touches: dict[int, tuple[float, float]] = {}
            self._scroll_anchor: Optional[float] = None
            self._tex: Optional[Texture] = None
            self._tex_size: Optional[tuple[int, int]] = None

            self.root = BridgeRoot()
            self.img = Image(allow_stretch=True, keep_ratio=False)
            self.root.add_widget(self.img)

            Window.bind(size=self._on_resize, on_keyboard=self._on_keyboard, on_textinput=self._on_textinput)
            Clock.schedule_interval(self._tick, 1.0 / self.off.target_fps)
            return self.root

        # --- frame loop ---
        def _tick(self, dt: float) -> bool:
            off = self.off
            mv = off.render_frame(dt)
            size = (off.vw, off.vh)
            if self._tex_size != size or self._tex is None:
                tex = Texture.create(size=size, colorfmt="rgba", mipmap=False)
                try:
                    tex.flip_vertical()  # nexa rasterizes top-left origin
                except Exception:
                    tex.tex_coords = (0.0, 1.0, 0.0, 0.0, 1.0, 1.0, 1.0, 0.0)
                self._tex = tex
                self._tex_size = size
                self.img.texture = tex
            self._tex.blit_buffer(bytes(mv), colorfmt="rgba")
            return True

        def _on_resize(self, _window, *args) -> None:
            # Kivy's `size` is a ReferenceListProperty: depending on version the
            # bound callback receives ([w, h],) or (w, h) — normalize both.
            vals = args[0] if len(args) == 1 and isinstance(args[0], (list, tuple)) else args
            if len(vals) >= 2 and getattr(self, "off", None) is not None:
                self.off.resize(max(int(vals[0]), 64), max(int(vals[1]), 64), density)

        # --- touch -> mouse / two-finger scroll ---
        def _logical(self, x: float, y: float) -> tuple[float, float]:
            off = self.off
            return map_touch_to_logical(x, y, Window.width, Window.height, off.vw, off.vh)

        def touch_down(self, touch) -> None:
            self._touches[touch.uid] = (touch.x, touch.y)
            if len(self._touches) == 1:
                lx, ly = self._logical(touch.x, touch.y)
                self.off.pointer_down(lx, ly)
            elif len(self._touches) == 2:
                self._scroll_anchor = sum(p[1] for p in self._touches.values()) / 2.0

        def touch_move(self, touch) -> None:
            self._touches[touch.uid] = (touch.x, touch.y)
            if len(self._touches) == 1:
                lx, ly = self._logical(touch.x, touch.y)
                self.off.pointer_move(lx, ly)
            elif len(self._touches) >= 2 and self._scroll_anchor is not None:
                mid_y = sum(p[1] for p in self._touches.values()) / len(self._touches)
                dy = self._scroll_anchor - mid_y
                if abs(dy) > 2.0:
                    # drag up scrolls down, like a desktop wheel; Kivy pixels
                    # are physical, nexa scroll takes logical units
                    dy_logical = dy / (self.off.density or 1.0)
                    self.off.scroll(0.0, dy_logical * 1.5)
                    self._scroll_anchor = mid_y

        def touch_up(self, touch) -> None:
            self._touches.pop(touch.uid, None)
            if not self._touches:
                self._scroll_anchor = None
                lx, ly = self._logical(touch.x, touch.y)
                self.off.pointer_up(lx, ly)

        # --- keyboard / back button ---
        def _on_keyboard(self, _window, key, _scancode, codepoint, modifier) -> bool:
            off = self.off
            if key == 27:  # Android back button / Escape
                if off.state.cmd_palette_open:
                    off.key(ui.Key.ESCAPE, True)
                    off.key(ui.Key.ESCAPE, False)
                    return True
                return False  # let Android close the app
            nexa_key = KIVY_KEY_TO_NEXA.get(int(key))
            if nexa_key is not None:
                mods = map_kivy_modifiers(modifier)
                off.key(int(nexa_key), True, int(mods))
                off.key(int(nexa_key), False, int(mods))
            if codepoint and ord(str(codepoint)[0]) >= 32:
                off.text(str(codepoint))
            return True

        def _on_textinput(self, _window, txt) -> None:
            if txt:
                self.off.text(txt)

        # --- lifecycle ---
        def on_pause(self) -> bool:
            self.off.focus(False)
            return True

        def on_resume(self) -> None:
            self.off.focus(True)

        def on_stop(self) -> None:
            self.off.shutdown()

    HibiAndroidApp().run()


if __name__ == "__main__":
    # Desktop smoke test of the Kivy bridge: `uv run python -m hibi.android_host`
    run()
