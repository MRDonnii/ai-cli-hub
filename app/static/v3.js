(() => {
  const ui = window.__ui;
  const { $, api, el, row, group, note } = ui;

  function esc(str) {
    return String(str ?? '').replace(/[&<>"']/g, (c) => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
    }[c]));
  }

  // ==================== 1. GIT & FIL-PANEL ====================
  async function refreshGitDrawer() {
    const drawer = $('git-drawer');
    if (!drawer || drawer.classList.contains('hidden')) return;
    const cwd = $('chat-cwd')?.value || '/home/aihub/projects', chat = window.__getActiveChatId?.() || '';
    const old = () => drawer.classList.contains('hidden') || cwd !== ($('chat-cwd')?.value || '/home/aihub/projects') || chat !== (window.__getActiveChatId?.() || '');
    $('git-drawer-cwd').textContent = cwd;
    const body = $('git-drawer-files');
    body.innerHTML = '<div class="muted">Henter ændringer …</div>';
    try {
      const st = await api(`/api/git/status?cwd=${encodeURIComponent(cwd)}`);
      if (old()) return;
      // Uden git kan intet gemmes eller sendes, men hubben ved selv, hvad agenten har ændret i samtalen
      $('git-branch-badge').classList.toggle('hidden', !st.is_repo);
      $('git-commit-msg').parentElement.classList.toggle('hidden', !st.is_repo);
      if (!st.is_repo) {
        const got = chat ? await api(`/api/changes/answer?${new URLSearchParams({ chat, m: 'alle' })}`).catch(() => ({ files: [] })) : { files: [] };
        if (old()) return;
        body.replaceChildren(note(got.files.length ? 'Filer, agenten har ændret i denne samtale. Tryk på en for at se hvad.' : 'Agenten har ikke ændret nogen filer i denne samtale endnu. Under Filer kan du se alt i mappen.', 'soft'),
          ...got.files.map((f) => {
            const b = el('button', 'git-file-row git-mine', ui.icon('file'), el('span', '', f.p.split('/').pop()), el('small', '', f.k === 'add' ? 'ny' : f.k === 'delete' ? 'slettet' : 'ændret'));
            b.type = 'button';
            b.title = f.p;
            b.addEventListener('click', () => window.__changes.open({ chat, m: 'alle', file: f.p }));
            return b;
          }));
        return;
      }
      $('git-branch-badge').textContent = `${st.branch}${st.ahead ? ` ↑${st.ahead}` : ''}${st.behind ? ` ↓${st.behind}` : ''}`;
      if (!st.files.length) {
        body.innerHTML = '<div class="muted">Alt er gemt. Der er ingen ændringer.</div>';
      } else {
        body.innerHTML = st.files.map((f) => `
          <button type="button" class="git-file-row git-mine" data-path="${esc(`${st.root}/${f.path}`)}">
            <span class="badge badge-warn">${esc(f.status)}</span>
            <span data-raa style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${esc(f.path)}</span>
          </button>
        `).join('');
        const rest = (st.files_total || 0) - st.files.length; // hubben sender kun de første
        if (rest > 0) body.append(note(`og ${rest} mere`, 'soft'));
      }
    } catch (err) {
      body.innerHTML = `<div class="error-box">${esc(err.message)}</div>`;
    }
  }

  const syncGitClass = () => document.documentElement.classList.toggle('git-open', Boolean($('git-drawer') && !$('git-drawer').classList.contains('hidden')));
  if ($('git-drawer')) new MutationObserver(syncGitClass).observe($('git-drawer'), { attributes: true, attributeFilter: ['class'] });
  syncGitClass();
  $('chat-git-toggle')?.addEventListener('click', () => {
    $('git-drawer')?.classList.toggle('hidden');
    syncGitClass();
    refreshGitDrawer();
  });
  $('git-close-btn')?.addEventListener('click', () => { $('git-drawer')?.classList.add('hidden'); syncGitClass(); });
  $('git-refresh-btn')?.addEventListener('click', refreshGitDrawer);
  $('git-drawer-files')?.addEventListener('click', (e) => {
    const row = e.target.closest('[data-path]');
    if (row) window.__changes.open({ mode: 'projekt', cwd: $('git-drawer-cwd').textContent, file: row.dataset.path });
  });
  $('chat-cwd')?.addEventListener('change', refreshGitDrawer);
  // Skifter man samtale, eller bliver et svar færdigt, skal listen følge med
  let was = '';
  window.__every(() => {
    const id = window.__getActiveChatId?.() || '', now = `${id} ${Boolean(window.__chatState?.chats?.find((c) => c.id === id)?.running)}`;
    if (now !== was && !document.hidden) { was = now; refreshGitDrawer(); }
  }, 1000);

  async function doGitCommit(push) {
    const cwd = $('chat-cwd')?.value || '/home/aihub/projects';
    const msg = ($('git-commit-msg')?.value || '').trim();
    if (!msg) { $('git-commit-status').textContent = 'Skriv først, hvad du har ændret.'; return; }
    $('git-commit-status').textContent = push ? 'Gemmer og sender …' : 'Gemmer …';
    try {
      await api('/api/git/commit', { cwd, message: msg, push });
      $('git-commit-msg').value = '';
      $('git-commit-status').textContent = push ? 'Gemt og sendt.' : 'Gemt.';
      refreshGitDrawer();
    } catch (err) {
      $('git-commit-status').textContent = err.message;
    }
  }
  $('git-commit-btn')?.addEventListener('click', () => doGitCommit(false));
  $('git-push-btn')?.addEventListener('click', () => doGitCommit(true));

  // ==================== ØDELAGTE FILER ====================
  // Kan en af hubbens lister ikke læses, siges det. En tom liste ville se ud, som om alt var slettet.
  window.__brokenFiles = async (names) => {
    let changed = false;
    for (const f of (await api('/api/filer')).broken) {
      if (names?.includes(f.name)) continue;
      changed = await ui.ask({
        title: 'En fil er ødelagt', yes: 'Begynd forfra', danger: true, submit: () => api(`/api/filer/${encodeURIComponent(f.name)}/forfra`, {}),
        text: `${f.text} Der ligger også en kopi ved siden af. Begynder du forfra, er listen tom igen, men den ødelagte fil bliver gemt, så noget af indholdet måske kan reddes.`,
      }) || changed;
    }
    if (changed) location.reload();
  };
  const unread = (icon) => (e) => {
    if (!/ødelagt|kan ikke læses/.test(e.message)) return ui.toast(e.message, true);
    const box = icon === 'skills' ? skillList : planList;
    ui.draw(box, ['fejl', e.message], () => ui.empty(icon, e.message, ui.button('Hvad kan jeg gøre?', () => window.__brokenFiles())));
  };
  window.addEventListener('aihub-login', async () => {
    let told = [];
    try { told = JSON.parse(sessionStorage.getItem('aihub_filer') || '[]'); } catch {}
    try {
      const names = (await api('/api/filer')).broken.map((f) => f.name);
      try { sessionStorage.setItem('aihub_filer', JSON.stringify(names)); } catch {}
      if (names.some((n) => !told.includes(n))) await window.__brokenFiles(told);
    } catch {} // en gæst eller en ældre hub
  });

  // ==================== 2. SKILLS ====================
  const skillBox = el('div', ''), skillList = el('div', '');
  let skills = [], skillFind = '';
  $('skills-box').append(note('En skill er en fast opskrift, agenten følger, når du beder om den. Skriv / i en samtale for at bruge en.', 'soft'),
    ui.search('Søg i skills', (q) => { skillFind = q; paintSkills(); }), skillList, skillBox);
  skillList.append(ui.loading());
  const hit = (q, ...texts) => !q || texts.join(' ').toLowerCase().includes(q);

  function paintSkills() {
    const shown = skills.filter((s) => hit(skillFind, s.name, s.slug, s.description));
    ui.draw(skillList, ['s', skillFind, shown], () => (shown.length
      ? group('', shown.map((s) => row({ icon: 'skills', title: s.builtin ? s.name : window.__raa(s.name), sub: (s.builtin ? s.description : window.__raa(s.description)) || `/${s.slug}`, on: s.enabled !== false, onToggle: (enabled) => saveSkill({ ...s, enabled }), run: () => editSkill(s) })))
      : ui.empty('skills', skillFind ? 'Ingen skills passer på det, du har skrevet.' : 'Her kommer dine faste opskrifter.', !skillFind && ui.button('Lav den første', () => editSkill(), { cls: 'lead' }))));
    ui.draw(skillBox, [Boolean(skills.length)], () => skills.length && group('', [row({ icon: 'refresh', title: 'Kopiér til programmerne igen', arrow: false, run: async () => { await api('/api/skills/sync', {}); ui.toast('Dine skills ligger nu hos Claude, ChatGPT og Gemini.'); } })],
      'Så kan du også bruge dem i terminalen og i Claude-appen. Det sker af sig selv, når du gemmer.'));
  }
  async function loadSkills() {
    skills = (await api('/api/skills')).skills || [];
    paintSkills();
    // Samtalen viser de samme skills
    const chat = window.__chatState;
    if (chat) {
      chat.skills = skills;
      for (let i = 0; i < 2 && skills.length; i += 1) window.__toggleChatSkill?.(skills[0].id); // til og fra igen: tegner dem om
    }
  }
  async function saveSkill(s) {
    await api('/api/skills', { id: s.id || null, name: s.name, slug: s.slug || null, description: s.description || '', prompt: s.prompt, enabled: s.enabled !== false });
    await loadSkills();
  }
  function editSkill(s) {
    const name = ui.field('Navn', { value: s?.name || '', placeholder: 'F.eks. Ret stavefejl', autocapitalize: 'sentences' });
    const about = ui.field('Hvad gør den?', { value: s?.description || '', placeholder: 'Én kort linje', autocapitalize: 'sentences', spellcheck: true });
    const prompt = ui.field('Det skal agenten gøre', { tag: 'textarea', rows: 7, value: s?.prompt || '', placeholder: 'Skriv det, som du ville forklare det til en kollega.', spellcheck: true });
    const slug = ui.field('Genvej i samtalen', { value: s?.slug || '', placeholder: 'ret' }, 'Skriv / og genvejen forrest i en besked for at bruge den.');
    const me = ui.form({
      title: s ? s.name : 'Ny skill', fields: [name.box, about.box, prompt.box, slug.box],
      submit: async () => {
        if (!name.value.trim() || !prompt.value.trim()) throw new Error('Skriv både et navn og det, agenten skal gøre.');
        await saveSkill({ ...s, name: name.value.trim(), slug: slug.value.trim().replace(/^\//, ''), description: about.value.trim(), prompt: prompt.value.trim() });
      },
    });
    if (s) me.body.append(ui.button('Slet', async () => {
      me.close();
      if (await ui.ask({ title: `Slet ${s.name}?`, text: 'Den forsvinder også hos Claude, ChatGPT og Gemini.', yes: 'Slet', danger: true, submit: () => api(`/api/skills/${encodeURIComponent(s.id)}`, null, 'DELETE') })) await loadSkills();
    }, { cls: 'danger full' }));
  }
  ui.head('skills', () => ({ actions: [ui.round('Ny skill', 'plus', () => editSkill())] }));
  ui.onView('skills', () => loadSkills().catch(unread('skills')));

  // ==================== 3. VÆRKTØJER ====================
  // Det samme værktøj kan være sat op hos flere agenter. Her er det én række.
  const toolList = el('div', '');
  let tools = [], toolFind = '';
  const tested = {}; // svarene, fra der sidst blev prøvet
  $('mcp-box').append(note('Værktøjer giver agenterne adgang til andet end filerne, f.eks. dit smarte hjem eller en browser.', 'soft'), ui.search('Søg i værktøjer', (q) => { toolFind = q; paintTools(); }), toolList);
  toolList.append(ui.loading());
  const toolOk = (s) => tested[s.id]?.ok ?? s.ok;
  function paintTools() {
    const byName = new Map();
    for (const s of tools) if (hit(toolFind, s.name, s.cli, s.target)) byName.set(s.name, [...(byName.get(s.name) || []), s]);
    ui.draw(toolList, ['v', toolFind, [...byName], tested], () => (byName.size ? [
      group('', [...byName].map(([name, list]) => row({
        dot: list.every(toolOk) ? 'ok' : 'warn', title: name, sub: `Hos ${[...new Set(list.map((s) => ui.shortAgent(s.cli)))].join(', ')}`,
        value: list.every(toolOk) ? (list.every((s) => tested[s.id]) ? 'Svarer' : 'Klar') : 'Se efter', tone: list.every(toolOk) ? '' : 'warn', run: () => openTool(name),
      }))),
      !toolFind && group('', [row({ icon: 'check', title: 'Prøv dem alle', arrow: false, run: async () => { await Promise.all(tools.map(tryTool)); const bad = tools.filter((s) => !toolOk(s)).length; ui.toast(bad ? `${bad} svarer ikke.` : 'De svarer alle sammen.'); } })],
        'Nye værktøjer sættes op hos agenten selv. Bed den om det i en samtale.'),
    ] : ui.empty('tool', toolFind ? 'Ingen værktøjer passer på det, du har skrevet.' : 'Her kommer de værktøjer, dine agenter må bruge.')));
  }
  async function tryTool(s) {
    try { tested[s.id] = await api(`/api/mcp/${encodeURIComponent(s.id)}/test`, {}); } catch (err) { tested[s.id] = { ok: false, detail: err.message }; }
    paintTools();
  }
  function openTool(name) {
    const list = tools.filter((s) => s.name === name), host = el('div', '');
    const paint = () => host.replaceChildren(group('', list.map((s) => row({
      dot: toolOk(s) ? 'ok' : 'warn', title: ui.shortAgent(s.cli), sub: tested[s.id]?.detail || s.target, wrap: true, value: tested[s.id] ? (toolOk(s) ? 'Svarer' : 'Svarer ikke') : '',
    })), list.length === 1 || tested[list[0].id] ? '' : 'Prøv det, så ser du, om det svarer hos dem alle.'));
    paint();
    ui.sheet({ title: name, body: host, foot: ui.button('Prøv forbindelsen', async () => { await Promise.all(list.map(tryTool)); paint(); }, { cls: 'lead full' }) });
  }
  const loadTools = async () => { tools = (await api('/api/mcp')).servers || []; paintTools(); };
  ui.head('mcp', () => ({ actions: [ui.round('Hent igen', 'refresh', loadTools)] }));
  ui.onView('mcp', () => loadTools().catch((e) => ui.toast(e.message, true)));

  // ==================== 4. PLANLAGT ====================
  const planList = el('div', '');
  let tasks = [], night = {}, hubOffset = null, planFind = '';
  const planSearch = ui.search('Søg i planlagt', (q) => { planFind = q; paintPlan(); });
  $('schedules-box').append(note('Agenten arbejder selv på det tidspunkt, du vælger. Svaret ligger bagefter som en samtale.', 'soft'), planSearch, planList);
  planList.append(ui.loading());
  const DAYS = ['mandag', 'tirsdag', 'onsdag', 'torsdag', 'fredag', 'lørdag', 'søndag'];
  const joined = (list) => (list.length > 1 ? `${list.slice(0, -1).join(', ')} og ${list[list.length - 1]}` : list[0] || '');
  const at = (t) => `kl. ${ui.two(t.hour)}.${ui.two(t.minute)}`;
  const day = (d) => (ui.dayGap(d) === 0 ? `i dag ${ui.when(d)}` : d.getFullYear() === new Date().getFullYear() || Math.abs(ui.dayGap(d)) < 60 ? ui.when(d) : `${d.toLocaleDateString('da-DK', { day: 'numeric', month: 'short', year: 'numeric' })} ${ui.clock(d)}`);
  function pattern(t) {
    const days = [...(t.days || [])].sort((a, b) => a - b), all = days.join('');
    if (t.repeat === 'weekly') return `${{ '01234': 'Hverdage', '56': 'Weekender', '0123456': 'Hver dag' }[all] || `Hver ${joined(days.length > 2 ? days.map((d) => DAYS[d].slice(0, 3)) : days.map((d) => DAYS[d]))}`} ${at(t)}`;
    if (t.repeat === 'hourly') return t.every > 1 ? `Hver ${t.every}. time` : 'Hver time';
    if (t.repeat === 'once') return 'Én gang';
    return `Hver dag ${at(t)}`;
  }
  function lastRun(t) {
    const st = t.last_status || '';
    if (t.running) return 'Arbejder nu';
    if (/^Fejl/.test(st)) return 'Gik galt sidst';
    if (/^Kører/.test(st)) return 'Blev afbrudt sidst';
    if (!t.last_run_at) return 'Ikke kørt endnu';
    const when = day(new Date(t.last_run_at * 1000));
    return /^Intet/.test(st) ? `Intet at melde ${when}` : `Sidst ${when}`;
  }
  const next = (t) => (t.due ? 'Venter på at gå i gang' : t.next_at ? `Næste gang: ${day(new Date(t.next_at * 1000))}` : t.repeat === 'once' && t.last_run_at ? 'Er kørt' : 'Slået fra');
  const IDEAS = [
    { name: 'Morgentjek af serverne', repeat: 'daily', hour: 6, minute: 45, only_news: true, prompt: 'Se, om serverne og programmerne på dem kører, som de skal: plads på diskene, hukommelse, og om noget er gået i stå. Ret ikke noget selv. Skriv kort, hvad der skal ordnes.' },
    { name: 'Ugens ændringer', repeat: 'weekly', days: [4], hour: 14, minute: 45, prompt: 'Gennemgå, hvad der er ændret i projektet den seneste uge. Skriv det vigtigste i højst ti linjer, og nævn, hvad der stadig mangler.' },
    { name: 'Tjek af sikkerhedskopier', repeat: 'weekly', days: [0], hour: 7, minute: 45, only_news: true, prompt: 'Se, om sikkerhedskopierne er taget som planlagt den seneste uge, og om de er fyldt med det, de skal. Ret ikke noget selv. Skriv kort, hvis noget mangler.' },
    { name: 'Hold øje med nye fejl', repeat: 'hourly', every: 4, hour: 8, minute: 15, only_news: true, same_chat: true, prompt: 'Se efter nye fejl i loggene, siden du kiggede sidst. Skriv kun om dem, der kræver, at nogen gør noget, og hvad du vil foreslå.' },
  ];
  function planRow(t) {
    const r = row({ icon: 'clock', title: window.__raa(t.name), sub: t.running ? 'Arbejder nu' : next(t), on: t.enabled, onToggle: (enabled) => api(`/api/schedules/tasks/${t.id}/enabled`, { enabled }).then(loadPlan), run: () => editTask(t) });
    r.querySelector('.u-lines').append(ui.el('span', 'u-facts', `${pattern(t)}${t.running || !t.last_run_at ? '' : ` · ${lastRun(t)}`}`));
    return r;
  }
  function paintPlan() {
    planSearch.classList.toggle('hidden', tasks.length < 6 && !planFind);
    const shown = tasks.filter((t) => hit(planFind, t.name, t.prompt)).sort((a, b) => (a.next_at || 1e12) - (b.next_at || 1e12) || a.hour * 60 + a.minute - b.hour * 60 - b.minute);
    ui.draw(planList, ['p', planFind, shown, night, new Date().toDateString()], () => [
      shown.length ? group('', shown.map(planRow))
        : ui.empty('clock', planFind ? 'Intet planlagt passer på det, du har skrevet.' : 'Der er ikke planlagt noget endnu.', !planFind && ui.button('Planlæg noget', () => editTask(), { cls: 'lead' })),
      !tasks.length && group('Forslag', IDEAS.map((i) => row({ icon: 'plus', title: i.name, sub: pattern(i), run: () => editTask(null, i) }))),
      group('Af sig selv', [row({ icon: 'updates', title: 'Opdatering af programmerne', sub: night.enabled ? `Hver nat ${at({ hour: night.hour ?? 4, minute: night.minute ?? 0 })}` : 'Slået fra', run: () => ui.open('updates') })]),
    ]);
  }
  async function loadPlan() {
    const d = await api('/api/schedules');
    tasks = d.tasks || [];
    night = d.auto_update_clis || {};
    hubOffset = d.offset;
    paintPlan();
  }
  async function saveTask(t) {
    const { task } = await api('/api/schedules/tasks', {
      id: t.id || null, name: t.name, prompt: t.prompt, provider: t.provider, model: t.model || '', cwd: t.cwd, hour: t.hour, minute: t.minute, enabled: t.enabled !== false,
      repeat: t.repeat || 'daily', days: t.days || [], every: t.every || 1, date: t.date || '', same_chat: Boolean(t.same_chat), only_news: Boolean(t.only_news), chat_id: t.chat_id || '', mode: t.mode || null, surface: t.surface || null, ultracode: t.ultracode ?? null,
    });
    await loadPlan();
    return tasks.find((x) => x.id === task?.id);
  }
  window.__openChatFromSched = (id) => {
    if (window.__mobile) return window.__mobile.openChat(id);
    document.querySelector('.nav-item[data-view="chat"]').click();
    setTimeout(() => window.__openChat(id), 120);
  };
  // Ugedagene som syv runde knapper
  function dayPicker(chosen) {
    const picked = new Set(chosen);
    const box = ui.el('div', 'u-field', ui.el('span', '', 'Dage'), ui.el('div', 'plan-days', DAYS.map((name, i) => {
      const b = ui.el('button', '', name[0].toUpperCase() + name[1]);
      b.type = 'button';
      b.setAttribute('aria-label', name);
      b.setAttribute('aria-pressed', picked.has(i));
      b.addEventListener('click', () => { if (!picked.delete(i)) picked.add(i); b.setAttribute('aria-pressed', picked.has(i)); b.dispatchEvent(new Event('input', { bubbles: true })); });
      return b;
    })));
    return { box, get value() { return [...picked].sort((a, b) => a - b); } };
  }
  // Der er ingen at spørge, når en opgave går i gang, så her står, hvad agenten gør uden et ja.
  const MAY = {
    auto: ['Arbejde selv', 'Går i gang uden at spørge, også med at rette og slette.'],
    'accept-edits': ['Rette filer', 'Det, den ellers skulle spørge om, bliver ikke gjort.'],
    plan: ['Kun se efter', 'Læser og foreslår, men ændrer ingenting.'],
    manual: ['Spørge først', 'Det, den skulle spørge om, bliver ikke gjort.'],
    chat: ['Kun svare', 'Har ikke adgang til filer og programmer.'],
  };
  const isoDay = (d) => `${d.getFullYear()}-${ui.two(d.getMonth() + 1)}-${ui.two(d.getDate())}`;
  // t: en gemt opgave. draft: et forslag eller et spørgsmål fra en samtale, som felterne udfyldes med.
  function editTask(t, draft) {
    const v = t || draft || {};
    const name = ui.field('Navn', { value: v.name || '', placeholder: 'F.eks. Morgentjek', autocapitalize: 'sentences' });
    const prompt = ui.field('Det skal agenten gøre', { tag: 'textarea', rows: 5, value: v.prompt || '', placeholder: 'F.eks. Se, om alt i huset virker, og skriv kort, hvis noget skal ordnes.', spellcheck: true });
    const often = ui.select('Hvor tit', [['daily', 'Hver dag'], ['weekly', 'Bestemte ugedage'], ['hourly', 'Flere gange om dagen'], ['once', 'Én gang']], v.repeat || 'daily');
    const days = dayPicker(v.days?.length ? v.days : [0, 1, 2, 3, 4]);
    const every = ui.select('Hvor ofte', [1, 2, 3, 4, 6, 8, 12].map((n) => [n, n > 1 ? `Hver ${n}. time` : 'Hver time']), v.every || 4);
    const today = new Date(), soon = new Date(Date.now() + 86400000);
    const date = ui.field('Dato', { type: 'date', value: v.date || isoDay(soon), min: isoDay(today) });
    const time = ui.field('Tidspunkt', { type: 'time', value: `${ui.two(v.hour ?? 7)}:${ui.two(v.minute ?? 30)}` }, ' ');
    const who = ui.select('Agent', ui.agents(), v.provider ? window.__standIn(v.provider) : window.__agentFor('claude-primary'));
    const cwd = ui.select('Mappe', [...$('ql-project').options].map((o) => [o.value, o.textContent.replace(/^\[[^\]]*\]\s*/, '')]), v.cwd || '/home/aihub/projects');
    const had = v.surface === 'chat' ? 'chat' : v.mode || 'auto';
    const may = ui.select('Agenten må', Object.entries(MAY).filter(([k]) => k !== 'manual' || had === k).map(([k, [text]]) => [k, text]), had);
    may.box.append(ui.el('small'));
    const S = window.__chatState, sizes = S.ultraSizes.map(([id, name, note]) => [id, `${name} (${note.toLowerCase()})`]);
    const ultra = ui.select('Ultracode: flere agenter på én gang', [['same', 'Som i samtalen'], ['', 'Slået fra'], ...sizes], v.ultracode ?? (v.id && v.same_chat ? 'same' : ''));
    const asChat = ultra.options[0];
    const same = ui.check('Fortsæt i samme samtale hver gang', v.same_chat);
    const quiet = ui.check('Giv kun besked, hvis der er noget at sige', v.only_news);
    const canUltra = () => {
      const p = S.catalog.providers.find((x) => x.id === who.value), id = (v.provider === who.value && v.model) || p?.default_model;
      return Boolean(p?.models?.find((m) => m.id === id)?.ultracode);
    };
    const clock = () => (time.value || '07:30').split(':').map(Number);
    function fit() {
      const mode = often.value, n = Number(every.value), [h, m] = clock(), hint = time.box.querySelector('small');
      days.box.hidden = mode !== 'weekly';
      every.box.hidden = mode !== 'hourly';
      date.box.hidden = mode !== 'once';
      same.box.hidden = mode === 'once';
      time.box.firstChild.textContent = mode === 'hourly' ? 'Regnet fra' : 'Tidspunkt';
      const hours = Array.from({ length: 24 }, (_, i) => i).filter((i) => i % n === h % n).map((i) => `${ui.two(i)}.${ui.two(m)}`);
      hint.textContent = mode !== 'hourly' ? '' : n > 1 ? `Kl. ${joined(hours)}` : m ? `${m} minutter over hver hele time` : 'Hver hele time';
      // Står telefonen i et andet land end hubben, er det hubbens ur, der gælder.
      const off = hubOffset === null ? 0 : hubOffset + new Date().getTimezoneOffset();
      if (off) hint.textContent += `${hint.textContent && '. '}Efter hubbens ur, som nu er ${ui.clock(new Date(Date.now() + off * 60000))}.`;
      hint.hidden = !hint.textContent;
      may.box.querySelector('small').textContent = MAY[may.value][1];
      cwd.box.hidden = may.value === 'chat';
      // Kun en opgave, der fortsætter i en samtale, har en at følge.
      const follows = same.checked && mode !== 'once';
      if (!follows && ultra.value === 'same') ultra.value = '';
      if (follows !== asChat.isConnected) follows ? ultra.prepend(asChat) : asChat.remove();
      ultra.box.hidden = may.value === 'chat' || !canUltra();
    }
    for (const f of [often, every, time, may, who, same]) f.addEventListener('input', fit);
    fit();
    const sign = () => JSON.stringify([...me.body.querySelectorAll('input, textarea, select')].map((f) => (f.type === 'checkbox' ? f.checked : f.value)).concat([...days.box.querySelectorAll('button')].map((b) => b.getAttribute('aria-pressed'))));
    const me = ui.form({
      title: t ? t.name : 'Planlæg noget', submitText: t ? 'Gem' : 'Planlæg', fields: [
        t && group('', [
          row({ icon: 'play', title: 'Kør nu', arrow: false, run: async () => {
            // Det er den gemte opgave, der køres, og ikke det, der er rettet i felterne
            if (sign() !== before) throw new Error('Du har rettet i opgaven. Gem først, og kør den så.');
            const { chat_id: id } = await api(`/api/schedules/tasks/${t.id}/run`, {}); me.close(); window.__openChatFromSched(id); } }),
          t.last_chat_id && t.last_run_at && row({ icon: 'chat', title: 'Se seneste svar', run: () => { me.close(); window.__openChatFromSched(t.last_chat_id); } }),
        ].filter(Boolean), /^Fejl/.test(t.last_status || '') ? t.last_status : `${lastRun(t)}.`),
        name.box, prompt.box, may.box, often.box, days.box, every.box, date.box, time.box, ui.el('div', 'plan-checks', same.box, quiet.box), who.box, ultra.box, cwd.box].filter(Boolean),
      submit: async () => {
        if (!name.value.trim() || !prompt.value.trim()) throw new Error('Skriv både et navn og det, agenten skal gøre.');
        const [hour, minute] = clock();
        const saved = await saveTask({
          ...v, name: name.value.trim(), prompt: prompt.value.trim(), provider: who.value, model: v.provider === who.value ? v.model : '', cwd: cwd.value, hour, minute,
          repeat: often.value, days: days.value, every: Number(every.value), date: date.value, same_chat: same.checked && often.value !== 'once', only_news: quiet.checked,
          surface: may.value === 'chat' ? 'chat' : 'agent', mode: may.value === 'chat' ? v.mode : may.value,
          ultracode: ultra.box.hidden ? v.ultracode ?? null : ultra.value,
          enabled: !t || t.enabled || (often.value === 'once' && (date.value !== t.date || hour !== t.hour || minute !== t.minute)),
        });
        if (saved?.next_at) ui.toast(next(saved));
      },
    });
    const before = sign();
    if (t) me.body.append(ui.button('Slet', async () => {
      me.close();
      if (await ui.ask({ title: `Slet ${t.name}?`, text: 'Den bliver ikke kørt mere. De svar, du har fået, bliver liggende.', yes: 'Slet', danger: true, submit: () => api(`/api/schedules/tasks/${t.id}`, null, 'DELETE') })) await loadPlan();
    }, { cls: 'danger full' }));
  }
  // Fra en samtale er Planlagt måske ikke hentet endnu, og så kendes hubbens ur ikke.
  window.__plan = async (draft) => { if (hubOffset === null) await loadPlan().catch(() => {}); editTask(null, draft); };
  ui.head('schedules', () => ({ actions: [ui.round('Planlæg noget', 'plus', () => editTask())] }));
  ui.onView('schedules', () => loadPlan().catch(unread('clock')));
})();
