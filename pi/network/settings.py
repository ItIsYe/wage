"""Netzwerk-Einstellungen: Datenmodell, Pruefung und Speicherung in app_state.

Gemeinsam genutzt vom Backend (Weboberflaeche) und vom Netzwerkdienst, damit es nur eine Stelle
gibt, die festlegt, was gueltig ist. Nur Standardbibliothek: der Dienst laeuft mit dem System-Python.

Passwoerter (Waage-WLAN, Haus-WLANs) stehen NICHT in der Datenbank, sondern in secrets.json daneben
(common/secretstore.py): die Datenbank landet in jeder Sicherung. load()/save() und applied_json()/
applied_from_json() setzen beides zusammen. Passwoerter aus aelteren Versionen verschiebt move_secrets_out().
"""
from __future__ import annotations

import ipaddress
import json
import secrets
import sqlite3
from pathlib import Path
from dataclasses import asdict, dataclass, field

from common import secretstore
from common.state import read_keys, read_value, write_values

MODES = ("ap", "ap_client")
MODE_LABELS = {
    "ap": "Nur Waage-WLAN",
    "ap_client": "Waage-WLAN + WLAN über USB-Stick",
}
AP_CHANNELS = ("auto", "1", "6", "11")   # nur nicht ueberlappende Kanaele, die jeder ESP32 kann
SECURITY_CHOICES = ("auto", "wpa-psk", "sae", "open")
SCALE_IP_DEFAULT_HOST = 100              # Standard-IP der Waage im AP-Netz (.100)
SETTINGS_VERSION = "3"

# Schluessel in app_state
K_MODE, K_AP_SSID, K_AP_PASSWORD, K_AP_IP = "network_mode", "ap_ssid", "ap_password", "ap_ip"
K_AP_CHANNEL, K_AP_PMF, K_WIFI = "ap_channel", "ap_pmf", "wifi_networks"
K_WIFI_SELECTED = "wifi_selected"   # ID des WLANs, mit dem sich der Stick verbindet ("" = keins)
K_VERSION = "network_settings_version"
K_APPLIED = "network_applied"       # zuletzt angewendete Einstellungen (Netzwerkdienst), ohne Passwoerter
K_VACUUM = "secrets_vacuum_pending"  # "1": alte Passwoerter wurden geleert, die Datenbankdatei muss noch bereinigt werden
LEGACY_KEYS = ("client_ssid", "client_password", "ap_dhcp_start", "ap_dhcp_end", "ap_band")

DEFAULTS = {
    K_MODE: "ap",
    K_AP_SSID: "wage-net",
    K_AP_PASSWORD: "",
    K_AP_IP: "192.168.50.1",
    K_AP_CHANNEL: "auto",
    # PMF wie bisher "0" = NetworkManager-Standard; mit diesem Wert verbindet sich die Waage
    K_AP_PMF: "0",
    K_WIFI: "[]",
    K_WIFI_SELECTED: "",
}


class SettingsError(ValueError):
    """Ungueltige Einstellung; die Meldung ist fuer die Oberflaeche gedacht."""


@dataclass
class WifiNetwork:
    """Ein gespeichertes WLAN fuer den USB-Stick. Verbunden wird nur das ausgewaehlte (wifi_selected)."""
    id: str
    ssid: str
    password: str = ""
    security: str = "auto"     # auto: mit Passwort WPA2/WPA3 laut Scan, ohne Passwort offen
    autoconnect: bool = True
    hidden: bool = False

    @staticmethod
    def new_id() -> str:
        return secrets.token_hex(4)

    @classmethod
    def from_dict(cls, d: dict) -> WifiNetwork:
        return cls(
            id=str(d.get("id") or cls.new_id()),
            ssid=str(d.get("ssid", "")),
            password=str(d.get("password", "")),
            security=str(d.get("security", "auto")) if d.get("security") in SECURITY_CHOICES else "auto",
            autoconnect=bool(d.get("autoconnect", True)),
            hidden=bool(d.get("hidden", False)),
        )


