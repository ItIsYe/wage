// Gemeinsame Funktionen aller Seiten (Backend, Port 8000): API-Aufrufe, Status-Stream, Navigation, Hinweise und der
// Kiosk am Pi-Bildschirm (Schwarzbild, Ton, Wechsel zum Spielbildschirm). Die Seiten laden zusaetzlich ihr eigenes
// Skript (page-*.js) - vorher bekam jede Seite das ganze app.js (80 KB) und fuehrte es aus.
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
// Erste Daten einer Seite, vom Server gleich mitgeschickt (<script id="page-data" type="application/json">).
// Einmal lesbar; danach (Filter, Neu laden) fragt die Seite wie gewohnt die API.
let pageDataCache;
function takePageData(key) {
  if (pageDataCache === undefined) {
    const el = byId('page-data');
    try { pageDataCache = el ? JSON.parse(el.textContent) : null; } catch (_) { pageDataCache = null; }
  }
  if (!pageDataCache || !(key in pageDataCache)) return null;
  const v = pageDataCache[key];
  delete pageDataCache[key];
  return v;
}
// Aktuelle Seite in der Navigation markieren
(function markActiveNav() {
  const path = window.location.pathname;
  document.querySelectorAll('.nav a, .tabbar a').forEach((a) => {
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
// Zeit eines Laufs: Millisekunden -> "4,276" (Sekunden, deutsch); Gewicht -> "333" bzw. "412,5"
function fmtSeconds(ms, digits = 3) {
  const n = Number(ms);
  return Number.isFinite(n) ? (n / 1000).toLocaleString('de-DE', { minimumFractionDigits: digits, maximumFractionDigits: digits }) : '—';
}
function fmtGrams(g) {
  const n = Number(g);
  return Number.isFinite(n) ? n.toLocaleString('de-DE', { maximumFractionDigits: 1 }) : '—';
}
// Kurz fuer Tabellen: "31.12., 15:04" (Jahr nur, wenn nicht das aktuelle)
function fmtShort(value) {
  if (!value) return '—';
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return String(value);
  const opts = { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' };
  if (d.getFullYear() !== new Date().getFullYear()) opts.year = '2-digit';
  return d.toLocaleString('de-DE', opts);
}
// "gerade eben", "vor 5 Min.", "vor 2 Std.", sonst Datum
function fmtAgo(value) {
  if (!value) return '—';
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return String(value);
  const s = Math.round((Date.now() - d.getTime()) / 1000);
  if (s < 45) return 'gerade eben';
  if (s < 3600) return `vor ${Math.round(s / 60)} Min.`;
  if (s < 6 * 3600) return `vor ${Math.round(s / 3600)} Std.`;
  return d.toLocaleString('de-DE', { dateStyle: 'short', timeStyle: 'short' });
}
const esc = (v) => String(v ?? "").replace(/[&<>'"]/g, (c) => ({"&":"&amp;","<":"&lt;",">":"&gt;","'":"&#39;","\"":"&quot;"}[c]));
// Rueckmeldung als Einblendung unten (sichtbar, egal wo auf der Seite man ist). Erfolg verschwindet nach 5 s,
// Fehler nach 15 s oder beim Antippen. Seiten, die #msg direkt beschreiben (Dauerhinweise), bleiben an ihrem Platz.
let flashTimer = null;
function flash(msg, ok = false) {
  const el = byId("msg");
  if (!el) return;
  el.textContent = msg || "";
  el.className = `msg toast ${ok ? "msg-ok" : "msg-err"}`;
  el.setAttribute('role', ok ? 'status' : 'alert');
  clearTimeout(flashTimer);
  if (msg) flashTimer = setTimeout(() => { if (el.classList.contains('toast')) el.textContent = ''; }, ok ? 5000 : 15000);
}
document.addEventListener('click', (ev) => {
  const el = ev.target.closest && ev.target.closest('#msg.toast');
  if (el) el.textContent = '';
});

function statusTone(v) {
  const s = String(v ?? "").toLowerCase();
  if (s === "ok" || s.includes("green") || s === "true") return "status-ok";
  if (s.includes("error") || s.includes("red")) return "status-err";
  if (s.includes("degraded") || s.includes("yellow") || s === "false") return "status-warn";
  return "status-info";
}

// SSE: Status live. Eine Verbindung je Seite fuer alles: Dashboard, Navigation, Spiele-Hinweis, Gesundheits-Hinweise,
// Kiosk (Schwarzbild, Ton, Spielbildschirm). Vorher fragte jede Seite zusaetzlich alle 4 s /api/v1/mode ab.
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

// Reiter: <div class="tabs"><button data-tab="x"> ... </div> und <section data-panel="x">. Gewaehlter Reiter steht in
// der Adresse (#x), damit Neu laden und Links wie /status#health dort landen. Ein Seiten-Skript kann auf den Wechsel
// reagieren: document.addEventListener('tabchange', (e) => e.detail.tab ...)
function selectTab(name, push = true) {
  const tabs = document.querySelectorAll('.tabs [data-tab]');
  if (!tabs.length) return;
  const names = [...tabs].map((t) => t.dataset.tab);
  if (!names.includes(name)) name = names[0];
  tabs.forEach((t) => { const on = t.dataset.tab === name; t.classList.toggle('active', on); t.setAttribute('aria-selected', on); });
  document.querySelectorAll('[data-panel]').forEach((p) => { p.hidden = p.dataset.panel !== name; });
  if (push && location.hash.slice(1) !== name) history.replaceState(null, '', '#' + name);
  document.dispatchEvent(new CustomEvent('tabchange', { detail: { tab: name } }));
}
function tabFromHash() {
  const h = decodeURIComponent(location.hash.slice(1));
  if (!h) return null;
  if (document.querySelector(`.tabs [data-tab="${CSS.escape(h)}"]`)) return h;
  const el = document.getElementById(h);                       // Anker in einem Bereich, z.B. #wifi-form-card
  return el?.closest('[data-panel]')?.dataset.panel || null;
}
(function initTabs() {
  const bar = document.querySelector('.tabs');
  if (!bar) return;
  bar.addEventListener('click', (ev) => { const b = ev.target.closest('[data-tab]'); if (b) selectTab(b.dataset.tab); });
  selectTab(tabFromHash(), false);
  window.addEventListener('hashchange', () => { const t = tabFromHash(); if (t) selectTab(t, false); });
})();

// Menue auf dem Handy (Seitenleiste als Schublade)
function toggleMenu(open) {
  const on = open === undefined ? !document.body.classList.contains('menu-open') : !!open;
  document.body.classList.toggle('menu-open', on);
}
document.addEventListener('keydown', (ev) => { if (ev.key === 'Escape') toggleMenu(false); });

// Zustand der Waage in Seitenleiste und Kopfzeile (Handy)
function renderShellState(s) {
  const online = !!s.scale_online;
  const games = (s.kiosk || {}).mode === 'games';
  const side = byId('side-scale');
  if (side) side.innerHTML = `<span class="dot ${online ? 'ok' : 'err'}"></span><span>Waage <b>${online ? 'online' : 'offline'}</b></span>`;
  const top = byId('top-scale');
  if (top) {
    top.className = `topbar-state pill ${games ? 'games' : online ? 'ok' : 'err'}`;
    top.innerHTML = `<span class="dot"></span>${games ? 'Spiele-Modus' : online ? 'Waage online' : 'Waage offline'}`;
  }
  const mode = byId('side-mode');
  if (mode) mode.hidden = !games;
}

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

// Hinweis "Spiele-Modus" und Gesundheits-Hinweise (Unterspannung, Temperatur ...) auf allen Seiten
function renderBanners(s) {
  const k = s.kiosk || {};
  const banner = byId('mode-banner');
  if (banner) banner.hidden = k.mode !== 'games' || !!byId('btn-games-start');
  const hb = byId('health-banner');
  if (hb) {
    const w = s.warnings_banner || s.warnings || [];
    const text = w.join(' · ');
    hb.hidden = !w.length;
    if (hb.dataset.text !== text) {                              // nicht bei jeder Meldung neu aufbauen
      hb.dataset.text = text;
      hb.innerHTML = w.length ? `<span>⚠️ ${w.map(esc).join(' · ')} <a href="/status#health">Details</a></span>
        <button type="button" class="banner-ack" onclick="ackWarnings()">Quittieren</button>` : '';
    }
  }
}

// Hinweis quittieren: bis zum naechsten Neustart weg (auf allen Geraeten); ein neuer Hinweis erscheint wieder
async function ackWarnings() {
  const hb = byId('health-banner');
  if (hb) hb.hidden = true;
  try { await api('/api/v1/system/health/ack', { method: 'POST' }); }
  catch (e) { if (hb) hb.hidden = false; flash(`Quittieren fehlgeschlagen: ${e.message}`); }
}

// === Pi-Bildschirm (Kiosk) ===
// Der Pi-Bildschirm (Kiosk, localhost) springt im Spiele-Modus auf den Spielbildschirm des Spieldienstes;
// andere Geraete sehen nur einen Hinweis. Zurueck kommt der Kiosk ueber den Spielbildschirm.
const IS_KIOSK = ['localhost', '127.0.0.1', '::1', '[::1]'].includes(location.hostname);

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

let soundTestPlayedAt = 0;
function applyKioskSound(k) {
  if (!IS_KIOSK || !window.Sound || !k.sound) return;
  Sound.configure(k.sound);
  const test = k.sound_test || '';
  if (soundTestSeen !== null && test && test !== soundTestSeen && Date.now() - soundTestPlayedAt > 5000) Sound.play('test');
  soundTestSeen = test;
}

// Testton direkt am Pi (Konfig-Seite im Kiosk): sofort spielen, nicht erst wenn der Status-Stream ihn meldet
function playKioskTestSound() {
  if (!IS_KIOSK || !window.Sound) return;
  soundTestPlayedAt = Date.now();
  Sound.play('test');
}


function applyKiosk(s) {
  if (!IS_KIOSK) return;
  const k = s.kiosk || {};
  applyScreenBlank(!!k.screen_blank);
  applyKioskSound(k);
  if (k.mode === 'games' && k.games_service_ok) location.href = `http://${location.hostname}:${k.games_port}/host`;
}

onStatus((s) => {
  updateWaageNavLinks(s.scale_online);
  renderShellState(s);
  renderBanners(s);
  applyKiosk(s);
});
initKioskSounds();
