"""LED-Effekte im Spiele-Modus: frame() liefert die Farben aller Pixel fuer einen Zeitpunkt.

Reine Rechnung ohne Hardware (testbar); led_service.py setzt die Pixel. Lichtzustaende kommen vom Spieldienst
(app_state "games_light", siehe games/lights.py):
  lobby      lila-tuerkiser Verlauf, der langsam wandert
  game       ruhiges lila Atmen (z.B. waehrend der Auswertung)
  countdown  Balken ueber alle Streifen, der mit der Zeit kuerzer wird: gruen -> blau -> pink, am Ende blinkend
  flash      kurzer weisser Blitz bei Aufloesung/Ergebnis, danach wie "game"
  spin       schnelles Lauflicht, solange das Gluecksrad dreht
  scale      tuerkises Pulsieren: jemand muss an die Waage
  party      bunte Funken zum Endstand
  buzzer     Reaktions-Buzzer: pink pulsierend ("Achtung"), zum Startsignal schlagartig gruen
  night      Werwolf-Nacht: tiefblaues, langsames Atmen
  bomb       Heisse Kartoffel: Pulsieren blau -> pink, das immer schneller wird
  boom       Knall: weisses Aufblitzen, das pink nachglueht

Mit einem Layout (layout.py, Pixelpositionen aus dem Rahmen-Modell) laufen Lobby-Verlauf, Countdown,
Gluecksrad, Blitz und Knall raeumlich: rund um den Rahmen, von vorne nach hinten bzw. von der Mitte aus.
Ohne Layout (Tests, alte Aufrufer) wie bisher entlang der Pixelkette.
"""
from __future__ import annotations

import math

FLASH_SECONDS = 1.2
HURRY_SECONDS = 5.0


def _scale(c: tuple, f: float) -> tuple:
    f = max(0.0, min(1.0, f))
    return (int(c[0] * f), int(c[1] * f), int(c[2] * f))


def _mix(a: tuple, b: tuple, t: float) -> tuple:
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def _hash(i: int, k: int) -> float:
    x = (i * 374761393 + k * 668265263) & 0xFFFFFFFF
    x = (x ^ (x >> 13)) * 1274126177 & 0xFFFFFFFF
    return (x & 0xFFFF) / 0xFFFF


PURPLE, CYAN, WHITE = (140, 0, 255), (0, 190, 255), (255, 255, 255)
# Kupferfarbenes Gehaeuse: keine Rot-/Orange-/Gelbtoene, die gehen darauf unter (siehe leds/effects.py)
GREEN, BLUE, MAGENTA, VIOLET = (0, 220, 60), (0, 90, 255), (255, 0, 160), (110, 40, 255)


def _lobby(n: int, now: float) -> list[tuple]:
    out = []
    for i in range(n):
        t = (math.sin((i / max(n, 1)) * 2 * math.pi * 2 - now * 0.8) + 1) / 2
        out.append(_scale(_mix(PURPLE, CYAN, t), 0.7))
    return out


def _breathe(n: int, now: float, color: tuple, speed: float = 1.2, low: float = 0.25) -> list[tuple]:
    f = low + (1 - low) * (math.sin(now * speed) + 1) / 2
    return [_scale(color, f)] * n


def _countdown_color(now: float, light: dict) -> tuple[tuple, float]:
    """Farbe (gruen -> blau -> pink, die letzten Sekunden blinkend) und verbleibender Anteil 0..1."""
    duration = max(0.1, float(light.get("duration", 1)))
    left = max(0.0, float(light.get("end", now)) - now)
    frac = min(1.0, left / duration)
    if frac > 0.5:
        color = _mix(BLUE, GREEN, (frac - 0.5) * 2)
    else:
        color = _mix(MAGENTA, BLUE, frac * 2)
    if 0 < left <= HURRY_SECONDS and int(now * 4) % 2:
        color = _scale(color, 0.35)                       # die letzten Sekunden blinken
    return color, frac


def _countdown(n: int, now: float, light: dict) -> list[tuple]:
    color, frac = _countdown_color(now, light)
    lit = int(round(frac * n))
    dim = _scale(color, 0.06)
    return [color if i < lit else dim for i in range(n)]


SPIN_HEADS = 4
SPIN_DECEL = 15.0      # Lauflicht bremst wie ein Gluecksrad: Tempo ~ Restzeit, bei 5 s Drehzeit anfangs 150 Pixel/s
SPIN_TAIL = 24
SPIN_COLORS = (MAGENTA, CYAN, GREEN, VIOLET)


def _spin(n: int, now: float, until: float) -> list[tuple]:
    n = max(n, 1)
    left = max(0.0, until - now)
    head0 = -SPIN_DECEL * left * left
    out = [(0, 0, 0)] * n
    for h in range(SPIN_HEADS):
        head = int(head0 + h * n / SPIN_HEADS) % n
        color = SPIN_COLORS[h % len(SPIN_COLORS)]
        for d in range(min(SPIN_TAIL, n)):
            i = (head - d) % n
            c = _scale(color, 1 - d / SPIN_TAIL)
            if sum(c) > sum(out[i]):
                out[i] = c
    return out


