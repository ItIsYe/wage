"""Live-Bild der LEDs fuer die Oberflaeche (LED-Konfiguration -> 3D-Ansicht "Live").

Der LED-Dienst (root) schreibt sein aktuelles Bild nur, solange jemand zuschaut: das Backend (Benutzer
wage) beruehrt bei jeder Abfrage die Anfrage-Datei, der LED-Dienst schreibt dann hoechstens 5x pro Sekunde
die Bild-Datei. Beides liegt im Arbeitsspeicher (/dev/shm), nicht auf der SD-Karte.
"""
from __future__ import annotations

import os
import time
from pathlib import Path

from common import ramfile

REQUEST_TTL_SECONDS = 6.0
WRITE_EVERY_SECONDS = 0.2
FRAME_NAME = "wage-led-live.json"


def runtime_dir() -> Path:
    return ramfile.runtime_dir()


def request_file() -> Path:
    return runtime_dir() / "wage-led-live.req"


def frame_file() -> Path:
    return ramfile.path(FRAME_NAME)


def request_live() -> None:
    """Vom Backend: "jemand schaut zu" (Zeitstempel der Datei zaehlt)."""
    path = request_file()
    try:
        path.touch()
        os.utime(path, None)
    except OSError:
        pass


def live_requested(now: float | None = None) -> bool:
    try:
        age = (now or time.time()) - request_file().stat().st_mtime
    except OSError:
        return False
    return age <= REQUEST_TTL_SECONDS


def write_frame(colors: list, brightness: int, status: str, limit: dict | None = None) -> None:
    """Vom LED-Dienst: aktuelles Bild atomar schreiben (Farben wie an den Streifen gegeben, 0..255).

    limit: Strombegrenzung {"target": gewuenschte Helligkeit, "applied": tatsaechliche, "ma": geschaetzter Strom,
    "max": erlaubter Strom} - damit die Oberflaeche zeigen kann, wenn ein Regler wegen der Begrenzung nichts aendert."""
    data = {
        "at": time.time(),
        "brightness": int(brightness),
        "status": status,
        "rgb": "".join(f"{r:02x}{g:02x}{b:02x}" for r, g, b in colors),
    }
    if limit:
        data["limit"] = limit
    ramfile.write_json(FRAME_NAME, data)


def read_frame(max_age: float = 3.0) -> dict | None:
    return ramfile.read_json(FRAME_NAME, max_age)
