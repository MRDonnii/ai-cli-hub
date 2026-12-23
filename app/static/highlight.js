// Farver i kode. Der arbejdes på én linje ad gangen, og st husker, hvad der fortsætter på den næste (kommentar, lang tekst, et <script>).
// Så kan en lang blok tages i bidder, og en blok, der er ved at blive skrevet, får kun sit sidste stykke tegnet om.
(() => {
  const LONGEST = 1000; // en linje, der er længere, er næsten altid pakket kode og får ingen farver
  const esc = (s) => s.replace(/[&<>]/g, (c) => (c === '<' ? '&lt;' : c === '>' ? '&gt;' : '&amp;'));
  const set = (s) => new Set(s.split(' '));
  const WORD = '[A-Za-z_$\\u00c0-\\uffff][\\w$\\u00c0-\\uffff]*';
  const NUM = '\\.?\\d[\\w.]*';
  const DQ = '"(?:[^"\\\\]|\\\\.)*"?', SQ = "'(?:[^'\\\\]|\\\\.)*'?";
  const CHAR = "'(?:\\\\[^']{1,10}|[^'\\\\])'";

  // Finder næste stykke i linjen, og giver det imellem videre uden farve.
  function walk(re, line, at, put, found) {
    re.lastIndex = at;
    for (let m; (m = re.exec(line));) {
      if (m.index > at) put('', line.slice(at, m.index));
      at = m.index + m[0].length;
      const to = found(m, at);
      if (to < 0) return;
      if (to) at = to;
      re.lastIndex = at;
    }
    if (at < line.length) put('', line.slice(at));
  }
  // Det, der kan gå over flere linjer. Giver stedet efter slutningen, eller -1 når linjen er brugt op.
  function inside(line, from, look, st, put) {
    let end = line.indexOf(st.end, look);
    while (end > 0 && st.cls === 's' && line[end - 1] === '\\') {
      let n = 1;
      while (line[end - 1 - n] === '\\') n += 1;
      if (n % 2 === 0) break;
      end = line.indexOf(st.end, end + 1);
    }
    const to = end < 0 ? line.length : end + st.end.length;
    if (to > from) (st.vars ? withVars : put)(st.cls, line.slice(from, to), put);
    if (end < 0) return -1;
    st.end = '';
    return to;
  }
  const VARS = /\$\{[^}]*\}|\$\w+/g;
  const withVars = (cls, text, put) => walk(VARS, text, 0, (_, t) => put(cls, t), (m) => { put('p', m[0]); });

  // De fleste sprog: kommentarer, tekster, tal og ord.
  function common({ line = '', multi = {}, str = `${DQ}|${SQ}`, extra = '', kw, soft, lit = 'true false null', ty, any, key, types = true, vars, special }) {
    const open = Object.keys(multi).map((k) => k.replace(/[*{('"`]/g, '\\$&')).join('|');
    const re = new RegExp([line, open && `(?:\\b[rbfuRBFU]{1,2})?(?:${open})`, str, NUM, WORD, extra].map((p) => `(${p || '(?!)'})`).join('|'), 'g');
    const [KW, SOFT, LIT, TY] = [kw, soft, lit, ty].map((s) => set(s || ''));
    return (text, st, put) => {
      let at = 0, named = false;
      if (st.end) { at = inside(text, 0, 0, st, put); if (at < 0) return; }
      walk(re, text, at, put, (m, to) => {
        if (m[1]) put('c', m[1]);
        else if (m[2]) {
          const [cls, end] = multi[m[2].replace(/^[a-z]+/i, '')];
          Object.assign(st, { cls, end, vars: vars && m[2] !== "'" });
          return inside(text, m.index, to, st, put);
        } else if (m[3]) {
          if (key && /^\s*:/.test(text.slice(to, to + 20))) put('p', m[3]);
          else if (vars && m[3][0] === '"') withVars('s', m[3], put); else put('s', m[3]);
        } else if (m[4]) put('n', m[4]);
        else if (m[5]) {
          const w = any ? m[5].toLowerCase() : m[5], after = text[to], dot = text[m.index - 1] === '.' && text[m.index - 2] !== '.';
          let cls = '';
          if (dot) cls = after === '(' ? 'f' : '';
          else if (named) cls = /^[A-Z]/.test(w) ? 't' : 'f';
          else if (KW.has(w) || (SOFT.has(w) && /^\s+[\w{*"'$[]/.test(text.slice(to, to + 20)))) cls = 'k';
          else if (LIT.has(w)) cls = 'n';
          else if (TY.has(w)) cls = 't';
          else if (after === '(' || (after === '!' && text[to + 1] === '(')) cls = 'f';
          else if (key && after === ':') cls = 'p';
          else if (types && /^[A-Z]\w*[a-z]/.test(w)) cls = 't';
          put(cls, m[5]);
          named = cls === 'k' && /^(def|fn|func|function|fun|class|struct|trait|interface|enum)$/.test(w) && /^\s+\w/.test(text.slice(to, to + 20));
        } else return special ? special(m[6], text, m.index, put, st) : put('p', m[6]);
      });
    };
  }

  const C_MULTI = { '/*': ['c', '*/'] };
  const C_TYPES = 'int long short char float double bool boolean byte void string unsigned signed size_t';
  const REGEX = /\/(?![/*])(?:[^\\/[]|\\.|\[(?:[^\]\\]|\\.)*\])+\/[a-z]*/y;
  const js = common({
    line: '\\/\\/.*', multi: { ...C_MULTI, '`': ['s', '`'] }, vars: true, key: true, extra: '\\/|@\\w+',
    kw: 'async await break case catch class const continue debugger default delete do else enum export extends finally for function if implements import in instanceof interface let new package private protected public readonly return static super switch this throw try typeof var void while with yield',
    soft: 'as from of get set type namespace declare abstract keyof satisfies', lit: 'true false null undefined NaN Infinity', ty: 'string number boolean any unknown never object',
    special(text, line, at, put) {
      if (text !== '/') { put('p', text); return 0; }
      // En skråstreg er kun starten på et søgemønster, når der ikke står en værdi foran den.
      const before = line.slice(Math.max(0, at - 40), at).trimEnd();
      if (!before || /[(,=:[!&|?{};+*%~^-]$|=>$|\b(?:return|typeof|case|of|in)$/.test(before)) {
        REGEX.lastIndex = at;
        const m = REGEX.exec(line);
        if (m) { put('s', m[0]); return at + m[0].length; }
      }
      put('', text);
      return 0;
    },
  });
  const json = common({ line: '\\/\\/.*', multi: C_MULTI, str: DQ, key: true, kw: '', types: false });
  const py = common({
    line: '#.*', multi: { '"""': ['s', '"""'], "'''": ['s', "'''"] }, str: `(?:\\b[rbfuRBFU]{1,2})?(?:${DQ}|${SQ})`, extra: '@[\\w.]+',
    kw: 'and as assert async await break class continue def del elif else except finally for from global if import in is lambda nonlocal not or pass raise return try while with yield', soft: 'match case type',
    lit: 'True False None', ty: 'int str float bool list dict tuple set bytes object self cls',
  });
  const go = common({ line: '\\/\\/.*', multi: { ...C_MULTI, '`': ['s', '`'] }, str: `${DQ}|${CHAR}`, lit: 'true false nil iota',
    kw: 'break case chan const continue default defer else fallthrough for func go goto if import interface map package range return select struct switch type var',
    ty: 'string int int8 int16 int32 int64 uint uint8 uint16 uint32 uint64 float32 float64 bool byte rune error any' });
  const rust = common({ line: '\\/\\/.*', multi: C_MULTI, str: `${DQ}|${CHAR}`, extra: "#!?\\[[^\\]]*\\]|'\\w+", lit: 'true false None Some Ok Err',
    kw: 'as async await break const continue crate dyn else enum extern fn for if impl in let loop match mod move mut pub ref return self static struct super trait type unsafe use where while',
    ty: 'Self str bool char i8 i16 i32 i64 i128 isize u8 u16 u32 u64 u128 usize f32 f64' });
  const c = common({ line: '\\/\\/.*|^\\s*#\\s*(?:include|define|if|ifdef|ifndef|else|elif|endif|pragma|undef|error)\\b.*', multi: C_MULTI, str: `${DQ}|${CHAR}`, lit: 'true false NULL nullptr',
    kw: 'auto break case catch class const constexpr continue default delete do else enum explicit extern final for friend goto if inline namespace new noexcept operator override private protected public register return sizeof static struct switch template this throw try typedef typename union using virtual volatile while',
    ty: `${C_TYPES} uint8_t uint16_t uint32_t uint64_t int8_t int16_t int32_t int64_t` });
  const java = common({ line: '\\/\\/.*', multi: { ...C_MULTI, '"""': ['s', '"""'] }, extra: '@\\w+', lit: 'true false null nil',
    soft: 'data extension init internal object open out where',
    kw: 'abstract as async await break case catch class const continue default defer do else enum extends final finally for foreach fun func guard if implements import in instanceof interface is let namespace new override package private protected protocol public readonly record return sealed static struct super switch this throw throws try typealias using val var virtual void when while yield',
    ty: `${C_TYPES} String Int decimal` });
  const php = common({ line: '\\/\\/.*|#(?!\\[).*', multi: C_MULTI, extra: '<\\?(?:php|=)?|\\?>', any: true, lit: 'true false null', vars: true, types: false,
    kw: 'abstract and array as break case catch class clone const continue declare default do echo else elseif extends final finally fn for foreach function global if implements include include_once instanceof interface isset match namespace new or private protected public readonly require require_once return static switch throw trait try unset use var while yield', ty: C_TYPES });
  const sql = common({ line: '--.*', multi: C_MULTI, any: true, types: false,
    kw: 'add all alter and as asc begin between by cascade case check column commit constraint create cross database default delete desc distinct drop else end exists foreign from full group having if in index inner insert into is join key left like limit not offset on or order outer over partition primary references returning right rollback select set table then transaction trigger union unique update using values view when where with',
    ty: 'int integer bigint smallint serial text varchar char boolean date time timestamp timestamptz datetime interval numeric decimal real double float blob json jsonb uuid' });

  // Terminal: det første ord er kommandoen.
  const SH = new RegExp(`((?:^|[ \\t])#.*)|(")|('(?:[^']*)(?:'|$))|(\\$\\{[^}]*\\}?|\\$\\w+|\\$[@#?*!$-])|(<<-?\\s*["']?(\\w+)["']?)|((?:^|[ \\t])--?[A-Za-z][\\w-]*)|([|&;]+|\\$?\\(|\\[|\`|\\\\.)|([\\w./~:@%+\\u00c0-\\uffff-]+=?)`, 'g');
  const SH_KW = set('if then else elif fi for in do done case esac while until function select time local export return declare readonly set unset source sudo exec');
  const SH_FIRST = set('if then else elif do while until time sudo exec');
  function sh(text, st, put) {
    let at = 0, first = !st.more, given = false; // given: værdien efter NAVN=
    if (st.doc) { put('s', text); if (text.trim() === st.doc) st.doc = ''; return; }
    if (st.end) { at = inside(text, 0, 0, st, put); if (at < 0) return; first = false; }
    st.more = /\\$/.test(text);
    walk(SH, text, at, put, (m, to) => {
      if (m[1]) put('c', m[1]);
      else if (m[2]) { Object.assign(st, { cls: 's', end: '"', vars: true }); first = false; return inside(text, m.index, to, st, put); }
      else if (m[3]) { first = false; if (/^'[^']*$/.test(m[3])) { Object.assign(st, { cls: 's', end: "'", vars: false }); } put('s', m[3]); }
      else if (m[4]) { put('p', m[4]); first = false; }
      else if (m[5]) { put('s', m[5]); st.doc = m[6]; }
      else if (m[7]) put('p', m[7]);
      else if (m[8]) { put('', m[8]); first = !/[\\[]/.test(m[8]); }
      else if (SH_KW.has(m[9])) { put('k', m[9]); first = SH_FIRST.has(m[9]); }
      else if (first && m[9].endsWith('=')) { put('p', m[9]); given = true; return 0; }
      else if (given) put('', m[9]);
      else { put(first ? 'f' : /^\d+$/.test(m[9]) ? 'n' : '', m[9]); first = false; }
      given = false;
      return 0;
    });
  }
  // En udskrift fra en terminal: kun linjer med $ foran er kommandoer.
  function term(text, st, put) {
    const m = st.end || st.doc || st.more ? null : /^\s*(?:[\w@:~\/.-]*[$❯])\s/.exec(text);
    if (m) put('c', m[0]);
    if (m || st.end || st.doc || st.more) sh(m ? text.slice(m[0].length) : text, st, put); else put('', text);
  }

  const CSS = new RegExp(`(\\/\\*)|(${DQ}|${SQ})|(@[\\w-]+|![a-z]+)|(#[0-9a-fA-F]{3,8}\\b(?![^;{]*\\{)|[-+]?\\.?\\d[\\w.%]*)|(--[\\w-]+|\\$[\\w-]+)|([.#&][A-Za-z_][\\w-]*|::?[a-z][\\w-]*(?=[^;]*\\{))|(-?[A-Za-z_][\\w-]*)|(\\/\\/.*)`, 'g');
  const css = (slash) => (text, st, put) => {
    let at = 0;
    if (st.end) { at = inside(text, 0, 0, st, put); if (at < 0) return; }
    walk(CSS, text, at, put, (m, to) => {
      if (m[1]) { Object.assign(st, { cls: 'c', end: '*/', vars: false }); return inside(text, m.index, to, st, put); }
      if (m[8]) { if (slash) put('c', m[8]); else { put('', '//'); return m.index + 2; } return 0; }
      const cls = m[2] ? 's' : m[3] ? 'k' : m[4] ? 'n' : m[5] ? 'p' : m[6] ? 't' : '';
      if (cls) put(cls, m[0]);
      else {
        const rest = text.slice(to, to + 200);
        put(rest[0] === '(' ? 'f' : /^\s*:/.test(rest) && !/^[^;{]*\{/.test(rest) ? 'p' : /^[^;:]*(?:\{|,\s*$)/.test(rest) ? 't' : '', m[0]);
      }
      return 0;
    });
  };

  // HTML med CSS og JavaScript indeni.
  const TEXT = /(<!--)|(<!\w[^>]*>?|<\?[^>]*>?)|(<\/?[A-Za-z][\w:.-]*)|(&#?\w+;)/g;
  const TAG = /(\/?>)|("|')|([^\s=>"'/]+)/g;
  const plainCss = css(false);
  function html(text, st, put) {
    let at = 0;
    if (st.sub) {
      const end = text.search(new RegExp(`</${st.sub}`, 'i'));
      const part = end < 0 ? text : text.slice(0, end);
      st.in = { ...st.in }; // st kopieres mellem stykkerne, så den gamle må ikke ændres
      if (part) (st.sub === 'script' ? js : plainCss)(part, st.in, put);
      if (end < 0) return;
      st.sub = ''; at = end;
    }
    for (;;) {
      if (st.end) { at = inside(text, at, at, st, put); if (at < 0) return; }
      let again = false;
      const stop = (to) => { again = true; at = to; return -1; };
      if (st.tag) walk(TAG, text, at, put, (m, to) => {
        if (m[1]) {
          put('t', m[1]);
          const sub = /^<(script|style)$/i.exec(st.tag);
          st.tag = '';
          if (sub && m[1] === '>') { st.sub = sub[1].toLowerCase(); st.in = {}; }
          return stop(to);
        }
        if (m[2]) { Object.assign(st, { cls: 's', end: m[2], vars: false }); return inside(text, m.index, to, st, put); }
        put('p', m[3]);
        return 0;
      }); else walk(TEXT, text, at, put, (m, to) => {
        if (m[1]) { Object.assign(st, { cls: 'c', end: '-->', vars: false }); return inside(text, m.index, to, st, put); }
        if (m[3]) { put('t', m[3]); st.tag = m[3]; return stop(to); }
        put(m[2] ? 'c' : 'n', m[0]);
        return 0;
      });
      if (!again || at >= text.length) return;
      if (st.sub) { html(text.slice(at), st, put); return; }
    }
  }

  const VALUE = new RegExp(`((?:^|\\s)#.*)|(${DQ}|${SQ})|(\\b(?:true|false|null|yes|no|on|off)\\b(?=\\s*(?:$|[,#\\]}]))|(?:^|[\\s\\[,=(-])[-+]?\\d[\\w.:%-]*(?=\\s*(?:$|[,#\\]})])))|((?:^|\\s)[&*!][\\w!-]+)|(\\$\\{[^}]*\\}?|\\{\\{.*?(?:\\}\\}|$))`, 'gi');
  const value = (text, put) => walk(VALUE, text, 0, put, (m) => {
    const lead = m[3] ? /^[\s[,=(]*/.exec(m[0])[0] : '';
    put('', lead);
    put(m[1] ? 'c' : m[2] ? 's' : m[3] ? 'n' : m[4] ? 'k' : 'p', m[0].slice(lead.length));
  });
  function yaml(text, st, put) {
    const deep = text.search(/\S/);
    if (st.block != null) {
      if (deep < 0 || deep > st.block) { put('s', text); return; }
      st.block = null;
    }
    if (/^(?:---|\.\.\.)/.test(text)) { put('c', text); return; }
    const m = /^(\s*(?:- +)*)("[^"]*"|'[^']*'|[^\s#:"'{[-][^:#]*|-[^\s:#][^:#]*)(:)(?=\s|$)/.exec(text);
    if (m) { put('', m[1]); put('p', m[2]); put('', m[3]); }
    const rest = m ? text.slice(m[0].length) : text;
    if (/(?:^|\s)[|>][+-]?\d?\s*$/.test(rest)) { st.block = deep; put('k', rest); return; }
    value(rest, put);
  }
  function ini(text, _, put) {
    if (/^\s*[#;]/.test(text)) { put('c', text); return; }
    if (/^\s*\[.*\]\s*$/.test(text)) { put('t', text); return; }
    const m = /^(\s*(?:export\s+)?[\w."'-]+)(\s*[=:])/.exec(text);
    if (m) { put('p', m[1]); put('', m[2]); }
    value(m ? text.slice(m[0].length) : text, put);
  }
  function docker(text, st, put) {
    const m = st.more || st.end || st.doc ? null : /^(\s*)(FROM|RUN|CMD|LABEL|EXPOSE|ENV|ADD|COPY|ENTRYPOINT|VOLUME|USER|WORKDIR|ARG|ONBUILD|STOPSIGNAL|HEALTHCHECK|SHELL|MAINTAINER)\b/i.exec(text);
    if (!m) { sh(text, st, put); return; }
    put('', m[1]); put('k', m[2]);
    const rest = text.slice(m[0].length);
    if (/^(RUN|CMD|ENTRYPOINT|HEALTHCHECK)$/i.test(m[2])) { sh(rest, st, put); return; }
    const as = /^(.*\s)(as)(\s.*)$/i.exec(rest);
    if (as) { value(as[1], put); put('k', as[2]); put('t', as[3]); } else value(rest, put);
    st.more = /\\$/.test(text);
  }
  function diff(text, _, put) {
    put(/^(?:diff |index |---( |$)|\+\+\+( |$)|new file|deleted file|similarity|rename )/.test(text) ? 'c' : text[0] === '@' ? 'f' : text[0] === '+' ? 'add' : text[0] === '-' ? 'del' : '', text);
  }
  function md(text, st, put) {
    if (/^\s*```/.test(text)) { st.fence = !st.fence; put('c', text); return; }
    put(st.fence ? 's' : /^#{1,6} /.test(text) ? 'k' : /^\s*>/.test(text) ? 'c' : '', text);
  }

  // id: [navn, filendelse, farver, andre navne]
  const LANG = {
    js: ['JavaScript', 'js', js, 'javascript mjs cjs node'], jsx: ['JSX', 'jsx', js], ts: ['TypeScript', 'ts', js, 'typescript mts cts'], tsx: ['TSX', 'tsx', js],
    json: ['JSON', 'json', json, 'jsonc json5 jsonl webmanifest'], py: ['Python', 'py', py, 'python python3 pyi'], sh: ['Bash', 'sh', sh, 'bash shell zsh fish'],
    term: ['Terminal', 'txt', term, 'console terminal shellsession shell-session'], html: ['HTML', 'html', html, 'htm vue svelte'], xml: ['XML', 'xml', html, 'plist xsl rss'], svg: ['SVG', 'svg', html],
    css: ['CSS', 'css', plainCss], scss: ['SCSS', 'scss', css(true), 'sass less'], yaml: ['YAML', 'yaml', yaml, 'yml'], sql: ['SQL', 'sql', sql, 'mysql postgresql postgres sqlite psql'],
    go: ['Go', 'go', go, 'golang'], rs: ['Rust', 'rs', rust, 'rust'], c: ['C', 'c', c, 'h'], cpp: ['C++', 'cpp', c, 'c++ cc cxx hpp arduino ino'], java: ['Java', 'java', java], cs: ['C#', 'cs', java, 'csharp c#'],
    kt: ['Kotlin', 'kt', java, 'kotlin kts'], swift: ['Swift', 'swift', java], dart: ['Dart', 'dart', java], php: ['PHP', 'php', php], diff: ['Ændringer', 'diff', diff, 'patch'],
    docker: ['Dockerfile', '', docker, 'dockerfile containerfile'], ini: ['INI', 'ini', ini, 'cfg properties service desktop'], toml: ['TOML', 'toml', ini], env: ['Miljøvariabler', 'env', ini, 'dotenv'], conf: ['Konfiguration', 'conf', ini, 'config'],
    md: ['Markdown', 'md', md, 'markdown mdx'], txt: ['Tekst', 'txt', null, 'text plain plaintext'],
    ps1: ['PowerShell', 'ps1', null, 'powershell pwsh'], rb: ['Ruby', 'rb', null, 'ruby'], lua: ['Lua', 'lua', null], csv: ['CSV', 'csv', null], bat: ['Kommandofil', 'bat', null, 'cmd batch'],
  };
  const IDS = new Map(Object.entries(LANG).flatMap(([id, l]) => [id, ...(l[3] || '').split(' ')].filter(Boolean).map((n) => [n, id])));
  const find = (name) => IDS.get(String(name || '').toLowerCase()) || '';
  const ofFile = (path) => { const n = path.split('/').pop().toLowerCase(); return find(/^(dockerfile|containerfile)/.test(n) ? 'docker' : n.replace(/^.*\./, '')); };

  // Én linje som stykker: [farve, tekst]. st ændres undervejs.
  function line(text, id, st) {
    const out = [], paint = LANG[id]?.[2];
    if (!paint || text.length > LONGEST) return text ? [['', text]] : out;
    paint(text, st, (cls, t) => {
      if (!t) return;
      const last = out[out.length - 1];
      if (last?.[0] === cls) last[1] += t; else out.push([cls, t]);
    });
    return out;
  }
  const html1 = ([cls, t]) => (cls ? `<span class="hl-${cls}">${esc(t)}</span>` : esc(t));
  // Hele linjer som HTML. Teksten er altid den samme som før, kun med vores egne span omkring.
  const lines = (text, id, st = {}) => text.split('\n').map((l) => line(l, id, st).map(html1).join('')).join('\n');

  window.__highlight = { line, lines, find, ofFile, esc, info: (id) => LANG[id] };
})();
