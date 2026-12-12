/* NOIR Mini App: shell, API client, pages and the game runtime. */
(() => {
'use strict';

const $ = (s, r = document) => r.querySelector(s);
const nf = new Intl.NumberFormat('fa-IR');
const fa = n => nf.format(Math.round(Number(n) || 0));
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
const rand = (n) => Math.floor(Math.random() * n);
const pick = a => a[rand(a.length)];

const tg = window.Telegram && window.Telegram.WebApp;
/* Telegram passes launch data in the URL hash (#tgWebAppData=...).
   Extract from every source and re-extract at boot(): some clients
   inject the hash after first paint, and deciding guest mode once at
   script load locked real Telegram launches into demo mode. */
function hashInitData() {
  try {
    const h = location.hash.replace(/^#/, '');
    const p = new URLSearchParams(h);
    return p.get('tgWebAppData') || '';
  } catch { return ''; }
}
function storedInitData() {
  try {
    const raw = sessionStorage.getItem('initParams');
    const p = raw ? JSON.parse(raw) : null;
    return (p && p.tgWebAppData) || '';
  } catch { return ''; }
}
function extractInitData() {
  return (tg && tg.initData) || hashInitData() || storedInitData() || '';
}
let initData = extractInitData();
let demo = !initData;
function launchDiag() {
  try {
    const keys = [...new URLSearchParams(location.hash.replace(/^#/, '')).keys()];
    return `platform=${(tg && tg.platform) || '-'} ver=${(tg && tg.version) || '-'} hash=[${keys.join(',')}]`;
  } catch { return 'diag-err'; }
}

const ORDER = ['platform', 'runner', 'snake', 'g2048', 'mines', 'ttt', 'connect4', 'memory', 'mole', 'reaction', 'typing'];
const GAMES = {};

const S = {
  page: 'home', arcadeTab: 'games', board: 'xp', me: null, cfg: null, hub: null, boards: {},
  game: null, run: null, diffs: {}, busy: false,
  sound: load('sound', true), haptics: load('haptics', true),
};

function load(k, d) { try { const v = localStorage.getItem('noir.' + k); return v === null ? d : JSON.parse(v); } catch { return d; } }
function save(k, v) { try { localStorage.setItem('noir.' + k, JSON.stringify(v)); } catch { /* storage can be blocked */ } }

/* ---------------------------------------------------------------- feedback */

let toastTimer;
function toast(msg) {
  const t = $('#toast');
  t.textContent = msg;
  t.classList.add('show');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.classList.remove('show'), 2600);
}

function haptic(kind = 'light') {
  if (!S.haptics) return;
  try {
    const h = tg && tg.HapticFeedback;
    if (h) {
      if (kind === 'success' || kind === 'error' || kind === 'warning') h.notificationOccurred(kind);
      else if (kind === 'select') h.selectionChanged();
      else h.impactOccurred(kind);
    } else if (navigator.vibrate) {
      navigator.vibrate(kind === 'heavy' || kind === 'error' ? 30 : 10);
    }
  } catch { /* unsupported */ }
}

let actx;
function sfx(name) {
  if (!S.sound) return;
  try {
    actx = actx || new (window.AudioContext || window.webkitAudioContext)();
    if (actx.state === 'suspended') actx.resume();
    const seq = {
      tap: [[520, .05, 'triangle']], pop: [[700, .06, 'sine'], [940, .06, 'sine']],
      good: [[620, .07, 'triangle'], [820, .09, 'triangle']], bad: [[190, .14, 'sawtooth']],
      win: [[520, .09, 'triangle'], [660, .09, 'triangle'], [880, .16, 'triangle']],
      lose: [[330, .13, 'sawtooth'], [220, .2, 'sawtooth']], coin: [[1040, .05, 'square'], [1560, .08, 'square']],
      jump: [[380, .05, 'square'], [560, .07, 'square']],
    }[name] || [];
    let t = actx.currentTime;
    for (const [f, d, type] of seq) {
      const o = actx.createOscillator(), g = actx.createGain();
      o.type = type; o.frequency.value = f;
      g.gain.setValueAtTime(.0001, t); g.gain.exponentialRampToValueAtTime(.12, t + .01);
      g.gain.exponentialRampToValueAtTime(.0001, t + d);
      o.connect(g).connect(actx.destination); o.start(t); o.stop(t + d + .02);
      t += d * .9;
    }
  } catch { /* audio blocked */ }
}

/* ---------------------------------------------------------------- API */

async function api(path, method = 'GET', body) {
  let r;
  try {
    r = await fetch(path, {
      method,
      headers: {'Content-Type': 'application/json', 'X-Telegram-Init-Data': initData},
      body: body ? JSON.stringify(body) : undefined,
    });
  } catch {
    throw Object.assign(new Error('ارتباط با سرور برقرار نشد. اینترنتت رو چک کن.'), {status: 0});
  }
  let j = {};
  try { j = await r.json(); } catch { /* not json */ }
  if (!r.ok) {
    const detail = typeof j.detail === 'string' ? j.detail : 'خطا در ارتباط با سرور';
    throw Object.assign(new Error(detail.replace(/^join_required:\s*/, '')),
      {status: r.status, code: j.code || '', channels: j.channels || []});
  }
  return j;
}

async function act(fn, okMsg) {
  if (S.busy) return;
  S.busy = true;
  try {
    const r = await fn();
    if (okMsg) toast(okMsg(r));
    return r;
  } catch (e) { toast(e.message); haptic('error'); }
  finally { S.busy = false; }
}

function needLogin() {
  toast('برای ذخیره‌ی پیشرفت، مینی‌اپ رو از داخل ربات تلگرام باز کن.');
}

/* ---------------------------------------------------------------- avatars */

const AV = [
  ['#8b5cf6', '<path d="M50 12C30 12 23 34 25 53c1 9 7 14 25 14s24-5 25-14c2-19-5-41-25-41z" fill="#0d0a16"/><ellipse cx="50" cy="49" rx="15" ry="17" fill="#1d1630"/><rect x="39.5" y="46" width="8" height="3.6" rx="1.8" fill="#dcc8ff"/><rect x="52.5" y="46" width="8" height="3.6" rx="1.8" fill="#dcc8ff"/>'],
  ['#19b99a', '<ellipse cx="50" cy="45" rx="19" ry="22" fill="#e9dcc9"/><path d="M30 42c0-15 8-24 20-24s20 9 20 24c-6-7-12-9-20-9s-14 2-20 9z" fill="#0d0a16"/><rect x="32" y="41" width="36" height="10" rx="5" fill="#5ff2d0"/><path d="M43 60q7 4 14 0" stroke="#5b3d33" stroke-width="2.6" fill="none" stroke-linecap="round"/>'],
  ['#f0508c', '<path d="M29 34l-3-22 18 11zM71 34l3-22-18 11z" fill="#0d0a16"/><ellipse cx="50" cy="47" rx="22" ry="21" fill="#f6dbe6"/><path d="M38 46q4-4.5 8 0M54 46q4-4.5 8 0" stroke="#2a1220" stroke-width="3" fill="none" stroke-linecap="round"/><path d="M47 55h6l-3 3z" fill="#e05a8a"/>'],
  ['#e69b2e', '<path d="M33 31C26 25 26 15 31 10c2 9 8 14 13 17zM67 31c7-6 7-16 2-21-2 9-8 14-13 17z" fill="#ff5c5c"/><ellipse cx="50" cy="47" rx="21" ry="22" fill="#f2cba3"/><circle cx="42" cy="45" r="2.6" fill="#241008"/><circle cx="58" cy="45" r="2.6" fill="#241008"/><path d="M42 57q8 6 16 0" stroke="#241008" stroke-width="2.6" fill="none" stroke-linecap="round"/>'],
  ['#4a7dff', '<path d="M28 74V46c0-15 10-26 22-26s22 11 22 26v28l-7-5-7 5-8-5-8 5-7-5z" fill="#eaf0ff"/><ellipse cx="42" cy="45" rx="3.6" ry="5.4" fill="#101830"/><ellipse cx="58" cy="45" rx="3.6" ry="5.4" fill="#101830"/><ellipse cx="50" cy="57" rx="4" ry="5" fill="#101830"/>'],
  ['#8b8ba3', '<path d="M64 20a28 28 0 1 0 0 56 22 22 0 1 1 0-56z" fill="#f1e9c8"/><circle cx="72" cy="30" r="2" fill="#f1e9c8"/><circle cx="78" cy="48" r="1.5" fill="#f1e9c8"/><circle cx="68" cy="66" r="2" fill="#f1e9c8"/>'],
];
function avatarSVG(i, size) {
  const [c, body] = AV[i] || AV[0];
  const shoulders = i === 5 ? '' : '<path d="M12 100C14 76 32 68 50 68s36 8 38 32z" fill="#0d0a16"/>';
  return `<svg viewBox="0 0 100 100" ${size ? `width="${size}" height="${size}"` : ''} aria-hidden="true"><defs><radialGradient id="ag${i}" cx=".3" cy=".15" r="1.1"><stop offset="0" stop-color="${c}"/><stop offset="1" stop-color="#120e1e"/></radialGradient></defs><rect width="100" height="100" fill="url(#ag${i})"/>${shoulders}${body}</svg>`;
}
function avatar(i, eq = {}, cls = '') {
  if (window.NOIRX && window.NOIRX.avatarHTML && (eq.profile || eq.pet)) return window.NOIRX.avatarHTML(eq, cls === 'lg' ? 76 : cls === 'sm' ? 36 : 56, i, cls);
  return `<div class="av ${cls} ${eq.frame ? 'frame-' + eq.frame : ''}">${avatarSVG(i)}</div>`;
}
const nameCls = eq => (eq && eq.name ? 'name-' + eq.name : '');

/* ---------------------------------------------------------------- icons */

const ICON = {
  home: '<svg viewBox="0 0 24 24"><path d="M3 11l9-7 9 7"/><path d="M5 10v10h14V10"/></svg>',
  play: '<svg viewBox="0 0 24 24"><rect x="3" y="7" width="18" height="11" rx="4"/><path d="M8 10v5M5.5 12.5h5"/><circle cx="16" cy="11.5" r=".8"/><circle cx="18" cy="13.5" r=".8"/></svg>',
  music: '<svg viewBox="0 0 24 24"><path d="M9 18V6l11-2v12"/><circle cx="6.5" cy="18" r="2.5"/><circle cx="17.5" cy="16" r="2.5"/></svg>',
  bag: '<svg viewBox="0 0 24 24"><path d="M5 8h14l-1 12H6z"/><path d="M9 8a3 3 0 0 1 6 0"/></svg>',
  user: '<svg viewBox="0 0 24 24"><circle cx="12" cy="8" r="4"/><path d="M4 21c1-5 4-7 8-7s7 2 8 7"/></svg>',
  back: '<svg viewBox="0 0 24 24"><path d="M9 5l7 7-7 7"/></svg>',
  link: '<svg viewBox="0 0 24 24"><path d="M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1"/><path d="M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1"/></svg>',
  star: '<svg viewBox="0 0 24 24"><path d="M12 2.5l2.9 6.1 6.6.8-4.9 4.6 1.3 6.6L12 17.2 6.1 20.6l1.3-6.6L2.5 9.4l6.6-.8z"/></svg>',
};
const tabs = [['home', 'خانه', ICON.home], ['arcade', 'بازی', ICON.play], ['music', 'موزیک', ICON.music], ['store', 'فروشگاه', ICON.bag], ['profile', 'پروفایل', ICON.user]];
const stars = (n, big) => `<span class="${big ? 'big-stars' : 'stars'}" aria-label="${n} ستاره">${[0, 1, 2].map(i => ICON.star.replace('<svg', `<svg class="${i < n ? 'on' : ''}"`)).join('')}</span>`;

/* ---------------------------------------------------------------- items */

const ITEM = {
  'aura-frame': ['قاب آئورا', 'هاله‌ی رنگی دور آواتار'],
  'gold-frame': ['قاب طلایی', 'دو حلقه‌ی طلا دور آواتار'],
  'violet-glow': ['درخشش بنفش', 'کارت خانه‌ات از داخل نور می‌گیره'],
  'ember-glow': ['درخشش اخگر', 'نور نارنجی پشت کارت خانه'],
  'dark-name': ['اسم فلزی', 'اسمت با رنگ فلز تیره می‌درخشه'],
  'gold-name': ['اسم طلایی', 'اسمت با رنگ طلا نوشته می‌شه'],
  'theme-ember': ['تم اخگر', 'رنگ اصلی کل برنامه نارنجی می‌شه'],
  'theme-mint': ['تم نعنا', 'رنگ اصلی کل برنامه سبز نعنایی می‌شه'],
  'theme-rose': ['تم رز', 'رنگ اصلی کل برنامه صورتی می‌شه'],
};
const THEME_COLOR = {'theme-ember': '#ff7a3d', 'theme-mint': '#3fe0b5', 'theme-rose': '#ff6b9d'};
const CAT_TITLE = {frame: 'قاب آواتار', glow: 'درخشش کارت', name: 'استایل اسم', theme: 'رنگ برنامه'};

/* ---------------------------------------------------------------- state */

function guestMe() {
  const u = (tg && tg.initDataUnsafe && tg.initDataUnsafe.user) || {};
  return {display_name: u.first_name || 'مهمان', avatar_id: 0, coins: 0, xp: 0, plays: 0, best: {}, owned: [], equipped: {},
    level: {index: 1, count: 6, title: 'تازه‌وارد', floor: 0, next: 10, progress: 0},
    daily: {streak: 0, claimed_today: false, next_coins: 20}, quests: [], caps: {xp_left: 0, coins_left: 0}};
}

function applyTheme() {
  const t = S.me && S.me.equipped && S.me.equipped.theme;
  if (t) document.documentElement.dataset.theme = t.replace('theme-', '');
  else delete document.documentElement.dataset.theme;
}

function setMe(m) {
  S.me = m;
  applyTheme();
}

/* ---------------------------------------------------------------- pages */

function levelBlock(me) {
  const lv = me.level;
  const segs = 20, filled = lv.progress * segs;
  let bars = '';
  for (let i = 0; i < segs; i++) {
    if (i + 1 <= Math.floor(filled)) bars += '<i class="on"></i>';
    else if (i < filled) bars += `<i class="half" style="--p:${Math.round((filled - i) * 100)}%"></i>`;
    else bars += '<i></i>';
  }
  const nextTitle = lv.next === null ? null : (S.cfg ? S.cfg.levels[lv.index].title : '');
  const line = lv.next === null ? 'به بالاترین سطح رسیدی.' : `${fa(lv.next - me.xp)} امتیاز تا «${esc(nextTitle)}»`;
  return `<div class="lvl">${esc(lv.title)}<small>سطح ${fa(lv.index)} از ${fa(lv.count)}</small></div>
    <div class="tube" role="progressbar" aria-valuenow="${Math.round(lv.progress * 100)}" aria-valuemin="0" aria-valuemax="100">${bars}</div>
    <div class="small muted">${line}</div>`;
}

function gamesGrid() {
  return `<div class="games">${ORDER.filter(id => GAMES[id]).map(id => {
    const g = GAMES[id], b = S.me.best[id];
    return `<button class="poster" style="--c:${g.accent}" data-act="open-game" data-id="${id}">
      <span class="art">${g.icon}</span>
      <span><b>${g.name}</b><small>${g.tag}</small>
      <span class="meta">${stars(b ? b.stars : 0)}<span class="num">${b ? fa(b.best) : ''}</span></span></span></button>`;
  }).join('')}</div>`;
}

function homePage() {
  const me = S.me;
  const eq = me.equipped || {};
  const d = me.daily;
  const dayNum = Math.floor(Date.now() / 864e5);
  const gid = ORDER.filter(id => GAMES[id])[dayNum % Math.max(1, ORDER.filter(id => GAMES[id]).length)];
  const g = GAMES[gid];
  const streakDots = Array.from({length: 7}, (_, i) => {
    const got = i < (d.streak % 7 || (d.streak && d.claimed_today ? 7 : 0));
    return `<i class="${got ? 'got' : ''}">${fa(i + 1)}</i>`;
  }).join('');
  const quests = me.quests.map(q => {
    const t = QUEST_TEXT[q.id];
    const btn = q.claimed ? '<span class="small muted">گرفتی</span>'
      : q.done ? `<button class="btn sm coin" data-act="claim-quest" data-id="${q.id}">${fa(q.coins)} <span class="coin-ico"></span></button>`
        : `<span class="small muted num">${fa(q.progress)} از ${fa(q.goal)}</span>`;
    return `<div class="quest"><div><div>${t}</div><div class="small muted">${fa(q.coins)} سکه و ${fa(q.xp)} امتیاز</div></div>${btn}
      <div class="bar"><b style="width:${q.progress / q.goal * 100}%"></b></div></div>`;
  }).join('');
  return `<section>
    ${demo ? '<div class="demo-note">حالت نمایشی: بازی‌ها کار می‌کنن ولی چیزی ذخیره نمی‌شه. برای ذخیره‌ی امتیاز از داخل ربات وارد شو.<br><small dir="ltr">${launchDiag()}</small></div>' : ''}
    <div class="player ${eq.glow ? 'glow-' + eq.glow : ''}">
      <div class="row" style="margin-bottom:16px">${avatar(me.avatar_id, eq, 'lg')}
        <div class="grow"><div class="small muted">خوش اومدی</div><h1 class="${nameCls(eq)}" style="font-size:21px">${eq.crown ? '👑 ' : ''}${esc(me.display_name)}</h1></div></div>
      ${levelBlock(me)}
      <div class="wallet"><span class="pill num"><span class="coin-ico"></span>${fa(me.coins)}</span>
        <span class="pill num"><span class="xp-ico"></span>${fa(me.xp)} امتیاز</span></div>
    </div>

    <div class="head"><h2>جایزه‌ی روزانه</h2><span class="small muted">${d.streak ? fa(d.streak) + ' روز پشت سر هم' : 'امروز شروع کن'}</span></div>
    <div class="card"><div class="days" aria-hidden="true">${streakDots}</div>
      <button class="btn block ${d.claimed_today ? '' : 'coin'}" data-act="claim-daily" ${d.claimed_today || demo ? 'disabled' : ''}>
        ${d.claimed_today ? 'امروز گرفتی. فردا برگرد' : `بگیر ${fa(d.next_coins)} <span class="coin-ico"></span>`}</button>
      ${d.claimed_today ? '' : '<div class="small muted" style="margin-top:8px;text-align:center">هر روز پشت سر هم بیشتر می‌شه، تا ۷ روز.</div>'}</div>

    ${me.quests.length ? `<div class="head"><h2>ماموریت‌های امروز</h2></div><div class="card">${quests}</div>` : ''}

    ${g ? `<div class="head"><h2>پیشنهاد امروز</h2></div>
    <button class="pick" style="--c:${g.accent}" data-act="open-game" data-id="${gid}"><span class="art">${g.icon}</span>
      <span class="grow"><b style="font-size:17px;display:block">${g.name}</b><span class="small muted">${g.desc}</span></span></button>` : ''}

    ${window.NOIRX && window.NOIRX.state ? window.NOIRX.homeHTML() : ''}
    <div class="head"><h2>همه‌ی بازی‌ها</h2><span class="small muted">${fa(ORDER.filter(id => GAMES[id]).length)} بازی</span></div>
    ${gamesGrid()}
  </section>`;
}
const QUEST_TEXT = {play3: 'سه بازی انجام بده', variety: 'دو بازی مختلف امتحان کن', star2: 'توی یک بازی دو ستاره بگیر'};

function arcadePage() {
  const seg = `<div class="seg" role="group">${[['games', 'بازی‌ها'], ['ranks', 'رتبه‌ها']].map(([k, t]) =>
    `<button data-act="seg" data-v="${k}" aria-pressed="${S.arcadeTab === k}">${t}</button>`).join('')}</div>`;
  let body;
  if (S.arcadeTab === 'games') {
    body = `<div style="margin-top:14px">${gamesGrid()}</div>` + (window.NOIRG ? window.NOIRG.arcadeHTML() : '');
  } else {
    const chips = [['xp', 'امتیاز کل'], ...ORDER.filter(id => GAMES[id]).map(id => [id, GAMES[id].name])];
    body = `<div class="chips" style="margin:14px 0;flex-wrap:nowrap;overflow-x:auto;padding-bottom:4px">${chips.map(([k, t]) =>
      `<button class="chip" style="flex:none" data-act="board" data-id="${k}" aria-pressed="${S.board === k}">${t}</button>`).join('')}</div>
      <div class="card" id="board-card">${boardHTML()}</div>`;
  }
  return `<section><div class="head"><h2>بازی‌ها</h2><span class="small muted">${fa(ORDER.filter(id => GAMES[id]).length)} بازی</span></div>${seg}${body}</section>`;
}

function boardHTML() {
  if (demo) return '<div class="empty">رتبه‌ها فقط توی نسخه‌ی تلگرام کار می‌کنن.</div>';
  const b = S.boards[S.board];
  if (!b) return '<div class="empty">در حال بارگذاری…</div>';
  if (b.error) return `<div class="empty">${esc(b.error)}</div>`;
  if (!b.entries.length) return '<div class="empty">هنوز کسی ثبت نشده. اولین نفر تو باش.</div>';
  const rows = b.entries.map(e => `<li class="${e.me ? 'me' : ''}"><span class="rk num">${fa(e.rank)}</span>${avatar(e.avatar_id, e.equipped, 'sm')}
    <span class="grow ${nameCls(e.equipped)}">${e.equipped && e.equipped.crown ? '👑 ' : ''}${esc(e.name)}</span><span class="val num">${fa(e.value)}</span></li>`).join('');
  const inList = b.entries.some(e => e.me);
  const mine = !inList && b.me.rank ? `<div class="kv" style="margin-top:6px"><span>رتبه‌ی تو: <b class="num">${fa(b.me.rank)}</b></span><b class="num">${fa(b.me.value)}</b></div>` : '';
  return `<ol class="lb">${rows}</ol>${mine}`;
}

async function loadBoard(id) {
  if (demo) return;
  try { S.boards[id] = await api('/api/leaderboard/' + id); } catch (e) { S.boards[id] = {error: e.message}; }
  if (S.page === 'arcade' && S.arcadeTab === 'ranks' && S.board === id) { const c = $('#board-card'); if (c) c.innerHTML = boardHTML(); }
}

function host(u) { try { return new URL(u).hostname; } catch { return u; } }

function musicPage() {
  const h = S.hub;
  const row = (icon, title, sub, url) => `<div class="linkrow"><span class="ico">${icon}</span><span class="grow"><b style="display:block">${esc(title)}</b><span class="small muted">${esc(sub)}</span></span>
    <button class="btn sm" data-act="open-link" data-url="${esc(url)}">باز کن</button></div>`;
  let list = '<div class="empty">در حال بارگذاری…</div>';
  if (demo) list = '<div class="empty">لینک‌ها فقط توی نسخه‌ی تلگرام نشون داده می‌شن.</div>';
  else if (h) {
    const rows = [];
    if (h.playlist) rows.push(row(ICON.music, 'پلی‌لیست اسپاتیفای', 'آهنگ‌هایی که این روزها گوش می‌دم', h.playlist));
    if (h.channel) rows.push(row(ICON.link, 'کانال', 'خبرها و آهنگ‌های جدید', h.channel));
    h.links.forEach(l => rows.push(row(ICON.link, l.title, host(l.url), l.url)));
    list = rows.join('') || '<div class="empty">هنوز لینکی اضافه نشده.</div>';
  }
  return `<section>
    <div class="head"><h2>موزیک</h2></div>
    <div class="card row" style="gap:18px"><div class="eq" aria-hidden="true">${'<i></i>'.repeat(7)}</div>
      <div class="grow"><b>گوش بده، بعد بازی کن</b><div class="small muted">این لینک‌ها رو صاحب ربات از پنل مدیریت تنظیم می‌کنه.</div></div></div>
    <div class="head"><h2>لینک‌ها</h2></div><div class="card">${list}</div>
    <div class="head"><h2>دانلود آهنگ و ویدیو</h2></div>
    <div class="card"><p style="margin:0 0 12px" class="small muted">لینک اسپاتیفای، ساندکلاد، یوتیوب یا اینستاگرام رو توی چت ربات بفرست تا برات دانلود کنه. دستور /download هم همین کار رو می‌کنه.</p>
      <button class="btn block" data-act="close-app">برگرد به چت ربات</button></div></section>`;
}

function itemPreview(id, me) {
  const cat = S.cfg.items[id].cat;
  if (cat === 'frame') return avatar(me.avatar_id, {frame: id}, '');
  if (cat === 'glow') return `<div class="glow-${id}" style="width:64px;height:44px;border-radius:12px;background:var(--night)"></div>`;
  if (cat === 'name') return `<b class="${'name-' + id}" style="font-size:19px">${esc(me.display_name)}</b>`;
  return `<span class="swatch" style="background:${THEME_COLOR[id]}"></span>`;
}

function storePage() {
  if (window.NOIRX && window.NOIRX.state) return window.NOIRX.shopHTML();
  const me = S.me;
  const sections = Object.keys(CAT_TITLE).map(cat => {
    const ids = Object.keys(S.cfg.items).filter(i => S.cfg.items[i].cat === cat);
    const cards = ids.map(id => {
      const owned = me.owned.includes(id), on = me.equipped[cat] === id, price = S.cfg.items[id].price;
      const btn = owned
        ? `<button class="btn sm ${on ? '' : 'primary'} block" data-act="equip" data-id="${id}" data-on="${on ? 0 : 1}">${on ? 'برش دار' : 'استفاده کن'}</button>`
        : `<button class="btn sm coin block" data-act="buy" data-id="${id}">${fa(price)} <span class="coin-ico"></span></button>`;
      return `<div class="item ${on ? 'on' : ''}"><div class="prev">${itemPreview(id, me)}</div>
        <b>${ITEM[id][0]}</b><span class="small muted" style="min-height:40px">${ITEM[id][1]}</span>${btn}</div>`;
    }).join('');
    return `<div class="head"><h2>${CAT_TITLE[cat]}</h2></div><div class="items">${cards}</div>`;
  }).join('');
  return `<section>
    <div class="row sb" style="margin-top:4px"><h2>فروشگاه</h2><span class="pill num"><span class="coin-ico"></span>${fa(me.coins)}</span></div>
    <p class="small muted" style="margin:6px 2px 0">سکه رو با بازی کردن و جایزه‌ی روزانه می‌گیری. هر چیزی که می‌خری همین‌جا روی پروفایلت اثر می‌ذاره.</p>
    ${sections}</section>`;
}

function profilePage() {
  const me = S.me, eq = me.equipped;
  const totalStars = Object.values(me.best).reduce((a, b) => a + b.stars, 0);
  const rows = ORDER.filter(id => GAMES[id]).map(id => {
    const b = me.best[id];
    return `<div class="kv"><span>${GAMES[id].name}</span><span class="row" style="gap:10px">${stars(b ? b.stars : 0)}<b class="num" style="min-width:46px;text-align:left">${b ? fa(b.best) : '–'}</b></span></div>`;
  }).join('');
  const toggle = (k, t) => `<div class="kv"><span>${t}</span><button class="switch" role="switch" aria-checked="${S[k]}" aria-label="${t}" data-act="toggle" data-k="${k}"></button></div>`;
  const ownerCard = (me.is_owner || (window.NOIRX && window.NOIRX.state && window.NOIRX.state.role !== 'user')) ? `<button class="pick" style="--c:#ffb648;margin-top:12px" data-act="admin-open"><span class="grow"><b style="font-size:16px;display:block">پنل مالک</b><span class="small muted">سکه و امتیاز · 🚫 مسدودسازی کاربر · تنظیمات فروشگاه</span></span></button>` : '';
  return `<section>
    <div class="card ${eq.glow ? 'glow-' + eq.glow : ''}" style="margin-top:4px"><div class="row">${avatar(me.avatar_id, eq, 'lg')}
      <div class="grow"><h1 class="${nameCls(eq)}" style="font-size:21px">${eq.crown ? '👑 ' : ''}${esc(me.display_name)}</h1>
      <div class="muted small">${esc(me.level.title)}، سطح ${fa(me.level.index)}</div>
      <div class="row small" style="gap:14px;margin-top:6px"><span class="num"><span class="xp-ico"></span> ${fa(me.xp)}</span><span class="num"><span class="coin-ico"></span> ${fa(me.coins)}</span></div></div></div></div>

    ${ownerCard}
    <div class="head"><h2>آمار</h2></div>
    <div class="card"><div class="kv"><span>بازی‌های ثبت‌شده</span><b class="num">${fa(me.plays)}</b></div>
      <div class="kv"><span>مجموع ستاره‌ها</span><b class="num">${fa(totalStars)} از ${fa(ORDER.length * 3)}</b></div></div>

    <div class="head"><h2>رکوردها</h2></div><div class="card">${rows}</div>

    <div class="head"><h2>ظاهر</h2></div>
    <div class="card"><label class="small muted" for="name-in">اسم نمایشی</label>
      <div class="row" style="margin:6px 0 16px"><input id="name-in" class="input" maxlength="20" value="${esc(me.display_name)}" autocomplete="off">
      <button class="btn primary" data-act="save-name" ${demo ? 'disabled' : ''}>ذخیره</button></div>
      <div class="small muted" style="margin-bottom:8px">آواتار</div>
      <div class="avatars">${AV.map((_, i) => `<button data-act="avatar" data-i="${i}" aria-pressed="${me.avatar_id === i}" aria-label="آواتار ${fa(i + 1)}" ${demo ? 'disabled' : ''}>${avatarSVG(i)}</button>`).join('')}</div></div>

    ${window.NOIRX && window.NOIRX.state ? window.NOIRX.profileHTML() : ''}
    <div class="head"><h2>تنظیمات</h2></div>
    <div class="card">${toggle('sound', 'صدای بازی‌ها')}${toggle('haptics', 'لرزش')}</div></section>`;
}

/* ---------------------------------------------------------------- owner panel */

S.admin = {users: [], log: [], notify: true, mode: 'add'};

function adminUsersHTML() {
  if (!S.admin.users.length) return '<div class="empty">کاربری پیدا نشد.</div>';
  return S.admin.users.map(u => `<button class="linkrow" style="width:100%;text-align:right" data-act="admin-pick" data-id="${u.id}">
    <span class="grow"><b style="display:block">${esc(u.name)}</b><span class="small muted ltr">${u.username ? '@' + esc(u.username) + ' ' : ''}${u.id}</span></span>
    <span class="small num" style="text-align:left"><span class="coin-ico"></span> ${fa(u.coins)}<br><span class="xp-ico"></span> ${fa(u.xp)}</span></button>`).join('');
}
function adminLogHTML() {
  if (!S.admin.log.length) return '<div class="empty">هنوز چیزی ارسال نشده.</div>';
  const sign = n => (n > 0 ? '+' : n < 0 ? '−' : '') + fa(Math.abs(n));
  return S.admin.log.map(l => `<div class="kv"><span>${esc(l.name || l.target_id)}</span><span class="num small">${sign(l.coins)} سکه، ${sign(l.xp)} امتیاز</span></div>`).join('');
}
function adminPage() {
  const chip = (c, x, t) => `<button class="chip" data-act="admin-preset" data-c="${c}" data-x="${x}">${t}</button>`;
  const canGrant = !!(S.me && S.me.is_parham); // coin/XP granting is Parham-only
  const grantCard = canGrant ? `<div class="card">
      <label class="small muted" for="adm-target">کاربر (آیدی عددی یا یوزرنیم)</label>
      <div class="row" style="margin:6px 0 14px"><input id="adm-target" class="input ltr" placeholder="123456789 یا @username" autocomplete="off" inputmode="text">
        <button class="btn" data-act="admin-self">خودم</button></div>
      <div class="row" style="gap:10px;margin-bottom:12px">
        <div class="grow"><label class="small muted" for="adm-coins">سکه</label><input id="adm-coins" class="input ltr" type="number" step="1" inputmode="numeric" placeholder="0" style="margin-top:6px"></div>
        <div class="grow"><label class="small muted" for="adm-xp">امتیاز (XP)</label><input id="adm-xp" class="input ltr" type="number" step="1" inputmode="numeric" placeholder="0" style="margin-top:6px"></div></div>
      <div class="row" style="gap:8px;margin-bottom:12px">
        <button class="chip grow" data-act="admin-mode" data-mode="add" aria-pressed="${S.admin.mode === 'add'}">➕ افزودن</button>
        <button class="chip grow" data-act="admin-mode" data-mode="sub" aria-pressed="${S.admin.mode === 'sub'}">➖ کم کردن</button></div>
      <div class="chips" style="margin-bottom:12px">${chip(100, 0, '۱۰۰ سکه')}${chip(500, 0, '۵۰۰ سکه')}${chip(0, 10, '۱۰ امتیاز')}${chip(0, 50, '۵۰ امتیاز')}${chip(0, 0, 'پاک کن')}</div>
      <div class="kv"><span>به کاربر پیام بده</span><button class="switch" role="switch" id="adm-notify" aria-checked="${S.admin.notify}" aria-label="اطلاع‌رسانی" data-act="admin-notify"></button></div>
      <p class="small muted" style="margin:6px 0 12px">با دکمه‌ی ➖ کم کردن انتخاب کن؛ لازم نیست منفی تایپ کنی. موجودی هیچ‌وقت زیر صفر نمی‌ره.</p>
      <button class="btn primary block" data-act="admin-send">${S.admin.mode === 'sub' ? '➖ کم کن' : '➕ ارسال'}</button>
    </div>` : '';
  const grantLog = canGrant ? `<div class="head"><h2>آخرین ارسال‌ها</h2></div><div class="card" id="adm-log">${adminLogHTML()}</div>` : '';
  return `<section>
    <div class="gbar" style="margin-top:4px"><button class="iconbtn" data-act="tab" data-id="profile" aria-label="بازگشت" style="transform:scaleX(-1)">${ICON.back}</button><h2 class="grow">پنل مالک</h2></div>
    ${grantCard}
    ${window.NOIRX && window.NOIRX.state ? window.NOIRX.adminHTML() : ''}
    <div class="head"><h2>کاربران</h2></div>
    <div class="card"><input id="adm-q" class="input" placeholder="جست‌وجوی اسم، یوزرنیم یا آیدی" autocomplete="off" style="margin-bottom:6px">
      <div id="adm-users">${adminUsersHTML()}</div></div>
    ${grantLog}
</section>`;
}
async function adminLoad(q = '') {
  try {
    const [users, log] = await Promise.all([api('/api/admin/users?q=' + encodeURIComponent(q)), api('/api/admin/log')]);
    S.admin.users = users; S.admin.log = log;
  } catch (e) { toast(e.message); return; }
  const u = $('#adm-users'), l = $('#adm-log');
  if (u) u.innerHTML = adminUsersHTML();
  if (l) l.innerHTML = adminLogHTML();
}
function adminConfirm() {
  const target = $('#adm-target').value.trim();
  const sgn = S.admin.mode === 'sub' ? -1 : 1;
  const coins = sgn * Math.abs(parseInt($('#adm-coins').value || '0', 10) || 0);
  const xp = sgn * Math.abs(parseInt($('#adm-xp').value || '0', 10) || 0);
  if (!target) return toast('اول کاربر مقصد رو بنویس یا از لیست انتخاب کن.');
  if (Number.isNaN(coins) || Number.isNaN(xp) || (!coins && !xp)) return toast('سکه یا امتیاز رو پر کن.');
  const parts = [coins && `${fa(Math.abs(coins))} سکه`, xp && `${fa(Math.abs(xp))} امتیاز`].filter(Boolean).join(' و ');
  const verb = coins < 0 || xp < 0 ? 'کم بشه از' : 'داده بشه به';
  sheet(`<h2 style="text-align:center">مطمئنی؟</h2><p style="text-align:center;margin:12px 0 18px">${parts} ${verb} <b class="ltr">${esc(target)}</b></p>
    <div class="row"><button class="btn grow" data-act="close-sheet">نه</button><button class="btn primary grow" data-act="admin-confirm" data-t="${esc(target)}" data-c="${coins}" data-x="${xp}">بله، بفرست</button></div>`);
}

/* ---------------------------------------------------------------- render */

function render() {
  const v = $('#view');
  const inGame = document.body.classList.contains('in-game');
  if (inGame) return;
  if (!S.me || !S.cfg) { v.innerHTML = '<section><div class="empty">در حال بارگذاری…</div></section>'; return; }
  const page = {home: homePage, arcade: arcadePage, music: musicPage, store: storePage, profile: profilePage, admin: adminPage}[S.page];
  const keep = window.scrollY;
  v.innerHTML = page();
  window.scrollTo(0, keep);
  $('#tabbar').innerHTML = `<div class="bar">${tabs.map(([k, t, i]) =>
    `<button data-act="tab" data-id="${k}" ${S.page === k || (S.page === 'admin' && k === 'profile') ? 'aria-current="page"' : ''}>${i}<span>${t}</span></button>`).join('')}</div>`;
}

function go(page) {
  S.page = page;
  window.scrollTo(0, 0);
  render();
  if (page === 'music' && !S.hub && !demo) api('/api/hub').then(h => { S.hub = h; if (S.page === 'music') render(); }).catch(e => { S.hub = {playlist: '', channel: '', links: []}; toast(e.message); render(); });
  if (page === 'arcade' && S.arcadeTab === 'ranks') loadBoard(S.board);
}

/* ---------------------------------------------------------------- sheet */

function sheet(html, onClose) {
  const r = $('#sheet-root');
  r.innerHTML = `<div class="scrim" data-act="close-sheet"></div><div class="sheet" role="dialog" aria-modal="true">${html}</div>`;
  r._onClose = onClose;
  requestAnimationFrame(() => requestAnimationFrame(() => r.classList.add('open')));
}
function closeSheet() {
  const r = $('#sheet-root');
  r.classList.remove('open');
  const cb = r._onClose; r._onClose = null;
  setTimeout(() => { if (!r.classList.contains('open')) r.innerHTML = ''; }, 300);
  if (cb) cb();
}

/* ---------------------------------------------------------------- game runtime */

function backButton(fn) {
  if (!tg || !tg.BackButton) return;
  try {
    if (S._back) tg.BackButton.offClick(S._back);
    S._back = fn;
    if (fn) { tg.BackButton.onClick(fn); tg.BackButton.show(); } else tg.BackButton.hide();
  } catch { /* old client */ }
}

function openGame(id) {
  const g = GAMES[id];
  if (!g) return;
  document.body.classList.add('in-game');
  S.game = g;
  if (S.diffs[id] === undefined) S.diffs[id] = g.defaultDiff || 0;
  window.scrollTo(0, 0);
  introView();
  backButton(closeGame);
  try { tg && tg.disableVerticalSwipes && tg.disableVerticalSwipes(); } catch { /* old client */ }
}

function closeGame() {
  endRun();
  document.body.classList.remove('in-game');
  closeSheet();
  S.game = null;
  backButton(null);
  go(S.from || 'arcade');
}

function gameBar(title) {
  return `<div class="gbar"><button class="iconbtn" data-act="close-game" aria-label="بازگشت" style="transform:scaleX(-1)">${ICON.back}</button>
    <h2 class="grow">${title}</h2></div>`;
}

function introView() {
  const g = S.game, id = g.id, b = S.me.best[id], cfg = S.cfg.games[id];
  const diff = g.diffs ? `<div class="small muted" style="margin:16px 0 8px">${g.diffLabel || 'سختی'}</div><div class="chips">${g.diffs.map((d, i) =>
    `<button class="chip" data-act="diff" data-i="${i}" aria-pressed="${S.diffs[id] === i}">${d}</button>`).join('')}</div>` : '';
  const targets = cfg ? `<div class="kv"><span>رکورد تو</span><b class="num">${b ? fa(b.best) : 'هنوز نداری'}</b></div>
    <div class="kv"><span>ستاره‌ها</span><span class="small muted num">${cfg.stars.map(s => fa(s)).join(' / ')} امتیاز</span></div>` : '';
  $('#view').innerHTML = `<section>${gameBar(g.name)}
    <div class="card" style="--c:${g.accent};border-color:color-mix(in srgb,${g.accent} 35%,var(--line))">
      <div class="row" style="gap:16px;margin-bottom:12px"><span style="width:64px;height:64px;color:${g.accent};flex:none">${g.icon}</span>
        <div><b style="font-size:17px">${g.name}</b><div class="small muted">${g.tag}</div></div></div>
      <p style="margin:0">${g.desc}</p>
      <ul class="small muted" style="margin:12px 0 0;padding-inline-start:18px">${g.rules.map(r => `<li>${r}</li>`).join('')}</ul>
      ${diff}
      <div style="margin-top:16px">${targets}</div>
    </div>
    <button class="btn primary block" style="margin-top:14px" data-act="start-game">شروع بازی</button></section>`;
}

const SVG_NS = 'http://www.w3.org/2000/svg';

async function startGame() {
  const g = S.game;
  let session = null;
  if (!demo) {
    try { session = (await api('/api/game/start', 'POST', {game_id: g.id})).session_id; }
    catch (e) { toast(e.message); return; }
  }
  endRun();
  $('#view').innerHTML = `<section>${gameBar(g.name)}<div class="hud" id="hud"></div><div class="stage" id="stage"></div><div class="hint" id="hint"></div></section>`;
  const run = S.run = {id: g.id, session, t0: performance.now(), done: false, cleanups: []};
  const stage = $('#stage');
  const gx = makeGx(run, stage);
  try { tg && tg.enableClosingConfirmation && tg.enableClosingConfirmation(); } catch { /* old client */ }
  try { g.mount(stage, gx); } catch (e) { console.error(e); toast('بازی بالا نیومد. دوباره امتحان کن.'); }
}

function endRun() {
  const run = S.run;
  if (!run) return;
  run.cleanups.splice(0).forEach(fn => { try { fn(); } catch { /* ignore */ } });
  S.run = null;
  try { tg && tg.disableClosingConfirmation && tg.disableClosingConfirmation(); } catch { /* old client */ }
}

function makeGx(run, stage) {
  const g = S.game;
  const gx = {
    stage, diff: S.diffs[g.id] || 0, best: (S.me.best[g.id] || {}).best || 0, fa, esc, rand, pick, clamp, haptic, sfx,
    hud(items) { const h = $('#hud'); if (h) h.innerHTML = items.map(([l, v]) => `<div><small>${l}</small><b class="num">${v}</b></div>`).join(''); },
    hint(t) { const h = $('#hint'); if (h) h.textContent = t || ''; },
    elapsed() { return (performance.now() - run.t0) / 1000; },
    on(fn) { run.cleanups.push(fn); },
    timeout(fn, ms) { const id = setTimeout(() => { if (S.run === run) fn(); }, ms); run.cleanups.push(() => clearTimeout(id)); return id; },
    interval(fn, ms) { const id = setInterval(() => { if (S.run === run) fn(); }, ms); run.cleanups.push(() => clearInterval(id)); return id; },
    listen(t, e, fn, o) { t.addEventListener(e, fn, o); run.cleanups.push(() => t.removeEventListener(e, fn, o)); },
    loop(fn) {
      let last = performance.now(), id, stopped = false;
      const f = t => { if (stopped) return; const dt = Math.min(.05, (t - last) / 1000); last = t; fn(dt, t); if (!stopped) id = requestAnimationFrame(f); };
      id = requestAnimationFrame(f);
      const stop = () => { stopped = true; cancelAnimationFrame(id); };
      run.cleanups.push(stop);
      return stop;
    },
    canvas(W, H) {
      const c = document.createElement('canvas');
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      c.width = W * dpr; c.height = H * dpr; c.style.aspectRatio = `${W} / ${H}`;
      const ctx = c.getContext('2d'); ctx.scale(dpr, dpr);
      stage.append(c);
      return {c, ctx, W, H, at(e) { const r = c.getBoundingClientRect(); return [(e.clientX - r.left) / r.width * W, (e.clientY - r.top) / r.height * H]; }};
    },
    swipe(el, cb, min = 22) {
      let sx, sy, id = null;
      const down = e => { id = e.pointerId; sx = e.clientX; sy = e.clientY; };
      const move = e => {
        if (e.pointerId !== id) return;
        const dx = e.clientX - sx, dy = e.clientY - sy;
        if (Math.max(Math.abs(dx), Math.abs(dy)) < min) return;
        cb(Math.abs(dx) > Math.abs(dy) ? (dx > 0 ? 'right' : 'left') : (dy > 0 ? 'down' : 'up'));
        sx = e.clientX; sy = e.clientY;
      };
      const up = e => { if (e.pointerId === id) id = null; };
      gx.listen(el, 'pointerdown', down); gx.listen(el, 'pointermove', move);
      gx.listen(el, 'pointerup', up); gx.listen(el, 'pointercancel', up);
    },
    finish(payload) { finishRun(run, payload); },
  };
  return gx;
}

async function finishRun(run, payload) {
  if (S.run !== run || run.done) return;
  run.done = true;
  const g = S.game;
  const before = S.me.level.index;
  payload.score = Math.max(0, Math.round(payload.score || 0));
  let res;
  try {
    if (demo) {
      const t = (S.cfg.games[g.id] || {stars: [1e9, 1e9, 1e9]}).stars;
      res = {accepted: true, score: payload.score, stars: t.filter(x => payload.score >= x).length, xp: 0, coins: 0, best: payload.score, new_best: false, demo: true};
    } else {
      res = await api('/api/game/finish', 'POST', {session_id: run.session, score: payload.score, detail: payload.detail || {}});
      setMe(res.profile);
    }
  } catch (e) { res = {error: e.message}; }
  // stop timers and loops, but keep the final frame on screen behind the sheet
  const cleanups = run.cleanups.splice(0);
  cleanups.forEach(fn => { try { fn(); } catch { /* ignore */ } });
  try { tg && tg.disableClosingConfirmation && tg.disableClosingConfirmation(); } catch { /* old client */ }
  haptic(res.stars >= 2 || payload.win ? 'success' : 'warning');
  sfx(payload.win === false ? 'lose' : 'win');
  setTimeout(() => showResult(g, payload, res, before), payload.delay === undefined ? 450 : payload.delay);
}

function showResult(g, payload, res, levelBefore) {
  let msg = '';
  if (res.error) msg = `<p class="small" style="color:var(--lose);text-align:center">نتیجه ثبت نشد: ${esc(res.error)}</p>`;
  else if (res.demo) msg = '<p class="small muted" style="text-align:center">حالت نمایشی: چیزی ذخیره نشد.</p>';
  else if (res.accepted === false) msg = '<p class="small" style="color:var(--lose);text-align:center">این نتیجه معتبر شناخته نشد، پس جایزه‌ای نداره.</p>';
  else if (res.capped) msg = '<p class="small muted" style="text-align:center">به سقف جایزه‌ی امروز رسیدی. امتیازت ثبت شد ولی جایزه‌ی بیشتری نمی‌گیری. فردا برگرد.</p>';
  const lvUp = S.me.level.index > levelBefore ? `<div class="card" style="text-align:center;margin:12px 0;border-color:var(--accent)"><b>سطح جدید: ${esc(S.me.level.title)}</b></div>` : '';
  const rewards = (res.xp || res.coins) ? `<div class="rewards"><span class="pill num"><span class="xp-ico"></span>+${fa(res.xp)} امتیاز</span><span class="pill num"><span class="coin-ico"></span>+${fa(res.coins)} سکه</span></div>` : '<div style="height:12px"></div>';
  const rank = res.rank ? `<div class="small muted" style="text-align:center">رتبه‌ی تو توی این بازی: <b class="num">${fa(res.rank)}</b></div>` : '';
  const head = payload.title || (res.error ? 'بازی تموم شد' : 'بازی تموم شد');
  sheet(`<h2 style="text-align:center">${esc(head)}</h2>${stars(res.stars || 0, true)}
    <div class="score-big num">${fa(payload.score)}</div>
    <div style="text-align:center;margin-top:4px" class="small muted">${res.new_best ? '<span class="tag-new">رکورد جدید</span>' : (res.best ? `رکورد تو ${fa(res.best)}` : '')}</div>
    ${payload.summary ? `<div class="small muted" style="text-align:center;margin-top:6px">${payload.summary}</div>` : ''}
    ${rewards}${lvUp}${rank}${msg}
    <div class="row" style="margin-top:16px"><button class="btn grow" data-act="close-game">بازی‌ها</button><button class="btn primary grow" data-act="again">دوباره</button></div>`);
}

/* ---------------------------------------------------------------- events */

document.addEventListener('click', async e => {
  const el = e.target.closest('[data-act]');
  if (!el) return;
  const a = el.dataset.act, d = el.dataset;
  haptic('select');
  if (a.startsWith('x-') && window.NOIRX && await window.NOIRX.handle(a, d, el)) return;
  if (a.startsWith('xg-') && window.NOIRG && await window.NOIRG.handle(a, d, el)) return;
  switch (a) {
    case 'tab': S.page = d.id; go(d.id); break;
    case 'seg': S.arcadeTab = d.v; render(); if (d.v === 'ranks') loadBoard(S.board); break;
    case 'board': S.board = d.id; render(); loadBoard(d.id); break;
    case 'open-game': S.from = S.page; openGame(d.id); break;
    case 'close-game': closeGame(); break;
    case 'close-sheet': closeSheet(); break;
    case 'diff': S.diffs[S.game.id] = +d.i; introView(); break;
    case 'start-game': startGame(); break;
    case 'again': closeSheet(); setTimeout(startGame, 120); break;
    case 'open-link': if (tg && /t\.me\//.test(d.url) && tg.openTelegramLink) tg.openTelegramLink(d.url); else if (tg && tg.openLink) tg.openLink(d.url); else window.open(d.url, '_blank', 'noopener'); break;
    case 'close-app': if (tg) tg.close(); break;
    case 'join-retry': await loadApp(true); break;
    case 'toggle': S[d.k] = !S[d.k]; save(d.k, S[d.k]); render(); if (d.k === 'sound' && S.sound) sfx('good'); break;
    case 'claim-daily': if (demo) return needLogin();
      { const r = await act(() => api('/api/daily/claim', 'POST'), r => `+${fa(r.reward.coins)} سکه و ${fa(r.reward.xp)} امتیاز گرفتی`); if (r) { setMe(r); haptic('success'); sfx('coin'); render(); } } break;
    case 'claim-quest': if (demo) return needLogin();
      { const r = await act(() => api('/api/quest/claim', 'POST', {quest_id: d.id}), r => `+${fa(r.reward.coins)} سکه و ${fa(r.reward.xp)} امتیاز گرفتی`); if (r) { setMe(r); haptic('success'); sfx('coin'); render(); } } break;
    case 'buy': if (demo) return needLogin();
      { const r = await act(() => api('/api/store/buy', 'POST', {item_id: d.id}), () => 'خریدی و فعال شد'); if (r) { setMe(r); sfx('coin'); render(); } } break;
    case 'equip': if (demo) return needLogin();
      { const r = await act(() => api('/api/store/equip', 'POST', {item_id: d.id, on: d.on === '1'})); if (r) { setMe(r); render(); } } break;
    case 'admin-open': S.page = 'admin'; go('admin'); adminLoad(); break;
    case 'admin-self': if ($('#adm-target')) $('#adm-target').value = String(S.me.user_id); break;
    case 'admin-pick': if ($('#adm-target')) { $('#adm-target').value = d.id; window.scrollTo({top: 0, behavior: 'smooth'}); } break;
    case 'admin-preset': $('#adm-coins').value = d.c === '0' ? '' : d.c; $('#adm-xp').value = d.x === '0' ? '' : d.x; break;
    case 'admin-mode': {
      const keep = {t: ($('#adm-target') || {}).value, c: ($('#adm-coins') || {}).value, x: ($('#adm-xp') || {}).value};
      S.admin.mode = d.mode === 'sub' ? 'sub' : 'add'; render();
      if ($('#adm-target')) $('#adm-target').value = keep.t || '';
      if ($('#adm-coins')) $('#adm-coins').value = keep.c || '';
      if ($('#adm-xp')) $('#adm-xp').value = keep.x || '';
      break; }
    case 'admin-notify': S.admin.notify = !S.admin.notify; el.setAttribute('aria-checked', S.admin.notify); break;
    case 'admin-send': adminConfirm(); break;
    case 'admin-confirm': {
      closeSheet();
      const r = await act(() => api('/api/admin/grant', 'POST', {target: d.t, coins: +d.c, xp: +d.x, notify: S.admin.notify}));
      if (r) {
        if (r.target.id === S.me.user_id) { setMe(r.profile); }
        const sign = n => (n > 0 ? '+' : n < 0 ? '−' : '') + fa(Math.abs(n));
        toast(`${r.target.name}: ${sign(r.applied.coins)} سکه و ${sign(r.applied.xp)} امتیاز` + (S.admin.notify && r.target.id !== S.me.user_id && !r.notified ? ' (پیام نرسید)' : ''));
        haptic('success'); sfx('coin'); adminLoad($('#adm-q') ? $('#adm-q').value : '');
      }
    } break;
    case 'avatar': { const r = await act(() => api('/api/profile', 'POST', {display_name: S.me.display_name, avatar_id: +d.i})); if (r) { setMe(r); render(); } } break;
    case 'save-name': { const v = $('#name-in').value; const r = await act(() => api('/api/profile', 'POST', {display_name: v, avatar_id: S.me.avatar_id}), () => 'اسمت ذخیره شد'); if (r) { setMe(r); render(); } } break;
  }
});

let admTimer;
document.addEventListener('input', e => {
  if (e.target.id === 'adm-q') { clearTimeout(admTimer); admTimer = setTimeout(() => adminLoad(e.target.value), 300); }
  if (e.target.dataset && e.target.dataset.xinput && window.NOIRX) window.NOIRX.handle(e.target.dataset.xinput, e.target.dataset, e.target);
  if (e.target.dataset && e.target.dataset.ginput && window.NOIRG) window.NOIRG.handle(e.target.dataset.ginput, e.target.dataset, e.target);
});
document.addEventListener('change', e => {
  if (e.target.dataset && e.target.dataset.xchange && window.NOIRX) window.NOIRX.handle(e.target.dataset.xchange, e.target.dataset, e.target);
  if (e.target.dataset && e.target.dataset.gchange && window.NOIRG) window.NOIRG.handle(e.target.dataset.gchange, e.target.dataset, e.target);
});

document.addEventListener('keydown', e => { if (e.key === 'Escape' && $('#sheet-root').classList.contains('open')) closeSheet(); });

/* ---------------------------------------------------------------- public */

function registerGame(def) { GAMES[def.id] = def; }
function css(id, text) {
  if (document.getElementById('css-' + id)) return;
  const el = document.createElement('style'); el.id = 'css-' + id; el.textContent = text; document.head.append(el);
}

/* Forced channel membership (عضویت اجباری): server answers 403
   code=join_required with the missing channels; show a join screen
   instead of the app until membership verifies. */
function showJoinScreen(e) {
  const chans = (e && e.channels && e.channels.length) ? e.channels : [];
  const btns = chans.filter(c => c.url).map(c =>
    `<button class="btn primary block" style="margin-top:10px" data-act="open-link" data-url="${esc(c.url)}">📢 عضویت در ${esc(c.username ? '@' + c.username : 'کانال')}</button>`).join('');
  $('#tabbar').innerHTML = '';
  $('#view').innerHTML = `<section><div class="empty" style="font-size:17px;line-height:2">📢<br><b>عضویت در کانال اجباریه</b><br><span class="small muted">برای استفاده از مینی‌اپ اول باید عضو کانال بشی.<br>بعد از عضویت، دکمه‌ی زیر رو بزن.</span>${btns}<button class="btn block" style="margin-top:14px" data-act="join-retry">✅ عضو شدم، دوباره چک کن</button></div></section>`;
}

async function loadApp(fresh) {
  render();
  try { S.cfg = await api('/api/config'); }
  catch (e) { $('#view').innerHTML = `<section><div class="empty">${esc(e.message)}</div></section>`; return; }
  if (demo) setMe(guestMe());
  else {
    try { setMe(await api('/api/me' + (fresh ? '?fresh=1' : ''))); }
    catch (e) {
      if (e.code === 'join_required') { showJoinScreen(e); return; }
      $('#view').innerHTML = e.status === 503
        ? `<section><div class="empty" style="font-size:17px;line-height:2">🔧<br><b>مینی‌اپ در حال تعمیراته</b><br><span class="small muted">کمی بعد دوباره سر بزن.</span></div></section>`
        : `<section><div class="empty">${esc(e.message)}</div></section>`;
      return;
    }
  }
  if (!demo && window.NOIRX) {
    try { await window.NOIRX.load(fresh); }
    catch (e) {
      if (e && e.code === 'join_required') { showJoinScreen(e); return; }
      console.warn('NOIRX load', e);
    }
  }
  render();
}

async function boot() {
  if (tg) {
    try { tg.ready(); tg.expand(); tg.onEvent && tg.onEvent('viewportChanged', () => tg.expand()); tg.setHeaderColor('#07060c'); tg.setBackgroundColor('#07060c'); tg.setBottomBarColor && tg.setBottomBarColor('#07060c'); } catch { /* old client */ }
  }
  /* Re-extract launch data at boot; retry briefly in case the client
     injected the hash late. Only then fall back to guest mode. */
  for (let i = 0; i < 6 && !initData; i++) {
    initData = extractInitData();
    if (!initData) await new Promise(r => setTimeout(r, 250));
  }
  initData = extractInitData();
  demo = !initData;
  await loadApp(false);
}

window.NOIR = {registerGame, css, boot, fa, esc, clamp, rand, pick, S, api, toast, render, go, setMe, avatarSVG, avatar, haptic, sfx, sheet, closeSheet, demo: () => demo, act, needLogin};
})();
