/* Real-time WebSocket client & low-overhead fallback execution observer */
let _fallbackPollTimer = null;
let _streamRenderRaf = null;
const MIN_RUNNING_HIGHLIGHT_MS = 50;
let _activeHighlightNid = null;
let _activeHighlightSince = 0;
let _activeHighlightFinished = null;
let _highlightQueue = [];
let _highlightTimer = null;
const _seenHighlightNodes = new Set();

function scheduleStreamChatRender() {
  if (_streamRenderRaf) return;
  const raf = typeof requestAnimationFrame === 'function' ? requestAnimationFrame : (fn) => setTimeout(fn, 16);
  _streamRenderRaf = raf(() => {
    _streamRenderRaf = null;
    if (typeof updateStreamingChatDom === 'function') {
      updateStreamingChatDom();
    } else if (typeof renderChat === 'function') {
      renderChat();
    }
  });
}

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

function _clearHighlightQueue() {
  if (_highlightTimer) {
    clearTimeout(_highlightTimer);
    _highlightTimer = null;
  }
  _activeHighlightNid = null;
  _activeHighlightSince = 0;
  _activeHighlightFinished = null;
  _highlightQueue = [];
  _seenHighlightNodes.clear();
}

function _activateHighlightNode(nid, preSettled) {
  _activeHighlightNid = nid;
  _activeHighlightSince = performance.now();
  _activeHighlightFinished = preSettled || null;
  applyNodeVisualStatus(nid, 'running');
  if (typeof syncDestructureVisualsForUpstream === 'function') syncDestructureVisualsForUpstream(nid, 'running');
  if (typeof renderMinimap === 'function') renderMinimap();
  if (_activeHighlightFinished) {
    _highlightTimer = setTimeout(_finishActiveHighlight, MIN_RUNNING_HIGHLIGHT_MS);
  }
}

function _finishActiveHighlight() {
  if (_highlightTimer) {
    clearTimeout(_highlightTimer);
    _highlightTimer = null;
  }
  if (_activeHighlightNid && _activeHighlightFinished) {
    const nid = _activeHighlightNid;
    const { status, durationMs } = _activeHighlightFinished;
    _activeHighlightNid = null;
    _activeHighlightSince = 0;
    _activeHighlightFinished = null;
    applyNodeVisualStatus(nid, status, durationMs);
    if (typeof syncDestructureVisualsForUpstream === 'function') syncDestructureVisualsForUpstream(nid, status, durationMs);
    if (typeof renderMinimap === 'function') renderMinimap();
  }
  _advanceHighlightQueue();
}

function _advanceHighlightQueue() {
  if (_activeHighlightNid !== null || !_highlightQueue.length) return;
  const next = _highlightQueue.shift();
  _activateHighlightNode(
    next.nid,
    next.settled ? { status: next.status, durationMs: next.durationMs } : null,
  );
}

function enqueueNodeHighlightStart(nid) {
  _seenHighlightNodes.add(nid);
  if (_activeHighlightNid === null) {
    _activateHighlightNode(nid, null);
    return;
  }
  if (_activeHighlightNid === nid && !_activeHighlightFinished) {
    return;
  }
  _highlightQueue.push({ nid, settled: false, status: null, durationMs: undefined });
}

function scheduleSettledNodeVisual(nid, status, durationMs, fromFinalResult = false) {
  if (fromFinalResult && _seenHighlightNodes.has(nid)) {
    const inFlight = _activeHighlightNid === nid || _highlightQueue.some((e) => e.nid === nid);
    if (!inFlight) {
      applyNodeVisualStatus(nid, status, durationMs);
      if (typeof syncDestructureVisualsForUpstream === 'function') syncDestructureVisualsForUpstream(nid, status, durationMs);
    }
    return;
  }
  _seenHighlightNodes.add(nid);
  if (_activeHighlightNid === nid) {
    _activeHighlightFinished = { status, durationMs };
    if (_highlightTimer) {
      clearTimeout(_highlightTimer);
      _highlightTimer = null;
    }
    const elapsed = performance.now() - _activeHighlightSince;
    const remain = Math.max(0, MIN_RUNNING_HIGHLIGHT_MS - elapsed);
    _highlightTimer = setTimeout(_finishActiveHighlight, remain);
    return;
  }
  for (let i = _highlightQueue.length - 1; i >= 0; i--) {
    if (_highlightQueue[i].nid === nid && !_highlightQueue[i].settled) {
      _highlightQueue[i].settled = true;
      _highlightQueue[i].status = status;
      _highlightQueue[i].durationMs = durationMs;
      return;
    }
  }
  _highlightQueue.push({ nid, settled: true, status, durationMs });
  _advanceHighlightQueue();
}

