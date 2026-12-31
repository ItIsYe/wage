"""LED-Muster, die wissen, wo jedes Pixel sitzt (siehe layout.py).

render(effect_id, layout, t, color) liefert die Farben aller Pixel in Kettenreihenfolge (Spitze 255);
die Helligkeit legt der LED-Dienst danach fest. Alle Muster sind reine Funktionen der Zeit t (Sekunden),
damit die Oberflaeche jede Stelle als Vorschau berechnen kann.

Die Muster benutzen die normierten Groessen des Layouts: u (Umlauf um den Rahmen), depth (vorne -> hinten),
nx/ny (Breite/Hoehe). Damit laufen z.B. Regenbogen und Lauflichter auf allen Ringen synchron rund um den
Rahmen, Wellen von vorne nach hinten oder ein Fuellstand von unten nach oben.
"""
from __future__ import annotations

import math

TAU = 2 * math.pi


def _hash(i: int, k: int) -> float:
    x = (i * 374761393 + k * 668265263 + 0x9E3779B9) & 0xFFFFFFFF
    x = (x ^ (x >> 13)) * 1274126177 & 0xFFFFFFFF
    x ^= x >> 16
    return (x & 0xFFFF) / 0xFFFF


def hsv(h: float, s: float = 1.0, v: float = 1.0) -> tuple:
    h = (h % 1.0) * 6.0
    i = int(h) % 6
    f = h - int(h)
    p, q, t = v * (1 - s), v * (1 - s * f), v * (1 - s * (1 - f))
    r, g, b = ((v, t, p), (q, v, p), (p, v, t), (p, q, v), (t, p, v), (v, p, q))[i]
    return (int(r * 255 + 0.5), int(g * 255 + 0.5), int(b * 255 + 0.5))


def scale(c: tuple, f: float) -> tuple:
    f = 0.0 if f < 0 else (1.0 if f > 1 else f)
    return (int(c[0] * f + 0.5), int(c[1] * f + 0.5), int(c[2] * f + 0.5))


def parse_color(text, default=(255, 255, 255)) -> tuple:
    """"#rrggbb" -> (r, g, b); Unlesbares -> default."""
    try:
        text = str(text).strip().lstrip("#")
        if len(text) != 6:
            return default
        return (int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16))
    except (TypeError, ValueError):
        return default


# --- Muster -----------------------------------------------------------------------------------------

def _rainbow(L, t, color):
    """Regenbogen rund um den Rahmen; die hinteren Ringe laufen leicht versetzt (Drall)."""
    return [hsv(L.u[i] + 0.06 * L.depth[i] - t / 20.0) for i in range(L.n)]


def _rainbow_depth(L, t, color):
    """Farben wandern von vorne nach hinten durch die Ringe."""
    return [hsv(0.55 * L.depth[i] + 0.04 * L.ny[i] - t / 8.0) for i in range(L.n)]


def _breathe(L, t, color):
    f = 0.11 + 0.89 * (math.sin(TAU * t / 12.0) + 1) / 2
    c = scale(color, f)
    return [c] * L.n


def _solid(L, t, color):
    return [tuple(color)] * L.n


def _wave(L, t, color):
    """Ein Lichtband laeuft rund um den Rahmen, die Ringe nacheinander (wie eine Spirale nach hinten)."""
    head = t / 2.5
    out = []
    for i in range(L.n):
        behind = (head - L.u[i] - 0.12 * L.depth[i]) % 1.0
        f = 1 - behind / 0.3
        out.append(scale(color, f * f) if f > 0 else (0, 0, 0))
    return out


def _depth_wave(L, t, color):
    """Lichtwellen laufen von vorne nach hinten."""
    out = []
    for i in range(L.n):
        f = (math.sin(TAU * (0.9 * L.depth[i] - t / 2.2)) + 1) / 2
        out.append(scale(color, 0.04 + 0.96 * f * f))
    return out


ORBIT_HEADS = 3


