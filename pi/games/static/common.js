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
