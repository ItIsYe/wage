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

// --- gemeinsames Ende -------------------------------------------------------------------------------
function renderFinalPhone(title, ranking, you) {
  const me = (ranking || []).find((r) => r.name === you.name) || {};
  $('view-game').innerHTML = `<div class="qmeta"><span>${esc(title)} vorbei</span></div>
    <div class="place-big">${me.place === 1 ? '🏆 ' : ''}Platz ${me.place || '–'}</div>
    <div class="mine"><b>${fmt(me.points)}</b> Punkte</div>
    <ul>${(ranking || []).map((r) => `<li class="${r.name === you.name ? 'me' : ''}"><span style="flex:1">${r.place}. ${esc(r.name)}</span><b>${fmt(r.points)}</b></li>`).join('')}</ul>
    <div class="status">Gleich geht es am Bildschirm weiter.</div>`;
}

// --- Stadt-Land-Fluss --------------------------------------------------------------------------------
let slfTimer = null;

function slfSend() {
  const vals = [...document.querySelectorAll('.slf-in')].map((i) => i.value);
  sendGame({ answers: vals });
  const all = vals.every((v) => v.trim());
  const b = $('slf-stop');
  if (b) b.disabled = !all || b.dataset.locked === '1';
}

function slfInput() {
  clearTimeout(slfTimer);
  // kurz vor Schluss sofort schicken, sonst gesammelt
  slfTimer = setTimeout(slfSend, deadline - Date.now() < 3000 ? 0 : 300);
  const all = [...document.querySelectorAll('.slf-in')].every((i) => i.value.trim());
  const b = $('slf-stop');
  if (b) b.disabled = !all || b.dataset.locked === '1';
}

function slfStop() {
  slfSend();
  sendGame({ stop: true });
}

function renderSlfPhone(g, you) {
  const view = $('view-game');
  if (g.phase === 'final') { viewKey = ''; renderFinalPhone('Stadt-Land-Fluss', g.ranking, you); return; }
  const me = g.me || {};
  if (g.phase === 'write') {
    deadline = Date.now() + (g.remaining_ms || 0);
    durationMs = g.duration_ms || 1;
    const key = `slf:write:${g.round}`;
    if (key !== viewKey) {
      viewKey = key;
      view.innerHTML = `<div class="qmeta"><span>Runde ${g.round}/${g.rounds}</span><span id="p-timer"></span></div>
        <div class="slf-pletter">${esc(g.letter)}</div>
        <div class="ptbar"><div id="p-tbar"></div></div>
        <div id="slf-stopped" class="slf-pstop" hidden></div>
        <form onsubmit="event.preventDefault()" autocomplete="off">
          ${g.categories.map((c, i) => `<label>${esc(c)}</label>
            <input class="slf-in" maxlength="40" autocapitalize="words" spellcheck="false" value="${esc(g.my_answers[i] || '')}" oninput="slfInput()">`).join('')}
        </form>
        <button class="wide" id="slf-stop" onclick="slfStop()" disabled>✋ Stopp!</button>`;
      slfInput();
    }
    const st = $('slf-stopped');
    if (g.stopped_by) {
      st.hidden = false;
      st.textContent = `✋ ${g.stopped_by} hat Stopp gerufen – schnell fertig schreiben!`;
      $('slf-stop').dataset.locked = '1';
      $('slf-stop').disabled = true;
    }
    tickTimer();
    return;
  }
  if (viewKey.startsWith('slf:write')) slfSend();        // letzte Eingaben sicher schicken
  viewKey = `slf:${g.phase}:${g.round}:${g.review_index || 0}`;
  if (g.phase === 'review') {
    const rows = g.entries.map((e) => `<li class="${e.name === you.name ? 'me' : ''}"><span style="flex:1">${esc(e.name)}</span>
      <span class="${e.valid ? '' : 'strike'}">${esc(e.answer || '—')}</span>${e.double ? ' <small class="muted">doppelt</small>' : ''}</li>`).join('');
    view.innerHTML = `<div class="qmeta"><span>Runde ${g.round}/${g.rounds} · Buchstabe ${esc(g.letter)}</span></div>
      <div class="qsmall">Prüfen: ${esc(g.category)}</div><ul>${rows}</ul>
      <div class="status">Die Spielleitung am Bildschirm entscheidet, was gilt.</div>`;
    return;
  }
  view.innerHTML = `<div class="qmeta"><span>Runde ${g.round}/${g.rounds}</span></div>
    <div class="result ${me.round ? 'good' : 'none'}"><div class="big">+${fmt(me.round)}</div><div class="sub">Punkte in dieser Runde</div></div>
    <div class="mine">Platz <b>${me.place}</b> von ${me.of} · <b>${fmt(me.points)}</b> Punkte</div>`;
}

// --- Montagsmaler --------------------------------------------------------------------------------------
const PALETTE = ['#111827', '#ef4444', '#2563eb', '#16a34a', '#facc15', '#f97316', '#9333ea', '#ffffff'];
const WIDTHS = [4, 10, 28];
let strokes = [];
let pen = { c: 0, w: 1 };
let strokeId = 0;
let pending = [];
let drawing = false;
let flushTimer = null;
let myGuesses = [];

function paint(cv, list) {
  const ctx = cv.getContext('2d');
  ctx.fillStyle = '#ffffff';
  ctx.fillRect(0, 0, cv.width, cv.height);
  list.forEach((st) => paintStroke(cv, st, 0));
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
  if (p.length === 2) {
    ctx.beginPath(); ctx.arc(p[0] * sx, p[1] * sy, ctx.lineWidth / 2, 0, Math.PI * 2); ctx.fill();
    return;
  }
  const start = Math.max(0, from - 2);
  ctx.beginPath();
  ctx.moveTo(p[start] * sx, p[start + 1] * sy);
  for (let i = start + 2; i < p.length; i += 2) ctx.lineTo(p[i] * sx, p[i + 1] * sy);
  ctx.stroke();
}

function flushStroke() {
  if (!pending.length) return;
  sendGame({ stroke: { id: strokeId, c: pen.c, w: pen.w, p: pending } });
  pending = [];
}

function canvasPoint(cv, ev) {
  const r = cv.getBoundingClientRect();
  return [Math.round(((ev.clientX - r.left) / r.width) * 1000), Math.round(((ev.clientY - r.top) / r.height) * 1000)];
}

