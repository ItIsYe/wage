import json
import re
import time
from functools import lru_cache
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, field_validator

from common import ledlive
from leds import effects as led_effects
from leds import game_lights
from leds.layout import (MAX_PIXELS, MODEL_DIR, Layout, available_models, check_segments, model_segments,
                         segment_label, segments_from_strips)

from .database import db_cursor

router = APIRouter(prefix="/api/v1/config/leds", tags=["led-config"])

DEFAULT_STRIP_SIZES = "80,80,82,82"
MAX_TOTAL_PIXELS = 2000
_SIZES_RE = re.compile(r"^\d{1,4}(,\d{1,4})*$")
_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")

# Vorgaben wie in config_defaults.py (Regenbogen/Welle/Boot sind die Strip-Helligkeit des jeweiligen Musters)
LED_DEFAULTS = {
    "pi_led_strip_sizes": DEFAULT_STRIP_SIZES,
    "pi_led_brightness": "32",
    "led_brightness_rainbow": "80",
    "led_brightness_pulse_offline": "60",
    "led_brightness_wave": "120",
    "led_brightness_power_save": "12",
    "led_brightness_boot": "40",
    "led_brightness_error": "100",
    "led_brightness_games": "90",
    "pi_led_max_current_ma": "1200",
}
LED_KEYS = list(LED_DEFAULTS)
STATE_KEYS = [k for s in led_effects.STATES for k in (led_effects.effect_key(s), led_effects.color_key(s))]


def _parse_sizes(value: str) -> list[int]:
    value = (value or "").replace(" ", "")
    if not _SIZES_RE.match(value):
        raise ValueError("Streifengrößen als Zahlen mit Komma getrennt angeben, z.B. 80,80,82,82")
    sizes = [int(x) for x in value.split(",")]
    if any(x < 1 for x in sizes) or sum(sizes) > MAX_TOTAL_PIXELS:
        raise ValueError(f"Jeder Streifen braucht mindestens 1 Pixel, insgesamt höchstens {MAX_TOTAL_PIXELS}")
    return sizes


class StateChoice(BaseModel):
    effect: str
    color: str = "#ffffff"

    @field_validator("effect")
    @classmethod
    def known_effect(cls, value: str) -> str:
        if value not in led_effects.EFFECTS:
            raise ValueError("Unbekanntes Muster")
        return value

    @field_validator("color")
    @classmethod
    def hex_color(cls, value: str) -> str:
        if not _COLOR_RE.match(value):
            raise ValueError("Farbe als #rrggbb angeben")
        return value.lower()


class LedConfig(BaseModel):
    # Aelterer Stand (Pixel pro Streifen); nur noch Vorgabe fuer "Pixel gesamt" und die Umrechnung
    pi_led_strip_sizes: Optional[str] = None
    # Optional: fehlt der Wert, bleibt der gespeicherte Stand unverändert.
    pi_led_brightness: Optional[int] = Field(default=None, ge=0, le=255)
    led_brightness_rainbow: int = Field(ge=0, le=255)
    led_brightness_pulse_offline: int = Field(ge=0, le=255)
    led_brightness_wave: int = Field(ge=0, le=255)
    led_brightness_power_save: int = Field(ge=0, le=255)
    led_brightness_boot: int = Field(ge=0, le=255)
    led_brightness_error: int = Field(ge=0, le=255)
    led_brightness_games: Optional[int] = Field(default=None, ge=0, le=255)   # Spiele-Modus
    # Optional, damit ältere Seiten ohne dieses Feld weiter speichern können
    pi_led_max_current_ma: Optional[int] = Field(default=None, ge=0, le=10000)
    # Pixel gesamt in der Kette und Bereiche je Ring-Abschnitt (siehe leds/layout.py)
    pi_led_total: Optional[int] = Field(default=None, ge=1, le=MAX_PIXELS)
    pi_led_segments: Optional[dict] = None
    # Muster und Farbe je Zustand (online, offline, run, power_save)
    led_states: Optional[dict[str, StateChoice]] = None

    @field_validator("pi_led_strip_sizes")
    @classmethod
    def validate_sizes(cls, value):
        if value is None:
            return value
        _parse_sizes(value)
        return value.replace(" ", "")

    @field_validator("led_states")
    @classmethod
    def known_states(cls, value):
        if value is not None and any(k not in led_effects.STATES for k in value):
            raise ValueError("Unbekannter Zustand")
        return value


def _as_int(text, default: str) -> int:
    try:
        return int(text)
    except (TypeError, ValueError):
        return int(default)


def _state_values() -> dict:
    keys = LED_KEYS + STATE_KEYS + ["pi_led_layout", "pi_led_total", "pi_led_segments"]
    with db_cursor() as (_, cur):
        rows = cur.execute(f"SELECT key, value FROM app_state WHERE key IN ({','.join('?' * len(keys))})", keys).fetchall()
    return {r["key"]: r["value"] for r in rows}


