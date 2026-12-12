/* NOIR shared UI: custom in-app dropdowns (never native OS pickers) and
   whole-app theme palettes. Loaded in <head> so a cached equipped theme is
   applied before first paint; server equipped state remains authoritative. */
(() => {
'use strict';
const esc = s => String(s ?? '').replace(/[&<>\"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '\"': '&quot;', "'": '&#39;'}[c]));

/* accent, accent-2, ink, night, dusk, dusk2, muted — black base tinted by
   each theme's own color, so red = red+black, gray = gray+black, etc. */
const THEMES = {
  'theme-ember':  ['#ff7a3d', '#d9501a', '#0d0603', '#180b05', '#241108', '#331a0d', '#b08a76'],
  'theme-mint':   ['#3fe0b5', '#1fa882', '#03100c', '#061a14', '#0b261e', '#12362b', '#7fb3a4'],
  'theme-rose':   ['#ff6b9d', '#d93a74', '#0e0409', '#1a0811', '#28101b', '#381828', '#b58a9b'],
  'theme-ocean':  ['#38bdf8', '#0369a1', '#030a10', '#06141e', '#0b2030', '#123044', '#7fa6ba'],
  'theme-mono':   ['#a3a3a3', '#525252', '#050505', '#101010', '#1a1a1a', '#262626', '#9a9a9a'],
  'theme-candy':  ['#f472b6', '#a855f7', '#0d0512', '#180a20', '#241231', '#331c45', '#b394c2'],
  'theme-blood':  ['#e11d48', '#7f1d1d', '#0c0205', '#170409', '#24070f', '#340c17', '#b07f8c'],
  'theme-gold':   ['#ffb648', '#b45309', '#0d0802', '#181004', '#251806', '#36230a', '#b39a72'],
  'theme-ice':    ['#7dd3fc', '#0369a1', '#040b11', '#081824', '#0e2638', '#163650', '#8fb2c7'],
  'theme-toxic':  ['#84cc16', '#3f6212', '#070d02', '#0f1805', '#18260a', '#223610', '#93ad74'],
  'theme-lava':   ['#f97316', '#7c2d12', '#0d0502', '#1a0a04', '#281206', '#3a1c0a', '#b58d74'],
  'theme-galaxy': ['#7c3aed', '#db2777', '#07040f', '#100822', '#1a1136', '#261a4c', '#9d8fc2'],
};
const VARS = ['--accent', '--accent-2', '--ink', '--night', '--dusk', '--dusk2', '--muted'];

function applyTheme(themeId, mode) {
  const root = document.documentElement;
  const p = THEMES[themeId];
  root.dataset.noirTheme = p ? themeId : '';
  if (!p) {
    VARS.concat('--accent2', '--accent-ink', '--text', '--faint', '--line', '--line2')
      .forEach(v => root.style.removeProperty(v));
    try { localStorage.removeItem('noir.equippedTheme'); } catch { /* blocked */ }
    return null;
  }
  const [accent, accent2, ink, night, dusk, dusk2, muted] = p;
  root.style.setProperty('--accent', accent);
  root.style.setProperty('--accent-2', accent2);
  root.style.setProperty('--accent2', accent2);
  root.style.setProperty('--accent-ink', ink);
  if (mode === 'light') {
    /* keep light surfaces, tinted by the theme accent */
    root.style.setProperty('--ink', `color-mix(in srgb, ${accent} 8%, #f7f5fb)`);
    root.style.setProperty('--night', `color-mix(in srgb, ${accent} 4%, #ffffff)`);
    root.style.setProperty('--dusk', `color-mix(in srgb, ${accent} 12%, #f1eef8)`);
    root.style.setProperty('--dusk2', `color-mix(in srgb, ${accent} 20%, #e7e2f4)`);
    root.style.removeProperty('--text');
    root.style.removeProperty('--muted');
    root.style.removeProperty('--faint');
    root.style.removeProperty('--line');
    root.style.removeProperty('--line2');
  } else {
    root.style.setProperty('--ink', ink);
    root.style.setProperty('--night', night);
    root.style.setProperty('--dusk', dusk);
    root.style.setProperty('--dusk2', dusk2);
    root.style.setProperty('--muted', muted);
    root.style.setProperty('--text', '#f7f4ff');
    root.style.setProperty('--faint', muted);
    root.style.setProperty('--line', `color-mix(in srgb, ${accent} 18%, rgba(255,255,255,.07))`);
    root.style.setProperty('--line2', `color-mix(in srgb, ${accent} 30%, rgba(255,255,255,.12))`);
  }
  try { localStorage.setItem('noir.equippedTheme', themeId); } catch { /* blocked */ }
  return p;
}

function applyCachedTheme() {
  try {
    const id = localStorage.getItem('noir.equippedTheme');
    if (id && THEMES[id]) applyTheme(id, document.documentElement.dataset.mode);
  } catch { /* storage blocked: server state applies it after load */ }
}

/* ------------------------------------------------ custom dropdown
   Renders a NOIR-styled button + in-app menu. A hidden input carries the
   id/value (and data-xchange) so existing handlers reading el.value and
   listening for bubbling `change` keep working unchanged. */
function dropdownHTML(o) {
  const options = o.options || [];
  const sel = options.find(x => String(x.value) === String(o.value)) || options[0] || {value: '', label: '—'};
  const menuId = o.id + '-menu';
  return `<div class="noir-dd ${esc(o.className || '')}" data-noir-dd="${esc(o.id)}">
    <input type="hidden" id="${esc(o.id)}" value="${esc(sel.value)}"${o.xchange ? ` data-xchange="${esc(o.xchange)}"` : ''}>
    <button type="button" class="noir-dd-btn" data-noir-dd-btn aria-haspopup="listbox"
      aria-expanded="false" aria-controls="${esc(menuId)}" aria-label="${esc(o.ariaLabel || sel.label)}">
      <span class="noir-dd-label">${esc(sel.label)}</span><span class="noir-dd-chev" aria-hidden="true">▾</span>
    </button>
    <div class="noir-dd-menu" id="${esc(menuId)}" role="listbox" hidden>
      ${options.map(x => `<button type="button" class="noir-dd-opt" role="option"
        aria-selected="${String(x.value) === String(sel.value)}" data-noir-dd-opt
        data-value="${esc(x.value)}"><span class="noir-dd-check" aria-hidden="true">${String(x.value) === String(sel.value) ? '✓' : ''}</span><span>${esc(x.label)}</span></button>`).join('')}
    </div>
  </div>`;
}

let openWrap = null;
function closeDropdown() {
  if (!openWrap) return;
  const menu = openWrap.querySelector('.noir-dd-menu');
  const btn = openWrap.querySelector('[data-noir-dd-btn]');
  if (menu) { menu.hidden = true; menu.classList.remove('open', 'up'); }
  if (btn) btn.setAttribute('aria-expanded', 'false');
  openWrap = null;
}
function openDropdown(wrap) {
  if (openWrap === wrap) { closeDropdown(); return; }
  closeDropdown();
  const menu = wrap.querySelector('.noir-dd-menu');
  const btn = wrap.querySelector('[data-noir-dd-btn]');
  if (!menu || !btn) return;
  menu.hidden = false;
  /* flip up when there is not enough room below */
  const r = btn.getBoundingClientRect();
  const roomBelow = (window.innerHeight || 0) - r.bottom;
  menu.classList.toggle('up', roomBelow < Math.min(menu.scrollHeight + 16, 300) && r.top > roomBelow);
  requestAnimationFrame(() => menu.classList.add('open'));
  btn.setAttribute('aria-expanded', 'true');
  openWrap = wrap;
  const cur = menu.querySelector('[aria-selected=\"true\"]');
  if (cur && cur.scrollIntoView) cur.scrollIntoView({block: 'nearest'});
}
function pickOption(opt) {
  const wrap = opt.closest('[data-noir-dd]');
  if (!wrap) return;
  const input = wrap.querySelector('input[type=\"hidden\"]');
  const label = wrap.querySelector('.noir-dd-label');
  const value = opt.dataset.value;
  wrap.querySelectorAll('[data-noir-dd-opt]').forEach(x => {
    const on = x === opt;
    x.setAttribute('aria-selected', String(on));
    const check = x.querySelector('.noir-dd-check');
    if (check) check.textContent = on ? '✓' : '';
  });
  if (label) label.textContent = opt.textContent.replace(/^✓/, '').trim();
  closeDropdown();
  if (input) {
    input.value = value;
    input.dispatchEvent(new Event('change', {bubbles: true}));
  }
}

if (typeof document !== 'undefined' && document.addEventListener) {
  document.addEventListener('click', e => {
    const opt = e.target.closest && e.target.closest('[data-noir-dd-opt]');
    if (opt) { pickOption(opt); return; }
    const btn = e.target.closest && e.target.closest('[data-noir-dd-btn]');
    if (btn) { openDropdown(btn.closest('[data-noir-dd]')); return; }
    if (openWrap && !(e.target.closest && e.target.closest('[data-noir-dd]'))) closeDropdown();
  });
  document.addEventListener('keydown', e => {
    if (!openWrap) return;
    if (e.key === 'Escape') { closeDropdown(); return; }
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      const opts = [...openWrap.querySelectorAll('[data-noir-dd-opt]')];
      const i = opts.indexOf(document.activeElement);
      const next = e.key === 'ArrowDown'
        ? opts[Math.min(opts.length - 1, i + 1)] : opts[Math.max(0, i - 1)];
      if (next) next.focus();
    }
  });
}

window.NOIR_UI = {THEMES, applyTheme, applyCachedTheme, dropdownHTML, closeDropdown};
})();