def _orbit(L, t, color):
    """Drei Lichtpunkte kreisen um den Rahmen, auf jedem Ring etwas spaeter."""
    out = []
    for i in range(L.n):
        best = 0.0
        for h in range(ORBIT_HEADS):
            behind = (t / 4.0 + h / ORBIT_HEADS - L.u[i] - 0.15 * L.depth[i]) % 1.0
            f = 1 - behind / 0.14
            if f > best:
                best = f
        out.append(scale(color, 0.04 + 0.96 * best * best))
    return out


def _level(L, t, color):
    """Fuellstand: Licht steigt von unten nach oben und sinkt wieder, die Oberflaeche leuchtet heller."""
    level = -1.15 + 2.3 * (math.sin(TAU * t / 7.0 - math.pi / 2) + 1) / 2
    out = []
    for i in range(L.n):
        below = level - L.ny[i]
        if below < 0:
            f = max(0.0, 1 + below / 0.12) * 0.6
        else:
            f = 0.35 + 0.65 * max(0.0, 1 - below / 0.35)
        out.append(scale(color, f))
    return out


def _scanner(L, t, color):
    """Ein heller Streifen wandert ueber die Breite hin und her."""
    pos = math.sin(TAU * t / 3.5)
    out = []
    for i in range(L.n):
        f = 1 - abs(L.nx[i] - pos) / 0.28
        out.append(scale(color, 0.03 + 0.97 * f * f) if f > 0 else scale(color, 0.03))
    return out


# Sternenhimmel wie an der Waage (wage-esp32, Standby-Twinkle von Ring 1): ein Stern = 3 Pixel, rund jeder zehnte
# Stern leuchtet, gedaempft in sanften Farben (Saettigung 180/255, Helligkeit 52..112 mit Gamma 2,8), geht ab und zu
# an oder aus und flimmert leicht (Waage: Helligkeit je 120-ms-Bild +-4); alles andere bleibt dunkel. Die Spitze
# ist auf 255 normiert - der Regler "Power-Save" legt die Helligkeit fest (ca. 23 entspricht der Waage mit ihren
# 90 % Standby-Helligkeit).
TWINKLE_GROUP = 3
TWINKLE_SHARE = 0.11
TWINKLE_SATURATION = 180 / 255
TWINKLE_VALUE_MIN, TWINKLE_VALUE_MAX = 52, 112
TWINKLE_JITTER = 4
TWINKLE_FRAME_SECONDS = 0.12
_TWINKLE_GAMMA = [(v / 255) ** 2.8 for v in range(256)]
_TWINKLE_NORM = 255 / _TWINKLE_GAMMA[TWINKLE_VALUE_MAX]


def _twinkle_on(star: int, cycle: int) -> bool:
    return _hash(star, cycle * 3 + 4) < TWINKLE_SHARE


def _twinkle(L, t, color):
    """Sternenhimmel: wenige Sterne leuchten gedaempft in sanften Farben, gehen ab und zu an oder aus und
    flimmern leicht (wie an der Waage)."""
    out = []
    lo, hi = TWINKLE_VALUE_MIN, TWINKLE_VALUE_MAX
    mid, swing = (lo + hi) / 2, (hi - lo) / 2 - TWINKLE_JITTER
    frame = int(t / TWINKLE_FRAME_SECONDS)
    gamma, norm = _TWINKLE_GAMMA, _TWINKLE_NORM
    stars = {}
    for i in range(L.n):
        seg = L.seg[i]
        if seg < 0:
            out.append((0, 0, 0))
            continue
        star = seg * 4096 + L.k[i] // TWINKLE_GROUP
        c = stars.get(star)
        if c is None:
            life = 6.0 + 12.0 * _hash(star, 1)              # so lange bleibt ein Stern an bzw. aus
            phase = t / life + _hash(star, 2)
            cycle = int(phase)
            if not _twinkle_on(star, cycle) or _twinkle_on(star, cycle - 1):
                c = (0, 0, 0)        # nach einem leuchtenden Abschnitt erst ein dunkler (sonst harter Farbwechsel)
            else:
                drift = (0.65 * math.sin(TAU * ((0.02 + 0.04 * _hash(star, 7)) * t + _hash(star, cycle * 3 + 6)))
                         + 0.35 * math.sin(TAU * ((0.05 + 0.07 * _hash(star, 8)) * t + _hash(star, 9))))
                jitter = TWINKLE_JITTER * (2 * _hash(star, frame * 5 + 11) - 1)
                v = min(hi, max(lo, int(mid + swing * drift + jitter + 0.5)))
                rgb = hsv(_hash(star, cycle * 3 + 5), TWINKLE_SATURATION, v / 255)
                c = tuple(min(255, int(gamma[x] * norm + 0.5)) for x in rgb)
            stars[star] = c
        out.append(c)
    return out


