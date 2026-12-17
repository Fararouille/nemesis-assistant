/* NEMESIS browser frontend — vanilla JS, talks to the local FastAPI backend
   over REST + SSE (contract in assistant/server/web.py). */
'use strict';

const S = {
  online: false, state: 'idle', mic: false, learn: false, accent: '#8b5cf6',
  brain: 'offline', busy: false, stick: true, openEl: null, typingEl: null,
  welcome: null, secondary: '', settings: null, pollTimer: null, liveInit: false,
  downloading: false, nowPlaying: '',
};

const $ = (id) => document.getElementById(id);
const el = (tag, cls, text) => {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text !== undefined) n.textContent = text;
  return n;
};

const STATUS_LABELS = { idle: 'idle', listening: 'listening…', thinking: 'thinking…', speaking: 'speaking…' };
const BRAIN_LABELS = { online: 'brain: online', offline: 'brain: offline', downloading: 'model downloading…', off: 'brain: off — commands only', starting: 'starting brain…' };

async function api(path, opts) {
  const res = await fetch(path, Object.assign({ headers: { 'Content-Type': 'application/json' } }, opts));
  if (!res.ok) throw new Error('HTTP ' + res.status);
  return res.json();
}
const nowIso = () => new Date().toISOString();

function hexToRgb(hex) {
  let h = String(hex || '#8b5cf6').replace('#', '');
  if (h.length === 3) h = h.split('').map((c) => c + c).join('');
  return [parseInt(h.slice(0, 2), 16), parseInt(h.slice(2, 4), 16), parseInt(h.slice(4, 6), 16)];
}
function mixHex(a, b, t) {
  const A = hexToRgb(a), B = hexToRgb(b);
  return '#' + [0, 1, 2].map((i) => Math.round(A[i] + (B[i] - A[i]) * t))
    .map((v) => v.toString(16).padStart(2, '0')).join('');
}
function lerpColor(a, b, t) {
  const A = hexToRgb(a), B = hexToRgb(b);
  return 'rgb(' + [0, 1, 2].map((i) => Math.round(A[i] + (B[i] - A[i]) * t)).join(',') + ')';
}

const orbEl = $('orb'), statusDot = $('status-dot'), statusText = $('status-text'),
      statusSub = $('status-sub'), learnDot = $('learn-dot'), orbWrap = $('orb-wrap'),
      chat = $('chat'), chipsEl = $('chips'), input = $('input'),
      btnMic = $('btn-mic'), btnSend = $('btn-send'), toasts = $('toasts'),
      drawer = $('drawer'), backdrop = $('drawer-backdrop'),
      appsEl = $('apps'), appsGrid = $('apps-grid'),
      musicPanel = $('music-panel'), musicTitle = $('music-title'),
      downloadRow = $('download-row'), downloadBar = $('download-bar'),
      downloadStatus = $('download-status'),
      downloadsEl = $('downloads'), dlInput = $('dl-input'),
      dlModeMusic = $('dl-mode-music'), dlModeVideo = $('dl-mode-video'),
      dlAdd = $('dl-add'), dlList = $('dl-list'), dlEmpty = $('dl-empty'),
      dlCount = $('dl-count'), dlClear = $('dl-clear'),
      btnSettings = $('btn-settings'), btnClear = $('btn-clear'), btnDrawerClose = $('btn-drawer-close'),
      animePanel = $('anime-panel'), animeQ = $('anime-q'), animeSearchBtn = $('anime-search-btn'),
      animeResults = $('anime-results'), animeBrowse = $('anime-browse'), animePoster = $('anime-poster'),
      animeReco = $('anime-recommended'), animeRecoRow = $('anime-reco-row'),
      animeContinue = $('anime-continue'), animeContinueRow = $('anime-continue-row'),
      animeMylist = $('anime-mylist'), animeMylistRow = $('anime-mylist-row'),
      animeName = $('anime-name'), animeSeasons = $('anime-seasons'), animeEps = $('anime-eps'),
      animeSource = $('anime-source'),
      animePlayer = $('anime-player'), animeVideo = $('anime-video'), animeNow = $('anime-now'),
      animeMirror = $('anime-mirror'), animeClose = $('anime-close'),
      animeFsBtn = $('anime-fs-btn'), animeMini = $('anime-mini'), animeMiniVideo = $('anime-mini-video'),
      animeMiniTitle = $('anime-mini-title'), animeMiniExpand = $('anime-mini-expand'), animeMiniClose = $('anime-mini-close'),
      animeMiniPlay = $('anime-mini-play'), animeMiniSeek = $('anime-mini-seek'), animeMiniMute = $('anime-mini-mute'),
      animeInstall = $('anime-install'), animeDl = $('anime-dl'),
      animeWatch = $('anime-watch'),
      animeDlStatus = $('anime-dl-status'), animeDlBar = $('anime-dl-bar'),
      animeDlCancel = $('anime-dl-cancel'),
      enPicker = $('en-picker'), enPickerList = $('en-picker-list'), enPickerCancel = $('en-picker-cancel'),
      moviesPanel = $('movies-panel'), moviesQ = $('movies-q'), moviesSearchBtn = $('movies-search-btn'),
      moviesTabs = $('movies-tabs'), moviesHome = $('movies-home'), moviesTrending = $('movies-trending'),
      moviesResults = $('movies-results'), moviesBrowse = $('movies-browse'), moviesPoster = $('movies-poster'),
      moviesName = $('movies-name'), moviesSeasons = $('movies-seasons'), moviesPlayBtn = $('movies-play'),
      moviesWatch = $('movies-watch'), moviesEps = $('movies-eps'), moviesPlayer = $('movies-player'),
      moviesVideo = $('movies-video'), moviesNow = $('movies-now'), moviesClose = $('movies-close'),
      moviesFsBtn = $('movies-fs-btn'), moviesMini = $('movies-mini'), moviesMiniVideo = $('movies-mini-video'),
      moviesMiniTitle = $('movies-mini-title'), moviesMiniExpand = $('movies-mini-expand'), moviesMiniClose = $('movies-mini-close'),
      moviesMiniPlay = $('movies-mini-play'), moviesMiniSeek = $('movies-mini-seek'), moviesMiniMute = $('movies-mini-mute'),
      plPanel = $('playlist-panel'), plClose = $('pl-close'),
      plUrl = $('pl-url'), plScan = $('pl-scan'),
      plResults = $('pl-results'), plName = $('pl-name'),
      plOwner = $('pl-owner'), plCount = $('pl-count'),
      plInstallAll = $('pl-install-all'), plList = $('pl-list'),
      plDl = $('pl-dl'), plDlStatus = $('pl-dl-status'),
      plDlBar = $('pl-dl-bar'), plDlCancel = $('pl-dl-cancel'),
      dealsPanel = $('deals-panel'), dealsQ = $('deals-q'), dealsSearchBtn = $('deals-search-btn'),
      dealsTabs = $('deals-tabs'), dealsGrid = $('deals-grid'), dealsClose = $('deals-close'),
      dealsMarket = $('deals-market');

/* ------------------------------------------------------- accent */
function setAccent(hex) {
  S.accent = (hex && hex.startsWith('#')) ? hex : '#8b5cf6';
  const root = document.documentElement.style;
  root.setProperty('--accent', S.accent);
  root.setProperty('--accent-dark', mixHex(S.accent, '#000000', 0.35));
  root.setProperty('--accent-glow', mixHex(S.accent, '#ffffff', 0.25));
  refreshOrbColors();
}

/* ------------------------------------------------------- orb canvas */
const orb = { ctx: null, size: 140, dpr: 1, t: 0, last: 0, hue: 0, learnAngle: 0, spin: 0,
  rings: [], ringTimer: 0, barTimer: 0, barH: [0.35, 0.55, 0.4, 0.7, 0.5, 0.3], barT: null, colors: null };

function resizeOrb() {
  orb.dpr = window.devicePixelRatio || 1;
  orb.size = orbEl.clientWidth || 140;
  orbEl.width = Math.round(orb.size * orb.dpr);
  orbEl.height = Math.round(orb.size * orb.dpr);
  orb.ctx = orbEl.getContext('2d');
}
function refreshOrbColors() {
  const cs = getComputedStyle(document.documentElement);
  orb.colors = { accent: S.accent, accent2: cs.getPropertyValue('--accent2').trim() || '#22d3ee',
    accentGlow: cs.getPropertyValue('--accent-glow').trim() || '#a78bfa', danger: '#f43f5e',
    bg: cs.getPropertyValue('--bg').trim() || '#0b0812' };
}

function drawOrb() {
  const c = orb.ctx, C = orb.colors, st = S.state, { size, dpr } = orb;
  c.setTransform(dpr, 0, 0, dpr, 0, 0);
  c.clearRect(0, 0, size, size);
  const cx = size / 2, cy = size / 2, r = size / 2 * 0.92;
  const per = { listening: 7, thinking: 3, speaking: 5.5 }[st] || 2.5;
  const amp = st === 'listening' ? 0.07 : (st === 'thinking' ? 0.04 : 0.05);
  const scale = 1 + amp * Math.sin(orb.t * per);
  const glow = (t) => lerpColor(C.accent, '#FFFFFF', t);
  const core = lerpColor(glow(0.25), C.accent2, orb.hue);
  const oval = (rad, color) => {
    const rr = r * scale * rad;
    c.beginPath(); c.arc(cx, cy, rr, 0, Math.PI * 2); c.fillStyle = color; c.fill();
  };
  if (S.learn) { // rotating red halo (learn mode, matches Qt)
    const hr = r * 0.82 * scale, a = orb.learnAngle * Math.PI / 180;
    c.lineWidth = 2;
    c.beginPath(); c.arc(cx, cy, hr, 0, Math.PI * 2);
    c.strokeStyle = lerpColor(C.danger, C.bg, 0.25); c.stroke();
    c.beginPath(); c.arc(cx, cy, hr, a, a + 110 * Math.PI / 180);
    c.strokeStyle = lerpColor(C.danger, C.bg, 0.45); c.stroke();
  }
  oval(1.18, lerpColor(glow(0), C.bg, 0.84)); // outer halo
  const rr = r * 1.06 * scale; // containment ring
  c.lineWidth = 1;
  c.beginPath(); c.arc(cx, cy, rr, 0, Math.PI * 2);
  c.strokeStyle = lerpColor(C.accent, C.bg, 0.5); c.stroke();
  c.shadowColor = core; c.shadowBlur = 22;
  oval(1.0, lerpColor(glow(0), C.bg, 0.5));
  oval(0.72, lerpColor(glow(0.12), C.bg, 0.2));
  c.shadowBlur = 0;
  oval(0.46, core);
  const ir = r * 0.26 * scale;
  c.beginPath(); c.arc(cx, cy, ir, 0, Math.PI * 2);
  c.fillStyle = lerpColor(core, '#FFFFFF', 0.4); c.fill();
  if (st === 'listening') {
    for (const ring of orb.rings) {
      const k = ring.age / 1.7;
      if (k < 1) {
        c.lineWidth = 2;
        c.beginPath(); c.arc(cx, cy, r * (0.45 + k * 0.85) * scale, 0, Math.PI * 2);
        c.strokeStyle = lerpColor(C.accentGlow, C.bg, k * 0.9); c.stroke();
      }
    }
  } else if (st === 'thinking') {
    const br = r * 0.66 * scale;
    c.lineWidth = 3;
    c.strokeStyle = lerpColor(glow(0.15), C.bg, 0.1);
    for (const off of [0, 180]) {
      const a = (orb.spin + off) * Math.PI / 180;
      c.beginPath(); c.arc(cx, cy, br, a, a + 72 * Math.PI / 180); c.stroke();
    }
  } else if (st === 'speaking') {
    const bw = r * 0.10;
    for (let i = 0; i < 6; i++) {
      const bx = cx + (i - 2.5) * r * 0.24, bh = orb.barH[i] * r * 1.1;
      c.beginPath();
      if (c.roundRect) c.roundRect(bx - bw, cy - bh, bw * 2, bh * 2, bw * 0.9);
      else c.rect(bx - bw, cy - bh, bw * 2, bh * 2);
      c.fillStyle = lerpColor(C.accent, C.accent2, i / 5); c.fill();
    }
  }
}

