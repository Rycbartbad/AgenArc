/* Canvas rendering, Auto-Layout, Fit/Zoom, Minimap, Drag/Edge interaction & Context Menu */
function getCA() { return document.getElementById('ca'); }
function getNC() { return document.getElementById('nc'); }
function getEG() { return document.getElementById('eg'); }

function cPos(e) {
  const ca = getCA();
  const r = ca.getBoundingClientRect();
  return { x: (e.clientX - r.left - S.panX) / S.zoom, y: (e.clientY - r.top - S.panY) / S.zoom };
}

function xf() {
  const t = `translate(${S.panX}px,${S.panY}px) scale(${S.zoom})`;
  const nc = getNC();
  const eg = getEG();
  if (nc) {
    nc.style.transform = t;
    nc.style.transformOrigin = '0 0';
  }
  if (eg) {
    eg.style.transform = t;
    eg.style.transformOrigin = '0 0';
  }
  syncToolbarButtons();
  renderMinimap();
}

function estimateNodeHeight(n) {
  const hasSub = normalizeType(n.type) === 'SubGraph' || normalizeType(n.type) === 'Destructure';
  const inpN = inpPorts(n).length;
  const outPs = outPorts(n).length;
  return (hasSub ? 68 : 54) + Math.max(inpN + outPs, 1) * 26;
}

function findPortElement(nodeId, port, isIn) {
  if (!port) return null;
  const nid = CSS.escape(nodeId);
  if (isIn) {
    const p = CSS.escape(port);
    return document.querySelector(`#nc [data-nid="${nid}"][data-port="${p}"][data-dir="in"]`);
  }
  const candidates = [port];
  if (port.includes('.')) {
    const parts = port.split('.');
    for (let i = parts.length - 1; i >= 1; i--) candidates.push(parts.slice(0, i).join('.'));
  }
  for (const cand of candidates) {
    const p = CSS.escape(cand);
    const hit = document.querySelector(
      `#nc [data-nid="${nid}"][data-port="${p}"][data-dir="out"], #nc [data-nid="${nid}"][data-port="${p}"][data-dir="exec-out"]`
    );
    if (hit) return hit;
  }
  return null;
}

function fallbackPortY(node, port, isIn) {
  const ps = isIn ? inpPorts(node) : outPorts(node);
  const idx = ps.indexOf(port);
  if (idx < 0) return node.y + 56;
  const inpCount = isIn ? 0 : inpPorts(node).length;
  const nBefore = isIn ? idx : inpCount + idx;
  return node.y + 52 + nBefore * 25 + 9;
}

function portCenter(node, port, isIn) {
  const el = findPortElement(node.id, port, isIn);
  const ca = getCA();
  if (el && ca) {
    const r = el.getBoundingClientRect();
    const cr = ca.getBoundingClientRect();
    return {
      x: (r.left + r.width / 2 - cr.left - S.panX) / S.zoom,
      y: (r.top + r.height / 2 - cr.top - S.panY) / S.zoom,
    };
  }
  return { x: isIn ? node.x : node.x + 250, y: fallbackPortY(node, port, isIn) };
}

function headerCenterY(node) {
  const hdr = document.querySelector(`#nc .node-header[data-nid="${CSS.escape(node.id)}"]`);
  const ca = getCA();
  if (hdr && ca) {
    const r = hdr.getBoundingClientRect();
    const cr = ca.getBoundingClientRect();
    return (r.top + r.height / 2 - cr.top - S.panY) / S.zoom;
  }
  return node.y + 22;
}

function portY(node, port, isIn) {
  return portCenter(node, port, isIn).y;
}

function edgeEndpoints(e) {
  const s = $(e.s);
  const t = $(e.t);
  if (!s || !t) return null;
  const isControl = e.flowType === 'control';
  if (isControl) {
    const src = T(s.type).dynamic
      ? portCenter(s, e.sp || '', false)
      : { x: s.x + 250, y: headerCenterY(s) };
    const tgt = { x: t.x, y: headerCenterY(t) };
    return { isControl, src, tgt, cp: Math.max(Math.abs(tgt.x - src.x) * 0.4, 42) };
  }
  const sp = e.sp || outPorts(s)[0] || 'payload';
  const tp = e.tp || inpPorts(t)[0] || 'input';
  const src = portCenter(s, sp, false);
  const tgt = portCenter(t, tp, true);
  return { isControl, src, tgt, cp: Math.max(Math.abs(tgt.x - src.x) * 0.45, 50) };
}

function edgeBezier(ep, e) {
  const { src, tgt, cp } = ep;
  if (tgt.x <= src.x + 15) {
    const span = Math.max(0, src.x - tgt.x);
    const lift = Math.min(260, 105 + span * 0.14);
    const tgtNode = e && e.t ? $(e.t) : null;
    const goBelow = (tgtNode && normalizeType(tgtNode.type) === 'Trigger') || src.y > tgt.y + 30;
    const dir = goBelow ? 1 : -1;
    return {
      src,
      tgt,
      c1: { x: src.x + 75, y: src.y + dir * lift },
      c2: { x: tgt.x - 75, y: tgt.y + dir * lift },
    };
  }
  return {
    src,
    tgt,
    c1: { x: src.x + cp, y: src.y },
    c2: { x: tgt.x - cp, y: tgt.y },
  };
}

function hitEdge(mx, my, thr) {
  for (let i = 0; i < S.edges.length; i++) {
    const ed = S.edges[i];
    const ep = edgeEndpoints(ed);
    if (!ep) continue;
    const { src, tgt, c1, c2 } = edgeBezier(ep, ed);
    const estLen = Math.hypot(tgt.x - src.x, tgt.y - src.y) + Math.abs(c1.y - src.y) * 2 + 100;
    const steps = Math.max(16, Math.ceil(estLen / 6));
    for (let k = 0; k <= steps; k++) {
      const uT = k / steps;
      const u = 1 - uT;
      const x = u * u * u * src.x + 3 * u * u * uT * c1.x + 3 * u * uT * uT * c2.x + uT * uT * uT * tgt.x;
      const y = u * u * u * src.y + 3 * u * u * uT * c1.y + 3 * u * uT * uT * c2.y + uT * uT * uT * tgt.y;
      if (Math.abs(mx - x) < thr && Math.abs(my - y) < thr) return i;
    }
  }
  return -1;
}

function drawE() {
  const eg = getEG();
  if (!eg) return;
  eg.innerHTML = '';
  S.edges.forEach((e, idx) => {
    const ep = edgeEndpoints(e);
    if (!ep) return;
    const { isControl } = ep;
    const { src, tgt, c1, c2 } = edgeBezier(ep, e);
    const p = document.createElementNS('http://www.w3.org/2000/svg', 'path');
    p.setAttribute('d', `M ${src.x} ${src.y} C ${c1.x} ${c1.y}, ${c2.x} ${c2.y}, ${tgt.x} ${tgt.y}`);
    let cls = 'edge ' + (isControl ? 'control-flow' : 'active');
    if (idx === S.selEdge) cls += ' selected';
    if (S.isRunning) cls += ' animating';
    p.setAttribute('class', cls);
    p.setAttribute('marker-end', isControl ? 'url(#ao)' : 'url(#aa)');
    p.setAttribute('data-idx', String(idx));
    p.addEventListener('click', (ev) => {
      ev.stopPropagation();
      S.selEdge = idx;
      S.selId = null;
      render();
    });
    eg.appendChild(p);
  });
}

