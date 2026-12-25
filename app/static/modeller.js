// Model- & Token-oversigt: hvad hver model er bedst til, hvorfor man bør vælge den, og hvor meget token-/kvoteforbrug den trækker.
(() => {
  const ui = window.__ui, S = window.__chatState;
  if (!ui || !S) return;
  const { $, el } = ui;

  const TASKS = [
    ['all', 'Alle modeller'],
    ['easy', 'Lette spørgsmål & småting'],
    ['daily', 'Hverdagskode & UI'],
    ['hard', 'Svær arkitektur & fejl'],
    ['multi', 'Store opgaver (flere dele)'],
  ];

  // Viden om modellernes styrker, grund til valg og relative token-/kvotetræk (tier 0..5).
  const GUIDE = [
    {
      bucket: 'auto:smart',
      family: 'auto',
      provider: 'auto',
      model: 'smart',
      effort: 'medium',
      name: 'Smart (3 trin på tværs af agenter)',
      sub: 'Automatisk model- og kvotevalg',
      tier: 2,
      cost: 'Lavt–mellem · sparer automatisk',
      tasks: ['easy', 'daily', 'hard'],
      good: 'Hverdagens bedste standard til både spørgsmål, kodning og fejlfinding.',
      why: 'Starter billigt (Helium/Haiku til småting, Sonnet/Carbon til det meste), fordeler over dine ledige kvoter og skifter kun op til Opus eller Orchestrator, når opgaven er svær eller går i stå.',
    },
    // --- Claude ---
    {
      bucket: 'claude:haiku',
      family: 'claude',
      match: 'haiku',
      effort: 'low',
      name: 'Claude Haiku 5.5',
      sub: 'Hurtig letvægtsmodel',
      tier: 1,
      cost: 'Meget lavt · ~1×',
      tasks: ['easy'],
      good: 'Korte spørgsmål, opslag, status, små tekstrettelser og hurtige tjek.',
      why: 'Svarer på få sekunder og bruger kun en brøkdel af din 5-timers Claude-kvote.',
    },
    {
      bucket: 'claude:sonnet',
      family: 'claude',
      match: 'sonnet',
      effort: 'medium',
      name: 'Claude Sonnet 5.6',
      sub: 'Stærk arbejdshest til det meste',
      tier: 3,
      cost: 'Mellem · ~3×',
      tasks: ['daily'],
      good: 'Almindelig kodning, UI-rettelser, scripts, tests, gennemgang af filer og billeder.',
      why: 'Klarer ~85 % af alle kodeopgaver lige så godt som Opus, men rækker ca. 3 gange længere på kvoten.',
    },
    {
      bucket: 'claude:opus',
      family: 'claude',
      match: 'opus',
      effort: 'high',
      name: 'Claude Opus 5.6',
      sub: 'Claudes stærkeste tænker',
      tier: 4,
      cost: 'Højt · ~9× (med Ultracode ~20×)',
      tasks: ['hard', 'multi'],
      good: 'Kompleks arkitektur, sikkerhed, svære race conditions og fejl Sonnet ikke fandt.',
      why: 'Dybeste ræsonnement hos Claude og kan bruge Ultracode (flere hjælpere samtidig) på store opgaver — men brug den målrettet, da den spiser 5-timers kvoten hurtigt.',
    },
    {
      bucket: 'claude:fable',
      family: 'claude',
      match: 'fable',
      effort: 'high',
      name: 'Claude Fable 5.2',
      sub: 'Specialmodel med egen ugekvote',
      tier: 5,
      cost: 'Meget højt · ~20×+',
      tasks: ['hard'],
      good: 'Kun til de allersværeste nødsituationer eller tunge skrive-/designopgaver.',
      why: 'Den absolut dyreste model i tokens — Smart vælger den aldrig automatisk.',
    },
    // --- Gemini / Antigravity ---
    {
      bucket: 'agy:helium',
      family: 'agy',
      match: 'helium',
      effort: 'low',
      name: 'Gemini Helium',
      sub: 'Lynhurtig udfører · Gemini-kvote',
      tier: 1,
      cost: 'Meget lavt · ~1×',
      tasks: ['easy', 'daily'],
      good: 'Hurtige opslag, små kodeændringer, tests, oprydning og parallelle delopgaver.',
      why: 'Bygget til høj fart og lavt tokenforbrug — skåner både Claude-kvoten og de store modeller.',
    },
    {
      bucket: 'agy:carbon',
      family: 'agy',
      match: 'carbon',
      effort: 'medium',
      name: 'Gemini Carbon',
      sub: 'Allround frontier-model · Gemini-kvote',
      tier: 2,
      cost: 'Lavt–mellem · ~2,5×',
      tasks: ['easy', 'daily'],
      good: 'Daglig kodning, UI-arbejde, fejlsøgning over få filer og resuméer.',
      why: 'Rigtig god balance mellem fart, kvalitet og lavt kvote-træk på din Google-konto.',
    },
    {
      bucket: 'agy:orchestrator-neon',
      family: 'agy',
      match: 'orchestrator-neon',
      effort: '',
      agentOnly: true,
      name: 'Orchestrator (Neon + Helium)',
      sub: '2-model samarbejde · Gemini-kvote',
      tier: 2,
      cost: 'Lavt–mellem · sparer ~40–50 %',
      tasks: ['daily', 'hard', 'multi'],
      good: 'Større features, refaktorering og fejlfinding på tværs af flere filer.',
      why: 'Gemini Neon lægger planen og kontrollerer resultatet, mens hurtige Gemini Helium laver selve filredigeringerne og prøverne — topkvalitet til langt færre tokens end Neon alene.',
    },
    {
      bucket: 'agy:orchestrator-opus',
      family: 'agy',
      match: 'orchestrator-opus',
      effort: '',
      agentOnly: true,
      name: 'Orchestrator (Opus + Helium)',
      sub: 'Claude Opus planlægger · Gemini Helium udfører',
      tier: 3,
      cost: 'Mellem · deler over 2 kvoter',
      tasks: ['daily', 'hard', 'multi'],
      good: 'Svære bygge- og kodeopgaver, hvor du vil have Opus-hjerne uden fuld Opus-regning.',
      why: 'Kombinerer Claude Opus 5.5 (plan & review på Antigravitys Claude-kvote) med Gemini Helium (hurtig udførelse på Gemini-kvoten) — aflaster din almindelige Claude-konto helt.',
    },
    {
      bucket: 'agy:neon',
      family: 'agy',
      match: 'gemini-4-neon',
      effort: 'high',
      name: 'Gemini Neon',
      sub: 'Googles stærkeste · op til 512K kontekst',
      tier: 4,
      cost: 'Højt · ~8×',
      tasks: ['hard'],
      good: 'Meget store kodebaser/logs, svær arkitektur, billeder, video og dyb analyse.',
      why: 'Kæmpe hukommelse og dyb tænkning (`Høj` / `Ekstra`) på Gemini-kvoten, når hvert eneste skridt kræver fuld styrke.',
    },
    {
      bucket: 'agy:claude-sonnet',
      family: 'agy',
      match: 'claude-sonnet',
      effort: 'medium',
      agentOnly: true,
      name: 'Claude Sonnet 5.5 (i Gemini)',
      sub: 'Separat Claude/GPT-kvote hos Google',
      tier: 3,
      cost: 'Mellem · ~3×',
      tasks: ['daily'],
      good: 'Almindelig kode og fejlfinding, når din primære Claude-konto skal spares.',
      why: 'Trækker på Antigravitys separate Claude/GPT-pulje i stedet for dit direkte Claude-abonnement.',
    },
    {
      bucket: 'agy:claude-opus',
      family: 'agy',
      match: 'claude-opus',
      effort: 'high',
      agentOnly: true,
      name: 'Claude Opus 5.5 (i Gemini)',
      sub: 'Separat Claude/GPT-kvote hos Google',
      tier: 4,
      cost: 'Højt · ~9×',
      tasks: ['hard'],
      good: 'Tunge Opus-opgaver kørt direkte på Antigravitys Claude/GPT-kvote.',
      why: 'Ekstra Opus-reserve når dit almindelige Claude-forbrug er lavt (vælg gerne Orchestrator (Opus) for at spare endnu mere).',
    },
    // --- ChatGPT / Codex ---
    {
      bucket: 'codex:astra',
      family: 'codex',
      match: 'astra',
      fallbackFirst: true,
      effort: 'medium',
      name: 'ChatGPT / GPT-6.3 Astra',
      sub: 'OpenAIs topmodel til kode og ræsonnement',
      tier: 3,
      cost: 'Skalerer med Indsats (Lav ~1× · Mellem ~3× · Høj ~9×)',
      tasks: ['easy', 'daily', 'hard'],
      good: 'Skarp logik, fejlsøgning i backend/scripts, kodegennemgang (second opinion) og bred problemløsning.',
      why: 'Én model der dækker alle tre trin via Indsats — skru ned på Lav til hurtige spørgsmål og op på Høj ved svære fejl.',
    },
    {
      bucket: 'codex:sol',
      family: 'codex',
      match: 'sol',
      effort: 'medium',
      name: 'ChatGPT / GPT Sol',
      sub: 'Balanceret ChatGPT-model',
      tier: 2,
      cost: 'Lavt–mellem · ~2×',
      tasks: ['daily'],
      good: 'Almindelig kode, tekst og hurtig gennemgang.',
      why: 'Lettere og hurtigere alternativ på ChatGPT-kvoten.',
    },
    {
      bucket: 'codex:luna',
      family: 'codex',
      match: 'luna',
      effort: 'low',
      name: 'ChatGPT / GPT Luna',
      sub: 'Hurtig mini-model hos ChatGPT',
      tier: 1,
      cost: 'Meget lavt · ~1×',
      tasks: ['easy'],
      good: 'Små opslag, korte svar og hurtige omskrivninger.',
      why: 'Bruger minimalt af din ugentlige ChatGPT-kvote.',
    },
  ];

  const FAMILY_HEADERS = [
    ['auto', '⚡ Smart (automatisk)', '#f59e0b'],
    ['claude', 'Claude', '#d97757'],
    ['agy', 'Gemini (Antigravity)', '#6a9bcc'],
    ['codex', 'ChatGPT (Codex)', '#10a37f'],
    ['ollama', 'Ollama (lokalt på egen server)', '#a19e94'],
  ];

  const fmtTokens = (n) => {
    if (!n) return '0';
    if (n >= 1e6) return `${(n / 1e6).toLocaleString('da-DK', { maximumFractionDigits: 1 })} mio.`;
    if (n >= 1e3) return `${Math.round(n / 1e3).toLocaleString('da-DK')}k`;
    return n.toLocaleString('da-DK');
  };

  function resolveEntry(g, providers, guestChatOnly) {
    if (g.family === 'auto') {
      const p = providers.find((x) => x.id === 'auto');
      return { ...g, provider: 'auto', model: 'smart', canPick: Boolean(p) };
    }
    if (guestChatOnly && g.agentOnly) return null;
    const familyProviders = providers.filter((p) => p.family === g.family && !p.hidden);
    const connected = familyProviders.filter((p) => p.connected);
    const pool = connected.length ? connected : familyProviders;
    for (const p of pool) {
      const list = guestChatOnly && p.chat_models?.length ? p.models.filter((m) => p.chat_models.includes(m.id)) : p.models || [];
      let hit = list.find((m) => m.id.toLowerCase() === g.match || m.id.toLowerCase().includes(g.match));
      if (!hit && g.fallbackFirst && list.length) hit = list[0];
      if (hit) {
        const needsAgent = g.agentOnly || Boolean(p.chat_models?.length && !p.chat_models.includes(hit.id));
        return { ...g, agentOnly: needsAgent, provider: p.id, model: hit.id, label: hit.label, canPick: Boolean(p.connected) };
      }
    }
    // Hvis udbyderen slet ikke er forbundet endnu (eller kataloget endnu ikke er hentet), vises hovedmodellerne stadig som vejledning
    if (!connected.length && g.match !== 'fable') {
      return { ...g, provider: familyProviders[0]?.id || g.family, model: g.match || '', canPick: false };
    }
    return null;
  }

  function quotaLeft(entry, usage) {
    const subs = usage?.subscriptions || [];
    if (entry.family === 'auto') return null;
    if (entry.family === 'ollama') return { text: 'Ubegrænset (bruger ingen sky-kvote)', low: false };
    const familySubs = subs.filter((s) => s.status === 'ok' && s.windows?.length && (s.chat_provider === entry.provider || s.chat_provider?.startsWith(entry.family)));
    if (!familySubs.length) return null;
    const s = familySubs[0];
    const now = Date.now();
    let wins = s.windows.filter((w) => !(Date.parse(w.resets_at) < now));
    const ml = String(entry.model || '').toLowerCase();
    if (s.chat_provider?.startsWith('agy')) {
      const isBoth = ml.includes('orchestrator') && (ml.includes('opus') || ml.includes('claude'));
      if (!isBoth) {
        const pool = /claude|opus|sonnet|gpt/.test(ml) ? 'claude' : 'gemini';
        const scoped = wins.filter((w) => `${w.id || ''} ${w.label || ''}`.toLowerCase().includes(pool));
        if (scoped.length) wins = scoped;
      }
    } else {
      wins = wins.filter((w) => !w.model || ml.includes(String(w.model).toLowerCase()) || String(w.model).toLowerCase().includes(ml));
    }
    if (!wins.length) return null;
    const worst = wins.reduce((a, b) => (b.used_percent > a.used_percent ? b : a));
    const left = Math.max(0, Math.round(100 - (worst.used_percent || 0)));
    const poolNote = s.chat_provider?.startsWith('agy')
      ? (ml.includes('orchestrator-opus') ? 'Gemini + Claude-kvote' : /claude|opus|sonnet/.test(ml) ? 'Gemini Claude-kvote' : 'Gemini-kvote')
      : ui.quotaLabel ? ui.quotaLabel(worst.label || '') : (worst.label || '');
    return { text: `${left} % tilbage${poolNote ? ` · ${poolNote}` : ''}`, low: left <= 15 };
  }

  function applyChoice(entry, onPicked) {
    const pSel = $('chat-provider'), mSel = $('chat-model'), eSel = $('chat-effort');
    if (!pSel || !mSel) return;
    if (entry.agentOnly && document.documentElement.classList.contains('chat-surface')) {
      document.querySelector('#chat-surface [data-surface="agent"]')?.click();
    }
    pSel.value = entry.provider;
    pSel.dispatchEvent(new Event('change', { bubbles: true }));
    if (entry.model && [...mSel.options].some((o) => o.value === entry.model)) {
      mSel.value = entry.model;
      mSel.dispatchEvent(new Event('change', { bubbles: true }));
    }
    if (entry.effort && eSel && !eSel.disabled && [...eSel.options].some((o) => o.value === entry.effort)) {
      eSel.value = entry.effort;
      eSel.dispatchEvent(new Event('change', { bubbles: true }));
    }
    onPicked?.();
    ui.toast(`Valgte ${entry.name}`);
  }

  function dots(tier) {
    const box = el('span', 'mg-dots');
    const n = Math.max(1, Math.min(5, tier || 1));
    for (let i = 1; i <= 5; i += 1) box.append(el('i', i <= n ? 'on' : ''));
    return box;
  }

  function buildView(usage, { onPicked = null } = {}) {
    let activeTask = 'all';
    const wrap = el('div', 'mg-wrap');
    const intro = el('p', 'mg-intro', 'Vælg en opgavetype herunder for at se, hvilken model der giver bedst resultat for færrest tokens — eller tryk Vælg for at skifte direkte.');
    const filterBar = el('div', 'mg-filters');
    const content = el('div', 'mg-wrap');

    function renderCards() {
      filterBar.replaceChildren(...TASKS.map(([id, label]) => {
        const b = el('button', 'mg-chip', label);
        b.type = 'button';
        b.setAttribute('aria-pressed', String(activeTask === id));
        b.addEventListener('click', () => { activeTask = id; renderCards(); });
        return b;
      }));

      const providers = S.catalog?.providers || [];
      const guestChatOnly = document.body.classList.contains('guest-own');
      const byModel = usage?.local_stats?.by_model || {};
      const resolved = GUIDE.map((g) => resolveEntry(g, providers, guestChatOnly)).filter(Boolean);

      // Tilføj evt. lokal Ollama hvis tilsluttet
      const ollama = providers.find((p) => p.id === 'ollama' && p.connected && p.models?.length);
      if (ollama) {
        const first = ollama.models[0];
        resolved.push({
          bucket: `ollama:${first.id.split(':')[0].toLowerCase()}`,
          family: 'ollama',
          provider: 'ollama',
          model: first.id,
          effort: '',
          name: `Ollama · ${first.label || first.id}`,
          sub: 'Kører lokalt på egen server',
          tier: 0,
          cost: 'Gratis · 0 % sky-kvote',
          tasks: ['easy', 'daily'],
          good: 'Privat tekst, hurtige kladder og opgaver uden brug af abonnementernes kvoter.',
          why: 'Bruger kun serverens eget grafikkort — tæller 0 tokens på dine betalte abonnementer.',
        });
      }

      const sections = [];
      for (const [fam, title, color] of FAMILY_HEADERS) {
        const items = resolved.filter((e) => e.family === fam && (activeTask === 'all' || e.tasks.includes(activeTask)));
        if (!items.length) continue;
        const grid = el('div', 'mg-grid', ...items.map((entry) => {
          const q = quotaLeft(entry, usage);
          const st = byModel[entry.bucket];
          const statText = st?.turns
            ? `Dit forbrug: ${st.turns.toLocaleString('da-DK')} svar · gns. ${fmtTokens(st.avg_tokens)} tokens/svar (${fmtTokens(st.total_tokens)} i alt)`
            : 'Endnu ikke målt i dine samtaler';
          const badge = el('span', `mg-cost t${entry.tier}`, entry.tier > 0 ? dots(entry.tier) : '', el('span', '', entry.cost));
          const pickBtn = entry.canPick
            ? ui.button('Vælg', () => applyChoice(entry, onPicked), { cls: 'mg-pick' })
            : ui.button('Log ind', () => { onPicked?.(); ui.open('accounts'); }, { cls: 'mg-pick' });
          const card = el(
            'article',
            `mg-card${activeTask !== 'all' && entry.tier <= 3 ? ' best-fit' : ''}`,
            el('div', 'mg-top', el('div', 'mg-title', el('div', 'mg-name', entry.name), el('span', 'mg-sub', entry.sub)), badge),
            el('div', 'mg-body',
              el('p', '', el('b', '', 'God til: '), entry.good),
              el('p', '', el('b', '', 'Hvorfor vælge den: '), entry.why),
            ),
            el('div', 'mg-meta',
              el('div', 'mg-stats',
                q && el('span', `mg-quota${q.low ? ' low' : ''}`, q.text),
                el('span', '', statText),
              ),
              pickBtn,
            ),
          );
          return card;
        }));
        const dot = el('i', 'mg-sec-dot');
        dot.style.background = color;
        sections.push(el('section', 'mg-sec', el('div', 'mg-sec-h', dot, el('span', '', title)), grid));
      }

      const tips = el('section', 'mg-tips',
        el('h4', '', 'Sådan påvirker Indsats og Hjælpere dit tokenforbrug'),
        el('ul', '',
          el('li', '', el('b', '', 'Indsats (Lav / Mellem / Høj / Ekstra): '), 'Styrer hvor længe modellen tænker før den svarer. Lav bruger færrest tænke-tokens; Høj og Ekstra kan bruge 2–4× så meget på samme besked.'),
          el('li', '', el('b', '', 'Orchestrator Mode (hos Gemini): '), 'Lader en stor model (Neon eller Claude Opus) lægge planen, mens hurtige Gemini Helium laver selve filarbejdet — sparer typisk 40–50 % kvote på større opgaver.'),
          el('li', '', el('b', '', 'Ultracode (hos Claude): '), 'Starter flere sideløbende agenter på én gang. Hurtigt til store opgaver med mange uafhængige dele, men bruger tilsvarende mere af dine 5 timer.'),
          el('li', '', el('b', '', 'Lange samtaler (/compact): '), 'Agenter genlæser hele samtalen ved hvert svar. Brug /compact når en tråd bliver lang, så halverer du hurtigt tokenforbruget pr. besked.'),
        ),
      );

      content.replaceChildren(...sections, tips);
    }

    renderCards();
    wrap.append(intro, filterBar, content);
    return wrap;
  }

  let cachedUsage = null;
  window.addEventListener('aihub-usage', (e) => { if (e.detail) cachedUsage = e.detail; });

  async function open() {
    const body = el('div', 'mg-host', cachedUsage ? '' : ui.loading());
    const sheet = ui.sheet({ title: 'Modeller & tokenforbrug', body, wide: true });
    const paint = (u) => {
      body.replaceChildren(buildView(u, { onPicked: () => sheet.close() }));
    };
    if (cachedUsage) paint(cachedUsage);
    try {
      const fresh = await ui.api('/api/usage?refresh=false');
      cachedUsage = fresh;
      paint(fresh);
    } catch (err) {
      if (!cachedUsage) paint(null);
    }
  }

  function section(usage) {
    if (usage) cachedUsage = usage;
    return ui.group('Modeller & tokenforbrug', [buildView(usage, { onPicked: () => {
      if (!ui.phone.matches) document.querySelector('.nav-item[data-view="chat"]')?.click();
    } })]);
  }

  window.__modeller = { open, section };
})();
