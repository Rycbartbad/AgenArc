/* Bundle File Editor Modal: Syntax highlighting, Line numbers, Tab indent, Save status */
let _editorSaveTimer = null;

function updateEditorSaveBadge(state) {
  const b = document.getElementById('editorSaveBadge');
  if (!b) return;
  if (state === 'unsaved') {
    b.textContent = 'Unsaved ●';
    b.style.color = 'var(--orange)';
  } else if (state === 'saving') {
    b.textContent = 'Saving...';
    b.style.color = 'var(--blue)';
  } else if (state === 'error') {
    b.textContent = 'Save failed';
    b.style.color = 'var(--red)';
  } else {
    b.textContent = 'Saved';
    b.style.color = 'var(--green)';
  }
}

function updateEditorGutter(text) {
  const gutter = document.getElementById('editorGutter');
  if (!gutter) return;
  const lineCount = (text.match(/\n/g) || []).length + 1;
  let nums = '';
  for (let i = 1; i <= lineCount; i++) nums += i + '\n';
  gutter.textContent = nums;
}

function _highlightPromptOrMarkdown(text) {
  return text.split('\n').map((line) => {
    if (/^\s*#{1,6}\s/.test(line)) {
      return `<span class="hl-kw">${esc(line)}</span>`;
    }
    // Highlight Jinja/template expressions {{ ... }} and {% ... %} without altering line count
    let out = '';
    const re = /(\{\{[\s\S]*?\}\}|\{%[\s\S]*?%\})/g;
    let last = 0;
    let m;
    while ((m = re.exec(line)) !== null) {
      if (m.index > last) out += esc(line.slice(last, m.index));
      out += `<span class="hl-key">${esc(m[0])}</span>`;
      last = m.index + m[0].length;
    }
    if (last < line.length) out += esc(line.slice(last));
    return out;
  }).join('\n') + '\n';
}

function _highlight(rawText) {
  const text = String(rawText || '').replace(/\r\n/g, '\n').replace(/\r/g, '\n');
  const lang = S.currentFilePath ? S.currentFilePath.split('.').pop().toLowerCase() : '';
  if (lang === 'pt' || lang === 'md' || lang === 'txt') {
    return _highlightPromptOrMarkdown(text);
  }
  const isJson = lang === 'json';
  const KEYWORDS = new Set([
    'if', 'else', 'elif', 'for', 'while', 'def', 'class', 'return', 'import', 'from', 'as',
    'try', 'except', 'finally', 'with', 'async', 'await', 'in', 'not', 'and', 'or', 'is',
    'None', 'True', 'False', 'pass', 'break', 'continue', 'raise', 'yield', 'lambda',
    'self', 'null', 'undefined', 'typeof', 'new', 'const', 'let', 'var', 'function',
    'export', 'default', 'switch', 'case', 'throw', 'catch', 'print', 'range', 'len',
    'int', 'str', 'float', 'list', 'dict', 'set', 'tuple', 'super', 'assert',
  ]);

  let out = '';
  let i = 0;
  while (i < text.length) {
    const ch = text[i];
    if (ch === '\n') { out += '\n'; i++; continue; }
    if (ch === '#' && (i === 0 || text[i - 1] === '\n')) {
      let end = i + 1;
      while (end < text.length && text[end] !== '\n') end++;
      out += `<span class="hl-com">${esc(text.slice(i, end))}</span>`;
      i = end; continue;
    }
    if (ch === '/' && i + 1 < text.length && text[i + 1] === '/') {
      let end = i + 2;
      while (end < text.length && text[end] !== '\n') end++;
      out += `<span class="hl-com">${esc(text.slice(i, end))}</span>`;
      i = end; continue;
    }
    if (ch === '/' && i + 1 < text.length && text[i + 1] === '*') {
      let end = i + 2;
      while (end < text.length && !(text[end] === '*' && end + 1 < text.length && text[end + 1] === '/')) end++;
      end = Math.min(end + 2, text.length);
      out += `<span class="hl-com">${esc(text.slice(i, end))}</span>`;
      i = end; continue;
    }
    if (ch === '"' || ch === "'") {
      const q = ch;
      let end = i + 1;
      while (end < text.length) {
        if (text[end] === '\\') { end += 2; continue; }
        if (text[end] === q) break;
        end++;
      }
      end = end < text.length ? end + 1 : text.length;
      const strContent = text.slice(i, end);
      let isKey = false;
      if (isJson && q === '"') {
        let p = end;
        while (p < text.length && (text[p] === ' ' || text[p] === '\t')) p++;
        isKey = p < text.length && text[p] === ':';
      }
      out += `<span class="${isKey ? 'hl-key' : 'hl-str'}">${esc(strContent)}</span>`;
      i = end; continue;
    }
    if (/[0-9]/.test(ch) || (ch === '-' && i + 1 < text.length && /[0-9]/.test(text[i + 1]))) {
      let end = ch === '-' ? i + 1 : i;
      while (end < text.length && /[0-9.]/.test(text[end])) end++;
      if (end < text.length && /[eE]/.test(text[end])) {
        end++;
        if (end < text.length && /[+-]/.test(text[end])) end++;
        while (end < text.length && /[0-9]/.test(text[end])) end++;
      }
      out += `<span class="hl-num">${esc(text.slice(i, end))}</span>`;
      i = end; continue;
    }
    if (/[a-zA-Z_]/.test(ch)) {
      let end = i;
      while (end < text.length && /[a-zA-Z0-9_]/.test(text[end])) end++;
      const word = text.slice(i, end);
      out += KEYWORDS.has(word) ? `<span class="hl-kw">${word}</span>` : esc(word);
      i = end; continue;
    }
    out += esc(ch);
    i++;
  }
  return out + '\n';
}

