// Forbindelsen til hubben og alt, agenten må i browseren. Panelet viser det og stiller spørgsmålene.
// Et ja gælder én samtale. Det slutter ved Stop, efter en halv time uden handlinger, når forbindelsen ryger, og når skærmen låses.
import { IDLE_MS, QUIET_MS, blockedWhy, hostOf, loadRules, newer, patternOf, siteOf } from './regler.js';

const VERSION = chrome.runtime.getManifest().version;
const panels = new Set();
let link = null, always = [], socket = null, online = false, latest = '', tries = 0, again = 0;
let control = null, ask = null, card = null, last = ''; // last: hvorfor styringen sluttede

const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const ready = (async () => {
  // Sider, udvidelsen er lagt ind i, må ikke kunne læse nøglen
  await chrome.storage.local.setAccessLevel?.({ accessLevel: 'TRUSTED_CONTEXTS' });
  await loadRules();
  ({ link = null, always = [] } = await chrome.storage.local.get(['link', 'always']));
})();

// --- Panelet ---
const shape = () => ({
  type: 'state', linked: !!link, online, name: link?.name || '', hub: link?.hub || '', always, ask, card: card && { ...card, done: undefined }, last, missing,
  update: newer(latest, VERSION) ? latest : '', version: VERSION,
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
  port.onMessage.addListener((m) => ready.then(() => fromPanel(m)).catch((e) => console.warn(e.message)));
  ready.then(lookup).then(() => { connect(); paint(); });
});

async function fromPanel(m) {
  if (m.type === 'linked') { ({ link = null } = await chrome.storage.local.get('link')); last = ''; socket?.close(); socket = null; connect(); }
  else if (m.type === 'unlink') await forget();
  else if (m.type === 'answer' && ask?.id === m.ask) {
    const was = ask;
    ask = null;
    if (m.ok) await begin(was.chat, was.title, m.window, m.tab);
    say({ type: 'answer', ask: was.id, ok: !!m.ok });
  } else if (m.type === 'start') { await begin(m.chat, m.title, m.window, m.tab); say({ type: 'control', state: 'active', chat: m.chat }); }
  else if (m.type === 'stop') await end('Du stoppede den');
  else if (m.type === 'card' && card?.id === m.id) card.done(m.answer);
  else if (m.type === 'show' && control?.current) { const t = await chrome.tabs.update(control.current, { active: true }); chrome.windows.update(t.windowId, { focused: true }); }
  else if (m.type === 'forget-site') { always = always.filter((s) => s !== m.site); await chrome.storage.local.set({ always }); await giveBack([m.site]); }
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
    if (link && link.name !== m.name) { link.name = m.name; await chrome.storage.local.set({ link }); }
  } else if (m.type === 'gone') { await forget(false); last = 'Hubben kender ikke browseren mere. Forbind den igen.'; }
  else if (m.type === 'ask') { if (control) say({ type: 'answer', ask: m.ask, ok: false }); else ask = { id: m.ask, chat: m.chat, title: m.title, why: m.why }; }
  else if (m.type === 'ask_end') { if (ask?.id === m.ask) ask = null; }
  else if (m.type === 'stop') { ask = null; if (control) await end(m.why, false); }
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
  await chrome.storage.local.remove(['link', 'chat', 'always']);
  await giveBack([...sites, was?.hub].filter(Boolean));
  if (tell && was) await fetch(`${was.hub}/api/browser/me`, { method: 'DELETE', credentials: 'omit', headers: { Authorization: `Bearer ${was.key}` } }).catch(() => {});
  const s = socket;
  socket = null;
  s?.close();
}

