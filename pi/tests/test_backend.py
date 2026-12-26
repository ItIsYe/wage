import json
import sqlite3
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path

import pytest

PI_DIR = Path(__file__).resolve().parents[1]


def run_payload(n=1, **extra):
    p = {"protocol_version": 1, "device_id": "waage-01", "boot_id": 7, "run_number": n,
         "event_id": f"waage-01-7-{n}", "time_ms": 4200, "start_weight_g": 335.0,
         "status": "ok", "firmware_version": "beta-test", "queue_depth": 0}
    p.update(extra)
    return p


def db():
    from backend.config import DB_PATH
    c = sqlite3.connect(DB_PATH)
    c.row_factory = sqlite3.Row
    return c


def test_health(client):
    r = client.get("/api/v1/health")
    assert r.status_code == 200 and r.json()["database_ok"] is True


def test_run_and_duplicate(client):
    r1 = client.post("/api/v1/runs", json=run_payload())
    assert r1.status_code == 201 and r1.json()["duplicate"] is False
    r2 = client.post("/api/v1/runs", json=run_payload())
    assert r2.json()["duplicate"] is True and r2.json()["run_db_id"] == r1.json()["run_db_id"]


def test_invalid_run_is_rejected(client):
    assert client.post("/api/v1/runs", json=run_payload(time_ms=-1)).status_code == 422
    assert client.post("/api/v1/runs/heartbeat", json={"device_id": ""}).status_code == 422


def test_run_gets_person_active_at_measurement_time(client):
    anna = client.post("/api/v1/persons", json={"name": "Anna", "activate": True}).json()["person_id"]
    # Lauf wurde vor 1 h gemessen, als noch "Unbekannt" aktiv war -> nicht Anna
    with db() as c:
        c.execute("UPDATE person_activations SET activated_at=? WHERE person_id=?",
                  ((datetime.now(timezone.utc) - timedelta(minutes=30)).isoformat(), anna))
    r = client.post("/api/v1/runs", json=run_payload(age_ms=3_600_000)).json()
    assert r["active_person_id"] == 1
    r2 = client.post("/api/v1/runs", json=run_payload(2, age_ms=1000)).json()
    assert r2["active_person_id"] == anna


def test_deleted_person_history_goes_to_unknown(client):
    a = client.post("/api/v1/persons", json={"name": "A", "activate": True}).json()["person_id"]
    t_a = datetime.now(timezone.utc)
    b = client.post("/api/v1/persons", json={"name": "B", "activate": True}).json()["person_id"]
    with db() as c:  # A ab vor 20 min, B ab vor 10 min
        c.execute("UPDATE person_activations SET activated_at=? WHERE person_id=?", ((t_a - timedelta(minutes=20)).isoformat(), a))
        c.execute("UPDATE person_activations SET activated_at=? WHERE person_id=?", ((t_a - timedelta(minutes=10)).isoformat(), b))
    assert client.delete(f"/api/v1/persons/{b}").status_code == 200
    # Lauf aus Bs Zeit kommt verspaetet an: gehoert jetzt "Unbekannt", nicht A
    r = client.post("/api/v1/runs", json=run_payload(5, age_ms=5 * 60 * 1000)).json()
    assert r["active_person_id"] == 1


def test_heartbeat_and_status(client):
    client.post("/api/v1/runs", json=run_payload(age_ms=1000))
    client.post("/api/v1/runs/heartbeat", json={"device_id": "waage-01", "boot_id": 4294967295, "firmware_version": "x"})
    from backend import api_status
    api_status._status_cache = {}
    s = client.get("/api/v1/status").json()
    assert s["scale_online"] is True
    assert s["last_device"]["last_boot_id"] == 4294967295
    assert s["recent_runs"][0]["measured_at"]  # Dashboard zeigt die Messzeit
    assert s["api_status"] == "ok" and s["database_status"] == "ok"


def test_runs_list_and_unassign_person(client):
    rid = client.post("/api/v1/runs", json=run_payload(note="x")).json()["run_db_id"]
    assert client.put(f"/api/v1/runs/{rid}", json={"person_id": None}).status_code == 200
    assert client.get(f"/api/v1/runs/{rid}").json()["run"]["person_id"] is None
    # % in der Suche ist ein normales Zeichen
    assert client.get("/api/v1/runs", params={"search": "%"}).json()["count"] == 0


