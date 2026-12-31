// Ton über die Lautsprecher des Pi-Bildschirms: kurze Töne, im Browser erzeugt (Web Audio, keine Dateien).
// Genutzt von der Weboberfläche (core.js, nur am Pi-Bildschirm) und vom Spielbildschirm (games/static/host.js).
// Einstellungen (an/aus, Lautstärke, Bereiche) kommen vom Pi: Sound.configure({enabled, volume, games, scale, system}).
(() => {
  'use strict';
  const S = { ctx: null, master: null, cfg: { enabled: true, volume: 60, games: true, scale: true, system: true } };

  function audio() {
    if (!S.ctx) {
      const C = window.AudioContext || window.webkitAudioContext;
      if (!C) return null;
      try { S.ctx = new C(); } catch (_) { return null; }
      S.master = S.ctx.createGain();
      S.master.connect(S.ctx.destination);
      applyVolume();
    }
    if (S.ctx.state === 'suspended') S.ctx.resume().catch(() => {});
    return S.ctx;
  }

  function applyVolume() {
    if (!S.master) return;
    const v = Math.max(0, Math.min(100, Number(S.cfg.volume) || 0)) / 100;
    S.master.gain.value = v * v;          // gehoerrichtig: halber Regler klingt etwa halb so laut
  }

  // Ein Ton: Frequenz (optional Gleiten), Huellkurve gegen Knacken
  function tone(c, at, freq, dur, { type = 'sine', gain = 0.4, to = null, attack = 0.008 } = {}) {
    const osc = c.createOscillator();
    const g = c.createGain();
    osc.type = type;
    osc.frequency.setValueAtTime(freq, at);
    if (to) osc.frequency.exponentialRampToValueAtTime(to, at + dur);
    g.gain.setValueAtTime(0.0001, at);
    g.gain.exponentialRampToValueAtTime(gain, at + attack);
    g.gain.exponentialRampToValueAtTime(0.0001, at + dur);
    osc.connect(g);
    g.connect(S.master);
    osc.start(at);
    osc.stop(at + dur + 0.02);
  }

  // Glocke: Grundton und leiser Oberton
  function bell(c, at, freq, dur = 0.9, gain = 0.35) {
    tone(c, at, freq, dur, { gain });
    tone(c, at, freq * 2.76, dur * 0.5, { gain: gain * 0.25 });
  }

  // Rauschen (Explosion, Zischen)
  function noise(c, at, dur, gain = 0.5, cutoff = 900) {
    const len = Math.max(1, Math.floor(c.sampleRate * dur));
    const buf = c.createBuffer(1, len, c.sampleRate);
    const data = buf.getChannelData(0);
    for (let i = 0; i < len; i++) data[i] = (Math.random() * 2 - 1) * (1 - i / len);
    const src = c.createBufferSource();
    src.buffer = buf;
    const f = c.createBiquadFilter();
    f.type = 'lowpass';
    f.frequency.setValueAtTime(cutoff, at);
    f.frequency.exponentialRampToValueAtTime(120, at + dur);
    const g = c.createGain();
    g.gain.setValueAtTime(gain, at);
    g.gain.exponentialRampToValueAtTime(0.0001, at + dur);
    src.connect(f); f.connect(g); g.connect(S.master);
    src.start(at);
  }

  const NOTE = (n) => 440 * Math.pow(2, (n - 69) / 12);   // MIDI-Nummer -> Hz (60 = C4)

  const SOUNDS = {
    // --- Spiele
    pop: (c, t) => tone(c, t, 660, 0.12, { to: 990, gain: 0.3 }),                       // Spieler kommt dazu
    start: (c, t) => [60, 64, 67, 72].forEach((n, i) => tone(c, t + i * 0.09, NOTE(n), 0.22, { type: 'triangle', gain: 0.35 })),
    go: (c, t) => { tone(c, t, NOTE(76), 0.18, { type: 'square', gain: 0.18 }); tone(c, t + 0.18, NOTE(84), 0.3, { type: 'square', gain: 0.18 }); },
    tick: (c, t) => tone(c, t, 1200, 0.05, { type: 'square', gain: 0.12 }),
    tock: (c, t) => tone(c, t, 1600, 0.09, { type: 'square', gain: 0.16 }),
    reveal: (c, t) => { bell(c, t, NOTE(79), 0.8); bell(c, t + 0.14, NOTE(84), 1.0); },
    buzz: (c, t) => tone(c, t, 180, 0.45, { type: 'sawtooth', gain: 0.3, to: 150 }),
    fanfare: (c, t) => {
      [[67, 0, 0.16], [72, 0.16, 0.16], [76, 0.32, 0.16], [79, 0.48, 0.5], [76, 0.98, 0.16], [79, 1.14, 0.9]]
        .forEach(([n, d, len]) => { tone(c, t + d, NOTE(n), len, { type: 'triangle', gain: 0.35 }); tone(c, t + d, NOTE(n - 12), len, { gain: 0.15 }); });
    },
    boom: (c, t) => { noise(c, t, 1.2, 0.8, 1400); tone(c, t, 120, 0.9, { to: 35, gain: 0.6 }); },
    night: (c, t) => { tone(c, t, NOTE(45), 1.6, { gain: 0.25, attack: 0.3 }); tone(c, t, NOTE(52), 1.6, { gain: 0.15, attack: 0.4 }); },
    scale: (c, t) => { bell(c, t, NOTE(76), 0.7); bell(c, t + 0.35, NOTE(72), 0.9); },           // ab an die Waage
    // --- Waage
    run: (c, t) => { tone(c, t, NOTE(72), 0.14, { type: 'triangle', gain: 0.35 }); bell(c, t + 0.12, NOTE(79), 0.7, 0.3); },
    run_error: (c, t) => { tone(c, t, 330, 0.18, { type: 'square', gain: 0.15 }); tone(c, t + 0.22, 247, 0.3, { type: 'square', gain: 0.15 }); },
    // --- System
    online: (c, t) => { tone(c, t, NOTE(67), 0.14, { gain: 0.25 }); tone(c, t + 0.12, NOTE(74), 0.25, { gain: 0.25 }); },
    offline: (c, t) => { tone(c, t, NOTE(74), 0.18, { gain: 0.3 }); tone(c, t + 0.2, NOTE(67), 0.35, { gain: 0.3 }); },
    error: (c, t) => [0, 0.2, 0.4].forEach((d) => tone(c, t + d, 220, 0.14, { type: 'square', gain: 0.18 })),
    success: (c, t) => [72, 76, 79, 84].forEach((n, i) => tone(c, t + i * 0.08, NOTE(n), 0.3, { type: 'triangle', gain: 0.3 })),
    test: (c, t) => bell(c, t, NOTE(76), 1.0, 0.4),
  };

  window.Sound = {
    names: Object.keys(SOUNDS),
    configure(cfg) {
      if (!cfg) return;
      S.cfg = { ...S.cfg, ...cfg };
      applyVolume();
    },
    allowed(area) {
      return !!S.cfg.enabled && (!area || S.cfg[area] !== false);
    },
    // area: games | scale | system (null = immer, z.B. Testton); at: Sekunden ab jetzt
    play(name, area = null, at = 0) {
      if (area && !this.allowed(area)) return false;
      const fn = SOUNDS[name];
      const c = fn && audio();
      if (!c) return false;
      try { fn(c, c.currentTime + 0.02 + Math.max(0, at)); } catch (_) { return false; }
      return true;
    },
  };
  // Falls der Browser Ton erst nach einer Bedienung erlaubt: bei der ersten Beruehrung freischalten
  window.addEventListener('pointerdown', () => { if (S.ctx && S.ctx.state === 'suspended') S.ctx.resume().catch(() => {}); }, { passive: true });
})();
