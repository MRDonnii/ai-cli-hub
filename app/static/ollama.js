(() => {
  const box = document.getElementById('ol-box');
  const LENGTHS = { 8192: 'Kort', 16384: 'Normal', 32768: 'Lang', 65536: 'Meget lang' };

  async function api(path, body) {
    const res = await fetch(`/api/ollama/${path}`, {
      credentials: 'same-origin',
      ...(body ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) } : {}),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(typeof data.detail === 'string' ? data.detail : `HTTP ${res.status}`);
    return data;
  }

  function el(tag, cls, ...kids) {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    n.append(...kids);
    return n;
  }

  const problem = el('div', 'ol-problem');
  function button(cls, text, busyText, work) {
    const b = el('button', `btn btn-sm ${cls}`, text);
    b.type = 'button';
    b.addEventListener('click', async () => {
      b.disabled = true;
      b.textContent = busyText;
      problem.textContent = '';
      try {
        render(await work());
        window.__loadCatalog?.().catch(() => {});
      } catch (err) {
        problem.textContent = err.message;
        b.disabled = false;
        b.textContent = text;
      }
    });
    return b;
  }

  function renderOff(st) {
    const input = el('input', 'input');
    input.placeholder = '192.168.1.10:11434';
    input.setAttribute('aria-label', 'Adressen på din Ollama');
    input.autocapitalize = 'off';
    input.spellcheck = false;
    const connect = button('btn-primary', 'Forbind', 'Forbinder …', () => api('connect', { url: input.value }));
    input.addEventListener('keydown', (e) => { if (e.key === 'Enter') connect.click(); });
    const found = (st.found || []).map((url) => button('btn-primary', `Forbind til ${url.replace('http://', '')}`, 'Forbinder …', () => api('connect', { url })));
    box.append(
      el('p', 'muted', 'Har du Ollama på en af dine egne maskiner, kan modellerne bruges her ligesom Claude og ChatGPT. Intet af det sendes ud af huset.'),
      ...(found.length ? [el('div', '', 'Der er fundet en Ollama her:'), el('div', 'btn-row', ...found), el('div', 'muted', 'Eller skriv en adresse:')] : []),
      el('div', 'ol-row', input, connect),
      problem,
    );
  }

  function renderOn(st) {
    const place = st.url.replace('http://', '');
    const line = st.error ? `Koblet på ${place}` : `Forbundet til ${place}. ${st.models.length} ${st.models.length === 1 ? 'model' : 'modeller'}.`;
    const list = el('div', 'ol-models', ...st.models.map((m) => el('div', 'ol-model',
      el('strong', '', m.name.replace(/:latest$/, '')),
      el('span', 'muted', [
        `${(m.size / 1e9).toFixed(1).replace('.', ',')} GB`,
        m.tools ? 'chat og agent' : 'kun chat',
        m.vision ? 'kan se billeder' : '',
      ].filter(Boolean).join(' · ')))));
    const length = el('select', 'input');
    st.contexts.forEach((n) => { const o = el('option', '', LENGTHS[n] || String(n)); o.value = n; length.append(o); });
    length.value = st.context;
    length.addEventListener('change', async () => {
      problem.textContent = '';
      try { render(await api('settings', { context: Number(length.value) })); } catch (err) { problem.textContent = err.message; }
    });
    box.append(
      el('div', '', line),
      ...(st.error ? [el('div', 'ol-problem', st.error)] : []),
      list,
      el('label', 'ol-row', el('span', '', 'Hvor meget af en samtale modellen kan huske'), length),
      el('div', 'muted', 'Længere hukommelse kræver mere plads på grafikkortet og giver langsommere svar.'),
      problem,
      el('div', 'btn-row', button('btn-ghost', 'Hent modeller igen', 'Henter …', () => api('status')), button('btn-ghost', 'Fjern forbindelsen', 'Fjerner …', () => api('disconnect', {}))),
    );
  }

  function render(st) {
    box.replaceChildren();
    (st.connected ? renderOn : renderOff)(st);
  }

  window.__loadOllama = async () => {
    if (!box.childElementCount) box.append(el('div', 'muted', 'Ser efter Ollama …'));
    try {
      render(await api('status'));
    } catch (err) {
      box.replaceChildren(el('div', 'ol-problem', err.message));
    }
  };
})();
