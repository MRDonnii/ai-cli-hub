// "Agenter i gang": alle, der arbejder lige nu, på tværs af samtalerne. På computeren et felt i højre side, på telefonen et ark fra menuen.
// Tallet på knappen kommer med samtalelisten. Selve listen hentes kun, mens den er åben og siden kan ses.
(() => {
  const ui = window.__ui, S = window.__chatState, story = window.__story;
  const shell = document.getElementById('app-shell');
  if (!ui || !S || !story || !shell) return;
  const { el } = ui;
  const roomy = matchMedia('(min-width:1181px)'); // ellers ligger feltet oven på samtalen
  const KEY = 'aihub_agenter';
  const recall = () => { try { return localStorage.getItem(KEY) === '1'; } catch { return false; } };
  const remember = (on) => { try { localStorage.setItem(KEY, on ? '1' : ''); } catch {} };
  const PEOPLE = '<svg aria-hidden="true" viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><rect x="5" y="8" width="14" height="10.500" rx="3"/><path d="M12 8V4.800M9.500 12.500v1.200M14.500 12.500v1.200M2.800 12v3M21.200 12v3"/></svg>';

  let n = null; // null: hubben har ikke sagt det (fx fordi man er gæst), og så er der ingen knap
  let chats = null, sig = '', skew = 0, trouble = '';
  let list = null, sheet = null; // der, hvor listen står lige nu
  const setText = (node, text) => { if (node.textContent !== text) node.textContent = text; };

  // --- Knapperne på computeren ---
  const knobs = ['.chat-controls', '.topbar'].map((where) => {
    const b = el('button', 'sh-icon ag-knob');
    b.type = 'button';
    b.hidden = true;
    b.innerHTML = PEOPLE;
    b.append(el('b', ''));
    b.addEventListener('click', () => (panel.hidden ? open(true) : close(true)));
    const row = document.querySelector(where);
    const before = where === '.chat-controls' && document.getElementById('chat-git-toggle');
    if (before && before.parentNode === row) before.before(b); else row?.append(b);
    return b;
  });
  const words = () => (n ? `${n} ${n === 1 ? 'agent' : 'agenter'} i gang` : 'Ingen agenter i gang');
  function paintKnobs() {
    document.documentElement.classList.toggle('ag-open', !panel.hidden);
    document.documentElement.classList.toggle('ag-ready', n !== null);
    for (const b of knobs) {
      b.hidden = n === null;
      setText(b.lastChild, n ? String(n) : '');
      b.classList.toggle('on', Boolean(n));
      b.setAttribute('aria-expanded', String(!panel.hidden));
      b.title = `${words()}. ${panel.hidden ? 'Vis' : 'Skjul'} listen`;
      b.setAttribute('aria-label', b.title);
    }
  }
  function count(next) {
    next = typeof next === 'number' ? next : null;
    if (next === n) return;
    const first = n === null;
    n = next;
    if (n === null) { close(); sheet?.close(); } else if (first && recall() && roomy.matches) open();
    paintKnobs();
    dispatchEvent(new Event('aihub-agenter')); // telefonens menu viser tallet
  }

  // --- Feltet i højre side ---
  const box = el('div', 'ag-list');
  const panel = el('aside', 'ag-panel', el('div', 'ag-top', el('h2', '', 'Agenter i gang'), ui.round('Luk', 'close', () => close(true))), box);
  panel.hidden = true;
  panel.setAttribute('aria-label', 'Agenter i gang');
  shell.append(panel);
  function open(chosen) {
    if (n === null || ui.phone.matches) return;
    panel.hidden = false;
    if (chosen && roomy.matches) remember(true);
    show(box);
    paintKnobs();
  }
  function close(chosen) {
    if (chosen && roomy.matches) remember(false);
    if (panel.hidden) return;
    const inside = panel.contains(document.activeElement);
    panel.hidden = true;
    if (list === box) list = null;
    paintKnobs();
    if (inside) knobs.find((b) => b.offsetParent)?.focus();
  }
  panel.addEventListener('keydown', (e) => { if (e.key === 'Escape') { e.stopPropagation(); close(true); } });
  const refit = () => {
    if (ui.phone.matches || !roomy.matches) close();
    else if (recall()) open();
  };
  roomy.addEventListener('change', refit);
  ui.phone.addEventListener('change', refit);

  // --- Arket på telefonen ---
  function openSheet() {
    if (n === null) return;
    const body = el('div', 'ag-list');
    sheet = ui.sheet({ title: 'Agenter i gang', body, onClose: () => { sheet = null; if (list === body) list = null; } });
    show(body);
  }

  function show(where) {
    list = where;
    draw();
    load();
  }

  // --- Listen ---
  const color = (id) => (S.catalog?.providers || []).find((p) => p.id === id)?.color || 'var(--accent)';
  const modelName = (provider, id) => {
    const name = id && id !== '<synthetic>' ? window.__modelName?.(provider, id) || id : '';
    return name.replace(/^gpt-([\d.]+)-?(.*)$/i, (_, v, x) => `GPT-${v} ${x}`.trim()).replace(/(^| )[a-zæøå]/g, (c) => c.toUpperCase());
  };
  function who(a, chat) {
    const model = modelName(a.provider || chat.provider, a.model);
    if (a.kind === 'helper') return [a.lead ? 'Hold' : 'Hjælper', model];
    const agent = ui.agentName(a.provider);
    return a.role ? [a.role, agent] : [agent, model];
  }
  function doing(a) {
    if (a.wait) return 'Venter på sin tur';
    const now = a.step ? story.now(a.step) : a.say || 'Tænker';
    return a.kind === 'helper' && a.name ? `${a.name}: ${now[0].toLowerCase()}${now.slice(1)}` : now;
  }
  function since(a) {
    if (!a.since) return '';
    const s = Math.max(0, Math.round(Date.now() / 1000 + skew - a.since)), m = Math.floor(s / 60);
    return s < 60 ? `${s} sek.` : m < 60 ? `${m} min.` : `${Math.floor(m / 60)} t. ${m % 60} min.`;
  }
  function openChat(id) {
    sheet?.close();
    if (!roomy.matches) close();
    if (ui.phone.matches && window.__mobile) return window.__mobile.openChat(id);
    document.querySelector('.nav-item[data-view="chat"]')?.click();
    return window.__openChat(id);
  }
  const stop = (label, chat, task) => {
    const b = ui.round(label, 'stop', async () => {
      await ui.api(`/api/chats/${chat.id}/stop`, { task: task || '' });
      ui.toast('Stoppet');
      await load();
    });
    b.classList.add('ag-stop');
    return b;
  };
  function line(a, chat) {
    const top = el('span', 'ag-who', el('b', ''), el('span', ''), el('time', ''));
    const node = el('div', `ag-line ag-${a.kind}${a.wait ? ' wait' : ''}`, el('i', 'ag-dot'), el('div', 'ag-text', top, el('span', 'ag-do', '')),
      a.task && chat.stop ? stop(`Stop hjælperen: ${a.name}`, chat, a.task) : null);
    node.firstChild.style.setProperty('--agent', color(a.provider || chat.provider));
    return node;
  }
  function card(chat) {
    const title = chat.title && chat.title !== 'Ny opgave' ? chat.title : 'Ny samtale';
    const name = el(chat.id ? 'button' : 'span', 'ag-name', title);
    if (chat.id) { name.type = 'button'; name.title = title; }
    const node = el('section', 'ag-card', el('div', 'ag-head', name, chat.stop ? stop(`Stop: ${title}`, chat) : null),
      ...chat.agents.map((a) => line(a, chat)), el('p', 'ag-note', ''), el('p', 'ag-note', ''));
    // Hele kortet kan trykkes på. Navnet er knappen for tastatur og skærmlæser.
    if (chat.id) { node.classList.add('tap'); node.addEventListener('click', (e) => { if (!e.target.closest('.ag-stop')) openChat(chat.id); }); }
    return node;
  }
  // Teksterne skiftes på stedet, så intet hopper under musen eller fingeren
  function fill(node, chat) {
    node.classList.toggle('here', Boolean(chat.id) && chat.id === S.activeChatId && !ui.phone.matches);
    node.querySelectorAll('.ag-line').forEach((l, i) => {
      const a = chat.agents[i], [name, more] = who(a, chat), top = l.querySelector('.ag-who').children, now = doing(a);
      setText(top[0], name);
      setText(top[1], more);
      setText(top[2], since(a));
      setText(l.querySelector('.ag-do'), now);
      l.querySelector('.ag-do').title = now;
    });
    const [out, queue] = node.querySelectorAll('.ag-note');
    const q = chat.queued, text = chat.next?.text;
    setText(out, chat.outside && chat.agents.length ? 'Kører uden for hubben og kan kun stoppes dér' : '');
    setText(queue, !q ? '' : `${chat.next?.error ? 'Kunne ikke sendes' : q === 1 ? '1 besked i kø' : `${q} beskeder i kø`}${text ? `: ${text}` : ''}`);
  }
  const shape = (c) => JSON.stringify([c.title, c.stop, c.provider, c.agents.map((a) => [a.kind, a.provider, a.wait, a.task, a.kind === 'helper' && a.name])]);
  function draw() {
    if (!list) return;
    const here = list;
    if (!chats) { ui.draw(here, `tom${trouble}`, () => (trouble ? ui.empty('info', trouble, ui.button('Prøv igen', load)) : ui.loading())); return; }
    if (!chats.length) { ui.draw(here, 'ingen', () => ui.empty('check', 'Ingen agenter arbejder lige nu.')); return; }
    if (here.__sig !== 'liste') { here.__sig = 'liste'; here.replaceChildren(); here.__cards = new Map(); }
    const old = here.__cards, cards = here.__cards = new Map();
    const nodes = [];
    chats.forEach((c, i) => {
      const key = c.id || c.key, now = shape(c);
      const kept = old.get(key), one = kept?.shape === now ? kept : { shape: now, node: card(c) };
      cards.set(key, one);
      fill(one.node, c);
      if (!c.agents.length && (i === 0 || chats[i - 1].agents.length)) nodes.push(here.__wait ||= el('h3', 'ag-h', 'Venter'));
      nodes.push(one.node);
    });
    [...here.children].forEach((x) => { if (!nodes.includes(x)) x.remove(); });
    nodes.forEach((x, i) => { if (here.children[i] !== x) here.insertBefore(x, here.children[i] || null); });
  }

  // --- Holdes frisk, men kun mens nogen ser på den ---
  let asking = false;
  async function load() {
    if (!list || asking || document.hidden) return;
    asking = true;
    try {
      const d = await ui.api(`/api/working?have=${chats ? sig : ''}`);
      skew = d.now - Date.now() / 1000;
      sig = d.sig;
      trouble = '';
      if (d.chats) chats = d.chats;
      count(d.n);
    } catch (err) {
      trouble = err.message;
      chats = null; // en gammel liste ville se ud, som om de stadig arbejder
    } finally { asking = false; }
    draw();
  }
  setInterval(load, 2000);
  setInterval(() => { if (list && chats && !document.hidden) draw(); }, 1000);
  document.addEventListener('visibilitychange', load);

  window.__agenter = { count, open: openSheet, words, get n() { return n; } };
  if (window.__working !== undefined) count(window.__working);
})();
