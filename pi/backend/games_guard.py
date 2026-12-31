"""Im Spiele-WLAN nur die Spiele: Handys der Gaeste erreichen die Weboberflaeche nicht.

Das Backend lauscht auf allen Netzen. Ohne diese Sperre konnte jedes Handy im Spiele-WLAN die komplette
Weboberflaeche oeffnen (192.168.60.1:8000) - den Pi herunterfahren, Laeufe loeschen, eine Sicherung einspielen -
und ueber den Proxy die Konfiguration der Waage. Gesperrt wird nach der Adresse des Handys (Spiele-WLAN
192.168.60.0/24), egal welche Adresse des Pi es aufruft. Kiosk (localhost), Waage (Waage-WLAN) und Geraete im
Haus-WLAN/LAN sind nicht betroffen; der Spieldienst (Port 8001) ist ein eigener Dienst und bleibt erreichbar.

Ausnahme: Laeuft das Spiele-WLAN nicht, spielen die Gaeste ueber das Haus-WLAN - dort laesst sich nicht
unterscheiden, wer Gast ist.
"""
from __future__ import annotations

from starlette.responses import HTMLResponse, JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from common import mode as mode_mod

MESSAGE = "Im Spiele-WLAN gibt es nur die Spiele."
GAMES_URL = f"http://{mode_mod.GAMES_IP}:{mode_mod.GAMES_PORT}/"
PAGE = f"""<!doctype html><html lang="de"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Nur Spiele</title>
<style>body{{font-family:system-ui,sans-serif;background:#0d1117;color:#e2e8f0;text-align:center;padding:48px 20px}}
a{{display:inline-block;margin-top:18px;padding:12px 22px;border-radius:8px;background:#2563eb;color:#fff;
text-decoration:none;font-weight:700}}</style></head>
<body><h1>🎮 {MESSAGE}</h1><p>Die Weboberfläche der Waage ist von hier aus gesperrt.</p>
<a href="{GAMES_URL}">Zum Spiel</a></body></html>"""


class GamesWifiGuard:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] in ("http", "websocket"):
            client = scope.get("client")
            if client and mode_mod.from_games_wifi(client[0]):
                if scope["type"] == "websocket":
                    await send({"type": "websocket.close", "code": 1008})
                    return
                path = scope.get("path", "")
                if path.startswith("/api/") or path.startswith("/esp-proxy/api"):
                    response = JSONResponse({"detail": MESSAGE}, status_code=403)
                else:
                    response = HTMLResponse(PAGE, status_code=403)
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)
