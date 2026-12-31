// Statistik (Seite /stats): Kennzahlen je Zeitraum, Laeufe pro Person (Balken), Laeufe pro Tag (Saeulen, 7 Tage)
const PERIOD_LABEL = { today: 'heute', week: 'in den letzten 7 Tagen', month: 'in den letzten 30 Tagen', all: 'insgesamt' };

function dayKey(d) { return d.toLocaleDateString('sv-SE'); }   // YYYY-MM-DD in Ortszeit

function renderDaily(daily) {
  const counts = Object.fromEntries((daily || []).map((d) => [d.day, d.count]));
  const days = [];
  for (let i = 6; i >= 0; i--) {
    const d = new Date();
    d.setDate(d.getDate() - i);
    days.push({ key: dayKey(d), date: d, count: counts[dayKey(d)] || 0, today: i === 0 });
  }
  const max = Math.max(...days.map((d) => d.count), 1);
  const peak = days.reduce((a, b) => (b.count > a.count ? b : a), days[0]);
  const cols = days.map((d) => {
    const label = d.date.toLocaleDateString('de-DE', { weekday: 'short' }).replace('.', '');
    const full = d.date.toLocaleDateString('de-DE', { weekday: 'long', day: 'numeric', month: 'long' });
    const show = d.count > 0 && (d === peak || d.today);       // Wert nur an Spitze und heute, Rest im Hinweis
    return `<div class="col${d.today ? ' today' : ''}" title="${esc(full)}: ${d.count} Läufe" tabindex="0">
      <div class="col-plot">${show ? `<span class="col-val">${d.count}</span>` : ''}<i style="height:${d.count ? Math.max(3, Math.round(d.count / max * 100)) : 0}%"></i></div>
      <span class="col-day">${esc(label)}</span>
    </div>`;
  }).join('');
  const rows = days.map((d) => `<tr><td>${esc(d.date.toLocaleDateString('de-DE', { weekday: 'short', day: '2-digit', month: '2-digit' }))}</td><td class="r">${d.count}</td></tr>`).join('');
  return `<div class="cols" role="img" aria-label="Läufe pro Tag, letzte 7 Tage">${cols}</div>
    <details class="as-table"><summary>Als Tabelle</summary><table><thead><tr><th>Tag</th><th class="r">Läufe</th></tr></thead><tbody>${rows}</tbody></table></details>`;
}

function renderPersons(list) {
  if (!list.length) return '<div class="empty">Keine Läufe im Zeitraum.</div>';
  const max = Math.max(...list.map((p) => p.count), 1);
  return list.map((p) => `
    <div class="hbar" title="${esc(p.name)}: ${p.count} Läufe">
      <span class="hbar-name">${esc(p.name)}</span>
      <span class="hbar-track"><i style="width:${Math.max(2, Math.round(p.count / max * 100))}%"></i></span>
      <span class="hbar-val">${p.count}</span>
    </div>`).join('');
}

async function loadStats(period = 'all') {
  if (!byId('stats-kpis')) return;
  ['today', 'week', 'month', 'all'].forEach((p) => byId('btn-' + p)?.classList.toggle('active', p === period));
  try {
    const given = period === 'all' ? takePageData('stats') : null;   // vom Server mitgeschickt: sofort anzeigen
    const s = given || await api(`/api/v1/stats?period=${period}`);
    byId('stats-sub').textContent = `${s.total_runs} Läufe ${PERIOD_LABEL[period] || ''}`;
    byId('stats-kpis').innerHTML = `
      <div class="stat"><span>Läufe</span><b>${esc(s.total_runs)}</b></div>
      <div class="stat"><span>Ø Zeit</span><b>${s.avg_time_ms != null ? fmtSeconds(s.avg_time_ms, 2) + '<small>s</small>' : '—'}</b></div>
      <div class="stat"><span>Ø Gewicht</span><b>${s.avg_weight_g != null ? fmtGrams(Math.round(s.avg_weight_g)) + '<small>g</small>' : '—'}</b></div>
      <div class="stat"><span>Meiste Läufe</span><b>${s.top_person ? esc(s.top_person.name) + `<small>${esc(s.top_person.count)}×</small>` : '—'}</b></div>`;
    byId('stats-persons').innerHTML = renderPersons(s.per_person || []);
    byId('stats-persons-note').textContent = (s.per_person || []).length >= 10 ? 'die 10 häufigsten' : '';
    byId('stats-daily').innerHTML = renderDaily(s.daily);
  } catch (e) {
    flash('Statistiken konnten nicht geladen werden: ' + e.message);
  }
}

loadStats('all');
