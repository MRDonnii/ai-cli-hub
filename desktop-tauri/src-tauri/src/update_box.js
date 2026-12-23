(view, address) => {
  // Drawn by the app on whatever page is open. Only plain elements and style properties, so a strict page policy cannot stop it.
  const ID = 'aihub-app-box';
  const TIMER = Symbol.for(ID);
  clearInterval(document[TIMER]);
  document.getElementById(ID)?.remove();
  if (!view) return;
  const make = (tag, css, text) => {
    const n = document.createElement(tag);
    n.style.cssText = css;
    if (text) n.textContent = text;
    return n;
  };
  const host = make('div', 'all:initial;position:fixed;right:20px;bottom:20px;z-index:2147483647;');
  host.id = ID;
  const card = make('div', 'box-sizing:border-box;width:min(380px,calc(100vw - 40px));padding:18px 20px;overflow-wrap:anywhere;border-radius:16px;background:#30302e;color:#faf9f5;border:1px solid rgba(222,220,209,.18);box-shadow:0 12px 40px rgba(0,0,0,.4);font:15px/1.45 -apple-system,BlinkMacSystemFont,"Segoe UI",system-ui,sans-serif;');
  card.setAttribute('role', 'status');
  card.lang = 'da';
  card.append(make('div', 'font-weight:600;', view.title), make('div', 'margin-top:4px;color:#b9b6ab;font-size:14px;', view.text));
  if (view.buttons.length) {
    const row = make('div', 'display:flex;flex-wrap:wrap;gap:8px;margin-top:14px;');
    view.buttons.forEach(([action, label], i) => {
      const b = make('button', `all:unset;box-sizing:border-box;min-height:38px;padding:0 16px;border-radius:10px;cursor:pointer;font-weight:500;font-size:14px;border:1px solid ${i ? 'rgba(222,220,209,.25)' : 'transparent'};${i ? '' : 'background:#faf9f5;color:#1f1e1d;'}`, label);
      b.type = 'button';
      b.onfocus = () => { if (b.matches(':focus-visible')) b.style.outline = '2px solid #d97757'; };
      b.onblur = () => { b.style.outline = ''; };
      // The app catches this address. The page itself goes nowhere.
      b.onclick = () => { location.href = address + action; };
      row.append(b);
    });
    card.append(row);
  }
  host.attachShadow({ mode: 'closed' }).append(card);
  // An open dialog covers the rest of the page and makes it dead to clicks, so the box moves into the topmost one
  // and out again when it closes. As a popover it is never clipped by the dialog.
  host.popover = 'manual';
  const put = () => {
    const open = document.querySelector('dialog:modal') && [...document.querySelectorAll('dialog:modal')];
    // Only the topmost dialog can be hit, because its backdrop covers everything else.
    const top = open && (document.elementFromPoint(1, 1)?.closest('dialog:modal') || open.at(-1));
    const home = top || document.body || document.documentElement;
    if (host.parentNode === home) return;
    home.append(host);
    try { host.showPopover?.(); } catch { /* an old webview shows it as a plain element */ }
  };
  put();
  document[TIMER] = setInterval(put, 400);
}
