(() => {
  const $ = (id) => document.getElementById(id);
  const view = { machine: null, machines: [], containers: [] };

  async function api(path, opts = {}) {
    const res = await fetch(path, { credentials: 'same-origin', headers: { 'Content-Type': 'application/json' }, ...opts });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
    return data;
  }

  // Navne sættes altid som tekst og aldrig ind i onclick, så de ikke kan køre som kode.
  function el(tag, cls, text) {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined) n.textContent = text;
    return n;
  }

  function button(label, onClick) {
    const b = el('button', 'btn btn-ghost btn-sm', label);
    b.type = 'button';
    b.addEventListener('click', async () => {
      b.disabled = true;
      try { await onClick(); } catch (e) { $('mach-msg').textContent = e.message; } finally { b.disabled = false; }
    });
    return b;
  }

  function card(title, sub, actions) {
    const c = el('div', 'card');
    const top = el('div', 'card-top');
    const text = el('div');
    text.append(el('div', 'card-title', title), el('div', 'muted', sub));
    const row = el('div');
    row.style.cssText = 'display:flex;gap:8px;flex-wrap:wrap';
    row.append(...actions);
    top.append(text, row);
    c.append(top);
    return c;
  }

  async function openTerminal(container) {
    const data = await api(`/api/machines/${encodeURIComponent(view.machine)}/terminal`, {
      method: 'POST', body: JSON.stringify({ container: container || null }),
    });
    await window.__openTerminalSession(data.session.id);
  }

  function renderMachines() {
    const list = $('mach-list');
    list.replaceChildren();
    if (!view.machines.length) list.append(el('div', 'muted', 'Ingen maskiner endnu. Tilføj dem i machines.json i hubbens datamappe.'));
    for (const m of view.machines) {
      const days = m.uptime_hours >= 48 ? `${Math.round(m.uptime_hours / 24)} dage` : `${m.uptime_hours} timer`;
      const sub = m.online ? `Tændt i ${days} · Hukommelse ${m.mem} · Belastning ${m.load}` : `Kan ikke nås: ${m.error}`;
      const actions = [];
      if (m.docker) actions.push(button('Vis containere', () => selectMachine(m.id)));
      actions.push(button('Terminal', () => { view.machine = m.id; return openTerminal(); }));
      list.append(card(m.name, sub, actions));
    }
  }

  function renderContainers() {
    const q = $('mach-search').value.trim().toLowerCase();
    const list = $('mach-containers');
    list.replaceChildren();
    for (const c of view.containers.filter((x) => !q || `${x.name} ${x.image}`.toLowerCase().includes(q))) {
      const base = `/api/machines/${encodeURIComponent(view.machine)}/containers/${encodeURIComponent(c.name)}`;
      const running = c.state === 'running';
      const act = (action, verb) => button(verb, async () => {
        if (action !== 'start' && !confirm(`${verb} ${c.name}?`)) return;
        $('mach-msg').textContent = `${verb} ${c.name} ...`;
        await api(`${base}/action`, { method: 'POST', body: JSON.stringify({ action }) });
        await loadContainers();
      });
      const actions = [button('Log', async () => {
        const data = await api(`${base}/logs?tail=300`);
        $('mach-logs').textContent = data.logs || '(Tom log)';
        $('mach-logs').classList.remove('hidden');
        $('mach-logs').scrollIntoView({ block: 'nearest' });
        $('mach-logs').scrollTop = $('mach-logs').scrollHeight;
      })];
      if (running) actions.push(button('Terminal', () => openTerminal(c.name)));
      if (!c.self) actions.push(...(running ? [act('restart', 'Genstart'), act('stop', 'Stop')] : [act('start', 'Start')]));
      list.append(card(c.name, `${c.status} · ${c.image}`, actions));
    }
  }

  async function loadContainers() {
    const data = await api(`/api/machines/${encodeURIComponent(view.machine)}/containers`);
    view.containers = data.containers || [];
    const on = view.containers.filter((c) => c.state === 'running').length;
    const m = view.machines.find((x) => x.id === view.machine);
    $('mach-cont-title').textContent = `Containere på ${m ? m.name : view.machine}`;
    $('mach-msg').textContent = `${on} kører, ${view.containers.length - on} er stoppet`;
    renderContainers();
  }

  async function selectMachine(id) {
    view.machine = id;
    $('mach-logs').classList.add('hidden');
    await loadContainers();
  }

  async function load() {
    $('mach-msg').textContent = 'Henter ...';
    try {
      view.machines = (await api('/api/machines')).machines || [];
      renderMachines();
      const first = view.machines.find((m) => m.docker && m.online);
      if (first) await selectMachine(view.machine && view.machines.some((m) => m.id === view.machine && m.docker) ? view.machine : first.id);
      else $('mach-msg').textContent = '';
    } catch (e) {
      $('mach-msg').textContent = e.message;
    }
  }

  $('mach-refresh').addEventListener('click', load);
  $('mach-search').addEventListener('input', renderContainers);
  document.querySelectorAll('.nav-item[data-view="machines"]').forEach((b) => b.addEventListener('click', load));
})();
