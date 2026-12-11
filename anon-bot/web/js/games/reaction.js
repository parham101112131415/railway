/* سرعت واکنش: پنج دور */
(() => {
NOIR.css('reaction', `.rx{display:grid;place-items:center;min-height:300px;border-radius:24px;text-align:center;padding:20px;cursor:pointer;
  background:var(--night);border:1px solid var(--line2);touch-action:manipulation;transition:background .08s}
.rx.wait{background:#3a1420;border-color:var(--lose)}.rx.go{background:#0f3d2e;border-color:var(--win)}
.rx b{font-size:30px;display:block}.rx span{color:var(--muted)}
.rx-times{display:flex;gap:8px;justify-content:center;margin-top:12px}
.rx-times i{font-style:normal;min-width:54px;padding:6px 8px;border-radius:10px;background:var(--night);border:1px solid var(--line);font-size:13px;text-align:center}`);

NOIR.registerGame({
  id: 'reaction', name: 'سرعت واکنش', tag: 'سرعتی', accent: '#5be3b0',
  desc: 'وقتی صفحه سبز شد، سریع‌تر از هر وقت دیگه بزن. پنج دور داری و میانگین‌ات امتیازت می‌شه.',
  rules: ['تا سبز نشده نزن؛ هر شروع زودهنگام ۱۰۰ امتیاز کم می‌کنه.', 'میانگین زیر ۲۵۰ میلی‌ثانیه خیلی خوبه.'],
  icon: '<svg viewBox="0 0 48 48" fill="none" stroke="currentColor" stroke-width="3" stroke-linejoin="round"><path d="M27 4L10 27h12l-3 17 19-25H26z" fill="currentColor" fill-opacity=".2"/></svg>',
  mount(stage, gx) {
    const ROUNDS = 5;
    let state = 'idle', round = 0, t0 = 0, falseStarts = 0, times = [];
    stage.innerHTML = '<div class="rx" id="rx"></div><div class="rx-times" id="rt"></div>';
    const rx = stage.querySelector('#rx'), rt = stage.querySelector('#rt');
    let timer;

    function paint(cls, big, small) { rx.className = 'rx ' + cls; rx.innerHTML = `<div><b>${big}</b><span>${small || ''}</span></div>`; }
    function hud() {
      gx.hud([['دور', `${gx.fa(Math.min(round + 1, ROUNDS))} از ${gx.fa(ROUNDS)}`], ['شروع زودهنگام', gx.fa(falseStarts)]]);
      rt.innerHTML = times.map(t => `<i class="num">${gx.fa(t)}</i>`).join('');
    }
    function arm() {
      state = 'wait'; paint('wait', 'صبر کن…', 'تا رنگ سبز نشده نزن');
      timer = gx.timeout(() => {
        state = 'go'; paint('go', 'حالا بزن', '');
        requestAnimationFrame(() => { t0 = performance.now(); });
        t0 = performance.now();
      }, 1200 + Math.random() * 2600);
    }
    function press() {
      if (state === 'idle') { arm(); return; }
      if (state === 'wait') {
        clearTimeout(timer); falseStarts++; gx.sfx('bad'); gx.haptic('error');
        paint('', 'زود بود', 'بزن تا همین دور دوباره شروع شه'); state = 'idle'; hud(); return;
      }
      if (state === 'go') {
        const ms = Math.round(performance.now() - t0);
        times.push(ms); round++; gx.sfx('good'); gx.haptic('medium'); hud();
        if (round >= ROUNDS) {
          state = 'done';
          const avg = Math.round(times.reduce((a, b) => a + b, 0) / ROUNDS);
          paint('', `${gx.fa(avg)} میلی‌ثانیه`, 'میانگین پنج دور');
          const score = Math.max(0, Math.round((650 - avg) * 2) - 100 * falseStarts);
          gx.timeout(() => gx.finish({score, win: true, title: avg < 250 ? 'برق‌آسا' : 'تموم شد', summary: `میانگین ${gx.fa(avg)} میلی‌ثانیه`, detail: {avg, falseStarts}}), 900);
        } else { state = 'idle'; paint('', `${gx.fa(ms)} میلی‌ثانیه`, 'بزن تا دور بعد شروع شه'); }
      }
    }
    gx.listen(rx, 'pointerdown', e => { e.preventDefault(); press(); });
    gx.listen(window, 'keydown', e => { if (e.code === 'Space') { e.preventDefault(); press(); } });
    paint('', 'آماده‌ای؟', 'بزن تا دور اول شروع شه'); hud();
    gx.hint('');
  },
});
})();