function orbTick(now) {
  requestAnimationFrame(orbTick);
  const dt = Math.min((now - orb.last) / 1000, 0.2);
  orb.last = now; orb.t = now / 1000;
  const st = S.state;
  if (S.learn) orb.learnAngle = (orb.learnAngle + 55 * dt) % 360;
  if (st === 'listening') {
    orb.ringTimer += dt;
    if (orb.ringTimer >= 0.85) { orb.ringTimer = 0; orb.rings.push({ age: 0 }); }
    for (const ring of orb.rings) ring.age += dt;
    orb.rings = orb.rings.filter((ring) => ring.age <= 1.7);
  } else if (st === 'thinking') {
    orb.spin = (orb.spin + 120 * dt) % 360;
  } else if (st === 'speaking') {
    orb.barTimer += dt;
    if (orb.barTimer >= 0.12) {
      orb.barTimer = 0;
      orb.barT = orb.barH.map(() => 0.15 + Math.random() * 0.85);
    }
    for (let i = 0; i < 6; i++) orb.barH[i] = Math.max(0.08, orb.barH[i] + (orb.barT[i] - orb.barH[i]) * 0.2);
  }
  orb.hue += ((st === 'listening' ? 1 : 0) - orb.hue) * Math.min(1, dt * 4);
  drawOrb();
}

/* ------------------------------------------------------- status */
function setState(st) {
  if (STATUS_LABELS[st]) { S.state = st; statusText.textContent = STATUS_LABELS[st]; }
  statusDot.className = 'status-dot ' + (st || 'idle');
  if (st === 'listening') setMic(true);
}
const setStatus = (text) => { statusText.textContent = text; };
function setSecondary(text) {
  S.secondary = text || '';
  statusSub.textContent = S.secondary;
  statusSub.hidden = !S.secondary;
  statusSub.classList.toggle('reconnecting', S.secondary === 'reconnecting…');
}
const setLearn = (on) => { S.learn = !!on; learnDot.hidden = !S.learn; };
function setMic(on) {
  S.mic = !!on;
  btnMic.classList.toggle('active', S.mic);
  btnMic.setAttribute('aria-pressed', String(S.mic));
}
function setTyping(on) {
  orbWrap.classList.toggle('typing', on);
  if (on) {
    if (S.typingEl) return;
    const b = el('div', 'bubble assistant typing');
    b.appendChild(el('span', 'typing-label', 'Nemesis is thinking'));
    const d = el('span', 'dots'); d.appendChild(el('i')); d.appendChild(el('i')); d.appendChild(el('i'));
    b.appendChild(d);
    chat.appendChild(b);
    S.typingEl = b;
    scrollChat(true);
  } else if (S.typingEl) {
    S.typingEl.remove();
    S.typingEl = null;
  }
}
function applyState(st) {
  setState(st.state);
  setMic(st.mic === true);
  setLearn(st.learn === true);
  if (st.accent) setAccent(st.accent);
  if (st.brain) {
    S.brain = st.brain;
    if (!S.secondary) setSecondary(BRAIN_LABELS[st.brain] || '');
  }
  updateNowPlaying(st.music || '');
  if (st.download) updateDownload(st.download);
}

/* ------------------------------------------------------- music / downloads */
function updateNowPlaying(title) {
  if (!musicPanel || !musicTitle) return;
  S.nowPlaying = (title && String(title).trim()) ? String(title).trim() : '';
  if (S.nowPlaying) {
    musicTitle.textContent = S.nowPlaying;
    musicPanel.hidden = false;
  } else if (!S.downloading) {
    musicPanel.hidden = true;
  }
}

function updateDownload(d) {
  if (!downloadRow || !downloadBar || !downloadStatus) return;
  const active = d.active === true || (d.status === 'starting' || d.status === 'downloading' || d.status === 'processing' || d.status === 'Converting…' || d.status === 'Downloading…');
  if (!d || !active) {
    S.downloading = false;
    downloadRow.hidden = true;
    downloadBar.style.width = '0%';
    updateNowPlaying(S.nowPlaying);
    return;
  }
  S.downloading = true;
  downloadRow.hidden = false;
  downloadStatus.textContent = (d.filename || d.query || '') + ' — ' + d.status;
  const pct = (typeof d.percent === 'number' && isFinite(d.percent)) ? d.percent : 0;
  downloadBar.style.width = Math.max(0, Math.min(100, pct)) + '%';
  downloadBar.setAttribute('aria-valuenow', String(pct));
}

/* ------------------------------------------------------- downloads queue */
let DL_MODE = 'music';
const DL_STATUS_LABELS = { queued: 'queued', downloading: 'downloading', processing: 'converting', finished: 'done', cancelled: 'cancelled', error: 'error' };

function fmtSpeed(bps) {
  if (typeof bps !== 'number' || !isFinite(bps) || bps <= 0) return '';
  if (bps >= 1e9) return (bps / 1e9).toFixed(1) + ' GB/s';
  if (bps >= 1e6) return (bps / 1e6).toFixed(1) + ' MB/s';
  if (bps >= 1e3) return (bps / 1e3).toFixed(1) + ' kB/s';
  return bps.toFixed(0) + ' B/s';
}

function fmtEta(s) {
  if (typeof s !== 'number' || !isFinite(s) || s < 0) return '';
  s = Math.round(s);
  if (s < 60) return s + 's left';
  return Math.floor(s / 60) + 'm ' + (s % 60) + 's left';
}

function fmtDuration(sec) {
  var s = Math.round(sec || 0);
  return Math.floor(s / 60) + ':' + String(s % 60).padStart(2, '0');
}

function setDlMode(mode) {
  DL_MODE = mode;
  const on = mode === 'music' ? dlModeMusic : dlModeVideo;
  const off = mode === 'music' ? dlModeVideo : dlModeMusic;
  on.classList.add('active'); on.setAttribute('aria-pressed', 'true');
  off.classList.remove('active'); off.setAttribute('aria-pressed', 'false');
}
dlModeMusic.addEventListener('click', () => setDlMode('music'));
dlModeVideo.addEventListener('click', () => setDlMode('video'));

function renderDownloads(items) {
  if (!downloadsEl || !dlList) return;
  const list = Array.isArray(items) ? items : [];
  dlEmpty.hidden = list.length > 0;
  dlList.textContent = '';
  for (const item of list) {
    const row = el('div', 'dl-item');
    const head = el('div', 'dl-item-head');
    const status = item.status || 'queued';
    head.appendChild(el('span', 'dl-status ' + status, DL_STATUS_LABELS[status] || status));
    const title = el('span', 'dl-title', String(item.title || item.url || ''));
    title.title = String(item.title || item.url || '');
    head.appendChild(title);
    if (['queued', 'downloading', 'processing'].includes(status)) {
      const cancel = el('button', 'dl-cancel');
      cancel.type = 'button'; cancel.title = 'Cancel download';
      cancel.setAttribute('aria-label', 'Cancel download');
      cancel.dataset.id = String(item.id != null ? item.id : '');
      cancel.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><line x1="18" y1="6" x2="6" y2="18"></line><line x1="6" y1="6" x2="18" y2="18"></line></svg>';
      cancel.addEventListener('click', async () => {
        try {
          await api('/api/downloads/' + encodeURIComponent(cancel.dataset.id) + '/cancel', { method: 'POST' });
          refreshDownloads();
        } catch (e) {
          toast('Could not cancel', 'The backend could not cancel this download.');
        }
      });
      head.appendChild(cancel);
    }
    row.appendChild(head);
    if ((status === 'downloading' || status === 'processing') && typeof item.percent === 'number') {
      const pct = Math.max(0, Math.min(100, item.percent));
      const barWrap = el('div', 'dl-bar-wrap');
      const bar = el('div', 'dl-bar');
      bar.style.width = pct + '%';
      barWrap.appendChild(bar);
      row.appendChild(barWrap);
      const meta = el('div', 'dl-meta');
      const parts = [];
      parts.push(Math.round(pct) + '%');
      if (item.speed) parts.push(fmtSpeed(item.speed));
      if (item.eta) parts.push(fmtEta(item.eta));
      meta.textContent = parts.join(' · ');
      row.appendChild(meta);
    } else if (status === 'error' && item.error) {
      row.appendChild(el('div', 'dl-error', String(item.error)));
    } else if (status === 'finished' && Array.isArray(item.files)) {
      row.appendChild(el('div', 'dl-meta', item.files.length + ' file(s) saved'));
    }
    dlList.appendChild(row);
  }
  dlCount.textContent = list.length + ' in queue';
  dlClear.disabled = !list.some((i) => ['finished', 'cancelled', 'error'].includes(i.status));
}

async function initDownloads() {
  try {
    const res = await api('/api/downloads');
    renderDownloads(res.items);
    downloadsEl.hidden = false;
  } catch (e) { /* offline — hidden until reconnect */ }
}

async function refreshDownloads() {
  try {
    const res = await api('/api/downloads');
    renderDownloads(res.items);
  } catch (e) { /* offline */ }
}

dlAdd.addEventListener('click', addToQueue);
dlInput.addEventListener('keydown', (e) => { if (e.key === 'Enter') addToQueue(); });

async function addToQueue() {
  const url = dlInput.value.trim();
  if (!/^https?:\/\/\S+/i.test(url)) {
    toast('Invalid link', 'Paste a full http(s) media link.');
    return;
  }
  dlAdd.disabled = true;
  try {
    const res = await api('/api/downloads', { method: 'POST', body: JSON.stringify({ url, mode: DL_MODE }) });
    dlInput.value = '';
    refreshDownloads();
  } catch (e) {
    toast('Could not add', 'The backend could not add this link to the queue.');
  } finally {
    dlAdd.disabled = false;
  }
}

dlClear.addEventListener('click', async () => {
  try {
    await api('/api/downloads/clear', { method: 'POST' });
    refreshDownloads();
  } catch (e) {
    toast('Could not clear', 'The backend could not clear finished downloads.');
  }
});

/* ------------------------------------------------------- anime app */
const AN = { path: null, season: null, lang: null, total: 0, episode: 0, hosts: [], hls: null, dlBusy: false, dlSeen: {}, dlActiveSeen: {}, source: 'anime-sama', subTrack: null };
const anKey = 'nemesis.anime';
const mvKey = 'nemesis.movies';
const mvViewKey = 'nemesis.movies.view';
const PL = { tracks: [], dlBusy: false, dlSeen: {}, dlActiveSeen: {} };
const MV = { type: 'movie', id: 0, title: '', poster: '', season: 0, episode: 0, seasons: [], total: 0, hls: null, subTrack: null };
const hostOf = (u) => { try { return new URL(u).hostname.replace(/^www\./, ''); } catch (e) { return ''; } };

function animeStreamUrl(stream) {
  const ep = stream.via === 'youtube' ? '/api/anime/hls' : '/api/anime/stream';
  let u = ep + '?u=' + encodeURIComponent(stream.url);
  if (stream.audio_url) u += '&a=' + encodeURIComponent(stream.audio_url);
  const ref = stream.headers && stream.headers.Referer;
  return ref ? u + '&r=' + encodeURIComponent(ref) : u;
}

/* — full-page app panels (Anime / Playlists): one view at a time — —— */
function showAppPage() {
  orbWrap.style.display = 'none';
  chipsEl.style.display = 'none';
  chat.style.display = 'none';
  musicPanel.hidden = true;
  animePanel.hidden = true;
  moviesPanel.hidden = true;
  plPanel.hidden = true;
  dealsPanel.hidden = true;
  animePlayer.hidden = true;
  moviesPlayer.hidden = true;
}

function backToChat() {
  const wasPlaying = moviesPlayer && !moviesPlayer.hidden &&
    moviesVideo && !moviesVideo.paused && moviesVideo.src;
  const animeWasPlaying = animePlayer && !animePlayer.hidden &&
    animeVideo && !animeVideo.paused && animeVideo.src;
  animePanel.hidden = true;
  plPanel.hidden = true;
  moviesPanel.hidden = true;
  dealsPanel.hidden = true;
  animePlayer.hidden = true;
  moviesPlayer.hidden = true;
  orbWrap.style.display = '';
  chipsEl.style.display = '';
  chat.style.display = '';
  if (S.nowPlaying || S.downloading) musicPanel.hidden = false;
  if (wasPlaying) showMoviesMini();
  if (animeWasPlaying) showAnimeMini();
}

function showAnimePanel() {
  showAppPage();
  if (animeMini && !animeMini.hidden && animeMiniVideo && animeMiniVideo.src) {
    expandAnimeMini();
  }
  animePanel.hidden = false;
  animeReco.hidden = false;
  if (AN.episode) animePlayer.hidden = false;
  loadContinue();
  loadMylist();
  loadAnimeRecommended();
}

async function loadAnimeRecommended() {
  if (animeReco.dataset.loaded === '1') return;
  animeRecoRow.textContent = '';
  animeRecoRow.appendChild(el('div', 'dl-empty', 'Loading…'));
  try {
    const res = await api('/api/anime/recommend?limit=24');
    renderAnimeRecommended(res.results || []);
    animeReco.dataset.loaded = '1';
  } catch (e) {
    animeRecoRow.textContent = '';
    animeRecoRow.appendChild(el('div', 'dl-empty', 'Could not load recommendations.'));
  }
}

