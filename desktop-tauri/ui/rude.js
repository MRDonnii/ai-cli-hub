// Fælles for programmets egne små vinduer. Programmet kalder window.__draw med det, der skal vises, og lytter efter
// adressen https://aihub-app.invalid/<sted>/<besked>, som aldrig bliver åbnet.
const rude = (sted) => {
  // Beskeder sendes med lidt luft imellem, for to på én gang overhaler hinanden. Den første venter, til siden er
  // hentet færdig, for ellers afbryder den det.
  const line = [];
  let busy = true;
  addEventListener('load', () => setTimeout(() => { busy = false; tell(); }));
  function tell(what) {
    if (what && line.at(-1) !== what) line.push(what);
    if (busy || !line.length) return;
    busy = true;
    location.href = `https://aihub-app.invalid/${sted}/${line.shift()}`;
    setTimeout(() => { busy = false; tell(); }, 120);
  }
  addEventListener('contextmenu', (e) => e.preventDefault());

  const el = (tag, cls, ...kids) => { const e = document.createElement(tag); e.className = cls; e.append(...kids.filter(Boolean)); return e; };
  const button = (text, what, cls = '') => { const b = el('button', cls, text); b.type = 'button'; b.onclick = typeof what === 'function' ? what : () => tell(what); return b; };
  function toggle(label, on, known) {
    const box = el('input', '');
    box.type = 'checkbox';
    box.setAttribute('role', 'switch');
    box.setAttribute('aria-label', label);
    box.checked = on;
    box.disabled = !known;
    box.onchange = () => tell(box.checked ? 'on' : 'off');
    return box;
  }

  // Man kan være midt i at skrive eller klikke, når noget dukker op. Det må ikke blive til et ja.
  let until = 0;
  const pause = () => { until = performance.now() + 800; };
  function rest(buttons) {
    const left = until - performance.now();
    if (left <= 0) return;
    const held = buttons.filter((b) => !b.disabled);
    for (const b of held) b.disabled = true;
    setTimeout(() => { for (const b of held) b.disabled = false; }, left);
  }

  // `make` giver indholdet af ruden ud fra det, programmet sender
  function card(make) {
    const me = document.getElementById('card');
    let now = '';
    me.hidden = false;
    window.__draw = (d) => {
      const next = JSON.stringify(d);
      if (next === now) return;
      now = next;
      me.replaceChildren(...(d ? make(d) : []).filter(Boolean));
      if (d) tell(`height/${Math.ceil(me.getBoundingClientRect().height)}`);
    };
    addEventListener('keydown', (e) => { if (e.key === 'Escape') tell('close'); });
    tell('ready');
    return me;
  }
  return { tell, el, button, toggle, pause, rest, card };
};
