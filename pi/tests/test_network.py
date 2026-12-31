"""Netzwerkdienst: Datenmodell, Profile und Abgleich gegen ein nachgebautes NetworkManager."""
import json
import sqlite3
from pathlib import Path

import pytest

from network import settings as net
from network.adapters import Adapter
from network.nm import Connection, Device, Result, ScanEntry, explain, terse_fields
from network.profiles import AP_ID, ap_profile, channel_of, profile_uuid, wifi_profile
from network.reconcile import Context, Paths, Reconciler

AP_MAC, USB_MAC = "D8:3A:DD:00:00:02", "50:91:E3:00:00:01"


def settings(**kw):
    base = dict(mode="ap_client", ap_ssid="wage-net", ap_password="geheim12345", ap_ip="192.168.50.1",
                ap_channel="auto",
                wifi_networks=[net.WifiNetwork(id="a1", ssid="Home Wlan", password="pass#wort!+"),
                               net.WifiNetwork(id="b2", ssid="Smarthome", password="anderes-pw")],
                wifi_selected="a1")
    base.update(kw)
    return net.NetworkSettings(**base)


def fake_sysfs(tmp_path, usb_stick=True, usb_name="wlan0", onboard_name="wlan1"):
    sysfs = tmp_path / "sys"
    items = [(onboard_name, "platform/mmc1", AP_MAC)]
    if usb_stick:
        items.append((usb_name, "usb1/1-1/1-1:1.0", USB_MAC))
    for name, devpath, mac in items:
        dev = tmp_path / "devices" / devpath / name
        dev.mkdir(parents=True)
        phy = tmp_path / "phy" / name
        phy.mkdir(parents=True)
        (phy / "macaddress").write_text(mac.lower() + "\n")
        (sysfs / name).mkdir(parents=True)
        (sysfs / name / "device").symlink_to(dev)
        (sysfs / name / "phy80211").symlink_to(phy)
    return str(sysfs)


class FakeNM:
    """Nachbau der nmcli-Aufrufe: Profile kommen aus den Keyfiles im Testordner."""

    def __init__(self, conn_dir: Path, version=(1, 42, 4)):
        self.conn_dir = conn_dir
        self.ver = version
        self.calls: list[tuple] = []
        self.active: dict[str, str] = {}      # uuid -> Geraet
        self.extra: list[Connection] = []     # fremde/alte Profile
        self.scan_result = [ScanEntry("Home Wlan", 6, 80, "WPA2"), ScanEntry("Nachbar", 1, 70, "WPA2"),
                            ScanEntry("Nachbar2", 1, 60, "WPA2"), ScanEntry("wage-net", 6, 99, "WPA2")]
        self.up_fail: dict[str, str] = {}     # uuid -> Fehlertext
        self.connect_output = "Device 'wlan0' successfully activated"
        self.connect_ok = True
        self.devices_state = {"wlan0": "disconnected", "wlan1": "disconnected"}
        self.stations_result = {}
        self.neigh = None
        self.caps = {"ap": True, "ch36": True}   # Faehigkeiten des Sticks (iw phy info)
        self.up_fail_band: dict[str, str] = {}   # "a"/"bg" -> Fehlertext (Spiele-WLAN)

    def _profiles(self):
        out = []
        for f in sorted(self.conn_dir.glob("*.nmconnection")):
            kv = dict(line.split("=", 1) for line in f.read_text().splitlines() if "=" in line)
            out.append(Connection(kv["id"], kv["uuid"], "802-11-wireless", self.active.get(kv["uuid"], ""),
                                  str(f), kv.get("autoconnect", "true") == "true"))
        return out

    def version(self):
        return self.ver

    def connections(self):
        return self._profiles() + [
            Connection(c.name, c.uuid, c.type, self.active.get(c.uuid, ""), c.filename, c.autoconnect) for c in self.extra]

    def devices(self):
        return [Device(n, "wifi", st, "") for n, st in self.devices_state.items()]

    def scan(self, ifname, rescan=False):
        self.calls.append(("scan", ifname, rescan))
        return list(self.scan_result)

    def ip4(self, ifname):
        return "192.168.178.50"

    def active_signal(self, ifname):
        if self.devices_state.get(ifname, "").startswith("connected"):
            return "Home Wlan", 70, 36
        return "", None, None

    def stations(self, ifname):
        return dict(self.stations_result)

    def neighbor_mac(self, ip):
        return self.neigh

    def internet(self, ifname):
        return True

    def phy_caps(self, ifname):
        return dict(self.caps)

    def load(self, path):
        self.calls.append(("load", Path(path).name))
        return Result(True, "")

    def reload(self):
        self.calls.append(("reload",))
        return Result(True, "")

    def up(self, uuid, wait=30):
        self.calls.append(("up", uuid))
        if uuid in self.up_fail:
            return Result(False, self.up_fail[uuid])
        text = next((f.read_text() for f in self.conn_dir.glob("*.nmconnection") if f"uuid={uuid}" in f.read_text()), "")
        for band, err in self.up_fail_band.items():
            if f"band={band}\n" in text:
                return Result(False, err)
        dev = "wlan1" if "mode=ap" in text and USB_MAC not in text else "wlan0"
        self.active = {u: d for u, d in self.active.items() if d != dev}
        self.active[uuid] = dev
        return Result(True, "")

    def delete(self, uuid):
        self.calls.append(("delete", uuid))
        self.extra = [c for c in self.extra if c.uuid != uuid]
        for f in self.conn_dir.glob("*.nmconnection"):
            if f"uuid={uuid}" in f.read_text():
                f.unlink()
        self.active.pop(uuid, None)
        return Result(True, "")

    def disable_autoconnect(self, uuid):
        self.calls.append(("noauto", uuid))
        for c in self.extra:
            if c.uuid == uuid:
                c.autoconnect = False
        return Result(True, "")

    def device_connect(self, ifname, wait=30):
        self.calls.append(("connect", ifname))
        if self.connect_ok:
            self.devices_state[ifname] = "connected"
            self.active[profile_uuid("wage-wlan-a1")] = ifname
        return Result(self.connect_ok, self.connect_output)


@pytest.fixture()
def rig(tmp_path):
    conn_dir = tmp_path / "nm"
    conn_dir.mkdir()
    paths = Paths(conn_dir=conn_dir, dhcp_conf=tmp_path / "dnsmasq" / "wage-dhcp.conf",
                  legacy_dispatcher=tmp_path / "dispatcher" / "99-wage-eth-route", sysfs=fake_sysfs(tmp_path))
    fake = FakeNM(conn_dir)
    logs: list[str] = []
    return fake, Reconciler(fake, paths, log=logs.append), paths, logs