function clearExecutionVisuals(clearOutputs = false) {
  _clearHighlightQueue();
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
  const apiDot = document.getElementById('apiDot');
  if (apiDot) {
    apiDot.style.background = running ? 'var(--orange)' : (S.apiOnline ? 'var(--green)' : 'var(--text-dim)');
    apiDot.title = running ? 'Running' : (S.apiOnline ? 'Connected' : 'Disconnected');
  }
  document.querySelectorAll('#eg .edge').forEach((el) => el.classList.toggle('animating', running));
  syncToolbarButtons();
  const sendBtn = document.getElementById('btnChatSend');
  const stopBtn = document.getElementById('btnChatStop');
  const chatInp = document.getElementById('chatInp');
  if (sendBtn) {
    sendBtn.style.display = running ? 'none' : '';
    if (chatInp) sendBtn.disabled = running || !chatInp.value.trim();
  }
  if (stopBtn) stopBtn.style.display = running ? '' : 'none';
  if (typeof renderChat === 'function') renderChat();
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
    if (typeof resetStreamDetailsState === 'function') resetStreamDetailsState();
    if (!S.streamingChat || (!S.streamingChat.content && !S.streamingChat.reasoning && !S.streamingChat.display)) {
      S.streamingChat = { nodeId: '', content: '', reasoning: '', display: null, steps: [], toolCalls: [], toolResults: [] };
    }
    setRunningVisual(true);
    return;
  }

  if (type === 'node:start' && nid) {
    const t0 = performance.now();
    S.nodeStartTimes[nid] = t0;
    enqueueNodeHighlightStart(nid);
    const nd = typeof $ === 'function' ? $(nid) : null;
    if (nd && typeof normalizeType === 'function' && normalizeType(nd.type) === 'LLM_Task') {
      if (!S.streamingChat) {
        S.streamingChat = { nodeId: nid, content: '', reasoning: '', display: null, steps: [], toolCalls: [], toolResults: [] };
      } else {
        const curReas = S.streamingChat.reasoning || '';
        const curTcs = Array.isArray(S.streamingChat.toolCalls) ? S.streamingChat.toolCalls : [];
        const curTrs = Array.isArray(S.streamingChat.toolResults) ? S.streamingChat.toolResults : [];
        if (curReas || curTcs.length || curTrs.length) {
          if (!Array.isArray(S.streamingChat.steps)) S.streamingChat.steps = [];
          const prevStep = {};
          if (curReas) prevStep.reasoning = curReas;
          if (curTcs.length) prevStep.tool_calls = curTcs;
          if (curTrs.length) prevStep.tool_results = curTrs;
          S.streamingChat.steps.push(prevStep);
        }
        S.streamingChat.nodeId = nid;
        S.streamingChat.content = '';
        S.streamingChat.reasoning = '';
        S.streamingChat.toolCalls = [];
        S.streamingChat.toolResults = [];
      }
    }
    if (typeof renderMinimap === 'function') renderMinimap();
    return;
  }

  if (type === 'llm:token') {
    const chunk = data.chunk || '';
    if (chunk) {
      if (!S.streamingChat) S.streamingChat = { nodeId: nid, content: '', reasoning: '', display: null, steps: [], toolCalls: [], toolResults: [] };
      S.streamingChat.nodeId = nid || S.streamingChat.nodeId;
      S.streamingChat.content += chunk;
      scheduleStreamChatRender();
    }
    return;
  }

  if (type === 'llm:reasoning') {
    const chunk = data.chunk || '';
    if (chunk) {
      if (!S.streamingChat) S.streamingChat = { nodeId: nid, content: '', reasoning: '', display: null, steps: [], toolCalls: [], toolResults: [] };
      S.streamingChat.nodeId = nid || S.streamingChat.nodeId;
      S.streamingChat.reasoning += chunk;
      scheduleStreamChatRender();
    }
    return;
  }

  if (type === 'node:complete' && nid) {
    const dur = S.nodeStartTimes[nid] ? performance.now() - S.nodeStartTimes[nid] : undefined;
    if (data.outputs !== undefined) S.nodeOutputs[nid] = data.outputs;
    const softErr = !!(data.outputs && (data.outputs.error || data.outputs._error) && data.outputs.success !== true);
    const st = softErr ? 'failed' : 'completed';
    scheduleSettledNodeVisual(nid, st, dur);
    if (data.outputs && data.outputs.display && data.outputs.display.type === 'display') {
      if (!S.streamingChat) S.streamingChat = { nodeId: nid, content: '', reasoning: '', display: null, steps: [], toolCalls: [], toolResults: [] };
      S.streamingChat.display = data.outputs.display;
      if (window.AgenArcChat && typeof window.AgenArcChat.emitDisplay === 'function') {
        window.AgenArcChat.emitDisplay(data.outputs.display);
      }
      scheduleStreamChatRender();
    } else if (data.outputs && (data.outputs.response || data.outputs.message)) {
      const resp = data.outputs.response || data.outputs.message || {};
      const tcs = Array.isArray(resp.tool_calls) ? resp.tool_calls : [];
      const reas = resp.reasoning || resp.reasoning_content || '';
      if (tcs.length || reas) {
        if (!S.streamingChat) S.streamingChat = { nodeId: nid, content: '', reasoning: '', display: null, steps: [], toolCalls: [], toolResults: [] };
        if (reas && !S.streamingChat.reasoning) S.streamingChat.reasoning = String(reas);
        if (tcs.length) S.streamingChat.toolCalls = tcs.slice();
        scheduleStreamChatRender();
      }
    }
    if (S.selId === nid && true && typeof updIns === 'function') updIns();
    if (typeof renderMinimap === 'function') renderMinimap();
    return;
  }

  if (type === 'node:error' && nid) {
    const dur = S.nodeStartTimes[nid] ? performance.now() - S.nodeStartTimes[nid] : undefined;
    S.nodeOutputs[nid] = { error: data.error || 'Execution error' };
    scheduleSettledNodeVisual(nid, 'failed', dur);
    log(`✗ Node [${nid}] error: ${data.error || 'unknown'}`, 'var(--red)');
    if (S.selId === nid && true && typeof updIns === 'function') updIns();
    if (typeof renderMinimap === 'function') renderMinimap();
    return;
  }

  if (type === 'node:skip' && nid) {
    applyNodeVisualStatus(nid, 'skipped');
    return;
  }

  if (type === 'execution:end') {
    if (!S._sseActive) {
      S.streamingChat = null;
      setRunningVisual(false);
    }
    const endStatus = data && data.status;
    if (endStatus === 'timeout' || endStatus === 'failed' || endStatus === 'stopped') {
      _clearHighlightQueue();
      const settled = endStatus === 'stopped' ? 'pending' : 'failed';
      Object.entries(S.nodeStatuses || {}).forEach(([id, st]) => {
        if (st === 'running') {
          applyNodeVisualStatus(id, settled);
          if (typeof syncDestructureVisualsForUpstream === 'function') syncDestructureVisualsForUpstream(id, settled);
        }
      });
      if (S.selId && typeof updIns === 'function') updIns();
    }
    if (S.mainView === 'context' && typeof showContext === 'function') showContext(true);
    if (typeof renderMinimap === 'function') renderMinimap();
    return;
  }

  if (type === 'session:reset') {
    S.streamingChat = null;
    clearExecutionVisuals(true);
    if (S.mainView === 'context' && typeof showContext === 'function') showContext(true);
    if (true && typeof updIns === 'function') updIns();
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
        const parsed = JSON.parse(ev.data);
        if (S._sseActive && parsed && parsed.type && parsed.type !== 'state:sync' && parsed.type !== 'session:reset') {
          return;
        }
        handleWsMessage(parsed);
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
