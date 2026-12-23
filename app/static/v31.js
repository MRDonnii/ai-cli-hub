(() => {
  const ui = window.__ui;
  const { $, api, el } = ui;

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

  // Når der er logget ind, og derefter hvert minut
  let timer;
  window.addEventListener('aihub-login', () => {
    refreshChatQuota();
    timer ||= setInterval(() => { if (!document.hidden) refreshChatQuota(); }, 60000);
  });
})();