function setupDrawCanvas(cv) {
  cv.addEventListener('pointerdown', (ev) => {
    ev.preventDefault();
    cv.setPointerCapture(ev.pointerId);
    drawing = true;
    strokeId += 1;
    const pt = canvasPoint(cv, ev);
    strokes.push({ id: strokeId, c: pen.c, w: pen.w, p: [...pt] });
    pending = [...pt];
    paintStroke(cv, strokes[strokes.length - 1], 0);
    clearInterval(flushTimer);
    flushTimer = setInterval(flushStroke, 70);
  });
  cv.addEventListener('pointermove', (ev) => {
    if (!drawing) return;
    const st = strokes[strokes.length - 1];
    const pt = canvasPoint(cv, ev);
    const n = st.p.length;
    if (Math.abs(st.p[n - 2] - pt[0]) + Math.abs(st.p[n - 1] - pt[1]) < 4) return;
    st.p.push(...pt);
    pending.push(...pt);
    paintStroke(cv, st, n);
  });
  const up = () => {
    if (!drawing) return;
    drawing = false;
    clearInterval(flushTimer);
    flushStroke();
  };
  cv.addEventListener('pointerup', up);
  cv.addEventListener('pointercancel', up);
}

function setPen(key, value) {
  pen[key] = value;
  document.querySelectorAll(`[data-pen="${key}"]`).forEach((b) => b.classList.toggle('on', Number(b.dataset.v) === value));
}

function drawUndo() { strokes.pop(); paint($('p-canvas'), strokes); sendGame({ undo: true }); }
function drawClear() { if (confirm('Alles löschen?')) { strokes = []; paint($('p-canvas'), strokes); sendGame({ clear: true }); } }
function drawChoose(i) { sendGame({ choose: i }); }

function sendGuess(ev) {
  ev.preventDefault();
  const input = $('guess-in');
  const text = input.value.trim();
  if (!text) return;
  sendGame({ guess: text });
  myGuesses.push(text);
  input.value = '';
  input.focus();
}

function phoneDrawEvent(e) {
  if (e.kind === 'close') {
    const f = $('guess-note');
    if (f) { f.textContent = `„${e.text}“ ist knapp daneben!`; f.className = 'guess-note close'; }
    return;
  }
  const cv = $('p-canvas');
  if (!cv || cv.dataset.mine === '1') return;          // der Maler malt selbst
  if (e.kind === 'clear') { strokes = []; paint(cv, strokes); }
  else if (e.kind === 'undo') { strokes.pop(); paint(cv, strokes); }
  else if (e.kind === 'stroke') {
    let st = strokes[strokes.length - 1];
    let from = 0;
    if (e.start || !st || st.id !== e.id) { st = { id: e.id, c: e.c || 0, w: e.w === undefined ? 1 : e.w, p: [] }; strokes.push(st); }
    else from = st.p.length;
    st.p.push(...e.p);
    paintStroke(cv, st, from);
  }
}

function renderDrawPhone(g, you) {
  const view = $('view-game');
  if (g.phase === 'final') { viewKey = ''; renderFinalPhone('Montagsmaler', g.ranking, you); return; }
  deadline = Date.now() + (g.remaining_ms || 0);
  durationMs = g.duration_ms || 1;
  const key = `draw:${g.turn}:${g.phase}`;
  const head = `<div class="qmeta"><span>Bild ${g.turn}/${g.turns}</span><span id="p-timer"></span></div>`;
  if (g.phase === 'choose') {
    if (key === viewKey) { tickTimer(); return; }
    viewKey = key;
    myGuesses = [];
    view.innerHTML = g.is_drawer
      ? `${head}<div class="qsmall">Du malst! Such dir ein Wort aus:</div><div class="ptbar"><div id="p-tbar"></div></div>
         <div class="answers">${g.choices.map((w, i) => `<button class="c${i + 1}" onclick="drawChoose(${i})">${esc(w)}</button>`).join('')}</div>`
      : `${head}<div class="turn-line">✏️ <b>${esc(g.drawer_name)}</b> sucht sich ein Wort aus …</div><div class="ptbar"><div id="p-tbar"></div></div>`;
    tickTimer();
    return;
  }
  if (g.phase === 'draw') {
    if (key !== viewKey) {
      viewKey = key;
      strokes = (g.strokes || []).map((st) => ({ ...st, p: [...st.p] }));
      strokeId = Math.max(0, ...strokes.map((st) => st.id || 0)) + 1000;
      if (g.is_drawer) {
        view.innerHTML = `${head}<div class="draw-word">Male: <b>${esc(g.word)}</b></div>
          <div class="ptbar"><div id="p-tbar"></div></div>
          <canvas id="p-canvas" class="p-canvas" width="800" height="600" data-mine="1"></canvas>
          <div class="tools">${PALETTE.map((c, i) => `<button class="sw ${i === pen.c ? 'on' : ''}" data-pen="c" data-v="${i}" style="background:${c}" onclick="setPen('c',${i})"></button>`).join('')}</div>
          <div class="tools">${WIDTHS.map((w, i) => `<button class="secondary wbtn ${i === pen.w ? 'on' : ''}" data-pen="w" data-v="${i}" onclick="setPen('w',${i})"><i style="width:${6 + i * 7}px;height:${6 + i * 7}px"></i></button>`).join('')}
            <span style="flex:1"></span><button class="secondary" onclick="drawUndo()">↶</button><button class="secondary" onclick="drawClear()">🗑</button></div>
          <div class="status" id="p-guessed"></div>`;
        const cv = $('p-canvas');
        paint(cv, strokes);
        setupDrawCanvas(cv);
      } else {
        view.innerHTML = `${head}<div class="hint-p" id="p-hint"></div>
          <div class="ptbar"><div id="p-tbar"></div></div>
          <canvas id="p-canvas" class="p-canvas small" width="800" height="600"></canvas>
          <form class="est-row" onsubmit="sendGuess(event)"><input id="guess-in" placeholder="Was ist das?" autocomplete="off" autocapitalize="off" maxlength="40"><button>Raten</button></form>
          <div class="guess-note" id="guess-note"></div>`;
        paint($('p-canvas'), strokes);
      }
    }
    if (!g.is_drawer) {
      $('p-hint').textContent = g.hint;
      if (g.my_points) {
        const f = $('guess-note');
        f.textContent = `✓ Richtig! +${fmt(g.my_points)}`;
        f.className = 'guess-note right';
        const inp = $('guess-in');
        if (inp) inp.disabled = true;
      }
    } else {
      $('p-guessed').textContent = g.guessed.length ? `✓ ${g.guessed.join(', ')}` : `${g.guessers} raten …`;
    }
    tickTimer();
    return;
  }
  // Aufloesung
  viewKey = key;
  const mine = g.is_drawer ? (g.drawer_points ? `+${fmt(g.drawer_points)} als Maler` : 'Keiner hat es erraten')
    : (g.my_points ? `Richtig! +${fmt(g.my_points)}` : 'Leider nicht erraten');
  view.innerHTML = `${head}<div class="result ${g.my_points || (g.is_drawer && g.drawer_points) ? 'good' : 'none'}">
      <div class="sub">Das Wort war</div><div class="big">${esc(g.word)}</div><div class="sub">${mine}</div></div>
    <div class="mine"><b>${fmt(g.total)}</b> Punkte gesamt</div>`;
}

