import asyncio
import json
import time

from fastapi import APIRouter
from fastapi.responses import StreamingResponse

from common import mode as mode_mod
from common import sound as sound_mod
from common.runtime import get_pi_addresses, seconds_since
from common.state import read_keys

from .config import OFFLINE_THRESHOLD_SECONDS
from .database import db_cursor
from .api_health import K_WARN_ACK, banner_warnings, health_warnings
from .api_mode import SCREEN_KEYS, games_service_ok, screen_blank
from .api_network_config import load_public as load_network_settings

router = APIRouter(prefix="/api/v1/status", tags=["status"])


_status_cache: dict = {}
_status_cache_at: float = 0.0
_STATUS_CACHE_TTL = 1.0  # Max 1s alter Status-Cache
STREAM_SECONDS = 2.0     # Status-Stream: so oft wird verglichen, gesendet wird nur bei Aenderung


def _build_status() -> dict:
    global _status_cache, _status_cache_at
    if _status_cache and (time.monotonic() - _status_cache_at) < _STATUS_CACHE_TTL:
        return _status_cache
    with db_cursor() as (conn, cur):
        # Nur benötigte Keys laden statt alle
        needed = (("active_person_id", "last_run_id", "last_run_received_at", "last_event",
                   "led_status", "oled_status", "network_status", mode_mod.K_MODE, mode_mod.K_MODE_BOOT,
                   mode_mod.K_MODE_SINCE, sound_mod.TEST_KEY, K_WARN_ACK) + SCREEN_KEYS + sound_mod.KEYS)
        app = read_keys(conn, needed)
        active_id = int(app.get("active_person_id", "1"))
        active_person = cur.execute("SELECT id, name FROM persons WHERE id=?", (active_id,)).fetchone()
        last_run = cur.execute("SELECT * FROM runs ORDER BY id DESC LIMIT 1").fetchone()
        last_runs = [dict(r) for r in cur.execute("SELECT id, run_number, time_ms, start_weight_g, status, received_at, measured_at, person_name FROM runs ORDER BY id DESC LIMIT 5").fetchall()]
        last_device = cur.execute("SELECT * FROM devices ORDER BY last_seen_at DESC LIMIT 1").fetchone()

    last_contact = last_device["last_seen_at"] if last_device else None
    age = seconds_since(last_contact)
    online = age is not None and age <= OFFLINE_THRESHOLD_SECONDS

    addresses = _pi_addresses(app.get("network_status"))
    ip = addresses[0]["ip"] if addresses else "127.0.0.1"
    net = load_network_settings()
    # Die Waage erreicht den Pi immer ueber dessen AP (alle Modi betreiben den AP)
    api_target_for_esp = f"http://{net.ap_ip}:8000/api/v1/runs"
    result = {
        # Diese Antwort kommt nur zustande, wenn API und Datenbank funktionieren (die Werte wurden
        # frueher aus app_state gelesen, dort aber nie geschrieben).
        "api_status": "ok",
        "database_status": "ok",
        "pi_ip": ip,
        "pi_url": f"http://{ip}:8000",
        # Alle Adressen je Netz (LAN, WLAN ueber den Stick, Waage-WLAN); die erste steht im QR-Code
        "pi_addresses": addresses,
        "active_person": dict(active_person) if active_person else None,
        "last_run": dict(last_run) if last_run else None,
        "recent_runs": last_runs,
        "last_contact_to_scale": last_contact,
        "scale_online": online,
        "led_status": app.get("led_status", "unknown"),
        "oled_status": app.get("oled_status", "unknown"),
        "last_run_id": app.get("last_run_id"),
        "last_run_received_at": app.get("last_run_received_at"),
        "last_event": app.get("last_event"),
        "last_device": dict(last_device) if last_device else None,
        "scale_ip": last_device["last_ip"] if last_device else None,
        "network_mode": net.mode,
        "ap_ssid": net.ap_ssid,
        "api_target_for_esp": api_target_for_esp,
        # Fuer alle Seiten (Hinweis "Spiele-Modus") und den Kiosk am Pi (Wechsel zum Spielbildschirm, Schwarzbild,
        # Ton). Frueher fragte jede offene Seite dafuer zusaetzlich alle 4 s /api/v1/mode ab.
        "kiosk": _kiosk_state(app),
        # Hinweise zur Gesundheit des Pi (Unterspannung, Temperatur, Speicher), Banner auf allen Seiten
        "warnings": health_warnings(),
        # davon die noch nicht quittierten (Banner); quittiert wird unter POST /api/v1/system/health/ack
        "warnings_banner": banner_warnings(app.get(K_WARN_ACK)),
    }
    _status_cache = result
    _status_cache_at = time.monotonic()
    return result


def invalidate_cache() -> None:
    global _status_cache
    _status_cache = None


def _kiosk_state(app: dict) -> dict:
    current = mode_mod.effective_mode(app)
    return {
        "mode": current,
        "games_port": mode_mod.GAMES_PORT,
        "games_service_ok": games_service_ok() if current == mode_mod.MODE_GAMES else None,
        "screen_blank": screen_blank(app),
        "sound": sound_mod.settings(app),
        "sound_test": app.get(sound_mod.TEST_KEY, ""),
    }


def _pi_addresses(network_status_json: str | None) -> list[dict]:
    """Adressen des Pi mit URL; beim WLAN ueber den Stick mit dessen Netzwerknamen."""
    ssid = ""
    try:
        ssid = (json.loads(network_status_json or "{}").get("stick") or {}).get("ssid") or ""
    except (ValueError, AttributeError):
        pass
    result = []
    for a in get_pi_addresses():
        label = f"WLAN „{ssid}“" if a["kind"] == "wifi" and ssid else a["label"]
        result.append({**a, "label": label, "url": f"http://{a['ip']}:8000"})
    return result


@router.get("")
def status():
    return _build_status()


@router.get("/stream")
async def status_stream():
    """SSE-Stream: sendet ein Update ans Dashboard, sobald sich der Status ändert.

    Verglichen wird der gesamte Status, nicht nur die Lauf-ID. Sonst bliebe z.B.
    "Waage online" im Dashboard stehen, obwohl die Waage längst offline ist.
    """
    async def event_generator():
        last_payload = None
        try:
            while True:
                try:
                    data = await asyncio.to_thread(_build_status)
                    payload = json.dumps(data, sort_keys=True)
                    if payload != last_payload:
                        last_payload = payload
                        yield f"data: {payload}\n\n"
                    else:
                        # Heartbeat alle 5s damit die Verbindung offen bleibt
                        yield ": heartbeat\n\n"
                except Exception:
                    yield ": error\n\n"
                await asyncio.sleep(STREAM_SECONDS)
        except asyncio.CancelledError:
            pass

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )
