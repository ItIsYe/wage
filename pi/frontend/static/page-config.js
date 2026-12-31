// Konfiguration: Netzwerk/WLAN, Pi-Update, Pi-Hardware (OLED, Energiesparen, Bildschirm), Ton
function networkActionMsg(msg, tone = "info") {
  const el = byId("network-action-msg");
  if (!el) return;
  el.textContent = msg || "";
  el.className = `msg msg-${tone}`;
}
function setNetworkButtonsDisabled(disabled) {
  ["btn-network-save", "btn-network-apply"].forEach((id) => { const btn = byId(id); if (btn) btn.disabled = disabled; });
}
function setApPasswordHint(visible, msg = "") {
  const hint = byId("ap-password-hint");
  if (!hint) return;
  hint.style.display = visible ? "block" : "none";
  hint.textContent = msg;
}
async function fetchSecretIntoField(inputId, endpoint, toggleBtnId, loadBtnId) {
  const input = byId(inputId);
  const toggleBtn = byId(toggleBtnId);
  const loadBtn = byId(loadBtnId);
  if (!input) return;
  try {
    const data = await api(endpoint);
    input.value = data.value || '';
    input.type = 'text';
    if (toggleBtn) toggleBtn.textContent = 'verbergen';
    if (loadBtn) loadBtn.textContent = 'neu laden';
  } catch (e) {
    flash(`Gespeichertes Passwort konnte nicht geladen werden: ${e.message}`);
  }
}

function setupPasswordToggle(inputId, btnId, loadBtnId, secretEndpoint) {
  const input = byId(inputId); const btn = byId(btnId); const loadBtn = byId(loadBtnId);
  if (!input || !btn) return;
  btn.addEventListener('click', async () => {
    if (!input.value && loadBtn && secretEndpoint) {
      await fetchSecretIntoField(inputId, secretEndpoint, btnId, loadBtnId);
      return;
    }
    const show = input.type === 'password';
    input.type = show ? 'text' : 'password';
    btn.textContent = show ? 'verbergen' : 'anzeigen';
  });
  if (loadBtn && secretEndpoint) {
    loadBtn.addEventListener('click', () => fetchSecretIntoField(inputId, secretEndpoint, btnId, loadBtnId));
  }
}

function dbmLabel(dbm) {
  if (dbm === null || dbm === undefined) return '';
  const q = dbm >= -60 ? 'gut' : dbm >= -70 ? 'mittel' : 'schwach';
  return ` (${dbm} dBm, ${q})`;
}

function renderNetworkStatus(cfg, status) {
  const root = byId('network-status-grid');
  if (!root) return;
  const n = status.network || {};
  const ap = n.ap || {};
  const st = n.stick || {};
  const pill = (tone, text) => `<span class="pill ${tone}"><span class="dot"></span>${esc(text)}</span>`;
  const row = (k, v) => `<dt>${esc(k)}</dt><dd>${v}</dd>`;
  const apPill = ap.error ? pill('err', 'Fehler') : ap.active ? pill('ok', 'aktiv') : pill('err', 'aus');
  const scale = ap.active
    ? (ap.scale_connected ? `verbunden${esc(dbmLabel(ap.scale_signal_dbm))}` : 'nicht verbunden')
    : '–';
  const g = n.games || {};
  let stickPill, stickBody;
  if (st.present && g.wanted && g.active) {
    stickPill = pill('games', 'Spiele-WLAN');
    stickBody = `<dl class="dl">${row('WLAN', `„${esc(g.ssid)}“`)}${row('Band / Kanal', `${esc(g.band || '')} · ${esc(g.channel)}`)}</dl>
      <p class="hint">Im Spiele-Modus ist das Haus-WLAN getrennt. <a href="/games">Spiele</a></p>`;
  } else if (!st.present) {
    stickPill = pill('', 'kein Stick');
    stickBody = `<p class="hint">${cfg.network_mode === 'ap_client' ? 'Kein USB-WLAN-Stick gefunden – das Waage-WLAN läuft trotzdem.' : 'Nicht genutzt (Modus „Nur Waage-WLAN“).'}</p>`;
  } else if (cfg.network_mode !== 'ap_client') {
    stickPill = pill('', 'ungenutzt');
    stickBody = `<p class="hint">Stick erkannt (${esc(st.adapter)}), im Modus „Nur Waage-WLAN“ ungenutzt.</p>`;
  } else {
    stickPill = st.connected ? pill('ok', 'verbunden') : pill('err', 'nicht verbunden');
    stickBody = `<dl class="dl">${st.connected ? row('WLAN', esc(st.ssid)) + row('IP', esc(st.ip || '-')) + row('Signal', `${esc(st.signal ?? '-')} %`) : ''}${row('Adapter', esc(st.adapter))}</dl>
      ${st.error ? `<div class="msg msg-warn">${esc(st.error)}</div>` : ''}`;
  }
  const pending = status.apply_pending ? '<div class="msg msg-info">Wird gerade angewendet…</div>' : '';
  const servicePill = status.service_active === false ? pill('err', 'läuft nicht') : pill('ok', 'läuft');
  const service = status.service_active === false
    ? '<div class="msg msg-warn">Netzwerkdienst wage-pi-network läuft nicht.</div>' : '';
  const events = (n.events || []).slice().reverse().map((e) => `<div class="long-text">${esc(e)}</div>`).join('') || '<div>-</div>';
  root.innerHTML = `
    <div class="card network-status-card">
      <div class="tile-head"><h3><svg class="i"><use href="#i-scale"/></svg>Waage-WLAN</h3>${apPill}</div>
      ${ap.error ? `<div class="msg msg-err">${esc(ap.error)}</div>` : ''}
      ${ap.pending ? `<div class="msg msg-warn">${esc(ap.pending)}</div>` : ''}
      <dl class="dl">
        ${row('Name', esc(ap.ssid || cfg.ap_ssid))}
        ${row('Kanal', `${esc(ap.channel ?? '-')}${ap.channel_mode === 'auto' ? ' (automatisch)' : ''}`)}
        ${row('Waage', scale)}
        ${row('Geräte', esc(ap.clients ?? 0))}
        ${row('DHCP', esc(ap.dhcp || cfg.dhcp_range))}
        ${row('Pi', esc(cfg.ap_ip))}
        ${row('Adapter', `${esc(ap.adapter || '-')}${ap.bind ? ` (Bindung: ${esc(ap.bind)})` : ''}`)}
      </dl>
    </div>
    <div class="card network-status-card">
      <div class="tile-head"><h3><svg class="i"><use href="#i-wifi"/></svg>USB-Stick</h3>${stickPill}</div>
      ${stickBody}
    </div>
    <div class="card network-status-card">
      <div class="tile-head"><h3><svg class="i"><use href="#i-status"/></svg>Netzwerkdienst</h3>${servicePill}</div>
      ${service}${pending}
      <dl class="dl">
        ${row('Modus', esc(cfg.network_mode_label || cfg.network_mode))}
        ${row('Angewendet', esc(fmtTs(status.last_network_apply_at) || '-'))}
        ${row('Ergebnis', `<span class="long-text">${esc(status.last_network_apply_status || '-')}</span>`)}
        ${row('Pi-IP', esc(cfg.current_pi_ip))}
        ${row('NetworkManager', esc(n.nm_version || '-'))}
      </dl>
      <details class="nm-connection-details"><summary>Ereignisse</summary>${events}</details>
    </div>`;
}

