// Tal i stedet for at skrive. Teksten kommer i feltet, mens man taler, ligesom på hubben.
import { el } from './tekst.js';

const STEP = 0.055; // sekunder pr. streg i bølgen
const join = (...parts) => parts.map((x) => x.trim()).filter(Boolean).join(' ');

function wav(bufs, rate) {
  const all = bufs.reduce((n, b) => n + b.length, 0);
  const step = rate > 0 ? rate / 16000 : 0;
  const n = all && step > 0 ? Math.floor(all / step) : 0;
  const flat = new Float32Array(all);
  let at = 0;
  for (const b of bufs) { flat.set(b, at); at += b.length; }
  const out = new DataView(new ArrayBuffer(44 + n * 2));
  [0x52494646, 36 + n * 2, 0x57415645, 0x666d7420, 16, 0x00010001, 16000, 32000, 0x00100002, 0x64617461, n * 2]
    .forEach((v, i) => out.setUint32(i * 4, v, [1, 4, 5, 6, 7, 8, 10].includes(i)));
  for (let i = 0; i < n; i += 1) {
    let sample;
    if (step < 1) {
      const pos = i * step, idx = Math.min(all - 1, Math.floor(pos)), next = Math.min(all - 1, idx + 1), frac = pos - idx;
      sample = flat[idx] * (1 - frac) + flat[next] * frac;
    } else {
      const a = Math.min(all - 1, Math.floor(i * step)), b = Math.min(all, Math.max(a + 1, Math.floor((i + 1) * step)));
      let sum = 0;
      for (let k = a; k < b; k += 1) sum += flat[k];
      sample = sum / (b - a);
    }
    out.setInt16(44 + i * 2, Math.max(-1, Math.min(1, sample || 0)) * 32767, true);
  }
  return new Blob([out], { type: 'audio/wav' });
}