# --- Datenmodell ---------------------------------------------------------------------------
def test_validate_rules():
    net.validate(settings())
    for bad in (dict(mode="client"), dict(ap_password="kurz"), dict(ap_channel="13"), dict(ap_ip="192.168.50.255"),
                dict(ap_ip="8.8.8.8"), dict(ap_ssid=" wage")):
        with pytest.raises(net.SettingsError):
            net.validate(settings(**bad))
    dup = [net.WifiNetwork(id="x", ssid="A", password="12345678"), net.WifiNetwork(id="y", ssid="A", password="12345678")]
    with pytest.raises(net.SettingsError):
        net.validate(settings(wifi_networks=dup))
    with pytest.raises(net.SettingsError):
        net.validate(settings(wifi_networks=[net.WifiNetwork(id="x", ssid="wage-net", password="12345678")]))
    net.validate(settings(wifi_networks=[net.WifiNetwork(id="x", ssid="Cafe")], wifi_selected="x"))  # offenes WLAN


def test_dhcp_range_never_covers_scale_or_ap():
    s = settings()
    assert net.dhcp_range(s) == ("192.168.50.150", "192.168.50.199")
    assert net.dhcp_range(s, "192.168.50.160") == ("192.168.50.100", "192.168.50.149")
    assert net.dhcp_range(settings(ap_ip="10.0.7.120"), "10.0.7.100") == ("10.0.7.150", "10.0.7.199")
    assert net.dhcp_range(settings(ap_ip="10.0.7.160"), "10.0.7.120") == ("10.0.7.200", "10.0.7.249")


def test_choose_channel_ignores_own_ap_and_keeps_current():
    scan = [(1, 70, "A"), (1, 60, "B"), (6, 80, "C"), (11, 20, "D"), (6, 99, "wage-net")]
    assert net.choose_channel(scan, "wage-net", None) == 11
    assert net.choose_channel(scan, "wage-net", 11) == 11
    # bisheriger Kanal bleibt, wenn der andere nur wenig freier ist
    assert net.choose_channel([(6, 25, "X"), (1, 15, "Y"), (11, 15, "Z")], "wage-net", 6) == 6
    # deutlich freier -> Wechsel
    assert net.choose_channel([(6, 90, "X"), (6, 80, "Z"), (11, 10, "Y")], "wage-net", 6) == 1


def test_migrate_old_settings(tmp_path):
    c = sqlite3.connect(tmp_path / "db.sqlite3")
    c.execute("CREATE TABLE app_state(key TEXT PRIMARY KEY, value TEXT)")
    c.executemany("INSERT INTO app_state VALUES(?,?)", [
        ("network_mode", "client"), ("client_ssid", "Home Wlan"), ("client_password", "pw-12345"),
        ("ap_channel", "6"), ("ap_dhcp_start", "192.168.50.50"), ("ap_password", "geheim12345")])
    assert net.migrate(c) is True
    s = net.load(c)
    assert s.mode == "ap_client" and s.ap_channel == "auto"
    assert [(n.ssid, n.password) for n in s.wifi_networks] == [("Home Wlan", "pw-12345")]
    assert s.wifi_selected == s.wifi_networks[0].id
    assert net.migrate(c) is False  # nur einmal
    assert c.execute("SELECT COUNT(*) FROM app_state WHERE key='client_ssid'").fetchone()[0] == 0


# --- Profile -------------------------------------------------------------------------------
def test_ap_profile_keyfile():
    p = ap_profile(settings(ap_password="a\\b c"), Adapter("wlan1", False, AP_MAC), 11, ("192.168.50.150", "192.168.50.199"))
    assert "mode=ap" in p.text and "band=bg" in p.text and "channel=11" in p.text
    assert f"mac-address={AP_MAC}" in p.text and "interface-name" not in p.text
    assert "psk=a\\\\b c" in p.text and "shared-dhcp-range=192.168.50.150,192.168.50.199" in p.text
    assert "pmf=0" in p.text and "autoconnect-retries=0" in p.text
    assert channel_of(p.text) == 11
    byname = ap_profile(settings(), Adapter("wlan1", False, AP_MAC), 6, None, bind_by_name=True)
    assert "interface-name=wlan1" in byname.text and "mac-address" not in byname.text
    assert "shared-dhcp-range" not in byname.text


def test_wifi_profile_security_and_ssid():
    stick = Adapter("wlan0", True, USB_MAC)
    p = wifi_profile(net.WifiNetwork(id="a1", ssid="Home Wlan", password="pw#12345"), 50, stick, "WPA2 WPA3")
    assert "key-mgmt=wpa-psk" in p.text and "ssid=Home Wlan" in p.text and "autoconnect-priority=50" in p.text
    assert "powersave=2" in p.text
    sae = wifi_profile(net.WifiNetwork(id="a1", ssid="Neu", password="pw#12345"), 49, stick, "WPA3")
    assert "key-mgmt=sae" in sae.text
    open_ = wifi_profile(net.WifiNetwork(id="c", ssid="Café;1"), 48, stick, None)
    assert "[wifi-security]" not in open_.text
    assert "ssid=" + "".join(f"{b};" for b in "Café;1".encode()) in open_.text


def test_terse_and_explain():
    assert terse_fields(r"Home\:Wlan:6:80") == ["Home:Wlan", "6", "80"]
    assert "Passwort falsch" in explain("Error: Connection activation failed: Secrets were required, but not provided")
    assert "nicht gefunden" in explain("Error: No network with SSID 'X' found.")


# --- Abgleich ------------------------------------------------------------------------------
def test_first_run_creates_profiles_and_binds_to_mac(rig):
    fake, rec, paths, logs = rig
    paths.legacy_dispatcher.parent.mkdir(parents=True)
    paths.legacy_dispatcher.write_text("#!/bin/sh\n")
    fake.extra = [Connection("wage-net-client", "old-client", "802-11-wireless", "", "/x", True),
                  Connection("preconfigured", "imager", "802-11-wireless", "", "/y", True)]
    st = rec.run(Context(settings=settings()))
    assert st["ap"]["active"] and st["ap"]["error"] is None
    ap_text = (paths.conn_dir / "wage-net-ap.nmconnection").read_text()
    assert f"mac-address={AP_MAC}" in ap_text and "channel=11" in ap_text  # 11 am freiesten, eigener AP zaehlt nicht
    assert ("scan", "wlan0", True) in fake.calls                            # Kanal-Scan ueber den Stick
    assert (paths.dhcp_conf.read_text() == "dhcp-range=192.168.50.150,192.168.50.199,255.255.255.0,12h\n")
    wifi = sorted(f.name for f in paths.conn_dir.glob("wage-wlan-*"))
    assert wifi == ["wage-wlan-a1.nmconnection"]          # nur das ausgewaehlte WLAN bekommt ein Profil
    assert f"mac-address={USB_MAC}" in (paths.conn_dir / "wage-wlan-a1.nmconnection").read_text()
    assert ("delete", "old-client") in fake.calls and ("noauto", "imager") in fake.calls
    assert not paths.legacy_dispatcher.exists()
    assert ("connect", "wlan0") in fake.calls and st["stick"]["connected"]
    assert st["stick"]["ssid"] == "Home Wlan" and st["stick"]["networks"][0]["active"]
    # Dateien gehoeren nur dem Eigentuemer (sonst ignoriert NetworkManager sie)
    assert oct((paths.conn_dir / "wage-net-ap.nmconnection").stat().st_mode & 0o777) == "0o600"


