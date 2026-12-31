async function api(url, opts = {}) {
  const res = await fetch(url, opts);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    let msg = `HTTP ${res.status}`;
    if (typeof data.detail === 'string') {
      msg = data.detail;
    } else if (Array.isArray(data.detail)) {
      msg = data.detail.map(d => d.msg || JSON.stringify(d)).join('; ');
    } else if (data.detail) {
      msg = JSON.stringify(data.detail);
    }
    throw new Error(msg);
  }
  return data;
}

const byId = (id) => document.getElementById(id);
// Aktuelle Seite in der Navigation markieren
(function markActiveNav() {
  const path = window.location.pathname;
  document.querySelectorAll('header nav a').forEach((a) => {
    const href = a.getAttribute('href');
    const hit = href === '/' ? path === '/' : (path === href || path.startsWith(href.endsWith('/') ? href : href + '/'));
    if (hit) a.classList.add('active');
  });
})();
// Zeitstempel kommen als UTC-ISO-Text; angezeigt wird die lokale Zeit des Geräts.
function fmtTs(value) {
  if (!value) return '—';
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return String(value);
  return d.toLocaleString('de-DE', { dateStyle: 'short', timeStyle: 'medium' });
}
const esc = (v) => String(v ?? "").replace(/[&<>'"]/g, (c) => ({"&":"&amp;","<":"&lt;",">":"&gt;","'":"&#39;","\"":"&quot;"}[c]));
function flash(msg, ok = false) {
  const el = byId("msg");
  if (!el) return;
  el.textContent = msg || "";
  el.className = ok ? "msg msg-ok" : "msg msg-err";
}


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

function statusTone(v) {
  const s = String(v ?? "").toLowerCase();
  if (s === "ok" || s.includes("green") || s === "true") return "status-ok";
  if (s.includes("error") || s.includes("red")) return "status-err";
  if (s.includes("degraded") || s.includes("yellow") || s === "false") return "status-warn";
  return "status-info";
}

async function loadDashboard() {
  // Status auch auf Nicht-Dashboard-Seiten für Nav-Links laden
  try {
    const s = await api("/api/v1/status");
    updateWaageNavLinks(s.scale_online);
    if (!byId("dash-main")) return;
    renderDashboardData(s);
    flash("", true);
  } catch (e) {
    flash(`Dashboard konnte nicht geladen werden: ${e.message}`);
  }
}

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
    root.innerHTML = `
      <div class="card ${statusTone(s.scale_online)}"><h3>Waagenstatus</h3><div class="kpi">${s.scale_online ? "Online" : "Offline"}</div><div>Kontakt: ${esc(fmtTs(s.last_contact_to_scale))}</div></div>
      <div class="card ${statusTone(s.api_status)}"><h3>API/DB</h3><div class="kpi">${esc(s.api_status)} / ${esc(s.database_status)}</div></div>
      <div class="card"><h3>Pi</h3><div>IP: ${esc(s.pi_ip)}</div><div>URL: ${esc(s.pi_url)}</div></div>
      <div class="card ${statusTone(s.led_status)}"><h3>LED</h3><div class="kpi">${esc(s.led_status)}</div></div>
      <div class="card ${statusTone(s.oled_status)}"><h3>OLED</h3><div class="kpi">${esc(s.oled_status)}</div></div>
      <div class="card"><h3>Zustand</h3><div>last_event: ${esc(s.last_event || "-")}</div><div>last_run_id: ${esc(s.last_run_id || "-")}</div></div>
      <div class="card"><h3>Gerätedaten</h3><pre>${esc(JSON.stringify(s.last_device || {}, null, 2))}</pre></div>
    `;
  } catch (e) {
    flash(`Status konnte nicht geladen werden: ${e.message}`);
  }
}

// Status eines Laufs lesbar (gespeichert werden die Kuerzel ok / manual / error)
const RUN_STATUS = { ok: 'OK', manual: 'Manuell', error: 'Fehler' };
const runStatus = (s) => RUN_STATUS[s] || s || '—';

