/* Primary 3-View Switcher (Chat / Graph / Context), Gemini-style Chat, Left Palette/Files & Flat ctx Explorer */
let _ctxTimer = null;
let _ctxFilter = '';
let _lastContextObj = null;
let _ctxMount = '/';
let _ctxViewMode = 'bubble';

const CHAT_SPARKLE_SVG = '<svg width="16" height="16" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M12 2L14.5 9.5L22 12L14.5 14.5L12 22L9.5 14.5L2 12L9.5 9.5L12 2Z"/></svg>';

// ─── Primary 3-View Switcher ───
function switchMainView(view) {
  S.mainView = view;
  if (_ctxTimer) { clearInterval(_ctxTimer); _ctxTimer = null; }

  ['chat', 'graph', 'context'].forEach((v) => {
    const cap = v[0].toUpperCase() + v.slice(1);
    const nav = document.getElementById('nav' + cap);
    const sec = document.getElementById('view' + cap);
    if (nav) nav.classList.toggle('active', v === view);
    if (sec) sec.classList.toggle('active', v === view);
  });

  if (view === 'graph') {
    requestAnimationFrame(() => {
      if (S._needsFitOnShow && typeof fitView === 'function') {
        fitView();
      } else if (typeof xf === 'function') {
        xf();
      }
      if (typeof drawE === 'function') drawE();
      if (typeof renderMinimap === 'function') renderMinimap();
      if (typeof updIns === 'function') updIns();
    });
  } else if (view === 'context') {
    showContext(false);
    _ctxTimer = setInterval(() => showContext(true), 4000);
  } else if (view === 'chat') {
    renderChat();
    if (typeof syncChatShader === 'function') syncChatShader();
  }
}

// ─── Gemini Web-Style Chat View ───
function _makeFreshSessionId() {
  return `s_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`;
}

function ensureChatState() {
  if (!Array.isArray(S.chatSessions) || !S.chatSessions.length) {
    const freshId = _makeFreshSessionId();
    S.chatSessions = [{ id: freshId, title: '新对话', messages: [], _isLocalNew: true }];
    S.activeSessionId = freshId;
  }
  if (S.chatSidebarOpen === undefined) S.chatSidebarOpen = true;
  if (S.chatMd === undefined) S.chatMd = true;
}

function convertOpenAIMessagesToChatItems(messages) {
  if (!Array.isArray(messages) || !messages.length) return [];
  const items = [];
  let pendingAssistant = null;
  const flushAssistant = () => {
    if (pendingAssistant) {
      if (pendingAssistant.content || pendingAssistant.reasoning || (pendingAssistant.steps && pendingAssistant.steps.length)) {
        items.push(pendingAssistant);
      }
      pendingAssistant = null;
    }
  };
  for (const m of messages) {
    if (!m || typeof m !== 'object') continue;
    const role = String(m.role || '');
    if (role === 'system') continue;
    if (role === 'user') {
      flushAssistant();
      const text = typeof m.content === 'string' ? m.content : JSON.stringify(m.content || '');
      if (text) items.push({ role: 'user', content: text });
      continue;
    }
    if (role === 'assistant') {
      const content = typeof m.content === 'string' ? m.content : '';
      const reasoning = typeof m.reasoning_content === 'string'
        ? m.reasoning_content
        : (typeof m.reasoning === 'string' ? m.reasoning : '');
      const tcs = Array.isArray(m.tool_calls) ? m.tool_calls : [];
      if (!pendingAssistant) {
        pendingAssistant = { role: 'assistant', content: '', reasoning: '', toolCalls: [], toolResults: [], steps: [] };
      }
      if (reasoning || tcs.length) {
        const step = {};
        if (reasoning) step.reasoning = reasoning;
        if (tcs.length) step.tool_calls = tcs;
        pendingAssistant.steps.push(step);
        if (reasoning) pendingAssistant.reasoning = pendingAssistant.reasoning ? `${pendingAssistant.reasoning}

${reasoning}` : reasoning;
        if (tcs.length) pendingAssistant.toolCalls.push(...tcs);
      }
      if (content) {
        pendingAssistant.content = pendingAssistant.content ? `${pendingAssistant.content}

${content}` : content;
      }
      continue;
    }
    if (role === 'tool') {
      if (!pendingAssistant) {
        pendingAssistant = { role: 'assistant', content: '', reasoning: '', toolCalls: [], toolResults: [], steps: [] };
      }
      const tr = {
        role: 'tool',
        tool_call_id: m.tool_call_id || '',
        name: m.name || '',
        content: typeof m.content === 'string' ? m.content : JSON.stringify(m.content || ''),
      };
      pendingAssistant.toolResults.push(tr);
      const lastStep = pendingAssistant.steps[pendingAssistant.steps.length - 1];
      if (lastStep) {
        if (!Array.isArray(lastStep.tool_results)) lastStep.tool_results = [];
        lastStep.tool_results.push(tr);
      }
    }
  }
  flushAssistant();
  return items;
}

async function loadSessionHistoryViaDryRun(sessionId) {
  if (!S.apiOnline || typeof api !== 'function' || !sessionId) return;
  const sess = S.chatSessions.find((s) => s.id === sessionId);
  if (!sess || sess._loadingHistory) return;
  sess._loadingHistory = true;
  try {
    const data = await api('POST', '/api/sessions/history', { sessionId });
    const rawMsgs = (data && Array.isArray(data.messages)) ? data.messages : [];
    const converted = convertOpenAIMessagesToChatItems(rawMsgs);
    sess._historyLoaded = true;
    if (converted.length && (!sess.messages || !sess.messages.length)) {
      sess.messages = converted;
    }
    if (S.activeSessionId === sessionId) {
      renderChat();
      if (typeof loadContextPanel === 'function') loadContextPanel(true);
    }
  } catch (e) {
  } finally {
    sess._loadingHistory = false;
  }
}

async function hydrateChatSessionsFromBackend() {
  if (!S.apiOnline || typeof api !== 'function') return;
  try {
    const data = await api('GET', '/api/sessions');
    const remote = (data && Array.isArray(data.sessions)) ? data.sessions : [];
    ensureChatState();
    const byId = new Map();
    S.chatSessions.forEach((s) => {
      if (s && s.id) byId.set(s.id, s);
    });
    const remoteIds = new Set(remote.map((r) => r.id));
    const hydrated = [];
    // Always keep fresh startup / local unsaved sessions at the top (startup defaults to a new session)
    S.chatSessions.forEach((loc) => {
      if (loc && loc.id && !remoteIds.has(loc.id)) {
        hydrated.push(loc);
      }
    });
    remote.forEach((rs) => {
      const existing = byId.get(rs.id);
      const displayName = (rs.name && String(rs.name).trim())
        || (existing && existing.title && existing.title !== '新对话' ? existing.title : '')
        || rs.id;
      hydrated.push({
        id: rs.id,
        title: displayName,
        messages: (existing && Array.isArray(existing.messages)) ? existing.messages : [],
        _historyLoaded: existing ? Boolean(existing._historyLoaded) : false,
        _persisted: true,
      });
    });
    if (hydrated.length) {
      S.chatSessions = hydrated;
      if (!S.chatSessions.some((s) => s.id === S.activeSessionId)) {
        S.activeSessionId = S.chatSessions[0].id;
      }
      renderChatSessions();
      renderChat();
    }
  } catch (e) {}
}

function getActiveChatSession() {
  ensureChatState();
  return S.chatSessions.find((s) => s.id === S.activeSessionId) || S.chatSessions[0];
}

function toggleChatSidebar() {
  ensureChatState();
  S.chatSidebarOpen = !S.chatSidebarOpen;
  const el = document.getElementById('chatSidebar');
  if (el) el.classList.toggle('collapsed', !S.chatSidebarOpen);
}

function renderChatSessions() {
  ensureChatState();
  const list = document.getElementById('chatSessionList');
  if (!list) return;
  list.innerHTML = S.chatSessions.map((s) => {
    const isEditing = S._renamingSessionId === s.id;
    const isActive = s.id === S.activeSessionId;
    if (isEditing) {
      return `<div class="chat-session-item ${isActive ? 'active' : ''}" onclick="event.stopPropagation()">
        <i class="far fa-message" style="font-size:11px;opacity:0.8;flex-shrink:0;"></i>
        <input class="chat-session-rename-inp" id="sessionRenameInp" value="${escAttr(s.title)}"
          onkeydown="handleSessionRenameKey(event, '${escAttr(s.id)}')"
          onblur="commitRenameChatSession('${escAttr(s.id)}', this.value)" />
      </div>`;
    }
    return `<div class="chat-session-item ${isActive ? 'active' : ''}" onclick="selectChatSession('${escAttr(s.id)}')">
      <i class="far fa-message" style="font-size:11px;opacity:0.8;flex-shrink:0;"></i>
      <span class="chat-session-title">${esc(s.title)}</span>
      <span class="chat-session-actions">
        <button class="chat-session-act-btn" title="重命名" onclick="startRenameChatSession('${escAttr(s.id)}', event)">
          <i class="fas fa-pen"></i>
        </button>
        <button class="chat-session-act-btn danger" title="删除会话" onclick="deleteChatSession('${escAttr(s.id)}', event)">
          <i class="fas fa-trash-can"></i>
        </button>
      </span>
    </div>`;
  }).join('');
  if (S._renamingSessionId) {
    const inp = document.getElementById('sessionRenameInp');
    if (inp) { inp.focus(); inp.select(); }
  }
}

function selectChatSession(id) {
  if (S._renamingSessionId === id) return;
  S.activeSessionId = id;
  renderChatSessions();
  renderChat();
  const sess = S.chatSessions.find((s) => s.id === id);
  if (S.apiOnline && sess && !sess._isLocalNew && (!sess.messages || !sess.messages.length) && !sess._historyLoaded) {
    loadSessionHistoryViaDryRun(id);
  } else if (S.apiOnline && typeof loadContextPanel === 'function') {
    loadContextPanel(true);
  }
}

function startRenameChatSession(id, ev) {
  if (ev) ev.stopPropagation();
  S._renamingSessionId = id;
  renderChatSessions();
}

function handleSessionRenameKey(ev, id) {
  if (ev.key === 'Enter') {
    ev.preventDefault();
    commitRenameChatSession(id, ev.target.value);
  } else if (ev.key === 'Escape') {
    ev.preventDefault();
    S._renamingSessionId = null;
    renderChatSessions();
  }
}

async function commitRenameChatSession(id, rawName) {
  if (S._renamingSessionId !== id) return;
  S._renamingSessionId = null;
  const clean = String(rawName || '').trim().slice(0, 28);
  const sess = S.chatSessions.find((s) => s.id === id);
  if (sess && clean && clean !== sess.title) {
    sess.title = clean;
    if (S.apiOnline && typeof api === 'function' && (sess._persisted || (sess.messages && sess.messages.length))) {
      try { await api('POST', '/api/sessions/rename', { sessionId: id, name: clean }); } catch (e) {}
    }
  }
  renderChatSessions();
}

async function deleteChatSession(id, ev) {
  if (ev) ev.stopPropagation();
  const idx = S.chatSessions.findIndex((s) => s.id === id);
  if (idx < 0) return;
  const target = S.chatSessions[idx];
  if (S.apiOnline && typeof api === 'function' && !target._isLocalNew) {
    try { await api('POST', '/api/sessions/delete', { sessionId: id }); } catch (e) {}
  }
  S.chatSessions.splice(idx, 1);
  if (!S.chatSessions.length) {
    const freshId = _makeFreshSessionId();
    S.chatSessions.push({ id: freshId, title: '新对话', messages: [], _isLocalNew: true });
    S.activeSessionId = freshId;
  } else if (S.activeSessionId === id) {
    const next = S.chatSessions[Math.min(idx, S.chatSessions.length - 1)];
    S.activeSessionId = next.id;
    if (S.apiOnline && !next._isLocalNew && (!next.messages || !next.messages.length) && !next._historyLoaded) {
      loadSessionHistoryViaDryRun(next.id);
    }
  }
  renderChatSessions();
  renderChat();
  if (S.apiOnline && typeof loadContextPanel === 'function') loadContextPanel(true);
}

function renameActiveChatSession(name) {
  const clean = String(name || '').trim();
  if (!clean) return;
  const sess = getActiveChatSession();
  if (sess) {
    sess.title = clean.slice(0, 28);
    sess._isLocalNew = false;
    sess._persisted = true;
    renderChatSessions();
  }
}

function createNewChatSession() {
  ensureChatState();
  const id = _makeFreshSessionId();
  S.chatSessions.unshift({ id, title: '新对话', messages: [], _isLocalNew: true });
  S.activeSessionId = id;
  renderChatSessions();
  renderChat();
  if (S.apiOnline && typeof loadContextPanel === 'function') loadContextPanel(true);
  const inp = document.getElementById('chatInp');
  if (inp) inp.focus();
}

function sendChatSuggestion(text) {
  const inp = document.getElementById('chatInp');
  if (!inp || S.isRunning) return;
  inp.value = String(text || '');
  onChatInput(inp);
  sendChatMessage();
}

