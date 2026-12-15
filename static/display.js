import { $, esc, connect, store } from './common.js';
import { CDGPlayer } from './cdg.js';
import { LyricsView } from './lyrics.js';

const video = $('#video'), audio = $('#audio'), vocals = $('#vocals');
const cdg = new CDGPlayer($('#cdg'));
const lyrics = new LyricsView($('#lyrics'));

// ------------------------------------------------------------------ audio engine
// Media elements -> mix -> (optional SoundTouch pitch shifter) -> volume -> speakers
class AudioEngine {
  constructor() { this.ctx = null; this.sources = new Map(); this.key = 0; this.volume = store.get('kn_tv_volume', 1); this.vocal = 0; }

  async init() {
    if (this.ctx || this.failed) return;
    try {
      const ctx = this.ctx = new AudioContext();
      this.master = ctx.createGain(); this.master.gain.value = this.volume; this.master.connect(ctx.destination);
      this.mix = ctx.createGain(); this.mix.connect(this.master);
      this.vocalGain = ctx.createGain(); this.vocalGain.gain.value = this.vocal; this.vocalGain.connect(this.mix);
      try {
        const mod = await import('/static/vendor/soundtouch/SoundTouchNode.js');
        await mod.SoundTouchNode.register(ctx, '/static/vendor/soundtouch/soundtouch-processor.js');
        this.ST = mod.SoundTouchNode;
      } catch (e) { console.warn('Key change unavailable:', e); }
    } catch (e) {
      console.warn('Web Audio unavailable:', e); this.ctx = null; this.failed = true;
    }
  }

  attach(el, isVocal = false) {
    if (!this.ctx || this.sources.has(el)) return;
    const src = this.ctx.createMediaElementSource(el);
    src.connect(isVocal ? this.vocalGain : this.mix);
    this.sources.set(el, src);
  }

  get suspended() { return this.ctx && this.ctx.state !== 'running'; }
  resume() { return this.ctx?.resume(); }

  setKey(n) {
    this.key = n || 0;
    if (!this.ctx) return;
    const wantShift = this.key !== 0 && this.ST;
    if (wantShift && !this.st) this.st = new this.ST({ context: this.ctx });
    if (wantShift !== this.shifting) {
      this.mix.disconnect();
      if (wantShift) { this.mix.connect(this.st); this.st.connect(this.master); }
      else { this.mix.connect(this.master); this.st?.disconnect(); }
      this.shifting = wantShift;
    }
    if (this.st) this.st.pitchSemitones.value = this.key;
  }

  setVolume(v) {
    this.volume = v; store.set('kn_tv_volume', v);
    if (this.master) this.master.gain.value = v;
    else { video.volume = v; audio.volume = v; }
  }

  setVocal(v) {
    this.vocal = v;
    if (this.vocalGain) this.vocalGain.gain.value = v;
    else vocals.volume = v;
  }
}
const engine = new AudioEngine();

// ------------------------------------------------------------------ state
let S = null;            // latest state
let cur = null;          // performance being played
let mode = null;         // video | cdg | audio | youtube
let offsetMs = 0;
let needsClick = false;
let endedSent = false;
let stateAt = Date.now();

const conn = connect('display', msg => {
  if (msg.type === 'state') { S = msg; stateAt = Date.now(); sync(); }
  else if (msg.type === 'cmd') command(msg);
  else if (msg.type === 'yt_check') ytTest(msg.yt_id);
});

function sync() {
  sdkSync(!!S.spotify_sdk);
  fillerSync();
  tickerSync();
  const n = S.now;
  if (n && n.media && (!cur || cur.perf_id !== n.perf_id)) start(n);
  else if (!n && cur) stopAll();
  else if (n && cur) {
    if (n.key !== cur.key) { cur.key = n.key; engine.setKey(n.key); }
    if (n.vocal !== cur.vocal) { cur.vocal = n.vocal; engine.setVocal(n.vocal); }
    offsetMs = n.offset_ms || 0;
  }
  renderOverlays();
}

function mainEl() { return mode === 'video' ? video : (mode === 'audio' || mode === 'cdg') ? audio : null; }