def test_second_run_changes_nothing(rig):
    fake, rec, paths, _ = rig
    rec.run(Context(settings=settings()))
    fake.calls.clear()
    st = rec.run(Context(settings=settings()))
    assert not [c for c in fake.calls if c[0] in ("load", "up", "delete", "connect")]
    assert st["ap"]["active"] and st["ap"]["channel"] == 11


def test_wifi_change_leaves_ap_alone(rig):
    fake, rec, paths, _ = rig
    rec.run(Context(settings=settings()))
    fake.calls.clear()
    s = settings()
    s.wifi_networks[0].password = "neues-passwort"
    s.wifi_networks.pop(1)
    rec.run(Context(settings=s))
    ap_uuid = profile_uuid(AP_ID)
    assert ("up", ap_uuid) not in fake.calls and ("load", "wage-net-ap.nmconnection") not in fake.calls
    assert ("up", profile_uuid("wage-wlan-a1")) in fake.calls          # aktives WLAN neu verbunden
    assert not (paths.conn_dir / "wage-wlan-b2.nmconnection").exists()


def test_ap_change_waits_for_scale_update(rig):
    fake, rec, paths, _ = rig
    rec.run(Context(settings=settings()))
    fake.calls.clear()
    st = rec.run(Context(settings=settings(ap_password="ganz-neues-pw"), ota_active=True))
    assert st["ap"]["pending"] and ("up", profile_uuid(AP_ID)) not in fake.calls
    assert "geheim12345" in (paths.conn_dir / "wage-net-ap.nmconnection").read_text()
    st = rec.run(Context(settings=settings(ap_password="ganz-neues-pw"), ota_active=False))
    assert ("up", profile_uuid(AP_ID)) in fake.calls and st["ap"]["pending"] is None


def test_ap_down_is_restarted_without_channel_hop(rig):
    fake, rec, paths, _ = rig
    rec.run(Context(settings=settings()))
    fake.active.pop(profile_uuid(AP_ID))                   # AP ausgefallen
    fake.scan_result = [ScanEntry("X", 11, 90, "WPA2"), ScanEntry("Y", 11, 80, "WPA2")]  # 11 jetzt voll
    fake.calls.clear()
    st = rec.run(Context(settings=settings()))
    assert ("up", profile_uuid(AP_ID)) in fake.calls and st["ap"]["active"]
    assert st["ap"]["channel"] == 1                         # Neustart ohnehin noetig -> freierer Kanal


def test_fixed_channel_and_new_nm_uses_profile_dhcp(rig, tmp_path):
    fake, rec, paths, _ = rig
    fake.ver = (1, 52, 0)
    paths.dhcp_conf.parent.mkdir(parents=True)
    paths.dhcp_conf.write_text("dhcp-range=alt\n")
    st = rec.run(Context(settings=settings(ap_channel="6")))
    text = (paths.conn_dir / "wage-net-ap.nmconnection").read_text()
    assert "channel=6" in text and "shared-dhcp-range=192.168.50.150,192.168.50.199" in text
    assert not paths.dhcp_conf.exists() and st["ap"]["channel"] == 6
    assert not [c for c in fake.calls if c[0] == "scan" and c[2]]   # fester Kanal: kein Kanal-Scan


def test_mac_binding_falls_back_to_name(rig):
    fake, rec, paths, logs = rig
    ctx = Context(settings=settings())
    fake.up_fail[profile_uuid(AP_ID)] = "Error: Connection activation failed: No suitable device found"
    first = {"done": False}
    orig_up = fake.up

    def up(uuid, wait=30):
        if uuid == profile_uuid(AP_ID) and "interface-name=wlan1" in (paths.conn_dir / "wage-net-ap.nmconnection").read_text():
            fake.up_fail.pop(uuid, None)
            first["done"] = True
        return orig_up(uuid, wait)
    fake.up = up
    st = rec.run(ctx)
    assert first["done"] and st["ap"]["active"] and st["ap"]["bind"] == "Name wlan1"
    assert ctx.state["ap_bind"] == f"name:{AP_MAC}"


def test_stick_missing_keeps_ap(rig, tmp_path):
    fake, rec, paths, _ = rig
    rec.run(Context(settings=settings()))
    paths.sysfs = fake_sysfs(tmp_path / "nostick", usb_stick=False)
    st = rec.run(Context(settings=settings()))
    assert st["ap"]["active"] and not st["stick"]["present"]
    assert "USB-WLAN-Stick" in st["stick"]["error"]
    assert not list(paths.conn_dir.glob("wage-wlan-*"))


def test_wrong_password_is_reported(rig):
    fake, rec, paths, _ = rig
    fake.connect_ok = False
    fake.connect_output = "Error: Connection activation failed: Secrets were required, but not provided"
    st = rec.run(Context(settings=settings()))
    assert st["ap"]["active"] and not st["stick"]["connected"]
    assert "Passwort falsch" in st["stick"]["error"]


def test_scale_signal_in_status(rig):
    fake, rec, paths, _ = rig
    fake.stations_result = {"aa:bb:cc:dd:ee:ff": -58, "11:22:33:44:55:66": -70}
    fake.neigh = "aa:bb:cc:dd:ee:ff"
    st = rec.run(Context(settings=settings(), scale_ip="192.168.50.100"))
    assert st["ap"]["scale_connected"] and st["ap"]["scale_signal_dbm"] == -58 and st["ap"]["clients"] == 2


def test_mode_ap_removes_wifi_profiles(rig):
    fake, rec, paths, _ = rig
    rec.run(Context(settings=settings()))
    rec.run(Context(settings=settings(mode="ap")))
    assert not list(paths.conn_dir.glob("wage-wlan-*"))


