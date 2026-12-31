"""Gemeinsame Helfer der Dienste (Zustand, Watchdog, Unterspannung, Takt) und die neuen System-Seiten
(Gesundheit, Protokolle, Sicherung)."""
import importlib
import json
import os
import socket
import sqlite3
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

PI_DIR = Path(__file__).resolve().parents[1]
LEDS_DIR = str(PI_DIR / "leds")


# --- common/state.py ---------------------------------------------------------------------------
def _db(path):
    with sqlite3.connect(path) as c:
        c.execute("CREATE TABLE app_state(key TEXT PRIMARY KEY, value TEXT)")
    return path


def test_store_never_creates_database(tmp_path):
    from common.state import Store
    store = Store(tmp_path / "fehlt.sqlite3")
    assert store.read(("a",)) is None and store.get("a", "x") == "x" and store.write({"a": "1"}) is False
    assert not (tmp_path / "fehlt.sqlite3").exists()
    store = Store(_db(tmp_path / "db.sqlite3"))
    assert store.write({"a": "1", "b": None}) and store.read(("a", "b", "c")) == {"a": "1", "b": ""}
    assert store.get("a") == "1" and store.get("c") is None


def test_cached_reader_keeps_last_values(tmp_path):
    from common.state import CachedReader, Store
    db = _db(tmp_path / "db.sqlite3")
    store = Store(db)
    store.put("a", "1")
    now = [0.0]
    reader = CachedReader(store, ("a",), ttl=1.0, clock=lambda: now[0])
    assert reader.get() == {"a": "1"} and reader.ok
    store.put("a", "2")
    assert reader.get() == {"a": "1"}                 # noch im Cache
    now[0] = 1.5
    assert reader.get() == {"a": "2"}
    store.path = tmp_path / "weg.sqlite3"             # Datenbank kurz nicht lesbar: letzter Stand bleibt
    now[0] = 3.0
    assert reader.get() == {"a": "2"} and not reader.ok


def test_change_writer_writes_only_changes(tmp_path):
    from common.state import ChangeWriter, Store
    store = Store(_db(tmp_path / "db.sqlite3"))
    writes = []
    real_put = store.put
    store.put = lambda k, v: writes.append((k, v)) or real_put(k, v)
    w = ChangeWriter(store)
    for value in ("a", "a", "a", "b", "b"):
        w.put("led_status", value)
    assert writes == [("led_status", "a"), ("led_status", "b")]
    store.path = tmp_path / "weg.sqlite3"
    assert w.put("led_status", "c") is False and w.put("led_status", "c") is False   # wird wiederholt


# --- Watchdog -----------------------------------------------------------------------------------
def test_watchdog_notifies_systemd(tmp_path, monkeypatch):
    from common.runtime import Watchdog
    sock_path = str(tmp_path / "notify")
    server = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    server.bind(sock_path)
    server.settimeout(1)
    monkeypatch.setenv("NOTIFY_SOCKET", sock_path)
    now = [100.0]
    wd = Watchdog({"WATCHDOG_USEC": "90000000"}, clock=lambda: now[0])
    assert wd.enabled and wd.interval == 30.0
    wd.ping()
    assert server.recv(64) == b"WATCHDOG=1"
    wd.ping()                                          # zu frueh: nichts
    now[0] += 31
    wd.ping()
    assert server.recv(64) == b"WATCHDOG=1"
    server.settimeout(0.05)
    with pytest.raises(socket.timeout):
        server.recv(64)
    server.close()
    assert not Watchdog({}).enabled and not Watchdog({"WATCHDOG_USEC": "1000", "WATCHDOG_PID": "1"}).enabled


# --- Unterspannung ------------------------------------------------------------------------------
def test_undervoltage_guard_cuts_and_recovers():
    sys.path.insert(0, LEDS_DIR)
    try:
        from undervoltage import UndervoltageGuard
    finally:
        sys.path.remove(LEDS_DIR)
    now = [0.0]
    value = [0x50005]                                  # Unterspannung jetzt + seit dem Start
    guard = UndervoltageGuard(read=lambda: value[0], clock=lambda: now[0])
    assert guard.update() == 0.75 and guard.limit(1200) == 900 and guard.events == 1
    now[0] = 6                                          # naechste Pruefung, aber Senkung erst nach 15 s
    assert guard.update() == 0.75
    for t in range(20, 200, 16):
        now[0] = t
        guard.update()
    assert guard.factor == 0.3 and guard.limit(1200) == 360 and guard.limit(0) == 360   # Untergrenze
    value[0] = 0x50000                                  # vorbei (nur noch "seit dem Start")
    now[0] = 400
    assert guard.update() == 0.3                       # erst 5 min Ruhe
    now[0] = 500
    assert guard.update() == 0.4
    now[0] = 530
    assert guard.update() == 0.4                       # +10 % je Minute
    now[0] = 1200
    for t in range(1200, 1800, 61):
        now[0] = t
        guard.update()
    assert guard.factor == 1.0 and guard.limit(1200) == 1200 and guard.limit(0) == 0
    info = guard.info(1200)
    assert info["available"] and not info["undervoltage"] and info["events"] >= 3


def test_undervoltage_guard_without_pi():
    sys.path.insert(0, LEDS_DIR)
    try:
        from undervoltage import UndervoltageGuard
    finally:
        sys.path.remove(LEDS_DIR)
    guard = UndervoltageGuard(read=lambda: None, clock=lambda: 0.0)
    assert guard.update() == 1.0 and guard.info(800)["available"] is False


