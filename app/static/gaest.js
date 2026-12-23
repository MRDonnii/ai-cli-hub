(() => {
  const $ = (id) => document.getElementById(id);
  const get = (k) => { try { return localStorage.getItem(k) || ''; } catch { return ''; } };
  const set = (k, v) => { try { v ? localStorage.setItem(k, v) : localStorage.removeItem(k); } catch {} };
  const from = new URLSearchParams(location.search).get('fra');
  if (from && /^https?:\/\/[^/\s]+$/.test(from)) set('aihub_gaest_fra', from);
  const home = get('aihub_gaest_fra');
  if (home) { $('home').href = home; $('home').hidden = false; }
  let timer;
  const show = (title, text, code, form) => {
    $('title').textContent = title;
    $('text').textContent = text;
    $('code').textContent = code || '';
    $('code').hidden = !code;
    $('form').hidden = !form;
  };
  const start = () => { clearInterval(timer); set('aihub_gaest_key', ''); };
  async function check(go) {
    const key = get('aihub_gaest_key');
    if (!key) return;
    let res;
    try { res = await fetch('/api/gaest/status', { headers: { 'X-Gaest-Key': key } }); } catch { return; }
    if (res.status === 401) { start(); return show('Bed om adgang', 'Der kom intet svar i tide. Send gerne forespørgslen igen.', '', true); }
    if (!res.ok) return;
    const s = await res.json();
    if (s.status === 'pending') return show('Venter på svar', 'Sig koden til ejeren, så de kan se, at det er dig.', s.code);
    clearInterval(timer);
    if (s.status === 'active') {
      show('Du har fået adgang', 'Adgangen slutter automatisk, når tiden er gået.');
      $('go').hidden = false;
      if (go) location.assign('/');
      return;
    }
    start();
    show(s.status === 'denied' ? 'Der blev sagt nej' : 'Gæsteadgangen er slut', 'Du kan sende en ny forespørgsel.', '', true);
  }
  const watch = () => { clearInterval(timer); timer = setInterval(() => check(true), 3000); };
  $('form').addEventListener('submit', async (e) => {
    e.preventDefault();
    try {
      const res = await fetch('/api/gaest/request', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name: $('name').value }) });
      const data = await res.json();
      if (!res.ok) return show('Bed om adgang', data.detail || 'Det gik ikke', '', true);
      set('aihub_gaest_key', data.key);
      set('aihub_gaest_name', $('name').value);
      check(true);
      watch();
    } catch { show('Bed om adgang', 'Hubben svarer ikke. Prøv igen.', '', true); }
  });
  $('name').value = get('aihub_gaest_name');
  if (get('aihub_gaest_key')) { check(false); watch(); }
})();
