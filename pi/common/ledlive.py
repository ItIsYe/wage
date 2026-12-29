"""Live-Bild der LEDs fuer die Oberflaeche (LED-Konfiguration -> 3D-Ansicht "Live").

Der LED-Dienst (root) schreibt sein aktuelles Bild nur, solange jemand zuschaut: das Backend (Benutzer
wage) beruehrt bei jeder Abfrage die Anfrage-Datei, der LED-Dienst schreibt dann hoechstens 5x pro Sekunde
die Bild-Datei. Beides liegt im Arbeitsspeicher (/dev/shm), nicht auf der SD-Karte.
"""
from __future__ import annotations

import json
import os
import tempfile
import time
from pathlib import Path

REQUEST_TTL_SECONDS = 6.0
WRITE_EVERY_SECONDS = 0.2


def runtime_dir() -> Path:
    env = os.getenv("WAGE_PI_RUNTIME_DIR")
    if env:
        return Path(env)
    shm = Path("/dev/shm")
    return shm if shm.is_dir() else Path(tempfile.gettempdir())


def request_file() -> Path:
    return runtime_dir() / "wage-led-live.req"


def frame_file() -> Path:
    return runtime_dir() / "wage-led-live.json"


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
    path = frame_file()
    try:
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".wage-led-live.")
        with os.fdopen(fd, "w") as f:
            json.dump(data, f)
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except OSError:
        pass


def read_frame(max_age: float = 3.0) -> dict | None:
    try:
        data = json.loads(frame_file().read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or time.time() - float(data.get("at", 0)) > max_age:
        return None
    return data
