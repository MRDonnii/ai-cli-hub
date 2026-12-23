// Forbrug: hvor meget plads der er hos hver konto, og hvor der er mest lige nu.
(() => {
  const ui = window.__ui;
  const { $, el, row, group } = ui;
  const box = $('usage-box');

  window.__startChatWithProvider = (provider) => {
    if (window.__mobile) window.__mobile.newChat();
    else document.querySelector('.nav-item[data-view="chat"]').click();
    setTimeout(() => {
      const sel = $('chat-provider');
      sel.value = provider;
      sel.dispatchEvent(new Event('change'));
      if (!ui.phone.matches) $('chat-input').focus();
    }, 120);
  };

  const live = (s) => s.status === 'ok' && s.windows.length;
  const login = (s) => ui.button('Log ind', () => window.__loginAccount(s.id), { name: ui.shortAgent(s.name) });

  function account(s) {
    return el('section', 'u-card use-card',
      el('div', 'use-head', el('h2', '', ui.shortAgent(s.name)), el('span', '', live(s) ? s.plan : '')),
      ...(live(s) ? s.windows.map(ui.quota) : [ui.note(s.status === 'ok' ? 'Der er ikke kommet tal endnu.' : s.error || 'Kontoen er ikke logget ind.', 'soft'), s.status !== 'ok' && el('div', 'u-btns', login(s))]));
  }
  const tokens = (n) => (n >= 1e6 ? `${(n / 1e6).toFixed(1).replace('.', ',')} mio.` : n.toLocaleString('da-DK'));

  function paint(d) {
    const all = [...(d.subscriptions || [])].sort((a, b) => Boolean(live(b)) - Boolean(live(a))), best = d.recommended;
    const top = all.find((s) => live(s));
    ui.setValue('usage', top ? `${Math.round(Math.max(...top.windows.map((w) => w.used_percent)))} % brugt` : '');
    // Oversigten: den bjælke, der er tættest på at være fuld, for hver konto
    ui.draw($('dash-usage'), all, () => group('Forbrug', all.map((s) => {
      const w = live(s) && s.windows.reduce((a, b) => (b.used_percent > a.used_percent ? b : a));
      return row({ title: ui.shortAgent(s.name), value: w ? `${Math.round(w.used_percent)} % brugt` : 'Log ind', bar: w && ui.bar(w.used_percent), run: () => (w ? ui.open('usage') : window.__loginAccount(s.id)) });
    })));
    const ls = d.local_stats;
    ui.draw(box, [all, best, ls, new Date().toDateString()], () => [
      best && el('div', 'use-best', el('p', 'u-lead', `Der er bedst plads hos ${ui.shortAgent(best.name)} lige nu.`),
        el('div', 'u-btns', ui.button('Start en samtale', () => window.__startChatWithProvider(best.chat_provider), { cls: 'lead' }))),
      !best && all.length && el('p', 'u-lead', all.some(live) ? 'Der er ikke meget plads tilbage nogen steder.' : 'Log ind på en konto, så kan du se, hvor meget plads der er.'),
      el('div', 'use-grid', ...all.map(account)),
      ls && group('Brugt her i hubben', [
        row({ title: 'Samtaler', value: ls.total_chats.toLocaleString('da-DK') }),
        row({ title: 'Beskeder', value: ls.total_messages.toLocaleString('da-DK') }),
        ...Object.entries(ls.by_provider || {}).map(([id, st]) => row({ title: ui.agentName(id), sub: `${tokens(st.input_tokens || 0)} ordstykker læst, ${tokens(st.output_tokens || 0)} skrevet`, value: `${st.turns.toLocaleString('da-DK')} svar` })),
      ]),
    ]);
  }

  async function load(force) {
    paint(await ui.api(`/api/usage?refresh=${force ? 'true' : 'false'}`));
  }
  const quiet = () => load(false).catch((e) => { if (!box.childElementCount) box.replaceChildren(ui.note(e.message, 'bad')); });
  ui.head('usage', () => ({ actions: [ui.round('Hent igen', 'refresh', () => load(true))] }));
  for (const name of ['usage', 'dashboard']) ui.onView(name, quiet);
  window.addEventListener('aihub-login', quiet);
  box.append(ui.loading());
})();
