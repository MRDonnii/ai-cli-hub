// Når en agent styrer brugerens computer eller browser eller bruger en USB-enhed: linjen med Stop i samtalen, og arket i Indstillinger. Reglerne står i app/styring.py.
(() => {
  const ui = window.__ui, S = window.__chatState;
  if (!ui || !S) return;
  const { api, el, row, group, note } = ui;
  let data = { active: [], devices: [] }, timer = 0, guest = false, sheet = null;

  const mine = () => data.active.filter((a) => a.chat === S.activeChatId);
  const SYSTEM = { macos: 'Mac', windows: 'Windows' };
  const usbWords = (a) => ({
    asking: a.platform === 'macos' ? `Venter på, at du sætter ${a.device} i din Mac` : `Venter på, at du sætter ${a.device} i din computer`,
    gone: `${a.device} er taget ud af ${a.name}`, lost: `Venter på forbindelsen til ${a.name}`,
  }[a.state] || `Bruger ${a.device} på ${a.name}`);
  const words = (a) => a.kind === 'usb' ? usbWords(a) : ({ asking: `Spørger på ${a.name}`, paused: `Venter på dig på ${a.name}` }[a.state] || `Styrer ${a.name}`);
  const line = el('div', 'st-line');
  line.setAttribute('role', 'status');
  // Et tryk på Stop må ikke folde skrivefeltet ud: så flytter linjen sig væk, før trykket er færdigt.
  line.addEventListener('mousedown', (e) => e.preventDefault());
  line.addEventListener('focusin', (e) => e.stopPropagation());
  let shown = '';
  function paint() {
    const host = document.querySelector('.chat-composer-wrap'), now = mine(), key = JSON.stringify(now.map((a) => [a.id, a.state, a.name, a.device]));
    if (!now.length || !host) { line.remove(); shown = ''; return; }
    if (line.parentNode !== host) host.prepend(line);
    if (key === shown) return;
    shown = key;
    const stop = el('button', '', 'Stop');
    stop.type = 'button';
    stop.setAttribute('aria-label', `Stop styringen af ${now.map((a) => a.device || a.name).join(' og ')}`);
    stop.onclick = () => { stop.disabled = true; halt(now).finally(() => { stop.disabled = false; }); };
    line.classList.toggle('calm', now.every((a) => a.state !== 'active'));
    const said = el('span', '');
    now.forEach((a, i) => said.append(...(i ? [' · '] : []), el('b', '', words(a)))); // hver for sig, så de også kan oversættes
    line.replaceChildren(el('i', ''), said, stop);
  }
  async function halt(list) {
    try { await Promise.all(list.map((a) => api(`/api/styring/${a.id}/stop`, {}))); } catch (e) { ui.toast(`Det blev ikke stoppet. Tryk Stop på selve enheden. ${e.message}`, true); }
    await load();
  }

  async function load() {
    clearTimeout(timer);
    if (guest) return;
    if (!document.hidden) {
      try { data = await api('/api/styring'); } catch { /* prøver igen om lidt */ }
      paint();
      sheet?.();
    }
    // Tit, når der sker noget. Ellers er det nok at se efter en gang imellem, mens der er en samtale i gang.
    const often = data.active.length || sheet;
    timer = setTimeout(load, often ? 2000 : Object.keys(S.activeRuns).length ? 4000 : 15000);
  }

  // --- Arket i Indstillinger ---
  function open() {
    const app = window.__AIHUB_APP, body = el('div', 'st-sheet', ui.loading());
    const how = () => (app?.control
      ? group('', [row({ icon: 'screen', title: 'Åbn valget på denne computer', sub: 'Du slår det til og fra i pc-programmet', run: () => { location.href = 'https://aihub-app.invalid/control'; } })])
      : group('Sådan slår du det til', [
        row({ title: '1. Åbn pc-programmet på computeren', sub: 'Det skal være den nyeste udgave', wrap: true }),
        row({ title: '2. Vælg menuen Server', sub: 'Tryk på »Lad agenter styre denne computer«, og slå det til', wrap: true }),
        row({ title: '3. Bed om det i en samtale', sub: 'For eksempel: »Ret regnearket, jeg har åbent på min computer«', wrap: true }),
      ]));
    const paintSheet = () => ui.draw(body, [data, Boolean(app?.control)], () => [
      note('En agent kan se skærmen og bruge mus og tastatur på din computer. Den spørger på computeren først, og du kan stoppe den her, på computeren eller med Esc.', 'soft'),
      group('Forbundne computere', data.devices.length ? data.devices.map((d) => {
        const now = data.active.find((a) => a.id === d.id);
        const sub = !d.usable ? 'Pc-programmet skal opdateres' : now ? `${now.state === 'asking' ? 'Bliver spurgt af' : 'Styres af'}: ${now.title || 'en samtale'}` : SYSTEM[d.platform] || '';
        return row({ dot: !d.usable || now ? 'warn' : 'ok', title: window.__raa(d.name), sub, value: now ? 'Stop' : d.usable ? 'Klar' : '', arrow: false, key: d.id, run: now ? () => halt([now]) : undefined });
      }) : [row({ dot: 'off', title: 'Ingen lige nu' })]),
      how(),
      note('En agent kan også bruge en ESP32, et USB-drev eller en anden enhed, som du sætter i din computer. Du vælger selv enheden på computeren hver gang.', 'soft'),
      group('Computere til USB', data.usb?.length ? data.usb.flatMap((d) => {
        const uses = data.active.filter((a) => a.kind === 'usb' && a.name === d.name);
        const name = window.__raa(d.name);
        return uses.length ? uses.map((a) => row({ dot: 'warn', title: name, sub: `${usbWords(a)} (${a.title || 'en samtale'})`, value: 'Stop', arrow: false, key: a.id, wrap: true, run: () => halt([a]) }))
          : [row({ dot: d.usable ? 'ok' : 'warn', title: name, sub: d.usable ? SYSTEM[d.platform] || '' : 'Pc-programmet skal opdateres', value: d.usable ? 'Klar' : '', arrow: false, key: d.id })];
      }) : [row({ dot: 'off', title: 'Ingen lige nu', sub: 'Vælg »Lad agenter bruge USB på denne computer« i menuen Server i pc-programmet', wrap: true })]),
    ]);
    sheet = paintSheet;
    ui.sheet({ title: 'Styr din computer', body, onClose: () => { sheet = null; } });
    load();
  }
  window.__styring = { open, load };

  window.addEventListener('aihub-login', (e) => { guest = Boolean(e.detail?.guest); load(); });
  document.addEventListener('visibilitychange', () => { if (!document.hidden) load(); });
  // Samtalen kan være skiftet, uden at der er noget nyt at hente
  window.__every(paint, 700);
})();