function toggleChatMarkdown() {
  ensureChatState();
  S.chatMd = !S.chatMd;
  const btn = document.getElementById('btnChatMd');
  if (btn) btn.classList.toggle('active', S.chatMd);
  renderChat();
}

function appendChatMessage(role, content, meta = {}) {
  const sess = getActiveChatSession();
  const cmEl = document.getElementById('chatMain');
  if (cmEl) cmEl.classList.toggle('has-messages', !!(sess && sess.messages && sess.messages.length));
  if (role === 'user' && sess.title === '新对话' && content) {
    sess.title = String(content).trim().slice(0, 18) || '新对话';
    renderChatSessions();
  }
  sess.messages.push({ role, content: String(content || ''), ...meta });
  renderChat();
}


function _toolIconClass(name) {
  const n = String(name || '').toLowerCase();
  if (/^(ls|list|find|glob|dir)/.test(n)) return 'fas fa-folder-open';
  if (/^(read|cat|view|edit|write|patch|file)/.test(n)) return 'fas fa-file-lines';
  if (/^(bash|sh|shell|exec|run|cmd|terminal)/.test(n)) return 'fas fa-terminal';
  if (/^(grep|rg|search|web|fetch|browse)/.test(n)) return 'fas fa-magnifying-glass';
  return 'fas fa-cube';
}

function _summarizeToolArgs(rawArgs) {
  let obj = rawArgs;
  if (typeof obj === 'string') {
    const trimmed = obj.trim();
    if (!trimmed || trimmed === '{}') return '';
    try { obj = JSON.parse(trimmed); } catch (e) { return trimmed.slice(0, 64); }
  }
  if (!obj || typeof obj !== 'object' || Array.isArray(obj)) return '';
  const preferredKeys = ['path', 'file', 'file_path', 'command', 'cmd', 'pattern', 'query', 'url', 'key', 'name'];
  for (const k of preferredKeys) {
    if (obj[k] !== undefined && obj[k] !== null && String(obj[k]).trim() !== '') {
      const v = String(obj[k]).trim().replace(/\s+/g, ' ');
      return v.length > 64 ? v.slice(0, 61) + '...' : v;
    }
  }
  const entries = Object.entries(obj).filter(([, v]) => v !== undefined && v !== null && String(v).trim() !== '');
  if (!entries.length) return '';
  const [k, v] = entries[0];
  const vs = typeof v === 'string' ? v.trim().replace(/\s+/g, ' ') : JSON.stringify(v);
  const s = `${k}=${vs}`;
  return s.length > 64 ? s.slice(0, 61) + '...' : s;
}

function formatReadableValue(val, depth = 0) {
  if (val === null || val === undefined) return '';
  if (typeof val === 'string') {
    const t = val.trim();
    if ((t.startsWith('{') && t.endsWith('}')) || (t.startsWith('[') && t.endsWith(']'))) {
      try {
        const parsed = JSON.parse(t);
        if (parsed && typeof parsed === 'object') {
          return formatReadableValue(parsed, depth);
        }
      } catch (e) {}
    }
    return val;
  }
  if (typeof val !== 'object') return String(val);
  const pad = '  '.repeat(depth);
  if (Array.isArray(val)) {
    if (!val.length) return '';
    return val.map((item) => {
      if (item !== null && typeof item === 'object') {
        const inner = formatReadableValue(item, depth + 1);
        return inner ? `${pad}- ${inner.trimStart()}` : '';
      }
      return `${pad}- ${String(item)}`;
    }).filter(Boolean).join('\n');
  }
  const entries = Object.entries(val).filter(([, v]) => v !== undefined && v !== null && v !== '');
  if (!entries.length) return '';
  return entries.map(([k, v]) => {
    if (v !== null && typeof v === 'object') {
      const inner = formatReadableValue(v, depth + 1);
      if (!inner) return '';
      return inner.includes('\n') ? `${pad}${k}:\n${inner}` : `${pad}${k}: ${inner.trim()}`;
    }
    const sv = String(v);
    if (sv.includes('\n')) {
      const indented = sv.split('\n').map((l) => `${pad}  ${l}`).join('\n');
      return `${pad}${k}:\n${indented}`;
    }
    return `${pad}${k}: ${sv}`;
  }).filter(Boolean).join('\n');
}

function renderToolArgsHtml(rawArgs) {
  let parsed = rawArgs;
  if (typeof parsed === 'string') {
    const trimmed = parsed.trim();
    if (!trimmed || trimmed === '{}') return '';
    try { parsed = JSON.parse(trimmed); } catch (e) {
      return `<pre class="chat-tool-pre">${esc(trimmed)}</pre>`;
    }
  }
  if (parsed === null || parsed === undefined || parsed === '') return '';
  if (typeof parsed === 'object' && !Array.isArray(parsed)) {
    const entries = Object.entries(parsed).filter(([, v]) => v !== undefined && v !== null && v !== '');
    if (!entries.length) return '';
    const rows = entries.map(([k, v]) => {
      const formatted = formatReadableValue(v, 0);
      const isMultiline = formatted.includes('\n');
      return `<div class="chat-tool-kv-row ${isMultiline ? 'multiline' : ''}">` +
        `<span class="chat-tool-k">${esc(k)}</span>` +
        `<span class="chat-tool-v">${esc(formatted)}</span>` +
      `</div>`;
    }).join('');
    return `<div class="chat-tool-kv">${rows}</div>`;
  }
  const txt = formatReadableValue(parsed, 0);
  return txt ? `<pre class="chat-tool-pre">${esc(txt)}</pre>` : '';
}

const _detailsOpenState = Object.create(null);
let _detailsToggleBound = false;

function _ensureDetailsToggleListener() {
  if (_detailsToggleBound || typeof document === 'undefined') return;
  _detailsToggleBound = true;
  document.addEventListener('toggle', (ev) => {
    const el = ev.target;
    if (el && el.tagName === 'DETAILS' && el.dataset && el.dataset.dkey) {
      _detailsOpenState[el.dataset.dkey] = !!el.open;
    }
  }, true);
}

function _captureDetailsState(container) {
  _ensureDetailsToggleListener();
  if (!container) return;
  container.querySelectorAll('details[data-dkey]').forEach((el) => {
    _detailsOpenState[el.dataset.dkey] = !!el.open;
  });
}

function _restoreDetailsState(container) {
  if (!container) return;
  container.querySelectorAll('details[data-dkey]').forEach((el) => {
    const k = el.dataset.dkey;
    if (Object.prototype.hasOwnProperty.call(_detailsOpenState, k)) {
      el.open = _detailsOpenState[k];
    }
  });
}

function resetStreamDetailsState() {
  Object.keys(_detailsOpenState).forEach((k) => {
    if (k.startsWith('stream:')) delete _detailsOpenState[k];
  });
}

function _detailsOpenAttr(dkey, defaultOpen = false) {
  const isOpen = Object.prototype.hasOwnProperty.call(_detailsOpenState, dkey)
    ? _detailsOpenState[dkey]
    : defaultOpen;
  return isOpen ? ' open' : '';
}

function renderDisplayToolsHtml(toolCalls, toolResults, keyPrefix = 'tools') {
  const tcs = Array.isArray(toolCalls) ? toolCalls.filter((x) => x !== null && x !== undefined && x !== '') : [];
  const trs = Array.isArray(toolResults) ? toolResults.filter((x) => x !== null && x !== undefined && x !== '') : [];
  if (!tcs.length && !trs.length) return '';

  const resMap = {};
  const matchedIndices = new Set();
  trs.forEach((tr, i) => {
    if (tr && typeof tr === 'object' && tr.tool_call_id) {
      resMap[tr.tool_call_id] = { item: tr, idx: i };
    }
  });

  const cards = [];
  tcs.forEach((tc, idx) => {
    const fn = (tc && tc.function) || tc || {};
    const name = fn.name || tc.name || `tool_${idx + 1}`;
    const cid = tc.id || tc.tool_call_id || '';
    const rawArgs = fn.arguments !== undefined ? fn.arguments : (tc.arguments !== undefined ? tc.arguments : '');
    const argSummary = _summarizeToolArgs(rawArgs);
    const argsHtml = renderToolArgsHtml(rawArgs);

    let matched = null;
    if (cid && resMap[cid]) {
      matched = resMap[cid].item;
      matchedIndices.add(resMap[cid].idx);
    } else if (!cid && trs[idx] && !matchedIndices.has(idx)) {
      matched = trs[idx];
      matchedIndices.add(idx);
    }
    const resContent = matched !== null
      ? formatReadableValue(typeof matched === 'object' && matched.content !== undefined ? matched.content : matched, 0)
      : '';
    const hasBody = !!(argsHtml || resContent);
    const cardKey = `${keyPrefix}:tool:${cid || idx}`;
    cards.push(
      `<details class="chat-tool-card" data-dkey="${escAttr(cardKey)}"${_detailsOpenAttr(cardKey, false)}>` +
        `<summary class="chat-tool-sum">` +
          `<i class="fas fa-chevron-right chat-disclosure-caret"></i>` +
          `<i class="${_toolIconClass(name)} chat-tool-ic"></i>` +
          `<span class="chat-tool-name">${esc(name)}</span>` +
          (argSummary ? `<span class="chat-tool-arg">${esc(argSummary)}</span>` : '') +
          (matched !== null ? '<span class="chat-tool-done" title="Completed"><i class="fas fa-check"></i></span>' : '<span class="chat-tool-pending" title="Running"></span>') +
        `</summary>` +
        (hasBody ? (
          `<div class="chat-tool-body">` +
            (argsHtml ? `<div class="chat-tool-sec">${argsHtml}</div>` : '') +
            (resContent ? `<div class="chat-tool-sec"><pre class="chat-tool-pre">${esc(resContent)}</pre></div>` : '') +
          `</div>`
        ) : '') +
      `</details>`
    );
  });

  // Render any standalone or unmatched tool_results so tool outputs are never silently dropped
  trs.forEach((tr, i) => {
    if (matchedIndices.has(i)) return;
    const isObj = tr && typeof tr === 'object';
    const name = (isObj && (tr.name || tr.tool || tr.tool_name || tr.tool_call_id)) || `Tool ${i + 1}`;
    const resContent = formatReadableValue(isObj && tr.content !== undefined ? tr.content : tr, 0);
    const firstLine = resContent ? resContent.split(/\r?\n/).find((l) => l.trim()) || '' : '';
    const snippet = firstLine.length > 56 ? firstLine.slice(0, 53) + '...' : firstLine;
    const cardKey = `${keyPrefix}:tr:${i}`;
    cards.push(
      `<details class="chat-tool-card" data-dkey="${escAttr(cardKey)}"${_detailsOpenAttr(cardKey, false)}>` +
        `<summary class="chat-tool-sum">` +
          `<i class="fas fa-chevron-right chat-disclosure-caret"></i>` +
          `<i class="${_toolIconClass(name)} chat-tool-ic"></i>` +
          `<span class="chat-tool-name">${esc(name)}</span>` +
          (snippet ? `<span class="chat-tool-arg">${esc(snippet)}</span>` : '') +
          `<span class="chat-tool-done" title="Completed"><i class="fas fa-check"></i></span>` +
        `</summary>` +
        (resContent ? `<div class="chat-tool-body"><div class="chat-tool-sec"><pre class="chat-tool-pre">${esc(resContent)}</pre></div></div>` : '') +
      `</details>`
    );
  });

  if (!cards.length) return '';
  if (cards.length === 1) {
    return `<div class="chat-tools-list">${cards[0]}</div>`;
  }
  // Collapse 2+ tool invocations into a single compact summary row
  const allDone = tcs.every((tc, idx) => {
    const cid = tc.id || tc.tool_call_id || '';
    return (cid && resMap[cid]) || (!cid && matchedIndices.has(idx));
  });
  const grpKey = `${keyPrefix}:tools-group`;
  return `<details class="chat-tools-group" data-dkey="${escAttr(grpKey)}"${_detailsOpenAttr(grpKey, false)}>` +
    `<summary class="chat-tools-group-sum">` +
      `<i class="fas fa-chevron-right chat-disclosure-caret"></i>` +
      `<i class="fas fa-layer-group chat-tool-ic"></i>` +
      `<span class="chat-tools-group-title">${allDone ? `已调用 ${cards.length} 个工具` : `正在执行工具 (${cards.length})`}</span>` +
      (allDone ? '<span class="chat-tool-done" title="Completed"><i class="fas fa-check"></i></span>' : '<span class="chat-tool-pending" title="Running"></span>') +
    `</summary>` +
    `<div class="chat-tools-group-body">${cards.join('')}</div>` +
  `</details>`;
}

function _extractFromSteps(steps) {
  const arr = Array.isArray(steps) ? steps : [];
  const reasonings = [];
  const toolCalls = [];
  const toolResults = [];
  for (const s of arr) {
    if (!s || typeof s !== 'object') continue;
    if (s.reasoning) reasonings.push(String(s.reasoning));
    if (Array.isArray(s.tool_calls)) toolCalls.push(...s.tool_calls);
    if (Array.isArray(s.tool_results)) toolResults.push(...s.tool_results);
  }
  return { reasoning: reasonings.join('\n\n'), toolCalls, toolResults };
}

