// Visningen af en samtale: svar i den rækkefølge, de blev til, det der sker lige nu, og beskeder i kø.
(() => {
  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const svg = (d, cls = '') => `<svg class="${cls}" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">${d}</svg>`;
  const ICON = {
    command: '<path d="m5 8 4 4-4 4M12 17h7"/>',
    read: '<path d="M7 3.5h7l4 4V20.5H7zM14 3.5V8h4"/>',
    edit: '<path d="m4.5 19.5 1-4L16 5l3 3L8.500 18.500z"/>',
    search: '<circle cx="11" cy="11" r="6"/><path d="m19.500 19.500-4-4"/>',
    web: '<circle cx="12" cy="12" r="8"/><path d="M4 12h16M12 4c3 3 3 13 0 16M12 4c-3 3-3 13 0 16"/>',
    agent: '<circle cx="12" cy="8" r="3.500"/><path d="M5 19.500c.8-4 3.500-5.500 7-5.500s6.200 1.500 7 5.500"/>',
    plan: '<path d="m4.500 7 1.500 1.500L8.500 6M4.500 16 6 17.500 8.500 15M12 7.500h7.500M12 16.500h7.500"/>',
    ask: '<path d="M9.500 9.500a2.500 2.500 0 1 1 3.600 2.200c-.8.400-1.100.9-1.100 1.800M12 16.800v.1"/><circle cx="12" cy="12" r="8.500"/>',
    tool: '<path d="M14.500 6.500a4 4 0 0 0-5 5L4 17l3 3 5.500-5.500a4 4 0 0 0 5-5L15 12l-3-3z"/>',
  };
  const CHEV = svg('<path d="m9 6 6 6-6 6"/>', 'chev');
  const COPY = svg('<rect x="8.500" y="8.500" width="11" height="11" rx="2.500"/><path d="M15.500 8.500V7a2.500 2.500 0 0 0-2.500-2.500H7A2.500 2.500 0 0 0 4.500 7v6A2.500 2.500 0 0 0 7 15.500h1.500"/>');
  const DONE = svg('<path d="m5 12.500 4.500 4.500L19 7.500"/>');
  const WARN = svg('<circle cx="12" cy="12" r="8.500"/><path d="M12 7.800v5M12 16.200v.1"/>');
  // Vores eget mærke: seks lange og seks korte stråler i hver sit lag, der ånder på skift. Kun hele lag bevæger sig,
  // så grafikdelen klarer det alene, og det glider også, mens siden har travlt med at skrive svaret.
  const rays = (from, y) => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round">${Array.from({ length: 6 }, (_, i) => `<line x1="12" y1="${y}" x2="12" y2="11" transform="rotate(${from + i * 60} 12 12)"/>`).join('')}</svg>`;
  const RAYS = rays(0, 2.2) + rays(30, 3.6);
  const spark = (on) => `<span class="spark${on ? ' on' : ''}" aria-hidden="true">${RAYS}</span>`;

  function time(ms) {
    const s = Math.round(Number(ms || 0) / 1000);
    if (s < 60) return `${Math.max(1, s)} sek.`;
    const m = Math.floor(s / 60);
    return m < 60 ? `${m} min.${s % 60 ? ` ${s % 60} sek.` : ''}` : `${Math.floor(m / 60)} t. ${m % 60} min.`;
  }

  // --- Trin ---
  const PAST = {
    command: (n, s) => (n === 1 ? window.__raa(s.label) : `Kørte ${n} kommandoer`),
    read: (n, s) => (n === 1 ? `Læste ${s.label}` : `Læste ${n} filer`),
    edit: (n, s) => (n === 1 ? `Rettede ${s.label}` : `Rettede ${n} filer`),
    search: (n, s) => (n === 1 ? `Søgte efter ${s.label}` : `Søgte ${n} gange`),
    web: (n) => (n === 1 ? 'Søgte på nettet' : `Søgte på nettet ${n} gange`),
    agent: (n, s) => (n === 1 ? `Hjælper: ${s.label}` : `Brugte ${n} hjælpere`),
    plan: () => 'Opdaterede planen',
    ask: () => 'Spurgte dig',
    tool: (n, s) => (n === 1 ? `Brugte ${s.label}` : `Brugte ${n} værktøjer`),
  };
  const NOW = {
    command: (s) => window.__raa(s.label), read: (s) => `Læser ${s.label}`, edit: (s) => `Retter ${s.label}`, search: (s) => `Søger efter ${s.label}`, web: (s) => `Søger på nettet: ${s.label}`,
    agent: (s) => `Hjælper: ${s.label}`, plan: (s) => window.__raa(s.label), ask: () => 'Venter på dit svar', tool: (s) => `Bruger ${s.label}`,
  };
  // Et trin, hvor brugeren er spurgt, står altid for sig selv og foldes aldrig væk.
  const isAsk = (p) => p.t === 'work' && Boolean(p.steps?.[0]?.qa);
  function split(p) {
    if (p.t !== 'work' || !p.steps?.some((s) => s.qa)) return [p];
    const out = [];
    for (const s of p.steps) {
      const last = out[out.length - 1];
      if (s.qa || !last || isAsk(last)) out.push({ t: 'work', steps: [s] }); else last.steps.push(s);
    }
    if (p.cut) out[0].cut = p.cut;
    return out;
  }
  const generic = (s) => /^(Kører en|Læser en|Retter en|Sætter en|Opdaterer planen|Har et|Bruger et|Søger$|Søger på nettet$)/.test(s.label);
  // Hubbens egen sætning om et trin. Den kan oversættes, men navnet bagefter bliver, som det er.
  const plain = (s) => (s.about ? `${window.__t(s.label)}: ${window.__raa(s.about)}` : s.label);
  const now = (s) => (s.now ? `${s.label}: ${s.now}` : s.plain ? plain(s) : generic(s) ? s.label : (NOW[s.kind] || NOW.tool)(s));
  const past = (s) => (s.plain ? plain(s) : generic(s) ? s.label.replace(/^Kører/, 'Kørte').replace(/^Læser/, 'Læste').replace(/^Retter/, 'Rettede').replace(/^Sætter/, 'Satte').replace(/^Opdaterer/, 'Opdaterede').replace(/^Bruger/, 'Brugte').replace(/^Søger/, 'Søgte')
    : (PAST[s.kind] || PAST.tool)(1, s));

  function summary(steps, cut = 0) {
    if (steps.length === 1 && !cut) return past(steps[0]);
    const kinds = new Map();
    steps.forEach((s) => kinds.set(s.kind, [...(kinds.get(s.kind) || []), s]));
    const words = [...kinds].map(([k, list]) => {
      // Samme fil rettet tre gange er én fil.
      const names = new Set(list.map((s) => s.label));
      return window.__t((PAST[k] || PAST.tool)(['read', 'edit'].includes(k) ? names.size : list.length + (k === 'command' ? cut : 0), list[0]));
    });
    const text = words.slice(0, 3).map((w, i) => (i ? w[0].toLowerCase() + w.slice(1) : w)).join(', ');
    return window.__raa(words.length > 3 ? window.__t(`${text} og mere`) : text); // stykkerne er allerede på det rigtige sprog
  }

  let activeLazy = null;

  function stepHtml(s, key, live) {
    const running = live && !s.done;
    const detail = s.detail && s.detail !== s.label ? String(s.detail) : '';
    const raw = s.plain && detail.startsWith('{'); // værktøjets egne felter. De kan foldes ud
    const long = raw || detail.length > 60 || detail.includes('\n');
    const hasBody = long || Boolean(s.out);
    const meta = s.sub ? `${s.sub} trin` : s.ms >= 1000 ? time(s.ms) : '';
    const row = `<span class="wk-ic">${svg(ICON[s.kind] || ICON.tool)}</span><span class="wk-txt">${esc(running ? now(s) : past(s))}${detail && !raw ? `<span class="wk-sub">${esc(detail.split('\n')[0])}</span>` : ''}</span>`
      + `<span class="wk-meta">${meta}</span>${running ? '' : s.bad ? '<span class="wk-bad">fejlede</span>' : `<span class="wk-ok">${DONE}</span>`}`;
    if (!hasBody) return `<div class="wk-step${running ? ' run' : ''}" data-k="${esc(key)}">${row}</div>`;
    const bodyHtml = () => `<div class="wk-body">${long ? `<pre class="wk-in">${esc(detail)}</pre>` : ''}${s.out ? `<pre class="wk-out${s.bad ? ' bad' : ''}">${esc(s.out)}</pre>` : ''}</div>`;
    if (activeLazy) {
      activeLazy.set(key, {
        first: '',
        text: () => `${long ? detail : ''}\n${s.out || ''}`,
        html: bodyHtml,
      });
      return `<details class="wk-step${running ? ' run' : ''}" data-k="${esc(key)}" data-lazy="1"><summary>${row}${CHEV}</summary></details>`;
    }
    return `<details class="wk-step${running ? ' run' : ''}" data-k="${esc(key)}"><summary>${row}${CHEV}</summary>${bodyHtml()}</details>`;
  }
  const stepsHtml = (part, key, live) => part.steps.map((s, i) => stepHtml(s, `${key}.${i + (part.cut || 0)}`, live)).join('');
  const foldLine = (text) => `<summary><span class="wk-txt">${esc(text)}</span>${CHEV}</summary>`;

  // Et sæt trin er én grå linje om det, der er gjort. Det, der sker lige nu, står nederst ved stjernen.
  function workHtml(part, key, live) {
    if (isAsk(part)) return window.__spoerg?.doneHtml(part.steps[0], key) || '';
    const sets = split(part);
    if (sets.length > 1) return sets.map((p, i) => workHtml(p, i ? `${key}.d${i}` : key, live)).join('');
    const steps = part.steps || [];
    const did = live ? steps.filter((s) => s.done) : steps;
    if (!did.length) return '';
    const failed = did.filter((s) => s.bad).length;
    const bad = failed ? `<span class="wk-bad">${failed} fejl</span>` : '';
    const sum = foldLine(summary(did, part.cut)).replace('</span>', `</span>${bad}`);
    if (activeLazy) {
      const s0 = did[0];
      activeLazy.set(key, {
        first: s0 ? (live && !s0.done ? now(s0) : past(s0)) : '',
        text: () => steps.map((s) => `${live && !s.done ? now(s) : past(s)}\n${s.detail || ''}\n${s.out || ''}`).join('\n'),
        html: () => `<div class="wk-list">${stepsHtml(part, key, live)}</div>`,
      });
      return `<details class="wk" data-k="${esc(key)}" data-lazy="1">${sum}</details>`;
    }
    return `<details class="wk" data-k="${esc(key)}">${sum}<div class="wk-list">${stepsHtml(part, key, live)}</div></details>`;
  }

  // Svar fra før hubben gemte rækkefølgen: trinene stod for sig selv.
  const OLD_KIND = { '💻': 'command', '📄': 'read', '✏️': 'edit', '🔍': 'search', '🤖': 'agent', '📋': 'plan' };
  function oldSteps(m) {
    const list = (m.steps?.length ? m.steps : (m.tools || []).map((t) => ({ icon: '🔧', label: t.name, detail: t.input })))
      .filter((s) => !['Start', 'Svar'].includes(s.name));
    return list.map((s) => {
      const kind = OLD_KIND[s.icon] || 'tool';
      const raw = String(s.detail || '');
      const said = raw.match(/['"]description['"]:\s*['"]([^'"]{3,120})/)?.[1];
      const file = raw.match(/(?:file_path|path)['"]?:\s*['"]([^'"]+)/)?.[1]?.split('/').pop();
      const cmd = raw.match(/['"]command['"]:\s*['"](.+?)['"](?:,|\}|$)/s)?.[1];
      return { kind, label: said || file || cmd?.slice(0, 90) || (raw.startsWith('{') ? s.label : raw.slice(0, 90)) || s.label || s.name || 'Trin', detail: cmd || raw, done: true, ms: s.duration_ms };
    });
  }

  function itemsOf(m) {
    if (m.parts?.length) return m.parts;
    if (m.stopped) return [];
    const text = m.content ? [{ t: 'text', text: m.content }] : [];
    if (m.work) return m.work.length ? [...text, { t: 'work', steps: m.work }] : text;
    const steps = oldSteps(m);
    return steps.length ? [{ t: 'work', steps }, ...text] : text;
  }

  // Kun trin foldes væk. Det, agenten skriver undervejs, står fremme, ligesom i udbydernes egne apps.
  const isNote = (p) => p.t === 'work' && !isAsk(p);
  // Kopiér tager selve svaret med, ikke de korte beskeder undervejs.
  const isAside = (p) => p.text.length < 600 && !/```|!\[|\.(png|jpe?g|svg|html|pdf)\b/i.test(p.text);
  const stepCount = (items) => items.reduce((n, p) => n + (p.steps?.length || 0) + (p.cut || 0), 0);
  // "*Svaret blev afbrudt.*" til sidst er skrevet af hubben, ikke af agenten
  const md = (text) => window.__markdown(String(text).replace(/(^|\n)\*((?:Svaret|Arbejdet) [^*\n]+)\*\s*$/, (_, line, said) => `${line}*${window.__t(said)}*`));

  // Fejl skrives af hubben efter en tom linje med dette tegn foran. Inde i en kodeblok er det agentens egen tekst.
  // Lukkes blokken aldrig i et færdigt svar, er svaret afbrudt, og så er det fejlen.
  function warnings(text, writing) {
    const out = [];
    let from = 0;
    for (const m of text.matchAll(/(?:^|\n\n)⚠️ /g)) {
      const open = window.__code.fence(text.slice(0, m.index));
      if (open && (writing || window.__code.fence(text.slice(m.index), open) !== open)) continue;
      out.push(text.slice(from, m.index));
      from = m.index + m[0].length;
    }
    out.push(text.slice(from));
    return out;
  }
  // Hubbens egne faste svar står i samtalen på dansk. De oversættes her, for svar fra agenterne røres aldrig.
  const HUB = /^Samtalen er (kortet ned( og er \d+ % lettere)?|for kort til at blive kortet ned|ryddet\. Næste besked begynder forfra)\.$/;
  // raw: udbyderens egne ord om fejlen, når hubben har sat sine egne i stedet
  function textHtml(text, raw = '', summary = '', key = '') {
    const [said, ...bad] = warnings(text);
    const more = raw && !text.includes(raw) ? `<details class="oops-raw"><summary>Vis detaljer</summary><pre data-raa>${esc(raw)}</pre></details>` : '';
    const sum = summary ? `<details class="wk" data-k="${esc(key)}"><summary><span class="wk-txt">Vis resumé</span>${CHEV}</summary><div class="md-body">${md(summary)}</div></details>` : '';
    return `${said.trim() ? `<div class="md-body">${md(HUB.test(said.trim()) ? window.__t(said.trim()) : said)}</div>` : ''}${sum}${bad.map((t) => `<div class="oops">${WARN}<div class="md-body">${md(t)}${more}</div></div>`).join('')}`;
  }
  // Det, brugeren skrev, mens der blev arbejdet, står inde i svaret, dér hvor agenten læste det.
  const itemHtml = (p, key, live) => (p.t === 'said' ? `<div class="said">${userHtml(p)}</div>` : p.t === 'work' ? workHtml(p, key, live) : p.quiet ? `<p class="carry-on${p.smart ? ' bigger' : ''}">${esc(window.__t(p.text.replace(/[*\n]/g, '')))}</p>` : textHtml(p.text, p.raw, p.summary, key));

  function foldHtml(items, key, title) {
    // Et enkelt sæt trin foldes i forvejen sammen til én linje.
    if (items.length === 1 && items[0].t === 'work') return workHtml(items[0], key);
    if (activeLazy) {
      const s0 = items.find((p) => p.t === 'work')?.steps?.[0];
      activeLazy.set(key, {
        first: s0 ? past(s0) : '',
        text: () => items.map((p) => (p.t === 'work' ? p.steps.map((s) => `${past(s)}\n${s.detail || ''}\n${s.out || ''}`).join('\n') : p.text || '')).join('\n'),
        html: () => `<div class="turn-list">${items.map((p, i) => (p.t === 'work' ? stepsHtml(p, `${key}.${i}`) : textHtml(p.text))).join('')}</div>`,
      });
      return `<details class="wk turn-before work-notes" data-k="${esc(key)}" data-lazy="1">${foldLine(title)}</details>`;
    }
    return `<details class="wk turn-before work-notes" data-k="${esc(key)}">${foldLine(title)}<div class="turn-list">${items.map((p, i) => (p.t === 'work' ? stepsHtml(p, `${key}.${i}`) : textHtml(p.text))).join('')}</div></details>`;
  }

  function finishedHtml(all, key, ms) {
    const items = all.flatMap(split);
    let last = items.length - 1;
    while (last >= 0 && items[last].t !== 'text') last -= 1;
    const out = [];
    let held = [], from = 0, timed = false;
    const flush = () => {
      if (!held.length) return;
      const n = stepCount(held);
      const steps = n ? `${n} trin` : held.length === 1 ? '1 arbejdsnote' : `${held.length} arbejdsnoter`;
      out.push(foldHtml(held, `${key}.f${from}`, ms && !timed ? `Arbejdede i ${time(ms)}${n ? ` · ${steps}` : ''}` : steps));
      timed = true;
      held = [];
    };
    items.forEach((p, i) => {
      if (i !== last && isNote(p) && !p.text?.includes('⚠️')) { if (!held.length) from = i; held.push(p); return; }
      flush();
      out.push(itemHtml(p, `${key}.${i}`));
    });
    flush();
    return out.join('');
  }

  // Mens der arbejdes, står det nyeste åbent. Det ældste i et langt svar foldes væk.
  const OPEN = 10;
  function liveItems(items, key) {
    const cut = Math.max(0, items.length - OPEN);
    const old = items.slice(0, cut);
    return { old: old.length ? finishedHtml(old, `${key}.old`, 0) : '', rest: items.slice(cut), cut };
  }

  function userHtml(m, extra = '') {
    const files = (m.attachments || []).map((a) => {
      const ok = window.__ownFile(a.url);
      if (a.is_image && ok) return `<img class="msg-att-img" src="${esc(a.url)}" alt="${esc(window.__raa(a.name))}" loading="lazy" data-pic="${esc(a.url)}">`;
      const inner = `<span class="file-ic">${svg(ICON.read)}</span><span>${esc(a.name)}</span>`;
      return ok ? `<a class="msg-att-file" href="${esc(a.url)}" target="_blank" rel="noopener">${inner}</a>` : `<span class="msg-att-file">${inner}</span>`;
    }).join('');
    const skills = (m.skills || []).map((s) => `<span class="skill-tag">/${esc(s.slug)}</span>`).join('');
    const text = m.content || '';
    const long = text.length > 900 || text.split('\n').length > 14;
    return `${files ? `<div class="msg-att-grid">${files}</div>` : ''}${text || skills ? `<div class="msg-bubble${long ? ' long' : ''}">${skills}<div class="md-body">${md(text)}</div>${long ? '<button type="button" class="more-text">Vis hele</button>' : ''}</div>` : ''}${extra}`;
  }

  // Hvem der svarer, står der kun, når det skifter undervejs, eller når flere arbejder sammen.
  function who(m, info, surface) {
    const p = info(m.provider);
    const model = m.model && m.model !== '<synthetic>' ? window.__modelName?.(m.provider, m.model) || m.model : '';
    const name = ((m.surface || surface) === 'chat' && p?.chat_name) || p?.name || m.provider || '';
    return { name: m.agent_role ? `${m.agent_role} · ${window.__ui.agentName(m.provider)}` : name, model, color: p?.color || 'var(--accent)' };
  }
  const headHtml = (w) => `<div class="msg-head"><span style="--agent:${esc(w.color)}">${esc([w.name, w.model].filter(Boolean).join(' · '))}</span></div>`;

  // Rækkens navn. Flere svar i træk vises som ét og har det første svars navn.
  const WANTS_CODE = /skift\w*\s+(?:fra\s+chat\s+)?(?:over\s+)?til\s+(?:kode|code|agent)|switch\w*\s+(?:from\s+chat\s+)?to\s+(?:code|agent)|(?:gå|flyt)\w*\s+(?:over\s+)?til\s+(?:kode|code|agent)|ikke\s+(?:har\s+)?adgang\s+til\s+(?:dine\s+|brugerens\s+)?(?:filer|projekter|server|terminal|system|disk)|(?:don['’]?t|do\s+not|no)\s+have\s+access\s+to\s+(?:your\s+)?(?:files|projects|server|terminal|system|disk)|(?:kræver|brug\s+for)\s+(?:kode|code|agent)(?:-tilstand)?|(?:gemme|skrive|oprette)\s+(?:den|det|filen|pdf['’]?en)\s+[^.\n]{0,50}(?:kode|code|agent)/i;
  const wantsCode = (text) => Boolean(text && WANTS_CODE.test(text));
  const keyOf = (m, i) => (m.role === 'user' ? `u${m.mid || m.id || i}` : `a${m.id || i}`);

  // Samtalen som rækker. Kun de rækker, der er ændret, tegnes igen, så åbne trin, billeder og markeret tekst får lov at blive.
  function rows(all, { run, queue, info, cwd, surface, resume, limit, keep, target } = {}) {
    const acts = window.__actions;
    // Er der flere svar på et spørgsmål, er kun det valgte med her. Et svar, der er på vej, kan stå midt i samtalen.
    const messages = acts?.path(all, run) || all;
    const serif = (m) => ((m.surface || surface) === 'chat' ? ' serif' : '');
    const alone = (x) => x.provider === 'team' || x.agent_role;
    const newestAsk = messages.findLastIndex((m) => m.role === 'user');

    // Del beskederne op i grupper først, så der kun bygges HTML og rækker for det, der vises.
    const groups = [];
    let running = run;
    for (let i = 0; i < messages.length; i += 1) {
      const m = messages[i];
      if (m.role === 'live') { groups.push({ kind: 'live', alts: m.alts }); running = null; continue; }
      if (m.role === 'user') { groups.push({ kind: 'user', i, m }); continue; }
      let end = i;
      while (!alone(m) && messages[end + 1]?.role === 'assistant' && messages[end + 1].provider === m.provider && !alone(messages[end + 1])) end += 1;
      groups.push({ kind: 'turn', i, end, m });
      i = end;
    }
    if (running && !running.hidden) groups.push({ kind: 'live', alts: null });

    const from = acts?.origin();
    const hasOrigin = Boolean(from);
    const qList = queue || [];
    let qCount = 0;
    const qMeta = qList.map((q) => {
      qCount += 1;
      const offer = q.advice && !q.now ? window.__advisor?.row(q) : null;
      if (offer) qCount += 1;
      return { q, offer };
    });

    const total = (hasOrigin ? 1 : 0) + groups.length + qCount;
    // keep er det antal ældre, der allerede er gemt væk. Kommer der nyt til forneden, må der ikke forsvinde noget foroven:
    // så bliver samtalen pludselig kortere, og en iPhone viser en tom skærm, til man ruller.
    let shownLimit = limit == null ? total : keep == null ? limit : Math.max(Math.min(limit, 24), total - keep);
    if (target) {
      const gIdx = groups.findIndex((g) => {
        if (g.kind === 'user') return g.m === target || (target.id && g.m?.id === target.id);
        if (g.kind === 'turn') {
          for (let k = g.i; k <= g.end; k += 1) {
            if (messages[k] === target || (target.id && messages[k]?.id === target.id)) return true;
          }
        }
        return false;
      });
      if (gIdx >= 0) shownLimit = Math.max(shownLimit, total - ((hasOrigin ? 1 : 0) + gIdx) + 2);
    }

    const hidden = Math.max(0, total - shownLimit);
    const skip = Math.max(0, hidden - (hasOrigin ? 1 : 0));

    let shown = null;
    if (skip > 0) {
      for (let g = skip - 1; g >= 0; g -= 1) {
        const grp = groups[g];
        if (grp.kind !== 'turn') continue;
        let model = '';
        for (let k = grp.end; k >= grp.i; k -= 1) { if (messages[k].model) { model = messages[k].model; break; } }
        const by = who({ ...grp.m, model }, info, surface);
        if (!shown) { shown = by; if (shown.model) break; }
        else if (by.model) { shown = { ...shown, model: by.model }; break; }
      }
    }
    let question = null, current = false;
    for (let g = Math.min(skip, groups.length) - 1; g >= 0; g -= 1) {
      if (groups[g].kind === 'user') { question = groups[g].m; current = groups[g].i === newestAsk; break; }
    }

    const out = [];
    if (!hidden && from) out.push(from);
    for (let g = skip; g < groups.length; g += 1) {
      const grp = groups[g];
      if (grp.kind === 'live') {
        const by = who(run, info, surface);
        out.push({ key: 'live', cls: `assistant live${serif(run)}`, live: run, current, head: !grp.alts && !run.external && !run.panel && run.provider !== 'auto' && shown && shown.name !== by.name ? headHtml(by) : '', under: acts?.pager(grp.alts) || '' });
        continue;
      }
      if (grp.kind === 'user') {
        const m = grp.m;
        question = m; current = grp.i === newestAsk;
        out.push({ key: keyOf(m, grp.i), cls: 'user', copy: m.content, msg: m, question, current, html: userHtml(m, (window.__advisor?.saved(m, current) || '') + (acts?.userFoot(m, current) || '')) });
        continue;
      }
      const { i, end, m } = grp;
      const turn = messages.slice(i, end + 1);
      const asked = messages[i - 1]?.role === 'user' ? messages[i - 1] : null;
      const last = turn[turn.length - 1];
      const going = run?.external && end === messages.length - 1;
      // Trin, der følger lige efter hinanden, er ét sæt.
      const items = [];
      for (const part of turn.flatMap(itemsOf)) {
        const prev = items[items.length - 1];
        if (part.t === 'work' && prev?.t === 'work') items[items.length - 1] = { ...prev, steps: [...prev.steps, ...part.steps] };
        else items.push(part);
      }
      const key = keyOf(m, i);
      const model = [...turn].reverse().find((x) => x.model)?.model || '';
      const by = who({ ...m, model }, info, surface);
      const changed = !last.alts && (m.agent_role || (shown && (shown.name !== by.name || (shown.model && by.model && shown.model !== by.model))));
      const ms = turn.reduce((n, x) => n + (x.duration_ms || 0), 0) || (asked?.created_at && last.created_at ? (last.created_at - asked.created_at) * 1000 : 0);
      const rowLazy = new Map();
      activeLazy = rowLazy;
      let body, think = '';
      try {
        if (going) {
          const { old, rest, cut } = liveItems(items, key);
          body = old + rest.map((p, n) => itemHtml(p, `${key}.${cut + n}`, true)).join('');
        } else body = finishedHtml(items, key, ms);
        const thinking = turn.map((x) => x.thinking).filter(Boolean).join('\n\n');
        if (thinking && !going) {
          const tKey = `${key}.t`;
          rowLazy.set(tKey, { first: 'Tankegang', text: () => thinking, html: () => `<div class="think-body">${esc(thinking)}</div>` });
          think = `<details class="wk think" data-k="${esc(tKey)}" data-lazy="1"><summary><span class="wk-ic">${svg('<path d="M12 4a5.500 5.500 0 0 0-3 10.100V17h6v-2.900A5.500 5.500 0 0 0 12 4zM10 20h4"/>')}</span><span class="wk-txt">Tankegang</span>${CHEV}</summary></details>`;
        }
      } finally {
        activeLazy = null;
      }
      const strip = window.__mediaStrip?.({
        id: last.id, role: 'assistant', content: turn.map((x) => x.content || '').join('\n\n'), media: turn.flatMap((x) => x.media || []),
        tools: items.flatMap((p) => p.steps || []).filter((s) => s.kind === 'edit').map((s) => ({ input: s.detail })),
      }, cwd) || '';
      // Tog en større model over, er det dens svar, der gælder. Hubbens egne linjer hører ikke til svaret.
      const theirs = items.filter((p) => p.t === 'text' && !p.quiet);
      const taken = items.findLastIndex((p) => p.smart), said = theirs.filter((p) => items.indexOf(p) > taken);
      const texts = said.length ? said : theirs;
      const final = texts[texts.length - 1];
      const answer = final?.text || '';
      const copy = texts.filter((p) => p === final || !isAside(p) || p.text.includes('⚠️')).map((p) => p.text).join('\n\n');
      const told = !going && body.includes(`Arbejdede i ${time(ms)}`); // står tiden over svaret, gentages den ikke under det
      const facts = [last.stopped ? 'Stoppet' : '', ms && !told ? time(ms) : '', changed ? '' : by.model].filter(Boolean).join(' · ');
      const newest = end === messages.length - 1 && !run;
      const failed = warnings(answer).length > 1;
      const toCode = surface === 'chat' && newest && !going && !qList.length && !resume && !document.documentElement.classList.contains('is-guest') && wantsCode(answer)
        ? `<div class="msg-to-code"><button type="button" class="u-btn primary" data-to-code>${esc(window.__t('Skift til Kode'))}</button></div>` : '';
      const more = last.interrupted && newest && !qList.length && !resume ? '<button type="button" data-continue>Fortsæt</button>' : '';
      const foot = going ? '' : `<div class="msg-foot">${spark(false)}${copy ? `<button type="button" class="ic" data-copy aria-label="Kopiér svaret" title="Kopiér svaret">${COPY}</button>` : ''}${acts?.foot({ answer, newest, failed }) || ''}${more}<span>${esc(facts)}</span></div>${acts?.verdict(last.id) || ''}`;
      out.push({ key, cls: `assistant${serif(last)}`, copy, msg: last, turn, question, current, lazy: rowLazy.size ? rowLazy : null, html: `${changed ? headHtml(by) : ''}<div class="msg-bubble">${think}${body}${strip}${going ? '' : window.__changes?.line(turn) || ''}</div>${toCode}${acts?.pager(last.alts) || ''}${foot}` });
      shown = by.model || !shown ? by : { ...by, model: shown.model };
    }
    const qStart = Math.max(0, hidden - (hasOrigin ? 1 : 0) - groups.length);
    const paused = new Set(); // grunden står ved den første, der venter på kontoen
    let qi = 0;
    for (const { q, offer } of qMeta) {
      if (q.hold && !q.now) {
        const more = paused.has(q.hold.for);
        paused.add(q.hold.for);
        if (qi >= qStart) {
          const back = q.hold.until && q.hold.until * 1000 < Date.now() ? 'Forbruget skulle være kommet igen.' : q.hold.why;
          const loft = q.hold.kind === 'budget'; // venter på loftet, ikke på en konto
          const acts2 = loft ? '<button type="button" data-q="budget-go">Fortsæt</button><button type="button" data-q="budget-raise">Hæv loft</button><button type="button" data-q="budget-off">Fjern loft</button>' : '<button type="button" data-q="now">Prøv igen</button>';
          const actsHtml = `<div class="q-foot">${more ? '<span>På pause</span>' : `<span class="q-bad">På pause: ${esc(back)}</span>${acts2}`}`
            + `${more || loft || window.__me?.guest ? '' : '<button type="button" data-q="other">Send til en anden</button>'}<button type="button" data-q="edit">Ret</button><button type="button" data-q="drop">Fjern</button></div>`;
          out.push({ key: `u${q.id}`, cls: 'user queued', q: q.id, html: userHtml({ content: q.prompt, attachments: q.attachments }, actsHtml) });
        }
        qi += 1;
        continue;
      }
      if (q.advice && !q.now) { // rådgiveren ser på den. Den er sendt, så den ligner en almindelig besked
        if (qi >= qStart) {
          const actsHtml = `<div class="q-foot">${q.advice.state === 'think' ? '<span class="ad-think">Finder den bedste til opgaven</span><button type="button" data-q="now">Spring over</button>' : ''}<button type="button" data-q="edit">Ret</button></div>`;
          out.push({ key: `u${q.id}`, cls: 'user', q: q.id, html: userHtml({ content: q.prompt, attachments: q.attachments }, actsHtml) });
        }
        qi += 1;
        if (offer) { if (qi >= qStart) out.push(offer); qi += 1; }
        continue;
      }
      if (qi >= qStart) {
        const actsHtml = `<div class="q-foot">${q.error ? `<span class="q-bad">Blev ikke sendt: ${esc(q.error)}</span>` : `<span>${q.pending ? 'Venter på forbindelse' : q.now ? 'Sendes nu' : q.panel ? 'I kø til alle' : q.given && run ? 'Sendt. Claude læser den om lidt' : 'I kø'}</span>`}`
          + `${q.pending ? '<button type="button" data-q="remove">Fjern</button>' : q.now && !q.error ? '' : `<button type="button" data-q="now"><svg class="q-play" aria-hidden="true" viewBox="0 0 24 24" width="12" height="12" fill="currentColor"><path d="M7 4.5v15l12-7.500z"/></svg>${q.error ? 'Prøv igen' : q.given && run ? 'Stop og send nu' : 'Send nu'}</button><button type="button" data-q="edit">Ret</button><button type="button" data-q="drop">Fjern</button>`}</div>`;
        out.push({ key: `u${q.id}`, cls: 'user queued', q: q.id, html: userHtml({ content: q.prompt, attachments: q.attachments }, actsHtml) });
      }
      qi += 1;
    }
    // Det nyeste svar har sine knapper fremme.
    const tail = out.findLast((r) => !r.q);
    if (tail) tail.cls += ' last';
    out.hidden = hidden;
    out.shown = shownLimit;
    return out;
  }

  const calm = matchMedia('(prefers-reduced-motion:reduce)');
  const parse = (html) => { const t = document.createElement('template'); t.innerHTML = html; return t.content; };

  // --- Retter kun det, der er ændret, så åbne trin, billeder, animationer og markeret tekst bliver stående ---
  // Er fresh sat, toner tekst efter tegn nummer fresh.from blødt frem.
  function groups(el, from) {
    const out = [];
    for (let n = from ? from.nextSibling : el.firstChild; n; n = n.nextSibling) {
      const text = n.nodeType === 3 || n.className === 'fresh';
      const last = out[out.length - 1];
      if (text && last?.nodes) { last.nodes.push(n); last.text += n.textContent; } else if (text) out.push({ nodes: [n], text: n.textContent });
      else out.push({ el: n });
    }
    return out;
  }
  const first = (g) => g?.el || g?.nodes[0] || null;
  const drop = (g) => (g.nodes || [g.el]).forEach((n) => n.remove());
  const same = (a, b) => a.nodeName === b.nodeName && a.dataset?.k === b.dataset?.k && a.dataset?.media === b.dataset?.media;

  function morph(el, want, fresh, from = null) {
    const have = groups(el, from);
    let i = 0;
    for (const w of [...want.childNodes]) {
      if (w.nodeType === 3) {
        const run = have[i]?.nodes ? have[i++] : { nodes: [], text: '' };
        grow(el, run, w.data, first(have[i]), fresh);
      } else if (w.nodeType === 1) {
        if (have[i]?.nodes) drop(have[i++]);
        let n = have[i]?.el;
        if (n && same(n, w)) {
          i += 1;
          // Et færdigt stykke kode med farver bliver stående.
          if (n.dataset?.full != null && n.textContent === w.textContent) continue;
          if (w.hasAttribute('data-lazy')) {
            for (const a of w.attributes) if (a.name !== 'data-lazy' && n.getAttribute(a.name) !== a.value) n.setAttribute(a.name, a.value);
            for (const a of [...n.attributes]) if (!w.hasAttribute(a.name) && !['open', 'data-open', 'data-filled', 'data-lazy'].includes(a.name)) n.removeAttribute(a.name);
            if (n.firstElementChild && w.firstElementChild) morph(n.firstElementChild, w.firstElementChild, fresh);
            if (n.open || !n.hasAttribute('data-lazy')) hydrate(n, true);
            continue;
          }
        }
        else { n = w.cloneNode(false); el.insertBefore(n, first(have[i])); }
        for (const a of w.attributes) if (n.getAttribute(a.name) !== a.value) n.setAttribute(a.name, a.value);
        for (const a of [...n.attributes]) if (!w.hasAttribute(a.name) && !['open', 'data-open', 'data-filled'].includes(a.name)) n.removeAttribute(a.name);
        if (!n.hasAttribute('data-filled')) morph(n, w, fresh);
      }
    }
    have.slice(i).forEach(drop);
  }

  function grow(el, run, text, before, fresh) {
    let keep = 0;
    while (keep < text.length && keep < run.text.length && text[keep] === run.text[keep]) keep += 1;
    let extra = run.text.length - keep;
    while (extra > 0) {
      const n = run.nodes[run.nodes.length - 1];
      const size = n.textContent.length;
      if (size <= extra) { n.remove(); run.nodes.pop(); } else n.textContent = n.textContent.slice(0, size - extra);
      extra -= size;
    }
    const add = text.slice(keep);
    const old = fresh ? Math.max(0, Math.min(add.length, fresh.from - fresh.pos - keep)) : add.length;
    if (fresh) fresh.pos += text.length;
    if (old) {
      const n = run.nodes[run.nodes.length - 1];
      if (n?.nodeType === 3) n.textContent += add.slice(0, old); else el.insertBefore(document.createTextNode(add.slice(0, old)), before);
    }
    if (old < add.length) {
      const s = document.createElement('span');
      s.className = 'fresh'; s.textContent = add.slice(old); s.__at = fresh.ts;
      el.insertBefore(s, before);
    }
  }

  function hydrate(d, refresh = false) {
    if (!d || (!refresh && !d.hasAttribute('data-lazy'))) return;
    const rowEl = d.closest('.msg-row');
    const entry = rowEl?.__lazy?.get(d.dataset.k);
    if (!entry) return;
    const prev = activeLazy;
    activeLazy = rowEl.__lazy;
    let innerHtml;
    try { innerHtml = entry.html(); } finally { activeLazy = prev; }
    d.removeAttribute('data-lazy');
    if (d.__lazyHtml === innerHtml) return;
    d.__lazyHtml = innerHtml;
    const sum = d.firstElementChild;
    if (refresh && sum && sum.nextElementSibling) {
      const opened = folds(d);
      morph(d, parse(innerHtml), null, sum);
      opened();
    } else {
      while (sum && sum.nextSibling) sum.nextSibling.remove();
      d.append(parse(innerHtml));
    }
    window.__sprog?.straks?.();
  }

  // Ældre svar er hentet uden udskrifter. Folder man noget ud i et af dem, hentes det hele, og det åbnede tegnes om.
  function complete(d) {
    const rowEl = d.closest('.msg-row');
    if (!(rowEl?.__row?.turn || [rowEl?.__row?.msg]).some((m) => m?.light)) return;
    window.__full?.().then((ok) => {
      if (!ok) return;
      const redo = () => rowEl.querySelectorAll('details[data-k]:not([data-lazy])').forEach((n) => hydrate(n, true));
      if (!later(`full ${d.dataset.k}`, redo)) redo(); // ruller man imens, tegnes rækken først bagefter
    }).catch(() => {}); // uden forbindelse står trinene stadig der, og næste udfoldning prøver igen
  }

  function revealLazy(scope, q) {
    if (!q || !scope) return;
    const norm = (s) => s.toLowerCase().replace(/\u00a0|\n/g, ' ');
    const needle = norm(q).trim();
    if (!needle) return;
    const check = (root) => {
      for (const d of root.querySelectorAll('details[data-lazy]')) {
        const rowEl = d.closest('.msg-row');
        const entry = rowEl?.__lazy?.get(d.dataset.k);
        if (entry && norm(entry.text()).includes(needle)) {
          hydrate(d);
          check(d);
        }
      }
    };
    check(scope);
  }

  function setHtml(el, html) {
    if (el.__html === html) return;
    el.__html = html;
    const opened = folds(el);
    if (el.firstChild) morph(el, parse(html)); else el.innerHTML = html;
    opened();
  }

  // Trin, man har foldet ud, bliver ved med at være det, når de flytter plads: først hedder de live.3, så live.old.f3 og til sidst a7.f3.
  function folds(el) {
    const rowEl = el.closest?.('.msg-row') || el;
    const stepTxt = (n) => (n.matches('.wk-step') ? n : n.querySelector('.wk-step') || n).querySelector('.wk-txt')?.textContent
      || rowEl?.__lazy?.get(n.dataset.k)?.first
      || n.querySelector('.wk-txt')?.textContent;
    const name = (n) => `${n.dataset.k.replace(/^[^.]+\.(old\.)?f?/, '')} ${stepTxt(n)}`;
    const open = new Set([...el.querySelectorAll('details[open][data-k]')].map(name));
    return () => {
      if (!open.size) return;
      const restore = (root) => {
        for (const n of root.querySelectorAll('details[data-k]:not([open])')) {
          if (!open.has(name(n))) continue;
          n.open = true;
          hydrate(n);
          n.getAnimations({ subtree: true }).forEach((a) => a.finish());
          restore(n);
        }
      };
      restore(el);
    };
  }

  // --- Rulning. Man følger med det nyeste, til man selv ruller op. Så står teksten helt stille ---
  const box = document.getElementById('chat-messages');
  let stick = true, touching = false, gliding = 0, seen = {}, grip = 0, gripAt = 0;
  const left = () => box.scrollHeight - box.clientHeight - box.scrollTop;
  // Mens en finger, et skub eller et hjul flytter siden, må intet andet skrive til rulningen. På en iPhone ruller skærmen selv,
  // og så hopper den tilbage til et sted, den har forladt. Det, der skal tegnes imens, venter, til siden ligger stille.
  let coasting = false, resting = 0;
  const waitingFor = new Map();
  const moving = () => touching || coasting;
  function settled() {
    clearTimeout(resting);
    touching = coasting = false;
    const work = [...waitingFor.values()];
    waitingFor.clear();
    for (const run of work) run();
    follow();
  }
  function rest(ms) {
    clearTimeout(resting);
    resting = setTimeout(() => { if (!touching) settled(); }, ms);
  }
  // Siger ja, når arbejdet er gemt til siden ligger stille. Det samme arbejde gemmes kun én gang.
  function later(name, work) {
    if (!moving()) return false;
    waitingFor.set(name, work);
    return true;
  }
  const note = () => { seen = { top: box.scrollTop, all: box.scrollHeight, view: box.clientHeight }; };
  function toEnd(smooth) { stick = true; if (moving()) settled(); if (smooth) { follow(); return; } box.scrollTop = box.scrollHeight; note(); }
  // Mens man markerer tekst, må den ikke rykke sig.
  const picking = () => { const s = getSelection(); return !s.isCollapsed && box.contains(s.anchorNode); };
  let picked = false;
  document.addEventListener('selectionchange', () => { const now = picking(); if (picked && !now) follow(); picked = now; });
  function follow() {
    if (!stick || moving() || picking()) return;
    // Beskeder i kø skal stå stille, så man kan ramme knapperne. Så rykker teksten i stedet en linje ad gangen.
    if (box.querySelector('.queued')) { if (left() >= 1) toEnd(); } else gliding ||= requestAnimationFrame((ts) => glide(ts, ts - 16));
  }
  function glide(ts, before) {
    gliding = 0;
    const over = left();
    if (!stick || moving() || picking() || over < 1) return;
    if (calm.matches || over > box.clientHeight * 2) { toEnd(); return; }
    const top = box.scrollTop;
    box.scrollTop = top + Math.max(1, over * (1 - Math.exp((before - ts) / 90)));
    note();
    if (box.scrollTop > top) gliding = requestAnimationFrame((next) => glide(next, ts));
  }
  box.addEventListener('scroll', () => {
    if (coasting) rest(180);
    const top = box.scrollTop, same = box.scrollHeight >= seen.all - 1 && box.clientHeight === seen.view;
    // Fingerens eget startpunkt: der kan blive tegnet om midt i et langsomt træk.
    if (touching) grip = Math.max(grip, top);
    if (left() < 1) stick = true;
    else if (touching && top < grip - 2) stick = false;
    // Kun en, der ruller, flytter teksten op, uden at indhold eller højde er ændret. Det gælder også helt nede ved bunden,
    // ellers trækker siden ned, mens fingeren trækker op.
    else if (same && top < seen.top - 2) stick = false;
    else if (left() < 24 && top > seen.top) stick = true;
    else if (stick && same && top < seen.top) return; // et langsomt træk tælles sammen, til det er tydeligt
    note();
  }, { passive: true });
  box.addEventListener('wheel', (e) => { if (e.deltaY < 0 && box.scrollTop > 0) stick = false; coasting = true; rest(180); }, { passive: true });
  const lifted = (e) => {
    if (!touching || e.touches?.length) return;
    touching = false;
    coasting = true;
    rest(Math.abs(box.scrollTop - gripAt) > 1 ? 180 : 60);
  };
  box.addEventListener('touchstart', (e) => {
    if (!touching) gripAt = grip = box.scrollTop;
    touching = true;
    // Er det, man rørte ved, taget væk imens, når slippet kun frem til det selv.
    for (const ev of ['touchend', 'touchcancel']) e.target.addEventListener(ev, lifted, { passive: true, once: true });
  }, { passive: true });
  for (const ev of ['touchend', 'touchcancel']) box.addEventListener(ev, lifted, { passive: true });
  document.addEventListener('visibilitychange', () => { if (document.hidden && moving()) settled(); });
  let tall = 0;
  new ResizeObserver(() => {
    if (stick) { note(); follow(); }
    if (Math.abs(box.clientHeight - tall) > 100) wake(); // tastaturet
    tall = box.clientHeight;
  }).observe(box);

  // Ændrer noget højde, fordi man trykkede på det, bliver toppen af det stående. Med show kommer toppen frem, hvis den er rullet forbi.
  function steady(el, change, show) {
    const edge = box.getBoundingClientRect().top;
    const at = el.getBoundingClientRect().top;
    change();
    if (!box.contains(el)) return;
    const now = el.getBoundingClientRect();
    box.scrollTop += now.top - (at < edge && (show || now.bottom < edge + 60) ? edge : at);
    stick = stick && left() < 24;
    note();
  }

  // Læser man længere oppe, skal den øverste synlige tekst blive, hvor den er, når noget over den ændrer højde.
  function hold() {
    const edge = box.getBoundingClientRect().top;
    const TEXT = '.md-body, .live-work, .wk', texts = () => box.querySelectorAll(`${TEXT}, .md-body > *`);
    const seenIn = (list) => [...list].find((n) => n.getClientRects().length && n.getBoundingClientRect().bottom > edge + 4);
    let el = null;
    for (const row of box.children) {
      if (row.getBoundingClientRect().bottom <= edge + 4 || !(el = seenIn(row.querySelectorAll(TEXT)))) continue;
      if (el.matches('.md-body')) el = seenIn(el.children) || el; // afsnittet, ikke hele svaret: det kan vokse oven over det, man læser
      break;
    }
    if (!el) return () => {};
    const at = el.getBoundingClientRect().top;
    const start = el.textContent.slice(0, 60);
    // Er teksten tegnet på ny, er det den nærmeste med samme begyndelse. Den samme tekst kan også stå i en helt anden besked.
    const again = () => {
      let best = null, off = box.clientHeight;
      if (start.trim()) for (const n of texts()) {
        if (!n.getClientRects().length || !n.textContent.startsWith(start)) continue;
        const far = Math.abs(n.getBoundingClientRect().top - at);
        if (far < off) { best = n; off = far; }
      }
      return best;
    };
    return () => {
      const now = el.isConnected ? el : again();
      const moved = now ? now.getBoundingClientRect().top - at : 0;
      // Skrives der til rulningen uden grund, går den i stå under fingeren på en iPhone.
      if (Math.abs(moved) >= 1) box.scrollTop += moved;
      note();
    };
  }

  // Arbejde, der kan ændre højder i samtalen: det venter på fingeren, og bagefter står det, man læser, samme sted.
  function calmly(name, work) {
    if (later(name, () => calmly(name, work))) return;
    const back = stick ? null : hold();
    work();
    if (back) back(); else follow();
  }

  // En iPhone kan blive ved med at vise et sted, der ikke er der mere, når samtalen bliver kortere, eller tastaturet lukker.
  // Den tegner først igen, når der bliver rullet. Derfor rulles der et enkelt punkt frem og tilbage.
  const finger = matchMedia('(pointer:coarse)');
  let waking = 0;
  function wake() {
    if (!finger.matches || waking || picking()) return;
    waking = requestAnimationFrame(() => {
      const top = box.scrollTop;
      if (moving() || top < 2) { waking = 0; return; }
      box.scrollTop = top - 1;
      note();
      waking = requestAnimationFrame(() => {
        waking = 0;
        if (moving()) return;
        if (stick) toEnd(); else { box.scrollTop = top; note(); }
      });
    });
  }

  function paint(list) {
    const before = box.scrollHeight;
    paintRows(list);
    if (box.scrollHeight < before - 1) wake();
  }
  function paintRows(list) {
    const still = stick ? null : hold();
    const have = new Map([...box.children].filter((n) => n.dataset?.key).map((n) => [n.dataset.key, n]));
    // Er svaret lige blevet færdigt, bliver rækken, det blev skrevet i, til det færdige svar.
    const live = have.get('live');
    const done = live && list.findLast((r) => !r.q && !r.live && r.cls.startsWith('assistant') && !have.has(r.key));
    let from = null, opened = null;
    const crew = done && live.__run?.panel && !live.__run.panel.team;
    if (done && !list.some((r) => r.live)) {
      from = [...live.querySelectorAll('.md-body')].pop()?.getBoundingClientRect().top;
      have.delete('live');
      have.set(done.key, live);
      live.dataset.key = done.key;
      live.removeAttribute('id');
      live.__run = live.__html = null;
      const code = window.__code.keep(live), steps = folds(live);
      opened = () => { code(); steps(); };
      live.replaceChildren();
    }
    const keys = new Set(list.map((r) => r.key));
    [...box.children].forEach((n) => { if (!keys.has(n.dataset?.key)) n.remove(); });
    let at = box.firstElementChild;
    for (const row of list) {
      let el = have.get(row.key);
      if (!el) {
        el = document.createElement('div');
        el.dataset.key = row.key;
      }
      const cls = `msg-row ${row.cls}`;
      if (el.className !== cls) el.className = cls;
      if (row.live) liveRow(el, row.live, row.head, row.under);
      else {
        el.__lazy = row.lazy || null;
        setHtml(el, row.html);
      }
      if (el === live) opened?.();
      el.__copy = row.copy; el.__q = row.q; el.__row = row;
      if (el !== at) box.insertBefore(el, at); else at = at.nextElementSibling;
    }
    box.parentElement?.classList.toggle('has-alt', list.some((r) => (r.html && r.html.includes('alt-wrap')) || (r.under && r.under.includes('alt-wrap'))));
    window.__sprog?.straks?.();
    if (still) { still(); return; }
    if (crew) {
      // Svar fra flere kommer på én gang. De skal læses fra begyndelsen, så spørgsmålet bliver stående øverst.
      stick = false;
      box.scrollTop += live.previousElementSibling.getBoundingClientRect().top - box.getBoundingClientRect().top - parseFloat(getComputedStyle(box).paddingTop);
      note();
      if (!calm.matches) live.firstElementChild?.animate([{ opacity: 0 }, { opacity: 1 }], 240);
      return;
    }
    note();
    const text = from != null && !calm.matches && [...live.querySelectorAll('.md-body')].pop();
    const moved = text ? from - text.getBoundingClientRect().top : 0;
    const below = [];
    for (let n = text; n; n = n.nextElementSibling) below.push(n);
    if (Math.abs(moved) > 4 && Math.abs(moved) < box.clientHeight) for (const n of [...below, live.querySelector(':scope > .msg-foot')]) n?.animate([{ transform: `translateY(${moved}px)` }, { transform: 'none' }], { duration: 280, easing: 'cubic-bezier(.32,.72,0,1)' });
    follow();
  }

  // --- Det svar, der er ved at blive til ---
  function liveRow(el, run, head, under = '') {
    if (el.__run !== run || el.__head !== head) {
      el.__run = run;
      el.__head = head;
      run.instant = true; // det, der allerede er skrevet, skrives ikke forfra
      el.id = 'live-run-row';
      el.innerHTML = `${head}<div class="msg-bubble"><div class="live-panel"></div><div class="live-old"></div><div class="live-parts"></div></div>
        <div class="live-foot">${spark(true)}<span id="live-status" class="shine" role="status"></span><span id="live-timer"></span></div>${under}`;
    }
    syncLive(el, run);
  }

  function doing(run) {
    if (run.asks?.length) return 'Venter på dit svar';
    const parts = run.parts || [];
    const last = parts[parts.length - 1];
    const step = last?.t === 'work' && [...last.steps].reverse().find((s) => !s.done);
    if (step) return now(step);
    if (last?.t === 'text' && /^Skriver/.test(run.status || '')) return 'Skriver';
    return String(run.status || 'Tænker').replace(/(\.\.\.|…)$/, '');
  }

  function paintLive(el, run) {
    if (later('live', () => { if (el.isConnected && el.__run === run) paintLive(el, run); })) return;
    const still = stick ? null : hold();
    syncLive(el, run);
    still?.();
  }
  function syncLive(el, run) {
    const opened = folds(el);
    const liveLazy = new Map();
    el.__lazy = liveLazy;
    activeLazy = liveLazy;
    let old, rest, cut, partsHtml;
    try {
      ({ old, rest, cut } = liveItems(run.parts || [], 'live'));
      partsHtml = rest.map((p) => (p && p.t !== 'text' ? itemHtml(p, `live.${cut + rest.indexOf(p)}`, true) : null));
    } finally {
      activeLazy = null;
    }
    setHtml(el.querySelector('.live-old'), old);
    setHtml(el.querySelector('.live-panel'), window.__raad?.lines(run.panel) || '');
    const list = el.querySelector('.live-parts');
    const have = new Map([...list.children].map((n) => [Number(n.dataset.at), n]));
    have.forEach((n, at) => { if (at < cut || at >= cut + rest.length) n.remove(); });
    rest.forEach((p, i) => {
      if (!p) return;
      const at = cut + i;
      const text = p.t === 'text';
      let node = have.get(at);
      if (!node) {
        node = document.createElement('div');
        node.dataset.at = at;
        node.className = text ? 'md-body' : p.t === 'said' ? 'live-said' : 'live-work';
        list.insertBefore(node, [...list.children].find((n) => Number(n.dataset.at) > at) || null);
      }
      if (text) typing(node, warnings(p.text, true).filter(Boolean).join('\n\n'), i === rest.length - 1 && !run.instant);
      else setHtml(node, partsHtml[i]);
    });
    opened();
    run.instant = false;
    const st = el.querySelector('#live-status');
    const words = doing(run);
    if (st.textContent !== words) st.textContent = words;
    tick(el, run);
    follow();
  }

  function tick(el, run) {
    const t = el.querySelector('#live-timer');
    const s = Math.floor((Date.now() - (run.startedAt || Date.now())) / 1000);
    if (t) t.textContent = s < 3 ? '' : s < 60 ? `${s} s` : `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
  }
  window.__every(() => { const el = document.getElementById('live-run-row'); if (el?.__run) tick(el, el.__run); }, 1000);

  // Teksten kommer i klumper. Den vises i et jævnt tempo, og de nyeste ord toner frem.
  const FADE = 420;
  const typers = new Set();
  let waiting = [], lastFrame = 0;
  function typing(node, text, animate) {
    // done er antallet af tegn i færdige afsnit, og end er det sidste element i dem. De røres ikke igen.
    const t = node.__type ||= { node, text: '', shown: 0, done: 0, end: null };
    if (!text.startsWith(t.text.slice(0, t.shown))) { t.shown = 0; t.done = 0; t.end = null; t.code = null; }
    t.text = text;
    if (!animate || calm.matches || document.hidden) {
      typers.delete(t);
      if (t.shown < text.length || t.full !== text) { t.shown = text.length; draw(t, 0); t.full = text; }
      return;
    }
    if (t.shown >= text.length) return;
    if (!typers.size) requestAnimationFrame(frame);
    typers.add(t);
  }
  function frame(ts) {
    if (typers.size) requestAnimationFrame(frame);
    if (typers.size && ts - lastFrame < 30) return;
    const dt = Math.min(200, ts - lastFrame) / 1000;
    lastFrame = ts;
    for (const t of typers) {
      if (!t.node.isConnected) { typers.delete(t); continue; }
      const rest = t.text.length - t.shown;
      if (rest > 0) {
        // Jo mere der venter, jo hurtigere. Så hænger visningen aldrig bagefter.
        const speed = waiting.length ? Math.max(300, rest / 0.15) : Math.max(70, rest / 0.45);
        t.shown = Math.min(t.text.length, t.shown + Math.max(2, Math.ceil(speed * dt)));
        if (/[\uD800-\uDBFF]/.test(t.text[t.shown - 1])) t.shown += 1;
        t.drawn = ts;
        draw(t, ts);
      } else {
        settle(t.node, ts);
        if (ts - t.drawn <= FADE) continue;
        typers.delete(t);
        // Står svaret stille på noget, der ligner starten på en liste, er det nok bare teksten. Så vises den.
        if (/(^|\n)[ \t]*([-*•]|\d+[.)]|#{1,6}|>|[-*]{2,})[ \t]*$/.test(t.text.slice(-12))) draw(t, 0);
      }
    }
    if (![...typers].some((t) => t.shown < t.text.length)) waiting.splice(0).forEach((ok) => ok());
    follow();
  }
  // Ord, der er tonet færdig, bliver til almindelig tekst.
  function settle(node, ts) {
    node.querySelectorAll('.fresh').forEach((s) => {
      if (ts - s.__at < FADE) return;
      if (s.previousSibling?.nodeType === 3) { s.previousSibling.textContent += s.textContent; s.remove(); } else s.replaceWith(s.textContent);
    });
  }
  // Et stykke tekst midt i en sætning: halvfærdige tegn for fed, kode, links og lister må ikke blinke forbi.
  function tidy(text) {
    let s = text.replace(/(^|\n)[ \t]*`{1,2}$/, '$1');
    const open = window.__code.fence(s);
    // Sproget efter hegnet skrives først, når linjen er færdig.
    if (open && /^[ \t]*`+[ \t]*spoerg\b/i.test(s.slice(open.at))) return s.slice(0, open.at); // boksen vises, når den er skrevet færdig
    if (open && s.includes('\n', open.at)) return s;
    if (open) s = s.slice(0, open.at);
    s = s.replace(/(^|\n)[ \t]*([-*•]|\d+[.)]|#{1,6}|>|[-*]{2,})[ \t]*$/, '$1').replace(/\[([^\]\n]*)(\]\([^)\n]*)?$/, '$1');
    const at = s.lastIndexOf('\n') + 1;
    let line = s.slice(at);
    if ((line.match(/`/g) || []).length % 2) line = line.endsWith('`') ? line.slice(0, -1) : `${line}\``;
    const plain = line.replace(/`[^`]*`/g, '');
    if ((plain.match(/\*\*/g) || []).length % 2) line = /\*\*$/.test(line) ? line.slice(0, -2) : `${line.replace(/\s*\*?$/, '')}**`;
    return s.slice(0, at) + line;
  }
  function draw(t, ts) {
    settle(t.node, ts || Infinity);
    const text = t.text.slice(0, t.shown);
    const show = (part, whole) => {
      let from = 0;
      for (let n = t.end ? t.end.nextSibling : t.node.firstChild; n; n = n.nextSibling) from += n.textContent.length;
      morph(t.node, parse(window.__markdown(whole ? part : tidy(part), false)), ts ? { from, pos: 0, ts } : null, t.end);
    };
    for (;;) {
      const rest = text.slice(t.done);
      const code = window.__code.starts(rest);
      if (code && !code.closed && !/^\s*(html|svg|xml|mermaid|spoerg)\b/i.test(code.info) && !/^\s*</.test(rest.slice(code.from, code.from + 40))) {
        // En åben kodeblok skriver selv sine linjer, så en lang blok ikke tegnes forfra for hvert ord.
        if (t.code?.at !== t.done) {
          show(rest.slice(0, code.from), true);
          t.code = { at: t.done, write: window.__code.writer(t.end ? t.end.nextSibling : t.node.firstChild) };
        }
        t.code.write(rest.slice(code.from).replace(/(^|\n)[ \t]*`{1,2}$/, '$1'), (el, html) => morph(el, parse(html), ts ? { from: el.textContent.length, pos: 0, ts } : null));
        return;
      }
      if (code && t.code?.at === t.done) { t.code.write(rest.slice(code.from, code.to), (el, html) => { morph(el, parse(html)); el.dataset.full = ''; }); t.code = null; }
      const cut = code ? code.end : cutAt(rest);
      if (!cut) { show(rest, !ts && t.shown >= t.text.length); return; }
      show(rest.slice(0, cut), true);
      t.end = t.node.lastChild;
      t.done += cut;
    }
  }
  // Et afsnit er færdigt ved en tom linje, der ikke står inde i kode eller en liste, og lige før en kodeblok.
  function cutAt(text) {
    let open = null, seen = 0; // hegnene læses kun én gang
    const inCode = (to) => { open = window.__code.fence(text.slice(seen, to), open); seen = to; return open; };
    for (const m of text.matchAll(/\n(?=\n|```)/g)) {
      const next = text.slice(m.index + 1);
      if (!next.trim() || inCode(m.index)) continue;
      if (next[0] === '`') return m.index + 1;
      if (/^\s*([-*•]|\d+[.)]?)(\s|$)/.test(next) || /^\n\s/.test(next)) continue;
      return m.index + 2;
    }
    if (text.length < 6000) return 0;
    // En meget lang liste deles mellem to punkter, så den ikke tegnes forfra for hvert ord.
    const item = /\n(?=(?:[-*•]|\d+[.)]) )/g;
    item.lastIndex = 4000;
    open = null; seen = 0;
    for (let m = item.exec(text); m; m = item.exec(text)) if (!inCode(m.index)) return m.index + 1;
    return 0;
  }
  // Skriver resten færdig, før det færdige svar tager over.
  const finish = () => new Promise((ok) => {
    if (document.hidden || ![...typers].some((t) => t.shown < t.text.length)) { ok(); return; }
    waiting.push(ok);
    setTimeout(ok, 700);
  });

  // --- Knapper i samtalen ---
  async function copyText(text) {
    // Uden https findes udklipsholderen ikke, og inde i andre sider kan den være spærret. Så kopieres der på den gamle måde.
    try { return await navigator.clipboard.writeText(text); } catch {}
    const t = document.createElement('textarea'), was = document.activeElement;
    t.value = text; t.readOnly = true; t.style.cssText = 'position:fixed;top:0;left:0;opacity:0;font-size:16px';
    (document.querySelector('dialog:modal') || document.body).append(t);
    t.focus({ preventScroll: true }); t.setSelectionRange(0, text.length);
    const ok = document.execCommand('copy');
    t.remove(); was?.focus?.({ preventScroll: true });
    if (!ok) throw new Error('Kunne ikke kopiere');
  }
  document.addEventListener('click', (e) => {
    const copy = e.target.closest?.('[data-copy], [data-copy-code], [data-copy-quote], [data-copy-table]');
    if (copy) {
      const text = 'copyCode' in copy.dataset ? copy.closest('.code-wrap').querySelector('code').textContent : 'copyQuote' in copy.dataset ? copy.closest('blockquote').innerText.trim() : copy.closest('.msg-row')?.__copy || '';
      ('copyTable' in copy.dataset ? window.__code.copyTable(copy.closest('.md-table')) : copyText(text)).then(() => {
        copy.innerHTML = DONE; copy.classList.add('ok');
        setTimeout(() => { copy.innerHTML = COPY; copy.classList.remove('ok'); }, 1400);
      }).catch(() => window.__ui.toast('Der kunne ikke kopieres. Hold på teksten for at markere den.', true));
      return;
    }
    if (e.target.closest?.('[data-continue]')) { window.__continue?.(); return; }
    if (e.target.closest?.('[data-to-code]')) { window.__switchToCode?.(); return; }
    const more = e.target.closest?.('.more-text');
    if (more) { more.textContent = more.parentElement.classList.toggle('all') ? 'Vis mindre' : 'Vis hele'; return; }
    const q = e.target.closest?.('[data-q]');
    if (q) { window.__queueAct?.(q.dataset.q, q.closest('.msg-row').__q); return; }
    const pic = e.target.closest?.('[data-pic]');
    if (pic) {
      const all = [...(pic.closest('.msg-att-grid')?.querySelectorAll('[data-pic]') || [pic])];
      window.__viewPictures?.(all.map((i) => ({ url: i.dataset.pic, name: i.alt })), all.indexOf(pic), pic);
    }
  });

  box.addEventListener('click', (e) => {
    const sum = e.target.closest?.('details[data-k] > summary');
    if (sum && !sum.parentElement.open) { hydrate(sum.parentElement); complete(sum.parentElement); }
  });
  box.addEventListener('toggle', (e) => {
    const d = e.target;
    if (d.matches?.('details[data-lazy]') && d.open) { hydrate(d); complete(d); }
  }, true);

  window.__story = { copyText, keyOf, rows, paint, paintLive, revealLazy, finish, follow, sticks: () => stick, still: () => !moving(), later, calmly, steady, toEnd, letGo: () => { stick = false; if (moving()) settled(); }, spark, time, svg, ICON, COPY, doing, now, past, summary };
})();
