// Laeufe, Personen, manueller Lauf, Lauf-Details (Seiten /runs, /persons, /runs/new, /runs/<id>)
// Status eines Laufs lesbar (gespeichert werden die Kuerzel ok / manual / error)
const RUN_STATUS = { ok: 'OK', manual: 'Manuell', error: 'Fehler' };
const runStatus = (s) => RUN_STATUS[s] || s || '—';
const runTone = (s) => (s === 'ok' ? 'ok' : s === 'manual' ? '' : 'err');
const statusPill = (s) => `<span class="pill ${runTone(s)}"><span class="dot"></span>${esc(runStatus(s))}</span>`;

// === Laeufe ===
let runsSearchTimer = null;
// Vom Server mitgeschickte erste Daten (Seite zeigt sie sofort, ohne auf eine zweite Anfrage zu warten)
let initialRuns = takePageData('runs');
let initialPersons = takePageData('persons');
let runsRenderToken = 0;

function runRowHtml(r, personOptions) {
  const opts = personOptions.replace(`value="${r.person_id}"`, `value="${r.person_id}" selected`);
  return `
      <tr id="run-row-${r.id}" data-id="${r.id}">
        <td class="c-id"><a href="/runs/${r.id}"><b>#${r.id}</b></a><small>Nr. ${esc(r.run_number ?? '—')}</small></td>
        <td class="c-time r"><b>${fmtSeconds(r.time_ms)}</b> s</td>
        <td class="c-weight r">${fmtGrams(r.start_weight_g)} g</td>
        <td class="c-person"><select id="run-person-${r.id}" aria-label="Person"><option value="">— keine —</option>${r.person_id ? opts : personOptions}</select></td>
        <td class="c-date" title="${esc(fmtTs(r.measured_at || r.received_at))}">${esc(fmtShort(r.measured_at || r.received_at))}</td>
        <td class="c-status">${statusPill(r.status)}</td>
        <td class="c-note"><input id="run-note-${r.id}" value="${esc(r.note || "")}" maxlength="200" placeholder="Notiz" aria-label="Notiz"></td>
        <td class="c-actions run-actions">
          <button class="btn-save" onclick="saveRun(${r.id})" hidden>Speichern</button>
          <a class="icon-btn" href="/runs/${r.id}" title="Details" aria-label="Details zu Lauf ${r.id}"><svg class="i"><use href="#i-arrow"/></svg></a>
          <button class="icon-btn danger" title="Löschen" aria-label="Lauf ${r.id} löschen" onclick="deleteRun(${r.id})">✕</button>
        </td>
      </tr>`;
}

async function loadRuns() {
  const table = byId("runs-body");
  if (!table) return;
  try {
    let runs, persons;
    if (initialRuns && initialPersons) {
      runs = initialRuns; persons = initialPersons;
      initialRuns = null;
    } else {
      const params = {
        limit: byId("limit")?.value || "100",
        search: byId("search")?.value || "",
        status: byId("status-filter")?.value || "",
        sort: byId("sort")?.value || "id_desc",
      };
      const personFilterVal = byId("person-filter")?.value || "";
      if (personFilterVal) params.person_id = personFilterVal;
      [runs, persons] = await Promise.all([api(`/api/v1/runs?${new URLSearchParams(params)}`), api("/api/v1/persons")]);
    }
    const personOptions = persons.persons.map((p) => `<option value="${p.id}">${esc(p.name)}</option>`).join("");
    // Die ersten Zeilen sofort, den Rest im naechsten Schritt: die Seite ist schneller bedienbar (Pi-Bildschirm)
    const token = ++runsRenderToken;
    const first = runs.runs.slice(0, 25), rest = runs.runs.slice(25);
    table.innerHTML = first.map((r) => runRowHtml(r, personOptions)).join("") || `<tr><td colspan="8" class="empty">Keine Läufe gefunden.</td></tr>`;
    if (rest.length) {
      setTimeout(() => {
        if (token !== runsRenderToken) return;
        table.insertAdjacentHTML('beforeend', rest.map((r) => runRowHtml(r, personOptions)).join(""));
      }, 30);
    }
    const sub = byId('runs-sub');
    if (sub) sub.textContent = runs.count === runs.runs.length ? `${runs.count} Läufe` : `${runs.runs.length} von ${runs.count} Läufen`;
  } catch (e) { flash(`Läufe konnten nicht geladen werden: ${e.message || e}`); }
}

