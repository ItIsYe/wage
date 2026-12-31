"""Netzwerkdienst wage-pi-network (laeuft als root, startet nach NetworkManager).

- beim Start und alle 30 s: Abgleich mit den zuletzt angewendeten Einstellungen (Waechter)
- auf Anforderung aus der Oberflaeche ("Jetzt anwenden"): gespeicherte Einstellungen uebernehmen
- schreibt den Zustand fuer die Oberflaeche nach app_state (network_status)

Die Oberflaeche speichert Einstellungen nur; erst "Jetzt anwenden" macht sie zum Soll-Zustand.
So greift eine halb fertige Eingabe nicht von selbst durch.

Start: cd pi && python3 -m network.service
"""
from __future__ import annotations

import contextlib
import json
import logging
import os
import signal
import sqlite3
import sys
import time
from datetime import datetime, UTC
from pathlib import Path

from common import mode as mode_mod
from common import ramfile, secretstore

from . import settings as settings_mod
from .games_unit import GamesUnit
from .nm import Nmcli
from .profiles import AP_FILE, psk_of
from .reconcile import Context, Reconciler, _read, filename_for
from .scale import ScaleClient, checksum
from .settings import NetworkSettings, SettingsError

PI_DIR = Path(__file__).resolve().parents[1]
DB_PATH = Path(os.getenv("WAGE_PI_DATA_DIR", str(PI_DIR / "data"))) / "wage_pi.sqlite3"
LOG_PATH = PI_DIR / "logs" / "network.log"
TICK_SECONDS = 30
POLL_SECONDS = 2
MAX_EVENTS = 30

K_REQUEST, K_DONE, K_APPLIED = "network_apply_request", "network_apply_done", "network_applied"
STATUS_REFRESH_SECONDS = 600          # Status spaetestens so oft neu schreiben (Zeitstempel frisch halten)
K_STATUS, K_SERVICE_STATE = "network_status", "network_service_state"
K_LAST_STATUS, K_LAST_AT = "last_network_apply_status", "last_network_apply_at"
K_OTA_UNTIL = "esp_ota_active_until"
K_ACTION, K_ACTION_DONE, K_ACTION_RESULT = "network_action_request", "network_action_done", "network_action_result"
K_TRANSFER = "network_transfer"            # Fortschritt beim Umzug der Waage (fuer die Oberflaeche)
K_SCALE_SWITCH_STATE, K_SCALE_SWITCH_AT = "esp_wifi_switch_state", "esp_wifi_switch_at"
SCALE_WAIT_SECONDS = 180                   # so lange wartet der Pi auf die Waage im neuen Waage-WLAN

log = logging.getLogger("wage-network")


def _action_id(raw: str | None) -> str:
    try:
        return str(json.loads(raw).get("id", "")) if raw else ""
    except (ValueError, AttributeError):
        return ""


def now_iso() -> str:
    return datetime.now(UTC).isoformat()


@contextlib.contextmanager
def as_owner(path: Path):
    """Datenbank- und Log-Zugriffe als Eigentuemer der Datei (wage) statt als root.

    Sonst legte SQLite -wal/-shm-Dateien als root an, und das Backend (Benutzer wage) koennte
    danach nicht mehr in die Datenbank schreiben.
    """
    if os.geteuid() != 0:
        yield
        return
    try:
        st = path.stat() if path.exists() else path.parent.stat()
    except OSError:
        yield
        return
    if st.st_uid == 0:
        yield
        return
    os.setegid(st.st_gid)
    os.seteuid(st.st_uid)
    try:
        yield
    finally:
        os.seteuid(0)
        os.setegid(0)