function renderAnimeRecommended(results) {
  animeRecoRow.textContent = '';
  if (!Array.isArray(results) || !results.length) {
    animeRecoRow.appendChild(el('div', 'dl-empty', 'No recommendations right now.'));
    return;
  }
  for (const r of results) {
    const card = el('button', 'anime-card');
    card.type = 'button';
    const img = el('img', 'anime-thumb');
    img.loading = 'lazy';
    img.src = r.poster || '';
    img.alt = '';
    card.appendChild(img);
    card.appendChild(el('span', 'anime-card-name', r.title || r.path || ''));
    card.addEventListener('click', () => openAnime(r));
    animeRecoRow.appendChild(card);
  }
}

function fmtDuration(sec) {
  const s = Math.max(0, Math.round(sec || 0));
  const m = Math.floor(s / 60), r = s % 60;
  return m + ':' + String(r).padStart(2, '0');
}

function renderContinueRow(row, container) {
  const card = el('button', 'anime-card');
  card.type = 'button';
  const img = el('img', 'anime-thumb');
  img.loading = 'lazy';
  img.src = row.poster || '';
  img.alt = '';
  card.appendChild(img);
  const name = el('span', 'anime-card-name', row.title || row.key || '');
  card.appendChild(name);
  let sub = '';
  for (const [sname, eps] of Object.entries(row.seasons || {})) {
    const done = Array.isArray(eps) ? eps.length : 0;
    let total = 0;
    if (Array.isArray(eps)) {
      for (const e of eps) total = Math.max(total, e.ep || 0);
    }
    const label = String(sname).replace('saison', 'S').replace('film', 'Film').replace('oav', 'OAV').replace('special', 'Special');
    sub += (sub ? ' · ' : '') + label + ': ' + done + '/' + total + ' ✓';
  }
  if (sub) card.appendChild(el('span', 'anime-card-sub', sub));
  card.addEventListener('click', () => openAnime({ path: row.key, title: row.title, poster: row.poster }));
  container.appendChild(card);
}

function renderMylistCard(item, container) {
  const card = el('button', 'anime-card');
  card.type = 'button';
  const img = el('img', 'anime-thumb');
  img.loading = 'lazy';
  img.src = item.poster || '';
  img.alt = '';
  card.appendChild(img);
  card.appendChild(el('span', 'anime-card-name', item.title || item.key || ''));
  card.appendChild(el('span', 'anime-card-rm', '✕'));
  card.addEventListener('click', (ev) => {
    if (ev.target && ev.target.classList.contains('anime-card-rm')) {
      ev.stopPropagation();
      api('/api/anime/watchlist/remove', { method: 'POST', body: JSON.stringify({ path: item.key }) })
        .catch(() => {})
        .finally(() => loadMylist());
      return;
    }
    openAnime({ path: item.key, title: item.title, poster: item.poster });
  });
  container.appendChild(card);
}

async function loadContinue() {
  try {
    const res = await api('/api/anime/continue');
    const rows = res.rows || [];
    animeContinue.hidden = !rows.length;
    animeContinueRow.textContent = '';
    for (const row of rows) renderContinueRow(row, animeContinueRow);
  } catch (e) {
    animeContinue.hidden = true;
  }
}

async function loadMylist() {
  try {
    const res = await api('/api/anime/watchlist');
    const items = res.items || [];
    animeMylist.hidden = !items.length;
    animeMylistRow.textContent = '';
    for (const item of items) renderMylistCard(item, animeMylistRow);
  } catch (e) {
    animeMylist.hidden = true;
  }
}

function hideAnimePanel() { backToChat(); }
animeClose.addEventListener('click', hideAnimePanel);

let AN_PICKER_RES = null;
if (enPickerCancel) enPickerCancel.addEventListener('click', () => {
  enPicker.hidden = true;
  const r = AN_PICKER_RES;
  AN_PICKER_RES = null;
  if (r) playAnimeStream(r.res, r.episode);
});

/* ------------------------------------------------------- movies & shows */
function showMoviesPanel() {
  showAppPage();
  if (moviesMini && !moviesMini.hidden && moviesMiniVideo && moviesMiniVideo.src) {
    expandMoviesMini();
  }
  moviesPanel.hidden = false;
  moviesHome.hidden = false;
  moviesBrowse.hidden = true;
  moviesResults.hidden = true;
  moviesPlayer.hidden = true;
  if (moviesTabs) setMoviesTabActive(MV.type);
  if (animeVideo) destroyHls();
  loadMoviesTrending();
  if (!MV.id) {
    try {
      const v = JSON.parse(localStorage.getItem(mvViewKey) || 'null');
      if (v && v.id && (v.type === 'movie' || v.type === 'tv')) {
        MV.type = v.type;
        if (moviesTabs) setMoviesTabActive(MV.type);
        openMovies(v);
      }
    } catch (e) {}
  }
}

function setMoviesTabActive(tab) {
  for (const ch of moviesTabs.querySelectorAll('.source-chip')) {
    ch.classList.toggle('active', ch.dataset.mtab === tab);
  }
}
moviesClose.addEventListener('click', backToChat);

let MV_loadedTab = '';
async function loadMoviesTrending() {
  const tab = MV.type;
  if (MV_loadedTab === tab && moviesTrending.children.length) return;
  moviesTrending.textContent = '';
  moviesTrending.appendChild(el('div', 'dl-empty', 'Loading…'));
  try {
    const res = await api('/api/movies/trending?media_type=' + tab + '&limit=20');
    renderMoviesResults(res.results || [], moviesTrending, false);
    MV_loadedTab = tab;
  } catch (e) {
    moviesTrending.textContent = '';
    const msg = (e && e.message === 'HTTP 502')
      ? 'No TMDB key yet — add one in Settings → Movies & Shows.'
      : 'Could not load trending movies.';
    moviesTrending.appendChild(el('div', 'dl-empty', msg));
  }
}

function renderMoviesResults(results, container, isSearch) {
  container.textContent = '';
  if (!Array.isArray(results) || !results.length) {
    container.appendChild(el('div', 'dl-empty', 'Nothing found.'));
    return;
  }
  for (const r of results) {
    const card = el('button', 'anime-card');
    card.type = 'button';
    const img = el('img', 'anime-thumb');
    img.loading = 'lazy';
    img.src = r.poster || '';
    img.alt = '';
    card.appendChild(img);
    const name = el('span', 'anime-card-name', r.title || '');
    card.appendChild(name);
    card.appendChild(el('span', 'anime-card-sub', (r.type || '') + (r.year ? ' · ' + r.year : '')));
    card.addEventListener('click', () => openMovies(r));
    container.appendChild(card);
  }
}

async function moviesSearch() {
  const q = moviesQ.value.trim();
  if (!q) return;
  moviesSearchBtn.disabled = true;
  moviesHome.hidden = true;
  moviesBrowse.hidden = true;
  moviesPlayer.hidden = true;
  moviesResults.hidden = false;
  try {
    const res = await api('/api/movies/search?q=' + encodeURIComponent(q) + '&media_type=' + MV.type);
    renderMoviesResults(res.results || [], moviesResults, true);
  } catch (e) {
    moviesResults.textContent = '';
    moviesResults.appendChild(el('div', 'dl-empty', 'Search failed — is your TMDB key set?'));
  } finally {
    moviesSearchBtn.disabled = false;
  }
}
moviesSearchBtn.addEventListener('click', moviesSearch);
moviesQ.addEventListener('keydown', (e) => { if (e.key === 'Enter') moviesSearch(); });

if (moviesTabs) moviesTabs.addEventListener('click', (ev) => {
  const t = ev.target.closest('.source-chip');
  if (!t || t.dataset.mtab === MV.type) return;
  MV.type = t.dataset.mtab === 'tv' ? 'tv' : 'movie';
  setMoviesTabActive(MV.type);
  MV_loadedTab = '';
  moviesHome.hidden = false;
  moviesResults.hidden = true;
  moviesBrowse.hidden = true;
  moviesPlayer.hidden = true;
  loadMoviesTrending();
});

async function openMovies(r) {
  try {
    const res = await api('/api/movies/seasons?media_type=' + (r.type || 'tv') + '&tmdb_id=' + r.id);
    renderMoviesBrowse(res.item, r);
  } catch (e) {
    toast('Load failed', 'Could not load this title from TMDB.');
  }
}

function renderMoviesBrowse(item, r) {
  moviesHome.hidden = true;
  moviesResults.hidden = true;
  moviesPlayer.hidden = true;
  moviesBrowse.hidden = false;
  MV.type = item.type || r.type || 'movie';
  MV.id = item.id || r.id;
  MV.title = item.title || r.title || '';
  MV.poster = item.poster || r.poster || '';
  moviesPoster.src = MV.poster;
  moviesName.textContent = MV.title;
  const seasons = Array.isArray(item.seasons) ? item.seasons : [];
  MV.seasons = seasons;
  MV.total = 0;
  MV.episode = 0;
  moviesSeasons.textContent = '';
  if (MV.type === 'tv' && seasons.length) {
    MV.season = seasons[0].season_number || 1;
    sortTVSeasons(seasons);
    for (const s of seasons) {
      const b = el('button', 'season-chip', s.name || ('S' + s.season_number));
      b.type = 'button';
      if (s.season_number === MV.season) b.classList.add('active');
      b.addEventListener('click', () => {
        MV.season = s.season_number;
        renderMoviesSeason();
      });
      moviesSeasons.appendChild(b);
    }
  }

  renderMoviesSeason();
  try {
    localStorage.setItem(mvViewKey, JSON.stringify({ type: MV.type, id: MV.id, title: MV.title }));
  } catch (e) {}
}

function sortTVSeasons(seasons) {
  seasons.sort((a, b) => (a.season_number || 0) - (b.season_number || 0));
}

function renderMoviesSeason() {
  moviesEps.textContent = '';
  if (MV.type === 'movie') {
    const pill = el('button', 'ep-chip movie-pill', '▶ Play movie');
    pill.type = 'button';
    pill.addEventListener('click', () => moviesPlay(1));
    moviesEps.appendChild(pill);
    return;
  }
  const season = MV.seasons.find((s) => s.season_number === MV.season);
  const eps = season && Array.isArray(season.episodes) ? season.episodes : [];
  MV.total = eps.length;
  if (!eps.length) {
    moviesEps.appendChild(el('div', 'dl-empty', 'No episodes for this season.'));
    return;
  }
  for (const e of eps) {
    const b = el('button', 'ep-chip', String(e.ep));
    b.type = 'button';
    if (e.ep === MV.episode) b.classList.add('active');
    b.title = e.title || ('Episode ' + e.ep);
    b.addEventListener('click', () => moviesPlay(e.ep));
    moviesEps.appendChild(b);
  }
}

async function moviesPlay(episode) {
  registerMoviesMedia();
  MV.episode = episode;
  moviesPlayer.hidden = false;
  moviesNow.textContent = MV.title + ' · ' + (MV.type === 'movie' ? 'movie' : 'ep ' + episode) + ' — resolving…';
  try {
    const res = await api('/api/movies/play', { method: 'POST', body: JSON.stringify({
      type: MV.type, id: MV.id, season: MV.season || 1, episode }) });
    startMoviesStream(res, episode);
  } catch (e) {
    moviesNow.textContent = 'Could not resolve a playable stream for this.';
  }
}

if (moviesPlayBtn) moviesPlayBtn.addEventListener('click', () => moviesPlay(MV.episode || 1));
if (moviesWatch) moviesWatch.addEventListener('click', () => moviesPlay((MV.episode || 0) + 1));

function destroyMoviesHls() {
  if (MV.hls) { try { MV.hls.destroy(); } catch (e2) {} MV.hls = null; }
  moviesVideo.removeAttribute('src');
  try { moviesVideo.load(); } catch (e2) {}
}

