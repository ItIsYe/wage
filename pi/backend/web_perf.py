"""Komprimierung und Browser-Cache fuer Seiten und Seiten-Dateien (Backend und Spieldienst).

- gzip nur fuer ausgewaehlte Pfade: statische Dateien, HTML-Seiten und groessere JSON-Listen. Nie fuer
  Streams (Live-Status per SSE wuerde sonst gepuffert) und nie fuer Waage/Firmware/ESP-Proxy.
  page-config.js schrumpft so von ~36 auf ~10 KB, play.js von ~61 auf ~16 KB - spuerbar fuer Handys im WLAN.
- Versionierte Dateien (/static/...?v=N) darf der Browser ein Jahr behalten: Jede Aenderung bekommt eine
  neue Versionsnummer. Ohne ?v= muss er nachfragen (no-cache, dank ETag meist nur eine kurze 304-Antwort).
"""
from __future__ import annotations

from starlette.middleware.gzip import GZipMiddleware
from starlette.types import ASGIApp, Message, Receive, Scope, Send

GZIP_PREFIXES = ("/static/", "/api/v1/runs", "/api/v1/stats", "/api/v1/persons")
NO_GZIP_PREFIXES = ("/api/v1/status/stream", "/api/v1/runs/heartbeat", "/api/v1/esp-firmware", "/esp-proxy", "/ws/")
CACHE_LONG = b"public, max-age=31536000, immutable"
CACHE_REVALIDATE = b"no-cache"


def _compressible(path: str) -> bool:
    if path.startswith(NO_GZIP_PREFIXES):
        return False
    if path.startswith(GZIP_PREFIXES):
        return True
    return not path.startswith("/api/")            # HTML-Seiten


class WebPerfMiddleware:
    def __init__(self, app: ASGIApp, minimum_size: int = 1000) -> None:
        self.app = app
        self.gzip = GZipMiddleware(app, minimum_size=minimum_size)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = scope.get("path", "")
        if path.startswith("/static/"):
            versioned = b"v=" in scope.get("query_string", b"")
            cache = CACHE_LONG if versioned else CACHE_REVALIDATE

            async def send_cached(message: Message) -> None:
                if message["type"] == "http.response.start" and message.get("status") == 200:
                    headers = [(k, v) for k, v in message.get("headers", []) if k.lower() != b"cache-control"]
                    headers.append((b"cache-control", cache))
                    message["headers"] = headers
                await send(message)

            target = send_cached
        else:
            target = send
        if _compressible(path):
            await self.gzip(scope, receive, target)
        else:
            await self.app(scope, receive, target)
