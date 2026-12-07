# Hibi for Web

The hibi desktop workspace, ported to the browser: **C → WebAssembly**, styled
with CUI components, built and deployed with GitHub Actions, and embeddable on
any website with an `<iframe>`. Local-first — no account, no server, no
telemetry. Your data never leaves the page.

- **Live**: <https://x017.github.io/hibi/> (after enabling Pages once, see below)
- **Embed**: paste
  ```html
  <iframe src="https://x017.github.io/hibi/"
          title="Hibi"
          style="width:100%;height:640px;border:1px solid #222;border-radius:14px"
          allow="clipboard-write"></iframe>
  ```
  into your site. The "Embed" button on the page (bottom right) copies a ready-made snippet.

## What it is

The desktop app is Python on the nexa toolkit. nexa is the Python sibling of
[CUI](https://github.com/yappologistic/CUI) — the same immediate-mode native UI
framework, one API for C, Python, Rust and the web. Hibi for Web is the same
workspace rewritten in C on CUI and compiled with plain
clang (`--target=wasm32`, no Emscripten), following the **cui-web** workflow
from [cui-skills](https://github.com/chiakoRh/cui-skills):

1. The app is one C99 translation unit, `web/src/hibi.c` — its `int main(void)`
   calls `cui_app_run`, exactly like a native CUI app.
2. `web/tools/build.sh` compiles it and the CUI library to `web/site/wasm/hibi.wasm`.
3. `web/site/` is a **static site**: `index.html` + the cui-web runtime
   (`js/runtime.js`, `js/preview.js`, `js/gl.js`) instantiate the module and
   paint it to a `<canvas>` with WebGL2 (or the built-in software renderer).
4. The static site is uploaded as a GitHub Pages artifact by
   `.github/workflows/pages.yml` on every push to `main`.

### Feature parity with the desktop build

| Area | Desktop (Python) | Web (CUI/WASM) |
| --- | --- | --- |
| Workspaces (multi-project, Personal seeded) | ✓ | ✓ |
| Tasks: kanban + milestones + quick-add grammar (`#tag !high tomorrow`) | ✓ | ✓ |
| Notes (pin, search, tags) | ✓ | ✓ |
| Pomodoro focus timer + session log | ✓ | ✓ (auto-logs completed sprints) |
| Dashboard: KPIs, 14-day focus chart, next milestone, recent sessions | ✓ | ✓ |
| Settings: theme (light/dark), accent, reduced motion | ✓ | ✓ |
| Command palette (`Ctrl K`) | ✓ | ✓ |
| Data stored locally (SQLite on disk) | ✓ | ✓ (localStorage, one escaped blob under `hibi-web-v1`) |
| Git repositories, PR/CI status | ✓ | — (no process spawning in a sandboxed page; by design) |
| CLI (`hibi capture`, …), tray, screenshots, global hotkeys | ✓ | — (desktop-only) |
| Markdown notes | ✓ | partial (plain-text editor, no preview pane yet) |
| Gantt / Calendar / Goals views | ✓ | partial (milestone badges on the board + dashboard; no Gantt chart yet) |

The design language (dark charcoal surfaces, tight neutral type, pill controls,
no shadows, `cubic-bezier(0.22,1,0.36,1)` motion) follows the **cui-style**
skill and CUI's own tokens; light and dark themes are both wired up.

## Repository layout

```
web/
  src/hibi.c          the whole app (model, persistence, views) in C99
  host/               the browser cui_app_run + platform glue (from CUI, MIT)
  shim/               tiny libc for --target=wasm32 (from CUI, MIT)
  vendor/cui/         pruned CUI snapshot: headers, library sources, stb (MIT)
  site/               the static site that GitHub Pages serves
    index.html        full-screen app shell + "Embed" panel
    js/hibi.js        page logic: sizes the canvas, embed snippet
    js/runtime.js     cui-web runtime + Hibi's storage/download/beep bridge
    js/preview.js     live canvas preview (WebGL2 / software renderer)
    js/gl.js          WebGL2 renderer
    fonts/            Geist + Inter (see NOTICE.md)
  tools/build.sh      builds site/wasm/hibi.wasm with clang
  tools/smoke.mjs     headless smoke test (node): instantiate, render frames
  NOTICE.md           third-party licenses and modifications
```

## Build it yourself

Prerequisites: `clang`, `lld`, `llvm` (for the flags) — on Debian/Ubuntu
`sudo apt-get install clang lld llvm`. Node is only needed for the smoke test.

```bash
./web/tools/build.sh       # → web/site/wasm/hibi.wasm (about 400 KB)
node web/tools/smoke.mjs   # instantiate + render frames headlessly
```

Try it locally:

```bash
python3 -m http.server 8765 --directory web/site
# open http://localhost:8765
```

`./web/tools/build.sh` honors `CC` and `TARGET`, e.g.
`CC="zig cc" TARGET="--target=wasm32-freestanding" ./web/tools/build.sh`
works on machines without a wasm clang (that is how this repo was developed).

## Deploy to GitHub Pages

The workflow `.github/workflows/pages.yml` builds the wasm and deploys
`web/site` on every push to `main` (and on manual dispatch). One-time setup:

1. Push this branch and merge it.
2. Repo **Settings → Pages → Build and deployment → Source: GitHub Actions**.
3. Actions tab → "Deploy Hibi for Web to GitHub Pages" → Run workflow — or just
   wait for the push to `main`.
4. The site is published at `https://<your-user>.github.io/<your-repo>/`.

GitHub Pages serves `web/site` verbatim, including `wasm/hibi.wasm` with the
`application/wasm` MIME type. The page works embedded: Pages does not send
`X-Frame-Options`, so any site can iframe it.

## Data, privacy, backup

Everything is one localStorage blob (`hibi-web-v1`): one line per project,
task, note or focus session, with `\ | newline` escaped. Settings →
**Export backup** downloads a plain-text snapshot (`hibi-backup.txt`);
**Clear all data** wipes the blob after a confirmation. There is no import yet —
the export is a keepsake/migration aid, not a restore path.

## Embedding notes

- The iframe is fully self-contained; it needs no permissions beyond
  `clipboard-write` (used by CUI's copy path) — drop the attribute if you don't
  want that.
- It auto-sizes to the iframe's `width`/`height`; `100% × 640px` works well.
- On narrow screens Hibi switches to a single-column layout with a menu sheet.
- Theme/accent persist per device (inside the iframe's storage partition).

## Developing

The app is a single C file on purpose — easy to read top to bottom:

- **Storage bridge**: `js_storage_save` / `js_storage_load` / `js_download` /
  `js_beep` in `hibi.c` are WebAssembly imports implemented by the patched
  `site/js/runtime.js`. `fopen` in the wasm shim always returns `NULL`, so
  localStorage is the persistence layer (the desktop build uses SQLite).
- **Frame loop**: `cui_app_run` + `frame()` builds the whole UI every frame;
  `cui_request_wakeup()` keeps the Pomodoro countdown honest while the tab is
  visible, and the countdown is computed from absolute deadlines, so hiding the
  tab does not drift the timer.
- **Quick-add grammar** mirrors `workspace.py::parse_quick_add`: `#tag`,
  `!low|!medium|!high|!urgent`, `today` / `tomorrow` / `next <weekday>` /
  `YYYY-MM-DD`, exactly one set of rules.

When you change CUI code or `hibi.c`, rerun `./web/tools/build.sh && node
web/tools/smoke.mjs`. The smoke test loads the module the same way the page
does and would catch a missing `env` import or an abort during startup.

For AI agents: this mirrors the **cui-web** skill in
[cui-skills](https://github.com/chiakoRh/cui-skills) — one C app with
`int main(void)` + `cui_app_run`, built with the CUI web pipeline, served from
a static `web/site/`. The main deviation is persistence: the stock pipeline
has no storage, so `runtime.js` carries a small localStorage bridge (see
`NOTICE.md`), and the page is Hibi's own shell rather than the CUI catalog.

## License

Hibi is MIT (see the repo root). The vendored CUI snapshot, host, shim, runtime
and fonts are MIT / permissive — see [`NOTICE.md`](NOTICE.md).
