// Spielbildschirm: Duelle, Waagen-Spiele, Stadt-Land-Fluss, Montagsmaler, Schiffe versenken (nach common.js, vor host.js geladen).
'use strict';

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
  // Wer seinen Lauf gemacht hat, ist bis zur naechsten Runde nicht mehr auf dem Rad
  let roundLine = '';
  if (g.total) {
    roundLine = g.open
      ? `<div class="wheel-round">Runde ${g.round} · noch ${g.open} von ${g.total} auf dem Rad</div>`
      : `<div class="wheel-round">Runde ${g.round}: alle waren dran – beim nächsten Drehen sind wieder alle drauf</div>`;
  }
  $('wheel-hist').innerHTML = roundLine + ((g.history || []).length
    ? `<h2>Zuletzt</h2><ul>${g.history.map((h) => `<li><span>${esc(h.name)}</span><b>${esc(h.time)}</b></li>`).join('')}</ul>` : '');
  const spinBtn = `<button ${g.phase === 'spin' ? 'disabled' : ''} onclick="send({action:'game',cmd:'spin'})">${g.phase === 'ready' ? 'Drehen' : 'Nochmal drehen'}</button>`;
  $('wheel-bottom').innerHTML = `<button class="secondary" onclick="send({action:'end_game'})">Spiel beenden</button>
    <div class="spacer"></div>${g.phase === 'go' ? '<button class="secondary" onclick="send({action:\'game\',cmd:\'skip\'})">Überspringen</button>' : ''}${spinBtn}`;
  placeJoinMini();
  placeRulesButton();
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
    // Antippen = gueltig/ungueltig. Tippfehler: "≈ wie …" (zaehlt als doppelt, "nicht gleich" trennt) und
    // Vorschlag aus dem Woerterbuch ("Tippfehler? → …"; aendert keine Punkte)
    const tiles = g.entries.map((e) => {
      const click = e.answer ? `onclick="send({action:'game',cmd:'toggle',player:'${esc(e.player)}'})"` : '';
      const same = e.same_as ? `<span class="slf-note">≈ wie „${esc(e.same_as)}“</span>` : '';
      const apart = e.separate ? '<span class="slf-note">getrennt</span>' : '';
      const hint = e.hint && e.valid ? `<span class="slf-note slf-hint">Tippfehler? → ${esc(e.hint)}</span>` : '';
      const split = e.can_split ? `<button class="slf-split" onclick="event.stopPropagation();send({action:'game',cmd:'split',player:'${esc(e.player)}'})">${e.separate ? 'doch gleich' : 'nicht gleich'}</button>` : '';
      // Abstimmung am Handy: "raus"-Stimmen von noetig, automatisch raus oder von der Spielleitung entschieden
      let vote = '';
      if (e.answer && e.auto_out) vote = '<span class="slf-vote-note">falscher Buchstabe</span>';
      else if (e.by_host) vote = '<span class="slf-vote-note">Spielleitung</span>';
      else if (e.answer && e.votes) vote = `<span class="slf-vote-note ${e.valid ? '' : 'out'}">${e.votes}/${e.needed} raus</span>`;
      return `<div class="slf-entry ${e.valid ? '' : 'bad'} ${e.answer ? '' : 'empty'}" ${click}>
        <small>${esc(e.name)}</small><b>${esc(e.answer || '—')}</b>${vote}${same}${apart}${hint}${split}${e.double ? '<i>doppelt</i>' : ''}</div>`;
    }).join('');
    const last = g.review_index + 1 >= g.categories.length;
    $('game-view').innerHTML = `${top}<div></div>
      <div class="slf-review">
        <div class="slf-rhead"><span class="slf-mini">${esc(g.letter)}</span><b>${esc(g.category)}</b>
          <span class="muted">${g.review_index + 1}/${g.categories.length} · Abstimmung am Handy: ${g.voters_done || 0}/${g.voters || 0} fertig · antippen = Spielleitung entscheidet</span></div>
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
let drawStrokes = [];       // Zeichnung des aktuellen Bilds: live per Ereignis, beim Verbinden per "sync"
let drawTurn = 0;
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
  if (e.kind === 'sync') {
    drawTurn = e.turn;
    drawStrokes = (e.strokes || []).map((st) => ({ ...st, p: [...st.p] }));
    if (cv) canvasPaint(cv, drawStrokes);
    return;
  }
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
  if (g.turn !== drawTurn) { drawTurn = g.turn; drawStrokes = []; }   // neues Bild beginnt leer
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

