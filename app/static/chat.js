(() => {
  const $ = (id) => document.getElementById(id);

  const chatState = {
    catalog: { providers: [] },
    chatProjects: [],
    collapsedProjects: new Set(),
    expandedMoreProjects: new Set(),
    expandTimers: {},
    draggingProjId: null,
    filterQuery: '',
    filterProvider: (() => { try { return localStorage.getItem('aihub_filter_prov') || 'all'; } catch { return 'all'; } })(),
    chats: [],
    activeChatId: null,
    activeChat: null,
    skills: [],
    selectedSkillIds: new Set(),
    attachments: [],
    attachmentsByChat: {},
    draftsByChat: {},
    queuesByChat: {},
    sendCount: {},
    unreadChatIds: new Set(),
    lastMsgCountByChat: {},
    activeRuns: {},
    streamingChats: new Set(),
    abortByChat: {},
    sigs: {},
    recognition: null,
  };

  // Køen ligger i hubben. Her står kun de beskeder, der er på vej derop.
  function getChatQueue(cid) {
    if (!cid) return [];
    const saved = chatState.activeChatId === cid ? chatState.activeChat?.queue || [] : [];
    return [...saved, ...(chatState.queuesByChat[cid] || []).filter((q) => !saved.some((x) => x.id === q.id))];
  }
  const queueLength = (c) => Math.max(c.queued || 0, (chatState.queuesByChat[c.id] || []).length);

  function isChatBusy(cid) {
    return Boolean(cid && (chatState.streamingChats.has(cid) || chatState.activeRuns[cid]));
  }

  function syncComposerControls() {
    const busy = isChatBusy(chatState.activeChatId);
    // Arbejder Claude-appen selv i samtalen, kan hubben hverken stoppe svaret eller komme foran.
    const mine = busy && !chatState.activeRuns[chatState.activeChatId]?.external;
    $('chat-send-now-btn')?.classList.toggle('hidden', !mine);
    const hideStop = !mine && !window.__spoerg?.open(chatState.activeChatId);
    $('chat-stop-btn')?.classList.toggle('hidden', hideStop); // Claude kan også spørge efter svaret
    document.querySelector('.composer-shell')?.classList.toggle('has-stop', !hideStop);
    $('chat-main')?.classList.toggle('has-stop', !hideStop);
    const sendBtn = $('chat-send-btn');
    if (sendBtn) sendBtn.title = busy ? 'Læg besked i kø' : 'Send';
    window.__spoerg?.fill(); // et spørgsmål i svaret kan besvares, når der ikke arbejdes mere
  }

  async function api(path, opts = {}) {
    if (!$('login-screen').classList.contains('hidden')) throw Object.assign(new Error('Log ind igen.'), { status: 401 });
    const res = await fetch(path, {
      credentials: 'same-origin',
      headers: opts.body instanceof FormData ? {} : { 'Content-Type': 'application/json', ...(opts.headers || {}) },
      ...opts,
    });
    if (res.status === 401) window.__showLogin?.();
    const clock = Date.parse(res.headers.get('date'));
    if (clock) window.__skew = clock + 500 - Date.now(); // så en nedtælling passer, selv om uret på enheden går forkert
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw Object.assign(new Error(data.detail || `HTTP ${res.status}`), { status: res.status });
    return data;
  }

  function esc(str) {
    return String(str ?? '').replace(/[&<>"']/g, (c) => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
    }[c]));
  }

  // Letvægts sikker Markdown-renderer. Kodeblokke og tabeller tegnes af code.js
  // Tekst i en linje. Input er allerede escapet, så der kan ikke komme HTML med ind.
  // Et link til en fil, man henter, bliver en knap. Navnet på filen siger, hvad den er til.
  const FILES = { dmg: 'Mac', pkg: 'Mac', exe: 'Windows', msi: 'Windows', msix: 'Windows', appimage: 'Linux', deb: 'Linux', rpm: 'Linux', apk: 'Android', ipa: 'iPhone og iPad', zip: '', '7z': '', rar: '', tar: '', gz: '', tgz: '', xz: '', bz2: '', zst: '', iso: '', img: '', bin: '', uf2: '', hex: '', jar: '', whl: '', vsix: '', docx: '', xlsx: '', pptx: '', csv: '', epub: '' };
  const HENT = '<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 4.5v10M7.5 10.500 12 15l4.500-4.500M5 19.500h14"/></svg>';
  function fileLink(url, label, alone) {
    const m = url.replace(/(?:[?#]|&amp;).*$/, '').match(/^https?:\/\/([^/]+)\/(?:.*\/)?([^/]+\.([a-z0-9]{2,8}))$/i), ext = m?.[3].toLowerCase();
    if (!m || !Object.hasOwn(FILES, ext) || /\/(?:blob|tree)\//.test(url)) return ''; // blob og tree er GitHubs sider om filen, ikke filen selv
    let file = m[2];
    try { file = esc(decodeURIComponent(m[2].replace(/&amp;/g, '&').replace(/&#39;/g, "'")).replace(/[\x00-\x1f\x7f]/g, '')); } catch {} // et skjult tegn her kunne ellers sætte et andet links HTML ind i titlen
    const said = label || file, sub = [FILES[ext], label ? file : '', m[1].replace(/^www\./, '')].filter(Boolean).join(' · ');
    return `<a class="dl${alone ? ' alone' : ''}" href="${url}" target="_blank" rel="noopener" title="Hent ${file}"><span class="dl-ic">${HENT}</span><span class="dl-t"><span class="dl-n">${said}</span>${alone ? `<span class="dl-s">${sub}</span>` : ''}</span>${alone ? '<span class="dl-go">Hent</span>' : ''}</a>`;
  }

  // Pc-programmets egne kommandoer. Et svar må ikke kunne lægge dem i et link.
  const APP_ONLY = /^https?:\/\/(?:[^/?#]*@)?aihub-app\.invalid(?![\w-])/i;
  function renderInline(txt) {
    const alone = /^\s*(?:\*\*)?(?:\[[^\]]+\]\(\S+\)|https?:\/\/\S+)(?:\*\*)?\s*$/.test(txt);
    const keep = [];
    const hold = (html) => `\x01${keep.push(html) - 1}\x01`;
    let out = txt.replace(/`([^`]+)`/g, (_, c) => hold(`<code>${c}</code>`));
    // ![navn](side) er et fund: hubben finder billedet på siden.
    out = out.replace(/!\[([^\]]*)\]\((https?:\/\/(?:[^\s()\x01]|\([^\s()\x01]*\))+)\)/g, (_, t, u) => {
      if (APP_ONLY.test(u)) return t;
      const real = u.replace(/&amp;/g, '&').replace(/&#39;/g, "'"), site = u.replace(/^https?:\/\/(?:www\.)?/, '').replace(/[/?#].*$/, '');
      return hold(`<a class="goods" href="${u}" target="_blank" rel="noopener"><span class="goods-pic"><img src="/api/picture?url=${encodeURIComponent(real)}" alt="" loading="lazy"></span><span class="goods-t">${t.replace(/\x01\d+\x01/g, '') || site}</span><span class="goods-s">${site}</span></a>`);
    });
    out = out.replace(/\[([^\]]+)\]\((https?:\/\/(?:[^\s()\x01]|\([^\s()\x01]*\))+)\)/g, (_, t, u) => (APP_ONLY.test(u) ? t : hold(fileLink(u, t, alone) || `<a href="${u}" target="_blank" rel="noopener">${t}</a>`)));
    out = out.replace(/https?:\/\/[^\s<\x01]+/g, (m) => {
      if (APP_ONLY.test(m)) return m;
      const url = m.replace(/(?:&(?:quot|gt|lt|#39);|[.,;:!?)\]*])+$/, '');
      return hold(fileLink(url, '', alone) || `<a href="${url}" target="_blank" rel="noopener">${url}</a>`) + m.slice(url.length);
    });
    out = out.replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>').replace(/(^|[\s(])\*([^\s*][^*]*)\*(?=[\s.,;:!?)]|$)/g, '$1<em>$2</em>');
    for (let i = 0; i < 3 && out.includes('\x01'); i += 1) out = out.replace(/\x01(\d+)\x01/g, (_, n) => keep[n]);
    return out;
  }

  function renderBlocks(lines) {
    const out = [];
    const ITEM = /^(\s*)([-*•]|\d+[.)])\s+(.*)$/;
    const AMOUNT = /^(?:<strong>)?(?:ca\. ?|[~≈+−–-] ?)?[$€£]? ?\d[\d.,\s]*(?: ?(?:%|°?[A-Za-zÆØÅæøå°µ/³²]{1,6}\.?))?(?:<\/strong>)?$|^[–—-]$/;
    // Kun ét sted i mønsteret må sluge mellemrum, ellers går en skæv streg i stå.
    const isRule = (l) => l.includes('|') && /^\|?[ \t]*:?-{2}/.test(l.trim()) && /^[\s:|-]*$/.test(l);
    const isTable = (i) => (lines[i] || '').includes('|') && isRule(lines[i + 1] || '');
    // \| er en lodret streg inde i en celle.
    const cells = (l) => l.trim().replace(/\\\|/g, '\x02').replace(/^\||\|$/g, '').split('|').map((c) => renderInline(c.trim().replace(/\x02/g, '|')));
    const special = (i) => /^\s*$|^#{1,6} |^\s*(?:-{3,}|\*{3,})\s*$|^&gt; ?|^\s*\x00CODEBLOCK_/.test(lines[i]) || ITEM.test(lines[i]) || isTable(i);
    let i = 0;
    while (i < lines.length) {
      const l = lines[i];
      let m;
      if (!l.trim()) { i += 1; continue; }
      if ((m = l.match(/^(#{1,6}) (.+)$/))) {
        const n = Math.min(m[1].length, 4);
        out.push(`<h${n}>${renderInline(m[2])}</h${n}>`); i += 1; continue;
      }
      if (/^\s*(?:-{3,}|\*{3,})\s*$/.test(l)) { out.push('<hr>'); i += 1; continue; }
      if (/^\s*\x00CODEBLOCK_/.test(l)) { out.push(l.trim()); i += 1; continue; }
      if (isTable(i)) {
        const head = cells(l); const rows = [], marks = cells(lines[i + 1]);
        i += 2;
        while (i < lines.length && lines[i].includes('|') && lines[i].trim()) { rows.push(cells(lines[i])); i += 1; }
        // Tal står til højre, så de kan sammenlignes. Den første kolonne er navnet på rækken.
        const side = head.map((_, n) => {
          const m = marks[n] || '', all = rows.map((r) => r[n]).filter(Boolean);
          return /^:-+:$/.test(m) ? 'mid' : /^-+:$/.test(m) || (n && !m.startsWith(':') && all.length && all.every((c) => AMOUNT.test(c))) ? 'num' : '';
        });
        out.push(window.__code.table(head, rows, side));
        continue;
      }
      if (/^&gt; ?/.test(l)) {
        const q = [];
        while (i < lines.length && /^&gt; ?/.test(lines[i])) { q.push(renderInline(lines[i].replace(/^&gt; ?/, ''))); i += 1; }
        out.push(`<blockquote>${q.join('<br>')}<button type="button" class="code-copy ic quote-copy" data-copy-quote aria-label="Kopiér teksten" title="Kopiér teksten">${window.__story.COPY}</button></blockquote>`); continue;
      }
      if ((m = l.match(ITEM))) {
        const ordered = /\d/.test(m[2]);
        const items = [];
        while (i < lines.length) {
          const it = lines[i].match(ITEM);
          if (it) {
            if (!it[1].length && /\d/.test(it[2]) !== ordered) break;
            items.push({ deep: it[1].length > 1, txt: renderInline(it[3]) }); i += 1;
          } else if (!lines[i].trim()) {
            // En tom linje mellem punkter afslutter ikke listen.
            if (ITEM.test(lines[i + 1] || '')) { i += 1; continue; }
            break;
          } else if (/^\s{2,}\S/.test(lines[i]) && items.length) {
            items[items.length - 1].txt += /^\s*\x00/.test(lines[i]) ? lines[i].trim() : `<br>${renderInline(lines[i].trim())}`; i += 1;
          } else break;
        }
        const tag = ordered ? 'ol' : 'ul';
        const start = ordered && parseInt(m[2], 10) !== 1 ? ` start="${parseInt(m[2], 10)}"` : '';
        let html = ''; let sub = [];
        const flush = () => { if (sub.length) { html += `<ul>${sub.join('')}</ul>`; sub = []; } };
        items.forEach((x, n) => {
          if (x.deep && n) { sub.push(`<li>${x.txt}</li>`); return; }
          flush();
          html += `${n ? '</li>' : ''}<li>${x.txt}`;
        });
        flush();
        out.push(`<${tag}${start}>${html}</li></${tag}>`);
        continue;
      }
      const p = [];
      do { p.push(renderInline(lines[i])); i += 1; } while (i < lines.length && !special(i));
      // Fund på linjer for sig selv står side om side.
      if (p.every((x) => /^\s*(?:<a class="goods"(?:(?!<\/a>).)*<\/a>\s*)+$/.test(x))) {
        const last = out[out.length - 1];
        if (last?.startsWith('<div class="goods-row">')) out[out.length - 1] = `${last.slice(0, -6)}${p.join('')}</div>`; else out.push(`<div class="goods-row">${p.join('')}</div>`);
      } else out.push(`<p>${p.join('<br>')}</p>`);
    }
    return out.join('');
  }

  const written = new Map(); // samme tekst tegnes mange gange
  function renderMarkdown(text, keep = true) {
    const key = String(text || '');
    if (!keep) return markdownHtml(key); // et halvt svar tegnes kun denne ene gang
    let html = written.get(key);
    if (html === undefined) {
      html = markdownHtml(key);
      if (written.size >= 4000) written.delete(written.keys().next().value);
      written.set(key, html);
    }
    return html;
  }
  renderMarkdown.forget = () => written.clear();
  window.__markdown = renderMarkdown;
  // Har siden intet billede, er kortet bare et link.
  document.addEventListener('error', (e) => { const card = e.target.matches?.('.goods img') && e.target.closest('.goods'); if (card) window.__story.calmly(card, () => card.classList.add('bare')); }, true);
  // Et bredt billede fylder kortet ud. En vare på hvid bund vises hel.
  document.addEventListener('load', (e) => { if (e.target.matches?.('.goods img')) e.target.classList.toggle('wide', e.target.naturalWidth > e.target.naturalHeight * 1.5); }, true);

  function markdownHtml(text) {
    // De tre tegn bruges internt til at holde pladsen for kode og links, så de må aldrig komme udefra.
    const src = String(text || '').replace(/[\x00-\x02]/g, '');
    const blocks = [];
    // En blok går til en linje, der kun er et hegn. Mangler den, fordi svaret blev afbrudt, går blokken til slutningen.
    let safe = src.replace(/^([ \t]*)(`{3,})([^`\n]*)\n([\s\S]*?)(?:^[ \t]*\2`*[ \t]*$|(?![\s\S]))/gm, (_, lead, fence, info, code) => {
      const idx = blocks.length, lang = (info.trim().match(/^[\w-]+/) || [''])[0];
      const html = window.__code.block(info, lead ? code.replace(new RegExp(`^${lead}`, 'gm'), '') : code);
      // Det, der vises som forhåndsvisning under svaret, fylder ikke også som kode.
      const shown = /^mermaid$/i.test(lang) || /^(<\?xml[^>]*>\s*)?<svg[\s>]|^<!doctype html|^<html[\s>]/i.test(code.trim()) || (/^html$/i.test(lang) && code.trim().length > 200);
      blocks.push(shown ? `<details class="media-code"><summary>Vis kode</summary>${html}</details>` : html);
      return `${lead}\x00CODEBLOCK_${idx}\x00`;
    });

    safe = renderBlocks(esc(safe).split('\n'));

    return safe.replace(/\x00CODEBLOCK_(\d+)\x00/g, (_, idx) => blocks[idx]);
  }

  // Chat = almindelig samtale uden adgang til filer og servere. Agent = arbejder i dine projekter.
  let surface = 'agent';
  const providerName = (p, sf = surface) => (sf === 'chat' && p?.chat_name) || p?.name;
  function modelsFor(prov) {
    const usable = surface === 'chat' ? prov.chat_models : prov.agent_models;
    const list = usable ? prov.models.filter((m) => usable.includes(m.id)) : prov.models;
    return list.length ? list : prov.models;
  }
  function showSurface(next) {
    surface = next === 'chat' ? 'chat' : 'agent';
    document.documentElement.classList.toggle('chat-surface', surface === 'chat');
    document.querySelectorAll('#chat-surface button').forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.surface === surface)));
    const inp = $('chat-input');
    if (inp) {
      inp.dataset.agentText = inp.dataset.agentText || inp.placeholder;
      inp.placeholder = surface === 'chat' ? 'Skriv en besked' : (window.__agentPlaceholder || inp.dataset.agentText);
    }
  }

  function providerInfo(pid) {
    return chatState.catalog.providers.find((p) => p.id === pid) || chatState.catalog.providers[0];
  }

  const online = () => chatState.catalog.providers.filter((p) => p.id !== 'auto' && p.connected);
  // Hvem en ny samtale skal bruge: den valgte, når den er logget ind. Er kun én af agenterne logget ind, bliver det den.
  function agentFor(wanted) {
    const id = standIn(wanted, false), on = online(), one = new Set(on.map((p) => familyOf(p.id))).size === 1;
    if (!on.length || on.some((p) => p.id === id)) return id;
    if (one && (id !== 'auto' || !savedPick())) return on[0].id;
    return 'auto';
  }
  window.__agentFor = agentFor;
  // Er kontoen fjernet, svarer en anden konto hos den samme, og ellers den, en ny samtale ville bruge.
  function standIn(id, ask = true) {
    if (!chatState.catalog.providers.find((p) => p.id === id)?.hidden) return id;
    return online().find((p) => familyOf(p.id) === familyOf(id))?.id || (ask ? agentFor('auto') : 'auto');
  }
  window.__standIn = standIn;
  const canAnswer = () => {
    const p = chatState.catalog.providers.find((x) => x.id === $('chat-provider').value);
    return !p || (p.id === 'auto' ? online().length > 0 : p.connected !== false);
  };

  const EFFORT_LABELS = {
    low: 'Lav',
    medium: 'Mellem',
    high: 'Høj',
    xhigh: 'Ekstra',
    max: 'Maks',
    ultra: 'Ultra',
    persistent: 'Vedholdende',
  };

  // Det nye udseende har ordet "Grundighed" ved siden af.
  const effortWord = () => (document.documentElement.classList.contains('shell') ? '' : 'Effort: ');
  function fmtEffortLabel(ef) {
    return EFFORT_LABELS[ef] || ef;
  }

  function normalizeSavedModelAndEffort(prov, rawModel, rawEffort) {
    let model = String(rawModel || '').trim();
    let effort = String(rawEffort || '').trim().toLowerCase();
    // "opus" er den nyeste Opus. Listen har de nyeste øverst.
    if (/^[a-z]+$/.test(model)) model = (prov?.models || []).find((m) => m.id.startsWith(`claude-${model}-`))?.id || model;
    if (model && !(prov?.models || []).some((m) => m.id === model)) {
      const match = model.match(/^(.+)-(low|medium|high|xhigh|max)$/i);
      if (match && (prov?.models || []).some((m) => m.id === match[1])) {
        model = match[1];
        effort = match[2].toLowerCase();
      }
    }
    return { model, effort };
  }

  function syncEffortSelector(prov, modelId, preferredEffort) {
    const eSel = $('chat-effort');
    if (!eSel || !prov) return;
    const modelObj = (prov.models || []).find((m) => m.id === modelId);
    const efforts = Array.isArray(modelObj?.efforts) ? modelObj.efforts : (prov.efforts || []);
    // Ultracode er sit eget valg oven på indsatsen. Valget huskes, mens man er forbi en model, der ikke har det.
    const uSel = $('chat-ultracode');
    uSel.hidden = uSel.disabled = surface === 'chat' || !modelObj?.ultracode;
    const defEffort = (modelObj && Object.prototype.hasOwnProperty.call(modelObj, 'default_effort'))
      ? modelObj.default_effort
      : (prov.default_effort || efforts[0] || '');

    if (!efforts.length) {
      eSel.innerHTML = `<option value="">${effortWord()}Auto</option>`;
      eSel.value = '';
      eSel.disabled = true;
      return;
    }

    eSel.disabled = false;
    eSel.innerHTML = efforts.map((ef) =>
      `<option value="${esc(ef)}">${effortWord()}${esc(fmtEffortLabel(ef))}</option>`
    ).join('');

    const pref = String(preferredEffort || '').toLowerCase();
    if (pref && efforts.includes(pref)) {
      eSel.value = pref;
    } else if (['max', 'ultra', 'persistent', 'xhigh'].includes(pref)) {
      eSel.value = ['xhigh', 'high', 'medium', 'low'].find((x) => efforts.includes(x)) || defEffort || efforts[0];
    } else if (pref === 'high') {
      eSel.value = ['high', 'xhigh', 'medium', 'low'].find((x) => efforts.includes(x)) || defEffort || efforts[0];
    } else if (pref === 'low') {
      eSel.value = ['low', 'medium', 'high'].find((x) => efforts.includes(x)) || defEffort || efforts[0];
    } else {
      eSel.value = (defEffort && efforts.includes(defEffort)) ? defEffort : efforts[0];
    }
  }

  // Ultracode: tom er slået fra, ellers hvor mange agenter Claude må sætte i gang. Samtaler fra før, man kunne vælge, har bare et ja.
  chatState.ultraSizes = [['small', 'Få', 'Under 5'], ['medium', 'Normal', 'Under 10'], ['large', 'Mange', 'Under 50'], ['unrestricted', 'Så mange der er brug for', 'Ingen grænse']];
  const ultraOf = (v) => (!v ? '' : chatState.ultraSizes.some(([id]) => id === v) ? v : 'large');
  // Sættes før de andre valg, så knappen under feltet tegnes med det rigtige.
  const showUltracode = (v) => { $('chat-ultracode').value = ultraOf(v); };
  const wantsUltracode = () => $('chat-ultracode').value;
  // Det, man valgte sidst. En ny samtale begynder med det, også på ens andre enheder.
  const ULTRA_KEY = 'aihub_ultracode';
  try { chatState.lastUltracode = ultraOf(localStorage.getItem(ULTRA_KEY)); } catch { chatState.lastUltracode = ''; }
  function keepUltracode(v) {
    chatState.lastUltracode = v;
    try { localStorage.setItem(ULTRA_KEY, v); } catch {}
  }
  window.__takeUltracode = (v) => { // fra hubben (husk.js)
    v = ultraOf(v);
    if (stillMine('', v, v)) return;
    if (v === chatState.lastUltracode) return;
    keepUltracode(v);
    if (!atHome) return;
    showUltracode(v);
    populateModelSelectors($('chat-provider').value, $('chat-model').value, $('chat-effort').value);
  };
  // Er valget ikke gemt på samtalen endnu, følger det med beskeden, så den altid bruger det, skærmen viser.
  // Det huskes også, når siden hentes igen, og prøves igen, når hubben svarer. Nøglen er samtalen, og tom er valget til nye samtaler.
  const UNSAVED_KEY = 'aihub_ultracode_usendt', ultraSaving = new Set();
  let unsavedUltra = {};
  try { unsavedUltra = JSON.parse(localStorage.getItem(UNSAVED_KEY)) || {}; } catch {}
  const storeUnsaved = () => { try { localStorage.setItem(UNSAVED_KEY, JSON.stringify(unsavedUltra)); } catch {} };
  // was er det, hubben havde, da der blev valgt. Har den noget andet nu, er der valgt på en anden enhed imens, og det nyeste gælder.
  function stillMine(key, value, stamp) {
    const mine = unsavedUltra[key];
    if (!mine) return false;
    if (ultraSaving.has(key)) return true;
    if (value === mine.v || stamp !== mine.was) { delete unsavedUltra[key]; storeUnsaved(); return false; }
    saveUltra(key);
    return true;
  }
  function withUnsaved(chat) {
    if (stillMine(chat.id, ultraOf(chat.ultracode), chat.ultracode_at || 0)) chat.ultracode = unsavedUltra[chat.id].v;
    return chat;
  }
  async function saveUltra(key) {
    if (ultraSaving.has(key) || !unsavedUltra[key]) return;
    ultraSaving.add(key);
    const { v } = unsavedUltra[key];
    let again = false;
    try {
      const put = (path, method, body) => api(path, { method, body: JSON.stringify(body), signal: AbortSignal.timeout(10000) });
      const was = key ? (await put(`/api/chats/${key}`, 'PATCH', { ultracode: v })).chat.ultracode_at : (await put('/api/prefs/ultracode', 'PUT', { value: v }), v);
      if (key && chatState.activeChat?.id === key) chatState.activeChat.ultracode_at = was;
      again = unsavedUltra[key]?.v !== v; // valgt om imens
      if (again) unsavedUltra[key].was = was; else delete unsavedUltra[key];
    } catch (err) {
      if (err.status === 400 || err.status === 404) delete unsavedUltra[key]; // samtalen er væk
      else if (key) chatState.sigs[key] = ''; // så hentes samtalen helt næste gang, og withUnsaved prøver igen
    }
    ultraSaving.delete(key);
    storeUnsaved();
    if (again) saveUltra(key);
  }
  function chooseUltra(key, v, was) {
    unsavedUltra[key] = { v, was: unsavedUltra[key]?.was ?? was };
    storeUnsaved();
    saveUltra(key);
  }

  // Valg sendes ét ad gangen. Sendt samtidig kunne et ældre valg nå frem sidst og vinde over det nye.
  const picking = {};
  function savePick(cid, body) {
    chatState.sendCount[cid] = (chatState.sendCount[cid] || 0) + 1; // et svar fra poll, der allerede er på vej, har det gamle valg med
    const now = picking[cid];
    if (now) { Object.assign(now.next ||= {}, body); return now.done; }
    const mine = picking[cid] = { next: { ...body } };
    mine.done = (async () => {
      try {
        while (mine.next) {
          const send = mine.next;
          mine.next = null;
          await api(`/api/chats/${cid}`, { method: 'PATCH', body: JSON.stringify(send), signal: AbortSignal.timeout(10000) }).catch((err) => { if (!mine.next) throw err; });
        }
      } finally { delete picking[cid]; }
    })();
    return mine.done;
  }

  function populateModelSelectors(selectedProvider, selectedModel, selectedEffort) {
    const pSel = $('chat-provider');
    const mSel = $('chat-model');
    if (!pSel || !mSel || !chatState.catalog.providers.length) return;

    pSel.innerHTML = chatState.catalog.providers.filter((p) => !p.hidden).map((p) =>
      `<option value="${esc(p.id)}">${esc(providerName(p))}</option>`
    ).join('');
    const prov = providerInfo(standIn(selectedProvider || pSel.value));
    pSel.value = prov.id;

    const norm = normalizeSavedModelAndEffort(prov, selectedModel, selectedEffort);

    const models = modelsFor(prov);
    mSel.innerHTML = models.map((m) =>
      `<option value="${esc(m.id)}">${esc(m.label)}</option>`
    ).join('');
    if (norm.model && models.some((m) => m.id === norm.model)) {
      mSel.value = norm.model;
    } else {
      mSel.value = models.some((m) => m.id === prov.default_model) ? prov.default_model : (models[0]?.id || '');
    }

    syncEffortSelector(prov, mSel.value, norm.effort);
    window.__agenter?.mark();
  }

  function populateChatProjects(selectedCwd) {
    const projSel = $('chat-cwd');
    const source = $('ql-project');
    if (!projSel) return;
    if (source && source.innerHTML) {
      projSel.innerHTML = source.innerHTML;
    }
    if (selectedCwd) {
      if (![...projSel.options].some((o) => o.value === selectedCwd)) {
        const opt = document.createElement('option');
        opt.value = selectedCwd;
        opt.textContent = selectedCwd;
        projSel.prepend(opt);
      }
      projSel.value = selectedCwd;
    }
  }

  async function loadCatalog(refresh = false) {
    chatState.catalog = await api(`/api/chat/models?refresh=${refresh ? 'true' : 'false'}`);
    const picked = chatState.activeChat || (catalogShown
      ? { provider: $('chat-provider')?.value, model: $('chat-model')?.value, effort: $('chat-effort')?.value } : {});
    catalogShown = true;
    populateModelSelectors(chatState.activeChat?.messages?.length ? picked.provider : agentFor(picked.provider || 'auto'), picked.model, picked.effort);
    renderProviderPills();
    renderChatThreads(); // filteret kan være sat tilbage til Alle
    window.dispatchEvent(new CustomEvent('aihub-catalog'));
    // Serveren er ved at hente nye lister. Tag dem med, når de er klar.
    if (chatState.catalog.refreshing && !refresh) {
      clearTimeout(catalogTimer);
      catalogTimer = setTimeout(() => loadCatalog().catch(() => {}), 5000);
    }
  }
  let catalogShown = false;
  let catalogTimer = null;
  window.__loadCatalog = loadCatalog;

  // Hvis samtaler listen viser. Kun dem, der er logget ind på, eller som der ligger samtaler fra.
  const FAMILIES = [['claude', 'Claude'], ['codex', 'ChatGPT'], ['agy', 'Gemini'], ['grok', 'Grok'], ['ollama', 'Ollama']];
  const familyOf = (pid) => FAMILIES.find(([f]) => (pid || '').startsWith(f))?.[0] || '';
  function renderProviderPills() {
    const el = $('chat-prov-pills');
    if (!el) return;
    const here = new Set([
      ...chatState.catalog.providers.filter((p) => p.connected).map((p) => familyOf(p.id)),
      ...chatState.chats.map((c) => familyOf(c.by)),
    ]);
    const shown = FAMILIES.filter(([f]) => here.has(f));
    if (catalogShown && !here.has(chatState.filterProvider)) chatState.filterProvider = 'all';
    el.classList.toggle('hidden', shown.length < 2);
    const html = [['all', 'Alle'], ...shown].map(([f, name]) =>
      `<button type="button" class="prov-pill ${f === chatState.filterProvider ? 'active' : ''}" data-prov="${f}" aria-pressed="${f === chatState.filterProvider}">${name}</button>`).join('');
    if (el.innerHTML !== html) el.innerHTML = html;
  }

  // Hubben ved, hvad der er nyt, så en samtale, der er læst på telefonen, også er læst her.
  function takeNews(chats) {
    chatState.unreadChatIds.clear();
    for (const c of chats) if (c.unread && c.id !== chatState.activeChatId) chatState.unreadChatIds.add(c.id);
  }
  // Hvor mange agenter der arbejder. Gæster får det ikke at vide.
  const tellWorking = (n, here, watchN) => { window.__working = n; window.__atWork = here || {}; window.__watchCount = typeof watchN === 'number' ? watchN : 0; window.__agenter?.count(n, watchN); window.__agenter?.mark(); window.__since?.setWatch?.(watchN); };
  async function loadChats() {
    const data = await api('/api/chats');
    tellWorking(data.working, data.at_work, data.watch);
    chatState.chats = data.chats || [];
    takeNews(chatState.chats);
    chatState.listSig = data.sig;
    window.__husk?.list(data);
    const badge = $('nav-chat-count');
    if (badge) badge.textContent = chatState.chats.length;
    renderProviderPills();
    renderChatThreads();
  }

  async function loadChatProjects() {
    const data = await api('/api/chat-projects').catch((e) => { chatState.projectsError = e.status === 503 ? e.message : ''; throw e; });
    chatState.projectsError = '';
    chatState.chatProjects = data.projects || [];
    const sel = $('chat-project-sel');
    if (sel) {
      const picked = chatState.activeChat ? chatState.activeChat.project_id || '' : sel.value; // forsidens valg bliver stående
      sel.innerHTML = '<option value="">Uden projekt</option>' + chatState.chatProjects.map((p) =>
        `<option value="${esc(p.id)}">${esc(window.__raa(p.name))}</option>`
      ).join('');
      sel.value = chatState.chatProjects.some((p) => p.id === picked) ? picked : '';
    }
    renderChatThreads();
  }

  function shortProvTag(provId) {
    const p = chatState.catalog.providers.find((x) => x.id === provId), base = { claude: 'Claude', codex: 'GPT', agy: 'Agy', grok: 'Grok' }[familyOf(provId)];
    if (base) return { label: p?.number > 1 ? `${base} ${p.number}` : base, color: provId === 'agy' ? '#6a9bcc' : p?.color || { claude: '#d97757', codex: '#10a37f', agy: '#6a9bcc', grok: '#f59e0b' }[familyOf(provId)] };
    if (provId === 'ollama') return { label: 'Ollama', color: '#a19e94' };
    return { label: provId || 'AI', color: '#a19e94' };
  }

  function renderThreadItem(c) {
    const p = providerInfo(c.by);
    const tag = shortProvTag(c.by);
    if (c.surface === 'chat') tag.label = `${tag.label.replace('Agy', 'Gemini')} · chat`;
    const isUnread = chatState.unreadChatIds.has(c.id) && c.id !== chatState.activeChatId;
    const isRun = !!c.running || isChatBusy(c.id) || c.behind > 0;
    const qLen = queueLength(c);
    const draft = c.id !== chatState.activeChatId && window.__husk?.draftOf(c);
    const badgeDot = isRun
      ? `<span class="running-dot" title="${c.ask ? 'Venter på dit svar' : 'Arbejder på svar...'}"></span>`
      : (isUnread ? '<span class="unread-dot" title="Nyt svar klar!"></span>' : '');
    return `
      <div class="chat-thread-item ${c.id === chatState.activeChatId ? 'active' : ''}"
           draggable="true" data-tap="chat" data-id="${esc(c.id)}">
        <div style="min-width:0;flex:1;">
          <div class="chat-thread-title" style="display:flex;align-items:center;gap:6px;">
            <span style="color:${esc(p?.color || tag.color)}">●</span>
            <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${esc(c.title)}</span>
          </div>
          <div class="chat-thread-meta">
            <span class="thread-prov-tag" style="border-left:2px solid ${esc(tag.color)};">${esc(tag.label)}</span>
            ${draft ? `<span class="thread-draft">Kladde: ${esc(draft)}</span>` : `${c.message_count} besk.`}${qLen ? ` · <strong style="color:var(--warn-text);">📥 ${qLen} i kø</strong>` : ''}${isUnread ? ' · <strong style="color:var(--link);">Nyt svar</strong>' : ''}
          </div>
        </div>
        ${badgeDot}
        <button class="chat-thread-del" data-tap="chat-delete" data-id="${esc(c.id)}" title="Slet">✕</button>
      </div>
    `;
  }

  function matchesThreadFilter(c) {
    if (window.__pages?.leaving(c.id)) return false; // er ved at blive slettet og kan fortrydes
    const fp = chatState.filterProvider || 'all';
    if (fp !== 'all' && familyOf(c.by) !== fp) return false;
    const q = (chatState.filterQuery || '').trim().toLowerCase();
    if (q) {
      const hay = `${c.title || ''} ${c.model || ''} ${c.by || ''} ${c.cwd || ''}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  }

  const hexColor = (c) => (/^#[0-9a-f]{3,8}$/i.test(c || '') ? c : '#a19e94');

  function renderChatThreads() {
    const el = $('chat-thread-list');
    if (!el) return;
    const filtered = chatState.chats.filter(matchesThreadFilter);
    if (chatState.filterQuery?.trim() && window.__threadSearch?.(el, filtered, chatState.filterProvider)) return;
    if (window.__threadList) { window.__threadList(el, filtered); return; } // det nye udseende tegner selv listen
    const groups = [
      ...chatState.chatProjects.map((p) => ({
        id: p.id, name: p.name, icon: p.icon || '📁', color: p.color || '#a19e94', cwd: p.cwd || '',
      })),
      { id: '', name: 'Uden projekt', icon: '📥', color: '#a19e94', cwd: '' },
    ];

    const known = new Set(groups.map((g) => g.id));
    el.innerHTML = groups.map((g) => {
      const items = filtered.filter((c) => (known.has(c.project_id || '') ? c.project_id || '' : '') === g.id);
      // Skjul tom "Uden projekt"-gruppe hvis alt er pænt kategoriseret
      if (g.id === '' && items.length === 0) return '';
      if ((chatState.filterQuery || chatState.filterProvider !== 'all') && items.length === 0) return '';
      const isCol = chatState.collapsedProjects.has(g.id) && !chatState.filterQuery;
      const isExpandedMore = chatState.expandedMoreProjects.has(g.id) || Boolean(chatState.filterQuery);
      const DEFAULT_LIMIT = 5;
      const visibleItems = isExpandedMore ? items : items.slice(0, DEFAULT_LIMIT);
      const hiddenCount = Math.max(0, items.length - visibleItems.length);
      const moreBtn = (!chatState.filterQuery && items.length > DEFAULT_LIMIT)
        ? (isExpandedMore
          ? `<button type="button" class="proj-more-btn" data-tap="proj-fewer" data-id="${esc(g.id)}">▴ Vis færre</button>`
          : `<button type="button" class="proj-more-btn" data-tap="proj-more" data-id="${esc(g.id)}">▾ Vis flere (${hiddenCount} mere)</button>`)
        : '';
      return `
        <div class="proj-group ${isCol ? 'collapsed' : ''}" data-proj="${esc(g.id)}" style="--proj-color:${hexColor(g.color)};">
          <div class="proj-group-head" data-tap="proj" data-id="${esc(g.id)}" ${g.id ? 'draggable="true"' : ''}>
            ${g.id ? '<span class="proj-drag-grip" title="Træk for at ændre rækkefølge">⋮⋮</span>' : ''}
            <span class="proj-arrow">${isCol ? '▸' : '▾'}</span>
            <span class="proj-icon">${esc(g.icon)}</span>
            <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${esc(g.name)}</span>
            <span class="proj-group-count">${items.length}</span>
            ${g.id ? `<button class="proj-group-add" data-tap="proj-add" data-id="${esc(g.id)}" title="Ny opgave i ${esc(g.name)}">+</button>` : ''}
          </div>
          <div class="proj-group-items">
            ${visibleItems.map(renderThreadItem).join('') || '<div class="muted" style="font-size:11px;padding:4px 8px;">Træk samtaler herind</div>'}
            ${moreBtn}
          </div>
        </div>
      `;
    }).join('') || '<div class="muted" style="padding:12px;font-size:12px;">Ingen samtaler matcher filteret.</div>';
  }

  window.__toggleProjGroup = (pid) => {
    if (chatState.collapsedProjects.has(pid)) chatState.collapsedProjects.delete(pid);
    else chatState.collapsedProjects.add(pid);
    renderChatThreads();
  };

  window.__expandProjMore = (pid) => {
    chatState.expandedMoreProjects.add(pid);
    if (chatState.expandTimers[pid]) clearTimeout(chatState.expandTimers[pid]);
    chatState.expandTimers[pid] = setTimeout(() => {
      chatState.expandedMoreProjects.delete(pid);
      delete chatState.expandTimers[pid];
      renderChatThreads();
    }, 60000);
    renderChatThreads();
  };

  window.__collapseProjMore = (pid) => {
    chatState.expandedMoreProjects.delete(pid);
    if (chatState.expandTimers[pid]) {
      clearTimeout(chatState.expandTimers[pid]);
      delete chatState.expandTimers[pid];
    }
    renderChatThreads();
  };

  window.__dragChat = (ev, cid) => {
    chatState.draggingProjId = null;
    ev.dataTransfer.setData('text/plain', `chat:${cid}`);
  };

  window.__dragProj = (ev, pid) => {
    chatState.draggingProjId = pid;
    ev.dataTransfer.effectAllowed = 'move';
    ev.dataTransfer.setData('text/plain', `proj:${pid}`);
  };

  window.__dragProjEnd = () => {
    chatState.draggingProjId = null;
    document.querySelectorAll('.proj-drop-before, .drag-over').forEach((el) => el.classList.remove('proj-drop-before', 'drag-over'));
  };

  window.__projDragOver = (ev, targetPid, headEl) => {
    ev.preventDefault();
    if (chatState.draggingProjId) {
      if (targetPid && chatState.draggingProjId !== targetPid) {
        headEl?.classList.add('proj-drop-before');
      }
    } else {
      headEl?.classList.add('drag-over');
    }
  };

  window.__dropOnProjHead = async (ev, targetProjId, headEl) => {
    ev.preventDefault();
    headEl?.classList.remove('drag-over', 'proj-drop-before');
    const raw = ev.dataTransfer.getData('text/plain') || '';

    // 1. Flyt projekters rækkefølge
    if (raw.startsWith('proj:') || chatState.draggingProjId) {
      const srcPid = raw.startsWith('proj:') ? raw.slice(5) : chatState.draggingProjId;
      chatState.draggingProjId = null;
      if (!srcPid || !targetProjId || srcPid === targetProjId) return;
      const list = [...chatState.chatProjects];
      const fromIdx = list.findIndex((p) => p.id === srcPid);
      const toIdx = list.findIndex((p) => p.id === targetProjId);
      if (fromIdx < 0 || toIdx < 0) return;
      const [moved] = list.splice(fromIdx, 1);
      list.splice(toIdx, 0, moved);
      chatState.chatProjects = list;
      renderChatThreads();
      const order = list.map((p) => p.id);
      await api('/api/chat-projects/reorder', {
        method: 'PUT',
        body: JSON.stringify({ order }),
      }).catch(() => {});
      await loadChatProjects();
      return;
    }

    // 2. Flyt samtale ind i projekt
    const cid = raw.startsWith('chat:') ? raw.slice(5) : raw;
    if (!cid) return;
    await api(`/api/chats/${cid}`, { method: 'PATCH', body: JSON.stringify({ project_id: targetProjId }) });
    if (chatState.activeChatId === cid && chatState.activeChat) {
      chatState.activeChat.project_id = targetProjId;
      if ($('chat-project-sel')) $('chat-project-sel').value = targetProjId;
    }
    await loadChats();
  };

  window.__newChatInProj = async (projId) => {
    const p = chatState.chatProjects.find((x) => x.id === projId);
    const provider = $('chat-provider')?.value || 'claude-primary';
    const model = $('chat-model')?.value || '';
    const effort = $('chat-effort')?.value || 'medium';
    const mode = $('chat-mode')?.value || 'auto';
    const cwd = p?.cwd || $('chat-cwd')?.value || '/home/aihub/projects';
    const id = await reuseOrCreateChat({ provider, model, effort, mode, cwd, project_id: projId, surface, ultracode: chatState.lastUltracode });
    await loadChats();
    await window.__openChat(id);
    $('chat-input')?.focus();
  };

  window.__chatState = chatState;
  window.__getActiveChatId = () => chatState.activeChatId;
  // Til husk.js: hvilken kladde står i feltet lige nu (tom streng: det vides ikke endnu).
  window.__draftKey = () => chatState.activeChatId || (atHome ? HOME : '');
  window.__setAttachments = (list) => { chatState.attachments = [...list]; renderAttachments(); };
  window.__renderThreads = () => renderChatThreads();

  // Filen hører til den samtale, den er sendt til, også når man har åbnet en anden imens.
  window.__pushChatAttachment = (att, cid) => {
    if (cid === chatState.activeChatId) {
      chatState.attachments.push(att);
      renderAttachments();
      return;
    }
    (chatState.attachmentsByChat[cid] ||= []).push(att);
    window.__husk?.set(cid, chatState.draftsByChat[cid] || '', chatState.attachmentsByChat[cid]);
  };

  // Den samtale, der er ved at blive hentet. Det sidste klik gælder, også når et ældre svar kommer sent.
  // auto: siden åbner den selv (ved start eller efter et svar), og så må den ikke afbryde et klik.
  let opening = null;
  window.__openChat = (cid, auto = false) => {
    if (auto && opening && opening.cid !== cid) return opening.done;
    const mine = { cid };
    opening = mine;
    mine.done = openChat(cid, () => opening === mine, auto).finally(() => { if (opening === mine) opening = null; });
    return mine.done;
  };

  // De sidst åbnede samtaler huskes. Skifter man tilbage til en, vises den med det samme, mens hubben spørges, om den er ændret.
  // Er den ikke det, sendes den ikke igen (have=), så en lang samtale ikke hentes og læses forfra hver gang.
  const kept = new Map();
  const KEEP = 6;
  function keep(cid, chat, sig, asks) {
    if (!chat || !sig) return;
    kept.delete(cid);
    kept.set(cid, { chat, sig, asks });
    while (kept.size > KEEP) kept.delete(kept.keys().next().value);
  }
  window.__forgetChat = (cid) => kept.delete(cid);
  // Samtalen hentes let: udskrifterne i ældre svars sammenfoldede trin venter, til man folder ud eller søger (window.__full).
  const whole = new Set(); // samtaler, hvor man har bedt om det hele
  const chatUrl = (cid, ...more) => {
    const query = [whole.has(cid) ? '' : 'light=1', ...more].filter(Boolean).join('&');
    return `/api/chats/${cid}${query ? `?${query}` : ''}`;
  };
  const filling = new Map();
  window.__full = () => {
    const cid = chatState.activeChatId;
    if (!chatState.activeChat?.messages?.some((m) => m.light)) return Promise.resolve(false);
    if (filling.has(cid)) return filling.get(cid);
    const done = api(`/api/chats/${cid}`, { signal: AbortSignal.timeout(20000) }).then((data) => {
      whole.add(cid);
      if (chatState.activeChatId !== cid) { kept.delete(cid); return false; }
      // Kun de lette svar fyldes op. Resten af det, der vises, røres ikke.
      const full = new Map(data.chat.messages.map((m, i) => [m.id || i, m]));
      chatState.activeChat.messages.forEach((m, i) => {
        const all = m.light && full.get(m.id || i);
        if (all) { delete m.light; Object.assign(m, all); }
      });
      renderMessages();
      return true;
    }).finally(() => filling.delete(cid));
    filling.set(cid, done);
    return done;
  };
  // Kun en samtale, der ligger stille, og som listen ikke siger er ændret siden, vises før hubben har svaret.
  function readyNow(cid) {
    const k = kept.get(cid);
    if (!k || k.sig !== chatState.sigs[cid] || cid === chatState.activeChatId) return null;
    const row = chatState.chats.find((c) => c.id === cid);
    if (!row || row.running || isChatBusy(cid) || chatState.activeRuns[cid] || (row.updated_at || 0) > (k.chat.updated_at || 0)) return null;
    return k;
  }
  window.__chatReady = (cid) => Boolean(readyNow(cid));

  async function openChat(cid, isLatest, auto) {
    chatState.unreadChatIds.delete(cid);
    if (cid !== chatState.activeChatId) whole.delete(cid); // næste gang man skifter til den, hentes den let igen
    const early = readyNow(cid);
    if (early) showChat(cid, { chat: early.chat, sig: early.sig, active_run: null, asks: early.asks, tip: window.__kortned?.tip(cid) }, auto);
    const have = kept.get(cid)?.sig === chatState.sigs[cid] ? chatState.sigs[cid] || '' : '';
    let data;
    try {
      // Uden en frist bliver den forrige samtale stående uden et ord, hvis svaret aldrig kommer.
      data = await api(chatUrl(cid, have && `have=${encodeURIComponent(have)}`), { signal: AbortSignal.timeout(30000) });
    } catch (err) {
      if (early) return; // den står der allerede, og poll prøver selv igen (og ser, hvis den er slettet)
      throw err;
    }
    if (!isLatest()) return;
    if (!data.chat) {
      const k = kept.get(cid);
      // Sjældent: det huskede er glemt imens. Så hentes den helt.
      data = k?.sig === data.sig ? { ...data, chat: k.chat } : await api(chatUrl(cid), { signal: AbortSignal.timeout(30000) });
      if (!isLatest()) return;
    }
    keep(cid, data.chat, data.sig, data.asks);
    if (early && chatState.activeChatId === cid) {
      // Allerede vist. Kun noget nyt tegnes, og et valg, man nåede at gøre imens, bliver stående.
      if (data.chat === early.chat && !data.active_run && JSON.stringify(data.asks || null) === JSON.stringify(early.asks || null)) {
        if (window.__kortned?.set(cid, data.tip)) renderMessages();
        return;
      }
      showChat(cid, data, true);
      return;
    }
    showChat(cid, data, auto);
  }

  function showChat(cid, data, auto) {
    leaveRun(cid);
    chatState.sigs[cid] = data.sig;
    const prevCid = chatState.activeChatId;
    // Fra forsiden til en ny, tom samtale følger teksten med. Ellers bliver den på forsiden.
    const own = chatState.draftsByChat[cid];
    const from = prevCid || (atHome && (data.chat.messages?.length || data.chat.queue?.length || own) ? HOME : '');
    if (from === HOME) keepHomePick();
    if (atHome && !from) window.__husk?.set(HOME, '');
    atHome = false;
    if (from !== cid) stowDraft(from);
    chatState.activeChatId = cid;
    try { localStorage.setItem('aihub_active_chat_id', cid); } catch {}
    chatState.activeChat = data.chat;
    chatState.lastMsgCountByChat[cid] = (data.chat.messages || []).length;
    if (data.active_run) {
      if (!chatState.activeRuns[cid] || !chatState.streamingChats.has(cid)) {
        if (following?.cid !== cid) chatState.activeRuns[cid] = runFrom(data.active_run);
      }
    } else if (!chatState.streamingChats.has(cid)) {
      delete chatState.activeRuns[cid];
    }
    if (prevCid !== cid) {
      window.__raad?.move(cid, !from);
      const inp = $('chat-input');
      // Det, man nåede at skrive, før den første samtale var åbnet, bliver stående.
      if (inp) inp.value = own || (from ? '' : inp.value);
      if (from || chatState.attachmentsByChat[cid]) chatState.attachments = [...(chatState.attachmentsByChat[cid] || [])];
      renderAttachments();
      hideSlashMenu();
    }
    // Er samtalen allerede åben, kan man have valgt en anden model til den næste besked. Det valg bliver stående.
    if (prevCid !== cid || !auto) {
      showSurface(data.chat.surface);
      window.__kind?.follow(surface); // skifteren øverst viser den åbne samtales slags
      showUltracode(withUnsaved(data.chat).ultracode);
      populateModelSelectors(data.chat.provider, data.chat.model, data.chat.effort);
      populateChatProjects(data.chat.cwd);
      if ($('chat-mode')) $('chat-mode').value = data.chat.mode || 'auto';
      if ($('chat-project-sel')) $('chat-project-sel').value = data.chat.project_id || '';
    }
    renderChatThreads();
    window.__spoerg?.set(cid, data.asks);
    window.__kortned?.set(cid, data.tip);
    renderMessages();
    window.__tellSeen?.();
    if (prevCid !== cid) window.__story.toEnd();
    syncComposerControls();
    if (data.active_run && !data.active_run.external) followRun(cid);
    $('chat-sidebar')?.classList.remove('open');
  }

  // Forsiden: ingen samtale er valgt, og der oprettes først en, når man sender. Teksten på forsiden huskes under HOME.
  const HOME = 'forside';
  let atHome = false;
  function stowDraft(key) {
    if (!key) return;
    chatState.draftsByChat[key] = $('chat-input')?.value || '';
    chatState.attachmentsByChat[key] = [...chatState.attachments];
  }
  // Forsiden husker sin egen agent og model, så et kig i en gammel samtale ikke ændrer dem.
  function keepHomePick() {
    const pick = { surface, provider: $('chat-provider').value, model: $('chat-model').value, effort: $('chat-effort').value, mode: $('chat-mode').value };
    try { localStorage.setItem('aihub_home_pick', JSON.stringify(pick)); } catch {}
  }
  function savedPick() {
    try { return JSON.parse(localStorage.getItem('aihub_home_pick')); } catch { return null; }
  }
  // På telefonen hører feltet til fanen Chat, så det starter en samtale. Opgaver startes under Code. Har man selv valgt andet, gælder det.
  // Er skifteren øverst i brug, hører Code til på sin egen side, også når man lige har set en opgave.
  const homeSurface = () => { if (window.__kind?.now()) return 'chat'; try { return localStorage.getItem('aihub_home_surface') || 'chat'; } catch { return 'chat'; } };
  window.__homeSurface = homeSurface;
  function useHomePick() {
    const pick = savedPick() || chatState.chats[0];
    showUltracode(chatState.lastUltracode);
    if (onPhone()) showSurface(homeSurface());
    if (!pick || !chatState.catalog.providers.length) return;
    if (!onPhone()) showSurface(window.__kind?.now() || pick.surface);
    populateModelSelectors(agentFor(pick.provider), pick.model, pick.effort);
    $('chat-mode').value = pick.mode || 'auto';
  }
  window.__closeChat = () => {
    opening = null;
    if (atHome) return;
    stowDraft(chatState.activeChatId);
    leaveRun('');
    atHome = true;
    chatState.activeChatId = null;
    chatState.activeChat = null;
    try { localStorage.removeItem('aihub_active_chat_id'); } catch {}
    window.__raad?.move('');
    $('chat-input').value = chatState.draftsByChat[HOME] || '';
    chatState.attachments = chatState.attachmentsByChat[HOME] || [];
    delete chatState.draftsByChat[HOME];
    delete chatState.attachmentsByChat[HOME];
    $('chat-project-sel').value = '';
    populateChatProjects();
    useHomePick();
    hideSlashMenu();
    renderAttachments();
    renderChatThreads();
    renderMessages();
    renderQueue();
    syncComposerControls();
  };

  // Telefonen åbner på forsiden, medmindre samtalen er brugt for nylig, der svares i den, eller der er kommet nyt i den.
  const onPhone = () => document.documentElement.classList.contains('shell') && matchMedia('(max-width:820px)').matches;
  const usedAt = () => { try { return Number(localStorage.getItem('aihub_used_at')) || 0; } catch { return 0; } };
  function inUse(c) {
    const changed = (c?.updated_at || 0) * 1000;
    return Boolean(c && (c.running || isChatBusy(c.id) || Math.max(changed, usedAt()) > Date.now() - 600000 || (usedAt() && changed > usedAt())));
  }
  document.addEventListener('visibilitychange', async () => {
    const cid = chatState.activeChatId;
    if (!cid) return;
    if (document.hidden) { try { localStorage.setItem('aihub_used_at', Date.now()); } catch {} return; }
    if (!onPhone() || Date.now() - usedAt() < 600000 || !$('view-chat').classList.contains('active')) return;
    await loadChats().catch(() => {});
    if (chatState.activeChatId === cid && !$('chat-input').value && !chatState.attachments.length && !inUse(chatState.chats.find((c) => c.id === cid))) window.__closeChat();
  });

  window.__deleteChat = async (cid) => {
    await api(`/api/chats/${cid}`, { method: 'DELETE' });
    for (const q of chatState.queuesByChat[cid] || []) rejected(q.item, true);
    delete chatState.draftsByChat[cid];
    delete chatState.attachmentsByChat[cid];
    window.__husk?.forget(cid);
    delete chatState.activeRuns[cid];
    chatState.streamingChats.delete(cid);
    chatState.abortByChat[cid]?.abort();
    delete chatState.abortByChat[cid];
    if (chatState.activeChatId === cid) {
      chatState.activeChatId = null;
      chatState.activeChat = null;
      atHome = true; // forsiden igen, med dens egen kladde
      window.__raad?.move('');
      chatState.attachments = chatState.attachmentsByChat[HOME] || [];
      $('chat-input').value = chatState.draftsByChat[HOME] || '';
      renderAttachments();
      renderMessages();
      renderQueue();
      syncComposerControls();
    }
    await loadChats();
  };

  // Fjerner samtalen fra listerne med det samme, før hubben har svaret.
  window.__dropChat = (cid) => {
    chatState.chats = chatState.chats.filter((c) => c.id !== cid);
    chatState.listSig = '';
    renderChatThreads();
  };
  window.__reloadChats = loadChats;
  window.__reloadProjects = () => loadChatProjects().then(() => renderChatThreads()).catch(() => {});

  // Den åbne samtale er slettet fra en anden enhed. Er den helt væk, følger det, man var ved at skrive, med til forsiden.
  function goneElsewhere(cid, forGood) {
    const input = $('chat-input'), text = input.value;
    window.__closeChat();
    window.__dropChat(cid);
    if (forGood) {
      delete chatState.draftsByChat[cid];
      delete chatState.attachmentsByChat[cid];
      window.__husk?.forget(cid);
      if (text.trim()) { input.value = [input.value, text].filter((t) => t.trim()).join('\n\n'); input.dispatchEvent(new Event('input', { bubbles: true })); }
    }
    window.__ui.toast('Samtalen er slettet');
  }

  // Genbrug projektets tomme samtale i stedet for at lave en ny tom for hvert tryk.
  async function reuseOrCreateChat(opts, noDraft) {
    const hasDraft = (id) => chatState.draftsByChat[id]?.trim() || chatState.attachmentsByChat[id]?.length;
    const empty = chatState.chats.find((c) => !(noDraft && hasDraft(c.id)) && !c.message_count && !c.running && !isChatBusy(c.id)
      && !queueLength(c) && (c.title || 'Ny opgave') === 'Ny opgave' && (c.project_id || '') === (opts.project_id || ''));
    if (empty) {
      await api(`/api/chats/${empty.id}`, { method: 'PATCH', body: JSON.stringify(opts) });
      return empty.id;
    }
    const data = await api('/api/chats', { method: 'POST', body: JSON.stringify(opts) });
    return data.chat.id;
  }

  async function createNewChat() {
    const provider = $('chat-provider')?.value || 'claude-primary';
    const model = $('chat-model')?.value || '';
    const effort = $('chat-effort')?.value || 'medium';
    const mode = $('chat-mode')?.value || 'auto';
    const project_id = $('chat-project-sel')?.value || '';
    const cwd = $('chat-cwd')?.value || '/home/aihub/projects';
    // En besked fra forsiden må ikke havne oven i en kladde, der ligger i en tom samtale.
    const id = await reuseOrCreateChat({ provider, model, effort, mode, project_id, cwd, surface, ultracode: atHome ? wantsUltracode() : chatState.lastUltracode }, atHome);
    await loadChats();
    await window.__openChat(id);
    $('chat-input')?.focus();
    return id;
  }

  function renderMessages(target) {
    const box = $('chat-messages');
    if (!box) return;
    // Ruller man i samtalen, tegnes den først om, når den ligger stille. En anden samtale vises med det samme.
    if (!target && box.__chat === chatState.activeChatId && window.__story.later('all', () => renderMessages())) return;
    box.__chat = chatState.activeChatId;
    const activeRun = chatState.activeChatId ? chatState.activeRuns[chatState.activeChatId] : null;
    const waiting = getChatQueue(chatState.activeChatId);
    if ((!chatState.activeChat || !chatState.activeChat.messages.length) && !activeRun && !waiting.length) {
      $('chat-main')?.classList.add('chat-is-empty');
      if (window.__home) { window.__home(box); return; }
      box.innerHTML = `
        <div class="chat-empty">
          <div class="brand-badge">AI CLI HUB · CLAUDE · GPT · ANTIGRAVITY</div>
          <h2>Hvad skal vi lave i dag?</h2>
          <p>Skift frit mellem alle dine modeller og udbydere i samme samtale — eller skriv <code>/</code> for at aktivere en skill.</p>
          <div class="starter-grid">
            <button type="button" class="starter-card" data-tap="starter" data-text="/ha Tjek status på mit Home Assistant-system og fortæl hvis noget kræver opmærksomhed.">
              <div class="starter-card-title">🏠 Home Assistant-tjek</div>
              <div class="starter-card-sub">Status på entiteter, logs og automationer</div>
            </button>
            <button type="button" class="starter-card" data-tap="starter" data-text="/plan Jeg vil bygge en ny funktion — lad os lægge en skarp plan først.">
              <div class="starter-card-title">📋 Planlæg ny opgave</div>
              <div class="starter-card-sub">Trin-for-trin arkitektur før vi koder</div>
            </button>
            <button type="button" class="starter-card" data-tap="starter" data-text="/review Gennemgå de seneste git-ændringer i dette projekt for fejl og forbedringer.">
              <div class="starter-card-title">🔍 Code Review</div>
              <div class="starter-card-sub">Find bugs, sikkerhed og edge cases</div>
            </button>
            <button type="button" class="starter-card" data-tap="starter" data-text="/debug Hjælp mig med at finde rodårsagen til en fejl.">
              <div class="starter-card-title">🐛 Fejlfinding</div>
              <div class="starter-card-sub">Systematisk diagnose via logs og test</div>
            </button>
          </div>
        </div>
      `;
      return;
    }
    if (box.querySelector('.chat-empty')) box.replaceChildren();
    $('chat-main')?.classList.remove('chat-is-empty');
    // En meget lang samtale tegnes ikke på én gang. De ældre hentes frem med knappen øverst.
    // En anden samtale tegnes først med de nyeste (FIRST), så skiftet er hurtigt. Resten op til PAGE kommer lidt efter.
    if (older.chat !== chatState.activeChatId) { Object.assign(older, { chat: chatState.activeChatId, shown: FIRST, hidden: null }); fillOlder(older.chat); }
    const rows = window.__story.rows(chatState.activeChat?.messages || [], {
      run: activeRun, queue: waiting, info: providerInfo, cwd: chatState.chats.find((c) => c.id === chatState.activeChatId)?.cwd || '', surface: chatState.activeChat?.surface, resume: chatState.activeChat?.resume,
      limit: older.shown, keep: older.hidden, target,
    });
    older.shown = rows.shown;
    const hidden = rows.hidden;
    older.hidden = chatState.activeChat?.messages?.length ? hidden : null; // er beskederne ikke hentet endnu, siger tallet ikke noget
    const ask = window.__spoerg?.row(chatState.activeChatId);
    if (ask) rows.splice(rows.findIndex((r) => r.q) < 0 ? rows.length : rows.findIndex((r) => r.q), 0, ask);
    const crew = window.__agenter?.row();
    if (crew) rows.splice(rows.findIndex((r) => r.q) < 0 ? rows.length : rows.findIndex((r) => r.q), 0, crew);
    const tip = window.__kortned?.row();
    if (tip) rows.push(tip);
    window.__story.paint(hidden > 0
      ? [{ key: 'older', cls: 'older', html: `<button type="button" class="older-btn">Vis ældre beskeder (${hidden})</button>` }, ...rows]
      : rows);
    window.__spoerg?.fill();
    window.__agenter?.fill();
    window.__advisor?.fill();
    window.__kortned?.fill();
  }
  const PAGE = 200, FIRST = 24, STEP = 60;
  const older = { chat: null, shown: PAGE, hidden: null, filling: 0 }; // hidden: så mange er gemt væk. Kun et tryk eller rulning ændrer det
  // Tegner de ældre beskeder frem i små bidder, efter menuen er lukket. Mens fingeren er på skærmen, venter det (renderMessages).
  // Telefonen tegner kun et par skærme frem, så et skift er hurtigt. Resten kommer, når man ruller op mod det ældste.
  const farFromTop = (box) => onPhone() && box.scrollTop > box.clientHeight * 1.5;
  function fillOlder(cid, wait = 420) {
    clearTimeout(older.filling);
    const step = () => {
      if (older.chat !== cid || chatState.activeChatId !== cid || older.shown >= PAGE) return;
      if (!window.__story.still()) { older.filling = setTimeout(step, 250); return; }
      const box = $('chat-messages');
      if (box?.querySelector('.older-btn')) {
        if (farFromTop(box)) return;
        const atEnd = window.__story.sticks();
        older.shown = Math.min(PAGE, older.shown + STEP); older.hidden = null;
        renderMessages();
        if (atEnd && window.__story.still()) window.__story.toEnd(); // indholdet kom ovenover, så bunden bliver stående
        if (older.shown < PAGE) older.filling = setTimeout(step, 120);
      } else older.shown = Math.max(older.shown, PAGE); // alt er allerede vist
    };
    older.filling = setTimeout(step, wait);
  }
  $('chat-messages')?.addEventListener('scroll', (e) => {
    if (onPhone() && older.shown < PAGE && !farFromTop(e.currentTarget)) fillOlder(chatState.activeChatId, 60);
  }, { passive: true });
  window.__showOlder = (target) => {
    if (!target) { older.shown = Infinity; older.hidden = null; }
    renderMessages(target);
  };
  document.addEventListener('click', (e) => {
    if (!e.target.closest?.('.older-btn')) return;
    older.shown += PAGE; older.hidden = null;
    renderMessages();
  });
  window.__repaint = () => { syncComposerControls(); renderMessages(); };
  // Menuerne viser kun det nyeste af hver slags (Opus, Sonnet … / Astra, Sol … / Neon, Carbon …), standardvalget og det valgte.
  // Listerne kommer med det nyeste først. Resten ligger bag "Vis flere modeller".
  window.__shortModels = (pid, ids, chosen) => {
    const info = providerInfo(pid) || {}, kinds = new Set(), short = new Set([info.default_model, chosen]);
    const limit = info.family === 'agy' ? 6 : 4;
    for (const id of ids) {
      const kind = String(id).toLowerCase().replace(/:.*$/, '').replace(/[^a-z]+/g, ' ').trim();
      if (info.family === 'agy' && kind.includes('hydrogen') && id !== chosen) continue;
      if (kinds.size >= limit || kinds.has(kind)) continue;
      kinds.add(kind);
      short.add(id);
    }
    const few = ids.filter((id) => short.has(id));
    return ids.length - few.length > 1 ? few : ids;
  };
  window.__modelName = (pid, id) => {
    const m = modelsFor(providerInfo(pid) || {}).find((x) => x.id === id || x.id?.replace(/\[.*\]$/, '') === id || x.id === id.replace(/-(low|medium|high)$/, ''));
    return (m?.label || id).replace(/^Claude (?=.)/, '').replace(/^claude-([a-z]+)-(\d+)-(\d+).*$/, (_, n, a, b) => `${n[0].toUpperCase()}${n.slice(1)} ${a}.${b}`);
  };

  function renderQueue() {
    if (chatState.activeChatId) renderMessages();
  }

  // Ét felt pr. besked, så to faner ikke skriver hinandens ændringer over.
  const OUT = 'aihub_outbox_';
  const loggedIn = () => !$('app-shell').classList.contains('hidden');
  const sending = new Set();
  function storeMessage(cid, payload, { first = false, forceNow = false } = {}) {
    const { chatId, messageId, variant, ...fields } = payload;
    const id = messageId || `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 12)}`;
    const body = { ...fields, message_id: id, variant: variant && { of: variant.of, alt: variant.alt, kind: variant.kind, from: variant.from } };
    const item = { cid, id, first, forceNow, body, at: Date.now() };
    try {
      localStorage.setItem(OUT + id, JSON.stringify(item));
      return item;
    } catch {
      giveBack(cid, payload);
      window.__ui.toast('Der er ikke plads til at gemme beskeden. Den er lagt tilbage i feltet.');
    }
  }
  function outbox() {
    try {
      return Object.keys(localStorage).filter((k) => k.startsWith(OUT)).map((k) => {
        try { return JSON.parse(localStorage.getItem(k)); } catch { return null; }
      }).filter((q) => q?.cid && q.id && q.body).sort((a, b) => a.at - b.at);
    } catch { return []; }
  }
  function forgetMessage(item) {
    localStorage.removeItem(OUT + item.id);
    removePending(item);
  }
  function removePending({ cid, id }) {
    const line = chatState.queuesByChat[cid];
    const local = line?.find((q) => q.id === id);
    if (!local) return;
    local.item.request?.abort();
    chatState.queuesByChat[cid] = line.filter((q) => q.id !== id);
    renderQueue();
    renderChatThreads();
  }
  function rejected(item, gone, why) {
    if (!localStorage.getItem(OUT + item.id)) return;
    giveBack(gone ? HOME : item.cid, item.body);
    forgetMessage(item);
    window.__ui.toast(gone ? 'Samtalen er slettet. Teksten ligger på forsiden.' : `Beskeden er lagt tilbage som kladde. ${why}`);
  }
  function pending(item) {
    const { cid, id, body, first } = item;
    const line = chatState.queuesByChat[cid] ||= [];
    if (!line.some((q) => q.id === id)) {
      line[first ? 'unshift' : 'push']({ ...body, id, pending: true, item });
      renderQueue();
      renderChatThreads();
    }
  }
  async function deliver(item) {
    const { cid, id, first, body } = item;
    if (!loggedIn() || !localStorage.getItem(OUT + id)) return;
    const request = item.request = new AbortController();
    const timeout = setTimeout(() => request.abort(), 10000);
    try {
      const { queue } = await api(`/api/chats/${cid}/queue${first ? '?first=true' : ''}`, { method: 'POST', body: JSON.stringify(body), signal: request.signal });
      if (!Array.isArray(queue) || request.signal.aborted) return;
      delete item.request;
      if (chatState.activeChat?.id === cid) chatState.activeChat.queue = queue;
      forgetMessage(item);
      if (item.forceNow && loggedIn() && queue.some((q) => q.id === id)) {
        await api(`/api/chats/${cid}/queue/${id}/now`, { method: 'POST' }).catch(() => {});
      }
      pollSoon();
    } catch (err) {
      if (!err.status || err.status >= 500 || [401, 408].includes(err.status)) return;
      rejected(item, [404, 410].includes(err.status), err.message);
    } finally {
      clearTimeout(timeout);
      delete item.request;
    }
  }
  // Bevar rækkefølgen i samtalen. Uden låse i browseren genkender hubben nummeret.
  async function drain(cid) {
    if (sending.has(cid)) return;
    sending.add(cid);
    try {
      for (let wait = 1000; loggedIn() && chatState.queuesByChat[cid]?.length;) {
        const { item } = chatState.queuesByChat[cid][0];
        const run = () => deliver(item);
        await (navigator.locks ? navigator.locks.request(OUT + item.id, run) : run());
        if (!localStorage.getItem(OUT + item.id)) { removePending(item); wait = 1000; continue; }
        if (loggedIn()) {
          await new Promise((ok) => setTimeout(ok, wait));
          wait = Math.min(wait * 1.5, 8000);
        }
      }
    } finally { sending.delete(cid); }
  }
  function enqueue(cid, payload, forceNow = false) {
    const item = storeMessage(cid, payload, { first: forceNow, forceNow });
    if (!item) return;
    pending(item);
    return drain(cid);
  }
  function resumeOutbox() {
    if (!loggedIn()) return;
    for (const item of outbox()) {
      if (chatState.abortByChat[item.cid]?.messageId === item.id) continue;
      pending(item);
      drain(item.cid);
    }
  }
  // Kladderne skal være hentet, inden en afvist besked kan lægges tilbage.
  window.addEventListener('DOMContentLoaded', resumeOutbox, { once: true });
  window.addEventListener('aihub-login', () => { if (window.__husk) resumeOutbox(); });
  window.addEventListener('storage', (e) => {
    if (e.key?.startsWith(OUT) && !e.newValue && e.oldValue) {
      try { removePending(JSON.parse(e.oldValue)); } catch {}
    }
  });

  // Lægger en besked tilbage i skrivefeltet foran det, der ellers er skrevet.
  function giveBack(cid, item) {
    if (item.panel) window.__raad?.use(item.panel, cid);
    const both = (now) => [item.prompt, now].filter((t) => t && t.trim()).join('\n\n');
    const input = $('chat-input');
    if ((!cid || window.__draftKey() === cid) && input) {
      input.value = both(input.value);
      chatState.attachments = [...(item.attachments || []), ...chatState.attachments];
      renderAttachments();
      input.dispatchEvent(new Event('input', { bubbles: true }));
    } else {
      chatState.draftsByChat[cid] = both(chatState.draftsByChat[cid]);
      chatState.attachmentsByChat[cid] = [...(item.attachments || []), ...(chatState.attachmentsByChat[cid] || [])];
      window.__husk?.set(cid, chatState.draftsByChat[cid], chatState.attachmentsByChat[cid]);
    }
  }

  window.__queueAct = async (what, id) => {
    const cid = chatState.activeChatId;
    if (!cid) return;
    if (what === 'remove') {
      const q = chatState.queuesByChat[cid]?.find((q) => q.id === id);
      if (q) forgetMessage(q.item);
      return;
    }
    const list = chatState.activeChat?.queue || [];
    if (what.startsWith('budget-')) {
      await window.__loft?.act(cid, what.slice(7));
      return;
    }
    if (what === 'other') {
      const hold = list.find((q) => q.id === id)?.hold;
      if (hold) window.__actions?.sendOther(cid, id, hold.for);
      return;
    }
    try {
      if (what === 'now') {
        const item = list.find((q) => q.id === id);
        if (item) { item.now = true; delete item.error; delete item.hold; renderQueue(); }
        await api(`/api/chats/${cid}/queue/${id}/now`, { method: 'POST' });
      } else {
        const { item } = await api(`/api/chats/${cid}/queue/${id}`, { method: 'DELETE' });
        if (chatState.activeChat?.id === cid) chatState.activeChat.queue = list.filter((q) => q.id !== id);
        if (what === 'edit') { giveBack(cid, item); $('chat-input')?.focus(); }
      }
    } catch (err) {
      if (!/allerede sendt/.test(err.message)) window.__ui.toast(err.message, true);
    }
    renderQueue();
    pollSoon();
  };

  // Venter på de filer, der er ved at blive hentet ind, så de kommer med beskeden. Falsk: den skal ikke sendes alligevel.
  const uploads = new Set();
  const waits = new Set(); // beskeder, der venter på deres filer: samtale, tekst og rettelse, da der blev trykket send
  const editing = () => window.__actions?.editing || null;
  window.__hasFiles = () => Boolean(chatState.attachments.length || [...uploads].some((u) => u.cid === chatState.activeChatId));
  async function filesReady(want) {
    const mine = () => [...uploads].filter((u) => u.cid === want.cid);
    if (!mine().length) return true;
    // Trykkes der send igen, mens der ventes, er det den nyeste tekst, der gælder.
    const before = [...waits].find((w) => w.cid === want.cid);
    if (before) { Object.assign(before, want); return false; }
    const failed = new Promise((ok) => { want.fail = () => { want.failed = true; ok(); }; });
    waits.add(want);
    window.__ui?.toast('Sendes, så snart filen er klar');
    while (mine().length && !want.failed) await Promise.race([failed, Promise.all(mine().map((u) => u.done))]);
    waits.delete(want);
    return !want.failed;
  }

  let asking = false;
  // spoken: beskeden er sagt højt (voice.js), så agenten skal svare, som man taler.
  window.__sendSpoken = (now) => sendMessage(now, true);

  async function sendMessage(forceNow = false, spoken = false) {
    if (!spoken && window.__dikt?.on) { window.__dikt.finish(true); return; } // det sidste skrives ud først
    const input = $('chat-input');
    // Et billede må gerne sendes alene. Det, der er sagt højt, er altid tekst.
    if (asking || !(input.value.trim() || (!spoken && window.__hasFiles()))) return;
    // Kun det, der står i feltet nu, må sendes. Skifter samtalen, teksten eller rettelsen, mens der ventes, bliver alt stående.
    const want = { cid: chatState.activeChatId, text: input.value.trim(), edit: editing() };
    const changed = () => {
      if (chatState.activeChatId !== want.cid || editing() !== want.edit) return true;
      const now = input.value.trim();
      if (now && now !== want.text) window.__ui.toast('Teksten i feltet er en anden nu. Se den igennem, og tryk send igen.');
      return now !== want.text;
    };
    // Uden filer på vej må der ikke ventes her: voice.js lægger kladden tilbage i feltet lige efter kaldet.
    if (!spoken && uploads.size && (!(await filesReady(want)) || changed())) return;
    if (!want.text && !chatState.attachments.length) return; // filen blev fjernet, mens der blev ventet
    const prompt = want.text;
    if (asking) return;
    // Feltet følger først med, når samtalen er hentet. Indtil da hører teksten til den forrige samtale eller forsiden.
    if (!spoken && opening && opening.cid !== chatState.activeChatId && window.__draftKey()) { window.__ui.toast('Samtalen hentes stadig. Prøv igen om lidt.'); return; }
    // Venter Claude på et svar, er beskeden svaret.
    if (!want.edit && window.__spoerg?.open(want.cid)) {
      const files = chatState.attachments;
      input.value = '';
      chatState.attachments = [];
      renderAttachments();
      window.__husk?.capture();
      input.dispatchEvent(new Event('input', { bubbles: true }));
      if (!(await window.__spoerg.text(want.cid, prompt, files))) giveBack(want.cid, { prompt, attachments: files });
      return;
    }
    if (!canAnswer()) {
      // Man kan være logget ind et andet sted fra, siden listen blev hentet
      asking = true;
      await loadCatalog().catch(() => {});
      asking = false;
      if (!canAnswer()) { window.__needLogin?.($('chat-provider').value); return; }
      if (!spoken && changed()) return;
    }

    // Feltet tømmes med det samme, så samme besked ikke kan sendes to gange, mens der ventes.
    const attachments = chatState.attachments;
    const draftKey = window.__draftKey();
    input.value = '';
    chatState.attachments = [];
    window.__husk?.capture();
    if (!opening) window.__onSend?.(prompt);
    if (atHome) keepHomePick();
    let targetChatId, home, fromHome;
    try {
      // Har man lige valgt en samtale, skal beskeden i den og ikke i den forrige.
      if (opening) await Promise.race([opening.done, new Promise((_, no) => setTimeout(() => no(new Error('Samtalen kunne ikke hentes. Prøv igen.')), 15000))]);
      // En genbrugt tom samtale kan have sin egen kladde med sit eget valg af Spørg alle. Det gælder ikke for beskeden herfra.
      fromHome = !chatState.activeChatId && !spoken;
      if (fromHome) home = window.__raad?.take('');
      targetChatId = chatState.activeChatId || await createNewChat();
    } catch (err) {
      if (home) window.__raad.use(home, '');
      giveBack(draftKey, { prompt, attachments });
      window.__onSend?.(null);
      window.__ui.toast(err.message, true);
      return;
    }

    let payload = {
      chatId: targetChatId,
      prompt,
      provider: $('chat-provider').value,
      model: $('chat-model').value,
      effort: $('chat-effort').value,
      mode: $('chat-mode')?.value || 'auto',
      surface,
      cwd: $('chat-cwd').value,
      skill_ids: [...chatState.selectedSkillIds],
      attachments: [...attachments],
      pick: window.__actions?.shown(targetChatId),
      ultracode: unsavedUltra[targetChatId]?.v,
      spoken,
    };

    chatState.draftsByChat[targetChatId] = '';
    chatState.attachmentsByChat[targetChatId] = [];
    renderAttachments();
    hideSlashMenu();

    // Rettes en tidligere besked, sendes den som et nyt forsøg eller i en gren.
    if (window.__actions?.editing) {
      try { payload = await window.__actions.resend(payload); } catch (err) { giveBack(targetChatId, payload); window.__ui.toast(err.message, true); return; }
    }

    if (!spoken && !payload.variant && payload.chatId === targetChatId) payload.panel = fromHome ? home : window.__raad?.take(targetChatId);

    // Ligger der en besked, som rådgiveren ser på, kommer den næste bagefter.
    if (!payload.variant && (window.__advisor?.holding(payload.chatId) || (!forceNow && chatState.queuesByChat[payload.chatId]?.length))) {
      await enqueue(payload.chatId, payload);
      return;
    }
    if (!isChatBusy(payload.chatId) && window.__advisor?.wants(payload, chatState.activeChat?.id === payload.chatId && chatState.activeChat.messages?.length)) {
      await enqueue(targetChatId, { ...payload, advise: true });
      pollSoon();
      return;
    }

    if (isChatBusy(payload.chatId)) {
      await enqueue(targetChatId, payload, forceNow);
      return;
    }

    await sendMessagePayload(payload);
    if (payload.variant) await window.__actions.settle(payload.chatId, payload.variant);
  }

  async function sendMessagePayload(payload) {
    let runChatId = payload.chatId || chatState.activeChatId;
    if (!runChatId) {
      await createNewChat();
      runChatId = chatState.activeChatId;
    }

    const { prompt, provider, model, effort, mode, skill_ids, attachments, surface: sf, variant, panel, spoken } = payload;
    const item = storeMessage(runChatId, payload, { first: true });
    if (!item) return;
    const messageId = item.id;
    chatState.sendCount[runChatId] = (chatState.sendCount[runChatId] || 0) + 1;

    const runObj = {
      surface: panel ? 'chat' : sf,
      provider,
      model,
      mode,
      panel: window.__raad?.start(panel, provider),
      startedAt: Date.now(),
      status: 'Tænker',
      thinking: '',
      parts: [],
      variant,
    };
    chatState.activeRuns[runChatId] = runObj;
    chatState.streamingChats.add(runChatId);

    const shown = {
      mid: messageId,
      role: 'user',
      content: prompt,
      provider,
      model,
      effort,
      mode,
      skills: chatState.skills.filter((s) => skill_ids.includes(s.id)),
      attachments,
      ...(variant && { alt_of: variant.of, alt: variant.alt }),
      spoken,
    };
    kept.delete(runChatId); // beskeden står kun her endnu, så den huskede samtale passer ikke længere
    if (chatState.activeChatId === runChatId && chatState.activeChat) {
      if (!variant || variant.kind === 'edit') chatState.activeChat.messages.push(shown);
      renderMessages();
      if (!variant?.aside) window.__story.toEnd(true);
    }
    // Fjerner beskeden fra visningen igen, når den ikke blev modtaget.
    const takeBack = () => {
      const at = chatState.activeChat?.messages?.indexOf(shown) ?? -1;
      if (at >= 0) chatState.activeChat.messages.splice(at, 1);
    };

    const syncLiveDom = () => syncLive(runChatId, runObj);

    const ac = new AbortController();
    ac.messageId = messageId;
    let received = false, gone = false;
    let lost = false;
    let ended = false; // svaret er kommet helt i hus
    let busy = false; // hubben er i gang med et andet svar i samtalen
    let refused = '';
    let lastByte = Date.now();
    // Kommer der intet i et stykke tid, kan forbindelsen være død (fx telefon i dvale). Svaret laves på serveren
    // og hentes så med den almindelige synkronisering i stedet.
    const quiet = setInterval(async () => {
      if (!loggedIn() || document.hidden || Date.now() - lastByte < 30000) return;
      if (!received) { ac.abort(); return; }
      try {
        await api(`/api/chats/${runChatId}?light=1&have=${encodeURIComponent(chatState.sigs[runChatId] || '')}`, { signal: AbortSignal.timeout(8000) }); // kun for at se, om hubben svarer
        lost = true;
        ac.abort();
      } catch {}
    }, 5000);
    chatState.abortByChat[runChatId] = ac;
    syncComposerControls();
    renderChatThreads();

    try {
      const res = await fetch(`/api/chats/${runChatId}/message`, {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(item.body),
        signal: ac.signal,
      });
      if (!res.ok) {
        // 502-504 kommer fra en mellemstation, når hubben er ved at starte. 401 er et udløbet login. Begge går over igen.
        if (res.status === 401) window.__showLogin?.();
        gone = [404, 410].includes(res.status);
        if (res.status >= 500 || [401, 408].includes(res.status)) throw new TypeError(`HTTP ${res.status}`);
        const { detail } = await res.json().catch(() => ({}));
        refused = typeof detail === 'string' ? detail : `HTTP ${res.status}`;
        throw new DOMException(refused, 'AbortError');
      }

      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buf = '';

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        lastByte = Date.now();
        buf += decoder.decode(value, { stream: true });
        const parts = buf.split('\n\n');
        buf = parts.pop() || '';
        for (const chunk of parts) {
          const line = chunk.trim();
          if (!line.startsWith('data:')) continue;
          const ev = JSON.parse(line.slice(5).trim());
          if (!received && ['start', 'received', 'done'].includes(ev.type)) {
            received = true;
            forgetMessage(item);
          }
          if (applyEvent(runObj, ev)) {
            syncLiveDom();
          } else if (ev.type === 'received' || ev.type === 'resync') { // resync: siden er for langt bagud og henter samtalen igen
            lost = true;
          } else if (ev.type === 'error' && ev.code === 'busy') {
            busy = true;
          } else if (ev.type === 'error' && (ev.code === 'refused' || ev.code === 'gone')) {
            gone = ev.code === 'gone';
            refused = ev.message;
          } else if (ev.type === 'error') {
            addText(runObj, `\n\n⚠️ ${ev.message}`);
            syncLiveDom();
          } else if (ev.type === 'done') {
            runObj.over = true;
            if (chatState.activeChatId === runChatId) await window.__story.finish();
            delete chatState.activeRuns[runChatId];
            if (ev.more) bigger.add(runChatId); // en større model prøver nu, så lyden kommer først bagefter
            else if (window.__notifyTaskDone) window.__notifyTaskDone(ev.title || chatState.activeChat?.title, runChatId);
            if (chatState.activeChatId === runChatId) {
              await window.__openChat(runChatId, true);
            }
            ended = true;
            await loadChats();
          }
        }
      }
    } catch (err) {
      if (err.name !== 'AbortError') {
        lost = true;
        runObj.status = 'Forbindelsen røg. Prøver igen …';
        syncLiveDom();
      }
    } finally {
      clearInterval(quiet);
    }
    // Uden kvittering kan køen trygt få samme nummer, også hvis hubben nåede at modtage det.
    if (ac.userStopped) {
      // Stoppet, før hubben havde den: teksten skal ikke forsvinde.
      if (!received && localStorage.getItem(OUT + messageId) && (!variant || variant.kind === 'edit')) giveBack(runChatId, item.body);
      forgetMessage(item);
    }
    const retry = !received && !ac.userStopped && !refused;
    if (lost && received) {
      chatState.streamingChats.delete(runChatId);
      delete chatState.abortByChat[runChatId];
      syncComposerControls();
      renderChatThreads();
      pollSoon();
      return;
    }
    {
      // Sluttede uden et færdigt svar (stoppet eller fejl): hent det, hubben nåede at gemme.
      const cutOff = delete chatState.activeRuns[runChatId] && !retry && !refused;
      if (cutOff && chatState.activeChatId === runChatId && !ended) await window.__openChat(runChatId, true).catch(() => {});
      chatState.streamingChats.delete(runChatId);
      if (chatState.abortByChat[runChatId] === ac) {
        delete chatState.abortByChat[runChatId];
      }
      syncComposerControls();
      renderChatThreads();
      if (retry || refused) {
        // Beskeden blev ikke modtaget. Læg den tilbage, så den ikke går tabt.
        takeBack();
        if (variant && busy) refused = 'Der er et andet svar i gang. Prøv igen, når det er færdigt.';
        if (refused) rejected(item, gone, refused);
        else if (localStorage.getItem(OUT + messageId)) {
          pending(item);
          drain(runChatId);
        }
        if (chatState.activeChatId === runChatId) renderMessages();
        renderQueue();
        renderChatThreads();
        return;
      }
      pollSoon(); // ligger der en besked i kø, er hubben allerede i gang med den
    }
  }

  function addText(run, text) {
    const last = run.parts[run.parts.length - 1];
    if (last?.t === 'text') last.text += text;
    else if (text.trim()) run.parts.push({ t: 'text', text: text.replace(/^\n+/, '') });
  }

  // Det, hubben fortæller om et svar, mens det bliver til.
  function applyEvent(run, ev) {
    if (ev.type === 'part') {
      run.parts[ev.at] = ev.part;
      run.status = ev.status || run.status;
      const chat = chatState.activeChat;
      if (ev.part.t === 'said' && chat?.queue?.some((q) => q.id === ev.part.id)) { // den er læst og står nu i svaret
        chat.queue = chat.queue.filter((q) => q.id !== ev.part.id);
        renderMessages();
      }
    } else if (ev.type === 'step') { // ét trin i en gruppe, siden allerede har
      const part = run.parts[ev.at];
      if (!part?.steps) return false;
      part.steps.splice(0, ev.cut - (part.cut || 0));
      part.cut = ev.cut;
      part.steps[ev.nr] = ev.step;
      run.status = ev.status || run.status;
    } else if (ev.type === 'delta') {
      addText(run, ev.text);
      run.status = 'Skriver';
    } else if (ev.type === 'panel') { // flere agenter: hvor langt hver af dem er
      run.panel = ev.panel;
      run.status = ev.status;
    } else if (ev.type === 'asks') { // Claude spørger om noget, eller der er svaret
      run.asks = ev.asks;
      run.status = ev.status;
      window.__spoerg?.set(ev.chat, ev.asks, ev.mode);
    } else if (ev.type === 'thinking') {
      run.status = 'Tænker';
    } else if (ev.type === 'phases' && ev.status) {
      run.status = ev.status === 'Analyserer opgave...' ? 'Tænker' : ev.status;
    } else if (ev.type === 'start') {
      if (ev.switched_provider) run.status = 'Læser samtalen igennem';
      if (run.provider !== ev.provider) { // Auto har valgt, hvem der svarer
        Object.assign(run, { provider: ev.provider, model: ev.model });
        renderMessages();
      }
    } else if (ev.type === 'budget') {
      if (ev.status?.message) window.__ui?.toast(ev.status.message, ev.status.paused, 'Loft', () => window.__loft?.open(chatState.activeChatId));
    } else if (ev.type === 'team_conflict') {
      if (ev.message) window.__ui?.toast(ev.message, true);
    } else return false;
    return true;
  }

  function syncLive(cid, run) {
    if (chatState.activeChatId !== cid) return;
    const row = $('live-run-row');
    if (row?.__run === run) window.__story.paintLive(row, run);
    else if (!run.hidden) renderMessages();
  }

  const runFrom = (r) => ({
    provider: r.provider, model: r.model, mode: r.mode || 'auto', surface: r.surface, variant: r.variant, panel: r.panel, external: !!r.external,
    startedAt: (r.started_at || (Date.now() / 1000)) * 1000, status: r.status === 'Analyserer opgave...' ? 'Tænker' : r.status || 'Arbejder', thinking: r.thinking || '', asks: r.asks,
    parts: r.parts?.length ? r.parts : (r.partial_text ? [{ t: 'text', text: r.partial_text }] : []), instant: true,
  });

  const bigger = new Set(); // samtaler, hvor en større model prøver igen, og der endnu ikke er sagt til
  // Følger et svar, som siden ikke selv har sendt: fra køen, fra en anden enhed eller fra før siden blev åbnet.
  let following = null;
  async function followRun(cid) {
    if (following?.cid === cid || chatState.streamingChats.has(cid)) return;
    following?.ac.abort();
    const mine = following = { cid, ac: new AbortController(), heard: Date.now() };
    let run = null, resync = false;
    try {
      const res = await fetch(`/api/chats/${cid}/stream`, { credentials: 'same-origin', signal: mine.ac.signal });
      if (!res.ok) return;
      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buf = '';
      for (;;) {
        const { done, value } = await reader.read();
        mine.heard = done ? Infinity : Date.now(); // er det sagt færdigt, er tavsheden ikke en fejl
        if (done || following !== mine) break;
        buf += decoder.decode(value, { stream: true });
        const chunks = buf.split('\n\n');
        buf = chunks.pop() || '';
        for (const chunk of chunks) {
          if (!chunk.startsWith('data:')) continue; // bl.a. hubbens livstegn (": keepalive")
          const ev = JSON.parse(chunk.slice(5));
          if (ev.type === 'resync') { resync = true; continue; }
          if (ev.type === 'snapshot') {
            run = chatState.activeRuns[cid] = Object.assign(chatState.activeRuns[cid] || {}, runFrom(ev.run));
            syncLive(cid, run);
          } else if (run && applyEvent(run, ev)) syncLive(cid, run);
        }
        if (resync) break;
      }
      if (following === mine && chatState.activeChatId === cid) await window.__story.finish();
    } catch {} finally {
      if (following === mine) following = null;
      mine.ac.abort();
    }
    if (loggedIn() && run && chatState.activeChatId === cid && !mine.left) {
      delete chatState.activeRuns[cid];
      if (bigger.delete(cid)) window.__notifyTaskDone?.(chatState.activeChat?.title, cid);
      await window.__openChat(cid, true).catch(pollSoon);
    }
  }
  function leaveRun(cid) {
    if (following && following.cid !== cid) { following.left = true; following.ac.abort(); following = null; }
  }

  // Forbindelsen til svaret kan være gået i stå uden at sige det (fx telefon i dvale). Så slippes den, og poll henter det hele igen.
  const leaveQuiet = (ms) => { if (following && Date.now() - following.heard > ms) leaveRun(''); };

  // Besked øverst, når hubben ikke kan nås. Siden prøver selv igen hele tiden.
  let netFails = 0;
  function netState(ok) {
    netFails = ok ? 0 : netFails + 1;
    let bar = $('net-lost');
    if (netFails >= 2 && !bar) {
      bar = document.createElement('div');
      bar.id = 'net-lost';
      bar.setAttribute('role', 'status');
      const again = document.createElement('button');
      again.type = 'button';
      again.textContent = 'Prøv nu';
      again.onclick = () => poll();
      bar.append('Ingen forbindelse til hubben. Prøver igen … ', again);
      document.body.appendChild(bar);
    } else if (ok && bar) {
      bar.remove();
      lastSlowSync = 0;
      slowSync();
    }
  }

  // Sender en besked i den åbne samtale med de valg, der står under feltet, medmindre andet er sagt.
  window.__send = (over) => {
    const payload = {
      chatId: chatState.activeChatId, provider: $('chat-provider').value, model: $('chat-model').value, effort: $('chat-effort').value, mode: $('chat-mode')?.value || 'auto',
      surface, cwd: $('chat-cwd').value, skill_ids: [], attachments: [], pick: window.__actions?.shown(chatState.activeChatId), ultracode: unsavedUltra[chatState.activeChatId]?.v, ...over,
    };
    return isChatBusy(payload.chatId) ? enqueue(payload.chatId, payload) : sendMessagePayload(payload);
  };
  window.__chatBusy = () => isChatBusy(chatState.activeChatId);
  window.__fillInput = (item) => giveBack(chatState.activeChatId, item);

  // Fortsætter efter et svar, der blev afbrudt. Det sker kun, når man selv trykker.
  window.__continue = () => {
    if (chatState.activeChatId && !window.__chatBusy()) window.__send({ prompt: window.__t('Fortsæt, hvor du slap.') });
  };
  window.__switchToCode = async () => {
    const cid = chatState.activeChatId;
    if (!cid || window.__chatBusy() || document.documentElement.classList.contains('is-guest')) return;
    showSurface('agent');
    window.__kind?.follow('agent');
    populateModelSelectors($('chat-provider').value, $('chat-model').value, $('chat-effort').value);
    const settings = { surface: 'agent', provider: $('chat-provider').value, model: $('chat-model').value, effort: $('chat-effort').value };
    if (chatState.activeChat) Object.assign(chatState.activeChat, settings);
    await api(`/api/chats/${cid}`, { method: 'PATCH', body: JSON.stringify(settings) });
    window.__renderThreads?.();
    window.__paintShell?.();
    window.__mobile?.repaint?.();
    window.__send({
      ...settings,
      prompt: window.__t('Jeg har skiftet samtalen til Kode nu. Fortsæt og udfør det, vi lige aftalte ovenfor.'),
    });
  };

  async function stopMessage(targetChatId) {
    const cid = (typeof targetChatId === 'string' && targetChatId) ? targetChatId : chatState.activeChatId;
    if (cid) {
      let done;
      // Når beskeden ikke frem, arbejder agenten stadig, og det skal kunne ses
      try { done = await api(`/api/chats/${cid}/cancel`, { method: 'POST' }); } catch { return window.__ui.toast('Svaret blev ikke stoppet. Prøv igen.', true); }
      if (done?.cancelled) window.__spoerg?.set(cid, []);
      const ac = chatState.abortByChat[cid];
      if (ac) {
        ac.userStopped = true;
        ac.abort();
      }
    }
  }

  // --- Skills ---
  async function loadSkills() {
    const data = await api('/api/skills');
    chatState.skills = data.skills || [];
    renderSkillChips();
  }

  function renderSkillChips() {
    const bar = $('chat-skill-bar');
    if (!bar) return;
    const activeSkills = chatState.skills.filter((s) => s.enabled);
    bar.innerHTML = '<span class="muted" style="font-size:11px;">Skills:</span>' + activeSkills.map((s) => `
      <button type="button" class="skill-chip ${chatState.selectedSkillIds.has(s.id) ? 'active' : ''}" data-tap="skill" data-id="${esc(s.id)}" title="${esc(s.builtin ? s.description : window.__raa(s.description))}">
        /${esc(s.slug)}
      </button>
    `).join('');
  }

  window.__toggleChatSkill = (sid) => {
    if (chatState.selectedSkillIds.has(sid)) chatState.selectedSkillIds.delete(sid);
    else chatState.selectedSkillIds.add(sid);
    renderSkillChips();
  };

  // --- Slash autocomplete ---
  function updateSlashMenu() {
    const menu = $('slash-menu');
    const val = $('chat-input').value;
    if (!val.startsWith('/') || val.includes(' ')) {
      hideSlashMenu();
      return;
    }
    const q = val.slice(1).toLowerCase();
    const matches = chatState.skills.filter((s) => s.enabled && (s.slug.includes(q) || s.name.toLowerCase().includes(q)));
    if (!matches.length) {
      hideSlashMenu();
      return;
    }
    menu.innerHTML = matches.map((s) => `
      <button type="button" class="slash-item" data-tap="slash" data-id="${esc(s.slug)}">
        <span><strong>/${esc(s.slug)}</strong> · ${esc(s.builtin ? s.name : window.__raa(s.name))}</span>
        <span class="muted">${window.__raa(esc(s.builtin ? window.__t(s.description) : s.description).slice(0, 45))}</span>
      </button>
    `).join('');
    menu.classList.remove('hidden');
  }

  function hideSlashMenu() { $('slash-menu')?.classList.add('hidden'); }
  window.__pickSlash = (slug) => {
    $('chat-input').value = `/${slug} `;
    hideSlashMenu();
    $('chat-input').focus();
  };

  // --- Attachments (Upload, Drag & Drop, Ctrl+V Paste, Lightbox) ---
  function fmtBytes(n) {
    if (!n) return '';
    if (n < 1024) return `${n} B`;
    if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
    return `${(n / (1024 * 1024)).toFixed(1)} MB`;
  }

  // Kun filer fra samtalerne. En adresse i en gammel kladde kan være hvad som helst.
  const ownFile = window.__ownFile = (url) => /^\/api\/chats\/[\w-]+\/files\/[^/]+$/.test(url || '');
  function renderAttachments() {
    const bar = $('chat-att-bar');
    if (!bar) return;
    bar.classList.toggle('hidden', !chatState.attachments.length);
    dispatchEvent(new Event('aihub-filer'));
    bar.innerHTML = chatState.attachments.map((a, i) => `
      <div class="att-chip">
        ${a.is_image && ownFile(a.url) ? `<img src="${esc(a.url)}" alt="${esc(window.__raa(a.name))}" data-tap="picture" />` : '<span style="font-size:18px;">📄</span>'}
        <div class="att-chip-info">
          <span class="att-chip-name" title="${esc(a.name)}">${esc(a.name)}</span>
          <span class="att-chip-size">${fmtBytes(a.size)}</span>
        </div>
        <button type="button" class="chat-thread-del" data-tap="att-remove" data-id="${i}" title="Fjern">✕</button>
      </div>
    `).join('');
  }
  window.__useStarter = (txt) => {
    const inp = $('chat-input');
    if (inp) {
      inp.value = txt;
      inp.focus();
    }
  };

  window.__rmAtt = (i) => { chatState.attachments.splice(i, 1); renderAttachments(); };

  let homeChat = null; // samtalen, som filer på forsiden er ved at oprette
  async function uploadFiles(fileList) {
    const files = [...(fileList || [])];
    if (!files.length) return;
    window.__onUpload?.(files);
    let settled;
    const up = { cid: chatState.activeChatId, done: new Promise((ok) => { settled = ok; }) };
    const edit = editing();
    uploads.add(up);
    dispatchEvent(new Event('aihub-filer'));
    try {
      if (!up.cid) {
        up.cid = await (homeChat ||= createNewChat().finally(() => { homeChat = null; }));
        for (const w of waits) w.cid ||= up.cid;
      }
      const cid = up.cid;
      for (const f of files) {
        const fd = new FormData();
        fd.append('file', f, f.name || `billede_${Date.now()}.png`);
        const res = await api(`/api/chats/${cid}/upload`, { method: 'POST', body: fd });
        // Filen hører til det, der blev skrevet på: er rettelsen fortrudt, skal den ikke med i kladden, og omvendt.
        const now = editing();
        if (!edit && now?.cid === cid) now.draft.attachments.push(res.attachment);
        else if (!edit || edit === now) window.__pushChatAttachment(res.attachment, cid);
      }
    } catch (err) {
      for (const w of waits) if (w.cid === up.cid) w.fail();
      window.__ui.toast(`Filen kom ikke med: ${err.message}`, true);
    } finally {
      uploads.delete(up);
      settled();
      if (!uploads.size) window.__onUpload?.(null);
      renderAttachments();
    }
  }

  // --- Init & Wiring ---
  async function bootChatModule() {
    if (!$('view-chat')) return;
    await Promise.allSettled([loadCatalog(false), loadChatProjects(), loadChats(), loadSkills()]);
    populateChatProjects();
    if (chatState.chats.length && !chatState.activeChatId && !opening) {
      let savedId = null;
      try { savedId = localStorage.getItem('aihub_active_chat_id'); } catch {}
      const saved = chatState.chats.find((c) => c.id === savedId);
      const first = saved || chatState.chats.find((c) => !window.__kind || window.__kind.fits(c));
      if (!first || (onPhone() && !inUse(saved))) window.__closeChat(); // forsiden, når der ingen er af den valgte slags
      else await window.__openChat(first.id, true);
    } else if (!chatState.activeChatId && !opening) {
      window.__closeChat();
    } else {
      renderMessages();
    }
  }

  $('chat-new-btn')?.addEventListener('click', createNewChat);
  $('chat-threads-toggle')?.addEventListener('click', () => {
    const cs = $('chat-sidebar');
    if (!cs) return;
    if (window.innerWidth <= 820) {
      cs.classList.toggle('open');
    } else {
      const col = cs.classList.toggle('collapsed');
      try { localStorage.setItem('aihub_chat_sidebar_collapsed', col ? '1' : '0'); } catch {}
    }
  });
  try {
    if (localStorage.getItem('aihub_chat_sidebar_collapsed') === '1' && window.innerWidth > 820) {
      $('chat-sidebar')?.classList.add('collapsed');
    }
  } catch {}
  $('chat-send-btn')?.addEventListener('click', () => sendMessage(false));
  $('chat-send-now-btn')?.addEventListener('click', () => sendMessage(true));
  $('chat-stop-btn')?.addEventListener('click', stopMessage);

  $('chat-surface')?.addEventListener('click', (e) => {
    const next = e.target.closest('button')?.dataset.surface;
    if (!next || next === surface) return;
    if (e.isTrusted && !chatState.activeChatId && onPhone()) { try { localStorage.setItem('aihub_home_surface', next); } catch {} }
    showSurface(next);
    window.__kind?.follow(next);
    populateModelSelectors($('chat-provider').value, $('chat-model').value, $('chat-effort').value);
    const settings = { surface, provider: $('chat-provider').value, model: $('chat-model').value, effort: $('chat-effort').value };
    if (chatState.activeChat) Object.assign(chatState.activeChat, settings);
    if (chatState.activeChatId) {
      savePick(chatState.activeChatId, settings).then(loadChats).catch(() => {});
    }
    if (e.isTrusted && !e.target.closest('.sh-choices')) $('chat-input')?.focus(); // ellers dækker telefonens tastatur valgene
  });

  $('chat-mode')?.addEventListener('change', () => {
    if (chatState.activeChatId) {
      savePick(chatState.activeChatId, { mode: $('chat-mode').value }).catch(() => {});
    }
  });

  $('chat-project-sel')?.addEventListener('change', async () => {
    const cid = chatState.activeChatId;
    if (!cid) return;
    const pid = $('chat-project-sel').value;
    const failed = await api(`/api/chats/${cid}`, {
      method: 'PATCH',
      body: JSON.stringify({ project_id: pid }),
    }).then(() => false, () => true);
    if (chatState.activeChatId !== cid) { await loadChats(); return; } // en anden samtale er åbnet imens
    if (failed) {
      $('chat-project-sel').value = chatState.activeChat?.project_id || '';
      window.__ui.toast('Projektet blev ikke skiftet. Prøv igen.', true);
      window.__mobile?.repaint();
      return;
    }
    if (chatState.activeChat) chatState.activeChat.project_id = pid;
    // En ny, tom samtale følger projektets mappe, så projekt og mappe ikke peger hver sin vej.
    const folder = chatState.chatProjects.find((p) => p.id === pid)?.cwd;
    const cwdSel = $('chat-cwd');
    if (folder && cwdSel && !chatState.activeChat?.messages?.length && [...cwdSel.options].some((o) => o.value === folder)) {
      cwdSel.value = folder;
      cwdSel.dispatchEvent(new Event('change', { bubbles: true }));
    }
    await loadChats();
  });

  // --- Højreklik-kontekstmenu for samtaler & projekter ---
  function hideCtxMenu() {
    const m = $('chat-ctx-menu');
    if (m) { m.classList.add('hidden'); m.innerHTML = ''; }
  }

  let ctxBack = null; // der, hvor markøren stod, før menuen kom frem
  function showCtxMenu(x, y, html) {
    const m = $('chat-ctx-menu');
    if (!m) return;
    if (m.classList.contains('hidden')) ctxBack = document.activeElement;
    m.innerHTML = html;
    m.setAttribute('role', 'menu');
    m.querySelectorAll('.ctx-item').forEach((b) => b.setAttribute('role', 'menuitem'));
    m.classList.remove('hidden');
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    const rect = m.getBoundingClientRect();
    const left = Math.max(8, Math.min(x, vw - rect.width - 8));
    const top = Math.max(8, Math.min(y, vh - rect.height - 8));
    m.style.left = `${left}px`;
    m.style.top = `${top}px`;
    // Med mus og tastatur står man straks i menuen, så piletasterne virker
    if (matchMedia('(pointer:fine)').matches) m.querySelector('.ctx-item')?.focus({ preventScroll: true });
  }

  document.addEventListener('click', hideCtxMenu);
  document.addEventListener('keydown', (e) => {
    const m = $('chat-ctx-menu');
    if (!['Escape', 'Tab'].includes(e.key) || !m || m.classList.contains('hidden')) return;
    if (e.key === 'Tab') e.preventDefault();
    hideCtxMenu();
    if (ctxBack?.isConnected) ctxBack.focus({ preventScroll: true });
  });
  window.addEventListener('blur', hideCtxMenu);

  window.__renameChat = (cid) => {
    hideCtxMenu();
    const c = chatState.chats.find((x) => x.id === cid) || (chatState.activeChatId === cid ? chatState.activeChat : null);
    const ui = window.__ui, title = ui.field('Nyt navn', { value: c?.title || '', autocapitalize: 'sentences' });
    ui.form({ title: 'Omdøb samtale', fields: [title.box], submitText: 'Gem navn', submit: async () => {
      const next = title.value.trim();
      if (!next) throw new Error('Skriv et navn.');
      await api(`/api/chats/${cid}`, { method: 'PATCH', body: JSON.stringify({ title: next }) })
        .catch((err) => { throw err instanceof TypeError ? new Error('Ingen forbindelse. Prøv igen.') : err; });
      if (chatState.activeChatId === cid && chatState.activeChat) chatState.activeChat.title = next;
      loadChats().catch(() => {});
    } });
    title.focus();
    title.select();
  };

  window.__moveChatToProj = async (cid, projId) => {
    hideCtxMenu();
    await api(`/api/chats/${cid}`, {
      method: 'PATCH',
      body: JSON.stringify({ project_id: projId }),
    });
    if (chatState.activeChatId === cid && chatState.activeChat) {
      chatState.activeChat.project_id = projId;
      if ($('chat-project-sel')) $('chat-project-sel').value = projId;
    }
    await loadChats();
  };

  // Nyt projekt og ret et projekt i det klassiske udseende
  function projForm(p) {
    const ui = window.__ui;
    const name = ui.field('Navn', { value: p?.name || '', placeholder: 'F.eks. Smart Home', autocapitalize: 'sentences' }), sign = ui.field('Tegn', { value: p?.icon || '📁' });
    const cwd = ui.field('Mappe', { value: p?.cwd || '/home/aihub/projects' });
    const guide = ui.field('Faste ønsker til projektet (må gerne være tomt)', { tag: 'textarea', rows: 3, value: p?.instructions || '', autocapitalize: 'sentences' });
    const apps = p ? null : ui.check('Opret også i Claude og ChatGPT. Jeg stoler på mappen, så Claude må læse, rette og køre ting i den.');
    ui.form({ title: p ? 'Ret projekt' : 'Nyt projekt', fields: [name.box, sign.box, cwd.box, guide.box, ...(apps ? [apps.box] : [])], submitText: 'Gem projekt', submit: async () => {
      if (!name.value.trim()) throw new Error('Skriv et navn.');
      await api('/api/chat-projects', {
        method: 'POST',
        body: JSON.stringify({ id: p?.id || null, name: name.value.trim(), icon: sign.value.trim() || '📁', cwd: cwd.value.trim() || '/home/aihub/projects', instructions: guide.value.trim(), in_apps: Boolean(apps?.checked) }),
      });
      await loadChatProjects();
    } });
    name.focus();
  }
  window.__editProj = (pid) => {
    hideCtxMenu();
    const p = chatState.chatProjects.find((x) => x.id === pid);
    if (p) projForm(p);
  };

  window.__deleteProj = async (pid) => {
    hideCtxMenu();
    const p = chatState.chatProjects.find((x) => x.id === pid);
    if (!await window.__ui.ask({ title: 'Slet projektet?', text: `${p?.name || 'Projektet'} bliver slettet. Samtalerne i det bliver liggende under »Uden projekt«.`, yes: 'Slet', danger: true, submit: () => api(`/api/chat-projects/${pid}`, { method: 'DELETE' }) })) return;
    await Promise.all([loadChatProjects(), loadChats()]);
  };

  window.__chatCtxMenu = (ev, cid) => {
    ev.preventDefault();
    ev.stopPropagation();
    const c = chatState.chats.find((x) => x.id === cid);
    const curProj = c?.project_id || '';
    const projBtns = [
      ...chatState.chatProjects.map((p) => `
        <button type="button" class="ctx-item" data-tap="move" data-id="${esc(cid)}" data-proj-id="${esc(p.id)}">
          <span>${esc(p.icon || '📁')}</span>
          <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${esc(window.__raa(p.name))}${curProj === p.id ? ' ✓' : ''}</span>
        </button>
      `),
      `<button type="button" class="ctx-item" data-tap="move" data-id="${esc(cid)}" data-proj-id=""><span>💬</span><span>Uden projekt${curProj === '' ? ' ✓' : ''}</span></button>`,
    ].join('');
    showCtxMenu(ev.clientX, ev.clientY, `
      <button type="button" class="ctx-item" data-tap="find" data-id="${esc(cid)}"><span>⌕</span><span>Find i samtalen</span></button>
      ${/^https:\/\/claude\.ai\//.test(c?.app_url || '') ? `<a class="ctx-item" href="${esc(c.app_url)}" target="_blank" rel="noopener"><span>↗</span><span>Åbn i Claude-appen</span></a>` : ''}
      <button type="button" class="ctx-item" data-tap="pin" data-id="${esc(cid)}" data-on="${c?.pinned ? '' : '1'}"><span>📌</span><span>${c?.pinned ? 'Frigør' : 'Fastgør'} samtale</span></button>
      <button type="button" class="ctx-item" data-tap="rename" data-id="${esc(cid)}"><span>✏️</span><span>Omdøb samtale</span></button>
      <button type="button" class="ctx-item" data-tap="export" data-id="${esc(cid)}"><span>💾</span><span>Eksportér (Markdown)</span></button>
      <div class="ctx-sep"></div>
      <div class="ctx-label">Flyt til projekt</div>
      ${projBtns}
      <div class="ctx-sep"></div>
      <button type="button" class="ctx-item" data-tap="budget" data-id="${esc(cid)}"><span>⏱</span><span>Loft for samtalen …</span></button>
      <button type="button" class="ctx-item danger" data-tap="chat-delete" data-id="${esc(cid)}"><span>🗑️</span><span>Slet samtale</span></button>
    `);
  };

  window.__projCtxMenu = (ev, pid) => {
    ev.preventDefault();
    ev.stopPropagation();
    showCtxMenu(ev.clientX, ev.clientY, `
      <button type="button" class="ctx-item" data-tap="proj-add" data-id="${esc(pid)}"><span>➕</span><span>Ny opgave i projekt</span></button>
      <button type="button" class="ctx-item" data-tap="proj-edit" data-id="${esc(pid)}"><span>✏️</span><span>Omdøb / redigér projekt</span></button>
      <div class="ctx-sep"></div>
      <button type="button" class="ctx-item danger" data-tap="proj-delete" data-id="${esc(pid)}"><span>🗑️</span><span>Slet projekt</span></button>
    `);
  };

  // Rækker og menupunkter bærer kun data-tap. Intet fra hubben står som JavaScript i HTML'en.
  const ACTS = {
    chat: (d) => window.__openChat(d.id),
    'chat-delete': (d) => window.__deleteChat(d.id),
    proj: (d) => window.__toggleProjGroup(d.id),
    'proj-add': (d) => window.__newChatInProj(d.id),
    'proj-more': (d) => window.__expandProjMore(d.id),
    'proj-fewer': (d) => window.__collapseProjMore(d.id),
    'proj-edit': (d) => window.__editProj(d.id),
    'proj-delete': (d) => window.__deleteProj(d.id),
    starter: (d) => window.__useStarter(d.text),
    skill: (d) => window.__toggleChatSkill(d.id),
    slash: (d) => window.__pickSlash(d.id),
    picture: (d, n) => window.__openLightbox(n.getAttribute('src'), n),
    'att-remove': (d) => window.__rmAtt(Number(d.id)),
    move: (d) => window.__moveChatToProj(d.id, d.projId),
    find: (d) => window.__find.inChat(d.id),
    pin: (d) => window.__pages?.pin(d.id, d.on === '1'),
    rename: (d) => window.__renameChat(d.id),
    export: (d) => window.open(`/api/chats/${encodeURIComponent(d.id)}/export`, '_blank'),
    budget: (d) => window.__loft?.open(d.id),
  };
  const acting = (e, name) => { const n = e.target.closest?.('[data-tap]'); return n && (!name || n.dataset.tap === name) ? n : null; };
  document.addEventListener('click', (e) => { const n = acting(e); if (n && ACTS[n.dataset.tap]) ACTS[n.dataset.tap](n.dataset, n); });
  document.addEventListener('contextmenu', (e) => {
    const row = e.target.closest?.('[data-tap="chat"], [data-tap="proj"]');
    if (row?.dataset.tap === 'chat') window.__chatCtxMenu(e, row.dataset.id);
    else if (row?.dataset.id) window.__projCtxMenu(e, row.dataset.id);
  });
  document.addEventListener('dragstart', (e) => {
    const row = e.target.closest?.('[data-tap="chat"], [data-tap="proj"]');
    if (row?.dataset.tap === 'chat') window.__dragChat(e, row.dataset.id);
    else if (row?.dataset.id) window.__dragProj(e, row.dataset.id);
  });
  document.addEventListener('dragend', (e) => { if (e.target.closest?.('[data-tap="proj"]')) window.__dragProjEnd(); });
  document.addEventListener('dragover', (e) => { const h = e.target.closest?.('[data-tap="proj"]'); if (h) window.__projDragOver(e, h.dataset.id, h); });
  document.addEventListener('dragleave', (e) => { e.target.closest?.('[data-tap="proj"]')?.classList.remove('drag-over', 'proj-drop-before'); });
  document.addEventListener('drop', (e) => { const h = e.target.closest?.('[data-tap="proj"]'); if (h) window.__dropOnProjHead(e, h.dataset.id, h); });

  $('chat-search-input')?.addEventListener('input', (e) => {
    chatState.filterQuery = e.target.value || '';
    renderChatThreads();
  });

  $('chat-prov-pills')?.addEventListener('click', (e) => {
    const pick = e.target.closest('.prov-pill')?.dataset.prov;
    if (!pick) return;
    chatState.filterProvider = pick;
    try { localStorage.setItem('aihub_filter_prov', pick); } catch {}
    renderProviderPills();
    renderChatThreads();
  });

  $('chat-autosort-btn')?.addEventListener('click', async () => {
    const btn = $('chat-autosort-btn');
    if (btn) { btn.disabled = true; btn.textContent = '⏳'; }
    try {
      await api('/api/chats/auto-categorize', { method: 'POST' });
      await loadChats();
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = '✨'; }
    }
  });

  $('chat-new-proj-btn')?.addEventListener('click', () => projForm());
  // Den samme samtale i hubben og i Claude-appen
  window.__loadAppSync = async () => {
    try { $('app-sync').checked = !!(await api('/api/app-sync')).claude; } catch {}
  };
  $('app-sync')?.addEventListener('change', async (e) => {
    const box = e.target, on = box.checked;
    box.disabled = true;
    try {
      await api('/api/app-sync', { method: 'PUT', body: JSON.stringify({ enabled: on }) });
      $('app-sync-msg').textContent = on ? 'Samtalerne vises i appen, næste gang du skriver i dem.' : 'Slået fra. Samtalerne bliver nu kun i hubben.';
    } catch {
      box.checked = !on;
      $('app-sync-msg').textContent = 'Det kunne ikke gemmes. Prøv igen.';
    }
    box.disabled = false;
  });

  $('chat-provider')?.addEventListener('change', () => {
    populateModelSelectors($('chat-provider').value, null, $('chat-effort').value);
    if (chatState.activeChat) {
      chatState.activeChat.provider = $('chat-provider').value;
      chatState.activeChat.model = $('chat-model').value;
      chatState.activeChat.effort = $('chat-effort').value;
    }
    if (chatState.activeChatId) {
      savePick(chatState.activeChatId, {
          provider: $('chat-provider').value,
          model: $('chat-model').value,
          effort: $('chat-effort').value,
        }).catch(() => {});
    }
  });

  $('chat-model')?.addEventListener('change', () => {
    const prov = providerInfo($('chat-provider')?.value);
    syncEffortSelector(prov, $('chat-model').value, $('chat-effort')?.value);
    window.__agenter?.mark();
    if (chatState.activeChat) {
      chatState.activeChat.model = $('chat-model').value;
      chatState.activeChat.effort = $('chat-effort').value;
    }
    if (chatState.activeChatId) {
      savePick(chatState.activeChatId, {
          model: $('chat-model').value,
          effort: $('chat-effort').value,
        }).catch(() => {});
    }
  });

  $('chat-ultracode').addEventListener('change', () => {
    const ultracode = wantsUltracode(), cid = chatState.activeChatId;
    chooseUltra('', ultracode, chatState.lastUltracode);
    keepUltracode(ultracode);
    window.__agenter?.mark();
    if (chatState.activeChat) chatState.activeChat.ultracode = ultracode;
    if (!cid) return;
    chatState.sendCount[cid] = (chatState.sendCount[cid] || 0) + 1; // et svar, der allerede er på vej, har det gamle valg med
    chooseUltra(cid, ultracode, chatState.activeChat?.ultracode_at || 0);
  });

  $('chat-effort')?.addEventListener('change', () => {
    if (chatState.activeChat) {
      chatState.activeChat.effort = $('chat-effort').value;
    }
    if (chatState.activeChatId) {
      savePick(chatState.activeChatId, { effort: $('chat-effort').value }).catch(() => {});
    }
  });

  $('chat-cwd')?.addEventListener('change', () => {
    if (chatState.activeChatId) {
      savePick(chatState.activeChatId, { cwd: $('chat-cwd').value }).catch(() => {});
    }
  });

  $('chat-open-term-btn')?.addEventListener('click', () => {
    const preset = $('chat-provider').value || 'claude-primary';
    const cwd = $('chat-cwd').value || '/home/aihub/projects';
    if (window.__openProj) window.__openProj(preset, cwd);
  });

  function syncComposerFlags() {
    const shell = document.querySelector('.composer-shell');
    const inp = $('chat-input');
    if (!shell || !inp) return;
    shell.classList.toggle('has-text', Boolean(inp.value));
    shell.classList.toggle('has-att', Boolean(chatState.attachments.length || shell.querySelector('.mb-up-one')));
  }
  const chatInputEl = $('chat-input');
  if (chatInputEl) {
    const desc = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value');
    if (desc?.configurable) {
      Object.defineProperty(chatInputEl, 'value', {
        get() { return desc.get.call(this); },
        set(v) { desc.set.call(this, v); syncComposerFlags(); },
        configurable: true,
      });
    }
    chatInputEl.addEventListener('input', syncComposerFlags);
  }
  addEventListener('aihub-filer', syncComposerFlags);
  syncComposerFlags();

  $('chat-input')?.addEventListener('input', updateSlashMenu);
  $('chat-input')?.addEventListener('keydown', (e) => {
    if (e.defaultPrevented || e.isComposing || e.keyCode === 229 || matchMedia('(hover:none) and (pointer:coarse)').matches) return;
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      sendMessage();
    }
  });

  $('chat-upload-btn')?.addEventListener('click', () => $('chat-file-input')?.click());
  $('chat-file-input')?.addEventListener('change', async (e) => {
    await uploadFiles(e.target.files);
    e.target.value = '';
  });

  // Ctrl+V / Cmd+V direkte billede- og fil-paste i chatfeltet
  $('chat-input')?.addEventListener('paste', async (e) => {
    const items = [...(e.clipboardData?.items || [])];
    const files = items.filter((it) => it.kind === 'file').map((it) => it.getAsFile()).filter(Boolean);
    if (files.length) {
      e.preventDefault();
      await uploadFiles(files);
    }
  });

  // Filer kan slippes hvor som helst i vinduet, når samtalen er fremme. Samtaler, der trækkes i listen, er ikke filer.
  const dropOverlay = $('chat-drop-overlay');
  const hasFiles = (e) => [...(e.dataTransfer?.types || [])].includes('Files');
  if (dropOverlay) {
    let depth = 0;
    const show = (on) => dropOverlay.classList.toggle('hidden', !on || !$('view-chat').classList.contains('active'));
    window.addEventListener('dragenter', (e) => { if (hasFiles(e)) { depth++; show(true); } });
    window.addEventListener('dragleave', (e) => { if (hasFiles(e) && --depth <= 0) { depth = 0; show(false); } });
    window.addEventListener('dragover', (e) => { if (hasFiles(e)) e.preventDefault(); });
    window.addEventListener('drop', async (e) => {
      if (!hasFiles(e)) return;
      e.preventDefault(); // ellers åbner browseren filen i stedet for appen
      depth = 0;
      const here = !dropOverlay.classList.contains('hidden');
      show(false);
      if (here) await uploadFiles(e.dataTransfer.files);
    });
  }

  // Kør når appen er logget ind eller når man klikker på Chat/Skills
  document.querySelectorAll('.nav-item').forEach((b) => {
    b.addEventListener('click', () => {
      if (b.dataset.view === 'chat') {
        populateChatProjects(chatState.activeChat?.cwd);
        if (!chatState.catalog.providers.length) bootChatModule();
      } else if (b.dataset.view === 'skills') {
        loadSkills();
      }
    });
  });

  // Auto-boot efter login (håndterer både at app-shell allerede er synlig og at den vises senere)
  let chatBooted = false;
  function ensureChatBoot() {
    if (chatBooted) return;
    chatBooted = true;
    bootChatModule();
  }
  const obs = new MutationObserver(() => {
    if (!$('app-shell')?.classList.contains('hidden')) {
      ensureChatBoot();
      obs.disconnect();
    }
  });
  if ($('app-shell')) {
    if (!$('app-shell').classList.contains('hidden')) {
      ensureChatBoot();
    } else {
      obs.observe($('app-shell'), { attributes: true, attributeFilter: ['class'] });
    }
  }


  // Sandt, når intet går tabt, hvis siden genindlæses: ingen kladder, filer, svar eller beskeder i kø i nogen samtale.
  window.__chatIdle = () => {
    const unsent = (c) => chatState.queuesByChat[c.id]?.length
      || (c.id !== chatState.activeChatId && (chatState.draftsByChat[c.id]?.trim() || chatState.attachmentsByChat[c.id]?.length));
    return !$('chat-input')?.value && !chatState.draftsByChat[HOME]?.trim() && !chatState.attachments.length && !chatState.streamingChats.size && !chatState.chats.some(unsent)
      && !uploads.size && !waits.size && !editing() && !window.__dikt?.on && !document.querySelector('.vc')
      && !(chatState.activeChatId && !window.__story.sticks()) // læser man længere oppe, ville man miste stedet
      && document.activeElement?.closest?.('.xterm') == null;
  };

  // Projekter følger de andre apps.
  let lastSlowSync = 0;
  async function slowSync() {
    if (!loggedIn() || document.hidden || Date.now() - lastSlowSync < 10000) return;
    lastSlowSync = Date.now();
    try {
      const { projects } = await api('/api/chat-projects');
      if (projects && JSON.stringify(projects) !== JSON.stringify(chatState.chatProjects)) {
        await loadChatProjects();
        renderChatThreads();
      }
    } catch {}
  }
  window.__every(slowSync, 5000, { awake: true });
  document.addEventListener('visibilitychange', slowSync);

  // Automatisk live-synk af aktiv chat, igangværende server-proces (active_run) + samtaleliste (hvert 1,5 sek)
  let syncing = false, again = false;
  const pollSoon = window.__pollSoon = () => setTimeout(() => poll(true), 60);
  // Mens siden selv får svaret, hentes kun køen, for den kan være ændret på en anden enhed.
  async function syncQueue(cid) {
    const chat = chatState.activeChat, had = chat?.queue;
    const { queue } = await api(`/api/chats/${cid}/queue`, { signal: AbortSignal.timeout(10000) });
    // Er køen ændret her imens, eller er svaret slut, er det her forældet.
    if (chatState.activeChat !== chat || chat?.queue !== had || !chatState.streamingChats.has(cid) || chatState.activeRuns[cid]?.over) return;
    if (JSON.stringify(queue) === JSON.stringify(had || [])) return;
    chat.queue = queue;
    renderQueue();
  }
  async function poll(soon) {
    if (!loggedIn() || document.hidden) return;
    if (syncing) { again ||= soon === true; return; } // bedt om midt i en runde: tag en til bagefter
    const chatView = $('view-chat');
    // I den nye opbygning er samtalelisten altid synlig og skal derfor altid holdes frisk.
    const listVisible = document.documentElement.classList.contains('shell');
    if (!chatView || (!chatView.classList.contains('active') && !listVisible)) return;
    syncing = true;
    try {
      const listData = await api(`/api/chats?have=${chatState.listSig || ''}`, { signal: AbortSignal.timeout(10000) }).catch((err) => {
        if (err instanceof TypeError || err.name === 'TimeoutError' || /HTTP 50[234]/.test(err.message)) netState(false);
        throw err;
      });
      netState(true);
      window.__seenVersion?.(listData.version);
      tellWorking(listData.working, listData.at_work, listData.watch);
      const newChats = listData.chats || chatState.chats;
      window.__husk?.list({ prefs: listData.prefs, chats: newChats });
      window.__memoryNotice?.(listData.memory);
      if (listData.chats) takeNews(newChats);
      window.__spoerg?.list(newChats);
      newChats.forEach((c) => {
        const prevCount = chatState.lastMsgCountByChat[c.id];
        if (prevCount !== undefined && c.message_count > prevCount && c.id !== chatState.activeChatId) {
          if (!c.resume) bigger.delete(c.id);
          if (window.__notifyTaskDone && !c.resume) window.__notifyTaskDone(c.title, c.id);
        }
        chatState.lastMsgCountByChat[c.id] = c.message_count;
      });
      // Samtaler, der ikke er åbne: når svaret er færdigt på serveren, sendes den næste i køen.
      let ended = false;
      newChats.forEach((c) => {
        if (c.running || c.id === chatState.activeChatId || chatState.streamingChats.has(c.id)) return;
        if (chatState.activeRuns[c.id]) ended = delete chatState.activeRuns[c.id];
      });
      const sigOf = (list) => list.map((c) => `${c.id}:${c.updated_at}:${c.message_count}:${c.running}:${c.behind}:${c.queued}:${c.doing}:${c.title}:${c.pinned}:${c.draft}:${c.unread}`).join('|');
      const prevSig = sigOf(chatState.chats);
      const nextSig = sigOf(newChats);
      if (prevSig !== nextSig || ended) {
        chatState.chats = newChats;
        const badge = $('nav-chat-count');
        if (badge) badge.textContent = newChats.length;
        renderChatThreads();
      }
      chatState.listSig = listData.sig;
      // Opdatér aktiv chat + serverens live active_run (hvis vi ikke selv ejer SSE-streamen for denne chat, fx efter F5!)
      if (chatState.streamingChats.has(chatState.activeChatId)) await syncQueue(chatState.activeChatId);
      else if (chatState.activeChatId) {
        const cid = chatState.activeChatId;
        leaveQuiet(30000);
        const sent = chatState.sendCount[cid];
        const direct = following?.cid === cid;
        const cdata = await api(chatUrl(cid, `have=${encodeURIComponent(chatState.sigs[cid] || '')}`, direct && 'following=1'), { signal: AbortSignal.timeout(10000) })
          .catch((err) => { if (err.status !== 404) throw err; return { chat: { deleted: 1, forGood: true } }; });
        // Er der sendt en besked eller åbnet en anden samtale imens, er svaret her forældet.
        if (chatState.activeChatId !== cid || chatState.streamingChats.has(cid) || chatState.sendCount[cid] !== sent) return;
        const srvRun = cdata.active_run;
        const prev = chatState.activeRuns[cid];
        let changed = false;
        if (cdata.chat?.deleted) return goneElsewhere(cid, cdata.chat.forGood);
        if (cdata.chat) {
          const was = chatState.activeChat;
          chatState.activeChat = withUnsaved(cdata.chat);
          // Skiftet model et andet sted (fx i Claude-appen): vælgeren skal vise den samme.
          if (was && cdata.chat.model && (was.model !== cdata.chat.model || was.effort !== cdata.chat.effort || wantsUltracode() !== ultraOf(cdata.chat.ultracode))) showUltracode(cdata.chat.ultracode), populateModelSelectors(cdata.chat.provider, cdata.chat.model, cdata.chat.effort);
          chatState.sigs[cid] = cdata.sig;
          keep(cid, chatState.activeChat, cdata.sig, cdata.asks);
          chatState.lastMsgCountByChat[cid] = cdata.chat.messages?.length || 0;
          changed = true;
        }
        if (!srvRun && prev) leaveQuiet(3000); // svaret er slut, men det blev aldrig sagt
        if (srvRun && direct && following?.cid !== cid) followRun(cid); // forbindelsen røg imens
        else if (srvRun && following?.cid !== cid) {
          const next = runFrom(srvRun);
          if (!prev || !!prev.external !== next.external) changed = true;
          if (prev?.external && next.external) { changed ||= prev.status !== next.status; Object.assign(prev, next); }
          else chatState.activeRuns[cid] = next;
          if (!srvRun.external) followRun(cid);
        } else if (!srvRun && prev && following?.cid !== cid) {
          delete chatState.activeRuns[cid];
          changed = true;
        }
        if (window.__kortned?.set(cid, cdata.tip)) changed = true;
        if (changed) {
          renderMessages();
          syncComposerControls();
          window.__tellSeen?.();
        }
      }
    } catch {} finally {
      syncing = false;
      if (again) { again = false; pollSoon(); }
    }
  }
  window.__every(poll, 1500, { awake: true });
  document.addEventListener('visibilitychange', () => { if (!document.hidden) { leaveQuiet(3000); poll(); } });
})();
