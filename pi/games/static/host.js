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

// --- Duelle (4 gewinnt, Tic-Tac-Toe) ------------------------------------------------------------
const DUEL = { connect4: { icon: '🔴', title: '4 gewinnt' }, tictactoe: { icon: '❌', title: 'Tic-Tac-Toe' } };

function boardHtml(g, gameId) {
  const win = new Set((g.win_line || []).map(([r, c]) => `${r},${c}`));
  const last = g.last ? `${g.last[0]},${g.last[1]}` : '';
  const ttt = gameId === 'tictactoe';
  let cells = '';
  for (let r = 0; r < g.rows; r += 1) {
    for (let c = 0; c < g.cols; c += 1) {
      const v = g.board[r][c];
      const k = `${r},${c}`;
      const mark = ttt ? (v === 1 ? '✕' : v === 2 ? '◯' : '') : '';
      cells += `<div class="cell ${v ? `p${v}` : ''} ${win.has(k) ? 'win' : ''} ${k === last ? 'last' : ''}">${mark}</div>`;
    }
  }
  return `<div class="board ${ttt ? 'ttt' : 'c4'}" style="--cols:${g.cols}">${cells}</div>`;
}

function duelPlayer(p, i, g) {
  const active = g.turn === p.id;
  const won = g.phase === 'final' && g.match_winner === p.id;
  return `<div class="duelist s${i + 1} ${active ? 'active' : ''} ${won ? 'won' : ''}">
    <div class="disc s${i + 1}"></div>
    <div class="dname">${esc(p.name)}${p.connected ? '' : ' <small>(weg)</small>'}</div>
    <div class="dwins">${g.mode > 1 ? `${p.wins} Sieg${p.wins === 1 ? '' : 'e'}` : ''}</div>
    ${active ? '<div class="dturn">ist dran</div>' : ''}
  </div>`;
}

function renderDuel(g, gameId) {
  const meta = DUEL[gameId];
  const names = Object.fromEntries(g.players.map((p) => [p.id, p.name]));
  deadline = Date.now() + (g.remaining_ms || 0);
  durationMs = g.duration_ms || 1;
  revealDeadline = g.phase === 'round_over' ? Date.now() + (g.pause_ms || 0) : 0;
  let banner = '';
  if (g.phase === 'round_over') {
    banner = g.round_winner ? `${esc(names[g.round_winner])} gewinnt die Runde!` : 'Unentschieden!';
  } else if (g.phase === 'final') {
    const w = g.players.map((p) => p.wins).sort((x, y) => y - x);
    const score = g.mode > 1 ? ` ${w[0]}:${w[1]}` : '';
    banner = g.match_winner ? `🏆 ${esc(names[g.match_winner])} gewinnt${score}!` : `Unentschieden${score}!`;
  } else if (g.auto_move) {
    banner = '<small>Zeit abgelaufen – Zufallszug</small>';
  }
  const timer = g.phase === 'play' ? '<div class="timer" id="timer">–</div>' : '';
  let right;
  if (g.phase === 'final') right = '<button onclick="send({action:\'end_game\'})">Zurück zur Lobby</button>';
  else if (g.phase === 'round_over') right = '<button id="next-btn" onclick="send({action:\'game\',cmd:\'next\'})">Nächste Runde</button>';
  else right = '';
  $('game-view').innerHTML = `
    <div class="host-top"><h1>${meta.icon} ${meta.title}</h1>
      <span class="muted">${g.mode > 1 ? `Runde ${g.round} · ${esc(g.mode_label)}` : ''}</span>
      <div class="spacer"></div>${timer}</div>
    <div class="tbar"><div id="tbar-fill"></div></div>
    <div class="duel-main">
      ${duelPlayer(g.players[0], 0, g)}
      <div class="duel-center">${boardHtml(g, gameId)}<div class="duel-banner">${banner}</div></div>
      ${duelPlayer(g.players[1], 1, g)}
    </div>
    <div class="host-bottom">
      ${g.phase === 'final' ? '' : '<button class="secondary" onclick="if(confirm(\'Spiel beenden? Die bisherigen Punkte zählen.\')) send({action:\'end_game\'})">Spiel beenden</button>'}
      <div class="spacer"></div>${right}
    </div>`;
  tickTimer();
}

// --- Kombi-Spiele mit der Waage (Gluecksrad, Waagen-Duell) ---------------------------------------
const SCALE = { wheel: { icon: '🎡', title: 'Glücksrad' }, scale_duel: { icon: '⚖️', title: 'Waagen-Duell' },
  timebet: { icon: '⏱️', title: 'Zeit-Wette' }, relay: { icon: '🏃', title: 'Team-Staffel' } };
const WHEEL_COLORS = ['#ef4444', '#3b82f6', '#eab308', '#22c55e', '#a855f7', '#f97316', '#06b6d4', '#ec4899', '#84cc16', '#6366f1'];
let wheelRot = 0;
let wheelSpinId = -1;
let wheelKey = '';
let scaleSince = 0;      // lokale Zeit, seit der auf den Lauf gewartet wird

function onlinePill(g) {
  return g.online ? '<span class="pill ok">Waage verbunden</span>'
    : '<span class="pill warn">Waage offline – der Lauf kommt an, sobald sie wieder verbunden ist</span>';
}

function scaleTop(gameId, extra) {
  const m = SCALE[gameId];
  return `<div class="host-top"><h1>${m.icon} ${m.title}</h1><span class="muted">${extra || ''}</span><div class="spacer"></div></div>`;
}

function renderLink(g, gameId) {
  const tiles = g.players.map((p) => `<div class="link-tile ${p.person ? 'ok' : ''}">
      <b>${esc(p.name)}</b><span>${p.person ? `⚖️ ${esc(p.person)}` : '<i class="pulse">wählt noch …</i>'}</span></div>`).join('');
  const linked = g.players.filter((p) => p.person).length;
  const loose = gameId === 'wheel' || gameId === 'timebet' || gameId === 'relay';   // auch ohne alle Zuordnungen startbar
  const canStart = loose ? linked > 0 : g.ready;
  $('game-view').innerHTML = `${scaleTop(gameId, 'Wer ist wer an der Waage?')}
    <div></div>
    <div class="link-main">
      <p class="link-hint">📱 Am Handy die eigene Person der Waage wählen oder neu anlegen –<br>so landen die Läufe in der richtigen Bestenliste.</p>
      <div class="link-grid">${tiles}</div>
    </div>
    <div class="host-bottom">
      <button class="secondary" onclick="send({action:'end_game'})">Abbrechen</button>
      <div class="spacer"></div>
      <span class="muted">${linked}/${g.players.length} bereit</span>
      <button ${canStart ? '' : 'disabled'} onclick="send({action:'game',cmd:'start'})">${loose && !g.ready ? 'Ohne die anderen los' : 'Los'}</button>
    </div>`;
}

function wheelSvg(segments) {
  const n = segments.length;
  const R = 150;
  const seg = 360 / n;
  const pt = (deg, r) => {
    const rad = ((deg - 90) * Math.PI) / 180;
    return [160 + r * Math.cos(rad), 160 + r * Math.sin(rad)];
  };
  let parts = '';
  segments.forEach((sgm, i) => {
    const a0 = i * seg;
    const a1 = (i + 1) * seg;
    const color = WHEEL_COLORS[i % WHEEL_COLORS.length];
    if (n === 1) {
      parts += `<circle cx="160" cy="160" r="${R}" fill="${color}"/>`;
    } else {
      const [x0, y0] = pt(a0, R);
      const [x1, y1] = pt(a1, R);
      parts += `<path d="M160 160 L${x0} ${y0} A${R} ${R} 0 ${seg > 180 ? 1 : 0} 1 ${x1} ${y1} Z" fill="${color}" stroke="#0b0f1a" stroke-width="2"/>`;
    }
    const mid = a0 + seg / 2;
    const [tx, ty] = pt(mid, R * 0.62);
    const name = sgm.name.length > 10 ? `${sgm.name.slice(0, 9)}…` : sgm.name;
    parts += `<text x="${tx}" y="${ty}" transform="rotate(${mid - 90} ${tx} ${ty})" text-anchor="middle" dominant-baseline="middle">${esc(name)}</text>`;
  });
  return `<svg viewBox="0 0 320 320" class="wheel-svg"><g id="wheel-g" style="transform-origin:160px 160px;transform:rotate(${wheelRot}deg)">${parts}</g>
    <circle cx="160" cy="160" r="22" fill="#0b0f1a" stroke="#fff" stroke-width="3"/></svg>`;
}

