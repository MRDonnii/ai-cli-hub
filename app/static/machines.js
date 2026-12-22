// Siden Maskiner: SSH-maskiner, testmaskiner, skærm og containere.
// Navne og tekst fra maskiner sættes altid som tekst og aldrig som HTML, så de ikke kan køre som kode.
(() => {
  const $ = (id) => document.getElementById(id);
  const S = { machines: null, local: {}, vms: Object.create(null), vmErrors: Object.create(null), cont: null, containers: [], screen: null, fetched: 0 };
  const page = $('view-machines');
  const enc = encodeURIComponent;
  const vmUrl = (v) => `/api/machines/${enc(v.mid)}/vms/${enc(v.name)}`;
  const machine = (id) => (S.machines || []).find((m) => m.id === id);

  async function api(path, body, method) {
    let res;
    try {
      res = await fetch(path, {
        credentials: 'same-origin', method: method || (body ? 'POST' : 'GET'),
        headers: { 'Content-Type': 'application/json' }, body: body ? JSON.stringify(body) : undefined,
      });
    } catch { throw new Error('Ingen forbindelse til hubben.'); }
    const data = await res.json().catch(() => ({}));
    if (res.ok) return data;
    if (res.status === 401) window.__showLogin?.();
    const d = data.detail;
    const text = typeof d === 'string' ? d : d?.message;
    const err = new Error(text || (res.status === 401 ? 'Du er logget ud. Log ind igen.' : res.status === 422 ? 'Et af felterne er ikke udfyldt rigtigt.' : `Det gik ikke (fejl ${res.status}).`));
    if (d && !Array.isArray(d) && typeof d === 'object') Object.assign(err, { code: d.code, command: d.command });
    throw err;
  }

  // --- Byggesten ---

  function el(tag, cls, ...kids) {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    n.append(...kids.filter((k) => k !== null && k !== undefined));
    return n;
  }

  // key gør, at fokus kan findes igen, når et kort bliver tegnet om.
  function button(label, onClick, { cls = 'btn-ghost', key, name } = {}) {
    const b = el('button', `btn btn-sm ${cls}`, label);
    b.type = 'button';
    if (key) b.dataset.key = key;
    if (name) b.setAttribute('aria-label', `${label}: ${name}`);
    b.addEventListener('click', async () => {
      if (b.getAttribute('aria-disabled') === 'true') return;
      b.setAttribute('aria-disabled', 'true'); // ikke disabled, for så mister knappen fokus
      try { await onClick(b); } catch (e) { toast(e.message, true); } finally { b.removeAttribute('aria-disabled'); }
    });
    return b;
  }

  const focusKey = (key) => { if (key) [...page.querySelectorAll('[data-key]')].find((n) => n.dataset.key === key)?.focus(); };

  let toastTimer;
  function toast(text, bad) {
    let t = $('mach-toast');
    if (!t) { t = el('div', 'mach-toast'); t.id = 'mach-toast'; t.setAttribute('role', 'alert'); }
    // Skal ligge i den øverste dialog, ellers er den skjult bag den.
    ([...document.querySelectorAll('dialog[open]')].pop() || document.body).append(t);
    t.textContent = text;
    t.className = `mach-toast${bad ? ' mach-bad' : ''}`;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => t.remove(), bad ? 9000 : 4000);
  }

  async function copy(text, field) {
    try { await navigator.clipboard.writeText(text); } catch {
      // Uden https findes udklipsholderen ikke, så feltet markeres og kopieres på den gamle måde.
      field.focus();
      field.select();
      if (!document.execCommand('copy')) return false;
    }
    return true;
  }

  function copyRow(label, value, multi) {
    const f = el(multi ? 'textarea' : 'input', `input${multi ? ' mach-code' : ''}`);
    f.readOnly = true;
    f.value = value;
    if (multi) f.rows = 4;
    f.setAttribute('aria-label', label);
    const b = button('Kopiér', async () => {
      b.textContent = await copy(value, f) ? 'Kopieret' : 'Markeret';
      b.focus();
      setTimeout(() => { b.textContent = 'Kopiér'; }, 2000);
    }, { name: label });
    return el('div', multi ? 'mach-copy mach-copy-multi' : 'mach-copy', f, b);
  }

  function field(label, { tag = 'input', ...attrs } = {}, hint) {
    const f = el(tag, 'input');
    if (tag === 'input') f.type = 'text';
    Object.assign(f, { autocomplete: 'off', spellcheck: false, ...attrs });
    f.setAttribute('autocapitalize', 'none');
    f.box = el('label', '', el('span', '', label), f, hint ? el('span', 'mach-hint', hint) : null);
    return f;
  }

  function select(label, options, value) {
    const s = el('select', 'input');
    for (const [v, text] of options) s.add(new Option(text, v));
    if (value !== undefined) s.value = value;
    s.box = el('label', '', el('span', '', label), s);
    return s;
  }

  function check(label, checked = false) {
    const c = el('input');
    c.type = 'checkbox';
    c.checked = checked;
    c.box = el('label', 'mach-check', c, el('span', '', label));
    return c;
  }

  const fold = (title, ...kids) => el('details', 'mach-fold', el('summary', '', title), el('div', 'mach-fold-body', ...kids));
  const note = (text, cls = '') => el('p', `mach-note ${cls}`, text);

  // En dialog med overskrift, indhold, en linje til besked og knapper. submit kaster en fejl eller returnerer 'bliv'.
  let dialogs = 0;
  function dialog(title, { submit, submitText = 'OK', danger, wide, cancelText = 'Annullér' } = {}) {
    const back = document.activeElement?.dataset?.key;
    const d = el('dialog', 'modal mach-dlg');
    const h = el('h2', '', title);
    h.id = `mach-dlg-${++dialogs}`;
    d.setAttribute('aria-labelledby', h.id);
    const x = el('button', 'icon-btn', '✕');
    x.type = 'button';
    x.setAttribute('aria-label', 'Luk');
    x.addEventListener('click', () => d.close());
    const body = el('div', 'form-stack');
    const msg = el('div', 'mach-msg');
    msg.setAttribute('role', 'status');
    const cancel = el('button', 'btn btn-ghost', submit ? cancelText : 'Luk');
    cancel.type = 'button';
    cancel.addEventListener('click', () => d.close());
    const ok = el('button', `btn ${danger ? 'mach-danger' : 'btn-primary'}`, submitText);
    ok.type = 'submit';
    const foot = el('div', 'mach-foot', cancel, submit ? ok : null);
    const form = el('form', 'modal-card', el('div', 'mach-dlg-head', h, x), body, msg, foot);
    form.noValidate = true;
    if (wide) form.classList.add('modal-wide');
    d.append(form);
    const ui = {
      d, body, foot, ok, cancel, title: h,
      say(text, kind) {
        msg.className = `mach-msg${kind ? ` mach-${kind}` : ''}`;
        msg.replaceChildren(...(text ? [kind === 'work' ? el('span', 'mach-spin') : '', el('span', '', text)] : []));
        if (text) msg.scrollIntoView({ block: 'nearest' });
      },
      busy(on) { ok.disabled = on; form.setAttribute('aria-busy', String(on)); },
      done(text) { body.replaceChildren(...(Array.isArray(text) ? text : [note(text)])); ui.say(''); ok.remove(); cancel.textContent = 'Færdig'; cancel.focus(); },
    };
    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      if (!submit || ok.disabled) return;
      ui.busy(true);
      ui.say('');
      try { if (await submit(ui) !== 'bliv') d.close(); } catch (err) {
        ui.say(err.message, 'bad');
        if (!d.open) toast(err.message, true);
      } finally { ui.busy(false); }
    });
    d.addEventListener('close', () => {
      d.remove();
      if (document.activeElement === document.body) focusKey(back);
    });
    document.body.append(d);
    d.showModal();
    return ui;
  }

  const ask = (title, text, submitText, submit, danger) => {
    const ui = dialog(title, { submitText, submit, danger });
    ui.body.append(note(text));
    ui.cancel.focus();
    return ui;
  };

  // Lille menu ved en knap. Den ligger yderst på siden, så et kort ikke skærer den over.
  let closeMenu = () => {};
  function openMenu(trigger, items) {
    closeMenu();
    const box = el('div', 'sh-menu mach-menu');
    box.setAttribute('role', 'menu');
    const key = trigger.dataset.key;
    const r = trigger.getBoundingClientRect();
    const close = (focus) => {
      box.remove();
      trigger.setAttribute('aria-expanded', 'false');
      document.removeEventListener('pointerdown', outside, true);
      window.removeEventListener('resize', shut);
      page.removeEventListener('scroll', moved);
      closeMenu = () => {};
      if (focus) { if (trigger.isConnected) trigger.focus(); else focusKey(key); }
    };
    const shut = () => close(false);
    const moved = () => { if (Math.abs(trigger.getBoundingClientRect().top - r.top) > 24) shut(); };
    const outside = (e) => { if (!box.contains(e.target) && !trigger.contains(e.target)) close(false); };
    for (const [label, onClick, opts = {}] of items) {
      const b = el('button', `mach-menu-item${opts.danger ? ' mach-bad' : ''}`, label);
      b.type = 'button';
      b.setAttribute('role', 'menuitem');
      b.disabled = !!opts.off;
      b.addEventListener('click', async () => { close(true); try { await onClick(); } catch (e) { toast(e.message, true); } });
      box.append(b);
    }
    box.addEventListener('keydown', (e) => {
      const all = [...box.querySelectorAll('button:not(:disabled)')];
      const i = all.indexOf(document.activeElement);
      const to = { ArrowDown: i + 1, ArrowUp: i - 1, Home: 0, End: all.length - 1 }[e.key];
      if (to !== undefined) { e.preventDefault(); all[(to + all.length) % all.length].focus(); }
      if (e.key === 'Escape') { e.stopPropagation(); close(true); }
      if (e.key === 'Tab') close(true);
    });
    document.body.append(box);
    const h = box.offsetHeight;
    box.style.left = `${Math.max(8, Math.min(r.right, innerWidth - 8) - box.offsetWidth)}px`;
    box.style.top = `${Math.max(8, r.bottom + 4 + h > innerHeight - 8 ? r.top - 4 - h : r.bottom + 4)}px`;
    trigger.setAttribute('aria-expanded', 'true');
    document.addEventListener('pointerdown', outside, true);
    window.addEventListener('resize', shut);
    page.addEventListener('scroll', moved);
    closeMenu = shut;
    box.querySelector('button:not(:disabled)')?.focus();
  }

  function moreButton(name, key, items) {
    const b = el('button', 'btn btn-ghost btn-sm mach-more', '⋯');
    b.type = 'button';
    b.dataset.key = key;
    b.setAttribute('aria-label', `Mere: ${name}`);
    b.setAttribute('aria-haspopup', 'menu');
    b.setAttribute('aria-expanded', 'false');
    b.addEventListener('click', () => (b.getAttribute('aria-expanded') === 'true' ? closeMenu() : openMenu(b, items())));
    return b;
  }

  // Tegner kun de kort om, der har ændret sig, så fokus og fremgang ikke hopper ved hver opdatering.
  function sync(box, items, { id, sig, build, patch }) {
    const old = new Map([...box.children].map((n) => [n._id, n]));
    items.forEach((item, i) => {
      const k = id(item);
      const s = sig(item);
      let n = old.get(k);
      let key;
      if (!n || n._sig !== s) {
        if (n?.contains(document.activeElement)) key = document.activeElement.dataset.key || n._key;
        const fresh = build(item);
        fresh.tabIndex = -1;
        fresh._id = k;
        fresh._sig = s;
        if (n) n.replaceWith(fresh);
        n = fresh;
      }
      old.delete(k);
      patch?.(n, item);
      if (box.children[i] !== n) box.insertBefore(n, box.children[i] || null);
      if (key) {
        focusKey(key);
        // Er knappen væk lige nu, venter fokus på kortet, til den er der igen.
        if (!n.contains(document.activeElement)) { n._key = key; n.focus({ preventScroll: true }); }
      }
    });
    old.forEach((n) => n.remove());
  }

  const status = (kind, text) => el('div', `mach-state mach-${kind}`, el('span', 'mach-dot'), el('span', 'mach-state-text', text));

  function progressBar(value) {
    const bar = el('div', 'mach-bar', el('i'));
    bar.setAttribute('role', 'progressbar');
    bar.setAttribute('aria-label', 'Fremgang');
    setBar(bar, value);
    return bar;
  }
  function setBar(bar, value) {
    const known = typeof value === 'number';
    bar.classList.toggle('mach-bar-wait', !known);
    bar.firstChild.style.width = known ? `${Math.max(0, Math.min(100, value))}%` : '';
    if (known) { bar.setAttribute('aria-valuenow', Math.round(value)); } else bar.removeAttribute('aria-valuenow');
  }

  // --- Maskiner ---

  const OS = { linux: 'Linux', macos: 'Mac', windows: 'Windows', unraid: 'Unraid med nøgle' };

  function uptime(hours) {
    if (typeof hours !== 'number') return 'Tændt';
    if (hours >= 48) return `Tændt i ${Math.round(hours / 24)} dage`;
    return hours < 1 ? 'Lige tændt' : `Tændt i ${Math.round(hours)} ${Math.round(hours) === 1 ? 'time' : 'timer'}`;
  }

  function machineCard(m) {
    const facts = [m.kind === 'local' ? 'Serveren, hubben kører på' : m.kind === 'unraid' ? m.url : `${m.ssh}${m.port && m.port !== 22 ? `:${m.port}` : ''}`, OS[m.os], m.online && m.mem ? `Hukommelse ${m.mem.replaceAll('.', ',')}` : null].filter(Boolean);
    const actions = [];
    if (!m.online && m.error_code === 'host_changed') actions.push(button('Godkend maskinen igen', () => trust(m), { key: `trust ${m.id}`, name: m.name }));
    else if (!m.online && m.error_code === 'auth') actions.push(button('Giv adgang igen', () => addMachine(m), { key: `access ${m.id}`, name: m.name }));
    else if (m.online && m.kind !== 'unraid') actions.push(button('Terminal', () => openTerminal(`/api/machines/${enc(m.id)}/terminal`, { container: null }), { key: `term ${m.id}`, name: m.name }));
    if (m.containers && m.online) actions.push(button('Containere', () => showContainers(m.id), { key: `cont ${m.id}`, name: m.name }));
    actions.push(moreButton(m.name, `more ${m.id}`, () => [['Omdøb', () => rename(m)], ...(m.kind === 'unraid' ? [['Skift nøgle', () => addMachine(m)]] : []), ['Fjern', () => remove(m), { danger: true }]]));
    return el('div', 'card mach-card',
      el('div', 'mach-card-head', el('div', 'card-title', m.name), m.online ? status('ok', uptime(m.uptime_hours)) : status('off', 'Kan ikke nås')),
      el('div', 'mach-facts', facts.join(' · ')),
      m.note ? el('div', 'mach-facts', m.note) : null,
      !m.online && m.error ? el('div', 'mach-error', m.error) : null,
      el('div', 'mach-actions', ...actions));
  }

  async function openTerminal(url, body = {}) {
    const data = await api(url, body);
    await window.__openTerminalSession(data.session.id);
  }

  const trust = (m) => ask(`Godkend ${m.name} igen?`,
    'Maskinen giver sig til kende på en ny måde. Det sker, når den er blevet installeret forfra. Har du ikke selv gjort det, kan det være en anden maskine, der svarer på adressen.',
    'Godkend', async () => { await api(`/api/machines/${enc(m.id)}/trust`, {}); S.fetched = 0; loop(); });

  function rename(m) {
    const name = field('Navn', { value: m.name, maxLength: 60 });
    const text = field('Note', { value: m.note || '', maxLength: 200 }, 'Kan ses af dine agenter, f.eks. hvad maskinen bruges til.');
    const ui = dialog('Omdøb maskine', { submitText: 'Gem', submit: async () => {
      if (!name.value.trim()) { name.focus(); throw new Error('Skriv et navn.'); }
      await api(`/api/machines/${enc(m.id)}`, { name: name.value.trim(), note: text.value.trim() }, 'PATCH');
      S.fetched = 0;
      loop();
    } });
    ui.body.append(name.box, text.box);
    name.select();
  }

  function remove(m) {
    const revoke = check('Fjern også hubbens adgang på maskinen');
    const ui = ask(`Fjern ${m.name}?`, 'Dine agenter kan ikke bruge den herfra længere. Der bliver ikke slettet noget på selve maskinen.', 'Fjern', async () => {
      await api(`/api/machines/${enc(m.id)}?revoke=${revoke.checked}`, null, 'DELETE');
      if (S.cont === m.id) hideContainers();
      delete S.vms[m.id];
      S.fetched = 0;
      loop();
    }, true);
    if (m.kind === 'ssh') ui.body.append(revoke.box);
    if (m.kind === 'unraid') ui.body.append(note('Nøglen slettes i hubben. Du kan også slette den i Unraid under API Keys.', 'muted'));
  }

  async function added(ui, m) {
    S.fetched = 0;
    loop();
    if (!ui.d.open) return toast(`${m.name} er klar`);
    ui.title.textContent = `${m.name} er klar`;
    ui.done([
      note('Alle dine agenter kan nu bruge den.'),
      m.kind === 'unraid' ? note('Du kan se og styre dens containere her på siden.', 'muted') : null,
      m.docker ? note('Den har Docker, så du kan også lave testmaskiner på den.', 'muted') : null,
    ].filter(Boolean));
  }

  // old er en maskine, hubben har mistet adgangen til. Den bliver opdateret, ikke lagt ind to gange.
  function addMachine(old) {
    const kind = select('Forbind med', [['ssh', 'SSH: bruger og kode'], ['unraid', 'Unraid: adresse og nøgle']], old?.kind === 'unraid' ? 'unraid' : 'ssh');
    const isUnraid = () => kind.value === 'unraid';
    const [, u, h] = old?.ssh?.match(/^(.*)@([^@]*)$/) || [];
    const name = field('Navn', { value: old?.name || '', placeholder: 'F.eks. Kiosk', maxLength: 60 });
    const host = field('IP eller adresse', { value: h || '', placeholder: 'F.eks. 192.168.1.50', inputMode: 'url' });
    const user = field('Bruger', { value: u || '', placeholder: 'F.eks. root' });
    const pass = field('Kode', { type: 'password', autocomplete: 'new-password' }, 'Bruges én gang til at give hubben sin egen adgang. Koden gemmes ikke.');
    const port = field('Port', { value: String(old?.port || 22), inputMode: 'numeric' });
    const text = field('Note', { value: old?.note || '', maxLength: 200 }, 'Kan ses af dine agenter, f.eks. hvad maskinen bruges til.');
    const url = field('Adresse', { value: old?.url || '', placeholder: 'F.eks. 192.168.1.50 eller https://unraid.eksempel.dk', inputMode: 'url' });
    const key = field('API-nøgle', { type: 'password', autocomplete: 'new-password' }, 'Laves i Unraid under Settings → Management Access → API Keys. Den gemmes i hubben og vises ikke igen.');
    const extra = el('div', 'mach-extra');
    let store = '';
    let trusted = ''; // den adresse, der er spurgt om, så et ja ikke kan gælde en anden maskine
    const target = () => [user, host, port].map((f) => f.value.trim()).join(' ');

    const submitUnraid = async (ui) => {
      const missing = [[url, 'Skriv adressen på din Unraid.'], [key, 'Skriv API-nøglen.']].find(([f]) => !f.value.trim());
      if (missing) { missing[0].focus(); throw new Error(missing[1]); }
      ui.say('Prøver nøglen.', 'work');
      const { machine: m } = await api('/api/machines', { kind: 'unraid', name: name.value.trim(), url: url.value.trim(), api_key: key.value.trim(), note: text.value.trim() });
      await added(ui, m);
      return 'bliv';
    };

    const submit = async (ui) => {
      if (isUnraid()) return submitUnraid(ui);
      const missing = [[host, 'Skriv maskinens adresse.'], [user, 'Skriv brugeren på maskinen.']].find(([f]) => !f.value.trim());
      if (missing) { missing[0].focus(); throw new Error(missing[1]); }
      if (!/^\d{1,5}$/.test(port.value.trim()) || +port.value < 1 || +port.value > 65535) { folded.open = true; port.focus(); throw new Error('Porten skal være et tal mellem 1 og 65535.'); }
      extra.replaceChildren();
      const asked = target();
      ui.say('Forbinder og sætter adgangen op. Det kan tage lidt tid.', 'work');
      try {
        const { machine: m } = await api('/api/machines', {
          kind: 'ssh', name: name.value.trim(), host: host.value.trim(), user: user.value.trim(), port: +port.value,
          password: pass.value, store_password: store === asked, trust: trusted === asked, note: text.value.trim(),
        });
        await added(ui, m);
      } catch (e) {
        if (!ui.d.open || !e.code) throw e;
        reset();
        ui.say(e.message, 'bad');
        if (e.code === 'password_wrong') { pass.focus(); pass.select(); }
        if (e.code === 'key_needed') {
          ui.say('');
          const command = e.command || (await api('/api/machines/key')).command;
          extra.replaceChildren(note(e.message), copyRow('Linjen til maskinen', command, true));
          ui.ok.textContent = 'Prøv igen';
          extra.scrollIntoView({ block: 'nearest' });
        }
        if (e.code === 'host_changed') {
          trusted = asked;
          ui.ok.textContent = 'Godkend og tilføj';
        }
        if (e.code === 'password_only') {
          ui.say('');
          extra.replaceChildren(note('Maskinen tager kun imod kode. Må hubben gemme koden, så dine agenter kan logge ind?'), note('Den gemmes på hubben og vises ikke for agenterne.', 'muted'));
          store = asked;
          once.classList.add('hidden');
          ui.ok.textContent = 'Gem koden og tilføj';
          extra.scrollIntoView({ block: 'nearest' });
        }
      }
      return 'bliv';
    };
    const label = old ? 'Giv adgang' : 'Tilføj';
    const ui = dialog(old ? `Giv adgang til ${old.name}` : 'Tilføj maskine', { submitText: label, submit });
    // Ændres felterne, skal der spørges igen, før en kode må gemmes eller en ny maskine godkendes.
    const once = pass.box.querySelector('.mach-hint');
    const reset = () => { once.classList.remove('hidden'); store = ''; trusted = ''; ui.ok.textContent = label; extra.replaceChildren(); };
    const folded = fold('Flere valg', port.box, text.box);
    const show = () => {
      for (const f of [host, user, pass, port]) f.box.classList.toggle('hidden', isUnraid());
      for (const f of [url, key]) f.box.classList.toggle('hidden', !isUnraid());
    };
    kind.addEventListener('change', () => { reset(); ui.say(''); show(); });
    if (old) { kind.box.classList.add('hidden'); url.readOnly = !!old.url; }
    ui.body.append(kind.box, name.box, host.box, user.box, pass.box, url.box, key.box, folded, extra);
    show();
    ui.body.addEventListener('input', () => { if (store || trusted) reset(); });
    (old ? (isUnraid() ? key : pass) : name).focus();
  }

  const useLocal = () => ask('Brug denne server?', 'Dine agenter kan så styre Docker og køre kommandoer på den server, hubben kører på. Du kan også lave testmaskiner på den.', 'Brug den', async (ui) => {
    ui.say('Sætter adgangen op.', 'work');
    const { machine: m } = await api('/api/machines', { kind: 'local', name: '' });
    await added(ui, m);
    return 'bliv';
  });

  const localHelp = () => fold('Vil du bruge serveren, hubben kører på?',
    note('Den er ikke givet med til hubben endnu.'),
    note('Med Docker Compose: skriv denne linje i filen .env, og start hubben igen.'),
    copyRow('Linjen til .env', 'AI_HUB_DOCKER_SOCK=/var/run/docker.sock'),
    note('På Unraid: tilføj en sti på containeren, hvor begge felter er denne.'),
    copyRow('Stien på Unraid', '/var/run/docker.sock'));

  function choice(title, text, label, onClick) {
    return el('div', 'card mach-choice', el('div', 'card-title', title), el('div', 'muted', text), button(label, onClick, { cls: 'btn-primary', key: `choice ${label}` }));
  }

  function renderMachines() {
    const empty = !S.machines.length;
    $('mach-empty').classList.toggle('hidden', !empty);
    $('mach-own-panel').classList.toggle('hidden', empty);
    $('mach-vm-panel').classList.toggle('hidden', empty);
    const box = $('mach-empty');
    const sig = empty ? `tom ${!!S.local.available}` : '';
    if (box.dataset.sig !== sig) {
      box.dataset.sig = sig;
      box.replaceChildren(...(empty ? [
        el('h2', '', 'Giv dine agenter adgang til dine maskiner'),
        note('Når en maskine er tilføjet, kan alle dine agenter arbejde på den. Har den Docker, kan du også lave testmaskiner med Windows og Linux.', 'muted'),
        el('div', 'mach-grid',
          choice('En maskine på dit netværk', 'For eksempel en kioskskærm, en server eller en pc. Du skal bruge adresse, bruger og kode. En Unraid-server kan også tilføjes med en nøgle.', 'Tilføj maskine', () => addMachine()),
          S.local.available ? choice('Serveren her', 'Den server, hubben kører på. Kræver ingen kode.', 'Brug denne server', useLocal) : null),
        S.local.available ? null : localHelp(),
      ].filter(Boolean) : []));
    }
    $('mach-local').classList.toggle('hidden', !S.local.available || !!S.local.added || !hosts().length); // uden Docker står knappen under Testmaskiner
    sync($('mach-list'), S.machines, { id: (m) => m.id, sig: JSON.stringify, build: machineCard });
  }

  // --- Testmaskiner ---

  const BUSY = { create: 'Opretter', start: 'Starter', stop: 'Slukker', restart: 'Genstarter', save: 'Gemmer som ren', reset: 'Går tilbage til ren', delete: 'Sletter' };
  const hosts = () => S.machines.filter((m) => m.docker);
  const allVms = () => hosts().flatMap((m) => (S.vms[m.id] || []).map((v) => ({ ...v, mid: m.id })));

  function vmState(v) {
    if (v.busy) return ['work', BUSY[v.busy] || (typeof v.busy === 'string' ? v.busy : 'Arbejder')];
    if (v.state === 'creating') return v.error ? ['err', 'Blev ikke oprettet'] : ['work', v.step || 'Opretter'];
    if (v.state === 'running') return v.ready ? ['ok', 'Klar'] : ['work', v.step || 'Starter'];
    if (v.state === 'restarting') return ['work', 'Genstarter'];
    return v.error ? ['err', 'Gik i stå'] : ['off', v.step || 'Slukket'];
  }

  function vmCard(v) {
    const [kind] = vmState(v);
    const title = v.title || v.name;
    const o = (k) => ({ key: `${k} ${v.mid}/${v.name}`, name: title });
    const on = v.state === 'running';
    const actions = [];
    if (v.state === 'creating' ? !v.error : on) actions.push(button('Skærm', () => openScreen(v), o('screen')));
    if (v.state === 'creating' && v.error && !v.busy) actions.push(button('Prøv igen', () => act(v, 'start'), o('power')));
    if (on && v.ready) actions.push(button('Terminal', () => openTerminal(`${vmUrl(v)}/terminal`), o('vterm')));
    if (v.state !== 'creating' && !v.busy) actions.push(on ? button('Sluk', () => act(v, 'stop'), o('power')) : button('Start', () => act(v, 'start'), o('power')));
    if (!v.busy) {
      const made = v.state !== 'creating';
      actions.push(moreButton(title, `vmore ${v.mid}/${v.name}`, () => [
        ...(made ? [
          ['Genstart', () => act(v, 'restart'), { off: !on }],
          ['Gem som ren', () => ask(`Gem ${title} som ren?`, `Maskinen, som den er nu, bliver den tilstand, du kan gå tilbage til.${v.saved ? ' Den, du gemte sidst, bliver overskrevet.' : ''} Maskinen er slukket, mens der gemmes.`, 'Gem', () => act(v, 'save')), { off: on && !v.ready }],
          ['Tilbage til ren', () => ask(`Gå tilbage til den rene ${title}?`, 'Alt, der er lavet på maskinen, siden den blev gemt som ren, forsvinder.', 'Gå tilbage', () => act(v, 'reset'), true), { off: !v.saved }],
          ['Vis login', () => showLogin(v, title)],
        ] : []),
        ['Slet', () => ask(`Slet ${title}?`, 'Maskinen og hele dens disk bliver slettet. Det kan ikke fortrydes.', 'Slet', () => act(v, 'delete'), true), { danger: true }],
      ]));
    }
    const facts = [v.system_name !== title && v.system_name, v.ram && `${v.ram} GB hukommelse`, v.disk && `${v.disk} GB disk`, hosts().length > 1 && machine(v.mid)?.name].filter(Boolean);
    return el('div', 'card mach-card',
      el('div', 'mach-card-head', el('div', 'card-title', title), status(kind, '')),
      el('div', 'mach-facts', facts.join(' · ')),
      kind === 'work' ? progressBar(null) : null,
      v.error ? el('div', 'mach-error', v.error) : null,
      el('div', 'mach-actions', ...actions));
  }

  function patchVm(card, v) {
    const [kind, text] = vmState(v);
    const known = kind === 'work' && !v.busy && typeof v.progress === 'number';
    const t = card.querySelector('.mach-state-text');
    const full = known ? `${text}, ${Math.round(v.progress)} %` : text;
    if (t.textContent !== full) t.textContent = full;
    const bar = card.querySelector('.mach-bar');
    if (bar) setBar(bar, known ? v.progress : null);
  }

  function renderVms() {
    if (!S.machines.length) return;
    const vms = allVms();
    const able = hosts();
    const reachable = able.some((m) => m.online);
    $('mach-vm-new').classList.toggle('hidden', !reachable);
    sync($('mach-vms'), vms, {
      id: (v) => `${v.mid}/${v.name}`,
      sig: (v) => JSON.stringify([{ ...v, step: '', progress: 0 }, vmState(v)[0], hosts().length, machine(v.mid)?.name]),
      build: vmCard, patch: patchVm,
    });
    const hint = $('mach-vm-hint');
    const errors = able.filter((m) => m.online && S.vmErrors[m.id]).map((m) => `${m.name}: ${S.vmErrors[m.id]}`);
    const waiting = able.some((m) => m.online && !S.vms[m.id] && !S.vmErrors[m.id]);
    const sig = JSON.stringify([!able.length, reachable, !vms.length, errors, waiting, S.local]);
    if (hint.dataset.sig === sig) return;
    hint.dataset.sig = sig;
    hint.replaceChildren(...errors.map((e) => el('div', 'mach-error', e)));
    if (!able.length) {
      hint.append(note('Her kan du lave maskiner med Windows og Linux til at prøve ting af på. Det kræver en server med Docker.', 'muted'));
      if (!S.local.added) hint.append(S.local.available ? button('Brug denne server', useLocal, { key: 'hint local' }) : localHelp());
    } else if (!reachable) hint.append(note('Serveren til testmaskinerne kan ikke nås lige nu.', 'muted'));
    else if (waiting) hint.append(note('Henter testmaskiner …', 'muted'));
    else if (!vms.length && !errors.length) hint.append(note('Ingen endnu. Lav en maskine med Windows eller Linux, hvor du og dine agenter kan prøve ting af.', 'muted'));
  }

  async function act(v, action) {
    await api(`${vmUrl(v)}/action`, { action });
    const live = (S.vms[v.mid] || []).find((x) => x.name === v.name);
    if (live) { live.busy = action; live.error = ''; renderVms(); }
    setTimeout(loop, 1200);
  }

  async function showLogin(v, title) {
    const login = await api(`${vmUrl(v)}/login`);
    const ui = dialog(`Login til ${title}`);
    ui.body.append(el('div', 'mach-label', 'Bruger'), copyRow('Bruger', login.user), el('div', 'mach-label', 'Kode'), copyRow('Kode', login.password));
  }

  function newVm() {
    const able = hosts().filter((m) => m.online);
    let info = null;
    let run = 0;
    let edited = false;
    const where = select('Server', able.map((m) => [m.id, m.name]));
    const state = el('div', 'mach-extra');
    const free = el('div');
    const systems = el('div', 'mach-systems');
    systems.setAttribute('role', 'radiogroup');
    systems.setAttribute('aria-label', 'System');
    const lang = select('Sprog', []);
    const name = field('Navn', { maxLength: 50 });
    const number = (label) => field(label, { type: 'number', inputMode: 'numeric', min: 1 });
    const ram = number('Hukommelse (GB)');
    const disk = number('Disk (GB)');
    const cpu = number('Kerner');
    const place = select('Placering', []);
    const desktop = check('Med skrivebord. Det tager længere tid at sætte op.');
    const iso = field('Egen Windows-fil (ISO)', { placeholder: '/mnt/isos/windows.iso' }, 'Stien til filen på serveren. Lad feltet stå tomt for at hente Windows fra Microsoft.');
    const chosen = () => info?.systems.find((s) => s.id === systems.querySelector('input:checked')?.value);

    const ui = dialog('Ny testmaskine', { submitText: 'Opret', submit: async () => {
      const s = chosen();
      if (!s) throw new Error('Vælg et system.');
      for (const [f, label] of [[ram, 'hukommelse'], [disk, 'disk'], [cpu, 'kerner']]) {
        if (!Number.isInteger(+f.value) || +f.value < 1) { folded.open = true; f.focus(); throw new Error(`Skriv et helt tal for ${label}.`); }
      }
      const made = await api(`/api/machines/${enc(where.value)}/vms`, {
        system: s.id, language: lang.value, title: name.value.trim() || s.name, ram: +ram.value, disk: +disk.value, cpu: +cpu.value,
        storage: place.value, desktop: s.family === 'linux' && desktop.checked, iso: s.family === 'windows' ? iso.value.trim() : '',
      });
      (S.vms[where.value] ||= []).push({ name: made.name, title: name.value.trim() || s.name, system_name: s.name, family: s.family, state: 'creating', step: 'Gør klar', progress: null, ram: +ram.value, disk: +disk.value });
      renderVms();
      setTimeout(loop, 1200);
    } });
    const pick = () => {
      const s = chosen();
      if (!s) return;
      if (!edited) name.value = s.name;
      ram.value = Math.max(2, Math.min(s.ram, Math.floor(info.ram_free - 2)));
      disk.value = s.disk;
      cpu.value = Math.max(1, Math.min(s.cpu, info.cpu));
      desktop.box.classList.toggle('hidden', s.family !== 'linux');
      iso.box.classList.toggle('hidden', s.family !== 'windows');
    };
    const load = async () => {
      const mine = ++run;
      info = null;
      rest.classList.add('hidden');
      ui.ok.disabled = true;
      ui.say('');
      state.replaceChildren(el('div', 'mach-msg mach-work', el('span', 'mach-spin'), 'Ser, hvad serveren kan …'));
      let got;
      try { got = await api(`/api/machines/${enc(where.value)}/host`); } catch (e) {
        if (mine === run) state.replaceChildren(el('div', 'mach-error', e.message));
        return;
      }
      if (mine !== run) return;
      if (!got.kvm) {
        state.replaceChildren(el('div', 'mach-error', 'Serveren kan ikke køre testmaskiner endnu.'),
          note('Genstart den, gå ind i BIOS, og slå virtualisering til. Det hedder Intel VT-x eller AMD SVM. Er serveren selv en virtuel maskine, skal det slås til dér, hvor den kører.'));
        return;
      }
      if (!got.disks.length) { state.replaceChildren(el('div', 'mach-error', 'Der er ikke fundet et drev med plads til testmaskiner på serveren.')); return; }
      info = got;
      systems.replaceChildren(...got.systems.map((s, i) => {
        const r = el('input');
        Object.assign(r, { type: 'radio', name: 'mach-system', value: s.id, checked: i === 0 });
        r.addEventListener('change', pick);
        return el('label', 'mach-system', r, el('span', '', s.name));
      }));
      lang.replaceChildren(...got.languages.map((l) => new Option(l.name, l.id)));
      place.replaceChildren(...got.disks.map((x) => new Option(`${x.path} (${x.free_gb} GB ledig)`, x.suggest)));
      state.replaceChildren();
      free.replaceChildren(note(`Ledigt på serveren: ${Math.floor(got.ram_free)} GB hukommelse, ${got.disks[0].free_gb} GB disk og ${got.cpu} kerner.`, 'muted'));
      rest.classList.remove('hidden');
      ui.ok.disabled = false;
      pick();
      systems.querySelector('input:checked')?.focus();
    };
    const folded = fold('Flere valg', el('div', 'mach-three', ram.box, disk.box, cpu.box), place.box, desktop.box, iso.box);
    const rest = el('div', 'form-stack', systems, el('div', 'mach-two', name.box, lang.box), free, folded, note('Windows tager længst, fordi hele systemet først skal hentes. Du kan følge med på kortet.', 'muted'));
    if (able.length > 1) ui.body.append(where.box);
    ui.body.append(rest, state);
    where.addEventListener('change', load);
    name.addEventListener('input', () => { edited = !!name.value.trim(); });
    load();
  }

  // --- Skærm ---

  function openScreen(v) {
    const back = document.activeElement?.dataset?.key;
    const title = v.title || v.name;
    const d = el('dialog', 'mach-screen');
    d.setAttribute('aria-label', `Skærm: ${title}`);
    const stage = el('div', 'mach-stage');
    const text = el('div', 'mach-wait-text');
    text.setAttribute('role', 'status');
    const bar = progressBar(null);
    const start = button('Start', () => act({ ...v }, 'start'), { cls: 'btn-primary' });
    const wait = el('div', 'mach-wait', text, bar, start);
    let rfb = null;
    let connected = false;
    let trying = false;
    let retry;

    const current = () => (S.vms[v.mid] || []).find((x) => x.name === v.name);
    function update(rest) {
      const live = current();
      wait.classList.toggle('hidden', connected);
      if (!connected) tools.forEach((b) => b.setAttribute('aria-disabled', 'true'));
      else tools.forEach((b) => b.removeAttribute('aria-disabled'));
      if (connected) return;
      const [kind, label] = live ? vmState(live) : ['err', 'Maskinen findes ikke længere'];
      const known = kind === 'work' && !live.busy && typeof live.progress === 'number';
      const say = S.vmErrors[v.mid] || live?.error || (kind === 'ok' ? 'Forbinder til skærmen' : known ? `${label}, ${Math.round(live.progress)} %` : label);
      if (text.textContent !== say) text.textContent = say;
      bar.classList.toggle('hidden', kind !== 'work' && kind !== 'ok');
      setBar(bar, known ? live.progress : null);
      start.classList.toggle('hidden', !live || live.busy || live.state === 'running' || live.state === 'creating');
      if (!rest && live?.state === 'running' && live.busy !== 'delete') connect();
    }

    async function connect() {
      if (rfb || trying || !d.open) return;
      trying = true;
      try {
        const { default: RFB } = await import('/static/vendor/novnc/core/rfb.js');
        if (!d.open) return;
        const ws = `${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws/vm/${enc(v.mid)}/${enc(v.name)}`;
        rfb = new RFB(stage, ws, { shared: true });
        rfb.scaleViewport = true;
        rfb.background = 'transparent';
        rfb.addEventListener('connect', () => {
          connected = true;
          update();
          if (![...document.querySelectorAll('dialog[open]')].pop().matches('.mach-dlg') && document.activeElement !== keys) rfb.focus();
        });
        rfb.addEventListener('disconnect', () => {
          rfb = null;
          connected = false;
          if (!d.open) return;
          retry = setTimeout(loop, 1500); // en genstart eller en afbrydelse: hent tilstanden, og prøv igen
          const live = current();
          if (live) live.ready = false;
          update(true);
        });
      } catch { text.textContent = 'Skærmen kunne ikke indlæses. Prøv at genindlæse siden.'; } finally { trying = false; }
    }

    // Telefonens tastatur skriver i et skjult felt. Fyldet gør, at slet også kan ses.
    const FILL = '________';
    const keys = el('textarea', 'mach-keys');
    keys.setAttribute('aria-label', 'Skriv på maskinen');
    keys.setAttribute('autocapitalize', 'none');
    Object.assign(keys, { value: FILL, autocomplete: 'off', spellcheck: false, tabIndex: -1 });
    let queue = Promise.resolve();
    keys.addEventListener('input', (e) => {
      if (e.isComposing) return;
      const value = keys.value;
      keys.value = FILL;
      let same = 0;
      while (same < FILL.length && value[same] === FILL[same]) same++;
      const typed = value.slice(same);
      queue = queue.then(async () => {
        for (let i = same; i < FILL.length; i++) rfb?.sendKey(0xff08);
        // Tegn og æøå afhænger af maskinens tastatursprog, så dem skriver hubben.
        if (typed && !/^[a-z0-9 \n]*$/i.test(typed) && current()?.ready) await api(`${vmUrl(v)}/type`, { text: typed });
        else for (const c of typed) rfb?.sendKey(c === '\n' ? 0xff0d : c.codePointAt(0) < 0x100 ? c.codePointAt(0) : 0x01000000 | c.codePointAt(0));
      }).catch((err) => toast(err.message, true));
    });

    function typeText() {
      const area = field('Tekst', { tag: 'textarea', rows: 4 }, 'Skrives dér, hvor markøren står på maskinen.');
      const ui = dialog('Skriv tekst på maskinen', { submitText: 'Skriv', submit: async (u) => {
        if (!area.value) { area.focus(); throw new Error('Skriv noget tekst først.'); }
        u.say('Skriver …', 'work');
        await api(`${vmUrl(v)}/type`, { text: area.value });
      } });
      ui.body.append(area.box);
      ui.d.addEventListener('close', () => rfb?.focus());
      area.focus();
    }

    const tools = [
      button('Ctrl+Alt+Del', () => { rfb?.sendCtrlAltDel(); rfb?.focus(); }),
      button('Skriv tekst', typeText),
      button('Tastatur', () => keys.focus(), { cls: 'btn-ghost mach-touch' }),
    ];
    const full = button('Fuld skærm', async () => {
      if (document.fullscreenElement) return document.exitFullscreen();
      await box.requestFullscreen();
      navigator.keyboard?.lock?.().catch(() => {}); // så Esc og Windows-tasten går til maskinen
      rfb?.focus();
    });
    if (!document.fullscreenEnabled) full.classList.add('hidden');
    const fullText = () => { full.textContent = document.fullscreenElement ? 'Forlad fuld skærm' : 'Fuld skærm'; };
    const box = el('div', 'mach-screen-box',
      el('div', 'mach-screen-bar', el('h2', '', title), el('div', 'mach-screen-tools', ...tools, full), button('Luk', () => d.close(), { name: 'skærmen' })),
      el('div', 'mach-stage-wrap', stage, wait), keys);
    d.append(box);

    // Telefonens tastatur må ikke dække skærmen.
    const fit = () => { if (window.visualViewport) d.style.height = `${window.visualViewport.height}px`; };
    window.visualViewport?.addEventListener('resize', fit);
    document.addEventListener('fullscreenchange', fullText);
    // Esc hører til maskinen, når man skriver på den. Ellers lukker den.
    d.addEventListener('cancel', (e) => { if (stage.contains(document.activeElement)) e.preventDefault(); });
    d.addEventListener('close', () => {
      S.screen = null;
      clearTimeout(retry);
      rfb?.disconnect();
      if (document.fullscreenElement) document.exitFullscreen();
      window.visualViewport?.removeEventListener('resize', fit);
      document.removeEventListener('fullscreenchange', fullText);
      d.remove();
      focusKey(back);
    });
    document.body.append(d);
    d.showModal();
    S.screen = { update: () => update(), waiting: () => !connected };
    update();
    loop();
  }

  // --- Containere ---

  function hideContainers() {
    S.cont = null;
    $('mach-cont-panel').classList.add('hidden');
  }

  async function loadContainers() {
    const id = S.cont;
    const data = await api(`/api/machines/${enc(id)}/containers`);
    if (S.cont !== id) return;
    S.containers = data.containers || [];
    const on = S.containers.filter((c) => c.state === 'running').length;
    $('mach-cont-msg').textContent = `${on} kører, ${S.containers.length - on} er stoppet`;
    renderContainers();
  }

  async function showContainers(id) {
    if (S.cont !== id) { S.containers = []; $('mach-containers').replaceChildren(); $('mach-search').value = ''; }
    S.cont = id;
    $('mach-cont-title').textContent = `Containere på ${machine(id)?.name || id}`;
    $('mach-cont-msg').textContent = 'Henter …';
    $('mach-cont-panel').classList.remove('hidden');
    $('mach-cont-title').focus();
    $('mach-cont-panel').scrollIntoView({ block: 'start' });
    try { await loadContainers(); } catch (e) { $('mach-cont-msg').textContent = e.message; }
  }

  function containerRow(c) {
    const base = `/api/machines/${enc(S.cont)}/containers/${enc(c.name)}`;
    const o = (k) => ({ key: `${k} ${c.name}`, name: c.name });
    const run = async (action) => {
      await api(`${base}/action`, { action });
      await loadContainers();
    };
    const sure = (action, verb, text) => button(verb, () => ask(`${verb} ${c.name}?`, text, verb, async (ui) => { ui.say('Øjeblik …', 'work'); await run(action); }), o(action));
    const actions = [button('Log', async () => {
      const data = await api(`${base}/logs?tail=300`);
      const pre = el('pre', 'log-pre', data.logs || 'Loggen er tom.');
      pre.tabIndex = 0;
      dialog(`Log fra ${c.name}`, { wide: true }).body.append(pre);
      pre.scrollTop = pre.scrollHeight;
    }, o('log'))];
    if (c.state === 'running' && machine(S.cont)?.kind !== 'unraid') actions.push(button('Terminal', () => openTerminal(`/api/machines/${enc(S.cont)}/terminal`, { container: c.name }), o('cterm')));
    if (!c.self) {
      actions.push(...(c.state === 'running'
        ? [sure('restart', 'Genstart', 'Den er væk et øjeblik, mens den starter igen.'), sure('stop', 'Stop', 'Den kører ikke, før du starter den igen.')]
        : [button('Start', () => run('start'), o('start'))]));
    }
    return el('div', 'list-row mach-row', el('div', 'mach-row-text', el('div', 'card-title', c.name), el('div', 'mach-facts', `${c.status} · ${c.image}`)), el('div', 'mach-actions', ...actions));
  }

  function renderContainers() {
    const q = $('mach-search').value.trim().toLowerCase();
    sync($('mach-containers'), S.containers.filter((c) => !q || `${c.name} ${c.image}`.toLowerCase().includes(q)),
      { id: (c) => c.name, sig: (c) => JSON.stringify([S.cont, c]), build: containerRow });
  }

  // --- Opdatering, kun mens siden kan ses ---

  let timer;
  let run = 0;
  const visible = () => page.classList.contains('active') && !document.hidden;

  async function loop() {
    clearTimeout(timer);
    if (!visible()) return;
    const mine = ++run;
    try {
      if (!S.machines || Date.now() - S.fetched > 30000) {
        const data = await api('/api/machines');
        if (mine !== run) return;
        S.fetched = Date.now();
        S.machines = data.machines || [];
        S.local = data.local || {};
      }
      $('mach-status').classList.add('hidden');
      renderMachines();
      renderVms();
      await Promise.all(hosts().filter((m) => m.online).map(async (m) => {
        try {
          const { vms } = await api(`/api/machines/${enc(m.id)}/vms`);
          if (mine !== run) return;
          S.vms[m.id] = vms || [];
          delete S.vmErrors[m.id];
        } catch (e) { S.vmErrors[m.id] = e.message; }
        if (mine === run) renderVms();
      }));
    } catch (e) {
      $('mach-status').textContent = e.message;
      $('mach-status').classList.remove('hidden');
    }
    if (mine !== run) return;
    S.screen?.update();
    const pending = S.screen?.waiting() || allVms().some((v) => vmState(v)[0] === 'work');
    clearTimeout(timer);
    timer = setTimeout(loop, pending ? 4000 : 15000);
  }

  $('mach-vm-new').dataset.key = 'new vm';
  $('mach-add').dataset.key = 'add';
  $('mach-local').dataset.key = 'local';
  $('mach-vm-new').addEventListener('click', newVm);
  $('mach-add').addEventListener('click', () => addMachine());
  $('mach-local').addEventListener('click', useLocal);
  $('mach-cont-close').addEventListener('click', () => { const id = S.cont; hideContainers(); focusKey(`cont ${id}`); });
  $('mach-search').addEventListener('input', renderContainers);
  document.addEventListener('visibilitychange', loop);
  let shown = false;
  new MutationObserver(() => {
    const now = page.classList.contains('active');
    if (now !== shown) { shown = now; if (now) loop(); else { closeMenu(); clearTimeout(timer); } }
  }).observe(page, { attributes: true, attributeFilter: ['class'] });
})();
