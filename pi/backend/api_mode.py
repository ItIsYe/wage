"""Betriebsart Waage / Spiele (siehe common/mode.py) und Einstellungen des Spiele-WLANs."""
from __future__ import annotations

import json
import os

import httpx
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from common import mode as mode_mod

from .database import db_cursor

router = APIRouter(prefix="/api/v1/mode", tags=["mode"])

GAMES_HEALTH_URL = os.getenv("WAGE_GAMES_HEALTH_URL", f"http://127.0.0.1:{mode_mod.GAMES_PORT}/api/health")


def _games_service_ok() -> bool:
    """Laeuft der Spieldienst? Nur dann springt der Pi-Bildschirm auf den Spielbildschirm
    (sonst stuende dort eine Fehlerseite, von der er nicht mehr zurueckkommt)."""
    try:
        return httpx.get(GAMES_HEALTH_URL, timeout=1.0).status_code == 200
    except httpx.HTTPError:
        return False


class ModeIn(BaseModel):
    mode: str


class GamesWifiIn(BaseModel):
    ssid: str | None = None
    password: str | None = None
    band: str | None = None      # "5" oder "2.4"


def _snapshot() -> dict:
    with db_cursor() as (conn, cur):
        current = mode_mod.get_mode(conn)
        wifi = mode_mod.games_wifi(conn)
        row = cur.execute("SELECT value FROM app_state WHERE key='network_status'").fetchone()
        since = cur.execute("SELECT value FROM app_state WHERE key=?", (mode_mod.K_MODE_SINCE,)).fetchone()
    try:
        games_net = (json.loads(row["value"]) if row else {}).get("games") or {}
    except ValueError:
        games_net = {}
    return {
        "mode": current,
        "since": since["value"] if since else "",
        "games_port": mode_mod.GAMES_PORT,
        "games_wifi": {"ssid": wifi["ssid"], "password": wifi["password"], "ip": wifi["ip"],
                       "band": wifi["band"], "bands": mode_mod.BANDS,
                       "qr_text": mode_mod.wifi_qr_text(wifi["ssid"], wifi["password"])},
        # Zustand laut Netzwerkdienst: active, band, channel, clients, fallback, error
        "games_network": games_net,
        "games_service_ok": _games_service_ok() if current == mode_mod.MODE_GAMES else None,
    }


def games_mode_active() -> bool:
    with db_cursor() as (conn, _):
        return mode_mod.get_mode(conn) == mode_mod.MODE_GAMES


@router.get("")
def get_mode():
    return _snapshot()


@router.post("")
def set_mode(payload: ModeIn):
    if payload.mode not in mode_mod.MODES:
        raise HTTPException(status_code=400, detail="Unbekannte Betriebsart.")
    with db_cursor() as (conn, _):
        mode_mod.set_mode(conn, payload.mode)
    snap = _snapshot()
    snap["message"] = ("Spiele-Modus startet – der USB-Stick macht das Spiele-WLAN auf."
                       if payload.mode == mode_mod.MODE_GAMES else
                       "Zurück im Waagen-Modus – der USB-Stick verbindet sich wieder mit dem Haus-WLAN.")
    return snap


@router.post("/games-wifi")
def set_games_wifi(payload: GamesWifiIn):
    """Name/Passwort und/oder Band des Spiele-WLANs. Laeuft der Spiele-Modus, stellt der
    Netzwerkdienst sofort um (die Handys muessen sich dann neu verbinden)."""
    if payload.band is not None and payload.band not in mode_mod.BANDS:
        raise HTTPException(status_code=400, detail="Band: 5 oder 2.4.")
    with db_cursor() as (conn, cur):
        current = mode_mod.games_wifi(conn)
        values: dict[str, str] = {}
        if payload.ssid is not None or payload.password is not None:
            ssid = (payload.ssid if payload.ssid is not None else current["ssid"]).strip()
            password = payload.password if payload.password is not None else current["password"]
            row = cur.execute("SELECT value FROM app_state WHERE key='ap_ssid'").fetchone()
            err = mode_mod.validate_games_wifi(ssid, password, row["value"] if row else "wage-net")
            if err:
                raise HTTPException(status_code=400, detail=err)
            values.update({mode_mod.K_GAMES_SSID: ssid, mode_mod.K_GAMES_PASSWORD: password})
        if payload.band is not None:
            values[mode_mod.K_GAMES_BAND] = payload.band
        if values:
            mode_mod._write(conn, values)
    return _snapshot()