# --- Dienst --------------------------------------------------------------------------------
def test_service_applies_request(tmp_path, rig):
    from network.service import Service, Store
    fake, rec, paths, _ = rig
    db_path = tmp_path / "wage.sqlite3"
    c = sqlite3.connect(db_path)
    c.execute("CREATE TABLE app_state(key TEXT PRIMARY KEY, value TEXT)")
    c.execute("CREATE TABLE devices(device_id TEXT, last_ip TEXT, last_seen_at TEXT)")
    c.execute("INSERT INTO devices VALUES('waage-01', '192.168.50.100', '2026-12-26T10:00:00+00:00')")
    net.migrate(c)
    net.save(c, settings())
    c.commit()
    c.close()
    store = Store(db_path)
    svc = Service(store, rec)
    svc.applied_settings()                                   # erster Start: gespeicherte Werte gelten
    s = store.current_settings()
    s.ap_password = "neues-ap-pw"
    with store.conn() as conn:
        net.save(conn, s)
    # AP-Passwort geaendert ohne Bestaetigung/Umzug -> abgelehnt, nichts geaendert
    svc.handle_request("req-0")
    assert store.get("last_network_apply_status")["last_network_apply_status"].startswith("error: Änderung am Waage-WLAN")
    assert store.get_applied().ap_password == "geheim12345"
    store.put({"network_apply_request": "req-1:confirmed"})
    svc.handle_request("req-1:confirmed")
    st = store.get("network_apply_done", "last_network_apply_status", "network_applied", "network_status")
    assert st["network_apply_done"] == "req-1:confirmed" and st["last_network_apply_status"].startswith("applied")
    assert store.get_applied().ap_password == "neues-ap-pw"
    assert json.loads(st["network_status"])["ap"]["active"]
    # Waechter-Lauf nutzt den angewendeten Stand
    assert svc.applied_settings().ap_password == "neues-ap-pw"


def test_failed_fallback_keeps_mac_binding(rig):
    fake, rec, paths, _ = rig
    ctx = Context(settings=settings())
    fake.up_fail[profile_uuid(AP_ID)] = "Error: Connection activation failed: No suitable device found"
    st = rec.run(ctx)
    assert not st["ap"]["active"] and "AP startet nicht" in st["ap"]["error"]
    assert "ap_bind" not in ctx.state
    assert f"mac-address={AP_MAC}" in (paths.conn_dir / "wage-net-ap.nmconnection").read_text()


# --- Schritt 2: WLAN-Liste, Test, Verbinden ------------------------------------------------
def test_status_shows_visibility_of_networks(rig):
    fake, rec, paths, _ = rig
    st = rec.run(Context(settings=settings()))
    nets = {n["ssid"]: n for n in st["stick"]["networks"]}
    assert nets["Home Wlan"]["visible"] and nets["Home Wlan"]["signal"] == 80 and nets["Home Wlan"]["active"]
    assert not nets["Smarthome"]["visible"] and not nets["Smarthome"]["selected"] and nets["Home Wlan"]["selected"]


def test_selecting_other_network_switches_stick(rig):
    fake, rec, paths, _ = rig
    rec.run(Context(settings=settings()))
    fake.calls.clear()
    st = rec.run(Context(settings=settings(wifi_selected="b2"), force_connect=True))
    assert not (paths.conn_dir / "wage-wlan-a1.nmconnection").exists()
    assert (paths.conn_dir / "wage-wlan-b2.nmconnection").exists()
    assert ("delete", profile_uuid("wage-wlan-a1")) in fake.calls
    assert ("up", profile_uuid(AP_ID)) not in fake.calls
    # "nicht verbinden": kein Profil mehr, AP laeuft weiter
    st = rec.run(Context(settings=settings(wifi_selected="")))
    assert not list(paths.conn_dir.glob("wage-wlan-*")) and st["ap"]["active"]


def test_validate_selected_must_exist():
    with pytest.raises(net.SettingsError):
        net.validate(settings(wifi_selected="weg"))
    net.validate(settings(wifi_selected=""))


def test_test_network_restores_previous_connection(rig):
    fake, rec, paths, _ = rig
    ctx = Context(settings=settings())
    rec.run(ctx)
    previous = profile_uuid("wage-wlan-a1")
    assert fake.active.get(previous) == "wlan0"
    fake.calls.clear()
    r = rec.test_network(ctx, net.WifiNetwork(id="x", ssid="Home Wlan", password="probier-mal"))
    test_uuid = profile_uuid("wage-wlantest")
    assert r["ok"] and "Internet: ja" in r["message"]
    assert ("up", test_uuid) in fake.calls and ("delete", test_uuid) in fake.calls
    assert fake.calls[-1] == ("up", previous)                       # alte Verbindung wieder da
    assert not (paths.conn_dir / "wage-wlantest.nmconnection").exists()
    assert ("up", profile_uuid(AP_ID)) not in fake.calls            # AP unberuehrt


def test_test_network_wrong_password_and_invisible(rig):
    fake, rec, paths, _ = rig
    ctx = Context(settings=settings())
    rec.run(ctx)
    fake.up_fail[profile_uuid("wage-wlantest")] = "Error: Connection activation failed: Secrets were required, but not provided"
    r = rec.test_network(ctx, net.WifiNetwork(id="x", ssid="Home Wlan", password="falsch-falsch"))
    assert not r["ok"] and "Passwort falsch" in r["message"]
    fake.calls.clear()
    r = rec.test_network(ctx, net.WifiNetwork(id="x", ssid="Gibt es nicht", password="12345678"))
    assert not r["ok"] and "nicht zu sehen" in r["message"]
    assert not [c for c in fake.calls if c[0] in ("up", "load")]    # nichts angefasst


def _service(tmp_path, rec):
    from network.service import Service, Store
    db_path = tmp_path / "wage.sqlite3"
    c = sqlite3.connect(db_path)
    c.execute("CREATE TABLE app_state(key TEXT PRIMARY KEY, value TEXT)")
    c.execute("CREATE TABLE devices(device_id TEXT, last_ip TEXT, last_seen_at TEXT)")
    net.migrate(c)
    net.save(c, settings())
    c.commit()
    c.close()
    store = Store(db_path)
    svc = Service(store, rec)
    svc.applied_settings()
    return svc, store


def test_wifi_only_apply_keeps_pending_ap_changes(tmp_path, rig):
    fake, rec, paths, _ = rig
    svc, store = _service(tmp_path, rec)
    s = store.current_settings()
    s.ap_password = "vorgemerkt-123"                  # gespeichert, aber nicht angewendet
    s.wifi_networks.append(net.WifiNetwork(id="c3", ssid="Hotspot", password="handy-1234"))
    s.wifi_selected = "c3"
    with store.conn() as conn:
        net.save(conn, s)
    svc.handle_request("req-2:wifi")
    applied = json.loads(store.get("network_applied")["network_applied"])
    assert applied["ap_password"] == "" and all(n["password"] == "" for n in applied["wifi_networks"])   # nicht in der DB
    assert store.get_applied().ap_password == "geheim12345"                  # vorgemerktes AP-Passwort nicht uebernommen
    assert next(n for n in store.get_applied().wifi_networks if n.id == "c3").password == "handy-1234"
    assert [n["ssid"] for n in applied["wifi_networks"]] == ["Home Wlan", "Smarthome", "Hotspot"]
    assert applied["wifi_selected"] == "c3"
    assert [f.name for f in paths.conn_dir.glob("wage-wlan-*")] == ["wage-wlan-c3.nmconnection"]
    assert "geheim12345" in (paths.conn_dir / "wage-net-ap.nmconnection").read_text()


