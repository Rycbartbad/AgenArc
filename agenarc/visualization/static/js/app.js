/* AgenArc Studio Bootstrap, Execution, Validation, Serve Mode & SubGraph Navigation */
let _saveTimer = null;
let _servePollTimer = null;
let _serveLogTimer = null;
let _lastEventId = 0;

// ─── API Health & Connection ───
async function checkApi() {
  try {
    const r = await fetch(`${API_BASE}/health`, { signal: AbortSignal.timeout(2000) });
    if (r.ok) {
      const info = await r.json();
      const wasOffline = !S.apiOnline;
      S.apiOnline = true;
      if (info.bundlePath) {
        S.bundlePath = info.bundlePath;
        if (!S.bundleRootName) S.bundleRootName = info.bundlePath.replace(/\\/g, '/').split('/').pop();
      }
      if (info.defaultMode && wasOffline) {
        S.execMode = info.defaultMode;
        const ml = document.getElementById('execModeLabel');
        if (ml) ml.textContent = `mode: ${S.execMode}`;
      }
      if (typeof info.isServing === 'boolean') S.isServing = info.isServing;
      const vp = document.getElementById('vfsPath');
      if (vp) {
        vp.textContent = info.vfs || (info.bundlePath ? `agrc://  ${info.bundlePath}` : '—');
      }
      updateApiStatus();
      if (wasOffline) connectWebSocket();
      return true;
    }
  } catch (e) {}
  S.apiOnline = false;
  updateApiStatus();
  return false;
}

function updateApiStatus() {
  const termDot = document.getElementById('termDot');
  const termTxt = document.getElementById('termTxt');
  if (termDot && termTxt && termTxt.textContent !== 'running') {
    termDot.style.background = S.apiOnline ? 'var(--green)' : 'var(--text-dim)';
    termTxt.textContent = S.apiOnline ? 'connected' : 'disconnected';
  }
  const vb = document.getElementById('vfsBadge');
  const vp = document.getElementById('vfsPath');
  if (vb) {
    vb.textContent = S.apiOnline ? 'ACTIVE' : 'OFFLINE';
    vb.style.background = S.apiOnline ? 'rgba(52,168,83,0.12)' : 'rgba(224,82,82,0.12)';
    vb.style.color = S.apiOnline ? 'var(--green)' : 'var(--red)';
  }
  if (vp && !S.apiOnline) vp.textContent = '—';
  syncToolbarButtons();
}

// ─── Graph Persistence & Sync ───
function saveGraph() {
  saveLocalLayout();
  if (!S.apiOnline) return;
  if (S.activeSubGraphPath) {
    saveSubGraph(S.activeSubGraphPath);
    return;
  }
  clearTimeout(_saveTimer);
  _saveTimer = setTimeout(async () => {
    try {
      const compiled = compileGraphForBackend();
      const res = await api('POST', '/api/graph', compiled);
      if (res && res.success === false) {
        log('[API] Save failed', 'var(--red)');
      }
    } catch (e) {
      log('[API] Save failed', 'var(--red)');
    }
    _saveTimer = null;
  }, 300);
}

function saveSubGraph(path) {
  if (!S.apiOnline || !path) return;
  clearTimeout(_saveTimer);
  _saveTimer = setTimeout(async () => {
    const compiled = compileGraphForBackend();
    const flow = {
      version: '1.0.0',
      nodes: compiled.nodes.map((n) => ({ id: n.id, type: n.type, label: n.label, config: n.config || {} })),
      edges: serializeEdges(compiled.edges),
    };
    try {
      await api('POST', '/api/bundle/file', { path: `${path}/flow.json`, content: JSON.stringify(flow, null, 2) });
    } catch (e) {
      log('[API] Save subgraph failed', 'var(--red)');
    }
    _saveTimer = null;
  }, 300);
}