function spinWheel(g) {
  const n = g.segments.length;
  const i = g.segments.findIndex((x) => x.id === g.target);
  const target = (i + g.offset) * (360 / n);
  const base = Math.ceil((wheelRot + 1800 + target) / 360) * 360;
  wheelRot = base - target;
  const el = $('wheel-g');
  if (!el) return;
  const ms = Math.max(800, g.spin_ms || 0);
  el.style.transition = 'none';
  void el.getBoundingClientRect();
  el.style.transition = `transform ${ms}ms cubic-bezier(.12,.6,.1,1)`;
  el.style.transform = `rotate(${wheelRot}deg)`;
}

function renderWheel(g) {
  if (g.phase === 'link') { wheelKey = ''; renderLink(g, 'wheel'); return; }
  const segKey = `${g.spin_id || 0}:${(g.segments || []).map((x) => x.id).join(',')}`;
  if (!$('wheel-box') || wheelKey !== segKey) {
    // Rad nur neu zeichnen, wenn sich die Felder aendern - sonst springt die Drehung
    const keepRot = wheelRot;
    $('game-view').innerHTML = `${scaleTop('wheel', g.pool === 'last3' ? 'Die 3 Letzten der Gesamtwertung' : 'Alle Spieler')}
      <div></div>
      <div class="wheel-layout">
        <div class="wheel-wrap"><div class="wheel-pointer">▼</div><div id="wheel-box"></div></div>
        <div class="wheel-side"><div id="wheel-banner" class="wheel-banner"></div><div id="wheel-hist"></div></div>
      </div>
      <div class="host-bottom" id="wheel-bottom"></div>`;
    wheelRot = keepRot;
    $('wheel-box').innerHTML = (g.segments || []).length ? wheelSvg(g.segments) : '<div class="muted">Niemand auf dem Rad – erst Personen zuordnen.</div>';
    wheelKey = segKey;
  }
  if (g.phase === 'spin' && g.spin_id !== wheelSpinId) {
    wheelSpinId = g.spin_id;
    requestAnimationFrame(() => spinWheel(g));
  }
  let banner;
  if (g.phase === 'ready') banner = '<div class="big-line">Wer muss an die Waage?</div>';
  else if (g.phase === 'spin') banner = '<div class="big-line pulse">Das Rad dreht sich …</div>';
  else if (g.phase === 'go') {
    scaleSince = Date.now() - (g.waiting_s || 0) * 1000;
    banner = `<div class="big-line">👉 ${esc(g.target_name)} an die Waage!</div>
      <div class="muted">Warte auf den Lauf … <span id="wait-s"></span></div>${onlinePill(g)}`;
  } else {
    const r = g.result || {};
    banner = `<div class="muted">${esc(r.name)}</div><div class="result-time">${esc(r.time)}</div>
      ${r.best ? '<div class="best">🏆 Neue Bestzeit!</div>' : ''}`;
  }
  $('wheel-banner').innerHTML = banner;
  $('wheel-hist').innerHTML = (g.history || []).length
    ? `<h2>Zuletzt</h2><ul>${g.history.map((h) => `<li><span>${esc(h.name)}</span><b>${esc(h.time)}</b></li>`).join('')}</ul>` : '';
  const spinBtn = `<button ${g.phase === 'spin' ? 'disabled' : ''} onclick="send({action:'game',cmd:'spin'})">${g.phase === 'ready' ? 'Drehen' : 'Nochmal drehen'}</button>`;
  $('wheel-bottom').innerHTML = `<button class="secondary" onclick="send({action:'end_game'})">Spiel beenden</button>
    <div class="spacer"></div>${g.phase === 'go' ? '<button class="secondary" onclick="send({action:\'game\',cmd:\'skip\'})">Überspringen</button>' : ''}${spinBtn}`;
  placeJoinMini();
  tickWait();
}

function renderScaleDuel(g) {
  if (g.phase === 'link') { renderLink(g, 'scale_duel'); return; }
  const cards = g.players.map((p) => {
    const atScale = g.current === p.id && g.phase === 'turn';
    const won = g.winner === p.id;
    const state = p.done ? `<div class="result-time small">${esc(p.time || '–')}</div>`
      : (atScale ? '<div class="pulse at-scale">an der Waage …</div>' : '<div class="muted">wartet</div>');
    return `<div class="sd-card ${atScale ? 'active' : ''} ${won ? 'won' : ''}"><div class="dname">${esc(p.name)}</div>${state}</div>`;
  }).join('<div class="sd-vs">VS</div>');
  const names = Object.fromEntries(g.players.map((p) => [p.id, p.name]));
  let banner = '';
  if (g.phase === 'turn') {
    scaleSince = Date.now() - (g.waiting_s || 0) * 1000;
    banner = `<div class="big-line">👉 ${esc(names[g.current])} an die Waage!</div>
      <div class="muted">Warte auf den Lauf … <span id="wait-s"></span></div>${onlinePill(g)}`;
  } else if (g.phase === 'between') {
    revealDeadline = Date.now() + (g.next_ms || 0);
    banner = `<div class="big-line">Gleich ist ${esc(g.players[1].name)} dran</div>`;
  } else if (g.phase === 'final') {
    const w = g.players.find((p) => p.id === g.winner);
    banner = w ? `<div class="big-line">🏆 ${esc(w.name)} gewinnt mit ${esc(w.time)}!</div>` : '<div class="big-line">Unentschieden!</div>';
  }
  let right = '';
  if (g.phase === 'turn') right = '<button class="secondary" onclick="if(confirm(\'Überspringen? Wer nicht misst, hat keine Zeit.\')) send({action:\'game\',cmd:\'skip\'})">Überspringen</button>';
  else if (g.phase === 'between') right = '<button id="next-btn" onclick="send({action:\'game\',cmd:\'next\'})">Weiter</button>';
  else if (g.phase === 'final') right = '<button onclick="send({action:\'end_game\'})">Zurück zur Lobby</button>';
  $('game-view').innerHTML = `${scaleTop('scale_duel', 'Wer ist schneller?')}
    <div></div>
    <div class="sd-main"><div class="sd-cards">${cards}</div><div class="sd-banner">${banner}</div></div>
    <div class="host-bottom">${g.phase === 'final' ? '' : '<button class="secondary" onclick="send({action:\'end_game\'})">Spiel beenden</button>'}<div class="spacer"></div>${right}</div>`;
  tickWait();
  tickTimer();
}

function tickWait() {
  const el = $('wait-s');
  if (el && scaleSince) el.textContent = `${Math.floor((Date.now() - scaleSince) / 1000)} s`;
}
setInterval(tickWait, 500);

// --- Stadt-Land-Fluss ------------------------------------------------------------------------------
let slfKey = '';

