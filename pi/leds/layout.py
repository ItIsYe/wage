"""Wo sitzt welches Pixel? Pixelpositionen aus dem 3D-Modell des LED-Rahmens.

Das Modell (leds/models/<name>.json, erzeugt mit tools/step_to_led_model.py) beschreibt je Ring die
Mittellinie der LED-Streifen in Abschnitten (COB_<ring>_<abschnitt>), mit Luecken dazwischen. Jeder Ring hat
einen Umlauf s = 0 .. loop (mm): s = 0 liegt rechts auf halber Hoehe, s waechst gegen den Uhrzeigersinn
(von vorne gesehen). Die Punkte eines Abschnitts laufen ebenfalls gegen den Uhrzeigersinn.

Zuordnung (app_state "pi_led_segments", JSON) - Pixelnummern zaehlen durchgehend ueber die ganze Kette (1 = erstes
Pixel am Pi), je Abschnitt ein Bereich:
    {"model": "v42", "segments": [
        {"name": "COB_1_1", "from": 1, "to": 80, "reverse": false, "start": 0.0},
        {"name": "COB_2_1", "from": 81, "to": 110, "reverse": true}, ...]}
  from/to   erstes und letztes Pixel des Abschnitts (beide einschliesslich); fehlt eins, ist der Abschnitt frei
  reverse   false: Pixel "from" am Anfang des Abschnitts, weiter gegen den Uhrzeigersinn; true: umgekehrt
  start     nur bei geschlossenen Ringen: wo Pixel "from" sitzt, als Anteil des Umlaufs (0..1)
Pixel ohne Bereich bleiben dunkel. Die Gesamtzahl der Pixel steht in "pi_led_total".

Ohne gespeicherte Bereiche gilt default_segments(); aeltere Stande ("pi_led_strip_sizes" + "pi_led_layout" mit
Ring/Start/Richtung je Streifen) werden umgerechnet (segments_from_strips). Siehe initial_segments().

Reine Rechnung ohne Hardware und ohne numpy (laeuft im LED-Dienst, im Backend und in den Tests).
"""
from __future__ import annotations

import json
import math
from functools import lru_cache
from pathlib import Path

MODEL_DIR = Path(__file__).resolve().parent / "models"
DEFAULT_MODEL = "v42"
MAX_PIXELS = 2000


@lru_cache(maxsize=4)
def load_model(name: str = DEFAULT_MODEL) -> dict:
    path = MODEL_DIR / f"{name}.json"
    if "/" in name or "\\" in name or not path.is_file():
        raise FileNotFoundError(f"LED-Modell {name!r} nicht gefunden")
    model = json.loads(path.read_text(encoding="utf-8"))
    for ring in model["rings"]:
        for seg in ring["segments"]:
            cum = [0.0]
            pts = seg["pts"]
            for i in range(1, len(pts)):
                cum.append(cum[-1] + math.dist(pts[i - 1], pts[i]))
            seg["_cum"] = cum
            seg["_closed"] = seg["length"] >= ring["loop"] - 0.01
    return model


def available_models() -> list[str]:
    return sorted(p.stem for p in MODEL_DIR.glob("*.json"))