// Eine Zeile bearbeitet: "Speichern" einblenden (ein Listener fuer die ganze Tabelle statt zwei je Zeile)
function initRunRowEditing() {
  const table = byId("runs-body");
  if (!table) return;
  const markDirty = (ev) => {
    const row = ev.target.closest('tr[data-id]');
    if (!row || !ev.target.matches('select, input')) return;
    row.classList.add('dirty');
    row.querySelector('.btn-save').hidden = false;
  };
  table.addEventListener('input', markDirty);
  table.addEventListener('change', markDirty);
  table.addEventListener('keydown', (ev) => {
    const row = ev.target.closest('tr[data-id]');
    if (row && ev.key === 'Enter' && ev.target.matches('input')) saveRun(Number(row.dataset.id));
  });
}

async function saveRun(id) {
  try {
    await api(`/api/v1/runs/${id}`, {method: "PUT", headers: {"Content-Type": "application/json"}, body: JSON.stringify({person_id: byId(`run-person-${id}`).value ? Number(byId(`run-person-${id}`).value) : null, note: byId(`run-note-${id}`).value})});
    const row = byId(`run-row-${id}`);
    if (row) { row.classList.remove('dirty'); row.querySelector('.btn-save').hidden = true; row.classList.add('saved'); setTimeout(() => row.classList.remove('saved'), 1200); }
    flash(`Lauf ${id} gespeichert.`, true);
  } catch (e) { flash(`Lauf ${id} konnte nicht gespeichert werden: ${e.message}`); }
}
async function deleteRun(id) {
  if (!confirm(`Lauf ${id} wirklich löschen?`)) return;
  try { await api(`/api/v1/runs/${id}`, {method: "DELETE"}); await loadRuns(); flash(`Lauf ${id} gelöscht.`, true); } catch (e) { flash(`Lauf ${id} konnte nicht gelöscht werden: ${e.message}`); }
}

function initRunFilters() {
  if (!byId('runs-body')) return;
  for (const id of ['person-filter', 'status-filter', 'sort', 'limit']) byId(id)?.addEventListener('change', loadRuns);
  byId('search')?.addEventListener('input', () => { clearTimeout(runsSearchTimer); runsSearchTimer = setTimeout(loadRuns, 300); });
}

// === Personen ===
function initials(name) {
  const parts = String(name || '?').trim().split(/\s+/).filter(Boolean);
  return ((parts[0]?.[0] || '?') + (parts.length > 1 ? parts[parts.length - 1][0] : '')).toUpperCase();
}
function hue(name) {
  let h = 0;
  for (const c of String(name || '')) h = (h * 31 + c.charCodeAt(0)) % 360;
  return h;
}

