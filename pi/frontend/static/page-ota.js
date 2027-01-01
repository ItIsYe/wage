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
    fetchLastInstall().then(last => renderSafety(esp, last));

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
            if (esp.fw_state === 'probe') {
              setOtaStatus('Update installiert — Version ' + current + ' läuft auf Probe und wird in etwa einer Minute bestätigt', 100);
              setTimeout(otaLoadInfo, 75000);
            } else {
              setOtaStatus('Update abgeschlossen — ESP wieder online, Version ' + current + ' ✓', 100);
            }
            const curEl = document.getElementById('ota-current');
            if (curEl) curEl.textContent = current;
            fetchLastInstall().then(last => renderSafety(esp, last));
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

// === Sicherheitsnetz der Waage ===
// Neue Firmware läuft zuerst auf Probe (wage-esp32/include/fw_safety.h); im zweiten Speicherbereich liegt die
// vorherige Version. Läuft die Waage nach einem Update dauerhaft mit einer anderen Version als der zuletzt
// ausgelieferten, wurde das Update zurückgenommen.
const FW_STATE_TEXT = {
  bestaetigt: 'Firmware bestätigt.',
  ungeprueft: 'Firmware ohne Probezeit gestartet (z.B. per USB aufgespielt).',
  notstart: 'Firmware im Notstart: die zuletzt gestartete Firmware war fehlerhaft.',
};

async function fetchLastInstall() {
  try {
    const r = await fetch('/api/v1/esp-firmware/last-install');
    return r.ok ? await r.json() : null;
  } catch (_) {
    return null;
  }
}

async function otaLoadInfo() {
  let esp = null;
  try {
    const sr = await fetch('/esp-proxy/ota/status');
    if (sr.ok) esp = await sr.json();
  } catch (_) {}
  renderSafety(esp, await fetchLastInstall());
  return esp;
}

function renderSafety(esp, last) {
  const box = document.getElementById('ota-safety');
  const btn = document.getElementById('btn-ota-rollback');
  if (!box) return;
  box.replaceChildren();
  if (!esp) {
    if (btn) btn.style.display = 'none';
    return;
  }
  const curEl = document.getElementById('ota-current');
  if (curEl && esp.current_version) curEl.textContent = esp.current_version;
  const add = (text, warn) => {
    const d = document.createElement('div');
    d.textContent = text;
    if (warn) d.className = 'warn';
    box.appendChild(d);
  };
  if (esp.fw_state === 'probe') {
    const min = Math.max(1, Math.ceil((esp.probe_left_s || 0) / 60));
    add('Neue Firmware läuft auf Probe. Sie wird bestätigt, sobald sie eine Minute stabil läuft und den Pi erreicht – '
      + 'sonst startet die Waage spätestens in ' + min + ' min wieder die vorherige Version.');
  } else if (FW_STATE_TEXT[esp.fw_state]) {
    add(FW_STATE_TEXT[esp.fw_state], esp.fw_state === 'notstart');
  }
  if (esp.auto_rollback === 'nein') {
    add('Automatisches Zurückwechseln ist auf dieser Waage nicht möglich (Bootloader ohne Rollback). Bei Problemen den Knopf „Vorherige Firmware starten“ nutzen.', true);
  }
  if (esp.can_switch && esp.other_version) add('Im zweiten Speicherbereich: ' + esp.other_version + '.');
  if (typeof esp.queue_depth === 'number' && esp.queue_depth > 0 && typeof esp.queue_flash === 'number') {
    add(esp.queue_flash + ' von ' + esp.queue_depth + ' wartenden Läufen sind gegen einen Neustart gesichert.', esp.queue_flash < esp.queue_depth);
  }
  if (last && last.version && last.at && esp.current_version && last.version !== esp.current_version) {
    const ageMin = (Date.now() - Date.parse(last.at)) / 60000;
    if (ageMin > 3) {
      add('Zuletzt installiert wurde ' + last.version + ' (' + fmtTs(last.at) + '), die Waage läuft aber mit '
        + esp.current_version + '. Das Update wurde zurückgenommen – automatisch nach nicht bestandener Probezeit oder per Knopf.', true);
    }
  }
  if (btn) {
    // Ältere Firmware kennt den Knopf nicht (kein can_switch): dann ausgeblendet
    btn.style.display = esp.can_switch === true ? '' : 'none';
    btn.textContent = esp.other_version ? 'Vorherige Firmware starten (' + esp.other_version + ')' : 'Vorherige Firmware starten';
    btn.dataset.other = esp.other_version || '';
  }
}

async function otaRollback() {
  const btn = document.getElementById('btn-ota-rollback');
  const other = btn?.dataset.other || '';
  if (!confirm('Vorherige Firmware' + (other ? ' (' + other + ')' : '') + ' starten? Die Waage startet dabei neu.')) return;
  if (btn) btn.disabled = true;
  const before = (document.getElementById('ota-current')?.textContent || '').trim();
  setOtaStatus('Waage prüft und wechselt die Firmware...', null);
  try {
    const r = await fetch('/esp-proxy/ota/rollback', { method: 'POST' });
    const d = await r.json().catch(() => ({}));
    if (!r.ok || !d.ok) {
      setOtaStatus('Fehler: ' + (d.message || ('Waage antwortet nicht (HTTP ' + r.status + ')')), null);
      if (btn) btn.disabled = false;
      return;
    }
    setOtaStatus((d.message || 'Neustart') + ' ...', null);
  } catch (e) {
    setOtaStatus('Fehler: ' + e.message, null);
    if (btn) btn.disabled = false;
    return;
  }
  // Warten, bis die Waage neu gestartet ist und wieder antwortet
  let tries = 0;
  let wasOffline = false;
  const poll = setInterval(async () => {
    tries++;
    try {
      const sr = await fetch('/esp-proxy/ota/status');
      if (!sr.ok) throw new Error('offline');
      const esp = await sr.json();
      if (!wasOffline && esp.current_version === before && tries < 10) return;  // noch nicht neu gestartet
      clearInterval(poll);
      setOtaStatus('Waage läuft jetzt mit Version ' + (esp.current_version || '-'), null);
      renderSafety(esp, await fetchLastInstall());
      if (btn) btn.disabled = false;
    } catch (_) {
      wasOffline = true;
      if (tries > 45) {
        clearInterval(poll);
        setOtaStatus('Waage antwortet seit 90 s nicht – bitte prüfen', null);
        if (btn) btn.disabled = false;
      }
    }
  }, 2000);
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
  const espButtons = ['btn-ota-check', 'btn-ota-apply', 'btn-ota-rollback'];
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
    const rb = document.getElementById('btn-ota-rollback');
    if (rb) { rb.disabled = false; rb.title = ''; }
    otaLoadInfo();
  }
}

onStatus(guardEspPage);
if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', otaLoadInfo);
else otaLoadInfo();