def test_health_decode_and_warnings():
    from common import health
    t = health.decode_throttled(0x50005)
    assert t["undervoltage_now"] and t["throttled_now"] and t["undervoltage_since_boot"]
    w = health.warnings(t, 82.0, {"total_mb": 4000, "available_mb": 200}, {"used_pct": 95, "free_gb": 1.2})
    assert len(w) == 4 and "Unterspannung" in w[0]
    assert health.warnings(health.decode_throttled(0), 50.0, None, None) == []
    assert "Seit dem Start" in health.warnings(health.decode_throttled(0x10000), None, None, None)[0]
    assert health.decode_throttled(None) is None


# --- LED-Takt -----------------------------------------------------------------------------------
def test_led_frame_clock_adapts():
    sys.path.insert(0, LEDS_DIR)
    try:
        led = importlib.import_module("led_service")
    finally:
        sys.path.remove(LEDS_DIR)
    now = [0.0]
    sleeps = []
    clock = led.FrameClock(clock=lambda: now[0])
    for _ in range(50):                                # 5 ms Rechenzeit je Bild: 25 Bilder/s
        clock.begin()
        now[0] += 0.005
        clock.wait(False, sleep=lambda s: (sleeps.append(s), now.__setitem__(0, now[0] + s)))
    assert clock.period(False) == pytest.approx(0.04)
    for _ in range(80):                                # 30 ms je Bild: langsamer, hoechstens 80 ms
        clock.begin()
        now[0] += 0.030
        clock.wait(False, sleep=lambda s: now.__setitem__(0, now[0] + s))
    assert 0.07 <= clock.period(False) <= 0.08
    assert clock.period(True) == led.ANIM_SECONDS_POWERSAVE


def test_led_power_save_follows_screen(runtime, monkeypatch):
    from datetime import UTC, datetime, timedelta
    from common import power
    sys.path.insert(0, LEDS_DIR)
    try:
        led = importlib.import_module("led_service")
    finally:
        sys.path.remove(LEDS_DIR)
    old = (datetime.now(UTC) - timedelta(minutes=10)).isoformat()
    led._config.prime({"last_activity_at": old, "power_save_after_minutes": "1"}, hold=999)
    monkeypatch.setattr(led, "_service_start", 0.0)
    monkeypatch.setattr(led, "_shared_power", (-1e9, None))
    assert led._is_power_save() is True                # Bildschirm-Dienst laeuft nicht: selbst gerechnet
    power.publish(False)
    monkeypatch.setattr(led, "_shared_power", (-1e9, None))
    assert led._is_power_save() is False               # Bildschirm-Dienst sagt: an (z.B. Debug-Modus)
    power.publish(True, (datetime.now(UTC) - timedelta(seconds=5)).isoformat())
    monkeypatch.setattr(led, "_shared_power", (-1e9, None))
    assert led._is_power_save() is True


# --- Gesundheit und Protokolle (API) -------------------------------------------------------------
def test_health_endpoint(client, runtime, monkeypatch):
    from backend import api_health
    from common import health, ramfile
    shown = "Id=wage-pi-leds.service\nActiveState=active\nSubState=running\nNRestarts=2\nWatchdogUSec=1min 30s\n\n" \
            "Id=wage-pi-oled.service\nActiveState=failed\nSubState=failed\nNRestarts=5\nWatchdogUSec=0\n"
    monkeypatch.setattr(api_health.subprocess, "run", lambda *a, **k: SimpleNamespace(stdout=shown, stderr="", returncode=0))
    monkeypatch.setattr(health, "throttled", lambda: 0x50005)
    monkeypatch.setattr(api_health, "_cache", {"at": -1e9, "data": None})
    ramfile.write_json(ramfile.LED_POWER_FILE, {"factor": 0.75, "effective_ma": 900})
    h = client.get("/api/v1/system/health").json()
    leds = next(s for s in h["services"] if s["key"] == "leds")
    assert leds["active"] == "active" and leds["restarts"] == 2 and leds["watchdog"] is True
    assert any("Unterspannung" in w for w in h["warnings"]) and any("OLED" in w for w in h["warnings"])
    assert h["throttle"]["undervoltage_now"] and h["led_power"]["factor"] == 0.75
    # Status-Stream bekommt die Hinweise (fuer das Banner auf allen Seiten)
    monkeypatch.setattr(api_health, "_warn_cache", {"at": -1e9, "data": []})
    from backend import api_status
    monkeypatch.setattr(api_status, "_status_cache", {})
    s = client.get("/api/v1/status").json()
    assert any("Unterspannung" in w for w in s["warnings"])
    assert s["kiosk"]["mode"] == "scale" and s["kiosk"]["screen_blank"] is False and s["kiosk"]["sound"]["volume"] >= 0


