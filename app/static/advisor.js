// Rådgiveren: foreslår en bedre model eller agent, før opgaven begynder. Hubben tæller ned og sender selv beskeden (app/advisor.py).
// Her vises forslaget og uret, og linjen ved en besked, der er skruet ned for.
(() => {
  const ui = window.__ui, S = window.__chatState, story = window.__story;
  if (!ui || !S || !story) return;
  const { el } = ui;
  let wait = 30, helpers = 'cheap';

  // --- Skal der spørges til råds? ---
  const load = async () => { ({ seconds: wait, helpers } = await ui.api('/api/advisor')); ui.setValue('advisor', wait ? `${wait} sek.` : 'Fra'); };
  window.addEventListener('aihub-login', () => load().catch(() => {}));
  const holding = (cid) => (cid === S.activeChatId ? S.activeChat?.queue || [] : []).some((q) => q.advice && !q.now);
  // En ny opgave er altid værd at se på. I en samtale, der er i gang, er det de længere beskeder, og de korte,
  // når der kan skrues ned (høj grundighed eller Ultracode), eller en mindre model kan være gået i stå.
  function wants(p, old) {
    const words = p.prompt.trim(), chat = S.activeChat?.id === p.chatId ? S.activeChat : null;
    const spare = !chat?.own_choice && (['high', 'xhigh', 'max'].includes(p.effort) || Boolean(p.ultracode ?? chat?.ultracode));
    const least = p.provider === 'auto' ? 12 : !old ? (spare ? 2 : 12) : spare || /haiku|sonnet|luna|mini|nano|carbon/i.test(p.model) ? 2 : 80;
    return Boolean(wait && !p.variant && !p.panel && !p.spoken && !['', 'ollama'].includes(p.provider) && !words.startsWith('/') && words.length >= least);
  }

  // --- Linjen ved en besked, der er skruet ned for ---
  function saved(m, current) {
    const s = m.saved;
    if (!s) return '';
    const what = [s.effort && 'tænker mindre', s.ultracode === '' && 'uden hjælpere', s.ultracode === 'small' && 'færre hjælpere'].filter(Boolean).join(' og ');
    return `<div class="ad-saved"><span>Sparer: ${what}</span>${current && !S.activeChat?.own_choice ? '<button type="button" data-own-choice>Brug mit eget valg</button>' : ''}</div>`;
  }
  document.addEventListener('click', async (e) => {
    if (!e.target.closest?.('[data-own-choice]')) return;
    const cid = S.activeChatId;
    try {
      await ui.api(`/api/chats/${cid}/own-choice`, {});
      if (S.activeChat?.id === cid) S.activeChat.own_choice = true;
      ui.toast('Dit eget valg gælder resten af samtalen');
      window.__repaint();
    } catch (err) { ui.toast(err.message, true); }
  });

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
  // Spørgsmålet om Ultracode. Samme boks og ur, men et ja gælder kun denne besked.
  const stay = (label) => label.replace(/^Claude (?=.)/, '');
  function words({ offer, label, ultra }) {
    if (!ultra) return { tag: 'Forslag', title: `${name(offer)} passer bedre til opgaven`, why: [offer.why], yes: `Brug ${name(offer)}`, no: `Bliv ved ${stay(label)}`,
      left: (n) => (n ? `Vælger du ikke, går ${stay(label)} i gang om ${n} ${n === 1 ? 'sekund' : 'sekunder'}.` : `${stay(label)} går i gang nu.`) };
    return { tag: 'Ultracode', title: 'Må jeg slå Ultracode til?', yes: 'Ja, til denne opgave', no: 'Nej tak',
      why: [ultra.why, 'Flere hjælpere arbejder samtidig, og det bruger mere af dit forbrug.', ...(ultra.left == null ? [] : [`Der er ${ultra.left} % tilbage af de 5 timer.`])],
      left: (n) => (n ? `Svarer du ikke, går den i gang uden Ultracode om ${n} ${n === 1 ? 'sekund' : 'sekunder'}.` : 'Den går i gang uden Ultracode nu.') };
  }
  function card(q) {
    const w = words(q.advice), num = el('b', ''), ring = el('span', 'ad-ring', num), left = el('span', 'ad-left', '');
    ring.setAttribute('aria-hidden', 'true');
    const yes = ui.button(w.yes, () => answer(q, true), { cls: 'lead' }), no = ui.button(w.no, () => answer(q, false));
    const box = el('div', 'ad-box', el('div', 'ad-top', ring, el('div', 'ad-words', el('span', 'ad-tag', w.tag), el('p', 'ad-q', w.title), ...w.why.map((t) => el('p', 'ad-why', t)))), el('div', 'ad-go', yes, no), left);
    box.__tick = () => {
      const s = Math.max(0, q.advice.until - now()), n = Math.min(q.advice.wait, Math.ceil(s));
      num.textContent = n;
      ring.style.setProperty('--left', Math.min(1, s / q.advice.wait));
      left.textContent = w.left(n);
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
      const w = words(q.advice);
      host.setAttribute('aria-label', `${w.tag}: ${w.title} ${w.why[0]}`);
      story.follow();
    }
  }
  window.__every(() => { for (const b of document.querySelectorAll('.ad-box')) b.__tick?.(); }, 200, { hidden: true });
  // Mens der tænkes, og mens der tælles ned, spørges der oftere, så svaret ikke lader vente på sig.
  window.__every(() => { if (!document.hidden && holding(S.activeChatId)) window.__pollSoon?.(); }, 700);

  // --- Indstillinger ---
  const pick = ui.select('Tid til at svare', [['0', 'Slået fra'], ['15', '15 sekunder'], ['30', '30 sekunder'], ['60', '60 sekunder']], '30');
  pick.addEventListener('change', async () => {
    try { await ui.api('/api/advisor', { seconds: Number(pick.value) }, 'PUT'); await load(); } catch (err) { pick.value = String(wait); ui.toast(err.message, true); }
  });
  document.getElementById('advisor-box')?.append(el('div', 'u-group', pick.box, el('p', 'u-foot', 'Når du sender en opgave, vurderer hubben, om en anden model eller agent passer bedre. Gør den det, får du et forslag. Svarer du ikke i tide, går den, du selv har valgt, i gang. Er beskeden let, tænkes der mindre over netop den, uden at dit valg ændres. Er opgaven stor, spørger den, om den må slå Ultracode til. Det sker aldrig af sig selv.'),
    el('p', 'u-foot', 'Vurderingen tager nogle sekunder og bruger en lille smule af din kvote hos den, du har valgt. Egne modeller og Spørg alle er ikke med. Med Smart spørges der kun om Ultracode.')));
  const help = ui.select('Hjælpere bruger', [['cheap', 'Billigere model'], ['same', 'Samme som samtalen']], 'cheap');
  help.addEventListener('change', async () => {
    try { await ui.api('/api/advisor/helpers', { value: help.value }, 'PUT'); await load(); } catch (err) { help.value = helpers; ui.toast(err.message, true); }
  });
  document.getElementById('advisor-box')?.append(el('div', 'u-group', help.box, el('p', 'u-foot', 'Sætter Claude hjælpere i gang, bruger de en billigere model, så dit forbrug rækker længere. Er en del svær, kan den stadig vælge en større.')));
  ui.onView('advisor', () => load().then(() => { pick.value = String(wait); help.value = helpers; }).catch(() => {}));
  // Først efter login: ellers svarer hubben 401 allerede ved opstart.
  if (!document.getElementById('app-shell').classList.contains('hidden')) load().catch(() => {});
  window.addEventListener('aihub-login', () => load().catch(() => {}));
  window.__advisor = { wants, holding, row, fill, saved };
})();
