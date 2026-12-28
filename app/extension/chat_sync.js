// Læser samtaler på claude.ai, chatgpt.com og gemini.google.com og sender dem til hubben via baggrund.js.
// Kører kun på disse tre tjenester og kun, når brugeren har givet lov til chat-synk eller selv trykker "Hent denne chat".
(() => {
  const host = location.hostname.toLowerCase();
  const source = host.endsWith('claude.ai')
    ? 'claude-web'
    : (host.endsWith('chatgpt.com') || host.endsWith('chat.openai.com'))
      ? 'chatgpt-web'
      : host.endsWith('gemini.google.com')
        ? 'gemini-web'
        : '';
  if (!source) return;

  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  let gptToken = '', gptTokenAt = 0, claudeOrg = '';

  function toUnix(v) {
    if (typeof v === 'number') return v > 1e12 ? Math.floor(v / 1000) : Math.floor(v);
    if (typeof v === 'string' && v.trim()) {
      const t = Date.parse(v);
      if (!Number.isNaN(t)) return Math.floor(t / 1000);
    }
    return Math.floor(Date.now() / 1000);
  }

  function currentExternalId() {
    if (source === 'claude-web') {
      const m = location.pathname.match(/\/chat\/([0-9a-fA-F-]{16,})/);
      return m ? m[1] : '';
    }
    if (source === 'chatgpt-web') {
      const m = location.pathname.match(/\/c\/([0-9a-fA-F-]{16,})/);
      return m ? m[1] : '';
    }
    if (source === 'gemini-web') {
      const m = location.pathname.match(/\/app\/([A-Za-z0-9_-]{6,})/);
      return m ? m[1] : '';
    }
    return '';
  }

  // Bevarer kodeblokke og afsnit, når beskeder læses direkte fra siden
  function richTextFromNode(root) {
    if (!root) return '';
    const clone = root.cloneNode(true);
    clone.querySelectorAll('button, nav, svg, style, script, [aria-hidden="true"]').forEach((n) => n.remove());
    clone.querySelectorAll('pre').forEach((pre) => {
      const codeEl = pre.querySelector('code');
      const cls = (codeEl?.className || pre.className || '');
      const langMatch = cls.match(/language-([a-zA-Z0-9_+-]+)/);
      const lang = langMatch ? langMatch[1] : '';
      const raw = (codeEl || pre).textContent || '';
      pre.replaceWith(document.createTextNode(`\n\`\`\`${lang}\n${raw.replace(/\n$/, '')}\n\`\`\`\n`));
    });
    return (clone.innerText || clone.textContent || '').replace(/\n{3,}/g, '\n\n').trim();
  }

  function extractDomConversation() {
    const external_id = currentExternalId();
    if (!external_id) return null;
    const messages = [];
    if (source === 'chatgpt-web') {
      document.querySelectorAll('[data-message-author-role]').forEach((el) => {
        const r = el.getAttribute('data-message-author-role');
        if (r !== 'user' && r !== 'assistant') return;
        const content = richTextFromNode(el);
        if (content) messages.push({ role: r, content });
      });
    } else if (source === 'claude-web') {
      document.querySelectorAll('[data-testid="user-message"], .font-claude-message, .font-claude-response').forEach((el) => {
        const isUser = el.getAttribute('data-testid') === 'user-message';
        const content = richTextFromNode(el);
        if (content) messages.push({ role: isUser ? 'user' : 'assistant', content });
      });
    } else if (source === 'gemini-web') {
      document.querySelectorAll('user-query, model-response, .query-text, .model-response-text').forEach((el) => {
        const tag = el.tagName.toLowerCase();
        if ((tag === 'div' || tag === 'span') && el.closest('user-query, model-response')) return;
        const isUser = tag === 'user-query' || el.classList.contains('query-text');
        const content = richTextFromNode(el);
        if (content) messages.push({ role: isUser ? 'user' : 'assistant', content });
      });
    }
    if (!messages.length) return null;
    const cleanTitle = (document.title || '')
      .replace(/\s*[-|–·]\s*(Claude|ChatGPT|Google Gemini|Gemini).*$/i, '')
      .trim() || messages[0].content.split('\n')[0].slice(0, 70);
    return {
      source,
      external_id,
      title: cleanTitle,
      url: location.href,
      updated_at: Math.floor(Date.now() / 1000),
      messages,
    };
  }

  async function getClaudeOrg() {
    if (claudeOrg) return claudeOrg;
    const r = await fetch('/api/organizations', { credentials: 'same-origin' });
    if (!r.ok) return '';
    const orgs = await r.json();
    const pick = Array.isArray(orgs) && (orgs.find((o) => o?.capabilities?.includes?.('chat')) || orgs[0]);
    claudeOrg = pick?.uuid || '';
    return claudeOrg;
  }

  async function getChatGptHeaders() {
    if (!gptToken || Date.now() - gptTokenAt > 5 * 60 * 1000) {
      const r = await fetch('/api/auth/session', { credentials: 'same-origin' });
      if (r.ok) {
        const d = await r.json().catch(() => ({}));
        if (d?.accessToken) {
          gptToken = d.accessToken;
          gptTokenAt = Date.now();
        }
      }
    }
    return gptToken ? { Authorization: `Bearer ${gptToken}` } : {};
  }

  async function fetchSingleNative(extId) {
    if (!extId) return null;
    try {
      if (source === 'claude-web') {
        const org = await getClaudeOrg();
        if (!org) return null;
        const r = await fetch(`/api/organizations/${org}/chat_conversations/${extId}?tree=True&rendering_mode=messages`, { credentials: 'same-origin' });
        if (!r.ok) return null;
        const raw = await r.json();
        return raw?.chat_messages?.length ? { source, external_id: extId, url: `https://claude.ai/chat/${extId}`, raw_conversation: raw } : null;
      }
      if (source === 'chatgpt-web') {
        const headers = await getChatGptHeaders();
        if (!headers.Authorization) return null;
        const r = await fetch(`/backend-api/conversation/${extId}`, { credentials: 'same-origin', headers });
        if (!r.ok) return null;
        const raw = await r.json();
        return raw?.mapping ? { source, external_id: extId, url: `https://chatgpt.com/c/${extId}`, raw_conversation: { ...raw, conversation_id: extId } } : null;
      }
    } catch {}
    return null;
  }

  async function fetchRecentChanged(known = {}, maxDetail = 6) {
    const out = [];
    try {
      if (source === 'claude-web') {
        const org = await getClaudeOrg();
        if (!org) return out;
        const r = await fetch(`/api/organizations/${org}/chat_conversations?limit=15`, { credentials: 'same-origin' });
        if (!r.ok) return out;
        const list = await r.json();
        if (!Array.isArray(list)) return out;
        for (const item of list.slice(0, 15)) {
          if (out.length >= maxDetail) break;
          const id = item?.uuid;
          if (!id) continue;
          const upd = toUnix(item.updated_at || item.created_at);
          if ((known[`claude-web:${id}`] || 0) >= upd) continue;
          const full = await fetchSingleNative(id);
          if (full) out.push(full);
          await sleep(320);
        }
      } else if (source === 'chatgpt-web') {
        const headers = await getChatGptHeaders();
        if (!headers.Authorization) return out;
        const r = await fetch('/backend-api/conversations?offset=0&limit=15&order=updated', { credentials: 'same-origin', headers });
        if (!r.ok) return out;
        const data = await r.json();
        const list = Array.isArray(data?.items) ? data.items : [];
        for (const item of list.slice(0, 15)) {
          if (out.length >= maxDetail) break;
          const id = item?.id;
          if (!id) continue;
          const upd = toUnix(item.update_time || item.create_time);
          if ((known[`chatgpt-web:${id}`] || 0) >= upd) continue;
          const full = await fetchSingleNative(id);
          if (full) out.push(full);
          await sleep(320);
        }
      }
    } catch {}
    return out;
  }

  async function collectNow({ mode = 'active', known = {} } = {}) {
    const chats = [];
    const extId = currentExternalId();
    if (extId) {
      const nativeConv = await fetchSingleNative(extId);
      const domConv = nativeConv ? null : extractDomConversation();
      if (nativeConv || domConv) chats.push(nativeConv || domConv);
    }
    if (mode === 'recent') {
      const recent = await fetchRecentChanged(known, 6);
      for (const c of recent) {
        if (!chats.some((x) => x.external_id === c.external_id)) chats.push(c);
      }
    }
    return { source, chats };
  }

  globalThis.__aihubChatSync = collectNow;

  if (window.__aihubChatObserverStarted) return;
  window.__aihubChatObserverStarted = true;

  let lastSig = '', timer = 0;
  async function pushActiveIfChanged() {
    const dom = extractDomConversation();
    if (!dom) return;
    const lastMsg = dom.messages[dom.messages.length - 1];
    const sig = `${dom.external_id}:${dom.messages.length}:${lastMsg.content.length}:${lastMsg.content.slice(-100)}`;
    if (sig === lastSig) return;
    lastSig = sig;
    const nativeConv = await fetchSingleNative(dom.external_id);
    try {
      chrome.runtime.sendMessage({ type: 'aihub_sync_chats', chats: [nativeConv || dom], auto: true });
    } catch {}
  }

  const obs = new MutationObserver(() => {
    clearTimeout(timer);
    timer = setTimeout(() => { pushActiveIfChanged().catch(() => {}); }, 2800);
  });
  if (document.body) obs.observe(document.body, { childList: true, subtree: true });
  setTimeout(() => { pushActiveIfChanged().catch(() => {}); }, 3200);
})();
