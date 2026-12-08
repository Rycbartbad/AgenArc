/* Right-side Inspector: Node & Edge properties, Type-aware Config Editor, Router Builder, Outputs */
const ROUTER_OPS = [
  ['eq', 'eq ='], ['ne', 'ne ≠'], ['gt', 'gt >'], ['gte', 'gte ≥'],
  ['lt', 'lt <'], ['lte', 'lte ≤'], ['contains', 'contains'], ['notContains', 'notContains'],
  ['startsWith', 'startsWith'], ['endsWith', 'endsWith'], ['in', 'in'], ['notIn', 'notIn'],
  ['exists', 'exists'], ['notExists', 'notExists'], ['matchRegex', 'matchRegex'], ['notMatchRegex', 'notMatchRegex'],
];

function updIns() {
  if (S.activeTab === 'context') return;
  const ic = document.getElementById('ic');
  if (!ic) return;

  // Edge Inspector
  if (S.selEdge >= 0) {
    const e = S.edges[S.selEdge];
    if (!e) { S.selEdge = -1; updIns(); return; }
    const srcNode = $(e.s);
    const isData = e.flowType !== 'control';
    const subOpts = (isData && srcNode)
      ? outPorts(srcNode).flatMap((p) => [p, ...getPortSubfields(srcNode, p).map((sf) => `${p}.${sf.name}`)])
      : [];
    const listId = `edgeSpOpts_${S.selEdge}`;
    ic.innerHTML = `
      <div class="cfg-card">
        <div class="flex items-center justify-between mb-2">
          <span class="section-label" style="margin:0;color:var(--orange);">Selected Edge #${S.selEdge}</span>
          <span class="node-badge" style="color:var(--orange);">${esc(e.flowType || 'control')}</span>
        </div>
        <div class="space-y-2">
          <div><span class="text-[11px] block mb-1">Source</span><input class="input-box" value="${escAttr(e.s)}" readonly style="opacity:.7"></div>
          <div><span class="text-[11px] block mb-1">Target</span><input class="input-box" value="${escAttr(e.t)}" readonly style="opacity:.7"></div>
          ${(e.sp !== undefined || isData) ? `<div><span class="text-[11px] block mb-1">Source Port (supports .subfield)</span><input class="input-box" ${subOpts.length ? `list="${listId}"` : ''} value="${escAttr(e.sp || '')}" ${isData ? `onchange="updEdgePort(${S.selEdge},'sp',this.value)"` : 'readonly style="opacity:.7"'}>${subOpts.length ? `<datalist id="${listId}">${subOpts.map((o) => `<option value="${escAttr(o)}">`).join('')}</datalist>` : ''}</div>` : ''}
          ${e.tp ? `<div><span class="text-[11px] block mb-1">Target Port</span><input class="input-box" value="${escAttr(e.tp)}" readonly style="opacity:.7"></div>` : ''}
        </div>
      </div>
      <button class="btn btn-danger btn-block" onclick="pushHist();S.edges.splice(${S.selEdge},1);S.selEdge=-1;render();saveGraph();toast('Edge deleted','warn');">
        <i class="fas fa-trash-can"></i> Delete Edge
      </button>`;
    return;
  }

  const n = $(S.selId);
  if (!n) {
    ic.innerHTML = `
      <div class="no-sel">
        <svg width="38" height="38" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5">
          <rect x="3" y="3" width="18" height="18" rx="3"/><circle cx="12" cy="12" r="2"/>
        </svg>
        <span>Click any node or edge to inspect</span>
        <span style="font-size:10px;color:var(--text-dim);">Drag nodes from the left palette or right-click canvas</span>
      </div>`;
    return;
  }

  const d = T(n.type);
  const st = S.nodeStatuses[n.id] || 'idle';
  const dur = S.nodeDurations[n.id];

  let h = `
    <div class="flex items-center justify-between gap-2 mb-3">
      <div class="flex items-center gap-2 min-w-0">
        <i class="${d.ic}" style="color:${d.cl};"></i>
        <span class="font-bold text-xs truncate" style="color:var(--text-focus);">${esc(n.id)}</span>
        <span class="node-badge" style="color:${d.cl};">${esc(d.bd)}</span>
      </div>
      <div class="flex items-center gap-1">
        <button class="btn btn-sm" title="Duplicate (Ctrl+D)" onclick="duplicateNode('${escAttr(n.id)}')"><i class="fas fa-copy"></i></button>
        <button class="btn btn-sm btn-danger" title="Delete (Del)" onclick="delNode('${escAttr(n.id)}')"><i class="fas fa-trash-can"></i></button>
      </div>
    </div>

    <div class="cfg-card">
      <span class="section-label">Node Parameters</span>
      <div class="space-y-2">
        <div>
          <span class="text-[11px] block mb-1">Node ID</span>
          <input class="input-box" value="${escAttr(n.id)}" onchange="updId('${escAttr(n.id)}',this.value)">
        </div>
        <div>
          <span class="text-[11px] block mb-1">Label</span>
          <input class="input-box" value="${escAttr(n.label)}" onchange="updLbl('${escAttr(n.id)}',this.value)">
        </div>
        <div>
          <span class="text-[11px] block mb-1">Type</span>
          <input class="input-box" value="${escAttr(n.type)}" readonly style="opacity:.65">
        </div>
      </div>
    </div>`;

  // Configuration Card
  h += `<div class="cfg-card"><div class="flex items-center justify-between mb-2"><span class="section-label" style="margin:0;">Configuration</span>`;
  if (n.type !== 'Router') {
    h += `<button class="btn btn-sm" onclick="addConfigField('${escAttr(n.id)}')" title="Add config field"><i class="fas fa-plus"></i> Field</button>`;
  }
  h += `</div>`;

  if (n.type === 'Router') {
    if (!n.config) n.config = {};
    if (!Array.isArray(n.config.conditions)) n.config.conditions = [];
    n.config.conditions.forEach((c, i) => { if (!c.output) c.output = `out_${i}`; });
    n.config.conditions.forEach((c, i) => {
      const portName = c.output || `out_${i}`;
      const opSelectHtml = mdSelectHtml({
        key: `router_${n.id}_${i}`,
        value: c.operator || 'eq',
        options: ROUTER_OPS.map(([op, lbl]) => ({ value: op, label: lbl })),
        compact: true,
        style: 'flex:1;',
        onChange: (val) => routerSetCond(n.id, i, 'operator', val),
      });
      h += `
        <div class="p-2 rounded border mb-2" style="border-color:var(--border);background:var(--bg-canvas);font-size:10px;">
          <div class="flex items-center justify-between mb-1.5">
            <span style="color:var(--orange);font-weight:700;font-family:var(--font-mono);">[${esc(portName)}]</span>
            <button class="btn btn-sm btn-danger" style="padding:1px 5px;" onclick="routerDelCond('${escAttr(n.id)}',${i})"><i class="fas fa-times"></i></button>
          </div>
          <div class="flex gap-1 mb-1">
            <input class="input-box" value="${escAttr(c.ref || 'input')}" placeholder="ref (e.g. input)" style="flex:1;font-size:10px;padding:3px 6px;" onchange="routerSetCond('${escAttr(n.id)}',${i},'ref',this.value)">
            ${opSelectHtml}
          </div>
          <input class="input-box" value="${escAttr(c.value ?? '')}" placeholder="value" style="font-size:10px;padding:3px 6px;" onchange="routerSetCond('${escAttr(n.id)}',${i},'value',this.value)">
        </div>`;
    });
    h += `
      <button class="btn btn-sm btn-block mb-2" onclick="routerAddCond('${escAttr(n.id)}')"><i class="fas fa-plus"></i> Add Condition</button>
      <div>
        <span class="text-[11px] block mb-1">Default Branch</span>
        <input class="input-box" value="${escAttr(n.config.default || '')}" placeholder="fallback" onchange="updCfg('${escAttr(n.id)}','default',this.value)">
      </div>`;
  } else {
    const entries = Object.entries(n.config || {});
    if (!entries.length) {
      h += `<div class="text-[11px]" style="color:var(--text-dim);">No config fields. Click <b>+ Field</b> to add one.</div>`;
    } else {
      h += `<div class="space-y-2">`;
      entries.forEach(([k, v]) => {
        h += renderConfigField(n, k, v);
      });
      h += `</div>`;
    }
  }
  h += `</div>`;

  // Ports summary
  const ops = outPorts(n);
  const ips = inpPorts(n);
  h += `
    <div class="cfg-card">
      <span class="section-label">Ports</span>
      <div style="font-size:10px;color:var(--text-dim);font-family:var(--font-mono);line-height:1.6;">
        <div><b>In:</b> ${ips.length ? esc(ips.join(', ')) : '—'}</div>
        <div><b>Out:</b> ${ops.length ? esc(ops.join(', ')) : '—'}</div>
      </div>
    </div>`;

  if (n.type === 'SubGraph') {
    const bundlePath = (n.config && n.config.bundle) ? n.config.bundle : '';
    h += `
      <button class="btn btn-block mb-3" style="border-color:var(--purple);color:var(--purple);"
        onclick="openSubGraph('${escAttr(bundlePath)}')" ${bundlePath ? '' : 'disabled'}>
        <i class="fas fa-external-link-alt"></i> Open SubGraph
      </button>`;
  }

  if (n.type === 'Destructure') {
    const origin = resolveDestructureSource(n.id);
    const originDesc = origin ? `${origin.nodeId}.${origin.portPath}` : 'Unlinked';
    h += `<div class="cfg-card"><div class="text-[10px]" style="color:var(--cyan);">Visual unpack node (${esc(originDesc)}) — compiled into dotted edges on save/run.</div></div>`;
  }

  // Last Execution Output Card
  const lastOut = S.nodeOutputs[n.id];
  const stClr = st === 'completed' ? 'var(--green)' : st === 'failed' ? 'var(--red)' : st === 'running' ? 'var(--orange)' : 'var(--text-dim)';
  h += `
    <div class="cfg-card">
      <div class="flex items-center justify-between mb-2">
        <span class="section-label" style="margin:0;">Last Output</span>
        <div class="flex items-center gap-1.5">
          <span style="font-size:10px;font-weight:700;color:${stClr};">${esc(st)}</span>
          ${dur !== undefined ? `<span class="node-dur">${Math.round(dur)}ms</span>` : ''}
          ${lastOut !== undefined ? `<button class="btn btn-sm" title="Copy JSON" onclick="copyText(JSON.stringify(S.nodeOutputs['${escAttr(n.id)}'],null,2),'Output copied')"><i class="fas fa-copy"></i></button>` : ''}
        </div>
      </div>
      ${
        lastOut !== undefined
          ? `<pre class="output-preview">${esc(typeof lastOut === 'string' ? lastOut : JSON.stringify(lastOut, null, 2))}</pre>`
          : `<div class="text-[10px]" style="color:var(--text-dim);">No execution output captured yet.</div>`
      }
    </div>`;

  ic.innerHTML = h;

  // Fetch backend cached node output on demand if local cache is empty & online
  if (lastOut === undefined && S.apiOnline && normalizeType(n.type) !== 'Destructure') {
    api('GET', `/api/node/${encodeURIComponent(n.id)}`)
      .then((res) => {
        if (res && res.outputs && Object.keys(res.outputs).length && S.selId === n.id) {
          S.nodeOutputs[n.id] = res.outputs;
          updIns();
        }
      })
      .catch(() => {});
  }
}