async function loadNetworkConfig() {
  if (!byId("ap-ssid")) return;
  try {
    const status = await api('/api/v1/config/network/status');
    const cfg = status;
    (document.querySelector(`input[name="network-mode"][value="${cfg.network_mode}"]`) || {}).checked = true;
    const usbHint = byId('usb-wifi-hint');
    if (usbHint) {
      const usb = (cfg.wifi_interfaces || []).find((i) => i.usb);
      usbHint.textContent = usb
        ? `USB-WLAN-Stick erkannt (${usb.name}): Das Waage-WLAN läuft auf dem eingebauten WLAN, der Stick verbindet sich mit dem WLAN unten.`
        : 'Kein USB-WLAN-Stick erkannt – das Waage-WLAN läuft auch ohne. Für Internet per WLAN den Stick einstecken.';
    }
    byId('ap-ssid').value = cfg.ap_ssid || '';
    byId('ap-ip').value = cfg.ap_ip || '';
    if (byId('ap-channel')) byId('ap-channel').value = cfg.ap_channel || 'auto';
    if (byId('ap-auto-hint')) byId('ap-auto-hint').textContent =
      `DHCP-Bereich: automatisch (${cfg.dhcp_range}). Der Kanal wird nur gewechselt, wenn das Waage-WLAN ohnehin neu startet – nie während eines Laufs oder Updates.`;
    if (byId('ap-password')) byId('ap-password').placeholder = cfg.ap_password_set ? 'Passwort gesetzt – leer lassen = behalten' : 'Passwort (8–63 Zeichen)';
    setApPasswordHint(!cfg.ap_password_set, 'AP-Passwort erforderlich, 8–63 Zeichen');
    renderNetworkStatus(cfg, status);
    renderWifiList(cfg, status);
  } catch (e) { flash(`Konfiguration konnte nicht geladen werden: ${e.message}`); }
}

// === WLAN-Liste fuer den USB-Stick ===
let wifiNetworks = [];

function wifiMsg(id, text, tone = 'info') {
  const el = byId(id);
  if (!el) return;
  el.textContent = text || '';
  el.className = `msg msg-${tone}`;
}

function renderWifiList(cfg, status) {
  const sel = byId('wifi-select');
  if (!sel) return;
  wifiNetworks = cfg.wifi_networks || [];
  const live = {};
  ((status.network || {}).stick?.networks || []).forEach((n) => { live[n.id] = n; });
  const stickMode = cfg.network_mode === 'ap_client';
  const label = (n) => {
    const l = live[n.id] || {};
    let state = '';
    if (stickMode && l.active) state = ' – verbunden';
    else if (l.visible) state = ` – in Reichweite${l.signal != null ? ` (${l.signal} %)` : ''}`;
    else if (live[n.id]) state = ' – nicht in Reichweite';
    return `${n.ssid}${n.hidden ? ' (versteckt)' : ''}${n.password_set ? '' : ' (offen)'}${state}`;
  };
  // Eine laufende Auswahl des Benutzers nicht beim Neuladen ueberschreiben
  const keep = sel.dataset.touched === '1' ? sel.value : null;
  sel.innerHTML = '<option value="">— nicht verbinden —</option>' +
    wifiNetworks.map((n) => `<option value="${esc(n.id)}">${esc(label(n))}</option>`).join('');
  sel.value = keep !== null && (keep === '' || wifiNetworks.some((n) => n.id === keep)) ? keep : (cfg.wifi_selected || '');
  sel.dataset.applied = cfg.wifi_selected || '';
  wifiSelectChanged(stickMode);
}

