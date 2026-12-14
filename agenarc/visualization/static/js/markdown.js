/* Lightweight offline-ready Markdown renderer for AgenArc Studio (XSS-safe) */

function extractMarkdownText(val, depth = 0) {
  if (depth > 4 || val === null || val === undefined) return null;
  if (typeof val === 'string') return val;
  if (typeof val === 'object' && !Array.isArray(val)) {
    const keys = ['content', 'message', 'response', 'result', 'text', 'output', 'data'];
    for (const k of keys) {
      if (val[k] !== undefined && val[k] !== null) {
        const found = extractMarkdownText(val[k], depth + 1);
        if (found !== null) return found;
      }
    }
    const entries = Object.values(val);
    if (entries.length === 1) {
      return extractMarkdownText(entries[0], depth + 1);
    }
  }
  return null;
}

function _mdInline(raw) {
  const codes = [];
  let s = String(raw).replace(/`([^`]+)`/g, (_, code) => {
    codes.push(`<code class="md-inline-code">${esc(code)}</code>`);
    return `\x00MD_CODE_${codes.length - 1}\x00`;
  });

  s = esc(s);

  // Links: [label](https://...)
  s = s.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, (_, label, url) =>
    `<a class="md-link" href="${escAttr(url)}" target="_blank" rel="noopener noreferrer">${label}</a>`);

  // Bold, Italic, Strikethrough
  s = s.replace(/\*\*([^*]+)\*\*|__([^_]+)__/g, (_, a, b) => `<strong>${a || b}</strong>`);
  s = s.replace(/(^|[^*])\*([^*]+)\*(?!\*)/g, '$1<em>$2</em>');
  s = s.replace(/~~([^~]+)~~/g, '<del>$1</del>');

  for (let i = 0; i < codes.length; i++) {
    s = s.replace(`\x00MD_CODE_${i}\x00`, codes[i]);
  }
  return s;
}


function _mdHighlightCode(code, lang) {
  const s = String(code);
  const l = String(lang || '').trim().toLowerCase();

  // Plain-text / unlabeled / tree / log blocks: never highlight keywords, numbers, strings, or comments
  const PLAIN_LANGS = new Set(['', 'text', 'txt', 'plaintext', 'plain', 'tree', 'ascii', 'log', 'output', 'raw', 'md', 'markdown', 'csv', 'diff']);
  if (PLAIN_LANGS.has(l)) {
    return esc(s).replace(/[├└│─┬┴┼┌┐┘]+/g, (sym) => `<span class="md-tok-sym">${sym}</span>`);
  }

  const KW_BY_GROUP = {
    py: new Set(['def','class','return','import','from','as','if','elif','else','for','while','in','not','and','or','is','try','except','finally','with','yield','async','await','pass','break','continue','lambda','raise','True','False','None','self','assert','del','global','nonlocal','match','case']),
    js: new Set(['const','let','var','function','return','import','export','from','default','as','class','extends','new','typeof','instanceof','if','else','for','while','do','in','of','switch','case','break','continue','try','catch','finally','throw','async','await','yield','true','false','null','undefined','this','super','interface','type','enum','implements','public','private','protected','readonly']),
    sh: new Set(['if','then','else','elif','fi','for','in','do','done','while','until','case','esac','function','export','local','return','exit','echo','cd','set','unset','true','false']),
    json: new Set(['true','false','null']),
    yaml: new Set(['true','false','null','yes','no','on','off']),
    sql: new Set(['SELECT','FROM','WHERE','JOIN','LEFT','RIGHT','INNER','OUTER','ON','GROUP','BY','ORDER','HAVING','LIMIT','INSERT','INTO','VALUES','UPDATE','SET','DELETE','CREATE','TABLE','DROP','ALTER','AS','AND','OR','NOT','NULL','IN','IS','DISTINCT','select','from','where','join','on','group','by','order','limit','insert','into','values','update','set','delete','create','table','as','and','or','not','null']),
    clike: new Set(['if','else','for','while','do','switch','case','break','continue','return','class','struct','enum','union','namespace','using','public','private','protected','static','const','constexpr','void','int','float','double','char','bool','auto','new','delete','try','catch','throw','true','false','nullptr','fn','let','mut','pub','impl','trait','match','use','mod','func','package','defer','go','chan','range','type','interface','var','nil']),
  };

  let group = 'clike';
  let cmtMode = 'c';
  if (l === 'py' || l === 'python') { group = 'py'; cmtMode = 'hash'; }
  else if (['js','javascript','jsx','ts','typescript','tsx','mjs','cjs'].includes(l)) { group = 'js'; cmtMode = 'c'; }
  else if (['sh','bash','zsh','shell','console'].includes(l)) { group = 'sh'; cmtMode = 'hash'; }
  else if (l === 'json') { group = 'json'; cmtMode = 'none'; }
  else if (l === 'jsonc') { group = 'json'; cmtMode = 'c'; }
  else if (['yaml','yml','toml','ini','env','dockerfile','makefile'].includes(l)) { group = 'yaml'; cmtMode = 'hash'; }
  else if (l === 'sql') { group = 'sql'; cmtMode = 'sql'; }

  const KW = KW_BY_GROUP[group] || KW_BY_GROUP.clike;
  const re = cmtMode === 'hash'
    ? /(#[^\n]*|"(?:\\.|[^"\\])*"(?=(\s*:))|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|\b\d+(?:\.\d+)?\b|\b[A-Za-z_][A-Za-z0-9_]*\b)/g
    : (cmtMode === 'sql'
      ? /(--[^\n]*|\/\*[\s\S]*?\*\/|"(?:\\.|[^"\\])*"(?=(\s*:))|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|\b\d+(?:\.\d+)?\b|\b[A-Za-z_][A-Za-z0-9_]*\b)/g
      : (cmtMode === 'c'
        ? /(\/\*[\s\S]*?\*\/|\/\/[^\n]*|"(?:\\.|[^"\\])*"(?=(\s*:))|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|\b\d+(?:\.\d+)?\b|\b[A-Za-z_][A-Za-z0-9_]*\b)/g
        : /("(?:\\.|[^"\\])*"(?=(\s*:))|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|\b\d+(?:\.\d+)?\b|\b[A-Za-z_][A-Za-z0-9_]*\b)/g));

  let out = '';
  let last = 0;
  let m;
  while ((m = re.exec(s)) !== null) {
    if (m.index > last) out += esc(s.slice(last, m.index));
    const tok = m[0];
    const isCmt = (cmtMode === 'hash' && tok.startsWith('#'))
      || (cmtMode === 'c' && (tok.startsWith('//') || tok.startsWith('/*')))
      || (cmtMode === 'sql' && (tok.startsWith('--') || tok.startsWith('/*')));
    if (isCmt) {
      out += `<span class="md-tok-cmt">${esc(tok)}</span>`;
    } else if (tok.startsWith('"') && m[2]) {
      out += `<span class="md-tok-key">${esc(tok)}</span>`;
    } else if (tok.startsWith('"') || tok.startsWith("'")) {
      out += `<span class="md-tok-str">${esc(tok)}</span>`;
    } else if (/^\d/.test(tok)) {
      out += `<span class="md-tok-num">${esc(tok)}</span>`;
    } else if (KW.has(tok)) {
      out += `<span class="md-tok-kw">${esc(tok)}</span>`;
    } else {
      out += esc(tok);
    }
    last = re.lastIndex;
  }
  if (last < s.length) out += esc(s.slice(last));
  return out;
}

function renderMarkdown(src) {
  if (src === null || src === undefined) return '';
  const text = String(src).replace(/\r\n/g, '\n');
  const lines = text.split('\n');
  const out = [];
  let i = 0;

  while (i < lines.length) {
    const line = lines[i];
    const trimmed = line.trim();

    // Fenced code block ```lang
    if (trimmed.startsWith('```')) {
      const lang = trimmed.slice(3).trim();
      const codeLines = [];
      i++;
      while (i < lines.length && !lines[i].trim().startsWith('```')) {
        codeLines.push(lines[i]);
        i++;
      }
      if (i < lines.length) i++;
      const codeRaw = codeLines.join('\n').replace(/^\n+|\n+$/g, '');
      const encoded = escAttr(codeRaw);
      const label = lang || 'text';
      out.push(
        `<div class="md-code-wrap">` +
          `<div class="md-code-hdr"><span class="md-code-lang">${esc(label)}</span>` +
          `<button type="button" class="md-code-copy" onclick="copyText(this.dataset.code,'Code copied')" data-code="${encoded}"><i class="far fa-copy"></i><span>Copy</span></button></div>` +
          `<pre class="md-code-pre"><code>${_mdHighlightCode(codeRaw, lang)}</code></pre>` +
        `</div>`
      );
      continue;
    }

    // Blank line
    if (!trimmed) {
      i++;
      continue;
    }

    // Horizontal rule
    if (/^([-*_])\1{2,}$/.test(trimmed)) {
      out.push('<hr class="md-hr">');
      i++;
      continue;
    }

    // Heading #..######
    const hMatch = line.match(/^(#{1,6})\s+(.+)$/);
    if (hMatch) {
      const lvl = hMatch[1].length;
      out.push(`<h${lvl} class="md-h md-h${lvl}">${_mdInline(hMatch[2].trim())}</h${lvl}>`);
      i++;
      continue;
    }

    // GFM Table: header | separator | rows (with column alignment)
    if (
      line.includes('|') &&
      i + 1 < lines.length &&
      /^\s*\|?(\s*:?-{2,}:?\s*\|)+\s*:?-{2,}:?\s*\|?\s*$/.test(lines[i + 1])
    ) {
      const splitRow = (r) => r.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map((c) => c.trim());
      const headers = splitRow(line);
      const aligns = splitRow(lines[i + 1]).map((sep) => {
        if (sep.startsWith(':') && sep.endsWith(':')) return 'center';
        if (sep.endsWith(':')) return 'right';
        return 'left';
      });
      i += 2;
      const rows = [];
      while (i < lines.length && lines[i].includes('|') && lines[i].trim()) {
        rows.push(splitRow(lines[i]));
        i++;
      }
      let tbl = '<div class="md-table-wrap"><table class="md-table"><thead><tr>';
      headers.forEach((h, idx) => {
        const al = aligns[idx] && aligns[idx] !== 'left' ? ` style="text-align:${aligns[idx]}"` : '';
        tbl += `<th${al}>${_mdInline(h)}</th>`;
      });
      tbl += '</tr></thead><tbody>';
      rows.forEach((r) => {
        tbl += '<tr>';
        headers.forEach((_, idx) => {
          const al = aligns[idx] && aligns[idx] !== 'left' ? ` style="text-align:${aligns[idx]}"` : '';
          tbl += `<td${al}>${_mdInline(r[idx] || '')}</td>`;
        });
        tbl += '</tr>';
      });
      tbl += '</tbody></table></div>';
      out.push(tbl);
      continue;
    }

    // Blockquote
    if (/^\s*>\s?/.test(line)) {
      const qLines = [];
      while (i < lines.length && /^\s*>\s?/.test(lines[i])) {
        qLines.push(lines[i].replace(/^\s*>\s?/, ''));
        i++;
      }
      out.push(`<blockquote class="md-quote">${qLines.map(_mdInline).join('<br>')}</blockquote>`);
      continue;
    }

    // Unordered list (with GFM task checkboxes & soft nesting)
    if (/^\s*[-*+]\s+/.test(line)) {
      const items = [];
      while (i < lines.length && /^\s*[-*+]\s+/.test(lines[i])) {
        const indent = (lines[i].match(/^(\s*)/) || ['', ''])[1].length;
        const body = lines[i].replace(/^\s*[-*+]\s+/, '');
        const taskM = body.match(/^\[([ xX])\]\s+(.*)$/);
        const subCls = indent >= 2 ? ' md-li-sub' : '';
        if (taskM) {
          const checked = taskM[1].toLowerCase() === 'x';
          items.push(
            `<li class="md-task-item${checked ? ' done' : ''}${subCls}">` +
            `<span class="md-task-box">${checked ? '<i class="fas fa-check"></i>' : ''}</span>` +
            `<span>${_mdInline(taskM[2])}</span></li>`
          );
        } else {
          items.push(`<li${subCls ? ` class="${subCls.trim()}"` : ''}>${_mdInline(body)}</li>`);
        }
        i++;
      }
      out.push(`<ul class="md-ul">${items.join('')}</ul>`);
      continue;
    }

    // Ordered list
    if (/^\s*\d+\.\s+/.test(line)) {
      const items = [];
      while (i < lines.length && /^\s*\d+\.\s+/.test(lines[i])) {
        items.push(`<li>${_mdInline(lines[i].replace(/^\s*\d+\.\s+/, ''))}</li>`);
        i++;
      }
      out.push(`<ol class="md-ol">${items.join('')}</ol>`);
      continue;
    }

    // Paragraph (coalesce contiguous plain lines)
    const pLines = [];
    while (
      i < lines.length &&
      lines[i].trim() &&
      !lines[i].trim().startsWith('```') &&
      !/^(#{1,6})\s+/.test(lines[i]) &&
      !/^\s*>\s?/.test(lines[i]) &&
      !/^\s*[-*+]\s+/.test(lines[i]) &&
      !/^\s*\d+\.\s+/.test(lines[i]) &&
      !/^([-*_])\1{2,}$/.test(lines[i].trim())
    ) {
      pLines.push(_mdInline(lines[i]));
      i++;
    }
    out.push(`<p class="md-p">${pLines.join('<br>')}</p>`);
  }

  return `<div class="md-body">${out.join('')}</div>`;
}
