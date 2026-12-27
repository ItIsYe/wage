"""Aufrufe von nmcli (NetworkManager) und iw, plus Uebersetzung typischer Fehler.

Alles laeuft ueber subprocess, damit der Dienst nur die Standardbibliothek braucht. In den Tests
wird eine Attrappe mit denselben Methoden verwendet.
"""
from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass

TIMEOUT = 30
_TERSE_SPLIT = re.compile(r"(?<!\\):")


def terse_fields(line: str) -> list[str]:
    """nmcli -t trennt mit ':' und maskiert enthaltene Doppelpunkte als '\\:'."""
    return [p.replace("\\:", ":").replace("\\\\", "\\") for p in _TERSE_SPLIT.split(line)]


@dataclass
class Connection:
    name: str
    uuid: str
    type: str
    device: str
    filename: str
    autoconnect: bool


@dataclass
class Device:
    name: str
    type: str
    state: str
    connection: str


@dataclass
class ScanEntry:
    ssid: str
    channel: int
    signal: int
    security: str


@dataclass
class Result:
    ok: bool
    output: str


def explain(output: str) -> str:
    """Typische nmcli-/Supplicant-Meldungen in verstaendliche Saetze uebersetzen."""
    o = output or ""
    low = o.lower()
    if "secrets were required" in low or "wrong_key" in low or "no-secrets" in low:
        return "Passwort falsch? Der Router hat die Anmeldung abgelehnt."
    if "no network with ssid" in low or "ssid not found" in low:
        return "WLAN nicht gefunden (Name prüfen, außer Reichweite?)."
    if "ip configuration could not be reserved" in low or ("dhcp" in low and "timeout" in low):
        return "Verbunden, aber keine IP-Adresse erhalten (DHCP des Routers?)."
    if "no suitable device" in low or "not available" in low:
        return "Kein passender WLAN-Adapter verfügbar."
    if "timeout" in low or "timed out" in low:
        return "Zeitüberschreitung beim Verbinden."
    last = o.strip().splitlines()[-1] if o.strip() else ""
    return last or "Unbekannter Fehler"


def parse_phy_info(text: str) -> dict:
    """Auswertung von "iw phy <phy> info" (siehe phy_caps)."""
    ap = False
    in_modes = False
    ch36 = False
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("Supported interface modes"):
            in_modes = True
            continue
        if in_modes:
            if stripped.startswith("* "):
                if stripped[2:].strip() == "AP":
                    ap = True
                continue
            in_modes = False
        if "[36]" in stripped and "MHz" in stripped:
            low = stripped.lower()
            ch36 = "disabled" not in low and "no ir" not in low and "radar" not in low
    return {"ap": ap, "ch36": ch36}


