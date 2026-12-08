/* Left Palette & File Tree, Context Tree, Timeline Gantt, Collapsible/Resizable Terminal */
let _ctxTimer = null;
let _timelineTimer = null;
let _ctxFilter = '';
let _lastContextObj = null;

// ─── Left Sidebar: Node Palette & File Tree ───
const CATEGORY_META = [
  ['Sources', 'fa-circle-arrow-right'],
  ['Logic', 'fa-gears'],
  ['Control Flow', 'fa-code-fork'],
  ['Data & State', 'fa-database'],
  ['Output & VFS', 'fa-plug'],
];

function renderPalette(query = '') {
  const panel = document.getElementById('nodesPanel');
  if (!panel) return;
  const q = query.trim().toLowerCase();
  let html = '';
  let totalShown = 0;

  CATEGORY_META.forEach(([cat, icon]) => {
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
    html = `<div class="text-center py-6 text-[11px]" style="color:var(--text-dim);">No nodes match "${esc(query)}"</div>`;
  }
  panel.innerHTML = html;
}

function switchLeftTab(tab) {
  S.leftTab = tab;
  const nb = document.getElementById('tabNodesBtn');
  const fb = document.getElementById('tabFilesBtn');
  const np = document.getElementById('nodesWrap');
  const fp = document.getElementById('filesWrap');
  if (!nb || !fb || !np || !fp) return;
  nb.classList.toggle('active', tab === 'nodes');
  fb.classList.toggle('active', tab === 'files');
  np.style.display = tab === 'nodes' ? 'flex' : 'none';
  fp.style.display = tab === 'files' ? 'flex' : 'none';
  if (tab === 'files') fetchFileTree();
}

async function fetchFileTree(force = false) {
  if (S.fileTreeData && !force) {
    renderFileTree(S.fileTreeData);
    return;
  }
  const root = document.getElementById('fileTreeRoot');
  if (!root) return;
  root.innerHTML = '<div class="flex justify-center py-4 text-[11px]" style="color:var(--text-dim);"><i class="fas fa-spinner fa-spin mr-2"></i>Loading files...</div>';
  try {
    const data = await api('GET', '/api/bundle/tree');
    S.fileTreeData = data;
    if (!S.bundleRootName) S.bundleRootName = data.root || 'bundle';
    renderFileTree(data);
    renderBreadcrumb();
  } catch (e) {
    root.innerHTML = '<div class="flex justify-center py-4 text-[11px]" style="color:var(--red);">Failed to load bundle files</div>';
  }
}

function refreshFileTree() {
  fetchFileTree(true);
}

function renderFileTree(data) {
  const root = document.getElementById('fileTreeRoot');
  if (!root) return;
  if (!data || !data.tree || !data.tree.length) {
    root.innerHTML = '<div class="flex justify-center py-4 text-[11px]" style="color:var(--text-dim);">Empty bundle</div>';
    return;
  }
  const filter = (document.getElementById('fileSearchInput')?.value || '').trim().toLowerCase();
  let html = '<div class="file-tree">';
  html += `<div class="file-tree-item" onclick="toggleTreeItem(this)">
    <span class="file-tree-toggle expanded">▶</span>
    <span class="file-tree-icon"><i class="fas fa-folder-open" style="color:var(--orange);font-size:10px;"></i></span>
    <span class="file-tree-name dir">${esc(data.root || 'bundle')}/</span>
  </div>`;
  html += '<div class="file-tree-children open" id="ftRoot">';
  html += renderTreeItems(data.tree, 1, filter);
  html += '</div></div>';
  root.innerHTML = html;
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
  items.forEach((item) => {
    if (!treeItemMatches(item, filter)) return;
    if (item.type === 'dir') {
      const isAgrc = item.name.endsWith('.agrc');
      const title = isAgrc ? ' title="Double-click to open sub-graph"' : '';
      const ondbl = isAgrc ? ` ondblclick="loadSubGraph('${escAttr(item.path)}')"` : '';
      const openCls = filter ? ' open' : '';
      const expCls = filter ? ' expanded' : '';
      h += `<div class="file-tree-item" style="padding-left:${8 + depth * 14}px;" onclick="toggleTreeItem(this)"${ondbl}${title}>
        <span class="file-tree-toggle${expCls}">▶</span>
        <span class="file-tree-icon">${isAgrc ? '<i class="fas fa-link" style="color:var(--cyan);font-size:10px;"></i>' : '<i class="fas fa-folder" style="color:var(--orange);font-size:10px;"></i>'}</span>
        <span class="file-tree-name dir">${esc(item.name)}${isAgrc ? '' : '/'}</span>
      </div>`;
      h += `<div class="file-tree-children${openCls}">${item.children && item.children.length ? renderTreeItems(item.children, depth + 1, filter) : ''}</div>`;
    } else {
      const isAct = S.currentFilePath === item.path ? ' active' : '';
      h += `<div class="file-tree-item${isAct}" data-fpath="${escAttr(item.path)}" style="padding-left:${8 + depth * 14}px;" onclick="openFileEditor('${escAttr(item.path)}')">
        <span class="file-tree-toggle" style="visibility:hidden;">▶</span>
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
    js: '<i class="fab fa-js" style="color:#f7df1e;font-size:10px;"></i>',
    json: '<i class="fas fa-cog" style="color:#64748b;font-size:10px;"></i>',
    pt: '<i class="fas fa-file-lines" style="color:#98c379;font-size:10px;"></i>',
    py: '<i class="fab fa-python" style="color:#3572A5;font-size:10px;"></i>',
    yaml: '<i class="fas fa-file" style="color:#6c5ce7;font-size:10px;"></i>',
    yml: '<i class="fas fa-file" style="color:#6c5ce7;font-size:10px;"></i>',
    md: '<i class="fas fa-file-lines" style="color:#4b89e3;font-size:10px;"></i>',
    txt: '<i class="fas fa-file-lines" style="color:#8a939d;font-size:10px;"></i>',
    agrc: '<i class="fas fa-box-archive" style="color:var(--orange);font-size:10px;"></i>',
  };
  return icons[ext] || '<i class="fas fa-file" style="color:#8a939d;font-size:10px;"></i>';
}

function toggleTreeItem(el) {
  const toggle = el.querySelector('.file-tree-toggle');
  const children = el.nextElementSibling;
  if (children && children.classList.contains('file-tree-children')) {
    const isOpen = children.classList.toggle('open');
    if (toggle) toggle.classList.toggle('expanded', isOpen);
    const icon = el.querySelector('.file-tree-icon i');
    if (icon && (icon.classList.contains('fa-folder') || icon.classList.contains('fa-folder-open'))) {
      icon.className = isOpen ? 'fas fa-folder-open' : 'fas fa-folder';
    }
  }
}

// ─── Right Sidebar Tabs ───
function switchTab(tab) {
  S.activeTab = tab;
  if (_ctxTimer) { clearInterval(_ctxTimer); _ctxTimer = null; }
  if (_timelineTimer) { clearInterval(_timelineTimer); _timelineTimer = null; }

  const ti = document.getElementById('tabInspector');
  const tc = document.getElementById('tabContext');
  const tt = document.getElementById('tabTimeline');
  const ic = document.getElementById('ic');
  const cp = document.getElementById('contextPanel');
  const tp = document.getElementById('timelinePanel');

  if (ti) ti.classList.toggle('active', tab === 'inspector');
  if (tc) tc.classList.toggle('active', tab === 'context');
  if (tt) tt.classList.toggle('active', tab === 'timeline');

  if (ic) ic.style.display = tab === 'inspector' ? 'block' : 'none';
  if (cp) cp.style.display = tab === 'context' ? 'block' : 'none';
  if (tp) tp.style.display = tab === 'timeline' ? 'block' : 'none';

  if (tab === 'inspector') {
    updIns();
  } else if (tab === 'context') {
    showContext(false);
    _ctxTimer = setInterval(() => showContext(true), 4000);
  } else if (tab === 'timeline') {
    renderTimeline(false);
    _timelineTimer = setInterval(() => renderTimeline(true), 4000);
  }
}

// ─── Context Panel ───
function yamlTree(k, v, indent, path) {
  const pfx = '<span style="color:#808080;">-</span> ';
  const ek = esc(k);
  const key = k.startsWith('- ')
    ? `${pfx}<span style="color:#9CDCFE;">${esc(k.slice(2))}</span>`
    : `<span style="color:#9CDCFE;">${ek}</span>`;
  const pad = `padding-left:${14 * indent}px;`;
  const id = path ? `_c${escAttr(path).replace(/[^a-z0-9]/gi, '_')}` : '';

  if (v === null || v === undefined) {
    return `<div class="ctx-l" style="${pad}"><span class="ctx-d"></span>${key}: <span style="color:#6A9955;font-style:italic;">null</span></div>`;
  }
  if (typeof v === 'string') {
    const disp = v.length > 500 ? `${v.substring(0, 500)}...` : v;
    return `<div class="ctx-l" style="${pad}"><span class="ctx-d"></span>${key}: <span style="color:#CE9178;">"${esc(disp)}"</span></div>`;
  }
  if (typeof v === 'number') {
    return `<div class="ctx-l" style="${pad}"><span class="ctx-d"></span>${key}: <span style="color:#B5CEA8;">${v}</span></div>`;
  }
  if (typeof v === 'boolean') {
    return `<div class="ctx-l" style="${pad}"><span class="ctx-d"></span>${key}: <span style="color:#569CD6;">${v}</span></div>`;
  }
  if (Array.isArray(v)) {
    if (!v.length) return `<div class="ctx-l" style="${pad}"><span class="ctx-d"></span>${key}: <span style="color:#808080;">[]</span></div>`;
    let r = `<div class="ctx-l" style="${pad}"><span class="ctx-a ctx-o" onclick="var b=document.getElementById('${id}');b.hidden=!b.hidden;this.classList.toggle('ctx-o');"></span>${key}: <span style="color:#808080;">[<span style="color:#9CDCFE;">${v.length}</span>]</span></div><div id="${id}" class="ctx-b" hidden>`;
    v.forEach((item, idx) => {
      if (typeof item === 'object' && item !== null) {
        Object.keys(item).forEach((k2, i) => {
          r += yamlTree((i === 0 ? '- ' : '  ') + k2, item[k2], indent + 1, `${path}_${idx}_${k2}`);
        });
      } else {
        r += yamlTree('- ', item, indent + 1, `${path}_${idx}`);
      }
    });
    return `${r}</div>`;
  }
  if (typeof v === 'object') {
    const ks = Object.keys(v);
    if (!ks.length) return `<div class="ctx-l" style="${pad}"><span class="ctx-d"></span>${key}: <span style="color:#808080;">{}</span></div>`;
    let r = `<div class="ctx-l" style="${pad}"><span class="ctx-a ctx-o" onclick="var b=document.getElementById('${id}');b.hidden=!b.hidden;this.classList.toggle('ctx-o');"></span>${key}: <span style="color:#808080;">{<span style="color:#9CDCFE;">${ks.length}</span>}</span></div><div id="${id}" class="ctx-b" hidden>`;
    ks.forEach((k2) => { r += yamlTree(k2, v[k2], indent + 1, `${path}_${k2}`); });
    return `${r}</div>`;
  }
  return `<div class="ctx-l" style="${pad}"><span class="ctx-d"></span>${key}: <span>${esc(v)}</span></div>`;
}

function fmtYaml(obj, filterQ = '') {
  const q = filterQ.trim().toLowerCase();
  const entries = Object.entries(obj).filter(([k, v]) => {
    if (!q) return true;
    return k.toLowerCase().includes(q) || JSON.stringify(v).toLowerCase().includes(q);
  });
  if (!entries.length) return '';
  let r = '<div class="font-mono text-[11px]">';
  entries.forEach(([k, v]) => { r += yamlTree(k, v, 0, k); });
  return `${r}</div>`;
}

function expandAllCtx(open) {
  const cp = document.getElementById('contextTreeBody');
  if (!cp) return;
  cp.querySelectorAll('.ctx-b').forEach((b) => {
    if (open) b.removeAttribute('hidden');
    else b.setAttribute('hidden', '');
    const arrow = b.previousElementSibling?.querySelector('.ctx-a');
    if (arrow) arrow.classList.toggle('ctx-o', !open);
  });
}

async function resetSessionState() {
  if (!S.apiOnline) { toast('Backend offline', 'warn'); return; }
  try {
    await api('POST', '/api/session/reset');
    clearExecutionVisuals(true);
    _lastContextObj = null;
    if (S.activeTab === 'context') showContext(false);
    if (S.activeTab === 'inspector') updIns();
    toast('Session state reset', 'success');
    log('[SESSION] Reset global & local state', 'var(--cyan)');
  } catch (e) {
    toast(`Reset failed: ${e.message}`, 'warn');
  }
}

async function showContext(silent = false) {
  const cp = document.getElementById('contextPanel');
  if (!cp) return;
  const bodyEl = document.getElementById('contextTreeBody');
  const expanded = [];
  const prevScroll = silent && cp ? cp.scrollTop : 0;
  if (silent && bodyEl) {
    bodyEl.querySelectorAll('.ctx-b:not([hidden])').forEach((b) => { if (b.id) expanded.push(b.id); });
  }
  if (!silent && bodyEl) {
    bodyEl.innerHTML = '<div class="flex justify-center py-6 text-[11px]" style="color:var(--text-dim);"><i class="fas fa-spinner fa-spin mr-2"></i>Loading context...</div>';
  }
  try {
    const data = await api('GET', '/api/context');
    const merged = {};
    if (data && data.global && Object.keys(data.global).length) {
      merged.global = data.global;
    }
    const outputs = data?.nodeOutputs || {};
    if (Object.keys(outputs).length) {
      merged.nodeOutputs = outputs;
    } else if (data && data.local && Object.keys(data.local).length) {
      merged.local = data.local;
    }
    _lastContextObj = merged;
    renderContextTree(expanded, prevScroll);
  } catch (e) {
    if (bodyEl) {
      bodyEl.innerHTML = '<div class="no-sel"><span style="color:var(--red);">Failed to load context</span></div>';
    }
  }
}

function renderContextTree(expanded = [], prevScroll = 0) {
  const bodyEl = document.getElementById('contextTreeBody');
  const cp = document.getElementById('contextPanel');
  if (!bodyEl) return;
  if (!_lastContextObj || !Object.keys(_lastContextObj).length) {
    bodyEl.innerHTML = `<div class="no-sel"><svg width="36" height="36" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5"><circle cx="12" cy="12" r="8"/><path d="M12 8v4l3 3"/></svg><span>No context data yet<br><span style="font-size:10px;color:var(--text-dim);">Run the graph to inspect live state</span></span></div>`;
    return;
  }
  const treeHtml = fmtYaml(_lastContextObj, _ctxFilter);
  bodyEl.innerHTML = treeHtml || `<div class="text-center py-6 text-[11px]" style="color:var(--text-dim);">No keys match "${esc(_ctxFilter)}"</div>`;
  if (expanded.length) {
    expanded.forEach((id) => {
      const b = document.getElementById(id);
      if (b) {
        b.removeAttribute('hidden');
        const a = b.previousElementSibling?.querySelector('.ctx-a');
        if (a) a.classList.remove('ctx-o');
      }
    });
  }
  if (prevScroll > 0 && cp) requestAnimationFrame(() => { cp.scrollTop = prevScroll; });
}

// ─── Timeline Panel (Trace Waterfall + Execution History) ───
async function selectExecutionTrace(execId) {
  S.selectedExecId = execId;
  S.expandedTraceIdx = -1;
  await renderTimeline(false);
}

function toggleTraceSpan(idx) {
  S.expandedTraceIdx = S.expandedTraceIdx === idx ? -1 : idx;
  renderTimeline(true);
}

async function renderTimeline(silent = false) {
  const tp = document.getElementById('timelinePanel');
  if (!tp) return;
  if (!silent) {
    tp.innerHTML = '<div class="flex justify-center py-6 text-[11px]" style="color:var(--text-dim);"><i class="fas fa-spinner fa-spin mr-2"></i>Loading trace...</div>';
  }
  try {
    const listRes = await api('GET', '/api/trace/list');
    const execIds = (listRes && Array.isArray(listRes.executions)) ? listRes.executions : [];
    if (!execIds.length) {
      tp.innerHTML = `<div class="no-sel"><svg width="36" height="36" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5"><circle cx="12" cy="12" r="8"/><path d="M12 8v4l3 3"/></svg><span>No trace data yet<br><span style="font-size:10px;color:var(--text-dim);">Run the graph to inspect execution timeline</span></span></div>`;
      return;
    }

    const activeId = (S.selectedExecId && execIds.includes(S.selectedExecId))
      ? S.selectedExecId
      : execIds[execIds.length - 1];
    S.selectedExecId = activeId;

    const data = await api('GET', `/api/trace/${encodeURIComponent(activeId)}`);
    const tNodes = data?.nodes || [];
    if (!tNodes.length) {
      tp.innerHTML = '<div class="no-sel"><span>Selected execution has no spans</span></div>';
      return;
    }

    const totalDur = data.total_duration_ms || 0;
    let minStart = Infinity;
    tNodes.forEach((n) => { if (n.start_time && n.start_time < minStart) minStart = n.start_time; });
    if (!isFinite(minStart)) minStart = 0;
    const maxEnd = Math.max(...tNodes.map((n) => n.end_time || minStart));
    const timespanMs = Math.max((maxEnd - minStart) * 1000, totalDur, 1);
    const statusClr = { success: 'var(--green)', completed: 'var(--green)', failed: 'var(--red)', running: 'var(--orange)', skipped: 'var(--text-dim)', pending: 'var(--text-dim)' };

    const okCnt = tNodes.filter((n) => n.status === 'success' || n.status === 'completed').length;
    const failCnt = tNodes.filter((n) => n.status === 'failed').length;

    const traceSelectHtml = mdSelectHtml({
      key: 'trace_exec_select',
      value: activeId,
      compact: true,
      style: 'margin-bottom:8px;font-family:var(--font-mono);',
      options: [...execIds].reverse().map((eid, idx) => ({
        value: eid,
        label: idx === 0 ? `${eid} (latest)` : eid,
      })),
      onChange: (val) => selectExecutionTrace(val),
    });

    let html = `
      <div class="flex items-center justify-between gap-2 mb-2">
        <span class="section-label" style="margin:0;color:var(--blue);"><i class="fas fa-chart-bar mr-1"></i> Trace</span>
        <button class="btn btn-sm" onclick="exportTrace()"><i class="fas fa-download"></i> Export</button>
      </div>
      ${traceSelectHtml}
      <div class="flex items-center gap-2 text-[10px] mb-3" style="color:var(--text-dim);font-family:var(--font-mono);">
        <span>Total: <b style="color:var(--text-focus);">${Math.round(totalDur)}ms</b></span>
        <span>·</span>
        <span style="color:var(--green);">${okCnt} ok</span>
        ${failCnt ? `<span>·</span><span style="color:var(--red);">${failCnt} err</span>` : ''}
      </div>
      <div style="position:relative;height:14px;margin:0 0 6px 72px;border-bottom:1px solid var(--border);">`;
    for (let i = 0; i <= 4; i++) {
      html += `<span style="position:absolute;left:${(i / 4) * 100}%;font-size:8px;color:var(--text-dim);transform:translateX(-50%);font-family:var(--font-mono);">${Math.round((timespanMs * i) / 4)}ms</span>`;
    }
    html += `</div>`;

    tNodes.forEach((n, idx) => {
      const relStart = n.start_time ? (n.start_time - minStart) * 1000 : 0;
      const dur = n.duration_ms || 0;
      const leftPct = Math.min((relStart / timespanMs) * 100, 96);
      const widthPct = Math.max((dur / timespanMs) * 100, 3);
      const color = statusClr[n.status] || 'var(--text-dim)';
      const isExp = S.expandedTraceIdx === idx;
      const shortId = n.node_id.length > 10 ? `${n.node_id.substring(0, 9)}…` : n.node_id;

      html += `
        <div class="tl-row${isExp ? ' expanded' : ''}" onclick="toggleTraceSpan(${idx})">
          <span class="font-mono truncate" style="width:70px;font-size:10px;color:var(--text-focus);flex-shrink:0;text-align:right;padding-right:6px;" title="${escAttr(n.node_id)}">${esc(shortId)}</span>
          <div class="tl-bar-track">
            <div class="tl-bar" style="left:${leftPct}%;width:${widthPct}%;background:${color};">${Math.round(dur)}ms</div>
          </div>
        </div>`;

      if (isExp) {
        html += `
          <div class="tl-detail">
            <div class="flex items-center justify-between mb-1.5">
              <span><b>${esc(n.node_id)}</b> (${esc(n.node_type || 'Node')})</span>
              <button class="btn btn-sm" style="padding:1px 6px;" onclick="sel('${escAttr(n.node_id)}');centerOnNode('${escAttr(n.node_id)}');switchTab('inspector');">Focus</button>
            </div>
            <div style="color:var(--text-dim);margin-bottom:4px;">Status: <b style="color:${color};">${esc(n.status)}</b> · Duration: ${Math.round(dur)}ms</div>
            ${n.error ? `<div style="color:var(--red);margin-bottom:4px;">Error: ${esc(n.error)}</div>` : ''}
            ${n.outputs ? `<details open><summary class="cursor-pointer" style="color:var(--cyan);">Outputs</summary><pre class="output-preview mt-1">${esc(JSON.stringify(n.outputs, null, 2))}</pre></details>` : ''}
            ${n.inputs ? `<details class="mt-1"><summary class="cursor-pointer" style="color:var(--text-dim);">Inputs</summary><pre class="output-preview mt-1">${esc(JSON.stringify(n.inputs, null, 2))}</pre></details>` : ''}
          </div>`;
      }
    });
    tp.innerHTML = html;
  } catch (e) {
    tp.innerHTML = '<div class="no-sel"><span style="color:var(--red);">Failed to load trace</span></div>';
  }
}

async function exportTrace() {
  try {
    const execId = S.selectedExecId || (await api('GET', '/api/trace/latest'))?.exec_id;
    if (!execId) { toast('No trace to export', 'warn'); return; }
    const blob = await apiBlob('POST', '/api/trace/export', { exec_id: execId });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `trace_${execId}.json`;
    a.click();
    URL.revokeObjectURL(url);
    toast('Trace exported', 'success');
  } catch (e) {
    toast('Export failed', 'warn');
  }
}

// ─── Collapsible & Resizable Terminal ───
function toggleTerminalCollapse() {
  const term = document.getElementById('term');
  const ctrls = document.getElementById('canvasControls');
  const mm = document.getElementById('minimapBox');
  const icon = document.getElementById('termCollapseIcon');
  if (!term) return;
  const collapsed = term.classList.toggle('collapsed');
  if (ctrls) ctrls.classList.toggle('term-collapsed', collapsed);
  if (mm) mm.classList.toggle('term-collapsed', collapsed);
  if (icon) icon.className = collapsed ? 'fas fa-chevron-up' : 'fas fa-chevron-down';
}

function setupTerminalDrawer() {
  const handle = document.getElementById('termResizeHandle');
  const term = document.getElementById('term');
  if (!handle || !term) return;
  let resizing = false;
  let startY = 0;
  let startH = 185;

  handle.addEventListener('mousedown', (e) => {
    if (term.classList.contains('collapsed')) return;
    resizing = true;
    startY = e.clientY;
    startH = term.offsetHeight;
    document.body.style.cursor = 'ns-resize';
    e.preventDefault();
  });
  document.addEventListener('mousemove', (e) => {
    if (!resizing) return;
    const nh = Math.max(96, Math.min(440, startH + (startY - e.clientY)));
    term.style.height = `${nh}px`;
    const ctrls = document.getElementById('canvasControls');
    const mm = document.getElementById('minimapBox');
    if (ctrls) ctrls.style.bottom = `${nh + 24}px`;
    if (mm) mm.style.bottom = `${nh + 24}px`;
  });
  document.addEventListener('mouseup', () => {
    if (resizing) {
      resizing = false;
      document.body.style.cursor = '';
    }
  });

  const inp = document.getElementById('termInput');
  if (inp) {
    inp.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' && inp.value.trim()) {
        termSend(inp.value);
        inp.value = '';
      } else if (e.key === 'ArrowUp') {
        if (!S.termHistory.length) return;
        e.preventDefault();
        if (S.termHistIdx < S.termHistory.length - 1) S.termHistIdx++;
        inp.value = S.termHistory[S.termHistory.length - 1 - S.termHistIdx];
      } else if (e.key === 'ArrowDown') {
        e.preventDefault();
        if (S.termHistIdx > 0) {
          S.termHistIdx--;
          inp.value = S.termHistory[S.termHistory.length - 1 - S.termHistIdx];
        } else {
          S.termHistIdx = -1;
          inp.value = '';
        }
      }
    });
  }
}

