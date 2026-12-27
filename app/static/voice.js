// Samtale med stemmen: hubben lytter, sender det sagte som en almindelig besked og læser svaret højt, mens det kommer.
// Samtalen selv ligger i chat.js. Her kigges der kun med, så intet svar går tabt, når man lukker midt i det.
(() => {
  const S = window.__chatState, story = window.__story;
  const $ = (id) => document.getElementById(id);
  const input = $('chat-input'), sendBtn = $('chat-send-btn'), field = document.querySelector('.composer-shell');
  if (!S || !story || !sendBtn || !document.documentElement.classList.contains('shell')) return;

  const calm = matchMedia('(prefers-reduced-motion:reduce)');
  const EASE = 'cubic-bezier(.32,.72,0,1)';
  const store = { get: (k) => { try { return localStorage.getItem(k); } catch { return null; } }, set: (k, v) => { try { localStorage.setItem(k, v); } catch {} } };
  const icon = (d) => `<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">${d}</svg>`;
  const WAVE = '<path d="M4.500 11.500v1M8.200 9v6M12 5.500v13M15.800 9v6M19.500 11.500v1"/>';
  const MIC = '<rect x="9" y="3.500" width="6" height="11" rx="3"/><path d="M5.500 11.500a6.500 6.500 0 0 0 13 0M12 18v2.500"/>';
  const CLOSE = '<path d="m6.500 6.500 11 11M17.500 6.500l-11 11"/>';
  function el(tag, cls, html) {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (html != null) n.innerHTML = html;
    if (tag === 'button') n.type = 'button';
    return n;
  }
  const pause = (ms) => new Promise((ok) => setTimeout(ok, ms));
  async function call(path, opts) {
    const res = await fetch(path, { credentials: 'same-origin', ...opts });
    if (res.status === 401) window.__showLogin?.();
    if (!res.ok) throw Object.assign(new Error((await res.json().catch(() => ({}))).detail || `HTTP ${res.status}`), { status: res.status });
    return res;
  }

  // ==================== Fra svar til tale ====================
  // Deler svaret i sætninger. Det, der er delt ud, ændrer sig ikke, når der kommer mere tekst, så det kan læses op med det samme.
  const ABBR = /^(?:f\.eks|bl\.a|ca|kl|nr|dvs|osv|mm|m\.m|m\.fl|evt|inkl|ekskl|pga|mht|ift|jf|fx|tlf|kr|stk|min|sek|maks|hhv|vha|tidl|resp|forts|o\.lign|\d+|[a-zæøå])\.$/i;
  function sentences(text, closed) {
    const out = [];
    let from = 0;
    for (const m of text.matchAll(/[.!?…]+["'”»)\]\uE001]*(?=\s|$)/g)) {
      const end = m.index + m[0].length, rest = text.slice(end).trimStart();
      if (!rest && !closed) break;
      if (m[0][0] === '.' && rest && (ABBR.test(text.slice(from, end).match(/\S+$/)[0]) || /^[a-zæøå]/.test(rest))) continue;
      out.push(text.slice(from, end).trim());
      from = end;
    }
    if (closed && text.slice(from).trim()) out.push(text.slice(from).trim());
    // Meget lange sætninger deles ved et komma, for ellers går nogle telefoner i stå.
    return out.flatMap((s) => (s.length < 240 ? [s] : s.match(/.{100,220}?[,;–]\s|.{1,240}(?:\s|$)|.{1,240}/g)));
  }
  const TAG = /<\/?(?:a|abbr|b|blockquote|br|center|code|del|details|div|em|font|h[1-6]|hr|i|img|ins|kbd|li|mark|ol|p|pre|s|small|span|strong|sub|summary|sup|table|tbody|td|th|thead|tr|u|ul)(?:\s+[\w:-]+\s*=\s*(?:"[^"]*"|'[^']*'|[^\s"'<>]+))*\s*\/?>|<!--.*?-->/gi;
  const plain = (s) => s
    .replace(/!\[[^\]]*\]\([^)]*\)/g, '').replace(/\[([^\]]+)\]\([^)]*\)/g, '$1').replace(/<(https?:[^>\s]+)>/g, '$1').replace(TAG, '')
    .replace(/`+([^`]+)`+/g, '\uE000$1\uE001').replace(/\*\*|__|~~|`/g, '').replace(/(^|[\s(])[*_](?=\S)|(\S)[*_](?=[\s.,!?:;)]|$)/g, '$1$2')
    .replace(/[\u{1F000}-\u{1FAFF}\u2600-\u27BF\uFE0F]/gu, '');
  const show = (s) => s.replace(/[\uE000\uE001]/g, '').trim();
  const PATH = /(?:~|\.{1,2})?(?:\/[\w.@+-]+){2,}\/?|\b[\w@+-][\w.@+-]*(?:\/[\w.@+-]+)+\.\w{1,6}\b/g;
  const base = (p) => p.replace(/\/$/, '').split('/').pop();
  const MONTHS = ['januar', 'februar', 'marts', 'april', 'maj', 'juni', 'juli', 'august', 'september', 'oktober', 'november', 'december'];
  const date = (all, y, m, d) => (MONTHS[m - 1] && d > 0 && d < 32 ? `${Number(d)}. ${MONTHS[m - 1]} ${y}` : all);
  const UNITS = [[/\b(\d{4})-(\d\d)-(\d\d)\b/g, date], [/\b(\d{1,2})-(\d{1,2})-(\d{4})\b/g, (all, d, m, y) => date(all, y, m, d)], [/°C?/g, ' grader'], [/(\d)\s?%/g, '$1 procent'], [/\bkWh\b/g, 'kilowattimer'], [/\bkW\b/g, 'kilowatt'], [/m³/g, 'kubikmeter'], [/m²/g, 'kvadratmeter'], [/\bkr\.?\/(?=[a-zæøå])/gi, 'kroner pr. '],
    [/(\d)\s?[–-]\s?(?=\d)/g, '$1 til '], [/\s*(?:→|->|=>)\s*/g, ' til '], [/\s*(?:<=|≤)\s*(?=-?\d)/g, ' højst '], [/\s*(?:>=|≥)\s*(?=-?\d)/g, ' mindst '], [/\s*<\s*(?=-?\d)/g, ' under '], [/\s*>\s*(?=-?\d)/g, ' over '], [/\s&\s/g, ' og '], [/[~≈]\s?(?=\d)/g, 'cirka '], [/(\d)\s?×\s?(?=\d)/g, '$1 gange '], [/["“”«»*#|\\<>]/g, ''], [/\s[–—]\s/g, ', ']];
  function aloud(s) {
    let t = s.replace(/(?:https?:\/\/|www\.)[^\s)]+[^\s).,!?:;]/g, 'linket')
      .replace(/\uE000([^\uE001]*)\uE001/g, (_, c) => { const word = c.replace(PATH, base); return word.length < 40 && /^[\p{L}\d ._-]+$/u.test(word) && !/(^|\s)-/.test(word) ? word : 'det, der står på skærmen'; })
      .replace(/[\uE000\uE001]/g, '').replace(PATH, base);
    for (const [from, to] of UNITS) t = t.replace(from, to);
    t = t.replace(/\s+/g, ' ').trim();
    return /[\p{L}\d]/u.test(t) ? t : '';
  }
  const MAX_ITEMS = 6;
  function pieces(text, final) {
    const out = [], told = new Set();
    let block = 0, num = '', para = '', item = false, items = 0, files = false, fence = '', table = false;
    const add = (say, shown, kind) => { if (shown) out.push({ say, show: shown, kind, block, ...(kind === 'li' && num && { num }) }); };
    const chip = (shown, say) => { block += 1; add(told.has(say) ? '' : say, shown, 'chip'); told.add(say); };
    function flush(closed = true) {
      const clean = plain(para);
      if (item && items > MAX_ITEMS) {
        if (closed) add(items === MAX_ITEMS + 1 ? 'Resten af listen står på skærmen.' : '', show(clean), 'li');
      } else if (item && !clean.replace(PATH, '').replace(/[\s\uE000\uE001:,.–-]/g, '')) {
        if (closed && show(clean)) { add(files ? '' : 'Filerne står på skærmen.', show(clean), 'li'); files = true; }
      } else for (const s of sentences(clean.replace(/\s+/g, ' ').trim(), closed)) add(aloud(s), show(s), item ? 'li' : 'p');
      if (closed) { para = ''; item = false; }
    }
    const lines = String(text || '').split('\n');
    for (let i = 0; i < lines.length; i += 1) {
      const line = lines[i], open = !final && i === lines.length - 1;
      if (open && (fence || table || /^\s*(?:$|[`~|#<>!⚠]|[-*+_\d])|\|/.test(line))) return out; // kan stadig blive til hvad som helst
      if (fence) { if (line.trim().startsWith(fence)) fence = ''; continue; }
      const f = line.match(/^\s*(`{3,}|~{3,})\s*(\w*)/);
      if (f) {
        flush();
        fence = f[1];
        const what = { mermaid: 'Tegningen', svg: 'Tegningen', html: 'Siden' }[f[2]] || 'Koden';
        chip(what, `${what} står på skærmen.`);
        continue;
      }
      if (line.includes('|') && (table || /^\s*\|/.test(line) || /^\s*:?-{2,}:?\s*\|/.test(lines[i + 1] || ''))) {
        if (!table) { flush(); chip('Tabellen', 'Tabellen står på skærmen.'); table = true; }
        continue;
      }
      if (line.includes('|') && !final && i === lines.length - 2 && /^[\s|:-]*$/.test(lines[i + 1])) { flush(false); return out; } // den næste linje afgør, om det er en tabel
      table = false;
      if (!line.trim()) { flush(); continue; }
      if (/^\s*([-*_])(?:\s*\1){2,}\s*$/.test(line)) { flush(); continue; }
      const li = line.match(/^\s*(?:[-*+]|(\d+)[.)])\s+(?:\[[ xX]\]\s+)?(.*)/);
      const head = line.match(/^\s*#{1,6}\s+(.*?)#*\s*$/);
      if (/^\s*⚠/.test(line)) { flush(); block += 1; add('Der skete en fejl. Den står på skærmen.', plain(line).trim(), 'p'); items = 0; continue; }
      if (li || head) {
        flush();
        block += 1;
        if (head) { items = 0; para = head[1]; const said = plain(para); add(aloud(said), show(said), 'h'); para = ''; block += 1; continue; }
        item = true;
        items += 1;
        num = li[1] || '';
        para = li[2];
      } else if (para) para += ` ${line.trim()}`;
      else { block += 1; if (!/^\s{2,}/.test(line)) { items = 0; files = false; } para = line.replace(/^\s*>\s?/, ''); }
      if (open) { flush(false); return out; }
    }
    flush(final);
    return out;
  }

  // ==================== Tilstand ====================
  // start, lytter, hoerer, skriver, venter, taler, hviler
  let ui = null, mode = '', ctx = null, muted = false, turn = null, chatId = null, timer = 0, held = '', wake = null, release = null, quietSince = 0;
  const live = () => Boolean(ui);
  const busy = () => Boolean(S.activeChatId && (S.activeRuns[S.activeChatId] || S.streamingChats.has(S.activeChatId)));
  const isChat = () => document.documentElement.classList.contains('chat-surface');

  const NOW = { start: 'Gør klar', lytter: 'Lytter', hoerer: 'Lytter', skriver: 'Et øjeblik', venter: 'Tænker', taler: 'Taler', hviler: 'På pause' };
  const TAP = { hoerer: 'Send det nu', taler: 'Stop oplæsningen', hviler: 'Fortsæt samtalen' };
  function setMode(next, words) {
    if (!ui) return;
    if (next !== mode && next === 'lytter') quietSince = Date.now();
    mode = next;
    ui.box.dataset.mode = next;
    say(words || (muted && (next === 'lytter' || next === 'hoerer') ? 'Mikrofonen er slået fra' : NOW[next]));
    ui.star.setAttribute('aria-label', TAP[next] || NOW[next]);
    ui.now.classList.toggle('shine', next === 'venter' || next === 'skriver');
  }
  function say(words) { if (ui && ui.now.textContent !== words) ui.now.textContent = words; }
  // En forklaring på almindeligt dansk, eventuelt med en knap til at komme videre.
  function tell(text, label, run) {
    if (!ui) return;
    ui.note.replaceChildren();
    if (!text) return;
    ui.note.append(el('p', '', ''));
    ui.note.firstChild.textContent = text;
    if (label) { const b = el('button', 'vc-again', ''); b.textContent = label; b.onclick = () => { tell(''); run(); }; ui.note.append(b); }
  }

  // ==================== Øret: mikrofon, og hvornår man er færdig med at tale ====================
  const TAP_CODE = "registerProcessor('aihub-ear',class extends AudioWorkletProcessor{constructor(){super();this.b=new Float32Array(1024);this.n=0}process(i){const c=i[0][0];if(c)for(const x of c){this.b[this.n++]=x;if(this.n===1024){this.port.postMessage(this.b.slice());this.n=0}}return true}})";
  const ear = { stream: null, node: null, level: 0, floor: -60, echo: -60, age: 0, before: [], got: null, loud: 0, last: null };

  // Sender lyden fra mikrofonen videre i små stykker. Bruges også af diktatet i skrivefeltet.
  async function hear(ctx, stream) {
    if (!ctx.earReady) {
      const url = URL.createObjectURL(new Blob([TAP_CODE], { type: 'text/javascript' }));
      ctx.earReady = ctx.audioWorklet.addModule(url).finally(() => URL.revokeObjectURL(url));
    }
    await ctx.earReady;
    const from = ctx.createMediaStreamSource(stream), cut = new BiquadFilterNode(ctx, { type: 'highpass', frequency: 100 });
    const node = new AudioWorkletNode(ctx, 'aihub-ear', { numberOfOutputs: 1, outputChannelCount: [1] });
    from.connect(cut).connect(node).connect(ctx.destination); // selv er den tavs, men uden en udgang står den stille i nogle browsere
    return { node, from };
  }
  // iPhone spørger om lov, hver gang mikrofonen åbnes, når der er gået et minut, og svaret kan ikke gemmes for en app på
  // hjemmeskærmen. Den spørger ikke, mens mikrofonen er åben. Holdes den klar, er lyden slået helt fra, til man trykker.
  const APPLE = /iPhone|iPad/.test(navigator.userAgent) || (/Macintosh/.test(navigator.userAgent) && navigator.maxTouchPoints > 1);
  const mic = {
    kept: null,
    get keep() { return APPLE && store.get('aihub_mikrofon') === 'klar'; },
    async open(audio) {
      const s = this.kept;
      this.kept = null;
      if (s) {
        const t = s.getAudioTracks()[0];
        if (t?.readyState === 'live' && !t.muted) { t.enabled = true; return s; }
        s.getTracks().forEach((x) => x.stop()); // et opkald eller en anden app har taget den
      }
      return navigator.mediaDevices.getUserMedia({ audio });
    },
    close(s) {
      if (!s) return;
      const t = s.getAudioTracks()[0];
      s.getTracks().forEach((x) => { x.onended = null; });
      if (!this.keep || t?.readyState !== 'live' || (this.kept && this.kept !== s)) { s.getTracks().forEach((x) => x.stop()); return; }
      t.enabled = false;
      this.kept = s;
    },
    drop() { this.kept?.getTracks().forEach((x) => x.stop()); this.kept = null; },
  };
  // Mac-programmet kan være blokeret af macOS uden at blive spurgt, og så er der ingen adresselinje at trykke ved.
  const MAC_APP = Boolean(window.__TAURI_INTERNALS__) && /Macintosh/.test(navigator.userAgent);
  const MAC_STEPS = [
    'Åbn hubben i Safari, gå til Indstillinger → Om, og hent det nyeste program til din Mac. Flere udgaver før 4.19.9 kan ikke bruge mikrofonen.',
    'Luk AI CLI Hub helt med Cmd + Q. Læg den nye i mappen Programmer, og sig ja til at erstatte den gamle.',
    'Åbn den igen. Vil din Mac ikke åbne den, så gå til Systemindstillinger → Anonymitet & sikkerhed, rul ned, og tryk "Åbn alligevel".',
    'Tryk på mikrofonen, og sig ja, når din Mac spørger.',
    'Virker det stadig ikke? Åbn Systemindstillinger → Anonymitet & sikkerhed → Mikrofon, og slå AI CLI Hub til. Luk programmet med Cmd + Q, og åbn det igen.',
  ];
  const ALLOW = MAC_APP ? 'Din Mac spærrer for den.'
    : window.__TAURI_INTERNALS__ ? 'Åbn Indstillinger i Windows → Beskyttelse af personlige oplysninger og sikkerhed → Mikrofon, og giv skrivebordsprogrammer lov.'
    : /iPad|iPhone|iPod/.test(navigator.userAgent) ? 'Åbn Indstillinger på telefonen, find appen eller Safari, og slå Mikrofon til.' : 'Tryk på ikonet ved siden af adressen øverst i browseren, og tillad mikrofonen.';
  const DENIED = `Hubben må ikke bruge mikrofonen endnu. ${ALLOW}`;
  function macHelp() {
    const list = el('ol', 'vc-steps');
    MAC_STEPS.forEach((t) => { const li = el('li'); li.textContent = t; list.append(li); });
    window.__ui.ask({ title: 'Mikrofonen er spærret på din Mac', text: 'Gør sådan her:', yes: 'Forstået', more: [list] });
  }
  // Siger nej-beskeden: trinene i et vindue i Mac-programmet, ellers en kort besked.
  const refused = () => (MAC_APP ? macHelp() : window.__ui.toast(DENIED, true));
  window.__lyd = { mic, refused, MAC_APP, DENIED, tap: async (...a) => (await hear(...a)).node, wav: (...a) => wav(...a), write: (...a) => write(...a), better: false };

  async function openEar() {
    const stream = await mic.open({ echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 });
    if (!live()) { mic.close(stream); return; }
    ear.stream = stream;
    stream.getAudioTracks().forEach((t) => { t.enabled = !muted; t.onended = () => { if (ear.stream === stream) rest('Mikrofonen blev afbrudt.'); }; });
    const { node, from } = await hear(ctx, stream);
    if (ear.stream !== stream || !live()) { node.disconnect(); from.disconnect(); return; }
    Object.assign(ear, { node, from });
    ear.beat = Date.now();
    ear.node.port.onmessage = (e) => { ear.beat = Date.now(); frame(e.data); };
    Object.assign(ear, { floor: -60, echo: -60, age: 0, before: [], got: null, loud: 0 });
  }
  function closeEar() {
    const { stream, node, from } = ear;
    ear.stream = ear.node = ear.from = null;
    ear.level = 0;
    if (node) { node.port.onmessage = null; node.disconnect(); }
    from?.disconnect();
    mic.close(stream);
  }

  function frame(buf) {
    if (!live() || muted || mode === 'hviler') return;
    const dt = buf.length / ctx.sampleRate;
    ear.tail = mouth.now ? .4 : Math.max(0, (ear.tail || 0) - dt); // højttaleren er et øjeblik om at blive tavs
    const talking = ear.tail > 0;
    let sum = 0;
    for (const x of buf) sum += x * x;
    const db = 10 * Math.log10(sum / buf.length + 1e-10);
    ear.age += dt;
    // Rummets egen støj: følger hurtigt med ned og langsomt med op.
    if (ear.age < .4) ear.floor = Math.max(-65, Math.min(-35, ear.age < .1 ? db : ear.floor + (db - ear.floor) * .2));
    else ear.floor = Math.max(-65, Math.min(-28, db < ear.floor ? ear.floor + (db - ear.floor) * .2 : Math.min(db, ear.floor + dt * (ear.got ? 1.5 : 5))));
    ear.level += (Math.max(0, Math.min(1, (db - ear.floor - 5) / 32)) - ear.level) * .4;

    // Mens der læses højt, kan mikrofonen høre højttaleren. Man skal tydeligt overdøve det, før det tæller.
    if (talking) {
      ear.echoAge += dt;
      ear.echo = Math.max(ear.echo - dt * 4, ear.echo + (db - ear.echo) * dt / (ear.echoAge < .8 ? .15 : 1.5));
    }
    const over = talking ? Math.max(ear.floor + 12, ear.echo + 9, -46) : Math.max(ear.floor + (ear.got ? 6 : 11), ear.got ? -52 : -47);
    const hit = db > over && !(talking && ear.echoAge < .8);

    if (!ear.got) {
      ear.before.push(buf);
      if (ear.before.length * dt > .8) ear.before.shift();
      ear.loud = hit ? ear.loud + dt : Math.max(0, ear.loud - dt);
      if (ear.loud > (talking ? .3 : .11)) {
        ear.got = { bufs: ear.before.splice(0), voiced: ear.loud, silent: 0, end: 0, early: null, text: '', wait: 1.25 };
        ear.loud = 0;
        begun(talking);
      }
      return;
    }
    const g = ear.got;
    g.bufs.push(buf);
    if (hit) { g.voiced += dt; g.silent = 0; g.early = null; } else g.silent += dt;
    // Efter en kort pause skrives det sagte ud på forhånd. Så er teksten klar, når det viser sig, at man var færdig.
    if (g.silent > .45 && !g.early && !g.asking && g.voiced > .25) {
      const mine = g.early = { size: g.bufs.length };
      g.asking = true;
      mine.done = write(wav(g.bufs)).then((text) => {
        if (g.early === mine) g.wait = /(?:^|\s)(?:og|men|eller|at|fordi|så|hvis|som|øh+m?|altså)[.,…\s]*$|[,…]$|\.\.\.$/i.test(text) ? 2.4 : 1.25; // midt i en tanke
        if (ear.got === g && text && !mouth.isEcho(text)) heard(text, true);
        return text;
      }).finally(() => { g.asking = false; });
      mine.done.catch(() => { if (g.early === mine) mine.failed = true; });
    }
    if (g.silent > g.wait || g.bufs.length * dt > 180) finish();
  }
  function finish() {
    const g = ear.got;
    if (!g) return;
    ear.got = null;
    if (g.voiced < .25) { nothing(); return; } // et host eller en dør
    setMode('skriver');
    record(g);
    pump();
  }
  // Det, der er sagt, men endnu ikke skrevet ud: ældste først, så det altid bliver sendt i den rækkefølge, det blev sagt.
  const takes = [];
  // Det samme fra en samtale, der er lukket. Det ender i kladden i den samtale, hvor det blev sagt.
  const saved = new Set();
  function record(g) {
    const t = { sound: wav(g.bufs), text: g.early && !g.early.failed ? g.early.done : null };
    t.text ||= write(t.sound);
    t.text.catch(() => {});
    takes.push(t);
  }
  const offline = (err) => err instanceof TypeError || err.name === 'TimeoutError' || [401, 502, 503, 504].includes(err.status);
  async function pump() {
    const t = takes[0];
    if (!t || t.busy) return;
    t.busy = true;
    let said = '', failed = null;
    try { said = await (t.text ||= write(t.sound)); } catch (err) { failed = err; t.text = null; }
    t.busy = false;
    if (takes[0] !== t) return; // samtalen er lukket imens
    if (failed) {
      if (ear.got) return; // der tales igen, og bagefter prøves der igen
      setMode('hviler', 'Det gik ikke');
      tell(offline(failed) ? 'Der er ingen forbindelse til hubben lige nu. Det, du sagde, er gemt, så længe appen er åben.' : 'Det, du sagde, kunne ikke skrives ud. Det er gemt, så længe appen er åben.', 'Prøv igen', () => { setMode('skriver'); pump(); });
      return;
    }
    takes.shift();
    if (!said || mouth.isEcho(said)) nothing(); else done(said);
    pump();
  }
  const here = () => chatId || window.__draftKey?.() || 'forside';
  function aside(key) {
    for (const t of takes.splice(0)) saved.add(Object.assign(t, { key }));
    rescue();
  }
  let rescuing = false;
  async function rescue() {
    if (rescuing || $('app-shell').classList.contains('hidden')) return;
    rescuing = true;
    for (const t of saved) {
      try { keep(await (t.text ||= write(t.sound)), t.key); } catch (err) {
        t.text = null;
        if (offline(err)) {
          if (!ui && !t.told) window.__ui?.toast('Det, du sagde, bliver lagt i skrivefeltet, når der er forbindelse til hubben igen.');
          t.told = true;
          break;
        }
        t.tries = (t.tries || 0) + 1;
        if (t.tries < 3) break; // det næste venter, så rækkefølgen holder
        window.__ui?.toast('Noget af det, du sagde, kunne ikke skrives ud. Sig det igen.', true);
      }
      saved.delete(t);
    }
    rescuing = false;
  }
  addEventListener('online', rescue);
  window.__every(() => { if (saved.size) rescue(); }, 15000, { hidden: true });
  function wav(bufs, rate = ctx?.sampleRate) {
    const step = rate / 16000 || 3, all = bufs.reduce((n, b) => n + b.length, 0), n = Math.floor(all / step);
    const flat = new Float32Array(all);
    let at = 0;
    for (const b of bufs) { flat.set(b, at); at += b.length; }
    const out = new DataView(new ArrayBuffer(44 + n * 2));
    [0x52494646, 36 + n * 2, 0x57415645, 0x666d7420, 16, 0x00010001, 16000, 32000, 0x00100002, 0x64617461, n * 2]
      .forEach((v, i) => out.setUint32(i * 4, v, [1, 4, 5, 6, 7, 8, 10].includes(i)));
    for (let i = 0; i < n; i += 1) {
      let sum = 0;
      const a = Math.floor(i * step), b = Math.max(a + 1, Math.floor((i + 1) * step));
      for (let k = a; k < b; k += 1) sum += flat[k];
      out.setInt16(44 + i * 2, Math.max(-1, Math.min(1, sum / (b - a))) * 32767, true);
    }
    return new Blob([out], { type: 'audio/wav' });
  }
  async function write(sound, before = '', final = false) {
    for (let tries = 0; ; tries += 1) {
      const form = new FormData();
      form.append('file', sound, 'tale.wav');
      if (before) form.append('before', before);
      try {
        const got = await (await call(`/api/voice/transcribe?language=da&talk=true${final ? '&final=true' : ''}`, { method: 'POST', body: form, signal: AbortSignal.timeout(60000) })).json();
        window.__lyd.better = Boolean(got.better);
        return String(got.text || '').trim();
      } catch (err) {
        if (tries > 1 || !(err instanceof TypeError || /HTTP 50[234]/.test(err.message))) throw err;
        await pause(700 * (tries + 1));
      }
    }
  }

  // ==================== Munden: oplæsning, én sætning ad gangen ====================
  const canTalk = 'speechSynthesis' in window && 'SpeechSynthesisUtterance' in window;
  const speed = () => [1, 1.25, 1.5].find((r) => String(r) === store.get('aihub_fart')) || 1; // samme valg som "Læs højt"
  const danish = () => (canTalk ? speechSynthesis.getVoices().filter((v) => /^da/i.test(v.lang)) : []);
  const ownVoice = () => { const da = danish(); return da.find((v) => /premium|enhanced|natural|forbedret/i.test(v.name)) || da.find((v) => v.localService) || da[0] || null; };
  let hub = store.get('aihub_stemme') === 'hub', hubReady = false;

  const mouth = {
    list: [], now: null, go: 0, out: null, kick: 0, dumb: '', last: [],
    add(list) { this.list.push(...list); if (!this.held) this.next(); },
    async next() {
      if (this.now || this.held || !live()) return;
      const it = this.list.shift();
      if (!it) { spoken(); return; }
      if (!it.say) { mark(it); this.next(); return; }
      const go = this.go += 1;
      this.now = it;
      ear.echoAge = Math.min(ear.echoAge || 0, .5);
      this.last = [...this.last.slice(-2), it.say];
      if (mode !== 'hoerer') setMode('taler');
      mark(it);
      try { await (hub && hubReady ? this.byHub(it, go) : this.byDevice(it, go)); } catch {
        if (go !== this.go) return;
        if (hub && hubReady) { hubReady = false; this.list.unshift(it); } // hubbens stemme svarer ikke: telefonens egen tager over
      }
      if (go !== this.go) return;
      this.now = null;
      this.next();
    },
    fetchHub(it) {
      if (!it.sound) {
        const ac = new AbortController(), late = setTimeout(() => ac.abort(), 20000);
        (this.fetches ||= new Set()).add(ac);
        it.sound = call('/api/speech/say', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ text: it.say.slice(0, 1000), rate: speed() }), signal: ac.signal })
          .then((r) => r.arrayBuffer()).then((b) => ctx.decodeAudioData(b));
        it.sound.finally(() => { clearTimeout(late); this.fetches.delete(ac); }).catch(() => {});
      }
      it.sound.catch(() => {});
      return it.sound;
    },
    async byHub(it, go) {
      const sound = this.fetchHub(it);
      this.list.filter((x) => x.say).slice(0, 2).forEach((x) => this.fetchHub(x));
      const buffer = await sound;
      if (go !== this.go) return;
      this.meter ||= new AnalyserNode(ctx, { fftSize: 512, smoothingTimeConstant: .6 });
      this.meter.connect(ctx.destination);
      await new Promise((ok) => {
        const src = this.src = new AudioBufferSourceNode(ctx, { buffer });
        src.onended = ok;
        src.connect(this.meter);
        src.start();
      });
    },
    byDevice(it, go) {
      const voices = canTalk ? speechSynthesis.getVoices() : [];
      if (!canTalk || (voices.length && !danish().length)) {
        this.mute(`${canTalk ? 'Her er ingen dansk stemme' : 'Browseren kan ikke læse højt'}, så svaret vises kun som tekst. Du kan slå hubbens egen stemme til under Indstillinger.`);
        return Promise.resolve();
      }
      return new Promise((ok) => {
        const u = this.u = new SpeechSynthesisUtterance(it.say);
        u.lang = 'da-DK'; u.rate = speed();
        const voice = ownVoice();
        if (voice) u.voice = voice;
        let begun2 = false, still = 0, waited = 0;
        const end = () => { clearInterval(watch); ok(); };
        u.onstart = () => { begun2 = true; };
        u.onboundary = () => { this.kick = 1; };
        u.onend = end; u.onerror = end;
        // Nogle telefoner glemmer at sige til, når de er færdige eller aldrig kom i gang.
        const watch = setInterval(() => {
          if (go !== this.go) { end(); return; }
          still = speechSynthesis.speaking ? 0 : still + 250;
          waited += 250;
          if (still > 700 && begun2) end();
          else if (!begun2 && waited > 4000) { this.mute('Stemmen kom ikke i gang, så svaret vises kun som tekst.'); speechSynthesis.cancel(); end(); }
        }, 250);
        speechSynthesis.speak(u);
      });
    },
    mute(why) { if (!this.dumb) tell(why); this.dumb = why; this.list.forEach((x) => { x.say = ''; }); },
    silence() {
      this.go += 1;
      this.now = null;
      try { this.src?.stop(); } catch {}
      this.src = null;
      if (canTalk) speechSynthesis.cancel();
    },
    hold() { if (this.now) this.list.unshift(this.now); this.held = true; this.silence(); }, // sætningen læses forfra, hvis det var en falsk alarm
    resume() { this.held = false; this.next(); },
    stop() { this.fetches?.forEach((ac) => ac.abort()); this.silence(); this.list = []; this.held = false; }, // det, der ikke skal læses alligevel, hentes heller ikke
    // Hørte mikrofonen bare oplæsningen?
    isEcho(text) {
      const words = (t) => t.toLowerCase().match(/[\p{L}\d]+/gu) || [];
      const mine = words(text), said = new Set(words(this.last.join(' ')));
      return this.over && mine.length > 2 && mine.filter((w) => said.has(w)).length / mine.length > .7;
    },
  };

  // ==================== Samtalen ====================
  function begun(over) {
    mouth.hold();
    mouth.over = over;
    tell('');
    setMode('hoerer');
    ui.box.classList.add('hearing');
  }
  function nothing() {
    if (!live()) return;
    ui.box.classList.remove('hearing');
    if (takes.length) { setMode('skriver'); pump(); return; }
    if (held) { done(''); return; }
    ui.you.textContent = turn?.asked || '';
    ui.you.classList.remove('part');
    idle();
    mouth.resume();
  }
  function done(text) {
    held = [held, text].filter(Boolean).join(' ');
    if (ear.got || takes.length) { heard(held, true); return; } // man er begyndt at tale igen
    const all = held;
    held = '';
    mouth.stop();
    ui.box.classList.remove('hearing');
    if (/^(?:stop|stop nu|stop det|hold op|ti stille|vær stille)\W*$/i.test(text || all)) {
      if (busy()) $('chat-stop-btn')?.click();
      if (turn) turn.quiet = true;
      heard(all, false);
      setMode('lytter');
      keep(all.slice(0, all.length - (text || all).length).trim(), here()); // det, der blev sagt før "stop", smides ikke væk
      return;
    }
    ask(all);
  }
  function heard(text, part) {
    if (part && held && !text.startsWith(held)) text = `${held} ${text}`;
    ui.you.textContent = text;
    ui.you.classList.toggle('part', Boolean(part));
    if (text) { ui.box.classList.add('talked'); clearReply(); }
  }
  const same = (text) => (S.activeChat?.messages || []).filter((m) => m.role === 'user' && String(m.content).trim() === text);

  // Sender det sagte ad samme vej som skrivefeltet, også når der er kø.
  function ask(text) {
    const draft = input.value, wasBusy = busy();
    turn = { asked: text, before: same(text).length, n: 0, all: [], at: Date.now(), quiet: false, ready: false };
    heard(text, false);
    blip();
    input.value = text;
    // I en ren samtale afbryder man svaret, som når man taler sammen. Arbejder agenten, venter beskeden i køen.
    window.__sendSpoken(wasBusy && isChat());
    input.value = draft;
    input.dispatchEvent(new Event('input', { bubbles: true }));
    setMode('venter');
    watch();
  }
  // Blev der lukket, mens der blev talt, ligger det sagte i skrivefeltet i den samtale, hvor det blev sagt, efter det, der stod der.
  function keep(text, key) {
    if (!text) return;
    const both = (now) => [now?.trimEnd(), text].filter(Boolean).join(' ');
    if (key === window.__draftKey?.()) {
      input.value = both(input.value);
      input.dispatchEvent(new Event('input', { bubbles: true }));
      return;
    }
    S.draftsByChat[key] = both(S.draftsByChat[key]);
    window.__husk?.set(key, S.draftsByChat[key], S.attachmentsByChat[key]);
    window.__renderThreads?.();
  }

  const textOf = (parts) => (parts || []).filter((p) => p?.t === 'text').map((p) => p.text).join('\n\n');
  const inQueue = (text) => [...(S.activeChat?.queue || []), ...(S.queuesByChat[S.activeChatId] || [])].find((q) => String(q.prompt).trim() === text);

  // Følger svaret i den åbne samtale. Kaldes hele tiden, mens samtalen er åben.
  function watch() {
    if (!live()) return;
    if (S.activeChatId !== chatId) {
      if (chatId) { close(); return; } // en anden samtale er åbnet, fx fra en besked på telefonen
      chatId = S.activeChatId;
    }
    if (mode === 'lytter' && !busy() && !muted && Date.now() - quietSince > 120000) { rest(); return; }
    if (ear.node && mode === 'lytter' && Date.now() - ear.beat > 4000) { rest('Lyden blev afbrudt, måske af et opkald.'); return; }
    if (!turn || turn.ready) return;
    const run = S.activeRuns[chatId], waiting = inQueue(turn.asked);
    const mine = same(turn.asked), asked = mine.length > turn.before ? mine[mine.length - 1] : null;
    if (waiting) {
      if (waiting.error) { lost(`Beskeden blev ikke sendt: ${waiting.error}`); return; }
      if (mode === 'venter') { const now = run ? story.doing(run) : ''; say(/^(?:|Skriver|Tænker)$/.test(now) ? 'I kø, til det første svar er færdigt' : `I kø. ${now}`); }
      turn.at = Date.now();
      return;
    }
    if (!asked) { if (Date.now() - turn.at > 8000 && !busy()) lost('Beskeden kom ikke af sted. Prøv at sige den igen.'); return; }
    const after = S.activeChat.messages.slice(S.activeChat.messages.indexOf(asked) + 1);
    const answers = after.filter((m) => m.role === 'assistant');
    if (run) {
      turn.at = Date.now();
      feed([...answers.map((m) => textOf(m.parts) || m.content || ''), textOf(run.parts)].filter(Boolean).join('\n\n'), false);
      if (mode === 'venter') say(story.doing(run));
    } else if (S.streamingChats.has(chatId) || S.activeChat.resume) { // også når en større model går i gang om et øjeblik
      turn.at = Date.now();
    } else if (answers.length) {
      feed(answers.map((m) => textOf(m.parts) || m.content || '').join('\n\n'), true);
      turn.ready = true;
      if (!mouth.now && !mouth.list.length && !mouth.held) idle();
    } else if (Date.now() - turn.at > 6000) lost('Der kom ikke noget svar.');
  }
  function lost(why) { turn = null; tell(why); if (mode === 'venter') idle(); }

  function feed(text, final) {
    if (!text) return;
    const list = pieces(text, final);
    if (!final && list.length < turn.n) return; // en halv tabel kan et øjeblik skjule det, der allerede er delt ud
    let from = turn.n;
    // Er teksten hentet på ny, findes stedet igen ud fra det sidste, der blev delt ud.
    const last = turn.all[turn.n - 1];
    if (last && list[from - 1]?.show !== last.show) {
      from = list.findLastIndex((p) => p.show === last.show) + 1;
      if (!from) from = list.length;
    }
    const fresh = list.slice(from);
    turn.n = list.length;
    turn.all = list.slice(0, from).concat(fresh);
    if (!fresh.length) return;
    paintReply(fresh);
    if (turn.quiet || mouth.dumb) { fresh.forEach((p) => { p.say = ''; }); }
    if (turn.quiet) return;
    mouth.add(fresh);
  }
  // Der er ikke mere at læse op lige nu.
  function spoken() {
    if (!live() || mode === 'hoerer' || mode === 'skriver' || mode === 'hviler') return;
    if (turn && !turn.ready && !turn.quiet) { setMode('venter'); watch(); return; }
    idle();
  }
  function idle() {
    if (!live() || mode === 'hviler') return;
    if (!ear.stream) rest();
    else setMode(turn && !turn.ready && !turn.quiet ? 'venter' : 'lytter');
  }

  function rest(why) {
    if (!live()) return;
    // Ryger mikrofonen midt i en sætning, ender det, der blev sagt, i skrivefeltet.
    const half = ear.got;
    ear.got = null;
    if (half?.voiced > .6) {
      keep(held, here());
      held = '';
      record(half);
      aside(here());
    }
    mouth.stop();
    closeEar();
    setMode('hviler');
    tell(why ? `${why} Tryk på stjernen for at fortsætte.` : 'Mikrofonen er slukket. Tryk på stjernen for at fortsætte.');
  }

  // ==================== Billedet ====================
  let reply = null; // det sidste afsnit, der skrives i
  function clearReply() { ui.reply.replaceChildren(); reply = null; ui.box.classList.remove('answered'); }
  function paintReply(list) {
    ui.box.classList.add('talked', 'answered');
    for (const p of list) {
      if (!reply || reply.at !== p.block) {
        reply = { at: p.block, node: el(p.kind === 'chip' ? 'button' : 'p', `vc-${p.kind}`) };
        if (p.num) reply.node.dataset.num = `${p.num}.`;
        if (p.kind === 'chip') { reply.node.title = 'Se det i samtalen'; reply.node.onclick = () => close(); }
        ui.reply.append(reply.node);
      }
      p.node = el('span', turn.quiet || mouth.dumb ? 'said' : '');
      p.node.textContent = p.show;
      reply.node.append(p.node, ' ');
    }
  }
  function mark(it) {
    if (!it.node) return;
    ui.reply.querySelector('.now')?.classList.replace('now', 'said');
    it.node.classList.add(it.say ? 'now' : 'said');
    const box = ui.text, top = it.node.getBoundingClientRect().top - box.getBoundingClientRect().top + box.scrollTop;
    if (Date.now() - (ui.touched || 0) > 4000) box.scrollTo({ top: Math.max(0, top - box.clientHeight * .3), behavior: calm.matches ? 'auto' : 'smooth' });
  }

  // Stjernen: tolv stråler, der følger stemmen, mens man taler, løber rundt, mens der tænkes, og bølger, mens der svares.
  const RAYS = 12, rays = new Float32Array(RAYS).fill(.2), bins = new Uint8Array(256);
  let glow = 0, dim = 0, spin = 0, frameNo = 0, lastDraw = 0;
  function draw(ts) {
    if (!ui) return;
    frameNo = requestAnimationFrame(draw);
    const dt = Math.min(.05, (ts - lastDraw) / 1000 || .016), t = ts / 1000, c = ui.canvas, g = c.getContext('2d');
    lastDraw = ts;
    const dpr = Math.min(3, devicePixelRatio || 1), size = c.clientWidth;
    if (c.width !== Math.round(size * dpr)) { c.width = c.height = Math.round(size * dpr); ui.color = getComputedStyle(ui.canvas).color; }
    let level = 0;
    const talking = mode === 'taler', hearing = mode === 'lytter' || mode === 'hoerer';
    if (talking && mouth.meter && mouth.src) {
      mouth.meter.getByteFrequencyData(bins);
      for (let i = 2; i < 40; i += 1) level += bins[i] / 38 / 170;
    } else if (talking) { // telefonens egen stemme kan ikke måles, så her følges ordene
      mouth.kick *= Math.exp(-dt * 5);
      level = .32 + .2 * Math.sin(t * 7.3) * Math.sin(t * 3.1) + .16 * Math.sin(t * 12.7) + mouth.kick * .3;
    } else if (hearing && !muted) level = ear.level;
    level = Math.max(0, Math.min(1, level));
    const still = calm.matches;
    if (!still) spin += dt * (mode === 'venter' || mode === 'skriver' ? .5 : talking ? .16 : .06);
    glow += ((mode === 'hviler' || muted && hearing ? 0 : .35 + level * .65) - glow) * Math.min(1, dt * 7);
    dim += ((mode === 'hviler' || muted && hearing ? .4 : 1) - dim) * Math.min(1, dt * 6);
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.clearRect(0, 0, size, size);
    g.translate(size / 2, size / 2);
    const R = size / 2;
    const halo = g.createRadialGradient(0, 0, R * .1, 0, 0, R);
    g.globalAlpha = .2 * glow;
    halo.addColorStop(0, ui.color); halo.addColorStop(1, ui.color.replace('rgb(', 'rgba(').replace(')', ', 0)'));
    g.fillStyle = halo;
    g.fillRect(-R, -R, size, size);
    g.globalAlpha = 1;
    c.style.opacity = dim;
    g.strokeStyle = ui.color; g.lineCap = 'round'; g.lineWidth = R * .074;
    for (let i = 0; i < RAYS; i += 1) {
      let want = i % 2 ? .37 : .46;
      if (mode === 'venter' || mode === 'skriver' || mode === 'start') want += still ? .06 : .24 * Math.max(0, Math.cos(i / RAYS * Math.PI * 2 - t * 3.4)) ** 3 - .06;
      else if (mode === 'hviler' || muted && hearing) want -= .1;
      else {
        const own = .62 + .38 * Math.sin(i * 2.4 + t * 5.1) * Math.sin(i * 1.3 - t * 3.7);
        want += (still ? level * .14 : level * .46 * own) + (still ? 0 : .025 * Math.sin(t * 1.9 + (i % 2) * 1.6));
      }
      rays[i] += (want - rays[i]) * Math.min(1, dt * (want > rays[i] ? 22 : 9));
      const a = i / RAYS * Math.PI * 2 + spin - Math.PI / 2;
      g.beginPath();
      g.moveTo(Math.cos(a) * R * .05, Math.sin(a) * R * .05);
      g.lineTo(Math.cos(a) * R * rays[i], Math.sin(a) * R * rays[i]);
      g.stroke();
    }
  }

  function build() {
    const box = el('div', 'vc');
    box.setAttribute('role', 'dialog');
    box.tabIndex = -1;
    box.setAttribute('aria-label', 'Samtale med stemmen');
    box.innerHTML = `<button type="button" class="vc-star" aria-label="Afbryd eller fortsæt"><canvas></canvas></button><p class="vc-now" role="status"></p>
      <div class="vc-text"><p class="vc-you"></p><div class="vc-reply"></div></div><div class="vc-note" role="alert"></div>
      <div class="vc-foot"><button type="button" class="vc-mic" aria-pressed="false" aria-label="Slå mikrofonen fra">${icon(`${MIC}<path class="vc-slash" d="M4.500 4.500l15 15"/>`)}</button><button type="button" class="vc-close" aria-label="Afslut samtalen">${icon(CLOSE)}</button></div>`;
    const q = (s) => box.querySelector(s);
    ui = { box, star: q('.vc-star'), canvas: q('canvas'), now: q('.vc-now'), text: q('.vc-text'), you: q('.vc-you'), reply: q('.vc-reply'), note: q('.vc-note'), mic: q('.vc-mic') };
    ui.star.onclick = tap;
    ui.mic.onclick = () => mute(!muted);
    q('.vc-close').onclick = () => close();
    for (const ev of ['wheel', 'touchmove']) ui.text.addEventListener(ev, () => { ui.touched = Date.now(); }, { passive: true });
    document.body.append(box);
    reply = null;
    if (!calm.matches) {
      const at = sendBtn.getBoundingClientRect(), me = box.getBoundingClientRect(), x = at.x + at.width / 2 - me.x, y = at.y + at.height / 2 - me.y;
      if (me.width === innerWidth) box.animate([{ clipPath: `circle(20px at ${x}px ${y}px)`, opacity: .6 }, { clipPath: `circle(${Math.hypot(me.width, me.height)}px at ${x}px ${y}px)`, opacity: 1 }], { duration: 420, easing: EASE });
      else box.animate([{ transform: 'translateY(16px) scale(.96)', opacity: 0 }, { transform: 'none', opacity: 1 }], { duration: 260, easing: EASE });
      ui.canvas.animate([{ transform: 'scale(.5)', opacity: 0 }, { transform: 'none', opacity: 1 }], { duration: 480, easing: EASE });
    }
    if (box.offsetWidth === innerWidth) { box.setAttribute('aria-modal', 'true'); window.__ui.trap(box); }
    box.focus({ preventScroll: true });
    frameNo = requestAnimationFrame(draw);
  }

  function tap() {
    if (mode === 'hviler') { wakeUp(); return; }
    if (mode === 'hoerer') { tell(''); finish(); return; }
    if (mode === 'taler') { if (turn) turn.quiet = true; mouth.stop(); ui.reply.querySelectorAll('span').forEach((s) => { s.className = 'said'; }); setMode('lytter'); }
  }
  function mute(on) {
    muted = on;
    ear.stream?.getAudioTracks().forEach((t) => { t.enabled = !on; });
    ear.before = []; ear.loud = 0; ear.level = 0;
    ui.mic.setAttribute('aria-pressed', String(on));
    ui.mic.setAttribute('aria-label', on ? 'Slå mikrofonen til' : 'Slå mikrofonen fra');
    const g = ear.got;
    if (g && on && g.voiced < .25) { ear.got = null; nothing(); return; }
    // Er man midt i en sætning, venter den. Den sendes ikke halv.
    if (g) { g.silent = 0; tell(on ? 'Det, du nåede at sige, venter. Slå mikrofonen til for at tale videre, eller tryk på stjernen for at sende det.' : ''); }
    setMode(mode, mode === 'venter' ? ui.now.textContent : undefined);
  }
  // Et lille lydtegn: det er hørt.
  function blip() {
    if (ctx?.state !== 'running') return;
    const t = ctx.currentTime, tone = new OscillatorNode(ctx, { frequency: 620 }), vol = new GainNode(ctx, { gain: 0 });
    tone.frequency.exponentialRampToValueAtTime(880, t + .09);
    vol.gain.linearRampToValueAtTime(.05, t + .015);
    vol.gain.exponentialRampToValueAtTime(.0001, t + .16);
    tone.connect(vol).connect(ctx.destination);
    tone.start(); tone.stop(t + .17);
  }

  // ==================== Åbn og luk ====================
  async function start() {
    const mine = ui;
    ui.box.classList.remove('no-mic');
    setMode('start');
    if (!window.isSecureContext || !navigator.mediaDevices?.getUserMedia) {
      ui.box.classList.add('no-mic');
      setMode('hviler', 'Mikrofonen kan ikke bruges her');
      tell('Mikrofonen virker kun, når siden åbnes med en adresse, der begynder med https. Åbn hubben med den adresse, og prøv igen.');
      ui.star.disabled = true;
      return;
    }
    fetch('/api/voice/ready', { method: 'POST' }).catch(() => {}); // gøres klar, mens der tales
    try {
      // Lyden skal vækkes i selve trykket. Ellers er telefonen tavs bagefter.
      ctx ||= new (window.AudioContext || window.webkitAudioContext)();
      ctx.onstatechange = () => { if (live() && ctx && ctx.state !== 'running' && ctx.state !== 'closed' && mode !== 'start') setTimeout(() => ctx?.resume().catch(() => {}), 300); };
      ctx.resume().catch(() => {});
      if (canTalk && !hub) { const u = new SpeechSynthesisUtterance(' '); u.volume = 0; speechSynthesis.cancel(); speechSynthesis.speak(u); }
      try { navigator.audioSession.type = 'play-and-record'; } catch {}
      if (hub) call('/api/speech?warm=true').then((r) => r.json()).then((s) => { hubReady = s.state === 'klar'; }).catch(() => { hubReady = false; });
      await openEar();
      if (ui !== mine) return;
      setMode(turn && !turn.ready ? 'venter' : 'lytter');
      mouth.next();
    } catch (err) {
      if (ui !== mine) return;
      closeEar();
      ui.box.classList.add('no-mic');
      const no = /NotAllowed|Permission|Security/.test(err.name), none = /NotFound|DevicesNotFound|Overconstrained/.test(err.name);
      setMode('hviler', no ? 'Mikrofonen er ikke tilladt' : none ? 'Ingen mikrofon fundet' : 'Mikrofonen kom ikke i gang');
      tell(no ? DENIED : none ? 'Sæt en mikrofon til, og prøv igen.' : 'Måske bruger en anden app den lige nu. Luk den, og prøv igen.', 'Prøv igen', start);
      if (no && MAC_APP) { const b = el('button', 'vc-again', 'Se hvordan'); b.onclick = macHelp; ui.note.append(b); }
    }
  }
  // Går man videre uden at prøve igen, kommer det sagte i skrivefeltet i stedet.
  function wakeUp() { if (takes[0] && !takes[0].busy) { keep(held, here()); held = ''; aside(here()); } tell(''); ear.stream ? (ctx.resume(), setMode('lytter')) : start(); }

  function open() {
    if (ui) return;
    document.querySelector('[data-talk="stop"]')?.click(); // "Læs højt" i samtalen
    if (canTalk) speechSynthesis.cancel();
    input.blur();
    Object.assign(mouth, { list: [], now: null, held: false, src: null, meter: null, dumb: '', last: [] });
    turn = null; held = ''; muted = false; chatId = S.activeChatId || null;
    build();
    start();
    timer = setInterval(watch, 120);
    release = window.__mobile?.layer(() => close());
    rescue();
    navigator.wakeLock?.request('screen').then((w) => { if (ui) wake = w; else w.release(); }).catch(() => {});
  }
  function close() {
    if (!ui) return;
    const { box } = ui, half = ear.got, key = here();
    keep(held, key);
    if (half?.voiced > .6) record(half);
    ear.got = null; held = '';
    mouth.stop();
    closeEar();
    clearInterval(timer);
    cancelAnimationFrame(frameNo);
    ui = null; mode = '';
    aside(key);
    ctx?.close().catch(() => {});
    ctx = null;
    try { navigator.audioSession.type = 'auto'; } catch {}
    wake?.release().catch(() => {});
    wake = null;
    release?.();
    release = null;
    box.inert = true;
    if (calm.matches || document.hidden) box.remove();
    else box.animate([{ opacity: 1, transform: 'none' }, { opacity: 0, transform: box.offsetWidth === innerWidth ? 'translateY(24px)' : 'scale(.96)' }], { duration: 200, easing: EASE, fill: 'forwards' }).finished.finally(() => box.remove());
    if (matchMedia('(min-width:821px)').matches) input.focus();
  }

  // En telefon lukker for lyden, når appen ikke er fremme. På en computer må samtalen gerne fortsætte bag et andet vindue.
  document.addEventListener('visibilitychange', () => { if (document.hidden && matchMedia('(pointer:coarse)').matches) close(); });
  addEventListener('pagehide', close);
  document.addEventListener('keydown', (e) => { if (ui && e.key === 'Escape') { e.preventDefault(); e.stopImmediatePropagation(); close(); } }, true);

  // --- Knappen: uden tekst i feltet er det en lydbølge ---
  sendBtn.append(el('span', 'vc-wave', icon(WAVE)));
  const empty = () => !input.value.trim() && !window.__hasFiles();
  const label = () => { const t = empty() ? 'Tal sammen' : 'Send'; sendBtn.setAttribute('aria-label', t); };
  sendBtn.addEventListener('click', (e) => {
    if (!empty()) { setTimeout(label); return; }
    e.stopImmediatePropagation();
    e.preventDefault();
    open();
  }, true);
  input.addEventListener('input', label);
  addEventListener('aihub-filer', label);
  new MutationObserver(label).observe($('chat-messages'), { childList: true });
  label();

  // ==================== Indstillinger ====================
  const panel = el('div', 'panel u-panel vc-set', `<div class="panel-head"><h2 id="vc-set-title">Samtale med stemmen</h2></div>
    <p class="muted">Tryk på lydbølgen ved skrivefeltet, og tal. Svaret bliver læst højt.</p>
    <div class="push-choice" role="group" aria-labelledby="vc-set-title"><button type="button" data-voice="">Enhedens stemme</button><button type="button" data-voice="hub">Hubbens stemme</button></div>
    <div class="push-choice" role="group" aria-label="Fart"><button type="button" data-speed="1">Normal</button><button type="button" data-speed="1.25">Lidt hurtigere</button><button type="button" data-speed="1.5">Hurtig</button></div>
    <div class="vc-set-foot"><button type="button" class="btn btn-ghost" data-do="try">Hør en prøve</button><button type="button" class="btn btn-ghost" data-do="drop" hidden>Fjern hubbens stemme</button></div>
    <p class="push-note" role="status"></p>
    <div class="vc-keep"${APPLE ? '' : ' hidden'}><h3 id="vc-keep-title">Mikrofonen på iPhone og iPad</h3>
      <div class="push-choice" role="group" aria-labelledby="vc-keep-title"><button type="button" data-mic="">Spørg hver gang</button><button type="button" data-mic="klar">Hold den klar</button></div>
      <p class="muted">Holdes den klar, spørger telefonen kun første gang, du taler, efter at appen er åbnet. Hubben hører kun med, når du trykker, men telefonens orange prik lyser, og musik fra andre apps kan stoppe.</p></div>`);
  const note = panel.querySelector('.push-note');
  let state = '';
  function paintSet(text) {
    panel.querySelectorAll('[data-voice]').forEach((b) => b.setAttribute('aria-pressed', String((b.dataset.voice === 'hub') === hub)));
    panel.querySelectorAll('[data-speed]').forEach((b) => b.setAttribute('aria-pressed', String(Number(b.dataset.speed) === speed())));
    panel.querySelectorAll('[data-mic]').forEach((b) => b.setAttribute('aria-pressed', String((b.dataset.mic === 'klar') === mic.keep)));
    panel.querySelector('[data-do="drop"]').hidden = state !== 'klar';
    panel.querySelector('[data-do="try"]').disabled = hub && state !== 'klar';
    if (text != null) note.textContent = text;
  }
  const HUB_NOTE = 'Hubbens stemme er dansk og lyder ens på alle dine enheder.';
  async function voiceState(method, path = '/api/speech') {
    const s = await (await call(path, { method })).json();
    state = s.state;
    return s;
  }
  async function chooseHub() {
    hub = true;
    store.set('aihub_stemme', 'hub');
    paintSet('Henter stemmen');
    try {
      let s = await voiceState('POST', '/api/speech/install');
      while (s.state === 'henter') {
        paintSet(`${s.step} … Den hentes kun én gang og fylder ca. 270 MB på hubben.`);
        await pause(800);
        s = await voiceState('GET');
      }
      if (s.state !== 'klar') throw new Error(s.error || 'Stemmen kunne ikke hentes.');
      if (hub) paintSet(HUB_NOTE); else paintSet();
    } catch (err) {
      hub = false;
      store.set('aihub_stemme', '');
      paintSet(err instanceof TypeError ? 'Der er ingen forbindelse til hubben. Prøv igen.' : err.message);
    }
  }
  const deviceNote = () => (!canTalk ? 'Browseren kan ikke læse højt. Vælg hubbens stemme.' : speechSynthesis.getVoices().length && !danish().length ? 'Denne enhed har ingen dansk stemme. Vælg hubbens stemme.' : '');
  async function sample() {
    if (ui) return;
    const text = 'Hej. Sådan lyder jeg, når jeg læser et svar højt.';
    if (!hub) {
      if (deviceNote()) { paintSet(deviceNote()); return; }
      speechSynthesis.cancel();
      const u = mouth.u = new SpeechSynthesisUtterance(text);
      u.lang = 'da-DK'; u.rate = speed(); u.voice = ownVoice();
      speechSynthesis.speak(u);
      return;
    }
    const own = new (window.AudioContext || window.webkitAudioContext)();
    own.resume();
    try {
      const data = await (await call('/api/speech/say', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ text, rate: speed() }) })).arrayBuffer();
      const src = new AudioBufferSourceNode(own, { buffer: await own.decodeAudioData(data) });
      src.onended = () => own.close();
      src.connect(own.destination);
      src.start();
    } catch { own.close(); paintSet('Prøven kunne ikke afspilles. Prøv igen.'); }
  }
  panel.addEventListener('click', (e) => {
    const b = e.target.closest('button');
    if (!b) return;
    if (b.dataset.mic != null) { store.set('aihub_mikrofon', b.dataset.mic); if (!mic.keep) mic.drop(); paintSet(); }
    else if (b.dataset.speed) { store.set('aihub_fart', b.dataset.speed); paintSet(); }
    else if (b.dataset.voice === 'hub') { if (!hub || state !== 'klar') chooseHub(); }
    else if (b.dataset.voice === '') { hub = false; store.set('aihub_stemme', ''); paintSet(deviceNote()); }
    else if (b.dataset.do === 'try') sample();
    else if (b.dataset.do === 'drop') voiceState('DELETE').then(() => { hub = false; store.set('aihub_stemme', ''); paintSet('Hubbens stemme er fjernet.'); }).catch((err) => paintSet(err.message));
  });
  $('voice-box')?.append(panel);
  window.addEventListener('aihub-view', (e) => { if (e.detail === 'voice') voiceState('GET').then(() => paintSet(hub ? (state === 'klar' ? HUB_NOTE : '') : deviceNote())).catch(() => {}); });
  paintSet();
  if (canTalk) speechSynthesis.getVoices(); // nogle browsere henter først listen, når der bliver spurgt

  const chime = window.__notifyTaskDone; // lydtegnet for et færdigt svar hører ikke til, mens der tales
  if (chime) window.__notifyTaskDone = (...a) => { if (!ui) chime(...a); };

  window.__voice = { open, close, get mode() { return mode; }, pieces };
})();
