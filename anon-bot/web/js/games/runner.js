/* دونده‌ی شبانه: بپر و خم شو */
(() => {
const W = 360, H = 220, GROUND = 176, PX = 64;
const STAND = 44, DUCK = 22, PW = 20;

NOIR.registerGame({
  id: 'runner', name: 'دونده‌ی شبانه', tag: 'اکشن', accent: '#ff7ac8',
  desc: 'توی شهر شب بدو. از مانع‌ها بپر و زیر پرنده‌ها خم شو. هر چی دورتر بری سریع‌تر می‌شه.',
  rules: ['بزن یا دکمه‌ی پرش رو بگیر تا بپری؛ مدت نگه داشتن، ارتفاع پرش رو تعیین می‌کنه.', 'دکمه‌ی خم شو رو نگه دار یا روی صفحه به پایین سوایپ کن.', 'امتیاز مسافتیه که می‌دوی.'],
  icon: '<svg viewBox="0 0 48 48" fill="none" stroke="currentColor" stroke-width="3.5" stroke-linecap="round" stroke-linejoin="round"><circle cx="29" cy="9" r="4" fill="currentColor"/><path d="M22 18l-5 8 7 3-2 11M22 18l9 4 5-3M24 29l9 4"/><path d="M5 42h38" opacity=".4"/></svg>',
  mount(stage, gx) {
    const accent = getComputedStyle(document.body).getPropertyValue('--accent').trim() || '#9b6cff';
    const {ctx, c} = gx.canvas(W, H);
    // static skyline layers
    const mkCity = (n, minH, maxH, minW, maxW) => { const out = []; let x = 0; for (let i = 0; i < n; i++) { const w = minW + gx.rand(maxW - minW); out.push({x, w, h: minH + gx.rand(maxH - minH), win: gx.rand(3)}); x += w + 2 + gx.rand(10); } return {items: out, total: x}; };
    const far = mkCity(18, 40, 100, 24, 48), near = mkCity(14, 30, 70, 30, 60);
    const stars = Array.from({length: 26}, () => [gx.rand(W), gx.rand(110), .5 + Math.random()]);

    const P = {y: GROUND - STAND, vy: 0, duck: false, ground: true};
    let speed = 250, dist = 0, obs = [], next = 260, dead = false, t = 0, held = false, jumpBuf = 0, shake = 0;
    const G = 2100, JUMP = -640;

    const phigh = () => P.duck && P.ground ? DUCK : STAND;
    function jump() {
      if (dead) return;
      if (P.ground) { P.vy = JUMP; P.ground = false; P.duck = false; gx.sfx('jump'); gx.haptic('light'); }
      else jumpBuf = .12;
    }
    function spawn() {
      const score = dist / 16;
      const r = Math.random();
      if (score > 140 && r < .28) obs.push({k: 'bird', x: W + 20, y: GROUND - 26 - 18, w: 30, h: 18});
      else if (r < .62) obs.push({k: 'cactus', x: W + 20, y: GROUND - 34, w: 18, h: 34});
      else if (r < .85) obs.push({k: 'cactus', x: W + 20, y: GROUND - 46, w: 20, h: 46});
      else { obs.push({k: 'cactus', x: W + 20, y: GROUND - 34, w: 18, h: 34}); obs.push({k: 'cactus', x: W + 42, y: GROUND - 34, w: 18, h: 34}); }
      next = Math.max(210, speed * (.75 + Math.random() * .7)) + 90;
    }
    const hud = () => gx.hud([['مسافت', gx.fa(Math.floor(dist / 16))], ['سرعت', gx.fa(Math.round(speed / 2.5))], ['رکورد', gx.fa(Math.max(gx.best, Math.floor(dist / 16)))]]);
    function die() {
      dead = true; shake = .3; gx.sfx('bad'); gx.haptic('error');
      gx.timeout(() => gx.finish({score: Math.floor(dist / 16), win: false, title: 'خوردی به مانع', summary: `${gx.fa(Math.floor(dist / 16))} متر دویدی`, detail: {dist: Math.floor(dist)}}), 800);
    }
    function update(dt) {
      t += dt; speed = Math.min(520, 250 + t * 6); dist += speed * dt;
      P.duck = P.ground && (duckHeld || keyDown);
      if (!P.ground) {
        P.vy += G * (held || P.vy > 0 ? 1 : 1.9) * dt; // short hop if the button is released early
        P.y += P.vy * dt;
        if (P.y >= GROUND - STAND) { P.y = GROUND - STAND; P.vy = 0; P.ground = true; if (jumpBuf > 0) { jumpBuf = 0; jump(); } }
      }
      jumpBuf = Math.max(0, jumpBuf - dt);
      next -= speed * dt;
      obs.forEach(o => { o.x -= speed * dt; });
      obs = obs.filter(o => o.x + o.w > -10);
      if (next <= 0) spawn();
      const h = phigh(), top = P.ground ? GROUND - h : P.y;
      const px1 = PX + 4, px2 = PX + PW - 4, py1 = top + 4, py2 = top + (P.ground ? h : STAND) - 2;
      for (const o of obs) if (px2 > o.x + 3 && px1 < o.x + o.w - 3 && py2 > o.y + 2 && py1 < o.y + o.h - 2) { die(); break; }
      hud();
    }
    function draw() {
      ctx.save();
      if (shake > 0) ctx.translate((Math.random() - .5) * 8 * shake / .3, (Math.random() - .5) * 8 * shake / .3);
      const sky = ctx.createLinearGradient(0, 0, 0, GROUND); sky.addColorStop(0, '#0c0a1c'); sky.addColorStop(1, '#241540');
      ctx.fillStyle = sky; ctx.fillRect(-10, -10, W + 20, H + 20);
      ctx.fillStyle = '#fff';
      for (const [x, y, s] of stars) { ctx.globalAlpha = .35 + .35 * Math.sin(t * 2 + x); ctx.fillRect(x, y, s, s); }
      ctx.globalAlpha = 1;
      ctx.fillStyle = '#f1e9c8'; ctx.beginPath(); ctx.arc(300, 44, 16, 0, 7); ctx.fill();
      ctx.fillStyle = '#241540'; ctx.beginPath(); ctx.arc(307, 40, 14, 0, 7); ctx.fill();
      const layer = (L, k, col, winCol) => {
        const off = (dist * k) % L.total;
        for (let rep = -1; rep < 2; rep++) for (const b of L.items) {
          const x = b.x - off + rep * L.total;
          if (x > W || x + b.w < 0) continue;
          ctx.fillStyle = col; ctx.fillRect(x, GROUND - b.h, b.w, b.h);
          if (b.win) { ctx.fillStyle = winCol; for (let wy = GROUND - b.h + 8; wy < GROUND - 8; wy += 14) for (let wx = x + 5; wx < x + b.w - 6; wx += 10) if ((wx * 7 + wy * 3 | 0) % 5 < 2) ctx.fillRect(wx, wy, 3, 4); }
        }
      };
      layer(far, .12, '#171233', 'rgba(255,214,120,.45)');
      layer(near, .3, '#100c24', 'rgba(255,122,200,.55)');
      ctx.fillStyle = '#0a0816'; ctx.fillRect(0, GROUND, W, H - GROUND);
      ctx.fillStyle = accent; ctx.globalAlpha = .9; ctx.fillRect(0, GROUND, W, 2); ctx.globalAlpha = 1;
      ctx.fillStyle = 'rgba(255,255,255,.12)';
      const o2 = (dist * 1) % 40; for (let x = -o2; x < W; x += 40) ctx.fillRect(x, GROUND + 14, 18, 2);
      for (const o of obs) {
        if (o.k === 'bird') {
          ctx.fillStyle = '#ff5c7c'; ctx.beginPath(); ctx.ellipse(o.x + 15, o.y + 10, 12, 6, 0, 0, 7); ctx.fill();
          const f = Math.sin(t * 18) * 8; ctx.beginPath(); ctx.moveTo(o.x + 8, o.y + 8); ctx.lineTo(o.x + 15, o.y - 6 + f); ctx.lineTo(o.x + 22, o.y + 8); ctx.fill();
          ctx.fillStyle = '#ffb648'; ctx.beginPath(); ctx.moveTo(o.x + 2, o.y + 9); ctx.lineTo(o.x - 5, o.y + 11); ctx.lineTo(o.x + 3, o.y + 13); ctx.fill();
        } else {
          ctx.fillStyle = '#5be3b0'; ctx.shadowColor = '#5be3b0'; ctx.shadowBlur = 8;
          ctx.beginPath(); ctx.roundRect(o.x + o.w / 2 - 4, o.y, 8, o.h, 4); ctx.fill();
          ctx.beginPath(); ctx.roundRect(o.x, o.y + o.h * .3, 6, 5, 3); ctx.roundRect(o.x + o.w - 6, o.y + o.h * .45, 6, 5, 3); ctx.fill(); ctx.shadowBlur = 0;
        }
      }
      // player: a shadow with glowing eyes
      const h = phigh(), top = P.ground ? GROUND - h : P.y, step = P.ground && !dead ? Math.sin(t * 22) * 3 : 0;
      ctx.fillStyle = '#e9e1ff'; ctx.shadowColor = accent; ctx.shadowBlur = 12;
      ctx.beginPath(); ctx.roundRect(PX, top, PW, h, 7); ctx.fill(); ctx.shadowBlur = 0;
      ctx.fillStyle = '#120e1e'; ctx.beginPath(); ctx.roundRect(PX + 2, top + 2, PW - 4, h - 4, 5); ctx.fill();
      ctx.fillStyle = accent; ctx.fillRect(PX + 11, top + (P.duck && P.ground ? 6 : 9), 5, 3);
      ctx.fillStyle = '#e9e1ff';
      if (P.ground && !P.duck) { ctx.fillRect(PX + 4 + step, top + h - 4, 5, 4); ctx.fillRect(PX + 11 - step, top + h - 4, 5, 4); }
      ctx.restore();
    }
    // input
    let duckHeld = false, keyDown = false;
    const press = () => { held = true; jump(); };
    gx.listen(c, 'pointerdown', e => { e.preventDefault(); press(); });
    gx.listen(window, 'pointerup', () => { held = false; });
    gx.listen(window, 'keydown', e => {
      if (e.code === 'Space' || e.key === 'ArrowUp' || e.key === 'w') { e.preventDefault(); if (!e.repeat) press(); }
      if (e.key === 'ArrowDown' || e.key === 's') { e.preventDefault(); keyDown = true; }
    });
    gx.listen(window, 'keyup', e => { if (e.code === 'Space' || e.key === 'ArrowUp' || e.key === 'w') held = false; if (e.key === 'ArrowDown' || e.key === 's') keyDown = false; });
    gx.swipe(c, d => { if (d === 'down') { duckHeld = true; gx.timeout(() => { duckHeld = false; }, 450); } }, 24);
    const pad = document.createElement('div'); pad.className = 'pad';
    pad.innerHTML = '<button id="rd" aria-label="خم شو">خم شو</button><button id="rj" aria-label="پرش">پرش</button>';
    stage.after(pad); gx.on(() => pad.remove());
    gx.listen(pad.querySelector('#rj'), 'pointerdown', e => { e.preventDefault(); press(); });
    const rd = pad.querySelector('#rd');
    gx.listen(rd, 'pointerdown', e => { e.preventDefault(); duckHeld = true; rd.classList.add('down'); if (!P.ground) { P.vy = Math.max(P.vy, 500); } });
    gx.listen(window, 'pointerup', () => { duckHeld = false; rd.classList.remove('down'); });
    gx.loop(dt => { if (!dead) update(dt); else shake = Math.max(0, shake - dt); draw(); });
    hud(); gx.hint('بزن تا بپری');
  },
});
})();