@dataclass
class NetworkSettings:
    mode: str = "ap"
    ap_ssid: str = "wage-net"
    ap_password: str = ""
    ap_ip: str = "192.168.50.1"
    ap_channel: str = "auto"
    ap_pmf: str = "0"
    wifi_networks: list[WifiNetwork] = field(default_factory=list)
    wifi_selected: str = ""

    # --- Umwandlung -------------------------------------------------------------------------
    def to_dict(self, include_secrets: bool = True) -> dict:
        """Alle Werte; include_secrets=False: Passwoerter leer (zum Speichern in der Datenbank)."""
        d = asdict(self)
        if not include_secrets:
            d["ap_password"] = ""
            for n in d["wifi_networks"]:
                n["password"] = ""
        return d

    @classmethod
    def from_dict(cls, d: dict) -> NetworkSettings:
        return cls(
            mode=str(d.get("mode", "ap")),
            ap_ssid=str(d.get("ap_ssid", "wage-net")),
            ap_password=str(d.get("ap_password", "")),
            ap_ip=str(d.get("ap_ip", "192.168.50.1")),
            ap_channel=str(d.get("ap_channel", "auto")),
            ap_pmf=str(d.get("ap_pmf", "0")),
            wifi_networks=[WifiNetwork.from_dict(n) for n in d.get("wifi_networks", []) if isinstance(n, dict)],
            wifi_selected=str(d.get("wifi_selected", "")),
        )

    @classmethod
    def from_state(cls, state: dict[str, str]) -> NetworkSettings:
        merged = {**DEFAULTS, **{k: v for k, v in state.items() if v is not None}}
        try:
            nets = json.loads(merged.get(K_WIFI) or "[]")
        except ValueError:
            nets = []
        return cls(
            mode=merged[K_MODE],
            ap_ssid=merged[K_AP_SSID],
            ap_password=merged[K_AP_PASSWORD],
            ap_ip=merged[K_AP_IP],
            ap_channel=merged[K_AP_CHANNEL],
            ap_pmf=merged[K_AP_PMF],
            wifi_networks=[WifiNetwork.from_dict(n) for n in nets if isinstance(n, dict)],
            wifi_selected=merged.get(K_WIFI_SELECTED) or "",
        )

    def to_state(self) -> dict[str, str]:
        """Werte fuer app_state - ohne Passwoerter (die stehen in secrets.json, siehe secrets())."""
        d = self.to_dict(include_secrets=False)
        return {
            K_MODE: self.mode,
            K_AP_SSID: self.ap_ssid,
            K_AP_PASSWORD: "",
            K_AP_IP: self.ap_ip,
            K_AP_CHANNEL: self.ap_channel,
            K_AP_PMF: self.ap_pmf,
            K_WIFI: json.dumps(d["wifi_networks"], ensure_ascii=False),
            K_WIFI_SELECTED: self.wifi_selected,
        }

    def secrets(self) -> dict:
        """Passwoerter fuer secrets.json: {"ap_password", "wifi": {WLAN-ID: Passwort}}."""
        return {"ap_password": self.ap_password,
                "wifi": {n.id: n.password for n in self.wifi_networks if n.password}}

    def apply_secrets(self, data: dict) -> None:
        """Passwoerter aus secrets.json eintragen. Fehlt dort etwas, bleibt der bisherige Wert (z.B. aus einer
        Datenbank, deren Passwoerter noch nicht verschoben sind)."""
        if data.get("ap_password"):
            self.ap_password = str(data["ap_password"])
        wifi = data.get("wifi") if isinstance(data.get("wifi"), dict) else {}
        for n in self.wifi_networks:
            if wifi.get(n.id):
                n.password = str(wifi[n.id])

    # --- Abgeleitete Werte ------------------------------------------------------------------
    @property
    def ap_network(self) -> ipaddress.IPv4Network:
        return ipaddress.IPv4Network(f"{self.ap_ip}/24", strict=False)

    @property
    def selected_network(self) -> WifiNetwork | None:
        return next((n for n in self.wifi_networks if n.id == self.wifi_selected), None)

    def default_scale_ip(self) -> str:
        return str(self.ap_network.network_address + SCALE_IP_DEFAULT_HOST)


def _ssid_len_ok(ssid: str) -> bool:
    return 1 <= len(ssid.encode("utf-8")) <= 32


def _psk_ok(password: str) -> bool:
    if len(password) == 64:
        return all(c in "0123456789abcdefABCDEF" for c in password)
    return 8 <= len(password) <= 63 and all(32 <= ord(c) < 127 for c in password)