def test_csv_export(client):
    client.post("/api/v1/persons", json={"name": "=1+1", "activate": True})
    client.post("/api/v1/runs", json=run_payload())
    text = client.get("/api/v1/runs/export/csv").text
    assert text.startswith("﻿") and "'=1+1" in text and "measured_at" in text


def test_stats(client):
    client.post("/api/v1/runs", json=run_payload())
    client.post("/api/v1/runs", json=run_payload(2, start_weight_g=0, time_ms=0))
    s = client.get("/api/v1/stats", params={"period": "today"}).json()
    assert s["total_runs"] == 2 and s["avg_weight_g"] == 335.0 and s["daily"][-1]["count"] == 2


def test_hardware_config_roundtrip(client):
    cfg = {"pi_oled_rotation": 2, "pi_oled_driver": "sh1106", "power_save_after_minutes": 5, "auto_shutdown_after_minutes": 0}
    assert client.post("/api/v1/config/hardware", json=cfg).status_code == 200
    assert client.get("/api/v1/config/hardware").json() == cfg
    assert client.post("/api/v1/config/hardware", json={**cfg, "pi_oled_driver": "xyz"}).status_code == 422


def test_led_config_validation(client):
    base = {"pi_led_strip_sizes": "80,80", "led_brightness_rainbow": 1, "led_brightness_pulse_offline": 1,
            "led_brightness_wave": 1, "led_brightness_power_save": 1, "led_brightness_boot": 1, "led_brightness_error": 1}
    assert client.post("/api/v1/config/leds", json=base).status_code == 200
    assert client.post("/api/v1/config/leds", json={**base, "pi_led_strip_sizes": "0,5"}).status_code == 422
    assert client.get("/api/v1/config/leds").json()["pi_led_strip_sizes"] == "80,80"


def test_network_config_validation(client):
    ok = {"network_mode": "ap", "ap_ssid": "wage-net", "ap_password": "geheim123", "ap_ip": "192.168.50.1",
          "ap_dhcp_start": "192.168.50.50", "ap_dhcp_end": "192.168.50.150"}
    r = client.post("/api/v1/config/network", json=ok)
    assert r.status_code == 200 and "client_dhcp_enabled" not in r.json()["config"]
    assert client.post("/api/v1/config/network", json={**ok, "ap_dhcp_start": "192.168.50.1"}).status_code == 400
    assert client.post("/api/v1/config/network", json={**ok, "ap_dhcp_end": "10.0.0.5"}).status_code == 400


def _fake_release(fw, monkeypatch, manifest_sha, fw_bytes, version):
    calls = {"firmware": 0}
    assets = [{"name": "manifest.json", "_data": json.dumps({"version": version, "sha256": manifest_sha}).encode()},
              {"name": "firmware.bin", "_data": fw_bytes}]
    monkeypatch.setattr(fw, "_fetch_release", lambda: {"assets": assets})

    def dl(asset, dest):
        if asset["name"] == "firmware.bin":
            calls["firmware"] += 1
        Path(dest).write_bytes(asset["_data"])
    monkeypatch.setattr(fw, "_download_asset", dl)
    return calls


def test_firmware_cache(client, monkeypatch, tmp_path):
    from backend import api_esp_firmware as fw
    for name, value in {"CACHE_DIR": tmp_path, "MANIFEST_CACHE_PATH": tmp_path / "manifest.json",
                        "FIRMWARE_CACHE_PATH": tmp_path / "firmware.bin", "FIRMWARE_META_PATH": tmp_path / "firmware_meta.json",
                        "LOCK_PATH": tmp_path / "sync.lock"}.items():
        monkeypatch.setattr(fw, name, value)
    good = b"firmware-v1" * 100
    _fake_release(fw, monkeypatch, "0" * 64, good, "v1")
    assert client.post("/api/v1/esp-firmware/sync").status_code == 502       # falsche Pruefsumme
    assert not fw.FIRMWARE_CACHE_PATH.exists()
    calls = _fake_release(fw, monkeypatch, sha256(good).hexdigest(), good, "v1")
    assert client.post("/api/v1/esp-firmware/sync").status_code == 200
    assert client.get("/api/v1/esp-firmware/latest.bin").content == good
    # Zweiter Sync derselben Firmware laedt sie nicht erneut herunter
    r = client.post("/api/v1/esp-firmware/sync").json()
    assert r.get("cached") is True and calls["firmware"] == 1
    # "Pruefen" mit neuerem Release darf das zur Firmware gehoerende Manifest nicht ersetzen
    _fake_release(fw, monkeypatch, sha256(b"v2").hexdigest(), b"v2", "v2")
    assert client.get("/api/v1/esp-firmware/manifest", params={"refresh": "true"}).json()["version"] == "v2"
    assert client.get("/api/v1/esp-firmware/manifest").json()["version"] == "v1"


