import { $, $$, esc, fmtTime, store, connect, toast, getJSON, postJSON, debounce, looksLikeYouTubeLink, KIND_LABEL } from './common.js';

let S = null;               // latest state from the server
let player = {};            // latest TV player status
let nowSig = '';            // what the Now Playing card was last built for
const openSingers = new Set();
let pickTarget = null;      // song waiting for a singer in the picker
let volume = store.get('kn_volume', 1);
let paths = {};
let stateReceived = Date.now();
let keyLocal = { perf: null, value: 0 };

const conn = connect('host', onMessage);

function onMessage(msg) {
  if (msg.type === '_open') { setPill('#pillServer', true, 'Connected'); return; }
  if (msg.type === '_close') { setPill('#pillServer', false, 'Reconnecting…'); return; }
  if (msg.type === 'toast') {
    toast(msg.message, msg.level);
    if (msg.level === 'error' && $('#updDlg').open) { $('#updGo').disabled = false; $('#updGo').textContent = 'Try again'; }
    return;
  }
  if (msg.type === 'player') { player = msg; updateNowDynamic(); return; }
  if (msg.type === 'screens') { renderScreens({ available: true, ...msg }); return; }
  if (msg.type === 'state') {
    const firstJobsDone = S ? doneIds(S.jobs) : null;
    S = msg;
    stateReceived = Date.now();
    if (S.player && S.player.perf_id) player = S.player;
    if (!S.now) player = {};
    render();
    if (firstJobsDone) {
      for (const j of S.jobs) if (j.status === 'done' && !firstJobsDone.has(j.id)) toast(`“${j.title}” is ready to sing.`);
      for (const j of S.jobs) if (j.status === 'error' && !firstJobsDone.has(j.id)) toast(`Couldn't create “${j.title}”: ${j.error}`, 'error');
    }
  }
}
const doneIds = jobs => new Set((jobs || []).filter(j => j.status === 'done' || j.status === 'error').map(j => j.id));

function setPill(sel, ok, text) {
  const el = $(sel);
  el.classList.toggle('ok', ok === true);
  el.classList.toggle('bad', ok === false);
  el.lastElementChild.textContent = text;
}

// ---------------------------------------------------------------- render
function render() {
  setPill('#pillTv', S.displays > 0, S.displays > 0 ? 'TV connected' : 'TV not open');
  setPill('#pillGuests', S.guests > 0 ? true : null, `${S.guests} phone${S.guests === 1 ? '' : 's'}`);
  setPill('#pillLib', S.library_count > 0 ? true : null, `${S.library_count} songs`);
  const rm = S.remote || {};
  $('#pillRemote').hidden = !rm.enabled;
  if (rm.enabled) setPill('#pillRemote', rm.state === 'online' ? true : rm.state === 'error' ? false : null,
    rm.state === 'online' ? '🌍 Public link on' : rm.state === 'error' ? '🌍 Public link problem' : '🌍 Opening public link…');
  if ($('#setDlg').open) renderRemote();
  renderUpdate();
  renderRequests();
  renderSingers();
  renderNow();
  renderUpnext();
  renderBreak();
  if ($('#setDlg').open) renderInAppStatus();
  renderJobs();
  $('#ffmpegWarn').hidden = S.ffmpeg;
  $('#ytHelp').innerHTML = S.youtube_search
    ? 'Plays through YouTube\'s own player, so it needs internet. Key change isn\'t available for YouTube.'
    : 'Paste a YouTube link to queue it. To <b>search</b> YouTube here, add a free API key in ⚙ Settings.';
}

// YouTube test-play status: ✓ plays here, ⏳ still being tested
function ytBadge(st) {
  if (st === 'ok') return ' <span class="badge" style="color:var(--good);border-color:#1f5541" title="Test-played: works here">✓</span>';
  if (st === 'checking') return ' <span class="badge" title="Being test-played to make sure YouTube allows it here">⏳ testing</span>';
  return '';
}