// --- Schiffe versenken ---------------------------------------------------------------------------------
function shipGridPhone(n, board, fleetCells, tap, cls) {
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
    const can = tap && shot === undefined;
    cells += `<div class="${c} ${can ? 'can' : ''}" ${can ? `onclick="sendGame({shot:${i}})"` : ''}></div>`;
  }
  return `<div class="sgrid ${cls || ''}" style="--n:${n}">${cells}</div>`;
}

function renderShipsPhone(g, you) {
  const view = $('view-game');
  const names = Object.fromEntries(g.players.map((p) => [p.id, p.name]));
  deadline = Date.now() + (g.remaining_ms || 0);
  durationMs = g.duration_ms || 1;
  const head = `<div class="qmeta"><span>Schiffe versenken</span><span id="p-timer"></span></div>`;
  const seat = g.seat;
  if (seat === null || seat === undefined) {
    // Zuschauer
    let line = g.phase === 'place' ? 'Die Flotten werden aufgestellt …' : g.phase === 'final' ? `🏆 ${esc(names[g.winner])} gewinnt` : `${esc(names[g.turn])} schießt`;
    view.innerHTML = `${head}<div class="turn-line">${line}</div>
      ${g.phase === 'place' ? '' : g.players.map((p, i) => `<div class="sbhead"><b>${esc(p.name)}</b> schießt</div>${shipGridPhone(g.n, g.boards[i], g.fleets ? g.fleets[1 - i].flat() : null, false, 'mini2')}`).join('')}`;
    tickTimer();
    return;
  }
  const meP = g.players[seat];
  const enemy = 1 - seat;
  const incoming = g.boards[enemy];          // Schuesse des Gegners auf mein Feld
  if (g.phase === 'place') {
    view.innerHTML = `${head}<div class="qsmall">Deine Flotte</div>
      <div class="ptbar"><div id="p-tbar"></div></div>
      ${shipGridPhone(g.n, { shots: {}, sunk: [] }, g.my_fleet.flat(), false, '')}
      ${meP.ready ? '<div class="turn-line">✓ Bereit – warte auf den Gegner …</div>'
        : '<div class="tools"><button class="secondary" style="flex:1" onclick="sendGame({shuffle:true})">🎲 Neu würfeln</button><button style="flex:1" onclick="sendGame({ready:true})">Bereit</button></div>'}`;
    tickTimer();
    return;
  }
  let line;
  if (g.phase === 'final') line = g.winner === meP.id ? '🏆 Du hast gewonnen!' : `${esc(names[g.winner])} gewinnt`;
  else if (g.your_turn) line = `<b>Du bist dran!</b>${g.last && g.last.by === seat && g.last.hit ? ' Treffer – nochmal!' : ''}`;
  else line = `${esc(names[g.turn])} schießt …`;
  if (g.your_turn) vibrateOnce(`ships:${Object.keys(g.boards[seat].shots).length}:${Object.keys(incoming.shots).length}`);
  view.innerHTML = `${head}<div class="turn-line ${g.your_turn ? 'go' : ''}">${line}</div>
    ${g.your_turn ? '<div class="ptbar"><div id="p-tbar"></div></div>' : ''}
    <div class="sbhead">Gegner (${esc(names[g.players[enemy].id])}) · noch ${g.boards[seat].left} Schiff${g.boards[seat].left === 1 ? '' : 'e'}</div>
    ${shipGridPhone(g.n, g.boards[seat], g.fleets ? g.fleets[enemy].flat() : null, g.your_turn, '')}
    <div class="sbhead">Deine Flotte</div>
    ${shipGridPhone(g.n, incoming, g.my_fleet.flat(), false, 'mini')}`;
  tickTimer();
}

// --- Wer wuerde eher ...? --------------------------------------------------------------------------------
const wweText = (q) => String(q || '').replace(/^…\s*/, '');

function wweVote(id) {
  sendGame({ vote: id });
  document.querySelectorAll('.vote-list button').forEach((b) => b.classList.toggle('picked', b.dataset.id === id));
  $('q-wait').textContent = 'Stimme gespeichert – du kannst sie noch ändern.';
}

function renderWwePhone(g, you) {
  const view = $('view-game');
  if (g.phase === 'final') { renderFinalPhone('Wer würde eher', g.ranking, you); return; }
  const head = `<div class="qmeta"><span>Frage ${g.index}/${g.total}</span>${g.phase === 'question' ? '<span id="p-timer"></span>' : ''}</div>
    <div class="qsmall"><small class="muted">Wer würde eher …</small><br>${esc(wweText(g.question))}</div>`;
  if (g.phase === 'question') {
    deadline = Date.now() + (g.remaining_ms || 0);
    durationMs = g.duration_ms || 1;
    const key = `wwe:q:${g.index}`;
    if (key === viewKey && $('q-wait')) { tickTimer(); return; }
    viewKey = key;
    const list = g.players.map((p) => `<button class="secondary ${g.my_vote === p.id ? 'picked' : ''}" data-id="${esc(p.id)}"
      onclick="wweVote('${esc(p.id)}')">${esc(p.name)}${p.id === g.me ? ' <small>(du)</small>' : ''}</button>`).join('');
    view.innerHTML = `${head}<div class="ptbar"><div id="p-tbar"></div></div>
      <div class="vote-list">${list}</div>
      <div class="status" id="q-wait">${g.my_vote ? 'Stimme gespeichert – du kannst sie noch ändern.' : ''}</div>`;
    tickTimer();
    return;
  }
  viewKey = `wwe:r:${g.index}`;
  const names = Object.fromEntries(g.players.map((p) => [p.id, p.name]));
  const top = g.result.top.length ? g.result.top.join(' & ') : 'Niemand';
  const mine = g.my_vote ? `Deine Stimme: <b>${esc(names[g.my_vote] || '?')}</b>` : 'Du hast nicht abgestimmt.';
  view.innerHTML = `${head}<div class="result ${g.my_points ? 'good' : 'none'}"><div class="sub">Die meisten Stimmen</div>
    <div class="big">${esc(top)}</div><div class="sub">${mine}${g.my_points ? ` · +${g.my_points}` : ''}</div></div>`;
}

// --- Reaktions-Buzzer ---------------------------------------------------------------------------------
let buzzState = '';

function buzz(ev) {
  if (ev) ev.preventDefault();
  if (buzzState !== 'armed' && buzzState !== 'go') return;
  sendGame({ buzz: true });
  const el = $('bz-btn');
  if (el) {
    el.className = `bz-btn ${buzzState === 'armed' ? 'bad' : 'done'}`;
    el.innerHTML = buzzState === 'armed' ? '<b>Zu früh!</b><span>Fehlstart</span>' : '<b>Gedrückt!</b><span>warte auf die anderen …</span>';
  }
  buzzState = 'pressed';
}