def validate(s: NetworkSettings) -> None:
    """Wirft SettingsError mit einer verstaendlichen Meldung, wenn etwas nicht passt."""
    if s.mode not in MODES:
        raise SettingsError("Ungültiger Netzwerkmodus. Erlaubt: Nur Waage-WLAN oder Waage-WLAN + USB-Stick.")
    if not _ssid_len_ok(s.ap_ssid.strip()) or s.ap_ssid != s.ap_ssid.strip():
        raise SettingsError("Name des Waage-WLANs (AP-SSID): 1 bis 32 Zeichen, ohne Leerzeichen am Anfang/Ende.")
    if not _psk_ok(s.ap_password):
        raise SettingsError("AP-Passwort muss gesetzt sein: 8 bis 63 Zeichen, alle Tastaturzeichen außer Umlauten und ß.")
    try:
        ap_ip = ipaddress.IPv4Address(s.ap_ip.strip())
    except ValueError:
        raise SettingsError("AP-IP ist keine gültige IPv4-Adresse.")
    net = ipaddress.IPv4Network(f"{ap_ip}/24", strict=False)
    if not ap_ip.is_private or ap_ip in (net.network_address, net.broadcast_address):
        raise SettingsError("AP-IP muss eine private Adresse sein, z.B. 192.168.50.1 (nicht .0 oder .255).")
    if s.ap_channel not in AP_CHANNELS:
        raise SettingsError("AP-Kanal: Automatisch, 1, 6 oder 11.")
    seen: set[str] = set()
    for n in s.wifi_networks:
        validate_network(n, s.ap_ssid)
        if n.ssid in seen:
            raise SettingsError(f"Das WLAN „{n.ssid}“ steht doppelt in der Liste.")
        seen.add(n.ssid)
    if s.wifi_selected and s.selected_network is None:
        raise SettingsError("Das ausgewählte WLAN gibt es nicht mehr in der Liste.")


def validate_network(n: WifiNetwork, ap_ssid: str) -> None:
    """Ein WLAN der Liste (auch fuer "Verbindung testen" vor dem Speichern)."""
    if not _ssid_len_ok(n.ssid):
        raise SettingsError("WLAN-Name (SSID) muss 1 bis 32 Zeichen lang sein.")
    if n.ssid == ap_ssid:
        raise SettingsError(f"„{n.ssid}“ ist das eigene Waage-WLAN und kann nicht für den Stick genutzt werden.")
    if n.security == "open" and n.password:
        raise SettingsError(f"„{n.ssid}“ ist als offenes WLAN markiert, hat aber ein Passwort.")
    if n.security in ("wpa-psk", "sae") and not n.password:
        raise SettingsError(f"Für „{n.ssid}“ fehlt das Passwort.")
    if n.password and not _psk_ok(n.password):
        raise SettingsError(f"Passwort für „{n.ssid}“: 8 bis 63 Zeichen, alle Tastaturzeichen außer Umlauten und ß.")


def dhcp_range(s: NetworkSettings, scale_ip: str | None = None) -> tuple[str, str]:
    """DHCP-Bereich automatisch: im /24-Netz der AP-IP, nie ueber AP-IP oder Waagen-IP.

    Bevorzugt .150-.199; liegt die Waage (oder der AP) dort, der naechste freie Block.
    """
    net = s.ap_network
    base = int(net.network_address)
    avoid = {int(ipaddress.IPv4Address(s.ap_ip))}
    try:
        sip = ipaddress.IPv4Address(scale_ip or s.default_scale_ip())
        if sip in net:
            avoid.add(int(sip))
    except ValueError:
        pass
    for lo, hi in ((150, 199), (100, 149), (200, 249), (50, 99), (10, 49)):
        if not any(base + lo <= a <= base + hi for a in avoid):
            return str(ipaddress.IPv4Address(base + lo)), str(ipaddress.IPv4Address(base + hi))
    return str(ipaddress.IPv4Address(base + 2)), str(ipaddress.IPv4Address(base + 9))  # pragma: no cover


def choose_channel(scan: list[tuple[int, int, str]], ap_ssid: str, current: int | None) -> int:
    """Kanal fuer den AP aus 1/6/11: der mit der geringsten Belegung laut Scan.

    scan: (Kanal, Signal 0-100, SSID). Das eigene Waage-WLAN zaehlt nicht mit. Ueberlappende Kanaele
    (bis 4 daneben) werden anteilig gewertet. Der bisherige Kanal bleibt, solange kein anderer
    deutlich freier ist - sonst wuerde der AP (und damit die Waage) unnoetig umziehen.
    """
    def load(c: int) -> float:
        return sum(sig * max(0.0, 1 - abs(c - ch) / 5) for ch, sig, ssid in scan if 1 <= ch <= 14 and ssid != ap_ssid)

    scores = {c: load(c) for c in (1, 6, 11)}
    best = min(scores, key=lambda c: (scores[c], c != current, c))
    if current in scores and not (scores[best] < scores[current] * 0.7 and scores[current] - scores[best] > 30):
        return current
    return best


