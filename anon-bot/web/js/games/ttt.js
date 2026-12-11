/* دوز: سه دور در برابر کامپیوتر */
(() => {
const LINES = [[0,1,2],[3,4,5],[6,7,8],[0,3,6],[1,4,7],[2,5,8],[0,4,8],[2,4,6]];
const winLine = b => LINES.find(([a, c, d]) => b[a] && b[a] === b[c] && b[a] === b[d]) || null;

function solve(b, turn, ai, depth = 0) {
  const w = winLine(b);
  if (w) return {s: b[w[0]] === ai ? 10 - depth : depth - 10};
  if (b.every(Boolean)) return {s: 0};
  let best = null;
  for (let i = 0; i < 9; i++) {
    if (b[i]) continue;
    b[i] = turn;
    const r = solve(b, turn === 'X' ? 'O' : 'X', ai, depth + 1);
    b[i] = '';
    if (best === null || (turn === ai ? r.s > best.s : r.s < best.s)) best = {s: r.s, m: i};
  }
  return best;
}

const X = '<svg viewBox="0 0 40 40" width="62%" height="62%"><path d="M8 8L32 32M32 8L8 32" stroke="var(--accent)" stroke-width="5" stroke-linecap="round" fill="none"/></svg>';
const O = '<svg viewBox="0 0 40 40" width="62%" height="62%"><circle cx="20" cy="20" r="12" stroke="#f3effb" stroke-width="5" fill="none"/></svg>';

NOIR.css('ttt', `.ttt{max-width:340px;grid-template-columns:repeat(3,1fr);gap:8px}
.ttt .cell{font-size:0;border-radius:16px}.ttt .cell.w{background:color-mix(in srgb,var(--win) 22%,var(--dusk));border-color:var(--win)}
.ttt .cell svg{animation:tttpop .18s ease-out}@keyframes tttpop{from{transform:scale(.3);opacity:0}}`);

NOIR.registerGame({
  id: 'ttt', name: 'دوز', tag: 'کلاسیک', accent: '#9b8cff',
  desc: 'سه دور با کامپیوتر بازی کن. هر برد ۱۰۰ امتیاز و هر مساوی ۵۰ امتیاز داره.',
  rules: ['تو ✕ هستی و دور اول رو شروع می‌کنی.', 'سختی هم ضریب امتیاز رو بالا می‌بره: ۱ و ۱٫۵ و ۲ برابر.'],
  diffs: ['آسون', 'متوسط', 'سخت'], defaultDiff: 1,
  icon: '<svg viewBox="0 0 48 48" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round"><path d="M18 6v36M30 6v36M6 18h36M6 30h36" opacity=".5"/><path d="M8 8l8 8M16 8l-8 8"/><circle cx="36" cy="36" r="5"/></svg>',
  mount(stage, gx) {
    const mult = [1, 1.5, 2][gx.diff], blunder = [.45, .2, 0][gx.diff];
    let round = 0, wins = 0, draws = 0, losses = 0, b, over, humanTurn, hl = null;
    stage.innerHTML = '<div class="grid ttt" id="tb"></div>';
    const tb = stage.querySelector('#tb');
    const score = () => Math.round((wins * 100 + draws * 50) * mult);

    function draw() {
      tb.innerHTML = b.map((v, i) => `<button class="cell ${hl && hl.includes(i) ? 'w' : ''}" data-i="${i}" ${v || over || !humanTurn ? 'disabled' : ''} aria-label="خانه ${gx.fa(i + 1)}">${v === 'X' ? X : v === 'O' ? O : ''}</button>`).join('');
      gx.hud([['دور', `${gx.fa(Math.min(round + 1, 3))} از ${gx.fa(3)}`], ['برد / مساوی / باخت', `${gx.fa(wins)} / ${gx.fa(draws)} / ${gx.fa(losses)}`], ['امتیاز', gx.fa(score())]]);
    }
    function newRound() {
      b = Array(9).fill(''); over = false; hl = null;
      humanTurn = round % 2 === 0;
      gx.hint(humanTurn ? 'نوبت توئه' : 'کامپیوتر داره فکر می‌کنه…');
      draw();
      if (!humanTurn) gx.timeout(aiMove, 600);
    }
    function end() {
      const w = winLine(b);
      over = true;
      if (w) { hl = w; if (b[w[0]] === 'X') { wins++; gx.sfx('win'); gx.hint('این دور رو بردی'); } else { losses++; gx.sfx('bad'); gx.hint('این دور رو باختی'); } }
      else { draws++; gx.hint('مساوی شد'); gx.sfx('tap'); }
      round++; draw();
      if (round >= 3) gx.timeout(() => gx.finish({score: score(), win: wins >= 2, title: wins >= 2 ? 'سری رو بردی' : wins + draws * .5 >= 1.5 ? 'سری تموم شد' : 'سری رو باختی',
        summary: `${gx.fa(wins)} برد، ${gx.fa(draws)} مساوی، ${gx.fa(losses)} باخت`, detail: {wins, draws, losses, diff: gx.diff}}), 900);
      else gx.timeout(newRound, 1100);
    }
    function aiMove() {
      const empty = b.map((v, i) => v ? -1 : i).filter(i => i >= 0);
      let m;
      if (Math.random() < blunder) m = gx.pick(empty);
      else if (empty.length === 9) m = gx.pick([0, 2, 4, 6, 8]);
      else m = solve(b.slice(), 'O', 'O').m;
      b[m] = 'O'; gx.sfx('tap'); gx.haptic('light');
      if (winLine(b) || b.every(Boolean)) return end();
      humanTurn = true; gx.hint('نوبت توئه'); draw();
    }
    gx.listen(tb, 'click', e => {
      const c = e.target.closest('[data-i]');
      if (!c || over || !humanTurn) return;
      const i = +c.dataset.i;
      if (b[i]) return;
      b[i] = 'X'; gx.sfx('tap'); gx.haptic('light');
      if (winLine(b) || b.every(Boolean)) return end();
      humanTurn = false; gx.hint('کامپیوتر داره فکر می‌کنه…'); draw();
      gx.timeout(aiMove, 450 + gx.rand(350));
    });
    newRound();
  },
});
})();
