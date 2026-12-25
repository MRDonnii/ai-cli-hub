// Den store visning af billeder, diagrammer, sider og tekster: __viewPictures(liste, nr, fraElement).
(() => {
  const M = () => window.__media;
  const svg = (d) => `<svg aria-hidden="true" viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">${d}</svg>`;
  const ICON = {
    luk: '<path d="m6 6 12 12M18 6 6 18"/>',
    del: '<path d="M12 15V4M8 7.500 12 3.500l4 4M7 11H5.500v9h13v-9H17"/>',
    hent: '<path d="M12 4v11M7.500 11l4.500 4.500L16.500 11M5 20h14"/>',
    ind: '<circle cx="11" cy="11" r="6.500"/><path d="m20 20-4.200-4.200M8.500 11h5M11 8.500v5"/>',
    ud: '<circle cx="11" cy="11" r="6.500"/><path d="m20 20-4.200-4.200M8.500 11h5"/>',
    kopi: '<rect x="8.500" y="8.500" width="11" height="11" rx="2.500"/><path d="M15.500 8.500V7a2.500 2.500 0 0 0-2.500-2.500H7A2.500 2.500 0 0 0 4.500 7v6A2.500 2.500 0 0 0 7 15.500h1.500"/>',
    faerdig: '<path d="m5 12.500 4.500 4.500L19 7.500"/>',
    ny: '<path d="M13.500 5H19v5.500M19 5l-8 8M10 6H6.500A1.500 1.500 0 0 0 5 7.500v10A1.500 1.500 0 0 0 6.500 19h10a1.500 1.500 0 0 0 1.500-1.500V14"/>',
    kode: '<path d="m8.500 8-4 4 4 4M15.500 8l4 4-4 4"/>',
    venstre: '<path d="m14.500 6-6 6 6 6"/>',
    hoejre: '<path d="m9.500 6 6 6-6 6"/>',
    side: '<path d="M7 3.500h7l4 4V20.500H7zM14 3.500V8h4M9.500 12.500h6M9.500 16h6"/>',
  };
  const GAP = 24, EASE = 'cubic-bezier(.32,.72,0,1)';
  const calm = matchMedia('(prefers-reduced-motion:reduce)');
  const ms = () => (calm.matches ? 0 : 260);
  const clamp = (v, a, b) => Math.min(b, Math.max(a, v));
  const rubber = (v, lo, hi) => (v < lo ? lo + (v - lo) * 0.35 : v > hi ? hi + (v - hi) * 0.35 : v);
  const make = (tag, cls, props) => Object.assign(document.createElement(tag), cls ? { className: cls } : {}, props);
  const ext = (it) => (String(it.path || it.name || '').match(/\.([a-z0-9]+)$/i)?.[1] || '').toLowerCase();
  const picture = (it) => it.kind === 'image' || it.kind === 'diagram';

  // Adressen på selve tegningen. Diagrammer tegnes først, filer og kode behandles ens.
  async function pictureUrl(it) {
    if (it.kind !== 'diagram') return it.url;
    const code = String(it.code ?? await M().source(it)).trim();
    return M().dataSvg(code.startsWith('<') ? M().sized(code) : M().sized(await M().mermaidSvg(code)));
  }

  let open = false, ignorePop = false, popClose = null;
  window.addEventListener('popstate', (e) => {
    if (ignorePop) { ignorePop = false; e.stopImmediatePropagation(); return; }
    if (popClose) { e.stopImmediatePropagation(); popClose(true); }
  });

  window.__openLightbox = (url) => window.__viewPictures([{ url, name: decodeURIComponent(url.split('?')[0].split('/').pop() || 'Billede') }], 0, window.event?.target);

  window.__viewPictures = (list, index = 0, fromEl = null) => {
    const items = list.map((i) => ({ kind: 'image', name: 'Billede', ...i }));
    if (open || !items.length) return;
    open = true;
    let at = clamp(index, 0, items.length - 1), code = false, closing = false, file = null;
    const first = at, many = items.length > 1;
    const back = document.activeElement;

    const d = make('dialog', `vw${many ? ' many' : ''}`);
    const button = (a, label, icon) => `<button type="button" data-a="${a}" aria-label="${label}" title="${label}">${svg(ICON[icon])}</button>`;
    d.innerHTML = `<div class="vw-bg"></div><div class="vw-stage"><div class="vw-track"></div></div>
      <header class="vw-top">${button('luk', 'Luk', 'luk')}<div class="vw-title"><b></b><span></span></div>
        <div class="vw-acts">${button('kode', 'Vis kode', 'kode')}${button('ud', 'Zoom ud', 'ud')}${button('ind', 'Zoom ind', 'ind')}${button('kopi', 'Kopiér billede', 'kopi')}
        <a data-a="ny" target="_blank" rel="noopener noreferrer" aria-label="Åbn i ny fane" title="Åbn i ny fane">${svg(ICON.ny)}</a>
        ${button('del', 'Del', 'del')}<a data-a="hent" aria-label="Hent" title="Hent">${svg(ICON.hent)}</a></div></header>
      ${many ? button('forrige', 'Forrige', 'venstre') + button('naeste', 'Næste', 'hoejre') + '<nav class="vw-thumbs" aria-label="Alle"></nav>' : ''}`;
    const $ = (s) => d.querySelector(s), q = (a) => d.querySelector(`[data-a="${a}"]`);
    const stage = $('.vw-stage'), track = $('.vw-track'), bg = $('.vw-bg');
    const slides = new Map();
    const step = () => stage.clientWidth + GAP;
    let z = { s: 1, x: 0, y: 0 };
    const cur = () => slides.get(at);

    // ---------- Sider i visningen ----------
    function fit(sl) {
      if (!sl.img || !sl.nw) return;
      const w = sl.area.clientWidth, h = sl.area.clientHeight, it = sl.item;
      const k = Math.min(w / sl.nw, h / sl.nh, it.kind === 'diagram' ? 3 : 2);
      sl.w = sl.nw * k; sl.h = sl.nh * k;
      sl.max = Math.max(4, (sl.nw / sl.w) * 2);
      Object.assign(sl.img.style, { width: `${sl.w}px`, height: `${sl.h}px` });
    }

    function build(i) {
      const it = items[i], el = make('div', 'vw-slide'), area = make('div', 'vw-area');
      const sl = { item: it, el, area };
      el.append(area);
      el.style.transform = `translateX(${i * step()}px)`;
      track.append(el);
      load(sl);
      return sl;
    }

    async function load(sl, again) {
      const it = sl.item, area = sl.area, showCode = code && sl === slides.get(at);
      area.replaceChildren(); sl.img = null;
      const wait = make('div', 'vw-wait');
      wait.setAttribute('role', 'status'); wait.setAttribute('aria-label', 'Henter');
      area.append(wait);
      const fail = () => {
        const box = make('div', 'vw-fail');
        const again_ = make('button', '', { type: 'button', textContent: 'Prøv igen' });
        again_.addEventListener('click', () => load(sl, true));
        box.append(make('p', '', { textContent: `${picture(it) ? 'Billedet' : 'Filen'} kunne ikke hentes` }), again_);
        area.replaceChildren(box); sl.img = null;
      };
      const text = async () => { const pre = make('pre', 'vw-text', { textContent: await M().source(it), tabIndex: 0 }); area.replaceChildren(pre); };
      try {
        if (showCode || it.kind === 'text') {
          await text();
        } else if (it.kind === 'page') {
          const f = make('iframe', 'vw-page', { title: window.__raa(it.name) });
          // En PDF kan ikke vises i sandkasse. Alt andet må køre sine egne scripts, udskrive (Gem som PDF) og hente filer, men kan ikke nå hubben.
          if (it.code || ext(it) !== 'pdf') f.setAttribute('sandbox', 'allow-scripts allow-modals allow-downloads');
          f.addEventListener('load', () => wait.remove());
          if (it.code) f.srcdoc = M().CSP + it.code; else f.src = it.url;
          area.append(f);
        } else {
          const img = make('img', it.kind === 'diagram' ? 'vw-img vector' : 'vw-img', { alt: it.name, draggable: false });
          const size = (w, h) => { sl.nw = w; sl.nh = h; fit(sl); };
          sl.img = img;
          // Det lille billede har allerede målene, så det store kan stilles rigtigt op med det samme.
          const small = thumbOf(sl.item)?.matches('img') ? thumbOf(sl.item) : thumbOf(sl.item)?.querySelector('img');
          img.addEventListener('load', () => { wait.remove(); img.classList.remove('loading'); size(img.naturalWidth || 800, img.naturalHeight || 600); });
          img.addEventListener('error', fail);
          if (small?.naturalWidth) size(small.naturalWidth, small.naturalHeight); else img.classList.add('loading');
          area.append(img);
          let src;
          try { src = await pictureUrl(it); } catch (e) { // kan et diagram ikke tegnes, vises koden i stedet
            if (it.kind !== 'diagram') throw e;
            await text(); sl.img = null;
            if (sl === cur()) toast('Diagrammet kunne ikke tegnes. Her er koden');
            return;
          }
          if (again && !src.startsWith('data:')) src += `${src.includes('?') ? '&' : '?'}igen=${Date.now()}`;
          img.src = src;
        }
      } catch {
        fail();
      }
    }

    function thumbOf(it) {
      const key = CSS.escape(it.key || it.url || '');
      return document.querySelector(`#chat-messages [data-vw="${key}"], #chat-messages [data-pic="${key}"]`)
        || (it === items[first] && fromEl?.isConnected ? fromEl : null);
    }

    const place = (anim) => {
      track.classList.toggle('vw-anim', !!anim);
      track.style.transform = `translateX(${-at * step()}px)`;
    };
    const apply = (anim) => {
      const img = cur()?.img;
      if (!img) return;
      img.classList.toggle('vw-anim', !!anim);
      img.style.transform = z.s === 1 && !z.x && !z.y ? '' : `translate3d(${z.x}px,${z.y}px,0) scale(${z.s})`;
      d.classList.toggle('zoomed', z.s > 1.01);
      q('ud').disabled = z.s <= 1.01;
    };
    const limits = (s = z.s) => {
      const sl = cur();
      return { x: Math.max(0, ((sl?.w || 0) * s - (sl?.area.clientWidth || 0)) / 2), y: Math.max(0, ((sl?.h || 0) * s - (sl?.area.clientHeight || 0)) / 2) };
    };
    function settle() {
      z.s = clamp(z.s, 1, cur()?.max || 4);
      const l = limits();
      z.x = clamp(z.x, -l.x, l.x); z.y = clamp(z.y, -l.y, l.y);
      apply(true);
    }
    // Et punkt på skærmen regnet fra midten af billedfeltet.
    const rel = (x, y) => { const r = cur().area.getBoundingClientRect(); return { x: x - r.left - r.width / 2, y: y - r.top - r.height / 2 }; };
    function zoomAt(s, p, anim) {
      if (!cur()?.img) return;
      s = clamp(s, 1, cur().max || 4);
      z = { s, x: p.x - ((p.x - z.x) / z.s) * s, y: p.y - ((p.y - z.y) / z.s) * s };
      const l = limits();
      z.x = clamp(z.x, -l.x, l.x); z.y = clamp(z.y, -l.y, l.y);
      apply(anim);
    }

    function show(anim) {
      for (const [i, sl] of slides) if (Math.abs(i - at) > 1) { sl.el.remove(); slides.delete(i); }
      for (const i of [at, at - 1, at + 1]) if (items[i] && !slides.has(i)) slides.set(i, build(i));
      slides.forEach((sl, i) => { sl.el.inert = i !== at; });
      place(anim);
      const it = items[at];
      $('.vw-title b').textContent = window.__raa(it.name);
      $('.vw-title span').textContent = many ? `${at + 1}/${items.length}` : '';
      d.setAttribute('aria-label', window.__raa(it.name));
      d.dataset.kind = it.kind;
      // Et tryk inde i en side når ikke hertil, så striberne må ikke blive skjult dér.
      if (!picture(it)) d.classList.remove('bare');
      if (many) {
        q('forrige').disabled = at === 0; q('naeste').disabled = at === items.length - 1;
        d.querySelectorAll('.vw-thumbs button').forEach((b, i) => {
          b.setAttribute('aria-current', i === at);
          if (i === at) b.parentElement.scrollTo({ left: b.offsetLeft - (b.parentElement.clientWidth - b.offsetWidth) / 2, behavior: anim ? 'smooth' : 'instant' });
        });
      }
      actions(it);
    }

    function go(n) {
      const to = clamp(n, 0, items.length - 1);
      if (to === at) { // blød kant: et lille puf og tilbage
        if (!calm.matches) track.animate([{ translate: '0' }, { translate: `${n < 0 ? 28 : -28}px` }, { translate: '0' }], { duration: 260, easing: 'ease-out' });
        return place(true);
      }
      const near = Math.abs(to - at) === 1, old = cur();
      if (old?.img) { old.img.classList.add('vw-anim'); old.img.style.transform = ''; }
      z = { s: 1, x: 0, y: 0 };
      d.classList.remove('zoomed');
      at = to;
      if (code) { code = false; if (old) load(old); q('kode').setAttribute('aria-pressed', false); }
      show(near);
      q('ud').disabled = true;
    }

    // ---------- Knapper ----------
    function actions(it) {
      const fileType = { diagram: String(it.code || '').startsWith('<') ? 'svg' : 'mmd', page: 'html', text: 'txt', image: 'png' }[it.kind];
      const name = it.code ? `${it.name}.${fileType}` : it.name;
      const get = q('hent');
      if (get.href.startsWith('blob:')) URL.revokeObjectURL(get.href);
      get.href = it.code ? URL.createObjectURL(new Blob([it.code], { type: 'application/octet-stream' })) : it.path ? `${it.url}&download=true` : it.url;
      get.download = name;
      // Kun filer, som serveren udleverer i sandkasse, må åbnes for sig selv.
      const ny = q('ny');
      ny.hidden = !!it.code || !/^(\/|https?:)/.test(it.url || '');
      if (!ny.hidden) ny.href = it.url;
      q('kode').hidden = !(it.code || (it.path && ['svg', 'mmd', 'mermaid', 'html', 'htm'].includes(ext(it))));
      q('ind').hidden = q('ud').hidden = !picture(it);
      q('kopi').hidden = !(picture(it) && navigator.clipboard?.write && window.ClipboardItem);
      q('del').hidden = !navigator.share;
      // Filen hentes på forhånd: deling skal ske lige efter trykket.
      file = null;
      noFile = false;
      if (navigator.share) {
        const got = it.code ? Promise.resolve(new Blob([it.code], { type: 'text/plain' })) : fetch(it.url).then((r) => (r.ok ? r.blob() : Promise.reject(r.status)));
        got.then((b) => { if (items[at] === it) file = new File([b], name, { type: b.type }); }).catch(() => { if (items[at] === it) noFile = true; });
      }
    }

    async function toPng(it) {
      const img = new Image();
      img.src = await pictureUrl(it);
      await img.decode();
      const k = it.kind === 'diagram' ? 2 : 1;
      const c = make('canvas', '', { width: (img.naturalWidth || 800) * k, height: (img.naturalHeight || 600) * k });
      const g = c.getContext('2d');
      if (it.kind === 'diagram') { g.fillStyle = '#fff'; g.fillRect(0, 0, c.width, c.height); }
      g.drawImage(img, 0, 0, c.width, c.height);
      return new Promise((ok, no) => c.toBlob((b) => (b ? ok(b) : no(new Error('tomt'))), 'image/png'));
    }

    function toast(text) {
      d.querySelector('.vw-toast')?.remove();
      const t = make('div', 'vw-toast', { textContent: text });
      t.setAttribute('role', 'status');
      d.append(t);
      setTimeout(() => t.remove(), 1800);
    }

    const act = {
      luk: () => close(),
      forrige: () => go(at - 1),
      naeste: () => go(at + 1),
      ind: () => zoomAt(z.s * 1.6, { x: 0, y: 0 }, true),
      ud: () => zoomAt(z.s / 1.6, { x: 0, y: 0 }, true),
      kode: () => { code = !code; q('kode').setAttribute('aria-pressed', code); z = { s: 1, x: 0, y: 0 }; load(cur()); },
      kopi: () => navigator.clipboard.write([new ClipboardItem({ 'image/png': toPng(items[at]) })]).then(() => toast('Billedet er kopieret'), () => toast('Kunne ikke kopiere')),
      del: () => {
        const it = items[at];
        if (!file && !it.code) { toast(noFile ? 'Filen kunne ikke hentes' : 'Filen hentes stadig. Prøv igen om lidt'); return; } // et link til hubben kan modtageren ikke åbne
        const data = file && navigator.canShare?.({ files: [file] }) ? { files: [file] } : { title: it.name, ...(it.code ? { text: it.code } : { url: new URL(it.url, location.href).href }) };
        navigator.share(data).catch((e) => { if (e.name !== 'AbortError') toast('Kunne ikke dele'); });
      },
    };
    d.addEventListener('click', (e) => {
      const b = e.target.closest('[data-a]');
      if (b && act[b.dataset.a]) act[b.dataset.a]();
      const t = e.target.closest('[data-n]');
      if (t) go(Number(t.dataset.n));
    });

    // ---------- Berøring og mus ----------
    const points = new Map();
    let g = null, lastTap = null, tapTimer = 0;
    const bars = () => d.classList.toggle('bare');

    function pinchStart() {
      const [a, b] = [...points.values()];
      const m = rel((a.x + b.x) / 2, (a.y + b.y) / 2);
      g = { mode: 'pinch', dist: Math.hypot(a.x - b.x, a.y - b.y) || 1, s: z.s, qx: (m.x - z.x) / z.s, qy: (m.y - z.y) / z.s };
    }

    stage.addEventListener('pointerdown', (e) => {
      if (closing || e.button > 0) return;
      if (e.pointerType === 'mouse' && e.target.closest('pre, button')) return;
      if (e.target.closest('button')) return;
      points.set(e.pointerId, { x: e.clientX, y: e.clientY });
      try { stage.setPointerCapture(e.pointerId); } catch {}
      clearTimeout(tapTimer);
      d.classList.add('moving');
      if (points.size > 1) {
        g = null;
        place(false);
        bg.style.opacity = '';
        d.classList.remove('dragging');
        if (cur()?.img) { pinchStart(); apply(false); }
        return;
      }
      track.classList.remove('vw-anim');
      cur()?.img?.classList.remove('vw-anim');
      g = { mode: '', x: e.clientX, y: e.clientY, zx: z.x, zy: z.y, t: e.timeStamp, trail: [[e.clientX, e.clientY, e.timeStamp]], target: e.target, type: e.pointerType };
    });

    stage.addEventListener('pointermove', (e) => {
      if (!points.has(e.pointerId) || !g) return;
      points.set(e.pointerId, { x: e.clientX, y: e.clientY });
      if (g.mode === 'pinch') {
        if (points.size < 2) return;
        const [a, b] = [...points.values()];
        const m = rel((a.x + b.x) / 2, (a.y + b.y) / 2);
        const s = rubber(g.s * (Math.hypot(a.x - b.x, a.y - b.y) / g.dist), 1, cur().max || 4);
        z = { s, x: m.x - g.qx * s, y: m.y - g.qy * s };
        return apply(false);
      }
      const dx = e.clientX - g.x, dy = e.clientY - g.y;
      g.trail.push([e.clientX, e.clientY, e.timeStamp]);
      if (g.trail.length > 5) g.trail.shift();
      if (!g.mode) {
        if (Math.hypot(dx, dy) < 8) return;
        const across = Math.abs(dx) > Math.abs(dy);
        const l = limits();
        // Zoomet helt ud til kanten fører et vandret træk videre til det næste billede.
        const edge = z.s > 1.01 && across && ((dx > 0 && z.x >= l.x - 1 && at > 0) || (dx < 0 && z.x <= 1 - l.x && at < items.length - 1));
        g.mode = z.s > 1.01 && !edge ? 'pan' : across && many ? 'page' : !across && dy > 0 && !d.querySelector('.vw-slide:not([inert]) pre') ? 'close' : 'none';
      }
      if (g.mode === 'pan') {
        const l = limits();
        z.x = rubber(g.zx + dx, -l.x, l.x); z.y = rubber(g.zy + dy, -l.y, l.y);
        apply(false);
      } else if (g.mode === 'page') {
        const edge = (at === 0 && dx > 0) || (at === items.length - 1 && dx < 0);
        track.style.transform = `translateX(${-at * step() + dx * (edge ? 0.3 : 1)}px)`;
      } else if (g.mode === 'close') {
        const far = clamp(dy / stage.clientHeight, 0, 1);
        const el = cur()?.img || cur()?.area;
        if (el) el.style.transform = `translate3d(${dx}px,${dy}px,0) scale(${1 - far * 0.4})`;
        bg.style.opacity = 1 - far * 1.4;
        d.classList.add('dragging');
      }
    });

    function up(e) {
      if (!points.delete(e.pointerId)) return;
      if (!points.size) d.classList.remove('moving');
      if (!g) return;
      const was = g;
      if (was.mode === 'pinch') {
        if (points.size === 1) { // den sidste finger må trække videre
          const [p] = [...points.values()];
          g = { mode: 'pan', x: p.x, y: p.y, zx: z.x, zy: z.y, trail: [], pinched: true };
        } else { g = null; settle(); }
        return;
      }
      if (points.size) return;
      g = null;
      const dx = e.clientX - was.x, dy = e.clientY - was.y;
      const [x0, y0, t0] = was.trail[0] || [e.clientX, e.clientY, e.timeStamp];
      const dt = Math.max(16, e.timeStamp - t0), vx = (e.clientX - x0) / dt, vy = (e.clientY - y0) / dt;
      const cancelled = e.type === 'pointercancel';
      if (was.mode === 'pan') {
        if (!cancelled && !was.pinched) { z.x += vx * 140; z.y += vy * 140; }
        return settle();
      }
      if (was.mode === 'page') {
        const turn = !cancelled && (Math.abs(dx) > stage.clientWidth * 0.25 || (Math.abs(vx) > 0.35 && Math.abs(dx) > 30 && vx * dx > 0));
        if (turn && items[at + (dx < 0 ? 1 : -1)]) return go(at + (dx < 0 ? 1 : -1));
        place(true);
        return settle();
      }
      if (was.mode === 'close') {
        if (!cancelled && (dy > 110 || (vy > 0.5 && dy > 30))) return close();
        const el = cur()?.img || cur()?.area;
        if (el) { el.classList.add('vw-anim'); el.style.transform = ''; }
        bg.style.opacity = '';
        d.classList.remove('dragging');
        return;
      }
      if (cancelled || was.mode || e.timeStamp - was.t > 500) return settle();
      tap(e, was);
    }
    stage.addEventListener('pointerup', up);
    stage.addEventListener('pointercancel', up);

    function tap(e, was) {
      const mouse = was.type === 'mouse';
      const onImage = was.target === cur()?.img;
      if (lastTap && e.timeStamp - lastTap.t < 300 && Math.hypot(e.clientX - lastTap.x, e.clientY - lastTap.y) < 40 && cur()?.img) {
        lastTap = null;
        if (z.s > 1.01) { z = { s: 1, x: 0, y: 0 }; apply(true); } else zoomAt(Math.max(2.5, cur().area.clientWidth / cur().w, cur().area.clientHeight / cur().h), rel(e.clientX, e.clientY), true);
        return;
      }
      lastTap = { t: e.timeStamp, x: e.clientX, y: e.clientY };
      // Med mus lukker et klik uden for billedet. Ellers skjuler og viser et tryk striberne.
      tapTimer = setTimeout(() => { if (mouse && !onImage) close(); else bars(); }, 260);
    }

    stage.addEventListener('wheel', (e) => {
      if (!cur()?.img) return;
      if (e.ctrlKey || e.metaKey) {
        e.preventDefault();
        zoomAt(z.s * Math.exp(-clamp(e.deltaY, -50, 50) / 100), rel(e.clientX, e.clientY));
      } else if (z.s > 1.01) {
        e.preventDefault();
        z.x -= e.deltaX; z.y -= e.deltaY;
        const l = limits();
        z.x = clamp(z.x, -l.x, l.x); z.y = clamp(z.y, -l.y, l.y);
        apply(false);
      }
    }, { passive: false });
    // Safari zoomer ellers hele siden, når man kniber.
    for (const ev of ['gesturestart', 'gesturechange']) d.addEventListener(ev, (e) => e.preventDefault());

    d.addEventListener('keydown', (e) => {
      e.stopPropagation();
      if (e.key === 'Escape') { e.preventDefault(); close(); }
      else if (e.ctrlKey || e.metaKey || e.altKey) return;
      else if (e.key === 'ArrowLeft') { e.preventDefault(); if (many) go(at - 1); }
      else if (e.key === 'ArrowRight') { e.preventDefault(); if (many) go(at + 1); }
      else if (e.key === '+') act.ind();
      else if (e.key === '-') act.ud();
      else if (e.key === '0') { z = { s: 1, x: 0, y: 0 }; apply(true); }
    });
    d.addEventListener('cancel', (e) => { e.preventDefault(); close(); });
    d.addEventListener('close', () => close());

    const resized = () => {
      slides.forEach((sl, i) => { sl.el.style.transform = `translateX(${i * step()}px)`; fit(sl); });
      place(false); z = { s: 1, x: 0, y: 0 }; apply(false);
    };
    window.addEventListener('resize', resized);

    // ---------- Åbn og luk: vokser ud fra det lille billede og falder tilbage i det ----------
    function fromSmall(el) {
      const thumb = thumbOf(items[at]);
      if (!thumb || !el) return null;
      const pic = thumb.querySelector('.media-pic') || thumb;
      const a = pic.getBoundingClientRect();
      const box = document.getElementById('chat-messages')?.getBoundingClientRect();
      if (!a.width || (box && (a.bottom < box.top + 8 || a.top > box.bottom - 8))) return null;
      const keep = el.style.transform;
      el.style.transform = '';
      const b = el.getBoundingClientRect();
      el.style.transform = keep;
      if (!b.width) return null;
      const s = el === cur().img ? Math.max(a.width / b.width, a.height / b.height) : a.width / b.width;
      const ix = Math.max(0, (b.width - a.width / s) / 2), iy = Math.max(0, (b.height - a.height / s) / 2);
      const r = parseFloat(getComputedStyle(pic).borderTopLeftRadius) || 12;
      return {
        thumb: pic,
        transform: `translate(${a.left + a.width / 2 - b.left - b.width / 2}px,${a.top + a.height / 2 - b.top - b.height / 2}px) scale(${s})`,
        clipPath: `inset(${iy}px ${ix}px ${iy}px ${ix}px round ${r / s}px)`,
      };
    }

    function close(fromPop) {
      if (closing) return;
      closing = true;
      popClose = null;
      clearTimeout(tapTimer);
      window.removeEventListener('resize', resized);
      if (!fromPop && history.state?.vw) { ignorePop = true; history.back(); }
      const el = cur()?.img || cur()?.area;
      const opts = { duration: ms(), easing: EASE, fill: 'forwards' };
      const small = fromSmall(el);
      el?.classList.remove('vw-anim');
      if (el) {
        const now = el.style.transform || 'none';
        if (small) {
          small.thumb.style.visibility = 'hidden';
          el.animate([{ transform: now, clipPath: 'inset(0px 0px 0px 0px round 0px)' }, { transform: small.transform, clipPath: small.clipPath }], opts);
        } else el.animate([{ transform: now, opacity: 1 }, { transform: `${now === 'none' ? '' : now} scale(.92)`, opacity: 0 }], opts);
      }
      d.classList.add('leaving');
      bg.animate([{ opacity: bg.style.opacity || 1 }, { opacity: 0 }], opts);
      setTimeout(() => {
        if (small) small.thumb.style.visibility = '';
        const get = q('hent');
        if (get.href.startsWith('blob:')) URL.revokeObjectURL(get.href);
        if (d.open) d.close();
        d.remove();
        open = false;
        const target = back?.isConnected && back !== document.body ? back : thumbOf(items[at]);
        if (target?.matches('.media-thumb, .media-card, [data-pic]')) target.focus({ preventScroll: true });
        else back?.focus?.({ preventScroll: true });
      }, ms());
    }

    document.body.append(d);
    document.activeElement?.blur?.();
    d.tabIndex = -1;
    d.showModal();
    d.focus({ preventScroll: true });
    history.pushState({ ...history.state, vw: true }, '');
    popClose = close;
    if (many) {
      const strip = $('.vw-thumbs');
      items.forEach((it, i) => {
        const b = make('button', '', { type: 'button' });
        b.dataset.n = i;
        b.setAttribute('aria-label', window.__raa(it.name));
        if (picture(it)) {
          const img = make('img', it.kind === 'diagram' ? 'vector' : '', { alt: '' });
          pictureUrl(it).then((u) => { img.src = u; }).catch(() => {});
          b.append(img);
        } else b.innerHTML = svg(ICON.side);
        strip.append(b);
      });
    }
    show(false);
    q('ud').disabled = true;
    const el = cur().img || cur().area;
    const small = fromSmall(el);
    const opts = { duration: ms(), easing: EASE };
    bg.animate([{ opacity: 0 }, { opacity: 1 }], opts);
    if (small) el.animate([{ transform: small.transform, clipPath: small.clipPath }, { transform: 'none', clipPath: 'inset(0px 0px 0px 0px round 0px)' }], opts);
    else el.animate([{ transform: 'scale(.94)', opacity: 0 }, { transform: 'none', opacity: 1 }], opts);
  };
})();
