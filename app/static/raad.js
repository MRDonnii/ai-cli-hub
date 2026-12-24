// Flere agenter på samme besked: "Spørg alle", "Saml det bedste" og holdet, der deler en opgave.
(() => {
  const S = window.__chatState, story = window.__story, ui = window.__ui, acts = window.__actions;
  if (!S || !story || !ui || !acts) return;
  const { $, el } = ui;
  const input = $('chat-input');
  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const PATHS = {
    alle: '<circle cx="6.2" cy="7" r="2.300"/><circle cx="17.8" cy="7" r="2.300"/><circle cx="12" cy="17.500" r="2.300"/><path d="M8.500 7h7M7.400 9l3.400 6.400M16.600 9l-3.400 6.400"/>',
    saml: '<path d="M5.500 4.500c0 5.500 6.500 4.500 6.500 10M18.500 4.500c0 5.500-6.500 4.500-6.500 10M12 14v5.500M8.800 16.500l3.200 3.200 3.200-3.200"/>',
    klar: '<path d="m6 12.500 4 4L18 8"/>',
    obs: '<circle cx="12" cy="12" r="8"/><path d="M12 8v4.500M12 15.800v.1"/>',
    ned: '<path d="m7.500 10 4.500 4.500 4.500-4.500"/>',
    luk: '<path d="m7.500 7.500 9 9M16.500 7.500l-9 9"/>',
  };
  const svg = (name) => story.svg(PATHS[name]);
  const recall = (key, or) => { try { return JSON.parse(localStorage.getItem(key)) ?? or; } catch { return or; } };
  const remember = (key, value) => { try { localStorage.setItem(key, JSON.stringify(value)); } catch {} };

  const provider = (id) => S.catalog.providers.find((p) => p.id === id);
  const nameOf = (id) => provider(id)?.chat_name || provider(id)?.name || id;
  const family = (id) => String(id).split('-')[0];
  const ready = () => S.catalog.providers.filter((p) => p.connected && p.id !== 'auto');
  // Den agent, man taler med, svarer med den model, der er valgt under feltet. De andre med deres faste.
  const modelId = (p) => (p.id === $('chat-provider').value && $('chat-model').value) || p.default_model || '';
  const modelOf = (p) => window.__modelName(p.id, modelId(p));

  // --- Hvor langt hver enkelt er ---
  function line(a, i) {
    const name = esc(a.role ? ui.agentName(a.provider) : a.name || nameOf(a.provider));
    const who = a.role ? `<b>${esc(a.role)}</b><span class="rd-who">${name}</span>` : `<b>${name}</b>`;
    const dot = `<i class="rd-dot" style="--agent:${esc(provider(a.provider)?.color || 'var(--accent)')}"></i>`;
    const say = { wait: 'Venter', run: a.step ? story.now(a.step) : a.now || 'Tænker', done: '', failed: a.error || 'Kunne ikke svare', stopped: 'Stoppet' }[a.state];
    const end = a.state === 'done' ? `<span class="rd-time">${a.ms ? story.time(a.ms) : ''}</span><span class="rd-ic">${svg('klar')}</span>` : a.state === 'failed' ? `<span class="rd-ic">${svg('obs')}</span>` : '';
    const inner = `${dot}${who}<span class="rd-say${a.state === 'run' ? ' shine' : ''}">${esc(say)}</span>${end}`;
    // Et færdigt svar kan læses, mens de andre arbejder.
    return a.text ? `<details class="rd-line done" data-k="rd${i}"><summary>${inner}</summary><div class="md-body">${window.__markdown(a.text, false)}</div></details>`
      : `<div class="rd-line ${a.state}" data-k="rd${i}"${a.detail ? ` title="${esc(a.detail)}"` : ''}>${inner}</div>`;
  }
  const lines = (panel) => (panel ? `<div class="rd-lines">${panel.agents.map(line).join('')}</div>` : '');

  // --- Under svarene, når de er færdige ---
  const pickedBy = {};
  function mergeBy(alts) {
    const panel = S.activeChat?.panels?.[alts.of];
    const id = [pickedBy[alts.of], panel?.own, S.activeChat?.provider, alts.list[0].provider].find((x) => x !== 'auto' && provider(x)?.connected) || alts.list[0].provider;
    const used = panel?.agents.find((a) => a.provider === id), p = provider(id);
    return { provider: id, model: used?.model || p?.default_model || '', effort: used?.effort || p?.default_effort || '', surface: 'chat' };
  }
  // De svar, der er på samme udgave af spørgsmålet som det viste
  function peers(alts) {
    const wording = ({ turn: [q] }) => {
      const { content, attachments } = q.role === 'user' ? q : S.activeChat.messages.find((m) => m.id === alts.of) || {};
      return JSON.stringify([String(content || '').trim(), (attachments || []).map((a) => a.path)]);
    };
    const now = wording(alts.list[alts.at]);
    return alts.list.filter((x) => wording(x) === now);
  }
  // Før 4.18.1 blev en fejl kun gemt som tekst. Samme mønster står i branch.py.
  const OLD_ERROR = /^⚠️ (?:[^\n]+ svarede med en fejl:\n```|Mappen .+ findes ikke\.|Programmet .+ er ikke installeret|Ingen af agenterne kunne svare\.)|(?:^|\n\n)⚠️ (?:Svaret blev afbrudt:\n```|Ollama svarede ikke\.|Ollama på \S+ svarer ikke\.|Ollama afviste forbindelsen\.|Ollama meldte en fejl: |Der er ikke forbindelse til Ollama på |Der svarer noget på \S+, men det er ikke Ollama\.|Forbindelsen til Ollama blev afbrudt|Modellen findes ikke længere i Ollama\.|Der er ikke plads til modellen på maskinen)/;
  const bust = (m) => m.failed || OLD_ERROR.test(String(m.content || '').trim());
  function under(alts) {
    if (!alts) return '';
    const bad = (S.activeChat?.panels?.[alts.of]?.agents || []).filter((a) => a.state === 'failed' || a.state === 'stopped');
    const shown = alts.list[alts.at];
    const notes = shown.merged || !bad.length ? '' : `<div class="rd-notes">${bad.map((a) => `<p${a.detail ? ` title="${esc(a.detail)}"` : ''}>${svg('obs')}<span>${esc(a.name)} ${a.state === 'stopped' ? 'blev stoppet' : a.error === 'Blev afbrudt' ? 'blev afbrudt' : `svarede ikke · ${esc(a.error)}`}</span></p>`).join('')}</div>`;
    const same = peers(alts), answers = new Set(same.filter((x) => !x.live && !x.merged && !bust(x.turn.at(-1))).map((x) => x.provider));
    if (!alts.newest || alts.busy || answers.size < 2 || same.some((x) => x.merged)) return notes;
    return `${notes}<div class="rd-do"><button type="button" class="rd-merge" data-rd="merge">${svg('saml')}<span>Saml det bedste</span></button><button type="button" class="rd-by" data-rd="by" aria-label="Vælg, hvem der samler">med ${esc(nameOf(mergeBy(alts).provider))}${svg('ned')}</button></div>`;
  }

  function counts(quota, model) {
    const only = quota.label.match(/gemini|claude\/gpt/i)?.[0].toLowerCase();
    return ui.counts(quota, model) && (!only || (only === 'claude/gpt' ? !/gemini/i.test(model) : model.toLowerCase().includes(only)));
  }
  // Hvor meget hver har tilbage, som en lille tekst på rækkerne
  const left = (rows) => ui.api('/api/usage').then(({ subscriptions = [] }) => {
    for (const s of subscriptions) {
      const value = rows[s.chat_provider]?.querySelector('.u-s');
      const quotas = value ? (s.windows || []).filter((w) => counts(w, modelId(provider(s.chat_provider)))) : [];
      if (!quotas.length) continue;
      const used = Math.max(...quotas.map((w) => w.used_percent));
      value.textContent = [value.textContent, used >= 100 ? 'brugt op' : `${Math.round(100 - used)} % tilbage`].filter(Boolean).join(' · ');
    }
  }).catch(() => {});

  function chooseMerger(alts) {
    const rows = {};
    const list = ready().map((p) => (rows[p.id] = ui.row({ color: p.color || 'var(--accent)', title: nameOf(p.id), sub: modelOf(p) || ' ', arrow: false, run: () => { pickedBy[alts.of] = p.id; me.close(); window.__repaint(); } })));
    const me = ui.sheet({ title: 'Hvem skal samle?', body: el('div', 'rd-sheet', ui.note('Den, du vælger, læser alle svarene og skriver ét samlet svar.', 'soft'), ui.list(...list)) });
    left(rows);
  }

  // ==================== Spørg alle ====================
  const mark = $('rd-mark');
  let on = null, at = S.activeChatId || ''; // dem, den næste besked går til, og samtalen, det gælder ('' er forsiden)
  const kept = {}; // valget i de samtaler, der ikke er åbne
  function use(ids, cid = at) {
    if (cid !== at) { kept[cid] = ids; return; }
    on = ids?.length > 1 ? ids : null;
    mark.classList.toggle('hidden', !on);
    mark.innerHTML = on ? `<button type="button" class="rd-names" data-rd="open" aria-label="Spørg alle: ${esc(on.map(nameOf).join(', '))}. Tryk for at ændre">${svg('alle')}<b>Spørg alle</b><span>${esc(on.map(nameOf).join(', '))}</span></button><button type="button" class="rd-off" data-rd="off" aria-label="Slå Spørg alle fra" title="Slå fra">${svg('luk')}</button>` : '';
  }
  // En anden samtale er åbnet. Valget bliver i den gamle, medmindre den nye lige er lavet ud fra det, der står i feltet.
  function move(cid, along) {
    if (cid === at) return;
    const mine = along ? on : kept[cid];
    if (!along) kept[at] = on;
    delete kept[cid];
    at = cid;
    use(mine);
  }
  function chosen() {
    const all = ready().map((p) => p.id), before = recall('aihub_spoerg_alle', []).filter((id) => all.includes(id));
    // Første gang: én af hver slags. Modellen på ens egen maskine er langsom, så den vælger man selv til.
    return before.length > 1 ? before : all.filter((id, i) => family(id) !== 'ollama' && all.findIndex((x) => family(x) === family(id)) === i);
  }
  function openAsk() {
    const all = ready();
    if (all.length < 2) { ui.sheet({ title: 'Spørg alle', body: el('div', 'rd-sheet', ui.note('Der skal være logget ind på mindst to agenter. Det kan du gøre under Konti og login.')) }); return; }
    const pick = new Set(on || chosen()), rows = {};
    const go = ui.button('', () => {
      const ids = all.map((p) => p.id).filter((id) => pick.has(id));
      remember('aihub_spoerg_alle', ids);
      use(ids);
      me.close();
      if (!ui.phone.matches) input.focus();
    }, { cls: 'lead full' });
    const show = () => { go.disabled = pick.size < 2; go.firstChild.textContent = pick.size < 2 ? 'Vælg mindst to' : `Spørg ${pick.size === 2 ? 'begge' : `alle ${pick.size}`}`; };
    const list = all.map((p) => (rows[p.id] = ui.row({ color: p.color || 'var(--accent)', title: nameOf(p.id), sub: modelOf(p) || ' ', on: pick.has(p.id), onToggle: (yes) => { if (yes) pick.add(p.id); else pick.delete(p.id); show(); } })));
    show();
    const me = ui.sheet({ title: 'Spørg alle', body: el('div', 'rd-sheet', ui.note('Din næste besked går til dem alle på én gang. De svarer kun og kan ikke ændre noget. Bagefter kan du blade mellem svarene eller få dem samlet til ét.', 'soft'), ui.list(...list)), foot: go });
    left(rows);
  }
  // Beskeden sendes nu. Næste besked går igen kun til den, man taler med.
  function take(cid) { const ids = cid === at ? on : kept[cid]; use(null, cid); return ids; }
  const start = (ids, own) => ids && { agents: [...ids].sort((a, b) => (b === own) - (a === own)).map((id) => ({ provider: id, name: nameOf(id), state: 'run' })) };

  // ==================== Et hold på samme opgave ====================
  const TEAM = [
    ['plan', 'Lægger planen', 'Læs opgaven, og læg den bedste plan.', 'claude'],
    ['work', 'Udfører', 'Udfør planen helt færdigt.', 'codex'],
    ['look', 'Ser efter', 'Gå det igennem, prøv det, og ret fejl.', 'agy'],
  ];
  function openTeam() {
    if (window.__chatBusy()) { ui.toast('Vent, til svaret er færdigt'); return; }
    const all = ready(), saved = recall('aihub_hold', {});
    const files = [...S.attachments];
    // Det hele gælder den samtale og den mappe, der var valgt, da vinduet blev åbnet
    const at = S.activeChatId, cwd = $('chat-cwd').value, mode = $('chat-mode').value || 'auto', project = $('chat-project-sel')?.value || '', before = input.value;
    let cid = at;
    const task = ui.field('Opgaven', { tag: 'textarea', value: input.value.trim(), placeholder: 'Skriv, hvad de skal løse sammen' });
    task.style.resize = 'none';
    const picks = TEAM.map(([key, label, , fam]) => {
      const first = all.find((p) => family(p.id) === fam) || all[0];
      const old = saved[key] === '' || all.some((p) => p.id === saved[key]) ? saved[key] : first?.id;
      return ui.select(label, [...all.map((p) => [p.id, ui.agentName(p.id)]), ['', 'Ingen']], old);
    });
    ui.form({
      title: 'Flere agenter på opgaven', submitText: 'Start',
      fields: [ui.note('De arbejder efter hinanden og bygger videre på det, den forrige har lavet.', 'soft'), files.length && ui.note(files.length === 1 ? 'Filen i skrivefeltet følger med.' : `De ${files.length} filer i skrivefeltet følger med.`, 'soft'), task.box, ...picks.map((s) => s.box)].filter(Boolean),
      submit: async () => {
        const prompt = task.value.trim();
        const agents = TEAM.map(([, role, instructions], i) => ({ role: window.__t(role), instructions: window.__t(instructions), provider: picks[i].value, model: '', mode })).filter((a) => a.provider);
        if (!prompt) throw new Error('Skriv, hvad opgaven er.');
        if (!agents.length) throw new Error('Vælg mindst én agent.');
        remember('aihub_hold', Object.fromEntries(TEAM.map(([key], i) => [key, picks[i].value])));
        if (cid && (S.activeRuns[cid] || S.chats.find((c) => c.id === cid)?.running)) throw new Error('Vent, til svaret er færdigt.');
        cid ||= (await ui.api('/api/chats', { title: 'Ny opgave', cwd, provider: agents[0].provider, project_id: project })).chat.id;
        const res = await fetch(`/api/chats/${cid}/team`, { method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ prompt, strategy: 'pipeline', cwd, agents, attachments: files, pick: acts.shown(cid) }) });
        if (!res.ok) throw new Error('Holdet kunne ikke startes. Prøv igen.');
        // Når den første linje er her, er holdet i gang i hubben, og samtalen følger det selv.
        const reader = res.body.getReader();
        const decoder = new TextDecoder();
        let first = '';
        for (let part; !first.includes('\n\n') && !(part = await reader.read()).done;) first += decoder.decode(part.value, { stream: true });
        reader.cancel().catch(() => {});
        const said = JSON.parse(first.split('\n\n')[0].slice(5) || '{}');
        if (said.type === 'error') throw new Error(said.message);
        if (!said.type) throw new Error('Holdet svarede ikke. Se efter i samtalen, om det er i gang, før du prøver igen.');
        if (S.activeChatId !== at) { ui.toast('Holdet er i gang i den anden samtale.', false, 'Åbn', () => window.__openChat(cid)); return; }
        if (input.value === before) input.value = ''; // det, der er skrevet imens, bliver
        window.__setAttachments(S.attachments.filter((a) => !files.some((f) => f.path === a.path)));
        input.dispatchEvent(new Event('input', { bubbles: true }));
        await window.__openChat(cid);
        story.toEnd();
      },
    });
    if (!task.value && !ui.phone.matches) task.focus();
  }

  // ==================== Tryk ====================
  document.addEventListener('click', (e) => {
    const b = e.target.closest?.('[data-rd]');
    if (!b) return;
    const what = b.dataset.rd, row = b.closest('.msg-row')?.__row;
    if (what === 'open') openAsk();
    else if (what === 'off') use(null);
    else if (what === 'by') chooseMerger(row.msg.alts);
    else if (what === 'merge') acts.again(b.closest('.msg-row'), 'merge', mergeBy(row.msg.alts));
  });
  $('chat-raad-btn')?.addEventListener('click', openAsk);
  $('chat-team-btn')?.addEventListener('click', openTeam);

  window.__raad = { lines, under, take, use, move, start, openAsk, openTeam };
  if ($('chat-messages').querySelector('.msg-row')) window.__repaint();
})();
