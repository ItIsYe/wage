// Spielbildschirm (Pi): Lobby mit Raumcode, QR-Codes, Spielern und Spieleauswahl; danach das laufende Spiel.
// Endet der Spiele-Modus, geht es zurueck zur Waagen-Oberflaeche.
'use strict';

const UI_URL = `http://${location.hostname}:8000/`;
const qr = (text) => `/qr.svg?text=${encodeURIComponent(text)}`;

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
  // 4 Kacheln je Reihe, damit auch lange Namen (bis 16 Zeichen) lesbar bleiben. Freie Plaetze nur bis zum Ende der
  // angefangenen Reihe: bis 8 Spieler bleibt es bei hoechstens zwei Reihen, die Spieleauswahl behaelt ihren Platz.
  const tiles = players.map((p) => `
    <div class="player">
      <span class="dot ${p.connected ? '' : 'off'}"></span>
      <span class="pinfo"><span class="name">${esc(p.name)}</span>${p.score ? `<span class="score">${fmt(p.score)}</span>` : ''}</span>
      <button class="kick" title="Entfernen" onclick="kick('${esc(p.id)}', '${esc(p.name)}')">✕</button>
    </div>`);
  const cols = 4;
  const slots = Math.min(s.room.max, players.length ? Math.ceil(players.length / cols) * cols : cols);
  for (let i = players.length; i < slots; i += 1) tiles.push('<div class="player empty">frei</div>');
  $('players').innerHTML = tiles.join('');

  $('games').innerHTML = (s.games || []).map((g) => `
    <button class="game ${g.available ? '' : 'soon'}" onclick="chooseGame('${esc(g.id)}')">
      <span class="icon">${esc(g.icon)}</span>
      <b>${esc(g.short || g.title)}</b>
      <small>${g.uses_scale ? '<span class="tag">Waage</span> ' : ''}${esc(g.players)}${g.available ? '' : ' · ' + esc(g.note)}</small>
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

// --- Mitspielen waehrend des Spiels: kleine QR-Codes in der unteren Leiste ---------------------
// Ein fester Knoten, der nach jedem Neuzeichnen in die Leiste gehaengt wird (QR-Bilder laden nicht neu).
let joinMini = null;

function updateJoinMini(s) {
  if (!joinMini) {
    joinMini = document.createElement('div');
    joinMini.className = 'join-mini';
    joinMini.innerHTML = `
      <div class="jm" data-part="wifi"><img data-qr="wifi" alt=""><div><b>1 · WLAN</b><span data-f="ssid"></span><span data-f="pw"></span></div></div>
      <div class="jm"><img data-qr="join" alt=""><div><b data-f="step">2 · Mitspielen</b><span>Code <b data-f="code"></b></span><span data-f="url"></span></div></div>`;
  }
  const j = s.join || {};
  const w = j.wifi || {};
  const showWifi = !!(w.active || !w.fallback);
  const q = (sel) => joinMini.querySelector(sel);
  const img = (name, src) => { const el = q(`img[data-qr="${name}"]`); if (el.dataset.src !== src) { el.dataset.src = src; el.src = src; } };
  q('[data-part="wifi"]').style.display = showWifi ? '' : 'none';
  if (showWifi) {
    img('wifi', qr(w.qr_text || ''));
    q('[data-f="ssid"]').textContent = w.ssid || '—';
    q('[data-f="pw"]').textContent = `PW ${w.password || '—'}`;
  }
  img('join', qr(j.url || ''));
  q('[data-f="step"]').textContent = showWifi ? '2 · Mitspielen' : 'Mitspielen';
  q('[data-f="code"]').textContent = (s.room || {}).code || '';
  q('[data-f="url"]').textContent = j.url_short || '';
}

let rulesBtn = null;
function placeRulesButton() {
  if (!rulesBtn) {
    rulesBtn = document.createElement('button');
    rulesBtn.className = 'secondary';
    rulesBtn.textContent = 'Anleitung';
    rulesBtn.addEventListener('click', () => openRules((lastState || {}).game_id));
  }
  const spot = document.querySelector('#game-view .host-bottom .spacer');
  const final = ((lastState || {}).game || {}).phase === 'final';
  if (final || !spot) { rulesBtn.remove(); return; }
  if (rulesBtn.nextSibling !== spot) spot.parentNode.insertBefore(rulesBtn, spot);
}

function placeJoinMini() {
  const spot = document.querySelector('#game-view .host-bottom .spacer');
  if (joinMini && spot && joinMini.parentNode !== spot) spot.appendChild(joinMini);
}

// --- Einstellungen vor dem Start ---------------------------------------------------------------
function chooseGame(id) {
  const g = (lastState && lastState.games || []).find((x) => x.id === id);
  if (!g) return;
  if (!g.available) { notice(`${g.title} ${g.note}.`); return; }
  setupGame = { id, values: {} };
  $('setup-title').textContent = `${g.icon} ${g.title}`;
  $('setup-about').textContent = `${g.about || ''}${g.min_players > 1 ? ` · ab ${g.min_players} Spielern` : ''}`;
  const players = ((lastState.room || {}).players || []).filter((p) => p.connected);
  $('setup-options').innerHTML = (g.options || []).map((o) => {
    if (o.type === 'players') {
      setupGame.values[o.key] = [];
      setupGame.pickCount = o.count;
      return `<div class="setup-row"><div class="setup-label">${esc(o.label)}</div><div class="pick" data-key="${esc(o.key)}">
        ${players.map((p) => `<button data-id="${esc(p.id)}">${esc(p.name)}</button>`).join('')}
        </div></div><div class="setup-hint" id="pick-hint">Keine Auswahl = ${o.count} zufällige Spieler</div>`;
    }
    setupGame.values[o.key] = o.default;
    return `<div class="setup-row"><div class="setup-label">${esc(o.label)}</div><div class="seg" data-key="${esc(o.key)}">
      ${o.choices.map(([v, label]) => `<button class="${v === o.default ? 'on' : ''}" data-value="${esc(v)}">${esc(label)}</button>`).join('')}
    </div></div>`;
  }).join('');
  $('setup-options').querySelectorAll('.pick').forEach((pick) => {
    pick.querySelectorAll('button').forEach((b) => b.addEventListener('click', () => {
      const list = setupGame.values[pick.dataset.key];
      const i = list.indexOf(b.dataset.id);
      if (i >= 0) list.splice(i, 1);
      else {
        if (list.length >= setupGame.pickCount) list.shift();
        list.push(b.dataset.id);
      }
      pick.querySelectorAll('button').forEach((x) => x.classList.toggle('on', list.includes(x.dataset.id)));
      const left = setupGame.pickCount - list.length;
      $('pick-hint').textContent = left > 0
        ? (list.length ? `Noch ${left} wählen – oder zufällig` : `Keine Auswahl = ${setupGame.pickCount} zufällige Spieler`)
        : 'Bereit';
    }));
  });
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
  const values = { ...setupGame.values };
  // Spielerauswahl unvollstaendig: der Spieldienst lost aus
  if (setupGame.pickCount && (values.players || []).length !== setupGame.pickCount) delete values.players;
  send({ action: 'start_game', game: setupGame.id, options: values });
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

function renderFinal(ranking, subtitle) {
  const r = ranking || [];
  const podium = [1, 0, 2].map((i) => (r[i] ? `
    <div class="podium p${i + 1}"><div class="pname">${esc(r[i].name)}</div><div class="ppts">${fmt(r[i].points)}</div>
    <div class="pstep">${r[i].place}</div></div>` : '<div class="podium empty"></div>')).join('');
  const rest = r.slice(3).map((x) => `<li><span>${x.place}. ${esc(x.name)}</span><b>${fmt(x.points)}</b></li>`).join('');
  $('game-view').innerHTML = `
    <div class="host-top"><h1>🏆 Endstand</h1><div class="spacer"></div><span class="muted">${esc(subtitle || '')}</span></div>
    <div></div>
    <div class="final"><div class="podiums">${podium}</div>${rest ? `<ol class="rest">${rest}</ol>` : ''}</div>
    <div class="host-bottom"><div class="spacer"></div>
      <button onclick="send({action:'end_game'})">Zurück zur Lobby</button></div>`;
}

function endButton(label) {
  return `<button class="secondary" onclick="if(confirm('${label} beenden? Die bisherigen Punkte zählen.')) send({action:'end_game'})">${label} beenden</button>`;
}

function renderQuiz(g) {
  const view = $('game-view');
  if (g.phase === 'final') { renderFinal(g.ranking, `${g.total} Fragen`); return; }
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
    else if (DUEL[s.game_id]) renderDuel(s.game, s.game_id);
    else if (s.game_id === 'wheel') renderWheel(s.game);
    else if (s.game_id === 'scale_duel') renderScaleDuel(s.game);
    else if (s.game_id === 'slf') renderSlf(s.game);
    else if (s.game_id === 'draw') renderDraw(s.game);
    else if (s.game_id === 'ships') renderShips(s.game);
    else if (s.game_id === 'wwe') renderWwe(s.game);
    else if (s.game_id === 'buzzer') renderBuzzer(s.game);
    else if (s.game_id === 'timebet') renderTimeBet(s.game);
    else if (s.game_id === 'bluff') renderBluff(s.game);
    else if (s.game_id === 'undercover') renderUndercover(s.game);
    else if (s.game_id === 'tabu') renderTabu(s.game);
    else if (s.game_id === 'potato') renderPotato(s.game);
    else if (s.game_id === 'relay') renderRelay(s.game);
    else if (s.game_id === 'werwolf') renderWerwolf(s.game);
    updateJoinMini(s);
    placeJoinMini();
    placeRulesButton();
  } else {
    closeRules();
    wheelKey = '';
    drawKey = '';
    renderLobby(s);
  }
}

// --- Ton (sounds.js vom Pi) -------------------------------------------------------------------------
// Aus dem Lichtzustand der LEDs (s.light, Zeiten in Unix-Sekunden) und dem Raum: Spieler kommt dazu, Spielstart,
// Countdown (letzte 5 s), Aufloesung, Buzzer, Bombe, Gluecksrad, Nacht (Werwolf), ab an die Waage, Siegerfanfare.
const snd = { ready: false, players: 0, gameId: '', effect: '', key: '', light: {}, lastTick: null,
  nextTick: 0, spinStart: 0, goAt: null, goPlayed: true };

function gameSounds(s) {
  if (!window.Sound) return;
  Sound.configure(s.sound);
  const now = Date.now() / 1000;
  const players = ((s.room || {}).players || []).length;
  const gameId = s.game_id || '';
  const L = s.light || {};
  const effect = L.effect || '';
  const key = L.key || '';
  if (snd.ready) {
    if (players > snd.players) Sound.play('pop', 'games');
    if (gameId && gameId !== snd.gameId) Sound.play('start', 'games');
    const changed = effect !== snd.effect || ((effect === 'flash' || effect === 'boom') && key !== snd.key);
    if (changed) {
      if (effect === 'party') Sound.play('fanfare', 'games');
      else if (effect === 'flash') Sound.play(gameId === 'buzzer' ? 'buzz' : 'reveal', 'games');
      else if (effect === 'boom') Sound.play('boom', 'games');
      else if (effect === 'night') Sound.play('night', 'games');
      else if (effect === 'scale') Sound.play('scale', 'games');
    }
  }
  if (effect === 'spin' && snd.effect !== 'spin') snd.spinStart = now;
  if (effect === 'buzzer' && L.go && (snd.goAt === null || Math.abs(L.go - snd.goAt) > 1)) {
    snd.goAt = L.go;
    snd.goPlayed = now > L.go + 0.5;          // Startsignal schon vorbei (z.B. Seite neu geladen): nicht nachholen
  }
  Object.assign(snd, { ready: true, players, gameId, effect, key, light: L });
}

setInterval(() => {
  if (!window.Sound || !snd.ready) return;
  const L = snd.light;
  const now = Date.now() / 1000;
  if (L.effect === 'countdown' && L.end) {
    const left = L.end - now;
    const sec = Math.ceil(left);
    if (left > 0 && sec <= 5 && sec !== snd.lastTick) {
      snd.lastTick = sec;
      Sound.play(sec <= 1 ? 'tock' : 'tick', 'games');
    }
  } else {
    snd.lastTick = null;
  }
  if (L.effect === 'bomb' && L.end && L.start && now < L.end && now >= snd.nextTick) {
    Sound.play('tick', 'games');                              // tickt immer schneller
    snd.nextTick = now + 0.12 + 0.8 * Math.max(0, (L.end - now) / Math.max(1, L.end - L.start));
  }
  if (L.effect === 'spin' && L.until && now < L.until && now >= snd.nextTick) {
    Sound.play('tick', 'games');                              // Gluecksrad wird langsamer
    const total = Math.max(0.5, L.until - snd.spinStart);
    snd.nextTick = now + 0.05 + 0.4 * Math.min(1, (now - snd.spinStart) / total);
  }
  if (L.effect === 'buzzer' && snd.goAt !== null && !snd.goPlayed && now >= snd.goAt) {
    snd.goPlayed = true;
    Sound.play('go', 'games');
  }
}, 50);

function connect() {
  ws = new WebSocket(`ws://${location.host}/ws/host`);
  ws.onopen = () => { downSince = 0; };
  ws.onmessage = (ev) => {
    let msg;
    try { msg = JSON.parse(ev.data); } catch (_) { return; }
    if (msg.type === 'state') { render(msg); gameSounds(msg); }
    else if (msg.type === 'game_event') drawEvent(msg.event);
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
loadRules().catch(() => {});   // Anleitungen vorab holen, damit der Knopf sofort reagiert