function renderBuzzerPhone(g, you) {
  const view = $('view-game');
  if (g.phase === 'final') { buzzState = ''; renderFinalPhone('Buzzer', g.ranking, you); return; }
  const head = `<div class="qmeta"><span>⚡ Buzzer · Runde ${g.round}/${g.rounds}</span></div>`;
  if (g.phase === 'armed' || g.phase === 'go') {
    let cls;
    let inner;
    if (g.false_start) { cls = 'bad'; inner = '<b>Zu früh!</b><span>Fehlstart – nächste Runde wieder</span>'; buzzState = 'pressed'; }
    else if (g.pressed_me) { cls = 'done'; inner = '<b>Gedrückt!</b><span>warte auf die anderen …</span>'; buzzState = 'pressed'; }
    else if (g.phase === 'armed') { cls = 'armed'; inner = '<b>Warten …</b><span>Erst drücken, wenn es grün wird</span>'; buzzState = 'armed'; }
    else { cls = 'go'; inner = '<b>JETZT!</b><span>Drücken!</span>'; buzzState = 'go'; }
    view.innerHTML = `${head}<button id="bz-btn" class="bz-btn ${cls}" onpointerdown="buzz(event)">${inner}</button>`;
    return;
  }
  buzzState = '';
  const m = g.mine;
  let body;
  if (!m) body = '<div class="result none"><div class="big">Nicht gedrückt</div></div>';
  else if (m.false) body = `<div class="result bad"><div class="big">Fehlstart</div><div class="sub">${m.points} Punkte</div></div>`;
  else body = `<div class="result ${m.place === 1 ? 'good' : 'none'}"><div class="big">${m.ms} ms</div><div class="sub">Platz ${m.place}${m.points ? ` · +${m.points}` : ''}</div></div>`;
  const list = (g.results || []).map((r) => `<li class="${r.id === g.me ? 'me' : ''}"><span style="flex:1">${r.false ? '✋' : `${r.place}.`} ${esc(r.name)}</span><b>${r.false ? 'zu früh' : `${r.ms} ms`}</b></li>`).join('');
  view.innerHTML = `${head}${body}<ul>${list}</ul>`;
}

// --- Zeit-Wette ---------------------------------------------------------------------------------------
function timeBet(ev) {
  ev.preventDefault();
  const input = $('tb-input');
  const v = input.value.trim();
  if (!v) return;
  sendGame({ bet: v });
  $('q-wait').textContent = `Tipp gespeichert: ${v.replace('.', ',')} s – du kannst ihn noch ändern.`;
  input.blur();
}

function renderTimeBetPhone(g, you) {
  const view = $('view-game');
  if (g.phase === 'link') { renderLinkPhone(g, 'Zeit-Wette'); return; }
  if (g.phase === 'final') { renderFinalPhone('Zeit-Wette', g.ranking, you); return; }
  const head = `<div class="qmeta"><span>⏱️ Zeit-Wette · Lauf ${g.round}/${g.rounds}</span>${g.phase === 'bet' ? '<span id="p-timer"></span>' : ''}</div>`;
  const hints = [g.best ? `Bestzeit ${esc(g.best)}` : '', g.last ? `zuletzt ${esc(g.last)}` : ''].filter(Boolean).join(' · ');
  const runnerMe = g.runner === g.me;
  if (g.phase === 'bet') {
    deadline = Date.now() + (g.remaining_ms || 0);
    durationMs = g.duration_ms || 1;
    const key = `tb:bet:${g.round}:${g.runner}`;
    if (key === viewKey && (runnerMe || $('tb-input'))) { tickTimer(); return; }
    viewKey = key;
    if (runnerMe) {
      vibrateOnce(key);
      view.innerHTML = `${head}<div class="result good"><div class="big">⏱️ Du läufst gleich!</div>
        <div class="sub">Die anderen schätzen gerade deine Zeit.${hints ? `<br>${hints}` : ''}</div></div><div class="ptbar"><div id="p-tbar"></div></div>`;
    } else {
      view.innerHTML = `${head}<div class="qsmall">Wie schnell ist <b>${esc(g.runner_name)}</b>?</div>
        ${hints ? `<div class="status" style="text-align:left">${hints}</div>` : ''}
        <div class="ptbar"><div id="p-tbar"></div></div>
        <form class="est-row" onsubmit="timeBet(event)"><input id="tb-input" inputmode="decimal" autocomplete="off" placeholder="z. B. 5,2"
          value="${g.my_bet ? esc(g.my_bet.replace(' s', '')) : ''}"><span class="unit">s</span><button>OK</button></form>
        <div class="status" id="q-wait">${g.my_bet ? `Tipp gespeichert: ${esc(g.my_bet)} – du kannst ihn noch ändern.` : ''}</div>`;
    }
    tickTimer();
    return;
  }
  viewKey = `tb:${g.phase}:${g.round}:${g.runner}`;
  if (g.phase === 'go') {
    let body;
    if (runnerMe) {
      vibrateOnce(`tb:go:${g.round}`);
      body = '<div class="result good"><div class="big">⏱️ Ab an die Waage!</div></div>';
    } else {
      body = `<div class="turn-line"><b>${esc(g.runner_name)}</b> ist an der Waage</div>
        <div class="status">${g.my_bet ? `Dein Tipp: <b>${esc(g.my_bet)}</b>` : 'Kein Tipp abgegeben'}</div>`;
    }
    if (!g.online) body += '<div class="status">Die Waage ist gerade offline – der Lauf kommt trotzdem an.</div>';
    view.innerHTML = `${head}${body}`;
    return;
  }
  const r = g.result;
  const m = g.mine;
  const mine = m ? `<div class="sub">Dein Tipp ${esc(m.bet_text)} · daneben ±${esc(m.diff_text)}${m.exact ? ' ⭐' : ''}</div>
    <div class="sub">${m.points ? `Platz ${m.place} · +${m.points}` : `Platz ${m.place}`}</div>` : '';
  view.innerHTML = `${head}<div class="result ${m && m.place === 1 ? 'good' : 'none'}"><div class="sub">${esc(r.name)}</div>
    <div class="big">${esc(r.time)}</div>${r.best ? '<div class="sub">🏆 Neue Bestzeit!</div>' : ''}${mine}</div>
    <ul>${r.rows.map((x) => `<li class="${x.id === g.me ? 'me' : ''}"><span style="flex:1">${x.place}. ${esc(x.name)}</span><b>${esc(x.bet_text)}</b></li>`).join('')}</ul>`;
}

// --- Bluff-Quiz -------------------------------------------------------------------------------------
const LETTERS = 'ABCDEFGHIJKL';

