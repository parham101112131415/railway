/* سایه‌دونده: پلتفرمر سه مرحله‌ای */
(() => {
const T = 24, ROWS = 10, W = 360, H = 240;
const PW = 14, PH = 20;

function level(w, build) {
  const g = Array.from({length: ROWS}, () => Array(w).fill('.'));
  const L = {w, g, enemies: [], start: [2, 7], door: [w - 3, 7]};
  const set = (x, y, ch) => { if (x >= 0 && x < w && y >= 0 && y < ROWS) g[y][x] = ch; };
  build({
    ground(x1, x2) { for (let x = x1; x <= x2; x++) { set(x, 8, '#'); set(x, 9, '#'); } },
    block(x, y, len = 1, h = 1) { for (let i = 0; i < len; i++) for (let j = 0; j < h; j++) set(x + i, y + j, '#'); },
    coin(x, y) { set(x, y, 'c'); },
    coins(x, y, n) { for (let i = 0; i < n; i++) set(x + i, y, 'c'); },
    spike(x, y = 7) { set(x, y, '^'); },
    enemy(x, y = 7) { L.enemies.push([x, y]); },
    start(x, y = 7) { L.start = [x, y]; },
    door(x, y = 7) { L.door = [x, y]; },
  });
  return L;
}

const LEVELS = [
  () => level(64, a => {
    a.ground(0, 15); a.ground(18, 33); a.ground(36, 63);
    a.start(2); a.coins(5, 7, 3);
    a.block(8, 6, 3); a.coins(8, 5, 3); a.coins(16, 6, 2);
    a.spike(25); a.coins(22, 7, 2); a.enemy(28);
    a.block(30, 6, 3); a.coins(30, 5, 3); a.coins(34, 6, 2);
    a.block(42, 7, 2); a.block(45, 6, 2); a.block(48, 5, 2);
    a.coin(42, 6); a.coin(45, 5); a.coin(48, 4);
    a.enemy(54); a.spike(58); a.spike(59); a.door(62);
  }),
  () => level(88, a => {
    a.ground(0, 12); a.ground(15, 24); a.ground(28, 40); a.ground(43, 56); a.ground(59, 87);
    a.start(2); a.coins(4, 7, 3);
    a.block(9, 6, 2); a.coins(9, 5, 2); a.coins(13, 6, 2);
    a.spike(17); a.spike(18); a.enemy(22);
    a.block(26, 7, 1); a.coins(25, 6, 3);
    a.enemy(32); a.enemy(37); a.coins(33, 6, 3);
    a.block(46, 6, 2, 2); a.coins(46, 5, 2); a.enemy(50); a.coins(57, 6, 2);
    a.block(62, 6, 3); a.block(66, 4, 3); a.block(70, 6, 3);
    a.coins(62, 5, 3); a.coins(66, 3, 3); a.coins(70, 5, 3);
    a.spike(78); a.spike(79); a.enemy(82); a.door(86);
  }),
  () => level(110, a => {
    a.ground(0, 9); a.ground(12, 20); a.ground(23, 30); a.ground(33, 48); a.ground(51, 62); a.ground(65, 109);
    a.start(2); a.coins(4, 7, 2); a.coins(10, 6, 2);
    a.coins(14, 6, 2); a.enemy(18);
    a.coins(21, 6, 2);
    a.spike(27); a.coins(29, 7, 2);
    a.coins(31, 6, 2);
    a.spike(37); a.spike(38); a.enemy(43); a.enemy(46); a.coins(40, 6, 4);
    a.coins(49, 6, 2);
    a.spike(55); a.spike(56); a.enemy(60);
    a.coins(60, 6, 2); a.coins(63, 6, 2);
    a.block(68, 7, 2); a.block(71, 6, 2); a.block(74, 5, 2); a.block(77, 4, 2); a.coins(77, 3, 2);
    a.enemy(84); a.spike(86); a.enemy(89); a.spike(91); a.spike(92);
    a.block(94, 6, 3); a.coins(94, 5, 3); a.enemy(99); a.spike(102); a.door(106);
  }),
];

NOIR.registerGame({
  id: 'platform', name: 'سایه‌دونده', tag: 'اکشن', accent: '#b04dff',
  desc: 'سه مرحله پر از پرتگاه، تیغ و دشمن. سکه جمع کن، روی سر دشمن‌ها بپر و خودت رو به در برسون.',
  rules: ['دکمه‌های چپ و راست برای حرکت، دکمه‌ی پرش برای پریدن. هر چی بیشتر نگه داری، بلندتر می‌پری.', 'روی سر دشمن بپر تا حذف شه. برخورد از کنار یک جون ازت می‌گیره.', 'هر سکه ۵۰، هر دشمن ۱۰۰، هر مرحله ۳۰۰ و بونوس سرعت داره.'],
  diffs: ['۵ جون', '۳ جون', '۲ جون'], diffLabel: 'جون‌ها', defaultDiff: 1,
  icon: '<svg viewBox="0 0 48 48" fill="none" stroke="currentColor" stroke-width="3" stroke-linejoin="round"><path d="M4 38h14v-8h12v-8h14" stroke-linecap="round"/><rect x="20" y="12" width="9" height="12" rx="3" fill="currentColor" fill-opacity=".3"/><circle cx="38" cy="12" r="3.5"/></svg>',
  mount(stage, gx) {
    const accent = getComputedStyle(document.body).getPropertyValue('--accent').trim() || '#b04dff';
    const {ctx, c} = gx.canvas(W, H);
    const maxLives = [5, 3, 2][gx.diff];
    const sky = mk(16, 50, 110, 22, 44), sky2 = mk(12, 30, 70, 30, 56);
    function mk(n, minH, maxH, minW, maxW) { const out = []; let x = 0; for (let i = 0; i < n; i++) { const w = minW + gx.rand(maxW - minW); out.push({x, w, h: minH + gx.rand(maxH - minH), win: gx.rand(3)}); x += w + 2 + gx.rand(14); } return {items: out, total: x}; }

    let li = 0, L, P, enemies, taken, cam = 0, lives = maxLives, score = 0, coinsGot = 0, stomps = 0;
    let lvT = 0, t = 0, state = 'play', stateT = 0, invul = 0, banner = 1.4, ended = false;
    const keys = {l: false, r: false, j: false};
    let coyote = 0, buf = 0, jumpWas = false;

    function load(i) {
      L = LEVELS[i](); taken = new Set(); lvT = 0;
      enemies = L.enemies.map(([x, y]) => ({x: x * T + 3, y: y * T + T - 16, w: 18, h: 16, vx: -40, dead: false, t: Math.random() * 6}));
      respawn(); banner = 1.4; cam = 0;
    }
    function respawn() {
      P = {x: L.start[0] * T + 5, y: L.start[1] * T + T - PH, vx: 0, vy: 0, ground: false, face: 1};
      invul = 1.6; state = 'play';
    }
    const solid = (tx, ty) => tx < 0 || tx >= L.w ? true : ty < 0 || ty >= ROWS ? false : L.g[ty][tx] === '#';
    function hits(x, y, w, h) {
      const x1 = Math.floor(x / T), x2 = Math.floor((x + w - .001) / T), y1 = Math.floor(y / T), y2 = Math.floor((y + h - .001) / T);
      for (let ty = y1; ty <= y2; ty++) for (let tx = x1; tx <= x2; tx++) if (solid(tx, ty)) return true;
      return false;
    }
    const hud = () => gx.hud([['جون', '♥'.repeat(Math.max(0, lives)) || '–'], ['مرحله', `${gx.fa(li + 1)} از ${gx.fa(3)}`], ['امتیاز', gx.fa(score)]]);

    function hurt() {
      if (invul > 0 || state !== 'play') return;
      lives--; state = 'dying'; stateT = .7; P.vy = -300; gx.sfx('bad'); gx.haptic('error'); hud();
    }
    function finish(win) {
      if (ended) return; ended = true;
      gx.finish({score, win, title: win ? 'به آخر رسیدی' : 'جونی نمونده', summary: `${gx.fa(coinsGot)} سکه، ${gx.fa(stomps)} دشمن، مرحله‌ی ${gx.fa(win ? 3 : li + 1)}`, detail: {coins: coinsGot, stomps, level: li + 1}});
    }
    function complete() {
      const bonus = Math.max(0, Math.round(200 - lvT * 2));
      score += 300 + bonus; gx.sfx('win'); gx.haptic('success'); hud();
      if (li >= 2) { state = 'won'; stateT = .8; return; }
      li++; load(li); hud();
    }

    function update(dt) {
      t += dt; banner = Math.max(0, banner - dt); invul = Math.max(0, invul - dt);
      if (state === 'dying') {
        P.vy += 1100 * dt; P.y += P.vy * dt; stateT -= dt;
        if (stateT <= 0) { if (lives <= 0) { state = 'over'; finish(false); } else respawn(); }
        return;
      }
      if (state === 'won') { stateT -= dt; if (stateT <= 0) finish(true); return; }
      if (state !== 'play') return;
      lvT += dt;
      // horizontal
      const dir = (keys.r ? 1 : 0) - (keys.l ? 1 : 0);
      const acc = P.ground ? 1500 : 900;
      if (dir) { P.vx += dir * acc * dt; P.face = dir; }
      else P.vx -= Math.sign(P.vx) * Math.min(Math.abs(P.vx), (P.ground ? 1400 : 500) * dt);
      P.vx = gx.clamp(P.vx, -150, 150);
      P.x += P.vx * dt;
      if (hits(P.x, P.y, PW, PH)) { if (P.vx > 0) P.x = Math.floor((P.x + PW) / T) * T - PW - .01; else P.x = (Math.floor(P.x / T) + 1) * T + .01; P.vx = 0; }
      // jump
      if (keys.j && !jumpWas) buf = .12;
      jumpWas = keys.j; buf = Math.max(0, buf - dt); coyote = P.ground ? .09 : Math.max(0, coyote - dt);
      if (buf > 0 && coyote > 0) { P.vy = -400; P.ground = false; coyote = 0; buf = 0; gx.sfx('jump'); gx.haptic('light'); }
      // vertical
      P.vy += 1100 * (P.vy < 0 && !keys.j ? 2.4 : 1) * dt;
      P.vy = Math.min(P.vy, 620);
      P.y += P.vy * dt; P.ground = false;
      if (hits(P.x, P.y, PW, PH)) {
        if (P.vy > 0) { P.y = Math.floor((P.y + PH) / T) * T - PH - .01; P.ground = true; }
        else P.y = (Math.floor(P.y / T) + 1) * T + .01;
        P.vy = 0;
      }
      if (P.y > ROWS * T + 30) { hurt(); return; }
      // tiles: coins, spikes, door
      const cx = P.x + PW / 2, cy = P.y + PH / 2;
      for (let ty = Math.floor(P.y / T); ty <= Math.floor((P.y + PH) / T); ty++) for (let tx = Math.floor(P.x / T); tx <= Math.floor((P.x + PW) / T); tx++) {
        const ch = L.g[ty] && L.g[ty][tx];
        if (ch === 'c' && !taken.has(tx + ',' + ty) && Math.hypot(cx - (tx * T + T / 2), cy - (ty * T + T / 2)) < 15) {
          taken.add(tx + ',' + ty); score += 50; coinsGot++; gx.sfx('coin'); gx.haptic('light'); hud();
        }
        if (ch === '^' && P.x + PW - 4 > tx * T + 3 && P.x + 4 < tx * T + T - 3 && P.y + PH > ty * T + 12) hurt();
      }
      if (state === 'play' && Math.abs(cx - (L.door[0] * T + T / 2)) < 12 && Math.abs(cy - (L.door[1] * T + T / 2)) < 20) { complete(); return; }
      // enemies
      for (const e of enemies) {
        if (e.dead) { e.t += dt; continue; }
        e.t += dt;
        const nx = e.x + e.vx * dt, fx = e.vx > 0 ? nx + e.w : nx;
        const blocked = hits(nx, e.y, e.w, e.h) || !solid(Math.floor(fx / T), Math.floor((e.y + e.h + 2) / T)) || solid(Math.floor(fx / T), Math.floor((e.y - 4) / T));
        if (blocked) e.vx = -e.vx; else e.x = nx;
        if (P.x + PW > e.x + 2 && P.x < e.x + e.w - 2 && P.y + PH > e.y && P.y < e.y + e.h) {
          if (P.vy > 60 && P.y + PH - e.y < 14) { e.dead = true; e.t = 0; P.vy = -280; score += 100; stomps++; gx.sfx('pop'); gx.haptic('medium'); hud(); }
          else hurt();
        }
      }
      cam += (gx.clamp(P.x - W / 2 + PW / 2 + P.face * 30, 0, L.w * T - W) - cam) * Math.min(1, dt * 6);
    }

    function draw() {
      const g = ctx.createLinearGradient(0, 0, 0, H); g.addColorStop(0, '#0b0919'); g.addColorStop(1, '#271546');
      ctx.fillStyle = g; ctx.fillRect(0, 0, W, H);
      ctx.fillStyle = '#f1e9c8'; ctx.beginPath(); ctx.arc(290, 44, 15, 0, 7); ctx.fill();
      ctx.fillStyle = '#1c1138'; ctx.beginPath(); ctx.arc(297, 40, 13, 0, 7); ctx.fill();
      const layer = (S, k, col, wc) => {
        const off = (cam * k) % S.total;
        for (let rep = -1; rep < 3; rep++) for (const b of S.items) {
          const x = b.x - off + rep * S.total; if (x > W || x + b.w < 0) continue;
          ctx.fillStyle = col; ctx.fillRect(x, H - 40 - b.h, b.w, b.h + 40);
          if (b.win) { ctx.fillStyle = wc; for (let wy = H - 34 - b.h; wy < H - 50; wy += 14) for (let wx = x + 5; wx < x + b.w - 6; wx += 10) if (((wx * 7 + wy * 3) | 0) % 5 < 2) ctx.fillRect(wx, wy, 3, 4); }
        }
      };
      layer(sky, .15, '#15102e', 'rgba(255,214,120,.4)'); layer(sky2, .35, '#0f0b22', 'rgba(255,122,200,.5)');
      const x0 = Math.floor(cam / T), x1 = Math.ceil((cam + W) / T);
      for (let ty = 0; ty < ROWS; ty++) for (let tx = Math.max(0, x0); tx < Math.min(L.w, x1 + 1); tx++) {
        const ch = L.g[ty][tx], x = tx * T - cam, y = ty * T;
        if (ch === '#') {
          ctx.fillStyle = ty >= 9 ? '#120d24' : '#1d1738'; ctx.fillRect(x, y, T, T);
          ctx.fillStyle = 'rgba(255,255,255,.04)'; ctx.fillRect(x + 1, y + 1, T - 2, 2);
          if (!solid(tx, ty - 1) || ty === 0) { ctx.fillStyle = accent; ctx.fillRect(x, y, T, 3); }
        } else if (ch === 'c' && !taken.has(tx + ',' + ty)) {
          const s = Math.abs(Math.cos(t * 4 + tx));
          ctx.fillStyle = '#ffb648'; ctx.shadowColor = '#ffb648'; ctx.shadowBlur = 8;
          ctx.beginPath(); ctx.ellipse(x + T / 2, y + T / 2 + Math.sin(t * 3 + tx) * 2, 7 * Math.max(.25, s), 7, 0, 0, 7); ctx.fill(); ctx.shadowBlur = 0;
        } else if (ch === '^') {
          ctx.fillStyle = '#ff5c7c'; ctx.beginPath(); ctx.moveTo(x + 2, y + T); ctx.lineTo(x + T / 4 + 1, y + 10); ctx.lineTo(x + T / 2, y + T); ctx.lineTo(x + T * .75 - 1, y + 10); ctx.lineTo(x + T - 2, y + T); ctx.fill();
        }
      }
      // door
      const dx = L.door[0] * T - cam, dy = L.door[1] * T;
      ctx.fillStyle = '#05040c'; ctx.strokeStyle = accent; ctx.lineWidth = 2; ctx.shadowColor = accent; ctx.shadowBlur = 14;
      ctx.beginPath(); ctx.moveTo(dx + 3, dy + T); ctx.lineTo(dx + 3, dy + 10); ctx.arc(dx + T / 2, dy + 10, T / 2 - 3, Math.PI, 0); ctx.lineTo(dx + T - 3, dy + T); ctx.closePath(); ctx.fill(); ctx.stroke(); ctx.shadowBlur = 0;
      // enemies
      for (const e of enemies) {
        const x = e.x - cam, bob = Math.sin(e.t * 8) * 1.5;
        if (e.dead) { if (e.t < .4) { ctx.globalAlpha = 1 - e.t / .4; ctx.fillStyle = '#d65cff'; ctx.fillRect(x, e.y + e.h - 5, e.w, 5); ctx.globalAlpha = 1; } continue; }
        ctx.fillStyle = '#d65cff'; ctx.beginPath(); ctx.roundRect(x, e.y + bob, e.w, e.h - bob, [9, 9, 3, 3]); ctx.fill();
        ctx.fillStyle = '#fff'; ctx.fillRect(x + 4, e.y + 4 + bob, 4, 5); ctx.fillRect(x + 11, e.y + 4 + bob, 4, 5);
        ctx.fillStyle = '#14101c'; const o = e.vx > 0 ? 1.5 : 0; ctx.fillRect(x + 4 + o, e.y + 6 + bob, 2, 3); ctx.fillRect(x + 11 + o, e.y + 6 + bob, 2, 3);
      }
      // player
      if (state !== 'over' && !(invul > 0 && state === 'play' && Math.floor(t * 14) % 2)) {
        const x = P.x - cam, run = P.ground && Math.abs(P.vx) > 20 ? Math.sin(t * 24) * 2.5 : 0;
        ctx.fillStyle = '#e9e1ff'; ctx.shadowColor = accent; ctx.shadowBlur = 10; ctx.beginPath(); ctx.roundRect(x, P.y, PW, PH, 6); ctx.fill(); ctx.shadowBlur = 0;
        ctx.fillStyle = '#120e1e'; ctx.beginPath(); ctx.roundRect(x + 1.5, P.y + 1.5, PW - 3, PH - 3, 5); ctx.fill();
        ctx.fillStyle = accent; ctx.fillRect(x + (P.face > 0 ? 7 : 2), P.y + 5, 5, 3);
        ctx.fillStyle = '#e9e1ff'; ctx.fillRect(x + 2 + run, P.y + PH - 3, 4, 3); ctx.fillRect(x + 8 - run, P.y + PH - 3, 4, 3);
      }
      if (banner > 0) {
        ctx.globalAlpha = Math.min(1, banner * 2); ctx.fillStyle = 'rgba(7,6,12,.72)'; ctx.fillRect(0, 88, W, 54);
        ctx.fillStyle = '#fff'; ctx.textAlign = 'center'; ctx.font = '800 24px Vazirmatn, Tahoma, sans-serif';
        ctx.fillText(`مرحله‌ی ${gx.fa(li + 1)}`, W / 2, 123); ctx.globalAlpha = 1;
      }
    }

    const hold = (btn, key) => {
      const on = e => { e.preventDefault(); keys[key] = true; btn.classList.add('down'); };
      const off = () => { keys[key] = false; btn.classList.remove('down'); };
      gx.listen(btn, 'pointerdown', on); gx.listen(btn, 'pointerup', off); gx.listen(btn, 'pointerleave', off); gx.listen(btn, 'pointercancel', off);
    };
    const pad = document.createElement('div'); pad.className = 'pad'; pad.style.direction = 'ltr';
    pad.innerHTML = '<button id="pl" aria-label="چپ">◀</button><button id="pr" aria-label="راست">▶</button><button id="pj" aria-label="پرش" style="flex:1.6">پرش</button>';
    stage.after(pad); gx.on(() => pad.remove());
    hold(pad.querySelector('#pl'), 'l'); hold(pad.querySelector('#pr'), 'r'); hold(pad.querySelector('#pj'), 'j');
    gx.listen(window, 'blur', () => { keys.l = keys.r = keys.j = false; });
    const map = {ArrowLeft: 'l', a: 'l', ArrowRight: 'r', d: 'r', ArrowUp: 'j', w: 'j', ' ': 'j'};
    gx.listen(window, 'keydown', e => { const k = map[e.key]; if (k) { e.preventDefault(); keys[k] = true; } });
    gx.listen(window, 'keyup', e => { const k = map[e.key]; if (k) keys[k] = false; });

    // test hook so automated checks can drive the level without a keyboard
    if (window.__NOIR_TEST__) window.__NOIR_TEST__.platform = {keys, get P() { return P; }, get L() { return L; }, get state() { return state; }, get li() { return li; }, get enemies() { return enemies; }, get lives() { return lives; }, get score() { return score; }, set lives(v) { lives = v; }, load: i => { li = i; load(i); }};

    load(0); hud();
    gx.loop(dt => { update(dt); draw(); });
    gx.hint('');
  },
});
})();
