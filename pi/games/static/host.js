// Spielbildschirm (Pi): Lobby mit Raumcode, QR-Codes, Spielern und Spieleauswahl; danach das laufende Spiel.
// Endet der Spiele-Modus, geht es zurueck zur Waagen-Oberflaeche.
'use strict';

const UI_URL = `http://${location.hostname}:8000/`;
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const qr = (text) => `/qr.svg?text=${encodeURIComponent(text)}`;
const fmt = (n) => Number(n || 0).toLocaleString('de-DE');
const SHAPES = ['▲', '◆', '●', '■'];

let ws = null;
let lastState = null;
let downSince = 0;
let noticeTimer = null;
let setupGame = null;
let deadline = 0;        // lokale Uhrzeit, zu der der Countdown ablaeuft
let durationMs = 1;
let revealDeadline = 0;

function overlay(text) {
  $('overlay-text').textContent = text || '';
  $('overlay').classList.toggle('show', !!text);
}

function notice(text) {
  $('notice').textContent = text || '';
  clearTimeout(noticeTimer);
  if (text) noticeTimer = setTimeout(() => { $('notice').textContent = ''; }, 5000);
}

function send(msg) {
  if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify(msg));
}

function setImg(id, src) {
  const img = $(id);
  if (img.dataset.src !== src) { img.dataset.src = src; img.src = src; }
}

// --- Lobby ------------------------------------------------------------------------------------
function renderLobby(s) {
  $('room-code').textContent = s.room.code;
  const j = s.join || {};
  const w = j.wifi || {};
  // Spiele-WLAN laeuft nicht (Stick fehlt/kann es nicht): Spieler kommen ueber das Haus-WLAN
  $('wifi-card').style.display = w.active || !w.fallback ? '' : 'none';
  if (w.active || !w.fallback) {
    setImg('wifi-qr', qr(w.qr_text || ''));
    $('wifi-ssid').textContent = w.ssid || '—';
    $('wifi-password').textContent = w.password || '—';
    $('wifi-state').textContent = w.active ? `${w.band || ''} · ${w.clients || 0} Gerät(e)` : 'Spiele-WLAN startet …';
  }
  $('join-step').textContent = w.active || !w.fallback ? '2 · Mitspielen' : 'Mitspielen (Haus-WLAN)';
  setImg('join-qr', qr(j.url || ''));
  $('join-url').textContent = j.url_short || '—';

  const players = s.room.players || [];
  $('player-count').textContent = `${players.length}/${s.room.max}`;
  const tiles = players.map((p) => `
    <div class="player">
      <span class="dot ${p.connected ? '' : 'off'}"></span>
      <span class="name">${esc(p.name)}</span>
      ${p.score ? `<span class="score">${fmt(p.score)}</span>` : ''}
      <button class="kick" title="Entfernen" onclick="kick('${esc(p.id)}', '${esc(p.name)}')">✕</button>
    </div>`);
  for (let i = players.length; i < s.room.max; i += 1) tiles.push('<div class="player empty">frei</div>');
  $('players').innerHTML = tiles.join('');

  $('games').innerHTML = (s.games || []).map((g) => `
    <button class="game ${g.available ? '' : 'soon'}" onclick="chooseGame('${esc(g.id)}')">
      <span class="icon">${esc(g.icon)}</span>
      <b>${esc(g.title)}${g.uses_scale ? '<span class="tag">Waage</span>' : ''}</b>
      <small>${esc(g.players)} Spieler${g.available ? '' : ' · ' + esc(g.note)}</small>
    </button>`).join('');
}

function kick(id, name) {
  if (confirm(`${name} aus dem Raum entfernen?`)) send({ action: 'kick', player: id });
}

function newRoom() {
  if (!lastState || !lastState.room || !lastState.room.players.length
      || confirm('Neuen Raum öffnen? Alle Spieler müssen mit dem neuen Code neu beitreten.')) {
    send({ action: 'new_room' });
  }
}