function report(event, extra = {}) {
  if (!cur) return;
  conn.send({ type: 'player', event, perf_id: cur.perf_id, ...extra });
}
function reportEnded() {
  if (endedSent) return;
  endedSent = true; report('ended');
}

function show(layer) {
  for (const id of ['videoLayer', 'cdgWrap', 'ytWrap', 'audioStage']) $('#' + id).hidden = id !== layer;
}

async function start(n) {
  stopAll(false);
  cur = { ...n };
  const token = cur;
  endedSent = false;
  offsetMs = n.offset_ms || 0;
  const m = n.media;
  mode = m.kind;
  renderOverlays();
  await fillerStopForSong();               // filler music fades out before the singer's song begins
  if (cur !== token) return;
  titleCard(n);
  await engine.init();
  if (cur !== token) return;
  engine.setKey(n.key || 0);
  engine.setVocal(n.vocal || 0);
  engine.setVolume(engine.volume);
  const hint = n.position_hint > 3 ? n.position_hint : 0;
  try {
    if (m.kind === 'missing') throw new Error('the song file is missing (was it moved or deleted?)');
    if (m.kind === 'youtube') { show('ytWrap'); playYouTube(m.yt_id, hint); return; }
    if (m.kind === 'video') {
      engine.attach(video);
      video.src = m.url;
      show('videoLayer');
      play(video, hint);
      return;
    }
    if (m.kind === 'cdg') {
      const buf = await (await fetch(m.cdg)).arrayBuffer();
      if (cur !== token) return;
      cdg.load(buf);
      engine.attach(audio);
      audio.src = m.url;
      show('cdgWrap');
      play(audio, hint);
      return;
    }
    // audio track + lyrics
    engine.attach(audio);
    audio.src = m.url;
    if (m.vocals) { engine.attach(vocals, true); vocals.src = m.vocals; }
    $('#hTitle').textContent = n.title || '';
    $('#hArtist').textContent = n.artist || '';
    $('#hWho').textContent = `🎤 ${n.singer}`;
    lyrics.clear();
    $('#noLyrics').hidden = !!m.lyrics;
    if (m.lyrics) {
      const text = await (await fetch(m.lyrics)).text();
      if (cur !== token) return;
      if (m.lyrics_kind === 'synced') lyrics.setSynced(text); else lyrics.setPlain(text);
    }
    show('audioStage');
    play(audio, hint);
  } catch (e) {
    report('error', { message: e.message || String(e) });
    flash(`Can't play this song: ${e.message || e}`);
  }
}

async function play(el, hint) {
  if (hint) {
    const seek = () => { el.currentTime = hint; };
    if (el.readyState >= 1) seek(); else el.addEventListener('loadedmetadata', seek, { once: true });
  }
  if (engine.suspended) {
    // Sound is locked until someone clicks the TV window (browser autoplay rules).
    await Promise.race([engine.resume(), new Promise(r => setTimeout(r, 400))]).catch(() => {});
    if (engine.suspended) { el.pause(); setNeedsClick(true); return; }
  }
  try {
    await el.play();
    setNeedsClick(false);
  } catch (err) {
    if (err.name === 'NotAllowedError') setNeedsClick(true);
    else if (err.name !== 'AbortError') report('error', { message: err.message });
  }
}

function stopAll(clearCur = true) {
  for (const el of [video, audio, vocals]) {
    el.pause();
    if (el.getAttribute('src')) { el.removeAttribute('src'); el.load(); }
  }
  cdg.load(new ArrayBuffer(0));
  lyrics.clear();
  if (yt && ytReady) { try { yt.stopVideo(); } catch {} }
  show(null);
  hideTitleCard();
  if (clearCur) { cur = null; mode = null; }
  setNeedsClick(false);
  if (clearCur && S) renderOverlays();
}

for (const el of [video, audio]) {
  el.addEventListener('ended', () => { if (mainEl() === el) reportEnded(); });
  el.addEventListener('error', () => {
    if (mainEl() !== el || !el.getAttribute('src')) return;
    const msg = el.error?.code === 4 ? 'this file format can\'t be played (try MP4 or MP3)' : 'the file couldn\'t be loaded';
    report('error', { message: msg }); flash(`Can't play this song: ${msg}`);
  });
}

