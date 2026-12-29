// Samlet import og synkronisering af chats fra Claude, ChatGPT, Gemini, tekst og andre maskiner.
(() => {
  const ui = window.__ui;
  if (!ui) return;
  const { $, api, el, row, group, note, button, field, select } = ui;

  const COLORS = {
    'claude-web': '#d97757',
    'chatgpt-web': '#10a37f',
    'gemini-web': '#4285f4',
    'other-web': '#a78bfa',
    markdown: '#94a3b8',
  };

  function openImportedChat(cid, sheet) {
    if (!cid) return;
    sheet?.close();
    if (window.__mobile && ui.phone.matches) return window.__mobile.openChat(cid);
    document.querySelector('.nav-item[data-view="chat"]')?.click();
    setTimeout(() => window.__openChat?.(cid), 80);
  }

  async function refreshChatsAfterImport() {
    try {
      await window.__loadChats?.();
    } catch {}
    try {
      const { chats = [] } = await api('/api/chats');
      if ($('nav-chat-count')) $('nav-chat-count').textContent = chats.length;
    } catch {}
  }

  function projectOptions() {
    const projs = window.__chatState?.chatProjects || [];
    return [['', 'Vælg projekt automatisk'], ...projs.map((p) => [p.id, window.__raa(p.name)])];
  }

  async function uploadMultipart(path, formData) {
    const res = await fetch(path, { method: 'POST', credentials: 'same-origin', body: formData });
    const data = await res.json().catch(() => ({}));
    if (res.ok) return data;
    throw new Error(typeof data.detail === 'string' ? data.detail : `Det gik ikke (fejl ${res.status}).`);
  }

  async function open() {
    let pickedFile = null;
    let status = {};
    try { status = await api('/api/import/status'); } catch {}

    const fileInput = el('input', '');
    fileInput.type = 'file';
    fileInput.accept = '.zip,.json,.md,.txt,.html,.htm';
    fileInput.hidden = true;

    const drop = el('div', 'imp-drop',
      el('strong', '', 'Træk en eksportfil herind, eller tryk for at vælge'),
      el('span', '', 'ZIP, JSON, HTML eller Markdown fra Claude, ChatGPT og Gemini'));
    drop.tabIndex = 0;
    drop.setAttribute('role', 'button');

    const previewBox = el('div', '');
    const filterField = field('Kun chats der indeholder (valgfrit)', { placeholder: 'Søgeord …', maxLength: 80 });
    const limitField = field('Højst antal', { value: '300', maxLength: 5 });
    const projPick = select('Projekt', projectOptions(), '');

    const pasteTitle = field('Titel (valgfri)', { placeholder: 'Sættes automatisk ud fra første besked', maxLength: 120 });
    const pasteArea = el('textarea', 'imp-paste');
    pasteArea.placeholder = 'Indsæt en kopieret samtale (f.eks. Bruger: … / Assistent: …) eller rå JSON her …';
    const pasteProj = select('Projekt', projectOptions(), '');
    const pasteBox = el('div', 'imp-preview', pasteTitle.box, pasteArea, pasteProj.box);
    pasteBox.hidden = true;

    const statusLines = () => {
      const counts = status.counts || {};
      const labels = status.labels || {};
      const badges = Object.entries(counts).filter(([, n]) => n > 0).map(([k, n]) => {
        const dot = el('i', '');
        dot.style.background = COLORS[k] || '#94a3b8';
        return el('span', 'imp-badge', dot, `${labels[k] || k}: ${n}`);
      });
      const subBits = [];
      const last = (words, ts) => subBits.push(`${words} ${ui.when(new Date(ts * 1000))}`);
      if (status.last_live_sync) last('Sidst hentet fra browseren', status.last_live_sync);
      if (status.last_machine_sync) last('Sidst hentet fra maskiner', status.last_machine_sync);
      if (status.last_file_import?.ts) last('Seneste fil hentet ind', status.last_file_import.ts);
      if (!badges.length && !subBits.length) return null;
      return el('div', 'imp-preview',
        Boolean(badges.length) && el('div', 'imp-badges', ...badges),
        ...subBits.map((bit) => el('span', 'u-s wrap', bit)));
    };

    const statusWrap = el('div', '');
    const paintStatus = () => {
      statusWrap.replaceChildren(...[statusLines()].filter(Boolean));
    };
    paintStatus();

    let sheet;
    async function inspectFile(file) {
      if (!file) return;
      pickedFile = file;
      previewBox.replaceChildren(note('Læser filen og tæller samtaler …', 'soft'));
      const fd = new FormData();
      fd.append('file', file);
      try {
        const p = await uploadMultipart('/api/import/preview', fd);
        if (!p.total) {
          previewBox.replaceChildren(note('Ingen samtaler blev fundet i filen. Tjek at det er en eksportfil med beskeder.', 'bad'));
          return;
        }
        const badges = Object.entries(p.by_source || {}).map(([src, count]) => {
          const dot = el('i', '');
          dot.style.background = COLORS[src] || '#94a3b8';
          return el('span', 'imp-badge', dot, `${(p.labels || {})[src] || src}: ${count}`);
        });
        const samples = (p.samples || []).map((s) => el('div', 'imp-sample',
          el('span', 'imp-sample-t', window.__raa(s.title)),
          el('span', 'imp-sample-m', `${s.label} · ${s.messages} beskeder`)));
        const runBtn = button(`Importér ${p.total === 1 ? '1 samtale' : `op til ${p.total} samtaler`}`, async () => {
          const up = new FormData();
          up.append('file', pickedFile);
          up.append('limit', String(parseInt(limitField.value, 10) || 300));
          up.append('query', filterField.value.trim());
          up.append('project_id', projPick.value || '');
          const r = await uploadMultipart('/api/import/upload', up);
          await refreshChatsAfterImport();
          ui.toast(`${r.imported} nye og ${r.updated} opdaterede samtaler hentet ind.${r.unchanged ? ` ${r.unchanged} var uændrede.` : ''}`);
          if (r.imported + r.updated === 1 && r.last_chat_id) openImportedChat(r.last_chat_id, sheet);
          else if (r.imported + r.updated > 0) sheet?.close();
          else {
            status = await api('/api/import/status').catch(() => status);
            paintStatus();
          }
        }, { cls: 'lead full', icon: 'save' });

        previewBox.replaceChildren(el('div', 'imp-preview',
          el('strong', '', `${window.__raa(p.filename)} — ${p.total} ${p.total === 1 ? 'samtale fundet' : 'samtaler fundet'}`),
          el('div', 'imp-badges', ...badges),
          Boolean(samples.length) && el('div', 'imp-samples', ...samples),
          el('div', 'imp-grid', filterField.box, limitField.box),
          projPick.box,
          runBtn));
      } catch (err) {
        previewBox.replaceChildren(note(err.message, 'bad'));
      }
    }

    drop.addEventListener('click', () => fileInput.click());
    drop.addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); fileInput.click(); } });
    fileInput.addEventListener('change', () => { if (fileInput.files?.[0]) inspectFile(fileInput.files[0]); fileInput.value = ''; });
    drop.addEventListener('dragover', (e) => { e.preventDefault(); drop.classList.add('over'); });
    drop.addEventListener('dragleave', () => drop.classList.remove('over'));
    drop.addEventListener('drop', (e) => {
      e.preventDefault();
      drop.classList.remove('over');
      if (e.dataTransfer?.files?.[0]) inspectFile(e.dataTransfer.files[0]);
    });

    const pasteRunBtn = button('Opret samtale fra det indsatte', async () => {
      const r = await api('/api/import/text', {
        text: pasteArea.value,
        title: pasteTitle.value.trim(),
        project_id: pasteProj.value || '',
      });
      await refreshChatsAfterImport();
      ui.toast(r.imported ? 'Samtalen er oprettet.' : 'Samtalen er opdateret.');
      if (r.chat_id) openImportedChat(r.chat_id, sheet);
    }, { cls: 'lead full', icon: 'plus' });
    pasteBox.append(pasteRunBtn);

    const togglePasteRow = row({
      icon: 'text',
      title: 'Indsæt kopieret samtale eller JSON',
      sub: 'Sæt tekst direkte ind uden at gemme en fil først',
      run: () => { pasteBox.hidden = !pasteBox.hidden; if (!pasteBox.hidden) pasteArea.focus(); },
    });

    const machines = status.eligible_machines || [];
    const machineRow = machines.length && row({
      icon: 'machines',
      title: 'Hent CLI-samtaler fra andre maskiner nu',
      sub: machines.map((m) => window.__raa(m.name)).join(', '),
      run: async () => {
        const r = await api('/api/import/sync-machines', {});
        await refreshChatsAfterImport();
        ui.toast(`Synkroniseret fra ${machines.length} ${machines.length === 1 ? 'maskine' : 'maskiner'} (${r.files_updated || 0} nye/ændrede filer).`);
        status = await api('/api/import/status').catch(() => status);
        paintStatus();
      },
    });

    const browserRow = row({
      icon: 'globe',
      title: 'Automatisk live-synk fra browseren',
      sub: 'Henter nye chats fra claude.ai, chatgpt.com og gemini.google.com — også fra telefonen',
      run: () => {
        sheet?.close();
        document.querySelector('.nav-item[data-view="browser"]')?.click();
        ui.open?.('browser');
      },
    });

    const body = el('div', 'imp-wrap',
      statusWrap,
      fileInput,
      drop,
      previewBox,
      group('Flere måder at hente på', [togglePasteRow, machineRow, browserRow].filter(Boolean)),
      pasteBox);

    sheet = ui.sheet({ title: 'Importér chats og samtaler', body });
  }

  function exportJson(chatId) {
    if (!chatId) { ui.toast('Vælg en samtale først.'); return; }
    location.href = `/api/chats/${encodeURIComponent(chatId)}/export?fmt=json`;
  }

  document.getElementById('chat-import-btn')?.addEventListener('click', () => open());

  window.__importer = { open, exportJson };
})();
