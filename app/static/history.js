(() => {
  const $ = (id) => document.getElementById(id);

  const histState = {
    source: 'all',
    q: '',
    counts: {},
    items: [],
  };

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

  function fmtDate(ts) {
    if (!ts) return '';
    try {
      return new Date(ts * 1000).toLocaleString('da-DK', {
        day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit'
      });
    } catch { return ''; }
  }

  const SOURCES = [
    ['all', 'Alle'],
    ['agy', 'Antigravity'],
    ['claude-primary', 'Claude (Primary)'],
    ['claude-secondary', 'Claude (Secondary)'],
    ['codex', 'Codex (Primary)'],
    ['codex-2', 'Codex (Secondary)'],
  ];

  function renderFilters() {
    const el = $('hist-filters');
    if (!el) return;
    el.innerHTML = SOURCES.map(([id, label]) => `
      <button type="button" class="skill-chip ${histState.source === id ? 'active' : ''}" onclick="window.__histSource('${id}')">
        ${esc(label)} <span style="opacity:0.75;">(${histState.counts[id] || 0})</span>
      </button>
    `).join('');
  }

  function renderList() {
    const el = $('hist-list');
    if (!el) return;
    if (!histState.items.length) {
      el.innerHTML = '<div class="muted">Ingen samtaler fundet for dette filter.</div>';
      return;
    }
    el.innerHTML = histState.items.map((it) => `
      <div class="list-row">
        <div style="min-width:0;flex:1;">
          <div class="card-title">
            <span style="color:${esc(it.color)}">●</span> ${esc(it.title)}
          </div>
          <div class="muted" style="margin-top:2px;">
            <span class="badge badge-muted">${esc(it.provider_label)}</span>
            · ${esc(fmtDate(it.updated_at))} · ${esc(it.cwd)}
          </div>
        </div>
        <button class="btn btn-primary btn-sm" onclick="window.__resumeHistory('${esc(it.uid)}', this)">
          💬 Åbn &amp; fortsæt
        </button>
      </div>
    `).join('');
  }

  async function loadHistory(refresh = false) {
    const params = new URLSearchParams({
      source: histState.source,
      q: histState.q,
      limit: '100',
      refresh: refresh ? 'true' : 'false',
    });
    const data = await api(`/api/history?${params.toString()}`);
    histState.counts = data.counts || {};
    histState.items = data.items || [];
    const navPill = $('nav-hist-count');
    if (navPill) navPill.textContent = histState.counts.all || 0;
    renderFilters();
    renderList();
  }

  window.__histSource = (src) => {
    histState.source = src;
    loadHistory(false);
  };

  window.__resumeHistory = async (uid, btn) => {
    if (btn) { btn.disabled = true; btn.textContent = 'Indlæser...'; }
    try {
      const res = await api('/api/history/import', {
        method: 'POST',
        body: JSON.stringify({ uid }),
      });
      const navChat = document.querySelector('.nav-item[data-view="chat"]');
      if (navChat) navChat.click();
      setTimeout(() => {
        if (window.__openChat) window.__openChat(res.chat.id);
      }, 80);
    } catch (err) {
      alert(`Kunne ikke åbne samtale: ${err.message}`);
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = '💬 Åbn & fortsæt'; }
    }
  };

  let searchTimer = null;
  $('hist-search')?.addEventListener('input', (e) => {
    histState.q = e.target.value || '';
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => loadHistory(false), 200);
  });

  $('hist-refresh-btn')?.addEventListener('click', () => loadHistory(true));

  $('hist-bulk-btn')?.addEventListener('click', async () => {
    const btn = $('hist-bulk-btn');
    btn.disabled = true;
    btn.textContent = 'Importerer...';
    try {
      const res = await api('/api/history/import-recent', {
        method: 'POST',
        body: JSON.stringify({ source: histState.source, limit: 20 }),
      });
      $('hist-msg').textContent = `Importerede ${res.imported} samtaler til Chat-Agent (${res.skipped} fandtes allerede).`;
      // Opdatér chat-tæller
      const navChat = document.querySelector('.nav-item[data-view="chat"]');
      if (navChat) {
        const cdata = await api('/api/chats');
        const pill = $('nav-chat-count');
        if (pill) pill.textContent = (cdata.chats || []).length;
      }
    } catch (err) {
      $('hist-msg').textContent = `Fejl: ${err.message}`;
    } finally {
      btn.disabled = false;
      btn.textContent = 'Importér seneste 20 til Chat-Agent';
    }
  });

  document.querySelectorAll('.nav-item').forEach((b) => {
    b.addEventListener('click', () => {
      if (b.dataset.view === 'history') loadHistory(false);
    });
  });

  const obs = new MutationObserver(() => {
    if (!$('app-shell')?.classList.contains('hidden')) {
      loadHistory(false).catch(() => {});
      obs.disconnect();
    }
  });
  if ($('app-shell')) obs.observe($('app-shell'), { attributes: true, attributeFilter: ['class'] });
})();