function command(msg) {
  const el = mainEl();
  const v = msg.value;
  switch (msg.cmd) {
    case 'pause': el?.pause(); if (mode === 'youtube') yt?.pauseVideo(); break;
    case 'resume': if (el) play(el, 0); if (mode === 'youtube') yt?.playVideo(); break;
    case 'restart': if (el) { el.currentTime = 0; play(el, 0); } if (mode === 'youtube') { yt?.seekTo(0, true); yt?.playVideo(); } endedSent = false; break;
    case 'seek': if (el) el.currentTime = v; if (mode === 'youtube') yt?.seekTo(v, true); endedSent = false; break;
    case 'stop': stopAll(); break;
    case 'key': engine.setKey(v); if (cur) cur.key = v; break;
    case 'vocal': engine.setVocal(v); if (cur) cur.vocal = v; break;
    case 'offset': offsetMs = v; break;
    case 'volume': engine.setVolume(v); if (yt && ytReady) yt.setVolume(Math.round(v * 100)); break;
    case 'filler': fillerCommand(v); break;
    case 'announce': announce(v); break;
  }
}

// ------------------------------------------------------------------ YouTube
let yt = null, ytReady = false, ytApi = null;
function loadYouTubeApi() {
  if (ytApi) return ytApi;
  ytApi = new Promise((resolve, reject) => {
    if (window.YT && window.YT.Player) return resolve(window.YT);
    window.onYouTubeIframeAPIReady = () => resolve(window.YT);
    const s = document.createElement('script');
    s.src = 'https://www.youtube.com/iframe_api';
    s.onerror = () => { ytApi = null; reject(new Error('YouTube couldn\'t be reached. Check the internet connection.')); };
    document.head.appendChild(s);
  });
  return ytApi;
}
async function playYouTube(id, hint) {
  const token = cur;
  try { await loadYouTubeApi(); } catch (e) { report('error', { message: e.message }); flash(e.message); return; }
  if (cur !== token) return;
  if (!yt) {
    yt = new YT.Player('ytPlayer', {
      videoId: id, width: '100%', height: '100%',
      playerVars: { autoplay: 1, controls: 0, rel: 0, playsinline: 1, iv_load_policy: 3, fs: 0, disablekb: 1, cc_load_policy: 0,
        start: Math.floor(hint || 0), origin: location.origin },
      events: {
        onReady: e => { ytReady = true; e.target.setVolume(Math.round(engine.volume * 100)); e.target.playVideo(); checkYtStarted(token); },
        onStateChange: e => {
          if (e.data === YT.PlayerState.ENDED && mode === 'youtube') reportEnded();
          if (e.data === YT.PlayerState.PLAYING) { setNeedsClick(false); captionsOff(); }
        },
        onError: e => {
          const why = ytErrorText(e.data);
          if (mode === 'youtube') { report('error', { message: why, code: e.data }); flash(`Skipping: ${why}`); }
        },
      },
    });
  } else if (ytReady) {
    yt.loadVideoById({ videoId: id, startSeconds: Math.floor(hint || 0) });
    yt.setVolume(Math.round(engine.volume * 100));
    checkYtStarted(token);
  }
}
// Karaoke videos already show the lyrics, so YouTube's closed captions just get in the way.
// YouTube can turn them on from viewer settings; switch them off whenever a video starts playing.
function captionsOff() {
  if (!yt) return;
  for (const mod of ['captions', 'cc']) { try { yt.unloadModule(mod); } catch {} }
  try { yt.setOption('captions', 'track', {}); } catch {}
}

function ytErrorText(code) {
  return { 2: 'the video link is invalid', 5: 'the video can\'t play here', 100: 'the video was removed or is private',
    101: 'the video\'s owner doesn\'t allow it to be played in other apps', 150: 'the video\'s owner doesn\'t allow it to be played in other apps',
    152: 'YouTube won\'t play this video in other apps', 153: 'YouTube won\'t play this video in other apps' }[code] || `YouTube error ${code}`;
}

