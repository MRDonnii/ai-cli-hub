// Indstillinger → Udseende: Automatisk, Lys og Mørk. Selve skiftet ligger øverst i index.html (window.aihubTema).
(() => {
  const view = document.getElementById('view-settings');
  if (!view || !window.aihubTema) return;
  // Et lille billede af appen i de viste farver
  const billede = (bg, side, felt, tekst) => `<svg viewBox="0 0 80 60" preserveAspectRatio="xMidYMid slice" aria-hidden="true"><rect width="80" height="60" fill="${bg}"/><rect width="20" height="60" fill="${side}"/><path d="M5 10h10M5 16h8M5 22h9" stroke="${tekst}" stroke-opacity=".35" stroke-width="2" stroke-linecap="round"/><rect x="47" y="9" width="27" height="9" rx="4.5" fill="${felt}"/><path d="M27 25h40M27 31h32" stroke="${tekst}" stroke-opacity=".55" stroke-width="2" stroke-linecap="round"/><rect x="26" y="44" width="48" height="11" rx="5.5" fill="${felt}" stroke="${tekst}" stroke-opacity=".18"/><circle cx="68" cy="49.5" r="3.5" fill="#d97757"/></svg>`;
  const lys = billede('#faf9f5', '#f0eee6', '#ffffff', '#141413');
  const moerk = billede('#262624', '#1f1e1d', '#3a3937', '#faf9f5');
  const fliser = document.createElement('div');
  fliser.className = 'tema-fliser';
  fliser.setAttribute('role', 'group');
  fliser.setAttribute('aria-label', 'Udseende');
  for (const [id, navn, svg] of [['auto', 'Automatisk', lys + moerk], ['light', 'Lys', lys], ['dark', 'Mørk', moerk]]) {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'tema-flise';
    b.dataset.tema = id;
    b.innerHTML = `<span class="tema-billede">${svg}</span><span>${navn}</span>`;
    b.addEventListener('click', () => window.aihubTema.set(id));
    fliser.append(b);
  }
  const vis = () => fliser.querySelectorAll('button').forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.tema === window.aihubTema.get())));
  window.addEventListener('aihub-tema', vis);
  vis();
  // Lægges i panelet "Udseende", som shell.js laver (øverst på siden)
  const panel = [...view.querySelectorAll('.panel')].find((p) => p.querySelector('h2')?.textContent === 'Udseende');
  if (!panel) return;
  panel.querySelector('.panel-head').after(fliser);
  // Tekstens størrelse. Prøven herunder viser den med det samme
  if (window.aihubTekst) {
    const linje = (cls, tekst) => Object.assign(document.createElement('p'), { className: cls, textContent: tekst });
    const valg = document.createElement('div'), prove = linje('tekst-prove', 'Sådan ser teksten ud i dine samtaler.');
    valg.className = 'btn-row tekst-valg';
    valg.setAttribute('role', 'group');
    valg.setAttribute('aria-label', 'Tekst i samtaler');
    const knapper = [['lille', 'Lille'], ['normal', 'Normal'], ['stor', 'Stor'], ['storst', 'Størst']].map(([id, navn]) => {
      const b = document.createElement('button');
      b.type = 'button';
      b.textContent = navn;
      b.addEventListener('click', () => { window.aihubTekst.set(id); mal(); });
      return [id, b];
    });
    const mal = () => knapper.forEach(([id, b]) => {
      const paa = window.aihubTekst.get() === id;
      b.className = `btn btn-sm ${paa ? 'btn-primary' : 'btn-ghost'}`;
      b.setAttribute('aria-pressed', String(paa));
    });
    mal();
    valg.append(...knapper.map(([, b]) => b));
    fliser.after(linje('muted', 'Tekst i samtaler'), valg, prove);
  }
  // Rækken under fliserne (Nyt/Klassisk) får sin egen lille overskrift
  const om = document.createElement('p');
  om.className = 'muted';
  om.textContent = 'Opbygning';
  (panel.querySelector('.tekst-prove') || fliser).after(om);
})();
