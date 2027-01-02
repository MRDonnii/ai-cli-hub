// Siden Maskiner: dine egne maskiner, testmaskiner, skærm og containere.
// Navne og tekst fra maskiner sættes altid som tekst og aldrig som HTML, så de ikke kan køre som kode.
(() => {
  const ui = window.__ui;
  const { $, api, el, row, group, note, toast, field, select, check, form, ask } = ui;
  const S = { machines: null, local: {}, vms: Object.create(null), vmErrors: Object.create(null), sheets: new Set(), screen: null, fetched: 0 };
  const page = $('view-machines');
  const enc = encodeURIComponent;
  const vmUrl = (v) => `/api/machines/${enc(v.mid)}/vms/${enc(v.name)}`;
  const machine = (id) => (S.machines || []).find((m) => m.id === id);
  const again = () => { S.fetched = 0; return loop(); };

  // --- Byggesten ---
  const button = (label, run, { cls = '', name } = {}) => ui.button(label, run, { cls, name });
  const fold = (title, ...kids) => el('details', 'u-fold', el('summary', '', title), el('div', 'u-fields', ...kids));

  async function copy(text, f) {
    try { await navigator.clipboard.writeText(text); } catch {
      // Uden https findes udklipsholderen ikke, så feltet markeres og kopieres på den gamle måde.
      f.focus();
      f.select();
      if (!document.execCommand('copy')) return false;
    }
    return true;
  }
  function copyRow(label, value, multi) {
    const f = field(label, multi ? { tag: 'textarea', rows: 4, value, readOnly: true } : { value, readOnly: true });
    f.classList.add('mach-code');
    const b = button('Kopiér', async () => {
      b.lastChild.textContent = await copy(value, f) ? 'Kopieret' : 'Markeret';
      setTimeout(() => { b.lastChild.textContent = 'Kopiér'; }, 2000);
    }, { name: label });
    return el('div', 'mach-copy', f.box, b);
  }

  // Et ark, der tegnes om, når det, det viser, ændrer sig. make returnerer intet, når det er væk.
  function liveSheet(title, key, make) {
    const host = el('div', '');
    const paint = () => {
      const now = key();
      if (!now) return me.close();
      ui.draw(host, now, () => make(me));
    };
    const me = ui.sheet({ title, body: host, onClose: () => S.sheets.delete(paint) });
    S.sheets.add(paint);
    paint();
    return me;
  }

  function progressBar(value) {
    const bar = ui.bar(0, '');
    bar.setAttribute('role', 'progressbar');
    bar.setAttribute('aria-label', 'Fremgang');
    setBar(bar, value);
    return bar;
  }
  function setBar(bar, value) {
    const known = typeof value === 'number';
    bar.classList.toggle('wait', !known);
    bar.firstChild.style.width = known ? `${Math.max(0, Math.min(100, value))}%` : '';
    if (known) bar.setAttribute('aria-valuenow', Math.round(value)); else bar.removeAttribute('aria-valuenow');
  }

  // --- Maskiner ---
  const OS = { linux: 'Linux', macos: 'Mac', windows: 'Windows', unraid: 'Unraid', fleetdeck: 'FleetDeck' };
  const PLATFORM = { mac: 'Mac', macos: 'Mac', darwin: 'Mac', windows: 'Windows', linux: 'Linux' };
  const isKeyKind = (k) => k === 'unraid' || k === 'fleetdeck';

  function uptime(hours) {
    if (typeof hours !== 'number') return 'Tændt';
    if (hours >= 48) return `Tændt i ${Math.round(hours / 24)} dage`;
    return hours < 1 ? 'Lige tændt' : `Tændt i ${Math.round(hours)} ${Math.round(hours) === 1 ? 'time' : 'timer'}`;
  }
  const address = (m) => (m.kind === 'local' ? 'Serveren, hubben kører på' : isKeyKind(m.kind) ? m.url.replace(/^https?:\/\//, '') : `${m.ssh}${m.port && m.port !== 22 ? `:${m.port}` : ''}`);
  const machineStatus = (m) => (!m.online ? 'Kan ikke nås' : m.kind === 'fleetdeck' && typeof m.fleet_total === 'number' ? `${m.fleet_online} af ${m.fleet_total} tændt` : uptime(m.uptime_hours));
  const machineRow = (m) => row({ dot: m.online ? 'ok' : 'off', title: window.__raa(m.name), sub: [OS[m.os], machineStatus(m)].filter(Boolean).join(' · '), run: () => openMachine(m.id), key: `m ${m.id}` });

  function openMachine(id) {
    liveSheet(machine(id).name, () => machine(id), (me) => {
      const m = machine(id);
      const go = (run) => async () => { await run(); me.close(); };
      return [
        note(m.note || address(m), m.note ? '' : 'soft'),
        !m.online && note(m.error || 'Maskinen kan ikke nås lige nu.', 'bad'),
        group('', [
          !m.online && m.error_code === 'host_changed' && row({ icon: 'check', title: 'Godkend maskinen igen', run: () => { me.close(); trust(m); } }),
          !m.online && m.error_code === 'auth' && row({ icon: 'key', title: 'Giv adgang igen', run: () => { me.close(); addMachine(m); } }),
          m.online && !isKeyKind(m.kind) && row({ icon: 'terminal', title: 'Terminal', run: go(() => openTerminal(`/api/machines/${enc(id)}/terminal`, { container: null })) }),
          m.online && m.kind === 'fleetdeck' && row({ icon: 'machines', title: 'Maskiner i FleetDeck', value: typeof m.fleet_total === 'number' ? `${m.fleet_online}/${m.fleet_total}` : '', run: () => { me.close(); openFleetMachines(id); } }),
          m.online && row({ icon: 'chat', title: 'Bed en agent om noget', run: () => { me.close(); askAgent(m); } }),
          m.online && m.containers && row({ icon: 'box', title: 'Containere', run: () => { me.close(); openContainers(id); } }),
          row({ icon: 'refresh', title: 'Prøv forbindelsen', arrow: false, run: async () => { await again(); if (!S.fetched) { toast(status.textContent || 'Det kunne ikke prøves lige nu.', true); return; } const now = machine(id); toast(now?.online ? `${now.name} svarer.` : `${m.name} svarer ikke.`, !now?.online); } }),
        ].filter(Boolean)),
        group('', [
          row({ icon: 'edit', title: 'Navn og note', run: () => { me.close(); rename(m); } }),
          isKeyKind(m.kind) && row({ icon: 'key', title: 'Skift nøgle', run: () => { me.close(); addMachine(m); } }),
          row({ icon: 'trash', title: 'Fjern', danger: true, run: () => { me.close(); remove(m); } }),
        ].filter(Boolean), [m.note && address(m), m.online && m.fleet_version && `FleetDeck ${m.fleet_version}`, m.online && m.mem && `Hukommelse ${m.mem.replaceAll('.', ',')}`].filter(Boolean).join(' · ')),
      ];
    });
  }

  function openFleetMachines(id) {
    let all = null, find = '';
    const fd = machine(id);
    const list = el('div', ''), msg = note('Henter …', 'soft');
    const paint = () => all && ui.draw(list, [find, all], () => {
      const q = find.toLowerCase();
      const shown = all.filter((x) => !q || `${x.name} ${x.platform || ''}`.toLowerCase().includes(q));
      const entry = (x) => row({
        dot: x.online ? 'ok' : 'off',
        title: window.__raa(x.name),
        sub: [PLATFORM[x.platform] || x.platform, x.online ? 'Tændt' : 'Slukket'].filter(Boolean).join(' · '),
        key: `fm ${x.id}`,
        run: () => { me.close(); askAgent({ name: `${x.name} via ${fd.name}` }); },
      });
      return shown.length ? ui.list(...shown.map(entry)) : ui.empty('machines', q ? 'Ingen maskiner passer på det, du har skrevet.' : 'Der er ingen maskiner i FleetDeck endnu.');
    });
    const me = ui.sheet({ title: `Maskiner i ${fd.name}`, body: el('div', '', ui.search('Søg i maskiner', (q) => { find = q; paint(); }), msg, list) });
    api(`/api/machines/${enc(id)}/fleet`).then((data) => {
      all = data.machines || [];
      const on = all.filter((x) => x.online).length;
      msg.textContent = `${on} tændt, ${all.length - on} slukket.`;
      paint();
    }).catch((e) => { msg.textContent = e.message; });
  }

  async function openTerminal(url, body = {}) {
    const data = await api(url, body);
    await window.__openTerminalSession(data.session.id);
  }
  function askAgent(m) {
    const text = window.__t(`På maskinen ${m.name}: `);
    if (window.__mobile) return window.__mobile.newChat({ surface: 'agent', text });
    document.querySelector('.nav-item[data-view="chat"]').click();
    window.__closeChat?.();
    setTimeout(() => {
      const input = $('chat-input');
      input.value = text;
      input.dispatchEvent(new Event('input', { bubbles: true }));
      input.focus();
    }, 120);
  }

  const trust = (m) => ask({
    title: `Godkend ${m.name} igen?`, yes: 'Godkend',
    text: 'Maskinen giver sig til kende på en ny måde. Det sker, når den er blevet installeret forfra. Har du ikke selv gjort det, kan det være en anden maskine, der svarer på adressen.',
    submit: async () => { await api(`/api/machines/${enc(m.id)}/trust`, {}); again(); },
  });

  function rename(m) {
    const name = field('Navn', { value: m.name, maxLength: 60, autocapitalize: 'sentences' });
    const text = field('Note', { value: m.note || '', maxLength: 200, autocapitalize: 'sentences' }, 'Dine agenter kan læse den, f.eks. hvad maskinen bruges til.');
    form({ title: 'Navn og note', fields: [name.box, text.box], submit: async () => {
      if (!name.value.trim()) { name.focus(); throw new Error('Skriv et navn.'); }
      await api(`/api/machines/${enc(m.id)}`, { name: name.value.trim(), note: text.value.trim() }, 'PATCH');
      again();
    } });
    if (!ui.phone.matches) name.select();
  }

  function remove(m) {
    const revoke = check('Fjern også hubbens adgang på maskinen');
    ask({
      title: `Fjern ${m.name}?`, yes: 'Fjern', danger: true,
      text: 'Dine agenter kan ikke bruge den herfra længere. Der bliver ikke slettet noget på selve maskinen.',
      more: m.kind === 'ssh' ? [revoke.box] : m.kind === 'unraid' ? [note('Nøglen slettes i hubben. Du kan også slette den i Unraid under API Keys.', 'soft')] : m.kind === 'fleetdeck' ? [note('Nøglen slettes i hubben. Du kan også tilbagekalde den i FleetDeck under Indstillinger, Adgang for programmer.', 'soft')] : [],
      submit: async () => {
        await api(`/api/machines/${enc(m.id)}?revoke=${revoke.checked}`, null, 'DELETE');
        delete S.vms[m.id];
        again();
      },
    });
  }

  async function added(f, m) {
    again();
    if (!f.open) return toast(`${m.name} er klar`);
    f.setTitle(`${m.name} er klar`);
    f.done(note('Alle dine agenter kan nu bruge den.'),
      m.kind === 'unraid' ? note('Tryk på den i listen for at se og styre dens containere.', 'soft') : '',
      m.kind === 'fleetdeck' ? note('Tryk på den i listen for at se maskinerne i FleetDeck, eller bed en agent arbejde på dem.', 'soft') : '',
      m.docker ? note('Den har Docker, så du kan også lave testmaskiner på den.', 'soft') : '');
  }

  // Tre trin: slags, adresse, adgang. old er en maskine, hubben har mistet adgangen til. Den bliver opdateret, ikke lagt ind to gange.
  function addMachine(old) {
    let kind = old?.kind === 'unraid' ? 'unraid' : old?.kind === 'fleetdeck' ? 'fleetdeck' : 'ssh', step = old ? 3 : 1;
    const [, u, h] = old?.ssh?.match(/^(.*)@([^@]*)$/) || [];
    const name = field('Hvad skal den hedde?', { value: old?.name || '', placeholder: 'F.eks. Stue-pc', maxLength: 60, autocapitalize: 'sentences' });
    const host = field('Adressen på dit netværk', { value: h || '', placeholder: 'F.eks. 192.168.1.50', inputMode: 'url' });
    const url = field('Adressen på din Unraid', { value: old?.url || '', placeholder: 'F.eks. 192.168.1.50 eller https://unraid.eksempel.dk', inputMode: 'url', readOnly: !!old?.url });
    const fdUrl = field('Adressen på din FleetDeck', { value: old?.url || '', placeholder: 'F.eks. 192.168.1.20:8585 eller https://fleetdeck.eksempel.dk', inputMode: 'url', readOnly: !!old?.url });
    const user = field('Bruger på maskinen', { value: u || '', placeholder: 'F.eks. root' });
    const pass = field('Adgangskode', { type: 'password', autocomplete: 'new-password' }, 'Bruges én gang til at give hubben sin egen adgang. Koden gemmes ikke.');
    const key = field('API-nøgle', { type: 'password', autocomplete: 'new-password' }, 'Laves i Unraid under Settings, Management Access, API Keys. Den gemmes i hubben og vises ikke igen.');
    const fdKey = field('API-nøgle', { type: 'password', autocomplete: 'new-password' }, 'Laves i FleetDeck under Indstillinger, Adgang for programmer. Den gemmes i hubben og vises ikke igen.');
    const port = field('Port', { value: String(old?.port || 22), inputMode: 'numeric' });
    const text = field('Note', { value: old?.note || '', maxLength: 200, autocapitalize: 'sentences' }, 'Dine agenter kan læse den, f.eks. hvad maskinen bruges til.');
    const extra = el('div', '');
    const folded = fold('Flere valg', port.box, text.box);
    let store = '';
    let trusted = ''; // den adresse, der er spurgt om, så et ja ikke kan gælde en anden maskine
    const target = () => [user, host, port].map((x) => x.value.trim()).join(' ');
    const need = (...wanted) => {
      const missing = wanted.find(([x]) => !x.value.trim());
      if (missing) { missing[0].focus(); throw new Error(missing[1]); }
    };

    async function submitUnraid(f) {
      need([url, 'Skriv adressen på din Unraid.'], [key, 'Skriv API-nøglen.']);
      f.say('Prøver nøglen.', 'work');
      const { machine: m } = await api('/api/machines', { kind: 'unraid', name: name.value.trim(), url: url.value.trim(), api_key: key.value.trim(), note: text.value.trim() });
      await added(f, m);
    }
    async function submitFleetdeck(f) {
      need([fdUrl, 'Skriv adressen på din FleetDeck.'], [fdKey, 'Skriv API-nøglen.']);
      f.say('Prøver nøglen.', 'work');
      const { machine: m } = await api('/api/machines', { kind: 'fleetdeck', name: name.value.trim(), url: fdUrl.value.trim(), api_key: fdKey.value.trim(), note: text.value.trim() });
      await added(f, m);
    }
    async function submitSsh(f) {
      need([host, 'Skriv maskinens adresse.'], [user, 'Skriv brugeren på maskinen.']);
      if (!/^\d{1,5}$/.test(port.value.trim()) || +port.value < 1 || +port.value > 65535) { folded.open = true; port.focus(); throw new Error('Porten skal være et tal mellem 1 og 65535.'); }
      extra.replaceChildren();
      const asked = target();
      f.say('Forbinder og sætter adgangen op. Det kan tage lidt tid.', 'work');
      try {
        const { machine: m } = await api('/api/machines', {
          kind: 'ssh', name: name.value.trim(), host: host.value.trim(), user: user.value.trim(), port: +port.value,
          password: pass.value, store_password: store === asked, trust: trusted === asked, note: text.value.trim(),
        });
        await added(f, m);
      } catch (e) {
        if (!f.open || !e.code) throw e;
        reset();
        f.say(e.message, 'bad');
        if (e.code === 'password_wrong') { pass.focus(); pass.select(); }
        if (e.code === 'key_needed') {
          f.say('');
          extra.replaceChildren(note(e.message), copyRow('Linjen til Linux og Mac', e.command, true),
            copyRow('Linjen til Windows', e.commandWindows, true),
            note('På Windows sættes den ind i PowerShell, mens du er logget ind som den bruger, hubben skal bruge.', 'soft'));
          f.setSubmit('Prøv igen');
        }
        if (e.code === 'host_changed') {
          trusted = asked;
          f.setSubmit('Godkend og tilføj');
        }
        if (e.code === 'password_only') {
          f.say('');
          extra.replaceChildren(note('Maskinen tager kun imod kode. Må hubben gemme koden, så dine agenter kan logge ind?'), note('Den gemmes på hubben og vises ikke for agenterne.', 'soft'));
          store = asked;
          once.classList.add('hidden');
          f.setSubmit('Gem koden og tilføj');
        }
        extra.scrollIntoView({ block: 'nearest' });
      }
    }

    const f = form({
      title: old ? `Giv adgang til ${old.name}` : 'Tilføj maskine',
      submit: async (me) => {
        if (step === 2) {
          need(kind === 'unraid' ? [url, 'Skriv adressen på din Unraid.'] : kind === 'fleetdeck' ? [fdUrl, 'Skriv adressen på din FleetDeck.'] : [host, 'Skriv maskinens adresse.']);
          show(3);
        } else await (kind === 'unraid' ? submitUnraid : kind === 'fleetdeck' ? submitFleetdeck : submitSsh)(me);
        return 'bliv';
      },
    });
    // Ændres felterne, skal der spørges igen, før en kode må gemmes eller en ny maskine godkendes.
    const once = pass.box.querySelector('small');
    const reset = () => { once.classList.remove('hidden'); store = ''; trusted = ''; f.setSubmit(old ? 'Giv adgang' : 'Tilføj'); extra.replaceChildren(); };
    const back = ui.button('Tilbage', () => show(step - 1), { cls: 'full quiet' });
    f.ok.after(back);
    const pick = (k) => () => { kind = k; show(2); };
    function show(n) {
      step = n;
      reset();
      f.say('');
      const local = S.local.available && !S.local.added;
      f.body.replaceChildren(...[
        !old && el('div', 'mach-steps', ...[1, 2, 3].map((i) => el('i', i <= n ? 'on' : '')), el('span', '', `Trin ${n} af 3`)),
        ...(n === 1 ? [
          group('Hvad vil du tilføje?', [
            row({ icon: 'machines', title: 'En computer eller server', sub: 'Du skal bruge adresse, bruger og adgangskode', wrap: true, run: pick('ssh') }),
            row({ icon: 'machines', title: 'En FleetDeck-server', sub: 'Du skal bruge adresse og en nøgle. Giver adgang til alle maskinerne i FleetDeck', wrap: true, run: pick('fleetdeck') }),
            row({ icon: 'box', title: 'En Unraid-server', sub: 'Du skal bruge adresse og en nøgle', wrap: true, run: pick('unraid') }),
            local && row({ icon: 'power', title: 'Serveren her', sub: 'Den, hubben kører på. Kræver ingen kode', wrap: true, run: () => { f.close(); useLocal(); } }),
          ].filter(Boolean)),
          !S.local.available && localHelp(),
        ] : n === 2 ? [kind === 'unraid' ? url.box : kind === 'fleetdeck' ? fdUrl.box : host.box, name.box]
          : kind === 'unraid' ? [!old && note(`Nøglen sendes til ${url.value.trim()}.`, 'soft'), old && url.box, key.box, fold('Flere valg', text.box)]
          : kind === 'fleetdeck' ? [!old && note(`Nøglen sendes til ${fdUrl.value.trim()}.`, 'soft'), old && fdUrl.box, fdKey.box, fold('Flere valg', text.box)]
          : [!old && note(`Koden bruges på ${host.value.trim()}.`, 'soft'), old && host.box, user.box, pass.box, folded, extra]),
      ].filter(Boolean));
      f.ok.hidden = n === 1;
      back.hidden = n === 1 || !!old;
      if (n === 2) f.setSubmit('Næste');
      if (n > 1) (n === 2 ? (kind === 'unraid' ? url : kind === 'fleetdeck' ? fdUrl : host) : kind === 'unraid' ? key : kind === 'fleetdeck' ? fdKey : old ? pass : user).focus();
    }
    f.body.addEventListener('input', () => { if (store || trusted) reset(); });
    // En kode eller nøgle, der er skrevet til én maskine, må ikke følge med til en anden
    host.addEventListener('change', () => { pass.value = ''; });
    url.addEventListener('change', () => { key.value = ''; });
    fdUrl.addEventListener('change', () => { fdKey.value = ''; });
    show(step);
  }

  const useLocal = () => ask({
    title: 'Brug denne server?', yes: 'Brug den', text: 'Dine agenter kan så styre Docker og køre kommandoer på den server, hubben kører på. Du kan også lave testmaskiner på den.',
    submit: async (f) => {
      f.say('Sætter adgangen op.', 'work');
      const { machine: m } = await api('/api/machines', { kind: 'local', name: '' });
      await added(f, m);
      return 'bliv';
    },
  });

  const localHelp = () => fold('Vil du bruge serveren, hubben kører på?',
    note('Den er ikke givet med til hubben endnu. Med Docker Compose: skriv denne linje i filen .env, og start hubben igen.', 'soft'),
    copyRow('Linjen til .env', 'AI_HUB_DOCKER_SOCK=/var/run/docker.sock'),
    note('På Unraid: tilføj en sti på containeren, hvor begge felter er denne.', 'soft'),
    copyRow('Stien på Unraid', '/var/run/docker.sock'));

  const intro = el('div', ''), own = el('div', ''), test = el('div', '');
  const status = note('', 'bad');
  status.setAttribute('role', 'status');
  $('mach-box').append(status, intro, own, test);
  own.append(ui.loading());

  function renderMachines() {
    const none = !S.machines.length;
    ui.draw(intro, [none, S.local], () => none && ui.empty('machines', 'Tilføj en maskine, så kan alle dine agenter arbejde på den.', button('Tilføj maskine', () => addMachine(), { cls: 'lead' }),
      S.local.available && button('Brug serveren her', useLocal)));
    ui.draw(own, S.machines, () => !none && group('Dine maskiner', S.machines.map(machineRow)));
  }

  // --- Testmaskiner ---
  const BUSY = { create: 'Opretter', start: 'Starter', stop: 'Slukker', restart: 'Genstarter', save: 'Gemmer som ren', reset: 'Går tilbage til ren', delete: 'Sletter', move: 'Flytter ind i hubben' };
  const hosts = () => S.machines.filter((m) => m.docker);
  const allVms = () => hosts().flatMap((m) => (S.vms[m.id] || []).map((v) => ({ ...v, mid: m.id })));
  const vmId = (v) => `${v.mid}/${v.name}`;

  function vmState(v) {
    if (v.busy) return ['work', BUSY[v.busy] || (typeof v.busy === 'string' ? v.busy : 'Arbejder')];
    if (v.state === 'creating') return v.error ? ['err', 'Blev ikke oprettet'] : ['work', v.step || 'Opretter'];
    if (v.state === 'running') return v.ready ? ['ok', 'Klar'] : ['work', v.step || 'Starter'];
    if (v.state === 'restarting') return ['work', 'Genstarter'];
    return v.error ? ['err', 'Gik i stå'] : ['off', v.step || 'Slukket'];
  }
  // Hvor langt den er, når det vides
  const vmProgress = (v) => (vmState(v)[0] === 'work' && !v.busy && typeof v.progress === 'number' ? v.progress : null);
  const vmText = (v) => { const p = vmProgress(v); return p === null ? vmState(v)[1] : `${vmState(v)[1]}, ${Math.round(p)} %`; };

  function vmRow(v) {
    const [kind] = vmState(v);
    const r = row({ dot: kind, title: window.__raa(v.title || v.name), sub: vmText(v), bar: kind === 'work' && progressBar(vmProgress(v)), run: () => openVm(vmId(v)), key: `v ${vmId(v)}` });
    r.dataset.vm = vmId(v);
    return r;
  }

  // --- Sluk selv: en fælles tid, og hver testmaskine kan få sin egen ---
  const IDLE = [15, 30, 60, 120, 240, 480];
  function idleText(n) {
    const h = Math.floor(n / 60), m = n % 60;
    return [h && `${h} ${h === 1 ? 'time' : 'timer'}`, m && `${m} min`].filter(Boolean).join(' og ');
  }
  const offText = (n) => (n ? `Slukker efter ${idleText(n)} uden brug` : 'Slukker ikke selv');
  function gotCommon(n) {
    S.common = n;
    for (const list of Object.values(S.vms)) for (const v of list) if (!v.own_idle) v.idle = n;
    ui.setValue('vmidle', n ? idleText(n) : 'Aldrig');
  }
  let saves = 0;
  const loadCommon = async () => {
    const at = saves, { idle } = await api('/api/vm-idle');
    if (at === saves) gotCommon(idle); // et svar fra før et gem er forældet
  };

  // Uden maskine rettes den fælles tid
  async function editIdle(v) {
    await loadCommon();
    const now = v ? v.idle : S.common, same = v && !v.own_idle;
    const when = select('Efter hvor lang tid uden brug?', [
      ...(v ? [['same', `Som de andre (${S.common ? idleText(S.common) : 'aldrig'})`]] : []),
      ...IDLE.map((m) => [m, idleText(m)]), ['own', 'Egen tid'], [0, 'Aldrig']]);
    when.value = same ? 'same' : !now || IDLE.includes(now) ? String(now) : 'own';
    const number = (label, value, max) => field(label, { type: 'number', inputMode: 'numeric', min: 0, max, value: String(value) });
    const hours = number('Timer', Math.floor(now / 60), 24), mins = number('Minutter', now % 60, 59);
    const own = el('div', 'mach-time', hours.box, mins.box);
    const show = () => own.classList.toggle('hidden', when.value !== 'own');
    when.addEventListener('change', show);
    show();
    const chosen = () => {
      if (when.value === 'same') return null;
      if (when.value !== 'own') return +when.value;
      const h = +hours.value, m = +mins.value, all = h * 60 + m;
      if (![h, m].every((x) => Number.isInteger(x) && x >= 0) || all < 5 || all > 1440) throw new Error('Vælg mellem 5 minutter og 24 timer.');
      return all;
    };
    form({
      title: v ? `Hvornår skal ${v.title || v.name} slukke?` : 'Sluk testmaskiner efter',
      fields: [when.box, own,
        !v && note('Gælder alle testmaskiner, også nye. Dem, du har givet deres egen tid, beholder den.', 'soft'),
        note('Den slukker ikke, mens du ser på skærmen, en agent arbejder på den, eller den bruger en USB-enhed. Har kun agenter brugt den, slukker den allerede 10 minutter efter dem. Har ingen rørt skærmen eller terminalen i 4 timer, tæller den ikke med længere.', 'soft')].filter(Boolean),
      submit: async () => {
        const idle = chosen();
        if (!v) {
          await api('/api/vm-idle', { idle }, 'PUT');
          saves++;
          gotCommon(idle);
        } else {
          await api(vmUrl(v), { idle }, 'PATCH');
          const live = (S.vms[v.mid] || []).find((x) => x.name === v.name);
          if (live) Object.assign(live, { idle: idle ?? S.common, own_idle: idle !== null });
        }
        if (S.machines) renderVms();
        run++; // en hentning, der er i gang, kan have den gamle tid
        loop();
      },
    });
  }
  window.__vmIdle = { edit: () => editIdle().catch((e) => toast(e.message, true)), load: loadCommon };

  // --- Den faste Windows og Linux: ét tryk, og hubben vælger server og størrelse ---
  const loadOffer = async () => { S.offer = await api('/api/test-setup'); };
  // `done` kaldes, når den er bestilt. Bruges også af velkomsten.
  const install = (x, done, may = Boolean(S.offer?.needs_ok)) => ask({ // may: det, der står i vinduet, og ikke det, der gælder bagefter
    title: `Installer ${x.name}?`, yes: 'Installer',
    text: `Så kan du og dine agenter prøve ting af i en rigtig ${x.family === 'windows' ? 'Windows' : 'Linux'}. Den fylder ${x.size} og er klar om ${x.time}. Den tænder kun, når den skal bruges, og slukker selv igen.`,
    more: may ? [note('Dine agenter får samtidig lov til at styre Docker og køre kommandoer på den server, hubben kører på.', 'soft')] : [],
    submit: async (f) => {
      f.say('Gør klar …', 'work');
      await api('/api/test-setup', { family: x.family, use_local: may });
      await loadOffer().catch(() => {});
      toast(`${x.name} bliver installeret. Du kan følge med under Maskiner.`);
      done?.();
      again();
    },
  });
  const offers = (vms) => (S.offer?.possible ? S.offer.systems : []).filter((x) => !vms.some((v) => v.family === x.family))
    .map((x) => row({ lead: picture({ icon: x.family === 'windows' ? 'windows-11' : 'linux' }, false, true), title: x.name, sub: `Ikke installeret. Fylder ${x.size}`, value: 'Installer', arrow: false, run: () => install(x), key: `get ${x.family}` }));
  window.__testSetup = { load: async () => { await loadOffer(); return S.offer; }, rows: () => S.offer.systems, install };

  // Under hver testmaskine: tiden, som kan trykkes direkte
  function vmCard(v) {
    if (v.state === 'creating') return vmRow(v);
    const b = ui.button(offText(v.idle), () => editIdle(v), { cls: 'mach-off', icon: 'clock', name: v.title || v.name });
    return el('div', 'mach-vm', vmRow(v), b, moveHint(v));
  }

  // --- Flyt ind i hubben: kun for dem, der stadig ligger for sig selv i Docker. Aldrig uden et tryk ---
  const canMove = (v) => v.state !== 'creating' && !v.busy && v.stay === '' && !(v.state === 'running' && !v.ready);
  const askMove = (v) => {
    const title = v.title || v.name;
    return ask({ title: `Flyt ${title} ind i hubben?`, yes: 'Flyt', submit: () => act(v, 'move'), text: `Så ligger den ikke længere for sig selv i serverens Docker-liste. Alt på maskinen følger med. ${v.state === 'running' ? 'Den bliver genstartet.' : 'Den bliver tændt for at se, om den virker, og slukket igen.'} Det tager et par minutter.` });
  };
  // Vises direkte på kortet og i containerlisten. stay er tom, når den kan flytte, og ellers grunden. Uden stay er der intet at vise.
  function moveHint(v) {
    if (typeof v.stay !== 'string') return null;
    const can = canMove(v);
    if (!v.stay && !can) return null;
    return el('div', 'mach-move', v.error && note(v.error, 'bad'), note(v.stay || 'Den ligger stadig for sig selv i Docker.', 'soft'),
      can && ui.button('Flyt ind i hubben', () => askMove(v), { cls: 'mach-off', icon: 'box', name: v.title || v.name }));
  }

  function openVm(id) {
    const find = () => allVms().find((v) => vmId(v) === id);
    const still = (v) => v && [{ ...v, step: '', progress: 0 }, vmState(v)];
    liveSheet(find().title || find().name, () => still(find()), (me) => {
      const v = find(), title = v.title || v.name, on = v.state === 'running', made = v.state !== 'creating';
      const facts = [v.system_name !== title && v.system_name, v.ram && `${v.ram} GB hukommelse`, v.disk && `${v.disk} GB disk`, hosts().length > 1 && machine(v.mid)?.name, `Kører i ${v.inside ? 'hubben' : 'sin egen container på serveren'}`].filter(Boolean).join(' · ');
      const sure = (o) => () => ask(o);
      return [
        note(`${vmText(v)}${v.error ? `. ${v.error}` : '.'}${!on && v.auto_off && !v.error ? ' Den slukkede selv, fordi den ikke blev brugt.' : ''}`, v.error ? 'bad' : ''),
        group('', [
          (made ? on || !v.busy : !v.error) && row({ icon: 'screen', title: 'Åbn skærm', run: () => { me.close(); openScreen(v); } }),
          made && !v.busy && (on ? v.ready : !v.step) && row({ icon: 'terminal', title: 'Terminal', run: async () => { await openTerminal(`${vmUrl(v)}/terminal`); me.close(); } }),
          !made && v.error && !v.busy && row({ icon: 'refresh', title: 'Prøv igen', arrow: false, run: () => act(v, 'start') }),
          made && !v.busy && (on ? row({ icon: 'power', title: 'Sluk', arrow: false, run: () => act(v, 'stop') }) : row({ icon: 'play', title: 'Start', arrow: false, run: () => act(v, 'start') })),
          made && !v.busy && on && row({ icon: 'refresh', title: 'Genstart', arrow: false, run: () => act(v, 'restart') }),
          made && row({ icon: 'key', title: 'Vis login', run: () => showLogin(v, title) }),
          made && !v.inside && row({ icon: 'box', title: 'USB-stik', run: () => window.__usb.open(vmUrl(v), title, on) }),
        ].filter(Boolean), facts),
        made && group('', [row({ icon: 'clock', title: 'Slukker selv', value: v.idle ? `Efter ${idleText(v.idle)}` : 'Aldrig', run: () => editIdle(v) })],
          v.idle ? `Den tænder, når du eller en agent skal bruge den, og slukker selv, når den ikke har været brugt i ${idleText(v.idle)}.` : 'Den tænder, når du eller en agent skal bruge den. Du skal selv slukke den igen.'),
        canMove(v) && group('', [row({ icon: 'box', title: 'Flyt ind i hubben', arrow: false, run: () => askMove(v) })],
          'Den gamle container fjernes først, når maskinen er set virke inde i hubben. Går det galt, bliver den, hvor den er. Start den ikke selv i Docker imens.'),
        made && v.stay && note(v.stay, 'soft'),
        made && v.inside && note('USB-enheder kan ikke bruges på den. Hubben har med vilje ikke adgang til serverens USB-stik.', 'soft'),
        made && !v.busy && group('Prøv ting af', [
          !(on && !v.ready) && row({ icon: 'save', title: 'Gem som ren', arrow: false, run: sure({ title: `Gem ${title} som ren?`, yes: 'Gem', submit: () => act(v, 'save'), text: `Maskinen, som den er nu, bliver den tilstand, du kan gå tilbage til.${v.saved ? ' Den, du gemte sidst, bliver overskrevet.' : ''} ${on ? 'Maskinen er slukket, mens der gemmes.' : ''}`.trim() }) }),
          v.saved && row({ icon: 'history', title: 'Gå tilbage til ren', arrow: false, run: sure({ title: `Gå tilbage til den rene ${title}?`, yes: 'Gå tilbage', danger: true, submit: () => act(v, 'reset'), text: 'Alt, der er lavet på maskinen, siden den blev gemt som ren, forsvinder.' }) }),
        ].filter(Boolean), v.saved ? '' : 'Gem den, som den er nu. Så kan du altid komme tilbage hertil.'),
        !v.busy && group('', [row({ icon: 'trash', title: 'Slet', danger: true, run: async () => { if (await ask({ title: `Slet ${title}?`, yes: 'Slet', danger: true, submit: () => act(v, 'delete'), text: 'Maskinen og hele dens disk bliver slettet. Det kan ikke fortrydes.' })) me.close(); } })]),
      ];
    });
  }

  function renderVms() {
    if (!S.machines.length && !S.offer?.possible) { ui.draw(test, 'ingen', () => []); return; }
    const vms = allVms(), able = hosts(), reachable = able.some((m) => m.online);
    const errors = able.filter((m) => m.online && S.vmErrors[m.id]).map((m) => `${m.name}: ${S.vmErrors[m.id]}`);
    const waiting = able.some((m) => m.online && !S.vms[m.id] && !S.vmErrors[m.id]);
    ui.draw(test, [S.common, vms.map((v) => [{ ...v, step: '', progress: 0 }, vmState(v)[0]]), able.length, reachable, errors, waiting, S.local, S.offer], () => {
      // Teksten må ikke love, at de slukker, når nogle er sat til aldrig
      const stay = vms.filter((v) => !v.idle).length;
      const off = (vms.length ? stay === vms.length : S.common === 0) ? '. Du skal selv slukke dem igen.'
        : stay || S.common === 0 ? '. På hver maskine står der, om den slukker selv.' : ', og slukker selv igen.';
      const about = `Her kan du og dine agenter prøve ting af i Windows og Linux uden at røre dine rigtige maskiner. De tænder, når de skal bruges${off}`;
      if (!able.length) {
        return [group('Testmaskiner', S.offer?.possible ? offers([]) : [row({ title: 'Kræver en server med Docker', quiet: true })], about), !S.offer?.possible && localHelp()];
      }
      return [group('Testmaskiner', [
        S.common !== undefined && row({ icon: 'clock', title: 'Sluk testmaskiner efter', value: S.common ? idleText(S.common) : 'Aldrig', run: () => editIdle(), key: 'vm idle' }),
        ...vms.map(vmCard),
        ...(reachable && !waiting && !errors.length ? offers(vms) : []),
        reachable && !waiting && row({ icon: 'plus', title: vms.length ? 'Ny testmaskine' : 'Vælg selv system og størrelse', arrow: false, run: newVm, key: 'new vm' }),
        waiting && row({ title: 'Henter testmaskiner …', quiet: true }),
        !reachable && row({ title: 'Serveren kan ikke nås lige nu', quiet: true }),
      ].filter(Boolean), about), ...errors.map((e) => note(e, 'bad'))];
    });
    // Kun teksten og bjælken skifter undervejs, så rækken ikke forsvinder under fingeren
    for (const v of vms) {
      const r = [...test.querySelectorAll('[data-vm]')].find((n) => n.dataset.vm === vmId(v));
      const t = r.querySelector('.u-s'), bar = r.querySelector('.u-bar');
      if (t.textContent !== vmText(v)) t.textContent = vmText(v);
      if (bar) setBar(bar, vmProgress(v));
    }
    S.sheets.forEach((paint) => paint());
  }

  async function act(v, action) {
    await api(`${vmUrl(v)}/action`, { action });
    const live = (S.vms[v.mid] || []).find((x) => x.name === v.name);
    if (live) { live.busy = action; live.error = ''; renderVms(); }
    setTimeout(loop, 1200);
  }

  async function showLogin(v, title) {
    const login = await api(`${vmUrl(v)}/login`);
    ui.sheet({ title: `Login til ${title}`, body: el('div', '', copyRow('Bruger', login.user), copyRow('Adgangskode', login.password)) });
  }

  function newVm() {
    const able = hosts().filter((m) => m.online);
    let info = null;
    let run = 0;
    let edited = false;
    const where = select('Server', able.map((m) => [m.id, m.name]));
    const state = el('div', '');
    const free = note('', 'soft');
    const about = note('', 'soft');
    const systems = el('div', 'mach-systems');
    systems.setAttribute('role', 'radiogroup');
    systems.setAttribute('aria-label', 'System');
    const lang = select('Sprog', []);
    const name = field('Navn', { maxLength: 50, autocapitalize: 'sentences' });
    const number = (label) => field(label, { type: 'number', inputMode: 'numeric', min: 1 });
    const ram = number('Hukommelse (GB)');
    const disk = number('Disk (GB)');
    const cpu = number('Kerner');
    const place = select('Placering', []);
    const desktop = check('Med skrivebord (tager længere tid)');
    const iso = field('Egen Windows-fil (ISO)', { placeholder: '/mnt/isos/windows.iso' }, 'Stien til filen på serveren. Lad feltet stå tomt for at hente Windows fra Microsoft.');
    const chosen = () => info?.systems.find((s) => s.id === systems.querySelector('input:checked')?.value);

    const me = form({ title: 'Ny testmaskine', submitText: 'Opret', submit: async () => {
      const s = chosen();
      if (!s) throw new Error('Vælg et system.');
      for (const [f, label] of [[ram, 'hukommelse'], [disk, 'disk'], [cpu, 'kerner']]) {
        if (!Number.isInteger(+f.value) || +f.value < 1) { folded.open = true; f.focus(); throw new Error(`Skriv et helt tal for ${label}.`); }
      }
      const made = await api(`/api/machines/${enc(where.value)}/vms`, {
        system: s.id, language: lang.value, title: name.value.trim() || s.name, ram: +ram.value, disk: +disk.value, cpu: +cpu.value,
        storage: place.value, desktop: s.family === 'linux' && desktop.checked, iso: s.family === 'windows' ? iso.value.trim() : '',
      });
      (S.vms[where.value] ||= []).push({ name: made.name, title: name.value.trim() || s.name, system_name: s.name, family: s.family, state: 'creating', step: 'Gør klar', progress: null, ram: +ram.value, disk: +disk.value });
      renderVms();
      setTimeout(loop, 1200);
    } });
    const pick = () => {
      const s = chosen();
      if (!s) return;
      if (!edited) name.value = s.name;
      ram.value = Math.max(2, Math.min(s.ram, Math.floor(info.ram_free - info.spare)));
      disk.value = s.disk;
      cpu.value = Math.max(1, Math.min(s.cpu, info.cpu));
      desktop.box.classList.toggle('hidden', s.family !== 'linux');
      iso.box.classList.toggle('hidden', s.family !== 'windows');
    };
    const load = async () => {
      const mine = ++run;
      info = null;
      rest.classList.add('hidden');
      me.ok.hidden = true;
      state.replaceChildren();
      me.say('Ser, hvad serveren kan …', 'work');
      let got;
      try { got = await api(`/api/machines/${enc(where.value)}/host`); } catch (e) {
        if (mine === run) me.say(e.message, 'bad');
        return;
      }
      if (mine !== run) return;
      me.say('');
      if (!got.kvm) {
        state.replaceChildren(note('Serveren kan ikke køre testmaskiner endnu.', 'bad'),
          note('Genstart den, gå ind i BIOS, og slå virtualisering til. Det hedder Intel VT-x eller AMD SVM. Er serveren selv en virtuel maskine, skal det slås til dér, hvor den kører.'));
        return;
      }
      if (!got.disks.length) { state.replaceChildren(note('Der er ikke fundet et drev med plads til testmaskiner på serveren.', 'bad')); return; }
      info = got;
      systems.replaceChildren(...got.systems.map((s, i) => {
        const r = el('input', '');
        Object.assign(r, { type: 'radio', name: 'mach-system', value: s.id, checked: i === 0 });
        r.addEventListener('change', pick);
        return el('label', 'mach-system', r, el('span', '', s.name));
      }));
      lang.replaceChildren(...got.languages.map((l) => new Option(l.name, l.id)));
      place.box.classList.toggle('hidden', got.inside); // inde i hubben er der kun én mappe
      place.replaceChildren(...got.disks.map((x) => new Option(`${x.path} (${x.free_gb} GB ledig)`, x.suggest)));
      state.replaceChildren();
      about.textContent = got.inside ? 'Den kommer til at køre inde i hubben. USB-enheder kan ikke bruges på den. Bruger du din egen Windows-fil, så vælg samme sprog som i filen.'
        : got.could_be_inside ? 'Den får sin egen container på serveren. Testmaskiner kan køre inde i hubben, når den får adgang til /dev/kvm.' : '';
      showFree();
      rest.classList.remove('hidden');
      me.ok.hidden = false;
      pick();
    };
    const folded = fold('Flere valg', el('div', 'mach-three', ram.box, disk.box, cpu.box), place.box, desktop.box, iso.box);
    const rest = el('div', 'u-fields', systems, el('div', 'mach-two', name.box, lang.box), free, folded, about, note('Windows tager længst, fordi hele systemet først skal hentes. Du kan følge med i listen.', 'soft'));
    if (able.length > 1) me.body.append(where.box);
    me.body.append(rest, state);
    const showFree = () => { free.textContent = `Ledigt på serveren: ${Math.floor(info.ram_free)} GB hukommelse, ${info.disks[place.selectedIndex].free_gb} GB disk og ${info.cpu} kerner.`; };
    place.addEventListener('change', showFree);
    where.addEventListener('change', load);
    name.addEventListener('input', () => { edited = !!name.value.trim(); });
    load();
  }

  // --- Skærm ---

  function openScreen(v) {
    const title = v.title || v.name;
    const d = el('dialog', 'mach-screen');
    d.setAttribute('aria-label', `Skærm: ${title}`);
    const stage = el('div', 'mach-stage');
    const text = el('p', 'mach-wait-text');
    text.setAttribute('role', 'status');
    const bar = progressBar(null);
    const start = button('Start', () => act({ ...v }, 'start'), { cls: 'lead' });
    const wait = el('div', 'mach-wait', text, bar, start);
    let rfb = null;
    let connected = false;
    let trying = false;
    let retry;
    // Forbinder skærmen igen af sig selv, får hubben at vide, hvor længe siden den sidst blev rørt.
    let touched = Date.now();
    for (const t of ['pointerdown', 'pointermove', 'wheel', 'keydown', 'input']) d.addEventListener(t, () => { touched = Date.now(); }, { capture: true, passive: true });

    const current = () => (S.vms[v.mid] || []).find((x) => x.name === v.name);
    function update(rest) {
      const live = current();
      wait.classList.toggle('hidden', connected);
      if (!connected) tools.forEach((b) => b.setAttribute('aria-disabled', 'true'));
      else tools.forEach((b) => b.removeAttribute('aria-disabled'));
      if (connected) return;
      const [kind, label] = live ? vmState(live) : ['err', 'Maskinen findes ikke længere'];
      const known = kind === 'work' && !live.busy && typeof live.progress === 'number';
      const say = S.vmErrors[v.mid] || live?.error || (kind === 'ok' ? 'Forbinder til skærmen' : known ? `${label}, ${Math.round(live.progress)} %` : label);
      if (text.textContent !== say) text.textContent = say;
      bar.classList.toggle('hidden', kind !== 'work' && kind !== 'ok');
      setBar(bar, known ? live.progress : null);
      start.classList.toggle('hidden', !live || live.busy || live.state === 'running' || live.state === 'creating');
      if (!rest && live?.state === 'running' && live.busy !== 'delete') connect();
    }

    async function connect() {
      if (rfb || trying || !d.open) return;
      trying = true;
      try {
        const { default: RFB } = await import('/static/vendor/novnc/core/rfb.js');
        if (!d.open) return;
        const ws = `${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws/vm/${enc(v.mid)}/${enc(v.name)}?idle=${Math.max(0, Math.round((Date.now() - touched) / 1000))}`;
        rfb = new RFB(stage, ws, { shared: true });
        rfb.scaleViewport = true;
        rfb.background = 'transparent';
        rfb.addEventListener('connect', () => {
          connected = true;
          update();
          if (![...document.querySelectorAll('dialog[open]')].pop().matches('.u-dlg') && document.activeElement !== keys) rfb.focus();
        });
        rfb.addEventListener('disconnect', () => {
          rfb = null;
          connected = false;
          if (!d.open) return;
          retry = setTimeout(loop, 1500); // en genstart eller en afbrydelse: hent tilstanden, og prøv igen
          const live = current();
          if (live) live.ready = false;
          update(true);
        });
      } catch { text.textContent = 'Skærmen kunne ikke indlæses. Prøv at genindlæse siden.'; } finally { trying = false; }
    }

    // Telefonens tastatur skriver i et skjult felt. Fyldet gør, at slet også kan ses.
    const FILL = '________';
    const keys = el('textarea', 'mach-keys');
    keys.setAttribute('aria-label', 'Skriv på maskinen');
    keys.setAttribute('autocapitalize', 'none');
    Object.assign(keys, { value: FILL, autocomplete: 'off', spellcheck: false, tabIndex: -1 });
    let queue = Promise.resolve();
    keys.addEventListener('input', (e) => {
      if (e.isComposing) return;
      const value = keys.value;
      keys.value = FILL;
      let same = 0;
      while (same < FILL.length && value[same] === FILL[same]) same++;
      const typed = value.slice(same);
      queue = queue.then(async () => {
        for (let i = same; i < FILL.length; i++) rfb?.sendKey(0xff08);
        // Tegn og æøå afhænger af maskinens tastatursprog, så dem skriver hubben.
        if (typed && !/^[a-z0-9 \n]*$/i.test(typed) && current()?.ready) await api(`${vmUrl(v)}/type`, { text: typed });
        else for (const c of typed) rfb?.sendKey(c === '\n' ? 0xff0d : c.codePointAt(0) < 0x100 ? c.codePointAt(0) : 0x01000000 | c.codePointAt(0));
      }).catch((err) => toast(err.message, true));
    });

    function typeText() {
      const area = field('Tekst', { tag: 'textarea', rows: 4 }, 'Skrives dér, hvor markøren står på maskinen.');
      form({ title: 'Skriv tekst på maskinen', submitText: 'Skriv', fields: [area.box], onClose: () => rfb?.focus(), submit: async (u) => {
        if (!area.value) { area.focus(); throw new Error('Skriv noget tekst først.'); }
        u.say('Skriver …', 'work');
        await api(`${vmUrl(v)}/type`, { text: area.value });
      } });
      area.focus();
    }

    const tools = [
      button('Ctrl+Alt+Del', () => { rfb?.sendCtrlAltDel(); rfb?.focus(); }),
      button('Skriv tekst', typeText),
      button('Tastatur', () => keys.focus(), { cls: 'mach-touch' }),
    ];
    const full = button('Fuld skærm', async () => {
      if (document.fullscreenElement) return document.exitFullscreen();
      await box.requestFullscreen();
      navigator.keyboard?.lock?.().catch(() => {}); // så Esc og Windows-tasten går til maskinen
      rfb?.focus();
    });
    if (!document.fullscreenEnabled) full.classList.add('hidden');
    const fullText = () => { full.lastChild.textContent = document.fullscreenElement ? 'Forlad fuld skærm' : 'Fuld skærm'; };
    const box = el('div', 'mach-screen-box',
      el('div', 'mach-screen-bar', el('h2', '', title), el('div', 'mach-screen-tools', ...tools, full), ui.round('Luk skærmen', 'close', () => d.close())),
      el('div', 'mach-stage-wrap', stage, wait), keys);
    d.append(box);

    // Telefonens tastatur må ikke dække skærmen.
    const fit = () => { if (window.visualViewport) d.style.height = `${window.visualViewport.height}px`; };
    window.visualViewport?.addEventListener('resize', fit);
    document.addEventListener('fullscreenchange', fullText);
    // Esc hører til maskinen, når man skriver på den. Ellers lukker den.
    d.addEventListener('cancel', (e) => { if (stage.contains(document.activeElement)) e.preventDefault(); });
    d.addEventListener('close', () => {
      S.screen = null;
      clearTimeout(retry);
      rfb?.disconnect();
      if (document.fullscreenElement) document.exitFullscreen();
      window.visualViewport?.removeEventListener('resize', fit);
      document.removeEventListener('fullscreenchange', fullText);
      d.remove();
    });
    document.body.append(d);
    d.showModal();
    S.screen = { update: () => update(), waiting: () => !connected };
    const live = current();
    if (live && !live.busy && !['running', 'creating', 'restarting'].includes(live.state)) act({ ...live, mid: v.mid }, 'start').catch((e) => toast(e.message, true));
    update();
    loop();
  }

  // --- Containere ---
  // Programmets ikon med en prik for, om det kører. Uden ikon vises en kasse.
  function picture(c, big, plain) {
    const pic = el('span', `cont-pic${big ? ' big' : ''}`), box = () => { const i = ui.icon('box'); i.classList.add('cont-none'); return i; };
    if (c.icon || c.self) {
      const img = el('img', '');
      Object.assign(img, { alt: '', loading: 'lazy', decoding: 'async', className: ['ollama', 'valkey', 'mosquitto'].includes(c.icon) ? 'light' : '', src: !c.icon ? '/static/icon-192.png' : c.icon.startsWith('data:') ? c.icon : `/api/container-icons/${enc(c.icon)}` });
      img.addEventListener('error', () => img.replaceWith(box()), { once: true });
      pic.append(img);
    } else pic.append(box());
    if (!big && !plain) pic.append(el('i', `u-dot ${c.state === 'running' ? 'ok' : 'off'}`));
    return pic;
  }

  // Et valgt billede gøres lille og firkantet, før det sendes.
  async function shrink(file) {
    const url = URL.createObjectURL(file);
    try {
      const img = new Image();
      img.src = url;
      await img.decode().catch(() => { throw new Error('Billedet kunne ikke læses. Prøv et andet.'); });
      const c = document.createElement('canvas'), w = img.naturalWidth || 256, h = img.naturalHeight || 256, k = 256 / Math.max(w, h);
      c.width = c.height = 256;
      c.getContext('2d').drawImage(img, (256 - w * k) / 2, (256 - h * k) / 2, w * k, h * k);
      return c.toDataURL('image/png');
    } finally { URL.revokeObjectURL(url); }
  }

  function editLook(id, c, done) {
    let icon = null; // null: uændret, tom: hubbens eget
    const text = field('Beskrivelse', { value: c.own_text || c.text || '', maxLength: 200, placeholder: 'Hvad bruger du den til?', autocapitalize: 'sentences', spellcheck: true });
    const show = el('div', 'cont-look'), pick = el('input', '');
    Object.assign(pick, { type: 'file', accept: 'image/*', hidden: true });
    const paint = () => show.replaceChildren(picture({ ...c, icon: icon === null ? c.icon : icon }, true), ui.button('Vælg billede', () => pick.click()), (icon || (icon === null && c.own_icon)) ? ui.button('Fjern', () => { icon = ''; paint(); }) : '', pick);
    pick.addEventListener('change', async () => {
      const file = pick.files[0];
      pick.value = '';
      if (!file) return;
      try { icon = await shrink(file); paint(); } catch (err) { toast(err.message, true); }
    });
    paint();
    form({ title: 'Ikon og beskrivelse', fields: [show, text.box, note('Lad feltet være tomt for at bruge hubbens eget forslag.', 'soft')], submit: async () => {
      const said = text.value.trim(), body = {};
      if (said !== (c.own_text || c.text || '')) body.text = said;
      if (icon !== null) body.icon = icon;
      if (Object.keys(body).length) await api(`/api/machines/${enc(id)}/containers/${enc(c.name)}/look`, body, 'PUT');
      await done();
    } });
  }

  function openContainers(id) {
    let all = null, find = '';
    const moving = new Set();
    // Testmaskinerne hentes allerede af siden bagved, så listen følger bare med
    const vmOf = (c) => { const v = (S.vms[id] || []).find((x) => x.name === c.name); return v && { ...v, mid: id }; };
    const list = el('div', ''), msg = note('Henter …', 'soft');
    const load = async () => {
      all = (await api(`/api/machines/${enc(id)}/containers`)).containers || [];
      const on = all.filter((c) => c.state === 'running').length;
      msg.textContent = `${on} kører, ${all.length - on} er stoppet.`;
      paint();
    };
    const paint = () => all && ui.draw(list, [find, all, all.map((c) => { const v = vmOf(c); return v && [v.stay, v.busy, v.error, v.state, v.ready]; })], () => {
      const shown = all.filter((c) => !find || `${c.name} ${c.image} ${c.text || ''}`.toLowerCase().includes(find));
      const entry = (c) => {
        const r = row({ lead: picture(c), title: window.__raa(c.name), sub: c.text ? `${c.state === 'running' ? '' : 'Stoppet · '}${c.text}` : c.status, wrap: true, key: `c ${c.name}`, run: () => openContainer(id, c, load) });
        const v = vmOf(c);
        const extra = v && (v.busy === 'move' ? el('div', 'mach-move', note(BUSY.move, 'soft')) : moveHint(v));
        return extra ? el('div', 'mach-vm cont-vm', r, extra) : r;
      };
      return shown.length ? ui.list(...shown.map(entry)) : ui.empty('box', find ? 'Ingen containere passer på det, du har skrevet.' : 'Der er ingen containere på maskinen.');
    });
    // Når en flytning er slut, er den gamle container væk, så listen hentes igen
    const follow = () => {
      for (const c of all || []) {
        if (vmOf(c)?.busy === 'move') moving.add(c.name);
        else if (moving.delete(c.name)) load().catch(() => {});
      }
      paint();
    };
    S.sheets.add(follow);
    ui.sheet({ title: `Containere på ${machine(id).name}`, body: el('div', '', ui.search('Søg i containere', (q) => { find = q; paint(); }), msg, list), onClose: () => S.sheets.delete(follow) });
    load().catch((e) => { msg.textContent = e.message; });
  }

  function openContainer(id, c, reload) {
    const base = `/api/machines/${enc(id)}/containers/${enc(c.name)}`, on = c.state === 'running';
    const run = async (action) => { await api(`${base}/action`, { action }); me.close(); await reload(); };
    const sure = (action, yes, text) => () => ask({ title: `${yes} ${c.name}?`, text, yes, submit: async (f) => { f.say('Øjeblik …', 'work'); await run(action); } });
    const me = ui.sheet({ title: window.__raa(c.name), body: el('div', '', el('div', 'cont-top', picture(c, true), el('div', '', c.text && note(c.text), note(`${c.status} · ${c.image}`, 'soft'))), group('', [
      row({ icon: 'log', title: 'Se, hvad den har skrevet', run: async () => ui.showLog(c.name, (await api(`${base}/logs?tail=300`)).logs) }),
      on && machine(id)?.kind !== 'unraid' && row({ icon: 'terminal', title: 'Terminal', run: async () => { await openTerminal(`/api/machines/${enc(id)}/terminal`, { container: c.name }); me.close(); } }),
      row({ icon: 'look', title: 'Ikon og beskrivelse', run: () => { me.close(); editLook(id, c, reload); } }),
      !c.self && on && row({ icon: 'refresh', title: 'Genstart', arrow: false, run: sure('restart', 'Genstart', 'Den er væk et øjeblik, mens den starter igen.') }),
      !c.self && on && row({ icon: 'stop', title: 'Stop', arrow: false, run: sure('stop', 'Stop', 'Den kører ikke, før du starter den igen.') }),
      !c.self && !on && row({ icon: 'play', title: 'Start', arrow: false, run: () => run('start') }),
    ].filter(Boolean))) });
  }

  // --- Opdatering, kun mens siden kan ses ---

  let timer;
  let run = 0;
  const visible = () => page.classList.contains('active') && !document.hidden;

  async function loop() {
    clearTimeout(timer);
    if (!visible()) return;
    const mine = ++run;
    try {
      if (!S.machines || Date.now() - S.fetched > 30000) {
        const data = await api('/api/machines');
        if (mine !== run) return;
        S.fetched = Date.now();
        S.machines = data.machines || [];
        S.local = data.local || {};
      }
      status.textContent = '';
      ui.setValue('machines', String(S.machines.length || 'Ingen'));
      await Promise.all([loadCommon(), S.offer && Date.now() - S.fetched > 5000 ? null : loadOffer()]).catch(() => {});
      if (mine !== run) return;
      renderMachines();
      renderVms();
      await Promise.all(hosts().filter((m) => m.online).map(async (m) => {
        try {
          const { vms } = await api(`/api/machines/${enc(m.id)}/vms`);
          if (mine !== run) return;
          S.vms[m.id] = vms || [];
          delete S.vmErrors[m.id];
        } catch (e) { S.vmErrors[m.id] = e.message; }
        if (mine === run) renderVms();
      }));
    } catch (e) {
      status.textContent = e.message;
      if (!S.machines) own.replaceChildren();
    }
    if (mine !== run) return;
    S.screen?.update();
    const pending = S.screen?.waiting() || allVms().some((v) => vmState(v)[0] === 'work');
    clearTimeout(timer);
    timer = setTimeout(loop, pending ? 4000 : 15000);
  }

  document.addEventListener('visibilitychange', loop);
  ui.head('machines', () => ({ actions: [ui.round('Tilføj maskine', 'plus', () => addMachine())] }));
  ui.onView('machines', loop);
})();
