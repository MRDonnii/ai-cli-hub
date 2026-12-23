// Skifteren øverst: Alle, Chat eller Code. Den bestemmer, hvilke samtaler listerne viser, og hvad en ny samtale bliver.
// '' = alle, 'chat' = almindelige samtaler, 'agent' = Code. Følger altid med, når man åbner en samtale af den anden slags.
(() => {
  const root = document.documentElement;
  const KINDS = [['', 'Alle', '<path d="M5 7h14M5 12h14M5 17h14"/>'], ['chat', 'Chat', '<path d="M12 4.5a7.5 7.5 0 1 1-3.7 14L4.5 19.5l1-3.7A7.5 7.5 0 0 1 12 4.5z"/>'], ['agent', 'Code', '<path d="m8.5 8-4 4 4 4M15.5 8l4 4-4 4"/>']];
  const get = (k) => { try { return localStorage.getItem(k) || ''; } catch { return ''; } };
  const put = (k, v) => { try { localStorage.setItem(k, v); } catch {} };
  const kindOf = (c) => (c.surface === 'chat' ? 'chat' : 'agent');
  const surface = () => (root.classList.contains('chat-surface') ? 'chat' : 'agent');
  let kind = KINDS.some(([id]) => id === get('aihub_kind')) ? get('aihub_kind') : '';
  // Gæster med kun egne samtaler har kun chat, og det klassiske udseende har ingen skifter
  const now = () => (document.body.classList.contains('guest-own') || !root.classList.contains('shell') ? '' : kind);
  const fits = (c) => !now() || kindOf(c) === now();
  const bars = [];
  function paint() {
    const S = window.__chatState;
    bars.forEach(({ buttons, current }) => {
      const at = current();
      buttons.forEach(([id, name, b]) => {
        const on = String(id === at), news = Boolean(id && at && id !== at && S?.chats.some((c) => kindOf(c) === id && c.id !== S.activeChatId && S.unreadChatIds.has(c.id)));
        const label = news ? `${name}, nyt svar` : name;
        if (b.getAttribute('aria-pressed') !== on) b.setAttribute('aria-pressed', on);
        if (b.getAttribute('aria-label') !== label) b.setAttribute('aria-label', label);
        b.classList.toggle('new', news);
      });
    });
  }
  function set(next) {
    if (next !== kind) { kind = next; put('aihub_kind', next); dispatchEvent(new Event('aihub-kind')); }
    paint();
  }
  // Den åbne samtale bestemmer: chat.js kalder den, når en samtale åbnes eller skifter slags, og mobile.js ved hvert sideskift.
  // Skifter kun mellem Chat og Code. Har man valgt Alle, bliver det stående.
  const follow = (next) => { if (kind) set(next); };

  // Den samtale af slagsen, man sidst havde åben, ellers den nyeste
  function last(k) {
    const all = window.__chatState.chats.filter((c) => c.message_count && kindOf(c) === k);
    return (all.find((c) => c.id === get(`aihub_last_${k}`)) || all.sort((a, b) => b.updated_at - a.updated_at)[0])?.id;
  }
  function seen(c) { if (c?.message_count && get(`aihub_last_${kindOf(c)}`) !== c.id) put(`aihub_last_${kindOf(c)}`, c.id); }

  // Computeren. Telefonen har sin egen måde at gå frem og tilbage på i mobile.js.
  let going = 0;
  async function pick(next) {
    const was = kind;
    set(next);
    if (!next) return;
    if (!document.getElementById('view-chat').classList.contains('active')) document.querySelector('.nav-item[data-view="chat"]').click();
    if (surface() === next && !going) return;
    const S = window.__chatState, open = S.activeChat;
    if (!S.activeChatId || !(open?.messages?.length || S.activeRuns[S.activeChatId] || open?.queue?.length)) {
      document.querySelector(`#chat-surface [data-surface="${next}"]`)?.click(); // forsiden bliver stående med det, man har skrevet
      document.getElementById('chat-input').focus();
      return;
    }
    const id = surface() === next ? S.activeChatId : last(next);
    if (!id) { window.__closeChat(); return; }
    going += 1;
    try { await window.__openChat(id); } catch { set(was && surface()); window.__pages?.toast('Samtalen kunne ikke åbnes. Prøv igen.'); } finally { going -= 1; }
  }

  function bar({ all = true, cls = '', current = now, run = pick } = {}) {
    const box = document.createElement('div');
    box.className = `kind-bar ${cls}`;
    box.setAttribute('role', 'group');
    box.setAttribute('aria-label', 'Vis samtaler');
    const buttons = KINDS.filter(([id]) => all || id).map(([id, name, path]) => {
      const b = document.createElement('button');
      b.type = 'button';
      b.dataset.kind = id;
      b.innerHTML = `<span class="sh-ic"><svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round">${path}</svg></span><span>${name}</span>`;
      b.addEventListener('click', () => run(id));
      return [id, name, b];
    });
    box.append(...buttons.map((b) => b[2]));
    bars.push({ buttons, current });
    paint();
    return box;
  }
  window.__kind = { now, fits, set, follow, last, seen, surface, bar, paint };
})();