def test_service_action_test_removes_password(tmp_path, rig):
    fake, rec, paths, _ = rig
    svc, store = _service(tmp_path, rec)
    svc.run_once(svc.applied_settings())
    req = json.dumps({"id": "a-1", "type": "test", "network": {"ssid": "Home Wlan", "password": "geheim-test"}})
    store.put({"network_action_request": req})
    svc.handle_action(req)
    st = store.get("network_action_request", "network_action_done", "network_action_result")
    assert "geheim-test" not in st["network_action_request"]
    assert st["network_action_done"] == "a-1"
    res = json.loads(st["network_action_result"])
    assert res["ok"] and res["id"] == "a-1" and res["type"] == "test"


# --- Schritt 3: Waage zieht ins geaenderte Waage-WLAN mit -------------------------------------
class FakeScale:
    """Nachbau der Firmware-Endpunkte /api/wifi/switch[/commit|/cancel]."""

    def __init__(self, store=None, follow=True, accept=True):
        from network.scale import Reply, checksum
        self.Reply, self.checksum = Reply, checksum
        self.store, self.follow, self.accept = store, follow, accept
        self.calls = []
        self.pending = None

    def post(self, ip, path, form):
        self.calls.append((ip, path, dict(form)))
        if path == "/api/wifi/switch":
            if not self.accept:
                return self.Reply(False, 409, {"ok": False, "message": "Waage beschaeftigt (Lauf oder Update)"})
            self.pending = (form["ssid"], form["password"])
            return self.Reply(True, 200, {"ok": True, "checksum": self.checksum(*self.pending)})
        if path == "/api/wifi/switch/commit":
            ok = self.pending and form.get("checksum") == self.checksum(*self.pending)
            return self.Reply(bool(ok), 200 if ok else 400, {"ok": bool(ok)})
        return self.Reply(True, 200, {"ok": True})


def _transfer_service(tmp_path, rig, scale_factory):
    from network.service import Service, Store
    fake, rec, paths, _ = rig
    db_path = tmp_path / "wage.sqlite3"
    c = sqlite3.connect(db_path)
    c.execute("CREATE TABLE app_state(key TEXT PRIMARY KEY, value TEXT)")
    c.execute("CREATE TABLE devices(device_id TEXT, last_ip TEXT, last_seen_at TEXT)")
    c.execute("INSERT INTO devices VALUES('waage-01', '192.168.50.100', '2026-12-26T10:00:00+00:00')")
    net.migrate(c)
    net.save(c, settings())
    c.commit()
    c.close()
    store = Store(db_path)
    scale = scale_factory(store)
    svc = Service(store, rec, scale=scale, wait_seconds=0.3, poll_seconds=0.05)
    svc.run_once(svc.applied_settings())
    s = store.current_settings()
    s.ap_password = "neues-wlan-pw"
    with store.conn() as conn:
        net.save(conn, s)
    return svc, store, scale, paths


def test_transfer_success_commits(tmp_path, rig):
    from network.service import now_iso
    svc, store, scale, paths = _transfer_service(tmp_path, rig, lambda st: FakeScale(st))
    orig_run_once = svc.run_once

    def run_once(s, force_connect=False):
        st = orig_run_once(s, force_connect)
        if s.ap_password == "neues-wlan-pw":   # Waage meldet sich ueber den neuen AP (Heartbeat, Zustand 2)
            store.put({"esp_wifi_switch_state": "2", "esp_wifi_switch_at": now_iso()})
        return st
    svc.run_once = run_once
    svc.handle_request("req-t:transfer")
    st = store.get("last_network_apply_status", "network_applied", "network_transfer")
    assert st["last_network_apply_status"].startswith("applied: Waage-WLAN geändert")
    assert store.get_applied().ap_password == "neues-wlan-pw"
    assert [c[1] for c in scale.calls] == ["/api/wifi/switch", "/api/wifi/switch/commit"]
    assert scale.calls[0][0] == "192.168.50.100" and scale.calls[0][2]["password"] == "neues-wlan-pw"
    assert "neues-wlan-pw" in (paths.conn_dir / "wage-net-ap.nmconnection").read_text()
    assert st["network_transfer"] == ""


def test_transfer_without_scale_answer_reverts(tmp_path, rig):
    svc, store, scale, paths = _transfer_service(tmp_path, rig, lambda st: FakeScale(st))
    svc.handle_request("req-t:transfer")
    st = store.get("last_network_apply_status", "network_applied")
    assert st["last_network_apply_status"].startswith("error: Die Waage hat sich nicht")
    assert store.get_applied().ap_password == "geheim12345"
    assert "geheim12345" in (paths.conn_dir / "wage-net-ap.nmconnection").read_text()
    assert store.current_settings().ap_password == "geheim12345"      # gescheiterte Aenderung nicht vorgemerkt lassen
    assert [c[1] for c in scale.calls] == ["/api/wifi/switch"]


def test_transfer_refused_by_scale_changes_nothing(tmp_path, rig):
    svc, store, scale, paths = _transfer_service(tmp_path, rig, lambda st: FakeScale(st, accept=False))
    fake = rig[0]
    fake.calls.clear()
    svc.handle_request("req-t:transfer")
    assert "beschaeftigt" in store.get("last_network_apply_status")["last_network_apply_status"]
    assert ("up", profile_uuid(AP_ID)) not in fake.calls
    assert "geheim12345" in (paths.conn_dir / "wage-net-ap.nmconnection").read_text()


def test_checksum_matches_firmware_format():
    from network.scale import checksum
    import hashlib
    assert checksum("wage-net", "a#b") == hashlib.sha256(b"wage-net\na#b").hexdigest()


def test_transfer_aborts_while_scale_updates(tmp_path, rig):
    svc, store, scale, paths = _transfer_service(tmp_path, rig, lambda st: FakeScale(st))
    store.ota_active = lambda: True
    svc.handle_request("req-t:transfer")
    assert "Firmware-Update" in store.get("last_network_apply_status")["last_network_apply_status"]
    assert [c[1] for c in scale.calls] == ["/api/wifi/switch", "/api/wifi/switch/cancel"]
    assert store.get_applied().ap_password == "geheim12345"
    assert "geheim12345" in (paths.conn_dir / "wage-net-ap.nmconnection").read_text()


