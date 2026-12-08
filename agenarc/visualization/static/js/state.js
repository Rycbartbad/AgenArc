/* Shared Studio state, Node Type Registry, Undo/Redo, Layout persistence & Helpers */
const API_BASE = (location.origin && location.origin !== 'null')
  ? location.origin
  : `http://${location.hostname}:8765`;

const LEGACY_TYPE_MAP = {
  Memory_IO: 'Memory_I/O',
};

function normalizeType(t) {
  return LEGACY_TYPE_MAP[t] || t;
}

const TYPES = {
  Trigger: {
    category: 'Sources',
    desc: 'Entry point with payload and normalized event metadata',
    ic: 'fas fa-bolt', cl: 'var(--orange)', bd: 'Trigger',
    inp: [], out: ['payload', 'meta'],
    defaultConfig: () => ({}),
  },
  LLM_Task: {
    category: 'Logic',
    desc: 'Invoke LLM provider with tool calling and thinking controls',
    ic: 'fas fa-brain', cl: 'var(--purple)', bd: 'LLM',
    inp: ['messages', 'tools'], out: ['message', 'response', 'error'],
    defaultConfig: () => ({ provider: 'deepseek', model: 'deepseek-chat', temperature: 0.7, thinking: 'auto', thinking_effort: 'medium', system_prompt: 'You are helpful.' }),
  },
  Tool_Executor: {
    category: 'Logic',
    desc: 'Execute LLM tool_calls against plugins, builtins, or scripts',
    ic: 'fas fa-wrench', cl: 'var(--orange)', bd: 'Tools',
    inp: ['tool_calls'], out: ['tool_messages', 'results', 'success', 'error'],
    defaultConfig: () => ({ allow_plugins: true, parallel: true, tools: {} }),
  },
  Prompt_Builder: {
    category: 'Logic',
    desc: 'Construct structured chat and tool-call messages',
    ic: 'fas fa-message', cl: 'var(--cyan)', bd: 'Prompt',
    inp: ['user', 'assistant', 'tool_results'], out: ['messages'],
    defaultConfig: () => ({ history: 'chat_history', template: '' }),
  },
  Script_Node: {
    category: 'Logic',
    desc: 'Execute sandboxed or developer Python script',
    ic: 'fas fa-code', cl: 'var(--blue)', bd: 'Script',
    inp: ['input'], out: ['result', 'success', 'error'],
    defaultConfig: () => ({ script: '', timeout: 30, script_trust_level: 'developer' }),
  },
  Router: {
    category: 'Control Flow',
    desc: 'Conditional branching by expression rules',
    ic: 'fas fa-random', cl: 'var(--cyan)', bd: 'Router',
    inp: ['input'], out: [], dynamic: true,
    defaultConfig: () => ({ conditions: [{ ref: 'input', operator: 'contains', value: 'keyword', output: 'out_0' }], default: 'fallback' }),
  },
  Join: {
    category: 'Control Flow',
    desc: 'Synchronize & merge parallel incoming branches',
    ic: 'fas fa-circle-nodes', cl: 'var(--green)', bd: 'Join',
    inp: [], out: ['output'],
    defaultConfig: () => ({}),
  },
  SubGraph: {
    category: 'Control Flow',
    desc: 'Invoke reusable child .agrc agent bundle',
    ic: 'fas fa-link', cl: 'var(--purple)', bd: 'SubGraph',
    inp: ['input'], out: ['output'],
    defaultConfig: () => ({ bundle: 'child.agrc' }),
  },
  'Memory_I/O': {
    category: 'Data & State',
    desc: 'Read, write, or delete persistent agent memory',
    ic: 'fas fa-hard-drive', cl: 'var(--green)', bd: 'Memory',
    inp: ['key', 'value'], out: ['value', 'success'],
    defaultConfig: () => ({ mode: 'read' }),
  },
  Context_Set: {
    category: 'Data & State',
    desc: 'Store a key/value pair into shared Context',
    ic: 'fas fa-arrow-right-to-bracket', cl: 'var(--blue)', bd: 'CtxSet',
    inp: ['key', 'value'], out: ['success'],
    defaultConfig: () => ({}),
  },
  Context_Get: {
    category: 'Data & State',
    desc: 'Retrieve a value from shared Context',
    ic: 'fas fa-arrow-right-from-bracket', cl: 'var(--blue)', bd: 'CtxGet',
    inp: ['key', 'default'], out: ['value'],
    defaultConfig: () => ({}),
  },
  Log: {
    category: 'Output & VFS',
    desc: 'Log messages or structured data to output',
    ic: 'fas fa-terminal', cl: 'var(--text-dim)', bd: 'Log',
    inp: ['message', 'data'], out: ['message', 'data'],
    defaultConfig: () => ({}),
  },
  Asset_Reader: {
    category: 'Output & VFS',
    desc: 'Read files safely via agrc:// VFS sandbox',
    ic: 'fas fa-file-import', cl: 'var(--blue)', bd: 'Reader',
    inp: ['path'], out: ['content', 'metadata'],
    defaultConfig: () => ({}),
  },
  Asset_Writer: {
    category: 'Output & VFS',
    desc: 'Write or update files via agrc:// VFS sandbox',
    ic: 'fas fa-floppy-disk', cl: 'var(--green)', bd: 'Evolve',
    inp: ['path', 'content', 'operation'], out: ['success', 'path'],
    defaultConfig: () => ({ target_path: 'agrc://manifest.json' }),
  },
  Plugin: {
    category: 'Output & VFS',
    desc: 'Invoke custom plugin operator or event source',
    ic: 'fas fa-puzzle-piece', cl: 'var(--orange)', bd: 'Plugin',
    inp: [], out: [],
    defaultConfig: () => ({ plugin: 'my_plugin', function: 'process' }),
  },
  Runtime_Reload: {
    category: 'Output & VFS',
    desc: 'Reload bundle scripts and protocol at runtime',
    ic: 'fas fa-rotate', cl: 'var(--green)', bd: 'Reload',
    inp: [], out: ['reloaded_scripts', 'success'],
    defaultConfig: () => ({}),
  },
  Destructure: {
    category: 'Data & State',
    visualOnly: true,
    desc: 'Unpack an object port into subfield ports (visual only)',
    ic: 'fas fa-code-branch', cl: 'var(--cyan)', bd: 'Unpack',
    inp: ['input'], out: [],
    defaultConfig: () => ({ sourcePort: 'message', fields: ['content', 'reasoning', 'tool_calls', 'has_tool_calls'] }),
  },
};

