// Model- & Token-oversigt: hvad hver model fra Smart, Claude, Gemini, ChatGPT og Ollama er bedst til,
// hvorfor man bør vælge den, og hvor meget token-/kvoteforbrug den trækker — både i oversigten og i modelvælgeren.
(() => {
  const ui = window.__ui, S = window.__chatState;
  if (!ui || !S) return;
  const { $, el } = ui;

  const TASKS = [
    ['all', 'Alle opgaver'],
    ['easy', 'Lette spørgsmål & småting'],
    ['daily', 'Hverdagskode & UI'],
    ['hard', 'Svær arkitektur & fejl'],
    ['multi', 'Store opgaver (flere dele)'],
  ];

  const FAMILY_HEADERS = [
    ['auto', '⚡ Smart (automatisk)', '#f59e0b'],
    ['claude', 'Claude', '#d97757'],
    ['agy', 'Gemini (Antigravity)', '#6a9bcc'],
    ['codex', 'ChatGPT (GPT / Codex)', '#10a37f'],
    ['grok', 'Grok (xAI)', '#f59e0b'],
    ['ollama', 'Ollama (lokalt på egen server)', '#a19e94'],
  ];

  // Viden om alle modellers styrker, kort 1-linjes beskrivelse til modelvælgeren (brief),
  // begrundelse for valg og relative token-/kvotetræk (tier 0..5).
  const GUIDE = [
    // --- Grok (xAI) ---
    {
      family: 'grok',
      match: 'grok-4.6',
      name: 'Grok 4.6',
      tier: 4,
      brief: 'xAI’s stærke flagskib til kode, agent-arbejde og fejlfinding',
      bestFor: 'Kompleks kode, arkitektur og tværgående fejlfinding med xAI',
      avoid: 'Små hurtige spørgsmål',
    },
    {
      family: 'grok',
      match: 'grok-4.5',
      name: 'Grok 4.5',
      tier: 3,
      brief: 'Balanceret xAI-hverdagsmodel til kode og udvikling',
      bestFor: 'Almindelig udvikling, analyse og omskrivning',
      avoid: 'Meget simple opslag',
    },
    {
      family: 'grok',
      match: 'grok-code-fast',
      name: 'Grok Code Fast',
      tier: 2,
      brief: 'Hurtig xAI-kodemodel med lav svartid',
      bestFor: 'Hurtige rettelser, tests og korte kodeopgaver',
      avoid: 'Meget tung arkitektur',
    },
    {
      family: 'grok',
      match: 'mini',
      name: 'Grok Mini',
      tier: 1,
      brief: 'Let og billig Grok-model til korte opgaver',
      bestFor: 'Hurtige spørgsmål og enkle opslag',
      avoid: 'Store kodeændringer',
    },
    // --- Smart / Auto ---
    {
      bucket: 'auto:smart',
      family: 'auto',
      provider: 'auto',
      model: 'smart',
      match: 'smart',
      effort: 'medium',
      name: 'Smart (3 trin på tværs af agenter)',
      sub: 'Automatisk model- og kvotevalg',
      brief: 'Starter billigt og skruer selv op efter opgavens sværhedsgrad · ~1–3×',
      tier: 2,
      cost: 'Lavt–mellem · sparer automatisk',
      tasks: ['easy', 'daily', 'hard'],
      good: 'Hverdagens bedste standard til både spørgsmål, kodning og fejlfinding på tværs af Claude, Gemini og ChatGPT.',
      why: 'Starter med en let model til småting, bruger Sonnet/Carbon/Sol til almindeligt arbejde, fordeler efter mest ledige kvote og eskalerer kun til Opus/Astra/Orchestrator når opgaven kræver det.',
    },
    {
      bucket: 'auto:fast',
      family: 'auto',
      provider: 'auto',
      model: 'fast',
      match: 'fast',
      effort: 'low',
      name: 'Hurtigst (laveste forbrug)',
      sub: 'Vælger altid hurtigste letvægtsmodel',
      brief: 'Hurtigste og billigste model med bedst plads på kvoten · ~1×',
      tier: 1,
      cost: 'Meget lavt · ~1×',
      tasks: ['easy'],
      good: 'Lynhurtige spørgsmål, korte opslag, oversættelser og små tekstrettelser.',
      why: 'Holder sig altid på laveste kvote-trin (Helium, Haiku eller Luna) hos den udbyder, der har mest plads tilbage.',
    },
    {
      bucket: 'auto:best',
      family: 'auto',
      provider: 'auto',
      model: 'best',
      match: 'best',
      effort: 'high',
      name: 'Stærkest (maksimal styrke)',
      sub: 'Vælger altid stærkeste topmodel',
      brief: 'Går direkte til stærkeste topmodel med bedst ledig kvote · ~8–9×',
      tier: 4,
      cost: 'Højt · ~8–9×',
      tasks: ['hard', 'multi'],
      good: 'Kompleks arkitektur, sikkerhedskritiske rettelser og dyb fejlfinding fra første besked.',
      why: 'Springer de små trin over og vælger direkte Opus, GPT-6.3 Astra eller Gemini Neon på den konto, der har mest kvote tilbage.',
    },

    // --- Claude ---
    {
      bucket: 'claude:haiku',
      family: 'claude',
      match: 'haiku',
      effort: 'low',
      name: 'Claude Haiku 5.5',
      sub: 'Claudes hurtige letvægtsmodel',
      brief: 'Lynhurtig til korte spørgsmål, opslag og småting · ~1×',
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
      brief: 'Anbefalet standard til kodning, UI, scripts og fejlretning · ~3×',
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
      brief: 'Dybeste tænkning til svær arkitektur, sikkerhed og Ultracode · ~9×',
      tier: 4,
      cost: 'Højt · ~9× (med Ultracode ~20×)',
      tasks: ['hard', 'multi'],
      good: 'Kompleks arkitektur, sikkerhed, svære race conditions og fejl Sonnet ikke fandt.',
      why: 'Dybeste ræsonnement hos Claude og understøtter Ultracode (flere hjælpere samtidig) — brug den målrettet, da den trækker hårdt på 5-timers kvoten.',
    },
    {
      bucket: 'claude:fable',
      family: 'claude',
      match: 'fable',
      effort: 'high',
      name: 'Claude Fable 5.2',
      sub: 'Specialmodel med meget højt tokenforbrug',
      brief: 'Nuanceret sprog & tungt design — meget dyrt i kvote · ~20×',
      tier: 5,
      cost: 'Meget højt · ~20×+',
      tasks: ['hard'],
      good: 'Kun til særlige skrive-, sprog- eller designopgaver, hvor stil og nuance er vigtigst.',
      why: 'Den dyreste model i tokens — Smart vælger den aldrig automatisk.',
    },

    // --- Gemini / Antigravity ---
    {
      bucket: 'agy:helium',
      family: 'agy',
      match: 'helium',
      effort: 'low',
      name: 'Gemini Helium',
      sub: 'Googles letteste og hurtigste udfører · Gemini-kvote',
      brief: 'Lynhurtig og ekstra billig til småopgaver, tests og opslag · ~1×',
      tier: 1,
      cost: 'Meget lavt · ~1×',
      tasks: ['easy', 'daily'],
      good: 'Hurtige opslag, små kodeændringer, testkørsler, oprydning og parallelle delopgaver.',
      why: 'Bygget til maksimal fart og minimalt kvoteforbrug — skåner både Claude-kvoten og de store modeller.',
    },
    {
      bucket: 'agy:carbon',
      family: 'agy',
      match: 'gemini-4-carbon',
      fallbackMatch: 'carbon',
      effort: 'medium',
      name: 'Gemini Carbon',
      sub: 'Hurtig og stærk allround-model · Gemini-kvote',
      brief: 'Stærk hverdagsmodel til kode, UI, web og fejlfinding · ~2,5×',
      tier: 2,
      cost: 'Lavt–mellem · ~2,5×',
      tasks: ['easy', 'daily'],
      good: 'Daglig kodning, UI-arbejde, web-opslag, billedforståelse og fejlsøgning over flere filer.',
      why: 'Rigtig god balance mellem fart, kvalitet og lavt kvote-træk på din Google Antigravity-konto.',
    },
    {
      bucket: 'agy:orchestrator-carbon',
      family: 'agy',
      match: 'gemini-pro-orchestrator',
      exactOnly: true,
      effort: '',
      agentOnly: true,
      name: 'Orchestrator (Carbon + Helium)',
      sub: 'Carbon planlægger · Helium udfører · Gemini-kvote',
      brief: 'Carbon lægger planen mens hurtige Helium udfører filarbejdet · ~2×',
      tier: 2,
      cost: 'Lavt · ~2×',
      tasks: ['daily', 'multi'],
      good: 'Hverdagsfeatures og flerstrengede rettelser, hvor du vil holde Gemini-kvoten helt i bund.',
      why: 'Den mest kvote-besparende Orchestrator: Carbon styrer retningen, mens Helium klarer det praktiske rugbrødsarbejde.',
    },
    {
      bucket: 'agy:orchestrator-neon',
      family: 'agy',
      match: 'orchestrator-neon',
      effort: '',
      agentOnly: true,
      name: 'Orchestrator (Neon + Helium)',
      sub: 'Neon planlægger · Helium udfører · Gemini-kvote',
      brief: 'Googles topmodel planlægger + Helium koder — sparer ~40–50 % · ~4×',
      tier: 2,
      cost: 'Lavt–mellem · ~4× (sparer ~45 %)',
      tasks: ['daily', 'hard', 'multi'],
      good: 'Større features, refaktorering og svær fejlfinding på tværs af mange filer.',
      why: 'Gemini Neon lægger arkitekturen og gennemgår resultatet, mens Gemini Helium udfører selve redigeringerne — Neon-kvalitet til ca. halv pris.',
    },
    {
      bucket: 'agy:orchestrator-opus',
      family: 'agy',
      match: 'orchestrator-opus',
      effort: '',
      agentOnly: true,
      name: 'Orchestrator (Opus + Helium)',
      sub: 'Claude Opus 5.5 planlægger · Gemini Helium udfører',
      brief: 'Claude Opus planlægger + Gemini Helium udfører over 2 kvoter · ~5×',
      tier: 3,
      cost: 'Mellem · ~5× (deles på 2 kvoter)',
      tasks: ['daily', 'hard', 'multi'],
      good: 'Tunge bygge- og arkitekturopgaver, hvor du vil have Claude Opus-overblik uden fuldt Opus-forbrug.',
      why: 'Opus 5.5 bruger Antigravitys Claude-pulje til plan og kontrol, mens Helium bruger Gemini-puljen til udførelse — og din almindelige Claude-konto røres slet ikke.',
    },
    {
      bucket: 'agy:hydrogen',
      family: 'agy',
      match: 'hydrogen',
      effort: 'medium',
      name: 'Gemini Hydrogen',
      sub: 'Avanceret dybde- og kodemodel · Gemini-kvote',
      brief: 'Alternativ ræsonneringsmodel til kode og algoritmer · ~5×',
      tier: 3,
      cost: 'Mellem–højt · ~5×',
      tasks: ['daily', 'hard'],
      good: 'Teknisk problemløsning, algoritmer og second-opinion når en anden model sidder fast.',
      why: 'Giver en anderledes tænkestil på Gemini-kvoten mellem Carbon og Neon.',
    },
    {
      bucket: 'agy:neon',
      family: 'agy',
      match: 'gemini-4-neon',
      fallbackMatch: 'neon',
      effort: 'high',
      name: 'Gemini Neon',
      sub: 'Googles stærkeste topmodel · op til 512K kontekst',
      brief: 'Googles stærkeste til kæmpe kodebaser, billeder, video og arkitektur · ~8×',
      tier: 4,
      cost: 'Højt · ~8×',
      tasks: ['hard'],
      good: 'Meget store kodebaser og logfiler, svær arkitektur, UI/billeder, video og dyb analyse.',
      why: 'Enorm konteksthukommelse og dyb tænkning (Høj / Ekstra) på Gemini-kvoten, når hvert skridt kræver fuld styrke.',
    },
    {
      bucket: 'agy:claude-sonnet',
      family: 'agy',
      match: 'claude-sonnet',
      effort: 'medium',
      agentOnly: true,
      name: 'Claude Sonnet 5.5 (i Gemini)',
      sub: 'Separat Claude/GPT-kvote hos Google',
      brief: 'Claude Sonnet kørt på Googles separate Claude/GPT-kvote · ~3×',
      tier: 3,
      cost: 'Mellem · ~3×',
      tasks: ['daily'],
      good: 'Almindelig kode og fejlfinding med Claude-kvalitet, når din primære Claude-konto skal spares.',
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
      brief: 'Claude Opus kørt direkte på Googles separate Claude/GPT-kvote · ~9×',
      tier: 4,
      cost: 'Højt · ~9×',
      tasks: ['hard'],
      good: 'Tunge Opus-opgaver kørt direkte på Antigravitys Claude/GPT-kvote.',
      why: 'Ekstra Opus-reserve når dit almindelige Claude-forbrug er lavt (vælg gerne Orchestrator (Opus) for at spare endnu mere).',
    },

    // --- ChatGPT / GPT (Codex) ---
    {
      bucket: 'codex:astra',
      family: 'codex',
      match: '6.3-astra',
      fallbackMatch: 'astra',
      fallbackFirst: true,
      effort: 'medium',
      name: 'ChatGPT / GPT-6.3 Astra',
      sub: 'OpenAIs nyeste og skarpeste topmodel · ChatGPT-kvote',
      brief: 'OpenAIs stærkeste til svær kode, logik og review (skalerer med Indsats) · ~1–9×',
      tier: 3,
      cost: 'Skalerer · ~1–9×',
      tasks: ['easy', 'daily', 'hard', 'multi'],
      good: 'Kompleks backend- og systemkode, skarp logisk fejlsøgning, grundig kodegennemgang (second opinion) og arkitektur.',
      why: 'OpenAIs mest kapable model: skru ned på Lav (~1×) til hurtige svar, Mellem (~3×) til hverdagskode og Høj/Vedholdende (~9×+) til svære bugs.',
    },
    {
      bucket: 'codex:sol',
      family: 'codex',
      match: '6.2-sol',
      fallbackMatch: 'sol',
      effort: 'medium',
      name: 'ChatGPT / GPT-6.2 Sol',
      sub: 'Hurtig go-to hverdagsmodel til kode · ChatGPT-kvote',
      brief: 'Hurtig og økonomisk hverdagsmodel til kodning og scripts · ~2×',
      tier: 2,
      cost: 'Lavt–mellem · ~2×',
      tasks: ['daily'],
      good: 'Daglig kodning, scripts, API-rettelser, tests og hurtig gennemgang uden ventetid.',
      why: 'Markant hurtigere og mere kvote-venlig end Astra på almindelige hverdagsopgaver.',
    },
    {
      bucket: 'codex:terra',
      family: 'codex',
      match: 'terra',
      effort: 'medium',
      name: 'ChatGPT / GPT-6.1 Terra',
      sub: 'Visuel forståelse & computer-brug · ChatGPT-kvote',
      brief: 'Stærk til skærmbilleder, visuel UI-fejlfinding og computer-brug · ~2,5×',
      tier: 2,
      cost: 'Lavt–mellem · ~2,5×',
      tasks: ['daily'],
      good: 'Opgaver med skærmbilleder, layout- og UI-tjek, browser-/computer-interaktion og visuel forståelse.',
      why: 'Bygget specifikt til stærk billed- og skærmforståelse til et moderat tokenforbrug.',
    },
    {
      bucket: 'codex:luna',
      family: 'codex',
      match: '6-luna',
      fallbackMatch: 'luna',
      effort: 'low',
      name: 'ChatGPT / GPT-6 Luna',
      sub: 'Hurtig og billig letvægtsmodel · ChatGPT-kvote',
      brief: 'Lynhurtig mini-model til lette spørgsmål og smårettelser · ~1×',
      tier: 1,
      cost: 'Meget lavt · ~1×',
      tasks: ['easy'],
      good: 'Små spørgsmål, hurtige kommandoer, korte omskrivninger og simple opslag.',
      why: 'Bruger minimalt af din 5-timers og ugentlige ChatGPT-kvote.',
    },
    {
      bucket: 'codex:astra-prev',
      family: 'codex',
      match: '6.2-astra',
      exactSubOnly: true,
      effort: 'medium',
      name: 'ChatGPT / GPT-6.2 Astra',
      sub: 'Forrige tunge Astra-generation · ChatGPT-kvote',
      brief: 'Forrige topmodel til kompleks kodning · ~3–8×',
      tier: 3,
      cost: 'Mellem–højt · ~3–8×',
      tasks: ['hard'],
      good: 'Kompleks kodning hvis du foretrækker 6.2-generationens adfærd frem for 6.3.',
      why: 'Stabil reserve til tunge kodeopgaver på ChatGPT-kvoten.',
    },
  ];

  const fmtTokens = (n) => {
    if (!n) return '0';
    if (n >= 1e6) return `${(n / 1e6).toLocaleString('da-DK', { maximumFractionDigits: 1 })} mio.`;
    if (n >= 1e3) return `${Math.round(n / 1e3).toLocaleString('da-DK')}k`;
    return n.toLocaleString('da-DK');
  };

  function describeOllama(id, label) {
    const m = `${id} ${label || ''}`.toLowerCase();
    if (/coder|codellama|deepseek-coder|starcoder/.test(m)) {
      return {
        sub: 'Lokal kode-model på egen server',
        brief: 'Lokal kode-model · Gratis (0 % sky-kvote)',
        tasks: ['easy', 'daily'],
        good: 'Lokale scripts, små kodestumper, YAML/JSON og privat kodehjælp uden internet/sky.',
        why: 'Specialtrænet til kode på din egen GPU — bruger 0 tokens af dine betalte abonnementer.',
      };
    }
    if (/vision|\bvl\b|llava|minicpm-v|moondream|pixtral/.test(m)) {
      return {
        sub: 'Lokal billed- & synsmodel på egen server',
        brief: 'Lokal billed- og synsforståelse · Gratis (0 % sky-kvote)',
        tasks: ['easy', 'daily'],
        good: 'Aflæsning af lokale billeder, kamera-snapshots og skærmbilleder helt privat.',
        why: 'Billeder forlader aldrig din egen server, og det koster 0 % kvote.',
      };
    }
    if (/qwen3|deepseek-r1|qwq/.test(m)) {
      return {
        sub: 'Lokal tænke- og tekstmodel på egen server',
        brief: 'Lokal ræsonnerings- og tekstmodel · Gratis (0 % sky-kvote)',
        tasks: ['easy', 'daily'],
        good: 'Dansk/engelsk tekst, opsummeringer, logik og hverdagsspørgsmål lokalt.',
        why: 'Understøtter lokal tænkning (Lav / Høj) uden at røre dine sky-kvoter.',
      };
    }
    return {
      sub: 'Hurtig lokal sprogmodel på egen server',
      brief: 'Hurtig lokal model på eget grafikkort · Gratis (0 % sky-kvote)',
      tasks: ['easy', 'daily'],
      good: 'Privat tekst, hurtige kladder, oversættelser og opgaver uden brug af sky-kvoter.',
      why: 'Kører 100 % lokalt på serverens grafikkort — tæller 0 tokens på dine abonnementer.',
    };
  }

  // Kort 1-linjes dansk beskrivelse til modelvælgeren ved skrivefeltet (desktop & mobil)
  function brief(providerId, modelId) {
    const pid = String(providerId || '').toLowerCase();
    const mid = String(modelId || '').toLowerCase();
    if (!mid) return '';
    if (pid === 'auto') {
      return GUIDE.find((g) => g.family === 'auto' && g.match === mid)?.brief || '';
    }
    if (pid === 'ollama') {
      return describeOllama(mid, mid).brief;
    }
    const fam = pid.startsWith('claude') ? 'claude' : pid.startsWith('codex') ? 'codex' : pid.startsWith('agy') ? 'agy' : pid.startsWith('grok') ? 'grok' : '';
    const list = fam ? GUIDE.filter((g) => g.family === fam) : GUIDE;
    const exact = list.find((g) => g.exactOnly && mid === g.match);
    if (exact) return exact.brief;
    const hit = list.find((g) => !g.exactOnly && mid.includes(g.match))
      || list.find((g) => g.fallbackMatch && mid.includes(g.fallbackMatch));
    if (hit) return hit.brief;
    // Ældre generationer i "Vis flere modeller"
    if (fam === 'codex') {
      if (mid.includes('astra')) return 'Ældre Astra-topmodel til kompleks kode · ~3–8×';
      if (mid.includes('sol')) return 'Ældre Sol-hverdagsmodel til kode · ~2×';
      if (mid.includes('terra')) return 'Ældre balanceret Terra-model · ~2,5×';
      if (mid.includes('luna')) return 'Ældre hurtig Luna-letvægtsmodel · ~1×';
    }
    if (fam === 'claude') {
      if (mid.includes('opus')) return 'Ældre Opus-generation til tungt ræsonnement · ~9×';
      if (mid.includes('sonnet')) return 'Ældre Sonnet-generation til hverdagskode · ~3×';
      if (mid.includes('haiku')) return 'Ældre hurtig Haiku-letvægtsmodel · ~1×';
      if (mid.includes('fable')) return 'Ældre Fable-specialmodel · meget højt forbrug';
    }
    return '';
  }

  function resolveEntry(g, providers, guestChatOnly) {
    if (g.family === 'auto') {
      const p = providers.find((x) => x.id === 'auto');
      const hasModel = !p?.models?.length || p.models.some((m) => m.id === g.model);
      if (!hasModel) return null;
      return { ...g, provider: 'auto', model: g.model, canPick: Boolean(p) };
    }
    if (guestChatOnly && g.agentOnly) return null;
    const familyProviders = providers.filter((p) => p.family === g.family && !p.hidden);
    const connected = familyProviders.filter((p) => p.connected);
    const pool = connected.length ? connected : familyProviders;
    for (const p of pool) {
      const list = guestChatOnly && p.chat_models?.length ? p.models.filter((m) => p.chat_models.includes(m.id)) : p.models || [];
      let hit = list.find((m) => m.id.toLowerCase() === g.match);
      if (!hit && !g.exactOnly) hit = list.find((m) => m.id.toLowerCase().includes(g.match));
      if (!hit && g.fallbackMatch) hit = list.find((m) => m.id.toLowerCase().includes(g.fallbackMatch));
      if (!hit && g.fallbackFirst && list.length) hit = list[0];
      if (hit) {
        const needsAgent = g.agentOnly || Boolean(p.chat_models?.length && !p.chat_models.includes(hit.id));
        return { ...g, agentOnly: needsAgent, provider: p.id, model: hit.id, label: hit.label, canPick: Boolean(p.connected) };
      }
    }
    if (g.exactSubOnly) return null;
    // Hvis udbyderen slet ikke er forbundet endnu (eller kataloget endnu ikke er hentet), vises hovedmodellerne stadig som vejledning
    if (!connected.length && g.match !== 'fable') {
      return { ...g, provider: familyProviders[0]?.id || g.family, model: g.fallbackMatch || g.match || '', canPick: false };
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

  function buildView(usage, { onPicked = null, initialFamily = 'all' } = {}) {
    let activeFamily = initialFamily || 'all';
    let activeTask = 'all';
    const wrap = el('div', 'mg-wrap');
    const intro = el('p', 'mg-intro', 'Sammenlign alle modeller fra Smart, Claude, Gemini, ChatGPT og Ollama — filtrér på udbyder eller opgavetype, eller tryk Vælg for at skifte med det samme.');
    const providerBar = el('div', 'mg-filters mg-prov-filters');
    const filterBar = el('div', 'mg-filters');
    const content = el('div', 'mg-wrap');

    function renderCards() {
      const providers = S.catalog?.providers || [];
      const guestChatOnly = document.body.classList.contains('guest-own');
      const byModel = usage?.local_stats?.by_model || {};

      // Deduplikér hvis 6.3-astra ikke fandtes og fallback ramte samme model som 6.2-astra
      const seenKeys = new Set();
      const resolved = [];
      for (const g of GUIDE) {
        const r = resolveEntry(g, providers, guestChatOnly);
        if (!r) continue;
        const k = `${r.family}:${r.model || r.bucket}`;
        if (seenKeys.has(k)) continue;
        seenKeys.add(k);
        resolved.push(r);
      }

      // Tilføj alle forbundne lokale Ollama-modeller (én pr. basemodel så :latest og tag ikke dubleres)
      const ollama = providers.find((p) => p.id === 'ollama' && p.connected && p.models?.length);
      if (ollama) {
        const seenOllama = new Set();
        for (const m of ollama.models) {
          const base = m.id.split(':')[0].toLowerCase();
          if (seenOllama.has(base)) continue;
          seenOllama.add(base);
          const info = describeOllama(m.id, m.label);
          resolved.push({
            bucket: `ollama:${base}`,
            family: 'ollama',
            provider: 'ollama',
            model: m.id,
            canPick: true,
            effort: m.default_effort || '',
            name: `Ollama · ${m.label || m.id}`,
            sub: info.sub,
            tier: 0,
            cost: 'Gratis · 0 % sky-kvote',
            tasks: info.tasks,
            good: info.good,
            why: info.why,
          });
        }
      }

      const presentFamilies = FAMILY_HEADERS.filter(([fam]) => resolved.some((e) => e.family === fam));
      if (activeFamily !== 'all' && !presentFamilies.some(([fam]) => fam === activeFamily)) activeFamily = 'all';

      const provTabs = [['all', 'Alle udbydere', ''], ...presentFamilies];
      providerBar.replaceChildren(...provTabs.map(([id, label, color]) => {
        const count = id === 'all' ? resolved.length : resolved.filter((e) => e.family === id).length;
        const dot = color ? el('i', 'mg-tab-dot') : null;
        if (dot) dot.style.background = color;
        const b = el('button', 'mg-chip mg-prov-chip', dot, el('span', '', `${label} (${count})`));
        b.type = 'button';
        b.setAttribute('aria-pressed', String(activeFamily === id));
        b.addEventListener('click', () => { activeFamily = id; renderCards(); });
        return b;
      }));

      filterBar.replaceChildren(...TASKS.map(([id, label]) => {
        const b = el('button', 'mg-chip', label);
        b.type = 'button';
        b.setAttribute('aria-pressed', String(activeTask === id));
        b.addEventListener('click', () => { activeTask = id; renderCards(); });
        return b;
      }));

      const sections = [];
      for (const [fam, title, color] of FAMILY_HEADERS) {
        if (activeFamily !== 'all' && activeFamily !== fam) continue;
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
          el('li', '', el('b', '', 'Indsats (Lav / Mellem / Høj / Ekstra / Vedholdende): '), 'Styrer hvor længe modellen tænker før den svarer (gælder både Claude, Gemini og ChatGPT). Lav bruger færrest tænke-tokens; Høj og op kan bruge 2–4× så meget på samme besked.'),
          el('li', '', el('b', '', 'Orchestrator Mode (hos Gemini): '), 'Lader en stærk model (Carbon, Neon eller Claude Opus) lægge planen, mens hurtige Gemini Helium laver selve filarbejdet — sparer typisk 40–50 % kvote på større opgaver.'),
          el('li', '', el('b', '', 'Ultracode (hos Claude): '), 'Starter flere sideløbende agenter på én gang. Hurtigt til store opgaver med mange uafhængige dele, men bruger tilsvarende mere af dine 5 timer.'),
          el('li', '', el('b', '', 'Lange samtaler (/compact): '), 'Agenter genlæser hele samtalen ved hvert svar. Brug /compact når en tråd bliver lang, så halverer du hurtigt tokenforbruget pr. besked.'),
        ),
      );

      content.replaceChildren(...sections, tips);
    }

    renderCards();
    wrap.append(intro, providerBar, filterBar, content);
    return wrap;
  }

  let cachedUsage = null;
  window.addEventListener('aihub-usage', (e) => { if (e.detail) cachedUsage = e.detail; });

  async function open(initialFamily = 'all') {
    const fam = typeof initialFamily === 'string' ? initialFamily : 'all';
    const body = el('div', 'mg-host', cachedUsage ? '' : ui.loading());
    const sheet = ui.sheet({ title: 'Modeller & tokenforbrug', body, wide: true });
    const paint = (u) => {
      body.replaceChildren(buildView(u, { initialFamily: fam, onPicked: () => sheet.close() }));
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

  window.__modeller = { open, section, brief };
})();
