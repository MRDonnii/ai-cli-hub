// Prøverum på siden Maskiner: det, agenterne prøver af inde i hubben lige nu. Kører der intet, vises intet.
(() => {
  const ui = window.__ui;
  const { $, api, el, row, group } = ui;
  const box = el('div', '');
  $('mach-box').append(box);
  let timer, rooms = [], skew = 0;

  const about = (r) => r.about || r.name;
  function sub(r) {
    const min = Math.max(0, Math.floor((Date.now() / 1000 + skew - r.since) / 60));
    const time = min < 1 ? 'Lige startet' : min < 60 ? `Startet for ${min} min. siden` : `Startet for ${Math.floor(min / 60)} t. ${min % 60} min. siden`;
    return [r.agent, time].filter(Boolean).join(' · ');
  }
  async function stop(r) {
    await api(`/api/rooms/${encodeURIComponent(r.name)}/stop`, {});
    ui.toast('Stoppet');
    await load();
  }
  function render() {
    ui.draw(box, rooms.map((r) => [r.name, r.about, r.since]), () => rooms.length && group('Prøverum', rooms.map((r) => {
      const line = row({ icon: 'box', title: about(r), sub: sub(r) });
      line.dataset.room = r.name;
      return el('div', 'u-pair', line, ui.round(`Stop: ${about(r)}`, 'stop', () => stop(r)));
    }), 'Her prøver dine agenter programmer og sider af inde i hubben. De lukker selv, når agenten er færdig.'));
    // Kun tiden skifter undervejs, så knappen ikke forsvinder under fingeren
    for (const r of rooms) [...box.querySelectorAll('[data-room]')].find((n) => n.dataset.room === r.name).querySelector('.u-s').textContent = sub(r);
  }
  async function load() {
    const got = await api('/api/rooms');
    rooms = got.rooms;
    skew = got.now - Date.now() / 1000;
    render();
  }
  async function loop() {
    clearTimeout(timer);
    if (document.hidden || !$('view-machines').classList.contains('active')) return;
    await load().catch(() => {}); // siden Maskiner siger selv til, når hubben ikke svarer
    clearTimeout(timer);
    timer = setTimeout(loop, 5000);
  }
  document.addEventListener('visibilitychange', loop);
  ui.onView('machines', loop);
})();