const PORT_SUBFIELDS = {
  'LLM_Task.message': [
    { name: 'content', type: 'string', desc: 'Assistant reply text' },
    { name: 'reasoning', type: 'string', desc: 'Thinking / reasoning text' },
    { name: 'tool_calls', type: 'array', desc: 'Tool call requests list' },
    { name: 'has_tool_calls', type: 'boolean', desc: 'Whether tool_calls is non-empty' },
  ],
  'LLM_Task.response': [
    { name: 'content', type: 'string', desc: 'Assistant reply text' },
    { name: 'reasoning', type: 'string', desc: 'Thinking / reasoning text' },
    { name: 'tool_calls', type: 'array', desc: 'Tool call requests list' },
    { name: 'has_tool_calls', type: 'boolean', desc: 'Whether tool_calls is non-empty' },
    { name: 'message', type: 'object', desc: 'Assistant message object' },
    { name: 'finish_reason', type: 'string', desc: 'Stop / completion reason' },
    { name: 'usage', type: 'object', desc: 'Token usage metrics' },
  ],
  'LLM_Task.error': [
    { name: 'type', type: 'string', desc: 'Error classification' },
    { name: 'message', type: 'string', desc: 'Error description' },
    { name: 'retryable', type: 'boolean', desc: 'Whether error is retryable' },
  ],
  'Trigger.meta': [
    { name: 'source', type: 'string', desc: 'Event source (qq, webhook, manual, timer)' },
    { name: 'user_id', type: 'any', desc: 'User identifier' },
    { name: 'group_id', type: 'any', desc: 'Group identifier (0 if N/A)' },
    { name: 'message', type: 'any', desc: 'Raw event message' },
    { name: 'message_type', type: 'string', desc: 'private or group' },
    { name: 'raw', type: 'any', desc: 'Raw event payload' },
    { name: 'timestamp', type: 'number', desc: 'Event timestamp' },
    { name: 'token', type: 'string', desc: 'Event token' },
  ],
  'response.usage': [
    { name: 'prompt_tokens', type: 'number', desc: 'Prompt token count' },
    { name: 'completion_tokens', type: 'number', desc: 'Completion token count' },
    { name: 'total_tokens', type: 'number', desc: 'Total token count' },
    { name: 'reasoning_tokens', type: 'number', desc: 'Reasoning token count' },
  ],
};