def test_update_state_cli(client):
    from backend.api_update import _read_state
    out = subprocess.run([sys.executable, "-m", "backend.update_state", "updating", "s", "m", "Schritt", "40"], cwd=PI_DIR)
    assert out.returncode == 0
    assert _read_state(["last_update_progress_percent"])["last_update_progress_percent"] == "40"
    assert subprocess.run([sys.executable, "-m", "backend.update_state", "zu", "wenig"], cwd=PI_DIR,
                          capture_output=True).returncode == 2


def test_seconds_since_latest():
    from common.runtime import seconds_since_latest
    now = datetime.now(timezone.utc)
    age = seconds_since_latest((now - timedelta(minutes=30)).isoformat(), (now - timedelta(minutes=2)).isoformat(), None, "kaputt")
    assert 100 < age < 140
    assert seconds_since_latest(None, "") is None


@pytest.mark.parametrize("path", ["/", "/runs", "/persons", "/status", "/config", "/config/leds", "/stats", "/ota", "/runs/new"])
def test_pages_render(client, path):
    r = client.get(path)
    assert r.status_code == 200 and "app.js" in r.text and "keyboard.js" in r.text and "fonts.googleapis" not in r.text


def test_esp_proxy_injects_keyboard(client, monkeypatch):
    import httpx
    from backend import api_esp_proxy

    class FakeClient:
        def __init__(self, *a, **k): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def request(self, **k):
            return httpx.Response(200, headers={"content-type": "text/html"},
                                  content=b"<html><body><form action='/save'><input name='deviceId'></form></body></html>")
    monkeypatch.setattr(api_esp_proxy.httpx, "AsyncClient", FakeClient)
    monkeypatch.setattr(api_esp_proxy, "_get_esp_ip", lambda: "127.0.0.1")
    html = client.get("/esp-proxy/").text
    assert "/static/keyboard.js" in html and "/static/keyboard.css" in html and "action='/esp-proxy/save'" in html
    assert client.get("/static/keyboard.js").status_code == 200


def _fw_paths(fw, monkeypatch, tmp_path):
    for name, value in {"CACHE_DIR": tmp_path, "MANIFEST_CACHE_PATH": tmp_path / "manifest.json",
                        "FIRMWARE_CACHE_PATH": tmp_path / "firmware.bin", "FIRMWARE_META_PATH": tmp_path / "firmware_meta.json",
                        "LOCK_PATH": tmp_path / "sync.lock"}.items():
        monkeypatch.setattr(fw, name, value)


def test_firmware_sync_offline_uses_cache(client, monkeypatch, tmp_path):
    from fastapi import HTTPException
    from backend import api_esp_firmware as fw
    _fw_paths(fw, monkeypatch, tmp_path)

    def offline():
        raise HTTPException(status_code=502, detail="GitHub nicht erreichbar")
    monkeypatch.setattr(fw, "_fetch_release", offline)
    assert client.post("/api/v1/esp-firmware/sync").status_code == 502       # nichts im Cache

    good = b"firmware-v1" * 100
    _fake_release(fw, monkeypatch, sha256(good).hexdigest(), good, "v1")
    assert client.post("/api/v1/esp-firmware/sync").status_code == 200
    monkeypatch.setattr(fw, "_fetch_release", offline)
    r = client.post("/api/v1/esp-firmware/sync")
    assert r.status_code == 200 and r.json()["offline"] is True and r.json()["manifest"]["version"] == "v1"
    # Beschaedigte Firmware im Cache wird ohne Internet nicht ausgeliefert
    fw.FIRMWARE_CACHE_PATH.write_bytes(b"kaputt")
    assert client.post("/api/v1/esp-firmware/sync").status_code == 502


