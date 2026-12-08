/* Real-time WebSocket client & low-overhead fallback execution observer */
let _fallbackPollTimer = null;

function buildWsUrl() {
  const u = new URL(API_BASE);
  u.protocol = u.protocol === 'https:' ? 'wss:' : 'ws:';
  u.pathname = '/ws';
  u.search = '';
  return u.toString();
}

function applyNodeVisualStatus(nid, status, durationMs) {
  const node = typeof $ === 'function' ? $(nid) : null;
  if (node && typeof T === 'function' && T(node.type).visualOnly) return;
  S.nodeStatuses[nid] = status;
  if (durationMs !== undefined && durationMs !== null) {
    S.nodeDurations[nid] = durationMs;
  }
  const el = document.querySelector(`#nc .node-header[data-nid="${CSS.escape(nid)}"]`)?.closest('.node');
  if (!el) return;
  el.classList.remove('executing', 'status-failed', 'status-skipped');
  if (status === 'running') el.classList.add('executing');
  else if (status === 'failed') el.classList.add('status-failed');
  else if (status === 'skipped') el.classList.add('status-skipped');

  const dot = el.querySelector('.node-status-dot');
  if (dot) {
    dot.className = `node-status-dot ${status || ''}`;
  }
}

function clearExecutionVisuals(clearOutputs = false) {
  S.nodeStatuses = {};
  S.nodeStartTimes = {};
  S.nodeDurations = {};
  if (clearOutputs) S.nodeOutputs = {};
  document.querySelectorAll('#nc .node').forEach((el) => {
    el.classList.remove('executing', 'status-failed', 'status-skipped');
    const dot = el.querySelector('.node-status-dot');
    if (dot) dot.className = 'node-status-dot';
  });
}

function setRunningVisual(running) {
  S.isRunning = running;
  const termDot = document.getElementById('termDot');
  const termTxt = document.getElementById('termTxt');
  if (termDot && termTxt) {
    if (running) {
      termDot.style.background = 'var(--orange)';
      termTxt.textContent = 'running';
    } else {
      termDot.style.background = S.apiOnline ? 'var(--green)' : 'var(--text-dim)';
      termTxt.textContent = S.apiOnline ? 'connected' : 'disconnected';
    }
  }
  document.querySelectorAll('#eg .edge').forEach((el) => el.classList.toggle('animating', running));
  syncToolbarButtons();
}

function handleWsMessage(msg) {
  if (!msg || !msg.type) return;
  const type = msg.type;
  const data = msg.data || {};
  const nid = msg.nodeId || data.nodeId || '';

  if (type === 'state:sync') {
    if (data.nodeOutputs) S.nodeOutputs = { ...S.nodeOutputs, ...data.nodeOutputs };
    if (data.nodeStatuses) {
      Object.entries(data.nodeStatuses).forEach(([id, st]) => applyNodeVisualStatus(id, st));
    }
    setRunningVisual(data.status === 'running');
    if (typeof renderMinimap === 'function') renderMinimap();
    return;
  }

  if (type === 'execution:start') {
    clearExecutionVisuals(false);
    setRunningVisual(true);
    return;
  }

  if (type === 'node:start' && nid) {
    S.nodeStartTimes[nid] = performance.now();
    applyNodeVisualStatus(nid, 'running');
    if (typeof renderMinimap === 'function') renderMinimap();
    return;
  }

  if (type === 'node:complete' && nid) {
    const dur = S.nodeStartTimes[nid] ? performance.now() - S.nodeStartTimes[nid] : undefined;
    if (data.outputs !== undefined) S.nodeOutputs[nid] = data.outputs;
    applyNodeVisualStatus(nid, 'completed', dur);
    if (typeof syncDestructureVisualsForUpstream === 'function') syncDestructureVisualsForUpstream(nid, 'completed', dur);
    if (S.selId === nid && S.activeTab === 'inspector' && typeof updIns === 'function') updIns();
    if (typeof renderMinimap === 'function') renderMinimap();
    return;
  }

  if (type === 'node:error' && nid) {
    const dur = S.nodeStartTimes[nid] ? performance.now() - S.nodeStartTimes[nid] : undefined;
    S.nodeOutputs[nid] = { error: data.error || 'Execution error' };
    applyNodeVisualStatus(nid, 'failed', dur);
    if (typeof syncDestructureVisualsForUpstream === 'function') syncDestructureVisualsForUpstream(nid, 'failed', dur);
    log(`✗ Node [${nid}] error: ${data.error || 'unknown'}`, 'var(--red)');
    if (S.selId === nid && S.activeTab === 'inspector' && typeof updIns === 'function') updIns();
    if (typeof renderMinimap === 'function') renderMinimap();
    return;
  }

  if (type === 'node:skip' && nid) {
    applyNodeVisualStatus(nid, 'skipped');
    return;
  }

  if (type === 'execution:end') {
    setRunningVisual(false);
    if (S.activeTab === 'context' && typeof showContext === 'function') showContext(true);
    if (S.activeTab === 'timeline' && typeof renderTimeline === 'function') renderTimeline(true);
    if (typeof renderMinimap === 'function') renderMinimap();
    return;
  }

  if (type === 'session:reset') {
    clearExecutionVisuals(true);
    if (S.activeTab === 'context' && typeof showContext === 'function') showContext(true);
    if (S.activeTab === 'inspector' && typeof updIns === 'function') updIns();
    if (typeof renderMinimap === 'function') renderMinimap();
  }
}

function connectWebSocket() {
  if (!S.apiOnline) return;
  if (S.wsSocket && (S.wsSocket.readyState === WebSocket.OPEN || S.wsSocket.readyState === WebSocket.CONNECTING)) {
    return;
  }
  clearTimeout(S.wsTimer);
  try {
    const ws = new WebSocket(buildWsUrl());
    S.wsSocket = ws;
    ws.onopen = () => {
      S.wsConnected = true;
      S.wsRetryMs = 1000;
      stopFallbackPolling();
      syncToolbarButtons();
    };
    ws.onmessage = (ev) => {
      try {
        handleWsMessage(JSON.parse(ev.data));
      } catch (e) {}
    };
    ws.onclose = () => {
      S.wsConnected = false;
      S.wsSocket = null;
      syncToolbarButtons();
      if (S.apiOnline) {
        const delay = S.wsRetryMs;
        S.wsRetryMs = Math.min(S.wsRetryMs * 2, 15000);
        S.wsTimer = setTimeout(connectWebSocket, delay);
      }
    };
    ws.onerror = () => {
      try { ws.close(); } catch (e) {}
    };
  } catch (e) {
    S.wsConnected = false;
    syncToolbarButtons();
  }
}

function disconnectWebSocket() {
  clearTimeout(S.wsTimer);
  S.wsConnected = false;
  if (S.wsSocket) {
    try { S.wsSocket.close(); } catch (e) {}
    S.wsSocket = null;
  }
  syncToolbarButtons();
}

function startFallbackPolling() {
  if (S.wsConnected || _fallbackPollTimer) return;
  _fallbackPollTimer = setInterval(async () => {
    try {
      const st = await api('GET', '/api/execution/status');
      if (st && st.nodeStatuses) {
        Object.entries(st.nodeStatuses).forEach(([nid, status]) => applyNodeVisualStatus(nid, status));
      }
    } catch (e) {}
  }, 500);
}

function stopFallbackPolling() {
  if (_fallbackPollTimer) {
    clearInterval(_fallbackPollTimer);
    _fallbackPollTimer = null;
  }
}