const S = (window.Studio = {
  nodes: [],
  edges: [],
  nidGen: 1,
  selId: null,
  selEdge: -1,
  hoverEdge: -1,
  panX: 40,
  panY: 40,
  zoom: 1,
  gridSnap: true,
  isPan: false,
  pS: { x: 0, y: 0 },
  dragId: null,
  dOffX: 0,
  dOffY: 0,
  edgeSrc: null,
  apiOnline: false,
  wsConnected: false,
  wsSocket: null,
  wsRetryMs: 1000,
  wsTimer: null,
  isRunning: false,
  isServing: false,
  execMode: 'async',
  activeTab: 'inspector',
  leftTab: 'nodes',
  bundlePath: null,
  bundleRootName: '',
  activeSubGraphPath: '',
  breadcrumbStack: [],
  fileTreeData: null,
  currentFilePath: null,
  nodeStatuses: {},
  nodeStartTimes: {},
  nodeDurations: {},
  nodeOutputs: {},
  lastPayloadText: '{"payload": "hello"}',
  expandedTraceIdx: -1,
  selectedExecId: '',
  history: [],
  future: [],
  maxHist: 50,
  termHistory: [],
  termHistIdx: -1,
});

function $(id) {
  return S.nodes.find((n) => n.id === id);
}

function T(t) {
  return TYPES[normalizeType(t)] || TYPES.Log;
}

function gId(t) {
  let id;
  do {
    id = `${normalizeType(t).toLowerCase().replace(/[^a-z0-9]/g, '_')}_${S.nidGen++}`;
  } while ($(id));
  return id;
}

function outPorts(node) {
  if (normalizeType(node.type) === 'Destructure') {
    return (node.config && Array.isArray(node.config.fields)) ? node.config.fields : [];
  }
  if (node.out && node.out.length) return node.out;
  const d = T(node.type);
  if (d && d.dynamic) {
    const outs = (node.config && Array.isArray(node.config.conditions))
      ? node.config.conditions.map((c) => c.output).filter(Boolean)
      : [];
    const defOut = node.config && node.config.default ? String(node.config.default).trim() : '';
    if (defOut && !outs.includes(defOut)) outs.push(defOut);
    return outs;
  }
  return d ? d.out : [];
}

function resolveDestructureSource(destrId, nodesList = S.nodes, edgesList = S.edges, visited = new Set()) {
  if (!destrId || visited.has(destrId)) return null;
  visited.add(destrId);
  const inEdge = edgesList.find((ed) => ed.t === destrId && ed.flowType !== 'control');
  if (!inEdge || !inEdge.sp) return null;
  const srcNode = nodesList.find((n) => n.id === inEdge.s);
  if (!srcNode) return null;
  if (normalizeType(srcNode.type) === 'Destructure') {
    const parentOrigin = resolveDestructureSource(srcNode.id, nodesList, edgesList, visited);
    if (!parentOrigin) return null;
    return { nodeId: parentOrigin.nodeId, portPath: `${parentOrigin.portPath}.${inEdge.sp}` };
  }
  return { nodeId: srcNode.id, portPath: inEdge.sp };
}