function renderSlf(g) {
  if (g.phase === 'final') { slfKey = ''; renderFinal(g.ranking, `${g.rounds} Runden`); return; }
  const top = `<div class="host-top"><h1>🌍 Stadt-Land-Fluss</h1><span class="muted">Runde ${g.round}/${g.rounds} · ${esc(g.set_label)}</span>
    <div class="spacer"></div>${g.phase === 'write' ? '<div class="timer" id="timer">–</div>' : ''}</div>`;
  if (g.phase === 'write') {
    deadline = Date.now() + (g.remaining_ms || 0);
    durationMs = g.duration_ms || 1;
    const prog = (g.progress || []).map((p) => `<li><span class="dot ${p.connected ? '' : 'off'}"></span><span class="pn">${esc(p.name)}</span>
      <span class="pbar"><i style="width:${(p.filled / g.categories.length) * 100}%"></i></span><b>${p.filled}/${g.categories.length}</b></li>`).join('');
    $('game-view').innerHTML = `${top}<div class="tbar"><div id="tbar-fill"></div></div>
      <div class="slf-write">
        <div class="slf-letter">${esc(g.letter)}</div>
        <div class="slf-side">
          <div class="slf-cats">${g.categories.map((c) => `<span>${esc(c)}</span>`).join('')}</div>
          ${g.stopped_by ? `<div class="slf-stop">✋ ${esc(g.stopped_by)} hat Stopp gerufen!</div>` : '<div class="muted">📱 Alle schreiben am Handy – wer fertig ist, ruft Stopp.</div>'}
          <ul class="slf-prog">${prog}</ul>
        </div>
      </div>
      <div class="host-bottom">${endButton('Spiel')}<div class="spacer"></div>
        <button class="secondary" onclick="send({action:'game',cmd:'next'})">Runde beenden</button></div>`;
    tickTimer();
    return;
  }
  if (g.phase === 'review') {
    const tiles = g.entries.map((e) => `<button class="slf-entry ${e.valid ? '' : 'bad'} ${e.answer ? '' : 'empty'}"
        onclick="send({action:'game',cmd:'toggle',player:'${esc(e.player)}'})" ${e.answer ? '' : 'disabled'}>
        <small>${esc(e.name)}</small><b>${esc(e.answer || '—')}</b>${e.double ? '<i>doppelt</i>' : ''}</button>`).join('');
    const last = g.review_index + 1 >= g.categories.length;
    $('game-view').innerHTML = `${top}<div></div>
      <div class="slf-review">
        <div class="slf-rhead"><span class="slf-mini">${esc(g.letter)}</span><b>${esc(g.category)}</b>
          <span class="muted">${g.review_index + 1}/${g.categories.length} · antippen = gültig/ungültig</span></div>
        <div class="slf-entries">${tiles || '<div class="muted">Keine Antworten</div>'}</div>
      </div>
      <div class="host-bottom">${endButton('Spiel')}<div class="spacer"></div>
        <button onclick="send({action:'game',cmd:'next'})">${last ? 'Auswerten' : 'Nächste Kategorie'}</button></div>`;
    return;
  }
  // Rundenstand
  const rows = g.ranking.map((r) => `<li><span>${r.place}. ${esc(r.name)}</span><span class="plus">+${fmt(r.round)}</span><b>${fmt(r.points)}</b></li>`).join('');
  $('game-view').innerHTML = `${top}<div></div>
    <div class="slf-standing"><h2>Stand nach Runde ${g.round}</h2><ul>${rows}</ul></div>
    <div class="host-bottom">${endButton('Spiel')}<div class="spacer"></div>
      <button onclick="send({action:'game',cmd:'next'})">Nächste Runde</button></div>`;
}

// --- Montagsmaler -----------------------------------------------------------------------------------
const PALETTE = ['#111827', '#ef4444', '#2563eb', '#16a34a', '#facc15', '#f97316', '#9333ea', '#ffffff'];
const WIDTHS = [4, 10, 28];          // in 1/1000 der Bildbreite
let drawStrokes = [];
let drawKey = '';
let feedLines = [];

function canvasPaint(cv, strokes) {
  const ctx = cv.getContext('2d');
  ctx.fillStyle = '#ffffff';
  ctx.fillRect(0, 0, cv.width, cv.height);
  strokes.forEach((st) => paintStroke(cv, st, 0));
}

function paintStroke(cv, st, from) {
  const ctx = cv.getContext('2d');
  const sx = cv.width / 1000;
  const sy = cv.height / 1000;
  ctx.strokeStyle = PALETTE[st.c] || '#111827';
  ctx.fillStyle = ctx.strokeStyle;
  ctx.lineWidth = (WIDTHS[st.w] || 10) * sx;
  ctx.lineCap = 'round';
  ctx.lineJoin = 'round';
  const p = st.p;
  if (p.length === 2 && from === 0) {
    ctx.beginPath(); ctx.arc(p[0] * sx, p[1] * sy, ctx.lineWidth / 2, 0, Math.PI * 2); ctx.fill();
    return;
  }
  const start = Math.max(0, from - 2);
  ctx.beginPath();
  ctx.moveTo(p[start] * sx, p[start + 1] * sy);
  for (let i = start + 2; i < p.length; i += 2) ctx.lineTo(p[i] * sx, p[i + 1] * sy);
  ctx.stroke();
}

function drawEvent(e) {
  const cv = $('draw-canvas');
  if (e.kind === 'clear') { drawStrokes = []; if (cv) canvasPaint(cv, drawStrokes); return; }
  if (e.kind === 'undo') { drawStrokes.pop(); if (cv) canvasPaint(cv, drawStrokes); return; }
  if (e.kind === 'stroke') {
    let st = drawStrokes[drawStrokes.length - 1];
    let from = 0;
    if (e.start || !st || st.id !== e.id) {
      st = { id: e.id, c: e.c || 0, w: e.w === undefined ? 1 : e.w, p: [] };
      drawStrokes.push(st);
    } else {
      from = st.p.length;
    }
    st.p.push(...e.p);
    if (cv) paintStroke(cv, st, from);
    return;
  }
  if (e.kind === 'feed') {
    feedLines.push(e.right ? `<li class="right">✓ ${esc(e.name)} hat es!</li>` : `<li><b>${esc(e.name)}:</b> ${esc(e.text)}</li>`);
    feedLines = feedLines.slice(-9);
    const f = $('draw-feed');
    if (f) f.innerHTML = feedLines.join('');
  }
}