EFFECTS = {
    "rainbow": ("Regenbogen", "Farben laufen rund um den Rahmen", False, _rainbow),
    "rainbow_depth": ("Regenbogen-Tiefe", "Farben wandern von vorne nach hinten", False, _rainbow_depth),
    "breathe": ("Atmen", "Langsames Pulsieren in einer Farbe", True, _breathe),
    "solid": ("Dauerlicht", "Gleichmäßig in einer Farbe", True, _solid),
    "wave": ("Welle rundum", "Lichtband läuft um den Rahmen, Ring für Ring", True, _wave),
    "depth_wave": ("Tiefenwelle", "Wellen laufen von vorne nach hinten", True, _depth_wave),
    "orbit": ("Rundlauf", "Drei Lichtpunkte kreisen versetzt um den Rahmen", True, _orbit),
    "level": ("Füllstand", "Licht steigt von unten nach oben und sinkt wieder", True, _level),
    "scanner": ("Scanner", "Heller Streifen wandert links und rechts", True, _scanner),
    "twinkle": ("Sternenhimmel", "Wenige Sterne schimmern gedämpft in sanften Farben (wie an der Waage)", False, _twinkle),
    "off": ("Aus", "LEDs bleiben dunkel", False, lambda L, t, color: [(0, 0, 0)] * L.n),
}

# Zustaende, fuer die man das Muster in der LED-Konfiguration waehlen kann. Der Regler des Zustands
# (brightness_key) legt die Helligkeit des Streifens direkt fest ("strip"), die Farben laufen voll.
# Frueher wurden Offline und Power-Save zusaetzlich mit der globalen Helligkeit malgenommen ("scale"): mit den
# Vorgaben kam beim Sternenhimmel hoechstens 1/255 an, er war an den echten LEDs unsichtbar.
STATES = {
    "online": {"name": "Waage online", "effect": "rainbow", "color": "#00c8ff",
               "brightness_key": "led_brightness_rainbow", "brightness_default": 80, "brightness_mode": "strip"},
    "offline": {"name": "Waage offline", "effect": "breathe", "color": "#b400ff",
                "brightness_key": "led_brightness_pulse_offline", "brightness_default": 60, "brightness_mode": "strip"},
    "run": {"name": "Nach einem Lauf", "effect": "wave", "color": "#00ff00",
            "brightness_key": "led_brightness_wave", "brightness_default": 120, "brightness_mode": "strip"},
    "power_save": {"name": "Power-Save", "effect": "twinkle", "color": "#3040ff",
                   "brightness_key": "led_brightness_power_save", "brightness_default": 23, "brightness_mode": "strip"},
}
RUN_EFFECT_SECONDS = 5.0   # so lange zeigt "Nach einem Lauf" sein Muster

# Das Gehaeuse ist kupferfarben: Rot-, Orange- und Gelbtoene gehen darauf unter. Die festen Farben sind deshalb
# kuehle Toene (Offline lila statt gelb, Fehler pink statt rot, Spiel-Lichter in game_lights.py).
ERROR_COLOR = (255, 0, 110)
# Fruehere Vorgabefarben: wer sie nie geaendert hat, bekommt die neuen (backend/config_migration.py)
OLD_DEFAULT_COLORS = {"offline": ("#ffff00",)}


def effect_key(state: str) -> str:
    return f"led_effect_{state}"


