// Forhåndsvisning af billeder, diagrammer og sider i svarene, og den store visning.
(() => {
  const EXT = '(?:png|jpe?g|gif|webp|avif|svg|html?|pdf|mmd|mermaid)';
  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const fileUrl = (f) => `/api/media/file?path=${encodeURIComponent(f.path)}&v=${f.mtime}`;
  const dataSvg = (svg) => `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`;
  const CSP = `<meta http-equiv="Content-Security-Policy" content="default-src 'none'; connect-src 'none'; form-action 'none'; script-src 'unsafe-inline' https://cdn.jsdelivr.net https://cdnjs.cloudflare.com https://unpkg.com; style-src 'unsafe-inline' https://cdn.jsdelivr.net https://cdnjs.cloudflare.com https://fonts.googleapis.com; font-src data: https://fonts.gstatic.com https://cdn.jsdelivr.net https://cdnjs.cloudflare.com; img-src data: blob: https://cdn.jsdelivr.net; media-src data: blob:">`;

  // Filnavne, der nævnes i et svar: i `kode`, som mål for et link eller frit i teksten.
  function namesIn(text) {
    const found = [];
    const add = (raw) => { const n = raw.replace(/^file:\/\//, ''); if (n && !/^[a-z]+:\/\//i.test(n) && !found.includes(n)) found.push(n); };
    for (const m of text.matchAll(new RegExp('`([^`\\n]+?\\.' + EXT + ')`', 'gi'))) add(m[1]);
    for (const m of text.matchAll(new RegExp('\\]\\(<?([^)>\\n]+?\\.' + EXT + ')>?\\)', 'gi'))) add(m[1]);
    for (const m of text.matchAll(new RegExp('(?<![\\w/.:~-])((?:~\\/|\\/|\\.\\/)?[\\p{L}\\p{N}_.@+-]+(?:\\/[\\p{L}\\p{N}_.@+-]+)*\\.' + EXT + ')(?![\\w/])', 'giu'))) add(m[1]);
    return found;
  }

  function blocksIn(text) {
    const out = [];
    for (const m of text.matchAll(/```([a-zA-Z0-9_-]*)[^\n]*\n([\s\S]*?)```/g)) {
      const lang = m[1].toLowerCase(), code = m[2].trim();
      if (lang === 'mermaid') out.push({ kind: 'mermaid', code, name: 'Diagram' });
      else if ((lang === 'svg' || lang === 'xml' || !lang) && /^(<\?xml[^>]*>\s*)?<svg[\s>]/i.test(code)) out.push({ kind: 'svg', code, name: 'Tegning' });
      else if (/^<!doctype html|^<html[\s>]/i.test(code) || (lang === 'html' && code.length > 200)) out.push({ kind: 'html', code, name: (code.match(/<title>([^<]{1,60})<\/title>/i) || [])[1] || 'Side' });
    }
    return out;
  }

  // Et tegneprogram til diagrammer hentes først, når der er et diagram at vise.
  let mermaidReady = null, mermaidNo = 0;
  const drawn = new Map();
  function mermaidSvg(code) {
    if (drawn.has(code)) return drawn.get(code);
    mermaidReady ||= new Promise((ok, fail) => {
      const s = document.createElement('script');
      s.src = '/static-ext/mermaid.js';
      s.onload = () => { window.mermaid.initialize({ startOnLoad: false, securityLevel: 'strict', theme: 'neutral', htmlLabels: false, flowchart: { htmlLabels: false } }); ok(window.mermaid); };
      s.onerror = () => { mermaidReady = null; drawn.clear(); fail(new Error('Diagramtegneren kunne ikke hentes')); };
      document.head.append(s);
    });
    const job = mermaidReady.then(async (mm) => {
      const id = `mm${++mermaidNo}`;
      try { return (await mm.render(id, code)).svg; } finally { document.getElementById(`d${id}`)?.remove(); }
    });
    drawn.set(code, job);
    return job;
  }
  // Et billede skal have en størrelse i pixels, ellers bliver det tegnet meget småt.
  const sized = (svg) => svg.replace(/<svg([^>]*?)\swidth="100%"/, (all, a) => {
    const box = svg.match(/viewBox="[\d.-]+ [\d.-]+ ([\d.]+) ([\d.]+)"/);
    return box ? `<svg${a} width="${box[1]}" height="${box[2]}"` : all;
  });

  const lists = new Map();
  let listNo = 0;
  window.__mediaStrip = (m, cwd) => {
    const text = String(m.content || '');
    const fromTools = (m.tools || []).map((t) => t.input || '').concat((m.steps || []).map((s) => s.detail || '')).join('\n');
    const prose = text.replace(/```[\s\S]*?```/g, ' ');
    const names = m.role === 'assistant' ? namesIn(`${prose}\n${fromTools}`).slice(0, 30) : [];
    const blocks = m.role === 'assistant' ? blocksIn(text) : [];
    const files = m.media || [];
    if (!names.length && !blocks.length && !files.length) return '';
    const key = `${m.id || ''}:${text.length}:${names.length}:${blocks.length}:${files.length}:${cwd || ''}`;
    if (!lists.has(key)) lists.set(key, { id: ++listNo, names, blocks, files, cwd: cwd || '', items: null });
    return `<div class="media-strip" data-media="${esc(key)}"></div>`;
  };

  async function collect(list) {
    let resolved = {};
    if (list.names.length) {
      const r = await fetch('/api/media/resolve', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ names: list.names, cwd: list.cwd }) });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      resolved = (await r.json()).files || {};
    }
    const seen = new Set(), items = [];
    for (const f of [...list.files, ...list.names.map((n) => resolved[n]).filter(Boolean)]) {
      if (!seen.has(f.path)) { seen.add(f.path); items.push(f); }
    }
    return [...list.blocks, ...items].slice(0, 24);
  }

  function thumb(item, open) {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'media-thumb';
    b.title = item.path || item.name;
    b.innerHTML = `<span class="media-pic"></span><span class="media-name">${esc(item.name)}</span>`;
    const pic = b.firstChild;
    const img = (src, fit) => { const i = document.createElement('img'); i.loading = 'lazy'; i.alt = item.name; i.src = src; pic.classList.toggle('fit', !!fit); pic.replaceChildren(i); };
    const icon = (c) => { pic.innerHTML = `<span class="media-icon">${c}</span>`; };
    if (item.kind === 'image') img(fileUrl(item));
    else if (item.kind === 'svg') img(item.code ? dataSvg(item.code) : fileUrl(item), true);
    else if (item.kind === 'html') {
      const f = document.createElement('iframe');
      f.setAttribute('sandbox', ''); f.setAttribute('tabindex', '-1'); f.loading = 'lazy'; f.title = item.name;
      if (item.code) f.srcdoc = CSP + item.code; else f.src = fileUrl(item);
      pic.replaceChildren(f);
    } else if (item.kind === 'mermaid') {
      icon('◇');
      source(item).then(mermaidSvg).then((svg) => img(dataSvg(sized(svg)), true)).catch(() => icon('⚠'));
    } else icon('📄');
    b.addEventListener('click', open);
    return b;
  }

  const source = async (item) => item.code ?? (await fetch(fileUrl(item))).text();

  function view(items, start) {
    let at = start, code = false;
    const d = document.createElement('dialog');
    d.className = 'media-view';
    d.innerHTML = '<div class="media-bar"><button type="button" data-a="prev" aria-label="Forrige">‹</button><button type="button" data-a="next" aria-label="Næste">›</button><b></b>'
      + '<button type="button" data-a="code">Vis kode</button><a data-a="get">Hent</a><button type="button" data-a="close" aria-label="Luk">✕</button></div><div class="media-stage"></div>';
    const q = (a) => d.querySelector(`[data-a="${a}"]`), stage = d.querySelector('.media-stage');
    async function show() {
      const item = items[at], mine = at;
      d.querySelector('b').textContent = `${item.name}${items.length > 1 ? `  ·  ${at + 1}/${items.length}` : ''}`;
      q('prev').hidden = q('next').hidden = items.length < 2;
      q('code').hidden = !['svg', 'html', 'mermaid'].includes(item.kind);
      q('code').textContent = code ? 'Vis resultat' : 'Vis kode';
      const get = q('get');
      get.hidden = false;
      if (item.path) { get.href = `${fileUrl(item)}&download=true`; get.download = item.name; }
      else {
        const type = { svg: 'image/svg+xml', html: 'text/html', mermaid: 'text/plain' }[item.kind];
        get.href = URL.createObjectURL(new Blob([item.code], { type }));
        get.download = `${item.name}.${{ svg: 'svg', html: 'html', mermaid: 'mmd' }[item.kind]}`;
      }
      const put = (el) => { if (mine === at) stage.replaceChildren(el); };
      const make = (tag, props) => Object.assign(document.createElement(tag), props);
      const picture = (src, vector) => {
        const i = make('img', { src, alt: item.name, className: vector ? 'vector' : '' });
        if (!vector) i.addEventListener('click', () => i.classList.toggle('zoomed'));
        return i;
      };
      stage.replaceChildren();
      try {
        if (code && !q('code').hidden) put(make('pre', { textContent: await source(item) }));
        else if (item.kind === 'image') put(picture(fileUrl(item)));
        else if (item.kind === 'svg') put(picture(item.code ? dataSvg(item.code) : fileUrl(item), true));
        else if (item.kind === 'mermaid') put(picture(dataSvg(await mermaidSvg(await source(item))), true));
        else {
          const f = make('iframe', { title: item.name });
          if (item.kind === 'html') f.setAttribute('sandbox', 'allow-scripts');
          if (item.code) f.srcdoc = CSP + item.code; else f.src = fileUrl(item);
          put(f);
        }
      } catch (err) {
        put(make('pre', { textContent: `Kunne ikke vises: ${err.message || err}\n\n${item.code || ''}` }));
      }
    }
    const step = (n) => { at = (at + n + items.length) % items.length; code = false; show(); };
    q('prev').addEventListener('click', () => step(-1));
    q('next').addEventListener('click', () => step(1));
    q('code').addEventListener('click', () => { code = !code; show(); });
    q('close').addEventListener('click', () => d.close());
    // Lyttes på hele siden: skjules knappen med fokus, når tastetryk ellers ikke frem til visningen.
    const keys = (e) => { if (items.length > 1 && e.key === 'ArrowLeft') step(-1); if (items.length > 1 && e.key === 'ArrowRight') step(1); };
    document.addEventListener('keydown', keys);
    d.addEventListener('close', () => { document.removeEventListener('keydown', keys); d.remove(); });
    stage.addEventListener('click', (e) => { if (e.target === stage) d.close(); });
    document.body.append(d);
    d.showModal();
    show();
  }

  async function fill(el) {
    el.dataset.filled = '1';
    const list = lists.get(el.dataset.media);
    if (!list) return;
    try {
      list.items ||= collect(list);
      const items = await list.items;
      // Siden tegnes tit om. Kun den række, der stadig vises, fyldes ud.
      if (!el.isConnected) return;
      el.replaceChildren(...items.map((item, i) => thumb(item, () => view(items, i))));
    } catch {
      list.items = null;
    }
  }
  const scan = () => document.querySelectorAll('.media-strip:not([data-filled])').forEach(fill);
  new MutationObserver(scan).observe(document.body, { childList: true, subtree: true });
  scan();

  // Vedhæftede billeder åbnes i samme visning.
  window.__openLightbox = (url) => {
    const name = decodeURIComponent(url.split('?')[0].split('/').pop() || 'Billede');
    const d = document.createElement('dialog');
    d.className = 'media-view';
    d.innerHTML = `<div class="media-bar"><b>${esc(name)}</b><a href="${esc(url)}" download="${esc(name)}">Hent</a><button type="button" aria-label="Luk">✕</button></div><div class="media-stage"><img src="${esc(url)}" alt="${esc(name)}"></div>`;
    d.querySelector('button').addEventListener('click', () => d.close());
    d.querySelector('img').addEventListener('click', (e) => e.target.classList.toggle('zoomed'));
    d.addEventListener('close', () => d.remove());
    document.body.append(d);
    d.showModal();
  };
})();
