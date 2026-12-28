// Ny opbygning: én sidebjælke, samtalen i midten og alle valg ved skrivefeltet.
// Flytter de eksisterende elementer, så al funktion og alle lyttere bevares.
// "Klassisk" udseende vælges under Indstillinger (localStorage aihub_look).
(() => {
  const $ = (id) => document.getElementById(id);
  const root = document.documentElement;
  const calm = matchMedia('(prefers-reduced-motion:reduce)');
  const EASE = 'cubic-bezier(.32,.72,0,1)';
  const KEY = /Mac|iP(hone|ad)/.test(navigator.platform) ? '⌘' : 'Ctrl';
  const store = {
    get: (k) => { try { return localStorage.getItem(k); } catch { return null; } },
    set: (k, v) => { try { localStorage.setItem(k, v); } catch {} },
  };
  const look = store.get('aihub_look') || 'ny';

  const PATHS = {
    ny: '<path d="M12 5v14M5 12h14"/>',
    arkiv: '<path d="M4 5h16v4H4zM5.5 9v10h13V9M10 13h4"/>',
    soeg: '<circle cx="11" cy="11" r="6.5"/><path d="m20 20-4.2-4.2"/>',
    side: '<rect x="3.5" y="4.5" width="17" height="15" rx="2.5"/><path d="M9.5 4.5v15"/>',
    filter: '<path d="M4 7h16M7 12h10M10 17h4"/>',
    chevron: '<path d="m9.5 7 5 5-5 5"/>',
    folder: '<path d="m7 10 5 5 5-5"/>',
    send: '<path d="M12 19V5.5M6 11.2l6-6 6 6"/>',
    stop: '<rect x="7.5" y="7.5" width="9" height="9" rx="1.8" fill="currentColor"/>',
    fortsaet: '<path d="M20 11.5a7.5 7.5 0 0 1-10.8 6.7L4.5 19.5l1.3-4.2A7.5 7.5 0 1 1 20 11.5z"/>',
    plan: '<path d="M9.5 6.5h10M9.5 12h10M9.5 17.5h10M4.5 6.5h.1M4.5 12h.1M4.5 17.5h.1"/>',
    samtale: '<path d="M12 4.5a7.5 7.5 0 1 1-3.7 14L4.5 19.5l1-3.7A7.5 7.5 0 0 1 12 4.5z"/>',
    kode: '<path d="m8.5 8-4 4 4 4M15.5 8l4 4-4 4"/>',
    to: '<rect x="4" y="5" width="6.5" height="14" rx="1.8"/><rect x="13.5" y="5" width="6.5" height="14" rx="1.8"/>',
    terminal: '<path d="m6 8 4 4-4 4M12.5 16.5h6"/>',
    machines: '<rect x="4" y="4.5" width="16" height="6.5" rx="1.8"/><rect x="4" y="13" width="16" height="6.5" rx="1.8"/><path d="M7.5 7.8h.1M7.5 16.3h.1"/>',
    genveje: '<rect x="3.5" y="6.5" width="17" height="11" rx="2.5"/><path d="M7 10h.1M10.3 10h.1M13.7 10h.1M17 10h.1M8.5 14h7"/>',
    naal: '<path d="M9 4h6l-.8 5.500 2.800 3.500H7l2.800-3.500zM12 13v7"/>',
    mappe: '<path d="M3.5 7.5a2 2 0 0 1 2-2h4l2 2.5h7a2 2 0 0 1 2 2v7a2 2 0 0 1-2 2h-13a2 2 0 0 1-2-2z"/>',
    mere: '<circle cx="5.5" cy="12" r="1"/><circle cx="12" cy="12" r="1"/><circle cx="18.5" cy="12" r="1"/>',
    mikrofon: '<rect x="9" y="3.5" width="6" height="11" rx="3"/><path d="M5.5 11.5a6.5 6.5 0 0 0 13 0M12 18v2.5"/>',
    panel: '<rect x="3.5" y="4.5" width="17" height="15" rx="2.5"/><path d="M14.5 4.5v15"/>',
    ned: '<path d="M12 5v14M6 13l6 6 6-6"/>',
    dashboard: '<rect x="4" y="4" width="7" height="7" rx="1.5"/><rect x="13" y="4" width="7" height="7" rx="1.5"/><rect x="4" y="13" width="7" height="7" rx="1.5"/><rect x="13" y="13" width="7" height="7" rx="1.5"/>',
    assistent: '<path d="M12 3.5 19 6.5v5.5c0 4.3-2.9 7.6-7 8.8-4.1-1.2-7-4.5-7-8.8V6.5z"/><path d="m9.2 12.2 2 2 3.8-4.2"/>',
    history: '<path d="M4 12a8 8 0 1 0 2.5-5.8L4 8.5"/><path d="M4 4v4.5h4.5M12 8v4.5l3 1.8"/>',
    usage: '<path d="M5 19v-6M12 19V5M19 19v-9"/>',
    skills: '<path d="M12 3.5 14 9l5.5 2-5.5 2-2 5.5L10 13l-5.5-2L10 9z"/>',
    mcp: '<path d="M9 3.5v5M15 3.5v5M6.5 8.5h11v3a5.5 5.5 0 0 1-11 0zM12 17v3.5"/>',
    schedules: '<circle cx="12" cy="12" r="8"/><path d="M12 7.5V12l3 2"/>',
    remote: '<path d="M5 12a10 10 0 0 1 14 0M8 15a6 6 0 0 1 8 0"/><circle cx="12" cy="18.5" r="1"/>',
    accounts: '<circle cx="8" cy="15" r="4"/><path d="m11 12 8-8M16 7l2.5 2.5"/>',
    updates: '<path d="M12 19V6M6.5 11 12 5.5l5.5 5.5"/>',
    settings: '<path d="M4 8h9M17 8h3M4 16h3M11 16h9"/><circle cx="15" cy="8" r="2"/><circle cx="9" cy="16" r="2"/>',
    exit: '<path d="M9 4.5H5.5A1.5 1.5 0 0 0 4 6v12a1.5 1.5 0 0 0 1.5 1.5H9M16 16l4-4-4-4M20 12H9"/>',
  };
  PATHS.projects = PATHS.mappe;

  function svg(name) {
    const s = document.createElement('span');
    s.className = 'sh-ic';
    s.innerHTML = `<svg aria-hidden="true" viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">${PATHS[name] || ''}</svg>`;
    return s;
  }
  function el(tag, cls, ...kids) {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    n.append(...kids);
    return n;
  }
  function btn(cls, label, icon, onClick) {
    const b = el('button', cls);
    b.type = 'button';
    if (icon) b.append(svg(icon));
    if (cls.includes('sh-icon')) { b.setAttribute('aria-label', label); b.title = label; } else b.append(el('span', '', label));
    if (onClick) b.addEventListener('click', onClick);
    return b;
  }
  function iconize(b, icon, label) {
    b.className = `sh-icon ${b.classList.contains('hidden') ? 'hidden' : ''}`;
    b.replaceChildren(svg(icon));
    b.setAttribute('aria-label', label);
    b.title = label;
    return b;
  }
  const nav = (name) => document.querySelector(`.nav-item[data-view="${name}"]`);
  function navItem(name, label) {
    const b = nav(name);
    const pill = b.querySelector('.pill-warn');
    b.replaceChildren(svg(name), el('span', '', label));
    if (pill) b.append(pill);
    return b;
  }

  const under = (b) => { const r = b.getBoundingClientRect(); return { x: r.left, y: r.bottom + 6, above: r.top - 6 }; };
  const setText = (n, text) => { if (n.textContent !== text) n.textContent = text; };
  const esc = (t) => String(t ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  // Klasserne på siden skrives tit igen uden at være ændret, så der ses kun efter, om Chat og Agent er skiftet
  function onSurface(run) {
    const now = () => root.classList.contains('chat-surface');
    let was = now();
    new MutationObserver(() => { if (now() !== was) { was = now(); run(); } }).observe(root, { attributes: true, attributeFilter: ['class'] });
  }
  function choose(select, value) {
    if (select.value === value) return;
    select.value = value;
    select.dispatchEvent(new Event('change', { bubbles: true }));
  }

  // Menuer lukker ved klik udenfor og med Esc.
  const menus = [];
  function syncWrapMenu() {
    const composerWrap = document.querySelector('.chat-composer-wrap');
    if (!composerWrap) return;
    const open = menus.some(({ panel }) => composerWrap.contains(panel) && !panel.classList.contains('hidden'))
      || Boolean($('slash-menu') && !$('slash-menu').classList.contains('hidden'));
    composerWrap.classList.toggle('has-open-menu', open);
  }
  let hideMorePop = null;
  function menu(trigger, panel) {
    menus.push({ trigger, panel });
    panel.classList.add('sh-menu', 'hidden');
    trigger.setAttribute('aria-haspopup', 'true');
    trigger.setAttribute('aria-expanded', 'false');
    trigger.addEventListener('click', () => {
      const open = panel.classList.contains('hidden');
      closeMenus();
      hideMorePop?.();
      panel.classList.toggle('hidden', !open);
      trigger.setAttribute('aria-expanded', String(open));
      syncWrapMenu();
    });
    // Vejen op gennem siden er fra før klikket. En knap kan være tegnet om undervejs.
    panel.addEventListener('click', (e) => { if (e.target.closest('button') && !e.composedPath().some((n) => n.dataset?.bliv !== undefined)) closeMenus(); });
  }
  function closeMenus() {
    menus.forEach(({ trigger, panel }) => { panel.classList.add('hidden'); trigger.setAttribute('aria-expanded', 'false'); });
    syncWrapMenu();
  }
  document.addEventListener('pointerdown', (e) => {
    if (!menus.some(({ trigger, panel }) => trigger.contains(e.target) || panel.contains(e.target))) closeMenus();
  });
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape') closeMenus(); });

  function build() {
    const sidebar = $('sidebar');
    const chatActive = () => $('view-chat').classList.contains('active');
    const toChat = () => { if (!chatActive()) nav('chat').click(); };
    const toggleSide = () => $('open-menu-btn').click();

    const st = window.__chatState;
    const input = $('chat-input');
    const phone = matchMedia('(max-width:820px)');

    // --- Venstre side ---
    const head = sidebar.querySelector('.sidebar-top');
    const closeBtn = document.createElement('button');
    closeBtn.id = 'close-menu-btn'; // beholdt id, brugt af app.js
    closeBtn.hidden = true;
    head.replaceChildren(el('span', 'sh-brand', 'AI CLI Hub'), btn('sh-icon sh-side-btn', `Skjul eller vis siden (${KEY}+B)`, 'side', toggleSide), closeBtn);

    const row = (b, icon, label, ...rest) => {
      b.className = 'sh-row';
      b.removeAttribute('style');
      b.removeAttribute('title');
      b.replaceChildren(svg(icon), el('span', '', label), ...rest);
      return b;
    };
    const main = el('div', 'sh-main-nav');
    const newBtn = row($('chat-new-btn'), 'ny', 'Ny samtale');
    newBtn.classList.add('sh-new');
    newBtn.addEventListener('click', () => { toChat(); sidebar.classList.remove('open'); });
    // Det, der ikke bruges hver dag, ligger under Mere. Er man inde på en af siderne, bliver den stående, selv om Mere er foldet sammen.
    const folded = el('div', 'sh-more-box', navItem('skills', 'Skills'), navItem('mcp', 'Værktøjer'), navItem('schedules', 'Planlagt'),
      navItem('terminal', 'Terminal'), navItem('machines', 'Maskiner'), navItem('usage', 'Forbrug'), navItem('history', 'Historik'),
      btn('sh-row', 'Importér chats', 'ned', () => window.__importer?.open()),
      btn('sh-row', 'Arkiverede', 'arkiv', () => window.__away.open()));
    const guestRow = () => {
      const b = btn('sh-row sh-guest', 'Gæsteadgang', 'accounts', () => window.__gaest?.());
      return b;
    };
    folded.prepend(guestRow());
    const fold = btn('sh-row sh-more-btn', 'Mere', 'mere', () => {
      if (sidebar.classList.contains('collapsed') && !phone.matches) {
        const next = !folded.classList.contains('pop');
        closeMenus();
        folded.style.top = next ? `${fold.offsetTop}px` : '';
        folded.classList.toggle('pop', next);
        fold.setAttribute('aria-expanded', String(next));
      } else {
        setFold(!folded.classList.contains('open'));
      }
    });
    fold.append(svg('chevron'));
    function closeMorePop() {
      if (!folded.classList.contains('pop')) return;
      folded.classList.remove('pop');
      folded.style.top = '';
      fold.setAttribute('aria-expanded', String(!sidebar.classList.contains('collapsed') && folded.classList.contains('open')));
    }
    hideMorePop = closeMorePop;
    function setFold(open) {
      folded.classList.remove('pop');
      folded.classList.toggle('open', open);
      fold.setAttribute('aria-expanded', String(!sidebar.classList.contains('collapsed') && open));
      store.set('aihub_mere', open ? '1' : '');
    }
    setFold(store.get('aihub_mere') === '1');
    folded.addEventListener('click', (e) => { if (e.target.closest('button')) closeMorePop(); });
    document.addEventListener('pointerdown', (e) => { if (!fold.contains(e.target) && !folded.contains(e.target)) closeMorePop(); });
    document.addEventListener('keydown', (e) => { if (e.key === 'Escape') closeMorePop(); });
    new MutationObserver(() => closeMorePop()).observe(sidebar, { attributes: true, attributeFilter: ['class'] });
    const assistentNav = navItem('assistent', 'Assistent');
    const assistentDot = el('i', 'as-nav-dot ok');
    assistentDot.setAttribute('aria-hidden', 'true');
    assistentNav.append(assistentDot);
    main.append(window.__kind.bar(), newBtn, row($('cmdk-open-btn'), 'soeg', 'Søg', el('kbd', '', `${KEY} K`)), assistentNav, fold, folded);
    // Når siden er en smal stribe, vises navnet ved siden af ikonet (men aldrig inde i åbne menuer)
    const setTip = (e) => {
      const b = e.target.closest?.('.sh-main-nav button, .sh-account');
      if (!b || b.closest('.sh-menu, .sh-more-box.pop')) return;
      b.dataset.tip = b.querySelector('span:not(.sh-ic):not(.sh-avatar)')?.textContent || b.getAttribute('aria-label') || $('current-user')?.textContent?.trim() || '';
    };
    sidebar.addEventListener('pointerover', setTip);
    sidebar.addEventListener('focusin', setTip);

    // Elementer, som de andre filer bruger, men som ikke længere vises
    const old = el('div', 'hidden', nav('chat'), $('chat-prov-pills'), $('chat-search-input'), $('chat-autosort-btn'), $('chat-new-proj-btn'), $('chat-import-btn'));

    const account = el('button', 'sh-account');
    account.type = 'button';
    const userName = $('current-user');
    account.append(el('span', 'sh-avatar'), userName, svg('mere'));
    const syncAvatar = () => { account.firstChild.textContent = (userName.textContent.trim()[0] || '?').toUpperCase(); };
    new MutationObserver(syncAvatar).observe(userName, { childList: true, characterData: true, subtree: true });
    syncAvatar();
    const accMenu = el('div', '');
    const logout = row($('logout-btn'), 'exit', $('logout-btn')?.textContent?.trim() || 'Log ud');
    accMenu.append(
      navItem('settings', 'Indstillinger'), guestRow(), navItem('accounts', 'Konti og login'), navItem('updates', 'Opdateringer'),
      el('hr', ''), navItem('dashboard', 'Oversigt'), navItem('projects', 'Mapper'), navItem('remote', 'Remote Control'), btn('sh-row', 'Genveje', 'genveje', showKeys),
      el('hr', ''), logout,
    );
    const foot = sidebar.querySelector('.sidebar-footer');
    foot.replaceChildren(accMenu, account);
    menu(account, accMenu);

    const listEl = $('chat-thread-list');
    sidebar.querySelector('.nav').replaceChildren(main, listEl, old);
    $('chat-sidebar').remove();
    buildList({ sidebar, listEl, st, toChat });
    buildResize(sidebar, phone);

    // --- Samtalens top ---
    const controls = document.querySelector('.chat-controls');
    const crumb = btn('sh-crumb', '', null, () => window.__pages.moveMenu(under(crumb), st.activeChat));
    crumb.title = 'Flyt til et andet projekt';
    const name = btn('sh-name', '', null, rename);
    name.title = 'Klik for at omdøbe';
    const extBadge = el('a', 'sh-ext-pill');
    extBadge.target = '_blank';
    extBadge.rel = 'noopener';
    extBadge.hidden = true;
    const title = el('div', 'sh-title', crumb, name, extBadge);
    function rename() {
      const c = st.activeChat;
      if (!c) return;
      const field = el('input', 'sh-rename');
      field.value = c.title;
      field.setAttribute('aria-label', 'Samtalens navn');
      name.replaceWith(field);
      field.focus();
      field.select();
      let done = false;
      const end = async (save) => {
        if (done) return;
        done = true;
        const next = field.value.trim();
        field.replaceWith(name);
        if (!save || !next || next === c.title) return;
        name.firstChild.textContent = window.__raa(next);
        try { await window.__pages.retitle(c.id, next); } catch { window.__pages.toast('Navnet kunne ikke gemmes'); }
        paint();
      };
      field.addEventListener('blur', () => end(true));
      field.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' && !e.isComposing) end(true);
        if (e.key === 'Escape') { e.stopPropagation(); end(false); }
      });
    }
    const moreBtn = btn('sh-icon', 'Mere', 'mere');
    const moreMenu = el('div', '');
    const asRow = (id, label) => { const b = $(id); b.className = 'sh-row'; b.textContent = label; b.removeAttribute('title'); return b; };
    const pinRow = btn('sh-row', 'Fastgør', null, () => window.__pages.pin(st.activeChatId, !live()?.pinned));
    const awayRow = btn('sh-row', 'Arkivér', null, () => window.__away.toggle(live() || st.activeChat));
    const origRow = btn('sh-row', 'Åbn original chat', null, () => { const u = (live() || st.activeChat)?.external_url; if (u) window.open(u, '_blank', 'noopener'); });
    const jsonRow = btn('sh-row', 'Hent som JSON', null, () => window.__importer?.exportJson(st.activeChatId));
    moreMenu.append(btn('sh-row', 'Find i samtalen', null, () => window.__find.open()), origRow, pinRow, btn('sh-row', 'Flyt til projekt', null, () => window.__pages.moveMenu(under(moreBtn), st.activeChat)), el('hr', ''),
      asRow('chat-quota-btn', 'Forbrug lige nu'), asRow('chat-open-term-btn', 'Åbn mappen i terminal'), asRow('chat-export-btn', 'Hent samtalen'), jsonRow, btn('sh-row', 'Loft for samtalen', null, () => window.__loft.open(st.activeChatId)),
      el('hr', ''), awayRow, btn('sh-row', 'Slet', null, () => window.__away.remove(live() || st.activeChat)));
    const selects = Object.fromEntries(['project-sel', 'provider', 'model', 'effort', 'ultracode', 'mode', 'cwd'].map((k) => [k, $(`chat-${k}`)]));
    const surfaceSwitch = $('chat-surface');
    const teamBtn = asRow('chat-team-btn', 'Flere agenter på opgaven');
    const allBtn = asRow('chat-raad-btn', 'Spørg alle');
    const moreWrap = el('div', 'sh-pop', moreBtn, moreMenu);
    controls.replaceChildren(btn('sh-icon sh-open-side', 'Vis siden', 'side', toggleSide), title, iconize($('chat-git-toggle'), 'panel', 'Filer og ændringer'), moreWrap);
    menu(moreBtn, moreMenu);

    // --- Skrivefelt ---
    const shell = document.querySelector('.composer-shell');
    const inputRow = shell.querySelector('.chat-input-row');
    input.placeholder = phone.matches ? 'Skriv din opgave' : 'Skriv din opgave, eller / for skills';
    window.__agentPlaceholder = input.placeholder;
    const plus = btn('sh-icon', 'Tilføj', 'ny');
    const plusMenu = el('div', '');
    const write = (text) => {
      input.value = window.__t(text);
      input.focus();
      input.setSelectionRange(input.value.length, input.value.length);
      input.dispatchEvent(new Event('input', { bubbles: true }));
    };
    const slash = btn('sh-row', 'Brug en skill', null, () => write(`/${input.value}`));
    plusMenu.append(asRow('chat-upload-btn', 'Vedhæft fil eller billede'), slash, el('hr', ''), allBtn, teamBtn);
    const plusWrap = el('div', 'sh-pop', plus, plusMenu);
    menu(plus, plusMenu);

    const labels = { provider: 'Agent', model: 'Model', effort: 'Grundighed', ultracode: 'Ultracode', mode: 'Tilladelser', 'project-sel': 'Projekt', cwd: 'Mappe' };
    Object.entries(selects).forEach(([k, s]) => { s.className = `sh-select sh-${k}`; s.setAttribute('aria-label', labels[k]); s.removeAttribute('title'); });
    [...selects.mode.options].forEach((o) => { o.textContent = MODES[o.value]?.[0] || o.textContent; });

    $('chat-send-now-btn').textContent = 'Send nu';
    const space = el('span', 'sh-space');
    const chip = btn('sh-chip', 'Vælg', null);
    chip.title = 'Agent, model og tilladelser';
    chip.append(svg('folder'));
    const choices = el('div', 'sh-choices');
    const chipWrap = el('div', 'sh-pop sh-chip-wrap', chip, choices);
    menu(chip, choices);
    const voice = iconize($('chat-voice-btn'), 'mikrofon', 'Tal i stedet for at skrive');
    $('chat-send-btn').replaceChildren(svg('send'));
    $('chat-stop-btn').replaceChildren(svg('stop'));
    $('chat-stop-btn').title = 'Stop (Esc)';
    for (const [id, label] of [['chat-send-btn', 'Send'], ['chat-stop-btn', 'Stop']]) $(id).setAttribute('aria-label', label);
    // Måleren ved siden af modellen. Den fyldes ud af forbrug.js
    const meter = el('button', 'fb-meter');
    meter.type = 'button';
    const meterMenu = el('div', 'fb-panel');
    const meterWrap = el('div', 'sh-pop fb-wrap', meter, meterMenu);
    menu(meter, meterMenu);
    const tools = el('div', 'sh-tools', plusWrap, space, chipWrap, meterWrap, voice, $('chat-send-now-btn'), $('chat-send-btn'), $('chat-stop-btn'));
    inputRow.querySelectorAll('button').forEach((b) => b.remove());
    shell.append(tools);

    // Projekt og mappe som en stille linje under feltet
    const inProject = btn('sh-where', '', null, () => {
      const all = [...selects['project-sel'].options];
      window.__pages.menu(under(inProject), all.slice(1).concat('-', all[0]).map((o) => (o === '-' ? o : {
        label: o.textContent, on: o.selected, color: st.chatProjects.find((p) => p.id === o.value)?.color || 'var(--faint)', run: () => { choose(selects['project-sel'], o.value); paint(); },
      })), 'Projekt');
    });
    const place = workPlace(shell, selects.cwd, selects.mode, inProject, chip);
    buildComposer({ shell, input, phone, chip, choices, selects, surfaceSwitch, labels, st });

    // Forsiden: hilsen, skrivefelt og få forslag
    const starter = (icon, run, label = '') => btn('', label, icon, run);
    const inChat = () => root.classList.contains('chat-surface');
    const goOn = starter('fortsaet', () => (goOn.dataset.id ? window.__openChat(goOn.dataset.id) : window.__since.open()));
    const starters = el('div', 'sh-starters', goOn,
      starter('plan', () => write(inChat() ? 'Hjælp mig med at lave en plan for ' : '/plan '), 'Lav en plan'),
      starter('kode', () => write('/review Gennemgå de seneste ændringer i projektet'), 'Gennemgå kode'),
      starter('to', () => allBtn.click(), 'Spørg alle'));
    [2, 3].forEach((i) => starters.children[i].classList.add('sh-agent-only'));
    (place.previousElementSibling === shell ? place : shell).after(starters);
    const hello = el('div', 'chat-empty', el('div', 'sh-hello'));
    hello.firstChild.innerHTML = `${$('star-mark').innerHTML}<h2></h2>`;
    hello.querySelector('svg').setAttribute('class', 'sh-star');
    window.__home = (box) => { if (hello.parentNode !== box) box.replaceChildren(hello); paint(); };

    // --- Alt, der følger den åbne samtale. Kaldes, hver gang listen eller samtalen tegnes ---
    const live = () => st.chats.find((c) => c.id === st.activeChatId);
    const chatMainEl = $('chat-main');
    function paint() {
      chatMainEl?.classList.toggle('chat-is-empty', Boolean($('chat-messages')?.querySelector('.chat-empty')));
      const c = live() || st.activeChat;
      const proj = st.chatProjects.find((p) => p.id === c?.project_id);
      setText(name.firstChild, c?.title && c.title !== 'Ny opgave' ? window.__raa(c.title) : 'Ny samtale');
      crumb.hidden = !proj;
      crumb.style.setProperty('--proj-color', proj?.color || 'var(--faint)');
      setText(crumb.firstChild, window.__raa(proj?.name) || '');
      setText(awayRow.firstChild, window.__away?.archived(c) ? 'Hent frem fra arkivet' : 'Arkivér');
      setText(pinRow.firstChild, live()?.pinned ? 'Frigør' : 'Fastgør');
      const extUrl = c?.external_url || '';
      const extLabel = c?.imported_label || '';
      origRow.hidden = !extUrl;
      extBadge.hidden = !extLabel;
      if (extLabel) {
        setText(extBadge, extUrl ? `${extLabel} ↗` : extLabel);
        if (extUrl) extBadge.href = extUrl; else extBadge.removeAttribute('href');
        extBadge.title = extUrl ? 'Åbn den oprindelige chat i et nyt vindue' : `Hentet fra ${extLabel}`;
      }

      const p = selects['project-sel'], where = st.chatProjects.find((x) => x.id === p.value);
      setText(inProject.firstChild, window.__raa(where?.name) || 'Uden projekt');
      inProject.style.setProperty('--proj-color', where?.color || 'var(--faint)');
      place.refresh();

      setText(hello.querySelector('h2'), [greeting(), person($('current-user').textContent)].filter(Boolean).join(', '));
      // Har man lige siddet ved en anden enhed, er det den samtale, man vil videre med.
      // Er flere agenter blevet færdige imens, står det i stedet.
      const news = window.__since?.line();
      const from = window.__husk?.elsewhere();
      const fresh = st.chats.find((x) => st.unreadChatIds.has(x.id) && x.id !== st.activeChatId && !x.running);
      const last = news ? null : from?.chat || fresh || st.chats.find((x) => x.message_count && x.id !== st.activeChatId);
      goOn.hidden = !last && !news;
      goOn.classList.toggle('since-line', Boolean(news || (!from && fresh)));
      goOn.dataset.id = last?.id || '';
      const label = from ? `Fortsæt fra ${from.kind}` : fresh ? window.__since?.word(fresh).replace(/^./, (x) => x.toUpperCase()) : 'Fortsæt';
      setText(goOn.lastChild, news || `${label}: ${window.__raa(last?.title) || ''}`);
      goOn.title = window.__raa(last?.title) || '';
      window.__forbrug?.paint();
    }
    window.__paintShell = paint;
    onSurface(paint);
    new MutationObserver(paint).observe($('chat-messages'), { childList: true });
    paint();
    smooth({ st, phone });
    keys({ st, input, phone });

    $('topbar-title').before(btn('sh-icon sh-open-side', 'Vis siden', 'side', toggleSide));
    document.querySelector('.main').addEventListener('click', () => sidebar.classList.remove('open'), true);
    listEl.dispatchEvent(new Event('tegn'));
  }

  // --- Navne, som de står for brugeren ---
  const MODES = {
    auto: ['Arbejder selv', 'Går i gang uden at spørge'],
    'accept-edits': ['Må rette filer', 'Spørger om resten'],
    plan: ['Kun plan', 'Ændrer ingenting'],
    manual: ['Spørger først', 'Du siger ja til hver ting'],
  };
  // Kun Claude kan spørge, mens den arbejder. De andre får derfor kun lov til at læse
  const provider = $('chat-provider'), models = $('chat-model'), modes = $('chat-mode'); // felterne er ude af siden, mens den bygges
  const modeWords = (v) => (v === 'manual' && /^(codex|agy|ollama)/.test(provider.value) ? ['Læser kun', 'Den kan ikke spørge undervejs'] : MODES[v]);
  window.__modeNote = () => (modes.value === 'manual' && modeWords('manual') !== MODES.manual ? 'Læser kun, for den kan ikke spørge undervejs.' : '');
  const EFFORTS = { low: 'Lav', medium: 'Mellem', high: 'Høj', xhigh: 'Ekstra', max: 'Maks', ultra: 'Ultra', persistent: 'Vedholdende' };
  const agentName = (p) => String(p.chat_name || p.name).replace(/^[^\p{L}]+/u, '').replace(/^Auto.*/, 'Auto').replace(/ \(Konto (\d+)\)/, ' $1');
  // "Smart (vælg bedste):" bliver til navn og forklaring, og "gpt-6-mini" til "GPT-6 Mini"
  function modelName(text = '') {
    const [, name, note = ''] = text.trim().match(/^(.*?)(?:\s*\((.*)\))?:?$/);
    return [name.replace(/^Claude (?=.)/, '').replace(/^gpt-([\d.]+)-?(.*)$/i, (_, v, x) => `GPT-${v}${x ? ` ${x[0].toUpperCase()}${x.slice(1)}` : ''}`), note];
  }
  // Brug de samme valg ved skrivefeltet i begge udseender.
  function workPlace(shell, cwd, mode, project, chip) {
    const folder = (path) => path.split('/').filter(Boolean).at(-1) || path || 'Mappe';
    const pick = (b, sel, title, label) => window.__pages.menu(under(b), [...sel.options].map((o) => ({
      label: label(o.value), on: o.selected, run: () => choose(sel, o.value),
    })), title);
    const dir = btn('sh-where sh-dir', '', 'mappe', () => pick(dir, cwd, 'Mappe, der arbejdes i', folder));
    const permission = (v) => modeWords(v)?.[0] || mode.selectedOptions[0]?.textContent || 'Tilladelser';
    const allowed = btn('sh-where sh-allowed', '', null, () => {
      if (chip) chip.click();
      else pick(allowed, mode, 'Tilladelser', permission);
    });
    const place = el('div', 'sh-place', dir, allowed);
    if (project) place.prepend(project);
    // På telefonen folder feltet sig ud, når noget i det får fokus. Så flytter knappen sig væk under fingeren.
    place.addEventListener('mousedown', (e) => e.preventDefault());
    place.addEventListener('focusin', (e) => e.stopPropagation());
    const phone = matchMedia('(max-width:820px)');
    // Over feltet på telefonen, så send og mikrofon bliver stående.
    const position = () => { if (phone.matches) shell.before(place); else shell.after(place); };
    position();
    phone.addEventListener('change', position);
    place.refresh = () => {
      const chat = root.classList.contains('chat-surface');
      setText(dir.lastChild, window.__raa(folder(cwd.value)));
      dir.title = window.__raa(cwd.value);
      setText(allowed.firstChild, chat ? 'Chat uden adgang til filer' : permission(mode.value));
      allowed.title = chat ? '' : window.__modeNote();
      allowed.disabled = chat && !chip;
      const ask = chip && [...mode.options].find((o) => o.value === 'manual');
      if (ask) setText(ask, permission('manual')); // telefonens ark viser felternes egne navne
    };
    provider.addEventListener('change', () => place.refresh());
    new MutationObserver(() => place.refresh()).observe(models, { childList: true });
    cwd.addEventListener('change', place.refresh);
    mode.addEventListener('change', place.refresh);
    new MutationObserver(place.refresh).observe(cwd, { childList: true });
    if (!chip) {
      onSurface(place.refresh);
      new MutationObserver(place.refresh).observe($('chat-messages'), { childList: true });
    }
    place.refresh();
    return place;
  }
  function greeting() {
    const h = new Date().getHours();
    return h < 5 ? 'God nat' : h < 9 ? 'God morgen' : h < 12 ? 'God formiddag' : h < 18 ? 'God eftermiddag' : h < 23 ? 'God aften' : 'God nat';
  }
  function person(user) {
    const n = user.trim().split(/[\s.@_-]/)[0];
    return /^\p{L}{2,14}$/u.test(n) && !/^(admin|administrator|test|root|user|bruger|hub|claude|guest|gæst)$/i.test(n) ? n[0].toUpperCase() + n.slice(1) : '';
  }

  // --- Rækkefølgen på samtalerne. Computeren og telefonens sidemenu bruger det samme valg. ---
  window.__sort = {
    ways: [['tid', 'Seneste aktive'], ['nyeste', 'Nyeste'], ['projekt', 'Projekt']],
    now() { const v = store.get('aihub_list_by'); return this.ways.some(([id]) => id === v) ? v : 'tid'; },
    label() { return this.ways.find(([id]) => id === this.now())[1]; },
    set(v) { store.set('aihub_list_by', v); dispatchEvent(new Event('aihub-sort')); },
    list(all) { return this.now() === 'nyeste' ? [...all].sort((a, b) => b.created_at - a.created_at) : all; },
  };

  // --- Listen med samtaler ---
  function buildList({ sidebar, listEl, st, toChat }) {
    let by = window.__sort.now();
    addEventListener('aihub-kind', () => { limit = 40; redraw(); });
    addEventListener('aihub-sort', () => { by = window.__sort.now(); redraw(); });
    let limit = 40, dragging = false, waiting = null, shown = '';
    const busy = (c) => Boolean(c.running || st.activeRuns[c.id] || st.streamingChats.has(c.id));
    const fresh = (c) => st.unreadChatIds.has(c.id) && c.id !== st.activeChatId;
    // En ny samtale, der ikke er skrevet i endnu, er bare forsiden
    const blank = (c) => !c.message_count && !c.queued && !busy(c) && (c.title || 'Ny opgave') === 'Ny opgave' && !st.draftsByChat[c.id]?.trim() && !st.attachmentsByChat[c.id]?.length;
    const ICON = Object.fromEntries(['samtale', 'kode', 'mere', 'ny', 'filter', 'chevron'].map((k) => [k, svg(k).outerHTML]));
    const iconBtn = (act, label, icon) => `<button type="button" class="sh-icon" data-do="${act}" aria-label="${label}" title="${label}">${ICON[icon]}</button>`;
    function rowHtml(c) {
      const title = c.title && c.title !== 'Ny opgave' ? window.__raa(c.title) : 'Ny samtale';
      const state = c.ask ? ['ask', 'venter på dit svar'] : busy(c) || c.behind ? ['run', 'arbejder'] : fresh(c) ? ['new', 'nyt svar'] : null;
      const draft = c.id !== st.activeChatId && window.__husk?.draftOf(c);
      return `<div class="chat-thread-item${c.id === st.activeChatId ? ' active' : ''}${state?.[0] === 'new' ? ' unread' : ''}" data-id="${esc(c.id)}" draggable="true">
        <div role="button" tabindex="0" class="sh-link" data-do="open"${c.id === st.activeChatId ? ' aria-current="true"' : ''} title="${esc(title)}"><span class="sh-kind" title="${c.surface === 'chat' ? 'Chat' : 'Code'}">${ICON[c.surface === 'chat' ? 'samtale' : 'kode']}</span><span class="chat-thread-title">${esc(title)}</span>${draft ? `<span class="thread-draft">Kladde: ${esc(window.__raa(draft))}</span>` : ''}${c.ask ? '<span class="sh-ask">Venter på dit svar</span>' : ''}${state ? `<i class="sh-dot sh-dot-${state[0]}"></i><span class="sh-hidden">, ${state[1]}</span>` : ''}</div>${iconBtn('more', 'Mere', 'mere')}</div>`;
    }
    const agent = () => $('chat-prov-pills').querySelector('.active:not([data-prov="all"])')?.textContent || '';
    const headHtml = () => `<div class="sh-sec sh-sec-main"><span>${window.__sort.label()}${agent() ? ` · ${esc(agent())}` : ''}</span>${iconBtn('view', 'Sortér samtaler', 'filter')}</div>`;

    function byTime(list) {
      const day = new Date().setHours(0, 0, 0, 0) / 1000;
      const age = (t) => (t >= day ? 'I dag' : t >= day - 86400 ? 'I går' : t >= day - 6 * 86400 ? 'Sidste 7 dage' : t >= day - 29 * 86400 ? 'Sidste 30 dage' : 'Ældre');
      const when = (c) => (by === 'nyeste' ? c.created_at : c.updated_at);
      let last = list[0] && age(when(list[0]));
      const html = list.slice(0, limit).map((c) => {
        const now = age(when(c)), head = list.length > 12 && now !== last ? `<div class="sh-sec sh-sec-time">${now}</div>` : '';
        last = now;
        return head + rowHtml(c);
      }).join('');
      return html + (list.length > limit ? '<button type="button" class="proj-more-btn" data-do="all">Vis flere</button>' : '');
    }
    function byProject(list) {
      const known = new Set(st.chatProjects.map((p) => p.id));
      const groups = [...st.chatProjects, { id: '', name: 'Uden projekt' }];
      return groups.map((g) => {
        const items = list.filter((c) => (known.has(c.project_id) ? c.project_id : '') === g.id);
        if (!items.length) return '';
        const shut = st.collapsedProjects.has(g.id), all = st.expandedMoreProjects.has(g.id);
        return `<div class="proj-group${shut ? ' collapsed' : ''}" data-proj="${esc(g.id)}" style="--proj-color:${esc(g.color || 'var(--faint)')}">
          <div class="proj-group-head"${g.id ? ' draggable="true"' : ''}><div role="button" tabindex="0" class="sh-link" data-do="fold" aria-expanded="${!shut}"><span>${esc(g.id ? window.__raa(g.name) : g.name)}</span>${shut && items.some(fresh) ? '<i class="sh-dot sh-dot-new"></i>' : ''}</div>${g.id ? iconBtn('add', `Ny samtale i ${esc(g.name)}`, 'ny') : ''}</div>
          ${shut ? '' : `<div class="proj-group-items">${(all ? items : items.slice(0, 5)).map(rowHtml).join('')}${items.length > 5 ? `<button type="button" class="proj-more-btn" data-do="${all ? 'fewer' : 'rest'}">${all ? 'Vis færre' : `Vis ${items.length - 5} mere`}</button>` : ''}</div>`}
        </div>`;
      }).join('');
    }

    function draw(list) {
      window.__paintShell?.();
      window.__kind.seen(st.chats.find((c) => c.id === st.activeChatId));
      window.__kind.paint();
      if (dragging) { waiting = list; return; } // trækkes der i en samtale, må den ikke forsvinde under musen
      const here = list.filter((c) => !blank(c) && window.__kind.fits(c));
      const pinned = here.filter((c) => c.pinned), rest = here.filter((c) => !c.pinned);
      sidebar.classList.toggle('sh-news', list.some((c) => !blank(c) && fresh(c)));
      const html = (pinned.length ? `<div class="sh-sec">Fastgjort</div>${pinned.map(rowHtml).join('')}` : '')
        + headHtml() + ((by === 'projekt' ? byProject(rest) : byTime(window.__sort.list(rest))) || `<p class="sh-none">${here.length ? '' : window.__kind.now() ? `Dine samtaler i ${window.__kind.now() === 'chat' ? 'Chat' : 'Code'} kommer til at stå her.` : 'Dine samtaler kommer til at stå her.'}</p>`);
      // De andre sider lytter efter ændringer i listen, også når den ser ens ud
      if (html === shown) { listEl.append(listEl.lastChild); return; }
      const focus = listEl.contains(document.activeElement) && document.activeElement;
      const at = focus && [focus.closest('[data-id], [data-proj]'), focus.dataset.do];
      listEl.innerHTML = shown = html;
      if (at?.[0]) {
        const { id, proj } = at[0].dataset;
        listEl.querySelector(`${id ? `[data-id="${CSS.escape(id)}"]` : `[data-proj="${CSS.escape(proj)}"]`} [data-do="${at[1]}"]`)?.focus({ preventScroll: true });
      }
    }
    window.__threadList = (_, list) => draw(list);
    const redraw = () => $('chat-search-input').dispatchEvent(new Event('input', { bubbles: true }));
    listEl.addEventListener('tegn', redraw);
    // "I går" og de andre overskrifter flytter sig ved midnat
    window.__every(redraw, 60000);

    function viewMenu(at) {
      const pills = [...$('chat-prov-pills').querySelectorAll('.prov-pill')];
      window.__pages.menu(at, [
        ...window.__sort.ways.map(([id, label]) => ({ label, on: by === id, run: () => window.__sort.set(id) })),
        ...(pills.length > 2 ? ['-', ...pills.map((b) => ({ label: b.dataset.prov === 'all' ? 'Alle agenter' : `Kun ${b.textContent}`, on: b.classList.contains('active'), run: () => { b.click(); redraw(); } }))] : []),
        '-',
        { icon: 'projekt', label: 'Nyt projekt', run: window.__pages.newProject },
        { icon: 'hent', label: 'Hent og sortér samtaler', run: () => $('chat-autosort-btn').click() },
      ], 'Vis samtaler');
    }

    const chatOf = (n) => st.chats.find((c) => c.id === n.closest('[data-id]')?.dataset.id);
    listEl.addEventListener('click', (e) => {
      const b = e.target.closest('[data-do]'), row = e.target.closest('[data-id]');
      const act = b?.dataset.do || (row && 'open'), pid = e.target.closest('[data-proj]')?.dataset.proj;
      if (act === 'open') {
        listEl.querySelectorAll('.chat-thread-item.active').forEach((n) => n.classList.remove('active'));
        row.classList.add('active');
        toChat();
        sidebar.classList.remove('open');
        window.__openChat(row.dataset.id).catch(() => { shown = ''; redraw(); window.__pages.toast('Samtalen kunne ikke åbnes. Prøv igen.'); });
      } else if (act === 'more') window.__pages.chatMenu(under(b), chatOf(b));
      else if (act === 'view') viewMenu(under(b));
      else if (act === 'fold') window.__toggleProjGroup(pid);
      else if (act === 'rest') window.__expandProjMore(pid);
      else if (act === 'fewer') window.__collapseProjMore(pid);
      else if (act === 'add') { toChat(); window.__newChatInProj(pid); } else if (act === 'all') { limit += 60; redraw(); }
    });
    // Navnene er ikke rigtige knapper, for dem kan Firefox ikke trække i
    listEl.addEventListener('keydown', (e) => { if ((e.key === 'Enter' || e.key === ' ') && e.target.matches('.sh-link')) { e.preventDefault(); e.target.click(); } });
    listEl.addEventListener('contextmenu', (e) => {
      const pid = e.target.closest('.proj-group-head')?.parentNode.dataset.proj;
      if (chatOf(e.target)) { e.preventDefault(); window.__pages.chatMenu({ x: e.clientX, y: e.clientY }, chatOf(e.target)); } else if (pid) window.__projCtxMenu(e, pid);
    });

    // --- Træk og slip: en samtale over i et projekt, og projekter i en ny rækkefølge ---
    // Mens en samtale trækkes, ligger alle projekter klar ved siden af listen, også de tomme og de, der ikke kan ses.
    const targets = el('div', 'sh-targets hidden');
    sidebar.append(targets);
    function showTargets(c) {
      const spot = (label, color, drop) => {
        const n = el('div', 'sh-target', el('span', '', label));
        n.style.setProperty('--proj-color', color);
        n.addEventListener('dragover', (e) => { e.preventDefault(); n.classList.add('over'); });
        n.addEventListener('dragleave', () => n.classList.remove('over'));
        n.addEventListener('drop', drop);
        return n;
      };
      targets.replaceChildren(el('div', 'sh-sec', 'Slip samtalen her'),
        spot(c.pinned ? 'Frigør' : 'Fastgør', 'var(--accent)', (e) => { e.preventDefault(); window.__pages.pin(c.id, !c.pinned); }),
        ...[...st.chatProjects, { id: '', name: 'Uden projekt', color: 'var(--faint)' }].filter((p) => p.id !== (c.project_id || '')).map((p) => spot(p.name, p.color, (e) => window.__dropOnProjHead(e, p.id, null))));
      targets.classList.remove('hidden');
    }
    const headOf = (e) => e.target.closest?.('.proj-group-head');
    listEl.addEventListener('dragstart', (e) => {
      const head = headOf(e), c = chatOf(e.target);
      dragging = true;
      if (head) return window.__dragProj(e, head.parentNode.dataset.proj);
      window.__dragChat(e, c.id);
      setTimeout(() => { if (dragging) showTargets(c); }); // ændres siden med det samme, afbryder browseren trækket
    });
    listEl.addEventListener('dragover', (e) => { const n = headOf(e); if (n && dragging) window.__projDragOver(e, n.parentNode.dataset.proj, n); });
    listEl.addEventListener('dragleave', (e) => { const n = headOf(e); if (n && !n.contains(e.relatedTarget)) n.classList.remove('drag-over', 'proj-drop-before'); });
    listEl.addEventListener('drop', (e) => { const n = headOf(e); if (n && dragging) window.__dropOnProjHead(e, n.parentNode.dataset.proj, n); });
    listEl.addEventListener('dragend', () => {
      dragging = false;
      targets.classList.add('hidden');
      window.__dragProjEnd();
      if (waiting) { waiting = null; redraw(); }
    });
  }

  // Bredden på venstre side trækkes med musen eller piletasterne. Trækkes den helt ind, bliver den til striben.
  function buildResize(sidebar, phone) {
    const MIN = 232, MAX = 440, START = 288;
    const edge = el('div', 'sh-edge');
    edge.tabIndex = 0;
    for (const [k, v] of Object.entries({ role: 'separator', 'aria-orientation': 'vertical', 'aria-label': 'Bredde på venstre side', 'aria-valuemin': MIN, 'aria-valuemax': MAX })) edge.setAttribute(k, v);
    let width = START;
    function set(w, save = true) {
      width = Math.round(Math.max(MIN, Math.min(MAX, w)));
      sidebar.style.setProperty('--side-w', `${width}px`);
      edge.setAttribute('aria-valuenow', width);
      if (save) store.set('aihub_side_w', width);
    }
    set(Number(store.get('aihub_side_w')) || START, false);
    const shut = () => sidebar.classList.contains('collapsed');
    edge.addEventListener('pointerdown', (e) => {
      if (phone.matches || e.button) return;
      e.preventDefault();
      edge.setPointerCapture(e.pointerId);
      root.classList.add('sh-sizing');
      const from = sidebar.getBoundingClientRect().width - e.clientX;
      const move = (m) => {
        const w = from + m.clientX;
        if ((w < MIN - 70) !== shut()) $('open-menu-btn').click();
        if (!shut()) set(w);
      };
      const end = () => { root.classList.remove('sh-sizing'); edge.removeEventListener('pointermove', move); };
      edge.addEventListener('pointermove', move);
      edge.addEventListener('lostpointercapture', end, { once: true });
    });
    edge.addEventListener('dblclick', () => { if (!shut()) set(START); });
    edge.addEventListener('keydown', (e) => {
      const step = { ArrowLeft: -16, ArrowRight: 16 }[e.key];
      if (step && !shut()) { e.preventDefault(); set(width + step); }
    });
    sidebar.append(edge);
  }

  // Bløde skift: hver samtale husker, hvor langt man var nået, og skrivefeltet glider mellem forsiden og samtalen.
  function smooth({ st, phone }) {
    const box = $('chat-messages'), wrap = document.querySelector('.chat-composer-wrap');
    const spots = new Map(), open = window.__openChat;
    window.__openChat = async (cid, auto) => {
      const from = st.activeChatId;
      if (from && from !== cid && !phone.matches) {
        if (box.scrollHeight - box.scrollTop - box.clientHeight > 80) spots.set(from, { top: box.scrollTop, n: st.activeChat?.messages?.length });
        else spots.delete(from);
      }
      await open(cid, auto);
      if (phone.matches || from === cid || st.activeChatId !== cid) return;
      const spot = spots.get(cid);
      if (spot && spot.n === st.activeChat.messages.length && !st.activeRuns[cid]) box.scrollTop = spot.top;
      if (from && !calm.matches) box.animate([{ opacity: 0 }, { opacity: 1 }], { duration: 200, easing: 'ease-out' });
    };
    let home = null, top = 0;
    const note = () => { top = wrap.getBoundingClientRect().top; };
    new MutationObserver(() => {
      const now = Boolean(box.querySelector('.chat-empty'));
      const far = top - wrap.getBoundingClientRect().top;
      if (home !== null && now !== home && Math.abs(far) > 20 && !phone.matches && !calm.matches) {
        wrap.animate([{ transform: `translateY(${far}px)` }, { transform: 'none' }], { duration: 320, easing: EASE });
      }
      home = now;
      note();
    }).observe(box, { childList: true });
    const sizes = new ResizeObserver(note);
    sizes.observe(box);
    sizes.observe(wrap);
  }

  // --- Genveje ---
  const COVER = '.modal:not(.hidden), .cmdk-modal:not(.hidden), dialog[open], .find:not(.hidden), .ctx-menu:not(.hidden), .sh-menu:not(.hidden), .slash-menu:not(.hidden), .pg-veil, .vw:not(.hidden), .fd-bar, .husk-scrim, .act-veil, .act-sheet, .vc, .g-over';
  function keys({ st, input, phone }) {
    const inField = (n) => Boolean(n?.closest?.('input, textarea, select, [contenteditable="true"], .xterm'));
    // Lytter først af alle, så et Esc, der lukker en menu, ikke også stopper svaret
    window.addEventListener('keydown', (e) => {
      if (phone.matches || e.isComposing || $('app-shell').classList.contains('hidden')) return;
      const covered = document.querySelector(COVER), chatting = $('view-chat').classList.contains('active');
      const key = e.key.toLowerCase(), cmd = e.ctrlKey || e.metaKey;
      if (cmd && e.shiftKey && key === 'o') { e.preventDefault(); if (!covered) $('chat-new-btn').click(); return; }
      if (covered) { if (key === 'escape') { $('slash-menu').classList.add('hidden'); syncWrapMenu(); } return; }
      if (chatting && cmd && key === 'enter' && e.target === input) { e.preventDefault(); $(st.activeRuns[st.activeChatId] ? 'chat-send-now-btn' : 'chat-send-btn').click(); return; }
      if (key === 'escape' && chatting && !window.__actions?.editing && !window.__dikt?.on && !e.target.closest?.('.sh-rename, .git-drawer, .sp-box, .ag-panel, [role="dialog"]') && !$('chat-stop-btn').classList.contains('hidden')) { e.preventDefault(); $('chat-stop-btn').click(); return; }
      if (chatting && e.altKey && !cmd && !e.shiftKey && e.code === 'KeyK' && window.__kortned?.accept()) { e.preventDefault(); return; }
      if (cmd || e.altKey || inField(e.target)) return;
      if (e.key === '?') { e.preventDefault(); showKeys(); return; }
      // Man kan bare begynde at skrive
      if (chatting && e.key.length === 1 && e.key !== ' ' && !e.target.closest?.('button, a, summary, [role="button"]')) input.focus();
    }, true);
  }
  function showKeys() {
    const d = el('dialog', 'sh-keys');
    const list = el('dl', '');
    for (const [label, ...combo] of [
      ['Søg i alt', KEY, 'K'], ['Agenter i gang', KEY, 'Skift', 'A'], ['Find i samtalen', KEY, 'F'], ['Ny samtale', KEY, 'Skift', 'O'], ['Skjul eller vis siden', KEY, 'B'],
      ['Send', 'Enter'], ['Ny linje', 'Skift', 'Enter'], ['Send med det samme, mens der svares', KEY, 'Enter'], ['Stop svaret', 'Esc'],
      ['Indsæt et billede', KEY, 'V'], ['Brug en skill', '/'], ['Kort samtalen ned, når det foreslås', KEY === '⌘' ? '⌥' : 'Alt', 'K'], ['Vis genveje', '?'],
    ]) list.append(el('dt', '', label), el('dd', '', ...combo.map((k) => el('kbd', '', k))));
    const close = btn('sh-icon', 'Luk', null, () => d.close());
    close.innerHTML = '<svg aria-hidden="true" viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"><path d="m6.5 6.5 11 11M17.5 6.5l-11 11"/></svg>';
    d.setAttribute('aria-label', 'Genveje');
    d.tabIndex = -1;
    d.autofocus = true; // ellers får krydset en ring om sig
    d.append(el('header', '', el('h2', '', 'Genveje'), close), list);
    d.addEventListener('click', (e) => { if (e.target === d) d.close(); });
    d.addEventListener('close', () => d.remove());
    document.body.append(d);
    d.showModal();
  }

  // Skrivefeltet. Alle valg ligger bag én knap med modellens navn: et pænt kort på computeren, almindelige felter på telefonen.
  // På telefonen er feltet kun én linje, til man skriver, og det glider væk, mens man læser længere oppe.
  function buildComposer({ shell, input, phone, chip, choices, selects, surfaceSwitch, labels, st }) {
    const chatMain = $('chat-main');
    const wrap = document.querySelector('.chat-composer-wrap');
    const box = $('chat-messages');
    const pick = el('div', 'sh-pick');
    pick.setAttribute('data-bliv', ''); // valgene bliver stående, til man klikker udenfor
    surfaceSwitch.setAttribute('data-bliv', '');
    const rows = Object.entries(labels).map(([k, label]) => el('label', `sh-choice sh-choice-${k}`, el('span', '', label), selects[k]));
    choices.append(surfaceSwitch, pick, ...rows, btn('btn btn-primary sh-choices-done', 'Færdig'));

    function group(cls, label, select, options) {
      if (options.length < 2) return '';
      const list = el('div', cls);
      list.setAttribute('role', 'radiogroup');
      list.setAttribute('aria-label', label);
      for (const [value, name, note, desc] of options) {
        const b = btn('', name, null, () => { choose(select, value); paintPick(); });
        if (desc) b.append(el('small', 'sh-model-sub', desc));
        if (note) b.title = note;
        b.dataset.v = `${label}:${value}`;
        b.setAttribute('role', 'radio');
        b.setAttribute('aria-checked', String(select.value === value));
        list.append(b);
      }
      return el('section', '', el('h3', '', label), list);
    }
    const values = (s) => [...s.options].map((o) => o.value);
    // "Dine valg" (husk.js): de kombinationer, man bruger mest. Højreklik fastgør eller frigør.
    function favourites() {
      const all = window.__favorites?.list() || [];
      if (!all.length) return '';
      const list = el('div', 'sh-favs', ...all.map((f, i) => {
        const b = btn('', [f.label, f.effortName].filter(Boolean).join(' · '), f.pinned ? 'naal' : null, () => { window.__favorites.use(i); paintPick(); });
        b.title = `${f.agent}. Højreklik for at ${f.pinned ? 'frigøre' : 'fastgøre'}`;
        b.dataset.v = `fav:${f.key}`;
        b.setAttribute('aria-pressed', String(window.__favorites.inUse(f)));
        b.addEventListener('contextmenu', async (e) => { e.preventDefault(); e.stopPropagation(); await window.__favorites.pin(i, !f.pinned); paintPick(); });
        return b;
      }));
      return el('section', '', el('h3', '', 'Dine valg'), list);
    }
    function ultracodeRow() {
      const on = Boolean(selects.ultracode.value);
      const box = window.__ui.toggle(on, 'Ultracode', () => { choose(selects.ultracode, on ? '' : 'large'); paintPick(); });
      box.dataset.v = 'ultracode';
      const row = el('section', '', el('label', 'sh-ultra', el('span', '', el('b', '', 'Ultracode'), el('small', '', 'Claude sætter selv flere agenter i gang')), box));
      if (!on) return row;
      const many = group('sh-seg sh-many', 'Hvor mange agenter', selects.ultracode, st.ultraSizes);
      many.querySelectorAll('button').forEach((b, i) => b.append(el('small', '', st.ultraSizes[i][2])));
      row.append(...many.childNodes, el('p', 'sh-hint', 'Flere agenter bruger mere af kvoten.'));
      return row;
    }
    // Kun de nyeste modeller, til man beder om resten
    let allFor = null, opensDown = false;
    function modelGroup() {
      const agent = selects.provider.value;
      const all = [...selects.model.options].map((o) => {
        const [nm, note] = modelName(o.textContent);
        const desc = window.__modeller?.brief?.(agent, o.value) || note || '';
        return [o.value, nm, note, desc];
      });
      const short = window.__shortModels(agent, all.map((m) => m[0]), selects.model.value), open = allFor === agent;
      const box = group('sh-list', 'Model', selects.model, open ? all : all.filter((m) => short.includes(m[0])));
      if (!box) return box;
      if (short.length !== all.length) {
        const more = btn('sh-more', open ? 'Vis færre modeller' : 'Vis flere modeller', null, () => { allFor = open ? null : agent; paintPick(); });
        more.dataset.v = 'more';
        more.setAttribute('aria-expanded', String(open));
        box.append(more);
      }
      if (window.__modeller) {
        const guide = btn('sh-guide-btn', 'Sammenlign modeller & tokenforbrug', 'usage', () => { closeMenus(); window.__modeller.open(); });
        guide.dataset.v = 'guide';
        box.append(guide);
      }
      return box;
    }
    // Kortet holder sig under toplinjen og inden for vinduet. Er listen for lang til pladsen, ruller den.
    function space() {
      const field = shell.getBoundingClientRect(), button = chip.getBoundingClientRect();
      return { above: button.top - Math.max(44, box.getBoundingClientRect().top) - 16, below: innerHeight - field.bottom - 14 };
    }
    function fit() {
      const models = pick.querySelector('.sh-list'), at = choices.scrollTop, { above, below } = space(), room = Math.max(180, opensDown ? below : above);
      choices.style.removeProperty('--models');
      choices.style.maxHeight = `${room}px`;
      if (models) choices.style.setProperty('--models', `${Math.max(104, room - 2 - choices.scrollHeight + models.clientHeight)}px`);
      choices.scrollTop = at;
    }
    function paintPick() {
      const chat = root.classList.contains('chat-surface'), at = document.activeElement?.dataset?.v, scroll = pick.querySelector('.sh-list')?.scrollTop;
      const agents = st.catalog.providers.filter((p) => !p.hidden).filter((p, _, all) => p.connected || p.id === selects.provider.value || !all.some((x) => x.connected));
      pick.replaceChildren(
        favourites(),
        chat ? el('p', 'sh-hint', 'Almindelig samtale uden adgang til filer og servere') : '',
        group('sh-seg', 'Agent', selects.provider, agents.map((p) => [p.id, agentName(p)])),
        modelGroup(),
        selects.effort.disabled ? '' : group('sh-seg', 'Indsats', selects.effort, values(selects.effort).map((v) => [v, EFFORTS[v] || v])),
        selects.ultracode.disabled ? '' : ultracodeRow(),
        chat ? '' : group('sh-seg', 'Tilladelser', selects.mode, values(selects.mode).map((v) => [v, ...(modeWords(v) || [v])])),
        !chat && window.__modeNote() ? el('p', 'sh-hint', window.__modeNote()) : '',
      );
      if (!phone.matches && !choices.classList.contains('hidden')) fit();
      const models = pick.querySelector('.sh-list');
      if (models) {
        models.scrollTop = scroll || 0;
        const more = () => models.classList.toggle('more', models.scrollHeight - models.clientHeight - models.scrollTop > 4);
        models.addEventListener('scroll', more, { passive: true });
        more();
      }
      if (at) pick.querySelector(`[data-v="${CSS.escape(at)}"]`)?.focus({ preventScroll: true });
    }
    // Kortet åbner den vej, der er plads
    chip.addEventListener('click', () => {
      if (phone.matches || choices.classList.contains('hidden')) return;
      choices.style.cssText = '';
      allFor = null;
      opensDown = false;
      paintPick();
      const { above, below } = space();
      opensDown = choices.scrollHeight > above && below > above;
      choices.classList.toggle('sh-below', opensDown);
      if (opensDown) paintPick();
      pick.querySelector('.sh-list [aria-checked="true"]')?.scrollIntoView({ block: 'nearest' });
    });
    phone.addEventListener('change', () => { choices.style.cssText = ''; closeMenus(); });

    function syncChip() {
      const model = selects.model.selectedOptions[0];
      const parts = [model ? modelName(model.textContent)[0] : ''];
      if (!selects.effort.disabled && selects.effort.value) parts.push(EFFORTS[selects.effort.value] || selects.effort.value);
      if (!selects.ultracode.disabled && selects.ultracode.value) parts.push('Ultracode');
      setText(chip.firstChild, parts.filter(Boolean).join(' · ') || 'Vælg');
      if (!phone.matches && !choices.classList.contains('hidden')) paintPick();
    }
    const chipWatch = new MutationObserver(syncChip);
    [selects.provider, selects.model, selects.effort, selects.ultracode].forEach((s) => {
      chipWatch.observe(s, { childList: true });
      s.addEventListener('change', syncChip);
    });
    onSurface(syncChip);

    // Ældre browsere kan ikke selv lade feltet vokse med teksten
    if (!CSS.supports('field-sizing', 'content')) {
      const grow = () => { if (phone.matches) { input.style.height = ''; return; } input.style.height = 'auto'; input.style.height = `${input.scrollHeight}px`; };
      input.addEventListener('input', grow);
      new MutationObserver(grow).observe(box, { childList: true });
    }

    // Åbent felt: man skriver, der ligger noget i det, eller valgene er fremme.
    let held = false;
    const bars = [$('chat-att-bar'), $('rd-mark')].filter(Boolean);
    function syncOpen() {
      const open = held || Boolean(input.value) || !choices.classList.contains('hidden')
        || bars.some((b) => !b.classList.contains('hidden') && b.childElementCount) || Boolean($('chat-skill-bar')?.querySelector('.active'));
      wrap.classList.toggle('sh-open', open);
      chatMain.classList.toggle('has-sh-open', open);
      syncAway();
    }
    if ($('slash-menu')) new MutationObserver(syncWrapMenu).observe($('slash-menu'), { attributes: true, attributeFilter: ['class'] });
    syncWrapMenu();
    wrap.addEventListener('focusin', () => { held = true; syncOpen(); });
    // Et tryk på en knap i feltet kan flytte fokus et øjeblik. Først når det er helt væk, bliver feltet lille igen.
    wrap.addEventListener('focusout', () => setTimeout(() => {
      if (!wrap.contains(document.activeElement)) { held = false; syncOpen(); }
    }, 200));
    input.addEventListener('input', syncOpen);
    const openWatch = new MutationObserver(syncOpen);
    [...bars, $('chat-skill-bar'), choices].filter(Boolean).forEach((n) => openWatch.observe(n, { childList: true, subtree: true, attributes: true, attributeFilter: ['class'] }));
    openWatch.observe(box, { childList: true }); // en anden samtale kan have en kladde
    chip.addEventListener('click', () => { if (phone.matches) input.blur(); });

    // Appens højde. Åbnet fra hjemmeskærmen starter iPhone med en side, der mangler statuslinjens højde, og alt
    // nedenunder bliver ikke tegnet. Appen må derfor aldrig være højere end den højde, iPhone selv oplyser. Siden er
    // gjort lige så høj som skærmen i shell.css, så iPhone retter højden. Til det sker, bruges det tomme stykke som
    // luft under skrivefeltet (--short). Med tastaturet fremme følges det synlige udsnit.
    const page = document.documentElement;
    // Med tastaturet fremme kan iPhone skubbe hele skærmen. Flyttes appen med, mens det sker, er den altid lidt bagefter,
    // og skrivefeltet ryster. Derfor følges der kun med, mens tastaturet kommer frem. Bagefter bliver skærmen lagt på plads, når den står stille.
    let finger = false, came = 0, moved = -1e4, resting = 0, back = 0;
    const send = (m) => fetch('/api/display', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(m) }).catch(() => {});
    function pushed() {
      const now = performance.now(), vv = window.visualViewport;
      // Efter tastaturet kan iPhone mangle et lille stykke af skærmen, som også kan skubbes
      if (!phone.matches || vv.scale > 1.01 || (!page.classList.contains('kbd') && window.innerHeight - vv.height <= 1) || (!finger && now - came < 800)) return false;
      moved = now;
      rest();
      return true;
    }
    function rest() {
      clearTimeout(resting);
      resting = setTimeout(() => {
        const off = Math.round(window.visualViewport.offsetTop);
        if (finger && performance.now() - moved < 1500) rest(); // et slip kan blive væk, hvis beskeden under fingeren tegnes om
        else if (off && !back) { back = off; page.style.setProperty('--app-top', '0px'); window.scrollTo(0, 0); rest(); } // iPhone er lidt om det
        else {
          if (back && navigator.standalone && !send.done) { send.done = true; send({ pushed: back, left: off }); }
          back = 0;
          fitApp();
        }
      }, 150);
    }
    // Trækkes der i noget, der ikke kan rulle, ville det skubbe skærmen. Det, der ruller, holder selv igen (overscroll-behavior), også i enderne.
    const rolls = (n) => {
      for (; n && n !== document.body; n = n.parentElement) {
        const look = getComputedStyle(n);
        if ((n.scrollHeight > n.clientHeight + 1 && /auto|scroll/.test(look.overflowY)) || (n.scrollWidth > n.clientWidth + 1 && /auto|scroll/.test(look.overflowX))) return true;
      }
      return false;
    };
    let from = null;
    document.addEventListener('touchstart', (e) => { finger = true; from = e.touches.length === 1 ? { x: e.touches[0].clientX, y: e.touches[0].clientY, at: e.timeStamp } : null; }, { passive: true, capture: true });
    const lifted = (e) => { finger = e.touches.length > 0; };
    for (const ev of ['touchend', 'touchcancel']) document.addEventListener(ev, lifted, { passive: true, capture: true });
    function hold(e) {
      if (!from) return;
      const dx = e.touches[0].clientX - from.x, dy = e.touches[0].clientY - from.y;
      if (from.stop === undefined) {
        if (!dx && !dy) return;
        const on = e.target.nodeType === 1 ? e.target : e.target.parentElement;
        // Et tryk med en rystende finger er stadig et tryk. Et langt tryk flytter markøren eller markerer tekst.
        from.stop = Math.abs(dy) >= 4 && Math.abs(dy) >= Math.abs(dx) && e.timeStamp - from.at < 350 && !on.closest('button, a, summary, label, select, [role="button"]') && !rolls(on);
      }
      if (from.stop && e.cancelable) e.preventDefault();
    }
    let holding = false;
    function holdStill(on) {
      if (on === holding) return;
      holding = on;
      if (on) document.addEventListener('touchmove', hold, { passive: false }); else document.removeEventListener('touchmove', hold);
    }
    const tallest = {}; // vinduets største højde, stående og liggende
    function fitApp() {
      const vv = window.visualViewport;
      if (!phone.matches || !vv) {
        holdStill(false);
        page.style.removeProperty('--app-h'); page.style.removeProperty('--app-top'); page.classList.remove('kbd');
        return;
      }
      const upright = window.innerHeight >= window.innerWidth;
      const full = window.innerHeight;
      const short = navigator.standalone && upright ? Math.max(0, screen.height - full) : 0;
      const typing = document.activeElement?.matches?.('textarea, input, [contenteditable="true"]');
      // Android gør også selve vinduet lavere, og liggende fylder tastaturet mindre. Derfor måles der mod den største højde.
      const way = upright ? 'up' : 'side';
      tallest[way] = Math.max(tallest[way] || 0, full);
      const keyboard = !!typing && tallest[way] - vv.height > Math.min(150, tallest[way] * 0.3);
      if (keyboard && !page.classList.contains('kbd')) came = performance.now();
      page.classList.toggle('kbd', keyboard);
      holdStill(full - vv.height > 1 && vv.scale <= 1.01);
      page.style.setProperty('--app-h', `${Math.round(keyboard ? vv.height : full)}px`);
      page.style.setProperty('--app-top', `${Math.round(keyboard ? vv.offsetTop : 0)}px`);
      page.style.setProperty('--short', `${short < 100 ? short : 0}px`);
      if (!keyboard && (window.scrollX || window.scrollY || (vv.scale <= 1.01 && vv.offsetTop >= 1))) window.scrollTo(0, 0);
      watch(keyboard);
    }
    // iPhone siger det ikke altid, når skærmen er tilbage på plads. Så stod appen for langt nede med et tomt stykke foroven.
    let watching = 0;
    function watch(on) {
      clearTimeout(watching);
      if (on) watching = setTimeout(() => {
        const wrong = Math.abs(window.visualViewport.offsetTop - parseFloat(page.style.getPropertyValue('--app-top') || 0)) >= 1;
        if (wrong && !finger && performance.now() - moved > 900) fitApp(); else watch(true);
      }, 1000);
    }
    // Ældre iPhones kender ikke overflow:clip. Dér lægges det, der ikke må rulle, på plads igen.
    document.addEventListener('scroll', (e) => { if (e.target.matches?.('.main, .view-chat, .chat-layout, .app-shell, body') && e.target.scrollTop) e.target.scrollTop = 0; }, { passive: true, capture: true });
    // iPhone retter højden lidt efter åbningen og siger det ikke altid
    const fitSoon = () => { for (const ms of [0, 300, 800, 1500, 3000]) setTimeout(fitApp, ms); };
    window.addEventListener('pageshow', fitSoon);
    document.addEventListener('visibilitychange', () => { if (!document.hidden) fitSoon(); });
    fitSoon();
    // Målene sendes til hubben, så en forkert højde på en rigtig telefon kan ses og rettes
    if (navigator.standalone) setTimeout(() => {
      const probe = document.createElement('div'); probe.style.cssText = 'position:absolute;visibility:hidden;width:0'; document.body.append(probe);
      const px = (h) => { probe.style.height = h; return Math.round(probe.getBoundingClientRect().height); };
      const r = (el) => Math.round(el?.getBoundingClientRect().bottom || 0);
      const m = { inner: innerHeight, screen: screen.height, width: innerWidth, visible: Math.round(visualViewport?.height || 0), vh: px('100vh'), dvh: px('100dvh'), lvh: px('100lvh'),
        top: px('env(safe-area-inset-top)'), bottom: px('env(safe-area-inset-bottom)'), page: page.clientHeight, app: r(document.querySelector('.app-shell')), field: r(document.querySelector('.composer-shell')) };
      probe.remove();
      send(m);
    }, 4000);
    window.visualViewport?.addEventListener('scroll', () => { if (!pushed()) requestAnimationFrame(fitApp); });
    // Mens skærmen skubbes og fjedrer tilbage, melder iPhone også skæve højder. Fulgte appen dem, røg feltet ned bag tastaturet.
    const sized = () => { if (!((finger || performance.now() - moved < 1000) && pushed())) requestAnimationFrame(fitApp); };
    for (const target of [window, window.visualViewport]) target?.addEventListener('resize', sized);
    for (const [target, ev] of [[window, 'orientationchange'], [document, 'focusin'], [document, 'focusout'], [phone, 'change']]) {
      target?.addEventListener(ev, () => requestAnimationFrame(fitApp));
    }
    fitApp();

    const down = btn('sh-icon sh-down', 'Til det nyeste svar', 'ned', () => { box.scrollTop = box.scrollHeight; });
    chatMain.append(down);
    let away = false;
    function syncAway() {
      const left = box.scrollHeight - box.scrollTop - box.clientHeight;
      const next = !(phone.matches && wrap.classList.contains('sh-open')) && left > (away ? 60 : 160);
      if (next === away) return;
      away = next;
      chatMain.classList.toggle('sh-away', away);
    }
    // Står man ved det nyeste, bliver man der, også når telefonen vendes. Browseren flytter selv lidt på teksten,
    // når størrelsen skifter. Det er ikke en, der ruller.
    let atNewest = true;
    let size = '';
    const sizeNow = () => `${box.clientWidth}x${box.clientHeight}`;
    box.addEventListener('scroll', () => {
      if (sizeNow() !== size) return;
      atNewest = window.__story.sticks() && box.scrollHeight - box.scrollTop - box.clientHeight < 60;
      syncAway();
    }, { passive: true });
    new ResizeObserver(() => {
      size = sizeNow();
      if (atNewest && window.__story.still()) box.scrollTop = box.scrollHeight;
      syncAway();
    }).observe(box);

    let sizing = 0;
    new ResizeObserver(() => {
      cancelAnimationFrame(sizing);
      sizing = requestAnimationFrame(() => {
        const atEnd = window.__story.sticks() && window.__story.still() && box.scrollHeight - box.scrollTop - box.clientHeight < 60;
        chatMain.style.setProperty('--composer-h', `${wrap.offsetHeight}px`);
        if (atEnd) box.scrollTop = box.scrollHeight;
        syncAway();
      });
    }).observe(wrap);
    syncChip();
    syncOpen();
  }

  function addLookSetting() {
    const box = $('view-settings');
    if (!box) return;
    const panel = el('div', 'panel', el('div', 'panel-head', el('h2', '', 'Udseende')));
    const rowEl = el('div', 'btn-row');
    for (const [id, label] of [['ny', 'Nyt'], ['klassisk', 'Klassisk']]) {
      const b = el('button', `btn btn-sm ${look === id ? 'btn-primary' : 'btn-ghost'}`, label);
      b.type = 'button';
      b.setAttribute('aria-pressed', String(look === id));
      b.addEventListener('click', () => { store.set('aihub_look', id); location.reload(); });
      rowEl.append(b);
    }
    // Sproget gemmes på hubben, og siden hentes igen på det nye
    const lang = el('div', 'btn-row');
    for (const [id, label] of [['auto', 'Automatisk'], ['da', 'Dansk'], ['en', 'English']]) {
      const b = el('button', 'btn btn-sm', label);
      b.type = 'button';
      b.dataset.sprog = id;
      b.addEventListener('click', () => window.__sprog.set(id).then(show, (err) => window.__ui.toast(err.message, true)));
      lang.append(b);
    }
    const show = () => [...lang.children].forEach((b) => { const on = b.dataset.sprog === window.__sprog?.valg; b.setAttribute('aria-pressed', String(on)); b.classList.toggle('btn-primary', on); b.classList.toggle('btn-ghost', !on); });
    show();
    panel.append(rowEl, el('p', 'muted look-sprog', 'Sprog'), lang);
    box.prepend(panel);
  }

  addLookSetting();
  if (look !== 'klassisk') {
    root.classList.add('shell');
    build();
  } else workPlace(document.querySelector('.composer-shell'), $('chat-cwd'), $('chat-mode'));
})();