function renderDraw(g) {
  if (g.phase === 'final') { drawKey = ''; renderFinal(g.ranking, 'Montagsmaler'); return; }
  const key = `${g.turn}:${g.phase}`;
  if (g.strokes) drawStrokes = g.strokes.map((st) => ({ ...st, p: [...st.p] }));
  if (key !== drawKey && g.phase === 'choose') feedLines = [];
  drawKey = key;
  deadline = Date.now() + (g.remaining_ms || 0);
  durationMs = g.duration_ms || 1;
  revealDeadline = g.phase === 'reveal' ? Date.now() + (g.reveal_ms || 0) : 0;
  const top = `<div class="host-top"><h1>🎨 Montagsmaler</h1><span class="muted">Bild ${g.turn}/${g.turns} · ${esc(g.drawer_name)} malt</span>
    <div class="spacer"></div>${g.phase !== 'reveal' ? '<div class="timer" id="timer">–</div>' : ''}</div>`;
  if (g.phase === 'choose') {
    $('game-view').innerHTML = `${top}<div class="tbar"><div id="tbar-fill"></div></div>
      <div class="center-msg"><div class="big-line">✏️ ${esc(g.drawer_name)} sucht sich ein Wort aus …</div>
      <div class="muted">Gleich wird gemalt – ratet am Handy!</div></div>
      <div class="host-bottom">${endButton('Spiel')}<div class="spacer"></div></div>`;
    tickTimer();
    return;
  }
  let side;
  if (g.phase === 'draw') {
    side = `<div class="hint">${esc(g.hint)}</div>
      <div class="muted">${g.guessed.length}/${g.guessers} haben es</div>
      <ul class="draw-feed" id="draw-feed">${feedLines.join('')}</ul>`;
  } else {
    const rows = (g.round || []).map((x) => `<li><span>${esc(x.name)}</span><b class="plus">+${fmt(x.points)}</b></li>`).join('');
    side = `<div class="muted">Das Wort war</div><div class="word-reveal">${esc(g.word)}</div>
      <ul class="draw-feed">${rows || '<li class="muted">Keiner hat es erraten</li>'}
      ${g.drawer_points ? `<li><span>${esc(g.drawer_name)} (Maler)</span><b class="plus">+${fmt(g.drawer_points)}</b></li>` : ''}</ul>`;
  }
  const next = g.phase === 'reveal'
    ? '<button id="next-btn" onclick="send({action:\'game\',cmd:\'next\'})">Weiter</button>'
    : '<button class="secondary" onclick="send({action:\'game\',cmd:\'next\'})">Auflösen</button>';
  $('game-view').innerHTML = `${top}<div class="tbar"><div id="tbar-fill"></div></div>
    <div class="draw-main"><canvas id="draw-canvas" width="640" height="480"></canvas><div class="draw-side">${side}</div></div>
    <div class="host-bottom">${endButton('Spiel')}<div class="spacer"></div>${next}</div>`;
  canvasPaint($('draw-canvas'), drawStrokes);
  tickTimer();
}

// --- Schiffe versenken ---------------------------------------------------------------------------------
function shipGrid(n, board, fleetCells, cls) {
  const sunk = new Set((board.sunk || []).flat());
  const ships = new Set(fleetCells || []);
  let cells = '';
  for (let i = 0; i < n * n; i += 1) {
    const shot = board.shots[String(i)];
    let c = 'sea';
    if (ships.has(i)) c += ' ship';
    if (sunk.has(i)) c += ' sunk';
    if (shot === true) c += ' hit';
    else if (shot === false) c += ' miss';
    cells += `<div class="${c}"></div>`;
  }
  return `<div class="sgrid ${cls || ''}" style="--n:${n}">${cells}</div>`;
}

function renderShips(g) {
  const names = Object.fromEntries(g.players.map((p) => [p.id, p.name]));
  deadline = Date.now() + (g.remaining_ms || 0);
  durationMs = g.duration_ms || 1;
  const top = `<div class="host-top"><h1>🚢 Schiffe versenken</h1><span class="muted">${esc(g.size_label)}</span>
    <div class="spacer"></div>${g.phase !== 'final' ? '<div class="timer" id="timer">–</div>' : ''}</div>`;
  if (g.phase === 'place') {
    const cards = g.players.map((p) => `<div class="sd-card ${p.ready ? 'won' : ''}"><div class="dname">${esc(p.name)}</div>
      <div class="${p.ready ? '' : 'pulse at-scale'}">${p.ready ? '✓ bereit' : 'stellt die Flotte auf …'}</div></div>`).join('<div class="sd-vs">VS</div>');
    $('game-view').innerHTML = `${top}<div class="tbar"><div id="tbar-fill"></div></div>
      <div class="sd-main"><div class="sd-cards">${cards}</div><div class="muted">Die Flotte wird am Handy aufgestellt – auf dem Bildschirm bleibt sie geheim.</div></div>
      <div class="host-bottom">${endButton('Spiel')}<div class="spacer"></div>
        <button class="secondary" onclick="send({action:'game',cmd:'next'})">Los geht's</button></div>`;
    tickTimer();
    return;
  }
  let banner = '';
  if (g.phase === 'final') banner = `🏆 ${esc(names[g.winner] || '')} hat alle Schiffe versenkt!`;
  else if (g.last) {
    const who = esc(g.players[g.last.by].name);
    banner = g.last.sunk ? `💥 ${who}: Versenkt! (${g.last.sunk}er)` : g.last.hit ? `🔥 ${who}: Treffer – nochmal!` : `🌊 ${who}: Wasser`;
    if (g.auto_shot) banner += ' <small>(Zufallsschuss)</small>';
  }
  const boards = g.players.map((p, i) => {
    const fleet = g.fleets ? g.fleets[1 - i].flat() : null;     // am Ende: Flotte des Gegners aufdecken
    return `<div class="sboard ${g.turn === p.id ? 'active' : ''}">
      <div class="sbhead"><b>${esc(p.name)}</b> schießt <span class="muted">· noch ${g.boards[i].left} Schiff${g.boards[i].left === 1 ? '' : 'e'}</span></div>
      ${shipGrid(g.n, g.boards[i], fleet, '')}</div>`;
  }).join('');
  $('game-view').innerHTML = `${top}<div class="tbar"><div id="tbar-fill"></div></div>
    <div class="ships-main"><div class="ships-boards">${boards}</div><div class="duel-banner">${banner}</div></div>
    <div class="host-bottom">${g.phase === 'final' ? '' : endButton('Spiel')}<div class="spacer"></div>
      ${g.phase === 'final' ? '<button onclick="send({action:\'end_game\'})">Zurück zur Lobby</button>' : ''}</div>`;
  tickTimer();
}

// --- Wer wuerde eher ...? ------------------------------------------------------------------------------
const wweText = (q) => String(q || '').replace(/^…\s*/, '');

function renderWwe(g) {
  if (g.phase === 'final') {
    renderFinal(g.ranking, g.most_named && g.most_named.length
      ? `Am häufigsten genannt: ${g.most_named.join(', ')} (${g.most_votes}×)` : `${g.total} Fragen`);
    return;
  }
  const q = `<div class="wwe-q"><small>Wer würde eher …</small>${esc(wweText(g.question))}</div>`;
  const top = `<div class="host-top"><h1>🤔 Wer würde eher …?</h1><span class="muted">Frage ${g.index}/${g.total}</span>
    <div class="spacer"></div>${g.phase === 'question' ? `<span class="answered">${g.answered}/${g.expected} abgestimmt</span><div class="timer" id="timer">–</div>` : ''}</div>`;
  if (g.phase === 'question') {
    deadline = Date.now() + (g.remaining_ms || 0);
    durationMs = g.duration_ms || 1;
    revealDeadline = 0;
    const tiles = g.players.map((p) => `<span class="wwe-tile ${p.voted ? 'ok' : ''} ${p.connected ? '' : 'off'}">${esc(p.name)}${p.voted ? ' ✓' : ''}</span>`).join('');
    $('game-view').innerHTML = `${top}<div class="tbar"><div id="tbar-fill"></div></div>
      <div class="wwe-main">${q}<div class="muted">📱 Am Handy für einen Mitspieler stimmen</div><div class="wwe-tiles">${tiles}</div></div>
      <div class="host-bottom">${endButton('Spiel')}<div class="spacer"></div>
        <button class="secondary" onclick="send({action:'game',cmd:'next'})">Auflösen</button></div>`;
    tickTimer();
    return;
  }
  revealDeadline = Date.now() + (g.next_ms || 0);
  const rows = g.result.rows.filter((r) => r.votes > 0);
  const max = Math.max(1, ...rows.map((r) => r.votes));
  const bars = rows.map((r) => `<li class="${g.result.top.includes(r.name) ? 'top' : ''}"><span class="wn">${esc(r.name)}</span>
      <span class="wbar"><i style="width:${(r.votes / max) * 100}%"></i></span><b>${r.votes}</b></li>`).join('');
  const head = g.result.top.length ? `👉 ${esc(g.result.top.join(' & '))}` : 'Keine Stimmen';
  $('game-view').innerHTML = `${top}<div></div>
    <div class="wwe-main">${q}<div class="big-line">${head}</div><ul class="wwe-bars">${bars}</ul>
      <div class="muted">Wer mit der Mehrheit gestimmt hat: +100</div></div>
    <div class="host-bottom">${endButton('Spiel')}<div class="spacer"></div>
      <button id="next-btn" onclick="send({action:'game',cmd:'next'})">${g.index < g.total ? 'Nächste Frage' : 'Endstand'}</button></div>`;
  tickTimer();
}

