/* Shared Studio state, Node Type Registry, Undo/Redo, Layout persistence & Helpers */
const API_BASE = (location.origin && location.origin !== 'null')
  ? location.origin
  : `http://${location.hostname}:8765`;

const LEGACY_TYPE_MAP = {};

function normalizeType(t) {
  return LEGACY_TYPE_MAP[t] || t;
}

// Offline fallback metadata — hydrated on startup from backend SSOT (`GET /api/operators`).
const CATEGORY_META = [
  ['Sources', 'fa-circle-arrow-right'],
  ['Logic', 'fa-gears'],
  ['Control Flow', 'fa-code-fork'],
  ['Data & State', 'fa-database'],
  ['Output & VFS', 'fa-plug'],
];

const ROUTER_OPS = [
  ['eq', 'eq ='], ['ne', 'ne ≠'], ['gt', 'gt >'], ['gte', 'gte ≥'],
  ['lt', 'lt <'], ['lte', 'lte ≤'], ['contains', 'contains'], ['notContains', 'notContains'],
  ['startsWith', 'startsWith'], ['endsWith', 'endsWith'], ['in', 'in'], ['notIn', 'notIn'],
  ['exists', 'exists'], ['notExists', 'notExists'], ['matchRegex', 'matchRegex'], ['notMatchRegex', 'notMatchRegex'],
];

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
    defaultConfig: () => ({ provider: 'deepseek', model: 'deepseek-flash', temperature: 0.7, max_tokens: 384000, thinking: 'on', thinking_effort: 'medium', system_prompt: 'prompts/system.pt', tools: 'scripts/tools.py' }),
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
    desc: 'Execute sandboxed or developer Python script (supports @tool auto-dispatch)',
    ic: 'fas fa-code', cl: 'var(--blue)', bd: 'Script',
    inp: ['input'], out: ['result', 'success', 'error'],
    defaultConfig: () => ({ script: '', timeout: 30, script_trust_level: 'trusted' }),
  },
  Router: {
    category: 'Control Flow',
    desc: 'Conditional branching by expression or regex rules',
    ic: 'fas fa-random', cl: 'var(--cyan)', bd: 'Router',
    inp: ['input'], out: [], dynamic: true,
    defaultConfig: () => ({ conditions: [{ ref: 'input', operator: 'contains', value: 'keyword', output: 'out_0' }], default: 'fallback' }),
  },
  Display: {
    category: 'Output & VFS',
    desc: 'Collect structured content, reasoning, tool calls/results, errors, and metadata for UI rendering',
    ic: 'fas fa-display', cl: 'var(--blue)', bd: 'Display',
    inp: ['data', 'view', 'content', 'reasoning', 'tool_calls', 'tool_results', 'session_name', 'history', 'usage', 'attachments', 'sources', 'suggestions', 'error', 'meta'],
    out: [],
    defaultConfig: () => ({ collect_errors: true, mode: 'replace', sender: '', view: 'chat' }),
  },
  Log: {
    category: 'Output & VFS',
    desc: 'Log messages or structured data to output',
    ic: 'fas fa-terminal', cl: 'var(--text-dim)', bd: 'Log',
    inp: ['message', 'data'], out: ['message', 'data'],
    defaultConfig: () => ({}),
  },
  Message_Filter: {
    category: 'Logic',
    desc: 'Pure message-list filter (strip fields, trim turns, drop roles, truncate tool outputs)',
    ic: 'fas fa-filter', cl: 'var(--cyan)', bd: 'Filter',
    inp: ['messages'], out: ['messages'],
    defaultConfig: () => ({ strip_fields: 'reasoning_content', keep_last_turns: 0, truncate_tool_chars: 0 }),
  },
  String_Op: {
    category: 'Logic',
    desc: 'String manipulation (trim, replace, regex extract, split/join, concat, template, slice, JSON)',
    ic: 'fas fa-font', cl: 'var(--cyan)', bd: 'String',
    inp: ['text', 'extra'], out: ['result', 'matched', 'length'],
    defaultConfig: () => ({ operation: 'trim', pattern: '', replacement: '', separator: '', template: '', prefix: '', suffix: '', regex: false, ignore_case: false }),
  },
  Join: {
    category: 'Control Flow',
    desc: 'Synchronize & merge parallel incoming branches',
    ic: 'fas fa-circle-nodes', cl: 'var(--green)', bd: 'Join',
    inp: ['input'], out: ['merged'],
    defaultConfig: () => ({}),
  },
  SubGraph: {
    category: 'Control Flow',
    desc: 'Invoke reusable child .agrc agent bundle',
    ic: 'fas fa-link', cl: 'var(--purple)', bd: 'SubGraph',
    inp: ['payload'], out: ['result'],
    defaultConfig: () => ({ bundle: 'child.agrc', ctx_mount: 'auto' }),
  },
  Storage: {
    category: 'Data & State',
    desc: 'Read, write, or delete persistent agent memory',
    ic: 'fas fa-hard-drive', cl: 'var(--green)', bd: 'Storage',
    inp: ['key', 'value'], out: ['value', 'found', 'keys'],
    defaultConfig: () => ({ mode: 'read', scope: 'agent', namespace: 'default', key: '' }),
  },
  Context: {
    category: 'Data & State',
    desc: 'Unified in-memory ctx operations (read/write/append/extend/merge/inc/slice/delete/list/clear)',
    ic: 'fas fa-layer-group', cl: 'var(--blue)', bd: 'Context',
    inp: ['key', 'value'], out: ['value', 'found', 'keys'],
    defaultConfig: () => ({ mode: 'read', key: '' }),
  },
  Destructure: {
    category: 'Data & State',
    visualOnly: true,
    desc: 'Unpack an object port into subfield ports (visual only)',
    ic: 'fas fa-code-branch', cl: 'var(--cyan)', bd: 'Unpack',
    inp: ['input'], out: [],
    defaultConfig: () => ({ sourcePort: '', fields: [] }),
  },
  Asset_Reader: {
    category: 'Output & VFS',
    desc: 'Read files safely via agrc:// VFS sandbox',
    ic: 'fas fa-file-import', cl: 'var(--blue)', bd: 'Reader',
    inp: ['path'], out: ['content', 'exists'],
    defaultConfig: () => ({}),
  },
  Asset_Writer: {
    category: 'Output & VFS',
    desc: 'Write or update files via agrc:// VFS sandbox',
    ic: 'fas fa-floppy-disk', cl: 'var(--green)', bd: 'Evolve',
    inp: ['path', 'content'], out: ['written', 'path'],
    defaultConfig: () => ({ target_path: 'agrc://manifest.json' }),
  },
  Runtime_Reload: {
    category: 'Output & VFS',
    desc: 'Reload bundle scripts and protocol at runtime',
    ic: 'fas fa-rotate', cl: 'var(--green)', bd: 'Reload',
    inp: ['trigger'], out: ['reloaded'],
    defaultConfig: () => ({}),
  },
  Plugin: {
    category: 'Output & VFS',
    desc: 'Invoke custom registered plugin operator',
    ic: 'fas fa-plug', cl: 'var(--purple)', bd: 'Plugin',
    inp: ['input'], out: ['output'],
    defaultConfig: () => ({ plugin: '' }),
  },
};