async function syncWithBackend() {
  log('[API] Syncing graph from backend...', 'var(--blue)');
  const online = await checkApi();
  if (!online) {
    log(`[API] Backend unreachable at ${API_BASE}`, 'var(--orange)');
    toast('Backend offline — standalone mode', 'warn');
    return;
  }
  try {
    const data = await api('GET', '/api/graph');
    if (data && data.bundlePath) {
      S.bundlePath = data.bundlePath;
      const vp = document.getElementById('vfsPath');
      if (vp) vp.textContent = `agrc://  ${data.bundlePath}`;
    }
    if (data && data.nodes && data.nodes.length) {
      clearExecutionVisuals(true);
      loadFlowDataIntoCanvas(data, loadLocalLayout());
      pushHist();
      log(`[API] Loaded ${S.nodes.length} nodes, ${S.edges.length} edges`, 'var(--green)');
      toast('Graph synced from backend', 'success');
    } else {
      log('[API] Backend returned an empty graph', 'var(--text-dim)');
    }
  } catch (e) {
    log(`[API] Sync failed: ${e.message}`, 'var(--orange)');
    toast(`Sync failed: ${e.message}`, 'warn');
  }
}

// ─── Graph Validation ───
async function validateGraph() {
  if (!S.apiOnline) {
    const msg = S.nodes.length ? `Local graph: ${S.nodes.length} nodes, ${S.edges.length} edges (backend offline)` : 'Canvas is empty';
    toast(msg, S.nodes.length ? 'info' : 'warn');
    log(`[VALIDATE] ${msg}`, 'var(--orange)');
    return;
  }
  try {
    const compiled = compileGraphForBackend();
    const res = await api('POST', '/api/graph/validate', {
      nodes: compiled.nodes.map((n) => ({ id: n.id, type: n.type, label: n.label, config: n.config || {} })),
      edges: compiled.edges,
    });
    if (res.valid) {
      const warnCount = (res.warnings || []).length;
      if (warnCount) {
        toast(`Valid with ${warnCount} warning(s)`, 'warn');
        log(`[VALIDATE] Valid (${res.nodeCount} nodes) with ${warnCount} warning(s):`, 'var(--orange)');
        res.warnings.forEach((w) => logLine(`⚠ ${w}`, 'var(--orange)'));
      } else {
        toast(`Validation passed (${res.nodeCount} nodes)`, 'success');
        log(`[VALIDATE] OK — ${res.nodeCount} nodes, ${res.edgeCount} edges`, 'var(--green)');
      }
    } else {
      toast(`Validation failed: ${res.errors.length} error(s)`, 'error');
      log(`[VALIDATE] Failed (${res.errors.length} errors):`, 'var(--red)');
      res.errors.forEach((er) => logLine(`✗ ${er}`, 'var(--red)'));
      (res.warnings || []).forEach((w) => logLine(`⚠ ${w}`, 'var(--orange)'));
    }
  } catch (e) {
    toast(`Validation request failed: ${e.message}`, 'warn');
  }
}

// ─── Execution Controls ───
const EXEC_MODE_OPTIONS = [
  { value: 'async', label: 'async', desc: 'Async topological scheduler' },
  { value: 'parallel', label: 'parallel', desc: 'Concurrent branch fan-out' },
  { value: 'sync', label: 'sync', desc: 'Sequential single-step execution' },
];

function openExecModeMenu(btn) {
  if (_activeMdTrigger === btn) { closeMdMenu(); return; }
  openMdMenu(btn, EXEC_MODE_OPTIONS, S.execMode, (val) => setExecutionMode(val));
}

function setExecutionMode(mode) {
  S.execMode = mode || 'async';
  const ml = document.getElementById('execModeLabel');
  if (ml) ml.textContent = `mode: ${S.execMode}`;
  log(`[MODE] Execution mode set to ${S.execMode}`, 'var(--cyan)');
}

function runGraph() {
  let payload;
  try {
    payload = JSON.parse(S.lastPayloadText);
  } catch (e) {
    payload = { payload: S.lastPayloadText };
  }
  executeWithPayload(payload);
}

