"""Ton über die Lautsprecher des Pi-Bildschirms: Einstellungen (app_state), gemeinsam für Backend und Spieldienst.

Abgespielt wird im Kiosk-Browser am Pi (frontend/static/sounds.js, im Browser erzeugte kurze Töne, keine Dateien):
Spiele am Spielbildschirm, Waage (neuer Lauf) und System-Hinweise (Waage offline/wieder da, Fehler, Update).
"""
from __future__ import annotations

KEYS = ("sound_enabled", "sound_volume", "sound_games", "sound_scale", "sound_system")
DEFAULTS = {"sound_enabled": "1", "sound_volume": "60", "sound_games": "1", "sound_scale": "1", "sound_system": "1"}
TEST_KEY = "sound_test"          # Zeitpunkt des letzten "Testton"-Klicks: der Kiosk spielt dann einen Ton
AREAS = ("games", "scale", "system")


def settings(values: dict) -> dict:
    """{enabled, volume 0..100, games, scale, system} aus app_state-Werten (fehlende = Vorgabe)."""
    def flag(key: str) -> bool:
        return str(values.get(key, DEFAULTS[key])) != "0"
    try:
        volume = max(0, min(100, int(values.get("sound_volume", DEFAULTS["sound_volume"]))))
    except (TypeError, ValueError):
        volume = int(DEFAULTS["sound_volume"])
    return {"enabled": flag("sound_enabled"), "volume": volume,
            **{area: flag(f"sound_{area}") for area in AREAS}}


def to_values(cfg: dict) -> dict[str, str]:
    """Gegenstueck zu settings(): app_state-Werte zum Speichern."""
    return {"sound_enabled": "1" if cfg.get("enabled") else "0",
            "sound_volume": str(max(0, min(100, int(cfg.get("volume", 60))))),
            **{f"sound_{area}": "1" if cfg.get(area) else "0" for area in AREAS}}
