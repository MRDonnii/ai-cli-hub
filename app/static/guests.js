// Gæsteadgang: lån en andens hub, eller lån din egen ud i nogle timer.
(() => {
  const ui = window.__ui;
  if (!ui) return;
  const { el, api, row, group, note, button } = ui;
  const HOURS = [[1, '1 time'], [4, '4 timer'], [8, '8 timer'], [24, '24 timer'], [72, '3 dage'], [-1, 'Permanent']];
  const forever = (until) => until >= 4102444800;
  const LEVELS = [['own', 'Kun egne samtaler (almindelig chat)'], ['one', 'Kun én af mine samtaler (almindelig chat)'], ['help', 'Hjælp mig (kan se og styre det hele i chatten)']];
  const LIMITS = [[0, 'Så mange, gæsten vil'], [5, '5'], [10, '10'], [25, '25'], [50, '50'], [100, '100']];
  const may = (g) => (g.level === 'help' ? 'Hjælp mig' : g.chat ? 'Kun én samtale' : 'Kun egne samtaler');
  const spent = (g) => (g.max ? `${Math.max(0, g.max - (g.used || 0))} af ${g.max} beskeder tilbage` : '');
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
        group('', [row({ title: forever(now.expires) ? 'Permanent adgang' : `${left(now.expires)} tilbage`, sub: [location.hostname, now.level === 'help' ? 'Hjælp' : may(now), spent(now)].filter(Boolean).join(' · '), wrap: true })]),
        forever(now.expires) ? null : now.extend ? note('Du har søgt om forlængelse og venter på svar.', 'soft') : button('Søg om forlængelse', () => { sheet.close(); extend(); }, { cls: 'lead full' }),
        button('Forlad helt', () => { sheet.close(); leave(); }, { cls: 'danger full' })) });
    }
    // Gæster med kun egne samtaler har kun almindelig chat, så siden skal også se sådan ud.
    if (guest.level === 'own') setTimeout(() => document.querySelector('#chat-surface button[data-surface="chat"]')?.click(), 800);
    // Lukket ind i én samtale: den åbnes med det samme, for der er ikke andre at vælge.
    if (guest.chat) setTimeout(() => window.__openChat?.(guest.chat)?.catch?.(() => {}), 1000);
    paint();
    check();
    setInterval(check, 10000);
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
        : `Gæst: ${timed.map((g) => `${g.name} · ${left(g.expires)}`).join(', ')}`;
      entry?.querySelector('.u-v')?.replaceChildren(ask ? 'Venter på svar' : active().length ? `${active().length} inde` : data.open ? 'Åben' : 'Lukket');
      // Tegn kun om, når noget har ændret sig, ellers nulstilles valgene mens man sidder med dem.
      const now = JSON.stringify([data.open, data.saved, data.guests.map((g) => [g.id, g.status, g.extend, g.expires, g.log.length, g.max])]);
      if (sheet?.open && now !== drawn) paint();
    }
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
      const warn = note('', 'soft');
      const tell = () => { chat.box.hidden = level.value !== 'one'; warn.textContent = level.value === 'one' ? 'Gæsten kan læse alt i samtalen og skrive i den, men agenten kan ikke røre filer eller systemer for gæsten. Samtalen kan ikke længere styre din computer eller browser.' : level.value === 'help' ? 'Gæsten kan se alle dine samtaler og få dine agenter til at køre kommandoer og læse filer på serveren. Vælg kun det til en, du stoler helt på.' : 'Gæsten kan ikke se dine samtaler, filer eller indstillinger. Forbruget går fra dine abonnementer.'; };
      level.addEventListener('change', tell);
      tell();
      return group(`${g.name} vil låne din hub`, [el('div', 'g-ask',
        note(`Kode ${g.code}. Spørg gæsten, om de ser den samme.`), hours.box, always, level.box, chat.box, most.box, warn,
        el('div', 'g-two', button('Afvis', act(`/api/guests/${g.id}/deny`), { cls: 'danger' }),
          button('Giv adgang', async () => { await api(`/api/guests/${g.id}/approve`, { hours: Number(hours.value), level: level.value, max: Number(most.value), ...(level.value === 'one' && { chat: chat.value }) }); await load(); }, { cls: 'lead' })))]);
    }

    function limit(g) {
      const most = ui.select('Hvor mange beskeder må gæsten sende fra nu af?', LIMITS, g.max || 0);
      ui.form({ title: g.name, fields: [most.box], submitText: 'Gem', submit: async () => { await api(`/api/guests/${g.id}/limit`, { max: Number(most.value) }); await load(); } });
    }

    function paint() {
      drawn = JSON.stringify([data.open, data.saved, data.guests.map((g) => [g.id, g.status, g.extend, g.expires, g.log.length, g.max])]);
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
      const log = (g) => () => ui.sheet({ title: g.name, body: el('div', 'u-fields', ...(g.log.length ? [...g.log].reverse().map(([at, text]) => note(`${ui.clock(at * 1000)} · ${text}`, 'soft')) : [note('Intet endnu', 'soft')])) });
      sheet.body.replaceChildren(el('div', 'u-fields',
        ...data.guests.filter((g) => g.status === 'pending').map(asking),
        ...active().map((g) => group(`${g.name} er gæst`, [
          row({ title: forever(g.expires) ? 'Permanent adgang' : `${left(g.expires)} tilbage`, sub: may(g) + (g.chat ? `: ${g.chat_title || 'slettet'}` : '') }),
          row({ title: 'Beskeder', value: spent(g) || 'Ingen grænse', arrow: true, run: () => limit(g) }),
          g.extend && el('div', 'g-ask', note(g.extend === -1 ? 'Vil have permanent adgang' : `Vil have ${g.extend === 1 ? '1 time' : `${g.extend} timer`} mere`), el('div', 'g-two',
            button('Nej', act(`/api/guests/${g.id}/extend`, { hours: 0 }), { cls: 'danger' }),
            button('Ja, forlæng', act(`/api/guests/${g.id}/extend`, { hours: g.extend }), { cls: 'lead' }))),
          row({ icon: 'file', title: 'Hvad er der sket?', run: log(g) }),
          row({ title: 'Smid ud', danger: true, run: act(`/api/guests/${g.id}/end`) }),
        ].filter(Boolean))),
        group('Lån din hub ud', [row({ title: 'Tag imod forespørgsler', on: data.open, onToggle: act('/api/guests/settings', { open: !data.open }) })],
          data.open ? `Den anden skal skrive din hubs adresse ind og bede om adgang. Du siger ja eller nej hver gang.` : 'Lukket: ingen kan bede om adgang.'),
        ...((data.saved || []).length ? [group('Gemte forbindelser', data.saved.flatMap((c) => [
          row({ title: c.name, sub: new URL(c.url).host, arrow: true, run: () => { address.value = c.url; label.value = c.name; return visit(); } }),
          row({ title: `Fjern ${c.name}`, quiet: true, run: async () => { await save(c.url, c.name, true); paint(); } }),
        ]))] : []),
        group('Besøg en anden hub', [el('div', 'g-ask', address.box, label.box, button('Forbind', visit, { cls: 'lead full' }), said)], 'Du kommer over på den andens side og beder om lov. Øverst kan du skifte frem og tilbage mellem jeres hubbe.'),
        ...(past.length ? [group('Tidligere gæster', past.map((g) => row({ title: g.name, value: g.status === 'denied' ? 'Afvist' : 'Slut', run: log(g) })))] : []),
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
    setInterval(() => { if (!document.hidden) load(); }, 8000);
  }

  let started = false;
  const start = (me) => {
    if (started || !me) return;
    started = true;
    if (me.guest) asGuest(me.guest);
    else { ownSwitcher(); setInterval(ownSwitcher, 30000); asOwner(); }
  };
  addEventListener('aihub-login', (e) => start(e.detail));
  start(window.__me);
})();
