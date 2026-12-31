// Status: Adressen, Dienste, Gesundheit und Protokolle, Sicherung, Debug-Modus, Kiosk, Neustart/Herunterfahren
function renderPiAddresses(addrs, fallbackUrl) {
  const el = byId("pi-addresses");
  if (!el) return;
  const list = Array.isArray(addrs) && addrs.length ? addrs : (fallbackUrl ? [{ label: "IP", url: fallbackUrl }] : []);
  el.innerHTML = list.length
    ? list.map((a, i) => `<div class="addr-row"><span class="addr-label">${esc(a.label)}${i === 0 ? ' <span class="addr-qr">QR</span>' : ""}</span><a href="${esc(a.url)}">${esc(a.url)}</a></div>`).join("")
    : "<small>Keine Netzwerkadresse gefunden.</small>";
}

async function loadStatus() {
  const root = byId("status-grid");
  if (!root) return;
  try {
    const s = await api("/api/v1/status");
    renderPiAddresses(s.pi_addresses, s.pi_url);
    const tone = (v) => statusTone(v).replace('status-', '').replace('info', '');
    const tile = (title, value, toneCls, sub = '') => `<div class="card tile">
        <div class="tile-head"><h3>${esc(title)}</h3><span class="pill ${toneCls}"><span class="dot"></span>${esc(value)}</span></div>
        ${sub ? `<div class="tile-sub">${sub}</div>` : ''}</div>`;
    root.innerHTML = `
      ${tile('Waage', s.scale_online ? 'online' : 'offline', s.scale_online ? 'ok' : 'err', `Kontakt <b>${esc(fmtTs(s.last_contact_to_scale))}</b>${s.scale_ip ? ` · IP <b>${esc(s.scale_ip)}</b>` : ''}`)}
      ${tile('API / Datenbank', `${s.api_status} / ${s.database_status}`, s.api_status === 'ok' && s.database_status === 'ok' ? 'ok' : 'err')}
      ${tile('LEDs', s.led_status, tone(s.led_status))}
      ${tile('OLED', s.oled_status, tone(s.oled_status))}
      ${tile('Pi', s.pi_ip || '—', '', `<b>${esc(s.pi_url || '—')}</b>`)}
      ${tile('Zustand', s.last_event || '—', '', `letzter Lauf <b>${esc(s.last_run_id || '—')}</b>`)}
      <details class="card device-raw"><summary>Gerätedaten der Waage (roh)</summary><pre>${esc(JSON.stringify(s.last_device || {}, null, 2))}</pre></details>
    `;
  } catch (e) {
    flash(`Status konnte nicht geladen werden: ${e.message}`);
  }
}

// === Debug-Modus ===

async function loadDebugMode() {
  try {
    const d = await api('/api/v1/system/debug-mode');
    _applyDebugMode(d.debug_mode === 1);
  } catch (e) {}
}

function _applyDebugMode(active) {
  const label = document.getElementById('debug-mode-label');
  const btn = document.getElementById('btn-debug-toggle');
  if (label) { label.textContent = active ? 'an' : 'aus'; label.className = `pill ${active ? 'warn' : ''}`; }
  if (btn) btn.textContent = active ? 'Ausschalten' : 'Einschalten';
}

async function toggleDebugMode() {
  const btn = document.getElementById('btn-debug-toggle');
  if (btn) btn.disabled = true;
  try {
    const current = await api('/api/v1/system/debug-mode');
    const newState = current.debug_mode !== 1;
    await api('/api/v1/system/debug-mode', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({ enabled: newState })
    });
    _applyDebugMode(newState);
    flash(newState ? 'Debug-Modus aktiviert – Bildschirm bleibt an, kein Auto-Shutdown.' : 'Debug-Modus deaktiviert.', true);
  } catch (e) {
    flash('Fehler: ' + e.message);
  } finally {
    if (btn) btn.disabled = false;
  }
}

loadDebugMode();

// === Pi-Bildschirm (Kiosk) und Dienste ===