const DEFAULT_CONFIG_SCHEMAS = {
  LLM_Task: {
    thinking: {
      type: 'string',
      widget: 'select',
      default: 'on',
      description: 'Extended thinking / reasoning toggle',
      options: [
        { value: 'auto', label: 'auto', desc: 'Use provider/model default behavior' },
        { value: 'on', label: 'on', desc: 'Enable extended thinking / reasoning' },
        { value: 'off', label: 'off', desc: 'Disable extended thinking / reasoning' },
      ],
    },
    thinking_effort: {
      type: 'string',
      widget: 'select',
      default: 'medium',
      description: 'Reasoning token effort level',
      options: [
        { value: 'none', label: 'none', desc: 'Disable reasoning effort' },
        { value: 'minimal', label: 'minimal', desc: 'Minimal reasoning tokens' },
        { value: 'low', label: 'low', desc: 'Low reasoning effort' },
        { value: 'medium', label: 'medium', desc: 'Balanced reasoning effort' },
        { value: 'high', label: 'high', desc: 'High reasoning effort' },
        { value: 'xhigh', label: 'xhigh', desc: 'Maximum reasoning effort' },
      ],
    },
    dialect: {
      type: 'string',
      widget: 'select',
      default: 'on',
      description: 'API wire dialect override',
      options: [
        { value: 'auto', label: 'auto', desc: 'Auto-detect from provider/base_url/model' },
        { value: 'openai', label: 'openai', desc: 'OpenAI Chat Completions API' },
        { value: 'anthropic', label: 'anthropic', desc: 'Anthropic Messages API' },
        { value: 'deepseek', label: 'deepseek', desc: 'DeepSeek reasoning & thinking API' },
        { value: 'qwen', label: 'qwen', desc: 'Qwen / DashScope thinking API' },
        { value: 'openrouter', label: 'openrouter', desc: 'OpenRouter unified reasoning API' },
        { value: 'gemini', label: 'gemini', desc: 'Gemini OpenAI-compatible API' },
        { value: 'ollama', label: 'ollama', desc: 'Local Ollama API' },
      ],
    },
  },
  Storage: {
    mode: {
      type: 'string',
      widget: 'select',
      default: 'read',
      description: 'Memory operation mode',
      options: [
        { value: 'read', label: 'read', desc: 'Read stored key (returns default if missing)' },
        { value: 'write', label: 'write', desc: 'Persist key/value pair' },
        { value: 'append', label: 'append', desc: 'Append item to list or suffix to string' },
        { value: 'merge', label: 'merge', desc: 'Shallow-merge dict into existing dict' },
        { value: 'delete', label: 'delete', desc: 'Remove key from memory' },
        { value: 'list', label: 'list', desc: 'List keys matching prefix in namespace' },
      ],
    },
    scope: {
      type: 'string',
      widget: 'select',
      default: 'agent',
      description: 'Persistence isolation scope',
      options: [
        { value: 'agent', label: 'agent', desc: 'Shared across all sessions of this agent' },
        { value: 'session', label: 'session', desc: 'Isolated per session_id' },
        { value: 'ephemeral', label: 'ephemeral', desc: 'In-memory only (not persisted to disk)' },
      ],
    },
  },
  Context: {
    mode: {
      type: 'string',
      widget: 'select',
      default: 'read',
      description: 'Context operation mode',
      options: [
        { value: 'read', label: 'read', desc: 'Read key/path (returns default if missing)' },
        { value: 'write', label: 'write', desc: 'Write value to key/path' },
        { value: 'append', label: 'append', desc: 'Append item to list or suffix to string' },
        { value: 'extend', label: 'extend', desc: 'Extend list with another list' },
        { value: 'merge', label: 'merge', desc: 'Shallow-merge dict into existing dict' },
        { value: 'inc', label: 'inc', desc: 'Increment/decrement numeric value (default +1)' },
        { value: 'slice', label: 'slice', desc: 'Slice list or string in place using start/end' },
        { value: 'delete', label: 'delete', desc: 'Delete key, nested field, or list index' },
        { value: 'list', label: 'list', desc: 'List non-internal keys matching prefix in scope' },
        { value: 'clear', label: 'clear', desc: 'Clear target container or entire scope' },
      ],
    },
  },
};
const CONFIG_SCHEMAS = JSON.parse(JSON.stringify(DEFAULT_CONFIG_SCHEMAS));
const DEFAULT_PORT_SUBFIELDS = {
  'LLM_Task.message': [
    { name: 'content', type: 'string', desc: 'Assistant reply text' },
    { name: 'reasoning', type: 'string', desc: 'Thinking / reasoning text' },
    { name: 'tool_calls', type: 'array', desc: 'Tool call requests list' },
  ],
  'LLM_Task.response': [
    { name: 'content', type: 'string', desc: 'Assistant reply text' },
    { name: 'reasoning', type: 'string', desc: 'Thinking / reasoning text' },
    { name: 'tool_calls', type: 'array', desc: 'Tool call requests list' },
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
    { name: 'source', type: 'string', desc: 'Event source (manual, webhook, schedule, hotkey, ...)' },
    { name: 'event_type', type: 'string', desc: 'Normalized event type' },
    { name: 'timestamp', type: 'number', desc: 'Event timestamp (epoch seconds)' },
    { name: 'session_id', type: 'string', desc: 'Resolved session identifier' },
    { name: 'raw', type: 'any', desc: 'Raw event payload' },
  ],
  'response.usage': [
    { name: 'prompt_tokens', type: 'number', desc: 'Prompt token count' },
    { name: 'completion_tokens', type: 'number', desc: 'Completion token count' },
    { name: 'total_tokens', type: 'number', desc: 'Total token count' },
    { name: 'reasoning_tokens', type: 'number', desc: 'Reasoning token count' },
  ],
};
const PORT_SUBFIELDS = JSON.parse(JSON.stringify(DEFAULT_PORT_SUBFIELDS));

