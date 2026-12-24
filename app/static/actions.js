// Det, man kan gøre med en besked: menuen, flere svar på samme spørgsmål, kontrol, grene, ret og send igen, og læs højt.
(() => {
  const S = window.__chatState, story = window.__story;
  if (!S || !story) return;
  const $ = (id) => document.getElementById(id);
  const box = $('chat-messages'), input = $('chat-input'), wrap = document.querySelector('.chat-composer-wrap');
  const calm = matchMedia('(prefers-reduced-motion:reduce)');
  const touch = matchMedia('(pointer:coarse)');
  const EASE = 'cubic-bezier(.32,.72,0,1)';
  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const PATHS = {
    kopi: '<rect x="8.5" y="8.5" width="11" height="11" rx="2.5"/><path d="M15.5 8.500V7a2.5 2.5 0 0 0-2.5-2.500H7A2.5 2.5 0 0 0 4.5 7v6A2.5 2.5 0 0 0 7 15.500h1.5"/>',
    tale: '<path d="M4.5 9.800v4.400h3l4.5 3.600V6.200L7.5 9.800zM15.3 9.300a4 4 0 0 1 0 5.400M17.7 6.800a7.5 7.5 0 0 1 0 10.4"/>',
    igen: '<path d="M19 12a7 7 0 1 1-2.1-5M19 4.500v3.800h-3.8"/>',
    mere: '<g fill="currentColor" stroke="none"><circle cx="5.5" cy="12" r="1.4"/><circle cx="12" cy="12" r="1.4"/><circle cx="18.5" cy="12" r="1.4"/></g>',
    marker: '<path d="M9 5h6M9 19h6M12 5v14M7 8.500H5.500a1.5 1.5 0 0 0-1.5 1.500v4a1.5 1.5 0 0 0 1.5 1.500H7M17 8.500h1.500A1.5 1.5 0 0 1 20 10v4a1.5 1.5 0 0 1-1.5 1.500H17"/>',
    citat: '<path d="M10 7.500c-3 .5-4.8 2.5-4.8 5.800v3.200h4.600v-4.400H7.400M19 7.500c-3 .5-4.8 2.5-4.8 5.800v3.200h4.600v-4.400h-2.4"/>',
    anden: '<path d="M8 4.500h7.500a3 3 0 0 1 3 3v3.500a3 3 0 0 1-3 3H12l-3.5 2.800V14H8a3 3 0 0 1-3-3V7.500a3 3 0 0 1 3-3z"/><path d="M13.5 17.500h1.700l2.8 2.200v-2.300a3 3 0 0 0 2.7-2.5"/>',
    kontrol: '<path d="M12 3.8 5.5 6v5.500c0 4 2.7 7 6.5 8.7 3.8-1.7 6.5-4.7 6.5-8.700V6z"/><path d="m9 12 2.2 2.200L15.2 10"/>',
    gren: '<circle cx="7" cy="6" r="2"/><circle cx="7" cy="18" r="2"/><circle cx="17" cy="8" r="2"/><path d="M7 8v8M17 10c0 3.5-4 3.5-7 4.5-1.5.5-3 1-3 1.5"/>',
    ret: '<path d="m4.5 19.5 1-4L16 5l3 3L8.5 18.500z"/>',
    brug: '<path d="M12 19V8M7.5 12 12 7.500l4.5 4.500M5 4.500h14"/>',
    ur: '<circle cx="12" cy="12" r="8"/><path d="M12 7.500V12l3 2"/>',
    luk: '<path d="m6.5 6.5 11 11M17.5 6.500l-11 11"/>',
    pause: '<path d="M9 6.500v11M15 6.500v11"/>',
    spil: '<path d="M8.5 6.200v11.600l9-5.800z"/>',
    obs: '<circle cx="12" cy="12" r="8.5"/><path d="M12 7.800v5M12 16.200v.1"/>',
    foer: '<path d="m14.5 6-6 6 6 6"/>', naeste: '<path d="m9.5 6 6 6-6 6"/>',
  };
  const svg = (name) => story.svg(PATHS[name]);
  function el(tag, cls, html) {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (html != null) n.innerHTML = html;
    if (tag === 'button') n.type = 'button';
    return n;
  }
  const iconBtn = (name, label, data = '') => `<button type="button" class="ic" ${data} aria-label="${label}" title="${label}">${svg(name)}</button>`;
  async function api(path, method = 'POST', body) {
    const res = await fetch(path, { method, credentials: 'same-origin', ...(body && { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }) });
    if (res.status === 401) window.__showLogin?.();
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(typeof data.detail === 'string' ? data.detail : `HTTP ${res.status}`);
    return data;
  }
  const move = (n, frames, ms, extra) => n.animate(frames, { duration: calm.matches ? 0 : ms, easing: EASE, ...extra });

  let toastEl = null, toastTimer = 0;
  function toast(text) {
    clearTimeout(toastTimer);
    toastEl?.remove();
    toastEl = el('div', 'pg-toast', `<span>${esc(text)}</span>`);
    toastEl.setAttribute('role', 'status');
    const top = wrap.getBoundingClientRect().top;
    if (top) toastEl.style.bottom = `${innerHeight - top + 12}px`; // over skrivefeltet
    document.body.append(toastEl);
    toastTimer = setTimeout(() => toastEl.remove(), 3200);
  }
  const failed = (err) => toast(err instanceof TypeError ? 'Ingen forbindelse. Prøv igen.' : err.message);

  const provider = (id) => S.catalog.providers.find((p) => p.id === id);
  const nameOf = (id) => provider(id)?.chat_name || provider(id)?.name || id || 'Agenten';
  const others = (id) => S.catalog.providers.filter((p) => p.connected && p.id !== 'auto' && p.id.split('-')[0] !== String(id).split('-')[0]);
  const rootOf = (m) => m.alt_of || m.id;
  const isChat = (m) => (m.surface || S.activeChat?.surface) === 'chat';

  // ==================== Flere svar på samme spørgsmål ====================
  // Det valg, siden viser lige nu. Hubben husker kun valget for det seneste spørgsmål, for det er det, samtalen fortsætter fra.
  const picks = {};
  const pickOf = (of) => picks[S.activeChatId]?.[of] ?? S.activeChat?.picks?.[of] ?? '';
  const choose = (of, alt, cid = S.activeChatId) => { (picks[cid] ||= {})[of] = alt; };

  // Beskederne, der skal vises. Af flere svar på det samme er kun det valgte med. null, når der ikke er noget at vælge imellem.
  function path(all, run) {
    const v = run?.variant;
    if (!v && !all.some((m) => m.alt_of)) return null;
    const asked = new Set(all.filter((m) => m.role === 'user').map((m) => m.id));
    const extra = new Map(), main = [];
    for (const m of all) {
      if (!m.alt_of || !asked.has(m.alt_of)) { main.push(m); continue; }
      const tries = extra.get(m.alt_of) || extra.set(m.alt_of, new Map()).get(m.alt_of);
      if (tries.has(m.alt)) tries.get(m.alt).push(m); else tries.set(m.alt, [m]);
    }
    if (v && asked.has(v.of)) {
      const tries = extra.get(v.of) || extra.set(v.of, new Map()).get(v.of);
      const own = tries.get(v.alt) || (v.asked ? [v.asked] : []);
      tries.set(v.alt, [...own, { role: 'live', provider: run.provider, merged: v.kind === 'merge' }]);
    }
    if (v) run.hidden = pickOf(v.of) !== v.alt;
    const out = [];
    for (let i = 0; i < main.length; i += 1) {
      const m = main[i], tries = m.role === 'user' && extra.get(m.id);
      if (!tries || run?.panel?.of === m.id) { out.push(m); continue; } // svarer flere lige nu, står de på hver sin linje
      const first = [];
      while (main[i + 1] && main[i + 1].role !== 'user') first.push(main[i += 1]);
      tries.delete('');
      const list = [...(first.length ? [['', first]] : []), ...tries].map(([alt, turn]) => {
        const by = turn.findLast((x) => x.role !== 'user');
        return { alt, turn, provider: by?.provider, merged: by?.merged, live: by?.role === 'live' };
      });
      const at = Math.max(0, list.findIndex((x) => x.alt === pickOf(m.id)));
      const { turn } = list[at], newest = i === main.length - 1;
      if (turn[0]?.role !== 'user') out.push(m);
      out.push(...turn.slice(0, -1), ...turn.slice(-1).map((x) => ({ ...x, alts: { of: m.id, at, list, newest, busy: Boolean(run) } })));
    }
    return out;
  }

  // Det svar, der står på skærmen lige nu under det seneste spørgsmål. Det følger med hver besked, så hubben fortsætter fra netop det,
  // også når beskeden venter i kø, eller når der er valgt et andet svar på en anden enhed.
  function shown(cid) {
    if (S.activeChat?.id !== cid || S.activeRuns[cid]?.panel) return undefined; // svarer flere, vælger hubben selv det første færdige
    const now = path(S.activeChat.messages, S.activeRuns[cid]) || S.activeChat.messages;
    const q = now.findLast((m) => m.role === 'user'), alts = now.at(-1)?.alts;
    return q?.id ? { of: rootOf(q), alt: alts?.list[alts.at].alt || '' } : undefined;
  }
  // Et nyt svar er kommet, eller det blev afvist. Nu gælder hubbens valg igen, for det kan være ændret på en anden enhed.
  async function settle(cid, { of, alt, kind, aside }) {
    if (S.activeChatId === cid && !aside && S.activeChat.messages.some((m) => m.alt === alt)) await window.__openChat(cid, kind === 'edit').catch(() => {});
    if (aside && S.activeChat?.messages.some((m) => m.alt === alt)) return; // et svar på et ældre spørgsmål bliver kun valgt her på siden
    delete picks[cid]?.[of];
    if (S.activeChatId === cid) window.__repaint();
  }

  function pager(alts) {
    if (!alts) return '';
    const { of, at, list } = alts, more = window.__raad?.under(alts) || '';
    if (list.length < 2) return more;
    const names = list.map((x) => (x.merged ? 'Samlet' : nameOf(x.provider)));
    const dot = (x) => (x.live ? '<i class="alt-on"></i>' : '');
    const inner = (list.length < 4 || (list.length === 4 && names.join('').length < 27)) && new Set(names).size === list.length
      ? list.map((x, i) => `<button type="button" data-alt="${esc(x.alt)}" aria-pressed="${i === at}">${dot(x)}${esc(names[i])}</button>`).join('')
      : `<button type="button" class="alt-step" data-alt="${esc(list[at - 1]?.alt)}" aria-label="Forrige svar" ${at ? '' : 'disabled'}>${svg('foer')}</button><span>${dot(list[at])}${new Set(names).size > 1 ? `${esc(names[at])} · ` : ''}${at + 1}/${list.length}</span><button type="button" class="alt-step" data-alt="${esc(list[at + 1]?.alt)}" aria-label="Næste svar" ${at < list.length - 1 ? '' : 'disabled'}>${svg('naeste')}</button>`;
    return `<div class="alt-wrap"><div class="alt" role="group" aria-label="Flere svar på samme spørgsmål" data-of="${esc(of)}">${inner}</div></div>${more}`;
  }

  async function flip(row, of, alt) {
    const edge = box.getBoundingClientRect().top + 12;
    const before = row.getBoundingClientRect().top;
    const back = [...row.querySelectorAll('.alt [data-alt]')].findIndex((b) => b.dataset.alt === alt) < [...row.querySelectorAll('.alt [data-alt]')].findIndex((b) => b.getAttribute('aria-pressed') === 'true');
    const n = [...box.children].indexOf(row);
    const { current } = row.__row;
    choose(of, alt);
    story.letGo();
    window.__repaint();
    // Det nye svar står, hvor det gamle stod. Er man langt nede i et svar, begynder det næste øverst.
    const now = box.children[n];
    if (now) {
      box.scrollTop += now.getBoundingClientRect().top - Math.max(before, edge);
      move(now, [{ opacity: 0, transform: `translateX(${back ? -14 : 14}px)` }, { opacity: 1, transform: 'none' }], 240);
      now.querySelector('.alt [aria-pressed="true"], .alt button:not(:disabled)')?.focus({ preventScroll: true });
    }
    if (current) await keepPick(of, alt).catch(failed);
  }
  async function keepPick(of, alt) {
    const cid = S.activeChatId;
    await api(`/api/chats/${cid}/pick`, 'POST', { of, alt });
    delete picks[cid]?.[of];
    if (S.activeChat?.id === cid) (S.activeChat.picks ||= {})[of] = alt;
    if (S.activeChatId === cid) await window.__openChat(cid); // agenten under feltet følger det svar, der vises
  }

  const newName = () => `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
  // Er samtalen fra en af de andre apps, og svarer den samme agent igen, sendes beskeden som en ny. Så er den ens begge steder.
  const mirrored = () => S.activeChat?.imported_uid && !S.activeChat.chat_sessions && Object.keys(S.activeChat.provider_sessions || {}).length < 2;

  async function answerAgain(row, kind, by = {}) {
    if (window.__chatBusy()) { toast('Vent, til svaret er færdigt'); return; }
    const { question: q, current } = row.__row, cid = S.activeChatId;
    const again = { prompt: q.content, attachments: q.attachments || [], spoken: q.spoken, skill_ids: (q.skills || []).map((s) => s.id), ...by };
    if (!q.id || (kind === 'retry' && mirrored())) { window.__send(again); return; }
    const of = rootOf(q), alt = newName(), aside = !current, pick = shown(cid);
    choose(of, alt);
    if (aside) story.letGo();
    const variant = { of, alt, kind, aside, asked: q.alt_of ? q : null, ...(aside && { from: row.__row.msg.alt || '' }) };
    await window.__send({ ...again, pick, variant });
    await settle(cid, variant);
  }

  // ==================== Under en besked ====================
  function foot({ answer, newest, failed: bad }) {
    if (!answer) return '';
    return `${(canSpeak || hubVoice()) && !bad ? iconBtn('tale', 'Læs højt', 'data-act="speak"') : ''}${!newest ? '' : bad ? '<button type="button" data-act="retry" data-retry>Prøv igen</button>' : iconBtn('igen', 'Prøv igen', 'data-act="retry"')}${iconBtn('mere', 'Mere', 'data-act="more" aria-haspopup="menu"')}`;
  }
  const userFoot = (m, current) => (m.content ? `<div class="own-foot msg-foot">${iconBtn('kopi', 'Kopiér', 'data-copy')}${current && m.id ? iconBtn('ret', 'Ret og send igen', 'data-act="edit"') : ''}</div>` : '');

  function origin() {
    queueMicrotask(moved); // kaldes, hver gang samtalen tegnes
    const from = S.activeChat?.branch_of;
    if (!from) return null;
    const title = S.chats.find((c) => c.id === from.id)?.title || from.title;
    return { key: 'origin', cls: 'from', html: `<button type="button" data-origin="${esc(from.id)}">${svg('gren')}<span>Fra: ${esc(title)}</span></button>` };
  }

  // ==================== Kontrol af et svar ====================
  function verdict(id) {
    const c = id && S.activeChat?.checks?.[id];
    if (!c) return '';
    const name = esc(c.name || nameOf(c.provider));
    if (c.state === 'running') return `<div class="chk" role="status"><div class="chk-top">${story.spark(true)}<span class="shine">${c.provider ? `${name} læser svaret igennem` : 'Svaret læses igennem'}</span><button type="button" data-chk="drop">Stop</button></div></div>`;
    const close = iconBtn('luk', 'Fjern vurderingen', 'data-chk="drop"');
    if (c.state === 'failed') return `<div class="chk"><div class="chk-top"><span class="chk-ic">${svg('obs')}</span><strong>Svaret blev ikke kontrolleret</strong>${close}</div><div class="chk-body"><p>${esc(c.error || '')}</p><button type="button" class="chk-go" data-chk="run">Prøv igen</button></div></div>`;
    const good = c.ok === true;
    const words = (t) => esc(t).replace(/\*\*(.+?)\*\*/g, '<b>$1</b>').replace(/`([^`]+)`/g, '<code>$1</code>');
    const head = good ? 'Ser rigtigt ud' : c.ok === false ? 'Vær opmærksom på' : 'Vurdering';
    return `<div class="chk ${good ? 'good' : c.ok === false ? 'warn' : ''}"><div class="chk-top"><span class="chk-ic">${svg(good ? 'kontrol' : 'obs')}</span><strong>${head}</strong><span class="chk-by">${name}</span>${close}</div>
      <div class="chk-body">${(c.text || '').split(/\n+/).filter(Boolean).map((t) => `<p>${words(t)}</p>`).join('')}${c.points?.length ? `<ul>${c.points.map((p) => `<li>${words(p)}</li>`).join('')}</ul>` : ''}${c.ok === false ? '<button type="button" class="chk-go" data-chk="fix">Ret det efter vurderingen</button>' : ''}</div></div>`;
  }
  const halted = new Set(); // stoppet, før hubben havde svaret på, at de blev sat i gang
  async function check(row) {
    const { msg } = row.__row, cid = S.activeChatId, chat = S.activeChat;
    const [other] = others(msg.provider);
    if (!other) { toast('Der er ingen anden agent at spørge. Log ind på en mere under Konti og login.'); return; }
    const old = chat.checks?.[msg.id];
    const show = (c) => { chat.checks = { ...chat.checks, [msg.id]: c }; if (S.activeChat === chat) window.__repaint(); };
    halted.delete(msg.id);
    show({ state: 'running', provider: '' });
    box.querySelector(`[data-key="${CSS.escape(row.dataset.key)}"] .chk`)?.scrollIntoView({ block: 'nearest', behavior: calm.matches ? 'auto' : 'smooth' });
    try {
      await api(`/api/chats/${cid}/check`, 'POST', { message_id: msg.id });
      if (halted.delete(msg.id)) await api(`/api/chats/${cid}/check/${msg.id}`, 'DELETE');
    } catch (err) { if (!halted.delete(msg.id)) show(old); failed(err); }
  }
  async function dropCheck(id) {
    const chat = S.activeChat;
    const { [id]: gone, ...rest } = chat.checks || {};
    chat.checks = rest;
    if (gone?.state === 'running') halted.add(id);
    window.__repaint();
    try { await api(`/api/chats/${chat.id}/check/${id}`, 'DELETE'); } catch (err) { chat.checks = { ...chat.checks, [id]: gone }; window.__repaint(); failed(err); }
  }
  async function fixIt(row) {
    const { msg, current } = row.__row, c = S.activeChat.checks[msg.id];
    const points = [c.text, ...(c.points || []).map((p) => `- ${p}`)].filter(Boolean).join('\n');
    // Samtalen er gået videre, så et ældre svar rettes i sin egen gren, der slutter med det.
    const to = current ? S.activeChatId : await branch(row);
    if (S.activeChatId !== to) return; // man er gået videre til en anden samtale imens
    await window.__send({ chatId: to, prompt: `${window.__t(`${nameOf(c.provider)} har læst dit svar igennem og skriver:`)}\n\n${points}\n\n${window.__t('Se på det, og ret svaret dér, hvor det er rigtigt.')}`, provider: msg.provider, model: provider(msg.provider)?.models.some((m) => m.id === msg.model) ? msg.model : '', surface: isChat(msg) ? 'chat' : 'agent' });
  }

  // ==================== Fortsæt herfra ====================
  async function branch(row) {
    const { id, title } = await api(`/api/chats/${S.activeChatId}/branch`, 'POST', { message_id: row.__row.msg.id });
    await window.__openChat(id);
    if (S.activeChatId !== id) return id;
    toast(`Du er nu i “${title}”`);
    if (!touch.matches) input.focus();
    return id;
  }

  // ==================== Ret og send igen ====================
  const slot = el('div', 'act-slot');
  wrap.prepend(slot);
  // Skrivefeltet folder sig ud, når noget i det får fokus. Det skal knapperne her ikke sætte i gang.
  slot.addEventListener('mousedown', (e) => e.preventDefault());
  slot.addEventListener('focusin', (e) => e.stopPropagation());
  const self = { path, choose, pager, foot, userFoot, origin, verdict, editing: null, resend, shown, settle, again: answerAgain, sendOther };
  function put(item) { input.value = ''; S.attachments = []; window.__fillInput(item); }
  function edit(row) {
    if (window.__chatBusy()) { toast('Vent, til svaret er færdigt'); return; }
    const { msg } = row.__row;
    if (self.editing) stopEdit();
    // Agenten kan have rettet i filer, og det kan ikke gøres om. Derfor får den en ny samtale at arbejde i.
    self.editing = { cid: S.activeChatId, msg, branch: !isChat(msg), draft: { prompt: input.value, attachments: S.attachments } };
    put({ prompt: msg.content, attachments: msg.attachments || [] });
    const bar = el('div', 'act-bar', `${svg('ret')}<span>Retter din besked${self.editing.branch ? '<small>Svaret kommer i en ny gren</small>' : ''}</span>${iconBtn('luk', 'Fortryd rettelsen', 'data-edit-stop')}`);
    bar.id = 'act-edit';
    slot.append(bar);
    move(bar, [{ opacity: 0, transform: 'translateY(8px)' }, { opacity: 1, transform: 'none' }], 200);
    input.focus();
    input.setSelectionRange(input.value.length, input.value.length);
  }
  function stopEdit() {
    const e = self.editing;
    self.editing = null;
    $('act-edit')?.remove();
    if (!e) return;
    if (S.activeChatId === e.cid) put(e.draft);
    else {
      S.draftsByChat[e.cid] = e.draft.prompt; S.attachmentsByChat[e.cid] = e.draft.attachments;
      window.__husk?.set(e.cid, e.draft.prompt, e.draft.attachments); // hubben skal huske kladden, ikke den halve rettelse
    }
  }
  async function resend(payload) {
    const e = self.editing;
    if (payload.chatId !== e.cid) { stopEdit(); return payload; }
    if (window.__chatBusy()) throw new Error('Vent, til svaret er færdigt, og send så igen.');
    if (!e.branch) {
      const variant = { of: rootOf(e.msg), alt: newName(), kind: 'edit' };
      choose(variant.of, variant.alt);
      stopEdit();
      return { ...payload, variant };
    }
    const { id, attachments } = await api(`/api/chats/${e.cid}/branch`, 'POST', { message_id: e.msg.id, before: true, attachments: payload.attachments });
    await window.__openChat(id);
    stopEdit();
    return { ...payload, chatId: id, attachments };
  }

  // ==================== Læs højt ====================
  const canSpeak = 'speechSynthesis' in window && 'SpeechSynthesisUtterance' in window;
  // Hubbens egen stemme, når den er valgt under Indstillinger. Svarer den ikke, tager telefonens over.
  const sound = new Audio();
  const SILENCE = 'data:audio/wav;base64,UklGRiYAAABXQVZFZm10IBAAAAABAAEAQB8AAIA+AAACABAAZGF0YQIAAAAAAA==';
  const hubVoice = () => { try { return localStorage.getItem('aihub_stemme') === 'hub'; } catch { return false; } };
  const fetchSound = (it) => {
    it.sound ||= fetch('/api/speech/say', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ text: it.text }), signal: AbortSignal.timeout(20000) })
      .then(async (r) => { if (!r.ok) throw new Error(r.status); return URL.createObjectURL(await r.blob()); });
    it.sound.catch(() => {});
    return it.sound;
  };
  const RATES = [1, 1.25, 1.5];
  let talk = null;
  const words = (n) => {
    const c = n.cloneNode(true);
    c.querySelectorAll('ul, ol, pre, table, .code-wrap, svg, button').forEach((x) => x.remove());
    return c.textContent.replace(/\b(?:https?:\/\/|www\.)\S+/g, '').replace(/[\u{1F000}-\u{1FAFF}\u2600-\u27BF]/gu, '').replace(/\s+/g, ' ').trim();
  };
  // Korte bidder: så kan der holdes pause og skiftes fart uden at begynde forfra, og browseren går ikke i stå midt i en lang tekst.
  function pieces(row) {
    const out = [], all = [...row.querySelectorAll(':scope > .msg-bubble > :is(.md-body, .carry-on.bigger)')];
    const from = all.findLastIndex((n) => n.matches('.carry-on')), theirs = all.slice(from + 1); // tog en større model over, er det dens svar, der læses
    for (const body of (theirs.length ? theirs : all).filter((n) => n.matches('.md-body'))) {
      for (const n of body.querySelectorAll('p, li, h1, h2, h3, h4, blockquote:not(:has(p, li))')) {
        if (n.closest('table, pre, .code-wrap')) continue;
        const text = words(n);
        for (const s of text.match(/[^.!?:]+(?:[.!?:]+(?=\s|$)|[.!?:]|$)+/g) || []) {
          const last = out[out.length - 1];
          if (last?.node === n && last.text.length + s.length < 180) last.text += s;
          else for (let t = s; t.trim(); t = t.slice(260)) out.push({ node: n, text: t.slice(0, 260).trim() });
        }
      }
    }
    return out.filter((p) => /[\p{L}\d]/u.test(p.text));
  }
  function voice() {
    const da = speechSynthesis.getVoices().filter((v) => /^da/i.test(v.lang));
    return da.find((v) => /premium|enhanced|natural|forbedret/i.test(v.name)) || da.find((v) => v.localService) || da[0] || null;
  }
  function speak(row) {
    const list = pieces(row);
    stopTalk();
    if (!list.length) { toast('Der er ingen tekst at læse højt'); return; }
    let rate = 1;
    try { rate = RATES.find((r) => String(r) === localStorage.getItem('aihub_fart')) || 1; } catch {}
    const bar = el('div', 'act-bar act-talk', `<button type="button" class="ic" data-talk="play"></button><span>Læser højt</span><button type="button" class="act-rate" data-talk="rate" aria-label="Fart"></button>${iconBtn('luk', 'Stop oplæsningen', 'data-talk="stop"')}<i class="act-done"></i>`);
    talk = { cid: S.activeChatId, list, at: 0, rate, bar, on: false, turn: 0, hub: hubVoice() };
    if (talk.hub) { sound.onended = null; sound.src = SILENCE; sound.play().catch(() => {}); } // iPhone tillader kun lyd, der begynder med et tryk
    slot.prepend(bar);
    move(bar, [{ opacity: 0, transform: 'translateY(8px)' }, { opacity: 1, transform: 'none' }], 200);
    say();
  }
  function showTalk() {
    const play = talk.bar.querySelector('[data-talk="play"]');
    const label = talk.on ? 'Pause' : 'Fortsæt';
    play.innerHTML = svg(talk.on ? 'pause' : 'spil');
    play.setAttribute('aria-label', label); play.title = label;
    talk.bar.querySelector('span').textContent = talk.on ? 'Læser højt' : 'På pause';
    talk.bar.querySelector('.act-rate').textContent = `${String(talk.rate).replace('.', ',')}×`;
    talk.bar.querySelector('.act-done').style.transform = `scaleX(${talk.at / talk.list.length})`;
    box.querySelectorAll('.reading').forEach((n) => n.classList.remove('reading'));
    if (talk.on) talk.list[talk.at]?.node.classList.add('reading');
  }
  function say() {
    const me = talk, turn = me.turn += 1;
    quiet();
    me.on = true;
    showTalk();
    const mine = () => talk === me && me.turn === turn;
    const next = () => { if (!mine()) return; me.at += 1; if (me.at < me.list.length) say(); else stopTalk(); };
    if (me.hub) {
      me.list.slice(me.at + 1, me.at + 3).forEach(fetchSound);
      fetchSound(me.list[me.at]).then((url) => {
        if (!mine()) return null;
        sound.src = url; sound.playbackRate = me.rate; sound.onended = next;
        return sound.play();
      }).catch(() => { if (mine()) { me.hub = false; say(); } });
      return;
    }
    if (!canSpeak) { stopTalk(); toast('Oplæsning virker ikke i den her browser'); return; }
    const u = me.u = new SpeechSynthesisUtterance(me.list[me.at].text);
    u.lang = 'da-DK'; u.voice = voice(); u.rate = me.rate;
    u.onstart = () => clearTimeout(me.wait);
    u.onend = next;
    u.onerror = (e) => { if (mine() && !/interrupted|canceled/.test(e.error)) { stopTalk(); toast('Oplæsning virker ikke i den her browser'); } };
    clearTimeout(me.wait);
    me.wait = setTimeout(() => { if (mine() && !speechSynthesis.speaking) { stopTalk(); toast('Oplæsning virker ikke i den her browser'); } }, 5000);
    speechSynthesis.speak(u);
  }
  function quiet() { sound.pause(); if (canSpeak) speechSynthesis.cancel(); }
  function hush() { talk.turn += 1; talk.on = false; clearTimeout(talk.wait); quiet(); showTalk(); }
  function stopTalk() {
    if (!talk) return;
    hush();
    for (const it of talk.list) it.sound?.then(URL.revokeObjectURL, () => {});
    talk.bar.remove();
    talk = null;
  }
  addEventListener('pagehide', quiet);

  // Skiftes der samtale, stopper oplæsningen, og en rettelse lægges tilbage.
  let shownChat = S.activeChatId;
  function moved() {
    if (shownChat === S.activeChatId) return;
    shownChat = S.activeChatId;
    if (talk && talk.cid !== shownChat) stopTalk();
    if (self.editing && self.editing.cid !== shownChat) stopEdit();
    closeMenu();
  }
  new MutationObserver(moved).observe(box, { childList: true });

  // ==================== Ark ====================
  function sheet(title, body) {
    if (window.__mobile?.sheet && matchMedia('(max-width:820px)').matches) return window.__mobile.sheet({ title, body });
    const veil = el('div', 'act-veil dark'), node = el('section', 'act-sheet'), before = document.activeElement;
    node.setAttribute('role', 'dialog'); node.setAttribute('aria-modal', 'true'); node.setAttribute('aria-label', title); node.tabIndex = -1;
    const head = el('div', 'act-sheet-head', `<h2>${esc(title)}</h2>${iconBtn('luk', 'Luk')}`);
    node.append(head, body);
    document.body.append(veil, node);
    const small = innerWidth < 821;
    move(veil, [{ opacity: 0 }, { opacity: 1 }], 200);
    move(node, [small ? { transform: 'translateY(100%)' } : { opacity: 0, transform: 'translate(-50%,-50%) scale(.97)' }, {}], small ? 300 : 200);
    node.focus({ preventScroll: true });
    const key = (e) => {
      if (e.key === 'Escape') { e.stopPropagation(); close(); return; }
      if (e.key !== 'Tab') return;
      const all = [...node.querySelectorAll('button:not(:disabled), a, [tabindex="0"]')], last = all[all.length - 1];
      if (e.shiftKey && (document.activeElement === all[0] || document.activeElement === node)) { e.preventDefault(); last.focus(); } else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); all[0].focus(); }
    };
    function close() {
      document.removeEventListener('keydown', key, true);
      veil.remove();
      node.style.pointerEvents = 'none';
      move(node, [{}, small ? { transform: 'translateY(100%)' } : { opacity: 0 }], 160, { fill: 'forwards' }).finished.finally(() => node.remove());
      before?.focus?.({ preventScroll: true });
    }
    document.addEventListener('keydown', key, true);
    veil.addEventListener('click', close);
    head.querySelector('button').addEventListener('click', close);
    return { close };
  }

  function selectText(row) {
    const body = el('div', 'act-pick');
    const text = el('div', 'act-pick-text md-body');
    text.dataset.nodrag = '';
    row.querySelectorAll(':scope > .msg-bubble > .md-body').forEach((n) => text.append(...n.cloneNode(true).childNodes));
    text.querySelectorAll('button, .code-head').forEach((n) => n.remove());
    const go = el('button', 'act-main', 'Kopiér alt');
    body.append(text, go);
    const chosen = () => { const s = getSelection(); return s.rangeCount && text.contains(s.anchorNode) ? s.toString() : ''; };
    let last = '';
    const watch = () => { if (!body.isConnected) { document.removeEventListener('selectionchange', watch); return; } last = chosen(); go.textContent = last.trim() ? 'Kopiér det valgte' : 'Kopiér alt'; };
    const me = sheet('Markér tekst', body);
    document.addEventListener('selectionchange', watch);
    go.addEventListener('pointerdown', (e) => e.preventDefault()); // ellers forsvinder markeringen, før der er kopieret
    go.addEventListener('click', () => copy(last.trim() ? last : row.__copy, () => me.close()));
  }
  function copy(text, then) {
    story.copyText(text).then(() => { toast('Kopieret'); then?.(); }, () => toast('Der kunne ikke kopieres'));
  }

  function quote(row) {
    const s = getSelection();
    let text = s.rangeCount && !s.isCollapsed && row.contains(s.anchorNode) ? s.toString() : [...row.querySelectorAll(':scope > .msg-bubble > .md-body')].pop()?.innerText || '';
    text = text.replace(/\n{2,}/g, '\n').trim();
    if (text.length > 400) text = `${text.slice(0, 400).replace(/\s+\S*$/, '')} …`;
    window.__fillInput({ prompt: `${text.split('\n').map((l) => `> ${l}`).join('\n')}\n\n` });
    input.focus();
    if (!input.value.endsWith('\n')) return;
    input.setSelectionRange(input.value.length, input.value.length);
  }
  function reuse(row) {
    const { msg } = row.__row;
    window.__fillInput({ prompt: msg.content, attachments: msg.attachments || [] });
    input.focus();
  }

  function plan(row) {
    const { msg } = row.__row, c = S.activeChat || {}, first = msg.content.trim().split('\n')[0];
    window.__plan({ name: first.length > 40 ? `${first.slice(0, 39).trimEnd()}…` : first, prompt: msg.content.trim(), provider: msg.provider || c.provider, model: msg.model || c.model, mode: msg.mode || c.mode, surface: isChat(msg) ? 'chat' : 'agent', cwd: c.cwd, chat_id: c.id, ultracode: c.ultracode === true ? 'large' : c.ultracode || '' });
  }

  // ==================== Spørg en anden ====================
  function askOther(row) {
    const { msg } = row.__row;
    pickOther('Spørg en anden', others(msg.provider), row.__row.current ? 'Spørgsmålet og svaret følger med. Bagefter kan du blade mellem svarene.' : 'Spørgsmålet og svaret følger med. Resten af samtalen bliver, som den er.',
      (by) => answerAgain(row, 'ask', { ...by, surface: isChat(msg) ? 'chat' : 'agent' }));
  }
  // En besked på pause sendes til en anden konto. held er den, der ikke svarer.
  function sendOther(cid, id, held) {
    const list = S.catalog.providers.filter((p) => p.connected && p.id !== 'auto' && p.id !== held);
    pickOther('Send til en anden', list, 'Er der flere beskeder på pause i samtalen, følger de med.', async (by) => {
      try {
        const { queue } = await api(`/api/chats/${cid}/queue/${id}/move`, 'POST', by);
        if (S.activeChat?.id === cid) S.activeChat.queue = queue;
      } catch (err) { failed(err); }
      window.__repaint();
      window.__pollSoon?.();
    });
  }
  function pickOther(title, list, words, chosen) {
    const body = el('div', 'act-list');
    if (!list.length) body.innerHTML = '<p>Der er ikke logget ind på andre agenter. Det kan du gøre under Konti og login.</p>';
    else body.append(el('p', '', words));
    const sub = {};
    for (const p of list) {
      const model = p.models.find((m) => m.id === p.default_model);
      const b = el('button', 'act-who', `<i style="background:${esc(p.color || 'var(--accent)')}"></i><span><strong>${esc(p.chat_name || p.name)}</strong><small>${esc((model?.label || '').replace(/^Claude (?=.)/, ''))}</small></span><em></em>${svg('naeste')}`);
      b.addEventListener('click', () => { me.close(); chosen({ provider: p.id, model: p.default_model || '', effort: p.default_effort || '' }); });
      sub[p.id] = b;
      body.append(b);
    }
    const me = sheet(title, body);
    if (list.length) api('/api/usage', 'GET').then(({ subscriptions = [] }) => {
      for (const s of subscriptions) {
        const b = sub[s.chat_provider];
        const mine = (s.windows || []).filter((w) => window.__ui.counts(w, list.find((p) => p.id === s.chat_provider)?.default_model));
        if (!b || !mine.length) continue;
        const full = mine.reduce((a, w) => (w.used_percent > a.used_percent ? w : a));
        const spent = full.used_percent >= 100;
        b.disabled = spent;
        const back = spent && full.resets_at ? new Date(full.resets_at) : null;
        b.querySelector('em').textContent = !spent ? `${Math.round(100 - full.used_percent)} % tilbage`
          : back && !Number.isNaN(+back) ? `Brugt op til ${back.toLocaleString('da-DK', { weekday: +back - Date.now() > 72e6 ? 'short' : undefined, hour: '2-digit', minute: '2-digit' })}` : 'Brugt op';
      }
    }).catch(() => {});
  }

  // ==================== Menuen ====================
  const ACTS = {
    copy: ['kopi', 'Kopiér', (row) => copy(row.__copy)],
    select: ['marker', 'Markér tekst', selectText],
    quote: ['citat', 'Citér', quote],
    speak: ['tale', 'Læs højt', speak],
    ask: ['anden', 'Spørg en anden', askOther],
    check: ['kontrol', 'Kontrollér svaret', check],
    branch: ['gren', 'Fortsæt herfra', branch],
    edit: ['ret', 'Ret og send igen', edit],
    reuse: ['brug', 'Brug igen', reuse],
    plan: ['ur', 'Planlæg dette', plan],
    retry: ['igen', 'Prøv igen', (row) => (row.__row.msg.merged ? answerAgain(row, 'merge', { provider: row.__row.msg.provider, model: row.__row.msg.model, effort: row.__row.msg.effort, surface: 'chat' }) : answerAgain(row, 'retry'))],
  };
  function itemsFor(row, short) {
    const { msg, question, current } = row.__row;
    if (msg.role === 'user') return ['copy', current && msg.id && 'edit', 'reuse', msg.content?.trim() && 'plan'].filter(Boolean);
    const alone = msg.provider === 'team' || msg.agent_role;
    return [!short && 'copy', touch.matches && 'select', 'quote', !short && (canSpeak || hubVoice()) && 'speak', '-', question?.id && !alone && 'ask', msg.id && 'check', msg.id && 'branch'].filter(Boolean);
  }
  const act = (name, row) => Promise.resolve(ACTS[name][2](row)).catch(failed);

  let menu = null;
  function closeMenu(chosen) {
    if (!menu) return;
    const { veil, node, copyEl, row, before, release } = menu;
    menu = null;
    box.style.overflow = '';
    release?.();
    row.classList.remove('lifted');
    for (const n of [veil, node, copyEl]) if (n) { n.style.pointerEvents = 'none'; move(n, [{}, { opacity: 0 }], 140, { fill: 'forwards' }).finished.finally(() => n.remove()); }
    if (chosen !== true) before?.focus?.({ preventScroll: true });
  }
  // at: hvor den lille menu skal stå. Uden den løftes beskeden frem, og menuen står ved den.
  function openMenu(row, at, short) {
    closeMenu();
    const items = itemsFor(row, short);
    const veil = el('div', `act-veil${at ? '' : ' dark'}`), node = el('div', 'act-menu');
    node.setAttribute('role', 'menu');
    node.innerHTML = items.map((i) => (i === '-' ? '<hr>' : `<button type="button" role="menuitem" data-do="${i}">${svg(ACTS[i][0])}<span>${ACTS[i][1]}</span></button>`)).join('');
    document.body.append(veil, node);
    const view = { h: innerHeight, w: innerWidth }, m = { w: node.offsetWidth, h: node.offsetHeight };
    const pad = el('div'); pad.style.cssText = 'position:fixed;visibility:hidden;padding:var(--sat) 0 var(--sab)'; document.body.append(pad);
    const safe = { t: parseFloat(getComputedStyle(pad).paddingTop) + 12, b: view.h - parseFloat(getComputedStyle(pad).paddingBottom) - 12 };
    pad.remove();
    let copyEl = null, origin;
    if (at) {
      const up = at.y + m.h > safe.b && at.top - m.h > safe.t;
      const top = up ? at.top - m.h : Math.min(at.y, safe.b - m.h), left = Math.max(12, Math.min(at.x, view.w - m.w - 12));
      node.style.cssText = `left:${left}px;top:${top}px`;
      origin = `${at.x - left}px ${up ? '100%' : '0'}`;
    } else {
      const bubble = row.querySelector(':scope > .msg-bubble') || row;
      bubble.style.transition = 'none'; // målene skal være uden det lille tryk, fingeren gav
      const r = bubble.getBoundingClientRect(), user = row.__row.msg.role === 'user';
      const frame = box.getBoundingClientRect(), floor = Math.min(frame.bottom, wrap.getBoundingClientRect().top);
      // Præcis det stykke af beskeden, der er på skærmen, løftes frem.
      const from = Math.max(r.top, frame.top), seen = Math.max(44, Math.min(r.bottom, floor) - from);
      const pad = user ? 0 : 10; // svaret har ingen bund, så det får lidt kant omkring sig
      const h = Math.min(seen, safe.b - safe.t - m.h - 10 - pad * 2);
      const top = Math.max(safe.t + pad, Math.min(from, safe.b - m.h - 10 - pad - h));
      const width = Math.ceil(r.width) + 1;
      copyEl = el('div', `act-lift ${row.className}`);
      const inner = bubble.cloneNode(true);
      inner.querySelectorAll('[id]').forEach((n) => n.removeAttribute('id'));
      inner.querySelectorAll('iframe, video').forEach((n) => n.remove());
      inner.style.cssText = `width:${width}px;max-width:none;margin-top:${r.top - from}px`;
      copyEl.append(inner);
      copyEl.style.cssText = `left:${r.left - pad}px;top:${top - pad}px;width:${width + pad * 2}px;height:${h + pad * 2}px;padding:${pad}px`;
      copyEl.classList.toggle('cut-b', h < r.bottom - from - 2);
      copyEl.classList.toggle('cut-t', r.top < from - 2);
      document.body.insertBefore(copyEl, node);
      row.classList.add('lifted');
      bubble.style.transition = '';
      const x = user ? r.right - m.w : Math.max(12, r.left - pad);
      node.style.cssText = `left:${Math.max(12, Math.min(x, view.w - m.w - 12))}px;top:${top + h + pad + 10}px`;
      origin = user ? '100% 0' : '0 0';
      move(copyEl, [{ transform: `translateY(${from - top}px) scale(.98)` }, { transform: `translateY(${(from - top) * 0.1}px) scale(1.025)`, offset: 0.65 }, { transform: 'none' }], 320);
    }
    node.style.transformOrigin = origin;
    move(veil, [{ opacity: 0 }, { opacity: 1 }], 200);
    move(node, [{ opacity: 0, transform: 'scale(.86)' }, { opacity: 1, transform: 'none' }], at ? 160 : 260);
    const before = document.activeElement === document.body ? null : document.activeElement;
    menu = { veil, node, copyEl, row, before, release: window.__mobile?.layer?.(() => closeMenu()) };
    veil.addEventListener('pointerdown', (e) => { e.preventDefault(); closeMenu(); });
    veil.addEventListener('contextmenu', (e) => e.preventDefault());
    node.addEventListener('click', (e) => { const b = e.target.closest('[data-do]'); if (b) pickItem(b); });
    if (!touch.matches) node.querySelector('button').focus({ preventScroll: true });
  }
  function pickItem(b) {
    const { row } = menu;
    closeMenu(true);
    act(b.dataset.do, row);
  }
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && !menu && self.editing && document.activeElement === input) { stopEdit(); return; }
    if (!menu) return;
    const all = [...menu.node.querySelectorAll('button')], i = all.indexOf(document.activeElement);
    const to = { ArrowDown: all[(i + 1) % all.length], ArrowUp: all[(i - 1 + all.length) % all.length], Home: all[0], End: all[all.length - 1] }[e.key];
    if (to) { e.preventDefault(); to.focus(); } else if (e.key === 'Escape' || e.key === 'Tab') { e.preventDefault(); e.stopPropagation(); closeMenu(); }
  }, true);

  // Langt tryk. Fingeren kan glide videre ned på et punkt og slippe dér.
  const NOT = 'button, a, input, summary, iframe, video, [data-pic], [data-media], .chk, .alt';
  const rowOf = (n) => { const row = n.closest?.('.msg-row'); return row?.__row?.msg && n.closest('.msg-bubble') ? row : null; };
  let press = null;
  function letGo() { if (press) { clearTimeout(press.timer); press.row.classList.remove('pressing'); press = null; } }
  box.addEventListener('touchstart', (e) => {
    letGo();
    const row = e.touches.length === 1 && !e.target.closest(NOT) && rowOf(e.target);
    if (!row) return;
    const { clientX: x, clientY: y } = e.touches[0];
    press = { row, x, y };
    press.timer = setTimeout(() => {
      row.classList.remove('pressing');
      press.open = true;
      box.style.overflow = 'hidden'; // samtalen må ikke rulle under menuen
      navigator.vibrate?.(8);
      input.blur();
      openMenu(row);
    }, 430);
    setTimeout(() => { if (press?.row === row && !press.open) row.classList.add('pressing'); }, 130);
  }, { passive: true });
  box.addEventListener('touchmove', (e) => {
    if (!press) return;
    const { clientX: x, clientY: y } = e.touches[0];
    const far = Math.hypot(x - press.x, y - press.y) > 10;
    if (!press.open) { if (far) letGo(); return; }
    if (far) press.slid = true;
    const b = press.slid && document.elementFromPoint(x, y)?.closest('.act-menu [data-do]');
    menu?.node.querySelectorAll('.over').forEach((n) => { if (n !== b) n.classList.remove('over'); });
    b?.classList.add('over');
  }, { passive: true });
  box.addEventListener('scroll', () => { if (!press?.open) letGo(); }, { passive: true });
  box.addEventListener('touchcancel', letGo, { passive: true });
  box.addEventListener('touchend', (e) => {
    const was = press;
    letGo();
    if (!was?.open) return;
    e.preventDefault(); // ellers tæller slippet som et tryk på det, der ligger under
    const b = menu?.node.querySelector('.over');
    if (b) pickItem(b);
  });
  document.addEventListener('contextmenu', (e) => {
    const row = box.contains(e.target) && !e.target.closest(NOT) && rowOf(e.target);
    if (!row) return;
    if (touch.matches) { e.preventDefault(); return; }
    // Har man selv markeret noget, er browserens egen menu den rigtige.
    if (!getSelection().isCollapsed && getSelection().containsNode(e.target, true)) return;
    e.preventDefault();
    openMenu(row, { x: e.clientX, y: e.clientY, top: e.clientY });
  });

  // ==================== Tryk ====================
  document.addEventListener('click', (e) => {
    const t = e.target.closest?.('[data-act], [data-alt], [data-chk], [data-origin], [data-talk], [data-edit-stop]');
    if (!t) {
      // Ikonerne under et ældre svar vises ved et tryk på svaret.
      const row = touch.matches && !e.target.closest?.(NOT) && rowOf(e.target);
      if (row && !row.classList.contains('last') && getSelection().isCollapsed) {
        const on = 'acts' in row.dataset;
        box.querySelectorAll('[data-acts]').forEach((n) => delete n.dataset.acts);
        if (!on) row.dataset.acts = '';
      }
      return;
    }
    const row = t.closest('.msg-row'), d = t.dataset;
    if (d.act === 'more') { const r = t.getBoundingClientRect(); openMenu(row, { x: r.left, y: r.bottom + 4, top: r.top - 4 }, true); } else if (d.act) act(d.act, row);
    else if ('alt' in d) { if (t.getAttribute('aria-pressed') !== 'true') flip(row, t.closest('.alt').dataset.of, d.alt); } else if (d.chk === 'run') check(row).catch(failed);
    else if (d.chk === 'drop') dropCheck(row.__row.msg.id);
    else if (d.chk === 'fix') fixIt(row);
    else if (d.origin) window.__openChat(d.origin).catch(() => toast('Den oprindelige samtale er slettet'));
    else if (d.talk === 'stop') stopTalk();
    else if (d.talk === 'play') { if (talk.on) hush(); else say(); } else if (d.talk === 'rate') {
      talk.rate = RATES[(RATES.indexOf(talk.rate) + 1) % RATES.length];
      try { localStorage.setItem('aihub_fart', talk.rate); } catch {}
      if (talk.on) say(); else showTalk();
    } else if ('editStop' in d) { stopEdit(); input.focus(); }
  });

  window.__actions = self;
  if (box.querySelector('.msg-row')) window.__repaint();
})();
