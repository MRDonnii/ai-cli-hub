// "Siden sidst": én rolig linje på forsiden om det, agenterne er blevet færdige med, og en liste bag den.
// Hvad der er nyt, ved hubben (push.py). Her vises det kun, så telefon og computer altid er enige.
(() => {
  const ui = window.__ui, S = window.__chatState;
  if (!ui || !S) return;
  const working = (c) => Boolean(c.running || S.activeRuns[c.id] || S.streamingChats.has(c.id));
  const news = () => S.chats.filter((c) => c.unread && S.unreadChatIds.has(c.id) && c.id !== S.activeChatId && !working(c));

  // Er der kun nyt i én samtale, siger forsidens almindelige linje det, og et tryk går lige til svaret.
  function line() {
    const all = news();
    if (all.length < 2) return '';
    const n = (state) => all.filter((c) => c.unread === state).length;
    const done = n('done'), asks = n('asks'), failed = n('failed');
    return [done && `${done} er ${done > 1 ? 'færdige' : 'færdig'}`, asks && `${asks} venter på dig`, failed && `${failed} gik galt`].filter(Boolean).join(', ');
  }
  const word = (c) => ({ asks: 'venter på dig', failed: 'gik galt' }[c.unread] || 'nyt svar');
  // Står linjen på skærmen lige nu?
  const shown = () => Boolean(line()) && (ui.phone.matches && window.__mobile
    ? document.documentElement.dataset.mb === 'home' : Boolean(document.querySelector('.sh-starters .since-line')?.offsetParent));

  function ago(sec) {
    const min = Math.floor((Date.now() / 1000 - sec) / 60), d = new Date(sec * 1000), gap = -ui.dayGap(d);
    if (min < 1) return 'nu';
    if (min < 60) return `${min} min.`;
    if (!gap) return `${Math.floor(min / 60)} t.`;
    return gap === 1 ? 'i går' : d.toLocaleDateString('da-DK', gap < 7 ? { weekday: 'long' } : { day: 'numeric', month: 'short' });
  }
  function openChat(id) {
    if (ui.phone.matches && window.__mobile) return window.__mobile.openChat(id);
    document.querySelector('.nav-item[data-view="chat"]')?.click();
    return window.__openChat(id);
  }
  function relist() {
    window.__renderThreads?.();
    window.__paintShell?.();
    window.__mobile?.repaint();
  }

  const GROUPS = [['asks', 'Venter på dig', 'ask'], ['failed', 'Gik galt', 'err'], ['done', 'Færdige', 'new']];
  function open() {
    const body = ui.el('div', 'since', ui.loading());
    let rows = [];
    const all = ui.button('Markér alt som set', async () => {
      const { left } = await ui.api('/api/since/seen', { seen: Object.fromEntries(rows.map((r) => [r.id, r.upto])) });
      for (const r of rows) if (!left.includes(r.id)) S.unreadChatIds.delete(r.id);
      me.close();
      relist();
    }, { cls: 'full' });
    const me = ui.sheet({ title: 'Siden sidst', body, foot: all });
    const row = (r, dot) => {
      const n = ui.row({ dot, title: r.title === 'Ny opgave' ? 'Ny samtale' : window.__raa(r.title), sub: window.__raa(r.line), arrow: false, key: r.id, run: () => { me.close(); return openChat(r.id); } });
      const lines = n.querySelector('.u-lines'), top = ui.el('span', 'u-top');
      lines.firstChild.before(top);
      top.append(lines.children[1], ui.el('span', 'since-when', ago(r.at)));
      if (r.files) lines.append(ui.el('span', 'u-facts', r.files === 1 ? '1 fil ændret' : `${r.files} filer ændret`));
      n.title = `Svar fra ${ui.agentName(r.provider)}`;
      return n;
    };
    const load = () => ui.api('/api/since').then((d) => {
      rows = d.rows;
      all.hidden = !rows.length;
      const groups = GROUPS.map(([state, name, dot]) => [name, rows.filter((r) => r.state === state).map((r) => row(r, dot))]).filter(([, list]) => list.length);
      body.replaceChildren(...(groups.length ? groups.map(([name, list]) => ui.group(name, list)) : [ui.empty('check', 'Du har set det hele.')]));
    }).catch((err) => {
      all.hidden = true;
      body.replaceChildren(ui.empty('info', err.message, ui.button('Prøv igen', load)));
    });
    all.hidden = true;
    return load();
  }

  window.__since = { line, word, shown, open };
  relist();
})();
