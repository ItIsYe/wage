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
from leds.layout import Layout, available_models, normalize_layout, MODEL_DIR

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
    pi_led_strip_sizes: str = Field(default=DEFAULT_STRIP_SIZES)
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
    # Zuordnung Streifen -> Ring im Rahmen-Modell (siehe leds/layout.py)
    pi_led_layout: Optional[dict] = None
    # Muster und Farbe je Zustand (online, offline, run, power_save)
    led_states: Optional[dict[str, StateChoice]] = None

    @field_validator("pi_led_strip_sizes")
    @classmethod
    def validate_sizes(cls, value: str) -> str:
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
    keys = LED_KEYS + STATE_KEYS + ["pi_led_layout"]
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


@router.get("")
def get_led_config():
    state = _state_values()
    sizes_text = state.get("pi_led_strip_sizes") or DEFAULT_STRIP_SIZES
    result = {"pi_led_strip_sizes": sizes_text}
    for key, default in LED_DEFAULTS.items():
        if key != "pi_led_strip_sizes":
            result[key] = _as_int(state.get(key, default), default)
    try:
        sizes = _parse_sizes(sizes_text)
    except ValueError:
        sizes = _parse_sizes(DEFAULT_STRIP_SIZES)
    result["pi_led_layout"] = normalize_layout(state.get("pi_led_layout", ""), sizes)
    result["led_states"] = _states(state)
    return result


@router.post("")
def save_led_config(cfg: LedConfig):
    data = cfg.model_dump(exclude_none=True, exclude={"pi_led_layout", "led_states"})
    with db_cursor() as (_, cur):
        for key, value in data.items():
            _set(cur, key, str(value))
        if cfg.pi_led_layout is not None:
            layout = normalize_layout(cfg.pi_led_layout, _parse_sizes(cfg.pi_led_strip_sizes))
            _set(cur, "pi_led_layout", json.dumps(layout, separators=(",", ":")))
        for state, choice in (cfg.led_states or {}).items():
            _set(cur, led_effects.effect_key(state), choice.effect)
            _set(cur, led_effects.color_key(state), choice.color)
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
    return {"model": json.loads(_model_text(name)), "models": available_models(),
            "effects": led_effects.catalog(), "states": led_effects.states_catalog(),
            "games": GAME_PREVIEWS}


class LayoutRequest(BaseModel):
    pi_led_strip_sizes: str = Field(default=DEFAULT_STRIP_SIZES)
    pi_led_layout: Optional[dict] = None

    @field_validator("pi_led_strip_sizes")
    @classmethod
    def validate_sizes(cls, value: str) -> str:
        _parse_sizes(value)
        return value.replace(" ", "")


@lru_cache(maxsize=16)
def _layout(sizes_text: str, layout_json: str) -> Layout:
    return Layout(_parse_sizes(sizes_text), layout_json)


def _layout_for(req: LayoutRequest) -> Layout:
    if req.pi_led_layout is None:
        saved = _state_values().get("pi_led_layout", "")
        return _layout(req.pi_led_strip_sizes, saved)
    return _layout(req.pi_led_strip_sizes, json.dumps(req.pi_led_layout, sort_keys=True))


@router.post("/layout")
def layout_preview(req: LayoutRequest):
    """Pixelpositionen für eine (noch nicht gespeicherte) Zuordnung: [x, y, z, Streifen, Pixel] je Pixel."""
    lay = _layout_for(req)
    return {"config": lay.config, "pixels": lay.pixels_json()}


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
    test_strip: Optional[int] = None       # Testlicht-Muster statt Effekt (-1 = alle Streifen)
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
        if req.test_strip is not None:
            colors = led_effects.test_frame(lay, req.test_strip)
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


class TestRequest(BaseModel):
    strip: int = Field(default=-1, ge=-1, le=63)
    seconds: int = Field(default=30, ge=1, le=led_effects.TEST_MAX_SECONDS)


@router.post("/test")
def start_test(req: TestRequest):
    """Testlicht: erstes Pixel weiß, danach Verlauf in Laufrichtung (strip -1 = alle Streifen farbig)."""
    with db_cursor() as (_, cur):
        _set(cur, "led_test", json.dumps({"strip": req.strip, "until": time.time() + req.seconds}))
    return {"ok": True, "message": "Testlicht an"}


@router.delete("/test")
def stop_test():
    with db_cursor() as (_, cur):
        _set(cur, "led_test", "")
    return {"ok": True, "message": "Testlicht aus"}
