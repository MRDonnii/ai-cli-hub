// Indstillinger: rækkerne og undersiderne Konti, Udseende, Beskeder, Stemme, Remote Control, Dit login, Opdateringer og Om.
(() => {
  const ui = window.__ui;
  const { $, api, el, row, group, note, phone } = ui;
  const later = (run, ms) => setTimeout(() => run().catch(() => {}), ms);

  // --- Rækkerne ---
  const ROWS = [
    ['Konti og kvote', [['usage', 'Forbrug', 'meter'], ['accounts', 'Konti', 'key'], ['models', 'Egne modeller', 'chip']]],
    ['Appen', [['look', 'Udseende', 'look'], ['push', 'Beskeder', 'bell'], ['appsync', 'Samtaler i Claude-appen', 'chat'], ['advisor', 'Rådgiver', 'share'], ['voice', 'Stemme', 'mic']]],
    ['Maskiner og adgang', [['machines', 'Maskiner', 'machines'], ['vmidle', 'Sluk testmaskiner efter', 'clock', () => window.__vmIdle.edit()], ['control', 'Styr din computer', 'screen', () => window.__styring.open()], ['browser', 'Browser', 'screen'], ['remote', 'Remote Control', 'remote'], ['access', 'Adgang udefra', 'globe']]],
    ['Hubben', [['updates', 'Opdateringer', 'updates'], ['backup', 'Sikkerhedskopi', 'save'], ['memory', 'Hukommelse', 'chip'], ['reserve', 'Reserve', 'machines'], ['about', 'Om', 'info']]],
  ];
  const rows = {};
  const avatar = el('span', 'u-avatar');
  const who = el('span', 'u-t');
  const me = row({ title: '', sub: 'Brugernavn og adgangskode', run: () => ui.open('login') });
  me.prepend(avatar);
  me.querySelector('.u-t').replaceWith(who);
  me.classList.add('u-me');
  rows.login = me;
  const user = $('current-user');
  const paintUser = () => { who.textContent = user.textContent.trim(); avatar.textContent = (who.textContent[0] || '?').toUpperCase(); };
  new MutationObserver(paintUser).observe(user, { childList: true, characterData: true, subtree: true });
  paintUser();
  const box = $('settings-box');
  box.append(el('h1', 'u-rail-h', 'Indstillinger'), group('', [me]),
    ...ROWS.map(([name, items]) => group(name, items.map(([id, title, icon, run]) => (rows[id] = row({ icon, title, value: ' ', run: run || (() => ui.open(id)) }))))),
    group('', [row({ icon: 'exit', title: 'Log ud', quiet: true, run: () => $('logout-btn').click() })]));
  // Står øverst, til der er valgt en egen kode
  const remind = group('', [row({ dot: 'warn', title: 'Vælg din egen adgangskode', sub: 'Hubben bruger stadig den kode, den blev sat op med', wrap: true, run: () => ui.open('login') })]);
  window.addEventListener('aihub-login', (e) => { if (e.detail?.first_password) box.querySelector('.u-group').before(remind); else remind.remove(); });
  window.addEventListener('aihub-password', () => remind.remove());
  function paintValue(name) {
    const v = rows[name]?.querySelector('.u-v');
    if (!v) return;
    const [text = '', tone = ''] = ui.values[name] || [];
    v.textContent = text;
    v.className = `u-v ${tone}`;
  }
  window.addEventListener('aihub-value', (e) => paintValue(e.detail));
  window.addEventListener('aihub-view', (e) => {
    for (const [id, r] of Object.entries(rows)) r.classList.toggle('on', id === e.detail);
    if (e.detail === 'settings' || (rows[e.detail] && !phone.matches)) values();
  });
  let asked = 0;
  function values() {
    ui.setValue('look', { auto: 'Automatisk', light: 'Lys', dark: 'Mørk' }[window.aihubTema?.get()] || '');
    let push = '';
    try { push = localStorage.getItem('aihub_push'); } catch {}
    ui.setValue('push', push === '1' ? 'Til' : 'Fra');
    if (Date.now() - asked < 10000) return;
    asked = Date.now();
    api('/api/app-sync').then((d) => ui.setValue('appsync', d.claude ? 'Til' : 'Fra')).catch(() => {});
    api('/api/ollama/status').then((d) => ui.setValue('models', d.connected ? `${d.models.length} ${d.models.length === 1 ? 'model' : 'modeller'}` : 'Ingen')).catch(() => {});
    api('/api/tailscale/status').then((d) => ui.setValue('access', d.state === 'Running' ? 'Forbundet' : 'Fra')).catch(() => {});
    api('/api/machines').then((d) => ui.setValue('machines', String(d.machines?.length || 'Ingen'))).catch(() => {});
    window.__vmIdle.load().catch(() => {});
    loadMemory().catch(() => {});
    loadReserve().catch(() => {});
    loadRemote().catch(() => {});
  }
  window.addEventListener('aihub-tema', () => ui.setValue('look', { auto: 'Automatisk', light: 'Lys', dark: 'Mørk' }[window.aihubTema?.get()] || ''));
  ui.onView('appsync', () => window.__loadAppSync?.());
  $('app-sync').addEventListener('change', (e) => ui.setValue('appsync', e.target.checked ? 'Til' : 'Fra'));

  // Udseende og beskeder bygges af theme.js, shell.js og extras.js, som lægger dem i Indstillinger. Her flyttes de ind på hver sin side.
  document.addEventListener('DOMContentLoaded', () => {
    for (const p of document.querySelectorAll('#view-settings > .panel')) {
      const push = p.classList.contains('push-panel');
      $(push ? 'push-box' : 'look-box').append(p);
      p.classList.add('u-panel');
      if (push) p.addEventListener('click', () => { for (const ms of [50, 1500]) setTimeout(values, ms); });
    }
  });

  // --- Konti ---
  const accBox = $('accounts-box');
  ui.head('accounts', () => ({ actions: [ui.round('Tilføj konto', 'plus', () => addAccount())] }));
  async function loadAccounts() {
    const { accounts = [] } = await api('/api/accounts');
    const mine = accounts.filter((a) => a.listed), other = accounts.filter((a) => a.id === 'gh');
    const active = mine.filter((a) => a.logged_in && !a.paused).length;
    const pausedCnt = mine.filter((a) => a.paused).length;
    ui.setValue('accounts', pausedCnt ? `${active} aktive · ${pausedCnt} pauset` : `${active} logget ind`);
    const line = (a) => row({
      dot: a.paused ? 'off' : a.logged_in ? 'ok' : 'off',
      title: ui.shortAgent(a.name).replace(' CLI (gh)', ''),
      sub: a.paused ? (a.who ? `${a.who} · skjult i hubben` : 'Skjult i hubben') : a.who,
      value: a.paused ? 'Pauset' : a.id === 'ollama' ? 'Forbundet' : a.logged_in ? 'Logget ind' : 'Log ind',
      run: () => openAccount(a),
    });
    ui.draw(accBox, accounts, () => [
      group('', [...mine.map(line), row({ icon: 'plus', title: 'Tilføj konto', arrow: false, key: 'add', run: addAccount })],
        mine.length ? 'Hubben bruger dem i samtaler, opgaver og terminaler. Tryk på en konto for at pause den, give den et navn eller fjerne den.' : 'Der er ingen konti endnu. Tilføj en, så kan hubben svare dig.'),
      group('Andet', other.map(line)),
      group('Driller et login?', [row({ icon: 'link', title: 'Siden kom ikke frem efter login', sub: 'Indsæt adressen her, så klarer hubben resten', run: finishLogin })]),
    ]);
  }
  async function changed() {
    await loadAccounts();
    await window.__loadCatalog?.().catch(() => {});
    window.dispatchEvent(new CustomEvent('aihub-accounts')); // tilføjet eller fjernet
  }
  // Pladsen kommer først på listen, når der er logget ind på den.
  window.__addAccount = async (family, named) => window.__loginAccount((await api('/api/accounts', { provider: family })).id, named);
  const PROVIDERS = [['claude', 'Claude', '#d97757', 'Din konto fra claude.ai'], ['codex', 'ChatGPT', '#10a37f', 'Din konto fra chatgpt.com'],
    ['agy', 'Gemini', '#6a9bcc', 'Din Google-konto'], ['grok', 'Grok', '#f59e0b', 'Din xAI / X-konto eller API-nøgle'], ['ollama', 'Ollama', '#a19e94', 'Modeller på din egen maskine']];
  function addAccount() {
    const sheet = ui.sheet({
      title: 'Tilføj konto', body: el('div', '', note('Hvad vil du tilføje? Du kan have lige så mange konti, du vil, også flere hos den samme.'),
        ui.list(...PROVIDERS.map(([id, title, color, sub]) => row({ color, title, sub, run: async () => { sheet.close(); await (id === 'ollama' ? addOllama() : window.__addAccount(id, true)); } })))),
    });
  }
  // Ollama har intet login. Man skriver adressen eller vælger en, hubben selv har fundet.
  function addOllama() {
    const address = ui.field('Adressen', { placeholder: '192.168.1.10:11434', inputMode: 'url' });
    const nearby = el('div', ''), before = el('div', '');
    const connect = async (url) => { await api('/api/ollama/connect', { url }); await changed(); f.close(); nameAccount({ id: 'ollama', own_name: '' }, true); };
    const f = ui.form({
      title: 'Forbind til Ollama', submitText: 'Forbind', fields: [before, nearby, address.box],
      submit: async (me) => {
        if (!address.value.trim()) { address.focus(); throw new Error('Skriv adressen på maskinen med Ollama.'); }
        me.say('Forbinder …', 'work');
        await connect(address.value.trim());
        return 'bliv'; // er allerede lukket, og navnet står fremme
      },
    });
    api('/api/ollama/status').then((st) => {
      if (st.connected) before.replaceChildren(note(`Hubben bruger allerede Ollama på ${bare(st.url)}. Der kan kun være én ad gangen, så en ny adresse erstatter den.`, 'soft'));
      if (st.found?.length) nearby.replaceChildren(group('Fundet hos dig', st.found.map((url) => row({ icon: 'chip', title: bare(url), value: 'Forbind', arrow: false, run: async () => { f.say('Forbinder …', 'work'); try { await connect(url); } catch (err) { f.say(err.message, 'bad'); } } }))));
    }).catch(() => {});
  }
  const bare = (url) => url.replace(/^https?:\/\//, '');
  function removeAccount(a) {
    const name = ui.shortAgent(a.name);
    ui.ask({
      title: `Fjern ${name}?`, yes: 'Fjern helt', danger: true,
      text: a.id === 'ollama' ? 'Hubben glemmer adressen, og modellerne forsvinder fra menuerne. Selve Ollama og modellerne på maskinen bliver, og dine gamle samtaler kan stadig læses.'
        : `Loginnet bliver slettet fra hubben, og kontoen forsvinder alle steder. Vil du bruge den igen, skal du tilføje den forfra og logge ind.${/^(claude-primary|codex-1|agy|grok)$/.test(a.id) ? ' Terminalen på serveren bruger det samme login og bliver også logget ud.' : ''} Dine gamle samtaler kan stadig læses.`,
      submit: async () => { await api(`/api/accounts/${a.id}`, null, 'DELETE'); await changed(); ui.toast(`${name} er fjernet.`); },
    });
  }
  // Loginnet kører i en terminal på hubben, men man ser kun det, man skal bruge: siden, der skal åbnes, og feltet til koden.
  const AGENT = { claude: ['Claude', 'Siden viser en kode til sidst. Kopiér den, og indsæt den her.'],
    codex: ['ChatGPT', 'Til sidst kommer en side, der ikke kan vises. Det er, som det skal være. Kopiér hele adressen på den, og indsæt den her.'],
    agy: ['Gemini', 'Siden viser en kode til sidst. Kopiér den, og indsæt den her.'],
    grok: ['Grok', 'Log ind på siden, der åbner. Hubben fortsætter automatisk, når du er færdig.'] };
  // `named`: kontoen er ny og skal have et navn, når der er logget ind.
  window.__loginAccount = async (id, named) => {
    const [name, hint] = AGENT[id.split('-')[0]] || [];
    if (!name) return window.__openTerminalSession((await api(`/api/accounts/${id}/login`, {})).session.id);
    const body = el('div', '');
    let sid = '', timer, shown = '', tries = 0, sent = 0, since = 0, quiet = 0;
    const at = () => `/api/accounts/${id}/login/${sid}`;
    const sheet = ui.sheet({ title: `Log ind på ${name}`, body, onClose: () => clearTimeout(timer) });
    const show = (what, ...kids) => { if (shown !== what) { shown = what; body.replaceChildren(...kids); } };
    const wait = (text) => show(text, el('p', 'u-msg', el('i', 'u-spin'), el('span', '', text)), terminal());
    const terminal = () => ui.button('Vis det i en terminal', async () => { sheet.close(); await window.__openTerminalSession(sid); }, { cls: 'quiet' });
    const failed = (text) => { clearTimeout(timer); show(text, note(text), ui.button('Prøv igen', () => begin(true).catch((err) => failed(err.message)), { cls: 'lead full' }), terminal()); };

    async function begin(restart = false) {
      wait('Et øjeblik …');
      tries = 0;
      since = quiet = Date.now();
      sid = (await api(`/api/accounts/${id}/login`, { restart })).session.id;
      await look();
    }
    async function look() {
      clearTimeout(timer);
      if (!sheet.open) return;
      let now;
      try { now = await api(at()); tries = 0; } catch (err) { if (++tries > 4) return failed(err.message); }
      if (!sheet.open) return;
      if (now?.ready) return done();
      if (now?.ended || (shown === 'Kontrollerer …' && Date.now() - sent > 40000)) return failed(shown === 'kode' || shown === 'Kontrollerer …' ? 'Det lykkedes ikke. Koden er måske udløbet, eller der mangler et stykke af den.' : 'Loginnet gik i stå. Prøv igen, eller se i terminalen, hvad der skete.');
      // Uden en side at åbne ventes der ikke for evigt. Hentning af programmet får længere tid.
      if (now?.installing) quiet = Date.now();
      if (!now?.link && (shown === 'Et øjeblik …' || now?.installing || shown.startsWith('Henter')) && (Date.now() - quiet > 60000 || Date.now() - since > 600000)) return failed('Loginnet gik i stå. Prøv igen, eller se i terminalen, hvad der skete.');
      if (now?.installing) wait(`Henter programmet til ${name}. Det sker kun første gang og kan tage et par minutter.`);
      else if (now?.link && shown !== 'Kontrollerer …') steps(now.link);
      timer = setTimeout(look, document.hidden ? 4000 : 1200);
    }
    function steps(link) {
      if (shown === 'kode') { body.querySelector('a.u-btn').href = link; return; }
      const open = el('a', 'u-btn lead full', el('span', '', `Åbn ${name}`), ui.icon('out'));
      Object.assign(open, { href: link, target: '_blank', rel: 'noopener' });
      if (id.startsWith('grok')) {
        const keyField = ui.field('Eller xAI API-nøgle', { name: 'apikey', placeholder: 'xai-…', type: 'password' });
        const said = el('p', 'u-msg bad'), saveBtn = el('button', 'u-btn full', 'Brug API-nøgle');
        said.setAttribute('role', 'alert');
        saveBtn.type = 'submit';
        const form = el('form', 'u-form', keyField.box, said, saveBtn);
        form.noValidate = true;
        form.addEventListener('submit', async (e) => {
          e.preventDefault();
          const val = keyField.value.trim();
          if (!val) { said.textContent = 'Indsæt din xAI API-nøgle først.'; keyField.focus(); return; }
          saveBtn.disabled = true;
          try {
            await api(`/api/accounts/${id}/api-key`, { api_key: val });
            clearTimeout(timer);
            await done();
          } catch (err) { said.textContent = err.message; } finally { saveBtn.disabled = false; }
        });
        show('kode',
          el('ol', 'u-steps',
            el('li', '', note('Log ind med din xAI- eller X-konto.'), open),
            el('li', '', note(hint), el('p', 'u-msg', el('i', 'u-spin'), el('span', '', 'Venter på login …'))),
          ),
          note('Har du en API-nøgle fra console.x.ai, kan du bruge den i stedet:', 'soft'),
          form,
          terminal());
        return;
      }
      const code = ui.field(id.startsWith('codex') ? 'Adressen' : 'Koden', { name: 'kode', enterKeyHint: 'go' });
      const said = el('p', 'u-msg bad'), send = el('button', 'u-btn full', 'Fortsæt');
      said.setAttribute('role', 'alert');
      send.type = 'submit';
      const form = el('form', 'u-form', code.box, said, send);
      form.noValidate = true;
      form.addEventListener('submit', async (e) => {
        e.preventDefault();
        const text = code.value.trim();
        if (!text) { said.textContent = 'Indsæt det, du har kopieret, først.'; code.focus(); return; }
        send.disabled = true;
        try {
          if (/^https?:\/\/(localhost|127\.0\.0\.1)[:/]/.test(text)) await api('/api/auth/oauth-callback', { url: text });
          else await api(at(), { code: text });
          sent = Date.now();
          wait('Kontrollerer …');
          later(look, 800);
        } catch (err) { said.textContent = err.message; } finally { send.disabled = false; }
      });
      show('kode', el('ol', 'u-steps', el('li', '', note('Log ind med din egen konto.'), open), el('li', '', note(hint), form)), terminal());
    }
    async function done() {
      sheet.close();
      setTimeout(() => api(`/api/sessions/${sid}`, null, 'DELETE').catch(() => {}), 3000); // programmet får lov at gøre sig færdigt
      await window.__loadCatalog?.().catch(() => {});
      window.dispatchEvent(new CustomEvent('aihub-account', { detail: id }));
      if (named) nameAccount({ id, own_name: '' }, true);
      else if (!$('welcome')) ui.toast(`${name} er klar.`); // i velkomsten får rækken et flueben
      window.__loadCatalog?.(true).catch(() => {}); // listen med modeller tager lidt længere tid
    }
    await begin().catch((err) => failed(err.message));
  };
  window.addEventListener('aihub-account', () => loadAccounts().catch(() => {}));
  async function togglePauseAccount(a) {
    const name = ui.shortAgent(a.name), next = !a.paused;
    await api(`/api/accounts/${a.id}/pause`, { paused: next }, 'PUT');
    await changed();
    ui.toast(next ? `${name} er sat på pause.` : `${name} er aktiv igen.`);
  }
  function openAccount(a) {
    if (!a.logged_in && a.id === 'gh') return window.__loginAccount(a.id);
    let sheet;
    const pauseRow = ui.row({
      icon: a.paused ? 'play' : 'pause',
      title: a.paused ? 'Genoptag konto' : 'Sæt på pause',
      sub: a.paused ? 'Vis igen i modelvælger, Auto-Router og kvoter' : 'Skjul helt i hubben uden at slette dit login',
      arrow: false,
      run: async () => { sheet.close(); try { await togglePauseAccount(a); } catch (err) { ui.toast(err.message); } },
    });
    const own = [
      pauseRow,
      ui.row({ icon: 'edit', title: 'Navn', value: a.own_name || 'Intet', run: () => { sheet.close(); nameAccount(a); } }),
      ui.row({ icon: 'trash', title: 'Fjern', danger: true, run: () => { sheet.close(); removeAccount(a); } }),
    ];
    if (a.id === 'ollama') {
      sheet = ui.sheet({
        title: ui.shortAgent(a.name),
        foot: a.paused ? ui.button('Genoptag', async () => { sheet.close(); try { await togglePauseAccount(a); } catch (err) { ui.toast(err.message); } }, { cls: 'lead full' }) : null,
        body: el('div', '', note(a.paused ? `Ollama (${a.who}) er sat på pause og skjult i resten af hubben.` : `Forbundet til ${a.who}.`),
          ui.list(!a.paused && ui.row({ icon: 'chip', title: 'Modeller og hukommelse', run: () => { sheet.close(); ui.open('models'); } }), ...own)),
      });
      return;
    }
    sheet = ui.sheet({
      title: ui.shortAgent(a.name),
      foot: a.paused
        ? ui.button('Genoptag', async () => { sheet.close(); try { await togglePauseAccount(a); } catch (err) { ui.toast(err.message); } }, { cls: 'lead full' })
        : ui.button(a.logged_in ? 'Log ind igen' : 'Log ind', async () => { sheet.close(); await window.__loginAccount(a.id); }, { cls: 'lead full' }),
      body: el('div', '', note(a.paused ? 'Kontoen er sat på pause og skjult i hele hubben. Dit login bevares, til du genoptager den.' : !a.logged_in ? 'Kontoen er ikke logget ind lige nu.' : a.who ? `Logget ind som ${a.who}.` : 'Kontoen er logget ind og klar til brug.'),
        /@|Logged in/.test(a.detail) ? note(a.detail, 'soft') : null,
        a.own_name !== undefined && ui.list(...own)),
    });
  }
  function nameAccount(a, fresh) {
    const name = ui.field('Navn', { value: a.own_name, placeholder: 'F.eks. Hjemme eller Arbejde', maxLength: 24, autocapitalize: 'sentences' });
    ui.form({
      title: 'Hvad skal kontoen hedde?', fields: [note(fresh ? 'Kontoen er klar. Giv den et navn, så du kan kende den i menuerne. Du kan altid ændre det.' : 'Navnet står efter agenten i menuerne.', 'soft'), name.box],
      submit: async () => { await api(`/api/accounts/${a.id}/name`, { name: name.value.trim() }, 'PUT'); await changed(); if (fresh) ui.toast('Kontoen er gemt.'); },
    });
    if (fresh) name.focus();
  }
  function finishLogin() {
    const url = ui.field('Adressen fra browseren', { type: 'url', placeholder: 'http://localhost:54321/callback?code=…', inputMode: 'url' });
    ui.form({
      title: 'Gør et login færdigt', submitText: 'Send', fields: [
        note('Ender browseren på en side, der ikke kan vises, og begynder adressen med http://localhost, så kopiér hele adressen, og indsæt den her.'), url.box],
      submit: async (f) => {
        if (!url.value.trim()) { url.focus(); throw new Error('Indsæt adressen først.'); }
        f.say('Sender …', 'work');
        await api('/api/auth/oauth-callback', { url: url.value.trim() });
        later(loadAccounts, 1500);
        ui.toast('Sendt. Loginnet bliver gjort færdigt nu.');
      },
    });
    url.focus();
  }
  ui.onView('accounts', () => loadAccounts().catch((e) => ui.toast(e.message, true)));

  // --- Dit login ---
  const loginUser = ui.field('Brugernavn', { autocomplete: 'username', required: true });
  const now = ui.field('Din adgangskode nu', { type: 'password', autocomplete: 'current-password', required: true });
  const fresh = ui.field('Ny adgangskode', { type: 'password', autocomplete: 'new-password', minLength: 8 }, 'Mindst 8 tegn. Lad feltet stå tomt, hvis du kun vil ændre brugernavnet.');
  const said = el('p', 'u-msg');
  said.setAttribute('role', 'status');
  const save = el('button', 'u-btn lead', 'Gem');
  save.type = 'submit';
  const loginForm = el('form', 'u-form u-card', el('div', 'u-fields', loginUser.box, now.box, fresh.box), said, save);
  const deviceBox = el('div', '');
  $('login-box').append(loginForm, deviceBox);
  async function loadDevices() {
    const { devices } = await api('/api/auth/devices');
    const out = (d) => ui.ask({ title: d ? `Log ${d.name} ud?` : 'Log alle andre ud?', yes: 'Log ud', danger: true,
      text: d ? 'Enheden skal bruge adgangskoden for at komme ind igen. Åbne terminaler på den bliver lukket.' : 'Alle enheder bortset fra den her skal bruge adgangskoden for at komme ind igen.',
      submit: async () => { await api(`/api/auth/devices${d ? `/${d.id}` : ''}`, null, 'DELETE'); await loadDevices(); } });
    const others = devices.filter((d) => !d.here);
    ui.draw(deviceBox, devices, () => [group('Enheder, der er logget ind', [
      ...devices.map((d) => el('div', 'u-pair', row({ icon: /iPhone|iPad|Android/.test(d.name) ? 'phone' : 'screen', title: window.__raa(d.name), sub: d.here ? 'Den her' : `Sidst set ${ui.when(new Date(d.seen * 1000))}` }),
        ui.button('Log ud', () => (d.here ? $('logout-btn').click() : out(d)), { cls: 'quiet', name: d.name }))),
      others.length > 1 && row({ icon: 'exit', title: 'Log alle andre ud', danger: true, run: () => out() }),
    ].filter(Boolean), 'Kender du ikke en enhed, så log den ud, og skift din adgangskode. Den, der kommer ind gennem Tailscale, står ikke her.')]);
  }
  // Hubbens eget brugernavn. Kommer man ind gennem Tailscale eller en proxy, kan man hedde noget andet der.
  let ownName = '';
  ui.onView('login', async () => {
    loadDevices().catch((e) => (e.status === 401 ? window.__showLogin() : ui.toast(e.message, true)));
    const { local_username: name } = await api('/api/auth/me').catch(() => ({}));
    if (!name) return;
    if (loginUser.value === ownName) loginUser.value = name;
    ownName = name;
  });
  loginForm.addEventListener('submit', async (e) => {
    e.preventDefault();
    said.className = 'u-msg';
    said.textContent = 'Gemmer …';
    try {
      const name = loginUser.value.trim();
      await api('/api/auth/password', { current_password: now.value, new_password: fresh.value || null, new_username: name !== ownName ? name : null });
      ownName = name;
      try { localStorage.setItem('aihub_user', name); } catch {}
      window.dispatchEvent(new CustomEvent('aihub-renamed', { detail: name }));
      $('login-user').value = name;
      now.value = fresh.value = '';
      const inside = (await api('/api/auth/me').catch(() => ({}))).authenticated;
      said.textContent = inside ? 'Gemt.' : 'Gemt. Log ind igen med dine nye oplysninger.';
      if (inside) loadDevices().catch(() => {}); else setTimeout(window.__showLogin, 1200);
    } catch (err) {
      said.className = 'u-msg bad';
      said.textContent = err.message;
      ui.pause(save, err.wait);
    }
  });

  // --- Remote Control ---
  const rcBox = $('remote-box');
  let services = [], shownRc = null;
  const rcState = (r) => (!r.running ? (r.error ? ['err', 'Gik i stå'] : ['off', 'Stoppet']) : r.connection === 'lost' ? ['work', 'Forbinder …'] : r.connection === 'waiting' ? ['ask', 'Venter på dit svar'] : ['ok', 'Kører']);
  function rcNext(r) {
    if (r.running || r.stopped || !r.autostart || !r.attempts) return '';
    const at = new Date(r.next_try * 1000);
    return `Prøver selv igen ${at > Date.now() + 30000 ? ui.when(at) : 'om lidt'}.`;
  }
  async function loadRemote() {
    services = (await api('/api/rc')).services || [];
    const up = services.filter((r) => r.running).length;
    ui.setValue('remote', services.some((r) => r.connection === 'waiting' && r.running) ? 'Venter på dig' : up ? `${up} kører` : 'Ingen kører');
    if ($('nav-rc-count')) $('nav-rc-count').textContent = up;
    ui.draw(rcBox, services, () => (services.length ? [
      group('', services.map((r) => {
        const [dot, text] = rcState(r);
        return row({ dot, title: window.__raa(r.name), sub: ui.place(r.cwd), value: text, run: () => openRemote(r.id) });
      }), 'Hver række er en agent, du kan skrive til fra Claude-appen, uanset hvor du er.'),
      group('', [row({ icon: 'refresh', title: 'Genstart alle, der kører', run: restartAll, arrow: false })]),
    ] : ui.empty('remote', 'Her kommer de agenter, du kan styre fra Claude-appen.')));
    shownRc?.();
  }
  async function rcDo(r, action, body = {}) {
    await api(`/api/rc/${r.id}/${action}`, body);
    await loadRemote();
  }
  function openRemote(id) {
    const host = el('div', '');
    const paint = () => {
      const r = services.find((x) => x.id === id);
      if (!r) return sheet.close();
      const [, text] = rcState(r);
      ui.draw(host, r, () => [
        note([`${text}.`, r.stopped && !r.running ? 'Du har selv stoppet den. Den starter igen, når du trykker Start.' : '', rcNext(r)].filter(Boolean).join(' ')),
        r.error && !r.running ? note(`Sidste besked: ${r.error}`, 'bad') : null,
        group('', [
          r.running && r.connection === 'waiting' && row({ icon: 'chat', title: 'Svar den', sub: 'Åbner dens skærm i en terminal', run: async () => { const d = await api(`/api/rc/${r.id}/terminal`, {}); sheet.close(); await window.__openTerminalSession(d.session.id); } }),
          r.remote_url && row({ icon: 'remote', title: 'Åbn i Claude-appen', href: r.remote_url }),
          r.running ? row({ icon: 'stop', title: 'Stop', arrow: false, run: () => rcDo(r, 'stop') }) : row({ icon: 'play', title: 'Start', arrow: false, run: () => rcDo(r, 'start') }),
          row({ icon: 'log', title: 'Se, hvad den har skrevet', run: async () => showLog(r.name, (await api(`/api/rc/${r.id}/logs`)).logs) }),
        ].filter(Boolean)),
        group('', [row({ title: 'Start af sig selv', sub: 'Også når hubben har været slukket', on: r.autostart, onToggle: (enabled) => rcDo(r, 'autostart', { enabled }) })], ui.place(r.cwd)),
      ]);
    };
    const sheet = ui.sheet({ title: services.find((x) => x.id === id)?.name, body: host, onClose: () => { shownRc = null; } });
    shownRc = paint;
    paint();
  }
  function showLog(name, text) {
    const pre = el('pre', 'u-log', text || 'Der er ikke skrevet noget endnu.');
    pre.tabIndex = 0;
    ui.sheet({ title: name, body: pre, wide: true });
    pre.scrollTop = pre.scrollHeight;
  }
  ui.showLog = showLog;
  const restartAll = () => ui.ask({
    title: 'Genstart alle, der kører?', text: 'Det, agenterne til Claude-appen er i gang med, bliver afbrudt. De starter igen af sig selv.', yes: 'Genstart',
    submit: async (f) => {
      f.say('Genstarter …', 'work');
      const r = await api('/api/rc/restart-all', {});
      ui.toast([r.restarted.length && `Genstartet: ${r.restarted.join(', ')}.`, r.failed.length && `Kunne ikke startes igen: ${r.failed.join(', ')}.`].filter(Boolean).join(' ') || 'Der kører ingen lige nu.', r.failed.length > 0);
      loadRemote().catch(() => {});
    },
  });
  ui.head('remote', () => ({ title: phone.matches ? '' : 'Remote Control', actions: [ui.round('Hent igen', 'refresh', loadRemote)] }));
  ui.onView('remote', () => loadRemote().catch((e) => ui.toast(e.message, true)));

  // --- Opdateringer ---
  const hubBox = el('div', ''), cliBox = el('div', ''), nightBox = el('div', '');
  $('updates-box').append(hubBox, cliBox, nightBox);
  let hub = null, hubRequest = 0, clis = [], shownCli = null, backTimer = null;

  const hubBusy = () => ['running', 'restarting', 'waiting_for_agents'].includes(hub?.job?.status);
  function paintUpdates() {
    const some = clis.some((c) => c.update_available) || Boolean(hub?.update_available);
    $('nav-upd-badge')?.classList.toggle('hidden', !some);
    ui.setValue('updates', hubBusy() ? 'Opdaterer …' : some ? 'Noget nyt er klar' : 'Alt er nyt', some ? 'new' : '');
  }
  const elapsed = (s) => (s < 60 ? 'lige startet' : s < 3600 ? `i ${Math.round(s / 60)} min.` : `i ${Math.round(s / 3600)} t.`);
  const agentRow = (a) => row({ dot: 'work', title: window.__raa(a.title) || 'En samtale', sub: [ui.agentName(a.provider), elapsed(Number(a.elapsed_s || 0))].join(' · ') });

  function paintHub() {
    if (!hub) return;
    paintUpdates();
    const job = hub.job || {}, waiting = job.status === 'waiting_for_agents', needsRebuild = job.status === 'needs_rebuild', busy = hubBusy();
    ui.draw(hubBox, [hub], () => [
      el('div', 'u-card u-hero',
        el('h2', '', needsRebuild ? 'Docker-pakken skal opdateres' : waiting ? 'Venter på, at agenterne bliver færdige' : busy ? 'Opdaterer hubben …' : hub.update_available ? `Version ${hub.local_rebuild_available ? hub.local_src_version : hub.latest_version} er klar` : 'Hubben er helt opdateret'),
        // Hver sætning for sig, så de kan oversættes hver for sig
        el('p', 'u-note soft', el('span', '', `Du har version ${hub.current_version}.`), ' ', !busy && el('span', '', hub.no_downtime && !needsRebuild ? 'En opdatering kan ikke mærkes. Alt, der er i gang, kører videre.' : 'Alle samtaler bliver gemt, når hubben starter igen.')),
        job.phase && note(job.phase, job.status === 'error' ? 'bad' : ''),
        busy && !waiting && el('span', 'u-bar wait', el('i', '')),
        !hub.can_self_update && note('Hubben har ikke adgang til Docker på serveren. Opdatér containeren på serveren (på Unraid: Docker → Check for Updates → Apply Update, eller med Docker Compose: docker compose pull && docker compose up -d).', 'soft'),
        el('div', 'u-btns',
          needsRebuild ? [ui.button('Ja, gør det', () => confirmRebuild(job.rebuild_source || 'auto'), { cls: 'lead' }), ui.button('Annullér', cancelWait)]
            : waiting ? [ui.button('Genstart nu', forceRestart, { cls: 'danger' }), ui.button('Annullér', cancelWait)]
              : busy && job.cancellable ? ui.button('Annullér', cancelWait)
                : !busy && hub.can_self_update && hub.update_available ? ui.button('Opdatér nu', () => updateHub('auto'), { cls: 'lead' })
                  : !busy && ui.button('Se efter nyt', () => loadHub(true)))),
      waiting && group('Arbejder lige nu', (hub.active_agents || []).map(agentRow)),
      group('', [
        channelRow(),
        hub.release_url && row({ icon: 'file', title: 'Hvad er nyt', href: hub.release_url }),
        job.log && row({ icon: 'log', title: 'Se, hvad der er sket', run: () => showLog('Opdatering af hubben', job.log) }),
        !busy && hub.previous_version && row({ icon: 'refresh', title: 'Gå tilbage til den forrige udgave', sub: `Version ${hub.previous_version}`, run: goBack }),
        hub.can_self_update && !busy && row({ icon: 'more', title: 'Flere muligheder', run: moreHub }),
      ].filter(Boolean)),
    ]);
  }
  function goBack() {
    return ui.ask({
      title: `Gå tilbage til version ${hub.previous_version}?`,
      text: 'Samtaler og indstillinger bliver liggende. Den gamle udgave kan mangle funktioner og kan måske ikke læse alt, der er gemt i et nyere format.',
      yes: 'Gå tilbage', danger: true, submit: () => runUpdate('previous', 'wait'),
    });
  }
  function moreHub() {
    const go = (source) => () => { me.close(); return updateHub(source); };
    const me = ui.sheet({ title: 'Flere muligheder', body: el('div', '',
      group('', [row({ icon: 'refresh', title: 'Hent den nyeste igen', arrow: false, run: go('github') })], 'Henter og sætter den nyeste version op forfra, også selv om du allerede har den.'),
      group('', [row({ icon: 'box', title: 'Byg fra serverens egne filer', arrow: false, run: go('local') })], 'Til dig, der selv har ændret i hubbens filer på serveren.')) });
  }
  function channelRow() {
    const s = ui.select('Udgaver', [['beta', 'De nyeste'], ['stable', 'Kun gennemprøvede']], hub.channel);
    s.className = 'u-pick';
    s.addEventListener('change', async () => {
      s.disabled = true;
      ++hubRequest;
      try {
        await api('/api/prefs/channel', { channel: s.value }, 'PUT');
        await loadHub(true);
      } catch (err) {
        s.value = hub.channel;
        ui.toast(err.message);
      } finally { s.disabled = false; }
    });
    return el('label', 'u-row', ui.icon('updates'), el('span', 'u-lines', el('span', 'u-t', 'Udgaver')), s, ui.icon('down'));
  }

  async function loadHub(force) {
    try {
      const asked = ++hubRequest;
      const got = await api(`/api/hub/update?refresh=${force ? 'true' : 'false'}`);
      if (asked !== hubRequest) return; // valget er skiftet imens, og det nye svar er på vej
      hub = got;
      paintHub();
      if (hub.job?.status === 'restarting') waitForHub(hub.current_version);
      else if (hubBusy()) setTimeout(() => followHub(hub.current_version), 1500);
    } catch (err) {
      if (!hub) hubBox.replaceChildren(note(`Der kunne ikke ses efter nyt. ${err.message}`, 'bad'));
      else throw err;
    }
  }
  window.__updateChannel = (choice) => {
    if (choice && hub && hub.channel !== choice) loadHub(false).catch(() => {});
  };
  async function followHub(before) {
    if (!$('login-screen').classList.contains('hidden')) return;
    try {
      const st = await api('/api/hub/update/status');
      Object.assign(hub, { job: st.job, active_agents: st.active_agents || [] });
      paintHub();
      if (st.job?.status === 'running' || st.job?.status === 'waiting_for_agents') setTimeout(() => followHub(before), 1500);
      else if (st.job?.status === 'needs_rebuild') return;
      else if (st.job?.status === 'restarting' || (st.current_version && before && st.current_version !== before)) waitForHub(before);
      else if (st.job?.status === 'done') await loadHub(false);
    } catch { waitForHub(before); }
  }
  // Hubben er væk et øjeblik. Når den svarer igen, hentes siden på ny.
  function waitForHub(before) {
    if (backTimer) return;
    let away = false, tries = 0;
    backTimer = setInterval(async () => {
      if (!$('login-screen').classList.contains('hidden')) return;
      tries += 1;
      try {
        const res = await fetch('/api/health', { cache: 'no-store' });
        const h = res.ok ? await res.json().catch(() => ({})) : null;
        if (!h) away = true;
        else if (away || (h.version && h.version !== before) || (h.uptime_s < 12 && tries > 2)) {
          clearInterval(backTimer);
          ui.toast('Hubben er klar igen. Siden bliver hentet på ny.');
          setTimeout(() => location.reload(), 900);
          return;
        }
        if (h && !away) {
          const st = await api('/api/hub/update/status');
          if (st.job?.status === 'error') { // den kom aldrig i gang, så der er ikke noget at vente på
            clearInterval(backTimer);
            backTimer = null;
            Object.assign(hub, { job: st.job, active_agents: st.active_agents || [] });
            paintHub();
            return;
          }
        }
      } catch { away = true; }
      if (tries > 60) { clearInterval(backTimer); backTimer = null; }
    }, 1500);
  }
  // Er nogen i gang, vælger man selv, om der skal ventes på dem.
  function guard(agents, source, rebuild = false) {
    const sheet = ui.sheet({
      title: 'Agenter er i gang', body: el('div', '', note('Genstarter hubben med det samme, bliver deres arbejde afbrudt.'), group('', agents.map(agentRow))),
      foot: [ui.button('Vent til de er færdige', () => { sheet.close(); return runUpdate(source, 'wait', rebuild); }, { cls: 'lead full' }), ui.button('Genstart med det samme', () => { sheet.close(); return runUpdate(source, 'force', rebuild); }, { cls: 'danger full' })],
    });
  }
  async function runUpdate(source, policy, rebuild = false) {
    const before = hub?.current_version || '';
    const res = await api('/api/hub/update', { source, channel: hub.channel, restart_policy: policy, confirm_rebuild: Boolean(rebuild) });
    if (res.blocked && res.active_agents?.length) return guard(res.active_agents, source, rebuild);
    Object.assign(hub, { job: res.job, active_agents: res.active_agents || [] });
    paintHub();
    if (res.job?.status !== 'needs_rebuild') setTimeout(() => followHub(before), 1000);
  }
  const confirmRebuild = (source) => runUpdate(source, 'ask', true);
  async function updateHub(source) {
    try { hub = await api(`/api/hub/update?refresh=false`); paintHub(); } catch {}
    if (hub?.no_downtime) return runUpdate(source, 'wait');
    if (hub?.active_agents?.length) return guard(hub.active_agents, source);
    const { sessions = [] } = await api('/api/sessions').catch(() => ({}));
    if (await ui.ask({ title: 'Opdatér og genstart hubben?', text: `Alle samtaler bliver gemt. ${sessions.length ? `De ${sessions.length} åbne terminaler bliver lukket.` : 'Åbne terminaler bliver lukket.'} Agenterne til Claude-appen stopper kort og starter igen af sig selv.`, yes: 'Genstart' })) await runUpdate(source, 'ask');
  }
  const forceRestart = () => ui.ask({ title: 'Genstart nu?', text: 'Agenter, der er i gang, bliver afbrudt.', yes: 'Genstart', danger: true, submit: async () => { await api('/api/hub/update/force-restart', {}); followHub(hub?.current_version || ''); } });
  async function cancelWait() {
    const res = await api('/api/hub/update/cancel', {});
    if (res.cancelled === false) ui.toast('Skiftet kan ikke længere annulleres.');
    later(() => loadHub(false), 400);
  }

  const cliState = (c) => (c.paused ? ['Pauset', ''] : c.job?.status === 'running' ? ['Opdaterer …', ''] : !c.installed ? ['Ikke hentet', ''] : c.update_available ? [`Ny: ${c.latest}`, 'new'] : [c.version || 'Klar', '']);
  async function loadClis(force) {
    clis = (await api(`/api/clis?refresh=${force ? 'true' : 'false'}`)).clis || [];
    paintUpdates();
    const visibleClis = clis.filter((c) => !c.paused);
    const programs = (name) => group(name, clis.map((c) => { const [value, tone] = cliState(c); return row({ icon: 'terminal', title: ui.shortAgent(c.name), value, tone, run: () => openCli(c.id) }); }), 'Samtaler bruger den nye version fra næste besked. Agenterne til Claude-appen skal genstartes først.');
    ui.draw($('dash-clis'), visibleClis, () => group('Programmer', visibleClis.map((c) => { const [value, tone] = cliState(c); return row({ icon: 'terminal', title: ui.shortAgent(c.name), value, tone, run: () => ui.open('updates') }); })));
    ui.draw(cliBox, clis, () => [programs('Programmer, hubben bruger'), group('', [
      row({ icon: 'updates', title: 'Opdatér dem alle', arrow: false, run: async () => { await api('/api/clis/update-all', {}); await loadClis(false); } }),
      row({ icon: 'search', title: 'Se efter nye udgaver', arrow: false, run: () => loadClis(true) }),
      row({ icon: 'refresh', title: 'Genstart agenterne til Claude-appen', arrow: false, run: restartAll }),
    ])]);
    shownCli?.();
    if (clis.some((c) => c.job?.status === 'running')) later(() => loadClis(false), 2000);
  }
  function openCli(id) {
    const host = el('div', '');
    const paint = () => {
      const c = clis.find((x) => x.id === id);
      const running = c.job?.status === 'running';
      ui.draw(host, c, () => [
        note(running ? 'Opdateringen er i gang.' : !c.installed ? 'Programmet er ikke hentet endnu.' : c.update_available ? `Version ${c.latest} er klar. Du har ${c.version}.` : c.version ? `Du har version ${c.version}, og den er den nyeste.` : 'Programmet er klar til brug.'),
        running && el('span', 'u-bar wait', el('i', '')),
        c.job?.output && el('pre', 'u-log', c.job.output),
        c.path && note(`${c.vendor} · ${c.path}`, 'soft'),
        c.can_update && ui.button(running ? 'Opdaterer …' : c.installed ? 'Opdatér nu' : 'Hent programmet', async () => { if (running) return; await api(`/api/clis/${c.id}/update`, {}); await loadClis(false); }, { cls: `full ${c.update_available || !c.installed ? 'lead' : ''}` }),
      ]);
    };
    ui.sheet({ title: ui.shortAgent(clis.find((x) => x.id === id).name), body: host, onClose: () => { shownCli = null; } });
    shownCli = paint;
    paint();
  }

  // Programmerne kan opdatere sig selv om natten
  async function loadNight() {
    const { auto_update_clis: au = {} } = await api('/api/schedules');
    const at = () => `${ui.two(au.hour ?? 4)}:${ui.two(au.minute ?? 0)}`;
    const send = async (change) => {
      await api('/api/schedules/auto-update', { enabled: Boolean(au.enabled), hour: au.hour ?? 4, minute: au.minute ?? 0, ...change });
      await loadNight();
    };
    ui.draw(nightBox, au, () => {
      const time = el('input', 'u-pick');
      time.type = 'time';
      time.value = at();
      time.setAttribute('aria-label', 'Tidspunkt');
      time.addEventListener('change', () => { if (!time.value) return; const [hour, minute] = time.value.split(':').map(Number); send({ hour, minute }).catch((e) => { time.value = at(); ui.toast(e.message, true); }); });
      return group('Om natten', [
        row({ icon: 'clock', title: 'Opdatér programmerne selv', on: au.enabled, onToggle: (enabled) => send({ enabled }) }),
        au.enabled && el('label', 'u-row', el('span', 'u-lines', el('span', 'u-t', 'Tidspunkt')), time),
      ].filter(Boolean), au.last_run_date ? `Sidst gjort ${new Date(`${au.last_run_date}T12:00`).toLocaleDateString('da-DK', { day: 'numeric', month: 'long' })}.` : '');
    });
  }
  ui.onView('updates', () => { loadHub(false).catch(() => {}); loadClis(false).catch(() => {}); loadNight().catch(() => {}); });

  // --- Stemme ---
  const voiceBox = $('voice-box');
  const heard = el('p', 'u-heard');
  heard.setAttribute('role', 'status');
  let chime = true;
  try { chime = localStorage.getItem('aihub_chime') !== '0'; } catch {}
  ui.chime = () => chime;
  ui.setValue('voice', '');
  const tryBtn = ui.button('Prøv din stemme', tryVoice, { cls: 'lead', icon: 'mic' });
  voiceBox.append(
    el('div', 'u-card u-hero', el('h2', '', 'Tal i stedet for at skrive'), note('Tryk på mikrofonen i skrivefeltet, og sig det, du vil. Hubben skriver det ned på dansk, mens du taler.', 'soft'), heard, el('div', 'u-btns', tryBtn)),
    group('Lyd', [row({ icon: 'bell', title: 'Lille lyd, når et svar er klar', on: chime, onToggle: (on) => { chime = on; try { localStorage.setItem('aihub_chime', on ? '1' : '0'); } catch {} if (on) window.__notifyTaskDone?.(); } })], 'Lyden kommer kun, mens hubben er åben.'),
  );
  // Hvem der skriver det sagte ned
  const listenBox = el('div', ''), WHO = { hub: 'Hubben selv', gemini: 'Google', openai: 'OpenAI' };
  const KEYS = { gemini: 'https://aistudio.google.com/apikey', openai: 'https://platform.openai.com/api-keys' };
  let listen = null, wants = '';
  voiceBox.append(listenBox);
  const setListen = async (body, path = '/api/listen', method = 'PUT') => { listen = await api(path, body, method); paintListen(); };
  function paintListen() {
    const at = wants || listen.engine, pick = el('div', 'push-choice');
    pick.setAttribute('role', 'group');
    pick.setAttribute('aria-label', 'Hvem skriver det ned');
    for (const [id, name] of Object.entries(WHO)) {
      const b = el('button', '', name);
      b.type = 'button';
      b.setAttribute('aria-pressed', String(id === at));
      b.onclick = () => { const has = id === 'hub' || listen.set.includes(id); wants = has ? '' : id; if (has) setListen({ engine: id }).catch((e) => ui.toast(e.message, true)); else paintListen(); };
      pick.append(b);
    }
    const parts = [el('h2', '', 'Hvem skriver det ned?'), pick];
    if (wants) {
      const form = el('form', 'vc-gem-row'), key = el('input', 'input'), link = el('a', '', wants === 'gemini' ? 'Hent en gratis nøgle hos Google' : 'Hent en nøgle hos OpenAI');
      Object.assign(link, { href: KEYS[wants], target: '_blank', rel: 'noopener' });
      Object.assign(key, { type: 'password', placeholder: 'Sæt nøglen ind', autocomplete: 'off', spellcheck: false });
      key.setAttribute('aria-label', `Nøgle fra ${WHO[wants]}`);
      const save = ui.button('Gem', async () => { if (!key.value.trim()) { key.focus(); return; } const engine = wants; await setListen({ engine, key: key.value.trim() }); wants = ''; paintListen(); ui.toast(`${WHO[engine]} skriver nu det ned, du siger`); }, { cls: 'lead' });
      form.addEventListener('submit', (e) => { e.preventDefault(); save.click(); });
      save.type = 'button';
      form.append(key, save);
      const text = note('', 'soft');
      text.append(link, wants === 'gemini' ? '. Det, du siger, sendes til Google. Med en gratis nøgle må de bruge det til at forbedre deres tjenester.' : '. Det, du siger, sendes til OpenAI og koster ca. 3 øre i minuttet. Det er ikke med i dit ChatGPT-abonnement.');
      parts.push(text, form);
    } else if (at === 'hub') parts.push(note('Lyden bliver i huset, og det går hurtigst. Google og OpenAI kan være bedre til svære ord og navne, men kræver en nøgle.', 'soft'));
    else parts.push(note(`Du ser stadig teksten, mens du taler. ${WHO[at]} skriver den pænt, når du holder en pause. Svarer de ikke, tager hubben over.`, 'soft'), el('div', 'u-btns', ui.button('Fjern nøglen', () => setListen(undefined, `/api/listen/${at}`, 'DELETE'), {})));
    const own = el('textarea', 'input vc-words'), label = el('label', 'vc-words-t', 'Navne og ord, den skal kende');
    own.id = 'vc-words'; label.htmlFor = own.id;
    Object.assign(own, { value: listen.words, rows: 2, placeholder: 'Skriv dem med komma imellem', maxLength: 4000 });
    own.addEventListener('change', () => setListen({ words: own.value }).then(() => ui.toast('Ordene er gemt')).catch((e) => ui.toast(e.message, true)));
    parts.push(label, own);
    listenBox.replaceChildren(el('div', 'u-card vc-listen', ...parts));
  }
  ui.onView('voice', () => { api('/api/listen').then((s) => { listen = s; paintListen(); }).catch(() => {}); });
  async function tryVoice(b) {
    if (!navigator.mediaDevices?.getUserMedia || !window.MediaRecorder) throw new Error(window.isSecureContext ? 'Denne browser kan ikke optage lyd.' : 'Mikrofonen virker kun, når siden åbnes med en adresse, der begynder med https.');
    fetch('/api/voice/ready', { method: 'POST' }).catch(() => {});
    const label = b.lastChild;
    let stream;
    try { stream = await navigator.mediaDevices.getUserMedia({ audio: true }); } catch (err) {
      if (/NotFound|Overconstrained/.test(err.name)) throw new Error('Der er ingen mikrofon.');
      if (!/NotAllowed|Permission|Security/.test(err.name)) throw new Error('Mikrofonen kom ikke i gang. Måske bruger en anden app den.');
      if (window.__lyd.MAC_APP) window.__lyd.refused();
      throw new Error(window.__lyd.DENIED);
    }
    try {
      const chunks = [], rec = new MediaRecorder(stream); // Safari optager MP4 og siger det ikke altid
      rec.ondataavailable = (e) => { if (e.data.size) chunks.push(e.data); };
      const done = new Promise((ok) => { rec.onstop = ok; });
      rec.start();
      heard.textContent = 'Sig en sætning nu …';
      for (let s = 5; s > 0; s -= 1) { label.textContent = `Lytter ${s}`; await new Promise((ok) => setTimeout(ok, 1000)); }
      rec.stop();
      await done;
      stream.getTracks().forEach((t) => t.stop()); // mikrofonen skal ikke være åben, mens der skrives ned
      label.textContent = 'Skriver det ned …';
      const type = rec.mimeType || chunks[0]?.type || (MediaRecorder.isTypeSupported('audio/webm') ? 'audio/webm' : 'audio/mp4'), data = new FormData();
      data.append('file', new Blob(chunks, { type }), `prove.${/mp4|aac|m4a/.test(type) ? 'mp4' : 'webm'}`);
      const res = await fetch('/api/voice/transcribe?final=true', { method: 'POST', credentials: 'same-origin', body: data, signal: AbortSignal.timeout(60000) })
        .catch(() => { throw new Error('Hubben svarede ikke. Prøv igen om lidt.'); });
      const text = res.ok ? String((await res.json()).text || '').trim() : '';
      if (!res.ok) throw new Error('Det kunne ikke skrives ned. Prøv igen om lidt.');
      heard.textContent = text ? `»${text}«` : 'Der blev ikke hørt noget. Prøv at tale lidt tættere på.';
    } catch (err) { heard.textContent = ''; throw err; } finally {
      stream.getTracks().forEach((t) => t.stop());
      label.textContent = 'Prøv din stemme';
    }
  }

  // --- Programmet til Mac og Windows ---
  // Det fortæller selv, hvem det er. De ældre udgaver kan kun kendes på det, Tauri lægger på alle sider.
  const app = window.__AIHUB_APP;
  // Før `links` kunne det ikke åbne nye vinduer, så et tryk på et link gjorde ingenting. På Mac kunne det heller ikke hente filer.
  if (app && !app.links) {
    const giveLink = (url) => window.__story.copyText(url).then(
      () => ui.toast('Linket er kopieret. Sæt det ind i din browser. Opdatér appen, så åbner links af sig selv.', false, 'Opdatér appen', () => app.check()),
      () => ui.toast('Linket kunne ikke åbnes her. Opdatér appen, så virker det.', true, 'Opdatér appen', () => app.check()));
    const mac = /^mac/.test(app.platform);
    const help = (url) => {
      if (/^(https?|mailto):/.test(url)) giveLink(url);
      // En fil, siden selv har lavet, har ingen adresse, der virker andre steder.
      else if (mac && url.startsWith('blob:')) ui.toast('Den her udgave af appen kan ikke hente filer. Opdatér appen, så virker det.', true, 'Opdatér appen', () => app.check());
    };
    document.addEventListener('click', (e) => {
      const a = e.target.closest?.(`a[target=_blank]${mac ? ', a[download]' : ''}`);
      if (!a) return;
      const url = a.href;
      // Først når siden selv har haft trykket, for nogle links vises inde i hubben.
      setTimeout(() => { if (!e.defaultPrevented) help(url); });
    }, true);
    // Hent-knapper, der laver deres eget link uden at sætte det på siden, når aldrig frem til dokumentet.
    if (mac) {
      const click = HTMLAnchorElement.prototype.click;
      HTMLAnchorElement.prototype.click = function () { if (this.download && !this.isConnected) help(this.href); else click.call(this); };
    }
    window.open = (url) => { giveLink(new URL(url, location.href).href); return null; };
  }
  const oldApp = !app && window.__TAURI_INTERNALS__ && (/Macintosh/.test(navigator.userAgent) ? 'mac' : /Windows/.test(navigator.userAgent) ? 'windows' : '');
  let canRenew = false;
  async function lookForNewApp() {
    const s = await api(`/api/downloads/${oldApp === 'mac' ? 'mac-arm64' : oldApp}/status`);
    canRenew = s.state === 'ready' && Boolean(s.renews); // først når den, der kan hentes, selv kan opdatere sig
    if (!canRenew || localStorage.getItem('aihub_sidste_hentning') || document.querySelector('dialog[open]')) return;
    localStorage.setItem('aihub_sidste_hentning', '1');
    renewApp();
  }
  function renewApp() {
    const why = note('Den, du bruger nu, kan ikke opdatere sig selv. Det kan den nye. Så det her er sidste gang, du selv skal hente den.');
    if (oldApp === 'windows') {
      ui.ask({ title: 'Hent appen en sidste gang', text: why.textContent, yes: 'Hent den nye', submit: () => { location.href = '/download/windows'; } });
      return;
    }
    // Den gamle Mac-app kan ikke hente filer, så adressen skal med over i Safari.
    const copy = (title, sub, file) => row({ icon: 'save', title, sub, arrow: false, run: async () => {
      await window.__story.copyText(`${location.origin}/download/${file}`).catch(() => { throw new Error('Adressen kunne ikke kopieres. Åbn hubben i Safari, og hent appen under Indstillinger → Om.'); });
      ui.toast('Adressen er kopieret. Sæt den ind i Safari.');
    } });
    ui.form({ title: 'Hent appen en sidste gang', fields: [why, note('Tryk på din Mac herunder, og sæt adressen ind i Safari. Luk så appen med Cmd + Q, og træk den nye over i Programmer.'),
      group('', [copy('Mac med Apple-chip', 'M1 og nyere', 'mac-arm64'), copy('Mac med Intel', '', 'mac-x64')], 'I tvivl? Se Apple-menuen → Om denne Mac.')] });
  }
  if (oldApp) window.addEventListener('aihub-login', () => later(lookForNewApp, 3000), { once: true });
  const appRows = () => (app ? group('Appen på denne computer', [row({ icon: 'info', title: 'Version', value: app.version }), row({ icon: 'updates', title: 'Søg efter opdatering', arrow: false, run: () => app.check() })], 'Appen søger også selv og siger til, når der er en ny.')
    : canRenew ? group('Appen på denne computer', [row({ icon: 'updates', title: 'Hent appen en sidste gang', sub: 'Derefter opdaterer den sig selv', run: renewApp })]) : null);

  // --- Hukommelse ---
  const gb = (n) => String(n).replace('.', ',');
  const PARTS = [['agent', 'Agenter'], ['tool', 'Værktøjer'], ['machine', 'Testmaskiner'], ['room', 'Prøverum'], ['hub', 'Hubben'], ['other', 'Andet']];
  async function loadMemory() {
    if (window.__me?.guest) return;
    const m = await api('/api/memory');
    const used = `${gb(m.used)} af ${gb(m.limit)} GB`;
    const full = 100 * m.used / m.limit;
    ui.setValue('memory', used, m.level >= 2 ? 'warn' : '');
    if (!$('view-memory').classList.contains('active')) return;
    const parts = PARTS.map(([id, name]) => [name, m.parts[id] || 0]).filter(([, n]) => n >= 0.1).sort((a, b) => b[1] - a[1]);
    ui.draw($('memory-box'), m, () => [
      group('', [row({ title: 'Hukommelse', value: used, bar: ui.bar(full, full >= 95 ? 'crit' : full >= 85 ? 'warn' : '') })],
        m.fixed ? 'Hubben må ikke bruge mere end det.' : 'Hubben har selv valgt grænsen ud fra, hvor stor serveren er.'),
      group('Det bruger mest', parts.map(([title, n]) => row({ title, value: `${gb(n)} GB` }))),
      group('Hele serveren', [row({ title: 'Ledig hukommelse', value: `${gb(m.server.free)} af ${gb(m.server.total)} GB` })]),
      m.events.length && group('Det gjorde hubben senest', m.events.map((e) => row({ title: ui.when(new Date(e.at * 1000)), sub: e.text, wrap: true }))),
      note('Er der ved at være fyldt, rydder hubben op, venter med nye opgaver og stopper til sidst det, der bruger mest. Dine svar og testmaskiner bliver aldrig stoppet.', 'soft'),
    ].filter(Boolean));
  }
  ui.onView('memory', () => loadMemory().catch(() => {}));
  window.__every(() => { if (!document.hidden && $('view-memory').classList.contains('active')) loadMemory().catch(() => {}); }, 5000);
  // Kun når hubben har grebet ind, og kun én gang på hver enhed
  // --- Reserve: en anden maskine, der tager over, når denne er væk ---
  rows.reserve.hidden = true;
  let reserveBusy = false;
  async function loadReserve(open = false) {
    if (window.__me?.guest) return;
    const d = await api('/api/reserve');
    rows.reserve.hidden = !d.on;
    if (!d.on) { if ($('view-reserve').classList.contains('active')) $('reserve-box').replaceChildren(note('Der er ingen reserve sat op.')); return; }
    const s = d.state;
    const raa = window.__raa || ((x) => x);
    const old = s ? d.now - s.last_ok : Infinity;
    const good = s && !s.ready && old < 3600;
    const [word, tone] = d.here ? ['I brug nu', 'warn'] : !s ? ['Svarer ikke', 'warn'] : s.step ? ['Arbejder', ''] : good ? ['Klar', ''] : ['Ikke klar', 'warn'];
    ui.setValue('reserve', word, tone);
    if (open && d.here && s) ui.toast(`Du er på reserven, ${raa(s.name)}`, false, 'Vis', () => ui.open('reserve'));
    if (!$('view-reserve').classList.contains('active')) return;
    const swap = (to, title, text, yes) => ui.ask({ title, text, yes, submit: async () => { await api('/api/reserve', { to }); reserveBusy = true; setTimeout(() => { reserveBusy = false; }, 240000); setTimeout(() => loadReserve().catch(() => {}), 1500); } });
    ui.draw($('reserve-box'), [d, reserveBusy], () => [
      group('', [
        row({ icon: 'machines', title: raa(d.name), value: word, tone }),
        s && row({ title: 'Sidste kopi', value: s.last_ok ? ui.when(new Date(s.last_ok * 1000)) : 'Ingen endnu' }),
        s?.step && row({ title: 'Lige nu', sub: s.step, wrap: true }),
        s && !d.here && s.ready && row({ dot: 'warn', title: 'Kan ikke tage over endnu', sub: s.ready, wrap: true }),
        s?.error && row({ dot: 'warn', title: 'Sidste fejl', sub: s.error, wrap: true }),
      ].filter(Boolean), d.here ? 'Hubben kører på reserven. Når hovedserveren er tilbage, skifter hubben selv hjem med alt det nye.' : 'Reserven får en kopi hvert minut. Er hovedserveren væk i to minutter, tager reserven selv over på samme adresse.'),
      s?.stash && group('', [row({ icon: 'save', title: 'Gamle udgaver er gemt', sub: `/data/${s.stash}`, wrap: true })], 'Filer, der var ændret begge steder ved sidste skift. Du kan slette mappen, når du ikke mangler noget.'),
      group('', [d.here
        ? row({ icon: 'refresh', title: 'Skift tilbage nu', arrow: false, run: () => swap('main', 'Skift tilbage?', 'Hovedserveren starter, og hubben er væk et par minutter imens.', 'Skift tilbage') })
        : row({ icon: 'refresh', title: 'Skift til reserven nu', arrow: false, run: () => swap('reserve', 'Skift til reserven?', 'Godt, før du genstarter serveren. Svar, der er i gang, bliver afbrudt og fortsætter på reserven. Hubben er væk et par minutter imens.', 'Skift') }),
      !d.here && row({ icon: 'save', title: 'Hent en ny kopi nu', arrow: false, run: async () => { await api('/api/reserve', { to: 'copy' }); ui.toast('Reserven henter en ny kopi'); } })].filter(Boolean)),
    ].filter(Boolean));
  }
  ui.onView('reserve', () => loadReserve().catch(() => {}));
  window.__every(() => { if (!document.hidden && $('view-reserve').classList.contains('active')) loadReserve().catch(() => {}); }, 5000);
  setTimeout(() => loadReserve(true).catch(() => {}), 4000);

  window.__memoryNotice = (n) => {
    if (!n) return;
    let seen = 0;
    try { seen = Number(localStorage.getItem('aihub_memory')) || 0; } catch {}
    if (n.at <= seen) return;
    try { localStorage.setItem('aihub_memory', n.at); } catch { return; }
    ui.toast(n.text, false, 'Vis', () => ui.open('memory'));
  };

  // --- Om ---
  function paintAbout() {
    const v = ui.values;
    ui.draw($('about-box'), [v.version, v.host, hub?.release_url, canRenew], () => [
      el('div', 'u-about', starMark(), el('h2', '', 'AI CLI Hub'), note(`Version ${v.version?.[0] || hub?.current_version || ''}`, 'soft')),
      group('', [row({ icon: 'machines', title: 'Kører på', value: v.host?.[0] }), row({ icon: 'updates', title: 'Opdateringer', run: () => ui.open('updates') }), hub?.release_url && row({ icon: 'file', title: 'Hvad er nyt', href: hub.release_url })].filter(Boolean)),
      appRows(),
      group('Programmet til din computer', [
        row({ icon: 'save', title: 'Mac med Apple-chip', sub: 'M1 og nyere', href: '/download/mac-arm64' }),
        row({ icon: 'save', title: 'Mac med Intel', href: '/download/mac-x64' }),
        row({ icon: 'save', title: 'Windows', href: '/download/windows' }),
      ], 'Hubben i sit eget vindue. Det finder selv forbindelsen, både hjemme og ude.'),
    ]);
  }
  const starMark = window.__starMark = () => {
    const s = $('star-mark').content.firstElementChild.cloneNode(true);
    s.setAttribute('class', 'u-star');
    return s;
  };
  ui.onView('about', () => { paintAbout(); if (!hub) loadHub(false).then(paintAbout); });

  // Login gennem en anden side
  $('access-more').append(el('details', 'u-fold', el('summary', '', 'Log ind gennem en anden side'),
    note('Står hubben bag Caddy, Cloudflare eller Nginx, kan den stole på det login, du allerede har dér. Sæt disse to på hubbens container:'),
    el('pre', 'u-log', 'AI_HUB_TRUSTED_PROXY_HEADER=X-Remote-User\nAI_HUB_TRUSTED_PROXY_SECRET=<en lang hemmelig tekst>'),
    note('Står proxyen på en anden maskine, skal hubben have dens adresse:'),
    el('pre', 'u-log', 'AI_HUB_TRUSTED_PROXIES=<proxyens adresse>'),
    note('Skal hubben vises inde i en anden side, fx et dashboard, skal sidens adresse være tilladt:'),
    el('pre', 'u-log', 'AI_HUB_FRAME_ANCESTORS=https://din-side.example')));

  window.addEventListener('aihub-login', () => { for (const run of [() => loadHub(false), () => loadClis(false), loadRemote, loadAccounts]) run().catch(() => {}); });
  window.__every(() => {
    if (!document.hidden && $('view-remote').classList.contains('active')) loadRemote().catch(() => {});
  }, 15000);
})();
