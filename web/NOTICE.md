# Third-party notices

Hibi for Web vendors a snapshot of **CUI**, the framework the desktop app's UI
toolkit family is built around, and the web pipeline it ships.

## CUI — https://github.com/yappologistic/CUI

Copyright (c) 2026 The CUI authors. MIT License. The full license text is in
[`vendor/cui/LICENSE`](vendor/cui/LICENSE).

Vendored under `vendor/cui/` (pruned to the web build: `include/`, the
`src/cui_*.c` implementation and the software renderer, `third_party/`), and
`host/` + `shim/` (the browser `cui_app_run` and the tiny libc for
`--target=wasm32`). `site/js/runtime.js`, `site/js/preview.js` and
`site/js/gl.js` are copies of CUI's browser runtime with local modifications:

- `runtime.js` adds four `env` imports used by Hibi: `js_storage_save`,
  `js_storage_load` (localStorage key/value bridge), `js_download` (browser
  file download) and `js_beep` (WebAudio chime). The storage blob Hibi keeps
  under the `hibi-web-v1` key is plain text and never leaves the browser.

## Fonts

`site/fonts/` contains **Geist** (Vercel, `LICENSE-Geist.txt`) and **Inter**
(`LICENSE-Inter.txt`), used by the page chrome and the embedded app.

## stb single-header libraries

`vendor/cui/third_party/` — `stb_image.h`, `stb_image_write.h`,
`stb_truetype.h`, `stb_rect_pack.h`. Public domain / MIT, by Sean Barrett and
contributors. See the headers for their licenses.
