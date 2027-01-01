// Handy: Duelle, Waagen-Spiele, Stadt-Land-Fluss, Montagsmaler, Schiffe versenken (nach common.js, vor play.js geladen).
'use strict';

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
    // Abstimmen: fremde Antworten antippen, die raus sollen. Raus, wenn mehr als die Haelfte der anderen es will.
    const rows = g.entries.map((e) => {
      let right;
      if (e.auto_out) right = '<small class="muted">falscher Buchstabe</small>';
      else if (!e.answer) right = '';
      else if (e.votable) right = `<button class="vote-btn ${e.my_vote ? 'on' : ''}" onclick="slfVote('${esc(e.player)}', ${!e.my_vote})">${e.my_vote ? '✕ raus' : 'raus?'}</button>`;
      else if (e.name === you.name) right = '<small class="muted">deine</small>';
      const count = e.answer && !e.auto_out && !e.by_host && e.votes ? `<small class="muted">${e.votes}/${e.needed}</small>` : '';
      const host = e.by_host ? '<small class="muted">Spielleitung</small>' : '';
      return `<li class="${e.name === you.name ? 'me' : ''}"><span class="vname">${esc(e.name)}</span>
        <span class="vans ${e.valid ? '' : 'strike'}">${esc(e.answer || '—')}${e.double ? ' <small class="muted">doppelt</small>' : ''}</span>
        ${count}${host}${right}</li>`;
    }).join('');
    const foot = g.can_vote
      ? `<button class="wide ${g.vote_done ? 'secondary' : ''}" onclick="slfVoteDone(${!g.vote_done})">${g.vote_done ? '✓ Fertig – zurücknehmen' : 'Fertig – alles geprüft'}</button>
         <div class="status">Tippe an, was raus ist. Raus ist eine Antwort, wenn mehr als die Hälfte der anderen sie rauswählt.</div>`
      : '<div class="status">Du hast diese Runde nicht mitgeschrieben und stimmst nicht mit ab.</div>';
    view.innerHTML = `<div class="qmeta"><span>Runde ${g.round}/${g.rounds} · Buchstabe ${esc(g.letter)}</span><span>${g.voters_done}/${g.voters} fertig</span></div>
      <div class="qsmall">Abstimmen: ${esc(g.category)}</div><ul class="slf-vote">${rows}</ul>${foot}`;
    return;
  }
  view.innerHTML = `<div class="qmeta"><span>Runde ${g.round}/${g.rounds}</span></div>
    <div class="result ${me.round ? 'good' : 'none'}"><div class="big">+${fmt(me.round)}</div><div class="sub">Punkte in dieser Runde</div></div>
    <div class="mine">Platz <b>${me.place}</b> von ${me.of} · <b>${fmt(me.points)}</b> Punkte</div>`;
}

function slfVote(player, out) { sendGame({ vote: player, out }); }
function slfVoteDone(done) { sendGame({ vote_done: done }); }

// --- Montagsmaler --------------------------------------------------------------------------------------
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

let strokesTurn = 0;

function phoneDrawEvent(e) {
  if (e.kind === 'sync') {                              // nach dem (Wieder-)Verbinden: bisherige Zeichnung
    strokesTurn = e.turn;
    strokes = (e.strokes || []).map((st) => ({ ...st, p: [...st.p] }));
    strokeId = Math.max(0, ...strokes.map((st) => st.id || 0)) + 1000;
    const c = $('p-canvas');
    if (c) paint(c, strokes);
    return;
  }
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
      if (g.turn !== strokesTurn) { strokesTurn = g.turn; strokes = []; }   // neues Bild beginnt leer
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

