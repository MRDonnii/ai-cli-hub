// Den lille spørgelinje, som computer-appen åbner fra ikonet i toplinjen (Mac) eller ved uret (Windows).
// Appen lytter efter adressen nedenfor. Siden går aldrig selv nogen steder hen.
(() => {
  const APP = window.__AIHUB_APP, $ = (id) => document.getElementById(id);
  const text = $('text'), agent = $('agent'), where = $('where'), KEY = 'aihub_hurtig';
  const id = () => [...crypto.getRandomValues(new Uint8Array(8))].map((b) => b.toString(16).padStart(2, '0')).join('');
  let files = [], chats = [], providers = [], sending = false, picking = false, last = 0, made = null;

  // Beskeder til appen sendes med lidt luft imellem, for to på én gang overhaler hinanden
  const tell = (what) => {
    if (!APP) return;
    const wait = Math.max(0, last + 80 - Date.now());
    last = Date.now() + wait;
    setTimeout(() => { location.href = `https://aihub-app.invalid/quick/${what}`; }, wait);
  };
  const read = () => { try { return JSON.parse(localStorage.getItem(KEY)) || {}; } catch { return {}; } };
  const save = (o) => { try { localStorage.setItem(KEY, JSON.stringify({ ...read(), ...o })); } catch {} };
  async function api(path, body) {
    const r = await fetch(path, body instanceof FormData ? { method: 'POST', body } : body ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) } : {});
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw Object.assign(new Error(typeof d.detail === 'string' ? d.detail : ''), { status: r.status });
    return d;
  }
  function note(words = '', bad = false) {
    $('note').textContent = words;
    $('note').hidden = !words;
    $('note').classList.toggle('bad', bad);
  }
  // Appens store vindue viser selv, at der skal logges ind
  function noteLogin() {
    note('Log ind i AI CLI Hub først. ', true);
    const b = Object.assign(document.createElement('button'), { type: 'button', textContent: 'Åbn og log ind' });
    b.onclick = () => { if (APP) tell('open/login'); else location.href = '/'; };
    $('note').append(b);
  }
  function theme() {
    let t = 'dark'; // samme valg som i hubben
    try { t = localStorage.getItem('aihub_tema') || t; } catch {}
    document.documentElement.dataset.theme = t === 'light' || (t !== 'dark' && matchMedia('(prefers-color-scheme:light)').matches) ? 'light' : 'dark';
  }

  function fit() {
    text.style.height = '40px';
    text.style.height = `${Math.min(190, text.scrollHeight)}px`;
    $('send').disabled = sending || !(text.value.trim() || files.length);
  }
  function drawFiles() {
    if (made && !sending) made.message = id();
    $('files').hidden = !files.length;
    $('files').replaceChildren(...files.map((f) => {
      const box = document.createElement('div'), x = document.createElement('button');
      box.className = 'file';
      box.title = f.file.name;
      if (f.url) box.append(Object.assign(new Image(), { src: f.url, alt: f.file.name }));
      else box.append(Object.assign(document.createElement('span'), { textContent: f.file.name }));
      x.type = 'button';
      x.textContent = '×';
      x.setAttribute('aria-label', `Fjern ${f.file.name}`);
      x.onclick = () => { drop(f); text.focus(); };
      box.append(x);
      return box;
    }));
    fit();
  }
  function drop(f) {
    if (sending) return;
    if (f.url) URL.revokeObjectURL(f.url);
    files = files.filter((o) => o !== f);
    drawFiles();
  }
  let later = []; // kom, mens der blev sendt. Hører til det næste spørgsmål
  function add(list, quiet) {
    if (sending) { later.push(...list); return; }
    if (!quiet) note();
    for (const file of list) {
      if (file.size > 50 * 1024 * 1024) { note(`${file.name} er større end 50 MB`, true); continue; }
      files.push({ file, url: /^image\/(png|jpe?g|gif|webp|avif|bmp)$/.test(file.type) ? URL.createObjectURL(file) : '' });
    }
    drawFiles();
  }

  // Hvem svarer, og hvor det skal hen
  const plain = (p) => String(p.chat_name || p.name).replace(/^[^\p{L}]+/u, '').replace(/^Auto.*/, 'Vælg selv').replace(/ \(Konto (\d+)\)/, ' $1');
  const option = (value, label) => new Option(label, value);
  function fillWhere() {
    const now = where.value || read().where || 'chat', box = document.createElement('optgroup');
    box.label = 'Fortsæt i';
    const chosen = chats.findIndex((c) => c.id === now); // den valgte bliver i listen, også når andre er nyere
    box.append(...chats.filter((_, i) => i < 6 || i === chosen).map((c) => option(c.id, String(c.title || 'Samtale').slice(0, 60))));
    where.replaceChildren(option('chat', 'Ny chat'), option('agent', 'Ny opgave'), ...(chats.length ? [box] : []));
    where.value = now;
    if (where.selectedIndex < 0) {
      where.value = 'chat';
      if (text.value.trim() || files.length) note('Samtalen findes ikke mere. Spørgsmålet sendes i en ny chat.');
    }
    agent.hidden = !fresh() || agent.options.length < 2;
  }
  const isNew = (v) => v === 'chat' || v === 'agent', fresh = () => isNew(where.value);
  function fillAgents() {
    const on = providers.filter((p) => p.connected && p.id !== 'auto'), now = agent.value || read().agent;
    agent.replaceChildren(...on.map((p) => option(p.id, plain(p))));
    const recent = chats.find((c) => on.some((p) => p.id === c.provider));
    agent.value = on.some((p) => p.id === now) ? now : recent?.provider || on[0]?.id || '';
  }
  let retry = 0;
  async function refresh() {
    clearTimeout(retry);
    theme();
    try {
      const models = api('/api/chat/models'); // kan tage lidt tid lige efter en genstart, så listen over samtaler venter ikke
      models.catch(() => {});
      const a = await api('/api/chats');
      chats = (a.chats || []).filter((c) => c.message_count).sort((x, y) => (y.updated_at || 0) - (x.updated_at || 0));
      fillWhere();
      providers = (await models).providers || [];
      fillAgents();
      fillWhere();
      plan();
      if (!sending && $('note').dataset.why === 'net') { note(); $('note').dataset.why = ''; }
      return true;
    } catch (e) {
      $('note').dataset.why = 'net';
      if (e.status !== 401) retry = setTimeout(refresh, 3000);
      if (e.status === 401) noteLogin(); else note('Der er ikke forbindelse til hubben lige nu', true);
      return false;
    }
  }
  // Samme model og indsats som sidst hos den, der skal svare
  function choices() {
    const surface = where.value, p = providers.find((x) => x.id === agent.value) || {};
    const usable = (surface === 'chat' ? p.chat_models : p.agent_models) || (p.models || []).map((m) => m.id);
    const before = chats.find((c) => c.provider === p.id && (c.surface === 'chat') === (surface === 'chat') && usable.includes(c.model)) || {};
    const task = surface === 'agent' && chats.find((c) => c.surface !== 'chat') || {};
    const model = before.model || (usable.includes(p.default_model) ? p.default_model : usable[0]) || '';
    return { provider: p.id, model, effort: before.effort || 'medium', mode: task.mode || 'auto', surface, ...(task.cwd && { cwd: task.cwd }) };
  }

  // En ny opgave arbejder samme sted og med samme lov som den seneste. Det skal kunne ses, før den sendes
  const MAY = { auto: 'arbejder selv', 'accept-edits': 'må rette filer', manual: 'spørger først', plan: 'lægger en plan først' };
  function plan() {
    const o = where.value === 'agent' && providers.length ? choices() : null;
    $('plan').hidden = !o;
    if (o) $('plan').textContent = `${o.cwd ? `I mappen ${o.cwd.split('/').filter(Boolean).slice(-2).join('/')}. ` : ''}Agenten ${o.mode === 'manual' && !/^(claude|auto)/.test(o.provider) ? 'læser kun, for den kan ikke spørge undervejs' : MAY[o.mode] || o.mode}.`;
  }
  function lock(on) {
    sending = on;
    text.readOnly = on;
    for (const n of [where, agent, $('pick'), $('shot')]) n.disabled = on;
    if (!on && later.length) add(later.splice(0), true);
    fit();
  }
  async function send() {
    if (sending || !(text.value.trim() || files.length)) return;
    lock(true); // før der ventes på noget, så to tryk ikke bliver til to spørgsmål
    let chat = '';
    try { chat = await deliver(text.value.trim()); } catch (e) {
      // Samtalen er slettet imens
      if (e.status === 410 || e.status === 404 || (e.status === 400 && e.upload && /slettet/.test(e.message))) {
        made = null;
        if (!fresh()) { chats = chats.filter((c) => c.id !== where.value); fillWhere(); } else note('Det blev ikke sendt. Prøv igen.', true);
      } else if (e.status === 401) noteLogin(); else note(e.status && e.message || 'Det blev ikke sendt. Prøv igen.', true);
    }
    if (chat) {
      text.value = '';
      files.splice(0).forEach((f) => f.url && URL.revokeObjectURL(f.url));
      if (!fresh()) where.value = isNew(read().where) ? read().where : 'chat';
      agent.hidden = !fresh() || agent.options.length < 2;
      note();
      drawFiles();
    }
    lock(false);
    text.focus();
    if (chat) { if (APP) tell(`open/${chat}`); else location.href = `/?samtale=${chat}`; }
  }
  // Giver samtalens nummer, når spørgsmålet er afleveret
  async function deliver(words) {
    if (!providers.length && !(await refresh())) return '';
    const target = where.value, who = agent.value, opts = isNew(target) ? choices() : {};
    if (isNew(target) && !who) { note('Ingen af agenterne er logget ind', true); return ''; }
    note(files.length ? 'Sender filerne…' : '');
    // Går det galt undervejs, bruges den samme samtale og det samme nummer igen, så intet kommer to gange
    if (made?.target !== target || made.agent !== who) made = { target, agent: who, message: id(), chat: isNew(target) ? '' : target };
    // Med et navn fra begyndelsen kan hubben ikke tage den for en tom samtale og bruge den til noget andet
    const title = (words.split('\n')[0] || files[0]?.file.name || 'Hurtigt spørgsmål').slice(0, 60);
    if (!made.chat) made.chat = (await api('/api/chats', { ...opts, title })).chat.id;
    for (const f of files) {
      if (f.sent?.chat === made.chat) continue;
      const form = new FormData();
      form.append('file', f.file, f.file.name);
      const { attachment } = await api(`/api/chats/${made.chat}/upload`, form).catch((e) => { throw Object.assign(e, { upload: true }); });
      f.sent = { chat: made.chat, at: attachment };
    }
    await api(`/api/chats/${made.chat}/queue`, { ...opts, prompt: words, message_id: made.message, attachments: files.map((f) => f.sent.at) });
    if (isNew(target)) save({ where: target, agent: who });
    const chat = made.chat;
    made = null;
    return chat;
  }

  $('form').addEventListener('submit', (e) => { e.preventDefault(); send(); });
  text.addEventListener('input', () => { if (!sending) { note(); if (made) made.message = id(); } fit(); });
  const composing = (e) => e.isComposing || e.keyCode === 229; // Enter eller Esc hører til skrivehjælpen
  text.addEventListener('keydown', (e) => { if (e.key === 'Enter' && !e.shiftKey && !composing(e)) { e.preventDefault(); send(); } });
  where.addEventListener('change', () => { agent.hidden = !fresh() || agent.options.length < 2; plan(); text.focus(); });
  agent.addEventListener('change', () => { plan(); text.focus(); });
  $('pick').onclick = () => { picking = true; $('file').click(); };
  $('file').addEventListener('change', () => { picking = false; add($('file').files); $('file').value = ''; text.focus(); });
  $('file').addEventListener('cancel', () => { picking = false; text.focus(); });
  addEventListener('focus', () => { picking = false; });
  addEventListener('paste', (e) => { const got = [...(e.clipboardData?.files || [])]; if (got.length) { e.preventDefault(); add(got); } });
  addEventListener('dragover', (e) => { e.preventDefault(); document.querySelector('main').classList.add('over'); });
  addEventListener('dragleave', (e) => { if (!e.relatedTarget) document.querySelector('main').classList.remove('over'); });
  addEventListener('drop', (e) => { e.preventDefault(); document.querySelector('main').classList.remove('over'); add([...(e.dataTransfer?.files || [])]); });
  addEventListener('keydown', (e) => { if (e.key === 'Escape' && !composing(e)) tell('hide'); });
  // Et klik ved siden af kortet lukker
  document.body.addEventListener('mousedown', (e) => { if (e.target === document.body) tell('hide'); });

  if (APP && APP.platform !== 'linux') {
    $('shot').hidden = false;
    $('shot').onclick = () => tell('shot');
  }
  // Det, appen kalder
  window.__quick = {
    shown() { text.focus(); refresh(); },
    // Man har klikket et andet sted. Er man i gang med noget, bliver linjen stående.
    left() { if (!picking && !sending && !text.value.trim() && !files.length) tell('hide'); },
    image(base64) {
      const bytes = Uint8Array.from(atob(base64), (c) => c.charCodeAt(0));
      add([new File([bytes], `Skærmbillede ${new Date().toLocaleString('da-DK', { dateStyle: 'short', timeStyle: 'medium' }).replace(/[/:]/g, '.')}.png`, { type: 'image/png' })]);
      text.focus();
    },
    say(words) { note(words); text.focus(); },
  };
  theme();
  matchMedia('(prefers-color-scheme:light)').addEventListener('change', theme);
  refresh();
  fit();
  if (document.readyState === 'complete') tell('ready'); else addEventListener('load', () => tell('ready'));
})();
