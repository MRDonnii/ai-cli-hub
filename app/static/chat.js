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
    recognition: null,
  };

  function getChatQueue(cid) {
    if (!cid) return [];
    if (!chatState.queuesByChat[cid]) chatState.queuesByChat[cid] = [];
    return chatState.queuesByChat[cid];
  }

  function isChatBusy(cid) {
    return Boolean(cid && (chatState.streamingChats.has(cid) || chatState.activeRuns[cid]));
  }

  function syncComposerControls() {
    const busy = isChatBusy(chatState.activeChatId);
    $('chat-send-now-btn')?.classList.toggle('hidden', !busy);
    $('chat-stop-btn')?.classList.toggle('hidden', !busy);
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
    if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
    return data;
  }

  function esc(str) {
    return String(str ?? '').replace(/[&<>"']/g, (c) => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
    }[c]));
  }

  // Letvægts sikker Markdown-renderer med 1-klik kopiér på kodeblokke
  // Tekst i en linje. Input er allerede escapet, så der kan ikke komme HTML med ind.
  function renderInline(txt) {
    const keep = [];
    const hold = (html) => `\x01${keep.push(html) - 1}\x01`;
    let out = txt.replace(/`([^`]+)`/g, (_, c) => hold(`<code>${c}</code>`));
    out = out.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)\x01]+)\)/g, (_, t, u) => hold(`<a href="${u}" target="_blank" rel="noopener">${t}</a>`));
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
    const isTable = (i) => /\|/.test(lines[i] || '') && /^\s*\|?\s*:?-{2,}[\s:|-]*$/.test(lines[i + 1] || '') && lines[i + 1].includes('|');
    const cells = (l) => l.trim().replace(/^\||\|$/g, '').split('|').map((c) => renderInline(c.trim()));
    const special = (i) => /^\s*$|^#{1,6} |^\s*(?:-{3,}|\*{3,})\s*$|^&gt; ?|^\x00CODEBLOCK_/.test(lines[i]) || ITEM.test(lines[i]) || isTable(i);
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
      if (/^\x00CODEBLOCK_/.test(l)) { out.push(l); i += 1; continue; }
      if (isTable(i)) {
        const head = cells(l); const rows = [];
        i += 2;
        while (i < lines.length && lines[i].includes('|') && lines[i].trim()) { rows.push(cells(lines[i])); i += 1; }
        out.push(`<div class="md-table"><table><thead><tr>${head.map((c) => `<th>${c}</th>`).join('')}</tr></thead><tbody>${rows.map((r) => `<tr>${r.map((c) => `<td>${c}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`);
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
            items[items.length - 1].txt += `<br>${renderInline(lines[i].trim())}`; i += 1;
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

  function renderMarkdown(text) {
    // De to tegn bruges internt til at holde pladsen for kode og links, så de må aldrig komme udefra.
    const src = String(text || '').replace(/[\x00\x01]/g, '');
    const blocks = [];
    let safe = src.replace(/```([a-zA-Z0-9_-]*)\n([\s\S]*?)```/g, (_, lang, code) => {
      const idx = blocks.length;
      const isPrev = /^(html|svg|xml)$/i.test(lang || '') || code.trim().startsWith('<svg') || code.trim().startsWith('<!doctype html') || code.trim().startsWith('<html');
      const prevBtn = isPrev ? `<button class="code-copy" style="right:68px;" onclick="window.__previewCode(this)">🎨 Preview</button>` : '';
      const html = `<div class="code-wrap">${prevBtn}<button class="code-copy" onclick="window.__copyCode(this)">Kopiér</button><pre><code>${esc(code)}</code></pre></div>`;
      // Det, der vises som forhåndsvisning under svaret, fylder ikke også som kode.
      const shown = /^mermaid$/i.test(lang) || /^(<\?xml[^>]*>\s*)?<svg[\s>]|^<!doctype html|^<html[\s>]/i.test(code.trim()) || (/^html$/i.test(lang) && code.trim().length > 200);
      blocks.push(shown ? `<details class="media-code"><summary>Vis kode</summary>${html}</details>` : html);
      return `\x00CODEBLOCK_${idx}\x00`;
    });

    safe = renderBlocks(esc(safe).split('\n'));

    blocks.forEach((html, idx) => {
      safe = safe.replace(`\x00CODEBLOCK_${idx}\x00`, () => html);
    });
    return safe;
  }

  window.__copyCode = (btn) => {
    const code = btn.parentElement.querySelector('code')?.textContent || '';
    navigator.clipboard?.writeText(code);
    btn.textContent = 'Kopieret!';
    setTimeout(() => { btn.textContent = 'Kopiér'; }, 1200);
  };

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
    populateModelSelectors(picked.provider, picked.model, picked.effort);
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
      ...chatState.chats.map((c) => familyOf(c.provider)),
    ]);
    const shown = FAMILIES.filter(([f]) => here.has(f));
    if (catalogShown && !here.has(chatState.filterProvider)) chatState.filterProvider = 'all';
    el.classList.toggle('hidden', shown.length < 2);
    const html = [['all', 'Alle'], ...shown].map(([f, name]) =>
      `<button type="button" class="prov-pill ${f === chatState.filterProvider ? 'active' : ''}" data-prov="${f}" aria-pressed="${f === chatState.filterProvider}">${name}</button>`).join('');
    if (el.innerHTML !== html) el.innerHTML = html;
  }

  async function loadChats() {
    const data = await api('/api/chats');
    chatState.chats = data.chats || [];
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
      sel.innerHTML = '<option value="">Uden projekt</option>' + chatState.chatProjects.map((p) =>
        `<option value="${esc(p.id)}">${esc(p.name)}</option>`
      ).join('');
      if (chatState.activeChat) sel.value = chatState.activeChat.project_id || '';
    }
    renderChatThreads();
  }

  function shortProvTag(provId) {
    if (provId === 'claude-primary') return { label: 'Claude', color: '#d97757' };
    if (provId === 'claude-secondary') return { label: 'Claude 2', color: '#c084fc' };
    if (provId === 'codex') return { label: 'GPT', color: '#10a37f' };
    if (provId === 'codex-2') return { label: 'GPT 2', color: '#14b8a6' };
    if (provId === 'agy') return { label: 'Agy', color: '#60a5fa' };
    if (provId === 'ollama') return { label: 'Ollama', color: '#e5e7eb' };
    return { label: provId || 'AI', color: '#94a3b8' };
  }

  function renderThreadItem(c) {
    const p = providerInfo(c.provider);
    const tag = shortProvTag(c.provider);
    if (c.surface === 'chat') tag.label = `${tag.label === 'Agy' ? 'Gemini' : tag.label} · chat`;
    const isUnread = chatState.unreadChatIds.has(c.id) && c.id !== chatState.activeChatId;
    const isRun = !!c.running || isChatBusy(c.id);
    const qLen = (chatState.queuesByChat[c.id] || []).length;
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
            ${c.message_count} besk.${qLen ? ` · <strong style="color:#f59e0b;">📥 ${qLen} i kø</strong>` : ''}${isUnread ? ' · <strong style="color:#60a5fa;">Nyt svar</strong>' : ''}
          </div>
        </div>
        ${badgeDot}
        <button class="chat-thread-del" onclick="event.stopPropagation(); window.__deleteChat('${esc(c.id)}')" title="Slet">✕</button>
      </div>
    `;
  }

  function matchesThreadFilter(c) {
    const fp = chatState.filterProvider || 'all';
    if (fp !== 'all' && familyOf(c.provider) !== fp) return false;
    const q = (chatState.filterQuery || '').trim().toLowerCase();
    if (q) {
      const hay = `${c.title || ''} ${c.model || ''} ${c.provider || ''} ${c.cwd || ''}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  }

  function renderChatThreads() {
    const el = $('chat-thread-list');
    if (!el) return;
    const filtered = chatState.chats.filter(matchesThreadFilter);
    const groups = [
      ...chatState.chatProjects.map((p) => ({
        id: p.id, name: p.name, icon: p.icon || '📁', color: p.color || '#60a5fa', cwd: p.cwd || '',
      })),
      { id: '', name: 'Uden projekt', icon: '📥', color: '#94a3b8', cwd: '' },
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
            ${visibleItems.map(renderThreadItem).join('') || '<div class="muted" style="font-size:11px;padding:4px 8px;opacity:0.6;">Træk samtaler herind</div>'}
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

  window.__pushChatAttachment = (att) => {
    chatState.attachments.push(att);
    renderAttachments();
  };

  // Den samtale, der er ved at blive hentet. Det sidste klik gælder, også når et ældre svar kommer sent.
  // auto: siden åbner den selv (ved start eller efter et svar), og så må den ikke afbryde et klik.
  let opening = null;
  window.__openChat = (cid, auto = false) => {
    if (auto && opening && opening.cid !== cid) return opening.done;
    const mine = { cid };
    opening = mine;
    mine.done = openChat(cid, () => opening === mine).finally(() => { if (opening === mine) opening = null; });
    return mine.done;
  };

  async function openChat(cid, isLatest) {
    chatState.unreadChatIds.delete(cid);
    const data = await api(`/api/chats/${cid}`);
    if (!isLatest()) return;
    const prevCid = chatState.activeChatId;
    if (prevCid && prevCid !== cid) {
      const inp = $('chat-input');
      if (inp) chatState.draftsByChat[prevCid] = inp.value;
      chatState.attachmentsByChat[prevCid] = [...chatState.attachments];
    }
    chatState.activeChatId = cid;
    try { localStorage.setItem('aihub_active_chat_id', cid); } catch {}
    chatState.activeChat = data.chat;
    chatState.lastMsgCountByChat[cid] = (data.chat.messages || []).length;
    if (data.active_run) {
      if (!chatState.activeRuns[cid] || !chatState.streamingChats.has(cid)) {
        chatState.activeRuns[cid] = {
          provider: data.active_run.provider,
          model: data.active_run.model,
          mode: data.active_run.mode || 'auto',
          surface: data.active_run.surface,
          startedAt: (data.active_run.started_at || (Date.now() / 1000)) * 1000,
          status: data.active_run.status || 'Arbejder...',
          thinking: data.active_run.thinking || '',
          phases: data.active_run.phases || [],
          tasks: data.active_run.tasks || [],
          text: data.active_run.partial_text || '',
        };
      }
    } else if (!chatState.streamingChats.has(cid)) {
      delete chatState.activeRuns[cid];
    }
    if (prevCid !== cid) {
      const inp = $('chat-input');
      // Det, man nåede at skrive, før den første samtale var åbnet, bliver stående.
      if (inp) inp.value = chatState.draftsByChat[cid] || (prevCid ? '' : inp.value);
      if (prevCid || chatState.attachmentsByChat[cid]) chatState.attachments = [...(chatState.attachmentsByChat[cid] || [])];
      renderAttachments();
      hideSlashMenu();
    }
    showSurface(data.chat.surface);
    populateModelSelectors(data.chat.provider, data.chat.model, data.chat.effort);
    populateChatProjects(data.chat.cwd);
    if ($('chat-mode')) $('chat-mode').value = data.chat.mode || 'auto';
    if ($('chat-project-sel')) $('chat-project-sel').value = data.chat.project_id || '';
    renderChatThreads();
    renderMessages(prevCid === cid);
    renderQueue();
    syncComposerControls();
    $('chat-sidebar')?.classList.remove('open');
  }

  window.__deleteChat = async (cid) => {
    await api(`/api/chats/${cid}`, { method: 'DELETE' });
    delete chatState.queuesByChat[cid];
    delete chatState.draftsByChat[cid];
    delete chatState.attachmentsByChat[cid];
    delete chatState.activeRuns[cid];
    chatState.streamingChats.delete(cid);
    chatState.abortByChat[cid]?.abort();
    delete chatState.abortByChat[cid];
    if (chatState.activeChatId === cid) {
      chatState.activeChatId = null;
      chatState.activeChat = null;
      chatState.attachments = [];
      if ($('chat-input')) $('chat-input').value = '';
      renderAttachments();
      renderMessages();
      renderQueue();
      syncComposerControls();
    }
    await loadChats();
  };

  // Genbrug projektets tomme samtale i stedet for at lave en ny tom for hvert tryk.
  async function reuseOrCreateChat(opts) {
    const empty = chatState.chats.find((c) => !c.message_count && !c.running && !isChatBusy(c.id)
      && !(chatState.queuesByChat[c.id] || []).length && (c.title || 'Ny opgave') === 'Ny opgave' && (c.project_id || '') === (opts.project_id || ''));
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
    const id = await reuseOrCreateChat({ provider, model, effort, mode, project_id, cwd, surface });
    await loadChats();
    await window.__openChat(id);
    $('chat-input')?.focus();
    return id;
  }

  function fmtDurationMs(ms) {
    const totalSec = Math.max(0, Number(ms || 0) / 1000);
    if (totalSec < 60) return `${totalSec.toFixed(1)}s`;
    const totalMin = Math.floor(totalSec / 60);
    if (totalMin < 60) {
      const remSec = Math.floor(totalSec % 60);
      return `${totalMin}m ${remSec}s`;
    }
    const hrs = Math.floor(totalMin / 60);
    const remMin = totalMin % 60;
    return `${hrs}t ${remMin}m`;
  }

  function renderPhaseRow(ph) {
    const items = ph.items || [];
    const stIcon = ph.done ? '<span style="color:#4ade80;font-weight:700;">✓</span>' : '<span class="wf-wait">⏳</span>';
    const dur = (typeof ph.duration_ms === 'number' && ph.duration_ms > 0)
      ? `<span>${fmtDurationMs(ph.duration_ms)}</span>`
      : '';
    const cnt = items.length ? `<span>${items.length} ${items.length === 1 ? 'handling' : 'handlinger'}</span>` : '';
    const chev = items.length ? '<span class="ag-phase-chev">▸</span>' : '';
    const itemsHtml = items.length ? `
      <div class="ag-phase-items">
        ${items.map((it) => `
          <div class="ag-phase-sub">
            <span class="wf-icon">${esc(it.icon || '•')}</span>
            <span style="flex-shrink:0;">${esc(it.label || '')}</span>
            ${it.detail && it.detail !== it.label ? `<code title="${esc(it.detail)}">${esc(it.detail)}</code>` : ''}
          </div>
        `).join('')}
      </div>
    ` : '';
    return `
      <details class="ag-phase ${ph.done ? 'done' : 'active'}">
        <summary>
          ${stIcon}
          <span class="wf-icon">${esc(ph.icon || '🔧')}</span>
          <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${esc(ph.title || 'Arbejder')}</span>
          <span class="ag-phase-meta">${cnt}${dur}${chev}</span>
        </summary>
        ${itemsHtml}
      </details>
    `;
  }

  function renderWorkflowStepRow(s) {
    const icon = s.icon || (s.done ? '✅' : '⏳');
    const stIcon = s.done ? '<span style="color:#4ade80;">✓</span>' : '<span class="wf-wait">⏳</span>';
    const dur = (typeof s.duration_ms === 'number' && s.duration_ms > 0)
      ? `<span class="wf-step-dur">${fmtDurationMs(s.duration_ms)}</span>`
      : '';
    const detail = s.detail && s.detail !== s.label
      ? `<div class="wf-step-detail" title="${esc(s.detail)}">${esc(s.detail)}</div>`
      : '';
    return `
      <div class="live-task-item ${s.done ? 'done' : 'active'}">
        ${stIcon}
        <div class="wf-step-body">
          <div class="wf-step-title">
            <span class="wf-icon">${esc(icon)}</span>
            <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${esc(s.label || s.name || 'Trin')}</span>
            ${dur}
          </div>
          ${detail}
        </div>
      </div>
    `;
  }

  function renderMessageBubble(m, i = 0, all = []) {
    const prev = all[i - 1];
    const same = m.role !== 'user' && prev && prev.role === m.role && prev.provider === m.provider && prev.model === m.model;
    const isUser = m.role === 'user';
    const p = providerInfo(m.provider);
    const metaParts = [];
    if (!isUser) {
      const effTag = (m.effort && !/-(low|medium|high|xhigh|max)$/i.test(m.model || '')) ? ` · ${esc(m.effort)}` : '';
      metaParts.push(`<span class="badge badge-muted" style="border-left:3px solid ${esc(p?.color || '#60a5fa')}">${esc(providerName(p, m.surface || 'agent') || m.provider)} · ${esc(m.model || 'default')}${effTag}</span>`);
      if (m.duration_ms) metaParts.push(`<span>${fmtDurationMs(m.duration_ms)}</span>`);
      if (m.usage?.output_tokens) metaParts.push(`<span>${m.usage.output_tokens} out tok</span>`);
    } else {
      if (m.skills?.length) {
        m.skills.forEach((s) => metaParts.push(`<span class="badge badge-ok">/${esc(s.slug)}</span>`));
      }
      if (m.attachments?.length) {
        m.attachments.forEach((a) => metaParts.push(`<span class="badge badge-muted">📎 ${esc(a.name)}</span>`));
      }
    }

    let toolsHtml = '';
    if (!isUser) {
      const phases = Array.isArray(m.phases) && m.phases.length
        ? m.phases.map((ph) => ({ ...ph, done: true }))
        : null;
      const steps = Array.isArray(m.steps) && m.steps.length
        ? m.steps.map((s) => ({ ...s, done: true }))
        : (m.tools || []).map((t) => ({ icon: '🔧', label: t.name, detail: t.input || '', done: true }));
      if ((phases && phases.length) || steps.length || m.thinking) {
        const durTxt = m.duration_ms ? ` · ${fmtDurationMs(m.duration_ms)}` : '';
        const thinkHtml = m.thinking
          ? `<details class="ag-wf-think"><summary>Tankegang</summary><div class="ag-wf-think-body">${esc(m.thinking)}</div></details>`
          : '';
        const bodyHtml = phases
          ? `<div class="ag-phase-list">${phases.map(renderPhaseRow).join('')}</div>`
          : `<div class="live-task-list">${steps.map(renderWorkflowStepRow).join('')}</div>`;
        const summaryCnt = phases ? `${phases.length} faser` : `${steps.length} trin`;
        toolsHtml = `
          <details class="ag-wf-done">
            <summary>Arbejdsgang · ${summaryCnt}${durTxt}</summary>
            ${bodyHtml}
            ${thinkHtml}
          </details>
        `;
      }
    }

    let attHtml = '';
    if (isUser && m.attachments?.length) {
      const items = m.attachments.map((a) => {
        if (a.is_image && a.url) {
          return `<img class="msg-att-img" src="${esc(a.url)}" alt="${esc(a.name)}" onclick="window.__openLightbox('${esc(a.url)}')" />`;
        }
        return a.url
          ? `<a class="msg-att-file" href="${esc(a.url)}" target="_blank" rel="noopener">📄 ${esc(a.name)}</a>`
          : `<span class="msg-att-file">📄 ${esc(a.name)}</span>`;
      }).join('');
      attHtml = `<div class="msg-att-grid">${items}</div>`;
    }

    return `
      <div class="msg-row ${isUser ? 'user' : 'assistant'}${same ? ' same' : ''}">
        <div class="msg-head">${metaParts.join('')}</div>
        <div class="msg-bubble">
          ${attHtml}
          ${toolsHtml}
          <div class="md-body">${renderMarkdown(m.content)}</div>
          ${window.__mediaStrip?.(m, chatState.chats.find((c) => c.id === chatState.activeChatId)?.cwd || '') || ''}
        </div>
      </div>
    `;
  }

  function renderActiveRunBlock(run) {
    const p = providerInfo(run.provider);
    const elapsed = fmtDurationMs(Date.now() - (run.startedAt || Date.now()));
    const phases = run.phases || [];
    const tasks = run.tasks || [];
    const listHtml = phases.length
      ? `<div class="ag-phase-list" id="live-task-list">${phases.map(renderPhaseRow).join('')}</div>`
      : `<div class="live-task-list" id="live-task-list">${(tasks.length ? tasks : [{ icon: '🔎', label: 'Analyserer opgave & kontekst...', done: false }]).map(renderWorkflowStepRow).join('')}</div>`;
    const countTxt = phases.length ? `${phases.length} ${phases.length === 1 ? 'fase' : 'faser'}` : `${tasks.length || 1} trin`;
    const thinkHtml = run.thinking
      ? `<details class="ag-wf-think"><summary>Tankegang</summary><div class="ag-wf-think-body" id="live-think-body">${esc(run.thinking)}</div></details>`
      : `<details class="ag-wf-think hidden" id="live-think-wrap"><summary>Tankegang</summary><div class="ag-wf-think-body" id="live-think-body"></div></details>`;
    return `
      <div class="msg-row assistant" id="live-run-row">
        <div class="msg-head">
          <span class="badge badge-muted" style="border-left:3px solid ${esc(p?.color || '#60a5fa')}">${esc(providerName(p, run.surface || 'agent') || run.provider)} · ${esc(run.model || 'default')} · ${esc(run.mode || 'auto')}</span>
        </div>
        <div class="msg-bubble">
          <div class="live-activity-card" id="live-act-card">
            <div class="live-act-head">
              <span class="pulse-dot"></span>
              <span id="live-status">${esc(run.status || 'Arbejder...')}</span>
              <span class="badge badge-muted" id="live-step-count" style="font-size:10.5px;">${countTxt}</span>
              <span class="live-act-timer" id="live-timer">${elapsed}</span>
            </div>
            ${listHtml}
            ${thinkHtml}
          </div>
          <div class="md-body" id="live-md">${run.text ? renderMarkdown(run.text) : ''}</div>
        </div>
      </div>
    `;
  }

  // Korte noter, agenten skriver til sig selv undervejs, foldes sammen. Selve svaret er det sidste, før brugeren skriver igen.
  const isNote = (m, i, all) => m.role === 'assistant' && all[i + 1]?.role === 'assistant' && m.provider !== 'team' && !m.agent_role
    && !m.media?.length && (m.content || '').length < 600 && !/```|!\[|\.(png|jpe?g|svg|html|pdf)\b/i.test(m.content || '');
  function renderThread(all, openNotes) {
    let out = '';
    for (let i = 0; i < all.length; i++) {
      let end = i;
      while (end < all.length && isNote(all[end], end, all)) end++;
      if (end === i) { out += renderMessageBubble(all[i], i, all); continue; }
      const key = String(all[i].id || i);
      out += `<details class="work-notes" data-first="${esc(key)}"${openNotes.has(key) ? ' open' : ''}><summary>${end - i === 1 ? '1 arbejdsnote' : `${end - i} arbejdsnoter`}</summary>
        ${all.slice(i, end).map((m) => `<div class="md-body">${renderMarkdown(m.content)}</div>`).join('')}</details>`;
      i = end - 1;
    }
    return out;
  }

  // Følg kun med ned, når man allerede er ved bunden. Ellers hopper teksten, mens man læser længere oppe.
  const atEnd = (box) => box.scrollHeight - box.scrollTop - box.clientHeight < 140;

  function renderMessages(stay = false) {
    const box = $('chat-messages');
    if (!box) return;
    const keep = stay && !atEnd(box) ? box.scrollTop : null;
    const prevOpenPhases = new Set(
      [...box.querySelectorAll('#live-task-list details.ag-phase[open]')].map((el, idx) => el.dataset.pkey || String(idx))
    );
    const activeRun = chatState.activeChatId ? chatState.activeRuns[chatState.activeChatId] : null;
    if ((!chatState.activeChat || !chatState.activeChat.messages.length) && !activeRun) {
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
    const openNotes = new Set([...box.querySelectorAll('details.work-notes[open]')].map((d) => d.dataset.first));
    const msgsHtml = renderThread(chatState.activeChat?.messages || [], openNotes);
    box.innerHTML = msgsHtml + (activeRun ? renderActiveRunBlock(activeRun) : '');
    if (activeRun && prevOpenPhases.size) {
      const phs = activeRun.phases || [];
      box.querySelectorAll('#live-task-list details.ag-phase').forEach((el, idx) => {
        const k = `${phs[idx]?.key || ''}:${idx}`;
        el.dataset.pkey = k;
        if (prevOpenPhases.has(k)) el.open = true;
      });
    }
    box.scrollTop = keep ?? box.scrollHeight;
  }

  function renderQueue() {
    const bar = $('chat-queue-bar');
    if (!bar) return;
    const cid = chatState.activeChatId;
    const qList = cid ? (chatState.queuesByChat[cid] || []) : [];
    bar.classList.toggle('hidden', !qList.length);
    if (!qList.length) {
      bar.innerHTML = '';
      return;
    }
    bar.innerHTML = `
      <div class="queue-head">
        <span>📥 Beskeder i kø (${qList.length}) — sendes automatisk når denne samtale er færdig</span>
        <button type="button" class="btn btn-ghost btn-sm" onclick="window.__clearQueue()">Tøm kø</button>
      </div>
      ${qList.map((q, i) => `
        <div class="queue-item">
          <span class="queue-item-txt">${i + 1}. ${esc(q.prompt)}</span>
          <button type="button" class="btn btn-primary btn-sm" onclick="window.__sendQueuedNow(${i})">⚡ Send nu</button>
          <button type="button" class="chat-thread-del" onclick="window.__rmQueue(${i})">✕</button>
        </div>
      `).join('')}
    `;
  }

  window.__rmQueue = (i) => {
    const cid = chatState.activeChatId;
    if (!cid) return;
    getChatQueue(cid).splice(i, 1);
    renderQueue();
    renderChatThreads();
  };
  window.__clearQueue = () => {
    const cid = chatState.activeChatId;
    if (!cid) return;
    chatState.queuesByChat[cid] = [];
    renderQueue();
    renderChatThreads();
  };
  // Lægger beskeden forrest og stopper det igangværende svar. Køen går selv videre, når samtalen er ledig.
  async function sendFirst(cid, item) {
    getChatQueue(cid).unshift(item);
    renderQueue();
    renderChatThreads();
    if (isChatBusy(cid)) await stopMessage(cid);
    else sendNext(cid);
  }

  // Sender den næste besked i køen, hvis samtalen er ledig.
  function sendNext(cid) {
    if (isChatBusy(cid)) return;
    const item = getChatQueue(cid).shift();
    if (!item) return;
    renderQueue();
    renderChatThreads();
    sendMessagePayload({ ...item, chatId: cid });
  }

  window.__sendQueuedNow = async (i) => {
    const cid = chatState.activeChatId;
    if (!cid) return;
    const item = getChatQueue(cid).splice(i, 1)[0];
    if (item) await sendFirst(cid, item);
  };

  async function sendMessage(forceNow = false) {
    if (typeof stopVoiceRecording === 'function') stopVoiceRecording(true);
    const input = $('chat-input');
    const prompt = (input.value || '').trim();
    if (!prompt) return;

    // Feltet tømmes med det samme, så samme besked ikke kan sendes to gange, mens der ventes.
    const attachments = chatState.attachments;
    input.value = '';
    chatState.attachments = [];
    let targetChatId;
    try {
      // Har man lige valgt en samtale, skal beskeden i den og ikke i den forrige.
      if (opening) await Promise.race([opening.done, new Promise((_, no) => setTimeout(() => no(new Error('Samtalen kunne ikke hentes. Prøv igen.')), 15000))]);
      targetChatId = chatState.activeChatId || await createNewChat();
    } catch (err) {
      if (!input.value) input.value = prompt;
      if (!chatState.attachments.length) chatState.attachments = attachments;
      renderAttachments();
      alert(err.message);
      return;
    }

    const payload = {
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
    };

    chatState.draftsByChat[targetChatId] = '';
    chatState.attachmentsByChat[targetChatId] = [];
    renderAttachments();
    hideSlashMenu();

    if (isChatBusy(targetChatId)) {
      if (forceNow) {
        await sendFirst(targetChatId, payload);
      } else {
        getChatQueue(targetChatId).push(payload);
        renderQueue();
        renderChatThreads();
      }
      return;
    }

    await sendMessagePayload(payload);
  }

  async function sendMessagePayload(payload) {
    let runChatId = payload.chatId || chatState.activeChatId;
    if (!runChatId) {
      await createNewChat();
      runChatId = chatState.activeChatId;
    }

    const { prompt, provider, model, effort, mode, cwd, skill_ids, attachments, surface: sf } = payload;
    // Beskedens eget nummer. Sendes den igen, efter at forbindelsen har været væk, kan hubben se, at den allerede har den.
    const messageId = payload.messageId || `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 12)}`;
    chatState.sendCount[runChatId] = (chatState.sendCount[runChatId] || 0) + 1;

    const runObj = {
      surface: sf,
      provider,
      model,
      mode,
      startedAt: Date.now(),
      status: sf === 'chat' ? 'Tænker...' : 'Analyserer opgave...',
      thinking: '',
      phases: [{ key: 'analyze', icon: '🔎', title: sf === 'chat' ? 'Tænker' : 'Analyserer opgave & kontekst', done: false, items: [] }],
      tasks: [{ icon: '🧠', name: 'Start', label: sf === 'chat' ? 'Tænker...' : 'Analyserer opgave og kontekst...', detail: '', done: false }],
      text: '',
    };
    chatState.activeRuns[runChatId] = runObj;
    chatState.streamingChats.add(runChatId);

    const shown = {
      role: 'user',
      content: prompt,
      provider,
      model,
      effort,
      mode,
      skills: chatState.skills.filter((s) => skill_ids.includes(s.id)),
      attachments,
    };
    if (chatState.activeChatId === runChatId && chatState.activeChat) {
      chatState.activeChat.messages.push(shown);
      renderMessages();
    }
    // Fjerner beskeden fra visningen igen, når den ikke blev modtaget.
    const takeBack = () => {
      const at = chatState.activeChat?.messages?.indexOf(shown) ?? -1;
      if (at >= 0) chatState.activeChat.messages.splice(at, 1);
    };

    function syncLiveDom() {
      if (chatState.activeChatId !== runChatId) return;
      const box = $('chat-messages');
      const follow = box && atEnd(box);
      const st = $('live-status');
      if (st) st.textContent = runObj.status;
      const sc = $('live-step-count');
      const phs = runObj.phases || [];
      if (sc) sc.textContent = phs.length ? `${phs.length} ${phs.length === 1 ? 'fase' : 'faser'}` : `${runObj.tasks.length || 1} trin`;
      const listEl = $('live-task-list');
      if (listEl) {
        if (phs.length) {
          // Bevar åbne faser så brugeren kan klikke og læse detaljer live uden at de lukker!
          const openKeys = new Set([...listEl.querySelectorAll('details.ag-phase[open]')].map((el, idx) => el.dataset.pkey || String(idx)));
          listEl.className = 'ag-phase-list';
          listEl.innerHTML = phs.map(renderPhaseRow).join('');
          listEl.querySelectorAll('details.ag-phase').forEach((el, idx) => {
            const k = `${phs[idx]?.key || ''}:${idx}`;
            el.dataset.pkey = k;
            if (openKeys.has(k)) el.open = true;
          });
        } else {
          listEl.innerHTML = runObj.tasks.map(renderWorkflowStepRow).join('');
        }
      }
      const tw = $('live-think-wrap');
      const tb = $('live-think-body');
      if (runObj.thinking && tb) {
        if (tw) tw.classList.remove('hidden');
        tb.textContent = runObj.thinking;
      }
      const md = $('live-md');
      if (md && runObj.text) md.innerHTML = renderMarkdown(runObj.text);
      if (follow) box.scrollTop = box.scrollHeight;
    }

    function pushLiveTask(label, statusTxt, icon = '🔧', detail = '') {
      runObj.tasks.forEach((s) => { s.done = true; });
      runObj.tasks.push({ icon, label, detail, done: false });
      if (statusTxt) runObj.status = statusTxt;
      syncLiveDom();
    }

    const ac = new AbortController();
    let lost = false;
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
        body: JSON.stringify({ message_id: messageId, prompt, provider, model, effort, mode, surface: sf, cwd, skill_ids, attachments }),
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
          if (ev.type === 'start' && ev.switched_provider) {
            pushLiveTask('Overtager kontekst fra forrige model', 'Overtager kontekst...', '🔄');
          } else if (ev.type === 'phases' && Array.isArray(ev.phases)) {
            runObj.phases = ev.phases;
            if (ev.step) {
              runObj.tasks.forEach((s) => { s.done = true; });
              runObj.tasks.push(ev.step);
            }
            if (ev.status) runObj.status = ev.status;
            syncLiveDom();
          } else if (ev.type === 'step' && ev.step) {
            runObj.tasks.forEach((s) => { s.done = true; });
            runObj.tasks.push(ev.step);
            if (ev.status) runObj.status = ev.status;
            syncLiveDom();
          } else if (ev.type === 'delta') {
            if (!runObj.text) pushLiveTask('Skriver svar til dig', 'Skriver svar...', '✍️');
            runObj.text += ev.text;
            runObj.status = 'Skriver svar...';
            syncLiveDom();
          } else if (ev.type === 'tool') {
            // Håndteres allerede af structured 'step'-event hvis sendt
            if (!runObj.tasks.some((s) => !s.done && s.name === ev.tool?.name)) {
              pushLiveTask(ev.tool.name, `Kører ${ev.tool.name}...`, '🔧', (ev.tool.input || '').slice(0, 140));
            }
          } else if (ev.type === 'thinking') {
            runObj.thinking = ((runObj.thinking || '') + (ev.text || '')).slice(-4000);
            runObj.status = 'Tænker...';
            syncLiveDom();
          } else if (ev.type === 'received') {
            lost = true;
          } else if (ev.type === 'error' && ev.code === 'busy') {
            busy = true;
          } else if (ev.type === 'error' && ev.code === 'refused') {
            refused = ev.message;
          } else if (ev.type === 'error') {
            runObj.text += `\n\n⚠️ ${ev.message}`;
            syncLiveDom();
          } else if (ev.type === 'done') {
            delete chatState.activeRuns[runChatId];
            if (window.__notifyTaskDone) window.__notifyTaskDone(ev.title || chatState.activeChat?.title, runChatId);
            if (chatState.activeChatId === runChatId) {
              await window.__openChat(runChatId, true);
            }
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
      if (chatState.activeRuns[runChatId] && chatState.activeChatId === runChatId) {
        // Sluttede uden et færdigt svar (stoppet eller fejl): kortet må ikke se ud, som om der stadig arbejdes.
        $('live-act-card')?.classList.add('stopped');
        if ($('live-status')) $('live-status').textContent = 'Stoppet';
      }
      delete chatState.activeRuns[runChatId];
      // Hent det halve svar, som hubben har gemt, så samtalen straks ser færdig ud.
      if (ac.userStopped && chatState.activeChatId === runChatId) await window.__openChat(runChatId, true).catch(() => {});
      chatState.streamingChats.delete(runChatId);
      if (chatState.abortByChat[runChatId] === ac) {
        delete chatState.abortByChat[runChatId];
      }
      syncComposerControls();
      renderChatThreads();
      if (busy || refused) {
        // Beskeden blev ikke modtaget. Læg den tilbage, så den ikke går tabt.
        takeBack();
        const input = $('chat-input');
        if (refused) {
          // Den bliver afvist igen, så den må ikke i køen. Den lægges i feltet foran det, der ellers er skrevet.
          const both = (now) => [prompt, now].filter((t) => t && t.trim()).join('\n\n');
          if (chatState.activeChatId === runChatId && input) {
            input.value = both(input.value);
            chatState.attachments = [...attachments, ...chatState.attachments];
            renderAttachments();
          } else {
            chatState.draftsByChat[runChatId] = both(chatState.draftsByChat[runChatId]);
            chatState.attachmentsByChat[runChatId] = [...attachments, ...(chatState.attachmentsByChat[runChatId] || [])];
          }
        } else {
          getChatQueue(runChatId).unshift({ ...payload, messageId });
        }
        if (chatState.activeChatId === runChatId) renderMessages();
        renderQueue();
        renderChatThreads();
        if (refused) alert(`Beskeden blev ikke sendt: ${refused}`);
        return; // en optaget samtale prøves igen af synkroniseringen, når den er ledig
      }
      sendNext(runChatId);
    }
  }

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
    renderSkillsView();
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

  function renderSkillsView() {
    const list = $('skills-list');
    if (!list) return;
    list.innerHTML = chatState.skills.map((s) => `
      <div class="card">
        <div class="card-top">
          <div>
            <div class="card-title">${esc(s.name)} <code>/${esc(s.slug)}</code></div>
            <div class="muted">${esc(s.description)}</div>
          </div>
          <span class="badge ${s.enabled ? 'badge-ok' : 'badge-muted'}">${s.enabled ? 'Aktiv' : 'Slået fra'}</span>
        </div>
        <div class="muted" style="white-space:pre-wrap;font-size:12px;">${esc(s.prompt)}</div>
        <div class="btn-row">
          <button class="btn btn-ghost btn-sm" onclick="window.__editSkill('${esc(s.id)}')">Redigér</button>
          <button class="btn btn-danger btn-sm" onclick="window.__deleteSkill('${esc(s.id)}')">Slet</button>
        </div>
      </div>
    `).join('');
  }

  window.__editSkill = (sid) => {
    const s = chatState.skills.find((x) => x.id === sid);
    if (!s) return;
    $('sk-id').value = s.id;
    $('sk-name').value = s.name;
    $('sk-slug').value = s.slug;
    $('sk-desc').value = s.description;
    $('sk-prompt').value = s.prompt;
    $('sk-enabled').checked = !!s.enabled;
    $('sk-name').focus();
  };

  window.__deleteSkill = async (sid) => {
    await api(`/api/skills/${sid}`, { method: 'DELETE' });
    chatState.selectedSkillIds.delete(sid);
    await loadSkills();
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

  window.__openLightbox = (url) => {
    const lb = $('img-lightbox');
    const img = $('img-lightbox-el');
    if (lb && img) {
      img.src = url;
      lb.classList.remove('hidden');
    }
  };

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

  async function uploadFiles(fileList) {
    const files = [...(fileList || [])];
    if (!files.length) return;
    if (!chatState.activeChatId) await createNewChat();
    for (const f of files) {
      const fd = new FormData();
      fd.append('file', f, f.name || `billede_${Date.now()}.png`);
      const res = await api(`/api/chats/${chatState.activeChatId}/upload`, { method: 'POST', body: fd });
      chatState.attachments.push(res.attachment);
    }
    renderAttachments();
  }

  // --- Init & Wiring ---
  async function bootChatModule() {
    if (!$('view-chat')) return;
    await Promise.allSettled([loadCatalog(false), loadChatProjects(), loadChats(), loadSkills()]);
    populateChatProjects();
    if (chatState.chats.length && !chatState.activeChatId && !opening) {
      let savedId = null;
      try { savedId = localStorage.getItem('aihub_active_chat_id'); } catch {}
      const target = (savedId && chatState.chats.some((c) => c.id === savedId)) ? savedId : chatState.chats[0].id;
      await window.__openChat(target, true);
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
    if (!chatState.activeChatId) return;
    const pid = $('chat-project-sel').value;
    await api(`/api/chats/${chatState.activeChatId}`, {
      method: 'PATCH',
      body: JSON.stringify({ project_id: pid }),
    }).catch(() => {});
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

  // Drag & Drop over hele chat-vinduet
  const chatMain = $('chat-main');
  const dropOverlay = $('chat-drop-overlay');
  if (chatMain && dropOverlay) {
    let dragDepth = 0;
    chatMain.addEventListener('dragenter', (e) => {
      e.preventDefault();
      dragDepth++;
      dropOverlay.classList.remove('hidden');
    });
    chatMain.addEventListener('dragover', (e) => e.preventDefault());
    chatMain.addEventListener('dragleave', () => {
      dragDepth = Math.max(0, dragDepth - 1);
      if (dragDepth === 0) dropOverlay.classList.add('hidden');
    });
    chatMain.addEventListener('drop', async (e) => {
      e.preventDefault();
      dragDepth = 0;
      dropOverlay.classList.add('hidden');
      if (e.dataTransfer?.files?.length) {
        await uploadFiles(e.dataTransfer.files);
      }
    });
  }

  // Stemme-diktering (MediaRecorder -> lokal Whisper på serveren; virker i Mac-app, Chrome, Safari og mobil!)
  function showVoiceNotice(msg, ms = 6000) {
    let el = $('voice-notice');
    if (!el) {
      el = document.createElement('div');
      el.id = 'voice-notice';
      el.style.cssText = 'position:fixed;bottom:84px;right:22px;max-width:380px;z-index:1300;background:#1e293b;color:#e2e8f0;border:1px solid rgba(96,165,250,0.45);border-radius:12px;padding:10px 14px;font-size:12.5px;line-height:1.45;box-shadow:0 12px 32px rgba(0,0,0,0.45);';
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
      showVoiceNotice('<strong>🔒 Mikrofon kræver HTTPS</strong><br>Åbn AI CLI Hub via <a href="https://your-ai-hub-domain" style="color:#60a5fa;text-decoration:underline;">https://your-ai-hub-domain</a> (eller <code>https://ai-hub.local</code>) for at bruge mikrofonen.', 9000);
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
    btn.style.background = 'rgba(239,68,68,0.22)';
    btn.style.borderColor = 'rgba(239,68,68,0.65)';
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

  // Skills form
  $('skill-form')?.addEventListener('submit', async (e) => {
    e.preventDefault();
    await api('/api/skills', {
      method: 'POST',
      body: JSON.stringify({
        id: $('sk-id').value || null,
        name: $('sk-name').value.trim(),
        slug: $('sk-slug').value.trim() || null,
        description: $('sk-desc').value.trim(),
        prompt: $('sk-prompt').value.trim(),
        enabled: $('sk-enabled').checked,
      }),
    });
    $('sk-id').value = '';
    $('sk-name').value = '';
    $('sk-slug').value = '';
    $('sk-desc').value = '';
    $('sk-prompt').value = '';
    $('sk-enabled').checked = true;
    await loadSkills();
  });

  $('skills-sync-btn')?.addEventListener('click', async () => {
    const res = await api('/api/skills/sync', { method: 'POST' });
    $('skills-sync-msg').textContent = `Synkroniseret til Claude, Codex og Antigravity (${Object.values(res.synced || {}).join(' / ')} skills).`;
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

  // Global live timer for aktiv kørsel (virker også efter F5 / fuld refresh!)
  setInterval(() => {
    const cid = chatState.activeChatId;
    const run = cid ? chatState.activeRuns[cid] : null;
    if (!run) return;
    const el = $('live-timer');
    if (el) el.textContent = fmtDurationMs(Date.now() - (run.startedAt || Date.now()));
  }, 250);

  // Sandt, når intet går tabt, hvis siden genindlæses: ingen kladder, filer, svar eller beskeder i kø i nogen samtale.
  window.__chatIdle = () => {
    const unsent = (c) => chatState.queuesByChat[c.id]?.length
      || (c.id !== chatState.activeChatId && (chatState.draftsByChat[c.id]?.trim() || chatState.attachmentsByChat[c.id]?.length));
    return !$('chat-input')?.value && !chatState.attachments.length && !chatState.streamingChats.size && !chatState.chats.some(unsent)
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
  setInterval(async () => {
    if (document.hidden || syncing) return;
    // Uden login spørges kun hvert 15. sekund.
    if (!$('login-screen').classList.contains('hidden') && ++skipped % 10) return;
    const chatView = $('view-chat');
    // I den nye opbygning er samtalelisten altid synlig og skal derfor altid holdes frisk.
    const listVisible = document.documentElement.classList.contains('shell');
    if (!chatView || (!chatView.classList.contains('active') && !listVisible)) return;
    syncing = true;
    try {
      const listData = await api('/api/chats', { signal: AbortSignal.timeout(10000) }).catch((err) => {
        if (err instanceof TypeError || err.name === 'TimeoutError' || /HTTP 50[234]/.test(err.message)) netState(false);
        throw err;
      });
      netState(true);
      window.__seenVersion?.(listData.version);
      const newChats = listData.chats || [];
      newChats.forEach((c) => {
        const prevCount = chatState.lastMsgCountByChat[c.id];
        if (prevCount !== undefined && c.message_count > prevCount && c.id !== chatState.activeChatId) {
          chatState.unreadChatIds.add(c.id);
          if (window.__notifyTaskDone) window.__notifyTaskDone(c.title, c.id);
        }
        chatState.lastMsgCountByChat[c.id] = c.message_count;
      });
      // Samtaler, der ikke er åbne: når svaret er færdigt på serveren, sendes den næste i køen.
      let ended = false;
      newChats.forEach((c) => {
        if (c.running || c.id === chatState.activeChatId || chatState.streamingChats.has(c.id)) return;
        if (chatState.activeRuns[c.id]) ended = delete chatState.activeRuns[c.id];
        sendNext(c.id);
      });
      const prevSig = chatState.chats.map((c) => `${c.id}:${c.updated_at}:${c.message_count}:${c.running}`).join('|');
      const nextSig = newChats.map((c) => `${c.id}:${c.updated_at}:${c.message_count}:${c.running}`).join('|');
      if (prevSig !== nextSig || ended) {
        chatState.chats = newChats;
        const badge = $('nav-chat-count');
        if (badge) badge.textContent = newChats.length;
        renderChatThreads();
      }
      // Opdatér aktiv chat + serverens live active_run (hvis vi ikke selv ejer SSE-streamen for denne chat, fx efter F5!)
      if (chatState.activeChatId && !chatState.streamingChats.has(chatState.activeChatId)) {
        const cid = chatState.activeChatId;
        const sent = chatState.sendCount[cid];
        const cdata = await api(`/api/chats/${cid}`, { signal: AbortSignal.timeout(10000) });
        // Er der sendt en besked eller åbnet en anden samtale imens, er svaret her forældet.
        if (chatState.activeChatId !== cid || chatState.streamingChats.has(cid) || chatState.sendCount[cid] !== sent) return;
        const fresh = cdata.chat;
        const srvRun = cdata.active_run;
        let runChanged = false;
        if (srvRun) {
          const prevRun = chatState.activeRuns[cid];
          const nextRun = {
            provider: srvRun.provider,
            model: srvRun.model,
            mode: srvRun.mode || 'auto',
            surface: srvRun.surface,
            startedAt: (srvRun.started_at || (Date.now() / 1000)) * 1000,
            status: srvRun.status || 'Arbejder...',
            thinking: srvRun.thinking || '',
            phases: srvRun.phases || [],
            tasks: srvRun.tasks || [],
            text: srvRun.partial_text || '',
          };
          const prevTaskSig = JSON.stringify(prevRun?.phases || prevRun?.tasks || []);
          const nextTaskSig = JSON.stringify(nextRun.phases || nextRun.tasks || []);
          if (!prevRun || prevRun.status !== nextRun.status || prevRun.text !== nextRun.text || prevRun.thinking !== nextRun.thinking || prevTaskSig !== nextTaskSig) {
            chatState.activeRuns[cid] = nextRun;
            runChanged = true;
          }
        } else if (chatState.activeRuns[cid]) {
          delete chatState.activeRuns[cid];
          runChanged = true;
        }
        const curMsgs = chatState.activeChat?.messages || [];
        const newMsgs = fresh?.messages || [];
        const msgChanged =
          curMsgs.length !== newMsgs.length ||
          (newMsgs.length > 0 && curMsgs[curMsgs.length - 1]?.content !== newMsgs[newMsgs.length - 1]?.content);
        if (msgChanged || runChanged) {
          chatState.activeChat = fresh;
          renderMessages(true);
          syncComposerControls();
        }
        if (!srvRun) sendNext(cid);
      }
    } catch {} finally {
      syncing = false;
    }
  }, 1500);
})();
