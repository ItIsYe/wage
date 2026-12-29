"""Wo sitzt welches Pixel? Pixelpositionen aus dem 3D-Modell des LED-Rahmens.

Das Modell (leds/models/<name>.json, erzeugt mit tools/step_to_led_model.py) beschreibt je Ring die
Mittellinie der LED-Streifen, in Abschnitten mit Luecken dazwischen. Jeder Ring hat einen Umlauf
s = 0 .. loop (mm): s = 0 liegt rechts auf halber Hoehe, s waechst gegen den Uhrzeigersinn (von vorne).

Die Zuordnung kommt aus app_state "pi_led_layout" (JSON), ein Eintrag je Streifen in Kettenreihenfolge:
    {"model": "v42", "strips": [{"ring": "1", "start": 0.0, "reverse": false}, ...]}
  ring     Ring-ID aus dem Modell (1 = vorne) oder "" fuer einen Streifen ohne Platz im Modell
  start    Startpunkt des Streifens als Anteil des Umlaufs (0..1)
  reverse  false = gegen den Uhrzeigersinn (von vorne gesehen), true = im Uhrzeigersinn
Die Pixel eines Streifens verteilen sich gleichmaessig ueber die beleuchtete Strecke seines Rings,
Luecken zwischen den Abschnitten werden uebersprungen.

Reine Rechnung ohne Hardware und ohne numpy (laeuft im LED-Dienst, im Backend und in den Tests).
"""
from __future__ import annotations

import json
import math
from functools import lru_cache
from pathlib import Path

MODEL_DIR = Path(__file__).resolve().parent / "models"
DEFAULT_MODEL = "v42"


@lru_cache(maxsize=4)
def load_model(name: str = DEFAULT_MODEL) -> dict:
    path = MODEL_DIR / f"{name}.json"
    if not path.is_file() or "/" in name or "\\" in name:
        raise FileNotFoundError(f"LED-Modell {name!r} nicht gefunden")
    model = json.loads(path.read_text(encoding="utf-8"))
    for ring in model["rings"]:
        for seg in ring["segments"]:
            cum = [0.0]
            pts = seg["pts"]
            for i in range(1, len(pts)):
                cum.append(cum[-1] + math.dist(pts[i - 1], pts[i]))
            seg["_cum"] = cum
    return model


def available_models() -> list[str]:
    return sorted(p.stem for p in MODEL_DIR.glob("*.json"))


def default_layout(sizes: list[int], model_name: str = DEFAULT_MODEL) -> dict:
    """Vorgabe: Streifen 1 = Ring 1 (vorne) usw., Start rechts Mitte, gegen den Uhrzeigersinn."""
    model = load_model(model_name)
    ids = [r["id"] for r in sorted(model["rings"], key=lambda r: r["z"])]
    return {"model": model_name,
            "strips": [{"ring": ids[i] if i < len(ids) else "", "start": 0.0, "reverse": False}
                       for i in range(len(sizes))]}


