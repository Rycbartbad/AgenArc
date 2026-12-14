/**
 * AgenArc Decoupled Chat UI Bridge (`window.AgenArcChat`)
 *
 * Abstracts all `Display` operator outputs, WebSocket stream updates, and
 * session/message actions behind a single versioned interface (v1.0) so users
 * can replace or extend the Chat UI via:
 *   1. JS renderer plugin: `window.AgenArcChat.registerRenderer(id, renderer)`
 *   2. Bundle HTML UI:     `ui/chat.html` (or `manifest.json` -> `ui.chat`) via postMessage
 *   3. Bundle JS UI:       `ui/chat.js`   (or `manifest.json` -> `ui.chat`)
 */
(function (global) {
  'use strict';

  const SCHEMA_VERSION = '1.0';
  const _renderers = new Map();
  const _listeners = new Set();
  let _activeId = 'default';
  let _mountedId = null;
  let _bootstrapped = false;

  function _cloneSafe(v) {
    try { return JSON.parse(JSON.stringify(v)); } catch (_) { return v; }
  }

  /**
   * Normalize a v1.0 or legacy Display envelope into a single canonical shape.
   */
  function normalizeDisplay(raw) {
    if (!raw || typeof raw !== 'object') return null;
    const msg = (raw.message && typeof raw.message === 'object') ? raw.message : {};
    const sess = (raw.session && typeof raw.session === 'object') ? raw.session : {};
    const pick = (k, fb) => (msg[k] !== undefined && msg[k] !== null)
      ? msg[k]
      : (raw[k] !== undefined && raw[k] !== null ? raw[k] : fb);

    const content = pick('content', '');
    let steps = Array.isArray(pick('steps', null)) ? pick('steps', []) : [];
    if (!steps.length) {
      const legacyReason = String(pick('reasoning', '') || '');
      const legacyTcs = Array.isArray(pick('tool_calls', null)) ? pick('tool_calls', []) : [];
      const legacyTrs = Array.isArray(pick('tool_results', null)) ? pick('tool_results', []) : [];
      if (legacyReason || legacyTcs.length || legacyTrs.length) {
        const s = {};
        if (legacyReason) s.reasoning = legacyReason;
        if (legacyTcs.length) s.tool_calls = legacyTcs;
        if (legacyTrs.length) s.tool_results = legacyTrs;
        steps = [s];
      }
    }
    const attachments = Array.isArray(pick('attachments', null)) ? pick('attachments', []) : [];
    const sources = Array.isArray(pick('sources', null)) ? pick('sources', []) : [];
    const suggestions = Array.isArray(pick('suggestions', null)) ? pick('suggestions', []) : [];
    const errors = Array.isArray(pick('errors', null)) ? pick('errors', []) : [];
    const usage = pick('usage', null);
    const sender = pick('sender', null);
    const sessionName = sess.name || raw.session_name || null;
    const sessionId = sess.id || raw.session_id || null;

    return {
      schemaVersion: String(raw.schema_version || SCHEMA_VERSION),
      type: 'display',
      nodeId: String(raw.node_id || 'display'),
      status: String(raw.status || 'ok'),
      view: String(raw.view || 'chat'),
      session: { id: sessionId, name: sessionName },
      message: {
        role: 'assistant',
        sender,
        content,
        steps,
        attachments,
        sources,
        suggestions,
        errors,
        usage,
      },
      history: Array.isArray(raw.history) ? raw.history : null,
      data: raw.data !== undefined ? raw.data : null,
      meta: (raw.meta && typeof raw.meta === 'object') ? raw.meta : {},
    };
  }

  /**
   * Build the unified immutable snapshot passed to any Chat renderer.
   */
  function getSnapshot() {
    const state = global.S || {};
    const activeSess = (typeof global.getActiveChatSession === 'function')
      ? global.getActiveChatSession()
      : { id: 'default', title: '新对话', messages: [] };
    const sessions = Array.isArray(state.chatSessions)
      ? state.chatSessions.map((s) => ({
          id: s.id,
          title: s.title || '新对话',
          updatedAt: s.updatedAt || null,
          isNew: !!s.isNew,
          messageCount: Array.isArray(s.messages) ? s.messages.length : 0,
        }))
      : [];
    const messages = Array.isArray(activeSess.messages)
      ? activeSess.messages.map((m, idx) => ({
          index: idx,
          role: m.role || 'assistant',
          content: m.content || '',
          durationMs: m.durationMs || null,
          display: normalizeDisplay(m.display),
        }))
      : [];

    const sc = state.streamingChat || null;
    const streaming = {
      active: !!state.isRunning,
      nodeId: (sc && sc.nodeId) || '',
      content: (sc && sc.content) || '',
      reasoning: (sc && sc.reasoning) || '',
      toolCalls: (sc && Array.isArray(sc.toolCalls)) ? sc.toolCalls : [],
      toolResults: (sc && Array.isArray(sc.toolResults)) ? sc.toolResults : [],
      display: normalizeDisplay(sc && sc.display),
    };

    const mf = (state.manifest && typeof state.manifest === 'object') ? state.manifest : {};
    return {
      schemaVersion: SCHEMA_VERSION,
      rendererId: _activeId,
      agent: {
        name: mf.name || state.bundleRootName || 'AgenArc',
        description: mf.description || '',
        version: mf.version || '',
      },
      session: {
        id: activeSess.id,
        title: activeSess.title || '新对话',
        isNew: !!activeSess.isNew,
      },
      sessions,
      messages,
      streaming,
      runtime: {
        isRunning: !!state.isRunning,
        nodeStatuses: _cloneSafe(state.nodeStatuses || {}),
      },
    };
  }

  /**
   * Unified action controller injected into every Chat renderer.
   */
  function getActions() {
    return {
      sendMessage(text) {
        const clean = String(text == null ? '' : text).trim();
        if (!clean) return;
        const inp = document.getElementById('chatInp');
        if (inp) inp.value = clean;
        if (typeof global.sendChatMessage === 'function') global.sendChatMessage();
      },
      stopExecution() {
        if (typeof global.stopExecution === 'function') global.stopExecution();
      },
      createSession() {
        if (typeof global.createNewChatSession === 'function') global.createNewChatSession();
      },
      selectSession(sessionId) {
        if (typeof global.selectChatSession === 'function') global.selectChatSession(sessionId);
      },
      renameSession(sessionId, newName) {
        if (typeof global.renameChatSession === 'function') return global.renameChatSession(sessionId, newName);
      },
      deleteSession(sessionId) {
        if (typeof global.deleteChatSession === 'function') return global.deleteChatSession(sessionId);
      },
      copyMessage(index) {
        if (typeof global.copyChatMessage === 'function') global.copyChatMessage(index);
      },
      sendSuggestion(text) {
        if (typeof global.sendChatSuggestion === 'function') global.sendChatSuggestion(text);
      },
      toggleSidebar() {
        if (typeof global.toggleChatSidebar === 'function') global.toggleChatSidebar();
      },
      setRenderer(id) {
        return setRenderer(id);
      },
    };
  }

  function _getContext() {
    return {
      schemaVersion: SCHEMA_VERSION,
      actions: getActions(),
      getSnapshot,
      normalizeDisplay,
    };
  }

  function _syncCustomMountVisibility() {
    const isCustom = _activeId !== 'default';
    const scrollEl = document.getElementById('chatScroll');
    const compEl = document.querySelector('#chatMain .chat-composer-outer');
    const mountEl = document.getElementById('chatCustomMount');
    if (scrollEl) scrollEl.style.display = isCustom ? 'none' : '';
    if (compEl) compEl.style.display = isCustom ? 'none' : '';
    if (mountEl) mountEl.style.display = isCustom ? 'flex' : 'none';
  }

  function _updateSwitcherUI() {
    const sel = document.getElementById('chatRendererSelect');
    if (!sel) return;
    const items = listRenderers();
    sel.style.display = items.length > 1 ? '' : 'none';
    sel.innerHTML = items.map((r) =>
      `<option value="${String(r.id).replace(/"/g, '&quot;')}"${r.id === _activeId ? ' selected' : ''}>${r.name}</option>`
    ).join('');
  }

  function registerRenderer(id, renderer) {
    const cleanId = String(id || '').trim();
    if (!cleanId || !renderer || typeof renderer !== 'object') {
      throw new Error('AgenArcChat.registerRenderer requires (id, rendererObject)');
    }
    _renderers.set(cleanId, {
      id: cleanId,
      name: String(renderer.name || cleanId),
      mount: typeof renderer.mount === 'function' ? renderer.mount : null,
      render: typeof renderer.render === 'function' ? renderer.render : null,
      onStream: typeof renderer.onStream === 'function' ? renderer.onStream : null,
      onDisplay: typeof renderer.onDisplay === 'function' ? renderer.onDisplay : null,
      unmount: typeof renderer.unmount === 'function' ? renderer.unmount : null,
    });
    _updateSwitcherUI();
    return _renderers.get(cleanId);
  }

  function listRenderers() {
    return Array.from(_renderers.values()).map((r) => ({ id: r.id, name: r.name }));
  }

  function setRenderer(id) {
    const targetId = _renderers.has(id) ? id : 'default';
    const mountEl = document.getElementById('chatCustomMount');
    if (_mountedId && _mountedId !== targetId) {
      const prev = _renderers.get(_mountedId);
      if (prev && prev.unmount && mountEl) {
        try { prev.unmount(mountEl); } catch (e) { console.error('[AgenArcChat] unmount error:', e); }
      }
      if (mountEl) mountEl.innerHTML = '';
      _mountedId = null;
    }
    _activeId = targetId;
    _syncCustomMountVisibility();
    _updateSwitcherUI();

    const next = _renderers.get(_activeId);
    if (next && _activeId !== 'default' && mountEl) {
      if (next.mount) {
        try { next.mount(mountEl, _getContext()); } catch (e) { console.error('[AgenArcChat] mount error:', e); }
      }
      _mountedId = _activeId;
    }
    emitRender();
    return _activeId;
  }

  /**
   * Register a sandboxed HTML page (e.g. bundle `ui/chat.html`) via postMessage bridge.
   */
  function registerIframeRenderer(id, opts) {
    const url = opts && opts.url ? String(opts.url) : '';
    const name = (opts && opts.name) || id;
    let iframeEl = null;
    let msgHandler = null;

    function _post(type, payload) {
      if (!iframeEl || !iframeEl.contentWindow) return;
      try {
        iframeEl.contentWindow.postMessage({ source: 'agenarc-host', schemaVersion: SCHEMA_VERSION, type, payload }, '*');
      } catch (_) {}
    }

    return registerRenderer(id, {
      name,
      mount(container, ctx) {
        container.innerHTML = '';
        iframeEl = document.createElement('iframe');
        iframeEl.src = url;
        iframeEl.className = 'chat-custom-iframe';
        iframeEl.setAttribute('title', name);
        iframeEl.addEventListener('load', () => {
          _post('agenarc:snapshot', ctx.getSnapshot());
        });
        container.appendChild(iframeEl);

        msgHandler = (ev) => {
          if (!iframeEl || ev.source !== iframeEl.contentWindow) return;
          const d = ev.data;
          if (!d || typeof d !== 'object') return;
          if (d.type === 'agenarc:ready') {
            _post('agenarc:snapshot', ctx.getSnapshot());
            return;
          }
          if (d.type === 'agenarc:action' && typeof d.action === 'string') {
            const fn = ctx.actions[d.action];
            if (typeof fn === 'function') {
              const args = Array.isArray(d.args) ? d.args : (d.payload !== undefined ? [d.payload] : []);
              fn(...args);
            }
          }
        };
        global.addEventListener('message', msgHandler);
      },
      render(snapshot) { _post('agenarc:snapshot', snapshot); },
      onStream(snapshot) { _post('agenarc:stream', snapshot); },
      onDisplay(envelope) { _post('agenarc:display', envelope); },
      unmount(container) {
        if (msgHandler) { global.removeEventListener('message', msgHandler); msgHandler = null; }
        iframeEl = null;
        container.innerHTML = '';
      },
    });
  }

  function subscribe(fn) {
    if (typeof fn === 'function') _listeners.add(fn);
    return () => _listeners.delete(fn);
  }

  function _notifyListeners(event, payload) {
    _listeners.forEach((fn) => {
      try { fn(event, payload); } catch (_) {}
    });
  }

  function emitRender() {
    const snap = getSnapshot();
    const r = _renderers.get(_activeId);
    if (r && r.render) {
      try { r.render(snap, _getContext()); } catch (e) { console.error('[AgenArcChat] render error:', e); }
    }
    _notifyListeners('render', snap);
  }

  function emitStream() {
    const snap = getSnapshot();
    const r = _renderers.get(_activeId);
    if (r && r.onStream) {
      try { r.onStream(snap, _getContext()); } catch (e) { console.error('[AgenArcChat] stream error:', e); }
    } else if (r && r.render) {
      try { r.render(snap, _getContext()); } catch (e) { console.error('[AgenArcChat] render error:', e); }
    }
    _notifyListeners('stream', snap);
  }

  function emitDisplay(rawEnvelope) {
    const norm = normalizeDisplay(rawEnvelope);
    if (!norm) return;
    // Honor Display.view hint when it matches a registered custom renderer
    if (norm.view && norm.view !== 'chat' && _renderers.has(norm.view) && _activeId !== norm.view) {
      setRenderer(norm.view);
    }
    const r = _renderers.get(_activeId);
    if (r && r.onDisplay) {
      try { r.onDisplay(norm, _getContext()); } catch (e) { console.error('[AgenArcChat] display error:', e); }
    }
    _notifyListeners('display', norm);
  }

  async function bootstrap() {
    if (_bootstrapped) return;
    _bootstrapped = true;
    _syncCustomMountVisibility();
    _updateSwitcherUI();

    try {
      const res = await fetch('/api/chat-ui/config');
      if (!res.ok) return;
      const cfg = await res.json();
      const bu = cfg && cfg.bundleUi;
      if (bu && bu.url) {
        if (bu.type === 'html') {
          registerIframeRenderer('bundle-custom', { name: bu.name || 'Custom Chat UI', url: bu.url });
          if (bu.autoActivate !== false) setRenderer('bundle-custom');
        } else if (bu.type === 'js') {
          await new Promise((resolve) => {
            const sc = document.createElement('script');
            sc.src = bu.url;
            sc.onload = resolve;
            sc.onerror = resolve;
            document.head.appendChild(sc);
          });
          if (cfg.defaultRenderer && _renderers.has(cfg.defaultRenderer)) {
            setRenderer(cfg.defaultRenderer);
          }
        }
      }
    } catch (_) {
      // Optional endpoint; default renderer stays active
    }
  }

  // Register built-in default renderer (delegates to panels.js internal DOM renderer)
  registerRenderer('default', {
    name: '默认 Chat',
    render() {
      if (typeof global._renderDefaultChatDom === 'function') global._renderDefaultChatDom();
    },
    onStream() {
      if (typeof global._updateDefaultStreamingChatDom === 'function') global._updateDefaultStreamingChatDom();
    },
  });

  global.AgenArcChat = {
    SCHEMA_VERSION,
    normalizeDisplay,
    getSnapshot,
    getActions,
    registerRenderer,
    registerIframeRenderer,
    listRenderers,
    setRenderer,
    getActiveRendererId: () => _activeId,
    subscribe,
    emitRender,
    emitStream,
    emitDisplay,
    bootstrap,
  };
})(typeof window !== 'undefined' ? window : globalThis);