export function dictation({ text, form, svg, button, note, send, fit, write }) {
  const round = (label, name, run, cls = '') => { const b = button(svg(name), run, `send ${cls}`); b.title = label; b.setAttribute('aria-label', label); return b; };
  const wave = el('canvas'), word = el('span'), yes = round('Færdig', 'ok', () => finish());
  word.setAttribute('role', 'status');
  form.append(el('div', 'talk', round('Fortryd', 'no', () => cancel()), wave, word, yes, round('Send', 'up', () => finish(true), 'go')));
  let now = null, better = false;
  const all = (me) => join(me.base, ...me.sure, me.maybe);
  const put = (me, words) => { if (now !== me) return; text.value = words; text.dispatchEvent(new Event('input')); text.scrollTop = text.scrollHeight; };

  async function start() {
    if (now) return;
    note();
    const state = await navigator.permissions.query({ name: 'microphone' }).then((p) => p.state, () => 'prompt');
    if (state !== 'granted') { chrome.tabs.create({ url: chrome.runtime.getURL('mikrofon.html') }); note('Sig ja til mikrofonen i den nye fane, og tryk så på mikrofonen her igen.'); return; }
    if (now) return;
    const me = now = { ctx: new AudioContext(), base: text.value.trimEnd(), sure: [], maybe: '', jobs: [], lost: [], seg: [], secs: 0, voiced: 0, silent: 0, fresh: false, asking: null, asked: 0, floor: -60, age: 0, loud: 0, bars: [], sum: 0, total: 0 };
    me.hint = text.placeholder;
    text.placeholder = 'Tal bare løs';
    text.readOnly = true;
    form.classList.add('talking');
    show('Gør klar');
    draw(me);
    try {
      me.stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: false, autoGainControl: true, channelCount: 1 } });
      if (now !== me || me.ending) return hush(me);
      me.stream.getAudioTracks().forEach((t) => { t.onended = () => finish(); });
      await me.ctx.audioWorklet.addModule('lyt.js');
      if (now !== me || me.ending) return hush(me);
      me.node = new AudioWorkletNode(me.ctx, 'aihub-ear', { numberOfOutputs: 1, outputChannelCount: [1] });
      me.ctx.createMediaStreamSource(me.stream).connect(new BiquadFilterNode(me.ctx, { type: 'highpass', frequency: 100 })).connect(me.node).connect(me.ctx.destination);
      me.node.port.onmessage = (e) => frame(me, e.data);
      await me.ctx.resume();
      show('');
    } catch (e) {
      hush(me);
      close(me);
      note(/NotFound|Overconstrained/.test(e.name) ? 'Der er ingen mikrofon.' : /NotAllowed/.test(e.name) ? 'Computeren spærrer for mikrofonen. På en Mac slås browseren til i Systemindstillinger → Anonymitet & sikkerhed → Mikrofon.' : 'Mikrofonen kom ikke i gang. Måske bruger en anden app den.', true);
    }
  }
  function show(words, failed = false) { word.textContent = words; yes.title = failed ? 'Prøv igen' : 'Færdig'; yes.setAttribute('aria-label', yes.title); }
  function hush(me) {
    if (me.node) { me.node.port.onmessage = null; me.node.disconnect(); }
    me.stream?.getTracks().forEach((t) => { t.onended = null; t.stop(); });
    me.stream = me.node = null;
    if (me.ctx.state !== 'closed') me.ctx.close().catch(() => {});
  }
  function close(me) {
    if (now !== me) return;
    now = null;
    cancelAnimationFrame(me.paint);
    form.classList.remove('talking');
    text.placeholder = me.hint;
    text.readOnly = false;
    fit();
  }
  function cancel() {
    const me = now;
    if (!me) return;
    hush(me);
    me.gone = true;
    put(me, me.base);
    close(me);
  }
  async function finish(go = false) {
    const me = now;
    if (!me) return;
    me.send ||= go;
    if (me.ending) return;
    me.ending = true;
    hush(me);
    if (me.voiced >= .1) cut(me);
    for (const x of me.lost.splice(0)) turn(me, x.at, x.sound);
    if (me.jobs.length) show('Skriver det sidste');
    while (me.jobs.length) await Promise.all(me.jobs.splice(0));
    if (me.gone) return;
    if (me.lost.length) { // lyden er gemt, til der er forbindelse igen
      me.ending = me.send = false;
      show(me.why || 'Ingen forbindelse', true);
      return;
    }
    const words = all(me);
    put(me, words);
    close(me);
    if (words === me.base) { if (me.total > 1) note('Jeg hørte ikke noget. Prøv at tale lidt tættere på.', true); } else if (me.send) send(); else text.focus();
  }

  function frame(me, buf) {
    if (now !== me || me.ending) return;
    const dt = buf.length / me.ctx.sampleRate;
    let sum = 0;
    for (const x of buf) sum += x * x;
    const db = 10 * Math.log10(sum / buf.length + 1e-10);
    me.age += dt;
    me.total += dt;
    // Rummets egen støj: følger hurtigt med ned og langsomt med op
    if (me.age < .3) me.floor = Math.max(-65, Math.min(-42, me.age < .1 ? db : me.floor + (db - me.floor) * .2));
    else me.floor = Math.max(-65, Math.min(-32, db < me.floor ? me.floor + (db - me.floor) * .2 : Math.min(db, me.floor + dt * 1.5)));
    me.loud = Math.max(me.loud, Math.min(1, Math.max(0, (db - me.floor - 4) / 42)));
    me.sum += dt;
    if (me.sum >= STEP) { me.sum %= STEP; me.bars.push(me.loud); me.loud = 0; if (me.bars.length > 400) me.bars.splice(0, 200); }
    me.seg.push(buf);
    me.secs += dt;
    if (db > Math.max(me.floor + (me.voiced ? 6 : 8), -55)) { me.voiced += dt; me.silent = 0; } else me.silent += dt;
    if (me.voiced < .1) {
      if (me.silent > .5) me.voiced = 0; // et klik eller en dør
      while (me.secs > 1 && me.voiced === 0) { me.seg.shift(); me.secs -= dt; } // lidt fra før det første ord skal med
      return;
    }
    if (me.silent < .3) me.fresh = true;
    // Kun det nyeste stykke skrives om og om igen
    if ((me.secs > 6 && me.silent > .7) || (me.secs > 16 && me.silent > .3) || me.secs > 27) cut(me); else ask(me);
  }
  const before = (me, upTo) => join(me.base, ...me.sure.slice(0, upTo)).slice(-200);
  const said = async (sound, prior, final) => { const got = await write(sound, prior, final); better = !!got.better; return String(got.text || '').trim(); };
  function ask(me) {
    if (me.asking || !me.fresh || performance.now() - me.asked < 350) return;
    const seg = me.seg;
    me.fresh = false;
    me.asked = performance.now();
    me.asking = seg;
    said(wav(seg, me.ctx.sampleRate), before(me)).then((words) => {
      if (me.seg !== seg || me.gone) return;
      me.maybe = words;
      me.known = seg;
      put(me, all(me));
    }).catch(() => { if (me.seg === seg) me.fresh = true; }).finally(() => { if (me.asking === seg) me.asking = null; });
  }
  function cut(me) {
    const { seg } = me, done = !better && me.known === seg && !me.fresh && !me.asking, at = me.sure.push(me.maybe) - 1;
    Object.assign(me, { seg: [], secs: 0, voiced: 0, silent: 0, fresh: false, asking: null, maybe: '' });
    if (!done) turn(me, at, wav(seg, me.ctx.sampleRate));
  }
  function turn(me, at, sound) {
    me.jobs.push(said(sound, before(me, at), true).then((words) => {
      if (me.gone) return;
      me.sure[at] = words;
      put(me, all(me));
    }).catch((e) => { me.why = e.net ? '' : e.message; me.lost.push({ at, sound }); }));
  }

  function draw(me) {
    if (now !== me) return;
    me.paint = requestAnimationFrame(() => draw(me));
    const w = wave.clientWidth, h = wave.clientHeight, k = devicePixelRatio || 1, g = wave.getContext('2d');
    if (!w) return;
    if (wave.width !== Math.round(w * k)) { wave.width = Math.round(w * k); wave.height = Math.round(h * k); }
    g.setTransform(k, 0, 0, k, 0, 0);
    g.clearRect(0, 0, w, h);
    g.fillStyle = getComputedStyle(wave).color;
    for (let i = 0, x = w - 3; x > -3; i += 1, x -= 6) {
      const v = me.bars[me.bars.length - 1 - i] || 0, tall = Math.max(3, v ** .8 * h);
      g.globalAlpha = v > .04 ? 1 : .35;
      g.beginPath();
      g.roundRect(x, (h - tall) / 2, 3, tall, 1.5);
      g.fill();
    }
  }

  text.addEventListener('pointerdown', () => { if (now) finish(); }); // man vil rette i teksten
  addEventListener('keydown', (e) => {
    if (!now || !['Escape', 'Enter'].includes(e.key) || e.target.closest?.('.talk')) return;
    e.preventDefault();
    e.stopImmediatePropagation();
    if (e.key === 'Escape') cancel(); else finish(true);
  }, true);
  return { get on() { return !!now; }, start, finish, cancel };
}
