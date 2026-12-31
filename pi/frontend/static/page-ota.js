// OTA-Update der Waage (Seite /ota)
// === OTA Update (Waage-Config Seite) ===

async function otaSync() {
  const btn = document.getElementById('btn-ota-sync');
  if (btn) btn.disabled = true;
  setOtaStatus('Lade Firmware von GitHub...', null);
  try {
    const r = await fetch('/api/v1/esp-firmware/sync', { method: 'POST' });
    const d = await r.json();
    if (d.ok) {
      setOtaStatus('Firmware geladen: ' + (d.manifest?.version || '-'), null);
      document.getElementById('ota-available').textContent = d.manifest?.version || '-';
    } else {
      setOtaStatus('Fehler beim Laden', null);
    }
  } catch (e) {
    setOtaStatus('Fehler: ' + e.message, null);
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function otaCheck() {
  const btn = document.getElementById('btn-ota-check');
  const applyBtn = document.getElementById('btn-ota-apply');
  if (btn) btn.disabled = true;
  setOtaStatus('Prüfe...', 0);
  try {
    // Manifest vom Pi holen
    // Frisch von GitHub; ohne Internet das Manifest der zwischengespeicherten Firmware
    let mr = await fetch('/api/v1/esp-firmware/manifest?refresh=true');
    if (!mr.ok) mr = await fetch('/api/v1/esp-firmware/manifest');
    if (!mr.ok) throw new Error('Keine Firmware-Information verfügbar (kein Internet und nichts zwischengespeichert)');
    const manifest = await mr.json();
    if (!manifest.version) throw new Error('Manifest ohne Versionsangabe');
    const available = manifest.version || '-';
    document.getElementById('ota-available').textContent = available;

    // Aktuellen Status vom ESP holen
    const sr = await fetch('/esp-proxy/ota/status');
    if (!sr.ok) throw new Error('Waage nicht erreichbar (HTTP ' + sr.status + ')');
    const esp = await sr.json();
    const current = esp.current_version || '-';
    document.getElementById('ota-current').textContent = current;

    if (current !== available) {
      setOtaStatus('Update verfügbar: ' + current + ' → ' + available, null);
      if (applyBtn) applyBtn.disabled = false;
    } else {
      setOtaStatus('Firmware ist aktuell (' + current + ')', null);
      if (applyBtn) applyBtn.disabled = true;
    }
  } catch (e) {
    setOtaStatus('Fehler: ' + e.message, null);
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function otaApply() {
  if (!confirm('Firmware jetzt aktualisieren? Das Gerät startet danach automatisch neu.')) return;
  const applyBtn = document.getElementById('btn-ota-apply');
  if (applyBtn) applyBtn.disabled = true;
  setOtaStatus('Lade Firmware vom Pi auf ESP...', 10);

  // Erst sync – die Version aus dem Manifest ist die, die der ESP nach dem
  // Neustart melden muss, damit das Update als erfolgreich gilt.
  let expectedVersion = (document.getElementById('ota-available')?.textContent || '').trim();
  try {
    const syncResp = await fetch('/api/v1/esp-firmware/sync', { method: 'POST' });
    const syncData = await syncResp.json().catch(() => ({}));
    if (!syncResp.ok || !syncData.ok) {
      setOtaStatus('Fehler: Firmware konnte nicht von GitHub geladen werden' + (syncData.detail ? ' (' + syncData.detail + ')' : ''), null);
      if (applyBtn) applyBtn.disabled = false;
      return;
    }
    if (syncData.manifest?.version) expectedVersion = syncData.manifest.version;
  } catch (e) {
    setOtaStatus('Fehler: ' + e.message, null);
    if (applyBtn) applyBtn.disabled = false;
    return;
  }
  setOtaStatus('Firmware synchronisiert, prüfe Update...', 20);

  // Check auf dem ESP ausführen damit otaGetState() == UPDATE_AVAILABLE
  try {
    await fetch('/esp-proxy/ota/check', { method: 'POST' });
  } catch (_) {}
  setOtaStatus('Starte Update...', 30);

  try {
    const r = await fetch('/esp-proxy/ota/apply', { method: 'POST' });
    const text = await r.text();
    if (r.status === 409) {
      setOtaStatus('Fehler: ' + text, null);
      if (applyBtn) applyBtn.disabled = false;
      return;
    }
    setOtaStatus(text || 'Update läuft...', 50);

    // Fortschritt pollen.
    // OTA-Zustände des ESP (wage-esp32/include/ota_module.h, OtaState):
    //   0 IDLE, 1 CHECKING, 2 UP_TO_DATE, 3 UPDATE_AVAILABLE,
    //   4 DOWNLOADING, 5 FLASHING, 6 SUCCESS_PENDING_REBOOT, 7 ERROR
    // Während Download/Flash blockiert der ESP und antwortet nicht; der Proxy
    // liefert dann einen Fehlerstatus. Erfolg gilt erst, wenn der ESP wieder
    // antwortet UND die erwartete Version meldet.
    const OTA_SUCCESS_PENDING_REBOOT = 6;
    const OTA_ERROR = 7;
    const POLL_MS = 2000;
    let retries = 0;
    let maxPercent = 50;
    let espWasOffline = false;
    const poll = setInterval(async () => {
      try {
        const sr = await fetch('/esp-proxy/ota/status');
        if (!sr.ok) throw new Error('no response');
        const esp = await sr.json();
        const pct = Math.max(maxPercent, esp.progress || 50);
        maxPercent = pct;
        retries = 0;

        if (esp.state === OTA_ERROR) {
          clearInterval(poll);
          setOtaStatus('Fehler: ' + (esp.status || 'Update fehlgeschlagen'), null);
          if (applyBtn) applyBtn.disabled = false;
          return;
        }

        if (esp.state === OTA_SUCCESS_PENDING_REBOOT) {
          // Weiter pollen, bis der ESP nach dem Neustart wieder antwortet.
          setOtaStatus('Update geschrieben, ESP startet neu...', Math.max(pct, 95));
          return;
        }

        if (espWasOffline) {
          clearInterval(poll);
          const current = esp.current_version || '-';
          if (!expectedVersion || expectedVersion === '-' || current === expectedVersion) {
            setOtaStatus('Update abgeschlossen — ESP wieder online, Version ' + current + ' ✓', 100);
            const curEl = document.getElementById('ota-current');
            if (curEl) curEl.textContent = current;
          } else {
            setOtaStatus('ESP wieder erreichbar, meldet aber Version ' + current + ' statt ' + expectedVersion + ' — Update vermutlich fehlgeschlagen', null);
            if (applyBtn) applyBtn.disabled = false;
          }
          return;
        }

        setOtaStatus(esp.status || '-', pct);
      } catch (_) {
        retries++;
        espWasOffline = true;
        maxPercent = Math.max(maxPercent, 80);
        setOtaStatus('Update läuft, ESP antwortet gerade nicht... (' + Math.round(retries * POLL_MS / 1000) + 's)', maxPercent);
        if (retries > 60) {
          clearInterval(poll);
          setOtaStatus('Timeout — ESP nicht mehr erreichbar', null);
          if (applyBtn) applyBtn.disabled = false;
        }
      }
    }, POLL_MS);
  } catch (e) {
    setOtaStatus('Fehler: ' + e.message, null);
    if (applyBtn) applyBtn.disabled = false;
  }
}

function setOtaStatus(msg, percent) {
  const el = document.getElementById('ota-status');
  if (el) el.textContent = msg;
  const wrap = document.getElementById('ota-progress-wrap');
  if (percent !== null && percent !== undefined) {
    if (wrap) wrap.style.display = 'block';
    const bar = document.getElementById('ota-progress-bar');
    const pct = document.getElementById('ota-progress-pct');
    if (bar) bar.style.width = percent + '%';
    if (pct) pct.textContent = percent + '%';
  }
}

// OTA-Seite: "Prüfen"/"Installieren" brauchen die Waage, "Firmware laden" nur den Pi. Der Zustand kommt live ueber den
// Status-Stream (frueher alle 10 s eine eigene Abfrage; kam die Waage online, wurden die Buttons wieder frei).
let espOfflineWarned = false;
function guardEspPage(s) {
  const espButtons = ['btn-ota-check', 'btn-ota-apply'];
  if (!espButtons.some(id => document.getElementById(id))) return;
  const msg = document.getElementById('msg');
  if (!s.scale_online) {
    if (msg) {
      msg.textContent = '⚠️ Waage ist offline — Prüfen/Installieren gesperrt. Bitte Waage einschalten und mit wage-net verbinden.';
      msg.className = 'msg msg-err';
    }
    espButtons.forEach(id => { const btn = document.getElementById(id); if (btn) { btn.disabled = true; btn.title = 'Waage offline'; } });
    espOfflineWarned = true;
  } else if (espOfflineWarned) {
    espOfflineWarned = false;
    if (msg) { msg.textContent = ''; msg.className = 'msg'; }
    const check = document.getElementById('btn-ota-check');
    if (check) { check.disabled = false; check.title = ''; }  // "Installieren" erst nach dem Prüfen
  }
}

onStatus(guardEspPage);
