// Puls: hold styr på det hele. Siden samler det, der kræver dig, dine egne ting, løse ender og en tjekliste.
// Fast menupunkt, egen side, kort på Oversigten og altid synlig statusprik i toppen.
(() => {
  const ui = window.__ui, S = window.__chatState;
  const shell = document.getElementById('app-shell');
  if (!ui || !S || !shell) return;
  const { el } = ui;

  const pageBox = document.getElementById('assistent-box');
  const dashBox = document.getElementById('dash-box');
  const dashHost = dashBox ? el('div', 'as-host') : null;
  if (dashHost) dashBox.prepend(dashHost);

  const running = (c) => Boolean(c.running || S.activeRuns?.[c.id] || S.streamingChats?.has(c.id));
  const isGuest = () => document.body.classList.contains('is-guest') || Boolean(window.__me?.guest);
  const loggedIn = () => !shell.classList.contains('hidden');
  const onPage = () => Boolean(document.getElementById('view-assistent')?.classList.contains('active'));
  const setText = (node, text) => { if (node && node.textContent !== text) node.textContent = text; };
  const raa = (s) => window.__raa(s);

  let alerts = [], due = 0, failedLoad = false, loaded = false;
  let husk = null, huskFailed = false;
  let changes = 0; // tælles op ved hver ændring, så et gammelt svar ikke lægger sig oven på den

  const urgent = () => alerts.length + due;
  const serious = () => alerts.some((a) => a.kind === 'failed' || a.kind === 'account');
  const stateOf = () => {
    if (failedLoad) return 'warn';
    if (serious()) return 'err';
    return urgent() ? 'warn' : 'ok';
  };

  const runningChats = () => (S.chats || []).filter(running);
  const followed = (n) => `Jeg følger ${n} ${n === 1 ? 'samtale' : 'samtaler'}, der arbejder.`;

  function summaryText() {
    const n = runningChats().length;
    if (failedLoad) return 'Puls kunne ikke tjekke lige nu';
    if (urgent()) return `${urgent()} ting kræver din opmærksomhed`;
    if (n) return `Alt er roligt. ${followed(n)}`;
    return 'Alt er roligt. Der er intet, der kræver dig.';
  }

  function openChat(chatId) {
    if (!chatId) return;
    if (window.__mobile && ui.phone.matches) return window.__mobile.openChat(chatId);
    document.querySelector('.nav-item[data-view="chat"]')?.click();
    window.__openChat?.(chatId);
  }

  function openAssistent() {
    if (isGuest()) return;
    if (onPage()) {
      load();
      return;
    }
    if (window.__mobile && ui.phone.matches && window.__mobile.openPage) {
      window.__mobile.openPage('assistent');
    } else {
      document.querySelector('.nav-item[data-view="assistent"]')?.click();
    }
    load();
  }

  // --- Top-statusknapper (desktop chat, undersider og mobil-forside) ---
  function makeTopBtn(extraCls = '') {
    const b = el('button', `as-top-btn ok${extraCls ? ` ${extraCls}` : ''}`);
    b.type = 'button';
    const dot = el('i', 'as-dot ok');
    dot.setAttribute('aria-hidden', 'true');
    const label = el('span', 'as-top-label', 'Puls');
    const n = el('span', 'as-top-n', '');
    b.append(dot, label, n);
    b.addEventListener('click', (e) => {
      e.stopPropagation();
      openAssistent();
    });
    return { btn: b, dot, n };
  }

  const topBtns = [];
  const chatControls = document.querySelector('.chat-controls');
  if (chatControls) {
    const item = makeTopBtn();
    const anchor = chatControls.querySelector('.ag-knob') || document.getElementById('chat-git-toggle') || chatControls.querySelector('.mb-more');
    if (anchor && anchor.parentNode === chatControls) anchor.before(item.btn);
    else chatControls.append(item.btn);
    topBtns.push(item);
  }

  const topbar = document.querySelector('.topbar');
  if (topbar) {
    const item = makeTopBtn();
    const anchor = topbar.querySelector('.ag-knob') || document.getElementById('page-actions');
    if (anchor && anchor.parentNode === topbar) anchor.before(item.btn);
    else topbar.append(item.btn);
    topBtns.push(item);
  }

  function ensureHomeBtn() {
    const mbHome = document.getElementById('mb-home');
    if (!mbHome || mbHome.querySelector('.as-top-home')) return;
    const item = makeTopBtn('as-top-home');
    mbHome.append(item.btn);
    topBtns.push(item);
  }
  ensureHomeBtn();

  function paintIndicators() {
    const st = stateOf();
    const count = urgent();
    const title = count
      ? `Puls: ${count} kræver opsyn — tryk for at åbne`
      : st === 'warn'
        ? 'Puls: kunne ikke tjekke lige nu — tryk for at åbne'
        : 'Puls: Alt er roligt — tryk for at åbne';

    for (const item of topBtns) {
      item.btn.className = `as-top-btn ${st}${item.btn.classList.contains('as-top-home') ? ' as-top-home' : ''}`;
      item.dot.className = `as-dot ${st}`;
      setText(item.n, count ? String(count) : st === 'warn' && failedLoad ? '!' : '');
      item.btn.title = title;
      item.btn.setAttribute('aria-label', title);
    }

    const navDot = document.querySelector('.nav-item[data-view="assistent"] .as-nav-dot');
    if (navDot) navDot.className = `as-nav-dot ${st}`;

    window.dispatchEvent(new Event('aihub-assistent'));
  }

  async function act(a) {
    if (a.id === 'open_accounts') return ui.open('accounts');
    if (a.id === 'open_usage') return ui.open('usage');
    changes++;
    const res = await ui.api('/api/watch/action', {
      action: a.id, chat_id: a.chat_id || '', message_id: a.message_id || '', task_id: a.task_id || '',
      provider: a.provider || '', model: a.model || '', effort: a.effort || '',
    });
    if (res?.message) ui.toast(res.message);
    await refresh();
  }

  const chatTitle = (title) => (title && title !== 'Ny opgave' && title !== 'Ny samtale' ? raa(title) : 'Ny samtale');

  const rowFor = (a) => {
    const r = ui.row({
      dot: a.kind === 'stalled' || a.kind === 'paused' ? 'warn' : 'err',
      title: chatTitle(a.title),
      sub: raa(a.line),
      wrap: true,
      run: a.chat_id ? () => openChat(a.chat_id) : undefined,
    });
    if (!a.actions?.length) return r;
    return el('div', 'as-item', r, el('div', 'since-acts', ...a.actions.map((x) => ui.button(x.label, () => act(x), { cls: 'since-act' }))));
  };

  // ==================== Tider ====================
  const REPEATS = [['', 'Gentag ikke'], ['day', 'Hver dag'], ['week', 'Hver uge'], ['month', 'Hver måned']];
  const REPEAT_WORD = { day: 'Hver dag', week: 'Hver uge', month: 'Hver måned' };
  const epoch = (d) => Math.floor(d.getTime() / 1000);
  const two = (n) => String(n).padStart(2, '0');
  const localValue = (ts) => {
    if (!ts) return '';
    const d = new Date(ts * 1000);
    return `${d.getFullYear()}-${two(d.getMonth() + 1)}-${two(d.getDate())}T${two(d.getHours())}:${two(d.getMinutes())}`;
  };
  const at = (days, hour) => { const d = new Date(); d.setDate(d.getDate() + days); d.setHours(hour, 0, 0, 0); return d; };
  const nextMonday = () => at(((8 - new Date().getDay()) % 7) || 7, 8);
  const TIMES = [['today', 'I dag kl. 17', () => at(0, 17)], ['tomorrow', 'I morgen kl. 8', () => at(1, 8)], ['week', 'Næste uge', nextMonday], ['custom', 'Vælg tid']];

  // "i dag kl. 17.00", "i morgen kl. 08.00", "fredag kl. 08.00"
  function whenWords(ts) {
    const d = new Date(ts * 1000), gap = ui.dayGap(d);
    return gap === 0 ? `i dag ${ui.clock(d)}` : ui.when(d);
  }
  const capital = (s) => (s ? s[0].toUpperCase() + s.slice(1) : s);

  // Hurtige tider og gentagelse. Bruges både i feltet øverst og i arket "Husk det her".
  function timePicker() {
    let pick = '';
    const chips = el('div', 'as-chips');
    const custom = el('input', 'u-input as-when');
    custom.type = 'datetime-local';
    custom.setAttribute('aria-label', 'Tidspunkt');
    custom.hidden = true;
    const repeat = el('select', 'as-rep');
    repeat.setAttribute('aria-label', 'Gentag');
    for (const [v, text] of REPEATS) repeat.add(new Option(text, v));
    const buttons = TIMES.map(([id, text]) => {
      const b = el('button', 'as-chip', text);
      b.type = 'button';
      b.dataset.pick = id;
      b.setAttribute('aria-pressed', 'false');
      b.addEventListener('click', () => set(pick === id ? '' : id));
      return b;
    });
    chips.append(...buttons, repeat);
    function set(id) {
      pick = id;
      for (const b of buttons) b.setAttribute('aria-pressed', String(b.dataset.pick === id));
      custom.hidden = id !== 'custom';
      if (id === 'custom' && !custom.value) custom.value = localValue(epoch(at(1, 9)));
    }
    repeat.addEventListener('change', () => { if (repeat.value && !pick) set('tomorrow'); });
    const me = {
      nodes: [chips, custom],
      sync() { // "I dag kl. 17" giver ikke mening efter kl. 17
        const late = new Date().getHours() >= 17;
        buttons[0].hidden = late;
        if (late && pick === 'today') set('');
      },
      get due() {
        if (pick === 'custom') {
          const d = new Date(custom.value);
          return Number.isNaN(d.getTime()) ? null : epoch(d);
        }
        const time = TIMES.find((t) => t[0] === pick)?.[2];
        return time ? epoch(time()) : null;
      },
      get repeat() { return repeat.value; },
      body(title) {
        const when = me.due, again = me.repeat;
        if (pick === 'custom' && !when) throw new Error('Vælg en dato og et klokkeslæt.');
        if (again && !when) throw new Error('Vælg et tidspunkt, når den skal gentages.');
        return { title, ...(when && { due: when }), ...(again && { repeat: again }) };
      },
      signature: () => `${pick}|${custom.value}|${repeat.value}`,
      reset() { custom.value = ''; repeat.value = ''; set(''); },
    };
    me.sync();
    return me;
  }

  // ==================== Ændringer ====================
  const taskUrl = (t) => `/api/husk/tasks/${encodeURIComponent(t.id)}`;

  async function add(body) {
    changes++;
    await ui.api('/api/husk/tasks', body);
    refresh();
  }

  async function setDone(t, done) {
    changes++;
    const res = await ui.api(taskUrl(t), { done }, 'PATCH');
    if (done && res.moved) ui.toast(`Gjort. Næste gang ${whenWords(res.task.due)}`);
    else if (done) ui.toast('Gjort', false, 'Fortryd', () => setDone(t, false).catch((e) => ui.toast(e.message, true)));
    await refresh();
  }

  async function remove(t) {
    const yes = await ui.ask({ title: 'Slet?', text: `Vil du slette »${raa(t.title)}«?`, yes: 'Slet', danger: true });
    if (!yes) return;
    changes++;
    await ui.api(taskUrl(t), null, 'DELETE');
    ui.toast('Slettet');
    await refresh();
  }

  function edit(t) {
    const name = ui.field('Titel', { value: t.title, maxLength: 200, autocapitalize: 'sentences', spellcheck: true });
    const note = ui.field('Note', { tag: 'textarea', value: t.note || '', maxLength: 2000, spellcheck: true });
    const first = localValue(t.due);
    const time = ui.field('Tidspunkt', { type: 'datetime-local', value: first }, 'Lad feltet stå tomt, hvis der ikke er nogen tid.');
    const repeat = ui.select('Gentag', REPEATS, t.repeat || '');
    let sheet = null;
    const extra = el('div', 'as-sheet-btns',
      first && ui.button('Fjern tid', () => { time.value = ''; repeat.value = ''; }, { cls: 'quiet' }),
      t.chat_id && ui.button('Åbn samtalen', () => { sheet.close(); openChat(t.chat_id); }, { icon: 'chat' }),
      ui.button('Slet', () => { sheet.close(); return remove(t); }, { cls: 'danger', icon: 'trash' }));
    sheet = ui.form({
      title: 'Ret',
      fields: [name.box, note.box, time.box, repeat.box, extra],
      submit: async () => {
        const title = name.value.trim();
        if (!title) throw new Error('Skriv, hvad du skal huske.');
        if (repeat.value && !time.value) throw new Error('Vælg et tidspunkt, når den skal gentages.');
        const body = {};
        if (title !== t.title) body.title = title;
        if (note.value !== (t.note || '')) body.note = note.value;
        if (time.value !== first) body.due = time.value ? epoch(new Date(time.value)) : null;
        if (repeat.value !== (t.repeat || '')) body.repeat = repeat.value;
        if (!Object.keys(body).length) return;
        changes++;
        await ui.api(taskUrl(t), body, 'PATCH');
        refresh();
      },
    });
  }

  // "Husk det her" fra en besked
  function remember({ title = '', chat_id = '' } = {}) {
    const name = ui.field('Hvad skal du huske?', { value: title, maxLength: 200, autocapitalize: 'sentences', spellcheck: true });
    const pick = timePicker();
    ui.form({
      title: 'Husk det her',
      fields: [name.box, el('div', 'as-pick', ...pick.nodes)],
      submit: async () => {
        const text = name.value.trim();
        if (!text) throw new Error('Skriv, hvad du skal huske.');
        await add({ ...pick.body(text), ...(chat_id && { chat_id }) });
        setTimeout(() => ui.toast('Gemt under Puls'), 0); // når vinduet er lukket, ellers ryger beskeden med det
      },
    });
  }

  // ==================== Siden ====================
  // Skelettet bygges én gang. Kun listerne tegnes om, så det, man skriver, aldrig forsvinder.
  let page = null;
  function build() {
    const heroDot = el('i', 'as-dot ok');
    heroDot.setAttribute('aria-hidden', 'true');
    const heroTitle = el('h2', '', 'Kigger efter …');
    const heroSub = el('p', 'u-note soft', '');
    const hero = el('div', 'as-hero', heroDot, el('div', 'as-hero-text', heroTitle, heroSub));
    hero.setAttribute('role', 'status');

    const oops = el('div', 'as-oops',
      el('p', 'u-note soft', 'Dine ting kunne ikke hentes lige nu.'),
      ui.button('Prøv igen', () => refresh()));
    oops.hidden = true;
    const alertsBox = el('div', 'as-part');
    const workBox = el('div', 'as-part');

    // Hurtig tilføjelse
    const input = el('input', 'u-input as-add-in');
    Object.assign(input, { type: 'text', placeholder: 'Hvad skal du huske?', maxLength: 200, autocomplete: 'off', enterKeyHint: 'done' });
    input.setAttribute('aria-label', 'Hvad skal du huske?');
    const go = el('button', 'u-btn lead as-add-go', el('span', '', 'Tilføj'));
    go.type = 'submit';
    const pick = timePicker();
    const form = el('form', 'as-card', el('div', 'as-add-row', input, go), ...pick.nodes);
    form.noValidate = true;
    let sending = false;
    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      const title = input.value.trim();
      if (sending) return;
      if (!title) { input.focus(); return; }
      sending = true;
      go.disabled = true;
      const typed = input.value, chosen = pick.signature();
      try {
        await add(pick.body(title));
        // Har man skrevet videre imens, bliver det stående
        if (input.value === typed) input.value = '';
        if (pick.signature() === chosen) pick.reset();
      } catch (err) {
        ui.toast(err.message, true);
      } finally {
        sending = false;
        go.disabled = false;
      }
    });
    const tasksBox = el('div', 'as-part');
    const mine = el('section', 'u-group as-mine', el('h2', 'u-h', 'Mine ting'), form, tasksBox);

    const looseBox = el('div', 'as-part');
    const checksBox = el('div', 'as-part');

    // Morgenoversigt
    const sw = ui.toggle(false, 'Send en oversigt om morgenen');
    const time = el('input', 'u-input as-time');
    time.type = 'time';
    time.setAttribute('aria-label', 'Klokken');
    const timeRow = el('label', 'u-row', el('span', 'u-lines', el('span', 'u-t', 'Klokken')), time);
    const digest = el('section', 'u-group as-digest', el('h2', 'u-h', 'Morgenoversigt'),
      el('div', 'u-list', el('label', 'u-row', el('span', 'u-lines', el('span', 'u-t as-wrap', 'Send en oversigt om morgenen')), sw), timeRow),
      el('p', 'u-foot', 'En kort besked på telefonen om det, der venter på dig.'));
    let saving = 0;
    const saveDigest = async () => {
      changes++;
      saving++;
      timeRow.hidden = !sw.checked;
      try {
        const res = await ui.api('/api/husk/digest', { enabled: sw.checked, time: time.value || husk?.digest?.time || '07:00' });
        if (husk) husk.digest = res.digest;
      } catch (err) {
        ui.toast(err.message, true);
      } finally {
        saving--;
        paint();
      }
    };
    sw.addEventListener('change', saveDigest);
    time.addEventListener('change', () => { if (time.value) saveDigest(); });

    const node = el('div', 'as-page', hero, oops, alertsBox, workBox, mine, looseBox, checksBox, digest);
    pageBox.replaceChildren(node);
    page = {
      heroDot, heroTitle, heroSub, oops, alertsBox, workBox, mine, tasksBox, looseBox, checksBox, digest, pick,
      paintDigest() {
        const d = husk?.digest;
        digest.hidden = !d;
        if (!d || saving) return;
        sw.checked = Boolean(d.enabled);
        if (document.activeElement !== time) time.value = d.time || '07:00';
        timeRow.hidden = !d.enabled;
      },
    };
  }

  // --- Mine ting ---
  let doneOpen = false;
  function taskRow(t) {
    const done = t.state === 'done';
    const tick = el('button', 'as-tick', el('span', 'as-box', ui.icon('check')));
    tick.type = 'button';
    tick.setAttribute('role', 'checkbox');
    tick.setAttribute('aria-checked', String(done));
    tick.setAttribute('aria-label', done ? `Fortryd: ${raa(t.title)}` : `Marker som gjort: ${raa(t.title)}`);
    const row = el('div', `as-task ${t.state}`, tick);
    ui.work(tick, async () => {
      row.classList.add('ticking');
      try { await setDone(t, !done); } finally { row.classList.remove('ticking'); }
    });

    const bits = [];
    if (t.state === 'overdue') bits.push(el('span', 'as-late', 'Over tid'));
    if (t.due && !done) bits.push(el('span', t.state === 'overdue' ? 'as-late' : '', capital(whenWords(t.due))));
    if (done && t.done_at) bits.push(el('span', '', `Gjort ${whenWords(t.done_at)}`));
    if (t.repeat) bits.push(el('span', '', REPEAT_WORD[t.repeat] || ''));
    if (t.source === 'agent') bits.push(el('span', '', 'Skrevet af en agent'));
    if (t.note) bits.push(el('span', '', raa(t.note.split('\n')[0].slice(0, 120))));
    const sub = bits.length ? bits.flatMap((b, i) => (i ? [' · ', b] : [b])) : null;
    const main = ui.row({ title: raa(t.title), sub: sub && el('span', '', ...sub), wrap: true, arrow: false, run: () => edit(t) });
    row.append(main);
    return row;
  }

  function paintTasks() {
    const tasks = husk?.tasks || [];
    page.mine.hidden = !husk && huskFailed; // fejlbeskeden øverst forklarer det
    ui.draw(page.tasksBox, husk ? [tasks] : 'henter', () => {
      if (!husk) return ui.loading();
      const open = tasks.filter((t) => t.state !== 'done'), done = tasks.filter((t) => t.state === 'done');
      const parts = [open.length ? ui.list(...open.map(taskRow)) : ui.note('Skriv noget ovenfor, så holder jeg øje med det.', 'soft as-empty')];
      if (done.length) {
        const fold = el('details', 'u-fold as-done', el('summary', '', `Gjort (${done.length})`), ui.list(...done.map(taskRow)));
        fold.open = doneOpen;
        fold.addEventListener('toggle', () => { doneOpen = fold.open; });
        parts.push(fold);
      }
      return parts;
    });
  }

  // --- Løse ender ---
  async function gitSheet(end) {
    const box = el('div', '', ui.loading());
    ui.sheet({ title: raa(end.title), body: box });
    try {
      const g = await ui.api(`/api/git/status?cwd=${encodeURIComponent(end.path)}`);
      const files = (g.files || []).slice(0, 40);
      box.replaceChildren(...[
        ui.note(raa(end.path), 'soft'),
        end.line && ui.note(end.line),
        files.length && ui.group('Ændrede filer', files.map((f) => ui.row({ title: raa(f.path), value: f.status }))),
        ui.note('Bed en agent om at gemme ændringerne, hvis de skal med.', 'soft'),
      ].filter(Boolean));
    } catch (err) {
      box.replaceChildren(ui.note(err.message, 'bad'));
    }
  }

  async function hide(end) {
    changes++;
    await ui.api('/api/husk/hide', { key: end.key });
    if (husk) husk.loose = husk.loose.filter((x) => x.key !== end.key);
    paint();
    ui.toast('Skjult, indtil der sker noget nyt.');
    await refresh();
  }

  let allLoose = false;
  function looseRow(end) {
    const open = end.chat_id ? () => openChat(end.chat_id) : end.path ? () => gitSheet(end) : null;
    const title = end.kind === 'git' ? raa(end.title) : chatTitle(end.title);
    // Spørgsmål og svar er skrevet af agenten og oversættes ikke. Hubbens egne linjer gør.
    const line = end.kind === 'git' || end.line === 'Venter på dit svar.' || end.line === 'Svaret er klar' ? end.line : raa(end.line);
    return el('div', 'as-item',
      ui.row({ dot: end.kind === 'question' ? 'warn' : end.kind === 'unread' ? 'ny' : 'off', title, sub: line, wrap: true, arrow: false, run: open || undefined }),
      el('div', 'since-acts',
        open && ui.button('Åbn', open, { cls: 'since-act', name: raa(end.title) }),
        ui.button('Skjul', () => hide(end), { cls: 'since-act quiet', name: raa(end.title) })));
  }

  function paintLoose() {
    const loose = husk?.loose || [];
    ui.draw(page.looseBox, [loose, allLoose], () => {
      if (!loose.length) return null;
      const shown = allLoose ? loose : loose.slice(0, 5);
      return ui.group('Løse ender', [
        ...shown.map(looseRow),
        loose.length > shown.length && ui.row({ title: `Vis ${loose.length - shown.length} mere`, quiet: true, run: () => { allLoose = true; paint(); } }),
      ].filter(Boolean));
    });
  }

  function paintWork() {
    const active = runningChats();
    ui.draw(page.workBox, [active.map((c) => [c.id, c.title, c.doing])], () => {
      if (!active.length) return null;
      return ui.group('I gang lige nu', active.map((c) => ui.row({
        dot: 'ok',
        live: true,
        title: c.title && c.title !== 'Ny opgave' ? window.__raa(c.title) : 'Ny samtale',
        sub: c.doing || 'Arbejder',
        wrap: true,
        arrow: true,
        run: () => openChat(c.id),
      })));
    });
  }

  // --- På plads ---
  const PANELS = { backup: () => ui.open('backup'), updates: () => ui.open('updates'), accounts: () => ui.open('accounts'), usage: () => ui.open('usage'), schedules: () => ui.open('schedules'), health: () => window.__drift?.open() };
  const RANK = { bad: 0, warn: 1, ok: 2 };
  const open_ = (c) => c.level !== 'ok' && !c.hidden;

  async function hideCheck(c, show) {
    changes++;
    await ui.api('/api/husk/hide', { key: show ? `check:${c.key}:` : `check:${c.key}:${c.level}`, show });
    c.hidden = !show;
    if (husk) husk.checks = [...husk.checks];
    paint();
    if (!show) ui.toast('Skjult, indtil det ændrer sig.');
    await refresh();
  }

  function checkRow(c) {
    const r = ui.row({ dot: c.hidden ? 'off' : c.level === 'bad' ? 'err' : c.level, title: c.label, sub: c.line, wrap: true, run: PANELS[c.open] });
    r.classList.add('as-check');
    if (c.level === 'ok') r.classList.add('as-ok');
    if (c.level === 'ok') return r;
    return el('div', 'as-item', r, el('div', 'since-acts',
      c.hidden
        ? ui.button('Vis igen', () => hideCheck(c, true), { cls: 'since-act quiet', name: c.label })
        : ui.button('Skjul', () => hideCheck(c, false), { cls: 'since-act quiet', name: c.label })));
  }

  function paintChecks() {
    const checks = husk?.checks || [];
    ui.draw(page.checksBox, [checks], () => {
      if (!checks.length) return null;
      const rank = (c) => (c.hidden ? 1.5 : RANK[c.level]);
      return ui.group('På plads', [...checks].sort((a, b) => rank(a) - rank(b)).map(checkRow));
    });
  }

  // --- Overskriften ---
  function paintHero(active) {
    const tasks = husk?.tasks, checks = husk?.checks || [];
    const mine = tasks ? tasks.filter((t) => t.state === 'overdue' || t.state === 'today').length : due;
    const questions = (husk?.loose || []).filter((x) => x.kind === 'question').length;
    const notOk = checks.filter(open_).length;
    const ends = (husk?.loose || []).length;
    const n = alerts.length + mine + questions + notOk;
    const unsure = failedLoad || huskFailed;
    let title, state;
    if (!loaded || (!husk && !huskFailed)) [title, state] = ['Kigger efter …', 'ok'];
    else if (n) [title, state] = [`${n} ting kræver dig`, serious() || checks.some((c) => open_(c) && c.level === 'bad') ? 'err' : 'warn'];
    else if (unsure) [title, state] = ['Puls kunne ikke tjekke det hele', 'warn'];
    else if (ends) [title, state] = ['Intet haster', 'ok'];
    else [title, state] = ['Alt er på plads', 'ok'];
    setText(page.heroTitle, window.__t(title));
    page.heroDot.className = `as-dot ${state}`;
    const rest = !n && !unsure && ends ? (ends === 1 ? '1 løs ende nedenfor.' : `${ends} løse ender nedenfor.`) : '';
    const sub = rest || (active ? followed(active) : loaded && husk && !n && !unsure ? 'Der er intet, der kræver dig lige nu.' : '');
    setText(page.heroSub, window.__t(sub));
    page.heroSub.hidden = !sub;
  }

  function paintPage(active) {
    if (!page) build();
    paintHero(active);
    page.oops.hidden = !huskFailed;
    page.pick.sync();
    ui.draw(page.alertsBox, [alerts], () => (alerts.length ? ui.group('Kræver dig nu', alerts.map(rowFor)) : null));
    paintWork();
    paintTasks();
    paintLoose();
    paintChecks();
    page.paintDigest();
  }

  function paint() {
    ensureHomeBtn();
    const active = runningChats().length;

    if (dashHost) {
      const calm = summaryText();
      ui.draw(dashHost, [alerts, due, active, failedLoad], () => ui.group('Puls', [
        ui.row({
          dot: stateOf(),
          title: calm,
          sub: urgent() ? '' : 'Holder øje med dine ting, hængende opgaver, fejl og konti — uden at bruge tokens.',
          wrap: true,
          value: 'Åbn Puls',
          arrow: true,
          run: openAssistent,
        }),
        ...alerts.map(rowFor),
      ]));
    }

    if (pageBox && (onPage() || page)) paintPage(active);
    paintIndicators();
  }

  let pending = null;
  async function fetchAll() {
    const seen = changes;
    const watch = ui.api('/api/watch').then((d) => {
      alerts = d.alerts || [];
      due = Number(d.need ?? d.due) || 0;  // opgaver i dag, spørgsmål og tjek
      failedLoad = false;
    }, () => { failedLoad = true; }).then(() => { loaded = true; paint(); });
    // Kun når siden ses: løse ender og tjekliste koster mere på hubben
    const own = onPage() ? ui.api('/api/husk').then((d) => {
      if (seen !== changes) return;
      husk = { tasks: d.tasks || [], loose: d.loose || [], checks: d.checks || [], digest: d.digest };
      huskFailed = false;
      paint();
    }, () => { huskFailed = true; paint(); }) : null;
    await Promise.all([watch, own]);
  }

  function load() {
    if (document.hidden || !loggedIn() || isGuest()) return Promise.resolve();
    pending ||= fetchAll().finally(() => { pending = null; });
    return pending;
  }
  // Efter en ændring: vent på et hentning, der allerede er i gang, og hent så igen
  async function refresh() {
    await pending;
    return load();
  }

  ui.head('assistent', () => ({ actions: [ui.round('Hent igen', 'refresh', () => refresh())] }));
  ui.onView('assistent', () => { paint(); refresh(); });
  ui.onView('dashboard', load);
  window.addEventListener('aihub-login', () => { ensureHomeBtn(); load(); });
  window.addEventListener('aihub-agenter', paint);
  window.__every(() => load(), 20000);

  window.__assistent = {
    status: () => ({ state: stateOf(), alerts: urgent(), running: runningChats().length, text: summaryText() }),
    open: openAssistent,
    refresh,
    remember,
  };

  paint();
  load();
})();
