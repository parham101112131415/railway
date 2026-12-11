/* ۲۰۴۸: سوایپ کن و عددها رو ترکیب کن */
(() => {
const tileColor = v => { const l = Math.log2(v); return `hsl(${(262 + l * 13) % 360} ${44 + l * 3}% ${24 + l * 2.6}%)`; };

NOIR.css('g2048', `.b2048{position:relative;width:100%;max-width:400px;aspect-ratio:1;margin:0 auto;border-radius:18px;background:#14111f;border:1px solid var(--line2);touch-action:none}
.b2048 .bg{position:absolute;width:22.5%;height:22.5%;border-radius:10px;background:rgba(255,255,255,.045)}
.b2048 .t{position:absolute;width:22.5%;height:22.5%;border-radius:10px;display:grid;place-items:center;font-weight:800;color:#fff;
  transition:left .12s ease-out,top .12s ease-out;font-size:clamp(18px,7vw,30px)}
.b2048 .t.big{font-size:clamp(15px,5.6vw,24px)}.b2048 .t.huge{font-size:clamp(12px,4.6vw,19px)}
.b2048 .t.new{animation:t48in .16s ease-out}.b2048 .t.merge{animation:t48m .16s ease-out}
@keyframes t48in{from{transform:scale(.4);opacity:0}}@keyframes t48m{50%{transform:scale(1.18)}}`);

NOIR.registerGame({
  id: 'g2048', name: '۲۰۴۸', tag: 'فکری', accent: '#c58bff',
  desc: 'عددهای مثل هم رو بکش روی هم تا بزرگ‌تر شن. به ۲۰۴۸ برس و اگه تونستی ادامه بده.',
  rules: ['برای حرکت روی صفحه سوایپ کن.', 'وقتی حرکتی نمونده بازی تموم می‌شه. هر وقت خواستی هم می‌تونی با دکمه‌ی پایان، امتیازت رو ثبت کنی.'],
  icon: '<svg viewBox="0 0 48 48"><rect x="5" y="5" width="17" height="17" rx="4" fill="currentColor" fill-opacity=".25"/><rect x="26" y="5" width="17" height="17" rx="4" fill="currentColor" fill-opacity=".5"/><rect x="5" y="26" width="17" height="17" rx="4" fill="currentColor" fill-opacity=".5"/><rect x="26" y="26" width="17" height="17" rx="4" fill="currentColor"/></svg>',
  mount(stage, gx) {
    let uid = 0, score = 0, over = false, won = false, tiles = [];
    stage.innerHTML = '<div class="b2048" id="bd"></div><div style="text-align:center;margin-top:12px"><button class="btn sm" id="end">پایان و ثبت امتیاز</button></div>';
    const bd = stage.querySelector('#bd');
    for (let i = 0; i < 16; i++) { const d = document.createElement('div'); d.className = 'bg'; d.style.left = (2 + (i % 4) * 24.5) + '%'; d.style.top = (2 + ((i / 4) | 0) * 24.5) + '%'; bd.append(d); }
    const grid = () => { const g = Array.from({length: 4}, () => Array(4).fill(null)); tiles.forEach(t => { g[t.r][t.c] = t; }); return g; };
    function place(t) {
      t.el.style.left = (2 + t.c * 24.5) + '%'; t.el.style.top = (2 + t.r * 24.5) + '%';
    }
    function style(t) {
      t.el.textContent = gx.fa(t.v); t.el.style.background = tileColor(t.v);
      t.el.className = 't' + (t.v >= 1024 ? ' huge' : t.v >= 128 ? ' big' : '');
    }
    function add(v, r, c, cls) {
      const t = {id: ++uid, v, r, c, el: document.createElement('div')};
      style(t); if (cls) t.el.classList.add(cls); place(t); bd.append(t.el); tiles.push(t); return t;
    }
    function spawn() {
      const g = grid(), free = [];
      for (let r = 0; r < 4; r++) for (let c = 0; c < 4; c++) if (!g[r][c]) free.push([r, c]);
      if (!free.length) return;
      const [r, c] = gx.pick(free); add(Math.random() < .9 ? 2 : 4, r, c, 'new');
    }
    const canMove = () => {
      const g = grid();
      for (let r = 0; r < 4; r++) for (let c = 0; c < 4; c++) {
        if (!g[r][c]) return true;
        if (c < 3 && g[r][c + 1] && g[r][c + 1].v === g[r][c].v) return true;
        if (r < 3 && g[r + 1][c] && g[r + 1][c].v === g[r][c].v) return true;
      }
      return false;
    };
    const hud = () => gx.hud([['امتیاز', gx.fa(score)], ['رکورد', gx.fa(Math.max(gx.best, score))], ['بزرگ‌ترین', gx.fa(Math.max(2, ...tiles.map(t => t.v)))]]);

    function move(dir) {
      if (over) return;
      const g = grid();
      const dr = dir === 'up' ? -1 : dir === 'down' ? 1 : 0, dc = dir === 'left' ? -1 : dir === 'right' ? 1 : 0;
      const order = [0, 1, 2, 3]; if (dr > 0 || dc > 0) order.reverse();
      let moved = false, gain = 0;
      const merged = new Set(), dead = [];
      for (const r of order) for (const c of order) {
        const t = g[r][c]; if (!t) continue;
        let nr = r, nc = c;
        while (true) {
          const rr = nr + dr, cc = nc + dc;
          if (rr < 0 || rr > 3 || cc < 0 || cc > 3) break;
          const o = g[rr][cc];
          if (!o) { nr = rr; nc = cc; continue; }
          if (o.v === t.v && !merged.has(o.id)) { nr = rr; nc = cc; }
          break;
        }
        if (nr === r && nc === c) continue;
        const target = g[nr][nc];
        g[r][c] = null; moved = true;
        if (target && target !== t) {
          merged.add(target.id); dead.push({t, into: target}); gain += target.v * 2;
        } else { g[nr][nc] = t; t.r = nr; t.c = nc; place(t); }
      }
      // tiles that merged slide into the target's cell and disappear
      dead.forEach(({t, into}) => { t.r = into.r; t.c = into.c; place(t); });
      if (!moved) return;
      tiles = tiles.filter(t => !dead.some(d => d.t === t));
      setTimeout(() => dead.forEach(d => d.t.el.remove()), 130);
      merged.forEach(id => { const t = tiles.find(x => x.id === id); if (t) { t.v *= 2; style(t); t.el.classList.add('merge'); } });
      score += gain;
      if (gain) { gx.sfx('pop'); gx.haptic('light'); } else gx.sfx('tap');
      spawn(); hud();
      if (!won && tiles.some(t => t.v >= 2048)) { won = true; gx.sfx('win'); gx.hint('به ۲۰۴۸ رسیدی! می‌تونی ادامه بدی.'); }
      if (!canMove()) {
        over = true; gx.hint('حرکتی نمونده');
        gx.timeout(() => gx.finish({score, win: won, title: won ? 'رسیدی به ۲۰۴۸' : 'حرکتی نمونده', summary: `بزرگ‌ترین عدد ${gx.fa(Math.max(...tiles.map(t => t.v)))}`, detail: {max: Math.max(...tiles.map(t => t.v))}}), 700);
      }
    }
    gx.swipe(stage.querySelector('#bd'), move, 26);
    gx.listen(window, 'keydown', e => { const m = {ArrowUp: 'up', ArrowDown: 'down', ArrowLeft: 'left', ArrowRight: 'right'}[e.key]; if (m) { e.preventDefault(); move(m); } });
    gx.listen(stage.querySelector('#end'), 'click', () => { if (!over) { over = true; gx.finish({score, win: won, title: 'بازی رو تموم کردی', detail: {max: Math.max(...tiles.map(t => t.v))}}); } });
    spawn(); spawn(); hud(); gx.hint('سوایپ کن');
  },
});
})();