async function loadRuns() {
  const table = byId("runs-body");
  if (!table) return;
  try {
    const params = {
      limit: byId("limit")?.value || "100",
      search: byId("search")?.value || "",
      status: byId("status-filter")?.value || "",
      sort: byId("sort")?.value || "id_desc",
    };
    const personFilterVal = byId("person-filter")?.value || "";
    if (personFilterVal) params.person_id = personFilterVal;
    const q = new URLSearchParams(params);
    const [runs, persons] = await Promise.all([api(`/api/v1/runs?${q.toString()}`), api("/api/v1/persons")]);
    const personOptions = persons.persons.map((p) => `<option value="${p.id}">${esc(p.name)}</option>`).join("");
    table.innerHTML = runs.runs.map((r) => `
      <tr>
        <td>${r.id}</td><td>${r.run_number}</td><td>${r.time_ms}</td><td>${r.start_weight_g}</td>
        <td><select id="run-person-${r.id}"><option value="">— keine Person —</option>${personOptions}</select></td>
        <td>${esc(fmtTs(r.measured_at || r.received_at))}</td><td>${esc(runStatus(r.status))}</td>
        <td><input id="run-note-${r.id}" value="${esc(r.note || "")}" maxlength="200"></td>
        <td class="run-actions">
          <button onclick="window.location.href='/runs/'+${r.id}" style="background:var(--bg-card2);border:1px solid var(--border);color:var(--text)">Details</button>
          <button onclick="saveRun(${r.id})">Speichern</button>
          <button class="btn-danger" title="Löschen" aria-label="Lauf ${r.id} löschen" onclick="deleteRun(${r.id})">✕</button>
        </td>
      </tr>`).join("");
    runs.runs.forEach((r) => { const sel = byId(`run-person-${r.id}`); if (sel) sel.value = r.person_id ? String(r.person_id) : ""; });
    flash(`${runs.count} Läufe geladen.`, true);
  } catch (e) { flash(`Läufe konnten nicht geladen werden: ${e.message || e}`); }
}

async function saveRun(id) {
  try {
    await api(`/api/v1/runs/${id}`, {method: "PUT", headers: {"Content-Type": "application/json"}, body: JSON.stringify({person_id: byId(`run-person-${id}`).value ? Number(byId(`run-person-${id}`).value) : null, note: byId(`run-note-${id}`).value})});
    flash(`Lauf ${id} aktualisiert.`, true);
  } catch (e) { flash(`Lauf ${id} konnte nicht gespeichert werden: ${e.message}`); }
}
async function deleteRun(id) {
  if (!confirm(`Lauf ${id} wirklich löschen?`)) return;
  try { await api(`/api/v1/runs/${id}`, {method: "DELETE"}); await loadRuns(); } catch (e) { flash(`Lauf ${id} konnte nicht gelöscht werden: ${e.message}`); }
}

async function loadPersons() {
  const root = byId("persons-list");
  const filter = byId("person-filter");
  if (!root && !filter) return;
  try {
    const d = await api("/api/v1/persons");
    if (filter) filter.innerHTML = `<option value="">alle Personen</option>` + d.persons.map((p) => `<option value="${p.id}">${esc(p.name)}</option>`).join("");
    if (!root) return;
    root.innerHTML = d.persons.map((p) => {
      const isActive = d.active_person_id === p.id;
      return `<div class="card ${isActive ? 'status-ok' : ''}">
        <div style="display:flex;justify-content:space-between;align-items:flex-start;margin-bottom:8px">
          <div class="kpi" style="font-size:1.3rem">${esc(p.name)}</div>
          ${isActive ? '<span style="background:var(--ok);color:#fff;font-size:.75rem;font-weight:700;padding:3px 8px;border-radius:999px">AKTIV</span>' : ''}
        </div>
        <div style="font-size:.8rem;color:var(--text-muted);margin-bottom:12px">${p.run_count || 0} Läufe</div>
        <div style="display:flex;flex-direction:column;gap:6px">
          <div style="display:flex;gap:6px">
            <input id="rename-${p.id}" value="${esc(p.name)}" style="flex:1" ${p.id===1?"disabled":""}  placeholder="Name">
            <button onclick="renamePerson(${p.id})" ${p.id===1?"disabled":""}>✓</button>
          </div>
          <input id="tags-${p.id}" value="${esc(p.tags||'')}" placeholder="Tags (kommagetrennt, z.B. Profi, Team A)" ${p.id===1?"disabled":""}>
          <textarea id="note-${p.id}" rows="2" style="background:var(--bg-card2);border:1px solid var(--border);border-radius:6px;padding:8px;color:var(--text);font-size:.9rem;resize:vertical" placeholder="Notiz" ${p.id===1?"disabled":""}>${esc(p.note||'')}</textarea>
          <div style="display:flex;gap:6px">
            <button onclick="activatePerson(${p.id})" ${isActive?"disabled":""} style="flex:1">${isActive ? "Aktiv" : "Aktiv setzen"}</button>
            <button class="btn-danger" onclick="deletePerson(${p.id})" ${p.id===1?"disabled":""}>✕</button>
          </div>
        </div>
      </div>`;
    }).join("");
  } catch (e) { flash(`Personen konnten nicht geladen werden: ${e.message}`); }
}

