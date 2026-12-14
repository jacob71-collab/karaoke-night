// Synced lyrics (.lrc) parsing and the on-screen "bouncing highlight" view.

const TS = /\[(\d{1,3}):(\d{1,2}(?:[.:]\d{1,3})?)\]/g;
const WORD_TS = /<(\d{1,3}):(\d{1,2}(?:[.:]\d{1,3})?)>/g;
const toSec = (m, s) => (+m) * 60 + parseFloat(String(s).replace(':', '.'));

export function parseLRC(text) {
  let offset = 0;
  const lines = [];
  for (const raw of String(text).split(/\r?\n/)) {
    const off = raw.match(/^\[offset:\s*([+-]?\d+)\s*\]/i);
    if (off) { offset = +off[1] / 1000; continue; }
    const stamps = [...raw.matchAll(TS)];
    if (!stamps.length) continue;
    let body = raw.replace(TS, '').trim();
    // Enhanced LRC: per-word times like <00:12.34>word
    let words = null;
    if (WORD_TS.test(body)) {
      words = [];
      const parts = body.split(/(<\d{1,3}:\d{1,2}(?:[.:]\d{1,3})?>)/);
      let t = null;
      for (const part of parts) {
        const m = part.match(/^<(\d{1,3}):(\d{1,2}(?:[.:]\d{1,3})?)>$/);
        if (m) t = toSec(m[1], m[2]);
        else if (part) words.push({ t, text: part });
      }
      body = words.map(w => w.text).join('').trim();
      words = words.filter(w => w.t !== null);
      if (!words.length) words = null;
    }
    WORD_TS.lastIndex = 0;
    for (const s of stamps) lines.push({ t: toSec(s[1], s[2]), text: body, words });
  }
  lines.sort((a, b) => a.t - b.t);
  // LRC [offset] is in ms; positive = lyrics shown earlier
  for (const l of lines) { l.t -= offset; if (l.words) l.words = l.words.map(w => ({ ...w, t: w.t - offset })); }
  return lines;
}

export class LyricsView {
  constructor(root) {
    this.root = root;
    this.lines = [];
    this.kind = null;
    this.idx = -2;
    root.innerHTML = `<div class="lv-lines">
        <div class="lv-line prev"></div><div class="lv-line cur"></div><div class="lv-line next"></div><div class="lv-line next2"></div>
      </div><div class="lv-dots"><span></span><span></span><span></span></div><div class="lv-plain"></div>`;
    this.slots = Array.from(root.querySelectorAll('.lv-line'));
    this.dots = root.querySelector('.lv-dots');
    this.plain = root.querySelector('.lv-plain');
  }

  setSynced(text) { this.kind = 'synced'; this.lines = parseLRC(text); this.idx = -2; this.plain.hidden = true; this.root.classList.remove('plain'); }
  setPlain(text) {
    this.kind = 'plain'; this.lines = [];
    this.plain.hidden = false; this.root.classList.add('plain');
    this.plain.innerHTML = String(text).split(/\r?\n/).map(l => `<p>${escapeHtml(l) || '&nbsp;'}</p>`).join('');
  }
  clear() { this.kind = null; this.lines = []; this.idx = -2; this.slots.forEach(s => { s.textContent = ''; }); this.plain.innerHTML = ''; this.dots.classList.remove('show'); }

  update(t, duration) {
    if (this.kind === 'plain') {
      const el = this.plain;
      const max = el.scrollHeight - el.clientHeight;
      if (duration > 0 && max > 0) el.scrollTop = Math.max(0, Math.min(1, (t - 8) / (duration - 20))) * max;
      return;
    }
    if (this.kind !== 'synced' || !this.lines.length) return;
    const L = this.lines;
    let i = -1;
    // binary search for the last line that has started
    let lo = 0, hi = L.length - 1;
    while (lo <= hi) { const mid = (lo + hi) >> 1; if (L[mid].t <= t) { i = mid; lo = mid + 1; } else hi = mid - 1; }

    if (i !== this.idx) {
      this.idx = i;
      const text = k => (k >= 0 && k < L.length) ? (L[k].text || '♪') : '';
      this.slots[0].textContent = text(i - 1);
      this.slots[1].textContent = i >= 0 ? text(i) : '';
      this.slots[2].textContent = text(i + 1);
      this.slots[3].textContent = text(i + 2);
      this.slots[1].classList.remove('pop'); void this.slots[1].offsetWidth; this.slots[1].classList.add('pop');
    }
    // count-in dots before the first line (and after long breaks)
    const next = L[i + 1];
    const gapStart = i >= 0 ? this.lineEnd(i) : -Infinity;
    const showDots = next && next.t - t <= 3 && next.t - t > 0 && (i < 0 || next.t - gapStart > 6);
    this.dots.classList.toggle('show', !!showDots);
    if (showDots) {
      const left = next.t - t;
      this.dots.querySelectorAll('span').forEach((d, k) => d.classList.toggle('on', left <= 3 - k));
    }
    this.slots[1].style.setProperty('--p', i >= 0 ? `${(this.progress(i, t) * 100).toFixed(1)}%` : '0%');
  }

  lineEnd(i) {
    const L = this.lines, line = L[i], next = L[i + 1];
    const len = Math.max(1, (line.text || '').length);
    const est = line.t + Math.max(1.2, Math.min(8, len * 0.085));
    return next ? Math.min(next.t - 0.1, est) : est;
  }

  progress(i, t) {
    const line = this.lines[i];
    if (line.words && line.words.length) {
      const total = line.words.reduce((a, w) => a + w.text.length, 0) || 1;
      let chars = 0;
      for (let k = 0; k < line.words.length; k++) {
        const w = line.words[k];
        const wEnd = line.words[k + 1]?.t ?? this.lineEnd(i);
        if (t < w.t) break;
        if (t < wEnd) { chars += w.text.length * Math.min(1, (t - w.t) / Math.max(0.05, wEnd - w.t)); return chars / total; }
        chars += w.text.length;
      }
      return chars / total;
    }
    const end = this.lineEnd(i);
    return Math.max(0, Math.min(1, (t - line.t) / Math.max(0.2, end - line.t)));
  }
}

function escapeHtml(s) { return s.replace(/[&<>]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;' }[c])); }
