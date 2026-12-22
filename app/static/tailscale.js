(() => {
  const box = document.getElementById('ts-box');
  let timer = null;
  let shownState = '';
  let edited = false; // der er skrevet noget, som ikke er gemt

  async function api(path, body) {
    const res = await fetch(`/api/tailscale/${path}`, {
      credentials: 'same-origin',
      ...(body ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) } : {}),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(typeof data.detail === 'string' ? data.detail : `HTTP ${res.status}`);
    return data;
  }

  function el(tag, cls, text) {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined) n.textContent = text;
    return n;
  }

  function link(cls, text, href) {
    const a = el('a', cls, text);
    if (/^https?:\/\//.test(href)) a.href = href;
    a.target = '_blank';
    a.rel = 'noopener';
    return a;
  }

  function row(...nodes) {
    const r = el('div', 'btn-row');
    r.append(...nodes);
    return r;
  }

  const problem = el('div', 'muted');
  function button(cls, text, busyText, work) {
    const b = el('button', `btn btn-sm ${cls}`, text);
    b.type = 'button';
    b.addEventListener('click', async () => {
      b.disabled = true;
      b.textContent = busyText;
      try {
        render(await work());
      } catch (e) {
        // Det, man har skrevet, bliver stående.
        problem.textContent = `Fejl: ${e.message}`;
        b.closest('.btn-row').after(problem);
        b.disabled = false;
        b.textContent = text;
      }
    });
    return b;
  }

  // Hvem der logges ind uden kode, når de kommer gennem Tailscale.
  function loginChoices(ts) {
    const wrap = el('div', 'form-stack');
    const label = el('label');
    label.style.cssText = 'display:flex;flex-direction:row;gap:10px;align-items:center';
    const on = el('input');
    on.type = 'checkbox';
    on.checked = ts.sso;
    on.disabled = ts.sso_locked;
    label.append(on, el('span', '', 'Log mig automatisk ind, når jeg kommer gennem Tailscale'));
    wrap.append(label);
    const always = ts.allow_fixed.length ? ts.allow_fixed : ts.owner ? [ts.owner] : [];
    if (always.length) wrap.append(el('div', 'muted', `Gælder: ${always.join(', ')}. Alle andre skal bruge adgangskode.`));
    const others = el('label');
    const field = el('input', 'input');
    field.value = ts.allow.join(', ');
    field.placeholder = 'navn@eksempel.dk, flere adskilles med komma';
    others.append(el('span', '', 'Andre, der også må logge automatisk ind (valgfrit)'), field);
    wrap.addEventListener('input', () => { edited = true; });
    wrap.append(others, row(button('btn-ghost', 'Gem', 'Gemmer …', () => api('settings', { sso: on.checked, allow: field.value.split(',') }))));
    return wrap;
  }

  function render(ts, error) {
    clearTimeout(timer);
    shownState = JSON.stringify(ts);
    edited = false;
    if (!ts) {
      box.replaceChildren(el('div', 'muted', error), row(button('btn-ghost', 'Prøv igen', 'Henter …', () => api('status'))));
      return;
    }
    const out = [];
    const connect = (text) => row(button('btn-primary', text, 'Forbinder …', () => api('connect', {})));
    const off = () => row(button('btn-ghost', 'Afbryd', 'Afbryder …', () => api('disconnect', {})));
    if (!ts.installed) {
      out.push(el('div', 'muted', 'Tailscale følger med fra version 4.10.3. Opdatér hubben, så kan du slå det til her.'));
    } else if (ts.state === 'Running') {
      out.push(row(el('span', 'badge badge-ok', 'Forbundet'), ...(ts.url ? [link('', ts.url.replace('https://', ''), ts.url)] : [])));
      if (ts.serve_url) {
        out.push(el('div', 'muted', 'Mangler ét klik: Sikre adresser (HTTPS) skal slås til i din Tailscale. Siden her opdaterer sig selv bagefter.'),
          row(link('btn btn-sm btn-primary', 'Slå sikker adresse til', ts.serve_url)));
      } else {
        out.push(el('div', 'muted', 'Åbn adressen på dine egne enheder med Tailscale, også når du ikke er hjemme.'));
      }
      out.push(loginChoices(ts));
      out.push(ts.external ? el('div', 'muted', 'Forbindelsen styres uden for hubben, f.eks. af Unraid.') : off());
    } else if (ts.login_url) {
      out.push(el('div', 'muted', 'Tryk på knappen, og log ind med din Tailscale-konto. Siden her opdaterer sig selv, når du har godkendt hubben.'),
        row(link('btn btn-sm btn-primary', 'Godkend i Tailscale', ts.login_url)), off());
    } else if (ts.state === 'NeedsMachineAuth') {
      out.push(el('div', 'muted', 'Hubben venter på at blive godkendt af den, der bestyrer jeres Tailscale.'), off());
    } else if (ts.enabled && !ts.error && ts.state !== 'NeedsLogin') {
      out.push(el('div', 'muted', 'Starter Tailscale …'), off());
    } else {
      out.push(el('div', 'muted', 'Med Tailscale kan du bruge hubben sikkert fra telefon og computer, også når du ikke er hjemme. Der skal ikke åbnes noget i din router. Det er indbygget, og du skal kun have en gratis Tailscale-konto.'),
        connect('Forbind Tailscale'));
    }
    if (ts.error) out.push(el('div', 'muted', `Fejl: ${ts.error}`));
    box.replaceChildren(...out);
    waitForMore(ts);
  }

  // Siden følger selv med, mens der mangler noget. Den tegnes kun om, når noget er ændret, og aldrig midt i en indtastning.
  function waitForMore(ts) {
    clearTimeout(timer);
    if (!ts.enabled || (ts.state === 'Running' && !ts.serve_url)) return;
    timer = setTimeout(async () => {
      if (!box.isConnected || box.offsetParent === null) return;
      let now = null;
      try { now = await api('status'); } catch {}
      if (now && !edited && JSON.stringify(now) !== shownState) render(now);
      else waitForMore(edited || !now ? ts : now);
    }, 3000);
  }

  async function load() {
    if (!box.isConnected || box.offsetParent === null) return;
    try { render(await api('status')); } catch (e) { render(null, e.message); }
  }

  window.__loadTailscale = load;
})();
