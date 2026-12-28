// Forbindelsen til hubben og alt, agenten må i browseren. Panelet viser det og stiller spørgsmålene.
// Et ja gælder én samtale. Det slutter ved Stop, efter en halv time uden handlinger, når forbindelsen ryger, og når skærmen låses.
import { IDLE_MS, QUIET_MS, blockedWhy, hostOf, loadRules, newer, patternOf, siteOf } from './regler.js';

const MANIFEST = chrome.runtime.getManifest();
const VERSION = MANIFEST.version;
// Udvidelsen fra Chrome- eller Edge-butikken opdaterer sig selv, så den må ikke bede brugeren hente en zip fra hubben
const FROM_STORE = Boolean(MANIFEST.update_url);
const panels = new Set();
const SYNC_SITES = ['https://claude.ai', 'https://chatgpt.com', 'https://chat.openai.com', 'https://gemini.google.com'];
const SYNC_ORIGINS = SYNC_SITES.map(patternOf);
let link = null, always = [], wants = null, free = false, chatSync = null, lastChatSync = null, socket = null, online = false, latest = '', tries = 0, again = 0;
let control = null, ask = null, card = null, last = ''; // last: hvorfor styringen sluttede
const lastRecentByHost = new Map();

const hubs = () => [link?.hub, ...(link?.hubs || [])]; // alle de adresser, hubben selv er åbnet på
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const ready = (async () => {
  // Sider, udvidelsen er lagt ind i, må ikke kunne læse nøglen
  await chrome.storage.local.setAccessLevel?.({ accessLevel: 'TRUSTED_CONTEXTS' });
  await loadRules();
  ({ link = null, always = [], wants = null, chatSync = null, lastChatSync = null } = await chrome.storage.local.get(['link', 'always', 'wants', 'chatSync', 'lastChatSync']));
  await lookup();
})();
let panelQueue = ready;

// --- Panelet ---
const shape = () => ({
  type: 'state', linked: !!link, online, name: link?.name || '', hub: link?.hub || '', hubs: hubs(), always, wants, free, chatSync, lastChatSync, ask, card: card && { ...card, done: undefined }, last, missing,
  store: FROM_STORE, update: !FROM_STORE && newer(latest, VERSION) ? latest : '', version: VERSION,
  control: control && { chat: control.chat, title: control.title, tab: control.current, paused: control.paused, tabs: [...control.tabs.keys()], since: control.since },
});
function paint() {
  const s = shape();
  for (const p of panels) try { p.postMessage(s); } catch {}
  chrome.action.setBadgeText({ text: ask || card ? '?' : control ? '●' : '' });
  chrome.action.setBadgeBackgroundColor({ color: '#d97757' });
}
chrome.action.onClicked.addListener((tab) => {
  // Et tryk på ikonet giver også lov til at læse netop den fane, så »Tag siden med« virker uden flere spørgsmål
  if (chrome.sidePanel?.open) chrome.sidePanel.open({ windowId: tab.windowId }).catch(() => {});
  else chrome.windows.create({ url: 'panel.html', type: 'popup', width: 420, height: 760 });
});
chrome.runtime.onConnect.addListener((port) => {
  if (port.sender?.id !== chrome.runtime.id) return port.disconnect();
  if (port.name === 'side') return fromPage(port);
  if (port.name !== 'panel' || port.sender.tab && !port.sender.url?.startsWith(chrome.runtime.getURL('panel.html'))) return port.disconnect();
  panels.add(port);
  port.onDisconnect.addListener(() => { panels.delete(port); setTimeout(connect, 5000); });
  port.onMessage.addListener((m) => { panelQueue = panelQueue.then(() => fromPanel(m)).catch((e) => console.warn(e.message)); });
  ready.then(lookup).then(() => { connect(); paint(); });
});

async function fromPanel(m) {
  if (m.type === 'linked') { ({ link = null } = await chrome.storage.local.get('link')); last = ''; socket?.close(); socket = null; connect(); }
  else if (m.type === 'unlink') await forget();
  else if (m.type === 'answer' && ask?.id === m.ask) {
    const was = ask;
    ask = null;
    if (m.ok) await halt(was.chat, false);
    const ok = !!m.ok && await begin(was.chat, was.title, m.window, m.tab);
    say({ type: 'answer', ask: was.id, ok });
  } else if (m.type === 'start') { await halt(m.chat, false); if (await begin(m.chat, m.title, m.window, m.tab)) say({ type: 'control', state: 'active', chat: m.chat }); }
  else if (m.type === 'stop') { await halt(control?.chat); await end('Du stoppede den'); }
  else if (m.type === 'free') await setFree(m.on);
  else if (m.type === 'said') await said(m.chat, m.tab);
  else if (m.type === 'card' && card?.id === m.id) card.done(m.answer);
  else if (m.type === 'show' && control?.current) { const t = await chrome.tabs.update(control.current, { active: true }); chrome.windows.update(t.windowId, { focused: true }); }
  else if (m.type === 'forget-site') { always = always.filter((s) => s !== m.site); await chrome.storage.local.set({ always }); await giveBack([m.site]); }
  else if (m.type === 'chat-sync-toggle') await setChatSync(m.on);
  else if (m.type === 'chat-sync-now') await syncChatsNow(m.tabId || null, !m.manual);
  else if (m.type === 'seen') last = '';
  else if (m.type === 'regained') await lookup();
  paint();
}

