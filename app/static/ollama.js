// Egne modeller: Ollama på en af dine egne maskiner.
(() => {
  const ui = window.__ui;
  const { $, el, row, group, note } = ui;
  const box = $('ol-box');
  const LENGTHS = { 8192: 'Kort', 16384: 'Normal', 32768: 'Lang', 65536: 'Meget lang' };

  const plain = (url) => url.replace(/^https?:\/\//, '');
  async function send(path, body) {
    paint(await ui.api(`/api/ollama/${path}`, body));
    window.__loadCatalog?.().catch(() => {});
  }

  function off(st) {
    const address = ui.field('Adressen', { placeholder: '192.168.1.10:11434', inputMode: 'url' });
    const f = el('form', 'u-form', address.box, ui.button('Forbind', () => send('connect', { url: address.value }), { cls: 'lead full' }));
    f.addEventListener('submit', (e) => { e.preventDefault(); f.lastChild.click(); });
    return [
      note('Har du Ollama på en af dine egne maskiner, kan modellerne bruges her ligesom Claude og ChatGPT. Intet af det sendes ud af huset.', 'soft'),
      st.found?.length && group('Fundet hos dig', st.found.map((url) => row({ icon: 'chip', title: plain(url), value: 'Forbind', arrow: false, run: () => send('connect', { url }) }))),
      el('div', 'u-card', f),
    ];
  }
  function on(st) {
    const memory = ui.select('Hvor meget af en samtale de kan huske', st.contexts.map((n) => [n, LENGTHS[n] || String(n)]), st.context);
    memory.className = 'u-pick';
    memory.addEventListener('change', () => send('settings', { context: Number(memory.value) }).catch((e) => ui.toast(e.message, true)));
    return [
      st.error && note(st.error, 'bad'),
      group(`På ${plain(st.url)}`, st.models.length ? st.models.map((m) => row({
        icon: 'chip', title: m.name.replace(/:latest$/, ''), sub: [m.tools ? 'Samtaler og opgaver' : 'Kun samtaler', m.vision && 'kan se billeder'].filter(Boolean).join(', '), value: `${(m.size / 1e9).toFixed(1).replace('.', ',')} GB`,
      })) : [row({ title: 'Der er ingen modeller endnu', quiet: true })]),
      group('', [el('label', 'u-row', ui.icon('history'), el('span', 'u-lines', el('span', 'u-t', 'Hukommelse')), memory, ui.icon('down'))], 'Så meget af samtalen kan modellen huske. Længere hukommelse fylder mere på grafikkortet og giver langsommere svar.'),
      group('', [row({ icon: 'refresh', title: 'Hent listen igen', arrow: false, run: () => send('status') }), row({ icon: 'close', title: 'Fjern forbindelsen', danger: true, run: () => send('disconnect', {}) })]),
    ];
  }
  function paint(st) {
    ui.setValue('models', st.connected ? `${st.models.length} ${st.models.length === 1 ? 'model' : 'modeller'}` : 'Ingen');
    box.replaceChildren(...(st.connected ? on : off)(st).filter(Boolean));
  }

  ui.onView('models', async () => {
    if (!box.childElementCount) box.append(ui.loading());
    try { paint(await ui.api('/api/ollama/status')); } catch (e) { box.replaceChildren(note(e.message, 'bad')); }
  });
})();
