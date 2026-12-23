// Kodeblokke og tabeller i svar: hovedet, foldning af lange blokke, ombrydning, hent som fil og kopiering. Farverne kommer fra highlight.js.
(() => {
  const S = window.__story, H = window.__highlight;
  const root = document.documentElement;
  const ICON = {
    wrap: S.svg('<path d="M4 6.500h16M4 12h13a3 3 0 0 1 0 6h-4M4 17.500h4.500M15 15.500 12.700 18l2.300 2.500"/>'),
    hent: S.svg('<path d="M12 4.500v10.500M7.500 11l4.500 4.500 4.500-4.500M5 19.500h14"/>'),
  };
  // Koden ligger i stykker. En telefon viser det første, når blokken er foldet, og en computer de to første.
  const SIZE = [24, 16, 60];
  const size = (i) => SIZE[Math.min(i, 2)];
  const attr = (s) => H.esc(s).replace(/"/g, '&quot;');
  const nr = (n) => n.toLocaleString('da-DK');

  let wrapped = false;
  try { wrapped = localStorage.getItem('aihub_kode_ombryd') === '1'; } catch {}
  root.classList.toggle('code-wrapped', wrapped);

  // "python", "js:app/main.js", "ts title="x.ts"" eller bare et filnavn.
  const PATH = /^(?:[\w.@~-]*\/)*[\w@.-]*\.[A-Za-z]\w{0,7}$|^(?:.*\/)?(?:Dockerfile|Makefile)$/;
  function read(info) {
    const text = info.trim();
    const named = /(?:title|file|filename|name)=["']?([^"'}\s]+)/i.exec(text)?.[1];
    const [one = '', two = ''] = text.split(/\s+/);
    const [lang, after] = /^([\w+#-]+):(.+)$/.exec(one)?.slice(1) || [one.replace(/\{.*$/, ''), ''];
    const file = [named, after, two, H.find(lang) ? '' : lang].find((f) => f && PATH.test(f)) || '';
    const word = file === lang ? '' : lang;
    const id = H.find(word) || H.ofFile(file) || (text ? '' : 'txt');
    return { id, file, label: file.split('/').pop() || H.info(id)?.[0] || word || 'Tekst' };
  }
  // Et fornuftigt navn: det, der er skrevet i hovedet, ellers en sti i den første linje, ellers efter sproget.
  function nameOf(wrap, code) {
    if (wrap.dataset.f) return wrap.dataset.f.split('/').pop();
    const lead = code.slice(0, 400).split('\n').slice(0, 2).map((l) => /^\s*(?:#|\/\/|--|;|\/\*|<!--)\s*(?:fil(?:e(?:name)?)?:\s*)?(\S+)\s*(?:\*\/|-->)?\s*$/i.exec(l)?.[1]).find((p) => p && PATH.test(p));
    if (lead) return lead.split('/').pop();
    const id = wrap.dataset.l, ext = H.info(id)?.[1];
    if (id === 'docker') return 'Dockerfile';
    if (id === 'env') return 'eksempel.env';
    return `${{ html: 'side', css: 'stil', scss: 'stil', json: 'data', yaml: 'data', csv: 'data', sh: 'script', diff: 'aendringer', svg: 'tegning', md: 'noter', txt: 'tekst', term: 'terminal' }[id] || 'kode'}.${ext || 'txt'}`;
  }

  const moreHtml = (n) => `<button type="button" class="code-more" data-code="fold"><span>Vis alle ${nr(n)} linjer</span><span>Vis færre</span></button>`;
  const lengthOf = (n) => (n > SIZE[0] + SIZE[1] ? ' long longer' : n > SIZE[0] ? ' long' : '');
  function block(info, code) {
    const asked = /^\s*spoerg\s*$/i.test(info) && window.__spoerg?.slot(code);
    if (asked) return asked;
    const { id, file, label } = read(info);
    const look = /^(html|svg|xml)$/.test(id) || /^\s*<(svg|!doctype html|html)[\s>]/i.test(code);
    const all = code.split('\n');
    const n = all.length - (all[all.length - 1] === '' ? 1 : 0);
    const st = {};
    let body = '';
    // Det skjulte får først farver, når det vises.
    for (let at = 0, i = 0; at < n; at += size(i), i += 1) {
      const part = all.slice(at, at + size(i)).join('\n') + (at + size(i) < all.length ? '\n' : '');
      body += i < 2 ? `<span class="hl">${H.lines(part, id, st)}</span>` : `<span class="hl" data-raw>${H.esc(part)}</span>`;
    }
    return `<div class="code-wrap${lengthOf(n)}" data-l="${attr(id)}"${file ? ` data-f="${attr(file)}"` : ''}><div class="code-head"><span${file ? ` title="${attr(file)}"` : ''}>${H.esc(label)}</span>`
      + `${look ? '<button type="button" class="code-copy" onclick="window.__previewCode(this)">Vis</button>' : ''}`
      + `<button type="button" class="code-copy ic" data-code="wrap" aria-pressed="${wrapped}" aria-label="Ombryd linjer" title="Ombryd linjer">${ICON.wrap}</button>`
      + `<button type="button" class="code-copy ic" data-code="save" aria-label="Hent som fil" title="Hent som fil">${ICON.hent}</button>`
      + `<button type="button" class="code-copy ic" data-copy-code aria-label="Kopiér kode" title="Kopiér kode">${S.COPY}</button></div>`
      + `<pre><code>${body}</code></pre>${n > SIZE[0] ? moreHtml(n) : ''}</div>`;
  }
  // Korte felter som "4,2 mm" brydes ikke, og lange klemmes ikke sammen til ét ord pr. linje. En bred tabel rulles i stedet.
  const td = (c, side) => {
    const n = c.replace(/<[^>]*>/g, '').length, cls = [n > 24 ? 'wide' : n > 14 ? '' : 'short', side].filter(Boolean).join(' ');
    return `<td${cls ? ` class="${cls}"` : ''}>${c}</td>`;
  };
  // side[n] er "num" (tal, til højre), "mid" eller tom for hver kolonne.
  const table = (head, rows, side = []) => `<div class="md-table"><div class="md-scroll"><table><thead><tr>${head.map((c, n) => `<th${side[n] ? ` class="${side[n]}"` : ''}>${c}</th>`).join('')}</tr></thead><tbody>${rows.map((r) => `<tr>${r.map((c, n) => td(c, side[n])).join('')}</tr>`).join('')}</tbody></table></div>`
    + `<button type="button" class="code-copy ic" data-copy-table aria-label="Kopiér tabel" title="Kopiér tabel">${S.COPY}</button></div>`;

  // --- Hegn (```) i en tekst ---
  // Det hegn, der står åbent til sidst i teksten, eller null.
  // open er det hegn, der allerede stod åbent før teksten.
  function fence(text, open = null) {
    for (const m of text.matchAll(/^[ \t]*(`{3,})([^`\n]*)$/gm)) {
      if (!open) open = { at: m.index, size: m[1].length }; else if (m[1].length >= open.size && !m[2].trim()) open = null;
    }
    return open;
  }
  // Begynder teksten med en kodeblok? end er stedet efter den, når den er lukket og teksten går videre.
  function starts(text) {
    const m = /^(`{3,})([^`\n]*)\n/.exec(text);
    if (!m) return null;
    const close = new RegExp(`^[ \\t]*${m[1]}\`*[ \\t]*(\\n|$)`, 'gm');
    close.lastIndex = m[0].length;
    const c = close.exec(text);
    return { info: m[2], from: m[0].length, closed: Boolean(c), to: c ? c.index : 0, end: c?.[1] ? close.lastIndex : 0 };
  }

  // Skriver i en blok, der er ved at blive til. Kun det sidste stykke tegnes om. paint(el, html) retter det, der er ændret.
  function writer(wrap) {
    const code = wrap.querySelector('code'), id = wrap.dataset.l;
    let start = 0, before = 0, i = 0, el = null, st = {}, shown = 0;
    code.replaceChildren();
    return (text, paint) => {
      for (;;) {
        if (!el) { el = document.createElement('span'); el.className = 'hl'; code.append(el); }
        let end = start, k = 0;
        for (let nl; k < size(i) && (nl = text.indexOf('\n', end)) >= 0; k += 1) end = nl + 1;
        const full = k === size(i), next = { ...st };
        paint(el, H.lines(full ? text.slice(start, end) : text.slice(start), id, next));
        if (!full) { shown = before + k + (text.length > end ? 1 : 0); break; }
        el.dataset.full = '';
        st = next; start = end; before += size(i); i += 1; el = null;
      }
      const cls = `code-wrap${lengthOf(shown)}`;
      if (wrap.className !== cls) wrap.className = cls;
      const more = wrap.querySelector('.code-more');
      if (!more && shown > SIZE[0]) wrap.insertAdjacentHTML('beforeend', moreHtml(shown));
      else if (more) { const t = `Vis alle ${nr(shown)} linjer`; if (more.firstChild.textContent !== t) more.firstChild.textContent = t; }
    };
  }

  // Farver på det, der har været foldet væk. Lange blokke tages lidt ad gangen.
  function color(wrap) {
    if (!wrap.querySelector('[data-raw]')) return;
    const parts = [...wrap.querySelectorAll('.hl')], st = {};
    let i = 0;
    const go = (until) => {
      while (i < parts.length && performance.now() < until) {
        const el = parts[i], html = H.lines(el.textContent, wrap.dataset.l, st);
        if (el.hasAttribute('data-raw')) { el.innerHTML = html; el.removeAttribute('data-raw'); el.dataset.full = ''; }
        i += 1;
      }
      if (i < parts.length && wrap.isConnected) requestAnimationFrame(() => go(performance.now() + 30));
    };
    go(performance.now() + 30);
  }
  // Når et svar bliver færdigt, tegnes det forfra. De blokke, man har foldet ud, skal blive ved med at være det.
  function keep(el) {
    const open = [...el.querySelectorAll('.code-wrap[data-open] code')].map((c) => c.textContent.slice(0, 400));
    return () => {
      if (open.length) for (const c of el.querySelectorAll('.code-wrap:not([data-open]) code')) if (open.includes(c.textContent.slice(0, 400))) { const w = c.closest('.code-wrap'); w.dataset.open = ''; color(w); }
    };
  }

  // --- Knapper ---
  function save(wrap) {
    const text = wrap.querySelector('code').textContent, name = nameOf(wrap, text);
    const file = new File([text], name, { type: 'text/plain' });
    // På telefonen giver delemenuen valget "Gem i Arkiver".
    if (matchMedia('(pointer:coarse)').matches && navigator.canShare?.({ files: [file] })) { navigator.share({ files: [file] }).catch(() => {}); return; }
    const a = Object.assign(document.createElement('a'), { href: URL.createObjectURL(new Blob([text], { type: 'application/octet-stream' })), download: name });
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 30000);
  }
  async function copyTable(box) {
    const t = box.querySelector('table');
    const text = [...t.rows].map((r) => [...r.cells].map((c) => c.innerText.replace(/\s+/g, ' ').trim()).join('\t')).join('\n');
    // Både som rigtig tabel (til dokumenter) og med tabulatorer (til regneark).
    try {
      await navigator.clipboard.write([new ClipboardItem({ 'text/html': new Blob([t.outerHTML], { type: 'text/html' }), 'text/plain': new Blob([text], { type: 'text/plain' }) })]);
    } catch { await S.copyText(text); }
  }
  document.addEventListener('click', (e) => {
    const b = e.target.closest?.('[data-code]');
    if (!b) return;
    const wrap = b.closest('.code-wrap');
    if (b.dataset.code === 'save') save(wrap);
    else if (b.dataset.code === 'wrap') {
      wrapped = !wrapped;
      try { localStorage.setItem('aihub_kode_ombryd', wrapped ? '1' : '0'); } catch {}
      S.steady(wrap, () => {
        root.classList.toggle('code-wrapped', wrapped);
        document.querySelectorAll('[data-code="wrap"]').forEach((x) => x.setAttribute('aria-pressed', wrapped));
      });
      window.__markdown.forget();
    } else {
      S.steady(wrap, () => { if (wrap.toggleAttribute('data-open')) color(wrap); }, wrap.hasAttribute('data-open'));
    }
  });

  window.__code = { block, table, copyTable, fence, starts, writer, keep };
})();
