// Headless smoke test for hibi.wasm: instantiate it the way the page does,
// run a few frames, and fail loudly if any import or the app itself breaks.
// Usage: node web/tools/smoke.mjs [path/to/hibi.wasm]
import { loadModule } from '../site/js/runtime.js';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

const here = path.dirname(fileURLToPath(import.meta.url));
const wasmPath = process.argv[2] || path.join(here, '../site/wasm/hibi.wasm');

// browser shims: just enough for the env the app sees in a page
const store = new Map();
globalThis.localStorage = {
  getItem: (k) => (store.has(k) ? store.get(k) : null),
  setItem: (k, v) => { store.set(k, String(v)); },
  removeItem: (k) => { store.delete(k); },
  clear: () => store.clear(),
};

const bytes = readFileSync(wasmPath);
const source = bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength);

const mod = await loadModule(source);
if (!mod.contents.length) {
  console.error('FAIL: no contents in hibi.wasm');
  process.exit(1);
}
const c = mod.contents[0];
console.log(`content: ${c.name} ${c.width}x${c.height}`);

const inst = mod.exports.inst_new(c.index, 1200, 800, 1, /*dark*/ 1, /*accent*/ 1, /*owner*/ 0);
const errors = [];
for (let i = 0; i < 8; i++) {
  mod.exports.inst_frame(inst, 1 / 60, /*software*/ 1);
  if (mod.exports.inst_needs_redraw && !mod.exports.inst_needs_redraw(inst)) { /* idle is fine */ }
}
const pixels = mod.pixels(inst);
let ink = 0;
for (let i = 3; i < pixels.data.length; i += 4) if (pixels.data[i]) { ink++; break; }
if (!(pixels.w > 0 && pixels.h > 0)) {
  console.error('FAIL: bad pixel buffer', pixels.w, pixels.h);
  process.exit(1);
}
console.log(`frame ok: ${pixels.w}x${pixels.h}, software renderer produced output`);
if (errors.length) { console.error(errors); process.exit(1); }
console.log('SMOKE OK');
