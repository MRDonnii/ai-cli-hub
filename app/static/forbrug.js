// Måleren ved skrivefeltet: den valgte agents mest brugte grænse, og med ét tryk et overblik over samtalen og alle konti.
(() => {
  const ui = window.__ui, st = window.__chatState;
  const { $, el } = ui;
  const meter = document.querySelector('.fb-meter'), panel = document.querySelector('.fb-panel'), field = document.querySelector('.composer-shell');
  if (!meter) return;
  const RING = 100;
  meter.innerHTML = `<svg aria-hidden="true" viewBox="0 0 36 36"><circle cx="18" cy="18" r="15"/><circle class="fb-arc" cx="18" cy="18" r="15" pathLength="${RING}" transform="rotate(-90 18 18)"/></svg><span aria-hidden="true"></span>`;
  const arc = meter.querySelector('.fb-arc'), number = meter.querySelector('span');
  panel.setAttribute('role', 'dialog');
  panel.setAttribute('aria-label', 'Forbrug');
  panel.tabIndex = -1;

  let usage = null, host = null, sheet = null, failed = false;
  const guest = () => document.body.classList.contains('is-guest');
  const provider = () => $('chat-provider').value;
  const account = (id) => usage?.subscriptions?.find((s) => s.chat_provider === id);
  const live = (s) => s?.status === 'ok' && s.windows?.length > 0;
  const current = (s) => s.windows.filter((w) => !(Date.parse(w.resets_at) < Date.now())); // tallet gælder ikke mere, når grænsen er nulstillet
  const top = (list) => list.reduce((a, b) => {
    if (!a || b.used_percent > a.used_percent) return b;
    if (b.used_percent === a.used_percent && (Date.parse(b.resets_at) || 0) > (Date.parse(a.resets_at) || 0)) return b;
    return a;
  }, null);

  // Vælger hubben selv agenten, vises den, der svarede sidst i samtalen.
  const messages = () => { const c = st.activeChat; return c ? window.__actions?.path(c.messages, st.activeRuns[c.id]) || c.messages : []; };
  function agent() {
    const id = provider(), m = $('chat-model');
    if (id !== 'auto') return { id, model: `${m.value} ${m.selectedOptions[0]?.textContent || ''}` };
    const last = messages().findLast((x) => x.role === 'assistant' && x.provider && !x.aside);
    // Er den konto fjernet, er der ingen tal at vise for den.
    return last && !st.catalog.providers.find((p) => p.id === last.provider)?.hidden ? { id: last.provider, model: last.model || '' } : { id, model: '' };
  }

  // De grænser, der gælder den valgte model. En grænse for en anden model skal ikke farve måleren.
  function counting(s) {
    if (!live(s)) return [];
    const by = agent(), model = s.chat_provider === by.id ? by.model : '';
    return current(s).filter((w) => ui.counts(w, model) && (!/^agy/.test(s.chat_provider) || (/orchestrator/i.test(model) && /opus|claude/i.test(model)) || w.label.includes(/claude|gpt|opus/i.test(model) ? 'Claude' : 'Gemini')));
  }

  // --- Denne samtale ---
  // Codex melder det samlede tal for hele samtalen hver gang, og ældre svar fra Gemini gør også (total_tokens). De andre melder kun det ene svar.
  function talk() {
    const pid = agent().id, kind = document.documentElement.classList.contains('chat-surface') ? 'chat' : 'agent';
    const out = { used: 0, size: 0, tokens: 0 }, before = {};
    let model = '';
    for (const m of st.activeChat?.messages || []) {
      const u = m.usage;
      if (m.role !== 'assistant' || !u) continue;
      const all = ['input_tokens', 'cache_read_input_tokens', 'cache_creation_input_tokens', 'output_tokens'].reduce((n, k) => n + (Number(u[k]) || 0), 0);
      if (/^codex/.test(m.provider) || u.total_tokens || (m.provider === 'ollama' && m.surface !== 'chat')) {
        const key = `${m.provider} ${m.sid || ''}`;
        out.tokens += all >= (before[key] || 0) ? all - (before[key] || 0) : all;
        before[key] = all;
      } else out.tokens += all;
    }
    // Hukommelsen er den, samtalen fortsætter med: kun det viste svar tæller, når der er flere at vælge imellem.
    // Efter en nedkortning kendes tallet først ved det næste svar.
    const path = messages(), after = st.activeChat?.compact?.after_id;
    for (const m of path.slice(path.findLastIndex((x) => x.compact_boundary || (after && x.id === after)) + 1)) {
      const u = m.usage;
      if (m.role !== 'assistant' || !u) continue;
      if (m.aside || m.provider !== pid || (m.surface && m.surface !== kind)) continue;
      const last = u.context || (u.iterations?.length && { used: ['input_tokens', 'cache_read_input_tokens', 'cache_creation_input_tokens', 'output_tokens'].reduce((n, k) => n + (Number(u.iterations.at(-1)[k]) || 0), 0) });
      if (!last?.used) continue;
      out.size = last.size || (m.model === model ? out.size : 0); // et stoppet svar når ikke at melde, hvor meget der er plads til
      out.used = last.used;
      model = m.model;
    }
    out.percent = out.size ? Math.min(100, (out.used / out.size) * 100) : null;
    return out;
  }
  const count = (n) => (n >= 1e6 ? `${(n / 1e6).toLocaleString('da-DK', { maximumFractionDigits: 1 })} mio.` : (n >= 1e4 ? Math.round(n / 1000) * 1000 : n).toLocaleString('da-DK'));
  const line = (name, value, used, note) => el('div', 'u-quota', el('span', '', name), el('b', '', value), used !== null && ui.bar(used), note && el('small', '', note));

  function talkPart(t) {
    const rows = [];
    if (t.used) {
      const full = t.percent >= 75 && agent().id !== 'ollama' ? ' Når den er fuld, laver agenten selv et kort resumé og arbejder videre.' : '';
      rows.push(t.size ? line('Agentens hukommelse', `${Math.round(t.percent)} % fyldt`, t.percent, `${count(t.used)} af ${count(t.size)} ordstykker.${full}`)
        : line('Agentens hukommelse', `${count(t.used)} ordstykker`, null, ''));
    }
    if (t.tokens) rows.push(line('Læst og skrevet i alt', `${count(t.tokens)} ordstykker`, null, 'Agenten læser samtalen igen hver gang, så tallet vokser hurtigt.'));
    return rows.length && el('section', 'fb-part', el('h3', '', 'Denne samtale'), ...rows);
  }

  // --- Kontiene ---
  const again = (s, name) => ui.button('Log ind', () => { shut(); window.__loginAccount(s.id); }, { name });
  function agentPart() {
    const { id } = agent(), s = account(id);
    if (id === 'auto') return el('section', 'fb-part', el('h3', '', 'Hubben vælger agenten'), ui.note('Grænserne for hver agent står herunder.', 'soft'));
    const head = (...more) => el('section', 'fb-part', el('h3', '', ui.agentName(id)), provider() === 'auto' && ui.note('Hubben vælger selv agenten. Denne svarede sidst.', 'soft'), ...more);
    if (!usage) return head(ui.note(failed ? 'Tallene kunne ikke hentes. Prøv igen om lidt.' : 'Henter …', 'soft'));
    if (!s) return head(ui.note('Ingen grænse', 'soft'));
    if (live(s)) return head(...s.windows.map((w) => (current(s).includes(w) ? ui.quota(w) : line(ui.quotaLabel(w.label), 'Er nulstillet', 0, ''))), ui.resets(s, { onBeforeAsk: shut }), ui.stale(s));
    if (s.status === 'ok') return head(ui.note('Der er ikke kommet tal endnu.', 'soft'));
    if (s.status === 'error') return head(ui.note('Tallene kunne ikke hentes. Prøv igen om lidt.', 'soft'));
    return head(ui.note(s.error || 'Ikke logget ind', 'soft'), el('div', 'u-btns', again(s, ui.shortAgent(s.name))));
  }
  function otherPart() {
    const rest = (usage?.subscriptions || []).filter((s) => s.chat_provider !== agent().id).sort((a, b) => Boolean(live(b)) - Boolean(live(a)));
    if (!rest.length) return null;
    return el('section', 'fb-part fb-others', el('h3', '', 'Andre konti'), ...rest.map((s) => {
      const name = ui.shortAgent(s.name), w = live(s) && (top(counting(s)) || top(current(s)) || { used_percent: 0 });
      const used = w && `${Math.round(w.used_percent)} % brugt`;
      const reset = w && ui.reset(w.resets_at);
      return el('div', 'fb-row',
        el('div', 'fb-who',
          el('span', '', name),
          el('small', '', w ? (w.label ? `${ui.quotaLabel(w.label)}: ${used}` : used) : s.status === 'ok' ? 'Der er ikke kommet tal endnu' : s.status === 'error' ? 'Tallene kunne ikke hentes' : s.error || 'Ikke logget ind'),
          w && ui.bar(w.used_percent),
          reset && el('small', 'fb-reset', reset)),
        w ? ui.button('Brug', () => { shut(); window.__pickQuotaAgent(s.chat_provider); paint(); }, { name }) : !['ok', 'error'].includes(s.status) && again(s, name));
    }));
  }
  function footPart() {
    const fresh = ui.button('Hent igen', () => window.__refreshUsage(true).catch(() => {}), { icon: 'refresh' });
    fresh.dataset.bliv = ''; // overblikket bliver åbent
    fresh.classList.add('fb-again');
    return el('div', 'fb-foot', failed && usage && ui.note('Nye tal kunne ikke hentes. Prøv igen om lidt.', 'soft'), ui.button('Se alt forbrug', () => { shut(); ui.open('usage'); }), window.__modeller && ui.button('Modeller & tokens', () => { shut(); window.__modeller.open(); }), fresh,
      usage?.updated_at && el('small', '', `Hentet ${ui.when(new Date(usage.updated_at * 1000))}`));
  }

  let drawn = '';
  function draw() {
    if (!host) return;
    const t = talk();
    const key = JSON.stringify([usage, failed, t, provider(), agent(), Math.floor(Date.now() / 60000)]);
    if (drawn === key && host.childElementCount) return;
    drawn = key;
    // Står man med tastaturet på en knap, bliver man stående på den samme.
    const at = [...host.querySelectorAll('button')].indexOf(document.activeElement), y = host.scrollTop;
    const mine = talkPart(t);
    host.replaceChildren(...[mine, !guest() && agentPart(), !guest() && otherPart(), !guest() && footPart(), guest() && !mine && ui.note('Der er ikke noget at vise endnu.', 'soft')].filter(Boolean));
    host.scrollTop = y;
    if (at >= 0) host.querySelectorAll('button')[at]?.focus({ preventScroll: true });
  }

  // --- Selve måleren ---
  let shown = '';
  function paint() {
    const { id } = agent(), s = guest() ? null : account(id), w = top(counting(s)), t = talk();
    const waiting = !usage && !guest() && !failed && !/^(ollama|auto)$/.test(id);
    // Uden grænser viser ringen, hvor fyldt samtalens hukommelse er.
    const used = w ? w.used_percent : live(s) ? 0 : !s && !waiting && !failed ? t.percent : null;
    // Kommer der tal her igen, bliver pladsen stående, så intet flytter sig.
    const lost = !guest() && used === null && (s ? s.status === 'error' : failed || id === 'auto');
    const key = JSON.stringify([id, used, waiting, lost, w?.label, guest()]);
    if (key !== shown) {
      shown = key;
      const pct = used === null ? '' : Math.round(used);
      number.textContent = pct === '' ? (lost ? '–' : '') : String(pct);
      arc.style.strokeDasharray = `${pct === '' ? 0 : Math.max(pct ? 2 : 0, Math.min(RING, used))} 200`;
      meter.className = `fb-meter ${used === null ? '' : ui.level(used)}${lost ? ' none' : pct === '' && !waiting ? ' bare' : ''}`;
      const name = ui.agentName(id);
      const words = w ? `${name} har brugt ${pct} %. Grænse: ${ui.quotaLabel(w.label).toLowerCase()}` : live(s) ? `${name} har brugt 0 %` : pct !== '' ? `Agentens hukommelse er ${pct} % fyldt` : lost && id !== 'auto' ? 'Tallene kunne ikke hentes' : '';
      meter.title = words || 'Forbrug';
      meter.setAttribute('aria-label', words ? `Forbrug. ${words}` : 'Forbrug');
      const row = $('chat-quota-btn');
      if (row) row.textContent = w ? `Forbrug lige nu · ${pct} %` : 'Forbrug lige nu';
    }
    draw();
    // Er der kommet et nyt svar i den åbne samtale, ses der efter nye tal.
    const c = st.activeChat, last = c?.messages?.at(-1), now = c && last?.role === 'assistant' ? `${c.id} ${last.id}` : '';
    if (c && c.id === seen.chat && now && now !== seen.answer) look();
    seen = { chat: c?.id, answer: now || (c?.id === seen.chat ? seen.answer : '') };
  }
  let seen = {};
  const look = () => { if (!guest()) window.__refreshUsage().catch(() => {}); };

  // --- Åbn og luk ---
  function shut() {
    sheet?.close();
    if (!panel.classList.contains('hidden')) document.body.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true }));
  }
  function place() {
    const box = field.getBoundingClientRect(), at = meter.getBoundingClientRect();
    const above = at.top - 20, below = innerHeight - box.bottom - 14;
    panel.style.maxHeight = '';
    const down = panel.scrollHeight > above && below > above;
    panel.classList.toggle('fb-below', down);
    panel.style.maxHeight = `${Math.max(160, down ? below : above)}px`;
  }
  function openSheet() {
    host = el('div', 'fb-body');
    drawn = '';
    draw();
    look();
    sheet = ui.sheet({ title: 'Forbrug', body: host, onClose: () => { host = sheet = null; } });
  }
  meter.addEventListener('click', (e) => {
    if (!ui.phone.matches) return;
    e.stopImmediatePropagation();
    openSheet();
  }, true);
  // Kører efter, at shell.js har vist eller skjult feltet
  meter.addEventListener('click', () => {
    const open = !panel.classList.contains('hidden');
    host = open ? panel : null;
    if (!open) return;
    drawn = '';
    draw();
    place();
    look();
    panel.scrollTop = 0;
    panel.focus({ preventScroll: true });
  });
  panel.addEventListener('keydown', (e) => { if (e.key === 'Escape') setTimeout(() => meter.focus(), 0); });
  new MutationObserver(() => { if (panel.classList.contains('hidden') && host === panel) host = null; }).observe(panel, { attributes: true, attributeFilter: ['class'] });
  addEventListener('resize', () => { if (host === panel) place(); });
  // Rækken i samtalens menu åbner det samme overblik. Menuen skal nå at lukke først.
  $('chat-quota-btn')?.addEventListener('click', () => setTimeout(open, 0));
  const open = () => { if (ui.phone.matches) openSheet(); else if (panel.classList.contains('hidden')) meter.click(); };

  for (const id of ['chat-provider', 'chat-model']) $(id).addEventListener('change', () => setTimeout(paint, 0));
  window.__every(() => { if (!document.hidden) paint(); }, 2000);
  window.__forbrug = { paint, open, usage: (data) => { usage = data; failed = false; paint(); }, failed: () => { failed = true; paint(); } };
  paint();
  // Hubben kan have svaret, før denne fil var klar.
  if (!usage && st.catalog?.providers?.length) look();
})();
