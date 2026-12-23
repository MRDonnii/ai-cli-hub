(() => {
  const ui = window.__ui;
  const { $, api, el } = ui;

  function esc(str) {
    return String(str ?? '').replace(/[&<>"']/g, (c) => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
    }[c]));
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
      btn.textContent = `Forbrug lige nu · ${Math.round(topUsed)} %`;
    } else btn.textContent = 'Forbrug lige nu';
  }

  function renderQuotaPopover(data) {
    $('quota-popover-body').replaceChildren(...(data.subscriptions || []).map((s) => {
      const ok = s.status === 'ok' && s.windows?.length, name = ui.shortAgent(s.name);
      return el('section', 'qp-row',
        el('div', 'qp-top', el('span', '', name), ok ? ui.button('Brug', () => window.__pickQuotaAgent(s.chat_provider), { name }) : ui.button('Log ind', () => window.__loginAccount(s.id), { name })),
        ...(ok ? s.windows.map(ui.quota) : [ui.note(s.error || 'Ikke logget ind', 'soft')]));
    }));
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
    bar.replaceChildren(...active.map((s) => {
      const used = s.windows.slice(0, 2).map((w) => Math.round(w.used_percent)), dot = el('span', 'tb-q-dot');
      dot.style.background = s.color;
      const b = el('button', 'tb-quota-pill', dot, el('span', '', ui.shortAgent(s.name)), el('span', `tb-q-${ui.level(Math.max(...used)) || 'ok'}`, used.map((n) => `${n} %`).join(' / ')));
      b.type = 'button';
      b.title = s.windows.map((w) => `${w.label}: ${w.used_percent} %, ${ui.reset(w.resets_at)}`).join('. ');
      b.addEventListener('click', () => ui.open('usage'));
      return b;
    }));
  }

  async function refreshChatQuota(force = false) {
    try {
      lastUsageData = await api(`/api/usage?refresh=${force ? 'true' : 'false'}`);
      updateChatQuotaButton();
      renderQuotaPopover(lastUsageData);
      renderTopbarUsage(lastUsageData);
      window.__husk?.usage(lastUsageData);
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

  // ==================== 2. FLERE AGENTER PÅ SAMME OPGAVE ====================
  const DEFAULT_TEAM = [
    { role: 'Lægger planen', provider: 'claude-primary', instructions: 'Læs opgaven, og læg den bedste plan.' },
    { role: 'Udfører', provider: 'codex', instructions: 'Udfør planen helt færdigt.' },
    { role: 'Ser efter', provider: 'agy', instructions: 'Gå det igennem, prøv det, og ret fejl.' },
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
          title: prompt.slice(0, 44),
          cwd: $('chat-cwd')?.value || '/home/aihub/projects',
          provider: agents[0].provider,
          project_id: $('chat-project-sel')?.value || '',
        });
      cid = created.chat.id;
    }

    const strategy = $('team-strategy')?.value || 'pipeline';
    const btn = $('team-run-btn');
    btn.disabled = true;
    btn.textContent = 'Holdet arbejder …';

    const prog = $('team-progress');
    prog.innerHTML = agents.map((a, i) => `
      <div class="live-task-item" id="team-st-${i}">
        <i class="u-dot off"></i>
        <strong>${esc(a.role)}</strong>
        <span class="muted">${esc(ui.agentName(a.provider))} · venter</span>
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
              row.innerHTML = `<i class="u-dot work"></i><strong>${esc(ev.role)}</strong><span class="muted">arbejder nu</span>`;
            }
          } else if (ev.type === 'agent_done') {
            const row = document.getElementById(`team-st-${ev.index}`);
            if (row) {
              row.className = 'live-task-item done';
              row.innerHTML = `<i class="u-dot ok"></i><strong>${esc(ev.message?.agent_role || 'Agent')}</strong><span class="muted">færdig</span>`;
            }
            if (window.__openChat) window.__openChat(cid);
          } else if (ev.type === 'error') {
            prog.innerHTML += `<div class="error-box">${esc(ev.message)}</div>`;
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
      btn.textContent = 'Start holdet';
    }
  });

  // Når der er logget ind, og derefter hvert minut
  let timer;
  window.addEventListener('aihub-login', () => {
    refreshChatQuota();
    timer ||= setInterval(() => { if (!document.hidden) refreshChatQuota(); }, 60000);
  });
})();
