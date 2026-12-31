"""Bedienung über das Webinterface als Aktivität vermerken (last_activity_at).

Power-Save und Auto-Shutdown zählen die Zeit seit dem letzten Lauf oder der letzten Bedienung. Bisher
zählte als Bedienung nur der Touchscreen: Wer den Pi per Handy oder Laptop bediente, sah ihn nach
10 Minuten herunterfahren. Diese Middleware vermerkt jede echte Bedienung im Browser.

Nicht als Bedienung gelten: Anfragen der Waage (Läufe, Heartbeat), der Firmware-Sync (Cron/Waage),
statische Dateien und die regelmäßigen Status-Abfragen der Oberfläche. Sonst hielte das offene
Dashboard im Kiosk den Pi für immer wach.
"""
from __future__ import annotations

import asyncio
import sqlite3
import time

from common.state import write_values

from .database import connection, utc_now_iso

MIN_WRITE_INTERVAL_SECONDS = 30.0

# Pfade, die nie als Bedienung zählen (Präfixe)
_IGNORED_PREFIXES = (
    "/static/",
    "/api/v1/health",
    "/api/v1/status",            # Polling + SSE-Stream des Dashboards
    "/api/v1/runs/heartbeat",
    "/api/v1/runs/batch",
    "/api/v1/esp-firmware/",     # Cron und Waage
    "/api/v1/system/update/status",
    "/esp-proxy/ota/status",     # Polling der OTA-Seite
    "/api/v1/screen/",           # Kiosk-Meldungen (wake/activity) speichern die Bedienung selbst
    "/api/v1/system/health",     # Gesundheits-Seite fragt regelmaessig nach
)
_DEVICE_EXACT = ("/api/v1/runs",)  # POST /api/v1/runs = Lauf der Waage


def is_user_activity(method: str, path: str) -> bool:
    if path.startswith(_IGNORED_PREFIXES):
        return False
    if method == "POST" and path in _DEVICE_EXACT:
        return False
    if method in ("POST", "PUT", "DELETE", "PATCH"):
        return True
    # GET: nur Seitenaufrufe, keine API-Abfragen (die laufen auch ohne Bedienung im Hintergrund)
    return method == "GET" and not path.startswith("/api/")


def _write_activity() -> None:
    try:
        with connection() as conn:
            write_values(conn, {"last_activity_at": utc_now_iso()})
    except sqlite3.Error:
        pass  # nur ein Hinweis für Power-Save; darf die Anfrage nie scheitern lassen


class ActivityMiddleware:
    """Schreibt die Bedienung nebenher: die Anfrage (z.B. ein Seitenwechsel am Pi-Bildschirm) wartet nicht darauf.
    Vorher wartete jeder Seitenaufruf (hoechstens alle 30 s je Worker) auf den Schreibvorgang - mit SD-Karte und
    anderen Diensten, die gerade schreiben, konnte das spuerbar dauern."""

    def __init__(self, app):
        self.app = app
        self._last_write = 0.0
        self._pending: set[asyncio.Task] = set()

    async def __call__(self, scope, receive, send):
        if scope.get("type") == "http" and is_user_activity(scope.get("method", ""), scope.get("path", "")):
            now = time.monotonic()
            if now - self._last_write >= MIN_WRITE_INTERVAL_SECONDS:
                self._last_write = now
                task = asyncio.create_task(asyncio.to_thread(_write_activity))
                self._pending.add(task)                  # Verweis halten, bis der Schreibvorgang fertig ist
                task.add_done_callback(self._pending.discard)
        await self.app(scope, receive, send)
