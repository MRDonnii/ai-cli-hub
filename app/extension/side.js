// Lægges ind i de sider, brugeren har sagt ja til. Læser siden som kort tekst med numre og gør det, agenten beder om.
// Kører i udvidelsens egen verden, så siden hverken kan se eller ændre den. Koder og kort kan hverken læses eller udfyldes.
(() => {
  if (globalThis.__aihub) return;
  const MAX = 12000;
  const numbers = new WeakMap(), byNumber = new Map(), once = new WeakSet(); // once: har været et adgangskodefelt
  let next = 1, typed = false;

  // --- Det, der aldrig må læses eller skrives ---
  const SECRET = /passw|passcode|passwd|passphrase|\bpass\b|adgangskode|kodeord|pin ?kode|\bpin\b|\bcv[cv]2?\b|\bcsc\b|\botp\b|\b[2m]fa\b|totp|engangs|sikkerheds ?kode|bekræftelses ?kode|verifikations ?kode|login ?kode|sms ?kode|kontrol ?cifre|kort ?(nummer|nr)|card ?(number|num|no)\b|cc ?(num|number|csc|exp|name)|(security|verification|one time|access|login|auth\w*|backup) ?code|seed ?phrase|recovery ?(key|phrase|code)|gendannelses|\bsecret\b|(api|private) ?key|\bcpr\b|personnummer|\biban\b|udløbs?dato|\bexp(iry|iration)?\b|mm ?\/ ?(yy|åå)/i;
  const plain = (s) => String(s || '').replace(/([a-zæøå])([A-Z])/g, '$1 $2').replace(/[_\-.[\]]+/g, ' ');
  const tidy = (s, n = 120) => { const t = String(s || '').replace(/\s+/g, ' ').trim(); return t.length > n ? `${t.slice(0, n - 1)}…` : t; };
  function luhn(digits) {
    let sum = 0;
    for (let i = 0; i < digits.length; i++) {
      let d = Number(digits[digits.length - 1 - i]);
      if (i % 2 && (d *= 2) > 9) d -= 9;
      sum += d;
    }
    return sum % 10 === 0;
  }
  const CARD = /(?<!\d)\d(?:[ -]?\d){12,18}(?!\d)/g;
  // Koder står også som almindelig tekst, f.eks. i en mail med en engangskode
  const CODE = /((?<!\p{L})(?:(?:engangs|sikkerheds|bekræftelses|verifikations|login|adgangs|aktiverings|sms|pin)-?\s?koden?|koden?|(?:verification|security|one-time|login|access|confirmation|passcode)\s?(?:code|pin)?|code|otp|pin)(?!\p{L})[^\d\n]{0,30}\n?[^\d\n]{0,12})(\d(?:[ -]?\d){3,8})(?!\d)/giu;
  const hasCard = (t) => (String(t).match(CARD) || []).some((m) => luhn(m.replace(/\D/g, '')));
  const mask = (t) => t.replace(CARD, (m) => (luhn(m.replace(/\D/g, '')) ? '(kortnummer skjult)' : m)).replace(CODE, '$1(kode skjult)');

  function secret(el) {
    if (!/^(input|textarea|select)$/i.test(el.tagName) && !el.isContentEditable) return false;
    if (el.type === 'password') { once.add(el); return true; }
    if (/^(button|submit|reset|image|checkbox|radio|file|range|color)$/.test(el.type || '')) return false;
    if (once.has(el) || /(^|\s)((current|new)-password|one-time-code|cc-[a-z-]+)(\s|$)/i.test(el.autocomplete || el.getAttribute('autocomplete') || '')) return true;
    if (el.maxLength === 1 || hasCard(el.value || '')) return true; // små felter til ét ciffer ad gangen er næsten altid koder
    if ((getComputedStyle(el).webkitTextSecurity || 'none') !== 'none') return true;
    return SECRET.test(plain([el.name, el.id, el.placeholder, el.getAttribute('aria-label'), labelOf(el), el.title, el.getAttribute('data-testid')].join(' · ')));
  }

  // --- Navne ---
  const root = (el) => el.getRootNode();
  // Teksten i en etiket uden det felt, der ligger inde i den
  const words = (node) => [...node.childNodes].map((n) => (n.nodeType === 3 ? n.data : n.nodeType === 1 && !/^(SELECT|INPUT|TEXTAREA|BUTTON|SCRIPT|STYLE)$/.test(n.tagName) ? words(n) : '')).join(' ');
  function labelOf(el) {
    const by = (el.getAttribute('aria-labelledby') || '').split(/\s+/).map((id) => id && root(el).getElementById?.(id)?.textContent).filter(Boolean).join(' ');
    return by || [...(el.labels || [])].map(words).join(' ');
  }
  function nameOf(el) {
    const field = /^(input|textarea|select)$/i.test(el.tagName) || el.isContentEditable;
    const own = field ? (/^(button|submit|reset)$/.test(el.type) ? el.value || (el.type === 'submit' ? 'Send' : '') : '') : el.innerText;
    const img = field ? '' : [...el.querySelectorAll('img[alt], svg title, [aria-label], [title]')].map((i) => i.alt || i.getAttribute('aria-label') || i.getAttribute('title') || i.textContent).find(Boolean);
    return tidy(el.getAttribute('aria-label') || labelOf(el) || own || el.title || el.placeholder || img || (field ? el.name : '') || '');
  }
  const ROLES = { button: 'knap', link: 'link', tab: 'fane', menuitem: 'menupunkt', menuitemcheckbox: 'menupunkt', menuitemradio: 'menupunkt', checkbox: 'afkrydsning', radio: 'valg', switch: 'kontakt', option: 'valgmulighed', combobox: 'felt', textbox: 'felt', searchbox: 'søgefelt', slider: 'skyder', treeitem: 'punkt' };
  function kindOf(el) {
    const tag = el.tagName.toLowerCase(), role = el.getAttribute('role');
    if (tag === 'input') return { checkbox: 'afkrydsning', radio: 'valg', submit: 'knap', button: 'knap', reset: 'knap', image: 'knap', file: 'filvælger', hidden: '', search: 'søgefelt', range: 'skyder' }[el.type] ?? 'felt';
    if (tag === 'select') return 'liste';
    if (tag === 'textarea') return 'felt';
    if (el.isContentEditable && !el.parentElement?.isContentEditable) return 'felt';
    if (ROLES[role]) return ROLES[role];
    if (tag === 'a') return el.hasAttribute('href') || el.onclick ? 'link' : '';
    if (tag === 'button' || tag === 'summary') return 'knap';
    if (el.hasAttribute('onclick') || el.hasAttribute('jsaction')) return 'knap';
    // Mange sider laver knapper af almindelige bokse. De kendes på markøren.
    if (!/^(html|body|label|option)$/.test(tag) && getComputedStyle(el).cursor === 'pointer' && el.parentElement && getComputedStyle(el.parentElement).cursor !== 'pointer'
      && !el.querySelector('a[href], button, input, select, textarea, [role="button"]')) return 'knap';
    return '';
  }
  const signature = (el) => [kindOf(el), nameOf(el).replace(/\d+/g, '#').slice(0, 80), el.href ? new URL(el.href, location.href).origin + new URL(el.href, location.href).pathname : ''].join('|');

  function visible(el) {
    const s = getComputedStyle(el);
    if (s.display === 'contents') return true;
    if (!el.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true, opacityProperty: true, visibilityProperty: true, contentVisibilityAuto: false })) {
      // Pæne afkrydsninger er ofte et usynligt felt med en synlig tekst
      return /^(checkbox|radio)$/.test(el.type) && [...(el.labels || [])].some((l) => l.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true }));
    }
    const r = el.getBoundingClientRect(), v = el.ownerDocument.defaultView;
    if (s.overflow === 'hidden' && (r.width <= 1 || r.height <= 1)) return false;
    return !(r.width && r.height && (r.right + v.scrollX <= 0 || r.bottom + v.scrollY <= 0)); // tekst gemt uden for siden
  }
  const shadowOf = (el) => { try { return chrome.dom.openOrClosedShadowRoot(el); } catch { return el.shadowRoot; } };
  const insideOf = (frame) => { try { return frame.contentDocument?.body || null; } catch { return null; } }; // kun rammer fra samme sted

  function numberOf(el) {
    let n = numbers.get(el);
    if (!n) { n = next++; numbers.set(el, n); }
    byNumber.set(n, { ref: new WeakRef(el), sig: signature(el) });
    return n;
  }

  // --- Læs ---
  function describe(el, kind) {
    if (secret(el)) return `(${kind} »${nameOf(el) || 'uden navn'}«: spærret, brugeren udfylder det selv)`;
    const more = [];
    const tag = el.tagName.toLowerCase();
    if (tag === 'select') {
      const all = [...el.options].map((o) => tidy(o.textContent, 40));
      more.push(`= »${tidy(el.selectedOptions[0]?.textContent, 60)}«, valg: ${all.slice(0, 20).join(' / ')}${all.length > 20 ? ` … (${all.length} i alt)` : ''}`);
    } else if (kind === 'felt' || kind === 'søgefelt' || kind === 'skyder') {
      const v = el.isContentEditable ? el.innerText : el.value;
      if (v) more.push(`= »${tidy(v, 300)}«`); else more.push('(tomt)');
    }
    if (el.checked || el.getAttribute('aria-checked') === 'true' || el.getAttribute('aria-selected') === 'true' || el.getAttribute('aria-pressed') === 'true') more.push('(valgt)');
    if (el.disabled || el.getAttribute('aria-disabled') === 'true') more.push('(slået fra)');
    if (el.getAttribute('aria-expanded')) more.push(el.getAttribute('aria-expanded') === 'true' ? '(foldet ud)' : '(foldet sammen)');
    if (el.required && !el.value) more.push('(skal udfyldes)');
    return `[${numberOf(el)}] ${kind} »${nameOf(el) || 'uden navn'}« ${more.join(' ')}`.trim();
  }
  function lines(top) {
    const out = [];
    let line = '';
    const flush = () => { const t = line.replace(/\s+/g, ' ').trim(); if (t) out.push(t); line = ''; };
    const walk = (node) => {
      if (out.length > 6000) return;
      if (node.nodeType === 3) { line += node.data; return; }
      if (node.nodeType !== 1 || node === host) return;
      const tag = node.tagName.toLowerCase();
      if (/^(script|style|noscript|template|svg|head|canvas|video|audio|object|embed)$/.test(tag)) {
        if (/^(canvas|video|audio)$/.test(tag) && visible(node)) { flush(); out.push({ canvas: '(tegnet indhold, der ikke kan læses)', video: '(video)', audio: '(lyd)' }[tag]); }
        return;
      }
      if (!visible(node)) return;
      if (tag === 'br') { flush(); return; }
      if (tag === 'img') { if (node.alt) line += ` (billede: ${tidy(node.alt, 80)}) `; return; }
      if (tag === 'iframe' || tag === 'frame') {
        flush();
        const inside = insideOf(node);
        if (inside) walk(inside); else out.push('(en ramme fra et andet sted, som ikke kan læses)');
        return;
      }
      const kind = kindOf(node);
      if (kind) { flush(); out.push(describe(node, kind)); return; }
      if (tag === 'label' && node.control && visible(node.control)) { // teksten står allerede som feltets navn
        for (const k of node.querySelectorAll('input, select, textarea, button, a[href]')) walk(k);
        return;
      }
      const block = !/^(inline|contents)/.test(getComputedStyle(node).display);
      if (block) flush();
      if (/^h[1-6]$/.test(tag)) line += `${'#'.repeat(Number(tag[1]))} `;
      if (tag === 'li') line += '- ';
      const shadow = shadowOf(node);
      for (const k of (shadow || node).childNodes) walk(k);
      if (shadow) for (const slot of shadow.querySelectorAll('slot')) for (const k of slot.assignedNodes()) walk(k);
      if (/^(td|th)$/.test(tag)) { line += ' | '; return; }
      if (block) flush();
    };
    walk(top);
    flush();
    return out;
  }
  const here = () => ({ title: mask(tidy(document.title, 150)), url: location.origin + mask(decodeSafe(location.pathname)) + (location.search ? '?…' : '') });
  const decodeSafe = (s) => { try { return decodeURIComponent(s); } catch { return s; } };
  function read({ nr = null, part = 1 } = {}) {
    const top = nr ? element(nr, false) : document.body;
    if (!top) return { page: '(siden er tom)', ...here() };
    const text = mask(lines(top).join('\n')), parts = [''];
    for (const l of text.split('\n')) {
      if (parts.at(-1).length + l.length > MAX && parts.at(-1)) parts.push('');
      parts[parts.length - 1] += `${l.slice(0, MAX)}\n`;
    }
    const at = Math.min(Math.max(1, part), parts.length);
    return { page: parts[at - 1].trimEnd() || '(ingen tekst)', part: at, parts: parts.length, ...here() };
  }

  // --- Find det igen. Har siden byttet om på noget, siden agenten læste den, stoppes der. ---
  function element(nr, same = true) {
    const found = byNumber.get(nr), el = found?.ref.deref();
    if (!el || !el.isConnected) throw new Error(`Nummer ${nr} er ikke på siden mere. Læs siden igen med browser read.`);
    if (same && found.sig !== signature(el)) throw new Error(`Nummer ${nr} er blevet til noget andet. Læs siden igen med browser read.`);
    return el;
  }

  // --- Hvornår skal brugeren spørges ---
  const word = (w) => new RegExp(`(?<![\\p{L}\\p{N}])(?:${w})(?!\\p{L})`, 'iu');
  const RISK = [
    ['købe eller betale', word('køb|købe|køb nu|bestil\\p{L}*|betal\\p{L}*|til betaling|til kassen|gå til kassen|gennemfør\\p{L}*|afgiv bud|byd|buy|buy now|purchase|order|place order|pay|pay now|checkout|check out|donér|donate|abonn\\p{L}*|subscribe|overfør\\p{L}*|transfer|start prøveperiode|start (free )?trial|opgrader|upgrade')],
    ['slette noget', word('slet\\p{L}*|fjern\\p{L}*|kassér|tøm|ryd|nulstil|annull?[eé]r|opsig\\p{L}*|afmeld\\p{L}*|delete|remove|discard|erase|empty|reset|cancel (order|subscription|booking)|unsubscribe|close account')],
    ['sende noget', word('send|sende|send nu|afsend|indsend|svar alle|udgiv\\p{L}*|publicer|offentliggør|del|slå op|post|tweet|submit|reply|reply all|publish|share|forward|videresend|kommentér|comment|invitér|invite')],
    ['give et ja på dine vegne', word('bekræft\\p{L}*|godkend\\p{L}*|underskriv\\p{L}*|tilmeld\\p{L}*|tillad|jeg accepterer|accepter (vilkår|betingelser)\\p{L}*|confirm|approve|sign|agree|i agree|authorize|allow|accept (terms|invitation)|merge|deploy|opret|opret konto|create account|sign up|register')],
    ['logge ind eller ud', word('log ?ind|login|log ?ud|logout|sign ?in|sign ?out|log ?in|log ?out|fortsæt med (google|apple|facebook|microsoft)|continue with (google|apple|facebook|microsoft)')],
  ];
  const PATHS = [['slette noget', /(delete|remove|slet|destroy)(?![a-z])/i], ['logge ind eller ud', /(logout|signout|log-?ud|sign-?out)(?![a-z])/i], ['købe eller betale', /(checkout|purchase|betaling)(?![a-z])/i], ['give et ja på dine vegne', /(unsubscribe|afmeld|confirm|approve|verify)(?![a-z])/i]];
  function formRisk(form) {
    if (!form) return '';
    const fields = [...form.elements];
    if (fields.some((f) => f.type === 'password')) return 'logge ind eller ud';
    const search = form.getAttribute('role') === 'search' || form.closest('[role="search"]') || fields.some((f) => f.type === 'search') || (form.method === 'get' && fields.filter((f) => /^(text|email|tel|url|number|date|textarea)/.test(f.type) || f.tagName === 'TEXTAREA').length <= 1);
    return search ? '' : 'sende noget';
  }
  function riskOf(el) {
    const own = el.closest('a[href], button, input, [role="button"], [role="menuitem"], summary') || el;
    const name = `${nameOf(own)} ${/^(button|submit|reset|image)$/.test(own.type || '') ? own.value || '' : ''} ${own.title || ''}`;
    const link = own.tagName === 'A' && own.hasAttribute('href');
    if (link && own.hasAttribute('download')) return 'hente en fil';
    if (!link || name.trim().length <= 40) for (const [what, re] of RISK) if (re.test(name)) return what;
    if (link) for (const [what, re] of PATHS) if (re.test(new URL(own.href, location.href).pathname)) return what;
    const submits = (own.tagName === 'BUTTON' && own.type === 'submit') || (own.tagName === 'INPUT' && /^(submit|image)$/.test(own.type));
    if (submits && own.form) return formRisk(own.form);
    // En knap uden navn, lige efter at agenten har skrevet noget, er tit den, der sender
    return typed && !name.trim() && kindOf(own) === 'knap' ? 'trykke på en knap uden navn' : '';
  }

  function check(nr) {
    const el = element(nr);
    if (secret(el)) throw new Error('Feltet er til en adgangskode, en kode eller et kort. Bed brugeren om selv at udfylde det.');
    return { name: mask(nameOf(el)) || 'en knap uden navn', risk: riskOf(el), href: el.tagName === 'A' && el.hasAttribute('href') && /^https?:/.test(el.href) ? el.href : '' };
  }

  // --- Gør ---
  function click(nr) {
    const el = element(nr), kind = kindOf(el);
    if (secret(el)) throw new Error('Feltet er spærret');
    if (el.disabled || el.getAttribute('aria-disabled') === 'true') throw new Error('Den er slået fra lige nu');
    if (kind === 'filvælger') throw new Error('Filer skal brugeren selv vælge');
    el.scrollIntoView({ block: 'center', inline: 'center', behavior: 'instant' });
    const doc = el.ownerDocument, r = [...el.getClientRects()].find((x) => x.width && x.height) || el.getBoundingClientRect();
    const x = r.left + r.width / 2, y = r.top + r.height / 2;
    let top = doc.elementFromPoint(x, y);
    for (let s = top && shadowOf(top); s; s = top && shadowOf(top)) { const deeper = s.elementFromPoint(x, y); if (!deeper || deeper === top) break; top = deeper; }
    const same = !top || el.contains(top) || top.contains(el) || [...(el.labels || [])].some((l) => l.contains(top)) || root(top) !== root(el);
    if (!same) throw new Error(`Noget ligger ovenpå: »${tidy(mask(nameOf(top)), 40) || top.tagName.toLowerCase()}«. Er det en besked, så luk den først.`);
    if (el.tagName === 'A' && /^https?:/.test(el.href) && /^_?(blank|new)/i.test(el.target)) return { open: el.href };
    const at = { bubbles: true, cancelable: true, composed: true, clientX: x, clientY: y, view: doc.defaultView, button: 0 };
    el.dispatchEvent(new PointerEvent('pointerover', at));
    el.dispatchEvent(new MouseEvent('mouseover', at));
    el.dispatchEvent(new PointerEvent('pointerdown', { ...at, buttons: 1, pointerId: 1, isPrimary: true }));
    el.dispatchEvent(new MouseEvent('mousedown', { ...at, buttons: 1 }));
    el.focus?.({ preventScroll: true });
    el.dispatchEvent(new PointerEvent('pointerup', { ...at, pointerId: 1, isPrimary: true }));
    el.dispatchEvent(new MouseEvent('mouseup', at));
    el.click();
    return {};
  }
  const fire = (el, ...types) => { for (const t of types) el.dispatchEvent(t === 'input' ? new InputEvent('input', { bubbles: true, composed: true, inputType: 'insertText' }) : new Event(t, { bubbles: true })); };
  function type(nr, text) {
    const el = element(nr);
    if (secret(el)) throw new Error('Feltet er til en adgangskode, en kode eller et kort. Bed brugeren om selv at udfylde det.');
    if (hasCard(text)) throw new Error('Kortnumre må ikke skrives af en agent');
    if (el.disabled || el.readOnly) throw new Error('Der kan ikke skrives i feltet');
    if (el.type === 'file') throw new Error('Filer skal brugeren selv vælge');
    el.scrollIntoView({ block: 'center', behavior: 'instant' });
    el.focus({ preventScroll: true });
    if (el.tagName === 'SELECT') {
      const want = text.trim().toLowerCase(), all = [...el.options], name = (o) => o.textContent.replace(/\s+/g, ' ').trim().toLowerCase();
      const pick = all.find((o) => name(o) === want) || all.find((o) => o.value.toLowerCase() === want) || all.find((o) => name(o).includes(want));
      if (!pick) throw new Error('Det valg findes ikke på listen');
      Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value').set.call(el, pick.value);
      fire(el, 'input', 'change');
      return { value: tidy(pick.textContent, 80) };
    }
    if (el.isContentEditable) {
      const range = document.createRange();
      range.selectNodeContents(el);
      const s = el.ownerDocument.getSelection();
      s.removeAllRanges();
      s.addRange(range);
      if (!el.ownerDocument.execCommand('insertText', false, text)) { el.textContent = text; fire(el, 'input'); }
    } else if (/^(input|textarea)$/i.test(el.tagName) && !/^(checkbox|radio|button|submit|reset|image|range)$/.test(el.type)) {
      const proto = el.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
      // Siden (React o.l.) skal selv opdage ændringen, så værdien sættes uden om dens egen udgave
      Object.getOwnPropertyDescriptor(proto, 'value').set.call(el, el.maxLength > 0 ? text.slice(0, el.maxLength) : text);
      fire(el, 'input', 'change');
      if (text && !el.value) throw new Error(el.type === 'date' ? 'Datoen skal skrives som 2026-12-24' : 'Feltet tog ikke imod teksten');
    } else throw new Error('Det er ikke et felt, der kan skrives i');
    typed = true;
    return {};
  }

  const NAMES = { enter: 'Enter', tab: 'Tab', escape: 'Escape', esc: 'Escape', op: 'ArrowUp', up: 'ArrowUp', ned: 'ArrowDown', down: 'ArrowDown', venstre: 'ArrowLeft', left: 'ArrowLeft', højre: 'ArrowRight', right: 'ArrowRight', pageup: 'PageUp', pagedown: 'PageDown', home: 'Home', end: 'End', space: ' ', backspace: 'Backspace', delete: 'Delete' };
  const CODES = { Enter: 13, Tab: 9, Escape: 27, ArrowUp: 38, ArrowDown: 40, ArrowLeft: 37, ArrowRight: 39, PageUp: 33, PageDown: 34, Home: 36, End: 35, ' ': 32, Backspace: 8, Delete: 46 };
  function focused() {
    let el = document.activeElement || document.body;
    for (let s = shadowOf(el); s?.activeElement; s = shadowOf(el)) el = s.activeElement;
    return el;
  }
  // Et opdigtet tastetryk gør ikke selv noget ved siden. Det, tasten plejer at gøre, sker derfor her bagefter.
  function keyRisk({ key }) {
    const el = focused();
    if (secret(el) && !/^(tab|esc|escape)$/.test(key)) throw new Error('Markøren står i et felt til en adgangskode, en kode eller et kort');
    if (key !== 'enter' && key !== 'space') return { risk: '', name: '' };
    const kind = kindOf(el);
    if (/^(knap|link|menupunkt)$/.test(kind)) return { risk: riskOf(el), name: nameOf(el) || 'en knap uden navn', href: key === 'enter' && el.tagName === 'A' && /^https?:/.test(el.href) ? el.href : '' };
    if (key === 'space') return { risk: '', name: '' };
    if (el.form) return { risk: formRisk(el.form), name: 'Enter' };
    return { risk: (el.tagName === 'TEXTAREA' || el.isContentEditable) && (el.value || el.innerText || '').trim() ? 'sende noget' : '', name: 'Enter' };
  }
  function key({ key: name, with: held = [] }) {
    const el = focused(), k = NAMES[name] || name;
    if (secret(el) && !/^(Tab|Escape)$/.test(k)) throw new Error('Feltet er spærret');
    const init = { key: k, code: k === ' ' ? 'Space' : k.length === 1 ? (/\d/.test(k) ? `Digit${k}` : `Key${k.toUpperCase()}`) : k, keyCode: CODES[k] || k.toUpperCase().charCodeAt(0), which: CODES[k] || k.toUpperCase().charCodeAt(0),
      ctrlKey: held.includes('ctrl'), shiftKey: held.includes('shift'), altKey: held.includes('alt'), metaKey: held.some((h) => h === 'meta' || h === 'cmd'), bubbles: true, cancelable: true, composed: true };
    const go = el.dispatchEvent(new KeyboardEvent('keydown', init));
    if (go && (k === 'Enter' || k === ' ')) el.dispatchEvent(new KeyboardEvent('keypress', init));
    if (go && held.includes('ctrl') && k === 'a') { if (el.select) el.select(); else getSelection().selectAllChildren(el); }
    if (go && !held.length) {
      const text = /^(input|textarea)$/i.test(el.tagName) && /^(text|search|email|url|tel|textarea)$/.test(el.type);
      if (k === 'Enter') {
        if (el.tagName === 'TEXTAREA') { el.setRangeText('\n', el.selectionStart, el.selectionEnd, 'end'); fire(el, 'input'); }
        else if (el.isContentEditable) document.execCommand('insertLineBreak');
        else if (/^(knap|link|menupunkt)$/.test(kindOf(el))) el.click();
        else if (el.form) { const b = [...el.form.elements].find((x) => x.type === 'submit' && !x.disabled); if (b) b.click(); else el.form.requestSubmit(); }
      } else if (k === 'Tab') {
        const all = [...document.querySelectorAll('a[href], button, input:not([type=hidden]), select, textarea, [tabindex], [contenteditable=true]')].filter((x) => x.tabIndex >= 0 && !x.disabled && visible(x));
        all[(all.indexOf(el) + 1) % all.length]?.focus();
      } else if ((k === 'Backspace' || k === 'Delete') && text) {
        const [a, b] = [el.selectionStart, el.selectionEnd];
        el.setRangeText('', a === b && k === 'Backspace' ? Math.max(0, a - 1) : a, a === b && k === 'Delete' ? b + 1 : b, 'end');
        fire(el, 'input');
      } else if (!text && /^(PageUp|PageDown|Home|End|ArrowUp|ArrowDown)$/.test(k)) scroll({ to: { PageUp: 'op', PageDown: 'ned', Home: 'top', End: 'bund', ArrowUp: 'lidtop', ArrowDown: 'lidtned' }[k] });
    } else if (go && held.join() === 'shift' && k === 'Enter' && el.isContentEditable) document.execCommand('insertLineBreak');
    el.dispatchEvent(new KeyboardEvent('keyup', init));
    return {};
  }
  function scroll({ to, nr }) {
    if (nr) { element(nr, false).scrollIntoView({ block: 'center', behavior: 'instant' }); return {}; }
    const main = document.scrollingElement;
    // Mange sider ruller ikke selv, men har en stor boks, der gør
    const box = main.scrollHeight > main.clientHeight + 4 ? main : [...document.querySelectorAll('body *')].filter((e) => e.scrollHeight > e.clientHeight + 40 && e.clientHeight > innerHeight / 3 && /auto|scroll/.test(getComputedStyle(e).overflowY)).sort((a, b) => b.clientWidth * b.clientHeight - a.clientWidth * a.clientHeight)[0] || main;
    const h = box.clientHeight * 0.85;
    box.scrollTo({ top: { op: box.scrollTop - h, ned: box.scrollTop + h, top: 0, bund: box.scrollHeight, lidtop: box.scrollTop - 60, lidtned: box.scrollTop + 60 }[to], behavior: 'instant' });
    const left = Math.max(0, box.scrollHeight - box.clientHeight - box.scrollTop);
    return { note: left < 5 ? 'Du er i bunden' : `${Math.round((box.scrollTop / (box.scrollHeight - box.clientHeight)) * 100)} % nede` };
  }
  const hasText = (text) => document.body?.innerText.toLowerCase().includes(text.toLowerCase()) || false;

  // --- Rammen, brugeren ser ---
  let host = null, cover = null, port = null, said = 0, moved = null;
  const tell = (m) => { try { port?.postMessage(m); } catch {} };
  function touched(e) {
    if (!e.isTrusted || e.composedPath().includes(host)) return;
    if (e.type === 'mousemove') { // et lille ryk tæller ikke
      const from = moved && Date.now() - moved.at < 1000 ? moved : (moved = { x: e.clientX, y: e.clientY, at: Date.now() });
      if (Math.hypot(e.clientX - from.x, e.clientY - from.y) < 40) return;
    }
    if (Date.now() - said < 400) return;
    said = Date.now();
    tell({ type: 'touched' });
  }
  const HEARD = ['pointerdown', 'keydown', 'wheel', 'touchstart', 'mousemove'];
  const keep = new MutationObserver(() => { if (host && !host.isConnected) show(); });
  function show() {
    document.documentElement.append(host);
    try { host.showPopover(); } catch {} // øverst, også over sidens egne bokse
  }
  function frame(on, text = 'Agenten arbejder her') {
    if (!on) {
      keep.disconnect();
      host?.remove();
      for (const t of HEARD) removeEventListener(t, touched, true);
      const p = port;
      host = cover = port = null;
      try { p?.disconnect(); } catch {}
      return {};
    }
    if (host) { host.words.textContent = text; return {}; }
    host = document.createElement('div');
    host.setAttribute('popover', 'manual');
    host.style.cssText = 'all:initial;position:fixed;inset:0;width:100vw;height:100vh;margin:0;padding:0;border:0;background:none;overflow:visible;pointer-events:none;z-index:2147483647;display:block';
    const shadow = host.attachShadow({ mode: 'closed' }), sheet = new CSSStyleSheet();
    sheet.replaceSync(`
      .ring { position:fixed; inset:0; border:3px solid #d97757; box-shadow:inset 0 0 22px rgba(217,119,87,.55); pointer-events:none; }
      .bar { position:fixed; left:50%; bottom:18px; transform:translateX(-50%); display:flex; align-items:center; gap:10px; padding:6px 6px 6px 16px; border-radius:999px; background:#262624; color:#faf9f5; box-shadow:0 6px 24px rgba(0,0,0,.4); font:500 14px/1.3 system-ui, sans-serif; pointer-events:auto; white-space:nowrap; }
      button { min-height:36px; padding:0 16px; border:0; border-radius:999px; background:#d97757; color:#1f1e1d; font:inherit; font-weight:600; cursor:pointer; }
      button:hover { background:#e68a6b; } button:focus-visible { outline:2px solid #fff; outline-offset:2px; }
      .cover { position:fixed; background:#3a3937; border-radius:4px; }`);
    shadow.adoptedStyleSheets = [sheet];
    const make = (tag, cls, words) => Object.assign(document.createElement(tag), { className: cls, textContent: words || '' });
    const stop = make('button', '', 'Stop'), bar = make('div', 'bar');
    host.words = make('span', '', text);
    cover = make('div', '');
    stop.type = 'button';
    stop.addEventListener('click', (e) => { if (e.isTrusted) { tell({ type: 'stop' }); frame(false); } });
    bar.append(host.words, stop);
    shadow.append(make('div', 'ring'), cover, bar);
    for (const t of HEARD) addEventListener(t, touched, { capture: true, passive: true });
    port = chrome.runtime.connect({ name: 'side' });
    port.onDisconnect.addListener(() => { port = null; frame(false); });
    show();
    keep.observe(document.documentElement, { childList: true });
    return {};
  }

  // Før et billede: dæk koder, kort og rammer fra andre steder. Brugeren har kun sagt ja til netop denne side.
  async function covered(on) {
    if (!cover) return { ok: false };
    cover.replaceChildren();
    if (!on) return { ok: true };
    const boxes = [];
    const put = (r, dx, dy) => { if (r.width && r.height) boxes.push([r.left + dx, r.top + dy, r.width, r.height]); };
    const look = (base, dx, dy) => {
      let text = '';
      const parts = [];
      for (const el of base.querySelectorAll('*')) {
        const s = shadowOf(el);
        if (s && el !== host) look(s, dx, dy);
        if (secret(el)) put(el.getBoundingClientRect(), dx, dy);
        if (/^(IFRAME|FRAME|OBJECT|EMBED)$/.test(el.tagName)) {
          const r = el.getBoundingClientRect(), inside = el.tagName.endsWith('FRAME') && insideOf(el);
          if (inside) look(inside, dx + r.left + el.clientLeft, dy + r.top + el.clientTop); else put(r, dx, dy);
        }
        if (/^(INPUT|TEXTAREA)$/.test(el.tagName) && mask(el.value || '') !== el.value) put(el.getBoundingClientRect(), dx, dy);
      }
      const texts = (base.ownerDocument || base).createTreeWalker(base, NodeFilter.SHOW_TEXT);
      for (let n = texts.nextNode(); n; n = texts.nextNode()) {
        if (/^(SCRIPT|STYLE)$/.test(n.parentElement?.tagName)) continue;
        parts.push([text.length, n]);
        text += `${n.data}\n`;
      }
      const hide = (from, to) => {
        for (const [at, n] of parts) {
          const a = Math.max(0, from - at), b = Math.min(n.length, to - at);
          if (a >= b) continue;
          const r = n.ownerDocument.createRange();
          r.setStart(n, a);
          r.setEnd(n, b);
          for (const c of r.getClientRects()) put(c, dx, dy);
        }
      };
      for (const m of text.matchAll(CARD)) if (luhn(m[0].replace(/\D/g, ''))) hide(m.index, m.index + m[0].length);
      for (const m of text.matchAll(CODE)) hide(m.index + m[1].length, m.index + m[0].length);
    };
    look(document.documentElement, 0, 0);
    for (const [x, y, w, h] of boxes.slice(0, 500)) {
      const c = document.createElement('div');
      c.className = 'cover';
      Object.assign(c.style, { left: `${x - 2}px`, top: `${y - 2}px`, width: `${w + 4}px`, height: `${h + 4}px` });
      cover.append(c);
    }
    await new Promise((done) => { requestAnimationFrame(() => requestAnimationFrame(done)); setTimeout(done, 1500); });
    return { ok: true, count: boxes.length, width: innerWidth };
  }

  const isHub = () => document.querySelector('meta[name="apple-mobile-web-app-title"]')?.content === 'AI CLI Hub';
  const DO = { back: () => { if (history.length < 2) throw new Error('Der er ingen side at gå tilbage til'); setTimeout(() => history.back(), 0); return {}; }, read, check, click, type, key, keyRisk, scroll, hasText, frame, covered, here, selection: () => ({ text: mask(String(getSelection())).slice(0, 20000), ...here() }), page: () => ({ text: mask(lines(document.body).join('\n')).replace(/^\[\d+\] /gm, '').slice(0, 200_000), ...here() }) };
  // site: den side, brugeren har sagt ja til. Er fanen nået videre imens, sker der ingenting.
  globalThis.__aihub = async (site, what, ...given) => {
    if (location.origin !== site) return { error: 'moved' };
    if (isHub()) return { error: 'Det er selve hubben. Den må en agent ikke styre gennem browseren.' };
    try { return { value: await DO[what](...given) }; } catch (e) { return { error: String(e.message || e).slice(0, 300) }; }
  };
})();