// Test-play a requested video: muted and hidden, for 10 seconds, so blocked videos are caught
// long before the singer's turn (some only fail once they start playing).
let testPlayer = null, testVid = null, testTimer = null;
async function ytTest(vid) {
  if (testVid) return;                       // one test at a time; the app sends the next when this one reports
  testVid = vid;
  let reported = false;
  const done = (result, extra = {}) => {
    if (reported) return;
    reported = true;
    clearTimeout(testTimer);
    try { testPlayer?.destroy(); } catch {}
    testPlayer = null; testVid = null;
    $('#ytTest').innerHTML = '<div id="ytTestPlayer"></div>';
    conn.send({ type: 'player', event: 'yt_check', yt_id: vid, result, ...extra });
  };
  try { await loadYouTubeApi(); } catch { done('unknown'); return; }
  testTimer = setTimeout(() => done('unknown'), 40000);
  let started = false;
  testPlayer = new YT.Player('ytTestPlayer', {
    videoId: vid, width: 400, height: 225,
    playerVars: { autoplay: 1, mute: 1, controls: 0, playsinline: 1, rel: 0, cc_load_policy: 0, origin: location.origin },
    events: {
      onReady: e => { e.target.mute(); e.target.playVideo(); },
      onStateChange: e => {
        if (e.data === YT.PlayerState.PLAYING && !started) { started = true; setTimeout(() => done('ok'), 10000); }
        if (e.data === YT.PlayerState.ENDED) done('ok');
      },
      onError: e => done('bad', { code: e.data, message: ytErrorText(e.data) }),
    },
  });
}

function checkYtStarted(token) {
  setTimeout(() => {
    if (cur !== token || mode !== 'youtube' || !yt) return;
    const st = yt.getPlayerState?.();
    if (st !== YT.PlayerState.PLAYING && st !== YT.PlayerState.BUFFERING && st !== YT.PlayerState.ENDED) setNeedsClick(true);
  }, 4000);
}

// ------------------------------------------------------------------ in-app Spotify player (experimental)
// Spotify's Web Playback SDK turns this window into a Spotify device, so break music plays here
// without the Spotify app. The app controls it like any other device (play, pause, fades).
const sdk = { started: false, player: null, deviceId: null, timer: null, retryAt: 0 };
function sdkReport(state, extra = {}) { conn.send({ type: 'player', event: 'sdk', state, ...extra }); }
function sdkSync(enabled) {
  if (enabled && !sdk.started && Date.now() >= sdk.retryAt) startSdk();
  else if (!enabled && sdk.started) {
    try { sdk.player?.disconnect(); } catch {}
    Object.assign(sdk, { started: false, player: null, deviceId: null });
    sdkReport('off');
  }
}
function startSdk() {
  sdk.started = true;
  sdkReport('starting', { message: 'Connecting to Spotify…' });
  clearTimeout(sdk.timer);
  sdk.timer = setTimeout(() => {
    if (!sdk.deviceId) sdkReport('error', { message: "It didn't connect within 25 seconds. Spotify may not allow it for personal apps right now." });
  }, 25000);
  window.onSpotifyWebPlaybackSDKReady = () => {
    const player = new Spotify.Player({
      name: 'Karaoke Night',
      volume: 1.0,
      getOAuthToken: cb => fetch('/api/spotify/token').then(r => r.json()).then(d => cb(d.access_token)).catch(() => {}),
    });
    sdk.player = player;
    player.addListener('ready', ({ device_id }) => {
      clearTimeout(sdk.timer);
      sdk.deviceId = device_id;
      sdkReport('ready', { device_id, message: 'Ready' });
    });
    player.addListener('not_ready', () => { sdk.deviceId = null; sdkReport('starting', { message: 'Reconnecting…' }); });
    const why = {
      initialization_error: "This window can't run Spotify's player (its copy protection isn't supported here).",
      authentication_error: 'Spotify refused the sign-in. Reconnect Spotify in Settings.',
      account_error: 'Spotify says this account can’t use the in-app player (Premium is required).',
      playback_error: "Spotify couldn't play here (often its copy protection isn't supported in this window).",
    };
    for (const ev of Object.keys(why)) {
      player.addListener(ev, ({ message }) => { console.warn('Spotify SDK', ev, message); sdkReport('error', { message: why[ev] }); });
    }
    player.addListener('autoplay_failed', () => { $('#clickOverlay').hidden = false; });
    player.connect().then(ok => { if (!ok) sdkReport('error', { message: 'Spotify\'s player could not connect.' }); });
  };
  if (window.Spotify?.Player) { window.onSpotifyWebPlaybackSDKReady(); return; }
  const s = document.createElement('script');
  s.src = 'https://sdk.scdn.co/spotify-player.js';
  s.onerror = () => {
    clearTimeout(sdk.timer);
    s.remove();
    sdk.started = false;
    sdk.retryAt = Date.now() + 60000;      // try again in a minute, not on every update
    sdkReport('error', { message: "Couldn't load Spotify's player. Check the internet connection." });
  };
  document.head.appendChild(s);
}