def normalize_layout(raw, sizes: list[int]) -> dict:
    """Gespeicherte (oder aus der Oberflaeche kommende) Zuordnung pruefen und auf die Streifenzahl bringen.

    Unbekanntes oder Kaputtes faellt auf die Vorgabe zurueck, statt den LED-Dienst anzuhalten."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw) if raw.strip() else {}
        except ValueError:
            raw = {}
    if not isinstance(raw, dict):
        raw = {}
    model_name = raw.get("model") if isinstance(raw.get("model"), str) else DEFAULT_MODEL
    if model_name not in available_models():
        model_name = DEFAULT_MODEL
    base = default_layout(sizes, model_name)
    ring_ids = {r["id"] for r in load_model(model_name)["rings"]}
    given = raw.get("strips") if isinstance(raw.get("strips"), list) else []
    strips = []
    for i, default in enumerate(base["strips"]):
        entry = given[i] if i < len(given) and isinstance(given[i], dict) else default
        ring = str(entry.get("ring", default["ring"]) or "")
        if ring and ring not in ring_ids:
            ring = default["ring"]
        try:
            start = float(entry.get("start", 0.0)) % 1.0
        except (TypeError, ValueError):
            start = 0.0
        strips.append({"ring": ring, "start": round(start, 4), "reverse": bool(entry.get("reverse", False))})
    return {"model": model_name, "strips": strips}


def _point_on_segment(seg: dict, local: float) -> tuple[float, float]:
    """Punkt im Abstand local (mm, 0..length) vom Anfang des Abschnitts."""
    cum, pts = seg["_cum"], seg["pts"]
    total = cum[-1] or 1e-9
    d = max(0.0, min(total, local * total / (seg["length"] or total)))
    lo, hi = 0, len(cum) - 1
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if cum[mid] <= d:
            lo = mid
        else:
            hi = mid
    span = (cum[hi] - cum[lo]) or 1e-9
    t = (d - cum[lo]) / span
    (x0, y0), (x1, y1) = pts[lo], pts[hi]
    return x0 + (x1 - x0) * t, y0 + (y1 - y0) * t


def ring_pixels(ring: dict, count: int, start: float, reverse: bool) -> list[tuple[float, float, float]]:
    """(x, y, s) fuer count Pixel auf einem Ring, ab start (Anteil des Umlaufs) in Laufrichtung."""
    loop = ring["loop"]
    s_start = (start % 1.0) * loop
    d = -1.0 if reverse else 1.0
    pieces = []                                   # (w0, w1, seg): Strecke in Laufkoordinate w = d*(s - s_start)
    for seg in ring["segments"]:
        a, length = seg["s0"], seg["length"]
        w0 = ((a - s_start) % loop) if d > 0 else ((s_start - (a + length)) % loop)
        if w0 + length <= loop + 1e-9:
            pieces.append((w0, w0 + length, seg))
        else:
            pieces.append((w0, loop, seg))
            pieces.append((0.0, w0 + length - loop, seg))
    pieces.sort(key=lambda p: p[0])
    lit = sum(w1 - w0 for w0, w1, _ in pieces)
    out = []
    if count <= 0 or lit <= 0:
        return out
    k, done = 0, 0.0
    for i in range(count):
        target = (i + 0.5) * lit / count
        while k < len(pieces) - 1 and done + (pieces[k][1] - pieces[k][0]) < target:
            done += pieces[k][1] - pieces[k][0]
            k += 1
        w0, _, seg = pieces[k]
        w = w0 + (target - done)
        s = (s_start + d * w) % loop
        local = (s - seg["s0"]) % loop
        x, y = _point_on_segment(seg, local)
        out.append((x, y, s))
    return out


class Layout:
    """Position und normierte Groessen jedes Pixels in Kettenreihenfolge (fuer Effekte und Oberflaeche).

    Je Pixel (Listen gleicher Laenge n):
      x, y, z   mm (x rechts, y oben, z Tiefe ab Vorderkante); None ohne Platz im Modell
      ring      Ring-Index nach Tiefe (0 = vorderster Ring), -1 ohne Platz
      u         Umlauf 0..1 ab rechts Mitte gegen den Uhrzeigersinn (auf allen Ringen gleich ausgerichtet)
      a         Winkel um die Rahmenmitte 0..1 (0 = rechts, 0.25 = oben)
      depth     0 (vorderster Ring) .. 1 (hinterster Ring)
      nx, ny    -1..1 ueber Breite und Hoehe des Rahmens
      strip, k  Streifen-Index und Pixel-Index im Streifen; f = k / Pixel im Streifen (0..1)
    """

    def __init__(self, sizes: list[int], layout=None):
        self.sizes = [max(0, int(s)) for s in sizes]
        self.config = normalize_layout(layout, self.sizes)
        self.model_name = self.config["model"]
        model = load_model(self.model_name)
        rings = sorted(model["rings"], key=lambda r: r["z"])
        by_id = {r["id"]: r for r in rings}
        order = {r["id"]: i for i, r in enumerate(rings)}
        z_lo, z_hi = rings[0]["z"], rings[-1]["z"]
        half_w = max(abs(p[0]) for r in rings for s in r["segments"] for p in s["pts"]) or 1.0
        half_h = max(abs(p[1]) for r in rings for s in r["segments"] for p in s["pts"]) or 1.0
        self.n = sum(self.sizes)
        self.x, self.y, self.z = [], [], []
        self.ring, self.u, self.a, self.depth, self.nx, self.ny = [], [], [], [], [], []
        self.strip, self.k, self.f = [], [], []
        for si, (size, entry) in enumerate(zip(self.sizes, self.config["strips"])):
            ring = by_id.get(entry["ring"])
            pts = ring_pixels(ring, size, entry["start"], entry["reverse"]) if ring else []
            for k in range(size):
                self.strip.append(si)
                self.k.append(k)
                self.f.append(k / max(1, size - 1) if size > 1 else 0.0)
                if pts:
                    x, y, s = pts[k]
                    self.x.append(x)
                    self.y.append(y)
                    self.z.append(ring["z"])
                    self.ring.append(order[ring["id"]])
                    self.u.append(s / ring["loop"])
                    self.a.append((math.atan2(y, x) / (2 * math.pi)) % 1.0)
                    self.depth.append((ring["z"] - z_lo) / (z_hi - z_lo) if z_hi > z_lo else 0.0)
                    self.nx.append(x / half_w)
                    self.ny.append(y / half_h)
                else:
                    # Streifen ohne Platz im Modell: entlang des Streifens verteilen, raeumlich neutral
                    self.x.append(None)
                    self.y.append(None)
                    self.z.append(None)
                    self.ring.append(-1)
                    self.u.append(self.f[-1])
                    self.a.append(self.f[-1])
                    self.depth.append(0.5)
                    self.nx.append(0.0)
                    self.ny.append(0.0)
        self.ring_count = len(rings)

    def pixels_json(self) -> list[list]:
        """Kompakt fuer die Oberflaeche: [x, y, z, strip, k] je Pixel (x/y/z None ohne Platz)."""
        r = lambda v: None if v is None else round(v, 1)
        return [[r(self.x[i]), r(self.y[i]), r(self.z[i]), self.strip[i], self.k[i]] for i in range(self.n)]