function render() {
  const nc = getNC();
  if (!nc) return;
  nc.innerHTML = '';
  S.nodes.forEach((n) => {
    const d = T(n.type);
    const isVisual = !!d.visualOnly;
    const st = isVisual ? '' : (S.nodeStatuses[n.id] || '');
    const el = document.createElement('div');
    let cls = 'node';
    if (n.id === S.selId) cls += ' active';
    if (st === 'running') cls += ' executing';
    else if (st === 'failed') cls += ' status-failed';
    else if (st === 'skipped') cls += ' status-skipped';
    el.className = cls;
    el.style.left = `${n.x}px`;
    el.style.top = `${n.y}px`;

    const ops = outPorts(n);
    const ips = inpPorts(n);
    const isCtrl = !!d.dynamic;
    const bodyHtml =
      ips
        .map(
          (p) =>
            `<div class="port-row"><div class="port port-in" data-nid="${escAttr(n.id)}" data-port="${escAttr(p)}" data-dir="in" title="In: ${escAttr(p)}"></div><span style="margin-left:4px;color:var(--text-dim);">${esc(p)}</span></div>`
        )
        .join('') +
      (!isCtrl
        ? ops
            .map((p) => {
              const canUnpack = getPortSubfields(n, p).length > 0;
              const title = `Out: ${p}${canUnpack ? ' (drag to empty canvas to destructure)' : ''}`;
              return `<div class="port-row port-row-out"><span style="margin-right:4px;color:var(--text-focus);">${esc(p)}</span><div class="port port-out" data-nid="${escAttr(n.id)}" data-port="${escAttr(p)}" data-dir="out" title="${escAttr(title)}"></div></div>`;
            })
            .join('')
        : ops
            .map(
              (p) =>
                `<div class="port-row port-row-out"><span style="margin-right:4px;color:var(--orange);font-family:var(--font-mono);font-size:9px;">[${esc(p)}]</span><div class="port port-out port-branch" data-nid="${escAttr(n.id)}" data-port="${escAttr(p)}" data-dir="exec-out" title="Branch: ${escAttr(p)}"></div></div>`
            )
            .join(''));

    let subLabel = '';
    if (n.type === 'SubGraph' && n.config && n.config.bundle) {
      subLabel = `<div class="node-sub-label">${esc(n.config.bundle)}</div>`;
    } else if (normalizeType(n.type) === 'Destructure') {
      const origin = resolveDestructureSource(n.id);
      const fromText = origin ? `${origin.nodeId}.${origin.portPath}` : (n.config && n.config.sourcePort ? `${n.config.sourcePort} (unlinked)` : 'unlinked');
      subLabel = `<div class="node-sub-label">${esc(fromText)}</div>`;
    }

    el.innerHTML = `<div class="node-header" data-nid="${escAttr(n.id)}">
      ${isVisual ? '' : `<div class="port exec-port exec-in-place" data-nid="${escAttr(n.id)}" data-port="__exec__" data-dir="exec-in" title="Control In"></div>`}
      <div class="node-title-wrap">
        <div class="node-title-row">
          <span class="node-icon-badge" style="color:${d.cl};background:color-mix(in srgb, ${d.cl} 16%, transparent);"><i class="${d.ic}"></i></span>
          <span class="truncate">${esc(n.label || n.id)}</span>
        </div>
        ${subLabel}
      </div>
      <div class="node-header-right">
        ${isVisual ? '' : `<span class="node-status-dot ${st}"></span>`}
        <span class="node-badge" style="color:${d.cl};">${esc(d.bd)}</span>
      </div>
      ${(isCtrl || isVisual) ? '' : `<div class="port exec-port exec-out-place" data-nid="${escAttr(n.id)}" data-port="__exec__" data-dir="exec-out" title="Control Out"></div>`}
    </div>${bodyHtml ? `<div class="node-body">${bodyHtml}</div>` : ''}`;

    nc.appendChild(el);
    el.querySelector('.node-header')?.addEventListener('mousedown', onHead);
    el.addEventListener('contextmenu', (ev) => {
      ev.preventDefault();
      ev.stopPropagation();
      sel(n.id);
      showContextMenu(ev.clientX, ev.clientY, n.id);
    });
    el.querySelectorAll('.port').forEach((p) => p.addEventListener('mousedown', onPort));
  });

  xf();
  requestAnimationFrame(() => drawE());
  updStat();
  if (typeof updIns === 'function') updIns();
}

function sel(id) {
  S.selId = id;
  S.selEdge = -1;
  document.querySelectorAll('#nc .node').forEach((el) => {
    el.classList.toggle('active', el.querySelector('.node-header')?.dataset.nid === id);
  });
  if (typeof updIns === 'function') updIns();
}

function updStat() {
  const sn = document.getElementById('statN');
  const se = document.getElementById('statE');
  if (sn) sn.textContent = String(S.nodes.length);
  if (se) se.textContent = String(S.edges.length);
}

