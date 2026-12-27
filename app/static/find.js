// Find i samtalen. Træffene tegnes oven på teksten, så samtalens HTML bliver, som den er.
(() => {
  const S = window.__chatState;
  const $ = (id) => document.getElementById(id);
  const phone = matchMedia('(max-width: 820px)');
  const marks = window.CSS?.highlights && window.Highlight;
  const ICON = (d) => `<svg aria-hidden="true" viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">${d}</svg>`;
  const SKIP = 'button, summary, svg, time, .code-head, .msg-actions, .act-bar, .sr-only, .sh-hidden';
  const BLOCK = 'p, li, pre, td, th, h1, h2, h3, h4, h5, h6, blockquote, div, details';
  let bar = null, input, count, box, layer, found = [], at = -1, chat = '', timer = 0, watch = null, tick = 0;

  // Store og små bogstaver er ens. Længden må ikke ændre sig, for pladserne bruges i teksten.
  const fold = (s) => [...s].map((c) => { const l = c.toLowerCase(); return l.length === c.length ? l : c; }).join('').replace(/\u00a0|\n/g, ' ');

  function scan(scope = box, value = input.value) {
    const q = fold(value);
    if (!q.trim()) return [];
    window.__story?.revealLazy?.(scope, q);
    const blocks = new Map();
    const walker = document.createTreeWalker(scope, NodeFilter.SHOW_TEXT);
    for (let n = walker.nextNode(); n; n = walker.nextNode()) {
      const p = n.parentElement;
      if (!n.data || p.closest(SKIP)) continue;
      // Skjult på anden måde end foldet sammen: så er det ikke en del af samtalen.
      if (!p.getClientRects().length && !p.closest('details:not([open]), .code-wrap, .msg-bubble.long')) continue;
      const block = p.closest(BLOCK);
      if (!blocks.has(block)) blocks.set(block, []);
      blocks.get(block).push(n);
    }
    const out = [];
    for (const nodes of blocks.values()) {
      const text = fold(nodes.map((n) => n.data).join(''));
      let i = 0, start = 0;
      const point = (pos, end) => {
        while (start + nodes[i].length < pos || (!end && start + nodes[i].length === pos)) { start += nodes[i].length; i += 1; }
        return [nodes[i], pos - start];
      };
      for (let hit = text.indexOf(q); hit >= 0 && out.length < 1000; hit = text.indexOf(q, hit + q.length)) {
        const range = document.createRange();
        range.setStart(...point(hit, false));
        range.setEnd(...point(hit + q.length, true));
        out.push(range);
      }
    }
    return out.sort((a, b) => a.compareBoundaryPoints(Range.START_TO_START, b));
  }

  function paint() {
    const q = input.value.trim();
    count.textContent = !q ? '' : found.length ? `${at + 1} af ${found.length}` : 'Ingen';
    bar.querySelectorAll('[data-step]').forEach((b) => { b.disabled = found.length < 2; });
    if (marks) {
      CSS.highlights.set('aihub-find', new Highlight(...found.filter((_, i) => i !== at)));
      CSS.highlights.set('aihub-find-now', new Highlight(...(found[at] ? [found[at]] : [])));
      return;
    }
    // Reserven: farvede felter lagt oven på siden
    const view = box.getBoundingClientRect();
    layer.replaceChildren(...found.flatMap((r, i) => [...r.getClientRects()].filter((c) => c.bottom > view.top && c.top < view.bottom && c.width).map((c) => {
      const m = document.createElement('i');
      if (i === at) m.className = 'now';
      m.style.cssText = `left:${c.left}px;top:${c.top}px;width:${c.width}px;height:${c.height}px`;
      return m;
    })));
  }

  // Folder det ud, som træffet ligger gemt i, og ruller det midt på skærmen.
  function show() {
    if (!found[at]) return;
    reveal(found[at], box, () => {
      found = scan();
      return found[at = Math.min(at, found.length - 1)];
    });
    paint();
  }

  function reveal(range, box, rescan) {
    const el = range.startContainer.parentElement;
    let opened = false;
    for (let d = el.closest('details'); d; d = d.parentElement.closest('details')) if (!d.open) { d.open = true; opened = true; }
    const code = el.closest('.code-wrap:not([data-open])');
    if (code && (!el.getClientRects().length || range.getBoundingClientRect().bottom > code.querySelector('pre').getBoundingClientRect().bottom - 4)) {
      const more = code.querySelector('[data-code="fold"]');
      if (more) { more.click(); opened = true; }
    }
    const long = el.closest('.msg-bubble.long:not(.all)');
    if (long && range.getBoundingClientRect().bottom > long.querySelector('.md-body').getBoundingClientRect().bottom - 48) {
      const more = long.querySelector('.more-text');
      if (more) { more.click(); opened = true; }
    }
    if (opened && !(range = rescan())) return;
    window.__story?.letGo(); // et svar, der skrives, må ikke trække siden ned igen
    // Felter, der selv kan rulles (kode, arbejdstrin), rulles først.
    for (let n = range.startContainer.parentElement; n && n !== box; n = n.parentElement) {
      const r = range.getBoundingClientRect(), o = n.getBoundingClientRect(), css = getComputedStyle(n);
      if (n.scrollWidth > n.clientWidth && /auto|scroll/.test(css.overflowX) && (r.left < o.left || r.right > o.right)) n.scrollLeft += r.left - o.left - n.clientWidth / 3;
      if (n.scrollHeight > n.clientHeight && /auto|scroll/.test(css.overflowY)) n.scrollTop += r.top - o.top - n.clientHeight / 2;
    }
    const r = range.getBoundingClientRect(), view = box.getBoundingClientRect();
    const bottom = Math.min(view.bottom, (window.visualViewport?.height || innerHeight)); // over tastaturet
    box.scrollTop += r.top + r.height / 2 - (view.top + bottom) / 2;
  }

  // Et svar kan være slået sammen med nabosvar eller være et andet forsøg på samme spørgsmål.
  const contains = (row, msg) => (row?.turn || [row?.msg]).some((m) => m === msg || (msg.id && m?.id === msg.id));
  function jump(hit) {
    if (hit.id !== S.activeChatId) return;
    const all = S.activeChat.messages, list = $('chat-messages');
    const i = hit.message_id ? all.findIndex((m) => m.id === hit.message_id) : hit.message_index;
    const msg = all[i];
    if (!msg) return;
    // Træffet kan stå i en udskrift, som endnu ikke er hentet.
    if (msg.light) { window.__full().then((ok) => { if (ok && !msg.light) jump(hit); }).catch(() => {}); return; }
    const locate = () => [...list.children].find((r) => contains(r.__row, msg));
    if (!locate()) {
      const of = msg.alt_of || all.slice(0, i + 1).findLast((m) => m.role === 'user' && !m.alt_of)?.id;
      if (of && all.some((m) => m.alt_of === of)) window.__actions?.choose(of, msg.alt || '');
      window.__showOlder(msg);
    }
    // Vent til siden og telefonens menu har fået deres størrelse.
    requestAnimationFrame(() => requestAnimationFrame(() => {
      if (hit.id !== S.activeChatId) return;
      const row = locate();
      if (!row) return;
      const [a, b] = hit.marks?.[0] || [];
      const word = b ? Array.from(hit.snippet).slice(a, b).join('') : '';
      const first = () => scan(row, word)[0];
      const range = first();
      if (range) reveal(range, list, first);
      else {
        window.__story.letGo();
        list.scrollTop += row.getBoundingClientRect().top - list.getBoundingClientRect().top - list.clientHeight / 3;
      }
      const mark = range?.startContainer.parentElement?.closest('p, li, pre, td, .msg-bubble') || row.querySelector('.msg-bubble') || row;
      mark.classList.add('flash');
      setTimeout(() => mark.classList.remove('flash'), 2000);
    }));
  }

  function search() {
    if (input.value.trim()) window.__full().then((ok) => { if (ok) search(); }).catch(() => {}); // udskrifterne skal også kunne findes
    if (input.value.trim() && box.querySelector('.older-btn')) window.__showOlder();
    found = scan();
    // Begynd med det nederste træf, man kan se, eller det nærmeste ovenover.
    const bottom = box.getBoundingClientRect().bottom;
    at = -1;
    found.forEach((r, i) => { const y = r.getBoundingClientRect(); if (y.height && y.top < bottom) at = i; });
    if (at < 0 && found.length) at = 0;
    paint();
    show();
  }
  // Kommer der nyt i samtalen, tælles der igen, men siden rulles ikke.
  function again() {
    if (!bar) return;
    const now = found[at], was = now && { node: now.startContainer, off: now.startOffset };
    found = scan();
    let i = was ? found.findIndex((r) => r.startContainer === was.node && r.startOffset === was.off) : -1;
    if (i < 0) i = Math.min(Math.max(at, 0), found.length - 1);
    at = i;
    paint();
  }
  // Skrives der hele tiden, tælles der stadig med faste mellemrum.
  const soon = () => { timer ||= setTimeout(() => { timer = 0; again(); }, 300); };
  function step(by) {
    if (!found.length) return;
    at = (at + by + found.length) % found.length;
    paint();
    show();
  }

  // Telefonen: bjælken dækker knapperne øverst. Computeren: øverst til højre i samtalen.
  function place() {
    if (!bar) return;
    const r = box.getBoundingClientRect();
    bar.style.top = phone.matches ? '' : `${r.top + 8}px`;
    bar.style.right = phone.matches ? '' : `${innerWidth - r.right + 16}px`;
    if (!marks) paint();
  }

  const openable = () => S.activeChatId && $('view-chat').classList.contains('active') && !$('app-shell').classList.contains('hidden');

  function open(query) {
    if (!openable()) return;
    if (!bar) {
      box = $('chat-messages');
      chat = S.activeChatId;
      bar = document.createElement('div');
      bar.className = 'fd-bar';
      bar.setAttribute('role', 'search');
      bar.innerHTML = `<input type="search" placeholder="Find i samtalen" aria-label="Find i samtalen" enterkeyhint="search" autocomplete="off" autocapitalize="off" spellcheck="false">
        <span class="fd-count" role="status"></span>
        <button type="button" data-step="-1" aria-label="Forrige">${ICON('<path d="m7 14 5-5 5 5"/>')}</button>
        <button type="button" data-step="1" aria-label="Næste">${ICON('<path d="m7 10 5 5 5-5"/>')}</button>
        <button type="button" data-close aria-label="Luk">${ICON('<path d="m6.5 6.5 11 11M17.5 6.5l-11 11"/>')}</button>`;
      input = bar.querySelector('input');
      count = bar.querySelector('.fd-count');
      // Knapperne må ikke tage fokus, så tastaturet bliver stående.
      bar.addEventListener('pointerdown', (e) => { if (e.target.closest('button')) e.preventDefault(); });
      bar.addEventListener('click', (e) => {
        const b = e.target.closest('button');
        if (b?.dataset.step) step(Number(b.dataset.step));
        else if (b) close();
      });
      input.addEventListener('input', search);
      input.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' && !e.isComposing) { e.preventDefault(); step(e.shiftKey ? -1 : 1); }
      });
      document.body.append(bar);
      box.classList.add('fd-on');
      if (!marks) { layer = document.createElement('div'); layer.className = 'fd-layer'; document.body.append(layer); box.addEventListener('scroll', place, { passive: true }); }
      watch = new MutationObserver(soon);
      watch.observe(box, { childList: true, subtree: true, characterData: true });
      window.addEventListener('resize', place);
      // Skifter man samtale eller side, lukker bjælken.
      tick = setInterval(() => { if (!openable() || S.activeChatId !== chat) close(); }, 250);
      place();
    }
    if (typeof query === 'string') input.value = query;
    input.focus({ preventScroll: true });
    input.select();
    search();
  }
  function close() {
    if (!bar) return;
    clearTimeout(timer);
    timer = 0;
    clearInterval(tick);
    watch.disconnect();
    window.removeEventListener('resize', place);
    box.removeEventListener('scroll', place);
    bar.remove();
    box.classList.remove('fd-on');
    layer?.remove();
    CSS.highlights?.delete('aihub-find');
    CSS.highlights?.delete('aihub-find-now');
    bar = null;
    found = [];
  }

  window.addEventListener('keydown', (e) => {
    if ((e.ctrlKey || e.metaKey) && !e.shiftKey && !e.altKey && e.key.toLowerCase() === 'f' && openable() && !document.querySelector('dialog[open], .find:not(.hidden)')) {
      if (bar) { close(); return; } // Andet tryk går til browserens egen søgning.
      e.preventDefault();
      open();
    }
    else if (e.key === 'Escape' && bar) { e.preventDefault(); e.stopPropagation(); close(); }
  }, true);

  async function inChat(id) {
    if (S.activeChatId !== id) await window.__openChat(id);
    if (S.activeChatId === id) open();
  }
  window.__find = { open, close, jump, contains, inChat };
})();
