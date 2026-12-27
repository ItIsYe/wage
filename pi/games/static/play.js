// Handy: Raumcode + Name eingeben, danach live verbunden. Bricht das WLAN kurz weg, geht es mit dem
// gespeicherten Zugang (Token) automatisch weiter - gleicher Name, gleiche Punkte.
'use strict';

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const STORE = 'wage-games';

let ws = null;
let session = load();
let retry = 0;
let wantConnection = false;

function load() {
  try { return JSON.parse(localStorage.getItem(STORE) || 'null'); } catch (_) { return null; }
}
function save(s) {
  session = s;
  try {
    if (s) localStorage.setItem(STORE, JSON.stringify(s));
    else localStorage.removeItem(STORE);
  } catch (_) { /* privater Modus: dann eben ohne automatischen Wiedereintritt */ }
}

const fmt = (n) => Number(n || 0).toLocaleString('de-DE');
const SHAPES = ['▲', '◆', '●', '■'];
let deadline = 0;
let durationMs = 1;
let viewKey = '';          // aktuelle Frage/Phase: Eingaben nur bei Wechsel neu aufbauen

function show(view) {
  ['view-join', 'view-lobby', 'view-game', 'view-closed'].forEach((v) => { $(v).hidden = v !== view; });
}
function status(text) { $('status').textContent = text || ''; }

function showJoin(error) {
  wantConnection = false;
  if (ws) { try { ws.close(); } catch (_) { /* egal */ } }
  show('view-join');
  const params = new URLSearchParams(location.search);
  const code = $('join-code');
  if (!code.value) code.value = (params.get('code') || '').toUpperCase();
  if (!$('join-name').value && session && session.name) $('join-name').value = session.name;
  $('join-error').textContent = error || '';
  status('');
}

function showClosed(title, text) {
  wantConnection = false;
  save(null);
  $('closed-title').textContent = title;
  $('closed-text').textContent = text || '';
  show('view-closed');
  status('');
}

function sendGame(msg) {
  if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ action: 'game', ...msg }));
}

function answerChoice(i) {
  sendGame({ answer: i });
  document.querySelectorAll('.answers button').forEach((b, k) => {
    b.disabled = true;
    b.classList.toggle('picked', k === i);
  });
  const w = $('q-wait');
  if (w) w.textContent = 'Antwort gespeichert – warte auf die anderen …';
}

function answerEstimate(ev) {
  ev.preventDefault();
  const input = $('est-input');
  const value = input.value.trim();
  if (!value) return;
  sendGame({ estimate: value });
  input.disabled = true;
  $('est-btn').disabled = true;
  $('q-wait').textContent = 'Schätzung gespeichert – warte auf die anderen …';
}