class Nmcli:
    def __init__(self, nmcli: str = "nmcli", iw: str = "iw"):
        self.nmcli = nmcli
        self.iw = iw

    def _run(self, *args: str, timeout: int = TIMEOUT) -> Result:
        try:
            p = subprocess.run([self.nmcli, *args], capture_output=True, text=True, timeout=timeout)
        except (OSError, subprocess.SubprocessError) as e:
            return Result(False, str(e))
        return Result(p.returncode == 0, (p.stdout + p.stderr).strip())

    # --- Lesen ------------------------------------------------------------------------------
    def running(self) -> bool:
        return self._run("-t", "-f", "RUNNING", "general", timeout=10).output.strip() == "running"

    def version(self) -> tuple[int, ...]:
        m = re.search(r"(\d+)\.(\d+)(?:\.(\d+))?", self._run("--version", timeout=10).output)
        return tuple(int(x) for x in m.groups() if x is not None) if m else (0,)

    def connections(self) -> list[Connection]:
        r = self._run("-t", "-f", "NAME,UUID,TYPE,DEVICE,FILENAME,AUTOCONNECT", "connection", "show")
        out = []
        for line in r.output.splitlines() if r.ok else []:
            f = terse_fields(line)
            if len(f) >= 6:
                out.append(Connection(f[0], f[1], f[2], f[3], f[4], f[5].lower() in ("yes", "ja", "true")))
        return out

    def devices(self) -> list[Device]:
        r = self._run("-t", "-f", "DEVICE,TYPE,STATE,CONNECTION", "device")
        out = []
        for line in r.output.splitlines() if r.ok else []:
            f = terse_fields(line)
            if len(f) >= 4:
                out.append(Device(f[0], f[1], f[2], f[3]))
        return out

    def scan(self, ifname: str, rescan: bool = False) -> list[ScanEntry]:
        r = self._run("-t", "-f", "SSID,CHAN,SIGNAL,SECURITY", "device", "wifi", "list", "ifname", ifname,
                      "--rescan", "yes" if rescan else "no")
        out = []
        for line in r.output.splitlines() if r.ok else []:
            f = terse_fields(line)
            if len(f) >= 4 and f[1].isdigit():
                out.append(ScanEntry(f[0], int(f[1]), int(f[2]) if f[2].isdigit() else 0, f[3]))
        return out

    def ip4(self, ifname: str) -> str:
        r = self._run("-g", "IP4.ADDRESS", "device", "show", ifname, timeout=10)
        first = r.output.split("|")[0].strip() if r.ok else ""
        return first.split("/")[0] if first else ""

    def active_signal(self, ifname: str) -> tuple[str, int | None, int | None]:
        """(SSID, Signal %, Kanal) der aktiven WLAN-Verbindung auf ifname."""
        r = self._run("-t", "-f", "ACTIVE,SSID,SIGNAL,CHAN", "device", "wifi", "list", "ifname", ifname, "--rescan", "no")
        for line in r.output.splitlines() if r.ok else []:
            f = terse_fields(line)
            if len(f) >= 4 and f[0].lower() in ("yes", "ja"):
                return f[1], int(f[2]) if f[2].isdigit() else None, int(f[3]) if f[3].isdigit() else None
        return "", None, None

    def stations(self, ifname: str) -> dict[str, int | None]:
        """Am AP angemeldete Geraete: MAC -> Signal in dBm (iw)."""
        try:
            p = subprocess.run([self.iw, "dev", ifname, "station", "dump"], capture_output=True, text=True, timeout=10)
        except (OSError, subprocess.SubprocessError):
            return {}
        result: dict[str, int | None] = {}
        mac = None
        for line in p.stdout.splitlines():
            m = re.match(r"Station ([0-9a-fA-F:]{17})", line)
            if m:
                mac = m.group(1).lower()
                result[mac] = None
                continue
            m = re.match(r"\s*signal:\s*(-?\d+)", line)
            if m and mac:
                result[mac] = int(m.group(1))
        return result

    def phy_caps(self, ifname: str) -> dict:
        """Kann der Adapter ein eigenes WLAN aufmachen (AP), und darf er auf Kanal 36 (5 GHz) senden?

        {"ap": True/False/None, "ch36": True/False}; None = unbekannt (iw fehlt o.ae.)."""
        try:
            with open(f"/sys/class/net/{ifname}/phy80211/name", encoding="ascii") as f:
                phy = f.read().strip()
            p = subprocess.run([self.iw, "phy", phy, "info"], capture_output=True, text=True, timeout=10)
        except (OSError, subprocess.SubprocessError):
            return {"ap": None, "ch36": False}
        return parse_phy_info(p.stdout) if p.returncode == 0 else {"ap": None, "ch36": False}

    def internet(self, ifname: str) -> bool:
        """Kommt man ueber dieses Interface ins Internet? (ein Ping an zwei bekannte Ziele)"""
        for target in ("1.1.1.1", "8.8.8.8"):
            try:
                if subprocess.run(["ping", "-I", ifname, "-c", "1", "-W", "3", target],
                                  capture_output=True, timeout=6).returncode == 0:
                    return True
            except (OSError, subprocess.SubprocessError):
                pass
        return False

    def neighbor_mac(self, ip: str) -> str | None:
        try:
            p = subprocess.run(["ip", "neigh", "show", ip], capture_output=True, text=True, timeout=5)
        except (OSError, subprocess.SubprocessError):
            return None
        m = re.search(r"lladdr ([0-9a-fA-F:]{17})", p.stdout)
        return m.group(1).lower() if m else None

    # --- Aendern ----------------------------------------------------------------------------
    def load(self, path: str) -> Result:
        return self._run("connection", "load", path)

    def reload(self) -> Result:
        return self._run("connection", "reload")

    def up(self, uuid: str, wait: int = 30) -> Result:
        return self._run("--wait", str(wait), "connection", "up", "uuid", uuid, timeout=wait + 15)

    def delete(self, uuid: str) -> Result:
        return self._run("connection", "delete", "uuid", uuid)

    def disable_autoconnect(self, uuid: str) -> Result:
        return self._run("connection", "modify", "uuid", uuid, "connection.autoconnect", "no")

    def device_connect(self, ifname: str, wait: int = 30) -> Result:
        return self._run("--wait", str(wait), "device", "connect", ifname, timeout=wait + 15)