def test_health_banner_ack(client, monkeypatch):
    """Hinweis oben quittieren: weg bis zum Neustart, auf allen Geraeten; ein neuer (anderer) Hinweis kommt wieder."""
    from backend import api_health, api_status
    from common import health
    state = {"flags": 0x50000}                          # nur "seit dem Start": Unterspannung + Drosselung
    monkeypatch.setattr(health, "throttled", lambda: state["flags"])

    def status():
        api_health._warn_cache.update({"at": -1e9, "data": []})
        api_status.invalidate_cache()
        return client.get("/api/v1/status").json()

    s = status()
    assert any("Seit dem Start" in w for w in s["warnings_banner"])
    r = client.post("/api/v1/system/health/ack").json()
    assert r["ok"] and "undervoltage_boot" in r["acked"]
    s = status()
    assert s["warnings_banner"] == [] and any("Seit dem Start" in w for w in s["warnings"])   # Status zeigt es weiter
    state["flags"] = 0x50005                            # Unterspannung jetzt: neuer Hinweis, erscheint wieder
    s = status()
    assert any(w.startswith("Unterspannung") for w in s["warnings_banner"])
    client.post("/api/v1/system/health/ack")
    state["flags"] = 0x50000                            # wieder nur "seit dem Start": bleibt quittiert
    assert status()["warnings_banner"] == []
    # Nach einem Neustart (andere Boot-ID) gilt die Quittung nicht mehr
    monkeypatch.setattr("common.mode.current_boot_id", lambda: "anderer-start")
    assert any("Seit dem Start" in w for w in status()["warnings_banner"])


def test_logs_endpoint(client, monkeypatch, tmp_path):
    from backend import api_health
    calls = []

    def fake_run(cmd, **k):
        calls.append(cmd)
        return SimpleNamespace(stdout="2026-12-31 a\n2026-12-31 Traceback x\n2026-12-31 ok\n", stderr="", returncode=0)

    monkeypatch.setattr(api_health.subprocess, "run", fake_run)
    d = client.get("/api/v1/system/logs", params={"service": "leds", "lines": 50}).json()
    assert calls[-1][:3] == ["journalctl", "-u", "wage-pi-leds"] and "50" in calls[-1] and len(d["lines"]) == 3
    d = client.get("/api/v1/system/logs", params={"service": "leds", "errors_only": True}).json()
    assert d["lines"] == ["2026-12-31 Traceback x"]
    assert client.get("/api/v1/system/logs", params={"service": "/etc/passwd"}).status_code == 400
    monkeypatch.setattr(api_health, "LOG_DIR", tmp_path)
    (tmp_path / "update.log").write_text("\n".join(f"Zeile {i}" for i in range(500)))
    d = client.get("/api/v1/system/logs", params={"service": "update", "lines": 10}).json()
    assert d["lines"][-1] == "Zeile 499" and len(d["lines"]) == 10
    monkeypatch.setattr(api_health.subprocess, "run", lambda *a, **k: SimpleNamespace(stdout="", stderr="", returncode=0))
    assert "systemd-journal" in client.get("/api/v1/system/logs", params={"service": "oled"}).json()["hint"]


# --- Sicherung ------------------------------------------------------------------------------------
def _runs(client):
    return client.get("/api/v1/runs").json()["count"]


def _post_run(client, n):
    payload = {"protocol_version": 1, "device_id": "waage-01", "boot_id": 7, "run_number": n,
               "event_id": f"waage-01-7-{n}", "time_ms": 1000 + n, "start_weight_g": 300.0, "status": "ok",
               "firmware_version": "t", "queue_depth": 0}
    assert client.post("/api/v1/runs", json=payload).status_code in (200, 201)


def test_backup_download_and_restore(client, tmp_path, monkeypatch):
    from backend import api_backup
    monkeypatch.setattr(api_backup, "BACKUP_DIR", tmp_path / "backups")
    _post_run(client, 1)
    r = client.get("/api/v1/system/backup/download")
    assert r.status_code == 200 and r.content.startswith(b"SQLite format 3\x00")
    assert "attachment" in r.headers["content-disposition"] and ".sqlite3" in r.headers["content-disposition"]
    saved = r.content
    _post_run(client, 2)
    assert _runs(client) == 2
    bad = client.post("/api/v1/system/backup/restore", content=b"kein sqlite")
    assert bad.status_code == 400 and "keine SQLite" in bad.json()["detail"]
    other = tmp_path / "fremd.sqlite3"
    sqlite3.connect(other).execute("CREATE TABLE x(a)").connection.commit()
    assert "wage-Sicherung" in client.post("/api/v1/system/backup/restore", content=other.read_bytes()).json()["detail"]
    ok = client.post("/api/v1/system/backup/restore", content=saved).json()
    assert ok["ok"] and "vor_wiederherstellung" in ok["message"] and _runs(client) == 1
    overview = client.get("/api/v1/system/backup").json()
    assert any("vor_wiederherstellung" in b["name"] for b in overview["local"])
    name = overview["local"][0]["name"]
    assert client.get(f"/api/v1/system/backup/file/{name}").content.startswith(b"SQLite format 3")
    assert client.get("/api/v1/system/backup/file/..%2Fwage_pi.sqlite3").status_code == 404


def _secrets():
    from backend.config import DB_PATH
    from common import secretstore
    return secretstore.load(secretstore.path_for_db(DB_PATH))


def _app_state(content: bytes, tmp_path, key: str):
    f = tmp_path / "pruefen.sqlite3"
    f.write_bytes(content)
    with sqlite3.connect(f) as c:
        row = c.execute("SELECT value FROM app_state WHERE key=?", (key,)).fetchone()
    return row[0] if row else None


