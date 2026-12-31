"""NetworkManager-Profile als Keyfiles (Soll-Inhalt).

Der Dienst erzeugt den kompletten Inhalt jedes Profils und vergleicht ihn mit der Datei auf der
Platte. Nur bei einem Unterschied wird geschrieben und neu aktiviert - so bleibt der AP der Waage
unberuehrt, wenn sich nur die WLAN-Liste des Sticks aendert.
"""
from __future__ import annotations

import re
import uuid
from dataclasses import dataclass

from .adapters import Adapter
from .settings import NetworkSettings, WifiNetwork

AP_ID = "wage-net-ap"
WIFI_PREFIX = "wage-wlan-"
AP_FILE = f"{AP_ID}.nmconnection"
GAMES_ID = "wage-games-ap"          # Spiele-WLAN auf dem USB-Stick (nur im Spiele-Modus)
GAMES_FILE = f"{GAMES_ID}.nmconnection"
_NS = uuid.UUID("5d0c5a52-6f1e-4d8e-9f6b-7761676e6574")
_SAFE_SSID = re.compile(r"^[A-Za-z0-9 _.,:!#%&()+@=\-]+$")


@dataclass(frozen=True)
class Profile:
    id: str
    uuid: str
    filename: str
    text: str


def profile_uuid(conn_id: str) -> str:
    """Feste UUID je Profil: gleicher Inhalt erzeugt die gleiche Datei."""
    return str(uuid.uuid5(_NS, conn_id))


def wifi_id(net: WifiNetwork) -> str:
    return f"{WIFI_PREFIX}{net.id}"


def _escape(value: str) -> str:
    """Wert fuer eine GKeyFile-Zeile (so liest NetworkManager Keyfiles)."""
    out = value.replace("\\", "\\\\").replace("\n", "\\n").replace("\t", "\\t").replace("\r", "\\r")
    if out.startswith(" "):
        out = "\\s" + out[1:]
    return out


_UNESCAPE = {"s": " ", "n": "\n", "t": "\t", "r": "\r", "\\": "\\"}


def _unescape(value: str) -> str:
    out, i = [], 0
    while i < len(value):
        if value[i] == "\\" and i + 1 < len(value):
            out.append(_UNESCAPE.get(value[i + 1], value[i:i + 2]))
            i += 2
        else:
            out.append(value[i])
            i += 1
    return "".join(out)


def psk_of(text: str | None) -> str:
    """Passwort (psk) aus einem Keyfile; "" wenn keins. Rueckweg, falls secrets.json verloren ging: die
    installierten Profile (root, 0600) enthalten das zuletzt angewendete Passwort."""
    section = ""
    for line in (text or "").splitlines():
        line = line.lstrip()
        if line.startswith("[") and line.rstrip().endswith("]"):
            section = line.strip()[1:-1]
        elif section == "wifi-security" and "=" in line and not line.startswith("#"):
            key, value = line.split("=", 1)
            if key.strip() == "psk":
                return _unescape(value.lstrip())
    return ""


def _ssid(ssid: str) -> str:
    """SSID als Klartext, wenn eindeutig lesbar; sonst als Byte-Liste (z.B. Umlaute, Semikolon, nur Ziffern)."""
    if _SAFE_SSID.match(ssid) and not ssid.isdigit() and ssid == ssid.strip():
        return ssid
    return "".join(f"{b};" for b in ssid.encode("utf-8"))


def render(sections: list[tuple[str, list[tuple[str, str]]]]) -> str:
    lines: list[str] = []
    for name, items in sections:
        if lines:
            lines.append("")
        lines.append(f"[{name}]")
        lines.extend(f"{k}={v}" for k, v in items)
    return "\n".join(lines) + "\n"


def _binding(adapter: Adapter, bind_by_name: bool) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """(Eintraege fuer [connection], Eintraege fuer [wifi]): bevorzugt die feste MAC."""
    if adapter.mac and not bind_by_name:
        return [], [("mac-address", adapter.mac)]
    return [("interface-name", adapter.name)], []


