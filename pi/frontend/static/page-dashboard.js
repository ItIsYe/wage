// Uebersicht: letzter Lauf gross, Waage und aktive Person, Kennzahlen von heute, letzte Laeufe.
// Live ueber den Status-Stream (core.js); die Tageswerte nur neu laden, wenn ein neuer Lauf kommt.
let dashLastRunId = null;
let dashStatus = null;

function toneOf(v) {
  const s = String(v ?? '').toLowerCase();
  if (s === 'ok' || s === 'running' || s === 'active') return 'ok';
  if (s.startsWith('error') || s.startsWith('failed')) return 'err';
  if (s.startsWith('degraded') || s.startsWith('warn')) return 'warn';
  return '';
}

// Status eines Laufs: ok / manual (von Hand erfasst, neutral) / error
const RUN_LABEL = { ok: 'OK', manual: 'Manuell', error: 'Fehler' };
const runFailed = (st) => !!st && st !== 'ok' && st !== 'manual';

function chip(label, value) {
  const tone = toneOf(value);
  const text = tone === 'ok' ? 'ok' : tone ? String(value).split(':')[0] : (value || '—');
  return `<span class="pill ${tone}"><span class="dot"></span>${esc(label)} ${esc(text)}</span>`;
}

function renderLastRun(s) {
  const r = s.last_run || null;
  const el = byId('dash-last');
  if (!r || !r.id) {
    el.innerHTML = `<div class="hero-head"><span class="hero-label">Letzter Lauf</span></div>
      <div class="hero-time" style="font-size:2rem;color:var(--text-3)">Noch kein Lauf</div>
      <div class="hero-meta"><span>Sobald die Waage misst, erscheint der Lauf hier.</span></div>`;
    return;
  }
  const tone = r.status === 'ok' ? 'ok' : runFailed(r.status) ? 'err' : '';
  el.innerHTML = `
    <div class="hero-head">
      <span class="hero-label">Letzter Lauf · #${esc(r.id)}</span>
      <span class="pill ${tone}"><span class="dot"></span>${esc(RUN_LABEL[r.status] || r.status || '—')}</span>
    </div>
    <div class="hero-body">
      <div class="hero-time">${fmtSeconds(r.time_ms)}<span class="unit">s</span></div>
      <div class="spark" id="dash-spark">${sparkHtml()}</div>
    </div>
    <div class="hero-meta">
      <span><svg class="i"><use href="#i-weight"/></svg><b>${fmtGrams(r.start_weight_g)} g</b></span>
      <span><svg class="i"><use href="#i-user"/></svg><b>${esc(r.person_name || 'ohne Person')}</b></span>
      <span><svg class="i"><use href="#i-clock"/></svg>${esc(fmtAgo(r.measured_at || r.received_at))}</span>
    </div>`;
  if (dashLastRunId !== null && dashLastRunId !== r.id) {
    el.classList.remove('fresh'); void el.offsetWidth; el.classList.add('fresh');
  }
}

function renderScale(s) {
  const online = !!s.scale_online;
  byId('dash-scale').innerHTML = `
    <div class="tile-head">
      <h3><svg class="i"><use href="#i-scale"/></svg>Waage</h3>
      <span class="pill ${online ? 'ok' : 'err'}"><span class="dot"></span>${online ? 'online' : 'offline'}</span>
    </div>
    <div class="tile-big">${online ? 'Bereit' : 'Nicht erreichbar'}</div>
    <div class="chips">${chip('System', s.api_status === 'ok' && s.database_status === 'ok' ? 'ok' : (s.api_status || 'unknown'))}
      ${chip('LEDs', s.led_status)} ${chip('OLED', s.oled_status)}</div>
    <div class="tile-sub"><span>Kontakt <b>${esc(fmtAgo(s.last_contact_to_scale))}</b></span>${s.scale_ip ? `<span>IP <b>${esc(s.scale_ip)}</b></span>` : ''}</div>`;
}

function renderPerson(s) {
  const p = s.active_person || null;
  byId('dash-person').innerHTML = `
    <div class="tile-head">
      <h3><svg class="i"><use href="#i-user"/></svg>Aktive Person</h3>
      <a class="card-link" href="/persons">Wechseln →</a>
    </div>
    <div class="tile-big">${esc(p?.name || 'Keine')}</div>
    <div class="tile-sub"><span>${p ? 'Neue Läufe werden dieser Person zugeordnet.' : 'Läufe werden ohne Person gespeichert.'}</span></div>`;
}