async function addPerson() {
  try {
    await api("/api/v1/persons", {method: "POST", headers: {"Content-Type":"application/json"}, body: JSON.stringify({name: byId("new-person").value, activate: byId("activate").checked})});
    byId("new-person").value = "";
    await loadPersons();
    flash("Person angelegt.", true);
  } catch (e) { flash(`Person konnte nicht angelegt werden: ${e.message}`); }
}
async function renamePerson(id) {
  try {
    const payload = {
      name: byId(`rename-${id}`).value,
      tags: (byId(`tags-${id}`)?.value || ''),
      note: (byId(`note-${id}`)?.value || ''),
    };
    await api(`/api/v1/persons/${id}`, {method:'PUT', headers:{'Content-Type':'application/json'}, body: JSON.stringify(payload)});
    await loadPersons();
    flash('Person gespeichert.', true);
  } catch (e) { flash(`Speichern fehlgeschlagen: ${e.message}`); }
}
async function deletePerson(id) {
  if (!confirm("Person wirklich löschen?")) return;
  try { await api(`/api/v1/persons/${id}`, {method:"DELETE"}); await loadPersons(); flash("Person gelöscht.", true);} catch (e) { flash(`Löschen fehlgeschlagen: ${e.message}`); }
}
async function activatePerson(id) {
  try { await api(`/api/v1/persons/${id}/activate`, {method:"POST"}); await loadPersons(); await loadDashboard(); flash("Aktive Person geändert.", true);} catch (e) { flash(`Aktivieren fehlgeschlagen: ${e.message}`); }
}

loadDashboard();
loadStatus();
loadPersons();
loadRuns();

// SSE: Status live (Dashboard und Ton am Pi-Bildschirm teilen sich eine Verbindung)
const statusListeners = [];
function onStatus(fn) {
  statusListeners.push(fn);
  if (statusListeners.length > 1) return;
  let es;
  function connect() {
    es = new EventSource("/api/v1/status/stream");
    es.onmessage = (ev) => {
      let data;
      try { data = JSON.parse(ev.data); } catch (_) { return; }
      for (const l of statusListeners) { try { l(data); } catch (_) {} }
    };
    es.onerror = () => {
      es.close();
      setTimeout(connect, 5000);
    };
  }
  connect();
}

if (byId("dash-main")) onStatus(renderDashboardData);

function updateWaageNavLinks(online) {
  const ids = ['nav-waage-config', 'nav-ota'];
  ids.forEach(id => {
    const el = document.getElementById(id);
    if (!el) return;
    if (online) {
      el.classList.remove('disabled');
      el.removeAttribute('title');
    } else {
      el.classList.add('disabled');
      el.setAttribute('title', 'Waage ist offline');
    }
  });
}

