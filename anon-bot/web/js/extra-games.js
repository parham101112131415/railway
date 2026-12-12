/* NOIR board games: حکم / منچ / مار و پله / تخته‌نرد + offline quick games.
   Adapted from ~/workspace/noir-shop-test/shop-test.html (games section).
   Local vs-bot engines are the test-file engines; online rooms talk to
   /api/x/room/* and render through the SAME normalized-state renderers.
   Shell contract: window.NOIR {fa,esc,clamp,rand,pick,S, api,toast,render,go,
   setMe,haptic,sfx, demo:()=>bool}. All clicks use data-act="xg-*" and are
   routed by the shell to NOIRG.handle(act, dataset, el). */
(() => {
'use strict';

/* ------------------------------------------------------------ shell access */
const noir = () => window.NOIR || {};
const nf = new Intl.NumberFormat('fa-IR');
const fa = n => (noir().fa || (x => nf.format(Math.round(Number(x) || 0))))(n);
const esc = s => (noir().esc || (x => String(x ?? '').replace(/[&<>"']/g,
  c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]))))(s);
const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
const rand = n => Math.floor(Math.random() * n);
const pick = a => a[rand(a.length)];
const toast = m => { if (noir().toast) noir().toast(m); };
const haptic = k => { try { noir().haptic && noir().haptic(k || 'light'); } catch { /* noop */ } };
const sfx = n => { try { noir().sfx && noir().sfx(n); } catch { /* noop */ } };
const isDemo = () => { const d = noir().demo; return typeof d === 'function' ? !!d() : !noir().api; };
const api = (path, method, body) => {
  if (!noir().api) return Promise.reject(new Error('ارتباط با سرور برقرار نیست.'));
  return noir().api(path, method || 'GET', body);
};
const me = () => (noir().S && noir().S.me) || null;
const myName = () => (me() && me().display_name) || 'تو';
const $ = (s, r) => (r || document).querySelector(s);
const reducedMotion = () => { try { return matchMedia('(prefers-reduced-motion: reduce)').matches; } catch { return false; } };

/* ------------------------------------------------------------ constants */
const PCOLORS = ['#e11d48', '#16a34a', '#eab308', '#2563eb', '#a855f7', '#06b6d4'];
const BOARD_GAMES = [
  {id: 'hokm', emo: '🃏', name: 'حکم', counts: [2, 4], def: 4,
   desc: 'حاکم حکم رو انتخاب می‌کنه؛ دونفره برداشتنی، چهارنفره تیمی. اولین تیم به ۷ دست، دور رو می‌بره.'},
  {id: 'mench', emo: '🎲', name: 'منچ', counts: [2, 3, 4], def: 4,
   desc: 'با شش مهره رو بیار تو، حریف رو بزن و هر چهار مهره رو به خونه برسون.'},
  {id: 'snakes', emo: '🐍', name: 'مار و پله', counts: [2, 3, 4, 5, 6], def: 4,
   desc: 'نردبون بالا می‌برتت، مار پایین می‌کشتت. دقیق روی ۱۰۰ بشین تا ببری.'},
  {id: 'backgammon', emo: '♟️', name: 'تخته‌نرد', counts: [2], def: 2,
   desc: 'تاس شروع، زدن مهره‌ی حریف و بیرون بردن هر ۱۵ مهره.'},
];
const OFF_GAMES = [
  ['memory', '🧠', 'حافظه'], ['reaction', '⚡', 'واکنش سریع'], ['guess', '🔢', 'حدس عدد'],
  ['rps', '✊', 'سنگ‌کاغذ‌قیچی'], ['snake', '🐍', 'مار ساده'], ['dice', '🎲', 'تاس شانس'],
];
const gameDef = id => BOARD_GAMES.find(g => g.id === id);
const SUITS = ['♠', '♥', '♦', '♣'];
const RANKS = ['2', '3', '4', '5', '6', '7', '8', '9', '10', 'J', 'Q', 'K', 'A'];

/* Card tuple [suit, rank] normalization. Server may send symbols or names;
   we always echo the ORIGINAL tuple back on play. */
const SUIT_MAP = {'♠': '♠', '♥': '♥', '♦': '♦', '♣': '♣',
  s: '♠', h: '♥', d: '♦', c: '♣', spade: '♠', spades: '♠', heart: '♥', hearts: '♥',
  diamond: '♦', diamonds: '♦', club: '♣', clubs: '♣',
  'پیک': '♠', 'دل': '♥', 'خشت': '♦', 'گیشنیز': '♣', 'خاج': '♣'};
const normSuit = s => SUIT_MAP[String(s ?? '').trim().toLowerCase()] || SUIT_MAP[String(s ?? '').trim()] || '♠';
const normRank = r => {
  const s = String(r ?? '').trim().toUpperCase();
  if (RANKS.includes(s)) return s;
  const n = Number(s);
  if (n >= 11 && n <= 14) return RANKS[n - 2];
  return {JACK: 'J', QUEEN: 'Q', KING: 'K', ACE: 'A', T: '10'}[s] || s || '2';
};
const normCard = c => Array.isArray(c) ? [normSuit(c[0]), normRank(c[1])]
  : [normSuit(c && (c.s ?? c.suit)), normRank(c && (c.r ?? c.rank))];
const cardKey = c => { const [s, r] = normCard(c); return s + r; };
const cardVal = c => RANKS.indexOf(normCard(c)[1]);

/* ------------------------------------------------------------ module state */
let cur = null;      /* {kind:'local'|'online'|'offline', game, count, mode,
                        players:[{seat,name,kind,me}], mySeat, G, room, ...} */
let gen = 0;         /* generation guard: restart/back cancels every timer */
let pollTimer = null;
let intervals = [];
let busy = false;    /* an online action is in flight */
let deepLinkTried = '';

function later(fn, ms) {
  const g = gen;
  return setTimeout(() => { if (g === gen) fn(); }, ms);
}
function every(fn, ms) {
  const g = gen;
  const id = setInterval(() => { if (g === gen) fn(); }, ms);
  intervals.push(id);
  return id;
}
function stopTimers() {
  gen++;
  intervals.forEach(clearInterval); intervals = [];
  if (pollTimer) { clearInterval(pollTimer); pollTimer = null; }
}
const playerName = seat => (cur && cur.players[seat] && cur.players[seat].name) || ('بازیکن ' + fa(seat + 1));
const initial = name => {
  const s = String(name || '?').trim();
  return esc(s ? [...s][0] : '?');
};

/* ------------------------------------------------------------ small pieces */
function dieHTML(n, cls) {
  const P = {1: [4], 2: [0, 8], 3: [0, 4, 8], 4: [0, 2, 6, 8], 5: [0, 2, 4, 6, 8], 6: [0, 2, 3, 5, 6, 8]}[n] || [];
  return `<span class="xg-die ${cls || ''}" aria-label="تاس ${fa(n)}">${Array.from({length: 9},
    (_, i) => `<i class="${P.includes(i) ? 'on' : ''}"></i>`).join('')}</span>`;
}
function tumbleDice(finalVal, red, idx) {
  const els = document.querySelectorAll('#xg-stage .xg-die');
  const el = els[idx || 0];
  if (!el || reducedMotion()) return;
  el.classList.remove('tumbling'); void el.offsetWidth; el.classList.add('tumbling');
  let n = 0;
  const iv = setInterval(() => {
    n++;
    const tmp = document.createElement('span');
    tmp.innerHTML = dieHTML(1 + rand(6), red ? 'red' : '');
    if (tmp.firstChild) el.innerHTML = tmp.firstChild.innerHTML;
    if (n >= 8) {
      clearInterval(iv);
      const t2 = document.createElement('span');
      t2.innerHTML = dieHTML(finalVal, red ? 'red' : '');
      if (t2.firstChild) el.innerHTML = t2.firstChild.innerHTML;
      el.className = 'xg-die ' + (red ? 'red' : '');
    }
  }, 75);
  intervals.push(iv);
}
function confetti() {
  if (reducedMotion()) return;
  try {
    const cols = ['#ffb648', '#9b6cff', '#3fe0b5', '#ff6b9d', '#3fe0ff', '#fff'];
    for (let i = 0; i < 46; i++) {
      const s = document.createElement('span');
      s.className = 'xg-confetti';
      s.style.left = Math.random() * 100 + 'vw';
      s.style.background = cols[i % cols.length];
      s.style.animationDuration = (1.6 + Math.random() * 1.6) + 's';
      s.style.animationDelay = (Math.random() * .5) + 's';
      document.body.appendChild(s);
      setTimeout(() => s.remove(), 3800);
    }
  } catch { /* noop */ }
}
function cardHTML(c, attrs, tag) {
  const [s, r] = normCard(c);
  const red = s === '♥' || s === '♦';
  const cls = (attrs && attrs.match(/class="([^"]*)"/) || [])[1] || '';
  attrs = (attrs || '').replace(/class="[^"]*"/, '');
  const t = tag || 'div';
  return `<${t} class="xg-playcard ${red ? 'red' : ''} ${cls}" ${attrs}>` +
    `<span class="xg-tl">${r}<br>${s}</span><span class="xg-mid">${s}</span>` +
    `<span class="xg-br">${r}<br>${s}</span></${t}>`;
}
/* player chips everywhere: color + avatar initial + name (+extra), turn glows */
function chipsHTML(players, turn, extra) {
  return '<div class="xg-chipsrow">' + players.map((p, i) =>
    `<span class="xg-pchip ${turn === i ? 'turn' : ''} ${p.me ? 'me' : ''}">` +
    `<span class="xg-pava" style="background:${PCOLORS[i % 6]}">${p.kind === 'waiting' ? '⏳' : initial(p.name)}</span>` +
    `<span class="xg-pname">${esc(p.name)}</span>${extra ? extra(i) : ''}</span>`).join('') + '</div>';
}
const BACK_SVG = '<svg viewBox="0 0 24 24"><path d="M9 5l7 7-7 7"/></svg>';
function setView(title, bodyHTML, opts) {
  opts = opts || {};
  const v = $('#view');
  if (!v) return;
  const keep = window.scrollY;
  document.body.classList.add('in-game');
  v.innerHTML = `<section class="xg-wrap">
    <div class="xg-gbar">
      <button class="xg-iconbtn" data-act="xg-back" aria-label="بازگشت" style="transform:scaleX(-1)">${BACK_SVG}</button>
      <h2 class="xg-grow">${esc(title)}</h2>
      ${opts.noRestart ? '' : `<button class="xg-btn" data-act="xg-restart" style="min-height:38px;padding:6px 14px">🔄 ${opts.restartLabel || 'شروع دوباره'}</button>`}
    </div>
    <div id="xg-stage">${bodyHTML}</div>
  </section>`;
  window.scrollTo(0, opts.top ? 0 : keep);
}
/* FLIP: capture pawn positions before a re-render, hop them to the new cell */
function pawnPos() {
  const m = {};
  document.querySelectorAll('#xg-stage [data-pawn]').forEach(e => { m[e.dataset.pawn] = [e.style.left, e.style.top]; });
  return m;
}
function flipPawns(prev) {
  if (!prev || reducedMotion()) return;
  document.querySelectorAll('#xg-stage [data-pawn]').forEach(e => {
    const p = prev[e.dataset.pawn];
    if (!p || (p[0] === e.style.left && p[1] === e.style.top)) return;
    const nl = e.style.left, nt = e.style.top;
    e.style.transition = 'none'; e.style.left = p[0]; e.style.top = p[1];
    void e.offsetWidth; e.style.transition = '';
    e.classList.add('hop');
    requestAnimationFrame(() => { e.style.left = nl; e.style.top = nt; });
    setTimeout(() => e.classList.remove('hop'), 420);
  });
}

/* ------------------------------------------------------------ arcade lobby */
function arcadeHTML() {
  const cards = BOARD_GAMES.map(g => `<div class="xg-card xg-gamecard">
    <div class="xg-row xg-sb"><b>${g.emo} ${g.name}</b><span class="xg-badge">بازی تخته‌ای</span></div>
    <p class="xg-small xg-muted" style="margin:6px 0 0">${g.desc}</p>
    <div class="xg-row" style="margin-top:10px">
      <select class="xg-sel xg-grow" id="xg-count-${g.id}" aria-label="تعداد بازیکن ${g.name}">
        ${g.counts.map(c => `<option value="${c}" ${c === g.def ? 'selected' : ''}>${fa(c)} بازیکن</option>`).join('')}
      </select>
      <select class="xg-sel xg-grow" id="xg-mode-${g.id}" aria-label="حریف ${g.name}">
        <option value="bot">🤖 با ربات</option>
        <option value="humans">👥 با آدم واقعی</option>
        <option value="mixed">👥🤖 ترکیبی (دوست + ربات)</option>
      </select>
    </div>
    <div class="xg-row" style="margin-top:10px">
      <button class="xg-btn primary xg-grow" data-act="xg-create" data-id="${g.id}">ساخت اتاق</button>
    </div>
  </div>`).join('');
  const off = OFF_GAMES.map(([id, emo, name]) => `<div class="xg-card xg-gamecard">
    <b>${emo} ${name}</b><p class="xg-small xg-muted" style="margin:4px 0 10px">بازی آفلاین (تک‌نفره)</p>
    <button class="xg-btn primary block" data-act="xg-off" data-id="${id}">بازی کن</button>
  </div>`).join('');
  return `<div class="xg-wrap">
    <div class="xg-head"><h2>🎮 بازی‌های تخته‌ای</h2><span class="xg-small xg-muted">حکم، منچ، مار و پله، تخته‌نرد</span></div>
    <div class="xg-card xg-gamecard">
      <b>🏠 ورود با کد اتاق</b>
      <div class="xg-row" style="margin-top:10px">
        <input class="xg-input xg-grow" id="xg-join-code" placeholder="کد اتاق رو وارد کن" autocomplete="off"
          autocapitalize="characters" style="direction:ltr;text-align:center;letter-spacing:2px">
        <button class="xg-btn primary" data-act="xg-join">ورود به اتاق</button>
      </div>
      <p class="xg-small xg-muted" style="margin:8px 0 0">با ربات همین‌جا بازی می‌کنی؛ آدم واقعی و ترکیبی اتاق آنلاین می‌سازه و لینک دعوت می‌گیری.</p>
    </div>
    ${cards}
    <div class="xg-head"><h2>🕹️ بازی‌های سریع آفلاین</h2></div>
    <div class="xg-gamegrid">${off}</div>
  </div>`;
}

/* ============================================================ renderers
   Normalized state = the server game_state shape. Local engines build the
   same shape (plus optional msg/lastWinner/dealAnim/nextHakem extras), so
   local and online share every renderer below.
   ctx = {players, mySeat, turn, online, log:[], collect, newTrick:Set} */

function logHTML(ctx) {
  const log = (ctx.log || []).filter(Boolean).slice(-4);
  return log.length ? `<div class="xg-log">${log.map(l => esc(l)).join('<br>')}</div>` : '';
}
function turnMsg(ctx, mine, theirs) {
  return ctx.turn === ctx.mySeat ? mine : theirs + ' ' + playerName(ctx.turn);
}

/* ------------------------------------------------------------ حکم */
function renderHokm(st, ctx) {
  const n = ctx.players.length;
  const my = ctx.mySeat;
  const rel = seat => (seat - my + n) % n;             /* 0 bottom,1 left,2 top,3 right */
  const seatAtRel = r => (my + r) % n;
  const tricks = st.tricks || [0, 0];
  const score = st.score || [0, 0];
  const counts = st.counts || ctx.players.map(() => 0);
  const piles = st.piles || ctx.players.map(() => 0);
  const teamLbl = n === 4
    ? `تیم تو ${fa(tricks[my % 2])} — تیم حریف ${fa(tricks[1 - (my % 2)])}`
    : `${esc(playerName(0))} ${fa(tricks[0])} — ${esc(playerName(1))} ${fa(tricks[1])}`;
  const trump = st.trump ? normSuit(st.trump) : null;
  let html = chipsHTML(ctx.players, ctx.turn,
    i => ` <span class="xg-small">🂠${fa(piles[i] || 0)}</span>`);
  html += `<p class="xg-small" style="line-height:1.9;text-align:center;margin:0">
    دست‌های این دور: <b>${teamLbl}</b>
    ${trump ? `• حکم <span class="xg-trumpbadge" style="color:${trump === '♥' || trump === '♦' ? '#b91c1c' : '#17171c'}">${trump}</span>` : ''}
    • حاکم: ${esc(playerName(st.hakem))}<br>
    امتیاز بازی: ${fa(score[0])} — ${fa(score[1])} (تا ۷) • دور ${fa(st.hand_no || 1)}</p>`;

  const seatHTML = seat => {
    const p = ctx.players[seat];
    return `<div class="xg-seat ${ctx.turn === seat && st.phase === 'play' ? 'turn' : ''} ${st.lastWinner === seat ? 'win' : ''}">
      <span class="xg-ava" style="background:${PCOLORS[seat % 6]}">${initial(p.name)}</span><br>
      <span class="xg-slabel">${esc(p.name)}${st.hakem === seat ? ' 👑' : ''}${st.lastWinner === seat ? ' 🏆' : ''}</span>
      ${seat !== my ? `<div class="xg-backs">${'<span class="xg-cardback"></span>'.repeat(Math.min(4, counts[seat] || 0))} <small>×${fa(counts[seat] || 0)}</small></div>` : ''}
      ${piles[seat] > 0 ? `<div><span class="xg-pile"><span class="xg-pileback" style="--th:${Math.min(piles[seat], 7)}"></span>×${fa(piles[seat])} دست جمع‌شده</span></div>` : ''}
    </div>`;
  };
  const legalKeys = new Set((st.legal || []).map(cardKey));
  const myTurn = ctx.turn === my;
  const handFan = (cards, clickable) => `<div class="xg-handfan ${st.dealAnim ? 'deal' : ''}">${(cards || []).map((c, i) => {
    const legal = clickable && myTurn && legalKeys.has(cardKey(c));
    const [s, r] = normCard(c);
    return clickable
      ? cardHTML(c, `data-act="xg-card" data-suit="${s}" data-rank="${r}" class="${legal ? 'legal' : ''}" ${st.dealAnim ? `style="animation-delay:${i * 45}ms"` : ''} ${legal ? '' : 'disabled'}`, 'button')
      : cardHTML(c, st.dealAnim ? `style="animation-delay:${i * 45}ms"` : '');
  }).join('')}</div>`;

  if (st.phase === 'trump') {
    const iAmHakem = st.hakem === my;
    html += `<div class="xg-felt">${seatHTML(seatAtRel(n === 4 ? 2 : 1))}
      <p class="xg-small" style="text-align:center;color:#fff">${st.msg ? esc(st.msg) + '<br>' : ''}${
        iAmHakem ? 'حکم رو انتخاب کن:' : esc(playerName(st.hakem)) + ' داره حکم رو انتخاب می‌کنه…'}</p>
      ${handFan(st.hand, false)}
      ${iAmHakem ? `<div class="xg-row" style="justify-content:center">${SUITS.map(su =>
        `<button class="xg-suitbtn ${su === '♥' || su === '♦' ? 'red' : ''}" data-act="xg-trump" data-suit="${su}" aria-label="حکم ${su}">${su}</button>`).join('')}</div>` : ''}
      ${seatHTML(my)}</div>`;
    return html + logHTML(ctx);
  }

  if (st.phase === 'draw') {
    const mine = myTurn;
    const shown = st.draw_shown;
    html += `<div class="xg-felt">${seatHTML(seatAtRel(1))}
      <p class="xg-small" style="text-align:center;color:#fff">${st.msg ? esc(st.msg) + '<br>' : ''}
      کارت روی دسته — ${mine ? 'بردار یا بسوزون' : 'نوبت حریفه…'}</p>
      <div style="display:flex;justify-content:center;gap:10px;align-items:center">
        ${mine && shown ? cardHTML(shown, '') : '<span class="xg-cardback big"></span>'}
        <span class="xg-cardback big" style="opacity:.75"></span>
      </div>
      ${mine ? `<div class="xg-row" style="justify-content:center;margin-top:10px">
        <button class="xg-btn primary" data-act="xg-draw" data-take="1">✋ بردارش</button>
        <button class="xg-btn" data-act="xg-draw" data-take="0">🔥 بسوزونش</button></div>` : ''}
      ${seatHTML(my)}
      ${handFan(st.hand, false)}
    </div>
    <p class="xg-small xg-muted" style="text-align:center">برداری: کارت بعدی ندیده می‌سوزه • بسوزونی: کارت بعدی رو حتماً برمی‌داری</p>`;
    return html + logHTML(ctx);
  }

  /* play / handEnd / done: center trick (or the collecting last trick) */
  const collect = ctx.collect && !(st.trick || []).length ? ctx.collect : null;
  const trickCards = collect ? collect.cards : (st.trick || []);
  const off = {0: 'translate(-50%,12%)', 1: n === 4 ? 'translate(calc(-50% - 62px),-50%)' : 'translate(-50%,-112%)',
    2: 'translate(-50%,-112%)', 3: 'translate(calc(-50% + 62px),-50%)'};
  const lx = n === 4 ? [-88, -30, 30, 88] : [-30, 30];
  const winSeat = collect ? collect.winner : st.lastWinner;
  const trick = trickCards.map((x, i) => {
    const r = rel(x.seat);
    const isNew = ctx.newTrick && ctx.newTrick.has(x.seat + ':' + cardKey(x.card));
    return `<div class="xg-trickcard pos${r} ${winSeat === x.seat ? 'win' : ''} ${isNew ? 'new' : ''}"
      style="--tx:${off[r]} rotate(${(x.seat * 7) % 13 - 6}deg);--lx:${lx[i] || 0}px">
      <span class="xg-tricktag" style="background:${PCOLORS[x.seat % 6]}">${winSeat === x.seat ? '🏆 ' : ''}${esc(playerName(x.seat))}</span>
      ${cardHTML(x.card, '')}</div>`;
  }).join('');
  html += `<div class="xg-felt">
    ${seatHTML(seatAtRel(n === 4 ? 2 : 1))}
    <div class="xg-row" style="align-items:center;flex-wrap:nowrap">
      ${n === 4 ? `<div style="width:74px;flex:none">${seatHTML(seatAtRel(1))}</div>` : ''}
      <div class="xg-trickzone" id="xg-trickzone">${trick ||
        '<div style="position:absolute;inset:0;display:grid;place-items:center;color:#ffffff88;font-size:26px">🃏</div>'}</div>
      ${n === 4 ? `<div style="width:74px;flex:none">${seatHTML(seatAtRel(3))}</div>` : ''}
    </div>
    ${seatHTML(my)}
    ${handFan(st.hand, st.phase === 'play')}
  </div>
  <p class="xg-msg">${st.msg ? esc(st.msg) + ' ' : ''}${
    st.phase === 'play' && trickCards.length < n
      ? (myTurn ? 'نوبت توئه' : 'نوبت ' + esc(playerName(ctx.turn)) + '…') : ''}</p>
  ${st.phase === 'handEnd' ? `<div class="xg-row" style="justify-content:center">
    <button class="xg-btn primary" data-act="xg-next-hand">▶️ دور بعد (حاکم: ${esc(playerName(st.nextHakem))})</button></div>` : ''}
  ${logHTML(ctx)}`;
  return html;
}

/* ------------------------------------------------------------ منچ */
const MENCH_START = [0, 13, 26, 39], MENCH_SAFE = [0, 8, 13, 21, 26, 34, 39, 47];
const LUDO_PATH = [[6,1],[6,2],[6,3],[6,4],[6,5],[5,6],[4,6],[3,6],[2,6],[1,6],[0,6],[0,7],[0,8],[1,8],[2,8],[3,8],[4,8],[5,8],[6,9],[6,10],[6,11],[6,12],[6,13],[6,14],[7,14],[8,14],[8,13],[8,12],[8,11],[8,10],[8,9],[9,8],[10,8],[11,8],[12,8],[13,8],[14,8],[14,7],[14,6],[13,6],[12,6],[11,6],[10,6],[9,6],[8,5],[8,4],[8,3],[8,2],[8,1],[8,0],[7,0],[6,0]];
const LUDO_HOME = [[[7,1],[7,2],[7,3],[7,4],[7,5]],[[1,7],[2,7],[3,7],[4,7],[5,7]],[[7,13],[7,12],[7,11],[7,10],[7,9]],[[13,7],[12,7],[11,7],[10,7],[9,7]]];
const LUDO_BASE = [[0,0],[0,60],[60,60],[60,0]]; /* [top%,left%] red TL, green TR, yellow BR, blue BL */
const menchAbs = (p, rel) => (rel >= 0 && rel <= 50) ? (MENCH_START[p] + rel) % 52 : -1;
/* progress: -1 base, 0..50 track, 51..56 home column, 57 finished */
function menchXY(p, rel, ti) {
  const C = 100 / 15, ctr = ([r, c]) => [(c + .5) * C, (r + .5) * C];
  if (rel === -1) {
    const [top, left] = LUDO_BASE[p];
    return [left + 12.8 + (ti % 2) * 14.4, top + 12.8 + Math.floor(ti / 2) * 14.4];
  }
  if (rel >= 56) { /* last home cell / finished: center triangle of the seat */
    const base = [[43.5, 50], [50, 43.5], [56.5, 50], [50, 56.5]][p];
    const d = rel >= 57 ? 1 : 2.6;
    return [base[0] + ((ti % 2) * 3.4 - 1.7) * d / 1.7 * .6, base[1] + (Math.floor(ti / 2) * 3.4 - 1.7) * d / 1.7 * .6];
  }
  if (rel >= 51) return ctr(LUDO_HOME[p][rel - 51]);
  return ctr(LUDO_PATH[menchAbs(p, rel)]);
}
function renderMench(st, ctx) {
  const C = 100 / 15;
  let cells = '';
  LUDO_PATH.forEach(([r, c], abs) => {
    const startP = MENCH_START.indexOf(abs);
    const bg = startP >= 0 ? PCOLORS[startP] : '#fff';
    const mark = MENCH_SAFE.includes(abs) && startP < 0 ? '★' : startP >= 0 ? '➜' : '';
    cells += `<div class="xg-lcell" style="left:${c * C}%;top:${r * C}%;background:${bg};color:${startP >= 0 ? '#fff' : '#b6a23a'}">${mark}</div>`;
  });
  LUDO_HOME.forEach((col, p) => col.forEach(([r, c]) => {
    cells += `<div class="xg-lcell" style="left:${c * C}%;top:${r * C}%;background:${PCOLORS[p]}"></div>`;
  }));
  [[7,0,0,'➜'],[0,7,1,'⬇'],[7,14,2,'⬅'],[14,7,3,'⬆']].forEach(([r, c, p, a]) => {
    cells += `<div class="xg-lcell" style="left:${c * C}%;top:${r * C}%;color:${PCOLORS[p]};font-size:13px">${a}</div>`;
  });
  const bases = LUDO_BASE.map(([top, left], p) =>
    `<div class="xg-lbase" style="left:${left}%;top:${top}%;background:${PCOLORS[p]}">
      <div class="xg-inner">${'<div class="xg-lhole"></div>'.repeat(4)}</div></div>`).join('');
  const center = `<svg class="xg-lcenter" viewBox="0 0 100 100" preserveAspectRatio="none">
    <polygon points="0,0 50,50 0,100" fill="${PCOLORS[0]}" stroke="#1f2430"/>
    <polygon points="0,0 100,0 50,50" fill="${PCOLORS[1]}" stroke="#1f2430"/>
    <polygon points="100,0 100,100 50,50" fill="${PCOLORS[2]}" stroke="#1f2430"/>
    <polygon points="0,100 100,100 50,50" fill="${PCOLORS[3]}" stroke="#1f2430"/></svg>`;
  const movable = new Set(st.movable || []);
  const groups = {};
  (st.pawns || []).forEach((ts, p) => ts.forEach((rel, ti) => {
    const [x, y] = menchXY(p, rel, ti);
    const k = rel === -1 || rel >= 56 ? `s${p}-${ti}` : `${x.toFixed(1)},${y.toFixed(1)}`;
    (groups[k] = groups[k] || []).push({p, ti, rel, x, y});
  }));
  let pawns = '';
  Object.values(groups).forEach(g => g.forEach((tk, idx) => {
    const can = ctx.turn === ctx.mySeat && tk.p === ctx.mySeat && movable.has(tk.ti);
    const ox = g.length > 1 ? (idx % 2) * 2.6 - 1.3 : 0;
    const oy = g.length > 1 ? Math.floor(idx / 2) * 2.6 - 1.3 : 0;
    pawns += `<button class="xg-lpawn ${can ? 'can' : ''}" data-act="xg-pawn" data-pawn-idx="${tk.ti}"
      data-pawn="${tk.p}-${tk.ti}" ${can ? '' : 'disabled'}
      style="left:${tk.x + ox}%;top:${tk.y + oy}%;background:radial-gradient(circle at 35% 28%,#ffffffcc,${PCOLORS[tk.p]} 45%,${PCOLORS[tk.p]});${tk.rel >= 57 ? 'opacity:.75' : ''}">${fa(tk.ti + 1)}</button>`;
  }));
  const myTurn = ctx.turn === ctx.mySeat;
  return chipsHTML(ctx.players, ctx.turn,
      i => ` <span class="xg-small">🏁${fa(((st.pawns || [])[i] || []).filter(r => r >= 57).length)}/۴</span>`) +
    `<div class="xg-ludo">${bases}${cells}${center}${pawns}</div>
    <div class="xg-row xg-sb">
      <span>${st.dice || st.last_roll ? dieHTML(st.dice || st.last_roll, (st.dice || st.last_roll) === 6 ? 'red' : '') : dieHTML(1)}</span>
      <span class="xg-small xg-grow" style="text-align:center">${st.msg ? esc(st.msg)
        : myTurn ? (movable.size ? 'مهره‌ی برق‌زن رو بزن 👆' : 'نوبت توئه')
        : 'نوبت ' + esc(playerName(ctx.turn)) + '…'}</span>
      <button class="xg-btn primary" data-act="xg-roll" ${myTurn && !st.dice ? '' : 'disabled'}>🎲 تاس بنداز</button>
    </div>${logHTML(ctx)}`;
}

/* ------------------------------------------------------------ مار و پله */
const SL_SNAKES = {16:6,47:26,49:11,56:53,62:19,64:60,87:24,93:73,95:75,98:78};
const SL_LADDERS = {1:38,4:14,9:31,21:42,28:84,36:44,51:67,71:91,80:100};
function slXY(n) {
  const r = Math.floor((n - 1) / 10), c = r % 2 === 0 ? (n - 1) % 10 : 9 - (n - 1) % 10;
  return [(c + .5) * 10, 100 - (r + .5) * 10];
}
let slArtCache = '';
function slArt() {
  if (slArtCache) return slArtCache;
  const snakeCols = ['#16a34a','#9333ea','#dc2626','#ea580c','#0891b2','#65a30d','#db2777','#4f46e5','#b45309','#0f766e'];
  let art = '';
  Object.entries(SL_LADDERS).forEach(([a, b]) => {
    const [x1, y1] = slXY(+a), [x2, y2] = slXY(+b);
    const dx = x2 - x1, dy = y2 - y1, len = Math.hypot(dx, dy), px = -dy / len * 1.5, py = dx / len * 1.5;
    art += `<line x1="${x1 + px}" y1="${y1 + py}" x2="${x2 + px}" y2="${y2 + py}" stroke="#92400e" stroke-width="1.1" stroke-linecap="round"/>
      <line x1="${x1 - px}" y1="${y1 - py}" x2="${x2 - px}" y2="${y2 - py}" stroke="#92400e" stroke-width="1.1" stroke-linecap="round"/>`;
    const rungs = Math.max(2, Math.floor(len / 6));
    for (let k = 1; k < rungs; k++) {
      const t = k / rungs, cx = x1 + dx * t, cy = y1 + dy * t;
      art += `<line x1="${cx + px}" y1="${cy + py}" x2="${cx - px}" y2="${cy - py}" stroke="#b45309" stroke-width="1"/>`;
    }
  });
  Object.entries(SL_SNAKES).forEach(([a, b], idx) => {
    const [x1, y1] = slXY(+a), [x2, y2] = slXY(+b), col = snakeCols[idx % snakeCols.length];
    const mx = (x1 + x2) / 2, my = (y1 + y2) / 2, dx = x2 - x1, dy = y2 - y1, len = Math.hypot(dx, dy) || 1;
    const px = -dy / len * Math.min(16, len * .45), py = dx / len * Math.min(16, len * .45);
    const d = `M${x1},${y1} C${x1 + px},${y1 + py} ${mx - px},${my - py} ${mx},${my} S${x2 - px * .6},${y2 - py * .6} ${x2},${y2}`;
    art += `<path d="${d}" fill="none" stroke="${col}" stroke-width="2.7" stroke-linecap="round"/>
      <path d="${d}" fill="none" stroke="#ffffff88" stroke-width="1" stroke-dasharray="1.6 2.4" stroke-linecap="round"/>
      <circle cx="${x2}" cy="${y2}" r="1.1" fill="${col}"/>
      <circle cx="${x1}" cy="${y1}" r="2.7" fill="${col}" stroke="#00000055" stroke-width=".5"/>
      <circle cx="${x1 - 1}" cy="${y1 - .8}" r=".75" fill="#fff"/><circle cx="${x1 + 1}" cy="${y1 - .8}" r=".75" fill="#fff"/>
      <circle cx="${x1 - 1}" cy="${y1 - .8}" r=".38" fill="#111"/><circle cx="${x1 + 1}" cy="${y1 - .8}" r=".38" fill="#111"/>
      <path d="M${x1},${y1 + 2.4} l0,2 M${x1},${y1 + 4.4} l-1,1.4 M${x1},${y1 + 4.4} l1,1.4" stroke="#dc2626" stroke-width=".55" fill="none"/>`;
  });
  slArtCache = art;
  return art;
}
function renderSnakes(st, ctx) {
  const pal = ['#fef3c7', '#dbeafe', '#dcfce7', '#fce7f3'];
  let cells = '';
  for (let n = 1; n <= 100; n++) {
    const r = Math.floor((n - 1) / 10), c = r % 2 === 0 ? (n - 1) % 10 : 9 - (n - 1) % 10;
    cells += `<div class="xg-slcell" style="left:${c * 10}%;top:${(9 - r) * 10}%;background:${pal[(r + c) % 4]}">${fa(n)}</div>`;
  }
  const pawns = (st.pos || []).map((pos, p) => {
    if (!pos) return '';
    const [x, y] = slXY(pos), ox = (p % 3 - 1) * 2.4, oy = (Math.floor(p / 3) - .5) * 3;
    return `<span class="xg-lpawn" data-pawn="${p}" style="left:${x + ox}%;top:${y + oy}%;width:6.4%;
      ${st.glide === p ? 'transition:left .95s ease-in-out,top .95s ease-in-out;' : ''}
      background:radial-gradient(circle at 35% 28%,#ffffffcc,${PCOLORS[p]} 45%,${PCOLORS[p]})">${fa(p + 1)}</span>`;
  }).join('');
  const myTurn = ctx.turn === ctx.mySeat;
  return chipsHTML(ctx.players, ctx.turn, i => ` <span class="xg-small">${fa((st.pos || [])[i] || 0)}</span>`) +
    `<div class="xg-slboard">${cells}<svg viewBox="0 0 100 100" preserveAspectRatio="none">${slArt()}</svg>${pawns}</div>
    <div class="xg-row xg-sb">
      <span>${st.dice || st.last_roll ? dieHTML(st.dice || st.last_roll, (st.dice || st.last_roll) === 6 ? 'red' : '') : dieHTML(1)}</span>
      <span class="xg-small xg-grow" style="text-align:center">${st.msg ? esc(st.msg)
        : myTurn ? 'نوبت توئه' : 'نوبت ' + esc(playerName(ctx.turn)) + '…'}</span>
      <button class="xg-btn primary" data-act="xg-roll" ${myTurn && !st.dice ? '' : 'disabled'}>🎲 تاس بنداز</button>
    </div>${logHTML(ctx)}`;
}

/* ------------------------------------------------------------ تخته‌نرد */
function renderBG(st, ctx) {
  const pts = st.points || Array(24).fill(0);
  const bar = st.bar || [0, 0], off = st.off || [0, 0];
  const legal = (ctx.turn === ctx.mySeat && (st.moves_left || []).length) ? (st.legal || []) : [];
  const legalFrom = new Set(legal.map(m => String(m.from)));
  const sel = ctx.bgSel != null && legalFrom.has(String(ctx.bgSel)) ? ctx.bgSel : null;
  const dests = new Set(sel == null ? [] : legal.filter(m => String(m.from) === String(sel)).map(m => String(m.to)));
  const stack = v => {
    if (!v) return '';
    const who = v > 0 ? 'w' : 'b', n = Math.abs(v), show = Math.min(n, 5);
    return Array.from({length: show}, (_, k) =>
      `<span class="xg-bchk ${who}">${k === show - 1 && n > 5 ? fa(n) : ''}</span>`).join('');
  };
  const pt = i => `<button class="xg-bpt ${legalFrom.has(String(i)) ? 'legal' : ''} ${String(sel) === String(i) ? 'sel' : ''}
      ${dests.has(String(i)) ? 'dest' : ''} ${st.lastTo === i ? 'last' : ''}"
      data-act="xg-bg-pt" data-pt="${i}" title="${fa(i + 1)}" aria-label="خانه ${fa(i + 1)}">
    <span class="xg-btri" style="background:${i % 2 ? 'linear-gradient(180deg,#8a4a26,#5f3013)' : 'linear-gradient(180deg,#f7e8c4,#e3cb96)'}"></span>
    <span class="xg-bstack">${stack(pts[i])}</span></button>`;
  const half = (topIdx, botIdx) => `<div class="xg-bhalf">
    <div class="xg-brow">${topIdx.map(pt).join('')}</div>
    <div class="xg-brow bot">${botIdx.map(pt).join('')}</div></div>`;
  const barChk = (n, who) => Array.from({length: Math.min(n, 4)}, (_, k) =>
    `<span class="xg-bchk ${who}">${k === 3 && n > 4 ? fa(n) : ''}</span>`).join('');
  const trayChk = (n, who) => `<div style="display:flex;flex-direction:column;align-items:center;gap:2px;width:100%">
    ${Array.from({length: Math.min(n, 6)}, () => `<span class="xg-bchk ${who}" style="width:82%"></span>`).join('')}
    <b style="color:#ffd98a;font-size:11px">${fa(n)}/۱۵</b></div>`;
  let movesHtml = '';
  if (legal.length) {
    movesHtml = `<div class="xg-movebtns">${legal.map(m =>
      `<button class="xg-btn" data-act="xg-bg-move" data-from="${m.from}" data-to="${m.to}">
        ${m.from === 'bar' ? '⬇️ بار' : fa(+m.from + 1)} → ${m.to === 'off' ? '🏁 بیرون' : fa(+m.to + 1)}${m.die ? ` <small>(${fa(m.die)})</small>` : ''}</button>`).join('')}</div>`;
  }
  const myTurn = ctx.turn === ctx.mySeat;
  const canRoll = myTurn && !(st.moves_left || []).length;
  const dice = (st.dice && st.dice.length) ? st.dice : [1, 1];
  return chipsHTML(ctx.players, ctx.turn,
      i => ` <span class="xg-small">${i === 0 ? '⚪' : '⚫'} 🏁${fa(off[i])}/۱۵${bar[i] ? ' • بار ' + fa(bar[i]) : ''}</span>`) +
    `<div class="xg-bgw"><div class="xg-bgin">
      ${half([12,13,14,15,16,17], [11,10,9,8,7,6])}
      <button class="xg-bbar ${legalFrom.has('bar') ? 'legal' : ''} ${String(sel) === 'bar' ? 'sel' : ''}"
        data-act="xg-bg-pt" data-pt="bar" aria-label="بار">
        ${barChk(bar[1], 'b')}${bar[0] || bar[1] ? '<span style="color:#ffd98a;font-size:10px;font-weight:800">BAR</span>' : ''}${barChk(bar[0], 'w')}
      </button>
      ${half([18,19,20,21,22,23], [5,4,3,2,1,0])}
      <button class="xg-btray ${dests.has('off') ? 'dest' : ''}" data-act="xg-bg-pt" data-pt="off" aria-label="بیرون">
        ${trayChk(off[1], 'b')}${trayChk(off[0], 'w')}
      </button>
    </div></div>
    <div class="xg-row xg-sb">
      <span>${dice.map(d => dieHTML(d)).join(' ')}</span>
      <span class="xg-small xg-grow" style="text-align:center">${st.msg ? esc(st.msg)
        : sel != null ? 'مقصد طلایی رو بزن 👆'
        : legal.length ? 'مهره‌ی طلایی رو انتخاب کن'
        : myTurn ? 'نوبت توئه' : 'نوبت ' + esc(playerName(ctx.turn)) + '…'}</span>
      <button class="xg-btn primary" data-act="xg-roll" ${canRoll ? '' : 'disabled'}>🎲 ${st.opening ? 'تاس شروع' : 'تاس بنداز'}</button>
    </div>
    ${movesHtml}${logHTML(ctx)}`;
}
const RENDERERS = {hokm: renderHokm, mench: renderMench, snakes: renderSnakes, backgammon: renderBG};

/* ============================================================ local engines
   Test-file engines, adapted: seat 0 is me, bots fill the other seats.
   Each builds the normalized server-shaped state for the shared renderer. */
function localPlayers(count) {
  return Array.from({length: count}, (_, i) => i === 0
    ? {seat: 0, name: myName(), kind: 'human', me: true}
    : {seat: i, name: 'ربات ' + fa(i), kind: 'bot', me: false});
}
function startLocal(game, count) {
  stopTimers();
  cur = {kind: 'local', game, count, mode: 'bot', players: localPlayers(count),
    mySeat: 0, G: null, bgSel: null, collect: null, newTrick: null};
  ({hokm: startHokm, mench: startMench, snakes: startSL, backgammon: startBG}[game])();
}
function localCtx(turn) {
  return {players: cur.players, mySeat: 0, turn, online: false, bgSel: cur.bgSel,
    collect: cur.collect, newTrick: cur.newTrick, log: []};
}
function drawLocal() {
  const G = cur.G;
  if (!G) return;
  const prev = pawnPos();
  const st = localState();
  const turn = cur.game === 'hokm'
    ? (G.phase === 'draw' ? G.drawTurn : G.phase === 'trump' ? G.hakem : G.turn)
    : G.turn;
  setView(gameDef(cur.game).emo + ' ' + gameDef(cur.game).name,
    RENDERERS[cur.game](st, localCtx(turn)));
  flipPawns(prev);
  if (G.dealAnim) G.dealAnim = false;
  cur.newTrick = null;
}
function localState() {
  const G = cur.G;
  if (cur.game === 'hokm') return {
    phase: G.phase, hakem: G.hakem, trump: G.trump, hand: G.hands[0],
    counts: G.hands.map(h => h.length),
    trick: G.trick.map(x => ({seat: x.player, card: x.card})),
    tricks: hokmTeamTricks(), score: G.score, piles: G.piles, collector: G.collector,
    legal: G.phase === 'play' && G.turn === 0 ? hokmLegal(0) : [],
    draw_shown: G.phase === 'draw' && G.drawTurn === 0 ? G.shown : null,
    last_trick: null, hand_no: G.handNo, msg: G.msg, lastWinner: G.lastWinner,
    dealAnim: G.dealAnim, nextHakem: G.nextHakem,
  };
  if (cur.game === 'mench') return {
    pawns: G.tokens, dice: G.dice, last_roll: G.lastRoll,
    movable: G.turn === 0 ? G.movable.map(m => m.ti) : [],
    finished: G.tokens.map(ts => ts.filter(r => r >= 57).length), msg: G.msg,
  };
  if (cur.game === 'snakes') return {
    pos: G.pos, dice: G.dice, last_roll: G.lastRoll, last_from: G.lastFrom,
    last_to: G.lastTo, msg: G.msg, glide: G.glide,
  };
  /* bgLegalFirstMoves searches on the live arrays (snapshot/restore), so
     compute legal first and hand the renderer copies, never references */
  const legal = G.turn === 0 && G.movesLeft.length ? bgLegalFirstMoves(0) : [];
  return {
    points: [...G.pts], bar: [G.bar.u, G.bar.b], off: [G.off.u, G.off.b],
    dice: [...G.dice], moves_left: [...G.movesLeft], legal,
    msg: G.msg, opening: G.opening, lastTo: G._lastTo,
  };
}
function endLocal(winnerSeat, msg) {
  const G = cur.G;
  const prev = pawnPos();
  const st = localState();
  const turn = cur.game === 'hokm' ? G.turn : G.turn;
  const won = winnerSeat === 0 || (cur.game === 'hokm' && cur.count === 4 && winnerSeat % 2 === 0);
  setView(gameDef(cur.game).emo + ' ' + gameDef(cur.game).name,
    chipsHTML(cur.players, -1) +
    `<div class="xg-winbanner">${won ? '🎉 بردی!' : '🏆 ' + esc(playerName(winnerSeat)) + ' برد'}${msg ? `<div class="xg-small" style="font-weight:500;margin-top:6px">${esc(msg)}</div>` : ''}</div>` +
    RENDERERS[cur.game](st, localCtx(turn)) +
    `<div class="xg-row" style="margin-top:12px">
       <button class="xg-btn primary xg-grow" data-act="xg-restart">▶️ دوباره بازی کن</button>
       <button class="xg-btn xg-grow" data-act="xg-back">برگرد</button>
     </div>`);
  flipPawns(prev);
  if (won) { confetti(); sfx('win'); haptic('success'); } else sfx('lose');
}

/* ------------------------------------------------------------ حکم (local)
   Real rules: ace finds hakem, 5 cards then trump, 4+4 (4P) / draw-and-burn
   (2P برداشتنی), anticlockwise, follow suit, trump cuts, trick winner leads,
   first to 7 tricks wins hand, kot=2 / hakem-kot=3, first to 7 points wins
   match, hakem stays if his team wins the hand else passes anticlockwise. */
let hokmScore = [0, 0];
const hokmNext = p => (p - 1 + cur.G.n) % cur.G.n;
const hokmTeam = p => cur.G.n === 4 ? p % 2 : p;
function startHokm() { hokmScore = [0, 0]; startHokmHand(null, 1); }
function hokmUniqueOK() {
  const G = cur.G, seen = new Set();
  const all = [...G.hands.flat(), ...(G.rest || []), ...(G.shown ? [G.shown] : []),
    ...G.trick.map(x => x.card)];
  for (const c of all) { const k = cardKey(c); if (seen.has(k)) return false; seen.add(k); }
  return true;
}
function startHokmHand(hakem, handNo) {
  gen++; /* cancel every timer left over from the previous hand */
  const n = cur.count, deck = [], deckKeys = new Set();
  SUITS.forEach(s => RANKS.forEach(r => {
    const k = s + r;
    if (!deckKeys.has(k)) { deckKeys.add(k); deck.push([s, r]); }
  }));
  for (let i = deck.length - 1; i > 0; i--) {
    const j = rand(i + 1); [deck[i], deck[j]] = [deck[j], deck[i]];
  }
  let aceMsg = '';
  if (hakem == null) { /* first ace dealt face-up anticlockwise becomes hakem */
    const order = Array.from({length: n}, (_, i) => (n - i) % n);
    for (let k = 0; k < deck.length; k++) if (deck[k][1] === 'A') { hakem = order[k % n]; break; }
    aceMsg = '🂡 آس اومد دستِ ' + playerName(hakem) + ' — حاکم شد 👑';
  }
  cur.G = {game: 'hokm', n, hands: Array.from({length: n}, () => []), hakem, trump: null,
    trick: [], leader: hakem, turn: hakem, tricks: Array(n).fill(0), phase: 'trump',
    msg: aceMsg, lastWinner: null, dealAnim: true, score: [...hokmScore], handNo,
    collector: [null, null], piles: Array(n).fill(0), drawTurn: hakem, shown: null,
    drawSeq: 0, drawLock: false, rest: []};
  const G = cur.G;
  let p = hakem; /* deal 5 to everyone, anticlockwise starting with hakem */
  for (let k = 0; k < n; k++) { G.hands[p] = deck.splice(0, 5); p = (p - 1 + n) % n; }
  G.rest = deck;
  G.hands[0] = sortHand(G.hands[0]);
  if (hakem !== 0) { G.trump = hokmPickTrump(G.hands[hakem]); dealHokmRest(); }
  drawLocal();
  if (G.phase === 'play') hokmBotTurn();
  if (G.phase === 'draw' && G.drawTurn !== 0) later(hokmBotDraw, 900);
}
const sortHand = h => h.slice().sort((a, b) =>
  SUITS.indexOf(a[0]) - SUITS.indexOf(b[0]) || cardVal(b) - cardVal(a));
function hokmPickTrump(hand) {
  const cnt = {}, str = {};
  hand.forEach(c => { cnt[c[0]] = (cnt[c[0]] || 0) + 1; str[c[0]] = (str[c[0]] || 0) + cardVal(c); });
  return SUITS.slice().sort((a, b) =>
    ((cnt[b] || 0) * 20 + (str[b] || 0)) - ((cnt[a] || 0) * 20 + (str[a] || 0)))[0];
}
function dealHokmRest() {
  const G = cur.G;
  if (G.n === 2) { /* حکم برداشتنی: take-or-burn from the stock until 13 each */
    G.phase = 'draw'; G.drawTurn = G.hakem; G.shown = G.rest.pop();
    G.msg = 'حکم: ' + G.trump + ' — برداشتن کارت شروع شد';
    return;
  }
  let p = G.hakem; /* 4 + 4 anticlockwise from hakem */
  for (let round = 0; round < 2; round++)
    for (let k = 0; k < G.n; k++) { G.hands[p].push(...G.rest.splice(0, 4)); p = hokmNext(p); }
  G.hands = G.hands.map(sortHand);
  if (!hokmUniqueOK()) { startHokmHand(G.hakem, G.handNo); return; }
  G.phase = 'play'; G.turn = G.leader = G.hakem; G.dealAnim = true; G.lastWinner = null;
}
function hokmDrawChoice(take) {
  const G = cur.G;
  if (!G || G.phase !== 'draw' || G.drawLock || !G.shown) return;
  G.drawLock = true; /* one choice per shown card — double-taps can't steal a draw */
  const p = G.drawTurn, shown = G.shown;
  if (G.hands.some(h => h.includes(shown))) {
    G.shown = G.rest.pop(); G.drawLock = false; drawLocal(); return;
  }
  if (take) { G.hands[p].push(shown); G.rest.pop(); }  /* take shown, burn next unseen */
  else G.hands[p].push(G.rest.pop());                  /* burn shown, forced take next */
  G.hands[0] = sortHand(G.hands[0]);
  G.msg = playerName(p) + ' ' + (take ? 'برداشت' : 'سوزوند');
  sfx('tap');
  if (G.hands[0].length >= 13 && G.hands[1].length >= 13) {
    G.hands = G.hands.map(sortHand);
    G.phase = 'play'; G.turn = G.leader = G.hakem; G.dealAnim = true;
    G.shown = null; G.drawLock = false;
    if (!hokmUniqueOK()) { startHokmHand(G.hakem, G.handNo); return; }
    drawLocal(); hokmBotTurn(); return;
  }
  G.drawTurn = 1 - p; G.shown = G.rest.pop(); G.drawSeq++; G.drawLock = false;
  drawLocal();
  if (G.drawTurn !== 0) later(hokmBotDraw, 950);
}
function hokmBotDraw() {
  const G = cur.G;
  if (!G || G.phase !== 'draw' || G.drawTurn === 0 || !G.shown || G.drawLock) return;
  const c = G.shown, hand = G.hands[G.drawTurn];
  const sameSuit = hand.filter(x => x[0] === c[0]).length;
  hokmDrawChoice(c[0] === G.trump || cardVal(c) >= 8 || (cardVal(c) >= 6 && sameSuit >= 2));
}
function hokmLegal(p) {
  const G = cur.G, hand = G.hands[p];
  if (!G.trick.length) return hand;
  const led = G.trick[0].card[0], follow = hand.filter(c => c[0] === led);
  return follow.length ? follow : hand;
}
function hokmTrickWinner(trick) {
  const G = cur.G;
  let best = trick[0];
  for (const t of trick.slice(1)) {
    const bc = best.card, c = t.card;
    if (c[0] === bc[0] && cardVal(c) > cardVal(bc)) best = t;
    else if (c[0] === G.trump && bc[0] !== G.trump) best = t;
  }
  return best.player;
}
function hokmTeamTricks() {
  const G = cur.G;
  return G.n === 4 ? [G.tricks[0] + G.tricks[2], G.tricks[1] + G.tricks[3]]
    : [G.tricks[0], G.tricks[1]];
}
function hokmPlay(p, card) {
  const G = cur.G;
  /* hard guards: only the player whose turn it is, only a card really in
     their hand, never a card already on the table — no duplicates, ever */
  if (!G || G.phase !== 'play' || G.turn !== p || G.trick.length >= G.n) return;
  if (!G.hands[p].includes(card)) return;
  if (G.trick.some(x => x.card === card || cardKey(x.card) === cardKey(card))) return;
  if (G.trick.some(x => x.player === p)) return;
  G.hands[p] = G.hands[p].filter(c => c !== card);
  G.trick.push({player: p, card});
  cur.newTrick = new Set([p + ':' + cardKey(card)]);
  sfx('pop');
  if (G.trick.length === G.n) {
    const w = hokmTrickWinner(G.trick), team = hokmTeam(w);
    G.tricks[w]++; G.leader = w; G.turn = w; G.lastWinner = w;
    if (G.collector[team] == null) G.collector[team] = w; /* team pile -> first collector */
    const target = G.collector[team];
    const wTeam = G.n === 4 ? (team === 0 ? ' (تیم تو)' : ' (تیم حریف)') : '';
    G.msg = '🏆 دست رو برد: ' + playerName(w) + wTeam +
      (target !== w ? ' — کارت‌ها رفت پیش ' + playerName(target) : '');
    drawLocal();
    const tz = $('#xg-trickzone');
    if (tz && !reducedMotion()) {
      later(() => {
        tz.classList.add('lineup');
        tz.querySelectorAll('.xg-trickcard').forEach(el => el.classList.add('flip'));
      }, 750);
      later(() => tz.classList.add('to' + target), 1450);
    }
    later(() => {
      G.piles[target]++; G.trick = []; G.lastWinner = null;
      const tt = hokmTeamTricks();
      if (tt[0] >= 7 || tt[1] >= 7) { hokmHandEnd(tt[0] >= 7 ? 0 : 1, tt); return; }
      G.msg = ''; drawLocal(); hokmBotTurn();
    }, reducedMotion() ? 350 : 2250);
  } else {
    G.turn = hokmNext(p); drawLocal(); hokmBotTurn();
  }
}
function hokmHandEnd(winTeam, tt) {
  const G = cur.G;
  const hakemTeam = hokmTeam(G.hakem), loseTeam = 1 - winTeam;
  const kot = tt[loseTeam] === 0;
  const pts = kot ? (winTeam === hakemTeam ? 2 : 3) : 1;
  hokmScore[winTeam] += pts; G.score = [...hokmScore];
  const teamName = t => G.n === 4 ? (t === 0 ? 'تیم تو' : 'تیم حریف') : playerName(t);
  G.msg = (kot ? (winTeam === hakemTeam ? '🔥 کُت! ' : '🔥 حاکم‌کُت! ') : '🏆 ') +
    teamName(winTeam) + ' دست رو برد (' + fa(tt[0]) + '–' + fa(tt[1]) + ') +' + fa(pts) + ' امتیاز';
  if (hokmScore[winTeam] >= 7) {
    G.phase = 'done';
    drawLocal();
    later(() => endLocal(G.n === 4 ? (winTeam === 0 ? 0 : 1) : winTeam, G.msg), 1200);
    return;
  }
  G.phase = 'handEnd';
  G.nextHakem = winTeam === hakemTeam ? G.hakem : hokmNext(G.hakem);
  drawLocal();
}
function hokmBotTurn() {
  const G = cur.G;
  if (!G || G.phase !== 'play' || G.trick.length === G.n) return;
  const p = G.turn;
  if (p === 0) return;
  later(() => {
    if (!cur.G || cur.G.turn !== p || cur.G.trick.length === cur.G.n) return;
    const legal = hokmLegal(p);
    let card;
    if (!G.trick.length) {
      const nt = legal.filter(c => c[0] !== G.trump);
      card = (nt.length ? nt : legal).slice().sort((a, b) => cardVal(b) - cardVal(a))[0];
    } else {
      const curWin = hokmTrickWinner(G.trick);
      const partnerWinning = G.n === 4 && curWin === (p + 2) % 4;
      const winning = legal.filter(c => hokmTrickWinner([...G.trick, {player: p, card: c}]) === p)
        .sort((a, b) => (a[0] === G.trump) - (b[0] === G.trump) || cardVal(a) - cardVal(b));
      if (partnerWinning) card = legal.slice().sort((a, b) => cardVal(a) - cardVal(b))[0];
      else if (winning.length) card = winning[0];
      else {
        const nt = legal.filter(c => c[0] !== G.trump);
        card = (nt.length ? nt : legal).slice().sort((a, b) => cardVal(a) - cardVal(b))[0];
      }
    }
    hokmPlay(p, card);
  }, 850);
}

/* ------------------------------------------------------------ منچ (local) */
function startMench() {
  cur.G = {game: 'mench', n: cur.count,
    tokens: Array.from({length: cur.count}, () => [-1, -1, -1, -1]),
    turn: 0, dice: null, lastRoll: null, sixes: 0, msg: '', movable: []};
  drawLocal();
}
function menchMoves(p, dice) {
  const G = cur.G, moves = [];
  G.tokens[p].forEach((rel, ti) => {
    if (rel === -1) { if (dice === 6) moves.push({ti, to: 0}); }
    else if (rel < 57) { const to = rel + dice; if (to <= 57) moves.push({ti, to}); }
  });
  return moves;
}
function menchApply(p, move) {
  const G = cur.G;
  const from = G.tokens[p][move.ti];
  const finish = () => {
    let extra = G.dice === 6 || move.to === 57;
    const abs = menchAbs(p, move.to);
    if (abs >= 0 && !MENCH_SAFE.includes(abs)) {
      let hit = false;
      for (let q = 0; q < G.n; q++) if (q !== p)
        G.tokens[q] = G.tokens[q].map(r => {
          if (menchAbs(q, r) === abs) { hit = true; return -1; } return r;
        });
      if (hit) { extra = true; G.msg = '💥 مهره‌ی حریف رو زدی!'; sfx('good'); }
    }
    if (G.tokens[p].every(r => r >= 57)) { drawLocal(); later(() => endLocal(p), 700); return; }
    if (!extra) { G.turn = (p + 1) % G.n; G.sixes = 0; }
    G.dice = null; G.movable = []; drawLocal();
    if (G.turn !== 0) later(menchBot, 1050);
  };
  if (from === -1 || move.to - from <= 1) {
    G.tokens[p][move.ti] = move.to; drawLocal();
    later(finish, from === -1 ? 460 : 300); return;
  }
  let curRel = from; G.movable = []; drawLocal();
  const step = () => {  /* hop cell-by-cell */
    curRel++; G.tokens[p][move.ti] = curRel; drawLocal();
    if (curRel < move.to) later(step, 275); else later(finish, 320);
  };
  later(step, 170);
}
function menchRoll(p) {
  const G = cur.G;
  if (!G || G.turn !== p || G.dice) return;
  G.dice = 1 + rand(6); G.lastRoll = G.dice; G.msg = '';
  sfx('tap'); haptic('light');
  if (G.dice === 6) {
    G.sixes++;
    if (G.sixes >= 3) {
      G.msg = '🎲🎲🎲 سه تا شش! نوبتت سوخت';
      G.sixes = 0; G.dice = null; G.turn = (p + 1) % G.n;
      drawLocal(); tumbleDice(6, true);
      if (G.turn !== 0) later(menchBot, 800);
      return;
    }
  } else G.sixes = 0;
  G.movable = menchMoves(p, G.dice);
  drawLocal(); tumbleDice(G.dice, G.dice === 6);
  if (!G.movable.length) {
    G.msg = '🎲 ' + fa(G.dice) + ' — حرکتی نداری، نوبت رد شد';
    drawLocal(); tumbleDice(G.dice, G.dice === 6);
    later(() => {
      G.dice = null; G.msg = ''; G.turn = (p + 1) % G.n; drawLocal();
      if (G.turn !== 0) later(menchBot, 900);
    }, 1350);
  } else if (p !== 0) later(() => { /* bot: finish > capture > enter > advance */
    const scored = G.movable.map(m => {
      let s = m.to; const abs = menchAbs(p, m.to);
      if (G.tokens[p][m.ti] === -1) s += 30;
      if (m.to === 57) s += 50;
      if (abs >= 0 && !MENCH_SAFE.includes(abs) &&
          G.tokens.some((ts, q) => q !== p && ts.some(r => menchAbs(q, r) === abs))) s += 40;
      if (abs >= 0 && MENCH_SAFE.includes(abs)) s += 10;
      return {m, s};
    }).sort((a, b) => b.s - a.s);
    menchApply(p, scored[0].m);
  }, 1000);
}
function menchBot() {
  const G = cur.G;
  if (G && G.game === 'mench' && G.turn !== 0 && !G.dice) menchRoll(G.turn);
}

/* ------------------------------------------------------------ مار و پله (local) */
function startSL() {
  cur.G = {game: 'snakes', n: cur.count, pos: Array(cur.count).fill(0),
    turn: 0, dice: null, lastRoll: null, lastFrom: null, lastTo: null, msg: '', glide: null};
  drawLocal();
}
function slRoll(p) {
  const G = cur.G;
  if (!G || G.turn !== p || G.dice) return;
  G.dice = 1 + rand(6); G.lastRoll = G.dice; G.msg = '';
  const from = G.pos[p];
  let to = from + G.dice;
  G.lastFrom = from; G.lastTo = to;
  sfx('tap'); haptic('light');
  drawLocal(); tumbleDice(G.dice, G.dice === 6);
  later(() => {
    if (to > 100) {
      G.msg = '🎲 ' + fa(G.dice) + ' — دقیق لازم داری!';
      drawLocal(); return slNext(p);
    }
    let curPos = from;
    const step = () => {  /* slower: 340ms per cell */
      curPos++; G.pos[p] = curPos; G.msg = '🎲 ' + fa(G.dice); drawLocal();
      if (curPos < to) { later(step, 340); return; }
      later(() => {
        if (SL_LADDERS[to]) { G.pos[p] = SL_LADDERS[to]; G.glide = p; G.msg = '🪜 ' + fa(to) + '→' + fa(G.pos[p]); }
        else if (SL_SNAKES[to]) { G.pos[p] = SL_SNAKES[to]; G.glide = p; G.msg = '🐍 ' + fa(to) + '→' + fa(G.pos[p]); }
        G.lastTo = G.pos[p];
        drawLocal();
        if (G.pos[p] === 100) { later(() => endLocal(p), 800); return; }
        slNext(p);
      }, G.glide === p ? 1050 : 650);
    };
    if (to === from) slNext(p); else step();
  }, 950);
}
function slNext(p) {
  const G = cur.G, again = G.dice === 6;
  later(() => {
    G.dice = null; G.glide = null;
    if (!again) G.turn = (p + 1) % G.n;
    drawLocal();
    if (G.turn !== 0) later(() => slRoll(G.turn), 1200);
  }, 900);
}

/* ------------------------------------------------------------ تخته‌نرد (local) */
function startBG() {
  const pts = Array(24).fill(0);
  /* seat0 (+) home 0-5 moving down; seat1 (-) home 18-23 moving up */
  pts[23] = 2; pts[12] = 5; pts[7] = 3; pts[5] = 5;
  pts[0] = -2; pts[11] = -5; pts[16] = -3; pts[18] = -5;
  cur.G = {game: 'backgammon', pts, bar: {u: 0, b: 0}, off: {u: 0, b: 0},
    turn: 0, dice: [], movesLeft: [], opening: true,
    msg: 'تاس شروع: هر کی بیشتر آورد شروع می‌کنه', _lastTo: null};
  cur.bgSel = null;
  drawLocal();
}
const bgDir = p => p === 0 ? -1 : 1;
const bgHome = p => p === 0 ? [0, 5] : [18, 23];
function bgAllHome(p) {
  const G = cur.G, [lo, hi] = bgHome(p);
  if (p === 0 ? G.bar.u : G.bar.b) return false;
  return G.pts.every((v, i) => p === 0 ? (v <= 0 || (i >= lo && i <= hi))
    : (v >= 0 || (i >= lo && i <= hi)));
}
function bgMovesFor(p, die) {
  const G = cur.G, moves = [], dir = bgDir(p), bar = p === 0 ? G.bar.u : G.bar.b;
  const canLand = i => i >= 0 && i < 24 && (p === 0 ? G.pts[i] >= -1 : G.pts[i] <= 1);
  if (bar > 0) {
    const to = p === 0 ? 24 - die : die - 1;
    if (canLand(to)) moves.push({from: 'bar', to, die});
    return moves;
  }
  for (let i = 0; i < 24; i++) {
    if (p === 0 ? G.pts[i] <= 0 : G.pts[i] >= 0) continue;
    const to = i + dir * die;
    if (to >= 0 && to < 24) { if (canLand(to)) moves.push({from: i, to, die}); }
    else if (bgAllHome(p)) {
      const dist = p === 0 ? i + 1 : 24 - i;
      if (die === dist) moves.push({from: i, to: 'off', die});
      else if (die > dist) {
        const higher = G.pts.some((v, j) => p === 0 ? (v > 0 && j > i && j <= 5)
          : (v < 0 && j < i && j >= 18));
        if (!higher) moves.push({from: i, to: 'off', die});
      }
    }
  }
  return moves;
}
function bgApplyMove(p, m) {
  const G = cur.G;
  if (m.from === 'bar') { if (p === 0) G.bar.u--; else G.bar.b--; }
  else G.pts[m.from] += p === 0 ? -1 : 1;
  if (m.to === 'off') { if (p === 0) G.off.u++; else G.off.b++; }
  else {
    if (p === 0 && G.pts[m.to] === -1) { G.pts[m.to] = 0; G.bar.b++; G.msg = '💥 مهره‌ی حریف رو زدی!'; }
    if (p === 1 && G.pts[m.to] === 1) { G.pts[m.to] = 0; G.bar.u++; G.msg = '💥 مهره‌ت خورده شد!'; }
    G.pts[m.to] += p === 0 ? 1 : -1;
  }
  G._lastTo = typeof m.to === 'number' ? m.to : null;
  const di = G.movesLeft.indexOf(m.die);
  if (di >= 0) G.movesLeft.splice(di, 1);
}
function bgLegalFirstMoves(p) {
  /* enforce using as many dice as possible (search sequences on a clone) */
  const G = cur.G, dice = [...G.movesLeft];
  if (!dice.length) return [];
  G.movesLeft = [...dice]; /* search splices must never touch the caller's array */
  const savedMsg = G.msg, savedLastTo = G._lastTo;
  const snapshot = () => JSON.stringify([G.pts, G.bar, G.off]);
  const restore = s => { [G.pts, G.bar, G.off] = JSON.parse(s); };
  function maxUse(ds) {
    if (!ds.length) return 0;
    let best = 0; const seen = new Set();
    ds.forEach((d, di) => {
      if (seen.has(d)) return; seen.add(d);
      for (const m of bgMovesFor(p, d)) {
        const snap = snapshot(), rest = ds.filter((_, i) => i !== di);
        bgApplyMove(p, {...m}); G.movesLeft = [...dice];
        best = Math.max(best, 1 + maxUse(rest));
        restore(snap); G.movesLeft = [...dice];
      }
    });
    return best;
  }
  const target = maxUse(dice), out = [], seen = new Set();
  dice.forEach((d, di) => {
    for (const m of bgMovesFor(p, d)) {
      const key = m.from + '>' + m.to + '/' + d;
      if (seen.has(key)) continue; seen.add(key);
      const snap = snapshot();
      bgApplyMove(p, {...m}); G.movesLeft = [...dice];
      const rest = dice.filter((_, i) => i !== di);
      if (1 + maxUse(rest) >= target) out.push(m);
      restore(snap); G.movesLeft = [...dice];
    }
  });
  G.msg = savedMsg; G._lastTo = savedLastTo;
  return out;
}
/* checker flight: a clone flies in an arc from source to destination */
function bgCheckerRect(sel) {
  const els = document.querySelectorAll('#xg-stage ' + sel);
  const el = els[els.length - 1];
  return el ? el.getBoundingClientRect() : null;
}
function bgFly(fromRect, toRect, who, delay) {
  if (!fromRect || !toRect || reducedMotion()) return;
  const c = document.createElement('span');
  c.className = 'xg-bchk ' + who + ' xg-bgfly';
  c.style.width = fromRect.width + 'px'; c.style.height = fromRect.height + 'px';
  c.style.left = fromRect.left + 'px'; c.style.top = fromRect.top + 'px';
  document.body.appendChild(c);
  const dx = toRect.left - fromRect.left, dy = toRect.top - fromRect.top;
  const lift = Math.min(72, Math.max(34, Math.hypot(dx, dy) * 0.28));
  const anim = c.animate([
    {transform: 'translate(0,0) scale(1)', offset: 0},
    {transform: `translate(${dx * 0.5}px,${dy * 0.5 - lift}px) scale(1.18)`, offset: 0.55},
    {transform: `translate(${dx}px,${dy}px) scale(1)`, offset: 1},
  ], {duration: 640, delay: delay || 0, easing: 'cubic-bezier(.45,.05,.35,1)', fill: 'backwards'});
  anim.onfinish = () => c.remove();
  setTimeout(() => c.remove(), 1400);
}
function bgCapture(pts, bar, p, m) {
  const src = bgCheckerRect(m.from === 'bar'
    ? `.xg-bbar .xg-bchk.${p === 0 ? 'w' : 'b'}`
    : `[data-pt="${m.from}"] .xg-bstack .xg-bchk`);
  let blot = null;
  if (typeof m.to === 'number' && ((p === 0 && pts[m.to] === -1) || (p === 1 && pts[m.to] === 1)))
    blot = bgCheckerRect(`[data-pt="${m.to}"] .xg-bstack .xg-bchk`);
  return {src, blot};
}
function bgAnimateMove(p, m, cap) {
  if (!cap || reducedMotion()) return;
  const who = p === 0 ? 'w' : 'b';
  const destSel = m.to === 'off'
    ? (p === 0 ? '.xg-btray>div:last-child .xg-bchk' : '.xg-btray>div:first-child .xg-bchk')
    : `[data-pt="${m.to}"] .xg-bstack .xg-bchk`;
  const els = document.querySelectorAll('#xg-stage ' + destSel);
  const dest = els[els.length - 1];
  if (dest && cap.src) {
    dest.classList.add('desthide');
    setTimeout(() => dest.classList.remove('desthide'), 680);
    bgFly(cap.src, dest.getBoundingClientRect(), who, 0);
  }
  if (cap.blot) { /* hit blot flies to the bar */
    const barEls = document.querySelectorAll('#xg-stage .xg-bbar .xg-bchk.' + (p === 0 ? 'b' : 'w'));
    const barEl = barEls[barEls.length - 1];
    if (barEl) {
      barEl.classList.add('desthide');
      setTimeout(() => barEl.classList.remove('desthide'), 840);
      bgFly(cap.blot, barEl.getBoundingClientRect(), p === 0 ? 'b' : 'w', 140);
    }
  }
}
function bgRoll(p) {
  const G = cur.G;
  if (!G || G.movesLeft.length) return;
  sfx('tap'); haptic('light');
  if (G.opening) {
    const a = 1 + rand(6), b = 1 + rand(6);
    G.dice = [a, b];
    if (a === b) {
      G.msg = '🎲 ' + fa(a) + '–' + fa(b) + ' مساوی! دوباره تاس بنداز';
      drawLocal(); tumbleDice(a, false, 0); tumbleDice(b, false, 1); return;
    }
    G.opening = false; G.turn = a > b ? 0 : 1; G.movesLeft = [a, b]; G._lastTo = null;
    G.msg = '🎲 ' + fa(a) + '–' + fa(b) + ' — ' + (G.turn === 0 ? 'تو شروع می‌کنی' : 'حریف شروع می‌کنه');
    drawLocal(); tumbleDice(a, false, 0); tumbleDice(b, false, 1);
    if (!bgLegalFirstMoves(G.turn).length) {
      later(() => {
        G.movesLeft = []; G.dice = []; G.turn = 1 - G.turn; drawLocal();
        if (G.turn === 1) later(() => bgRoll(1), 900);
      }, 1100);
      return;
    }
    if (G.turn === 1) later(bgBotMove, 1000);
    return;
  }
  if (G.turn !== p) return;
  const a = 1 + rand(6), b = 1 + rand(6);
  G.dice = [a, b]; G.movesLeft = a === b ? [a, a, a, a] : [a, b];
  G.msg = ''; G._lastTo = null; cur.bgSel = null;
  drawLocal(); tumbleDice(a, false, 0); later(() => tumbleDice(b, false, 1), 160);
  if (!bgLegalFirstMoves(p).length) {
    G.msg = '🚫 حرکتی نداری!';
    drawLocal();
    later(() => {
      G.movesLeft = []; G.dice = []; G.turn = 1 - p; drawLocal();
      if (G.turn === 1) later(() => bgRoll(1), 800);
    }, 1000);
    return;
  }
  if (p === 1) later(bgBotMove, 1000);
}
function bgBotMove() {
  const G = cur.G;
  if (!G || G.turn !== 1) return;
  if (G.off.b >= 15) { endLocal(1); return; }
  const moves = bgLegalFirstMoves(1);
  if (!moves.length || !G.movesLeft.length) {
    G.movesLeft = []; G.dice = []; G.turn = 0; drawLocal(); return;
  }
  const scored = moves.map(m => {
    let s = Math.random() * 3;
    if (m.to === 'off') s += 30;
    if (m.from === 'bar') s += 20;
    if (m.to !== 'off' && G.pts[m.to] === 1) s += 25;   /* hit */
    if (m.to !== 'off' && G.pts[m.to] === -1) s += 12;  /* make point */
    if (m.to !== 'off' && m.to >= 18) s += 6;
    return {m, s};
  }).sort((a, b) => b.s - a.s);
  const cap = bgCapture(G.pts, G.bar, 1, scored[0].m);
  bgApplyMove(1, scored[0].m); drawLocal(); bgAnimateMove(1, scored[0].m, cap);
  sfx('pop');
  if (G.off.b >= 15) { later(() => endLocal(1), 500); return; }
  later(bgBotMove, 900);
}
function bgUserMove(m) {
  const G = cur.G;
  const cap = bgCapture(G.pts, G.bar, 0, m);
  bgApplyMove(0, m); cur.bgSel = null; drawLocal(); bgAnimateMove(0, m, cap);
  sfx('pop');
  if (G.off.u >= 15) { later(() => endLocal(0), 500); return; }
  if (!G.movesLeft.length || !bgLegalFirstMoves(0).length) {
    later(() => {
      G.movesLeft = []; G.dice = []; G.turn = 1; drawLocal();
      later(() => bgRoll(1), 700);
    }, 700);
  }
}

/* ============================================================ online rooms
   POST /api/x/room/create {game,count,mode}   mode: 'bot'|'humans'|'mixed'
   POST /api/x/room/join {code}   POST /api/x/room/leave {code}
   POST /api/x/room/start {code}  POST /api/x/room/fill {code}
   GET  /api/x/room/state?code=CODE
   POST /api/x/room/action {code, action:{type,...}}
   Responses may be the room itself or {room}; both are unwrapped. */
const unwrapRoom = r => {
  const room = (r && (r.room || r.state || r)) || null;
  /* server mench encoding: 51..55 home column, 56 finished;
     local renderer: 51..56 home column, 57 finished */
  if (room && room.game === 'mench' && room.game_state && room.game_state.pawns) {
    room.game_state = {...room.game_state,
      pawns: room.game_state.pawns.map(ts => ts.map(v => v >= 56 ? 57 : v))};
  }
  return room;
};
const isRoom = r => !!(r && (r.code != null) && (r.seats || r.game_state || r.status));
function playersFromRoom(room) {
  const seats = (room.seats || []).slice().sort((a, b) => a.seat - b.seat);
  const max = room.max || seats.length;
  const out = [];
  for (let i = 0; i < max; i++) {
    const s = seats.find(x => x.seat === i) || {seat: i, kind: 'waiting', name: null, me: false};
    out.push({seat: i, kind: s.kind || 'waiting', me: !!s.me, user_id: s.user_id,
      name: s.name || (s.kind === 'bot' ? 'ربات ' + fa(i) : s.kind === 'waiting' ? 'منتظر…' : 'بازیکن ' + fa(i + 1))});
  }
  return out;
}
function waitingHTML(room, ctx) {
  const link = 'https://t.me/NoirInboxBot?start=room' + room.code;
  const waiting = ctx.players.some(p => p.kind === 'waiting');
  const iAmHost = ctx.mySeat >= 0 && (room.host_id == null
    ? ctx.mySeat === 0
    : String(ctx.players[ctx.mySeat].user_id) === String(room.host_id));
  const modeLbl = {bot: '🤖 با ربات', humans: '👥 با آدم واقعی', mixed: '👥🤖 ترکیبی'}[room.mode] || room.mode || '';
  return `<div class="xg-card xg-gamecard">
    <p class="xg-small" style="margin:0">🏠 کد اتاق: <b class="xg-code">${esc(room.code)}</b>
      <span class="xg-badge">${esc(modeLbl)}</span></p>
    <div class="xg-row" style="margin-top:10px">
      <input class="xg-input xg-grow" id="xg-invite" readonly value="${esc(link)}"
        style="font-size:11px;direction:ltr;text-align:left">
      <button class="xg-btn" data-act="xg-copy-invite">📋 کپی لینک دعوت</button>
    </div>
    <div style="margin:8px 0">${ctx.players.map((p, i) =>
      `<div class="xg-seatrow"><span class="xg-small">
        <span class="xg-tok" style="background:${PCOLORS[i % 6]}">${fa(i + 1)}</span>
        ${p.kind === 'waiting' ? '⏳' : p.kind === 'bot' ? '🤖' : '👤'} ${esc(p.name)}${p.me ? ' (تو)' : ''}
        ${room.host_id != null && String(p.user_id) === String(room.host_id) ? ' 👑' : ''}
      </span><span class="xg-small xg-muted">${p.kind === 'waiting' ? 'منتظر بازیکن…' : p.kind === 'bot' ? 'ربات' : 'آماده'}</span></div>`).join('')}
    </div>
    ${waiting ? '<p class="xg-small xg-muted">⏳ منتظر بازیکن‌ها… لینک دعوت رو بفرست برای دوستات.</p>' : ''}
    ${iAmHost ? `<div class="xg-row" style="margin-top:8px">
        <button class="xg-btn primary xg-grow" data-act="xg-start-room" ${waiting ? 'disabled' : ''}>▶️ شروع بازی</button>
        ${waiting && room.mode !== 'humans'
          ? '<button class="xg-btn xg-grow" data-act="xg-fill-room">🤖 بقیه رو با ربات پر کن</button>' : ''}
      </div>`
      : '<p class="xg-small xg-muted">منتظر شروع بازی توسط سازنده‌ی اتاق…</p>'}
  </div>${logHTML(ctx)}`;
}
function renderOnline() {
  const room = cur.room;
  if (!room) return;
  const st = room.game_state || {};
  const ctx = {players: cur.players, mySeat: cur.mySeat, turn: room.turn,
    online: true, bgSel: cur.bgSel, collect: cur.collect, newTrick: cur.newTrick,
    log: room.log || []};
  const title = gameDef(room.game) ? gameDef(room.game).emo + ' ' + gameDef(room.game).name
    : '🎮 ' + room.game;
  if (room.status === 'waiting' || !room.game_state) {
    setView(title, waitingHTML(room, ctx), {restartLabel: 'اتاق جدید'});
    return;
  }
  let banner = '';
  if (room.status === 'done') {
    const iWon = room.winner_seat != null ? room.winner_seat === cur.mySeat
      : room.winner_team != null && cur.mySeat >= 0 &&
        (room.game === 'hokm' && cur.players.length === 4
          ? room.winner_team === cur.mySeat % 2 : room.winner_team === cur.mySeat);
    const wName = room.winner_seat != null ? playerName(room.winner_seat)
      : room.winner_team != null ? 'تیم ' + fa(room.winner_team + 1) : '';
    banner = `<div class="xg-winbanner">${iWon ? '🎉 بردی!' : '🏆 ' + esc(wName) + ' برد'}
      <div class="xg-row" style="justify-content:center;margin-top:10px">
        <button class="xg-btn primary" data-act="xg-restart">🔄 اتاق جدید</button>
        <button class="xg-btn" data-act="xg-back">برگرد</button>
      </div></div>`;
    const key = room.code + ':' + room.winner_seat + ':' + room.winner_team;
    if (iWon && cur.confettiKey !== key) {
      cur.confettiKey = key;
      later(() => { confetti(); sfx('win'); haptic('success'); }, 60);
    }
  }
  setView(title, banner + RENDERERS[room.game](st, ctx), {restartLabel: 'اتاق جدید'});
  cur.newTrick = null;
}

/* --- transition animations between polled states --- */
function inferBgMoves(prevSt, st) {
  if (!prevSt || !st || !prevSt.points || !st.points) return [];
  const moves = [];
  for (let seat = 0; seat < 2; seat++) {
    const cnt = pts => pts.map(v => seat === 0 ? Math.max(v, 0) : Math.max(-v, 0));
    const before = cnt(prevSt.points), after = cnt(st.points);
    const froms = [], tos = [];
    for (let i = 0; i < 24; i++) {
      for (let k = 0; k < before[i] - after[i]; k++) froms.push(i);
      for (let k = 0; k < after[i] - before[i]; k++) tos.push(i);
    }
    const barB = (prevSt.bar || [0, 0])[seat], barA = (st.bar || [0, 0])[seat];
    const offB = (prevSt.off || [0, 0])[seat], offA = (st.off || [0, 0])[seat];
    for (let k = 0; k < barB - barA; k++) froms.push('bar');
    for (let k = 0; k < offA - offB; k++) tos.push('off');
    /* a checker of mine appearing on the bar = I was hit; not my move */
    froms.slice(0, tos.length).forEach((from, i) => moves.push({seat, from, to: tos[i]}));
  }
  return moves.slice(0, 4);
}
function animatePawnPath(el, coords, stepMs) {
  if (!el || coords.length < 2 || reducedMotion()) return;
  let i = 0;
  el.style.transition = 'none';
  el.style.left = coords[0][0] + '%'; el.style.top = coords[0][1] + '%';
  void el.offsetWidth;
  const step = () => {
    i++;
    if (i >= coords.length) { el.classList.remove('hop'); return; }
    el.style.transition = `left ${stepMs}ms cubic-bezier(.45,.05,.35,1),top ${stepMs}ms cubic-bezier(.45,.05,.35,1)`;
    el.classList.remove('hop'); void el.offsetWidth; el.classList.add('hop');
    el.style.left = coords[i][0] + '%'; el.style.top = coords[i][1] + '%';
    later(step, stepMs);
  };
  later(step, 60);
}
function applyRoom(room, opts) {
  opts = opts || {};
  if (!cur || cur.kind !== 'online' || !isRoom(room)) return;
  const sig = JSON.stringify(room);
  if (!opts.force && sig === cur.sig) return;
  if (opts.fromPoll && cur.animUntil && Date.now() < cur.animUntil) {
    cur.pendingRoom = room;
    later(() => {
      if (cur && cur.pendingRoom) { const r = cur.pendingRoom; cur.pendingRoom = null; applyRoom(r, {}); }
    }, cur.animUntil - Date.now() + 30);
    return;
  }
  const prev = cur.room, prevSt = prev && prev.game_state, st = room.game_state || {};
  const prevPawns = pawnPos();
  const bgMoves = room.game === 'backgammon' ? inferBgMoves(prevSt, st) : [];
  const bgCaps = bgMoves.map(m => bgCapture(prevSt.points, prevSt.bar, m.seat, m));

  cur.room = room; cur.sig = sig; cur.game = room.game;
  cur.count = room.max || (room.seats || []).length;
  cur.mode = room.mode || cur.mode;
  cur.players = playersFromRoom(room);
  const mine = cur.players.find(p => p.me);
  cur.mySeat = mine ? mine.seat : -1;

  /* حکم: new trick cards animate in; a finished trick sweeps to the pile */
  cur.newTrick = null;
  if (room.game === 'hokm' && prevSt) {
    const prevKeys = new Set((prevSt.trick || []).map(x => x.seat + ':' + cardKey(x.card)));
    const fresh = (st.trick || []).filter(x => !prevKeys.has(x.seat + ':' + cardKey(x.card)));
    if (fresh.length) cur.newTrick = new Set(fresh.map(x => x.seat + ':' + cardKey(x.card)));
    const lt = st.last_trick;
    if (lt && !(st.trick || []).length) {
      const key = lt.winner + ':' + (lt.cards || []).map(x => x.seat + cardKey(x.card)).join(',');
      if (key !== cur.collectKey) {
        cur.collectKey = key;
        cur.collect = {cards: lt.cards || [], winner: lt.winner};
        cur.animUntil = Date.now() + 1750;
        later(() => {
          const tz = $('#xg-trickzone');
          if (tz && !reducedMotion()) {
            tz.classList.add('lineup');
            tz.querySelectorAll('.xg-trickcard').forEach(el => el.classList.add('flip'));
            const team = cur.players.length === 4 ? lt.winner % 2 : lt.winner;
            const target = (st.collector || [])[team] != null ? st.collector[team] : lt.winner;
            const rel = (target - cur.mySeat + cur.players.length) % cur.players.length;
            later(() => tz.classList.add('to' + rel), 700);
          }
        }, 750);
        later(() => { cur.collect = null; if (cur && cur.kind === 'online') renderOnline(); }, 1750);
      }
    } else if ((st.trick || []).length) cur.collect = null;
  }

  renderOnline();

  /* dice tumble on a fresh roll */
  if (prevSt && room.status === 'playing') {
    if ((room.game === 'mench' || room.game === 'snakes') &&
        st.last_roll != null && st.last_roll !== prevSt.last_roll)
      tumbleDice(st.last_roll, st.last_roll === 6);
    if (room.game === 'backgammon' && JSON.stringify(st.dice || []) !== JSON.stringify(prevSt.dice || []) &&
        (st.dice || []).length) {
      tumbleDice(st.dice[0], false, 0);
      if (st.dice[1] != null) later(() => tumbleDice(st.dice[1], false, 1), 160);
    }
  }
  /* pawn hop cell-by-cell (منچ / مار و پله), FLIP otherwise */
  let hopped = false;
  if (prevSt && room.status === 'playing' && !reducedMotion()) {
    if (room.game === 'snakes' && prevSt.pos && st.pos) {
      st.pos.forEach((pos, p) => {
        const from = prevSt.pos[p] || 0;
        if (pos === from || !pos) return;
        const el = document.querySelector(`#xg-stage [data-pawn="${p}"]`);
        if (!el) return;
        const ox = (p % 3 - 1) * 2.4, oy = (Math.floor(p / 3) - .5) * 3;
        const shift = ([x, y]) => [x + ox, y + oy];
        if (pos > from && pos - from <= 6) {
          const coords = [];
          for (let n = Math.max(from, 1); n <= pos; n++) coords.push(shift(slXY(n)));
          if (from === 0) coords.unshift(shift(slXY(1)));
          animatePawnPath(el, coords, 340);
          cur.animUntil = Date.now() + coords.length * 340 + 120;
          hopped = true;
        } else { /* snake / ladder glide */
          const [x0, y0] = shift(slXY(Math.max(from, 1)));
          el.style.transition = 'none'; el.style.left = x0 + '%'; el.style.top = y0 + '%';
          void el.offsetWidth;
          el.style.transition = 'left .95s ease-in-out,top .95s ease-in-out';
          const [x1, y1] = shift(slXY(pos));
          requestAnimationFrame(() => { el.style.left = x1 + '%'; el.style.top = y1 + '%'; });
          cur.animUntil = Date.now() + 1000;
          hopped = true;
        }
      });
    }
    if (room.game === 'mench' && prevSt.pawns && st.pawns) {
      st.pawns.forEach((ts, p) => ts.forEach((rel, ti) => {
        const from = (prevSt.pawns[p] || [])[ti];
        if (from == null || rel === from) return;
        const el = document.querySelector(`#xg-stage [data-pawn="${p}-${ti}"]`);
        if (!el) return;
        if (from >= 0 && rel > from && rel - from <= 6) {
          const coords = [];
          for (let r = from; r <= rel; r++) coords.push(menchXY(p, r, ti));
          animatePawnPath(el, coords, 275);
          cur.animUntil = Date.now() + coords.length * 275 + 120;
          hopped = true;
        }
      }));
    }
  }
  if (!hopped) flipPawns(prevPawns);
  /* checker flight (تخته‌نرد) */
  bgMoves.forEach((m, i) => later(() => bgAnimateMove(m.seat, m, bgCaps[i]), i * 220));
}
async function pollOnce() {
  if (!cur || cur.kind !== 'online' || !cur.room) return;
  try {
    const room = unwrapRoom(await api('/api/x/room/state?code=' + encodeURIComponent(cur.room.code)));
    if (isRoom(room)) applyRoom(room, {fromPoll: true});
  } catch (e) {
    if (e && (e.status === 404 || e.status === 410)) {
      toast('این اتاق دیگه وجود نداره.');
      close();
    }
  }
}
function startPoll() {
  if (pollTimer) clearInterval(pollTimer);
  pollTimer = setInterval(pollOnce, 2000);
}
async function enterRoom(request, game, count, mode) {
  if (isDemo()) { toast('برای بازی آنلاین، مینی‌اپ رو از داخل ربات تلگرام باز کن.'); return false; }
  stopTimers();
  cur = {kind: 'online', game, count, mode, room: null, players: [], mySeat: -1,
    bgSel: null, collect: null, collectKey: '', confettiKey: '', sig: '', animUntil: 0};
  setView(gameDef(game) ? gameDef(game).emo + ' ' + gameDef(game).name : '🎮 بازی آنلاین',
    '<div class="xg-card" style="text-align:center">در حال وصل شدن به اتاق…</div>',
    {top: true, restartLabel: 'اتاق جدید'});
  try {
    const room = unwrapRoom(await request());
    if (!isRoom(room)) throw new Error('پاسخ سرور کامل نبود. دوباره امتحان کن.');
    applyRoom(room, {force: true});
    startPoll();
    return true;
  } catch (e) {
    toast(e.message || 'ارتباط با سرور برقرار نشد.');
    cur = null;
    document.body.classList.remove('in-game');
    if (noir().go) noir().go('arcade');
    return false;
  }
}
const createOnline = (game, count, mode) => enterRoom(
  () => api('/api/x/room/create', 'POST', {game, count, mode}), game, count, mode);
const joinOnline = code => enterRoom(
  () => api('/api/x/room/join', 'POST', {code}), null, null, null);
async function roomCall(path, body) {
  if (!cur || cur.kind !== 'online' || !cur.room || busy) return;
  busy = true;
  try {
    const room = unwrapRoom(await api(path, 'POST', body));
    if (isRoom(room)) applyRoom(room, {force: true});
    else await pollOnce();
  } catch (e) { toast(e.message || 'خطا در ارتباط با سرور'); haptic('error'); }
  finally { busy = false; }
}
const sendAction = action => roomCall('/api/x/room/action',
  {code: cur.room.code, action});

/* ============================================================ offline games
   The test file's six quick games, full-screen, with restart + back. */
function startOffline(id) {
  stopTimers();
  const def = OFF_GAMES.find(g => g[0] === id);
  if (!def) return;
  cur = {kind: 'offline', game: id, off: {}};
  ({memory: offMemory, reaction: offReaction, guess: offGuess,
    rps: offRps, snake: offSnake, dice: offDice}[id])();
}
function offView(body) {
  const def = OFF_GAMES.find(g => g[0] === cur.game);
  setView(def[1] + ' ' + def[2], body);
}
function offMemory() {
  const em = ['🦊', '🐺', '🦉', '🐉', '👑', '💎', '🌙', '🔥'];
  const o = cur.off = {cards: [...em, ...em].sort(() => Math.random() - .5),
    open: [], done: new Set(), moves: 0, lock: false};
  const draw = () => offView(
    `<div class="xg-memgrid">${o.cards.map((c, i) =>
      `<button class="xg-btn" data-act="xg-off-memory" data-i="${i}" style="font-size:20px;padding:12px 0">${o.done.has(i) || o.open.includes(i) ? c : '❓'}</button>`).join('')}</div>
     <p class="xg-small xg-muted">حرکت‌ها: ${fa(o.moves)}${o.done.size === 16 ? ' • 🎉 همه رو پیدا کردی!' : ''}</p>`);
  o.draw = draw; draw();
}
function offMemoryTap(i) {
  const o = cur.off;
  if (o.lock || o.done.has(i) || o.open.includes(i)) return;
  o.open.push(i); sfx('tap');
  if (o.open.length === 2) {
    o.moves++;
    if (o.cards[o.open[0]] === o.cards[o.open[1]]) {
      o.done.add(o.open[0]); o.done.add(o.open[1]); o.open = [];
      sfx('good');
      if (o.done.size === 16) { confetti(); sfx('win'); haptic('success'); }
    } else {
      o.lock = true; o.draw();
      later(() => { o.open = []; o.lock = false; o.draw(); }, 650);
      return;
    }
  }
  o.draw();
}
function offReaction() {
  const o = cur.off = {state: 'wait', t0: 0, timer: null, msg: 'شروع — سبز که شد بزن'};
  o.draw = () => offView(
    `<button class="xg-btn primary block" data-act="xg-off-reaction" style="padding:26px 0;font-size:17px;min-height:96px">${esc(o.msg)}</button>`);
  o.draw();
}
function offReactionTap() {
  const o = cur.off;
  if (o.state === 'wait') {
    o.state = 'arm'; o.msg = '⏳… صبر کن'; o.draw();
    o.timer = later(() => { o.state = 'go'; o.t0 = Date.now(); o.msg = '🟢 بزن!'; o.draw(); },
      900 + Math.random() * 2200);
  } else if (o.state === 'arm') {
    clearTimeout(o.timer); o.state = 'wait'; o.msg = '😅 زود بود! دوباره'; o.draw(); sfx('bad');
  } else if (o.state === 'go') {
    const ms = Date.now() - o.t0;
    o.state = 'wait';
    o.msg = '⚡ ' + fa(ms) + ' میلی‌ثانیه — دوباره بزن';
    o.draw(); sfx('good'); haptic('success');
    if (ms < 300) confetti();
  }
}
function offGuess() {
  const o = cur.off = {target: 1 + rand(100), tries: 0, msg: ''};
  o.draw = () => offView(
    `<p class="xg-small">یه عدد بین ۱ تا ۱۰۰ حدس بزن</p>
     <div class="xg-row"><input class="xg-input xg-grow" id="xg-guess-in" type="number" min="1" max="100"
       inputmode="numeric" placeholder="؟" style="text-align:center">
     <button class="xg-btn primary" data-act="xg-off-guess">حدس بزن</button></div>
     <p class="xg-small xg-muted">${esc(o.msg)}</p>`);
  o.draw();
}
function offGuessTap() {
  const o = cur.off, el = $('#xg-guess-in');
  const v = el ? +el.value : 0;
  if (!v) return;
  o.tries++;
  if (v === o.target) {
    o.msg = '🎉 درست بود! با ' + fa(o.tries) + ' حدس. یه عدد جدید انتخاب شد.';
    o.target = 1 + rand(100); o.tries = 0;
    confetti(); sfx('win'); haptic('success');
  } else o.msg = v < o.target ? '⬆️ بزرگ‌تره' : '⬇️ کوچیک‌تره';
  o.draw();
}
function offRps() {
  const o = cur.off = {score: 0, msg: ''};
  o.draw = () => offView(
    `<div class="xg-row">${['✊', '✋', '✌️'].map((e, i) =>
      `<button class="xg-btn" data-act="xg-off-rps" data-i="${i}" style="font-size:24px;flex:1;min-height:64px">${e}</button>`).join('')}</div>
     <p class="xg-small xg-muted">${esc(o.msg)} امتیاز: ${fa(o.score)}</p>`);
  o.draw();
}
function offRpsTap(meIdx) {
  const o = cur.off, bot = rand(3), em = ['✊', '✋', '✌️'];
  let m = em[meIdx] + ' در برابر ' + em[bot] + ' — ';
  if (meIdx === bot) m += '🤝 مساوی';
  else if ((meIdx - bot + 3) % 3 === 1) { o.score++; m += '🎉 بردی'; sfx('good'); }
  else { m += '😅 باختی'; sfx('bad'); }
  o.msg = m; o.draw();
}
function offSnake() {
  const N = 12;
  const o = cur.off = {N, snake: [[5, 5], [4, 5], [3, 5]], dir: [1, 0],
    food: [8, 5], alive: true};
  o.place = () => {
    do { o.food = [rand(N), rand(N)]; }
    while (o.snake.some(s => s[0] === o.food[0] && s[1] === o.food[1]));
  };
  o.draw = () => {
    let cells = '';
    for (let y = 0; y < N; y++) for (let x = 0; x < N; x++) {
      const isS = o.snake.some(s => s[0] === x && s[1] === y);
      const isF = o.food[0] === x && o.food[1] === y;
      cells += `<div class="xg-cell" ${isS ? 'style="background:#16a34a"' : ''}>${isF ? '🍎' : isS ? '🟩' : ''}</div>`;
    }
    offView(`<div class="xg-snakegrid">${cells}</div>
      <p class="xg-small xg-muted">امتیاز: ${fa(o.snake.length - 3)}${o.alive ? '' : ' 💀 بازی تموم شد — شروع دوباره رو بزن'}</p>
      <div class="xg-movebtns">
        <button class="xg-btn" data-act="xg-off-snake-dir" data-d="0,-1">⬆️</button>
        <button class="xg-btn" data-act="xg-off-snake-dir" data-d="-1,0">⬅️</button>
        <button class="xg-btn" data-act="xg-off-snake-dir" data-d="1,0">➡️</button>
        <button class="xg-btn" data-act="xg-off-snake-dir" data-d="0,1">⬇️</button>
      </div>`);
  };
  o.step = () => {
    if (!o.alive) return;
    const head = [o.snake[0][0] + o.dir[0], o.snake[0][1] + o.dir[1]];
    if (head[0] < 0 || head[1] < 0 || head[0] >= N || head[1] >= N ||
        o.snake.some(s => s[0] === head[0] && s[1] === head[1])) {
      o.alive = false; sfx('lose'); o.draw(); return;
    }
    o.snake.unshift(head);
    if (head[0] === o.food[0] && head[1] === o.food[1]) { o.place(); sfx('pop'); }
    else o.snake.pop();
    o.draw();
  };
  o.draw();
  every(o.step, 260);
}
function offDice() {
  const o = cur.off = {round: 0, me: 0, bot: 0, msg: '', a: null, b: null};
  o.draw = () => offView(
    `<p class="xg-small">امتیاز: تو ${fa(o.me)} — ربات ${fa(o.bot)} (دور ${fa(o.round)} از ۵)</p>
     <div class="xg-row" style="justify-content:center;gap:18px;margin:14px 0">
       <span style="text-align:center">${dieHTML(o.a || 1)}<div class="xg-small xg-muted">تو</div></span>
       <span style="text-align:center">${dieHTML(o.b || 1)}<div class="xg-small xg-muted">ربات</div></span>
     </div>
     <button class="xg-btn primary block" data-act="xg-off-dice">🎲 تاس بنداز</button>
     <p class="xg-small xg-muted">${esc(o.msg)}</p>`);
  o.draw();
}
function offDiceTap() {
  const o = cur.off;
  o.a = 1 + rand(6); o.b = 1 + rand(6); o.round++;
  if (o.a > o.b) o.me++; else if (o.b > o.a) o.bot++;
  let msg = '🎲 ' + fa(o.a) + ' در برابر ' + fa(o.b);
  if (o.round >= 5) {
    if (o.me > o.bot) { msg += ' 🎉 بردی!'; confetti(); sfx('win'); }
    else if (o.bot > o.me) { msg += ' 😅 ربات برد'; sfx('lose'); }
    else msg += ' 🤝 مساوی';
    o.round = 0; o.me = 0; o.bot = 0;
  }
  o.msg = msg; o.draw();
  tumbleDice(o.a, o.a === 6, 0);
  later(() => tumbleDice(o.b, o.b === 6, 1), 140);
}

/* ============================================================ open / close */
function open(gameId, opts) {
  opts = opts || {};
  const id = String(gameId || '').replace(/^off-/, '');
  if (OFF_GAMES.some(g => g[0] === id) && !gameDef(id)) { startOffline(id); return; }
  const def = gameDef(id);
  if (!def) { toast('این بازی پیدا نشد.'); return; }
  const count = def.counts.includes(+opts.count) ? +opts.count : def.def;
  const mode = opts.mode || 'bot';
  if (mode === 'humans' || mode === 'mixed') createOnline(id, count, mode);
  else startLocal(id, count);
  window.scrollTo(0, 0);
}
async function close() {
  const leaving = cur && cur.kind === 'online' && cur.room && !isDemo()
    ? api('/api/x/room/leave', 'POST', {code: cur.room.code}).catch(() => {})
    : null;
  stopTimers();
  cur = null;
  document.body.classList.remove('in-game');
  if (leaving) await Promise.race([leaving, new Promise(r => setTimeout(r, 1200))]);
  if (noir().go) noir().go('arcade');
  else if (noir().render) noir().render();
}
async function restart() {
  if (!cur) return;
  if (cur.kind === 'offline') { startOffline(cur.game); return; }
  if (cur.kind === 'local') { startLocal(cur.game, cur.count); return; }
  /* online: no restart endpoint in the contract — leave and open a fresh
     room with the same settings */
  const {game, count, mode} = cur;
  const code = cur.room && cur.room.code;
  stopTimers();
  if (code && !isDemo())
    await Promise.race([api('/api/x/room/leave', 'POST', {code}).catch(() => {}),
      new Promise(r => setTimeout(r, 1200))]);
  createOnline(game, count || (gameDef(game) || {}).def || 2, mode || 'mixed');
}

/* ============================================================ actions */
async function handle(act, d, el) {
  d = d || (el && el.dataset) || {};
  const a = String(act || '').replace(/^xg-/, '');
  haptic('select');
  switch (a) {
    case 'create': {
      const def = gameDef(d.id);
      if (!def) return;
      const countEl = $('#xg-count-' + def.id), modeEl = $('#xg-mode-' + def.id);
      open(def.id, {count: countEl ? +countEl.value : def.def,
        mode: modeEl ? modeEl.value : 'bot'});
      return;
    }
    case 'join': {
      const input = $('#xg-join-code');
      const code = (d.code || (input && input.value) || '').trim();
      if (!code) { toast('کد اتاق رو وارد کن.'); return; }
      joinOnline(code);
      return;
    }
    case 'off': startOffline(d.id); window.scrollTo(0, 0); return;
    case 'back': close(); return;
    case 'restart': restart(); return;
    case 'copy-invite': {
      const input = $('#xg-invite');
      const link = input ? input.value
        : 'https://t.me/NoirInboxBot?start=room' + (cur && cur.room ? cur.room.code : '');
      try {
        await navigator.clipboard.writeText(link);
        toast('📋 لینک دعوت کپی شد');
      } catch {
        if (input) { input.select(); }
        toast(link);
      }
      return;
    }
    case 'start-room':
      if (cur && cur.room) roomCall('/api/x/room/start', {code: cur.room.code});
      return;
    case 'fill-room':
      if (cur && cur.room) roomCall('/api/x/room/fill', {code: cur.room.code});
      return;
    case 'roll':
      if (!cur) return;
      if (cur.kind === 'online') sendAction({type: 'roll'});
      else if (cur.game === 'mench') menchRoll(0);
      else if (cur.game === 'snakes') slRoll(0);
      else if (cur.game === 'backgammon') bgRoll(0);
      return;
    case 'pawn': { /* منچ movable pawn */
      if (!cur) return;
      const ti = +d.pawnIdx;
      if (cur.kind === 'online') sendAction({type: 'move', pawn: ti});
      else {
        const m = cur.G.movable.find(x => x.ti === ti);
        if (m && cur.G.turn === 0) menchApply(0, m);
      }
      return;
    }
    case 'trump':
      if (!cur) return;
      if (cur.kind === 'online') sendAction({type: 'trump', suit: d.suit});
      else if (cur.G.phase === 'trump' && cur.G.hakem === 0) {
        cur.G.trump = d.suit;
        dealHokmRest(); drawLocal();
        if (cur.G.phase === 'play') hokmBotTurn();
        if (cur.G.phase === 'draw' && cur.G.drawTurn !== 0) later(hokmBotDraw, 900);
      }
      return;
    case 'draw':
      if (!cur) return;
      if (cur.kind === 'online') sendAction({type: 'draw', take: d.take === '1'});
      else if (cur.G.drawTurn === 0) hokmDrawChoice(d.take === '1');
      return;
    case 'card': {
      if (!cur) return;
      const key = d.suit + d.rank;
      if (cur.kind === 'online') {
        const st = cur.room.game_state || {};
        /* echo the exact tuple the server sent */
        const raw = (st.legal || []).find(c => cardKey(c) === key) ||
          (st.hand || []).find(c => cardKey(c) === key) || [d.suit, d.rank];
        sendAction({type: 'play', card: raw});
      } else {
        const G = cur.G;
        if (G.turn !== 0 || G.trick.length >= G.n) return;
        const card = G.hands[0].find(c => cardKey(c) === key);
        if (card && hokmLegal(0).includes(card)) hokmPlay(0, card);
      }
      return;
    }
    case 'next-hand':
      if (cur && cur.kind === 'local' && cur.G.phase === 'handEnd')
        startHokmHand(cur.G.nextHakem, cur.G.handNo + 1);
      return;
    case 'bg-pt': { /* تخته‌نرد: tap a from-point, then a highlighted destination */
      if (!cur || cur.game !== 'backgammon') return;
      const legal = cur.kind === 'online'
        ? ((cur.room.game_state || {}).legal || [])
        : (cur.G.turn === 0 ? bgLegalFirstMoves(0) : []);
      const pt = d.pt === 'bar' || d.pt === 'off' ? d.pt : +d.pt;
      if (cur.bgSel != null) {
        const m = legal.find(x => String(x.from) === String(cur.bgSel) &&
          String(x.to) === String(pt));
        if (m) { bgMove(m); return; }
      }
      cur.bgSel = legal.some(x => String(x.from) === String(pt))
        ? (String(cur.bgSel) === String(pt) ? null : pt) : null;
      if (cur.kind === 'online') renderOnline(); else drawLocal();
      return;
    }
    case 'bg-move': {
      if (!cur || cur.game !== 'backgammon') return;
      const from = d.from === 'bar' ? 'bar' : +d.from;
      const to = d.to === 'off' ? 'off' : +d.to;
      if (cur.kind === 'online') { cur.bgSel = null; sendAction({type: 'move', from, to}); }
      else {
        const m = bgLegalFirstMoves(0).find(x =>
          String(x.from) === String(from) && String(x.to) === String(to));
        if (m) bgUserMove(m);
      }
      return;
    }
    case 'off-memory': offMemoryTap(+d.i); return;
    case 'off-reaction': offReactionTap(); return;
    case 'off-guess': offGuessTap(); return;
    case 'off-rps': offRpsTap(+d.i); return;
    case 'off-snake-dir': {
      const dir = String(d.d || '').split(',').map(Number);
      if (cur && cur.off && dir.length === 2 &&
          (dir[0] !== -cur.off.dir[0] || dir[1] !== -cur.off.dir[1]))
        cur.off.dir = dir;
      return;
    }
    case 'off-dice': offDiceTap(); return;
  }
}
function bgMove(m) {
  if (cur.kind === 'online') {
    cur.bgSel = null;
    sendAction({type: 'move', from: m.from, to: m.to});
  } else bgUserMove(m);
}

/* ============================================================ deep link
   Invite link https://t.me/NoirInboxBot?start=roomCODE: the bot does not
   parse the start param, the miniapp receives it as Telegram start_param
   (tg.initDataUnsafe.start_param) or ?startapp=roomCODE in the URL. */
function deepLinkCode() {
  const candidates = [];
  try {
    const tg = window.Telegram && window.Telegram.WebApp;
    if (tg && tg.initDataUnsafe && tg.initDataUnsafe.start_param)
      candidates.push(tg.initDataUnsafe.start_param);
  } catch { /* noop */ }
  try {
    const q = new URLSearchParams(location.search);
    candidates.push(q.get('startapp'), q.get('start_param'), q.get('start'));
    const h = new URLSearchParams(location.hash.replace(/^#/, ''));
    candidates.push(h.get('tgWebAppStartParam'), h.get('startapp'), h.get('start_param'));
  } catch { /* noop */ }
  for (const c of candidates) {
    if (!c) continue;
    const m = String(c).trim().match(/^room(.+)$/i);
    const code = m ? m[1] : String(c).trim();
    if (/^[A-Za-z0-9_-]{3,32}$/.test(code)) return code;
  }
  return null;
}
async function init() {
  const code = deepLinkCode();
  if (!code || code === deepLinkTried) return false;
  /* wait for the shell to finish booting (api + profile) before joining */
  for (let i = 0; i < 40; i++) {
    if (noir().api && me()) break;
    await new Promise(r => setTimeout(r, 500));
  }
  if (!noir().api) return false;
  if (isDemo()) {
    toast('برای ورود به اتاق، مینی‌اپ رو از داخل ربات تلگرام باز کن.');
    return false;
  }
  deepLinkTried = code;
  toast('در حال ورود به اتاق ' + code + '…');
  return joinOnline(code);
}

window.NOIRG = {arcadeHTML, open, close, handle, init,
  join: joinOnline, create: createOnline};
/* auto-check the invite deep link on load (init() is also safe to call
   again from the shell after boot — it joins at most once per code) */
if (document.readyState === 'loading')
  document.addEventListener('DOMContentLoaded', () => init());
else init();
})();
