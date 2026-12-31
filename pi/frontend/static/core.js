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
function flash(msg, ok = false) {
  const el = byId("msg");
  if (!el) return;
  el.textContent = msg || "";
  el.className = ok ? "msg msg-ok" : "msg msg-err";
}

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
  if (side) side.innerHTML = `<span class="dot ${online ? 'ok live' : 'err'}"></span><span>Waage <b>${online ? 'online' : 'offline'}</b></span>`;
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
    const w = s.warnings || [];
    hb.hidden = !w.length;
    hb.innerHTML = w.length ? `⚠️ ${w.map(esc).join(' · ')} <a href="/status#health">Details</a>` : '';
  }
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
