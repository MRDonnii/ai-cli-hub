(() => {
  const $ = (id) => document.getElementById(id);

  async function api(path, opts = {}) {
    const res = await fetch(path, {
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', ...(opts.headers || {}) },
      ...opts,
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
    return data;
  }

  function esc(str) {
    return String(str ?? '').replace(/[&<>"']/g, (c) => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
    }[c]));
  }

  // ==================== 1. GIT & FIL-PANEL ====================
  function colorizeDiff(raw) {
    return String(raw || '').split('\n').map((ln) => {
      const e = esc(ln);
      if (ln.startsWith('+') && !ln.startsWith('+++')) return `<span class="diff-add">${e}</span>`;
      if (ln.startsWith('-') && !ln.startsWith('---')) return `<span class="diff-del">${e}</span>`;
      if (ln.startsWith('@@')) return `<span class="diff-hunk">${e}</span>`;
      return e;
    }).join('\n');
  }

  async function refreshGitDrawer() {
    const drawer = $('git-drawer');
    if (!drawer || drawer.classList.contains('hidden')) return;
    const cwd = $('chat-cwd')?.value || '/home/aihub/projects';
    $('git-drawer-cwd').textContent = cwd;
    const body = $('git-drawer-files');
    body.innerHTML = '<div class="muted">Læser git status...</div>';
    try {
      const st = await api(`/api/git/status?cwd=${encodeURIComponent(cwd)}`);
      if (!st.is_repo) {
        $('git-branch-badge').textContent = 'Ikke git-repo';
        body.innerHTML = '<div class="muted">Denne mappe er ikke et Git-repository.</div>';
        $('git-diff-box').innerHTML = '';
        return;
      }
      $('git-branch-badge').textContent = `⎇ ${st.branch}${st.ahead ? ` ↑${st.ahead}` : ''}${st.behind ? ` ↓${st.behind}` : ''}`;
      if (!st.files.length) {
        body.innerHTML = '<div class="muted">✓ Rent arbejdstræ (ingen ændringer).</div>';
      } else {
        body.innerHTML = st.files.map((f) => `
          <div class="git-file-row" data-path="${esc(f.path)}" onclick="window.__loadGitDiff(this.dataset.path)">
            <span class="badge badge-warn">${esc(f.status)}</span>
            <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${esc(f.path)}</span>
          </div>
        `).join('');
      }
      window.__loadGitDiff('');
    } catch (err) {
      body.innerHTML = `<div class="error-box">${esc(err.message)}</div>`;
    }
  }

  window.__loadGitDiff = async (file) => {
    const cwd = $('chat-cwd')?.value || '/home/aihub/projects';
    const box = $('git-diff-box');
    box.innerHTML = 'Indlæser diff...';
    try {
      const res = await api(`/api/git/diff?cwd=${encodeURIComponent(cwd)}&file=${encodeURIComponent(file || '')}`);
      box.innerHTML = colorizeDiff(res.diff);
    } catch (err) {
      box.textContent = err.message;
    }
  };

  $('chat-git-toggle')?.addEventListener('click', () => {
    $('git-drawer')?.classList.toggle('hidden');
    refreshGitDrawer();
  });
  $('git-close-btn')?.addEventListener('click', () => $('git-drawer')?.classList.add('hidden'));
  $('git-refresh-btn')?.addEventListener('click', refreshGitDrawer);
  $('chat-cwd')?.addEventListener('change', refreshGitDrawer);

  async function doGitCommit(push) {
    const cwd = $('chat-cwd')?.value || '/home/aihub/projects';
    const msg = ($('git-commit-msg')?.value || '').trim();
    if (!msg) { $('git-commit-status').textContent = 'Skriv en commit-besked først.'; return; }
    $('git-commit-status').textContent = push ? 'Committer & pusher...' : 'Committer...';
    try {
      await api('/api/git/commit', { method: 'POST', body: JSON.stringify({ cwd, message: msg, push }) });
      $('git-commit-msg').value = '';
      $('git-commit-status').textContent = push ? '✓ Committed og pushed!' : '✓ Committed!';
      refreshGitDrawer();
    } catch (err) {
      $('git-commit-status').textContent = `Fejl: ${err.message}`;
    }
  }
  $('git-commit-btn')?.addEventListener('click', () => doGitCommit(false));
  $('git-push-btn')?.addEventListener('click', () => doGitCommit(true));

  // ==================== 2. DUAL-AI SAMMENLIGN ====================
  $('chat-compare-btn')?.addEventListener('click', () => {
    const pSrc = $('chat-provider');
    if (pSrc && $('cmp-left-prov')) {
      $('cmp-left-prov').innerHTML = pSrc.innerHTML;
      $('cmp-right-prov').innerHTML = pSrc.innerHTML;
      $('cmp-left-prov').value = 'claude-primary';
      $('cmp-right-prov').value = 'codex';
    }
    const curInp = ($('chat-input')?.value || '').trim();
    if (curInp && $('cmp-prompt')) $('cmp-prompt').value = curInp;
    $('compare-modal')?.classList.remove('hidden');
  });
  $('compare-close-btn')?.addEventListener('click', () => $('compare-modal')?.classList.add('hidden'));

  $('compare-run-btn')?.addEventListener('click', async () => {
    const prompt = ($('cmp-prompt')?.value || '').trim();
    if (!prompt) return;
    const btn = $('compare-run-btn');
    btn.disabled = true;
    btn.textContent = 'Kører begge modeller parallelt...';
    $('cmp-left-out').textContent = 'Venter på svar...';
    $('cmp-right-out').textContent = 'Venter på svar...';
    try {
      const res = await api('/api/chat/compare', {
        method: 'POST',
        body: JSON.stringify({
          prompt,
          cwd: $('chat-cwd')?.value || '/home/aihub/projects',
          left_provider: $('cmp-left-prov').value,
          right_provider: $('cmp-right-prov').value,
        }),
      });
      $('cmp-left-head').textContent = `${res.left.provider} · ${res.left.model || 'default'}`;
      $('cmp-right-head').textContent = `${res.right.provider} · ${res.right.model || 'default'}`;
      $('cmp-left-out').textContent = res.left.content || '(Tomt svar)';
      $('cmp-right-out').textContent = res.right.content || '(Tomt svar)';
    } catch (err) {
      $('cmp-left-out').textContent = `Fejl: ${err.message}`;
    } finally {
      btn.disabled = false;
      btn.textContent = '⚔️ Kør sammenligning';
    }
  });

  // ==================== 3. MCP KONTROLPANEL ====================
  async function loadMcp() {
    const el = $('mcp-list');
    if (!el) return;
    const data = await api('/api/mcp');
    const servers = data.servers || [];
    el.innerHTML = servers.map((s) => `
      <div class="card">
        <div class="card-top">
          <div>
            <div class="card-title">${esc(s.name)}</div>
            <div class="muted">${esc(s.cli)} · ${esc(s.transport.toUpperCase())}</div>
          </div>
          <span class="badge ${s.ok ? 'badge-ok' : 'badge-warn'}" id="mcp-st-${esc(s.id)}">${s.ok ? 'Klar' : 'Tjek'}</span>
        </div>
        <div class="muted" style="word-break:break-all;font-size:11.5px;">${esc(s.target)}</div>
        <div class="btn-row">
          <button class="btn btn-ghost btn-sm" onclick="window.__testMcp('${esc(s.id)}', this)">Test forbindelse</button>
          <span class="muted" id="mcp-msg-${esc(s.id)}"></span>
        </div>
      </div>
    `).join('') || '<div class="muted">Ingen MCP-servere fundet.</div>';
  }

  window.__testMcp = async (id, btn) => {
    btn.disabled = true;
    try {
      const res = await api(`/api/mcp/${encodeURIComponent(id)}/test`, { method: 'POST' });
      const msg = document.getElementById(`mcp-msg-${id}`);
      const st = document.getElementById(`mcp-st-${id}`);
      if (msg) msg.textContent = res.detail;
      if (st) {
        st.className = `badge ${res.ok ? 'badge-ok' : 'badge-err'}`;
        st.textContent = res.ok ? 'Online' : 'Fejl';
      }
    } finally {
      btn.disabled = false;
    }
  };
  $('mcp-refresh-btn')?.addEventListener('click', loadMcp);

  // ==================== 4. PLANLAGTE OPGAVER & AUTO-OPDATERING ====================
  async function loadSchedules() {
    const data = await api('/api/schedules');
    const au = data.auto_update_clis || {};
    if ($('sched-au-enabled')) $('sched-au-enabled').checked = !!au.enabled;
    if ($('sched-au-time')) $('sched-au-time').value = `${String(au.hour ?? 4).padStart(2, '0')}:${String(au.minute ?? 0).padStart(2, '0')}`;
    if ($('sched-au-status')) $('sched-au-status').textContent = au.last_status ? `Senest: ${au.last_run_date} (${au.last_status})` : 'Aktiv — kører dagligt';

    const list = $('sched-tasks-list');
    if (!list) return;
    const tasks = data.tasks || [];
    list.innerHTML = tasks.map((t) => `
      <div class="card">
        <div class="card-top">
          <div>
            <div class="card-title">${esc(t.name)}</div>
            <div class="muted">Kl. ${String(t.hour).padStart(2,'0')}:${String(t.minute).padStart(2,'0')} · ${esc(t.provider)} · ${esc(t.cwd)}</div>
          </div>
          <span class="badge ${t.enabled ? 'badge-ok' : 'badge-muted'}">${t.enabled ? 'Aktiv' : 'Pauset'}</span>
        </div>
        <div class="muted" style="font-size:12px;">${esc(t.prompt)}</div>
        <div class="muted" style="font-size:11px;">Status: ${esc(t.last_status || '—')}</div>
        <div class="btn-row">
          <button class="btn btn-primary btn-sm" onclick="window.__runSched('${esc(t.id)}', this)">▶ Kør nu</button>
          ${t.last_chat_id ? `<button class="btn btn-ghost btn-sm" onclick="window.__openChatFromSched('${esc(t.last_chat_id)}')">Åbn seneste svar</button>` : ''}
          <button class="btn btn-danger btn-sm" onclick="window.__delSched('${esc(t.id)}')">Slet</button>
        </div>
      </div>
    `).join('') || '<div class="muted">Ingen planlagte agent-opgaver endnu. Opret en herover (f.eks. daglig morgen-tjek).</div>';
    // Vælg mellem dem, der er logget ind, også egne Ollama-modeller.
    const prov = $('st-prov'), names = (window.__chatState?.catalog?.providers || []).filter((p) => p.id !== 'auto' && p.connected !== false);
    if (prov && names.length) {
      const chosen = prov.value;
      prov.innerHTML = names.map((p) => `<option value="${esc(p.id)}">${esc(p.name)}</option>`).join('');
      if (names.some((p) => p.id === chosen)) prov.value = chosen;
    }
  }

  window.__runSched = async (id, btn) => {
    btn.disabled = true;
    btn.textContent = 'Starter...';
    try {
      const res = await api(`/api/schedules/tasks/${id}/run`, { method: 'POST' });
      window.__openChatFromSched(res.chat_id);
    } finally {
      btn.disabled = false;
      btn.textContent = '▶ Kør nu';
    }
  };
  window.__openChatFromSched = (cid) => {
    document.querySelector('.nav-item[data-view="chat"]')?.click();
    setTimeout(() => window.__openChat && window.__openChat(cid), 120);
  };
  window.__delSched = async (id) => {
    await api(`/api/schedules/tasks/${id}`, { method: 'DELETE' });
    loadSchedules();
  };

  $('sched-au-save')?.addEventListener('click', async () => {
    const [h, m] = ($('sched-au-time').value || '04:00').split(':').map(Number);
    await api('/api/schedules/auto-update', {
      method: 'POST',
      body: JSON.stringify({ enabled: $('sched-au-enabled').checked, hour: h || 4, minute: m || 0 }),
    });
    loadSchedules();
  });

  $('sched-form')?.addEventListener('submit', async (e) => {
    e.preventDefault();
    const [h, m] = ($('st-time').value || '07:30').split(':').map(Number);
    await api('/api/schedules/tasks', {
      method: 'POST',
      body: JSON.stringify({
        name: $('st-name').value.trim(),
        prompt: $('st-prompt').value.trim(),
        provider: $('st-prov').value,
        cwd: $('st-cwd').value || '/home/aihub/projects',
        hour: h || 7,
        minute: m || 30,
        enabled: true,
      }),
    });
    $('st-name').value = '';
    $('st-prompt').value = '';
    loadSchedules();
  });

  // Nav wiring
  document.querySelectorAll('.nav-item').forEach((b) => {
    b.addEventListener('click', () => {
      if (b.dataset.view === 'mcp') loadMcp();
      if (b.dataset.view === 'schedules') loadSchedules();
    });
  });
})();