function wifiSelectChanged(stickMode) {
  const sel = byId('wifi-select');
  if (!sel) return;
  if (stickMode === undefined) sel.dataset.touched = '1';
  const none = !sel.value;
  const btn = byId('btn-wifi-connect');
  btn.textContent = none ? 'Trennen' : 'Verbinden';
  btn.disabled = none && !sel.dataset.applied;
  byId('btn-wifi-edit').disabled = none;
  byId('btn-wifi-delete').disabled = none;
}

// Wartet, bis der Netzwerkdienst die Anforderung erledigt hat (Verbindungsabbrueche werden ueberbrueckt)
async function waitForApply(requestId, msgId) {
  const started = Date.now();
  while (Date.now() - started < 90000) {
    await new Promise((r) => setTimeout(r, 1500));
    let st;
    try { st = await api('/api/v1/config/network/status'); } catch (e) { continue; }
    if (st.request_id === requestId && !st.apply_pending) {
      const res = String(st.last_network_apply_status || '');
      wifiMsg(msgId, res.replace(/^(applied|error):\s*/, ''), res.startsWith('applied') ? 'ok' : 'err');
      return;
    }
  }
  wifiMsg(msgId, 'Keine Rückmeldung vom Netzwerkdienst – Status später neu laden.', 'warn');
}

async function waitForAction(actionId, msgId) {
  const started = Date.now();
  while (Date.now() - started < 120000) {
    await new Promise((r) => setTimeout(r, 2000));
    let a;
    try { a = await api('/api/v1/config/network/action'); } catch (e) { continue; }
    if (!a.pending && a.result && a.result.id === actionId) {
      wifiMsg(msgId, a.result.message, a.result.ok ? 'ok' : 'err');
      return a.result;
    }
  }
  wifiMsg(msgId, 'Keine Rückmeldung vom Netzwerkdienst.', 'warn');
  return null;
}

async function wifiListChange(promise, text) {
  wifiMsg('wifi-list-msg', text, 'info');
  try {
    const d = await promise;
    const sel = byId('wifi-select');
    if (sel) sel.dataset.touched = '';
    await loadNetworkConfig();
    if (d.request_id) await waitForApply(d.request_id, 'wifi-list-msg');
    else wifiMsg('wifi-list-msg', 'Gespeichert.', 'ok');
  } catch (e) {
    wifiMsg('wifi-list-msg', `Fehler: ${e.message}`, 'err');
  } finally {
    await loadNetworkConfig();
  }
}

function connectSelectedWifi() {
  const id = byId('wifi-select').value;
  if (!id) {
    wifiListChange(api('/api/v1/config/network/wifi/disconnect', {method: 'POST'}), 'USB-Stick wird getrennt…');
    return;
  }
  const n = wifiNetworks.find((x) => x.id === id);
  wifiListChange(api(`/api/v1/config/network/wifi/${encodeURIComponent(id)}/connect`, {method: 'POST'}),
    `Verbinde mit „${n ? n.ssid : id}“…`);
}

function editSelectedWifi() {
  const id = byId('wifi-select').value;
  if (id) editWifi(id);
}

function deleteSelectedWifi() {
  const id = byId('wifi-select').value;
  const n = wifiNetworks.find((x) => x.id === id);
  if (!n || !confirm(`WLAN „${n.ssid}“ löschen?`)) return;
  wifiListChange(api(`/api/v1/config/network/wifi/${encodeURIComponent(id)}`, {method: 'DELETE'}), `„${n.ssid}“ wird gelöscht…`);
}

function editWifi(id) {
  const n = wifiNetworks.find((x) => x.id === id);
  if (!n) return;
  byId('wifi-edit-id').value = n.id;
  byId('wifi-ssid').value = n.ssid;
  byId('wifi-password').value = '';
  byId('wifi-password').placeholder = n.password_set ? 'Passwort gesetzt – leer lassen = behalten' : 'leer = offenes WLAN';
  byId('wifi-hidden').checked = !!n.hidden;
  byId('wifi-form-title').textContent = `WLAN „${n.ssid}“ bearbeiten`;
  byId('btn-wifi-save').textContent = 'Speichern';
  byId('btn-wifi-cancel').style.display = '';
  const load = byId('load-wifi-password');
  if (load) {
    load.style.display = n.password_set ? '' : 'none';
    load.onclick = () => fetchSecretIntoField('wifi-password', `/api/v1/config/network/secret/wifi/${encodeURIComponent(n.id)}`, 'toggle-wifi-password', 'load-wifi-password');
  }
  wifiMsg('wifi-form-msg', '');
  byId('wifi-form-card').scrollIntoView({behavior: 'smooth', block: 'start'});
}