def test_firmware_sync_waits_for_running_sync(client, monkeypatch, tmp_path):
    import fcntl
    import threading
    from backend import api_esp_firmware as fw
    _fw_paths(fw, monkeypatch, tmp_path)
    good = b"firmware-v1" * 100
    _fake_release(fw, monkeypatch, sha256(good).hexdigest(), good, "v1")
    tmp_path.mkdir(exist_ok=True)
    holder = open(fw.LOCK_PATH, "w")
    fcntl.flock(holder, fcntl.LOCK_EX)
    threading.Timer(1.0, lambda: (fcntl.flock(holder, fcntl.LOCK_UN), holder.close())).start()
    assert client.post("/api/v1/esp-firmware/sync").status_code == 200       # vorher sofort 409


def test_activity_rules():
    from backend.activity import is_user_activity
    assert is_user_activity("GET", "/config")
    assert is_user_activity("POST", "/api/v1/persons")
    assert is_user_activity("POST", "/esp-proxy/save")
    assert not is_user_activity("POST", "/api/v1/runs")                 # Lauf der Waage
    assert not is_user_activity("POST", "/api/v1/runs/heartbeat")
    assert not is_user_activity("GET", "/api/v1/status/stream")         # Dashboard im Kiosk
    assert not is_user_activity("GET", "/api/v1/system/update/status")
    assert not is_user_activity("POST", "/api/v1/esp-firmware/sync")    # Cron
    assert not is_user_activity("GET", "/static/app.js")
    assert not is_user_activity("GET", "/esp-proxy/ota/status")


def test_page_view_counts_as_activity(client, monkeypatch):
    from backend import activity
    from backend.api_update import _read_state
    monkeypatch.setattr(activity, "MIN_WRITE_INTERVAL_SECONDS", 0)
    client.get("/api/v1/status")
    assert _read_state(["last_activity_at"])["last_activity_at"] == ""
    client.get("/config")
    assert _read_state(["last_activity_at"])["last_activity_at"] != ""


def test_update_detects_mode_only_change(tmp_path, monkeypatch):
    """Ein reiner Rechte-Fix (Skript ausführbar gemacht) muss als Update erkannt werden."""
    from backend import api_update

    def git(*args, cwd):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=cwd, check=True,
                       capture_output=True)

    src = tmp_path / "src"
    (src / "pi" / "scripts").mkdir(parents=True)
    script = src / "pi" / "scripts" / "x.sh"
    script.write_text("echo hi\n")
    git("init", "-q", "-b", "beta", cwd=src)
    git("add", "-A", cwd=src)
    git("commit", "-qm", "a", cwd=src)
    subprocess.run(["git", "clone", "-q", "--bare", str(src), str(tmp_path / "origin.git")], check=True)
    work = tmp_path / "work"
    subprocess.run(["git", "clone", "-q", "-b", "beta", str(tmp_path / "origin.git"), str(work)], check=True)
    monkeypatch.setattr(api_update, "REPO_PATH", work)
    assert api_update._calculate_pi_sync_sets()[0] == []

    git("update-index", "--chmod=+x", "pi/scripts/x.sh", cwd=src)
    git("commit", "-qm", "chmod", cwd=src)
    git("push", "-q", str(tmp_path / "origin.git"), "beta", cwd=src)
    git("fetch", "-q", "origin", "beta", cwd=work)
    assert api_update._calculate_pi_sync_sets()[0] == ["pi/scripts/x.sh"]


def test_kiosk_and_restart_endpoints(client, monkeypatch):
    from types import SimpleNamespace
    from backend import main
    calls = []
    monkeypatch.setattr(main, "_systemctl", lambda *a, **k: calls.append(a) or SimpleNamespace(returncode=0, stdout="", stderr=""))
    assert client.post("/api/v1/system/kiosk/stop").json()["ok"] is True
    assert client.post("/api/v1/system/kiosk/start").json()["ok"] is True
    assert calls == [("--no-block", "stop", "wage-pi-kiosk"), ("--no-block", "start", "wage-pi-kiosk")]
    # Fehlende sudo-Regel wird gemeldet statt verschluckt
    monkeypatch.setattr(main, "_systemctl", lambda *a, **k: SimpleNamespace(returncode=1, stdout="", stderr="sudo: a password is required"))
    r = client.post("/api/v1/system/kiosk/stop").json()
    assert r["ok"] is False and "password" in r["message"]
    assert "state" in client.get("/api/v1/system/kiosk").json()
    import subprocess as sp
    started = []
    monkeypatch.setattr(sp, "Popen", lambda args, **k: started.append(args))
    assert client.post("/api/v1/system/restart-all").json()["ok"] is True
    assert started and started[0][-1].endswith("restart_services.sh")


