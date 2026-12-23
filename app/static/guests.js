// Gæsteadgang: lån en andens hub, eller lån din egen ud i nogle timer.
(() => {
  const ui = window.__ui;
  if (!ui) return;
  const { el, api, row, group, note, button } = ui;
  const HOURS = [[1, '1 time'], [4, '4 timer'], [8, '8 timer'], [24, '24 timer'], [72, '3 dage']];
  const LEVELS = [['own', 'Kun egne samtaler (almindelig chat)'], ['help', 'Hjælp mig (kan se og styre det hele i chatten)']];
  const keep = (k, v) => { try { if (v === undefined) return localStorage.getItem(k) || ''; localStorage.setItem(k, v); } catch {} return ''; };
  const left = (until) => {
    const m = Math.max(0, Math.round((until - Date.now() / 1000) / 60));
    return m < 60 ? `${m} min` : m < 1440 ? `${Math.floor(m / 60)} t ${m % 60} min` : `${Math.floor(m / 1440)} d ${Math.floor((m % 1440) / 60)} t`;
  };

  // --- Hos en anden ---
  function asGuest(guest) {
    let now = { ...guest, status: 'active' };
    const home = keep('aihub_gaest_fra');
    document.body.classList.add('is-guest', `guest-${guest.level}`);
    const text = el('span', 'g-text');
    const more = button('Forlæng', () => extend(), { cls: 'g-btn' });
    const bar = el('div', 'g-bar', text, more, button(home ? 'Forlad' : 'Slut', () => leave(), { cls: 'g-btn' }));
    document.body.append(bar);
    const paint = () => {
      text.textContent = `Gæst på ${location.hostname} · ${left(now.expires)} tilbage${now.extend ? ' · venter på svar' : ''}`;
      more.disabled = Boolean(now.extend);
    };
    const over = () => {
      if (document.querySelector('.g-over')) return;
      const back = el('button', 'u-btn lead full', el('span', '', home ? 'Tilbage til min hub' : 'Bed om adgang igen'));
      back.type = 'button';
      back.onclick = () => location.assign(home || '/gaest');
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
      if (!(await ui.ask({ title: 'Forlad hubben', text: 'Din adgang slutter med det samme.', yes: 'Forlad' }))) return;
      await api('/api/gaest/leave', {});
      location.assign(home || '/gaest');
    }
    paint();
    check();
    setInterval(check, 10000);
    addEventListener('visibilitychange', () => { if (!document.hidden) check(); });
  }

  // --- Ejeren ---
  function asOwner() {
    let data = { open: false, guests: [] };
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
      chip.hidden = !(ask || active().length) || Boolean(sheet?.open);
      chip.classList.toggle('asks', Boolean(ask));
      chip.textContent = ask ? `${ask.name} ${ask.extend ? 'vil have mere tid' : 'vil låne din hub'}`
        : `Gæst: ${active().map((g) => `${g.name} · ${left(g.expires)}`).join(', ')}`;
      entry?.querySelector('.u-v')?.replaceChildren(ask ? 'Venter på svar' : active().length ? `${active().length} inde` : data.open ? 'Åben' : 'Lukket');
      // Tegn kun om, når noget har ændret sig, ellers nulstilles valgene mens man sidder med dem.
      const now = JSON.stringify([data.open, data.guests.map((g) => [g.id, g.status, g.extend, g.expires, g.log.length])]);
      if (sheet?.open && now !== drawn) paint();
    }
    const act = (path, body) => async () => { await api(path, body || {}); await load(); };

    function asking(g) {
      const hours = ui.select('Hvor længe?', HOURS, 1);
      const level = ui.select('Hvad må gæsten?', LEVELS, 'own');
      const warn = note('', 'soft');
      const tell = () => { warn.textContent = level.value === 'help' ? 'Gæsten kan se alle dine samtaler og få dine agenter til at køre kommandoer og læse filer på serveren. Vælg kun det til en, du stoler helt på.' : 'Gæsten kan ikke se dine samtaler, filer eller indstillinger. Forbruget går fra dine abonnementer.'; };
      level.addEventListener('change', tell);
      tell();
      return group(`${g.name} vil låne din hub`, [el('div', 'g-ask',
        note(`Kode ${g.code}. Spørg gæsten, om de ser den samme.`), hours.box, level.box, warn,
        el('div', 'g-two', button('Afvis', act(`/api/guests/${g.id}/deny`), { cls: 'danger' }),
          button('Giv adgang', async () => { await api(`/api/guests/${g.id}/approve`, { hours: Number(hours.value), level: level.value }); await load(); }, { cls: 'lead' })))]);
    }

    function paint() {
      drawn = JSON.stringify([data.open, data.guests.map((g) => [g.id, g.status, g.extend, g.expires, g.log.length])]);
      const address = ui.field('Den andens adresse', { value: keep('aihub_gaest_til'), placeholder: 'fx hub.eksempel.dk', inputMode: 'url' });
      const visit = () => {
        let to = address.value.trim().replace(/\/+$/, '');
        if (!to) return ui.toast('Skriv adressen først', true);
        if (!/^https?:\/\//i.test(to)) to = `https://${to}`;
        let url;
        try { url = new URL('/gaest', to); } catch { return ui.toast('Adressen kan ikke læses', true); }
        keep('aihub_gaest_til', address.value.trim());
        url.search = new URLSearchParams({ fra: location.origin }).toString();
        location.assign(url.href);
      };
      const past = data.guests.filter((g) => g.status === 'ended' || g.status === 'denied').slice(0, 5);
      const log = (g) => () => ui.sheet({ title: g.name, body: el('div', 'u-fields', ...(g.log.length ? [...g.log].reverse().map(([at, text]) => note(`${ui.clock(at * 1000)} · ${text}`, 'soft')) : [note('Intet endnu', 'soft')])) });
      sheet.body.replaceChildren(el('div', 'u-fields',
        ...data.guests.filter((g) => g.status === 'pending').map(asking),
        ...active().map((g) => group(`${g.name} er gæst`, [
          row({ title: `${left(g.expires)} tilbage`, sub: g.level === 'help' ? 'Hjælp mig' : 'Kun egne samtaler' }),
          g.extend && el('div', 'g-ask', note(`Vil have ${g.extend === 1 ? '1 time' : `${g.extend} timer`} mere`), el('div', 'g-two',
            button('Nej', act(`/api/guests/${g.id}/extend`, { hours: 0 }), { cls: 'danger' }),
            button('Ja, forlæng', act(`/api/guests/${g.id}/extend`, { hours: g.extend }), { cls: 'lead' }))),
          row({ icon: 'file', title: 'Hvad er der sket?', run: log(g) }),
          row({ title: 'Smid ud', danger: true, run: act(`/api/guests/${g.id}/end`) }),
        ].filter(Boolean))),
        group('Lån din hub ud', [row({ title: 'Tag imod forespørgsler', on: data.open, onToggle: act('/api/guests/settings', { open: !data.open }) })],
          data.open ? `Den anden skal skrive din hubs adresse ind og bede om adgang. Du siger ja eller nej hver gang.` : 'Lukket: ingen kan bede om adgang.'),
        group('Besøg en anden hub', [el('div', 'g-ask', address.box, button('Forbind', visit, { cls: 'lead full' }))], 'Du kommer over på den andens side og beder om lov. Knappen øverst fører dig tilbage.'),
        ...(past.length ? [group('Tidligere gæster', past.map((g) => row({ title: g.name, value: g.status === 'denied' ? 'Afvist' : 'Slut', run: log(g) })))] : []),
      ));
    }

    async function open() {
      sheet = ui.sheet({ title: 'Gæsteadgang', onClose: () => { sheet = null; load(); } });
      chip.hidden = true;
      paint();
      await load();
    }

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
    else asOwner();
  };
  addEventListener('aihub-login', (e) => start(e.detail));
  start(window.__me);
})();
