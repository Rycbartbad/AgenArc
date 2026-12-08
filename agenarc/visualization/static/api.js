/* Shared API & auth-token helper for AgenArc Studio */
function getAuthToken() {
  const m = document.querySelector('meta[name="agenarc-token"]');
  return m ? (m.getAttribute('content') || '') : '';
}

function buildAuthHeaders(method) {
  const headers = { 'Content-Type': 'application/json' };
  const token = getAuthToken();
  if (token && method !== 'GET') {
    headers['X-AgenArc-Token'] = token;
  }
  return headers;
}

async function api(method, path, body) {
  const base = (typeof API_BASE !== 'undefined') ? API_BASE : '';
  const opt = { method, headers: buildAuthHeaders(method) };
  if (body !== undefined) opt.body = JSON.stringify(body);
  const r = await fetch(base + path, opt);
  if (!r.ok) {
    let msg = r.statusText;
    try {
      const e = await r.json();
      if (e.error) msg = e.error;
    } catch (e) {}
    throw new Error(msg);
  }
  return await r.json();
}

async function apiBlob(method, path, body) {
  const base = (typeof API_BASE !== 'undefined') ? API_BASE : '';
  const opt = { method, headers: buildAuthHeaders(method) };
  if (body !== undefined) opt.body = JSON.stringify(body);
  const r = await fetch(base + path, opt);
  if (!r.ok) throw new Error(r.statusText);
  return await r.blob();
}