// Läuft diese Seite im Kiosk-Browser auf dem Pi selbst?
function isOnPiScreen() {
  return IS_KIOSK;
}

async function loadKioskState() {
  const stopBtn = byId('btn-kiosk-stop');
  const startBtn = byId('btn-kiosk-start');
  if (!stopBtn || !startBtn) return;
  let state = 'unknown';
  try { state = (await api('/api/v1/system/kiosk')).state || 'unknown'; } catch (_) {}
  const known = ['active', 'activating', 'inactive', 'failed', 'deactivating'].includes(state);
  const active = state === 'active' || state === 'activating';
  // Im Kiosk selbst läuft die Oberfläche ja gerade: dort nur "Zum Pi-Desktop".
  // Von Handy/Laptop aus je nach Zustand; ist der Zustand unbekannt, beide Knöpfe.
  stopBtn.style.display = (isOnPiScreen() || active || !known) ? '' : 'none';
  startBtn.style.display = (!isOnPiScreen() && (!active || !known)) ? '' : 'none';
  const hint = byId('kiosk-hint');
  if (hint && !isOnPiScreen()) {
    hint.textContent = !known
      ? 'Waage-Oberfläche auf dem Pi-Bildschirm beenden (Pi-Desktop) oder wieder starten.'
      : active
        ? 'Die Waage-Oberfläche läuft auf dem Pi-Bildschirm. "Zum Pi-Desktop" beendet sie dort.'
        : 'Auf dem Pi-Bildschirm ist gerade der Desktop zu sehen.';
  }
}

async function kioskStop() {
  const msg = isOnPiScreen()
    ? 'Waage-Oberfläche beenden und zum Pi-Desktop wechseln?\n\nZurück geht es über das Symbol „Waage-Oberfläche“ auf dem Desktop.'
    : 'Waage-Oberfläche auf dem Pi-Bildschirm beenden? Dort erscheint dann der Pi-Desktop.';
  if (!confirm(msg)) return;
  try {
    const d = await api('/api/v1/system/kiosk/stop', { method: 'POST' });
    flash(d.message || 'Waage-Oberfläche wird beendet...', d.ok);
  } catch (e) {
    // Im Kiosk bricht die Verbindung ab, weil der Browser beendet wird - das ist gewollt.
    if (!isOnPiScreen()) flash(`Fehler: ${e.message}`);
  }
  setTimeout(loadKioskState, 3000);
}

async function kioskStart() {
  try {
    const d = await api('/api/v1/system/kiosk/start', { method: 'POST' });
    flash(d.message || 'Waage-Oberfläche wird gestartet...', d.ok);
  } catch (e) {
    flash(`Fehler: ${e.message}`);
  }
  setTimeout(loadKioskState, 3000);
}

async function restartAllServices() {
  if (!confirm('LEDs, OLED, Bildschirmschoner und Backend neu starten?\nDie Seite ist dabei einige Sekunden nicht erreichbar.')) return;
  const btn = byId('btn-restart-all');
  if (btn) btn.disabled = true;
  try {
    const d = await api('/api/v1/system/restart-all', { method: 'POST' });
    flash(d.message || 'Dienste werden neu gestartet...', d.ok);
    if (!d.ok) { if (btn) btn.disabled = false; return; }
  } catch (e) {
    flash(`Fehler: ${e.message}`);
    if (btn) btn.disabled = false;
    return;
  }
  // Warten, bis das Backend weg und wieder da ist, dann neu laden (höchstens 60 s)
  const started = Date.now();
  let wentDown = false;
  while (Date.now() - started < 60000) {
    await new Promise((r) => setTimeout(r, 1500));
    try {
      const r = await fetch('/api/v1/health', { cache: 'no-store' });
      if (r.ok && (wentDown || Date.now() - started > 15000)) break;
      if (!r.ok) wentDown = true;
    } catch (_) {
      wentDown = true;
    }
  }
  location.reload();
}

loadKioskState();

// === Waage neu starten ===