function bluffLie(ev) {
  ev.preventDefault();
  const input = $('bl-input');
  const v = input.value.trim();
  if (!v) return;
  sendGame({ lie: v });
  $('q-wait').textContent = `Gespeichert: „${v}“ – du kannst sie noch ändern.`;
  input.blur();
}

function bluffPick(i) {
  sendGame({ pick: i });
  document.querySelectorAll('.vote-list button').forEach((b) => b.classList.toggle('picked', Number(b.dataset.i) === i));
  $('q-wait').textContent = 'Gewählt – du kannst noch umentscheiden.';
}

function renderBluffPhone(g, you) {
  const view = $('view-game');
  if (g.phase === 'final') { renderFinalPhone('Bluff-Quiz', g.ranking, you); return; }
  const running = g.phase === 'write' || g.phase === 'vote';
  const head = `<div class="qmeta"><span>🤥 Frage ${g.index}/${g.total}</span>${running ? '<span id="p-timer"></span>' : ''}</div>
    <div class="qsmall">${esc(g.question)}</div>`;
  if (running) {
    deadline = Date.now() + (g.remaining_ms || 0);
    durationMs = g.duration_ms || 1;
  }
  const key = `bluff:${g.phase}:${g.index}`;
  if (g.phase === 'write') {
    if (key === viewKey && $('bl-input')) { tickTimer(); return; }
    viewKey = key;
    view.innerHTML = `${head}<div class="ptbar"><div id="p-tbar"></div></div>
      <div class="status" style="text-align:left">Erfinde eine Antwort, auf die die anderen reinfallen.</div>
      <form class="est-row" onsubmit="bluffLie(event)"><input id="bl-input" maxlength="40" autocomplete="off" placeholder="Deine Lüge"
        value="${esc(g.my_lie || '')}"><button>OK</button></form>
      <div class="status" id="q-wait">${g.my_lie ? `Gespeichert: „${esc(g.my_lie)}“ – du kannst sie noch ändern.` : ''}</div>`;
    tickTimer();
    return;
  }
  if (g.phase === 'vote') {
    if (key === viewKey && $('q-wait')) { tickTimer(); return; }
    viewKey = key;
    const list = g.options.map((o, i) => {
      const own = (g.mine || []).includes(i);
      return `<button class="secondary ${g.my_pick === i ? 'picked' : ''}" data-i="${i}" ${own ? 'disabled' : ''}
        onclick="bluffPick(${i})"><b>${LETTERS[i]}</b> ${esc(o)}${own ? ' <small>(deine)</small>' : ''}</button>`;
    }).join('');
    view.innerHTML = `${head}<div class="ptbar"><div id="p-tbar"></div></div><div class="status" style="text-align:left">Welche Antwort ist die echte?</div>
      <div class="vote-list one">${list}</div><div class="status" id="q-wait">${g.my_pick !== null && g.my_pick !== undefined ? 'Gewählt – du kannst noch umentscheiden.' : ''}</div>`;
    tickTimer();
    return;
  }
  viewKey = key;
  const big = g.my_pick === null || g.my_pick === undefined ? 'Nicht gewählt' : (g.my_right ? 'Richtig!' : 'Reingefallen!');
  view.innerHTML = `${head}<div class="result ${g.my_right ? 'good' : 'bad'}"><div class="big">${big}</div>
    <div class="sub">Richtig war: <b>${esc(g.truth)}</b></div>${g.my_points ? `<div class="sub">+${fmt(g.my_points)} Punkte</div>` : ''}</div>`;
}

// --- Undercover --------------------------------------------------------------------------------------
let ucShow = false;
const UC_ROLE = { civil: 'Bürger', undercover: 'Undercover' };

function ucToggle() { ucShow = !ucShow; const el = $('uc-word'); if (el) el.classList.toggle('shown', ucShow); }

function ucVote(id) {
  sendGame({ vote: id });
  document.querySelectorAll('.vote-list button').forEach((b) => b.classList.toggle('picked', b.dataset.id === id));
  $('q-wait').textContent = 'Stimme gespeichert – du kannst sie noch ändern.';
}

function renderUndercoverPhone(g, you) {
  const view = $('view-game');
  if (g.phase === 'final') {
    ucShow = false;
    const won = g.my_role && g.my_role === g.winner;
    const me = (g.ranking || []).find((r) => r.name === you.name) || {};
    view.innerHTML = `<div class="qmeta"><span>🕵️ Undercover vorbei</span></div>
      <div class="result ${won ? 'good' : (g.my_role ? 'bad' : 'none')}"><div class="big">${g.winner === 'civil' ? 'Bürger gewinnen' : 'Undercover gewinnen'}</div>
      ${g.my_role ? `<div class="sub">Du warst ${UC_ROLE[g.my_role]}${me.points ? ` · +${fmt(me.points)}` : ''}</div>` : ''}
      <div class="sub">Bürger: <b>${esc(g.words.civil)}</b> · Undercover: <b>${esc(g.words.undercover)}</b></div>
      <div class="sub">Undercover: ${esc(g.undercover.join(', '))}</div></div>
      <div class="status">Gleich geht es am Bildschirm weiter.</div>`;
    return;
  }
  const head = `<div class="qmeta"><span>🕵️ Undercover · Runde ${g.round}</span>${g.phase === 'vote' ? '<span id="p-timer"></span>' : ''}</div>`;
  if (!g.playing) { view.innerHTML = `${head}<div class="turn-line">Du schaust zu.</div>`; return; }
  const word = `<button id="uc-word" class="uc-word ${ucShow ? 'shown' : ''}" onclick="ucToggle()"><span class="hide">Antippen: dein geheimes Wort</span>
    <span class="show">${esc(g.word)}</span></button>`;
  const outLine = g.alive ? '' : '<div class="result bad"><div class="big">Du bist raus</div><div class="sub">Nicht verraten, was du weißt!</div></div>';
  if (g.phase === 'hints') {
    viewKey = `uc:h:${g.round}`;
    const pos = g.order.findIndex((p) => p.id === g.me);
    view.innerHTML = `${head}${word}${outLine}
      ${g.alive ? `<div class="turn-line">Sag reihum ein Hinweiswort${pos >= 0 ? ` – du bist <b>${pos + 1}.</b>` : ''}</div>` : ''}
      <div class="status">Pass auf: wer passt nicht zu deinem Wort?</div>`;
    return;
  }
  if (g.phase === 'vote') {
    deadline = Date.now() + (g.remaining_ms || 0);
    durationMs = g.duration_ms || 1;
    const key = `uc:v:${g.round}`;
    if (key === viewKey && $('q-wait')) { tickTimer(); return; }
    viewKey = key;
    const list = g.alive ? g.order.filter((p) => p.id !== g.me).map((p) => `<button class="secondary ${g.my_vote === p.id ? 'picked' : ''}" data-id="${esc(p.id)}"
      onclick="ucVote('${esc(p.id)}')">${esc(p.name)}</button>`).join('') : '';
    view.innerHTML = `${head}${word}${outLine}<div class="ptbar"><div id="p-tbar"></div></div>
      ${g.alive ? '<div class="qsmall">Wer ist Undercover?</div>' : ''}<div class="vote-list">${list}</div>
      <div class="status" id="q-wait">${g.my_vote ? 'Stimme gespeichert – du kannst sie noch ändern.' : ''}</div>`;
    tickTimer();
    return;
  }
  viewKey = `uc:r:${g.round}`;
  const l = g.last || {};
  const line = l.out ? `<b>${esc(l.out.name)}</b> ist raus – war <b>${UC_ROLE[l.out.role]}</b>` : 'Niemand fliegt raus';
  view.innerHTML = `${head}${word}<div class="turn-line">${line}</div>
    ${g.winner ? `<div class="result good"><div class="big">${g.winner === 'civil' ? 'Die Bürger gewinnen!' : 'Die Undercover gewinnen!'}</div></div>` : ''}`;
}