// ------------------------------------------------------------------ filler music from your own files
const filler = new Audio();
filler.preload = 'auto';
let fillerOrder = [], fillerManual = false, fillerBlocked = false, fillerBusy = false, fillerTitle = '';
const sleep = ms => new Promise(r => setTimeout(r, ms));
function fillerReport(state) { conn.send({ type: 'player', event: 'filler', state, title: fillerTitle }); }
function fillerTarget() { return S?.filler?.volume ?? 0.6; }
async function fillerFade(to, ms) {
  const from = filler.volume, steps = Math.max(1, Math.round(ms / 50));
  for (let i = 1; i <= steps; i++) { filler.volume = Math.max(0, Math.min(1, from + (to - from) * (i / steps))); await sleep(ms / steps); }
}
function fillerNext() {
  const tracks = S?.filler?.tracks || [];
  if (!tracks.length) return null;
  if (!fillerOrder.length) fillerOrder = tracks.map(t => t.id).sort(() => Math.random() - 0.5);
  const id = fillerOrder.shift();
  return tracks.find(t => t.id === id) || tracks[0];
}
async function fillerStart(newTrack = false) {
  if (fillerBusy) return;
  fillerBusy = true;
  try {
    if (newTrack || !filler.getAttribute('src') || filler.ended) {
      const t = fillerNext(); if (!t) return;
      filler.src = `/filler/${t.id}`; fillerTitle = t.title;
    }
    filler.volume = 0;
    try { await filler.play(); }
    catch (e) { if (e.name === 'NotAllowedError') { fillerBlocked = true; $('#clickOverlay').hidden = false; } return; }
    fillerReport('playing');
    await fillerFade(fillerTarget(), Math.max(300, (S?.filler?.fade ?? 3) * 1000));
  } finally { fillerBusy = false; }
}
async function fillerStopForSong() {
  fillerManual = false;
  if (!filler.paused) {
    await fillerFade(0, Math.max(300, (S?.filler?.fade ?? 3) * 1000));
    filler.pause();
    fillerReport('paused');
  }
}
function fillerSync() {
  const f = S.filler || {};
  if (f.active && !cur && !fillerManual && filler.paused && !fillerBusy && (f.tracks || []).length) fillerStart();
  else if (!f.active && !filler.paused) fillerFade(0, 800).then(() => { filler.pause(); fillerReport('off'); });
  else if (f.active && !filler.paused && !fillerBusy) filler.volume = fillerTarget();
}
filler.addEventListener('ended', () => { if (S?.filler?.active && !cur) fillerStart(true); });
filler.addEventListener('error', () => { if (S?.filler?.active && !cur) setTimeout(() => fillerStart(true), 1000); });
async function fillerCommand(v) {
  if (v === 'pause') { fillerManual = true; await fillerFade(0, 600); filler.pause(); fillerReport('paused'); }
  else if (v === 'play' && !cur) { fillerManual = false; fillerStart(); }
  else if (v === 'next' && !cur) { fillerManual = false; if (!filler.paused) await fillerFade(0, 400); filler.pause(); fillerStart(true); }
}

