// Gæsteadgang: lån en andens hub, eller lån din egen ud i nogle timer.
(() => {
  const ui = window.__ui;
  if (!ui) return;
  const { el, api, row, group, note, button } = ui;
  const HOURS = [[1, '1 time'], [4, '4 timer'], [8, '8 timer'], [24, '24 timer'], [72, '3 dage'], [-1, 'Permanent']];
  const forever = (until) => until >= 4102444800;
  const LEVELS = [['own', 'Kun egne samtaler (almindelig chat)'], ['one', 'Kun én af mine samtaler (almindelig chat)'], ['room', 'Hjælp mig, i et lukket rum'], ['help', 'Hjælp mig, med fuld adgang']];
  const LIMITS = [[0, 'Så mange, gæsten vil'], [5, '5'], [10, '10'], [25, '25'], [50, '50'], [100, '100']];
  const may = (g) => (g.level === 'help' ? 'Hjælp mig, med fuld adgang' : g.room ? `Hjælp mig, i et lukket rum: ${g.room}` : g.chat ? 'Kun én samtale' : 'Kun egne samtaler');
  const spent = (g) => (g.max ? `${Math.max(0, g.max - (g.used || 0))} af ${g.max} beskeder tilbage` : '');
  const ROOM = 'Gæsten vælger Claude og kan få den til at arbejde med filer og kommandoer i en kopi af ét projekt. Dine egne filer, samtaler, logins og resten af dit netværk er lukket. Du ser selv ændringerne og henter dem ind, du vil have. Alt stopper og slettes, når adgangen slutter.';
  const ROOM_MORE = 'Skjulte filer og filer med nøgler kommer ikke med i kopien, men kig selv efter, om der står adgangskoder andre steder i projektet. Rummet har intet net, så gæsten kan ikke hente pakker. Gæstens agent kan se, hvilke kommandoer der kører på serveren imens, så skriv ikke adgangskoder direkte i en kommando. Forbruget går fra dine abonnementer.';
  const FULL = 'Gæsten kan se alle dine samtaler og få dine agenter til at køre kommandoer og læse alt på serveren, også dine logins. Noget, der er sat i gang, kan blive ved, efter adgangen er slut. Vælg det kun til en, du ville give nøglen til serveren.';
  const keep = (k, v) => { try { if (v === undefined) return localStorage.getItem(k) || ''; localStorage.setItem(k, v); } catch {} return ''; };
  const left = (until) => {
    if (forever(until)) return 'permanent';
    const m = Math.max(0, Math.round((until - Date.now() / 1000) / 60));
    return m < 60 ? `${m} min` : m < 1440 ? `${Math.floor(m / 60)} t ${m % 60} min` : `${Math.floor(m / 1440)} d ${Math.floor((m % 1440) / 60)} t`;
  };

  // --- Skifteren øverst: min egen hub <-> den, jeg besøger ---
  // Hubbene huskes i denne browser. Kun adresser, man selv har forbundet til, kan komme på listen.
  const hubs = () => { try { return JSON.parse(keep('aihub_hubs')) || {}; } catch { return {}; } };
  const saveHubs = (all) => keep('aihub_hubs', JSON.stringify(all));
  const usable = (h) => h.until > Date.now() / 1000 || (!h.until && Date.now() / 1000 - h.asked < 3600);

  // Kommer man hjem fra den anden hub, står der i adressen, hvor længe adgangen gælder (-1: den er slut).
  (() => {
    const back = new URLSearchParams(location.hash.slice(1));
    const from = back.get('gaest');
    if (!from) return;
    const all = hubs();
    const until = Number(back.get('til'));
    if (all[from]) {
      if (until < 0) delete all[from]; else all[from].until = until;
      saveHubs(all);
    }
    history.replaceState(history.state, '', location.pathname + location.search);
  })();

  function switcher(parts, more) {
    document.querySelector('.g-bar')?.remove();
    const bar = el('nav', 'g-bar', el('div', 'g-seg', ...parts.map(({ text, on, run }) => {
      const b = el('button', on ? 'on' : '', el('span', '', text));
      b.type = 'button';
      if (on) b.setAttribute('aria-current', 'page');
      if (run) b.onclick = run;
      return b;
    })), more);
    bar.setAttribute('aria-label', 'Skift hub');
    document.body.append(bar);
    document.body.classList.add('has-switch');
  }

  // Hjemme: vises, så længe der er en anden hub at skifte til.
  function ownSwitcher() {
    const list = Object.entries(hubs()).filter(([, h]) => usable(h));
    if (!list.length) { document.querySelector('.g-bar')?.remove(); document.body.classList.remove('has-switch'); return; }
    switcher([{ text: 'Min hub', on: true }, ...list.map(([origin, h]) => ({
      text: h.until && !forever(h.until) ? `${h.name} · ${left(h.until)}` : h.name,
      run: () => location.assign(`${origin}/gaest?${new URLSearchParams({ fra: location.origin, som: h.name, retur: '1' })}`),
    }))]);
  }

  // Kan den anden hub nås herfra, og tager den imod? Svarer med en forklaring, hvis ikke.
  async function reach(origin) {
    // En https-side må ikke spørge en http-adresse, så der går vi bare derover.
    if (location.protocol === 'https:' && origin.startsWith('http:')) return '';
    const ask = (path, more) => fetch(origin + path, { cache: 'no-store', credentials: 'omit', signal: AbortSignal.timeout(8000), ...more });
    try {
      const res = await ask('/api/gaest/ping');
      const d = await res.json();
      if (d.hub) return d.open ? '' : 'Hubben svarer, men tager ikke imod gæster. Den anden skal slå "Tag imod forespørgsler" til under Indstillinger → Gæsteadgang.';
    } catch {}
    try { await ask('/api/health', { mode: 'no-cors' }); } catch {
      const tail = origin.endsWith('.ts.net') ? ' Det er en Tailscale-adresse: den anden skal dele selve hubben med dig i Tailscale (ikke kun serveren), og Tailscale skal være slået til på din enhed.' : '';
      return `Kan ikke få forbindelse til ${new URL(origin).hostname} fra denne enhed.${tail}`;
    }
    // Der svarer noget, men det kender ikke spørgsmålet: en ældre udgave.
    return 'Hubben svarer, men er ikke opdateret. Den anden skal trykke opdater, og så prøver du igen.';
  }

  // --- Hos en anden ---
  function asGuest(guest) {
    let now = { ...guest, status: 'active' };
    const home = keep('aihub_gaest_fra');
    const name = keep('aihub_gaest_som') || 'Gæst her';
    let drawn = '';
    document.body.classList.add('is-guest', `guest-${guest.level}`);
    if (guest.chat) document.body.classList.add('guest-one');
    const goHome = (until) => location.assign(home ? `${home}/#${new URLSearchParams({ gaest: location.origin, til: String(until) })}` : '/gaest');
    const paint = () => {
      const text = forever(now.expires) ? name : `${name} · ${left(now.expires)}${now.extend ? ' · venter' : ''}`;
      if (text === drawn) return;
      drawn = text;
      const dots = ui.round('Forlæng eller forlad', 'more', () => menu());
      dots.classList.add('g-more');
      switcher([...(home ? [{ text: 'Min hub', run: () => goHome(now.expires) }] : []), { text, on: true, run: () => menu() }], dots);
    };
    const over = () => {
      if (document.querySelector('.g-over')) return;
      const back = el('button', 'u-btn lead full', el('span', '', home ? 'Tilbage til min hub' : 'Bed om adgang igen'));
      back.type = 'button';
      back.onclick = () => goHome(-1);
      document.body.append(el('div', 'g-over', el('div', 'g-card', el('h2', '', 'Gæsteadgangen er slut'), back)));
    };
    async function check() {
      try {
        const s = await api('/api/gaest/status');
        if (s.status !== 'active') return over();
        if (s.level !== now.level) return location.reload();
        if (now.extend && !s.extend) ui.toast(s.expires > now.expires ? 'Din adgang er forlænget' : 'Der blev sagt nej til forlængelsen', s.expires <= now.expires);
        now = s;
        paint();
      } catch { if (now.expires < Date.now() / 1000) over(); }
    }
    function extend() {
      const hours = ui.select('Hvor meget længere?', HOURS, 1);
      ui.form({ title: 'Søg om forlængelse', fields: [hours.box], submitText: 'Send', submit: async () => { await api('/api/gaest/extend', { hours: Number(hours.value) }); await check(); } });
    }
    async function leave() {
      if (!(await ui.ask({ title: 'Forlad hubben', text: 'Din adgang slutter med det samme. Vil du bare hjem et øjeblik, så tryk "Min hub" øverst.', yes: 'Forlad helt', danger: true }))) return;
      await api('/api/gaest/leave', {});
      goHome(-1);
    }
    function menu() {
      const sheet = ui.sheet({ title: name, body: el('div', 'u-fields',
        group('', [row({ title: forever(now.expires) ? 'Permanent adgang' : `${left(now.expires)} tilbage`, sub: [location.hostname, now.level === 'help' ? 'Hjælp' : now.room ? `Claude kan arbejde i en kopi af ${now.room}` : may(now), spent(now)].filter(Boolean).join(' · '), wrap: true })]),
        forever(now.expires) ? null : now.extend ? note('Du har søgt om forlængelse og venter på svar.', 'soft') : button('Søg om forlængelse', () => { sheet.close(); extend(); }, { cls: 'lead full' }),
        button('Forlad helt', () => { sheet.close(); leave(); }, { cls: 'danger full' })) });
    }
    // Gæster med kun egne samtaler har kun almindelig chat, så siden skal også se sådan ud.
    if (guest.level === 'own') setTimeout(() => document.querySelector('#chat-surface button[data-surface="chat"]')?.click(), 800);
    // Lukket ind i én samtale: den åbnes med det samme, for der er ikke andre at vælge.
    if (guest.chat) setTimeout(() => window.__openChat?.(guest.chat)?.catch?.(() => {}), 1000);
    paint();
    check();
    window.__every(check, 10000, { awake: true });
    addEventListener('visibilitychange', () => { if (!document.hidden) check(); });
  }

  // --- Ejeren ---
  function asOwner() {
    let data = { open: false, guests: [], saved: [] };
    let sheet = null;
    let drawn = '';
    const chip = el('button', 'g-chip');
    chip.type = 'button';
    chip.hidden = true;
    chip.onclick = () => open();
    document.body.append(chip);
    let entry = null;

    const waiting = () => data.guests.filter((g) => g.status === 'pending' || (g.status === 'active' && g.extend));
    const active = () => data.guests.filter((g) => g.status === 'active');

    async function load() {
      try { data = await api('/api/guests'); } catch { return; }
      const ask = waiting()[0];
      const timed = active().filter((g) => !forever(g.expires)); // en permanent gæst skal ikke fylde på skærmen hele tiden
      chip.hidden = !(ask || timed.length) || Boolean(sheet?.open);
      chip.classList.toggle('asks', Boolean(ask));
      chip.textContent = ask ? `${ask.name} ${ask.extend ? 'vil have mere tid' : 'vil låne din hub'}`
        : `Gæst: ${timed.map((g) => `${window.__raa(g.name)} · ${left(g.expires)}`).join(', ')}`;
      entry?.querySelector('.u-v')?.replaceChildren(ask ? 'Venter på svar' : active().length ? `${active().length} inde` : data.open ? 'Åben' : 'Lukket');
      // Tegn kun om, når noget har ændret sig, ellers nulstilles valgene mens man sidder med dem.
      const now = JSON.stringify([data.open, data.saved, data.guests.map((g) => [g.id, g.status, g.extend, g.expires, g.log.length, g.max, g.level, g.room, g.left])]);
      if (sheet?.open && now !== drawn) paint();
    }
    // Projekterne hentes først, når der er brug for dem.
    function projects() {
      const pick = ui.select('Hvilket projekt må gæsten arbejde i?', [['', 'Vælg et projekt']]);
      pick.why = '';
      pick.load = async () => {
        pick.load = () => {};
        try {
          const got = await api('/api/guests/room');
          pick.why = got.why;
          for (const p of got.projects) pick.add(new Option(`${p.name} (${p.group})`, p.path));
        } catch (err) { pick.why = err.message; }
      };
      return pick;
    }
    function intoRoom(g) {
      const pick = projects();
      pick.load();
      ui.form({ title: 'Flyt til et lukket rum', fields: [note(ROOM, 'soft'), pick.box, note(ROOM_MORE, 'soft'), note('Det, gæsten har i gang nu, bliver stoppet.', 'soft')], submitText: 'Flyt gæsten', submit: async () => {
        if (!pick.value) throw new Error(pick.why || 'Vælg et projekt først');
        await api(`/api/guests/${g.id}/room`, { project: pick.value });
        await load();
      } });
    }
    const changes = (g) => () => { sheet?.close(); window.__changes?.open({ room: g.id }); };
    const act = (path, body) => async () => { await api(path, body || {}); await load(); };

    function asking(g) {
      const hours = ui.select('Hvor længe?', HOURS, 1);
      const level = ui.select('Hvad må gæsten?', LEVELS, 'own');
      const always = note('Permanent: gæsten kan komme ind når som helst, indtil du smider vedkommende ud.', 'soft');
      const hint = () => { always.hidden = hours.value !== '-1'; };
      hours.box.addEventListener('change', hint);
      hint();
      const chat = ui.select('Hvilken samtale?', (window.__chatState?.chats || []).slice(0, 60).map((c) => [c.id, c.title || 'Uden navn']));
      const most = ui.select('Hvor mange beskeder?', LIMITS, 0);
      const warn = note('', 'soft'), extra = note(ROOM_MORE, 'soft'), project = projects();
      const tell = async () => {
        const inside = level.value === 'room';
        chat.box.hidden = level.value !== 'one';
        project.box.hidden = extra.hidden = !inside;
        warn.classList.toggle('bad', level.value === 'help');
        warn.classList.toggle('soft', level.value !== 'help');
        warn.textContent = level.value === 'one' ? 'Gæsten kan læse alt i samtalen og skrive i den, men agenten kan ikke røre filer eller systemer for gæsten. Samtalen kan ikke længere styre din computer eller browser.' : level.value === 'help' ? FULL : inside ? ROOM : 'Gæsten kan ikke se dine samtaler, filer eller indstillinger. Forbruget går fra dine abonnementer.';
        if (!inside) return;
        await project.load();
        if (project.why && level.value === 'room') { warn.textContent = `${project.why}. Vælg en anden adgang.`; project.box.hidden = extra.hidden = true; }
      };
      level.addEventListener('change', tell);
      tell();
      return group(`${g.name} vil låne din hub`, [el('div', 'g-ask',
        note(`Kode ${g.code}. Spørg gæsten, om de ser den samme.`), hours.box, always, level.box, chat.box, project.box, warn, extra, most.box,
        el('div', 'g-two', button('Afvis', act(`/api/guests/${g.id}/deny`), { cls: 'danger' }),
          button('Giv adgang', async () => { if (level.value === 'room' && !project.value) throw new Error(project.why || 'Vælg det projekt, gæsten må arbejde i'); await api(`/api/guests/${g.id}/approve`, { hours: Number(hours.value), level: level.value, max: Number(most.value), ...(level.value === 'one' && { chat: chat.value }), ...(level.value === 'room' && { project: project.value }) }); await load(); }, { cls: 'lead' })))]);
    }

    function limit(g) {
      const most = ui.select('Hvor mange beskeder må gæsten sende fra nu af?', LIMITS, g.max || 0);
      ui.form({ title: window.__raa(g.name), fields: [most.box], submitText: 'Gem', submit: async () => { await api(`/api/guests/${g.id}/limit`, { max: Number(most.value) }); await load(); } });
    }

    function paint() {
      drawn = JSON.stringify([data.open, data.saved, data.guests.map((g) => [g.id, g.status, g.extend, g.expires, g.log.length, g.max, g.level, g.room, g.left])]);
      const address = ui.field('Den andens adresse', { value: keep('aihub_gaest_til'), placeholder: 'fx hub.eksempel.dk', inputMode: 'url' });
      const label = ui.field('Kald den', { value: keep('aihub_gaest_navn'), placeholder: 'fx Bror', maxLength: 16, autocapitalize: 'words' });
      const said = note('', 'bad');
      said.setAttribute('role', 'status');
      const save = async (url, name, remove) => { data.saved = (await api('/api/guests/saved', { url, name, remove })).saved; };
      const visit = async () => {
        const stop = (text) => { said.textContent = text; };
        stop('');
        let to = address.value.trim().replace(/\/+$/, '');
        if (!to) return stop('Skriv adressen først.');
        if (!/^https?:\/\//i.test(to)) to = `https://${to}`;
        let url;
        try { url = new URL('/gaest', to); } catch { return stop('Adressen kan ikke læses. Tjek stavningen.'); }
        keep('aihub_gaest_til', address.value.trim());
        if (url.origin === location.origin) return stop('Det er adressen på din egen hub.');
        const problem = await reach(url.origin);
        if (problem) return stop(problem);
        const name = label.value.trim().slice(0, 16) || 'Anden hub';
        keep('aihub_gaest_navn', label.value.trim());
        await save(url.origin, name);
        saveHubs({ ...hubs(), [url.origin]: { name, until: 0, asked: Math.floor(Date.now() / 1000) } });
        url.search = new URLSearchParams({ fra: location.origin, som: name }).toString();
        location.assign(url.href);
      };
      const past = data.guests.filter((g) => g.status === 'ended' || g.status === 'denied').slice(0, 5);
      const log = (g) => () => ui.sheet({ title: window.__raa(g.name), body: el('div', 'u-fields', ...(g.log.length ? [...g.log].reverse().map(([at, text]) => note(`${ui.clock(at * 1000)} · ${text}`, 'soft')) : [note('Intet endnu', 'soft')])) });
      sheet.body.replaceChildren(el('div', 'u-fields',
        ...data.guests.filter((g) => g.status === 'pending').map(asking),
        ...active().map((g) => group(`${g.name} er gæst`, [
          row({ title: forever(g.expires) ? 'Permanent adgang' : `${left(g.expires)} tilbage`, sub: may(g) + (g.chat ? `: ${g.chat_title || 'slettet'}` : '') }),
          row({ title: 'Beskeder', value: spent(g) || 'Ingen grænse', arrow: true, run: () => limit(g) }),
          g.level === 'help' && row({ title: 'Flyt til et lukket rum', sub: 'Gæsten har fuld adgang og beholder den, til du ændrer det. Der er nu en mere sikker mulighed.', wrap: true, arrow: true, run: () => intoRoom(g) }),
          g.room && row({ icon: 'file', title: 'Gæstens ændringer', arrow: true, run: changes(g) }),
          g.extend && el('div', 'g-ask', note(g.extend === -1 ? 'Vil have permanent adgang' : `Vil have ${g.extend === 1 ? '1 time' : `${g.extend} timer`} mere`), el('div', 'g-two',
            button('Nej', act(`/api/guests/${g.id}/extend`, { hours: 0 }), { cls: 'danger' }),
            button('Ja, forlæng', act(`/api/guests/${g.id}/extend`, { hours: g.extend }), { cls: 'lead' }))),
          row({ icon: 'file', title: 'Hvad er der sket?', run: log(g) }),
          row({ title: 'Smid ud', sub: g.room ? 'Rummet slettes. Ændringerne gemmes i 30 dage' : '', danger: true, run: act(`/api/guests/${g.id}/end`) }),
        ].filter(Boolean))),
        group('Lån din hub ud', [row({ title: 'Tag imod forespørgsler', on: data.open, onToggle: act('/api/guests/settings', { open: !data.open }) })],
          data.open ? `Den anden skal skrive din hubs adresse ind og bede om adgang. Du siger ja eller nej hver gang.` : 'Lukket: ingen kan bede om adgang.'),
        ...((data.saved || []).length ? [group('Gemte forbindelser', data.saved.flatMap((c) => [
          row({ title: window.__raa(c.name), sub: new URL(c.url).host, arrow: true, run: () => { address.value = c.url; label.value = c.name; return visit(); } }),
          row({ title: `Fjern ${c.name}`, quiet: true, run: async () => { await save(c.url, c.name, true); paint(); } }),
        ]))] : []),
        group('Besøg en anden hub', [el('div', 'g-ask', address.box, label.box, button('Forbind', visit, { cls: 'lead full' }), said)], 'Du kommer over på den andens side og beder om lov. Øverst kan du skifte frem og tilbage mellem jeres hubbe.'),
        ...(past.length ? [group('Tidligere gæster', past.flatMap((g) => [row({ title: window.__raa(g.name), value: g.status === 'denied' ? 'Afvist' : 'Slut', run: log(g) }), g.left && row({ icon: 'file', title: `Ændringer fra ${window.__raa(g.name)}`, arrow: true, run: changes(g) })].filter(Boolean)))] : []),
      ));
    }

    async function open() {
      sheet = ui.sheet({ title: 'Gæsteadgang', onClose: () => { sheet = null; load(); } });
      chip.hidden = true;
      paint();
      await load();
    }

    window.__gaest = open; // genvejen i menuen
    // Rækken i Indstillinger, lige efter "Adgang udefra".
    const place = () => {
      if (entry?.isConnected) return;
      const after = [...document.querySelectorAll('#settings-box .u-row')].find((r) => r.textContent.includes('Adgang udefra'));
      if (!after) return;
      entry = row({ icon: 'accounts', title: 'Gæsteadgang', value: ' ', arrow: true, run: open });
      after.after(entry);
      load();
    };
    new MutationObserver(place).observe(document.getElementById('app-shell'), { childList: true, subtree: true });
    place();
    load();
    window.__every(() => { if (!document.hidden) load(); }, 8000);
  }

  let started = false;
  const start = (me) => {
    if (started || !me) return;
    started = true;
    if (me.guest) asGuest(me.guest);
    else { ownSwitcher(); window.__every(ownSwitcher, 30000); asOwner(); }
  };
  addEventListener('aihub-login', (e) => start(e.detail));
  start(window.__me);
})();
