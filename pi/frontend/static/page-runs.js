// Laeufe, Personen, manueller Lauf, Lauf-Details (Seiten /runs, /persons, /runs/new, /runs/<id>)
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
  try { await api(`/api/v1/persons/${id}/activate`, {method:"POST"}); await loadPersons(); flash("Aktive Person geändert.", true);} catch (e) { flash(`Aktivieren fehlgeschlagen: ${e.message}`); }
}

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

loadPersons();
loadRuns();
