/* حافظه: جفت‌ها رو پیدا کن */
(() => {
const SYM = [
  ['#ff5c7c', '<circle cx="12" cy="12" r="7.5"/>'],
  ['#5be3b0', '<rect x="5" y="5" width="14" height="14" rx="2"/>'],
  ['#ffb648', '<path d="M12 4l9 16H3z"/>'],
  ['#9b8cff', '<path d="M12 3l8 9-8 9-8-9z"/>'],
  ['#ffd166', '<path d="M12 2.5l2.9 6.1 6.6.8-4.9 4.6 1.3 6.6L12 17.2 6.1 20.6l1.3-6.6L2.5 9.4l6.6-.8z"/>'],
  ['#4ac8ff', '<path d="M12 3l7.8 4.5v9L12 21l-7.8-4.5v-9z"/>'],
  ['#ff8bd0', '<path d="M9 3h6v6h6v6h-6v6H9v-6H3V9h6z"/>'],
  ['#e9e1ff', '<path d="M15 3a9 9 0 1 0 0 18 7 7 0 1 1 0-18z"/>'],
  ['#ff6b4a', '<path d="M12 20.5C4 14.5 3 10 3 8a4.8 4.8 0 0 1 9-2 4.8 4.8 0 0 1 9 2c0 2-1 6.5-9 12.5z"/>'],
  ['#b6ff5c', '<path d="M13 2L5 13.5h6L10 22l9-12h-6z"/>'],
];
const LEVELS = [[3, 4, 6], [4, 4, 8], [4, 5, 10]];

NOIR.css('memory', `.mem{max-width:380px;gap:8px}
.mem .card3{perspective:700px;aspect-ratio:3/4;border-radius:14px;min-width:0}
.mem .card3 button{position:relative;width:100%;height:100%;transform-style:preserve-3d;transition:transform .32s;border-radius:14px}
.mem .card3.up button{transform:rotateY(180deg)}
.mem .f{position:absolute;inset:0;border-radius:14px;backface-visibility:hidden;-webkit-backface-visibility:hidden;display:grid;place-items:center;border:1px solid var(--line2)}
.mem .back{background:repeating-linear-gradient(45deg,var(--dusk),var(--dusk) 6px,var(--dusk2) 6px,var(--dusk2) 12px)}
.mem .front{background:var(--night);transform:rotateY(180deg)}
.mem .front svg{width:60%;height:60%}
.mem .card3.ok .front{border-color:var(--win);box-shadow:0 0 14px -2px var(--win)}`);

NOIR.registerGame({
  id: 'memory', name: 'حافظه', tag: 'فکری', accent: '#4ac8ff',
  desc: 'کارت‌ها رو برگردون و جفت‌های هم‌شکل رو پیدا کن. هر چی سریع‌تر و با اشتباه کمتر، امتیاز بیشتر.',
  rules: ['هر بار دو کارت برگردون.', 'هر حرکت اضافه و هر ثانیه امتیازت رو کم می‌کنه.'],
  diffs: ['آسون', 'متوسط', 'سخت'], defaultDiff: 1,
  icon: '<svg viewBox="0 0 48 48" fill="none" stroke="currentColor" stroke-width="3"><rect x="6" y="9" width="17" height="24" rx="3" fill="currentColor" fill-opacity=".18"/><rect x="25" y="15" width="17" height="24" rx="3"/><circle cx="33.5" cy="27" r="4"/></svg>',
  mount(stage, gx) {
    const [cols, rows, pairs] = LEVELS[gx.diff];
    const deck = [];
    for (let i = 0; i < pairs; i++) deck.push(i, i);
    for (let i = deck.length - 1; i > 0; i--) { const j = gx.rand(i + 1); [deck[i], deck[j]] = [deck[j], deck[i]]; }
    let open = [], matched = new Set(), moves = 0, lock = false, started = 0;
    stage.innerHTML = `<div class="grid mem" id="mg" style="grid-template-columns:repeat(${cols},minmax(0,1fr))">${deck.map((s, i) => `<div class="card3" data-i="${i}"><button aria-label="کارت ${gx.fa(i + 1)}">
      <span class="f back"></span><span class="f front"><svg viewBox="0 0 24 24" fill="${SYM[s][0]}">${SYM[s][1]}</svg></span></button></div>`).join('')}</div>`;
    const mg = stage.querySelector('#mg');
    const cards = [...mg.children];
    const bonus = () => Math.max(0, Math.round(pairs * 70 - gx.elapsed() * 2.5 - Math.max(0, moves - pairs) * 8));
    const hud = () => gx.hud([['حرکت', gx.fa(moves)], ['جفت‌ها', `${gx.fa(matched.size / 2)} از ${gx.fa(pairs)}`], ['زمان', gx.fa(Math.floor(started ? gx.elapsed() : 0))]]);
    hud();
    gx.interval(hud, 500);
    gx.listen(mg, 'click', e => {
      const c = e.target.closest('.card3');
      if (!c || lock) return;
      const i = +c.dataset.i;
      if (open.includes(i) || matched.has(i)) return;
      if (!started) started = 1;
      open.push(i); c.classList.add('up'); gx.sfx('tap'); gx.haptic('light');
      if (open.length < 2) return;
      moves++; lock = true;
      const [a, b] = open;
      if (deck[a] === deck[b]) {
        matched.add(a); matched.add(b); cards[a].classList.add('ok'); cards[b].classList.add('ok');
        open = []; lock = false; gx.sfx('good'); gx.haptic('medium'); hud();
        if (matched.size === deck.length) {
          const score = pairs * 100 + bonus();
          gx.timeout(() => gx.finish({score, win: true, title: 'همه‌ی جفت‌ها پیدا شد', summary: `${gx.fa(moves)} حرکت در ${gx.fa(Math.round(gx.elapsed()))} ثانیه`, detail: {moves, pairs}}), 600);
        }
      } else {
        gx.timeout(() => { cards[a].classList.remove('up'); cards[b].classList.remove('up'); open = []; lock = false; }, 750);
      }
      hud();
    });
    gx.hint(`${gx.fa(pairs)} جفت پنهون شده`);
  },
});
})();