// Spørg brugeren i panelet. Er panelet lukket, står der et mærke på ikonet.
function question(c, kind, more, ms = 90000) {
  return new Promise((resolve) => {
    const id = crypto.randomUUID();
    const done = (answer) => { if (card?.id !== id) return; clearTimeout(timer); card = null; paint(); resolve(answer); };
    const timer = setTimeout(() => done('late'), ms);
    card?.done('no');
    card = { id, kind, ...more, done };
    paint();
    if (!panels.size) for (const t of c.tabs.keys()) reframe(t, 'Agenten spørger om noget. Åbn panelet');
  }).then((answer) => {
    if (c !== control) throw new Error('Styringen er slut');
    c.last = Date.now();
    for (const t of c.tabs.keys()) reframe(t);
    if (answer === 'late') throw new Error('Brugeren har ikke svaret. Skriv i samtalen, at der ligger et spørgsmål i browserens sidepanel, og prøv igen bagefter.');
    if (answer === 'no') throw new Error('Brugeren sagde nej');
    return answer;
  });
}

// --- Forbindelsen til hubben. Kun mens panelet er åbent, eller der styres ---
const say = (m) => { if (socket?.readyState === 1) socket.send(JSON.stringify(m)); };
function connect() {
  clearTimeout(again);
  if (!link || !(panels.size || control)) { if (socket) { socket.close(); socket = null; online = false; } return; }
  if (socket && socket.readyState <= 1) return;
  const s = socket = new WebSocket(`${link.hub.replace(/^http/, 'ws')}/ws/browser`);
  s.onopen = () => s.send(JSON.stringify({ type: 'hello', key: link?.key, version: VERSION })); // nøglen sendes i en besked, aldrig i adressen
  s.onmessage = (e) => { if (s === socket) heard(JSON.parse(e.data)).catch((err) => console.warn(err.message)); };
  s.onclose = () => {
    if (s !== socket) return;
    socket = null;
    online = false;
    ask = null;
    if (control) end('Forbindelsen til hubben blev afbrudt');
    if (link && panels.size) again = setTimeout(connect, Math.min(15000, 1000 * 2 ** tries++));
    paint();
  };
}
// Beskederne holder også udvidelsen vågen, så længe den er i brug
setInterval(() => {
  say({ type: 'ping' });
  if (control && Date.now() - control.last > IDLE_MS) end('Der var ikke sket noget i en halv time');
}, 20000);

async function heard(m) {
  if (m.type === 'registered') {
    online = true;
    tries = 0;
    latest = m.extension || '';
    if (link) { Object.assign(link, { name: m.name, hubs: m.hubs || [] }); await chrome.storage.local.set({ link }); }
  } else if (m.type === 'hubs') { if (link) { link.hubs = m.hubs; await chrome.storage.local.set({ link }); } }
  else if (m.type === 'gone') { await forget(false); last = 'Hubben kender ikke browseren mere. Forbind den igen.'; }
  else if (m.type === 'ask') { if (control) say({ type: 'answer', ask: m.ask, ok: false }); else if (!await yesAlready(m)) ask = { id: m.ask, chat: m.chat, title: m.title, why: m.why }; }
  else if (m.type === 'ask_end') { if (ask?.id === m.ask) ask = null; }
  else if (m.type === 'stop') { if (/^(Du stoppede|Der blev logget ud)/.test(m.why)) await halt(control?.chat || ask?.chat); ask = null; if (control) await end(m.why, false); if (free && m.why === 'Agenten er færdig') last = ''; }
  else if (m.type === 'command') return command(m);
  else return;
  paint();
}
async function forget(tell = true) {
  await end('Browseren blev koblet fra');
  const was = link, sites = always;
  link = null;
  online = false;
  always = [];
  const all = free;
  wants = null;
  free = false;
  chatSync = null;
  lastChatSync = null;
  await chrome.storage.local.remove(['link', 'chat', 'always', 'wants', 'chatSync', 'lastChatSync']);
  await giveBack([...sites, ...SYNC_SITES, was?.hub].filter(Boolean), all);
  if (tell && was) await fetch(`${was.hub}/api/browser/me`, { method: 'DELETE', credentials: 'omit', headers: { Authorization: `Bearer ${was.key}` } }).catch(() => {});
  const s = socket;
  socket = null;
  s?.close();
}