async function restartScale() {
  if (!confirm('Waage neu starten?\nBeim Start nullt sie neu – vorher alles von der Waage nehmen.')) return;
  const btn = byId('btn-scale-restart');
  if (btn) btn.disabled = true;
  try {
    const d = await api('/api/v1/scale/restart', { method: 'POST' });
    flash(d.message, d.ok);
    if (!d.ok) return;
    const q = new URLSearchParams({ requested_at: d.requested_at });
    if (d.boot_id !== null && d.boot_id !== undefined) q.set('boot_id', d.boot_id);
    const waitMs = (d.wait_seconds || 90) * 1000;
    const started = Date.now();
    while (Date.now() - started < waitMs) {
      await new Promise((r) => setTimeout(r, 3000));
      try {
        const s = await api(`/api/v1/scale/restart/status?${q}`);
        if (s.back) {
          flash('Waage ist neu gestartet und wieder verbunden.', true);
          return;
        }
      } catch (_) {
        // Backend kurz nicht erreichbar: weiter warten
      }
    }
    flash(`Die Waage hat sich nach ${Math.round(waitMs / 1000)} s noch nicht zurückgemeldet. Falls sie nicht hochkommt: Strom aus und wieder an.`);
  } catch (e) {
    flash(`Fehler: ${e.message}`);
  } finally {
    if (btn) btn.disabled = false;
  }
}

// === Pi Herunterfahren ===

async function shutdownPi() {
  if (!confirm('Pi wirklich herunterfahren?')) return;
  try {
    const d = await api('/api/v1/system/shutdown', { method: 'POST' });
    flash(d.message || 'Pi wird heruntergefahren...', d.ok);
  } catch (e) {
    flash('Pi wird heruntergefahren...');
  }
}

async function rebootPi() {
  if (!confirm('Pi wirklich neu starten?')) return;
  try {
    const d = await api('/api/v1/system/reboot', { method: 'POST' });
    flash(d.message || 'Pi wird neu gestartet...', d.ok);
  } catch (e) {
    flash('Pi wird neu gestartet...');
  }
}

loadStatus();

// === Gesundheit des Pi ===
function fmtDuration(s) {
  if (s === null || s === undefined) return '—';
  const d = Math.floor(s / 86400), h = Math.floor((s % 86400) / 3600), m = Math.floor((s % 3600) / 60);
  return d ? `${d} T ${h} h` : h ? `${h} h ${m} min` : `${m} min`;
}

// Startzeit eines Dienstes in Sekunden nach dem Systemstart (spaeter neu gestartet: Uhrzeit-Abstand in min)
function fmtStart(sec) {
  return sec < 600 ? `${Math.round(sec)} s` : `${Math.round(sec / 60)} min`;
}

function healthItem(label, value, tone = '') {
  return `<div class="health-item ${tone}"><span>${esc(label)}</span><b>${esc(value)}</b></div>`;
}