function startMoviesStream(res, episode) {
  const stream = res.stream || {};
  if (!stream.url) {
    moviesNow.textContent = 'No playable stream found.';
    return;
  }
  destroyMoviesHls();
  setMoviesSubs(res.subs_token || null);
  moviesNow.textContent = (res.title || MV.title) + ' · ' + (MV.type === 'movie' ? 'movie' : 'ep ' + episode) + (stream.via ? ' (' + stream.via + ')' : '');
  setVideoNowPlaying(moviesNow.textContent);
  // YouTube-via streams always produce HLS through the proxy even when the raw
  // URL lacks ".m3u8" — must use Hls.js for them, never native playback.
  const isHls = stream.via === 'youtube' || /\.m3u8(\?|$)/i.test(stream.url);
  const src = stream.via === 'youtube'
    ? '/api/anime/hls?u=' + encodeURIComponent(stream.url) + (stream.audio_url ? '&a=' + encodeURIComponent(stream.audio_url) : '')
    : '/api/anime/stream?u=' + encodeURIComponent(stream.url);
  if (isHls && window.Hls && Hls.isSupported()) {
    MV.hls = new Hls();
    MV.hls.loadSource(src);
    MV.hls.attachMedia(moviesVideo);
    MV.hls.on(Hls.Events.MANIFEST_PARSED, () => { if (moviesVideo.paused) autoplayVideo(moviesVideo); });
    MV.hls.on(Hls.Events.ERROR, (evt, data) => {
      if (data && data.fatal) { moviesNow.textContent = 'Stream error.'; destroyMoviesHls(); }
    });
  } else {
    moviesVideo.src = src;
    autoplayVideo(moviesVideo);
  }
}

// MANIFEST_PARSED fires after the user's click, so Chrome's autoplay policy can
// reject play() and leave the video black — fall back to muted, unmute on touch.
function autoplayVideo(vid) {
  vid.play().catch((err) => {
    if (!err || err.name !== 'NotAllowedError') return;
    vid.muted = true;
    vid.play().catch(() => {});
    const unmute = () => {
      vid.muted = false;
      vid.removeEventListener('click', unmute);
      vid.removeEventListener('keydown', unmute);
      vid.removeEventListener('touchstart', unmute);
    };
    vid.addEventListener('click', unmute);
    vid.addEventListener('keydown', unmute);
    vid.addEventListener('touchstart', unmute);
  });
}

function setMoviesSubs(token) {
  if (token && MV.subTrack && MV.subTrack.getAttribute('data-token') === token) return;
  if (MV.subTrack) { MV.subTrack.remove(); MV.subTrack = null; }
  if (!token) return;
  const tr = document.createElement('track');
  tr.kind = 'subtitles'; tr.label = 'English'; tr.srclang = 'en';
  tr.src = '/api/anime/subs?token=' + encodeURIComponent(token);
  tr.setAttribute('data-token', token);
  moviesVideo.appendChild(tr);
  MV.subTrack = tr;
}

let _moviesSaveAt = 0;
function moviesSaveState() {
  try {
    localStorage.setItem(mvKey, JSON.stringify({
      type: MV.type, id: MV.id, title: MV.title, season: MV.season,
      episode: MV.episode, t: moviesVideo.currentTime || 0 }));
  } catch (e) {}
}

function registerMoviesMedia() {
  moviesVideo.removeEventListener('timeupdate', moviesMediaTimer);
  moviesVideo.addEventListener('timeupdate', moviesMediaTimer);
  moviesVideo.removeEventListener('loadedmetadata', moviesResumeHandler);
  moviesVideo.addEventListener('loadedmetadata', moviesResumeHandler);
  moviesVideo.removeEventListener('ended', moviesEndedHandler);
  moviesVideo.addEventListener('ended', moviesEndedHandler);
  moviesVideo.removeEventListener('pause', moviesSaveState);
  moviesVideo.addEventListener('pause', moviesSaveState);
}
function moviesMediaTimer() {
  if (!MV.id) return;
  const now = performance.now();
  if (now - _moviesSaveAt > 8000) { _moviesSaveAt = now; moviesSaveState(); }
}
function moviesResumeHandler() {
  try {
    const s = JSON.parse(localStorage.getItem(mvKey) || 'null');
    if (s && s.type === MV.type && s.id === MV.id && s.season === (MV.season || 1) &&
        s.episode === MV.episode && s.t > 5 && s.t < (moviesVideo.duration - 10)) {
      moviesVideo.currentTime = s.t;
      moviesNow.textContent += ' · resumed at ' + fmtMin(s.t);
    }
  } catch (e) {}
}
function moviesEndedHandler() {
  try { localStorage.removeItem(mvKey); } catch (e) {}
  if (MV.type === 'tv' && MV.episode < MV.total) {
    moviesNow.textContent = 'Next episode starting…';
    moviesPlay(MV.episode + 1);
  }
}
function fmtMin(t) {
  return Math.floor(t / 60) + ':' + String(Math.floor(t % 60)).padStart(2, '0');
}

function setVideoNowPlaying(titleOrEmpty) {
  S.nowPlaying = (titleOrEmpty && String(titleOrEmpty).trim()) ? String(titleOrEmpty).trim() : '';
  if (!S.downloading) musicPanel.hidden = !S.nowPlaying;
  if (musicTitle) musicTitle.textContent = S.nowPlaying;
}

function moviesToggleFullscreen() {
  if (!moviesVideo) return;
  if (!document.fullscreenElement) {
    if (moviesVideo.requestFullscreen) {
      moviesVideo.requestFullscreen().catch(() => {});
    } else if (moviesVideo.webkitRequestFullscreen) {
      moviesVideo.webkitRequestFullscreen();
    }
  } else if (document.exitFullscreen) {
    document.exitFullscreen().catch(() => {});
  }
}
if (moviesFsBtn) moviesFsBtn.addEventListener('click', moviesToggleFullscreen);

function showMoviesMini() {
  if (!moviesMini || !moviesVideo || !moviesVideo.src) return;
  if (!moviesVideo.paused && moviesVideo.currentTime > 0) {
    try { moviesMiniVideo.currentTime = moviesVideo.currentTime; } catch (e2) {}
  }
  try { moviesMiniVideo.src = moviesVideo.src; } catch (e2) {}
  try { moviesMiniVideo.play().catch(() => {}); } catch (e2) {}
  if (moviesMiniTitle) moviesMiniTitle.textContent = moviesNow ? moviesNow.textContent : 'Playing';
  if (moviesMini) moviesMini.hidden = false;
  if (moviesPlayer) moviesPlayer.hidden = true;
}
function hideMoviesMini(clearNow) {
  if (!moviesMini) return;
  moviesMini.hidden = true;
  try { moviesMiniVideo.pause(); } catch (e2) {}
  try { moviesMiniVideo.removeAttribute('src'); } catch (e2) {}
  if (clearNow) {
    setVideoNowPlaying('');
    if (moviesVideo && !moviesVideo.paused) try { moviesVideo.pause(); } catch (e2) {}
  }
}
function expandMoviesMini() {
  hideMoviesMini();
  if (moviesPlayer) {
    moviesPlayer.hidden = false;
    if (moviesVideo && moviesMiniVideo && moviesMiniVideo.src) {
      try { moviesVideo.currentTime = moviesMiniVideo.currentTime; } catch (e2) {}
      try { moviesVideo.play().catch(() => {}); } catch (e2) {}
    }
  }
}
if (moviesMiniExpand) moviesMiniExpand.addEventListener('click', expandMoviesMini);
if (moviesMiniClose) moviesMiniClose.addEventListener('click', () => hideMoviesMini(true));
if (moviesMiniVideo) moviesMiniVideo.addEventListener('click', expandMoviesMini);

function wireMiniControls(playBtn, seekEl, muteBtn, videoEl) {
  if (!videoEl) return;
  if (playBtn) {
    playBtn.addEventListener('click', () => {
      if (videoEl.paused) videoEl.play().catch(() => {}); else videoEl.pause();
    });
  }
  if (seekEl && videoEl) {
    seekEl.addEventListener('input', () => {
      if (videoEl.duration) {
        try { videoEl.currentTime = seekEl.value / 100 * videoEl.duration; } catch (e2) {}
      }
    });
  }
  if (muteBtn) {
    muteBtn.addEventListener('click', () => { videoEl.muted = !videoEl.muted; });
  }
  function sync() {
    if (seekEl && videoEl.duration && isFinite(videoEl.duration)) {
      seekEl.max = 100;
      seekEl.value = String(videoEl.duration ? (videoEl.currentTime / videoEl.duration) * 100 : 0);
    }
    if (playBtn) playBtn.dataset.paused = videoEl.paused ? '1' : '0';
  }
  videoEl.addEventListener('timeupdate', sync);
  videoEl.addEventListener('play', sync);
  videoEl.addEventListener('pause', sync);
  sync();
}
wireMiniControls(moviesMiniPlay, moviesMiniSeek, moviesMiniMute, moviesMiniVideo);
wireMiniControls(animeMiniPlay, animeMiniSeek, animeMiniMute, animeMiniVideo);

document.addEventListener('visibilitychange', () => {
  if (document.hidden) return;
  if (moviesMini && !moviesMini.hidden && moviesMiniVideo && moviesMiniVideo.paused) {
    try { moviesMiniVideo.play().catch(() => {}); } catch (e2) {}
  }
  if (animeMini && !animeMini.hidden && animeMiniVideo && animeMiniVideo.paused) {
    try { animeMiniVideo.play().catch(() => {}); } catch (e2) {}
  }
});

function animeToggleFullscreen() {
  if (!animeVideo) return;
  if (!document.fullscreenElement) {
    if (animeVideo.requestFullscreen) {
      animeVideo.requestFullscreen().catch(() => {});
    } else if (animeVideo.webkitRequestFullscreen) {
      animeVideo.webkitRequestFullscreen();
    }
  } else if (document.exitFullscreen) {
    document.exitFullscreen().catch(() => {});
  }
}
if (animeFsBtn) animeFsBtn.addEventListener('click', animeToggleFullscreen);

function showAnimeMini() {
  if (!animeMini || !animeVideo || !animeVideo.src) return;
  if (!animeVideo.paused && animeVideo.currentTime > 0) {
    try { animeMiniVideo.currentTime = animeVideo.currentTime; } catch (e2) {}
  }
  try { animeMiniVideo.src = animeVideo.src; } catch (e2) {}
  try { animeMiniVideo.play().catch(() => {}); } catch (e2) {}
  if (animeMiniTitle) animeMiniTitle.textContent = animeNow ? animeNow.textContent : 'Playing';
  if (animeMini) animeMini.hidden = false;
  if (animePlayer) animePlayer.hidden = true;
}
function hideAnimeMini(clearNow) {
  if (!animeMini) return;
  animeMini.hidden = true;
  try { animeMiniVideo.pause(); } catch (e2) {}
  try { animeMiniVideo.removeAttribute('src'); } catch (e2) {}
  if (clearNow) {
    setVideoNowPlaying('');
    if (animeVideo && !animeVideo.paused) try { animeVideo.pause(); } catch (e2) {}
  }
}
function expandAnimeMini() {
  hideAnimeMini();
  if (animePlayer) {
    animePlayer.hidden = false;
    if (animeVideo && animeMiniVideo && animeMiniVideo.src) {
      try { animeVideo.currentTime = animeMiniVideo.currentTime; } catch (e2) {}
      try { animeVideo.play().catch(() => {}); } catch (e2) {}
    }
  }
}
if (animeMiniExpand) animeMiniExpand.addEventListener('click', expandAnimeMini);
if (animeMiniClose) animeMiniClose.addEventListener('click', () => hideAnimeMini(true));
if (animeMiniVideo) animeMiniVideo.addEventListener('click', expandAnimeMini);

function activeVideoEl() {
  if (moviesMini && !moviesMini.hidden) return moviesMiniVideo;
  if (animeMini && !animeMini.hidden) return animeMiniVideo;
  if (moviesPlayer && !moviesPlayer.hidden && moviesVideo) return moviesVideo;
  if (animePlayer && !animePlayer.hidden && animeVideo) return animeVideo;
  return null;
}
function activeFullscreenToggle() {
  if (moviesMini && !moviesMini.hidden) return null;
  if (animeMini && !animeMini.hidden) return null;
  if (moviesPlayer && !moviesPlayer.hidden) return moviesToggleFullscreen;
  if (animePlayer && !animePlayer.hidden) return animeToggleFullscreen;
  return null;
}
document.addEventListener('keydown', (e) => {
  const tag = (e.target && e.target.tagName) || '';
  if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || e.target && e.target.isContentEditable) return;
  const v = activeVideoEl();
  if (!v) return;
  const k = e.key.toLowerCase();
  if (k === ' ') { e.preventDefault(); if (v.paused) v.play().catch(() => {}); else v.pause(); }
  else if (k === 'f') { const t = activeFullscreenToggle(); if (t) t(); }
  else if (k === 'm') { v.muted = !v.muted; }
  else if (k === 'arrowright') { e.preventDefault(); if (v.duration) v.currentTime = Math.min(v.duration, v.currentTime + 10); }
  else if (k === 'arrowleft') { e.preventDefault(); if (v.duration) v.currentTime = Math.max(0, v.currentTime - 10); }
  else if (k === 'arrowup') { e.preventDefault(); if (v.duration) v.currentTime = Math.min(v.duration, v.currentTime + 60); }
  else if (k === 'arrowdown') { e.preventDefault(); if (v.duration) v.currentTime = Math.max(0, v.currentTime - 60); }
});

