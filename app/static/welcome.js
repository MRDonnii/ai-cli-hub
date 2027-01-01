// Den første tid på en ny hub: velkomsten i højst tre trin, login når der mangler en agent, og forslag på forsiden.
(() => {
  const ui = window.__ui;
  const { $, api, el, note, row, phone } = ui;
  const root = document.documentElement;
  const AGENTS = [['claude', 'Claude', '#d97757', 'Din konto fra claude.ai'], ['codex', 'ChatGPT', '#10a37f', 'Din konto fra chatgpt.com'], ['agy', 'Gemini', '#6a9bcc', 'Din Google-konto'], ['grok', 'Grok', '#f59e0b', 'Din xAI / X-konto eller API-nøgle']];
  const chats = () => window.__chatState?.chats || [];
  const online = () => (window.__chatState?.catalog?.providers || []).filter((p) => p.id !== 'auto' && p.connected);
  const onHomeScreen = () => navigator.standalone === true || matchMedia('(display-mode:standalone)').matches || /Electron/i.test(navigator.userAgent);
  const accounts = async () => (await api('/api/accounts')).accounts || [];

  const mine = (state, family) => state.filter((a) => a.cli === family && a.listed);
  const isIn = (state, family) => mine(state, family).some((a) => a.logged_in);
  // De tre agenter som rækker. En, der er klar, får et flueben.
  function agentList(state) {
    return ui.list(...AGENTS.map(([id, name, color, sub]) => {
      const ok = isIn(state, id), had = mine(state, id)[0];
      const r = row({ color, title: name, sub: ok ? 'Klar til brug' : sub, value: ok ? ' ' : 'Log ind', arrow: false, run: ok ? undefined : () => (had ? window.__loginAccount(had.id) : window.__addAccount(id)) });
      if (ok) r.querySelector('.u-v').replaceChildren(ui.icon('check'));
      r.classList.toggle('wl-ok', Boolean(ok));
      return r;
    }));
  }

  // --- Velkomsten ---
  let shell = null; // den åbne velkomst
  const isApple = /iPhone|iPad|iPod/.test(navigator.userAgent) || (/Mac/.test(navigator.userAgent) && navigator.maxTouchPoints > 1);
  let install = null;
  window.addEventListener('beforeinstallprompt', (e) => { e.preventDefault(); install = e; });

  const STEPS = {
    agents: { title: 'Hvem vil du arbejde med?', text: 'Log ind med en konto, du allerede har. Én er nok, og du kan altid tilføje flere.', make: agentsStep },
    password: { title: 'Vælg din egen adgangskode', text: 'Hubben bruger stadig den kode, den blev sat op med. Med din egen er det kun dig, der kan komme ind.', make: passwordStep },
    tests: { title: 'Vil du have en Windows eller Linux at prøve ting af i?', text: 'Så kan dine agenter teste i et rigtigt system uden at røre din computer. Det kører kun, når det bliver brugt.', make: testsStep },
    phone: { title: 'Læg den på din telefon', text: 'Så åbner den som en rigtig app.', make: phoneStep },
  };

  function welcome(me) {
    if (shell) return;
    const all = Object.keys(STEPS);
    const names = all.filter((n) => n !== 'tests' && (n !== 'password' || me.first_password) && (n !== 'phone' || !onHomeScreen()));
    let at = Math.max(0, names.findIndex((n) => all.indexOf(n) >= all.indexOf(me.welcome_step)));
    if (me.welcome_step && !names.some((n) => all.indexOf(n) >= all.indexOf(me.welcome_step))) return finish();

    const dots = el('div', 'wl-dots', names.map(() => el('i', '')));
    const back = ui.round('Tilbage', 'back', () => show(at - 1));
    const skip = ui.button('Spring over', finish, { cls: 'quiet' });
    const page = el('div', 'wl-page');
    shell = el('section', '', el('header', 'wl-top', back, dots, skip), page);
    shell.id = 'welcome';
    shell.setAttribute('aria-label', 'Velkommen');
    document.body.append(shell);
    $('app-shell').inert = true;
    show(at, true);
    // Kan der laves testmaskiner her, kommer det som et ekstra trin til sidst.
    window.__testSetup?.load().then((o) => {
      if (!shell || !o?.possible) return;
      names.push('tests');
      dots.append(el('i', ''));
      dots.hidden = false;
      dots.setAttribute('aria-label', `Trin ${at + 1} af ${names.length}`);
    }).catch(() => {});

    function show(i, first) {
      if (i >= names.length) return finish();
      const forward = i >= at;
      at = i;
      const { title, text, make } = STEPS[names[i]];
      const head = el('h1', '', title);
      head.tabIndex = -1;
      [...dots.children].forEach((d, n) => d.classList.toggle('on', n === i));
      dots.setAttribute('role', 'img');
      dots.setAttribute('aria-label', `Trin ${i + 1} af ${names.length}`);
      dots.hidden = names.length < 2;
      back.style.visibility = i ? '' : 'hidden';
      // En kode, der er skiftet, skal man ikke kunne bladre tilbage til.
      const next = () => {
        if (names[i] !== 'password' || me.first_password) return show(i + 1);
        names.splice(i, 1);
        dots.lastChild.remove();
        show(i);
      };
      page.replaceChildren(el('div', 'wl-in', first && window.__starMark(), head, el('p', 'wl-lead', text), ...make(next, me)));
      page.scrollTop = 0;
      head.focus({ preventScroll: true });
      if (!first && !ui.calm.matches) page.firstChild.animate([{ opacity: 0, transform: `translateX(${forward ? 28 : -28}px)` }, { opacity: 1, transform: 'none' }], { duration: 260, easing: 'cubic-bezier(.32,.72,0,1)' });
      api('/api/welcome', { state: 'open', step: names[i] }, 'PUT').catch(() => {});
    }
  }
  function finish() {
    delete window.__me.change;
    api('/api/welcome', { state: 'done' }, 'PUT').catch(() => {});
    $('app-shell').inert = false;
    paintHome();
    const gone = shell;
    shell = null;
    if (!gone) return;
    if (ui.calm.matches) return gone.remove();
    gone.classList.add('out');
    setTimeout(() => gone.remove(), 260);
  }

  function agentsStep(next) {
    const box = el('div', 'wl-agents', ui.loading());
    const go = ui.button('Gør det senere', next, { cls: 'full' });
    const paint = async () => {
      const state = await accounts();
      const ready = AGENTS.some(([id]) => isIn(state, id));
      ui.draw(box, state.map((a) => [a.id, a.logged_in]), () => agentList(state));
      go.lastChild.textContent = ready ? 'Fortsæt' : 'Gør det senere';
      go.classList.toggle('lead', ready);
    };
    const again = () => (box.isConnected ? paint().catch(() => {}) : window.removeEventListener('aihub-account', again));
    window.addEventListener('aihub-account', again);
    paint().catch((e) => box.replaceChildren(note(e.message, 'bad')));
    return [box, el('div', 'wl-foot', go)];
  }

  function passwordStep(next, me) {
    const user = ui.field('Brugernavn', { name: 'username', autocomplete: 'username', value: me.local_username, readOnly: true });
    const old = ui.field('Koden, du har nu', { type: 'password', name: 'current', autocomplete: 'current-password' });
    const fresh = ui.field('Din nye kode', { type: 'password', name: 'new', autocomplete: 'new-password', enterKeyHint: 'go' }, 'Mindst 8 tegn.');
    // Har man lige skrevet den, skal man ikke gøre det igen. Brugernavnet står der for adgangskode-huskerens skyld.
    user.box.classList.add('wl-away');
    old.box.hidden = Boolean(me.change);
    const said = el('p', 'u-msg bad');
    said.setAttribute('role', 'alert');
    const save = el('button', 'u-btn lead full', 'Gem koden');
    save.type = 'submit';
    const form = el('form', 'u-form', el('div', 'u-fields', user.box, old.box, fresh.box), said, el('div', 'wl-foot', save, ui.button('Gør det senere', next, { cls: 'quiet full' })));
    form.noValidate = true;
    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      const wrong = (text, field) => { said.textContent = text; field.focus(); };
      if (!me.change && !old.value) return wrong('Skriv også koden, du har nu.', old);
      if (fresh.value.length < 8) return wrong('Den nye kode skal være på mindst 8 tegn.', fresh);
      if (!me.change && fresh.value === old.value) return wrong('Vælg en anden kode end den, du har nu.', fresh);
      let wait = 0;
      said.textContent = '';
      save.disabled = true;
      try {
        if (me.change) await me.change(fresh.value); else await api('/api/auth/password', { current_password: old.value, new_password: fresh.value });
        // Alle bliver logget ud, når koden skifter. Her logges der ind igen med det samme, medmindre en proxy eller Tailscale lukker en ind.
        if (!(await api('/api/auth/me')).authenticated) await api('/api/auth/login', { username: me.local_username, password: fresh.value });
        me.first_password = false;
        delete me.change;
        window.dispatchEvent(new CustomEvent('aihub-password'));
        next();
      } catch (err) {
        delete me.change;
        old.box.hidden = false;
        wrong(err.message, fresh);
        wait = err.wait;
      } finally { save.disabled = false; ui.pause(save, wait); }
    });
    return [form];
  }

  function testsStep(next) {
    const box = el('div', 'wl-agents'), go = ui.button('Ikke nu', next, { cls: 'full' }), asked = new Set();
    const paint = () => box.replaceChildren(ui.list(...window.__testSetup.rows().map((x) => {
      const ok = asked.has(x.family);
      const r = row({ icon: 'screen', title: x.name, sub: ok ? 'Bliver installeret' : `Fylder ${x.size}`, value: ok ? ' ' : 'Installer', arrow: false,
        run: ok ? undefined : () => window.__testSetup.install(x, () => { asked.add(x.family); go.lastChild.textContent = 'Færdig'; go.classList.add('lead'); paint(); }) });
      if (ok) { r.querySelector('.u-v').replaceChildren(ui.icon('check')); r.classList.add('wl-ok'); }
      return r;
    })));
    paint();
    return [box, note('Du kan også altid gøre det senere under Maskiner.', 'soft'), el('div', 'wl-foot', go)];
  }

  function phoneStep(next) {
    const mark = (name) => el('b', 'wl-key', ui.icon(name));
    const how = {
      iPhone: [['Åbn hubben i Safari, og tryk på ', mark('share'), ' (nogle gange under ', mark('more'), ').'], ['Vælg ', el('b', '', 'Føj til hjemmeskærm'), '.'], ['Tryk på ', el('b', '', 'Tilføj'), '. Log ind én gang til, når du åbner den.']],
      Android: [['Åbn hubben i Chrome, og tryk på ', mark('dots'), ' øverst.'], ['Vælg ', el('b', '', 'Føj til startskærm'), ' eller ', el('b', '', 'Installer app'), '.'], ['Tryk på ', el('b', '', 'Installer'), '.']],
    };
    const list = el('div', 'wl-how'), kinds = el('div', 'wl-kinds');
    const pick = (kind) => {
      [...kinds.children].forEach((b) => b.setAttribute('aria-pressed', String(b.textContent === kind)));
      list.replaceChildren(el('ol', 'u-steps', how[kind].map((parts) => el('li', '', el('p', 'u-note', parts)))));
    };
    for (const kind of Object.keys(how)) {
      const b = el('button', '', kind);
      b.type = 'button';
      b.addEventListener('click', () => pick(kind));
      kinds.append(b);
    }
    pick(/Android/.test(navigator.userAgent) ? 'Android' : 'iPhone');
    kinds.hidden = phone.matches && (isApple || /Android/.test(navigator.userAgent));
    // Fra computeren skal adressen med over på telefonen
    const local = /^(localhost|127\.|\[::1\])/.test(location.host);
    const address = !phone.matches && !local && row({ icon: 'link', title: location.origin.replace(/^https?:\/\//, ''), sub: 'Skriv adressen i telefonens browser', value: 'Kopiér', arrow: false, run: async () => {
      await window.__story.copyText(location.origin).catch(() => { throw new Error('Adressen kunne ikke kopieres. Skriv den af i stedet.'); });
      ui.toast('Adressen er kopieret.');
    } });
    const now = install && ui.button('Installer nu', async () => { install.prompt(); if ((await install.userChoice).outcome === 'accepted') next(); install = null; }, { cls: 'lead full' });
    return [kinds, address && ui.list(address), list, el('div', 'wl-foot', now, ui.button('Færdig', next, { cls: now ? 'quiet full' : 'lead full' }))];
  }

  // --- Skriver man, før nogen kan svare ---
  window.__needLogin = async (pick = 'auto') => {
    const text = $('chat-input').value.trim();
    const p = window.__chatState.catalog.providers.find((x) => x.id === pick);
    const name = p && p.id !== 'auto' ? ui.agentName(p.id) : '';
    const others = online();
    const kept = text ? ' Din besked bliver stående, så du bare kan sende den bagefter.' : '';
    const box = el('div', 'wl-agents', ui.loading());
    const body = el('div', '', note((others.length && name ? `${name} er ikke logget ind.` : 'Log ind på en af dem, så er du i gang.') + kept), box,
      others.length > 0 && ui.group('Eller brug en, der er klar', others.map((o) => row({ icon: 'check', title: ui.agentName(o.id), arrow: false, run: () => { choose(o.id); sheet.close(); } }))));
    const sheet = ui.sheet({ title: others.length && name ? 'Log ind først' : 'Hvem skal svare?', body });
    const done = () => { sheet.close(); if (text) $('chat-input').focus(); };
    window.addEventListener('aihub-account', done, { once: true });
    const state = await accounts();
    box.replaceChildren(agentList(state));
  };
  function choose(id) {
    const sel = $('chat-provider');
    sel.value = id;
    sel.dispatchEvent(new Event('change', { bubbles: true }));
    $('chat-input').focus();
  }

  // --- Forsiden, til den første samtale er begyndt ---
  const IDEAS = [
    ['skills', 'Vis mig, hvad du kan', 'Hvad kan du hjælpe mig med? Giv mig tre konkrete eksempler, jeg kan prøve med det samme.'],
    ['screen', 'Lav en lille side', 'Lav en enkel side med en ugeplan, hvor jeg selv kan skrive i felterne, og vis mig den.'],
    ['edit', 'Planlæg ugens aftensmad', 'Lav en plan for ugens aftensmad til to voksne og to børn, og skriv en indkøbsliste.'],
  ];
  function starter(ic, text, run) {
    const b = el('button', '', ui.icon(ic), el('span', '', text));
    b.type = 'button';
    b.addEventListener('click', run);
    return b;
  }
  function write(text) {
    const input = $('chat-input');
    input.value = text = window.__t(text);
    input.dispatchEvent(new Event('input', { bubbles: true }));
    input.focus();
    input.setSelectionRange(text.length, text.length);
  }
  const spots = [];
  for (const [at, how] of [[document.querySelector('#mb-home .mb-hello'), 'append'], [document.querySelector('.sh-starters'), 'after']]) {
    if (!at) continue;
    const spot = el('div', `wl-home${how === 'after' ? ' sh-starters' : ''}`);
    at[how](spot);
    spots.push(spot);
  }
  let loaded = false;
  function paintHome() {
    const known = loaded && window.__chatState?.catalog?.providers?.length;
    const fresh = known && !chats().some((c) => c.message_count || c.running);
    const what = !known ? '' : !online().length ? 'login' : fresh ? 'ideas' : '';
    root.classList.toggle('wl-new', Boolean(what));
    for (const spot of spots) {
      ui.draw(spot, what || 'intet', () => (what === 'login' ? [starter('key', 'Log ind for at komme i gang', () => window.__needLogin())]
        : what ? IDEAS.map(([ic, text, prompt]) => starter(ic, text, () => write(prompt))) : []));
    }
  }
  // Listen over samtaler tegnes om, hver gang samtaler eller agenter er hentet
  new MutationObserver(() => { loaded = true; paintHome(); }).observe($('chat-thread-list'), { childList: true });
  for (const name of ['aihub-account', 'aihub-accounts', 'aihub-catalog']) window.addEventListener(name, paintHome);
  const begin = () => { if (window.__me?.welcome) welcome(window.__me); };
  window.addEventListener('aihub-login', begin);
  begin();
})();
