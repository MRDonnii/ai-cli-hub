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

  // ==================== 2. FIL-BROWSER & KODEFREMVISER I HØJRE SKUFFE ====================
  let curSubpath = '';
  let curViewingFile = null;
  let shownFor = '', turn = 0;
  const folder = () => $('chat-cwd')?.value || '/home/aihub/projects';
  const filesOpen = () => !document.hidden && !$('git-drawer')?.classList.contains('hidden') && $('drawer-pane-files') && !$('drawer-pane-files').classList.contains('hidden');
  window.__every(() => { if (filesOpen() && shownFor !== `${window.__getActiveChatId?.() || ''} ${folder()}`) loadFileBrowser(); }, 700);

  async function loadFileBrowser(subpath = '') {
    const cwd = folder(), box = $('fb-entries');
    if (!box) return;
    // En anden samtale eller mappe: begynd forfra, så en fil fra den gamle ikke bliver stående
    const now = `${window.__getActiveChatId?.() || ''} ${cwd}`;
    if (now !== shownFor) { shownFor = now; subpath = ''; curViewingFile = null; $('fb-viewer-wrap').classList.add('hidden'); }
    curSubpath = subpath;
    const mine = ++turn;
    box.innerHTML = '<div class="muted">Henter filer …</div>';
    try {
      const res = await api(`/api/files/list?cwd=${encodeURIComponent(cwd)}&subpath=${encodeURIComponent(subpath)}`);
      if (mine !== turn) return;
      let html = '';
      if (res.subpath) {
        html += `<button type="button" class="git-file-row git-mine" data-rel="${esc(res.parent)}" onclick="window.__fbOpenDir(this.dataset.rel)">${ui.icon('back').outerHTML}<span>${esc(res.subpath)}</span></button>`;
      }
      html += (res.entries || []).map((e) => e.is_dir
        ? `<button type="button" class="git-file-row git-mine" data-rel="${esc(e.rel)}" onclick="window.__fbOpenDir(this.dataset.rel)">${ui.icon('folder').outerHTML}<span data-raa>${esc(e.name)}</span></button>`
        : `<button type="button" class="git-file-row git-mine" data-rel="${esc(e.rel)}" onclick="window.__fbOpenFile(this.dataset.rel)">${ui.icon('file').outerHTML}<span data-raa style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${esc(e.name)}</span></button>`
      ).join('');
      box.innerHTML = html || '<div class="muted">Mappen er tom.</div>';
    } catch (err) {
      if (mine !== turn) return;
      box.innerHTML = `<div class="error-box">${esc(err.message)}</div>`;
    }
  }

  window.__fbOpenDir = (sub) => loadFileBrowser(sub);
  window.__fbOpenFile = async (rel) => {
    const cwd = folder(), was = shownFor;
    try {
      const res = await api(`/api/files/read?cwd=${encodeURIComponent(cwd)}&path=${encodeURIComponent(rel)}`);
      if (was !== shownFor) return;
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
      inp.value = `${window.__t(`Læs filen \`${curViewingFile.path}\` og hjælp mig med:`)}\n` + (inp.value || '');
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
    const code = (btn.closest('.code-wrap').querySelector('code')?.textContent || '').trim();
    if (!code) return;
    // En tegning vises som et billede og en side i den store visning: uden adgang til nettet, og den stopper, når den lukkes.
    const drawing = /^(<\?xml[^>]*>\s*)?<svg[\s>]/i.test(code);
    window.__viewPictures([{ kind: drawing ? 'diagram' : 'page', code, name: drawing ? 'Tegning' : (code.match(/<title>([^<]{1,60})<\/title>/i) || [])[1] || 'Side' }], 0, btn);
  };

  // ==================== 4. EKSPORTÉR SAMTALE (MARKDOWN) ====================
  $('chat-export-btn')?.addEventListener('click', () => {
    const cid = window.__getActiveChatId ? window.__getActiveChatId() : null;
    if (!cid) { ui.toast('Vælg en samtale først.'); return; }
    window.__away.save(cid);
  });
})();
