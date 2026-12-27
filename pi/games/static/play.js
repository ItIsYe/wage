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

function show(view) {
  ['view-join', 'view-lobby', 'view-closed'].forEach((v) => { $(v).hidden = v !== view; });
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

function render(s) {
  if (!s.you || !s.room) return;
  show('view-lobby');
  $('hello').textContent = `Hallo ${s.you.name}!`;
  $('lobby-players').innerHTML = s.room.players.map((p) => `
    <li class="${p.id === s.you.id ? 'me' : ''}"><span class="dot ${p.connected ? '' : 'off'}"></span>${esc(p.name)}</li>`).join('');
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
