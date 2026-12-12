/* Custom dropdowns + cart page + hamburger + themes (jsdom).
   Run: NODE_PATH=~/workspace/noir-deploy/node_modules node test_ui.js */
const fs = require('fs');
const path = require('path');
let JSDOM;
try { ({JSDOM} = require('jsdom')); }
catch { ({JSDOM} = require(path.join(process.env.HOME, 'workspace/noir-deploy/node_modules/jsdom'))); }
const assert = require('assert');

const dom = new JSDOM('<!doctype html><html lang="fa" dir="rtl"><body><main id="view"></main></body></html>',
  {url: 'https://example.test/', runScripts: 'outside-only', pretendToBeVisual: true});
const {window} = dom;
window.scrollTo = () => {};
const catalog = [];
const cats = ['profile','frame','glow','name','theme','bg','badge','avatar','pet','effect','bundle','boost'];
cats.forEach((c, i) => catalog.push({id: c + '-a', cat: c, name: c + ' الف', price: 50 + i * 10, extra: '#888'}));
catalog.push({id: 'theme-blood', cat: 'theme', name: 'تم خون', price: 120, extra: '#e11d48'});
catalog.push({id: 'theme-mono', cat: 'theme', name: 'تم خاکستری', price: 80, extra: '#a3a3a3'});
const me = {coins: 1000, xp: 0, owned: ['theme-a'], equipped: {}, avatar_id: 0,
  display_name: 'Parham', level: {index: 3, title: 'x'}, daily: {streak: 1}};