function getConfigFieldSchema(nodeType, fieldKey) {
  const norm = normalizeType(nodeType);
  const schemaMap = CONFIG_SCHEMAS[norm];
  return (schemaMap && Object.prototype.hasOwnProperty.call(schemaMap, fieldKey))
    ? schemaMap[fieldKey]
    : null;
}

function applyOperatorCatalog(catalog) {
  if (!catalog || typeof catalog !== 'object') return false;


  if (Array.isArray(catalog.categories) && catalog.categories.length) {
    CATEGORY_META.length = 0;
    catalog.categories.forEach((c) => {
      if (c && c.name) CATEGORY_META.push([c.name, c.icon || 'fa-cube']);
    });
  }

  if (Array.isArray(catalog.routerOperators) && catalog.routerOperators.length) {
    ROUTER_OPS.length = 0;
    catalog.routerOperators.forEach((op) => {
      if (op && op.value) ROUTER_OPS.push([op.value, op.label || op.value]);
    });
  }

  if (catalog.portSubfields && typeof catalog.portSubfields === 'object') {
    Object.keys(PORT_SUBFIELDS).forEach((k) => delete PORT_SUBFIELDS[k]);
    Object.assign(PORT_SUBFIELDS, JSON.parse(JSON.stringify(DEFAULT_PORT_SUBFIELDS)), catalog.portSubfields);
  }

  if (catalog.operators && typeof catalog.operators === 'object') {
    Object.keys(TYPES).forEach((k) => delete TYPES[k]);
    Object.keys(CONFIG_SCHEMAS).forEach((k) => delete CONFIG_SCHEMAS[k]);
    Object.assign(CONFIG_SCHEMAS, JSON.parse(JSON.stringify(DEFAULT_CONFIG_SCHEMAS)));

    Object.entries(catalog.operators).forEach(([typeName, op]) => {
      if (!op || typeof op !== 'object') return;
      const defaultCfg = (op.defaultConfig && typeof op.defaultConfig === 'object') ? op.defaultConfig : {};
      TYPES[typeName] = {
        category: op.category || 'Logic',
        desc: op.desc || typeName,
        ic: op.ic || 'fas fa-cube',
        cl: op.cl || 'var(--blue)',
        bd: op.bd || typeName,
        inp: Array.isArray(op.inp) ? op.inp.slice() : [],
        out: Array.isArray(op.out) ? op.out.slice() : [],
        dynamic: Boolean(op.dynamic),
        visualOnly: Boolean(op.visualOnly),
        defaultConfig: () => JSON.parse(JSON.stringify(defaultCfg)),
      };
      if (op.configSchema && typeof op.configSchema === 'object') {
        CONFIG_SCHEMAS[typeName] = Object.assign({}, DEFAULT_CONFIG_SCHEMAS[typeName] || {}, op.configSchema);
      }
    });
  }

  if (typeof S !== 'undefined') {
    S.operatorCatalogLoaded = true;
    S.discoveredPlugins = Array.isArray(catalog.plugins) ? catalog.plugins : [];
  }
  return true;
}