class Store:
    def __init__(self, db_path: Path = DB_PATH):
        self.db_path = db_path

    @contextlib.contextmanager
    def conn(self):
        with as_owner(self.db_path):
            c = sqlite3.connect(self.db_path, timeout=15)
            try:
                yield c
                c.commit()
            finally:
                c.close()

    def get(self, *keys: str) -> dict[str, str]:
        with self.conn() as c:
            return settings_mod.read_state(c, keys)

    def put(self, values: dict[str, str]) -> None:
        with self.conn() as c:
            settings_mod.write_state(c, values)

    def current_settings(self) -> NetworkSettings:
        with self.conn() as c:
            settings_mod.migrate(c)
            return settings_mod.load(c)

    def get_applied(self) -> NetworkSettings | None:
        """Zuletzt angewendete Einstellungen, mit Passwoertern (secrets.json, Abschnitt "applied")."""
        with self.conn() as c:
            return settings_mod.applied_from_json(c, settings_mod.read_state(c, (K_APPLIED,)).get(K_APPLIED))

    def put_applied(self, s: NetworkSettings) -> None:
        """Angewendete Einstellungen merken: Passwoerter nach secrets.json, der Rest nach app_state."""
        with self.conn() as c:
            settings_mod.write_state(c, {K_APPLIED: settings_mod.applied_json(c, s)})

    def fill_settings_secrets(self, found: dict) -> None:
        """Wiederhergestellte Passwoerter in die gespeicherten Einstellungen, nur wo dort keins steht."""
        with self.conn() as c:
            secretstore.update(secretstore.path_for_conn(c),
                               lambda data: secretstore.merged(data, {"settings": found}, False))

    def secure_secrets(self) -> None:
        """Beim Start: Passwoerter aus aelteren Versionen aus der Datenbank holen und die Datei bereinigen."""
        with self.conn() as c:
            settings_mod.move_secrets_out(c)
        with as_owner(self.db_path):
            settings_mod.vacuum_if_pending(self.db_path)

    def scale_ip(self, s: NetworkSettings) -> str | None:
        """IP der Waage laut letztem Heartbeat, wenn sie im AP-Netz liegt."""
        import ipaddress
        try:
            with self.conn() as c:
                rows = c.execute("SELECT last_ip FROM devices WHERE last_ip IS NOT NULL ORDER BY last_seen_at DESC").fetchall()
        except sqlite3.Error:
            return None
        for (ip,) in rows:
            try:
                if ipaddress.IPv4Address(ip) in s.ap_network:
                    return ip
            except ValueError:
                continue
        return None

    def scale_switched_since(self, since_iso: str) -> bool:
        """Hat sich die Waage nach since_iso mit vorgemerkten Daten gemeldet (Heartbeat, Zustand 2)?"""
        st = self.get(K_SCALE_SWITCH_STATE, K_SCALE_SWITCH_AT)
        try:
            return st.get(K_SCALE_SWITCH_STATE) == "2" and \
                datetime.fromisoformat(st.get(K_SCALE_SWITCH_AT, "")) > datetime.fromisoformat(since_iso)
        except ValueError:
            return False

    def games(self) -> dict | None:
        """Spiele-Modus: Daten des Spiele-WLANs und eine Kennung dieses Spiele-Modus; sonst None."""
        with self.conn() as c:
            values = mode_mod._read(c)
            if mode_mod.effective_mode(values) != mode_mod.MODE_GAMES:
                return None
            wifi = mode_mod.games_wifi(c)
        return {**wifi, "session": values.get(mode_mod.K_MODE_SINCE, "")}

    def mode_key(self) -> str:
        """Aendert sich bei Spiele-Modus an/aus und beim Umschalten des Bands (dann sofort umstellen)."""
        values = self.get(*mode_mod.KEYS[:3], mode_mod.K_GAMES_BAND)
        mode = mode_mod.effective_mode(values)
        band = values.get(mode_mod.K_GAMES_BAND, "") if mode == mode_mod.MODE_GAMES else ""
        return f"{mode}|{values.get(mode_mod.K_MODE_SINCE, '')}|{band}"

    def ota_active(self) -> bool:
        until = self.get(K_OTA_UNTIL).get(K_OTA_UNTIL, "")
        try:
            return datetime.fromisoformat(until) > datetime.now(UTC)
        except ValueError:
            return False


def ap_credentials_changed(a: NetworkSettings, b: NetworkSettings) -> bool:
    return (a.ap_ssid, a.ap_password, a.ap_ip) != (b.ap_ssid, b.ap_password, b.ap_ip)