function renderDashboardData(s) {
  updateWaageNavLinks(s.scale_online);
  const root = byId("dash-main");
  if (!root) return;
  const last = s.last_run || {};
  const onlineCls = s.scale_online ? "status-ok" : "status-err";
  const apiCls = (s.api_status === "ok" && s.database_status === "ok") ? "status-ok" : "status-err";
  root.innerHTML = `
    <div class="card ${onlineCls}">
      <h3>Waage</h3>
      <div class="kpi">${s.scale_online ? "Online" : "Offline"}</div>
      <div style="font-size:.8rem;color:var(--text-muted);margin-top:4px">${esc(fmtTs(s.last_contact_to_scale))}</div>
    </div>
    <div class="card ${apiCls}">
      <h3>System</h3>
      <div class="kpi">${esc(s.api_status || "—")}</div>
      <div style="font-size:.8rem;color:var(--text-muted);margin-top:4px">${esc(s.pi_url || "—")}</div>
    </div>
    <div class="card status-info">
      <h3>Aktive Person</h3>
      <div class="kpi" style="font-size:1.3rem">${esc(s.active_person?.name || "—")}</div>
    </div>
    <div class="card status-info">
      <h3>Letzter Lauf</h3>
      <div class="kpi">${last.id ? "#" + esc(last.id) : "—"}</div>
      <div style="font-size:.8rem;color:var(--text-muted);margin-top:4px">${last.start_weight_g ? esc(last.start_weight_g) + " g · " + esc(last.time_ms) + " ms" : ""}</div>
    </div>
  `;
  byId("dash-runs").innerHTML = (s.recent_runs || []).map((r) =>
    `<div class="list-row" style="display:flex;justify-content:space-between;align-items:center">
      <span><strong>#${esc(r.id)}</strong> &nbsp; ${esc(r.person_name || "—")}</span>
      <span style="color:var(--text-muted);font-size:.85rem">${esc(r.start_weight_g)} g &nbsp;·&nbsp; ${esc(fmtTs(r.measured_at || r.received_at))}</span>
    </div>`
  ).join("") || '<div style="color:var(--text-muted);padding:12px 0">Noch keine Läufe vorhanden.</div>';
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
  const apState = ap.error ? `<span class="badge offline">Fehler</span> ${esc(ap.error)}`
    : ap.active ? '<span class="badge online">aktiv</span>' : '<span class="badge offline">aus</span>';
  const scale = ap.active
    ? (ap.scale_connected ? `verbunden${esc(dbmLabel(ap.scale_signal_dbm))}` : 'nicht verbunden')
    : '–';
  const g = n.games || {};
  let stickHtml;
  if (st.present && g.wanted && g.active) {
    stickHtml = `<div><strong>Status:</strong> <span class="badge active">Spiele-WLAN</span> „${esc(g.ssid)}“ (${esc(g.band || '')}, Kanal ${esc(g.channel)})</div>
      <div>Im Spiele-Modus ist das Haus-WLAN getrennt. <a href="/games">Spiele</a></div>`;
  } else if (!st.present) {
    stickHtml = `<div>${cfg.network_mode === 'ap_client' ? 'Kein USB-WLAN-Stick gefunden – das Waage-WLAN läuft trotzdem.' : 'Nicht genutzt (Modus „Nur Waage-WLAN“).'}</div>`;
  } else if (cfg.network_mode !== 'ap_client') {
    stickHtml = `<div>Stick erkannt (${esc(st.adapter)}), im Modus „Nur Waage-WLAN“ ungenutzt.</div>`;
  } else {
    stickHtml = `<div><strong>Status:</strong> ${st.connected ? `<span class="badge online">verbunden</span> mit ${esc(st.ssid)}` : '<span class="badge offline">nicht verbunden</span>'}</div>
      ${st.connected ? `<div><strong>IP:</strong> ${esc(st.ip || '-')} · <strong>Signal:</strong> ${esc(st.signal ?? '-')} %</div>` : ''}
      ${st.error ? `<div class="msg msg-warn">${esc(st.error)}</div>` : ''}
      <div><strong>Adapter:</strong> ${esc(st.adapter)}</div>`;
  }
  const pending = status.apply_pending ? '<div class="msg">Wird gerade angewendet…</div>' : '';
  const service = status.service_active === false
    ? '<div class="msg msg-warn">Netzwerkdienst wage-pi-network läuft nicht.</div>' : '';
  const events = (n.events || []).slice().reverse().map((e) => `<div class="long-text">${esc(e)}</div>`).join('') || '<div>-</div>';
  root.innerHTML = `
    <div class="card network-status-card">
      <h3>Waage-WLAN (AP)</h3>
      <div><strong>Status:</strong> ${apState}</div>
      ${ap.pending ? `<div class="msg msg-warn">${esc(ap.pending)}</div>` : ''}
      <div><strong>Name:</strong> ${esc(ap.ssid || cfg.ap_ssid)} · <strong>Kanal:</strong> ${esc(ap.channel ?? '-')}${ap.channel_mode === 'auto' ? ' (automatisch)' : ''}</div>
      <div><strong>Waage:</strong> ${scale} · <strong>Geräte:</strong> ${esc(ap.clients ?? 0)}</div>
      <div><strong>DHCP:</strong> ${esc(ap.dhcp || cfg.dhcp_range)} · <strong>Pi:</strong> ${esc(cfg.ap_ip)}</div>
      <div><strong>Adapter:</strong> ${esc(ap.adapter || '-')} ${ap.bind ? `(Bindung: ${esc(ap.bind)})` : ''}</div>
    </div>
    <div class="card network-status-card">
      <h3>WLAN über USB-Stick</h3>
      ${stickHtml}
    </div>
    <div class="card network-status-card">
      <h3>Netzwerkdienst</h3>
      ${service}${pending}
      <div><strong>Modus:</strong> ${esc(cfg.network_mode_label || cfg.network_mode)}</div>
      <div><strong>Letzte Anwendung:</strong> ${esc(fmtTs(status.last_network_apply_at) || '-')}</div>
      <div><strong>Ergebnis:</strong> <span class="long-text">${esc(status.last_network_apply_status || '-')}</span></div>
      <div><strong>Pi-IP:</strong> ${esc(cfg.current_pi_ip)} · <strong>NetworkManager:</strong> ${esc(n.nm_version || '-')}</div>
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
  await loadStatus();
  await loadDashboard();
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
    await loadStatus();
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

  root.innerHTML = `
    <div class="card status-${stateTone(data.ui_state)} update-main-card">
      <h3>Update-Status</h3>
      <div class="kpi">${esc(data.ui_message || '-')}</div>
      <div>Netzwerkmodus: <strong>${esc(data.network_mode || '-')}</strong></div>
      <div>Update erlaubt: <strong>${data.allowed ? 'ja' : 'nein'}</strong></div>
      <div>Letzte Prüfung: ${esc(data.last_update_at || '-')}</div>
      <div>Letztes Update: ${esc(data.last_update_status || '-')}</div>
      ${(data.ui_state === 'checking' || data.ui_state === 'updating') ? `<div class="update-progress-head">${spinnerLabel(esc(data.progress_step || 'Bitte warten...'))}</div>
      <div class="progress"><div class="progress-bar" style="width:${Math.max(0,Math.min(100,progress))}%"></div></div>` : ''}
      ${(changed.length > 0) ? `<h4>Neue/geänderte Dateien</h4><ul>${changed.map(f=>`<li>${esc(f)}</li>`).join('')}</ul>` : ''}
      ${(obsolete.length > 0) ? `<h4>Dateien, die entfernt werden</h4><ul>${obsolete.map(f=>`<li>${esc(f)}</li>`).join('')}</ul>` : ''}
      <small>Lokale Betriebsdaten bleiben geschützt.</small><br>
      <small>Lokale Pi-Code-Abweichungen werden durch den Repo-Stand ersetzt.</small>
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
    if (!silent) flash(`Update-Status konnte nicht geladen werden: ${e.message}`);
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
      showUpdateOverlay('Update fehlgeschlagen', result.ui_message || result.last_update_status || 'Details in pi/logs/update.log', 100);
      flash(`Pi-Update fehlgeschlagen: ${result.ui_message || result.last_update_status || 'siehe pi/logs/update.log'}`);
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


// === Pi Hardware Konfiguration ===

async function loadHardwareConfig() {
  // Nur auf der Konfig-Seite (Abschnitt "Pi Hardware"). Streifengrößen und LED-Helligkeit gehören zur
  // LED-Seite (/config/leds); hier stehen nur OLED-Drehung und Energiesparmodus.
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
    if (IS_KIOSK) checkPiMode();                         // am Pi selbst sofort statt beim naechsten Abfragen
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


// === Manueller Lauf ===

async function initRunNew() {
  if (!byId('manual-weight')) return;

  // Datum/Zeit auf jetzt vorausfüllen
  const now = new Date();
  const local = new Date(now.getTime() - now.getTimezoneOffset() * 60000)
    .toISOString().slice(0, 16);
  byId('manual-datetime').value = local;

  // Personen laden
  try {
    const data = await api('/api/v1/persons');
    const sel = byId('manual-person');
    sel.innerHTML = '<option value="">— keine Person —</option>';
    (data.persons || []).forEach(p => {
      const o = document.createElement('option');
      o.value = p.id;
      o.textContent = p.name;
      sel.appendChild(o);
    });
  } catch (_) {}
}

async function submitManualRun() {
  const weight = parseFloat(byId('manual-weight').value);
  if (isNaN(weight) || weight <= 0) {
    flash('Bitte ein gültiges Gewicht eingeben.');
    return;
  }

  const datetimeVal = byId('manual-datetime').value;
  let receivedAt = null;
  if (datetimeVal) {
    receivedAt = new Date(datetimeVal).toISOString();
  }

  const payload = {
    start_weight_g: weight,
    time_ms: parseInt(byId('manual-time-ms').value) || 0,
    person_id: byId('manual-person').value || null,
    received_at: receivedAt,
    note: byId('manual-note').value || '',
    status: byId('manual-status').value || 'manual',
  };

  try {
    const result = await api('/api/v1/runs/manual', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(payload),
    });
    if (result.ok) {
      window.location.href = '/runs';
    }
  } catch (e) {
    flash('Fehler beim Speichern: ' + e.message);
  }
}

initRunNew();

// OTA-Seite: "Prüfen"/"Installieren" brauchen die Waage, "Firmware laden" nur den Pi.
// Der Zustand wird alle 10 s neu geprüft (früher nur beim Laden: kam die Waage danach online,
// blieben die Buttons bis zum Neuladen gesperrt).
let espOfflineWarned = false;
async function guardEspPage() {
  const espButtons = ['btn-ota-check', 'btn-ota-apply'];
  if (!espButtons.some(id => document.getElementById(id))) return;
  try {
    const s = await api('/api/v1/status');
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
  } catch (_) {}
  setTimeout(guardEspPage, 10000);
}

guardEspPage();


// === Statistiken ===

async function loadStats(period = 'all') {
  if (!document.getElementById('stats-kpis')) return;

  // Aktiven Button markieren
  ['today','week','month','all'].forEach(p => {
    const btn = document.getElementById('btn-' + p);
    if (btn) btn.style.background = p === period ? 'var(--ok)' : 'var(--accent)';
  });

  try {
    const s = await api(`/api/v1/stats?period=${period}`);

    // KPI Cards
    document.getElementById('stats-kpis').innerHTML = `
      <div class="card status-info">
        <h3>Läufe gesamt</h3>
        <div class="kpi">${s.total_runs}</div>
      </div>
      <div class="card status-info">
        <h3>Ø Gewicht</h3>
        <div class="kpi">${s.avg_weight_g !== null ? s.avg_weight_g + ' g' : '—'}</div>
      </div>
      <div class="card status-info">
        <h3>Ø Zeit</h3>
        <div class="kpi">${s.avg_time_ms !== null ? (s.avg_time_ms / 1000).toFixed(2) + ' s' : '—'}</div>
      </div>
      <div class="card status-ok">
        <h3>Häufigste Person</h3>
        <div class="kpi" style="font-size:1.2rem">${s.top_person ? esc(s.top_person.name) : '—'}</div>
        ${s.top_person ? `<div style="font-size:.8rem;color:var(--text-muted);margin-top:4px">${s.top_person.count} Läufe</div>` : ''}
      </div>
    `;

    // Personen-Balken
    const maxCnt = Math.max(...(s.per_person.map(p => p.count)), 1);
    document.getElementById('stats-persons').innerHTML = s.per_person.length
      ? s.per_person.map(p => `
          <div style="margin-bottom:10px">
            <div style="display:flex;justify-content:space-between;font-size:.85rem;margin-bottom:3px">
              <span>${esc(p.name)}</span>
              <span style="color:var(--text-muted)">${p.count}</span>
            </div>
            <div class="progress">
              <div class="progress-bar" style="width:${Math.round(p.count/maxCnt*100)}%;background:var(--ok)"></div>
            </div>
          </div>`).join('')
      : '<div style="color:var(--text-muted)">Keine Daten</div>';

    // Tagesverlauf
    const maxDay = Math.max(...(s.daily.map(d => d.count)), 1);
    document.getElementById('stats-daily').innerHTML = s.daily.length
      ? s.daily.map(d => `
          <div style="margin-bottom:10px">
            <div style="display:flex;justify-content:space-between;font-size:.85rem;margin-bottom:3px">
              <span>${esc(d.day)}</span>
              <span style="color:var(--text-muted)">${d.count}</span>
            </div>
            <div class="progress">
              <div class="progress-bar" style="width:${Math.round(d.count/maxDay*100)}%"></div>
            </div>
          </div>`).join('')
      : '<div style="color:var(--text-muted)">Keine Daten der letzten 7 Tage</div>';

  } catch (e) {
    flash('Statistiken konnten nicht geladen werden: ' + e.message);
  }
}

loadStats('all');


// === Lauf-Detail Seite ===

async function loadRunDetail() {
  const idEl = document.getElementById('run-id');
  if (!idEl) return;
  const runId = idEl.textContent.trim();

  try {
    const d = await api(`/api/v1/runs/${runId}`);
    const r = d.run;

    // Messung
    byId('d-weight').textContent = r.start_weight_g != null ? r.start_weight_g + ' g' : '—';
    byId('d-min-weight').textContent = r.min_weight_g != null ? r.min_weight_g + ' g' : '—';
    byId('d-time').textContent = r.time_ms != null ? (r.time_ms / 1000).toFixed(3) + ' s (' + r.time_ms + ' ms)' : '—';
    byId('d-start-thr').textContent = r.start_drop_threshold_g != null ? r.start_drop_threshold_g + ' g' : '—';
    byId('d-stop-thr').textContent = r.stop_rise_threshold_g != null ? r.stop_rise_threshold_g + ' g' : '—';
    byId('d-status').textContent = runStatus(r.status);

    // Gerät
    byId('d-device').textContent = r.device_id || '—';
    byId('d-firmware').textContent = r.firmware_version || '—';
    byId('d-boot').textContent = r.boot_id || '—';
    byId('d-run-nr').textContent = r.run_number || '—';
    byId('d-event').textContent = r.event_id || '—';
    byId('d-received').textContent = fmtTs(r.received_at);
    byId('d-measured').textContent = fmtTs(r.measured_at || r.received_at);

    // Status Badge
    const badge = byId('run-status-badge');
    if (badge) {
      const ok = r.status === 'ok' || r.status === 'manual';
      badge.innerHTML = `<span style="background:${ok ? 'var(--ok)' : 'var(--err)'};color:#fff;font-size:.75rem;font-weight:700;padding:3px 10px;border-radius:999px">${esc(runStatus(r.status))}</span>`;
    }

    // Bearbeiten
    const sel = byId('edit-person');
    sel.innerHTML = '<option value="">— keine Person —</option>' +
      d.persons.map(p => `<option value="${p.id}">${esc(p.name)}</option>`).join('');
    if (r.person_id) sel.value = String(r.person_id);
    byId('edit-note').value = r.note || '';

  } catch (e) {
    flash('Lauf konnte nicht geladen werden: ' + e.message);
  }
}

async function saveRunDetail() {
  const runId = document.getElementById('run-id')?.textContent.trim();
  if (!runId) return;
  try {
    await api(`/api/v1/runs/${runId}`, {
      method: 'PUT',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({
        person_id: parseInt(byId('edit-person').value) || null,
        note: byId('edit-note').value,
      }),
    });
    flash('Gespeichert.', true);
  } catch (e) {
    flash('Fehler: ' + e.message);
  }
}

loadRunDetail();


// === LED Konfiguration: siehe led-config.js (nur auf /config/leds geladen) ===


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
  if (label) label.textContent = active ? '🟢 An' : '⚫ Aus';
  if (btn) {
    btn.textContent = active ? 'Deaktivieren' : 'Aktivieren';
    btn.style.background = active ? 'var(--err)' : 'var(--ok)';
  }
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
  return ['localhost', '127.0.0.1', '::1', '[::1]'].includes(location.hostname);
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


// === Spiele-Modus (Waage oder Spielleiter) ===
// Der Pi-Bildschirm (Kiosk, localhost) springt im Spiele-Modus auf den Spielbildschirm des Spieldienstes;
// andere Geraete sehen nur einen Hinweis. Zurueck kommt der Kiosk ueber den Spielbildschirm.
const IS_KIOSK = ['localhost', '127.0.0.1', '::1'].includes(location.hostname);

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
    if (m.games_service_ok === false) text += ' Achtung: Der Spieldienst läuft nicht.';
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

// Bedienung am Pi-Bildschirm an den Pi melden (hoechstens alle 20 s). Der Bildschirm-Dienst erkennt Beruehrungen
// eigentlich selbst; findet er das Touch-Geraet nicht, wuerde der Bildschirm sonst mitten in der Bedienung schwarz.
if (IS_KIOSK) {
  let touchReportedAt = 0;
  document.addEventListener('pointerdown', () => {
    const now = Date.now();
    if (now - touchReportedAt < 20000 || byId('screen-blank')) return;   // Schwarzbild meldet selbst (wake)
    touchReportedAt = now;
    fetch('/api/v1/screen/activity', { method: 'POST' }).catch(() => {});
  }, { capture: true, passive: true });
}

// Schwarzbild im Energiesparmodus (nur am Pi-Bildschirm): der Monitor bleibt an, damit sein Touch aktiv bleibt.
// Eine Beruehrung nimmt es sofort weg; sie loest dabei nichts auf der Seite darunter aus.
let screenWokeAt = 0;
function applyScreenBlank(on) {
  let el = byId('screen-blank');
  if (on && Date.now() - screenWokeAt < 5000) on = false;    // gerade geweckt, Abfrage noch vom alten Stand
  if (!on) { if (el) el.remove(); return; }
  if (el) return;
  el = document.createElement('div');
  el.id = 'screen-blank';
  el.style.cssText = 'position:fixed;inset:0;background:#000;z-index:2147483647;cursor:none;touch-action:none;';
  const swallow = (ev) => { ev.preventDefault(); ev.stopPropagation(); };
  for (const type of ['click', 'mousedown', 'mouseup', 'touchstart', 'touchmove', 'touchend', 'contextmenu']) {
    el.addEventListener(type, swallow, { passive: false });
  }
  el.addEventListener('pointerdown', (ev) => {
    swallow(ev);
    screenWokeAt = Date.now();
    fetch('/api/v1/screen/wake', { method: 'POST' }).catch(() => {});
    setTimeout(() => el.remove(), 3000);                       // falls kein pointerup kommt
  });
  const done = (ev) => { swallow(ev); if (screenWokeAt) setTimeout(() => el.remove(), 60); };
  el.addEventListener('pointerup', done);
  el.addEventListener('pointercancel', done);
  document.body.appendChild(el);
}

// Ton am Pi-Bildschirm (sounds.js): Waage (neuer Lauf) und System-Hinweise. Nur der Kiosk spielt, nicht Handy/Laptop.
let soundTestSeen = null;
function initKioskSounds() {
  if (!IS_KIOSK || !window.Sound) return;
  let prev = null;
  onStatus((s) => {
    if (prev) {
      const run = s.last_run || null;
      const before = prev.last_run || null;
      if (run && (!before || run.id !== before.id)) Sound.play(run.status === 'ok' ? 'run' : 'run_error', 'scale');
      if (prev.scale_online && !s.scale_online) Sound.play('offline', 'system');
      else if (!prev.scale_online && s.scale_online) Sound.play('online', 'system');
      const bad = (v) => /^(error|degraded)/.test(String(v || ''));
      if ((bad(s.led_status) && !bad(prev.led_status)) || (bad(s.oled_status) && !bad(prev.oled_status))) Sound.play('error', 'system');
    }
    prev = s;
  });
}
initKioskSounds();

function applyKioskSound(m) {
  if (!IS_KIOSK || !window.Sound || !m.sound) return;
  Sound.configure(m.sound);
  const test = m.sound_test || '';
  if (soundTestSeen !== null && test && test !== soundTestSeen) Sound.play('test');
  soundTestSeen = test;
}

async function checkPiMode() {
  try {
    const m = await api('/api/v1/mode');
    if (IS_KIOSK) applyScreenBlank(!!m.screen_blank);
    applyKioskSound(m);
    if (m.mode === 'games' && IS_KIOSK && m.games_service_ok) {
      location.href = `http://${location.hostname}:${m.games_port}/host`;
      return;
    }
    const banner = byId('mode-banner');
    if (banner) banner.hidden = m.mode !== 'games' || !!byId('btn-games-start');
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