const S = (window.Studio = {
  nodes: [],
  edges: [],
  groups: [],
  focusedGroupId: null,
  hoverGroupId: null,
  selectedIds: new Set(),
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
  streamingChat: null,
  isServing: false,
  execMode: 'async',
  activeTab: 'inspector',
  leftTab: 'nodes',
  bundlePath: null,
  bundleRootName: '',
  manifest: { name: '', description: '', version: '' },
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
  const d = T(node.type);
  if (d && d.dynamic) {
    const outs = (node.config && Array.isArray(node.config.conditions))
      ? node.config.conditions.map((c) => c.output).filter(Boolean)
      : [];
    const defOut = node.config && node.config.default ? String(node.config.default).trim() : '';
    if (defOut && !outs.includes(defOut)) outs.push(defOut);
    return outs;
  }
  if (node.out && node.out.length) return node.out;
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

function _stripPythonComments(src) {
  let out = '';
  let i = 0;
  const n = src.length;
  while (i < n) {
    const ch = src[i];
    if (ch === '"' || ch === "'") {
      const triple = src.slice(i, i + 3) === ch.repeat(3);
      const delim = triple ? ch.repeat(3) : ch;
      out += delim;
      i += delim.length;
      while (i < n) {
        if (!triple && src[i] === '\\' && i + 1 < n) {
          out += src[i] + src[i + 1];
          i += 2;
          continue;
        }
        if (src.slice(i, i + delim.length) === delim) {
          out += delim;
          i += delim.length;
          break;
        }
        out += src[i++];
      }
      continue;
    }
    if (ch === '#') {
      while (i < n && src[i] !== '\n') i++;
      continue;
    }
    out += ch;
    i++;
  }
  return out;
}

function _readBalanced(src, startIdx, openCh, closeCh) {
  if (src[startIdx] !== openCh) return null;
  let depth = 0;
  let i = startIdx;
  const n = src.length;
  while (i < n) {
    const ch = src[i];
    if (ch === '"' || ch === "'") {
      const triple = src.slice(i, i + 3) === ch.repeat(3);
      const delim = triple ? ch.repeat(3) : ch;
      i += delim.length;
      while (i < n) {
        if (!triple && src[i] === '\\' && i + 1 < n) { i += 2; continue; }
        if (src.slice(i, i + delim.length) === delim) { i += delim.length; break; }
        i++;
      }
      continue;
    }
    if (ch === openCh) depth++;
    else if (ch === closeCh) {
      depth--;
      if (depth === 0) return { inner: src.slice(startIdx + 1, i), end: i + 1 };
    }
    i++;
  }
  return null;
}

function _splitTopLevelComma(str) {
  const parts = [];
  let cur = '';
  let depth = 0;
  let i = 0;
  const n = str.length;
  while (i < n) {
    const ch = str[i];
    if (ch === '"' || ch === "'") {
      const triple = str.slice(i, i + 3) === ch.repeat(3);
      const delim = triple ? ch.repeat(3) : ch;
      cur += delim;
      i += delim.length;
      while (i < n) {
        if (!triple && str[i] === '\\' && i + 1 < n) { cur += str[i] + str[i + 1]; i += 2; continue; }
        if (str.slice(i, i + delim.length) === delim) { cur += delim; i += delim.length; break; }
        cur += str[i++];
      }
      continue;
    }
    if (ch === '(' || ch === '[' || ch === '{') depth++;
    else if (ch === ')' || ch === ']' || ch === '}') depth = Math.max(0, depth - 1);
    else if (ch === ',' && depth === 0) {
      parts.push(cur.trim());
      cur = '';
      i++;
      continue;
    }
    cur += ch;
    i++;
  }
  if (cur.trim()) parts.push(cur.trim());
  return parts;
}

function _extractDictKeysFromJsExpr(rawExpr, varDicts) {
  const expr = String(rawExpr || '').trim();
  if (!expr) return null;

  // Dict literal: { "k": v, **other }
  if (expr.startsWith('{')) {
    const bal = _readBalanced(expr, 0, '{', '}');
    if (!bal || expr.slice(bal.end).trim()) return null;
    const keys = [];
    const seen = new Set();
    const pushK = (k) => {
      const ks = String(k || '').trim();
      if (ks && !ks.includes('.') && !seen.has(ks)) { seen.add(ks); keys.push(ks); }
    };
    _splitTopLevelComma(bal.inner).forEach((entry) => {
      const unpack = entry.match(/^\*\*\s*([A-Za-z_]\w*)$/);
      if (unpack && varDicts.has(unpack[1])) {
        varDicts.get(unpack[1]).forEach(pushK);
        return;
      }
      const kv = entry.match(/^(['"])((?:\\.|(?!\1).)+)\1\s*:/);
      if (kv) pushK(kv[2]);
    });
    return keys;
  }

  // dict(...) call
  if (/^dict\s*\(/.test(expr)) {
    const openIdx = expr.indexOf('(');
    const bal = _readBalanced(expr, openIdx, '(', ')');
    if (!bal || expr.slice(bal.end).trim()) return null;
    const keys = [];
    const seen = new Set();
    const pushK = (k) => {
      const ks = String(k || '').trim();
      if (ks && !ks.includes('.') && !seen.has(ks)) { seen.add(ks); keys.push(ks); }
    };
    _splitTopLevelComma(bal.inner).forEach((arg, idx) => {
      const kw = arg.match(/^([A-Za-z_]\w*)\s*=/);
      if (kw) {
        pushK(kw[1]);
      } else if (idx === 0) {
        const nested = _extractDictKeysFromJsExpr(arg, varDicts);
        if (nested) nested.forEach(pushK);
      }
    });
    return keys;
  }

  // Tracked dict variable reference
  if (/^[A-Za-z_]\w*$/.test(expr) && varDicts.has(expr)) {
    return [...varDicts.get(expr)];
  }

  return null;
}

function inferScriptResultSubfields(scriptText) {
  if (typeof scriptText !== 'string') return [];
  const cleaned = _stripPythonComments(scriptText).trim();
  if (!cleaned || cleaned.startsWith('agrc://') || (!cleaned.includes('\n') && cleaned.endsWith('.py'))) return [];

  const varDicts = new Map();
  const assignedTargets = new Map(); // name -> 'dict' | 'other'
  const mergeKeys = (name, keys) => {
    const cur = varDicts.get(name) || [];
    const seen = new Set(cur);
    keys.forEach((k) => {
      const ks = String(k || '').trim();
      if (ks && !ks.includes('.') && !seen.has(ks)) { seen.add(ks); cur.push(ks); }
    });
    varDicts.set(name, cur);
  };

  // Single-expression dict literal or dict(...)
  const directExpr = _extractDictKeysFromJsExpr(cleaned, varDicts);
  if (directExpr !== null) {
    return directExpr.map((k) => ({ name: k, type: 'any', desc: 'Inferred from script dict output' }));
  }

  // Scan top-level and indented statements (joining multi-line brackets/braces/parens)
  const rawLines = cleaned.split('\n');
  const stmts = [];
  let buf = '';
  let depth = 0;
  for (const line of rawLines) {
    const trimmed = line.trim();
    if (!trimmed && depth === 0) continue;
    buf = buf ? `${buf}\n${line}` : line;
    // Update bracket depth ignoring strings
    let i = 0;
    while (i < line.length) {
      const ch = line[i];
      if (ch === '"' || ch === "'") {
        const triple = line.slice(i, i + 3) === ch.repeat(3);
        const delim = triple ? ch.repeat(3) : ch;
        i += delim.length;
        while (i < line.length) {
          if (!triple && line[i] === '\\' && i + 1 < line.length) { i += 2; continue; }
          if (line.slice(i, i + delim.length) === delim) { i += delim.length; break; }
          i++;
        }
        continue;
      }
      if (ch === '{' || ch === '[' || ch === '(') depth++;
      else if (ch === '}' || ch === ']' || ch === ')') depth = Math.max(0, depth - 1);
      i++;
    }
    if (depth === 0) {
      stmts.push(buf);
      buf = '';
    }
  }
  if (buf.trim()) stmts.push(buf);

  for (const rawStmt of stmts) {
    const indent = rawStmt.match(/^(\s*)/)[1].length;
    const stmt = rawStmt.trim();
    const inBranch = indent > 0;

    // Subscript assignment: name["key"] = ...
    const subM = stmt.match(/^([A-Za-z_]\w*)\s*\[\s*(['"])((?:\\.|(?!\2).)+)\2\s*\]\s*=/);
    if (subM) {
      mergeKeys(subM[1], [subM[3]]);
      assignedTargets.set(subM[1], 'dict');
      continue;
    }

    // Method mutations: name.update(...) / name.setdefault("key", ...)
    const updM = stmt.match(/^([A-Za-z_]\w*)\.(update|setdefault)\s*\(/);
    if (updM) {
      const name = updM[1];
      const method = updM[2];
      const openIdx = stmt.indexOf('(');
      const bal = _readBalanced(stmt, openIdx, '(', ')');
      if (bal) {
        if (method === 'update') {
          const added = [];
          _splitTopLevelComma(bal.inner).forEach((arg, idx) => {
            const kw = arg.match(/^([A-Za-z_]\w*)\s*=/);
            if (kw) added.push(kw[1]);
            else if (idx === 0) {
              const nested = _extractDictKeysFromJsExpr(arg, varDicts);
              if (nested) added.push(...nested);
            }
          });
          if (added.length) {
            mergeKeys(name, added);
            assignedTargets.set(name, 'dict');
          }
        } else if (method === 'setdefault') {
          const firstArg = _splitTopLevelComma(bal.inner)[0] || '';
          const km = firstArg.match(/^(['"])((?:\\.|(?!\1).)+)\1$/);
          if (km) {
            mergeKeys(name, [km[2]]);
            assignedTargets.set(name, 'dict');
          }
        }
      }
      continue;
    }

    // Simple assignment: name = rhs (skip ==, !=, <=, >=)
    const assignM = stmt.match(/^([A-Za-z_]\w*)(?:\s*:\s*[^=]+)?\s*=(?!=)\s*([\s\S]+)$/);
    if (assignM) {
      const name = assignM[1];
      const rhs = assignM[2].trim();
      const valKeys = _extractDictKeysFromJsExpr(rhs, varDicts);
      if (valKeys !== null) {
        if (inBranch && varDicts.has(name)) {
          mergeKeys(name, valKeys);
        } else {
          varDicts.set(name, valKeys);
        }
        assignedTargets.set(name, 'dict');
      } else {
        if (!inBranch) varDicts.delete(name);
        if (rhs !== 'None' && !(inBranch && assignedTargets.get(name) === 'dict')) {
          assignedTargets.set(name, 'other');
        }
      }
    }
  }

  let keys = [];
  if (assignedTargets.has('_result')) {
    keys = assignedTargets.get('_result') === 'dict' ? (varDicts.get('_result') || []) : [];
  } else if (assignedTargets.has('result')) {
    keys = assignedTargets.get('result') === 'dict' ? (varDicts.get('result') || []) : [];
  }
  return keys.map((k) => ({ name: k, type: 'any', desc: 'Inferred from script dict output' }));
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

  if (norm === 'Script_Node' && portName === 'result') {
    const rawScript = node.config && typeof node.config.script === 'string' ? node.config.script.trim() : '';
    if (rawScript.startsWith('agrc://') || (!rawScript.includes('\n') && rawScript.endsWith('.py'))) {
      (Array.isArray(node.inferredResultKeys) ? node.inferredResultKeys : []).forEach((k) => {
        pushField(k, 'any', 'Inferred from script dict output');
      });
    } else if (rawScript) {
      const liveSubs = inferScriptResultSubfields(rawScript);
      if (liveSubs.length) {
        liveSubs.forEach((sf) => pushField(sf.name, sf.type, sf.desc));
      } else if (Array.isArray(node.inferredResultKeys) && node.inferredResultKeys.length) {
        node.inferredResultKeys.forEach((k) => pushField(k, 'any', 'Inferred from script dict output'));
      }
    }
  }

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
    .map((n) => ({ id: n.id, type: n.type, label: n.label, config: n.config || {}, x: n.x, y: n.y, position: { x: Math.round(n.x || 0), y: Math.round(n.y || 0) } }));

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
  const groups = (S.groups || []).map((g) => ({ id: g.id, title: g.title, color: g.color || 'blue', x: Math.round(g.x), y: Math.round(g.y), w: Math.round(g.w), h: Math.round(g.h), nodeIds: Array.isArray(g.nodeIds) ? g.nodeIds : [] }));
  const destructures = S.nodes
    .filter((n) => destrIds.has(n.id))
    .map((n) => {
      const inE = S.edges.find((e) => e.t === n.id && e.flowType !== 'control');
      return {
        id: n.id,
        label: n.label || '',
        src: inE ? inE.s : '',
        sp: inE ? (inE.sp || '') : ((n.config && n.config.sourcePort) || ''),
        fields: (n.config && Array.isArray(n.config.fields)) ? [...n.config.fields] : [],
        position: { x: Math.round(n.x || 0), y: Math.round(n.y || 0) },
      };
    });
  return { nodes, edges, groups, destructures };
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
    if (S.selId === n.id && typeof updIns === 'function') updIns();
  });
}

function inpPorts(node) {
  const d = T(node.type);
  const base = (node.inp && node.inp.length)
    ? [...node.inp]
    : (d && Array.isArray(d.inp) ? [...d.inp] : []);
  if (typeof S !== 'undefined' && Array.isArray(S.edges)) {
    const custom = [];
    S.edges.forEach((e) => {
      if (e.t === node.id && e.flowType !== 'control' && e.tp && !base.includes(e.tp) && !custom.includes(e.tp)) {
        custom.push(e.tp);
      }
    });
    if (custom.length) {
      // For Script_Node, if only custom ports (e.g. 'messages') are wired and 'input' is unused, replace generic 'input'
      if (normalizeType(node.type) === 'Script_Node' && base.length === 1 && base[0] === 'input') {
        const inputUsed = S.edges.some((e) => e.t === node.id && e.flowType !== 'control' && e.tp === 'input');
        if (!inputUsed) return custom;
      }
      base.push(...custom);
    }
  }
  return base;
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
    groups: JSON.parse(JSON.stringify(S.groups || [])),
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
  S.groups = Array.isArray(prev.groups) ? prev.groups : [];
  S.focusedGroupId = null;
  S.hoverGroupId = null;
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
  S.groups = Array.isArray(next.groups) ? next.groups : [];
  S.focusedGroupId = null;
  S.hoverGroupId = null;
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

if (S.termMarkdown === undefined) S.termMarkdown = true;
if (S.inspectorMd === undefined) S.inspectorMd = true;

function toggleTermMarkdown() {
  S.termMarkdown = !S.termMarkdown;
  const btn = document.getElementById('btnTermMd');
  if (btn) btn.classList.toggle('active', S.termMarkdown);
  log(`Markdown rendering ${S.termMarkdown ? 'enabled' : 'disabled (raw mode)'}`, 'var(--cyan)');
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

function logMarkdown(mdText) {
  const lb = document.getElementById('logB');
  if (!lb) return;
  if (!S.termMarkdown || typeof renderMarkdown !== 'function') {
    logLine(mdText, 'var(--text-focus)');
    return;
  }
  const d = document.createElement('div');
  d.innerHTML = renderMarkdown(mdText);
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
  if (runBtn) {
    runBtn.disabled = S.isRunning || !S.apiOnline;
    runBtn.style.display = S.isRunning ? 'none' : '';
  }
  if (stopBtn) {
    stopBtn.disabled = !S.isRunning;
    stopBtn.style.display = S.isRunning ? '' : 'none';
  }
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
  if (typeof syncChatShader === 'function') syncChatShader();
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
  const isInvalid = Boolean(value) && !matched;
  const labelText = (prefix || '') + (matched ? matched.label : (isInvalid ? `${value} (invalid)` : placeholder));
  const cls = ['md-select-btn', compact ? 'md-select-compact' : '', pill ? 'md-select-pill' : ''].filter(Boolean).join(' ');
  const mergedStyle = [style, isInvalid ? 'border-color:var(--amber,#d97706);color:var(--amber,#d97706);' : ''].filter(Boolean).join(';');
  const styleAttr = mergedStyle ? ` style="${escAttr(mergedStyle)}"` : '';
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
    const tip = opt.desc ? ` title="${escAttr(opt.desc)}"` : '';
    return `<div class="md-menu-item${isSel ? ' selected' : ''}" data-opt-idx="${idx}"${tip}>` +
      `<div class="md-menu-main"><span class="md-menu-title">${esc(opt.label)}</span></div>` +
      `${isSel ? '<i class="fas fa-check text-[11px]"></i>' : ''}</div>`;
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
