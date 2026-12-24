// Arkivér, slet med fortryd, listen over det, der er lagt væk, og "Hent samtalen".
(() => {
  const ui = window.__ui, S = window.__chatState;
  const { el, api } = ui;
  const UNDO = 6000;
  let recent = [], until = 0; // det, "Fortryd" tager tilbage

  const busy = (c) => Boolean(c.running || c.behind > 0 || S.activeRuns[c.id]);
  const stuck = () => window.__pages.toast('Det gik ikke. Prøv igen.');

  function openChat(id) {
    if (ui.phone.matches && window.__mobile) return window.__mobile.openChat(id);
    document.querySelector('.nav-item[data-view="chat"]')?.click();
    return window.__openChat(id);
  }
  // Samtalen forsvinder straks. Er den åben, går man tilbage til forsiden.
  function takeAway(c) {
    const open = S.activeChatId === c.id;
    if (open) {
      if (ui.phone.matches && window.__mobile) window.__mobile.back(); else window.__closeChat();
    }
    window.__dropChat(c.id);
    return open;
  }
  function offer(what, item) {
    if (Date.now() > until || recent[0]?.what !== what) recent = [];
    recent.push({ what, ...item });
    until = Date.now() + UNDO;
    window.__pages.toast(recent.length > 1 ? `${recent.length} ${what.toLowerCase()}` : what, 'Fortryd', async () => {
      const back = recent;
      recent = [];
      window.__pages.toast('Hentet frem');
      try {
        for (const x of back) await x.undo();
        await window.__reloadChats();
        const open = back.find((x) => x.open);
        if (open) await window.__openChat(open.id);
      } catch { stuck(); }
    }, UNDO);
    // Over skrivefeltet, så den ikke dækker det eller ikonerne under det.
    const field = document.querySelector('#view-chat.active .composer-shell')?.getBoundingClientRect();
    if (field?.height && field.bottom > innerHeight - 110) requestAnimationFrame(() => {
      const t = document.querySelector('.pg-toast');
      if (t) t.style.bottom = `${innerHeight - field.top + 10}px`;
    });
  }

  const setArchived = (id, on) => api(`/api/chats/${id}/archive`, { on });
  const restore = (id) => api(`/api/chats/${id}/restore`, {});

  async function archive(c, on = true) {
    try {
      if (!on) {
        await setArchived(c.id, false);
        await window.__reloadChats();
        return window.__pages.toast('Hentet frem fra arkivet');
      }
      const open = takeAway(c);
      await setArchived(c.id, true);
      await window.__reloadChats();
      offer('Arkiveret', { id: c.id, open, undo: () => setArchived(c.id, false) });
    } catch { stuck(); window.__reloadChats(); }
  }

  async function remove(c) {
    const row = S.chats.find((x) => x.id === c.id), run = S.activeRuns[c.id];
    const outside = row?.outside || (run?.external && !row?.running); // startet uden for hubben, så hubben kan ikke stoppe det
    const text = outside ? 'Der arbejdes stadig i den i et andet program. Det fortsætter, selv om du sletter samtalen her.' : row?.behind && !row.running ? 'Der arbejdes stadig i baggrunden i den. Vil du slette den alligevel?' : 'Der svares stadig. Svaret stoppes, hvis du sletter.';
    if (busy(c) && !await ui.ask({ title: 'Slet samtalen?', text, yes: 'Slet', danger: true })) return;
    const kept = Boolean(c.message_count || c.queued || c.messages?.length || busy(c));
    try {
      const open = takeAway(c);
      await window.__deleteChat(c.id);
      if (kept) offer('Slettet', { id: c.id, open, undo: () => restore(c.id) });
    } catch { stuck(); window.__reloadChats(); }
  }

  // Arkiveret: står ikke på listen, og der er ikke skrevet i den siden.
  const archived = (c) => Boolean(c && (c.archived || S.activeChat?.id === c.id && S.activeChat.archived) && !S.chats.some((x) => x.id === c.id));
  const toggle = (c) => archive(c, !archived(c));

  // --- Det, der er lagt væk ---
  const day = (t) => new Date(t * 1000).toLocaleDateString('da-DK', { day: 'numeric', month: 'short' });
  const left = (t) => {
    const n = Math.max(1, Math.ceil((t + 30 * 86400 - Date.now() / 1000) / 86400));
    return `Slettes helt om ${n} ${n === 1 ? 'dag' : 'dage'}`;
  };
  function button(cls, text, run) {
    const b = el('button', cls, text);
    b.type = 'button';
    b.addEventListener('click', () => run(b));
    return b;
  }

  async function open() {
    const body = el('div', 'ar-body', ui.loading());
    const me = ui.sheet({ title: 'Arkiverede og slettede', body });
    let data;
    async function draw() {
      try { data = await api('/api/away'); } catch (err) { body.replaceChildren(ui.note(err.message)); return; }
      const row = (c, gone) => {
        const act = (run) => async () => { try { await run(); await window.__reloadChats(); } catch (err) { ui.toast(err.message, true); } await draw(); };
        const title = c.title && c.title !== 'Ny opgave' ? window.__raa(c.title) : 'Ny samtale';
        const main = button('ar-open', '', () => { me.close(); openChat(c.id); });
        main.append(el('span', 'ar-title', title), el('small', '', gone ? left(c.deleted) : `Arkiveret ${day(c.archived)}`));
        main.disabled = gone; // en slettet samtale hentes frem, før den kan åbnes
        const back = button('ar-act', 'Hent frem', act(() => (gone ? restore(c.id) : setArchived(c.id, false))));
        back.setAttribute('aria-label', `Hent frem: ${title}`);
        const end = gone && button('ar-act danger', 'Slet helt', (b) => {
          if (!b.dataset.sure) { b.dataset.sure = '1'; b.textContent = 'Tryk igen'; return; }
          act(() => api(`/api/chats/${c.id}?now=${c.deleted}`, null, 'DELETE'))();
        });
        return el('div', 'ar-row', main, el('span', 'ar-acts', back, end || ''));
      };
      const part = (name, rows, none, foot) => el('section', 'ar-part', el('h3', '', name), ...(rows.length ? rows : [el('p', 'ar-none', none)]), foot && el('p', 'ar-none', foot));
      body.replaceChildren(
        part('Arkiverede', data.archived.map((c) => row(c, false)), 'Ingen arkiverede samtaler.'),
        part('Slettet for nylig', data.deleted.map((c) => row(c, true)), 'Intet er slettet de sidste 30 dage.', data.deleted.length ? 'Efter 30 dage slettes samtalen helt, også dens filer.' : ''),
      );
    }
    await draw();
  }

  // --- Hent samtalen som en fil, der kan læses ---
  async function save(id) {
    try {
      const res = await fetch(`/api/chats/${id}/export`, { credentials: 'same-origin' });
      if (!res.ok) throw new Error();
      const name = decodeURIComponent(/filename\*=UTF-8''([^;]+)/.exec(res.headers.get('Content-Disposition') || '')?.[1] || 'samtale.md');
      const file = new File([await res.blob()], name, { type: 'text/markdown' });
      const download = () => {
        const a = Object.assign(document.createElement('a'), { href: URL.createObjectURL(file), download: name });
        a.click();
        setTimeout(() => URL.revokeObjectURL(a.href), 30000);
      };
      // På telefonen giver delemenuen valget "Gem i Arkiver".
      if (matchMedia('(pointer:coarse)').matches && navigator.canShare?.({ files: [file] })) {
        await navigator.share({ files: [file] }).catch((err) => { if (err.name !== 'AbortError') download(); });
      } else download();
    } catch { window.__pages.toast('Samtalen kunne ikke hentes. Prøv igen.'); }
  }

  window.__away = { archive, remove, toggle, archived, open, save };
})();
