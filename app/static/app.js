(() => {
  if (/Electron/i.test(navigator.userAgent || '') && /Mac/i.test(navigator.platform || navigator.userAgent || '')) {
    document.documentElement.classList.add('electron-mac');
  }
  const state = {
    user: null,
    view: 'dashboard',
    sessions: [],
    activeSessionId: null,
    projects: [],
    clis: [],
    accounts: [],
    rc: [],
    term: null,
    fitAddon: null,
    ws: null,
    fontSize: 14,
  };

  const $ = (id) => document.getElementById(id);

  async function api(path, opts = {}) {
    const res = await fetch(path, {
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', ...(opts.headers || {}) },
      ...opts,
    });
    if (res.status === 401 && !path.startsWith('/api/auth/')) {
      showLogin();
      throw new Error('Ikke logget ind');
    }
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
    return data;
  }

  function esc(str) {
    return String(str ?? '').replace(/[&<>"']/g, (c) => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
    }[c]));
  }

  function hideSplash() {
    const sp = $('boot-splash');
    if (sp) sp.remove();
  }

  function showLogin() {
    hideSplash();
    $('app-shell').classList.add('hidden');
    $('login-screen').classList.remove('hidden');
    $('login-pass').focus();
  }

  function showApp(username) {
    hideSplash();
    state.user = username;
    $('current-user').textContent = username;
    if ($('pw-user')) $('pw-user').value = username;
    $('login-screen').classList.add('hidden');
    $('app-shell').classList.remove('hidden');
    setView('chat');
    refreshAll();
  }

  // --- Navigation ---
  const VIEW_TITLES = {
    dashboard: 'Oversigt',
    chat: 'Chat-Agent',
    history: 'Alle Samtaler',
    usage: 'Forbrug & Abonnementer',
    skills: 'Skills',
    mcp: 'MCP-kontrolpanel',
    schedules: 'Planlagte opgaver',
    terminal: 'Terminal',
    remote: 'Remote Control',
    accounts: 'Konti & Login',
    updates: 'CLI-opdateringer',
    projects: 'Projekter',
    machines: 'Maskiner & Docker',
    settings: 'Indstillinger',
  };

  function setView(name) {
    state.view = name;
    document.querySelectorAll('.nav-item').forEach((b) => b.classList.toggle('active', b.dataset.view === name));
    document.querySelectorAll('.view').forEach((v) => v.classList.toggle('active', v.id === `view-${name}`));
    $('topbar-title').textContent = VIEW_TITLES[name] || name;
    $('sidebar').classList.remove('open');

    if (name === 'terminal') {
      renderTerminalTabs();
      if (state.activeSessionId) {
        setTimeout(fitTerminal, 50);
      } else if (state.sessions.length > 0) {
        attachSession(state.sessions[0].id);
      }
    } else if (name === 'remote') {
      loadRemote();
    } else if (name === 'accounts') {
      loadAccounts();
    } else if (name === 'updates') {
      loadClis(false);
    } else if (name === 'projects') {
      renderProjects();
    } else if (name === 'settings') {
      loadTailscaleStatus();
    }
  }

  async function loadTailscaleStatus() {
    const box = $('ts-status-box');
    if (!box) return;
    try {
      const ts = await api('/api/tailscale/status');
      if (!ts.enabled) {
        box.innerHTML = '<span class="badge badge-muted">Ikke aktiveret i containeren</span>';
        return;
      }
      if (ts.auth_url) {
        box.innerHTML = `
          <div style="display:flex;flex-direction:column;gap:8px;">
            <div><span class="badge badge-warn">Afventer godkendelse i Tailscale</span></div>
            <a class="btn btn-primary btn-sm" style="align-self:flex-start;" href="${esc(ts.auth_url)}" target="_blank" rel="noopener">🔗 Godkend AI CLI Hub i Tailscale</a>
          </div>
        `;
      } else if (ts.backend_state === 'Running') {
        box.innerHTML = `
          <div style="display:flex;flex-direction:column;gap:6px;">
            <div><span class="badge badge-ok">● Forbundet via Tailscale</span> <strong>${esc(ts.hostname || '')}</strong></div>
            ${ts.https_url ? `<div>HTTPS + SSO: <a href="${esc(ts.https_url)}" target="_blank" rel="noopener" style="color:#60a5fa;">${esc(ts.https_url)}</a></div>` : ''}
            <div class="muted">IP: ${esc((ts.tailscale_ips || []).join(', '))} · Automatisk Tailscale-SSO aktiv</div>
          </div>
        `;
      } else {
        box.innerHTML = `<span class="badge badge-muted">${esc(ts.backend_state || ts.status || 'Starter...')}</span> ${esc(ts.detail || '')}`;
      }
    } catch (err) {
      box.textContent = `Fejl: ${err.message}`;
    }
  }
  $('ts-refresh-btn')?.addEventListener('click', loadTailscaleStatus);

  // --- Data Loaders ---
  async function refreshAll() {
    await Promise.allSettled([
      loadSystem(),
      loadProjects(),
      loadSessions(),
      loadClis(false),
      loadHubUpdate(false),
      loadRemote(),
      loadAccounts(),
    ]);
  }

  async function loadSystem() {
    const sys = await api('/api/system');
    $('host-sub').textContent = `${sys.hostname} · ${sys.cpu_count} tråde`;
    $('stats-grid').innerHTML = `
      <div class="stat-card">
        <div class="stat-label">CPU (${sys.cpu_count} tråde)</div>
        <div class="stat-val">${sys.cpu_percent}%</div>
        <div class="stat-sub">Load: ${sys.load.join(' / ')}</div>
      </div>
      <div class="stat-card">
        <div class="stat-label">Hukommelse (RAM)</div>
        <div class="stat-val">${sys.mem_used_gb} / ${sys.mem_total_gb} GB</div>
        <div class="stat-sub">${sys.mem_percent}% i brug</div>
      </div>
      <div class="stat-card">
        <div class="stat-label">Diskplads</div>
        <div class="stat-val">${sys.disk_free_gb} GB fri</div>
        <div class="stat-sub">${sys.disk_percent}% brugt af ${sys.disk_total_gb} GB</div>
      </div>
      <div class="stat-card">
        <div class="stat-label">Sessioner &amp; Remote</div>
        <div class="stat-val">${state.sessions.length} / ${state.rc.filter(r => r.running).length}</div>
        <div class="stat-sub">Terminal / Remote Control</div>
      </div>
    `;
    const netMap = [
      ['Anthropic API', sys.connectivity.anthropic_api],
      ['OpenAI API', sys.connectivity.openai_api],
      ['GitHub', sys.connectivity.github],
      ['npm Registry', sys.connectivity.npmjs],
    ];
    $('dash-net').innerHTML = netMap.map(([label, ok]) =>
      `<span class="badge ${ok ? 'badge-ok' : 'badge-err'}">${ok ? '●' : '○'} ${esc(label)}</span>`
    ).join('');
  }

  async function loadProjects() {
    const data = await api('/api/projects');
    state.projects = data.projects || [];
    const options = state.projects.map((p) =>
      `<option value="${esc(p.path)}">[${esc(p.group)}] ${esc(p.name)}</option>`
    ).join('');
    $('ql-project').innerHTML = options || '<option value="/home/aihub">/home/aihub</option>';
    $('ns-cwd').innerHTML = options || '<option value="/home/aihub">/home/aihub</option>';
    renderProjects();
  }

  function renderProjects() {
    const q = ($('proj-search').value || '').toLowerCase();
    const list = state.projects.filter((p) =>
      !q || p.name.toLowerCase().includes(q) || p.group.toLowerCase().includes(q) || p.path.toLowerCase().includes(q)
    );
    $('projects-list').innerHTML = list.slice(0, 120).map((p) => `
      <div class="list-row">
        <div>
          <div class="card-title">${esc(p.name)} ${p.is_git ? '<span class="badge badge-muted">git</span>' : ''}</div>
          <div class="muted">${esc(p.path)}</div>
        </div>
        <div class="btn-row">
          <button class="btn btn-ghost btn-sm" onclick="window.__openProj('claude-primary', '${esc(p.path)}')">Claude</button>
          <button class="btn btn-ghost btn-sm" onclick="window.__openProj('codex', '${esc(p.path)}')">Codex</button>
          <button class="btn btn-ghost btn-sm" onclick="window.__openProj('agy', '${esc(p.path)}')">Antigravity</button>
          <button class="btn btn-ghost btn-sm" onclick="window.__openProj('bash', '${esc(p.path)}')">Shell</button>
        </div>
      </div>
    `).join('') || '<div class="muted">Ingen projekter fundet.</div>';
  }

  window.__openProj = async (preset, cwd) => {
    const data = await api('/api/sessions', {
      method: 'POST',
      body: JSON.stringify({ preset, cwd }),
    });
    await loadSessions();
    setView('terminal');
    attachSession(data.session.id);
  };

  window.__openTerminalSession = async (sid) => {
    await loadSessions();
    setView('terminal');
    attachSession(sid);
  };

  async function loadSessions() {
    const data = await api('/api/sessions');
    state.sessions = data.sessions || [];
    if ($('nav-sess-count')) $('nav-sess-count').textContent = state.sessions.length;
    renderDashboardSessions();
    renderTerminalTabs();
  }

  function renderDashboardSessions() {
    if (!state.sessions.length) {
      $('dash-sessions').innerHTML = '<div class="muted">Ingen aktive sessioner endnu. Brug Hurtig start ovenfor.</div>';
      return;
    }
    $('dash-sessions').innerHTML = state.sessions.map((s) => `
      <div class="list-row">
        <div>
          <div class="card-title"><span style="color:${esc(s.color)}">●</span> ${esc(s.title)}</div>
          <div class="muted">${esc(s.cwd)}</div>
        </div>
        <div class="btn-row">
          <button class="btn btn-primary btn-sm" onclick="window.__attach('${esc(s.id)}')">Åbn</button>
          <button class="btn btn-danger btn-sm" onclick="window.__kill('${esc(s.id)}')">Luk</button>
        </div>
      </div>
    `).join('');
  }

  window.__attach = (sid) => {
    setView('terminal');
    attachSession(sid);
  };

  window.__kill = async (sid) => {
    await api(`/api/sessions/${sid}`, { method: 'DELETE' });
    if (state.activeSessionId === sid) {
      disconnectTerminal();
      state.activeSessionId = null;
    }
    await loadSessions();
    if (state.view === 'terminal' && state.sessions.length > 0 && !state.activeSessionId) {
      attachSession(state.sessions[0].id);
    }
  };

  // --- Terminal (xterm.js + WS) ---
  function renderTerminalTabs() {
    $('term-tabs').innerHTML = state.sessions.map((s) => `
      <div class="term-tab ${s.id === state.activeSessionId ? 'active' : ''}" onclick="window.__attach('${esc(s.id)}')">
        <span class="term-tab-dot" style="background:${esc(s.color)}"></span>
        <span>${esc(s.title)}</span>
        <button class="term-tab-close" onclick="event.stopPropagation(); window.__kill('${esc(s.id)}')" title="Afslut session">✕</button>
      </div>
    `).join('');
    const hasActive = Boolean(state.activeSessionId);
    $('term-empty').classList.toggle('hidden', hasActive);
    $('xterm-container').classList.toggle('hidden', !hasActive);
  }

  function disconnectTerminal() {
    if (state.ws) {
      try { state.ws.close(); } catch {}
      state.ws = null;
    }
    if (state.term) {
      try { state.term.dispose(); } catch {}
      state.term = null;
    }
    $('xterm-container').innerHTML = '';
  }

  function fitTerminal() {
    if (!state.term || !state.fitAddon) return;
    try {
      state.fitAddon.fit();
      if (state.ws && state.ws.readyState === WebSocket.OPEN) {
        state.ws.send(`\x00RESIZE:${state.term.cols},${state.term.rows}`);
      }
    } catch {}
  }

  function attachSession(sid) {
    if (state.activeSessionId === sid && state.ws && state.ws.readyState === WebSocket.OPEN) {
      fitTerminal();
      state.term?.focus();
      return;
    }
    disconnectTerminal();
    state.activeSessionId = sid;
    renderTerminalTabs();

    const term = new window.Terminal({
      fontSize: state.fontSize,
      fontFamily: 'ui-monospace, SFMono-Regular, Menlo, Consolas, monospace',
      cursorBlink: true,
      scrollback: 10000,
      theme: {
        background: document.documentElement.classList.contains('shell') ? '#17181a' : '#090d14',
        foreground: '#e6edf7',
        cursor: '#60a5fa',
      },
    });
    const fitAddon = new window.FitAddon.FitAddon();
    term.loadAddon(fitAddon);
    if (window.WebLinksAddon) {
      term.loadAddon(new window.WebLinksAddon.WebLinksAddon());
    }
    term.open($('xterm-container'));
    state.term = term;
    state.fitAddon = fitAddon;

    const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
    const ws = new WebSocket(`${proto}//${location.host}/ws/terminal/${sid}`);
    state.ws = ws;

    ws.onopen = () => {
      fitTerminal();
      term.focus();
    };
    ws.onmessage = (ev) => term.write(ev.data);
    ws.onclose = () => {
      term.write('\r\n\x1b[33m[Forbindelse lukket — klik på fanen for at genoprette]\x1b[0m\r\n');
    };
    term.onData((data) => {
      if (ws.readyState === WebSocket.OPEN) ws.send(data);
    });
  }

  window.addEventListener('resize', () => {
    if (state.view === 'terminal') fitTerminal();
  });

  // --- CLIs & Updates ---
  let hubUpdInfo = null;
  let hubReconnectTimer = null;

  function updateSidebarUpdBadge() {
    const anyCli = (state.clis || []).some((c) => c.update_available);
    const anyHub = Boolean(hubUpdInfo && hubUpdInfo.update_available);
    $('nav-upd-badge')?.classList.toggle('hidden', !(anyCli || anyHub));
  }

  function fmtElapsedSec(sec) {
    const s = Math.max(0, Math.floor(Number(sec || 0)));
    if (s < 60) return `${s}s`;
    const m = Math.floor(s / 60);
    if (m < 60) return `${m}m ${s % 60}s`;
    return `${Math.floor(m / 60)}t ${m % 60}m`;
  }

  function renderHubUpdateBox(info) {
    const box = $('hub-update-box');
    if (!box || !info) return;
    const job = info.job || {};
    const agents = info.active_agents || [];
    const waiting = job.status === 'waiting_for_agents';
    const busy = job.status === 'running' || job.status === 'restarting' || waiting;
    const badgeCls = info.update_available ? 'badge-warn' : 'badge-ok';
    const badgeTxt = info.update_available
      ? `Ny version klar: v${info.latest_version}`
      : `Opdateret (v${info.current_version})`;
    const runBtn = $('hub-upd-run-btn');
    const rebBtn = $('hub-upd-rebuild-btn');
    if (runBtn) {
      runBtn.disabled = busy || !info.can_self_update;
      runBtn.textContent = waiting ? '⏳ Venter på agenter...' : (busy ? 'Opdaterer...' : (info.update_available ? `⬆ Opdatér til v${info.latest_version}` : '⬆ Opdatér Hub'));
    }
    if (rebBtn) {
      rebBtn.disabled = busy || !info.can_self_update;
    }

    let html = `
      <div class="card" style="gap:10px;">
        <div class="card-top">
          <div>
            <div class="card-title">AI CLI Hub <code>v${esc(info.current_version)}</code></div>
            <div class="muted">
              Seneste på GitHub (${esc(info.channel)}): <strong>${esc(info.latest_tag || '—')}</strong>
              ${info.release_url ? ` · <a href="${esc(info.release_url)}" target="_blank" rel="noopener" style="color:#60a5fa;">Release notes ↗</a>` : ''}
            </div>
          </div>
          <span class="badge ${badgeCls}">${esc(badgeTxt)}</span>
        </div>
    `;
    if (agents.length && !waiting) {
      html += `<div class="muted" style="font-size:12px;color:#fbbf24;">⚠️ ${agents.length} aktiv(e) agent(er) arbejder lige nu — sikkerheds-guard beskytter mod utilsigtet genstart.</div>`;
    }
    if (waiting) {
      html += `
        <div class="upd-guard-row" style="flex-direction:column;align-items:stretch;gap:8px;">
          <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;">
            <strong>⏳ Image er klar — venter på at ${agents.length || 1} aktiv(e) agent(er) bliver færdige</strong>
            <div class="btn-row">
              <button class="btn btn-danger btn-sm" onclick="window.__hubForceRestart()">⚡ Genstart nu alligevel</button>
              <button class="btn btn-ghost btn-sm" onclick="window.__hubCancelWait()">✕ Annullér</button>
            </div>
          </div>
          ${agents.map((a) => `<div class="muted" style="font-size:12px;">● <strong>${esc(a.title)}</strong> (${esc(a.provider)} · ${esc(a.status)} · ${fmtElapsedSec(a.elapsed_s)})</div>`).join('')}
        </div>
      `;
    }
    if (info.release_notes) {
      html += `<pre class="log-pre" style="max-height:110px;opacity:0.9;">${esc(info.release_notes)}</pre>`;
    }
    if (!info.can_self_update) {
      html += `<div class="muted" style="font-size:12px;">Automatisk 1-klik opdatering er kun aktiv når host-adgang er konfigureret. Opdatér manuelt med: <code>docker compose pull && docker compose up -d</code></div>`;
    }
    if (job.phase || job.log) {
      const stBadge = job.status === 'error' ? 'badge-err' : job.status === 'done' ? 'badge-ok' : 'badge-warn';
      html += `
        <div style="display:flex;align-items:center;gap:8px;">
          <span class="badge ${stBadge}">${esc(job.status || 'info')}</span>
          <span style="font-size:12.5px;">${esc(job.phase || '')}</span>
        </div>
      `;
      if (job.log) {
        html += `<pre class="log-pre" style="max-height:180px;">${esc(job.log)}</pre>`;
      }
    }
    html += `</div>`;
    box.innerHTML = html;
  }

  function startHubReconnectPoll(prevVersion) {
    if (hubReconnectTimer) return;
    let sawDown = false;
    let ticks = 0;
    hubReconnectTimer = setInterval(async () => {
      ticks++;
      try {
        const res = await fetch('/api/health', { cache: 'no-store' });
        if (res.ok) {
          const h = await res.json().catch(() => ({}));
          if (sawDown || (h.version && h.version !== prevVersion) || (h.uptime_s !== undefined && h.uptime_s < 12 && ticks > 2)) {
            clearInterval(hubReconnectTimer);
            hubReconnectTimer = null;
            const box = $('hub-update-box');
            if (box) {
              box.innerHTML = `<div class="card"><span class="badge badge-ok">✓ AI CLI Hub v${esc(h.version || '')} er oppe igen — genindlæser siden...</span></div>`;
            }
            setTimeout(() => location.reload(), 900);
          }
        } else {
          sawDown = true;
        }
      } catch {
        sawDown = true;
      }
      if (ticks > 60) {
        clearInterval(hubReconnectTimer);
        hubReconnectTimer = null;
      }
    }, 1500);
  }

  async function pollHubUpdateStatus(prevVersion) {
    try {
      const st = await api('/api/hub/update/status');
      if (hubUpdInfo) {
        hubUpdInfo.job = st.job;
        hubUpdInfo.active_agents = st.active_agents || [];
        renderHubUpdateBox(hubUpdInfo);
      }
      if (st.job?.status === 'running' || st.job?.status === 'waiting_for_agents') {
        setTimeout(() => pollHubUpdateStatus(prevVersion), 1500);
      } else if (st.job?.status === 'restarting') {
        startHubReconnectPoll(prevVersion);
      }
    } catch {
      startHubReconnectPoll(prevVersion);
    }
  }

  async function loadHubUpdate(force) {
    const ch = $('hub-upd-channel')?.value || 'beta';
    try {
      hubUpdInfo = await api(`/api/hub/update?refresh=${force ? 'true' : 'false'}&channel=${encodeURIComponent(ch)}`);
      renderHubUpdateBox(hubUpdInfo);
      updateSidebarUpdBadge();
      if (hubUpdInfo.job?.status === 'running' || hubUpdInfo.job?.status === 'waiting_for_agents') {
        setTimeout(() => pollHubUpdateStatus(hubUpdInfo.current_version), 1500);
      } else if (hubUpdInfo.job?.status === 'restarting') {
        startHubReconnectPoll(hubUpdInfo.current_version);
      }
    } catch (err) {
      if ($('hub-update-box')) $('hub-update-box').textContent = `Kunne ikke tjekke opdatering: ${err.message}`;
    }
  }

  let pendingGuardSource = null;

  function openUpdateGuardModal(agents, source) {
    pendingGuardSource = source;
    const list = $('upd-guard-list');
    if (list) {
      list.innerHTML = agents.map((a) => `
        <div class="upd-guard-row">
          <span class="pulse-dot"></span>
          <div style="min-width:0;flex:1;">
            <div style="font-weight:600;font-size:13px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${esc(a.title || a.chat_id)}</div>
            <div class="muted" style="font-size:11.5px;">${esc(a.provider || '')}${a.model ? ' · ' + esc(a.model) : ''} · ${esc(a.status || 'Arbejder...')} · ${fmtElapsedSec(a.elapsed_s)}</div>
          </div>
        </div>
      `).join('');
    }
    $('upd-guard-modal')?.classList.remove('hidden');
  }

  async function executeHubUpdate(source, restartPolicy) {
    const ch = $('hub-upd-channel')?.value || 'beta';
    const prevVer = hubUpdInfo?.current_version || '';
    try {
      const res = await api('/api/hub/update', {
        method: 'POST',
        body: JSON.stringify({ source, channel: ch, restart_policy: restartPolicy }),
      });
      if (res.blocked && res.active_agents?.length) {
        openUpdateGuardModal(res.active_agents, source);
        return;
      }
      if (hubUpdInfo) {
        hubUpdInfo.job = res.job;
        hubUpdInfo.active_agents = res.active_agents || [];
        renderHubUpdateBox(hubUpdInfo);
      }
      setTimeout(() => pollHubUpdateStatus(prevVer), 1000);
    } catch (err) {
      alert(`Opdatering fejlede: ${err.message}`);
    }
  }

  async function triggerHubUpdate(source) {
    const ch = $('hub-upd-channel')?.value || 'beta';
    try {
      const fresh = await api(`/api/hub/update?refresh=false&channel=${encodeURIComponent(ch)}`);
      hubUpdInfo = fresh;
      renderHubUpdateBox(fresh);
      if (fresh.active_agents && fresh.active_agents.length > 0) {
        openUpdateGuardModal(fresh.active_agents, source);
        return;
      }
    } catch {}
    const msg = source === 'local'
      ? 'Genbyg og genstart AI CLI Hub fra lokal kildekode? (Tager ca. 5-10 sek., alle chats og terminaler bevares)'
      : 'Opdatér og genstart AI CLI Hub nu? (Tager backup først og genstarter på ca. 5-15 sek.)';
    if (!confirm(msg)) return;
    await executeHubUpdate(source, 'ask');
  }

  window.__hubForceRestart = async () => {
    if (!confirm('Genstart AI CLI Hub med det samme? Aktive agenter vil blive afbrudt.')) return;
    await api('/api/hub/update/force-restart', { method: 'POST' });
    pollHubUpdateStatus(hubUpdInfo?.current_version || '');
  };

  window.__hubCancelWait = async () => {
    await api('/api/hub/update/cancel', { method: 'POST' });
    setTimeout(() => loadHubUpdate(false), 400);
  };

  $('upd-guard-close-btn')?.addEventListener('click', () => $('upd-guard-modal')?.classList.add('hidden'));
  $('upd-guard-cancel-btn')?.addEventListener('click', () => $('upd-guard-modal')?.classList.add('hidden'));
  $('upd-guard-wait-btn')?.addEventListener('click', async () => {
    $('upd-guard-modal')?.classList.add('hidden');
    if (pendingGuardSource) await executeHubUpdate(pendingGuardSource, 'wait');
  });
  $('upd-guard-force-btn')?.addEventListener('click', async () => {
    $('upd-guard-modal')?.classList.add('hidden');
    if (pendingGuardSource) await executeHubUpdate(pendingGuardSource, 'force');
  });

  async function loadClis(force) {
    const data = await api(`/api/clis?refresh=${force ? 'true' : 'false'}`);
    state.clis = data.clis || [];
    updateSidebarUpdBadge();

    $('dash-clis').innerHTML = state.clis.map((c) => `
      <div class="list-row">
        <div>
          <div class="card-title">${esc(c.name)}</div>
          <div class="muted">${esc(c.version || 'Ikke installeret')}${c.latest ? ` · nyeste ${esc(c.latest)}` : ''}</div>
        </div>
        <span class="badge ${!c.installed ? 'badge-err' : c.update_available ? 'badge-warn' : 'badge-ok'}">
          ${!c.installed ? 'Mangler' : c.update_available ? 'Opdatering klar' : 'Opdateret'}
        </span>
      </div>
    `).join('');

    $('updates-list').innerHTML = state.clis.map((c) => {
      const running = c.job && c.job.status === 'running';
      return `
        <div class="card">
          <div class="card-top">
            <div>
              <div class="card-title">${esc(c.name)}</div>
              <div class="muted">${esc(c.vendor)} · ${esc(c.path || '—')}</div>
            </div>
            <span class="badge ${!c.installed ? 'badge-err' : c.update_available ? 'badge-warn' : 'badge-ok'}">
              ${esc(c.version || 'Ikke installeret')}
            </span>
          </div>
          <div class="muted">Nyeste version: <strong>${esc(c.latest || 'Tjekkes via CLI')}</strong></div>
          ${c.can_update ? `
            <button class="btn ${c.update_available ? 'btn-primary' : 'btn-ghost'} btn-sm" ${running ? 'disabled' : ''} onclick="window.__updateCli('${esc(c.id)}')">
              ${running ? 'Opdaterer...' : 'Opdatér nu'}
            </button>
          ` : ''}
          ${c.job && c.job.output ? `<pre class="log-pre" style="max-height:140px;">${esc(c.job.output)}</pre>` : ''}
        </div>
      `;
    }).join('');

    if (state.clis.some((c) => c.job && c.job.status === 'running')) {
      setTimeout(() => loadClis(false), 2000);
    }
  }

  window.__updateCli = async (cliId) => {
    await api(`/api/clis/${cliId}/update`, { method: 'POST' });
    loadClis(false);
  };

  // --- Accounts ---
  async function loadAccounts() {
    const data = await api('/api/accounts');
    state.accounts = data.accounts || [];
    $('accounts-list').innerHTML = state.accounts.map((a) => `
      <div class="card">
        <div class="card-top">
          <div>
            <div class="card-title">${esc(a.name)}</div>
            <div class="muted">${esc(a.subtitle)}</div>
          </div>
          <span class="badge ${a.logged_in ? 'badge-ok' : 'badge-err'}">
            ${a.logged_in ? 'Logget ind' : 'Ikke logget ind'}
          </span>
        </div>
        <div class="muted">${esc(a.detail)}</div>
        <div class="btn-row">
          <button class="btn btn-primary btn-sm" onclick="window.__loginAccount('${esc(a.id)}')">
            ${a.logged_in ? 'Gen-log ind / Skift konto' : 'Log ind nu'}
          </button>
        </div>
      </div>
    `).join('');
  }

  window.__loginAccount = async (accId) => {
    const data = await api(`/api/accounts/${accId}/login`, { method: 'POST' });
    await loadSessions();
    setView('terminal');
    attachSession(data.session.id);
  };

  // --- Remote Control ---
  async function loadRemote() {
    const data = await api('/api/rc');
    state.rc = data.services || [];
    const upCount = state.rc.filter((r) => r.running).length;
    if ($('nav-rc-count')) $('nav-rc-count').textContent = upCount;

    $('rc-list').innerHTML = state.rc.map((r) => `
      <div class="card">
        <div class="card-top">
          <div>
            <div class="card-title">${esc(r.name)}</div>
            <div class="muted">${esc(r.cwd)}</div>
          </div>
          <span class="badge ${r.running ? 'badge-ok' : 'badge-muted'}">
            ${r.running ? 'Kører' : 'Stoppet'}
          </span>
        </div>
        ${r.remote_url ? `<div><a href="${esc(r.remote_url)}" target="_blank" rel="noopener" style="color:#60a5fa;word-break:break-all;font-size:12px;">${esc(r.remote_url)}</a></div>` : ''}
        <div class="btn-row">
          ${r.running
            ? `<button class="btn btn-danger btn-sm" onclick="window.__rcStop('${esc(r.id)}')">Stop</button>`
            : `<button class="btn btn-ok btn-sm" onclick="window.__rcStart('${esc(r.id)}')">Start</button>`
          }
          <button class="btn btn-ghost btn-sm" onclick="window.__rcLogs('${esc(r.id)}', '${esc(r.name)}')">Logs</button>
          <label style="display:inline-flex;align-items:center;gap:5px;font-size:12px;color:var(--muted);margin-left:auto;cursor:pointer;">
            <input type="checkbox" ${r.autostart ? 'checked' : ''} onchange="window.__rcAuto('${esc(r.id)}', this.checked)" />
            Autostart
          </label>
        </div>
      </div>
    `).join('');
  }

  window.__rcStart = async (id) => { await api(`/api/rc/${id}/start`, { method: 'POST' }); loadRemote(); };
  window.__rcStop = async (id) => { await api(`/api/rc/${id}/stop`, { method: 'POST' }); loadRemote(); };
  window.__rcAuto = async (id, enabled) => {
    await api(`/api/rc/${id}/autostart`, { method: 'POST', body: JSON.stringify({ enabled }) });
  };
  window.__rcLogs = async (id, name) => {
    const data = await api(`/api/rc/${id}/logs`);
    $('log-modal-title').textContent = `Log · ${name}`;
    $('log-modal-pre').textContent = data.logs || '(Tom)';
    $('log-modal').classList.remove('hidden');
  };

  // --- Event wiring ---
  document.querySelectorAll('.nav-item').forEach((btn) =>
    btn.addEventListener('click', () => setView(btn.dataset.view))
  );
  document.querySelectorAll('[data-goto]').forEach((btn) =>
    btn.addEventListener('click', () => setView(btn.dataset.goto))
  );
  function toggleSidebar() {
    const sb = $('sidebar');
    if (window.innerWidth <= 820) {
      sb.classList.toggle('open');
    } else {
      const collapsed = sb.classList.toggle('collapsed');
      try { localStorage.setItem('aihub_sidebar_collapsed', collapsed ? '1' : '0'); } catch {}
      setTimeout(() => { if (state.view === 'terminal') fitTerminal(); }, 220);
    }
  }
  $('open-menu-btn').onclick = toggleSidebar;
  $('close-menu-btn').onclick = () => $('sidebar').classList.remove('open');
  try {
    if (localStorage.getItem('aihub_sidebar_collapsed') === '1' && window.innerWidth > 820) {
      $('sidebar').classList.add('collapsed');
    }
  } catch {}
  window.addEventListener('keydown', (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'b') {
      e.preventDefault();
      toggleSidebar();
    }
  });

  $('login-form').onsubmit = async (e) => {
    e.preventDefault();
    $('login-error').classList.add('hidden');
    try {
      const data = await api('/api/auth/login', {
        method: 'POST',
        body: JSON.stringify({
          username: $('login-user').value.trim(),
          password: $('login-pass').value,
        }),
      });
      $('login-pass').value = '';
      showApp(data.username);
    } catch (err) {
      $('login-error').textContent = err.message;
      $('login-error').classList.remove('hidden');
    }
  };

  $('logout-btn').onclick = async () => {
    await api('/api/auth/logout', { method: 'POST' });
    disconnectTerminal();
    showLogin();
  };

  $('ql-start-btn').onclick = async () => {
    const data = await api('/api/sessions', {
      method: 'POST',
      body: JSON.stringify({ preset: $('ql-cli').value, cwd: $('ql-project').value }),
    });
    await loadSessions();
    setView('terminal');
    attachSession(data.session.id);
  };

  function openNewModal() { $('new-session-modal').classList.remove('hidden'); }
  function closeNewModal() { $('new-session-modal').classList.add('hidden'); }
  $('quick-new-btn').onclick = openNewModal;
  $('term-new-btn').onclick = openNewModal;
  $('term-empty-new').onclick = openNewModal;
  $('modal-close-btn').onclick = closeNewModal;
  $('modal-cancel-btn').onclick = closeNewModal;
  $('log-close-btn').onclick = () => $('log-modal').classList.add('hidden');

  $('new-session-form').onsubmit = async (e) => {
    e.preventDefault();
    const data = await api('/api/sessions', {
      method: 'POST',
      body: JSON.stringify({
        preset: $('ns-preset').value,
        cwd: $('ns-cwd').value,
        title: $('ns-title').value.trim() || null,
      }),
    });
    $('ns-title').value = '';
    closeNewModal();
    await loadSessions();
    setView('terminal');
    attachSession(data.session.id);
  };

  $('term-font-inc').onclick = () => {
    state.fontSize = Math.min(24, state.fontSize + 1);
    if (state.term) { state.term.options.fontSize = state.fontSize; fitTerminal(); }
  };
  $('term-font-dec').onclick = () => {
    state.fontSize = Math.max(10, state.fontSize - 1);
    if (state.term) { state.term.options.fontSize = state.fontSize; fitTerminal(); }
  };
  $('term-keys').querySelectorAll('button').forEach((b) => {
    b.onclick = () => {
      if (state.ws && state.ws.readyState === WebSocket.OPEN) {
        state.ws.send(b.dataset.seq);
        state.term?.focus();
      }
    };
  });

  $('rc-refresh-btn').onclick = loadRemote;
  document.querySelectorAll('[data-rc-restart]').forEach((btn) => {
    btn.onclick = async () => {
      if (!confirm('Genstart alle Remote Control-agenter, der kører nu? Det, de er i gang med, bliver afbrudt.')) return;
      const label = btn.textContent;
      btn.disabled = true;
      btn.textContent = 'Genstarter…';
      try {
        const r = await api('/api/rc/restart-all', { method: 'POST' });
        const lines = [];
        if (r.restarted.length) lines.push(`Genstartet: ${r.restarted.join(', ')}`);
        if (r.failed.length) lines.push(`Kunne ikke startes igen: ${r.failed.join(', ')}`);
        alert(lines.join('\n') || 'Der kører ingen agenter lige nu.');
      } catch (err) {
        alert(`Agenterne kunne ikke genstartes: ${err.message || err}`);
      }
      btn.disabled = false;
      btn.textContent = label;
      loadRemote();
    };
  });
  $('acc-refresh-btn').onclick = loadAccounts;
  $('hub-upd-check-btn')?.addEventListener('click', () => loadHubUpdate(true));
  $('hub-upd-channel')?.addEventListener('change', () => loadHubUpdate(true));
  $('hub-upd-run-btn')?.addEventListener('click', () => triggerHubUpdate('auto'));
  $('hub-upd-rebuild-btn')?.addEventListener('click', () => triggerHubUpdate('local'));
  $('upd-check-btn').onclick = () => loadClis(true);
  $('upd-all-btn').onclick = async () => {
    await api('/api/clis/update-all', { method: 'POST' });
    loadClis(false);
  };
  $('proj-search').oninput = renderProjects;

  $('oauth-send-btn').onclick = async () => {
    const url = $('oauth-url-input').value.trim();
    if (!url) return;
    $('oauth-result').textContent = 'Sender callback til CLI...';
    try {
      const res = await api('/api/auth/oauth-callback', {
        method: 'POST',
        body: JSON.stringify({ url }),
      });
      $('oauth-result').textContent = `OK (HTTP ${res.status_code}) — login-callback leveret!`;
      $('oauth-url-input').value = '';
      setTimeout(loadAccounts, 1500);
    } catch (err) {
      $('oauth-result').textContent = `Fejl: ${err.message}`;
    }
  };

  $('pw-form').onsubmit = async (e) => {
    e.preventDefault();
    $('pw-msg').textContent = 'Gemmer...';
    try {
      const newUser = $('pw-user').value.trim();
      const newPass = $('pw-new').value;
      await api('/api/auth/password', {
        method: 'POST',
        body: JSON.stringify({
          current_password: $('pw-cur').value,
          new_password: newPass || null,
          new_username: newUser || null,
        }),
      });
      $('pw-msg').textContent = 'Gemt — log ind igen med dine nye oplysninger.';
      if (newUser) $('login-user').value = newUser;
      $('pw-cur').value = '';
      $('pw-new').value = '';
      setTimeout(showLogin, 1200);
    } catch (err) {
      $('pw-msg').textContent = `Fejl: ${err.message}`;
    }
  };

  // Boot
  (async () => {
    try {
      const me = await api('/api/auth/me');
      if (me.authenticated) showApp(me.username);
      else showLogin();
    } catch {
      showLogin();
    }
  })();

  setInterval(() => {
    if (state.user && state.view === 'dashboard') {
      loadSystem();
      loadSessions();
    }
  }, 15000);
})();