// ─── Layout & Viewport Controls ───
function layoutNodesTopological(rawNodes, rawEdges) {
  if (!rawNodes.length) return {};
  const nodeMap = {};
  const rawAdj = {};
  const inEdgesOf = {};
  rawNodes.forEach((n) => {
    nodeMap[n.id] = n;
    rawAdj[n.id] = [];
    inEdgesOf[n.id] = [];
  });

  rawEdges.forEach((e) => {
    const src = e.source !== undefined ? e.source : e.s;
    const tgt = e.target !== undefined ? e.target : e.t;
    const sp = e.sourcePort !== undefined ? e.sourcePort : (e.sp || '');
    const tgtNode = nodeMap[tgt];
    if (src && tgt && src !== tgt && tgtNode && normalizeType(tgtNode.type) !== 'Trigger') {
      if (rawAdj[src] && !rawAdj[src].includes(tgt)) rawAdj[src].push(tgt);
      inEdgesOf[tgt].push({ src, sp });
    }
  });

  // 3-color DFS from Triggers / zero-indegree sources to identify cycle back-edges.
  const color = {};
  rawNodes.forEach((n) => { color[n.id] = 0; });
  const backEdges = new Set();
  const dfsVisit = (u) => {
    color[u] = 1;
    (rawAdj[u] || []).forEach((v) => {
      if (color[v] === 1) {
        backEdges.add(`${u}\t${v}`);
      } else if (color[v] === 0) {
        dfsVisit(v);
      }
    });
    color[u] = 2;
  };

  const hasRawIn = {};
  rawNodes.forEach((n) => { hasRawIn[n.id] = false; });
  Object.values(rawAdj).forEach((tgts) => tgts.forEach((t) => { hasRawIn[t] = true; }));
  const dfsOrder = [
    ...rawNodes.filter((n) => normalizeType(n.type) === 'Trigger'),
    ...rawNodes.filter((n) => normalizeType(n.type) !== 'Trigger' && !hasRawIn[n.id]),
    ...rawNodes,
  ];
  dfsOrder.forEach((n) => {
    if (color[n.id] === 0) dfsVisit(n.id);
  });

  // Build cycle-free DAG adjacency and compute longest-path topological layers.
  const adj = {};
  const indeg = {};
  const prevParents = {};
  rawNodes.forEach((n) => {
    adj[n.id] = [];
    indeg[n.id] = 0;
    prevParents[n.id] = [];
  });
  Object.entries(rawAdj).forEach(([u, vs]) => {
    vs.forEach((v) => {
      if (!backEdges.has(`${u}\t${v}`)) {
        adj[u].push(v);
        indeg[v]++;
        prevParents[v].push(u);
      }
    });
  });

  const layerOf = {};
  rawNodes.forEach((n) => { layerOf[n.id] = 0; });
  const q = rawNodes.filter((n) => indeg[n.id] === 0).map((n) => n.id);
  while (q.length) {
    const id = q.shift();
    (adj[id] || []).forEach((tid) => {
      const cand = (layerOf[id] || 0) + 1;
      if (cand > layerOf[tid]) layerOf[tid] = cand;
      indeg[tid]--;
      if (indeg[tid] === 0) q.push(tid);
    });
  }

  const maxL = Math.max(...rawNodes.map((n) => layerOf[n.id] || 0), 0);
  const layers = [];
  for (let i = 0; i <= maxL; i++) layers.push([]);
  rawNodes.forEach((n) => layers[layerOf[n.id] || 0].push(n));

  // Order rows inside each layer using adjacent parent rank + parent source-port order.
  const rankMap = {};
  const parentAnchor = (nid, curLayer) => {
    const ps = (prevParents[nid] || []).filter((p) => rankMap[p] !== undefined);
    if (!ps.length) return 0;
    let totalWeight = 0;
    let weightedSum = 0;
    ps.forEach((pid) => {
      const pNode = nodeMap[pid];
      const pOuts = pNode ? outPorts(pNode) : [];
      const matchingEdge = (inEdgesOf[nid] || []).find((ed) => ed.src === pid && ed.sp);
      const portIdx = matchingEdge ? pOuts.indexOf(matchingEdge.sp) : -1;
      const isDirectParent = layerOf[pid] === curLayer - 1;
      const w = isDirectParent ? 4 : 1;
      const portBias = portIdx >= 0 ? (portIdx / Math.max(pOuts.length, 1)) * 0.6 : 0;
      weightedSum += w * (rankMap[pid] + portBias);
      totalWeight += w;
    });
    return weightedSum / totalWeight;
  };
  for (let li = 0; li < layers.length; li++) {
    if (li > 0) {
      layers[li].sort((a, b) => parentAnchor(a.id, li) - parentAnchor(b.id, li));
    }
    layers[li].forEach((n, idx) => { rankMap[n.id] = idx; });
  }

  const gapX = 330;
  const gapY = 52;
  const startX = 40;
  const ca = getCA();
  const canvH = (ca && ca.clientHeight) || window.innerHeight || 620;
  const term = document.getElementById('term');
  const termH = term && !term.classList.contains('collapsed') ? term.offsetHeight + 24 : 50;
  const avail = Math.max(canvH - termH, 240);

  const positions = {};
  layers.forEach((layer, li) => {
    const colH = layer.reduce((s, n) => s + estimateNodeHeight(n) + gapY, 0) - gapY;
    let y = Math.max(64, (avail - colH) / 2);
    layer.forEach((n) => {
      positions[n.id] = { x: startX + li * gapX, y: Math.round(y) };
      y += estimateNodeHeight(n) + gapY;
    });
  });
  return positions;
}

function autoLayout() {
  if (!S.nodes.length) return;
  pushHist();
  const positions = layoutNodesTopological(S.nodes, S.edges);
  S.nodes.forEach((n) => {
    if (positions[n.id]) {
      n.x = positions[n.id].x;
      n.y = positions[n.id].y;
    }
  });
  render();
  fitView();
  saveLocalLayout();
  toast('Auto-layout applied', 'info');
}

function fitView() {
  const ca = getCA();
  if (!ca || !S.nodes.length) {
    S.zoom = 1;
    S.panX = 40;
    S.panY = 40;
    xf();
    return;
  }
  const rect = ca.getBoundingClientRect();
  const term = document.getElementById('term');
  const termH = term && !term.classList.contains('collapsed') ? term.offsetHeight + 22 : 52;
  const usableW = Math.max(rect.width - 96, 200);
  const usableH = Math.max(rect.height - termH - 120, 180);

  let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
  S.nodes.forEach((n) => {
    const h = estimateNodeHeight(n);
    minX = Math.min(minX, n.x);
    minY = Math.min(minY, n.y);
    maxX = Math.max(maxX, n.x + 250);
    maxY = Math.max(maxY, n.y + h);
  });

  const gw = Math.max(maxX - minX, 250);
  const gh = Math.max(maxY - minY, 100);
  S.zoom = Math.max(0.3, Math.min(1.15, Math.min(usableW / gw, usableH / gh)));
  S.panX = (rect.width - gw * S.zoom) / 2 - minX * S.zoom;
  S.panY = (rect.height - termH - gh * S.zoom) / 2 - minY * S.zoom + 16;
  xf();
}

function zoomBy(delta) {
  const ca = getCA();
  if (!ca) return;
  const r = ca.getBoundingClientRect();
  const cx = r.width / 2;
  const cy = r.height / 2;
  const nz = Math.max(0.25, Math.min(2.5, Number((S.zoom + delta).toFixed(2))));
  const sc = nz / S.zoom;
  S.panX = cx - sc * (cx - S.panX);
  S.panY = cy - sc * (cy - S.panY);
  S.zoom = nz;
  xf();
}

function resetZoom() {
  S.zoom = 1;
  S.panX = 40;
  S.panY = 40;
  xf();
}

function centerOnNode(nid) {
  const n = $(nid);
  const ca = getCA();
  if (!n || !ca) return;
  const r = ca.getBoundingClientRect();
  S.panX = r.width / 2 - n.x * S.zoom - 125 * S.zoom;
  S.panY = r.height / 2 - n.y * S.zoom - 60 * S.zoom;
  xf();
}

function toggleGridSnap() {
  S.gridSnap = !S.gridSnap;
  syncToolbarButtons();
  toast(S.gridSnap ? 'Grid snap enabled (20px)' : 'Grid snap disabled', 'info');
}

// ─── Minimap ───
function getMinimapTransform(canvasEl) {
  const w = canvasEl.width;
  const h = canvasEl.height;
  let minX = 0, minY = 0, maxX = 1000, maxY = 600;
  if (S.nodes.length) {
    minX = Infinity; minY = Infinity; maxX = -Infinity; maxY = -Infinity;
    S.nodes.forEach((n) => {
      minX = Math.min(minX, n.x);
      minY = Math.min(minY, n.y);
      maxX = Math.max(maxX, n.x + 250);
      maxY = Math.max(maxY, n.y + estimateNodeHeight(n));
    });
    minX -= 120; minY -= 80; maxX += 120; maxY += 80;
  }
  const scale = Math.min((w - 12) / Math.max(maxX - minX, 1), (h - 12) / Math.max(maxY - minY, 1));
  return { minX, minY, scale, padX: 6, padY: 6 };
}