// --- Styringen begynder og slutter ---
// tabId: den fane, brugeren selv har taget med. Kan den ikke bruges, begynder styringen slet ikke.
async function begin(chat, title, windowId, tabId) {
  const tab = tabId ? await chrome.tabs.get(tabId).catch(() => null) : null, site = tab ? siteOf(tab.url) : '';
  if (tabId) {
    const why = !tab ? 'Fanen er lukket' : blockedWhy(tab.url, hubs()) || (await chrome.permissions.contains({ origins: [patternOf(site)] }) ? '' : `Browseren gav ikke lov til at bruge ${hostOf(site)}`);
    if (why) { last = `${why}. Styringen er ikke begyndt.`; return false; }
  }
  const wide = !!site && !!control?.wide;
  await end('En anden samtale tog over', true, site);
  last = '';
  const c = control = { chat, title: title || 'Samtale', window: windowId, tabs: new Map(), made: new Set(), current: null, group: null, now: new Set(), since: Date.now(), last: Date.now(), touched: 0, acted: 0, paused: false, nr: 1, wide, wired: new Set(), did: [], wrote: new Set() };
  if (tab) {
    c.now.add(site);
    c.current = tab.id;
    await take(c, tab);
  }
  connect();
  return c === control;
}
// keep: en side, den næste samtale har fået lov til i samme øjeblik
async function end(why, tell = true, keep = '') {
  const c = control;
  if (!c) return;
  control = null;
  last = why;
  if (tell) say({ type: 'control', state: 'off', chat: c.chat });
  card?.done('no');
  for (const id of [...c.wired]) unwire(c, id);
  for (const id of c.tabs.keys()) {
    try { await chrome.scripting.executeScript({ target: { tabId: id }, func: () => globalThis.__aihub?.(location.origin, 'frame', false) }); } catch {} // fanen er lukket eller et andet sted
    if (!c.made.has(id)) await chrome.tabs.ungroup(id).catch(() => {}); // brugerens egen fane
  }
  if (c.group) await chrome.tabGroups.update(c.group, { title: 'Agenten er færdig', color: 'grey' }).catch(() => {});
  await giveBack([...c.now].filter((s) => s !== keep && !always.includes(s)), c.wide && !keep);
  if (!panels.size) connect();
  paint();
}
// Tilladelser, der kun gjaldt nu, gives tilbage til browseren. Hubbens egen og de faste bliver.
async function giveBack(sites, wide = false) {
  if (free) return; // der er givet lov til alle sider én gang for alle
  const kept = new Set([link?.hub, ...always, ...(chatSync ? SYNC_SITES : [])].filter(Boolean).map(patternOf));
  const origins = [...new Set(sites.map(patternOf))].filter((p) => !kept.has(p));
  if (wide) origins.push('<all_urls>'); // tager også de faste med sig. Panelet henter dem igen ved næste klik, uden at browseren spørger
  if (origins.length) await chrome.permissions.remove({ origins }).catch(() => {});
  await lookup();
}
let missing = [];
async function lookup() {
  const wanted = [...new Set([link?.hub, ...always, ...(chatSync ? SYNC_SITES : [])].filter(Boolean).map(patternOf))];
  missing = [];
  const all = await chrome.permissions.contains({ origins: ['<all_urls>'] });
  // Har brugeren fjernet adgangen i browserens egne indstillinger, gælder »Spørg ikke mere« ikke længere. Ellers kom det igen af sig selv ved det næste ja til billeder.
  if (wants && !all) { wants = false; await chrome.storage.local.set({ wants }); }
  free = wants === true && all;
  for (const p of wanted) if (!await chrome.permissions.contains({ origins: [p] })) missing.push(p);
}
// Lov én gang for alle: agenten bruger alle sider uden at spørge. Banker, betaling og adgangskoder er stadig spærret.
async function setFree(on) {
  const had = free;
  wants = !!on;
  free = false;
  await chrome.storage.local.set({ wants });
  if (!wants && had) await giveBack([], true);
  await lookup();
}
for (const e of [chrome.permissions.onAdded, chrome.permissions.onRemoved]) e.addListener(() => ready.then(lookup).then(paint)); // kan også slås fra i browserens egne indstillinger
// Et tryk på Stop gælder, til brugeren selv skriver igen. Ellers kunne agenten bare begynde forfra.
async function halt(chat, on = true) {
  if (!chat) return;
  const { halted = [] } = await chrome.storage.session.get('halted');
  await chrome.storage.session.set({ halted: [...halted.filter((c) => c !== chat), ...(on ? [chat] : [])].slice(-50) });
}
const SPOKE_MS = 10 * 60 * 1000; // så længe hører siden, brugeren skrev fra, med til samtalen
const usable = (tab) => tab && siteOf(tab.url) && !blockedWhy(tab.url, hubs());
async function yesAlready(m) {
  if (!free || (await chrome.storage.session.get('halted')).halted?.includes(m.chat) || await chrome.idle.queryState(60) === 'locked') return false;
  // Kun når brugeren lige har skrevet i panelet, får samtalen den side med, han skrev fra. Ellers åbner agenten sin egen fane.
  const { spoke } = await chrome.storage.session.get('spoke'), mine = spoke?.chat === m.chat && Date.now() - spoke.at < SPOKE_MS;
  const from = mine && await chrome.tabs.get(spoke.tab).catch(() => null), tab = usable(from) && siteOf(from.url) === spoke.site ? from : null;
  const windowId = tab?.windowId ?? (await chrome.windows.getLastFocused({ windowTypes: ['normal'] }).catch(() => null))?.id;
  const ok = await begin(m.chat, m.title, windowId, tab?.id ?? null);
  if (ok) say({ type: 'answer', ask: m.ask, ok });
  return ok;
}
// Brugeren skrev i panelet. Den side, han står på, følger med, så »den her side« også er agentens.
async function said(chat, tabId) {
  await halt(chat, false);
  const c = control, tab = tabId && await chrome.tabs.get(tabId).catch(() => null);
  await chrome.storage.session.set({ spoke: tab ? { chat, tab: tab.id, site: siteOf(tab.url), at: Date.now() } : null });
  if (free && c?.chat === chat && usable(tab) && !c.tabs.has(tab.id)) await take(c, tab);
}
chrome.idle.onStateChanged.addListener((state) => { if (state === 'locked') end('Skærmen blev låst'); });