function renderRuns(s) {
  const runs = s.recent_runs || [];
  byId('dash-runs').innerHTML = runs.map((r) => `
    <a class="run-row ${runFailed(r.status) ? 'err' : ''}" href="/runs/${encodeURIComponent(r.id)}">
      <span class="run-id">#${esc(r.id)}</span>
      <span class="run-person">${esc(r.person_name || '—')}</span>
      <span class="run-weight">${fmtGrams(r.start_weight_g)} g</span>
      <span class="run-time">${fmtSeconds(r.time_ms)} s</span>
      <span class="run-when">${esc(fmtAgo(r.measured_at || r.received_at))}</span>
    </a>`).join('') || '<div class="empty">Noch keine Läufe vorhanden.</div>';
}

// Verlauf: Zeiten der letzten Laeufe als kleine Balken (neuester rechts, hervorgehoben)
let dashSpark = [];
function sparkHtml() {
  const runs = dashSpark.slice(-16);
  if (runs.length < 2) return '';
  const max = Math.max(...runs.map((r) => Number(r.time_ms) || 0)) || 1;
  const bars = runs.map((r, i) => {
    const h = Math.max(6, Math.round((Number(r.time_ms) || 0) / max * 100));
    const cls = runFailed(r.status) ? 'err' : i === runs.length - 1 ? 'cur' : '';
    return `<i class="${cls}" style="height:${h}%" title="#${esc(r.id)} · ${fmtSeconds(r.time_ms)} s"></i>`;
  }).join('');
  return `<div class="spark-bars">${bars}</div><small><span>Letzte ${runs.length} Läufe</span><span>max ${fmtSeconds(max, 2)} s</span></small>`;
}

async function loadSpark() {
  try {
    const d = await api('/api/v1/runs?limit=16');
    dashSpark = (d.runs || []).slice().reverse();
    const el = byId('dash-spark');
    if (el) el.innerHTML = sparkHtml();
  } catch (_) { /* Verlauf ist nur Beiwerk */ }
}

async function loadToday() {
  const el = byId('dash-today');
  try {
    const t = await api('/api/v1/stats?period=today');
    const top = t.top_person;
    el.innerHTML = `
      <div class="stat"><span>Läufe</span><b>${esc(t.total_runs ?? 0)}</b></div>
      <div class="stat"><span>Ø Zeit</span><b>${t.avg_time_ms != null ? fmtSeconds(t.avg_time_ms, 2) + '<small>s</small>' : '—'}</b></div>
      <div class="stat"><span>Ø Gewicht</span><b>${t.avg_weight_g != null ? fmtGrams(Math.round(t.avg_weight_g)) + '<small>g</small>' : '—'}</b></div>
      <div class="stat"><span>Meiste Läufe</span><b>${top ? esc(top.name) + `<small>${esc(top.count)}×</small>` : '—'}</b></div>`;
  } catch (e) {
    el.innerHTML = `<div class="empty">Tageswerte nicht verfügbar (${esc(e.message)}).</div>`;
  }
}

function renderSub(s) {
  const today = new Date().toLocaleDateString('de-DE', { weekday: 'long', day: 'numeric', month: 'long' });
  byId('dash-sub').textContent = `${today} · ${s.scale_online ? 'Waage misst' : 'Waage offline'}`;
}

function renderDashboardData(s) {
  if (!byId('dash-last')) return;
  dashStatus = s;
  renderSub(s);
  renderLastRun(s);
  renderScale(s);
  renderPerson(s);
  renderRuns(s);
  const id = s.last_run?.id ?? null;
  if (id !== dashLastRunId) { loadToday(); loadSpark(); }
  dashLastRunId = id;
}

onStatus(renderDashboardData);
// "vor x Min." aktuell halten, auch wenn der Stream gerade nichts Neues meldet
setInterval(() => { if (dashStatus) { renderLastRun(dashStatus); renderScale(dashStatus); renderRuns(dashStatus); } }, 30000);