function extractDestructuredOutput(outputs, fullPath) {
  if (!outputs || typeof outputs !== 'object' || !fullPath) return undefined;
  if (Object.prototype.hasOwnProperty.call(outputs, fullPath)) return outputs[fullPath];
  const parts = fullPath.split('.');
  for (let i = parts.length - 1; i >= 1; i--) {
    const root = parts.slice(0, i).join('.');
    if (Object.prototype.hasOwnProperty.call(outputs, root)) {
      let cur = outputs[root];
      const sub = parts.slice(i);
      const isMsg = parts[i - 1] === 'message';
      for (let idx = 0; idx < sub.length; idx++) {
        if (cur == null) return undefined;
        const seg = sub[idx];
        if (idx === 0 && isMsg && typeof cur === 'object' && !Array.isArray(cur) && cur.role === 'assistant') {
          if (seg === 'has_tool_calls' && !Object.prototype.hasOwnProperty.call(cur, 'has_tool_calls')) {
            cur = Array.isArray(cur.tool_calls) && cur.tool_calls.length > 0;
            continue;
          }
          if (seg === 'reasoning' && !Object.prototype.hasOwnProperty.call(cur, 'reasoning')) {
            cur = cur.reasoning_content || '';
            continue;
          }
          if (seg === 'tool_calls' && !Object.prototype.hasOwnProperty.call(cur, 'tool_calls')) {
            cur = [];
            continue;
          }
          if (seg === 'content' && !Object.prototype.hasOwnProperty.call(cur, 'content')) {
            cur = '';
            continue;
          }
        }
        if (typeof cur === 'object') cur = cur[seg];
        else return undefined;
      }
      return cur;
    }
  }
  return undefined;
}

function getPortSubfields(node, portName) {
  if (!node || !portName) return [];
  const norm = normalizeType(node.type);
  const subs = [];
  const seen = new Set();
  const pushField = (name, type = 'any', desc = '') => {
    if (!name || seen.has(name)) return;
    seen.add(name);
    subs.push({ name, type, desc });
  };

  (PORT_SUBFIELDS[`${norm}.${portName}`] || []).forEach((sf) => pushField(sf.name, sf.type, sf.desc));

  let runtimeVal = S.nodeOutputs && S.nodeOutputs[node.id] ? S.nodeOutputs[node.id][portName] : undefined;
  if (norm === 'Destructure') {
    const origin = resolveDestructureSource(node.id);
    if (origin) {
      const originNode = $(origin.nodeId);
      const originNorm = originNode ? normalizeType(originNode.type) : '';
      const fullPath = `${origin.portPath}.${portName}`;
      (PORT_SUBFIELDS[fullPath] || PORT_SUBFIELDS[`${originNorm}.${fullPath}`] || []).forEach((sf) => {
        pushField(sf.name, sf.type, sf.desc);
      });
      if (runtimeVal === undefined && S.nodeOutputs && S.nodeOutputs[origin.nodeId]) {
        runtimeVal = extractDestructuredOutput(S.nodeOutputs[origin.nodeId], fullPath);
      }
    }
  } else if (runtimeVal === undefined) {
    (PORT_SUBFIELDS[portName] || []).forEach((sf) => pushField(sf.name, sf.type, sf.desc));
  }

  if (runtimeVal && typeof runtimeVal === 'object' && !Array.isArray(runtimeVal)) {
    Object.entries(runtimeVal).forEach(([k, val]) => {
      const valType = Array.isArray(val) ? 'array' : (val === null ? 'any' : typeof val);
      pushField(k, valType, 'Runtime object field');
    });
  }
  return subs;
}