// --- Fanerne ---
async function take(c, tab, made = false) {
  if (!c.tabs.has(tab.id)) c.tabs.set(tab.id, c.nr++);
  if (made) c.made.add(tab.id);
  try {
    c.group = await chrome.tabs.group(c.group ? { tabIds: tab.id, groupId: c.group } : { tabIds: tab.id });
    await chrome.tabGroups.update(c.group, { title: 'Agenten arbejder', color: 'orange' });
  } catch {} // vinduet kan ikke have grupper
  reframe(tab.id);
}
const words = (c) => (c.paused ? 'Agenten venter, mens du bruger siden' : 'Agenten arbejder her');
const may = (c, site) => site && (free || c.now.has(site) || always.includes(site));
async function reframe(tabId, say) {
  const c = control;
  try {
    const tab = await chrome.tabs.get(tabId), site = siteOf(tab.url);
    if (c && c === control && c.tabs.has(tabId) && may(c, site) && !blockedWhy(tab.url, hubs())) await exec(c, tab, site, 'frame', true, say || words(c));
  } catch {} // ikke hentet endnu
}
chrome.tabs.onCreated.addListener((tab) => { // en ny fane, som agentens tryk åbnede
  const c = control;
  if (c && c.tabs.has(tab.openerTabId) && Date.now() - c.acted < 3000) take(c, tab, true).then(() => { c.current = tab.id; paint(); });
});
chrome.tabs.onRemoved.addListener((id) => {
  control?.wired.delete(id);
  if (!control?.tabs.delete(id)) return;
  if (control.current === id) control.current = [...control.tabs.keys()].at(-1) || null;
  paint();
});
chrome.tabs.onUpdated.addListener((id, change) => {
  const c = control;
  if (!c?.tabs.has(id)) return;
  // Er fanen gået videre til en side uden et ja, må musen ikke være knyttet til den
  if (change.url && (!may(c, siteOf(change.url)) || blockedWhy(change.url, hubs()))) unwire(c, id);
  if ('groupId' in change && c.group && change.groupId !== c.group) { // brugeren trak fanen ud af gruppen og tog den dermed tilbage
    chrome.scripting.executeScript({ target: { tabId: id }, func: () => globalThis.__aihub?.(location.origin, 'frame', false) }).catch(() => {});
    unwire(c, id);
    c.tabs.delete(id);
    if (c.current === id) c.current = [...c.tabs.keys()].at(-1) || null;
    paint();
  } else if (change.status) { reframe(id); if (change.status === 'complete') paint(); }
});
let switches = 0;
chrome.tabs.onActivated.addListener(() => { switches++; });

// --- Automatisk og manuel synk af chats fra Claude, ChatGPT og Gemini ---
const isSyncSite = (url) => { const s = siteOf(url); return SYNC_SITES.includes(s) ? s : ''; };

async function sendSyncedChats(chats, auto = true) {
  if (!link || !chats?.length) return null;
  try {
    const r = await fetch(`${link.hub}/api/browser/sync-chats`, {
      method: 'POST', credentials: 'omit',
      headers: { Authorization: `Bearer ${link.key}`, 'Content-Type': 'application/json' },
      body: JSON.stringify({ chats, auto }),
    });
    if (!r.ok) return null;
    const d = await r.json();
    if (d.imported || d.updated || !auto) {
      const first = d.chats?.[0];
      lastChatSync = { at: Math.floor(Date.now() / 1000), imported: d.imported || 0, updated: d.updated || 0, title: first?.title || lastChatSync?.title || '', chatId: first?.chat_id || '' };
      await chrome.storage.local.set({ lastChatSync });
      paint();
    }
    return d;
  } catch { return null; }
}

async function fetchKnownTimestamps() {
  if (!link) return {};
  try {
    const r = await fetch(`${link.hub}/api/browser/sync-status`, { credentials: 'omit', headers: { Authorization: `Bearer ${link.key}` } });
    if (!r.ok) return {};
    return (await r.json()).known || {};
  } catch { return {}; }
}

async function injectAndCollect(tabId, mode = 'active', known = {}) {
  try {
    await chrome.scripting.executeScript({ target: { tabId }, files: ['chat_sync.js'] });
    const [{ result }] = await chrome.scripting.executeScript({ target: { tabId }, func: (opts) => globalThis.__aihubChatSync?.(opts), args: [{ mode, known }] });
    return result?.chats || [];
  } catch { return []; }
}

async function setChatSync(on) {
  chatSync = on === null ? null : Boolean(on);
  await chrome.storage.local.set({ chatSync });
  if (!chatSync) await giveBack(SYNC_SITES);
  await lookup();
  if (chatSync) await syncChatsNow(null, true);
  paint();
}

async function syncChatsNow(onlyTabId = null, auto = true) {
  await ready;
  if (!link) return;
  const known = await fetchKnownTimestamps();
  const tabs = onlyTabId ? [await chrome.tabs.get(onlyTabId).catch(() => null)].filter(Boolean) : await chrome.tabs.query({});
  const collected = [];
  for (const t of tabs) {
    const site = isSyncSite(t.url);
    if (!site) continue;
    if (!await chrome.permissions.contains({ origins: [patternOf(site)] })) continue;
    const found = await injectAndCollect(t.id, onlyTabId ? 'active' : 'recent', known);
    collected.push(...found);
  }
  if (collected.length) await sendSyncedChats(collected, auto);
}