def test_scale_client_talks_form_and_json():
    import threading
    import urllib.parse
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from network.scale import ScaleClient, checksum
    seen = {}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            form = dict(urllib.parse.parse_qsl(self.rfile.read(int(self.headers["Content-Length"])).decode()))
            seen[self.path] = form
            if self.path == "/api/wifi/switch":
                body, code = json.dumps({"ok": True, "checksum": checksum(form["ssid"], form["password"])}), 200
            else:
                body, code = json.dumps({"ok": False, "message": "Kein Umzug im Gange"}), 409
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body.encode())

        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        host = f"127.0.0.1:{srv.server_address[1]}"
        r = ScaleClient().post(host, "/api/wifi/switch", {"ssid": "wage-net", "password": "p#w;=&+ 1"})
        assert r.ok and r.data["checksum"] == checksum("wage-net", "p#w;=&+ 1")
        assert seen["/api/wifi/switch"]["password"] == "p#w;=&+ 1"        # Sonderzeichen kommen unverändert an
        r = ScaleClient().post(host, "/api/wifi/switch/commit", {"checksum": "x"})
        assert not r.ok and r.status == 409 and r.message == "Kein Umzug im Gange"
        assert ScaleClient().post("127.0.0.1:1", "/x", {}).ok is False      # nicht erreichbar
    finally:
        srv.shutdown()


# --- Spiele-Modus: Spiele-WLAN auf dem Stick ----------------------------------------------------
GAMES = {"ssid": "Wage-Spiele", "password": "12345678", "ip": "192.168.60.1", "session": "s1"}


def test_games_mode_opens_ap_on_stick_and_back(rig):
    from network.profiles import GAMES_ID
    fake, rec, paths, _ = rig
    rec.run(Context(settings=settings(), force_connect=True))
    assert fake.active.get(profile_uuid("wage-wlan-a1")) == "wlan0"
    state: dict = {}
    st = rec.run(Context(settings=settings(), games=GAMES, state=state))
    g = (paths.conn_dir / "wage-games-ap.nmconnection").read_text()
    assert st["games"]["active"] and st["games"]["band"] == "5 GHz" and st["games"]["channel"] == 36
    assert "band=a" in g and "mode=ap" in g and f"mac-address={USB_MAC}" in g and "address1=192.168.60.1/24" in g
    assert fake.active[profile_uuid(GAMES_ID)] == "wlan0"
    assert not (paths.conn_dir / "wage-wlan-a1.nmconnection").exists()       # Haus-WLAN getrennt
    assert st["stick"]["games_mode"] is True and st["ap"]["active"]            # Waage-AP unberuehrt
    assert ("noauto", profile_uuid(GAMES_ID)) not in fake.calls
    # Anmeldefenster: Pruef-Adressen der Handys zeigen auf den Pi (vor dem Start des Spiele-WLANs geschrieben)
    captive = paths.dhcp_conf.with_name("wage-captive.conf").read_text()
    assert "address=/connectivitycheck.gstatic.com/" in captive and "captive.apple.com" in captive
    assert captive.strip().endswith("/192.168.60.1")
    # zweiter Lauf: nichts neu aufsetzen
    fake.calls.clear()
    st = rec.run(Context(settings=settings(), games=GAMES, state=state))
    assert st["games"]["active"] and not [c for c in fake.calls if c[0] == "up"]
    # DNS-Datei fehlt (z.B. nach einem Update im Spiele-Modus): neu schreiben und Spiele-WLAN neu starten,
    # damit dnsmasq sie liest
    paths.dhcp_conf.with_name("wage-captive.conf").unlink()
    fake.calls.clear()
    st = rec.run(Context(settings=settings(), games=GAMES, state=state))
    assert st["games"]["active"] and [c for c in fake.calls if c[0] == "up"]
    assert paths.dhcp_conf.with_name("wage-captive.conf").exists()
    # zurueck in den Waagen-Modus: Spiele-WLAN weg, Haus-WLAN wieder verbunden
    fake.devices_state["wlan0"] = "disconnected"
    st = rec.run(Context(settings=settings(), state=state))
    assert not (paths.conn_dir / "wage-games-ap.nmconnection").exists()
    assert not paths.dhcp_conf.with_name("wage-captive.conf").exists()
    assert ("delete", profile_uuid(GAMES_ID)) in fake.calls and ("connect", "wlan0") in fake.calls
    assert st["games"] == {"wanted": False, "active": False} and st["stick"]["connected"]


def test_games_falls_back_to_24ghz_away_from_scale(rig):
    fake, rec, paths, _ = rig
    fake.up_fail_band = {"a": "Error: Connection activation failed: 802.1X supplicant took too long"}
    state: dict = {}
    st = rec.run(Context(settings=settings(ap_channel="1"), games=GAMES, state=state))
    assert st["games"]["active"] and st["games"]["band"] == "2,4 GHz" and st["games"]["channel"] == 11
    # gemerkt: kein neuer 5-GHz-Versuch in diesem Spiele-Modus
    fake.calls.clear()
    fake.active.clear()
    rec.run(Context(settings=settings(ap_channel="1"), games=GAMES, state=state))
    assert "band=bg" in (paths.conn_dir / "wage-games-ap.nmconnection").read_text()
    assert len([c for c in fake.calls if c[0] == "up" and c[1] == profile_uuid("wage-games-ap")]) == 1


def test_games_without_ap_support_keeps_home_wifi(rig):
    fake, rec, paths, logs = rig
    fake.caps = {"ap": False, "ch36": False}
    state: dict = {}
    st = rec.run(Context(settings=settings(), games=GAMES, state=state, force_connect=True))
    assert not st["games"]["active"] and st["games"]["fallback"] and "kein eigenes WLAN" in st["games"]["error"]
    assert (paths.conn_dir / "wage-wlan-a1.nmconnection").exists() and st["stick"]["connected"]
    assert not (paths.conn_dir / "wage-games-ap.nmconnection").exists()
    # neuer Spiele-Modus: neuer Versuch
    fake.caps = {"ap": True, "ch36": False}
    st = rec.run(Context(settings=settings(), games={**GAMES, "session": "s2"}, state=state))
    assert st["games"]["active"] and st["games"]["band"] == "2,4 GHz"


