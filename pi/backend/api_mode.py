"""Betriebsart Waage / Spiele (siehe common/mode.py) und Einstellungen des Spiele-WLANs."""
from __future__ import annotations

import io
import json
import os
import time

import httpx
from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel

from common import mode as mode_mod
from common import sound as sound_mod
from common.runtime import seconds_since
from common.state import read_keys

from .database import db_cursor

router = APIRouter(prefix="/api/v1/mode", tags=["mode"])

GAMES_HEALTH_URL = os.getenv("WAGE_GAMES_HEALTH_URL", f"http://127.0.0.1:{mode_mod.GAMES_PORT}/api/health")


_games_ok_cache: dict = {"at": -1e9, "ok": False}


def games_service_ok() -> bool:
    """Laeuft der Spieldienst? Nur dann springt der Pi-Bildschirm auf den Spielbildschirm
    (sonst stuende dort eine Fehlerseite, von der er nicht mehr zurueckkommt). 3 s gecacht: der Status-Stream
    jeder offenen Seite fragt im Spiele-Modus danach."""
    now = time.monotonic()
    if now - _games_ok_cache["at"] < 3.0:
        return _games_ok_cache["ok"]
    try:
        ok = httpx.get(GAMES_HEALTH_URL, timeout=1.0).status_code == 200
    except httpx.HTTPError:
        ok = False
    _games_ok_cache.update(at=time.monotonic(), ok=ok)
    return ok


class ModeIn(BaseModel):
    mode: str


class GamesWifiIn(BaseModel):
    ssid: str | None = None
    password: str | None = None
    band: str | None = None      # "5" oder "2.4"


SCREEN_KEYS = ("screen_blank_since", "last_activity_at", "last_run_received_at")


def screen_blank(values: dict) -> bool:
    """Soll der Kiosk gerade schwarz sein? Ja, solange der Bildschirm-Dienst ein Schwarzbild gesetzt hat und seitdem
    weder bedient wurde noch ein Lauf kam. So endet es sofort mit der Beruehrung (POST /api/v1/screen/wake) oder
    einem Lauf, auch bevor der Dienst nachzieht - und bleibt nicht haengen, falls er nicht laeuft."""
    since = seconds_since(values.get("screen_blank_since"))
    if since is None:
        return False
    for key in ("last_activity_at", "last_run_received_at"):
        age = seconds_since(values.get(key))
        if age is not None and age < since:
            return False
    return True


def _snapshot() -> dict:
    with db_cursor() as (conn, cur):
        current = mode_mod.get_mode(conn)
        wifi = mode_mod.games_wifi(conn)
        row = cur.execute("SELECT value FROM app_state WHERE key='network_status'").fetchone()
        keys = ((mode_mod.K_MODE, mode_mod.K_MODE_BOOT, mode_mod.K_MODE_SINCE, mode_mod.K_GAMES_JOIN) + SCREEN_KEYS
                + sound_mod.KEYS + (sound_mod.TEST_KEY,))
        values = read_keys(conn, keys)
    try:
        games_net = (json.loads(row["value"]) if row else {}).get("games") or {}
    except ValueError:
        games_net = {}
    return {
        "mode": current,
        "since": values.get(mode_mod.K_MODE_SINCE, ""),
        "games_port": mode_mod.GAMES_PORT,
        "games_wifi": {"ssid": wifi["ssid"], "password": wifi["password"], "ip": wifi["ip"],
                       "band": wifi["band"], "bands": mode_mod.BANDS,
                       "qr_text": mode_mod.wifi_qr_text(wifi["ssid"], wifi["password"])},
        # Zustand laut Netzwerkdienst: active, band, channel, clients, fallback, error
        "games_network": games_net,
        "games_service_ok": games_service_ok() if current == mode_mod.MODE_GAMES else None,
        # Raumcode und Spieladresse vom Spieldienst (nur im Spiele-Modus; {} solange er nichts veroeffentlicht hat)
        "join": mode_mod.published_join(values),
        # Schwarzbild im Energiesparmodus (nur der Kiosk am Pi zeigt es an; diese Abfrage macht er ohnehin)
        "screen_blank": screen_blank(values),
        # Ton am Pi-Bildschirm (nur der Kiosk spielt): Einstellungen und Zeitpunkt des letzten Testtons
        "sound": sound_mod.settings(values),
        "sound_test": values.get(sound_mod.TEST_KEY, ""),
    }


@router.get("")
def get_mode():
    return _snapshot()


@router.get("/qr.svg", include_in_schema=False)
def qr_svg(text: str):
    """QR-Code fuer die Seite "Spiele" (Spiele-WLAN, Spielseite mit Raumcode)."""
    if not text or len(text) > 300:
        raise HTTPException(status_code=400, detail="Text fehlt oder ist zu lang.")
    import qrcode
    import qrcode.image.svg
    img = qrcode.make(text, image_factory=qrcode.image.svg.SvgPathFillImage, border=2)
    buf = io.BytesIO()
    img.save(buf)
    return Response(buf.getvalue(), media_type="image/svg+xml", headers={"Cache-Control": "max-age=300"})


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