chrome.runtime.onMessage.addListener((m, sender) => {
  if (sender.id !== chrome.runtime.id || m?.type !== 'aihub_sync_chats') return;
  ready.then(() => { if (chatSync && link && Array.isArray(m.chats)) sendSyncedChats(m.chats, m.auto !== false); });
});

chrome.tabs.onUpdated.addListener((id, change, tab) => {
  if (change.status !== 'complete') return;
  ready.then(async () => {
    if (!chatSync || !link) return;
    const site = isSyncSite(tab?.url);
    if (!site || !await chrome.permissions.contains({ origins: [patternOf(site)] })) return;
    const prev = lastRecentByHost.get(site) || 0, runRecent = Date.now() - prev > 4 * 60 * 1000;
    if (runRecent) lastRecentByHost.set(site, Date.now());
    const known = runRecent ? await fetchKnownTimestamps() : {};
    const found = await injectAndCollect(id, runRecent ? 'recent' : 'active', known);
    if (found.length) await sendSyncedChats(found, true);
  });
});

function fromPage(port) {
  const id = port.sender.tab?.id;
  if (!control?.tabs.has(id)) return port.disconnect();
  port.onMessage.addListener((m) => {
    const c = control;
    if (!c?.tabs.has(id)) return;
    if (m.type === 'stop') halt(control?.chat).then(() => end('Du stoppede den på siden'));
    else if (m.type === 'touched') {
      c.touched = Date.now();
      if (!c.paused) pause(c, true);
      clearTimeout(c.calm);
      c.calm = setTimeout(() => { if (c === control) pause(c, false); }, QUIET_MS);
    }
  });
}
function pause(c, on) {
  c.paused = on;
  say({ type: 'control', state: on ? 'paused' : 'active', chat: c.chat });
  for (const t of c.tabs.keys()) reframe(t);
  paint();
}
async function quiet(c) {
  for (const until = Date.now() + 25000; Date.now() - c.touched < QUIET_MS; await wait(200)) {
    if (c !== control) throw new Error('Styringen er slut');
    if (Date.now() > until) throw new Error('Brugeren bruger selv siden lige nu. Vent lidt, og læs den igen.');
  }
}

// --- Rigtig mus og rigtigt tastatur ---
// Mange sider overser tryk, som et program har fundet på. Gennem browserens debugger kommer de som brugerens egne.
// Browseren viser selv en gul besked imens. Kan den ikke knyttes til fanen, siges det. Der trykkes aldrig på en anden måde i stedet.
const OVER = 'Styringen er slut';
async function wire(c, id) {
  if (c.wired.has(id)) return;
  try { await chrome.debugger.attach({ tabId: id }, '1.3'); } catch (e) {
    throw new Error(`Der blev ikke trykket: browseren gav ikke lov til at bruge mus og tastatur i fanen. En anden udvidelse på siden eller en regel på computeren kan spærre for det. Browseren skrev: ${String(e.message).slice(0, 150)}`);
  }
  if (c !== control || !c.tabs.has(id)) { chrome.debugger.detach({ tabId: id }).catch(() => {}); throw new Error(OVER); }
  c.wired.add(id);
  await input(c, id, 'Emulation.setFocusEmulationEnabled', { enabled: true }); // virker også, mens brugeren skriver i panelet
  await wait(300); // den gule besked skubber siden ned
}
function unwire(c, id) { if (c.wired.delete(id)) chrome.debugger.detach({ tabId: id }).catch(() => {}); }
async function input(c, id, method, params) {
  if (c !== control || !c.wired.has(id)) throw new Error(OVER);
  let timer;
  const late = new Promise((r) => { timer = setTimeout(r, 10000, 'late'); });
  const r = await Promise.race([chrome.debugger.sendCommand({ tabId: id }, method, params).then(() => '', (e) => String(e.message || e)), late]);
  clearTimeout(timer);
  if (c !== control) throw new Error(OVER);
  if (r && !c.wired.has(id)) return; // trykket lukkede selv fanen eller gik videre til en anden side
  if (r === 'late') throw new Error('Siden svarede ikke på trykket. Måske viser den en besked, som brugeren skal svare på.');
  if (r) throw new Error(`Browseren kunne ikke trykke i fanen: ${r.slice(0, 150)}`);
}
// Siden skal ikke tro, at det er brugeren, der har taget over, mens agenten trykker
const letGo = (id) => { chrome.scripting.executeScript({ target: { tabId: id }, func: () => globalThis.__aihub?.(location.origin, 'mine', false) }).catch(() => {}); };
chrome.debugger.onDetach.addListener(({ tabId }, reason) => {
  if (control?.wired.delete(tabId) && reason === 'canceled_by_user') halt(control.chat).then(() => end('Du stoppede den i browserens gule besked'));
});
async function press(c, tab, site, nr, done) {
  let at = await exec(c, tab, site, 'aim', nr, false);
  await wire(c, tab.id);
  await quiet(c);
  const mouse = (type, more) => input(c, tab.id, 'Input.dispatchMouseEvent', { type, x: at.x, y: at.y, button: 'none', pointerType: 'mouse', ...more });
  try {
    at = await exec(c, tab, site, 'aim', nr, true);
    for (let i = 0; ; i++) { // siden kan flytte sig eller folde noget ud, når musen kommer
      await mouse('mouseMoved');
      const now = await exec(c, tab, site, 'aim', nr, true), still = Math.hypot(now.x - at.x, now.y - at.y) < 2;
      at = now;
      if (still) break;
      if (i === 4) throw new Error('Siden flytter sig hele tiden, så der blev ikke trykket. Prøv igen.');
      await wait(150);
    }
    c.acted = Date.now();
    await mouse('mousePressed', { button: 'left', buttons: 1, clickCount: 1 });
    done();
    if (c.wired.has(tab.id)) await mouse('mouseReleased', { button: 'left', buttons: 0, clickCount: 1 });
  } finally { letGo(tab.id); }
  return {};
}
async function tap(c, id, k) {
  await input(c, id, 'Input.dispatchKeyEvent', { type: k.text ? 'keyDown' : 'rawKeyDown', ...k });
  const { text, commands, ...up } = k;
  if (c.wired.has(id)) await input(c, id, 'Input.dispatchKeyEvent', { type: 'keyUp', ...up });
}

