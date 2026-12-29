// LED-Konfiguration: 3D-Ansicht des Rahmens, Pixelbereiche je Ring-Abschnitt, Muster je Zustand.
// Laedt nach app.js (defer) und nutzt dessen api(), byId(), esc(), flash().
(() => {
  'use strict';
  const canvas = byId('led3d');
  if (!canvas) return;

  // [Drehung um die Hochachse, Neigung] in Grad; positive Neigung = von oben, Drehung +90 = von rechts
  const VIEWS = { front: [0, 0], iso: [32, 22], side: [90, 0], top: [0, 89] };
  const STATE_ICONS = { online: '🟢', offline: '🟡', run: '💚', power_save: '✨' };
  // gleiche Reihenfolge wie TEST_COLORS in leds/effects.py (Testlicht "alle Abschnitte")
  const SEG_COLORS = ['#ff0000', '#00dc00', '#0050ff', '#ffc800', '#ff00c8', '#00dcdc', '#ff6e00', '#b4b4b4'];
  const PERSPECTIVE_MM = 1400;
  const MAX_PIXELS = 2000;

  const S = {
    model: null, specs: [], effects: [], states: [], games: [], cfg: null,
    total: 324, segcfg: null, pixels: [], colors: null, errors: [], free: 0,
    mode: 'live', selected: 0, view: { yaw: VIEWS.iso[0], pitch: VIEWS.iso[1], zoom: 1 },
    source: null, frames: [], frameTimer: null, t0: 0, gen: 0, fetching: false,
    liveTimer: null, liveMissing: 0, test: null, testUntil: 0, testTimer: null, dirty: false,
    pathPts: [], drawQueued: false,
  };

  // --- Hilfen ------------------------------------------------------------------------------------
  const hexToColors = (hex) => {
    const out = new Array(hex.length / 6);
    for (let i = 0; i < out.length; i++) {
      out[i] = [parseInt(hex.substr(i * 6, 2), 16), parseInt(hex.substr(i * 6 + 2, 2), 16), parseInt(hex.substr(i * 6 + 4, 2), 16)];
    }
    return out;
  };
  const pct = (v) => `${(v * 100).toFixed(1).replace('.', ',')} %`;
  const setStatus = (text) => { byId('led3d-status').textContent = text || ''; };
  const segOf = (i) => S.segcfg.segments[i];
  const specOf = (i) => S.specs[i];
  const ringLabel = (spec) => `Ring ${spec.ring}` + (spec.ring_index === 0 ? ' (vorne)' : spec.ring_index === spec.ring_count - 1 ? ' (hinten)' : '');
  const segLabel = (i) => specOf(i).label;
  const count = (seg) => (seg.from && seg.to && seg.to >= seg.from ? seg.to - seg.from + 1 : 0);
  const markDirty = () => {
    if (!S.dirty) { S.dirty = true; const m = byId('msg'); if (m) { m.textContent = 'Änderungen noch nicht gespeichert.'; m.className = 'msg msg-info'; } }
  };
  const layoutBody = () => ({ pi_led_total: S.total, pi_led_segments: S.segcfg });

  // --- 3D-Darstellung --------------------------------------------------------------------------
  const ctx = canvas.getContext('2d');
  let W = 0, H = 0, DPR = 1, fit = 1, center = [0, 0, 0];

  function resize() {
    const rect = canvas.getBoundingClientRect();
    DPR = Math.min(window.devicePixelRatio || 1, 2);
    W = Math.max(1, rect.width); H = Math.max(1, rect.height);
    canvas.width = Math.round(W * DPR); canvas.height = Math.round(H * DPR);
    computeFit();
    requestDraw();
  }

  function rot(x, y, z) {
    const yaw = S.view.yaw * Math.PI / 180, pitch = S.view.pitch * Math.PI / 180;
    const X = x - center[0], Y = y - center[1], Z = z - center[2];
    const x1 = X * Math.cos(yaw) + Z * Math.sin(yaw);
    const z1 = -X * Math.sin(yaw) + Z * Math.cos(yaw);
    const y2 = Y * Math.cos(pitch) + z1 * Math.sin(pitch);
    const z2 = -Y * Math.sin(pitch) + z1 * Math.cos(pitch);
    return [x1, y2, z2];
  }

  function computeFit() {
    if (!S.model) return;
    const [sx, sy, sz] = S.model.size;
    center = [0, 0, sz / 2];
    let maxX = 1, maxY = 1;
    for (const x of [-sx / 2, sx / 2]) for (const y of [-sy / 2, sy / 2]) for (const z of [0, sz]) {
      const p = rot(x, y, z);
      maxX = Math.max(maxX, Math.abs(p[0])); maxY = Math.max(maxY, Math.abs(p[1]));
    }
    fit = Math.min((W / 2 - 12) / maxX, (H / 2 - 12) / maxY);
  }

  function project(x, y, z) {
    const p = rot(x, y, z);
    const k = fit * S.view.zoom * PERSPECTIVE_MM / (PERSPECTIVE_MM + p[2]);
    return [W / 2 + p[0] * k, H / 2 - p[1] * k, p[2], k];
  }

  function requestDraw() {
    if (S.drawQueued) return;
    S.drawQueued = true;
    requestAnimationFrame(() => { S.drawQueued = false; draw(); });
  }

  function displayColors() {
    if (!S.colors) return null;
    if (S.mode !== 'live') return S.colors;
    // Live: Farben wie an den Streifen; dunkle Muster (Power-Save, Offline) zum Ansehen aufhellen
    let max = 0;
    for (const c of S.colors) max = Math.max(max, c[0], c[1], c[2]);
    const gain = 255 / Math.max(48, max);
    return S.colors.map((c) => c.map((v) => Math.min(255, Math.round(v * gain))));
  }

  function draw() {
    ctx.setTransform(DPR, 0, 0, DPR, 0, 0);
    ctx.clearRect(0, 0, W, H);
    if (!S.model) return;
    const items = [];
    const m = S.model;
    const selName = specOf(S.selected) ? specOf(S.selected).name : '';
    const loopPath = (loops, z) => loops.map((loop) => loop.map(([x, y]) => project(x, y, z)));
    const avgDepth = (paths) => {
      let s = 0, n = 0;
      for (const p of paths) for (const q of p) { s += q[2]; n++; }
      return n ? s / n : 0;
    };
    for (const plate of m.plates) {
      for (const z of [plate.z0, plate.z1]) {
        const paths = loopPath(plate.loops, z);
        items.push({ d: avgDepth(paths), kind: 'plate', paths });
      }
    }
    for (const c of m.carriers) {
      for (const z of [c.z0, c.z1]) {
        const paths = loopPath(c.loops, z);
        items.push({ d: avgDepth(paths), kind: 'carrier', paths });
      }
    }
    for (const h of m.hardware) {
      const a = project(h.x, h.y, h.z0), b = project(h.x, h.y, h.z1);
      items.push({ d: (a[2] + b[2]) / 2, kind: 'hw', a, b, w: Math.max(1, h.r * a[3] * 0.8) });
    }
    for (const ring of m.rings) {
      for (const seg of ring.segments) {
        const pts = seg.pts.map(([x, y]) => project(x, y, ring.z));
        items.push({ d: avgDepth([pts]) + 0.5, kind: 'strip', pts, sel: seg.name === selName });
      }
    }
    // Pixel: dunkle zwischen den Bauteilen einsortiert, leuchtende zuletzt (sonst verdecken die dunklen
    // Pixel der vorderen Ringe das Licht der hinteren, vor allem in der Ansicht von vorne)
    const colors = displayColors();
    const lit = [];
    S.pixels.forEach((p, i) => {
      if (p[0] === null) return;
      const q = project(p[0], p[1], p[2]);
      const c = colors ? colors[i] : null;
      const item = { d: q[2] - 1, kind: 'px', q, c, lit: !!c && (c[0] + c[1] + c[2]) > 12 };
      (item.lit ? lit : items).push(item);
    });
    items.sort((a, b) => b.d - a.d);
    lit.sort((a, b) => b.d - a.d);
    items.push(...lit);
    for (const it of items) {
      if (it.kind === 'plate' || it.kind === 'carrier') {
        ctx.beginPath();
        for (const path of it.paths) {
          path.forEach((q, i) => (i ? ctx.lineTo(q[0], q[1]) : ctx.moveTo(q[0], q[1])));
          ctx.closePath();
        }
        if (it.kind === 'plate') {
          ctx.fillStyle = 'rgba(70,100,150,0.13)';
          ctx.fill('evenodd');
          ctx.strokeStyle = 'rgba(140,170,220,0.5)';
        } else {
          ctx.strokeStyle = 'rgba(150,160,180,0.28)';
        }
        ctx.lineWidth = 1;
        ctx.stroke();
      } else if (it.kind === 'hw') {
        ctx.beginPath(); ctx.moveTo(it.a[0], it.a[1]); ctx.lineTo(it.b[0], it.b[1]);
        ctx.strokeStyle = 'rgba(160,165,175,0.45)'; ctx.lineWidth = it.w; ctx.lineCap = 'round'; ctx.stroke();
      } else if (it.kind === 'strip') {
        ctx.beginPath();
        it.pts.forEach((q, i) => (i ? ctx.lineTo(q[0], q[1]) : ctx.moveTo(q[0], q[1])));
        ctx.strokeStyle = it.sel ? 'rgba(37,99,235,0.85)' : '#2b3448';
        ctx.lineWidth = Math.max(2, (it.sel ? 3.4 : 2.2) * it.pts[0][3]); ctx.lineCap = 'round'; ctx.stroke();
      } else {
        const r = Math.max(1.6, 2.4 * it.q[3]);
        const c = it.c;
        if (it.lit) {
          ctx.beginPath(); ctx.arc(it.q[0], it.q[1], r * 2.2, 0, Math.PI * 2);
          ctx.fillStyle = `rgba(${c[0]},${c[1]},${c[2]},0.18)`; ctx.fill();
          ctx.beginPath(); ctx.arc(it.q[0], it.q[1], r, 0, Math.PI * 2);
          ctx.fillStyle = `rgb(${c[0]},${c[1]},${c[2]})`;
        } else {
          ctx.beginPath(); ctx.arc(it.q[0], it.q[1], r * 0.75, 0, Math.PI * 2);
          ctx.fillStyle = 'rgba(80,92,118,0.55)';
        }
        ctx.fill();
      }
    }
    drawStartMarker();
  }

  function drawStartMarker() {
    // Pixel "von" und Laufrichtung des gewaehlten Abschnitts
    const idx = [];
    S.pixels.forEach((p, i) => { if (p[3] === S.selected && p[0] !== null) idx.push(i); });
    if (!idx.length) return;
    const a = S.pixels[idx[0]];
    const pa = project(a[0], a[1], a[2]);
    const r = Math.max(5, 5 * pa[3]);
    ctx.beginPath(); ctx.arc(pa[0], pa[1], r, 0, Math.PI * 2);
    ctx.strokeStyle = '#fff'; ctx.lineWidth = 2; ctx.stroke();
    if (idx.length < 2) return;
    const b = S.pixels[idx[Math.min(2, idx.length - 1)]];
    const pb = project(b[0], b[1], b[2]);
    const dx = pb[0] - pa[0], dy = pb[1] - pa[1], len = Math.hypot(dx, dy) || 1;
    const ux = dx / len, uy = dy / len, tip = [pa[0] + ux * (r + 16), pa[1] + uy * (r + 16)];
    ctx.beginPath();
    ctx.moveTo(pa[0] + ux * r, pa[1] + uy * r); ctx.lineTo(tip[0], tip[1]);
    ctx.moveTo(tip[0], tip[1]); ctx.lineTo(tip[0] - ux * 7 - uy * 5, tip[1] - uy * 7 + ux * 5);
    ctx.moveTo(tip[0], tip[1]); ctx.lineTo(tip[0] - ux * 7 + uy * 5, tip[1] - uy * 7 - ux * 5);
    ctx.stroke();
  }

  // Drehen, Zoomen, Abschnitt per Klick waehlen
  const pointers = new Map();
  let drag = null, pinch = null;
  canvas.addEventListener('pointerdown', (e) => {
    canvas.setPointerCapture(e.pointerId);
    pointers.set(e.pointerId, [e.clientX, e.clientY]);
    if (pointers.size === 1) drag = { x: e.clientX, y: e.clientY, yaw: S.view.yaw, pitch: S.view.pitch, moved: 0 };
    if (pointers.size === 2) {
      const [p, q] = [...pointers.values()];
      pinch = { d: Math.hypot(p[0] - q[0], p[1] - q[1]), zoom: S.view.zoom };
      drag = null;
    }
  });
  canvas.addEventListener('pointermove', (e) => {
    if (!pointers.has(e.pointerId)) return;
    pointers.set(e.pointerId, [e.clientX, e.clientY]);
    if (pinch && pointers.size === 2) {
      const [p, q] = [...pointers.values()];
      S.view.zoom = Math.min(4, Math.max(0.5, pinch.zoom * Math.hypot(p[0] - q[0], p[1] - q[1]) / (pinch.d || 1)));
      requestDraw();
    } else if (drag) {
      const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
      drag.moved = Math.max(drag.moved, Math.hypot(dx, dy));
      S.view.yaw = drag.yaw - dx * 0.4;
      S.view.pitch = Math.min(89, Math.max(-89, drag.pitch + dy * 0.4));
      markView(null);
      computeFit(); requestDraw();
    }
  });
  const endPointer = (e) => {
    if (drag && drag.moved < 6 && pointers.size === 1) pick(e);
    pointers.delete(e.pointerId);
    if (pointers.size < 2) pinch = null;
    if (pointers.size === 0) drag = null;
  };
  canvas.addEventListener('pointerup', endPointer);
  canvas.addEventListener('pointercancel', (e) => { pointers.delete(e.pointerId); drag = null; pinch = null; });
  canvas.addEventListener('wheel', (e) => {
    e.preventDefault();
    S.view.zoom = Math.min(4, Math.max(0.5, S.view.zoom * (e.deltaY < 0 ? 1.1 : 1 / 1.1)));
    requestDraw();
  }, { passive: false });
  canvas.addEventListener('dblclick', () => setView('iso'));

  function buildPathPoints() {
    // Abtastpunkte der LED-Mittellinien mit Abschnitt und Lage im Umlauf (fuer den Klick ins Modell)
    S.pathPts = [];
    const index = Object.fromEntries(S.specs.map((s, i) => [s.name, i]));
    for (const ring of S.model.rings) {
      for (const seg of ring.segments) {
        let cum = 0;
        const total = seg.pts.reduce((acc, p, i) => (i ? acc + Math.hypot(p[0] - seg.pts[i - 1][0], p[1] - seg.pts[i - 1][1]) : 0), 0) || 1;
        seg.pts.forEach((p, i) => {
          if (i) cum += Math.hypot(p[0] - seg.pts[i - 1][0], p[1] - seg.pts[i - 1][1]);
          const s = (seg.s0 + cum * seg.length / total) % ring.loop;
          S.pathPts.push({ seg: index[seg.name], x: p[0], y: p[1], z: ring.z, u: s / ring.loop });
        });
      }
    }
  }

  function pick(e) {
    const rect = canvas.getBoundingClientRect();
    const mx = e.clientX - rect.left, my = e.clientY - rect.top;
    let best = null, bestD = 22;
    for (const p of S.pathPts) {
      const q = project(p.x, p.y, p.z);
      const d = Math.hypot(q[0] - mx, q[1] - my);
      if (d < bestD || (best && Math.abs(d - bestD) < 0.5 && q[2] < best.q2)) { best = { ...p, q2: q[2] }; bestD = d; }
    }
    if (!best || best.seg === undefined) return;
    if (best.seg !== S.selected) { selectSegment(best.seg); return; }
    // zweiter Klick auf den gewaehlten geschlossenen Ring: Startpunkt dorthin
    if (specOf(best.seg).closed) {
      segOf(best.seg).start = Math.round(best.u * 1000) / 1000;
      renderSegmentRows();
      layoutChanged();
    }
  }

  function markView(name) {
    document.querySelectorAll('#led3d-views button').forEach((b) => b.classList.toggle('active', b.dataset.view === name));
  }
  function setView(name) {
    const [yaw, pitch] = VIEWS[name];
    S.view.yaw = yaw; S.view.pitch = pitch; S.view.zoom = 1;
    markView(name); computeFit(); requestDraw();
  }

  // --- Pixelbereiche je Abschnitt --------------------------------------------------------------
  function renderSegmentRows() {
    byId('seg-rows').innerHTML = S.specs.map((spec, i) => {
      const seg = segOf(i);
      const n = count(seg);
      const dir = seg.reverse ? '⟳ im Uhrzeigersinn' : '⟲ gegen Uhrzeiger';
      const ringHead = i === 0 || S.specs[i - 1].ring !== spec.ring
        ? `<tr class="seg-ring"><td colspan="5">${esc(ringLabel(spec))}${spec.closed ? '' : ` · ${spec.segment_count} Abschnitte`}</td></tr>` : '';
      const start = spec.closed
        ? `<div class="start-cell"><input type="range" class="seg-start" min="0" max="1000" step="1" value="${Math.round((seg.start || 0) * 1000)}" aria-label="Startpunkt ${esc(spec.label)}"><span class="slider-val">${pct(seg.start || 0)}</span></div>`
        : '<span class="hint" style="margin:0">–</span>';
      return `${ringHead}<tr data-seg="${i}" class="${i === S.selected ? 'selected' : ''}">
        <td><span class="strip-dot" style="background:${SEG_COLORS[i % SEG_COLORS.length]}"></span><b>${esc(spec.closed ? 'Ganzer Ring' : 'Abschnitt ' + spec.number)}</b><small>${esc(spec.side)} · ${Math.round(spec.length)} mm</small></td>
        <td><div class="range-cell"><input type="number" class="seg-from" min="1" max="${S.total}" value="${seg.from ?? ''}" placeholder="von" aria-label="${esc(spec.label)} von">
          <span>–</span><input type="number" class="seg-to" min="1" max="${S.total}" value="${seg.to ?? ''}" placeholder="bis" aria-label="${esc(spec.label)} bis"></div>
          <small class="seg-count">${n ? n + ' Pixel' : 'frei'}</small></td>
        <td>${start}</td>
        <td><button type="button" class="btn-secondary seg-dir">${dir}</button></td>
        <td><button type="button" class="btn-secondary seg-test" ${n ? '' : 'disabled'} title="Leuchtet genau die eingetragenen Pixel an den echten LEDs">Bereich zeigen</button></td>
      </tr>`;
    }).join('');
  }

  function freeRanges() {
    const out = [];
    let a = null;
    for (let i = 0; i <= S.pixels.length; i++) {
      const free = i < S.pixels.length && S.pixels[i][3] < 0;
      if (free && a === null) a = i + 1;
      if (!free && a !== null) { out.push(a === i ? `${a}` : `${a}–${i}`); a = null; }
    }
    return out;
  }

  function renderSummary() {
    const used = S.total - S.free;
    const free = freeRanges();
    byId('seg-summary').innerHTML = `Belegt: <b>${used}</b> von ${S.total} Pixeln` +
      (free.length ? ` · frei (bleiben aus): ${esc(free.slice(0, 6).join(', '))}${free.length > 6 ? ' …' : ''}` : ' · keine freien Pixel');
    const err = byId('seg-errors');
    err.innerHTML = S.errors.map((e) => `<div>⚠ ${esc(e)}</div>`).join('');
    err.hidden = !S.errors.length;
    byId('led3d-legend').innerHTML = S.specs.map((spec, i) => {
      const seg = segOf(i);
      const range = count(seg) ? `${seg.from}–${seg.to}` : 'frei';
      return `<span class="${i === S.selected ? 'sel' : ''}"><i style="background:${SEG_COLORS[i % SEG_COLORS.length]}"></i>${esc(spec.label)}: ${range}</span>`;
    }).join('');
  }

  function selectSegment(i) {
    S.selected = i;
    // Laeuft gerade das Testlicht eines einzelnen Abschnitts, folgt es der Auswahl
    if (testActive() && S.test.segment >= 0 && S.test.segment !== i && count(segOf(i))) { startTest(rangeTest(i)); return; }
    document.querySelectorAll('#seg-rows tr[data-seg]').forEach((tr) => tr.classList.toggle('selected', Number(tr.dataset.seg) === i));
    renderSummary();
    if (S.mode === 'assign') startAssign();
    requestDraw();
  }

  byId('seg-rows').addEventListener('click', (e) => {
    const tr = e.target.closest('tr[data-seg]');
    if (!tr) return;
    const i = Number(tr.dataset.seg);
    if (e.target.closest('.seg-dir')) {
      segOf(i).reverse = !segOf(i).reverse;
      e.target.closest('.seg-dir').textContent = segOf(i).reverse ? '⟳ im Uhrzeigersinn' : '⟲ gegen Uhrzeiger';
      layoutChanged();
    } else if (e.target.closest('.seg-test')) {
      if (testActive() && S.test.segment === i) stopTest();
      else startTest(rangeTest(i));
      return;
    }
    if (i !== S.selected) selectSegment(i);
  });
  byId('seg-rows').addEventListener('input', (e) => {
    const tr = e.target.closest('tr[data-seg]');
    if (!tr) return;
    const i = Number(tr.dataset.seg), seg = segOf(i);
    if (e.target.classList.contains('seg-start')) {
      seg.start = Number(e.target.value) / 1000;
      e.target.nextElementSibling.textContent = pct(seg.start);
    } else if (e.target.classList.contains('seg-from') || e.target.classList.contains('seg-to')) {
      const v = e.target.value === '' ? null : parseInt(e.target.value, 10);
      seg[e.target.classList.contains('seg-from') ? 'from' : 'to'] = Number.isFinite(v) ? v : null;
      const n = count(seg);
      tr.querySelector('.seg-count').textContent = n ? n + ' Pixel' : 'frei';
      tr.querySelector('.seg-test').disabled = !n;
      followTest(i);
    } else return;
    if (i !== S.selected) selectSegment(i);
    layoutChanged();
  });

  byId('pi-led-total').addEventListener('input', (e) => {
    const n = parseInt(e.target.value, 10);
    if (!Number.isFinite(n) || n < 1 || n > MAX_PIXELS) { flash(`Pixel gesamt: 1 bis ${MAX_PIXELS}.`); return; }
    S.total = n;
    document.querySelectorAll('#seg-rows input[type=number]').forEach((el) => { el.max = n; });
    layoutChanged();
  });

  byId('btn-find-pixel').addEventListener('click', () => {
    const n = parseInt(byId('find-pixel').value, 10);
    if (!Number.isFinite(n) || n < 1 || n > S.total) { flash(`Pixelnummer zwischen 1 und ${S.total} eingeben.`); return; }
    startTest({ pixel: n });
  });

  let layoutTimer = null;
  function layoutChanged() {
    markDirty();
    clearTimeout(layoutTimer);
    layoutTimer = setTimeout(fetchLayout, 150);
  }

  async function fetchLayout() {
    try {
      const d = await api('/api/v1/config/leds/layout', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(layoutBody()),
      });
      S.pixels = d.pixels;
      S.errors = d.errors;
      S.free = d.free;
      renderSummary();
      if (S.mode === 'preview') restartPreview();
      else if (S.mode === 'assign') startAssign();
      else if (S.colors && S.colors.length !== S.pixels.length) S.colors = null;
      requestDraw();
    } catch (err) {
      flash('Positionen konnten nicht berechnet werden: ' + err.message);
    }
  }

  // --- Testlicht an den echten LEDs ------------------------------------------------------------
  // Bereiche werden so geschickt, wie sie gerade eingetragen sind (auch ungespeichert): der LED-Dienst
  // leuchtet genau diese Pixelnummern, unabhaengig von der gespeicherten Zuordnung.
  const testActive = () => !!S.test && S.testUntil > Date.now();
  const rangeTest = (i) => ({ segment: i, ranges: [[segOf(i).from, segOf(i).to, i]] });
  const allRangesTest = () => ({ segment: -1, ranges: S.specs.map((_, i) => [segOf(i).from, segOf(i).to, i]).filter((r) => r[0] && r[1] && r[1] >= r[0]) });
  const testName = (t) => {
    if (t.pixel) return `Pixel ${t.pixel}`;
    if (t.segment < 0) return 'alle Abschnitte';
    const r = t.ranges && t.ranges[0];
    return segLabel(t.segment) + (r ? ` (Pixel ${r[0]}–${r[1]})` : '');
  };

  let followTimer = null;
  function followTest(i) {
    // laeuft das Testlicht fuer diesen Abschnitt (oder fuer alle), folgt es den neuen Zahlen
    if (!testActive() || S.test.pixel || (S.test.segment >= 0 && S.test.segment !== i)) return;
    clearTimeout(followTimer);
    followTimer = setTimeout(() => {
      if (S.test.segment < 0) startTest(allRangesTest());
      else if (count(segOf(i))) startTest(rangeTest(i));
      else stopTest();
    }, 350);
  }

  function markTestButtons() {
    document.querySelectorAll('#seg-rows tr[data-seg]').forEach((tr) => {
      const on = testActive() && S.test.segment === Number(tr.dataset.seg);
      const b = tr.querySelector('.seg-test');
      b.classList.toggle('active', on);
      b.textContent = on ? 'Aus' : 'Bereich zeigen';
    });
  }

  async function stopTest() {
    try { await api('/api/v1/config/leds/test', { method: 'DELETE' }); } catch (err) { flash(err.message); }
    S.testUntil = 0;
    updateTestInfo();
    if (S.mode === 'assign') startAssign();
  }

  async function startTest(test) {
    if (test.ranges && !test.ranges.length) { flash('Noch kein Abschnitt hat einen Bereich.'); return; }
    const body = test.pixel ? { pixel: test.pixel } : test.ranges ? { ranges: test.ranges } : { segment: test.segment };
    try {
      await api('/api/v1/config/leds/test', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ ...body, seconds: 60 }),
      });
      S.test = test;
      S.testUntil = Date.now() + 60000;
      byId('btn-test-stop').disabled = false;
      clearInterval(S.testTimer);
      S.testTimer = setInterval(updateTestInfo, 1000);
      updateTestInfo();
      if (test.segment >= 0) {
        S.selected = test.segment;
        document.querySelectorAll('#seg-rows tr[data-seg]').forEach((tr) => tr.classList.toggle('selected', Number(tr.dataset.seg) === test.segment));
        renderSummary();
      }
      setMode('assign', test);
    } catch (err) {
      flash('Testlicht konnte nicht gestartet werden: ' + err.message);
    }
  }
  function updateTestInfo() {
    const left = Math.round((S.testUntil - Date.now()) / 1000);
    const info = byId('test-info');
    if (left <= 0 || !S.test) {
      clearInterval(S.testTimer);
      info.textContent = '';
      byId('btn-test-stop').disabled = true;
      markTestButtons();
      return;
    }
    info.textContent = `Testlicht ${testName(S.test)} · noch ${left} s`;
    markTestButtons();
  }
  byId('btn-test-all').addEventListener('click', () => startTest(allRangesTest()));
  byId('btn-test-stop').addEventListener('click', stopTest);

  // --- Anzeigemodi: Live, Vorschau, Zuordnung --------------------------------------------------
  function stopSources() {
    S.gen++;
    clearInterval(S.liveTimer); S.liveTimer = null;
    clearInterval(S.frameTimer); S.frameTimer = null;
    S.frames = [];
  }

  function setMode(mode, arg) {
    stopSources();
    S.mode = mode;
    document.querySelectorAll('#led3d-mode button').forEach((b) => b.classList.toggle('active', b.dataset.mode === mode));
    if (mode === 'live') startLive();
    else if (mode === 'preview') startPreview(arg || S.source || { state: 'online' });
    else startAssign(arg);
  }
  byId('led3d-mode').addEventListener('click', (e) => {
    const b = e.target.closest('button[data-mode]');
    if (b) setMode(b.dataset.mode);
  });
  byId('led3d-views').addEventListener('click', (e) => {
    const b = e.target.closest('button[data-view]');
    if (b) setView(b.dataset.view);
  });

  function startLive() {
    S.colors = null; S.liveMissing = 0;
    setStatus('Live: warte auf den LED-Dienst …');
    const gen = S.gen;
    const poll = async () => {
      try {
        const d = await api('/api/v1/config/leds/live');
        if (gen !== S.gen) return;
        if (d.ok && d.rgb.length === S.pixels.length * 6) {
          S.liveMissing = 0;
          S.colors = hexToColors(d.rgb);
          setStatus(`Live · ${d.status || ''}`);
        } else if (++S.liveMissing === 8) {
          S.colors = null;
          setStatus(d.ok ? 'Live: Pixelzahl passt nicht zur Anzeige – erst speichern.' : 'Live: kein Bild vom LED-Dienst (läuft er?). „Vorschau“ zeigt die Muster ohne Hardware.');
        }
        requestDraw();
      } catch (err) {
        if (gen === S.gen) setStatus('Live: ' + err.message);
      }
    };
    poll();
    S.liveTimer = setInterval(poll, 250);
  }

  async function startAssign(test) {
    const t = test || (testActive() ? S.test : (count(segOf(S.selected)) ? rangeTest(S.selected) : { segment: S.selected }));
    const gen = S.gen;
    if (t.pixel) {
      const p = S.pixels[t.pixel - 1];
      setStatus(p && p[3] >= 0 ? `Pixel ${t.pixel}: ${segLabel(p[3])} (weiß, davor rot, danach grün)`
        : `Pixel ${t.pixel} ist frei – hat keinen Platz im Modell, leuchtet aber an den echten LEDs.`);
    } else {
      setStatus(`Zuordnung: ${testName(t)} – Pixel „von“ weiß, Rest in der Farbe des Abschnitts`);
    }
    try {
      const d = await api('/api/v1/config/leds/preview', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ...layoutBody(), test: t.pixel ? { pixel: t.pixel } : t.ranges ? { ranges: t.ranges } : { segment: t.segment }, frames: 1 }),
      });
      if (gen !== S.gen) return;
      S.colors = hexToColors(d.frames[0]);
      requestDraw();
    } catch (err) {
      flash(err.message);
    }
  }

  function previewName(src) {
    if (src.game) return 'Spiele: ' + ((S.games.find((g) => g.id === src.game) || {}).name || src.game);
    const st = S.states.find((s) => s.id === src.state);
    const choice = stateChoice(src.state);
    const eff = S.effects.find((e) => e.id === choice.effect);
    return `${st ? st.name : ''}: ${eff ? eff.name : choice.effect}`;
  }

  function startPreview(src) {
    S.source = src;
    S.t0 = performance.now() / 1000;
    S.frames = [];
    setStatus('Vorschau · ' + previewName(src));
    const gen = S.gen;
    fetchFrames(gen);
    S.frameTimer = setInterval(() => {
      if (gen !== S.gen) return;
      const f = S.frames.shift();
      if (f) { S.colors = f; requestDraw(); }
      if (S.frames.length < 6) fetchFrames(gen);
    }, 100);
  }
  function restartPreview() { stopSources(); startPreview(S.source || { state: 'online' }); }

  async function fetchFrames(gen) {
    if (S.fetching) return;
    S.fetching = true;
    const src = S.source;
    const body = { ...layoutBody(), t0: S.t0, frames: 10, fps: 10 };
    if (src.game) body.game = src.game;
    else { const c = stateChoice(src.state); body.effect = c.effect; body.color = c.color; }
    try {
      const d = await api('/api/v1/config/leds/preview', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
      if (gen === S.gen) { S.frames.push(...d.frames.map(hexToColors)); S.t0 += d.frames.length / d.fps; }
    } catch (err) {
      if (gen === S.gen) setStatus('Vorschau: ' + err.message);
    } finally {
      S.fetching = false;
    }
  }

  // --- Muster je Zustand ----------------------------------------------------------------------
  const sliderId = (key) => key.replace('led_brightness_', 'led-').replace(/_/g, '-');

  function stateChoice(state) {
    const row = document.querySelector(`.state-row[data-state="${state}"]`);
    if (!row) return S.cfg.led_states[state];
    return { effect: row.querySelector('.state-effect').value, color: row.querySelector('.state-color').value };
  }

  function renderStates() {
    const effOpts = (sel) => S.effects.map((e) => `<option value="${esc(e.id)}"${e.id === sel ? ' selected' : ''}>${esc(e.name)}</option>`).join('');
    byId('state-rows').innerHTML = S.states.map((st) => {
      const cur = S.cfg.led_states[st.id] || { effect: st.effect, color: st.color };
      const eff = S.effects.find((e) => e.id === cur.effect) || {};
      const sid = sliderId(st.brightness_key);
      const val = S.cfg[st.brightness_key] ?? 80;
      return `<div class="state-row" data-state="${esc(st.id)}">
        <div class="state-name"><b>${STATE_ICONS[st.id] || ''} ${esc(st.name)}</b><small class="state-desc">${esc(eff.description || '')}</small></div>
        <div class="state-controls">
          <select class="state-effect" aria-label="Muster ${esc(st.name)}">${effOpts(cur.effect)}</select>
          <input type="color" class="state-color" value="${esc(cur.color)}" aria-label="Farbe ${esc(st.name)}" ${eff.uses_color ? '' : 'disabled'}>
          <button type="button" class="btn-secondary state-preview">▶ Vorschau</button>
        </div>
        <div class="slider-row state-slider">
          <label for="${sid}">Helligkeit</label>
          <input type="range" id="${sid}" min="0" max="255" value="${val}" oninput="byId('${sid}-val').textContent=this.value">
          <span id="${sid}-val" class="slider-val">${val}</span>
        </div>
      </div>`;
    }).join('');
  }

  byId('state-rows').addEventListener('change', (e) => {
    const row = e.target.closest('.state-row');
    if (!row) return;
    if (e.target.classList.contains('state-effect')) {
      const eff = S.effects.find((x) => x.id === e.target.value) || {};
      row.querySelector('.state-color').disabled = !eff.uses_color;
      row.querySelector('.state-desc').textContent = eff.description || '';
    }
    markDirty();
    setMode('preview', { state: row.dataset.state });
  });
  byId('state-rows').addEventListener('input', (e) => {
    if (e.target.classList.contains('state-color')) {
      markDirty();
      const row = e.target.closest('.state-row');
      if (S.mode !== 'preview' || !S.source || S.source.state !== row.dataset.state) setMode('preview', { state: row.dataset.state });
      else S.frames = [];
    } else if (e.target.type === 'range') markDirty();
  });
  byId('state-rows').addEventListener('click', (e) => {
    const b = e.target.closest('.state-preview');
    if (b) setMode('preview', { state: b.closest('.state-row').dataset.state });
  });
  byId('btn-game-preview').addEventListener('click', () => setMode('preview', { game: byId('game-preview-select').value }));
  byId('game-preview-select').addEventListener('change', () => setMode('preview', { game: byId('game-preview-select').value }));

  // --- Laden und Speichern --------------------------------------------------------------------
  function setSlider(id, val) {
    const el = byId(id), out = byId(id + '-val');
    if (el) el.value = val;
    if (out) out.textContent = val;
  }

  async function load() {
    try {
      const [m, cfg] = await Promise.all([api('/api/v1/config/leds/model'), api('/api/v1/config/leds')]);
      S.model = m.model; S.specs = m.segments; S.effects = m.effects; S.states = m.states; S.games = m.games; S.cfg = cfg;
      byId('led3d-model-name').textContent = `· Modell ${m.model.name}`;
      S.total = cfg.pi_led_total;
      S.segcfg = cfg.pi_led_segments;
      byId('pi-led-total').value = S.total;
      setSlider('led-global', cfg.pi_led_brightness ?? 32);
      setSlider('led-boot', cfg.led_brightness_boot ?? 40);
      setSlider('led-error', cfg.led_brightness_error ?? 100);
      setSlider('led-games', cfg.led_brightness_games ?? 90);
      byId('pi-led-max-current').value = cfg.pi_led_max_current_ma ?? 1200;
      byId('game-preview-select').innerHTML = S.games.map((g) => `<option value="${esc(g.id)}">${esc(g.name)}</option>`).join('');
      renderStates();
      renderSegmentRows();
      buildPathPoints();
      resize();
      setView('iso');
      await fetchLayout();
      setMode('live');
    } catch (err) {
      flash('LED-Konfiguration konnte nicht geladen werden: ' + err.message);
    }
  }

  window.saveLedConfig = async function saveLedConfig() {
    const el = byId('msg');
    const num = (id, fallback) => { const e = byId(id); return e && e.value !== '' ? parseInt(e.value, 10) : fallback; };
    const payload = {
      pi_led_total: S.total,
      pi_led_segments: S.segcfg,
      pi_led_brightness: num('led-global', S.cfg.pi_led_brightness),
      led_brightness_boot: num('led-boot', S.cfg.led_brightness_boot),
      led_brightness_error: num('led-error', S.cfg.led_brightness_error),
      led_brightness_games: num('led-games', S.cfg.led_brightness_games),
      pi_led_max_current_ma: num('pi-led-max-current', S.cfg.pi_led_max_current_ma),
      led_states: {},
    };
    for (const st of S.states) {
      payload[st.brightness_key] = num(sliderId(st.brightness_key), S.cfg[st.brightness_key]);
      payload.led_states[st.id] = stateChoice(st.id);
    }
    for (const key of ['led_brightness_rainbow', 'led_brightness_pulse_offline', 'led_brightness_wave', 'led_brightness_power_save']) {
      if (payload[key] === undefined) payload[key] = S.cfg[key];
    }
    try {
      const d = await api('/api/v1/config/leds', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) });
      S.dirty = false;
      if (el) { el.textContent = d.message || 'Gespeichert.'; el.className = 'msg msg-ok'; }
    } catch (err) {
      if (el) { el.textContent = 'Nicht gespeichert: ' + err.message; el.className = 'msg msg-err'; }
    }
  };

  if (window.ResizeObserver) new ResizeObserver(resize).observe(canvas);
  else window.addEventListener('resize', resize);
  document.addEventListener('visibilitychange', () => {
    // Hintergrund-Tab: keine Abfragen; beim Zurueckkehren den Modus neu starten
    if (document.hidden) stopSources();
    else if (S.model) setMode(S.mode);
  });
  load();
})();