window.termSend = async function (text) {
  const t = text.trim();
  if (!t) return;
  S.termHistory.push(t);
  if (S.termHistory.length > 50) S.termHistory.shift();
  S.termHistIdx = -1;

  if (t.startsWith('/')) {
    const parts = t.split(/\s+/);
    const cmd = parts[0].slice(1).toLowerCase();
    log(`❯ ${t}`, 'var(--green)');
    if (cmd === 'help' || cmd === 'h') {
      logLine('/sync — Sync graph from backend', 'var(--text-dim)');
      logLine('/validate — Validate graph schema & edges', 'var(--text-dim)');
      logLine('/serve — Start event plugin service mode', 'var(--text-dim)');
      logLine('/stop — Stop running graph or service mode', 'var(--text-dim)');
      logLine('/reset-session — Clear session Global/Local state', 'var(--text-dim)');
      logLine('/layout — Auto-layout nodes & fit view', 'var(--text-dim)');
      logLine('/fit — Fit graph into viewport', 'var(--text-dim)');
      logLine('/clear — Clear terminal output', 'var(--text-dim)');
      logLine('Any other text or JSON is executed as payload.', 'var(--text-dim)');
      return;
    }
    if (cmd === 'clear') { const lb = document.getElementById('logB'); if (lb) lb.innerHTML = ''; return; }
    if (cmd === 'sync') { syncWithBackend(); return; }
    if (cmd === 'validate') { validateGraph(); return; }
    if (cmd === 'serve') { startServe(); return; }
    if (cmd === 'stop') { if (S.isRunning) stopExecution(); if (S.isServing) stopServe(); return; }
    if (cmd === 'reset-session') { resetSessionState(); return; }
    if (cmd === 'layout') { autoLayout(); return; }
    if (cmd === 'fit') { fitView(); return; }
    if (cmd === 'reset') { resetCanvas(); return; }
    if (cmd === 'nodes' || cmd === 'info') {
      logLine(`Graph: ${S.nodes.length} nodes, ${S.edges.length} edges, mode=${S.execMode}, ws=${S.wsConnected ? 'live' : 'off'}`, 'var(--text-dim)');
      return;
    }
    logLine('Unknown command. Try /help', 'var(--orange)');
    return;
  }

  log(`❯ ${t}`, 'var(--green)');
  let input;
  try { input = JSON.parse(t); } catch (e) { input = { payload: t }; }
  await executeWithPayload(input);
};