function renderHealth(h) {
  const t = h.throttle;
  const temp = h.temp_c;
  const mem = h.memory;
  const sd = h.sd;
  const led = h.led_power;
  const volt = !t ? ['—', ''] : t.undervoltage_now ? ['Unterspannung!', 'bad']
    : t.undervoltage_since_boot ? ['seit Start: Unterspannung', 'warnc'] : ['in Ordnung', ''];
  const items = [
    healthItem('Spannung', volt[0], volt[1]),
    healthItem('Temperatur', temp === null ? '—' : `${temp.toFixed(1)} °C`, temp >= 80 ? 'bad' : temp >= 70 ? 'warnc' : ''),
    healthItem('Drosselung', !t ? '—' : t.throttled_now ? 'jetzt' : t.throttled_since_boot ? 'seit Start' : 'nein',
      t && t.throttled_now ? 'warnc' : ''),
    healthItem('Arbeitsspeicher', mem ? `${mem.available_mb} von ${mem.total_mb} MB frei` : '—',
      mem && mem.available_mb < mem.total_mb * 0.1 ? 'warnc' : ''),
    healthItem('SD-Karte', sd ? `${sd.free_gb} GB frei (${sd.used_pct} % belegt)` : '—', sd && sd.used_pct >= 90 ? 'warnc' : ''),
    healthItem('Datenbank', `${h.db_size_mb} MB`),
    healthItem('Läuft seit', fmtDuration(h.uptime_s)),
    healthItem('Start dauerte', h.boot ? `${h.boot.total_s} s` + (h.boot.graphical_s ? ` (Desktop nach ${h.boot.graphical_s} s)` : '') : '—'),
    healthItem('Last (1/5/15 min)', h.load ? h.load.join(' / ') : '—'),
  ];
  if (led) {
    const lim = led.effective_ma ? `${led.effective_ma} mA` : 'unbegrenzt';
    items.push(healthItem('LED-Strom', led.factor < 1 ? `gesenkt auf ${lim} (${Math.round(led.factor * 100)} %)` : `Grenze ${lim}`,
      led.factor < 1 ? 'warnc' : ''));
    if (led.limit) items.push(healthItem('LED-Strom geschätzt', `${led.limit.ma} mA`));
  }
  byId('health-grid').innerHTML = items.join('');
  const w = h.warnings || [];
  byId('health-warnings').innerHTML = w.length ? `<div class="warn">⚠️ ${w.map(esc).join('<br>⚠️ ')}</div>` : '';
  const bad = items.some((x) => x.includes(' bad"'));
  const warnc = w.length || items.some((x) => x.includes(' warnc"'));
  byId('health-services').innerHTML = (h.services || []).map((s) => {
    const ok = s.active === 'active';
    const cls = ok ? 'svc-ok' : (s.active === 'unbekannt' || s.note) ? 'svc-unknown' : 'svc-bad';
    const since = s.since && s.since !== 'n/a' ? s.since.replace(/^\w+ /, '').replace(/ [A-Z]+$/, '') : '—';
    const tone = ok ? 'ok' : cls === 'svc-unknown' ? '' : 'err';
    return `<tr><td>${esc(s.label)}${s.watchdog ? ' <small class="hint" title="wird überwacht">überwacht</small>' : ''}</td>
      <td><span class="pill ${tone}"><span class="dot"></span>${esc(ok ? 'läuft' : s.note ? `aus – ${s.note}` : s.active)}${s.sub && !ok && !s.note ? ` (${esc(s.sub)})` : ''}</span></td>
      <td>${esc(ok ? since : '—')}</td><td>${s.started_after_s ? esc(fmtStart(s.started_after_s)) : '—'}</td><td class="r">${esc(s.restarts)}</td></tr>`;
  }).join('');
  byId('health-age').innerHTML = `<span class="pill ${bad ? 'err' : warnc ? 'warn' : 'ok'}"><span class="dot"></span>${bad ? 'Problem' : warnc ? 'Hinweise' : 'Alles in Ordnung'}</span>
    &nbsp; läuft seit ${esc(fmtDuration(h.uptime_s))} · Stand ${new Date().toLocaleTimeString('de-DE')}`;
}

async function loadHealth() {
  if (!byId('health-grid')) return;
  if (document.hidden) return;
  try {
    renderHealth(await api('/api/v1/system/health'));
  } catch (e) {
    byId('health-grid').innerHTML = `<small>Nicht abrufbar: ${esc(e.message)}</small>`;
  }
}

// === Protokolle ===
async function loadLogs() {
  const view = byId('log-view');
  const hint = byId('log-hint');
  const src = byId('log-source');
  const q = new URLSearchParams({ service: src.value || 'leds', lines: byId('log-lines').value,
                                  errors_only: byId('log-errors').checked ? 'true' : 'false' });
  try {
    const d = await api(`/api/v1/system/logs?${q}`);
    view.hidden = false;
    view.textContent = d.lines.length ? d.lines.join('\n') : '(keine Einträge)';
    view.scrollTop = view.scrollHeight;
    hint.textContent = d.hint || '';
    hint.className = d.hint ? 'msg msg-warn' : 'msg';
  } catch (e) {
    hint.textContent = `Fehler: ${e.message}`;
    hint.className = 'msg msg-err';
  }
}

