/* تایپ سریع: سه جمله، سرعت و دقت */
(() => {
const PHRASES = {
  0: [
    'هر شب یک ستاره در آسمان روشن است',
    'باران آرام بر شیشه پنجره فرود آمد',
    'شهر خوابیده و خیابان خالی است',
    'موسیقی راهی برای گفتن حرف دل است',
    'امشب ماه بالای شهر می درخشد',
    'آرام برو اما هرگز از حرکت نایست',
    'ساعت از نیمه شب گذشته و شهر بیدار است',
    'دوستی مثل نور در شب تاریک است',
    'بازی را جدی بگیر و از آن لذت ببر',
    'هیچ راهی کوتاه تر از تلاش نیست',
  ],
  1: [
    'the night is young and so are we',
    'keep your focus and trust the process',
    'neon lights flicker above the empty street',
    'music turns a quiet room into a universe',
    'small steps every day build big results',
    'after midnight the city starts to dream',
    'play fast but never lose your calm',
    'every great record starts with one try',
  ],
};
const norm = s => s.replace(/[‌‍]/g, '').replace(/ي/g, 'ی').replace(/ك/g, 'ک')
  .replace(/[۰-۹]/g, d => '۰۱۲۳۴۵۶۷۸۹'.indexOf(d)).replace(/[٠-٩]/g, d => '٠١٢٣٤٥٦٧٨٩'.indexOf(d))
  .replace(/\s+/g, ' ');

NOIR.css('typing', `.ty-phrase{padding:18px 16px;border-radius:18px;background:var(--night);border:1px solid var(--line2);font-size:22px;line-height:2;text-align:center;min-height:120px;display:grid;place-items:center}
.ty-phrase.en{direction:ltr;font-size:20px}
.ty-phrase .ok{color:var(--win)}.ty-phrase .bad{color:var(--lose);text-decoration:underline}.ty-phrase .cur{border-bottom:2px solid var(--accent)}.ty-phrase .todo{color:var(--muted)}
.ty-bar{height:6px;border-radius:6px;background:var(--dusk2);margin:12px 0;overflow:hidden}.ty-bar b{display:block;height:100%;background:var(--accent);transition:width .15s}
.ty-in{font-size:18px;text-align:center}`);

NOIR.registerGame({
  id: 'typing', name: 'تایپ سریع', tag: 'سرعتی', accent: '#ffb648',
  desc: 'سه جمله رو بدون غلط و تا می‌تونی تند تایپ کن. امتیازت از سرعت و دقتت حساب می‌شه.',
  rules: ['تایمر با اولین حرف شروع می‌شه.', 'اشتباه رو با پاک‌کن درست کن؛ هر اشتباه دقتت رو پایین می‌آره.'],
  diffs: ['فارسی', 'انگلیسی'], diffLabel: 'زبان',
  icon: '<svg viewBox="0 0 48 48" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round"><rect x="4" y="12" width="40" height="24" rx="5"/><path d="M11 20h2M19 20h2M27 20h2M35 20h2M11 27h2M35 27h2M18 28h12" /></svg>',
  mount(stage, gx) {
    const lang = gx.diff;
    const set = PHRASES[lang].slice();
    const phrases = [];
    while (phrases.length < 3) phrases.push(set.splice(gx.rand(set.length), 1)[0]);
    let idx = 0, typed = '', errors = 0, totalChars = 0, active = 0, t0 = 0, done = false;

    stage.innerHTML = `<div class="ty-phrase ${lang ? 'en' : ''}" id="tp"></div><div class="ty-bar"><b id="tbar" style="width:0"></b></div>
      <input class="input ty-in" id="ti" dir="${lang ? 'ltr' : 'rtl'}" lang="${lang ? 'en' : 'fa'}" autocomplete="off" autocorrect="off" autocapitalize="none" spellcheck="false" enterkeyhint="done" placeholder="${lang ? 'type here' : 'اینجا تایپ کن'}">`;
    const tp = stage.querySelector('#tp'), ti = stage.querySelector('#ti'), bar = stage.querySelector('#tbar');

    function render() {
      const target = norm(phrases[idx]), v = norm(typed);
      tp.innerHTML = '<div>' + [...target].map((ch, i) => {
        const cls = i < v.length ? (v[i] === ch ? 'ok' : 'bad') : i === v.length ? 'cur todo' : 'todo';
        return `<span class="${cls}">${ch === ' ' ? '&nbsp;' : gx.esc(ch)}</span>`;
      }).join('') + '</div>';
      bar.style.width = `${((idx + Math.min(1, v.length / target.length)) / 3) * 100}%`;
    }
    const wpm = () => active ? (totalChars / 5) / (active / 60) : 0;
    function hud() {
      const acc = totalChars + errors ? Math.round(totalChars / (totalChars + errors) * 100) : 100;
      gx.hud([['جمله', `${gx.fa(idx + 1)} از ${gx.fa(3)}`], ['سرعت', gx.fa(Math.round(wpm()))], ['دقت', gx.fa(acc) + '٪']]);
    }
    let prevLen = 0;
    gx.listen(ti, 'input', () => {
      if (done) return;
      if (!t0) t0 = performance.now();
      const target = norm(phrases[idx]), v = norm(ti.value);
      if (v.length > prevLen) {
        // count every new character that does not match its place
        for (let i = prevLen; i < v.length; i++) if (v[i] !== target[i]) errors++;
        if (v.length > prevLen) gx.sfx('tap');
      }
      prevLen = v.length; typed = ti.value;
      active = (performance.now() - t0) / 1000;
      render(); hud();
      if (v === target) {
        totalChars += target.length; idx++; ti.value = ''; typed = ''; prevLen = 0; gx.sfx('good'); gx.haptic('medium');
        if (idx >= 3) {
          done = true; active = (performance.now() - t0) / 1000; ti.blur();
          const acc = totalChars / (totalChars + errors), speed = wpm();
          const score = Math.round(speed * 10 * acc);
          bar.style.width = '100%'; hud();
          gx.finish({score, win: true, title: 'تموم شد', summary: `${gx.fa(Math.round(speed))} کلمه در دقیقه با دقت ${gx.fa(Math.round(acc * 100))}٪`, detail: {wpm: Math.round(speed), acc: Math.round(acc * 100)}});
        } else { render(); hud(); }
      }
    });
    gx.interval(() => { if (t0 && !done) { active = (performance.now() - t0) / 1000; hud(); } }, 500);
    render(); hud();
    setTimeout(() => ti.focus(), 50);
    gx.hint('');
  },
});
})();
