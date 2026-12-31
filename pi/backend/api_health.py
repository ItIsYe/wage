"""Gesundheit des Pi und Protokolle der Dienste - zur Fehlersuche ohne SSH (Seite "Status").

- GET /api/v1/system/health: Temperatur, Unterspannung/Drosselung, Speicher, SD-Karte, Datenbankgroesse, Laufzeit,
  Strombegrenzung der LEDs und Zustand aller wage-Dienste (aktiv, seit wann, wie oft neu gestartet).
- GET /api/v1/system/logs: letzte Zeilen eines Dienstes aus dem Journal (das Backend darf es lesen:
  SupplementaryGroups=systemd-journal in seiner Unit) oder aus den Protokolldateien unter pi/logs.
"""
from __future__ import annotations

import re
import subprocess
import time

from fastapi import APIRouter, HTTPException

from common import health, ramfile

from .config import DB_PATH, LOG_DIR, PI_ROOT

router = APIRouter(prefix="/api/v1/system", tags=["health"])

SERVICES = {
    "backend": ("wage-pi-backend", "Backend (Weboberfläche, API)"),
    "leds": ("wage-pi-leds", "LEDs"),
    "oled": ("wage-pi-oled", "OLED"),
    "screen": ("wage-pi-screen-save", "Bildschirm / Energiesparen"),
    "network": ("wage-pi-network", "Netzwerk"),
    "games": ("wage-pi-games", "Spiele"),
    "kiosk": ("wage-pi-kiosk", "Kiosk (Pi-Bildschirm)"),
}
LOG_FILES = {"update": ("update.log", "Update"), "network-log": ("network.log", "Netzwerk (Datei)")}
HEALTH_CACHE_SECONDS = 3.0
WARN_CACHE_SECONDS = 10.0
MAX_LOG_LINES = 1000
ERROR_PATTERN = re.compile(r"traceback|error|exception|fehler|failed|degraded|unterspannung|watchdog|killed", re.I)

_cache: dict = {"at": -1e9, "data": None}
_warn_cache: dict = {"at": -1e9, "data": []}


def _systemctl_show(units: list[str]) -> dict[str, dict]:
    """Zustand der Units in einem Aufruf (ohne Sonderrechte)."""
    props = "Id,ActiveState,SubState,ActiveEnterTimestamp,NRestarts,Result,WatchdogUSec"
    try:
        out = subprocess.run(["systemctl", "show", *units, "-p", props, "--no-pager"],
                             capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return {}
    result: dict[str, dict] = {}
    for block in out.strip().split("\n\n"):
        info = dict(line.split("=", 1) for line in block.splitlines() if "=" in line)
        if info.get("Id"):
            result[info["Id"].removesuffix(".service")] = info
    return result


def _services() -> list[dict]:
    shown = _systemctl_show([unit for unit, _ in SERVICES.values()])
    out = []
    for key, (unit, label) in SERVICES.items():
        info = shown.get(unit, {})
        try:
            restarts = int(info.get("NRestarts") or 0)
        except ValueError:
            restarts = 0
        out.append({"key": key, "unit": unit, "label": label,
                    "active": info.get("ActiveState", "unbekannt"), "sub": info.get("SubState", ""),
                    "since": info.get("ActiveEnterTimestamp", ""), "restarts": restarts,
                    "result": info.get("Result", ""),
                    "watchdog": info.get("WatchdogUSec", "0") not in ("0", "infinity", "")})
    return out


def _db_size_mb() -> float:
    total = 0
    for suffix in ("", "-wal", "-shm"):
        try:
            total += (DB_PATH.parent / (DB_PATH.name + suffix)).stat().st_size
        except OSError:
            pass
    return round(total / 1e6, 1)


def health_warnings() -> list[str]:
    """Nur die Hinweise (fuer den Status-Stream aller Seiten), hoechstens alle 10 s neu ermittelt."""
    now = time.monotonic()
    if now - _warn_cache["at"] >= WARN_CACHE_SECONDS:
        throttle = health.decode_throttled(health.throttled())
        _warn_cache["data"] = health.warnings(throttle, health.cpu_temp_c(), health.memory(), health.disk(PI_ROOT))
        _warn_cache["at"] = now
    return _warn_cache["data"]


@router.get("/health")
def system_health():
    now = time.monotonic()
    if _cache["data"] is not None and now - _cache["at"] < HEALTH_CACHE_SECONDS:
        return _cache["data"]
    throttle = health.decode_throttled(health.throttled())
    temp, mem, sd = health.cpu_temp_c(), health.memory(), health.disk(PI_ROOT)
    base = health.warnings(throttle, temp, mem, sd)
    warnings = list(base)
    services = _services()
    for s in services:
        if s["active"] not in ("active", "unbekannt") and s["key"] != "kiosk":
            warnings.append(f"Dienst „{s['label']}“ läuft nicht ({s['active']})")
    led = ramfile.read_json(ramfile.LED_POWER_FILE, max_age=30)
    data = {
        "temp_c": temp,
        "throttle": throttle,
        "memory": mem,
        "sd": sd,
        "db_size_mb": _db_size_mb(),
        "uptime_s": health.uptime_s(),
        "load": health.load_avg(),
        "led_power": led,
        "services": services,
        "warnings": warnings,
    }
    _warn_cache.update(at=now, data=base)
    _cache.update(at=now, data=data)
    return data


def _journal(unit: str, lines: int) -> tuple[list[str], str]:
    try:
        done = subprocess.run(["journalctl", "-u", unit, "-n", str(lines), "--no-pager", "-o", "short-iso", "-q"],
                              capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError) as exc:
        return [], f"journalctl nicht verfügbar: {exc}"
    out = [line for line in done.stdout.splitlines() if line.strip()]
    hint = ""
    if not out:
        hint = ("Keine Einträge lesbar. Das Backend liest das Journal über die Gruppe systemd-journal (steht in "
                "seiner Unit, wirkt nach dem Update mit Neustart)." + (f" Meldung: {done.stderr.strip()}"
                                                                      if done.stderr.strip() else ""))
    return out, hint


def _logfile(name: str, lines: int) -> tuple[list[str], str]:
    path = LOG_DIR / name
    try:
        with path.open("rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - 400 * lines))
            text = f.read().decode("utf-8", errors="replace")
    except OSError:
        return [], f"{name} gibt es (noch) nicht."
    return text.splitlines()[-lines:], ""


@router.get("/logs")
def system_logs(service: str = "leds", lines: int = 200, errors_only: bool = False):
    lines = max(10, min(MAX_LOG_LINES, int(lines)))
    if service in SERVICES:
        unit, label = SERVICES[service]
        out, hint = _journal(unit, lines if not errors_only else MAX_LOG_LINES)
    elif service in LOG_FILES:
        name, label = LOG_FILES[service]
        out, hint = _logfile(name, lines if not errors_only else MAX_LOG_LINES)
    else:
        raise HTTPException(status_code=400, detail="Unbekannter Dienst.")
    if errors_only:
        out = [line for line in out if ERROR_PATTERN.search(line)][-lines:]
    return {"service": service, "label": label, "lines": out, "hint": hint,
            "sources": [{"key": k, "label": v[1]} for k, v in {**SERVICES, **LOG_FILES}.items()]}
