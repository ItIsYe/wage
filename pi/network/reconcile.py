"""Abgleich Soll/Ist: bringt NetworkManager auf den Stand der (angewendeten) Einstellungen.

Grundsaetze
- Der AP der Waage wird nur angefasst, wenn sich an ihm selbst etwas aendert oder er nicht laeuft.
- Laeuft gerade ein Firmware-Update der Waage, wartet eine AP-Aenderung, bis es fertig ist.
- Der AP-Kanal (automatisch) wird nur gewaehlt, wenn der AP ohnehin neu startet.
- Profile haengen an der festen MAC; findet NetworkManager den Adapter darueber nicht, an dessen Namen.
- Fremde WLAN-Profile (z.B. "preconfigured" vom Imager) verbinden sich nicht mehr automatisch.
- Spiele-Modus: der USB-Stick macht ein eigenes Spiele-WLAN auf, das Haus-WLAN ist so lange getrennt.
  Kann der Stick das nicht, bleibt er im Haus-WLAN (die Spieler kommen dann darueber).
"""
from __future__ import annotations

import os
import time
from dataclasses import dataclass, field, replace
from datetime import datetime, UTC
from pathlib import Path
from collections.abc import Callable

from . import adapters as adapters_mod
from .nm import Nmcli, explain
from .profiles import (AP_FILE, AP_ID, GAMES_FILE, GAMES_ID, WIFI_PREFIX, Profile, ap_profile, channel_of,
                       games_ap_profile, profile_uuid, wifi_id, wifi_profile)
from . import captive
from .settings import MODE_LABELS, NetworkSettings, WifiNetwork, choose_channel, dhcp_range

LEGACY_NAMES = (AP_ID, "wage-net-client", "wage-wlantest")  # wage-wlantest: Rest eines abgebrochenen Tests
TEST_ID = "wage-wlantest"   # Testprofil "Verbindung testen" (bewusst nicht wage-wlan-*)
WIFI_TYPES = ("802-11-wireless", "wifi")
NM_SHARED_DHCP_RANGE = (1, 52)   # ab dieser Version kann das Profil den DHCP-Bereich selbst setzen


@dataclass
class Paths:
    conn_dir: Path = Path(os.getenv("WAGE_NM_CONN_DIR", "/etc/NetworkManager/system-connections"))
    dhcp_conf: Path = Path(os.getenv("WAGE_DHCP_CONF_DIR", "/etc/NetworkManager/dnsmasq-shared.d")) / "wage-dhcp.conf"
    legacy_dispatcher: Path = Path(os.getenv("WAGE_NM_DISPATCHER_DIR", "/etc/NetworkManager/dispatcher.d")) / "99-wage-eth-route"
    sysfs: str | None = None


@dataclass
class Context:
    settings: NetworkSettings
    scale_ip: str | None = None
    ota_active: bool = False
    force_connect: bool = False          # nach "Anwenden": Stick sofort verbinden lassen
    state: dict = field(default_factory=dict)  # bleibt zwischen Laeufen erhalten (Bindungs-Rueckfall)
    games: dict | None = None            # Spiele-Modus: {ssid, password, ip, session}; sonst None


def _read(path: Path) -> str | None:
    try:
        return path.read_text()
    except OSError:
        return None