function renderMinimap() {
  const c = document.getElementById('minimapCanvas');
  const ca = getCA();
  if (!c || !ca) return;
  const ctx = c.getContext('2d');
  if (!ctx) return;
  ctx.clearRect(0, 0, c.width, c.height);

  const { minX, minY, scale, padX, padY } = getMinimapTransform(c);
  const cs = getComputedStyle(document.body);
  const cv = (name, fb) => (cs.getPropertyValue(name) || '').trim() || fb;
  const primaryClr = cv('--md-primary', cv('--blue', '#4b89e3'));
  const stClr = {
    running: cv('--orange', '#ffb95c'),
    completed: cv('--green', '#7dd88c'),
    failed: cv('--red', '#f2b8b5'),
    skipped: cv('--text-dim', '#8e9099'),
  };
  const edgeClr = cv('--border-hover', 'rgba(148,163,184,0.4)');
  const nodeBaseClr = cv('--text-dim', '#8e9099');

  // Edges
  ctx.strokeStyle = edgeClr;
  ctx.lineWidth = 1;
  S.edges.forEach((e) => {
    const s = $(e.s);
    const t = $(e.t);
    if (!s || !t) return;
    ctx.beginPath();
    ctx.moveTo(padX + (s.x + 250 - minX) * scale, padY + (s.y + 25 - minY) * scale);
    ctx.lineTo(padX + (t.x - minX) * scale, padY + (t.y + 25 - minY) * scale);
    ctx.stroke();
  });

  // Nodes
  S.nodes.forEach((n) => {
    const nx = padX + (n.x - minX) * scale;
    const ny = padY + (n.y - minY) * scale;
    const nw = Math.max(250 * scale, 5);
    const nh = Math.max(estimateNodeHeight(n) * scale, 4);
    const nst = S.nodeStatuses[n.id];
    ctx.fillStyle = n.id === S.selId ? primaryClr : (stClr[nst] || nodeBaseClr);
    ctx.fillRect(nx, ny, nw, nh);
  });

  // Viewport rect
  const cr = ca.getBoundingClientRect();
  const vx = (-S.panX / S.zoom - minX) * scale + padX;
  const vy = (-S.panY / S.zoom - minY) * scale + padY;
  const vw = (cr.width / S.zoom) * scale;
  const vh = (cr.height / S.zoom) * scale;
  ctx.strokeStyle = primaryClr;
  ctx.lineWidth = 1.4;
  ctx.strokeRect(vx, vy, vw, vh);
}

// ─── Node Dragging & Edge Creation ───
function onHead(e) {
  if (e.button !== 0) return;
  const id = e.currentTarget.dataset.nid;
  if (!id) return;
  e.stopPropagation();
  e.preventDefault();
  const n = $(id);
  if (!n) return;
  pushHist();
  sel(id);
  S.dragId = id;
  const cp = cPos(e);
  S.dOffX = cp.x - n.x;
  S.dOffY = cp.y - n.y;
  document.addEventListener('mousemove', onDrag);
  document.addEventListener('mouseup', onDragEnd);
}

function onDrag(e) {
  if (!S.dragId) return;
  const n = $(S.dragId);
  if (!n) return;
  const cp = cPos(e);
  n.x = snapCoord(cp.x - S.dOffX);
  n.y = snapCoord(cp.y - S.dOffY);
  const el = document.querySelector(`#nc .node-header[data-nid="${CSS.escape(S.dragId)}"]`)?.closest('.node');
  if (el) {
    el.style.left = `${n.x}px`;
    el.style.top = `${n.y}px`;
  }
  drawE();
  xf();
}

function onDragEnd() {
  S.dragId = null;
  document.removeEventListener('mousemove', onDrag);
  document.removeEventListener('mouseup', onDragEnd);
  saveLocalLayout();
  render();
  saveGraph();
}

function edgeSourceStart(n, edgeSrc) {
  const isCtrl = edgeSrc.isExec;
  if (isCtrl && !T(n.type).dynamic) return { x: n.x + 250, y: headerCenterY(n) };
  return portCenter(n, edgeSrc.port || '', false);
}

function createDataEdge(srcId, srcPort, tgtId, tgtPort) {
  const ex = S.edges.some((ed) => ed.s === srcId && ed.sp === srcPort && ed.t === tgtId && ed.tp === tgtPort);
  if (ex) {
    toast('Connection already exists', 'warn');
    return false;
  }
  pushHist();
  const tgtNode = $(tgtId);
  if (tgtNode && normalizeType(tgtNode.type) === 'Destructure') {
    S.edges = S.edges.filter((ed) => !(ed.t === tgtId && ed.flowType !== 'control'));
    const srcNode = $(srcId);
    const hasOutEdges = S.edges.some((ed) => ed.s === tgtId);
    if (srcNode && (!hasOutEdges || !tgtNode.config || !Array.isArray(tgtNode.config.fields) || !tgtNode.config.fields.length)) {
      const subs = getPortSubfields(srcNode, srcPort);
      tgtNode.config = {
        ...(tgtNode.config || {}),
        sourcePort: srcPort,
        fields: subs.map((sf) => sf.name),
      };
      if (!tgtNode.label || tgtNode.label.startsWith('解构 ') || tgtNode.label === 'Destructure') {
        tgtNode.label = `解构 ${srcPort}`;
      }
    } else if (tgtNode.config) {
      tgtNode.config.sourcePort = srcPort;
    }
  }
  S.edges.push({ s: srcId, sp: srcPort, t: tgtId, tp: tgtPort, flowType: 'data' });
  render();
  saveLocalLayout();
  saveGraph();
  log(`Data: ${srcId}.${srcPort} → ${tgtId}.${tgtPort}`, 'var(--blue)');
  toast(`Connected ${srcPort} → ${tgtPort}`, 'success');
  return true;
}

function spawnDestructureNode(srcNode, srcPort, clientX, clientY) {
  const subs = getPortSubfields(srcNode, srcPort);
  if (!subs.length) return false;
  const cp = cPos({ clientX, clientY });
  pushHist();
  const id = gId('Destructure');
  const nx = snapCoord(cp.x - 10);
  const ny = snapCoord(cp.y - 36);
  S.nodes.push({
    id,
    type: 'Destructure',
    label: `解构 ${srcPort}`,
    x: nx,
    y: ny,
    config: {
      sourcePort: srcPort,
      fields: subs.map((sf) => sf.name),
    },
  });
  S.edges.push({ s: srcNode.id, sp: srcPort, t: id, tp: 'input', flowType: 'data' });
  sel(id);
  render();
  saveLocalLayout();
  saveGraph();
  log(`Unpack: ${srcNode.id}.${srcPort} → ${id}`, 'var(--cyan)');
  toast(`已创建解构节点: ${srcPort}`, 'success');
  return true;
}