function openRunModal() {
  const ov = document.getElementById('runModalOverlay');
  const ta = document.getElementById('runPayloadInput');
  if (!ov || !ta) return;
  ta.value = S.lastPayloadText;
  ov.style.display = 'flex';
  setTimeout(() => ta.focus(), 40);
}

function closeRunModal() {
  const ov = document.getElementById('runModalOverlay');
  if (ov) ov.style.display = 'none';
}

function runFromModal() {
  const ta = document.getElementById('runPayloadInput');
  if (!ta) return;
  const raw = ta.value.trim();
  S.lastPayloadText = raw || '{}';
  let payload;
  try {
    payload = JSON.parse(S.lastPayloadText);
  } catch (e) {
    payload = { payload: raw };
  }
  closeRunModal();
  executeWithPayload(payload);
}

async function executeWithPayload(initialInputs) {
  if (!S.nodes.length) {
    toast('Canvas empty — add nodes or /sync first', 'warn');
    return;
  }
  if (!S.apiOnline) {
    log('[API] Backend offline — start server: uv run agenarc visualize <agent>.agrc', 'var(--orange)');
    toast('Backend offline', 'warn');
    return;
  }
  if (S.isRunning) {
    toast('Execution already in progress', 'warn');
    return;
  }

  clearExecutionVisuals(false);
  setRunningVisual(true);
  if (!S.wsConnected) startFallbackPolling();

  try {
    const result = await api('POST', '/api/execute', {
      initialInputs: initialInputs || {},
      mode: S.execMode,
    });
    stopFallbackPolling();
    setRunningVisual(false);

    if (result.error) {
      log(`✗ Error: ${result.error}`, 'var(--red)');
      toast('Execution failed', 'error');
      return;
    }

    if (result.nodeResults) {
      Object.entries(result.nodeResults).forEach(([id, er]) => {
        if (er.outputs !== undefined) S.nodeOutputs[id] = er.outputs;
        if (er.error) S.nodeOutputs[id] = { ...(er.outputs || {}), error: er.error };
        applyNodeVisualStatus(id, er.status, er.durationMs);
        syncDestructureVisualsForUpstream(id, er.status, er.durationMs);
      });
    }

    if (result.finalOutputs && Object.keys(result.finalOutputs).length > 0) {
      Object.entries(result.finalOutputs).forEach(([, outs]) => {
        if (typeof outs === 'object' && outs !== null) {
          Object.entries(outs).forEach(([, val]) => {
            const disp = typeof val === 'string' ? val : JSON.stringify(val);
            if (disp && disp !== 'null') logLine(disp, 'var(--text-focus)');
          });
        }
      });
    }

    if (result.status === 'success') {
      log(`✓ Done (${Math.round(result.durationMs || 0)}ms · ${S.execMode})`, 'var(--green)');
      toast(`Completed in ${Math.round(result.durationMs || 0)}ms`, 'success');
    } else {
      log(`✗ Finished with status: ${result.status}`, 'var(--red)');
      toast(`Status: ${result.status}`, 'warn');
    }

    if (S.selId && S.activeTab === 'inspector') updIns();
    if (S.activeTab === 'context') showContext(true);
    if (S.activeTab === 'timeline') renderTimeline(true);
    renderMinimap();
  } catch (e) {
    stopFallbackPolling();
    setRunningVisual(false);
    log(`✗ Request failed: ${e.message}`, 'var(--red)');
    toast('Execution error', 'error');
  }
}

async function stopExecution() {
  if (!S.apiOnline) return;
  try {
    await api('POST', '/api/execute/stop');
    stopFallbackPolling();
    setRunningVisual(false);
    log('[EXEC] Stop requested', 'var(--orange)');
    toast('Execution stopped', 'warn');
  } catch (e) {
    toast(`Stop failed: ${e.message}`, 'warn');
  }
}

// ─── Serve Mode ───
function toggleServe() {
  if (S.isServing) stopServe();
  else startServe();
}

function clearServeTimers() {
  if (_servePollTimer) { clearInterval(_servePollTimer); _servePollTimer = null; }
  if (_serveLogTimer) { clearInterval(_serveLogTimer); _serveLogTimer = null; }
}