function compileGraphForBackend() {
  const destrIds = new Set(S.nodes.filter((n) => normalizeType(n.type) === 'Destructure').map((n) => n.id));
  const nodes = S.nodes
    .filter((n) => !destrIds.has(n.id))
    .map((n) => ({ id: n.id, type: n.type, label: n.label, config: n.config || {}, x: n.x, y: n.y }));

  const edges = [];
  const seen = new Set();
  const pushUnique = (ed) => {
    const sig = `${ed.s}\t${ed.sp || ''}\t${ed.t}\t${ed.tp || ''}\t${ed.flowType || 'control'}`;
    if (!seen.has(sig)) {
      seen.add(sig);
      edges.push(ed);
    }
  };

  S.edges.forEach((e) => {
    if (destrIds.has(e.t)) return;
    if (destrIds.has(e.s)) {
      const origin = resolveDestructureSource(e.s);
      if (!origin) return;
      if (e.flowType === 'control') {
        pushUnique({ s: origin.nodeId, sp: '', t: e.t, tp: '', flowType: 'control' });
      } else {
        const sp = e.sp ? `${origin.portPath}.${e.sp}` : origin.portPath;
        pushUnique({ s: origin.nodeId, sp, t: e.t, tp: e.tp || '', flowType: 'data' });
      }
      return;
    }
    pushUnique({ s: e.s, sp: e.sp || '', t: e.t, tp: e.tp || '', flowType: e.flowType || 'data' });
  });
  return { nodes, edges };
}

function syncDestructureVisualsForUpstream(upstreamId) {
  S.nodes.forEach((n) => {
    if (normalizeType(n.type) !== 'Destructure') return;
    const origin = resolveDestructureSource(n.id);
    if (!origin || origin.nodeId !== upstreamId) return;
    const rawOuts = S.nodeOutputs[upstreamId];
    if (rawOuts && typeof rawOuts === 'object') {
      const unpacked = {};
      outPorts(n).forEach((f) => {
        const val = extractDestructuredOutput(rawOuts, `${origin.portPath}.${f}`);
        if (val !== undefined) unpacked[f] = val;
      });
      S.nodeOutputs[n.id] = unpacked;
    }
    if (S.selId === n.id && S.activeTab === 'inspector' && typeof updIns === 'function') updIns();
  });
}

function inpPorts(node) {
  if (node.inp && node.inp.length) return node.inp;
  const d = T(node.type);
  return d ? d.inp : [];
}

function esc(s) {
  return String(s == null ? '' : s)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;');
}