const apiCalls = [];
window.NOIR = {
  S: {me}, esc: s => String(s ?? '').replace(/[&<>"]/g, ''),
  toast: () => {}, haptic: () => {}, sfx: () => {}, go: () => {},
  setMe: m => { window.NOIR.S.me = m; },
  render: () => { window.document.getElementById('view').innerHTML = window.NOIRX.shopHTML(); },
  api: async (p, method, body) => {
    apiCalls.push([p, body]);
    if (p === '/api/x/cart') {
      const st = window.NOIRX.state;
      st.cart = body.on ? [...new Set([...st.cart, body.item_id])]
        : st.cart.filter(x => x !== body.item_id);
      return {state: st};
    }
    if (p === '/api/x/cart/checkout') { window.NOIRX.state.cart = []; return {state: window.NOIRX.state}; }
    if (p === '/api/x/prefs') return {state: window.NOIRX.state};
    return {};
  },
};
for (const f of ['web/js/noir-ui.js', 'web/js/extra-shop.js']) {
  window.eval(fs.readFileSync(path.join(__dirname, f), 'utf8'));
}
const {document} = window;
document.addEventListener('change', e => {
  if (e.target.dataset && e.target.dataset.xchange) {
    window.NOIRX.handle(e.target.dataset.xchange, e.target.dataset, e.target);
  }
});
window.NOIRX.state = {catalog, prefs: {lang: 'fa', mode: 'dark'}, profile: me,
  cart: ['theme-blood'], favorites: [], history: [], achievements: [],
  leaderboard: {coins: [{name: 'Nima', value: 5, equipped: {theme: 'theme-blood'}}]},
  wheel: {can_spin: true, prizes: [10]}, referral: {}, role: 'user'};
window.NOIR.render();
const tick = () => new Promise(r => setTimeout(r, 30));

(async () => {
  /* no native select anywhere in rendered shop */
  assert(!document.querySelector('select'), 'native select in shop');
  assert(document.querySelector('[data-noir-dd="x-sort"]'), 'sort dropdown missing');
  assert(document.querySelector('[data-act="x-menu"]'), 'hamburger missing');
  assert(document.querySelector('[data-act="x-cart-open"] .x-cartbadge'), 'cart badge missing');

  /* sort dropdown: opens in-app, picking cheapest re-sorts + fires handler */
  document.querySelector('[data-noir-dd="x-sort"] [data-noir-dd-btn]').click();
  const menu = document.querySelector('#x-sort-menu');
  assert.strictEqual(menu.hidden, false, 'sort menu did not open');
  menu.querySelector('[data-value="lo"]').click();
  await tick();
  assert.strictEqual(window.NOIRX.UI.sort, 'lo', 'sort state not set');
  assert.strictEqual(document.getElementById('x-sort').value, 'lo');
  const prices = [...document.querySelectorAll('#x-grid .item .btn.coin')]
    .map(b => parseInt(b.textContent.replace(/[۰-۹]/g, d => '۰۱۲۳۴۵۶۷۸۹'.indexOf(d)).replace(/[^\d]/g, ''), 10)).filter(Boolean);
  assert(prices.length > 2 && prices[0] <= prices[prices.length - 1], 'grid not re-sorted');

  /* outside tap closes */
  document.querySelector('[data-noir-dd="x-sort"] [data-noir-dd-btn]').click();
  document.body.click();
  assert.strictEqual(document.querySelector('#x-sort-menu').hidden, true, 'outside tap did not close');

  /* language dropdown actually switches */
  document.getElementById('view').innerHTML = window.NOIRX.profileHTML();
  document.querySelector('[data-noir-dd="x-lang"] [data-noir-dd-btn]').click();
  document.querySelector('#x-lang-menu [data-value="en"]').click();
  await tick();
  assert.strictEqual(window.NOIRX.state.prefs.lang, 'en', 'language did not switch');
  assert(apiCalls.some(([p, b]) => p === '/api/x/prefs' && b.lang === 'en'), 'prefs not saved');
  window.NOIRX.state.prefs.lang = 'fa';
  window.NOIR.render();

  /* hamburger lists every category + cart; link lands on its section */
  await window.NOIRX.handle('x-menu', {}, null);
  const links = [...document.querySelectorAll('.x-drawer-link')];
  assert.strictEqual(links.length, cats.length + 2, 'drawer links: ' + links.length);
  assert(document.querySelector('[data-act="x-menu-cart"]'), 'cart link in drawer missing');
  for (const c of cats) {
    await window.NOIRX.handle('x-menu-cat', {id: c}, null);
    assert.strictEqual(window.NOIRX.UI.cat, c);
    assert(document.getElementById('x-catsec-' + c), 'section missing for ' + c);
    assert.strictEqual(window.NOIRX.UI.menu, false);
  }

  /* cart is its own page: open directly, remove, checkout */
  await window.NOIRX.handle('x-menu-cart', {}, null);
  assert(document.querySelector('.x-cartpage'), 'cart page did not open');
  assert(document.querySelector('[data-act="x-checkout"]'), 'checkout missing');
  assert(!document.querySelector('#x-grid'), 'cart page still shows shop grid');
  await window.NOIRX.handle('x-cart', {id: 'theme-blood', on: '0'}, null);
  assert.strictEqual(window.NOIRX.state.cart.length, 0, 'remove from cart failed');
  await window.NOIRX.handle('x-cart-back', {}, null);
  assert(document.querySelector('#x-grid'), 'back to shop failed');
  assert(!document.querySelector('.x-cartpage'));

  /* themes: 12 distinct palettes, apply/unequip/light/cache */
  const ids = Object.keys(window.NOIR_UI.THEMES);
  assert.strictEqual(ids.length, 12, 'theme count');
  const accents = new Set(), inks = new Set();
  for (const id of ids) {
    window.NOIR_UI.applyTheme(id, 'dark');
    const st = document.documentElement.style;
    accents.add(st.getPropertyValue('--accent'));
    inks.add(st.getPropertyValue('--ink'));
    assert(st.getPropertyValue('--night'), id + ' night missing');
    assert.strictEqual(window.localStorage.getItem('noir.equippedTheme'), id);
  }
  assert.strictEqual(accents.size, 12, 'accents not distinct');
  assert(inks.size >= 11, 'ink tones not distinct: ' + inks.size);
  window.NOIR_UI.applyTheme('theme-blood', 'dark');
  assert.strictEqual(document.documentElement.style.getPropertyValue('--accent'), '#e11d48');
  window.NOIR_UI.applyTheme('theme-mono', 'dark');
  assert.strictEqual(document.documentElement.style.getPropertyValue('--accent'), '#a3a3a3');
  /* reload: cached theme applies before server state */
  window.NOIR_UI.applyTheme('', 'dark');
  assert.strictEqual(document.documentElement.style.getPropertyValue('--accent'), '', 'unequip did not restore default');
  window.localStorage.setItem('noir.equippedTheme', 'theme-blood');
  window.NOIR_UI.applyCachedTheme();
  assert.strictEqual(document.documentElement.style.getPropertyValue('--accent'), '#e11d48', 'cached theme not applied');
  /* light mode keeps light tinted surfaces */
  window.NOIR_UI.applyTheme('theme-blood', 'light');
  assert(document.documentElement.style.getPropertyValue('--night').includes('color-mix'), 'light night not tinted');
  assert.strictEqual(document.documentElement.style.getPropertyValue('--accent'), '#e11d48');
  window.NOIR_UI.applyTheme('', 'dark');

  console.log('test_ui: ALL PASS (dropdowns, cart page, hamburger, 12 themes)');
process.exit(0);
})().catch(e => { console.error(e); process.exit(1); });