def test_backup_without_and_with_passwords(client, tmp_path, monkeypatch):
    from backend import api_backup
    from backend.config import DB_PATH
    from common import secretstore
    monkeypatch.setattr(api_backup, "BACKUP_DIR", tmp_path / "backups")
    base = "/api/v1/config/network"
    client.post(base, json={"ap_password": "geheim123"})
    a = client.post(f"{base}/wifi", json={"ssid": "Home Wlan", "password": "pass#wort!+"}).json()["network"]["id"]
    plain = client.get("/api/v1/system/backup/download")
    assert b"geheim123" not in plain.content and b"pass#wort!+" not in plain.content
    assert "mit_passwoertern" not in plain.headers["content-disposition"]
    full = client.get("/api/v1/system/backup/download", params={"with_secrets": 1})
    assert "mit_passwoertern" in full.headers["content-disposition"]
    embedded = json.loads(_app_state(full.content, tmp_path, "backup_secrets"))
    assert embedded["settings"]["ap_password"] == "geheim123" and embedded["settings"]["wifi"][a] == "pass#wort!+"
    with sqlite3.connect(DB_PATH) as c:              # die laufende Datenbank bleibt ohne Passwoerter
        assert c.execute("SELECT value FROM app_state WHERE key='backup_secrets'").fetchone() is None
    api_backup.snapshot(tmp_path / "lokal.sqlite3")  # lokale/USB-/automatische Sicherungen: ohne Passwoerter
    assert b"geheim123" not in (tmp_path / "lokal.sqlite3").read_bytes()

    # Neue SD-Karte: keine secrets.json -> Wiederherstellen "mit Passwoertern" bringt sie zurueck
    for name in ("secrets.json", "secrets.json.bak"):
        (DB_PATH.parent / name).unlink()
    r = client.post("/api/v1/system/backup/restore", content=full.content).json()
    assert r["ok"] and "Passwörter aus der Sicherung" in r["message"]
    assert _secrets()["settings"]["ap_password"] == "geheim123" and _secrets()["settings"]["wifi"][a] == "pass#wort!+"
    with sqlite3.connect(DB_PATH) as c:
        assert c.execute("SELECT value FROM app_state WHERE key='backup_secrets'").fetchone() is None
    assert b"geheim123" not in DB_PATH.read_bytes()
    assert client.get(base).json()["ap_password_set"] is True

    # Sicherung ohne Passwoerter: die bisherigen dieses Pi bleiben
    secretstore.update(secretstore.path_for_db(DB_PATH),
                       lambda d: secretstore.merged(d, {"settings": {"ap_password": "aktuell-123"}}, True))
    r = client.post("/api/v1/system/backup/restore", content=plain.content).json()
    assert r["ok"] and "Passwörter" not in r["message"]
    assert _secrets()["settings"]["ap_password"] == "aktuell-123"


def test_restore_old_backup_moves_passwords(client, tmp_path, monkeypatch):
    """Sicherung einer aelteren Version (Passwoerter im Klartext in der Datenbank): deren Stand gilt, danach
    stehen sie nur noch in secrets.json."""
    from backend import api_backup
    from backend.config import DB_PATH
    monkeypatch.setattr(api_backup, "BACKUP_DIR", tmp_path / "backups")
    client.post("/api/v1/config/network", json={"ap_password": "aktuell-123"})
    old = tmp_path / "alt.sqlite3"
    api_backup.snapshot(old)
    with sqlite3.connect(old) as c:
        c.execute("UPDATE app_state SET value='aus-alter-sicherung' WHERE key='ap_password'")
    r = client.post("/api/v1/system/backup/restore", content=old.read_bytes()).json()
    assert r["ok"]
    assert _secrets()["settings"]["ap_password"] == "aus-alter-sicherung"
    with sqlite3.connect(DB_PATH) as c:
        assert c.execute("SELECT value FROM app_state WHERE key='ap_password'").fetchone()[0] == ""
    assert b"aus-alter-sicherung" not in DB_PATH.read_bytes()


def test_backup_auto_and_usb(client, tmp_path, monkeypatch):
    from backend import api_backup
    monkeypatch.setattr(api_backup, "BACKUP_DIR", tmp_path / "backups")
    usb = tmp_path / "media" / "STICK"
    usb.mkdir(parents=True)
    monkeypatch.setattr(api_backup, "usb_targets", lambda: [{"path": str(usb), "label": "STICK", "free_gb": 3.0}])
    assert "USB-Stick" in api_backup.auto_backup()
    assert api_backup.auto_backup() is None                    # heute schon gesichert
    assert len(list((usb / "wage-backups").glob("wage_pi_auto_*.sqlite3"))) == 1
    assert len(list((tmp_path / "backups").glob("wage_pi_auto_*.sqlite3"))) == 1
    d = client.post("/api/v1/system/backup/usb").json()
    assert d["ok"] and len(list((usb / "wage-backups").glob("*.sqlite3"))) == 2
    ov = client.get("/api/v1/system/backup").json()
    assert ov["auto_result"].startswith("gesichert") and ov["usb"][0]["label"] == "STICK"
    monkeypatch.setattr(api_backup, "usb_targets", lambda: [])
    assert client.post("/api/v1/system/backup/usb").status_code == 400


def test_usb_targets_only_usb_block_devices(monkeypatch, tmp_path):
    from backend import api_backup
    mounts = ("/dev/mmcblk0p2 / ext4 rw 0 0\n/dev/sda1 /media/wage/MEIN\\040STICK vfat rw 0 0\n"
              "//nas/share /mnt/nas cifs rw 0 0\n/dev/sdb1 /boot vfat rw 0 0\n")
    real_read = Path.read_text
    monkeypatch.setattr(Path, "read_text", lambda self, *a, **k: mounts if str(self) == "/proc/mounts" else real_read(self, *a, **k))
    monkeypatch.setattr(api_backup.os, "access", lambda p, m: True)
    monkeypatch.setattr(api_backup.os, "statvfs", lambda p: SimpleNamespace(f_bavail=1000, f_frsize=1000000))
    found = api_backup.usb_targets()
    assert [t["label"] for t in found] == ["MEIN STICK"]