function renderConfigField(n, k, v) {
  const nid = escAttr(n.id);
  const keyAttr = escAttr(k);
  const delBtn = `<button class="btn btn-sm" style="padding:1px 5px;color:var(--text-dim);" title="Remove field" onclick="removeConfigField('${nid}','${keyAttr}')">&times;</button>`;
  const header = `<div class="flex items-center justify-between mb-1"><span class="text-[11px]" style="color:var(--text-focus);font-family:var(--font-mono);">${esc(k)}</span>${delBtn}</div>`;

  if (typeof v === 'boolean') {
    return `<div>${header}<label class="flex items-center gap-2 text-[11px] cursor-pointer"><input type="checkbox" ${v ? 'checked' : ''} onchange="updCfg('${nid}','${keyAttr}',this.checked)"><span>${v ? 'true' : 'false'}</span></label></div>`;
  }
  if (typeof v === 'number') {
    return `<div>${header}<input type="number" step="any" class="input-box" value="${escAttr(v)}" onchange="updCfg('${nid}','${keyAttr}',this.value===''?0:Number(this.value))"></div>`;
  }
  if (k === 'script_trust_level') {
    const selHtml = mdSelectHtml({
      key: `cfg_${n.id}_${k}`,
      value: v,
      options: [
        { value: 'sandboxed', label: 'sandboxed', desc: 'Restricted AST expression sandbox' },
        { value: 'developer', label: 'developer', desc: 'Standard safe Python subset' },
        { value: 'trusted', label: 'trusted', desc: 'Full local Python runtime' },
      ],
      onChange: (val) => updCfg(n.id, k, val),
    });
    return `<div>${header}${selHtml}</div>`;
  }
  if (n.type === 'Memory_I/O' && k === 'mode') {
    const selHtml = mdSelectHtml({
      key: `cfg_${n.id}_${k}`,
      value: v,
      options: [
        { value: 'read', label: 'read', desc: 'Read stored key from memory' },
        { value: 'write', label: 'write', desc: 'Persist key/value pair' },
        { value: 'delete', label: 'delete', desc: 'Remove key from memory' },
      ],
      onChange: (val) => updCfg(n.id, k, val),
    });
    return `<div>${header}${selHtml}</div>`;
  }
  if (n.type === 'LLM_Task' && k === 'provider') {
    return `<div>${header}<input class="input-box" list="llmProviders" value="${escAttr(v)}" onchange="updCfg('${nid}','${keyAttr}',this.value)"><datalist id="llmProviders"><option value="deepseek"><option value="openai"><option value="anthropic"><option value="openrouter"><option value="qwen"><option value="dashscope"><option value="gemini"><option value="ollama"><option value="groq"><option value="zhipu"><option value="moonshot"></datalist></div>`;
  }
  if (n.type === 'LLM_Task' && k === 'thinking') {
    const selHtml = mdSelectHtml({
      key: `cfg_${n.id}_${k}`,
      value: String(v ?? 'auto'),
      options: [
        { value: 'auto', label: 'auto', desc: 'Use provider/model default behavior' },
        { value: 'on', label: 'on', desc: 'Enable extended thinking / reasoning' },
        { value: 'off', label: 'off', desc: 'Disable extended thinking / reasoning' },
      ],
      onChange: (val) => updCfg(n.id, k, val),
    });
    return `<div>${header}${selHtml}</div>`;
  }
  if (n.type === 'LLM_Task' && k === 'thinking_effort') {
    const selHtml = mdSelectHtml({
      key: `cfg_${n.id}_${k}`,
      value: String(v ?? 'medium'),
      options: [
        { value: 'none', label: 'none', desc: 'Disable reasoning effort' },
        { value: 'minimal', label: 'minimal', desc: 'Minimal reasoning tokens' },
        { value: 'low', label: 'low', desc: 'Low reasoning effort' },
        { value: 'medium', label: 'medium', desc: 'Balanced reasoning effort' },
        { value: 'high', label: 'high', desc: 'High reasoning effort' },
        { value: 'xhigh', label: 'xhigh', desc: 'Maximum reasoning effort' },
      ],
      onChange: (val) => updCfg(n.id, k, val),
    });
    return `<div>${header}${selHtml}</div>`;
  }
  if (n.type === 'LLM_Task' && k === 'dialect') {
    const selHtml = mdSelectHtml({
      key: `cfg_${n.id}_${k}`,
      value: String(v ?? 'auto'),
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
      onChange: (val) => updCfg(n.id, k, val),
    });
    return `<div>${header}${selHtml}</div>`;
  }
  if (n.type === 'LLM_Task' && k === 'tool_choice') {
    return `<div>${header}<input class="input-box" list="llmToolChoices" value="${escAttr(v)}" onchange="updCfg('${nid}','${keyAttr}',this.value)"><datalist id="llmToolChoices"><option value="auto"><option value="none"><option value="required"></datalist></div>`;
  }
  if (typeof v === 'object' && v !== null) {
    return `<div>${header}<textarea class="input-box" rows="3" onchange="updCfgJson('${nid}','${keyAttr}',this.value)">${esc(JSON.stringify(v, null, 2))}</textarea></div>`;
  }
  const strVal = String(v == null ? '' : v);
  const isMultiline = strVal.includes('\n') || strVal.length > 90 || k === 'script' || k === 'system_prompt' || k === 'template';
  if (isMultiline) {
    return `<div>${header}<textarea class="input-box" rows="4" onchange="updCfg('${nid}','${keyAttr}',this.value)">${esc(strVal)}</textarea></div>`;
  }
  return `<div>${header}<input class="input-box" value="${escAttr(strVal)}" onchange="updCfg('${nid}','${keyAttr}',this.value)" onkeydown="if(event.key==='Enter'){event.preventDefault();this.blur();}"></div>`;
}