function renderAnimeResults(results) {
  animeBrowse.hidden = true;
  animePlayer.hidden = true;
  animeReco.hidden = true;
  animeResults.hidden = false;
  animeResults.textContent = '';
  if (!Array.isArray(results) || !results.length) {
    animeResults.appendChild(el('div', 'dl-empty', 'No anime found — try a different title.'));
    return;
  }
  for (const r of results) {
    const card = el('button', 'anime-card');
    card.type = 'button';
    const img = el('img', 'anime-thumb');
    img.loading = 'lazy';
    img.src = r.poster || '';
    img.alt = '';
    card.appendChild(img);
    card.appendChild(el('span', 'anime-card-name', r.title || r.path || ''));
    card.addEventListener('click', () => openAnime(r));
    animeResults.appendChild(card);
  }
}

async function animeSearch() {
  const q = animeQ.value.trim();
  if (!q) return;
  animeSearchBtn.disabled = true;
  try {
    const res = await api('/api/anime/search?q=' + encodeURIComponent(q));
    renderAnimeResults(res.results);
  } catch (e) {
    toast('Search failed', 'Could not reach the anime catalogue.');
  } finally {
    animeSearchBtn.disabled = false;
  }
}
animeSearchBtn.addEventListener('click', animeSearch);
animeQ.addEventListener('keydown', (e) => { if (e.key === 'Enter') animeSearch(); });

async function openAnime(r) {
  try {
    const res = await api('/api/anime/seasons?path=' + encodeURIComponent(r.path));
    renderAnimeBrowse(res.anime, r);
  } catch (e) {
    toast('Load failed', 'Could not load the seasons.');
  }
}

function renderAnimeBrowse(anime, r) {
  animeResults.hidden = true;
  animeReco.hidden = true;
  animePlayer.hidden = true;
  animeBrowse.hidden = false;
  AN.path = r.path || AN.path;
  animePoster.src = (anime.poster || r.poster || '');
  animeName.textContent = (anime.title || r.title || r.path || 'Anime');
  const seasons = Array.isArray(anime.seasons) ? anime.seasons : [];
  AN.season = seasons[0] ? seasons[0].name : 'saison1';
  AN.lang = preferredLang(seasons[0] && seasons[0].langs);
  if (AN.lastPath !== r.path) AN.source = 'anime-sama';
  AN.lastPath = r.path;
  renderAnimeSource();
  renderSeasonChips(seasons);
  loadAnimeEpisodes();
}

function preferredLang(langs) {
  const l = Array.isArray(langs) ? langs : [];
  if (l.includes('va')) return 'va';
  if (l.includes('vostfr')) return 'vostfr';
  return l[0] || 'vostfr';
}

function langLabel(lg) {
  if (lg === 'vostfr') return 'VOSTFR';
  if (lg === 'vf' || lg === 'vf1' || lg === 'vf2') return 'FR Dub';
  if (lg === 'var' || lg === 'va') return 'EN Dub';
  return String(lg).toUpperCase();
}

function renderAnimeSource() {
  if (!animeSource) return;
  for (const ch of animeSource.querySelectorAll('.source-chip')) {
    ch.classList.toggle('active', ch.dataset.source === AN.source);
  }
}

function renderSeasonChips(seasons) {
  animeSeasons.textContent = '';
  const active = seasons.find((s) => s.name === AN.season) || seasons[0];
  for (const s of seasons) {
    const b = el('button', 'season-chip',
      s.name.replace('saison', 'S').replace('film', 'Film').replace('oav', 'OAV').replace('special', 'Special'));
    b.type = 'button';
    if (s.name === AN.season) b.classList.add('active');
    b.addEventListener('click', () => {
      AN.season = s.name;
      AN.lang = preferredLang(s.langs);
      renderSeasonChips(seasons);
      loadAnimeEpisodes();
    });
    animeSeasons.appendChild(b);
  }
  for (const lg of (active ? active.langs || [] : [])) {
    const c = el('button', 'lang-chip', langLabel(lg));
    c.type = 'button';
    c.title = lg;
    if (lg === AN.lang) c.classList.add('active');
    c.addEventListener('click', () => {
      AN.lang = lg;
      renderSeasonChips(seasons);
      loadAnimeEpisodes();
    });
    animeSeasons.appendChild(c);
  }
}

async function loadAnimeEpisodes() {
  if (!AN.path) return null;
  try {
    const res = await api('/api/anime/episodes?path=' + encodeURIComponent(AN.path) +
      '&season=' + encodeURIComponent(AN.season) + '&lang=' + encodeURIComponent(AN.lang));
    const eps = res.episodes || {};
    AN.total = eps.total || 0;
    AN.hosts = [];
    for (const m of (Array.isArray(eps.mirrors) ? eps.mirrors : [])) {
      const h = m && m[0] ? hostOf(m[0]) : '';
      if (h && !AN.hosts.includes(h)) AN.hosts.push(h);
    }
    renderAnimeEps();
    return res;
  } catch (e) {
    toast('Load failed', 'Could not load the episodes.');
    return null;
  }
}

function renderAnimeEps() {
  animeEps.textContent = '';
  for (let i = 1; i <= AN.total; i++) {
    var cell = el('div', 'ep-cell');
    var b = el('button', 'ep-chip', String(i));
    b.type = 'button';
    if (i === AN.episode) b.classList.add('active');
    b.addEventListener('click', (function (idx) { return function () { animePlay(idx); }; })(i));
    cell.appendChild(b);
    var dlBtn = el('button', 'ep-dl', '⬇');
    dlBtn.type = 'button';
    dlBtn.title = 'Download episode ' + i;
    dlBtn.setAttribute('aria-label', 'Download episode ' + i);
    dlBtn.addEventListener('click', (function (idx) { return function () { animeDownload([idx]); }; })(i));
    cell.appendChild(dlBtn);
    animeEps.appendChild(cell);
  }
  animeMirror.textContent = '';
  animeMirror.appendChild(el('option', '', 'auto mirror'));
  for (var h of AN.hosts) animeMirror.appendChild(el('option', '', h));
}

async function animePlay(episode) {
  if (!AN.path) return;
  AN.episode = episode;
  animePlayer.hidden = false;
  animeNow.textContent = (animeName.textContent || AN.path) + ' · ep ' + episode + ' — resolving…';
  const prefer = animeMirror.value || null;
  try {
    const res = await api('/api/anime/play', { method: 'POST', body: JSON.stringify({
      path: AN.path, season: AN.season, lang: AN.lang, episode, mirror: prefer, source: AN.source }) });
    startAnimeStream(res, episode);
  } catch (e) {
    animeNow.textContent = 'Could not resolve a playable stream for this episode.';
  }
}

function startAnimeStream(res, episode) {
  const stream = res.stream || {};
  if (!stream.url) {
    animeNow.textContent = 'No playable stream found — try another mirror.';
    return;
  }
  const cands = Array.isArray(stream.candidates) ? stream.candidates : [];
  if (AN.source === 'youtube' && cands.length > 1 && cands[0] && !cands[0].match) {
    showEnPicker(cands, episode, res);
    return;
  }
  playAnimeStream(res, episode);
}

function showEnPicker(cands, episode, res) {
  AN_PICKER_RES = { res: res, episode: episode };
  enPickerList.textContent = '';
  const pick = (c) => {
    if (c && c.id) res.stream.source_id = c.id;
    if (c && c.title) res.stream.source_title = c.title;
    if (c && c.duration) res.stream.source_duration = c.duration;
    AN_PICKER_RES = null;
    enPicker.hidden = true;
    playAnimeStream(res, episode);
  };
  for (const c of cands.slice(0, 5)) {
    const b = el('button', 'en-picker-item');
    b.type = 'button';
    const label = (c.match ? '✓ ' : '') + (c.title || 'Untitled') +
      (c.duration ? ' · ' + fmtDuration(c.duration) : '');
    b.appendChild(el('span', 'en-picker-item-title', label));
    if (c.channel) b.appendChild(el('span', 'en-picker-item-channel', c.channel));
    b.addEventListener('click', () => pick(c));
    enPickerList.appendChild(b);
  }
  enPicker.hidden = false;
}

function playAnimeStream(res, episode) {
  const stream = res.stream || {};
  destroyHls();
  setAnimeSubs(res.subs_token || null);
  AN.episode = episode;
  animeName.textContent = res.title || animeName.textContent;
  animePoster.src = res.poster || animePoster.src;
  animeNow.textContent = (res.title || AN.path) + ' · ep ' + episode + (stream.via ? ' (' + stream.via + ')' : '');
  setVideoNowPlaying(animeNow.textContent);
  const m3u8 = /\.m3u8(\?|$)/i.test(stream.url);
  const isHls = stream.via === 'youtube' || m3u8;
  if (isHls && window.Hls && Hls.isSupported()) {
    AN.hls = new Hls();
    AN.hls.loadSource(animeStreamUrl(stream));
    AN.hls.attachMedia(animeVideo);
    AN.hls.on(Hls.Events.MANIFEST_PARSED, () => {
      if (animeVideo.paused) autoplayVideo(animeVideo);
    });
    AN.hls.on(Hls.Events.ERROR, (evt, data) => {
      if (data && data.fatal) {
        animeNow.textContent = 'Stream error — pick a different mirror.';
        destroyHls();
      }
    });
  } else {
    animeVideo.src = animeStreamUrl(stream);
    autoplayVideo(animeVideo);
  }
  saveAnimeState();
  trackAnimeProgress(episode);
}

function trackAnimeProgress(episode) {
  animeVideo.removeEventListener('timeupdate', trackAnimeProgressHandler);
  animeVideo.removeEventListener('ended', trackAnimeEndedHandler);
  AN.trackEp = episode;
  animeVideo.addEventListener('timeupdate', trackAnimeProgressHandler);
  animeVideo.addEventListener('ended', trackAnimeEndedHandler);
}

function trackAnimeProgressHandler() {
  if (!AN.path || !AN.trackEp) return;
  const t = animeVideo.currentTime, d = animeVideo.duration;
  if (t <= 5) return;
  if (d && t / d > 0.92) {
    api('/api/anime/progress', { method: 'POST', body: JSON.stringify({
      path: AN.path, title: animeName.textContent, season: AN.season,
      episode: AN.trackEp, watched: true, resume: t, duration: d }) }).catch(() => {});
    loadContinue();
  } else if (Math.floor(t) % 15 === 0) {
    api('/api/anime/progress', { method: 'POST', body: JSON.stringify({
      path: AN.path, title: animeName.textContent, season: AN.season,
      episode: AN.trackEp, watched: false, resume: t, duration: d }) }).catch(() => {});
  }
}

function trackAnimeEndedHandler() {
  if (!AN.path || !AN.trackEp) return;
  const d = animeVideo.duration || 0;
  api('/api/anime/progress', { method: 'POST', body: JSON.stringify({
    path: AN.path, title: animeName.textContent, season: AN.season,
    episode: AN.trackEp, watched: true, resume: 0, duration: d }) }).catch(() => {});
  loadContinue();
  if (AN.episode < (AN.total || 0)) {
    animeNow.textContent = 'Next episode starting…';
    animePlay(AN.episode + 1);
  }
}

function destroyHls() {
  if (AN.hls) { try { AN.hls.destroy(); } catch (e) {} AN.hls = null; }
  animeVideo.removeAttribute('src');
  try { animeVideo.load(); } catch (e) {}
}

/* ------------------------------------------------------- deals & coupons */
const DEALS = { tab: 'todays', market: 'de' };

function setDealsTabActive(tab) {
  for (const ch of dealsTabs.querySelectorAll('.source-chip')) {
    ch.classList.toggle('active', ch.dataset.dtab === tab);
  }
}

async function loadDealsMarkets() {
  try {
    const res = await api('/api/deals/markets');
    const markets = res.markets || [];
    if (!dealsMarket || !markets.length) return;
    dealsMarket.textContent = '';
    for (const m of markets) {
      const opt = el('option', '', m.name + ' (' + m.currency + ')');
      opt.value = m.code;
      dealsMarket.appendChild(opt);
    }
    dealsMarket.value = DEALS.market;
  } catch (e) { /* leave dropdown empty — server offline */ }
}

function showDealsPanel() {
  showAppPage();
  dealsPanel.hidden = false;
  setDealsTabActive(DEALS.tab);
  loadDealsMarkets();
  loadDealsTab();
}