function renderUpdate() {
  const u = S.update || {};
  const b = $('#btnUpdate');
  if (u.installed) { b.hidden = false; b.textContent = `↻ Restart to finish updating to ${u.installed}`; b.dataset.mode = 'restart'; }
  else if (u.latest) { b.hidden = false; b.textContent = `⬆ Update to ${u.latest.version}`; b.dataset.mode = 'update'; }
  else b.hidden = true;
}
$('#btnUpdate').addEventListener('click', () => {
  const u = S.update || {};
  if ($('#btnUpdate').dataset.mode === 'restart') { conn.action('restart_app'); return; }
  $('#updTitle').textContent = `Update to ${u.latest.version}`;
  $('#updVersions').textContent = `You have ${u.current}. The new version is ${u.latest.version}.`;
  $('#updNotes').textContent = (u.latest.notes || 'Bug fixes and improvements.').replace(/^##\s*\[?v?([\d.]+)\]?.*$/gm, 'Version $1:').replace(/\n(Version)/g, '\n\n$1');
  $('#updNotes').hidden = false;
  $('#updGo').disabled = false; $('#updGo').textContent = 'Update now';
  $('#updDlg').showModal();
});
$('#updGo').addEventListener('click', () => {
  $('#updGo').disabled = true; $('#updGo').textContent = 'Downloading…';
  conn.action('install_update');
  // When the install finishes the button turns into "Restart"; restart straight away from here.
  const wait = setInterval(() => {
    if (S.update?.installed) { clearInterval(wait); $('#updGo').textContent = 'Restarting…'; conn.action('restart_app'); }
  }, 500);
  setTimeout(() => { clearInterval(wait); if (!S.update?.installed) { $('#updGo').disabled = false; $('#updGo').textContent = 'Try again'; } }, 120000);
});

function renderRequests() {
  $('#approveToggle').checked = !!S.approve_requests;
  const reqs = S.requests || [];
  document.title = reqs.length ? `(${reqs.length}) Karaoke Night - Host` : 'Karaoke Night - Host';
  if (!reqs.length) {
    $('#requestsBox').innerHTML = S.approve_requests ? '<div class="dim small" style="margin:-4px 0 12px">No requests waiting.</div>' : '';
    return;
  }
  $('#requestsBox').innerHTML = `<div class="requests">
    <div class="requests-head"><b>Song requests (${reqs.length})</b>
      ${reqs.length > 1 ? '<button class="small" data-act="all">✓ Accept all</button>' : ''}</div>
    ${reqs.map(r => `<div class="req" data-id="${r.id}">
      <div class="grow" style="min-width:0">
        <div class="who ellipsis">${esc(r.name)}</div>
        <div class="song ellipsis" title="${esc(r.title)} · ${esc(r.artist)}">${esc(r.title)} · ${esc(r.artist)}
          ${r.kind === 'youtube' ? '<span class="badge youtube">YT</span>' + ytBadge(r.yt) : ''}</div>
      </div>
      <button class="icon ok" data-act="accept" title="Accept: add to the queue">✓</button>
      <button class="icon no" data-act="decline" title="Decline">✕</button>
    </div>`).join('')}
  </div>`;
}
$('#approveToggle').addEventListener('change', e => {
  conn.action('set_approve', { value: e.target.checked });
  toast(e.target.checked ? 'Guest requests now wait for your OK.' : 'Guest requests are added straight to the queue again.');
});
$('#requestsBox').addEventListener('click', e => {
  const b = e.target.closest('[data-act]'); if (!b) return;
  const id = b.closest('.req')?.dataset.id;
  if (b.dataset.act === 'all') conn.action('accept_all');
  else if (b.dataset.act === 'accept') conn.action('accept_request', { id });
  else if (b.dataset.act === 'decline') conn.action('decline_request', { id });
});

function rotationOrder() {
  const list = S.singers;
  const i = list.findIndex(s => s.id === S.next_id);
  return i < 0 ? list.slice() : list.slice(i).concat(list.slice(0, i));
}

function renderSingers() {
  const order = rotationOrder();
  const upNextId = S.upcoming[0]?.singer_id;
  $('#singerCount').textContent = order.length ? `${order.length} singer${order.length === 1 ? '' : 's'}` : '';
  if (!order.length) {
    $('#singers').innerHTML = `<div class="empty-state"><div class="big">🎙️</div>No singers yet.<br>Add one above, or let guests sign up with the 📱 QR code.</div>`;
    return;
  }
  $('#singers').innerHTML = order.map((s, i) => {
    const q = s.queue;
    return `<div class="singer ${s.id === upNextId ? 'is-next' : ''} ${q.length ? '' : 'empty'} ${openSingers.has(s.id) ? 'open' : ''}" data-id="${s.id}">
      <div class="singer-head" data-act="toggle">
        <span class="singer-num">${i + 1}</span>
        <div class="grow" style="min-width:0">
          <div class="singer-name ellipsis">${esc(s.name)}</div>
          <div class="small ${s.id === upNextId ? '' : 'dim'}" style="${s.id === upNextId ? 'color:var(--accent);font-weight:600' : ''}">${s.id === upNextId ? 'Up next · ' : ''}${q.length ? `${q.length} song${q.length === 1 ? '' : 's'}` : 'no songs'}</div>
        </div>
        <span class="singer-actions">
          <button class="ghost icon" data-act="up" title="Earlier in the rotation">▲</button>
          <button class="ghost icon" data-act="down" title="Later in the rotation">▼</button>
          <button class="ghost icon" data-act="rename" title="Rename">✎</button>
          <button class="ghost icon danger" data-act="remove" title="Remove singer">✕</button>
        </span>
      </div>
      <div class="singer-queue">
        ${q.length ? q.map(it => `<div class="qitem" data-uid="${it.uid}">
            <span class="grow" style="min-width:0" title="${esc(it.title)} – ${esc(it.artist)}${it.version ? ' (' + esc(it.version) + ')' : ''}">
              <span class="ellipsis" style="display:block">${esc(it.title)}</span>
              <span class="ellipsis dim small" style="display:block">${it.kind === 'youtube' ? '<span class="badge youtube">YT</span>' + ytBadge(it.yt) + ' ' : ''}${esc(it.artist)}${it.version ? ` <span class="ver">${esc(it.version)}</span>` : ''}</span></span>
            <span class="qbtns">
              <button class="ghost icon" data-act="playnow" title="Play this now">▶</button>
              <button class="ghost icon" data-act="sup" title="Move up">▲</button>
              <button class="ghost icon" data-act="sdown" title="Move down">▼</button>
              <button class="ghost icon danger" data-act="sremove" title="Remove">✕</button>
            </span>
          </div>`).join('') : '<div class="dim small" style="padding:4px 0">Nothing queued. Pick a song on the right.</div>'}
      </div>
    </div>`;
  }).join('');
}

$('#singers').addEventListener('click', e => {
  const card = e.target.closest('.singer'); if (!card) return;
  const id = card.dataset.id;
  const btn = e.target.closest('[data-act]'); if (!btn) return;
  const act = btn.dataset.act;
  const uid = e.target.closest('.qitem')?.dataset.uid;
  if (act === 'toggle') {
    if (openSingers.has(id)) openSingers.delete(id); else openSingers.add(id);
    card.classList.toggle('open');
    return;
  }
  e.stopPropagation();
  const order = rotationOrder().map(s => s.id);
  const i = order.indexOf(id);
  if (act === 'up' || act === 'down') {
    const j = act === 'up' ? i - 1 : i + 1;
    if (j < 0 || j >= order.length) return;
    [order[i], order[j]] = [order[j], order[i]];
    conn.action('reorder_singers', { order });
  } else if (act === 'rename') {
    const nameEl = card.querySelector('.singer-name');
    const old = S.singers.find(s => s.id === id)?.name || '';
    nameEl.innerHTML = `<input type="text" value="${esc(old)}" maxlength="40" style="padding:4px 8px">`;
    const inp = nameEl.firstElementChild; inp.focus(); inp.select();
    inp.addEventListener('click', ev => ev.stopPropagation());
    const done = save => { if (save && inp.value.trim() && inp.value.trim() !== old) conn.action('rename_singer', { singer_id: id, name: inp.value.trim() }); else renderSingers(); };
    inp.addEventListener('keydown', ev => { if (ev.key === 'Enter') done(true); if (ev.key === 'Escape') done(false); });
    inp.addEventListener('blur', () => done(true));
  } else if (act === 'remove') {
    confirmClick(btn, () => conn.action('remove_singer', { singer_id: id }), '✕?');
  } else if (act === 'playnow') {
    conn.action('play_now', { singer_id: id, uid });
  } else if (act === 'sup' || act === 'sdown') {
    conn.action('move_song', { singer_id: id, uid, dir: act === 'sup' ? -1 : 1 });
  } else if (act === 'sremove') {
    conn.action('remove_song', { singer_id: id, uid });
  }
});

// Two-click confirmation without pop-up dialogs.
function confirmClick(btn, fn, armedText = 'Sure?') {
  if (btn.dataset.armed) { fn(); return; }
  const old = btn.textContent;
  btn.dataset.armed = '1'; btn.textContent = armedText; btn.style.color = 'var(--bad)';
  setTimeout(() => { if (btn.isConnected) { delete btn.dataset.armed; btn.textContent = old; btn.style.color = ''; } }, 3000);
}

$('#addSingerForm').addEventListener('submit', e => {
  e.preventDefault();
  const name = $('#newSinger').value.trim();
  if (!name) return;
  conn.action('add_singer', { name });
  $('#newSinger').value = '';
});

// ---------------------------------------------------------------- now playing
function renderNow() {
  const n = S.now;
  const m = n?.media || {};
  const sig = [S.spotify?.starting, S.status, n?.perf_id, S.displays > 0, m.vocals ? 1 : 0, m.kind, m.lyrics_kind, S.auto_at, S.upcoming[0]?.uid].join('|');
  if (sig !== nowSig) {
    nowSig = sig;
    buildNow();
  }
  updateNowDynamic();
}

function buildNow() {
  const n = S.now, area = $('#nowArea');
  let html = '';
  if (!S.displays) html += `<div class="notice" style="margin-bottom:12px">The TV display isn't open. Restart the app, or open <b>http://127.0.0.1:${location.port}/display</b> in a browser on the TV screen.</div>`;
  if (n) {
    const m = n.media || {};
    const isYt = m.kind === 'youtube';
    html += `<div class="now-card">
      <div class="now-label">Singing now</div>
      <div class="now-singer">${esc(n.singer)}</div>
      <div class="now-song"><b>${esc(n.title)}</b> <span class="artist">· ${esc(n.artist)}</span> <span class="badge ${n.kind}">${KIND_LABEL[n.kind] || ''}</span>${n.version ? ` <span class="ver">${esc(n.version)}</span>` : ''}</div>
      <div class="notice" id="clickWarn" hidden style="margin-top:12px">The TV is waiting for a click before it can play sound. Click once anywhere on the TV window.</div>
      <div class="progress" id="prog"><div class="fill"></div></div>
      <div class="times"><span id="tPos">0:00</span><span id="tDur">0:00</span></div>
      <div class="controls">
        <button id="cPause">❚❚ Pause</button>
        <button id="cRestart">⟲ Restart</button>
        <button id="cRequeue" title="Put the song back at the top of their list">↩ Not ready</button>
        <button id="cSkip" class="primary">⏭ End song</button>
      </div>
      <div class="tweaks">
        <div class="tweak"><div class="t-label"><span>Key</span><span class="dim">${isYt ? 'not for YouTube' : 'semitones'}</span></div>
          <div class="stepper"><button class="icon" id="kDown" ${isYt ? 'disabled' : ''}>♭ −</button><span class="val" id="kVal">0</span><button class="icon" id="kUp" ${isYt ? 'disabled' : ''}>+ ♯</button></div></div>
        <div class="tweak"><div class="t-label"><span>Volume</span><span id="volVal"></span></div>
          <input type="range" id="vol" min="0" max="1" step="0.01"></div>
        ${m.vocals ? `<div class="tweak"><div class="t-label"><span>Guide vocals</span><span id="vocVal"></span></div>
          <input type="range" id="voc" min="0" max="1" step="0.01"></div>` : ''}
        ${m.lyrics_kind === 'synced' ? `<div class="tweak"><div class="t-label"><span>Lyrics timing</span><span class="dim">saved per song</span></div>
          <div class="stepper"><button class="icon" id="oEarly">◀ Earlier</button><span class="val" id="oVal" style="font-size:15px">0.00s</span><button class="icon" id="oLate">Later ▶</button></div></div>` : ''}
      </div>
    </div>`;
  } else {
    const nx = S.upcoming[0];
    if (nx) {
      const auto = S.auto_at ? `<div class="row" style="margin-top:10px"><span class="muted grow" id="autoTxt"></span><button id="autoCancel">Cancel auto-start</button></div>` : '';
      html += S.spotify?.starting
        ? `<button class="primary start-big" disabled>🎵 Fading out the music…<small>${esc(nx.singer)} is up next</small></button>`
        : `<button class="primary start-big" id="startNext">▶ Start ${esc(nx.singer)}<small>${esc(nx.title)} · ${esc(nx.artist)}</small></button>${auto}`;
    } else {
      html += `<div class="empty-state"><div class="big">🎤</div>Nothing queued yet.<br>Add singers on the left, then pick songs on the right.</div>`;
    }
  }
  area.innerHTML = html;

  $('#startNext')?.addEventListener('click', e => {
    const b = e.currentTarget;
    b.disabled = true;
    if (S.spotify?.state === 'playing') b.innerHTML = '🎵 Fading out the music…';
    conn.action('start_next');
  });
  $('#autoCancel')?.addEventListener('click', () => conn.action('cancel_auto'));
  if (!n) return;
  $('#cPause').addEventListener('click', () => conn.action(player.paused ? 'resume' : 'pause'));
  $('#cRestart').addEventListener('click', () => conn.action('restart'));
  $('#cRequeue').addEventListener('click', () => conn.action('requeue'));
  $('#cSkip').addEventListener('click', () => conn.action('stop'));
  // Count every click, even quick ones before the app has answered.
  const stepKey = d => {
    if (keyLocal.perf !== S.now?.perf_id) keyLocal = { perf: S.now?.perf_id, value: S.now?.key || 0 };
    keyLocal.value = Math.max(-6, Math.min(6, keyLocal.value + d));
    $('#kVal').textContent = keyLocal.value > 0 ? `+${keyLocal.value}` : `${keyLocal.value}`;
    conn.action('set_key', { value: keyLocal.value });
  };
  $('#kDown').addEventListener('click', () => stepKey(-1));
  $('#kUp').addEventListener('click', () => stepKey(1));
  $('#prog').addEventListener('click', e => {
    if (!player.duration) return;
    const r = e.currentTarget.getBoundingClientRect();
    conn.action('seek', { value: Math.max(0, (e.clientX - r.left) / r.width) * player.duration });
  });
  const vol = $('#vol');
  vol.value = volume;
  vol.addEventListener('input', () => { volume = +vol.value; store.set('kn_volume', volume); conn.action('set_volume', { value: volume }); updateNowDynamic(); });
  const voc = $('#voc');
  if (voc) {
    voc.value = S.now.vocal || 0;
    voc.addEventListener('input', throttle(() => conn.action('set_vocal', { value: +voc.value }), 120));
    voc.addEventListener('input', () => { $('#vocVal').textContent = `${Math.round(voc.value * 100)}%`; });
  }
  $('#oEarly')?.addEventListener('click', () => conn.action('set_offset', { value: (S.now?.offset_ms || 0) - 250 }));
  $('#oLate')?.addEventListener('click', () => conn.action('set_offset', { value: (S.now?.offset_ms || 0) + 250 }));
}

function updateNowDynamic() {
  if (S?.auto_at && $('#autoTxt')) {
    const left = Math.max(0, Math.ceil(S.auto_at - S.server_time - (Date.now() - stateReceived) / 1000));
    $('#autoTxt').textContent = `Starting automatically in ${left}s`;
  }
  const n = S?.now; if (!n || !$('#prog')) return;
  const live = player.perf_id === n.perf_id;
  const pos = live ? player.position : 0, dur = live ? player.duration : 0;
  $('#prog .fill').style.width = dur ? `${Math.min(100, pos / dur * 100)}%` : '0';
  $('#tPos').textContent = fmtTime(pos);
  $('#tDur').textContent = fmtTime(dur);
  $('#cPause').textContent = live && player.paused ? '▶ Resume' : '❚❚ Pause';
  $('#clickWarn').hidden = !(live && player.needs_click);
  const k = n.key || 0;
  $('#kVal').textContent = k > 0 ? `+${k}` : `${k}`;
  $('#volVal').textContent = `${Math.round(volume * 100)}%`;
  if ($('#vocVal') && document.activeElement !== $('#voc')) { $('#voc').value = n.vocal || 0; $('#vocVal').textContent = `${Math.round((n.vocal || 0) * 100)}%`; }
  if ($('#oVal')) { const o = (n.offset_ms || 0) / 1000; $('#oVal').textContent = `${o > 0 ? '+' : ''}${o.toFixed(2)}s`; }
}
setInterval(() => { if (S?.auto_at) updateNowDynamic(); }, 500);

function throttle(fn, ms) {
  let last = 0, t;
  return (...a) => {
    const now = Date.now();
    clearTimeout(t);
    if (now - last >= ms) { last = now; fn(...a); } else t = setTimeout(() => { last = Date.now(); fn(...a); }, ms);
  };
}

function renderBreak() {
  const sp = S.spotify || {};
  const box = $('#breakBar');
  if (S.break_source === 'files') { renderFillerBar(box); return; }
  if (S.break_source === 'off' || !sp.connected) { box.innerHTML = ''; return; }
  const singing = !!S.now;
  const label = sp.track ? `<span class="t">${esc(sp.track)}</span> <span class="dim">· ${esc(sp.artist)}</span>` : '<span class="dim">Nothing playing</span>';
  const status = !sp.enabled ? 'Break music is off'
    : singing ? 'Paused while someone sings'
    : sp.state === 'playing' ? 'Playing between singers' : 'Paused';
  if (sp.in_app && sp.sdk?.state === 'ready' && !sp.error && sp.device === 'Karaoke Night') sp.device = 'in the TV window';
  box.innerHTML = `<div class="break-bar ${sp.error ? 'err' : ''}">
    <span class="eq">🎵</span>
    <div class="grow" style="min-width:0">
      <div class="ellipsis">${label}</div>
      <div class="small ${sp.error ? '' : 'muted'}" style="${sp.error ? 'color:#ffb3bc' : ''}">${esc(sp.error || status)}${sp.device && !sp.error ? ` · ${esc(sp.device)}` : ''}</div>
    </div>
    <label class="approve-toggle" style="margin:0" title="Pause Spotify for each singer and continue it afterwards"><input type="checkbox" id="breakOn" ${sp.enabled ? 'checked' : ''}> Auto</label>
    ${sp.state === 'playing' ? '<button class="icon" data-b="pause" title="Pause Spotify">❚❚</button>' : `<button class="icon" data-b="play" title="Play break music" ${singing ? 'disabled' : ''}>▶</button>`}
    <button class="icon" data-b="next" title="Next track">⏭</button>
  </div>`;
}
function renderFillerBar(box) {
  const f = S.filler || {}, sp = S.spotify || {};
  const singing = !!S.now;
  const status = !f.count ? 'No music files yet: put some in the filler-music folder (see ⚙ Settings)'
    : !sp.enabled ? 'Break music is off'
    : singing ? 'Paused while someone sings'
    : f.state === 'playing' ? `Playing between singers · ${f.count} tracks` : 'Paused';
  box.innerHTML = `<div class="break-bar">
    <span class="eq">🎶</span>
    <div class="grow" style="min-width:0">
      <div class="ellipsis">${f.title ? `<span class="t">${esc(f.title)}</span>` : '<span class="dim">Your music files</span>'}</div>
      <div class="small muted">${esc(status)}</div>
    </div>
    <label class="approve-toggle" style="margin:0" title="Play your music files between singers"><input type="checkbox" id="breakOn" ${sp.enabled ? 'checked' : ''}> Auto</label>
    ${f.state === 'playing' && !singing ? '<button class="icon" data-f="pause" title="Pause">❚❚</button>' : `<button class="icon" data-f="play" title="Play" ${singing || !f.count ? 'disabled' : ''}>▶</button>`}
    <button class="icon" data-f="next" title="Next track" ${singing || !f.count ? 'disabled' : ''}>⏭</button>
  </div>`;
}
$('#breakBar').addEventListener('click', e => {
  const f = e.target.closest('[data-f]');
  if (f) { conn.action('filler_cmd', { value: f.dataset.f }); return; }
  const b = e.target.closest('[data-b]'); if (!b) return;
  conn.action({ play: 'break_play', pause: 'break_pause', next: 'break_next' }[b.dataset.b]);
});
$('#breakBar').addEventListener('change', e => {
  if (e.target.id === 'breakOn') conn.action('set_break_enabled', { value: e.target.checked });
});

function renderUpnext() {
  const up = S.upcoming;
  $('#upCount').textContent = up.length ? `${up.length}` : '';
  $('#upnext').innerHTML = up.length ? up.map((u, i) => `<li data-sid="${u.singer_id}" data-uid="${u.uid}">
      <span class="n">${i + 1}</span><span class="who ellipsis">${esc(u.singer)}</span>
      <span class="grow ellipsis">${esc(u.title)} <span class="dim">· ${esc(u.artist)}</span>${u.version ? ` <span class="ver">${esc(u.version)}</span>` : ''}</span>
      ${u.source === 'youtube' ? '<span class="badge youtube">YT</span>' + ytBadge(u.yt) : ''}
      <button class="ghost icon playnow" title="Play this now">▶</button></li>`).join('')
    : '<li class="dim">Nobody is waiting.</li>';
  $('#history').innerHTML = S.history.length ? S.history.map(h => `<li><span class="who ellipsis">${esc(h.singer)}</span><span class="grow ellipsis dim">${esc(h.title)} · ${esc(h.artist)}</span></li>`).join('')
    : '<li class="dim">No one yet tonight.</li>';
}
$('#upnext').addEventListener('click', e => {
  const li = e.target.closest('li'); if (!li || !e.target.closest('.playnow')) return;
  conn.action('play_now', { singer_id: li.dataset.sid, uid: li.dataset.uid });
});

// ---------------------------------------------------------------- tabs
$$('.tab').forEach(t => t.addEventListener('click', () => {
  $$('.tab').forEach(x => x.classList.toggle('active', x === t));
  $$('.tabpane').forEach(p => p.classList.toggle('active', p.id === `pane-${t.dataset.tab}`));
  if (t.dataset.tab === 'yt') $('#ytSearch').focus();
}));

// ---------------------------------------------------------------- library
let libResults = [];
async function searchLibrary() {
  const q = $('#libSearch').value;
  try {
    const d = await getJSON(`/api/search?q=${encodeURIComponent(q)}&limit=150`);
    libResults = d.results;
    $('#libCount').textContent = d.total ? `${d.total} song${d.total === 1 ? '' : 's'}${d.total > d.results.length ? `, showing ${d.results.length}` : ''}` : '';
    $('#libResults').innerHTML = d.results.length ? d.results.map((s, i) => `<div class="result" data-i="${i}" title="${esc(s.file)}">
        <div class="grow">
          <div class="r-title ellipsis">${esc(s.title)}</div>
          <div class="r-sub"><span class="ellipsis">${esc(s.artist || 'Unknown artist')}</span>
            ${s.version ? `<span class="ver" title="${esc(s.file)}">${esc(s.version)}</span>` : ''}
            <span class="badge ${s.kind}">${KIND_LABEL[s.kind]}</span>
            ${s.kind === 'audio' && !s.lyrics_kind ? '<span class="badge warn">no lyrics</span>' : ''}
            ${s.kind === 'audio' && s.lyrics_kind === 'plain' ? '<span class="badge warn">unsynced</span>' : ''}
            ${s.has_vocals ? '<span class="badge" title="Guide vocals available">guide</span>' : ''}
          </div>
        </div>
        ${s.kind === 'audio' && s.lyrics_kind !== 'synced' ? '<button class="ghost small" data-act="lyrics">Find lyrics</button>' : ''}
        <button class="primary" data-act="add">+ Add</button>
      </div>`).join('')
      : `<div class="empty-state"><div class="big">🎵</div>${q ? 'No matches.' : `Your library is empty.<br><span class="small">Put karaoke files (MP4 videos, MP3+CDG pairs) in<br><code class="path">${esc(paths.library || 'the library folder')}</code><br>or use ✨ Create Track or ▶ YouTube.</span>`}</div>`;
  } catch (e) { toast(e.message, 'error'); }
}
$('#libSearch').addEventListener('input', debounce(searchLibrary, 180));
$('#libResults').addEventListener('click', e => {
  const r = e.target.closest('.result'); const b = e.target.closest('[data-act]');
  if (!r || !b) return;
  const s = libResults[+r.dataset.i];
  if (b.dataset.act === 'add') openPicker({ source: 'library', song_id: s.id, title: s.title, artist: s.artist, version: s.version });
  if (b.dataset.act === 'lyrics') openLyrics(s);
});

// ---------------------------------------------------------------- youtube
let ytResults = [];
$('#ytForm').addEventListener('submit', async e => {
  e.preventDefault();
  const q = $('#ytSearch').value.trim(); if (!q) return;
  const box = $('#ytResults');
  box.innerHTML = '<div class="empty-state">Searching…</div>';
  try {
    if (looksLikeYouTubeLink(q)) ytResults = [await getJSON(`/api/youtube/info?url=${encodeURIComponent(q)}`)];
    else if (S?.youtube_search) ytResults = (await getJSON(`/api/youtube/search?q=${encodeURIComponent(q)}`)).results;
    else { box.innerHTML = '<div class="empty-state">To search YouTube from here, add an API key in ⚙ Settings.<br>Or paste a YouTube link.</div>'; return; }
    box.innerHTML = ytResults.length ? ytResults.map((v, i) => `<div class="result" data-i="${i}">
        ${v.thumb ? `<img class="thumb" src="${esc(v.thumb)}" alt="" loading="lazy">` : ''}
        <div class="grow"><div class="r-title" style="display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden">${esc(v.title)}</div>
          <div class="r-sub ellipsis">${esc(v.channel)}</div></div>
        <button class="primary" data-act="add">+ Add</button></div>`).join('')
      : '<div class="empty-state">No videos found.</div>';
  } catch (err) { box.innerHTML = `<div class="empty-state">${esc(err.message)}</div>`; }
});
$('#ytResults').addEventListener('click', e => {
  const r = e.target.closest('.result'); if (!r || !e.target.closest('[data-act=add]')) return;
  const v = ytResults[+r.dataset.i];
  openPicker({ source: 'youtube', yt_id: v.yt_id, title: v.title, channel: v.channel, artist: v.channel });
});

// ---------------------------------------------------------------- picker
function openPicker(song) {
  pickTarget = song;
  $('#pickSong').innerHTML = `<b>${esc(song.title)}</b> · ${esc(song.artist || song.channel || '')}${song.version ? ` <span class="ver">${esc(song.version)}</span>` : ''}`;
  const order = S ? rotationOrder() : [];
  $('#pickList').innerHTML = order.length ? order.map(s => `<button data-id="${s.id}"><span>${esc(s.name)}</span><span class="dim small">${s.queue.length} queued</span></button>`).join('')
    : '<div class="dim small">No singers yet. Type a name below.</div>';
  $('#pickNew').value = '';
  $('#pickDlg').showModal();
  if (!order.length) $('#pickNew').focus();
}
$('#pickList').addEventListener('click', e => {
  const b = e.target.closest('button'); if (!b || !pickTarget) return;
  conn.action('add_song', { singer_id: b.dataset.id, song: pickTarget });
  $('#pickDlg').close();
});
$('#pickNewForm').addEventListener('submit', e => {
  e.preventDefault();
  const name = $('#pickNew').value.trim(); if (!name || !pickTarget) return;
  conn.action('add_song', { singer_name: name, song: pickTarget });
  $('#pickDlg').close();
});
$$('dialog [data-close]').forEach(b => b.addEventListener('click', () => b.closest('dialog').close()));
$$('dialog').forEach(d => d.addEventListener('click', e => { if (e.target === d) d.close(); }));

// ---------------------------------------------------------------- lyrics finder
let lyricsSong = null;
function openLyrics(s) {
  lyricsSong = s;
  $('#lyrArtist').value = s.artist; $('#lyrTitle').value = s.title;
  $('#lyrDlg').showModal();
}
$('#lyrForm').addEventListener('submit', e => {
  e.preventDefault();
  conn.action('fetch_lyrics', { song_id: lyricsSong.id, artist: $('#lyrArtist').value.trim(), title: $('#lyrTitle').value.trim() });
  toast('Looking up lyrics…');
  $('#lyrDlg').close();
  setTimeout(searchLibrary, 2500);
});

// ---------------------------------------------------------------- create track
let picked = [];
const drop = $('#drop'), fileInput = $('#fileInput');
drop.addEventListener('click', () => fileInput.click());
fileInput.addEventListener('change', () => pickFiles(fileInput.files));
['dragenter', 'dragover'].forEach(ev => drop.addEventListener(ev, e => { e.preventDefault(); drop.classList.add('over'); }));
['dragleave', 'drop'].forEach(ev => drop.addEventListener(ev, e => { e.preventDefault(); drop.classList.remove('over'); }));
drop.addEventListener('drop', e => pickFiles(e.dataTransfer.files));

function guessMeta(name) {
  const base = name.replace(/\.[^.]+$/, '');
  const parts = base.split(/\s+-\s+/);
  return parts.length >= 2 ? { artist: parts[0].trim(), title: parts.slice(1).join(' - ').trim() } : { artist: '', title: base.trim() };
}
function pickFiles(list) {
  picked = Array.from(list || []);
  if (!picked.length) return;
  $('#createForm').hidden = false;
  $('#pickedFiles').innerHTML = picked.length === 1 ? `File: <b>${esc(picked[0].name)}</b>`
    : `<b>${picked.length} files</b>: artist and title come from each file's tags or name.`;
  $('#metaRow').hidden = picked.length !== 1;
  if (picked.length === 1) { const g = guessMeta(picked[0].name); $('#cArtist').value = g.artist; $('#cTitle').value = g.title; }
  $('#uploadState').textContent = '';
}
$('#cCancel').addEventListener('click', () => { picked = []; fileInput.value = ''; $('#createForm').hidden = true; });
$('#createForm').addEventListener('submit', e => {
  e.preventDefault();
  if (!picked.length) return;
  const fd = new FormData();
  picked.forEach(f => fd.append('files', f, f.name));
  fd.append('artist', $('#cArtist').value.trim());
  fd.append('title', $('#cTitle').value.trim());
  fd.append('mode', $('#cMode').value);
  const xhr = new XMLHttpRequest();
  xhr.open('POST', '/api/create');
  $('#cGo').disabled = true;
  xhr.upload.onprogress = ev => { if (ev.lengthComputable) $('#uploadState').textContent = `Loading file… ${Math.round(ev.loaded / ev.total * 100)}%`; };
  xhr.onload = () => {
    $('#cGo').disabled = false;
    let d = {}; try { d = JSON.parse(xhr.responseText); } catch {}
    if (xhr.status >= 400) { $('#uploadState').textContent = d.error || 'Upload failed.'; return; }
    picked = []; fileInput.value = ''; $('#createForm').hidden = true;
    toast('Creating the karaoke track. You can keep hosting while it works.');
  };
  xhr.onerror = () => { $('#cGo').disabled = false; $('#uploadState').textContent = 'Upload failed.'; };
  xhr.send(fd);
});
$('#dismissJobs').addEventListener('click', () => conn.action('dismiss_jobs'));

function renderJobs() {
  const jobs = S.jobs || [];
  const active = jobs.filter(j => !['done', 'error'].includes(j.status)).length;
  $('#jobBadge').hidden = !active; $('#jobBadge').textContent = active;
  $('#jobs').innerHTML = jobs.length ? jobs.slice().reverse().map(j => `<div class="job ${j.status}" data-id="${j.id}">
      <div class="row"><div class="grow ellipsis"><b>${esc(j.title)}</b> <span class="dim">· ${esc(j.artist || '')}</span></div>
        ${j.status === 'done' && j.song_id ? `<button class="primary small" data-song="${j.song_id}">+ Add</button>` : ''}</div>
      <div class="bar"><div style="width:${Math.round((j.progress || 0) * 100)}%"></div></div>
      <div class="small ${j.status === 'error' ? '' : 'muted'}">${esc(j.message || '')}</div>
      <div class="help">${esc(j.mode_label || '')}</div>
    </div>`).join('') : '<div class="dim small">No tracks in progress.</div>';
}
$('#jobs').addEventListener('click', e => {
  const b = e.target.closest('[data-song]'); if (!b) return;
  const j = S.jobs.find(x => x.song_id === b.dataset.song);
  openPicker({ source: 'library', song_id: b.dataset.song, title: j?.title, artist: j?.artist });
});

// ---------------------------------------------------------------- TV screen picker
function renderScreens(d) {
  const body = $('#tvBody');
  const tip = '<p class="help">Shortcut: click the TV window, then press <b>Win + Shift + ←</b> or <b>→</b> to move it to the next monitor. Double-click it to switch full screen on or off.</p>';
  if (!d.available) {
    body.innerHTML = `<p>Karaoke Night is running in your web browser, so it can't move the TV window for you.</p>${tip}
      <p class="help">Tip: start it with <b>start.bat</b> (without --browser) to get the screen picker here.</p>`;
    return;
  }
  const scr = d.screens || [];
  if (scr.length < 2) {
    body.innerHTML = `<p>Only one screen is connected right now. Plug in the TV (and set Windows to <b>Extend</b> with <b>Win + P</b>), then open this again.</p>
      <div class="row"><button id="tvFs">${d.fullscreen ? 'Leave full screen' : 'Full screen'}</button></div>${tip}`;
  } else {
    const minX = Math.min(...scr.map(s => s.x)), minY = Math.min(...scr.map(s => s.y));
    const maxX = Math.max(...scr.map(s => s.x + s.width)), maxY = Math.max(...scr.map(s => s.y + s.height));
    const k = Math.min(500 / (maxX - minX), 220 / (maxY - minY));
    const tiles = scr.map(s => `<div class="screen-tile ${s.index === d.current ? 'here' : ''}" data-i="${s.index}" title="Move the lyrics here"
        style="left:${(s.x - minX) * k}px; top:${(s.y - minY) * k}px; width:${s.width * k - 6}px; height:${s.height * k - 6}px">
        <span class="num">${s.number}</span><span class="res">${s.width}×${s.height}${s.main ? ' · main' : ''}</span>
        ${s.index === d.current ? '<span class="tag">Lyrics are here</span>' : ''}</div>`).join('');
    body.innerHTML = `<p class="muted" style="margin:0">Click a screen to move the lyrics there (full screen). The green one is where the lyrics are now.</p>
      <div class="screen-map" style="width:${(maxX - minX) * k}px; height:${(maxY - minY) * k}px">${tiles}</div>
      <div class="row"><button id="tvFs">${d.fullscreen ? 'Leave full screen' : 'Full screen'}</button><span class="grow"></span></div>${tip}`;
  }
  body.querySelectorAll('.screen-tile').forEach(t => t.addEventListener('click', () => {
    t.innerHTML = '<span class="res">Moving…</span>';
    conn.action('tv_move', { index: +t.dataset.i });
  }));
  $('#tvFs')?.addEventListener('click', () => conn.action('tv_fullscreen'));
}
$('#btnTv').addEventListener('click', async () => {
  $('#tvBody').innerHTML = '<p class="muted">Looking for screens…</p>';
  $('#tvDlg').showModal();
  try { renderScreens(await getJSON('/api/tv/screens')); } catch (e) { $('#tvBody').textContent = e.message; }
});

// ---------------------------------------------------------------- QR + settings
function renderRemote() {
  const rm = S?.remote || {};
  $('#sRemoteGuests').checked = !!rm.enabled;
  $('#rmCode').textContent = rm.code || '';
  $('#rmStatus').innerHTML = !rm.enabled ? '<span class="dim">Off: same Wi-Fi only</span>'
    : rm.state === 'online' ? '<span style="color:var(--good)">● Online</span>'
    : rm.state === 'error' ? '<span style="color:#ffb3bc">● Problem</span>' : '<span class="dim">● Starting…</span>';
  $('#rmInfo').innerHTML = !rm.enabled ? ''
    : rm.state === 'online' ? `Public guest link: <code class="path">${esc(rm.url)}</code><br>The QR code on the TV now uses it. The link changes each time Karaoke Night starts.`
    : esc(rm.message || 'Starting…');
}
$('#sRemoteGuests').addEventListener('change', e => conn.action('set_remote', { value: e.target.checked }));
$('#rmNewCode').addEventListener('click', () => conn.action('new_join_code'));

$('#btnQr').addEventListener('click', () => {
  $('#qrImg').src = `/api/qr.svg?t=${Date.now()}`;
  const rm = S?.remote || {};
  const pub = rm.enabled && rm.state === 'online';
  $('#qrUrl').textContent = pub ? rm.url : (S?.guest_url || '');
  $('#qrCode').hidden = !pub;
  $('#qrCode').innerHTML = pub ? `Code: <span style="letter-spacing:.2em;color:var(--warn)">${esc(rm.code)}</span>` : '';
  $('#qrHelp').innerHTML = pub
    ? 'Any phone can scan this, on Wi-Fi or mobile data. Scanning fills in the code; people typing the link enter the code from the TV.'
    : 'Phones must be on the same Wi-Fi as this PC. The TV shows this code between songs too. If phones can\'t connect, allow Python through Windows Firewall on private networks, or turn on 🌍 Guests from anywhere in Settings.';
  $('#qrDlg').showModal();
});

async function loadSettings() {
  const d = await getJSON('/api/settings');
  paths = d.paths;
  const s = d.settings;
  $('#sYtKey').value = s.youtube_api_key || '';
  $('#sGuestYt').checked = !!s.guest_youtube;
  $('#sRegion').value = s.youtube_region || '';
  $('#sMax').value = s.max_songs_per_singer;
  $('#sAuto').value = s.auto_start_seconds;
  $('#sNextCount').value = s.tv_next_count ?? 3;
  $('#sAutoMode').value = s.auto_import_mode;
  $('#sFolders').value = (s.library_folders || []).join('\n');
  $('#sBrands').value = s.brand_codes || '';
  $('#sRemote').checked = !!s.remote_display;
  $('#sDml').checked = !!s.use_directml;
  $('#pLib').textContent = paths.library;
  $('#sVersion').textContent = S?.update?.current || '';
  renderRemote();
  $('#sAutoUpd').checked = !!s.auto_check_updates;
  $('#sBreakSource').value = s.break_source || 'spotify';
  $('#sFillerFolder').value = s.filler_folder || '';
  $('#sFillerVol').value = s.filler_volume ?? 60;
  $('#pFiller').textContent = paths.filler || '';
  $('#fillerCount').textContent = `${S?.filler?.count ?? 0} tracks found`;
  $('#sBgDim').value = s.bg_dim ?? 45;
  renderBgPreview(s.bg_image);
  $('#sSpClient').value = s.spotify_client_id || '';
  $('#sSpEnabled').checked = !!s.spotify_enabled;
  $('#sSpInApp').checked = !!s.spotify_in_app;
  renderInAppStatus();
  $('#sSpVolume').value = s.spotify_volume || 0;
  $('#sSpFade').value = s.spotify_fade_seconds ?? 3;
  setDeviceOptions([], s.spotify_device || '');
  loadSpotifyDevices(s.spotify_device || '');
  loadSpotifyStatus();
  $('#pRemote').textContent = S?.guest_url || '';
  $('#autoImportHelp').innerHTML = `<b>Auto-import folder:</b> save or copy song files into <code class="path">${esc(paths.auto_import)}</code> and they become karaoke tracks automatically.
    Finished tracks are saved in <code class="path">${esc(paths.created)}</code>.`;
  return d;
}
$('#btnSettings').addEventListener('click', async () => {
  try { await loadSettings(); $('#setDlg').showModal(); } catch (e) { toast(e.message, 'error'); }
});
$('#sSave').addEventListener('click', async () => {
  try {
    const r = await postJSON('/api/settings', {
      youtube_api_key: $('#sYtKey').value.trim(), guest_youtube: $('#sGuestYt').checked,
      youtube_region: $('#sRegion').value.trim().toUpperCase(),
      max_songs_per_singer: +$('#sMax').value || 0, auto_start_seconds: +$('#sAuto').value || 0,
      tv_next_count: Math.max(0, Math.min(10, Math.round(+$('#sNextCount').value || 0))),
      auto_import_mode: $('#sAutoMode').value, library_folders: $('#sFolders').value.split('\n'), brand_codes: $('#sBrands').value,
      remote_display: $('#sRemote').checked, use_directml: $('#sDml').checked,
      ...spotifyFields(), auto_check_updates: $('#sAutoUpd').checked,
      break_source: $('#sBreakSource').value, filler_folder: $('#sFillerFolder').value.trim(),
      filler_volume: Math.max(0, Math.min(100, Math.round(+$('#sFillerVol').value || 0))),
      bg_dim: Math.max(0, Math.min(90, Math.round(+$('#sBgDim').value || 0))),
    });
    if (r.spotify_warning) toast(r.spotify_warning, 'error', 9000);
    if (r.missing_folders?.length) toast(`These folders don't exist: ${r.missing_folders.join(', ')}`, 'error');
    else toast('Settings saved.');
    $('#setDlg').close();
    searchLibrary();
  } catch (e) { toast(e.message, 'error'); }
});
// ---------------------------------------------------------------- Spotify settings
function renderInAppStatus() {
  const sp = S?.spotify || {};
  const on = $('#sSpInApp').checked;
  $('#spReconnect').hidden = !(on && sp.connected && !sp.can_stream);
  const st = sp.sdk || {};
  const label = !on ? '' : !sp.connected ? '' : !sp.can_stream ? '' :
    st.state === 'ready' ? '<span style="color:var(--good)">● Ready in the TV window</span>'
    : st.state === 'starting' ? `<span class="dim">● ${esc(st.message || 'Starting…')}</span>`
    : st.state === 'error' ? `<span style="color:#ffb3bc">● Not working: ${esc(st.message)}</span>`
    : (sp.in_app ? '<span class="dim">● Waiting for the TV window…</span>' : '<span class="dim">● Click Save to start it</span>');
  $('#spInAppStatus').innerHTML = label ? `<br>${label}` : '';
}
$('#sSpInApp').addEventListener('change', renderInAppStatus);
function setDeviceOptions(devices, chosen) {
  const sel = $('#sSpDevice');
  const names = devices.filter(d => !d.this_pc).map(d => d.name);
  if (chosen && chosen !== '__this_pc__' && !names.includes(chosen)) names.push(chosen);
  sel.innerHTML = '<option value="">Wherever Spotify is already playing</option>'
    + '<option value="__this_pc__">Always this PC\'s Spotify app</option>'
    + names.map(n => `<option value="${esc(n)}">Always ${esc(n)}${devices.some(d => d.name === n) ? '' : ' (not available right now)'}</option>`).join('');
  sel.value = chosen;
}
async function loadSpotifyDevices(chosen) {
  try { const { devices } = await getJSON('/api/spotify/devices'); setDeviceOptions(devices, $('#sSpDevice').value || chosen); } catch {}
}
function spotifyFields() {
  return {
    spotify_client_id: $('#sSpClient').value.trim(),
    spotify_enabled: $('#sSpEnabled').checked,
    spotify_in_app: $('#sSpInApp').checked,
    spotify_volume: Math.max(0, Math.min(100, +$('#sSpVolume').value || 0)), spotify_device: $('#sSpDevice').value.trim(),
    spotify_fade_seconds: Math.max(0, Math.min(10, Math.round(+$('#sSpFade').value || 0))),
  };
}
async function loadSpotifyStatus() {
  try {
    const st = await getJSON('/api/spotify/status');
    $('#spRedirect').textContent = st.redirect_uri;
    $('#spSetup').open = !st.connected && !st.client_id_set;
    $('#spConnect').hidden = st.connected;
    $('#spDisconnect').hidden = !st.connected;
    $('#spStatus').innerHTML = st.connected ? `<span style="color:var(--good)">● Connected${st.profile ? ' as ' + esc(st.profile.name) : ''}</span>`
      : '<span class="dim">Not connected</span>';
  } catch {}
}
$('#spConnect').addEventListener('click', async () => {
  if (!$('#sSpClient').value.trim()) { toast('Paste the Client ID from your Spotify app first.', 'error'); return; }
  try { await postJSON('/api/settings', spotifyFields()); } catch (e) { toast(e.message, 'error'); return; }
  location.href = '/spotify/login';   // Spotify's sign-in page, then back here
});
$('#spDisconnect').addEventListener('click', async () => {
  await postJSON('/api/spotify/disconnect', {}); toast('Spotify disconnected.'); loadSpotifyStatus();
});
// Coming back from Spotify's sign-in page
{
  const qs = new URLSearchParams(location.search);
  if (qs.get('spotify') === 'connected') toast('Spotify connected! 🎵 Whatever you play on Spotify now pauses for each singer.');
  if (qs.get('spotify_error')) toast(qs.get('spotify_error'), 'error');
  if (qs.has('spotify') || qs.has('spotify_error')) history.replaceState(null, '', '/host');
}

$('#sCheckUpd').addEventListener('click', () => conn.action('check_updates'));

// ---------------------------------------------------------------- background picture
function renderBgPreview(name) {
  $('#bgPreview').innerHTML = name
    ? `<img src="/background-image?t=${Date.now()}" alt="" style="width:160px;height:90px;object-fit:cover;border-radius:8px;border:1px solid var(--line)">`
    : '<span class="dim small">No picture: the TV uses its normal colorful background.</span>';
  $('#bgRemove').hidden = !name;
}
$('#bgChoose').addEventListener('click', () => $('#bgFile').click());
$('#bgFile').addEventListener('change', async () => {
  const f = $('#bgFile').files[0]; if (!f) return;
  const fd = new FormData(); fd.append('file', f, f.name);
  try {
    await getJSON('/api/background', { method: 'POST', body: fd });
    renderBgPreview(f.name); toast('Background picture set. It shows on the TV between songs.');
  } catch (e) { toast(e.message, 'error'); }
  $('#bgFile').value = '';
});
$('#bgRemove').addEventListener('click', async () => {
  await postJSON('/api/background/remove', {}); renderBgPreview(''); toast('Background picture removed.');
});
$('#sBgDim').addEventListener('change', () => postJSON('/api/settings', { bg_dim: Math.max(0, Math.min(90, Math.round(+$('#sBgDim').value || 0))) }).catch(() => {}));

// ---------------------------------------------------------------- message ticker
$('#btnMsg').addEventListener('click', async () => {
  const { settings: s } = await getJSON('/api/settings');
  $('#mLines').value = (s.ticker_messages || []).join('\n');
  $('#mBetween').checked = !!s.ticker_enabled;
  $('#mDuring').checked = !!s.ticker_during_songs;
  $('#mNow').value = '';
  $('#msgDlg').showModal();
});
$('#mSave').addEventListener('click', async () => {
  try {
    await postJSON('/api/settings', { ticker_messages: $('#mLines').value.split('\n').map(x => x.trim()).filter(Boolean),
      ticker_enabled: $('#mBetween').checked, ticker_during_songs: $('#mDuring').checked });
    toast('Messages saved.'); $('#msgDlg').close();
  } catch (e) { toast(e.message, 'error'); }
});
$('#mAnnounceForm').addEventListener('submit', e => {
  e.preventDefault();
  const text = $('#mNow').value.trim(); if (!text) return;
  conn.action('announce', { text }); $('#mNow').value = '';
});
$('#sRescan').addEventListener('click', () => { conn.action('rescan'); setTimeout(searchLibrary, 1500); });
$('#sClear').addEventListener('click', e => confirmClick(e.currentTarget, () => { conn.action('clear_night'); $('#setDlg').close(); toast('New night started.'); }, 'Click again to clear everything'));

window.addEventListener('focus', () => searchLibrary());
loadSettings().catch(() => {}).finally(searchLibrary);