async function loadPersons() {
  const root = byId("persons-list");
  const filter = byId("person-filter");
  if (!root && !filter) return;
  try {
    const given = initialPersons;
    initialPersons = null;
    const d = given || await api("/api/v1/persons");
    if (filter) {
      const keep = filter.value;
      filter.innerHTML = `<option value="">Alle Personen</option>` + d.persons.map((p) => `<option value="${p.id}">${esc(p.name)}</option>`).join("");
      filter.value = keep;
    }
    if (!root) return;
    const active = d.persons.find((p) => p.id === d.active_person_id);
    const sub = byId('persons-sub');
    if (sub) sub.textContent = `${d.persons.length} Personen · aktiv: ${active ? active.name : 'keine'} – neue Läufe bekommen die aktive Person.`;
    root.innerHTML = d.persons.map((p) => {
      const isActive = d.active_person_id === p.id;
      const locked = p.id === 1;
      const tags = String(p.tags || '').split(',').map((t) => t.trim()).filter(Boolean);
      return `<article class="card person ${isActive ? 'active' : ''}">
        <div class="person-head">
          <span class="avatar" style="--h:${hue(p.name)}">${esc(initials(p.name))}</span>
          <div class="person-name"><b>${esc(p.name)}</b><small>${p.run_count || 0} Läufe</small></div>
          ${isActive ? '<span class="pill ok"><span class="dot"></span>Aktiv</span>' : ''}
        </div>
        ${tags.length ? `<div class="chips">${tags.map((t) => `<span class="pill">${esc(t)}</span>`).join('')}</div>` : ''}
        ${p.note ? `<p class="person-note">${esc(p.note)}</p>` : ''}
        <div class="person-actions">
          <button onclick="activatePerson(${p.id})" ${isActive ? "disabled" : ""} class="${isActive ? 'btn-ghost' : 'btn-secondary'}">${isActive ? "Ist die aktive Person" : "Aktiv setzen"}</button>
        </div>
        ${locked ? '' : `<details class="person-edit">
          <summary>Bearbeiten</summary>
          <div class="form-group"><label>Name</label><input id="rename-${p.id}" value="${esc(p.name)}" placeholder="Name"></div>
          <div class="form-group"><label>Tags</label><input id="tags-${p.id}" value="${esc(p.tags || '')}" placeholder="kommagetrennt, z.B. Profi, Team A"></div>
          <div class="form-group"><label>Notiz</label><textarea id="note-${p.id}" rows="2" placeholder="Notiz">${esc(p.note || '')}</textarea></div>
          <div class="toolbar">
            <button onclick="renamePerson(${p.id})">Speichern</button>
            <button class="btn-ghost danger-text" onclick="deletePerson(${p.id})">Löschen</button>
          </div>
        </details>`}
      </article>`;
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

  // Personen laden, aktive Person vorauswaehlen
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
    if (data.active_person_id) sel.value = String(data.active_person_id);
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
  const seconds = parseFloat(String(byId('manual-time-s').value).replace(',', '.'));

  const payload = {
    start_weight_g: weight,
    time_ms: Number.isFinite(seconds) && seconds > 0 ? Math.round(seconds * 1000) : 0,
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
    const g = (v) => (v != null ? fmtGrams(v) + ' g' : '—');

    byId('d-time-big').innerHTML = r.time_ms != null ? `${fmtSeconds(r.time_ms)}<span class="unit">s</span>` : '—';
    byId('d-weight-big').innerHTML = r.start_weight_g != null ? `${fmtGrams(r.start_weight_g)}<span class="unit">g</span>` : '—';
    byId('d-person-big').textContent = r.person_name || 'ohne Person';
    byId('d-sub').textContent = `Gemessen ${fmtTs(r.measured_at || r.received_at)}`;

    // Messung
    byId('d-weight').textContent = g(r.start_weight_g);
    byId('d-min-weight').textContent = g(r.min_weight_g);
    byId('d-time').textContent = r.time_ms != null ? `${fmtSeconds(r.time_ms)} s (${r.time_ms} ms)` : '—';
    byId('d-start-thr').textContent = g(r.start_drop_threshold_g);
    byId('d-stop-thr').textContent = g(r.stop_rise_threshold_g);
    byId('d-status').textContent = runStatus(r.status);

    // Gerät
    byId('d-device').textContent = r.device_id || '—';
    byId('d-firmware').textContent = r.firmware_version || '—';
    byId('d-boot').textContent = r.boot_id || '—';
    byId('d-run-nr').textContent = r.run_number || '—';
    byId('d-event').textContent = r.event_id || '—';
    byId('d-received').textContent = fmtTs(r.received_at);
    byId('d-measured').textContent = fmtTs(r.measured_at || r.received_at);

    const badge = byId('run-status-badge');
    if (badge) badge.innerHTML = statusPill(r.status);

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
    loadRunDetail();
  } catch (e) {
    flash('Fehler: ' + e.message);
  }
}

loadRunDetail();
initRunFilters();
initRunRowEditing();
// Reihenfolge: zuerst die Laeufe (nutzen die mitgeschickten Personen), dann die Personen-Liste/den Filter
loadRuns();
loadPersons();