# --- Speicherung -----------------------------------------------------------------------------
def read_state(conn: sqlite3.Connection, keys) -> dict[str, str]:
    return read_keys(conn, keys)


def write_state(conn: sqlite3.Connection, values: dict[str, str]) -> None:
    write_values(conn, values)


def load(conn: sqlite3.Connection, with_secrets: bool = True) -> NetworkSettings:
    """Gespeicherte Einstellungen; with_secrets=False: ohne Passwoerter (z.B. fuer die Statusanzeige)."""
    s = NetworkSettings.from_state(read_state(conn, DEFAULTS.keys()))
    if with_secrets:
        s.apply_secrets(secretstore.section(secretstore.path_for_conn(conn), "settings"))
    return s


def _put_secrets(conn: sqlite3.Connection, section: str, s: NetworkSettings) -> None:
    def change(data: dict) -> dict:
        data[section] = s.secrets()
        return data
    try:
        secretstore.update(secretstore.path_for_conn(conn), change)
    except OSError as e:
        raise SettingsError(f"Passwörter konnten nicht gespeichert werden ({e}).")


def save(conn: sqlite3.Connection, s: NetworkSettings) -> None:
    """Pruefen und speichern: erst die Passwoerter (secrets.json), dann der Rest (Datenbank). Scheitert das
    Schreiben der Passwoerter, bleibt die Datenbank unveraendert."""
    validate(s)
    _put_secrets(conn, "settings", s)
    write_state(conn, s.to_state())


def applied_json(conn: sqlite3.Connection, s: NetworkSettings) -> str:
    """Angewendete Einstellungen speichern: Passwoerter in secrets.json (Abschnitt "applied"), Rueckgabe: der
    Wert fuer app_state network_applied (ohne Passwoerter)."""
    _put_secrets(conn, "applied", s)
    return json.dumps(s.to_dict(include_secrets=False), ensure_ascii=False)


def applied_from_json(conn: sqlite3.Connection, raw: str | None) -> NetworkSettings | None:
    """Gegenstueck zu applied_json(); None, wenn nichts (Lesbares) gespeichert ist."""
    if not raw:
        return None
    try:
        s = NetworkSettings.from_dict(json.loads(raw))
    except (ValueError, TypeError, AttributeError):
        return None
    s.apply_secrets(secretstore.section(secretstore.path_for_conn(conn), "applied"))
    return s


def _db_secrets(d: dict) -> dict:
    """Passwoerter, die (noch) in Datenbank-Werten stehen: {"ap_password", "wifi": {...}} (leere weggelassen)."""
    wifi = {}
    nets = d.get("wifi_networks")
    for n in nets if isinstance(nets, list) else []:
        if isinstance(n, dict) and n.get("password") and n.get("id"):
            wifi[str(n["id"])] = str(n["password"])
    return {"ap_password": str(d.get("ap_password") or ""), "wifi": wifi}


def move_secrets_out(conn: sqlite3.Connection) -> bool:
    """Passwoerter, die noch in der Datenbank stehen, nach secrets.json verschieben und in der Datenbank leeren.
    Idempotent; True, wenn etwas verschoben wurde.

    Die Datenbank-Werte gelten: diese Version schreibt nie Passwoerter in die Datenbank - steht dort eins, ist es
    neuer als secrets.json (erster Start nach dem Update, wiederhergestellte aeltere Sicherung, zwischendurch
    aeltere Version gelaufen). Die Datenbankdatei enthaelt die alten Werte danach noch in freien Bereichen;
    vacuum_if_pending() raeumt sie weg."""
    state = read_state(conn, (K_AP_PASSWORD, K_WIFI, K_APPLIED))
    try:
        nets = json.loads(state.get(K_WIFI) or "[]")
    except ValueError:
        nets = None
    if not isinstance(nets, list):
        nets = None                     # unlesbar: nicht anfassen
    found = {"settings": _db_secrets({"ap_password": state.get(K_AP_PASSWORD), "wifi_networks": nets or []})}
    try:
        applied = json.loads(state.get(K_APPLIED) or "null")
    except ValueError:
        applied = None
    if isinstance(applied, dict):
        found["applied"] = _db_secrets(applied)
    else:
        applied = None
    if not any(v["ap_password"] or v["wifi"] for v in found.values()):
        return False
    try:
        secretstore.update(secretstore.path_for_conn(conn),           # erst sicher wegschreiben, dann leeren
                           lambda data: secretstore.merged(data, found, prefer_incoming=True))
    except OSError:
        return False                    # nicht schreibbar: Passwoerter bleiben vorerst in der Datenbank (wie bisher)
    clean = {K_VACUUM: "1"}
    if found["settings"]["ap_password"]:
        clean[K_AP_PASSWORD] = ""
    if found["settings"]["wifi"]:
        clean[K_WIFI] = json.dumps([{**n, "password": ""} if isinstance(n, dict) else n for n in nets],
                                   ensure_ascii=False)
    if applied is not None and (found["applied"]["ap_password"] or found["applied"]["wifi"]):
        applied["ap_password"] = ""
        for n in applied["wifi_networks"] if isinstance(applied.get("wifi_networks"), list) else []:
            if isinstance(n, dict):
                n["password"] = ""
        clean[K_APPLIED] = json.dumps(applied, ensure_ascii=False)
    write_state(conn, clean)
    return True


