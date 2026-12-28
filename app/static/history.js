// Alle samtaler: også dem, der er ført i terminalen eller i Claude-appen. Tryk på en for at fortsætte den her.
(() => {
  const ui = window.__ui;
  const { $, api, el, row, group } = ui;
  const sources = () => ['all', ...Object.keys(counts).filter((id) => id !== 'all' && (counts[id] || id === source))].map((id) => [id, id === 'all' ? 'Alle' : ui.agentName(id)]);
  let source = 'all', find = '', counts = {}, items = [], asked = 0;

  const chips = el('div', 'u-chips'), listBox = el('div', '');
  chips.setAttribute('role', 'group');
  chips.setAttribute('aria-label', 'Vis samtaler fra');
  const importBtn = ui.button('Importér chats eller eksportfil', () => window.__importer?.open(), { cls: 'full', icon: 'plus' });
  const more = ui.button('Læg de 20 nyeste ind i hubben', async () => {
    const r = await api('/api/history/import-recent', { source, limit: 20 });
    ui.toast(`${r.imported} ${r.imported === 1 ? 'samtale er' : 'samtaler er'} lagt ind.${r.skipped ? ` ${r.skipped} var her i forvejen.` : ''}`);
    const { chats = [] } = await api('/api/chats');
    if ($('nav-chat-count')) $('nav-chat-count').textContent = chats.length;
  }, { cls: 'full' });
  $('history-box').append(ui.search('Søg i alle samtaler', (q) => { find = q; load().catch(failed); }), chips, importBtn, listBox, more);
  listBox.append(ui.loading());

  async function resume(it) {
    if (it.chat_id) {
      if (window.__mobile && ui.phone.matches) return window.__mobile.openChat(it.chat_id);
      document.querySelector('.nav-item[data-view="chat"]').click();
      setTimeout(() => window.__openChat(it.chat_id), 80);
      return;
    }
    const { chat } = await api('/api/history/import', { uid: it.uid });
    if (window.__mobile && ui.phone.matches) return window.__mobile.openChat(chat.id);
    document.querySelector('.nav-item[data-view="chat"]').click();
    setTimeout(() => window.__openChat(chat.id), 80);
  }

  function dayName(it) {
    if (!it.updated_at) return 'Uden dato';
    const gap = -ui.dayGap(new Date(it.updated_at * 1000));
    return gap <= 0 ? 'I dag' : gap === 1 ? 'I går' : gap < 7 ? 'Seneste uge' : gap < 31 ? 'Seneste måned' : 'Tidligere';
  }
  // Dagen står over rækkerne, så her er klokkeslættet nok i dag og i går
  function whenShort(ts) {
    if (!ts) return '';
    const d = new Date(ts * 1000), gap = -ui.dayGap(d);
    return gap < 2 ? ui.clock(d) : gap < 7 ? d.toLocaleDateString('da-DK', { weekday: 'long' }) : d.toLocaleDateString('da-DK', { day: 'numeric', month: 'short' });
  }
  function paint() {
    further.hidden = !rest || !items.length;
    ui.draw(chips, [source, counts, sources()], () => sources().map(([id, name]) => {
      const b = el('button', '', name);
      b.type = 'button';
      b.setAttribute('aria-pressed', String(id === source));
      b.title = `${counts[id] || 0} samtaler`;
      b.addEventListener('click', () => { source = id; paint(); load().catch(failed); });
      return b;
    }));
    more.hidden = !items.length || Boolean(find);
    ui.draw(listBox, [find, items], () => {
      if (!items.length) return ui.empty('history', find ? 'Ingen samtaler passer på det, du har skrevet.' : 'Her kommer dine samtaler, også dem fra terminalen.', !find && source === 'all' && ui.button('Start en samtale', () => (window.__mobile && ui.phone.matches ? window.__mobile.newChat() : $('chat-new-btn').click()), { cls: 'lead' }));
      const days = new Map();
      items.forEach((it) => days.set(dayName(it), [...(days.get(dayName(it)) || []), it]));
      return [...days].map(([name, list]) => group(name, list.map((it) => row({
        color: it.color, title: window.__raa(it.title), sub: [ui.shortAgent(it.provider_label), ui.folderName(it.cwd)].filter(Boolean).join(' · '),
        value: whenShort(it.updated_at), arrow: false, run: () => resume(it),
      }))));
    });
  }

  let most = 100, rest = false; // der hentes 100 ad gangen, og hubben giver højst 300
  const further = ui.button('Vis flere', async () => { most = Math.min(300, most + 100); try { await load(); } catch (e) { ui.toast(e.message, true); } }, { cls: 'full quiet' });
  further.hidden = true;
  listBox.after(further);
  async function load(refresh = false) {
    const mine = ++asked;
    const d = await api(`/api/history?${new URLSearchParams({ source, q: find, limit: String(most), refresh: String(refresh) })}`);
    if (mine !== asked) return; // der er søgt på noget andet imens
    counts = d.counts || {};
    items = d.items || [];
    rest = items.length < Math.min(300, d.total_filtered || 0);
    if ($('nav-hist-count')) $('nav-hist-count').textContent = counts.all || 0;
    paint();
  }
  const failed = (e) => { ui.draw(listBox, `fejl${e.message}`, () => ui.note(e.message, 'bad')); };
  ui.head('history', () => ({ actions: [ui.round('Importér chats', 'plus', () => window.__importer?.open()), ui.round('Hent igen', 'refresh', () => load(true))] }));
  ui.onView('history', () => load().catch(failed));
  window.addEventListener('aihub-login', () => load().catch(() => {}));
})();
