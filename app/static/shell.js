// Ny opbygning: én sidebjælke, samtalen i midten og alle valg ved skrivefeltet.
// Flytter de eksisterende elementer, så al funktion og alle lyttere bevares.
// "Klassisk" udseende vælges under Indstillinger (localStorage aihub_look).
(() => {
  const $ = (id) => document.getElementById(id);
  const root = document.documentElement;
  let look = 'ny';
  try { look = localStorage.getItem('aihub_look') || 'ny'; } catch {}

  const PATHS = {
    ny: '<path d="M12 5v14M5 12h14"/>',
    soeg: '<circle cx="11" cy="11" r="6.5"/><path d="m20 20-4.2-4.2"/>',
    side: '<rect x="3.5" y="4.5" width="17" height="15" rx="2.5"/><path d="M9.5 4.5v15"/>',
    filter: '<path d="M4 7h16M7 12h10M10 17h4"/>',
    mappe: '<path d="M3.5 7.5a2 2 0 0 1 2-2h4l2 2.5h7a2 2 0 0 1 2 2v7a2 2 0 0 1-2 2h-13a2 2 0 0 1-2-2z"/>',
    mere: '<circle cx="5.5" cy="12" r="1"/><circle cx="12" cy="12" r="1"/><circle cx="18.5" cy="12" r="1"/>',
    mikrofon: '<rect x="9" y="3.5" width="6" height="11" rx="3"/><path d="M5.5 11.5a6.5 6.5 0 0 0 13 0M12 18v2.5"/>',
    panel: '<rect x="3.5" y="4.5" width="17" height="15" rx="2.5"/><path d="M14.5 4.5v15"/>',
    ned: '<path d="M12 5v14M6 13l6 6 6-6"/>',
    dashboard: '<rect x="4" y="4" width="7" height="7" rx="1.5"/><rect x="13" y="4" width="7" height="7" rx="1.5"/><rect x="4" y="13" width="7" height="7" rx="1.5"/><rect x="13" y="13" width="7" height="7" rx="1.5"/>',
    history: '<path d="M4 12a8 8 0 1 0 2.5-5.8L4 8.5"/><path d="M4 4v4.5h4.5M12 8v4.5l3 1.8"/>',
    usage: '<path d="M5 19v-6M12 19V5M19 19v-9"/>',
    skills: '<path d="M12 3.5 14 9l5.5 2-5.5 2-2 5.5L10 13l-5.5-2L10 9z"/>',
    mcp: '<path d="M9 3.5v5M15 3.5v5M6.5 8.5h11v3a5.5 5.5 0 0 1-11 0zM12 17v3.5"/>',
    schedules: '<circle cx="12" cy="12" r="8"/><path d="M12 7.5V12l3 2"/>',
    remote: '<path d="M5 12a10 10 0 0 1 14 0M8 15a6 6 0 0 1 8 0"/><circle cx="12" cy="18.5" r="1"/>',
    accounts: '<circle cx="8" cy="15" r="4"/><path d="m11 12 8-8M16 7l2.5 2.5"/>',
    updates: '<path d="M12 19V6M6.5 11 12 5.5l5.5 5.5"/>',
    settings: '<path d="M4 8h9M17 8h3M4 16h3M11 16h9"/><circle cx="15" cy="8" r="2"/><circle cx="9" cy="16" r="2"/>',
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

  // Menuer lukker ved klik udenfor og med Esc.
  const menus = [];
  function menu(trigger, panel) {
    menus.push({ trigger, panel });
    panel.classList.add('sh-menu', 'hidden');
    trigger.setAttribute('aria-haspopup', 'true');
    trigger.setAttribute('aria-expanded', 'false');
    trigger.addEventListener('click', () => {
      const open = panel.classList.contains('hidden');
      closeMenus();
      panel.classList.toggle('hidden', !open);
      trigger.setAttribute('aria-expanded', String(open));
    });
    panel.addEventListener('click', (e) => { if (e.target.closest('button') && !e.target.closest('[data-bliv]')) closeMenus(); });
  }
  function closeMenus() {
    menus.forEach(({ trigger, panel }) => { panel.classList.add('hidden'); trigger.setAttribute('aria-expanded', 'false'); });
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

    // --- Sidebjælke ---
    const head = sidebar.querySelector('.sidebar-top');
    head.replaceChildren(
      el('span', 'sh-brand', 'AI CLI Hub'),
      iconize($('cmdk-open-btn'), 'soeg', 'Søg i alt (Ctrl+K)'),
      btn('sh-icon', 'Skjul sidebjælke (Ctrl+B)', 'side', toggleSide),
    );
    const closeBtn = document.createElement('button');
    closeBtn.id = 'close-menu-btn'; // beholdt id, brugt af app.js
    closeBtn.hidden = true;
    head.append(closeBtn);

    const tabs = el('div', 'sh-tabs');
    for (const [name, label] of [['chat', 'Chat'], ['terminal', 'Terminal'], ['machines', 'Maskiner']]) {
      const b = nav(name);
      b.replaceChildren(el('span', '', label));
      tabs.append(b);
    }

    const main = el('div', 'sh-main-nav');
    const newBtn = $('chat-new-btn');
    newBtn.className = 'sh-row';
    newBtn.removeAttribute('style');
    newBtn.replaceChildren(svg('ny'), el('span', '', 'Ny opgave'));
    newBtn.addEventListener('click', () => { toChat(); sidebar.classList.remove('open'); });
    main.append(newBtn, navItem('skills', 'Skills'), navItem('mcp', 'Værktøjer'), navItem('schedules', 'Planlagt'));

    const listHead = el('div', 'sh-list-head', el('span', '', 'Projekter'));
    const filterBtn = btn('sh-icon', 'Søg i samtaler', 'filter');
    listHead.append(filterBtn, iconize($('chat-new-proj-btn'), 'ny', 'Nyt projekt'));
    const filterBar = document.querySelector('.chat-filter-bar');
    filterBar.classList.add('hidden');
    const pills = $('chat-prov-pills'); // altid synlig: hvis samtaler listen viser
    $('chat-search-input').placeholder = 'Søg i samtaler';
    const sortBtn = $('chat-autosort-btn');
    sortBtn.className = 'sh-text-btn';
    sortBtn.textContent = 'Hent og sortér samtaler';
    filterBar.append(sortBtn);
    filterBtn.addEventListener('click', () => {
      const hidden = filterBar.classList.toggle('hidden');
      filterBtn.setAttribute('aria-expanded', String(!hidden));
      if (!hidden) return $('chat-search-input').focus();
      // Et skjult filter må ikke blive ved med at skjule samtaler.
      $('chat-search-input').value = '';
      $('chat-search-input').dispatchEvent(new Event('input', { bubbles: true }));
    });

    const account = el('button', 'sh-account');
    account.type = 'button';
    const userName = $('current-user');
    account.append(el('span', 'sh-avatar'), userName, svg('mere'));
    const syncAvatar = () => { account.firstChild.textContent = (userName.textContent.trim()[0] || '?').toUpperCase(); };
    new MutationObserver(syncAvatar).observe(userName, { childList: true, characterData: true, subtree: true });
    syncAvatar();
    const accMenu = el('div', '');
    const logout = $('logout-btn');
    logout.className = 'sh-row';
    accMenu.append(
      navItem('dashboard', 'Oversigt'), navItem('usage', 'Forbrug'), navItem('history', 'Alle samtaler'), navItem('projects', 'Mapper'),
      el('hr', ''), navItem('remote', 'Remote Control'), navItem('accounts', 'Konti og login'), navItem('updates', 'Opdateringer'), navItem('settings', 'Indstillinger'),
      el('hr', ''), logout,
    );
    const foot = sidebar.querySelector('.sidebar-footer');
    foot.replaceChildren(accMenu, account);
    menu(account, accMenu);

    sidebar.querySelector('.nav').replaceChildren(tabs, main, listHead, pills, filterBar, $('chat-thread-list'));
    $('chat-sidebar').remove();

    // --- Samtalens top ---
    const controls = document.querySelector('.chat-controls');
    const title = el('div', 'sh-title', el('strong', ''), el('span', ''));
    const moreBtn = btn('sh-icon', 'Mere', 'mere');
    const moreMenu = el('div', '');
    const asRow = (id, label) => { const b = $(id); b.className = 'sh-row'; b.textContent = label; b.removeAttribute('title'); return b; };
    moreMenu.append(asRow('chat-quota-btn', 'Forbrug lige nu'), asRow('chat-open-term-btn', 'Åbn mappen i terminal'), asRow('chat-export-btn', 'Gem samtalen som fil'));
    const selects = Object.fromEntries(['project-sel', 'provider', 'model', 'effort', 'mode', 'cwd'].map((k) => [k, $(`chat-${k}`)]));
    const surfaceSwitch = $('chat-surface');
    const teamBtn = asRow('chat-team-btn', 'Flere agenter på opgaven');
    const cmpBtn = asRow('chat-compare-btn', 'Sammenlign to agenter');
    const moreWrap = el('div', 'sh-pop', moreBtn, moreMenu);
    controls.replaceChildren(btn('sh-icon sh-open-side', 'Vis sidebjælke', 'side', toggleSide), title, iconize($('chat-git-toggle'), 'panel', 'Filer og ændringer'), moreWrap);
    menu(moreBtn, moreMenu);

    // --- Skrivefelt ---
    const shell = document.querySelector('.composer-shell');
    const row = shell.querySelector('.chat-input-row');
    const input = $('chat-input');
    const phone = matchMedia('(max-width:820px)');
    input.placeholder = phone.matches ? 'Skriv din opgave' : 'Skriv din opgave, eller / for skills';
    window.__agentPlaceholder = input.placeholder;
    const plus = btn('sh-icon', 'Tilføj', 'ny');
    const plusMenu = el('div', '');
    const slash = btn('sh-row', 'Brug en skill', null, () => {
      input.value = `/${input.value}`;
      input.focus();
      input.dispatchEvent(new Event('input', { bubbles: true }));
    });
    const shot = asRow('chat-pc-screen-btn', 'Skærmbillede fra din pc');
    shot.classList.add('hidden');
    plusMenu.append(asRow('chat-upload-btn', 'Vedhæft fil eller billede'), shot, slash, el('hr', ''), teamBtn, cmpBtn);
    const plusWrap = el('div', 'sh-pop', plus, plusMenu);
    menu(plus, plusMenu);

    const labels = { 'project-sel': 'Projekt', provider: 'Agent', model: 'Model', effort: 'Grundighed', mode: 'Tilladelser', cwd: 'Mappe' };
    Object.entries(selects).forEach(([k, s]) => { s.className = `sh-select sh-${k}`; s.setAttribute('aria-label', labels[k]); s.title = labels[k]; });
    [...selects.mode.options].forEach((o) => { o.textContent = { auto: 'Arbejder selv', 'accept-edits': 'Må rette filer', plan: 'Kun plan', manual: 'Spørger først' }[o.value] || o.textContent; });

    $('chat-send-now-btn').textContent = 'Send nu';
    const space = el('span', 'sh-space');
    const chip = btn('sh-chip', 'Vælg', null);
    chip.title = 'Vælg model, projekt og tilladelser';
    const choices = el('div', 'sh-choices');
    const chipWrap = el('div', 'sh-pop sh-chip-wrap', chip, choices);
    menu(chip, choices);
    const tools = el('div', 'sh-tools', plusWrap, chipWrap, space);
    const voice = iconize($('chat-voice-btn'), 'mikrofon', 'Tal i stedet for at skrive');
    window.__voiceIcon = voice.innerHTML;
    tools.append(voice, $('chat-send-now-btn'), $('chat-send-btn'), $('chat-stop-btn'));
    row.querySelectorAll('button').forEach((b) => b.remove());
    shell.append(tools);
    const place = el('div', 'sh-place', svg('mappe'));
    shell.after(place);
    buildComposer({ shell, input, phone, plusWrap, space, chip, choices, place, selects, surfaceSwitch, labels });

    // Forslag på en tom samtale
    const starters = el('div', 'sh-starters');
    for (const [label, text] of [
      ['Tjek systemet', 'Tjek status på dette system og fortæl, hvis noget kræver opmærksomhed.'],
      ['Tjek servere og Docker', 'Se om alle maskiner og containere har det godt.'],
      ['Planlæg noget nyt', '/plan Jeg vil bygge en ny funktion. Lad os lægge en plan først.'],
      ['Find en fejl', '/debug Hjælp mig med at finde årsagen til en fejl.'],
    ]) starters.append(btn('', label, null, () => { window.__useStarter(text); input.dispatchEvent(new Event('input', { bubbles: true })); }));
    place.after(starters);

    // --- Titel følger den åbne samtale ---
    function syncTitle() {
      const st = window.__chatState;
      const chat = st?.activeChat;
      const proj = st?.chatProjects.find((p) => p.id === chat?.project_id);
      const live = st?.chats.find((c) => c.id === chat?.id);
      title.firstChild.textContent = live?.title || chat?.title || 'Ny opgave';
      title.lastChild.textContent = proj ? proj.name : 'Uden projekt';
      title.style.setProperty('--proj-color', proj?.color || '#8d9096');
    }
    const watch = new MutationObserver(syncTitle);
    watch.observe($('chat-thread-list'), { childList: true });
    watch.observe($('chat-messages'), { childList: true });
    syncTitle();

    // Et klik på en samtale åbner chatten, uanset hvilken side man står på.
    $('chat-thread-list').addEventListener('click', (e) => {
      if (e.target.closest('.chat-thread-item, .proj-group-add') && !e.target.closest('.chat-thread-del')) {
        toChat();
        sidebar.classList.remove('open');
      }
    });
    $('topbar-title').before(btn('sh-icon sh-open-side', 'Vis sidebjælke', 'side', toggleSide));
    document.querySelector('.main').addEventListener('click', () => sidebar.classList.remove('open'), true);
  }

  // Skrivefeltet. Er der plads, står alle valg på linjen. Er der ikke, ligger de bag én knap med modellens navn.
  // På telefonen er feltet kun én linje, til man skriver, og det glider væk, mens man læser længere oppe.
  function buildComposer({ shell, input, phone, plusWrap, space, chip, choices, place, selects, surfaceSwitch, labels }) {
    const chatMain = $('chat-main');
    const wrap = document.querySelector('.chat-composer-wrap');
    const box = $('chat-messages');
    const rows = Object.fromEntries(Object.entries(labels).map(([k, label]) => [k, el('label', `sh-choice sh-choice-${k}`, el('span', '', label))]));
    const done = btn('btn btn-primary sh-choices-done', 'Færdig');
    choices.append(...['provider', 'model', 'effort', 'mode', 'project-sel', 'cwd'].map((k) => rows[k]), done);
    surfaceSwitch.setAttribute('data-bliv', ''); // et skift mellem Chat og Agent lukker ikke valgene

    let narrow = null;
    function placeChoices() {
      const next = phone.matches || shell.clientWidth < 720;
      if (next === narrow) return;
      narrow = next;
      closeMenus();
      chatMain.classList.toggle('sh-narrow', narrow);
      if (narrow) {
        choices.prepend(surfaceSwitch);
        Object.entries(rows).forEach(([k, row]) => row.append(selects[k]));
      } else {
        plusWrap.after(surfaceSwitch, selects.mode);
        space.after(selects.provider, selects.model, selects.effort);
        place.append(selects['project-sel'], selects.cwd);
      }
    }

    const short = (s) => (s.selectedOptions[0]?.textContent || '').replace(/^Claude (?=.)/, '').trim();
    function syncChip() {
      const parts = [short(selects.model) || short(selects.provider)];
      if (root.classList.contains('chat-surface')) parts.push('Chat');
      else if (!selects.effort.disabled) parts.push(short(selects.effort));
      chip.firstChild.textContent = parts.filter(Boolean).join(' · ') || 'Vælg';
    }
    const chipWatch = new MutationObserver(syncChip);
    [selects.provider, selects.model, selects.effort].forEach((s) => {
      chipWatch.observe(s, { childList: true });
      s.addEventListener('change', syncChip);
    });
    chipWatch.observe(root, { attributes: true, attributeFilter: ['class'] });

    // Åbent felt: man skriver, der ligger noget i det, eller valgene er fremme.
    let held = false;
    const bars = ['chat-att-bar', 'chat-queue-bar'].map($).filter(Boolean);
    function syncOpen() {
      const open = held || Boolean(input.value) || !choices.classList.contains('hidden')
        || bars.some((b) => !b.classList.contains('hidden') && b.childElementCount) || Boolean($('chat-skill-bar')?.querySelector('.active'));
      wrap.classList.toggle('sh-open', open);
      syncAway();
    }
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
    function fitApp() {
      const vv = window.visualViewport;
      if (!phone.matches || !vv) {
        page.style.removeProperty('--app-h'); page.style.removeProperty('--app-top'); page.classList.remove('kbd');
        return;
      }
      const upright = window.innerHeight >= window.innerWidth;
      const full = window.innerHeight;
      const short = navigator.standalone && upright ? Math.max(0, screen.height - full) : 0;
      const typing = document.activeElement?.matches?.('textarea, input, [contenteditable="true"]');
      const keyboard = !!typing && full - vv.height > 150;
      page.classList.toggle('kbd', keyboard);
      page.style.setProperty('--app-h', `${Math.round(keyboard ? vv.height : full)}px`);
      page.style.setProperty('--app-top', `${Math.round(keyboard ? vv.offsetTop : 0)}px`);
      page.style.setProperty('--short', `${short < 100 ? short : 0}px`);
      if (!keyboard && (window.scrollX || window.scrollY)) window.scrollTo(0, 0);
    }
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
      fetch('/api/display', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(m) }).catch(() => {});
    }, 4000);
    for (const [target, ev] of [[window, 'resize'], [window, 'orientationchange'], [window.visualViewport, 'resize'], [window.visualViewport, 'scroll'], [document, 'focusin'], [document, 'focusout'], [phone, 'change']]) {
      target?.addEventListener(ev, () => requestAnimationFrame(fitApp));
    }
    fitApp();

    const down = btn('sh-icon sh-down', 'Til det nyeste svar', 'ned', () => { box.scrollTop = box.scrollHeight; });
    chatMain.append(down);
    let away = false;
    function syncAway() {
      const left = box.scrollHeight - box.scrollTop - box.clientHeight;
      const next = phone.matches && !wrap.classList.contains('sh-open') && left > (away ? 60 : 160);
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
      atNewest = box.scrollHeight - box.scrollTop - box.clientHeight < 60;
      syncAway();
    }, { passive: true });
    new ResizeObserver(() => {
      size = sizeNow();
      if (atNewest) box.scrollTop = box.scrollHeight;
      syncAway();
    }).observe(box);

    let sizing = 0;
    new ResizeObserver(() => {
      cancelAnimationFrame(sizing);
      sizing = requestAnimationFrame(() => {
        placeChoices();
        const atEnd = box.scrollHeight - box.scrollTop - box.clientHeight < 60;
        chatMain.style.setProperty('--composer-h', `${wrap.offsetHeight}px`);
        if (atEnd) box.scrollTop = box.scrollHeight;
        syncAway();
      });
    }).observe(wrap);
    placeChoices();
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
      b.addEventListener('click', () => { try { localStorage.setItem('aihub_look', id); } catch {} location.reload(); });
      rowEl.append(b);
    }
    panel.append(rowEl);
    box.prepend(panel);
  }

  addLookSetting();
  if (look !== 'klassisk') {
    root.classList.add('shell');
    build();
  }
})();
