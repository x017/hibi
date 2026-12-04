# Building Hibi for Android (python-for-android + Kivy)

Hibi runs on Android through a **Kivy host bridge**: python-for-android (p4a)
packages the app with Kivy's SDL2 bootstrap, Kivy owns the window, touch, and
lifecycle, while nexa — Hibi's UI engine — renders every frame **offscreen**
with its multi-threaded software rasterizer into a Kivy `Texture`. Touches,
keyboard, and the back button are translated into nexa's manual event
injection API.

```
Kivy Window/Loop ──touch/key──►  hibi.android_host  ──input_mouse_*/input_key──►  nexa ctx
        ▲                              │                                             │
        │ blit RGBA                    ▼                                             ▼
Kivy Texture ◄── sw.render(dd) ──  SoftwareRenderer ◄──── render_hibi() (same code as desktop)
```

## What was added on this branch

| Path | Purpose |
| --- | --- |
| `src/hibi/android_host.py` | Kivy↔nexa bridge: offscreen renderer, input mapping, frame loop, pause/resume, back button |
| `src/hibi/platform.py` | `is_android()` detection |
| `src/main.py` | p4a entry point (`source.dir` is `src/`, p4a loads `main.py`) |
| `p4a-recipes/nexaui/__init__.py` | p4a recipe: installs nexa-ui, then **rebuilds `libnexa_cui.so` with the NDK** as a headless engine (no windowing, no GL, software rasterizer + embedded fonts + Persian text shaping kept) |
| `buildozer.spec` | buildozer build configuration (arm64-v8a, API 34, landscape) |
| `src/hibi/views/*.py` | Android guards: native folder dialogs and `open_url` are desktop-only (nexa is compiled `CUI_NO_APP` there) |

The Personal workspace is the natural Android experience — tasks, notes &
focus with no Git repository. (Hibi's Git Workbench shells out to the `git`
binary, which Android does not provide.)

## Prerequisites (build machine)

- Linux or macOS with Python 3.11/3.12
- `buildozer` (installs p4a): `pip install buildozer` (or `uv tool install buildozer`)
- JDK 17 (`sudo apt install openjdk-17-jdk` on Debian/Ubuntu)
- The Android SDK/NDK are downloaded automatically by buildozer on first run
  (≈ 2 GB; accept the licenses when prompted).
- `autoconf, automake, libtool, pkg-config, zip, unzip, ccache` for p4a
  recipes (`sudo apt install ...`)

## Build the APK

```bash
cd /path/to/Hibi
buildozer -v android debug
# first build: ~30-60 min (compiles Python for each arch + nexa's C engine)
adb install bin/hibi-0.1.0-arm64-v8a-debug.apk
```

Release build:

```bash
buildozer -v android release   # configure a keystore to sign release APKs
```

### Building with p4a directly (no buildozer)

```bash
p4a create --dist hibi \
    --sdk $ANDROID_SDK_HOME --ndk $ANDROID_NDK_HOME \
    --requirements python3,kivy==2.3.1,nexaui \
    --local-recipes p4a-recipes \
    --arch arm64-v8a --bootstrap sdl2
p4a apk --dist hibi --private src \
    --package ir.x017.hibi --name "Hibi" --version 0.1.0 \
    --minsdk 24 --ndk-api 24 --perms INTERNET \
    --orientation landscape --fullscreen
```

## Testing the bridge on desktop (no Android needed)

The same Kivy host runs on your Linux desktop, which is the quickest way to
verify the bridge (touch = mouse, two-finger drag = scroll) before a long
Android build:

```bash
uv run python -m hibi.android_host
```

## Deliberate v1 limitations

- **Audio**: the Pomodoro chime is synthesized by nexa's native app layer,
  which is compiled out on Android (`CUI_NO_APP`) — sessions ring visually
  only for now.
- **Native dialogs**: the startup folder browser and "open link in browser"
  buttons are hidden on Android (no native dialogs / no browser hook in the
  headless engine).
- **Git**: no `git` binary on Android, so the Git Workbench and commit
  heatmaps do not function there; the Personal workspace is fully
  functional.
- **Rendering**: software rasterization at full device resolution costs
  battery; if a phone feels slow, lower the frame rate with
  `HIBI_ANDROID_FPS=24` (read once when the app starts).