// Inspector mutators
window.updId = (oldId, newId) => {
  const trimmed = (newId || '').trim();
  if (!trimmed || trimmed === oldId) return;
  if ($(trimmed)) {
    toast(`Node ID "${trimmed}" already exists`, 'warn');
    updIns();
    return;
  }
  const n = $(oldId);
  if (!n) return;
  pushHist();
  n.id = trimmed;
  S.edges.forEach((e) => {
    if (e.s === oldId) e.s = trimmed;
    if (e.t === oldId) e.t = trimmed;
  });
  if (S.nodeOutputs[oldId] !== undefined) {
    S.nodeOutputs[trimmed] = S.nodeOutputs[oldId];
    delete S.nodeOutputs[oldId];
  }
  if (S.selId === oldId) S.selId = trimmed;
  render();
  saveLocalLayout();
  saveGraph();
};

window.updLbl = (id, v) => {
  const n = $(id);
  if (!n) return;
  pushHist();
  n.label = v;
  render();
  saveGraph();
};

window.updEdgePort = (idx, field, val) => {
  const ed = S.edges[idx];
  if (!ed) return;
  const trimmed = (val || '').trim();
  if (!trimmed) return;
  pushHist();
  ed[field] = trimmed;
  render();
  saveGraph();
};

function refreshNodePortsAfterConfig() {
  if (!S.apiOnline || S.activeSubGraphPath) return;
  setTimeout(() => {
    api('GET', '/api/graph').then((data) => {
      if (data && data.nodes) {
        data.nodes.forEach((m) => {
          const el = $(m.id);
          if (el) {
            el.out = m.outputs ? m.outputs.map((p) => p.name) : undefined;
            el.inp = m.inputs ? m.inputs.map((p) => p.name) : undefined;
          }
        });
        render();
      }
    }).catch(() => {});
  }, 450);
}