function resetWifiForm() {
  byId('wifi-edit-id').value = '';
  byId('wifi-ssid').value = '';
  byId('wifi-password').value = '';
  byId('wifi-password').placeholder = 'leer = offenes WLAN';
  byId('wifi-hidden').checked = false;
  byId('wifi-form-title').textContent = 'Neues WLAN speichern';
  byId('btn-wifi-save').textContent = 'Speichern';
  byId('btn-wifi-cancel').style.display = 'none';
  const load = byId('load-wifi-password');
  if (load) load.style.display = 'none';
}

function wifiFormValues() {
  return {
    id: byId('wifi-edit-id').value || null,
    ssid: (byId('wifi-ssid').value || '').trim(),
    password: byId('wifi-password').value || '',
    hidden: byId('wifi-hidden').checked,
  };
}

async function testWifi() {
  const v = wifiFormValues();
  if (!v.ssid) { wifiMsg('wifi-form-msg', 'Bitte zuerst einen WLAN-Namen eingeben.', 'err'); return; }
  const btn = byId('btn-wifi-test');
  btn.disabled = true;
  wifiMsg('wifi-form-msg', `Teste „${v.ssid}“ auf dem USB-Stick (bis ca. 45 s)…`, 'info');
  try {
    const d = await api('/api/v1/config/network/wifi/test', {method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({ssid: v.ssid, password: v.password, hidden: v.hidden, id: v.id})});
    await waitForAction(d.action_id, 'wifi-form-msg');
  } catch (e) {
    wifiMsg('wifi-form-msg', `Fehler: ${e.message}`, 'err');
  } finally {
    btn.disabled = false;
    await loadNetworkConfig();
  }
}