function endMode() {
  if (confirm('Spiele-Modus beenden?\nDer Pi wird wieder zur Waage, der USB-Stick verbindet sich mit dem Haus-WLAN.')) {
    overlay('Spiele-Modus wird beendet …');
    send({ action: 'end_mode' });
  }
}

// --- Einstellungen vor dem Start ---------------------------------------------------------------
function chooseGame(id) {
  const g = (lastState && lastState.games || []).find((x) => x.id === id);
  if (!g) return;
  if (!g.available) { notice(`${g.title} ${g.note}.`); return; }
  setupGame = { id, values: {} };
  $('setup-title').textContent = `${g.icon} ${g.title}`;
  $('setup-options').innerHTML = (g.options || []).map((o) => {
    setupGame.values[o.key] = o.default;
    return `<div class="setup-row"><div class="setup-label">${esc(o.label)}</div><div class="seg" data-key="${esc(o.key)}">
      ${o.choices.map(([v, label]) => `<button class="${v === o.default ? 'on' : ''}" data-value="${esc(v)}">${esc(label)}</button>`).join('')}
    </div></div>`;
  }).join('');
  $('setup-options').querySelectorAll('.seg').forEach((seg) => {
    seg.querySelectorAll('button').forEach((b) => b.addEventListener('click', () => {
      seg.querySelectorAll('button').forEach((x) => x.classList.remove('on'));
      b.classList.add('on');
      const raw = b.dataset.value;
      setupGame.values[seg.dataset.key] = /^\d+$/.test(raw) ? Number(raw) : raw;
    }));
  });
  $('setup').classList.add('show');
}

function closeSetup() { $('setup').classList.remove('show'); setupGame = null; }

function confirmSetup() {
  if (!setupGame) return;
  send({ action: 'start_game', game: setupGame.id, options: setupGame.values });
  closeSetup();
}

// --- Quiz -------------------------------------------------------------------------------------
function quizTop(g) {
  const timer = g.phase === 'question' ? '<div class="timer" id="timer">–</div>' : '';
  return `<div class="host-top">
      <h1>❓ Frage ${g.index}/${g.total}</h1><span class="muted">${esc(g.category)}</span>
      <div class="spacer"></div>
      <span class="answered">${g.answered}/${g.expected} geantwortet</span>${timer}
    </div>`;
}

function renderQuiz(g) {
  const view = $('game-view');
  if (g.phase === 'final') {
    const r = g.ranking || [];
    const podium = [1, 0, 2].map((i) => (r[i] ? `
      <div class="podium p${i + 1}"><div class="pname">${esc(r[i].name)}</div><div class="ppts">${fmt(r[i].points)}</div>
      <div class="pstep">${r[i].place}</div></div>` : '<div class="podium empty"></div>')).join('');
    const rest = r.slice(3).map((x) => `<li><span>${x.place}. ${esc(x.name)}</span><b>${fmt(x.points)}</b></li>`).join('');
    view.innerHTML = `
      <div class="host-top"><h1>🏆 Endstand</h1><div class="spacer"></div><span class="muted">${g.total} Fragen</span></div>
      <div class="final"><div class="podiums">${podium}</div>${rest ? `<ol class="rest">${rest}</ol>` : ''}</div>
      <div class="host-bottom"><div class="spacer"></div>
        <button onclick="send({action:'end_game'})">Zurück zur Lobby</button></div>`;
    return;
  }
  deadline = Date.now() + (g.remaining_ms || 0);
  durationMs = g.duration_ms || 1;
  revealDeadline = g.phase === 'reveal' ? Date.now() + (g.reveal_ms || 0) : 0;
  let body;
  if (g.type === 'choice') {
    body = `<div class="options">${g.options.map((o, i) => {
      let cls = `opt c${i}`;
      if (g.phase === 'reveal') cls += i === g.correct ? ' right' : ' dim';
      const count = g.phase === 'reveal' ? `<span class="count">${g.counts[i]}</span>` : '';
      return `<div class="${cls}"><span class="shape">${SHAPES[i]}</span><span class="otext">${esc(o)}</span>${count}</div>`;
    }).join('')}</div>`;
  } else if (g.phase === 'question') {
    body = `<div class="estimate-hint">📱 Schätzt auf dem Handy!${g.unit ? `<small>Antwort in ${esc(g.unit)}</small>` : ''}</div>`;
  } else {
    body = `<div class="estimate-answer"><small>Richtig ist</small>${esc(g.correct_text)}${g.note ? `<small>${esc(g.note)}</small>` : ''}</div>`;
  }
  let side = '';
  if (g.phase === 'reveal') {
    const rows = (g.round || []).slice(0, 7).map((x) => `
      <li><span>${esc(x.name)}${g.type === 'estimate' ? ` <i>${esc(x.answer)}</i>` : ''}</span>
      <b class="${x.points ? 'plus' : ''}">${x.points ? '+' + fmt(x.points) : '0'}</b></li>`).join('');
    side = `<div class="round-side"><h2>Diese Runde</h2><ul>${rows || '<li class="muted">keine Antworten</li>'}</ul></div>`;
  }
  const next = g.phase === 'reveal'
    ? `<button onclick="send({action:'game',cmd:'next'})" id="next-btn">${g.index < g.total ? 'Nächste Frage' : 'Endstand'}</button>`
    : '<button class="secondary" onclick="send({action:\'game\',cmd:\'next\'})">Auflösen</button>';
  view.innerHTML = `${quizTop(g)}
    <div class="tbar"><div id="tbar-fill"></div></div>
    <div class="quiz-main ${g.phase === 'reveal' ? 'with-side' : ''}">
      <div class="quiz-q"><div class="qtext">${esc(g.question)}</div>${body}</div>${side}
    </div>
    <div class="host-bottom">
      <button class="secondary" onclick="if(confirm('Quiz beenden? Die bisherigen Punkte zählen.')) send({action:'end_game'})">Quiz beenden</button>
      <div class="spacer"></div>${next}
    </div>`;
  tickTimer();
}

