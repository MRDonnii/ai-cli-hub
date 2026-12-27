// Forbrug: hvor meget plads der er hos hver konto, og hvor der er mest lige nu.
(() => {
  const ui = window.__ui;
  const { $, el, row, group } = ui;
  const box = $('usage-box');

  window.__startChatWithProvider = (provider) => {
    if (window.__mobile) window.__mobile.newChat();
    else document.querySelector('.nav-item[data-view="chat"]').click();
    // Modelvalget fyldes først, når samtalen er klar, så der ventes på det i stedet for et fast tidsrum.
    const pick = (tries) => {
      const sel = $('chat-provider');
      if (![...sel.options].some((o) => o.value === provider)) { if (tries < 40) setTimeout(() => pick(tries + 1), 100); return; }
      sel.value = provider;
      sel.dispatchEvent(new Event('change'));
      if (!ui.phone.matches) $('chat-input').focus();
    };
    setTimeout(() => pick(0), 120);
  };

  const live = (s) => s.status === 'ok' && (s.windows.length || s.resets?.available > 0);
  const account = (s) => el('section', 'u-card use-card',
    el('div', 'use-head', el('h2', '', ui.shortAgent(s.name)), el('span', '', s.plan)), ...s.windows.map(ui.quota), ui.resets(s), ui.stale(s));
  // Konti uden tal er stille rækker. Kun det, der kan gøres noget ved, har en knap.
  function silent(s) {
    const why = s.status === 'ok' ? 'Der er ikke kommet tal endnu' : /^(Ikke logget ind|Kontoen er ikke logget ind\.?)$/.test(s.error || '') ? '' : s.error;
    const r = row({ title: ui.shortAgent(s.name), sub: why, wrap: true });
    if (!['ok', 'error'].includes(s.status)) r.append(ui.button('Log ind', () => window.__loginAccount(s.id), { name: ui.shortAgent(s.name) }));
    return r;
  }
  const tokens = (n) => (n >= 1e6 ? `${(n / 1e6).toFixed(1).replace('.', ',')} mio.` : n.toLocaleString('da-DK'));

  function paint(d) {
    const all = [...(d.subscriptions || [])].sort((a, b) => Boolean(live(b)) - Boolean(live(a))), best = d.recommended;
    const shown = all.filter(live), rest = all.filter((s) => !live(s));
    const top = all.find((s) => s.status === 'ok' && s.windows.length);
    ui.setValue('usage', top ? `${Math.round(Math.max(...top.windows.map((w) => w.used_percent)))} % brugt` : '');
    // Oversigten: den bjælke, der er tættest på at være fuld, for hver konto
    ui.draw($('dash-usage'), all, () => group('Forbrug', !all.length ? [row({ title: 'Ingen konti endnu', value: 'Log ind', run: () => window.__needLogin() })] : all.map((s) => {
      const w = live(s) && s.windows.length && s.windows.reduce((a, b) => (b.used_percent > a.used_percent ? b : a));
      const avail = s.resets?.available || 0;
      return row({
        title: ui.shortAgent(s.name),
        sub: avail > 0 ? (avail === 1 ? '1 gemt nulstilling klar' : `${avail} gemte nulstillinger klar`) : undefined,
        value: w ? `${Math.round(w.used_percent)} % brugt` : s.status === 'error' ? 'Ingen tal lige nu' : s.status === 'ok' ? 'Klar' : 'Log ind',
        bar: w && ui.bar(w.used_percent),
        run: () => (w || s.status === 'error' || s.status === 'ok' ? ui.open('usage') : window.__loginAccount(s.id)),
      });
    })));
    const ls = d.local_stats;
    ui.draw(box, [all, best, ls, new Date().toDateString(), Boolean(window.__modeller), (window.__chatState?.catalog?.providers || []).length], () => (all.every((s) => s.status === 'logged_out') ? ui.empty('meter', 'Her kan du se, hvor meget du har brugt hos hver agent, og hvor meget der er tilbage.', ui.button('Log ind', () => window.__needLogin(), { cls: 'lead' })) : [
      best && el('div', 'use-best', el('p', 'u-lead', `Der er bedst plads hos ${ui.shortAgent(best.name)} lige nu.`),
        el('div', 'u-btns', ui.button('Start en samtale', () => window.__startChatWithProvider(best.chat_provider), { cls: 'lead' }))),
      !best && all.length && (shown.length ? el('p', 'u-lead', 'Der er ikke meget plads tilbage nogen steder.') : ui.note('Log ind på en konto, så kan du se, hvor meget plads der er.', 'soft')),
      shown.length && el('div', 'use-grid', ...shown.map(account)),
      rest.length && group(rest.some((s) => s.status === 'ok') ? 'Konti uden tal' : 'Ikke logget ind', rest.map(silent)),
      window.__modeller?.section(d),
      ls && group('Brugt her i hubben', [
        row({ title: 'Samtaler', value: ls.total_chats.toLocaleString('da-DK') }),
        row({ title: 'Beskeder', value: ls.total_messages.toLocaleString('da-DK') }),
        ...Object.entries(ls.by_provider || {}).map(([id, st]) => row({ title: ui.agentName(id), sub: `${tokens(st.input_tokens || 0)} ordstykker læst, ${tokens(st.output_tokens || 0)} skrevet`, value: `${st.turns.toLocaleString('da-DK')} svar` })),
      ]),
    ]));
  }

  async function load(force) {
    paint(await ui.api(`/api/usage?refresh=${force ? 'true' : 'false'}`));
  }
  const quiet = () => load(false).catch((e) => { if (!box.childElementCount || box.querySelector('.u-bones')) box.replaceChildren(ui.note(e.message, 'bad')); });
  ui.head('usage', () => ({ actions: [ui.round('Hent igen', 'refresh', () => load(true))] }));
  for (const name of ['usage', 'dashboard']) ui.onView(name, quiet);
  window.addEventListener('aihub-login', quiet);
  window.addEventListener('aihub-usage', (e) => paint(e.detail));
  window.addEventListener('aihub-account', () => load(true).catch(() => {}));
  box.append(ui.loading());
})();