def _load_screen_save():
    import importlib.util
    spec = importlib.util.spec_from_file_location("screen_save_under_test", PI_DIR / "screen" / "screen_save.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _Done:
    def __init__(self, code=0, stdout=""):
        self.returncode, self.stdout = code, stdout


def test_screen_hdmi_uses_wlopm_with_wayland_env(tmp_path, monkeypatch):
    ss = _load_screen_save()
    (tmp_path / "wayland-0").touch()
    (tmp_path / "wayland-0.lock").touch()
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.setattr(ss, "BACKLIGHT", None)
    monkeypatch.setattr(ss.shutil, "which", lambda name: f"/usr/bin/{name}")
    calls = []
    monkeypatch.setattr(ss.subprocess, "run",
                        lambda cmd, **kw: calls.append((cmd, kw["env"]["WAYLAND_DISPLAY"])) or _Done())
    ss._screen_off_cmd()
    ss._screen_on_cmd()
    assert calls == [(["wlopm", "--off", "*"], "wayland-0"), (["wlopm", "--on", "*"], "wayland-0")]


def test_screen_hdmi_falls_back_to_wlr_randr(tmp_path, monkeypatch):
    ss = _load_screen_save()
    (tmp_path / "wayland-1").touch()
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.setattr(ss, "BACKLIGHT", None)
    monkeypatch.setattr(ss.shutil, "which", lambda name: None if name == "wlopm" else f"/usr/bin/{name}")
    listing = 'HDMI-A-1 "DZX Z3 0000000000000 (HDMI-A-1)"\n  Make: DZX\n  Enabled: yes\n'
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        return _Done(stdout=listing if cmd == ["wlr-randr"] else "")

    monkeypatch.setattr(ss.subprocess, "run", fake_run)
    assert ss._display_power(False) is True
    assert calls == [["wlr-randr"], ["wlr-randr", "--output", "HDMI-A-1", "--off"]]


def test_screen_without_wayland_does_nothing(tmp_path, monkeypatch):
    ss = _load_screen_save()
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))  # kein wayland-Socket
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.setattr(ss, "BACKLIGHT", None)
    monkeypatch.setattr(ss.subprocess, "run", lambda *a, **k: pytest.fail("kein Aufruf erwartet"))
    assert ss._display_power(False) is False


def test_screen_backlight_preferred_over_hdmi(tmp_path, monkeypatch):
    ss = _load_screen_save()
    brightness = tmp_path / "brightness"
    brightness.write_text("255\n")
    (tmp_path / "max_brightness").write_text("200\n")
    monkeypatch.setattr(ss, "BACKLIGHT", brightness)
    monkeypatch.setattr(ss, "_display_power", lambda on: pytest.fail("HDMI-Weg nicht erwartet"))
    ss._screen_off_cmd()
    assert brightness.read_text() == "0\n"
    ss._screen_on_cmd()
    assert brightness.read_text() == "200\n"


FAKE_NMCLI = r'''#!/usr/bin/env bash
echo "$*" >> "$FAKE_STATE/calls"
args=("$@")
[[ "${args[0]}" == "--wait" ]] && args=("${args[@]:2}")
if [[ "${args[0]}" == "-t" ]]; then printf 'wlan0:wifi\nwlan1:wifi\neth0:ethernet\n'; exit 0; fi
case "${args[0]} ${args[1]}" in
  "device wifi")
    if [[ "${args[2]}" == "connect" ]]; then
      if [[ "${FAKE_CONNECT_RC:-0}" == 0 ]]; then echo "Device successfully activated"; exit 0; fi
      echo "Error: Connection activation failed: Secrets were required, but not provided"
      exit "$FAKE_CONNECT_RC"
    fi ;;
  "connection modify")
    for ((i=3; i<${#args[@]}; i++)); do
      if [[ "${args[$i]}" == "802-11-wireless.mac-address" ]]; then
        if [[ -n "${args[$((i+1))]}" ]]; then touch "$FAKE_STATE/mac-${args[2]}"; else rm -f "$FAKE_STATE/mac-${args[2]}"; fi
      fi
    done ;;
  "connection up")
    if [[ "${FAKE_MAC_MISMATCH:-0}" == 1 && -f "$FAKE_STATE/mac-${args[2]}" ]]; then
      echo "Error: no suitable device found"; exit 10
    fi ;;
esac
exit 0
'''


