// Gemeinsame Helfer fuer Spielbildschirm (host*.js) und Handy (play*.js). Wird zuerst geladen.
'use strict';

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const fmt = (n) => Number(n || 0).toLocaleString('de-DE');
const SHAPES = ['▲', '◆', '●', '■'];
const LETTERS = 'ABCDEFGHIJKL';
const PALETTE = ['#111827', '#ef4444', '#2563eb', '#16a34a', '#facc15', '#f97316', '#9333ea', '#ffffff'];
const WIDTHS = [4, 10, 28];          // in 1/1000 der Bildbreite
const UC_ROLE = { civil: 'Bürger', undercover: 'Undercover' };
const WW_ROLE = { wolf: 'Werwolf', seer: 'Seherin', witch: 'Hexe', hunter: 'Jäger', villager: 'Dorfbewohner' };
const WW_ICON = { wolf: '🐺', seer: '🔮', witch: '🧪', hunter: '🏹', villager: '🧑‍🌾' };
const wweText = (q) => String(q || '').replace(/^…\s*/, '');

// --- Anleitung je Spiel (catalog.RULES): einmal vom Pi holen, Fenster #rules zeigen ---------------------------
let gameRules = null;
function loadRules() {
  if (gameRules) return Promise.resolve(gameRules);
  return fetch('/api/rules', { cache: 'no-cache' })
    .then((r) => (r.ok ? r.json() : Promise.reject(r.status)))
    .then((d) => { gameRules = d.games || {}; return gameRules; });
}
function openRules(id) {
  const show = (title, meta, items) => {
    $('rules-title').textContent = title;
    $('rules-meta').textContent = meta;
    $('rules-list').innerHTML = items.map((r) => `<li>${esc(r)}</li>`).join('');
    $('rules').classList.add('show');
  };
  loadRules().then((all) => {
    const g = all[id];
    if (g) show(`${g.icon} ${g.title}`, `${g.players} Spieler`, g.rules || []);
  }).catch(() => show('Anleitung', '', ['Die Anleitung ist gerade nicht erreichbar. Bitte gleich nochmal versuchen.']));
}
function closeRules() { $('rules').classList.remove('show'); }