def test_games_ap_fails_restores_home_wifi(rig):
    fake, rec, paths, _ = rig
    rec.run(Context(settings=settings(), force_connect=True))
    fake.up_fail_band = {"a": "Error: failed", "bg": "Error: failed"}
    fake.devices_state["wlan0"] = "disconnected"
    state: dict = {}
    st = rec.run(Context(settings=settings(), games=GAMES, state=state))
    assert not st["games"]["active"] and st["games"]["fallback"] and "startet nicht" in st["games"]["error"]
    assert (paths.conn_dir / "wage-wlan-a1.nmconnection").exists() and ("connect", "wlan0") in fake.calls
    assert not (paths.conn_dir / "wage-games-ap.nmconnection").exists()
    # in diesem Spiele-Modus kein neuer Versuch (Haus-WLAN wuerde sonst alle 30 s abreissen)
    fake.calls.clear()
    rec.run(Context(settings=settings(), games=GAMES, state=state))
    assert not [c for c in fake.calls if c[0] == "up" and c[1] == profile_uuid("wage-games-ap")]


def test_parse_phy_info():
    from network.nm import parse_phy_info
    info = """Wiphy phy1
	Supported interface modes:
		 * IBSS
		 * managed
		 * AP
		 * monitor
	Band 1:
		Frequencies:
			* 2412.0 MHz [1] (20.0 dBm)
	Band 2:
		Frequencies:
			* 5180.0 MHz [36] (23.0 dBm)
			* 5260.0 MHz [52] (20.0 dBm) (no IR, radar detection)
"""
    assert parse_phy_info(info) == {"ap": True, "ch36": True}
    assert parse_phy_info(info.replace(" * AP\n", "").replace("[36] (23.0 dBm)", "[36] (23.0 dBm) (no IR)")) == {
        "ap": False, "ch36": False}


def test_games_band_24_forced(rig):
    fake, rec, paths, _ = rig
    st = rec.run(Context(settings=settings(ap_channel="11"), games={**GAMES, "band": "2.4"}, state={}))
    assert st["games"]["active"] and st["games"]["band"] == "2,4 GHz" and st["games"]["channel"] == 1
    assert "band=bg" in (paths.conn_dir / "wage-games-ap.nmconnection").read_text()
    # zurueck auf 5 GHz: Profil wird neu aufgesetzt
    st = rec.run(Context(settings=settings(ap_channel="11"), games={**GAMES, "band": "5"}, state={}))
    assert st["games"]["band"] == "5 GHz" and "band=a" in (paths.conn_dir / "wage-games-ap.nmconnection").read_text()


def test_run_once_writes_status_only_when_changed(tmp_path, rig):
    from network.service import Service, Store
    fake, rec, paths, _ = rig
    db_path = tmp_path / "wage.sqlite3"
    c = sqlite3.connect(db_path)
    c.execute("CREATE TABLE app_state(key TEXT PRIMARY KEY, value TEXT)")
    c.execute("CREATE TABLE devices(device_id TEXT, last_ip TEXT, last_seen_at TEXT)")
    net.migrate(c)
    net.save(c, settings())
    c.commit()
    c.close()
    store = Store(db_path)
    writes = []
    real_put = store.put
    store.put = lambda values: (writes.append(dict(values)), real_put(values))[1]
    svc = Service(store, rec)
    s = svc.applied_settings()
    writes.clear()
    svc.run_once(s)
    first = [w for w in writes if "network_status" in w]
    assert first                                              # erster Abgleich schreibt den Status
    writes.clear()
    svc.run_once(s)                                           # nichts geaendert -> kein Schreibzugriff
    assert not [w for w in writes if "network_status" in w or "network_service_state" in w]
    svc.events.append("Test-Ereignis")
    svc.run_once(s)
    assert [w for w in writes if "network_status" in w]       # Aenderung -> wieder geschrieben


# --- WLAN-Passwoerter ausserhalb der Datenbank (common/secretstore.py) -------------------------
def _db_values(db_path, *keys):
    c = sqlite3.connect(db_path)
    try:
        return {k: (c.execute("SELECT value FROM app_state WHERE key=?", (k,)).fetchone() or [None])[0] for k in keys}
    finally:
        c.close()


def test_secretstore_atomic_backup_and_permissions(tmp_path):
    import os
    from common import secretstore
    path = tmp_path / "secrets.json"
    assert secretstore.load(path) == {}
    secretstore.update(path, lambda d: {**d, "settings": {"ap_password": "eins-1234", "wifi": {}}})
    secretstore.update(path, lambda d: {**d, "settings": {"ap_password": "zwei-1234", "wifi": {}}})
    assert os.stat(path).st_mode & 0o777 == 0o600
    assert os.stat(tmp_path / "secrets.json.bak").st_mode & 0o777 == 0o600
    assert json.loads((tmp_path / "secrets.json.bak").read_text())["settings"]["ap_password"] == "eins-1234"
    path.write_text("{kaputt")                        # z.B. Stromausfall mitten im Schreiben (sollte nie passieren)
    assert secretstore.section(path, "settings")["ap_password"] == "eins-1234"   # Sicherungskopie
    assert not list(tmp_path.glob(".secrets.*.tmp")) and not [p for p in tmp_path.iterdir() if p.name.startswith(".secrets.") and p.name != ".secrets.lock"]
    merged = secretstore.merged({"settings": {"ap_password": "alt-12345", "wifi": {"a": "x"}}},
                                {"settings": {"ap_password": "neu-12345", "wifi": {"a": "", "b": "y"}}, "fremd": {}},
                                prefer_incoming=False)
    assert merged == {"settings": {"ap_password": "alt-12345", "wifi": {"a": "x", "b": "y"}}}


def test_secrets_not_in_database(tmp_path):
    db = tmp_path / "wage.sqlite3"
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE app_state(key TEXT PRIMARY KEY, value TEXT)")
    net.migrate(c)
    net.save(c, settings())
    c.commit()
    raw = _db_values(db, "ap_password", "wifi_networks")
    assert raw["ap_password"] == "" and all(n["password"] == "" for n in json.loads(raw["wifi_networks"]))
    s = net.load(c)
    assert s.ap_password == "geheim12345" and [n.password for n in s.wifi_networks] == ["pass#wort!+", "anderes-pw"]
    assert net.load(c, with_secrets=False).ap_password == ""
    # Angewendeter Stand getrennt: gespeichert, aber noch nicht angewendet -> nicht im angewendeten Abschnitt
    applied = net.applied_json(c, s)
    assert "geheim12345" not in applied
    s2 = net.load(c)
    s2.ap_password = "vorgemerkt-123"
    net.save(c, s2)
    assert net.applied_from_json(c, applied).ap_password == "geheim12345"
    assert net.load(c).ap_password == "vorgemerkt-123"
    assert net.applied_from_json(c, "") is None and net.applied_from_json(c, "{kaputt") is None
    c.close()