def ap_profile(s: NetworkSettings, adapter: Adapter, channel: int, dhcp: tuple[str, str] | None,
               bind_by_name: bool = False) -> Profile:
    """AP fuer die Waage: 2,4 GHz (der ESP32 kann nur 2,4 GHz), WPA2-PSK/CCMP, PMF wie bisher.

    dhcp: Bereich fuer ipv4.shared-dhcp-range (NetworkManager >= 1.52), sonst None (dnsmasq-Datei).
    """
    conn_extra, wifi_extra = _binding(adapter, bind_by_name)
    ipv4 = [("address1", f"{s.ap_ip}/24"), ("method", "shared")]
    if dhcp:
        ipv4.append(("shared-dhcp-range", f"{dhcp[0]},{dhcp[1]}"))
    text = render([
        ("connection", [
            ("id", AP_ID), ("uuid", profile_uuid(AP_ID)), ("type", "wifi"),
            ("autoconnect", "true"), ("autoconnect-priority", "100"), ("autoconnect-retries", "0"),
            *conn_extra,
        ]),
        ("wifi", [("band", "bg"), ("channel", str(channel)), *wifi_extra, ("mode", "ap"), ("ssid", _ssid(s.ap_ssid))]),
        ("wifi-security", [
            ("group", "ccmp;"), ("key-mgmt", "wpa-psk"), ("pairwise", "ccmp;"),
            ("pmf", s.ap_pmf if s.ap_pmf in ("0", "1", "2", "3") else "0"),
            ("proto", "rsn;"), ("psk", _escape(s.ap_password)),
        ]),
        ("ipv4", ipv4),
        ("ipv6", [("method", "disabled")]),
    ])
    return Profile(AP_ID, profile_uuid(AP_ID), AP_FILE, text)


def games_ap_profile(ssid: str, password: str, ip: str, adapter: Adapter, band: str, channel: int,
                     bind_by_name: bool = False) -> Profile:
    """Spiele-WLAN auf dem USB-Stick: WPA2-PSK, band "a" (5 GHz, stoert die Waage nicht) oder "bg"."""
    conn_extra, wifi_extra = _binding(adapter, bind_by_name)
    text = render([
        ("connection", [
            ("id", GAMES_ID), ("uuid", profile_uuid(GAMES_ID)), ("type", "wifi"),
            ("autoconnect", "true"), ("autoconnect-priority", "100"), ("autoconnect-retries", "0"),
            *conn_extra,
        ]),
        ("wifi", [("band", band), ("channel", str(channel)), *wifi_extra, ("mode", "ap"), ("ssid", _ssid(ssid))]),
        ("wifi-security", [
            ("group", "ccmp;"), ("key-mgmt", "wpa-psk"), ("pairwise", "ccmp;"), ("pmf", "1"),
            ("proto", "rsn;"), ("psk", _escape(password)),
        ]),
        ("ipv4", [("address1", f"{ip}/24"), ("method", "shared")]),
        ("ipv6", [("method", "disabled")]),
    ])
    return Profile(GAMES_ID, profile_uuid(GAMES_ID), GAMES_FILE, text)


def resolve_security(net: WifiNetwork, scan_security: str | None) -> str:
    """wpa-psk, sae oder open. "auto": ohne Passwort offen; mit Passwort WPA2, nur bei reinem WPA3 SAE."""
    if net.security != "auto":
        return net.security
    if not net.password:
        return "open"
    sec = (scan_security or "").upper()
    if "WPA3" in sec and "WPA2" not in sec and "WPA1" not in sec:
        return "sae"
    return "wpa-psk"


def wifi_profile(net: WifiNetwork, priority: int, adapter: Adapter, scan_security: str | None = None,
                 bind_by_name: bool = False) -> Profile:
    """WLAN aus der Liste fuer den USB-Stick. Versucht es endlos neu (NetworkManager gibt sonst nach
    4 Fehlversuchen auf und sperrt das automatische Verbinden fuer 5 Minuten)."""
    conn_id = wifi_id(net)
    conn_extra, wifi_extra = _binding(adapter, bind_by_name)
    security = resolve_security(net, scan_security)
    wifi = [*([("hidden", "true")] if net.hidden else []), *wifi_extra, ("mode", "infrastructure"),
            ("powersave", "2"), ("ssid", _ssid(net.ssid))]
    sections: list[tuple[str, list[tuple[str, str]]]] = [
        ("connection", [
            ("id", conn_id), ("uuid", profile_uuid(conn_id)), ("type", "wifi"),
            ("autoconnect", "true" if net.autoconnect else "false"),
            ("autoconnect-priority", str(priority)), ("autoconnect-retries", "0"),
            *conn_extra,
        ]),
        ("wifi", wifi),
    ]
    if security != "open":
        sections.append(("wifi-security", [("key-mgmt", security), ("psk", _escape(net.password))]))
    sections += [("ipv4", [("method", "auto")]), ("ipv6", [("method", "auto")])]
    return Profile(conn_id, profile_uuid(conn_id), f"{conn_id}.nmconnection", render(sections))


def channel_of(text: str | None) -> int | None:
    """Kanal aus einem vorhandenen AP-Keyfile (auch aus Profilen des alten Skripts)."""
    if not text:
        return None
    in_wifi = False
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("["):
            in_wifi = line in ("[wifi]", "[802-11-wireless]")
        elif in_wifi and line.startswith("channel="):
            try:
                return int(line.split("=", 1)[1])
            except ValueError:
                return None
    return None
