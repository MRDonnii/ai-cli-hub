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

  function barLevel(used) {
    if (used >= 85) return 'crit';
    if (used >= 60) return 'warn';
    return 'ok';
  }

  function fmtReset(iso) {
    if (!iso) return '';
    try {
      const d = new Date(iso);
      const mins = Math.round((d.getTime() - Date.now()) / 60000);
      if (isNaN(mins)) return '';
      if (mins <= 0) return 'Nulstiller nu';
      if (mins < 60) return `om ${mins}m`;
      const h = Math.floor(mins / 60);
      const m = mins % 60;
      if (h < 36) return `om ${h}t ${m}m`;
      return d.toLocaleString('da-DK', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
    } catch { return ''; }
  }

  // ==================== 1. HURTIG KVOTE-KNAP & POPOVER I CHATTEN ====================
  let lastUsageData = null;

  function updateChatQuotaButton() {
    const btn = $('chat-quota-btn');
    if (!btn || !lastUsageData) return;
    const activeProv = $('chat-provider')?.value || 'claude-primary';
    const match = (lastUsageData.subscriptions || []).find((s) => s.chat_provider === activeProv);
    if (match && match.status === 'ok' && match.windows?.length) {
      const topUsed = Math.max(...match.windows.map((w) => w.used_percent));
      btn.textContent = `📊 ${Math.round(topUsed)}%`;
      btn.style.borderColor = topUsed >= 85 ? 'rgba(239,68,68,0.7)' : topUsed >= 60 ? 'rgba(245,158,11,0.7)' : 'rgba(16,185,129,0.5)';
    } else {
      btn.textContent = '📊 Kvoter';
      btn.style.borderColor = '';
    }
  }

  function renderQuotaPopover(data) {
    const body = $('quota-popover-body');
    if (!body) return;
    body.innerHTML = (data.subscriptions || []).map((s) => {
      const ok = s.status === 'ok' && s.windows?.length;
      const bars = ok ? s.windows.map((w) => `
        <div>
          <div class="quota-meta" style="font-size:11.5px;">
            <span>${esc(w.label)}</span>
            <strong>${w.used_percent}% <span class="muted">${esc(fmtReset(w.resets_at))}</span></strong>
          </div>
          <div class="quota-track" style="height:6px;margin-top:3px;">
            <div class="quota-fill ${barLevel(w.used_percent)}" style="width:${Math.min(100, Math.max(2, w.used_percent))}%"></div>
          </div>
        </div>
      `).join('') : `<div class="muted" style="font-size:11.5px;">${esc(s.error || 'Ikke forbundet')}</div>`;

      return `
        <div class="qp-row" style="--accent:${esc(s.color)}">
          <div class="qp-top">
            <span>${esc(s.name)} <span class="muted" style="font-weight:500;">· ${esc(s.plan)}</span></span>
            ${ok
              ? `<button class="btn btn-ghost btn-sm" style="padding:2px 8px;font-size:11px;" onclick="window.__pickQuotaAgent('${esc(s.chat_provider)}')">Brug</button>`
              : `<button class="btn btn-primary btn-sm" style="padding:2px 8px;font-size:11px;" onclick="window.__loginAccount && window.__loginAccount('${esc(s.id)}')">Log ind</button>`
            }
          </div>
          ${bars}
        </div>
      `;
    }).join('');
  }

  window.__pickQuotaAgent = (prov) => {
    const pSel = $('chat-provider');
    if (pSel) {
      pSel.value = prov;
      pSel.dispatchEvent(new Event('change'));
    }
    $('quota-popover')?.classList.add('hidden');
    updateChatQuotaButton();
  };

  function renderTopbarUsage(data) {
    const bar = $('topbar-usage');
    if (!bar) return;
    const active = (data.subscriptions || []).filter((s) => s.status === 'ok' && s.windows?.length);
    bar.innerHTML = active.map((s) => {
      const shortName = s.id === 'claude-primary' ? 'Claude' :
                        s.id === 'claude-secondary' ? 'Claude 2' :
                        s.id === 'codex-1' ? 'Codex' :
                        s.id === 'codex-2' ? 'Codex 2' : 'Agy';
      const w0 = s.windows[0];
      const w1 = s.windows[1];
      const maxPct = Math.max(w0.used_percent, w1 ? w1.used_percent : 0);
      const cls = maxPct >= 85 ? 'tb-q-crit' : maxPct >= 60 ? 'tb-q-warn' : 'tb-q-ok';
      const txt = w1 ? `${Math.round(w0.used_percent)}% / ${Math.round(w1.used_percent)}%` : `${Math.round(w0.used_percent)}%`;
      const tip = s.windows.map((w) => `${w.label}: ${w.used_percent}% (${fmtReset(w.resets_at)})`).join(' · ');
      return `
        <button type="button" class="tb-quota-pill" title="${esc(s.name + ' — ' + tip)}" onclick="document.querySelector('.nav-item[data-view=usage]')?.click()">
          <span class="tb-q-dot" style="background:${esc(s.color)}"></span>
          <span>${esc(shortName)}</span>
          <span class="${cls}">${txt}</span>
        </button>
      `;
    }).join('');
  }

  async function refreshChatQuota(force = false) {
    try {
      lastUsageData = await api(`/api/usage?refresh=${force ? 'true' : 'false'}`);
      updateChatQuotaButton();
      renderQuotaPopover(lastUsageData);
      renderTopbarUsage(lastUsageData);
    } catch {}
  }

  $('chat-quota-btn')?.addEventListener('click', (e) => {
    e.stopPropagation();
    const pop = $('quota-popover');
    if (!pop) return;
    const willOpen = pop.classList.contains('hidden');
    pop.classList.toggle('hidden');
    if (willOpen) refreshChatQuota(false);
  });
  $('qp-refresh-btn')?.addEventListener('click', () => refreshChatQuota(true));
  $('qp-close-btn')?.addEventListener('click', () => $('quota-popover')?.classList.add('hidden'));
  $('chat-provider')?.addEventListener('change', updateChatQuotaButton);

  document.addEventListener('click', (e) => {
    const pop = $('quota-popover');
    if (pop && !pop.classList.contains('hidden') && !pop.contains(e.target) && e.target !== $('chat-quota-btn')) {
      pop.classList.add('hidden');
    }
  });

  // ==================== 2. MULTI-AGENT TEAM I SAMME OPGAVE ====================
  const DEFAULT_TEAM = [
    { role: 'Arkitekt & Plan', provider: 'claude-primary', instructions: 'Analysér opgaven og læg den bedste plan.' },
    { role: 'Udvikler & Kode', provider: 'codex', instructions: 'Implementér løsningen rent og komplet.' },
    { role: 'Reviewer & Test', provider: 'agy', instructions: 'Gennemgå, test og find evt. fejl/forbedringer.' },
  ];

  function renderTeamRows() {
    const box = $('team-agents-box');
    const pSrc = $('chat-provider');
    if (!box) return;
    const opts = pSrc ? pSrc.innerHTML : `
      <option value="claude-primary">Claude (Primary)</option>
      <option value="codex">Codex / GPT</option>
      <option value="agy">Antigravity (agy)</option>
    `;
    box.innerHTML = DEFAULT_TEAM.map((ag, i) => `
      <div class="team-agent-row" data-idx="${i}">
        <input class="input team-role" value="${esc(ag.role)}" placeholder="Rolle" />
        <select class="input team-prov">${opts}</select>
        <input class="input team-instr" value="${esc(ag.instructions)}" placeholder="Instruktion" />
        <label style="display:inline-flex;align-items:center;gap:4px;font-size:12px;cursor:pointer;">
          <input type="checkbox" class="team-enabled" checked /> Med
        </label>
      </div>
    `).join('');
    box.querySelectorAll('.team-agent-row').forEach((row, i) => {
      const sel = row.querySelector('.team-prov');
      if (sel) sel.value = DEFAULT_TEAM[i].provider;
    });
  }

  $('chat-team-btn')?.addEventListener('click', () => {
    renderTeamRows();
    const curInp = ($('chat-input')?.value || '').trim();
    if (curInp && $('team-prompt')) $('team-prompt').value = curInp;
    $('team-progress').innerHTML = '';
    $('team-modal')?.classList.remove('hidden');
  });
  $('team-close-btn')?.addEventListener('click', () => $('team-modal')?.classList.add('hidden'));

  $('team-run-btn')?.addEventListener('click', async () => {
    const prompt = ($('team-prompt')?.value || '').trim();
    if (!prompt) return;

    const agents = [];
    $('team-agents-box').querySelectorAll('.team-agent-row').forEach((row) => {
      if (!row.querySelector('.team-enabled')?.checked) return;
      agents.push({
        role: row.querySelector('.team-role').value.trim() || 'Agent',
        provider: row.querySelector('.team-prov').value,
        model: '',
        mode: $('chat-mode')?.value || 'auto',
        instructions: row.querySelector('.team-instr').value.trim(),
      });
    });
    if (!agents.length) return;

    // Sørg for at vi har en aktiv chat
    let cid = window.__getActiveChatId ? window.__getActiveChatId() : null;
    if (!cid) {
      const created = await api('/api/chats', {
        method: 'POST',
        body: JSON.stringify({
          title: `👥 ${prompt.slice(0, 44)}`,
          cwd: $('chat-cwd')?.value || '/home/aihub/projects',
          provider: agents[0].provider,
          project_id: $('chat-project-sel')?.value || '',
        }),
      });
      cid = created.chat.id;
    }

    const strategy = $('team-strategy')?.value || 'pipeline';
    const btn = $('team-run-btn');
    btn.disabled = true;
    btn.textContent = '👥 Team arbejder...';

    const prog = $('team-progress');
    prog.innerHTML = agents.map((a, i) => `
      <div class="live-task-item" id="team-st-${i}">
        <span>⏸️</span>
        <strong>${esc(a.role)}</strong>
        <span class="muted">(${esc(a.provider)}) · Venter...</span>
      </div>
    `).join('');

    try {
      const res = await fetch(`/api/chats/${cid}/team`, {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          prompt,
          strategy,
          cwd: $('chat-cwd')?.value || '/home/aihub/projects',
          agents,
        }),
      });
      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buf = '';
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buf += decoder.decode(value, { stream: true });
        const parts = buf.split('\n\n');
        buf = parts.pop() || '';
        for (const chunk of parts) {
          const line = chunk.trim();
          if (!line.startsWith('data:')) continue;
          const ev = JSON.parse(line.slice(5).trim());
          if (ev.type === 'agent_status') {
            const row = document.getElementById(`team-st-${ev.index}`);
            if (row) {
              row.className = 'live-task-item active';
              row.innerHTML = `<span>⏳</span><strong>${esc(ev.role)}</strong><span class="muted">Arbejder nu...</span>`;
            }
          } else if (ev.type === 'agent_done') {
            const row = document.getElementById(`team-st-${ev.index}`);
            if (row) {
              row.className = 'live-task-item done';
              row.innerHTML = `<span>✅</span><strong>${esc(ev.message?.agent_role || 'Agent')}</strong><span class="muted">Færdig!</span>`;
            }
            if (window.__openChat) window.__openChat(cid);
          } else if (ev.type === 'team_done') {
            if (window.__openChat) await window.__openChat(cid);
            setTimeout(() => $('team-modal')?.classList.add('hidden'), 600);
          }
        }
      }
    } catch (err) {
      prog.innerHTML += `<div class="error-box">${esc(err.message)}</div>`;
    } finally {
      btn.disabled = false;
      btn.textContent = '🚀 Start Multi-Agent Team';
    }
  });

  // Boot kvote-knap + topbar live-forbrug ved login og opdatér hvert 60. sek
  const obs = new MutationObserver(() => {
    if (!$('app-shell')?.classList.contains('hidden')) {
      refreshChatQuota(false);
      setInterval(() => { if (!document.hidden) refreshChatQuota(false); }, 60000);
      obs.disconnect();
    }
  });
  if ($('app-shell')) obs.observe($('app-shell'), { attributes: true, attributeFilter: ['class'] });
})();
