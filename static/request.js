import { $, $$, esc, store, connect, toast, getJSON, postJSON, debounce, looksLikeYouTubeLink, KIND_LABEL } from './common.js';

// A code in the link (from the QR on the TV) is remembered; then tidy it out of the address bar.
{
  const qs = new URLSearchParams(location.search);
  if (qs.get('code')) { store.set('kn_code', qs.get('code')); history.replaceState(null, '', location.pathname); }
}
function askForCode() {
  $('#codeCard').hidden = false; $('#nameCard').hidden = true; $('#main').hidden = true;
  setTimeout(() => $('#codeInput').focus(), 50);
}
window.addEventListener('kn-need-code', askForCode);
$('#codeForm').addEventListener('submit', e => {
  e.preventDefault();
  const v = $('#codeInput').value.trim();
  if (!/^\d{4}$/.test(v)) { toast('The code has 4 digits.', 'error'); return; }
  store.set('kn_code', v);
  location.reload();
});

let token = store.get('kn_token');
if (!token) { token = Math.random().toString(36).slice(2) + Date.now().toString(36); store.set('kn_token', token); }
let name = store.get('kn_name', '');
let S = null;

const conn = connect('guest', msg => {
  if (msg.type === 'need_code') { askForCode(); return; }
  if (msg.type === 'state') { S = msg; render(); }
  if (msg.type === '_close') $('#gNow').hidden = true;
}, () => ({ token, code: store.get('kn_code') || '' }));

function showName(edit) {
  $('#nameCard').hidden = !edit;
  $('#main').hidden = edit;
  $('#changeName').hidden = edit || !name;
  $('#changeName').textContent = `${name} ✎`;
  if (edit) { $('#nameInput').value = name; setTimeout(() => $('#nameInput').focus(), 50); }
}
$('#nameForm').addEventListener('submit', e => {
  e.preventDefault();
  const v = $('#nameInput').value.trim();
  if (!v) return;
  name = v; store.set('kn_name', name);
  showName(false);
  search();
});
$('#changeName').addEventListener('click', () => showName(true));
showName(!name);

$$('.g-tabs button').forEach(b => b.addEventListener('click', () => {
  $$('.g-tabs button').forEach(x => x.classList.toggle('active', x === b));
  $$('.g-pane').forEach(p => p.classList.toggle('active', p.id === `pane-${b.dataset.tab}`));
  if (b.dataset.tab === 'history') loadHistory();
}));

// ---------------- history: every song you've sung here, across nights
let historyItems = [];
const fmtDay = t => new Date(t * 1000).toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: new Date(t * 1000).getFullYear() === new Date().getFullYear() ? undefined : 'numeric' });
async function loadHistory() {
  const box = $('#history');
  if (!name) { box.innerHTML = '<li class="dim">Enter your name first.</li>'; return; }
  box.innerHTML = '<li class="dim">Loading…</li>';
  try {
    historyItems = (await getJSON(`/api/history?name=${encodeURIComponent(name)}`)).songs;
    box.innerHTML = historyItems.length ? historyItems.map((h, i) => `<li data-i="${i}" style="${h.again ? 'opacity:.6' : ''}">
        <span class="grow" style="min-width:0">
          <b>${esc(h.title)}</b><br>
          <span class="muted small">${esc(h.artist || '')}${h.version ? ` <span class="ver">${esc(h.version)}</span>` : ''}</span><br>
          <span class="dim small">${fmtDay(h.at)}${h.key ? ` · key ${h.key > 0 ? '+' : ''}${h.key}` : ''}</span>
        </span>
        ${h.available ? '<button class="primary g-add" data-act="again">+ Again</button>' : '<span class="dim small">not available</span>'}
      </li>`).join('')
      : `<li class="dim">No songs yet under “${esc(name)}”. After you sing, they'll show up here, even on future nights (use the same name).</li>`;
  } catch (e) { box.innerHTML = `<li class="dim">${esc(e.message)}</li>`; }
}
$('#history').addEventListener('click', e => {
  const li = e.target.closest('li[data-i]'); const b = e.target.closest('[data-act=again]');
  if (!li || !b) return;
  const h = historyItems[+li.dataset.i];
  const song = h.source === 'youtube' ? { source: 'youtube', yt_id: h.yt_id, title: h.title, channel: h.artist } : { source: 'library', song_id: h.song_id };
  request(song, h.title, b);
});