def vacuum_if_pending(db_path) -> bool:
    """Nach move_secrets_out(): Datenbankdatei neu schreiben (VACUUM) und das WAL leeren, damit die alten
    Passwoerter auch aus freien Bereichen der Datei verschwinden. Einmalig (mehrere Backend-Worker und der
    Netzwerkdienst starten gleichzeitig: Sperre, Merker danach neu lesen). Scheitert es (Datenbank belegt), beim
    naechsten Start erneut. True, wenn bereinigt wurde."""
    if not Path(db_path).exists():
        return False
    try:
        with secretstore.locked(secretstore.path_for_db(db_path)):
            conn = sqlite3.connect(db_path, timeout=10)
            try:
                if read_value(conn, K_VACUUM) != "1":
                    return False
                conn.execute("VACUUM")
                write_values(conn, {K_VACUUM: ""})
                conn.commit()
                conn.execute("PRAGMA busy_timeout=3000")
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                return True
            finally:
                conn.close()
    except (OSError, sqlite3.Error):
        return False


def migrate(conn: sqlite3.Connection) -> bool:
    """Alte Einstellungen einmalig uebernehmen (idempotent, nach Version gestuft). Rueckgabe: ob etwas geaendert wurde.

    bis Version 2:
    - Modus "client" (Pi ohne AP) gibt es nicht mehr: mit eingetragenem WLAN -> ap_client, sonst ap
    - client_ssid/client_password -> erster Eintrag der WLAN-Liste
    - fester Kanal 6 und DHCP-Felder (bisher ohne Oberflaeche bzw. jetzt automatisch) -> automatisch
    bis Version 3:
    - der Stick verbindet sich nur noch mit einem ausgewaehlten WLAN: bisher erstes der Liste
    """
    state = read_state(conn, (*DEFAULTS.keys(), *LEGACY_KEYS, K_VERSION))
    try:
        version = int(state.get(K_VERSION) or "1")
    except ValueError:
        version = 1
    if version >= int(SETTINGS_VERSION):
        return move_secrets_out(conn)
    updates: dict[str, str] = {}
    for k, v in DEFAULTS.items():
        if k not in state:
            updates[k] = v
    try:
        nets = json.loads(state.get(K_WIFI) or "[]")
    except ValueError:
        nets = []
    if version < 2:
        legacy_ssid = (state.get("client_ssid") or "").strip()
        if not nets and legacy_ssid:
            nets = [asdict(WifiNetwork(id=WifiNetwork.new_id(), ssid=legacy_ssid,
                                       password=state.get("client_password") or ""))]
            updates[K_WIFI] = json.dumps(nets, ensure_ascii=False)
        if state.get(K_MODE) == "client":
            updates[K_MODE] = "ap_client" if nets else "ap"
        elif state.get(K_MODE) not in MODES:
            updates[K_MODE] = "ap"
        if state.get(K_AP_CHANNEL, "6") not in AP_CHANNELS or state.get(K_AP_CHANNEL, "6") == "6":
            updates[K_AP_CHANNEL] = "auto"
        conn.execute(f"DELETE FROM app_state WHERE key IN ({','.join('?' * len(LEGACY_KEYS))})", LEGACY_KEYS)
    if version < 3 and not state.get(K_WIFI_SELECTED) and nets:
        updates[K_WIFI_SELECTED] = str(nets[0].get("id", ""))
    updates[K_VERSION] = SETTINGS_VERSION
    write_state(conn, updates)
    move_secrets_out(conn)
    return True
