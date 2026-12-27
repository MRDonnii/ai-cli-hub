// Assistenten (Opsyn) på Oversigten: altid synlig. Viser, om alt er roligt, eller hvad der fejler/hænger, med knapper til at rette det.
(() => {
  const ui = window.__ui, S = window.__chatState;
  const box = document.getElementById('dash-box');
  if (!ui || !S || !box) return;
  const { el } = ui;
  const host = el('div', 'as-host');
  box.prepend(host);
  const running = (c) => Boolean(c.running || S.activeRuns?.[c.id] || S.streamingChats?.has(c.id));
  let alerts = [], failedLoad = false;

  async function act(a) {
    if (a.id === 'open_accounts') return ui.open('accounts');
    if (a.id === 'open_usage') return ui.open('usage');
    const res = await ui.api('/api/watch/action', {
      action: a.id, chat_id: a.chat_id || '', message_id: a.message_id || '', task_id: a.task_id || '',
      provider: a.provider || '', model: a.model || '', effort: a.effort || '',
    });
    if (res?.message) ui.toast(res.message);
    await load();
  }
  const rowFor = (a) => {
    const title = a.title && a.title !== 'Ny opgave' ? window.__raa(a.title) : 'Ny samtale';
    const r = ui.row({ dot: a.kind === 'stalled' || a.kind === 'paused' ? 'warn' : 'err', title, sub: window.__raa(a.line), wrap: true, run: a.chat_id ? () => (window.__mobile ? window.__mobile.openChat(a.chat_id) : (document.querySelector('.nav-item[data-view="chat"]')?.click(), window.__openChat?.(a.chat_id))) : undefined });
    if (!a.actions?.length) return r;
    return el('div', 'as-item', r, el('div', 'since-acts', ...a.actions.map((x) => ui.button(x.label, () => act(x), { cls: 'since-act' }))));
  };
  function paint() {
    const n = (S.chats || []).filter(running).length;
    const calm = failedLoad ? 'Assistenten kunne ikke tjekke lige nu' : alerts.length ? `${alerts.length} ting kræver din opmærksomhed` : n ? `Alt er roligt. Jeg følger ${n} ${n === 1 ? 'samtale' : 'samtaler'}, der arbejder.` : 'Alt er roligt. Der er intet, der kræver dig.';
    const g = ui.group('Assistent', [
      ui.row({ dot: failedLoad ? 'warn' : alerts.length ? 'err' : 'ok', title: calm, sub: alerts.length ? '' : 'Jeg holder øje med hængere, fejl, opgaver i kø og planlagte kørsler uden at bruge tokens.', wrap: true }),
      ...alerts.map(rowFor),
    ]);
    ui.draw(host, [alerts, n, failedLoad], () => g);
  }
  const loggedIn = () => !document.getElementById('app-shell').classList.contains('hidden');
  async function load() {
    if (document.hidden || !loggedIn()) return;
    try { const d = await ui.api('/api/watch'); alerts = d.alerts || []; failedLoad = false; } catch { failedLoad = true; }
    paint();
  }
  ui.onView('dashboard', load);
  window.addEventListener('aihub-login', load);
  window.__every(() => { if (document.getElementById('view-dashboard')?.classList.contains('active')) load(); }, 20000);
  load();
})();
