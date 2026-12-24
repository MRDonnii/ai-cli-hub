// Forhåndsvisning af billeder, diagrammer, sider og dokumenter i samtalen. Den store visning ligger i viewer.js.
(() => {
  const EXT = '(?:png|jpe?g|gif|webp|avif|svg|html?|pdf|mmd|mermaid)';
  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const fileUrl = (f) => `/api/media/file?path=${encodeURIComponent(f.path)}&v=${f.mtime}`;
  // Som billede skal en tegning sige, hvad den er. Det udelades tit, når den er skrevet til en side.
  const dataSvg = (svg) => `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg.replace(/<svg(?=[\s>])(?![^>]*\sxmlns=)/, '<svg xmlns="http://www.w3.org/2000/svg"'))}`;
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
      if (lang === 'mermaid') out.push({ kind: 'diagram', code, name: 'Diagram' });
      else if ((lang === 'svg' || lang === 'xml' || !lang) && /^(<\?xml[^>]*>\s*)?<svg[\s>]/i.test(code)) out.push({ kind: 'diagram', code, name: 'Tegning' });
      else if (/^<!doctype html|^<html[\s>]/i.test(code) || (lang === 'html' && code.length > 200)) out.push({ kind: 'page', code, name: (code.match(/<title>([^<]{1,60})<\/title>/i) || [])[1] || 'Side' });
    }
    return out;
  }

  // Kun de nyeste huskes, så en side, der står åben længe, ikke vokser
  const trim = (map, most = 300) => { while (map.size > most) map.delete(map.keys().next().value); };

  // Diagrammer tegnes i en skjult, lukket ramme, en ny til hver tegning. Den kan hverken nå hubben, nettet eller de andre diagrammer.
  // Kun teksten med den færdige tegning kommer ud, og den må kun vises som billede: aldrig som indhold på siden.
  const RUM = "<meta http-equiv=\"Content-Security-Policy\" content=\"frame-src 'none'\">"; // så den lukkede ramme heller ikke kan skifte til en anden side
  const TEGN = `<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'"><body><script>
    onmessage = async ({ data: [program, code] }) => {
      const say = (svg) => parent.parent.postMessage({ svg }, '*');
      try {
        const s = document.createElement('script');
        s.text = program;
        document.head.append(s);
        mermaid.initialize({ startOnLoad: false, suppressErrorRendering: true, securityLevel: 'strict', theme: 'neutral', htmlLabels: false, flowchart: { htmlLabels: false } });
        say((await mermaid.render('d', code)).svg);
      } catch { say(''); }
    };</script>`;
  function drawIn(program, code) {
    const room = document.createElement('iframe');
    room.setAttribute('aria-hidden', 'true');
    room.style.cssText = 'position:fixed;right:100%;top:0;width:100vw;height:800px;border:0;visibility:hidden';
    room.srcdoc = RUM;
    let box = null, heard, timer;
    return new Promise((ok, fail) => {
      timer = setTimeout(() => fail(new Error('timeout')), 15000);
      heard = (e) => {
        if (!box || e.source !== box.contentWindow) return;
        const svg = e.data?.svg;
        if (typeof svg === 'string' && svg.length < 5e6 && /^<svg[\s>]/.test(svg)) ok(svg); else fail(new Error('diagram'));
      };
      window.addEventListener('message', heard);
      room.addEventListener('load', () => {
        box = room.contentDocument.createElement('iframe');
        box.setAttribute('sandbox', 'allow-scripts');
        box.style.cssText = 'width:100%;height:700px;border:0';
        box.srcdoc = TEGN;
        box.addEventListener('load', () => box.contentWindow.postMessage([program, code], '*'), { once: true });
        room.contentDocument.body.append(box);
      }, { once: true });
      document.body.append(room);
    }).finally(() => { clearTimeout(timer); window.removeEventListener('message', heard); room.remove(); });
  }

  // Tegneprogrammet hentes først, når der er et diagram at vise. Går det galt, prøves der igen efter lidt.
  const PROGRAM = '/static-ext/mermaid.js?v=11.17.2'; // ny udgave, ny adresse: browseren husker ellers den gamle fil et døgn
  let program = null, drawing = false;
  const drawn = new Map(), queue = [];
  const getProgram = () => program ||= fetch(PROGRAM, { signal: AbortSignal.timeout(20000) }).then((r) => (r.ok ? r.text() : Promise.reject(new Error('Diagramtegneren kunne ikke hentes'))))
    .catch((e) => { setTimeout(() => { program = null; }, 15000); throw e; });
  // Ét diagram ad gangen, og det sidst ønskede først: det er det, man ser på.
  async function work() {
    if (drawing) return;
    drawing = true;
    for (let job; (job = queue.pop());) await getProgram().then((p) => drawIn(p, job.code)).then(job.ok, job.fail);
    drawing = false;
  }
  function mermaidSvg(code) {
    if (drawn.has(code)) return drawn.get(code);
    const job = new Promise((ok, fail) => queue.push({ code, ok, fail }));
    job.catch(() => drawn.delete(code));
    drawn.set(code, job);
    trim(drawn, 200);
    queueMicrotask(work);
    return job;
  }
  // Et billede skal have en størrelse i pixels, ellers bliver det tegnet meget småt.
  function sized(svg) {
    const tag = svg.match(/<svg[^>]*>/)?.[0];
    const box = tag?.match(/viewBox="[\d.-]+[ ,]+[\d.-]+[ ,]+([\d.]+)[ ,]+([\d.]+)"/);
    if (!box || /\sheight="[\d.]+(px)?"/.test(tag)) return svg;
    return svg.replace(tag, tag.replace(/\s(width|height)="[^"]*"/g, '').replace('<svg', `<svg width="${box[1]}" height="${box[2]}"`));
  }
  const source = async (item) => {
    if (item.code != null) return item.code;
    const r = await fetch(item.url);
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    return r.text();
  };
  window.__media = { CSP, dataSvg, mermaidSvg, sized, source };

  // Målene huskes, så pladsen kan holdes fri næste gang, før billedet er hentet.
  let dims = {};
  try { dims = JSON.parse(localStorage.getItem('aihub_dims') || '{}'); } catch {}
  function remember(key, w, h) {
    delete dims[key];
    dims[key] = [Math.round(w), Math.round(h)];
    dims = Object.fromEntries(Object.entries(dims).slice(-200));
    try { localStorage.setItem('aihub_dims', JSON.stringify(dims)); } catch {}
  }

  const hash = (s) => { let h = 0; for (let i = 0; i < s.length; i += 1) h = (Math.imul(h, 31) + s.charCodeAt(i)) | 0; return `${s.length}.${h >>> 0}`; };
  const base = (p) => String(p).split('/').pop();
  // En fil eller en kodeblok, som visningen vil have den.
  function entry(f) {
    if (f.code != null) return { ...f, kind: { html: 'page', svg: 'diagram', mermaid: 'diagram' }[f.kind] || f.kind, key: `kode:${hash(f.code)}`, url: '' };
    const e = (base(f.name || f.path).match(/\.([a-z0-9]+)$/i)?.[1] || '').toLowerCase();
    const kind = /^(png|jpe?g|gif|webp|avif)$/.test(e) ? 'image' : /^(svg|mmd|mermaid)$/.test(e) ? 'diagram' : /^(html?|pdf)$/.test(e) ? 'page' : 'text';
    return { kind, name: f.name || base(f.path), path: f.path, url: f.pending ? '' : fileUrl(f), key: f.path, w: f.w, h: f.h, pending: f.pending };
  }

  const lists = new Map();
  window.__mediaStrip = (m, cwd) => {
    const text = String(m.content || '');
    const fromTools = (m.tools || []).map((t) => t.input || '').concat((m.steps || []).map((s) => s.detail || '')).join('\n');
    const prose = text.replace(/```[\s\S]*?```/g, ' ');
    const names = m.role === 'assistant' ? namesIn(`${prose}\n${fromTools}`).slice(0, 30) : [];
    const blocks = m.role === 'assistant' ? blocksIn(text) : [];
    const files = m.media || [];
    if (!names.length && !blocks.length && !files.length) return '';
    const key = `${m.id || ''}:${text.length}:${names.length}:${blocks.length}:${files.length}:${cwd || ''}`;
    const had = lists.get(key) || { names, blocks, files, cwd: cwd || '', items: null, job: null };
    lists.delete(key); // de sidst brugte ligger bagest og bliver
    lists.set(key, had);
    return `<div class="media-strip" data-media="${esc(key)}"></div>`;
  };

  function merge(list, resolved) {
    const seen = new Map();
    for (const f of [...list.files, ...list.names.map((n) => resolved[n]).filter(Boolean)]) seen.set(f.path, { ...seen.get(f.path), ...f });
    return [...list.blocks, ...seen.values()].slice(0, 24).map(entry);
  }

  // Indtil serveren har svaret, holdes pladsen fri til det, der ser ud til at komme.
  function guess(list) {
    const have = new Set(list.files.map((f) => base(f.path)));
    const extra = list.names.filter((n) => !have.has(base(n)) && have.add(base(n))).map((n) => ({ path: n, pending: true }));
    return [...list.blocks, ...list.files, ...extra].slice(0, 24).map(entry);
  }

  async function collect(list) {
    let resolved = {};
    if (list.names.length) {
      const r = await fetch('/api/media/resolve', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ names: list.names, cwd: list.cwd }) });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      resolved = (await r.json()).files || {};
    }
    return merge(list, resolved);
  }

  const FILE_ICON = '<svg aria-hidden="true" viewBox="0 0 24 24" width="24" height="24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M7 3.5h7l4 4V20.5H7zM14 3.5V8h4M9.5 12.5h6M9.5 16h6"/></svg>';

  function button(cls, item, label) {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = cls;
    b.dataset.vw = item.key;
    b.setAttribute('aria-label', label);
    b.title = window.__raa(item.path || item.name);
    b.disabled = !!item.pending;
    return b;
  }

  // el er rullefeltet: så tegnes et diagram først, når det er ved at komme til syne.
  function tile(item, single, el) {
    const b = button(`media-thumb ${item.kind}`, item, `Vis ${item.name}`);
    const pic = document.createElement('span');
    pic.className = 'media-pic';
    b.append(pic);
    const shape = (w, h) => {
      if (!single) return;
      const r = Math.min(3, Math.max(0.45, w / h));
      const natural = item.kind === 'image' ? Math.max(w, 160) : 560;
      b.style.aspectRatio = r;
      b.style.width = `min(100%, ${Math.round(Math.min(420 * r, natural))}px)`;
    };
    const known = item.w ? [item.w, item.h] : dims[item.key];
    shape(...(known || [4, 3]));
    if (item.pending) return b;
    const img = document.createElement('img');
    img.alt = window.__raa(item.name);
    img.draggable = false;
    img.addEventListener('load', () => {
      b.classList.add('ready');
      if (!img.naturalWidth) return;
      remember(item.key, img.naturalWidth, img.naturalHeight);
      if (single) keepEnd(b, () => shape(img.naturalWidth, img.naturalHeight));
    });
    const broken = async () => {
      b.classList.add('broken', 'ready');
      pic.innerHTML = `${FILE_ICON}<span>Kunne ikke vises</span>`;
      // Kan et diagram ikke tegnes, vises koden i stedet.
      const code = item.kind === 'diagram' && await source(item).catch(() => '');
      if (code) pic.append(Object.assign(document.createElement('pre'), { textContent: code.slice(0, 2000) }));
    };
    img.addEventListener('error', broken);
    pic.append(img);
    if (item.kind === 'image') img.src = item.url;
    else {
      const draw = () => source(item).then((code) => (code.trim().startsWith('<') ? sized(code) : mermaidSvg(code.trim()).then(sized))).then((svg) => { img.src = dataSvg(svg); }).catch(broken);
      if (el && !drawn.has(item.code) && !/^</.test(item.code)) new IntersectionObserver((hits, me) => { if (hits.some((x) => x.isIntersecting)) { me.disconnect(); draw(); } }, { root: el, rootMargin: '1200px 0px' }).observe(b); else draw();
    }
    return b;
  }

  function frame(item) {
    const f = document.createElement('iframe');
    f.setAttribute('sandbox', '');
    f.tabIndex = -1;
    f.loading = 'lazy';
    f.title = window.__raa(item.name);
    if (item.code) f.srcdoc = CSP + item.code; else f.src = item.url;
    return f;
  }

  function card(item) {
    const pdf = /\.pdf$/i.test(item.path || '');
    const type = pdf ? 'Dokument · PDF' : item.kind === 'page' ? 'Side · HTML' : 'Dokument';
    const b = button('media-card', item, `Åbn ${item.name}`);
    b.innerHTML = `<span class="media-pic">${FILE_ICON}</span><span class="media-info"><b data-raa>${esc(item.name.replace(/\.(html?|pdf)$/i, ''))}</b><span>${type}</span></span><span class="media-open">Åbn</span>`;
    if (item.kind === 'page' && !pdf && !item.pending) {
      // Siden vises i lille udgave uden scripts.
      b.firstChild.replaceChildren(frame(item));
    }
    return b;
  }

  // Til galleriet: et lille billede af én ting, og den store visning af hele listen.
  window.__media.thumb = (f, open) => {
    const item = entry(f), page = item.kind === 'page', b = page ? button('media-thumb page', item, item.name) : tile(item);
    if (page) { b.innerHTML = '<span class="media-pic"></span>'; b.firstChild.append(frame(item)); }
    b.addEventListener('click', open);
    return b;
  };
  window.__media.view = (list, index, el) => window.__viewPictures(list.map(entry), index, el);

  function render(el, items) {
    const pics = items.filter((i) => i.kind === 'image' || i.kind === 'diagram');
    const docs = items.filter((i) => !pics.includes(i));
    const all = [...pics, ...docs];
    const show = (item, from) => window.__viewPictures(all, all.indexOf(item), from);
    const out = [];
    if (pics.length) {
      const grid = document.createElement('div');
      grid.className = `media-grid n${Math.min(pics.length, 4)}`;
      pics.slice(0, 4).forEach((item, i) => {
        const b = tile(item, pics.length === 1, el.closest('#chat-messages'));
        if (i === 3 && pics.length > 4) {
          b.insertAdjacentHTML('beforeend', `<span class="media-more">+${pics.length - 4}</span>`);
          b.setAttribute('aria-label', `Vis ${item.name} og ${pics.length - 4} mere`);
        }
        b.addEventListener('click', () => show(item, b));
        grid.append(b);
      });
      out.push(grid);
    }
    for (const item of docs) {
      const b = card(item);
      b.addEventListener('click', () => show(item, b));
      out.push(b);
    }
    el.replaceChildren(...out);
  }

  // Vokser samtalen, mens man står nederst, bliver man stående nederst. Læser man længere oppe, flytter teksten sig ikke.
  const keepEnd = (name, work) => { if (window.__story) window.__story.calmly(name, work); else work(); };

  function fill(el) {
    el.dataset.filled = '1';
    const list = lists.get(el.dataset.media);
    if (!list) return;
    if (list.items) return render(el, list.items);
    render(el, guess(list));
    list.job ||= collect(list);
    list.job.then((items) => {
      list.items = items;
      // Siden tegnes tit om. Kun den række, der stadig vises, fyldes ud.
      keepEnd(el, () => { if (el.isConnected) render(el, items); });
    }).catch(() => {
      list.job = null;
      keepEnd(el, () => { if (el.isConnected) render(el, merge(list, {})); });
    });
  }

  let waiting = 0;
  function scan() {
    waiting = 0;
    const fresh = () => document.querySelectorAll('.media-strip:not([data-filled])');
    if (fresh().length) keepEnd('media', () => fresh().forEach(fill));
    // Brugerens egne billeder skal også kunne åbnes med tastaturet.
    document.querySelectorAll('img[data-pic]:not([tabindex])').forEach((i) => { i.tabIndex = 0; i.setAttribute('role', 'button'); });
    trim(lists);
  }
  // Mens et svar skrives, ændrer siden sig hele tiden. Én gang pr. billede er nok
  new MutationObserver(() => { waiting ||= requestAnimationFrame(scan); }).observe(document.body, { childList: true, subtree: true });
  document.addEventListener('keydown', (e) => { if (e.key === 'Enter' && e.target.matches?.('img[data-pic]')) e.target.click(); });
  scan();
})();
