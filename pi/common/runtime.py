"""Gemeinsame Hilfsfunktionen fuer Backend und Hintergrunddienste (LED, OLED, Screen-Save).

Vorher gab es IP-Ermittlung und Zeitstempel-Parsing mehrfach, mit leicht unterschiedlichem Verhalten.
Besonders Zeitstempel ohne Zeitzone (z.B. aus sqlite datetime('now')) fuehrten zu einem TypeError beim
Vergleich mit aware-Zeiten, den die Dienste still als "kein Power-Save" werteten.
"""
from __future__ import annotations

import os
import socket
import subprocess
import time
from datetime import datetime, UTC

_IP_CACHE_TTL = 30.0  # Sekunden


def parse_ts(value: str | None) -> datetime | None:
    """ISO-Zeitstempel -> aware datetime (UTC). Werte ohne Zeitzone gelten als UTC. Ungueltig -> None."""
    if not value:
        return None
    text = str(value).strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def seconds_since(value: str | None) -> float | None:
    """Sekunden seit dem Zeitstempel; None, wenn er fehlt oder ungueltig ist."""
    parsed = parse_ts(value)
    if parsed is None:
        return None
    return (datetime.now(UTC) - parsed).total_seconds()


def seconds_since_latest(*values: str | None) -> float | None:
    """Sekunden seit dem juengsten der Zeitstempel (z.B. letzter Lauf / letzte Bedienung); None, wenn keiner gilt."""
    ages = [a for a in (seconds_since(v) for v in values) if a is not None]
    return min(ages) if ages else None


# Verbindungsname des Waage-WLANs (AP) im NetworkManager, siehe network/profiles.py AP_ID
AP_CONNECTION = "wage-net-ap"
# Spiele-WLAN (AP auf dem USB-Stick im Spiele-Modus), siehe network/profiles.py GAMES_ID
GAMES_CONNECTION = "wage-games-ap"
# Reihenfolge fuer "die" Adresse (QR-Code auf dem OLED): Handys und Laptops sind meist im Hausnetz,
# das Waage-WLAN erreicht nur, wer sich dort einbucht
_KIND_ORDER = {"lan": 0, "wifi": 1, "games": 2, "ap": 3, "other": 4}
_KIND_LABEL = {"lan": "LAN", "wifi": "WLAN", "games": "Spiele-WLAN", "ap": "Waage-WLAN"}
_addr_cache: list[dict] = []
_addr_cache_at: float = 0.0


def _parse_nmcli_devices(out: str) -> list[dict]:
    """Ausgabe von nmcli -t -f GENERAL.DEVICE,GENERAL.TYPE,GENERAL.CONNECTION,IP4.ADDRESS device show."""
    devices: list[dict] = []
    for line in out.splitlines():
        key, _, value = line.partition(":")
        value = value.replace("\\:", ":").strip()
        if key == "GENERAL.DEVICE":
            devices.append({"device": value, "type": "", "connection": "", "ips": []})
        elif devices and key == "GENERAL.TYPE":
            devices[-1]["type"] = value
        elif devices and key == "GENERAL.CONNECTION":
            devices[-1]["connection"] = value
        elif devices and key.startswith("IP4.ADDRESS") and value:
            devices[-1]["ips"].append(value.split("/")[0])
    result = []
    for d in devices:
        if d["type"] == "loopback":
            continue
        if d["type"] == "ethernet":
            kind = "lan"
        elif d["type"] == "wifi":
            kind = {AP_CONNECTION: "ap", GAMES_CONNECTION: "games"}.get(d["connection"], "wifi")
        else:
            kind = "other"
        for ip in d["ips"]:
            if not ip.startswith("127."):
                result.append({"kind": kind, "label": _KIND_LABEL.get(kind, d["device"]),
                               "device": d["device"], "ip": ip})
    result.sort(key=lambda a: _KIND_ORDER[a["kind"]])  # stabil: innerhalb einer Art bleibt die nmcli-Reihenfolge
    return result


