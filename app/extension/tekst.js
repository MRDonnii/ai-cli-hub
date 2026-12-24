// Svarenes tekst med overskrifter, lister, kode og links. Bygges af elementer og aldrig som HTML, så et svar ikke kan køre som kode.
export function el(tag, cls, ...kids) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  e.append(...kids.flat().filter((k) => k != null && k !== false));
  return e;
}
const INLINE = /(`+)([\s\S]+?)\1|!?\[([^\]]*)\]\((<[^>]+>|[^\s)]+)[^)]*\)|\*\*([\s\S]+?)\*\*|(?<![\w*])\*(?!\s)([^*\n]+?)\*(?!\w)|(?<!\w)_(?!\s)([^_\n]+?)_(?!\w)|~~(.+?)~~|(https?:\/\/[^\s<>()]+[^\s<>().,;:!?'"])/g;
function link(url, words) {
  if (!/^https?:\/\//i.test(url)) return el('span', 'path', words || url);
  const a = el('a', '', words || url.replace(/^https?:\/\/(www\.)?/, ''));
  Object.assign(a, { href: url, target: '_blank', rel: 'noreferrer noopener' });
  return a;
}
function inline(text) {
  const out = [];
  let at = 0;
  for (const m of text.matchAll(INLINE)) {
    if (m.index > at) out.push(text.slice(at, m.index));
    at = m.index + m[0].length;
    if (m[1]) out.push(el('code', '', m[2]));
    else if (m[4]) out.push(link(m[4].replace(/^<|>$/g, ''), m[3]));
    else if (m[5]) out.push(el('strong', '', inline(m[5])));
    else if (m[6] || m[7]) out.push(el('em', '', inline(m[6] || m[7])));
    else if (m[8]) out.push(el('s', '', m[8]));
    else out.push(link(m[9]));
  }
  if (at < text.length) out.push(text.slice(at));
  return out;
}
const cells = (row) => row.trim().replace(/^\||\|$/g, '').split(/(?<!\\)\|/).map((c) => c.trim());

export function markdown(source) {
  const rows = String(source || '').replace(/\r/g, '').split('\n'), out = document.createDocumentFragment();
  let words = [];
  const flush = () => { if (words.length) out.append(el('p', '', words.flatMap((w, i) => [...(i ? [el('br')] : []), ...inline(w)]))); words = []; };
  for (let i = 0; i < rows.length; i++) {
    const row = rows[i], fence = row.match(/^\s*(`{3,}|~{3,})\s*([\w+-]*)/);
    if (fence) {
      flush();
      const code = [];
      while (++i < rows.length && !rows[i].trim().startsWith(fence[1])) code.push(rows[i]);
      const box = el('div', 'code'), text = code.join('\n'), copy = el('button', 'copy', 'Kopiér');
      copy.type = 'button';
      copy.onclick = () => navigator.clipboard.writeText(text).then(() => { copy.textContent = 'Kopieret'; setTimeout(() => { copy.textContent = 'Kopiér'; }, 1500); });
      box.append(copy, el('pre', '', el('code', '', text)));
      out.append(box);
      continue;
    }
    const head = row.match(/^(#{1,6})\s+(.+)/), item = /^(\s*)([-*+]|\d+[.)])\s+(.*)/;
    if (head) { flush(); out.append(el(head[1].length < 3 ? 'h3' : 'h4', '', inline(head[2]))); continue; }
    if (/^\s*([-*_])(\s*\1){2,}\s*$/.test(row)) { flush(); out.append(el('hr')); continue; }
    if (item.test(row)) {
      flush();
      const stack = [];
      for (; i < rows.length; i++) {
        const m = rows[i].match(item);
        if (!m) {
          if (/^\s+\S/.test(rows[i]) && stack.length) { stack.at(-1).list.lastChild.append(' ', ...inline(rows[i].trim())); continue; }
          if (!rows[i].trim() && item.test(rows[i + 1] || '')) continue;
          break;
        }
        const deep = m[1].replace(/\t/g, '  ').length;
        while (stack.length > 1 && deep < stack.at(-1).deep) stack.pop();
        if (!stack.length || deep > stack.at(-1).deep + 1) {
          const list = el(/\d/.test(m[2]) ? 'ol' : 'ul');
          if (/\d/.test(m[2])) list.start = parseInt(m[2], 10);
          (stack.at(-1)?.list.lastChild || out).append(list);
          stack.push({ deep, list });
        }
        const task = m[3].match(/^\[([ xX])\]\s+(.*)/);
        stack.at(-1).list.append(el('li', '', task ? [task[1] === ' ' ? '☐ ' : '☑ ', ...inline(task[2])] : inline(m[3])));
      }
      i--;
      continue;
    }
    if (/^\s*>/.test(row)) {
      flush();
      const quote = [];
      for (; i < rows.length && /^\s*>/.test(rows[i]); i++) quote.push(rows[i].replace(/^\s*>\s?/, ''));
      i--;
      out.append(el('blockquote', '', markdown(quote.join('\n'))));
      continue;
    }
    if (row.includes('|') && /^\s*\|?\s*:?-{2,}/.test(rows[i + 1] || '')) {
      flush();
      const body = [];
      const top = el('tr', '', cells(row).map((c) => el('th', '', inline(c))));
      for (i += 2; i < rows.length && rows[i].includes('|'); i++) body.push(el('tr', '', cells(rows[i]).map((c) => el('td', '', inline(c)))));
      i--;
      out.append(el('div', 'table', el('table', '', el('thead', '', top), el('tbody', '', body))));
      continue;
    }
    if (row.trim()) words.push(row.trim()); else flush();
  }
  flush();
  return out;
}