# --- Boot-Reihenfolge -----------------------------------------------------------------------------
def test_games_unit_only_in_games_mode():
    from network.games_unit import GamesUnit
    state = {"active": False}
    calls = []
    now = [0.0]

    def systemctl(*args):
        calls.append(args)
        if args[0] == "is-active":
            return 0 if state["active"] else 3
        if args[0] == "start":
            state["active"] = True
        if args[0] == "stop":
            state["active"] = False
        return 0

    unit = GamesUnit(systemctl, log=lambda m: None, clock=lambda: now[0], stop_delay=15)
    unit.ensure(False)                                   # Waagen-Modus, Dienst aus: nichts tun
    assert [c for c in calls if c[0] != "is-active"] == []
    unit.ensure(True)
    assert ("start", "--no-block", "wage-pi-games") in calls and state["active"]
    unit.ensure(True)                                    # laeuft schon: kein zweiter Start
    assert sum(1 for c in calls if c[0] == "start") == 1
    unit.ensure(False)                                   # zurueck zur Waage: erst nach 15 s stoppen
    now[0] = 10
    unit.poll()
    assert state["active"]
    now[0] = 16
    unit.poll()
    assert not state["active"] and ("stop", "--no-block", "wage-pi-games") in calls
    calls.clear()
    for _ in range(5):
        unit.poll()                                      # 2-s-Takt fragt systemd nicht
    assert calls == []
    unit.ensure(False)
    unit.ensure(True)                                    # Spiele-Modus wieder an: geplantes Stoppen entfaellt
    unit.ensure(False)
    unit.ensure(True)
    now[0] = 100
    unit.poll()
    assert state["active"]


def _run_gate(tmp_path, args, uptimes, busy, timeout=15):
    """boot_gate.sh mit nachgebauter Laufzeit (steigt alle 0,2 s) und CPU-Last (busy: Anteil 0..1)."""
    import subprocess
    import threading
    up, stat = tmp_path / "uptime", tmp_path / "stat"
    up.write_text(f"{uptimes[0]}.00 1.00\n")
    total = [0, 0]                                       # busy, idle
    stat.write_text("cpu  0 0 0 0 0 0 0 0 0 0\n")
    stop = threading.Event()

    def put(path, text):                                 # atomar, sonst liest das Skript evtl. eine halbe Datei
        tmp = path.with_suffix(".tmp")
        tmp.write_text(text)
        tmp.replace(path)

    def tick():
        t = uptimes[0]
        while not stop.is_set():
            stop.wait(0.2)
            t += 1
            total[0] += int(100 * busy)
            total[1] += int(100 * (1 - busy))
            put(up, f"{t}.00 1.00\n")
            put(stat, f"cpu  {total[0]} 0 0 {total[1]} 0 0 0 0 0 0\n")

    th = threading.Thread(target=tick, daemon=True)
    th.start()
    try:
        out = subprocess.run(["bash", str(PI_DIR / "scripts" / "boot_gate.sh"), *map(str, args)], capture_output=True,
                             text=True, timeout=timeout,
                             env={"PATH": "/usr/bin:/bin", "WAGE_UPTIME_FILE": str(up), "WAGE_STAT_FILE": str(stat)})
    finally:
        stop.set()
        th.join(2)
    return out.stdout, int(up.read_text().split(".")[0])


def test_boot_gate_waits_for_min_and_calm_cpu(tmp_path):
    out, at = _run_gate(tmp_path, (6, 40, 60), (2,), busy=0.1)
    assert "CPU" in out and 6 <= at < 40                 # ruhig: nach MIN, ohne die Hoechstwartezeit
    out, at = _run_gate(tmp_path, (4, 12, 60), (2,), busy=0.95)
    assert "Höchstwartezeit" in out and at >= 12         # dauernd ausgelastet: spaetestens bei MAX


def test_boot_gate_no_wait_after_boot(tmp_path):
    import time as _t
    t0 = _t.monotonic()
    out, _ = _run_gate(tmp_path, (20, 60, 60), (300,), busy=0.95)
    assert out == "" and _t.monotonic() - t0 < 2         # Dienst-Neustart spaeter: sofort


def test_health_boot_times_and_games_note(client, runtime, monkeypatch):
    from backend import api_health
    shown = ("Id=wage-pi-games.service\nActiveState=inactive\nSubState=dead\nNRestarts=0\n"
             "ActiveEnterTimestampMonotonic=0\nWatchdogUSec=0\n\n"
             "Id=wage-pi-leds.service\nActiveState=active\nSubState=running\nNRestarts=0\n"
             "ActiveEnterTimestampMonotonic=31500000\nWatchdogUSec=1min 30s\n")
    analyze = ("Startup finished in 3.512s (kernel) + 1min 2.347s (userspace) = 1min 5.859s\n"
               "graphical.target reached after 58.102s in userspace.\n")

    def fake_run(cmd, **k):
        return SimpleNamespace(stdout=analyze if cmd[0] == "systemd-analyze" else shown, stderr="", returncode=0)

    monkeypatch.setattr(api_health.subprocess, "run", fake_run)
    monkeypatch.setattr(api_health, "_cache", {"at": -1e9, "data": None})
    monkeypatch.setattr(api_health, "_boot_cache", {})
    h = client.get("/api/v1/system/health").json()
    assert h["boot"] == {"total_s": 65.9, "kernel_s": 3.5, "userspace_s": 62.3, "graphical_s": 58.1}
    games = next(s for s in h["services"] if s["key"] == "games")
    leds = next(s for s in h["services"] if s["key"] == "leds")
    assert games["note"] == "startet im Spiele-Modus" and not any("Spiele" in w for w in h["warnings"])
    assert leds["started_after_s"] == 31.5