class Service:
    def __init__(self, store: Store, reconciler: Reconciler, scale: ScaleClient | None = None,
                 wait_seconds: float = SCALE_WAIT_SECONDS, poll_seconds: float = POLL_SECONDS,
                 games_unit: GamesUnit | None = None):
        self._written: dict[str, str] = {}      # zuletzt geschriebene Status-Werte (ohne Zeitstempel)
        # Spieldienst nur im Spiele-Modus (None: nicht steuern, z.B. in Tests)
        self.games_unit = games_unit
        self._written_at = float("-inf")
        self.store = store
        self.reconciler = reconciler
        self.scale = scale or ScaleClient()
        self.wait_seconds = wait_seconds
        self.poll_seconds = poll_seconds
        self.events: list[str] = []
        state = store.get(K_SERVICE_STATE).get(K_SERVICE_STATE)
        try:
            self.state = json.loads(state) if state else {}
        except ValueError:
            self.state = {}

    def event(self, msg: str) -> None:
        log.info(msg)
        self.events.append(f"{datetime.now().strftime('%d.%m. %H:%M:%S')} {msg}")
        del self.events[:-MAX_EVENTS]

    def applied_settings(self) -> NetworkSettings:
        s = self.store.get_applied()
        if s is None:
            # Erster Start nach dem Umbau: die gespeicherten Einstellungen waren schon aktiv
            s = self.store.current_settings()
            self.recover_passwords(s)
            self.store.put_applied(s)
        elif self.recover_passwords(s):
            self.store.put_applied(s)
        return s

    def recover_passwords(self, s: NetworkSettings) -> bool:
        """Fehlt ein Passwort (secrets.json verloren oder kaputt), es aus dem installierten NetworkManager-Profil
        holen - so laeuft der AP der Waage weiter wie bisher. Auch in die gespeicherten Einstellungen
        uebernehmen, wo dort keins steht. True, wenn etwas wiederhergestellt wurde."""
        conn_dir = getattr(getattr(self.reconciler, "paths", None), "conn_dir", None)
        if conn_dir is None:
            return False
        found = {}
        if not s.ap_password:
            pw = psk_of(_read(conn_dir / AP_FILE))
            if pw:
                s.ap_password = found["ap_password"] = pw
        for n in s.wifi_networks:
            if not n.password and n.security != "open":
                pw = psk_of(_read(conn_dir / filename_for(n)))
                if pw:
                    n.password = found.setdefault("wifi", {})[n.id] = pw
        if not found:
            return False
        self.event("Passwort aus dem NetworkManager-Profil wiederhergestellt ("
                   + ", ".join((["Waage-WLAN"] if "ap_password" in found else [])
                               + [n.ssid for n in s.wifi_networks if n.id in found.get("wifi", {})]) + ")")
        try:
            self.store.fill_settings_secrets(found)
        except OSError as e:
            log.warning("Wiederhergestellte Passwörter nicht gespeichert: %s", e)
        return True

    def run_once(self, s: NetworkSettings, force_connect: bool = False) -> dict:
        ctx = Context(settings=s, scale_ip=self.store.scale_ip(s), ota_active=self.store.ota_active(),
                      force_connect=force_connect, state=self.state, games=self.store.games())
        status = self.reconciler.run(ctx)
        status["events"] = list(self.events)
        status["applied_at"] = self.store.get(K_LAST_AT).get(K_LAST_AT, "")
        values = {K_STATUS: json.dumps(status, ensure_ascii=False),
                  K_SERVICE_STATE: json.dumps(self.state, ensure_ascii=False)}
        # Nur Geaendertes schreiben: der Abgleich laeuft alle 30 s, meist ohne Aenderung (schont die SD-Karte).
        # Der Zeitstempel allein zaehlt nicht als Aenderung; spaetestens alle STATUS_REFRESH_SECONDS wird er erneuert.
        compare = {K_STATUS: json.dumps({k: v for k, v in status.items() if k != "updated_at"}, ensure_ascii=False),
                   K_SERVICE_STATE: values[K_SERVICE_STATE]}
        due = time.monotonic() - self._written_at >= STATUS_REFRESH_SECONDS
        changed = {k: values[k] for k in values if due or self._written.get(k) != compare[k]}
        if changed:
            self.store.put(changed)
            self._written.update({k: compare[k] for k in changed})
            if due or K_STATUS in changed:
                self._written_at = time.monotonic()
        return status

    def handle_request(self, request_id: str) -> None:
        """Anforderung "Jetzt anwenden". Endet die ID auf ":wifi", werden nur WLAN-Liste und Auswahl des
        Sticks uebernommen (wirken sofort, ohne vorgemerkte AP-Aenderungen mitzunehmen)."""
        wifi_only = request_id.endswith(":wifi")
        self.event("WLAN-Liste wird übernommen" if wifi_only else "Neue Netzwerk-Einstellungen werden angewendet")
        self.store.put({K_LAST_STATUS: "applying", K_LAST_AT: now_iso()})
        try:
            current = self.store.current_settings()
            old = self.applied_settings()
            if wifi_only:
                s = NetworkSettings.from_dict(old.to_dict())
                s.wifi_networks = current.wifi_networks
                s.wifi_selected = current.wifi_selected
            else:
                s = current
            settings_mod.validate(s)
        except SettingsError as e:
            msg = f"error: {e}"
            self.event(f"Nicht angewendet: {e}")
            self.store.put({K_LAST_STATUS: msg, K_DONE: request_id})
            return
        if not wifi_only and ap_credentials_changed(s, old):
            # Name/Passwort/IP des Waage-WLANs: entweder mit der Waage zusammen umziehen oder nur,
            # wenn der Benutzer ausdruecklich bestaetigt hat (Waage aus / alte Firmware / IP geaendert)
            if request_id.endswith(":transfer"):
                self.transfer_and_apply(request_id, s, old)
                return
            if not request_id.endswith(":confirmed"):
                msg = "error: Änderung am Waage-WLAN braucht eine Bestätigung (die Waage würde sonst den Pi verlieren)."
                self.event(msg.split(": ", 1)[1])
                self.store.put({K_LAST_STATUS: msg, K_DONE: request_id})
                return
            self.event("Waage-WLAN wird ohne die Waage geändert (bestätigt) – die Waage muss danach umgestellt werden")
        self.store.put_applied(s)
        status = self.run_once(s, force_connect=True)
        problems = [x for x in (status["ap"].get("error"), status["ap"].get("pending"), status["stick"].get("error")) if x]
        if status["ap"].get("error"):
            result = f"error: {status['ap']['error']}"
        elif problems:
            result = "applied: " + " ".join(problems)
        else:
            parts = [] if wifi_only else [f"Waage-WLAN {s.ap_ssid} auf Kanal {status['ap'].get('channel')}"]
            if status["stick"].get("connected"):
                parts.append(f"USB-Stick verbunden mit {status['stick']['ssid']}")
            elif wifi_only:
                parts.append("USB-Stick nicht verbunden" if not s.wifi_selected else "WLAN übernommen")
            result = "applied: " + ", ".join(parts)
        self.event(result.split(": ", 1)[1])
        self.store.put({K_LAST_STATUS: result, K_LAST_AT: now_iso(), K_DONE: request_id})

    def _transfer_step(self, msg: str) -> None:
        self.event(msg)
        self.store.put({K_TRANSFER: json.dumps({"step": msg, "at": now_iso()}, ensure_ascii=False)})

    def _finish_transfer(self, request_id: str, result: str) -> None:
        self.event(result.split(": ", 1)[1])
        self.store.put({K_LAST_STATUS: result, K_LAST_AT: now_iso(), K_DONE: request_id, K_TRANSFER: ""})

    def transfer_and_apply(self, request_id: str, new: NetworkSettings, old: NetworkSettings) -> None:
        """Waage zieht mit ins geaenderte Waage-WLAN (Ablauf mit Sicherheiten, Gegenstueck: wifi_switch.h).

        1. Neue Daten bei der Waage vormerken, Pruefsumme vergleichen - sonst bleibt alles, wie es ist
        2. AP umstellen
        3. Bis zu SCALE_WAIT_SECONDS warten, bis sich die Waage mit den neuen Daten meldet
        4. Freigabe an die Waage - oder alles zurueck (AP und gespeicherte Einstellungen); die Waage faellt
           nach ihrer eigenen Wartezeit (5 min) ebenfalls zurueck
        """
        scale_ip = self.store.scale_ip(old)
        if not scale_ip:
            self._finish_transfer(request_id, "error: IP der Waage unbekannt – Waage-WLAN wurde nicht geändert.")
            return
        cs = checksum(new.ap_ssid, new.ap_password)
        self._transfer_step("Neue Zugangsdaten werden bei der Waage vorgemerkt")
        r = self.scale.post(scale_ip, "/api/wifi/switch", {"ssid": new.ap_ssid, "password": new.ap_password})
        if not r.ok or r.data.get("checksum") != cs:
            why = r.message if not r.ok else "Prüfsumme passt nicht"
            self._finish_transfer(request_id, f"error: Die Waage hat die neuen Zugangsdaten nicht übernommen ({why}) – "
                                              "Waage-WLAN wurde nicht geändert.")
            return

        switch_at = now_iso()
        self._transfer_step("Waage-WLAN wird umgestellt")
        self.store.put_applied(new)
        status = self.run_once(new, force_connect=True)
        if status["ap"].get("pending"):
            # AP wurde nicht umgestellt (z.B. Firmware-Update der Waage laeuft): Umzug abbrechen
            self.store.put_applied(old)
            self.scale.post(scale_ip, "/api/wifi/switch/cancel", {})
            self.run_once(old)
            self._finish_transfer(request_id, f"error: {status['ap']['pending']} Waage-WLAN wurde nicht geändert – "
                                              "bitte danach erneut anwenden.")
            return
        if status["ap"].get("error"):
            self.revert_ap(old)
            self.scale.post(scale_ip, "/api/wifi/switch/cancel", {})
            self._finish_transfer(request_id, f"error: Neues Waage-WLAN startet nicht ({status['ap']['error']}) – "
                                              "alte Zugangsdaten wiederhergestellt.")
            return

        self._transfer_step(f"Warte, bis sich die Waage über das neue Waage-WLAN meldet (bis {int(self.wait_seconds // 60)} Minuten)")
        deadline = time.monotonic() + self.wait_seconds
        seen = False
        while time.monotonic() < deadline:
            if self.store.scale_switched_since(switch_at):
                seen = True
                break
            time.sleep(self.poll_seconds)
        if seen:
            self._transfer_step("Waage hat sich gemeldet – Freigabe")
            c = self.scale.post(scale_ip, "/api/wifi/switch/commit", {"checksum": cs})
            note = "" if c.ok else " (Freigabe nicht bestätigt – die Waage übernimmt die Daten nach 3 Minuten selbst)"
            self.run_once(new)
            self._finish_transfer(request_id, f"applied: Waage-WLAN geändert, die Waage hat die neuen Zugangsdaten übernommen{note}.")
            return
        self._transfer_step("Waage hat sich nicht gemeldet – alte Zugangsdaten werden wiederhergestellt")
        self.revert_ap(old)
        self._finish_transfer(request_id, "error: Die Waage hat sich nicht über das neue Waage-WLAN gemeldet – alte Zugangsdaten "
                                          "wiederhergestellt. Die Waage verbindet sich in einigen Minuten wieder von selbst.")

    def revert_ap(self, old: NetworkSettings) -> None:
        """AP auf den alten Stand; auch die gespeicherten Einstellungen, damit die gescheiterte Aenderung
        nicht spaeter versehentlich erneut angewendet wird."""
        self.store.put_applied(old)
        try:
            cur = self.store.current_settings()
            cur.ap_ssid, cur.ap_password, cur.ap_ip = old.ap_ssid, old.ap_password, old.ap_ip
            with self.store.conn() as c:
                settings_mod.save(c, cur)
        except SettingsError as e:
            log.warning("Gespeicherte Einstellungen konnten nicht zurückgesetzt werden: %s", e)
        self.run_once(old)

    @staticmethod
    def _test_password(action_id: str) -> str:
        """Passwort fuer "WLAN testen": das Backend legt es im Arbeitsspeicher ab (nicht in der Datenbank);
        nach dem Lesen wird die Datei geloescht."""
        data = ramfile.read_json(ramfile.WIFI_TEST_FILE) or {}
        ramfile.remove(ramfile.WIFI_TEST_FILE)
        return str(data.get("password") or "") if data.get("id") == action_id else ""

    def handle_action(self, raw: str) -> None:
        """Aktion aus der Oberflaeche: "test" (Zugangsdaten ausprobieren, ohne zu speichern).
        Das Ergebnis landet in network_action_result."""
        try:
            action = json.loads(raw)
        except ValueError:
            action = {}
        action_id = str(action.get("id", ""))
        # Passwort eines Tests nicht laenger als noetig in der Datenbank lassen
        self.store.put({K_ACTION: json.dumps({"id": action_id, "type": action.get("type")}), K_ACTION_DONE: ""})
        ctx = Context(settings=self.applied_settings(), state=self.state)
        try:
            if self.store.games() is not None:
                result = {"ok": False, "message": "Im Spiele-Modus ist der USB-Stick belegt – Test erst danach."}
            elif action.get("type") == "test":
                net = settings_mod.WifiNetwork.from_dict(action.get("network") or {})
                net.password = net.password or self._test_password(action_id)
                result = self.reconciler.test_network(ctx, net)
            else:
                result = {"ok": False, "message": "Unbekannte Aktion"}
        except Exception as e:  # Ergebnis muss immer zurueck, sonst wartet die Oberflaeche ewig
            log.exception("Aktion fehlgeschlagen")
            result = {"ok": False, "message": f"Fehler: {e}"}
        self.event(result["message"])
        result.update({"id": action_id, "type": action.get("type"), "finished_at": now_iso()})
        self.store.put({K_ACTION_RESULT: json.dumps(result, ensure_ascii=False), K_ACTION_DONE: action_id,
                        K_SERVICE_STATE: json.dumps(self.state, ensure_ascii=False)})
        self.run_once(ctx.settings)

    def loop(self) -> None:
        last_tick = 0.0
        last_mode = None
        while True:
            try:
                req = self.store.get(K_REQUEST, K_DONE, K_ACTION, K_ACTION_DONE)
                action_id = _action_id(req.get(K_ACTION))
                mode_key = self.store.mode_key()
                games = mode_key.startswith(mode_mod.MODE_GAMES)
                if self.games_unit:
                    self.games_unit.poll()
                if mode_key != last_mode:
                    # Spiele-Modus an/aus: sofort umstellen, nicht erst beim naechsten 30-s-Takt
                    if last_mode is not None:
                        self.event("Spiele-Modus beginnt" if games else "Spiele-Modus endet")
                    last_mode = mode_key
                    if self.games_unit:
                        self.games_unit.ensure(games)   # vor dem (langsamen) WLAN-Umbau starten
                    self.run_once(self.applied_settings(), force_connect=True)
                    last_tick = time.monotonic()
                elif req.get(K_REQUEST) and req.get(K_REQUEST) != req.get(K_DONE):
                    self.handle_request(req[K_REQUEST])
                    last_tick = time.monotonic()
                elif action_id and action_id != req.get(K_ACTION_DONE):
                    self.handle_action(req[K_ACTION])
                    last_tick = time.monotonic()
                elif time.monotonic() - last_tick >= TICK_SECONDS:
                    if self.games_unit:
                        self.games_unit.ensure(games)   # z.B. Spieldienst abgestuerzt oder von Hand gestartet
                    self.run_once(self.applied_settings())
                    last_tick = time.monotonic()
            except Exception as e:  # der Waechter darf nie stehen bleiben
                log.exception("Fehler im Netzwerkdienst: %s", e)
                last_tick = time.monotonic()
            time.sleep(POLL_SECONDS)


def setup_logging() -> None:
    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stdout)]
    with as_owner(LOG_PATH):
        try:
            LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
            if LOG_PATH.exists() and LOG_PATH.stat().st_size > 1_000_000:
                LOG_PATH.write_text("")
            handlers.append(logging.FileHandler(LOG_PATH, encoding="utf-8"))
        except OSError:
            pass
    logging.basicConfig(level=logging.INFO, format="[%(asctime)s] %(message)s", handlers=handlers)


def main() -> None:
    setup_logging()
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    nm = Nmcli()
    for _ in range(30):  # beim Booten auf NetworkManager warten
        if nm.running():
            break
        time.sleep(2)
    store = Store()
    service = None

    def event(msg: str) -> None:
        if service:
            service.event(msg)
        else:
            log.info(msg)

    try:
        store.secure_secrets()
    except Exception as e:          # darf den Start nie verhindern
        log.warning("Passwörter konnten nicht aus der Datenbank verschoben werden: %s", e)
    service = Service(store, Reconciler(nm, log=event), games_unit=GamesUnit(log=event))
    service.event(f"Netzwerkdienst gestartet (NetworkManager {'.'.join(map(str, service.reconciler.version))})")
    service.loop()


if __name__ == "__main__":
    main()
