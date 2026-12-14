/* Right-side Inspector: Node & Edge properties, Type-aware Config Editor, Router Builder, Outputs */
function updIns() {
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
        <span class="font-semibold text-[13.5px] truncate" style="color:var(--text-focus);">${esc(n.label || n.id)}</span>
        <span class="node-badge" style="color:${d.cl};">${esc(d.bd)}</span>
      </div>
      <div class="flex items-center gap-1">
        <button class="btn btn-sm" title="Duplicate (Ctrl+D)" onclick="duplicateNode('${escAttr(n.id)}')"><i class="fas fa-copy"></i></button>
        <button class="btn btn-sm btn-danger" title="Delete (Del)" onclick="delNode('${escAttr(n.id)}')"><i class="fas fa-trash-can"></i></button>
      </div>
    </div>

    <div class="cfg-card">
      <div class="ins-meta-grid">
        <div>
          <span class="ins-field-lbl">ID</span>
          <input class="input-box" value="${escAttr(n.id)}" onchange="updId('${escAttr(n.id)}',this.value)">
        </div>
        <div>
          <span class="ins-field-lbl">Label</span>
          <input class="input-box" value="${escAttr(n.label)}" onchange="updLbl('${escAttr(n.id)}',this.value)">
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
        <div class="router-rule">
          <div class="router-rule-head">
            <input class="router-branch-inp" value="${escAttr(portName)}" placeholder="branch name" title="Edit output port name" onchange="routerRenameOut('${escAttr(n.id)}',${i},this.value)" onkeydown="if(event.key==='Enter'){event.preventDefault();this.blur();}">
            <button type="button" class="ins-icon-rm" title="Remove branch" onclick="routerDelCond('${escAttr(n.id)}',${i})"><i class="fas fa-trash-can"></i></button>
          </div>
          <div class="router-rule-expr">
            <input class="input-box" value="${escAttr(c.ref || 'input')}" placeholder="ref" onchange="routerSetCond('${escAttr(n.id)}',${i},'ref',this.value)">
            ${opSelectHtml}
          </div>
          <input class="input-box" value="${escAttr(c.value ?? '')}" placeholder="value" onchange="routerSetCond('${escAttr(n.id)}',${i},'value',this.value)">
        </div>`;
    });
    h += `
      <button type="button" class="router-add-btn" onclick="routerAddCond('${escAttr(n.id)}')"><i class="fas fa-plus"></i> Add Condition</button>
      <div class="mt-3">
        <span class="ins-field-lbl">Default Branch</span>
        <input class="input-box" value="${escAttr(n.config.default || '')}" placeholder="fallback" onchange="routerSetDefault('${escAttr(n.id)}',this.value)" onkeydown="if(event.key==='Enter'){event.preventDefault();this.blur();}">
      </div>`;
  } else {
    const normT = normalizeType(n.type);
    const cfgObj = Object.assign({}, n.config || {});
    if ((normT === 'Storage' || normT === 'Context') && !Object.prototype.hasOwnProperty.call(cfgObj, 'mode')) {
      cfgObj.mode = 'read';
    }
    if (normT === 'Context' && !Object.prototype.hasOwnProperty.call(cfgObj, 'key')) {
      cfgObj.key = '';
    }
    const entries = Object.entries(cfgObj);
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

  if (n.type === 'SubGraph') {
    const bundlePath = (n.config && n.config.bundle) ? n.config.bundle : '';
    h += `
      <button class="btn btn-block mb-3" style="border-color:var(--purple);color:var(--purple);"
        onclick="openSubGraph('${escAttr(bundlePath)}')" ${bundlePath ? '' : 'disabled'}>
        <i class="fas fa-external-link-alt"></i> Open SubGraph
      </button>`;
  }

  // Last Execution Output Card (only shown once node has run or produced output)
  const lastOut = S.nodeOutputs[n.id];
  if (lastOut !== undefined || st !== 'idle') {
    const mdCandidate = lastOut !== undefined && typeof extractMarkdownText === 'function' ? extractMarkdownText(lastOut) : null;
    const useMdView = Boolean(S.inspectorMd && mdCandidate && typeof renderMarkdown === 'function');
    const stClr = st === 'completed' ? 'var(--green)' : st === 'failed' ? 'var(--red)' : st === 'running' ? 'var(--orange)' : 'var(--text-dim)';
    h += `
      <div class="cfg-card">
        <div class="flex items-center justify-between mb-2">
          <span class="section-label" style="margin:0;">Output</span>
          <div class="flex items-center gap-1.5">
            <span style="font-size:11px;font-weight:600;color:${stClr};">${esc(st)}</span>
            ${dur !== undefined ? `<span class="node-dur">${Math.round(dur)}ms</span>` : ''}
            ${mdCandidate ? `<button class="btn btn-sm ${S.inspectorMd ? 'active' : ''}" style="padding:1px 6px;font-size:10px;" title="Toggle Markdown / JSON" onclick="S.inspectorMd=!S.inspectorMd;updIns();">${S.inspectorMd ? 'MD' : 'JSON'}</button>` : ''}
            ${lastOut !== undefined ? `<button class="btn btn-sm" title="Copy JSON" onclick="copyText(JSON.stringify(S.nodeOutputs['${escAttr(n.id)}'],null,2),'Output copied')"><i class="fas fa-copy"></i></button>` : ''}
          </div>
        </div>
        ${
          lastOut !== undefined
            ? (useMdView
                ? `<div class="output-preview md-preview-box">${renderMarkdown(mdCandidate)}</div>`
                : `<pre class="output-preview">${esc(typeof lastOut === 'string' ? lastOut : JSON.stringify(lastOut, null, 2))}</pre>`)
            : ''
        }
      </div>`;
  }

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

function getAvailableCtxKeyOptions() {
  const map = new Map();
  const addKey = (key, desc) => {
    const k = String(key || '').trim();
    if (!k) return;
    if (!map.has(k)) map.set(k, { value: k, label: k, desc: desc || '' });
  };
  // 1. Live runtime ctx keys (if fetched)
  const rawCtx = (typeof _lastContextObj !== 'undefined' && _lastContextObj && _lastContextObj.ctx) ? _lastContextObj.ctx : null;
  if (rawCtx && typeof rawCtx === 'object') {
    const predMounts = (typeof getPredictedCtxMounts === 'function')
      ? getPredictedCtxMounts(typeof _lastContextObj !== 'undefined' ? _lastContextObj : {})
      : {};
    Object.entries(rawCtx).forEach(([k, v]) => {
      if (v && typeof v === 'object' && !Array.isArray(v) && Object.prototype.hasOwnProperty.call(predMounts, k)) {
        Object.keys(v).forEach((subK) => addKey(`${k}.${subK}`, `live · /${k}`));
      } else {
        addKey(k, 'live · /');
      }
    });
  }
  // 2. Predicted ctx keys (backend + live canvas S.nodes)
  if (typeof getPredictedCtxMounts === 'function') {
    const pred = getPredictedCtxMounts(typeof _lastContextObj !== 'undefined' ? _lastContextObj : {});
    Object.entries(pred || {}).forEach(([mount, keysObj]) => {
      if (mount === 'nodeOutputs' || mount === 'global') return;
      Object.entries(keysObj || {}).forEach(([k, info]) => {
        const fullKey = mount === '/' ? k : `${mount}.${k}`;
        const hint = [info && info.type && info.type !== 'any' ? info.type : '', (info && info.modes ? info.modes.join('/') : '')].filter(Boolean).join(' · ');
        addKey(fullKey, hint || `predicted · ${mount}`);
        (info && info.paths || []).forEach((p) => addKey(mount === '/' ? p : `${mount}.${p}`, 'path'));
      });
    });
  }
  return Array.from(map.values());
}

function openCtxKeyDropdown(triggerEl, nodeId, fieldKey) {
  const n = $(nodeId);
  const curVal = n && n.config ? String(n.config[fieldKey] ?? '') : '';
  const opts = getAvailableCtxKeyOptions();
  if (!opts.length) {
    toast('No existing Ctx keys yet — type a new key directly', 'info');
    return;
  }
  if (typeof openMdMenu === 'function') {
    openMdMenu(triggerEl, opts, curVal, (val) => {
      updCfg(nodeId, fieldKey, val);
    });
  }
}

async function openLlmProviderDropdown(triggerEl, nodeId, fieldKey) {
  const n = $(nodeId);
  const curVal = n && n.config ? String(n.config[fieldKey] ?? '') : '';
  let opts = [];
  if (S.apiOnline) {
    try {
      const res = await api('GET', '/api/llm/providers');
      if (res && Array.isArray(res.providers)) {
        opts = res.providers.map((p) => ({
          value: p.name,
          label: p.name,
          desc: p.configured
            ? `configured${p.defaultModel ? ` · ${p.defaultModel}` : ''}`
            : (p.baseUrl || 'preset'),
        }));
      }
    } catch (_) {}
  }
  if (!opts.length) {
    const schema = (typeof getConfigFieldSchema === 'function') ? getConfigFieldSchema('LLM_Task', 'provider') : null;
    const sugs = (schema && Array.isArray(schema.suggestions)) ? schema.suggestions : ['deepseek', 'openai', 'anthropic'];
    opts = sugs.map((s) => ({ value: s, label: s, desc: 'preset' }));
  }
  if (typeof openMdMenu === 'function') {
    openMdMenu(triggerEl, opts, curVal, (val) => {
      updCfg(nodeId, fieldKey, val);
    });
  }
}

async function openLlmModelDropdown(triggerEl, nodeId, fieldKey) {
  const n = $(nodeId);
  const curVal = n && n.config ? String(n.config[fieldKey] ?? '') : '';
  const provider = (n && n.config && n.config.provider) ? String(n.config.provider).trim() : 'deepseek';
  if (!S.apiOnline) {
    toast('Backend offline — enter model ID directly', 'info');
    return;
  }
  const origHtml = triggerEl.innerHTML;
  triggerEl.innerHTML = '<i class="fas fa-spinner fa-spin"></i>';
  triggerEl.disabled = true;
  try {
    const res = await api('GET', `/api/llm/models?provider=${encodeURIComponent(provider)}`);
    const details = (res && Array.isArray(res.details) && res.details.length)
      ? res.details
      : ((res && Array.isArray(res.models)) ? res.models.map((m) => ({ id: m, name: m })) : []);
    if (!details.length) {
      toast((res && res.error) ? `No models found: ${res.error}` : `No models found for ${provider}`, 'warn');
      return;
    }
    const defaultModel = (res && res.defaultModel) ? String(res.defaultModel) : '';
    const srcTag = (res && res.source === 'remote') ? 'live' : 'fallback';
    const opts = details.map((m) => {
      const mid = String(m.id || '');
      const parts = [];
      if (mid === defaultModel) parts.push('default');
      if (m.type && m.type !== 'chat') parts.push(m.type);
      if (m.name && m.name !== mid) parts.push(m.name);
      parts.push(srcTag);
      return { value: mid, label: mid, desc: parts.join(' · ') };
    });
    if (res && res.source !== 'remote' && res.error) {
      toast(`Using fallback model list (${res.error})`, 'warn');
    }
    if (typeof openMdMenu === 'function') {
      openMdMenu(triggerEl, opts, curVal, (val) => {
        updCfg(nodeId, fieldKey, val);
      });
    }
  } catch (e) {
    toast(`Failed to fetch models: ${e && e.message ? e.message : e}`, 'warn');
  } finally {
    triggerEl.innerHTML = origHtml;
    triggerEl.disabled = false;
  }
}

function renderConfigField(n, k, v) {
  const nid = escAttr(n.id);
  const keyAttr = escAttr(k);
  const normType = normalizeType(n.type);
  const fieldSchema = (typeof getConfigFieldSchema === 'function') ? getConfigFieldSchema(n.type, k) : null;
  const descTitle = fieldSchema && fieldSchema.description ? ` title="${escAttr(fieldSchema.description)}"` : '';
  const delBtn = `<button type="button" class="ins-icon-rm cfg-field-del" title="Remove field" onclick="removeConfigField('${nid}','${keyAttr}')"><i class="fas fa-trash-can"></i></button>`;
  const header = `<div class="flex items-center justify-between mb-1"><span class="ins-field-lbl" style="margin:0;font-family:var(--font-mono);"${descTitle}>${esc(k)}</span>${delBtn}</div>`;

  // Editable Ctx key combobox: pick existing/predicted Ctx key OR type a new key directly
  if ((normType === 'Context' && k === 'key') || (normType === 'Prompt_Builder' && k === 'history')) {
    return `<div class="cfg-field">${header}<div class="ctx-combo-wrap"><input class="input-box ctx-combo-input" value="${escAttr(v ?? '')}" placeholder="Context key" onchange="updCfg('${nid}','${keyAttr}',this.value)"><button type="button" class="ctx-combo-btn" title="Choose existing Ctx key" onclick="event.stopPropagation();openCtxKeyDropdown(this,'${nid}','${keyAttr}')"><i class="fas fa-chevron-down"></i></button></div></div>`;
  }
  if (normType === 'LLM_Task' && k === 'provider') {
    return `<div class="cfg-field">${header}<div class="ctx-combo-wrap"><input class="input-box ctx-combo-input" value="${escAttr(v ?? '')}" placeholder="Provider" onchange="updCfg('${nid}','${keyAttr}',this.value)"><button type="button" class="ctx-combo-btn" title="Choose LLM provider" onclick="event.stopPropagation();openLlmProviderDropdown(this,'${nid}','${keyAttr}')"><i class="fas fa-chevron-down"></i></button></div></div>`;
  }
  if (normType === 'LLM_Task' && k === 'model') {
    return `<div class="cfg-field">${header}<div class="ctx-combo-wrap"><input class="input-box ctx-combo-input" value="${escAttr(v ?? '')}" placeholder="Model ID" onchange="updCfg('${nid}','${keyAttr}',this.value)"><button type="button" class="ctx-combo-btn" title="Fetch models from provider" onclick="event.stopPropagation();openLlmModelDropdown(this,'${nid}','${keyAttr}')"><i class="fas fa-chevron-down"></i></button></div></div>`;
  }

  if (fieldSchema && fieldSchema.widget === 'select' && Array.isArray(fieldSchema.options)) {
    const selHtml = mdSelectHtml({
      key: `cfg_${n.id}_${k}`,
      value: String(v ?? fieldSchema.default ?? ''),
      options: fieldSchema.options,
      onChange: (val) => updCfg(n.id, k, val),
    });
    return `<div class="cfg-field">${header}${selHtml}</div>`;
  }
  if (fieldSchema && fieldSchema.widget === 'datalist' && Array.isArray(fieldSchema.suggestions)) {
    const listId = `cfgList_${escAttr(normalizeType(n.type))}_${keyAttr}`;
    const optsHtml = fieldSchema.suggestions.map((s) => `<option value="${escAttr(s)}">`).join('');
    return `<div class="cfg-field">${header}<input class="input-box" list="${listId}" value="${escAttr(v ?? '')}" onchange="updCfg('${nid}','${keyAttr}',this.value)"><datalist id="${listId}">${optsHtml}</datalist></div>`;
  }
  if (typeof v === 'boolean' || (fieldSchema && fieldSchema.type === 'boolean')) {
    const checked = Boolean(v);
    return `<div class="cfg-field">${header}<label class="flex items-center gap-2 text-[11px] cursor-pointer"><input type="checkbox" ${checked ? 'checked' : ''} onchange="updCfg('${nid}','${keyAttr}',this.checked)"><span>${checked ? 'true' : 'false'}</span></label></div>`;
  }
  if (typeof v === 'number' || (fieldSchema && fieldSchema.type === 'number')) {
    return `<div class="cfg-field">${header}<input type="number" step="any" class="input-box" value="${escAttr(v ?? fieldSchema?.default ?? 0)}" onchange="updCfg('${nid}','${keyAttr}',this.value===''?0:Number(this.value))"></div>`;
  }
  if (Array.isArray(v) && v.every((x) => typeof x === 'string')) {
    const rowsHtml = v.map((item, idx) =>
      `<div class="cfg-list-row"><input class="input-box" value="${escAttr(item)}" onchange="updCfgListItem('${nid}','${keyAttr}',${idx},this.value)" onkeydown="if(event.key==='Enter'){event.preventDefault();this.blur();}"><button type="button" class="ins-icon-rm cfg-list-rm" title="Remove" onclick="rmCfgListItem('${nid}','${keyAttr}',${idx})"><i class="fas fa-trash-can"></i></button></div>`
    ).join('');
    return `<div class="cfg-field">${header}<div class="cfg-list-stack">${rowsHtml}<button type="button" class="btn btn-sm" style="align-self:flex-start;" onclick="addCfgListItem('${nid}','${keyAttr}')"><i class="fas fa-plus"></i> Add</button></div></div>`;
  }
  if (typeof v === 'object' && v !== null) {
    return `<div class="cfg-field">${header}<textarea class="input-box" rows="3" onchange="updCfgJson('${nid}','${keyAttr}',this.value)">${esc(JSON.stringify(v, null, 2))}</textarea></div>`;
  }
  const strVal = String(v == null ? '' : v);
  const isMultiline = (fieldSchema && fieldSchema.widget === 'textarea')
    || strVal.includes('\n')
    || strVal.length > 90
    || k === 'script'
    || k === 'system_prompt'
    || k === 'template';
  if (isMultiline) {
    return `<div class="cfg-field">${header}<textarea class="input-box" rows="4" onchange="updCfg('${nid}','${keyAttr}',this.value)">${esc(strVal)}</textarea></div>`;
  }
  return `<div class="cfg-field">${header}<input class="input-box" value="${escAttr(strVal)}" onchange="updCfg('${nid}','${keyAttr}',this.value)" onkeydown="if(event.key==='Enter'){event.preventDefault();this.blur();}"></div>`;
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

window.inferScriptNodePorts = (node) => {
  if (!node || !S.apiOnline || normalizeType(node.type) !== 'Script_Node') return;
  const cfg = node.config || {};
  api('POST', '/api/script/infer', {
    script: cfg.script || '',
    function: cfg.function || '',
    subPath: S.activeSubGraphPath || '',
  }).then((res) => {
    if (!res) return;
    const cur = $(node.id);
    if (!cur) return;
    cur.inp = (Array.isArray(res.inputs) && res.inputs.length)
      ? res.inputs.map((p) => p.name)
      : undefined;
    cur.inferredResultKeys = Array.isArray(res.inferredResultKeys)
      ? [...res.inferredResultKeys]
      : [];
    render();
  }).catch(() => {});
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
            if (Array.isArray(m.inferredResultKeys)) {
              el.inferredResultKeys = [...m.inferredResultKeys];
            }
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
  if ((k === 'script' || k === 'function') && normalizeType(n.type) === 'Script_Node') {
    n.inferredResultKeys = undefined;
    n.inp = undefined;
    inferScriptNodePorts(n);
  }
  render();
  saveGraph();
  refreshNodePortsAfterConfig();
};

window.updCfgListItem = (id, k, idx, val) => {
  const n = $(id);
  if (!n) return;
  const cur = Array.isArray(n.config && n.config[k]) ? [...n.config[k]] : [];
  const trimmed = String(val || '').trim();
  if (!trimmed) {
    cur.splice(idx, 1);
  } else {
    cur[idx] = trimmed;
  }
  updCfg(id, k, cur);
};

window.rmCfgListItem = (id, k, idx) => {
  const n = $(id);
  if (!n) return;
  const cur = Array.isArray(n.config && n.config[k]) ? [...n.config[k]] : [];
  cur.splice(idx, 1);
  updCfg(id, k, cur);
};

window.addCfgListItem = (id, k) => {
  const n = $(id);
  if (!n) return;
  const cur = Array.isArray(n.config && n.config[k]) ? [...n.config[k]] : [];
  cur.push('');
  if (!n.config) n.config = {};
  n.config[k] = cur;
  updIns();
  const inputs = document.querySelectorAll('#ic .cfg-list-row .input-box');
  if (inputs.length) inputs[inputs.length - 1].focus();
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
  const used = new Set(n.config.conditions.map((c) => c.output).filter(Boolean));
  if (n.config.default) used.add(String(n.config.default).trim());
  let idx = 0;
  while (used.has(`out_${idx}`)) idx += 1;
  n.config.conditions.push({ ref: 'input', operator: 'contains', value: '', output: `out_${idx}` });
  n.out = undefined;
  render();
  saveGraph();
};

window.routerRenameOut = (id, idx, rawName) => {
  const n = $(id);
  if (!n || !n.config || !Array.isArray(n.config.conditions) || !n.config.conditions[idx]) return;
  const newName = (rawName || '').trim();
  const oldName = n.config.conditions[idx].output || `out_${idx}`;
  if (!newName) {
    toast('Router output port name cannot be empty', 'warn');
    updIns();
    return;
  }
  if (newName === oldName) return;
  const conflict = n.config.conditions.some((c, i) => i !== idx && c.output === newName)
    || (n.config.default && String(n.config.default).trim() === newName);
  if (conflict) {
    toast(`Output port "${newName}" already exists on this Router`, 'warn');
    updIns();
    return;
  }
  pushHist();
  n.config.conditions[idx].output = newName;
  S.edges.forEach((e) => {
    if (e.s === n.id && e.sp === oldName) e.sp = newName;
  });
  n.out = undefined;
  render();
  saveGraph();
  refreshNodePortsAfterConfig();
};

window.routerSetDefault = (id, rawVal) => {
  const n = $(id);
  if (!n) return;
  if (!n.config) n.config = {};
  const newName = (rawVal || '').trim();
  const oldName = (n.config.default || '').trim();
  if (newName === oldName) return;
  if (newName && Array.isArray(n.config.conditions) && n.config.conditions.some((c) => c.output === newName)) {
    toast(`Output port "${newName}" already exists on this Router`, 'warn');
    updIns();
    return;
  }
  pushHist();
  n.config.default = newName;
  if (oldName && newName) {
    S.edges.forEach((e) => {
      if (e.s === n.id && e.sp === oldName) e.sp = newName;
    });
  }
  n.out = undefined;
  render();
  saveGraph();
  refreshNodePortsAfterConfig();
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
  n.out = undefined;
  render();
  saveGraph();
};