def _party(n: int, now: float) -> list[tuple]:
    k = int(now * 10)
    out = []
    for i in range(n):
        r = _hash(i, k)
        if r > 0.86:
            h = _hash(i, k + 7)
            out.append((int(255 * h), int(255 * (1 - h)), int(255 * _hash(i, k + 13))))
        else:
            out.append((0, 0, 0))
    return out


GO_FLASH_SECONDS = 1.5


def _buzzer(n: int, now: float, go: float) -> list[tuple]:
    if now < go:
        return _breathe(n, now, MAGENTA, speed=5.0, low=0.2)
    if now - go < GO_FLASH_SECONDS:
        return [(0, 255, 40)] * n
    return [_scale((0, 255, 40), 0.35)] * n


def _bomb(n: int, now: float, start: float, end: float) -> list[tuple]:
    total = max(1.0, end - start)
    t = max(0.0, min(now - start, total))
    # Frequenz steigt von 1 Hz auf 6 Hz: Phase = Integral der Frequenz
    phase = 2 * math.pi * (t + 2.5 * t * t / total)
    level = 0.15 + 0.85 * (math.sin(phase) + 1) / 2
    color = _mix(BLUE, MAGENTA, t / total)
    return [_scale(color, level)] * n


def _boom(n: int, now: float, started: float | None) -> list[tuple]:
    age = 0.0 if started is None else now - started
    if age < 2.0:   # weisser Knall, der in Pink nachglueht
        return [_scale(_mix(MAGENTA, WHITE, max(0.0, 1 - age / 0.6)), 1 - age / 2.4)] * n
    return [_scale(MAGENTA, 0.12)] * n


# --- raeumliche Varianten (mit Layout) -----------------------------------------------------------------

def _lobby_spatial(L, now: float) -> list[tuple]:
    out = []
    for i in range(L.n):
        t = (math.sin(2 * math.pi * (2 * L.u[i] + 0.25 * L.depth[i]) - now * 0.8) + 1) / 2
        out.append(_scale(_mix(PURPLE, CYAN, t), 0.7))
    return out


def _countdown_spatial(L, now: float, light: dict) -> list[tuple]:
    """Countdown als Bogen, der auf allen Ringen von unten zur Mitte oben hin kuerzer wird."""
    color, frac = _countdown_color(now, light)
    dim = _scale(color, 0.06)
    out = []
    for i in range(L.n):
        if L.ring[i] < 0:
            pos = L.f[i]                                   # Streifen ohne Platz im Modell: entlang des Streifens
        else:
            pos = abs(((L.a[i] - 0.25 + 0.5) % 1.0) - 0.5) * 2   # 0 oben Mitte .. 1 unten Mitte
        out.append(color if frac > 0 and pos <= frac else dim)
    return out


SPIN_LAP_PIXELS = 80.0     # Umrechnung der Lauflicht-Geschwindigkeit (Pixel) auf eine Runde um den Rahmen


def _spin_spatial(L, now: float, until: float) -> list[tuple]:
    left = max(0.0, until - now)
    head0 = -SPIN_DECEL * left * left / SPIN_LAP_PIXELS
    tail = SPIN_TAIL / SPIN_LAP_PIXELS
    out = []
    for i in range(L.n):
        best = (0, 0, 0)
        for h in range(SPIN_HEADS):
            behind = (head0 + h / SPIN_HEADS - L.u[i] - 0.05 * L.depth[i]) % 1.0
            if behind < tail:
                c = _scale(SPIN_COLORS[h % len(SPIN_COLORS)], 1 - behind / tail)
                if sum(c) > sum(best):
                    best = c
        out.append(best)
    return out


def _flash_spatial(L, now: float, flash_started: float) -> list[tuple]:
    """Weisser Blitz, der von vorne nach hinten durch die Ringe laeuft."""
    out = []
    breathe = _breathe(1, now, PURPLE)[0]
    for i in range(L.n):
        age = now - flash_started - 0.25 * L.depth[i]
        if age < 0:
            out.append(breathe)
        elif age < FLASH_SECONDS:
            out.append(_scale(WHITE, 1 - age / FLASH_SECONDS))
        else:
            out.append(breathe)
    return out


def _boom_spatial(L, now: float, started: float | None) -> list[tuple]:
    """Knall von der Mitte nach aussen."""
    base = 0.0 if started is None else now - started
    out = []
    for i in range(L.n):
        age = base - 0.4 * math.hypot(L.nx[i], L.ny[i]) / math.sqrt(2)
        out.append(_boom(1, now, now - age)[0] if age >= 0 else _scale(MAGENTA, 0.12))
    return out