// --- Tabu ---------------------------------------------------------------------------------------------
const TEAM_COLORS = ['t0', 't1'];
let tabuWord = '';

function tabuCard(c) {
  return `<div class="tabu-card"><div class="tw">${esc(c.w)}</div><ul>${c.t.map((t) => `<li>${esc(t)}</li>`).join('')}</ul></div>`;
}

function renderTabuPhone(g, you) {
  const view = $('view-game');
  const myTeam = g.my_team;
  const teamName = myTeam === null || myTeam === undefined ? '' : g.teams[myTeam].name;
  if (g.phase === 'final') {
    const won = g.winner === null ? 'Unentschieden' : `${g.teams[g.winner].name} gewinnt`;
    renderFinalPhone('Tabu', g.ranking, you);
    view.querySelector('.qmeta').insertAdjacentHTML('afterend', `<div class="result ${g.winner === myTeam ? 'good' : 'none'}"><div class="big">${esc(won)}</div>
      <div class="sub">${esc(g.teams[0].name)} ${g.teams[0].score} : ${g.teams[1].score} ${esc(g.teams[1].name)}</div></div>`);
    return;
  }
  const scores = g.teams.map((t, i) => `${esc(t.name)} <b>${t.score}</b>`).join(' · ');
  const head = `<div class="qmeta"><span class="tb-mine ${TEAM_COLORS[myTeam] || ''}">${teamName ? esc(teamName) : 'Zuschauer'}</span>${g.phase === 'play' ? '<span id="p-timer"></span>' : `<span>${scores}</span>`}</div>`;
  if (g.phase === 'teams') {
    const mine = myTeam === null || myTeam === undefined ? [] : g.teams[myTeam].members;
    view.innerHTML = `${head}<div class="turn-line">Du bist in <b>${esc(teamName || '–')}</b></div>
      <ul>${mine.map((m) => `<li class="${m.id === g.me ? 'me' : ''}">${esc(m.name)}</li>`).join('')}</ul>
      <div class="status">Die Spielleitung kann die Teams noch neu mischen.</div>`;
    return;
  }
  if (g.phase === 'ready') {
    if (g.explainer === g.me) {
      vibrateOnce(`tabu:${g.turn}`);
      view.innerHTML = `${head}<div class="result good"><div class="big">Du erklärst!</div><div class="sub">Dein Team rät laut. Verbotene Wörter sind tabu.</div></div>
        <button class="wide" onclick="sendGame({go:true})">Start</button>`;
    } else {
      const same = myTeam === g.team;
      view.innerHTML = `${head}<div class="turn-line"><b>${esc(g.explainer_name)}</b> erklärt für ${esc(g.teams[g.team].name)}</div>
        <div class="status">${same ? 'Gleich laut mitraten!' : (myTeam === null || myTeam === undefined ? '' : 'Pass auf, ob ein verbotenes Wort fällt!')}</div>`;
    }
    return;
  }
  if (g.phase === 'play') {
    deadline = Date.now() + (g.remaining_ms || 0);
    durationMs = g.duration_ms || 1;
    let body;
    if (g.role === 'explainer') {
      body = `${tabuCard(g.card)}<div class="tabu-btns"><button class="secondary" onclick="sendGame({card:'skip'})">⏭ Weiter</button>
        <button class="ok" onclick="sendGame({card:'right'})">✓ Erraten</button></div>`;
    } else if (g.role === 'watcher') {
      tabuWord = g.card.w;
      body = `${tabuCard(g.card)}<button class="wide danger" onclick="sendGame({ card: 'tabu', w: tabuWord })">🚨 Tabu!</button>
        <div class="status">Drücken, wenn ${esc(g.explainer_name)} ein verbotenes Wort sagt.</div>`;
    } else if (g.role === 'guesser') {
      body = `<div class="result good"><div class="big">Rate laut!</div><div class="sub">${esc(g.explainer_name)} erklärt dir die Begriffe.</div></div>`;
    } else {
      body = '<div class="turn-line">Du schaust zu.</div>';
    }
    view.innerHTML = `${head}<div class="ptbar"><div id="p-tbar"></div></div>${body}`;
    tickTimer();
    return;
  }
  const r = (g.log || []).filter((x) => x.result === 'right').length;
  view.innerHTML = `${head}<div class="turn-line">Zug vorbei: <b>${esc(g.explainer_name)}</b> – ${r} erraten</div>
    <div class="status">${scores}</div>`;
}

// --- Heisse Kartoffel -----------------------------------------------------------------------------------
function potatoWord(ev) {
  ev.preventDefault();
  const input = $('pt-input');
  const v = input.value.trim();
  if (!v) return;
  sendGame({ word: v });
  $('q-wait').textContent = 'Wird geprüft …';
}

