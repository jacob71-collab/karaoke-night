// Shared helpers for the host, TV display and guest pages.

export const $ = (sel, root = document) => root.querySelector(sel);
export const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

export function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

export function fmtTime(sec) {
  if (!isFinite(sec) || sec < 0) sec = 0;
  const m = Math.floor(sec / 60), s = Math.floor(sec % 60);
  return `${m}:${String(s).padStart(2, '0')}`;
}

// Browser storage can be unavailable (private mode, some webviews): fail quietly.
const memStore = {};
export const store = {
  get(k, d = null) { try { const v = localStorage.getItem(k); return v === null ? d : JSON.parse(v); } catch { return k in memStore ? memStore[k] : d; } },
  set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch { memStore[k] = v; } },
};

// WebSocket with automatic reconnect. `hello()` returns extra fields for the hello message.
export function connect(role, onMessage, hello = () => ({})) {
  let ws = null, backoff = 500;
  const api = {
    connected: false,
    send(obj) {
      if (ws && ws.readyState === 1) { ws.send(JSON.stringify(obj)); return true; }
      return false;
    },
    action(action, data = {}) { return api.send({ type: 'action', action, ...data }); },
  };
  function open() {
    const proto = location.protocol === 'https:' ? 'wss' : 'ws';
    ws = new WebSocket(`${proto}://${location.host}/ws`);
    ws.onopen = () => {
      backoff = 500; api.connected = true;
      ws.send(JSON.stringify({ type: 'hello', role, ...hello() }));
      onMessage({ type: '_open' });
    };
    ws.onmessage = e => {
      let msg; try { msg = JSON.parse(e.data); } catch { return; }
      if (msg.type === 'state' && msg.version) {
        // The app was updated and restarted: load the new page files.
        if (window.__knVersion && window.__knVersion !== msg.version) { location.reload(); return; }
        window.__knVersion = msg.version;
      }
      try { onMessage(msg); } catch (err) { console.error(err); }
    };
    ws.onclose = () => {
      api.connected = false; onMessage({ type: '_close' });
      setTimeout(open, backoff); backoff = Math.min(backoff * 2, 4000);
    };
    ws.onerror = () => { try { ws.close(); } catch {} };
  }
  open();
  return api;
}

export function toast(message, level = 'info', ms = 3800) {
  let box = $('#toasts');
  if (!box) { box = document.createElement('div'); box.id = 'toasts'; document.body.appendChild(box); }
  const el = document.createElement('div');
  el.className = `toast ${level}`;
  el.textContent = message;
  box.appendChild(el);
  requestAnimationFrame(() => el.classList.add('show'));
  setTimeout(() => { el.classList.remove('show'); setTimeout(() => el.remove(), 300); }, level === 'error' ? ms + 2500 : ms);
}

export async function getJSON(url, opts = {}) {
  const code = store.get('kn_code');
  if (code) opts = { ...opts, headers: { ...(opts.headers || {}), 'X-Join-Code': code } };
  const r = await fetch(url, opts);
  let data = {};
  try { data = await r.json(); } catch {}
  if (r.status === 401 && data.need_code) window.dispatchEvent(new Event('kn-need-code'));
  if (!r.ok) throw new Error(data.error || `Request failed (${r.status})`);
  return data;
}

export function postJSON(url, body) {
  return getJSON(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
}

export function debounce(fn, ms) {
  let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); };
}

export const YT_RE = /(?:v=|youtu\.be\/|\/embed\/|\/shorts\/|\/live\/)([A-Za-z0-9_-]{11})/;
export function looksLikeYouTubeLink(text) { return YT_RE.test(text || ''); }

export const KIND_LABEL = { video: 'Video', cdg: 'MP3+G', audio: 'Track', youtube: 'YouTube' };
