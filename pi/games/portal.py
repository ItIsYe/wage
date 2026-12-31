"""Anmeldefenster im Spiele-WLAN (siehe network/captive.py).

Beantwortet auf Port 80 der Spiele-WLAN-Adresse jede Anfrage mit einer Weiterleitung zum Spiel. Handys prüfen
nach dem Verbinden eine feste Adresse (z.B. connectivitycheck.gstatic.com/generate_204); bekommen sie statt der
erwarteten leeren Antwort eine Weiterleitung, öffnen sie das Fenster "Im WLAN anmelden" - mit dem Spiel darin.
Dieses Fenster gehört zu Android/iOS und braucht keine Berechtigung für das lokale Netz (anders als Chrome).
"""
from __future__ import annotations

import html
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from collections.abc import Callable

IP_FREEBIND = getattr(socket, "IP_FREEBIND", 15)
RETRY_SECONDS = 30.0


class PortalServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def server_bind(self):
        # Die Adresse gibt es erst, wenn das Spiele-WLAN laeuft: trotzdem schon binden (Linux IP_FREEBIND)
        try:
            self.socket.setsockopt(socket.SOL_IP, IP_FREEBIND, 1)
        except OSError:
            pass
        super().server_bind()


def make_handler(target: Callable[[], str]):
    class Handler(BaseHTTPRequestHandler):
        def _redirect(self):
            url = target()
            safe = html.escape(url, quote=True)
            body = (f'<!doctype html><meta charset="utf-8"><meta http-equiv="refresh" content="0;url={safe}">'
                    f'<title>Spiel</title><a href="{safe}">Zum Spiel</a>').encode()
            self.send_response(302)
            self.send_header("Location", url)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        do_GET = do_POST = do_HEAD = _redirect

        def log_message(self, *args):    # keine Zeile je Pruefanfrage im Journal
            pass

    return Handler


def run(host: str, port: int, target: Callable[[], str], log: Callable[[str], None] = print) -> None:
    """Endlos (Hintergrund-Thread). Klappt das Binden nicht (z.B. kein Recht auf Port 80), spaeter erneut."""
    warned = False
    while True:
        try:
            server = PortalServer((host, port), make_handler(target))
        except OSError as exc:
            if not warned:
                log(f"Anmeldefenster: Port {port} auf {host} nicht verfügbar ({exc}) - neuer Versuch alle "
                    f"{int(RETRY_SECONDS)} s")
                warned = True
            time.sleep(RETRY_SECONDS)
            continue
        log(f"Anmeldefenster im Spiele-WLAN: http://{host}:{port}/ leitet zum Spiel weiter")
        server.serve_forever()


def start(host: str, port: int, target: Callable[[], str], log: Callable[[str], None] = print) -> threading.Thread:
    thread = threading.Thread(target=run, args=(host, port, target, log), daemon=True, name="captive-portal")
    thread.start()
    return thread
