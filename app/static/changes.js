// Ændringer: linjen under et svar ("3 filer ændret +42 −7") og visningen med, hvad der er ændret i filerne.
// Man kan markere linjer og skrive en bemærkning, som lægges i skrivefeltet, så agenten ved præcis, hvor det er.
(() => {
  const S = window.__story;
  if (!S) return;
  const { svg } = S, H = window.__highlight;
  const EASE = 'cubic-bezier(.32,.72,0,1)';
  const calm = matchMedia('(prefers-reduced-motion:reduce)');
  const wide = matchMedia('(min-width:1100px)');
  const mouse = matchMedia('(hover:hover)');
  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const BATCH = 250; // så mange linjer tegnes ad gangen
  const STEP = 60; // så mange uændrede linjer foldes ud ad gangen
  const ICON = {
    luk: '<path d="m6 6 12 12M18 6 6 18"/>', mere: '<path d="M5.500 12h.01M12 12h.01M18.500 12h.01" stroke-width="2.600"/>', ned: '<path d="m6 9.500 6 6 6-6"/>',
    forrige: '<path d="m6 14.500 6-6 6 6"/>', op: '<path d="M12 19V5.500M6 11l6-6 6 6"/>',
    ombryd: '<path d="M4 6.500h16M4 12h13a3 3 0 0 1 0 6h-4M4 17.500h4.500M15 15.500 12.700 18l2.300 2.500"/>',
    add: '<path d="M7 3.500h7l4 4V20.500H7zM12.500 11v6M9.500 14h6"/>', delete: '<path d="M7 3.500h7l4 4V20.500H7zM9.500 14h6"/>',
    fold: '<path d="m8 9 4-4 4 4M8 15l4 4 4-4"/>', kopi: '<rect x="8.500" y="8.500" width="11" height="11" rx="2.500"/><path d="M15.500 8.500V7a2.500 2.500 0 0 0-2.500-2.500H7A2.500 2.500 0 0 0 4.500 7v6A2.500 2.500 0 0 0 7 15.500h1.500"/>',
    sti: '<path d="M10 14a4 4 0 0 0 5.700 0l2.600-2.600a4 4 0 0 0-5.700-5.700L11.500 6.800M14 10a4 4 0 0 0-5.700 0l-2.600 2.600a4 4 0 0 0 5.700 5.700l1.100-1.100"/>',
    fortryd: '<path d="M8.500 5 4.500 9l4 4"/><path d="M5 9h9a5 5 0 0 1 0 10h-3"/>',
  };
  const icon = (name) => svg(ICON[name] || S.ICON.edit);
  function h(tag, cls, ...kids) {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    n.append(...kids.filter((k) => k != null && k !== ''));
    return n;
  }
  function button(cls, label, ic, run, text) {
    const b = h('button', cls);
    b.type = 'button';
    if (ic) b.innerHTML = icon(ic);
    if (text) b.append(h('span', '', label)); else { b.setAttribute('aria-label', label); b.title = label; }
    b.addEventListener('click', run);
    return b;
  }
  async function api(path, params, body) {
    const r = await fetch(`${path}${params ? `?${new URLSearchParams(params)}` : ''}`, body ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) } : undefined);
    if (r.status === 401) window.__showLogin?.();
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'Hubben svarede ikke.');
    return data;
  }

  // --- Tal ---
  const nr = (n) => n.toLocaleString('da-DK');
  function sums(files) {
    const known = files.filter((f) => f.a != null);
    return known.length ? { a: known.reduce((n, f) => n + f.a, 0), d: known.reduce((n, f) => n + (f.d || 0), 0) } : null;
  }
  const counts = (s) => (s && (s.a || s.d) ? `<span class="chg-n">${s.a ? `<ins>+${nr(s.a)}</ins>` : ''}${s.d ? `<del>−${nr(s.d)}</del>` : ''}</span>` : '');
  const many = (n) => `${nr(n)} ${n === 1 ? 'fil' : 'filer'} ændret`;

  // Filerne i et svar. Svar fra før ændringer blev gemt har kun navnene i arbejdstrinene.
  function filesOf(turn) {
    const files = new Map();
    for (const m of turn) {
      const steps = [...(m.parts || []).flatMap((p) => p.steps || []), ...(m.work || [])];
      const list = m.changed?.files || steps.filter((s) => s.kind === 'edit' && !s.bad && /^\//.test(s.detail || '')).map((s) => ({ p: s.detail, a: null, d: null }));
      for (const f of list) {
        const old = files.get(f.p);
        files.set(f.p, old ? { ...f, a: old.a == null || f.a == null ? null : old.a + f.a, d: (old.d || 0) + (f.d || 0) } : f);
      }
    }
    return [...files.values()];
  }
  function line(turn) {
    const files = filesOf(turn);
    if (!files.length) return '';
    return `<button type="button" class="chg-line" data-chg="${esc(turn.map((m) => m.id).filter(Boolean).join(','))}"><span>${many(files.length)}</span>${counts(sums(files))}${svg('<path d="m9 6 6 6-6 6"/>', 'chev')}</button>`;
  }

  // --- Linjerne i en fil ---
  // Hvor to linjer er forskellige, i hele ord.
  function differ(a, b) {
    const top = Math.min(a.length, b.length);
    let from = 0, end = 0;
    while (from < top && a[from] === b[from]) from += 1;
    while (end < top - from && a[a.length - 1 - end] === b[b.length - 1 - end]) end += 1;
    const word = /[\p{L}\p{N}_]/u;
    while (from && word.test(a[from - 1])) from -= 1;
    while (end && word.test(a[a.length - end])) end -= 1;
    return from + end > Math.max(a.length, b.length) * 0.3 ? [from, end] : null;
  }
  const lineText = (r) => (Array.isArray(r) ? r[0] : r).slice(1);
  // Farverne i en linje. Det, der er ændret i den, står i almindelig farve på en kraftigere bund.
  function colored(text, diff, lang, st) {
    const cut = diff && diff[0] + diff[1] < text.length ? [diff[0], text.length - diff[1]] : null;
    let at = 0, out = '', marked = false;
    for (const [cls, t] of H.line(text, lang, st)) {
      const end = at + t.length;
      const piece = (from, to) => { if (to > from) out += cls ? `<span class="hl-${cls}">${esc(text.slice(from, to))}</span>` : esc(text.slice(from, to)); };
      if (!cut) piece(at, end);
      else {
        piece(at, Math.min(end, cut[0]));
        if (!marked && end > cut[0]) { out += `<mark>${esc(text.slice(...cut))}</mark>`; marked = true; }
        piece(Math.max(at, cut[1]), end);
      }
      at = end;
    }
    return out;
  }
  // Hvad der fortsætter fra linjen over (en lang kommentar eller tekst), så en ændring midt i den får de rigtige farver.
  function following(lines, lang) {
    const kept = [{}];
    let at = 0, st = {};
    return (n) => {
      if (!lines || lines.length > 8000) return {};
      const near = Math.min(Math.floor((n - 1) / 100), kept.length - 1);
      if (at > n - 1 || at < near * 100) { at = near * 100; st = { ...kept[near] }; }
      for (; at < n - 1; at += 1) {
        H.line(lines[at], lang, st);
        if ((at + 1) % 100 === 0) kept[(at + 1) / 100] ||= { ...st };
      }
      return { ...st };
    };
  }
  function rowHtml(r, o, n, diff, lang, st) {
    const sign = (Array.isArray(r) ? r[0] : r)[0];
    const text = lineText(r);
    const cls = sign === '+' ? ' add' : sign === '-' ? ' del' : '';
    const [, before, after] = Array.isArray(r) ? r : [];
    const code = colored(text, diff, before || after ? '' : lang, st);
    return `<div class="chg-r${cls}" data-n="${(sign === '-' ? o : n) || ''}">${before ? `<em>${nr(before)} tegn før</em>` : ''}${code}${after ? `<em>${nr(after)} tegn mere</em>` : ''}</div>`;
  }
  // Alt, der skal tegnes i filen, i rækkefølge. Selve tegningen sker lidt ad gangen.
  function itemsOf(data, lang) {
    const out = [];
    const all = data.text == null ? null : data.text.replace(/\n$/, '').split('\n');
    const state = following(all, lang);
    data.parts.forEach((hunks, part) => {
      if (data.parts.length > 1) out.push(`<div class="chg-part">Ændring ${part + 1} af ${data.parts.length}</div>`);
      let next = 1;
      hunks.forEach((hunk, at) => {
        if (hunk.n && hunk.n > next) out.push({ from: next, to: hunk.n - 1, lines: all, lang, state });
        else if (!hunk.n && at) out.push('<div class="chg-gap"><span></span></div>');
        let { o, n } = hunk;
        const rows = hunk.r, first = n;
        let was, is; // før og efter ændringen
        const row = (r, a, b, diff) => () => {
          was ||= state(first); is ||= { ...was };
          const sign = (Array.isArray(r) ? r[0] : r)[0];
          if (sign === ' ') H.line(lineText(r), lang, was);
          return rowHtml(r, a, b, diff, lang, sign === '-' ? was : is);
        };
        for (let i = 0; i < rows.length;) {
          let del = i;
          while (rows[del]?.[0]?.[0] === '-') del += 1;
          let add = del;
          while (rows[add]?.[0]?.[0] === '+') add += 1;
          const pair = del > i && add - del === del - i && del - i <= 60;
          const diffs = pair ? rows.slice(i, del).map((r, k) => differ(lineText(r), lineText(rows[del + k]))) : [];
          for (let k = i; k < Math.max(add, i + 1); k += 1) {
            const sign = rows[k][0][0];
            out.push(row(rows[k], o, n, diffs[(k - i) % (diffs.length || 1)]));
            if (hunk.n) { if (sign !== '+') o += 1; if (sign !== '-') n += 1; }
          }
          i = Math.max(add, i + 1);
        }
        next = n;
      });
      if (all && !data.cut && hunks.length && next <= all.length && data.text !== '') out.push({ from: next, to: all.length, lines: all, last: true, lang, state });
    });
    if (data.cut) out.push(`<p class="chg-say">Resten, ${nr(data.cut)} ${data.cut === 1 ? 'linje' : 'linjer'}, vises ikke her.</p>`);
    return out;
  }
  function gapNode({ from, to, lines, last, lang, state }) {
    const n = to - from + 1;
    const words = `${nr(n)} ${n === 1 ? 'uændret linje' : 'uændrede linjer'}`;
    if (!lines) return h('div', 'chg-gap', h('span', '', words));
    const b = button('chg-gap', words, 'fold', () => {
      // Det nærmeste ved ændringen først: over et stykke foldes der ud nedefra.
      const few = n <= STEP * 1.5;
      const a = few || last || from === 1 && to === lines.length ? from : to - STEP + 1;
      const z = few ? to : last ? from + STEP - 1 : to;
      const rows = h('div', '');
      const st = state(a);
      rows.innerHTML = lines.slice(a - 1, z).map((t, i) => rowHtml(t.length > 500 ? [` ${t.slice(0, 500)}`, 0, t.length - 500] : ` ${t.replace(/\r$/, '')}`, 0, a + i, null, lang, st)).join('');
      b.replaceWith(...(a > from ? [gapNode({ from, to: a - 1, lines, lang, state })] : []), ...rows.children, ...(z < to ? [gapNode({ from: z + 1, to, lines, last, lang, state })] : []));
    }, true);
    return b;
  }

  // --- Visningen ---
  let view = null;
  let notes = 0; // bemærkninger lagt i skrivefeltet, siden visningen blev åbnet

  function open({ chat = window.__getActiveChatId?.() || '', m = '', cwd = '', file = '', mode = 'svar', room = '' } = {}) { // room: en gæst, der har arbejdet i en kopi (gaesterum.py)
    if (view) { view.show({ chat, m, cwd, file, mode, room }); return; }
    const side = wide.matches;
    const back = document.activeElement;
    const d = h('dialog', `chg${side ? ' side' : ''}`);
    d.setAttribute('aria-label', 'Ændringer');
    d.tabIndex = -1;
    const head = h('b', ''), sub = h('span', '');
    const wrap = button('chg-ic', 'Ombryd lange linjer', 'ombryd', () => { setWrap(!d.classList.contains('wrap')); });
    const modes = h('div', 'chg-modes');
    modes.setAttribute('role', 'group');
    const scroll = h('div', 'chg-scroll');
    const nav = h('div', 'chg-nav');
    const foot = h('div', 'chg-foot');
    const box = h('div', 'chg-in', h('header', 'chg-top', button('chg-ic', 'Luk', 'luk', () => close()), h('div', 'chg-title', head, sub), wrap), modes, scroll, h('div', 'chg-bottom', nav, foot));
    d.append(box);
    let src = {}, info = {}, files = [], sel = null, turn = 0, gone = false, toastTimer = 0;

    function setWrap(on, save = true) {
      d.classList.toggle('wrap', on);
      wrap.setAttribute('aria-pressed', on);
      if (save) try { localStorage.setItem('aihub_ombryd', on ? '1' : '0'); } catch {}
    }
    let kept = null;
    try { kept = localStorage.getItem('aihub_ombryd'); } catch {}
    setWrap(kept ? kept === '1' : !side, false);

    function toast(text) {
      clearTimeout(toastTimer);
      d.querySelector('.chg-toast')?.remove();
      const t = h('div', 'chg-toast', text);
      t.setAttribute('role', 'status');
      box.append(t);
      toastTimer = setTimeout(() => t.remove(), 3200);
    }
    const copy = (text, said) => S.copyText(text).then(() => toast(said), () => toast('Det kunne ikke kopieres'));
    const relative = (p) => (info.cwd && p.startsWith(`${info.cwd}/`) ? p.slice(info.cwd.length + 1) : p);
    const project = () => src.mode === 'projekt';

    // --- Hent og tegn listen ---
    async function show(next) {
      src = { ...src, ...next };
      const mine = ++turn;
      select(null);
      files = [];
      aimed = -1;
      scroll.replaceChildren(h('div', 'chg-wait'));
      scroll.scrollTop = 0;
      nav.hidden = true;
      paintModes();
      try {
        const got = src.room ? await api(`/api/guests/${src.room}/files`) : project() ? await api('/api/changes/project', { cwd: src.cwd || info.cwd }) : await api('/api/changes/answer', { chat: src.chat, m: src.m });
        if (mine !== turn) return;
        info = { ...info, more: 0, commands: false, ...got };
      } catch (err) {
        if (mine === turn) scroll.replaceChildren(say(err.message), button('chg-btn', 'Prøv igen', null, () => show({}), true));
        return;
      }
      files = info.files.map((f, i) => section(f, i));
      paintModes();
      const total = sums(info.files);
      head.textContent = files.length ? many(files.length + info.more) : 'Ændringer';
      sub.innerHTML = counts(total);
      const note = src.room ? 'Det her er gæstens kopi. Dit projekt ændres først, når du henter en fil ind.' : project() ? (info.repo ? '' : 'Mappen er ikke et git-projekt, så hubben kan ikke se, hvad der er ændret i den.')
        : info.commands ? (info.repo ? 'Har agenten ændret filer med en kommando, står de kun under Hele projektet.' : 'Har agenten ændret filer med en kommando, vises de ikke her.') : '';
      const ready = src.room ? files.filter((f) => f.undo === 'ja') : [];
      scroll.replaceChildren(...(ready.length > 1 ? [button('chg-btn', 'Hent alle ind', null, () => fetchAll(ready), true)] : []), ...files.map((f) => f.el),
        ...(files.length ? [] : [say(src.room ? 'Der er ingen ændringer at hente.' : project() && !info.repo ? note : project() ? 'Alt i projektet er gemt. Der er ingen nye ændringer.' : info.commands ? 'Agenten har brugt kommandoer, så hubben ved ikke, om de har ændret filer.' : src.m === 'alle' ? 'Der er ikke ændret nogen filer i samtalen.' : 'Svaret har ikke ændret nogen filer.')]),
        ...(info.more ? [say(`${nr(info.more)} ${info.more === 1 ? 'fil' : 'filer'} mere vises ikke her.`)] : []), ...(note && (files.length || info.commands) ? [say(note)] : []));
      nav.hidden = files.length < 2;
      const aim = files.find((f) => f.p === src.file);
      const small = files.length <= 6 && (total ? total.a + total.d : 0) <= 400;
      files.forEach((f, i) => { if (small || f === aim || (!aim && !i)) f.toggle(true); });
      if (aim) jump(files.indexOf(aim), true); else paintNav();
      src.file = '';
    }
    const say = (text) => h('p', 'chg-say', text);
    // Gæstens filer: én hentes ind ad gangen, og kun som den ser ud her.
    const fetchIn = (f) => api(`/api/guests/${src.room}/files/fetch`, null, { path: f.rel, mark: f.data.mark });
    async function fetchAll(list) {
      let failed = 0;
      for (const f of list) try { if (!f.data) await f.load(); if (f.data?.undo === 'ja') await fetchIn(f); } catch { failed += 1; }
      await show({});
      toast(failed ? `${many(failed).replace(' ændret', '')} kunne ikke hentes ind` : 'Filerne er hentet ind i dit projekt');
    }
    function paintModes() {
      const both = info.repo && src.m;
      modes.hidden = !both;
      if (!both) return;
      modes.replaceChildren(...[['svar', src.m === 'alle' ? 'Denne samtale' : 'Dette svar'], ['projekt', 'Hele projektet']].map(([id, label]) => {
        const b = button('', label, null, () => { if (src.mode !== id) show({ mode: id }); }, true);
        b.setAttribute('aria-pressed', src.mode === id);
        return b;
      }));
    }

    // --- Én fil ---
    function section(f, index) {
      const cut = relative(f.p).lastIndexOf('/');
      const folder = cut > 0 ? relative(f.p).slice(0, cut) : '';
      const name = h('button', 'chg-name');
      name.type = 'button';
      const kind = { add: 'Ny fil', delete: 'Slettet' }[f.k];
      name.innerHTML = `${svg('<path d="m6 9.500 6 6 6-6"/>', 'chev')}<span class="chg-file-t"><b>${esc(f.p.split('/').pop())}</b><small>${kind ? `<i class="${f.k}">${kind}</i>` : ''}<bdi>${esc(folder)}</bdi></small></span>${counts(f)}`;
      const more = button('chg-ic', 'Mere om filen', 'mere', () => menu(me, more));
      const body = h('div', 'chg-body'), at = h('div', 'chg-head', name, more);
      const el = h('section', 'chg-file', at, body);
      const me = { ...f, el, body, name, index, data: null, toggle, load, on: false };
      const watch = new IntersectionObserver((hits) => { if (hits.some((x) => x.isIntersecting)) me.more?.(); }, { root: scroll, rootMargin: '0px 0px 1200px' });
      body.hidden = true;
      name.setAttribute('aria-expanded', 'false');
      name.addEventListener('click', () => {
        // Lukkes en fil, man er langt nede i, skal man stå ved dens navn bagefter.
        const stuck = at.getBoundingClientRect().top - el.getBoundingClientRect().top > 1;
        toggle(!me.on);
        if (stuck && !me.on) scroll.scrollTop = el.offsetTop;
        paintNav();
      });
      function toggle(on) {
        me.on = on;
        body.hidden = !on;
        name.setAttribute('aria-expanded', on);
        if (on && !me.data) load();
        if (!on && sel?.file === me) select(null);
      }
      async function load() {
        body.replaceChildren(h('div', 'chg-wait'));
        try {
          me.data = src.room ? await api(`/api/guests/${src.room}/files/one`, { path: f.rel }) : project() ? await api('/api/changes/project/file', { cwd: info.cwd, path: f.p }) : await api('/api/changes/answer/file', { chat: src.chat, m: src.m, path: f.p });
          draw();
          // Først nu er filen høj nok til, at man kan stå ved dens navn.
          if (aimed === files.indexOf(me)) scroll.scrollTop = el.offsetTop;
        } catch (err) { body.replaceChildren(say(err.message), button('chg-btn', 'Prøv igen', null, load, true)); }
      }
      function draw() {
        watch.disconnect();
        const { why, parts, undo, reason } = me.data;
        const items = why ? [] : itemsOf(me.data, H.ofFile(f.p));
        const code = h('div', 'chg-code'), end = h('div', 'chg-end');
        const top = [];
        if (undo === 'gjort') top.push(h('p', 'chg-say done', reason));
        if (src.room && undo === 'nej' && !why) top.push(say(reason));
        if (src.room && undo === 'ja') {
          const get = button('chg-btn go', f.k === 'delete' ? 'Slet filen i dit projekt' : 'Hent filen ind', null, async () => {
            get.disabled = true;
            try { await fetchIn(me); toast(f.k === 'delete' ? 'Filen er slettet i dit projekt' : 'Filen er hentet ind i dit projekt'); show({}); } catch (err) { toast(err.message); load(); }
          }, true);
          top.push(get);
        }
        if (me.data.from) top.push(say(`Filen hed før ${me.data.from.split('/').pop()}.`));
        if (why) top.push(say(why));
        else if (f.k === 'write') top.push(say('Hele filen, som agenten skrev den. Hubben ved ikke, hvad der stod i den før.'));
        else if (!parts.some((p) => p.length)) top.push(say(f.k === 'add' || f.k === 'delete' ? 'Filen er tom.' : 'Filen endte, som den var før.'));
        body.replaceChildren(...top, ...(items.length ? [code, end] : []));
        let done = 0;
        me.more = () => {
          const batch = items.slice(done, done + BATCH);
          done += batch.length;
          let html = '';
          const put = () => { if (html) code.insertAdjacentHTML('beforeend', html); html = ''; };
          for (const it of batch) if (typeof it === 'string') html += it; else if (typeof it === 'function') html += it(); else { put(); code.append(gapNode(it)); }
          put();
          if (done >= items.length) { me.more = null; watch.disconnect(); end.remove(); } else { watch.unobserve(end); watch.observe(end); }
        };
        if (items.length) me.more();
      }
      return me;
    }

    // --- Menuen på en fil ---
    function menu(f, at) {
      const old = d.querySelector('.chg-menu');
      old?.remove();
      if (old?.from === at) return;
      const item = (label, ic, run, note, off) => {
        const b = button('', label, ic, () => { list.remove(); run(); }, true);
        if (note) b.lastChild.append(h('small', '', note));
        b.disabled = Boolean(off);
        return b;
      };
      const { data } = f;
      const list = h('div', 'chg-menu', item('Kopiér stien', 'sti', () => copy(f.p, 'Stien er kopieret')),
        data?.text != null ? item('Kopiér filen', 'kopi', () => copy(data.text, 'Filen er kopieret')) : null,
        !project() && !src.room && src.m !== 'alle' && data?.undo && data.undo !== 'gjort' ? item('Fortryd ændringen i denne fil', 'fortryd', () => ask(f), data.undo === 'nej' ? data.reason : '', data.undo === 'nej') : null);
      Object.assign(list, { from: at, at: scroll.scrollTop });
      box.append(list);
      const a = at.getBoundingClientRect(), b = box.getBoundingClientRect();
      const below = a.bottom + list.offsetHeight + 8 < b.bottom;
      list.style.top = `${(below ? a.bottom - 2 : Math.max(b.top + 8, a.top - list.offsetHeight + 2)) - b.top}px`;
      list.animate(calm.matches ? [] : [{ opacity: 0, transform: 'scale(.96)' }, { opacity: 1, transform: 'none' }], { duration: 160, easing: EASE });
      list.querySelector('button').focus({ preventScroll: true });
    }
    box.addEventListener('click', (e) => { if (!e.target.closest('.chg-menu') && !e.target.closest('[aria-label="Mere om filen"]')) d.querySelector('.chg-menu')?.remove(); });

    function ask(f) {
      f.toggle(true);
      d.querySelector('.chg-ask')?.remove();
      const what = f.k === 'add' ? `${f.name.querySelector('b').textContent} slettes, for den fandtes ikke før svaret.` : 'Filen bliver, som den var før svaret.';
      const yes = button('chg-btn go', 'Fortryd ændringen', null, async () => {
        yes.disabled = true;
        try {
          await api('/api/changes/undo', null, { chat: src.chat, m: src.m, path: f.p, mark: f.data.mark });
          toast('Ændringen er fortrudt');
        } catch (err) { toast(err.message); }
        f.load();
      }, true);
      const card = h('div', 'chg-ask', h('p', '', h('b', '', 'Fortryd ændringen i denne fil?'), ` ${what} Andre filer bliver ikke rørt.`), h('div', '', button('chg-btn', 'Behold', null, () => card.remove(), true), yes));
      f.body.prepend(card);
      scroll.scrollTop = f.el.offsetTop;
      yes.focus({ preventScroll: true });
    }

    // --- Bladre mellem filerne ---
    const here = () => files.findLastIndex((f) => f.el.offsetTop <= scroll.scrollTop + 60);
    const atEnd = () => scroll.scrollTop + scroll.clientHeight >= scroll.scrollHeight - 2;
    let aimed = -1; // de sidste, korte filer kan ikke nå op i toppen
    const spot = h('span', '');
    const prev = button('chg-ic', 'Forrige fil', 'forrige', () => jump(now() - 1)), nextB = button('chg-ic', 'Næste fil', 'ned', () => jump(now() + 1));
    nav.append(prev, spot, nextB);
    const now = () => Math.max(0, aimed >= 0 ? aimed : here());
    function paintNav() {
      if (files.length < 2) return;
      const i = now();
      spot.textContent = `${i + 1} af ${files.length}`;
      prev.disabled = i <= 0;
      nextB.disabled = i >= files.length - 1;
    }
    function jump(i, instant) {
      const f = files[i];
      if (!f) return;
      // En lang fil, der kun er tegnet delvist, ville vokse, mens der rulles forbi den.
      const long = files.filter((x) => x !== f && x.on && x.more);
      long.forEach((x) => x.toggle(false));
      f.toggle(true);
      scroll.scrollTo({ top: f.el.offsetTop, behavior: instant || long.length || calm.matches ? 'instant' : 'smooth' });
      aimed = i;
      paintNav();
    }
    for (const ev of ['wheel', 'touchmove', 'keydown', 'pointerdown']) scroll.addEventListener(ev, () => { aimed = -1; }, { passive: true });
    scroll.addEventListener('scroll', () => { const m = d.querySelector('.chg-menu'); if (m && Math.abs(scroll.scrollTop - m.at) > 24) m.remove(); if (aimed < 0) paintNav(); }, { passive: true });

    // --- Markér linjer og skriv en bemærkning ---
    const rowsOf = (f) => [...f.body.querySelectorAll('.chg-r')];
    function select(next) {
      if (next && src.room) return; // bemærkninger hører til en samtale, og her er der ingen
      sel?.rows.forEach((r) => r.classList.remove('on', 'first', 'end'));
      const had = Boolean(sel);
      sel = next;
      if (!next) { if (had || !foot.childElementCount) paintFoot(); return; }
      const all = rowsOf(next.file);
      const [a, b] = [all.indexOf(next.a), all.indexOf(next.b)].sort((x, y) => x - y);
      sel.rows = all.slice(a, b + 1);
      sel.rows.forEach((r) => r.classList.add('on'));
      sel.rows[0].classList.add('first');
      sel.rows.at(-1).classList.add('end');
      paintFoot();
    }
    const plain = (r) => [...r.childNodes].filter((n) => n.localName !== 'em').map((n) => n.textContent).join('');
    function whereIs() {
      const live = sel.rows.filter((r) => !r.classList.contains('del'));
      const nrs = (live.length ? live : sel.rows).map((r) => r.dataset.n).filter(Boolean);
      const word = live.length ? 'linje' : 'slettet linje';
      return nrs.length ? `${word} ${nrs[0]}${nrs.length > 1 ? `-${nrs.at(-1)}` : ''}` : 'det markerede stykke';
    }
    const pick = (row) => files.find((f) => f.body.contains(row));
    scroll.addEventListener('click', (e) => {
      const row = e.target.closest('.chg-r');
      if (!row || dragged) { dragged = false; return; }
      if (String(getSelection()).length) return; // man er ved at markere tekst for at kopiere den
      const file = pick(row);
      if (sel?.file === file && sel.a === row && sel.b === row) select(null);
      else if (sel?.file === file && (e.shiftKey || !mouse.matches && sel.a === sel.b)) select({ file, a: sel.a, b: row });
      else select({ file, a: row, b: row });
    });
    // Med mus kan man trække hen over linjenumrene.
    let dragged = false;
    scroll.addEventListener('pointerdown', (e) => {
      const row = e.pointerType === 'mouse' && e.button === 0 && !e.shiftKey && e.target.closest('.chg-r');
      if (!row || e.clientX - row.getBoundingClientRect().left - scroll.scrollLeft > 52) return;
      e.preventDefault();
      const file = pick(row);
      const move = (x) => {
        const to = document.elementFromPoint(x.clientX, x.clientY)?.closest('.chg-r');
        if (to && to !== sel?.b && file.body.contains(to) && (dragged || to !== row)) { dragged = true; select({ file, a: row, b: to }); }
      };
      addEventListener('pointermove', move);
      addEventListener('pointerup', () => { removeEventListener('pointermove', move); setTimeout(() => { dragged = false; }); }, { once: true });
    });

    const field = Object.assign(h('textarea', ''), { rows: 1, placeholder: 'Skriv, hvad der skal laves om' });
    const fit = () => { field.style.height = 'auto'; field.style.height = `${Math.min(field.scrollHeight, 140)}px`; add.disabled = !field.value.trim(); };
    const add = button('chg-send', 'Læg i skrivefeltet', 'op', () => put());
    field.addEventListener('input', fit);
    field.addEventListener('keydown', (e) => { if (e.key === 'Enter' && !e.shiftKey && !e.isComposing && mouse.matches) { e.preventDefault(); put(); } });
    const label = h('b', ''), form = h('div', 'chg-note', h('div', 'chg-note-t', label, button('chg-ic', 'Fjern markeringen', 'luk', () => select(null))), h('div', 'chg-note-f', field, add));
    function paintFoot() {
      d.classList.toggle('noting', Boolean(sel));
      if (sel) {
        label.textContent = `${sel.file.p.split('/').pop()}, ${whereIs()}`;
        if (form.parentElement !== foot) {
          foot.replaceChildren(form);
          fit();
          if (!calm.matches) form.animate([{ transform: 'translateY(100%)' }, { transform: 'none' }], { duration: 240, easing: EASE });
          if (mouse.matches) field.focus({ preventScroll: true });
        }
        requestAnimationFrame(() => {
          const low = sel?.rows.at(-1).getBoundingClientRect().bottom - foot.getBoundingClientRect().top + 12;
          if (low > 0) scroll.scrollBy({ top: low, behavior: calm.matches ? 'instant' : 'smooth' });
        });
        return;
      }
      foot.replaceChildren(...(notes ? [h('div', 'chg-ready', h('span', '', notes === 1 ? '1 bemærkning ligger i skrivefeltet' : `${notes} bemærkninger ligger i skrivefeltet`), button('chg-btn go', 'Gå til den', null, toInput, true))] : []));
    }
    function put() {
      const note = field.value.trim();
      const input = document.getElementById('chat-input');
      if (!note || !sel || !input) return;
      const rows = sel.rows.map((r) => plain(r).slice(0, 200));
      const code = [...rows.slice(0, 12), ...(rows.length > 12 ? ['…'] : [])].join('\n');
      const fence = code.includes('```') ? '````' : '```';
      const text = `\`${relative(sel.file.p)}\`, ${whereIs()}:\n${fence}\n${code}\n${fence}\n${note}`;
      input.value = [input.value.trimEnd(), text].filter(Boolean).join('\n\n');
      input.dispatchEvent(new Event('input', { bubbles: true }));
      sel.rows.at(-1).classList.add('noted');
      field.value = '';
      notes += 1;
      select(null);
    }
    async function toInput() {
      if (!side) await close();
      const input = document.getElementById('chat-input');
      input.focus();
      input.setSelectionRange(input.value.length, input.value.length);
      input.scrollTop = input.scrollHeight;
    }

    // --- Åbn og luk ---
    function close(instant) {
      if (gone) return Promise.resolve();
      gone = true;
      view = null;
      document.documentElement.classList.remove('chg-side');
      follow.disconnect();
      wide.removeEventListener('change', leave);
      return new Promise((ok) => {
        const end = () => { if (d.open) d.close(); d.remove(); back?.isConnected && back.focus?.({ preventScroll: true }); ok(); };
        if (instant || calm.matches || side) { end(); return; }
        d.classList.add('leaving');
        const a = box.animate([{ transform: 'none' }, { transform: innerWidth > 820 ? 'translateX(100%)' : 'translateY(100%)' }], { duration: 240, easing: EASE, fill: 'forwards' });
        a.finished.then(end, end);
      });
    }
    const leave = () => close(true);
    d.addEventListener('cancel', (e) => { e.preventDefault(); if (sel) select(null); else close(); });
    d.addEventListener('close', () => { if (!gone) close(true); }); // lukket med tilbage-stryg
    d.addEventListener('click', (e) => { if (e.target === d) close(); });
    d.addEventListener('keydown', (e) => { if (e.key === 'Escape' && side) { e.stopPropagation(); if (d.querySelector('.chg-menu')) d.querySelector('.chg-menu').remove(); else if (sel) select(null); else close(); } });
    wide.addEventListener('change', leave);
    // Skifter man samtale, hører visningen ikke til den mere.
    const follow = new MutationObserver(() => { if (src.chat && window.__getActiveChatId?.() !== src.chat) close(true); });
    follow.observe(document.getElementById('chat-messages'), { childList: true, subtree: true, characterData: true });

    view = { show, close };
    notes = 0;
    if (side) {
      document.getElementById('git-drawer')?.classList.add('hidden');
      document.querySelector('.chat-layout').append(d);
      document.documentElement.classList.add('chg-side');
      d.show();
    } else {
      document.activeElement?.blur?.();
      document.body.append(d);
      d.showModal();
      if (!calm.matches) box.animate([{ transform: innerWidth > 820 ? 'translateX(100%)' : 'translateY(100%)' }, { transform: 'none' }], { duration: 280, easing: EASE });
    }
    d.focus({ preventScroll: true });
    show({ chat, m, cwd, file, mode, room });
  }

  document.getElementById('chat-messages').addEventListener('click', (e) => {
    const b = e.target.closest('[data-chg]');
    if (b) open({ m: b.dataset.chg });
  });

  // line(beskeder) giver linjen under et svar. open({ m, chat, file, mode: 'svar' | 'projekt', cwd }) åbner visningen.
  window.__changes = { line, open, close: () => view?.close() };
})();