// ------------------------------------------------------------------ message ticker & announcements
const tickerEl = $('#ticker'), tickerText = $('#tickerText');
let tickerAnim = null, tickerMode = null, duringTimer = null;
function tickerMessages() { return (S?.ticker?.messages || []).filter(Boolean); }
function runTicker(text, mode) {
  // one pass from right to left; resolves when it's done (or cancelled)
  tickerAnim?.cancel();
  tickerMode = mode;
  tickerEl.className = mode;
  tickerEl.hidden = false;
  tickerText.textContent = text;
  const W = window.innerWidth, w = tickerText.scrollWidth;
  const speed = W / (mode === 'during' ? 14 : 11);      // pixels per second, slow enough to read
  tickerAnim = tickerText.animate([{ transform: `translateX(${W}px)` }, { transform: `translateX(${-w - 40}px)` }],
    { duration: (W + w + 40) / speed * 1000, easing: 'linear' });
  return tickerAnim.finished.then(() => true, () => false);
}
function hideTicker() { tickerAnim?.cancel(); tickerAnim = null; tickerMode = null; tickerEl.hidden = true; }
async function tickerLoop() {
  // between songs: keep cycling the messages
  while (!cur && S?.ticker?.between && tickerMessages().length && tickerMode !== 'announce') {
    const ok = await runTicker(tickerMessages().join('      ✦      '), 'between');
    if (!ok) return;
  }
  if (tickerMode === 'between') hideTicker();
}
function tickerSync() {
  const t = S.ticker || {};
  if (tickerMode === 'announce') return;
  if (!cur && t.between && tickerMessages().length) { if (tickerMode !== 'between') tickerLoop(); }
  else if (tickerMode === 'between') hideTicker();
  // during songs: a quiet pass every few minutes
  if (cur && t.during && tickerMessages().length) {
    if (!duringTimer) duringTimer = setInterval(() => {
      if (cur && S?.ticker?.during && !tickerMode) runTicker(tickerMessages().join('      ✦      '), 'during').then(() => { if (tickerMode === 'during') hideTicker(); });
    }, 4 * 60 * 1000);
  } else if (duringTimer) { clearInterval(duringTimer); duringTimer = null; if (tickerMode === 'during') hideTicker(); }
}
async function announce(text) {
  // shown right away, bigger, twice, even during a song
  for (let i = 0; i < 2; i++) { if (!(await runTicker(`📣  ${text}`, 'announce'))) break; }
  hideTicker();
  tickerSync();
}

// ------------------------------------------------------------------ overlays
function setNeedsClick(v) { needsClick = !!v && !!cur; $('#clickOverlay').hidden = !(needsClick || fillerBlocked); }
// (the Spotify player can also show the overlay when the browser blocks its sound)
$('#clickOverlay').addEventListener('click', async () => {
  await Promise.race([engine.resume(), new Promise(r => setTimeout(r, 800))]).catch(() => {});
  const el = mainEl();
  if (el) el.play().catch(() => {});
  if (mode === 'youtube' && yt) yt.playVideo();
  try { sdk.player?.activateElement(); } catch {}
  if (fillerBlocked) { fillerBlocked = false; fillerStart(); }
  setNeedsClick(false);
});

let tcTimer;
function titleCard(n) {
  $('#tcName').textContent = n.singer;
  $('#tcSong').textContent = `${n.title || ''}${n.artist ? ' · ' + n.artist : ''}`;
  $('#titleCard').classList.add('show');
  clearTimeout(tcTimer);
  tcTimer = setTimeout(hideTitleCard, 7000);
}
function hideTitleCard() { $('#titleCard').classList.remove('show'); }

let msgTimer;
function flash(text) {
  const el = $('#msg'); el.textContent = text; el.hidden = false;
  clearTimeout(msgTimer); msgTimer = setTimeout(() => { el.hidden = true; }, 9000);
}

