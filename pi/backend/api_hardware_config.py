import json
import re
from pathlib import Path
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field

from common import inputdev

from .database import db_cursor, utc_now_iso

router = APIRouter(prefix="/api/v1/config/hardware", tags=["hardware-config"])
screen_router = APIRouter(prefix="/api/v1/screen", tags=["screen"])

_KEYS = ("pi_oled_rotation", "pi_oled_driver", "power_save_after_minutes", "auto_shutdown_after_minutes",
         "screen_off_mode", "screen_ddc_dim")
_SCREEN_INPUT_KEY = "screen_input"   # vom Bildschirm-Dienst: erkannte Eingabegeraete, letzte Bedienung


class HardwareConfig(BaseModel):
    # LED-Streifen und -Helligkeit werden ausschließlich über /api/v1/config/leds gepflegt.
    # Früher schrieben beide Seiten dieselben Werte mit unterschiedlichen Vorgaben und überschrieben sich.
    pi_oled_rotation: int = Field(ge=0, le=3)
    # Der Typ laesst sich nicht automatisch erkennen (die SSD1306-Initialisierung klappt auch bei einem SH1106).
    pi_oled_driver: Literal["ssd1306", "sh1106"] = "ssd1306"
    power_save_after_minutes: int = Field(ge=0, le=1440)
    auto_shutdown_after_minutes: int = Field(default=10, ge=0, le=1440)  # 0 = aus
    # HDMI-Monitor im Energiesparmodus: "black" = Schwarzbild (Monitor und Touch bleiben an), "off" = Monitor aus
    screen_off_mode: Literal["black", "off"] = "black"
    # beim Schwarzbild zusaetzlich die Monitor-Helligkeit per DDC/CI auf 0 (falls der Monitor das kann)
    screen_ddc_dim: bool = True


def _int(state: dict, key: str, default: int) -> int:
    try:
        return int(state.get(key, default))
    except (TypeError, ValueError):
        return default


def _read_hardware_config() -> dict:
    with db_cursor() as (_, cur):
        keys = _KEYS + (_SCREEN_INPUT_KEY,)
        rows = cur.execute(f"SELECT key, value FROM app_state WHERE key IN ({','.join('?' * len(keys))})", keys).fetchall()
    state = {r["key"]: r["value"] for r in rows}
    try:
        screen_input = json.loads(state.get(_SCREEN_INPUT_KEY) or "null")
    except ValueError:
        screen_input = None
    return {
        "pi_oled_rotation": _int(state, "pi_oled_rotation", 0),
        "pi_oled_driver": state.get("pi_oled_driver") if state.get("pi_oled_driver") in ("ssd1306", "sh1106") else "ssd1306",
        "power_save_after_minutes": _int(state, "power_save_after_minutes", 1),
        "auto_shutdown_after_minutes": _int(state, "auto_shutdown_after_minutes", 10),
        "screen_off_mode": state.get("screen_off_mode") if state.get("screen_off_mode") in ("black", "off") else "black",
        "screen_ddc_dim": state.get("screen_ddc_dim", "1") != "0",
        "screen_input": screen_input if isinstance(screen_input, dict) else None,
    }


@router.get("")
def get_hardware_config():
    return _read_hardware_config()


@router.post("")
def save_hardware_config(cfg: HardwareConfig):
    with db_cursor() as (_, cur):
        for key, value in cfg.model_dump().items():
            if isinstance(value, bool):
                value = "1" if value else "0"
            cur.execute(
                "INSERT INTO app_state(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, str(value)),
            )
    return {"ok": True, "message": "Hardware-Konfiguration gespeichert. OLED-Drehung und -Typ wirken nach dem Neustart des OLED-Dienstes (erfolgt automatisch)."}


def _mark_activity() -> None:
    with db_cursor() as (_, cur):
        cur.execute("INSERT INTO app_state(key,value) VALUES('last_activity_at',?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (utc_now_iso(),))


@screen_router.post("/wake")
def wake_screen():
    """Beruehrung auf dem Schwarzbild im Kiosk: als Bedienung vermerken. Damit gilt das Schwarzbild sofort als
    beendet (siehe api_mode.screen_blank), der Bildschirm-Dienst schaltet beim naechsten Durchlauf mit."""
    _mark_activity()
    return {"ok": True}


@screen_router.post("/activity")
def screen_activity():
    """Bedienung am Pi-Bildschirm (der Kiosk meldet Beruehrungen hoechstens alle 20 s). Haelt den Bildschirm an,
    auch wenn der Bildschirm-Dienst das Touch-Geraet selbst nicht erkennt."""
    _mark_activity()
    return {"ok": True}


PROC_INPUT = Path("/proc/bus/input/devices")
BOOT_CONFIGS = (Path("/boot/firmware/config.txt"), Path("/boot/config.txt"))
_DISPLAY_LINE = re.compile(r"dsi|touch|ft5|lcd|backlight|display|vc4|hdmi", re.I)


@screen_router.get("/diagnostics")
def screen_diagnostics():
    """Eingabegeraete laut Kernel (/proc/bus/input/devices, ohne Sonderrechte lesbar) mit Einordnung, was der
    Bildschirm-Dienst davon beobachtet, und Bildschirm-Zeilen der Boot-Konfiguration - zur Fehlersuche ohne SSH."""
    try:
        raw = PROC_INPUT.read_text()
    except OSError:
        raw = ""
    boot: list[str] = []
    for path in BOOT_CONFIGS:
        try:
            lines = path.read_text().splitlines()
        except OSError:
            continue
        boot = [line.strip() for line in lines if _DISPLAY_LINE.search(line) and not line.strip().startswith("#")]
        break
    with db_cursor() as (_, cur):
        row = cur.execute("SELECT value FROM app_state WHERE key=?", (_SCREEN_INPUT_KEY,)).fetchone()
    try:
        screen_input = json.loads(row["value"]) if row else None
    except ValueError:
        screen_input = None
    return {"devices": inputdev.parse_proc_devices(raw) if raw else [], "raw": raw, "boot_config": boot,
            "screen_input": screen_input if isinstance(screen_input, dict) else None}