// --- Reaktions-Buzzer --------------------------------------------------------------------------------
function renderBuzzer(g) {
  if (g.phase === 'final') {
    renderFinal(g.ranking, g.best ? `Schnellste Reaktion: ${g.best.name} (${g.best.ms} ms)` : `${g.rounds} Runden`);
    return;
  }
  const top = `<div class="host-top"><h1>⚡ Reaktions-Buzzer</h1><span class="muted">Runde ${g.round}/${g.rounds}</span><div class="spacer"></div></div>`;
  const fs = g.false_starts.length ? `<div class="bz-false">Fehlstart: ${esc(g.false_starts.join(', '))}</div>` : '';
  let main;
  let right = '';
  if (g.phase === 'armed') {
    revealDeadline = 0;
    main = `<div class="bz-area armed"><div class="bz-big">Achtung …</div><div class="bz-sub">Erst drücken, wenn es grün wird!</div>${fs}</div>`;
  } else if (g.phase === 'go') {
    main = `<div class="bz-area go"><div class="bz-big">JETZT!</div><div class="bz-sub">${g.pressed}/${g.expected} gedrückt</div>${fs}</div>`;
    right = '<button class="secondary" onclick="send({action:\'game\',cmd:\'next\'})">Auswerten</button>';
  } else {
    revealDeadline = Date.now() + (g.next_ms || 0);
    const rows = g.results.map((r) => `<li class="${r.false ? 'bad' : (r.place === 1 ? 'first' : '')}">
        <span>${r.false ? '✋' : `${r.place}.`} ${esc(r.name)}</span><span class="ms">${r.false ? 'Fehlstart' : `${r.ms} ms`}</span>
        <b class="${r.points > 0 ? 'plus' : ''}">${r.points > 0 ? '+' : ''}${fmt(r.points)}</b></li>`).join('');
    main = `<div class="bz-result"><ul>${rows || '<li class="muted">Niemand hat gedrückt</li>'}</ul></div>`;
    right = `<button id="next-btn" onclick="send({action:'game',cmd:'next'})">${g.round < g.rounds ? 'Nächste Runde' : 'Endstand'}</button>`;
  }
  $('game-view').innerHTML = `${top}<div></div>${main}
    <div class="host-bottom">${endButton('Spiel')}<div class="spacer"></div>${right}</div>`;
  tickTimer();
}

// --- Zeit-Wette ---------------------------------------------------------------------------------------
function renderTimeBet(g) {
  if (g.phase === 'link') { renderLink(g, 'timebet'); return; }
  if (g.phase === 'final') { renderFinal(g.ranking, `${g.rounds} Läufe`); return; }
  const timer = g.phase === 'bet' ? '<div class="timer" id="timer">–</div>' : '';
  const top = `<div class="host-top"><h1>⏱️ Zeit-Wette</h1><span class="muted">Lauf ${g.round}/${g.rounds}</span><div class="spacer"></div>${timer}</div>`;
  const hints = [g.best ? `Bestzeit ${esc(g.best)}` : 'noch keine Bestzeit', g.last ? `zuletzt ${esc(g.last)}` : ''].filter(Boolean).join(' · ');
  const skip = '<button class="secondary" onclick="send({action:\'game\',cmd:\'skip\'})">Anderer Läufer</button>';
  let main;
  let right = '';
  if (g.phase === 'bet') {
    deadline = Date.now() + (g.remaining_ms || 0);
    durationMs = g.duration_ms || 1;
    revealDeadline = 0;
    const tiles = g.bettors.map((b) => `<span class="wwe-tile ${b.done ? 'ok' : ''}">${esc(b.name)}${b.done ? ' ✓' : ''}</span>`).join('');
    main = `<div class="tb-main"><div class="big-line">Wie schnell ist ${esc(g.runner_name)}?</div><div class="muted">${hints}</div>
      <div class="muted">📱 Alle anderen tippen ihre Schätzung am Handy</div><div class="wwe-tiles">${tiles}</div></div>`;
    right = `${skip}<button onclick="send({action:'game',cmd:'next'})">Wetten schließen</button>`;
  } else if (g.phase === 'go') {
    scaleSince = Date.now() - (g.waiting_s || 0) * 1000;
    const n = g.bettors.filter((b) => b.done).length;
    main = `<div class="tb-main"><div class="big-line">👉 ${esc(g.runner_name)} an die Waage!</div>
      <div class="muted">${n} Tipp${n === 1 ? '' : 's'} abgegeben · Warte auf den Lauf … <span id="wait-s"></span></div>${onlinePill(g)}</div>`;
    right = skip;
  } else {
    revealDeadline = Date.now() + (g.next_ms || 0);
    const r = g.result;
    const rows = r.rows.map((x) => `<li class="${x.place === 1 ? 'first' : ''}"><span>${x.place}. ${esc(x.name)}${x.exact ? ' ⭐' : ''}</span>
      <span class="ms">${esc(x.bet_text)}</span><span class="ms">±${esc(x.diff_text)}</span><b class="${x.points ? 'plus' : ''}">${x.points ? '+' + fmt(x.points) : '0'}</b></li>`).join('');
    main = `<div class="tb-main"><div class="muted">${esc(r.name)}</div><div class="result-time">${esc(r.time)}</div>
      ${r.best ? '<div class="pill ok">🏆 Neue Bestzeit!</div>' : ''}
      <div class="bz-result four"><ul>${rows || '<li class="muted">Keine Tipps</li>'}</ul></div></div>`;
    right = `<button id="next-btn" onclick="send({action:'game',cmd:'next'})">${g.round < g.rounds ? 'Nächster Lauf' : 'Endstand'}</button>`;
  }
  $('game-view').innerHTML = `${top}${g.phase === 'bet' ? '<div class="tbar"><div id="tbar-fill"></div></div>' : '<div></div>'}${main}
    <div class="host-bottom">${endButton('Spiel')}<div class="spacer"></div>${right}</div>`;
  tickWait();
  tickTimer();
}

// --- Bluff-Quiz -----------------------------------------------------------------------------------
const LETTERS = 'ABCDEFGHIJKL';

function progressTiles(list) {
  return `<div class="wwe-tiles">${(list || []).map((p) => `<span class="wwe-tile ${p.done ? 'ok' : ''} ${p.connected === false ? 'off' : ''}">${esc(p.name)}${p.done ? ' ✓' : ''}</span>`).join('')}</div>`;
}