def color_key(state: str) -> str:
    return f"led_color_{state}"


def state_choice(values: dict, state: str) -> tuple[str, tuple]:
    """Gewaehltes Muster und Farbe eines Zustands aus app_state-Werten (mit Vorgaben)."""
    spec = STATES[state]
    effect = values.get(effect_key(state)) or spec["effect"]
    if effect not in EFFECTS:
        effect = spec["effect"]
    return effect, parse_color(values.get(color_key(state)) or spec["color"], parse_color(spec["color"]))


def render(effect: str, layout, t: float, color=(255, 255, 255)) -> list[tuple]:
    """Farben aller Pixel; Pixel ohne Abschnitt bleiben dunkel."""
    fn = EFFECTS.get(effect, EFFECTS["rainbow"])[3]
    return layout.apply_mask(fn(layout, t, tuple(color)))


def catalog() -> list[dict]:
    return [{"id": k, "name": v[0], "description": v[1], "uses_color": v[2]} for k, v in EFFECTS.items()]


def states_catalog() -> list[dict]:
    return [{"id": k, "name": v["name"], "effect": v["effect"], "color": v["color"],
             "brightness_key": v["brightness_key"], "brightness_mode": v["brightness_mode"]} for k, v in STATES.items()]


# --- Testlicht (Zuordnung der Abschnitte pruefen) -----------------------------------------------------

TEST_COLORS = ((255, 0, 0), (0, 220, 0), (0, 80, 255), (255, 200, 0),
               (255, 0, 200), (0, 220, 220), (255, 110, 0), (180, 180, 180))
TEST_MAX_SECONDS = 120
FINDER_SPAN = 4      # Pixel suchen: so viele Nachbarn davor (rot) und danach (gruen)


def test_frame(layout, test: dict) -> list[tuple]:
    """Testlicht an den echten LEDs (zeigt bewusst auch Pixel ohne Abschnitt).

    {"ranges": [[von, bis, farbe], ...]}  genau diese Pixelnummern (1 = erstes, einschliesslich), unabhaengig
                     von der gespeicherten Zuordnung: Pixel "von" weiss, der Rest in TEST_COLORS[farbe], zum
                     Ende hin dunkler (so leuchtet, was gerade in der Oberflaeche eingetragen ist)
    {"segment": i}   Abschnitt i der Zuordnung: Pixel "von" weiss, danach Verlauf gruen -> blau
    {"segment": -1}  alle Abschnitte, jeder in seiner Farbe
    {"pixel": n}     Pixel suchen: Nummer n hell weiss, die Nachbarn davor rot, danach gruen"""
    n = layout.n
    out = [(0, 0, 0)] * n
    if "ranges" in test:
        for a, b, c in test["ranges"]:
            a, b = max(1, int(a)), min(n, int(b))
            color = TEST_COLORS[int(c) % len(TEST_COLORS)]
            for p in range(a, b + 1):
                f = (p - a) / (b - a) if b > a else 0.0
                out[p - 1] = (255, 255, 255) if p == a else scale(color, 1 - 0.7 * f)
        return out
    if "pixel" in test:
        p = int(test["pixel"]) - 1
        for d in range(-FINDER_SPAN, FINDER_SPAN + 1):
            i = p + d
            if 0 <= i < n:
                level = 1 - abs(d) / (FINDER_SPAN + 1)
                out[i] = (255, 255, 255) if d == 0 else scale((255, 0, 0) if d < 0 else (0, 255, 0), 0.6 * level)
        return out
    which = int(test.get("segment", -1))
    for i in range(n):
        s, k, f = layout.seg[i], layout.k[i], layout.f[i]
        if s < 0 or (which >= 0 and s != which):
            continue
        if k == 0:
            out[i] = (255, 255, 255)
        elif which >= 0:
            out[i] = scale((0, int(255 * (1 - f)), int(255 * f)), 1 - 0.75 * f)
        else:
            out[i] = scale(TEST_COLORS[s % len(TEST_COLORS)], 1 - 0.8 * f)
    return out