function escAttr(s) {
  return String(s == null ? '' : s)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/'/g, '&#39;')
    .replace(/"/g, '&quot;');
}

function snapCoord(val) {
  return S.gridSnap ? Math.round(val / 20) * 20 : Math.round(val);
}

function ss() {
  return {
    nodes: JSON.parse(JSON.stringify(S.nodes)),
    edges: JSON.parse(JSON.stringify(S.edges)),
  };
}

function pushHist() {
  S.history.push(ss());
  if (S.history.length > S.maxHist) S.history.shift();
  S.future = [];
  syncToolbarButtons();
}

function undo() {
  if (!S.history.length) return;
  S.future.push(ss());
  const prev = S.history.pop();
  S.nodes = prev.nodes;
  S.edges = prev.edges;
  S.selId = null;
  S.selEdge = -1;
  render();
  saveGraph();
  syncToolbarButtons();
}

function redo() {
  if (!S.future.length) return;
  S.history.push(ss());
  const next = S.future.pop();
  S.nodes = next.nodes;
  S.edges = next.edges;
  S.selId = null;
  S.selEdge = -1;
  render();
  saveGraph();
  syncToolbarButtons();
}

function layoutStorageKey() {
  const b = S.bundlePath || S.bundleRootName || 'default';
  return `agenarc_layout::${b}::${S.activeSubGraphPath || 'root'}`;
}

function saveLocalLayout() {
  try {
    const pos = {};
    S.nodes.forEach((n) => {
      pos[n.id] = { x: Math.round(n.x), y: Math.round(n.y) };
    });
    const virtualDestructures = S.nodes
      .filter((n) => normalizeType(n.type) === 'Destructure')
      .map((n) => {
        const inEdge = S.edges.find((ed) => ed.t === n.id && ed.flowType !== 'control');
        return {
          id: n.id,
          label: n.label,
          fields: (n.config && Array.isArray(n.config.fields)) ? n.config.fields : [],
          src: inEdge ? inEdge.s : '',
          sp: inEdge ? inEdge.sp : (n.config && n.config.sourcePort) || '',
        };
      });
    localStorage.setItem(
      layoutStorageKey(),
      JSON.stringify({ pos, panX: S.panX, panY: S.panY, zoom: S.zoom, virtualDestructures })
    );
  } catch (e) {}
}

function loadLocalLayout() {
  try {
    const raw = localStorage.getItem(layoutStorageKey());
    return raw ? JSON.parse(raw) : null;
  } catch (e) {
    return null;
  }
}

function toast(msg, type = 'info') {
  const tc = document.getElementById('tc');
  if (!tc) return;
  const t = document.createElement('div');
  t.className = `toast ${type}`;
  t.textContent = msg;
  tc.appendChild(t);
  setTimeout(() => {
    t.style.opacity = '0';
    t.style.transform = 'translateX(24px)';
    t.style.transition = 'all 0.25s';
    setTimeout(() => t.remove(), 260);
  }, 2800);
}

function log(msg, color = 'var(--text)') {
  const lb = document.getElementById('logB');
  if (!lb) return;
  const t = new Date().toTimeString().slice(0, 8);
  const d = document.createElement('div');
  d.innerHTML = `[${t}] <span style="color:${color};">${esc(msg)}</span>`;
  lb.appendChild(d);
  lb.scrollTop = lb.scrollHeight;
}

function logLine(msg, color = 'var(--text)') {
  const lb = document.getElementById('logB');
  if (!lb) return;
  const d = document.createElement('div');
  d.innerHTML = `<span style="color:${color};">${esc(msg)}</span>`;
  d.style.paddingLeft = '66px';
  lb.appendChild(d);
  lb.scrollTop = lb.scrollHeight;
}

function syncToolbarButtons() {
  const undoBtn = document.getElementById('btnUndo');
  const redoBtn = document.getElementById('btnRedo');
  const runBtn = document.getElementById('btnRun');
  const stopBtn = document.getElementById('btnStop');
  const serveBtn = document.getElementById('btnServe');
  const snapBtn = document.getElementById('btnGridSnap');
  const zoomEl = document.getElementById('zoomReadout');

  if (undoBtn) undoBtn.disabled = S.history.length === 0;
  if (redoBtn) redoBtn.disabled = S.future.length === 0;
  if (runBtn) runBtn.disabled = S.isRunning || !S.apiOnline;
  if (stopBtn) stopBtn.disabled = !S.isRunning;
  if (serveBtn) {
    serveBtn.classList.toggle('btn-success', S.isServing);
    serveBtn.innerHTML = S.isServing
      ? '<i class="fas fa-stop-circle"></i> Stop Serve'
      : '<i class="fas fa-satellite-dish"></i> Serve';
  }
  if (snapBtn) snapBtn.classList.toggle('active', S.gridSnap);
  if (zoomEl) zoomEl.textContent = `${Math.round(S.zoom * 100)}%`;
}

function applyTheme(theme) {
  const isLight = theme === 'light';
  document.body.classList.toggle('light-mode', isLight);
  const icon = document.getElementById('themeIcon');
  if (icon) icon.className = isLight ? 'fas fa-moon' : 'fas fa-sun';
  try { localStorage.setItem('agenarc_theme', theme); } catch (e) {}
  if (typeof renderMinimap === 'function') renderMinimap();
}

function toggleTheme() {
  const isLight = document.body.classList.contains('light-mode');
  applyTheme(isLight ? 'dark' : 'light');
}

function copyText(txt, label = 'Copied') {
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(txt).then(() => toast(label, 'success')).catch(() => toast('Copy failed', 'warn'));
  } else {
    toast('Clipboard unavailable', 'warn');
  }
}