function renderBluff(g) {
  if (g.phase === 'final') { renderFinal(g.ranking, `${g.total} Fragen`); return; }
  const running = g.phase === 'write' || g.phase === 'vote';
  const top = `<div class="host-top"><h1>🤥 Bluff-Quiz</h1><span class="muted">Frage ${g.index}/${g.total}</span><div class="spacer"></div>
    ${running ? '<div class="timer" id="timer">–</div>' : ''}</div>`;
  const q = `<div class="bl-q">${esc(g.question)}</div>`;
  let main;
  let right;
  if (running) {
    deadline = Date.now() + (g.remaining_ms || 0);
    durationMs = g.duration_ms || 1;
    revealDeadline = 0;
  }
  if (g.phase === 'write') {
    main = `<div class="wwe-main">${q}<div class="muted">📱 Denkt euch am Handy eine glaubhafte falsche Antwort aus</div>${progressTiles(g.progress)}</div>`;
    right = '<button class="secondary" onclick="send({action:\'game\',cmd:\'next\'})">Zur Abstimmung</button>';
  } else if (g.phase === 'vote') {
    const opts = g.options.map((o, i) => `<div class="bl-opt"><span class="bl-l">${LETTERS[i]}</span><span>${esc(o)}</span></div>`).join('');
    main = `<div class="wwe-main">${q}<div class="bl-opts">${opts}</div><div class="muted">📱 Welche Antwort ist die echte?</div>${progressTiles(g.progress)}</div>`;
    right = '<button class="secondary" onclick="send({action:\'game\',cmd:\'next\'})">Auflösen</button>';
  } else {
    revealDeadline = Date.now() + (g.next_ms || 0);
    const opts = g.options.map((o, i) => {
      const who = o.truth ? '✓ Die Wahrheit' : (o.house ? 'Lüge vom Pi' : `Lüge von ${esc(o.authors.join(' & '))}`);
      return `<div class="bl-opt ${o.truth ? 'truth' : ''}"><span class="bl-l">${LETTERS[i]}</span><span class="bl-t">${esc(o.text)}<small>${who}</small></span>
        <span class="bl-v">${o.voters.length ? esc(o.voters.join(', ')) : '–'}</span></div>`;
    }).join('');
    const rows = (g.round || []).slice(0, 6).map((r) => `<li><span>${esc(r.name)}</span><b class="plus">+${fmt(r.points)}</b></li>`).join('');
    main = `<div class="quiz-main with-side"><div class="wwe-main" style="justify-content:flex-start">${q}<div class="bl-opts rev">${opts}</div></div>
      <div class="round-side"><h2>Diese Runde</h2><ul>${rows || '<li class="muted">keine Punkte</li>'}</ul></div></div>`;
    right = `<button id="next-btn" onclick="send({action:'game',cmd:'next'})">${g.index < g.total ? 'Nächste Frage' : 'Endstand'}</button>`;
  }
  $('game-view').innerHTML = `${top}${running ? '<div class="tbar"><div id="tbar-fill"></div></div>' : '<div></div>'}${main}
    <div class="host-bottom">${endButton('Spiel')}<div class="spacer"></div>${right}</div>`;
  tickTimer();
}

// --- Undercover --------------------------------------------------------------------------------------
const UC_ROLE = { civil: 'Bürger', undercover: 'Undercover' };

function renderUndercover(g) {
  if (g.phase === 'final') {
    const team = g.winner === 'civil' ? 'Die Bürger gewinnen' : 'Die Undercover gewinnen';
    renderFinal(g.ranking, `${team} · Bürger: ${g.words.civil} · Undercover: ${g.words.undercover} (${g.undercover.join(', ')})`);
    return;
  }
  const out = g.out.length ? `<div class="muted">Raus: ${g.out.map((o) => `${esc(o.name)} (${UC_ROLE[o.role]})`).join(', ')}</div>` : '';
  const top = `<div class="host-top"><h1>🕵️ Undercover</h1><span class="muted">Runde ${g.round} · ${g.undercover_count} Undercover im Spiel</span>
    <div class="spacer"></div>${g.phase === 'vote' ? `<span class="answered">${g.answered}/${g.expected} abgestimmt</span><div class="timer" id="timer">–</div>` : ''}</div>`;
  let main;
  let right;
  if (g.phase === 'hints') {
    revealDeadline = 0;
    const order = g.order.map((p, i) => `<li class="${p.connected ? '' : 'off'}"><span class="uc-n">${i + 1}</span>${esc(p.name)}</li>`).join('');
    main = `<div class="wwe-main"><div class="big-line">🗣️ Reihum ein Hinweiswort laut sagen</div>
      <div class="muted">Nicht zu deutlich – sonst erraten die Undercover euer Wort. Wer ist anders?</div>
      <ol class="uc-order">${order}</ol>${out}</div>`;
    right = '<button onclick="send({action:\'game\',cmd:\'vote\'})">Abstimmen</button>';
  } else if (g.phase === 'vote') {
    deadline = Date.now() + (g.remaining_ms || 0);
    durationMs = g.duration_ms || 1;
    revealDeadline = 0;
    main = `<div class="wwe-main"><div class="big-line">📱 Wer ist Undercover?</div><div class="muted">Am Handy abstimmen – wer die meisten Stimmen hat, fliegt raus.</div>
      ${progressTiles(g.order.map((p) => ({ name: p.name, done: p.voted, connected: p.connected })))}${out}</div>`;
    right = '<button class="secondary" onclick="send({action:\'game\',cmd:\'next\'})">Auswerten</button>';
  } else {
    revealDeadline = Date.now() + (g.next_ms || 0);
    const l = g.last || {};
    let head;
    if (l.out) head = `<div class="big-line">${esc(l.out.name)} fliegt raus …</div><div class="uc-role ${l.out.role}">${UC_ROLE[l.out.role]}</div>`;
    else head = `<div class="big-line">${l.tie ? `Gleichstand (${esc(l.names.join(', '))})` : 'Keine Stimmen'} – niemand fliegt raus</div>`;
    const counts = (l.counts || []).map((c) => `<span class="wwe-tile">${esc(c.name)}: ${c.votes}</span>`).join('');
    const win = g.winner ? `<div class="uc-win">${g.winner === 'civil' ? '🎉 Die Bürger gewinnen!' : '🕵️ Die Undercover gewinnen!'}</div>` : '';
    main = `<div class="wwe-main">${head}<div class="wwe-tiles">${counts}</div>${win}</div>`;
    right = `<button id="next-btn" onclick="send({action:'game',cmd:'next'})">${g.winner ? 'Auflösung' : 'Nächste Runde'}</button>`;
  }
  $('game-view').innerHTML = `${top}${g.phase === 'vote' ? '<div class="tbar"><div id="tbar-fill"></div></div>' : '<div></div>'}${main}
    <div class="host-bottom">${endButton('Spiel')}<div class="spacer"></div>${right}</div>`;
  tickTimer();
}

// --- Tabu ---------------------------------------------------------------------------------------------
function tabuScores(g) {
  return `<div class="tb-scores">${g.teams.map((t, i) => `<span class="tbs t${i} ${g.team === i && g.phase !== 'teams' ? 'on' : ''}">${esc(t.name)} <b>${t.score}</b></span>`).join('')}</div>`;
}