async function saveWifi() {
  const v = wifiFormValues();
  if (!v.ssid) { wifiMsg('wifi-form-msg', 'Bitte einen WLAN-Namen eingeben.', 'err'); return; }
  const body = {ssid: v.ssid, hidden: v.hidden};
  if (v.password) body.password = v.password;
  const editing = !!v.id;
  const url = editing ? `/api/v1/config/network/wifi/${encodeURIComponent(v.id)}` : '/api/v1/config/network/wifi';
  try {
    const p = api(url, {method: editing ? 'PUT' : 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
    await p;
    resetWifiForm();
    wifiMsg('wifi-form-msg', editing ? 'Gespeichert.' : `„${v.ssid}“ gespeichert – oben auswählen und „Verbinden“ drücken.`, 'ok');
    wifiListChange(p, editing ? `„${v.ssid}“ wird übernommen…` : `„${v.ssid}“ wird gespeichert…`);
  } catch (e) {
    wifiMsg('wifi-form-msg', `Fehler: ${e.message}`, 'err');
  }
}

async function refreshConfigPage() {
  await loadNetworkConfig();
  await loadUpdateStatus();
}

async function saveNetworkConfig() {
  setNetworkButtonsDisabled(true);
  networkActionMsg("Speichere...", "info");
  try {
    await saveNetworkSettings();
    flash('Netzwerk-Konfiguration gespeichert (noch nicht angewendet).', true);
    networkActionMsg('Gespeichert – mit „Jetzt anwenden“ übernehmen.', 'ok');
    await refreshConfigPage();
  } catch (e) {
    flash(`Speichern fehlgeschlagen: ${e.message}`);
    networkActionMsg(`Speichern fehlgeschlagen: ${e.message}`, 'err');
  } finally {
    setNetworkButtonsDisabled(false);
  }
}

async function saveNetworkSettings() {
  const mode = document.querySelector('input[name="network-mode"]:checked')?.value || 'ap';
  const payload = {
    network_mode: mode, ap_ssid: byId('ap-ssid')?.value || '', ap_password: byId('ap-password')?.value || '',
    ap_ip: byId('ap-ip')?.value || '', ap_channel: byId('ap-channel')?.value || 'auto'
  };
  await api('/api/v1/config/network', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(payload)});
  if (byId('ap-password')) byId('ap-password').value = '';
}

async function applyNetworkConfig() {
  setNetworkButtonsDisabled(true);
  try {
    // Ungespeicherte Eingaben zuerst speichern, sonst wuerde der alte Stand angewendet
    networkActionMsg("Speichere und wende an...", "info");
    await saveNetworkSettings();
    const post = (body) => api('/api/v1/config/network/apply', {method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(body || {})});
    let d = await post({});
    if (d.need_confirm) {
      // Waage kann nicht mitziehen (aus, alte Firmware, IP geaendert): nur mit ausdruecklicher Bestaetigung
      if (!confirm(`${d.message}\n\nWaage-WLAN trotzdem ändern?`)) {
        networkActionMsg('Nicht angewendet – die Änderung bleibt gespeichert.', 'warn');
        return;
      }
      d = await post({confirm_without_scale: true});
    }
    if (!d.ok) { networkActionMsg(d.message || d.status, 'err'); return; }
    networkActionMsg(d.message || 'Wird angewendet…', 'info');
    // Der Netzwerkdienst arbeitet im Hintergrund; bricht die Verbindung kurz ab, einfach weiter fragen.
    // Zieht die Waage mit um, dauert es bis zu 3 Minuten (plus Rueckfall).
    const started = Date.now();
    const limit = d.transfer ? 330000 : 120000;
    while (Date.now() - started < limit) {
      await new Promise((r) => setTimeout(r, 2000));
      let st;
      try { st = await api('/api/v1/config/network/status'); } catch (e) { networkActionMsg('Verbindung kurz unterbrochen – warte…', 'warn'); continue; }
      if (st.request_id === d.request_id && !st.apply_pending) {
        const res = String(st.last_network_apply_status || '');
        const ok = res.startsWith('applied');
        networkActionMsg(res.replace(/^(applied|error):\s*/, ''), ok ? 'ok' : 'err');
        flash(ok ? 'Netzwerk angewendet.' : 'Netzwerk konnte nicht vollständig angewendet werden.', ok);
        return;
      }
      if (st.transfer && st.transfer.step) networkActionMsg(`${st.transfer.step}…`, 'info');
    }
    networkActionMsg('Keine Rückmeldung vom Netzwerkdienst – Status später neu laden.', 'warn');
  } catch (e) {
    networkActionMsg(`Anwenden fehlgeschlagen: ${e.message}`, 'err');
    flash(`Anwenden fehlgeschlagen: ${e.message}`);
  } finally {
    setNetworkButtonsDisabled(false);
    await loadNetworkConfig();
  }
}

loadNetworkConfig();

let updateBusy = false;
let updatePollTimer = null;

function setUpdateButtonsDisabled(disabled) {
  ['btn-update-check', 'btn-update-apply', 'btn-update-refresh'].forEach((id) => {
    const btn = byId(id);
    if (btn) btn.disabled = disabled;
  });
}

function setUpdateHint(message, tone = 'info') {
  const hint = byId('update-hint');
  if (!hint) return;
  hint.innerHTML = message || '';
  hint.className = `msg msg-${tone}`;
}

function spinnerLabel(text) { return `<span class="busy-dot" aria-hidden="true"></span>${esc(text)}`; }

function stateTone(uiState) {
  if (['no_update','success'].includes(uiState)) return 'ok';
  if (['checking','updating'].includes(uiState)) return 'info';
  if (uiState === 'update_available') return 'warn';
  return 'err';
}

function renderUpdateStatus(data) {
  const root = byId('update-status-grid');
  if (!root) return;
  const changed = data.changed_pi_files || [];
  const obsolete = data.obsolete_pi_files || [];
  const protectedRuntime = data.protected_runtime_files || [];
  const canApply = !!data.can_apply || data.ui_state === 'update_available';
  const progress = Number(data.progress_percent || 0);
  const details = `
    <details class="update-details"><summary>Technische Details</summary>
      <div><strong>local_commit:</strong> ${esc(data.local_commit || '-')}</div>
      <div><strong>remote_commit:</strong> ${esc(data.remote_commit || '-')}</div>
      <div><strong>changed_pi_files:</strong><ul>${(data.changed_pi_files||[]).map(f=>`<li>${esc(f)}</li>`).join('') || '<li>-</li>'}</ul></div>
      <div><strong>obsolete_pi_files:</strong><ul>${obsolete.map(f=>`<li>${esc(f)}</li>`).join('') || '<li>-</li>'}</ul></div>
      <div><strong>protected_runtime_files:</strong><ul>${protectedRuntime.map(f=>`<li>${esc(f)}</li>`).join('') || '<li>-</li>'}</ul></div>
    </details>`;

  const tone = stateTone(data.ui_state);
  root.innerHTML = `
    <div class="update-main-card">
      <div class="update-state"><span class="pill ${tone === 'info' ? '' : tone}"><span class="dot"></span>${esc(data.ui_message || '-')}</span></div>
      ${(data.ui_state === 'checking' || data.ui_state === 'updating') ? `<div class="update-progress-head">${spinnerLabel(esc(data.progress_step || 'Bitte warten...'))}</div>
      <div class="progress"><div class="progress-bar" style="width:${Math.max(0,Math.min(100,progress))}%"></div></div>` : ''}
      <dl class="dl">
        <dt>Netzwerkmodus</dt><dd>${esc(data.network_mode || '-')}</dd>
        <dt>Update erlaubt</dt><dd>${data.allowed ? 'ja' : 'nein'}</dd>
        <dt>Letzte Prüfung</dt><dd>${esc(data.last_update_at ? fmtTs(data.last_update_at) : '-')}</dd>
        <dt>Letztes Update</dt><dd>${esc(data.last_update_status || '-')}</dd>
      </dl>
      ${(changed.length > 0) ? `<h4>Neue/geänderte Dateien</h4><ul>${changed.map(f=>`<li>${esc(f)}</li>`).join('')}</ul>` : ''}
      ${(obsolete.length > 0) ? `<h4>Dateien, die entfernt werden</h4><ul>${obsolete.map(f=>`<li>${esc(f)}</li>`).join('')}</ul>` : ''}
      <p class="hint">Lokale Betriebsdaten bleiben geschützt. Lokale Pi-Code-Abweichungen werden durch den Repo-Stand ersetzt.</p>
      ${details}
    </div>`;

  const applyBtn = byId('btn-update-apply');
  if (applyBtn) applyBtn.style.display = canApply ? 'inline-flex' : 'none';
  if (applyBtn) applyBtn.disabled = updateBusy || !canApply;
  setUpdateHint(data.ui_message || '', stateTone(data.ui_state));
  setUpdateButtonsDisabled(updateBusy || !data.can_check);
}

function setUpdatePolling(active) {
  if (updatePollTimer) clearInterval(updatePollTimer);
  updatePollTimer = null;
  if (!active) return;
  updatePollTimer = setInterval(() => loadUpdateStatus(true).catch(() => {}), 2000);
}

async function loadUpdateStatus(silent = false) {
  if (!byId('update-status-grid')) return;
  try {
    const data = await api('/api/v1/system/update/status');
    renderUpdateStatus(data);
    if (data.ui_state === 'success' && !updateBusy) {
      await api('/api/v1/system/update/check', {method: 'POST'});
      return loadUpdateStatus(true);
    }
    setUpdatePolling(data.ui_state === 'checking' || data.ui_state === 'updating' || updateBusy);
  } catch (e) {
    const inProgress = updateBusy;
    if (inProgress) {
      setUpdatePolling(true);
      return;
    }
    if (!silent) setUpdateHint(esc(`Update-Status konnte nicht geladen werden: ${e.message}`), 'err');
  }
}


async function checkPiUpdates() {
  updateBusy = true;
  setUpdateButtonsDisabled(true);
  setUpdateHint(spinnerLabel('Suche nach Updates...'), 'info');
  setUpdatePolling(true);
  try {
    const data = await api('/api/v1/system/update/check', {method: 'POST'});
    renderUpdateStatus(data);
    setUpdatePolling(true);
  } catch (e) {
    flash(`Update-Prüfung fehlgeschlagen: ${e.message}`);
  } finally {
    updateBusy = false;
    await loadUpdateStatus(true);
  }
}

// Wartet, bis update.sh fertig ist. update.sh schreibt seinen Zustand selbst in
// die DB (job_state: updating → success / error); das Backend startet es als
// letzten Schritt neu, kurze Verbindungsfehler sind daher normal.
// Früher wurde hier nur auf /health gewartet – das antwortete sofort (das alte
// Backend lief ja noch), und die Oberfläche meldete "abgeschlossen", bevor das
// Update überhaupt lief.
async function waitForUpdateJob(timeoutMs = 15 * 60 * 1000) {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    await new Promise((r) => setTimeout(r, 2000));
    try {
      const d = await api('/api/v1/system/update/status');
      if (d.job_state === 'success' || d.job_state === 'error') return d;
      showUpdateOverlay(d.ui_message || 'Pi-Update wird durchgeführt...', d.progress_step || '', d.progress_percent || 0);
    } catch (_) {
      showUpdateOverlay('Backend startet neu...', 'Bitte warten...', 95);
    }
  }
  return null;
}