function syncEditorScroll() {
  const ta = document.getElementById('editorTextarea');
  const hl = document.getElementById('editorHighlight');
  const gt = document.getElementById('editorGutter');
  if (ta && hl) {
    hl.scrollTop = ta.scrollTop;
    hl.scrollLeft = ta.scrollLeft;
  }
  if (ta && gt) gt.scrollTop = ta.scrollTop;
}

async function openFileEditor(path) {
  S.currentFilePath = path;
  if (S.fileTreeData) renderFileTree(S.fileTreeData);
  const overlay = document.getElementById('editorOverlay');
  if (!overlay) return;
  overlay.style.display = 'flex';
  overlay.querySelector('.editor-path').innerHTML = `<i class="fas fa-file-code mr-1" style="color:var(--cyan);"></i>${esc(path)}`;
  const isMd = path.toLowerCase().endsWith('.md');
  const prevBtn = document.getElementById('btnEditorPreview');
  if (prevBtn) { prevBtn.style.display = isMd ? 'inline-flex' : 'none'; prevBtn.classList.remove('active'); }
  const ew = document.getElementById('editorWrap');
  const ep = document.getElementById('editorMdPreview');
  if (ew) ew.style.display = 'flex';
  if (ep) ep.style.display = 'none';
  const ta = document.getElementById('editorTextarea');
  ta.value = '';
  ta.disabled = true;
  overlay.querySelector('.editor-size').textContent = '';
  document.getElementById('editorHighlight').innerHTML = '';
  updateEditorGutter('');
  updateEditorSaveBadge('saved');
  clearTimeout(_editorSaveTimer);

  try {
    const data = await api('GET', `/api/bundle/file?path=${encodeURIComponent(path)}`);
    showFileEditor(data.content, data.size);
  } catch (e) {
    ta.value = `Failed to load: ${e.message}`;
  }
}

function showFileEditor(content, size) {
  const overlay = document.getElementById('editorOverlay');
  overlay.querySelector('.editor-size').textContent = size >= 1024 ? `${(size / 1024).toFixed(1)}KB` : `${size}B`;
  const ta = document.getElementById('editorTextarea');
  const norm = String(content || '').replace(/\r\n/g, '\n').replace(/\r/g, '\n');
  ta.value = norm;
  ta.disabled = false;
  document.getElementById('editorHighlight').innerHTML = _highlight(ta.value);
  updateEditorGutter(ta.value);
  ta.scrollTop = 0;
  ta.scrollLeft = 0;
  syncEditorScroll();
  updateEditorSaveBadge('saved');
  setTimeout(() => ta.focus(), 40);
}

function onEditorChange() {
  const ta = document.getElementById('editorTextarea');
  document.getElementById('editorHighlight').innerHTML = _highlight(ta.value);
  updateEditorGutter(ta.value);
  updateEditorSaveBadge('unsaved');
  clearTimeout(_editorSaveTimer);
  _editorSaveTimer = setTimeout(() => autoSave(), 1200);
}

async function autoSave() {
  if (!S.currentFilePath) return;
  const ta = document.getElementById('editorTextarea');
  if (!ta || ta.disabled) return;
  updateEditorSaveBadge('saving');
  try {
    await api('POST', '/api/bundle/file', { path: S.currentFilePath, content: ta.value });
    updateEditorSaveBadge('saved');
  } catch (e) {
    updateEditorSaveBadge('error');
  }
}

function closeFileEditor() {
  clearTimeout(_editorSaveTimer);
  autoSave();
  const overlay = document.getElementById('editorOverlay');
  if (overlay) overlay.style.display = 'none';
}

function setupEditorEvents() {
  const ta = document.getElementById('editorTextarea');
  if (ta) {
    ta.addEventListener('keydown', (e) => {
      if (e.key === 'Tab') {
        e.preventDefault();
        const start = ta.selectionStart;
        const end = ta.selectionEnd;
        ta.value = `${ta.value.slice(0, start)}  ${ta.value.slice(end)}`;
        ta.selectionStart = ta.selectionEnd = start + 2;
        onEditorChange();
      }
    });
  }
  document.addEventListener('keydown', (e) => {
    const overlay = document.getElementById('editorOverlay');
    if (!overlay || overlay.style.display !== 'flex') return;
    if (e.key === 'Escape') { e.preventDefault(); closeFileEditor(); }
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's') {
      e.preventDefault();
      clearTimeout(_editorSaveTimer);
      autoSave();
    }
  });
}

function toggleEditorMarkdownPreview() {
  const ew = document.getElementById('editorWrap');
  const ep = document.getElementById('editorMdPreview');
  const btn = document.getElementById('btnEditorPreview');
  const ta = document.getElementById('editorTextarea');
  if (!ew || !ep || !ta) return;
  const showingPreview = ep.style.display !== 'none';
  if (showingPreview) {
    ep.style.display = 'none';
    ew.style.display = 'flex';
    if (btn) btn.classList.remove('active');
  } else {
    ep.innerHTML = typeof renderMarkdown === 'function' ? renderMarkdown(ta.value) : esc(ta.value);
    ew.style.display = 'none';
    ep.style.display = 'block';
    if (btn) btn.classList.add('active');
  }
}
