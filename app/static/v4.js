(() => {
  const ui = window.__ui;
  const { $, api } = ui;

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
      osc.onended = () => ctx.close().catch(() => {}); // ellers bliver der én mere åben for hvert svar
    } catch {}
  }

  window.__notifyTaskDone = () => { if (ui.chime()) playDoneChime(); }; // slås fra under Stemme

  window.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') $('preview-modal')?.classList.add('hidden');
  });

  // ==================== 2. FIL-BROWSER & KODEFREMVISER I HØJRE SKUFFE ====================
  let curSubpath = '';
  let curViewingFile = null;

  async function loadFileBrowser(subpath = '') {
    const cwd = $('chat-cwd')?.value || '/home/aihub/projects';
    curSubpath = subpath;
    const box = $('fb-entries');
    if (!box) return;
    box.innerHTML = '<div class="muted">Henter filer …</div>';
    try {
      const res = await api(`/api/files/list?cwd=${encodeURIComponent(cwd)}&subpath=${encodeURIComponent(subpath)}`);
      let html = '';
      if (res.subpath) {
        html += `<div class="git-file-row" data-rel="${esc(res.parent)}" onclick="window.__fbOpenDir(this.dataset.rel)">${ui.icon('back').outerHTML}<span>${esc(res.subpath)}</span></div>`;
      }
      html += (res.entries || []).map((e) => e.is_dir
        ? `<div class="git-file-row" data-rel="${esc(e.rel)}" onclick="window.__fbOpenDir(this.dataset.rel)">${ui.icon('folder').outerHTML}<span>${esc(e.name)}</span></div>`
        : `<div class="git-file-row" data-rel="${esc(e.rel)}" onclick="window.__fbOpenFile(this.dataset.rel)">${ui.icon('file').outerHTML}<span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${esc(e.name)}</span></div>`
      ).join('');
      box.innerHTML = html || '<div class="muted">Mappen er tom.</div>';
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
      ui.toast(err.message, true);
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

  // ==================== 3. LIVE HTML/SVG PREVIEW (ARTIFACTS) ====================
  window.__previewCode = (btn) => {
    const code = btn.closest('.code-wrap').querySelector('code')?.textContent || '';
    const frame = $('preview-frame');
    if (frame) frame.srcdoc = code;
    $('preview-modal')?.classList.remove('hidden');
  };
  $('preview-close-btn')?.addEventListener('click', () => $('preview-modal')?.classList.add('hidden'));

  // ==================== 4. EKSPORTÉR SAMTALE (MARKDOWN) ====================
  $('chat-export-btn')?.addEventListener('click', () => {
    const cid = window.__getActiveChatId ? window.__getActiveChatId() : null;
    if (!cid) { ui.toast('Vælg en samtale først.'); return; }
    window.__away.save(cid);
  });

  // ==================== 5. LOCAL PC CONTROL COMPANION STATUS & SKÆRMBILLEDE ====================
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
          badge.textContent = `${c.name} · ${c.control_enabled ? 'må styres' : 'kan kun ses'}`;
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
      const created = await api('/api/chats', { provider: $('chat-provider')?.value || 'claude-primary' });
      cid = created.chat.id;
      if (window.__openChat) await window.__openChat(cid);
    }
    btn.disabled = true;
    try {
      const res = await api('/api/companions/auto/screenshot', { chat_id: cid });
      if (window.__pushChatAttachment) window.__pushChatAttachment(res.attachment, cid);
    } catch (err) {
      ui.toast(`Der kunne ikke tages et billede. ${err.message}`, true);
    } finally {
      btn.disabled = false;
    }
  });

  let timer;
  window.addEventListener('aihub-login', () => {
    pollCompanions();
    timer ||= setInterval(() => { if (!document.hidden) pollCompanions(); }, 10000);
  });
})();
