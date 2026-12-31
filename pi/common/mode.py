"""Betriebsart des Pi: Waage (Standard) oder Spiele.

Gespeichert in app_state (pi_mode). Der Spiele-Modus gilt nur bis zum naechsten Neustart des Pi:
mit ihm wird die Boot-ID gespeichert; nach einem Neustart (z.B. Auto-Shutdown waehrend eines Spiels)
startet der Pi wieder als Waage, statt mit Spiele-WLAN und Spielbildschirm.

Nur Standardbibliothek: genutzt vom Backend, vom Spieldienst, vom Netzwerkdienst (System-Python)
und vom Screen-Save-Dienst.
"""
from __future__ import annotations

import ipaddress
import secrets
import sqlite3
from datetime import datetime, UTC

from common.state import read_keys, write_values

MODE_SCALE, MODE_GAMES = "scale", "games"
MODES = (MODE_SCALE, MODE_GAMES)
K_MODE, K_MODE_BOOT, K_MODE_SINCE = "pi_mode", "pi_mode_boot", "pi_mode_since"
# Spiele-WLAN (eigener AP auf dem USB-Stick, nur im Spiele-Modus)
K_GAMES_SSID, K_GAMES_PASSWORD = "games_wifi_ssid", "games_wifi_password"
K_GAMES_BAND = "games_wifi_band"
# Vom Spieldienst veroeffentlicht: Raumcode und Beitrittsdaten (fuer OLED und Seite "Spiele")
K_GAMES_JOIN = "games_join"
# Band des Spiele-WLANs: 5 GHz stoert die Waage (2,4 GHz) nicht; 2,4 GHz fuer aeltere Handys
BANDS = {"5": "5 GHz", "2.4": "2,4 GHz"}
BAND_DEFAULT = "5"
GAMES_SSID_DEFAULT = "Wage-Spiele"
GAMES_IP = "192.168.60.1"
GAMES_NETWORK = ipaddress.ip_network(f"{GAMES_IP}/24", strict=False)   # wie das Profil in network/profiles.py
GAMES_PORT = 8001
KEYS = (K_MODE, K_MODE_BOOT, K_MODE_SINCE, K_GAMES_SSID, K_GAMES_PASSWORD, K_GAMES_BAND)

_BOOT_ID_PATH = "/proc/sys/kernel/random/boot_id"


_boot_id: str | None = None


def current_boot_id() -> str:
    """Kennung dieses Systemstarts (aendert sich erst mit dem naechsten Start; einmal gelesen - der LED-Dienst fragt
    im Spiele-Modus mehrmals je Bild danach)."""
    global _boot_id
    if _boot_id is None:
        try:
            with open(_BOOT_ID_PATH, encoding="ascii") as f:
                _boot_id = f.read().strip()
        except OSError:
            return ""
    return _boot_id


def from_games_wifi(ip: str | None) -> bool:
    """Kommt die Anfrage aus dem Spiele-WLAN (Handys der Gaeste)?"""
    try:
        return ipaddress.ip_address(ip or "") in GAMES_NETWORK
    except ValueError:
        return False


def effective_mode(values: dict) -> str:
    """Betriebsart aus app_state-Werten; Spiele-Modus aus einem frueheren Systemstart zaehlt nicht."""
    mode = values.get(K_MODE) or MODE_SCALE
    if mode == MODE_GAMES and values.get(K_MODE_BOOT, "") != current_boot_id():
        return MODE_SCALE
    return mode if mode in MODES else MODE_SCALE


def _read(conn: sqlite3.Connection, keys=KEYS) -> dict[str, str]:
    return read_keys(conn, keys)


def _write(conn: sqlite3.Connection, values: dict[str, str]) -> None:
    write_values(conn, values)


def get_mode(conn: sqlite3.Connection) -> str:
    return effective_mode(_read(conn))


def set_mode(conn: sqlite3.Connection, mode: str) -> None:
    if mode not in MODES:
        raise ValueError(f"Unbekannte Betriebsart: {mode}")
    now = datetime.now(UTC).isoformat()
    values = {K_MODE: mode, K_MODE_BOOT: current_boot_id() if mode == MODE_GAMES else "", K_MODE_SINCE: now}
    if mode == MODE_GAMES:
        values["last_activity_at"] = now  # Umschalten ist Bedienung: Inaktivitaets-Zeit beginnt neu
    _write(conn, values)


def games_wifi(conn: sqlite3.Connection) -> dict[str, str]:
    """SSID, Passwort und Band des Spiele-WLANs; beim ersten Aufruf wird ein Passwort aus 8 Ziffern
    erzeugt (leicht abzutippen, falls der QR-Code nicht geht)."""
    v = _read(conn, (K_GAMES_SSID, K_GAMES_PASSWORD, K_GAMES_BAND))
    ssid = v.get(K_GAMES_SSID) or GAMES_SSID_DEFAULT
    password = v.get(K_GAMES_PASSWORD) or ""
    band = v.get(K_GAMES_BAND) if v.get(K_GAMES_BAND) in BANDS else BAND_DEFAULT
    if not password:
        password = "".join(secrets.choice("0123456789") for _ in range(8))
        _write(conn, {K_GAMES_SSID: ssid, K_GAMES_PASSWORD: password})
    return {"ssid": ssid, "password": password, "ip": GAMES_IP, "band": band}


def validate_games_wifi(ssid: str, password: str, scale_ap_ssid: str) -> str | None:
    """Fehlermeldung oder None."""
    if not ssid or len(ssid.encode("utf-8")) > 32:
        return "Name des Spiele-WLANs: 1–32 Zeichen."
    if ssid == scale_ap_ssid:
        return "Das Spiele-WLAN braucht einen anderen Namen als das Waage-WLAN."
    if not (8 <= len(password) <= 63) or any(not (32 <= ord(ch) <= 126) for ch in password):
        return "Passwort des Spiele-WLANs: 8–63 Zeichen (ohne Umlaute)."
    return None


def wifi_qr_text(ssid: str, password: str) -> str:
    """Inhalt fuer einen WLAN-QR-Code (Handy-Kamera verbindet sich direkt)."""
    def esc(s: str) -> str:
        return "".join("\\" + ch if ch in '\\;,:"' else ch for ch in s)
    return f"WIFI:T:WPA;S:{esc(ssid)};P:{esc(password)};;"


def published_join(values: dict) -> dict | None:
    """Beitrittsdaten des Spieldienstes aus app_state-Werten (K_MODE, K_MODE_BOOT, K_MODE_SINCE, K_GAMES_JOIN).

    None ausserhalb des Spiele-Modus; {} solange der Spieldienst (noch) nichts fuer diese Runde veroeffentlicht hat
    (Daten von vor pi_mode_since zaehlen nicht)."""
    import json

    if effective_mode(values) != MODE_GAMES:
        return None
    try:
        join = json.loads(values.get(K_GAMES_JOIN) or "{}")
    except ValueError:
        return {}
    if not isinstance(join, dict) or not join.get("code"):
        return {}
    since = values.get(K_MODE_SINCE)
    try:
        started = datetime.fromisoformat(since.replace("Z", "+00:00")).timestamp() if since else None
    except ValueError:
        started = None
    if started is not None and float(join.get("at", 0)) < started - 2:
        return {}
    return join
