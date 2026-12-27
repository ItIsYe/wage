// Spielbildschirm (Pi): zeigt Raumcode, QR-Codes, Spieler und die Spieleauswahl.
// Endet der Spiele-Modus, geht es zurueck zur Waagen-Oberflaeche.
'use strict';

const UI_URL = `http://${location.hostname}:8000/`;
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const qr = (text) => `/qr.svg?text=${encodeURIComponent(text)}`;

let ws = null;
let lastState = null;
let downSince = 0;
let noticeTimer = null;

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

function render(s) {
  lastState = s;
  if (s.mode !== 'games' || !s.room) {
    overlay('Spiele-Modus wird beendet …');
    return;
  }
  overlay('');
  $('room-code').textContent = s.room.code;
  const j = s.join || {};
  const w = j.wifi || {};
  const wifiCard = $('wifi-card');
  // Spiele-WLAN laeuft nicht (Stick fehlt/kann es nicht): Spieler kommen ueber das Haus-WLAN
  wifiCard.style.display = w.active ? '' : (w.fallback ? 'none' : '');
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
      <button class="kick" title="Entfernen" onclick="kick('${esc(p.id)}', '${esc(p.name)}')">✕</button>
    </div>`);
  for (let i = players.length; i < s.room.max; i += 1) tiles.push('<div class="player empty">frei</div>');
  $('players').innerHTML = tiles.join('');

  $('games').innerHTML = (s.games || []).map((g) => `
    <button class="game ${g.available ? '' : 'soon'}" onclick="startGame('${esc(g.id)}')">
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

function startGame(id) {
  send({ action: 'start_game', game: id });
}

function endMode() {
  if (confirm('Spiele-Modus beenden?\nDer Pi wird wieder zur Waage, der USB-Stick verbindet sich mit dem Haus-WLAN.')) {
    overlay('Spiele-Modus wird beendet …');
    send({ action: 'end_mode' });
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