function renderPotatoPhone(g, you) {
  const view = $('view-game');
  if (g.phase === 'final') { renderFinalPhone('Heiße Kartoffel', g.ranking, you); return; }
  const head = `<div class="qmeta"><span>💣 Runde ${g.round}/${g.rounds}</span><span>${g.count} Wörter</span></div>
    <div class="pt-task small">${esc(g.category)} mit <b>${esc(g.letter)}</b></div>`;
  const mine = g.holder === g.me;
  if (g.phase === 'play' && mine) {
    const key = `pt:${g.round}:${g.count}`;
    if (key === viewKey && $('pt-input')) return;
    viewKey = key;
    vibrateOnce(key);
    view.innerHTML = `${head}<div class="pt-hot">💣 Du hast die Bombe!</div>
      <form class="est-row" onsubmit="potatoWord(event)"><input id="pt-input" maxlength="30" autocomplete="off" autocapitalize="words"
        placeholder="${esc(g.letter)} …"><button>Weg damit</button></form><div class="status" id="q-wait"></div>`;
    $('pt-input').focus();
    return;
  }
  viewKey = `pt:${g.phase}:${g.round}:${g.holder}`;
  const last = (g.words || []).slice(-3).reverse().map((w) => `<li><span style="flex:1">${esc(w.word)}</span><small>${esc(w.name)}</small></li>`).join('');
  let body;
  if (g.phase === 'ready') body = `<div class="turn-line">Gleich geht's los – die Bombe startet bei <b>${esc(g.holder_name)}</b></div>`;
  else if (g.phase === 'play') body = `<div class="turn-line"><b>${esc(g.holder_name)}</b> hat die Bombe …</div>`;
  else {
    const boom = g.loser === g.me;
    body = `<div class="result ${boom ? 'bad' : 'good'}"><div class="big">${boom ? '💥 Bumm – erwischt!' : `💥 ${esc(g.loser_name)} hat's erwischt`}</div>
      ${g.my_points ? `<div class="sub">+${g.my_points} Punkte</div>` : ''}</div>`;
  }
  view.innerHTML = `${head}${body}${last ? `<ul>${last}</ul>` : ''}`;
}

// --- Team-Staffel ---------------------------------------------------------------------------------------
function renderRelayPhone(g, you) {
  const view = $('view-game');
  if (g.phase === 'link') { renderLinkPhone(g, 'Team-Staffel'); return; }
  if (g.phase === 'final') {
    renderFinalPhone('Team-Staffel', g.ranking, you);
    const t = g.winner === null || g.winner === undefined ? 'Unentschieden' : `${g.teams[g.winner].name} gewinnt`;
    view.querySelector('.qmeta').insertAdjacentHTML('afterend', `<div class="result ${g.winner === g.my_team ? 'good' : 'none'}"><div class="big">${esc(t)}</div>
      <div class="sub">${g.teams.map((x) => `${esc(x.name)} Ø ${esc(x.avg || '–')}`).join(' · ')}</div></div>`);
    return;
  }
  const team = g.my_team === null || g.my_team === undefined ? null : g.teams[g.my_team];
  const head = `<div class="qmeta"><span class="tb-mine t${g.my_team}">${team ? esc(team.name) : 'Zuschauer'}</span><span>${g.phase === 'teams' ? 'Teams' : `Lauf ${g.run}/${g.runs}`}</span></div>`;
  let body;
  if (g.phase === 'teams') {
    body = `<div class="turn-line">Du bist in <b>${team ? esc(team.name) : '–'}</b></div>
      <ul>${team ? team.members.map((m) => `<li class="${m.id === g.me ? 'me' : ''}">${esc(m.name)}</li>`).join('') : ''}</ul>`;
  } else if (g.phase === 'turn' && g.runner === g.me) {
    vibrateOnce(`relay:${g.run}`);
    body = '<div class="result good"><div class="big">🏃 Du bist dran!</div><div class="sub">Ab an die Waage.</div></div>';
  } else if (g.phase === 'turn') {
    body = `<div class="turn-line"><b>${esc(g.runner_name)}</b> (${esc(g.teams[g.team].name)}) ist an der Waage</div>`;
  } else {
    body = `<div class="result none"><div class="sub">${esc(g.runner_name)}</div><div class="big">${esc(g.last || '–')}</div></div>`;
  }
  const avgs = g.teams.map((x) => `<li><span style="flex:1">${esc(x.name)}</span><b>${x.avg ? `Ø ${esc(x.avg)}` : '–'}</b></li>`).join('');
  view.innerHTML = `${head}${body}${g.phase === 'teams' ? '' : `<ul>${avgs}</ul>`}`;
}

// --- Werwolf ---------------------------------------------------------------------------------------------
const WW_ROLE = { wolf: 'Werwolf', seer: 'Seherin', witch: 'Hexe', hunter: 'Jäger', villager: 'Dorfbewohner' };
const WW_ICON = { wolf: '🐺', seer: '🔮', witch: '🧪', hunter: '🏹', villager: '🧑‍🌾' };
const WW_TEXT = {
  wolf: 'Nachts wählst du mit dem Rudel ein Opfer. Tagsüber: unauffällig bleiben!',
  seer: 'Jede Nacht darfst du bei einem Spieler sehen, ob er ein Werwolf ist.',
  witch: 'Du hast einen Heiltrank und einen Gifttrank – jeden einmal.',
  hunter: 'Wenn du stirbst, nimmst du jemanden mit.',
  villager: 'Finde mit den anderen die Werwölfe!',
};
let wwShow = false;

function wwToggle() { wwShow = !wwShow; const el = $('ww-card'); if (el) el.classList.toggle('shown', wwShow); }
function wwPick(id) { sendGame({ target: id }); }

function wwButtons(list, picked, fn) {
  return `<div class="vote-list">${list.map((p) => `<button class="secondary ${picked === p.id ? 'picked' : ''}" onclick="${fn}('${esc(p.id)}')">${esc(p.name)}</button>`).join('')}</div>`;
}

function renderWerwolfPhone(g, you) {
  const view = $('view-game');
  if (g.phase === 'final') {
    wwShow = false;
    const won = g.my_role && ((g.my_role === 'wolf') === (g.winner === 'wolves'));
    view.innerHTML = `<div class="qmeta"><span>🐺 Werwolf vorbei</span></div>
      <div class="result ${won ? 'good' : 'bad'}"><div class="big">${g.winner === 'village' ? '🏡 Das Dorf gewinnt' : '🐺 Die Werwölfe gewinnen'}</div>
      ${g.my_role ? `<div class="sub">Du warst ${WW_ROLE[g.my_role]}${won ? ' · +500' : ''}</div>` : ''}</div>
      <ul>${g.roles.map((r) => `<li class="${r.name === you.name ? 'me' : ''}"><span style="flex:1">${r.alive ? '' : '💀 '}${esc(r.name)}</span><b>${WW_ICON[r.role]} ${WW_ROLE[r.role]}</b></li>`).join('')}</ul>`;
    return;
  }
  const timed = ['night', 'witch', 'hunter', 'vote'].includes(g.phase);
  const head = `<div class="qmeta"><span>🐺 ${g.phase === 'night' || g.phase === 'witch' || g.phase === 'roles' ? `Nacht ${Math.max(1, g.night)}` : `Tag ${g.day || 1}`}</span>${timed ? '<span id="p-timer"></span>' : ''}</div>`;
  if (!g.playing) { view.innerHTML = `${head}<div class="turn-line">Du schaust zu.</div>`; return; }
  if (timed) {
    deadline = Date.now() + (g.remaining_ms || 0);
    durationMs = g.duration_ms || 1;
  }
  const r = g.my_role;
  const pack = r === 'wolf' && g.pack && g.pack.length ? `<div class="sub">Dein Rudel: ${esc(g.pack.join(', '))}</div>` : '';
  const checks = r === 'seer' && g.checks && g.checks.length
    ? `<div class="sub">${g.checks.map((c) => `${esc(c.name)}: ${c.wolf ? '🐺 Werwolf' : '✓ kein Werwolf'}`).join('<br>')}</div>` : '';
  const card = `<button id="ww-card" class="uc-word ww-card ${wwShow ? 'shown' : ''}" onclick="wwToggle()"><span class="hide">Antippen: deine Rolle</span>
    <span class="show">${WW_ICON[r]} ${WW_ROLE[r]}<small>${WW_TEXT[r]}</small>${pack}${checks}</span></button>`;
  const others = g.alive.filter((p) => p.id !== g.me);
  let body = '';
  if (!g.my_alive && g.phase !== 'hunter') {
    body = '<div class="result bad"><div class="big">💀 Du bist tot</div><div class="sub">Bitte nichts mehr verraten!</div></div>';
  } else if (g.phase === 'roles') {
    body = g.my_acted || g.seen_me ? '' : '<button class="wide" onclick="sendGame({seen:true}); this.disabled=true; this.textContent=\'Gleich wird es Nacht …\'">Verstanden</button>';
  } else if (g.phase === 'night') {
    if (r === 'wolf') {
      const votes = (g.wolf_votes || []).map((v) => `${esc(v.wolf)} → ${esc(v.target)}`).join(' · ');
      body = `<div class="qsmall">🐺 Wen holt das Rudel?</div>${wwButtons(others.filter((p) => !(g.pack || []).includes(p.name)), g.my_target, 'wwPick')}
        ${votes ? `<div class="status">${votes}</div>` : ''}`;
    } else if (r === 'seer' && !g.my_acted) {
      body = `<div class="qsmall">🔮 Wen willst du prüfen?</div>${wwButtons(others, null, 'wwPick')}`;
    } else if (r === 'seer') {
      const c = g.checks[g.checks.length - 1];
      body = `<div class="result ${c.wolf ? 'bad' : 'good'}"><div class="big">${esc(c.name)}</div><div class="sub">${c.wolf ? '🐺 ist ein Werwolf!' : '✓ ist kein Werwolf'}</div></div>`;
    } else if (!g.my_acted) {
      body = `<div class="qsmall">Wen verdächtigst du?</div><div class="status" style="text-align:left">Zählt nicht – nur damit alle gleich lang tippen.</div>${wwButtons(others, null, 'wwPick')}`;
    } else {
      body = '<div class="turn-line">Danke – warte auf den Morgen …</div>';
    }
  } else if (g.phase === 'witch') {
    if (r === 'witch' && !g.my_acted) {
      const victim = g.victim_name ? `Die Werwölfe haben <b>${esc(g.victim_name)}</b> gewählt.` : 'Die Werwölfe haben niemanden gewählt.';
      const heal = g.heal_left && g.victim_name && !g.healed ? `<button class="wide ok" onclick="sendGame({witch:'heal'})">💚 ${esc(g.victim_name)} heilen</button>` : (g.healed ? '<div class="status">💚 Geheilt</div>' : '');
      const poison = g.poison_left && !g.poisoned
        ? `<div class="qsmall" style="margin-top:12px">☠️ Vergiften?</div><div class="vote-list">${others.map((p) => `<button class="secondary" onclick="if(confirm('${esc(p.name)} vergiften?')) sendGame({witch:'poison', target:'${esc(p.id)}'})">${esc(p.name)}</button>`).join('')}</div>`
        : (g.poisoned ? `<div class="status">☠️ ${esc(g.poisoned)} vergiftet</div>` : '');
      body = `<div class="turn-line">🧪 ${victim}</div>${heal}${poison}<button class="wide" onclick="sendGame({witch:'done'})">Fertig</button>`;
    } else if (!g.my_acted) {
      body = '<div class="turn-line">Die Nacht geht zu Ende …</div><button class="wide" onclick="sendGame({done:true})">Weiter</button>';
    } else {
      body = '<div class="turn-line">Warte auf den Morgen …</div>';
    }
  } else if (g.phase === 'hunter') {
    body = g.i_am_hunter
      ? `<div class="qsmall">🏹 Du stirbst – wen nimmst du mit?</div>${wwButtons(g.alive, null, 'wwPick')}`
      : '<div class="turn-line">🏹 Der Jäger wählt, wen er mitnimmt …</div>';
  } else if (g.phase === 'vote') {
    body = `<div class="qsmall">Wer soll gehen?</div>${wwButtons(others, g.my_vote, 'wwPick')}`;
  } else if (g.phase === 'dawn' || g.phase === 'day') {
    const d = (g.recent || []).map((x) => `${esc(x.name)} (${WW_ROLE[x.role]})`).join(', ');
    body = `<div class="turn-line">${d ? `💀 ${d}` : 'Niemand ist gestorben'}</div>${g.phase === 'day' ? '<div class="status">Diskutiert am Tisch – gleich wird abgestimmt.</div>' : ''}`;
  } else {
    const v = g.verdict || {};
    body = `<div class="turn-line">${v.out ? `<b>${esc(v.out.name)}</b> muss gehen – war ${WW_ROLE[v.out.role]}` : 'Niemand muss gehen'}</div>`;
  }
  view.innerHTML = `${head}${card}${timed ? '<div class="ptbar"><div id="p-tbar"></div></div>' : ''}${body}`;
  tickTimer();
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
    else if (s.game_id === 'slf') renderSlfPhone(s.game, s.you);
    else if (s.game_id === 'draw') renderDrawPhone(s.game, s.you);
    else if (s.game_id === 'ships') renderShipsPhone(s.game, s.you);
    else if (s.game_id === 'wwe') renderWwePhone(s.game, s.you);
    else if (s.game_id === 'buzzer') renderBuzzerPhone(s.game, s.you);
    else if (s.game_id === 'timebet') renderTimeBetPhone(s.game, s.you);
    else if (s.game_id === 'bluff') renderBluffPhone(s.game, s.you);
    else if (s.game_id === 'undercover') renderUndercoverPhone(s.game, s.you);
    else if (s.game_id === 'tabu') renderTabuPhone(s.game, s.you);
    else if (s.game_id === 'potato') renderPotatoPhone(s.game, s.you);
    else if (s.game_id === 'relay') renderRelayPhone(s.game, s.you);
    else if (s.game_id === 'werwolf') renderWerwolfPhone(s.game, s.you);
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
    else if (msg.type === 'game_event') {
      // Laufzeitmessung (Buzzer): sofort zurueck, sonst Live-Ereignis des Spiels (Montagsmaler)
      if (msg.event && msg.event.kind === 'ping') sendGame({ pong: msg.event.t });
      else if (msg.event && msg.event.kind === 'notice') { const w = $('q-wait'); if (w) w.textContent = msg.event.text; else status(msg.event.text); }
      else phoneDrawEvent(msg.event);
    }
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
