/* NOIR owner panel — Parham-only section + broadcast for all owners.
   Visibility is decided by the server (state.is_parham / role); every
   endpoint re-checks server-side, so hiding here is only cosmetic. */
(function () {
  'use strict';
  const FA = '۰۱۲۳۴۵۶۷۸۹';
  const TICKS = [[0, 0], [250, 1000], [500, 1000000], [750, 1000000000], [1000, 1000000000000]];
  const O = {
    data: null, loading: false, view: null, bcPreview: '', bcStatus: null, giveMode: 'add',
    cards: {
      xp: {amount: 0n, mode: 'add'},
      coins: {amount: 0n, mode: 'add'},
    },
  };

  function faNum(big) {
    let s = BigInt(big).toString(), out = '', c = 0;
    const neg = s.startsWith('-'); if (neg) s = s.slice(1);
    for (let i = s.length - 1; i >= 0; i--) {
      out = FA[+s[i]] + out; c++;
      if (c % 3 === 0 && i > 0) out = '٬' + out;
    }
    return (neg ? '−' : '') + out;
  }
  function parseDigits(str) {
    let d = '';
    for (const ch of String(str || '')) {
      const i = FA.indexOf(ch);
      if (i >= 0) d += i;
      else if (ch >= '0' && ch <= '9') d += ch;
      else if ('٠١٢٣٤٥٦٧٨٩'.includes(ch)) d += '٠١٢٣٤٥٦٧٨٩'.indexOf(ch);
    }
    d = d.replace(/^0+(?=\d)/, '');
    return d === '' ? null : BigInt(d);
  }
  function sliderToValue(pos) {
    if (pos <= 0) return 0n;
    if (pos >= 1000) return 1000000000000n;
    for (let i = 1; i < TICKS.length; i++) {
      if (pos <= TICKS[i][0]) {
        const [p0, v0] = TICKS[i - 1], [p1, v1] = TICKS[i];
        const raw = v0 + (v1 - v0) * (pos - p0) / (p1 - p0);
        const step = i === 1 ? 1 : i === 2 ? 500 : i === 3 ? 500000 : 500000000;
        return BigInt(Math.round(raw / step) * step);
      }
    }
    return 1000000000000n;
  }
  function valueToSlider(v) {
    if (v <= 0n) return 0;
    if (v >= 1000000000000n) return 1000;
    const n = Number(v);
    for (let i = 1; i < TICKS.length; i++) {
      if (n <= TICKS[i][1]) {
        const [p0, v0] = TICKS[i - 1], [p1, v1] = TICKS[i];
        return Math.round(p0 + (p1 - p0) * (n - v0) / (v1 - v0));
      }
    }
    return 1000;
  }
  const esc = s => window.NOIR ? window.NOIR.esc(s) : String(s ?? '');
  const toast = m => window.NOIR && window.NOIR.toast(m);
  const render = () => window.NOIR && window.NOIR.render();
  const api = (p, m, b) => window.NOIR.api(p, m, b);
  const $ = s => document.querySelector(s);

  function isParham() {
    const st = window.NOIRX && window.NOIRX.state;
    return !!(st && (st.is_parham || (st.profile && st.profile.is_parham)));
  }
  function isOwner() {
    const st = window.NOIRX && window.NOIRX.state;
    return !!(st && st.role === 'owner');
  }

  async function loadOwner() {
    if (O.loading || !isParham()) return;
    O.loading = true;
    try { O.data = await api('/api/owner/state'); }
    catch (e) { toast(e.message); }
    O.loading = false;
    render();
  }

  async function act(body, okMsg) {
    try {
      const r = await api('/api/owner/action', 'POST', body);
      if (r.profile && window.NOIR.setMe) window.NOIR.setMe(r.profile);
      if (O.data) {
        if (r.flags) O.data.flags = r.flags;
        if (r.maintenance !== undefined) O.data.maintenance = r.maintenance;
        if (r.shadowbanned) O.data.shadowbanned = r.shadowbanned;
        if (r.mirror_events) O.data.mirror_events = r.mirror_events;
        if (r.profile) O.data.profile = r.profile;
      }
      if (okMsg) toast(typeof okMsg === 'function' ? okMsg(r) : okMsg);
      render();
      return r;
    } catch (e) { toast(e.message); return null; }
  }

  function paintSlider(el) {
    const p = el.value / 10;
    el.style.background = `linear-gradient(to right,var(--accent-2) 0%,var(--accent) ${p}%,var(--dusk2) ${p}%)`;
  }
  function paintCard(kind) {
    const c = O.cards[kind];
    const amt = $(`#own-amt-${kind}`), inp = $(`#own-in-${kind}`),
      sl = $(`#own-sl-${kind}`), btn = $(`#own-apply-${kind}`);
    if (amt) amt.textContent = (c.mode === 'sub' ? '−' : '+') + faNum(c.amount);
    if (inp && document.activeElement !== inp) inp.value = c.amount === 0n ? '' : faNum(c.amount);
    if (sl) { sl.value = valueToSlider(c.amount); paintSlider(sl); }
    if (btn) btn.disabled = c.amount <= 0n;
  }
  function countUp(kind, from, to) {
    const el = $(`#own-bal-${kind}`);
    if (!el) return;
    const diff = BigInt(to) - BigInt(from);
    let start = null;
    function frame(ts) {
      if (!start) start = ts;
      const p = Math.min(1, (ts - start) / 650);
      const eased = 1 - Math.pow(1 - p, 3);
      el.textContent = faNum(BigInt(from) + diff * BigInt(Math.round(eased * 1000)) / 1000n);
      if (p < 1) requestAnimationFrame(frame);
      else el.textContent = faNum(to);
    }
    requestAnimationFrame(frame);
  }

  function cardHTML(kind, title, icon, balance) {
    const c = O.cards[kind];
    return `<div class="card x-card own-card">
      <div class="kv"><b>${icon} ${title}</b>
        <span class="small muted">موجودی: <b class="num" id="own-bal-${kind}">${faNum(balance || 0)}</b></span></div>
      <div class="own-amt num" id="own-amt-${kind}">${c.mode === 'sub' ? '−' : '+'}${faNum(c.amount)}</div>
      <div class="own-sliderbox">
        <input type="range" class="own-slider" id="own-sl-${kind}" min="0" max="1000" step="1"
               value="${valueToSlider(c.amount)}" data-own-slider="${kind}" aria-label="${title}">
        <div class="own-ticks"><span>0</span><span>1K</span><span>1M</span><span>1B</span><span>1T</span></div>
      </div>
      <div class="x-row" style="gap:8px;margin-top:10px">
        <button class="chip" data-own="mode" data-kind="${kind}" data-mode="add" aria-pressed="${c.mode === 'add'}">➕ اضافه کن</button>
        <button class="chip" data-own="mode" data-kind="${kind}" data-mode="sub" aria-pressed="${c.mode === 'sub'}">➖ کم کن</button>
      </div>
      <div class="x-row" style="gap:8px;margin-top:10px">
        <input id="own-in-${kind}" class="input num grow" inputmode="numeric" autocomplete="off"
               placeholder="عدد دستی (هر چقدر)" data-own-input="${kind}"
               value="${c.amount === 0n ? '' : faNum(c.amount)}">
        <button class="btn primary" id="own-apply-${kind}" data-own="apply-self" data-kind="${kind}"
                ${c.amount <= 0n ? 'disabled' : ''}>اعمال کن ✅</button>
      </div>
      <div class="chips" style="margin-top:10px">
        ${[100, 1000, 1000000, 1000000000].map(v =>
          `<button class="chip" data-own="preset" data-kind="${kind}" data-v="${v}">${c.mode === 'sub' ? '−' : '+'}${faNum(v)}</button>`).join('')}
      </div>
      <p class="small muted" style="margin-top:8px">کم کردن هیچ‌وقت موجودی رو منفی نمی‌کنه؛ کفش صفره.</p>
    </div>`;
  }

  function broadcastHTML() {
    const st = O.bcStatus;
    return `<div class="head"><h2>📣 پیام همگانی</h2></div>
    <div class="card x-card">
      <textarea id="own-bc-text" class="input" rows="3" maxlength="4000"
        placeholder="متن پیام برای همه‌ی کاربرا…">${esc(O.bcPreview)}</textarea>
      ${O.bcPreview ? `<div class="own-preview"><b>پیش‌نمایش:</b><br>${esc(O.bcPreview).replace(/\n/g, '<br>')}</div>
      <div class="x-row" style="gap:8px;margin-top:10px">
        <button class="btn grow" data-own="bc-cancel">نه، برگرد</button>
        <button class="btn primary grow" data-own="bc-send">✅ تأیید ارسال</button>
      </div>` : `<button class="btn primary block" style="margin-top:10px" data-own="bc-preview">پیش‌نمایش و ارسال</button>`}
      ${st ? `<p class="small muted" style="margin-top:8px">${st.running
        ? `در حال ارسال هم‌زمان… ${faNum(st.sent + st.failed + (st.blocked || 0))} از ${faNum(st.total)}`
        : `آخرین ارسال: ${faNum(st.sent)} موفق از ${faNum(st.total)}${st.blocked ? ` · ${faNum(st.blocked)} نفر ربات رو بلاک/حذف کردن (بهشون نرسید)` : ''}${st.failed ? ` · ${faNum(st.failed)} خطای دیگه` : ''}`}</p>` : ''}
    </div>`;
  }

  function html() {
    let out = '';
    if (isOwner()) out += broadcastHTML();
    if (!isParham()) return out;
    if (!O.data) {
      loadOwner();
      return out + '<div class="head"><h2>👑 پنل مالک — فقط پرهام</h2></div><div class="card x-card"><p class="small muted">در حال بارگذاری…</p></div>';
    }
    const d = O.data, f = d.flags || {}, p = d.profile || {};
    const sw = (actName, on, label) =>
      `<div class="kv"><span>${label}</span><button class="switch" role="switch" aria-checked="${!!on}"
        aria-label="${label}" data-own="${actName}" data-on="${on ? 0 : 1}"></button></div>`;
    out += `<div class="head"><h2>👑 پنل مالک — فقط پرهام</h2></div>
    ${cardHTML('xp', 'دادن امتیاز به خودم', '⭐', p.xp)}
    ${cardHTML('coins', 'دادن سکه به خودم', '🪙', p.coins)}
    <div class="card x-card">
      <b>🎚️ لول و استریک دستی</b>
      <div class="x-row" style="gap:8px;margin-top:10px">
        <input id="own-level" class="input num grow" inputmode="numeric" placeholder="لول (الان ${faNum((p.level || {}).index || 1)})">
        <button class="btn" data-own="set-level">ثبت لول</button></div>
      <div class="x-row" style="gap:8px;margin-top:8px">
        <input id="own-streak" class="input num grow" inputmode="numeric" placeholder="استریک روز (الان ${faNum(d.streak || 0)})">
        <button class="btn" data-own="set-streak">ثبت استریک</button></div>
      <button class="btn block" style="margin-top:12px" data-own="reset-daily">🔄 ریست محدودیت‌های روزانه‌ی خودم (چرخ + جایزه)</button>
    </div>
    <div class="card x-card">
      ${sw('crown', f.crown, '👑 تاج اختصاصی مالک (بقیه می‌بیننش)')}
      ${sw('invisible', f.invisible, '🫥 نامرئی توی رتبه‌بندی')}
      ${sw('maintenance', d.maintenance, '🔧 حالت تعمیرات (مینی‌اپ برای بقیه بسته)')}
    </div>
    <div class="card x-card">
      <b>🎁 دادن/گرفتن از کاربر</b>
      <input id="own-give-target" class="input num ltr" style="margin-top:10px" inputmode="numeric" placeholder="آیدی عددی کاربر">
      <div class="x-row" style="gap:8px;margin-top:8px">
        <button class="chip grow" data-own="give-mode" data-mode="add" aria-pressed="${O.giveMode === 'add'}">➕ افزودن</button>
        <button class="chip grow" data-own="give-mode" data-mode="sub" aria-pressed="${O.giveMode === 'sub'}">➖ کم کردن</button></div>
      <div class="x-row" style="gap:8px;margin-top:8px">
        <input id="own-give-amount" class="input num grow" inputmode="numeric" placeholder="مقدار">
        ${window.NOIR_UI.dropdownHTML({id: 'own-give-kind', ariaLabel: 'نوع', value: 'coins', options: [{value: 'coins', label: '🪙 سکه'}, {value: 'xp', label: '⭐ امتیاز'}]})}
        <button class="btn primary" data-own="give">اعمال</button></div>
      <p class="small muted" style="margin-top:8px">با دکمه‌ی ➖ کم کردن انتخاب کن؛ لازم نیست منفی تایپ کنی. موجودی کاربر زیر صفر نمی‌ره.</p>
    </div>
    <div class="card x-card">
      <b>👤 پروفایل کامل کاربر / 👻 شدوبن</b>
      <div class="x-row" style="gap:8px;margin-top:10px">
        <input id="own-user-target" class="input num ltr grow" inputmode="numeric" placeholder="آیدی عددی کاربر">
        <button class="btn" data-own="view">ببین</button>
        <button class="btn" data-own="shadow">👻 شدوبن</button></div>
      ${O.view ? `<div class="own-preview">${viewHTML(O.view)}</div>` : ''}
      ${(d.shadowbanned || []).length ? `<p class="small muted" style="margin-top:10px">شدوبن‌شده‌ها:</p>` +
        d.shadowbanned.map(s => `<div class="kv"><span>${esc(s.name || s.user_id)} <span class="muted ltr">${s.username ? '@' + esc(s.username) + ' ' : ''}${s.user_id}</span></span>
          <button class="chip" data-own="unshadow" data-id="${s.user_id}">رفع شدوبن</button></div>`).join('') : ''}
    </div>
    <div class="card x-card">
      <div class="kv"><b>🪞 لاگ میرور</b><button class="chip" data-own="mirror-refresh">🔄 تازه کن</button></div>
      ${(d.mirror_events || []).length ? d.mirror_events.map(e =>
        `<div class="own-log"><span class="muted num">${new Date(e.ts * 1000).toLocaleTimeString('fa-IR', {hour: '2-digit', minute: '2-digit'})}</span>
         <b>${esc(e.name || e.user_id)}</b> ${e.username ? '<span class="muted ltr">@' + esc(e.username) + '</span>' : ''}
         — ${esc(e.action)}${e.detail ? ': ' + esc(e.detail) : ''}</div>`).join('')
        : '<p class="small muted">هنوز رویدادی ثبت نشده.</p>'}
    </div>`;
    requestAnimationFrame(() => { paintCard('xp'); paintCard('coins'); });
    return out;
  }

  function viewHTML(v) {
    const hist = (v.history || []).slice(0, 10).map(h =>
      `<div class="own-log">${esc(h.kind)} ${esc(h.detail || '')} ${h.coins ? faNum(h.coins) + ' 🪙' : ''}</div>`).join('');
    return `<b>${esc(v.display_name || v.name || v.user_id)}</b>
      <span class="muted ltr">${v.username ? '@' + esc(v.username) + ' ' : ''}${v.user_id}</span><br>
      🪙 ${faNum(v.coins)} سکه · ⭐ ${faNum(v.xp)} امتیاز · سطح ${faNum(v.level.index)} (${esc(v.level.title)}) ·
      🔥 استریک ${faNum(v.streak)}<br>
      🎒 ${faNum(v.items_count)} آیتم · 🏆 ${faNum(v.wins_total)} برد · 🎮 ${faNum(v.plays)} بازی
      ${v.blocked ? ' · 🚫 مسدود' : ''}${v.shadowbanned ? ' · 👻 شدوبن' : ''}<br>
      <span class="small muted">آیتم‌ها: ${esc((v.items || []).join('، ') || '—')}</span>
      ${hist ? `<div style="margin-top:6px"><b class="small">سابقه:</b>${hist}</div>` : ''}`;
  }

  async function pollBroadcast() {
    try {
      O.bcStatus = await api('/api/owner/broadcast/status');
      render();
      if (O.bcStatus.running) setTimeout(pollBroadcast, 700);
    } catch { /* keep last status */ }
  }

  document.addEventListener('input', e => {
    const sl = e.target.closest && e.target.closest('[data-own-slider]');
    if (sl) {
      const kind = sl.dataset.ownSlider;
      O.cards[kind].amount = sliderToValue(+sl.value);
      paintCard(kind);
      return;
    }
    const inp = e.target.closest && e.target.closest('[data-own-input]');
    if (inp) {
      const kind = inp.dataset.ownInput;
      const v = parseDigits(inp.value);
      O.cards[kind].amount = v === null ? 0n : v;
      paintCard(kind);
    }
  });

  document.addEventListener('click', async e => {
    const el = e.target.closest && e.target.closest('[data-own]');
    if (!el) return;
    const a = el.dataset.own, kind = el.dataset.kind;
    const val = id => { const i = $(id); return i ? i.value.trim() : ''; };
    if (a === 'mode') { O.cards[kind].mode = el.dataset.mode; render(); }
    else if (a === 'preset') { O.cards[kind].amount += BigInt(el.dataset.v); paintCard(kind); }
    else if (a === 'apply-self') {
      const c = O.cards[kind];
      if (c.amount <= 0n) return;
      const from = kind === 'xp' ? (O.data.profile.xp || 0) : (O.data.profile.coins || 0);
      const r = await act({action: 'adjust_self', kind, mode: c.mode, amount: c.amount.toString()},
        r => `${c.mode === 'sub' ? '➖' : '➕'} ${faNum(Math.abs(r.applied))} ${kind === 'xp' ? 'امتیاز' : 'سکه'} — موجودی: ${faNum(r.after[kind])}`);
      if (r) { c.amount = 0n; render(); countUp(kind, from, r.after[kind]); }
    }
    else if (a === 'set-level') {
      const v = parseDigits(val('#own-level'));
      if (v === null) return toast('لول رو وارد کن.');
      await act({action: 'set_level', level: v.toString()}, '🎚️ لولت ثبت شد');
    }
    else if (a === 'set-streak') {
      const v = parseDigits(val('#own-streak'));
      if (v === null) return toast('استریک رو وارد کن.');
      const r = await act({action: 'set_streak', streak: v.toString()}, '🔥 استریکت ثبت شد');
      if (r && O.data) O.data.streak = Number(v);
    }
    else if (a === 'reset-daily') await act({action: 'reset_daily'}, '🔄 محدودیت‌های امروزت ریست شد؛ دوباره بچرخون و بگیر');
    else if (a === 'crown') await act({action: 'crown', on: el.dataset.on === '1'},
      el.dataset.on === '1' ? '👑 تاجت روشن شد' : 'تاج خاموش شد');
    else if (a === 'invisible') await act({action: 'invisible', on: el.dataset.on === '1'},
      el.dataset.on === '1' ? '🫥 از رتبه‌بندی غیب شدی' : '👀 برگشتی به رتبه‌بندی');
    else if (a === 'maintenance') await act({action: 'maintenance', on: el.dataset.on === '1'},
      el.dataset.on === '1' ? '🔧 حالت تعمیرات روشن شد' : '✅ مینی‌اپ برای همه باز شد');
    else if (a === 'give-mode') {
      const keep = {t: val('#own-give-target'), amt: val('#own-give-amount')};
      O.giveMode = el.dataset.mode === 'sub' ? 'sub' : 'add'; render();
      const tEl = $('#own-give-target'), aEl = $('#own-give-amount');
      if (tEl) tEl.value = keep.t || ''; if (aEl) aEl.value = keep.amt || '';
    }
    else if (a === 'give') {
      const target = val('#own-give-target');
      const rawAmt = String(val('#own-give-amount') || '').replace(/[^0-9]/g, '');
      const amount = rawAmt ? String((O.giveMode === 'sub' ? -1 : 1) * Number(rawAmt)) : '';
      const k = val('#own-give-kind') || 'coins';
      if (!target || !amount) return toast('آیدی و مقدار رو وارد کن.');
      await act({action: 'adjust_user', target, kind: k, amount, mode: O.giveMode},
        r => `✅ انجام شد — موجودی کاربر: ${faNum(r.after[k])} ${k === 'xp' ? 'امتیاز' : 'سکه'}`);
    }
    else if (a === 'view') {
      const target = val('#own-user-target');
      if (!target) return toast('آیدی کاربر رو وارد کن.');
      const r = await act({action: 'profile_view', target});
      if (r) { O.view = r.view; render(); }
    }
    else if (a === 'shadow') {
      const target = val('#own-user-target');
      if (!target) return toast('آیدی کاربر رو وارد کن.');
      await act({action: 'shadowban', target, on: true}, '👻 شدوبن شد؛ پیاماش دیگه نمی‌رسه');
    }
    else if (a === 'unshadow') await act({action: 'shadowban', target: el.dataset.id, on: false}, '✅ رفع شدوبن شد');
    else if (a === 'mirror-refresh') {
      const r = await act({action: 'mirror_log'});
      if (r && O.data) { O.data.mirror_events = r.mirror_events; render(); }
    }
    else if (a === 'bc-preview') {
      const text = val('#own-bc-text');
      if (!text) return toast('متن پیام رو بنویس.');
      O.bcPreview = text; render();
    }
    else if (a === 'bc-cancel') { O.bcPreview = ''; render(); }
    else if (a === 'bc-send') {
      try {
        const r = await api('/api/owner/broadcast', 'POST', {text: O.bcPreview});
        O.bcPreview = '';
        toast(`📣 ارسال شروع شد برای ${faNum(r.total)} کاربر`);
        pollBroadcast();
      } catch (err) { toast(err.message); }
    }
  });

  const style = document.createElement('style');
  style.textContent = `
    .own-amt{font-size:34px;font-weight:800;text-align:center;margin:8px 0 2px;color:#3fe0ff}
    .own-card .own-amt{color:inherit}
    .own-sliderbox{direction:ltr;padding:6px 2px 0}
    .own-slider{-webkit-appearance:none;appearance:none;width:100%;height:12px;border-radius:99px;background:#2a2440;outline:none}
    .own-slider::-webkit-slider-thumb{-webkit-appearance:none;width:36px;height:36px;border-radius:50%;
      background:radial-gradient(circle at 35% 30%,#cdb4ff,#8a5cff 70%);border:3px solid #e6dbff;
      box-shadow:0 0 18px rgba(155,108,255,.8);cursor:pointer}
    .own-slider::-moz-range-thumb{width:32px;height:32px;border-radius:50%;background:#8a5cff;border:3px solid #e6dbff;cursor:pointer}
    .own-ticks{display:flex;justify-content:space-between;font-size:11px;opacity:.55;margin-top:4px;padding:0 2px}
    .own-preview{margin-top:10px;padding:10px 12px;border:1px solid var(--line,#2a2440);border-radius:12px;font-size:13.5px;line-height:1.9}
    .own-log{font-size:12.5px;line-height:1.9;border-bottom:1px solid rgba(128,128,160,.12);padding:3px 0}`;
  document.head.appendChild(style);

  window.NOIR_OWNER = {html};
})();