window.updCfg = (id, k, v) => {
  const n = $(id);
  if (!n) return;
  if (!n.config) n.config = {};
  pushHist();
  n.config[k] = v;
  render();
  saveGraph();
  refreshNodePortsAfterConfig();
};

window.updCfgJson = (id, k, raw) => {
  try {
    const parsed = JSON.parse(raw);
    window.updCfg(id, k, parsed);
  } catch (e) {
    toast(`Invalid JSON for "${k}"`, 'warn');
  }
};

window.addConfigField = (id) => {
  const n = $(id);
  if (!n) return;
  const key = prompt('Enter config field name:');
  if (!key || !key.trim()) return;
  const k = key.trim();
  if (!n.config) n.config = {};
  if (Object.prototype.hasOwnProperty.call(n.config, k)) {
    toast(`Field "${k}" already exists`, 'warn');
    return;
  }
  pushHist();
  n.config[k] = '';
  render();
  saveGraph();
};

window.removeConfigField = (id, k) => {
  const n = $(id);
  if (!n || !n.config) return;
  pushHist();
  delete n.config[k];
  render();
  saveGraph();
};

window.routerAddCond = (id) => {
  const n = $(id);
  if (!n) return;
  pushHist();
  if (!n.config) n.config = {};
  if (!Array.isArray(n.config.conditions)) n.config.conditions = [];
  n.config.conditions.push({ ref: 'input', operator: 'contains', value: '', output: `out_${n.config.conditions.length}` });
  render();
  saveGraph();
};

window.routerSetCond = (id, idx, field, val) => {
  const n = $(id);
  if (!n || !n.config || !Array.isArray(n.config.conditions) || !n.config.conditions[idx]) return;
  pushHist();
  n.config.conditions[idx][field] = val;
  render();
  saveGraph();
};

window.routerDelCond = (id, idx) => {
  const n = $(id);
  if (!n || !n.config || !Array.isArray(n.config.conditions)) return;
  pushHist();
  n.config.conditions.splice(idx, 1);
  n.config.conditions.forEach((cc, ii) => { cc.output = `out_${ii}`; });
  render();
  saveGraph();
};
