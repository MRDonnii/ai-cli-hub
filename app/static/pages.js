// Siderne Code, Projekter og Visninger. Telefonen lægger dem i sin egen ramme med window.__pages.show(navn, element),
// og på computeren får de hver deres punkt i venstre side.
(() => {
  const S = window.__chatState;
  if (!S) return;
  const $ = (id) => document.getElementById(id);
  const calm = matchMedia('(prefers-reduced-motion:reduce)');
  const EASE = 'cubic-bezier(.32,.72,0,1)';

  const PATHS = {
    ny: '<path d="M12 5v14M5 12h14"/>',
    tilbage: '<path d="m14.5 5.5-6.5 6.5 6.5 6.5"/>',
    frem: '<path d="m9.5 5.5 6.5 6.5-6.5 6.5"/>',
    ned: '<path d="m6 9.5 6 6 6-6"/>',
    op: '<path d="M12 19V5.5M6 11l6-6 6 6"/>',
    mere: '<circle cx="5.5" cy="12" r="1"/><circle cx="12" cy="12" r="1"/><circle cx="18.5" cy="12" r="1"/>',
    luk: '<path d="m6 6 12 12M18 6 6 18"/>',
    side: '<rect x="3.5" y="4.5" width="17" height="15" rx="2.5"/><path d="M9.5 4.5v15"/>',
    soeg: '<circle cx="11" cy="11" r="6.5"/><path d="m20 20-4.2-4.2"/>',
    ja: '<path d="m5.5 12.5 4.2 4.2 8.8-9.2"/>',
    naal: '<path d="M9 4h6l-.8 6 3.3 3.3V15h-11v-1.7L9.8 10zM12 15v5"/>',
    ret: '<path d="m4.5 19.5.9-4L16 4.9a1.8 1.8 0 0 1 2.6 0l.5.5a1.8 1.8 0 0 1 0 2.6L8.5 18.6z"/>',
    arkiv: '<path d="M4 5h16v4H4zM5.5 9v10h13V9M10 13h4"/>',
    slet: '<path d="M4.5 7h15M9.5 7V4.8h5V7M6.5 7l.9 12.2h9.2L17.5 7M10.3 10.5v5.2M13.7 10.5v5.2"/>',
    kopi: '<rect x="8.5" y="8.5" width="11" height="11" rx="2.5"/><path d="M15.5 8.5V7A2.5 2.5 0 0 0 13 4.5H7A2.5 2.5 0 0 0 4.5 7v6A2.5 2.5 0 0 0 7 15.5h1.5"/>',
    hent: '<path d="M12 4.5v11M7 11l5 4.7L17 11M5 19.5h14"/>',
    ud: '<path d="M9 5H6.5A2 2 0 0 0 4.5 7v10.5a2 2 0 0 0 2 2H17a2 2 0 0 0 2-2V15M13 4.5h6.5V11M19 5l-8 8"/>',
    kode: '<path d="m8.5 8-4 4 4 4M15.5 8l4 4-4 4"/>',
    samtale: '<path d="M12 4.5c4.4 0 8 3 8 6.9s-3.6 6.9-8 6.9c-.9 0-1.8-.1-2.6-.4L5 19.5l1-3.3a6.5 6.5 0 0 1-2-4.8c0-3.9 3.6-6.9 8-6.9z"/>',
    code: '<rect x="4" y="4.5" width="16" height="15" rx="3.5"/><path d="m10 9.5-2.5 2.5 2.5 2.5M14 9.5l2.5 2.5-2.5 2.5"/>',
    projekt: '<path d="M8.5 4.5h7M6.5 7.7h11"/><path d="M5.6 11h12.8a1.3 1.3 0 0 1 1.3 1.5l-.9 5.4a2 2 0 0 1-2 1.6H7.2a2 2 0 0 1-2-1.6l-.9-5.4A1.3 1.3 0 0 1 5.6 11z"/>',
    visninger: '<path d="M14.5 7.5 9 8.4a2 2 0 0 0-1.7 2.3l.9 6"/><rect x="10.2" y="5" width="9.8" height="12" rx="2.2" transform="rotate(8 15 11)"/><path d="m7.3 9.7-1.8.5A2 2 0 0 0 4.1 12.6l1.6 5.7a2 2 0 0 0 2.4 1.4l3.9-1.1"/>',
    mappe: '<path d="M3.5 7.5a2 2 0 0 1 2-2h4l2 2.5h7a2 2 0 0 1 2 2v7a2 2 0 0 1-2 2h-13a2 2 0 0 1-2-2z"/>',
    fil: '<path d="M7 3.8h6.5l4.5 4.5v10a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V5.8a2 2 0 0 1 2-2z"/><path d="M13.3 4v4.5h4.5"/>',
    billede: '<rect x="4" y="4.5" width="16" height="15" rx="3"/><circle cx="9" cy="9.8" r="1.4"/><path d="m4.5 17 4.7-4.3 3.3 3 2.7-2.4 4.3 3.9"/>',
    diagram: '<rect x="8.5" y="4" width="7" height="5" rx="1.5"/><rect x="3.5" y="15" width="7" height="5" rx="1.5"/><rect x="13.5" y="15" width="7" height="5" rx="1.5"/><path d="M12 9v3M7 15v-1.5A1.5 1.5 0 0 1 8.5 12h7a1.5 1.5 0 0 1 1.5 1.5V15"/>',
  };
  function svg(name, size = 20) {
    const s = document.createElement('span');
    s.className = 'pg-ic';
    s.innerHTML = `<svg aria-hidden="true" viewBox="0 0 24 24" width="${size}" height="${size}" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round">${PATHS[name]}</svg>`;
    return s;
  }
  function h(tag, cls, ...kids) {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    n.append(...kids.filter((k) => k != null));
    return n;
  }
  function button(cls, label, icon, run) {
    const b = h('button', cls, icon ? svg(icon) : null);
    b.type = 'button';
    if (/pg-round|sh-icon/.test(cls)) { b.setAttribute('aria-label', label); b.title = label; } else b.append(h('span', '', label));
    if (run) b.addEventListener('click', run);
    return b;
  }
  const set = (n, text) => { if (n.textContent !== text) n.textContent = text; };
  async function api(path, method = 'GET', body, extra) {
    const r = await fetch(path, { method, headers: body ? { 'Content-Type': 'application/json' } : {}, body: body ? JSON.stringify(body) : undefined, ...extra });
    if (r.status === 401) window.__showLogin?.();
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(data.detail || `HTTP ${r.status}`);
    return data;
  }

  // --- Fælles viden om samtaler og projekter ---
  const AGENTS = [[/^claude/, 'Claude'], [/^codex/, 'ChatGPT'], [/^(agy|anti)/, 'Gemini'], [/^ollama/, 'Ollama']];
  const agentOf = (c) => AGENTS.find(([r]) => r.test(c.by || ''))?.[1] || 'Andre';
  const projectOf = (c) => S.chatProjects.find((p) => p.id === c.project_id);
  const running = (c) => Boolean(c.running || S.activeRuns[c.id] || S.streamingChats.has(c.id));
  const unread = (c) => S.unreadChatIds.has(c.id) && c.id !== S.activeChatId;
  const WEEK = 7 * 86400;
  const atWork = (c) => running(c) || c.behind > 0; // svaret er færdigt, men hjælperne arbejder videre
  const asks = (c) => (c.ask ? c.ask.text : !running(c) && c.question && Date.now() / 1000 - c.updated_at < WEEK ? c.question : '');
  const waits = (c) => Boolean(c.ask) || !running(c) && Boolean(asks(c) || unread(c));
  const used = (c) => c.message_count || c.queued || running(c);
  const midnight = () => new Date().setHours(0, 0, 0, 0) / 1000;
  function ago(t) {
    const s = Date.now() / 1000 - t, d = new Date(t * 1000), day = midnight();
    if (s < 60) return 'lige nu';
    if (s < 3600) return `${Math.floor(s / 60)} min.`;
    if (t >= day) return `${Math.floor(s / 3600)} t.`;
    if (t >= day - 86400) return 'i går';
    if (t >= day - 6 * 86400) return d.toLocaleDateString('da-DK', { weekday: 'long' });
    return d.toLocaleDateString('da-DK', { day: 'numeric', month: 'short', ...(d.getFullYear() !== new Date().getFullYear() && { year: 'numeric' }) });
  }

  const toChat = () => document.querySelector('.nav-item[data-view="chat"]')?.click();
  function openChat(id) { toChat(); return window.__openChat(id); }

  // En ny opgave bruger de samme valg som den seneste, og en tom samtale, der allerede findes, bruges igen.
  async function startTask(projectId = '', text = '') {
    const last = S.chats.find((c) => c.surface !== 'chat' && c.message_count) || {};
    const opts = {
      provider: window.__agentFor(last.provider || 'claude-primary'), model: last.model || '', effort: last.effort || 'medium', mode: last.mode || 'auto',
      cwd: S.chatProjects.find((p) => p.id === projectId)?.cwd || last.cwd || '', project_id: projectId, surface: 'agent', ultracode: S.lastUltracode,
    };
    const empty = S.chats.find((c) => !used(c) && (c.title || 'Ny opgave') === 'Ny opgave' && (c.project_id || '') === projectId);
    try {
      const { chat } = await api(empty ? `/api/chats/${empty.id}` : '/api/chats', empty ? 'PATCH' : 'POST', opts);
      await openChat(chat.id);
    } catch {
      toast('Opgaven kunne ikke startes. Prøv igen.');
      return false;
    }
    const field = $('chat-input');
    if (text) {
      field.value = text;
      field.dispatchEvent(new Event('input', { bubbles: true }));
      $('chat-send-btn').click();
    } else field.focus();
  }

  // --- Besked nederst, og sletning, der kan fortrydes ---
  let toastEl = null, toastTimer = 0;
  function closeToast() {
    clearTimeout(toastTimer);
    const t = toastEl;
    toastEl = null;
    if (t) t.animate([{ opacity: 1 }, { opacity: 0, transform: 'translate(-50%,8px)' }], { duration: calm.matches ? 0 : 180, fill: 'forwards' }).finished.then(() => t.remove(), () => t.remove());
  }
  function toast(text, action, run, ms = 5000) {
    clearTimeout(toastTimer);
    toastEl?.remove();
    toastEl = h('div', 'pg-toast', h('span', '', text), action ? button('', action, null, run) : null);
    toastEl.setAttribute('role', 'status');
    document.body.append(toastEl);
    toastTimer = setTimeout(closeToast, ms);
  }

  const leaving = new Map();
  let leaveTimer = 0;
  // Listen i venstre side tegnes også om, så det slettede forsvinder begge steder med det samme.
  const redraw = () => { $('chat-search-input')?.dispatchEvent(new Event('input', { bubbles: true })); refresh(); };
  function remove(id, what, commit) {
    leaving.set(id, commit);
    redraw();
    toast(leaving.size > 1 ? `${leaving.size} er slettet` : `${what} er slettet`, 'Fortryd', () => {
      clearTimeout(leaveTimer);
      leaving.clear(); // finishLeaving ser efter før hver enkelt, så resten bliver
      closeToast();
      redraw();
    });
    clearTimeout(leaveTimer);
    leaveTimer = setTimeout(finishLeaving, 5000);
  }
  async function finishLeaving() {
    for (const [id, commit] of [...leaving]) {
      if (leaving.get(id) !== commit) continue; // fortrudt imens
      try { await commit(); } catch { toast('Det kunne ikke slettes. Prøv igen.'); }
      if (leaving.get(id) === commit) leaving.delete(id);
    }
    redraw();
  }
  const removeChat = (c) => window.__away.remove(c);
  const removeProject = (p) => remove(p.id, 'Projektet', async (away) => {
    await api(`/api/chat-projects/${p.id}`, 'DELETE', null, { keepalive: !!away });
    S.chatProjects = S.chatProjects.filter((x) => x.id !== p.id);
  });
  // Lukkes siden, før de fem sekunder er gået, slettes der med det samme.
  window.addEventListener('pagehide', () => { clearTimeout(leaveTimer); leaving.forEach((commit) => commit(true).catch(() => {})); });

  // --- Svævende menu ---
  let menu = null;
  function closeMenu() {
    if (!menu) return;
    const { veil, back } = menu;
    menu = null;
    veil.classList.add('pg-gone');
    setTimeout(() => veil.remove(), calm.matches ? 0 : 160);
    if (back?.isConnected) back.focus({ preventScroll: true });
    refresh();
  }
  function openMenu(at, items, title) {
    const back = menu ? menu.back : document.activeElement;
    menu?.veil.remove();
    const veil = h('div', `pg-veil${at.touch ? ' pg-dim' : ''}`), card = h('div', 'pg-menu');
    card.setAttribute('role', 'menu');
    if (title) card.append(h('div', 'pg-menu-head', title));
    for (const it of items.filter(Boolean)) {
      if (it === '-') { card.append(h('hr')); continue; }
      const b = button(`pg-menu-item${it.danger ? ' pg-danger' : ''}`, it.label, it.icon, () => { if (it.more) return it.more(at); closeMenu(); it.run(); });
      b.setAttribute('role', it.on === undefined ? 'menuitem' : 'menuitemradio');
      if (it.on !== undefined) b.setAttribute('aria-checked', String(it.on));
      if (it.color) b.prepend(Object.assign(h('i', 'pg-dot'), { style: `background:${it.color}` }));
      if (it.on) b.append(svg('ja', 18));
      if (it.more) b.append(svg('frem', 16));
      card.append(b);
    }
    veil.append(card);
    document.body.append(veil);
    const w = card.offsetWidth, tall = card.offsetHeight, space = 10; // uden den lille bevægelse, menuen kommer frem med
    const x = Math.max(space, Math.min(at.x, innerWidth - w - space));
    const y = at.y + tall + space > innerHeight ? Math.max(space, Math.min(innerHeight - tall - space, (at.above ?? at.y) - tall)) : at.y;
    card.style.cssText = `left:${x}px;top:${y}px;transform-origin:${at.x - x}px ${at.y - y}px`;
    // Et langt tryk slipper oven på menuen. Først et nyt tryk uden for den lukker.
    let armed = false;
    veil.addEventListener('pointerdown', (e) => { armed = e.target === veil; });
    veil.addEventListener('click', (e) => { if (armed && e.target === veil) closeMenu(); });
    veil.addEventListener('contextmenu', (e) => e.preventDefault());
    veil.addEventListener('keydown', (e) => {
      const all = [...card.querySelectorAll('button')], i = all.indexOf(document.activeElement);
      if (e.key === 'Escape') { e.stopPropagation(); closeMenu(); }
      const step = { ArrowDown: 1, ArrowUp: -1 }[e.key];
      if (step) { e.preventDefault(); all.at((i + step) % all.length).focus(); }
      if (e.key === 'Tab') { e.preventDefault(); closeMenu(); }
    });
    menu = { veil, back };
    if (!at.touch) card.querySelector('button')?.focus({ preventScroll: true });
  }
  const under = (b) => { const r = b.getBoundingClientRect(); return { x: r.left, y: r.bottom + 6, above: r.top - 6 }; };

  // --- Lille vindue til et navn eller et nyt projekt. På telefonen er det et ark nedefra. ---
  function ask({ title, fields, ok, run }) {
    const phone = matchMedia('(max-width:820px)').matches && window.__mobile, form = h('form', 'pg-form'), msg = h('p', 'pg-ask-msg');
    msg.setAttribute('role', 'alert');
    const inputs = fields.map((f) => {
      const n = document.createElement(f.rows ? 'textarea' : 'input');
      if (f.rows) n.rows = f.rows; else n.type = f.type || 'text';
      if (f.type === 'checkbox') n.checked = f.value; else n.value = f.value || '';
      n.placeholder = f.hint || '';
      n.dataset.nodrag = '';
      form.append(h('label', f.type === 'checkbox' ? 'pg-check' : '', h('span', '', f.label, f.note ? h('small', '', f.note) : null), n));
      return n;
    });
    const go = button('pg-main', ok);
    go.type = 'submit';
    const ready = () => { go.disabled = !inputs[0].value.trim(); };
    inputs[0].addEventListener('input', ready);
    ready();
    let close;
    form.append(msg, h('div', 'pg-ask-row', button('pg-quiet', 'Annullér', null, () => close()), go));
    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      go.disabled = true;
      try { await run(...inputs.map((n) => (n.type === 'checkbox' ? n.checked : n.value.trim()))); close(); } catch (err) { set(msg, err.message || 'Det kunne ikke gemmes.'); go.disabled = false; }
    });
    if (phone) close = phone.sheet({ title, body: form }).close;
    else {
      const d = h('dialog', 'pg-ask', h('h2', '', title), form);
      d.setAttribute('aria-label', title);
      close = () => d.close();
      d.addEventListener('click', (e) => { if (e.target === d) close(); });
      d.addEventListener('close', () => d.remove());
      document.body.append(d);
      d.showModal();
    }
    inputs[0].focus();
    if (inputs[0].value) inputs[0].select();
  }
  // done får det nye projekt. Uden den åbnes projektet på siden Projekter.
  const newProject = (done) => ask({
    title: 'Nyt projekt', ok: 'Opret',
    fields: [
      { label: 'Navn', hint: 'Fx Sommerhuset' },
      { label: 'Vejledning', hint: 'Hvad skal agenterne altid vide eller huske? Du kan også skrive det senere.', rows: 3 },
      { label: 'Opret også i Claude og ChatGPT', note: 'Jeg stoler på mappen, så Claude må læse, rette og køre ting i den.', type: 'checkbox' },
    ],
    run: async (name, instructions, in_apps) => {
      const { project } = await api('/api/chat-projects', 'POST', { name, instructions, in_apps, color: '#d97757' });
      if (!S.chatProjects.some((p) => p.id === project.id)) S.chatProjects = [...S.chatProjects, project];
      if (typeof done === 'function') done(project); else pages.projects?.enter(project.id);
      redraw();
    },
  });
  const rename = (c) => ask({
    title: 'Omdøb samtalen', ok: 'Gem', fields: [{ label: 'Navn', value: c.title }],
    run: (title) => retitle(c.id, title),
  });
  function patch(id, change) {
    Object.assign(S.chats.find((c) => c.id === id) || {}, change);
    if (S.activeChat?.id === id) Object.assign(S.activeChat, change);
    redraw();
  }
  async function pin(id, pinned) {
    patch(id, { pinned });
    try { await api(`/api/chats/${id}`, 'PATCH', { pinned }); } catch { patch(id, { pinned: !pinned }); toast(pinned ? 'Samtalen kunne ikke fastgøres' : 'Samtalen kunne ikke frigøres'); }
  }
  async function retitle(id, title) {
    await api(`/api/chats/${id}`, 'PATCH', { title });
    patch(id, { title });
  }
  async function copyChat(c) {
    const text = fetch(`/api/chats/${c.id}/export`).then((r) => (r.ok ? r.text() : Promise.reject(new Error('export'))));
    try {
      // iPhone tillader kun at kopiere midt i trykket, så teksten gives som et løfte.
      if (window.ClipboardItem && navigator.clipboard?.write) await navigator.clipboard.write([new ClipboardItem({ 'text/plain': text.then((t) => new Blob([t], { type: 'text/plain' })) })]);
      else {
        const area = Object.assign(document.createElement('textarea'), { value: await text });
        document.body.append(area);
        area.select();
        const done = document.execCommand('copy');
        area.remove();
        if (!done) throw new Error('copy');
      }
      toast('Samtalen er kopieret');
    } catch { toast('Samtalen kunne ikke kopieres'); }
  }
  function moveMenu(at, c) {
    const to = (p) => ({
      label: p.id ? window.__raa(p.name) : p.name, color: p.color || 'var(--faint)', on: (c.project_id || '') === p.id,
      run: async () => {
        try { await window.__moveChatToProj(c.id, p.id); toast(p.id ? `Flyttet til ${p.name}` : 'Taget ud af projektet'); } catch { toast('Samtalen kunne ikke flyttes'); }
      },
    });
    openMenu(at, [...S.chatProjects.map(to), '-', to({ id: '', name: 'Uden projekt' })], 'Flyt til projekt');
  }
  const chatMenu = (at, c) => openMenu(at, [
    { icon: 'naal', label: c.pinned ? 'Frigør' : 'Fastgør', run: () => pin(c.id, !c.pinned) },
    { icon: 'ret', label: 'Omdøb', run: () => rename(c) },
    { icon: 'mappe', label: 'Flyt til projekt', more: () => moveMenu(at, c) },
    { icon: 'kopi', label: 'Kopiér samtalen', run: () => copyChat(c) },
    /^https:\/\/claude\.ai\//.test(c.app_url || '') && { icon: 'ud', label: 'Åbn i Claude-appen', run: () => window.open(c.app_url, '_blank', 'noopener') },
    { icon: 'hent', label: 'Hent samtalen', run: () => window.__away.save(c.id) },
    { icon: 'naal', label: 'Loft for samtalen', run: () => window.__loft.open(c.id) },
    '-',
    { icon: 'arkiv', label: 'Arkivér', run: () => window.__away.archive(c) },
    { icon: 'slet', label: 'Slet', danger: true, run: () => removeChat(c) },
  ]);

  // --- Tryk: langt tryk og højreklik giver menuen, og et stryg til venstre viser Slet ---
  const OPEN = 92;
  let swiped = null, dragging = false; // den række, der står åben, og om fingeren er midt i et stryg
  function touchable(el, { front, onMenu, onSwipe }) {
    let start = null, timer = 0, dx = 0, sliding = false, silent = false;
    const slide = (x, soft = true) => {
      front.style.transition = soft && !calm.matches ? `transform .26s ${EASE}` : 'none';
      front.style.transform = x ? `translateX(${x}px)` : '';
      el.classList.toggle('pg-open', x < 0);
    };
    el.pgClose = () => { slide(0); if (swiped === el) swiped = null; };
    const stop = () => { clearTimeout(timer); start = null; };
    const hold = (e) => { silent = true; stop(); navigator.vibrate?.(8); onMenu({ x: e.clientX, y: e.clientY, touch: true }); };
    el.addEventListener('pointerdown', (e) => {
      silent = false;
      if (swiped && swiped !== el) { swiped.pgClose(); silent = true; return; }
      if (e.pointerType === 'mouse' || e.target.closest('.pg-del')) return;
      start = { x: e.clientX, y: e.clientY, from: swiped === el ? -OPEN : 0 };
      dx = start.from;
      sliding = false;
      if (!start.from) timer = setTimeout(() => hold(e), 420);
    });
    el.addEventListener('pointermove', (e) => {
      if (!start) return;
      const mx = e.clientX - start.x, my = e.clientY - start.y;
      if (!sliding) {
        if (Math.hypot(mx, my) > 8) clearTimeout(timer);
        if (!onSwipe || Math.abs(mx) < 10 || Math.abs(mx) < Math.abs(my) * 1.3 || (mx > 0 && !start.from)) return;
        sliding = dragging = true;
        el.setPointerCapture(e.pointerId);
      }
      dx = Math.min(0, start.from + mx);
      slide(dx, false);
      el.classList.toggle('pg-far', -dx > el.clientWidth * 0.5);
    });
    const end = (e) => {
      const was = start;
      stop();
      if (!was || !sliding) return;
      silent = true;
      sliding = dragging = false;
      if (e.type === 'pointerup' && -dx > el.clientWidth * 0.5) { slide(-el.clientWidth); swiped = null; setTimeout(onSwipe, calm.matches ? 0 : 200); return; }
      const stay = -dx > OPEN * 0.6;
      slide(stay ? -OPEN : 0);
      swiped = stay ? el : null;
    };
    el.addEventListener('pointerup', end);
    el.addEventListener('pointercancel', end);
    el.addEventListener('click', (e) => {
      if (e.target.closest('.pg-del')) return;
      if (silent || swiped === el) { e.preventDefault(); e.stopPropagation(); if (!start && swiped === el && !silent) el.pgClose(); silent = false; }
    }, true);
    el.addEventListener('contextmenu', (e) => {
      e.preventDefault();
      if (menu) return; // det lange tryk har allerede åbnet den
      stop();
      if (e.pointerType === 'touch') { silent = true; onMenu({ x: e.clientX, y: e.clientY, touch: true }); } else onMenu({ x: e.clientX, y: e.clientY });
    });
  }

  document.addEventListener('pointerdown', (e) => { if (swiped && !e.target.closest('.pg-row')) swiped.pgClose(); }, true);

  // --- Lister, der opdateres uden at blinke: de samme elementer flyttes til deres nye plads ---
  function place(scroller, box, next) {
    const old = [...box.children];
    if (old.length === next.length && old.every((n, i) => n === next[i])) return;
    const move = old.length > 0 && !calm.matches;
    const top = new Map(old.map((n) => [n, n.getBoundingClientRect().top]));
    const keep = new Set(next), view = scroller.getBoundingClientRect();
    old.forEach((n) => { if (!keep.has(n)) n.remove(); });
    next.forEach((n, i) => { if (box.children[i] !== n) box.insertBefore(n, box.children[i] || null); });
    if (!old.length) return;
    const shift = (n) => (top.has(n) ? n.getBoundingClientRect().top - top.get(n) : null);
    // Læser man længere nede, bliver det, man ser på, stående, selv om der kommer noget til ovenover.
    if (scroller.scrollTop > 60) {
      const seen = next.filter((n) => top.has(n) && top.get(n) > view.top && top.get(n) < view.bottom).map(shift).sort((a, b) => a - b);
      if (seen.length) scroller.scrollTop += seen[seen.length >> 1];
    }
    if (!move) return;
    next.filter((n) => { const y = n.getBoundingClientRect(); return y.bottom > view.top && y.top < view.bottom; }).forEach((n) => {
      const d = shift(n);
      if (d === null) n.animate([{ opacity: 0 }, { opacity: 1 }], { duration: 220 });
      else if (Math.abs(d) > 1) n.animate([{ transform: `translateY(${-d}px)` }, { transform: 'none' }], { duration: 260, easing: EASE });
    });
  }
  function keyed(make) {
    const all = new Map();
    return (list) => {
      const ids = new Set(list.map((x) => x.id));
      for (const id of all.keys()) if (!ids.has(id)) all.delete(id);
      return list.map((x) => {
        if (!all.has(x.id)) all.set(x.id, make(x));
        const row = all.get(x.id);
        row.paint(x);
        return row.el;
      });
    };
  }

  function chatRow(first, { inProject = false } = {}) {
    let c = first;
    const title = h('span', 'pg-title'), meta = h('span', 'pg-meta'), doing = h('span', 'pg-doing'), text = h('span', '');
    doing.append(h('i', 'pg-pulse'), text);
    const front = h('button', 'pg-front', ...(inProject ? [svg(c.surface === 'chat' ? 'samtale' : 'kode', 18)] : []), h('span', 'pg-lines', title, meta, doing), h('i', 'pg-new'));
    front.type = 'button';
    const more = button('pg-round pg-more', 'Mere', 'mere', (e) => chatMenu(under(e.currentTarget), c));
    const del = button('pg-del', 'Slet', 'slet', () => removeChat(c));
    del.tabIndex = -1;
    const el = h('div', 'pg-row', del, front, more);
    el.dataset.id = c.id;
    front.addEventListener('click', () => openChat(c.id));
    touchable(el, { front, onMenu: (at) => chatMenu(at, c), onSwipe: () => removeChat(c) });
    return {
      el,
      paint(next) {
        c = next;
        const run = atWork(c) && !c.ask, q = asks(c), news = unread(c) && !(running(c) && !c.ask);
        set(title, c.title === 'Ny opgave' ? c.title : window.__raa(c.title) || 'Ny opgave');
        set(meta, [inProject ? '' : window.__raa(projectOf(c)?.name), agentOf(c) + (inProject && c.surface === 'chat' ? ' · chat' : ''), ago(c.updated_at)].filter(Boolean).join(' · '));
        set(text, run && !running(c) && !q ? 'Arbejder i baggrunden' : run && running(c) ? (c.doing || S.activeRuns[c.id]?.status || 'Arbejder').replace(/[.…]+$/, '') : q || (c.queued ? `${c.queued} i kø` : '') || (window.__husk?.draftOf(c) ? `Kladde: ${window.__raa(window.__husk.draftOf(c))}` : ''));
        doing.hidden = !text.textContent;
        el.classList.toggle('pg-run', run);
        el.classList.toggle('pg-asks', Boolean(q));
        el.classList.toggle('pg-unread', news);
        front.setAttribute('aria-label', [title, meta, text].map((n) => n.textContent).filter(Boolean).join(', ') + (news ? ', nyt svar' : ''));
      },
    };
  }

  function empty(icon, text, label, run) {
    return h('div', 'pg-empty', svg(icon, 40), h('p', '', text), button('pg-main', label, null, run));
  }
  function skeleton(kind, n) {
    const box = h('div', `pg-skel pg-skel-${kind}`);
    for (let i = 0; i < n; i++) box.append(h('div', '', h('i'), h('i')));
    box.setAttribute('aria-hidden', 'true');
    return box;
  }
  function pills(list, now, pick) {
    const bar = h('div', 'pg-pills');
    const all = list.map(([id, label]) => {
      const n = h('em', ''), b = button('pg-pill', label, null, () => { paint(id); pick(id); });
      b.append(n);
      bar.append(b);
      return { id, b, n };
    });
    function paint(id, counts = {}) {
      all.forEach((x) => { x.b.setAttribute('aria-pressed', String(x.id === id)); if (x.id in counts) set(x.n, counts[x.id] ? String(counts[x.id]) : ''); });
    }
    paint(now);
    return { bar, paint };
  }
  // Knappen, der henter venstre side frem på computeren. Telefonen har sin egen.
  const header = (title, ...right) => h('header', 'pg-head', button('sh-icon sh-open-side pg-side', 'Vis sidebjælke', 'side', () => $('open-menu-btn')?.click()), h('h1', '', title), ...right);

  // --- Code ---
  function codePage() {
    let show = 'all', agent = '';
    const list = h('div', 'pg-list'), none = h('div', 'pg-none');
    const tabs = pills([['all', 'Alle'], ['run', 'I gang'], ['wait', 'Venter på dig']], show, (id) => { show = id; root.scrollTop = 0; paint(); });
    const who = button('pg-pill pg-who', 'Agent', null, () => {
      const here = [...new Set(mine().map(agentOf))].sort();
      openMenu(under(who), [{ label: 'Alle agenter', on: !agent, run: () => { agent = ''; paint(); } }, ...here.map((a) => ({ label: a, on: a === agent, run: () => { agent = a; paint(); } }))]);
    });
    who.append(svg('ned', 16));
    tabs.bar.append(who);
    const root = h('div', 'pg', h('div', 'pg-wide', header('Code', button('pg-main', 'Ny opgave', 'ny', () => startTask())), tabs.bar, list, none));
    const rows = keyed(chatRow), heads = new Map();
    const mine = () => S.chats.filter((c) => c.surface !== 'chat' && used(c) && !leaving.has(c.id));
    const head = (name) => { if (!heads.has(name)) heads.set(name, h('h2', 'pg-group', name)); return heads.get(name); };
    function groupOf(c, day) {
      if (atWork(c)) return 'I gang';
      if (c.updated_at >= day) return 'I dag';
      if (c.updated_at >= day - 86400) return 'I går';
      return c.updated_at >= day - 6 * 86400 ? 'Denne uge' : 'Ældre';
    }
    const GROUPS = ['I gang', 'I dag', 'I går', 'Denne uge', 'Ældre'];
    function paint() {
      const all = mine(), picked = all.filter((c) => !agent || agentOf(c) === agent);
      const some = { all: picked, run: picked.filter(atWork), wait: picked.filter(waits) };
      tabs.paint(show, { run: some.run.length, wait: some.wait.length });
      set(who.firstChild, agent || 'Agent');
      who.classList.toggle('pg-on', Boolean(agent));
      const day = midnight(), groups = new Map();
      some[show].forEach((c) => { const g = groupOf(c, day); groups.set(g, [...(groups.get(g) || []), c]); });
      const order = GROUPS.filter((g) => groups.has(g)), els = rows(order.flatMap((g) => groups.get(g)));
      let at = 0;
      place(root, list, order.flatMap((g) => [head(g), ...els.slice(at, at += groups.get(g).length)]));
      const why = els.length ? '' : `${show}${agent}`;
      if (none.dataset.why === why) return;
      none.dataset.why = why;
      none.replaceChildren(...(els.length ? [] : [
        show === 'wait' ? empty('ja', 'Intet venter på dig lige nu.', 'Vis alle', () => { show = 'all'; paint(); })
          : show === 'run' ? empty('code', 'Der bliver ikke arbejdet på noget lige nu.', 'Ny opgave', () => startTask())
            : agent ? empty('code', `Der er ingen opgaver hos ${agent}.`, 'Vis alle', () => { agent = ''; paint(); })
              : empty('code', 'Giv en agent en opgave, og følg den her.', 'Ny opgave', () => startTask()),
      ]));
    }
    return { root, paint };
  }

  // --- Projekter ---
  const sizeText = (n) => (n < 1024 ? `${n} B` : n < 1048576 ? `${Math.round(n / 1024)} kB` : `${(n / 1048576).toFixed(1).replace('.', ',')} MB`);
  const many = (n, one, more) => `${n} ${n === 1 ? one : more}`;
  const chatsIn = (id) => S.chats.filter((c) => (c.project_id || '') === id && used(c) && !leaving.has(c.id));
  function tile(p, size) {
    const t = h('span', 'pg-tile', svg('projekt', size));
    t.style.setProperty('--c', p.color || 'var(--faint)');
    return t;
  }

  function projectCard(first) {
    let p = first;
    const name = h('span', 'pg-title'), meta = h('span', 'pg-meta'), live = h('span', 'pg-doing', h('i', 'pg-pulse'), h('span', ''));
    const front = h('button', 'pg-front', tile(p, 24), h('span', 'pg-lines', name, meta, live));
    front.type = 'button';
    const menuOf = (at) => openMenu(at, [
      { icon: 'ny', label: 'Ny opgave', run: () => startTask(p.id) },
      { icon: 'slet', label: 'Slet projektet', danger: true, run: () => removeProject(p) },
    ]);
    const el = h('div', 'pg-card', front, button('pg-round pg-more', 'Mere', 'mere', (e) => menuOf(under(e.currentTarget))));
    el.dataset.id = p.id;
    front.addEventListener('click', () => pages.projects.enter(p.id));
    touchable(el, { front, onMenu: menuOf });
    return {
      el,
      paint(next) {
        p = next;
        const chats = chatsIn(p.id), n = chats.filter(atWork).length;
        set(name, window.__raa(p.name));
        front.firstChild.style.setProperty('--c', p.color || 'var(--faint)');
        set(meta, chats.length ? `${many(chats.length, 'samtale', 'samtaler')} · ${ago(chats[0].updated_at)}` : 'Ingen samtaler endnu');
        live.hidden = !n;
        set(live.lastChild, `${n} i gang`);
        el.classList.toggle('pg-run', n > 0);
      },
    };
  }

  function projectsPage() {
    let q = '', open = null, listTop = 0;
    const field = h('input', ''), grid = h('div', 'pg-cards'), none = h('div', 'pg-none');
    Object.assign(field, { type: 'search', placeholder: 'Søg i projekter', enterKeyHint: 'search' });
    field.setAttribute('aria-label', 'Søg i projekter');
    field.addEventListener('input', () => { q = field.value.trim().toLowerCase(); paint(); });
    const all = h('div', 'pg-wide pg-mid', header('Projekter', button('pg-main', 'Nyt projekt', 'ny', newProject)), h('label', 'pg-search', svg('soeg'), field), grid, none);
    const root = h('div', 'pg', all), cards = keyed(projectCard);
    const slideIn = (el, from) => { if (!calm.matches) el.animate([{ opacity: 0, transform: `translateX(${from}px)` }, { opacity: 1, transform: 'none' }], { duration: 240, easing: EASE }); };
    function enter(id) {
      const p = S.chatProjects.find((x) => x.id === id);
      if (!p) return;
      if (!open) listTop = root.scrollTop;
      open?.root.remove();
      open = projectView(p, root, back);
      all.hidden = true;
      root.append(open.root);
      root.scrollTop = 0;
      open.paint();
      slideIn(open.root, 28);
    }
    function back() {
      if (!open) return false;
      open.root.remove();
      open = null;
      all.hidden = false;
      paint();
      root.scrollTop = listTop;
      slideIn(all, -28);
      return true;
    }
    function paint() {
      if (open) {
        if (!leaving.has(open.id) && S.chatProjects.some((p) => p.id === open.id)) return open.paint();
        back();
      }
      const last = new Map(S.chatProjects.map((p) => [p.id, chatsIn(p.id)[0]?.updated_at || 0]));
      const list = S.chatProjects.filter((p) => !leaving.has(p.id) && (!q || p.name.toLowerCase().includes(q))).sort((a, b) => last.get(b.id) - last.get(a.id));
      place(root, grid, cards(list));
      const why = list.length ? (S.chats.some(used) ? '' : 'new') : q ? 'q' : S.projectsError || 'none';
      if (none.dataset.why === why) return;
      none.dataset.why = why;
      none.replaceChildren(...(!why ? [] : [why === 'new' ? h('p', 'pg-quiet-text', 'Et projekt samler samtaler, filer og en fast vejledning. Åbn et af disse, eller lav dit eget.') : why === 'q' ? empty('soeg', 'Intet projekt hedder det.', 'Vis alle', () => { field.value = q = ''; paint(); })
        : S.projectsError ? empty('projekt', S.projectsError, 'Hvad kan jeg gøre?', () => window.__brokenFiles()) : empty('projekt', 'Et projekt samler samtaler, filer og en fast vejledning.', 'Nyt projekt', newProject)]));
    }
    return { root, paint, enter, back };
  }

  function projectView(first, scroller, back) {
    let p = first;
    // Navn og vejledning gemmes ét ad gangen, så det ene ikke skriver det andet tilbage
    let turn = Promise.resolve();
    const save = (change) => { const mine = turn.then(() => store(change)); turn = mine.catch(() => {}); return mine; };
    const store = async (change) => {
      const { project } = await api('/api/chat-projects', 'POST', { ...p, ...change });
      p = project;
      S.chatProjects = S.chatProjects.map((x) => (x.id === p.id ? { ...x, ...project } : x));
      redraw();
    };
    // Navnet rettes direkte i overskriften
    const name = h('input', 'pg-name');
    name.value = p.name;
    name.setAttribute('aria-label', 'Projektets navn');
    name.spellcheck = false;
    name.addEventListener('keydown', (e) => { if (e.key === 'Enter') name.blur(); if (e.key === 'Escape') { name.value = p.name; name.blur(); } });
    name.addEventListener('blur', () => {
      const next = name.value.trim();
      if (!next || next === p.name) { name.value = p.name; return; }
      save({ name: next }).then(() => toast('Navnet er gemt'), () => { name.value = p.name; toast('Navnet kunne ikke gemmes'); });
    });
    const more = button('pg-round', 'Mere', 'mere', () => openMenu(under(more), [
      { icon: 'ret', label: 'Omdøb', run: () => { name.focus(); name.select(); } },
      { icon: 'slet', label: 'Slet projektet', danger: true, run: () => removeProject(p) },
    ]));

    const grow = (t) => { t.style.height = 'auto'; t.style.height = `${t.scrollHeight}px`; };
    const say = Object.assign(h('textarea', ''), { rows: 1, placeholder: 'Skriv en ny opgave' });
    say.setAttribute('aria-label', 'Ny opgave i projektet');
    const send = button('pg-round pg-send', 'Start opgaven', 'op', async () => {
      const words = say.value.trim();
      if (!words) return;
      send.disabled = true;
      if (await startTask(p.id, words) !== false && say.value.trim() === words) { say.value = ''; grow(say); } // ellers bliver teksten stående
      send.disabled = !say.value.trim();
    });
    send.disabled = true;
    say.addEventListener('input', () => { send.disabled = !say.value.trim(); grow(say); });
    say.addEventListener('keydown', (e) => { if (e.key === 'Enter' && !e.shiftKey && !e.isComposing && matchMedia('(hover:hover)').matches) { e.preventDefault(); send.click(); } });
    const compose = h('div', 'pg-say', say, send);
    compose.addEventListener('click', () => say.focus());

    // Vejledningen er en almindelig tekst, til man trykker på den
    const guide = Object.assign(h('textarea', 'pg-guide'), { value: p.instructions || '', placeholder: 'Hvad skal agenterne altid vide eller huske i dette projekt?', rows: 2 });
    guide.setAttribute('aria-label', 'Vejledning til projektet');
    const keep = h('div', 'pg-ask-row', button('pg-quiet', 'Fortryd', null, () => { guide.value = p.instructions || ''; edited(); }), button('pg-main', 'Gem', null, async () => {
      try { await save({ instructions: guide.value.trim() }); edited(); toast('Vejledningen er gemt'); } catch { toast('Vejledningen kunne ikke gemmes'); }
    }));
    const edited = () => { keep.hidden = guide.value.trim() === (p.instructions || ''); grow(guide); };
    guide.addEventListener('input', edited);
    guide.addEventListener('focus', () => grow(guide));
    keep.hidden = true;

    const files = h('div', 'pg-files'), count = h('em', '');
    const filesBox = h('details', 'pg-box', h('summary', '', h('span', '', 'Filer'), count, svg('ned', 18)), files);
    filesBox.open = matchMedia('(min-width:1000px)').matches;
    const list = h('div', 'pg-list'), none = h('p', 'pg-quiet-text', 'Der er ingen samtaler i projektet endnu.');
    const rows = keyed((c) => chatRow(c, { inProject: true }));
    const root = h('div', 'pg-wide pg-mid pg-project',
      h('header', 'pg-head pg-head-one', button('pg-round', 'Tilbage til projekter', 'tilbage', back), tile(p, 24), name, more),
      h('div', 'pg-cols', h('div', 'pg-col', compose, h('h2', 'pg-group', 'Samtaler'), list, none),
        h('aside', 'pg-col', h('section', 'pg-box', h('h2', '', 'Vejledning'), guide, keep), filesBox)));
    requestAnimationFrame(() => grow(guide));
    projectFiles(p, files, (n) => set(count, n ? String(n) : ''));
    return {
      root, id: p.id,
      paint() {
        const now = S.chatProjects.find((x) => x.id === p.id);
        if (now && now !== p) {
          if (document.activeElement !== name) name.value = now.name;
          if (keep.hidden && document.activeElement !== guide && guide.value !== (now.instructions || '')) { guide.value = now.instructions || ''; grow(guide); }
          p = now;
        }
        const chats = chatsIn(p.id);
        place(scroller, list, rows(chats));
        none.hidden = chats.length > 0;
      },
    };
  }

  // Filerne i projektets mappe. Skjulte filer vises ikke: der ligger tit adgangskoder i dem.
  function projectFiles(p, box, count) {
    const icon = (f) => (f.is_dir ? 'mappe' : /\.(png|jpe?g|gif|webp|avif|svg)$/i.test(f.name) ? 'billede' : 'fil');
    async function show(sub, all = false) {
      let data;
      try { data = await api(`/api/files/list?cwd=${encodeURIComponent(p.cwd || '')}&subpath=${encodeURIComponent(sub)}`); } catch { data = null; }
      const entries = (data?.entries || []).filter((f) => !f.name.startsWith('.'));
      if (!sub) count(entries.length);
      const line = (ic, label, note, run) => { const b = button('pg-file', label, ic, run); if (note) b.append(h('small', '', note)); return b; };
      const cut = all || entries.length <= 8 ? entries.length : 7;
      box.replaceChildren(
        ...(sub ? [line('tilbage', sub.split('/').pop(), '', () => show(data?.parent || ''))] : []),
        ...entries.slice(0, cut).map((f) => line(icon(f), window.__raa(f.name), f.is_dir ? '' : sizeText(f.size), () => (f.is_dir ? show(f.rel) : openFile(f.rel, p.cwd)))),
        ...(cut < entries.length ? [button('pg-file pg-all', `Vis alle ${entries.length}`, null, () => show(sub, true))] : []),
        ...(entries.length ? [] : [h('p', 'pg-quiet-text', data ? 'Mappen er tom.' : 'Projektets mappe findes ikke endnu.')]),
      );
    }
    show('');
  }
  async function openFile(rel, cwd) {
    try {
      if (!/\.md$/i.test(rel)) {
        const { files } = await api('/api/media/resolve', 'POST', { names: [rel], cwd });
        if (files[rel]) return view([files[rel]], 0);
      }
      await openText(rel, cwd);
    } catch { toast('Filen kunne ikke åbnes'); }
  }
  async function openText(rel, cwd) {
    const { name, content } = await api(`/api/files/read?cwd=${encodeURIComponent(cwd)}&path=${encodeURIComponent(rel)}`);
    if (/[\u0000\ufffd]/.test(content.slice(0, 4000))) return toast('Den slags filer kan ikke vises her');
    const d = h('dialog', 'pg-doc'), body = h('div', 'pg-doc-in');
    if (/\.md$/i.test(name)) { body.classList.add('md-body'); body.innerHTML = window.__markdown(content); } else body.append(h('pre', '', content));
    d.append(h('header', '', button('pg-round', 'Luk', 'luk', () => d.close()), h('b', '', name), button('pg-round', 'Kopiér', 'kopi', () => window.__story.copyText(content).then(() => toast('Teksten er kopieret'), () => {}))), body);
    d.addEventListener('close', () => d.remove());
    document.body.append(d);
    d.showModal();
  }
  function view(list, index, el) {
    window.__media.view(list, index, el);
  }

  // --- Visninger ---
  const GROUP_ICON = { image: 'billede', page: 'ud', document: 'fil', diagram: 'diagram' };
  function artifactsPage() {
    let kind = '', seen = '', turn = 0, checkedAt = 0;
    const kept = new Map(); // det sidst hentede for hvert filter
    const grid = h('div', 'pg-arts'), none = h('div', 'pg-none'), end = h('div', 'pg-end');
    const tabs = pills([['', 'Alt'], ['image', 'Billeder'], ['page', 'Sider'], ['document', 'Dokumenter'], ['diagram', 'Diagrammer']], kind, (id) => { kind = id; root.scrollTop = 0; draw(); load(); });
    const root = h('div', 'pg', h('div', 'pg-wide pg-broad', header('Visninger'), tabs.bar, grid, none, end));
    // Forhåndsvisninger tegnes først, når de er tæt på skærmen, og hele sider lukkes igen, når de er langt væk.
    const near = new IntersectionObserver((hits) => hits.forEach((x) => x.target.pgNear?.(x.isIntersecting)), { root, rootMargin: '500px 0px' });
    new IntersectionObserver((hits) => { if (hits.some((x) => x.isIntersecting) && kept.get(kind)?.next) load(true); }, { root, rootMargin: '900px 0px' }).observe(end);
    new ResizeObserver(() => { const pic = grid.querySelector('.pg-pic'); if (pic) grid.style.setProperty('--w', pic.clientWidth); }).observe(grid);
    const items = () => (kept.get(kind)?.items || []).filter((x) => !leaving.has(x.chat_id));
    function open(item, el) {
      if (item.kind === 'text') return openText(item.name, item.path.slice(0, -item.name.length - 1) || '/').catch(() => toast('Filen kunne ikke åbnes'));
      const list = items().filter((x) => x.kind !== 'text');
      view(list, list.findIndex((x) => x.id === item.id), el);
    }
    const cards = keyed((first) => {
      let item = first, filled = '';
      const pic = h('div', 'pg-pic'), name = h('span', ''), type = h('small', ''), from = h('span', ''), when = h('time', '');
      const go = h('button', 'pg-cap', h('b', '', name, type), h('span', 'pg-from', svg('samtale', 15), from, when));
      go.type = 'button';
      go.title = 'Gå til samtalen';
      go.addEventListener('click', () => openChat(item.chat_id));
      const el = h('div', 'pg-art', pic, go);
      el.dataset.id = item.id;
      touchable(el, { front: pic, onMenu: (at) => openMenu(at, [
        { icon: GROUP_ICON[item.group], label: 'Åbn', run: () => open(item, pic) },
        { icon: 'samtale', label: 'Gå til samtalen', run: () => openChat(item.chat_id) },
        item.path && item.kind !== 'text' && { icon: 'hent', label: 'Hent', run: () => Object.assign(document.createElement('a'), { href: `/api/media/file?path=${encodeURIComponent(item.path)}&download=true`, download: item.name }).click() },
      ]) });
      const sig = () => `v${item.mtime || ''}`;
      function fill() {
        filled = sig();
        let b;
        if (item.kind === 'text' || item.kind === 'pdf') {
          b = h('button', 'media-thumb', item.text ? h('span', 'pg-paper md-body') : null);
          b.type = 'button';
          if (item.text) { b.firstChild.innerHTML = window.__markdown(item.text); b.firstChild.inert = true; }
          b.addEventListener('click', () => open(item, pic));
        } else b = window.__media.thumb(item, () => open(item, pic));
        b.setAttribute('aria-label', `Åbn ${item.title || item.name}`);
        b.removeAttribute('title');
        pic.replaceChildren(svg(GROUP_ICON[item.group], 28), b);
      }
      pic.pgNear = (yes) => {
        if (yes && filled !== sig()) fill();
        else if (!yes && item.kind === 'html' && filled) { filled = ''; pic.replaceChildren(); }
      };
      near.observe(pic);
      return {
        el,
        paint(next) {
          item = next;
          const ext = /\.([a-z0-9]{1,5})$/i.exec(item.name || '')?.[1] || '', label = item.title || item.name;
          set(name, ext && label.toLowerCase().endsWith(`.${ext.toLowerCase()}`) ? window.__raa(label.slice(0, -ext.length - 1)) : window.__raa(label));
          set(type, ext.toUpperCase());
          set(from, window.__raa(item.chat_title));
          set(when, ago(item.at));
          if (filled && filled !== sig()) fill();
        },
      };
    });
    function draw() {
      const got = kept.get(kind), list = items();
      place(root, grid, cards(list));
      const pic = grid.querySelector('.pg-pic');
      if (pic) grid.style.setProperty('--w', pic.clientWidth);
      // Gik det galt, hentes der først mere, når man selv beder om det
      end.replaceChildren(...(got?.stuck ? [h('p', 'muted', 'Resten kunne ikke hentes.'), button('pg-quiet', 'Prøv igen', null, () => { got.stuck = false; load(true); })] : []));
      none.replaceChildren(...(!got || list.length ? [] : [
        got.failed ? empty('visninger', 'Visningerne kunne ikke hentes.', 'Prøv igen', () => load())
          : kind ? empty('visninger', 'Der er ikke lavet noget af den slags endnu.', 'Vis alt', () => { kind = ''; tabs.paint(''); draw(); load(); })
            : empty('visninger', 'Billeder, sider og diagrammer, som agenterne laver, samles her.', 'Bed om noget', () => startTask()),
      ]));
    }
    async function load(more = false) {
      const want = kind, old = kept.get(want);
      if (more && (old.busy || old.stuck)) return;
      const mine = ++turn;
      if (old) old.busy = more;
      const slow = !old && setTimeout(() => { if (mine === turn) none.replaceChildren(skeleton('art', 8)); }, 200);
      try {
        const n = more ? 40 : Math.min(100, Math.max(40, old?.items.length || 0));
        const got = await api(`/api/media/recent?offset=${more ? old.next : 0}&limit=${n}&kind=${want}`);
        const first = more ? old.items : got.items, ids = new Set(first.map((x) => x.id));
        const rest = (more ? got.items : (old?.items || []).slice(n)).filter((x) => !ids.has(x.id));
        kept.set(want, { items: [...first, ...rest], next: rest.length && !more ? old.next : got.next });
      } catch {
        if (old) { old.busy = false; old.stuck = more; } else kept.set(want, { items: [], next: null, failed: true });
      }
      clearTimeout(slow);
      if (want === kind) draw();
      // Er skærmen ikke fyldt endnu, hentes der mere med det samme.
      if (mine === turn && kept.get(kind)?.next && !kept.get(kind).stuck && end.getBoundingClientRect().top < root.getBoundingClientRect().bottom + 900) load(true);
    }
    return {
      root,
      paint() {
        const now = S.chats.map((c) => `${c.id}${c.message_count}`).join() + S.chats.length;
        if (now !== seen && Date.now() - checkedAt > 3000) { seen = now; checkedAt = Date.now(); load(); } else draw();
      },
    };
  }

  // --- Visning af siderne ---
  const make = { code: codePage, projects: projectsPage, artifacts: artifactsPage }, pages = {};
  let active = null, queued = 0;
  const visible = () => active && active.root.getClientRects().length > 0;
  function refresh() {
    cancelAnimationFrame(queued);
    queued = requestAnimationFrame(() => {
      // Midt i et stryg eller med en åben menu bliver listen stående.
      if (visible() && !menu && !dragging) active.paint();
      paintNav();
    });
  }
  function show(name, container) {
    if (!make[name] || !container) return;
    const page = pages[name] ||= make[name]();
    if (active && active !== page) { active.top = active.root.scrollTop; active.root.remove(); }
    if (page.root.parentNode !== container) container.append(page.root);
    active = page;
    page.paint();
    if (page.top && !page.root.scrollTop) page.root.scrollTop = page.top;
  }
  // Et tryk mere på det punkt, man allerede står på: tilbage til starten af siden
  function top() {
    if (active && !active.back?.()) active.root.scrollTo({ top: 0, behavior: calm.matches ? 'auto' : 'smooth' });
  }
  function hide() {
    if (active) active.top = active.root.scrollTop;
    active = null;
    swiped?.pgClose();
  }
  window.__pages = { show, hide, refresh, top, leaving: (id) => leaving.has(id), back: () => Boolean(active?.back?.()), copy: copyChat, openProject: (id) => pages.projects?.enter(id), start: startTask,
    menu: openMenu, chatMenu, moveMenu, newProject, pin, retitle, toast };

  // Samtalelisten i venstre side tegnes om, hver gang der er sket noget. Så er der også nyt her.
  new MutationObserver(refresh).observe($('chat-thread-list'), { childList: true });
  window.__every(refresh, 30000, { awake: true });
  document.addEventListener('visibilitychange', () => { if (!document.hidden) refresh(); });

  // --- Punkterne i venstre side ---
  const navRun = h('em', 'pg-nav-run');
  function paintNav() { const n = S.chats.filter((c) => c.surface !== 'chat' && atWork(c)).length; set(navRun, n ? String(n) : ''); }
  const nav = document.querySelector('.sh-main-nav');
  if (nav) {
    const main = document.querySelector('.main');
    const items = [['projects', 'Projekter', 'projekt'], ['code', 'Code', 'code'], ['artifacts', 'Visninger', 'visninger']].map(([name, label, icon]) => {
      const section = h('section', 'view pg-view');
      section.id = `view-side-${name}`;
      main.append(section);
      const b = button('nav-item', label, icon, () => {
        if (section.classList.contains('active')) return top();
        window.__setView(`side-${name}`);
        show(name, section);
      });
      const ic = svg(icon, 18);
      ic.className = 'sh-ic';
      b.firstChild.replaceWith(ic);
      b.dataset.view = `side-${name}`;
      if (name === 'code') b.append(navRun);
      return b;
    });
    $('cmdk-open-btn').after(...items); // efter Ny samtale og Søg
  }
})();