function renderQuiz(g, you) {
  const view = $('view-game');
  const key = `${g.phase}:${g.index || ''}`;
  const me = g.me || {};
  const mine = me.place && (me.points || g.phase !== 'question' || g.index > 1) ? `<div class="mine">Platz <b>${me.place}</b> von ${me.of} · <b>${fmt(me.points)}</b> Punkte</div>` : '';
  if (g.phase === 'final') {
    viewKey = key;
    view.innerHTML = `<div class="qmeta"><span>Quiz vorbei</span></div>
      <div class="place-big">${me.place === 1 ? '🏆 ' : ''}Platz ${me.place || '–'}</div>
      <div class="mine"><b>${fmt(me.points)}</b> Punkte</div>
      <ul>${(g.ranking || []).map((r) => `<li class="${r.name === you.name ? 'me' : ''}"><span style="flex:1">${r.place}. ${esc(r.name)}</span><b>${fmt(r.points)}</b></li>`).join('')}</ul>
      <div class="status">Gleich geht es am Bildschirm weiter.</div>`;
    return;
  }
  deadline = Date.now() + (g.remaining_ms || 0);
  durationMs = g.duration_ms || 1;
  if (g.phase === 'question') {
    if (key === viewKey) return;     // Eingabe nicht bei jedem Update neu aufbauen
    viewKey = key;
    let input;
    if (g.type === 'choice') {
      input = `<div class="answers">${g.options.map((o, i) => `
        <button class="c${i} ${g.answered && g.my_answer === i ? 'picked' : ''}" ${g.answered ? 'disabled' : ''}
          onclick="answerChoice(${i})"><span class="shape">${SHAPES[i]}</span><span>${esc(o)}</span></button>`).join('')}</div>`;
    } else {
      input = `<form class="est-row" onsubmit="answerEstimate(event)">
        <input id="est-input" inputmode="decimal" autocomplete="off" placeholder="Zahl" ${g.answered ? `disabled value="${esc(g.my_answer)}"` : ''}>
        ${g.unit ? `<span class="unit">${esc(g.unit)}</span>` : ''}
        <button id="est-btn" ${g.answered ? 'disabled' : ''}>OK</button></form>`;
    }
    view.innerHTML = `<div class="qmeta"><span>Frage ${g.index}/${g.total}</span><span id="p-timer"></span></div>
      <div class="qsmall">${esc(g.question)}</div>
      <div class="ptbar"><div id="p-tbar"></div></div>
      ${input}
      <div class="status" id="q-wait">${g.answered ? 'Antwort gespeichert – warte auf die anderen …' : ''}</div>${mine}`;
    const est = $('est-input');
    if (est && !g.answered) est.focus();
    tickTimer();
    return;
  }
  // Aufloesung
  viewKey = key;
  let cls = 'none';
  let big = 'Keine Antwort';
  if (g.my_points !== null && g.my_points !== undefined) {
    if (g.type === 'choice') {
      cls = g.my_correct ? 'good' : 'bad';
      big = g.my_correct ? `Richtig! +${fmt(g.my_points)}` : 'Leider falsch';
    } else {
      cls = g.my_points >= 750 ? 'good' : (g.my_points > 0 ? 'none' : 'bad');
      big = `+${fmt(g.my_points)}`;
    }
  }
  const yours = g.type === 'estimate' && g.answered ? `<div class="sub">Deine Schätzung: ${esc(g.my_answer)} ${esc(g.unit || '')}</div>` : '';
  view.innerHTML = `<div class="qmeta"><span>Frage ${g.index}/${g.total}</span></div>
    <div class="result ${cls}"><div class="big">${big}</div>
      <div class="sub">Richtig: <b>${esc(g.correct_text)}</b></div>${yours}</div>${mine}`;
}

// --- Duelle (4 gewinnt, Tic-Tac-Toe) -------------------------------------------------------------
const DUEL = { connect4: '4 gewinnt', tictactoe: 'Tic-Tac-Toe' };

function duelMove(move) {
  sendGame({ move });
}

