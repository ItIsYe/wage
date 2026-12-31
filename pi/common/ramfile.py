"""Kleine Zustandsdateien im Arbeitsspeicher (/dev/shm) statt in der Datenbank auf der SD-Karte.

Fuer Werte, die sich oft aendern und nach einem Neustart ohnehin neu entstehen: Energiesparzustand, erkannte
Eingabegeraete, Gesundheitswerte, Live-Bild der LEDs. Die Dienste laufen als root oder wage; die Dateien sind
fuer alle lesbar (0644) und werden atomar ersetzt (nie halb geschrieben gelesen). Ausnahme: das Passwort fuer
"WLAN testen" (0600, nur Backend und root; der Netzwerkdienst loescht die Datei nach dem Lesen).
"""
from __future__ import annotations

import json
import os
import tempfile
import time
from pathlib import Path

# Dateinamen (geschrieben von ... / gelesen vom Backend)
SCREEN_INPUT_FILE = "wage-screen-input.json"   # Bildschirm-Dienst: Eingabegeraete, letzte Bedienung, DDC
LED_POWER_FILE = "wage-led-power.json"         # LED-Dienst: Strombegrenzung, Unterspannung
WIFI_TEST_FILE = "wage-network-test.json"      # Backend -> Netzwerkdienst: Passwort fuer "WLAN testen" (0600)


def runtime_dir() -> Path:
    env = os.getenv("WAGE_PI_RUNTIME_DIR")
    if env:
        return Path(env)
    shm = Path("/dev/shm")
    return shm if shm.is_dir() else Path(tempfile.gettempdir())


def path(name: str) -> Path:
    return runtime_dir() / name


def write_json(name: str, data: dict, mode: int = 0o644) -> bool:
    """Atomar schreiben; "at" (Unix-Zeit) wird ergaenzt, falls nicht gesetzt. mode 0o600 fuer Geheimes."""
    target = path(name)
    payload = {"at": time.time(), **data}
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=f".{name}.")
        try:
            with os.fdopen(fd, "w") as f:
                json.dump(payload, f, ensure_ascii=False)
            os.chmod(tmp, mode)
            os.replace(tmp, target)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        return True
    except OSError:
        return False


def remove(name: str) -> None:
    try:
        path(name).unlink()
    except OSError:
        pass


def read_json(name: str, max_age: float | None = None) -> dict | None:
    """Inhalt der Datei; None, wenn sie fehlt, kaputt ist oder aelter als max_age Sekunden."""
    try:
        data = json.loads(path(name).read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    if max_age is not None:
        try:
            if time.time() - float(data.get("at", 0)) > max_age:
                return None
        except (TypeError, ValueError):
            return None
    return data