function tickTimer() {
  const t = $('timer');
  const fill = $('tbar-fill');
  const now = Date.now();
  if (t && fill) {
    const left = Math.max(0, deadline - now);
    t.textContent = `${Math.ceil(left / 1000)} s`;
    t.classList.toggle('hurry', left < 5000);
    fill.style.width = `${(left / durationMs) * 100}%`;
  } else if (fill && revealDeadline) {
    fill.style.width = '0%';
  }
  const nb = $('next-btn');
  if (nb && revealDeadline) {
    const left = Math.max(0, Math.ceil((revealDeadline - now) / 1000));
    nb.dataset.label = nb.dataset.label || nb.textContent;
    nb.textContent = `${nb.dataset.label} (${left})`;
  }
}
setInterval(tickTimer, 200);

// --- Zustand ------------------------------------------------------------------------------------
function render(s) {
  lastState = s;
  if (s.mode !== 'games' || !s.room) {
    overlay('Spiele-Modus wird beendet …');
    return;
  }
  overlay('');
  const inGame = !!s.game_id && !!s.game;
  $('lobby-view').hidden = inGame;
  $('game-view').hidden = !inGame;
  if (inGame) {
    if (s.game_id === 'quiz') renderQuiz(s.game);
  } else {
    renderLobby(s);
  }
}

function connect() {
  ws = new WebSocket(`ws://${location.host}/ws/host`);
  ws.onopen = () => { downSince = 0; };
  ws.onmessage = (ev) => {
    let msg;
    try { msg = JSON.parse(ev.data); } catch (_) { return; }
    if (msg.type === 'state') render(msg);
    else if (msg.type === 'mode' && msg.mode !== 'games') location.href = UI_URL;
    else if (msg.type === 'notice') notice(msg.message);
    else if (msg.type === 'denied') overlay(msg.message);
  };
  ws.onclose = () => {
    if (!downSince) downSince = Date.now();
    overlay('Verbindung zum Spieldienst weg – verbinde neu …');
    // Spieldienst laenger weg: zurueck zur Waage, damit der Bildschirm nicht auf einer Fehlerseite haengt
    if (Date.now() - downSince > 20000) { location.href = UI_URL; return; }
    setTimeout(connect, 2000);
  };
}

connect();