def test_units_boot_order():
    """Kein Dienst wartet auf network-online (USB-Stick im Haus-WLAN); LEDs/OLED gestaffelt; Spiele nicht beim Booten."""
    units = {p.stem: p.read_text() for p in (PI_DIR / "systemd").glob("*.service")}
    deps = [line for text in units.values() for line in text.splitlines() if line.startswith(("After=", "Wants=", "Requires="))]
    assert deps and not any("network-online" in line for line in deps)
    for name, gate in (("wage-pi-leds", "boot_gate.sh 20 60 60 -- "), ("wage-pi-oled", "boot_gate.sh 10 40 70 -- ")):
        text = units[name]
        # Warten im Hauptprozess (ExecStart), nicht als ExecStartPre: das hielte multi-user.target und damit
        # Kiosk und Bildschirm-Dienst auf
        assert f"ExecStart=/bin/bash /home/wage/wage/pi/scripts/{gate}" in text and "ExecStartPre" not in text
        watchdog = int(next(line for line in text.splitlines() if line.startswith("WatchdogSec=")).split("=")[1])
        assert watchdog > int(gate.split()[2]) + 30            # Wartezeit + Start passen in den Watchdog
    assert "\n[Install]" not in units["wage-pi-games"] and "WantedBy=" not in units["wage-pi-games"]


def test_boot_gate_runs_program(tmp_path):
    import subprocess
    up = tmp_path / "uptime"
    up.write_text("500.0 1.0\n")
    out = subprocess.run(["bash", str(PI_DIR / "scripts" / "boot_gate.sh"), "20", "60", "60", "--", "echo", "läuft", "x y"],
                         capture_output=True, text=True, timeout=10, env={"PATH": "/usr/bin:/bin", "WAGE_UPTIME_FILE": str(up)})
    assert out.stdout == "läuft x y\n" and out.returncode == 0


def test_update_restarts_cover_imports(tmp_path):
    """update.sh startet einen Dienst neu, wenn sich etwas aendert, das er importiert (z.B. Backend <- leds/)."""
    import re
    import subprocess
    script = (PI_DIR / "scripts" / "update.sh").read_text()
    fn = re.search(r"^paths_for\(\) \{.*?^\}", script, re.S | re.M).group(0)
    dirs = {"wage-pi-backend": "backend", "wage-pi-leds": "leds", "wage-pi-oled": "oled", "wage-pi-screen-save": "screen",
            "wage-pi-network": "network", "wage-pi-games": "games"}
    for unit, folder in dirs.items():
        paths = subprocess.run(["bash", "-c", f"{fn}\npaths_for {unit}"], capture_output=True, text=True).stdout.split()
        imported = set()
        for f in (PI_DIR / folder).glob("*.py"):
            imported |= set(re.findall(r"^\s*(?:from|import) (backend|common|leds|games|oled|screen|network)\b",
                                       f.read_text(), re.M))
        for pkg in imported | {folder}:
            assert any(p == f"pi/{pkg}" or p.startswith(f"pi/{pkg}/") for p in paths), (unit, pkg, paths)


# --- Aufraeumen: Helfer, Testlicht-Cache, Spieldienst ----------------------------------------------
def test_state_read_value_and_int(tmp_path):
    from common.state import read_int, read_value
    db = _db(tmp_path / "db.sqlite3")
    conn = sqlite3.connect(db)
    conn.executemany("INSERT INTO app_state VALUES(?,?)", [("a", "7"), ("b", "kaputt")])
    assert read_value(conn, "a") == "7" and read_value(conn, "x", "d") == "d" and read_value(conn, "x") is None
    assert read_int(conn, "a", 1) == 7 and read_int(conn, "b", 1) == 1 and read_int(conn, "x", 3) == 3


def test_backend_connection_commits_and_rolls_back(client):
    from backend.database import connection
    with connection() as conn:
        conn.execute("INSERT INTO app_state VALUES('t_ok','1') ON CONFLICT(key) DO UPDATE SET value='1'")
    with pytest.raises(RuntimeError):
        with connection() as conn:
            conn.execute("INSERT INTO app_state VALUES('t_bad','1') ON CONFLICT(key) DO UPDATE SET value='1'")
            raise RuntimeError("Abbruch")
    with connection() as conn:
        keys = {r[0] for r in conn.execute("SELECT key FROM app_state WHERE key IN ('t_ok','t_bad')")}
    assert keys == {"t_ok"}