def _write_private(path: Path, text: str) -> None:
    """Keyfiles muessen root gehoeren und 0600 sein, sonst ignoriert NetworkManager sie."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, text.encode("utf-8"))
    finally:
        os.close(fd)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def filename_for(net) -> str:
    return f"{wifi_id(net)}.nmconnection"


class Reconciler:
    def __init__(self, nm: Nmcli, paths: Paths | None = None, log: Callable[[str], None] = print):
        self.nm = nm
        self.paths = paths or Paths()
        self.log = log
        self._version: tuple[int, ...] | None = None
        self._logged: set[str] = set()
        self._ap_failed = False          # letzter AP-Start gescheitert -> Wiederholungen leiser loggen
        self._quiet_until = 0.0

    # --- Hilfen -----------------------------------------------------------------------------
    @property
    def version(self) -> tuple[int, ...]:
        if self._version is None:
            self._version = self.nm.version()
        return self._version

    def _log_once(self, key: str, msg: str) -> None:
        if key not in self._logged:
            self._logged.add(key)
            self.log(msg)

    def _say(self, msg: str) -> None:
        """Log fuer den AP-Start; scheitert er wiederholt (Waechter alle 30 s), nur alle 10 Minuten."""
        if not self._ap_failed or time.monotonic() >= self._quiet_until:
            self.log(msg)

    def _install(self, profile: Profile) -> bool:
        """Profil schreiben und NetworkManager neu einlesen lassen. True, wenn sich etwas geaendert hat."""
        path = self.paths.conn_dir / profile.filename
        if _read(path) == profile.text:
            return False
        _write_private(path, profile.text)
        r = self.nm.load(str(path))
        if not r.ok:
            self.log(f"Profil {profile.id} konnte nicht geladen werden ({r.output}) - lade alle Profile neu")
            self.nm.reload()
        return True

    # --- Ablauf -----------------------------------------------------------------------------
    def run(self, ctx: Context) -> dict:
        s = ctx.settings
        found = adapters_mod.detect(self.paths.sysfs)
        ap_ad, stick = adapters_mod.roles(found)
        conns = self.nm.connections()
        self._cleanup_legacy(conns)

        games_ap = self._games_wanted(ctx, stick)
        # Im Spiele-Modus ist der Stick belegt: Kanalsuche fuer den Waage-AP dann ueber das eingebaute WLAN
        ap = self._reconcile_ap(ctx, ap_ad, None if games_ap else stick)
        if not games_ap:
            games = self._games_off(ctx)          # zuerst abbauen, dann kann der Stick ins Haus-WLAN
        wifi = self._reconcile_wifi(ctx, stick, client=not games_ap)
        if games_ap:
            games = self._games_on(ctx, stick, ap.get("channel"))
            if not games["active"]:
                # Spiele-WLAN startet nicht: zurueck ins Haus-WLAN, die Spieler kommen darueber
                wifi.pop("_uuids", None)
                wifi = self._reconcile_wifi(replace(ctx, force_connect=True), stick, client=True)

        conns = self.nm.connections()
        ours = {profile_uuid(AP_ID), profile_uuid(GAMES_ID), *wifi.pop("_uuids")}
        for c in conns:
            if c.type in WIFI_TYPES and c.uuid not in ours and c.autoconnect:
                self.log(f"Fremdes WLAN-Profil „{c.name}“ verbindet sich nicht mehr automatisch")
                self.nm.disable_autoconnect(c.uuid)

        return {
            "updated_at": datetime.now(UTC).isoformat(),
            "mode": s.mode,
            "mode_label": MODE_LABELS.get(s.mode, s.mode),
            "nm_version": ".".join(str(x) for x in self.version),
            "adapters": [{"name": a.name, "usb": a.usb, "mac": a.mac,
                          "role": "ap" if a == ap_ad else ("stick" if a == stick else "")} for a in found],
            "ap": ap,
            "stick": wifi,
            "games": games,
        }

    def _cleanup_legacy(self, conns) -> None:
        if self.paths.legacy_dispatcher.exists():
            try:
                self.paths.legacy_dispatcher.unlink()
                self.log("Alter NM-Dispatcher entfernt (Routen regelt NetworkManager selbst)")
            except OSError as e:
                self._log_once("dispatcher", f"Alter NM-Dispatcher konnte nicht entfernt werden: {e}")
        for c in conns:
            if c.name in LEGACY_NAMES and c.uuid != profile_uuid(AP_ID):
                self.log(f"Altes Profil „{c.name}“ ({c.uuid}) wird ersetzt")
                self.nm.delete(c.uuid)

    # --- AP der Waage -----------------------------------------------------------------------
    def _ap_active(self) -> bool:
        uid = profile_uuid(AP_ID)
        return any(c.uuid == uid and c.device for c in self.nm.connections())

    def _channel_scan(self, ap_ad, stick, ap_active: bool) -> list[tuple[int, int, str]]:
        # Bevorzugt ueber den Stick (das eingebaute WLAN ist mit dem AP belegt)
        if stick is not None:
            entries = self.nm.scan(stick.name, rescan=True)
        else:
            entries = self.nm.scan(ap_ad.name, rescan=not ap_active)
        return [(e.channel, e.signal, e.ssid) for e in entries]

    def _reconcile_ap(self, ctx: Context, ap_ad, stick) -> dict:
        s = ctx.settings
        if ap_ad is None:
            self._log_once("no-adapter", "Kein WLAN-Adapter gefunden - AP kann nicht starten")
            return {"active": False, "error": "Kein WLAN-Adapter gefunden"}
        dhcp = dhcp_range(s, ctx.scale_ip)
        use_prop = self.version >= NM_SHARED_DHCP_RANGE
        bind_by_name = ctx.state.get("ap_bind") == f"name:{ap_ad.mac}"
        path = self.paths.conn_dir / AP_FILE
        old_text = _read(path)
        old_channel = channel_of(old_text)
        current = old_channel if old_channel in (1, 6, 11) else None
        if not s.ap_password:
            # Passwort fehlt (secrets.json verloren, kein Profil zum Wiederherstellen): den AP nicht mit leerem
            # Passwort neu aufsetzen - ein laufender AP bleibt so, wie er ist
            error = "Passwort des Waage-WLANs fehlt - bitte in den Netzwerk-Einstellungen neu eingeben"
            self._log_once("no-ap-password", error)
            return self._ap_clients({"adapter": ap_ad.name, "ssid": s.ap_ssid, "channel": current,
                                     "channel_mode": s.ap_channel, "dhcp": "", "active": self._ap_active(),
                                     "pending": None, "error": error, "bind": ""}, ctx)
        self._logged.discard("no-ap-password")

        def build(ch: int) -> Profile:
            return ap_profile(s, ap_ad, ch, dhcp if use_prop else None, bind_by_name)

        dhcp_text = f"dhcp-range={dhcp[0]},{dhcp[1]},255.255.255.0,12h\n"
        dhcp_changed = (self.paths.dhcp_conf.exists() if use_prop else _read(self.paths.dhcp_conf) != dhcp_text)
        active = self._ap_active()
        channel = int(s.ap_channel) if s.ap_channel != "auto" else (current or 6)
        profile = build(channel)
        restart = profile.text != old_text or dhcp_changed or not active
        if restart and s.ap_channel == "auto":
            channel = choose_channel(self._channel_scan(ap_ad, stick, active), s.ap_ssid, current)
            profile = build(channel)
            restart = profile.text != old_text or dhcp_changed or not active

        status = {"adapter": ap_ad.name, "ssid": s.ap_ssid, "channel": channel, "channel_mode": s.ap_channel,
                  "dhcp": f"{dhcp[0]} – {dhcp[1]}", "active": active, "pending": None, "error": None,
                  "bind": f"Name {ap_ad.name}" if bind_by_name or not ap_ad.mac else f"MAC {ap_ad.mac}"}
        if not restart:
            return self._ap_clients(status, ctx)
        if active and ctx.ota_active and (profile.text != old_text or dhcp_changed):
            status["channel"] = old_channel
            status["pending"] = "AP-Änderung wartet, bis das Firmware-Update der Waage fertig ist."
            self._log_once("ota-wait", status["pending"])
            return self._ap_clients(status, ctx)
        self._logged.discard("ota-wait")

        why = "geändert" if profile.text != old_text or dhcp_changed else "lief nicht"
        self._say(f"AP {s.ap_ssid} wird gestartet ({why}): {ap_ad.label} {ap_ad.name}, Kanal {channel}, "
                  f"DHCP {dhcp[0]}-{dhcp[1]}")
        self._install(profile)
        if use_prop:
            if self.paths.dhcp_conf.exists():
                self.paths.dhcp_conf.unlink()
        elif dhcp_changed:
            self.paths.dhcp_conf.parent.mkdir(parents=True, exist_ok=True)
            self.paths.dhcp_conf.write_text(dhcp_text)
        r = self.nm.up(profile.uuid)
        if not r.ok and ap_ad.mac:
            # Andere Bindung probieren (MAC <-> Name); behalten nur, wenn der AP damit wirklich startet
            alt_by_name = not bind_by_name
            self._say(f"AP startet mit Bindung an {'den Namen' if bind_by_name else 'MAC ' + ap_ad.mac} nicht "
                      f"({explain(r.output)}) - versuche {'Namen ' + ap_ad.name if alt_by_name else 'MAC ' + ap_ad.mac}")
            alt = ap_profile(s, ap_ad, channel, dhcp if use_prop else None, alt_by_name)
            self._install(alt)
            r2 = self.nm.up(alt.uuid)
            if r2.ok:
                r = r2
                if alt_by_name:
                    ctx.state["ap_bind"] = f"name:{ap_ad.mac}"
                else:
                    ctx.state.pop("ap_bind", None)
                status["bind"] = f"Name {ap_ad.name}" if alt_by_name else f"MAC {ap_ad.mac}"
            else:
                self._install(profile)
        if not r.ok:
            time.sleep(2)
            r = self.nm.up(profile.uuid)
        status["active"] = r.ok
        if r.ok:
            self.log("AP läuft")
            self._ap_failed = False
        else:
            status["error"] = f"AP startet nicht: {explain(r.output)}"
            self._say(status["error"] + " - neuer Versuch alle 30 s")
            if not self._ap_failed or time.monotonic() >= self._quiet_until:
                self._quiet_until = time.monotonic() + 600
            self._ap_failed = True
        return self._ap_clients(status, ctx)

    def _ap_clients(self, status: dict, ctx: Context) -> dict:
        stations = self.nm.stations(status["adapter"]) if status.get("active") else {}
        scale_mac = self.nm.neighbor_mac(ctx.scale_ip or ctx.settings.default_scale_ip()) if stations else None
        status["clients"] = len(stations)
        status["scale_connected"] = bool(scale_mac and scale_mac in stations)
        status["scale_signal_dbm"] = stations.get(scale_mac) if scale_mac else None
        return status

    # --- Spiele-WLAN (USB-Stick, nur im Spiele-Modus) ---------------------------------------
    def _games_wanted(self, ctx: Context, stick) -> bool:
        """Soll der Stick jetzt das Spiele-WLAN aufmachen? Nicht, wenn er es in diesem Spiele-Modus
        schon nicht geschafft hat (sonst flackerte das Haus-WLAN alle 30 s)."""
        g = ctx.games
        if not g or stick is None:
            return False
        if ctx.state.get("games_fail") == g.get("session"):
            return False
        if self._games_active(stick):
            return True
        caps = self.nm.phy_caps(stick.name)
        if caps.get("ap") is False:
            ctx.state["games_fail"] = g.get("session")
            ctx.state["games_fail_reason"] = "Der USB-Stick kann kein eigenes WLAN aufmachen."
            self.log("Spiele-WLAN: " + ctx.state["games_fail_reason"] + " Die Spieler kommen über das Haus-WLAN.")
            return False
        return True

    def _games_active(self, stick) -> bool:
        uid = profile_uuid(GAMES_ID)
        return any(c.uuid == uid and c.device == stick.name for c in self.nm.connections())

    def _captive_conf(self) -> Path:
        return self.paths.dhcp_conf.with_name(captive.FILE_NAME)

    def _ensure_captive(self, ip: str) -> bool:
        """DNS fuer das Anmeldefenster (network/captive.py) vor dem Start des Spiele-WLANs; True = geaendert."""
        path, text = self._captive_conf(), captive.dns_text(ip)
        if _read(path) == text:
            return False
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return True

    def _remove_captive(self) -> None:
        path = self._captive_conf()
        if path.exists():
            try:
                path.unlink()
            except OSError:
                pass

    def _games_off(self, ctx: Context) -> dict:
        self._remove_captive()
        path = self.paths.conn_dir / GAMES_FILE
        uid = profile_uuid(GAMES_ID)
        known = any(c.uuid == uid for c in self.nm.connections())
        if known or path.exists():
            self.log("Spiele-WLAN wird beendet")
            if not (known and self.nm.delete(uid).ok):
                try:
                    path.unlink()
                except OSError:
                    pass
                self.nm.reload()
        g = ctx.games
        if not g:
            ctx.state.pop("games_fail", None)
            ctx.state.pop("games_band", None)
            return {"wanted": False, "active": False}
        reason = ctx.state.get("games_fail_reason") if ctx.state.get("games_fail") == g.get("session") else None
        return {"wanted": True, "active": False, "ssid": g["ssid"], "ip": g["ip"], "fallback": True,
                "error": reason or "Kein USB-WLAN-Stick gefunden."}

    def _games_on(self, ctx: Context, stick, scale_channel: int | None) -> dict:
        g = ctx.games
        session = g.get("session")
        status = {"wanted": True, "active": False, "ssid": g["ssid"], "ip": g["ip"], "adapter": stick.name,
                  "fallback": False, "error": None, "clients": 0}
        # Gewuenscht 2,4 GHz, oder 5 GHz hat in diesem Spiele-Modus schon nicht geklappt: gleich 2,4 GHz
        if g.get("band") == "2.4" or ctx.state.get("games_band") == f"{session}:bg":
            plan = [("bg", None)]
        else:
            caps = self.nm.phy_caps(stick.name)
            plan = [("a", 36), ("bg", None)] if caps.get("ch36") else [("bg", None)]
        # 2,4 GHz: Kanal moeglichst weit weg vom Waage-AP
        bg_channel = {1: 11, 6: 11, 11: 1}.get(scale_channel or 0, 11)
        attempts = [(band, ch or bg_channel) for band, ch in plan]

        path = self.paths.conn_dir / GAMES_FILE
        current = _read(path)
        # dnsmasq liest seine Einstellungen nur beim Start des Spiele-WLANs: geaendert -> neu starten
        dns_changed = self._ensure_captive(g["ip"])
        # Laeuft schon mit dem gewuenschten (ersten) Plan? Nur der zaehlt: sonst bliebe nach dem
        # Zurueckschalten auf 5 GHz das alte 2,4-GHz-Netz stehen
        band, ch = attempts[0]
        profile = games_ap_profile(g["ssid"], g["password"], g["ip"], stick, band, ch)
        if current == profile.text and self._games_active(stick) and not dns_changed:
            return self._games_clients(status, stick, band, ch)
        # Laeuft nicht oder mit anderen Daten (z.B. neues Passwort): (neu) aufsetzen
        last_error = ""
        for i, (band, ch) in enumerate(attempts):
            profile = games_ap_profile(g["ssid"], g["password"], g["ip"], stick, band, ch)
            self.log(f"Spiele-WLAN {g['ssid']} wird gestartet: USB-Stick {stick.name}, "
                     f"{'5 GHz' if band == 'a' else '2,4 GHz'} Kanal {ch}")
            self._install(profile)
            r = self.nm.up(profile.uuid)
            if not r.ok and stick.mac and ("no suitable" in r.output.lower() or "not available" in r.output.lower()):
                alt = games_ap_profile(g["ssid"], g["password"], g["ip"], stick, band, ch, bind_by_name=True)
                self._install(alt)
                r = self.nm.up(alt.uuid)
            if r.ok:
                self.log("Spiele-WLAN läuft")
                if band == "bg" and i > 0:
                    ctx.state["games_band"] = f"{session}:bg"
                return self._games_clients(status, stick, band, ch)
            last_error = explain(r.output)
            self.log(f"Spiele-WLAN startet auf {'5 GHz' if band == 'a' else '2,4 GHz'} nicht ({last_error})")

        # gescheitert: Profil weg, in diesem Spiele-Modus nicht erneut versuchen
        self._games_off(replace(ctx, games=None))
        ctx.state["games_fail"] = session
        ctx.state["games_fail_reason"] = f"Spiele-WLAN startet nicht ({last_error})."
        self.log(ctx.state["games_fail_reason"] + " Die Spieler kommen über das Haus-WLAN.")
        status.update({"fallback": True, "error": ctx.state["games_fail_reason"]})
        return status

    def _games_clients(self, status: dict, stick, band: str, channel: int) -> dict:
        status.update({"active": True, "band": "5 GHz" if band == "a" else "2,4 GHz", "channel": channel,
                       "clients": len(self.nm.stations(stick.name))})
        return status

    # --- WLAN-Liste fuer den USB-Stick -----------------------------------------------------
    def _reconcile_wifi(self, ctx: Context, stick, client: bool = True) -> dict:
        s = ctx.settings
        want: dict[str, tuple] = {}
        visible: dict[str, int] = {}          # SSID -> bestes Signal laut (zwischengespeichertem) Scan
        status: dict = {"present": stick is not None, "adapter": stick.name if stick else None,
                        "connected": False, "ssid": "", "ip": "", "signal": None, "error": None, "networks": []}
        if s.mode == "ap_client" and stick is None and s.selected_network:
            status["error"] = "Kein USB-WLAN-Stick gefunden - der AP für die Waage läuft trotzdem."
            self._log_once("no-stick", status["error"])
        elif stick is not None:
            self._logged.discard("no-stick")
        if s.mode == "ap_client" and stick is not None and client:
            entries = self.nm.scan(stick.name)
            scan = {e.ssid: e.security for e in entries}
            for e in entries:
                visible[e.ssid] = max(visible.get(e.ssid, 0), e.signal)
            # Nur das ausgewaehlte WLAN bekommt ein Profil: so kann der Stick mit genau einem Netz verbunden sein
            for net in [s.selected_network] if s.selected_network else []:
                # Verschluesselung laut Scan merken: ist das Netz mal nicht sichtbar, bleibt das Profil gleich
                # (sonst wuerde es bei jedem Lauf neu geschrieben und die Verbindung neu aufgebaut)
                sec = scan.get(net.ssid)
                if sec is None:
                    sec = ctx.state.get(f"sec:{net.id}")
                else:
                    ctx.state[f"sec:{net.id}"] = sec
                want[filename_for(net)] = (net, 50, sec)

        # Nicht mehr gewuenschte Profile entfernen
        by_file = {c.filename: c for c in self.nm.connections() if c.filename}
        for f in sorted(self.paths.conn_dir.glob(f"{WIFI_PREFIX}*.nmconnection")):
            if f.name in want:
                continue
            c = by_file.get(str(f))
            self.log(f"WLAN-Profil {f.name} wird entfernt")
            if not (c and self.nm.delete(c.uuid).ok):
                try:
                    f.unlink()
                except OSError:
                    pass
                self.nm.reload()

        def build(by_name: bool) -> dict[str, Profile]:
            return {f: wifi_profile(net, prio, stick, sec, by_name) for f, (net, prio, sec) in want.items()}

        profiles = build(bool(stick) and ctx.state.get("wifi_bind") == f"name:{stick.mac}") if want else {}
        changed = {p.uuid for p in profiles.values() if self._install(p)}
        status["_uuids"] = [p.uuid for p in profiles.values()]
        if stick is None:
            return status

        dev = next((d for d in self.nm.devices() if d.name == stick.name), None)
        active = next((c for c in self.nm.connections() if c.device == stick.name), None)
        if want and active and active.uuid in changed:
            self.log(f"WLAN „{active.name}“ geändert - verbinde neu")
            r = self.nm.up(active.uuid)
            if not r.ok:
                status["error"] = explain(r.output)
        elif want and (changed or ctx.force_connect) and not (dev and dev.state.startswith("connected")):
            r = self.nm.device_connect(stick.name)
            low = r.output.lower()
            by_name = ctx.state.get("wifi_bind") == f"name:{stick.mac}"
            if not r.ok and stick.mac and ("no suitable" in low or "not available" in low):
                # NetworkManager ordnet den Stick ueber die gewaehlte Bindung nicht zu: die andere probieren,
                # behalten nur bei Erfolg
                self.log(f"Stick mit Bindung an {'den Namen' if by_name else 'MAC ' + stick.mac} nicht nutzbar - "
                         f"versuche {'MAC ' + stick.mac if by_name else 'Namen ' + stick.name}")
                for p in build(not by_name).values():
                    self._install(p)
                r2 = self.nm.device_connect(stick.name)
                if r2.ok:
                    r = r2
                    if by_name:
                        ctx.state.pop("wifi_bind", None)
                    else:
                        ctx.state["wifi_bind"] = f"name:{stick.mac}"
                else:
                    for p in profiles.values():
                        self._install(p)
            if not r.ok:
                status["error"] = explain(r.output)
                self.log(f"WLAN über USB-Stick: {status['error']}")

        ssid, signal, chan = self.nm.active_signal(stick.name)
        dev = next((d for d in self.nm.devices() if d.name == stick.name), None)
        status["connected"] = bool(dev and dev.state.startswith("connected") and ssid)
        status["ssid"], status["signal"], status["channel"] = ssid, signal, chan
        status["ip"] = self.nm.ip4(stick.name) if status["connected"] else ""
        if status["connected"]:
            status["error"] = None
        status["selected"] = s.wifi_selected
        status["games_mode"] = not client
        status["networks"] = [{"id": n.id, "ssid": n.ssid, "selected": n.id == s.wifi_selected,
                               "active": status["connected"] and n.ssid == ssid,
                               "visible": n.ssid in visible, "signal": visible.get(n.ssid)}
                              for n in s.wifi_networks]
        return status

    # --- Aktionen aus der Oberflaeche --------------------------------------------------------
    def test_network(self, ctx: Context, net: WifiNetwork) -> dict:
        """Zugangsdaten auf dem Stick ausprobieren, ohne sie zu speichern. Der AP bleibt unberuehrt;
        die bisherige Verbindung des Sticks wird danach wiederhergestellt."""
        _, stick = adapters_mod.roles(adapters_mod.detect(self.paths.sysfs))
        if stick is None:
            return {"ok": False, "message": "Kein USB-WLAN-Stick gefunden – testen geht nur mit Stick."}
        entries = self.nm.scan(stick.name, rescan=True)
        sec = next((e.security for e in entries if e.ssid == net.ssid), None)
        if sec is None and not net.hidden:
            return {"ok": False, "message": f"„{net.ssid}“ ist gerade nicht zu sehen (Name prüfen, außer Reichweite?)."}
        previous = next((c for c in self.nm.connections() if c.device == stick.name), None)
        test = WifiNetwork(id="test", ssid=net.ssid, password=net.password, security=net.security,
                           autoconnect=False, hidden=net.hidden)
        tmpl = wifi_profile(test, 1, stick, sec, ctx.state.get("wifi_bind") == f"name:{stick.mac}")
        # eigener Dateiname (nicht wage-wlan-*), damit der Abgleich das Testprofil nicht anfasst
        profile = Profile(TEST_ID, profile_uuid(TEST_ID), f"{TEST_ID}.nmconnection",
                          tmpl.text.replace(f"id={tmpl.id}", f"id={TEST_ID}").replace(f"uuid={tmpl.uuid}", f"uuid={profile_uuid(TEST_ID)}"))
        self.log(f"Teste Zugangsdaten für „{net.ssid}“ auf dem USB-Stick")
        self._install(profile)
        try:
            r = self.nm.up(profile.uuid, wait=40)
            if r.ok:
                ip = self.nm.ip4(stick.name)
                internet = self.nm.internet(stick.name)
                result = {"ok": True, "ip": ip, "internet": internet,
                          "message": f"Verbindung klappt (IP {ip or '?'}), Internet: {'ja' if internet else 'nein'}"}
            else:
                result = {"ok": False, "message": explain(r.output)}
        finally:
            self.nm.delete(profile.uuid)
            if previous and previous.uuid != profile.uuid:
                self.nm.up(previous.uuid)
            elif ctx.settings.mode == "ap_client" and ctx.settings.selected_network:
                self.nm.device_connect(stick.name)
        self.log(f"Test „{net.ssid}“: {result['message']}")
        return result