def get_pi_addresses() -> list[dict]:
    """IPv4-Adressen des Pi je Netz ({kind, label, device, ip}), sortiert: LAN, WLAN ueber den Stick,
    Spiele-WLAN, Waage-WLAN, Rest. 30 s gecacht. Ohne NetworkManager: hostname -I (Art unbekannt)."""
    global _addr_cache, _addr_cache_at
    if _addr_cache and (time.monotonic() - _addr_cache_at) < _IP_CACHE_TTL:
        return list(_addr_cache)
    addrs: list[dict] = []
    try:
        out = subprocess.check_output(
            ["nmcli", "-t", "-f", "GENERAL.DEVICE,GENERAL.TYPE,GENERAL.CONNECTION,IP4.ADDRESS", "device", "show"],
            text=True, timeout=3)
        addrs = _parse_nmcli_devices(out)
    except (OSError, subprocess.SubprocessError):
        pass
    if not addrs:
        try:
            out = subprocess.check_output(["hostname", "-I"], text=True, timeout=3)
            addrs = [{"kind": "other", "label": "IP", "device": "", "ip": a}
                     for a in out.split() if "." in a and not a.startswith("127.")]
        except (OSError, subprocess.SubprocessError):
            pass
    if addrs:
        _addr_cache, _addr_cache_at = addrs, time.monotonic()
    return list(addrs)


def get_pi_ip() -> str:
    """Die passendste IPv4-Adresse des Pi fuer Handy/Browser (siehe get_pi_addresses), sonst 127.0.0.1.

    Vorher war es die erste Adresse in der Ausgabe von nmcli - ohne LAN-Kabel je nach Startreihenfolge
    der WLAN-Adapter auch die des Waage-WLANs, die vom Hausnetz aus nicht erreichbar ist."""
    addrs = get_pi_addresses()
    return addrs[0]["ip"] if addrs else "127.0.0.1"


class ServiceStop(SystemExit):
    """Wird vom SIGTERM-Handler der Dienste ausgelöst (Dienst wird gestoppt / Pi fährt herunter).
    Abgeleitet von SystemExit, damit die 'except Exception'-Blöcke der Hauptschleifen sie nicht schlucken."""


def install_stop_handler() -> None:
    """SIGTERM in ServiceStop umwandeln. Ohne Handler beendet SIGTERM den Prozess sofort: die LEDs
    behielten ihre letzte Farbe und das OLED sein letztes Bild, auch nach dem Herunterfahren
    (beim Pi bleibt die Versorgung nach dem Halt meist an)."""
    import signal

    def _raise(signum, frame):
        raise ServiceStop(0)

    signal.signal(signal.SIGTERM, _raise)


def system_stop_kind() -> str | None:
    """'reboot' oder 'poweroff', wenn das System gerade neu startet bzw. herunterfährt; sonst None
    (z.B. nur der Dienst wird neu gestartet, etwa beim Update)."""
    try:
        jobs = subprocess.run(["systemctl", "list-jobs", "--no-legend"], capture_output=True, text=True, timeout=3).stdout
    except (OSError, subprocess.SubprocessError):
        jobs = ""
    if "reboot.target" in jobs:
        return "reboot"
    if "poweroff.target" in jobs or "halt.target" in jobs:
        return "poweroff"
    try:
        state = subprocess.run(["systemctl", "is-system-running"], capture_output=True, text=True, timeout=3).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        state = ""
    return "poweroff" if state == "stopping" else None


def sd_notify(message: str) -> bool:
    """Nachricht an systemd (NOTIFY_SOCKET), z.B. "WATCHDOG=1". Ohne systemd (Tests, Entwicklung): nichts."""
    addr = os.environ.get("NOTIFY_SOCKET")
    if not addr:
        return False
    if addr.startswith("@"):
        addr = "\0" + addr[1:]          # abstrakter Socket
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
            s.connect(addr)
            s.sendall(message.encode())
        return True
    except OSError:
        return False


class Watchdog:
    """systemd-Watchdog (WatchdogSec= in der Unit). Die Hauptschleife ruft ping() in jedem Durchlauf; gemeldet wird
    hoechstens alle WatchdogSec/3. Bleibt die Schleife haengen (I2C-Bus, LED-Treiber, gesperrte Datenbank), startet
    systemd den Dienst neu - vorher lief er weiter, tat aber nichts mehr (Restart=always greift nur bei Absturz)."""

    def __init__(self, environ: dict | None = None, clock=time.monotonic):
        env = os.environ if environ is None else environ
        try:
            usec = int(env.get("WATCHDOG_USEC") or 0)
        except ValueError:
            usec = 0
        pid = env.get("WATCHDOG_PID")
        mine = not pid or pid == str(os.getpid())
        self.interval = usec / 1e6 / 3 if usec > 0 and mine else 0.0
        self.clock = clock
        self._last = -1e18

    @property
    def enabled(self) -> bool:
        return self.interval > 0

    def ping(self) -> None:
        if not self.enabled:
            return
        now = self.clock()
        if now - self._last >= self.interval:
            self._last = now
            sd_notify("WATCHDOG=1")