def _side(seg: dict) -> str:
    """Lage eines Abschnitts von vorne gesehen (fuer die Anzeige)."""
    x, y = seg["pts"][len(seg["pts"]) // 2]
    a = math.degrees(math.atan2(y, x)) % 360
    return ("rechts", "oben", "links", "unten")[int(((a + 45) % 360) // 90)]


def model_segments(model_name: str = DEFAULT_MODEL) -> list[dict]:
    """Alle Abschnitte des Modells in fester Reihenfolge (Ring vorne -> hinten, dann Abschnittsnummer).

    Je Abschnitt: name, ring (ID), ring_index (0 = vorne), number (Abschnittsnummer aus dem CAD-Namen),
    side (oben/unten/links/rechts), closed (ganzer Ring), length (mm), ring_count/segment_count fuer die Anzeige."""
    model = load_model(model_name)
    rings = sorted(model["rings"], key=lambda r: r["z"])
    out = []
    for ri, ring in enumerate(rings):
        segs = sorted(ring["segments"], key=lambda s: _seg_number(s["name"]))
        for seg in segs:
            out.append({"name": seg["name"], "ring": ring["id"], "ring_index": ri, "number": _seg_number(seg["name"]),
                        "side": "ganzer Ring" if seg["_closed"] else _side(seg), "closed": seg["_closed"],
                        "length": seg["length"], "ring_count": len(rings), "segment_count": len(segs)})
    return out


def _seg_number(name: str) -> int:
    try:
        return int(name.rsplit("_", 1)[1])
    except (IndexError, ValueError):
        return 0


def _find_segment(model: dict, name: str):
    for ring in model["rings"]:
        for seg in ring["segments"]:
            if seg["name"] == name:
                return ring, seg
    return None, None


# --- Zuordnung pruefen und vorbelegen -------------------------------------------------------------

def _int_or_none(value):
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def check_segments(raw, total: int) -> tuple[dict, list[str]]:
    """Zuordnung pruefen: (bereinigte Zuordnung, Fehlerliste).

    Bereinigt heisst: alle Abschnitte des Modells in fester Reihenfolge; ungueltige oder ueberlappende Bereiche
    werden frei gelassen (der LED-Dienst laeuft weiter), die Fehlerliste nennt sie (die API lehnt dann ab)."""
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
    given = {}
    for entry in raw.get("segments") if isinstance(raw.get("segments"), list) else []:
        if isinstance(entry, dict) and isinstance(entry.get("name"), str):
            given[entry["name"]] = entry
    errors = []
    known = {s["name"] for s in model_segments(model_name)}
    for name in given:
        if name not in known:
            errors.append(f"Unbekannter Abschnitt {name}")
    segments, taken = [], []
    for spec in model_segments(model_name):
        entry = given.get(spec["name"], {})
        label = segment_label(spec)
        a, b = _int_or_none(entry.get("from")), _int_or_none(entry.get("to"))
        try:
            start = float(entry.get("start", 0.0)) % 1.0
        except (TypeError, ValueError):
            start = 0.0
        item = {"name": spec["name"], "from": None, "to": None, "reverse": bool(entry.get("reverse", False))}
        if spec["closed"]:
            item["start"] = round(start, 4)
        if (a is None) != (b is None):
            errors.append(f"{label}: von und bis angeben (oder beide leer lassen)")
        elif a is not None:
            if a < 1 or b < 1 or a > total or b > total:
                errors.append(f"{label}: Pixel {a}–{b} liegt außerhalb von 1–{total}")
            elif a > b:
                errors.append(f"{label}: „von“ ({a}) ist größer als „bis“ ({b}) – die Richtung stellt der Knopf ein")
            else:
                clash = next((t for t in taken if a <= t[1] and t[0] <= b), None)
                if clash:
                    errors.append(f"{label}: Pixel {max(a, clash[0])}–{min(b, clash[1])} sind schon {clash[2]} zugeordnet")
                else:
                    item["from"], item["to"] = a, b
                    taken.append((a, b, label))
        segments.append(item)
    return {"model": model_name, "segments": segments}, errors


def segment_label(spec: dict) -> str:
    ring = f"Ring {spec['ring']}"
    if spec.get("segment_count", 1) <= 1:
        return ring
    return f"{ring} · Abschnitt {spec['number']}"


def default_segments(sizes: list[int], model_name: str = DEFAULT_MODEL) -> dict:
    """Vorgabe ohne gespeicherte Zuordnung: Pixel pro Streifen = Pixel pro Ring (vorne -> hinten), auf die
    Abschnitte eines Rings nach Laenge verteilt. Reihenfolge der Kette: Ring 1, Ring 2 Abschnitt 1..n, ...;
    Laufrichtung im Uhrzeigersinn, damit die Abschnitte eines Rings ohne Sprung aneinander anschliessen."""
    specs = model_segments(model_name)
    rings = []
    for spec in specs:
        if not rings or rings[-1][0] != spec["ring"]:
            rings.append((spec["ring"], []))
        rings[-1][1].append(spec)
    out, nxt = [], 1
    for (ring_id, segs), size in zip(rings, sizes):
        total_len = sum(s["length"] for s in segs) or 1.0
        done, acc = 0, 0.0
        for k, spec in enumerate(segs):
            acc += spec["length"]
            count = size - done if k == len(segs) - 1 else int(round(size * acc / total_len)) - done
            item = {"name": spec["name"], "from": nxt if count > 0 else None,
                    "to": nxt + count - 1 if count > 0 else None, "reverse": True}
            if spec["closed"]:
                item["start"] = 0.0
            out.append(item)
            done += count
            nxt += max(0, count)
    return {"model": model_name, "segments": out}


def initial_segments(sizes: list[int], saved_segments="", saved_strips="") -> object:
    """Zuordnung, die gilt: gespeicherte Bereiche, sonst eine aeltere Zuordnung je Streifen umgerechnet,
    sonst die Vorgabe."""
    if isinstance(saved_segments, str) and saved_segments.strip():
        return saved_segments
    if isinstance(saved_strips, str) and saved_strips.strip():
        return segments_from_strips(sizes, saved_strips)
    return default_segments(sizes)


def segments_from_strips(sizes: list[int], strips_layout=None) -> dict:
    """Aeltere Zuordnung je Streifen (Ring, Start, Richtung; Pixel gleichmaessig ueber die beleuchtete Strecke)
    in Bereiche je Abschnitt umrechnen. Ohne gespeicherte Zuordnung: Streifen 1 = vorderer Ring usw."""
    cfg = normalize_layout(strips_layout, sizes)
    model = load_model(cfg["model"])
    by_id = {r["id"]: r for r in model["rings"]}
    out = {}
    offset = 0
    for size, entry in zip(sizes, cfg["strips"]):
        ring = by_id.get(entry["ring"])
        if ring and size > 0:
            pts = ring_pixels(ring, size, entry["start"], entry["reverse"])
            runs: dict[str, list[int]] = {}
            for k, (_, _, s) in enumerate(pts):
                seg = next((g for g in ring["segments"] if (s - g["s0"]) % ring["loop"] <= g["length"] + 1e-6), None)
                if seg is not None:
                    runs.setdefault(seg["name"], []).append(k)
            for name, ks in runs.items():
                _, seg = _find_segment(model, name)
                # nur den laengsten zusammenhaengenden Teil uebernehmen (ein Abschnitt hat einen Bereich)
                parts = [[ks[0]]]
                for k in ks[1:]:
                    if k == parts[-1][-1] + 1:
                        parts[-1].append(k)
                    else:
                        parts.append([k])
                best = max(parts, key=len)
                item = {"name": name, "from": offset + best[0] + 1, "to": offset + best[-1] + 1,
                        "reverse": bool(entry["reverse"])}
                if seg["_closed"]:
                    item["start"] = entry["start"]
                out[name] = item
        offset += size
    return {"model": cfg["model"], "segments": list(out.values())}


# --- Aeltere Zuordnung je Streifen (nur noch fuer die Umrechnung) -----------------------------------

def default_layout(sizes: list[int], model_name: str = DEFAULT_MODEL) -> dict:
    model = load_model(model_name)
    ids = [r["id"] for r in sorted(model["rings"], key=lambda r: r["z"])]
    return {"model": model_name,
            "strips": [{"ring": ids[i] if i < len(ids) else "", "start": 0.0, "reverse": False}
                       for i in range(len(sizes))]}


def normalize_layout(raw, sizes: list[int]) -> dict:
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


def ring_pixels(ring: dict, count: int, start: float, reverse: bool) -> list[tuple[float, float, float]]:
    """(x, y, s) fuer count Pixel gleichmaessig ueber die beleuchtete Strecke eines Rings (aeltere Zuordnung)."""
    loop = ring["loop"]
    s_start = (start % 1.0) * loop
    d = -1.0 if reverse else 1.0
    pieces = []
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
        s = (s_start + d * (w0 + target - done)) % loop
        x, y = _point_on_segment(seg, (s - seg["s0"]) % loop)
        out.append((x, y, s))
    return out


def _point_on_segment(seg: dict, local: float) -> tuple[float, float]:
    """Punkt im Abstand local (mm, 0..length) vom Anfang des Abschnitts (Anfang = gegen den Uhrzeigersinn zuerst)."""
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


# --- Layout ----------------------------------------------------------------------------------------

class Layout:
    """Position und normierte Groessen jedes Pixels in Kettenreihenfolge (fuer Effekte und Oberflaeche).

    Je Pixel (Listen der Laenge n = Pixel gesamt):
      mapped    True, wenn das Pixel in einem Abschnitt liegt (sonst bleibt es dunkel)
      x, y, z   mm (x rechts, y oben, z Tiefe ab Vorderkante); None ohne Abschnitt
      ring      Ring-Index nach Tiefe (0 = vorderster Ring), -1 ohne Abschnitt
      u         Umlauf 0..1 ab rechts Mitte gegen den Uhrzeigersinn (auf allen Ringen gleich ausgerichtet)
      a         Winkel um die Rahmenmitte 0..1 (0 = rechts, 0.25 = oben)
      depth     0 (vorderster Ring) .. 1 (hinterster Ring)
      nx, ny    -1..1 ueber Breite und Hoehe des Rahmens
      seg, k, f Index des Abschnitts (in config["segments"], -1 ohne), Pixel im Abschnitt ab "from", k / (Anzahl - 1)
    """

    def __init__(self, total: int, segments=None):
        self.n = max(0, min(MAX_PIXELS, int(total)))
        self.config, self.errors = check_segments(segments, self.n)
        self.model_name = self.config["model"]
        model = load_model(self.model_name)
        rings = sorted(model["rings"], key=lambda r: r["z"])
        order = {r["id"]: i for i, r in enumerate(rings)}
        z_lo, z_hi = rings[0]["z"], rings[-1]["z"]
        half_w = max(abs(p[0]) for r in rings for s in r["segments"] for p in s["pts"]) or 1.0
        half_h = max(abs(p[1]) for r in rings for s in r["segments"] for p in s["pts"]) or 1.0
        n = self.n
        self.mapped = [False] * n
        self.x, self.y, self.z = [None] * n, [None] * n, [None] * n
        self.ring = [-1] * n
        self.u = [i / max(1, n - 1) for i in range(n)]
        self.a = list(self.u)
        self.depth, self.nx, self.ny = [0.5] * n, [0.0] * n, [0.0] * n
        self.seg, self.k, self.f = [-1] * n, [0] * n, [0.0] * n
        self.segment_specs = model_segments(self.model_name)
        for si, entry in enumerate(self.config["segments"]):
            if entry["from"] is None:
                continue
            ring, seg = _find_segment(model, entry["name"])
            count = entry["to"] - entry["from"] + 1
            for k in range(count):
                i = entry["from"] - 1 + k
                frac = (k + 0.5) / count
                if seg["_closed"]:
                    d = -1.0 if entry["reverse"] else 1.0
                    s = (entry.get("start", 0.0) * ring["loop"] + d * (k / count) * ring["loop"]) % ring["loop"]
                    local = (s - seg["s0"]) % ring["loop"]
                else:
                    local = (1 - frac if entry["reverse"] else frac) * seg["length"]
                    s = (seg["s0"] + local) % ring["loop"]
                x, y = _point_on_segment(seg, local)
                self.mapped[i] = True
                self.x[i], self.y[i], self.z[i] = x, y, ring["z"]
                self.ring[i] = order[ring["id"]]
                self.u[i] = s / ring["loop"]
                self.a[i] = (math.atan2(y, x) / (2 * math.pi)) % 1.0
                self.depth[i] = (ring["z"] - z_lo) / (z_hi - z_lo) if z_hi > z_lo else 0.0
                self.nx[i], self.ny[i] = x / half_w, y / half_h
                self.seg[i], self.k[i] = si, k
                self.f[i] = k / (count - 1) if count > 1 else 0.0
        self.ring_count = len(rings)
        self.sizes = [n]               # Kette als ein Stueck (fuer Aufrufer, die Streifengroessen erwarten)
        self.free = n - sum(self.mapped)

    def apply_mask(self, colors: list) -> list:
        """Pixel ohne Abschnitt dunkel schalten."""
        if self.free == 0:
            return colors
        return [c if i < self.n and self.mapped[i] else (0, 0, 0) for i, c in enumerate(colors)]

    def pixels_json(self) -> list[list]:
        """Kompakt fuer die Oberflaeche: [x, y, z, Abschnitt, k] je Pixel (x/y/z None ohne Abschnitt)."""
        r = lambda v: None if v is None else round(v, 1)
        return [[r(self.x[i]), r(self.y[i]), r(self.z[i]), self.seg[i], self.k[i]] for i in range(self.n)]
