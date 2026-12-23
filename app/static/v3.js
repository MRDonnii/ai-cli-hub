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
    const cwd = $('chat-cwd')?.value || '/home/aihub/projects';
    $('git-drawer-cwd').textContent = cwd;
    const body = $('git-drawer-files');
    body.innerHTML = '<div class="muted">Henter ændringer …</div>';
    try {
      const st = await api(`/api/git/status?cwd=${encodeURIComponent(cwd)}`);
      if (!st.is_repo) {
        $('git-branch-badge').textContent = 'Ingen historik';
        body.innerHTML = '<div class="muted">Mappen gemmer ikke historik, så der er ingen ændringer at vise.</div>';
        return;
      }
      $('git-branch-badge').textContent = `${st.branch}${st.ahead ? ` ↑${st.ahead}` : ''}${st.behind ? ` ↓${st.behind}` : ''}`;
      if (!st.files.length) {
        body.innerHTML = '<div class="muted">Alt er gemt. Der er ingen ændringer.</div>';
      } else {
        body.innerHTML = st.files.map((f) => `
          <div class="git-file-row" data-path="${esc(`${st.root}/${f.path}`)}">
            <span class="badge badge-warn">${esc(f.status)}</span>
            <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${esc(f.path)}</span>
          </div>
        `).join('');
      }
    } catch (err) {
      body.innerHTML = `<div class="error-box">${esc(err.message)}</div>`;
    }
  }

  $('chat-git-toggle')?.addEventListener('click', () => {
    $('git-drawer')?.classList.toggle('hidden');
    refreshGitDrawer();
  });
  $('git-close-btn')?.addEventListener('click', () => $('git-drawer')?.classList.add('hidden'));
  $('git-refresh-btn')?.addEventListener('click', refreshGitDrawer);
  $('git-drawer-files')?.addEventListener('click', (e) => {
    const row = e.target.closest('[data-path]');
    if (row) window.__changes.open({ mode: 'projekt', cwd: $('git-drawer-cwd').textContent, file: row.dataset.path });
  });
  $('chat-cwd')?.addEventListener('change', refreshGitDrawer);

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

  // ==================== 2. SAMMENLIGN TO AGENTER ====================
  $('chat-compare-btn')?.addEventListener('click', () => {
    const pSrc = $('chat-provider');
    if (pSrc && $('cmp-left-prov')) {
      $('cmp-left-prov').innerHTML = pSrc.innerHTML;
      $('cmp-right-prov').innerHTML = pSrc.innerHTML;
      $('cmp-left-prov').value = 'claude-primary';
      $('cmp-right-prov').value = 'codex';
    }
    const curInp = ($('chat-input')?.value || '').trim();
    if (curInp && $('cmp-prompt')) $('cmp-prompt').value = curInp;
    $('compare-modal')?.classList.remove('hidden');
  });
  $('compare-close-btn')?.addEventListener('click', () => $('compare-modal')?.classList.add('hidden'));

  $('compare-run-btn')?.addEventListener('click', async () => {
    const prompt = ($('cmp-prompt')?.value || '').trim();
    if (!prompt) return;
    const btn = $('compare-run-btn');
    btn.disabled = true;
    btn.textContent = 'Begge arbejder …';
    $('cmp-left-out').textContent = 'Venter på svar …';
    $('cmp-right-out').textContent = 'Venter på svar …';
    try {
      const res = await api('/api/chat/compare', {
          prompt,
          cwd: $('chat-cwd')?.value || '/home/aihub/projects',
          left_provider: $('cmp-left-prov').value,
          right_provider: $('cmp-right-prov').value,
        });
      $('cmp-left-head').textContent = `${ui.agentName(res.left.provider)}${res.left.model ? ` · ${res.left.model}` : ''}`;
      $('cmp-right-head').textContent = `${ui.agentName(res.right.provider)}${res.right.model ? ` · ${res.right.model}` : ''}`;
      $('cmp-left-out').textContent = res.left.content || 'Der kom ikke noget svar.';
      $('cmp-right-out').textContent = res.right.content || 'Der kom ikke noget svar.';
    } catch (err) {
      $('cmp-left-out').textContent = err.message;
    } finally {
      btn.disabled = false;
      btn.textContent = 'Sammenlign';
    }
  });

  // ==================== 3. SKILLS ====================
  const skillBox = el('div', ''), skillList = el('div', '');
  let skills = [], skillFind = '';
  $('skills-box').append(note('En skill er en fast opskrift, agenten følger, når du beder om den. Skriv / i en samtale for at bruge en.', 'soft'),
    ui.search('Søg i skills', (q) => { skillFind = q; paintSkills(); }), skillList, skillBox);
  skillList.append(ui.loading());
  const hit = (q, ...texts) => !q || texts.join(' ').toLowerCase().includes(q);

  function paintSkills() {
    const shown = skills.filter((s) => hit(skillFind, s.name, s.slug, s.description));
    ui.draw(skillList, ['s', skillFind, shown], () => (shown.length
      ? group('', shown.map((s) => row({ icon: 'skills', title: s.name, sub: s.description || `/${s.slug}`, on: s.enabled !== false, onToggle: (enabled) => saveSkill({ ...s, enabled }), run: () => editSkill(s) })))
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
    if (s) me.ok.after(ui.button('Slet', async () => {
      me.close();
      if (await ui.ask({ title: `Slet ${s.name}?`, text: 'Den forsvinder også hos Claude, ChatGPT og Gemini.', yes: 'Slet', danger: true, submit: () => api(`/api/skills/${encodeURIComponent(s.id)}`, null, 'DELETE') })) await loadSkills();
    }, { cls: 'danger full' }));
  }
  ui.head('skills', () => ({ actions: [ui.round('Ny skill', 'plus', () => editSkill())] }));
  ui.onView('skills', () => loadSkills().catch((e) => ui.toast(e.message, true)));

  // ==================== 4. VÆRKTØJER ====================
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

  // ==================== 5. PLANLAGT ====================
  const planList = el('div', '');
  let tasks = [], night = {}, planFind = '';
  const planSearch = ui.search('Søg i planlagt', (q) => { planFind = q; paintPlan(); });
  $('schedules-box').append(note('Agenten arbejder selv på det tidspunkt, du vælger, hver dag. Svaret ligger bagefter som en samtale.', 'soft'), planSearch, planList);
  planList.append(ui.loading());
  const at = (t) => `kl. ${ui.two(t.hour)}.${ui.two(t.minute)}`;
  const lastRun = (t) => (/^Fejl/.test(t.last_status || '') ? 'Gik galt sidst' : /^Kører/.test(t.last_status || '') ? 'Arbejder nu' : t.last_run_at ? `Sidst ${ui.when(new Date(t.last_run_at * 1000))}` : 'Ikke kørt endnu');
  function paintPlan() {
    planSearch.classList.toggle('hidden', tasks.length < 6 && !planFind);
    const shown = tasks.filter((t) => hit(planFind, t.name, t.prompt)).sort((a, b) => a.hour * 60 + a.minute - b.hour * 60 - b.minute);
    ui.draw(planList, ['p', planFind, shown, night, new Date().toDateString()], () => [
      shown.length ? group('', shown.map((t) => row({ icon: 'clock', title: t.name, sub: `Hver dag ${at(t)} · ${lastRun(t)}`, on: t.enabled, onToggle: (enabled) => saveTask({ ...t, enabled }), run: () => editTask(t) })))
        : ui.empty('clock', planFind ? 'Intet planlagt passer på det, du har skrevet.' : 'Der er ikke planlagt noget endnu.', !planFind && ui.button('Planlæg noget', () => editTask(), { cls: 'lead' })),
      group('Af sig selv', [row({ icon: 'updates', title: 'Opdatering af programmerne', sub: night.enabled ? `Hver nat ${at({ hour: night.hour ?? 4, minute: night.minute ?? 0 })}` : 'Slået fra', run: () => ui.open('updates') })]),
    ]);
  }
  async function loadPlan() {
    const d = await api('/api/schedules');
    tasks = d.tasks || [];
    night = d.auto_update_clis || {};
    paintPlan();
  }
  async function saveTask(t) {
    await api('/api/schedules/tasks', { id: t.id || null, name: t.name, prompt: t.prompt, provider: t.provider, model: t.model || '', cwd: t.cwd, hour: t.hour, minute: t.minute, enabled: t.enabled !== false });
    await loadPlan();
  }
  window.__openChatFromSched = (id) => {
    if (window.__mobile) return window.__mobile.openChat(id);
    document.querySelector('.nav-item[data-view="chat"]').click();
    setTimeout(() => window.__openChat(id), 120);
  };
  function editTask(t) {
    const name = ui.field('Navn', { value: t?.name || '', placeholder: 'F.eks. Morgentjek', autocapitalize: 'sentences' });
    const prompt = ui.field('Det skal agenten gøre', { tag: 'textarea', rows: 5, value: t?.prompt || '', placeholder: 'F.eks. Se, om alt i huset virker, og skriv kort, hvis noget skal ordnes.', spellcheck: true });
    const time = ui.field('Tidspunkt, hver dag', { type: 'time', value: `${ui.two(t?.hour ?? 7)}:${ui.two(t?.minute ?? 30)}` });
    const who = ui.select('Agent', ui.agents(), t?.provider || window.__agentFor('claude-primary'));
    const cwd = ui.select('Mappe', [...$('ql-project').options].map((o) => [o.value, o.textContent.replace(/^\[[^\]]*\]\s*/, '')]), t?.cwd || '/home/aihub/projects');
    const me = ui.form({
      title: t ? t.name : 'Planlæg noget', submitText: t ? 'Gem' : 'Planlæg', fields: [
        t && group('', [
          row({ icon: 'play', title: 'Kør nu', arrow: false, run: async () => { const { chat_id: id } = await api(`/api/schedules/tasks/${t.id}/run`, {}); me.close(); window.__openChatFromSched(id); } }),
          t.last_chat_id && row({ icon: 'chat', title: 'Se seneste svar', run: () => { me.close(); window.__openChatFromSched(t.last_chat_id); } }),
        ].filter(Boolean), /^Fejl/.test(t.last_status || '') ? t.last_status : `${lastRun(t)}.`),
        name.box, prompt.box, time.box, who.box, cwd.box].filter(Boolean),
      submit: async () => {
        if (!name.value.trim() || !prompt.value.trim()) throw new Error('Skriv både et navn og det, agenten skal gøre.');
        const [hour, minute] = (time.value || '07:30').split(':').map(Number);
        await saveTask({ ...t, name: name.value.trim(), prompt: prompt.value.trim(), provider: who.value, model: t?.provider === who.value ? t.model : '', cwd: cwd.value, hour, minute });
      },
    });
    if (t) me.ok.after(ui.button('Slet', async () => {
      me.close();
      if (await ui.ask({ title: `Slet ${t.name}?`, text: 'Den bliver ikke kørt mere. De svar, du har fået, bliver liggende.', yes: 'Slet', danger: true, submit: () => api(`/api/schedules/tasks/${t.id}`, null, 'DELETE') })) await loadPlan();
    }, { cls: 'danger full' }));
  }
  ui.head('schedules', () => ({ actions: [ui.round('Planlæg noget', 'plus', () => editTask())] }));
  ui.onView('schedules', () => loadPlan().catch((e) => ui.toast(e.message, true)));
})();
