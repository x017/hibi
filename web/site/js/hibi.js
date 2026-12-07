// Hibi for Web: loads hibi.wasm (the CUI port of the hibi desktop app) and
// keeps it filling the window, and wires up the "Embed" panel.
import { Preview } from './preview.js';

const stage = document.getElementById('stage');

const preview = new Preview({ module: 'hibi', content: 'Hibi', fill: true, container: stage, padding: 0 });
stage.append(preview.el);

const fit = () => {
  const r = stage.getBoundingClientRect();
  if (r.width > 0 && r.height > 0) preview.resize(r.width, r.height);
};

preview.start()
  .then(() => {
    fit();
    if ('ResizeObserver' in window) new ResizeObserver(fit).observe(stage);
    else window.addEventListener('resize', fit);
  })
  .catch((err) => {
    console.error(err);
    const box = document.createElement('div');
    box.className = 'noscript';
    const pre = document.createElement('p');
    pre.textContent = `Hibi failed to start: ${err && err.message ? err.message : err}`;
    box.replaceChildren(pre);
    stage.replaceChildren(box);
  });

/* --- embed panel --- */
const panel = document.getElementById('embed-panel');
const openBtn = document.getElementById('embed-open');
const closeBtn = document.getElementById('embed-close');
const code = document.getElementById('embed-code');
const copyBtn = document.getElementById('embed-copy');

const pageUrl = () => window.location.href.split('#')[0];
const snippet = () => `<iframe src="${pageUrl()}" title="Hibi" style="width:100%;height:640px;border:1px solid #222;border-radius:14px" allow="clipboard-write"></iframe>`;

function setOpen(open) {
  panel.hidden = !open;
  if (open) {
    code.value = snippet();
    code.focus();
    code.setSelectionRange(0, code.value.length);
  } else {
    openBtn.focus();
  }
}
openBtn.addEventListener('click', () => setOpen(panel.hidden));
closeBtn.addEventListener('click', () => setOpen(false));
document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && !panel.hidden) setOpen(false); });
document.addEventListener('pointerdown', (e) => { if (!panel.hidden && !panel.contains(e.target) && e.target !== openBtn) setOpen(false); });

copyBtn.addEventListener('click', async () => {
  code.value = snippet();
  try {
    await navigator.clipboard.writeText(code.value);
  } catch {
    code.select();
    document.execCommand('copy');
  }
  copyBtn.textContent = 'Copied';
  setTimeout(() => { copyBtn.textContent = 'Copy snippet'; }, 1600);
});
