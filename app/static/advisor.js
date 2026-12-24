// Rådgiveren: foreslår en bedre model eller agent, før opgaven begynder. Hubben tæller ned og sender selv beskeden (app/advisor.py).
// Her vises kun forslaget og uret.
(() => {
  const ui = window.__ui, S = window.__chatState, story = window.__story;
  if (!ui || !S || !story) return;
  const { el } = ui;
  let wait = 30;

  // --- Skal der spørges til råds? ---
  const load = async () => { wait = (await ui.api('/api/advisor')).seconds; ui.setValue('advisor', wait ? `${wait} sek.` : 'Fra'); };
  window.addEventListener('aihub-login', () => load().catch(() => {}));
  const holding = (cid) => (cid === S.activeChatId ? S.activeChat?.queue || [] : []).some((q) => q.advice && !q.now);
  // En ny opgave er altid værd at se på. I en samtale, der er i gang, er det kun de længere beskeder.
  function wants(p, old) {
    const words = p.prompt.trim();
    return Boolean(wait && !p.variant && !p.panel && !p.spoken && !['', 'auto', 'ollama'].includes(p.provider) && !words.startsWith('/') && words.length >= (old ? 80 : 12));
  }

  // --- Kortet ---
  const now = () => (Date.now() + (window.__skew || 0)) / 1000;
  const name = (o) => (o.account ? `${o.label} (${o.account})` : o.label); // har udbyderen flere konti, står navnet på
  async function answer(q, use) {
    const cid = S.activeChatId;
    try {
      const { queue } = await ui.api(`/api/chats/${cid}/queue/${q.id}/advice`, { use });
      if (S.activeChat?.id === cid) S.activeChat.queue = queue;
    } catch (err) {
      if (!/allerede sendt/.test(err.message)) ui.toast(err.message, true);
    }
    window.__repaint();
    window.__pollSoon?.();
  }
  function card(q) {
    const { offer, label } = q.advice, num = el('b', ''), ring = el('span', 'ad-ring', num), left = el('span', 'ad-left', '');
    ring.setAttribute('aria-hidden', 'true');
    const yes = ui.button(`Brug ${name(offer)}`, () => answer(q, true), { cls: 'lead' }), no = ui.button(`Bliv ved ${label.replace(/^Claude (?=.)/, '')}`, () => answer(q, false));
    const box = el('div', 'ad-box', el('div', 'ad-top', ring, el('div', 'ad-words', el('span', 'ad-tag', 'Forslag'), el('p', 'ad-q', `${name(offer)} passer bedre til opgaven`), el('p', 'ad-why', offer.why))), el('div', 'ad-go', yes, no), left);
    box.__tick = () => {
      const s = Math.max(0, q.advice.until - now()), n = Math.min(q.advice.wait, Math.ceil(s));
      num.textContent = n;
      ring.style.setProperty('--left', Math.min(1, s / q.advice.wait));
      left.textContent = n ? `Vælger du ikke, går ${label.replace(/^Claude (?=.)/, '')} i gang om ${n} ${n === 1 ? 'sekund' : 'sekunder'}.` : `${label.replace(/^Claude (?=.)/, '')} går i gang nu.`;
      yes.disabled = !n;
      if (!n && !box.__over) { box.__over = true; window.__pollSoon?.(); }
    };
    box.__tick();
    return box;
  }
  const row = (q) => (q.advice?.state === 'ask' && !q.now ? { key: `ad-${q.id}`, cls: 'ad-row', q: q.id, html: '' } : null);
  function fill() {
    for (const q of S.activeChat?.queue || []) {
      if (q.advice?.state !== 'ask' || q.now) continue;
      const host = document.querySelector(`#chat-messages [data-key="${CSS.escape(`ad-${q.id}`)}"]`);
      if (!host || host.__ad) continue;
      host.__ad = card(q);
      host.replaceChildren(host.__ad);
      host.setAttribute('role', 'region');
      host.setAttribute('aria-label', `Forslag: ${name(q.advice.offer)}. ${q.advice.offer.why}`);
      story.follow();
    }
  }
  setInterval(() => { for (const b of document.querySelectorAll('.ad-box')) b.__tick?.(); }, 200);
  // Mens der tænkes, og mens der tælles ned, spørges der oftere, så svaret ikke lader vente på sig.
  setInterval(() => { if (!document.hidden && holding(S.activeChatId)) window.__pollSoon?.(); }, 700);

  // --- Indstillinger ---
  const pick = ui.select('Tid til at svare', [['0', 'Slået fra'], ['15', '15 sekunder'], ['30', '30 sekunder'], ['60', '60 sekunder']], '30');
  pick.addEventListener('change', async () => {
    try { await ui.api('/api/advisor', { seconds: Number(pick.value) }, 'PUT'); await load(); } catch (err) { pick.value = String(wait); ui.toast(err.message, true); }
  });
  document.getElementById('advisor-box')?.append(el('div', 'u-group', pick.box, el('p', 'u-foot', 'Når du sender en opgave, vurderer hubben, om en anden model eller agent passer bedre. Gør den det, får du et forslag. Svarer du ikke i tide, går den, du selv har valgt, i gang.'),
    el('p', 'u-foot', 'Vurderingen tager nogle sekunder og bruger en lille smule af din kvote hos den, du har valgt. Egne modeller, Auto og Spørg alle er ikke med.')));
  ui.onView('advisor', () => load().then(() => { pick.value = String(wait); }).catch(() => {}));
  load().catch(() => {});
  window.__advisor = { wants, holding, row, fill };
})();
