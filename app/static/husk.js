// Det, hubben husker på tværs af enheder: kladder, "Dine valg", hvor man sidst var, hvad der arbejder, og kvoten.
(() => {
  const $ = (id) => document.getElementById(id);
  const S = window.__chatState;
  const input = $('chat-input');
  if (!S || !input) return;
  const HOME = 'forside';
  const phone = matchMedia('(max-width:820px)');
  const calm = matchMedia('(prefers-reduced-motion:reduce)');
  const EASE = 'cubic-bezier(.32,.72,0,1)';
  const load = (key, or) => { try { return JSON.parse(localStorage.getItem(key)) ?? or; } catch { return or; } };
  const keep = (key, value) => { try { localStorage.setItem(key, JSON.stringify(value)); return true; } catch { return false; } };
  let device = load('aihub_device', '');
  if (!device) keep('aihub_device', device = `d${Math.random().toString(36).slice(2, 12)}`);
  const loggedIn = () => !$('app-shell').classList.contains('hidden');

  const ICONS = {
    pin: '<path d="M9 4h6l-.8 5.500 2.800 3.500H7l2.800-3.500zM12 13v7"/>',
    check: '<path d="m5 12.500 4.500 4.500L19 7.500"/>',
    screen: '<rect x="3.500" y="5" width="17" height="11.500" rx="2"/><path d="M9 20h6M12 16.500V20"/>',
    phone: '<rect x="7" y="3.500" width="10" height="17" rx="2.500"/><path d="M11 17.500h2"/>',
    close: '<path d="m7 7 10 10M17 7 7 17"/>',
  };
  const icon = (name) => {
    const s = el('span', 'husk-ic');
    s.innerHTML = `<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round">${ICONS[name]}</svg>`;
    return s;
  };
  function el(tag, cls = '', ...kids) {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    n.append(...kids.filter((k) => k != null && k !== false));
    return n;
  }
  function button(cls, run, ...kids) {
    const b = el('button', cls, ...kids);
    b.type = 'button';
    b.addEventListener('click', run);
    return b;
  }
  const move = (node, frames, ms = 240) => (calm.matches ? null : node.animate(frames, { duration: ms, easing: EASE }));
  function setSelect(id, value) {
    const s = $(id);
    if (s.value === value || ![...s.options].some((o) => o.value === value)) return;
    s.value = value;
    s.dispatchEvent(new Event('change', { bubbles: true }));
  }
  async function api(path, body, opts = {}) {
    const res = await fetch(path, {
      credentials: 'same-origin', signal: AbortSignal.timeout(10000), ...opts,
      ...(body ? { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) } : {}),
    });
    if (!res.ok) throw Object.assign(new Error((await res.json().catch(() => ({}))).detail || `HTTP ${res.status}`), { status: res.status });
    return res.json();
  }
  const chatById = (id) => S.chats.find((c) => c.id === id);
  const titleOf = (c) => (c.title && c.title !== 'Ny opgave' ? window.__raa(c.title) : 'Ny samtale');
  const FAMILY = [['claude', 'Claude'], ['codex', 'ChatGPT'], ['agy', 'Gemini'], ['grok', 'Grok'], ['ollama', 'Ollama']];
  const agentName = (pid) => {
    const name = FAMILY.find(([f]) => (pid || '').startsWith(f))?.[1];
    const known = name && pid !== 'ollama' && S.catalog?.providers?.some((p) => p.id === pid);
    return known ? window.__ui.agentName(pid) : name || pid;
  };
  function openChat(id) {
    if (phone.matches && window.__mobile) return window.__mobile.openChat(id);
    document.querySelector('.nav-item[data-view="chat"]')?.click();
    return window.__openChat(id);
  }
  function relist() {
    window.__renderThreads?.();
    window.__mobile?.repaint();
  }

  // ==================== Kladder ====================
  const drafts = load('aihub_drafts', {}); // {samtale: {text, att, at, dirty, here}}. here: hvorfor kladden kun ligger på denne enhed
  const waiting = {}; // nyere tekst fra en anden enhed, mens der skrives her
  let skew = load('aihub_skew', 0); // serverens ur minus vores, så "nyeste" kan sammenlignes mellem enheder
  let typedAt = 0, pushTimer = 0, pushing = false;
  let retryAt = Object.values(drafts).some((d) => d.dirty) ? 1 : 0; // det, der ikke nåede op sidst
  const now = () => Date.now() + skew;
  const full = (d) => Boolean(d && (d.text.trim() || d.att?.length));
  const same = (a, b) => JSON.stringify(a || []) === JSON.stringify(b || []);
  const current = () => window.__draftKey?.() || '';
  const writing = () => Date.now() - typedAt < 4000 || (document.hasFocus() && document.activeElement === input && Date.now() - typedAt < 60000);

  let unsaved = false; // browseren har ikke plads
  // Det, der er hentet ind her, hører til den, der var logget ind. Har en anden overtaget lageret, skrives der intet.
  let ejer = localStorage.getItem('aihub_ejer');
  window.addEventListener('aihub-login', () => { ejer = localStorage.getItem('aihub_ejer'); });
  window.addEventListener('aihub-renamed', (e) => { ejer = e.detail; });
  const taken = () => ejer !== null && localStorage.getItem('aihub_ejer') !== ejer;
  function saveDrafts() {
    if (taken()) return;
    // Kun de nyeste 50 gemmes, ligesom på serveren.
    Object.keys(drafts).sort((a, b) => drafts[b].at - drafts[a].at).filter((k) => !drafts[k].dirty && !drafts[k].here).slice(100).forEach((k) => delete drafts[k]);
    unsaved = !keep('aihub_drafts', drafts);
  }
  function set(key, text, att = []) {
    const old = drafts[key];
    if (!old && !text && !att.length) return;
    if (old && old.text === text && same(old.att, att)) return;
    drafts[key] = { text, att: [...att], at: Math.max(now(), (old?.at || 0) + 1), dirty: true, here: text || att.length ? old?.here : '' };
    delete waiting[key];
    saveDrafts();
    clearTimeout(pushTimer);
    pushTimer = setTimeout(push, text ? 700 : 0);
  }
  const onlyHere = el('div', 'husk-here');
  onlyHere.setAttribute('role', 'status');
  onlyHere.hidden = true;
  document.querySelector('.chat-composer-wrap .composer-shell').before(onlyHere);
  function capture() {
    const key = current();
    if (!key || !loggedIn()) return;
    // Mens en sendt besked rettes, er kladden det, der stod i feltet inden
    const edit = window.__actions?.editing, mine = edit?.cid === key ? edit.draft : null;
    set(key, mine ? mine.prompt : input.value, key === HOME ? [] : mine ? mine.attachments : S.attachments);
    const why = drafts[key]?.here || (unsaved && drafts[key]?.dirty && full(drafts[key]) ? 'Teksten er ikke gemt endnu. Lad siden være åben, til der er forbindelse.' : '');
    if (onlyHere.textContent !== why) onlyHere.textContent = why;
    onlyHere.hidden = !why;
  }
  async function push() {
    if (pushing || !loggedIn()) return;
    pushing = true;
    try {
      for (const [key, d] of Object.entries(drafts)) {
        if (!loggedIn()) return;
        if (!d.dirty) continue;
        const res = await api(`/api/prefs/drafts/${key}`, { text: d.text, attachments: d.att || [], at: d.at, device }).catch((err) => {
          if (err.status !== 413) throw err;
          return { here: err.message };
        });
        if (res.here) {
          // For stor til at følge med. Den bliver her i sin fulde længde, og hubben viser hvorfor.
          if (drafts[key] === d) { d.dirty = false; d.here = res.here; capture(); }
          continue;
        }
        learnClock(res.now);
        noteRev(res.rev);
        if (drafts[key] !== d) continue; // skrevet videre imens
        if (res.ok) { d.dirty = false; d.here = ''; continue; }
        // En anden enhed har skrevet senere, og den nyeste vinder. Skriver man her lige nu, bliver skærmen stående,
        // og den næste tast gør ens egen tekst til den nyeste (take venter så længe).
        d.dirty = false;
        take(key, res.draft);
        relist();
      }
      retryAt = 0;
    } catch {
      retryAt = Date.now() + 3000; // ingen forbindelse: teksten ligger trygt her og sendes senere
    } finally {
      pushing = false;
      saveDrafts();
      // Skrevet videre, mens der blev sendt: resten skal også op.
      if (!retryAt && Object.values(drafts).some((d) => d.dirty)) {
        clearTimeout(pushTimer);
        pushTimer = setTimeout(push, 700);
      }
    }
  }
  // Tager serverens udgave i brug.
  function take(key, remote) {
    const d = { text: remote.text || '', att: remote.attachments || [], at: remote.at, dirty: false };
    if (key === current()) {
      if (input.value !== d.text || !same(S.attachments, d.att)) {
        if (writing()) { waiting[key] = remote; return false; }
        drafts[key] = d;
        if (input.value !== d.text) {
          input.value = d.text;
          input.dispatchEvent(new Event('input', { bubbles: true }));
        }
        if (key !== HOME) window.__setAttachments(d.att);
      }
    } else {
      S.draftsByChat[key] = d.text;
      S.attachmentsByChat[key] = [...d.att];
    }
    drafts[key] = d;
    delete waiting[key];
    return true;
  }
  input.addEventListener('input', (e) => {
    if (e.isTrusted) typedAt = Date.now();
    capture();
  });
  // Feltet ændres også af andet end tastaturet (afsendelse, forslag, vedhæftede filer).
  window.__every(() => {
    capture();
    for (const [key, remote] of Object.entries(waiting)) {
      if ((drafts[key]?.at || 0) >= remote.at) delete waiting[key];
      else take(key, remote);
    }
    if (retryAt && Date.now() > retryAt) push();
  }, 500, { hidden: true });
  window.addEventListener('aihub-login', push);
  window.addEventListener('online', () => { push(); pull(); });
  // Lukkes siden, inden teksten er sendt op, sendes den med det samme.
  const flush = async () => {
    if (!loggedIn()) return;
    capture();
    await Promise.all(Object.entries(drafts).filter(([, d]) => d.dirty).map(([key, d]) => api(`/api/prefs/drafts/${key}`, { text: d.text, attachments: d.att || [], at: d.at, device }, { keepalive: true }).catch(() => {})));
  };
  window.addEventListener('pagehide', flush);
  document.addEventListener('visibilitychange', () => { if (document.hidden) flush(); });

  for (const [key, d] of Object.entries(drafts)) {
    S.draftsByChat[key] = d.text;
    if (d.att?.length) S.attachmentsByChat[key] = [...d.att];
  }

  // ==================== Hentning ====================
  let rev = 0, pulling = false, picks = [], seen = {};
  function learnClock(server) {
    const next = server - Date.now();
    if (Math.abs(next - skew) > 2000) keep('aihub_skew', skew = next);
  }
  // Var det kun vores egen ændring, er der intet nyt at hente.
  const noteRev = (next) => { if (next === rev + 1) rev = next; };
  async function pull() {
    if (pulling || !loggedIn()) return;
    pulling = true;
    try {
      const data = await api('/api/prefs');
      learnClock(data.now);
      rev = data.rev;
      window.__updateChannel?.(data.channel);
      picks = data.favorites;
      seen = data.seen;
      window.__takeUltracode?.(data.ultracode);
      let changed = false;
      for (const [key, remote] of Object.entries(data.drafts)) {
        const mine = drafts[key];
        // Det, der ikke er sendt op endnu, afgør push(). En kladde, der kun findes her, må aldrig skrives over.
        if (mine && (mine.dirty || mine.here || mine.at >= remote.at)) continue;
        if (!mine && !remote.text && !remote.attachments?.length) continue;
        changed = take(key, remote) || changed;
      }
      saveDrafts();
      if (changed) relist(); else window.__mobile?.repaint();
      window.__paintShell?.();
      paintLine();
    } catch {} finally {
      pulling = false;
    }
  }

  // ==================== Fortsæt fra en anden enhed ====================
  let posted = '', postedAt = 0;
  function use() {
    const id = S.activeChatId;
    if (!id || document.hidden || !loggedIn() || (id === posted && Date.now() - postedAt < 60000)) return;
    posted = id; postedAt = Date.now();
    api('/api/prefs/seen', { chat: id, device, kind: phone.matches ? 'telefonen' : 'computeren' })
      .then((r) => { seen[device] = { chat: id, at: now() }; noteRev(r.rev); })
      .catch(() => { posted = ''; });
  }
  // Kun når man selv rører ved noget: en side, der bare står åben, tæller ikke som brugt.
  for (const type of ['pointerup', 'keyup']) document.addEventListener(type, () => setTimeout(use, 800), { capture: true, passive: true });
  function elsewhere() {
    const [who, last] = Object.entries(seen).sort((a, b) => b[1].at - a[1].at)[0] || [];
    if (!last || who === device || now() - last.at > 1800000 || last.chat === S.activeChatId) return null;
    const chat = chatById(last.chat);
    if (!chat?.message_count) return null;
    const mine = phone.matches ? 'telefonen' : 'computeren';
    return { chat, kind: last.kind && last.kind !== mine ? last.kind : 'en anden enhed', icon: last.kind === 'telefonen' ? 'phone' : 'screen' };
  }

  // ==================== Dine valg ====================
  const EFFORT = { low: 'Lav', medium: 'Mellem', high: 'Høj', xhigh: 'Ekstra høj', max: 'Maks', ultra: 'Ultra', persistent: 'Vedholdende' };
  const usable = () => picks.filter((p) => [...$('chat-provider').options].some((o) => o.value === p.provider));
  const MANY = { small: 'få', medium: 'normal', large: 'mange', unrestricted: 'uden grænse' };
  // Slår valget Ultracode fra, skal det stå der.
  const dropsUltra = (p) => p.ultracode === '' && !$('chat-ultracode').disabled && $('chat-ultracode').value;
  const describe = (p) => ({
    key: p.key, provider: p.provider, model: p.model, effort: p.effort, pinned: Boolean(p.pin), agent: agentName(p.provider),
    label: window.__modelName?.(p.provider, p.model) || p.model, effortName: [EFFORT[p.effort] || p.effort, p.ultracode ? `Ultracode, ${MANY[p.ultracode] || 'mange'}` : dropsUltra(p) && 'uden Ultracode'].filter(Boolean).join(' · '), ultracode: p.ultracode,
    color: S.catalog.providers.find((x) => x.id === p.provider)?.color || '',
  });
  function choose(p) {
    setSelect('chat-provider', p.provider);
    setSelect('chat-model', p.model);
    setSelect('chat-effort', p.effort);
    if (p.ultracode !== undefined && !$('chat-ultracode').disabled) setSelect('chat-ultracode', p.ultracode); // ældre valg siger intet om Ultracode
  }
  const inUse = (p) => {
    const ultra = $('chat-ultracode'), at = (x) => x.provider === $('chat-provider').value && x.model === $('chat-model').value && x.effort === $('chat-effort').value;
    if (!at(p) || ultra.disabled) return at(p) && !p.ultracode;
    // Et valg, der intet siger om Ultracode, er kun i brug, når der ikke er et, der passer helt.
    return p.ultracode === undefined ? !usable().some((x) => at(x) && x.ultracode === ultra.value) : p.ultracode === ultra.value;
  };
  async function changePick(key, action) {
    try { picks = (await api('/api/prefs/favorites', { key, action })).favorites; } catch {}
  }
  window.__favorites = {
    list: () => usable().map(describe),
    inUse,
    use: (i) => { const p = usable()[i]; if (p) choose(p); },
    pin: (i, on = true) => { const p = usable()[i]; return p && changePick(p.key, on ? 'pin' : 'unpin'); },
    remove: (i) => { const p = usable()[i]; return p && changePick(p.key, 'remove'); },
  };
  // Rækken øverst i telefonens modelark. Langt tryk: fastgør eller fjern.
  function pickRow(again) {
    const list = window.__favorites.list();
    if (!list.length) return null;
    const row = el('div', 'husk-picks', ...list.map((p) => {
      let held = 0, long = false;
      const b = button('husk-pick', () => { if (long) { long = false; return; } choose(p); again(); },
        el('i', 'husk-color'), el('span', '', el('b', '', p.label), el('small', '', [p.agent, p.effortName].filter(Boolean).join(' · '))), p.pinned && icon('pin'));
      b.firstChild.style.background = p.color || 'currentColor';
      b.setAttribute('aria-pressed', String(inUse(p)));
      const menu = () => {
        long = true;
        const act = (action) => async () => { await changePick(p.key, action); again(); };
        window.__mobile.card({
          origin: '50% 0',
          place: (node) => {
            const a = b.getBoundingClientRect(), base = node.parentElement.getBoundingClientRect();
            node.style.top = `${a.bottom - base.top + 8}px`;
            node.style.left = `${Math.max(12, Math.min(a.left - base.left, base.width - node.offsetWidth - 12))}px`;
          },
          items: [{ icon: 'pin', text: p.pinned ? 'Frigør' : 'Fastgør', run: act(p.pinned ? 'unpin' : 'pin') }, { icon: 'trash', text: 'Fjern fra dine valg', run: act('remove') }],
        });
      };
      let at = null;
      const stop = () => { clearTimeout(held); held = 0; };
      b.addEventListener('pointerdown', (e) => { long = false; at = [e.clientX, e.clientY]; stop(); held = setTimeout(menu, 450); });
      b.addEventListener('pointermove', (e) => { if (held && Math.hypot(e.clientX - at[0], e.clientY - at[1]) > 8) stop(); });
      for (const type of ['pointerup', 'pointercancel', 'pointerleave']) b.addEventListener(type, stop);
      b.addEventListener('contextmenu', (e) => { e.preventDefault(); stop(); if (!long) menu(); });
      return b;
    }));
    const left = document.querySelector('.husk-picks')?.scrollLeft;
    if (left) requestAnimationFrame(() => { row.scrollLeft = left; });
    return el('div', 'mb-group', el('h3', '', 'Dine valg'), row);
  }

  // ==================== Arbejder og færdige ====================
  const running = new Set(load('aihub_running', []));
  let finished = load('aihub_done', []).filter((d) => Date.now() - d.at < 1800000); // {id, at, seen}
  let listed = false;
  const saveDone = () => { if (taken()) return; keep('aihub_done', finished); keep('aihub_running', [...running]); };
  const viewing = (id) => id === S.activeChatId && !document.hidden && $('view-chat').classList.contains('active');

  function watch(chats) {
    const before = [...running].join();
    for (const c of chats) {
      if (c.running) { running.add(c.id); finished = finished.filter((d) => d.id !== c.id); continue; }
      if (!running.has(c.id) || c.queued) continue;
      running.delete(c.id);
      if (viewing(c.id) || !c.message_count) continue;
      finished = [{ id: c.id, at: Date.now() }, ...finished.filter((d) => d.id !== c.id)].slice(0, 8);
      if (listed && !document.hidden) banner(c);
    }
    finished = finished.filter((d) => Date.now() - d.at < 1800000 && chats.some((c) => c.id === d.id));
    for (const d of finished) if (viewing(d.id)) d.seen = true;
    listed = true;
    if (before !== [...running].join() || finished.length) saveDone();
    paintPill(chats);
  }

  const pillDot = el('i', 'husk-live');
  const pillText = el('span', '');
  const pill = button('husk-pill', () => openCard(), pillDot, pillText);
  pill.hidden = true;
  document.querySelector('.main').append(pill);

  const others = (chats) => chats.filter((c) => c.running && c.id !== S.activeChatId);
  function paintPill(chats = S.chats) {
    const busy = others(chats);
    const news = finished.filter((d) => !d.seen && Date.now() - d.at < 600000 && d.id !== S.activeChatId && !window.__since?.shown()); // så står det på forsidens linje
    const one = news.length === 1 && chats.find((c) => c.id === news[0].id);
    const words = busy.length ? `${busy.length} arbejder` : one ? `${titleOf(one)} ${one.behind ? 'har svaret' : 'er færdig'}` : news.length ? `${news.length} er færdige` : '';
    // Står den samme samtale allerede på forsidens linje, siges det ikke to gange.
    const line = document.querySelector('#mb-home .mb-resume:not([hidden])');
    const twice = phone.matches && document.documentElement.dataset.mb === 'home' && busy.length + news.length === 1 && line?.dataset.id === (busy[0]?.id || news[0].id);
    const show = Boolean(words) && !twice && loggedIn();
    if (pillText.textContent !== words) pillText.textContent = words;
    pillDot.classList.toggle('done', !busy.length);
    if (show && pill.hidden) move(pill, [{ opacity: 0, translate: '0 -6px' }, { opacity: 1, translate: '0 0' }]);
    pill.hidden = !show;
    pillRoom();
    if (sheet) fillCard(chats);
  }

  // Pillen skal have plads over samtalens første linje. Den plads må ikke skubbe til det, man læser længere nede.
  function pillRoom() {
    const root = document.documentElement, show = !pill.hidden, story = window.__story;
    if (root.classList.contains('husk-busy') === show || story.later('pille', pillRoom)) return;
    const row = $('chat-messages').lastElementChild, change = () => root.classList.toggle('husk-busy', show);
    if (row) story.steady(row, change); else change();
  }

  let sheet = null;
  const span = (ms) => { const min = Math.max(0, Math.floor(ms / 60000)); return min < 1 ? 'nu' : min < 60 ? `${min} min.` : `${Math.floor(min / 60)} t. ${min % 60} min.`; };
  function cardRow(c, live, at) {
    const project = window.__raa(S.chatProjects.find((p) => p.id === c.project_id)?.name);
    const what = live ? (c.doing || 'Arbejder').replace(/[.…]+$/, '') : '';
    return button('husk-row', () => { closeCard(); openChat(c.id); },
      live ? el('i', 'husk-live') : icon('check'),
      el('span', 'husk-row-text', el('b', '', titleOf(c)), el('small', '', [agentName(c.by), project].filter(Boolean).join(' · ')), what && el('small', 'husk-doing', what)),
      el('span', 'husk-time', live ? (c.since ? span(now() - c.since * 1000) : '') : Date.now() - at < 60000 ? 'nu' : `${span(Date.now() - at)} siden`));
  }
  function fillCard(chats = S.chats) {
    const busy = others(chats);
    const done = finished.map((d) => [chats.find((c) => c.id === d.id), d.at]).filter(([c]) => c && c.id !== S.activeChatId);
    const key = JSON.stringify([busy.map((c) => [c.id, c.doing, c.title, span(now() - c.since * 1000)]), done.map(([c, at]) => [c.id, span(Date.now() - at)])]);
    if (sheet.key === key) return;
    sheet.key = key;
    sheet.body.replaceChildren(...[
      busy.length && el('h3', '', 'I gang'), ...busy.map((c) => cardRow(c, true)),
      done.length && el('h3', '', 'Færdige'), ...done.map(([c, at]) => cardRow(c, false, at)),
    ].filter(Boolean));
    if (!busy.length && !done.length) closeCard();
  }
  function openCard() {
    if (sheet) return closeCard();
    const body = el('div', 'husk-card');
    body.setAttribute('role', 'dialog');
    body.setAttribute('aria-label', 'Igangværende');
    const scrim = el('div', 'husk-scrim');
    scrim.addEventListener('click', () => closeCard());
    document.body.append(scrim, body);
    body.tabIndex = -1;
    sheet = { body, scrim, release: window.__mobile?.layer(() => closeCard()), giveBack: window.__ui.trap(body) };
    fillCard();
    if (!sheet) return;
    body.focus({ preventScroll: true });
    move(body, [{ opacity: 0, transform: 'translateY(-10px) scale(.97)' }, { opacity: 1, transform: 'none' }]);
  }
  function closeCard() {
    if (!sheet) return;
    const { body, scrim, release, giveBack } = sheet;
    sheet = null;
    release?.();
    giveBack();
    scrim.remove(); body.remove();
    for (const d of finished) d.seen = true;
    saveDone();
    paintPill();
  }
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && sheet) closeCard(); });

  let shown = null;
  function banner(c) {
    shown?.remove();
    const node = shown = el('div', 'husk-banner',
      icon('check'), el('span', 'husk-row-text', el('b', '', titleOf(c)), el('small', '', c.behind ? `${agentName(c.by)} har svaret og arbejder videre` : `${agentName(c.by)} er færdig`)));
    node.setAttribute('role', 'button');
    node.tabIndex = 0;
    const say = el('div', 'sp-voice'); // en knap læses ikke op af sig selv
    say.setAttribute('role', 'status');
    document.body.append(say);
    setTimeout(() => { say.textContent = node.textContent; setTimeout(() => say.remove(), 3000); }, 80);
    let from = null, dy = 0, timer = 0;
    const gone = (to = 'translateY(-140%)') => {
      clearTimeout(timer);
      const a = move(node, [{ transform: node.style.transform || 'none', opacity: 1 }, { transform: to, opacity: 0 }], 200);
      if (a) a.finished.then(() => node.remove(), () => node.remove()); else node.remove();
    };
    const later = () => { clearTimeout(timer); timer = setTimeout(gone, 5000); };
    const open = () => { gone(); closeCard(); openChat(c.id); };
    node.addEventListener('pointerdown', (e) => { from = [e.clientX, e.clientY]; dy = 0; clearTimeout(timer); try { node.setPointerCapture(e.pointerId); } catch {} });
    node.addEventListener('pointermove', (e) => {
      if (!from) return;
      dy = Math.min(8, e.clientY - from[1]);
      node.style.transform = `translate(${e.clientX - from[0]}px, ${dy}px)`;
    });
    node.addEventListener('pointerup', (e) => {
      if (!from) return;
      const dx = e.clientX - from[0];
      from = null;
      if (dy < -24) gone();
      else if (Math.abs(dx) > 80) gone(`translateX(${Math.sign(dx) * 120}%)`);
      else if (Math.abs(dx) < 8 && Math.abs(dy) < 8) open();
      else { node.style.transform = ''; later(); }
    });
    node.addEventListener('pointercancel', () => { from = null; node.style.transform = ''; later(); });
    node.addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); open(); } });
    node.addEventListener('focus', () => clearTimeout(timer));
    node.addEventListener('blur', later);
    document.body.append(node);
    move(node, [{ transform: 'translateY(-140%)', opacity: 0 }, { transform: 'none', opacity: 1 }], 280);
    later();
  }

  // ==================== Kvotelinjen over skrivefeltet ====================
  let usage = null;
  const line = el('div', 'husk-line');
  line.hidden = true;
  document.querySelector('.chat-composer-wrap .composer-shell').before(line);

  // De vinduer, der gælder den valgte agent og model: 5 timer og uge.
  function windowsOf(pid, model) {
    const sub = usage?.subscriptions?.find((s) => s.chat_provider === pid && s.status === 'ok');
    const both = /orchestrator/i.test(model) && /opus|claude/i.test(model);
    const family = /claude|gpt|opus/i.test(model) ? 'Claude' : 'Gemini';
    return (sub?.windows || []).filter((w) => window.__ui.counts(w, model) && (!/^agy/.test(pid) || both || w.label.includes(family)) && !(Date.parse(w.resets_at) < Date.now()));
  }
  function when(iso) {
    const t = new Date(iso);
    if (!iso || Number.isNaN(t.getTime())) return '';
    const days = Math.round((new Date(t).setHours(0, 0, 0, 0) - new Date().setHours(0, 0, 0, 0)) / 86400000);
    const day = days === 0 ? '' : days === 1 ? 'i morgen ' : `${t.toLocaleDateString('da-DK', { weekday: 'long' })} `;
    return ` til ${day}kl. ${t.toLocaleTimeString('da-DK', { hour: '2-digit', minute: '2-digit' })}`;
  }
  function quota() {
    const pid = $('chat-provider').value;
    const low = windowsOf(pid, $('chat-model').value).filter((w) => w.remaining_percent < 5)
      .sort((a, b) => Date.parse(b.resets_at || 0) - Date.parse(a.resets_at || 0))[0];
    if (!low) return null;
    // Regnet på den model, agenten starter med
    const free = (id) => windowsOf(id, S.catalog?.providers?.find((p) => p.id === id)?.default_model || 'gemini');
    const left = (id) => Math.min(...free(id).map((w) => w.remaining_percent));
    const next = [...$('chat-provider').options].map((o) => o.value)
      .filter((id) => id !== pid && free(id).length && left(id) >= 5)
      .sort((a, b) => left(b) - left(a))[0];
    const pct = Math.floor(low.remaining_percent);
    const who = agentName(pid);
    return { words: pct > 0 ? `${who} har ${pct} % tilbage${when(low.resets_at)}` : `${who} har brugt sin kvote${when(low.resets_at).replace(' til ', ' indtil ')}`, next };
  }
  function paintLine() {
    const q = loggedIn() && quota();
    const key = JSON.stringify(q);
    if (line.dataset.key === key) return;
    line.dataset.key = key;
    line.hidden = !q;
    line.replaceChildren();
    if (!q) return;
    line.append(el('span', '', q.words));
    if (q.next) line.append(el('span', '', '·'), button('husk-switch', () => { setSelect('chat-provider', q.next); paintLine(); }, `Skift til ${agentName(q.next)}`));
  }
  for (const id of ['chat-provider', 'chat-model']) $(id).addEventListener('change', () => setTimeout(paintLine, 0));
  window.__every(() => { if (!document.hidden) { paintLine(); paintPill(); } }, 2000);

  // Forsidens linje og telefonens skærmskift afgør også, om pillen skal frem.
  const again = new MutationObserver(() => paintPill());
  again.observe(document.documentElement, { attributes: true, attributeFilter: ['data-mb'] });
  const resume = document.querySelector('#mb-home .mb-resume');
  if (resume) again.observe(resume, { childList: true });

  window.__husk = {
    capture,
    flush,
    set,
    picks: pickRow,
    elsewhere,
    usage: (data) => { usage = data; paintLine(); },
    draftOf: (c) => {
      const d = drafts[c.id];
      if (!d) return c.draft || '';
      return full(d) ? d.text.trim().replace(/\s+/g, ' ').slice(0, 80) || 'vedhæftet fil' : '';
    },
    forget: (id) => {
      delete drafts[id];
      delete waiting[id];
      finished = finished.filter((d) => d.id !== id);
      running.delete(id);
      saveDrafts(); saveDone(); paintPill();
    },
    list: (data) => {
      if (data.prefs !== undefined && data.prefs !== rev) pull();
      watch(data.chats || []);
    },
  };
})();
