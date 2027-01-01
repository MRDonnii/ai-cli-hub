// Den lille rude, som computer-appen viser ved højreklik på ikonet: forbrug, opdateringer og tre genveje.
// Appen lytter efter adressen nedenfor. Siden henter kun noget, mens den er fremme.
(() => {
  const APP = window.__AIHUB_APP, $ = (id) => document.getElementById(id);
  const main = document.querySelector('main'), box = $('box'), menu = $('menu');
  const KEY = 'aihub_bakke', RELOAD = 'reload';
  const PROGRAM = { claude: 'Claude', codex: 'ChatGPT', agy: 'Gemini', grok: 'Grok' };
  const ICON = {
    edit: '<path d="m4.5 19.5 1-4L16 5l3 3L8.5 18.5z"/>',
    screen: '<rect x="3.5" y="5" width="17" height="11.5" rx="2"/><path d="M9 20h6M12 16.5V20"/>',
    power: '<path d="M12 4v7.5M7.5 6.8a7 7 0 1 0 9 0"/>',
    user: '<circle cx="12" cy="8.5" r="3.5"/><path d="M5 19.5c.7-3.7 3.3-5.5 7-5.5s6.3 1.8 7 5.5"/>',
    hand: '<path d="M6 4.5 18.5 11l-5.3 1.7L11 18z"/>',
    usb: '<path d="M12 20V4M9.5 6.5 12 4l2.5 2.5M12 16l-5-3.5V9M12 13l5-3V8"/><circle cx="12" cy="20" r="1.5"/>',
    stop: '<rect x="6.5" y="6.5" width="11" height="11" rx="2"/>',
    check: '<path d="m5 12.5 4.5 4.5L19 7.5"/>',
  };
  const read = (store) => { try { return JSON.parse(store.getItem(KEY)); } catch { return null; } };
  const back = read(sessionStorage); // siden er hentet på ny, fordi hubben blev opdateret
  try { sessionStorage.removeItem(KEY); } catch {}

  let usage = read(localStorage), work = null, hub = null, clis = null, app = back?.app || null;
  let login = false, offline = false, searching = false, away = false, question = '', done = back?.done || '', problem = '';
  const failed = {}, pressed = new Set(), sent = new Set();
  let open = false, version = '', last = 0, height = 0, ready = false, waits = 0, lag = 0;
  const timers = {};

  // Beskeder til appen sendes med lidt luft imellem, for to på én gang overhaler hinanden. Af højderne tæller kun den nyeste.
  let line = [], sending = 0;
  const tell = (what) => {
    if (!APP) { if (what === 'main' || what === 'settings') location.href = '/'; return; }
    line = [...line.filter((x) => !x.startsWith('height/')), what];
    sending ||= setTimeout(send, Math.max(0, last - Date.now()));
  };
  function send() {
    sending = 0;
    if (!line.length) return;
    const what = line.shift();
    if (what === RELOAD) { sending = true; location.reload(); return; } // intet må sendes bagefter, for det ville standse hentningen
    const gap = what.startsWith('ready/') ? 500 : 150; // uden "ready" åbner appen ikke ruden, så den får god plads
    last = Date.now() + gap;
    location.href = `https://aihub-app.invalid/panel/${what}`;
    if (line.length) sending = setTimeout(send, gap);
  }
  const later = (name, ms, run) => { clearTimeout(timers[name]); if (open) timers[name] = setTimeout(run, ms); };
  async function api(path, body) {
    let r;
    try {
      r = await fetch(path, body ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) } : { cache: 'no-store' });
    } catch (e) { offline = true; throw e; }
    offline = r.status >= 502;
    login = r.status === 401;
    if (login) { usage = work = hub = clis = null; try { localStorage.removeItem(KEY); } catch {} }
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw Object.assign(new Error(typeof d.detail === 'string' ? d.detail : ''), { status: r.status });
    return d;
  }
  function theme() {
    let t = 'dark'; // samme valg som i hubben
    try { t = localStorage.getItem('aihub_tema') || t; } catch {}
    document.documentElement.dataset.theme = t === 'light' || (t !== 'dark' && matchMedia('(prefers-color-scheme:light)').matches) ? 'light' : 'dark';
  }

  // --- Ord ---
  const two = (n) => String(n).padStart(2, '0');
  const clock = (d) => `kl. ${two(d.getHours())}.${two(d.getMinutes())}`;
  function when(d) {
    const gap = Math.round((new Date(d).setHours(0, 0, 0, 0) - new Date().setHours(0, 0, 0, 0)) / 864e5);
    return gap === 0 ? clock(d) : `${d.toLocaleDateString('da-DK', gap > 0 && gap < 7 ? { weekday: 'short' } : { day: 'numeric', month: 'short' })} ${clock(d)}`;
  }
  const agent = (name) => String(name || '').replace(/Claude Code/, 'Claude').replace(/Codex\s*(\/ GPT)?/, 'ChatGPT').replace(/Antigravity( CLI)?( \(agy\))?/, 'Gemini').replace(/\s*\(Primær\)/, '').replace(/\(Konto (\d+)\)/, '(konto $1)').trim();
  function limitName(label, owner) {
    const words = String(label).split(' · '), end = words.pop();
    const time = /^5/.test(end) ? 'Fem timer' : /^(7|Uge)/i.test(end) ? 'Ugen' : end;
    const own = [...words, (end.match(/^\d+-\w+ (?!kvote)(.+)/) || [])[1]].filter((w) => w && w !== owner).join(' '); // "Gemini" står der i forvejen hos Gemini
    return own ? `${time} · ${own}` : time;
  }
  const list = (a) => (a.length > 1 ? `${a.slice(0, -1).join(', ')} og ${a.at(-1)}` : a[0]);
  const many = (n) => (n === 1 ? 'én agent' : `${n} agenter`);

  // --- Dele ---
  function el(tag, cls, ...kids) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    e.append(...kids.filter(Boolean));
    return e;
  }
  function icon(name) {
    const t = document.createElement('template');
    t.innerHTML = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICON[name]}</svg>`;
    return t.content.firstChild;
  }
  // Knapperne tegnes om undervejs. Navnet gør, at trykket og markeringen finder den samme igen.
  const presses = {};
  function button(key, cls, run, ...kids) {
    const b = el('button', cls, ...kids);
    b.type = 'button';
    b.dataset.key = key;
    if (sent.has(key)) b.setAttribute('aria-disabled', 'true');
    presses[key] = run;
    return b;
  }
  // Kun appen selv kan slå det til. Et tryk åbner dens egen rude.
  function control() {
    if (!APP || !app?.control) return null;
    const words = { off: 'Lad agenter styre computeren', lost: 'Styring: ingen forbindelse', refused: 'Styring: log ind i hubben', idle: 'Agenter kan bede om at styre', asking: 'En agent spørger dig' }[app.control] || 'En agent styrer computeren';
    return el('div', 'rows', row('control', ['active', 'paused', 'asking'].includes(app.control) ? el('i', 'dot ask') : icon('hand'), words));
  }
  // Vises kun, når appen selv kan USB. Valget og ja'et sker altid i appens eget vindue.
  function usb() {
    if (!APP?.usb || !app?.usb) return null;
    const words = { off: 'Lad agenter bruge USB', lost: 'USB: ingen forbindelse', refused: 'USB: log ind i hubben', idle: 'Agenter kan bede om USB', asking: 'En agent beder om en USB-enhed' }[app.usb] || 'En agent bruger en USB-enhed';
    const active = app.usb === 'active';
    return el('div', 'rows', row('usb', active || app.usb === 'asking' ? el('i', 'dot ask') : icon('usb'), words),
      active && button('usb-stop', 'row', () => tell('usb-stop'), icon('stop'), el('span', '', 'Stop brug af USB')));
  }
  const row = (key, mark, words) => button(key, 'row', () => go(key === 'login' || key === 'work' ? 'main' : key), mark, el('span', '', words));
  const go = (what) => { if (APP) leave(); tell(what); }; // ruden lukker, og så skal den ikke hente mere
  document.addEventListener('click', async (e) => {
    const key = e.target.closest?.('[data-key]')?.dataset.key;
    if (!key || sent.has(key)) return; // et tryk mere, før det første er afsluttet
    sent.add(key);
    draw();
    try { await presses[key](); } catch { /* fejlen står ved det, den handler om */ } finally {
      if (key !== 'app-install') sent.delete(key); // appen genstarter og melder selv, hvis det ikke gik
      draw();
    }
  });

  // --- Forbrug ---
  function limit(w, owner) {
    const over = Date.parse(w.resets_at) < Date.now(), used = Math.round(w.used_percent); // tallet gælder ikke mere, når grænsen er nulstillet
    const fill = el('i', ''), at = new Date(w.resets_at || NaN);
    fill.style.width = over ? '0' : `${Math.min(100, Math.max(1.5, used))}%`;
    return el('div', `limit ${over ? '' : used >= 90 ? 'crit' : used >= 75 ? 'warn' : ''}`.trim(),
      el('p', '', el('span', '', limitName(w.label, owner)), !over && el('b', '', `${used} %`)), el('span', 'bar', fill),
      el('small', '', over ? 'er nulstillet' : Number.isNaN(at.getTime()) ? '' : `nulstilles ${when(at)}`));
  }
  function account(s) {
    const dot = el('i', ''), seen = s.windows || [];
    dot.style.background = s.color;
    const why = s.status === 'expired' ? 'Skal logges ind igen' : s.status !== 'ok' ? 'Ingen tal lige nu' : !seen.length ? 'Der er ikke kommet tal endnu' : '';
    const old = s.stale_since || (Date.now() / 1000 - usage.updated_at > 900 && usage.updated_at);
    return el('div', 'acc', el('h2', 'who', dot, el('span', '', agent(s.name))),
      why ? el('p', 'soft', why) : el('div', 'limits', ...seen.map((w) => limit(w, agent(s.name)))),
      !why && old && el('p', 'soft', `Tal fra ${when(new Date(old * 1000))}`));
  }
  const loggedIn = (s) => s.status !== 'logged_out' && !/^Kontoen er ikke logget ind/.test(s.error || '');

  // --- Opdateringer ---
  const hubBusy = () => ['running', 'restarting', 'waiting_for_agents'].includes(hub?.job?.status);
  function update({ name, sub, bad, btn, wait, btns }) {
    return el('div', 'up', el('div', '', el('div', 'words', el('div', 'name', name), sub && el('div', bad ? 'sub bad' : 'sub', sub)), btn),
      wait && el('span', 'bar wait', el('i', '')), btns && el('div', 'btns', ...btns));
  }
  const steps = (from, to) => [from, to].filter(Boolean).join(' → ');
  function hubRow() {
    if (!hub) return null;
    const name = 'AI CLI Hub', job = hub.job || {}, n = hub.active_agents?.length || 0;
    const no = button('hub-no', 'btn', () => { question = ''; }, 'Fortryd');
    if (away) return update({ name, sub: waits > 60 ? 'Hubben svarer ikke endnu. Der prøves stadig.' : 'Hubben starter igen …', wait: true });
    if (job.status === 'waiting_for_agents') {
      if (question === 'now') return update({ name, sub: 'Det, agenterne er i gang med, bliver afbrudt.', btns: [button('hub-now', 'btn lead', forceHub, 'Genstart'), no] });
      return update({ name, sub: `Venter på, at ${n ? many(n) : 'agenterne'} bliver færdig${n === 1 ? '' : 'e'}`, wait: true,
        btns: [button('hub-ask-now', 'btn', () => { question = 'now'; }, 'Genstart nu'), button('hub-cancel', 'btn', cancelHub, 'Annullér')] });
    }
    if (hubBusy()) return update({ name, sub: job.status === 'restarting' ? 'Hubben starter igen …' : /image|docker/i.test(job.phase || '') || !job.phase ? 'Opdaterer …' : job.phase, wait: true });
    if (question === 'agents') {
      return update({ name, sub: `${many(n).replace(/^./, (c) => c.toUpperCase())} er i gang. Genstarter hubben nu, bliver arbejdet afbrudt.`,
        btns: [button('hub-wait', 'btn lead', () => answer('wait'), 'Vent på dem'), button('hub-force', 'btn', () => answer('force'), 'Genstart nu'), no] });
    }
    if (question === 'restart') return update({ name, sub: 'Hubben genstarter, og åbne terminaler bliver lukket. Samtalerne bliver gemt.', btns: [button('hub-yes', 'btn lead', () => answer('ask'), 'Genstart'), no] });
    const why = problem || (job.status === 'error' && Date.now() / 1000 - job.updated_at < 3600 && (job.phase || 'Det lykkedes ikke'));
    if (!hub.update_available || hub.fetch_error) return why ? update({ name, sub: why, bad: true }) : done ? update({ name, sub: `Opdateret til ${done}` }) : null;
    const change = steps(hub.current_version, hub.local_rebuild_available ? hub.local_src_version : hub.latest_version); // serveren vælger på samme måde
    return update({ name, sub: why || change, bad: Boolean(why), btn: hub.can_self_update ? button('hub', 'btn lead', startHub, why ? 'Prøv igen' : 'Opdatér') : button('settings', 'btn', () => go('settings'), 'Se hvordan') });
  }
  function appRow() {
    if (!APP || !app) return null;
    const name = 'Appen', sub = steps(app.version, app.new_version);
    if (app.state === 'installing') return update({ name, sub: 'Appen starter igen …', wait: true });
    if (app.state === 'ready') return update({ name, sub, btn: button('app-install', 'btn lead', () => tell('app-install'), 'Genstart og opdatér') });
    if (['stuck', 'not_fetched', 'rejected'].includes(app.state)) return update({ name, sub, btn: button('app-download', 'btn lead', () => tell('app-download'), 'Hent den nye') });
    return null;
  }
  function programRow(c) {
    const name = PROGRAM[c.id], run = () => startProgram(c.id), mine = pressed.has(c.id);
    if (!name || !c.installed || c.paused || !c.can_update) return null;
    if (c.job?.status === 'running') return update({ name, sub: 'Opdaterer …', wait: true });
    if (mine && c.job?.status === 'error') return update({ name, sub: 'Det lykkedes ikke', bad: true, btn: button(`cli-${c.id}`, 'btn', run, 'Prøv igen') });
    if (c.update_available) return update({ name, sub: steps(c.version, c.latest), btn: button(`cli-${c.id}`, 'btn lead', run, 'Opdatér') });
    if (mine) return update({ name, sub: c.version ? `Har nu ${c.version}` : 'Har nu den nyeste' });
    // Gemini fortæller ikke, om der er nyt. Den kan kun bedes om selv at se efter.
    if (c.id !== 'agy') return null;
    const ask = update({ name, sub: 'ny version vises ikke her', btn: button('cli-agy', 'btn', run, 'Hent nyeste') });
    ask.classList.add('quiet');
    return ask;
  }
  function updates() {
    const rows = [hubRow(), appRow(), ...(clis || []).map(programRow)].filter(Boolean);
    const unseen = [(failed.hub || hub?.fetch_error) && !hubBusy() && 'hubben', APP && app?.state === 'offline' && 'appen',
      ...(failed.clis ? ['programmerne'] : (clis || []).filter((c) => c.installed && !c.paused && c.id !== 'agy' && PROGRAM[c.id] && !c.latest).map((c) => PROGRAM[c.id]))].filter(Boolean);
    const looking = searching || (APP && ['idle', 'checking'].includes(app?.state)) || (!hub && !failed.hub) || (!clis && !failed.clis);
    const news = rows.some((r) => !r.classList.contains('quiet'));
    const again = button('again', 'link', () => { if (APP) tell('app-check'); return refresh(true); }, 'Søg igen');
    return el('section', '', el('div', 'head', el('h2', '', 'Opdateringer'), !looking && again),
      looking ? el('p', 'calm', 'Ser efter nyt …') : unseen.length ? el('p', 'soft', `Der kunne ikke ses efter nyt til ${list(unseen)}.`) : !news && el('p', 'calm', icon('check'), 'Alt er opdateret'),
      ...rows);
  }

  // --- Tegning ---
  function working() {
    const asks = (work?.chats || []).filter((c) => c.agents.some((a) => a.ask)).length, busy = (work?.n || 0) - asks;
    if (!asks && busy < 1) return null;
    const words = [asks && (asks === 1 ? 'En samtale venter på dit svar' : `${asks} samtaler venter på dit svar`), busy > 0 && `${many(busy)} arbejder`].filter(Boolean).join(' · ');
    return el('div', 'rows', row('work', el('i', asks ? 'dot ask' : 'dot'), words.replace(/^./, (c) => c.toUpperCase())));
  }
  function content() {
    if (login) return [el('div', 'rows', row('login', icon('user'), 'Log ind i AI CLI Hub')), appRow() && el('section', '', appRow())];
    const accounts = (usage?.subscriptions || []).filter(loggedIn);
    const why = offline && !away && !hubBusy() ? 'Der er ikke forbindelse til hubben lige nu' : '';
    return [
      why && el('section', '', el('p', 'bad', why)),
      working(),
      control(),
      usb(),
      (accounts.length || usage || !why) && el('section', '', el('div', 'head', el('h2', '', 'Forbrug')),
        ...(accounts.length ? accounts.map(account) : [el('p', 'soft', usage ? 'Ingen konti er logget ind' : failed.usage ? 'Ingen tal lige nu' : 'Henter tal …')])),
      why ? appRow() && el('section', '', appRow()) : updates(),
    ];
  }
  function draw() {
    const next = el('div', '', ...content());
    if (next.childNodes.length === box.childNodes.length && [...next.childNodes].every((n, i) => n.isEqualNode(box.childNodes[i]))) return;
    const key = box.contains(document.activeElement) && document.activeElement.dataset.key;
    box.replaceChildren(...next.childNodes);
    if (key) (box.querySelector(`[data-key="${key}"]`) || main).focus();
  }
  function fit() {
    const now = Math.ceil(box.offsetHeight + menu.offsetHeight + 22); // kant og luft udenom
    if (!ready || now === height) return;
    height = now;
    tell(`height/${now}`);
  }

  // --- Hentning ---
  const part = (name, path, take) => async () => {
    try { const d = await api(path()); failed[name] = false; take(d); } catch { failed[name] = true; }
    draw();
  };
  let force = false;
  const getUsage = part('usage', () => '/api/usage?refresh=false', (d) => {
    usage = { updated_at: d.updated_at, subscriptions: d.subscriptions || [] };
    try { localStorage.setItem(KEY, JSON.stringify(usage)); } catch {}
  });
  const getWork = part('work', () => '/api/working', (d) => { work = d; });
  const getHub = part('hub', () => `/api/hub/update?refresh=${force}`, seenHub);
  const askClis = part('clis', () => `/api/clis?refresh=${force}`, (d) => { clis = d.clis || []; });
  async function getClis() {
    await askClis();
    if (clis?.some((c) => c.job?.status === 'running')) later('clis', 2000, getClis); // også når svaret udeblev denne gang
  }
  // Svarer ja, når hubben er en anden udgave, og siden derfor er ved at blive hentet på ny
  function seenHub(d) {
    hub = { ...hub, ...d };
    away = false;
    if (version && d.current_version !== version) { renew(d.current_version); return true; }
    version = d.current_version;
    if (question === 'now' ? hub.job?.status !== 'waiting_for_agents' : hubBusy()) question = ''; // der er ikke mere at svare på
    if (hubBusy()) follow();
    return false;
  }
  let busy = null;
  function refresh(look = false) {
    if (busy) return look ? busy.then(() => refresh(true)) : busy;
    theme();
    force = look;
    searching = look;
    busy = Promise.all([getUsage(), getWork(), getHub(), getClis()]).finally(() => {
      busy = null;
      force = searching = false;
      draw();
      if (offline) later('retry', 4000, () => refresh());
    });
    draw();
    return busy;
  }
  function tick() { later('tick', 30000, () => { getUsage(); getWork(); tick(); }); }

  // --- Opdatering af hubben ---
  const cannot = (e) => { problem = e.status && e.message || 'Det blev ikke sat i gang. Prøv igen.'; };
  // Hubben kan være opdateret et andet sted fra, siden linjen blev tegnet. Serveren siger ikke nej til at gøre det igen.
  async function stillNew() {
    try {
      if (seenHub(await api(`/api/hub/update?refresh=false`))) return false;
    } catch (e) { cannot(e); return false; }
    return !hubBusy() && hub.update_available && !hub.fetch_error;
  }
  async function startHub() {
    problem = done = '';
    lag = 0;
    if (!await stillNew()) return undefined;
    if (hub.no_downtime) return sendHub('wait');
    question = hub.active_agents?.length ? 'agents' : 'restart';
    return undefined;
  }
  async function answer(policy) {
    if (await stillNew()) return sendHub(policy);
    question = '';
    return undefined;
  }
  async function sendHub(policy) {
    question = '';
    try {
      const res = await api('/api/hub/update', { source: 'auto', channel: hub.channel, restart_policy: policy });
      Object.assign(hub, { job: res.job, active_agents: res.active_agents || [] });
      if (res.blocked) question = 'agents'; else follow();
    } catch (e) { cannot(e); }
  }
  const forceHub = async () => { question = ''; await api('/api/hub/update/force-restart', {}).catch(cannot); follow(); };
  const cancelHub = async () => { await api('/api/hub/update/cancel', {}).catch(cannot); follow(); };
  // Hubben kan være væk et øjeblik undervejs. Så spørges der, til den svarer igen.
  function follow() {
    later('hub', 1500, async () => {
      let st;
      try { st = await api('/api/hub/update/status'); } catch {
        if (!login) { away = true; waits += 1; follow(); }
        return draw();
      }
      away = false;
      waits = 0;
      const was = hubBusy();
      seenHub(st);
      if (was && !hubBusy()) {
        // Den gamle udgave kan nå at svare "færdig", lige før den nye tager over
        if (st.job?.status === 'done' && st.job.new_version && st.job.new_version !== st.current_version && lag++ < 40) hub.job = { status: 'restarting', updated_at: st.job.updated_at };
        else { if (st.job?.status === 'done') done = st.current_version; getHub(); }
        if (hubBusy()) follow();
      }
      return draw();
    });
  }
  // Den nye udgave kan have en ny side, så den hentes. Den husker, hvad der skete.
  function renew(now) {
    try { sessionStorage.setItem(KEY, JSON.stringify({ app, done: now })); } catch {}
    if (APP) tell(RELOAD); else location.reload();
  }
  async function startProgram(id) {
    const job = await api(`/api/clis/${id}/update`, {}).then((d) => d.job, () => ({ status: 'error' }));
    pressed.add(id);
    clis = clis?.map((c) => (c.id === id ? { ...c, job } : c));
    if (job.status === 'error') return;
    later('clis', 2000, getClis);
  }

  // --- Åben og lukket ---
  function seenApp(state) {
    app = state || app;
    sent.delete('app-install');
    if (open && app?.state === 'idle') tell('app-check'); // appen ved det ikke endnu
  }
  function show() {
    open = true;
    refresh();
    tick();
  }
  function leave() {
    open = false;
    question = done = problem = '';
    pressed.clear();
    Object.values(timers).forEach(clearTimeout);
  }
  const hide = () => { if (APP) { leave(); draw(); tell('hide'); } };
  window.__panel = {
    shown(state) { line = line.filter((x) => x !== 'hide'); open = true; seenApp(state); main.focus(); show(); },
    app(state) { seenApp(state); draw(); },
    left: hide,
  };
  if (!APP) document.addEventListener('visibilitychange', () => (document.hidden ? leave() : show()));

  // Pilene og Tab går gennem alt, der kan trykkes på. I appen på Mac springer Tab ellers knapper over.
  addEventListener('keydown', (e) => {
    if (e.key === 'Escape') { e.preventDefault(); return hide(); }
    const step = e.key === 'ArrowDown' || (e.key === 'Tab' && !e.shiftKey) ? 1 : e.key === 'ArrowUp' || e.key === 'Tab' ? -1 : 0;
    if (!step || e.metaKey || e.ctrlKey || e.altKey) return undefined;
    e.preventDefault();
    const all = [...main.querySelectorAll('button')], at = all.indexOf(document.activeElement);
    return all.at(at < 0 ? (step > 0 ? 0 : -1) : (at + step) % all.length).focus();
  });
  // Et klik ved siden af lukker
  document.body.addEventListener('mousedown', (e) => { if (e.target === document.body) hide(); });
  addEventListener('contextmenu', (e) => e.preventDefault());
  matchMedia('(prefers-color-scheme:light)').addEventListener('change', theme);

  menu.append(...[APP && row('ask', icon('edit'), 'Nyt spørgsmål'), row('main', icon('screen'), 'Åbn AI CLI Hub'), APP && row('quit', icon('power'), 'Afslut')].filter(Boolean));
  theme();
  draw();
  new ResizeObserver(fit).observe(box);
  // Hvilken udgave siden kom fra, så den kan se, når hubben er en anden
  fetch('/api/health').then((r) => r.json()).then((h) => { version ||= h.version; }).catch(() => {});
  if (APP ? back && document.hasFocus() : !document.hidden) show();
  const start = () => { ready = true; height = Math.ceil(box.offsetHeight + menu.offsetHeight + 22); tell(`ready/${height}`); };
  if (document.readyState === 'complete') start(); else addEventListener('load', start);
})();
