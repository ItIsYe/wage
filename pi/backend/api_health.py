"""Gesundheit des Pi und Protokolle der Dienste - zur Fehlersuche ohne SSH (Seite "Status").

- GET /api/v1/system/health: Temperatur, Unterspannung/Drosselung, Speicher, SD-Karte, Datenbankgroesse, Laufzeit,
  Strombegrenzung der LEDs und Zustand aller wage-Dienste (aktiv, seit wann, wie oft neu gestartet).
- GET /api/v1/system/logs: letzte Zeilen eines Dienstes aus dem Journal (das Backend darf es lesen:
  SupplementaryGroups=systemd-journal in seiner Unit) oder aus den Protokolldateien unter pi/logs.
"""
from __future__ import annotations

import json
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
    props = "Id,ActiveState,SubState,ActiveEnterTimestamp,ActiveEnterTimestampMonotonic,NRestarts,Result,WatchdogUSec"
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
        try:   # Mikrosekunden seit dem Systemstart, als der Dienst zuletzt "aktiv" wurde (0 = nie)
            started_after = round(int(info.get("ActiveEnterTimestampMonotonic") or 0) / 1e6, 1) or None
        except ValueError:
            started_after = None
        out.append({"key": key, "unit": unit, "label": label,
                    "active": info.get("ActiveState", "unbekannt"), "sub": info.get("SubState", ""),
                    "since": info.get("ActiveEnterTimestamp", ""), "restarts": restarts,
                    "result": info.get("Result", ""), "started_after_s": started_after,
                    "watchdog": info.get("WatchdogUSec", "0") not in ("0", "infinity", "")})
    return out


_boot_cache: dict = {}


def boot_times() -> dict | None:
    """Dauer des Systemstarts laut systemd-analyze (aendert sich bis zum naechsten Start nicht: einmal ermittelt).
    {"total_s", "kernel_s", "userspace_s", "graphical_s"}; None, solange der Start nicht fertig ist."""
    if _boot_cache.get("data"):
        return _boot_cache["data"]
    try:
        out = subprocess.run(["systemd-analyze", "time"], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    data = parse_boot_times(out)
    if data:
        _boot_cache["data"] = data
    return data


def _seconds(text: str) -> float | None:
    """systemd-Zeitangabe wie "1min 3.5s", "812ms" oder "25.102s" in Sekunden."""
    total, found = 0.0, False
    for value, unit in re.findall(r"([\d.]+)(min|ms|s|h)\b", text):
        found = True
        total += float(value) * {"h": 3600, "min": 60, "s": 1, "ms": 0.001}[unit]
    return round(total, 1) if found else None


def parse_boot_times(out: str) -> dict | None:
    m = re.search(r"Startup finished in (.+?)=\s*([^\n]+)", out)
    if not m:
        return None
    parts = {name: _seconds(value) for value, name in re.findall(r"([\d.]+(?:min|ms|s|h)(?: [\d.]+(?:min|ms|s))*) \((\w+)\)", m.group(1))}
    g = re.search(r"graphical\.target reached after (.+?) in userspace", out)
    return {"total_s": _seconds(m.group(2)), "kernel_s": parts.get("kernel"), "userspace_s": parts.get("userspace"),
            "graphical_s": _seconds(g.group(1)) if g else None}


def _db_size_mb() -> float:
    total = 0
    for suffix in ("", "-wal", "-shm"):
        try:
            total += (DB_PATH.parent / (DB_PATH.name + suffix)).stat().st_size
        except OSError:
            pass
    return round(total / 1e6, 1)


def health_warning_items() -> list[tuple[str, str]]:
    """Hinweise mit Schluessel (fuer den Status-Stream aller Seiten), hoechstens alle 10 s neu ermittelt."""
    now = time.monotonic()
    if now - _warn_cache["at"] >= WARN_CACHE_SECONDS:
        throttle = health.decode_throttled(health.throttled())
        _warn_cache["data"] = health.warning_items(throttle, health.cpu_temp_c(), health.memory(), health.disk(PI_ROOT))
        _warn_cache["at"] = now
    return _warn_cache["data"]


def health_warnings() -> list[str]:
    return [text for _, text in health_warning_items()]


# === Quittieren ===
# Der Hinweis oben auf allen Seiten laesst sich quittieren (z.B. "Seit dem Start gab es Unterspannung" bleibt sonst
# bis zum naechsten Neustart stehen). Gilt fuer alle Geraete und bis zum Neustart des Pi; ein neuer, anderer Hinweis
# (z.B. Unterspannung *jetzt* nach "seit dem Start") erscheint wieder. Unter Status -> Gesundheit steht weiter alles.
K_WARN_ACK = "health_warnings_ack"


def acked_keys(raw: str | None) -> set[str]:
    from common import mode as mode_mod
    try:
        data = json.loads(raw or "{}")
    except ValueError:
        return set()
    if not isinstance(data, dict) or data.get("boot") != mode_mod.current_boot_id():
        return set()                                    # vom letzten Start: gilt nicht mehr
    return {str(k) for k in data.get("keys") or [] if isinstance(k, str)}


def banner_warnings(raw_ack: str | None) -> list[str]:
    """Hinweise fuer das Banner: ohne die quittierten."""
    acked = acked_keys(raw_ack)
    return [text for key, text in health_warning_items() if key not in acked]


@router.post("/health/ack")
def ack_health_warnings():
    """Alle gerade angezeigten Hinweise quittieren (bis zum Neustart des Pi)."""
    from common import mode as mode_mod
    from common.state import read_value, write_values

    from .database import connection
    keys = {key for key, _ in health_warning_items()}
    for key in list(keys):
        keys.update(health.ACK_IMPLIES.get(key, ()))
    with connection() as conn:
        keys |= acked_keys(read_value(conn, K_WARN_ACK))
        write_values(conn, {K_WARN_ACK: json.dumps({"boot": mode_mod.current_boot_id(), "keys": sorted(keys)})})
    from . import api_status
    api_status.invalidate_cache()                      # Status-Stream zeigt es gleich ohne den Hinweis
    return {"ok": True, "acked": sorted(keys)}


def _games_mode() -> bool:
    from common import mode as mode_mod

    from .database import connection
    with connection() as conn:
        return mode_mod.get_mode(conn) == mode_mod.MODE_GAMES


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
    games_mode = _games_mode()
    for s in services:
        if s["key"] == "games" and not games_mode and s["active"] in ("inactive", "deactivating"):
            s["note"] = "startet im Spiele-Modus"
            continue
        if s["active"] not in ("active", "activating", "unbekannt") and s["key"] != "kiosk":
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
        "boot": boot_times(),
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