dealsClose.addEventListener('click', backToChat);
dealsSearchBtn.addEventListener('click', dealsSearch);
dealsQ.addEventListener('keydown', function (e) { if (e.key === 'Enter') dealsSearch(); });
dealsTabs.addEventListener('click', function (e) {
  const chip = e.target.closest('.source-chip');
  if (!chip) return;
  DEALS.tab = chip.dataset.dtab;
  setDealsTabActive(DEALS.tab);
  loadDealsTab();
});
dealsMarket.addEventListener('change', function () {
  DEALS.market = dealsMarket.value;
  DEALS_loaded = '';
  setDealsTabActive(DEALS.tab);
  loadDealsTab();
});

let DEALS_loaded = '';
async function loadDealsTab() {
  const tab = DEALS.tab;
  if (tab === 'todays' && DEALS_loaded === 'todays' && dealsGrid.children.length) return;
  dealsGrid.textContent = '';
  dealsGrid.appendChild(el('div', 'dl-empty', 'Loading…'));
  try {
    const market = '&market=' + encodeURIComponent(DEALS.market);
    const url = tab === 'coupons' ? '/api/deals/coupons?limit=30' + market
                                  : '/api/deals/todays?limit=48' + market;
    const res = await api(url);
    renderDealsResults(res.results || [], dealsGrid);
    if (tab === 'todays') DEALS_loaded = 'todays';
  } catch (e) {
    dealsGrid.textContent = '';
    dealsGrid.appendChild(el('div', 'dl-empty',
      (e && e.message === 'HTTP 502') ? 'Amazon is unreachable right now — try again.' :
      'Could not load deals.'));
  }
}

async function dealsSearch() {
  const q = dealsQ ? dealsQ.value.trim() : '';
  if (!q) return;
  if (dealsSearchBtn) dealsSearchBtn.disabled = true;
  dealsGrid.textContent = '';
  dealsGrid.appendChild(el('div', 'dl-empty', 'Searching…'));
  try {
    const market = '&market=' + encodeURIComponent(DEALS.market);
    const res = await api('/api/deals/search?q=' + encodeURIComponent(q) + '&limit=24' + market);
    renderDealsResults(res.results || [], dealsGrid);
  } catch (e) {
    dealsGrid.textContent = '';
    dealsGrid.appendChild(el('div', 'dl-empty', 'Search failed — try again.'));
  } finally {
    if (dealsSearchBtn) dealsSearchBtn.disabled = false;
  }
}

function currencyOf(r) {
  return r.currency || '€';
}

function renderDealsResults(results, container) {
  container.textContent = '';
  if (!Array.isArray(results) || !results.length) {
    container.appendChild(el('div', 'dl-empty', 'Nothing found.'));
    return;
  }
  for (const r of results) {
    const card = el('a', 'deals-card');
    if (r.url) card.href = r.url;
    card.target = '_blank';
    card.rel = 'noopener';
    const img = el('img', 'deals-thumb');
    img.loading = 'lazy';
    img.src = r.image || '';
    img.alt = '';
    card.appendChild(img);
    card.appendChild(el('span', 'deals-card-name', r.title || ''));
    const cur = currencyOf(r);
    const priceRow = el('div', 'deals-price-row');
    if (r.price != null) priceRow.appendChild(el('span', 'deals-price', cur + r.price));
    if (r.list_price != null) priceRow.appendChild(el('span', 'deals-list-price', cur + r.list_price));
    if (r.discount_pct) priceRow.appendChild(el('span', 'deals-discount', r.discount_pct + '% off'));
    card.appendChild(priceRow);
    const badges = el('div', 'deals-badges');
    if (r.coupon) badges.appendChild(el('span', 'deals-badge deals-badge-coupon', 'COUPON'));
    if (r.is_deal) badges.appendChild(el('span', 'deals-badge deals-badge-deal', 'DEAL'));
    if (badges.children.length) card.appendChild(badges);
    const footer = el('div', 'deals-card-footer');
    if (r.rating) footer.appendChild(el('span', 'deals-rating', r.rating + (r.reviews ? ' (' + r.reviews + ')' : '')));
    footer.appendChild(el('span', 'deals-view', 'View on Amazon →'));
    card.appendChild(footer);
    container.appendChild(card);
  }
}

function setAnimeSubs(token) {
  if (AN.subTrack && AN.subTrack.getAttribute('data-token') === token) return;
  if (AN.subTrack) { AN.subTrack.remove(); AN.subTrack = null; }
  if (!token) return;
  const tr = document.createElement('track');
  tr.kind = 'subtitles';
  tr.label = 'English';
  tr.srclang = 'en';
  tr.src = '/api/anime/subs?token=' + encodeURIComponent(token);
  tr.setAttribute('data-token', token);
  animeVideo.appendChild(tr);
  AN.subTrack = tr;
}

animeMirror.addEventListener('change', () => { if (AN.episode && AN.path) animePlay(AN.episode); });

if (animeSource) animeSource.addEventListener('click', (ev) => {
  const ch = ev.target.closest('.source-chip');
  if (!ch || ch.dataset.source === AN.source) return;
  AN.source = ch.dataset.source;
  renderAnimeSource();
  if (AN.episode && AN.path) animePlay(AN.episode);
});

let _animeSaveAt = 0;
function saveAnimeState() {
  try {
    localStorage.setItem(anKey, JSON.stringify({
      path: AN.path, season: AN.season, lang: AN.lang, episode: AN.episode, t: animeVideo.currentTime || 0 }));
  } catch (e) {}
}
animeVideo.addEventListener('timeupdate', () => {
  const now = performance.now();
  if (now - _animeSaveAt > 8000) { _animeSaveAt = now; saveAnimeState(); }
});
animeVideo.addEventListener('pause', saveAnimeState);
animeVideo.addEventListener('ended', () => { try { localStorage.removeItem(anKey); } catch (e) {} });

animeVideo.addEventListener('loadedmetadata', () => {
  try {
    const s = JSON.parse(localStorage.getItem(anKey) || 'null');
    if (s && s.path === AN.path && s.season === AN.season && s.lang === AN.lang &&
        s.episode === AN.episode && s.t > 5 && s.t < (animeVideo.duration - 10)) {
      animeVideo.currentTime = s.t;
      animeNow.textContent += ' · resumed at ' + Math.floor(s.t / 60) + ':' + String(Math.floor(s.t % 60)).padStart(2, '0');
    }
  } catch (e) {}
});

function onAnimeEvent(play) {
  if (!play || !play.stream) return;
  showAnimePanel();
  animeReco.hidden = true;
  animeResults.hidden = true;
  animeBrowse.hidden = false;
  AN.path = play.path; AN.season = play.season; AN.lang = play.lang;
  animePoster.src = play.poster || '';
  animeName.textContent = play.title || play.path || 'Anime';
  animeSeasons.textContent = '';
  loadAnimeEpisodes();
  startAnimeStream(play, play.episode);
}

/* — anime install ————————————————————————————————————————————————— */
animeInstall.addEventListener('click', function () { animeDownload(null); });

if (animeWatch) animeWatch.addEventListener('click', async () => {
  try {
    const res = await api('/api/anime/watchlist', { method: 'POST', body: JSON.stringify({
      path: AN.path, title: animeName.textContent, poster: animePoster.src }) });
    toast(res.added ? 'Added to My List' : 'Already in My List', '');
    loadMylist();
  } catch (e) {
    toast('Could not update My List', 'Backend error.');
  }
});

async function animeDownload(episodes) {
  if (AN.dlBusy) return;
  AN.dlBusy = true;
  try {
    var res = await api('/api/anime/download', { method: 'POST', body: JSON.stringify({
      path: AN.path, season: AN.season, lang: AN.lang,
      episodes: episodes, mirror: animeMirror.value || null
    }) });
    if (res.ok && res.job) {
      renderAnimeDl([res.job]);
      refreshAnimeDls();
    } else {
      toast('Install failed', res.error || 'Unknown error.');
    }
  } catch (e) {
    toast('Install failed', String(e));
  } finally {
    AN.dlBusy = false;
  }
}

function renderAnimeDl(items) {
  var job = null;
  for (var i = 0; i < (items || []).length; i++) {
    var s = items[i].status;
    if (s === 'queued' || s === 'downloading' || s === 'processing') {
      AN.dlActiveSeen[items[i].id] = true;
      if (!job) job = items[i];
    }
  }
  for (var t = 0; t < (items || []).length; t++) {
    var j = items[t];
    var js = j.status;
    if (js === 'finished' && AN.dlActiveSeen[j.id] && !AN.dlSeen[j.id]) {
      AN.dlSeen[j.id] = true;
      toast('Install complete', 'Saved to Media — open the 🎬 Video Browser');
    } else if (js === 'error' && AN.dlActiveSeen[j.id] && !AN.dlSeen[j.id]) {
      AN.dlSeen[j.id] = true;
      toast('Install failed', j.error || 'Unknown error');
    } else if (js === 'cancelled' && AN.dlActiveSeen[j.id] && !AN.dlSeen[j.id]) {
      AN.dlSeen[j.id] = true;
      toast('Install cancelled');
    }
  }
  if (!job) {
    animeDl.hidden = true;
    return;
  }
  animeDl.hidden = false;
  var pct = job.percent != null ? Math.round(job.percent) : 0;
  var queuedN = 0;
  for (var q = 0; q < (items || []).length; q++) {
    if (items[q].status === 'queued') queuedN++;
  }
  animeDlStatus.textContent = (job.title || job.path) + ' · ep ' + (job.episode || 0) + '/' + (job.total || 0) + ' · ' + pct + '%' + (queuedN > 0 ? ' · +' + queuedN + ' queued' : '');
  animeDlBar.style.width = pct + '%';
}

async function refreshAnimeDls() {
  try {
    var res = await api('/api/anime/downloads');
    renderAnimeDl(res.items);
  } catch (e) { /* offline */ }
}

animeDlCancel.addEventListener('click', async function () {
  var job = null;
  try {
    var res = await api('/api/anime/downloads');
    var items = res.items || [];
    for (var i = 0; i < items.length; i++) {
      var s = items[i].status;
      if (s === 'queued' || s === 'downloading' || s === 'processing') {
        job = items[i];
        break;
      }
    }
  } catch (e) { return; }
  if (!job) return;
  try {
    await api('/api/anime/downloads/' + job.id + '/cancel', { method: 'POST' });
    AN.dlSeen[job.id] = true;
    refreshAnimeDls();
  } catch (e) { /* ignore */ }
});

/* — playlist panel ————————————————————————————————————————————————— */
function showPlaylistPanel() {
  showAppPage();
  plPanel.hidden = false;
}

function hidePlaylistPanel() { backToChat(); }
plClose.addEventListener('click', hidePlaylistPanel);

async function pdlScan() {
  var url = plUrl ? plUrl.value.trim() : '';
  if (!url) return;
  if (plScan) { plScan.disabled = true; plScan.textContent = 'Scanning…'; }
  try {
    var res = await api('/api/playlist/scan', { method: 'POST', body: JSON.stringify({ url: url }) });
    if (res.ok && res.playlist) {
      renderPlaylist(res.playlist);
    } else {
      toast('Scan failed', res.error || 'Could not scan this playlist.');
    }
  } catch (e) {
    toast('Scan failed', String(e));
  } finally {
    if (plScan) { plScan.disabled = false; plScan.textContent = 'Scan'; }
  }
}
plScan.addEventListener('click', pdlScan);
plUrl.addEventListener('keydown', function (e) { if (e.key === 'Enter') pdlScan(); });

function renderPlaylist(playlist) {
  if (!plResults) return;
  PL.tracks = playlist.tracks || [];
  plResults.hidden = false;
  if (plName) plName.textContent = playlist.title || 'Playlist';
  if (plOwner) plOwner.textContent = playlist.owner ? ('by ' + playlist.owner) : '';
  if (plCount) plCount.textContent = (playlist.total || PL.tracks.length) + ' tracks';
  if (plInstallAll) plInstallAll.textContent = '⬇ Install ' + (playlist.total || PL.tracks.length) + ' tracks';
  renderPlaylistEps();
}

