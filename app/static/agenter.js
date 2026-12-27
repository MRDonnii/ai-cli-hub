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

  let n = null, warn = 0; // null: hubben har ikke sagt det (fx fordi man er gæst), og så er der ingen knap
  let chats = null, watchAlerts = [], sig = '', skew = 0, trouble = '';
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
  const words = () => {
    const base = n ? `${n} ${n === 1 ? 'agent' : 'agenter'} i gang` : 'Ingen agenter i gang';
    return warn ? `${base} · ${warn} kræver opsyn` : base;
  };
  function paintKnobs() {
    document.documentElement.classList.toggle('ag-open', !panel.hidden);
    document.documentElement.classList.toggle('ag-ready', n !== null);
    for (const b of knobs) {
      b.hidden = n === null;
      setText(b.lastChild, n ? String(n) : warn ? '!' : '');
      b.classList.toggle('on', Boolean(n));
      b.classList.toggle('warn', Boolean(warn));
      b.setAttribute('aria-expanded', String(!panel.hidden));
      b.title = `${words()}. ${panel.hidden ? 'Vis' : 'Skjul'} listen`;
      b.setAttribute('aria-label', b.title);
    }
  }
  function count(next, nextWarn) {
    next = typeof next === 'number' ? next : null;
    const w = typeof nextWarn === 'number' ? nextWarn : warn;
    if (next === n && w === warn) return;
    const first = n === null;
    n = next;
    warn = w;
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
  shell.classList.add('has-ag-panel');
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
    if (a.other) return [ui.agentName(a.provider), model]; // fra en anden udbyder
    if (a.kind === 'helper') return [window.__raa(a.name) || (a.lead ? 'Hold' : 'Hjælper'), a.lead ? 'Hold' : model];
    const agent = ui.agentName(a.provider);
    return a.role ? [a.role, agent] : [agent, model];
  }
  const doing = (a) => (a.other && a.name ? `${window.__raa(a.name)} · ${step(a)}` : step(a)); // det, den er sat til, og det, den gør lige nu
  // Hubbens egne ord oversættes. Det, agenten selv har skrevet, gør ikke
  const told = (s) => (/^(Tænker|Går i gang|Styrer \d+ agent(er)?)$/.test(s || '') ? s : window.__raa(s));
  function step(a) {
    if (a.wait) return 'Venter på sin tur';
    if (a.done) return ['Færdig', progress(a)].filter(Boolean).join(' · ');
    if (a.lead) return [window.__raa(a.about), told(a.say)].filter(Boolean).join(' · ');
    if (a.stalled) return `Har stået stille i ${long((Date.now() / 1000 + skew) - (a.quiet || 0))}`;
    const now = a.step ? story.now(a.step) : told(a.say) || 'Tænker', quiet = a.at ? Date.now() / 1000 + skew - a.at : 0;
    const doingNow = quiet < 120 ? now : `${now} · i ${long(a.at)}`; // så man kan se, om den er i gang med noget langt
    return [doingNow, progress(a)].filter(Boolean).join(' · ');
  }
  const progress = (a) => [a.plan || (a.steps ? `${a.steps} trin` : ''), used(a.tokens)].filter(Boolean).join(' · '); // hvor langt den er nået, når den skriver det ned
  const one = (x) => x.toLocaleString('da-DK', { maximumFractionDigits: 1 });
  const used = (t) => (!t ? '' : t < 1000 ? `${t} tokens` : t < 1e6 ? `${Math.round(t / 1000)}k tokens` : `${one(t / 1e6)} mio. tokens`);
  const since = (a) => (a.since ? long(a.since, a.done ? a.at : 0) : ''); // en færdig tæller ikke videre
  function long(from, to) {
    const s = Math.max(0, Math.round((to || Date.now() / 1000 + skew) - from)), m = Math.floor(s / 60);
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
    const node = el('div', `ag-line ag-${a.kind}${a.wait ? ' wait' : ''}${a.ask ? ' ask' : ''}${a.stalled ? ' stalled' : ''}${a.done ? ' done' : ''}`, el('i', 'ag-dot'), el('div', 'ag-text', top, el('span', 'ag-do', '')),
      a.task && chat.stop ? stop(`Stop hjælperen: ${a.other ? ui.agentName(a.provider) : a.name}`, chat, a.task) : null);
    node.firstChild.style.setProperty('--agent', color(a.provider || chat.provider));
    return node;
  }
  async function runWatchAction(act) {
    if (act.id === 'open_accounts') { sheet?.close(); ui.open('accounts'); return; }
    if (act.id === 'open_usage') { sheet?.close(); ui.open('usage'); return; }
    const res = await ui.api('/api/watch/action', {
      action: act.id, chat_id: act.chat_id || '', message_id: act.message_id || '', task_id: act.task_id || '',
      provider: act.provider || '', model: act.model || '', effort: act.effort || '',
    });
    if (res?.message) ui.toast(res.message);
    await load();
    window.__renderThreads?.();
  }
  function watchBtns(actions) {
    if (!actions?.length) return null;
    return el('div', 'ag-acts', ...actions.map((a) => {
      const b = ui.button(a.label, async (e) => {
        e?.stopPropagation?.();
        await runWatchAction(a);
      }, { cls: 'ag-act' });
      b.addEventListener('click', (e) => e.stopPropagation());
      return b;
    }));
  }
  function alertCard(a) {
    const title = a.title && a.title !== 'Ny opgave' ? window.__raa(a.title) : 'Ny samtale';
    const dotCls = a.kind === 'stalled' || a.kind === 'paused' ? 'warn' : 'err';
    const name = el(a.chat_id ? 'button' : 'span', 'ag-name', title);
    if (a.chat_id) { name.type = 'button'; name.title = title; }
    const node = el(
      'section',
      `ag-card ag-alert${a.chat_id ? ' tap' : ''}`,
      el('div', 'ag-head', el('i', `ag-alert-dot ${dotCls}`), name),
      el('p', 'ag-alert-line', window.__raa(a.line)),
      watchBtns(a.actions),
    );
    if (a.chat_id) node.addEventListener('click', (e) => { if (!e.target.closest('.ag-acts, button.u-btn')) openChat(a.chat_id); });
    return node;
  }
  function card(chat) {
    const title = chat.title && chat.title !== 'Ny opgave' ? window.__raa(chat.title) : 'Ny samtale';
    const name = el(chat.id ? 'button' : 'span', 'ag-name', title);
    if (chat.id) { name.type = 'button'; name.title = title; }
    const stalledActs = chat.stalled && chat.stop && chat.id ? watchBtns([{ id: 'restart', label: 'Stop og prøv igen', chat_id: chat.id }]) : null;
    const node = el('section', `ag-card${chat.stalled ? ' stalled' : ''}`, el('div', 'ag-head', name, chat.stop ? stop(`Stop: ${title}`, chat) : null), el('p', 'ag-asked', ''),
      ...chat.agents.map((a) => line(a, chat)), stalledActs, el('p', 'ag-note', ''), el('p', 'ag-note', ''));
    // Hele kortet kan trykkes på. Navnet er knappen for tastatur og skærmlæser.
    if (chat.id) { node.classList.add('tap'); node.addEventListener('click', (e) => { if (!e.target.closest('.ag-stop, .ag-acts, .ag-steps, button.u-btn')) openChat(chat.id); }); }
    return node;
  }
  // Teksterne skiftes på stedet, så intet hopper under musen eller fingeren
  function fillLine(l, a, chat) {
    const [name, more] = who(a, chat), top = l.querySelector('.ag-who').children, now = doing(a);
    setText(top[0], name);
    setText(top[1], more);
    setText(top[2], since(a));
    setText(l.querySelector('.ag-do'), now);
    l.querySelector('.ag-do').title = now;
    fillSteps(l.querySelector('.ag-text'), a);
  }
  // De seneste trin kan foldes ud. Feltet bliver stående, så det ikke klapper sammen ved hver opdatering.
  function fillSteps(box, a) {
    const steps = (a.recent_steps || []).slice(-3).map((x) => story.now(x)).filter(Boolean);
    let fold = box.querySelector('.ag-steps');
    if (!steps.length || a.done) { fold?.remove(); return; }
    if (!fold) box.append(fold = el('details', 'ag-steps', el('summary', '', 'Seneste trin'), el('ol', '')));
    const sig = steps.join('\n');
    if (fold.dataset.sig !== sig) { fold.dataset.sig = sig; fold.lastChild.replaceChildren(...steps.map((t) => el('li', '', t))); }
  }
  function fill(node, chat) {
    node.classList.toggle('here', Boolean(chat.id) && chat.id === S.activeChatId && !ui.phone.matches);
    node.querySelectorAll('.ag-line').forEach((l, i) => fillLine(l, chat.agents[i], chat));
    const [out, queue] = node.querySelectorAll('.ag-note');
    const asked = node.querySelector('.ag-asked');
    setText(asked, chat.asked && chat.asked !== chat.title ? `Opgaven: ${chat.asked}` : '');
    asked.title = window.__raa(chat.asked) || '';
    const q = chat.queued, text = chat.next?.text;
    setText(out, chat.outside && chat.agents.length ? 'Kører uden for hubben og kan kun stoppes dér' : '');
    setText(queue, !q ? '' : `${chat.next?.error ? 'Kunne ikke sendes' : chat.next?.hold ? 'Køen er på pause' : q === 1 ? '1 besked i kø' : `${q} beskeder i kø`}${text ? `: ${text}` : ''}`);
  }
  const shape = (c) => JSON.stringify([c.title, c.stop, c.stalled, c.provider, c.agents.map((a) => [a.kind, a.provider, a.wait, a.ask, a.stalled, a.done, a.task, a.kind === 'helper' && a.name])]);
  function draw() {
    if (!list) return;
    const here = list;
    const extraAlerts = (watchAlerts || []).filter((a) => a.kind !== 'stalled'); // hængere vises direkte på selve kortet ovenfor
    if (!chats) { ui.draw(here, `tom${trouble}`, () => (trouble ? ui.empty('info', trouble, ui.button('Prøv igen', load)) : ui.loading())); return; }
    if (!chats.length && !extraAlerts.length) { ui.draw(here, 'ingen', () => ui.empty('check', 'Ingen agenter arbejder lige nu.')); return; }
    if (here.__sig !== 'liste') { here.__sig = 'liste'; here.replaceChildren(); here.__cards = new Map(); here.__alerts = new Map(); }
    const old = here.__cards, cards = here.__cards = new Map();
    const oldA = here.__alerts || new Map(), nextA = here.__alerts = new Map();
    const nodes = [];
    chats.forEach((c, i) => {
      const key = c.id || c.key, now = shape(c);
      const kept = old.get(key), one = kept?.shape === now ? kept : { shape: now, node: card(c) };
      cards.set(key, one);
      fill(one.node, c);
      if (!c.agents.length && (i === 0 || chats[i - 1].agents.length)) nodes.push(here.__wait ||= el('h3', 'ag-h', 'Venter'));
      nodes.push(one.node);
    });
    if (extraAlerts.length) {
      nodes.push(here.__watchH ||= el('h3', 'ag-h', 'Opsyn'));
      extraAlerts.forEach((a) => {
        const key = a.key, now = JSON.stringify(a);
        const kept = oldA.get(key), one = kept?.shape === now ? kept : { shape: now, node: alertCard(a) };
        nextA.set(key, one);
        nodes.push(one.node);
      });
    }
    [...here.children].forEach((x) => { if (!nodes.includes(x)) x.remove(); });
    nodes.forEach((x, i) => { if (here.children[i] !== x) here.insertBefore(x, here.children[i] || null); });
  }

  // --- Hjælperne i den åbne samtale. De står i selve samtalen og kan stoppes hver for sig ---
  const working = () => n !== null && S.activeChatId && (window.__atWork?.[S.activeChatId] || 0) > 0;
  const mine = () => (working() && chats?.find((c) => c.id === S.activeChatId)) || null;
  const crewOf = (c) => (c ? c.agents.filter((a) => a.kind === 'helper') : []);
  const crewNode = el('div', 'ag-here', el('h3', 'ag-h', ''), el('div', ''));
  let crewFor = '';
  const row = () => (crewOf(mine()).length ? { key: 'crew', cls: 'crew', html: '<div class="ag-slot"></div>' } : null);
  function fillCrew() {
    const slot = document.querySelector('.msg-row.crew .ag-slot');
    if (!slot) return;
    const c = mine(), crew = crewOf(c);
    if (!crew.length) return;
    const now = JSON.stringify([c.id, c.stop, crew.map((a) => [a.task, a.name, a.wait, a.done])]);
    if (now !== crewFor) { crewFor = now; crewNode.lastChild.replaceChildren(...crew.map((a) => line(a, c))); }
    const done = crew.filter((a) => a.done).length, busy = crew.length - done;
    const at = busy === 1 ? '1 hjælper arbejder' : `${busy} hjælpere arbejder`;
    setText(crewNode.firstChild, !done ? at : busy ? `${at} · ${done} færdige` : `Alle ${done} hjælpere er færdige`);
    [...crewNode.lastChild.children].forEach((l, i) => fillLine(l, crew[i], c));
    if (crewNode.parentNode !== slot) slot.replaceChildren(crewNode);
  }
  let crewShown = false;
  function drawCrew() {
    const on = Boolean(row());
    if (on !== crewShown || (on && !document.querySelector('.msg-row.crew'))) { crewShown = on; window.__repaint?.(); } else fillCrew();
  }

  // --- Linjen over listen: den seneste udgivelse på GitHub (kun hvis hubben har slået det til) ---
  let udgivelse = null;
  function drawRelease() {
    if (!list || !list.parentNode) return;
    let line = document.getElementById('ag-udgivelse');
    if (!udgivelse) { line?.remove(); return; }
    if (!line) {
      line = el('a', '');
      line.id = 'ag-udgivelse';
      line.target = '_blank';
      line.rel = 'noopener';
      line.style.cssText = 'display:block;padding:8px 12px;margin:0 0 8px;font-size:14px;border-radius:10px;background:var(--surface-2,rgba(127,127,127,.12));color:inherit;text-decoration:none;';
      list.parentNode.insertBefore(line, list);
    }
    const state = udgivelse.status !== 'completed' ? 'bygger' : (udgivelse.resultat === 'success' ? 'klar' : 'fejlet');
    line.textContent = `Udgivelse: ${udgivelse.titel} — ${state}`;
    line.href = /^https?:\/\//i.test(udgivelse.url || '') ? udgivelse.url : '#';
  }

  // --- Holdes frisk, men kun mens nogen ser på den ---
  let asking = false, missed = 0;
  async function load() {
    if (!(list || working()) || asking || document.hidden) { if (crewShown && !working()) drawCrew(); return; }
    asking = true;
    try {
      const d = await ui.api(`/api/working?have=${chats ? sig : ''}`);
      skew = d.now - Date.now() / 1000;
      sig = d.sig;
      trouble = '';
      missed = 0;
      if (d.chats) chats = d.chats;
      if (d.alerts) watchAlerts = d.alerts;
      udgivelse = d.udgivelse || null;
      drawRelease();
      count(d.n, d.watch_n);
    } catch (err) {
      trouble = err.message;
      if (++missed >= 3) chats = null; // en gammel liste ville se ud, som om de stadig arbejder, men ét svigt rydder den ikke
    } finally { asking = false; }
    draw();
    drawCrew();
  }
  window.__every(load, 2000, { awake: true });
  window.__every(() => { if (document.hidden || !chats) return; if (list) draw(); if (crewShown) fillCrew(); }, 1000);
  document.addEventListener('visibilitychange', load);

  // --- Mærket over skrivefeltet: Ultracode er slået til, og hvor mange der arbejder i den åbne samtale ---
  const badge = el('button', 'ag-mark', el('i', 'ag-dot'), el('b', ''), el('span', ''));
  badge.type = 'button';
  badge.hidden = true;
  badge.addEventListener('mousedown', (e) => e.preventDefault()); // ellers folder skrivefeltet sig ud og flytter mærket væk under fingeren
  badge.addEventListener('click', () => (ui.phone.matches ? openSheet() : open(true)));
  document.querySelector('.composer-shell')?.before(badge);
  function mark() {
    const sel = document.getElementById('chat-ultracode'), size = sel && !sel.disabled && (S.ultraSizes || []).find(([id]) => id === sel.value);
    const at = window.__atWork?.[S.activeChatId] || 0, busy = at > 1 || (size && at === 1);
    badge.hidden = n === null || !(size || busy);
    badge.classList.toggle('on', Boolean(busy));
    setText(badge.children[1], size ? 'Ultracode' : '');
    setText(badge.lastChild, busy ? `${at} ${at === 1 ? 'agent' : 'agenter'} arbejder` : size ? (size[0] === 'unrestricted' ? 'Så mange agenter der er brug for' : `${size[2]} agenter`) : '');
    badge.title = 'Vis agenter i gang';
  }

  window.__agenter = { count, mark, row, fill: fillCrew, open: openSheet, show: () => (ui.phone.matches ? openSheet() : open(true)), words, get n() { return n; }, get warn() { return warn; } };
  if (window.__working !== undefined) count(window.__working, window.__watchCount);
  mark();
})();