// --- Det, agenten beder om ---
async function exec(c, tab, site, what, ...given) {
  const job = (async () => {
    const target = { tabId: tab.id };
    await chrome.scripting.executeScript({ target, files: ['side.js'] });
    if (c !== control) throw new Error('Styringen er slut');
    const [r] = await chrome.scripting.executeScript({ target, args: [site, what === 'frame' ? null : words(c), what, ...given],
      // Rammen med Stop skal altid være på siden, før agenten læser eller gør noget
      func: async (site, words, what, ...given) => { if (words) await globalThis.__aihub(site, 'frame', true, words); return globalThis.__aihub(site, what, ...given); } });
    return r.result;
  })();
  const late = new Error('Siden svarede ikke. Måske viser den en besked, som brugeren skal svare på.');
  const res = await Promise.race([job.catch((e) => { throw /Styringen/.test(e.message) ? e : new Error('Browseren kunne ikke nå siden. Den er måske ved at blive hentet. Prøv igen.'); }), wait(20000).then(() => { throw late; })]);
  if (res?.error === 'moved') throw new Error('Fanen gik videre til en anden side imens. Læs den igen.');
  if (!res || res.error) throw new Error(res?.error || 'Siden svarede ikke');
  return res.value;
}
// Hver hjemmeside skal have et ja. Browseren selv giver først adgang, når brugeren har sagt ja, så det kan ikke omgås.
async function allowed(c, url) {
  const why = blockedWhy(url, hubs());
  if (why) throw new Error(`${why}. Brugeren må selv gøre det, der skal gøres dér.`);
  const site = siteOf(url), origins = [patternOf(site)];
  if (may(c, site) && await chrome.permissions.contains({ origins })) return site;
  const answer = await question(c, 'site', { site, host: hostOf(site) });
  if (!await chrome.permissions.contains({ origins })) throw new Error('Browseren fik ikke lov til at bruge siden');
  if (answer === 'always') { always = [...new Set([...always, site])]; await chrome.storage.local.set({ always }); } else c.now.add(site);
  return site;
}
async function settle(c, id, first = 350) {
  await wait(first);
  for (const until = Date.now() + 12000; Date.now() < until; await wait(150)) {
    if (c !== control) throw new Error('Styringen er slut');
    const tab = await chrome.tabs.get(id).catch(() => null);
    if (!tab || tab.status === 'complete') break;
  }
  await wait(150);
}
async function current(c) {
  const tab = c.current && await chrome.tabs.get(c.current).catch(() => null);
  if (!tab) throw new Error('Du har ingen fane endnu. Åbn en side med browser open <adresse>.');
  if (tab.status === 'loading') { await settle(c, tab.id, 0); return chrome.tabs.get(tab.id); }
  return tab;
}
// Hvor er vi nu? Adresse og titel kommer fra siden og sendes derfor som sidens tekst
async function where(c) {
  const tab = c.current && await chrome.tabs.get(c.current).catch(() => null), site = tab && siteOf(tab.url);
  if (!tab) return { page: '' };
  if (!may(c, site) || blockedWhy(tab.url, hubs())) return { note: `Fanen viser nu ${hostOf(site) || 'en side'}, som du ikke har fået lov til at bruge endnu.` };
  const h = await exec(c, tab, site, 'here');
  return { page: `${h.title}\n${h.url}` };
}
const isFront = async (tab) => (await chrome.tabs.query({ active: true, windowId: tab.windowId }))[0]?.id === tab.id;
// Er brugeren gået over til en anden fane, må agenten ikke rive ham væk fra den
async function mayStep(c, windowId) {
  const [front] = await chrome.tabs.query({ active: true, windowId });
  return !c.tabs.size || c.tabs.has(front?.id);
}
// Et endeligt køb eller en betaling skal altid godkendes, også når brugeren ellers har sagt »Spørg ikke mere«. Ordene kommer fra riskOf i side.js.
const BUY = 'købe eller betale';
async function confirmRisk(c, tab, site, risk, name) {
  if (!risk || free && risk !== BUY) return '';
  await question(c, 'risk', { what: risk, name, host: hostOf(site) });
  await quiet(c);
  return ' efter dit ja';
}