function renderPlaylistEps() {
  if (!plList) return;
  plList.textContent = '';
  var tracks = PL.tracks || [];
  if (!tracks.length) {
    plList.appendChild(el('div', 'dl-empty', 'No tracks found.'));
    return;
  }
  var max = Math.min(tracks.length, 1000);
  for (var i = 0; i < max; i++) {
    var t = tracks[i];
    var idx = t.index || (i + 1);
    var row = el('div', 'pl-track');
    row.appendChild(el('span', 'pl-track-idx', String(idx)));
    row.appendChild(el('span', 'pl-track-info', (t.artist || 'Unknown') + ' — ' + (t.title || '')));
    row.appendChild(el('span', 'pl-track-dur', fmtDuration(t.duration)));
    var chip = el('span', 'dl-status');
    chip.dataset.idx = String(idx);
    row.appendChild(chip);
    var dlBtn = el('button', 'pl-dl', '⬇');
    dlBtn.type = 'button';
    dlBtn.title = 'Download track ' + idx;
    dlBtn.setAttribute('aria-label', 'Download track ' + idx);
    dlBtn.dataset.idx = String(idx);
    dlBtn.addEventListener('click', (function (trackIdx) { return function () {
      var t = PL.tracks[trackIdx - 1];
      if (t) playlistDownload([t]);
    }; })(idx));
    row.appendChild(dlBtn);
    plList.appendChild(row);
  }
  if (tracks.length > 1000) {
    plList.appendChild(el('div', 'dl-meta', '+' + (tracks.length - 1000) + ' more tracks'));
  }
}

plInstallAll.addEventListener('click', function () { playlistDownload(PL.tracks); });

async function playlistDownload(tracks) {
  if (!tracks || !tracks.length) return;
  if (PL.dlBusy) return;
  PL.dlBusy = true;
  try {
    var payload = tracks.map(function (t) {
      return { index: t.index, id: t.id, title: t.title, artist: t.artist };
    });
    var res = await api('/api/playlist/download', { method: 'POST', body: JSON.stringify({ tracks: payload }) });
    if (res.ok) {
      if (res.first) renderPlaylistDl([res.first]);
      refreshPlaylistDls();
    } else {
      toast('Install failed', res.error || 'Unknown error.');
    }
  } catch (e) {
    toast('Install failed', String(e));
  } finally {
    PL.dlBusy = false;
  }
}

function renderPlaylistDl(items) {
  var job = null;
  for (var i = 0; i < (items || []).length; i++) {
    var s = items[i].status;
    if (s === 'queued' || s === 'downloading' || s === 'processing') {
      PL.dlActiveSeen[items[i].id] = true;
      if (!job) job = items[i];
    }
  }
  for (var t = 0; t < (items || []).length; t++) {
    var j = items[t];
    var js = j.status;
    if (js === 'finished' && PL.dlActiveSeen[j.id] && !PL.dlSeen[j.id]) {
      PL.dlSeen[j.id] = true;
      toast('Track installed', (j.artist ? j.artist + ' — ' : '') + (j.title || ''));
    } else if (js === 'error' && PL.dlActiveSeen[j.id] && !PL.dlSeen[j.id]) {
      PL.dlSeen[j.id] = true;
      toast('Install failed', j.error || 'Unknown error');
    } else if (js === 'cancelled' && PL.dlActiveSeen[j.id] && !PL.dlSeen[j.id]) {
      PL.dlSeen[j.id] = true;
      toast('Install cancelled');
    }
  }
  if (plList) {
    for (var k = 0; k < (items || []).length; k++) {
      var it = items[k];
      if (it.index == null) continue;
      var chip = plList.querySelector('.dl-status[data-idx="' + it.index + '"]');
      if (chip) {
        chip.className = 'dl-status ' + (it.status || '');
        chip.textContent = DL_STATUS_LABELS[it.status] || it.status || '';
      }
    }
  }
  if (!job) {
    if (plDl) plDl.hidden = true;
    return;
  }
  if (plDl) plDl.hidden = false;
  var pct = job.percent != null ? Math.round(job.percent) : 0;
  var queuedN = 0;
  for (var q = 0; q < (items || []).length; q++) {
    if (items[q].status === 'queued') queuedN++;
  }
  if (plDlStatus) plDlStatus.textContent = (job.artist ? job.artist + ' — ' : '') + (job.title || 'Track') + ' · ' + pct + '%' + (queuedN > 0 ? ' · +' + queuedN + ' queued' : '');
  if (plDlBar) plDlBar.style.width = pct + '%';
}

async function refreshPlaylistDls() {
  try {
    var res = await api('/api/playlist/downloads');
    renderPlaylistDl(res.items);
  } catch (e) { /* offline */ }
}

plDlCancel.addEventListener('click', async function () {
  var job = null;
  try {
    var res = await api('/api/playlist/downloads');
    var items = res.items || [];
    for (var i = 0; i < items.length; i++) {
      var s = items[i].status;
      if (s === 'queued' || s === 'downloading' || s === 'processing') {
        job = items[i];
        break;
      }
    }
  } catch (e) { return; }
  if (!job) return;
  try {
    await api('/api/playlist/downloads/' + job.id + '/cancel', { method: 'POST' });
    PL.dlSeen[job.id] = true;
    refreshPlaylistDls();
  } catch (e) { /* ignore */ }
});

/* ------------------------------------------------------- chat bubbles */
function scrollChat(force) { if (force || S.stick) chat.scrollTop = chat.scrollHeight; }
chat.addEventListener('scroll', () => {
  S.stick = (chat.scrollHeight - chat.scrollTop - chat.clientHeight) < 40;
});

function tsSpan(iso) {
  const s = el('span', 'ts');
  try {
    const d = new Date(iso);
    s.textContent = d.toDateString() === new Date().toDateString()
      ? d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
      : d.toLocaleDateString([], { month: 'short', day: 'numeric' });
  } catch (e) { /* keep empty */ }
  return s;
}

const ICON_COPY = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="9" y="9" width="13" height="13" rx="2" ry="2"></rect><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"></path></svg>';

const textNode = (s) => { const d = el('div', 'msg-text'); d.textContent = s; return d; };

function codeBlock(lang, code) {
  const wrap = el('div', 'code-block');
  const head = el('div', 'code-head');
  head.appendChild(el('span', 'code-lang', lang || 'code'));
  const btn = el('button', 'copy-btn');
  btn.type = 'button'; btn.title = 'Copy code';
  btn.setAttribute('aria-label', 'Copy code');
  btn.innerHTML = ICON_COPY;
  head.appendChild(btn);
  const pre = el('pre');
  pre.appendChild(el('code', '', code));
  wrap.appendChild(head);
  wrap.appendChild(pre);
  return wrap;
}

function renderRich(text) {
  const frag = document.createDocumentFragment();
  const re = /```([\w.+-]*)[ \t]*\r?\n?([\s\S]*?)```/g;
  let last = 0, m;
  while ((m = re.exec(text)) !== null) {
    if (m.index > last) frag.appendChild(textNode(text.slice(last, m.index)));
    frag.appendChild(codeBlock(m[1], m[2].replace(/\n+$/, '')));
    last = m.index + m[0].length;
  }
  if (last < text.length) frag.appendChild(textNode(text.slice(last)));
  if (!frag.childNodes.length) frag.appendChild(textNode(''));
  return frag;
}

function removeWelcome() { if (S.welcome) { S.welcome.remove(); S.welcome = null; } }

function appendUser(text, iso) {
  removeWelcome();
  const b = el('div', 'bubble user');
  b.textContent = text;
  if (iso) b.appendChild(tsSpan(iso));
  chat.appendChild(b);
  S.stick = true; scrollChat(true);
}
function appendAssistant(text, iso) {
  removeWelcome();
  const b = el('div', 'bubble assistant');
  b.appendChild(renderRich(text));
  if (iso) b.appendChild(tsSpan(iso));
  chat.appendChild(b);
  S.stick = true; scrollChat(true);
}
function appendWelcome() {
  if (chat.children.length || S.welcome) return;
  const b = el('div', 'bubble assistant welcome');
  b.appendChild(renderRich("Hi, I'm NEMESIS — say hi or try a chip below."));
  chat.appendChild(b);
  S.welcome = b;
}
function streamDelta(text) {
  removeWelcome();
  setTyping(false);
  if (!S.openEl) {
    S.openEl = el('div', 'bubble assistant');
    chat.appendChild(S.openEl);
  }
  S.openEl.textContent = '';
  S.openEl.appendChild(renderRich(text));
  scrollChat();
}
function finalizeAssistant(text, iso) {
  removeWelcome();
  setTyping(false);
  if (S.openEl) {
    const b = S.openEl;
    S.openEl = null;
    b.textContent = '';
    b.appendChild(renderRich(text));
    if (iso) b.appendChild(tsSpan(iso));
    scrollChat(true);
  } else {
    appendAssistant(text, iso);
  }
}

chat.addEventListener('click', (e) => { // copy buttons via delegation (survives re-renders)
  const btn = e.target.closest('.copy-btn');
  if (!btn) return;
  const code = btn.closest('.code-block').querySelector('code').textContent;
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(code).then(() => flashCopy(btn)).catch(() => {});
  }
});
function flashCopy(btn) {
  const old = btn.innerHTML;
  btn.textContent = 'Copied';
  btn.classList.add('copied');
  setTimeout(() => { btn.innerHTML = old; btn.classList.remove('copied'); }, 1200);
}

/* ------------------------------------------------------- toasts */
function toast(title, msg) {
  const t = el('div', 'toast');
  t.appendChild(el('div', 'toast-title', title));
  t.appendChild(el('div', 'toast-msg', msg));
  toasts.appendChild(t);
  requestAnimationFrame(() => t.classList.add('show'));
  const kill = () => { t.classList.remove('show'); setTimeout(() => t.remove(), 350); };
  t.addEventListener('click', kill);
  setTimeout(kill, 4000);
  while (toasts.children.length > 4) toasts.firstChild.remove();
}

/* ------------------------------------------------------- chips */
async function loadChips() {
  try {
    const chips = await api('/api/chips');
    if (!Array.isArray(chips) || !chips.length) return;
    chipsEl.textContent = '';
    for (const [label, cmd] of chips) {
      const b = el('button', 'chip', String(label));
      b.type = 'button';
      b.addEventListener('click', () => { dispatch(String(cmd)); });
      chipsEl.appendChild(b);
    }
    chipsEl.hidden = false;
  } catch (e) { /* offline — retried on reconnect */ }
}

/* ------------------------------------------------------- apps */
const APP_DESC = { 'music': 'your local music player', 'downloader': 'download music & video', 'video': 'browse downloaded videos', 'joblooker': 'search & track jobs' };

async function initApps() {
  try {
    const apps = await api('/api/apps');
    if (!Array.isArray(apps) || !apps.length) { appsEl.hidden = true; return; }
    appsGrid.textContent = '';
    for (const app of apps) {
      const b = el('button', 'app-tile');
      b.type = 'button'; b.title = 'Open ' + String(app.title || app.id);
      const iconTile = el('span', 'app-icon-tile');
      iconTile.appendChild(el('span', 'app-icon', String(app.icon || '•')));
      b.appendChild(iconTile);
      b.appendChild(el('span', 'app-name', String(app.title || app.id)));
      const desc = APP_DESC[app.id] || '';
      if (desc) b.appendChild(el('span', 'app-desc', desc));
      b.addEventListener('click', () => launchApp(b, app));
      appsGrid.appendChild(b);
    }
    const animeTile = el('button', 'app-tile');
    animeTile.type = 'button'; animeTile.title = 'Browse anime';
    const animeIcon = el('span', 'app-icon-tile');
    animeIcon.appendChild(el('span', 'app-icon', '🍥'));
    animeTile.appendChild(animeIcon);
    animeTile.appendChild(el('span', 'app-name', 'Anime'));
    animeTile.appendChild(el('span', 'app-desc', 'stream anime episodes'));
    animeTile.addEventListener('click', showAnimePanel);
    appsGrid.appendChild(animeTile);

    const mTile = el('button', 'app-tile');
    mTile.type = 'button'; mTile.title = 'Browse movies & shows';
    const mIcon = el('span', 'app-icon-tile');
    mIcon.appendChild(el('span', 'app-icon', '🎬'));
    mTile.appendChild(mIcon);
    mTile.appendChild(el('span', 'app-name', 'Movies & Shows'));
    mTile.appendChild(el('span', 'app-desc', 'watch films & series via TMDB'));
    mTile.addEventListener('click', showMoviesPanel);
    appsGrid.appendChild(mTile);

    const plTile = el('button', 'app-tile');
    plTile.type = 'button'; plTile.title = 'Download playlists';
    const plIcon = el('span', 'app-icon-tile');
    plIcon.appendChild(el('span', 'app-icon', '🎵'));
    plTile.appendChild(plIcon);
    plTile.appendChild(el('span', 'app-name', 'Playlists'));
    plTile.appendChild(el('span', 'app-desc', 'scan & install playlist tracks'));
    plTile.addEventListener('click', showPlaylistPanel);
    appsGrid.appendChild(plTile);

    const dealsTile = el('button', 'app-tile');
    dealsTile.type = 'button'; dealsTile.title = 'Browse Amazon deals & coupons';
    const dealsIcon = el('span', 'app-icon-tile');
    dealsIcon.appendChild(el('span', 'app-icon', '🏷️'));
    dealsTile.appendChild(dealsIcon);
    dealsTile.appendChild(el('span', 'app-name', 'Deals & Coupons'));
    dealsTile.appendChild(el('span', 'app-desc', 'amazon discounts & coupon finds'));
    dealsTile.addEventListener('click', showDealsPanel);
    appsGrid.appendChild(dealsTile);

    appsEl.hidden = false;
  } catch (e) { /* offline — hidden until reconnect */ }
}

