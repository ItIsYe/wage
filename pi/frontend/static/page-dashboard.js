// Dashboard: Karten und letzte Laeufe, live ueber den Status-Stream (core.js)
function renderDashboardData(s) {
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

onStatus(renderDashboardData);
