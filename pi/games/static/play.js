// Handy: Raumcode + Name eingeben, danach live verbunden. Bricht das WLAN kurz weg, geht es mit dem
// gespeicherten Zugang (Token) automatisch weiter - gleicher Name, gleiche Punkte.
//
// Wiederverbinden nach Bildschirm aus / WLAN weg: Das Handy schickt alle 10 s ein Lebenszeichen und baut die
// Verbindung neu auf, wenn 25 s nichts vom Pi kam. Beim Aufwachen (Bildschirm an, WLAN wieder da) prueft es sofort,
// denn eine Verbindung von vor dem Einschlafen wirkt oft noch offen, ist aber tot. Geht der Zugang verloren (z.B.
// Anmeldefenster neu geoeffnet), stehen Name und Code schon im Formular: dasselbe Handy bekommt seinen Platz zurueck.
'use strict';

const STORE = 'wage-games';
const NAME_KEY = 'wage-games-name';   // zuletzt benutzter Name, bleibt auch ohne gueltigen Zugang
const PING_MS = 10000;                 // Lebenszeichen an den Pi
const DEAD_MS = 25000;                 // so lange ohne Nachricht vom Pi: Verbindung gilt als tot
const WAKE_CHECK_MS = 4000;            // nach dem Aufwachen: so lange auf die Antwort warten
const CONNECT_STUCK_MS = 8000;         // Verbindungsaufbau, der so lange haengt, wird neu gestartet
const HINT_AFTER = 6;                  // Fehlversuche, bis der Hinweis zum WLAN erscheint

let ws = null;
let session = load();
let retry = 0;
let wantConnection = false;
let lastRx = 0;                        // letzte Nachricht vom Pi (ms)
let connectAt = 0;                     // Beginn des laufenden Verbindungsaufbaus (ms)
let retryTimer = null;
let wakeTimer = null;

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

let deadline = 0;
let durationMs = 1;
let viewKey = '';          // aktuelle Frage/Phase: Eingaben nur bei Wechsel neu aufbauen

function show(view) {
  ['view-join', 'view-lobby', 'view-game', 'view-closed'].forEach((v) => { $(v).hidden = v !== view; });
}
function status(text) { $('status').textContent = text || ''; }

function rememberName(name) {
  try { localStorage.setItem(NAME_KEY, name); } catch (_) { /* privater Modus */ }
}
function lastName() {
  try { return localStorage.getItem(NAME_KEY) || ''; } catch (_) { return ''; }
}

function showJoin(error) {
  wantConnection = false;
  clearTimeout(retryTimer);
  retryTimer = null;
  dropSocket();
  show('view-join');
  const params = new URLSearchParams(location.search);
  const code = $('join-code');
  if (!code.value) code.value = (params.get('code') || '').toUpperCase();
  if (!$('join-name').value) $('join-name').value = (session && session.name) || lastName();
  $('join-error').textContent = error || '';
  $('join-hint').textContent = '';
  status('');
  prefillFromDevice();
}

// Kennt der Pi dieses Handy schon (MAC-Adresse)? Dann Name und Code vorbelegen - ein Tippen genuegt.
async function prefillFromDevice() {
  try {
    const res = await fetch('/api/whoami', { cache: 'no-store' });
    const d = res.ok ? await res.json() : {};
    if (!d.name || $('view-join').hidden) return;
    if (!$('join-code').value) $('join-code').value = d.code || '';
    if (!$('join-name').value) $('join-name').value = d.name;
    if ($('join-name').value.trim().toLowerCase() === d.name.toLowerCase()) {
      $('join-hint').textContent = `Du warst schon als „${d.name}“ dabei – tippe auf „Mitspielen“, deine Punkte bleiben.`;
    }
  } catch (_) { /* egal: dann eben von Hand */ }
}