def test_led_test_light_parsed_once(monkeypatch):
    from leds import effects
    calls = []
    real = effects._parse_test
    monkeypatch.setattr(effects, "_parse_test", lambda raw: calls.append(raw) or real(raw))
    monkeypatch.setattr(effects, "_test_cache", (None, None, 0.0))
    raw = json.dumps({"pixel": 5, "until": 1000.0})
    for t in (990.0, 991.0, 992.0):
        assert effects.active_test({"led_test": raw}, t) == {"pixel": 5}
    assert effects.active_test({"led_test": raw}, 1001.0) is None          # abgelaufen
    assert len(calls) == 1
    raw2 = json.dumps({"segment": 2, "until": 1010.0})
    assert effects.active_test({"led_test": raw2}, 1002.0) == {"segment": 2} and len(calls) == 2
    assert effects.active_test({"led_test": "kaputt"}, 1002.0) is None


def test_games_state_sent_only_when_changed():
    import asyncio
    from games.service import Hub

    class WS:
        def __init__(self):
            self.sent = []
        async def send_text(self, text):
            self.sent.append(text)

    async def run():
        hub, a, b = Hub(), WS(), WS()
        await hub._send_state(a, {"type": "state", "x": 1})
        await hub._send_state(a, {"type": "state", "x": 1})      # gleich: nicht noch einmal
        await hub._send_state(b, {"type": "state", "x": 1})      # andere Verbindung: ja
        await hub._send_state(a, {"type": "state", "x": 2})
        return a.sent, b.sent

    a_sent, b_sent = asyncio.run(run())
    assert len(a_sent) == 2 and len(b_sent) == 1


def test_games_ticker_sleeps_without_game(monkeypatch):
    import asyncio
    from games import service

    class FakeGame:
        def __init__(self):
            self.ticks = 0
        def tick(self, now):
            self.ticks += 1
            return False
        def pop_events(self):
            return []
        def wake_at(self):
            return None

    async def run():
        hub = service.Hub()
        task = asyncio.create_task(hub.ticker())
        await asyncio.sleep(0.6)                      # Lobby: kein Takt (frueher 2-3 Durchlaeufe)
        game = FakeGame()
        hub.game = game
        hub._tick_wake.set()                           # wie start_game
        await asyncio.sleep(0.6)
        task.cancel()
        return game.ticks

    ticks = asyncio.run(run())
    assert 2 <= ticks <= 4                             # sofort geweckt, dann alle 0,25 s


def test_games_watch_state_key(client, monkeypatch):
    from games import service
    monkeypatch.setattr(service, "get_pi_addresses", lambda: [{"kind": "lan", "ip": "10.0.0.5"}, {"kind": "ap", "ip": "192.168.50.1"}])
    mode, key = service.watch_state()
    assert mode == "scale" and key[3] == ("10.0.0.5",)
    from backend.database import db_cursor
    with db_cursor() as (_, cur):
        cur.execute("INSERT INTO app_state VALUES('network_status', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (json.dumps({"games": {"active": True, "clients": 2}}),))
    assert service.watch_state()[1] != key                 # WLAN-Zustand geaendert: Beitrittsdaten neu


# --- Spiele-WLAN: nur die Spiele -----------------------------------------------------------------
def test_from_games_wifi():
    from common import mode as mode_mod
    assert mode_mod.from_games_wifi("192.168.60.23") and mode_mod.from_games_wifi("192.168.60.1")
    assert not mode_mod.from_games_wifi("192.168.50.10") and not mode_mod.from_games_wifi("127.0.0.1")
    assert not mode_mod.from_games_wifi("testclient") and not mode_mod.from_games_wifi(None)


def test_games_wifi_blocked_from_web_ui(client):
    import asyncio
    import httpx
    from backend.main import app

    async def get(ip, path):
        transport = httpx.ASGITransport(app=app, client=(ip, 40000))
        async with httpx.AsyncClient(transport=transport, base_url="http://192.168.60.1:8000") as c:
            return await c.get(path)

    async def run():
        page = await get("192.168.60.23", "/")
        api = await get("192.168.60.23", "/api/v1/system/health")
        proxy = await get("192.168.60.23", "/esp-proxy/")
        home = await get("192.168.178.20", "/api/v1/health")      # Haus-WLAN: erlaubt
        scale = await get("192.168.50.10", "/api/v1/health")      # Waage-WLAN: erlaubt
        return page, api, proxy, home, scale

    page, api, proxy, home, scale = asyncio.run(run())
    assert page.status_code == 403 and "Zum Spiel" in page.text and ":8001/" in page.text
    assert api.status_code == 403 and api.json()["detail"].startswith("Im Spiele-WLAN")
    assert proxy.status_code == 403
    assert home.status_code == 200 and scale.status_code == 200


# --- Punkte aus der Codepruefung (Pi) ----------------------------------------------------------------
def test_backup_retry_after_failure(client, tmp_path, monkeypatch):
    """Fehlgeschlagene Tagessicherung: nicht 20 h warten, sondern nach etwa einer Stunde erneut versuchen."""
    from backend import api_backup
    monkeypatch.setattr(api_backup, "BACKUP_DIR", tmp_path / "backups")
    monkeypatch.setattr(api_backup, "usb_targets", lambda: [])
    real = api_backup.snapshot

    def boom(_):
        raise OSError("Ziel nicht verfuegbar")
    monkeypatch.setattr(api_backup, "snapshot", boom)
    assert api_backup.auto_backup().startswith("Fehler")
    monkeypatch.setattr(api_backup, "snapshot", real)
    assert api_backup.auto_backup() is None                       # gerade erst versucht
    ago = (datetime.now(UTC) - timedelta(seconds=api_backup.AUTO_RETRY_SECONDS + 5)).isoformat()
    api_backup._put_state({api_backup.K_AUTO_AT: ago})            # eine Stunde spaeter
    assert api_backup.auto_backup().startswith("gesichert")       # neuer Versuch klappt
    assert api_backup.auto_backup() is None                       # jetzt: heute gesichert
    ov = client.get("/api/v1/system/backup").json()
    assert ov["auto_ok_at"] and ov["auto_result"].startswith("gesichert")
    # alter Stand ohne backup_auto_ok_at: eine gelungene Sicherung zaehlt weiter als "heute gesichert"
    api_backup._put_state({api_backup.K_AUTO_OK_AT: "", api_backup.K_AUTO_AT: datetime.now(UTC).isoformat(),
                           api_backup.K_AUTO_RESULT: "gesichert (lokal)"})
    assert api_backup._auto_due() is False


def _update_tail(tmp_path, fail_restart="", fail_active="", backend_changed=True):
    """Ende von update.sh (Neustarts, Pruefung, Ergebnis) mit nachgebautem systemctl/sudo ausfuehren."""
    import re
    import subprocess
    script = (PI_DIR / "scripts" / "update.sh").read_text()
    tail = script[script.index("RESTART_BACKEND=0"):]
    tail = tail[:tail.index('    set_update_state "${FINAL[@]}" 100\nfi') + len('    set_update_state "${FINAL[@]}" 100\nfi')]
    tail = re.sub(r"sleep 5", "true", tail)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "sudo").write_text('#!/bin/bash\nexec "$@"\n')
    (bin_dir / "systemctl").write_text(f'''#!/bin/bash
case "$1" in
  is-active) for a in "$@"; do [ "$a" = "{fail_active}" ] && exit 3; done; exit 0 ;;
  restart) for a in "$@"; do [ "$a" = "{fail_restart}" ] && exit 1; done; exit 0 ;;
esac
exit 0
''')
    for f in bin_dir.iterdir():
        f.chmod(0o755)
    harness = tmp_path / "tail.sh"
    harness.write_text(
        'LOG=/dev/null; PI=.; PY=true; log() { echo "LOG $*"; }\n'
        'set_update_state() { echo "STATE $1|$3"; }\n'
        f'needs_restart() {{ [ "$1" != "wage-pi-backend" ] || [ "{1 if backend_changed else 0}" = 1 ]; }}\n'
        'git() { echo x; }\n'
        'SERVICES=(wage-pi-backend wage-pi-network wage-pi-leds wage-pi-oled wage-pi-kiosk wage-pi-screen-save wage-pi-hw-mgmt)\n'
        + tail)
    env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"}
    return subprocess.run(["bash", str(harness)], capture_output=True, text=True, env=env).stdout