async function startServe() {
  if (!S.apiOnline) { toast('Backend offline', 'warn'); return; }
  if (S.isServing || _servePollTimer) { toast('Already serving', 'info'); return; }
  log('[SERVE] Starting event plugin service mode...', 'var(--blue)');
  try {
    const res = await api('POST', '/api/serve');
    if (res.status === 'running') {
      S.isServing = true;
      syncToolbarButtons();
      log(`[SERVE] Running plugins: ${(res.plugins || []).join(', ')}`, 'var(--green)');
      toast('Service mode active', 'success');
      _lastEventId = 0;
      _servePollTimer = setInterval(async () => {
        try {
          const r = await api('GET', '/api/execution/last');
          if (r && r.status === 'executed' && r.id > _lastEventId) {
            _lastEventId = r.id;
            if (r.log) {
              r.log.split('\n').filter((l) => l.trim()).forEach((line) => {
                const isErr = line.includes('Error') || line.includes('失败');
                logLine(line, isErr ? 'var(--red)' : 'var(--text)');
              });
            }
            if (r.errors && r.errors.length) {
              r.errors.forEach((er) => logLine(`✗ ${er}`, 'var(--red)'));
              toast('Triggered run had errors', 'warn');
            }
          }
        } catch (e) {}
      }, 2000);

      let logIdx = 0;
      let logBusy = false;
      _serveLogTimer = setInterval(async () => {
        if (logBusy) return;
        logBusy = true;
        try {
          const logRes = await api('GET', `/api/execution/log?since=${logIdx}`);
          if (logRes && logRes.lines && logRes.lines.length) {
            logRes.lines.forEach((line) => {
              const isErr = line.includes('Error') || line.includes('失败') || line.includes('错误');
              logLine(line.replace(/\n$/, ''), isErr ? 'var(--red)' : 'var(--text)');
            });
            logIdx = logRes.next;
          }
        } catch (e) {}
        finally { logBusy = false; }
      }, 600);
    } else if (res.status === 'idle') {
      log('[SERVE] No event plugins found in graph', 'var(--orange)');
      toast('No event plugins found', 'warn');
    } else {
      log(`[SERVE] Failed: ${res.error || 'unknown'}`, 'var(--red)');
      toast('Service failed', 'error');
    }
  } catch (e) {
    log(`[SERVE] Error: ${e.message}`, 'var(--red)');
  }
}

async function stopServe() {
  clearServeTimers();
  S.isServing = false;
  syncToolbarButtons();
  if (!S.apiOnline) return;
  try {
    await api('POST', '/api/serve/stop');
    log('[SERVE] Service mode stopped', 'var(--orange)');
    toast('Service stopped', 'info');
  } catch (e) {
    toast(`Failed to stop serve: ${e.message}`, 'warn');
  }
}

// ─── SubGraph Navigation ───
async function loadSubGraph(path) {
  const normPath = (path || '').replace(/^\/+|\/+$/g, '');
  if (normPath === (S.activeSubGraphPath || '')) return;
  if (normPath === '') {
    if (S.breadcrumbStack.length > 0) navigateBreadcrumb(0);
    return;
  }
  const existingIdx = S.breadcrumbStack.findIndex((item) => (item.subPath || '') === normPath);
  if (existingIdx >= 0) {
    navigateBreadcrumb(existingIdx);
    return;
  }

  const flowPath = `${normPath}/flow.json`;
  try {
    if (S.apiOnline && S.isRunning) {
      try { await api('POST', '/api/execute/stop'); } catch (e) {}
    }
    S.breadcrumbStack.push({
      name: S.bundleRootName || 'root',
      subPath: S.activeSubGraphPath,
      nodes: JSON.parse(JSON.stringify(S.nodes)),
      edges: JSON.parse(JSON.stringify(S.edges)),
      panX: S.panX, panY: S.panY, zoom: S.zoom,
    });

    const data = await api('GET', `/api/bundle/file?path=${encodeURIComponent(flowPath)}`);
    if (!data || !data.content) {
      toast('No flow.json found', 'warn');
      S.breadcrumbStack.pop();
      return;
    }
    const graph = JSON.parse(data.content);
    if (!graph.nodes || !graph.nodes.length) {
      toast('Empty sub-graph', 'warn');
      S.breadcrumbStack.pop();
      return;
    }

    S.activeSubGraphPath = normPath;
    const dirName = normPath.split('/').pop();
    S.bundleRootName = dirName;
    clearExecutionVisuals(true);
    loadFlowDataIntoCanvas(graph, loadLocalLayout());
    renderBreadcrumb();
    pushHist();
    toast(`Opened sub-graph: ${dirName}`, 'success');
    log(`[SUBGRAPH] Loaded ${flowPath}`, 'var(--cyan)');
  } catch (e) {
    S.breadcrumbStack.pop();
    toast(`Failed to load sub-graph: ${e.message}`, 'warn');
  }
}