async function initLogs() {
  const src = byId('log-source');
  if (!src) return;
  try {
    const d = await api('/api/v1/system/logs?service=leds&lines=10');
    src.innerHTML = d.sources.map((s) => `<option value="${esc(s.key)}">${esc(s.label)}</option>`).join('');
    src.value = 'leds';
  } catch (_) {
    src.innerHTML = '<option value="leds">LEDs</option>';
  }
}

// === Sicherung ===
function backupMsg(text, ok) {
  const el = byId('backup-msg');
  el.textContent = text;
  el.className = `msg ${ok ? 'msg-ok' : 'msg-err'}`;
}

async function loadBackups() {
  if (!byId('backup-list')) return;
  try {
    const d = await api('/api/v1/system/backup');
    byId('btn-backup-usb').hidden = !d.usb.length;
    if (d.usb.length) byId('btn-backup-usb').textContent = `Auf USB-Stick „${d.usb[0].label}“ sichern`;
    const autoEl = byId('backup-auto');
    const failed = /^fehler/i.test(d.auto_result || '');
    const autoText = !d.auto_at ? 'Noch keine automatische Sicherung.'
      : failed ? `Automatische Sicherung fehlgeschlagen (${fmtTs(d.auto_at)}): ${d.auto_result} – neuer Versuch in etwa einer Stunde`
        + (d.auto_ok_at ? `. Letzte erfolgreiche: ${fmtTs(d.auto_ok_at)}` : '')
      : `Letzte automatische Sicherung: ${fmtTs(d.auto_at)} – ${d.auto_result}`;
    autoEl.innerHTML = `<span class="dot"></span>${esc(autoText)}`;
    autoEl.className = `pill ${d.auto_at ? (failed ? 'err' : 'ok') : ''}`;
    const row = (b, link) => `<div class="backup-row"><span>${link ? `<a href="${link}">${esc(b.name)}</a>` : esc(b.name)}</span>
      <span>${esc(fmtTs(b.at))} · ${esc(b.size_kb)} KB</span></div>`;
    let html = '<h4>Auf der SD-Karte</h4>' + (d.local.map((b) => row(b, `/api/v1/system/backup/file/${encodeURIComponent(b.name)}`)).join('')
      || '<small>keine</small>');
    for (const u of d.usb) {
      html += `<h4>USB-Stick „${esc(u.label)}“ (${u.free_gb ?? '?'} GB frei)</h4>` + (u.backups.map((b) => row(b)).join('') || '<small>keine</small>');
    }
    byId('backup-list').innerHTML = html;
  } catch (e) {
    byId('backup-list').innerHTML = `<small>Nicht abrufbar: ${esc(e.message)}</small>`;
  }
}

async function backupUsb() {
  try {
    const d = await api('/api/v1/system/backup/usb', { method: 'POST' });
    backupMsg(d.message, true);
  } catch (e) { backupMsg(`Fehler: ${e.message}`, false); }
  loadBackups();
}

async function backupLocal() {
  try {
    const d = await api('/api/v1/system/backup/local', { method: 'POST' });
    backupMsg(d.message, true);
  } catch (e) { backupMsg(`Fehler: ${e.message}`, false); }
  loadBackups();
}

async function restoreBackup() {
  const file = byId('restore-file').files[0];
  if (!file) { backupMsg('Bitte zuerst eine Sicherungsdatei auswählen.', false); return; }
  if (!confirm(`„${file.name}“ wiederherstellen?\n\nALLE Läufe, Personen und Einstellungen werden durch die Sicherung ersetzt. `
               + 'Der jetzige Stand wird vorher auf der SD-Karte gesichert.')) return;
  backupMsg('Wird wiederhergestellt …', true);
  try {
    const d = await api('/api/v1/system/backup/restore', {
      method: 'POST', headers: { 'Content-Type': 'application/octet-stream' }, body: file,
    });
    backupMsg(d.message, true);
  } catch (e) { backupMsg(`Fehler: ${e.message}`, false); }
  loadBackups();
}

loadHealth();
setInterval(loadHealth, 10000);
initLogs();
loadBackups();