def test_update_reports_failed_services(tmp_path):
    """Startet ein Dienst nach dem Update nicht (oder stuerzt gleich ab), meldet das Update das - nicht 'erfolgreich'."""
    for sub in ("a", "b", "c", "d"):
        (tmp_path / sub).mkdir()
    out = _update_tail(tmp_path / "a", fail_restart="wage-pi-leds", backend_changed=False)
    assert "STATE error|Update installiert, aber nicht gestartet: wage-pi-leds" in out and "STATE success" not in out
    out = _update_tail(tmp_path / "b", fail_active="wage-pi-oled", backend_changed=False)
    assert "wage-pi-oled läuft nach dem Neustart nicht" in out and "STATE error|" in out
    out = _update_tail(tmp_path / "c", backend_changed=False)
    assert "STATE success|Update abgeschlossen" in out
    # Backend wird neu gestartet: Ergebnis erst nach dem Neustart (vorgemerkt), bis dahin "Weboberflaeche startet neu"
    out = _update_tail(tmp_path / "d", backend_changed=True)
    assert "STATE updating|Weboberfläche startet neu" in out and "STATE success" not in out


def test_update_pending_finished_by_backend(client):
    """Das neu gestartete Backend traegt das vorgemerkte Ergebnis ein; veraltet = Fehler."""
    from backend import update_state
    from backend.api_update import _read_state
    update_state.set_pending("success", "update erfolgreich", "Update abgeschlossen", "Update abgeschlossen", 100)
    update_state.write_state(update_state.progress_entries("updating", "x", "Weboberfläche startet neu …", "", 97))
    assert update_state.finish_pending() is True and update_state.finish_pending() is False
    st = _read_state(["last_update_ui_state", "last_update_ui_message", update_state.K_PENDING])
    assert st["last_update_ui_state"] == "success" and st[update_state.K_PENDING] == ""
    update_state.set_pending("success", "update erfolgreich", "Update abgeschlossen", "Update abgeschlossen", 100)
    with sqlite3.connect(update_state.DB_PATH) as c:              # Backend kam erst viel spaeter wieder hoch
        raw = json.loads(c.execute("SELECT value FROM app_state WHERE key=?", (update_state.K_PENDING,)).fetchone()[0])
        raw["at"] = (datetime.now(UTC) - timedelta(hours=2)).isoformat()
        c.execute("UPDATE app_state SET value=? WHERE key=?", (json.dumps(raw), update_state.K_PENDING))
    update_state.finish_pending()
    assert _read_state(["last_update_ui_state"])["last_update_ui_state"] == "error"
    assert update_state.main(["x", "--pending", "success", "s", "m", "st", "100"]) == 0
    assert _read_state([update_state.K_PENDING])[update_state.K_PENDING]