// Det, der er gjort, fortælles hubben i almindelige ord, så brugeren kan se det bagefter. Aldrig det skrevne, heller ikke når siden selv gentager det.
const did = (c, site, what) => { c.did.push({ site: hostOf(site), what }); };
const named = (c, name) => { for (const t of c.wrote) name = name.replace(new RegExp(t.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'), 'gi'), '…'); return `»${name}«`; };

const COMMANDS = {
  async tabs(c, { nr }) {
    if (nr) {
      const id = [...c.tabs].find(([, n]) => n === nr)?.[0];
      if (!id) throw new Error(`Du har ingen fane ${nr}`);
      c.current = id;
      const tab = await chrome.tabs.get(id);
      if (await mayStep(c, tab.windowId)) await chrome.tabs.update(id, { active: true });
      return { text: `Du arbejder nu i fane ${nr}`, ...await where(c) };
    }
    const rows = [];
    for (const [id, n] of c.tabs) {
      const tab = await chrome.tabs.get(id).catch(() => null);
      if (tab) rows.push(`${n}. ${may(c, siteOf(tab.url)) ? `${String(tab.title).slice(0, 100)} (${hostOf(siteOf(tab.url))})` : hostOf(siteOf(tab.url)) || 'en tom fane'}${id === c.current ? ' ← her er du' : ''}${tab.active ? ' (fremme i vinduet)' : ''}`);
    }
    return rows.length ? { page: rows.join('\n') } : { text: 'Du har ingen faner endnu. Åbn en side med browser open <adresse>.' };
  },
  async open(c, { url, fresh }) {
    await allowed(c, url);
    await quiet(c);
    if (c.current && !fresh && c.made.has(c.current)) await chrome.tabs.update(c.current, { url });
    else {
      const windowId = c.window && await chrome.windows.get(c.window).then((w) => w.id).catch(() => undefined);
      const tab = await chrome.tabs.create({ url, windowId, active: await mayStep(c, windowId ?? (await chrome.windows.getLastFocused()).id) });
      await take(c, tab, true);
      c.current = tab.id;
    }
    did(c, siteOf(url), 'Åbnede siden');
    paint();
    await settle(c, c.current);
    await reframe(c.current);
    return { text: 'Siden er åbnet. Læs den med browser read.', ...await where(c) };
  },
  async back(c) {
    const tab = await current(c);
    await quiet(c);
    const site = siteOf(tab.url), no = () => { throw new Error('Der er ingen side at gå tilbage til'); };
    // Browserens egen tilbage-knap springer sider over, som brugeren ikke selv har rørt. Siden gør det ikke.
    if (may(c, site) && !blockedWhy(tab.url, hubs())) await exec(c, tab, site, 'back'); else await chrome.tabs.goBack(tab.id).catch(no);
    did(c, site, 'Gik tilbage');
    await settle(c, tab.id);
    return { text: 'Gik tilbage', ...await where(c) };
  },
  async wait(c, { seconds, text }) {
    if (seconds) { await wait(seconds * 1000); return { text: 'Ventede' }; }
    for (const until = Date.now() + 30000; Date.now() < until; await wait(500)) {
      const tab = await current(c), site = await allowed(c, tab.url);
      if (await exec(c, tab, site, 'hasText', text).catch((e) => { if (/slut/.test(e.message)) throw e; })) return { text: 'Teksten er på siden nu' };
    }
    throw new Error('Teksten kom ikke inden for 30 sekunder');
  },
  async read(c, a) {
    const tab = await current(c), site = await allowed(c, tab.url);
    const r = await exec(c, tab, site, 'read', a);
    did(c, site, 'Læste siden');
    return { text: r.parts > 1 ? `Del ${r.part} af ${r.parts}. Den næste: browser read --side ${Math.min(r.parts, r.part + 1)}` : '', page: `${r.title}\n${r.url}\n\n${r.page}` };
  },
  async click(c, { nr }) {
    const tab = await current(c), site = await allowed(c, tab.url);
    await quiet(c);
    const { name, risk, href } = await exec(c, tab, site, 'check', nr);
    const why = href && siteOf(href) !== site && blockedWhy(href, hubs());
    if (why) throw new Error(`${why}. Brugeren må selv trykke på det.`);
    const yes = await confirmRisk(c, tab, site, risk, name);
    c.acted = Date.now();
    await press(c, tab, site, nr, () => did(c, site, `Trykkede på ${named(c, name)}${yes}`));
    c.acted = Date.now();
    if (c.current) await settle(c, c.current); // trykket kan have lukket fanen
    return { text: `Trykkede på ${nr}`, ...await where(c) };
  },
  async type(c, { nr, text, enter }) {
    const tab = await current(c), site = await allowed(c, tab.url);
    await quiet(c);
    const { name, kind } = await exec(c, tab, site, 'check', nr), field = name === 'en knap uden navn' ? 'et felt' : `${kind === 'liste' ? 'listen' : 'feltet'} ${named(c, name)}`;
    for (const t of [text, text.trim(), ...text.split('\n').map((l) => l.trim())]) if (t.length > 2) c.wrote.add(t);
    await wire(c, tab.id);
    await quiet(c);
    let r;
    try {
      r = await exec(c, tab, site, 'type', nr, text);
      if (!r.insert) did(c, site, `${r.value ? 'Valgte på' : 'Udfyldte'} ${field}`);
      if (r.insert) {
        await wait(50); // siden når at opdage, at det gamle er markeret
        await exec(c, tab, site, 'ready', nr);
        if (text) await input(c, tab.id, 'Input.insertText', { text }); else await tap(c, tab.id, { key: 'Backspace', code: 'Backspace', windowsVirtualKeyCode: 8, modifiers: 0 });
        did(c, site, `${text ? 'Skrev i' : 'Tømte'} ${field}`);
        await exec(c, tab, site, 'typed', nr, text);
      }
    } finally { letGo(tab.id); }
    if (enter) return COMMANDS.key(c, { key: 'enter', with: [] });
    return { text: r.value ? 'Valget er sat' : 'Teksten er skrevet' };
  },
  async key(c, a) {
    const tab = await current(c), site = await allowed(c, tab.url);
    await quiet(c);
    const { risk, name, href } = await exec(c, tab, site, 'keyRisk', a);
    const why = href && blockedWhy(href, hubs());
    if (why) throw new Error(`${why}. Brugeren må selv trykke på det.`);
    const yes = await confirmRisk(c, tab, site, risk, name);
    await wire(c, tab.id);
    await quiet(c);
    try {
      const k = await exec(c, tab, site, 'key', a, { risk, name });
      c.acted = Date.now();
      await tap(c, tab.id, k);
      did(c, site, `${/^enter$/i.test(a.key) ? 'Trykkede Enter' : 'Trykkede på en tast'}${name && name !== 'Enter' ? ` på ${named(c, name)}` : ''}${yes}`);
    } finally { letGo(tab.id); }
    await settle(c, tab.id, 250);
    return { text: 'Tasten er trykket', ...await where(c) };
  },
  async scroll(c, a) {
    const tab = await current(c), site = await allowed(c, tab.url);
    await quiet(c);
    return { text: (await exec(c, tab, site, 'scroll', a)).note || 'Rullede' };
  },
  async screenshot(c) {
    const tab = await current(c), site = await allowed(c, tab.url);
    if (!await isFront(tab)) throw new Error('Brugeren ser på en anden fane lige nu, så der kan ikke tages et billede. Brug browser read.');
    if (!await chrome.permissions.contains({ origins: ['<all_urls>'] })) {
      await question(c, 'shots', { host: hostOf(site) });
      if (!await chrome.permissions.contains({ origins: ['<all_urls>'] })) throw new Error('Browseren fik ikke lov til at tage billeder. Brug browser read.');
    }
    c.wide = true;
    const count = switches;
    const cover = await exec(c, tab, site, 'covered', true);
    try {
      if (!cover.ok) { await reframe(tab.id); throw new Error('Siden er ikke klar endnu. Prøv igen.'); }
      if (!await isFront(tab)) throw new Error('Brugeren skiftede fane. Prøv igen.');
      const shot = await chrome.tabs.captureVisibleTab(tab.windowId, { format: 'jpeg', quality: 85 }).catch(() => { throw new Error('Der kunne ikke tages et billede. Er vinduet skjult?'); });
      await exec(c, tab, site, 'here'); // er det stadig den samme side?
      if (count !== switches || !await isFront(tab)) throw new Error('Brugeren skiftede fane. Prøv igen.');
      did(c, site, 'Tog et billede af siden');
      return { image: await smaller(shot.split(',')[1], cover.width), text: cover.count ? 'Koder, kortfelter og rammer fra andre steder er dækket af' : '' };
    } finally { await exec(c, tab, site, 'covered', false).catch(() => {}); }
  },
};
// På skarpe skærme er billedet dobbelt så stort, som agenten har brug for
async function smaller(data, width) {
  const bytes = Uint8Array.from(atob(data), (ch) => ch.charCodeAt(0)), bmp = await createImageBitmap(new Blob([bytes], { type: 'image/jpeg' }));
  if (bmp.width <= width * 1.1) return data;
  const h = Math.round(bmp.height * (width / bmp.width)), canvas = new OffscreenCanvas(width, h);
  canvas.getContext('2d').drawImage(bmp, 0, 0, width, h);
  const out = new Uint8Array(await (await canvas.convertToBlob({ type: 'image/jpeg', quality: 0.85 })).arrayBuffer());
  let s = '';
  for (let i = 0; i < out.length; i += 32768) s += String.fromCharCode(...out.subarray(i, i + 32768));
  return btoa(s);
}

async function command(m) {
  const c = control, reply = (r) => say({ type: 'result', id: m.id, chat: m.chat, did: c?.chat === m.chat ? c.did.splice(0) : [], ...r });
  // Hubben spørger på vegne af én samtale. Er det ikke den, brugeren sagde ja til, sker der intet
  if (!c || c.chat !== m.chat || !Object.hasOwn(COMMANDS, m.cmd)) return reply({ ok: false, error: 'Du har ikke lov til at bruge browseren lige nu' });
  if (Date.now() - c.last > IDLE_MS) { await end('Der var ikke sket noget i en halv time'); return reply({ ok: false, error: 'Styringen er slut' }); }
  c.last = Date.now();
  try {
    const { note, text, page, image } = await COMMANDS[m.cmd](c, m.args || {});
    if (c !== control) throw new Error('Styringen er slut');
    reply({ ok: true, text: [text, note].filter(Boolean).join('. '), page, image });
  } catch (e) { reply({ ok: false, error: e.message }); }
  c.last = Date.now();
}