// --- Styringen begynder og slutter ---
async function begin(chat, title, windowId, tabId) {
  await end('En anden samtale tog over');
  last = '';
  const c = control = { chat, title: title || 'Samtale', window: windowId, tabs: new Map(), made: new Set(), current: null, group: null, now: new Set(), since: Date.now(), last: Date.now(), touched: 0, acted: 0, paused: false, nr: 1, wide: false };
  if (tabId) {
    const tab = await chrome.tabs.get(tabId);
    const site = siteOf(tab.url);
    if (!blockedWhy(tab.url, [link?.hub]) && await chrome.permissions.contains({ origins: [patternOf(site)] })) {
      c.now.add(site);
      await take(c, tab);
      c.current = tab.id;
    }
  }
  connect();
}
async function end(why, tell = true) {
  const c = control;
  if (!c) return;
  control = null;
  last = why;
  if (tell) say({ type: 'control', state: 'off', chat: c.chat });
  card?.done('no');
  for (const id of c.tabs.keys()) {
    try { await chrome.scripting.executeScript({ target: { tabId: id }, func: () => globalThis.__aihub?.(location.origin, 'frame', false) }); } catch {} // fanen er lukket eller et andet sted
    if (!c.made.has(id)) await chrome.tabs.ungroup(id).catch(() => {}); // brugerens egen fane
  }
  if (c.group) await chrome.tabGroups.update(c.group, { title: 'Agenten er færdig', color: 'grey' }).catch(() => {});
  await giveBack([...c.now].filter((s) => !always.includes(s)), c.wide);
  if (!panels.size) connect();
  paint();
}
// Tilladelser, der kun gjaldt nu, gives tilbage til browseren. Hubbens egen og de faste bliver.
async function giveBack(sites, wide = false) {
  const kept = new Set([link?.hub, ...always].filter(Boolean).map(patternOf));
  const origins = [...new Set(sites.map(patternOf))].filter((p) => !kept.has(p));
  if (wide) origins.push('<all_urls>'); // tager også de faste med sig. Panelet henter dem igen ved næste klik, uden at browseren spørger
  if (origins.length) await chrome.permissions.remove({ origins }).catch(() => {});
  await lookup();
}
let missing = [];
async function lookup() {
  const wanted = [...new Set([link?.hub, ...always].filter(Boolean).map(patternOf))];
  missing = [];
  for (const p of wanted) if (!await chrome.permissions.contains({ origins: [p] })) missing.push(p);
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
const may = (c, site) => site && (c.now.has(site) || always.includes(site));
async function reframe(tabId, say) {
  const c = control;
  try {
    const tab = await chrome.tabs.get(tabId), site = siteOf(tab.url);
    if (c && c === control && c.tabs.has(tabId) && may(c, site) && !blockedWhy(tab.url, [link?.hub])) await exec(c, tab, site, 'frame', true, say || words(c));
  } catch {} // ikke hentet endnu
}
chrome.tabs.onCreated.addListener((tab) => { // en ny fane, som agentens tryk åbnede
  const c = control;
  if (c && c.tabs.has(tab.openerTabId) && Date.now() - c.acted < 3000) take(c, tab, true).then(() => { c.current = tab.id; paint(); });
});
chrome.tabs.onRemoved.addListener((id) => {
  if (!control?.tabs.delete(id)) return;
  if (control.current === id) control.current = [...control.tabs.keys()].at(-1) || null;
  paint();
});
chrome.tabs.onUpdated.addListener((id, change) => {
  const c = control;
  if (!c?.tabs.has(id)) return;
  if ('groupId' in change && c.group && change.groupId !== c.group) { // brugeren trak fanen ud af gruppen og tog den dermed tilbage
    chrome.scripting.executeScript({ target: { tabId: id }, func: () => globalThis.__aihub?.(location.origin, 'frame', false) }).catch(() => {});
    c.tabs.delete(id);
    if (c.current === id) c.current = [...c.tabs.keys()].at(-1) || null;
    paint();
  } else if (change.status) { reframe(id); if (change.status === 'complete') paint(); }
});
let switches = 0;
chrome.tabs.onActivated.addListener(() => { switches++; });

function fromPage(port) {
  const id = port.sender.tab?.id;
  if (!control?.tabs.has(id)) return port.disconnect();
  port.onMessage.addListener((m) => {
    const c = control;
    if (!c?.tabs.has(id)) return;
    if (m.type === 'stop') end('Du stoppede den på siden');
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
  const why = blockedWhy(url, [link?.hub]);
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
  if (!may(c, site) || blockedWhy(tab.url, [link?.hub])) return { note: `Fanen viser nu ${hostOf(site) || 'en side'}, som du ikke har fået lov til at bruge endnu.` };
  const h = await exec(c, tab, site, 'here');
  return { page: `${h.title}\n${h.url}` };
}
const isFront = async (tab) => (await chrome.tabs.query({ active: true, windowId: tab.windowId }))[0]?.id === tab.id;
// Er brugeren gået over til en anden fane, må agenten ikke rive ham væk fra den
async function mayStep(c, windowId) {
  const [front] = await chrome.tabs.query({ active: true, windowId });
  return !c.tabs.size || c.tabs.has(front?.id);
}
async function confirmRisk(c, tab, site, risk, name) {
  if (!risk) return;
  await question(c, 'risk', { what: risk, name, host: hostOf(site) });
  await quiet(c);
}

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
      if (tab) rows.push(`${n}. ${may(c, siteOf(tab.url)) ? `${String(tab.title).slice(0, 100)} (${hostOf(siteOf(tab.url))})` : hostOf(siteOf(tab.url)) || 'en tom fane'}${id === c.current ? ' ← her er du' : ''}`);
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
    if (may(c, site) && !blockedWhy(tab.url, [link?.hub])) await exec(c, tab, site, 'back'); else await chrome.tabs.goBack(tab.id).catch(no);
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
    return { text: r.parts > 1 ? `Del ${r.part} af ${r.parts}. Den næste: browser read --side ${Math.min(r.parts, r.part + 1)}` : '', page: `${r.title}\n${r.url}\n\n${r.page}` };
  },
  async click(c, { nr }) {
    const tab = await current(c), site = await allowed(c, tab.url);
    await quiet(c);
    const { name, risk, href } = await exec(c, tab, site, 'check', nr);
    const why = href && siteOf(href) !== site && blockedWhy(href, [link?.hub]);
    if (why) throw new Error(`${why}. Brugeren må selv trykke på det.`);
    await confirmRisk(c, tab, site, risk, name);
    c.acted = Date.now();
    const r = await exec(c, tab, site, 'click', nr);
    if (r.open) return COMMANDS.open(c, { url: r.open, fresh: true });
    c.acted = Date.now();
    await settle(c, c.current);
    return { text: `Trykkede på ${nr}`, ...await where(c) };
  },
  async type(c, { nr, text, enter }) {
    const tab = await current(c), site = await allowed(c, tab.url);
    await quiet(c);
    await exec(c, tab, site, 'check', nr);
    const r = await exec(c, tab, site, 'type', nr, text);
    if (enter) return COMMANDS.key(c, { key: 'enter', with: [] });
    return { text: r.value ? 'Valget er sat' : 'Teksten er skrevet' };
  },
  async key(c, a) {
    const tab = await current(c), site = await allowed(c, tab.url);
    await quiet(c);
    const { risk, name, href } = await exec(c, tab, site, 'keyRisk', a);
    const why = href && blockedWhy(href, [link?.hub]);
    if (why) throw new Error(`${why}. Brugeren må selv trykke på det.`);
    await confirmRisk(c, tab, site, risk, name);
    c.acted = Date.now();
    await exec(c, tab, site, 'key', a);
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
  const c = control, reply = (r) => say({ type: 'result', id: m.id, ...r });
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
