"""Gemeinsamer Energiesparzustand fuer Bildschirm, LEDs und OLED.

Vorher entschied jeder Dienst selbst, mit eigener Schonzeit nach dem Start (Bildschirm 5 min, LEDs und OLED
2 min) und eigenen Ausnahmen (Debug-Modus galt nur fuer den Bildschirm). Dadurch war der Bildschirm noch an,
waehrend die LEDs schon den Sternenhimmel zeigten, oder umgekehrt.

Jetzt entscheidet der Bildschirm-Dienst (screen/screen_save.py) und legt das Ergebnis alle paar Sekunden in eine
Datei im Arbeitsspeicher (POWER_FILE). LEDs und OLED folgen ihr. Bedienung oder ein Lauf NACH Beginn des
Energiesparens weckt sie sofort, ohne auf den naechsten Durchlauf des Bildschirm-Dienstes zu warten. Laeuft der
Bildschirm-Dienst nicht (Datei fehlt oder ist alt), rechnen sie wie frueher selbst (idle_power_save).
"""
from __future__ import annotations

from common import ramfile
from common.runtime import parse_ts, seconds_since_latest

POWER_FILE = "wage-power.json"
FRESH_SECONDS = 35.0          # der Bildschirm-Dienst schreibt alle 10 s
ACTIVITY_KEYS = ("last_activity_at", "last_run_received_at")
DEFAULT_SAVE_AFTER_MINUTES = 1


def save_after_minutes(values: dict) -> int:
    try:
        return int(values.get("power_save_after_minutes", DEFAULT_SAVE_AFTER_MINUTES))
    except (TypeError, ValueError):
        return DEFAULT_SAVE_AFTER_MINUTES


def idle_seconds(values: dict) -> float | None:
    """Sekunden seit dem letzten Lauf oder der letzten Bedienung; None, wenn beides unbekannt ist."""
    return seconds_since_latest(*(values.get(k) for k in ACTIVITY_KEYS))


def idle_power_save(values: dict, fallback_idle: float | None = None) -> bool:
    """Eigene Entscheidung (ohne Bildschirm-Dienst): so lange ohne Lauf/Bedienung wie eingestellt?"""
    minutes = save_after_minutes(values)
    if minutes <= 0:
        return False
    idle = idle_seconds(values)
    if idle is None:
        idle = fallback_idle
    return idle is not None and idle / 60 >= minutes


def publish(power_save: bool, since: str = "", **extra) -> bool:
    """Vom Bildschirm-Dienst: aktueller Zustand (since = Beginn des Energiesparens, ISO-Zeit)."""
    return ramfile.write_json(POWER_FILE, {"power_save": bool(power_save), "since": since if power_save else "",
                                           **extra})


def shared_state() -> dict | None:
    return ramfile.read_json(POWER_FILE, FRESH_SECONDS)


def follow(values: dict, state: dict | None = None) -> bool | None:
    """Energiesparen laut Bildschirm-Dienst; None, wenn es keine frische Angabe gibt.

    values: app_state-Werte mit last_activity_at / last_run_received_at (fuer das sofortige Aufwachen)."""
    state = shared_state() if state is None else state
    if not state:
        return None
    if not state.get("power_save"):
        return False
    since = parse_ts(state.get("since"))
    if since is not None:
        for key in ACTIVITY_KEYS:
            t = parse_ts(values.get(key))
            if t is not None and t > since:
                return False        # inzwischen bedient oder ein Lauf: sofort wach
    return True