function onPort(e) {
  e.stopPropagation();
  e.preventDefault();
  const el = e.currentTarget;
  const dir = el.dataset.dir;
  if (dir !== 'out' && dir !== 'exec-out') return;
  S.edgeSrc = {
    nid: el.dataset.nid,
    port: el.dataset.port,
    isExec: dir === 'exec-out',
    startX: e.clientX,
    startY: e.clientY,
  };
  const n = $(S.edgeSrc.nid);
  if (n) {
    const cp = cPos(e);
    const isCtrl = S.edgeSrc.isExec;
    const { x: sx, y: sy } = edgeSourceStart(n, S.edgeSrc);
    const cpOff = Math.max(Math.abs(cp.x - sx) * 0.45, 50);
    const temp = document.createElementNS('http://www.w3.org/2000/svg', 'path');
    temp.setAttribute('class', 'edge' + (isCtrl ? ' control-flow' : ' active'));
    temp.setAttribute('id', 'tempEdge');
    temp.setAttribute('marker-end', 'url(#a' + (isCtrl ? 'o' : 'a') + ')');
    temp.setAttribute('d', `M ${sx} ${sy} C ${sx + cpOff} ${sy}, ${cp.x - cpOff} ${cp.y}, ${cp.x} ${cp.y}`);
    getEG().appendChild(temp);
  }
  document.addEventListener('mousemove', onEdgeMove);
  document.addEventListener('mouseup', onEdgeUp);
}

function onEdgeMove(e) {
  if (!S.edgeSrc) return;
  const temp = document.getElementById('tempEdge');
  const n = $(S.edgeSrc.nid);
  if (!temp || !n) return;
  const { x: sx, y: sy } = edgeSourceStart(n, S.edgeSrc);
  const cpPos = cPos(e);
  const cp = Math.max(Math.abs(cpPos.x - sx) * 0.45, 50);
  temp.setAttribute('d', `M ${sx} ${sy} C ${sx + cp} ${sy}, ${cpPos.x - cp} ${cpPos.y}, ${cpPos.x} ${cpPos.y}`);
}

function onEdgeUp(e) {
  document.removeEventListener('mousemove', onEdgeMove);
  document.removeEventListener('mouseup', onEdgeUp);
  document.getElementById('tempEdge')?.remove();
  if (!S.edgeSrc) return;
  const tgt = document.elementFromPoint(e.clientX, e.clientY);
  if (tgt && (tgt.classList.contains('port') || tgt.classList.contains('exec-port'))) {
    const tDir = tgt.dataset.dir;
    const tid = tgt.dataset.nid;
    const tp = tgt.dataset.port;
    if (tid && tp && tid !== S.edgeSrc.nid) {
      if (S.edgeSrc.isExec && tDir === 'exec-in') {
        const sp = S.edgeSrc.port === '__exec__' ? undefined : S.edgeSrc.port;
        const ex = S.edges.some((ed) => ed.s === S.edgeSrc.nid && ed.t === tid && ed.flowType === 'control' && ed.sp === sp);
        if (!ex) {
          pushHist();
          S.edges.push({ s: S.edgeSrc.nid, sp, t: tid, flowType: 'control' });
          render();
          saveGraph();
          log(`Control: ${S.edgeSrc.nid} → ${tid}`, 'var(--orange)');
          toast('Control edge created', 'success');
        } else toast('Connection already exists', 'warn');
      } else if (!S.edgeSrc.isExec && tDir === 'in') {
        createDataEdge(S.edgeSrc.nid, S.edgeSrc.port, tid, tp);
      }
    }
  } else if (!S.edgeSrc.isExec && (!tgt || !tgt.closest('.node'))) {
    const dist = Math.hypot(e.clientX - (S.edgeSrc.startX || e.clientX), e.clientY - (S.edgeSrc.startY || e.clientY));
    const srcNode = $(S.edgeSrc.nid);
    if (dist > 16 && srcNode) {
      spawnDestructureNode(srcNode, S.edgeSrc.port, e.clientX, e.clientY);
    }
  }
  S.edgeSrc = null;
}

// ─── CRUD: Add, Duplicate, Delete, Reset ───
function addNode(rawType, xOpt, yOpt) {
  const type = normalizeType(rawType);
  const d = TYPES[type];
  if (!d) return;
  pushHist();
  const id = gId(type);
  const r = getCA().getBoundingClientRect();
  const cx = (r.width / 2 - S.panX) / S.zoom;
  const cy = (r.height / 2 - S.panY) / S.zoom;
  const nx = snapCoord(xOpt !== undefined ? xOpt - 125 : cx + (Math.random() - 0.5) * 140 - 125);
  const ny = snapCoord(yOpt !== undefined ? yOpt - 20 : cy + (Math.random() - 0.5) * 80 - 30);
  S.nodes.push({ id, type, label: type, x: nx, y: ny, config: d.defaultConfig ? d.defaultConfig() : {} });
  sel(id);
  render();
  saveLocalLayout();
  saveGraph();
  log(`Added node: ${type} (${id})`, 'var(--blue)');
  toast(`Added ${type}`, 'success');
}

function duplicateNode(id) {
  const orig = $(id);
  if (!orig) return;
  pushHist();
  const newId = gId(orig.type);
  S.nodes.push({
    id: newId,
    type: orig.type,
    label: `${orig.label || orig.type} copy`,
    x: snapCoord(orig.x + 30),
    y: snapCoord(orig.y + 30),
    config: JSON.parse(JSON.stringify(orig.config || {})),
    inp: orig.inp ? [...orig.inp] : undefined,
    out: orig.out ? [...orig.out] : undefined,
  });
  sel(newId);
  render();
  saveLocalLayout();
  saveGraph();
  toast(`Duplicated → ${newId}`, 'success');
}

function duplicateSelectedNode() {
  if (S.selId) duplicateNode(S.selId);
}

function delNode(idOpt) {
  const id = idOpt || S.selId;
  if (!id) return;
  pushHist();
  S.nodes = S.nodes.filter((n) => n.id !== id);
  S.edges = S.edges.filter((e) => e.s !== id && e.t !== id);
  if (S.selId === id) S.selId = null;
  render();
  saveLocalLayout();
  saveGraph();
  log(`Deleted: ${id}`, 'var(--orange)');
  toast(`Deleted ${id}`, 'warn');
}

function resetCanvas() {
  pushHist();
  S.nodes = [];
  S.edges = [];
  S.nidGen = 1;
  S.selId = null;
  S.selEdge = -1;
  S.panX = 40;
  S.panY = 40;
  S.zoom = 1;
  clearExecutionVisuals(true);
  render();
  saveLocalLayout();
  saveGraph();
  log('Canvas reset', 'var(--orange)');
  toast('Canvas reset', 'info');
}

