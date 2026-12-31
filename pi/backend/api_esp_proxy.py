from __future__ import annotations

import html
import re

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, Response

from common.state import read_keys

from .database import db_cursor

router = APIRouter(prefix="/esp-proxy", tags=["esp-proxy"])

PROXY_TIMEOUT = 5.0

_ERROR_PAGE = """<!doctype html><html lang="de"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Waage nicht erreichbar</title>
<style>
body{{font-family:system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;display:flex;flex-direction:column;align-items:center;
justify-content:center;min-height:80vh;margin:0;padding:16px;background:#0a0d13;color:#e7ebf3}}
.card{{background:#11151d;border:1px solid #222937;border-radius:14px;padding:2em 2.5em;box-shadow:0 10px 30px rgba(0,0,0,.35);
text-align:center;max-width:420px}}
h2{{color:#ff9aa0;margin-top:0}}
p{{color:#a7b0c0;line-height:1.45}}
strong{{color:#e7ebf3}}
a{{display:inline-block;margin:1em .3em 0;padding:.7em 1.3em;background:#3b82f6;color:#fff;
text-decoration:none;border-radius:8px;font-weight:700}}
a.sec{{background:#171c26;border:1px solid #2f3747}}
</style></head><body>
<div class="card">
<h2>⚠️ Waage nicht erreichbar</h2>
<p>{detail}</p>
<p>Bitte sicherstellen dass die Waage eingeschaltet und mit <strong>wage-net</strong> verbunden ist.</p>
<a href="/">← Zur Übersicht</a><a class="sec" href="/runs">Zu den Läufen</a>
</div></body></html>"""


def _get_esp_ip() -> str | None:
    try:
        with db_cursor() as (_, cur):
            row = cur.execute(
                "SELECT last_ip FROM devices WHERE last_ip IS NOT NULL ORDER BY last_seen_at DESC LIMIT 1"
            ).fetchone()
        return row["last_ip"] if row and row["last_ip"] else None
    except Exception:
        return None


def _error_page(detail: str, status_code: int = 502) -> HTMLResponse:
    """Fehlerseite, wenn die Waage nicht erreichbar ist.

    Bewusst mit Fehler-Statuscode statt 200: Aufrufer wie die OTA-Seite fragen
    über den Proxy JSON ab und müssen "Waage antwortet nicht" von einer echten
    Antwort unterscheiden können. Im Browser wird die Seite trotzdem angezeigt.
    """
    return HTMLResponse(content=_ERROR_PAGE.format(detail=html.escape(detail)), status_code=status_code)


@router.get("/", operation_id="esp_proxy_get_root")
async def proxy_to_esp_get_root(request: Request):
    return await _proxy("", request)


@router.get("/{path:path}", operation_id="esp_proxy_get")
async def proxy_to_esp_get(path: str, request: Request):
    return await _proxy(path, request)


@router.post("/{path:path}", operation_id="esp_proxy_post")
async def proxy_to_esp_post(path: str, request: Request):
    return await _proxy(path, request)


def _network_apply_pending() -> bool:
    try:
        with db_cursor() as (conn, _):
            rows = read_keys(conn, ("network_apply_request", "network_apply_done"))
    except Exception:
        return False
    return bool(rows.get("network_apply_request")) and rows.get("network_apply_request") != rows.get("network_apply_done")