function render() {
  const n = S.now;
  $('#gNow').hidden = !n;
  if (n) $('#gNow').innerHTML = `<div class="lbl">Singing now</div><div><b>${esc(n.singer)}</b> · ${esc(n.title)} <span class="muted">· ${esc(n.artist)}</span></div>`;
  $('#ytTab').hidden = !S.youtube;
  $('#ytHelp').textContent = S.youtube_search ? '' : 'Paste a link to a YouTube karaoke video.';
  $('#ytq').placeholder = S.youtube_search ? 'Search YouTube karaoke, or paste a link' : 'Paste a YouTube link';
  const mine = S.mine || [], pending = S.pending || [], declined = S.declined || [];
  const bad = declined.filter(d => d.reason === 'unplayable').map(d => d.title).join('|');
  if (bad && bad !== store.get('kn_seen_bad', '')) {
    store.set('kn_seen_bad', bad);
    toast(`“${declined.filter(d => d.reason === 'unplayable').pop().title}” can't play here. Please pick another version.`, 'error', 9000);
    $$('.g-tabs button').forEach(x => x.classList.toggle('active', x.dataset.tab === 'mine'));
    $$('.g-pane').forEach(p => p.classList.toggle('active', p.id === 'pane-mine'));
  }
  const forWho = who => who.toLowerCase() !== name.toLowerCase() ? ` · for ${esc(who)}` : '';
  $('#mineCount').textContent = (mine.length + pending.length) ? `(${mine.length + pending.length})` : '';
  const rows = [
    ...mine.map(m => `<li data-sid="${m.singer_id}" data-uid="${m.uid}">
      <span class="pos">#${m.position}</span>
      <span class="grow"><b>${esc(m.title)}</b><br><span class="muted small">${m.yt === 'checking' ? '⏳ Checking this video plays here…' : m.yt === 'ok' ? '✓ Ready' : esc(m.artist)}${forWho(m.singer)}</span></span>
      <button class="ghost icon" data-act="remove" title="Remove">✕</button></li>`),
    ...pending.map(p => `<li data-rid="${p.id}">
      <span class="pos">⏳</span>
      <span class="grow"><b>${esc(p.title)}</b><br><span class="muted small">Waiting for the host to accept${forWho(p.singer)}</span></span>
      <button class="ghost icon" data-act="cancel" title="Cancel request">✕</button></li>`),
    ...declined.map(d => d.reason === 'unplayable'
      ? `<li><span class="pos" style="color:var(--bad)">!</span>
      <span class="grow"><s>${esc(d.title)}</s><br><span class="small" style="color:#ffb3bc">YouTube won't let this video play here, so it was removed. Please pick another version (try the 🎵 Songs tab or a different video).</span></span></li>`
      : `<li class="dim"><span class="pos" style="color:var(--dim)">✕</span>
      <span class="grow"><s>${esc(d.title)}</s><br><span class="small">The host didn't add this one. Try another song!</span></span></li>`),
  ];
  $('#mine').innerHTML = rows.length ? rows.join('') : '<li class="dim">You haven\'t picked a song yet.</li>';
  const up = S.upcoming || [];
  $('#upcoming').innerHTML = up.length ? up.map((u, i) => `<li><span class="n">${i + 1}</span><span class="who ellipsis">${esc(u.singer)}</span><span class="grow ellipsis dim">${esc(u.title)}</span></li>`).join('')
    : '<li class="dim">Nobody is waiting. Grab the mic!</li>';
}

