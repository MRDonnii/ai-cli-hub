// Loft for forbrug, driftshelbred, USB til testmaskiner og tastaturet i menuerne. Alt ligger i menuer og indstillinger.
(() => {
  const ui = window.__ui, S = window.__chatState;
  if (!ui || !S) return;
  const { $, el, row, group, note } = ui;
  const nr = (v) => Math.max(0, Math.round(Number(String(v).replace(/[.\s]/g, '')) || 0));
  const num = (label, value, hint) => ui.field(label, { inputMode: 'numeric', value: value ? String(value) : '', placeholder: 'Intet loft' }, hint);
  const count = (n) => Number(n || 0).toLocaleString('da-DK');

  // ==================== Loft ====================
  const budgetUrl = (id) => `/api/chats/${encodeURIComponent(id)}/budget`;
  async function budgetAct(cid, what) {
    if (!cid) return;
    if (what === 'raise') return openBudget(cid);
    try {
      await ui.api(budgetUrl(cid), what === 'off' ? { turns: 0, tokens: 0, go_on: true } : { go_on: true });
      ui.toast(what === 'off' ? 'Loftet for samtalen er fjernet' : 'Fortsætter. Der tælles forfra.');
      window.__pollSoon?.();
    } catch (err) { ui.toast(err.message, true); }
  }
  async function openBudget(cid) {
    if (!cid) return ui.toast('Åbn en samtale først');
    let now;
    try { now = await ui.api(budgetUrl(cid)); } catch (err) { return ui.toast(err.message, true); }
    const turns = num('Højst antal svar', now.limit_turns), tokens = num('Højst antal tokens', now.limit_tokens, 'Tokens er det, udbyderen tæller forbruget i.');
    let sheet = null;
    const more = [];
    if (now.paused || now.hard_reached) more.push(ui.button('Fortsæt', async () => { await budgetAct(cid, 'go'); sheet.close(); }, { cls: 'full lead' }));
    if (now.limit_turns || now.limit_tokens) more.push(ui.button('Fjern loftet', async () => { await budgetAct(cid, 'off'); sheet.close(); }, { cls: 'full' }));
    sheet = ui.form({
      title: 'Loft for samtalen', submitText: 'Gem loftet',
      fields: [note(`Brugt indtil nu: ${count(now.turns)} svar og ${count(now.tokens)} tokens. Når loftet er nået, venter køen, til du siger til.`, 'soft'),
        now.message && note(now.message, 'bad'), turns.box, tokens.box, ...more].filter(Boolean),
      submit: async () => {
        await ui.api(budgetUrl(cid), { turns: nr(turns.value), tokens: nr(tokens.value) });
        ui.toast('Loftet er gemt');
        window.__pollSoon?.();
      },
    });
  }
  async function openGlobal() {
    let prefs;
    try { prefs = await ui.api('/api/prefs'); } catch (err) { return ui.toast(err.message, true); }
    const turns = num('Højst antal svar pr. samtale', prefs.budget?.turns), tokens = num('Højst antal tokens pr. samtale', prefs.budget?.tokens);
    ui.form({
      title: 'Fælles loft', submitText: 'Gem',
      fields: [note('Gælder alle samtaler, der ikke har deres eget loft. Lad feltet stå tomt for intet loft.', 'soft'), turns.box, tokens.box],
      submit: async () => { await ui.api('/api/prefs/budget', { turns: nr(turns.value), tokens: nr(tokens.value) }, 'PUT'); ui.toast('Gemt'); },
    });
  }
  window.__loft = { open: openBudget, act: budgetAct, global: openGlobal };

  // ==================== Driftshelbred ====================
  const gb = (bytes) => `${(bytes / 1024 ** 3).toFixed(1).replace('.', ',')} GB`;
  const when = (s) => (s ? ui.when(new Date(s * 1000)) : 'Aldrig');
  const EVENTS = { login: 'Login', logout: 'Logget ud', login_failed: 'Forkert login', terminal: 'Terminal åbnet', download: 'Fil hentet', restore: 'Sikkerhedskopi gendannet' };
  function voiceText(v) {
    if (!v || v.device === 'error') return ['Svarer ikke', 'warn'];
    if (v.device === 'cpu') return ['Kører på processoren (langsommere)', 'warn'];
    if (v.device === 'cuda' || v.device === 'gpu') return ['Kører på grafikkortet', ''];
    return ['Ikke startet endnu', ''];
  }
  async function securityLog() {
    const { events = [] } = await ui.api('/api/security/log?limit=100');
    ui.sheet({ title: 'Sikkerhedslog', wide: true, body: events.length
      ? group('', events.map((e) => row({ dot: e.ok === false ? 'err' : 'ok', title: `${EVENTS[e.event] || e.event}${e.ok === false ? ' (afvist)' : ''}`, sub: window.__raa([when(e.ts), e.actor, e.ip, typeof e.detail === 'string' ? e.detail : ''].filter(Boolean).join(' · ')), wrap: true })))
      : note('Der er ikke sket noget, der skal skrives ned.') });
  }
  function healthBody(h, auto, reload) {
    const [voice, voiceTone] = voiceText(h.voice);
    const rc = h.rc || {}, disk = h.disk?.usage || {}, reserve = h.reserve || {};
    const hour = `${String(auto?.hour ?? 3).padStart(2, '0')}:${String(auto?.minute ?? 30).padStart(2, '0')}`;
    return [
      (h.warnings || []).length
        ? group('Det skal du kigge på', h.warnings.map((text) => row({ dot: 'warn', title: text, wrap: true })))
        : group('', [row({ dot: 'ok', title: 'Alt ser fint ud' })]),
      group('Hubben', [
        row({ title: 'Udgave', value: h.app_version }),
        row({ title: 'Selve containeren', value: h.needs_container_rebuild ? 'Bør bygges igen' : 'Passer', tone: h.needs_container_rebuild ? 'warn' : '' }),
        row({ title: 'Tale til tekst', value: voice, tone: voiceTone }),
        rc.total ? row({ title: 'Agenter til Claude-appen', value: `${rc.running || 0} af ${rc.total} kører` }) : null,
        h.ram ? row({ title: 'Hukommelse', value: h.ram.level >= 2 ? 'Presset' : 'Fin', tone: h.ram.level >= 2 ? 'warn' : '' }) : null,
        disk.free_bytes !== undefined ? row({ title: 'Ledig plads', value: gb(disk.free_bytes) }) : null,
        reserve.configured ? row({ title: 'Reserve', value: reserve.reachable ? 'Svarer' : 'Svarer ikke', tone: reserve.reachable ? '' : 'warn' }) : null,
      ].filter(Boolean)),
      group('Sikkerhedskopi', [
        row({ title: 'Sidste kopi', value: when(h.backup?.last_backup_at) }),
        row({ title: 'Tag en kopi hver nat', sub: `Klokken ${hour}`, on: Boolean(auto?.enabled), onToggle: async (enabled) => { await ui.api('/api/schedules/auto-backup', { enabled, hour: auto?.hour ?? 3, minute: auto?.minute ?? 30 }); await reload(); } }),
      ]),
      group('', [row({ icon: 'log', title: 'Sikkerhedslog', run: securityLog }), row({ icon: 'updates', title: 'Tjek igen', arrow: false, run: reload })]),
    ];
  }
  async function openHealth() {
    const box = el('div', '', ui.loading());
    ui.sheet({ title: 'Driftshelbred', body: box, wide: true });
    const load = async () => {
      try {
        const [h, s] = await Promise.all([ui.api('/api/health/full'), ui.api('/api/schedules').catch(() => ({}))]);
        box.replaceChildren(...healthBody(h, s.auto_backup, load));
      } catch (err) { box.replaceChildren(note(err.message, 'bad'), ui.button('Prøv igen', load)); }
    };
    await load();
  }
  window.__drift = { open: openHealth };

  // ==================== USB til en testmaskine ====================
  async function openUsb(base, title, running) {
    const box = el('div', '', ui.loading()), host = ui.field('Delt fra en anden computer (adresse)', { placeholder: 'fx 192.168.1.20' });
    let address = '';
    ui.sheet({ title: `USB-stik til ${window.__raa(title)}`, body: box });
    async function connect(body) {
      try { await ui.api(`${base}/usb/connect`, body); } catch (err) {
        // Bruger serveren selv enheden, skal der siges ja en gang til.
        if (!/bruges af serveren/.test(err.message) || !await ui.ask({ title: 'Tag den fra serveren?', text: err.message, yes: 'Tag den', danger: true })) throw err;
        await ui.api(`${base}/usb/connect`, { ...body, force: true });
      }
      await load();
    }
    async function load() {
      let d;
      try { d = await ui.api(`${base}/usb?address=${encodeURIComponent(address)}`); } catch (err) { box.replaceChildren(note(err.message, 'bad'), ui.button('Prøv igen', load)); return; }
      if (!d.supported) { box.replaceChildren(note(d.reason || 'USB virker ikke til denne testmaskine.')); return; }
      const devices = d.devices.map((x) => row({
        dot: x.attached ? 'ok' : '', title: window.__raa(x.name), wrap: true,
        sub: x.attached ? 'Sidder i testmaskinen' : x.drivers?.length && !x.remote ? 'Bruges af serveren' : 'Ledig',
        value: x.attached ? 'Tag ud' : 'Sæt i', arrow: false,
        run: running ? async () => { if (x.attached) { await ui.api(`${base}/usb/disconnect`, { port: x.port }); await load(); } else await connect({ port: x.port }); } : undefined,
      }));
      const find = ui.button('Vis dens enheder', async () => { address = host.value.trim(); await load(); });
      host.value = address;
      box.replaceChildren(...[
        !running && note('Start testmaskinen, før du sætter en enhed i.', 'soft'),
        group('På serveren', devices.length ? devices : [row({ title: 'Ingen enheder fundet' })]),
        d.remote && group('På den anden computer', d.remote.length ? d.remote.map((x) => row({ title: window.__raa(x.name), sub: x.busid, value: 'Sæt i', arrow: false, run: running ? () => connect({ address, busid: x.busid }) : undefined })) : [row({ title: 'Ingen enheder delt' })]),
        el('div', 'u-fields', host.box, find),
      ].filter(Boolean));
    }
    await load();
  }
  window.__usb = { open: openUsb };

  // ==================== Tastatur ====================
  // Piletaster i /-menuen. Ligger før skrivefeltets egen Enter, så valget ikke sendes som besked.
  let picked = 0;
  const slash = () => { const m = $('slash-menu'); return m && !m.classList.contains('hidden') ? [...m.querySelectorAll('.slash-item')] : []; };
  const paint = (items) => items.forEach((b, i) => { b.classList.toggle('sel', i === picked); if (i === picked) b.scrollIntoView({ block: 'nearest' }); });
  $('chat-input')?.addEventListener('input', () => { picked = 0; requestAnimationFrame(() => paint(slash())); });
  document.addEventListener('keydown', (e) => {
    if (e.isComposing) return;
    const items = e.target === $('chat-input') ? slash() : [];
    if (items.length) {
      const step = { ArrowDown: 1, ArrowUp: -1 }[e.key];
      if (step) { e.preventDefault(); e.stopPropagation(); picked = (picked + step + items.length) % items.length; paint(items); return; }
      if ((e.key === 'Enter' && !e.shiftKey) || e.key === 'Tab') { e.preventDefault(); e.stopPropagation(); items[Math.min(picked, items.length - 1)].click(); return; }
      if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); $('slash-menu').classList.add('hidden'); return; }
    }
    const menu = document.querySelector('.ctx-menu:not(.hidden)');
    if (menu) {
      const all = [...menu.querySelectorAll('button, a')], i = all.indexOf(document.activeElement);
      const to = { ArrowDown: all[(i + 1) % all.length], ArrowUp: all.at(i <= 0 ? -1 : i - 1), Home: all[0], End: all.at(-1) }[e.key];
      if (to) { e.preventDefault(); e.stopPropagation(); to.focus(); }
    }
  }, true);
  window.addEventListener('keydown', (e) => {
    if (!(e.ctrlKey || e.metaKey) || !e.shiftKey || e.altKey || e.key.toLowerCase() !== 'a' || $('app-shell').classList.contains('hidden')) return;
    e.preventDefault();
    window.__agenter?.show();
  });

  // ==================== Rækkerne i Indstillinger ====================
  const settings = $('settings-box');
  const groupOf = (name) => [...(settings?.querySelectorAll('.u-group') || [])].find((g) => [name, window.__t(name)].includes(g.querySelector('.u-h')?.textContent))?.querySelector('.u-list');
  const limitRow = row({ icon: 'meter', title: 'Loft for svar og forbrug', run: openGlobal });
  const healthRow = row({ icon: 'info', title: 'Driftshelbred', run: openHealth });
  groupOf('Konti og kvote')?.append(limitRow);
  groupOf('Hubben')?.prepend(healthRow);
  const own = () => { limitRow.hidden = healthRow.hidden = Boolean(window.__me?.guest); };
  window.addEventListener('aihub-login', own);
  own();
})();