function showUpdateOverlay(msg, step, percent) {
  const ov = document.getElementById('update-overlay');
  if (!ov) return;
  ov.classList.add('active');
  const m = document.getElementById('ov-msg');
  const s = document.getElementById('ov-step');
  const b = document.getElementById('ov-bar');
  const p = document.getElementById('ov-percent');
  if (m && msg !== undefined) m.textContent = msg;
  if (s && step !== undefined) s.textContent = step;
  if (b && percent !== undefined) b.style.width = Math.max(0, Math.min(100, percent)) + '%';
  if (p && percent !== undefined) p.textContent = Math.round(percent);
}

function hideUpdateOverlay() {
  const ov = document.getElementById('update-overlay');
  if (ov) ov.classList.remove('active');
}

async function applyPiUpdate() {
  updateBusy = true;
  setUpdateButtonsDisabled(true);
  setUpdatePolling(true);
  showUpdateOverlay('Pi-Update wird durchgeführt...', 'Vorbereitung...', 5);
  setUpdateHint(spinnerLabel('Update wird vorbereitet...'), 'info');

  const finishUpdate = async () => {
    const result = await waitForUpdateJob();
    if (IS_KIOSK && window.Sound && result) Sound.play(result.job_state === 'success' ? 'success' : 'error', 'system');
    if (result && result.job_state === 'success') {
      showUpdateOverlay('Update abgeschlossen!', 'Alle Dienste wurden neu gestartet', 100);
      setTimeout(hideUpdateOverlay, 2000);
    } else if (result) {
      const partial = /^Update installiert/.test(result.ui_message || '');   // Code ist neu, ein Dienst startet nicht
      showUpdateOverlay(partial ? 'Update mit Fehlern' : 'Update fehlgeschlagen', result.ui_message || result.last_update_status || 'Details in pi/logs/update.log', 100);
      flash(`${partial ? 'Pi-Update mit Fehlern' : 'Pi-Update fehlgeschlagen'}: ${result.ui_message || result.last_update_status || 'siehe pi/logs/update.log'}`);
      setTimeout(hideUpdateOverlay, 5000);
    } else {
      showUpdateOverlay('Timeout — kein Ergebnis vom Update', 'Bitte Seite neu laden und pi/logs/update.log prüfen', 100);
      flash('Das Update hat sich nicht rechtzeitig zurückgemeldet.', false);
    }
    updateBusy = false;
    await loadUpdateStatus(true);
  };

  try {
    const data = await api('/api/v1/system/update/apply', {method: 'POST'});
    renderUpdateStatus(data);
    if (data.ui_state !== 'updating') {
      // Nichts zu tun (z.B. "Keine Pi-Updates verfügbar") – kein Update gestartet.
      hideUpdateOverlay();
      updateBusy = false;
      await loadUpdateStatus(true);
      return;
    }
    await finishUpdate();
  } catch (e) {
    const msg = String(e.message || '').toLowerCase();
    if (msg.includes('failed to fetch') || msg.includes('networkerror') || msg.includes('network')) {
      // Verbindung abgebrochen, das Update kann trotzdem laufen – Ergebnis abwarten.
      await finishUpdate();
    } else {
      hideUpdateOverlay();
      updateBusy = false;
      flash(`Pi-Update fehlgeschlagen: ${e.message}`);
      await loadUpdateStatus(true);
    }
  }
}