function renderDuel(g, gameId) {
  const view = $('view-game');
  const names = Object.fromEntries(g.players.map((p) => [p.id, p.name]));
  const ttt = gameId === 'tictactoe';
  const legal = new Set(g.legal || []);
  const win = new Set((g.win_line || []).map(([r, c]) => `${r},${c}`));
  const last = g.last ? `${g.last[0]},${g.last[1]}` : '';
  deadline = Date.now() + (g.remaining_ms || 0);
  durationMs = g.duration_ms || 1;
  let cells = '';
  for (let r = 0; r < g.rows; r += 1) {
    for (let c = 0; c < g.cols; c += 1) {
      const v = g.board[r][c];
      const move = ttt ? r * 3 + c : c;          // 4 gewinnt: Tippen in eine Spalte wirft dort ein
      const can = g.your_turn && legal.has(move);     // 4 gewinnt: ganze Spalte antippbar
      const mark = ttt ? (v === 1 ? '✕' : v === 2 ? '◯' : '') : '';
      cells += `<div class="cell ${v ? `p${v}` : ''} ${can && !v ? 'can' : ''} ${win.has(`${r},${c}`) ? 'win' : ''} ${`${r},${c}` === last ? 'last' : ''}"
        ${can ? `onclick="duelMove(${move})"` : ''}>${mark}</div>`;
    }
  }
  const [a, b] = g.players;
  const vs = `<span class="pdisc s1"></span>${esc(a.name)} <span class="muted">gegen</span> <span class="pdisc s2"></span>${esc(b.name)}`;
  let line;
  if (g.phase === 'final') {
    const iWon = g.match_winner && g.seat !== null && g.players[g.seat].id === g.match_winner;
    line = g.match_winner ? (iWon ? '🏆 Du hast gewonnen!' : `${esc(names[g.match_winner])} gewinnt`) : 'Unentschieden';
  } else if (g.phase === 'round_over') {
    line = g.round_winner ? `${esc(names[g.round_winner])} gewinnt die Runde` : 'Unentschieden';
  } else if (g.seat === null) {
    line = `${esc(names[g.turn])} ist dran – du schaust zu`;
  } else {
    line = g.your_turn ? `<b>Du bist dran!</b> <span id="p-timer"></span>` : `Warte auf ${esc(names[g.turn])} …`;
  }
  const score = g.mode > 1 ? `<div class="mine">Stand ${a.wins}:${b.wins} · Runde ${g.round}</div>` : '';
  view.innerHTML = `<div class="qmeta"><span>${DUEL[gameId]}</span>${g.seat !== null ? `<span>Du spielst <span class="pdisc s${g.seat + 1}"></span></span>` : ''}</div>
    <div class="vs">${vs}</div>
    <div class="turn-line ${g.your_turn ? 'go' : ''}">${line}</div>
    ${g.your_turn ? '<div class="ptbar"><div id="p-tbar"></div></div>' : ''}
    <div class="board ${ttt ? 'ttt' : 'c4'} small" style="--cols:${g.cols}">${cells}</div>${score}`;
  if (g.your_turn && navigator.vibrate) {
    const key = `${g.round}:${(g.board.flat().filter(Boolean)).length}`;
    if (key !== viewKey) { viewKey = key; try { navigator.vibrate(80); } catch (_) { /* egal */ } }
  }
  tickTimer();
}

// --- Kombi-Spiele mit der Waage -------------------------------------------------------------------
let linkFilter = '';
let lastVibe = '';

function vibrateOnce(key) {
  if (key === lastVibe) return;
  lastVibe = key;
  try { if (navigator.vibrate) navigator.vibrate([120, 60, 120]); } catch (_) { /* egal */ }
}

function linkPerson(id) { sendGame({ link: id }); }
function linkNew() { sendGame({ link_new: true }); }

function renderLinkPhone(g, title) {
  const view = $('view-game');
  if (g.playing === false) {
    view.innerHTML = `<div class="qmeta"><span>${title}</span></div><div class="turn-line">Du schaust zu.</div>`;
    return;
  }
  if (g.my_person) {
    const mine = (g.persons || []).find((p) => p.id === g.my_person);
    view.innerHTML = `<div class="qmeta"><span>${title}</span></div>
      <div class="result good"><div class="big">✓ ${esc(mine ? mine.name : '')}</div><div class="sub">So heißt du an der Waage. Gleich geht es los.</div></div>`;
    return;
  }
  const exists = (g.persons || []).some((p) => p.name.toLowerCase() === (g.my_name || '').toLowerCase());
  const f = linkFilter.toLowerCase();
  const list = (g.persons || []).filter((p) => !f || p.name.toLowerCase().includes(f));
  const keepFocus = document.activeElement && document.activeElement.id === 'link-filter';
  view.innerHTML = `<div class="qmeta"><span>${title}</span></div>
    <div class="qsmall">Wer bist du an der Waage?</div>
    <div class="status" style="text-align:left">Damit deine Läufe in der richtigen Bestenliste landen.</div>
    ${exists ? '' : `<button class="wide" onclick="linkNew()">Neu anlegen als „${esc(g.my_name)}“</button>`}
    <input id="link-filter" placeholder="Name suchen …" value="${esc(linkFilter)}" style="margin-top:12px" autocomplete="off">
    <div class="person-list">${list.map((p) => `<button class="secondary" ${p.taken ? 'disabled' : ''} onclick="linkPerson(${p.id})">
      ${esc(p.name)}${p.taken ? ' <small>(vergeben)</small>' : ''}</button>`).join('') || '<div class="muted">Keine Treffer</div>'}</div>`;
  const input = $('link-filter');
  input.addEventListener('input', () => { linkFilter = input.value; renderLinkPhone(g, title); });
  if (keepFocus) { input.focus(); input.setSelectionRange(input.value.length, input.value.length); }
}