def frame(light: dict | None, n: int, now: float, flash_started: float | None = None, layout=None) -> list[tuple]:
    effect = (light or {}).get("effect", "lobby")
    if layout is not None and layout.n == n:
        if effect == "countdown":
            return _countdown_spatial(layout, now, light)
        if effect == "spin" and now < float(light.get("until", 0)):
            return _spin_spatial(layout, now, float(light["until"]))
        if effect == "flash" and flash_started is not None and now - flash_started < FLASH_SECONDS + 0.3:
            return _flash_spatial(layout, now, flash_started)
        if effect == "boom":
            return _boom_spatial(layout, now, flash_started)
        if effect not in ("night", "bomb", "buzzer", "scale", "spin", "party", "flash", "game", "off"):
            return _lobby_spatial(layout, now)
    if effect == "night":
        return _breathe(n, now, (10, 30, 160), speed=0.6, low=0.12)
    if effect == "bomb":
        return _bomb(n, now, float(light.get("start", now)), float(light.get("end", now + 30)))
    if effect == "boom":
        return _boom(n, now, flash_started)
    if effect == "buzzer":
        return _buzzer(n, now, float(light.get("go", 0)))
    if effect == "countdown":
        return _countdown(n, now, light)
    if effect == "spin" and now < float(light.get("until", 0)):
        return _spin(n, now, float(light["until"]))
    if effect in ("scale", "spin"):
        return _breathe(n, now, CYAN, speed=3.0, low=0.15)
    if effect == "party":
        return _party(n, now)
    if effect == "flash" and flash_started is not None and now - flash_started < FLASH_SECONDS:
        return [_scale(WHITE, 1 - (now - flash_started) / FLASH_SECONDS)] * n
    if effect in ("flash", "game"):
        return _breathe(n, now, PURPLE)
    if effect == "off":
        return [(0, 0, 0)] * n
    return _lobby(n, now)


def strip_frame(light: dict | None, sizes: list[int], now: float, flash_started: float | None = None,
                layout=None) -> list[tuple]:
    """Wie frame(), aber der Countdown-Balken laeuft auf jedem Streifen fuer sich (alle gleich lang).
    Mit Layout entscheidet frame() raeumlich."""
    if layout is not None and layout.n == sum(sizes):
        return layout.apply_mask(frame(light, sum(sizes), now, flash_started, layout))
    if (light or {}).get("effect") == "countdown" and len(sizes) > 1:
        out: list[tuple] = []
        for size in sizes:
            out.extend(_countdown(size, now, light))
        return out
    return frame(light, sum(sizes), now, flash_started)


def current_light(values: dict, now: float) -> dict | None:
    """Lichtzustand aus app_state-Werten; None ausserhalb des Spiele-Modus.

    Ein Zustand aus einer frueheren Spiele-Runde (vor pi_mode_since) zaehlt nicht: dann Lobby-Licht."""
    import json

    from common.mode import K_MODE_SINCE, MODE_GAMES, effective_mode
    from common.runtime import seconds_since

    if effective_mode(values) != MODE_GAMES:
        return None
    try:
        light = json.loads(values.get("games_light") or "{}")
    except ValueError:
        light = {}
    if not isinstance(light, dict) or not light.get("effect"):
        return {"effect": "lobby"}
    age = seconds_since(values.get(K_MODE_SINCE))
    if age is not None and float(light.get("at", 0)) < now - age - 2:
        return {"effect": "lobby"}
    return light


class GameLightState:
    """Merkt sich, wann ein Blitz begonnen hat (jeder neue "flash"-Schluessel blitzt einmal)."""

    def __init__(self):
        self.flash_key = None
        self.flash_started = None

    def frame(self, light: dict, sizes: list[int], now: float, layout=None) -> list[tuple]:
        if light.get("effect") in ("flash", "boom"):
            key = (light.get("key"), light.get("at"))
            if key != self.flash_key:
                self.flash_key, self.flash_started = key, now
        return strip_frame(light, sizes, now, self.flash_started, layout)


# --- Vorschau in der LED-Konfiguration ----------------------------------------------------------------

PREVIEWS = [
    {"id": "lobby", "name": "Lobby"},
    {"id": "countdown", "name": "Countdown"},
    {"id": "spin", "name": "Glücksrad"},
    {"id": "flash", "name": "Blitz (Auflösung)"},
    {"id": "boom", "name": "Knall"},
    {"id": "party", "name": "Party (Endstand)"},
]
PREVIEW_LOOP_SECONDS = 10.0


def preview_light(game: str, t: float) -> dict:
    """Lichtzustand wie ihn games/lights.py setzt, alle 10 s neu (Countdown, Gluecksrad, Blitz wiederholen sich)."""
    start = t - (t % PREVIEW_LOOP_SECONDS)
    if game == "countdown":
        return {"effect": "countdown", "end": start + PREVIEW_LOOP_SECONDS, "duration": PREVIEW_LOOP_SECONDS}
    if game == "spin":
        return {"effect": "spin", "until": start + 5.0}
    if game in ("flash", "boom"):
        return {"effect": game, "key": int(start), "at": start}
    return {"effect": game if game in {g["id"] for g in PREVIEWS} else "lobby"}
