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

  function formatReset(iso) {
    if (!iso) return '';
    try {
      const d = new Date(iso);
      const diffMs = d.getTime() - Date.now();
      if (isNaN(diffMs)) return '';
      if (diffMs <= 0) return 'Nulstiller nu';
      const mins = Math.round(diffMs / 60000);
      if (mins < 60) return `Nulstiller om ${mins}m`;
      const hrs = Math.floor(mins / 60);
      const remM = mins % 60;
      if (hrs < 36) return `Nulstiller om ${hrs}t ${remM}m`;
      return 'Nulstiller ' + d.toLocaleString('da-DK', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
    } catch {
      return '';
    }
  }

  function renderQuotaBar(w) {
    const lvl = barLevel(w.used_percent);
    const resetTxt = formatReset(w.resets_at);
    return `
      <div class="quota-row">
        <div class="quota-meta">
          <span class="quota-label">${esc(w.label)}</span>
          <span class="quota-pct">${w.used_percent}% brugt <span class="muted">(${w.remaining_percent}% fri)</span></span>
        </div>
        <div class="quota-track">
          <div class="quota-fill ${lvl}" style="width:${Math.min(100, Math.max(2, w.used_percent))}%"></div>
        </div>
        ${resetTxt ? `<div class="quota-reset">${esc(resetTxt)}</div>` : ''}
      </div>
    `;
  }

  function renderUsageView(data) {
    const recEl = $('usage-rec');
    if (recEl) {
      if (data.recommended) {
        const r = data.recommended;
        recEl.classList.remove('hidden');
        recEl.innerHTML = `
          <div>
            <strong>Bedst ledig kvote lige nu:</strong> ${esc(r.name)}
            <span class="muted">(${r.remaining_percent}% fri på højeste vindue)</span>
          </div>
          <button class="btn btn-primary btn-sm" onclick="window.__startChatWithProvider('${esc(r.chat_provider)}')">
            Start chat med ${esc(r.name)}
          </button>
        `;
      } else {
        recEl.classList.add('hidden');
      }
    }

    const grid = $('usage-subs-grid');
    if (grid) {
      grid.innerHTML = (data.subscriptions || []).map((s) => {
        const ok = s.status === 'ok';
        const statusBadge = ok
          ? '<span class="badge badge-ok">● Live</span>'
          : s.status === 'expired'
            ? '<span class="badge badge-warn">Token udløbet</span>'
            : '<span class="badge badge-err">Ikke forbundet</span>';

        const body = ok && s.windows.length
          ? `<div class="quota-list">${s.windows.map(renderQuotaBar).join('')}</div>`
          : `<div class="muted">${esc(s.error || 'Ingen kvotedata tilgængelig')}</div>`;

        return `
          <div class="sub-card" style="--accent:${esc(s.color)}">
            <div class="sub-head">
              <div>
                <div class="sub-title">${esc(s.name)}</div>
                <div class="sub-vendor">${esc(s.vendor)}</div>
              </div>
              <span class="plan-pill">${esc(s.plan)}</span>
            </div>
            ${body}
            <div class="sub-footer">
              ${statusBadge}
              <div class="btn-row">
                ${ok
                  ? `<button class="btn btn-ghost btn-sm" onclick="window.__startChatWithProvider('${esc(s.chat_provider)}')">💬 Brug i Chat</button>`
                  : `<button class="btn btn-primary btn-sm" onclick="window.__loginAccount && window.__loginAccount('${esc(s.id)}')">🔑 Log ind</button>`
                }
              </div>
            </div>
          </div>
        `;
      }).join('');
    }

    const statsEl = $('usage-local-stats');
    if (statsEl && data.local_stats) {
      const ls = data.local_stats;
      const rows = Object.entries(ls.by_provider || {}).map(([prov, st]) => `
        <div class="list-row">
          <div><strong>${esc(prov)}</strong></div>
          <div class="muted">${st.turns} svar · ${(st.input_tokens || 0).toLocaleString('da-DK')} in / ${(st.output_tokens || 0).toLocaleString('da-DK')} out tokens</div>
        </div>
      `).join('');
      statsEl.innerHTML = `
        <div class="list-row">
          <div><strong>AI CLI Hub Chat-Agent i alt</strong></div>
          <div class="muted">${ls.total_chats} opgaver · ${ls.total_messages} beskeder</div>
        </div>
        ${rows || '<div class="muted">Ingen lokale chat-statistikker endnu — start din første opgave under Chat-Agent.</div>'}
      `;
    }

    // Kompakt forbrugs-strip på Oversigt
    const dashStrip = $('dash-usage-grid');
    if (dashStrip) {
      dashStrip.innerHTML = (data.subscriptions || []).map((s) => {
        const ok = s.status === 'ok' && s.windows.length;
        const primary = ok ? s.windows[0] : null;
        const secondary = ok && s.windows.length > 1 ? s.windows[1] : null;
        return `
          <div class="mini-sub" style="--accent:${esc(s.color)}">
            <div class="mini-sub-top">
              <span>${esc(s.name)}</span>
              <span class="plan-pill">${esc(s.plan)}</span>
            </div>
            ${ok ? `
              <div class="quota-meta">
                <span class="muted">${esc(primary.label)}</span>
                <strong>${primary.used_percent}%</strong>
              </div>
              <div class="quota-track"><div class="quota-fill ${barLevel(primary.used_percent)}" style="width:${Math.min(100, Math.max(2, primary.used_percent))}%"></div></div>
              ${secondary ? `<div class="quota-meta"><span class="muted">${esc(secondary.label)}</span><span>${secondary.used_percent}% brugt</span></div>` : ''}
            ` : `<div class="muted" style="font-size:12px;">${esc(s.error || 'Log ind for at se kvote')}</div>`}
          </div>
        `;
      }).join('');
    }
  }

  window.__startChatWithProvider = (provider) => {
    const navBtn = document.querySelector('.nav-item[data-view="chat"]');
    if (navBtn) navBtn.click();
    setTimeout(() => {
      const pSel = $('chat-provider');
      if (pSel) {
        pSel.value = provider;
        pSel.dispatchEvent(new Event('change'));
      }
      $('chat-input')?.focus();
    }, 120);
  };

  async function loadUsage(force = false) {
    try {
      const data = await api(`/api/usage?refresh=${force ? 'true' : 'false'}`);
      renderUsageView(data);
    } catch {}
  }

  $('usage-refresh-btn')?.addEventListener('click', () => loadUsage(true));

  document.querySelectorAll('.nav-item').forEach((b) => {
    b.addEventListener('click', () => {
      if (b.dataset.view === 'usage' || b.dataset.view === 'dashboard') {
        loadUsage(false);
      }
    });
  });

  const obs = new MutationObserver(() => {
    if (!$('app-shell')?.classList.contains('hidden')) {
      loadUsage(false);
      obs.disconnect();
    }
  });
  if ($('app-shell')) obs.observe($('app-shell'), { attributes: true, attributeFilter: ['class'] });
})();
