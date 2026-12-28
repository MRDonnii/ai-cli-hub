(() => {
  if (/Electron/i.test(navigator.userAgent || '') && /Mac/i.test(navigator.platform || navigator.userAgent || '')) {
    document.documentElement.classList.add('electron-mac');
  }
  const ui = window.__ui;
  const { $, api, el, icon, row, group, phone } = ui;
  const root = document.documentElement;
  const split = matchMedia('(min-width:1100px)'); // plads til rækkerne i Indstillinger ved siden af siden
  const state = {
    user: null,
    view: 'dashboard',
    sessions: [],
    activeSessionId: null,
    projects: [],
    presets: {},
    links: [],
    term: null,
    fitAddon: null,
    ws: null,
    fontSize: 14,
  };
  try { state.fontSize = Number(localStorage.getItem('aihub_term_font')) || (phone.matches ? 13 : 14); } catch {}

  function hideSplash() {
    const sp = $('boot-splash');
    if (!sp) return;
    sp.classList.add('vaek'); // toner blødt ud
    setTimeout(() => sp.remove(), 220);
  }

  function showLogin() {
    hideSplash();
    state.user = null; // stopper de løbende opdateringer, til der er logget ind igen
    if (!$('login-screen').classList.contains('hidden')) return; // flyt ikke markøren, mens der skrives
    $('app-shell').classList.add('hidden');
    $('login-screen').classList.remove('hidden');
    if (!$('login-user').value) try { $('login-user').value = localStorage.getItem('aihub_user') || ''; } catch {}
    // På telefonen kommer tastaturet først, når man selv trykker, så man når at bruge en gemt kode
    if (!phone.matches) $($('login-user').value ? 'login-pass' : 'login-user').focus();
    api('/api/auth/me').then((me) => me.problem && loginError(me.problem)).catch(() => {}); // login-filen på hubben er ødelagt
  }

  window.__showLogin = showLogin;

  // Kladder, samtaler og valg i browseren hører til den, der er logget ind. Logger en anden ind, lægges de til side under
  // ejerens navn og hentes frem igen, når han kommer tilbage. Siden hentes på ny, så intet bliver hængende i hukommelsen.
  const OWNER = 'aihub_ejer', ASIDE = 'aihub_gemt_';
  const MINE = /^aihub_(drafts|running|done|active_chat_id|used_at|home_pick|home_surface|ultracode|ultracode_usendt|outbox_.+|hold|spoerg_alle|hurtig|bakke|kind|last_.+|filter_prov)$/;
  let owner = '';
  function claim(me) {
    try {
      const old = localStorage.getItem(OWNER);
      owner = me.guest ? `gæst ${me.guest.id}` : me.username; // to gæster kan hedde det samme
      if (old === owner) return false;
      // Fra før der blev skrevet navn på: det er ejerens, for en gæst kommer først til bagefter
      if (!old && !me.guest) { localStorage.setItem(OWNER, owner); return false; }
      const keys = Object.keys(localStorage).filter((k) => MINE.test(k)), kept = localStorage.getItem(ASIDE + owner);
      const theirs = Object.fromEntries(keys.map((k) => [k, localStorage.getItem(k)]));
      // Der ryddes først, så kopien har plads. Fejler den, må den næste stadig ikke se noget.
      keys.forEach((k) => localStorage.removeItem(k));
      localStorage.removeItem(ASIDE + owner);
      try {
        if (keys.length) localStorage.setItem(ASIDE + (old || localStorage.getItem('aihub_user') || 'ejer'), JSON.stringify(theirs));
      } catch {}
      for (const [k, v] of Object.entries(JSON.parse(kept || '{}'))) if (MINE.test(k)) localStorage.setItem(k, v);
      localStorage.setItem(OWNER, owner);
      sessionStorage.removeItem('aihub_filer');
      return true;
    } catch { return false; } // uden lager er der heller intet at blande sammen
  }
  function fresh() {
    $('app-shell').classList.add('hidden'); // så den gamle side ikke gemmer noget på vej ud
    location.reload();
  }
  // Logger en anden ind i et andet faneblad, gælder det også her
  window.addEventListener('storage', (e) => { if (e.key === OWNER && owner && e.newValue && e.newValue !== owner) fresh(); });
  window.addEventListener('aihub-renamed', (e) => { owner = e.detail; try { localStorage.setItem(OWNER, owner); } catch {} });

  function showApp(me) {
    if (claim(me)) return fresh();
    hideSplash();
    state.user = me.username;
    $('current-user').textContent = me.username;
    $('login-screen').classList.add('hidden');
    $('app-shell').classList.remove('hidden');
    setView('chat');
    window.__me = me; // til de filer, der først er hentet bagefter
    window.dispatchEvent(new CustomEvent('aihub-login', { detail: me }));
    refreshAll();
  }

  // --- Siderne ---
  const TITLES = {
    dashboard: 'Oversigt', assistent: 'Assistent', chat: 'Samtale', history: 'Alle samtaler', usage: 'Forbrug', skills: 'Skills', mcp: 'Værktøjer',
    schedules: 'Planlagt', terminal: 'Terminal', remote: 'Remote Control', accounts: 'Konti', models: 'Egne modeller', updates: 'Opdateringer',
    projects: 'Mapper', machines: 'Maskiner', settings: 'Indstillinger', look: 'Udseende', push: 'Beskeder', appsync: 'Claude-appen', advisor: 'Rådgiver',
    voice: 'Stemme', access: 'Adgang udefra', browser: 'Browser', login: 'Dit login', backup: 'Sikkerhedskopi', memory: 'Hukommelse', reserve: 'Reserve', about: 'Om hubben',
  };
  // Undersiderne i Indstillinger. På computeren står rækkerne til venstre, så længe man er på en af dem.
  const UNDER = ['usage', 'accounts', 'models', 'look', 'push', 'appsync', 'advisor', 'voice', 'remote', 'access', 'browser', 'login', 'updates', 'backup', 'memory', 'reserve', 'about'];
  let lastUnder = UNDER[0];
  const trail = []; // vejen ind på telefonen, så tilbage-stryg fører samme vej ud

  function paintHead() {
    const { title, actions = [] } = ui.heads[state.view]?.() || {};
    $('topbar-title').replaceChildren(title || TITLES[state.view] || '');
    $('page-actions').replaceChildren(...actions);
  }
  ui.paintHead = (name) => { if (!name || name === state.view) paintHead(); };

  // I indstillingerne foldes hovedmenuen sammen, så der kun er én menu ad gangen. Brugerens eget valg vender tilbage bagefter.
  let slim = false, tight = false;
  try { slim = localStorage.getItem('aihub_sidebar_collapsed') === '1'; } catch {}
  if (slim && !phone.matches) $('sidebar').classList.add('collapsed');
  function makeRoom(on) {
    if (tight === on) return;
    tight = on;
    if (!phone.matches) $('sidebar').classList.toggle('collapsed', on || slim);
  }

  function setView(name, how = '') {
    if (name === 'settings' && split.matches) name = lastUnder;
    if (!how || how === 'rail') while (trail.length) trail.pop().release();
    const from = state.view;
    state.view = name;
    if (UNDER.includes(name)) lastUnder = name;
    const rail = UNDER.includes(name) || (name === 'machines' && how === 'rail');
    root.toggleAttribute('data-rail', rail);
    makeRoom(rail || name === 'settings');
    // Står rækkerne til venstre, er siden markeret dér og ikke også i hovedmenuen
    document.querySelectorAll('.nav-item').forEach((b) => b.classList.toggle('active', b.dataset.view === name && !(rail && split.matches)));
    document.querySelectorAll('.view').forEach((v) => v.classList.toggle('active', v.id === `view-${name}`));
    const activeView = $(`view-${name}`);
    const mainEl = document.querySelector('.main');
    mainEl?.classList.toggle('in-chat', name === 'chat');
    mainEl?.classList.toggle('in-pg', Boolean(activeView?.classList.contains('pg-view')));
    mainEl?.classList.toggle('in-page', Boolean(activeView?.classList.contains('v-page')));
    $('app-shell')?.classList.toggle('in-chat', name === 'chat');
    root.classList.toggle('in-chat', name === 'chat');
    paintHead();
    $('sidebar').classList.remove('open');
    if (from !== name && (how === 'ind' || how === 'ud')) slide(from, name, how === 'ud');
    if (name === 'terminal') {
      renderTerminalTabs();
      if (state.activeSessionId && state.term) setTimeout(fitTerminal, 50);
      else if (state.activeSessionId) attachSession(state.activeSessionId);
      else if (state.sessions.length) attachSession(state.sessions[0].id);
    } else if (name === 'dashboard') { loadSystem(); loadSessions(); }
    window.dispatchEvent(new CustomEvent('aihub-view', { detail: name }));
  }
  window.__setView = setView;

  // Den nye side glider ind fra højre, mens den gamle trækker sig lidt. Tilbage går det den anden vej.
  let moving = [];
  function slide(from, to, back) {
    const top = $(`view-${back ? from : to}`), under = $(`view-${back ? to : from}`);
    moving.forEach((a) => a.finish());
    if (ui.calm.matches || !top?.animate || !under) return;
    const mainEl = document.querySelector('.main');
    top.classList.add('v-top'); under.classList.add('v-under'); mainEl?.classList.add('has-v-top');
    const go = (n, frames) => n.animate(back ? [...frames].reverse() : frames, { duration: 300, easing: 'cubic-bezier(.32,.72,0,1)', fill: 'both' });
    const mine = moving = [
      go(top, [{ transform: 'translateX(100%)' }, { transform: 'none' }]),
      go(under, [{ transform: 'none', opacity: 1 }, { transform: 'translateX(-24%)', opacity: 0.35 }]),
      $('topbar-title').animate([{ opacity: 0 }, { opacity: 1 }], { duration: 260 }),
    ];
    mine[0].onfinish = () => { mine.forEach((a) => a.cancel()); if (moving === mine) moving = []; top.classList.remove('v-top'); under.classList.remove('v-under'); mainEl?.classList.remove('has-v-top'); };
  }

  // Fra en række til en underside. På telefonen kan man komme tilbage med et stryg.
  ui.open = (name) => {
    if (!phone.matches || !window.__mobile || state.view === 'chat' || state.view === name) return setView(name, 'rail');
    const from = state.view, page = $(`view-${from}`), y = page.scrollTop;
    setView(name, 'ind');
    const step = {};
    const back = (instant) => {
      const i = trail.indexOf(step);
      if (i < 0) return;
      trail.splice(i).reverse().forEach((s) => s.release());
      setView(from, instant ? 'straks' : 'ud');
      page.scrollTop = y;
    };
    step.release = window.__mobile.layer(back);
    trail.push(step);
  };
  $('page-back').append(ui.icon('back'));
  $('page-back').onclick = () => setView('settings');
  split.addEventListener('change', () => { if (state.user && (state.view === 'settings' || root.hasAttribute('data-rail'))) setView(state.view, 'rail'); });

  // --- Det, siderne viser ---
  async function refreshAll() {
    await Promise.allSettled([loadSystem(), loadProjects(), loadSessions()]);
  }

  // --- Oversigt ---
  const serverBox = el('div', ''), termBox = el('div', ''), netBox = el('div', '');
  $('dash-box').append(serverBox, el('div', ''), termBox, el('div', ''), netBox);
  $('dash-box').children[1].id = 'dash-usage';
  $('dash-box').children[3].id = 'dash-clis';
  for (const name of ['aihub-account', 'aihub-accounts']) window.addEventListener(name, () => loadSystem().catch(() => {}));
  async function loadSystem() {
    if (window.__me?.guest) {
      netBox.replaceChildren();
      netBox.__sig = '';
      return;
    }
    const sys = await api('/api/system');
    state.presets = sys.presets || {};
    state.links = Array.isArray(sys.links) ? sys.links : [];
    ui.setValue('host', sys.hostname);
    if ($('host-sub')) $('host-sub').textContent = sys.hostname; // kun i det klassiske udseende
    const num = (n) => String(n).replace('.', ',');
    const meter = (title, value, used) => row({ title, value, bar: ui.bar(used, used >= 92 ? 'crit' : used >= 80 ? 'warn' : '') });
    ui.draw(serverBox, sys.hostname + [sys.cpu_percent, sys.mem_used_gb, sys.disk_free_gb], () => group(`Serveren ${sys.hostname}`, [
      meter('Regnekraft', `${Math.round(sys.cpu_percent)} % i brug`, sys.cpu_percent),
      meter('Hukommelse', `${num(sys.mem_used_gb)} af ${num(sys.mem_total_gb)} GB`, sys.mem_percent),
      meter('Diskplads', `${num(sys.disk_free_gb)} GB fri`, sys.disk_percent),
    ]));
    renderLinks();
  }

  // Brugerens egne forbindelser på Oversigten. Uden valg skjules afsnittet, og kun en lille knap vises.
  function renderLinks() {
    if (window.__me?.guest) {
      netBox.replaceChildren();
      netBox.__sig = '';
      return;
    }
    const list = state.links || [];
    ui.draw(netBox, ['links', list], () => (list.length
      ? group('Forbindelser', [
        ...list.map((item, i) => row({
          dot: item.ok ? 'ok' : 'off',
          title: window.__raa(item.name),
          value: item.ok ? 'Svarer' : 'Svarer ikke',
          run: () => editLink(i),
        })),
        row({ icon: 'plus', title: 'Tilføj', arrow: false, run: () => editLink() }),
      ])
      : el('div', 'u-btns', ui.button('Tilføj', () => editLink(), { cls: 'quiet', icon: 'plus' }))));
  }

  function editLink(index) {
    const existing = index !== undefined ? state.links[index] : null;
    const name = ui.field('Navn', { value: existing?.name || '', placeholder: 'F.eks. Router eller hjemmeside', maxLength: 80 });
    const url = ui.field('Adresse', { type: 'url', inputMode: 'url', value: existing?.url || '', placeholder: 'https://192.168.1.1' }, 'Skal begynde med http:// eller https://.');
    const saveList = async (next) => {
      await api('/api/links', { links: next.map(({ name: n, url: u }) => ({ name: n, url: u })) }, 'PUT');
      await loadSystem();
    };
    const removeBtn = existing ? ui.button('Fjern forbindelse', async () => {
      const yes = await ui.ask({ title: `Fjern ${existing.name}?`, text: 'Forbindelsen fjernes fra Oversigten.', yes: 'Fjern', danger: true });
      if (!yes) return;
      const current = (await api('/api/links')).links || [];
      const next = current.filter((_, i) => i !== index);
      await saveList(next);
      f.close();
    }, { cls: 'danger full' }) : null;
    const f = ui.form({
      title: existing ? 'Ret forbindelse' : 'Tilføj forbindelse',
      fields: [name.box, url.box, removeBtn].filter(Boolean),
      submitText: 'Gem',
      submit: async () => {
        const cleanName = name.value.trim();
        const cleanUrl = url.value.trim();
        if (!cleanName) throw new Error('Skriv et navn.');
        if (!/^https?:\/\/\S+$/i.test(cleanUrl)) throw new Error('Adressen skal begynde med http:// eller https://.');
        const current = (await api('/api/links')).links || [];
        const next = existing
          ? current.map((item, i) => (i === index ? { name: cleanName, url: cleanUrl } : item))
          : [...current, { name: cleanName, url: cleanUrl }];
        await saveList(next);
      },
    });
  }

  async function loadProjects() {
    const data = await api('/api/projects');
    state.projects = data.projects || [];
    $('ql-project').replaceChildren(...(state.projects.length ? state.projects.map((p) => new Option(`[${p.group}] ${p.name}`, p.path)) : [new Option('/home/aihub', '/home/aihub')]));
    renderProjects();
  }

  // --- Mapper ---
  let folderFind = '';
  const folderList = el('div', '');
  $('projects-box').append(ui.search('Søg i mapper', (q) => { folderFind = q; renderProjects(); }), folderList);
  function renderProjects() {
    const all = state.projects.filter((p) => !folderFind || `${p.name} ${p.group} ${p.path}`.toLowerCase().includes(folderFind)).slice(0, 120);
    ui.draw(folderList, ['m', folderFind, all.map((p) => p.path)], () => {
      if (!all.length) return ui.empty('folder', folderFind ? 'Ingen mapper passer på det, du har skrevet.' : 'Her kommer mapperne med dine projekter.');
      const groups = new Map();
      all.forEach((p) => groups.set(p.group, [...(groups.get(p.group) || []), p]));
      return [...groups].map(([name, items]) => group(name, items.map((p) => row({ icon: 'folder', title: window.__raa(p.name), sub: ui.place(p.path), run: () => openFolder(p) }))));
    });
  }
  function openFolder(p) {
    const start = (preset) => async () => { me.close(); await window.__openProj(preset, p.path); };
    const me = ui.sheet({ title: window.__raa(p.name), body: el('div', '',
      group('Åbn i terminal med', [
        ...Object.entries(state.presets).filter(([id]) => id !== 'bash').map(([id, p]) => [id, ui.shortAgent(p.label)]).map(([id, name]) => row({ icon: 'terminal', title: name, run: start(id) })),
        row({ icon: 'terminal', title: 'Kun kommandolinjen', run: start('bash') }),
      ], `${ui.place(p.path)}${p.is_git ? ' · gemmer historik med git' : ''}`)) });
  }

  // --- Terminaler ---
  async function startSession(body) {
    const data = await api('/api/sessions', body);
    await window.__openTerminalSession(data.session.id);
  }
  window.__openProj = (preset, cwd) => startSession({ preset, cwd });
  window.__openTerminalSession = async (sid) => {
    await loadSessions();
    if (state.view !== 'terminal') ui.open('terminal');
    attachSession(sid);
  };

  async function loadSessions() {
    const data = await api('/api/sessions');
    state.sessions = data.sessions || [];
    if ($('nav-sess-count')) $('nav-sess-count').textContent = state.sessions.length;
    ui.draw(termBox, ['t', state.sessions.map((s) => [s.id, s.title, s.cwd])], () => group('Åbne terminaler', [
      ...state.sessions.map((s) => sessionRow(s, () => window.__openTerminalSession(s.id))),
      row({ icon: 'plus', title: 'Start en terminal', arrow: false, run: newTerminal }),
    ]));
    renderTerminalTabs();
  }
  const sessionRow = (s, run, value) => el('div', 'u-pair', row({ color: s.color, title: window.__raa(s.title), sub: ui.place(s.cwd), value, arrow: false, run }), ui.round('Luk terminalen', 'close', () => closeSession(s)));

  async function closeSession(s) {
    if (!await ui.ask({ title: 'Luk terminalen?', text: `Det, der kører i ${s.title}, bliver stoppet.`, yes: 'Luk den', danger: true })) return;
    await api(`/api/sessions/${s.id}`, null, 'DELETE');
    if (state.activeSessionId === s.id) {
      disconnectTerminal();
      state.activeSessionId = null;
    }
    await loadSessions();
    if (state.view === 'terminal' && state.sessions.length && !state.activeSessionId) attachSession(state.sessions[0].id);
  }

  function newTerminal() {
    const names = Object.entries(state.presets).map(([id, p]) => [id, id === 'bash' ? 'Kun kommandolinjen' : ui.shortAgent(p.label)]);
    const preset = ui.select('Program', names.length ? names : [['bash', 'Kun kommandolinjen']]);
    const cwd = ui.select('Mappe', [...$('ql-project').options].map((o) => [o.value, o.textContent.replace(/^\[([^\]]*)\]\s*/, '')]));
    const title = ui.field('Navn (må gerne være tomt)', { placeholder: 'F.eks. Rettelser', autocapitalize: 'sentences' });
    ui.form({ title: 'Ny terminal', submitText: 'Start', fields: [preset.box, cwd.box, title.box], submit: () => startSession({ preset: preset.value, cwd: cwd.value, title: title.value.trim() || null }) });
  }

  function pickTerminal() {
    const size = el('b', '', String(state.fontSize));
    const step = (label, by) => ui.round(label, by > 0 ? 'plus' : 'minus', () => { setFont(by); size.textContent = state.fontSize; });
    const me = ui.sheet({ title: 'Terminaler', body: el('div', '',
      group('', [
        ...state.sessions.map((s) => {
          const r = sessionRow(s, () => { me.close(); attachSession(s.id); }, s.id === state.activeSessionId ? 'Vises nu' : '');
          r.lastChild.addEventListener('click', () => me.close());
          return r;
        }),
        row({ icon: 'plus', title: 'Ny terminal', arrow: false, run: () => { me.close(); newTerminal(); } }),
      ]),
      group('', [el('div', 'u-row', icon('text'), el('span', 'u-lines', el('span', 'u-t', 'Tekstens størrelse')), el('span', 'u-step', step('Mindre tekst', -1), size, step('Større tekst', 1)))])) });
  }
  ui.head('terminal', () => {
    if (!phone.matches) return {};
    const now = state.sessions.find((s) => s.id === state.activeSessionId);
    const pill = ui.work(el('button', 'term-pill', now && el('i', 'u-dot'), el('span', '', now?.title || 'Terminal'), icon('down')), pickTerminal);
    pill.type = 'button';
    if (now) pill.firstChild.style.background = now.color;
    return { title: pill, actions: [ui.round('Ny terminal', 'plus', newTerminal)] };
  });

  function renderTerminalTabs() {
    $('term-tabs').replaceChildren(...state.sessions.map((s) => {
      const b = ui.work(el('button', 'term-tab', el('i', 'u-dot'), el('span', '', window.__raa(s.title))), () => attachSession(s.id));
      b.type = 'button';
      b.setAttribute('aria-pressed', String(s.id === state.activeSessionId));
      b.firstChild.style.background = s.color;
      return el('span', 'term-tab-box', b, ui.round('Luk terminalen', 'close', () => closeSession(s)));
    }));
    const on = Boolean(state.activeSessionId);
    $('term-empty').classList.toggle('hidden', on);
    $('term-stage').classList.toggle('hidden', !on);
    $('term-keys').classList.toggle('hidden', !on);
    ui.paintHead('terminal');
  }

  function disconnectTerminal() {
    clearTimeout(state.termRetry);
    state.termConnect = null;
    if (state.ws) {
      try { state.ws.close(); } catch {}
      state.ws = null;
    }
    if (state.term) {
      try { state.term.dispose(); } catch {}
      state.term = null;
    }
    $('xterm-container').innerHTML = '';
  }

  function fitTerminal() {
    if (!state.term || !state.fitAddon || state.view !== 'terminal') return;
    try {
      state.fitAddon.fit();
      if (state.ws && state.ws.readyState === WebSocket.OPEN) {
        state.ws.send(`\x00RESIZE:${state.term.cols},${state.term.rows}`);
      }
    } catch {}
  }
  // På telefonen kommer tastaturet først, når man trykker i terminalen
  const focusTerminal = () => { if (!phone.matches) state.term?.focus(); };

  function attachSession(sid) {
    if (state.activeSessionId === sid && state.ws && state.ws.readyState === WebSocket.OPEN) {
      fitTerminal();
      focusTerminal();
      return;
    }
    disconnectTerminal();
    state.activeSessionId = sid;
    renderTerminalTabs();

    const term = new window.Terminal({
      fontSize: state.fontSize,
      fontFamily: 'ui-monospace, SFMono-Regular, Menlo, Consolas, monospace',
      cursorBlink: true,
      scrollback: 10000,
      theme: {
        background: '#1f1e1d',
        foreground: '#faf9f5',
        cursor: '#d97757',
      },
    });
    const fitAddon = new window.FitAddon.FitAddon();
    term.loadAddon(fitAddon);
    if (window.WebLinksAddon) {
      term.loadAddon(new window.WebLinksAddon.WebLinksAddon());
    }
    term.open($('xterm-container'));
    state.term = term;
    state.fitAddon = fitAddon;

    const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
    let tries = 0;
    const note = (txt) => term.write(`\r\n\x1b[33m[${txt}]\x1b[0m\r\n`);
    function connect() {
      clearTimeout(state.termRetry);
      const ws = new WebSocket(`${proto}//${location.host}/ws/terminal/${sid}`);
      state.ws = ws;
      ws.onopen = () => {
        if (tries) term.reset();
        tries = 0;
        fitTerminal();
        focusTerminal();
      };
      ws.onmessage = (ev) => term.write(ev.data);
      ws.onclose = async () => {
        if (state.term !== term || state.ws !== ws) return;
        // Er terminalen selv afsluttet, skal der ikke prøves igen.
        const list = await api('/api/sessions').catch(() => null);
        if (state.term !== term || state.ws !== ws) return;
        if (list && !(list.sessions || []).some((s) => s.id === sid)) {
          note('Terminalen er afsluttet');
          return;
        }
        if (!tries) note('Forbindelsen røg. Prøver igen af sig selv …');
        tries += 1;
        state.termRetry = setTimeout(connect, Math.min(1000 * 2 ** (tries - 1), 10000));
      };
    }
    state.termConnect = connect;
    connect();
    term.onData((data) => {
      if (ctrl && data.length === 1) {
        const code = data.toUpperCase().charCodeAt(0);
        if (code >= 64 && code < 96) data = String.fromCharCode(code & 31);
        setCtrl(false);
      }
      sendKeys(data);
    });
  }

  function sendKeys(data) {
    if (state.ws?.readyState === WebSocket.OPEN) state.ws.send(data);
  }
  function setFont(by) {
    state.fontSize = Math.min(24, Math.max(9, state.fontSize + by));
    try { localStorage.setItem('aihub_term_font', state.fontSize); } catch {}
    if (state.term) { state.term.options.fontSize = state.fontSize; fitTerminal(); }
  }

  // Taster, telefonens tastatur ikke har. De tager ikke markøren, så tastaturet bliver, som det er.
  let ctrl = false, ctrlKey;
  function setCtrl(on) {
    ctrl = on;
    ctrlKey.setAttribute('aria-pressed', String(on));
  }
  async function paste() {
    let text = '';
    try { text = await navigator.clipboard.readText(); } catch {
      // Uden lov til udklipsholderen sættes teksten ind i et felt i stedet
      const area = ui.field('Teksten', { tag: 'textarea', rows: 4 });
      ui.form({ title: 'Indsæt tekst', submitText: 'Indsæt', fields: [area.box], submit: () => { state.term?.paste(area.value); } });
      area.focus();
      return;
    }
    if (text) state.term?.paste(text);
  }
  function key(label, run, { name, hold } = {}) {
    const b = el('button', '', label);
    b.type = 'button';
    if (name) b.setAttribute('aria-label', name);
    let wait, again, held = false;
    const stop = () => { clearTimeout(wait); clearInterval(again); };
    b.addEventListener('mousedown', (e) => e.preventDefault());
    b.addEventListener('click', (e) => { if (!held || !e.detail) run(); held = false; }); // slippet efter et langt tryk er ikke ét tryk mere
    if (hold) {
      b.addEventListener('pointerdown', () => { stop(); held = false; wait = setTimeout(() => { held = true; again = setInterval(run, 70); }, 400); });
      for (const ev of ['pointerup', 'pointercancel', 'pointerleave']) b.addEventListener(ev, stop);
      b.addEventListener('contextmenu', (e) => e.preventDefault());
    }
    return b;
  }
  const seq = (label, data, opts) => key(label, () => sendKeys(data), opts);
  ctrlKey = key('Ctrl', () => setCtrl(!ctrl));
  setCtrl(false);
  $('term-keys').append(
    seq('Esc', '\x1b'), seq('Tab', '\t'), ctrlKey,
    seq('↑', '\x1b[A', { name: 'Op', hold: true }), seq('↓', '\x1b[B', { name: 'Ned', hold: true }), seq('←', '\x1b[D', { name: 'Venstre', hold: true }), seq('→', '\x1b[C', { name: 'Højre', hold: true }),
    key('Indsæt', paste), seq('Ctrl C', '\x03', { name: 'Afbryd det, der kører' }), seq('Ctrl D', '\x04', { name: 'Afslut' }), seq('Ryd', '\x0c', { name: 'Ryd skærmen' }),
  );
  $('term-tools').append(ui.round('Mindre tekst', 'minus', () => setFont(-1)), ui.round('Større tekst', 'plus', () => setFont(1)), ui.button('Ny terminal', newTerminal));
  $('term-empty').append(icon('terminal'), el('p', '', 'Der er ingen åbne terminaler. En terminal kører videre, også når du lukker siden.'), ui.button('Start en terminal', newTerminal, { cls: 'lead' }));
  new ResizeObserver(() => { cancelAnimationFrame(state.fitting); state.fitting = requestAnimationFrame(fitTerminal); }).observe($('term-stage'));

  // Er hubben skiftet til en ny version, hentes siden igen, så snart det ikke forstyrrer.
  let pageVersion = '';
  let lastTouch = Date.now();
  for (const ev of ['keydown', 'pointerdown', 'wheel', 'touchmove']) window.addEventListener(ev, () => { lastTouch = Date.now(); }, { passive: true, capture: true });
  const calm = () => (document.hidden || Date.now() - lastTouch > 45000)
    && window.__chatIdle?.() !== false && !document.querySelector('dialog[open], .modal:not(.hidden), .mb-sheet')
    && ![...document.querySelectorAll('textarea, input[type="text"], input[type="password"]')].some((f) => f.offsetParent && f.value.trim() && !f.readOnly)
    && !(state.ws && state.ws.readyState === WebSocket.OPEN && !document.hidden);
  // Kaldes med versionen, hver gang samtalelisten er hentet.
  window.__seenVersion = (version) => {
    if (!version) return;
    ui.setValue('version', version);
    if (!pageVersion) pageVersion = version;
    else if (version !== pageVersion) {
      if (calm()) location.reload();
      else offerReload();
    }
  };
  // Kan siden ikke hentes igen af sig selv lige nu, siges det stille, så man ikke bliver hængende i den gamle.
  function offerReload() {
    if ($('new-version')) return;
    const b = document.createElement('button');
    b.type = 'button';
    b.id = 'new-version';
    b.textContent = 'Ny version klar · Opdatér';
    b.onclick = () => location.reload(); // kladder gemmes, når siden forlades
    document.body.append(b);
  }

  // Tilbage fra dvale eller på nettet igen: forbind med det samme i stedet for at vente på næste forsøg.
  const wakeTerminal = () => {
    if (!document.hidden && state.termConnect && state.ws?.readyState === WebSocket.CLOSED) state.termConnect();
  };
  window.addEventListener('online', wakeTerminal);
  document.addEventListener('visibilitychange', wakeTerminal);

  // --- Til tastatur og skærmlæser ---
  $('skip-link').onclick = (e) => {
    e.preventDefault();
    const field = $('chat-input');
    if (state.view === 'chat' && field.getClientRects().length) return field.focus();
    const page = $(`view-${state.view}`);
    page.tabIndex = -1;
    page.focus({ preventScroll: true });
  };
  // Knapper med kun et tegn i sig læses op som det, der står, når man holder musen over dem
  document.querySelectorAll('button[title]:not([aria-label]), select[title]:not([aria-label]), input[title]:not([aria-label])').forEach((n) => {
    if (n.matches('select, input') || !/\p{L}{2}/u.test(n.textContent)) n.setAttribute('aria-label', n.title);
  });

  // --- Knapper og genveje ---
  document.querySelectorAll('.nav-item').forEach((btn) =>
    btn.addEventListener('click', () => setView(btn.dataset.view))
  );
  function toggleSidebar() {
    const sb = $('sidebar');
    if (phone.matches) sb.classList.toggle('open');
    else {
      const collapsed = sb.classList.toggle('collapsed');
      if (tight) return; // inde i indstillingerne gælder det kun, til man går ud igen
      slim = collapsed;
      try { localStorage.setItem('aihub_sidebar_collapsed', collapsed ? '1' : '0'); } catch {}
    }
  }
  $('open-menu-btn').onclick = toggleSidebar;
  $('close-menu-btn').onclick = () => $('sidebar').classList.remove('open');
  window.addEventListener('keydown', (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'b') {
      e.preventDefault();
      toggleSidebar();
    }
  });

  function loginError(text = '', field = null) {
    $('login-error').textContent = text;
    for (const id of ['login-user', 'login-pass']) $(id).setAttribute('aria-invalid', String(Boolean(text) && (!field || field === $(id))));
    field?.focus();
  }
  // Så velkomsten ikke skal spørge om koden igen. Den kan bruges én gang til at vælge en ny, men ikke læses.
  function changer(old) {
    const forget = setTimeout(() => { old = ''; }, 900000);
    return async (next) => {
      if (!old) throw new Error('Skriv også koden, du har nu.');
      if (next === old) throw new Error('Vælg en anden kode end den, du har nu.');
      await api('/api/auth/password', { current_password: old, new_password: next });
      clearTimeout(forget);
      old = '';
    };
  }
  $('login-form').addEventListener('input', () => loginError());
  $('login-form').onsubmit = async (e) => {
    e.preventDefault();
    const name = $('login-user'), pass = $('login-pass'), go = $('login-form').querySelector('[type="submit"]');
    if (go.disabled) return;
    if (!name.value.trim()) return loginError('Skriv dit brugernavn.', name);
    if (!pass.value) return loginError('Skriv din adgangskode.', pass);
    let wait = 0;
    loginError();
    go.disabled = true;
    go.textContent = 'Logger ind …';
    try {
      await api('/api/auth/login', { username: name.value.trim(), password: pass.value });
      const me = await api('/api/auth/me');
      if (!me.authenticated) throw new Error('Browseren gemte ikke dit login. Tillad cookies for siden, og prøv igen.');
      try { localStorage.setItem('aihub_user', name.value.trim()); } catch {}
      document.activeElement?.blur();
      showApp(me.welcome && me.first_password ? { ...me, change: changer(pass.value) } : me);
      pass.value = '';
    } catch (err) {
      loginError(err.message);
      pass.focus();
      pass.select();
      wait = err.wait;
    } finally {
      go.disabled = false;
      go.textContent = 'Log ind';
      ui.pause(go, wait);
    }
  };

  $('logout-btn').onclick = async () => {
    await window.__husk?.flush().catch(() => {}); // det sidst skrevne når med op
    try { await api('/api/auth/logout', {}); } catch (err) { return ui.toast(`Du er ikke logget ud. ${err.message}`, true); }
    try { localStorage.removeItem('aihub_bakke'); } catch {} // forbruget, som bakken ellers viser, før den har spurgt hubben
    disconnectTerminal();
    fresh();
  };
  $('quick-new-btn').onclick = newTerminal;

  // Boot
  (async () => {
    for (;;) {
      let me;
      try {
        const res = await fetch('/api/auth/me', { signal: AbortSignal.timeout(10000) });
        if (res.status === 401) return showLogin();
        if (res.ok) me = await res.json();
      } catch {}
      if (me?.authenticated === true) return showApp(me);
      if (me?.authenticated === false) return showLogin();
      const msg = $('boot-splash-msg');
      msg.style.cssText = 'animation:none;opacity:1';
      msg.textContent = 'Ingen forbindelse. Prøver igen';
      await new Promise((ok) => setTimeout(ok, 2000));
    }
  })();

  window.__every(() => {
    if (state.user && state.view === 'dashboard' && !document.hidden) { loadSystem(); loadSessions(); }
  }, 15000);
})();
