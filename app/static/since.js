// "Siden sidst": én rolig linje på forsiden om det, agenterne er blevet færdige med, og en liste bag den.
// Hvad der er nyt, ved hubben (push.py). Her vises det kun, så telefon og computer altid er enige.
(() => {
  const ui = window.__ui, S = window.__chatState;
  if (!ui || !S) return;
  const working = (c) => Boolean(c.running || S.activeRuns[c.id] || S.streamingChats.has(c.id));
  const news = () => S.chats.filter((c) => c.unread && S.unreadChatIds.has(c.id) && c.id !== S.activeChatId && !working(c));

  let watchCount = window.__watchCount || 0;
  function setWatch(n) {
    const next = typeof n === 'number' ? n : 0;
    if (next === watchCount) return;
    watchCount = next;
    relist();
  }

  // Er der nyt i flere samtaler eller noget der kræver opsyn, samles det på én rolig linje på forsiden.
  function line() {
    const all = news();
    if (all.length < 2 && !watchCount) return '';
    const n = (state) => all.filter((c) => c.unread === state).length;
    const done = n('done'), asks = n('asks'), failed = n('failed');
    const parts = [done && `${done} er ${done > 1 ? 'færdige' : 'færdig'}`, asks && `${asks} venter på dig`, failed && `${failed} gik galt`].filter(Boolean);
    if (watchCount && !failed) parts.push(`${watchCount} kræver opsyn`);
    return parts.join(', ');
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

  const WATCH_GROUPS = [
    ['stalled', 'Hænger muligvis', 'ask'],
    ['paused', 'Kø på pause', 'ask'],
    ['failed', 'Gik galt', 'err'],
    ['schedule', 'Planlagte opgaver', 'err'],
    ['account', 'Konti', 'err'],
  ];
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
    const runAction = async (act) => {
      if (act.id === 'open_accounts') { me.close(); ui.open('accounts'); return; }
      if (act.id === 'open_usage') { me.close(); ui.open('usage'); return; }
      const res = await ui.api('/api/watch/action', {
        action: act.id, chat_id: act.chat_id || '', message_id: act.message_id || '', task_id: act.task_id || '',
        provider: act.provider || '', model: act.model || '', effort: act.effort || '',
      });
      if (res?.message) ui.toast(res.message);
      await load();
      relist();
    };
    const actionBar = (actions) => {
      if (!actions?.length) return null;
      return ui.el('div', 'since-acts', ...actions.map((a) => {
        const b = ui.button(a.label, async (e) => { e?.stopPropagation?.(); await runAction(a); }, { cls: 'since-act' });
        b.addEventListener('click', (e) => e.stopPropagation());
        return b;
      }));
    };
    const wrapWithActions = (n, actions) => {
      const bar = actionBar(actions);
      return bar ? ui.el('div', 'since-item', n, bar) : n;
    };
    const row = (r, dot) => {
      const n = ui.row({ dot, title: r.title === 'Ny opgave' ? 'Ny samtale' : window.__raa(r.title), sub: window.__raa(r.line), arrow: false, key: r.id, run: () => { me.close(); return openChat(r.id); } });
      const lines = n.querySelector('.u-lines'), top = ui.el('span', 'u-top');
      lines.firstChild.before(top);
      top.append(lines.children[1], ui.el('span', 'since-when', ago(r.at)));
      if (r.files) lines.append(ui.el('span', 'u-facts', r.files === 1 ? '1 fil ændret' : `${r.files} filer ændret`));
      n.title = `Svar fra ${ui.agentName(r.provider)}`;
      return wrapWithActions(n, r.actions);
    };
    const watchRow = (a, dot) => {
      const openIt = a.chat_id ? () => { me.close(); return openChat(a.chat_id); } : a.kind === 'account' ? () => { me.close(); ui.open(a.actions?.[0]?.id === 'open_usage' ? 'usage' : 'accounts'); } : null;
      const n = ui.row({ dot, title: a.title === 'Ny opgave' ? 'Ny samtale' : window.__raa(a.title), sub: window.__raa(a.line), arrow: false, key: a.key, run: openIt });
      const lines = n.querySelector('.u-lines'), top = ui.el('span', 'u-top');
      lines.firstChild.before(top);
      top.append(lines.children[1], ui.el('span', 'since-when', ago(a.at)));
      return wrapWithActions(n, a.actions);
    };
    const load = () => ui.api('/api/since').then((d) => {
      rows = d.rows || [];
      const watch = d.watch || [];
      all.hidden = !rows.length;
      const sections = [];
      for (const [kind, name, dot] of WATCH_GROUPS.slice(0, 2)) {
        const list = watch.filter((w) => w.kind === kind).map((w) => watchRow(w, dot));
        if (list.length) sections.push([name, list]);
      }
      for (const [state, name, dot] of GROUPS) {
        const list = rows.filter((r) => r.state === state).map((r) => row(r, dot));
        if (state === 'failed') list.push(...watch.filter((w) => w.kind === 'failed').map((w) => watchRow(w, dot)));
        if (list.length) sections.push([name, list]);
      }
      for (const [kind, name, dot] of WATCH_GROUPS.slice(3)) {
        const list = watch.filter((w) => w.kind === kind).map((w) => watchRow(w, dot));
        if (list.length) sections.push([name, list]);
      }
      body.replaceChildren(...(sections.length ? sections.map(([name, list]) => ui.group(name, list)) : [ui.empty('check', 'Du har set det hele.')]));
    }).catch((err) => {
      all.hidden = true;
      body.replaceChildren(ui.empty('info', err.message, ui.button('Prøv igen', load)));
    });
    all.hidden = true;
    return load();
  }

  window.__since = { line, word, shown, open, setWatch };
  relist();
})();