async def _proxy(path: str, request: Request):
    # Kein Firmware-Update starten, waehrend der Netzwerkdienst Einstellungen anwendet: der AP
    # koennte mitten im Download neu starten
    if request.method == "POST" and path.startswith("ota/apply") and _network_apply_pending():
        return Response(content='{"ok":false,"error":"Netzwerkänderung läuft gerade – bitte gleich noch einmal versuchen."}',
                        status_code=409, media_type="application/json")
    esp_ip = _get_esp_ip()
    if not esp_ip:
        return _error_page("ESP-IP unbekannt — noch kein Heartbeat empfangen.", status_code=503)

    url = f"http://{esp_ip}/{path}"
    if request.url.query:
        url += f"?{request.url.query}"

    try:
        async with httpx.AsyncClient(timeout=PROXY_TIMEOUT) as client:
            esp_response = await client.request(
                method=request.method,
                url=url,
                headers={
                    k: v for k, v in request.headers.items()
                    if k.lower() not in ("host", "content-length", "cookie", "accept-encoding", "connection")
                },
                content=await request.body(),
                follow_redirects=True,
            )
    except httpx.ConnectError:
        return _error_page(f"Verbindung zu {esp_ip} fehlgeschlagen.")
    except httpx.TimeoutException:
        return _error_page(f"Timeout beim Verbinden mit {esp_ip}.", status_code=504)
    except httpx.HTTPError as e:
        return _error_page(f"Fehler bei der Verbindung zur Waage: {e}")

    content_type = esp_response.headers.get("content-type", "text/html; charset=utf-8")
    content = esp_response.content
    if "text/html" not in content_type and content.strip().startswith(b"<"):
        content_type = "text/html; charset=utf-8"

    # HTML-Inhalte anpassen
    if "text/html" in content_type:
        # Relative Links und Actions über den Proxy leiten
        # (nicht "//host/..." = protokollrelative URLs)
        content = re.sub(rb"""(action|href)=(['"])/(?!/)""", rb"\1=\2/esp-proxy/", content)
        # /ota Link auf Pi-OTA-Seite umleiten
        content = content.replace(b"href='/esp-proxy/ota'", b"href='/ota'")
        content = content.replace(b'href="/esp-proxy/ota"', b'href="/ota"')
        # Pi-Navigation: eine Zeile, seitlich wischbar, fingergrosse Links, im Stil der Pi-Oberflaeche (base.html)
        link_style = (b"color:#a7b0c0;text-decoration:none;font-weight:650;font-size:14px;padding:0 13px;border-radius:9px;"
                      b"display:inline-flex;align-items:center;min-height:42px;flex:0 0 auto;")
        active_style = b"background:rgba(59,130,246,.16);color:#fff;box-shadow:inset 0 0 0 1px rgba(59,130,246,.35);"
        brand = (b"<a href='/' style='display:inline-flex;align-items:center;gap:8px;color:#e7ebf3;text-decoration:none;"
                 b"font-weight:750;font-size:16px;padding:0 12px 0 4px;flex:0 0 auto'><span style='width:30px;height:30px;"
                 b"border-radius:9px;display:inline-grid;place-items:center;background:linear-gradient(145deg,#3b82f6,#1d4ed8)'>"
                 b"\xe2\x9a\x96</span>wage</a>")
        links = [(b"/", b"\xc3\x9cbersicht"), (b"/runs", b"L\xc3\xa4ufe"), (b"/stats", b"Statistik"), (b"/persons", b"Personen"),
                 (b"/games", b"Spiele"), (b"/status", b"Status"), (b"/config", b"Einstellungen"), (b"/esp-proxy/", b"Waage"),
                 (b"/ota", b"Firmware")]
        nav = (
            b"<header><nav style='background:#11151d;border-bottom:1px solid #222937;padding:6px 10px;position:sticky;top:0;"
            b"z-index:999;display:flex;align-items:center;gap:2px;overflow-x:auto;white-space:nowrap;scrollbar-width:none;"
            b"font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;'>" + brand
            + b"".join(
                b"<a href='" + href + b"' style='" + link_style + (active_style if href == b"/esp-proxy/" else b"") + b"'>" + text + b"</a>"
                for href, text in links
            )
            + b"</nav></header>"
        )
        # Die ESP-Seiten begrenzen den <body> auf 480-760 px Breite. Damit die Navigation wie auf den
        # Pi-Seiten ueber die volle Breite geht (sonst war sie z.B. auf dem Pi-Bildschirm abgeschnitten,
        # "OTA-Update" nicht zu sehen), wandert die body-Regel auf einen Rahmen um den ESP-Inhalt.
        content, wrapped = re.subn(rb"<style>\s*body\{", b"<style>body{margin:0;padding:0}.wage-esp{", content, count=1)
        wrap_open = b"<div class='wage-esp'>" if wrapped else b""
        # Navigation hinter das (erste) <body ...> einfügen, Attribute des Tags bleiben erhalten
        content = re.sub(rb"(<body[^>]*>)", lambda m: m.group(1) + nav + wrap_open, content, count=1)
        if wrapped:
            if re.search(rb"</body>", content, flags=re.IGNORECASE):
                content = re.sub(rb"(</body>)", lambda m: b"</div>" + m.group(1), content, count=1, flags=re.IGNORECASE)
            else:
                content += b"</div>"
        # Bildschirmtastatur des Pi auch auf den ESP-Seiten (im Kiosk gibt es sonst keine Tastatur)
        keyboard = b"<link rel='stylesheet' href='/static/keyboard.css?v=14'><script src='/static/keyboard.js?v=13'></script>"
        if re.search(rb"</body>", content, flags=re.IGNORECASE):
            content = re.sub(rb"(</body>)", lambda m: keyboard + m.group(1), content, count=1, flags=re.IGNORECASE)
        else:
            content += keyboard

    return Response(
        content=content,
        status_code=esp_response.status_code,
        media_type=content_type,
    )