def _set(cur, key: str, value: str) -> None:
    cur.execute("INSERT INTO app_state(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value))


def _states(values: dict) -> dict:
    out = {}
    for state in led_effects.STATES:
        effect, color = led_effects.state_choice(values, state)
        out[state] = {"effect": effect, "color": "#%02x%02x%02x" % color}
    return out


def _saved_sizes(state: dict) -> list[int]:
    try:
        return _parse_sizes(state.get("pi_led_strip_sizes") or DEFAULT_STRIP_SIZES)
    except ValueError:
        return _parse_sizes(DEFAULT_STRIP_SIZES)


def _saved_total(state: dict) -> int:
    try:
        total = int(state.get("pi_led_total", ""))
        if 1 <= total <= MAX_PIXELS:
            return total
    except (TypeError, ValueError):
        pass
    return sum(_saved_sizes(state))


def _saved_segments(state: dict):
    """Gespeicherte Bereiche je Abschnitt; ohne sie die umgerechnete aeltere Zuordnung je Streifen."""
    raw = state.get("pi_led_segments") or ""
    return raw if raw.strip() else segments_from_strips(_saved_sizes(state), state.get("pi_led_layout", ""))


@router.get("")
def get_led_config():
    state = _state_values()
    result = {"pi_led_strip_sizes": state.get("pi_led_strip_sizes") or DEFAULT_STRIP_SIZES}
    for key, default in LED_DEFAULTS.items():
        if key != "pi_led_strip_sizes":
            result[key] = _as_int(state.get(key, default), default)
    total = _saved_total(state)
    result["pi_led_total"] = total
    result["pi_led_segments"] = check_segments(_saved_segments(state), total)[0]
    result["led_states"] = _states(state)
    return result


@router.post("")
def save_led_config(cfg: LedConfig):
    state = _state_values()
    total = cfg.pi_led_total or _saved_total(state)
    segments = None
    if cfg.pi_led_segments is not None:
        segments, errors = check_segments(cfg.pi_led_segments, total)
        if errors:
            raise HTTPException(422, "; ".join(errors))
    elif cfg.pi_led_total is not None:
        # nur die Gesamtzahl geaendert: gespeicherte Bereiche muessen weiter hineinpassen
        errors = check_segments(_saved_segments(state), total)[1]
        if errors:
            raise HTTPException(422, "; ".join(errors))
    data = cfg.model_dump(exclude_none=True, exclude={"pi_led_segments", "led_states"})
    with db_cursor() as (_, cur):
        for key, value in data.items():
            _set(cur, key, str(value))
        if segments is not None:
            _set(cur, "pi_led_segments", json.dumps(segments, separators=(",", ":")))
        for state_id, choice in (cfg.led_states or {}).items():
            _set(cur, led_effects.effect_key(state_id), choice.effect)
            _set(cur, led_effects.color_key(state_id), choice.color)
    return {"ok": True, "message": "LED-Konfiguration gespeichert. Wird innerhalb weniger Sekunden übernommen."}


# --- Rahmen-Modell, Pixelpositionen, Vorschau --------------------------------------------------------

@lru_cache(maxsize=4)
def _model_text(name: str) -> str:
    return (MODEL_DIR / f"{name}.json").read_text(encoding="utf-8")


@router.get("/model")
def get_model(name: str = "v42"):
    """Rahmen-Modell (Umrisse, LED-Abschnitte) plus Liste der Muster und Zustände für die Oberfläche."""
    if name not in available_models():
        raise HTTPException(404, "Modell nicht gefunden")
    segments = [{**spec, "label": segment_label(spec)} for spec in model_segments(name)]
    return {"model": json.loads(_model_text(name)), "models": available_models(), "segments": segments,
            "effects": led_effects.catalog(), "states": led_effects.states_catalog(),
            "games": GAME_PREVIEWS}


class LayoutRequest(BaseModel):
    # fehlt ein Wert, gilt der gespeicherte Stand
    pi_led_total: Optional[int] = Field(default=None, ge=1, le=MAX_PIXELS)
    pi_led_segments: Optional[dict] = None


@lru_cache(maxsize=16)
def _layout(total: int, segments_json: str) -> Layout:
    return Layout(total, segments_json)


def _layout_for(req: LayoutRequest) -> Layout:
    state = _state_values() if req.pi_led_total is None or req.pi_led_segments is None else {}
    total = req.pi_led_total or _saved_total(state)
    segments = req.pi_led_segments if req.pi_led_segments is not None else _saved_segments(state)
    return _layout(total, segments if isinstance(segments, str) else json.dumps(segments, sort_keys=True))


@router.post("/layout")
def layout_preview(req: LayoutRequest):
    """Pixelpositionen fuer eine (noch nicht gespeicherte) Zuordnung: [x, y, z, Abschnitt, Pixel] je Pixel.
    Fehler (Ueberschneidung, ausserhalb der Kette) kommen als Liste mit, die Vorschau laeuft trotzdem."""
    lay = _layout_for(req)
    return {"config": lay.config, "errors": lay.errors, "free": lay.free, "pixels": lay.pixels_json()}


# Spiele-Lichter zur Vorschau: Lichtzustand relativ zum Vorschau-Start (wie games/lights.py sie setzt)
GAME_PREVIEWS = [
    {"id": "lobby", "name": "Lobby"},
    {"id": "countdown", "name": "Countdown"},
    {"id": "spin", "name": "Glücksrad"},
    {"id": "flash", "name": "Blitz (Auflösung)"},
    {"id": "boom", "name": "Knall"},
    {"id": "party", "name": "Party (Endstand)"},
]


def _game_light(game: str, t0: float) -> dict:
    loop = 10.0
    start = t0 - (t0 % loop)
    if game == "countdown":
        return {"effect": "countdown", "end": start + loop, "duration": loop}
    if game == "spin":
        return {"effect": "spin", "until": start + 5.0}
    if game in ("flash", "boom"):
        return {"effect": game, "key": int(start), "at": start}
    return {"effect": game if game in {g["id"] for g in GAME_PREVIEWS} else "lobby"}


class PreviewRequest(LayoutRequest):
    effect: Optional[str] = None
    color: str = "#ffffff"
    test: Optional[dict] = None            # Testlicht-Muster statt Effekt ({"segment": i} oder {"pixel": n})
    game: Optional[str] = None             # Spiele-Licht statt Effekt
    t0: float = 0.0
    frames: int = Field(default=10, ge=1, le=30)
    fps: float = Field(default=10.0, gt=0, le=20)


@router.post("/preview")
def effect_preview(req: PreviewRequest):
    """Einige Bilder eines Musters ab t0 (für die Vorschau im 3D-Modell), je Bild ein Hex-String RRGGBB..."""
    lay = _layout_for(req)
    color = led_effects.parse_color(req.color)
    frames = []
    light = _game_light(req.game, req.t0) if req.game else None
    for i in range(req.frames):
        t = req.t0 + i / req.fps
        if req.test is not None:
            colors = led_effects.test_frame(lay, _test_spec(req.test.get("segment", -1), req.test.get("pixel"), req.test.get("ranges")))
        elif light is not None:
            colors = game_lights.strip_frame(light, lay.sizes, t, light.get("at"), lay)
        else:
            if req.effect not in led_effects.EFFECTS:
                raise HTTPException(422, "Unbekanntes Muster")
            colors = led_effects.render(req.effect, lay, t, color)
        frames.append("".join(f"{r:02x}{g:02x}{b:02x}" for r, g, b in colors))
    return {"fps": req.fps, "t0": req.t0, "frames": frames}


@router.get("/live")
def live_frame():
    """Was die LEDs gerade zeigen (vom LED-Dienst, solange die Seite fragt)."""
    ledlive.request_live()
    data = ledlive.read_frame()
    if not data:
        return {"ok": False}
    return {"ok": True, "rgb": data.get("rgb", ""), "brightness": data.get("brightness", 0),
            "status": data.get("status", ""), "age": round(time.time() - float(data.get("at", 0)), 2)}


def _test_spec(segment=-1, pixel=None, ranges=None) -> dict:
    try:
        if ranges is not None:
            parsed = led_effects.parse_ranges(ranges)
            if any(b > MAX_PIXELS for _, b, _ in parsed):
                raise ValueError
            return {"ranges": parsed}
        return {"pixel": int(pixel)} if pixel is not None else {"segment": int(segment)}
    except (TypeError, ValueError):
        raise HTTPException(422, "Testlicht: Bereiche als [von, bis, Farbe] (von ≤ bis), Abschnitt bzw. Pixel als Zahl")


class TestRequest(BaseModel):
    segment: int = Field(default=-1, ge=-1, le=63)                 # -1 = alle Abschnitte
    pixel: Optional[int] = Field(default=None, ge=1, le=MAX_PIXELS)  # Pixel suchen (1 = erstes Pixel)
    ranges: Optional[list] = None                                  # genau diese Bereiche: [[von, bis, Farbe], ...]
    seconds: int = Field(default=30, ge=1, le=led_effects.TEST_MAX_SECONDS)


@router.post("/test")
def start_test(req: TestRequest):
    """Testlicht: eingetragene Bereiche (Pixel "von" weiß, Rest in der Farbe des Abschnitts), Abschnitte der
    gespeicherten Zuordnung oder ein Pixel suchen."""
    spec = _test_spec(req.segment, req.pixel, req.ranges)
    with db_cursor() as (_, cur):
        _set(cur, "led_test", json.dumps({**spec, "until": time.time() + req.seconds}))
    return {"ok": True, "message": "Testlicht an"}


@router.delete("/test")
def stop_test():
    with db_cursor() as (_, cur):
        _set(cur, "led_test", "")
    return {"ok": True, "message": "Testlicht aus"}
