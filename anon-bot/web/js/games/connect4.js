/* چهار در یک ردیف: در برابر کامپیوتر با minimax */
(() => {
const COLS = 7, ROWS = 6;
const HUMAN = 1, AI = 2;

function lines() {
  const out = [];
  for (let r = 0; r < ROWS; r++) for (let c = 0; c < COLS; c++)
    for (const [dr, dc] of [[0, 1], [1, 0], [1, 1], [1, -1]]) {
      const cells = [];
      for (let k = 0; k < 4; k++) { const y = r + dr * k, x = c + dc * k; if (y < 0 || y >= ROWS || x < 0 || x >= COLS) break; cells.push(y * COLS + x); }
      if (cells.length === 4) out.push(cells);
    }
  return out;
}
const LINES = lines();
const winner = b => { for (const l of LINES) { const v = b[l[0]]; if (v && v === b[l[1]] && v === b[l[2]] && v === b[l[3]]) return {p: v, cells: l}; } return null; };
const dropRow = (b, c) => { for (let r = ROWS - 1; r >= 0; r--) if (!b[r * COLS + c]) return r; return -1; };
const moves = b => [3, 2, 4, 1, 5, 0, 6].filter(c => !b[c]);

function evaluate(b) {
  let s = 0;
  for (let r = 0; r < ROWS; r++) if (b[r * COLS + 3] === AI) s += 3; else if (b[r * COLS + 3] === HUMAN) s -= 3;
  for (const l of LINES) {
    let a = 0, h = 0;
    for (const i of l) { if (b[i] === AI) a++; else if (b[i] === HUMAN) h++; }
    if (a && h) continue;
    if (a === 3) s += 6; else if (a === 2) s += 2;
    if (h === 3) s -= 7; else if (h === 2) s -= 2;
  }
  return s;
}
function search(b, depth, alpha, beta, turn) {
  const w = winner(b);
  if (w) return {s: w.p === AI ? 100000 + depth : -100000 - depth};
  const ms = moves(b);
  if (!ms.length) return {s: 0};
  if (depth === 0) return {s: evaluate(b)};
  let best = {s: turn === AI ? -Infinity : Infinity, m: ms[0]};
  for (const c of ms) {
    const r = dropRow(b, c);
    b[r * COLS + c] = turn;
    const v = search(b, depth - 1, alpha, beta, turn === AI ? HUMAN : AI).s;
    b[r * COLS + c] = 0;
    if (turn === AI) { if (v > best.s) best = {s: v, m: c}; alpha = Math.max(alpha, v); }
    else { if (v < best.s) best = {s: v, m: c}; beta = Math.min(beta, v); }
    if (alpha >= beta) break;
  }
  return best;
}

NOIR.css('c4', `.c4{max-width:380px;margin:0 auto;padding:8px;border-radius:20px;background:#1b1740;border:1px solid var(--line2);direction:ltr}
.c4 .cols{display:grid;grid-template-columns:repeat(7,1fr);gap:6px}
.c4 .col{display:grid;grid-template-rows:repeat(6,1fr);gap:6px;touch-action:manipulation;border-radius:12px}
.c4 .col:hover:not([disabled]){background:rgba(255,255,255,.05)}
.c4 .hole{aspect-ratio:1;border-radius:50%;background:#0a0818;box-shadow:inset 0 3px 6px rgba(0,0,0,.6);position:relative;overflow:hidden}
.c4 .disc{position:absolute;inset:6%;border-radius:50%;animation:c4drop .34s cubic-bezier(.5,0,.8,.6) both}
.c4 .disc.h{background:radial-gradient(circle at 35% 30%,#ff9cb0,#ff5c7c 55%,#c22a4a)}
.c4 .disc.a{background:radial-gradient(circle at 35% 30%,#ffe3a6,#ffb648 55%,#c47a12)}
.c4 .disc.w{box-shadow:0 0 0 3px #fff,0 0 18px #fff}.c4 .disc.old{animation:none}
@keyframes c4drop{from{transform:translateY(calc(var(--d) * -112%))}}`);

NOIR.registerGame({
  id: 'connect4', name: 'چهار در یک ردیف', tag: 'کلاسیک', accent: '#ff5c7c',
  desc: 'چهار مهره‌ی هم‌رنگ رو توی یک ردیف بیار؛ افقی، عمودی یا اریب. کامپیوتر چند حرکت جلوتر رو حساب می‌کنه.',
  rules: ['روی ستون بزن تا مهره‌ات توش بیفته.', 'سریع‌تر ببری امتیاز بیشتری می‌گیری.'],
  diffs: ['آسون', 'متوسط', 'سخت'], defaultDiff: 1,
  icon: '<svg viewBox="0 0 48 48"><rect x="4" y="8" width="40" height="34" rx="6" fill="none" stroke="currentColor" stroke-width="3"/><circle cx="14" cy="18" r="4" fill="currentColor"/><circle cx="24" cy="18" r="4" fill="currentColor" opacity=".35"/><circle cx="34" cy="18" r="4" fill="currentColor" opacity=".35"/><circle cx="14" cy="30" r="4" fill="currentColor" opacity=".35"/><circle cx="24" cy="30" r="4" fill="currentColor"/><circle cx="34" cy="30" r="4" fill="currentColor"/></svg>',
  mount(stage, gx) {
    const mult = [1, 1.5, 2][gx.diff], depth = [2, 4, 6][gx.diff], slip = [.3, .08, 0][gx.diff];
    const b = Array(COLS * ROWS).fill(0);
    let turn = HUMAN, humanMoves = 0, over = false, last = -1, win = null;
    stage.innerHTML = '<div class="c4"><div class="cols" id="cols"></div></div>';
    const cols = stage.querySelector('#cols');

    function draw() {
      let html = '';
      for (let c = 0; c < COLS; c++) {
        html += `<button class="col" data-c="${c}" aria-label="ستون ${gx.fa(c + 1)}" ${over || turn !== HUMAN || b[c] ? 'disabled' : ''}>`;
        for (let r = 0; r < ROWS; r++) {
          const i = r * COLS + c, v = b[i];
          html += `<span class="hole">${v ? `<span class="disc ${v === HUMAN ? 'h' : 'a'} ${i === last ? '' : 'old'} ${win && win.cells.includes(i) ? 'w' : ''}" style="--d:${r + 1}"></span>` : ''}</span>`;
        }
        html += '</button>';
      }
      cols.innerHTML = html;
      gx.hud([['حرکت‌های تو', gx.fa(humanMoves)], ['نوبت', over ? '–' : turn === HUMAN ? 'تو' : 'کامپیوتر']]);
    }
    function place(c, who) {
      const r = dropRow(b, c);
      if (r < 0) return false;
      b[r * COLS + c] = who; last = r * COLS + c;
      gx.sfx('tap'); gx.haptic('light');
      win = winner(b);
      if (win || !moves(b).length) {
        over = true; draw();
        const hw = win && win.p === HUMAN;
        let score;
        if (hw) score = Math.round((200 + (21 - humanMoves) * 8) * mult);
        else if (!win) score = Math.round(60 * mult);
        else score = Math.min(40, humanMoves * 2);
        gx.hint(hw ? 'بردی' : !win ? 'مساوی شد' : 'کامپیوتر برد');
        gx.timeout(() => gx.finish({score, win: hw, title: hw ? 'بردی' : !win ? 'مساوی شد' : 'کامپیوتر برد', detail: {moves: humanMoves, diff: gx.diff}}), 1000);
        return true;
      }
      return false;
    }
    function aiTurn() {
      let m;
      if (Math.random() < slip) m = gx.pick(moves(b));
      else m = search(b.slice(), depth, -Infinity, Infinity, AI).m;
      if (!place(m, AI)) { turn = HUMAN; gx.hint('نوبت توئه'); draw(); }
    }
    gx.listen(cols, 'click', e => {
      const col = e.target.closest('[data-c]');
      if (!col || over || turn !== HUMAN) return;
      humanMoves++;
      if (place(+col.dataset.c, HUMAN)) return;
      turn = AI; gx.hint('کامپیوتر داره فکر می‌کنه…'); draw();
      gx.timeout(aiTurn, 500);
    });
    gx.hint('نوبت توئه'); draw();
  },
});
})();
