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

  // ==================== 1. LYD ====================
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

  window.__notifyTaskDone = () => playDoneChime();

  window.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') $('preview-modal')?.classList.add('hidden');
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
    const code = btn.closest('.code-wrap').querySelector('code')?.textContent || '';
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