def _run_network_apply(tmp_path, mode="ap_client", **fake_env):
    import os
    import shutil
    if shutil.which("sqlite3") is None:
        pytest.skip("sqlite3-CLI fehlt")
    root = tmp_path / "pi"
    (root / "scripts").mkdir(parents=True)
    (root / "data").mkdir()
    shutil.copy(PI_DIR / "scripts" / "network_apply.sh", root / "scripts")
    con = sqlite3.connect(root / "data" / "wage_pi.sqlite3")
    con.execute("CREATE TABLE app_state(key TEXT PRIMARY KEY, value TEXT)")
    con.executemany("INSERT INTO app_state VALUES(?,?)", {
        "network_mode": mode, "ap_ssid": "wage-net", "ap_password": "geheim12345", "ap_ip": "192.168.50.1",
        "client_ssid": "Home Wlan", "client_password": "pass#wort!+",
    }.items())
    con.commit()
    con.close()
    # Gefaelschtes sysfs: USB-Stick heisst wlan0, eingebautes WLAN wlan1 (wie nach einem Boot mit Stick)
    sysfs = tmp_path / "sys"
    for name, devpath, mac in (("wlan0", "usb1/1-1/1-1:1.0", "50:91:e3:00:00:01"),
                               ("wlan1", "platform/mmc1", "d8:3a:dd:00:00:02")):
        dev = tmp_path / "devices" / devpath / name
        dev.mkdir(parents=True)
        phy = tmp_path / "phy" / name
        phy.mkdir(parents=True)
        (phy / "macaddress").write_text(mac + "\n")
        (sysfs / name).mkdir(parents=True)
        (sysfs / name / "device").symlink_to(dev)
        (sysfs / name / "phy80211").symlink_to(phy)
    bindir = tmp_path / "bin"
    bindir.mkdir()
    for tool, body in (("nmcli", FAKE_NMCLI), ("sleep", "#!/bin/sh\nexit 0\n"), ("ip", "#!/bin/sh\nexit 0\n")):
        (bindir / tool).write_text(body)
        (bindir / tool).chmod(0o755)
    state = tmp_path / "state"
    state.mkdir()
    env = {**os.environ, "PATH": f"{bindir}:{os.environ['PATH']}", "FAKE_STATE": str(state),
           "WAGE_SYSFS_NET": str(sysfs), "WAGE_DHCP_CONF_DIR": str(tmp_path / "dnsmasq"), **fake_env}
    r = subprocess.run(["bash", str(root / "scripts" / "network_apply.sh")], env=env,
                       capture_output=True, text=True, timeout=60)
    return r, (state / "calls").read_text().splitlines()


def test_network_apply_binds_profiles_to_mac(tmp_path):
    r, calls = _run_network_apply(tmp_path)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "eingebaut=wlan1 usb=wlan0" in r.stdout
    assert any(c.startswith("connection modify wage-net-ap connection.interface-name  802-11-wireless.mac-address d8:3a:dd:00:00:02")
               for c in calls)
    assert any(c.startswith("connection modify wage-net-client connection.interface-name  802-11-wireless.mac-address 50:91:e3:00:00:01")
               for c in calls)
    assert "AP-Modus erfolgreich aktiviert (Profil gebunden an MAC d8:3a:dd:00:00:02)" in r.stdout
    assert "Haus-WLAN-Profil gebunden an MAC 50:91:e3:00:00:01" in r.stdout


def test_network_apply_failed_client_leaves_no_profile(tmp_path):
    r, calls = _run_network_apply(tmp_path, FAKE_CONNECT_RC="4")
    assert r.returncode != 0
    connect = next(i for i, c in enumerate(calls) if " wifi connect " in f" {c} ")
    assert "connection delete wage-net-client" in calls[connect + 1:]
    assert "Passwort fuer 'Home Wlan' falsch?" in r.stdout


def test_network_apply_falls_back_to_name_binding(tmp_path):
    r, calls = _run_network_apply(tmp_path, FAKE_MAC_MISMATCH="1")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "connection modify wage-net-ap connection.interface-name wlan1 802-11-wireless.mac-address " in calls
    assert "connection modify wage-net-client connection.interface-name wlan0 802-11-wireless.mac-address " in calls
    assert "AP-Modus erfolgreich aktiviert (Profil gebunden an Name wlan1)" in r.stdout
