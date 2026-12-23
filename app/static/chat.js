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
    $('chat-stop-btn')?.classList.toggle('hidden', !mine);
    const sendBtn = $('chat-send-btn');
    if (sendBtn) sendBtn.title = busy ? 'Læg besked i kø' : 'Send';
  }

  async function api(path, opts = {}) {
    const res = await fetch(path, {
      credentials: 'same-origin',
      headers: opts.body instanceof FormData ? {} : { 'Content-Type': 'application/json', ...(opts.headers || {}) },
      ...opts,
    });
    if (res.status === 401) window.__showLogin?.();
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
  function renderInline(txt) {
    const keep = [];
    const hold = (html) => `\x01${keep.push(html) - 1}\x01`;
    let out = txt.replace(/`([^`]+)`/g, (_, c) => hold(`<code>${c}</code>`));
    out = out.replace(/\[([^\]]+)\]\((https?:\/\/(?:[^\s()\x01]|\([^\s()\x01]*\))+)\)/g, (_, t, u) => hold(`<a href="${u}" target="_blank" rel="noopener">${t}</a>`));
    out = out.replace(/https?:\/\/[^\s<\x01]+/g, (m) => {
      const url = m.replace(/(?:&(?:quot|gt|lt|#39);|[.,;:!?)\]*])+$/, '');
      return hold(`<a href="${url}" target="_blank" rel="noopener">${url}</a>`) + m.slice(url.length);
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
        out.push(`<blockquote>${q.join('<br>')}</blockquote>`); continue;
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
      out.push(`<p>${p.join('<br>')}</p>`);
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
      if (written.size > 600) written.clear();
      written.set(key, html);
    }
    return html;
  }
  renderMarkdown.forget = () => written.clear();
  window.__markdown = renderMarkdown;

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
  function agentFor(id) {
    const on = online(), one = new Set(on.map((p) => familyOf(p.id))).size === 1;
    if (!on.length || on.some((p) => p.id === id)) return id;
    if (one && (id !== 'auto' || !savedPick())) return on[0].id;
    return 'auto';
  }
  window.__agentFor = agentFor;
  const canAnswer = () => {
    const p = chatState.catalog.providers.find((x) => x.id === $('chat-provider').value);
    return !p || (p.id === 'auto' ? online().length > 0 : p.connected !== false);
  };

  const EFFORT_LABELS = {
    low: 'Low',
    medium: 'Medium',
    high: 'High',
    xhigh: 'XHigh',
    max: 'Max',
    ultra: 'Ultra',
    persistent: 'Persistent',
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

  function populateModelSelectors(selectedProvider, selectedModel, selectedEffort) {
    const pSel = $('chat-provider');
    const mSel = $('chat-model');
    if (!pSel || !mSel || !chatState.catalog.providers.length) return;

    pSel.innerHTML = chatState.catalog.providers.map((p) =>
      `<option value="${esc(p.id)}">${esc(providerName(p))}</option>`
    ).join('');
    const prov = providerInfo(selectedProvider || pSel.value);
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
  const FAMILIES = [['claude', 'Claude'], ['codex', 'ChatGPT'], ['agy', 'Gemini'], ['ollama', 'Ollama']];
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
  async function loadChats() {
    const data = await api('/api/chats');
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
    const data = await api('/api/chat-projects');
    chatState.chatProjects = data.projects || [];
    const sel = $('chat-project-sel');
    if (sel) {
      const picked = chatState.activeChat ? chatState.activeChat.project_id || '' : sel.value; // forsidens valg bliver stående
      sel.innerHTML = '<option value="">Uden projekt</option>' + chatState.chatProjects.map((p) =>
        `<option value="${esc(p.id)}">${esc(p.name)}</option>`
      ).join('');
      sel.value = chatState.chatProjects.some((p) => p.id === picked) ? picked : '';
    }
    renderChatThreads();
  }

  function shortProvTag(provId) {
    if (provId === 'claude-primary') return { label: 'Claude', color: '#d97757' };
    if (provId === 'claude-secondary') return { label: 'Claude 2', color: '#c084fc' };
    if (provId === 'codex') return { label: 'GPT', color: '#10a37f' };
    if (provId === 'codex-2') return { label: 'GPT 2', color: '#14b8a6' };
    if (provId === 'agy') return { label: 'Agy', color: '#6a9bcc' };
    if (provId === 'ollama') return { label: 'Ollama', color: '#a19e94' };
    return { label: provId || 'AI', color: '#a19e94' };
  }

  function renderThreadItem(c) {
    const p = providerInfo(c.by);
    const tag = shortProvTag(c.by);
    if (c.surface === 'chat') tag.label = `${tag.label === 'Agy' ? 'Gemini' : tag.label} · chat`;
    const isUnread = chatState.unreadChatIds.has(c.id) && c.id !== chatState.activeChatId;
    const isRun = !!c.running || isChatBusy(c.id);
    const qLen = queueLength(c);
    const draft = c.id !== chatState.activeChatId && window.__husk?.draftOf(c);
    const badgeDot = isRun
      ? '<span class="running-dot" title="Arbejder på svar..."></span>'
      : (isUnread ? '<span class="unread-dot" title="Nyt svar klar!"></span>' : '');
    return `
      <div class="chat-thread-item ${c.id === chatState.activeChatId ? 'active' : ''}"
           draggable="true"
           ondragstart="window.__dragChat(event, '${esc(c.id)}')"
           oncontextmenu="window.__chatCtxMenu(event, '${esc(c.id)}')"
           onclick="window.__openChat('${esc(c.id)}')">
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
        <button class="chat-thread-del" onclick="event.stopPropagation(); window.__deleteChat('${esc(c.id)}')" title="Slet">✕</button>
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

  function renderChatThreads() {
    const el = $('chat-thread-list');
    if (!el) return;
    const filtered = chatState.chats.filter(matchesThreadFilter);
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
          ? `<button type="button" class="proj-more-btn" onclick="window.__collapseProjMore('${esc(g.id)}')">▴ Vis færre</button>`
          : `<button type="button" class="proj-more-btn" onclick="window.__expandProjMore('${esc(g.id)}')">▾ Vis flere (${hiddenCount} mere)</button>`)
        : '';
      return `
        <div class="proj-group ${isCol ? 'collapsed' : ''}" data-proj="${esc(g.id)}" style="--proj-color:${esc(g.color)};">
          <div class="proj-group-head"
               ${g.id ? `draggable="true" ondragstart="window.__dragProj(event, '${esc(g.id)}')" ondragend="window.__dragProjEnd()"` : ''}
               onclick="window.__toggleProjGroup('${esc(g.id)}')"
               ${g.id ? `oncontextmenu="window.__projCtxMenu(event, '${esc(g.id)}')"` : ''}
               ondragover="window.__projDragOver(event, '${esc(g.id)}', this)"
               ondragleave="this.classList.remove('drag-over', 'proj-drop-before')"
               ondrop="window.__dropOnProjHead(event, '${esc(g.id)}', this)">
            ${g.id ? '<span class="proj-drag-grip" title="Træk for at ændre rækkefølge">⋮⋮</span>' : ''}
            <span class="proj-arrow">${isCol ? '▸' : '▾'}</span>
            <span class="proj-icon">${esc(g.icon)}</span>
            <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${esc(g.name)}</span>
            <span class="proj-group-count">${items.length}</span>
            ${g.id ? `<button class="proj-group-add" onclick="event.stopPropagation(); window.__newChatInProj('${esc(g.id)}')" title="Ny opgave i ${esc(g.name)}">+</button>` : ''}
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
    const id = await reuseOrCreateChat({ provider, model, effort, mode, cwd, project_id: projId, surface });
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

  async function openChat(cid, isLatest, auto) {
    chatState.unreadChatIds.delete(cid);
    const data = await api(`/api/chats/${cid}`);
    if (!isLatest()) return;
    leaveRun(cid);
    chatState.sigs[cid] = data.sig;
    const prevCid = chatState.activeChatId;
    // Fra forsiden til en ny, tom samtale følger teksten med. Ellers bliver den på forsiden.
    const own = chatState.draftsByChat[cid];
    const from = prevCid || (atHome && (data.chat.messages?.length || own) ? HOME : '');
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
      populateModelSelectors(data.chat.provider, data.chat.model, data.chat.effort);
      populateChatProjects(data.chat.cwd);
      if ($('chat-mode')) $('chat-mode').value = data.chat.mode || 'auto';
      if ($('chat-project-sel')) $('chat-project-sel').value = data.chat.project_id || '';
    }
    renderChatThreads();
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
  function useHomePick() {
    const pick = savedPick() || chatState.chats[0];
    if (!pick || !chatState.catalog.providers.length) return;
    showSurface(pick.surface);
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
    delete chatState.queuesByChat[cid];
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
    const id = await reuseOrCreateChat({ provider, model, effort, mode, project_id, cwd, surface }, atHome);
    await loadChats();
    await window.__openChat(id);
    $('chat-input')?.focus();
    return id;
  }

  function renderMessages() {
    const box = $('chat-messages');
    if (!box) return;
    const activeRun = chatState.activeChatId ? chatState.activeRuns[chatState.activeChatId] : null;
    const waiting = getChatQueue(chatState.activeChatId);
    if ((!chatState.activeChat || !chatState.activeChat.messages.length) && !activeRun && !waiting.length) {
      if (window.__home) { window.__home(box); return; }
      box.innerHTML = `
        <div class="chat-empty">
          <div class="brand-badge">AI CLI HUB · CLAUDE · GPT · ANTIGRAVITY</div>
          <h2>Hvad skal vi lave i dag?</h2>
          <p>Skift frit mellem alle dine modeller og udbydere i samme samtale — eller skriv <code>/</code> for at aktivere en skill.</p>
          <div class="starter-grid">
            <button type="button" class="starter-card" onclick="window.__useStarter('/ha Tjek status på mit Home Assistant-system og fortæl hvis noget kræver opmærksomhed.')">
              <div class="starter-card-title">🏠 Home Assistant-tjek</div>
              <div class="starter-card-sub">Status på entiteter, logs og automationer</div>
            </button>
            <button type="button" class="starter-card" onclick="window.__useStarter('/plan Jeg vil bygge en ny funktion — lad os lægge en skarp plan først.')">
              <div class="starter-card-title">📋 Planlæg ny opgave</div>
              <div class="starter-card-sub">Trin-for-trin arkitektur før vi koder</div>
            </button>
            <button type="button" class="starter-card" onclick="window.__useStarter('/review Gennemgå de seneste git-ændringer i dette projekt for fejl og forbedringer.')">
              <div class="starter-card-title">🔍 Code Review</div>
              <div class="starter-card-sub">Find bugs, sikkerhed og edge cases</div>
            </button>
            <button type="button" class="starter-card" onclick="window.__useStarter('/debug Hjælp mig med at finde rodårsagen til en fejl.')">
              <div class="starter-card-title">🐛 Fejlfinding</div>
              <div class="starter-card-sub">Systematisk diagnose via logs og test</div>
            </button>
          </div>
        </div>
      `;
      return;
    }
    if (box.querySelector('.chat-empty')) box.replaceChildren();
    window.__story.paint(window.__story.rows(chatState.activeChat?.messages || [], {
      run: activeRun, queue: waiting, info: providerInfo, cwd: chatState.chats.find((c) => c.id === chatState.activeChatId)?.cwd || '', surface: chatState.activeChat?.surface,
    }));
  }
  window.__repaint = () => renderMessages();
  window.__modelName = (pid, id) => {
    const m = modelsFor(providerInfo(pid) || {}).find((x) => x.id === id || x.id?.replace(/\[.*\]$/, '') === id || x.id === id.replace(/-(low|medium|high)$/, ''));
    return (m?.label || id).replace(/^Claude (?=.)/, '').replace(/^claude-([a-z]+)-(\d+)-(\d+).*$/, (_, n, a, b) => `${n[0].toUpperCase()}${n.slice(1)} ${a}.${b}`);
  };

  function renderQueue() {
    if (chatState.activeChatId) renderMessages();
  }

  // Lægger en besked i køen i hubben. Den sendes derfra, også hvis siden bliver lukket.
  async function enqueue(cid, payload, first = false) {
    const id = payload.messageId || `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 12)}`;
    const local = { ...payload, id, pending: true };
    (chatState.queuesByChat[cid] ||= [])[first ? 'unshift' : 'push'](local);
    renderQueue();
    renderChatThreads();
    const { chatId, messageId, ...body } = payload;
    for (let wait = 1000; ; wait = Math.min(wait * 1.5, 8000)) {
      try {
        const { queue } = await api(`/api/chats/${cid}/queue${first ? '?first=true' : ''}`, { method: 'POST', body: JSON.stringify({ ...body, message_id: id }), signal: AbortSignal.timeout(10000) });
        if (chatState.activeChat?.id === cid) chatState.activeChat.queue = queue;
        break;
      } catch (err) {
        if (!(err instanceof TypeError) && err.name !== 'TimeoutError' && !/HTTP 50[234]/.test(err.message)) {
          giveBack(cid, payload);
          alert(`Beskeden blev ikke lagt i kø: ${err.message}`);
          break;
        }
        await new Promise((ok) => setTimeout(ok, wait));
      }
    }
    chatState.queuesByChat[cid] = (chatState.queuesByChat[cid] || []).filter((q) => q !== local);
    renderQueue();
    renderChatThreads();
    return id;
  }

  // Lægger en besked tilbage i skrivefeltet foran det, der ellers er skrevet.
  function giveBack(cid, item) {
    if (item.panel) window.__raad?.use(item.panel, cid);
    const both = (now) => [item.prompt, now].filter((t) => t && t.trim()).join('\n\n');
    const input = $('chat-input');
    if ((!cid || (window.__draftKey() || cid) === cid) && input) {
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
    const list = chatState.activeChat?.queue || [];
    try {
      if (what === 'now') {
        const item = list.find((q) => q.id === id);
        if (item) { item.now = true; delete item.error; renderQueue(); }
        await api(`/api/chats/${cid}/queue/${id}/now`, { method: 'POST' });
      } else {
        const { item } = await api(`/api/chats/${cid}/queue/${id}`, { method: 'DELETE' });
        if (chatState.activeChat?.id === cid) chatState.activeChat.queue = list.filter((q) => q.id !== id);
        if (what === 'edit') { giveBack(cid, item); $('chat-input')?.focus(); }
      }
    } catch (err) {
      if (!/allerede sendt/.test(err.message)) alert(err.message);
    }
    renderQueue();
    pollSoon();
  };

  // Venter på de filer, der er ved at blive hentet ind, så de kommer med beskeden. Falsk: den skal ikke sendes alligevel.
  const uploads = new Set();
  const waits = new Set(); // beskeder, der venter på deres filer: samtale, tekst og rettelse, da der blev trykket send
  const editing = () => window.__actions?.editing || null;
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
    if (typeof stopVoiceRecording === 'function') stopVoiceRecording(true);
    const input = $('chat-input');
    if (!input.value.trim() || asking) return;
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
    const prompt = want.text;
    if (asking) return;
    // Feltet følger først med, når samtalen er hentet. Indtil da hører teksten til den forrige samtale eller forsiden.
    if (!spoken && opening && opening.cid !== chatState.activeChatId && window.__draftKey()) { window.__ui.toast('Samtalen hentes stadig. Prøv igen om lidt.'); return; }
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
      alert(err.message);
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
      spoken,
    };

    chatState.draftsByChat[targetChatId] = '';
    chatState.attachmentsByChat[targetChatId] = [];
    renderAttachments();
    hideSlashMenu();

    // Rettes en tidligere besked, sendes den som et nyt forsøg eller i en gren.
    if (window.__actions?.editing) {
      try { payload = await window.__actions.resend(payload); } catch (err) { giveBack(targetChatId, payload); alert(err.message); return; }
    }

    if (!spoken && !payload.variant && payload.chatId === targetChatId) payload.panel = fromHome ? home : window.__raad?.take(targetChatId);

    if (isChatBusy(payload.chatId)) {
      const id = await enqueue(targetChatId, payload, forceNow);
      if (forceNow) await api(`/api/chats/${targetChatId}/queue/${id}/now`, { method: 'POST' }).catch(() => {});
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

    const { prompt, provider, model, effort, mode, cwd, skill_ids, attachments, surface: sf, variant, panel, spoken, pick } = payload;
    // Beskedens eget nummer. Sendes den igen, efter at forbindelsen har været væk, kan hubben se, at den allerede har den.
    const messageId = payload.messageId || `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 12)}`;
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
    let lost = false;
    let ended = false; // svaret er kommet helt i hus
    let busy = false; // hubben er i gang med et andet svar i samtalen
    let refused = '';
    let lastByte = Date.now();
    // Kommer der intet i et stykke tid, kan forbindelsen være død (fx telefon i dvale). Svaret laves på serveren
    // og hentes så med den almindelige synkronisering i stedet.
    const quiet = setInterval(async () => {
      if (document.hidden || Date.now() - lastByte < 30000) return;
      try {
        await api(`/api/chats/${runChatId}`, { signal: AbortSignal.timeout(8000) });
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
        body: JSON.stringify({ message_id: messageId, prompt, provider, model, effort, mode, surface: sf, cwd, skill_ids, attachments, panel, spoken, pick, variant: variant && { of: variant.of, alt: variant.alt, kind: variant.kind, from: variant.from } }),
        signal: ac.signal,
      });
      if (!res.ok) {
        // 502-504 kommer fra en mellemstation, når hubben er ved at starte. 401 er et udløbet login. Begge går over igen.
        if ([401, 502, 503, 504].includes(res.status)) throw new TypeError(`HTTP ${res.status}`);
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
          if (applyEvent(runObj, ev)) {
            syncLiveDom();
          } else if (ev.type === 'received') {
            lost = true;
          } else if (ev.type === 'error' && ev.code === 'busy') {
            busy = true;
          } else if (ev.type === 'error' && (ev.code === 'refused' || ev.code === 'gone')) {
            refused = ev.message;
          } else if (ev.type === 'error') {
            addText(runObj, `\n\n⚠️ ${ev.message}`);
            syncLiveDom();
          } else if (ev.type === 'done') {
            runObj.over = true;
            if (chatState.activeChatId === runChatId) await window.__story.finish();
            delete chatState.activeRuns[runChatId];
            if (window.__notifyTaskDone) window.__notifyTaskDone(ev.title || chatState.activeChat?.title, runChatId);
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
    const resend = lost && !(await waitForServerCopy(runChatId, ac, messageId));
    if (lost && !resend) {
      // Serveren har beskeden og arbejder videre. Synkroniseringen viser svaret og sender køen bagefter.
      chatState.streamingChats.delete(runChatId);
      if (chatState.abortByChat[runChatId] === ac) delete chatState.abortByChat[runChatId];
      syncComposerControls();
      renderChatThreads();
      return;
    }
    if (resend) {
      takeBack();
      await sendMessagePayload({ ...payload, chatId: runChatId, messageId });
      return;
    }
    {
      // Sluttede uden et færdigt svar (stoppet eller fejl): hent det, hubben nåede at gemme.
      const cutOff = delete chatState.activeRuns[runChatId] && !busy && !refused;
      if (cutOff && chatState.activeChatId === runChatId && !ended) await window.__openChat(runChatId, true).catch(() => {});
      chatState.streamingChats.delete(runChatId);
      if (chatState.abortByChat[runChatId] === ac) {
        delete chatState.abortByChat[runChatId];
      }
      syncComposerControls();
      renderChatThreads();
      if (busy || refused) {
        // Beskeden blev ikke modtaget. Læg den tilbage, så den ikke går tabt.
        takeBack();
        // Afvist: tilbage i feltet. Optaget af et andet svar: i køen. Et nyt svar på et gammelt spørgsmål kan man bare bede om igen.
        if (variant && busy) refused = 'Der er et andet svar i gang. Prøv igen, når det er færdigt.';
        if (variant && variant.kind !== 'edit') {} else if (refused) giveBack(runChatId, payload);
        else await enqueue(runChatId, { ...payload, messageId }, true);
        if (chatState.activeChatId === runChatId) renderMessages();
        renderQueue();
        renderChatThreads();
        if (refused) alert(`Beskeden blev ikke sendt: ${refused}`);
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
    startedAt: (r.started_at || (Date.now() / 1000)) * 1000, status: r.status === 'Analyserer opgave...' ? 'Tænker' : r.status || 'Arbejder', thinking: r.thinking || '',
    parts: r.parts?.length ? r.parts : (r.partial_text ? [{ t: 'text', text: r.partial_text }] : []), instant: true,
  });

  // Følger et svar, som siden ikke selv har sendt: fra køen, fra en anden enhed eller fra før siden blev åbnet.
  let following = null;
  async function followRun(cid) {
    if (following?.cid === cid || chatState.streamingChats.has(cid)) return;
    following?.ac.abort();
    const mine = following = { cid, ac: new AbortController(), heard: Date.now() };
    let run = null;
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
          if (!chunk.startsWith('data:')) continue;
          const ev = JSON.parse(chunk.slice(5));
          if (ev.type === 'snapshot') {
            run = chatState.activeRuns[cid] = Object.assign(chatState.activeRuns[cid] || {}, runFrom(ev.run));
            syncLive(cid, run);
          } else if (run && applyEvent(run, ev)) syncLive(cid, run);
        }
      }
      if (following === mine && chatState.activeChatId === cid) await window.__story.finish();
    } catch {} finally {
      if (following === mine) following = null;
      mine.ac.abort();
    }
    if (run && chatState.activeChatId === cid && !mine.left) {
      delete chatState.activeRuns[cid];
      await window.__openChat(cid, true).catch(pollSoon);
    }
  }
  function leaveRun(cid) {
    if (following && following.cid !== cid) { following.left = true; following.ac.abort(); following = null; }
  }

  // Forbindelsen til svaret kan være gået i stå uden at sige det (fx telefon i dvale). Så slippes den, og poll henter det hele igen.
  const leaveQuiet = (ms) => { if (following && Date.now() - following.heard > ms) leaveRun(''); };

  // Venter, til hubben svarer igen, og fortæller, om beskeden nåede frem. Så sendes den hverken to gange eller slet ikke.
  async function waitForServerCopy(chatId, ac, messageId) {
    for (let wait = 1000; ; wait = Math.min(wait * 1.5, 8000)) {
      try {
        const { chat } = await api(`/api/chats/${chatId}`, { signal: AbortSignal.timeout(8000) });
        return Boolean(ac.userStopped || (chat?.received_ids || []).includes(messageId));
      } catch (err) {
        if (ac.userStopped || /findes ikke|ikke fundet|HTTP 404/i.test(err.message)) return true;
      }
      await new Promise((r) => setTimeout(r, wait));
    }
  }

  // Besked øverst, når hubben ikke kan nås. Siden prøver selv igen hele tiden.
  let netFails = 0;
  function netState(ok) {
    netFails = ok ? 0 : netFails + 1;
    let bar = $('net-lost');
    if (netFails >= 2 && !bar) {
      bar = document.createElement('div');
      bar.id = 'net-lost';
      bar.setAttribute('role', 'status');
      bar.textContent = 'Ingen forbindelse til hubben. Prøver igen …';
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
      surface, cwd: $('chat-cwd').value, skill_ids: [], attachments: [], pick: window.__actions?.shown(chatState.activeChatId), ...over,
    };
    return isChatBusy(payload.chatId) ? enqueue(payload.chatId, payload) : sendMessagePayload(payload);
  };
  window.__chatBusy = () => isChatBusy(chatState.activeChatId);
  window.__fillInput = (item) => giveBack(chatState.activeChatId, item);

  // Fortsætter efter et svar, der blev afbrudt. Det sker kun, når man selv trykker.
  window.__continue = () => {
    if (chatState.activeChatId && !window.__chatBusy()) window.__send({ prompt: 'Fortsæt, hvor du slap.' });
  };

  async function stopMessage(targetChatId) {
    const cid = (typeof targetChatId === 'string' && targetChatId) ? targetChatId : chatState.activeChatId;
    if (cid) {
      await api(`/api/chats/${cid}/cancel`, { method: 'POST' }).catch(() => {});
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
      <button type="button" class="skill-chip ${chatState.selectedSkillIds.has(s.id) ? 'active' : ''}" onclick="window.__toggleChatSkill('${esc(s.id)}')" title="${esc(s.description)}">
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
      <button type="button" class="slash-item" onclick="window.__pickSlash('${esc(s.slug)}')">
        <span><strong>/${esc(s.slug)}</strong> · ${esc(s.name)}</span>
        <span class="muted">${esc(s.description).slice(0, 45)}</span>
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

  function renderAttachments() {
    const bar = $('chat-att-bar');
    if (!bar) return;
    bar.classList.toggle('hidden', !chatState.attachments.length);
    bar.innerHTML = chatState.attachments.map((a, i) => `
      <div class="att-chip">
        ${a.is_image && a.url ? `<img src="${esc(a.url)}" alt="${esc(a.name)}" onclick="window.__openLightbox('${esc(a.url)}')" />` : '<span style="font-size:18px;">📄</span>'}
        <div class="att-chip-info">
          <span class="att-chip-name" title="${esc(a.name)}">${esc(a.name)}</span>
          <span class="att-chip-size">${fmtBytes(a.size)}</span>
        </div>
        <button type="button" class="chat-thread-del" onclick="window.__rmAtt(${i})" title="Fjern">✕</button>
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
      alert(`Filen kom ikke med: ${err.message}`);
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
      if (onPhone() && !inUse(saved)) window.__closeChat();
      else await window.__openChat((saved || chatState.chats[0]).id, true);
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
    showSurface(next);
    populateModelSelectors($('chat-provider').value, $('chat-model').value, $('chat-effort').value);
    const settings = { surface, provider: $('chat-provider').value, model: $('chat-model').value, effort: $('chat-effort').value };
    if (chatState.activeChat) Object.assign(chatState.activeChat, settings);
    if (chatState.activeChatId) {
      api(`/api/chats/${chatState.activeChatId}`, { method: 'PATCH', body: JSON.stringify(settings) }).then(loadChats).catch(() => {});
    }
    if (!e.target.closest('.sh-choices')) $('chat-input')?.focus(); // ellers dækker telefonens tastatur valgene
  });

  $('chat-mode')?.addEventListener('change', () => {
    if (chatState.activeChatId) {
      api(`/api/chats/${chatState.activeChatId}`, {
        method: 'PATCH',
        body: JSON.stringify({ mode: $('chat-mode').value }),
      }).catch(() => {});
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

  function showCtxMenu(x, y, html) {
    const m = $('chat-ctx-menu');
    if (!m) return;
    m.innerHTML = html;
    m.classList.remove('hidden');
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    const rect = m.getBoundingClientRect();
    const left = Math.max(8, Math.min(x, vw - rect.width - 8));
    const top = Math.max(8, Math.min(y, vh - rect.height - 8));
    m.style.left = `${left}px`;
    m.style.top = `${top}px`;
  }

  document.addEventListener('click', hideCtxMenu);
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape') hideCtxMenu(); });
  window.addEventListener('blur', hideCtxMenu);

  window.__renameChat = (cid) => {
    hideCtxMenu();
    const c = chatState.chats.find((x) => x.id === cid) || (chatState.activeChatId === cid ? chatState.activeChat : null);
    if ($('rc-id')) $('rc-id').value = cid;
    if ($('rc-title')) $('rc-title').value = c?.title || '';
    $('rename-chat-modal')?.classList.remove('hidden');
    setTimeout(() => {
      $('rc-title')?.focus();
      $('rc-title')?.select();
    }, 30);
  };

  $('rename-chat-close')?.addEventListener('click', () => $('rename-chat-modal')?.classList.add('hidden'));
  $('rename-chat-cancel')?.addEventListener('click', () => $('rename-chat-modal')?.classList.add('hidden'));
  $('rename-chat-form')?.addEventListener('submit', async (e) => {
    e.preventDefault();
    const cid = $('rc-id')?.value;
    const next = ($('rc-title')?.value || '').trim();
    if (!cid || !next) return;
    $('rename-chat-modal')?.classList.add('hidden');
    await api(`/api/chats/${cid}`, {
      method: 'PATCH',
      body: JSON.stringify({ title: next }),
    });
    if (chatState.activeChatId === cid && chatState.activeChat) {
      chatState.activeChat.title = next;
    }
    await loadChats();
  });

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

  window.__editProj = (pid) => {
    hideCtxMenu();
    const p = chatState.chatProjects.find((x) => x.id === pid);
    if (!p) return;
    if ($('proj-modal-title')) $('proj-modal-title').textContent = 'Redigér Projekt';
    if ($('pm-id')) $('pm-id').value = p.id;
    $('pm-apps-row')?.classList.add('hidden');
    if ($('pm-msg')) $('pm-msg').textContent = '';
    if ($('pm-name')) $('pm-name').value = p.name || '';
    if ($('pm-icon')) $('pm-icon').value = p.icon || '📁';
    if ($('pm-cwd')) $('pm-cwd').value = p.cwd || '/home/aihub/projects';
    if ($('pm-instr')) $('pm-instr').value = p.instructions || '';
    $('proj-modal')?.classList.remove('hidden');
    $('pm-name')?.focus();
  };

  window.__deleteProj = async (pid) => {
    hideCtxMenu();
    const p = chatState.chatProjects.find((x) => x.id === pid);
    if (!confirm(`Slet projektet "${p?.name || pid}"? Samtalerne i projektet flyttes til "Uden projekt" og slettes ikke.`)) return;
    await api(`/api/chat-projects/${pid}`, { method: 'DELETE' });
    await Promise.all([loadChatProjects(), loadChats()]);
  };

  window.__chatCtxMenu = (ev, cid) => {
    ev.preventDefault();
    ev.stopPropagation();
    const c = chatState.chats.find((x) => x.id === cid);
    const curProj = c?.project_id || '';
    const projBtns = [
      ...chatState.chatProjects.map((p) => `
        <button type="button" class="ctx-item" onclick="window.__moveChatToProj('${esc(cid)}', '${esc(p.id)}')">
          <span>${esc(p.icon || '📁')}</span>
          <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${esc(p.name)}${curProj === p.id ? ' ✓' : ''}</span>
        </button>
      `),
      `<button type="button" class="ctx-item" onclick="window.__moveChatToProj('${esc(cid)}', '')"><span>💬</span><span>Uden projekt${curProj === '' ? ' ✓' : ''}</span></button>`,
    ].join('');
    showCtxMenu(ev.clientX, ev.clientY, `
      ${/^https:\/\/claude\.ai\//.test(c?.app_url || '') ? `<a class="ctx-item" href="${esc(c.app_url)}" target="_blank" rel="noopener"><span>↗</span><span>Åbn i Claude-appen</span></a>` : ''}
      <button type="button" class="ctx-item" onclick="window.__pages?.pin('${esc(cid)}', ${!c?.pinned})"><span>📌</span><span>${c?.pinned ? 'Frigør' : 'Fastgør'} samtale</span></button>
      <button type="button" class="ctx-item" onclick="window.__renameChat('${esc(cid)}')"><span>✏️</span><span>Omdøb samtale</span></button>
      <button type="button" class="ctx-item" onclick="window.open('/api/chats/${esc(cid)}/export', '_blank')"><span>💾</span><span>Eksportér (Markdown)</span></button>
      <div class="ctx-sep"></div>
      <div class="ctx-label">Flyt til projekt</div>
      ${projBtns}
      <div class="ctx-sep"></div>
      <button type="button" class="ctx-item danger" onclick="window.__deleteChat('${esc(cid)}')"><span>🗑️</span><span>Slet samtale</span></button>
    `);
  };

  window.__projCtxMenu = (ev, pid) => {
    ev.preventDefault();
    ev.stopPropagation();
    showCtxMenu(ev.clientX, ev.clientY, `
      <button type="button" class="ctx-item" onclick="window.__newChatInProj('${esc(pid)}')"><span>➕</span><span>Ny opgave i projekt</span></button>
      <button type="button" class="ctx-item" onclick="window.__editProj('${esc(pid)}')"><span>✏️</span><span>Omdøb / redigér projekt</span></button>
      <div class="ctx-sep"></div>
      <button type="button" class="ctx-item danger" onclick="window.__deleteProj('${esc(pid)}')"><span>🗑️</span><span>Slet projekt</span></button>
    `);
  };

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

  $('chat-new-proj-btn')?.addEventListener('click', () => {
    if ($('proj-modal-title')) $('proj-modal-title').textContent = 'Nyt Projekt / Arbejdsområde';
    if ($('pm-id')) $('pm-id').value = '';
    $('pm-apps-row')?.classList.remove('hidden');
    if ($('pm-apps')) $('pm-apps').checked = true;
    if ($('pm-msg')) $('pm-msg').textContent = '';
    if ($('pm-name')) $('pm-name').value = '';
    if ($('pm-icon')) $('pm-icon').value = '📁';
    if ($('pm-instr')) $('pm-instr').value = '';
    $('proj-modal')?.classList.remove('hidden');
    $('pm-name')?.focus();
  });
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
  $('proj-modal-close')?.addEventListener('click', () => $('proj-modal')?.classList.add('hidden'));
  $('proj-modal-form')?.addEventListener('submit', async (e) => {
    e.preventDefault();
    try {
      await api('/api/chat-projects', {
        method: 'POST',
        body: JSON.stringify({
          id: $('pm-id')?.value || null,
          name: $('pm-name').value.trim(),
          icon: $('pm-icon').value.trim() || '📁',
          cwd: $('pm-cwd').value.trim() || '/home/aihub/projects',
          instructions: $('pm-instr').value.trim(),
          in_apps: !!$('pm-apps')?.checked && !$('pm-id')?.value,
        }),
      });
    } catch (err) {
      if ($('pm-msg')) $('pm-msg').textContent = err.message || 'Projektet kunne ikke gemmes.';
      return;
    }
    if ($('pm-id')) $('pm-id').value = '';
    $('pm-name').value = '';
    $('pm-instr').value = '';
    $('proj-modal')?.classList.add('hidden');
    await loadChatProjects();
  });

  $('chat-provider')?.addEventListener('change', () => {
    populateModelSelectors($('chat-provider').value, null, $('chat-effort').value);
    if (chatState.activeChat) {
      chatState.activeChat.provider = $('chat-provider').value;
      chatState.activeChat.model = $('chat-model').value;
      chatState.activeChat.effort = $('chat-effort').value;
    }
    if (chatState.activeChatId) {
      api(`/api/chats/${chatState.activeChatId}`, {
        method: 'PATCH',
        body: JSON.stringify({
          provider: $('chat-provider').value,
          model: $('chat-model').value,
          effort: $('chat-effort').value,
        }),
      }).catch(() => {});
    }
  });

  $('chat-model')?.addEventListener('change', () => {
    const prov = providerInfo($('chat-provider')?.value);
    syncEffortSelector(prov, $('chat-model').value, $('chat-effort')?.value);
    if (chatState.activeChat) {
      chatState.activeChat.model = $('chat-model').value;
      chatState.activeChat.effort = $('chat-effort').value;
    }
    if (chatState.activeChatId) {
      api(`/api/chats/${chatState.activeChatId}`, {
        method: 'PATCH',
        body: JSON.stringify({
          model: $('chat-model').value,
          effort: $('chat-effort').value,
        }),
      }).catch(() => {});
    }
  });

  $('chat-effort')?.addEventListener('change', () => {
    if (chatState.activeChat) {
      chatState.activeChat.effort = $('chat-effort').value;
    }
    if (chatState.activeChatId) {
      api(`/api/chats/${chatState.activeChatId}`, {
        method: 'PATCH',
        body: JSON.stringify({ effort: $('chat-effort').value }),
      }).catch(() => {});
    }
  });

  $('chat-cwd')?.addEventListener('change', () => {
    if (chatState.activeChatId) {
      api(`/api/chats/${chatState.activeChatId}`, {
        method: 'PATCH',
        body: JSON.stringify({ cwd: $('chat-cwd').value }),
      }).catch(() => {});
    }
  });

  $('chat-open-term-btn')?.addEventListener('click', () => {
    const preset = $('chat-provider').value || 'claude-primary';
    const cwd = $('chat-cwd').value || '/home/aihub/projects';
    if (window.__openProj) window.__openProj(preset, cwd);
  });

  $('chat-input')?.addEventListener('input', updateSlashMenu);
  $('chat-input')?.addEventListener('keydown', (e) => {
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

  // Stemme-diktering (MediaRecorder -> lokal Whisper på serveren; virker i Mac-app, Chrome, Safari og mobil!)
  function showVoiceNotice(msg, ms = 6000) {
    let el = $('voice-notice');
    if (!el) {
      el = document.createElement('div');
      el.id = 'voice-notice';
      el.style.cssText = 'position:fixed;bottom:84px;right:22px;max-width:380px;z-index:1300;background:var(--panel);color:var(--text);border:1px solid var(--border-2);border-radius:12px;padding:10px 14px;font-size:12.5px;line-height:1.45;box-shadow:0 12px 32px var(--shadow-c);';
      document.body.appendChild(el);
    }
    el.innerHTML = msg;
    el.classList.remove('hidden');
    clearTimeout(el._t);
    if (ms > 0) el._t = setTimeout(() => el.classList.add('hidden'), ms);
  }

  function hideVoiceNotice() {
    $('voice-notice')?.classList.add('hidden');
  }

  const voiceIdleIcon = () => window.__voiceIcon || '🎤';
  const setVoiceIcon = (btn) => { btn.innerHTML = voiceIdleIcon(); };
  let voiceRecorder = null;
  let voiceStream = null;
  let voiceChunks = [];
  let voiceLiveTimer = null;
  let voiceTickTimer = null;
  let voiceStartedAt = 0;
  let voiceBaseText = '';
  let voiceBusy = false;
  let voiceDiscardOnStop = false;
  let voiceSessionSeq = 0;

  function stopVoiceRecording(discard = false) {
    clearInterval(voiceLiveTimer);
    clearInterval(voiceTickTimer);
    voiceLiveTimer = null;
    voiceTickTimer = null;
    if (discard) {
      voiceSessionSeq++;
      voiceDiscardOnStop = true;
      voiceChunks = [];
      hideVoiceNotice();
    }
    if (voiceRecorder && voiceRecorder.state === 'recording') {
      try { voiceRecorder.stop(); } catch {}
    } else if (voiceStream) {
      voiceStream.getTracks().forEach((t) => t.stop());
      voiceStream = null;
    }
    const btn = $('chat-voice-btn');
    if (btn && discard) {
      btn.disabled = false;
      setVoiceIcon(btn);
      btn.style.background = '';
      btn.style.borderColor = '';
    }
  }

  async function transcribeCurrentVoiceChunks(mime, isFinal, mySeq) {
    if (!voiceChunks.length || voiceDiscardOnStop || mySeq !== voiceSessionSeq) return;
    if (!isFinal && voiceBusy) return;
    voiceBusy = true;
    try {
      const blob = new Blob(voiceChunks, { type: mime });
      if (blob.size < 400) return;
      const ext = mime.includes('mp4') ? 'm4a' : (mime.includes('ogg') ? 'ogg' : 'webm');
      const fd = new FormData();
      fd.append('file', blob, `voice.${ext}`);
      const res = await api('/api/voice/transcribe?language=da', { method: 'POST', body: fd });
      if (voiceDiscardOnStop || mySeq !== voiceSessionSeq) return;
      const txt = (res.text || '').trim();
      const inp = $('chat-input');
      if (txt && inp) {
        const prefix = voiceBaseText ? voiceBaseText + ' ' : '';
        inp.value = (prefix + txt).trimStart();
        inp.dispatchEvent(new Event('input', { bubbles: true })); // så feltet folder sig ud
        inp.scrollTop = inp.scrollHeight;
      } else if (isFinal && !txt) {
        showVoiceNotice('🎤 Ingen tale genkendt — prøv at tale lidt tættere på mikrofonen.', 3500);
      }
    } catch (err) {
      if (isFinal && !voiceDiscardOnStop && mySeq === voiceSessionSeq) {
        showVoiceNotice(`🎤 Fejl ved transskription: ${esc(err.message)}`, 6000);
      }
    } finally {
      voiceBusy = false;
    }
  }

  $('chat-voice-btn')?.addEventListener('click', async () => {
    const btn = $('chat-voice-btn');
    const inp = $('chat-input');

    // Stop igangværende optagelse og kør sidste præcise transskription
    if (voiceRecorder && voiceRecorder.state === 'recording') {
      clearInterval(voiceLiveTimer);
      clearInterval(voiceTickTimer);
      voiceLiveTimer = null;
      voiceTickTimer = null;
      btn.textContent = '⏳';
      btn.disabled = true;
      showVoiceNotice('⏳ Færdiggør dansk tekst...', 0);
      voiceRecorder.stop();
      return;
    }

    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      showVoiceNotice('<strong>🔒 Mikrofon kræver HTTPS</strong><br>Åbn AI CLI Hub via <a href="https://ai-cli-hub.dhole-hops.ts.net" style="color:var(--link);text-decoration:underline;">https://ai-cli-hub.dhole-hops.ts.net</a> (eller <code>https://aihub.home</code>) for at bruge mikrofonen.', 9000);
      return;
    }

    try {
      voiceStream = await navigator.mediaDevices.getUserMedia({
        audio: {
          echoCancellation: true,
          noiseSuppression: false,
          autoGainControl: true,
          channelCount: 1,
        },
      });
    } catch (err) {
      const name = err?.name || '';
      if (name === 'NotAllowedError' || name === 'PermissionDeniedError') {
        showVoiceNotice('<strong>🎤 Mikrofon-adgang mangler</strong><br>Giv AI CLI Hub adgang til mikrofonen (i macOS: <em>Systemindstillinger → Anonymitet &amp; sikkerhed → Mikrofon</em> eller 🔒-ikonet i browseren).', 9000);
      } else {
        showVoiceNotice(`🎤 Kunne ikke åbne mikrofon: ${esc(err?.message || name || 'ukendt fejl')}`, 7000);
      }
      return;
    }

    const mimeCandidates = ['audio/webm;codecs=opus', 'audio/webm', 'audio/mp4', 'audio/ogg;codecs=opus'];
    const chosenMime = (typeof MediaRecorder !== 'undefined' && MediaRecorder.isTypeSupported)
      ? (mimeCandidates.find((m) => MediaRecorder.isTypeSupported(m)) || '')
      : '';

    voiceChunks = [];
    voiceDiscardOnStop = false;
    const mySeq = ++voiceSessionSeq;
    voiceBaseText = inp ? inp.value.trimEnd() : '';
    voiceStartedAt = Date.now();
    try {
      voiceRecorder = chosenMime
        ? new MediaRecorder(voiceStream, { mimeType: chosenMime })
        : new MediaRecorder(voiceStream);
    } catch (err) {
      voiceStream.getTracks().forEach((t) => t.stop());
      voiceStream = null;
      showVoiceNotice(`🎤 Optager ikke understøttet: ${esc(err?.message || err)}`, 7000);
      return;
    }

    const activeMime = voiceRecorder.mimeType || chosenMime || 'audio/webm';

    voiceRecorder.ondataavailable = (ev) => {
      if (ev.data && ev.data.size > 0) voiceChunks.push(ev.data);
    };

    voiceRecorder.onstop = async () => {
      clearInterval(voiceLiveTimer);
      clearInterval(voiceTickTimer);
      voiceLiveTimer = null;
      voiceTickTimer = null;
      const tracks = voiceStream ? voiceStream.getTracks() : [];
      tracks.forEach((t) => t.stop());
      voiceStream = null;
      voiceRecorder = null;

      if (voiceDiscardOnStop) {
        voiceDiscardOnStop = false;
        voiceChunks = [];
        btn.disabled = false;
        setVoiceIcon(btn);
        btn.style.background = '';
        btn.style.borderColor = '';
        hideVoiceNotice();
        return;
      }

      // Vent kort hvis en live-chunk lige er i gang, og kør så den endelige fulde transskription
      let waited = 0;
      while (voiceBusy && waited < 4000) {
        await new Promise((r) => setTimeout(r, 120));
        waited += 120;
      }
      try {
        await transcribeCurrentVoiceChunks(activeMime, true, mySeq);
        hideVoiceNotice();
        inp?.focus();
      } finally {
        voiceChunks = [];
        btn.disabled = false;
        setVoiceIcon(btn);
        btn.style.background = '';
        btn.style.borderColor = '';
      }
    };

    // Saml lydbidder hvert 0,5 sekund så vi fanger de allerførste ord og opdaterer hurtigt live
    voiceRecorder.start(500);
    btn.textContent = '⏹';
    btn.style.background = 'color-mix(in srgb, var(--err) 22%, transparent)';
    btn.style.borderColor = 'color-mix(in srgb, var(--err) 65%, transparent)';
    showVoiceNotice('<strong>🔴 Lytter (0s)...</strong> Teksten skrives live — klik <strong>⏹</strong> når du er færdig.', 0);

    voiceTickTimer = setInterval(() => {
      const sec = Math.floor((Date.now() - voiceStartedAt) / 1000);
      const tStr = sec < 60 ? `${sec}s` : `${Math.floor(sec / 60)}m ${sec % 60}s`;
      showVoiceNotice(`<strong>🔴 Lytter (${tStr})...</strong> Teksten skrives live — klik <strong>⏹</strong> når du er færdig.`, 0);
    }, 1000);

    voiceLiveTimer = setInterval(() => {
      if (voiceRecorder && voiceRecorder.state === 'recording') {
        transcribeCurrentVoiceChunks(activeMime, false, mySeq);
      }
    }, 1200);
  });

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
      && document.activeElement?.closest?.('.xterm') == null;
  };

  // Projekter følger de andre apps.
  let lastSlowSync = 0;
  async function slowSync() {
    if (document.hidden || Date.now() - lastSlowSync < 10000) return;
    lastSlowSync = Date.now();
    try {
      const { projects } = await api('/api/chat-projects');
      if (projects && JSON.stringify(projects) !== JSON.stringify(chatState.chatProjects)) {
        await loadChatProjects();
        renderChatThreads();
      }
    } catch {}
  }
  setInterval(slowSync, 5000);
  document.addEventListener('visibilitychange', slowSync);

  // Automatisk live-synk af aktiv chat, igangværende server-proces (active_run) + samtaleliste (hvert 1,5 sek)
  let syncing = false, skipped = 0;
  const pollSoon = () => setTimeout(poll, 60);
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
  async function poll() {
    if (document.hidden || syncing) return;
    // Uden login spørges kun hvert 15. sekund.
    if (!$('login-screen').classList.contains('hidden') && ++skipped % 10) return;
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
      const newChats = listData.chats || chatState.chats;
      window.__husk?.list({ prefs: listData.prefs, chats: newChats });
      if (listData.chats) takeNews(newChats);
      newChats.forEach((c) => {
        const prevCount = chatState.lastMsgCountByChat[c.id];
        if (prevCount !== undefined && c.message_count > prevCount && c.id !== chatState.activeChatId) {
          if (window.__notifyTaskDone) window.__notifyTaskDone(c.title, c.id);
        }
        chatState.lastMsgCountByChat[c.id] = c.message_count;
      });
      // Samtaler, der ikke er åbne: når svaret er færdigt på serveren, sendes den næste i køen.
      let ended = false;
      newChats.forEach((c) => {
        if (c.running || c.id === chatState.activeChatId || chatState.streamingChats.has(c.id)) return;
        if (chatState.activeRuns[c.id]) ended = delete chatState.activeRuns[c.id];
      });
      const sigOf = (list) => list.map((c) => `${c.id}:${c.updated_at}:${c.message_count}:${c.running}:${c.queued}:${c.doing}:${c.title}:${c.pinned}:${c.draft}:${c.unread}`).join('|');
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
        const cdata = await api(`/api/chats/${cid}?have=${encodeURIComponent(chatState.sigs[cid] || '')}${direct ? '&following=1' : ''}`, { signal: AbortSignal.timeout(10000) })
          .catch((err) => { if (err.status !== 404) throw err; return { chat: { deleted: 1, forGood: true } }; });
        // Er der sendt en besked eller åbnet en anden samtale imens, er svaret her forældet.
        if (chatState.activeChatId !== cid || chatState.streamingChats.has(cid) || chatState.sendCount[cid] !== sent) return;
        const srvRun = cdata.active_run;
        const prev = chatState.activeRuns[cid];
        let changed = false;
        if (cdata.chat?.deleted) return goneElsewhere(cid, cdata.chat.forGood);
        if (cdata.chat) {
          chatState.activeChat = cdata.chat;
          chatState.sigs[cid] = cdata.sig;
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
        if (changed) {
          renderMessages();
          syncComposerControls();
          window.__tellSeen?.();
        }
      }
    } catch {} finally {
      syncing = false;
    }
  }
  setInterval(poll, 1500);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) { leaveQuiet(3000); poll(); } });
})();
