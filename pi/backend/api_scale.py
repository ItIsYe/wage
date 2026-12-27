"""Steuerung der Waage vom Pi aus: Neustart."""
from __future__ import annotations

from datetime import datetime, timezone

import httpx
from fastapi import APIRouter

from common.runtime import parse_ts
from .database import db_cursor, utc_now_iso

router = APIRouter(prefix="/api/v1/scale", tags=["scale"])

RESTART_TIMEOUT = 5.0
# Nach so vielen Sekunden ohne Rueckmeldung gibt die Oberflaeche auf (Hinweis: Strom aus/an)
RESTART_WAIT_SECONDS = 90


def _scale_state() -> dict:
    with db_cursor() as (_, cur):
        dev = cur.execute(
            "SELECT last_ip, last_seen_at, last_boot_id FROM devices ORDER BY last_seen_at DESC LIMIT 1").fetchone()
        app = {r["key"]: r["value"] for r in cur.execute(
            "SELECT key, value FROM app_state WHERE key IN "
            "('network_apply_request', 'network_apply_done', 'esp_ota_active_until')")}
    req = app.get("network_apply_request")
    ota_until = parse_ts(app.get("esp_ota_active_until"))
    return {
        "ip": dev["last_ip"] if dev else None,
        "last_seen_at": dev["last_seen_at"] if dev else None,
        "boot_id": dev["last_boot_id"] if dev else None,
        "network_pending": bool(req) and req != app.get("network_apply_done"),
        "ota_active": ota_until is not None and ota_until > datetime.now(timezone.utc),
    }


def _fail(message: str) -> dict:
    return {"ok": False, "message": message}


@router.post("/restart")
async def restart_scale():
    """Waage neu starten. Bewusst auch, wenn sie als offline gilt: in einem Fehlerzustand sendet sie
    keinen Heartbeat, ist aber meist noch erreichbar - genau dann wird der Neustart gebraucht."""
    st = _scale_state()
    if st["network_pending"]:
        return _fail("Netzwerkänderung läuft gerade – bitte gleich noch einmal versuchen.")
    if st["ota_active"]:
        return _fail("Firmware-Update der Waage läuft – bitte warten, bis es fertig ist.")
    if not st["ip"]:
        return _fail("IP der Waage unbekannt (noch keine Meldung empfangen). Neustart nur über Strom aus und wieder an.")

    requested_at = utc_now_iso()
    try:
        async with httpx.AsyncClient(timeout=RESTART_TIMEOUT) as client:
            resp = await client.post(f"http://{st['ip']}/api/restart")
    except httpx.TimeoutException:
        return _fail("Die Waage antwortet nicht (läuft gerade eine Messung?). Bitte gleich noch einmal versuchen, "
                     "sonst Strom aus und wieder an.")
    except httpx.HTTPError:
        return _fail(f"Waage unter {st['ip']} nicht erreichbar. Neustart nur über Strom aus und wieder an.")

    if resp.status_code == 404:
        return _fail("Die Firmware der Waage kennt den Neustart noch nicht – bitte zuerst die Waage aktualisieren.")
    try:
        data = resp.json()
    except ValueError:
        data = {}
    if resp.status_code != 200 or not data.get("ok"):
        reason = data.get("message") or f"HTTP {resp.status_code}"
        return _fail(f"Die Waage lehnt den Neustart ab: {reason}.")
    return {"ok": True, "message": "Waage startet neu – warte auf ihre Rückmeldung …",
            "boot_id": st["boot_id"], "requested_at": requested_at, "wait_seconds": RESTART_WAIT_SECONDS}


@router.get("/restart/status")
def restart_status(requested_at: str, boot_id: int | None = None):
    """Hat sich die Waage nach dem Neustart wieder gemeldet? Erkannt an der neuen Boot-ID im Heartbeat
    (ohne bekannte Boot-ID: an einer Meldung nach der Anfrage)."""
    st = _scale_state()
    seen = parse_ts(st["last_seen_at"])
    since = parse_ts(requested_at)
    if boot_id is not None and st["boot_id"] is not None:
        back = st["boot_id"] != boot_id
    else:
        back = seen is not None and since is not None and seen > since
    return {"back": back, "boot_id": st["boot_id"], "last_seen_at": st["last_seen_at"]}