let lastQrUrl = '';
let lastBg = null;
function renderOverlays() {
  const up = S.upcoming || [];
  // between songs
  $('#inter').hidden = !!cur;
  const bgKey = `${S.background}|${S.bg_dim}`;
  if (bgKey !== lastBg) {
    lastBg = bgKey;
    const inter = $('#inter');
    inter.classList.toggle('has-bg', !!S.background);
    inter.style.backgroundImage = S.background
      ? `linear-gradient(rgba(5,3,12,${S.bg_dim}), rgba(5,3,12,${S.bg_dim})), url("${S.background}")` : '';
  }
  if (!cur) {
    const nx = up[0];
    const left = S.auto_at ? Math.max(0, Math.ceil(S.auto_at - S.server_time - (Date.now() - stateAt) / 1000)) : null;
    $('#iMain').innerHTML = nx
      ? `<div class="i-label">Next up</div><div class="i-singer">${esc(nx.singer)}</div>
         <div class="i-song">${esc(nx.title)} <span class="a">· ${esc(nx.artist)}</span></div>
         ${left !== null ? `<div class="i-count">Starting in ${left}…</div>` : '<div class="i-count">Get ready! 🎤</div>'}
         ${up.length > 1 ? `<div class="i-list">${up.slice(1, 6).map(u => `<div><b>${esc(u.singer)}</b> ${esc(u.title)}</div>`).join('')}</div>` : ''}`
      : `<div class="i-label">Welcome to</div><div class="i-singer">Karaoke Night</div>
         <div class="i-song">Scan the code to sign up and pick a song.</div>`;
  }
  if (S.guest_url && S.guest_url !== lastQrUrl) {
    lastQrUrl = S.guest_url;
    $('#qr').src = `/api/qr.svg?u=${encodeURIComponent(S.guest_url)}`;
    $('#qrUrl').textContent = S.join_code ? 'Works on any phone, even without Wi-Fi'
      : S.guest_url.replace(/^https?:\/\//, '').replace(/\/$/, '');
  }
  $('#joinCode').hidden = !S.join_code;
  if (S.join_code) $('#joinCode').innerHTML = `Code: <b>${esc(S.join_code)}</b>`;
  // During a song: the next few singers, small in the corner (how many is set in the host's Settings)
  const count = S.next_count ?? 3;
  const names = [];
  for (const u of up) {
    if (!names.includes(u.singer)) names.push(u.singer);
    if (names.length >= count) break;
  }
  const corner = $('#corner');
  corner.hidden = !(cur && names.length && count > 0);
  if (!corner.hidden) {
    const html = `<div class="lbl">Up next</div>${names.map(n => `<div class="who">${esc(n)}</div>`).join('')}`;
    if (corner.innerHTML !== html) {
      corner.innerHTML = html;
      corner.classList.add('fresh');                 // brighten briefly when the line-up changes
      clearTimeout(corner._t);
      corner._t = setTimeout(() => corner.classList.remove('fresh'), 6000);
    }
  }
}
setInterval(() => { if (S && !cur && S.auto_at) renderOverlays(); }, 500);

// ------------------------------------------------------------------ main loop
let lastStatus = 0;
function frame() {
  requestAnimationFrame(frame);
  if (!cur) return;
  if (mode === 'cdg') cdg.render(audio.currentTime);
  if (mode === 'audio') {
    lyrics.update(audio.currentTime - offsetMs / 1000, audio.duration);
    if (vocals.getAttribute('src')) {
      if (!audio.paused) {
        if (Math.abs(vocals.currentTime - audio.currentTime) > 0.12) vocals.currentTime = audio.currentTime;
        if (vocals.paused) vocals.play().catch(() => {});
      } else if (!vocals.paused) vocals.pause();
    }
  }
  const now = performance.now();
  if (now - lastStatus > 1000) {
    lastStatus = now;
    let position = 0, duration = 0, paused = false;
    if (mode === 'youtube' && yt && ytReady) {
      position = yt.getCurrentTime?.() || 0; duration = yt.getDuration?.() || 0;
      paused = yt.getPlayerState?.() === YT.PlayerState.PAUSED;
    } else if (mainEl()) {
      const el = mainEl(); position = el.currentTime || 0; duration = isFinite(el.duration) ? el.duration : 0; paused = el.paused;
    }
    report('status', { position, duration, paused, needs_click: needsClick });
  }
}
requestAnimationFrame(frame);

// ------------------------------------------------------------------ window niceties
document.addEventListener('dblclick', () => {
  if (window.pywebview?.api?.toggle_fullscreen) window.pywebview.api.toggle_fullscreen();
  else if (!document.fullscreenElement) document.documentElement.requestFullscreen?.().catch(() => {});
  else document.exitFullscreen?.();
});
let idleT;
document.addEventListener('mousemove', () => {
  document.body.classList.remove('idle-cursor');
  clearTimeout(idleT); idleT = setTimeout(() => document.body.classList.add('idle-cursor'), 2500);
});
// A click anywhere also unlocks sound for later songs.
document.addEventListener('click', () => engine.resume(), { once: false });