async function launchApp(btn, app) {
  btn.disabled = true;
  const label = btn.querySelector('.app-name');
  const original = label ? label.textContent : '';
  if (label) label.textContent = 'launching…';
  try {
    const r = await api('/api/launch_app', { method: 'POST', body: JSON.stringify({ app_id: app.id }) });
    toast(r.message || (r.ok ? 'App launched' : 'App not found'), r.message || '');
  } catch (e) {
    toast('Backend offline', 'Could not launch the app.');
  } finally {
    btn.disabled = false;
    if (label) label.textContent = original;
  }
}

/* ------------------------------------------------------- history */
async function loadHistory() {
  try {
    const h = await api('/api/history');
    if (Array.isArray(h) && h.length) {
      for (const m of h) {
        if (m.kind === 'user') appendUser(m.text, m.iso);
        else if (m.kind === 'assistant') appendAssistant(m.text, m.iso);
      }
    } else {
      appendWelcome();
    }
  } catch (e) {
    appendWelcome();
  }
}

/* ------------------------------------------------------- send / command */
function commandWithTimeout(text) {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), 2000);
  return fetch('/api/command', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ text }), signal: ctrl.signal,
  }).then((res) => (res.ok ? res.json() : null)).finally(() => clearTimeout(timer));
}

async function dispatch(text) { // command first (2s cap); miss -> chat pipeline via SSE
  if (!text || S.busy) return false;
  S.busy = true;
  btnSend.disabled = true;
  setStatus('thinking…');
  setTyping(true);
  let ok = false;
  try {
    let r = null;
    try { r = await commandWithTimeout(text); } catch (e) { r = null; }
    if (r && r.handled) {
      setTyping(false);
      appendUser(text, nowIso());
      appendAssistant(r.response, nowIso());
      ok = true;
    } else {
      setTyping(false);
      try {
        await api('/api/chat', { method: 'POST', body: JSON.stringify({ text }) });
        ok = true;
      } catch (e) {
        setOffline();
        toast('Backend offline', 'Message not sent — the server is unreachable.');
      }
    }
  } finally {
    S.busy = false;
    btnSend.disabled = false;
    if (!ok && S.online) setState('idle');
  }
  return ok;
}

function send() {
  const text = input.value.trim();
  if (!text || S.busy) return;
  input.value = '';
  resizeInput();
  dispatch(text).then((ok) => {
    if (!ok && !S.online) { input.value = text; resizeInput(); } // restore while offline
  });
}

/* ------------------------------------------------------- input bar */
function resizeInput() {
  input.style.height = 'auto';
  input.style.height = Math.min(input.scrollHeight, 140) + 'px';
}
input.addEventListener('input', resizeInput);
input.addEventListener('keydown', (e) => {
  if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); send(); }
});
btnSend.addEventListener('click', send);

btnMic.addEventListener('click', async () => {
  try {
    const r = await api('/api/mic', { method: 'POST' });
    setMic(r.mic === true);
  } catch (e) {
    toast('Backend offline', 'Could not toggle the microphone.');
  }
});

btnClear.addEventListener('click', async () => {
  if (!confirm('Clear the chat history?')) return;
  try {
    await api('/api/clear_chat', { method: 'POST' });
    chat.textContent = '';
    S.openEl = null; S.typingEl = null;
    setTyping(false);
    appendWelcome();
    toast('Chat cleared', 'The conversation was cleared.');
  } catch (e) {
    toast('Backend offline', 'Could not clear the chat.');
  }
});

/* ------------------------------------------------------- SSE */
let eventSource = null;

function initSSE() {
  if (eventSource) eventSource.close();
  eventSource = new EventSource('/api/events');
  eventSource.addEventListener('message', (e) => {
    let m;
    try { m = JSON.parse(e.data); } catch (err) { return; }
    handleSSE(m);
  });
  eventSource.onerror = () => { if (S.online) setSecondary('reconnecting…'); };
  eventSource.onopen = () => { if (S.online && S.secondary === 'reconnecting…') setSecondary(''); };
}

function handleSSE(m) {
  switch (m.type) {
    case 'user':      appendUser(m.text, m.iso); break;
    case 'assistant': finalizeAssistant(m.text, m.iso); break;
    case 'delta':     streamDelta(m.text); break;
    case 'typing':    setTyping(m.on === true); break;
    case 'state':     setState(m.state); break;
    case 'toast':     toast(m.title, m.msg); break;
    case 'theme':     setAccent(m.accent); break;
    case 'status':    setSecondary(m.status); break;
    case 'download':  updateDownload(m); break;
    case 'downloads': renderDownloads(m.items); break;
    case 'anime':     onAnimeEvent(m.play); break;
    case 'anime_download': renderAnimeDl(m.items); break;
    case 'playlist_download': renderPlaylistDl(m.items); break;
  }
}

/* ------------------------------------------------------- offline resilience */
function setOffline() {
  S.online = false;
  setStatus('backend offline');
  statusDot.className = 'status-dot offline';
  setSecondary('');
}
async function tryReconnect() {
  try {
    const st = await api('/api/state');
    if (S.pollTimer) { clearInterval(S.pollTimer); S.pollTimer = null; }
    S.online = true;
    applyState(st);
    initLive();
  } catch (e) {
    setOffline();
  }
}
function initLive() {
  if (S.liveInit) return;
  S.liveInit = true;
  if (S.secondary === 'reconnecting…') setSecondary('');
  initSSE();
  loadHistory();
  loadChips();
  initApps();
  initDownloads();
  refreshAnimeDls();
  loadSettings().catch(() => {});
}

/* ------------------------------------------------------- settings */
const VOICE_OPTIONS = ['', 'Aria', 'Guy', 'Jenny', 'Michelle', 'Roger', 'Steffan',
  'Ana', 'Christopher', 'Eric', 'Brian', 'Emma', 'Andrew', 'David', 'Mark', 'Zira', 'Hazel'];

function fillSettings(s) {
  S.settings = s;
  if (s.accent_color) {
    setAccent(s.accent_color);
    $('set-accent-color').value = s.accent_color;
    $('set-accent-text').value = s.accent_color;
  }
  const v = s.voice || {}, b = s.brain || {};
  $('set-wake').checked = !!v.wake_enabled;
  $('set-voice').value = v.tts_voice || '';
  if (v.tts_voice && !VOICE_OPTIONS.includes(v.tts_voice)) { // keep custom voices selectable
    $('set-voice').appendChild(el('option', '', v.tts_voice));
  }
  $('set-rate').value = v.tts_rate != null ? v.tts_rate : 1;
  $('set-voice-output').checked = !!v.voice_output;
  $('set-tts-engine').value = v.tts_engine || 'auto';
  $('set-backend').value = b.backend || 'ollama';
  $('set-model').value = b.model || '';
  $('set-base-url').value = b.base_url || '';
  $('set-api-key').value = b.api_key || '';
  $('set-temperature').value = b.temperature != null ? b.temperature : 0.7;
  $('set-temperature-val').value = Number($('set-temperature').value).toFixed(1);
  $('set-learn').checked = !!s.learn_mode;
  $('set-greeting').checked = !!s.greeting_enabled;
  $('set-confirm').checked = !!s.confirm_dangerous;
  $('set-max-history').value = s.max_chat_history != null ? s.max_chat_history : 40;
  $('set-deezer-arl').value = s.deezer_arl || '';
  $('set-tmdb-key').value = s.tmdb_api_key || '';
}
async function loadSettings() { fillSettings(await api('/api/settings')); }
function saveSettings(patch) {
  api('/api/settings', { method: 'POST', body: JSON.stringify({ patch }) })
    .then((s) => { S.settings = s; if (s.accent_color) setAccent(s.accent_color); })
    .catch(() => toast('Settings', 'Could not save — backend offline.'));
}

/* table-driven control wiring: selector -> patch builder -> POST on change */
function bindSettings() {
  const rows = [
    ['#set-wake', (n) => ({ voice: { wake_enabled: n.checked } })],
    ['#set-voice', (n) => ({ voice: { tts_voice: n.value } })],
    ['#set-rate', (n) => ({ voice: { tts_rate: parseFloat(n.value) || 1 } })],
    ['#set-voice-output', (n) => ({ voice: { voice_output: n.checked } })],
    ['#set-tts-engine', (n) => ({ voice: { tts_engine: n.value } })],
    ['#set-backend', (n) => ({ brain: { backend: n.value } })],
    ['#set-model', (n) => ({ brain: { model: n.value.trim() } })],
    ['#set-base-url', (n) => ({ brain: { base_url: n.value.trim() } })],
    ['#set-api-key', (n) => ({ brain: { api_key: n.value } })],
    ['#set-temperature', (n) => ({ brain: { temperature: parseFloat(n.value) } })],
    ['#set-learn', (n) => { setLearn(n.checked); return { learn_mode: n.checked }; }],
    ['#set-greeting', (n) => ({ greeting_enabled: n.checked })],
    ['#set-confirm', (n) => ({ confirm_dangerous: n.checked })],
    ['#set-max-history', (n) => ({ max_chat_history: parseInt(n.value, 10) || 40 })],
    ['#set-deezer-arl', (n) => ({ deezer_arl: n.value.trim() })],
    ['#set-tmdb-key', (n) => ({ tmdb_api_key: n.value.trim() })],
  ];
  for (const [sel, makePatch] of rows) {
    const node = document.querySelector(sel);
    if (!node) continue;
    node.addEventListener('change', () => { const p = makePatch(node); if (p) saveSettings(p); });
    if (node.tagName === 'INPUT' && ['text', 'password', 'number'].includes(node.type)) {
      node.addEventListener('keydown', (e) => { if (e.key === 'Enter') node.blur(); });
    }
  }
  const temp = $('set-temperature');
  temp.addEventListener('input', () => { $('set-temperature-val').value = Number(temp.value).toFixed(1); });

  const colorInput = $('set-accent-color'), textInput = $('set-accent-text');
  colorInput.addEventListener('input', () => { textInput.value = colorInput.value; });
  colorInput.addEventListener('change', () => setAccentNow(colorInput.value));
  textInput.addEventListener('change', () => {
    if (/^#[0-9a-fA-F]{6}$/.test(textInput.value)) {
      colorInput.value = textInput.value;
      setAccentNow(textInput.value);
    } else {
      textInput.value = S.accent;
    }
  });

  $('btn-wipe').addEventListener('click', async () => {
    if (!confirm('Wipe NEMESIS memory? This deletes everything it has learned about you.')) return;
    try {
      const r = await api('/api/command', { method: 'POST', body: JSON.stringify({ text: 'forget everything' }) });
      toast('Memory wiped', r.response || 'All memories cleared.');
    } catch (e) {
      toast('Memory', 'Could not reach the backend.');
    }
  });
}
function setAccentNow(hex) {
  setAccent(hex);
  api('/api/theme', { method: 'POST', body: JSON.stringify({ accent_color: hex }) })
    .then((r) => { if (r && r.accent_color) setAccent(r.accent_color); })
    .catch(() => toast('Appearance', 'Could not save the accent color.'));
}

/* ------------------------------------------------------- drawer */
function openDrawer() {
  drawer.classList.add('open');
  drawer.setAttribute('aria-hidden', 'false');
  if (!S.settings) loadSettings().catch(() => toast('Settings', 'Could not load settings.'));
  btnDrawerClose.focus();
}
const closeDrawer = () => { drawer.classList.remove('open'); drawer.setAttribute('aria-hidden', 'true'); };
btnSettings.addEventListener('click', openDrawer);
btnDrawerClose.addEventListener('click', closeDrawer);
backdrop.addEventListener('click', closeDrawer);
document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape' && drawer.classList.contains('open')) closeDrawer();
});

/* ------------------------------------------------------- boot */
function boot() {
  resizeOrb();
  refreshOrbColors();
  setAccent(S.accent);
  window.addEventListener('resize', resizeOrb);
  bindSettings();
  requestAnimationFrame(orbTick);

  api('/api/state')
    .then((st) => {
      S.online = true;
      applyState(st);
      initLive();
    })
    .catch(() => {
      setOffline();
      S.pollTimer = setInterval(tryReconnect, 2000);
    });
}

boot();
