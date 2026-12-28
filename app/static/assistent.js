// Assistent (Opsyn): fast menupunkt, egen side, kort på Oversigten og altid synlig statusprik i toppen.
(() => {
  const ui = window.__ui, S = window.__chatState;
  const shell = document.getElementById('app-shell');
  if (!ui || !S || !shell) return;
  const { el } = ui;

  const pageBox = document.getElementById('assistent-box');
  const dashBox = document.getElementById('dash-box');
  const dashHost = dashBox ? el('div', 'as-host') : null;
  if (dashHost) dashBox.prepend(dashHost);

  const running = (c) => Boolean(c.running || S.activeRuns?.[c.id] || S.streamingChats?.has(c.id));
  const isGuest = () => document.body.classList.contains('is-guest') || Boolean(window.__me?.guest);
  const loggedIn = () => !shell.classList.contains('hidden');
  const setText = (node, text) => { if (node && node.textContent !== text) node.textContent = text; };

  let alerts = [], failedLoad = false, loaded = false;

  const stateOf = () => {
    if (failedLoad) return 'warn';
    if (!alerts.length) return 'ok';
    return alerts.some((a) => a.kind === 'failed' || a.kind === 'account') ? 'err' : 'warn';
  };

  const runningChats = () => (S.chats || []).filter(running);

  function summaryText() {
    const n = runningChats().length;
    if (failedLoad) return 'Assistenten kunne ikke tjekke lige nu';
    if (alerts.length) return `${alerts.length} ${alerts.length === 1 ? 'ting' : 'ting'} kræver din opmærksomhed`;
    if (n) return `Alt er roligt. Jeg følger ${n} ${n === 1 ? 'samtale' : 'samtaler'}, der arbejder.`;
    return 'Alt er roligt. Der er intet, der kræver dig.';
  }

  function openChat(chatId) {
    if (!chatId) return;
    if (window.__mobile && ui.phone.matches) return window.__mobile.openChat(chatId);
    document.querySelector('.nav-item[data-view="chat"]')?.click();
    window.__openChat?.(chatId);
  }

  function openAssistent() {
    if (isGuest()) return;
    if (document.getElementById('view-assistent')?.classList.contains('active')) {
      load();
      return;
    }
    if (window.__mobile && ui.phone.matches && window.__mobile.openPage) {
      window.__mobile.openPage('assistent');
    } else {
      document.querySelector('.nav-item[data-view="assistent"]')?.click();
    }
    load();
  }

  // --- Top-statusknapper (desktop chat, undersider og mobil-forside) ---
  function makeTopBtn(extraCls = '') {
    const b = el('button', `as-top-btn ok${extraCls ? ` ${extraCls}` : ''}`);
    b.type = 'button';
    const dot = el('i', 'as-dot ok');
    dot.setAttribute('aria-hidden', 'true');
    const label = el('span', 'as-top-label', 'Assistent');
    const n = el('span', 'as-top-n', '');
    b.append(dot, label, n);
    b.addEventListener('click', (e) => {
      e.stopPropagation();
      openAssistent();
    });
    return { btn: b, dot, n };
  }

  const topBtns = [];
  const chatControls = document.querySelector('.chat-controls');
  if (chatControls) {
    const item = makeTopBtn();
    const anchor = chatControls.querySelector('.ag-knob') || document.getElementById('chat-git-toggle') || chatControls.querySelector('.mb-more');
    if (anchor && anchor.parentNode === chatControls) anchor.before(item.btn);
    else chatControls.append(item.btn);
    topBtns.push(item);
  }

  const topbar = document.querySelector('.topbar');
  if (topbar) {
    const item = makeTopBtn();
    const anchor = topbar.querySelector('.ag-knob') || document.getElementById('page-actions');
    if (anchor && anchor.parentNode === topbar) anchor.before(item.btn);
    else topbar.append(item.btn);
    topBtns.push(item);
  }

  function ensureHomeBtn() {
    const mbHome = document.getElementById('mb-home');
    if (!mbHome || mbHome.querySelector('.as-top-home')) return;
    const item = makeTopBtn('as-top-home');
    mbHome.append(item.btn);
    topBtns.push(item);
  }
  ensureHomeBtn();

  function paintIndicators() {
    const st = stateOf();
    const count = alerts.length;
    const title = count
      ? `Assistent: ${count} kræver opsyn — tryk for at åbne`
      : st === 'warn'
        ? 'Assistent: kunne ikke tjekke lige nu — tryk for at åbne'
        : 'Assistent: Alt er roligt — tryk for at åbne';

    for (const item of topBtns) {
      item.btn.className = `as-top-btn ${st}${item.btn.classList.contains('as-top-home') ? ' as-top-home' : ''}`;
      item.dot.className = `as-dot ${st}`;
      setText(item.n, count ? String(count) : st === 'warn' && failedLoad ? '!' : '');
      item.btn.title = title;
      item.btn.setAttribute('aria-label', title);
    }

    const navDot = document.querySelector('.nav-item[data-view="assistent"] .as-nav-dot');
    if (navDot) navDot.className = `as-nav-dot ${st}`;

    window.dispatchEvent(new Event('aihub-assistent'));
  }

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
    const r = ui.row({
      dot: a.kind === 'stalled' || a.kind === 'paused' ? 'warn' : 'err',
      title,
      sub: window.__raa(a.line),
      wrap: true,
      run: a.chat_id ? () => openChat(a.chat_id) : undefined,
    });
    if (!a.actions?.length) return r;
    return el('div', 'as-item', r, el('div', 'since-acts', ...a.actions.map((x) => ui.button(x.label, () => act(x), { cls: 'since-act' }))));
  };

  function paint() {
    ensureHomeBtn();
    const st = stateOf();
    const active = runningChats();
    const calm = summaryText();
    const desc = 'Holder øje med hængende opgaver, fejl, pausede køer, planlagte kørsler og konti — uden at bruge tokens.';

    if (dashHost) {
      const g = ui.group('Assistent', [
        ui.row({
          dot: st,
          title: calm,
          sub: alerts.length ? '' : desc,
          wrap: true,
          value: 'Åbn Assistent',
          arrow: true,
          run: openAssistent,
        }),
        ...alerts.map(rowFor),
      ]);
      ui.draw(dashHost, [alerts, active.length, failedLoad], () => g);
    }

    if (pageBox) {
      const statusGroup = ui.group('Status', [
        ui.row({ dot: st, title: calm, sub: desc, wrap: true }),
      ]);
      const parts = [statusGroup];
      if (alerts.length) {
        parts.push(ui.group('Kræver din opmærksomhed', alerts.map(rowFor)));
      }
      if (active.length) {
        parts.push(ui.group('I gang lige nu', active.map((c) => ui.row({
          dot: 'ok',
          live: true,
          title: c.title && c.title !== 'Ny opgave' ? window.__raa(c.title) : 'Ny samtale',
          sub: c.doing || 'Arbejder',
          wrap: true,
          arrow: true,
          run: () => openChat(c.id),
        }))));
      } else if (!alerts.length && loaded) {
        parts.push(ui.group('I gang lige nu', [
          ui.row({ dot: 'off', title: 'Ingen aktive samtaler lige nu', sub: 'Start en ny samtale, så følger jeg den automatisk her.', wrap: true }),
        ]));
      }
      ui.draw(pageBox, [alerts, active.map((c) => [c.id, c.title, c.doing]), failedLoad, loaded], () => el('div', 'as-page', ...parts));
    }

    paintIndicators();
  }

  let loading = false;
  async function load() {
    if (document.hidden || !loggedIn() || isGuest() || loading) return;
    loading = true;
    try {
      const d = await ui.api('/api/watch');
      alerts = d.alerts || [];
      failedLoad = false;
    } catch {
      failedLoad = true;
    } finally {
      loaded = true;
      loading = false;
    }
    paint();
  }

  ui.head('assistent', () => ({ actions: [ui.round('Hent igen', 'refresh', () => load())] }));
  ui.onView('assistent', load);
  ui.onView('dashboard', load);
  window.addEventListener('aihub-login', () => { ensureHomeBtn(); load(); });
  window.addEventListener('aihub-agenter', paint);
  window.__every(() => load(), 20000);

  window.__assistent = {
    status: () => ({ state: stateOf(), alerts: alerts.length, running: runningChats().length, text: summaryText() }),
    open: openAssistent,
    refresh: load,
  };

  paint();
  load();
})();
