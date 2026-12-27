from __future__ import annotations

import html
import re

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, Response

from .database import db_cursor

router = APIRouter(prefix="/esp-proxy", tags=["esp-proxy"])

PROXY_TIMEOUT = 5.0

_ERROR_PAGE = """<!doctype html><html lang="de"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Waage nicht erreichbar</title>
<style>
body{{font-family:Arial,sans-serif;display:flex;flex-direction:column;align-items:center;
justify-content:center;min-height:60vh;margin:0;background:#f4f6f8;color:#1f2937}}
.card{{background:#fff;border-radius:12px;padding:2em 2.5em;box-shadow:0 2px 8px rgba(0,0,0,.08);
text-align:center;max-width:400px}}
h2{{color:#dc2626;margin-top:0}}
p{{color:#6b7280}}
a{{display:inline-block;margin-top:1em;padding:.6em 1.4em;background:#2563eb;color:#fff;
text-decoration:none;border-radius:8px;font-weight:700}}
</style></head><body>
<div class="card">
<h2>⚠️ Waage nicht erreichbar</h2>
<p>{detail}</p>
<p>Bitte sicherstellen dass die Waage eingeschaltet und mit <strong>wage-net</strong> verbunden ist.</p>
<a href="/runs">← Zurück zu den Läufen</a>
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
        with db_cursor() as (_, cur):
            rows = {r["key"]: r["value"] for r in cur.execute(
                "SELECT key, value FROM app_state WHERE key IN ('network_apply_request', 'network_apply_done')")}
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
        # Pi-Navigation einfügen
        # Pi-Navigation: eine Zeile, seitlich wischbar, fingergrosse Links (wie base.html)
        link_style = (b"color:#fff;text-decoration:none;font-weight:700;padding:0 14px;border-radius:10px;"
                      b"display:inline-flex;align-items:center;min-height:42px;flex:0 0 auto;font-family:system-ui,Arial,sans-serif;")
        links = [(b"/", b"Dashboard"), (b"/runs", b"L\xc3\xa4ufe"), (b"/stats", b"Statistiken"), (b"/persons", b"Personen"),
                 (b"/status", b"Status"), (b"/config", b"Konfiguration"), (b"/esp-proxy/", b"Waage-Config"), (b"/ota", b"OTA-Update")]
        nav = (
            b"<header><nav style='background:#111827;padding:4px 8px;position:sticky;top:0;z-index:999;display:flex;"
            b"gap:2px;overflow-x:auto;white-space:nowrap;'>"
            + b"".join(
                b"<a href='" + href + b"' style='" + link_style + (b"background:#2563eb;" if href == b"/esp-proxy/" else b"") + b"'>" + text + b"</a>"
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
        keyboard = b"<link rel='stylesheet' href='/static/keyboard.css?v=13'><script src='/static/keyboard.js?v=13'></script>"
        if re.search(rb"</body>", content, flags=re.IGNORECASE):
            content = re.sub(rb"(</body>)", lambda m: keyboard + m.group(1), content, count=1, flags=re.IGNORECASE)
        else:
            content += keyboard

    return Response(
        content=content,
        status_code=esp_response.status_code,
        media_type=content_type,
    )
