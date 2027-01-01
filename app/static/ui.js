// Fælles dele til siderne bag menuen: ikoner, rækker, grupper, ark, spørgsmål og korte beskeder.
// Tekst sættes altid som tekst og aldrig som HTML, så navne og svar udefra ikke kan køre som kode.
// Sproget (sprog.js): __t oversætter en tekst, og __raa om et navn holder det uden for oversættelsen. På dansk gør de ingenting.
window.__t ||= (s) => s;
window.__raa ||= (s) => s;
window.__ui = (() => {
  const $ = (id) => document.getElementById(id);
  const phone = matchMedia('(max-width:820px)');
  const calm = matchMedia('(prefers-reduced-motion:reduce)');

  const ICON = {
    meter: '<path d="M5 19v-6M12 19V5M19 19v-9"/>',
    key: '<circle cx="8" cy="15" r="4"/><path d="m11 12 8-8M16 7l2.5 2.5"/>',
    chip: '<rect x="6.5" y="6.5" width="11" height="11" rx="2.5"/><path d="M10 3.5v3M14 3.5v3M10 17.5v3M14 17.5v3M3.5 10h3M3.5 14h3M17.5 10h3M17.5 14h3"/>',
    look: '<circle cx="12" cy="12" r="8"/><path d="M12 4a8 8 0 0 1 0 16z" fill="currentColor"/>',
    bell: '<path d="M6.5 10.5a5.5 5.5 0 0 1 11 0c0 4 1.5 5.5 2 6h-15c.5-.5 2-2 2-6zM10 19.5h4"/>',
    phone: '<rect x="7" y="3.5" width="10" height="17" rx="2.5"/><path d="M10.800 17.5h2.400"/>',
    mic: '<rect x="9" y="3.5" width="6" height="11" rx="3"/><path d="M5.5 11.5a6.5 6.5 0 0 0 13 0M12 18v2.5"/>',
    machines: '<rect x="4" y="4.5" width="16" height="6.5" rx="1.800"/><rect x="4" y="13" width="16" height="6.5" rx="1.800"/><path d="M7.5 7.800h.1M7.5 16.300h.1"/>',
    remote: '<path d="M5 12a10 10 0 0 1 14 0M8 15a6 6 0 0 1 8 0"/><circle cx="12" cy="18.5" r="1"/>',
    globe: '<circle cx="12" cy="12" r="8"/><path d="M4 12h16M12 4c2.300 2.200 3.400 4.900 3.400 8S14.300 17.800 12 20c-2.300-2.200-3.400-4.900-3.400-8S9.700 6.200 12 4z"/>',
    user: '<circle cx="12" cy="8.5" r="3.5"/><path d="M5 19.5c.7-3.700 3.300-5.5 7-5.5s6.300 1.800 7 5.5"/>',
    updates: '<path d="M12 19V6M6.5 11 12 5.5l5.5 5.5"/>',
    info: '<circle cx="12" cy="12" r="8"/><path d="M12 11.5v4.5M12 8.300v.1"/>',
    exit: '<path d="M10 4.5H6.5a2 2 0 0 0-2 2v11a2 2 0 0 0 2 2H10M15 8l4 4-4 4M19 12H10"/>',
    skills: '<path d="M12 3.5 14 9l5.5 2-5.5 2-2 5.5L10 13l-5.5-2L10 9z"/>',
    tool: '<path d="M9 3.5v5M15 3.5v5M6.5 8.5h11v3a5.5 5.5 0 0 1-11 0zM12 17v3.5"/>',
    clock: '<circle cx="12" cy="12" r="8"/><path d="M12 7.5V12l3 2"/>',
    history: '<path d="M4 12a8 8 0 1 0 2.5-5.800L4 8.5"/><path d="M4 4v4.5h4.5M12 8v4.5l3 1.800"/>',
    folder: '<path d="M3.5 7.5a2 2 0 0 1 2-2h4l2 2.5h7a2 2 0 0 1 2 2v7a2 2 0 0 1-2 2h-13a2 2 0 0 1-2-2z"/>',
    file: '<path d="M7 3.5h6.5L18.5 8.5V18.5a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2v-13a2 2 0 0 1 2-2zM13.5 3.5v5h5"/>',
    terminal: '<path d="m6 8 4 4-4 4M12.5 16.5h6"/>',
    screen: '<rect x="3.5" y="5" width="17" height="11.5" rx="2"/><path d="M9 20h6M12 16.5V20"/>',
    box: '<path d="M12 3.5 19.5 7.5v9L12 20.5l-7.5-4v-9zM4.5 7.5 12 11.5l7.5-4M12 11.5v9"/>',
    chat: '<path d="M12 4.5a7.5 7.5 0 1 1-3.700 14L4.5 19.5l1-3.700A7.5 7.5 0 0 1 12 4.5z"/>',
    edit: '<path d="m4.5 19.5 1-4L16 5l3 3L8.5 18.5z"/>',
    trash: '<path d="M5 7h14M9.5 7V5a1 1 0 0 1 1-1h3a1 1 0 0 1 1 1v2M7 7l.8 11.200a2 2 0 0 0 2 1.800h4.400a2 2 0 0 0 2-1.800L17 7"/>',
    refresh: '<path d="M19.5 12a7.5 7.5 0 1 1-2.300-5.400L19.5 9M19.5 4.5V9H15"/>',
    play: '<path d="M8 5.5v13l10.5-6.5z"/>',
    pause: '<path d="M8.5 6v12M15.5 6v12"/>',
    stop: '<rect x="6.5" y="6.5" width="11" height="11" rx="2.5"/>',
    power: '<path d="M12 4v7.5M7.5 6.800a7 7 0 1 0 9 0"/>',
    save: '<path d="M12 4.5v10M8 11l4 4 4-4M5 19.5h14"/>',
    link: '<path d="M10 14a4 4 0 0 0 5.700 0l3-3A4 4 0 0 0 13 5.300l-1 1M14 10a4 4 0 0 0-5.700 0l-3 3A4 4 0 0 0 11 18.700l1-1"/>',
    out: '<path d="M13.5 5H19v5.5M19 5l-8 8M10 6H7a2 2 0 0 0-2 2v9a2 2 0 0 0 2 2h9a2 2 0 0 0 2-2v-3"/>',
    search: '<circle cx="11" cy="11" r="6.5"/><path d="m20 20-4.200-4.200"/>',
    plus: '<path d="M12 5.5v13M5.5 12h13"/>',
    minus: '<path d="M6 12h12"/>',
    close: '<path d="m6.5 6.5 11 11M17.5 6.5l-11 11"/>',
    back: '<path d="m14.5 6-6 6 6 6"/>',
    right: '<path d="m9.5 6 6 6-6 6"/>',
    down: '<path d="m7 10 5 5 5-5"/>',
    check: '<path d="m5 12.5 4.5 4.5L19 7.5"/>',
    more: '<circle cx="5.5" cy="12" r=".9"/><circle cx="12" cy="12" r=".9"/><circle cx="18.5" cy="12" r=".9"/>',
    share: '<path d="M12 14.5V4M8.5 7 12 3.500 15.500 7M8 10.500H6.500a1.500 1.500 0 0 0-1.500 1.500v6.500A1.500 1.500 0 0 0 6.500 20h11a1.500 1.500 0 0 0 1.500-1.500V12a1.500 1.500 0 0 0-1.500-1.500H16"/>',
    dots: '<circle cx="12" cy="5.500" r=".9"/><circle cx="12" cy="12" r=".9"/><circle cx="12" cy="18.500" r=".9"/>',
    text: '<path d="M5 7V5.5h14V7M12 5.5v13M9.5 18.5h5"/>',
    log: '<path d="M5 6.5h14M5 11h14M5 15.5h9"/>',
  };

  // --- Hubben ---
  async function api(path, body, method) {
    if ($('login-screen')?.classList.contains('hidden') === false && !/^\/api\/(auth|gaest)\//.test(path)) throw new Error('Log ind igen.');
    let res;
    try {
      res = await fetch(path, {
        credentials: 'same-origin', method: method || (body ? 'POST' : 'GET'),
        headers: { 'Content-Type': 'application/json' }, body: body ? JSON.stringify(body) : undefined,
      });
    } catch { throw new Error('Ingen forbindelse til hubben.'); }
    const data = await res.json().catch(() => ({}));
    if (res.ok) return data;
    if (res.status === 401 && !path.startsWith('/api/auth/')) window.__showLogin?.();
    const d = data.detail;
    const err = Object.assign(new Error((typeof d === 'string' ? d : d?.message)
      || (res.status === 401 ? 'Du er logget ud. Log ind igen.' : res.status === 422 ? 'Et af felterne er ikke udfyldt rigtigt.' : `Det gik ikke (fejl ${res.status}).`)), { status: res.status, wait: Number(res.headers.get('Retry-After')) || 0 });
    if (d && !Array.isArray(d) && typeof d === 'object') Object.assign(err, { code: d.code, command: d.command, commandWindows: d.command_windows });
    throw err;
  }

  // --- Byggesten ---
  function el(tag, cls, ...kids) {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    n.append(...kids.flat().filter((k) => k !== null && k !== undefined && k !== false));
    return n;
  }
  function icon(name) {
    const s = el('span', 'u-ic');
    s.innerHTML = `<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round">${ICON[name] || ''}</svg>`;
    return s;
  }
  // Mens arbejdet står på, kan der ikke trykkes igen. En fejl vises som en kort besked.
  function work(b, run) {
    b.addEventListener('click', async (e) => {
      if (b.getAttribute('aria-disabled') === 'true') return;
      b.setAttribute('aria-disabled', 'true'); // ikke disabled, for så mister knappen fokus
      try { await run(b, e); } catch (err) { toast(err.message, true); } finally { b.removeAttribute('aria-disabled'); }
    });
    return b;
  }
  function button(label, run, { cls = '', icon: ic, key, name } = {}) {
    const b = el('button', `u-btn ${cls}`, ic && icon(ic), el('span', '', label));
    b.type = 'button';
    if (key) b.dataset.key = key;
    if (name) b.setAttribute('aria-label', `${label}: ${name}`);
    return work(b, run);
  }
  // Efter for mange forkerte koder: knappen tæller ned, til der må prøves igen.
  function pause(b, seconds) {
    if (!seconds) return;
    const end = Date.now() + seconds * 1000, text = b.dataset.text ||= b.textContent;
    clearTimeout(b.pausing);
    (function tick() {
      const left = Math.ceil((end - Date.now()) / 1000);
      b.disabled = left > 0;
      b.textContent = left > 0 ? `Vent ${left < 60 ? `${left} sek.` : `${Math.floor(left / 60)}.${two(left % 60)} min.`}` : text;
      if (left > 0) b.pausing = setTimeout(tick, 500);
    })();
  }
  function round(label, ic, run) {
    const b = el('button', 'u-round', icon(ic));
    b.type = 'button';
    b.title = label;
    b.setAttribute('aria-label', label);
    return work(b, run);
  }
  function toggle(on, label, run) {
    const c = el('input', 'u-switch');
    c.type = 'checkbox';
    c.setAttribute('role', 'switch');
    c.checked = Boolean(on);
    if (label) c.setAttribute('aria-label', label);
    if (run) c.addEventListener('change', async () => {
      try { await run(c.checked, c); } catch (err) { c.checked = !c.checked; toast(err.message, true); }
    });
    return c;
  }

  // En række: ikon eller prik, navn, grå linje under, værdi til højre og en pil, når den fører et sted hen.
  function row({ icon: ic, dot, color, title, sub, value, tone, bar, live, arrow, on, onToggle, run, href, danger, quiet, key, wrap, lead: own }) {
    const lead = own ? own : dot ? el('i', `u-dot ${dot}`) : color ? el('i', 'u-dot') : ic ? icon(ic) : null;
    if (color) lead.style.background = color;
    let val = value === undefined || value === null || value === '' ? null : el('span', `u-v${tone ? ` ${tone}` : ''}`, value);
    const name = el('span', 'u-t', title);
    const lines = el('span', 'u-lines', bar && val ? el('span', 'u-top', name, val) : name, sub && el('span', `u-s${wrap ? ' wrap' : ''}`, sub), bar);
    if (bar) val = null; // står over bjælken
    const point = href ? icon('out') : arrow ?? Boolean(run && !danger && !quiet) ? icon('right') : null;
    if (point) point.classList.add('u-go');
    const cls = `${danger ? ' danger' : ''}${quiet ? ' quiet' : ''}${live ? ' live' : ''}`;
    let main;
    if (href) {
      main = el('a', `u-row${cls}`, lead, lines, val, point);
      if (/^(https?:\/)?\//.test(href)) main.href = href;
      main.target = '_blank';
      main.rel = 'noopener';
    } else if (run) {
      main = work(el('button', `u-row${cls}`, lead, lines, val, !onToggle && point), run);
      main.type = 'button';
      if (key) main.dataset.key = key;
    } else main = el(onToggle ? 'label' : 'div', `u-row${cls}`, lead, lines, val);
    if (!onToggle) return main;
    const c = toggle(on, title, onToggle);
    if (!run) { main.append(c); return main; }
    return el('div', 'u-pair', main, c); // tryk på rækken åbner, kontakten står for sig selv
  }
  const list = (...rows) => el('div', 'u-list', ...rows);
  function group(name, rows, foot) {
    return el('section', 'u-group', name && el('h2', 'u-h', name), list(...rows), foot && el('p', 'u-foot', foot));
  }
  const note = (text, cls = '') => el('p', `u-note ${cls}`, text);
  const empty = (ic, text, ...more) => el('div', 'u-empty', icon(ic), el('p', '', text), ...more);
  const loading = () => el('div', 'u-list u-bones', ...Array.from({ length: 3 }, () => el('i', '')));
  // Et felt til at søge i listen nedenfor
  function search(placeholder, run) {
    const f = el('input', '');
    Object.assign(f, { type: 'search', placeholder, autocomplete: 'off', enterKeyHint: 'search' });
    f.setAttribute('aria-label', placeholder);
    let timer;
    f.addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(() => run(f.value.trim().toLowerCase()), 120); });
    const box = el('label', 'u-find', icon('search'), f);
    box.field = f;
    return box;
  }
  // Tegner kun om, når indholdet er et andet, så intet hopper under fingeren ved hver opdatering.
  function draw(box, key, make) {
    const sig = typeof key === 'string' ? key : JSON.stringify(key);
    if (!box || box.__sig === sig) return;
    box.__sig = sig;
    box.replaceChildren(...[make()].flat().filter(Boolean));
  }

  // --- Felter ---
  function field(label, { tag = 'input', ...attrs } = {}, hint) {
    const f = el(tag, 'u-input');
    if (tag === 'input') f.type = 'text';
    Object.assign(f, { autocomplete: 'off', spellcheck: false, ...attrs });
    if (tag === 'input') f.setAttribute('autocapitalize', attrs.autocapitalize || 'none');
    f.box = el('label', 'u-field', el('span', '', label), f, hint && el('small', '', hint));
    return f;
  }
  function select(label, options, value) {
    const s = el('select', 'u-input');
    for (const [v, text] of options) s.add(new Option(text, v));
    if (value !== undefined) { if (![...s.options].some((o) => o.value === String(value))) s.add(new Option(value, value)); s.value = value; }
    s.box = el('label', 'u-field', el('span', '', label), s);
    return s;
  }
  function check(label, checked = false) {
    const c = toggle(checked);
    c.box = el('label', 'u-check', el('span', '', label), c);
    return c;
  }

  // Tab bliver inde i vinduet, og bagefter er man tilbage på knappen, der åbnede det. Et <dialog> gør det selv.
  function trap(node) {
    const before = document.activeElement;
    node.addEventListener('keydown', (e) => {
      if (e.key !== 'Tab' || e.defaultPrevented) return;
      const all = [...node.querySelectorAll('button, [href], input, select, textarea, summary, [tabindex="0"]')].filter((n) => !n.disabled && n.tabIndex >= 0 && n.getClientRects().length);
      const now = document.activeElement, first = all[0], last = all[all.length - 1];
      if (!first) e.preventDefault();
      else if (e.shiftKey ? now === first || now === node : now === last) { e.preventDefault(); (e.shiftKey ? last : first).focus(); }
    });
    return () => {
      const now = document.activeElement;
      // Et skrivefelt får ikke fokus igen af sig selv, for så hopper telefonens tastatur frem
      if (before?.isConnected && !before.matches('body, input, textarea') && (now === document.body || node.contains(now))) before.focus({ preventScroll: true });
    };
  }

  // --- Ark: på telefonen nedefra, på computeren midt på siden ---
  function sheet({ title = '', body, foot, wide, onClose } = {}) {
    const inner = el('div', 'u-sheet', body, foot && el('div', 'u-foot-bar', foot));
    let open = true;
    const closed = () => { if (!open) return; open = false; onClose?.(); };
    // Ligger der allerede et vindue øverst (fx maskinens skærm), skal arket ligge oven på det.
    if (phone.matches && window.__mobile && !document.querySelector('dialog[open]')) {
      const m = window.__mobile.sheet({ title, body: inner, onClose: closed });
      return { body: inner, get open() { return open; }, close: () => m.close(), setTitle: (t) => { m.el.querySelector('h2').textContent = t; } };
    }
    const d = el('dialog', `u-dlg${wide ? ' wide' : ''}`);
    const h = el('h2', '', title);
    d.append(el('div', 'u-dlg-card', el('div', 'u-dlg-head', h, round('Luk', 'close', () => d.close())), inner));
    d.setAttribute('aria-label', title);
    d.addEventListener('pointerdown', (e) => { if (e.target === d) d.close(); });
    d.addEventListener('close', () => { closed(); d.remove(); });
    document.body.append(d);
    d.showModal();
    return { body: inner, get open() { return open; }, close: () => d.close(), setTitle: (t) => { h.textContent = t; } };
  }

  // Et ark med felter. submit kaster en fejl eller returnerer 'bliv'.
  function form({ title, fields = [], submit, submitText = 'Gem', danger, wide, onClose }) {
    const body = el('div', 'u-fields', ...fields);
    const msg = el('div', 'u-msg');
    msg.setAttribute('role', 'status');
    const ok = el('button', `u-btn full ${danger ? 'danger' : 'lead'}`, el('span', '', submitText));
    ok.type = 'submit';
    // Bliver stående nederst, mens felterne ruller, så både knappen og en fejl altid kan ses.
    const foot = el('div', 'u-form-foot', msg, submit && ok);
    const syncFoot = () => foot.classList.toggle('is-empty', ![...foot.children].some((c) => !c.hidden && c.childNodes.length > 0));
    syncFoot();
    const f = el('form', 'u-form', body, foot);
    f.noValidate = true;
    const me = sheet({ title, body: f, wide, onClose });
    me.body.classList.add('has-form-foot');
    me.body.closest('.mb-sheet-body')?.classList.add('has-form-foot');
    const ui = {
      body, ok, close: me.close, setTitle: me.setTitle, get open() { return me.open; },
      setSubmit: (text) => { ok.firstChild.textContent = text; },
      say(text, kind) {
        msg.className = `u-msg${kind ? ` ${kind}` : ''}`;
        msg.replaceChildren(...(text ? [kind === 'work' ? el('i', 'u-spin') : '', el('span', '', text)] : []));
        syncFoot();
      },
      done(...kids) { body.replaceChildren(...kids); ui.say(''); ok.remove(); foot.append(button('Færdig', () => me.close(), { cls: 'full lead' })); syncFoot(); },
    };
    f.addEventListener('submit', async (e) => {
      e.preventDefault();
      if (!submit || ok.disabled) return;
      ok.disabled = true;
      ui.say('');
      try { if (await submit(ui) !== 'bliv') me.close(); } catch (err) {
        if (me.open) ui.say(err.message, 'bad'); else toast(err.message, true);
      } finally { ok.disabled = false; }
    });
    return ui;
  }
  // Spørger, før der sker noget. submit kan udelades: så er svaret sandt, når der trykkes ja.
  function ask({ title, text, yes = 'Ja', danger, submit, more = [] }) {
    return new Promise((answer) => {
      let said = false;
      form({ title, fields: [note(text), ...more], submitText: yes, danger, submit: async (ui) => { const r = await submit?.(ui); said = true; return r; }, onClose: () => answer(said) });
    });
  }

  let toastTimer;
  function toast(text, bad, label, run) {
    let t = $('u-toast');
    if (!t) { t = el('div', ''); t.id = 'u-toast'; t.setAttribute('role', 'alert'); }
    // Skal ligge i det øverste vindue, ellers er den skjult bag det.
    ([...document.querySelectorAll('dialog[open]')].pop() || document.body).append(t);
    t.textContent = text;
    if (label) {
      const b = el('button', '', label);
      b.type = 'button';
      b.onclick = () => { t.remove(); run(); };
      t.append(b);
    }
    t.className = bad ? 'bad' : '';
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => t.remove(), bad || label ? 9000 : 4000);
    follow(t);
  }
  // Beskeden holder sig over knappen i et ark, også mens arket glider ind eller ud, og tastaturet kommer frem.
  let following = 0;
  function follow(t) {
    cancelAnimationFrame(following);
    if (!t.isConnected) return;
    const foot = [...document.querySelectorAll('.chat-composer-wrap, .u-form-foot, .u-foot-bar')].map((n) => n.getBoundingClientRect()).filter((r) => r.height).pop();
    const low = foot && foot.bottom > innerHeight - t.offsetHeight - 40;
    t.style.setProperty('--over', `${low ? Math.max(0, innerHeight - foot.top + 12) : 0}px`);
    following = requestAnimationFrame(() => follow(t));
  }

  // --- Ord ---
  const two = (n) => String(n).padStart(2, '0');
  const clock = (d) => `kl. ${two(d.getHours())}.${two(d.getMinutes())}`;
  const dayGap = (d) => Math.round((new Date(d).setHours(0, 0, 0, 0) - new Date().setHours(0, 0, 0, 0)) / 86400000);
  function when(d) {
    const gap = dayGap(d);
    if (gap === 0) return clock(d);
    if (gap === 1) return `i morgen ${clock(d)}`;
    if (gap === -1) return `i går ${clock(d)}`;
    return `${d.toLocaleDateString('da-DK', gap > 0 && gap < 7 ? { weekday: 'long' } : { day: 'numeric', month: 'short' })} ${clock(d)}`;
  }
  const shortAgent = (name) => String(name || '').replace(/Claude Code/, 'Claude').replace(/Codex\s*(\/ GPT|CLI|\(GPT\))?/, 'ChatGPT').replace(/Antigravity( CLI)?( \(agy\))?/, 'Gemini').replace(/Grok(\s+Build)?\s*\(xAI\)/, 'Grok').replace(/\s*\(Primær\)/, '').replace(/\(Konto (\d+)\)/, '(konto $1)').trim();
  // Navnet på den, der svarer: fra kataloget, når det er hentet
  function agentName(id) {
    const p = (window.__chatState?.catalog?.providers || []).find((x) => x.id === id);
    const webNames = {
      'claude-web': 'Claude Chat',
      'chatgpt-web': 'ChatGPT (web)',
      'gemini-web': 'Gemini Chat',
      'other-web': 'Web Chat',
      markdown: 'Importeret chat',
    };
    return shortAgent(p?.name || webNames[id] || { 'claude-primary': 'Claude', codex: 'ChatGPT', agy: 'Gemini', grok: 'Grok' }[id] || id);
  }
  const agents = () => {
    const found = (window.__chatState?.catalog?.providers || []).filter((p) => p.id !== 'auto' && !p.hidden && p.connected !== false).map((p) => [p.id, shortAgent(p.name)]);
    if (!found.length && window.__chatState?.catalog?.providers?.length) return [['auto', 'Den, der er logget ind']];
    return found.length ? found : [['claude-primary', 'Claude'], ['codex', 'ChatGPT'], ['agy', 'Gemini'], ['grok', 'Grok']];
  };
  const folderName = (path) => String(path || '').split('/').filter(Boolean).pop() || path;

  // --- Kvoter ---
  function quotaLabel(label) {
    const words = String(label).split(' · '), last = words.pop();
    const time = /^5/.test(last) ? 'Fem timer' : /^(7|Uge)/i.test(last) ? 'Ugen' : last;
    const own = [...words, (last.match(/^\d+-\w+ (?!kvote)(.+)/) || [])[1]].filter(Boolean).join(' ');
    return own ? `${time} · ${own}` : time;
  }
  function reset(iso) {
    const d = new Date(iso || NaN);
    return Number.isNaN(d.getTime()) ? '' : d <= Date.now() ? 'Nulstilles nu' : `Nulstilles ${when(d)}`;
  }
  const level = (used) => (used >= 90 ? 'crit' : used >= 75 ? 'warn' : '');
  function bar(used, cls = level(used)) {
    const b = el('span', `u-bar ${cls}`, el('i', ''));
    b.firstChild.style.width = `${Math.min(100, Math.max(1.5, used))}%`;
    return b;
  }
  // Nogle grænser gælder kun én model. Dem skal en anden model ikke have skyld for.
  const plain = (s) => String(s || '').toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim();
  const counts = (w, model = '') => !w.model || plain(model).includes(plain(w.model));
  const stale = (s) => (s.stale_since ? note(`Nye tal kunne ikke hentes lige nu. Disse er hentet ${when(new Date(s.stale_since * 1000))}.${s.retry_at ? ` ${shortAgent(s.name)} giver først nye tal ${when(new Date(s.retry_at * 1000))}.` : ''}`, 'soft') : null);
  const quota = (w) => el('div', 'u-quota', el('span', '', quotaLabel(w.label)), el('b', '', `${Math.round(w.used_percent)} % brugt`), bar(w.used_percent), el('small', '', reset(w.resets_at)));
  function resetExpiry(iso) {
    const d = new Date(iso || NaN);
    return Number.isNaN(d.getTime()) ? '' : d <= Date.now() ? 'Udløbet' : `Udløber ${when(d)}`;
  }
  async function confirmReset(s, before) {
    const r = s?.resets || {}, found = r.plan_uses ? await api(`${planPath(s)}?now=1`).catch((e) => { if (e.status === 503) return null; throw e; }) : null, own = Boolean(found?.uses);
    before?.();
    const url = /^https:\/\//.test(r.manage_url || '') ? r.manage_url : '';
    const expiry = resetExpiry(r.expires_at);
    const extra = [
      note(!own && url
        ? 'Hubben kan ikke udløse nulstillingen direkte herfra. I stedet åbner udbyderens egen side, hvor du selv kan bekræfte den.'
        : 'Nulstillingen bruges kun på den valgte konto.', 'soft'),
    ];
    if (found?.label) extra.push(note(`Gælder: ${found.label}`, 'soft'));
    if (expiry) extra.push(note(expiry, 'soft'));
    if (own) extra.push(note('Når den er brugt, kan det ikke fortrydes. Der bliver aldrig købt noget.', 'soft'));
    ask({
      title: 'Brug nulstilling?',
      text: 'Er du sikker på, at du vil bruge en gemt nulstilling? Den sætter forbrugsgrænsen tilbage til fuld én gang og køber ikke noget.',
      yes: !own && url ? 'Åbn udbyderens side' : 'Brug nulstilling',
      more: extra,
      submit: async () => {
        if (own) {
          await api(planPath(s), { now: true, uses: true, credit: found.credit, left: found.left, confirm: true });
          toast('Nulstillingen bruges nu');
          followReset(s);
        } else if (url) {
          const w = window.open(url, '_blank', 'noopener,noreferrer');
          if (!w) toast('Browseren blokerede det nye vindue. Tillad pop-ups for at åbne siden.', true);
        }
      },
    });
  }
  // Følger et tryk på »Brug nulstilling«, til der er et svar. Prøver hubben igen senere, står det på kortet.
  async function followReset(s) {
    for (let i = 0; i < 24; i++) {
      await new Promise((r) => setTimeout(r, i < 5 ? 1500 : 4000));
      const p = await planChanged().then((d) => d.subscriptions.find((x) => x.chat_provider === s.chat_provider)?.resets?.plan, () => ({ state: 'waiting' }));
      if (!p) return;
      if (p.state === 'used') { toast('Nulstillingen er brugt. Der er plads igen.'); return; }
      if (!/^(waiting|trying)$/.test(p.state) || p.why) { const [a, b] = planText(p, shortAgent(s.name)); toast(b || a, true); return; }
    }
  }
  // --- Planlagt nulstilling (reset_plan.py). Kan hubben ikke selv bruge den, er planen en påmindelse med et link ---
  async function planChanged() {
    const d = await api('/api/usage');
    window.__forbrug?.usage(d);
    window.dispatchEvent(new CustomEvent('aihub-usage', { detail: d }));
    return d;
  }
  const planPath = (s) => `/api/reset-plan/${encodeURIComponent(s.chat_provider)}`;
  async function planReset(s, before) {
    const found = await api(planPath(s)), old = s.resets.plan, uses = found.uses;
    const end = found.expires && new Date(found.expires * 1000);
    const live = old && /^(waiting|trying)$/.test(old.state) && old.at * 1000 > Date.now();
    const start = new Date((live && !(end && old.at > found.latest) ? old.at : found.suggest || (Date.now() / 1000 + 3600)) * 1000);
    const iso = (d) => `${d.getFullYear()}-${two(d.getMonth() + 1)}-${two(d.getDate())}`;
    const date = field('Dato', { type: 'date', value: iso(start), min: iso(new Date()), ...(end && { max: iso(end) }) });
    const time = field('Tidspunkt', { type: 'time', value: `${two(start.getHours())}:${two(start.getMinutes())}` });
    const early = check('Brug den før, hvis grænsen rammes', live && old.early);
    const save = async (at) => {
      await api(planPath(s), { at: Math.floor(at / 1000), early: uses && early.checked, uses, credit: found.credit, left: found.left, confirm: true });
      toast(uses ? `Planlagt. Den bruges ${when(at)}` : `Du får en påmindelse ${when(at)}`);
      planChanged().catch(() => {});
    };
    let chosen = null;
    before?.();
    form({
      title: uses ? 'Planlæg nulstilling' : 'Planlæg påmindelse',
      fields: [
        note(uses ? 'Hubben bruger nulstillingen for dig på det tidspunkt, også når du sover.' : `Hubben kan ikke selv bruge den hos ${shortAgent(s.name)}. Du får en besked på telefonen med et link, og så trykker du selv.`),
        el('div', 'u-two', date.box, time.box),
        found.label && note(`Gælder: ${found.label}`, 'soft'),
        end ? note(`Udløber ${when(end)}`, 'soft') : note('Hubben kan ikke se, hvornår den udløber. Vælg selv en tid.', 'soft'),
        uses && early.box,
        uses && note(end ? 'Er hubben slukket på det tidspunkt, bruges den bagefter, hvis den ikke er udløbet.' : 'Er hubben slukket på det tidspunkt, bruges den højst en time for sent.', 'soft'),
        !found.phone && note(uses ? 'Ingen telefon får beskeder fra hubben endnu. Du kan se her på siden, hvordan det gik.' : 'Ingen telefon får beskeder fra hubben, så påmindelsen kan ikke nå dig. Slå beskeder til i Indstillinger først.', uses ? 'soft' : 'bad'),
      ].filter(Boolean),
      submitText: uses ? 'Fortsæt' : 'Påmind mig',
      submit: async () => {
        const at = new Date(`${date.value}T${time.value}`);
        if (Number.isNaN(at.getTime())) throw new Error('Vælg en dato og et tidspunkt.');
        if (at <= Date.now()) throw new Error('Tidspunktet er allerede passeret. Vælg et senere.');
        if (end && at > found.latest * 1000) throw new Error('Vælg et tidspunkt mindst 2 minutter før, den udløber.');
        if (uses) chosen = at; else await save(at);
      },
      // Først når det første ark er væk, spørges der, om det er rigtigt
      onClose: () => chosen && setTimeout(() => ask({
        title: 'Er det rigtigt?',
        text: `Nulstillingen bruges ${when(chosen)}`,
        more: [note(early.checked ? 'Rammer du grænsen før, bliver den brugt med det samme. Når den er brugt, kan det ikke fortrydes. Der bliver aldrig købt noget.' : 'Når den er brugt, kan det ikke fortrydes. Der bliver aldrig købt noget.', 'soft')],
        yes: 'Ja, planlæg', submit: () => save(chosen),
      }), 0),
    });
  }
  const dropPlan = (s) => ask({
    title: 'Fjern planen?', text: s.resets.plan.uses && (s.resets.plan.doubt || s.resets.plan.state === 'trying') ? 'Hubben er i gang med at bruge nulstillingen, så den er måske allerede brugt. Fjerner du planen, prøver hubben ikke igen.' : 'Så sker der ikke noget på det tidspunkt. Du beholder nulstillingen.', yes: 'Fjern', danger: true,
    submit: async () => { await api(planPath(s), null, 'DELETE'); planChanged().catch(() => {}); },
  });
  function planText(p, name) {
    const at = when(new Date(p.at * 1000)), done = p.done ? when(new Date(p.done * 1000)) : '';
    if (p.state === 'waiting') return [p.uses ? `Bruges ${at}` : `Påmindelse ${at}`, p.early ? 'Eller før, hvis grænsen rammes.' : ''];
    if (p.state === 'trying') return p.uses ? ['Prøver at bruge den', p.why === 'nothing' ? 'Der er ikke noget at nulstille lige nu. Hubben prøver igen om lidt.' : p.why ? 'Det gik ikke i første omgang. Hubben prøver igen om lidt.' : ''] : ['Sender påmindelsen', p.why ? 'Den kom ikke frem i første omgang. Hubben prøver igen om lidt.' : ''];
    if (p.state === 'used') return [`Brugt ${done}`, ''];
    if (p.state === 'reminded') return [`Påmindelse sendt ${done}`, ''];
    if (p.state === 'gone') return ['Planen er slut', 'Nulstillingen var allerede brugt eller væk, så hubben gjorde ikke noget.'];
    if (p.state === 'missed') return ['Blev ikke nået', {
      off: p.expires ? 'Hubben var ikke i gang på det tidspunkt, og nulstillingen er nu udløbet.' : 'Hubben var ikke i gang på det tidspunkt. Nulstillingen er ikke brugt.',
      doubt: 'Hubben fik ikke svar, så den ved ikke, om nulstillingen blev brugt.',
    }[p.why] || (!p.uses ? 'Påmindelsen kunne ikke sendes i tide.' : p.expires ? 'Det lykkedes ikke, før nulstillingen udløb.' : 'Det lykkedes ikke at bruge nulstillingen.')];
    if (p.state === 'failed' && p.why === 'unsent') return ['Påmindelsen kom ikke frem', 'Ingen telefon tog imod den. Brug nulstillingen selv, før den udløber.'];
    return ['Det lykkedes ikke', { nothing: 'Der var ikke noget at nulstille på det tidspunkt.', none: `${name} siger, at der ikke er en nulstilling at bruge.` }[p.why] || `${name} svarede ikke. Brug den selv, eller planlæg den igen.`];
  }

  function resets(s, { onBeforeAsk } = {}) {
    const r = s?.resets;
    const avail = Math.max(0, Number(r?.available) || 0);
    if (!r || (!r.supported && avail === 0 && !r.plan)) return null;
    const app = Math.max(0, Number(r.applicable) || 0);
    const webOnly = Boolean(r.web_only && avail === 0 && r.manage_url);
    const canUse = webOnly || (avail > 0 && app > 0 && (r.can_trigger || Boolean(r.manage_url)));
    const plan = r.plan, open = plan && /^(waiting|trying)$/.test(plan.state);
    const expires = r.expires_at || (open && plan.expires && plan.expires * 1000);
    const expiry = avail > 0 && expires ? resetExpiry(expires) : '';
    const countText = webOnly ? 'Tjek på udbyderens side' : avail > 0 && app === 0 ? `${avail} gemt` : `${avail} klar til brug`;
    const hint = webOnly ? 'Antallet vises kun på udbyderens egen side lige nu.' : avail === 0 ? 'Du har ingen gemte nulstillinger lige nu.' : app === 0 ? 'Ingen kan bruges endnu — kræver at en grænse har under 80 % tilbage.' : '';
    const btn = button(webOnly ? 'Åbn nulstillinger' : 'Brug nulstilling', () => confirmReset(s, onBeforeAsk), { name: shortAgent(s.name) });
    btn.disabled = !canUse || plan?.state === 'trying';
    const name = { name: shortAgent(s.name) };
    const make = (label) => button(label, () => planReset(s, onBeforeAsk), name);
    const [planned, more] = plan ? planText(plan, shortAgent(s.name)) : [];
    const visit = plan && /^(reminded|failed)$/.test(plan.state) && /^https:/.test(plan.link) && avail + webOnly > 0;
    return el('div', 'u-reset',
      el('div', 'u-reset-top', el('span', '', 'Gemte nulstillinger'), el('b', '', countText)),
      expiry && el('small', '', expiry),
      hint && el('small', '', hint),
      r.stale_since && !s.stale_since && el('small', '', `Antallet er fra ${when(new Date(r.stale_since * 1000))}.`),
      plan && el('div', `u-plan${open || /^(used|reminded)$/.test(plan.state) ? '' : ' bad'}`, icon(plan.uses ? 'clock' : 'bell'), el('span', '', el('b', '', planned), more && el('small', '', more))),
      el('div', 'u-reset-foot', visit ? button('Åbn siden', () => { window.open(plan.link, '_blank', 'noopener,noreferrer'); }, name) : btn,
        open ? [make('Ret'), button('Fjern', () => { onBeforeAsk?.(); dropPlan(s); }, name)] : (avail > 0 || webOnly) && r.plan_uses !== undefined && make(r.plan_uses ? 'Planlæg' : 'Planlæg påmindelse')));
  }

  // --- Siderne ---
  const views = {};
  const onView = (name, run) => { (views[name] ||= []).push(run); };
  window.addEventListener('aihub-view', (e) => (views[e.detail] || []).forEach((run) => run()));
  // Værdien til højre på rækkerne i Indstillinger
  const values = {};
  function setValue(name, text, tone = '') {
    values[name] = [text, tone];
    window.dispatchEvent(new CustomEvent('aihub-value', { detail: name }));
  }
  // Knapperne øverst til højre på en side
  const heads = {};
  const head = (name, make) => { heads[name] = make; };
  // Kort sti: "~" i stedet for hjemmemappen
  const place = (path) => String(path || '').replace(/^\/home\/[^/]+/, '~');

  return { $, phone, calm, api, el, icon, work, button, pause, round, toggle, row, list, group, note, empty, loading, search, draw, field, select, check, trap, sheet, form, ask, toast, when, clock, two, dayGap, shortAgent, agentName, agents, folderName, place, quota, quotaLabel, counts, stale, resets, bar, reset, level, onView, setValue, values, head, heads };
})();