function renderWheelPhone(g) {
  const view = $('view-game');
  if (g.phase === 'link') { renderLinkPhone(g, 'Glücksrad'); return; }
  let body;
  if (g.phase === 'ready') body = '<div class="turn-line">Gleich dreht sich das Rad …</div>';
  else if (g.phase === 'spin') body = '<div class="turn-line pulse">Das Rad dreht sich …</div>';
  else if (g.phase === 'go') {
    if (g.target === g.me) {
      vibrateOnce(`wheel:${g.spin_id}`);
      body = '<div class="result good"><div class="big">🍺 Du bist dran!</div><div class="sub">Ab an die Waage.</div></div>';
    } else {
      body = `<div class="turn-line"><b>${esc(g.target_name)}</b> muss an die Waage</div>`;
    }
    if (!g.online) body += '<div class="status">Die Waage ist gerade offline – der Lauf kommt trotzdem an.</div>';
  } else {
    const r = g.result || {};
    body = `<div class="result ${r.player === g.me ? 'good' : 'none'}"><div class="sub">${esc(r.name)}</div><div class="big">${esc(r.time)}</div>
      ${r.best ? '<div class="sub">🏆 Neue Bestzeit!</div>' : ''}</div>`;
  }
  view.innerHTML = `<div class="qmeta"><span>Glücksrad</span></div>${body}`;
}

function renderScaleDuelPhone(g) {
  const view = $('view-game');
  if (g.phase === 'link') { renderLinkPhone(g, 'Waagen-Duell'); return; }
  const names = Object.fromEntries(g.players.map((p) => [p.id, p.name]));
  let body;
  if (g.phase === 'turn') {
    if (g.current === g.me) {
      vibrateOnce(`duel:${g.current}`);
      body = '<div class="result good"><div class="big">⚖️ Du bist dran!</div><div class="sub">Ab an die Waage.</div></div>';
    } else {
      body = `<div class="turn-line"><b>${esc(names[g.current])}</b> ist an der Waage</div>`;
    }
  } else if (g.phase === 'between') {
    body = `<div class="turn-line">Gleich ist <b>${esc(g.players[1].name)}</b> dran</div>`;
  } else {
    const w = g.players.find((p) => p.id === g.winner);
    body = `<div class="result ${w && w.id === g.me ? 'good' : (g.playing && w ? 'bad' : 'none')}"><div class="big">${w ? (w.id === g.me ? '🏆 Gewonnen!' : `${esc(w.name)} gewinnt`) : 'Unentschieden'}</div></div>`;
  }
  const times = `<ul>${g.players.map((p) => `<li class="${p.id === g.me ? 'me' : ''}"><span style="flex:1">${esc(p.name)}</span><b>${p.done ? esc(p.time) : '…'}</b></li>`).join('')}</ul>`;
  view.innerHTML = `<div class="qmeta"><span>Waagen-Duell</span>${g.playing ? '<span>Du spielst mit</span>' : ''}</div>${body}${times}`;
}

