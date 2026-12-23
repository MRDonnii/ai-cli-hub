// Adgang udefra med Tailscale: forbind, godkend, og vælg, hvem der slipper for adgangskoden.
(() => {
  const ui = window.__ui;
  const { $, el, row, group, note } = ui;
  const box = $('ts-box');
  let timer, shown = '', edited = false; // der er skrevet noget, som ikke er gemt

  const api = (path, body) => ui.api(`/api/tailscale/${path}`, body);
  const button = (label, path, cls = '') => ui.button(label, async () => paint(await api(path, path === 'status' ? undefined : {})), { cls });
  function link(label, href) {
    const a = el('a', 'u-btn lead', label);
    if (/^https?:\/\//.test(href)) a.href = href;
    a.target = '_blank';
    a.rel = 'noopener';
    return a;
  }
  const card = (title, text, ...btns) => el('div', 'u-card u-hero', el('h2', '', title), note(text, 'soft'), btns.length > 0 && el('div', 'u-btns', ...btns));

  // Hvem der logges ind uden kode, når de kommer gennem Tailscale
  function loginChoices(ts) {
    const always = ts.allow_fixed.length ? ts.allow_fixed : ts.owner ? [ts.owner] : [];
    const others = ui.field('Andre, der også må', { value: ts.allow.join(', '), placeholder: 'navn@eksempel.dk, flere med komma imellem', inputMode: 'email' });
    const auto = row({ icon: 'key', title: 'Log mig ind uden kode', sub: 'Når jeg kommer gennem Tailscale', on: ts.sso, onToggle: () => save() });
    const on = auto.querySelector('input');
    on.disabled = ts.sso_locked;
    const save = async () => paint(await api('settings', { sso: on.checked, allow: others.value.split(',') }));
    const keep = ui.button('Gem', save);
    keep.hidden = true;
    others.addEventListener('input', () => { edited = true; keep.hidden = false; });
    return el('div', 'u-stack',
      group('Login', [auto], always.length ? `Gælder ${always.join(', ')}. Alle andre skal bruge adgangskode.` : ''),
      el('div', 'ts-others', others.box, keep));
  }

  function paint(ts) {
    clearTimeout(timer);
    shown = JSON.stringify(ts);
    edited = false;
    ui.setValue('access', ts.state === 'Running' ? 'Forbundet' : 'Fra');
    const off = () => button('Afbryd', 'disconnect');
    const out = [];
    if (!ts.installed) out.push(card('Opdatér hubben først', 'Adgang udefra følger med fra version 4.10.3.', ui.button('Gå til Opdateringer', () => ui.open('updates'), { cls: 'lead' })));
    else if (ts.state === 'Running') {
      out.push(ts.serve_url
        ? card('Der mangler ét klik', 'Sikre adresser skal slås til i din Tailscale. Siden her følger selv med bagefter.', link('Slå sikker adresse til', ts.serve_url))
        : card('Du er forbundet', 'Åbn adressen på dine egne enheder med Tailscale, også når du ikke er hjemme.'));
      if (ts.url) out.push(group('Din adresse', [row({ icon: 'globe', title: ts.url.replace('https://', ''), href: ts.url })]));
      out.push(loginChoices(ts), ts.external ? note('Forbindelsen styres uden for hubben, f.eks. af serveren.', 'soft') : off());
    } else if (ts.login_url) out.push(card('Godkend hubben', 'Log ind med din Tailscale-konto. Siden her følger selv med, når du har sagt ja.', link('Godkend i Tailscale', ts.login_url), off()));
    else if (ts.state === 'NeedsMachineAuth') out.push(card('Venter på godkendelse', 'Den, der bestyrer jeres Tailscale, skal godkende hubben.', off()));
    else if (ts.enabled && !ts.error && ts.state !== 'NeedsLogin') out.push(card('Forbinder …', 'Det tager normalt under et halvt minut.', off()));
    else out.push(card('Brug hubben, når du er ude', 'Med Tailscale kan du åbne den sikkert fra telefon og computer. Der skal ikke åbnes noget i din router, og du skal kun have en gratis konto.', button('Forbind Tailscale', 'connect', 'lead')));
    if (ts.error) out.push(note(ts.error, 'bad'));
    box.replaceChildren(...out);
    follow(ts);
  }

  // Siden følger selv med, mens der mangler noget. Den tegnes kun om, når noget er ændret, og aldrig midt i en indtastning.
  const visible = () => box.offsetParent !== null;
  function follow(ts) {
    clearTimeout(timer);
    if (!ts.enabled || (ts.state === 'Running' && !ts.serve_url)) return;
    timer = setTimeout(async () => {
      if (!visible()) return;
      const now = await api('status').catch(() => null);
      if (now && !edited && JSON.stringify(now) !== shown) paint(now);
      else follow(edited || !now ? ts : now);
    }, 3000);
  }

  ui.onView('access', async () => {
    if (!box.childElementCount) box.append(ui.loading());
    try { paint(await api('status')); } catch (e) { box.replaceChildren(note(e.message, 'bad'), button('Prøv igen', 'status')); }
  });
})();