function renderTabu(g) {
  if (g.phase === 'final') {
    renderFinal(g.ranking, `${g.teams[0].name} ${g.teams[0].score} : ${g.teams[1].score} ${g.teams[1].name}`);
    return;
  }
  const timer = g.phase === 'play' ? '<div class="timer" id="timer">–</div>' : '';
  const top = `<div class="host-top"><h1>🤐 Tabu</h1>${g.phase !== 'teams' ? `<span class="muted">Zug ${g.turn}/${g.turns}</span>` : ''}
    <div class="spacer"></div>${g.phase !== 'teams' ? tabuScores(g) : ''}${timer}</div>`;
  let main;
  let right = '';
  revealDeadline = 0;
  if (g.phase === 'teams') {
    const cols = g.teams.map((t, i) => `<div class="tb-team t${i}"><h2>${esc(t.name)}</h2>${t.members.map((m) => `<div>${esc(m.name)}</div>`).join('')}</div>`).join('');
    main = `<div class="wwe-main"><div class="tb-teams">${cols}</div><div class="muted">Zufällig aufgeteilt – „Neu mischen“, bis es passt.</div></div>`;
    right = `<button class="secondary" onclick="send({action:'game',cmd:'shuffle'})">Neu mischen</button>
      <button onclick="send({action:'game',cmd:'start'})">Los</button>`;
  } else if (g.phase === 'ready') {
    main = `<div class="wwe-main"><div class="tb-who t${g.team}">${esc(g.teams[g.team].name)}</div>
      <div class="big-line">${esc(g.explainer_name)} erklärt</div>
      <div class="muted">📱 ${esc(g.explainer_name)} startet am Handy – das eigene Team rät laut, das andere passt auf verbotene Wörter auf.</div></div>`;
    right = `<button class="secondary" onclick="send({action:'game',cmd:'skip_turn'})">Überspringen</button>
      <button onclick="send({action:'game',cmd:'go'})">Start</button>`;
  } else {
    if (g.phase === 'play') {
      deadline = Date.now() + (g.remaining_ms || 0);
      durationMs = g.duration_ms || 1;
    }
    const icon = { right: '✓', skip: '⏭', tabu: '🚨' };
    const log = (g.log || []).slice().reverse().map((x) => `<span class="tb-log ${x.result}">${icon[x.result]} ${esc(x.w)}</span>`).join('');
    const right_n = (g.log || []).filter((x) => x.result === 'right').length;
    const tabu_n = (g.log || []).filter((x) => x.result === 'tabu').length;
    const head = g.phase === 'play'
      ? `<div class="tb-who t${g.team}">${esc(g.teams[g.team].name)}</div><div class="big-line">${esc(g.explainer_name)} erklärt …</div>`
      : `<div class="big-line">Zug vorbei: ${esc(g.explainer_name)}</div>`;
    main = `<div class="wwe-main">${head}<div class="tb-stat"><span>✓ ${right_n} erraten</span><span>🚨 ${tabu_n} Tabu</span></div>
      <div class="tb-logs">${log || '<span class="muted">Noch keine Karte erledigt</span>'}</div></div>`;
    right = g.phase === 'play'
      ? '<button class="secondary" onclick="send({action:\'game\',cmd:\'skip_turn\'})">Zug beenden</button>'
      : '<button onclick="send({action:\'game\',cmd:\'next\'})">Nächster Zug</button>';
  }
  $('game-view').innerHTML = `${top}${g.phase === 'play' ? '<div class="tbar"><div id="tbar-fill"></div></div>' : '<div></div>'}${main}
    <div class="host-bottom">${g.phase === 'teams' ? '<button class="secondary" onclick="send({action:\'end_game\'})">Abbrechen</button>' : endButton('Spiel')}<div class="spacer"></div>${right}</div>`;
  tickTimer();
}

// --- Heisse Kartoffel ----------------------------------------------------------------------------------
function renderPotato(g) {
  if (g.phase === 'final') {
    renderFinal(g.ranking, g.most_boom && g.most_boom.length
      ? `Am häufigsten explodiert: ${g.most_boom.join(', ')} (${g.most_boom_n}×)` : `${g.rounds} Runden`);
    return;
  }
  const top = `<div class="host-top"><h1>💣 Heiße Kartoffel</h1><span class="muted">Runde ${g.round}/${g.rounds}</span><div class="spacer"></div></div>`;
  const task = `<div class="pt-task">${esc(g.category)} mit <b>${esc(g.letter)}</b></div>`;
  const words = (g.words || []).slice().reverse().map((w, i) => `<span class="tb-log ${i === 0 ? 'right' : ''}">${esc(w.word)} <small>${esc(w.name)}</small></span>`).join('');
  let main;
  let right = '';
  if (g.phase === 'ready') {
    revealDeadline = 0;
    main = `<div class="wwe-main">${task}<div class="big-line">Die Bombe startet bei ${esc(g.holder_name)} …</div>
      <div class="muted">📱 Wer die Bombe hat, tippt ein passendes Wort – dann wandert sie weiter. Die Runde passt auf, ob es zur Kategorie passt.</div></div>`;
    right = '<button onclick="send({action:\'game\',cmd:\'go\'})">Zünden</button>';
  } else if (g.phase === 'play') {
    main = `<div class="wwe-main">${task}<div class="pt-bomb">💣</div><div class="big-line">${esc(g.holder_name)} hat die Bombe!</div>
      <div class="tb-logs">${words || '<span class="muted">Noch kein Wort</span>'}</div></div>`;
    right = (g.words || []).length ? '<button class="secondary" onclick="send({action:\'game\',cmd:\'reject\'})">Letztes Wort ungültig</button>' : '';
  } else {
    revealDeadline = Date.now() + (g.next_ms || 0);
    main = `<div class="wwe-main">${task}<div class="pt-boom">💥</div><div class="big-line">${esc(g.loser_name)} hatte die Bombe!</div>
      <div class="muted">${g.count} Wörter in dieser Runde · alle anderen +100</div><div class="tb-logs">${words}</div></div>`;
    right = `<button id="next-btn" onclick="send({action:'game',cmd:'next'})">${g.round < g.rounds ? 'Nächste Runde' : 'Endstand'}</button>`;
  }
  $('game-view').innerHTML = `${top}<div></div>${main}
    <div class="host-bottom">${endButton('Spiel')}<div class="spacer"></div>${right}</div>`;
  tickTimer();
}

// --- Team-Staffel --------------------------------------------------------------------------------------
function relayTeams(g, compact) {
  return `<div class="tb-teams wide">${g.teams.map((t, i) => {
    const rows = compact
      ? t.times.map((x) => `<div class="rl-row"><span>${esc(x.name)}</span><b>${x.time ? esc(x.time) : '–'}</b></div>`).join('')
      : t.members.map((m) => `<div>${esc(m.name)}</div>`).join('');
    return `<div class="tb-team t${i} ${g.team === i ? 'on' : ''}"><h2>${esc(t.name)}${t.avg ? `<span class="rl-avg">Ø ${esc(t.avg)}</span>` : ''}</h2>${rows || '<div class="muted">noch keine Zeit</div>'}</div>`;
  }).join('')}</div>`;
}

function renderRelay(g) {
  if (g.phase === 'link') { renderLink(g, 'relay'); return; }
  if (g.phase === 'final') {
    const t = g.winner === null || g.winner === undefined ? 'Unentschieden' : `${g.teams[g.winner].name} gewinnt (Ø ${g.teams[g.winner].avg})`;
    renderFinal(g.ranking, `${t}${g.fastest_name ? ` · Schnellste Zeit: ${g.fastest_name}` : ''}`);
    return;
  }
  const top = scaleTop('relay', g.phase === 'teams' ? 'Teams' : `Lauf ${g.run}/${g.runs}`);
  let main;
  let right = '';
  if (g.phase === 'teams') {
    revealDeadline = 0;
    main = `<div class="wwe-main">${relayTeams(g, false)}<div class="muted">Zufällig aufgeteilt – „Neu mischen“, bis es passt. Es zählt die Durchschnittszeit.</div></div>`;
    right = `<button class="secondary" onclick="send({action:'game',cmd:'shuffle'})">Neu mischen</button>
      <button onclick="send({action:'game',cmd:'go'})">Los</button>`;
  } else if (g.phase === 'turn') {
    revealDeadline = 0;
    scaleSince = Date.now() - (g.waiting_s || 0) * 1000;
    main = `<div class="wwe-main"><div class="tb-who t${g.team}">${esc(g.teams[g.team].name)}</div>
      <div class="big-line">👉 ${esc(g.runner_name)} an die Waage!</div><div class="muted">Warte auf den Lauf … <span id="wait-s"></span></div>${onlinePill(g)}
      ${relayTeams(g, true)}</div>`;
    right = '<button class="secondary" onclick="if(confirm(\'Überspringen? Wer nicht misst, zählt nicht.\')) send({action:\'game\',cmd:\'skip\'})">Überspringen</button>';
  } else {
    revealDeadline = Date.now() + (g.next_ms || 0);
    main = `<div class="wwe-main"><div class="muted">${esc(g.runner_name)}</div><div class="result-time">${esc(g.last || '–')}</div>${relayTeams(g, true)}</div>`;
    right = '<button id="next-btn" onclick="send({action:\'game\',cmd:\'next\'})">Weiter</button>';
  }
  $('game-view').innerHTML = `${top}<div></div>${main}
    <div class="host-bottom">${g.phase === 'teams' ? '<button class="secondary" onclick="send({action:\'end_game\'})">Abbrechen</button>' : endButton('Spiel')}<div class="spacer"></div>${right}</div>`;
  tickWait();
  tickTimer();
}