// ─── Graph Conversion (Frontend <-> Backend) ───
function serializeEdges(edgeList = null) {
  const sourceEdges = edgeList || compileGraphForBackend().edges;
  const byPair = {};
  sourceEdges.forEach((e) => {
    const key = `${e.s}\t${e.t}`;
    if (!byPair[key]) byPair[key] = [];
    byPair[key].push(e);
  });
  const out = [];
  Object.values(byPair).forEach((pair) => {
    let hasRich = false;
    const seenData = new Set();
    const seenCtrl = new Set();
    pair.forEach((e) => {
      if (e.flowType === 'data') {
        hasRich = true;
        const sig = `${e.sp || ''}\t${e.tp || ''}`;
        if (!seenData.has(sig)) {
          seenData.add(sig);
          out.push({ source: e.s, sourcePort: e.sp || '', target: e.t, targetPort: e.tp || '' });
        }
      } else if (e.sp) {
        hasRich = true;
        if (!seenCtrl.has(e.sp)) {
          seenCtrl.add(e.sp);
          out.push({ source: e.s, sourcePort: e.sp, target: e.t });
        }
      }
    });
    if (!hasRich && pair.length) {
      out.push({ source: pair[0].s, target: pair[0].t });
    }
  });
  return out;
}

function loadFlowDataIntoCanvas(flowData, savedLayout) {
  const rawNodes = flowData.nodes || [];
  const rawEdges = flowData.edges || [];

  S.nodes = rawNodes.map((n) => {
    const normType = normalizeType(n.type);
    const saved = savedLayout && savedLayout.pos && savedLayout.pos[n.id];
    return {
      id: n.id,
      type: normType,
      label: n.label || n.id,
      x: saved ? saved.x : 40,
      y: saved ? saved.y : 40,
      config: n.config || {},
      inp: n.inputs ? n.inputs.map((p) => p.name) : undefined,
      out: n.outputs ? n.outputs.map((p) => p.name) : undefined,
    };
  });
  S.nidGen = Math.max(S.nodes.length + 1, S.nidGen || 1);

  const visualEdges = [];
  const destrByOriginKey = new Map();

  // Restore saved visual Destructure nodes whose upstream source node still exists (supports chaining).
  const savedVds = (savedLayout && Array.isArray(savedLayout.virtualDestructures))
    ? [...savedLayout.virtualDestructures]
    : [];
  let progressed = true;
  while (progressed && savedVds.length) {
    progressed = false;
    for (let i = savedVds.length - 1; i >= 0; i--) {
      const vd = savedVds[i];
      if (!vd || !vd.id || $(vd.id)) {
        savedVds.splice(i, 1);
        continue;
      }
      if (vd.src && !$(vd.src)) continue;
      const savedPos = savedLayout && savedLayout.pos && savedLayout.pos[vd.id];
      const dNode = {
        id: vd.id,
        type: 'Destructure',
        label: vd.label || `解构 ${vd.sp || ''}`,
        x: savedPos ? savedPos.x : 40,
        y: savedPos ? savedPos.y : 40,
        config: { sourcePort: vd.sp || '', fields: Array.isArray(vd.fields) ? [...vd.fields] : [] },
      };
      S.nodes.push(dNode);
      if (vd.src && vd.sp) {
        visualEdges.push({ s: vd.src, sp: vd.sp, t: dNode.id, tp: 'input', flowType: 'data' });
        const origin = resolveDestructureSource(dNode.id, S.nodes, visualEdges);
        if (origin) destrByOriginKey.set(`${origin.nodeId}\t${origin.portPath}`, dNode);
      }
      savedVds.splice(i, 1);
      progressed = true;
    }
  }

  const ensureDestructureNode = (srcNode, rootPort, subfield) => {
    const key = `${srcNode.id}\t${rootPort}`;
    let dNode = destrByOriginKey.get(key);
    if (!dNode) {
      const id = gId('Destructure');
      const defaults = getPortSubfields(srcNode, rootPort).map((sf) => sf.name);
      if (subfield && !defaults.includes(subfield)) defaults.push(subfield);
      const savedPos = savedLayout && savedLayout.pos && savedLayout.pos[id];
      dNode = {
        id,
        type: 'Destructure',
        label: `解构 ${rootPort}`,
        x: savedPos ? savedPos.x : 40,
        y: savedPos ? savedPos.y : 40,
        config: { sourcePort: rootPort, fields: defaults },
      };
      S.nodes.push(dNode);
      destrByOriginKey.set(key, dNode);
      visualEdges.push({ s: srcNode.id, sp: rootPort, t: dNode.id, tp: 'input', flowType: 'data' });
    } else if (subfield && Array.isArray(dNode.config.fields) && !dNode.config.fields.includes(subfield)) {
      dNode.config.fields.push(subfield);
    }
    return dNode;
  };

  const matchExistingDestr = (srcId, fullSp) => {
    let best = null;
    let bestLen = -1;
    destrByOriginKey.forEach((dNode, k) => {
      const [origId, origPath] = k.split('\t');
      if (origId === srcId && fullSp.startsWith(`${origPath}.`) && origPath.length > bestLen) {
        best = { dNode, subfield: fullSp.slice(origPath.length + 1) };
        bestLen = origPath.length;
      }
    });
    return best;
  };

  const splitDottedPort = (srcNode, fullPort) => {
    if (!srcNode || !fullPort || !fullPort.includes('.')) return null;
    const declared = outPorts(srcNode);
    if (declared.includes(fullPort)) return null;
    const parts = fullPort.split('.');
    for (let i = parts.length - 1; i >= 1; i--) {
      const cand = parts.slice(0, i).join('.');
      if (declared.includes(cand)) {
        return { rootPort: cand, subfield: parts.slice(i).join('.') };
      }
    }
    return { rootPort: parts[0], subfield: parts.slice(1).join('.') };
  };

  rawEdges.forEach((e) => {
    const srcNode = $(e.source);
    const isRouter = srcNode && normalizeType(srcNode.type) === 'Router';
    const hasPorts = e.sourcePort && e.targetPort;
    if (isRouter) {
      visualEdges.push({ s: e.source, sp: e.sourcePort, t: e.target, flowType: 'control' });
      return;
    }
    if (hasPorts && srcNode) {
      const existingMatch = matchExistingDestr(e.source, e.sourcePort);
      if (existingMatch) {
        const { dNode, subfield } = existingMatch;
        if (Array.isArray(dNode.config.fields) && !dNode.config.fields.includes(subfield)) {
          dNode.config.fields.push(subfield);
        }
        visualEdges.push({ s: dNode.id, sp: subfield, t: e.target, tp: e.targetPort, flowType: 'data' });
        return;
      }
      const split = splitDottedPort(srcNode, e.sourcePort);
      if (split) {
        const dNode = ensureDestructureNode(srcNode, split.rootPort, split.subfield);
        visualEdges.push({ s: dNode.id, sp: split.subfield, t: e.target, tp: e.targetPort, flowType: 'data' });
        return;
      }
      visualEdges.push({ s: e.source, sp: e.sourcePort, t: e.target, tp: e.targetPort, flowType: 'data' });
      return;
    }
    visualEdges.push({ s: e.source, t: e.target, flowType: 'control' });
  });

  // Synthesize control lines for non-bypass real-node execution steps (never touching Destructure).
  const realIds = new Set(S.nodes.filter((n) => normalizeType(n.type) !== 'Destructure').map((n) => n.id));
  const triggerIds = new Set(S.nodes.filter((n) => normalizeType(n.type) === 'Trigger').map((n) => n.id));
  const execAdj = {};
  const execIn = {};
  realIds.forEach((id) => {
    execAdj[id] = [];
    execIn[id] = 0;
  });

  const resolvedPairs = [];
  visualEdges.forEach((e) => {
    if (!realIds.has(e.t) || triggerIds.has(e.t)) return;
    let srcReal = e.s;
    if (!realIds.has(srcReal)) {
      const origin = resolveDestructureSource(srcReal, S.nodes, visualEdges);
      if (!origin) return;
      srcReal = origin.nodeId;
    }
    if (!realIds.has(srcReal) || srcReal === e.t) return;
    if (!execAdj[srcReal].includes(e.t)) {
      execAdj[srcReal].push(e.t);
      execIn[e.t]++;
    }
    resolvedPairs.push({ s: srcReal, t: e.t, isDataOnly: e.flowType === 'data' });
  });

  const dfsColor = {};
  realIds.forEach((id) => { dfsColor[id] = 0; });
  const loopBack = new Set();
  const dfsExec = (u) => {
    dfsColor[u] = 1;
    (execAdj[u] || []).forEach((v) => {
      if (dfsColor[v] === 1) loopBack.add(`${u}\t${v}`);
      else if (dfsColor[v] === 0) dfsExec(v);
    });
    dfsColor[u] = 2;
  };
  const zeroIn = [...realIds].filter((id) => execIn[id] === 0 && !triggerIds.has(id));
  [...triggerIds, ...zeroIn, ...realIds].forEach((id) => {
    if (dfsColor[id] === 0) dfsExec(id);
  });

  const canReachIndirectly = (u, v) => {
    if (loopBack.has(`${u}\t${v}`)) return false;
    const vis = new Set([u]);
    const stack = (execAdj[u] || []).filter((w) => w !== v && !loopBack.has(`${u}\t${w}`));
    while (stack.length) {
      const cur = stack.pop();
      if (cur === v) return true;
      if (vis.has(cur)) continue;
      vis.add(cur);
      (execAdj[cur] || []).forEach((nxt) => {
        if (!loopBack.has(`${cur}\t${nxt}`) && !vis.has(nxt)) stack.push(nxt);
      });
    }
    return false;
  };

  resolvedPairs.forEach(({ s, t, isDataOnly }) => {
    if (isDataOnly && !canReachIndirectly(s, t)) {
      visualEdges.push({ s, t, flowType: 'control' });
    }
  });

  const seenCtrl = new Set();
  const seenData = new Set();
  S.edges = visualEdges.filter((e) => {
    if (e.flowType === 'control') {
      const key = `${e.s}\t${e.t}\t${e.sp || ''}`;
      if (seenCtrl.has(key)) return false;
      seenCtrl.add(key);
      return true;
    }
    const key = `${e.s}\t${e.sp || ''}\t${e.t}\t${e.tp || ''}`;
    if (seenData.has(key)) return false;
    seenData.add(key);
    return true;
  });

  const allRealNodesSaved = !!(savedLayout && savedLayout.pos && rawNodes.every((n) => savedLayout.pos[n.id]));
  const autoPos = layoutNodesTopological(S.nodes, S.edges);
  S.nodes.forEach((n) => {
    const saved = allRealNodesSaved && savedLayout.pos[n.id];
    const p = saved || autoPos[n.id] || { x: 40, y: 40 };
    n.x = p.x;
    n.y = p.y;
  });

  S.selId = null;
  S.selEdge = -1;
  render();
  if (allRealNodesSaved && savedLayout.zoom) {
    S.panX = savedLayout.panX || 40;
    S.panY = savedLayout.panY || 40;
    S.zoom = savedLayout.zoom || 1;
    xf();
  } else {
    fitView();
  }
}