function showClosed(title, text) {
  wantConnection = false;
  clearTimeout(retryTimer);
  retryTimer = null;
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

// --- gemeinsames Ende -------------------------------------------------------------------------------
function renderFinalPhone(title, ranking, you) {
  const me = (ranking || []).find((r) => r.name === you.name) || {};
  $('view-game').innerHTML = `<div class="qmeta"><span>${esc(title)} vorbei</span></div>
    <div class="place-big">${me.place === 1 ? '🏆 ' : ''}Platz ${me.place || '–'}</div>
    <div class="mine"><b>${fmt(me.points)}</b> Punkte</div>
    <ul>${(ranking || []).map((r) => `<li class="${r.name === you.name ? 'me' : ''}"><span style="flex:1">${r.place}. ${esc(r.name)}</span><b>${fmt(r.points)}</b></li>`).join('')}</ul>
    <div class="status">Gleich geht es am Bildschirm weiter.</div>`;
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

let rulesGameId = '';
function render(s) {
  if (!s.you || !s.room) return;
  rulesGameId = s.game_id && s.game ? s.game_id : '';
  $('rules-btn').hidden = !rulesGameId;
  if (!rulesGameId) closeRules();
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

// Alte Verbindung loslassen: ihre Ereignisse (auch ein spaetes "replaced") duerfen nichts mehr ausloesen
function dropSocket() {
  if (!ws) return;
  const old = ws;
  ws = null;
  old.onopen = null;
  old.onmessage = null;
  old.onclose = null;
  old.onerror = null;
  try { old.close(); } catch (_) { /* egal */ }
}

function scheduleRetry() {
  if (retryTimer || !wantConnection) return;
  retry += 1;
  status(retry >= HINT_AFTER
    ? 'Keine Verbindung zum Spiel – ist das Handy noch im Spiele-WLAN? Mit deinem Namen kommst du jederzeit wieder rein.'
    : 'Verbindung weg – verbinde neu …');
  retryTimer = setTimeout(() => { retryTimer = null; connect(); }, Math.min(1000 * retry, 5000));
}

function reconnectNow() {
  if (!wantConnection) return;
  clearTimeout(retryTimer);
  retryTimer = null;
  clearTimeout(wakeTimer);
  wakeTimer = null;
  connect();
}

// Bildschirm wieder an, WLAN wieder da: Verbindung sofort pruefen statt auf den naechsten Versuch zu warten
function checkAlive() {
  if (!wantConnection) return;
  if (!ws || ws.readyState === WebSocket.CLOSING || ws.readyState === WebSocket.CLOSED) { reconnectNow(); return; }
  if (ws.readyState === WebSocket.CONNECTING) {
    if (Date.now() - connectAt > CONNECT_STUCK_MS) reconnectNow();
    return;
  }
  const sent = Date.now();
  try { ws.send(JSON.stringify({ action: 'ping' })); } catch (_) { reconnectNow(); return; }
  clearTimeout(wakeTimer);
  wakeTimer = setTimeout(() => { wakeTimer = null; if (lastRx < sent) reconnectNow(); }, WAKE_CHECK_MS);
}

// Lebenszeichen: merkt eine tote Verbindung auch, wenn der Browser es selbst nicht meldet
setInterval(() => {
  if (!wantConnection || !ws) return;
  if (ws.readyState === WebSocket.CONNECTING) {
    if (Date.now() - connectAt > CONNECT_STUCK_MS) reconnectNow();
    return;
  }
  if (ws.readyState !== WebSocket.OPEN) return;
  if (Date.now() - lastRx > DEAD_MS) { reconnectNow(); return; }
  try { ws.send(JSON.stringify({ action: 'ping' })); } catch (_) { /* onclose kuemmert sich */ }
}, PING_MS);

document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') checkAlive(); });
window.addEventListener('pageshow', checkAlive);
window.addEventListener('online', checkAlive);
window.addEventListener('focus', checkAlive);

function connect() {
  if (!session) { showJoin(); return; }
  wantConnection = true;
  dropSocket();
  connectAt = Date.now();
  const sock = new WebSocket(`ws://${location.host}/ws/play?token=${encodeURIComponent(session.token)}`);
  ws = sock;
  sock.onopen = () => { if (sock !== ws) return; retry = 0; lastRx = Date.now(); };
  sock.onclose = () => {
    if (sock !== ws) return;
    ws = null;
    scheduleRetry();
  };
  sock.onmessage = (ev) => {
    if (sock !== ws) return;
    lastRx = Date.now();
    let msg;
    try { msg = JSON.parse(ev.data); } catch (_) { return; }
    if (msg.type === 'pong') return;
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
}

async function join(ev) {
  ev.preventDefault();
  const btn = $('join-btn');
  btn.disabled = true;
  $('join-error').textContent = '';
  $('join-hint').textContent = '';
  try {
    const res = await fetch('/api/join', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ code: $('join-code').value.trim().toUpperCase(), name: $('join-name').value }),
    });
    const d = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(typeof d.detail === 'string' ? d.detail : `Fehler ${res.status}`);
    save({ token: d.token, code: d.code, name: $('join-name').value.trim() });
    rememberName($('join-name').value.trim());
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
loadRules().catch(() => {});   // Anleitungen vorab holen, damit der Knopf sofort reagiert
$('join-code').addEventListener('input', (e) => { e.target.value = e.target.value.toUpperCase(); });

// Mit gespeichertem Zugang direkt weiter, wenn der Code passt (oder keiner in der Adresse steht)
const urlCode = (new URLSearchParams(location.search).get('code') || '').toUpperCase();
if (session && (!urlCode || urlCode === session.code)) connect();
else { if (session && urlCode !== session.code) save(null); showJoin(); }