function renderBreadcrumb() {
  const info = document.getElementById('breadcrumbInfo');
  if (!info) return;
  if (S.breadcrumbStack.length === 0) {
    info.style.display = 'none';
    return;
  }
  info.style.display = 'flex';
  let html = '';
  S.breadcrumbStack.forEach((item, i) => {
    html += `<span class="breadcrumb-item" onclick="navigateBreadcrumb(${i})">${esc(item.name)}</span>`;
    html += `<span class="breadcrumb-sep">›</span>`;
  });
  html += `<span class="breadcrumb-item current">${esc(S.bundleRootName)}</span>`;
  info.innerHTML = html;
}

function navigateBreadcrumb(index) {
  if (index < 0 || index >= S.breadcrumbStack.length) return;
  const target = S.breadcrumbStack[index];
  S.nodes = JSON.parse(JSON.stringify(target.nodes));
  S.edges = JSON.parse(JSON.stringify(target.edges));
  S.panX = target.panX;
  S.panY = target.panY;
  S.zoom = target.zoom;
  S.bundleRootName = target.name;
  S.activeSubGraphPath = target.subPath || '';
  S.breadcrumbStack.splice(index);
  S.selId = null;
  clearExecutionVisuals(true);
  render();
  pushHist();
  renderBreadcrumb();
  toast(`Back to: ${target.name}`, 'info');
}

window.openSubGraph = async function (bundlePath) {
  if (!bundlePath) { toast('No bundle path configured', 'warn'); return; }
  let actualPath = bundlePath;
  try {
    const r = await fetch(`${API_BASE}/api/bundle/file?path=${encodeURIComponent(`${bundlePath}/flow.json`)}`);
    if (!r.ok) throw new Error();
  } catch (e) {
    if (!bundlePath.startsWith('sub/')) actualPath = `sub/${bundlePath}`;
  }
  await loadSubGraph(actualPath);
};

// ─── Modals ───
function openShortcutsModal() {
  const ov = document.getElementById('shortcutsModalOverlay');
  if (ov) ov.style.display = 'flex';
}
function closeShortcutsModal() {
  const ov = document.getElementById('shortcutsModalOverlay');
  if (ov) ov.style.display = 'none';
}

// ─── Boot ───
(function initStudio() {
  try {
    const savedTheme = localStorage.getItem('agenarc_theme');
    if (savedTheme === 'light' || savedTheme === 'dark') applyTheme(savedTheme);
  } catch (e) {}

  renderPalette('');
  setupCanvasEvents();
  setupTerminalDrawer();
  setupEditorEvents();
  window.addEventListener('resize', () => xf());
  render();
  syncToolbarButtons();
  log('AgenArc Studio initialized', 'var(--text-dim)');

  checkApi().then((online) => {
    if (online) {
      log('[API] Backend connected — syncing graph...', 'var(--green)');
      syncWithBackend();
    } else {
      log('[API] No backend detected — run: uv run agenarc visualize <agent>.agrc --port 8765', 'var(--orange)');
    }
  });
  setInterval(() => checkApi(), 5000);
})();
