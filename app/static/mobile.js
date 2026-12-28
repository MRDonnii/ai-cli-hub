// Telefonens skal (op til 820 px): ikonrække nederst, forside, ark, svævende kort, sidebjælke og tilbage-stryg.
// Selve funktionerne ligger i chat.js og shell.js. Her flyttes, vises og styres de med fingeren.
(() => {
  const root = document.documentElement;
  if (!root.classList.contains('shell')) return; // klassisk udseende
  const $ = (id) => document.getElementById(id);
  const phone = matchMedia('(max-width:820px)');
  const calm = matchMedia('(prefers-reduced-motion:reduce)');
  const state = window.__chatState;
  const EASE = 'cubic-bezier(.32,.72,0,1)';

  // --- Byggesten ---
  const LINE = {
    menu: '<path d="M4 9h16M4 15h10"/>',
    back: '<path d="m14.500 5.500-6.500 6.500 6.500 6.500"/>',
    down: '<path d="m7 10 5 5 5-5"/>',
    right: '<path d="m9.500 6 6 6-6 6"/>',
    more: '<circle cx="5.500" cy="12" r=".9"/><circle cx="12" cy="12" r=".9"/><circle cx="18.500" cy="12" r=".9"/>',
    close: '<path d="m6.500 6.500 11 11M17.500 6.500l-11 11"/>',
    check: '<path d="m5 12.500 4.500 4.500L19 7.500"/>',
    chat: '<path d="M12 4.500a7.500 7.500 0 1 1-3.700 14L4.500 19.500l1-3.700A7.500 7.500 0 0 1 12 4.500z"/>',
    projects: '<path d="M7 4h10M5.500 7.200h13M5.800 10.500h12.400a1.500 1.500 0 0 1 1.500 1.700l-.9 6a2 2 0 0 1-2 1.800H7.200a2 2 0 0 1-2-1.800l-.9-6a1.500 1.500 0 0 1 1.500-1.700z"/>',
    code: '<path d="m8 7.500-4.500 4.500L8 16.500M16 7.500l4.500 4.500-4.500 4.500M13.500 5.500l-3 13"/>',
    artifacts: '<rect x="4" y="7" width="10.500" height="13" rx="2.200"/><path d="M9 7V6a2 2 0 0 1 2.300-2l6.800.9a2 2 0 0 1 1.700 2.300l-1.300 8.900a2 2 0 0 1-2.300 1.700l-1.700-.2"/>',
    camera: '<path d="M4 9a2 2 0 0 1 2-2h1.800l1.400-2h5.600l1.400 2H18a2 2 0 0 1 2 2v8.500a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2z"/><circle cx="12" cy="13" r="3.300"/>',
    photos: '<rect x="4" y="4" width="16" height="16" rx="3"/><circle cx="14.800" cy="9" r="1.600"/><path d="m4.500 16.500 4.200-4.200a1.500 1.500 0 0 1 2.100 0l6.700 7"/>',
    file: '<path d="M7.500 3.500H14l4.500 4.500v10.500a2 2 0 0 1-2 2h-9a2 2 0 0 1-2-2v-13a2 2 0 0 1 2-2zM13.800 3.800V8h4.400"/>',
    skills: '<path d="M7 3.500h9a2 2 0 0 1 2 2V14M7 3.500a2 2 0 0 0-2 2v11M7 3.500v0M5 16.500h7v2a2 2 0 0 0 4 0V14h4v4.500a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2zM8.500 8h6M8.500 11.500h4"/>',
    mcp: '<rect x="4" y="12.500" width="7.500" height="7.500" rx="1.500"/><rect x="4" y="5" width="7.500" height="7.500" rx="1.500"/><rect x="11.500" y="12.500" width="7.500" height="7.500" rx="1.500"/><rect x="14.500" y="4" width="6" height="6" rx="1.500"/>',
    screen: '<rect x="3.500" y="5" width="17" height="11.500" rx="2"/><path d="M9 20h6M12 16.500V20"/>',
    team: '<circle cx="9" cy="8.500" r="3"/><path d="M3.500 19c.6-3.400 2.700-5 5.500-5s4.900 1.600 5.500 5M15.500 5.800a3 3 0 0 1 0 5.400M17 14.300c1.900.6 3.100 2.200 3.500 4.700"/>',
    all: '<circle cx="6.2" cy="7" r="2.300"/><circle cx="17.8" cy="7" r="2.300"/><circle cx="12" cy="17.500" r="2.300"/><path d="M8.500 7h7M7.400 9l3.400 6.400M16.600 9l-3.400 6.400"/>',
    edit: '<path d="m4.500 19.500 1-4L16 5l3 3L8.500 18.500z"/>',
    archive: '<path d="M4 5h16v4H4zM5.5 9v10h13V9M10 13h4"/>',
    trash: '<path d="M5 7h14M9.500 7V5a1 1 0 0 1 1-1h3a1 1 0 0 1 1 1v2M7 7l.8 11.200a2 2 0 0 0 2 1.800h4.400a2 2 0 0 0 2-1.800L17 7"/>',
    folder: '<path d="M3.500 7.500a2 2 0 0 1 2-2h4l2 2.500h7a2 2 0 0 1 2 2v7a2 2 0 0 1-2 2h-13a2 2 0 0 1-2-2z"/>',
    terminal: '<path d="m6 8 4 4-4 4M12.500 16.500h6"/>',
    save: '<path d="M12 4.500v10M8 11l4 4 4-4M5 19.500h14"/>',
    meter: '<path d="M5 19v-6M12 19V5M19 19v-9"/>',
    machines: '<rect x="4" y="4.500" width="16" height="6.500" rx="1.800"/><rect x="4" y="13" width="16" height="6.500" rx="1.800"/><path d="M7.500 7.800h.1M7.500 16.300h.1"/>',
    search: '<circle cx="11" cy="11" r="6.500"/><path d="m20 20-4.200-4.200"/>',
    plus: '<path d="M12 5.500v13M5.500 12h13"/>',
    copy: '<rect x="8.500" y="8.500" width="11" height="11" rx="2"/><path d="M15.500 8.500v-2a2 2 0 0 0-2-2h-7a2 2 0 0 0-2 2v7a2 2 0 0 0 2 2h2"/>',
    send: '<path d="M12 19V5.500M6 11.200 12 5.200l6 6"/>',
    shield: '<path d="M12 3.800 18.500 6v5.500c0 4-2.600 7-6.500 8.700-3.900-1.700-6.500-4.700-6.500-8.700V6z"/>',
    pin: '<path d="M9 4h6l-.8 5.500 2.800 3.500H7l2.800-3.500zM12 13v7"/>',
    phone: '<rect x="7" y="3.500" width="10" height="17" rx="2.500"/><path d="M11 17.500h2"/>',
    exit: '<path d="M10 4.500H6.500a2 2 0 0 0-2 2v11a2 2 0 0 0 2 2H10M15 8l4 4-4 4M19 12H10"/>',
  };
  // Ikonrækken er fyldt, som i Claudes app, så den valgte er tydelig.
  const SOLID = {
    chat: '<path d="M9.700 3.500a6.700 6.700 0 0 0-5.900 9.900l-.7 2.600a.8.800 0 0 0 1 1l2.500-.7c.5.300 1 .5 1.600.6a7.700 7.700 0 0 1 8.100-7.600A6.700 6.700 0 0 0 9.700 3.500z"/><path d="M16 10.700a5.400 5.400 0 1 0 2.500 10.200l1.800.5a.7.700 0 0 0 .9-.9l-.5-1.800A5.400 5.400 0 0 0 16 10.700z"/>',
    projects: '<path d="M7.600 3.400h8.800a.8.800 0 0 1 0 1.600H7.600a.8.800 0 0 1 0-1.600zM5.900 6.600h12.200a.8.800 0 0 1 0 1.600H5.900a.8.800 0 0 1 0-1.600zM5.500 9.900h13a1.800 1.800 0 0 1 1.800 2.100l-1.100 6.800a2.200 2.200 0 0 1-2.200 1.800H7a2.200 2.200 0 0 1-2.200-1.800L3.700 12a1.800 1.800 0 0 1 1.800-2.100z"/>',
    code: '<path fill-rule="evenodd" d="M7 3.500h10A3.500 3.500 0 0 1 20.500 7v10a3.500 3.500 0 0 1-3.500 3.500H7A3.500 3.500 0 0 1 3.500 17V7A3.500 3.500 0 0 1 7 3.500zm3.300 5.700a.9.900 0 0 0-1.300 0l-2.200 2.200a.9.900 0 0 0 0 1.200L9 14.800a.9.900 0 1 0 1.300-1.200L8.700 12l1.600-1.600a.9.900 0 0 0 0-1.200zm3.400 0a.9.900 0 0 1 1.300 0l2.200 2.200a.9.900 0 0 1 0 1.200L15 14.800a.9.900 0 1 1-1.300-1.200l1.600-1.600-1.600-1.600a.9.900 0 0 1 0-1.200z"/>',
    artifacts: '<path d="M12.200 3.300 18.800 4.300a2.300 2.300 0 0 1 1.900 2.600l-1.200 8.300a2.300 2.300 0 0 1-2.600 1.900l-.7-.1V9.700a3.300 3.300 0 0 0-3.300-3.300H9.300l.3-1.200a2.300 2.300 0 0 1 2.600-1.900z"/><rect x="3.600" y="7.700" width="11.200" height="13" rx="2.300"/>',
  };
  const svg = (name, solid) => {
    const s = document.createElement('span');
    s.className = 'mb-ic';
    s.innerHTML = solid
      ? `<svg aria-hidden="true" viewBox="0 0 24 24" fill="currentColor">${SOLID[name]}</svg>`
      : `<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round">${LINE[name] || ''}</svg>`;
    return s;
  };
  function el(tag, cls = '', ...kids) {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    n.append(...kids.filter((k) => k != null && k !== false));
    return n;
  }
  function button(cls, label, icon, run) {
    const b = el('button', cls, icon && svg(icon));
    b.type = 'button';
    b.setAttribute('aria-label', label);
    if (run) b.addEventListener('click', run);
    return b;
  }
  // Vores eget mærke som i samtalerne, i to lag, der ånder på skift.
  const rays = (from, y) => `<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.700" stroke-linecap="round">${Array.from({ length: 6 }, (_, i) => `<line x1="12" y1="${y}" x2="12" y2="10.400" transform="rotate(${from + i * 60} 12 12)"/>`).join('')}</svg>`;
  const star = () => {
    const s = el('span', 'mb-star');
    s.innerHTML = rays(0, 1.8) + rays(30, 3.4);
    return s;
  };
  const move = (node, frames, ms = 280, easing = EASE) => (calm.matches ? null : node.animate(frames, { duration: ms, easing, fill: 'both' }));
  const after = (anim, then) => { if (!anim) then(); else anim.finished.then(then, () => {}); };
  const get = async (path) => { const r = await fetch(path, { credentials: 'same-origin' }); if (!r.ok) throw new Error(`HTTP ${r.status}`); return r.json(); };
  const nav = (name) => document.querySelector(`.nav-item[data-view="${name}"]`);
  const pickSurface = (name) => document.querySelector(`#chat-surface [data-surface="${name}"]`)?.click();
  function setSelect(id, value) {
    const s = $(id);
    s.value = value;
    s.dispatchEvent(new Event('change', { bubbles: true }));
  }

  // --- Samtalerne ---
  const busy = (c) => Boolean(c.running || state.activeRuns[c.id] || state.streamingChats.has(c.id));
  const fresh = (c) => state.unreadChatIds.has(c.id) && c.id !== state.activeChatId;
  const kindOf = (c) => (c.surface === 'chat' ? 'chat' : 'code');
  const draftOf = (c) => (c.id === state.activeChatId ? '' : window.__husk?.draftOf(c) || '');
  const atWork = (c) => busy(c) || c.behind > 0; // svaret er færdigt, men hjælperne arbejder videre
  const listed = () => state.chats.filter((c) => c.message_count || busy(c) || c.queued || draftOf(c));
  const titleOf = (c) => (c.title && c.title !== 'Ny opgave' ? window.__raa(c.title) : 'Ny samtale');
  function ago(sec) {
    const min = Math.floor((Date.now() / 1000 - sec) / 60);
    if (min < 1) return 'nu';
    if (min < 60) return `${min} min.`;
    const then = new Date(sec * 1000);
    const days = Math.round((new Date().setHours(0, 0, 0, 0) - new Date(then).setHours(0, 0, 0, 0)) / 86400000);
    if (!days) return `${Math.floor(min / 60)} t.`;
    if (days === 1) return 'i går';
    return then.toLocaleDateString('da-DK', days < 7 ? { weekday: 'long' } : { day: 'numeric', month: 'short' });
  }
  const newsOf = (c) => { const w = window.__since?.word(c) || 'nyt svar'; return w[0].toUpperCase() + w.slice(1); };
  const statusOf = (c) => (c.ask ? 'Venter på dit svar' : busy(c) ? 'Svarer' : c.behind ? 'Arbejder i baggrunden' : fresh(c) ? newsOf(c) : draftOf(c) ? `Kladde: ${window.__raa(draftOf(c))}` : ago(c.updated_at));
  const chatItem = (c) => ({ icon: kindOf(c), text: titleOf(c), sub: statusOf(c), dot: fresh(c), live: busy(c) || c.behind > 0, run: () => openChat(c.id) });

  // --- Lag: alt, der kan lukkes med tilbage-stryg. Browserens historik følger antallet af åbne lag. ---
  const overlays = [];
  function overlay(close) {
    const o = { close };
    overlays.push(o);
    settle();
    return () => { const i = overlays.indexOf(o); if (i >= 0) overlays.splice(i, 1); settle(); };
  }
  const loggedIn = () => !$('app-shell').classList.contains('hidden');
  // Et åbent projekt på siden Projekter er også et skridt, man kan gå tilbage fra.
  const inProject = () => (tab === 'projects' && pages.projects.querySelector('.pg-project') ? 1 : 0);
  const depth = () => {
    if (!phone.matches || !loggedIn()) return 0;
    const at = where();
    return overlays.length + inProject() + (at === 'chat' || at === 'view' ? 1 : 0) + (at === 'view' && talking() ? 1 : 0);
  };
  // Skridt fra før en genindlæsning tælles ikke med. Går man tilbage gennem dem, bryder iPhones browser ned ved næste indlæsning.
  const visit = Date.now().toString(36);
  const step = (s) => (s?.visit === visit ? s.mb : 0);
  let goingBack = 0, settling = 0;
  function settle() {
    clearTimeout(settling);
    settling = setTimeout(() => {
      const now = history.state;
      if (goingBack || now?.vw || (now && now.mb === undefined)) return; // en anden del af siden har selv lagt noget i historikken
      const have = step(now), want = depth();
      if (now?.visit !== visit) history.replaceState({ mb: 0, visit }, '');
      for (let i = have + 1; i <= want; i += 1) history.pushState({ mb: i, visit }, '');
      if (want < have) {
        waitBack(have, 1);
        history.go(want - have);
      }
    }, 0);
  }
  // Et skridt tilbage kan være længe om at lande på en travl telefon. Bedes der om det igen imens, går siden for langt
  // tilbage og kan ende uden for hubben. Er der intet sket efter ti forsøg, opgives det, og der prøves forfra.
  function waitBack(from, tries) {
    goingBack = setTimeout(() => {
      if (step(history.state) === from && tries < 10) { waitBack(from, tries + 1); return; }
      goingBack = 0;
      settle();
    }, 900);
  }
  window.addEventListener('popstate', (e) => {
    if (goingBack) { clearTimeout(goingBack); goingBack = 0; settle(); return; }
    if (e.state && e.state.mb === undefined) return;
    for (let n = depth() - step(e.state); n > 0; n -= 1) goBack(Boolean(e.hasUAVisualTransition));
    settle();
  });
  function goBack(instant) {
    const top = overlays[overlays.length - 1];
    if (top) top.close(instant);
    else if (where() === 'view') nav('chat').click();
    else if (where() === 'page') window.__pages?.back?.();
    else leave(instant);
  }
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && phone.matches && overlays.length) goBack(); });

  // --- Skærmene ---
  const TABS = [['chat', 'Chat'], ['projects', 'Projekter'], ['code', 'Code'], ['artifacts', 'Visninger']];
  const main = document.querySelector('.main');
  const chatMain = $('chat-main');
  const view = $('view-chat');
  const box = $('chat-messages');
  const input = $('chat-input');
  const wrap = document.querySelector('.chat-composer-wrap');
  const field = wrap.querySelector('.composer-shell');
  const controls = document.querySelector('.chat-controls');
  const layer = el('div', '');
  layer.id = 'mb-layer';
  document.body.append(layer);

  let tab = 'chat';
  let shown = null; // home, page, chat eller view
  let shownTab = 'chat';
  let warmSide = () => {}; // bygger menuen færdig i ro, så første tryk på menuknappen ikke skal bygge den (sættes ved sidebjælken)
  let pending = null; // samtalen, der hentes, eller beskeden, der er ved at blive sendt fra forsiden
  let leaving = false;
  let lastActive = null;

  const activeRow = () => state.chats.find((c) => c.id === state.activeChatId) || state.activeChat;
  const talking = () => Boolean(state.activeChatId && (state.activeChat?.messages?.length || state.activeRuns[state.activeChatId] || state.activeChat?.queue?.length));
  function where() {
    const open = document.querySelector('.main > .view.active')?.id.slice(5) || 'chat';
    if (open !== 'chat') return 'view';
    if (!leaving && (pending || talking())) return 'chat';
    return tab === 'chat' ? 'home' : 'page';
  }

  // Top
  // Trykkes der igen, mens menuen er åben, lukkes den. Ellers kommer man ikke tilbage til samtalen.
  const menuBtn = button('mb-round', 'Åbn menuen', 'menu', () => (side.open ? closeSide() : openSide()));
  menuBtn.id = 'mb-menu';
  const title = el('button', 'mb-title', el('span', ''), svg('down'));
  title.type = 'button';
  title.title = 'Skift samtale';
  title.addEventListener('click', quickSwitch);
  // Skifteren mellem Chat og Code: øverst på forsiden og siden Code, og som små ikoner i en samtale
  // Slagsen af det, man ser: samtalen, siden Code eller forsiden. Tom, når skærmen ikke hører til en af dem.
  function kindNow() {
    const at = where();
    if (at === 'view') return '';
    if (at === 'chat' && pending?.cid) {
      const c = state.chats.find((x) => x.id === pending.cid);
      return !c ? '' : kindOf(c) === 'chat' ? 'chat' : 'agent'; // en ukendt samtale kendes først, når den er hentet
    }
    if (at === 'page') return tab === 'code' ? 'agent' : '';
    if (at === 'home' && leaving) return 'chat';
    return window.__draftKey() ? window.__kind.surface() : ''; // tom, til den første samtale eller forsiden er klar
  }
  const topKind = () => window.__kind.bar({ all: false, current: kindNow, run: (kind) => pickKind(kind) });
  const kindBar = topKind(), kindMini = topKind();
  kindBar.id = 'mb-kind';
  kindMini.classList.add('kind-mini');
  async function pickKind(kind, inMenu = false) {
    const was = window.__kind.now(), at = kindNow(), talk = where() === 'chat';
    window.__kind.set(kind);
    if (!kind || !at || (talk && kind === at)) return; // kun listerne skifter
    const name = kind === 'chat' ? 'chat' : 'code', id = talk && window.__kind.last(kind);
    if (!id) {
      if (talk) { leaving = false; window.__closeChat(); }
      toTab(name);
    } else if (await openChat(id, inMenu)) { tab = name; sync(); } // tilbage fører til samme slags
    else if (!pending) { window.__kind.set(was); sync(); }
  }
  controls.append(button('mb-round mb-back', 'Tilbage', 'back', () => leave()), title, kindMini, button('mb-round mb-more', 'Mere', 'more', (e) => moreMenu(e.currentTarget)));
  const viewBack = button('mb-round mb-back', 'Tilbage', 'back', () => goBack());
  $('topbar-title').before(viewBack);

  // Forsiden
  const homeStar = star();
  const hello = el('h1', '');
  const homeProj = el('div', 'mb-home-proj');
  const resume = el('button', 'mb-resume');
  resume.type = 'button';
  const home = el('div', '', el('div', 'mb-hello', homeStar, hello, homeProj, resume));
  home.id = 'mb-home';
  const ghost = el('div', 'chat-messages');
  ghost.id = 'mb-wait';
  chatMain.prepend(home);
  box.after(ghost);
  homeStar.addEventListener('click', () => {
    homeStar.firstElementChild.animate?.([{ transform: 'rotate(0) scale(1)' }, { transform: 'rotate(150deg) scale(1.25)', offset: 0.5 }, { transform: 'rotate(300deg) scale(1)' }], { duration: calm.matches ? 0 : 900, easing: 'cubic-bezier(.3,0,.2,1)' });
  });

  // Siderne bag de tre andre ikoner. Indholdet kommer fra pages.js.
  const pageWrap = el('div', '');
  pageWrap.id = 'mb-page';
  const pages = {};
  for (const [name, label] of TABS.slice(1)) {
    pages[name] = el('div', 'mb-page');
    pages[name].dataset.page = name;
    pages[name].setAttribute('aria-label', label);
    pages[name].hidden = true;
    pageWrap.append(pages[name]);
  }
  new MutationObserver(() => { root.toggleAttribute('data-mb-deep', Boolean(inProject())); settle(); }).observe(pages.projects, { childList: true, subtree: true });
  function showPage(name) {
    const at = pages[name];
    at.hidden = false;
    try {
      if (window.__pages?.show) { window.__pages.show(name, at); return; }
    } catch (err) { console.error(err); }
    if (!at.childElementCount) at.append(el('div', 'mb-none', svg(name), el('p', '', 'Her er ikke noget endnu.')));
  }
  function hidePage(name) {
    try { window.__pages?.hide?.(name); } catch (err) { console.error(err); }
    pages[name].hidden = true;
  }

  // Ikonrækken
  const tabs = el('nav', '');
  tabs.id = 'mb-tabs';
  tabs.setAttribute('aria-label', 'Sider');
  const tabRow = el('div', 'mb-tab-row');
  const tabBtns = TABS.map(([name, label]) => {
    const b = el('button', 'mb-tab', svg(name, true));
    b.type = 'button';
    b.dataset.tab = name;
    b.setAttribute('aria-label', label);
    b.addEventListener('click', (e) => { if (!e.detail) tapTab(name); }); // tastatur og oplæsning. Fingeren styres nedenfor.
    return b;
  });
  tabRow.append(...tabBtns);
  tabs.append(tabRow);
  const edge = el('div', '');
  edge.id = 'mb-edge';
  main.append(pageWrap, menuBtn, kindBar, tabs, edge);

  function hour() {
    const h = new Date().getHours();
    return h < 5 || h >= 18 ? 'God aften' : h < 10 ? 'God morgen' : h < 12 ? 'God formiddag' : 'God eftermiddag';
  }
  function person() {
    const n = $('current-user').textContent.trim().split(/[\s.@_-]/)[0];
    return /^\p{L}{2,14}$/u.test(n) && !/^(admin|administrator|test|root|user|bruger|hub|claude|guest|gæst)$/i.test(n) ? n[0].toUpperCase() + n.slice(1) : '';
  }
  const text = (n, s) => { if (n.textContent !== s) n.textContent = s; };

  function paintHome() {
    text(hello, [hour(), person()].filter(Boolean).join(', '));
    const pid = leaving ? '' : $('chat-project-sel').value;
    const proj = state.chatProjects.find((p) => p.id === pid);
    const key = proj ? `${proj.id}${proj.name}${proj.color}` : '';
    if (homeProj.dataset.key !== key) {
      homeProj.dataset.key = key;
      homeProj.replaceChildren();
      if (proj) {
        const off = button('', 'Uden projekt', 'close', () => { setProject(''); });
        homeProj.append(svg('projects'), el('span', '', window.__raa(proj.name)), off);
      }
    }
    // Én rolig linje: det, der er sket siden sidst, det, der svares på nu, et nyt svar, eller det, man sidst var i gang med.
    const all = listed();
    const news = proj ? '' : window.__since?.line();
    resume.classList.toggle('since-line', Boolean(news));
    if (news) {
      resume.hidden = false;
      if (resume.dataset.key === news) return;
      resume.dataset.key = news;
      resume.dataset.id = '';
      resume.classList.remove('from');
      resume.replaceChildren(el('span', 'mb-resume-t', news));
      resume.onclick = () => window.__since.open();
      return;
    }
    // Har man lige siddet ved en anden enhed, er det den samtale, man vil videre med.
    const from = proj ? null : window.__husk?.elsewhere();
    const c = proj ? null : from?.chat || all.find(busy) || all.find(atWork) || all.find(fresh) || all.find((x) => Date.now() / 1000 - x.updated_at < 86400);
    resume.hidden = !c;
    if (!c) return;
    const now = `${c.id}|${c.title}|${statusOf(c)}|${c.doing}|${from?.kind}`;
    if (resume.dataset.key === now) return;
    resume.dataset.key = now;
    resume.classList.toggle('from', Boolean(from));
    resume.dataset.id = c.id;
    if (from) resume.replaceChildren(svg(from.icon), el('span', 'mb-resume-s', `Fortsæt fra ${from.kind}:`), el('span', 'mb-resume-t', titleOf(c)));
    else resume.replaceChildren(atWork(c) ? star() : fresh(c) ? el('i', 'mb-dot') : svg(kindOf(c)), el('span', 'mb-resume-t', titleOf(c)), el('span', 'mb-resume-s', c.ask ? 'venter på dit svar' : busy(c) ? 'svarer nu' : c.behind ? 'arbejder i baggrunden' : fresh(c) ? newsOf(c).toLowerCase() : ago(c.updated_at)));
    resume.onclick = () => openChat(c.id);
  }

  function paintTabs() {
    kindBar.hidden = tab === 'projects' || tab === 'artifacts';
    window.__kind.paint();
    const all = listed();
    for (const b of tabBtns) {
      const name = b.dataset.tab;
      const on = name === tab;
      b.classList.toggle('on', on);
      if (on) b.setAttribute('aria-current', 'page'); else b.removeAttribute('aria-current');
      b.classList.toggle('new', (name === 'chat' || name === 'code') && all.some((c) => kindOf(c) === name && (fresh(c) || atWork(c))));
    }
  }

  function paintTop() {
    if (!phone.matches) return;
    const c = pending ? state.chats.find((x) => x.id === pending.cid) : activeRow() || state.activeChat;
    text(title.firstChild, pending?.start || (pending?.cid && !c) ? '' : c && !pending?.send ? titleOf(c) : 'Ny samtale');
    title.classList.toggle('new', listed().some((x) => window.__kind.fits(x) && x.id !== state.activeChatId && x.id !== pending?.cid && (fresh(x) || atWork(x))));
    const at = where();
    const ask = at === 'chat' || innerWidth < 390 ? 'Skriv en besked' /* den lange er der ikke plads til på en smal telefon */ : 'Spørg om hvad som helst';
    if (at !== 'view' && input.placeholder !== ask) input.placeholder = ask;
  }

  let queued = 0;
  const syncSoon = () => { if (!queued) queued = requestAnimationFrame(() => { queued = 0; sync(); }); };
  function sync() {
    if (!phone.matches || !loggedIn()) {
      if (shown) {
        closeAll(true);
        if (shownTab !== 'chat') hidePage(shownTab);
        delete root.dataset.mb;
        shown = null; shownTab = tab = 'chat'; pending = null;
        input.placeholder = root.classList.contains('chat-surface') ? 'Skriv en besked' : window.__agentPlaceholder;
      }
      settle();
      return;
    }
    if (pending && !pending.cid && talking()) pending = null;
    if (state.activeChatId !== lastActive) {
      lastActive = state.activeChatId;
      if (lastActive && !talking() && !pending) tab = 'chat'; // en ny, tom samtale er forsiden
    }
    const next = where(), kind = kindNow();
    if (kind) window.__kind.follow(kind);
    paintGhost();
    if (next !== shown || tab !== shownTab) go2(next);
    paintHome();
    paintTabs();
    paintTop();
    settle();
    warmSide();
  }

  // --- Overgange ---
  let running = [];
  function stopMoves() { running.forEach((a) => a?.cancel()); running = []; delete root.dataset.mbMove; }
  function play(kind, list, then) {
    stopMoves();
    root.dataset.mbMove = kind;
    running = list.map(([node, frames, ms]) => move(node, frames, ms)).filter(Boolean);
    const mine = running;
    const end = () => { if (mine !== running) return; stopMoves(); then?.(); };
    if (!mine.length) end(); else mine[0].finished.then(end, () => {});
  }
  const RIGHT = [{ transform: 'translateX(100%)' }, { transform: 'none' }];
  const UNDER = [{ transform: 'none', opacity: 1 }, { transform: 'translateX(-24%)', opacity: 0.35 }];
  const turn = (frames) => [...frames].reverse();

  function go2(next) {
    if (leaving) { leaving = false; window.__closeChat(); } // skiftet afbryder turen ud af samtalen, så den ryddes nu
    const from = shown, fromTab = shownTab;
    shown = next; shownTab = tab;
    if (fromTab !== tab) { if (fromTab !== 'chat') hidePage(fromTab); if (tab !== 'chat') showPage(tab); }
    root.dataset.mb = next;
    if (!from || side.p > 0 || document.hidden) return stopMoves();
    if (next === 'chat' && from === 'home') {
      if (pending?.send || !pending) { // en besked sendt fra forsiden stiger op fra feltet
        play('send', [
          [box, [{ transform: 'translateY(90px)', opacity: 0 }, { transform: 'none', opacity: 1 }], 340],
          [ghost, [{ transform: 'translateY(90px)', opacity: 0 }, { transform: 'none', opacity: 1 }], 340],
          [controls, [{ opacity: 0 }, { opacity: 1 }]], [home, [{ opacity: 1, transform: 'none' }, { opacity: 0, transform: 'translateY(-40px) scale(.98)' }], 220],
        ]);
      } else play('push', [[box, RIGHT, 320], [ghost, RIGHT, 320], [controls, RIGHT, 320], [home, UNDER, 320]]);
    } else if (next === 'chat' && from === 'page') play('over', [[view, RIGHT, 320], [pageWrap, UNDER, 320]]);
    else if (next === 'home' && from === 'chat') play('fade', [[home, [{ opacity: 0 }, { opacity: 1 }], 220]]);
    else if (next === 'page' || from === 'page') {
      const way = Math.sign(TABS.findIndex((t) => t[0] === tab) - TABS.findIndex((t) => t[0] === fromTab)) || 1;
      const soft = [{ transform: `translateX(${way * 28}px)`, opacity: 0 }, { transform: 'none', opacity: 1 }];
      play('tab', next === 'page' ? [[pages[tab], soft, 220]] : [[home, soft, 220]]);
    } else stopMoves();
  }

  // Ud af samtalen: den glider væk til højre, og først bagefter ryddes den.
  function leave(instant) {
    if (leaving || where() !== 'chat') return;
    const done = () => { leaving = false; window.__closeChat(); sync(); };
    input.blur();
    leaving = true;
    const to = where();
    const out = turn(RIGHT);
    shown = to;
    root.dataset.mb = to;
    settle();
    if (instant || calm.matches) { stopMoves(); done(); return; }
    paintHome(); paintTabs(); paintTop();
    if (to === 'page') play('under', [[view, out, 300], [pageWrap, turn(UNDER), 300]], done);
    else play('pop', [[box, out, 300], [ghost, out, 300], [controls, out, 300], [home, turn(UNDER), 300]], done);
  }

  // Mens en samtale hentes, vises rolige linjer. Sender man fra forsiden, står beskeden der med det samme.
  function paintGhost() {
    const key = !pending || pending.ready ? '' : pending.send ? `s${pending.text}` : `c${pending.cid}`;
    if (ghost.dataset.key === key) return;
    const had = ghost.dataset.key;
    ghost.dataset.key = key;
    ghost.replaceChildren();
    root.toggleAttribute('data-mb-wait', Boolean(key));
    if (!key) {
      if (had?.startsWith('c')) box.animate?.([{ opacity: 0 }, { opacity: 1 }], { duration: calm.matches ? 0 : 200 });
      return;
    }
    if (pending.send) {
      const text2 = el('div', 'md-body');
      text2.innerHTML = window.__markdown(pending.text);
      ghost.append(pending.text ? el('div', 'msg-row user', el('div', 'msg-bubble', text2)) : '', el('div', 'mb-think', star()));
    } else ghost.append(el('div', 'mb-bones', ...['62%', '94%', '88%', '71%', '90%', '45%'].map((w) => { const b = el('i', ''); b.style.width = w; return b; })));
  }
  window.__onSend = (sent) => {
    if (!phone.matches) return;
    if (sent === null) { if (pending?.send) pending = null; sync(); return; }
    if (state.activeChatId || where() !== 'home') return;
    pending = { send: true, text: sent };
    sync();
  };

  // Alle, der åbner en samtale, kommer igennem her. Skærmen skifter med det samme, og indholdet følger efter.
  const closeFirst = window.__closeChat;
  window.__closeChat = () => { pending = null; closeFirst(); };
  const openFirst = window.__openChat;
  window.__openChat = (cid, auto = false) => {
    const c = state.chats.find((x) => x.id === cid);
    if (!phone.matches || auto || !loggedIn() || (c && !c.message_count && !busy(c))) return openFirst(cid, auto); // en ukendt samtale får også ventelinjer
    if (leaving) { stopMoves(); leaving = false; }
    if (cid === state.activeChatId) { pending = null; sync(); return openFirst(cid, auto); }
    // Er samtalen husket, står den der allerede, når openFirst vender tilbage. Så skal der ingen ventelinjer vises.
    if (window.__chatReady?.(cid)) {
      const done = openFirst(cid, auto);
      const mine = pending = { cid, ready: true };
      sync(); // samme overgang som ellers
      if (pending === mine) pending = null;
      sync();
      return done;
    }
    const mine = pending = { cid };
    sync();
    return openFirst(cid, auto).finally(() => { if (pending === mine) { pending = null; sync(); } });
  };
  // Åbner appen i den samtale, man lige har brugt, vises forsiden ikke først.
  try {
    if (localStorage.getItem('aihub_active_chat_id') && Date.now() - localStorage.getItem('aihub_used_at') < 600000) pending = { start: true };
  } catch {}
  setTimeout(() => { if (pending?.start) { pending = null; sync(); } }, 6000);
  function toChatView() { if (!view.classList.contains('active')) nav('chat').click(); }
  async function openChat(id, keepMenu = false) {
    toChatView();
    // Menuen lukker med det samme. Den nye samtale (eller ventelinjerne) står allerede bag den, så man ikke venter på hubben med menuen åben.
    let going;
    try { going = window.__openChat(id); } catch (err) { going = Promise.reject(err); }
    if (!keepMenu) closeSide();
    try { await going; } catch { note('Samtalen kunne ikke hentes. Prøv igen.'); }
    return state.activeChatId === id;
  }
  function setProject(pid) {
    const made = state.chatProjects.find((p) => p.id === pid), sel = $('chat-project-sel');
    if (made && ![...sel.options].some((o) => o.value === pid)) sel.add(new Option(window.__raa(made.name), pid)); // lige oprettet
    setSelect('chat-project-sel', pid);
    // Uden en oprettet samtale følger mappen projektet her. Ellers gør chat.js det.
    const folder = made?.cwd;
    if (!state.activeChatId && folder && [...$('chat-cwd').options].some((o) => o.value === folder)) setSelect('chat-cwd', folder);
    sync();
  }
  function newChat({ surface = '', project = '', text: draft = '' } = {}) {
    toChatView();
    leaving = false; stopMoves();
    window.__closeChat();
    tab = 'chat';
    pickSurface(surface || (project ? 'agent' : window.__kind.now() || window.__homeSurface()));
    setProject(project);
    if (draft && !input.value) { input.value = draft; input.dispatchEvent(new Event('input', { bubbles: true })); }
    closeSide();
    sync();
    input.focus();
  }
  function go(name) {
    toChatView();
    if (where() === 'chat') { leaving = false; window.__closeChat(); }
    closeAll();
    toTab(TABS.some((t) => t[0] === name) ? name : tab);
  }

  function note(words) {
    const n = el('div', 'mb-note', words);
    n.setAttribute('role', 'status');
    layer.append(n);
    move(n, [{ opacity: 0, transform: 'translateY(-10px)' }, { opacity: 1, transform: 'none' }], 200);
    setTimeout(() => n.remove(), 4000);
  }

  // --- Svævende kort ---
  let openCard = null;
  function card({ items, place, origin, cls = '', dim = false, onClose }) {
    openCard?.close(true);
    const scrim = el('div', 'mb-scrim clear');
    const node = el('div', `mb-card ${cls}`);
    node.setAttribute('role', 'menu');
    const fill = (list) => {
      node.replaceChildren(...list.filter(Boolean).map((it) => {
        if (it === '-') return el('hr', '');
        const b = el('button', `mb-item${it.danger ? ' danger' : ''}${it.check ? ' on' : ''}`, svg(it.icon), el('span', 'mb-item-t', it.text), it.live ? star() : it.dot ? el('i', 'mb-dot') : it.check ? svg('check') : null, it.sub ? el('span', 'mb-item-s', it.sub) : null);
        b.type = 'button';
        b.setAttribute('role', 'menuitem');
        b.__run = () => { if (it.keep) it.run(b); else { close(); it.run(b); } };
        b.addEventListener('click', b.__run);
        return b;
      }));
    };
    fill(items);
    layer.append(scrim, node);
    place(node);
    node.style.transformOrigin = origin;
    if (dim) root.dataset.mbDim = dim;
    move(node, [{ transform: 'scale(.6)', opacity: 0 }, { transform: 'none', opacity: 1 }], 240);
    let open = true;
    const release = overlay((instant) => close(instant));
    function close(instant) {
      if (!open) return;
      open = false;
      if (openCard === me) openCard = null;
      release();
      onClose?.();
      if (dim) delete root.dataset.mbDim;
      scrim.remove();
      node.style.pointerEvents = 'none';
      if (instant) node.remove();
      else after(move(node, [{ transform: 'none', opacity: 1 }, { transform: 'scale(.85)', opacity: 0 }], 150, 'ease-in'), () => node.remove());
    }
    scrim.addEventListener('click', () => close());
    const me = openCard = { node, close, fill };
    return me;
  }
  const inLayer = (n) => { const a = n.getBoundingClientRect(), b = layer.getBoundingClientRect(); return { left: a.left, right: b.width - (a.right - b.left), top: a.top - b.top, bottom: b.height - (a.bottom - b.top), w: a.width, h: a.height }; };
  const under = (anchor, align) => (node) => {
    const r = inLayer(anchor);
    node.style.top = `${r.top + r.h + 8}px`;
    if (align === 'right') node.style.right = `${r.right}px`;
    else { node.style.left = '50%'; node.style.translate = '-50% 0'; }
  };

  function quickSwitch() {
    const list = listed().filter((c) => c.id !== state.activeChatId && window.__kind.fits(c)).sort((a, b) => (busy(b) - busy(a)) || (fresh(b) - fresh(a)) || b.updated_at - a.updated_at).slice(0, 5);
    const now = activeRow();
    const kind = root.classList.contains('chat-surface') ? 'chat' : 'agent';
    card({
      cls: 'wide', dim: 'soft', origin: '50% 0', place: under(title),
      items: [now && { ...chatItem(now), sub: '', check: true, run: () => {} }, ...list.map(chatItem), '-', { icon: 'plus', text: kind === 'chat' ? 'Ny samtale' : 'Ny opgave', run: () => newChat({ surface: kind }) }],
    });
  }

  function moreMenu(anchor) {
    const c = activeRow();
    if (!c) return;
    const agent = !root.classList.contains('chat-surface');
    card({
      dim: 'soft', origin: '100% 0', place: under(anchor, 'right'),
      items: [
        { icon: 'search', text: 'Find i samtalen', run: () => window.__find.open() },
        { icon: 'edit', text: 'Omdøb', run: () => window.__renameChat(c.id) },
        // Knappen i skrivefeltet ses først, når man skriver. Her nås modellen uden at få tastaturet frem.
        { icon: 'skills', text: 'Skift model', sub: chipName.textContent, run: () => modelSheet() },
        { icon: 'projects', text: 'Flyt til projekt', run: () => projectPicker(c) },
        '-',
        agent && { icon: 'file', text: 'Filer og ændringer', run: () => $('chat-git-toggle').click() },
        agent && { icon: 'terminal', text: 'Åbn i terminal', run: () => $('chat-open-term-btn').click() },
        { icon: 'meter', text: 'Forbrug lige nu', run: () => window.__forbrug.open() },
        c?.external_url && { icon: 'globe', text: 'Åbn original chat', run: () => window.open(c.external_url, '_blank', 'noopener') },
        { icon: 'save', text: 'Hent samtalen', run: () => window.__away.save(c.id) },
        { icon: 'file', text: 'Hent som JSON', run: () => window.__importer?.exportJson(c.id) },
        { icon: 'meter', text: 'Loft for samtalen', run: () => window.__loft.open(c.id) },
        '-',
        archiveItem(c),
        removeItem(c),
      ],
    });
  }
  const archiveItem = (c) => ({ icon: 'archive', text: window.__away.archived(c) ? 'Hent frem fra arkivet' : 'Arkivér', run: () => window.__away.toggle(c) });
  const removeItem = (c) => ({ icon: 'trash', text: 'Slet samtalen', danger: true, run: () => window.__away.remove(c) });

  // Menuen bag + vokser ud af skrivefeltet
  const files = $('chat-file-input');
  function pickFiles(accept, camera) {
    files.accept = accept;
    if (camera) files.setAttribute('capture', 'environment'); else files.removeAttribute('capture');
    files.click();
  }
  function plusMenu() {
    const agent = !root.classList.contains('chat-surface');
    const more = [
      { icon: 'back', text: 'Tilbage', keep: true, run: () => me.fill(first) }, '-',
      { icon: 'save', text: 'Importér chats', run: () => window.__importer?.open() },
      { icon: 'meter', text: 'Forbrug lige nu', run: () => window.__forbrug.open() },
      agent && { icon: 'team', text: 'Flere agenter på opgaven', run: () => window.__raad.openTeam() },
    ];
    const first = [
      { icon: 'camera', text: 'Kamera', run: () => pickFiles('image/*', true) },
      { icon: 'photos', text: 'Billeder', run: () => pickFiles('image/*') },
      { icon: 'file', text: 'Filer', run: () => pickFiles('') },
      { icon: 'projects', text: 'Projekt', run: () => projectPicker() },
      '-',
      { icon: 'mcp', text: 'Forbindelser', run: connections },
      { icon: 'skills', text: 'Skills', run: skillSheet },
      { icon: 'all', text: 'Spørg alle', run: () => window.__raad.openAsk() },
      { icon: 'more', text: 'Mere', keep: true, run: () => me.fill(more) },
    ];
    const me = card({
      items: first, cls: 'from-field', dim: 'soft', origin: '24px calc(100% - 24px)',
      place: (node) => { const r = inLayer(field); node.style.left = `${r.left}px`; node.style.bottom = `${r.bottom}px`; },
    });
  }

  // --- Ark nedefra ---
  function sheet({ title: name = '', body, onClose } = {}) {
    input.blur();
    const scrim = el('div', 'mb-scrim');
    const content = el('div', 'mb-sheet-body');
    const head = el('div', 'mb-sheet-head', el('i', 'mb-grab'), el('h2', '', name), button('mb-round', 'Luk', 'close', () => close()));
    const node = el('section', 'mb-sheet', head, content);
    node.setAttribute('role', 'dialog');
    node.setAttribute('aria-modal', 'true');
    node.setAttribute('aria-label', name);
    node.tabIndex = -1;
    const me = { el: node, body: content, close };
    if (typeof body === 'function') body(content, me);
    else if (typeof body === 'string') content.innerHTML = body;
    else if (body) content.append(body);
    layer.append(scrim, node);
    const fit = new ResizeObserver(() => node.classList.toggle('fit', content.scrollHeight <= content.clientHeight + 1));
    fit.observe(content);
    [...content.children].forEach((n) => fit.observe(n));
    let entering = [move(scrim, [{ opacity: 0 }, { opacity: 1 }], 240), move(node, [{ transform: 'translateY(100%)' }, { transform: 'none' }], 340)];
    entering[1]?.finished.then(() => { entering.forEach((a) => a.cancel()); entering = []; }, () => {});
    const giveBack = window.__ui.trap(node);
    node.focus({ preventScroll: true });
    let open = true;
    const release = overlay((instant) => close(instant));
    function close(instant, from = 0) {
      if (!open) return;
      open = false;
      release();
      fit.disconnect();
      scrim.style.pointerEvents = node.style.pointerEvents = 'none';
      giveBack();
      onClose?.();
      const gone = () => { scrim.remove(); node.remove(); };
      if (instant) { gone(); return; }
      move(scrim, [{ opacity: getComputedStyle(scrim).opacity }, { opacity: 0 }], 220);
      after(move(node, [{ transform: `translateY(${from}px)` }, { transform: 'translateY(100%)' }], 240), gone);
    }
    scrim.addEventListener('click', () => close());
    drag(node, {
      axis: 'y',
      can: (e) => !e.target.closest('[data-nodrag]') && (head.contains(e.target) || node.classList.contains('fit')),
      start: () => { entering.forEach((a) => a?.cancel()); entering = []; },
      at: (d) => { const y = d > 0 ? d : d / 6; node.style.transform = `translateY(${Math.max(-14, y)}px)`; scrim.style.opacity = String(1 - Math.min(1, Math.max(0, d) / node.offsetHeight)); },
      end: (d, speed) => {
        const y = Math.max(0, d);
        if (y > node.offsetHeight * 0.33 || (y > 24 && speed > 0.5)) { node.style.transform = ''; close(false, y); return; }
        const back = move(node, [{ transform: node.style.transform || 'none' }, { transform: 'none' }], 240);
        node.style.transform = ''; scrim.style.opacity = '';
        after(back, () => back?.cancel());
      },
    });
    return me;
  }

  // Følger fingeren på én led. Et tryk uden bevægelse går videre til det, der trykkes på.
  function drag(node, { axis, can = () => true, start, at, end }) {
    let from = null, on = false, last = 0, lastT = 0, speed = 0;
    const pos = (e) => (axis === 'y' ? e.clientY : e.clientX);
    const cross = (e) => (axis === 'y' ? e.clientX : e.clientY);
    node.addEventListener('pointerdown', (e) => { if (!e.isPrimary || e.button || !can(e)) return; from = [pos(e), cross(e)]; on = false; speed = 0; last = pos(e); lastT = e.timeStamp; });
    node.addEventListener('pointermove', (e) => {
      if (!from || !e.isPrimary) return;
      const d = pos(e) - from[0];
      if (!on) {
        if (Math.abs(cross(e) - from[1]) > 10 && Math.abs(cross(e) - from[1]) > Math.abs(d)) { from = null; return; }
        if (Math.abs(d) < 7) return;
        on = true;
        from[0] = pos(e) - Math.sign(d);
        try { node.setPointerCapture(e.pointerId); } catch {}
        start?.(e);
      }
      const dt = e.timeStamp - lastT;
      if (dt > 0) speed = 0.6 * ((pos(e) - last) / dt) + 0.4 * speed;
      last = pos(e); lastT = e.timeStamp;
      at(pos(e) - from[0]);
    });
    const stop = (e) => {
      if (!from || !e.isPrimary) return;
      const was = on, d = last - from[0];
      from = null; on = false;
      if (!was) return;
      node.addEventListener('click', swallow, { capture: true, once: true });
      setTimeout(() => node.removeEventListener('click', swallow, { capture: true }), 60);
      end(d, e.timeStamp - lastT > 90 ? 0 : speed);
    };
    node.addEventListener('pointerup', stop);
    node.addEventListener('pointercancel', stop);
  }
  const swallow = (e) => { e.stopPropagation(); e.preventDefault(); };

  function closeAll(instant) { [...overlays].reverse().forEach((o) => o.close(instant)); }

  // Rækker i ark
  function row({ icon, text: words, desc, sub, check, dot, live, danger, quiet, color, run }) {
    const b = el('button', `mb-row${danger ? ' danger' : ''}${quiet ? ' quiet' : ''}`, icon && svg(icon), el('span', 'mb-row-t', words, desc && el('small', '', desc)), live ? star() : dot ? el('i', 'mb-dot') : null, sub && el('span', 'mb-row-s', sub), check !== undefined && el('span', `mb-check${check ? ' on' : ''}`, svg('check')));
    b.type = 'button';
    if (check !== undefined) b.setAttribute('aria-pressed', String(check));
    if (color) { b.firstChild.classList.add('mb-tile'); b.firstChild.style.setProperty('--c', color); }
    b.addEventListener('click', () => run(b));
    return b;
  }
  const group = (name, ...kids) => el('div', 'mb-group', name && el('h3', '', name), el('div', 'mb-list', ...kids));

  const colorOf = (p) => p.color || 'var(--faint)';
  // Samme rækkefølge som på siden Projekter: det, der sidst er brugt, øverst.
  function projectsByUse() {
    const last = new Map();
    listed().forEach((c) => last.set(c.project_id, Math.max(last.get(c.project_id) || 0, c.updated_at)));
    return [...state.chatProjects].sort((a, b) => (last.get(b.id) || 0) - (last.get(a.id) || 0));
  }
  const newProject = (then) => window.__pages.newProject(then);

  function projectPicker(chat) {
    const now = chat ? chat.project_id || '' : $('chat-project-sel').value;
    const me = sheet({
      title: chat ? 'Flyt til projekt' : 'Projekt',
      body: group('', ...[{ id: '', name: 'Uden projekt' }, ...projectsByUse()].map((p) => row({
        icon: p.id ? 'projects' : 'chat', color: p.id && colorOf(p), text: window.__raa(p.name), check: p.id === now,
        run: () => {
          me.close();
          if (chat && chat.id !== state.activeChatId) window.__moveChatToProj(chat.id, p.id);
          else setProject(p.id);
        },
      }))),
    });
    me.body.append(group('', row({ icon: 'plus', text: 'Nyt projekt', run: () => { me.close(); newProject((p) => (chat && chat.id !== state.activeChatId ? window.__moveChatToProj(chat.id, p.id) : setProject(p.id))); } })));
  }

  function skillSheet() {
    const list = state.skills.filter((s) => s.enabled);
    const me = sheet({
      title: 'Skills',
      body: list.length ? group('', ...list.map((s) => {
        const b = row({
          icon: 'skills', text: s.builtin ? s.name : window.__raa(s.name) || s.slug, check: state.selectedSkillIds.has(s.id),
          run: () => {
            window.__toggleChatSkill(s.id);
            const on = state.selectedSkillIds.has(s.id);
            b.querySelector('.mb-check').classList.toggle('on', on);
            b.setAttribute('aria-pressed', String(on));
          },
        });
        if (s.description) b.querySelector('.mb-row-t').append(el('small', '', s.builtin ? s.description : window.__raa(s.description)));
        return b;
      })) : el('p', 'mb-hint', 'Der er ingen skills endnu.'),
    });
    me.body.append(group('', row({ icon: 'edit', text: 'Ret skills', run: () => { me.close(); nav('skills').click(); } })));
  }

  function connections() {
    const list = group('', el('p', 'mb-hint', 'Henter …'));
    const me = sheet({ title: 'Forbindelser', body: list });
    me.body.append(group('', row({ icon: 'mcp', text: 'Vis alle værktøjer', run: () => { me.close(); nav('mcp').click(); } })));
    get('/api/mcp').then(({ servers = [] }) => {
      const names = new Map();
      servers.forEach((s) => names.set(s.name, (names.get(s.name) ?? true) && s.ok));
      list.lastChild.replaceChildren(...(names.size ? [...names].map(([name, ok]) => el('div', 'mb-row', svg('mcp'), el('span', 'mb-row-t', name), el('span', `mb-row-s${ok ? '' : ' warn'}`, ok ? 'Klar' : 'Skal ses efter')))
        : [el('p', 'mb-hint', 'Der er ingen forbindelser endnu.')]));
    }).catch(() => list.lastChild.replaceChildren(el('p', 'mb-hint', 'Forbindelserne kunne ikke hentes.')));
  }

  function chatActions(c) {
    const me = sheet({
      title: titleOf(c),
      body: group('', row({ icon: 'chat', text: 'Åbn', run: () => { me.close(); openChat(c.id); } }), row({ icon: 'edit', text: 'Omdøb', run: () => { me.close(); window.__renameChat(c.id); } }),
        row({ icon: 'projects', text: 'Flyt til projekt', run: () => { me.close(); projectPicker(c); } }),
        row({ icon: 'pin', text: c.pinned ? 'Frigør' : 'Fastgør', run: () => { me.close(); window.__pages.pin(c.id, !c.pinned); } }),
        row({ icon: 'copy', text: 'Kopiér samtalen', run: () => { me.close(); window.__pages.copy(c); } }),
        row({ icon: 'save', text: 'Hent samtalen', run: () => { me.close(); window.__away.save(c.id); } }),
        row({ icon: 'meter', text: 'Loft for samtalen', run: () => { me.close(); window.__loft.open(c.id); } }),
        row({ icon: 'archive', text: 'Arkivér', run: () => { me.close(); window.__away.archive(c).then(paintSide); } }),
        row({ icon: 'trash', text: 'Slet samtalen', danger: true, run: () => { me.close(); window.__away.remove(c).then(paintSide); } })),
    });
  }

  // --- Model og indsats ---
  const EFFORT = { low: 'Lav', medium: 'Mellem', high: 'Høj', xhigh: 'Ekstra høj', max: 'Maks', ultra: 'Ultra', persistent: 'Vedholdende' };
  const effortName = (v) => EFFORT[v] || v;
  const chipName = el('span', 'mb-chip-t');
  const chipGauge = el('span', 'mb-gauge');
  const chipBtn = document.querySelector('.sh-chip');
  chipBtn.append(chipName, chipGauge);
  function paintChip() {
    const m = $('chat-model'), e = $('chat-effort');
    text(chipName, (m.selectedOptions[0]?.textContent || $('chat-provider').selectedOptions[0]?.textContent || 'Vælg model').replace(/^\P{L}+/u, '').replace(/^Claude (?=.)/, '').replace(/\s*\(.*\)$/, '').trim());
    const n = e.options.length;
    chipGauge.hidden = e.disabled || n < 2;
    const part = n > 1 ? e.selectedIndex / (n - 1) : 0;
    const key = `${n}:${e.selectedIndex}`;
    chipBtn.setAttribute('aria-label', `Model: ${chipName.textContent}${chipGauge.hidden ? '' : `, indsats ${effortName(e.value).toLowerCase()}`}`);
    if (chipGauge.dataset.key === key) return;
    chipGauge.dataset.key = key;
    chipGauge.innerHTML = `<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.200" stroke-linecap="round"><path d="M6.300 17.700a8 8 0 1 1 11.400 0" pathLength="100" opacity=".28"/><path d="M6.300 17.700a8 8 0 1 1 11.400 0" pathLength="100" stroke-dasharray="${Math.max(1, part * 100)} 200"/><path d="M12 12V7.500" style="transform:rotate(${-135 + part * 270}deg);transform-origin:12px 12px"/></svg>`;
  }

  function effortSlider() {
    const sel = $('chat-effort');
    const all = [...sel.options].map((o) => o.value);
    if (sel.disabled || all.length < 2) return null;
    const value = el('strong', '', effortName(sel.value));
    const track = el('div', 'mb-track', el('i', 'mb-fill'), ...all.map((_, i) => { const d = el('i', 'mb-stop'); d.style.left = `${(i / (all.length - 1)) * 100}%`; return d; }), el('i', 'mb-knob'));
    const slider = el('div', 'mb-slider', track);
    slider.tabIndex = 0;
    slider.dataset.nodrag = '';
    slider.setAttribute('role', 'slider');
    slider.setAttribute('aria-label', 'Indsats');
    slider.setAttribute('aria-valuemin', 0);
    slider.setAttribute('aria-valuemax', all.length - 1);
    let at = Math.max(0, all.indexOf(sel.value));
    const paint = () => {
      slider.style.setProperty('--at', at / (all.length - 1));
      [...track.querySelectorAll('.mb-stop')].forEach((d, i) => d.classList.toggle('in', i <= at));
      value.textContent = effortName(all[at]);
      slider.setAttribute('aria-valuenow', at);
      slider.setAttribute('aria-valuetext', effortName(all[at]));
    };
    const save = () => { if (sel.value !== all[at]) { setSelect('chat-effort', all[at]); paintChip(); } };
    const to = (e) => {
      const r = track.getBoundingClientRect();
      const next = Math.round(Math.min(1, Math.max(0, (e.clientX - r.left) / r.width)) * (all.length - 1));
      if (next !== at) { at = next; paint(); }
    };
    let held = false;
    slider.addEventListener('pointerdown', (e) => { held = true; slider.classList.add('held'); try { slider.setPointerCapture(e.pointerId); } catch {} to(e); });
    slider.addEventListener('pointermove', (e) => { if (held) to(e); });
    for (const ev of ['pointerup', 'pointercancel']) slider.addEventListener(ev, () => { if (!held) return; held = false; slider.classList.remove('held'); save(); });
    slider.addEventListener('keydown', (e) => {
      const step = { ArrowRight: 1, ArrowUp: 1, ArrowLeft: -1, ArrowDown: -1 }[e.key];
      if (!step) return;
      e.preventDefault();
      at = Math.min(all.length - 1, Math.max(0, at + step)); paint(); save();
    });
    paint();
    return el('div', 'mb-group', el('div', 'mb-effort-h', el('h3', '', 'Indsats'), value), el('div', 'mb-list mb-effort', slider, el('div', 'mb-ends', el('span', '', 'Hurtigst'), el('span', '', 'Grundigst'))));
  }

  function ultracodeRow(again) {
    const sel = $('chat-ultracode');
    if (sel.disabled) return [];
    const box = window.__ui.toggle(Boolean(sel.value), 'Ultracode', () => { setSelect('chat-ultracode', box.checked ? 'large' : ''); again(); });
    const many = sel.value && [group('Hvor mange agenter', ...state.ultraSizes.map(([id, name, note]) => row({ text: name, sub: note, check: sel.value === id, run: () => { setSelect('chat-ultracode', id); again(); } }))),
      el('p', 'mb-ultra-note', 'Flere agenter bruger mere af kvoten.')];
    return [el('div', 'mb-group', el('div', 'mb-list', el('label', 'mb-row mb-ultra', el('span', 'mb-row-t', 'Ultracode', el('small', '', 'Claude sætter selv flere agenter i gang')), box))), ...(many || [])];
  }

  // Telefonens egen vælger ligger usynlig oven på rækken
  function pickRow(icon, label, id, again) {
    const real = $(id);
    const copy = real.cloneNode(true);
    copy.removeAttribute('id');
    copy.className = '';
    copy.value = real.value;
    copy.setAttribute('aria-label', label);
    const words = real.selectedOptions[0]?.textContent.trim() || '';
    copy.addEventListener('change', () => { if (id === 'chat-project-sel') setProject(copy.value); else setSelect(id, copy.value); again(); });
    return el('label', 'mb-row', svg(icon), el('span', 'mb-row-t', label), el('span', 'mb-row-s', words.replace(/^\[[^\]]*\]\s*/, '').replace(/^.*\/(?=[^/]+$)/, '')), svg('right'), copy);
  }

  function modelSheet() {
    let again, allModels = false;
    const me = sheet({
      title: 'Model',
      onClose: () => $('chat-cwd').removeEventListener('change', again),
      body: (content) => {
        again = () => {
          const y = content.scrollTop;
          const chat = root.classList.contains('chat-surface');
          const kinds = el('div', 'mb-kinds', ...[['chat', 'chat', 'Chat'], ['agent', 'code', 'Agent']].map(([id, icon, name]) => {
            const b = el('button', '', svg(icon), name);
            b.type = 'button';
            b.setAttribute('aria-pressed', String((id === 'chat') === chat));
            b.addEventListener('click', () => { pickSurface(id); again(); });
            return b;
          }), el('p', '', chat ? 'En almindelig samtale' : 'Arbejder selv i dine projekter'));
          const agents = el('div', 'mb-agents', ...[...$('chat-provider').options].map((o) => {
            const b = el('button', '', el('i', ''), o.textContent.replace(/^\P{L}+/u, '').trim());
            b.type = 'button';
            b.firstChild.style.background = state.catalog.providers.find((p) => p.id === o.value)?.color || 'currentColor';
            const on = o.value === $('chat-provider').value;
            b.setAttribute('aria-pressed', String(on));
            if (on) b.append(svg('check'));
            b.addEventListener('click', () => { allModels = false; setSelect('chat-provider', o.value); again(); });
            return b;
          }));
          const left = content.querySelector('.mb-agents')?.scrollLeft;
          const options = [...$('chat-model').options];
          const short = window.__shortModels($('chat-provider').value, options.map((o) => o.value), $('chat-model').value);
          const models = allModels ? options : options.filter((o) => short.includes(o.value));
          content.replaceChildren(...[
            window.__husk?.picks(again),
            kinds,
            el('div', 'mb-group', el('h3', '', 'Hvem svarer'), agents),
            group('Model', ...models.map((o) => row({
              text: o.textContent.replace(/^Claude (?=.)/, '').trim(),
              desc: window.__modeller?.brief?.($('chat-provider').value, o.value) || '',
              check: o.value === $('chat-model').value,
              run: () => { setSelect('chat-model', o.value); again(); },
            })),
              short.length < options.length && row({ text: allModels ? 'Vis færre modeller' : 'Vis flere modeller', quiet: true, run: () => { allModels = !allModels; again(); } }),
              window.__modeller && row({ icon: 'usage', text: 'Sammenlign modeller & tokenforbrug', quiet: true, run: () => { me.close(); window.__modeller.open(); } })),
            effortSlider(),
            ...ultracodeRow(again),
            group('', !chat && pickRow('shield', 'Tilladelser', 'chat-mode', again), pickRow('projects', 'Projekt', 'chat-project-sel', again), !chat && pickRow('folder', 'Mappe', 'chat-cwd', again)),
            !chat && window.__modeNote() && el('p', 'mb-say', window.__modeNote()),
          ].filter(Boolean));
          content.scrollTop = y;
          // Rækken begynder ved venstre kant. Kun når den valgte ellers ville være skåret af, rulles den hen til kanten.
          const ends = () => { agents.classList.toggle('past', agents.scrollLeft > 2); agents.classList.toggle('end', agents.scrollLeft + agents.clientWidth > agents.scrollWidth - 4); };
          agents.addEventListener('scroll', ends, { passive: true });
          requestAnimationFrame(() => {
            const at = agents.querySelector('[aria-pressed="true"]');
            agents.scrollLeft = left ?? 0;
            const x = at ? at.offsetLeft - agents.offsetLeft : 0;
            if (at && (x < agents.scrollLeft || x + at.offsetWidth > agents.scrollLeft + agents.clientWidth - 32)) agents.scrollLeft = x - 16;
            ends();
          });
          paintChip();
        };
        again();
      },
    });
    $('chat-cwd').addEventListener('change', again);
    return me;
  }

  // --- Ikonrækken under fingeren: tryk, glid og langt tryk ---
  const HOLD = 450;
  const NEW = {
    chat: ['Ny samtale', () => newChat({ surface: 'chat' })],
    projects: ['Nyt projekt', () => { go('projects'); newProject(); }],
    code: ['Ny opgave', () => newChat({ surface: 'agent' })],
    artifacts: ['Ny visning', () => newChat({ surface: 'agent', text: window.__t('Lav en side, der viser ') })],
  };
  let recentViews = [];
  let loadingViews = null;
  const loadViews = () => loadingViews ||= get('/api/media/recent?limit=4').then((d) => {
    // Uændret liste beholdes: et åbent kort peger på dens elementer
    if (JSON.stringify(d.items || []) !== JSON.stringify(recentViews)) recentViews = d.items || [];
  }).catch(() => {}).finally(() => { loadingViews = null; });
  function openProject(id) {
    if (window.__pages?.openProject) { go('projects'); window.__pages.openProject(id); return; }
    const p = state.chatProjects.find((x) => x.id === id);
    const me = sheet({
      title: window.__raa(p.name),
      body: group('', ...listed().filter((c) => c.project_id === id).slice(0, 12).map((c) => row({ ...chatItem(c), run: () => { me.close(); openChat(c.id); } })), row({ icon: 'plus', text: 'Ny opgave i projektet', run: () => { me.close(); newChat({ project: id }); } })),
    });
  }
  function openView(it) {
    const list = recentViews.filter((x) => x.kind !== 'text'), at = list.indexOf(it);
    if (at < 0) openChat(it.chat_id);
    else window.__media.view(list, at);
  }
  function lastFour(name) {
    if (name === 'projects') {
      return projectsByUse().slice(0, 4).map((p) => {
        const mine = listed().filter((c) => c.project_id === p.id);
        return { icon: 'projects', text: window.__raa(p.name), dot: mine.some(fresh), live: mine.some(atWork), run: () => openProject(p.id) };
      });
    }
    if (name === 'artifacts') return recentViews.slice(0, 4).map((it) => ({ icon: it.kind === 'image' ? 'photos' : 'file', text: window.__raa(it.name || it.title || it.chat_title), run: () => openView(it) }));
    return listed().filter((c) => kindOf(c) === name).slice(0, 4).map((c) => ({ ...chatItem(c), sub: '' }));
  }
  function holdCard(name) {
    const b = tabBtns.find((x) => x.dataset.tab === name);
    b.classList.add('held');
    const r = inLayer(b);
    const [words, run] = NEW[name];
    const items = () => [...lastFour(name), { icon: 'plus', text: words, run }];
    const me = card({
      dim: 'deep', cls: 'hold', items: items(),
      origin: `${r.left + r.w / 2 - 16}px 100%`,
      place: (node) => {
        const left = Math.min(layer.clientWidth - node.offsetWidth - 12, Math.max(12, r.left + r.w / 2 - node.offsetWidth / 2));
        node.style.left = `${left}px`;
        node.style.bottom = `${r.bottom + r.h + 6}px`;
        node.style.transformOrigin = `${r.left + r.w / 2 - left}px 100%`;
      },
      onClose: () => { b.classList.remove('held'); holding = ''; },
    });
    holding = name;
    const had = recentViews;
    if (name === 'artifacts') loadViews().then(() => { if (openCard === me && had !== recentViews) me.fill(items()); });
  }
  // Ikonet Chat giver altid en almindelig samtale. Skifteren øverst følger med i sync.
  function toTab(name) {
    tab = name;
    if (name === 'chat' && !talking()) pickSurface('chat');
    sync();
  }
  function tapTab(name) {
    if (name === tab) {
      if (name === 'chat') homeStar.click(); else window.__pages?.top?.();
    }
    toTab(name);
  }
  let holding = '', press = null;
  const hint = el('div', 'mb-tab-hint');
  const tabAt = (x) => tabBtns.find((b) => { const r = b.getBoundingClientRect(); return x >= r.left && x < r.right; })?.dataset.tab;
  const itemAt = (x, y) => openCard && document.elementFromPoint(x, y)?.closest('.mb-card .mb-item');
  function showHint(name) {
    const b = tabBtns.find((x) => x.dataset.tab === name);
    text(hint, TABS.find((t) => t[0] === name)[1]);
    if (!hint.isConnected) tabs.append(hint);
    hint.style.left = `${b.offsetLeft + tabRow.offsetLeft + b.offsetWidth / 2}px`;
  }
  tabs.addEventListener('contextmenu', (e) => e.preventDefault());
  tabs.addEventListener('pointerdown', (e) => {
    const name = tabAt(e.clientX);
    if (!name || !e.isPrimary || e.button) return;
    if (openCard) { openCard.close(); return; }
    e.preventDefault(); // tastaturet bliver, som det er
    try { tabs.setPointerCapture(e.pointerId); } catch {}
    if (name === 'artifacts') loadViews();
    tabBtns.forEach((b) => b.classList.toggle('down', b.dataset.tab === name));
    press = { name, x: e.clientX, y: e.clientY, slid: false, timer: setTimeout(() => { if (press && !press.slid) { press.held = true; holdCard(name); } }, HOLD) };
  });
  tabs.addEventListener('pointermove', (e) => {
    if (!press) return;
    if (press.held) {
      const over = itemAt(e.clientX, e.clientY);
      openCard?.node.querySelectorAll('.mb-item').forEach((n) => n.classList.toggle('over', n === over));
      press.over = over;
      const r = tabs.getBoundingClientRect();
      const name = e.clientY > r.top && tabAt(e.clientX);
      if (name && name !== holding) holdCard(name);
      return;
    }
    if (!press.slid && Math.hypot(e.clientX - press.x, e.clientY - press.y) < 12) return;
    if (!press.slid) { press.slid = true; clearTimeout(press.timer); tabBtns.forEach((b) => b.classList.remove('down')); }
    const name = tabAt(e.clientX);
    if (!name || name === press.name) return;
    press.name = name;
    showHint(name);
    if (tab !== name) toTab(name);
  });
  function endPress(e) {
    if (!press) return;
    const p = press;
    press = null;
    clearTimeout(p.timer);
    hint.remove();
    tabBtns.forEach((b) => b.classList.remove('down'));
    if (e.type === 'pointercancel') return;
    if (p.held) {
      if (p.over) p.over.__run();
      else if (e.clientY < tabs.getBoundingClientRect().top - 8 && !openCard?.node.contains(document.elementFromPoint(e.clientX, e.clientY))) openCard?.close();
    } else if (!p.slid) tapTab(p.name);
  }
  tabs.addEventListener('pointerup', endPress);
  tabs.addEventListener('pointercancel', endPress);

  // --- Sidebjælken. Siden skubbes til højre og følger fingeren. ---
  const sideList = el('div', 'mb-side-list');
  const sideFind = el('input', '');
  Object.assign(sideFind, { type: 'search', placeholder: 'Søg', autocomplete: 'off', enterKeyHint: 'search' });
  sideFind.setAttribute('aria-label', 'Søg i samtaler, projekter og sider');
  const sideEl = el('aside', '',
    el('div', 'mb-side-top', el('b', '', 'AI CLI Hub'), button('mb-round', 'Indstillinger', null, () => openPage('settings'))),
    window.__kind.bar({ cls: 'mb-side-kind', run: (kind) => pickKind(kind, true) }),
    sideList,
    el('div', 'mb-side-foot', el('label', 'mb-find', svg('search'), sideFind), button('mb-round mb-new', 'Ny samtale', 'plus', () => newChat())));
  sideEl.id = 'mb-side';
  sideEl.setAttribute('aria-label', 'Menu');
  const settingsIcon = nav('settings').querySelector('svg');
  if (settingsIcon) sideEl.querySelector('.mb-side-top .mb-round').append(el('span', 'mb-ic', settingsIcon.cloneNode(true)));
  $('sidebar').after(sideEl);
  const shade = el('div', '');
  shade.id = 'mb-shade';
  main.append(shade);
  const side = { p: 0, open: false, release: null };

  const PAGES = [['machines', 'Maskiner'], ['usage', 'Forbrug'], ['schedules', 'Planlagt'], ['terminal', 'Terminal'], ['skills', 'Skills'], ['mcp', 'Værktøjer'], ['history', 'Alle samtaler'], ['dashboard', 'Oversigt'], ['projects', 'Mapper'], ['remote', 'Remote Control'], ['accounts', 'Konti og login'], ['updates', 'Opdateringer'], ['settings', 'Indstillinger']];
  function openPage(name) { nav(name).click(); closeSide(); sync(); }
  function pageRow([name, label]) {
    const b = row({ icon: LINE[name] ? name : 'file', text: label, dot: name === 'updates' && Boolean(nav(name).querySelector('.pill-warn:not(.hidden)')), run: () => openPage(name) });
    const own = name !== 'projects' && nav(name).querySelector('.sh-ic svg');
    if (own) b.firstChild.replaceChildren(own.cloneNode(true));
    if (name === 'projects') b.firstChild.replaceWith(svg('folder'));
    return b;
  }
  function guestRow() {
    if (document.body.classList.contains('is-guest')) return null;
    const b = row({ icon: 'file', text: 'Gæsteadgang', run: () => { closeSide(true); window.__gaest?.(); } });
    const own = nav('accounts')?.querySelector('svg');
    if (own) b.firstChild.replaceChildren(own.cloneNode(true));
    return b;
  }
  function workRow() {
    const w = window.__agenter;
    if (!w || w.n === null) return null;
    const b = row({ icon: 'team', text: 'Agenter i gang', sub: working(), run: () => { closeSide(true); w.open(); } });
    b.classList.add('mb-working');
    return b;
  }
  function assistentRow() {
    if (document.body.classList.contains('is-guest')) return null;
    const st = window.__assistent?.status?.() || { state: 'ok', text: 'Alt er roligt', alerts: 0 };
    const b = row({ icon: 'file', text: 'Assistent', sub: st.alerts ? `${st.alerts} kræver opsyn` : st.state === 'warn' ? 'Kunne ikke tjekke' : 'Alt er roligt', run: () => openPage('assistent') });
    const own = nav('assistent')?.querySelector('.sh-ic svg');
    if (own) b.firstChild.replaceChildren(own.cloneNode(true));
    const dot = el('i', `as-dot ${st.state}`);
    dot.setAttribute('aria-hidden', 'true');
    b.classList.add('mb-assistent');
    b.firstChild.after(dot);
    return b;
  }
  addEventListener('aihub-assistent', () => {
    const r = sideList.querySelector('.mb-assistent');
    if (!r) { if (side.open) paintSide(); return; }
    const st = window.__assistent?.status?.();
    if (!st) return;
    const sub = r.querySelector('.mb-row-s');
    if (sub) sub.textContent = st.alerts ? `${st.alerts} kræver opsyn` : st.state === 'warn' ? 'Kunne ikke tjekke' : 'Alt er roligt';
    const dot = r.querySelector('.as-dot');
    if (dot) dot.className = `as-dot ${st.state}`;
  });
  const working = () => {
    const n = window.__agenter.n || 0, w = window.__agenter.warn || 0;
    if (n && w) return `${n} · ${w} opsyn`;
    if (w) return `${w} opsyn`;
    return n ? String(n) : 'Ingen';
  };
  addEventListener('aihub-agenter', () => {
    const at = sideList.querySelector('.mb-working .mb-row-s');
    if (at && window.__agenter.n !== null) at.textContent = working(); else if (side.open) paintSide();
  });
  const sideChat = (c) => {
    const b = row({ icon: kindOf(c), text: titleOf(c), dot: fresh(c), live: busy(c) || c.behind > 0, run: () => openChat(c.id) });
    b.classList.toggle('on', c.id === state.activeChatId);
    if (draftOf(c)) b.querySelector('.mb-row-t').append(el('small', '', `Kladde: ${draftOf(c)}`));
    onHold(b, () => chatActions(c));
    return b;
  };
  function onHold(node, run) {
    let t = 0, x = 0, y = 0;
    node.addEventListener('pointerdown', (e) => { x = e.clientX; y = e.clientY; t = setTimeout(() => { t = 0; node.addEventListener('click', swallow, { capture: true, once: true }); setTimeout(() => node.removeEventListener('click', swallow, { capture: true }), 900); run(); }, HOLD); });
    node.addEventListener('pointermove', (e) => { if (t && Math.hypot(e.clientX - x, e.clientY - y) > 8) { clearTimeout(t); t = 0; } });
    for (const ev of ['pointerup', 'pointercancel']) node.addEventListener(ev, () => { clearTimeout(t); t = 0; });
    node.addEventListener('contextmenu', (e) => e.preventDefault());
  }
  let sideAll = false, sideKey = '';
  // Et projekt ad gangen med dets nyeste samtaler. Trykkes der på navnet, åbnes projektet med dem alle.
  function sideGroups(all) {
    const known = new Set(state.chatProjects.map((p) => p.id));
    return [...projectsByUse(), { id: '', name: 'Uden projekt' }]
      .map((p) => ({ ...p, chats: all.filter((c) => (known.has(c.project_id) ? c.project_id : '') === p.id) }))
      .filter((g) => g.chats.length);
  }
  function pickSort() {
    const now = window.__sort.now();
    const me = sheet({ title: 'Sortér samtaler', body: el('div', 'mb-list', ...window.__sort.ways.map(([id, name]) => row({ text: name, check: id === now, run: () => { window.__sort.set(id); me.close(); } }))) });
  }
  const sortHead = () => { const b = button('mb-sort', 'Sortér samtaler', 'down', pickSort); b.prepend(el('span', '', window.__sort.label())); return el('div', 'mb-sort-row', b); };
  addEventListener('aihub-kind', () => { sideAll = false; paintSide(); });
  addEventListener('aihub-sort', () => { sideKey = ''; paintSide(); });
  function paintSide() {
    const q = sideFind.value.trim().toLowerCase();
    if (q) return;
    const by = window.__sort.now(), all = window.__sort.list(listed().filter(window.__kind.fits)), show = sideAll ? all.slice(0, 40) : [...all.slice(0, 5), ...all.slice(5).filter(draftOf).slice(0, 3)];
    const projects = state.chatProjects;
    const groups = by === 'projekt' ? sideGroups(all) : [];
    const key = JSON.stringify([by, window.__kind.now(), groups.map((g) => [g.id, g.chats.map((c) => c.id)]), sideAll, state.activeChatId, window.__agenter?.n == null, show.map((c) => [c.id, c.title, busy(c), c.behind > 0, fresh(c), draftOf(c)]), projects.map((p) => [p.id, p.name, p.color])]);
    if (key === sideKey) return;
    sideKey = key;
    sideList.replaceChildren(
      sortHead(),
      ...(all.length ? [] : [el('p', 'mb-hint', 'Her er ingen samtaler endnu.')]),
      ...groups.map((g) => el('div', 'mb-group', g.id ? row({ icon: 'projects', color: colorOf(g), text: window.__raa(g.name), run: () => { closeSide(); openProject(g.id); } }) : el('h3', '', g.name), el('div', 'mb-under', ...g.chats.slice(0, 3).map(sideChat)))),
      el('div', 'mb-group', ...(by === 'projekt' ? [] : show.map(sideChat)), by !== 'projekt' && !sideAll && all.length > 5 && row({ text: 'Vis flere', quiet: true, run: () => { sideAll = true; paintSide(); } }), row({ icon: 'archive', text: 'Arkiverede', quiet: true, run: () => { closeSide(); window.__away.open(); } })),
      el('div', 'mb-group', el('h3', '', 'Projekter'), ...projectsByUse().slice(0, 4).map((p) => row({ icon: 'projects', color: colorOf(p), text: window.__raa(p.name), run: () => { closeSide(); openProject(p.id); } })), projects.length > 4 && row({ text: 'Vis alle', quiet: true, run: () => { closeSide(); go('projects'); } })),
      el('div', 'mb-group', el('h3', '', 'Sider'), assistentRow(), workRow(), guestRow(), ...PAGES.map(pageRow), row({ icon: 'exit', text: 'Log ud', run: () => { closeSide(true); $('logout-btn').click(); } })),
    );
  }
  // Søgning: titler med det samme, og ord inde i samtalerne lige efter, hvis hubben kan det.
  let asked = 0;
  function find() {
    const q = sideFind.value.trim().toLowerCase();
    sideKey = '';
    const turnNo = ++asked;
    if (!q) { paintSide(); return; }
    const has = (s) => String(s || '').toLowerCase().includes(q);
    const chats = listed().filter((c) => has(titleOf(c))).slice(0, 20);
    const projects = projectsByUse().filter((p) => has(p.name));
    const sites = [['assistent', 'Assistent'], ...PAGES].filter((p) => has(p[1]));
    const inside = el('div', 'mb-group');
    const none = el('p', 'mb-hint', 'Ingen fundet.');
    none.hidden = Boolean(chats.length || projects.length || sites.length);
    sideList.replaceChildren(...[
      chats.length && el('div', 'mb-group', el('h3', '', 'Samtaler'), ...chats.map(sideChat)),
      projects.length && el('div', 'mb-group', el('h3', '', 'Projekter'), ...projects.map((p) => row({ icon: 'projects', color: colorOf(p), text: window.__raa(p.name), run: () => { closeSide(); openProject(p.id); } }))),
      sites.length && el('div', 'mb-group', el('h3', '', 'Sider'), ...sites.map(pageRow)),
      inside, none,
    ].filter(Boolean));
    sideList.scrollTop = 0;
    setTimeout(async () => {
      if (turnNo !== asked) return;
      const d = await get(`/api/search?q=${encodeURIComponent(q)}`).catch(() => null);
      if (turnNo !== asked || !d?.results?.length) return;
      none.hidden = true;
      const titleGroup = chats.length && sideList.firstElementChild;
      const ids = new Set(d.results.map((r) => r.id));
      const extra = chats.filter((c) => !ids.has(c.id));
      if (titleGroup) titleGroup.remove();
      inside.append(el('h3', '', 'Samtaler'), ...d.results.map((r) => {
        const b = row({ icon: kindOf(r), text: window.__raa(r.title), run: async () => {
          if (await openChat(r.id) && r.snippet) window.__find.jump(r);
        } });
        b.querySelector('.mb-row-t').insertAdjacentHTML('beforeend', window.__hitSnippet(r));
        return b;
      }), ...extra.map(sideChat));
      sideList.prepend(inside);
    }, 220);
  }
  sideFind.addEventListener('input', find);
  let warmT = 0;
  warmSide = () => {
    clearTimeout(warmT);
    warmT = setTimeout(() => { if (!side.open && !side.p && phone.matches && loggedIn()) { sideFind.value = ''; sideAll = false; paintSide(); } }, 900);
  };

  const sideW = () => sideEl.offsetWidth;
  function sideAt(p) {
    side.p = p;
    root.toggleAttribute('data-mb-side', p > 0);
    main.style.transform = p ? `translateX(${p * sideW()}px)` : '';
    sideEl.style.transform = `translateX(${(p - 1) * 25}%)`;
    shade.style.opacity = p;
  }
  function slide(to, instant) {
    const from = side.p;
    if (instant || calm.matches || from === to) { sideAt(to); return; }
    const w = sideW();
    const anims = [[main, [{ transform: `translateX(${from * w}px)` }, { transform: `translateX(${to * w}px)` }]], [sideEl, [{ transform: `translateX(${(from - 1) * 25}%)` }, { transform: `translateX(${(to - 1) * 25}%)` }]], [shade, [{ opacity: from }, { opacity: to }]]].map(([n, f]) => move(n, f, 300));
    side.p = Math.max(to, 0.001);
    root.toggleAttribute('data-mb-side', true);
    const mine = side.moving = anims;
    anims[0].finished.then(() => { if (side.moving !== mine) return; side.moving = null; sideAt(to); anims.forEach((a) => a.cancel()); }, () => {});
  }
  function openSide(instant) {
    if (!phone.matches) return;
    if (!side.open) {
      input.blur();
      side.open = true;
      sideFind.value = ''; sideAll = false;
      paintSide();
      side.release = overlay((now) => closeSide(now));
    }
    slide(1, instant);
  }
  function closeSide(instant) {
    if (side.open) {
      side.open = false;
      sideFind.blur();
      side.release();
    }
    if (side.p) slide(0, instant);
  }
  shade.addEventListener('click', () => closeSide());
  const follow = (base) => ({
    start: () => { if (!side.open) { sideFind.value = ''; sideAll = false; input.blur(); } paintSide(); side.moving?.forEach((a) => a.cancel()); side.moving = null; },
    at: (d) => sideAt(Math.min(1, Math.max(0, base + d / sideW()))),
    end: (d, speed) => { if (Math.abs(speed) > 0.35 ? speed > 0 : side.p > 0.5) openSide(); else closeSide(); },
  });
  drag(edge, { axis: 'x', ...follow(0) });
  drag(shade, { axis: 'x', ...follow(1) });
  drag(sideEl, { axis: 'x', can: (e) => e.target !== sideFind, ...follow(1) });
  // Et tryk yderst til venstre hører til det, der ligger under kanten
  edge.addEventListener('click', (e) => {
    edge.style.pointerEvents = 'none';
    document.elementFromPoint(e.clientX, e.clientY)?.closest('button, a, label, input, select, textarea, summary, [data-tap], [onclick], [role="button"]')?.click();
    edge.style.pointerEvents = '';
  });

  // --- Skrivefeltet ---
  const only = (run) => (e) => { if (!phone.matches) return; e.stopImmediatePropagation(); run(); };
  const plusBtn = field.querySelector('.sh-tools > .sh-pop:not(.sh-chip-wrap) > button');
  plusBtn.addEventListener('click', only(plusMenu), true);
  chipBtn.addEventListener('click', only(modelSheet), true);
  // Et tryk på en knap i feltet må ikke tage markøren, for så folder feltet sig og hopper under fingeren.
  field.addEventListener('mousedown', (e) => { if (phone.matches && e.target.closest('button')) e.preventDefault(); });
  field.addEventListener('click', (e) => { if (phone.matches && (e.target === field || e.target.closest('.chat-input-row') || e.target.classList.contains('sh-space'))) input.focus(); });
  $('chat-send-btn').append(svg('send'));
  $('chat-send-btn').setAttribute('aria-label', 'Send');
  $('chat-stop-btn').append(el('i', 'mb-stop-ic'));
  $('chat-stop-btn').setAttribute('aria-label', 'Stop svaret');
  const syncFilled = () => field.classList.toggle('filled', Boolean(input.value.trim()));
  input.addEventListener('input', syncFilled);
  for (const id of ['chat-model', 'chat-effort', 'chat-provider']) $(id).addEventListener('change', paintChip);
  new MutationObserver(paintChip).observe(chipBtn.firstElementChild, { childList: true, characterData: true, subtree: true });

  // Feltet vokser opad, når det foldes ud. Bunden står stille.
  let lastH = 0, lastOpen = wrap.classList.contains('sh-open');
  new ResizeObserver(() => { lastH = field.offsetHeight; }).observe(field);
  new MutationObserver(() => {
    const open = wrap.classList.contains('sh-open');
    if (open === lastOpen) return;
    lastOpen = open;
    if (!phone.matches || !lastH) return;
    const grow = field.offsetHeight - lastH;
    if (grow <= 0) return;
    const go3 = move(field, [{ clipPath: `inset(${grow}px 0 0 0 round 24px)` }, { clipPath: 'inset(0 0 0 0 round 24px)' }], 240);
    after(go3, () => go3?.cancel());
    const words = move(input, [{ transform: `translateY(${grow}px)` }, { transform: 'none' }], 240);
    after(words, () => words?.cancel());
  }).observe(wrap, { attributes: true, attributeFilter: ['class'] });

  // Små fliser for det, der er ved at blive hentet ind
  const loading = el('div', 'mb-up');
  $('chat-att-bar').after(loading);
  window.__onUpload = (list) => {
    loading.querySelectorAll('img').forEach((i) => URL.revokeObjectURL(i.src));
    loading.replaceChildren(...(list || []).map((f) => {
      const t = el('span', 'mb-up-one');
      if (/^image\//.test(f.type)) { const i = el('img', ''); i.alt = ''; i.src = URL.createObjectURL(f); t.append(i); } else t.append(svg('file'));
      return t;
    }));
    dispatchEvent(new Event('aihub-filer'));
  };

  // --- Ruder, der findes i forvejen, lukkes også med tilbage-stryg ---
  const watched = [...document.querySelectorAll('.modal, .cmdk-modal, #git-drawer')].map((node) => ({ node, release: null }));
  function watchPanes() {
    for (const w of watched) {
      const open = phone.matches && !w.node.classList.contains('hidden');
      if (open && !w.release) w.release = overlay(() => { w.node.classList.add('hidden'); const r = w.release; w.release = null; r?.(); });
      else if (!open && w.release) { const r = w.release; w.release = null; r(); }
    }
  }
  const panes = new MutationObserver(watchPanes);
  watched.forEach((w) => panes.observe(w.node, { attributes: true, attributeFilter: ['class'] }));

  new MutationObserver((list) => {
    for (const d of list.flatMap((m) => [...m.addedNodes])) {
      if (!phone.matches || d.localName !== 'dialog' || history.state?.vw) continue; // billedvisningen klarer selv sit tilbage-stryg
      const release = overlay(() => { release(); d.close(); });
      d.addEventListener('close', release);
    }
    if (list.some((m) => m.removedNodes.length)) settle();
  }).observe(document.body, { childList: true });

  // --- Følg med i det, der sker ---
  const changes = new MutationObserver(() => { sync(); syncFilled(); if (side.open) paintSide(); });
  changes.observe(box, { childList: true });
  changes.observe($('chat-thread-list'), { childList: true });
  changes.observe($('app-shell'), { attributes: true, attributeFilter: ['class'] });
  document.querySelectorAll('.main > .view').forEach((v) => changes.observe(v, { attributes: true, attributeFilter: ['class'] }));
  new MutationObserver(paintTop).observe(input, { attributes: true, attributeFilter: ['placeholder'] });
  $('chat-project-sel').addEventListener('change', syncSoon);
  phone.addEventListener('change', sync);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) syncSoon(); });
  window.__every(() => { if (!document.hidden && shown === 'home') paintHome(); }, 30000);
  // Hilsenen glider på plads, når tastaturet kommer frem eller går væk
  const helloBox = home.firstElementChild;
  let helloTop = 0, helloAnim = null;
  new ResizeObserver(() => {
    helloAnim?.cancel();
    const top = helloBox.offsetTop;
    if (helloTop && top && Math.abs(top - helloTop) > 20 && shown === 'home') helloAnim = helloBox.animate(calm.matches ? [] : [{ transform: `translateY(${helloTop - top}px)` }, { transform: 'none' }], { duration: 280, easing: EASE });
    helloTop = top;
  }).observe(home);
  document.addEventListener('touchstart', () => {}, { passive: true }); // giver :active på iPhone

  window.__mobile = { repaint: () => { sideKey = ''; sync(); if (side.open) paintSide(); }, icon: svg, go, openPage, home: () => { go('chat'); window.__closeChat(); setProject(''); }, sheet, openChat, card, layer: overlay, newChat, back: goBack, closeAll };
  paintChip();
  watchPanes();
  sync();
})();