// ─── Context Menu ───
function hideContextMenu() {
  const m = document.getElementById('ctxMenu');
  if (m) m.style.display = 'none';
}

function showContextMenu(clientX, clientY, nodeId) {
  const m = document.getElementById('ctxMenu');
  if (!m) return;
  const cp = {
    x: (clientX - getCA().getBoundingClientRect().left - S.panX) / S.zoom,
    y: (clientY - getCA().getBoundingClientRect().top - S.panY) / S.zoom,
  };
  let html = '';
  if (nodeId) {
    html = `
      <div class="ctx-menu-item" onclick="hideContextMenu();sel('${escAttr(nodeId)}');switchTab('inspector');"><span><i class="fas fa-sliders-h mr-2"></i>Inspect</span></div>
      <div class="ctx-menu-item" onclick="hideContextMenu();duplicateNode('${escAttr(nodeId)}');"><span><i class="fas fa-copy mr-2"></i>Duplicate</span><span class="kbd-hint">Ctrl+D</span></div>
      <div class="ctx-menu-sep"></div>
      <div class="ctx-menu-item danger" onclick="hideContextMenu();delNode('${escAttr(nodeId)}');"><span><i class="fas fa-trash-can mr-2"></i>Delete Node</span><span class="kbd-hint">Del</span></div>`;
  } else {
    html = `
      <div class="ctx-menu-item" onclick="hideContextMenu();addNode('LLM_Task',${Math.round(cp.x + 125)},${Math.round(cp.y + 20)});"><span><i class="fas fa-brain mr-2" style="color:var(--purple);"></i>Add LLM_Task</span></div>
      <div class="ctx-menu-item" onclick="hideContextMenu();addNode('Tool_Executor',${Math.round(cp.x + 125)},${Math.round(cp.y + 20)});"><span><i class="fas fa-wrench mr-2" style="color:var(--orange);"></i>Add Tool_Executor</span></div>
      <div class="ctx-menu-item" onclick="hideContextMenu();addNode('Script_Node',${Math.round(cp.x + 125)},${Math.round(cp.y + 20)});"><span><i class="fas fa-code mr-2" style="color:var(--blue);"></i>Add Script_Node</span></div>
      <div class="ctx-menu-item" onclick="hideContextMenu();addNode('Router',${Math.round(cp.x + 125)},${Math.round(cp.y + 20)});"><span><i class="fas fa-random mr-2" style="color:var(--cyan);"></i>Add Router</span></div>
      <div class="ctx-menu-sep"></div>
      <div class="ctx-menu-item" onclick="hideContextMenu();autoLayout();"><span><i class="fas fa-diagram-project mr-2"></i>Auto Layout</span></div>
      <div class="ctx-menu-item" onclick="hideContextMenu();fitView();"><span><i class="fas fa-expand mr-2"></i>Fit View</span></div>
      <div class="ctx-menu-sep"></div>
      <div class="ctx-menu-item danger" onclick="hideContextMenu();resetCanvas();"><span><i class="fas fa-broom mr-2"></i>Clear Canvas</span></div>`;
  }
  m.innerHTML = html;
  m.style.display = 'block';
  const mw = m.offsetWidth || 180;
  const mh = m.offsetHeight || 160;
  m.style.left = `${Math.min(clientX, window.innerWidth - mw - 8)}px`;
  m.style.top = `${Math.min(clientY, window.innerHeight - mh - 8)}px`;
}

