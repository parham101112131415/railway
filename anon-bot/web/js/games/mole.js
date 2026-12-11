/* موش‌زن: ۳۰ ثانیه، موش معمولی، طلایی و بمب */
(() => {
const MOLE = '<svg viewBox="0 0 60 60"><ellipse cx="30" cy="38" rx="20" ry="18" fill="#7a5640"/><ellipse cx="30" cy="44" rx="11" ry="8" fill="#d9b48c"/><circle cx="22" cy="32" r="3.2" fill="#14101c"/><circle cx="38" cy="32" r="3.2" fill="#14101c"/><circle cx="23" cy="31" r="1" fill="#fff"/><circle cx="39" cy="31" r="1" fill="#fff"/><ellipse cx="30" cy="40" rx="4" ry="3" fill="#ff8aa6"/></svg>';
const GOLD = '<svg viewBox="0 0 60 60"><ellipse cx="30" cy="38" rx="20" ry="18" fill="#e8a317"/><ellipse cx="30" cy="44" rx="11" ry="8" fill="#ffe09a"/><circle cx="22" cy="32" r="3.2" fill="#14101c"/><circle cx="38" cy="32" r="3.2" fill="#14101c"/><ellipse cx="30" cy="40" rx="4" ry="3" fill="#ff8aa6"/><path d="M18 20l5 6 7-9 7 9 5-6-2 10H20z" fill="#fff2b0"/></svg>';
const BOMB = '<svg viewBox="0 0 60 60"><circle cx="30" cy="38" r="18" fill="#1c1830" stroke="#ff5c7c" stroke-width="2.5"/><path d="M36 22q6-8 12-4" stroke="#ffb648" stroke-width="3" fill="none" stroke-linecap="round"/><circle cx="49" cy="17" r="3.5" fill="#ffd166"/><path d="M22 36l5 4M27 36l-5 4M33 36l5 4M38 36l-5 4" stroke="#ff5c7c" stroke-width="2.5" stroke-linecap="round"/></svg>';

NOIR.css('mole', `.mole-grid{max-width:340px;grid-template-columns:repeat(3,1fr);gap:12px}
.hole2{position:relative;aspect-ratio:1/.82;border-radius:50%/42%;background:radial-gradient(ellipse at 50% 60%,#050309 55%,#1d1830 56%);overflow:hidden;touch-action:manipulation;border:0}
.hole2 .m{position:absolute;left:12%;right:12%;bottom:4%;top:8%;transform:translateY(105%);transition:transform .11s ease-out;pointer-events:none}
.hole2.up .m{transform:none}.hole2.hit .m{transform:translateY(30%) scale(.9);filter:brightness(1.6)}
.hole2 .pts{position:absolute;inset:0;display:grid;place-items:center;font-weight:800;font-size:20px;opacity:0;pointer-events:none}
.hole2 .pts.show{animation:mpts .6s ease-out}@keyframes mpts{0%{opacity:1;transform:translateY(0)}100%{opacity:0;transform:translateY(-34px)}}`);

NOIR.registerGame({
  id: 'mole', name: 'موش‌زن', tag: 'سرعتی', accent: '#d19a6a',
  desc: 'سی ثانیه وقت داری. موش‌ها رو بزن، موش طلایی امتیاز بیشتری داره و به بمب‌ها دست نزن.',
  rules: ['پشت سر هم زدن بدون اشتباه، امتیاز پاداش می‌ده.', 'بمب ۱۵ امتیاز کم می‌کنه و ردیفت رو می‌شکنه.'],
  diffs: ['آسون', 'متوسط', 'سخت'], defaultDiff: 1,
  icon: '<svg viewBox="0 0 48 48"><ellipse cx="24" cy="38" rx="17" ry="6" fill="currentColor" fill-opacity=".25"/><path d="M11 36c0-12 5-20 13-20s13 8 13 20z" fill="none" stroke="currentColor" stroke-width="3"/><circle cx="19" cy="27" r="2" fill="currentColor"/><circle cx="29" cy="27" r="2" fill="currentColor"/></svg>',
  mount(stage, gx) {
    const TOTAL = 30, life0 = [1050, 850, 680][gx.diff], gap0 = [850, 700, 560][gx.diff], maxUp = [2, 2, 3][gx.diff];
    let score = 0, combo = 0, bestCombo = 0, hits = 0, left = TOTAL, up = new Map(), ended = false;
    stage.innerHTML = `<div class="grid mole-grid" id="mg">${Array.from({length: 9}, (_, i) => `<button class="hole2" data-i="${i}" aria-label="سوراخ ${gx.fa(i + 1)}"><span class="m"></span><span class="pts"></span></button>`).join('')}</div>`;
    const holes = [...stage.querySelectorAll('.hole2')];
    const hud = () => gx.hud([['زمان', gx.fa(Math.ceil(left))], ['امتیاز', gx.fa(score)], ['ردیف', gx.fa(combo)]]);
    const pop = (i, text, color) => { const p = holes[i].querySelector('.pts'); p.textContent = text; p.style.color = color; p.classList.remove('show'); void p.offsetWidth; p.classList.add('show'); };
    function down(i) { const h = holes[i]; h.classList.remove('up'); up.delete(i); }
    function spawn() {
      if (ended) return;
      const free = holes.map((_, i) => i).filter(i => !up.has(i) && !holes[i].classList.contains('hit'));
      if (up.size < maxUp && free.length) {
        const i = gx.pick(free), r = Math.random();
        const type = r < .1 ? 'gold' : r < .24 ? 'bomb' : 'mole';
        const prog = 1 - left / TOTAL;
        const life = (life0 - prog * 280) * (type === 'gold' ? .8 : 1);
        const h = holes[i];
        h.querySelector('.m').innerHTML = type === 'gold' ? GOLD : type === 'bomb' ? BOMB : MOLE;
        h.classList.add('up');
        const t = gx.timeout(() => { if (up.get(i) === rec) { down(i); if (type !== 'bomb') combo = 0; hud(); } }, life);
        const rec = {type, t}; up.set(i, rec);
      }
      gx.timeout(spawn, Math.max(300, gap0 - (1 - left / TOTAL) * 280) * (.75 + Math.random() * .5));
    }
    gx.listen(stage.querySelector('#mg'), 'pointerdown', e => {
      const h = e.target.closest('.hole2');
      if (!h || ended) return;
      e.preventDefault();
      const i = +h.dataset.i, rec = up.get(i);
      if (!rec) { combo = 0; gx.haptic('light'); hud(); return; }
      clearTimeout(rec.t); up.delete(i);
      h.classList.add('hit');
      gx.timeout(() => { h.classList.remove('up', 'hit'); }, 160);
      if (rec.type === 'bomb') {
        score = Math.max(0, score - 15); combo = 0; gx.sfx('bad'); gx.haptic('error'); pop(i, '−۱۵', '#ff5c7c');
      } else {
        const base = rec.type === 'gold' ? 30 : 10, bonus = Math.min(10, combo * 2);
        score += base + bonus; combo++; hits++; bestCombo = Math.max(bestCombo, combo);
        gx.sfx(rec.type === 'gold' ? 'coin' : 'pop'); gx.haptic('medium'); pop(i, '+' + gx.fa(base + bonus), rec.type === 'gold' ? '#ffd166' : '#5be3b0');
      }
      hud();
    });
    gx.interval(() => {
      left -= .1; hud();
      if (left <= 0 && !ended) {
        ended = true; left = 0; hud(); holes.forEach((_, i) => down(i));
        gx.finish({score, win: true, title: 'وقت تموم شد', summary: `${gx.fa(hits)} موش زدی، بهترین ردیف ${gx.fa(bestCombo)}`, detail: {hits, bestCombo}});
      }
    }, 100);
    hud(); gx.hint('سریع باش'); gx.timeout(spawn, 600);
  },
});
})();