$('#mine').addEventListener('click', async e => {
  const li = e.target.closest('li'); if (!li || !e.target.closest('[data-act]')) return;
  const body = li.dataset.rid ? { token, request_id: li.dataset.rid } : { token, singer_id: li.dataset.sid, uid: li.dataset.uid };
  try { await postJSON('/api/request/remove', body); toast(li.dataset.rid ? 'Request cancelled.' : 'Removed.'); }
  catch (err) { toast(err.message, 'error'); }
});

// ---------------- library search
let results = [];
async function search() {
  const q = $('#q').value;
  try {
    const d = await getJSON(`/api/search?q=${encodeURIComponent(q)}&limit=80`);
    results = d.results;
    $('#results').innerHTML = results.length ? results.map((s, i) => `<div class="result" data-i="${i}">
        <div class="grow"><div class="r-title">${esc(s.title)}</div>
          <div class="r-sub"><span class="ellipsis">${esc(s.artist || '')}</span>${s.version ? `<span class="ver">${esc(s.version)}</span>` : ''}${s.kind === 'audio' && !s.lyrics_kind ? '<span class="badge warn">no lyrics</span>' : ''}</div></div>
        <button class="primary g-add">+ Add</button></div>`).join('')
      : `<div class="empty-state">${q ? 'No songs match that.' + (S?.youtube ? '<br>Try the ▶ YouTube tab.' : '') : 'No songs in the library yet.'}</div>`;
  } catch (e) { toast(e.message, 'error'); }
}
$('#q').addEventListener('input', debounce(search, 220));
$('#results').addEventListener('click', e => {
  const r = e.target.closest('.result'); if (!r || !e.target.closest('.g-add')) return;
  const s = results[+r.dataset.i];
  request({ source: 'library', song_id: s.id }, s.title, e.target.closest('.g-add'));
});

// ---------------- youtube
let ytResults = [];
$('#ytForm').addEventListener('submit', async e => {
  e.preventDefault();
  const q = $('#ytq').value.trim(); if (!q) return;
  $('#ytResults').innerHTML = '<div class="empty-state">Searching…</div>';
  try {
    if (looksLikeYouTubeLink(q)) ytResults = [await getJSON(`/api/youtube/info?url=${encodeURIComponent(q)}`)];
    else if (S?.youtube_search) ytResults = (await getJSON(`/api/youtube/search?q=${encodeURIComponent(q)}`)).results;
    else { $('#ytResults').innerHTML = '<div class="empty-state">Paste a YouTube link (Share → Copy link in the YouTube app).</div>'; return; }
    $('#ytResults').innerHTML = ytResults.length ? ytResults.map((v, i) => `<div class="result" data-i="${i}">
        ${v.thumb ? `<img class="thumb" src="${esc(v.thumb)}" alt="" loading="lazy" style="width:88px;height:50px">` : ''}
        <div class="grow"><div class="r-title" style="display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;font-size:14px">${esc(v.title)}</div>
          <div class="r-sub ellipsis">${esc(v.channel)}</div></div>
        <button class="primary g-add">+ Add</button></div>`).join('') : '<div class="empty-state">No videos found.</div>';
  } catch (err) { $('#ytResults').innerHTML = `<div class="empty-state">${esc(err.message)}</div>`; }
});
$('#ytResults').addEventListener('click', e => {
  const r = e.target.closest('.result'); if (!r || !e.target.closest('.g-add')) return;
  const v = ytResults[+r.dataset.i];
  request({ source: 'youtube', yt_id: v.yt_id, title: v.title, channel: v.channel }, v.title, e.target.closest('.g-add'));
});

async function request(song, title, btn) {
  if (!name) { showName(true); return; }
  if (btn) btn.disabled = true;
  try {
    const r = await postJSON('/api/request', { name, token, song });
    if (r.pending) {
      toast(`Sent “${title}” to the host. It's added once they accept it.`);
      if (btn) btn.textContent = '⏳ Sent';
    } else {
      toast(`Added “${title}”! Check ⭐ My list for your place in line.`);
      if (btn) btn.textContent = '✓ Added';
    }
  } catch (err) {
    toast(err.message, 'error');
    if (btn) btn.disabled = false;
  }
}

if (name) search();
