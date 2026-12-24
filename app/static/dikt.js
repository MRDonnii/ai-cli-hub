// Diktat i skrivefeltet: teksten kommer, mens man taler, og bølgen viser, at man bliver hørt.
(() => {
  const $ = (id) => document.getElementById(id), S = window.__chatState;
  const input = $('chat-input'), mic = $('chat-voice-btn'), shell = document.querySelector('.composer-shell');
  if (!input || !mic || !shell) return;
  const STEP = 0.055; // sekunder pr. streg i bølgen
  const SIGN = {
    no: '<path d="M6 6l12 12M18 6L6 18"/>',
    yes: '<rect x="6" y="6" width="12" height="12" rx="2.5" fill="currentColor" stroke="none"/>',
    again: '<path d="M19 12a7 7 0 1 1-2.200-5.100M19 4v4h-4"/>',
    up: '<path d="M12 19V5.5M6 11.500l6-6 6 6"/>',
  };
  const make = (tag, cls, text) => { const e = document.createElement(tag); e.className = cls; if (text) e.textContent = text; return e; };
  const knob = (cls, label, sign, run) => {
    const b = make('button', `dk-btn ${cls}`);
    b.type = 'button';
    b.title = label;
    b.setAttribute('aria-label', label);
    b.innerHTML = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${sign}</svg>`;
    b.onclick = run;
    return b;
  };
  const wave = make('canvas', 'dk-wave'), word = make('span', 'dk-word');
  word.setAttribute('role', 'status');
  const bar = make('div', 'dk-bar');
  const yes = knob('', 'Færdig', SIGN.yes, () => finish());
  const up = knob('dk-send', 'Send', SIGN.up, () => finish(true));
  bar.append(knob('', 'Fortryd', SIGN.no, () => cancel()), wave, word, yes, up);
  shell.append(bar);

  let now = null;
  const toast = (text) => window.__ui.toast(text, true);
  const join = (...parts) => parts.map((x) => x.trim()).filter(Boolean).join(' ');
  const all = (me) => join(me.base, ...me.sure, me.maybe);

  // Teksten hører til den samtale, hvor den blev sagt, også når man er gået videre til en anden.
  function put(me, text) {
    if (window.__draftKey() !== me.key) {
      S.draftsByChat[me.key] = text;
      window.__husk?.set(me.key, text, S.attachmentsByChat[me.key]);
      return;
    }
    if (input.value === text) return;
    input.value = text;
    input.dispatchEvent(new Event('input', { bubbles: true }));
    input.scrollTop = input.scrollHeight;
  }

  // ==================== Åbn og luk ====================
  async function start() {
    if (now) return;
    if (!window.isSecureContext || !navigator.mediaDevices?.getUserMedia) {
      toast('Mikrofonen virker kun, når hubben er åbnet med en adresse, der begynder med https.');
      return;
    }
    fetch('/api/voice/ready', { method: 'POST' }).catch(() => {}); // gøres klar, mens der tales
    // Lyden skal vækkes i selve trykket, ellers er den tavs på iPhone.
    const ctx = new (window.AudioContext || window.webkitAudioContext)();
    const me = now = {
      ctx, key: window.__draftKey(), base: input.value.trimEnd(), sure: [], maybe: '', jobs: [], lost: [],
      seg: [], secs: 0, voiced: 0, silent: 0, fresh: false, asking: null, asked: 0, floor: -60, age: 0, loud: 0, bars: [], sum: 0, total: 0, state: 'klar',
    };
    show(me, 'klar');
    draw(me);
    ctx.resume().catch(() => {});
    // Slukker skærmen, stopper telefonen mikrofonen. iPhone-appen klarer det også selv.
    navigator.wakeLock?.request('screen').then((w) => { if (now === me && !me.ending) me.wake = w; else w.release(); }).catch(() => {});
    try {
      try { navigator.audioSession.type = 'play-and-record'; } catch {}
      const stream = await window.__lyd.mic.open({ echoCancellation: true, noiseSuppression: false, autoGainControl: true, channelCount: 1 });
      me.stream = stream;
      if (now !== me || me.ending) { hush(me); return; }
      stream.getAudioTracks().forEach((t) => { t.onended = () => finish(); });
      const node = await window.__lyd.tap(ctx, stream);
      if (now !== me || me.ending) { hush(me); return; }
      me.node = node;
      node.port.onmessage = (e) => frame(me, e.data);
    } catch (err) {
      hush(me);
      if (now !== me) return;
      close(me);
      if (/NotAllowed|Permission|Security/.test(err.name)) window.__lyd.refused();
      else toast(/NotFound|Overconstrained/.test(err.name) ? 'Der er ingen mikrofon.' : 'Mikrofonen kom ikke i gang. Måske bruger en anden app den.');
    }
  }
  function hush(me) {
    me.wake?.release().catch(() => {});
    me.wake = null;
    if (me.node) { me.node.port.onmessage = null; me.node.disconnect(); }
    window.__lyd.mic.close(me.stream);
    me.stream = me.node = null;
    if (me.ctx.state !== 'closed') me.ctx.close().catch(() => {});
    try { navigator.audioSession.type = 'auto'; } catch {}
  }
  function show(me, state) {
    me.state = state;
    bar.dataset.state = state;
    word.textContent = { klar: 'Gør klar', slut: 'Skriver det sidste', fejl: 'Ingen forbindelse' }[state] || '';
    yes.title = state === 'fejl' ? 'Prøv igen' : 'Færdig';
    yes.setAttribute('aria-label', yes.title);
    yes.firstChild.innerHTML = state === 'fejl' ? SIGN.again : SIGN.yes;
    if (!shell.classList.contains('dikt')) {
      me.hint = input.placeholder;
      shell.classList.add('dikt');
      input.readOnly = true;
    }
    input.placeholder = 'Tal bare løs';
  }
  function close(me) {
    if (now !== me) return;
    now = null;
    shell.classList.remove('dikt');
    input.readOnly = false;
    input.placeholder = me.hint;
    cancelAnimationFrame(me.paint);
    input.dispatchEvent(new Event('input', { bubbles: true }));
  }
  function cancel() {
    const me = now;
    if (!me) return;
    hush(me);
    me.gone = true;
    put(me, me.base);
    close(me);
  }
  // Stopper mikrofonen, skriver det sidste og sender, hvis der blev bedt om det.
  async function finish(send = false) {
    const me = now;
    if (!me) return;
    me.send ||= send;
    if (me.ending) return;
    me.ending = true;
    if (me.stream) hush(me); else me.ctx.close?.().catch(() => {});
    if (me.voiced >= .1) cut(me);
    for (const x of me.lost.splice(0)) turn(me, x.at, x.sound);
    if (me.jobs.length) show(me, 'slut');
    while (me.jobs.length) await Promise.all(me.jobs.splice(0));
    if (me.gone) return;
    if (me.lost.length) { // lyden er gemt, til der er forbindelse igen
      me.ending = false;
      me.send = false;
      show(me, 'fejl');
      return;
    }
    const text = all(me), here = window.__draftKey() === me.key;
    put(me, text);
    close(me);
    if (text === me.base) { if (me.total > 1 && here) toast('Jeg hørte ikke noget. Prøv at tale lidt tættere på.'); return; }
    if (me.send && here) $('chat-send-btn').click();
    else if (here && matchMedia('(hover:hover)').matches) input.focus();
  }

  // ==================== Lyd ====================
  function frame(me, buf) {
    if (now !== me || me.ending) return;
    if (window.__draftKey() !== me.key) { finish(); return; }
    if (me.state === 'klar') show(me, 'lytter');
    const dt = buf.length / me.ctx.sampleRate;
    let sum = 0;
    for (const x of buf) sum += x * x;
    const db = 10 * Math.log10(sum / buf.length + 1e-10);
    me.age += dt;
    me.total += dt;
    // Rummets egen støj: følger hurtigt med ned og langsomt med op.
    if (me.age < .3) me.floor = Math.max(-65, Math.min(-42, me.age < .1 ? db : me.floor + (db - me.floor) * .2));
    else me.floor = Math.max(-65, Math.min(-32, db < me.floor ? me.floor + (db - me.floor) * .2 : Math.min(db, me.floor + dt * 1.5)));
    me.loud = Math.max(me.loud, Math.min(1, Math.max(0, (db - me.floor - 4) / 42)));
    me.sum += dt;
    if (me.sum >= STEP) { me.sum %= STEP; me.bars.push(me.loud); me.loud = 0; me.beat = performance.now(); if (me.bars.length > 400) me.bars.splice(0, 200); }

    me.seg.push(buf);
    me.secs += dt;
    const hit = db > Math.max(me.floor + (me.voiced ? 6 : 8), -55);
    if (hit) { me.voiced += dt; me.silent = 0; } else me.silent += dt;
    if (me.voiced < .1) {
      if (me.silent > .5) me.voiced = 0; // et klik eller en dør
      while (me.secs > 1 && me.voiced === 0) { me.seg.shift(); me.secs -= dt; } // lidt fra før det første ord skal med
      return;
    }
    if (me.silent < .3) me.fresh = true;
    // Kun det nyeste stykke skrives om og om igen. Ellers ville det gå langsommere, jo længere man taler.
    if ((me.secs > 6 && me.silent > .7) || (me.secs > 16 && me.silent > .3) || me.secs > 27) cut(me);
    else ask(me);
  }
  const before = (me, upTo) => join(me.base, ...me.sure.slice(0, upTo)).slice(-200);
  function ask(me) {
    if (me.asking || !me.fresh || performance.now() - me.asked < 350) return;
    const seg = me.seg;
    me.fresh = false;
    me.asked = performance.now();
    me.asking = seg;
    window.__lyd.write(window.__lyd.wav(seg, me.ctx.sampleRate), before(me)).then((text) => {
      if (me.seg !== seg || me.gone) return;
      me.maybe = text;
      me.known = seg;
      put(me, all(me));
    }).catch(() => { if (me.seg === seg) me.fresh = true; }).finally(() => { if (me.asking === seg) me.asking = null; });
  }
  // Stykket er færdigt. Er alt i det allerede skrevet, skal det kun skrives igen, når Google eller OpenAI kan gøre det bedre.
  function cut(me) {
    const { seg } = me, done = !window.__lyd.better && me.known === seg && !me.fresh && !me.asking, at = me.sure.push(me.maybe) - 1;
    Object.assign(me, { seg: [], secs: 0, voiced: 0, silent: 0, fresh: false, asking: null, maybe: '' });
    if (!done) turn(me, at, window.__lyd.wav(seg, me.ctx.sampleRate));
  }
  function turn(me, at, sound) {
    me.jobs.push(window.__lyd.write(sound, before(me, at), true).then((text) => {
      if (me.gone) return;
      me.sure[at] = text;
      put(me, all(me));
    }).catch(() => { me.lost.push({ at, sound }); }));
  }

  // ==================== Bølgen ====================
  function draw(me) {
    if (now !== me) return;
    me.paint = requestAnimationFrame(() => draw(me));
    const w = wave.clientWidth, h = wave.clientHeight, k = devicePixelRatio || 1;
    if (!w) return;
    if (wave.width !== Math.round(w * k) || wave.height !== Math.round(h * k)) { wave.width = Math.round(w * k); wave.height = Math.round(h * k); }
    const g = wave.getContext('2d'), gap = 6, wide = 3, n = Math.ceil(w / gap) + 1;
    g.setTransform(k, 0, 0, k, 0, 0);
    g.clearRect(0, 0, w, h);
    g.fillStyle = getComputedStyle(wave).color;
    const slide = me.state === 'lytter' && me.beat ? Math.min(1, (performance.now() - me.beat) / (STEP * 1000)) : 1;
    for (let i = 0; i < n; i += 1) {
      const v = me.bars[me.bars.length - 1 - i] || 0, tall = Math.max(wide, v ** .8 * h), x = w - wide - (i + slide - 1) * gap;
      const grow = i === 0 ? slide : 1;
      g.globalAlpha = v > .04 ? 1 : .35;
      g.beginPath();
      const t = Math.max(wide, tall * grow);
      if (g.roundRect) g.roundRect(x, (h - t) / 2, wide, t, wide / 2); else g.rect(x, (h - t) / 2, wide, t);
      g.fill();
    }
  }

  mic.addEventListener('click', start);
  input.addEventListener('pointerdown', () => { if (now && now.state !== 'fejl') finish(); }); // man vil rette i teksten
  document.addEventListener('visibilitychange', () => { if (document.hidden) finish(); });
  document.addEventListener('keydown', (e) => {
    if (!now || !['Escape', 'Enter'].includes(e.key) || e.isComposing || (e.target !== input && e.target !== document.body && !shell.contains(e.target))) return;
    if (e.key === 'Enter' && e.target === input && matchMedia('(hover:none) and (pointer:coarse)').matches) return;
    if (e.key === 'Enter' && bar.contains(e.target)) return; // knappen, man står på
    e.preventDefault();
    e.stopImmediatePropagation();
    if (e.key === 'Escape') cancel(); else finish(true);
  }, true);
  window.__dikt = { get on() { return Boolean(now); }, get state() { return now?.state || ''; }, finish, cancel };
})();
