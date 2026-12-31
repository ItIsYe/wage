// Seite "Spiele": Spiele-Modus an/aus, Spiele-WLAN, QR-Codes zum Mitspielen. Die Einzelheiten (WLAN-Zustand,
// Raumcode) fragt nur diese Seite alle 4 s ab; den Wechsel des Kiosks zum Spielbildschirm macht core.js.

function renderGamesPage(m) {
  if (!byId('btn-games-start')) return;
  const on = m.mode === 'games';
  byId('btn-games-start').style.display = on ? 'none' : '';
  byId('btn-games-stop').style.display = on ? '' : 'none';
  const badge = byId('games-mode-badge');
  badge.textContent = on ? 'aktiv' : 'aus';
  badge.className = `badge ${on ? 'active' : 'offline'}`;
  const ssid = byId('games-ssid');
  const pw = byId('games-password');
  if (ssid && !ssid.dataset.touched) ssid.value = m.games_wifi.ssid;
  if (pw && !pw.dataset.touched) pw.value = m.games_wifi.password;
  document.querySelectorAll('input[name="games-band"]').forEach((r) => { r.checked = r.value === m.games_wifi.band; });
  const g = m.games_network || {};
  let text = '';
  if (on) {
    if (g.active) {
      text = `Spiele-WLAN „${esc(g.ssid)}“ läuft (${esc(g.band || '')}, Kanal ${esc(g.channel)}), ${g.clients || 0} Gerät(e) verbunden.`;
    } else if (g.fallback) {
      text = `${esc(g.error || 'Spiele-WLAN läuft nicht.')} Die Spieler kommen über das Haus-WLAN.`;
    } else {
      text = 'Spiele-WLAN wird gestartet …';
    }
    // Der Spieldienst startet erst mit dem Spiele-Modus (ein paar Sekunden); erst danach ist "laeuft nicht" ein Fehler
    const justStarted = m.since && Date.now() - new Date(m.since).getTime() < 45000;
    if (m.games_service_ok === false) text += justStarted ? ' Der Spieldienst startet …' : ' Achtung: Der Spieldienst läuft nicht.';
    else if (!IS_KIOSK) text += ' Das Spiel läuft auf dem Pi-Bildschirm.';
  }
  byId('games-net-status').innerHTML = text;
  renderGamesJoin(on, m);
}

// QR-Codes zum Mitspielen (Spiele-WLAN und Spielseite mit Raumcode), solange der Spiele-Modus laeuft
function renderGamesJoin(on, m) {
  const box = byId('games-join');
  if (!box) return;
  const j = m.join || {};
  box.hidden = !on || !j.code;
  if (box.hidden) return;
  const setQr = (id, text) => {
    const img = byId(id);
    const src = `/api/v1/mode/qr.svg?text=${encodeURIComponent(text)}`;
    if (img.dataset.src !== src) { img.dataset.src = src; img.src = src; }
  };
  const g = m.games_network || {};
  const showWifi = !!(g.active || !g.fallback);
  byId('games-join-wifi').hidden = !showWifi;
  if (showWifi) {
    setQr('games-join-wifi-qr', j.wifi_qr || m.games_wifi.qr_text);
    byId('games-join-ssid').textContent = j.ssid || m.games_wifi.ssid;
    byId('games-join-pw').textContent = j.password || m.games_wifi.password;
  }
  setQr('games-join-qr', j.url);
  byId('games-join-step').textContent = showWifi ? '2 · Mitspielen' : 'Mitspielen (Haus-WLAN)';
  byId('games-join-code').textContent = j.code;
  byId('games-join-url').textContent = j.url_short || '';
}

async function checkPiMode() {
  try {
    const m = await api('/api/v1/mode');
    if (m.mode === 'games' && IS_KIOSK && m.games_service_ok) {
      location.href = `http://${location.hostname}:${m.games_port}/host`;
      return;
    }
    renderGamesPage(m);
  } catch (_) {
    // Backend kurz nicht erreichbar: beim naechsten Mal wieder
  }
}

async function setPiMode(mode) {
  if (mode === 'games' && !confirm('Spiele-Modus starten?\nDer USB-Stick trennt sich dafür vom Haus-WLAN und macht das Spiele-WLAN auf.')) return;
  try {
    const m = await api('/api/v1/mode', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ mode }),
    });
    flash(m.message, true);
    await checkPiMode();
  } catch (e) {
    flash(`Fehler: ${e.message}`);
  }
}

async function saveGamesBand(band) {
  const out = byId('games-wifi-msg');
  const active = byId('btn-games-stop') && byId('btn-games-stop').style.display !== 'none';
  if (active && !confirm('Band jetzt umschalten?\nDas Spiele-WLAN startet neu, die Handys müssen sich neu verbinden.')) {
    await checkPiMode();
    return;
  }
  try {
    await api('/api/v1/mode/games-wifi', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ band }),
    });
    out.className = 'msg msg-ok';
    out.textContent = band === '5' ? 'Spiele-WLAN auf 5 GHz.' : 'Spiele-WLAN auf 2,4 GHz (Kanal weit weg von der Waage).';
    await checkPiMode();
  } catch (e) {
    out.className = 'msg msg-err';
    out.textContent = `Fehler: ${e.message}`;
  }
}

async function saveGamesWifi() {
  const out = byId('games-wifi-msg');
  try {
    await api('/api/v1/mode/games-wifi', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ssid: byId('games-ssid').value, password: byId('games-password').value }),
    });
    byId('games-ssid').dataset.touched = '';
    byId('games-password').dataset.touched = '';
    out.className = 'msg msg-ok';
    out.textContent = 'Gespeichert.';
    await checkPiMode();
  } catch (e) {
    out.className = 'msg msg-err';
    out.textContent = `Fehler: ${e.message}`;
  }
}

['games-ssid', 'games-password'].forEach((id) => {
  const el = byId(id);
  if (el) el.addEventListener('input', () => { el.dataset.touched = '1'; });
});
checkPiMode();
setInterval(checkPiMode, 4000);