loadUpdateStatus();


// Bildschirmtastatur: static/keyboard.js

setupPasswordToggle('ap-password', 'toggle-ap-password', 'load-ap-password', '/api/v1/config/network/secret/ap-password');
setupPasswordToggle('wifi-password', 'toggle-wifi-password', null, null);

// === Pi Hardware Konfiguration ===

async function loadHardwareConfig() {
  // Nur auf der Konfig-Seite (Abschnitt "Pi Hardware"): OLED, Energiesparmodus, Bildschirm. Der LED-Rahmen hat
  // eine eigene Seite (/config/leds).
  if (!document.getElementById('pi-oled-rotation')) return;
  try {
    const d = await api('/api/v1/config/hardware');
    document.getElementById('pi-oled-rotation').value = d.pi_oled_rotation ?? 0;
    const psEl = document.getElementById('power-save-after-minutes');
    if (psEl) psEl.value = d.power_save_after_minutes ?? 1;
    const drvEl = document.getElementById('pi-oled-driver');
    if (drvEl) drvEl.value = d.pi_oled_driver || 'ssd1306';
    const sdEl = document.getElementById('auto-shutdown-after-minutes');
    if (sdEl) sdEl.value = d.auto_shutdown_after_minutes ?? 10;
    const smEl = document.getElementById('screen-off-mode');
    if (smEl) smEl.value = d.screen_off_mode || 'black';
    const ddcEl = document.getElementById('screen-ddc-dim');
    if (ddcEl) ddcEl.checked = d.screen_ddc_dim !== false;
    showScreenInput(d.screen_input);
  } catch (e) {
    const el = document.getElementById('hardware-msg');
    if (el) { el.textContent = 'Laden fehlgeschlagen: ' + e.message; el.className = 'msg msg-err'; }
  }
}

// Womit sich der Bildschirm im Energiesparmodus wecken laesst (vom Bildschirm-Dienst gemeldet)
function showScreenInput(info) {
  const el = document.getElementById('screen-input-info');
  if (!el) return;
  if (!info) { el.textContent = 'Bildschirm wecken: noch keine Meldung vom Bildschirm-Dienst.'; return; }
  const parts = [];
  if (info.error) parts.push(info.error);
  const devs = info.devices || [];
  parts.push(devs.length ? 'Bildschirm wecken per: ' + devs.join(', ') : 'Kein Touch-/Maus-/Tastaturgerät erkannt – Wecken nur über einen Lauf oder die Weboberfläche.');
  if (info.denied) parts.push(`${info.denied} Eingabegerät(e) ohne Zugriff (Gruppe input fehlt?)`);
  if (info.last_input_at) {
    const s = Math.max(0, Math.round((Date.now() - Date.parse(info.last_input_at)) / 1000));
    parts.push('letzte Bedienung vor ' + (s < 120 ? `${s} s` : s < 7200 ? `${Math.round(s / 60)} min` : `${Math.round(s / 3600)} h`));
  }
  if (info.ddc) parts.push('Helligkeit per DDC/CI: ' + info.ddc);
  if (info.lost_while_off) parts.push('Der Touch war weg, während der Monitor aus war – der Monitor schaltet ihn im Standby mit ab. Dafür „Schwarzbild“ wählen.');
  el.textContent = parts.join(' · ');
}

// Eingabegeraete pruefen (Konfig-Seite): was der Kernel sieht und was der Bildschirm-Dienst davon beobachtet
async function showInputDiagnostics() {
  const out = byId('input-diag');
  if (!out) return;
  out.textContent = 'Lade …';
  try {
    const d = await api('/api/v1/screen/diagnostics');
    const watched = new Set(((d.screen_input || {}).devices || []).map((x) => x.replace(/ \((touch|mouse|keyboard)\)$/, '')));
    const label = { touch: 'Touch', mouse: 'Maus', keyboard: 'Tastatur' };
    const lines = d.devices.map((dev) => {
      const kind = dev.kind ? label[dev.kind] : '–';
      const state = dev.kind ? (watched.has(dev.name) ? 'wird beobachtet' : 'NICHT beobachtet') : 'ignoriert';
      return `${dev.name || '(ohne Namen)'} · ${kind} · ${dev.events.join(', ') || 'kein event'} · ${state}`;
    });
    if (!lines.length) lines.push('Der Kernel meldet keine Eingabegeräte.');
    const info = d.screen_input || {};
    if (info.denied) lines.push(`Bildschirm-Dienst: ${info.denied} Gerät(e) ohne Zugriff`);
    if (info.error) lines.push(`Bildschirm-Dienst: ${info.error}`);
    if (!d.screen_input) lines.push('Bildschirm-Dienst: noch keine Meldung (läuft er?)');
    lines.push('', 'Boot-Konfiguration (Bildschirm):', ...(d.boot_config.length ? d.boot_config : ['(keine passenden Zeilen)']));
    lines.push('', 'Rohdaten /proc/bus/input/devices:', d.raw || '(leer)');
    out.textContent = lines.join('\n');
  } catch (e) {
    out.textContent = 'Fehler: ' + e.message;
  }
}

