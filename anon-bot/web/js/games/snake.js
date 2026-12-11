/* مار: کلاسیک، با دیوار باز و بسته */
(() => {
const N = 16, CS = 20, SZ = N * CS;
const DIRS = {up: [0, -1], down: [0, 1], left: [-1, 0], right: [1, 0]};
const OPP = {up: 'down', down: 'up', left: 'right', right: 'left'};

NOIR.registerGame({
  id: 'snake', name: 'مار', tag: 'نوستالژی', accent: '#7be26f',
  desc: 'غذاها رو بخور و بلند شو. به دم خودت یا دیوار نخور.',
  rules: ['با سوایپ، دکمه‌ها یا کلیدهای جهتی بچرخون.', 'با هر غذا مار سریع‌تر می‌شه.', 'توی حالت «دیوار باز» از یه طرف خارج می‌شی و از طرف مقابل برمی‌گردی.'],
  diffs: ['دیوار باز', 'دیوار بسته', 'سریع'], defaultDiff: 1,
  icon: '<svg viewBox="0 0 48 48" fill="none" stroke="currentColor" stroke-width="5" stroke-linecap="round" stroke-linejoin="round"><path d="M8 38h20a8 8 0 0 0 0-16H20a6 6 0 0 1 0-12h20"/><circle cx="40" cy="10" r="2" fill="currentColor"/></svg>',
  mount(stage, gx) {
    const wrap = gx.diff === 0, base = [7, 8, 11][gx.diff], per = [10, 13, 16][gx.diff];
    const accent = getComputedStyle(document.body).getPropertyValue('--accent').trim() || '#9b6cff';
    const {ctx} = gx.canvas(SZ, SZ);
    let snake = [[8, 8], [7, 8], [6, 8]], dir = 'right', queue = [], foods = 0, food, acc = 0, dead = false, flash = 0, t = 0;
    const speed = () => Math.min(base + foods * .22, base + 5);
    function spawnFood() {
      const free = [];
      for (let x = 0; x < N; x++) for (let y = 0; y < N; y++) if (!snake.some(s => s[0] === x && s[1] === y)) free.push([x, y]);
      food = free.length ? gx.pick(free) : null;
    }
    const hud = () => gx.hud([['امتیاز', gx.fa(foods * per)], ['طول', gx.fa(snake.length)], ['رکورد', gx.fa(Math.max(gx.best, foods * per))]]);
    function turn(d) {
      const last = queue.length ? queue[queue.length - 1] : dir;
      if (d === last || d === OPP[last] || queue.length >= 2) return;
      queue.push(d);
    }
    function step() {
      if (queue.length) dir = queue.shift();
      const [dx, dy] = DIRS[dir];
      let nx = snake[0][0] + dx, ny = snake[0][1] + dy;
      if (wrap) { nx = (nx + N) % N; ny = (ny + N) % N; }
      else if (nx < 0 || ny < 0 || nx >= N || ny >= N) return die();
      const willEat = food && nx === food[0] && ny === food[1];
      const body = willEat ? snake : snake.slice(0, -1);
      if (body.some(s => s[0] === nx && s[1] === ny)) return die();
      snake.unshift([nx, ny]);
      if (willEat) { foods++; gx.sfx('good'); gx.haptic('light'); spawnFood(); hud(); if (!food) return die(true); } else snake.pop();
    }
    function die(full) {
      dead = true; flash = 1; gx.sfx(full ? 'win' : 'bad'); gx.haptic('error');
      gx.timeout(() => gx.finish({score: foods * per, win: foods >= 15 || !!full, title: full ? 'کل صفحه رو پر کردی' : 'مار تموم کرد', summary: `${gx.fa(foods)} غذا خوردی`, detail: {foods, diff: gx.diff}}), 750);
    }
    function draw() {
      ctx.fillStyle = '#0b0914'; ctx.fillRect(0, 0, SZ, SZ);
      ctx.fillStyle = 'rgba(255,255,255,.05)';
      for (let x = 0; x < N; x++) for (let y = 0; y < N; y++) ctx.fillRect(x * CS + CS / 2 - 1, y * CS + CS / 2 - 1, 2, 2);
      if (!wrap) { ctx.strokeStyle = 'rgba(255,255,255,.14)'; ctx.lineWidth = 2; ctx.strokeRect(1, 1, SZ - 2, SZ - 2); }
      if (food) {
        const p = 1 + Math.sin(t * 6) * .1;
        ctx.fillStyle = '#ffb648'; ctx.shadowColor = '#ffb648'; ctx.shadowBlur = 12;
        ctx.beginPath(); ctx.arc(food[0] * CS + CS / 2, food[1] * CS + CS / 2, CS * .32 * p, 0, 7); ctx.fill(); ctx.shadowBlur = 0;
      }
      for (let i = snake.length - 1; i >= 0; i--) {
        const [x, y] = snake[i], k = 1 - i / (snake.length + 6);
        ctx.globalAlpha = dead && Math.floor(flash * 8) % 2 ? .35 : 1;
        ctx.fillStyle = i === 0 ? '#fff' : accent;
        if (i) ctx.globalAlpha *= .45 + .55 * k;
        const r = i === 0 ? 7 : 5, pad = i === 0 ? 1 : 2;
        ctx.beginPath(); ctx.roundRect(x * CS + pad, y * CS + pad, CS - pad * 2, CS - pad * 2, r); ctx.fill();
        ctx.globalAlpha = 1;
      }
      const [hx, hy] = snake[0], [dx, dy] = DIRS[dir];
      ctx.fillStyle = '#0b0914';
      for (const s of [-1, 1]) { ctx.beginPath(); ctx.arc(hx * CS + CS / 2 + dx * 3 - dy * s * 3.5, hy * CS + CS / 2 + dy * 3 + dx * s * 3.5, 1.8, 0, 7); ctx.fill(); }
    }
    gx.loop(dt => {
      t += dt;
      if (dead) { flash = Math.max(0, flash - dt * 1.2); } else { acc += dt * speed(); while (acc >= 1 && !dead) { acc -= 1; step(); } }
      draw();
    });
    gx.swipe(stage, turn, 18);
    gx.listen(window, 'keydown', e => { const m = {ArrowUp: 'up', ArrowDown: 'down', ArrowLeft: 'left', ArrowRight: 'right', w: 'up', s: 'down', a: 'left', d: 'right'}[e.key]; if (m) { e.preventDefault(); turn(m); } });
    const pad = document.createElement('div'); pad.className = 'dpad';
    pad.innerHTML = '<button class="u" aria-label="بالا">▲</button><button class="l" aria-label="چپ">◀</button><button class="d" aria-label="پایین">▼</button><button class="r" aria-label="راست">▶</button>';
    stage.parentElement.insertBefore(pad, stage.nextSibling);
    gx.on(() => pad.remove());
    gx.listen(pad, 'pointerdown', e => { const b = e.target.closest('button'); if (b) { e.preventDefault(); turn({u: 'up', l: 'left', d: 'down', r: 'right'}[b.className]); } });
    spawnFood(); hud(); gx.hint('سوایپ کن یا دکمه‌ها رو بزن');
  },
});
})();
