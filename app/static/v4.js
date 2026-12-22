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

  // ==================== 1. NOTIFIKATIONER & LYD ====================
  function playDoneChime() {
    try {
      const ctx = new (window.AudioContext || window.webkitAudioContext)();
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = 'sine';
      osc.frequency.setValueAtTime(660, ctx.currentTime);
      osc.frequency.exponentialRampToValueAtTime(880, ctx.currentTime + 0.12);
      gain.gain.setValueAtTime(0.06, ctx.currentTime);
      gain.gain.exponentialRampToValueAtTime(0.0001, ctx.currentTime + 0.25);
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.start();
      osc.stop(ctx.currentTime + 0.26);
    } catch {}
  }

  window.__notifyTaskDone = (title, chatId) => {
    playDoneChime();
    if ('Notification' in window) {
      if (Notification.permission === 'granted' && document.hidden) {
        const n = new Notification('AI CLI Hub · Svar klar', { body: title || 'Din opgave har fået et nyt svar' });
        n.onclick = () => {
          window.focus();
          if (chatId && window.__openChat) window.__openChat(chatId);
        };
      }
    }
  };

  // Bed venligt om notifikationstilladelse ved første brugerklik
  document.addEventListener('click', () => {
    if ('Notification' in window && Notification.permission === 'default') {
      Notification.requestPermission().catch(() => {});
    }
  }, { once: true });

  // ==================== 2. GLOBAL KOMMANDOPALETTE (Ctrl+K / Cmd+K) ====================
  let cmdkItems = [];

  async function openCmdK() {
    const modal = $('cmdk-modal');
    if (!modal) return;
    modal.classList.remove('hidden');
    $('cmdk-input').value = '';
    $('cmdk-input').focus();

    const navActions = [
      { label: '💬 Ny opgave i Chat-Agent', group: 'Handling', run: () => { document.querySelector('.nav-item[data-view="chat"]')?.click(); $('chat-new-btn')?.click(); } },
      { label: '👥 Start Multi-Agent Team', group: 'Handling', run: () => { document.querySelector('.nav-item[data-view="chat"]')?.click(); $('chat-team-btn')?.click(); } },
      { label: '📊 Forbrug & Abonnementer', group: 'Fane', run: () => document.querySelector('.nav-item[data-view="usage"]')?.click() },
      { label: '🗂️ Alle Samtaler (Historik)', group: 'Fane', run: () => document.querySelector('.nav-item[data-view="history"]')?.click() },
      { label: '🧩 Skills', group: 'Fane', run: () => document.querySelector('.nav-item[data-view="skills"]')?.click() },
      { label: '🔌 MCP-kontrolpanel', group: 'Fane', run: () => document.querySelector('.nav-item[data-view="mcp"]')?.click() },
      { label: '🕒 Planlagte opgaver', group: 'Fane', run: () => document.querySelector('.nav-item[data-view="schedules"]')?.click() },
      { label: '⌘ Web-Terminal', group: 'Fane', run: () => document.querySelector('.nav-item[data-view="terminal"]')?.click() },
      { label: '⬆ CLI-opdateringer', group: 'Fane', run: () => document.querySelector('.nav-item[data-view="updates"]')?.click() },
    ];

    try {
      const cdata = await api('/api/chats');
      const chatActions = (cdata.chats || []).slice(0, 40).map((c) => ({
        label: `💬 ${c.title}`,
        group: c.provider,
        run: () => {
          document.querySelector('.nav-item[data-view="chat"]')?.click();
          setTimeout(() => window.__openChat && window.__openChat(c.id), 60);
        },
      }));
      cmdkItems = [...navActions, ...chatActions];
    } catch {
      cmdkItems = navActions;
    }
    renderCmdK('');
  }

  function renderCmdK(q) {
    const list = $('cmdk-list');
    if (!list) return;
    const ql = (q || '').trim().toLowerCase();
    const matches = cmdkItems.filter((it) => !ql || it.label.toLowerCase().includes(ql) || it.group.toLowerCase().includes(ql)).slice(0, 25);
    list.innerHTML = matches.map((it, idx) => `
      <button type="button" class="cmdk-item" data-idx="${idx}">
        <span>${esc(it.label)}</span>
        <span class="badge badge-muted">${esc(it.group)}</span>
      </button>
    `).join('') || '<div class="muted" style="padding:12px;">Ingen resultater</div>';
    list.querySelectorAll('.cmdk-item').forEach((btn, idx) => {
      btn.onclick = () => {
        $('cmdk-modal').classList.add('hidden');
        matches[idx].run();
      };
    });
  }

  $('cmdk-open-btn')?.addEventListener('click', openCmdK);
  $('cmdk-input')?.addEventListener('input', (e) => renderCmdK(e.target.value));
  $('cmdk-modal')?.addEventListener('click', (e) => {
    if (e.target === $('cmdk-modal')) $('cmdk-modal').classList.add('hidden');
  });
  window.addEventListener('keydown', (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
      e.preventDefault();
      openCmdK();
    } else if (e.key === 'Escape') {
      $('cmdk-modal')?.classList.add('hidden');
      $('preview-modal')?.classList.add('hidden');
    }
  });

  // ==================== 3. FIL-BROWSER & KODEFREMVISER I HØJRE SKUFFE ====================
  let curSubpath = '';
  let curViewingFile = null;

  async function loadFileBrowser(subpath = '') {
    const cwd = $('chat-cwd')?.value || '/home/aihub/projects';
    curSubpath = subpath;
    const box = $('fb-entries');
    if (!box) return;
    box.innerHTML = '<div class="muted">Indlæser filer...</div>';
    try {
      const res = await api(`/api/files/list?cwd=${encodeURIComponent(cwd)}&subpath=${encodeURIComponent(subpath)}`);
      let html = '';
      if (res.subpath) {
        html += `<div class="git-file-row" data-rel="${esc(res.parent)}" onclick="window.__fbOpenDir(this.dataset.rel)"><span>⬆️</span><span>.. (${esc(res.subpath)})</span></div>`;
      }
      html += (res.entries || []).map((e) => e.is_dir
        ? `<div class="git-file-row" data-rel="${esc(e.rel)}" onclick="window.__fbOpenDir(this.dataset.rel)"><span>📁</span><span>${esc(e.name)}</span></div>`
        : `<div class="git-file-row" data-rel="${esc(e.rel)}" onclick="window.__fbOpenFile(this.dataset.rel)"><span>📄</span><span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${esc(e.name)}</span></div>`
      ).join('');
      box.innerHTML = html || '<div class="muted">Tom mappe</div>';
    } catch (err) {
      box.innerHTML = `<div class="error-box">${esc(err.message)}</div>`;
    }
  }

  window.__fbOpenDir = (sub) => loadFileBrowser(sub);
  window.__fbOpenFile = async (rel) => {
    const cwd = $('chat-cwd')?.value || '/home/aihub/projects';
    try {
      const res = await api(`/api/files/read?cwd=${encodeURIComponent(cwd)}&path=${encodeURIComponent(rel)}`);
      curViewingFile = res;
      $('fb-viewer-name').textContent = res.rel;
      $('fb-viewer-pre').textContent = res.content;
      $('fb-viewer-wrap').classList.remove('hidden');
    } catch (err) {
      alert(err.message);
    }
  };

  $('fb-send-to-chat')?.addEventListener('click', () => {
    if (!curViewingFile) return;
    const inp = $('chat-input');
    if (inp) {
      inp.value = `Læs filen \`${curViewingFile.path}\` og hjælp mig med:\n` + (inp.value || '');
      inp.focus();
    }
  });

  document.querySelectorAll('.drawer-tab').forEach((btn) => {
    btn.addEventListener('click', () => {
      document.querySelectorAll('.drawer-tab').forEach((b) => b.classList.toggle('active', b === btn));
      const tab = btn.dataset.dtab;
      $('drawer-pane-git')?.classList.toggle('hidden', tab !== 'git');
      $('drawer-pane-files')?.classList.toggle('hidden', tab !== 'files');
      if (tab === 'files') loadFileBrowser(curSubpath);
    });
  });

  // ==================== 4. LIVE HTML/SVG PREVIEW (ARTIFACTS) ====================
  window.__previewCode = (btn) => {
    const code = btn.parentElement.querySelector('code')?.textContent || '';
    const frame = $('preview-frame');
    if (frame) frame.srcdoc = code;
    $('preview-modal')?.classList.remove('hidden');
  };
  $('preview-close-btn')?.addEventListener('click', () => $('preview-modal')?.classList.add('hidden'));

  // ==================== 5. EKSPORTÉR SAMTALE (MARKDOWN) ====================
  $('chat-export-btn')?.addEventListener('click', () => {
    const cid = window.__getActiveChatId ? window.__getActiveChatId() : null;
    if (!cid) { alert('Vælg en samtale først.'); return; }
    window.open(`/api/chats/${cid}/export`, '_blank');
  });

  // ==================== 6. LOCAL PC CONTROL COMPANION STATUS & SKÆRMBILLEDE ====================
  async function pollCompanions() {
    try {
      const data = await api('/api/companions');
      const list = data.companions || [];
      const badge = $('pc-companion-badge');
      const ssBtn = $('chat-pc-screen-btn');
      if (list.length > 0) {
        const c = list[0];
        if (badge) {
          badge.classList.remove('hidden');
          badge.textContent = `🖥️ ${c.name} ${c.control_enabled ? '· Kontrol TIL' : '· Kun visning'}`;
        }
        ssBtn?.classList.remove('hidden');
      } else {
        badge?.classList.add('hidden');
        ssBtn?.classList.add('hidden');
      }
    } catch {}
  }

  $('chat-pc-screen-btn')?.addEventListener('click', async () => {
    const btn = $('chat-pc-screen-btn');
    let cid = window.__getActiveChatId ? window.__getActiveChatId() : null;
    if (!cid) {
      const created = await api('/api/chats', { method: 'POST', body: JSON.stringify({ provider: $('chat-provider')?.value || 'claude-primary' }) });
      cid = created.chat.id;
      if (window.__openChat) await window.__openChat(cid);
    }
    btn.disabled = true;
    try {
      const res = await api('/api/companions/auto/screenshot', {
        method: 'POST',
        body: JSON.stringify({ chat_id: cid }),
      });
      if (window.__pushChatAttachment) window.__pushChatAttachment(res.attachment);
    } catch (err) {
      alert(`Skærmbillede fejlede: ${err.message}`);
    } finally {
      btn.disabled = false;
    }
  });

  const obs = new MutationObserver(() => {
    if (!$('app-shell')?.classList.contains('hidden')) {
      pollCompanions();
      setInterval(() => { if (!document.hidden) pollCompanions(); }, 10000);
      obs.disconnect();
    }
  });
  if ($('app-shell')) obs.observe($('app-shell'), { attributes: true, attributeFilter: ['class'] });
})();
