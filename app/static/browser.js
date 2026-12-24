// Indstillinger → Browser: hent udvidelsen til Chrome og Edge, sig ja til en ny browser, og fjern en igen.
(() => {
  const ui = window.__ui;
  const { $, api, el, row, group, note } = ui, box = $('browser-box');
  let timer = 0, asking = '';

  const ago = (s) => (s ? `Sidst brugt ${ui.when(new Date(s * 1000))}` : '');
  async function load() {
    clearTimeout(timer);
    const d = await api('/api/browsers');
    ui.setValue('browser', d.browsers.length ? String(d.browsers.length) : 'Ingen');
    const line = (b) => {
      const c = b.control, old = b.online && b.version && b.version !== d.extension;
      return row({ dot: c ? 'work' : b.online ? 'ok' : 'off', title: b.name, sub: c?.state === 'asking' ? 'En agent spørger om lov' : c ? 'En agent bruger den lige nu' : old ? 'Der er en nyere udgave af udvidelsen' : b.online ? 'Åben nu' : ago(b.seen), run: () => open(b) });
    };
    ui.draw(box, d, () => [
      ...(d.waiting.length ? [group('Vil gerne forbindes', d.waiting.map((w) => row({ dot: 'ask', title: w.name, sub: `Tallet er ${w.code}`, value: 'Svar', run: () => answer(w) })))] : []),
      group('', [...d.browsers.map(line), row({ icon: 'save', title: 'Hent udvidelsen', sub: 'Til Chrome, Edge og Brave på computeren', href: '/api/browsers/extension.zip' }), row({ icon: 'info', title: 'Sådan lægger du den ind', run: guide })],
        'Med udvidelsen har du dine samtaler ved siden af den side, du er på. En agent kan først se eller styre browseren, når du siger ja i selve browseren.'),
    ]);
    if ($('view-browser').classList.contains('active')) timer = setTimeout(() => load().catch(() => {}), 3000);
  }
  function open(b) {
    const c = b.control;
    const sheet = ui.sheet({
      title: b.name, body: el('div', '', note(c ? (c.state === 'asking' ? 'En agent spørger om lov i browseren.' : 'En agent bruger browseren lige nu.') : b.online ? 'Browseren er åben og forbundet.' : `${ago(b.seen)}.`),
        ui.list(...[c && row({ icon: 'chat', title: 'Gå til samtalen', run: () => { sheet.close(); window.__openWhenReady?.(c.chat); } }),
          c && row({ icon: 'stop', title: 'Stop agenten', arrow: false, run: async () => { await api(`/api/browsers/${b.id}/stop`, {}); sheet.close(); await load(); } }),
          row({ icon: 'trash', title: 'Fjern', danger: true, run: () => { sheet.close(); remove(b); } })].filter(Boolean))),
    });
  }
  const remove = (b) => ui.ask({ title: `Fjern ${b.name}?`, text: 'Browseren mister adgangen med det samme og skal forbindes igen for at bruges.', yes: 'Fjern', danger: true, submit: async () => { await api(`/api/browsers/${b.id}`, null, 'DELETE'); await load(); } });

  function guide() {
    const steps = (...all) => el('ol', 'br-steps', ...all.map((s) => el('li', '', s)));
    ui.sheet({
      title: 'Læg udvidelsen ind',
      body: el('div', 'u-stack',
        steps('Hent udvidelsen, og pak filen ud i en mappe, der får lov at blive liggende, f.eks. i Dokumenter.',
          el('span', '', 'Skriv ', el('b', '', 'chrome://extensions'), ' i adressefeltet i Chrome eller ', el('b', '', 'edge://extensions'), ' i Edge.'),
          'Slå Udviklertilstand til. Kontakten står øverst til højre i Chrome og i venstre side i Edge.',
          'Tryk »Indlæs upakket« (i Edge »Indlæs udpakket«), og vælg mappen ai-cli-hub-browser.',
          'Tryk på puslespilsbrikken ved adressefeltet, og sæt AI CLI Hub fast. Tryk på ikonet: panelet åbner i siden. Tryk Forbind.'),
        note('Når der er en ny udgave, siger panelet det selv. Hent den, pak den ud oven i den samme mappe, og tryk Genindlæs i panelet. Du skal ikke forbinde igen.', 'soft')),
      foot: ui.button('Hent udvidelsen', () => { location.href = '/api/browsers/extension.zip'; }, { cls: 'lead full' }),
    });
  }

  // En browser vil forbindes. Tallet skal være det samme begge steder, så det ikke er en andens browser, der får et ja
  async function answer(w) {
    if (asking === w.id) return;
    asking = w.id;
    const name = ui.field('Navn', { value: w.name, maxLength: 40 }), code = el('div', 'br-code', w.code);
    const yes = await ui.ask({
      title: 'Forbind denne browser?', yes: 'Forbind', more: [code, name.box, note('Den kan læse og skrive i dine samtaler. Du kan altid fjerne den igen her.', 'soft')],
      text: 'Sig kun ja, hvis du selv lige har trykket Forbind i udvidelsen, og den viser det samme tal:',
      submit: () => api(`/api/browsers/pair/${w.id}`, { ok: true, name: name.value }),
    });
    asking = '';
    if (yes) ui.toast('Browseren er forbundet. Du kan gå tilbage til panelet.'); else await api(`/api/browsers/pair/${w.id}`, { ok: false }).catch(() => {});
    await load().catch(() => {});
  }

  ui.onView('browser', () => load().catch((e) => ui.toast(e.message, true)));
  // Udvidelsen åbner hubben her for at få et ja
  const query = new URLSearchParams(location.search), wanted = query.get('forbind-browser'), page = query.get('vis') === 'browser';
  async function arrive() {
    if (window.__me?.guest) return;
    history.replaceState(null, '', location.pathname);
    ui.open('browser');
    if (!wanted) return;
    const w = (await api('/api/browsers')).waiting.find((x) => x.id === wanted);
    if (w) await answer(w); else ui.toast('Forespørgslen er udløbet. Tryk Forbind igen i browseren.', true);
  }
  if (wanted || page) {
    const go = () => arrive().catch((e) => ui.toast(e.message, true));
    if (window.__me) go(); else window.addEventListener('aihub-login', go, { once: true });
  }
})();