MAX_TEST_RANGES = 16


def parse_ranges(raw) -> list[list[int]]:
    """[[von, bis, farbe], ...] pruefen (von <= bis, hoechstens MAX_TEST_RANGES); wirft ValueError."""
    if not isinstance(raw, list) or len(raw) > MAX_TEST_RANGES:
        raise ValueError("Bereiche als Liste angeben")
    out = []
    for item in raw:
        if not isinstance(item, (list, tuple)) or len(item) != 3:
            raise ValueError("Bereich als [von, bis, farbe]")
        a, b, c = (int(v) for v in item)
        if a < 1 or b < a:
            raise ValueError("Bereich: von >= 1 und bis >= von")
        out.append([a, b, c])
    return out


def parse_preview(raw, game_ids=()) -> dict:
    """Muster-Vorschau der LED-Konfiguration pruefen (wirft ValueError):
    {"effect": id, "color": "#rrggbb"} oder {"game": id}, dazu "brightness" (0..255), "mode" ("strip" = Regler
    setzt die Streifen-Helligkeit, "scale" = Regler dimmt die Farben bei globaler Helligkeit "global"),
    optional "total" und "segments" (die gerade eingetragene Zuordnung, sonst gilt die gespeicherte)."""
    import json
    if not isinstance(raw, dict):
        raise ValueError("Angaben fehlen")
    out = {}
    if raw.get("game") is not None:
        if raw["game"] not in game_ids:
            raise ValueError("unbekanntes Spiele-Licht")
        out["game"] = raw["game"]
    else:
        if raw.get("effect") not in EFFECTS:
            raise ValueError("unbekanntes Muster")
        out["effect"] = raw["effect"]
        color = str(raw.get("color", "#ffffff"))
        if parse_color(color, None) is None:
            raise ValueError("Farbe als #rrggbb")
        out["color"] = color.lower()
    out["mode"] = "scale" if raw.get("mode") == "scale" else "strip"
    for key, default in (("brightness", 80), ("global", 32)):
        value = int(raw.get(key, default))
        if not 0 <= value <= 255:
            raise ValueError(f"{key} 0..255")
        out[key] = value
    if raw.get("total") is not None:
        total = int(raw["total"])
        if not 1 <= total <= 2000:
            raise ValueError("total 1..2000")
        out["total"] = total
    if raw.get("segments") is not None:
        if not isinstance(raw["segments"], dict):
            raise ValueError("segments als Objekt")
        out["segments"] = json.dumps(raw["segments"], sort_keys=True)
    return out


_test_cache: tuple = (None, None, 0.0)    # (Rohwert led_test, gelesenes Testlicht oder None, bis wann)


def _parse_test(raw) -> tuple:
    """led_test einmal lesen: (Testlicht ohne "until" oder None, until)."""
    import json
    try:
        test = json.loads(raw or "null")
    except ValueError:
        return None, 0.0
    if not isinstance(test, dict):
        return None, 0.0
    try:
        until = float(test.get("until", 0))
        if "pixel" in test:
            out = {"pixel": int(test["pixel"])}
        elif "ranges" in test:
            out = {"ranges": parse_ranges(test["ranges"])}
        elif "preview" in test:
            out = {"preview": test["preview"] if isinstance(test["preview"], dict) else {}}
        else:
            out = {"segment": int(test.get("segment", -1))}
    except (TypeError, ValueError):
        return None, 0.0
    return out, until


def active_test(values: dict, now: float):
    """Laufendes Testlicht aus app_state "led_test" ({"ranges": ...}, {"segment": i} oder {"pixel": n}, dazu
    "until") oder None. Der Wert wird nur neu gelesen, wenn er sich geaendert hat (der LED-Dienst fragt 25-mal pro
    Sekunde)."""
    global _test_cache
    raw = values.get("led_test")
    if raw != _test_cache[0]:
        _test_cache = (raw, *_parse_test(raw))
    _, out, until = _test_cache
    if out is None or now >= until or until - now > TEST_MAX_SECONDS + 5:
        return None
    return out
