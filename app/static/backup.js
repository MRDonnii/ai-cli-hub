// Indstillinger → Sikkerhedskopi: hent én samlet kopi, eller læg en tidligere kopi ind igen.
(() => {
  const ui = window.__ui;
  if (!ui) return;
  const { $, api, el, row, group, note } = ui;
  const box = $('backup-box');
  if (!box) return;

  let info = null;
  let withSecrets = false;

  // --- Tekster i almindelige ord ---
  function formatSize(bytes) {
    const n = Number(bytes || 0);
    if (n < 1024 * 1024) return 'under 1 MB';
    if (n < 100 * 1024 * 1024) return `ca. ${(n / (1024 * 1024)).toFixed(1).replace('.', ',')} MB`;
    if (n < 1024 * 1024 * 1024) return `ca. ${Math.round(n / (1024 * 1024))} MB`;
    return `ca. ${(n / (1024 * 1024 * 1024)).toFixed(1).replace('.', ',')} GB`;
  }

  function lastLabel(ts) {
    if (!ts) return 'Aldrig';
    const days = Math.max(0, Math.round((new Date().setHours(0, 0, 0, 0) - new Date(ts * 1000).setHours(0, 0, 0, 0)) / 86400000));
    if (days === 0) return 'i dag';
    if (days === 1) return 'i går';
    return `for ${days} dage siden`;
  }

  function formatDate(ts) {
    if (!ts) return 'Ukendt dato';
    const d = new Date(ts * 1000);
    return `${d.toLocaleDateString('da-DK', { day: 'numeric', month: 'long', year: 'numeric' })} ${ui.clock(d)}`;
  }

  function countWord(n, one, many) {
    return `${n} ${n === 1 ? one : many}`;
  }

  // --- Hent en kopi ---
  async function downloadFile(includeSecrets, password) {
    let res;
    try {
      res = await fetch('/api/backup/download', {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ include_secrets: includeSecrets, password }),
      });
    } catch {
      throw new Error('Ingen forbindelse til hubben.');
    }
    if (!res.ok) {
      const data = await res.json().catch(() => ({}));
      if (res.status === 401) window.__showLogin?.();
      throw new Error((typeof data.detail === 'string' && data.detail) || 'Kopien kunne ikke hentes.');
    }
    const cd = res.headers.get('content-disposition') || '';
    const match = cd.match(/filename="([^"]+)"/);
    const filename = match ? match[1] : (includeSecrets ? 'ai-cli-hub-kopi-med-noegler.tar.gz.enc' : 'ai-cli-hub-kopi.tar.gz');
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    document.body.append(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 10000);
    await load().catch(() => {});
    ui.toast('Sikkerhedskopien er hentet.');
  }

  async function startDownload(btn) {
    if (!withSecrets) {
      const label = btn?.lastChild;
      const before = label?.textContent || 'Hent en kopi';
      if (label) label.textContent = 'Laver kopi …';
      try {
        await downloadFile(false, '');
      } finally {
        if (label) label.textContent = before;
      }
      return;
    }
    const pass1 = ui.field('Kode', { type: 'password', autocomplete: 'new-password', minLength: 8 }, 'Mindst 8 tegn.');
    const pass2 = ui.field('Skriv koden igen', { type: 'password', autocomplete: 'new-password', minLength: 8 });
    ui.form({
      title: 'Lås kopien med en kode',
      submitText: 'Hent låst kopi',
      fields: [
        note('Kopien indeholder nøgler og adgang og bliver låst med din kode. Husk koden, for uden den kan kopien ikke åbnes igen.', 'soft'),
        pass1.box,
        pass2.box,
      ],
      submit: async (f) => {
        if (pass1.value.length < 8 || !pass1.value.trim()) {
          pass1.focus();
          throw new Error('Vælg en kode på mindst 8 tegn.');
        }
        if (pass1.value !== pass2.value) {
          pass2.focus();
          throw new Error('De to koder er ikke ens.');
        }
        f.say('Laver låst kopi …', 'work');
        await downloadFile(true, pass1.value);
      },
    });
    pass1.focus();
  }

  // --- Læg en kopi ind igen ---
  const fileInput = el('input', '');
  fileInput.type = 'file';
  fileInput.accept = '.gz,.tar.gz,.enc,application/gzip,application/octet-stream';
  fileInput.hidden = true;
  document.body.append(fileInput);

  async function postInspect(formData) {
    let res;
    try {
      res = await fetch('/api/backup/inspect', {
        method: 'POST',
        credentials: 'same-origin',
        body: formData,
      });
    } catch {
      throw new Error('Ingen forbindelse til hubben.');
    }
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      if (res.status === 401) window.__showLogin?.();
      throw new Error((typeof data.detail === 'string' && data.detail) || 'Filen kunne ikke læses.');
    }
    return data;
  }

  function askPassword(token) {
    const pass = ui.field('Kode til kopien', { type: 'password', autocomplete: 'current-password' });
    ui.form({
      title: 'Kopien er låst',
      submitText: 'Åbn kopi',
      fields: [
        note('Skriv koden, du valgte, da kopien blev lavet. Hubben viser først indholdet, før noget bliver ændret.', 'soft'),
        pass.box,
      ],
      submit: async (f) => {
        if (!pass.value) {
          pass.focus();
          throw new Error('Skriv koden først.');
        }
        f.say('Åbner kopien …', 'work');
        const fd = new FormData();
        fd.append('token', token);
        fd.append('password', pass.value);
        const inspected = await postInspect(fd);
        const usedPass = pass.value;
        f.close();
        confirmRestore(inspected, usedPass);
        return 'bliv';
      },
    });
    pass.focus();
  }

  function confirmRestore(inspected, password) {
    const plan = inspected.plan || {};
    const parts = [];
    if (plan.add_chats) parts.push(`${countWord(plan.add_chats, 'manglende samtale', 'manglende samtaler')} bliver lagt til.`);
    if (plan.update_chats) parts.push(`${countWord(plan.update_chats, 'ældre samtale', 'ældre samtaler')} her bliver opdateret fra kopien.`);
    if (plan.skip_newer_chats) parts.push(`${countWord(plan.skip_newer_chats, 'nyere samtale', 'nyere samtaler')} her bliver ikke rørt.`);
    if (plan.skip_running_chats) parts.push(`${countWord(plan.skip_running_chats, 'samtale', 'samtaler')} kører lige nu og bliver ikke rørt.`);
    if (!parts.length) parts.push('Det, der mangler her (projekter, indstillinger, færdigheder og filer), bliver lagt til.');

    const secretsOpt = inspected.has_secrets ? ui.check('Læg også manglende nøgler og adgang ind', false) : null;
    const summaryRows = [
      row({ icon: 'clock', title: 'Lavet', value: formatDate(inspected.created_at) }),
      row({ icon: 'chat', title: 'Samtaler i kopien', value: countWord(inspected.chat_count || 0, 'samtale', 'samtaler') }),
      row({ icon: 'info', title: 'Udgave', value: inspected.hub_version ? `Version ${inspected.hub_version}` : 'Ukendt' }),
      row({ icon: 'save', title: 'Størrelse udpakket', value: formatSize(inspected.unpacked_bytes) }),
    ];

    ui.form({
      title: 'Læg denne kopi ind?',
      submitText: 'Læg kopien ind',
      fields: [
        group('', summaryRows),
        note(parts.join(' ')),
        secretsOpt && secretsOpt.box,
        note('Det, der bliver ændret, bliver først gemt i en kopi på serveren.', 'soft'),
      ].filter(Boolean),
      submit: async (f) => {
        f.say('Lægger kopien ind …', 'work');
        const res = await api('/api/backup/restore', {
          token: inspected.token,
          password: password || '',
          restore_secrets: Boolean(secretsOpt?.checked),
        });
        const doneLines = [];
        if (res.added_chats) doneLines.push(`${countWord(res.added_chats, 'samtale', 'samtaler')} lagt til.`);
        if (res.updated_chats) doneLines.push(`${countWord(res.updated_chats, 'samtale', 'samtaler')} opdateret.`);
        if (res.added_files) doneLines.push(`${countWord(res.added_files, 'fil', 'filer')} lagt til.`);
        if (res.merged_settings) doneLines.push('Manglende indstillinger og projekter lagt til.');
        if (res.restored_secrets) doneLines.push(`${countWord(res.restored_secrets, 'manglende nøglefil', 'manglende nøglefiler')} lagt til.`);
        if (res.skipped_running_chats) doneLines.push(`${countWord(res.skipped_running_chats, 'samtale', 'samtaler')} i gang blev ikke rørt.`);
        if (!doneLines.length) doneLines.push('Alt fra kopien fandtes allerede her i mindst lige så ny udgave.');
        if (res.snapshot_saved) doneLines.push('En kopi af det, der blev ændret, ligger gemt på serveren.');
        f.done(note(doneLines.join(' ')));
        await load().catch(() => {});
        window.__reloadChats?.();
        window.__reloadProjects?.();
        window.dispatchEvent(new CustomEvent('aihub-backup-restored'));
        return 'bliv';
      },
    });
  }

  fileInput.addEventListener('change', async () => {
    const picked = fileInput.files?.[0];
    fileInput.value = '';
    if (!picked) return;
    ui.toast('Undersøger filen …');
    try {
      const fd = new FormData();
      fd.append('file', picked);
      const inspected = await postInspect(fd);
      if (inspected.needs_password) {
        askPassword(inspected.token);
      } else {
        confirmRestore(inspected, '');
      }
    } catch (err) {
      ui.toast(err.message, true);
    }
  });

  function pickFile() {
    fileInput.click();
  }

  // --- Tegning af siden ---
  function paint() {
    if (!info) return;
    const totalBytes = withSecrets ? info.estimated_bytes + info.estimated_secrets_bytes : info.estimated_bytes;
    const last = lastLabel(info.last_backup_at);
    // Rolig visning uden advarselsfarve
    ui.setValue('backup', last);

    const downloadBtn = ui.button('Hent en kopi', (b) => startDownload(b), { cls: 'lead', icon: 'save', key: 'backup-download' });
    const countText = `${countWord(info.counts?.chats || 0, 'samtale', 'samtaler')}, ${countWord(info.counts?.projects || 0, 'projekt', 'projekter')}`;

    const hero = el(
      'div',
      'u-card u-hero',
      el('h2', '', 'Sikkerhedskopi'),
      note(`Sidste kopi: ${last}`, 'soft'),
      note(`Gemmer dine samtaler, projekter, indstillinger, færdigheder, planlagte opgaver, billeder og filer fra samtalerne samt navne på konti i én fil (${countText}, ${formatSize(totalBytes)}).`, 'soft'),
      el('div', 'u-btns', downloadBtn),
    );

    const options = info.has_encryption
      ? group(
          'Nøgler og adgang',
          [
            row({
              icon: 'key',
              title: 'Tag også nøgler og adgang med',
              sub: 'Filen låses med en kode, du selv skriver',
              on: withSecrets,
              onToggle: (on) => {
                withSecrets = on;
                paint();
              },
            }),
          ],
          'Som standard er adgangskoder, nøgler, logins til maskiner, beskednøgler og gæsters adgang ikke med. Slår du dette til, skal du vælge en kode, som skal bruges igen, når kopien lægges ind.',
        )
      : null;

    const restore = group(
      'Læg en kopi ind igen',
      [
        row({
          icon: 'updates',
          title: 'Vælg en sikkerhedskopi',
          sub: 'Viser først indholdet og spørger, før noget ændres',
          key: 'backup-restore',
          run: pickFile,
        }),
      ],
      'Det, der mangler her, bliver lagt til, og nyere samtaler her overskrives aldrig. Det, der bliver ændret, gemmes først i en kopi. Samtaler, der er i gang lige nu, røres ikke.',
    );

    const details = group(
      'Hvad der er med',
      [
        row({
          icon: 'check',
          title: 'Er med',
          sub: 'Samtaler, projekter, indstillinger, færdigheder, planlagte opgaver, billeder og filer fra samtalerne samt navne på konti.',
          value: formatSize(info.estimated_bytes),
          wrap: true,
        }),
        row({
          icon: 'minus',
          title: 'Er ikke med',
          sub: withSecrets
            ? 'Programmer, der hentes igen, stemmemodeller, gamle udgaver, prøverum, logfiler og midlertidige filer.'
            : 'Programmer, der hentes igen, stemmemodeller, gamle udgaver, prøverum, logfiler, midlertidige filer samt adgangskoder, nøgler og gæsters adgang.',
          wrap: true,
        }),
      ],
    );

    box.replaceChildren(...[hero, options, restore, details].filter(Boolean));
  }

  async function load() {
    if (window.__me?.guest) return;
    info = await api('/api/backup/info');
    paint();
  }

  ui.onView('backup', () => {
    if (!info) box.replaceChildren(ui.loading());
    load().catch((err) => {
      box.replaceChildren(note(err.message, 'bad'));
    });
  });

  window.addEventListener('aihub-login', (e) => {
    if (!e.detail?.guest) load().catch(() => {});
  });
})();