// ─── Material Design 3 Exposed Dropdown & Floating Menu ───
const _mdSelectRegistry = new Map();
let _activeMdTrigger = null;

function mdSelectHtml({ key, value, options, onChange, compact = false, pill = false, prefix = '', placeholder = 'Select...', style = '' }) {
  _mdSelectRegistry.set(key, { value, options, onChange });
  const matched = options.find((o) => String(o.value) === String(value));
  const labelText = (prefix || '') + (matched ? matched.label : (value || placeholder));
  const cls = ['md-select-btn', compact ? 'md-select-compact' : '', pill ? 'md-select-pill' : ''].filter(Boolean).join(' ');
  const styleAttr = style ? ` style="${escAttr(style)}"` : '';
  return `<button type="button" class="${cls}"${styleAttr} data-md-key="${escAttr(key)}" onclick="event.stopPropagation();toggleMdSelect(this,'${escAttr(key)}')">` +
    `<span class="md-select-label">${esc(labelText)}</span>` +
    `<i class="fas fa-chevron-down md-select-caret"></i></button>`;
}

function closeMdMenu() {
  const portal = document.getElementById('mdMenuPortal');
  if (portal) portal.classList.remove('open');
  if (_activeMdTrigger) {
    _activeMdTrigger.classList.remove('open');
    _activeMdTrigger = null;
  }
}

function toggleMdSelect(triggerEl, key) {
  const reg = _mdSelectRegistry.get(key);
  if (!reg) return;
  if (_activeMdTrigger === triggerEl) {
    closeMdMenu();
    return;
  }
  openMdMenu(triggerEl, reg.options, reg.value, reg.onChange);
}

function openMdMenu(triggerEl, options, currentValue, onChoose) {
  const portal = document.getElementById('mdMenuPortal');
  if (!portal || !triggerEl) return;
  if (_activeMdTrigger && _activeMdTrigger !== triggerEl) {
    _activeMdTrigger.classList.remove('open');
  }
  _activeMdTrigger = triggerEl;
  triggerEl.classList.add('open');

  portal.innerHTML = options.map((opt, idx) => {
    const isSel = String(opt.value) === String(currentValue);
    return `<div class="md-menu-item${isSel ? ' selected' : ''}" data-opt-idx="${idx}">` +
      `<div class="md-menu-main"><span class="md-menu-title">${esc(opt.label)}</span>` +
      (opt.desc ? `<span class="md-menu-desc">${esc(opt.desc)}</span>` : '') +
      `</div>${isSel ? '<i class="fas fa-check text-[10px]"></i>' : ''}</div>`;
  }).join('');

  portal.querySelectorAll('.md-menu-item').forEach((itemEl) => {
    itemEl.addEventListener('click', (ev) => {
      ev.stopPropagation();
      const chosen = options[Number(itemEl.dataset.optIdx)];
      closeMdMenu();
      if (chosen && typeof onChoose === 'function') onChoose(chosen.value, chosen);
    });
  });

  const rect = triggerEl.getBoundingClientRect();
  portal.style.minWidth = `${Math.max(rect.width, 148)}px`;
  portal.classList.add('open');

  const pw = portal.offsetWidth || 180;
  const ph = portal.offsetHeight || 160;
  const spaceBelow = window.innerHeight - rect.bottom - 8;
  const top = (spaceBelow < ph && rect.top > ph + 12) ? rect.top - ph - 6 : rect.bottom + 6;
  const left = Math.max(8, Math.min(rect.left, window.innerWidth - pw - 8));
  portal.style.top = `${Math.round(top)}px`;
  portal.style.left = `${Math.round(left)}px`;
}

document.addEventListener('click', (e) => {
  if (!e.target.closest('#mdMenuPortal') && !e.target.closest('.md-select-btn')) closeMdMenu();
});
document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape') closeMdMenu();
});
window.addEventListener('resize', closeMdMenu);
document.addEventListener('scroll', (e) => {
  if (!e.target || !e.target.closest || !e.target.closest('#mdMenuPortal')) closeMdMenu();
}, true);