// --- Werwolf -------------------------------------------------------------------------------------------
const WW_ROLE = { wolf: 'Werwolf', seer: 'Seherin', witch: 'Hexe', hunter: 'Jäger', villager: 'Dorfbewohner' };
const WW_ICON = { wolf: '🐺', seer: '🔮', witch: '🧪', hunter: '🏹', villager: '🧑‍🌾' };
const WW_HOW = { wolf: 'von den Werwölfen geholt', poison: 'vergiftet', vote: 'vom Dorf verbannt', hunter: 'vom Jäger mitgenommen' };

function wwDeaths(list) {
  return (list || []).map((d) => `<div class="ww-death"><span class="ww-ic">${WW_ICON[d.role]}</span><b>${esc(d.name)}</b>
    <span>${WW_ROLE[d.role]} · ${WW_HOW[d.how] || ''}</span></div>`).join('');
}

function renderWerwolf(g) {
  if (g.phase === 'final') {
    const wolves = (g.roles || []).filter((r) => r.role === 'wolf').map((r) => r.name);
    renderFinal(g.ranking, `${g.winner === 'village' ? '🏡 Das Dorf gewinnt' : '🐺 Die Werwölfe gewinnen'} · Werwölfe: ${wolves.join(', ')}`);
    return;
  }
  const night = g.phase === 'night' || g.phase === 'witch' || g.phase === 'roles';
  const timed = ['night', 'witch', 'hunter', 'vote'].includes(g.phase);
  const label = night ? `Nacht ${Math.max(1, g.night)}` : `Tag ${g.day || 1}`;
  const top = `<div class="host-top"><h1>🐺 Werwolf</h1><span class="muted">${label} · ${g.alive.length} leben</span><div class="spacer"></div>
    ${timed ? '<div class="timer" id="timer">–</div>' : ''}</div>`;
  if (timed) {
    deadline = Date.now() + (g.remaining_ms || 0);
    durationMs = g.duration_ms || 1;
  }
  revealDeadline = 0;
  const dead = g.dead.length ? `<div class="ww-dead">💀 ${g.dead.map((d) => `${esc(d.name)} (${WW_ROLE[d.role]})`).join(' · ')}</div>` : '';
  const alive = `<div class="wwe-tiles">${g.alive.map((p) => `<span class="wwe-tile ${p.connected ? '' : 'off'}">${esc(p.name)}</span>`).join('')}</div>`;
  let main;
  let right = '';
  if (g.phase === 'roles') {
    const n = g.counts.players;
    const villagers = Math.max(0, n - g.counts.wolves - 3);
    main = `<div class="wwe-main"><div class="big-line">📱 Schaut euch eure Rolle an – und verratet sie nicht!</div>
      <div class="muted">Im Spiel: ${g.counts.wolves} Werw${g.counts.wolves === 1 ? 'olf' : 'ölfe'} · Seherin · Hexe · Jäger${villagers ? ` · ${villagers} Dorfbewohner` : ''}</div>
      <div class="muted">${g.seen}/${g.expected} haben ihre Rolle gesehen</div></div>`;
    right = '<button onclick="send({action:\'game\',cmd:\'night\'})">🌙 Die Nacht beginnt</button>';
  } else if (g.phase === 'night') {
    main = `<div class="wwe-main"><div class="ww-moon">🌙</div><div class="big-line">Es ist Nacht im Dorf …</div>
      <div class="muted">📱 Alle tippen jetzt am Handy – so sieht niemand, wer Werwolf ist.</div><div class="muted">${g.acted}/${g.expected} fertig</div>${dead}</div>`;
    right = '<button class="secondary" onclick="send({action:\'game\',cmd:\'next\'})">Weiter</button>';
  } else if (g.phase === 'witch') {
    main = `<div class="wwe-main"><div class="ww-moon">🧪</div><div class="big-line">Die Nacht geht zu Ende …</div>
      <div class="muted">📱 Alle tippen „Weiter“ – die Hexe entscheidet heimlich.</div><div class="muted">${g.acted}/${g.expected} fertig</div></div>`;
    right = '<button class="secondary" onclick="send({action:\'game\',cmd:\'next\'})">Weiter</button>';
  } else if (g.phase === 'dawn') {
    main = `<div class="wwe-main"><div class="ww-moon">☀️</div><div class="big-line">Das Dorf erwacht …</div>
      ${g.recent.length ? wwDeaths(g.recent) : '<div class="big-line">Niemand ist gestorben!</div>'}</div>`;
    right = '<button onclick="send({action:\'game\',cmd:\'next\'})">Weiter</button>';
  } else if (g.phase === 'hunter') {
    main = `<div class="wwe-main"><div class="ww-moon">🏹</div><div class="big-line">${esc(g.hunter_name)} war der Jäger …</div>
      <div class="muted">📱 … und nimmt jetzt jemanden mit.</div>${wwDeaths(g.recent)}</div>`;
    right = '<button class="secondary" onclick="send({action:\'game\',cmd:\'next\'})">Niemanden</button>';
  } else if (g.phase === 'day') {
    main = `<div class="wwe-main"><div class="big-line">☀️ Diskutiert! Wer ist ein Werwolf?</div>${wwDeaths(g.recent)}${alive}${dead}</div>`;
    right = '<button onclick="send({action:\'game\',cmd:\'vote\'})">Abstimmen</button>';
  } else if (g.phase === 'vote') {
    main = `<div class="wwe-main"><div class="big-line">📱 Wer soll das Dorf verlassen?</div>
      <div class="muted">${g.answered}/${g.expected} abgestimmt · Mehrheit scheidet aus, bei Gleichstand niemand</div>
      ${progressTiles(g.alive.map((p) => ({ name: p.name, done: g.voted.includes(p.name), connected: p.connected })))}</div>`;
    right = '<button class="secondary" onclick="send({action:\'game\',cmd:\'next\'})">Auswerten</button>';
  } else {
    const v = g.verdict || {};
    const head = v.out ? `<div class="big-line">${esc(v.out.name)} muss gehen …</div><div class="uc-role ${v.out.role === 'wolf' ? 'undercover' : 'civil'}">${WW_ICON[v.out.role]} ${WW_ROLE[v.out.role]}</div>`
      : `<div class="big-line">${v.tie ? `Gleichstand (${esc(v.names.join(', '))})` : 'Keine Stimmen'} – niemand muss gehen</div>`;
    const counts = (v.counts || []).map((c) => `<span class="wwe-tile">${esc(c.name)}: ${c.votes}</span>`).join('');
    main = `<div class="wwe-main">${head}<div class="wwe-tiles">${counts}</div></div>`;
    right = '<button onclick="send({action:\'game\',cmd:\'next\'})">Weiter</button>';
  }
  $('game-view').innerHTML = `${top}${timed ? '<div class="tbar"><div id="tbar-fill"></div></div>' : '<div></div>'}<div class="ww-wrap ${night ? 'night' : ''}">${main}</div>
    <div class="host-bottom">${endButton('Spiel')}<div class="spacer"></div>${right}</div>`;
  tickTimer();
}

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
  } else {
    wheelKey = '';
    drawKey = '';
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