def test_migration_moves_passwords_out_of_old_database(tmp_path):
    """Datenbank einer aelteren Version (Passwoerter im Klartext): beim ersten Start verschoben, Datei bereinigt."""
    db = tmp_path / "wage.sqlite3"
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE app_state(key TEXT PRIMARY KEY, value TEXT)")
    net.migrate(c)
    old = settings()
    net.write_state(c, {**old.to_state(), "ap_password": "geheim12345",
                        "wifi_networks": json.dumps(old.to_dict()["wifi_networks"]),
                        "network_applied": json.dumps(settings(ap_password="angewendet-99").to_dict())})
    c.commit()
    assert "pass#wort!+" in _db_values(db, "wifi_networks")["wifi_networks"]
    assert net.migrate(c) is True
    c.commit()
    raw = _db_values(db, "ap_password", "wifi_networks", "network_applied", net.K_VACUUM)
    assert raw["ap_password"] == "" and "pass#wort!+" not in raw["wifi_networks"]
    assert "angewendet-99" not in raw["network_applied"] and raw[net.K_VACUUM] == "1"
    assert net.load(c).ap_password == "geheim12345" and net.load(c).wifi_networks[0].password == "pass#wort!+"
    assert net.applied_from_json(c, raw["network_applied"]).ap_password == "angewendet-99"
    assert net.migrate(c) is False                    # nichts mehr zu verschieben
    c.close()
    assert net.vacuum_if_pending(db) is True and net.vacuum_if_pending(db) is False
    assert _db_values(db, net.K_VACUUM)[net.K_VACUUM] == ""
    data = db.read_bytes() + (Path(str(db) + "-wal").read_bytes() if Path(str(db) + "-wal").exists() else b"")
    assert b"geheim12345" not in data and b"pass#wort!+" not in data and b"angewendet-99" not in data
    # Steht wieder ein Passwort in der Datenbank (aeltere Version lief / alte Sicherung), gilt es
    c = sqlite3.connect(db)
    net.write_state(c, {"ap_password": "von-alter-version"})
    net.migrate(c)
    assert net.load(c).ap_password == "von-alter-version" and _db_values(db, "ap_password")["ap_password"] == ""
    c.close()


def test_migration_keeps_database_if_secrets_not_writable(tmp_path, monkeypatch):
    from common import secretstore
    db = tmp_path / "wage.sqlite3"
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE app_state(key TEXT PRIMARY KEY, value TEXT)")
    net.migrate(c)
    net.write_state(c, {"ap_password": "geheim12345"})

    def fail(*a, **k):
        raise OSError("schreibgeschuetzt")
    monkeypatch.setattr(secretstore, "_atomic_write", fail)
    assert net.move_secrets_out(c) is False
    assert _db_values(db, "ap_password")["ap_password"] in (None, "geheim12345")   # (noch nicht committet)
    assert net.load(c).ap_password == "geheim12345"   # alles laeuft weiter wie bisher
    with pytest.raises(net.SettingsError):
        net.save(c, settings())                       # Speichern meldet den Fehler statt Passwoerter zu verlieren
    c.close()


def test_psk_of_roundtrip():
    from network.profiles import psk_of
    ad = Adapter("wlan1", False, AP_MAC)
    for pw in ("geheim12345", " vorne leer", "back\\slash;#=x", "tab\tund\nneu"):
        assert psk_of(ap_profile(settings(ap_password=pw), ad, 6, None).text) == pw
    assert psk_of(None) == "" and psk_of("[wifi]\nssid=x\n") == ""


def test_service_recovers_lost_secrets_from_profiles(tmp_path, rig):
    """secrets.json verloren: der AP laeuft mit dem Passwort aus dem installierten Profil weiter."""
    fake, rec, paths, _ = rig
    svc, store = _service(tmp_path, rec)
    svc.run_once(svc.applied_settings())
    ap_text = (paths.conn_dir / "wage-net-ap.nmconnection").read_text()
    for name in ("secrets.json", "secrets.json.bak"):
        (tmp_path / name).unlink()
    s = svc.applied_settings()
    assert s.ap_password == "geheim12345" and s.selected_network.password == "pass#wort!+"
    assert store.current_settings().ap_password == "geheim12345"    # auch in den gespeicherten Einstellungen
    assert any("wiederhergestellt" in e for e in svc.events)
    svc.run_once(s)
    assert (paths.conn_dir / "wage-net-ap.nmconnection").read_text() == ap_text   # AP unveraendert


def test_ap_not_rebuilt_without_password(tmp_path, rig):
    fake, rec, paths, logs = rig
    status = rec.run(Context(settings=settings(ap_password="")))
    assert "fehlt" in status["ap"]["error"] and not (paths.conn_dir / "wage-net-ap.nmconnection").exists()


def test_service_wifi_test_password_via_ram_file(tmp_path, rig, runtime):
    from common import ramfile
    fake, rec, paths, _ = rig
    svc, store = _service(tmp_path, rec)
    svc.run_once(svc.applied_settings())
    seen = {}
    real = rec.test_network

    def spy(ctx, n):
        seen["pw"] = n.password
        return real(ctx, n)
    rec.test_network = spy
    ramfile.write_json(ramfile.WIFI_TEST_FILE, {"id": "a-2", "password": "nur-im-ram"}, mode=0o600)
    req = json.dumps({"id": "a-2", "type": "test", "network": {"ssid": "Gast", "password": "", "password_ref": "a-2"}})
    store.put({"network_action_request": req})
    svc.handle_action(req)
    assert seen["pw"] == "nur-im-ram" and ramfile.read_json(ramfile.WIFI_TEST_FILE) is None   # gelesen und geloescht
    # Datei einer anderen Anfrage wird nicht benutzt
    ramfile.write_json(ramfile.WIFI_TEST_FILE, {"id": "alt", "password": "falsch"}, mode=0o600)
    seen.clear()
    req = json.dumps({"id": "a-3", "type": "test", "network": {"ssid": "Gast", "password": ""}})
    store.put({"network_action_request": req})
    svc.handle_action(req)
    assert seen["pw"] == ""


def test_service_startup_secures_old_database(tmp_path, rig):
    from network.service import Store
    fake, rec, paths, _ = rig
    db = tmp_path / "wage.sqlite3"
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE app_state(key TEXT PRIMARY KEY, value TEXT)")
    c.execute("CREATE TABLE devices(device_id TEXT, last_ip TEXT, last_seen_at TEXT)")
    net.migrate(c)
    old = settings()
    net.write_state(c, {**old.to_state(), "ap_password": "geheim12345",
                        "wifi_networks": json.dumps(old.to_dict()["wifi_networks"]),
                        "network_applied": json.dumps(old.to_dict())})
    c.commit()
    c.close()
    store = Store(db)
    store.secure_secrets()
    assert _db_values(db, "ap_password", net.K_VACUUM) == {"ap_password": "", net.K_VACUUM: ""}
    assert store.get_applied().ap_password == "geheim12345"
    assert b"geheim12345" not in db.read_bytes()
