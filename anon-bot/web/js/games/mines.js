/* مین‌روب: اولین ضربه همیشه امنه */
(() => {
const SIZES = [[7, 9, 8], [8, 11, 15], [9, 13, 26]];
const COLORS = ['', '#6cb6ff', '#5be3b0', '#ff7a8c', '#a98bff', '#ffb648', '#4fe0e0', '#f3effb', '#9791ad'];

NOIR.css('mines', `.ms{gap:3px;max-width:400px;touch-action:manipulation}
.ms .cell{font-size:clamp(13px,4.4vw,19px);border-radius:7px;padding:0;background:var(--dusk2);border-color:var(--line2);aspect-ratio:1}
.ms .cell.open{background:#0e0b17;border-color:transparent}
.ms .cell.boom{background:#5a1428}.ms .cell.wrong{background:#3a1420;text-decoration:line-through}
.ms-tools{display:flex;gap:10px;justify-content:center;margin-top:12px}`);

NOIR.registerGame({
  id: 'mines', name: 'مین‌روب', tag: 'نوستالژی', accent: '#6cb6ff',
  desc: 'همه‌ی خانه‌های امن رو باز کن بدون این که روی مین بری. عددها می‌گن چند مین دور اون خونه هست.',
  rules: ['بزن تا باز شه؛ نگه دار یا حالت پرچم رو روشن کن تا پرچم بذاری.', 'روی عدد باز شده بزن تا اگه پرچم‌هاش کامل بود، بقیه‌ی همسایه‌ها باز شن.', 'هر چی زودتر تموم کنی، امتیاز بیشتری می‌گیری.'],
  diffs: ['آسون', 'متوسط', 'سخت'], defaultDiff: 0,
  icon: '<svg viewBox="0 0 48 48" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round"><circle cx="24" cy="26" r="11" fill="currentColor" fill-opacity=".2"/><path d="M24 10v6M24 36v6M8 26h6M34 26h6M13 15l4 4M31 33l4 4M35 15l-4 4M17 33l-4 4"/></svg>',
  mount(stage, gx) {
    const [W, H, M] = SIZES[gx.diff], mult = [1, 1.4, 1.8][gx.diff], N = W * H;
    let mines = null, state = Array(N).fill(0), nums = Array(N).fill(0); // state: 0 hidden, 1 open, 2 flag
    let flagMode = false, over = false, opened = 0, t0 = 0;
    stage.innerHTML = `<div class="grid ms" id="mb" style="grid-template-columns:repeat(${W},minmax(0,1fr))"></div>
      <div class="ms-tools"><button class="btn" id="fm" aria-pressed="false">حالت پرچم: خاموش</button></div>`;
    const mb = stage.querySelector('#mb'), fm = stage.querySelector('#fm');
    mb.innerHTML = Array.from({length: N}, (_, i) => `<button class="cell" data-i="${i}" aria-label="خانه"></button>`).join('');
    const cells = [...mb.children];

    const nb = i => { const x = i % W, y = (i / W) | 0, out = []; for (let dy = -1; dy <= 1; dy++) for (let dx = -1; dx <= 1; dx++) { if (!dx && !dy) continue; const a = x + dx, b = y + dy; if (a >= 0 && a < W && b >= 0 && b < H) out.push(b * W + a); } return out; };
    function plant(safe) {
      const ban = new Set([safe, ...nb(safe)]);
      const pool = []; for (let i = 0; i < N; i++) if (!ban.has(i)) pool.push(i);
      for (let i = pool.length - 1; i > 0; i--) { const j = gx.rand(i + 1); [pool[i], pool[j]] = [pool[j], pool[i]]; }
      mines = new Set(pool.slice(0, M));
      for (let i = 0; i < N; i++) nums[i] = nb(i).filter(j => mines.has(j)).length;
    }
    const flags = () => state.filter(s => s === 2).length;
    const secs = () => t0 ? Math.floor((performance.now() - t0) / 1000) : 0;
    const hud = () => gx.hud([['مین باقی‌مونده', gx.fa(M - flags())], ['خانه‌ی امن', gx.fa(N - M - opened)], ['زمان', gx.fa(secs())]]);
    function paint(i) {
      const c = cells[i], s = state[i];
      c.className = 'cell' + (s === 1 ? ' open' : '');
      c.style.color = ''; c.textContent = '';
      if (s === 2) c.textContent = '🚩';
      else if (s === 1) { if (nums[i]) { c.textContent = gx.fa(nums[i]); c.style.color = COLORS[nums[i]]; } }
    }
    function flood(start) {
      const stack = [start];
      while (stack.length) {
        const i = stack.pop();
        if (state[i] !== 0) continue;
        state[i] = 1; opened++; paint(i);
        if (nums[i] === 0) for (const j of nb(i)) if (state[j] === 0) stack.push(j);
      }
    }
    function lose(hitIdx) {
      over = true; gx.sfx('lose'); gx.haptic('error');
      mines.forEach(i => { cells[i].className = 'cell' + (i === hitIdx ? ' boom' : ' open'); cells[i].textContent = '💣'; });
      state.forEach((s, i) => { if (s === 2 && !mines.has(i)) { cells[i].classList.add('wrong'); } });
      const score = Math.round(opened * 5 * mult);
      gx.hint('روی مین رفتی');
      gx.timeout(() => gx.finish({score, win: false, title: 'مین ترکید', summary: `${gx.fa(opened)} خانه‌ی امن رو باز کردی`, detail: {opened, diff: gx.diff}}), 900);
    }
    function checkWin() {
      if (opened !== N - M) return;
      over = true; gx.sfx('win');
      const t = secs();
      mines.forEach(i => { state[i] = 2; paint(i); });
      const score = Math.round((opened * 5 + 400 + Math.max(0, 300 - t * 2)) * mult);
      gx.timeout(() => gx.finish({score, win: true, title: 'زمین پاک شد', summary: `در ${gx.fa(t)} ثانیه`, detail: {t, diff: gx.diff}}), 500);
    }
    function reveal(i) {
      if (over || state[i] === 2) return;
      if (!mines) { plant(i); t0 = performance.now(); }
      if (state[i] === 1) { // chord
        if (!nums[i]) return;
        const around = nb(i);
        if (around.filter(j => state[j] === 2).length !== nums[i]) return;
        for (const j of around) if (state[j] === 0) { if (mines.has(j)) return lose(j); flood(j); }
        gx.sfx('tap'); hud(); checkWin(); return;
      }
      if (mines.has(i)) return lose(i);
      flood(i); gx.sfx('tap'); gx.haptic('light'); hud(); checkWin();
    }
    function flag(i) {
      if (over || state[i] === 1) return;
      state[i] = state[i] === 2 ? 0 : 2; paint(i); gx.haptic('medium'); gx.sfx('pop'); hud();
    }
    // long press = flag
    let press = null;
    gx.listen(mb, 'pointerdown', e => {
      const c = e.target.closest('.cell'); if (!c) return;
      const i = +c.dataset.i;
      press = {i, long: false, timer: setTimeout(() => { press.long = true; flag(i); }, 420)};
    });
    const release = e => {
      if (!press) return;
      clearTimeout(press.timer);
      const c = e.target.closest && e.target.closest('.cell');
      if (!press.long && c && +c.dataset.i === press.i && e.type === 'pointerup') { flagMode ? flag(press.i) : reveal(press.i); }
      press = null;
    };
    gx.listen(mb, 'pointerup', release); gx.listen(mb, 'pointercancel', () => { if (press) clearTimeout(press.timer); press = null; });
    gx.listen(mb, 'contextmenu', e => e.preventDefault());
    gx.listen(fm, 'click', () => { flagMode = !flagMode; fm.setAttribute('aria-pressed', flagMode); fm.textContent = 'حالت پرچم: ' + (flagMode ? 'روشن' : 'خاموش'); fm.classList.toggle('primary', flagMode); });
    gx.on(() => press && clearTimeout(press.timer));
    gx.interval(hud, 1000); hud();
    gx.hint('اولین خانه همیشه امنه');
  },
});
})();