// ─── Canvas & Minimap Event Binding ───
function setupCanvasEvents() {
  const ca = getCA();
  if (!ca) return;

  ca.addEventListener('mousedown', (e) => {
    hideContextMenu();
    if (e.target === ca || e.target.tagName === 'svg' || e.target.closest('.svg-layer')) {
      if (S.dragId || S.edgeSrc) return;
      const cp = cPos(e);
      const ei = hitEdge(cp.x, cp.y, 9);
      if (ei >= 0) {
        S.selEdge = ei;
        S.selId = null;
        render();
        e.preventDefault();
        return;
      }
      S.selEdge = -1;
      S.selId = null;
      S.isPan = true;
      S.pS = { x: e.clientX - S.panX, y: e.clientY - S.panY };
      ca.style.cursor = 'grabbing';
      render();
      e.preventDefault();
    }
  });

  ca.addEventListener('contextmenu', (e) => {
    if (e.target === ca || e.target.tagName === 'svg' || e.target.closest('.svg-layer')) {
      e.preventDefault();
      showContextMenu(e.clientX, e.clientY, null);
    }
  });

  ca.addEventListener('dragover', (e) => {
    if (e.dataTransfer && e.dataTransfer.types.includes('text/agenarc-node')) {
      e.preventDefault();
      ca.classList.add('drag-over');
    }
  });
  ca.addEventListener('dragleave', () => ca.classList.remove('drag-over'));
  ca.addEventListener('drop', (e) => {
    ca.classList.remove('drag-over');
    const ntype = e.dataTransfer ? e.dataTransfer.getData('text/agenarc-node') : '';
    if (!ntype) return;
    e.preventDefault();
    const cp = cPos(e);
    addNode(ntype, cp.x, cp.y);
  });

  document.addEventListener('mousemove', (e) => {
    if (S.isPan) {
      S.panX = e.clientX - S.pS.x;
      S.panY = e.clientY - S.pS.y;
      xf();
      return;
    }
    const eg = getEG();
    if (!ca || !eg) return;
    const rect = ca.getBoundingClientRect();
    if (e.clientX < rect.left || e.clientX > rect.right || e.clientY < rect.top || e.clientY > rect.bottom) return;
    const cp = cPos(e);
    const newHover = hitEdge(cp.x, cp.y, 10);
    if (newHover !== S.hoverEdge) {
      if (S.hoverEdge >= 0) eg.querySelectorAll(`[data-idx="${S.hoverEdge}"]`).forEach((p) => p.classList.remove('edge-hover'));
      S.hoverEdge = newHover;
      if (S.hoverEdge >= 0) eg.querySelectorAll(`[data-idx="${S.hoverEdge}"]`).forEach((p) => p.classList.add('edge-hover'));
    }
    const isDragging = S.edgeSrc !== null;
    document.querySelectorAll('#nc .node').forEach((el) => {
      const nid = el.querySelector('.node-header')?.getAttribute('data-nid');
      const n = $(nid);
      if (!n) return;
      el.querySelectorAll('.exec-port').forEach((p) => {
        const isIn = p.classList.contains('exec-in-place');
        const portX = isIn ? n.x : n.x + 250;
        const near = Math.abs(cp.x - portX) < 22 && cp.y > n.y - 6 && cp.y < n.y + 44;
        p.classList.toggle('force-show', isDragging || near);
      });
    });
  });

  document.addEventListener('mouseup', () => {
    if (S.isPan) {
      S.isPan = false;
      ca.style.cursor = '';
    }
  });
  document.addEventListener('click', (e) => {
    if (!e.target.closest('#ctxMenu')) hideContextMenu();
  });

  ca.addEventListener('wheel', (e) => {
    if (e.ctrlKey || e.metaKey) {
      e.preventDefault();
      const d = e.deltaY > 0 ? -0.08 : 0.08;
      const nz = Math.max(0.25, Math.min(2.5, Number((S.zoom + d).toFixed(2))));
      const r = ca.getBoundingClientRect();
      const mx = e.clientX - r.left;
      const my = e.clientY - r.top;
      const sc = nz / S.zoom;
      S.panX = mx - sc * (mx - S.panX);
      S.panY = my - sc * (my - S.panY);
      S.zoom = nz;
      xf();
    }
  }, { passive: false });

  // Interactive Minimap pan
  const mm = document.getElementById('minimapCanvas');
  if (mm) {
    let mmDrag = false;
    const panFromMinimap = (ev) => {
      const mr = mm.getBoundingClientRect();
      const cr = ca.getBoundingClientRect();
      const { minX, minY, scale, padX, padY } = getMinimapTransform(mm);
      const gx = ((ev.clientX - mr.left) * (mm.width / mr.width) - padX) / scale + minX;
      const gy = ((ev.clientY - mr.top) * (mm.height / mr.height) - padY) / scale + minY;
      S.panX = cr.width / 2 - gx * S.zoom;
      S.panY = cr.height / 2 - gy * S.zoom;
      xf();
    };
    mm.addEventListener('mousedown', (ev) => { mmDrag = true; panFromMinimap(ev); ev.stopPropagation(); });
    document.addEventListener('mousemove', (ev) => { if (mmDrag) panFromMinimap(ev); });
    document.addEventListener('mouseup', () => { mmDrag = false; });
  }

  // Global keyboard shortcuts
  document.addEventListener('keydown', (e) => {
    const activeModal = document.querySelector('.editor-modal-overlay[style*="display: flex"], .editor-modal-overlay[style*="display:flex"]');
    if (activeModal) return;
    const inEditable = !!e.target.closest('input, textarea, select, [contenteditable="true"]');

    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'z') {
      if (inEditable) return;
      e.preventDefault();
      if (e.shiftKey) redo();
      else undo();
      return;
    }
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'd') {
      if (inEditable) return;
      e.preventDefault();
      duplicateSelectedNode();
      return;
    }
    if (inEditable) return;

    if (e.key === 'Delete' || e.key === 'Backspace') {
      e.preventDefault();
      if (S.selEdge >= 0) {
        pushHist();
        S.edges.splice(S.selEdge, 1);
        S.selEdge = -1;
        render();
        saveGraph();
        toast('Edge deleted', 'warn');
      } else if (S.selId) {
        delNode();
      }
    } else if (e.key === 'Escape') {
      S.selId = null;
      S.selEdge = -1;
      S.edgeSrc = null;
      hideContextMenu();
      render();
    } else if ((e.key === 'f' || e.key === 'F') && S.selId) {
      e.preventDefault();
      centerOnNode(S.selId);
    } else if (e.key === '0' && !e.ctrlKey && !e.metaKey) {
      e.preventDefault();
      fitView();
    } else if (e.key === 'r' && !e.ctrlKey && !e.metaKey) {
      e.preventDefault();
      if (typeof runGraph === 'function') runGraph();
    } else if (e.key === '?') {
      if (typeof openShortcutsModal === 'function') openShortcutsModal();
    }
  });
}
