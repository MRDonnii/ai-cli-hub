// Spørgsmål til brugeren: valg, planer og tilladelser. Boksen står nederst i samtalen, til der er svaret på en af enhederne.
// Claude venter imens. De andre agenter skriver spørgsmålet som en blok i svaret, og så bliver svaret den næste besked.
(() => {
  const ui = window.__ui, S = window.__chatState, story = window.__story;
  if (!ui || !S || !story) return;
  const { el } = ui;
  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const CHECK = '<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="m5 12.500 4.500 4.500L19 7.500"/></svg>';
  const MODES = { auto: 'Arbejder selv', 'accept-edits': 'Må rette filer', manual: 'Spørger først' };
  const waiting = new Map(); // samtale -> det, der venter på svar
  const drafts = new Map(); // det, man har valgt, men ikke sendt. Bliver stående, når man skifter samtale
  let serial = 0;

  // --- Hvad der venter ---
  const ids = (list) => (list || []).map((a) => a.id).join();
  function set(cid, list, mode) {
    const was = ids(waiting.get(cid));
    if (list?.length) waiting.set(cid, list); else waiting.delete(cid);
    if (cid !== S.activeChatId) return;
    const pick = document.getElementById('chat-mode');
    if (mode && pick && pick.value !== mode) {
      pick.value = mode;
      if (S.activeChat) S.activeChat.mode = mode;
      window.__renderThreads?.();
    }
    if (was !== ids(list) && S.activeChat?.id === cid) window.__repaint();
  }
  let asking = '';
  // Listen med samtaler siger, hvad der venter. Er det nyt for siden, hentes det.
  async function list(chats) {
    const cid = S.activeChatId, c = chats.find((x) => x.id === cid);
    if (!c || asking === cid || (c.ask?.ids || '') === ids(waiting.get(cid))) return;
    asking = cid;
    try { const d = await ui.api(`/api/chats/${cid}/ask`); set(cid, d.asks, d.mode); } catch {} finally { asking = ''; }
  }
  const open = (cid) => waiting.get(cid)?.[0] || null;

  async function reply(cid, ask, body) {
    try {
      const d = await ui.api(`/api/chats/${cid}/ask`, { id: ask.id, ...body });
      drafts.delete(ask.id);
      set(cid, d.asks, d.mode);
      return true;
    } catch (err) {
      ui.toast(err.message, true);
      const d = await ui.api(`/api/chats/${cid}/ask`).catch(() => null);
      if (d) set(cid, d.asks, d.mode);
      return false;
    }
  }
  // En almindelig besked, mens boksen er åben, er svaret på den.
  function text(cid, words, files) {
    const all = [words, ...(files || []).map((f) => `Fil: ${f.name} (${f.path})`)].filter(Boolean).join('\n');
    const ask = open(cid), draft = ask && drafts.get(ask.id);
    const answers = draft && ask.kind === 'question' ? ask.questions.map((q, i) => said(q, draft, i)) : [];
    if (answers.length && answers.every(Boolean)) answers[draft.at] = '';
    return reply(cid, ask, { action: 'text', text: all, answers });
  }

  // Feltet vokser med teksten. Er boksen ikke på siden endnu, er der intet at måle.
  const grow = (field) => { field.style.height = 'auto'; if (field.scrollHeight) field.style.height = `${Math.min(160, field.scrollHeight)}px`; };

  // --- Boksen med spørgsmål ---
  const start = (id, n) => {
    if (!drafts.has(id)) drafts.set(id, { at: 0, picks: Array.from({ length: n }, () => new Set()), other: Array(n).fill(''), free: Array(n).fill(false) });
    return drafts.get(id);
  };
  const said = (q, st, i) => [...q.options.filter((_, k) => st.picks[i].has(k)).map((o) => o.label), st.free[i] ? st.other[i].trim() : ''].filter(Boolean).join(', ');

  function questionBox(id, questions, { send, skip }) {
    const st = start(id, questions.length), box = el('div', 'sp-box'), n = questions.length, name = `sp${serial += 1}`;
    const born = Date.now();
    let focusItem = () => {};
    let sending = false;
    const done = (i) => Boolean(said(questions[i], st, i));
    const all = () => questions.every((_, i) => done(i));
    async function finish(run) {
      if (sending) return;
      sending = true;
      box.classList.add('sp-busy');
      if (!(await run())) { sending = false; box.classList.remove('sp-busy'); }
    }
    const sendAll = () => finish(() => send(questions.map((q, i) => said(q, st, i))));
    function go(to, focus = true) {
      st.at = Math.max(0, Math.min(n - 1, to));
      draw();
      if (focus) focusItem();
    }
    function next() {
      if (!done(st.at)) return;
      if (st.at < n - 1) go(st.at + 1);
      else if (all()) sendAll(); else go(questions.findIndex((_, i) => !done(i)));
    }
    function draw() {
      const i = st.at, q = questions[i], last = i === n - 1;
      const items = q.options.map((o, k) => {
        const b = el('button', 'sp-opt', el('span', 'sp-mark', ''), el('span', 'sp-words', el('b', '', o.label), o.description ? el('small', '', o.description) : null), el('kbd', '', String(k + 1)));
        b.type = 'button';
        b.firstChild.innerHTML = CHECK;
        b.setAttribute('role', q.multi ? 'checkbox' : 'radio');
        b.addEventListener('click', () => { pick(k); });
        b.addEventListener('focus', () => peek(k));
        b.addEventListener('mouseenter', () => peek(k));
        return b;
      });
      const field = el('textarea', 'sp-field');
      field.rows = 1;
      field.placeholder = q.options.length ? 'Andet: skriv dit eget svar' : 'Skriv dit svar';
      field.setAttribute('aria-label', field.placeholder);
      field.value = st.other[i];
      const own = el('div', 'sp-opt sp-own', el('span', 'sp-mark', ''), field);
      own.firstChild.innerHTML = CHECK;
      const fit = () => grow(field);
      field.addEventListener('input', () => {
        st.other[i] = field.value;
        st.free[i] = Boolean(field.value.trim());
        if (st.free[i] && !q.multi) st.picks[i].clear();
        fit(); mark();
      });
      own.addEventListener('click', () => field.focus());
      const view = q.options.some((o) => o.preview) ? el('pre', 'sp-peek') : null;
      if (view) view.setAttribute('aria-live', 'polite');
      function peek(k) {
        if (!view) return;
        const words = q.options[k]?.preview || '';
        view.hidden = !words;
        if (view.textContent !== words) view.textContent = words;
      }
      function pick(k) {
        const mine = st.picks[i], had = mine.has(k);
        if (q.multi) { if (had) mine.delete(k); else mine.add(k); } else {
          mine.clear(); mine.add(k);
          st.free[i] = false;
        }
        peek(k); mark();
      }
      const forward = ui.button('', next, { cls: 'lead' });
      const tabs = n > 1 ? el('div', 'sp-tabs', questions.map((x, k) => {
        const t = el('button', 'sp-tab', el('span', '', x.header || `Spørgsmål ${k + 1}`));
        t.type = 'button';
        t.setAttribute('aria-current', k === i ? 'step' : 'false');
        t.addEventListener('click', () => go(k));
        return t;
      })) : null;
      function mark() {
        items.forEach((b, k) => { b.setAttribute('aria-checked', String(st.picks[i].has(k))); });
        own.classList.toggle('on', st.free[i]);
        // Kun ét af valgene er med i tab-rækken, resten nås med pilene
        const first = Math.max(0, items.findIndex((_, k) => st.picks[i].has(k)));
        items.forEach((b, k) => { b.tabIndex = q.multi || k === first ? 0 : -1; });
        forward.disabled = !done(i);
        forward.querySelector('span:last-child').textContent = last ? 'Send svar' : 'Næste';
        tabs?.childNodes.forEach((t, k) => t.classList.toggle('done', done(k)));
      }
      const head = el('p', 'sp-q', window.__raa(q.question));
      head.id = `${name}q`;
      const group = el('div', 'sp-opts', items, own);
      group.setAttribute('role', q.multi ? 'group' : 'radiogroup');
      group.setAttribute('aria-labelledby', head.id);
      box.replaceChildren(...[
        tabs || (q.header ? el('div', 'sp-tag', window.__raa(q.header)) : null), head, q.multi ? el('p', 'sp-hint', 'Du kan vælge flere') : null,
        el('div', `sp-main${view ? ' two' : ''}`, group, view),
        el('div', 'sp-foot', ui.button('Spring over', () => finish(skip), { cls: 'quiet' }), el('span', 'sp-gap'), n > 1 && i ? ui.button('Tilbage', () => go(i - 1)) : null, forward),
      ].filter(Boolean));
      peek(Math.max(0, q.options.findIndex((_, k) => st.picks[i].has(k))));
      if (view && view.hidden) peek(q.options.findIndex((o) => o.preview));
      mark(); fit();

      const row = [...items, field];
      focusItem = () => (items.find((b, k) => st.picks[i].has(k)) || (st.free[i] || !items.length ? field : items[0])).focus({ preventScroll: true });
      box.onkeydown = (e) => {
        if (e.isComposing || e.ctrlKey || e.metaKey || e.altKey) return;
        const at = row.indexOf(e.target), writing = e.target === field;
        const stop = () => { e.preventDefault(); e.stopPropagation(); };
        const early = Date.now() - born < 500; // boksen kom frem, mens der blev skrevet
        if (e.key === 'ArrowDown' && !writing) { stop(); (row[Math.min(row.length - 1, at + 1)] || row[0]).focus(); } else if (e.key === 'ArrowUp' && (!writing || field.selectionStart === 0)) { stop(); row[Math.max(0, at - 1)].focus(); } else if (e.key === 'Escape') {
          stop();
          if (writing && items.length) items[0].focus(); else if (!early) finish(skip);
        } else if (writing) { if (e.key === 'Enter' && !e.shiftKey) { stop(); next(); } } else if (n > 1 && e.key === 'ArrowRight') { stop(); if (!last) go(i + 1); } else if (n > 1 && e.key === 'ArrowLeft') { stop(); go(i - 1); } else if (early && e.key.length === 1) stop(); else if (/^[1-9]$/.test(e.key) && Number(e.key) <= row.length) {
          stop();
          const k = Number(e.key) - 1;
          row[k].focus();
          if (k < items.length) pick(k);
        } else if (e.key === 'Enter' && at >= 0) {
          stop();
          if (early) return;
          if (!q.multi || !done(i)) pick(at);
          next();
        } else if (at >= 0 && e.key.length === 1 && e.key !== ' ') field.focus(); // begynder man at skrive, er det sit eget svar
      };
    }
    draw();
    return { box, focus: () => focusItem() };
  }

  // --- En plan, der skal godkendes ---
  function noteField(ask, words) {
    const field = el('textarea', 'sp-field sp-note');
    field.rows = 1;
    field.placeholder = words;
    field.setAttribute('aria-label', words);
    field.value = drafts.get(ask.id)?.note || '';
    field.addEventListener('input', () => { drafts.set(ask.id, { note: field.value }); grow(field); });
    return field;
  }
  // Et tastetryk, der var ment til noget andet, må ikke sige ja. Spørgsmålet får fokus og ikke knappen, og de første sekunder virker tasterne ikke.
  const CALM = 1200;
  function heading(words) {
    const q = el('p', 'sp-q', words);
    q.tabIndex = -1;
    return { q, focus: () => q.focus({ preventScroll: true }) };
  }
  const tooSoon = (e, born) => {
    if (Date.now() - born > CALM || !(e.key === 'Enter' || e.key === ' ' || e.key === 'Escape') || !e.target.closest('button, .sp-q')) return false;
    e.preventDefault(); e.stopPropagation();
    return true;
  };
  function planBox(cid, ask) {
    const born = Date.now(), { q, focus } = heading('Skal jeg gå i gang med planen?');
    const words = el('div', 'md-body sp-plan-text');
    words.innerHTML = window.__markdown(ask.plan || 'Planen står i svaret ovenfor.');
    words.tabIndex = 0;
    const mode = el('select', 'sp-mode', Object.entries(MODES).map(([id, label]) => new Option(label, id, false, id === ask.next)));
    mode.setAttribute('aria-label', 'Når planen er godkendt');
    const field = noteField(ask, 'Skriv, hvad der skal ændres');
    const yes = ui.button('Godkend og gå i gang', () => reply(cid, ask, { action: 'approve', mode: mode.value }), { cls: 'lead' });
    const no = ui.button('Bliv ved med at planlægge', () => reply(cid, ask, { action: 'plan', text: field.value }));
    field.addEventListener('keydown', (e) => { if (e.key === 'Enter' && !e.shiftKey && !e.isComposing && field.value.trim()) { e.preventDefault(); no.click(); } });
    const box = el('div', 'sp-box', el('div', 'sp-tag', 'Plan'), q, words, field,
      el('div', 'sp-foot', no, el('span', 'sp-gap'), el('label', 'sp-after', el('span', '', 'Bagefter:'), mode), yes));
    box.addEventListener('keydown', (e) => tooSoon(e, born));
    return { box, focus };
  }

  // --- Må den det? ---
  function toolBox(cid, ask) {
    const field = noteField(ask, 'Hvis nej: skriv evt. hvorfor');
    const born = Date.now(), { q, focus } = heading(`${ask.helper ? 'En hjælper' : 'Claude'} vil ${ask.title}`);
    const act = (action) => () => reply(cid, ask, { action, text: action === 'deny' ? field.value : '' });
    const yes = ui.button('Tillad', act('allow'), { cls: 'lead' }), always = ui.button('Tillad altid i denne samtale', act('always')), no = ui.button('Nej', act('deny'), { cls: 'quiet' });
    const box = el('div', 'sp-box', el('div', 'sp-tag', 'Tilladelse'), q, ask.said ? el('p', 'sp-hint', window.__raa(ask.said)) : null,
      ask.detail ? el('pre', 'sp-peek sp-do', ask.detail) : null, field, el('div', 'sp-foot', no, el('span', 'sp-gap'), always, yes),
      ask.always ? el('p', 'sp-hint sp-scope', `"Tillad altid" gælder: ${ask.always}`) : null);
    const press = { 1: yes, 2: always, 3: no }; // tallene vælger kun knappen. Der trykkes med Enter
    box.addEventListener('keydown', (e) => {
      if (e.isComposing || e.ctrlKey || e.metaKey || e.altKey) return;
      if (e.target === field) {
        if (e.key === 'Enter' && !e.shiftKey && field.value.trim()) { e.preventDefault(); no.click(); }
        if (e.key === 'Escape') { e.stopPropagation(); focus(); }
        return;
      }
      if (tooSoon(e, born)) return;
      if (press[e.key]) { e.preventDefault(); e.stopPropagation(); press[e.key].focus(); }
      if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); no.click(); }
      const row = [yes, always, no], step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[e.key];
      if (step && row.includes(e.target)) { e.preventDefault(); row[(row.indexOf(e.target) + step + 3) % 3].focus(); }
    });
    return { box, focus };
  }

  // --- Plads i samtalen ---
  function row(cid) {
    const ask = open(cid);
    return ask && { key: `sp-${ask.id}`, cls: 'sp-row', html: '' };
  }
  const KINDS = { question: 'Claude har et spørgsmål', plan: 'Claude har en plan klar', tool: 'Claude beder om lov' };
  function show(host, made, label, more) {
    host.replaceChildren(made.box, ...(more ? [el('p', 'sp-hint sp-more', more)] : []));
    host.setAttribute('role', 'region');
    host.setAttribute('aria-label', label);
    host.__box = made;
    host.querySelectorAll('.sp-field').forEach(grow);
    tell(label);
    // Skriver man på noget, beholder man markøren. Ellers kan man svare med tasterne med det samme.
    const now = document.activeElement, input = document.getElementById('chat-input');
    if (matchMedia('(hover:hover) and (pointer:fine)').matches && !ui.phone.matches && document.hasFocus() && (now === document.body || (now === input && !input.value))) made.focus();
    const view = document.getElementById('chat-messages');
    // Hvor langt var der til bunden, før boksen kom? Læser man længere oppe, bliver man der.
    if (!story.sticks() && view.scrollHeight - host.offsetHeight - view.clientHeight - view.scrollTop > 80) return;
    if (host.offsetHeight > view.clientHeight) { story.letGo(); view.scrollTop += host.getBoundingClientRect().top - view.getBoundingClientRect().top - 8; } else story.toEnd();
  }
  const voice = el('div', 'sp-voice');
  voice.setAttribute('role', 'status');
  document.body.append(voice);
  const tell = (words) => { voice.textContent = ''; setTimeout(() => { voice.textContent = words; }, 80); };

  function fill() {
    const cid = S.activeChatId, ask = open(cid), box = document.getElementById('chat-messages');
    const host = ask && box?.querySelector(`[data-key="${CSS.escape(`sp-${ask.id}`)}"]`);
    const left = (waiting.get(cid)?.length || 1) - 1, more = left ? `${left} mere venter bagefter` : '';
    if (host && !host.__box) {
      const name = ask.helper ? KINDS[ask.kind].replace('Claude', 'En hjælper') : KINDS[ask.kind];
      show(host, ask.kind === 'question' ? questionBox(ask.id, ask.questions, {
        send: (answers) => reply(cid, ask, { action: 'answer', answers }), skip: () => reply(cid, ask, { action: 'skip' }),
      }) : ask.kind === 'plan' ? planBox(cid, ask) : toolBox(cid, ask), name, more);
    } else if (host) {
      const line = host.querySelector(':scope > .sp-more');
      if ((line?.textContent || '') !== more) { line?.remove(); if (more) host.append(el('p', 'sp-hint sp-more', more)); story.follow(); }
    }
    slots(cid, box);
  }

  // --- Spørgsmål, der står som en blok i svaret ---
  // Samme regler som i app/spoerg.py
  function read(code) {
    let data;
    try { data = JSON.parse(code); } catch { return null; }
    if (!Array.isArray(data?.questions) || !data.questions.length) return null;
    const out = [];
    for (const q of data.questions.slice(0, 6)) {
      if (!q || typeof q.question !== 'string' || !q.question.trim() || (q.options && !Array.isArray(q.options))) return null;
      out.push({ question: q.question, header: String(q.header || '').slice(0, 40), multi: Boolean(q.multiSelect), options: (q.options || []).filter((o) => o?.label).slice(0, 12).map((o) => ({ label: String(o.label), description: String(o.description || ''), preview: String(o.preview || '') })) });
    }
    return out;
  }
  const label = (q) => q.header || q.question;
  const write = (questions, answers) => (questions.length === 1 ? answers[0] : questions.map((q, i) => `${label(q)}: ${answers[i]}`).join('\n'));
  const SKIP = 'Jeg springer spørgsmålet over. Vælg selv det bedste.';
  // Svaret på hvert spørgsmål, læst tilbage fra den besked, der fulgte efter
  const answered = (questions, words) => questions.map((q, i) => {
    if (questions.length === 1) return words;
    const lines = words.split('\n'), at = lines.findIndex((l) => l.startsWith(`${label(q)}: `));
    if (at < 0) return '';
    const end = lines.findIndex((l, k) => k > at && questions.some((x, m) => m !== i && l.startsWith(`${label(x)}: `)));
    return lines.slice(at, end < 0 ? undefined : end).join('\n').slice(label(q).length + 2);
  });
  function lockedHtml(questions, words = '') {
    const all = answered(questions, words);
    return `<div class="sp-box sp-locked">${questions.map((q, i) => {
      let rest = all[i];
      const hit = new Set([...q.options].sort((a, b) => b.label.length - a.label.length).filter((o) => {
        const parts = `, ${rest}, `;
        if (!parts.includes(`, ${o.label}, `)) return false;
        rest = parts.replace(`, ${o.label}, `, ', ').replace(/^, |, $/g, '');
        return true;
      }).map((o) => o.label));
      return `<div class="sp-old"><p class="sp-q">${esc(window.__raa(q.question))}</p><div class="sp-chips">${q.options.map((o) => `<span${hit.has(o.label) ? ' class="on"' : ''}>${hit.has(o.label) ? CHECK : ''}${esc(o.label)}</span>`).join('')}</div></div>`;
    }).join('')}</div>`;
  }
  function slot(code) {
    const questions = read(code);
    return questions && `<div class="sp-slot" data-filled data-k="sp${esc(code.length)}" data-sp="${esc(JSON.stringify(questions))}">${lockedHtml(questions)}</div>`;
  }
  function slots(cid, box) {
    const found = [...(box?.querySelectorAll('.sp-slot') || [])];
    if (!found.length) return;
    const rows = [...box.children].filter((n) => n.dataset.key);
    const busy = window.__chatBusy() || S.streamingChats.has(cid);
    for (const node of found) {
      const mine = node.closest('.msg-row'), after = rows.slice(rows.indexOf(mine) + 1).find((r) => r.classList.contains('user'));
      const free = !busy && !after && mine === rows[rows.length - 1] && node === found[found.length - 1];
      const state = `${free ? `aaben ${cid}` : `last ${after?.__copy || ''}`}${node.dataset.sp}`;
      if (node.__state === state) continue;
      node.__state = state;
      const questions = JSON.parse(node.dataset.sp);
      if (!free) { node.__box = null; node.innerHTML = lockedHtml(questions, after?.__copy || ''); continue; }
      const id = `${cid}/${mine.dataset.key}`;
      const send = (words) => { drafts.delete(id); window.__send({ prompt: words }); return true; };
      show(node, questionBox(id, questions, { send: (answers) => send(write(questions, answers)), skip: () => send(window.__t(SKIP)) }), 'Der er et spørgsmål til dig');
    }
  }

  // --- Det korte, der bliver stående, når der er svaret ---
  function doneHtml(step, key) {
    if (step.plan) {
      const why = step.qa?.[0]?.a;
      return `<details class="wk sp-was" data-k="${esc(key)}"><summary><span class="wk-txt">${esc(step.qa?.[0]?.q || 'Plan')}</span>${story.svg('<path d="m9 6 6 6-6 6"/>', 'chev')}</summary><div class="sp-plan-text md-body">${window.__markdown(step.plan)}</div></details>${why ? `<div class="sp-qa" data-k="${esc(key)}w"><p class="sp-a">${esc(why)}</p></div>` : ''}`;
    }
    return `<div class="sp-qa" data-k="${esc(key)}">${step.qa.map((x) => `<div><p>${esc(window.__raa(x.q))}</p><p class="sp-a${x.a ? '' : ' none'}">${esc(window.__raa(x.a) || 'Sprunget over')}</p></div>`).join('')}</div>`;
  }

  // Tasterne virker også, når intet er valgt på siden
  document.addEventListener('keydown', (e) => {
    if (e.target !== document.body || !/^([1-9]|ArrowDown|ArrowUp)$/.test(e.key) || e.ctrlKey || e.metaKey || e.altKey || document.querySelector('dialog:modal')) return;
    const host = [...document.querySelectorAll('#chat-messages :is(.sp-row, .sp-slot)')].find((n) => n.__box && n.getClientRects().length);
    if (!host) return;
    e.preventDefault();
    host.__box.focus();
  });

  window.__spoerg = { set, list, open, text, row, fill, slot, doneHtml };
})();