function tickTimer() {
  const bar = $('p-tbar');
  const t = $('p-timer');
  if (!bar) return;
  const left = Math.max(0, deadline - Date.now());
  bar.style.width = `${(left / durationMs) * 100}%`;
  if (t) t.textContent = `${Math.ceil(left / 1000)} s`;
}
setInterval(tickTimer, 200);

function render(s) {
  if (!s.you || !s.room) return;
  if (s.game_id && s.game) {
    show('view-game');
    if (s.game_id === 'quiz') renderQuiz(s.game, s.you);
    else if (DUEL[s.game_id]) renderDuel(s.game, s.game_id);
    else if (s.game_id === 'wheel') renderWheelPhone(s.game);
    else if (s.game_id === 'scale_duel') renderScaleDuelPhone(s.game);
    status(`Raum ${s.room.code} · ${s.you.name}`);
    return;
  }
  viewKey = '';
  show('view-lobby');
  $('hello').textContent = `Hallo ${s.you.name}!`;
  $('lobby-players').innerHTML = s.room.players.map((p) => `
    <li class="${p.id === s.you.id ? 'me' : ''}"><span class="dot ${p.connected ? '' : 'off'}"></span><span style="flex:1">${esc(p.name)}</span>${p.score ? `<b>${fmt(p.score)}</b>` : ''}</li>`).join('');
  status(`Raum ${s.room.code} · ${s.room.players.length}/${s.room.max} Spieler`);
}

function connect() {
  if (!session) { showJoin(); return; }
  wantConnection = true;
  ws = new WebSocket(`ws://${location.host}/ws/play?token=${encodeURIComponent(session.token)}`);
  ws.onopen = () => { retry = 0; };
  ws.onmessage = (ev) => {
    let msg;
    try { msg = JSON.parse(ev.data); } catch (_) { return; }
    if (msg.type === 'state') render(msg);
    else if (msg.type === 'invalid') { save(null); showJoin(msg.message === 'Bitte (neu) beitreten.' ? '' : msg.message); }
    else if (msg.type === 'closed') showClosed('Runde vorbei', msg.message);
    else if (msg.type === 'kicked') showClosed('Entfernt', msg.message);
    else if (msg.type === 'replaced') showClosed('Anderes Gerät', msg.message);
  };
  ws.onclose = () => {
    if (!wantConnection) return;
    retry += 1;
    status('Verbindung weg – verbinde neu …');
    setTimeout(connect, Math.min(1000 * retry, 5000));
  };
}

async function join(ev) {
  ev.preventDefault();
  const btn = $('join-btn');
  btn.disabled = true;
  $('join-error').textContent = '';
  try {
    const res = await fetch('/api/join', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ code: $('join-code').value.trim().toUpperCase(), name: $('join-name').value }),
    });
    const d = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(typeof d.detail === 'string' ? d.detail : `Fehler ${res.status}`);
    save({ token: d.token, code: d.code, name: $('join-name').value.trim() });
    history.replaceState(null, '', `/?code=${d.code}`);
    connect();
  } catch (e) {
    $('join-error').textContent = e.message;
  } finally {
    btn.disabled = false;
  }
}

function leave() {
  if (!confirm('Raum verlassen?')) return;
  if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ action: 'leave' }));
  showClosed('Verlassen', 'Du hast den Raum verlassen.');
}

$('join-form').addEventListener('submit', join);
$('join-code').addEventListener('input', (e) => { e.target.value = e.target.value.toUpperCase(); });

// Mit gespeichertem Zugang direkt weiter, wenn der Code passt (oder keiner in der Adresse steht)
const urlCode = (new URLSearchParams(location.search).get('code') || '').toUpperCase();
if (session && (!urlCode || urlCode === session.code)) connect();
else { if (session && urlCode !== session.code) save(null); showJoin(); }
