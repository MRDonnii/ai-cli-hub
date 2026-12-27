(() => {
  const ui = window.__ui;
  const { $, api, el } = ui;

  // Forbruget hentes ét sted og gives videre til toplinjen, linjen over skrivefeltet (husk.js) og måleren (forbrug.js).
  window.__pickQuotaAgent = (prov) => {
    const pSel = $('chat-provider');
    if (!pSel) return;
    pSel.value = prov;
    pSel.dispatchEvent(new Event('change'));
  };

  function renderTopbarUsage(data) {
    const bar = $('topbar-usage');
    if (!bar) return;
    const active = (data.subscriptions || []).filter((s) => s.status === 'ok' && s.windows?.length);
    bar.replaceChildren(...active.map((s) => {
      const used = s.windows.slice(0, 2).map((w) => Math.round(w.used_percent)), dot = el('span', 'tb-q-dot');
      dot.style.background = s.color;
      const b = el('button', 'tb-quota-pill', dot, el('span', '', ui.shortAgent(s.name)), el('span', `tb-q-${ui.level(Math.max(...used)) || 'ok'}`, used.map((n) => `${n} %`).join(' / ')));
      b.type = 'button';
      b.title = s.windows.map((w) => `${w.label}: ${w.used_percent} %, ${ui.reset(w.resets_at)}`).join('. ');
      b.addEventListener('click', () => ui.open('usage'));
      return b;
    }));
  }

  // Uden force svarer hubben med det, den har i forvejen, i halvandet minut. Der spørges aldrig to gange på samme tid.
  let asking = null;
  function refresh(force = false) {
    if (asking && !force) return asking;
    const mine = asking = api(`/api/usage?refresh=${force ? 'true' : 'false'}`).then((data) => {
      renderTopbarUsage(data);
      window.__husk?.usage(data);
      window.__forbrug?.usage(data);
    }).catch((err) => {
      if (asking === mine) window.__forbrug?.failed();
      throw err;
    }).finally(() => { if (asking === mine) asking = null; });
    return mine;
  }
  window.__refreshUsage = refresh;

  // Når der er logget ind, og derefter hvert minut
  const guest = () => document.body.classList.contains('is-guest');
  const quiet = () => { if (!guest()) refresh().catch(() => {}); };
  let timer;
  window.addEventListener('aihub-login', () => {
    quiet();
    timer ||= window.__every(() => { if (!document.hidden) quiet(); }, 60000);
  });
  window.addEventListener('aihub-account', () => setTimeout(quiet, 4000)); // siden Forbrug henter selv friske tal først
})();
