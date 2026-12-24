// Siden på engelsk. Al tekst i koden er dansk. Er sproget engelsk, skiftes teksten ud, når den kommer på siden, og før den tegnes.
// Oversættelserne står i en.json: "tekster" er ordrette, "moenstre" er tekster med tal og navne:
//   {n} et tal   {kl} et klokkeslæt   {t} tekst fra hubben, som selv oversættes   {navn} og alt andet: røres ikke
// Mangler en tekst, står den på dansk. Er sproget dansk, sker her ingenting.
//
// Det, brugeren og agenterne selv har skrevet, må aldrig oversættes. Det holdes ude på tre måder:
//   stederne i RAA herunder, data-raa på et element, og __raa(tekst) om et navn, der sættes ind i en række, en liste eller en titel.
(() => {
  const root = document.documentElement;
  const nordisk = /^(da|nb|nn|no|sv)\b/i.test(navigator.language || 'da');
  let valg = root.dataset.sprog; // hubben skriver sit valg på siden
  if (!/^(auto|da|en)$/.test(valg)) { try { valg = localStorage.getItem('aihub_sprog'); } catch {} }
  if (!/^(auto|da|en)$/.test(valg)) valg = 'da';
  const husk = (v) => { try { localStorage.setItem('aihub_sprog', v); } catch {} };
  husk(valg);
  const til = (v) => (v === 'auto' ? (nordisk ? 'da' : 'en') : v);
  const me = window.__sprog = {
    valg, nu: til(valg),
    // Gemmes først på hubben. Siden hentes igen, så alt er på det nye sprog
    async set(v) {
      await window.__ui.api('/api/prefs/language', { value: v, used: til(v) }, 'PUT');
      husk(v);
      if (til(v) !== me.nu) location.reload();
      me.valg = v;
    },
  };
  window.__t = window.__raa = (s) => s;
  // Er valget Automatisk, skal hubben vide, hvad det blev til, så beskeder på telefonen er på samme sprog
  if (valg === 'auto' && root.dataset.brugt !== me.nu) addEventListener('aihub-login', () => { fetch('/api/prefs/language', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ value: 'auto', used: me.nu }) }).catch(() => {}); }, { once: true });
  if (me.nu === 'da') return;

  // Teksterne skal være her, før siden tegnes. Ellers ville den blinke på dansk først.
  let bog;
  try {
    const hent = new XMLHttpRequest();
    hent.open('GET', '/static/en.json', false);
    hent.send();
    bog = JSON.parse(hent.responseText);
  } catch { me.nu = 'da'; return; }
  root.lang = 'en';

  // --- Datoer og tal ---
  for (const [type, names] of [[Date, ['toLocaleString', 'toLocaleDateString', 'toLocaleTimeString']], [Number, ['toLocaleString']]]) {
    for (const name of names) {
      const own = type.prototype[name];
      type.prototype[name] = function (l, ...more) { return own.call(this, l === 'da-DK' ? 'en-GB' : l, ...more); };
    }
  }

  // --- Opslag ---
  const RAW = '\u2063'; // usynligt tegn før og efter et navn. Det fjernes igen, når teksten er sat på siden
  window.__raa = (s) => (s ? RAW + s + RAW : s);
  const clear = (s) => (s.includes(RAW) ? s.split(RAW).join('') : s);
  const words = new Map(Object.entries(bog.tekster));
  // Mønstrene slås op efter deres første eller sidste ord, så der kun skal prøves få pr. tekst
  const first = new Map(), last = new Map(), loose = [];
  const PLACE = { n: '([\\d][\\d.,]*)', kl: '(\\d{1,2}[.:]\\d{2})' };
  Object.entries(bog.moenstre).forEach(([da, en]) => {
    const names = [], bits = da.split(/\{(\w+)\}/);
    const re = bits.map((b, i) => (i % 2 ? (names.push(b), PLACE[b.replace(/\d+$/, '')] || '(.+?)') : b.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'))).join('');
    const rule = { re: new RegExp(`^${re}$`), names, en, size: da.replace(/\{\w+\}/g, '').length };
    const head = /^([^\s{]+) /.exec(da), tail = / ([^\s}]+)$/.exec(da);
    const [map, key] = head ? [first, head[1]] : tail ? [last, tail[1]] : [];
    if (!map) loose.push(rule); else if (map.has(key)) map.get(key).push(rule); else map.set(key, [rule]);
  });
  const LETTER = /[a-zæøå]/i;
  const known = new Map(); // også det, der ikke fandtes, så der kun ledes én gang
  const done = new Map(); // hele tekster, som de stod
  const missing = new Set(); // hele tekster, der blev vist på dansk

  function look(s) {
    const hit = words.get(s);
    if (hit !== undefined) return hit;
    // "Tænker..." og "Tænker" er den samme tekst
    const dots = /(?:\.\.\.| ?…)$/.exec(s)?.[0], short = dots && words.get(s.slice(0, -dots.length));
    if (short) return short + dots;
    if (s.length > 700) return null;
    const rules = [...(first.get(s.split(' ', 1)[0]) || []), ...(last.get(s.slice(s.lastIndexOf(' ') + 1)) || []), ...loose].sort((a, b) => b.size - a.size);
    for (const r of rules) {
      const m = r.re.exec(s);
      if (!m) continue;
      const got = {};
      r.names.forEach((name, i) => {
        const kind = name.replace(/\d+$/, ''), v = m[i + 1];
        // "1,5" skrevet på dansk i koden. "1,500" er allerede engelsk
        got[name] = kind === 'n' ? v.replace(/^(\d+),(\d{1,2})$/, '$1.$2') : kind === 'kl' ? v.replace('.', ':') : kind === 't' ? inner(v) : v;
      });
      return r.en.replace(/\{(\w+)\}/g, (_, name) => got[name] ?? '');
    }
    // Stykker, der er sat sammen: "Claude · for 3 minutter siden"
    if (s.includes(' · ')) {
      const parts = s.split(' · '), en = parts.map(find);
      if (en.some((x) => x !== null)) return en.map((x, i) => x ?? parts[i]).join(' · ');
      return null;
    }
    // Flere sætninger eller ord i træk: kun når de alle er kendt, så to sprog ikke blandes
    for (const cut of [s.replace(/([.!?…]) (?=\S)/g, '$1\n').split('\n'), s.split(', ')]) {
      if (cut.length < 2 || cut.length > 12) continue;
      const en = cut.map((x) => (LETTER.test(x) ? find(x) : x));
      if (en.every((x) => x !== null)) return en.join(cut.join(' ') === s ? ' ' : ', ');
    }
    // "Slet: navnet"
    const at = s.indexOf(': '), label = at > 0 && words.get(s.slice(0, at));
    return label ? `${label}: ${find(s.slice(at + 2)) ?? s.slice(at + 2)}` : null;
  }
  function find(s) {
    if (!LETTER.test(s)) return null;
    let en = known.get(s);
    if (en !== undefined) return en;
    en = look(s);
    if (known.size > 6000) known.clear();
    known.set(s, en);
    return en;
  }
  // Et klokkeslæt alene er "14:05", men inde i en sætning "at 14:05"
  const inner = (s) => (/^kl\. /.test(s) ? 'at ' : '') + (find(s) ?? s);
  // Giver teksten på engelsk, eller den samme tekst, når den ikke er kendt
  function translate(s) {
    if (!s) return s;
    let en = done.get(s);
    if (en !== undefined) return en;
    en = work(s);
    if (done.size > 6000) done.clear();
    done.set(s, en);
    return en;
  }
  function work(s) {
    if (!s.includes(RAW) && !LETTER.test(s)) return s;
    const core = s.trim(), names = [];
    // Navnene lægges til side, så der hverken oversættes eller deles i dem
    const en = core && find(core.replace(/\u2063([^\u2063]*)\u2063/g, (_, x) => RAW + (names.push(x) - 1) + RAW).replace(/\s+/g, ' '));
    if (en === null && missing.size < 3000 && LETTER.test(core.replace(/\u2063[^\u2063]*\u2063/g, ''))) missing.add(clear(core));
    if (en === null || !core) return clear(s);
    const at = s.indexOf(core);
    return clear(s.slice(0, at) + (names.length ? en.replace(/\u2063(\d+)\u2063/g, (_, i) => names[i]) : en) + s.slice(at + core.length));
  }
  window.__t = (s) => (typeof s === 'string' ? translate(s) : s);
  // Til arbejdet med en.json: det, der er vist, men ikke fundet
  me.mangler = () => [...missing];

  // --- Siden ---
  // Hverken tekst eller felter herinde røres. En fejl i et svar er skrevet af hubben, så den skal med.
  const TAGS = 'pre code script style iframe', KLASSER = 'md-body xterm wk-sub think-body skill-tag msg-att-file carry-on att-chip-name find-title find-snippet sp-words sp-chips';
  const IDER = 'fb-viewer-name git-drawer-cwd git-branch-badge current-user host-sub ql-project chat-cwd';
  const names = (list, sign) => list.split(' ').map((x) => sign + x);
  const RAA = ['[data-raa]', ...names(TAGS, ''), ...names(KLASSER, '.').map((x) => (x === '.md-body' ? '.md-body:not(.oops .md-body)' : x)), ...names(IDER, '#')].join();
  // Det samme som n.matches(RAA), men hurtigere, for det spørges der om for hvert element i en lang samtale
  const tags = new Set(TAGS.split(' ')), ids = new Set(IDER.split(' ')), classes = new RegExp(`(?:^| )(?:${KLASSER.replace(/ /g, '|')})(?: |$)`);
  const raw = (n) => tags.has(n.localName) || (n.hasAttribute('data-raa')) || (n.id && ids.has(n.id)) || (classes.test(n.className) && !(n.classList.contains('md-body') && n.closest('.oops')));
  // Hubbens egne knapper og spørgsmål inde i et svar
  const EGNE = '.md-body button,.sp-box';
  const free = (el, not) => { const near = el.closest(`${not},${EGNE}`); return !near || (near.matches(EGNE) && !near.matches(not)); };
  const NO_TEXT = `${RAA},textarea,svg`;
  const FIELDS = ['title', 'aria-label', 'placeholder', 'alt', 'data-tip', 'value'];
  const data = Object.getOwnPropertyDescriptor(CharacterData.prototype, 'data');
  const texts = new WeakMap(), fields = new WeakMap(); // hvad der stod på dansk, og hvad det blev til

  function text(n) {
    const now = data.get.call(n), had = texts.get(n);
    if (had?.en === now) return;
    const en = translate(now);
    if (en === now) { if (had) texts.delete(n); return; }
    texts.set(n, { da: now, en });
    data.set.call(n, en);
  }
  function field(el, name) {
    const now = el.getAttribute(name);
    if (!now || (name === 'value' && !(el.localName === 'input' && /^(button|submit|reset)$/.test(el.type)))) return;
    const had = fields.get(el);
    if (had?.[name]?.en === now) return;
    const en = translate(now);
    if (en === now) { if (had) delete had[name]; return; }
    if (had) had[name] = { da: now, en }; else fields.set(el, { [name]: { da: now, en } });
    el.setAttribute(name, en);
  }
  const some = FIELDS.filter((x) => !/^(placeholder|alt|value)$/.test(x)), own = /^(input|textarea|img|button)$/;
  function walk(n) {
    if (n.nodeType === 3) { text(n); return; }
    if (n.nodeType !== 1) return;
    const tag = n.localName;
    if (tag === 'svg') { field(n, 'aria-label'); return; }
    const many = n.attributes.length;
    if (many || tags.has(tag)) { if (raw(n)) { if (n.classList.contains('md-body')) n.querySelectorAll(EGNE).forEach(walk); return; } }
    if (many > 1 || (many && !n.className)) for (const name of (own.test(tag) ? FIELDS : some)) field(n, name);
    if (tag === 'textarea') return;
    for (let c = n.firstChild; c; c = c.nextSibling) walk(c);
  }
  function changes(list) {
    const seen = new Map(); // samme sted ændres tit flere gange i træk
    const may = (el) => { let ok = seen.get(el); if (ok === undefined) seen.set(el, ok = free(el, NO_TEXT)); return ok; };
    for (const m of list) {
      const el = m.type === 'characterData' ? m.target.parentElement : m.target;
      if (m.type === 'attributes') { if (free(el, RAA)) field(el, m.attributeName); } else if (el && el.isConnected && may(el)) {
        if (m.type === 'characterData') text(m.target);
        else for (const n of m.addedNodes) if (n.parentNode === el) walk(n);
      }
    }
    watch.takeRecords(); // vores egne ændringer
  }
  const watch = new MutationObserver(changes);
  // Til kode, der måler højder lige efter, den har tegnet. Ellers måles den danske tekst, og siden regnes ud to gange
  me.straks = () => changes(watch.takeRecords());
  walk(root);
  watch.takeRecords();
  watch.observe(document, { subtree: true, childList: true, characterData: true, attributes: true, attributeFilter: FIELDS });

  // Koden sammenligner tit med det, der står på siden. Den skal blive ved med at se den danske tekst.
  const content = Object.getOwnPropertyDescriptor(Node.prototype, 'textContent');
  Object.defineProperty(Node.prototype, 'textContent', { ...content, get() {
    let n = this;
    while (n && n.nodeType === 1 && !n.firstChild?.nextSibling) n = n.firstChild;
    const had = n?.nodeType === 3 && texts.get(n);
    return had && had.en === data.get.call(n) ? had.da : content.get.call(this);
  } });
  for (const type of [HTMLInputElement, HTMLTextAreaElement]) {
    const own = Object.getOwnPropertyDescriptor(type.prototype, 'placeholder');
    Object.defineProperty(type.prototype, 'placeholder', { ...own, get() { const now = own.get.call(this), had = fields.get(this)?.placeholder; return had?.en === now ? had.da : now; } });
  }
  for (const name of ['alert', 'confirm', 'prompt']) { const own = window[name]; window[name] = (s, ...more) => own.call(window, window.__t(s), ...more); }
})();
