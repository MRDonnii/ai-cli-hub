// Søg i alt (Ctrl+K) og besked på telefonen, når et svar er klar.
(() => {
  const $ = (id) => document.getElementById(id);
  const store = {
    get: (k) => { try { return localStorage.getItem(k) || ''; } catch { return ''; } },
    set: (k, v) => { try { if (v) localStorage.setItem(k, v); else localStorage.removeItem(k); } catch {} },
  };
  const svg = (d) => `<svg aria-hidden="true" viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round">${d}</svg>`;
  const ICON = {
    soeg: '<circle cx="11" cy="11" r="6.5"/><path d="m20 20-4.2-4.2"/>',
    luk: '<path d="M6 6l12 12M18 6 6 18"/>',
    ny: '<path d="M12 5v14M5 12h14"/>',
    mappe: '<path d="M3.5 7.5a2 2 0 0 1 2-2h4l2 2.5h7a2 2 0 0 1 2 2v7a2 2 0 0 1-2 2h-13a2 2 0 0 1-2-2z"/>',
    ur: '<circle cx="12" cy="12" r="8"/><path d="M12 7.5V12l3 2"/>',
    forbrug: '<path d="M5 19v-6M12 19V5M19 19v-9"/>',
    valg: '<path d="M4 8h9M17 8h3M4 16h3M11 16h9"/><circle cx="15" cy="8" r="2"/><circle cx="9" cy="16" r="2"/>',
    samtale: '<path d="M20 11.5a7.5 7.5 0 0 1-10.8 6.7L4.5 19.5l1.3-4.2A7.5 7.5 0 1 1 20 11.5z"/>',
  };
  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  async function api(path, body, opts = {}) {
    const res = await fetch(path, { credentials: 'same-origin', ...(body ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) } : {}), ...opts });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(typeof data.detail === 'string' ? data.detail : `HTTP ${res.status}`);
    return data;
  }
  const loggedIn = () => !$('app-shell').classList.contains('hidden');
  const view = (name) => document.querySelector(`.nav-item[data-view="${name}"]`)?.click();
  async function openChat(id) {
    view('chat');
    $('sidebar').classList.remove('open');
    await window.__openChat(id);
  }

  // ==================== Søg i alt ====================
  const find = document.createElement('div');
  find.id = 'find';
  find.className = 'find hidden';
  find.innerHTML = `<div class="find-box" role="dialog" aria-modal="true" aria-label="Søg i alt">
      <div class="find-head">
        <label class="find-field">${svg(ICON.soeg)}<input id="find-input" type="search" placeholder="Søg i alle samtaler" autocomplete="off" autocorrect="off" spellcheck="false" enterkeyhint="search" role="combobox" aria-expanded="true" aria-controls="find-list" aria-label="Søg i alle samtaler"></label>
        <button type="button" class="find-more" aria-expanded="false">Filtre</button>
        <button type="button" class="find-close" aria-label="Luk søgning">${svg(ICON.luk)}</button>
      </div>
      <div class="find-filters" hidden>
        <label>Projekt<select data-f="project"></select></label>
        <label>Agent<select data-f="provider"></select></label>
        <label>Hvornår<select data-f="span"><option value="">Alle tider</option><option value="1">I dag</option><option value="7">Sidste 7 dage</option><option value="30">Sidste 30 dage</option><option value="365">Sidste år</option><option value="x">Vælg datoer</option></select></label>
        <label class="find-date" hidden>Fra<input type="date" data-f="from"></label>
        <label class="find-date" hidden>Til<input type="date" data-f="to"></label>
        <label>Arkiv<select data-f="archived"><option value="exclude">Uden arkiverede</option><option value="only">Kun arkiverede</option><option value="all">Alle samtaler</option></select></label>
        <label class="find-check"><input type="checkbox" data-f="history" checked> Også samtaler fra terminalen</label>
      </div>
      <div id="find-list" class="find-list" role="listbox"></div>
    </div>`;
  document.body.append(find);
  const input = $('find-input');
  const list = $('find-list');
  let fresh = true, go = false; // passer resultaterne til det, der står i feltet, og er der trykket Enter imens
  let items = [], active = 0, asked = 0, timer = 0, before = null, recent = [];

  // Teksten med de fundne ord fremhævet. Positionerne fra hubben tæller tegn og ikke JavaScripts halve.
  function marked(text, marks = []) {
    const chars = Array.from(text);
    let out = '', at = 0;
    for (const [a, b] of marks) {
      out += `${esc(chars.slice(at, a).join(''))}<mark>${esc(chars.slice(a, b).join(''))}</mark>`;
      at = b;
    }
    return out + esc(chars.slice(at).join(''));
  }
  function when(seconds) {
    const d = new Date(seconds * 1000), now = new Date();
    const days = Math.round((new Date(now).setHours(0, 0, 0, 0) - new Date(d).setHours(0, 0, 0, 0)) / 86400000);
    if (days === 0) return d.toLocaleTimeString('da-DK', { hour: '2-digit', minute: '2-digit' });
    if (days === 1) return 'i går';
    return d.toLocaleDateString('da-DK', { day: 'numeric', month: 'short', ...(d.getFullYear() === now.getFullYear() ? {} : { year: 'numeric' }) });
  }
  // --- Filtre ---
  const filters = find.querySelector('.find-filters'), more = find.querySelector('.find-more');
  const f = (name) => filters.querySelector(`[data-f="${name}"]`);
  f('history').checked = store.get('aihub_find_history') !== '0';
  function fillFilters() {
    const set = (sel, rows) => { const now = sel.value; sel.replaceChildren(...rows.map(([v, t]) => new Option(t, v))); sel.value = rows.some(([v]) => v === now) ? now : ''; };
    set(f('project'), [['', 'Alle projekter'], ...(window.__chatState?.chatProjects || []).map((p) => [p.id, window.__raa(p.name)])]);
    set(f('provider'), [['', 'Alle agenter'], ...(window.__chatState?.catalog?.providers || []).filter((p) => p.id !== 'auto' && !p.hidden).map((p) => [p.id, window.__ui.shortAgent(p.name)])]);
    f('history').closest('label').hidden = Boolean(window.__me?.guest);
  }
  const day = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
  function query(q) {
    const p = new URLSearchParams({ q });
    for (const name of ['project', 'provider']) if (f(name).value) p.set(name, f(name).value);
    if (f('archived').value !== 'exclude') p.set('archived', f('archived').value);
    const span = f('span').value;
    if (span === 'x') { if (f('from').value) p.set('date_from', f('from').value); if (f('to').value) p.set('date_to', f('to').value); }
    else if (span) { const d = new Date(); d.setDate(d.getDate() - (Number(span) - 1)); p.set('date_from', day(d)); }
    if (f('history').checked && !window.__me?.guest) p.set('include_history', 'true');
    return `/api/search?${p}`;
  }
  const narrowed = () => Boolean(f('project').value || f('provider').value || f('span').value || f('archived').value !== 'exclude');
  more.addEventListener('click', () => {
    filters.hidden = !filters.hidden;
    more.setAttribute('aria-expanded', String(!filters.hidden));
    if (!filters.hidden) fillFilters();
  });
  filters.addEventListener('change', (e) => {
    if (e.target === f('history')) store.set('aihub_find_history', e.target.checked ? '' : '0');
    filters.querySelectorAll('.find-date').forEach((l) => { l.hidden = f('span').value !== 'x'; });
    more.classList.toggle('on', narrowed());
    asked += 1;
    look();
  });

  // En samtale fra terminalen ligger ikke i hubben endnu. Den lægges ind, når der trykkes på den.
  const historyItem = (c) => ({
    html: `<span class="find-ic">${svg(ICON.ur)}</span><span class="find-text"><span class="find-top"><span class="find-title">${marked(c.title || 'Uden titel', c.title_marks)}</span><span class="find-when">${c.updated_at ? esc(when(c.updated_at)) : ''}</span></span>${c.snippet ? `<span class="find-snippet">${marked(c.snippet, c.marks)}</span>` : ''}<span class="find-meta">Fra terminalen${c.provider_label ? ` · ${esc(c.provider_label)}` : ''}</span></span>`,
    run: async () => {
      try {
        const { chat } = await api('/api/history/import', { uid: c.uid });
        await openChat(chat.id);
      } catch (err) { window.__ui.toast(err.message, true); }
    },
  });

  const project = (id) => window.__chatState?.chatProjects.find((p) => p.id === id)?.name || '';

  const SHORTCUTS = [
    ['Ny samtale', ICON.ny, () => { view('chat'); $('sidebar').classList.remove('open'); $('chat-new-btn').click(); }],
    ['Projekter', ICON.mappe, () => view('projects')],
    ['Planlagt', ICON.ur, () => view('schedules')],
    ['Forbrug', ICON.forbrug, () => view('usage')],
    ['Indstillinger', ICON.valg, () => view('settings')],
  ];
  function snippet(c) {
    if (!c.snippet) return '';
    const at = c.message_at;
    const day = at && when(at);
    const clock = at && new Date(at * 1000).toLocaleTimeString('da-DK', { hour: '2-digit', minute: '2-digit' });
    const date = !at ? 'Ukendt tidspunkt' : day === clock ? clock : `${day} ${clock}`;
    return `<span class="find-meta">${c.role === 'user' ? 'Dig' : 'Agenten'} · ${esc(date)}</span><span class="find-snippet">${marked(c.snippet, c.marks)}</span>`;
  }
  window.__hitSnippet = snippet;
  const chatItem = (c, q) => ({
    html: `<span class="find-ic">${svg(ICON.samtale)}</span><span class="find-text"><span class="find-top"><span class="find-title">${marked(c.title, c.title_marks)}</span><span class="find-when">${c.archived ? 'Arkiveret · ' : ''}${c.snippet ? '' : esc(when(c.updated_at))}</span></span>${snippet(c)}${
      project(c.project_id) ? `<span class="find-meta">${esc(window.__raa(project(c.project_id)))}${q && c.count > 1 ? ` · ${c.count} beskeder passer` : ''}</span>` : q && c.count > 1 ? `<span class="find-meta">${c.count} beskeder passer</span>` : ''}</span>`,
    run: async () => { await openChat(c.id); if (q && c.snippet) window.__find.jump(c); },
  });

  function show(groups, empty) {
    items = groups.flatMap((g) => g[1]);
    let n = 0;
    list.innerHTML = groups.filter((g) => g[1].length).map(([head, rows]) => `<div class="find-group" role="group" aria-label="${head}"><div class="find-head-text" aria-hidden="true">${head}</div>${
      rows.map((r) => `<button type="button" class="find-item" role="option" tabindex="-1" id="find-${n}" data-n="${n++}">${r.html}</button>`).join('')}</div>`).join('')
      || `<p class="find-empty">${empty}</p>`;
    fresh = true;
    list.scrollTop = 0;
    list.removeAttribute('aria-busy');
    list.classList.toggle('find-home', !input.value.trim());
    select(0, false);
  }
  function select(n, scroll = true) {
    active = items.length ? (n + items.length) % items.length : 0;
    list.querySelectorAll('.find-item').forEach((b, i) => b.setAttribute('aria-selected', String(i === active)));
    input.setAttribute('aria-activedescendant', items.length ? `find-${active}` : '');
    if (scroll) (active ? $(`find-${active}`) : list.firstElementChild)?.scrollIntoView({ block: 'nearest' });
  }
  function home() {
    show([
      ['Genveje', SHORTCUTS.map(([label, icon, run]) => ({ html: `<span class="find-ic">${svg(icon)}</span><span class="find-text">${label}</span>`, run }))],
      ['Seneste', recent.slice(0, 8).map((c) => chatItem(c))],
    ]);
  }
  async function look() {
    const q = input.value.trim(), n = ++asked;
    if (!q) return home();
    try {
      const { results } = await api(query(q));
      const own = results.filter((r) => r.source !== 'history'), old = results.filter((r) => r.source === 'history');
      if (n === asked) show([[own.length === 1 ? '1 samtale' : `${own.length}${own.length >= 30 ? '+' : ''} samtaler`, own.map((r) => chatItem(r, q))], ['Fra terminalen', old.map(historyItem)]], narrowed() ? 'Ingen fund. Prøv at fjerne et filter.' : 'Ingen fund. Prøv færre eller andre ord.');
    } catch {
      if (n === asked) show([], 'Der kunne ikke søges lige nu. Prøv igen.');
    }
    if (n === asked && go) { go = false; run(0); }
  }

  async function openFind() {
    if (!loggedIn()) return;
    if (find.classList.contains('hidden')) before = document.activeElement;
    find.classList.remove('hidden');
    input.value = '';
    go = false;
    recent = window.__chatState?.chats || [];
    asked += 1;
    if (!filters.hidden) fillFilters();
    home();
    input.focus();
    try { recent = (await api('/api/chats')).chats; if (!input.value) home(); } catch {}
  }
  function closeFind(back = true) {
    if (find.classList.contains('hidden')) return;
    find.classList.add('hidden');
    input.blur();
    if (back && before?.isConnected) before.focus({ preventScroll: true });
  }
  function run(n) {
    const item = items[n];
    if (!item) return;
    closeFind(false);
    item.run();
  }

  input.addEventListener('input', () => { asked += 1; fresh = go = false; list.setAttribute('aria-busy', 'true'); clearTimeout(timer); timer = setTimeout(look, input.value.trim() ? 120 : 0); });
  list.addEventListener('click', (e) => { const b = e.target.closest('.find-item'); if (b) run(Number(b.dataset.n)); });
  list.addEventListener('pointermove', (e) => { const b = e.target.closest('.find-item'); if (b && e.pointerType === 'mouse' && Number(b.dataset.n) !== active) select(Number(b.dataset.n), false); });
  // Rulles der i listen på telefonen, skal tastaturet væk.
  list.addEventListener('touchmove', () => input.blur(), { passive: true });
  find.addEventListener('click', (e) => { if (e.target === find || e.target.closest('.find-close')) closeFind(); });
  find.addEventListener('keydown', (e) => {
    const inFilters = e.target.closest('.find-filters, .find-more');
    if (inFilters && e.key !== 'Escape') return;
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); select(active + (e.key === 'ArrowDown' ? 1 : -1)); }
    else if (e.key === 'Enter' && !e.isComposing && !e.target.closest('.find-close')) { e.preventDefault(); if (fresh) run(active); else go = true; }
    else if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); closeFind(); }
    else if (e.key === 'Tab' && filters.hidden) { e.preventDefault(); if (e.target === input) more.focus(); else input.focus(); }
  });
  window.addEventListener('keydown', (e) => {
    if ((e.ctrlKey || e.metaKey) && !e.shiftKey && !e.altKey && e.key.toLowerCase() === 'k') { e.preventDefault(); openFind(); }
  });
  $('cmdk-open-btn')?.addEventListener('click', openFind);
  window.__search = openFind;

  // Klassisk har et søgefelt i selve listen. Behold også fund på mappe, model og agent.
  if (!document.documentElement.classList.contains('shell')) {
    const field = $('chat-search-input');
    let pending, last = {}; // sidste svar, så fundene ikke blinker, når listen tegnes igen
    window.__threadSearch = (box, local, provider) => {
      const q = field.value.trim();
      clearTimeout(pending);
      const draw = (all, waiting) => {
        const results = all.filter((r) => provider === 'all' || (window.__chatState.chats.find((c) => c.id === r.id)?.by || r.provider).startsWith(provider));
        const ids = new Set(results.map((r) => r.id));
        const rows = [...results, ...local.filter((c) => !ids.has(c.id))];
        box.replaceChildren(...rows.map((r) => {
          const b = document.createElement('button'), item = chatItem(r, q);
          b.type = 'button';
          b.className = 'find-item';
          b.innerHTML = item.html;
          b.onclick = item.run;
          return b;
        }));
        if (!rows.length) box.textContent = waiting ? 'Søger …' : 'Ingen fund';
      };
      draw(last.q === q ? last.results : [], last.q !== q);
      pending = setTimeout(async () => {
        const { results = [] } = await api(`/api/search?q=${encodeURIComponent(q)}`).catch(() => ({}));
        if (field.value.trim() !== q || window.__chatState.filterProvider !== provider) return;
        last = { q, results };
        draw(results);
      }, 120);
      return true;
    };
    const btn = document.createElement('button');
    btn.className = 'btn btn-ghost btn-sm';
    btn.textContent = 'Find i samtalen';
    btn.onclick = () => window.__find.open();
    $('chat-export-btn').before(btn);
  }

  // ==================== Besked, når et svar er klar ====================
  let device = store.get('aihub_device');
  if (!device) { device = Math.random().toString(36).slice(2) + Date.now().toString(36); store.set('aihub_device', device); }
  const ios = /iPad|iPhone|iPod/.test(navigator.userAgent) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
  const installed = () => navigator.standalone || matchMedia('(display-mode: standalone)').matches;
  const supported = window.isSecureContext && 'serviceWorker' in navigator && 'PushManager' in window && 'Notification' in window;
  let on = supported && store.get('aihub_push') === '1';
  let server = null, registration = null;
  // I iPhone-appen kan siden ikke selv få beskeder. Appen henter og viser dem, og siden siger kun, hvad der er valgt.
  const app = window.webkit?.messageHandlers?.aihubNotices;
  let refused = false;
  const tellApp = async (message) => {
    const state = await app.postMessage(message);
    [on, refused] = [state.on, state.refused];
    store.set('aihub_push', on ? '1' : '');
    paint();
  };

  // Hvorfor beskeder ikke kan slås til her. Tom, når de kan.
  function hindrance() {
    if (app) return refused ? 'Der er sagt nej til beskeder. Tillad dem i telefonens indstillinger under AI CLI Hub, og prøv igen.' : '';
    if (!window.isSecureContext) return 'Beskeder virker kun, når siden åbnes med en adresse, der begynder med https.';
    if (ios && !installed()) return 'Læg først siden på hjemmeskærmen: tryk på Del-knappen, og vælg "Føj til hjemmeskærm". Åbn den derfra, og slå beskeder til her. Det kræver iOS 16.4 eller nyere.';
    if (!supported) return 'Denne browser kan ikke modtage beskeder.';
    if (server && !server.available) return 'Hubben skal opdateres helt, før den kan sende beskeder.';
    if (Notification.permission === 'denied') return 'Der er sagt nej til beskeder. Tillad dem i telefonens eller browserens indstillinger, og prøv igen.';
    return '';
  }
  const bytes = (text) => Uint8Array.from(atob(text.replace(/-/g, '+').replace(/_/g, '/')), (c) => c.charCodeAt(0));
  const text64 = (buffer) => btoa(String.fromCharCode(...new Uint8Array(buffer))).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');

  async function ready() {
    registration ||= await navigator.serviceWorker.register('/sw.js');
    await navigator.serviceWorker.ready;
    server ||= await api('/api/push');
  }
  async function subscribe() {
    await ready();
    if (!server.available) throw new Error(hindrance());
    let sub = await registration.pushManager.getSubscription();
    const old = sub?.options?.applicationServerKey;
    if (old && text64(old) !== server.key) { await sub.unsubscribe(); sub = null; }
    sub ||= await registration.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: bytes(server.key) });
    const { endpoint, keys } = sub.toJSON();
    await api('/api/push/subscribe', { endpoint, p256dh: keys.p256dh, auth: keys.auth, device, origin: location.origin });
  }
  const subscription = async () => (await navigator.serviceWorker.getRegistration('/'))?.pushManager.getSubscription();
  async function unsubscribe() {
    const sub = await subscription();
    if (!sub) return;
    await api('/api/push/unsubscribe', { endpoint: sub.endpoint }, { keepalive: true }).catch(() => {});
    await sub.unsubscribe();
  }

  const panel = document.createElement('div');
  panel.className = 'panel push-panel';
  panel.innerHTML = `<div class="panel-head"><h2 id="push-title">Besked, når et svar er klar</h2></div>
    <div class="push-choice" role="group" aria-labelledby="push-title"><button type="button" data-push="">Fra</button><button type="button" data-push="1">Når appen er lukket</button></div>
    <p class="muted">Telefonen giver besked, når et svar har været længe undervejs, når der ventes på dit svar, og når noget går galt.</p>
    <button type="button" class="btn btn-ghost push-test">Send en prøve</button>
    <p class="push-note" role="status"></p>`;
  const note = panel.querySelector('.push-note');
  function paint(message) {
    const why = hindrance();
    panel.querySelectorAll('[data-push]').forEach((b) => {
      b.setAttribute('aria-pressed', String(Boolean(b.dataset.push) === on));
      b.disabled = Boolean(b.dataset.push) && Boolean(why) && !on;
    });
    panel.querySelector('.push-test').hidden = !on;
    note.textContent = message ?? why;
  }
  async function turn(next) {
    if (app) return tellApp({ turn: next }).catch(() => {});
    try {
      if (next) {
        // Spørgsmålet skal stilles direkte på trykket, ellers viser iPhone det ikke.
        if (await Notification.requestPermission() !== 'granted') return paint();
        paint('Slår beskeder til ...');
        await subscribe();
        on = true;
        store.set('aihub_push', '1');
        paint('Beskeder er slået til på denne enhed.');
      } else {
        on = false;
        store.set('aihub_push', '');
        paint();
        navigator.clearAppBadge?.().catch(() => {});
        if (supported) await unsubscribe();
      }
    } catch (err) {
      paint(`Det lykkedes ikke. ${err.message}`);
    }
  }
  panel.querySelector('.push-choice').addEventListener('click', (e) => { const b = e.target.closest('[data-push]'); if (b && Boolean(b.dataset.push) !== on) turn(Boolean(b.dataset.push)); });
  panel.querySelector('.push-test').addEventListener('click', async () => {
    if (app) return tellApp({ test: true }).catch(() => {});
    paint('Sender ...');
    try {
      await subscribe();
      await api('/api/push/test', { endpoint: (await subscription()).endpoint });
      paint('Prøven er sendt. Den kommer om et øjeblik.');
    } catch (err) {
      paint(err.message);
    }
  });
  if (app) panel.querySelector('.muted').append(' Er appen lukket længe, bestemmer iPhone, hvor hurtigt beskeden kommer. Har du også hubben som genvej på hjemmeskærmen, så slå kun beskeder til ét af stederne.');
  $('view-settings')?.prepend(panel);
  paint();
  $('logout-btn')?.addEventListener('click', () => { if (app) tellApp({ out: true }).catch(() => {}); else if (on) turn(false); }, true);

  // ==================== Hvad der er fremme på skærmen ====================
  // Der sendes ikke besked om en samtale, man sidder og ser på. Tallet på app-ikonet er de ulæste.
  let told = '', toldAt = 0;
  function report() {
    const visible = document.visibilityState === 'visible';
    const chat = visible && $('view-chat').classList.contains('active') ? window.__chatState?.activeChatId || '' : '';
    // Svares der stadig, siges det, hvor langt skærmen er nået. Ellers kan et svar, der bliver færdigt, idet man går, gå tabt.
    const st = window.__chatState, busy = chat && (st.activeRuns[chat] || st.streamingChats.has(chat));
    const upto = busy ? Math.max(0, ...(st.activeChat?.messages || []).map((m) => (m.role === 'assistant' && m.created_at) || 0)) : null;
    const now = `${visible} ${chat} ${upto}`;
    if (!loggedIn() || (now === told && (!visible || Date.now() - toldAt < 15000))) return;
    told = now;
    toldAt = Date.now();
    api('/api/push/seen', { device, chat_id: chat, visible, upto }, { keepalive: true })
      .then(({ unread }) => {
        // `busy`: der ventes på et svar lige nu. Det er her, appen første gang spørger, om den må give besked.
        if (app) tellApp({ unread, busy: Boolean(busy) }).catch(() => {});
        else if (on) (unread ? navigator.setAppBadge?.(unread) : navigator.clearAppBadge?.())?.catch(() => {});
      })
      .catch(() => { told = ''; });
  }
  window.__every(report, 2000, { hidden: true });
  window.__tellSeen = report;
  for (const ev of ['visibilitychange', 'pagehide']) document.addEventListener(ev, report);

  // ==================== Tryk på en besked ====================
  const typed = new WeakSet();
  // I et vindue med en Gem-knap tæller alt, der er valgt, også lister og kontakter.
  const FORM = 'form:has([type=submit])';
  const changed = (e) => { typed.add(e.target); const f = e.target.closest?.(FORM); if (f) typed.add(f); };
  for (const ev of ['input', 'change']) document.addEventListener(ev, changed, true);
  const TEXT = 'textarea, input:not([type=search], [type=checkbox], [type=radio], [type=range])';
  // Lukker ark og vinduer, så samtalen kan ses. Har man skrevet eller ændret noget i et af dem, bliver de stående.
  function clearWindows() {
    const fields = document.querySelectorAll(`:is(dialog[open], .mb-sheet) :is(${TEXT}, ${FORM})`);
    if ([...fields].some((f) => typed.has(f) && (f.matches('form') || f.value.trim()))) return false;
    window.__mobile?.closeAll();
    document.querySelectorAll('dialog[open]').forEach((d) => d.close());
    return true;
  }
  function openWhenReady(id, tries = 0) {
    if (!id || id === 'login') return; // spørgelinjen beder bare om, at der bliver logget ind
    if (loggedIn() && window.__chatState?.chats.length) {
      closeFind(false);
      const seen = clearWindows();
      openChat(id).then(() => { if (!seen) window.__ui.toast('Samtalen ligger klar bag vinduet'); }).catch(() => window.__ui.toast('Samtalen kunne ikke åbnes. Prøv igen.'));
    } else if (tries < 100) setTimeout(() => openWhenReady(id, tries + 1), 200);
  }
  window.__openWhenReady = openWhenReady; // computer-appen åbner samtalen fra spørgelinjen
  // En besked, der peger på en side og ikke en samtale (påmindelser fra Puls).
  function openSide(name, tries = 0) {
    if (name !== 'assistent') return;
    if (loggedIn() && window.__ui.open) {
      clearWindows();
      window.__ui.open(name);
    } else if (tries < 100) setTimeout(() => openSide(name, tries + 1), 200);
  }
  const side = new URLSearchParams(location.search).get('side');
  if (side) {
    history.replaceState(null, '', location.pathname);
    openSide(side);
  }
  const wanted = new URLSearchParams(location.search).get('samtale');
  if (wanted) {
    if (wanted !== 'login') store.set('aihub_active_chat_id', wanted);
    history.replaceState(null, '', location.pathname);
    openWhenReady(wanted);
  }
  if (supported) {
    navigator.serviceWorker.addEventListener('message', (e) => { openSide(e.data?.side); openWhenReady(e.data?.samtale); });
    navigator.serviceWorker.startMessages();
    // Efter en genstart eller en ny nøgle meldes enheden til igen af sig selv.
    const renew = (tries = 0) => {
      if (loggedIn()) (on && Notification.permission === 'granted' ? subscribe() : ready()).then(() => paint()).catch(() => {});
      else if (tries < 60) setTimeout(() => renew(tries + 1), 1000);
    };
    renew();
  }
})();