async function saveHardwareConfig() {
  const el = document.getElementById('hardware-msg');
  try {
    const payload = {
      pi_oled_rotation: parseInt(document.getElementById('pi-oled-rotation').value),
      power_save_after_minutes: parseInt(document.getElementById('power-save-after-minutes')?.value ?? '1'),
      pi_oled_driver: document.getElementById('pi-oled-driver')?.value || 'ssd1306',
      auto_shutdown_after_minutes: parseInt(document.getElementById('auto-shutdown-after-minutes')?.value ?? '10'),
      screen_off_mode: document.getElementById('screen-off-mode')?.value || 'black',
      screen_ddc_dim: document.getElementById('screen-ddc-dim')?.checked ?? true,
    };
    const d = await api('/api/v1/config/hardware', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(payload)
    });
    if (el) { el.textContent = d.message || 'Gespeichert.'; el.className = 'msg msg-ok'; }
    // OLED-Dienst neu starten (Drehung/Typ werden nur beim Start gelesen)
    await fetch('/api/v1/system/restart-services', { method: 'POST' }).catch(() => {});
  } catch (e) {
    if (el) { el.textContent = 'Fehler: ' + e.message; el.className = 'msg msg-err'; }
  }
}

loadHardwareConfig();

// === Ton am Pi-Bildschirm (Konfig-Seite) ===
async function loadSoundConfig() {
  if (!byId('sound-enabled')) return;
  try {
    const d = await api('/api/v1/config/sound');
    byId('sound-enabled').checked = !!d.enabled;
    byId('sound-volume').value = d.volume;
    byId('sound-volume-val').textContent = `${d.volume} %`;
    for (const a of ['games', 'scale', 'system']) byId(`sound-${a}`).checked = !!d[a];
  } catch (e) {
    const el = byId('sound-msg');
    if (el) { el.textContent = 'Laden fehlgeschlagen: ' + e.message; el.className = 'msg msg-err'; }
  }
}

async function saveSoundConfig(silent) {
  const el = byId('sound-msg');
  try {
    const d = await api('/api/v1/config/sound', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        enabled: byId('sound-enabled').checked, volume: parseInt(byId('sound-volume').value, 10),
        games: byId('sound-games').checked, scale: byId('sound-scale').checked, system: byId('sound-system').checked,
      }),
    });
    if (el && !silent) { el.textContent = d.message || 'Gespeichert.'; el.className = 'msg msg-ok'; }
    return true;
  } catch (e) {
    if (el) { el.textContent = 'Fehler: ' + e.message; el.className = 'msg msg-err'; }
    return false;
  }
}

async function testSound() {
  const el = byId('sound-msg');
  if (!(await saveSoundConfig(true))) return;          // erst speichern, damit der Testton die Lautstaerke hat
  try {
    const d = await api('/api/v1/config/sound/test', { method: 'POST' });
    if (el) { el.textContent = d.message; el.className = 'msg msg-ok'; }
    playKioskTestSound();                                // am Pi selbst sofort (core.js)
  } catch (e) {
    if (el) { el.textContent = 'Fehler: ' + e.message; el.className = 'msg msg-err'; }
  }
}

(function initSoundConfig() {
  const vol = byId('sound-volume');
  if (!vol) return;
  vol.addEventListener('input', () => { byId('sound-volume-val').textContent = `${vol.value} %`; });
  loadSoundConfig();
})();

// === WLAN Scan ===

async function scanWifi() {
  const btn = document.getElementById('btn-scan');
  const list = document.getElementById('wifi-scan-list');
  const msg = document.getElementById('wifi-scan-msg');
  if (btn) { btn.disabled = true; btn.textContent = '🔍 Scanne...'; }
  if (msg) { msg.textContent = 'Suche nach Netzwerken...'; msg.className = 'msg msg-info'; }
  try {
    const d = await api('/api/v1/config/network/scan');
    if (d.error && !d.networks?.length) {
      if (msg) { msg.textContent = 'Fehler: ' + d.error; msg.className = 'msg msg-err'; }
      return;
    }
    if (list) {
      list.innerHTML = '<option value="">— Netzwerk auswählen —</option>' +
        (d.networks || []).map(n =>
          `<option value="${esc(n.ssid)}">${esc(n.ssid)} (${n.signal}%) ${n.security ? '🔒' : ''}</option>`
        ).join('');
      list.style.display = 'block';
    }
    if (msg) { msg.textContent = `${d.networks?.length || 0} Netzwerke gefunden.`; msg.className = 'msg msg-ok'; }
  } catch (e) {
    if (msg) { msg.textContent = 'Scan fehlgeschlagen: ' + e.message; msg.className = 'msg msg-err'; }
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = '🔍 Scan'; }
  }
}