function _isToolResultError(matched, resContent) {
  if (matched && typeof matched === 'object') {
    if (matched.is_error === true || matched.ok === false || matched.success === false) return true;
    if (matched.error && String(matched.error).trim() !== '') return true;
  }
  const s = String(resContent || '').trim();
  const exitMatch = s.match(/^\[exit_code=(-?\d+)\]/);
  if (exitMatch && Number(exitMatch[1]) !== 0) return true;
  if (/^(Error:|Traceback \(most recent call last\):)/i.test(s)) return true;
  return false;
}

function _firstLinePreview(text, maxLen = 76) {
  const flat = String(text || '')
    .split(/\r?\n/)
    .map((l) => l.trim().replace(/^[-*>#`\s]+/, '').trim())
    .filter(Boolean)
    .join(' ');
  if (!flat) return '';
  return flat.length > maxLen ? `${flat.slice(0, maxLen - 1)}…` : flat;
}

function _latestLinePreview(text, maxLen = 72) {
  const lines = String(text || '')
    .split(/\r?\n/)
    .map((l) => l.trim().replace(/^[-*>#`\s]+/, '').trim())
    .filter(Boolean);
  if (!lines.length) return '';
  const tail = lines[lines.length - 1];
  return tail.length > maxLen ? `${tail.slice(0, maxLen - 1)}…` : tail;
}

function renderProcessTimelineHtml(steps, opts = {}) {
  const arr = Array.isArray(steps) ? steps.filter((s) => s && typeof s === 'object') : [];
  if (!arr.length) return '';
  const keyPrefix = opts.keyPrefix || 'proc';
  const isStreaming = Boolean(opts.isStreaming);
  const liveContent = Boolean(opts.liveContent);

  // Build global tool_call_id -> result lookup across all steps so async step races never leave a tool pending
  const globalResById = {};
  const consumedGlobalIds = new Set();
  arr.forEach((step) => {
    const trs = Array.isArray(step.tool_results) ? step.tool_results : [];
    trs.forEach((tr) => {
      if (tr && typeof tr === 'object' && tr.tool_call_id && !globalResById[tr.tool_call_id]) {
        globalResById[tr.tool_call_id] = tr;
      }
    });
  });

  const rows = [];
  let totalTools = 0;
  let firstThinkingLine = '';
  let latestThinkingLine = '';
  let activeToolLabel = '';

  arr.forEach((step, sIdx) => {
    const reas = step.reasoning ? String(step.reasoning).trim() : '';
    if (reas) {
      const preview = _firstLinePreview(reas, 76) || '已思考';
      if (!firstThinkingLine) firstThinkingLine = preview;
      latestThinkingLine = _latestLinePreview(reas, 72) || preview;
      const tKey = `${keyPrefix}:s${sIdx}:think`;
      rows.push(
        `<details class="chat-proc-item chat-proc-think" data-dkey="${escAttr(tKey)}"${_detailsOpenAttr(tKey, false)}>` +
          `<summary class="chat-proc-sum">` +
            `<i class="fas fa-chevron-right chat-disclosure-caret"></i>` +
            `<i class="fas fa-sparkles chat-proc-ic"></i>` +
            `<span class="chat-proc-preview">${esc(preview)}</span>` +
          `</summary>` +
          `<div class="chat-proc-think-body">${(S.chatMd && typeof renderMarkdown === 'function') ? renderMarkdown(reas) : esc(reas)}</div>` +
        `</details>`
      );
    }

    const tcs = Array.isArray(step.tool_calls) ? step.tool_calls.filter((x) => x !== null && x !== undefined && x !== '') : [];
    const trs = Array.isArray(step.tool_results) ? step.tool_results.filter((x) => x !== null && x !== undefined && x !== '') : [];
    const localMatchedIdx = new Set();

    tcs.forEach((tc, idx) => {
      totalTools += 1;
      const fn = (tc && tc.function) || tc || {};
      const name = fn.name || tc.name || `tool_${idx + 1}`;
      const cid = tc.id || tc.tool_call_id || '';
      const rawArgs = fn.arguments !== undefined ? fn.arguments : (tc.arguments !== undefined ? tc.arguments : '');
      const argSummary = _summarizeToolArgs(rawArgs);
      const argsHtml = renderToolArgsHtml(rawArgs);

      let matched = null;
      if (cid && globalResById[cid]) {
        matched = globalResById[cid];
        consumedGlobalIds.add(cid);
        const li = trs.findIndex((x) => x && typeof x === 'object' && x.tool_call_id === cid);
        if (li >= 0) localMatchedIdx.add(li);
      } else if (!cid && trs[idx] && !localMatchedIdx.has(idx)) {
        matched = trs[idx];
        localMatchedIdx.add(idx);
      }

      const isDone = matched !== null || !isStreaming;
      if (!isDone) activeToolLabel = argSummary ? `${name} ${argSummary}` : name;

      const resContent = matched !== null
        ? formatReadableValue(typeof matched === 'object' && matched.content !== undefined ? matched.content : matched, 0)
        : '';
      const isErr = isDone && _isToolResultError(matched, resContent);
      const statusBadge = !isDone
        ? '<span class="chat-tool-pending" title="Running"></span>'
        : (isErr
            ? '<span class="chat-tool-err" title="Failed"><i class="fas fa-xmark"></i></span>'
            : '<span class="chat-tool-done" title="Completed"><i class="fas fa-check"></i></span>');
      const hasBody = !!(argsHtml || resContent);
      const cardKey = `${keyPrefix}:s${sIdx}:tool:${cid || idx}`;
      rows.push(
        `<details class="chat-proc-item chat-tool-card" data-dkey="${escAttr(cardKey)}"${_detailsOpenAttr(cardKey, false)}>` +
          `<summary class="chat-tool-sum">` +
            `<i class="fas fa-chevron-right chat-disclosure-caret"></i>` +
            `<i class="${_toolIconClass(name)} chat-tool-ic"></i>` +
            `<span class="chat-tool-name">${esc(name)}</span>` +
            (argSummary ? `<span class="chat-tool-arg">${esc(argSummary)}</span>` : '') +
            statusBadge +
          `</summary>` +
          (hasBody ? (
            `<div class="chat-tool-body">` +
              (argsHtml ? `<div class="chat-tool-sec">${argsHtml}</div>` : '') +
              (resContent ? `<div class="chat-tool-sec"><pre class="chat-tool-pre">${esc(resContent)}</pre></div>` : '') +
            `</div>`
          ) : '') +
        `</details>`
      );
    });

    // Only render truly orphan tool_results whose tool_call_id was never matched by any step
    trs.forEach((tr, idx) => {
      if (localMatchedIdx.has(idx)) return;
      const tid = tr && typeof tr === 'object' ? tr.tool_call_id : '';
      if (tid && consumedGlobalIds.has(tid)) return;
      totalTools += 1;
      const isObj = tr && typeof tr === 'object';
      const name = (isObj && (tr.name || tr.tool_name)) || `tool_${idx + 1}`;
      const resContent = formatReadableValue(isObj && tr.content !== undefined ? tr.content : tr, 0);
      const firstLine = resContent.split(/\r?\n/).map((l) => l.trim()).find(Boolean) || '';
      const snippet = firstLine.length > 64 ? `${firstLine.slice(0, 63)}…` : firstLine;
      const isErr = _isToolResultError(tr, resContent);
      const statusBadge = isErr
        ? `<span class="chat-tool-err" title="Failed"><i class="fas fa-xmark"></i></span>`
        : `<span class="chat-tool-done" title="Completed"><i class="fas fa-check"></i></span>`;
      const cardKey = `${keyPrefix}:s${sIdx}:res:${tid || idx}`;
      rows.push(
        `<details class="chat-proc-item chat-tool-card" data-dkey="${escAttr(cardKey)}"${_detailsOpenAttr(cardKey, false)}>` +
          `<summary class="chat-tool-sum">` +
            `<i class="fas fa-chevron-right chat-disclosure-caret"></i>` +
            `<i class="${_toolIconClass(name)} chat-tool-ic"></i>` +
            `<span class="chat-tool-name">${esc(name)}</span>` +
            (snippet ? `<span class="chat-tool-arg">${esc(snippet)}</span>` : '') +
            statusBadge +
          `</summary>` +
          (resContent ? `<div class="chat-tool-body"><div class="chat-tool-sec"><pre class="chat-tool-pre">${esc(resContent)}</pre></div></div>` : '') +
        `</details>`
      );
    });
  });

  if (!rows.length) return '';

  let headerText = '';
  if (isStreaming) {
    if (activeToolLabel && !liveContent) {
      headerText = `执行 ${activeToolLabel}`;
    } else if (latestThinkingLine) {
      headerText = latestThinkingLine;
    } else if (totalTools > 0) {
      headerText = `已调用 ${totalTools} 个工具`;
    } else {
      headerText = '思考中';
    }
  } else {
    if (totalTools > 0) {
      headerText = `已调用 ${totalTools} 个工具`;
    } else {
      headerText = firstThinkingLine || '已思考';
    }
  }

  const procKey = `${keyPrefix}:process`;
  const defaultOpen = isStreaming && !liveContent;
  return (
    `<details class="chat-process-box" data-dkey="${escAttr(procKey)}"${_detailsOpenAttr(procKey, defaultOpen)}>` +
      `<summary class="chat-process-sum">` +
        `<i class="fas fa-chevron-right chat-disclosure-caret"></i>` +
        `<i class="fas fa-sparkles chat-process-ic"></i>` +
        `<span class="chat-process-title">${esc(headerText)}</span>` +
        (isStreaming && !liveContent ? '<span class="chat-tool-pending" title="Running"></span>' : '') +
      `</summary>` +
      `<div class="chat-process-rail">${rows.join('')}</div>` +
    `</details>`
  );
}

function buildStreamingChatInnerHtml() {
  const sc = S.streamingChat;
  const liveDisp = sc && sc.display && typeof sc.display === 'object' ? (sc.display.message || sc.display) : null;
  const dispSteps = (liveDisp && Array.isArray(liveDisp.steps) && liveDisp.steps.length) ? liveDisp.steps : null;
  const curReason = (sc && sc.reasoning) ? String(sc.reasoning) : '';
  const curTcs = (sc && Array.isArray(sc.toolCalls)) ? sc.toolCalls : [];
  const curTrs = (sc && Array.isArray(sc.toolResults)) ? sc.toolResults : [];
  const liveContent = (sc && sc.content) || (liveDisp && liveDisp.content ? String(liveDisp.content) : '');

  let renderSteps = [];
  if (dispSteps) {
    renderSteps = dispSteps.slice();
    const lastStep = renderSteps[renderSteps.length - 1] || {};
    const lastReas = lastStep.reasoning ? String(lastStep.reasoning).trim() : '';
    const seenTcIds = new Set();
    renderSteps.forEach((s) => {
      if (s && Array.isArray(s.tool_calls)) {
        s.tool_calls.forEach((tc) => { if (tc && (tc.id || tc.tool_call_id)) seenTcIds.add(tc.id || tc.tool_call_id); });
      }
    });
    const unseenTcs = curTcs.filter((tc) => {
      const cid = tc && (tc.id || tc.tool_call_id);
      return !cid || !seenTcIds.has(cid);
    });
    const hasNewReason = curReason.trim() !== '' && (!lastReas || (!lastReas.includes(curReason.trim()) && curReason.trim() !== lastReas));
    if (hasNewReason || unseenTcs.length) {
      const liveStep = {};
      if (hasNewReason) liveStep.reasoning = curReason;
      if (unseenTcs.length) liveStep.tool_calls = unseenTcs;
      if (curTrs.length) liveStep.tool_results = curTrs;
      renderSteps.push(liveStep);
    }
  } else {
    renderSteps = (sc && Array.isArray(sc.steps)) ? sc.steps.slice() : [];
    if (curReason || curTcs.length || curTrs.length) {
      const liveStep = {};
      if (curReason) liveStep.reasoning = curReason;
      if (curTcs.length) liveStep.tool_calls = curTcs;
      if (curTrs.length) liveStep.tool_results = curTrs;
      renderSteps.push(liveStep);
    }
  }

  const liveParts = [];
  const procHtml = renderProcessTimelineHtml(renderSteps, {
    keyPrefix: 'stream',
    isStreaming: true,
    liveContent: Boolean(liveContent),
  });
  if (procHtml) liveParts.push(procHtml);

  if (liveContent) {
    const body = (S.chatMd && typeof renderMarkdown === 'function')
      ? renderMarkdown(liveContent)
      : `<pre class="output-preview">${esc(liveContent)}</pre>`;
    liveParts.push(`<div class="chat-stream-live">${body}<span class="chat-stream-cursor" aria-hidden="true"></span></div>`);
  } else {
    liveParts.push(`<div class="chat-typing"><span class="chat-dot"></span><span class="chat-dot"></span><span class="chat-dot"></span></div>`);
  }
  return liveParts.join('');
}

function _syncChatBottomSpacer() {
  const sc = document.getElementById('chatScroll');
  const col = document.getElementById('chatColumn');
  if (!sc || !col) return;
  let spacer = col.querySelector('.chat-bottom-spacer');
  const userRows = col.querySelectorAll('.chat-row.user');
  if (!userRows.length) {
    if (spacer) spacer.remove();
    return;
  }
  if (!spacer) {
    spacer = document.createElement('div');
    spacer.className = 'chat-bottom-spacer';
    col.appendChild(spacer);
  }
  const lastUser = userRows[userRows.length - 1];
  const lastContentEl = spacer.previousElementSibling;
  if (!lastContentEl) {
    spacer.style.height = '0px';
    return;
  }
  const tailBottom = lastContentEl.offsetTop + lastContentEl.offsetHeight;
  const tailHeight = Math.max(0, tailBottom - lastUser.offsetTop);
  const needed = Math.max(24, sc.clientHeight - tailHeight - 72);
  spacer.style.height = `${Math.round(needed)}px`;
}

if (typeof window !== 'undefined' && !window._chatSpacerResizeBound) {
  window._chatSpacerResizeBound = true;
  window.addEventListener('resize', () => {
    if (typeof _syncChatBottomSpacer === 'function') _syncChatBottomSpacer();
  });
}

let _lastStreamInnerHtml = '';
function _updateDefaultStreamingChatDom() {
  if (!S.isRunning) return;
  const row = document.getElementById('chatStreamRow');
  if (!row) {
    _lastStreamInnerHtml = '';
    renderChat();
    return;
  }
  const sc = document.getElementById('chatScroll');
  const prevTop = sc ? sc.scrollTop : 0;
  const wasNearBottom = !sc || (sc.scrollHeight - sc.scrollTop - sc.clientHeight < 64);
  const bodyEl = row.querySelector('.chat-assistant-body');
  if (bodyEl) {
    const nextHtml = buildStreamingChatInnerHtml();
    if (nextHtml === _lastStreamInnerHtml) return;
    const prevRail = bodyEl.querySelector('.chat-process-rail');
    const prevRailTop = prevRail ? prevRail.scrollTop : 0;
    const railWasNearBottom = !prevRail || (prevRail.scrollHeight - prevRail.scrollTop - prevRail.clientHeight < 28);
    _captureDetailsState(bodyEl);
    bodyEl.innerHTML = nextHtml;
    _lastStreamInnerHtml = nextHtml;
    _restoreDetailsState(bodyEl);
    const nextRail = bodyEl.querySelector('.chat-process-rail');
    if (nextRail) {
      if (railWasNearBottom) nextRail.scrollTop = nextRail.scrollHeight;
      else nextRail.scrollTop = prevRailTop;
    }
  } else {
    _lastStreamInnerHtml = '';
    renderChat();
    return;
  }
  _syncChatBottomSpacer();
  if (sc) {
    if (wasNearBottom) sc.scrollTop = sc.scrollHeight;
    else sc.scrollTop = prevTop;
  }
}

function _renderDefaultChatDom() {
  ensureChatState();
  const col = document.getElementById('chatColumn');
  if (!col) return;
  const sess = getActiveChatSession();

  const chatMain = document.getElementById('chatMain');
  if (chatMain) chatMain.classList.toggle('has-messages', sess.messages.length > 0 || S.isRunning);

  if (!sess.messages.length && !S.isRunning) {
    const title = (S.manifest && S.manifest.name) || S.bundleRootName || 'AgenArc';
    const desc = (S.manifest && S.manifest.description) || '';
    col.innerHTML = `<div class="chat-empty-state"><div class="chat-empty-title" data-text="${escAttr(title)}">${esc(title)}</div>${desc ? `<div class="chat-empty-desc">${esc(desc)}</div>` : ''}</div>`;
    return;
  }

  let html = sess.messages.map((m, idx) => {
    if (m.role === 'user') {
      const attHtml = (Array.isArray(m.attachments) && m.attachments.length)
        ? `<div class="chat-user-attachments">${m.attachments.map((a) => {
            const p = typeof a === 'string' ? a : (a.path || a.name || 'file');
            const lbl = typeof a === 'string' ? p.split(/[\\/]/).pop() : (a.name || p);
            const isImg = typeof a === 'object' && a.mimeType && a.mimeType.startsWith('image/');
            return `<span class="chat-user-att-pill" title="${escAttr(p)}"><i class="fas ${isImg ? 'fa-image' : 'fa-file'}"></i><span>${esc(lbl)}</span></span>`;
          }).join('')}</div>`
        : '';
      const textHtml = m.content ? esc(m.content).replace(/\n/g, '<br>') : '';
      return `<div class="chat-row user"><div class="chat-user-bubble">${attHtml}${textHtml}</div></div>`;
    }
    if (m.role === 'error') {
      return `<div class="chat-row assistant">
        <div class="chat-assistant-body">
          <div class="chat-error-card" role="alert">
            <i class="fas fa-circle-exclamation chat-error-icon"></i>
            <div class="chat-error-text">${esc(m.content)}</div>
          </div>
        </div>
      </div>`;
    }
    const disp = m.display && typeof m.display === 'object' ? (m.display.message || m.display) : null;
    const parts = [];

    if (disp && disp.sender) {
      parts.push(`<div class="chat-sender-pill">${esc(disp.sender)}</div>`);
    }

    const msgSteps = (disp && Array.isArray(disp.steps) && disp.steps.length)
      ? disp.steps
      : (Array.isArray(m.steps) ? m.steps : []);
    if (msgSteps.length) {
      const procHtml = renderProcessTimelineHtml(msgSteps, {
        keyPrefix: `msg:${idx}`,
        isStreaming: false,
        liveContent: Boolean(m.content),
      });
      if (procHtml) parts.push(procHtml);
    }

    if (m.content) {
      const body = (S.chatMd && typeof renderMarkdown === 'function')
        ? renderMarkdown(m.content)
        : `<pre class="output-preview">${esc(m.content)}</pre>`;
      parts.push(body);
    }

    if (disp && Array.isArray(disp.errors) && disp.errors.length) {
      const errHtml = disp.errors.map((e) => {
        const lbl = e.label || e.node_id || 'Error';
        const msg = e.message || String(e);
        return `<div class="chat-error-card" role="alert"><i class="fas fa-circle-exclamation chat-error-icon"></i><div class="chat-error-text">[${esc(lbl)}] ${esc(msg)}</div></div>`;
      }).join('');
      parts.push(`<div class="chat-errors-stack">${errHtml}</div>`);
    }

    if (disp && Array.isArray(disp.attachments) && disp.attachments.length) {
      const attHtml = disp.attachments.map((a) => {
        const label = (typeof a === 'string') ? a : (a.name || a.path || a.url || 'attachment');
        const href = (typeof a === 'object' && a.url) ? a.url : '';
        return href
          ? `<a class="chat-chip" href="${escAttr(href)}" target="_blank" rel="noopener noreferrer"><i class="fas fa-paperclip"></i><span>${esc(label)}</span></a>`
          : `<span class="chat-chip"><i class="fas fa-paperclip"></i><span>${esc(label)}</span></span>`;
      }).join('');
      parts.push(`<div class="chat-chips-row">${attHtml}</div>`);
    }

    if (disp && Array.isArray(disp.sources) && disp.sources.length) {
      const srcHtml = disp.sources.map((s) => {
        const title = (typeof s === 'string') ? s : (s.title || s.url || 'source');
        const url = (typeof s === 'object' && s.url) ? s.url : '';
        return url
          ? `<a class="chat-chip" href="${escAttr(url)}" target="_blank" rel="noopener noreferrer"><i class="fas fa-link"></i><span>${esc(title)}</span></a>`
          : `<span class="chat-chip"><i class="fas fa-link"></i><span>${esc(title)}</span></span>`;
      }).join('');
      parts.push(`<div class="chat-chips-row">${srcHtml}</div>`);
    }

    if (disp && Array.isArray(disp.suggestions) && disp.suggestions.length && idx === sess.messages.length - 1) {
      const sugHtml = disp.suggestions.map((sg) =>
        `<button type="button" class="chat-suggestion-chip" onclick="sendChatSuggestion(${escAttr(JSON.stringify(sg))})">${esc(sg)}</button>`
      ).join('');
      parts.push(`<div class="chat-chips-row">${sugHtml}</div>`);
    }

    const usageBits = [];
    if (disp && disp.usage) {
      if (disp.usage.model) usageBits.push(esc(disp.usage.model));
      if (disp.usage.total_tokens) usageBits.push(`${disp.usage.total_tokens} tok`);
    }
    if (m.durationMs) usageBits.push(`${Math.round(m.durationMs)}ms`);

    return `<div class="chat-row assistant">
      <div class="chat-assistant-body">
        ${parts.join('')}
        <div class="chat-msg-actions">
          <button type="button" class="chat-act-btn" data-idx="${idx}" onclick="copyChatMessage(this.dataset.idx)"><i class="far fa-copy"></i> Copy</button>
          ${usageBits.length ? `<span class="chat-usage-meta">${usageBits.join('  ')}</span>` : ''}
        </div>
      </div>
    </div>`;
  }).join('');

  if (S.isRunning) {
    html += `<div id="chatStreamRow" class="chat-row assistant streaming"><div class="chat-assistant-body">${buildStreamingChatInnerHtml()}</div></div>`;
  }

  const sc = document.getElementById('chatScroll');
  const prevTop = sc ? sc.scrollTop : 0;
  const wasNearBottom = !sc || (sc.scrollHeight - sc.scrollTop - sc.clientHeight < 64);
  _captureDetailsState(col);
  col.innerHTML = html;
  _restoreDetailsState(col);
  _syncChatBottomSpacer();
  if (sc) {
    if (wasNearBottom) sc.scrollTop = sc.scrollHeight;
    else sc.scrollTop = prevTop;
  }
}

function copyChatMessage(idx) {
  const m = getActiveChatSession().messages[Number(idx)];
  if (m) copyText(m.content, 'Copied');
}

function _formatFileSize(bytes) {
  const n = Number(bytes) || 0;
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / (1024 * 1024)).toFixed(1)} MB`;
}

function _readFileAsDataUrl(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result || ''));
    reader.onerror = () => reject(reader.error || new Error('Failed to read file'));
    reader.readAsDataURL(file);
  });
}

function renderChatAttachTray() {
  const tray = document.getElementById('chatAttachTray');
  if (!tray) return;
  const list = Array.isArray(S.chatAttachments) ? S.chatAttachments : [];
  if (!list.length) {
    tray.style.display = 'none';
    tray.innerHTML = '';
    onChatInput(document.getElementById('chatInp'));
    return;
  }
  tray.style.display = 'flex';
  tray.innerHTML = list.map((att) => {
    const cls = `chat-attach-chip${att.uploading ? ' is-uploading' : ''}${att.error ? ' is-error' : ''}`;
    const thumb = att.previewUrl
      ? `<img class="chat-attach-thumb" src="${escAttr(att.previewUrl)}" alt="${escAttr(att.name)}">`
      : `<span class="chat-attach-ic"><i class="fas fa-file"></i></span>`;
    const sub = att.error ? '上传失败' : (att.uploading ? '上传中...' : _formatFileSize(att.size));
    return `<div class="${cls}" title="${escAttr(att.uploadedPath || att.name)}">
      ${thumb}
      <div class="chat-attach-meta">
        <span class="chat-attach-name">${esc(att.name)}</span>
        <span class="chat-attach-size">${esc(sub)}</span>
      </div>
      <button type="button" class="chat-attach-remove" onclick="removeChatAttachment('${escAttr(att.id)}')" title="移除"><i class="fas fa-xmark"></i></button>
    </div>`;
  }).join('');
  onChatInput(document.getElementById('chatInp'));
}

function removeChatAttachment(attId) {
  if (!Array.isArray(S.chatAttachments)) return;
  const idx = S.chatAttachments.findIndex((a) => a.id === attId);
  if (idx >= 0) {
    const [removed] = S.chatAttachments.splice(idx, 1);
    if (removed && removed.previewUrl) {
      try { URL.revokeObjectURL(removed.previewUrl); } catch (_) {}
    }
  }
  renderChatAttachTray();
}

async function addChatAttachments(fileList) {
  if (!fileList || !fileList.length) return;
  if (!Array.isArray(S.chatAttachments)) S.chatAttachments = [];
  const files = Array.from(fileList);

  for (const file of files) {
    const id = `att_${Date.now()}_${Math.random().toString(36).slice(2, 7)}`;
    let name = file.name || '';
    if (!name) {
      const ext = (file.type && file.type.includes('/')) ? file.type.split('/')[1].replace(/[^a-z0-9]/gi, '') : 'bin';
      name = `pasted-${new Date().toTimeString().slice(0, 8).replace(/:/g, '')}.${ext || 'bin'}`;
    }
    const isImg = Boolean(file.type && file.type.startsWith('image/'));
    const nativePath = (typeof file.path === 'string' && file.path.trim()) ? file.path.trim() : null;
    const entry = {
      id,
      name,
      mimeType: file.type || 'application/octet-stream',
      size: file.size || 0,
      previewUrl: isImg ? URL.createObjectURL(file) : null,
      uploadedPath: nativePath,
      uploading: !nativePath,
      error: null,
    };
    S.chatAttachments.push(entry);
    renderChatAttachTray();

    if (nativePath) continue;

    (async () => {
      try {
        const dataUrl = await _readFileAsDataUrl(file);
        if (S.apiOnline && typeof api === 'function') {
          const res = await api('POST', '/api/chat/upload', {
            sessionId: S.activeSessionId || 'default',
            filename: name,
            mimeType: entry.mimeType,
            contentBase64: dataUrl,
          });
          if (res && res.ok && res.path) {
            entry.uploadedPath = res.path;
          } else if (res && res.error) {
            entry.error = res.error;
          }
        }
      } catch (err) {
        entry.error = String(err && err.message ? err.message : err);
      } finally {
        entry.uploading = false;
        renderChatAttachTray();
      }
    })();
  }
}

function handleChatFileInput(inputEl) {
  if (!inputEl || !inputEl.files || !inputEl.files.length) return;
  addChatAttachments(inputEl.files);
  inputEl.value = '';
}

function onChatPaste(e) {
  const cd = e && e.clipboardData;
  if (!cd) return;
  const files = [];
  if (cd.items && cd.items.length) {
    for (const item of Array.from(cd.items)) {
      if (item.kind === 'file') {
        const f = item.getAsFile();
        if (f) files.push(f);
      }
    }
  } else if (cd.files && cd.files.length) {
    files.push(...Array.from(cd.files));
  }
  if (files.length) {
    e.preventDefault();
    addChatAttachments(files);
  }
}

function initChatDropzone() {
  const main = document.getElementById('chatMain');
  const overlay = document.getElementById('chatDropOverlay');
  if (!main || main._dropzoneReady) return;
  main._dropzoneReady = true;
  let dragDepth = 0;

  const hasFiles = (e) => {
    const dt = e && e.dataTransfer;
    if (!dt) return false;
    const types = Array.from(dt.types || []);
    if (types.includes('text/agenarc-node')) return false;
    return types.includes('Files');
  };

  main.addEventListener('dragenter', (e) => {
    if (!hasFiles(e)) return;
    e.preventDefault();
    dragDepth += 1;
    if (overlay) overlay.style.display = 'flex';
  });

  main.addEventListener('dragover', (e) => {
    if (!hasFiles(e)) return;
    e.preventDefault();
    if (e.dataTransfer) e.dataTransfer.dropEffect = 'copy';
  });

  main.addEventListener('dragleave', (e) => {
    if (!hasFiles(e)) return;
    e.preventDefault();
    dragDepth = Math.max(0, dragDepth - 1);
    if (dragDepth === 0 && overlay) overlay.style.display = 'none';
  });

  main.addEventListener('drop', (e) => {
    if (!hasFiles(e)) return;
    e.preventDefault();
    dragDepth = 0;
    if (overlay) overlay.style.display = 'none';
    const dt = e.dataTransfer;
    if (!dt) return;
    const files = [];
    let skippedDir = false;
    if (dt.items && dt.items.length) {
      for (const it of Array.from(dt.items)) {
        if (it.kind !== 'file') continue;
        const entry = typeof it.webkitGetAsEntry === 'function' ? it.webkitGetAsEntry() : null;
        if (entry && entry.isDirectory) {
          skippedDir = true;
          continue;
        }
        const f = it.getAsFile();
        if (f) files.push(f);
      }
    } else if (dt.files && dt.files.length) {
      files.push(...Array.from(dt.files));
    }
    if (skippedDir && typeof toast === 'function') {
      toast('不支持直接拖入文件夹，请拖入具体文件或直接粘贴路径', 'warn');
    }
    if (files.length) {
      addChatAttachments(files);
    }
  });
}

function onChatInput(ta) {
  if (!ta) return;
  ta.style.height = 'auto';
  ta.style.height = `${Math.min(150, ta.scrollHeight)}px`;
  const btn = document.getElementById('btnChatSend');
  const hasAtts = Array.isArray(S.chatAttachments) && S.chatAttachments.length > 0;
  const anyUploading = hasAtts && S.chatAttachments.some((a) => a.uploading);
  if (btn) btn.disabled = (!ta.value.trim() && !hasAtts) || S.isRunning || anyUploading;
}

function onChatKey(e) {
  if (e.key === 'Enter' && !e.shiftKey) {
    e.preventDefault();
    sendChatMessage();
  }
}

async function sendChatMessage() {
  const inp = document.getElementById('chatInp');
  if (!inp || S.isRunning) return;
  const raw = inp.value.trim();
  const atts = Array.isArray(S.chatAttachments) ? S.chatAttachments.slice() : [];
  if (!raw && !atts.length) return;
  if (atts.some((a) => a.uploading)) return;

  inp.value = '';
  S.chatAttachments = [];
  renderChatAttachTray();
  onChatInput(inp);

  const attPaths = atts.map((a) => a.uploadedPath || a.name).filter(Boolean);
  const attUi = atts.map((a) => ({
    name: a.name,
    mimeType: a.mimeType,
    path: a.uploadedPath || a.name,
  }));

  const sess = getActiveChatSession();
  const displayText = raw || attPaths[0] || '';
  sess.messages.push({ role: 'user', content: raw, attachments: attUi });
  if (sess.isNew) {
    sess.isNew = false;
    sess.title = displayText.slice(0, 20) + (displayText.length > 20 ? '…' : '');
    renderChatSessions();
  }
  renderChat();

  let composedText = raw;
  if (attPaths.length) {
    const pathBlock = attPaths.join('\n');
    composedText = raw ? `${raw}\n${pathBlock}` : pathBlock;
  }

  S.lastPayloadText = composedText;
  let payload;
  if (!attPaths.length && raw.startsWith('{')) {
    try { payload = JSON.parse(raw); } catch (_) { payload = { payload: composedText }; }
  } else {
    payload = { payload: composedText };
  }
  if (attPaths.length) {
    payload.attachments = attPaths;
  }
  await executeWithPayload(payload, { sessionId: S.activeSessionId });
}

// ─── Graph Left Drawer: Nodes & Files ───
function renderPalette(query = '') {
  const panel = document.getElementById('nodesPanel');
  if (!panel) return;
  const q = query.trim().toLowerCase();
  let html = '';
  let totalShown = 0;

  const categories = CATEGORY_META.slice();
  const knownCats = new Set(categories.map(([cat]) => cat));
  Object.values(TYPES).forEach((info) => {
    if (info && info.category && !knownCats.has(info.category)) {
      knownCats.add(info.category);
      categories.push([info.category, 'fa-cube']);
    }
  });

  categories.forEach(([cat, icon]) => {
    const entries = Object.entries(TYPES).filter(([type, info]) => {
      if (info.category !== cat) return false;
      if (!q) return true;
      return (
        type.toLowerCase().includes(q) ||
        info.bd.toLowerCase().includes(q) ||
        (info.desc && info.desc.toLowerCase().includes(q))
      );
    });
    if (!entries.length) return;
    totalShown += entries.length;
    html += `<div class="palette-cat"><div class="palette-cat-title"><i class="fas ${icon}" style="font-size:9px;"></i> ${esc(cat)}</div>`;
    entries.forEach(([type, info]) => {
      html += `
        <div class="palette-item" draggable="true" data-node-type="${escAttr(type)}"
          onclick="addNode('${escAttr(type)}')"
          ondragstart="event.dataTransfer.setData('text/agenarc-node','${escAttr(type)}')">
          <span class="palette-icon-badge" style="color:${info.cl};background:color-mix(in srgb, ${info.cl} 15%, transparent);"><i class="${info.ic}"></i></span>
          <div class="palette-item-meta">
            <div class="palette-item-name">${esc(type)}</div>
            <div class="palette-item-desc" title="${escAttr(info.desc || '')}">${esc(info.desc || '')}</div>
          </div>
        </div>`;
    });
    html += `</div>`;
  });

  if (!totalShown) {
    html = `<div class="text-center py-6 text-[11px]" style="color:var(--text-dim);">No matches</div>`;
  }
  panel.innerHTML = html;
}

function switchLeftTab(tab) {
  const drawer = document.getElementById('leftDrawer');
  if (S.leftTab === tab && drawer && !drawer.classList.contains('collapsed')) {
    toggleLeftDrawer();
    return;
  }
  S.leftTab = tab;
  if (drawer) drawer.classList.remove('collapsed');
  const nb = document.getElementById('tabNodesBtn');
  const fb = document.getElementById('tabFilesBtn');
  const np = document.getElementById('nodesWrap');
  const fp = document.getElementById('filesWrap');
  const title = document.getElementById('leftDrawerTitle');
  if (nb) nb.classList.toggle('active', tab === 'nodes');
  if (fb) fb.classList.toggle('active', tab === 'files');
  if (np) np.style.display = tab === 'nodes' ? 'flex' : 'none';
  if (fp) fp.style.display = tab === 'files' ? 'flex' : 'none';
  if (title) title.textContent = tab === 'nodes' ? 'Nodes' : 'Files';
  if (tab === 'files') fetchFileTree();
}

function toggleLeftDrawer() {
  const drawer = document.getElementById('leftDrawer');
  if (!drawer) return;
  const collapsed = drawer.classList.toggle('collapsed');
  const nb = document.getElementById('tabNodesBtn');
  const fb = document.getElementById('tabFilesBtn');
  if (collapsed) {
    if (nb) nb.classList.remove('active');
    if (fb) fb.classList.remove('active');
  } else {
    if (nb) nb.classList.toggle('active', S.leftTab === 'nodes');
    if (fb) fb.classList.toggle('active', S.leftTab === 'files');
  }
}

function toggleRightInspector() {
  const rp = document.getElementById('rightPanel');
  const res = document.getElementById('rightResizer');
  const btn = document.getElementById('btnToggleInspector');
  if (!rp) return;
  const collapsed = rp.classList.toggle('collapsed');
  if (res) res.style.display = collapsed ? 'none' : 'block';
  if (btn) btn.classList.toggle('active', !collapsed);
}

function setupRightResizer() {
  const res = document.getElementById('rightResizer');
  const rp = document.getElementById('rightPanel');
  if (!res || !rp) return;
  let active = false, startX = 0, startW = 320;
  res.addEventListener('mousedown', (e) => {
    active = true; startX = e.clientX; startW = rp.offsetWidth;
    document.body.style.cursor = 'ew-resize';
    e.preventDefault();
  });
  document.addEventListener('mousemove', (e) => {
    if (!active) return;
    rp.style.width = `${Math.max(240, Math.min(540, startW + (startX - e.clientX)))}px`;
  });
  document.addEventListener('mouseup', () => {
    if (active) { active = false; document.body.style.cursor = ''; }
  });
}

async function fetchFileTree(force = false) {
  if (S.fileTreeData && !force) {
    renderFileTree(S.fileTreeData);
    return;
  }
  const root = document.getElementById('fileTreeRoot');
  if (!root) return;
  root.innerHTML = '<div class="flex justify-center py-4 text-[11px]" style="color:var(--text-dim);"><i class="fas fa-spinner fa-spin mr-2"></i>Loading...</div>';
  try {
    const data = await api('GET', '/api/bundle/tree');
    S.fileTreeData = data;
    if (!S.bundleRootName) S.bundleRootName = data.root || 'bundle';
    renderFileTree(data);
    renderBreadcrumb();
  } catch (e) {
    root.innerHTML = '<div class="flex justify-center py-4 text-[11px]" style="color:var(--red);">Failed to load files</div>';
  }
}

function refreshFileTree() { fetchFileTree(true); }

const _ftOpenDirs = new Set();
let _ftAllExpanded = false;

function _collectDirPaths(items, out = []) {
  (items || []).forEach((item) => {
    if (item.type === 'dir') {
      out.push(item.path);
      if (item.children) _collectDirPaths(item.children, out);
    }
  });
  return out;
}

function toggleAllFileDirs() {
  if (!S.fileTreeData || !S.fileTreeData.tree) return;
  const allDirs = _collectDirPaths(S.fileTreeData.tree);
  _ftAllExpanded = !_ftAllExpanded;
  _ftOpenDirs.clear();
  if (_ftAllExpanded) allDirs.forEach((p) => _ftOpenDirs.add(p));
  const ic = document.getElementById('ftToggleAllIcon');
  if (ic) ic.className = _ftAllExpanded ? 'fas fa-angles-up' : 'fas fa-angles-down';
  renderFileTree(S.fileTreeData);
}

function renderFileTree(data) {
  const root = document.getElementById('fileTreeRoot');
  if (!root) return;
  if (!data || !data.tree || !data.tree.length) {
    root.innerHTML = '<div class="files-empty">No files</div>';
    return;
  }
  const filter = (document.getElementById('fileSearchInput')?.value || '').trim().toLowerCase();
  const rootName = data.root || 'bundle';
  const itemsHtml = renderTreeItems(data.tree, 0, filter);
  root.innerHTML = `<div class="files-root-hdr">
      <i class="fas fa-cube"></i>
      <span class="files-root-name">${esc(rootName)}</span>
      <span class="files-root-cnt">${data.tree.length}</span>
    </div>
    <div class="file-tree">${itemsHtml || '<div class="files-empty">No matching files</div>'}</div>`;
}

function treeItemMatches(item, filter) {
  if (!filter) return true;
  if (item.name.toLowerCase().includes(filter) || item.path.toLowerCase().includes(filter)) return true;
  if (item.type === 'dir' && Array.isArray(item.children)) {
    return item.children.some((c) => treeItemMatches(c, filter));
  }
  return false;
}

function renderTreeItems(items, depth, filter) {
  let h = '';
  const sorted = [...items].sort((a, b) => {
    if (a.type !== b.type) return a.type === 'dir' ? -1 : 1;
    return a.name.localeCompare(b.name);
  });
  sorted.forEach((item) => {
    if (!treeItemMatches(item, filter)) return;
    if (item.type === 'dir') {
      const isAgrc = item.name.endsWith('.agrc');
      const isOpen = Boolean(filter) || _ftOpenDirs.has(item.path);
      const openCls = isOpen ? ' open' : '';
      const expCls = isOpen ? ' expanded' : '';
      const cnt = Array.isArray(item.children) ? item.children.length : 0;
      const folderIcon = isAgrc
        ? '<i class="fas fa-diagram-project" style="color:var(--cyan);"></i>'
        : `<i class="fas ${isOpen ? 'fa-folder-open' : 'fa-folder'}" style="color:var(--orange);"></i>`;
      const openBtn = isAgrc
        ? `<button type="button" class="ft-open-sub" title="Open SubGraph" onclick="event.stopPropagation();loadSubGraph('${escAttr(item.path)}')">Open</button>`
        : `<span class="ft-dir-cnt">${cnt}</span>`;
      const ondbl = isAgrc ? ` ondblclick="loadSubGraph('${escAttr(item.path)}')"` : '';
      h += `<div class="ft-branch">
        <div class="file-tree-item is-dir" data-dpath="${escAttr(item.path)}" onclick="toggleTreeItem(this)"${ondbl}>
          <span class="file-tree-toggle${expCls}"><i class="fas fa-chevron-right"></i></span>
          <span class="file-tree-icon">${folderIcon}</span>
          <span class="file-tree-name dir">${esc(item.name)}</span>
          ${openBtn}
        </div>
        <div class="file-tree-children${openCls}">${item.children && item.children.length ? renderTreeItems(item.children, depth + 1, filter) : ''}</div>
      </div>`;
    } else {
      const isAct = S.currentFilePath === item.path ? ' active' : '';
      h += `<div class="file-tree-item${isAct}" data-fpath="${escAttr(item.path)}" onclick="openFileEditor('${escAttr(item.path)}')">
        <span class="file-tree-toggle is-leaf"></span>
        <span class="file-tree-icon">${fileIcon(item.name)}</span>
        <span class="file-tree-name file">${esc(item.name)}</span>
      </div>`;
    }
  });
  return h;
}

function fileIcon(name) {
  const ext = name.split('.').pop().toLowerCase();
  const icons = {
    js: '<i class="fab fa-js" style="color:var(--orange);"></i>',
    ts: '<i class="fas fa-code" style="color:var(--blue);"></i>',
    json: '<i class="fas fa-brackets-curly" style="color:var(--cyan);"></i>',
    pt: '<i class="fas fa-wand-magic-sparkles" style="color:var(--purple);"></i>',
    py: '<i class="fab fa-python" style="color:var(--blue);"></i>',
    yaml: '<i class="fas fa-sliders" style="color:var(--purple);"></i>',
    yml: '<i class="fas fa-sliders" style="color:var(--purple);"></i>',
    md: '<i class="fab fa-markdown" style="color:var(--green);"></i>',
    txt: '<i class="fas fa-file-lines" style="color:var(--text-dim);"></i>',
    agrc: '<i class="fas fa-diagram-project" style="color:var(--cyan);"></i>',
  };
  return icons[ext] || '<i class="fas fa-file" style="color:var(--text-dim);"></i>';
}

function toggleTreeItem(el) {
  const dpath = el.dataset.dpath;
  const toggle = el.querySelector('.file-tree-toggle');
  const children = el.nextElementSibling;
  if (children && children.classList.contains('file-tree-children')) {
    const isOpen = children.classList.toggle('open');
    if (dpath) {
      if (isOpen) _ftOpenDirs.add(dpath);
      else _ftOpenDirs.delete(dpath);
    }
    if (toggle) toggle.classList.toggle('expanded', isOpen);
    const icon = el.querySelector('.file-tree-icon i');
    if (icon && (icon.classList.contains('fa-folder') || icon.classList.contains('fa-folder-open'))) {
      icon.className = isOpen ? 'fas fa-folder-open' : 'fas fa-folder';
    }
  }
}

// ─── Full-Stage Context (ctx) Explorer ───
const _ctxCopyStore = new Map();
const _ctxOpenBranches = new Set();

function toggleCtxBranch(rowEl) {
  if (!rowEl) return;
  const targetId = rowEl.dataset.target;
  if (!targetId) return;
  const body = document.getElementById(targetId);
  if (!body) return;
  const opening = body.hidden;
  body.hidden = !opening;
  rowEl.classList.toggle('open', opening);
  if (opening) _ctxOpenBranches.add(targetId);
  else _ctxOpenBranches.delete(targetId);
}

function toggleAllCtxBranches(expand) {
  const root = document.getElementById('contextTreeBody');
  if (!root) return;
  root.querySelectorAll('.ctx-branch-trigger').forEach((row) => {
    const tid = row.dataset.target;
    const body = document.getElementById(tid);
    if (!body) return;
    body.hidden = !expand;
    row.classList.toggle('open', expand);
    if (expand) _ctxOpenBranches.add(tid);
    else _ctxOpenBranches.delete(tid);
  });
}

function copyCtxValue(copyKey, ev) {
  if (ev) ev.stopPropagation();
  if (!_ctxCopyStore.has(copyKey)) return;
  const val = _ctxCopyStore.get(copyKey);
  const txt = typeof val === 'string' ? val : JSON.stringify(val, null, 2);
  copyText(txt, 'Copied');
}

function ctxInlinePreview(v) {
  if (v === null || v === undefined) return 'null';
  if (typeof v === 'string') {
    const flat = v.replace(/\s+/g, ' ').trim();
    return flat.length > 64 ? `"${flat.slice(0, 64)}…"` : `"${flat}"`;
  }
  if (typeof v === 'number' || typeof v === 'boolean') return String(v);
  if (Array.isArray(v)) {
    return v.length ? `[${v.length} items]` : '[]';
  }
  if (typeof v === 'object') {
    const ks = Object.keys(v);
    if (!ks.length) return '{}';
    const shown = ks.slice(0, 4).join(', ');
    return ks.length > 4 ? `{ ${shown}, +${ks.length - 4} }` : `{ ${shown} }`;
  }
  return String(v);
}

function yamlTree(k, v, indent, path) {
  const ek = esc(k);
  const id = `_c${escAttr(path || k).replace(/[^a-z0-9]/gi, '_')}_${indent}`;
  const isArrItem = k.startsWith('- ');
  const keyHtml = isArrItem
    ? `<span class="ctx-t-muted">-</span> <span class="ctx-t-key">${esc(k.slice(2))}</span>`
    : `<span class="ctx-t-key">${ek}</span>`;

  if (v === null || v === undefined) {
    return `<div class="ctx-kv-row">${keyHtml}<span class="ctx-t-sep">:</span><span class="ctx-t-null">null</span></div>`;
  }
  if (typeof v === 'string') {
    const isLong = v.length > 260;
    const shortTxt = isLong ? `${v.slice(0, 260)}…` : v;
    const copyId = `s_${id}`;
    _ctxCopyStore.set(copyId, v);
    if (isLong) {
      return `<div class="ctx-kv-row ctx-kv-expandable" onclick="this.classList.toggle('expanded')">
        <span class="ctx-kv-head">${keyHtml}<span class="ctx-t-sep">:</span></span>
        <span class="ctx-t-str ctx-str-short">"${esc(shortTxt)}"</span>
        <span class="ctx-t-str ctx-str-full">"${esc(v)}"</span>
        <button type="button" class="ctx-row-copy" title="Copy" onclick="copyCtxValue('${copyId}',event)"><i class="far fa-copy"></i></button>
      </div>`;
    }
    return `<div class="ctx-kv-row">${keyHtml}<span class="ctx-t-sep">:</span><span class="ctx-t-str">"${esc(v)}"</span><button type="button" class="ctx-row-copy" title="Copy" onclick="copyCtxValue('${copyId}',event)"><i class="far fa-copy"></i></button></div>`;
  }
  if (typeof v === 'number') {
    return `<div class="ctx-kv-row">${keyHtml}<span class="ctx-t-sep">:</span><span class="ctx-t-num">${v}</span></div>`;
  }
  if (typeof v === 'boolean') {
    return `<div class="ctx-kv-row">${keyHtml}<span class="ctx-t-sep">:</span><span class="ctx-t-bool">${v}</span></div>`;
  }
  if (Array.isArray(v)) {
    if (!v.length) return `<div class="ctx-kv-row">${keyHtml}<span class="ctx-t-sep">:</span><span class="ctx-t-muted">[]</span></div>`;
    const copyId = `a_${id}`;
    _ctxCopyStore.set(copyId, v);
    let inner = '';
    v.forEach((item, idx) => {
      if (typeof item === 'object' && item !== null) {
        Object.keys(item).forEach((k2, i) => {
          inner += yamlTree((i === 0 ? '- ' : '  ') + k2, item[k2], indent + 1, `${path}_${idx}_${k2}`);
        });
      } else {
        inner += yamlTree(`[${idx}]`, item, indent + 1, `${path}_${idx}`);
      }
    });
    const isOpen = _ctxOpenBranches.has(id);
    return `<div class="ctx-branch">
      <div class="ctx-kv-row ctx-branch-trigger${isOpen ? ' open' : ''}" data-target="${id}" onclick="toggleCtxBranch(this)">
        <i class="fas fa-chevron-right ctx-chev"></i>
        ${keyHtml}<span class="ctx-t-sep">:</span>
        <span class="ctx-t-preview">[${v.length}]</span>
        <button type="button" class="ctx-row-copy" title="Copy JSON" onclick="copyCtxValue('${copyId}',event)"><i class="far fa-copy"></i></button>
      </div>
      <div id="${id}" class="ctx-branch-body"${isOpen ? '' : ' hidden'}>${inner}</div>
    </div>`;
  }
  if (typeof v === 'object') {
    const ks = Object.keys(v);
    if (!ks.length) return `<div class="ctx-kv-row">${keyHtml}<span class="ctx-t-sep">:</span><span class="ctx-t-muted">{}</span></div>`;
    const copyId = `o_${id}`;
    _ctxCopyStore.set(copyId, v);
    let inner = '';
    ks.forEach((k2) => { inner += yamlTree(k2, v[k2], indent + 1, `${path}_${k2}`); });
    const isOpen = _ctxOpenBranches.has(id);
    return `<div class="ctx-branch">
      <div class="ctx-kv-row ctx-branch-trigger${isOpen ? ' open' : ''}" data-target="${id}" onclick="toggleCtxBranch(this)">
        <i class="fas fa-chevron-right ctx-chev"></i>
        ${keyHtml}<span class="ctx-t-sep">:</span>
        <span class="ctx-t-preview">${esc(ctxInlinePreview(v))}</span>
        <button type="button" class="ctx-row-copy" title="Copy JSON" onclick="copyCtxValue('${copyId}',event)"><i class="far fa-copy"></i></button>
      </div>
      <div id="${id}" class="ctx-branch-body"${isOpen ? '' : ' hidden'}>${inner}</div>
    </div>`;
  }
  return `<div class="ctx-kv-row">${keyHtml}<span class="ctx-t-sep">:</span><span>${esc(v)}</span></div>`;
}

function fmtYaml(obj, filterQ = '', predictedKeys = null) {
  _ctxCopyStore.clear();
  const q = filterQ.trim().toLowerCase();
  const entries = Object.entries(obj).filter(([k, v]) => {
    if (!q) return true;
    return k.toLowerCase().includes(q) || JSON.stringify(v).toLowerCase().includes(q);
  });
  if (!entries.length) return '';

  const hasExpandable = entries.some(([, v]) => v && typeof v === 'object' && (Array.isArray(v) ? v.length > 0 : Object.keys(v).length > 0));
  const controls = hasExpandable
    ? `<div class="ctx-tree-actions"><button type="button" class="btn btn-sm" onclick="toggleAllCtxBranches(true)">Expand all</button><button type="button" class="btn btn-sm" onclick="toggleAllCtxBranches(false)">Collapse all</button></div>`
    : '';

  const cards = entries.map(([k, v]) => {
    const id = `_root_${escAttr(k).replace(/[^a-z0-9]/gi, '_')}`;
    const copyId = `r_${id}`;
    _ctxCopyStore.set(copyId, v);
    const isExpandable = v && typeof v === 'object' && (Array.isArray(v) ? v.length > 0 : Object.keys(v).length > 0);
    if (!isExpandable) {
      const isPredLeaf = Boolean(predictedKeys && predictedKeys.has(k));
      return `<div class="ctx-node-card"${isPredLeaf ? ' style="opacity:0.78;"' : ''}><div class="ctx-node-hdr ctx-node-leaf">${yamlTree(k, v, 0, k)}</div></div>`;
    }
    let bodyInner = '';
    if (Array.isArray(v)) {
      v.forEach((item, idx) => {
        if (typeof item === 'object' && item !== null) {
          Object.keys(item).forEach((k2, i) => {
            bodyInner += yamlTree((i === 0 ? '- ' : '  ') + k2, item[k2], 1, `${k}_${idx}_${k2}`);
          });
        } else {
          bodyInner += yamlTree(`[${idx}]`, item, 1, `${k}_${idx}`);
        }
      });
    } else {
      Object.keys(v).forEach((k2) => { bodyInner += yamlTree(k2, v[k2], 1, `${k}_${k2}`); });
    }
    const autoOpen = _ctxOpenBranches.has(id) || (entries.length === 1 && _ctxOpenBranches.size === 0);
    const isPred = Boolean(predictedKeys && predictedKeys.has(k));
    return `<div class="ctx-node-card"${isPred ? ' style="opacity:0.78;"' : ''}>
      <div class="ctx-node-hdr ctx-branch-trigger${autoOpen ? ' open' : ''}" data-target="${id}" onclick="toggleCtxBranch(this)">
        <i class="fas fa-chevron-right ctx-chev"></i>
        <span class="ctx-node-key">${esc(k)}</span>
        <span class="ctx-node-preview">${esc(ctxInlinePreview(v))}</span>
        <button type="button" class="ctx-row-copy" title="Copy JSON" onclick="copyCtxValue('${copyId}',event)"><i class="far fa-copy"></i></button>
      </div>
      <div id="${id}" class="ctx-node-body"${autoOpen ? '' : ' hidden'}>${bodyInner}</div>
    </div>`;
  }).join('');

  return `${controls}<div class="ctx-card-stack">${cards}</div>`;
}

function _predTypePlaceholder(typeName) {
  const t = String(typeName || 'any').toLowerCase();
  if (t === 'string') return '';
  if (t === 'number' || t === 'integer' || t === 'float') return 0;
  if (t === 'boolean' || t === 'bool') return false;
  if (t === 'array' || t.startsWith('list')) return [];
  if (t === 'object' || t === 'dict') return {};
  return null;
}

function _buildPredictedNodeOutputSchema(n) {
  const t = typeof normalizeType === 'function' ? normalizeType(n.type) : n.type;
  if (t === 'Destructure' || t === 'Router') return null;
  const ports = typeof outPorts === 'function' ? outPorts(n) : ((TYPES[t] && TYPES[t].out) || []);
  if (!ports || !ports.length) return null;
  const schema = {};
  ports.forEach((p) => {
    const subs = typeof getPortSubfields === 'function' ? getPortSubfields(n, p) : [];
    if (subs && subs.length) {
      const subObj = {};
      subs.forEach((sf) => {
        const nested = (typeof PORT_SUBFIELDS !== 'undefined' && PORT_SUBFIELDS[`${p}.${sf.name}`]) || [];
        if (nested.length) {
          const nestedObj = {};
          nested.forEach((nsf) => { nestedObj[nsf.name] = _predTypePlaceholder(nsf.type); });
          subObj[sf.name] = nestedObj;
        } else {
          subObj[sf.name] = _predTypePlaceholder(sf.type);
        }
      });
      schema[p] = subObj;
    } else {
      const portMeta = (TYPES[t] && Array.isArray(TYPES[t].outputs))
        ? TYPES[t].outputs.find((op) => op && op.name === p)
        : null;
      schema[p] = _predTypePlaceholder(portMeta && portMeta.type);
    }
  });
  return Object.keys(schema).length ? schema : null;
}

function predictLocalCtxSchema() {
  const mounts = { '/': {} };
  const record = (mount, rawKey, nodeId, nodeType, mode, hintType = 'any') => {
    const key = String(rawKey || '').trim();
    if (!key) return;
    const rootKey = key.split(/[.[]/)[0] || key;
    if (!mounts[mount]) mounts[mount] = {};
    let entry = mounts[mount][rootKey];
    if (!entry) {
      entry = { type: hintType, modes: [], nodes: [], paths: [] };
      mounts[mount][rootKey] = entry;
    } else if (entry.type === 'any' && hintType !== 'any') {
      entry.type = hintType;
    }
    if (mode && !entry.modes.includes(mode)) entry.modes.push(mode);
    if (!entry.nodes.some((n) => n.id === nodeId && n.mode === mode)) {
      entry.nodes.push({ id: nodeId, type: nodeType, mode });
    }
    if (key !== rootKey && !entry.paths.includes(key)) entry.paths.push(key);
  };
  (S.nodes || []).forEach((n) => {
    const cfg = n.config || {};
    const t = normalizeType ? normalizeType(n.type) : n.type;
    if (t === 'Prompt_Builder' && cfg.history) {
      record('/', cfg.history, n.id, t, 'read/write', 'list[message]');
    } else if (t === 'Context') {
      const mode = String(cfg.mode || 'read').trim();
      const key = String(cfg.key || cfg._context_key || '').trim();
      if (key) {
        const hint = ['append', 'extend', 'slice'].includes(mode) ? 'list' : (mode === 'inc' ? 'number' : (mode === 'merge' ? 'object' : 'any'));
        record('/', key, n.id, t, mode, hint);
      }
    } else if (t === 'SubGraph') {
      const cm = String(cfg.ctx_mount || 'auto').trim();
      if (cm !== 'none' && cm !== 'shared') {
        const subMount = cm === 'auto' ? n.id : cm;
        if (!mounts[subMount]) mounts[subMount] = {};
      }
    }
    const outSchema = _buildPredictedNodeOutputSchema(n);
    if (outSchema) {
      if (!mounts.nodeOutputs) mounts.nodeOutputs = {};
      mounts.nodeOutputs[n.id] = {
        type: 'object',
        modes: ['output'],
        nodes: [{ id: n.id, type: t, mode: 'output' }],
        paths: Object.keys(outSchema).map((p) => `${n.id}.${p}`),
        schema: outSchema,
      };
    }
  });
  return mounts;
}

function getPredictedCtxMounts(raw) {
  const merged = {};
  const addFrom = (src) => {
    if (!src || typeof src !== 'object') return;
    Object.entries(src).forEach(([m, keysObj]) => {
      if (!merged[m]) merged[m] = {};
      if (keysObj && typeof keysObj === 'object') {
        Object.entries(keysObj).forEach(([k, info]) => {
          if (!merged[m][k]) {
            merged[m][k] = {
              type: info.type || 'any',
              modes: [...(info.modes || [])],
              nodes: [...(info.nodes || [])],
              paths: [...(info.paths || [])],
              schema: info.schema || undefined,
            };
          } else {
            const cur = merged[m][k];
            if (cur.type === 'any' && info.type && info.type !== 'any') cur.type = info.type;
            (info.modes || []).forEach((md) => { if (!cur.modes.includes(md)) cur.modes.push(md); });
            (info.nodes || []).forEach((nd) => {
              if (!cur.nodes.some((x) => x.id === nd.id && x.mode === nd.mode)) cur.nodes.push(nd);
            });
            (info.paths || []).forEach((p) => { if (!cur.paths.includes(p)) cur.paths.push(p); });
            if (info.schema && !cur.schema) cur.schema = info.schema;
          }
        });
      }
    });
  };
  addFrom(raw && raw.predicted);
  addFrom(predictLocalCtxSchema());
  return merged;
}

function extractCtxMounts(raw, predictedMounts = null) {
  const mounts = {};
  const ctxRoot = (raw && raw.ctx && typeof raw.ctx === 'object') ? raw.ctx : {};
  const pred = predictedMounts || getPredictedCtxMounts(raw);
  const rootVals = {};
  Object.entries(ctxRoot).forEach(([k, v]) => {
    if (
      v && typeof v === 'object' && !Array.isArray(v)
      && Object.prototype.hasOwnProperty.call(pred, k)
    ) {
      mounts[k] = v;
    } else {
      rootVals[k] = v;
    }
  });
  mounts['/'] = rootVals;
  // Ensure predicted mounts (e.g. SubGraph mounts) appear before runtime
  Object.keys(pred).forEach((m) => {
    if (!Object.prototype.hasOwnProperty.call(mounts, m)) mounts[m] = {};
  });
  if (raw && raw.nodeOutputs && Object.keys(raw.nodeOutputs).length) {
    mounts['nodeOutputs'] = raw.nodeOutputs;
  }
  if (raw && raw.global && Object.keys(raw.global).length && !Object.keys(rootVals).length) {
    mounts['global'] = raw.global;
  }
  return mounts;
}

function setCtxViewMode(mode) {
  _ctxViewMode = mode;
  ['bubble', 'tree', 'json'].forEach((m) => {
    const btn = document.getElementById('btnCtx' + m[0].toUpperCase() + m.slice(1));
    if (btn) btn.classList.toggle('active', m === mode);
  });
  renderContextView();
}

function selectCtxMount(mountKey) {
  _ctxMount = mountKey;
  renderContextView();
}

async function resetSessionState() {
  if (!S.apiOnline) { toast('Backend offline', 'warn'); return; }
  try {
    await api('POST', '/api/session/reset');
    clearExecutionVisuals(true);
    _lastContextObj = null;
    _lastContextSnap = '';
    if (S.mainView === 'context') showContext(false);
    if (typeof updIns === 'function') updIns();
    toast('Session reset', 'success');
  } catch (e) {
    toast(`Reset failed: ${e.message}`, 'warn');
  }
}

let _lastContextSnap = '';

async function showContext(silent = false) {
  const bodyEl = document.getElementById('contextTreeBody');
  if (!bodyEl) return;
  if (!silent) {
    _lastContextSnap = '';
    bodyEl.innerHTML = '<div class="flex justify-center py-8 text-xs" style="color:var(--text-dim);"><i class="fas fa-spinner fa-spin mr-2"></i>Loading...</div>';
  }
  try {
    const sid = S.activeSessionId ? `?sessionId=${encodeURIComponent(S.activeSessionId)}` : '';
    const data = await api('GET', `/api/context${sid}`);
    const nextObj = data || {};
    const nextSnap = JSON.stringify(nextObj);
    _lastContextObj = nextObj;
    if (silent && nextSnap === _lastContextSnap) return;
    _lastContextSnap = nextSnap;
    renderContextView();
  } catch (e) {
    bodyEl.innerHTML = '<div class="no-sel"><span style="color:var(--red);">Failed to load context</span></div>';
  }
}

function renderPredictedCtxCard(predMap, liveKeys = new Set(), filterQ = '') {
  const q = (filterQ || '').trim().toLowerCase();
  const entries = Object.entries(predMap || {}).filter(([k, info]) => {
    if (liveKeys.has(k)) return false;
    if (!q) return true;
    return k.toLowerCase().includes(q) || JSON.stringify(info).toLowerCase().includes(q);
  });
  if (!entries.length) return '';
  const structured = {};
  const flatEntries = [];
  entries.forEach(([k, info]) => {
    if (info && info.schema && typeof info.schema === 'object') {
      structured[k] = info.schema;
    } else {
      flatEntries.push([k, info]);
    }
  });
  let html = '';
  if (Object.keys(structured).length) {
    html += `<div style="opacity:0.86;">${fmtYaml(structured, '')}</div>`;
  }
  if (flatEntries.length) {
    const rows = flatEntries.map(([k, info]) => {
      const t = (info && info.type) || 'any';
      const placeholder = t.startsWith('list') ? '[]' : (t === 'object' ? '{}' : (t === 'number' ? '0' : 'null'));
      const tip = (info && info.nodes && info.nodes.length)
        ? info.nodes.map((n) => `${n.id} (${n.mode})`).join(', ')
        : '';
      return `<div class="ctx-l ctx-pred-line" title="${escAttr(tip)}"><span class="ctx-d"></span><span style="color:var(--cyan);">${esc(k)}</span>: <span style="color:var(--text-dim);">${placeholder}</span></div>`;
    }).join('');
    html += `<div class="ctx-bubble-card"><div class="font-mono ctx-pred-list">${rows}</div></div>`;
  }
  return html;
}

function renderContextView() {
  const mountEl = document.getElementById('ctxMountList');
  const bodyEl = document.getElementById('contextTreeBody');
  const panelEl = document.getElementById('contextPanel');
  if (!mountEl || !bodyEl) return;
  const savedPanelTop = panelEl ? panelEl.scrollTop : 0;
  const savedPanelLeft = panelEl ? panelEl.scrollLeft : 0;
  const savedBodyTop = bodyEl.scrollTop;
  const savedMountTop = mountEl.scrollTop;
  _captureDetailsState(bodyEl);
  _renderContextViewInner(mountEl, bodyEl);
  _restoreDetailsState(bodyEl);
  mountEl.scrollTop = savedMountTop;
  bodyEl.scrollTop = savedBodyTop;
  if (panelEl) {
    panelEl.scrollTop = savedPanelTop;
    panelEl.scrollLeft = savedPanelLeft;
  }
}

function _renderContextViewInner(mountEl, bodyEl) {
  const titleEl = document.getElementById('ctxPathTitle');

  const predicted = getPredictedCtxMounts(_lastContextObj || {});
  const mounts = extractCtxMounts(_lastContextObj || {}, predicted);
  const keys = Object.keys(mounts);
  if (!keys.includes(_ctxMount)) _ctxMount = keys[0] || '/';

  const findMsgList = (obj) => {
    if (!obj || typeof obj !== 'object') return null;
    for (const v of Object.values(obj)) {
      if (Array.isArray(v) && v.length && v.every((m) => m && typeof m === 'object' && 'role' in m)) return v;
    }
    return null;
  };

  mountEl.innerHTML = keys.map((k) => {
    const val = mounts[k];
    const msgList = findMsgList(val);
    const liveCnt = msgList ? msgList.length : Object.keys(val || {}).length;
    const predCnt = Object.keys(predicted[k] || {}).length;
    const badge = liveCnt > 0 ? String(liveCnt) : (predCnt > 0 ? `~${predCnt}` : '0');
    return `<div class="ctx-mount-item ${_ctxMount === k ? 'active' : ''}" onclick="selectCtxMount('${escAttr(k)}')">
      <span><i class="fas fa-folder-open" style="margin-right:6px;opacity:0.8;"></i>${esc(k)}</span>
      <span class="ctx-count" title="${liveCnt > 0 ? 'Live keys' : 'Predicted keys before run'}">${badge}</span>
    </div>`;
  }).join('');

  if (titleEl) titleEl.textContent = _ctxMount;
  const activeObj = mounts[_ctxMount] || {};
  const activePred = predicted[_ctxMount] || {};
  const liveKeys = new Set(Object.keys(activeObj));

  if (!liveKeys.size) {
    if (Object.keys(activePred).length) {
      if (_ctxViewMode === 'json') {
        const predJson = {};
        Object.entries(activePred).forEach(([k, info]) => {
          predJson[k] = (info && info.schema) ? info.schema : info;
        });
        bodyEl.innerHTML = `<div class="ctx-bubble-card"><pre class="output-preview" style="max-height:none;">${esc(JSON.stringify({ predicted: predJson }, null, 2))}</pre></div>`;
        return;
      }
      bodyEl.innerHTML = renderPredictedCtxCard(activePred, liveKeys, _ctxFilter) || '<div class="ctx-bubble-card" style="text-align:center;color:var(--text-dim);">No matches</div>';
      return;
    }
    bodyEl.innerHTML = '<div class="ctx-bubble-card" style="text-align:center;color:var(--text-dim);">Empty</div>';
    return;
  }

  const activeMsgs = findMsgList(activeObj);
  if (_ctxViewMode === 'bubble') {
    const q = _ctxFilter.trim().toLowerCase();
    if (activeMsgs) {
      const msgs = activeMsgs.filter((m) => !q || JSON.stringify(m).toLowerCase().includes(q));
      if (!msgs.length) {
        bodyEl.innerHTML = '<div class="ctx-bubble-card" style="text-align:center;color:var(--text-dim);">Empty</div>';
        return;
      }
      bodyEl.innerHTML = msgs.map((m, i) => {
        const role = m.role || 'msg';
        const roleColor = role === 'user' ? 'var(--green)'
          : role === 'tool' ? 'var(--orange)'
          : role === 'system' ? 'var(--cyan)'
          : 'var(--md-primary)';
        const rawContent = m.content === null || m.content === undefined ? '' : m.content;
        const contentStr = typeof rawContent === 'string' ? rawContent : JSON.stringify(rawContent, null, 2);
        const hasContent = contentStr.trim().length > 0;
        const toolCalls = Array.isArray(m.tool_calls) ? m.tool_calls : [];
        const reasoning = typeof m.reasoning_content === 'string' ? m.reasoning_content.trim() : '';

        let metaHtml = '';
        if (role === 'tool') {
          const tName = m.name ? `<span class="ctx-role-meta">${esc(m.name)}</span>` : '';
          const tId = m.tool_call_id ? `<span class="ctx-role-id" title="${escAttr(m.tool_call_id)}">${esc(m.tool_call_id)}</span>` : '';
          metaHtml = tName + tId;
        } else if (toolCalls.length) {
          metaHtml = `<span class="ctx-role-meta">${toolCalls.length} tool call${toolCalls.length > 1 ? 's' : ''}</span>`;
        }

        const thinkKey = `ctx:${_ctxMount}:think:${i}`;
        const reasoningHtml = reasoning
          ? `<details class="ctx-msg-think" data-dkey="${escAttr(thinkKey)}"${_detailsOpenAttr(thinkKey, false)}><summary><i class="fas fa-brain"></i> Reasoning</summary><pre class="ctx-think-body">${esc(reasoning)}</pre></details>`
          : '';

        let bodyHtml = '';
        if (hasContent) {
          if (role === 'tool') {
            bodyHtml = `<pre class="output-preview" style="max-height:320px;">${esc(contentStr)}</pre>`;
          } else {
            bodyHtml = typeof renderMarkdown === 'function' ? renderMarkdown(contentStr) : `<pre class="output-preview">${esc(contentStr)}</pre>`;
          }
        }

        let tcHtml = '';
        if (toolCalls.length) {
          tcHtml = `<div class="ctx-tc-list">${toolCalls.map((tc) => {
            const fn = tc && tc.function ? tc.function : tc || {};
            const fnName = fn.name || 'tool';
            const tcId = tc && tc.id ? tc.id : '';
            let rawArgs = fn.arguments !== undefined ? fn.arguments : '';
            let fmtArgs = '';
            if (typeof rawArgs === 'string') {
              try { fmtArgs = JSON.stringify(JSON.parse(rawArgs), null, 2); }
              catch (_) { fmtArgs = rawArgs; }
            } else if (rawArgs !== null && rawArgs !== undefined) {
              fmtArgs = JSON.stringify(rawArgs, null, 2);
            }
            return `<div class="ctx-tc-item">
              <div class="ctx-tc-hdr">
                <span class="ctx-tc-name"><i class="fas fa-wrench"></i> ${esc(fnName)}</span>
                ${tcId ? `<span class="ctx-tc-id" title="${escAttr(tcId)}">${esc(tcId)}</span>` : ''}
              </div>
              ${fmtArgs ? `<pre class="ctx-tc-args">${esc(fmtArgs)}</pre>` : ''}
            </div>`;
          }).join('')}</div>`;
        }

        if (!reasoningHtml && !bodyHtml && !tcHtml) {
          bodyHtml = '<div class="ctx-msg-empty">(empty)</div>';
        }

        const copyPayload = (hasContent && !toolCalls.length) ? contentStr : JSON.stringify(m, null, 2);
        return `<div class="ctx-bubble-card">
          <div class="ctx-bubble-hdr">
            <div class="ctx-bubble-title">
              <strong style="color:${roleColor};text-transform:uppercase;">#${i + 1}  ${esc(role)}</strong>
              ${metaHtml}
            </div>
            <button type="button" class="btn btn-sm" style="padding:3px 10px;" data-txt="${escAttr(copyPayload)}" onclick="copyText(this.dataset.txt,'Copied')">Copy</button>
          </div>
          ${reasoningHtml}
          ${bodyHtml}
          ${tcHtml}
        </div>`;
      }).join('');
      return;
    }
    // Non-message mount (e.g. nodeOutputs): render flat readable bubble cards directly (no collapsed tree)
    const entries = Object.entries(activeObj).filter(([k, v]) => !q || k.toLowerCase().includes(q) || JSON.stringify(v).toLowerCase().includes(q));
    if (!entries.length) {
      bodyEl.innerHTML = '<div class="ctx-bubble-card" style="text-align:center;color:var(--text-dim);">No matches</div>';
      return;
    }
    bodyEl.innerHTML = entries.map(([k, v]) => {
      const txt = typeof v === 'string' ? v : JSON.stringify(v, null, 2);
      const mdCandidate = typeof extractMarkdownText === 'function' ? extractMarkdownText(v) : null;
      const bodyHtml = (mdCandidate && typeof renderMarkdown === 'function')
        ? renderMarkdown(mdCandidate)
        : `<pre class="output-preview" style="max-height:360px;">${esc(txt)}</pre>`;
      return `<div class="ctx-bubble-card">
        <div class="ctx-bubble-hdr">
          <strong style="color:var(--text-focus);font-family:var(--font-mono);">${esc(k)}</strong>
          <button type="button" class="btn btn-sm" style="padding:3px 9px;font-size:11.5px;" data-txt="${escAttr(txt)}" onclick="copyText(this.dataset.txt,'Copied')">Copy</button>
        </div>
        ${bodyHtml}
      </div>`;
    }).join('');
    return;
  }

  if (_ctxViewMode === 'json') {
    bodyEl.innerHTML = `<div class="ctx-bubble-card"><pre class="output-preview" style="max-height:none;">${esc(JSON.stringify(activeObj, null, 2))}</pre></div>`;
    return;
  }

  const combinedObj = Object.assign({}, activeObj);
  const predOnlyKeys = new Set();
  const remainingPred = {};
  Object.entries(activePred || {}).forEach(([k, info]) => {
    if (liveKeys.has(k)) return;
    if (info && info.schema && typeof info.schema === 'object') {
      combinedObj[k] = info.schema;
      predOnlyKeys.add(k);
    } else {
      remainingPred[k] = info;
    }
  });
  const treeHtml = fmtYaml(combinedObj, _ctxFilter, predOnlyKeys);
  const predHtml = renderPredictedCtxCard(remainingPred, liveKeys, _ctxFilter);
  bodyEl.innerHTML = (treeHtml || (!predHtml ? '<div class="ctx-bubble-card" style="color:var(--text-dim);text-align:center;">No matches</div>' : '')) + predHtml;
}

// ─── Compact Overflow Menu (Top Bar "⋯") ───
function openStudioMoreMenu(anchorEl) {
  const menu = document.getElementById('mdMenuPortal');
  if (!menu) return;
  const isOpen = menu.classList.contains('open') && menu.dataset.owner === 'studioMore';
  if (isOpen) {
    menu.classList.remove('open');
    menu.dataset.owner = '';
    return;
  }
  const modes = ['async', 'sync', 'parallel'];
  const nextMode = modes[(modes.indexOf(S.execMode || 'async') + 1) % modes.length];
  const items = [
    { icon: 'fa-wand-magic-sparkles', label: 'Auto Layout', action: 'autoLayout()' },
    { icon: 'fa-check-double', label: 'Validate Graph', action: 'validateGraph()' },
    { icon: 'fa-sync', label: 'Sync Backend', action: 'syncWithBackend()' },
    { sep: true },
    { icon: 'fa-rotate-left', label: 'Undo', hint: 'Ctrl+Z', action: 'undo()', disabled: !S.history.length },
    { icon: 'fa-rotate-right', label: 'Redo', hint: 'Ctrl+Shift+Z', action: 'redo()', disabled: !S.future.length },
    { sep: true },
    { icon: 'fa-sliders', label: 'Custom Payload', action: 'openRunModal()' },
    { icon: 'fa-bolt', label: `Mode: ${S.execMode || 'async'}`, hint: `→ ${nextMode}`, action: `setExecMode('${nextMode}')` },
    { icon: 'fa-satellite-dish', label: S.isServing ? 'Stop Serve' : 'Serve Mode', action: 'toggleServe()' },
    { sep: true },
    { icon: 'fa-keyboard', label: 'Shortcuts', hint: '?', action: 'openShortcutsModal()' },
  ];

  menu.innerHTML = items.map((it) => {
    if (it.sep) return '<div style="height:1px;background:var(--border);margin:4px 8px;"></div>';
    const dis = it.disabled ? 'opacity:0.4;pointer-events:none;' : '';
    return `<div class="md-menu-item" style="${dis}" onclick="document.getElementById('mdMenuPortal').classList.remove('open');${it.action};">
      <span style="display:inline-flex;align-items:center;gap:9px;"><i class="fas ${it.icon}" style="width:14px;text-align:center;color:var(--text-dim);"></i>${esc(it.label)}</span>
      ${it.hint ? `<span class="kbd-hint">${esc(it.hint)}</span>` : ''}
    </div>`;
  }).join('');

  const r = anchorEl.getBoundingClientRect();
  menu.style.minWidth = '210px';
  menu.style.left = `${Math.max(12, r.right - 210)}px`;
  menu.style.top = `${r.bottom + 6}px`;
  menu.dataset.owner = 'studioMore';
  menu.classList.add('open');

  const closeOnce = (e) => {
    if (!menu.contains(e.target) && e.target !== anchorEl && !anchorEl.contains(e.target)) {
      menu.classList.remove('open');
      menu.dataset.owner = '';
      document.removeEventListener('click', closeOnce);
    }
  };
  setTimeout(() => document.addEventListener('click', closeOnce), 0);
}


// ─── Decoupled Chat UI Delegation via window.AgenArcChat ────────
function renderChat() {
  if (window.AgenArcChat && typeof window.AgenArcChat.emitRender === 'function') {
    window.AgenArcChat.emitRender();
  } else {
    _renderDefaultChatDom();
  }
}

function updateStreamingChatDom() {
  if (window.AgenArcChat && typeof window.AgenArcChat.emitStream === 'function') {
    window.AgenArcChat.emitStream();
  } else {
    _updateDefaultStreamingChatDom();
  }
}
