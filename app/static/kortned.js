// Forslaget om at korte en lang samtale ned. Hubben regner selv ud, hvornår det kan betale sig (app/compact_advice.py).
// Her vises det nederst i samtalen, så skrivefeltet ikke flytter sig. Der sker aldrig noget uden et tryk.
(() => {
  const ui = window.__ui, S = window.__chatState, story = window.__story;
  if (!ui || !S || !story) return;
  const { el } = ui;
  const KEY = /Mac|iP(hone|ad)/.test(navigator.platform) ? '⌥K' : 'Alt+K';
  const tips = new Map(); // forslaget til hver samtale. Det huskes, så det står der med det samme, når man skifter tilbage
  let hushed = '', quiet = 0; // lige efter et tryk kan et ældre svar fra hubben være på vej

  // Sandt, når det, der står på skærmen, ikke passer mere.
  function set(cid, next) {
    const old = tips.get(cid);
    if (cid === hushed && Date.now() < quiet) next = null;
    tips.set(cid, next);
    return old?.title !== next?.title || old?.text !== next?.text || (cid === S.activeChatId && Boolean(row()) !== Boolean(shown()));
  }
  function row() {
    const cid = S.activeChatId, tip = tips.get(cid);
    if (!tip || window.__chatBusy() || S.activeChat?.queue?.length || S.queuesByChat[cid]?.length || document.body.classList.contains('is-guest')) return null;
    return { key: `kn-${tip.why}-${tip.text}`, cls: 'kn-row', html: '' };
  }
  const shown = () => document.querySelector('#chat-messages .kn-row');
  function away() { hushed = S.activeChatId; tips.delete(hushed); quiet = Date.now() + 4000; window.__repaint(); }

  function accept() {
    if (!shown() || !row()) return false;
    away();
    window.__send({ prompt: '/compact' });
    return true;
  }
  async function refuse() {
    const cid = S.activeChatId;
    away();
    try { await ui.api(`/api/chats/${cid}/compact-no`, {}); } catch (err) { quiet = 0; ui.toast(err.message, true); }
  }
  function fill() {
    const host = shown(), tip = tips.get(S.activeChatId);
    if (!host || !tip || host.firstChild) return;
    const yes = ui.button('Kort ned nu', accept, { cls: 'lead' });
    yes.title = KEY;
    yes.setAttribute('aria-keyshortcuts', 'Alt+K');
    host.append(el('div', 'kn-box', el('div', 'kn-words', el('p', 'kn-t', tip.title), el('p', 'kn-why', tip.text)), el('div', 'kn-go', yes, ui.button('Ikke nu', refuse))));
    host.setAttribute('role', 'region');
    host.setAttribute('aria-label', tip.title);
    story.follow();
  }
  window.__kortned = { set, tip: (cid) => tips.get(cid), row, fill, accept };
})();
