import json
import sqlite3
import subprocess
import sys
import time
from datetime import datetime, timedelta, UTC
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


def secrets_file():
    from backend.config import DB_PATH
    return json.loads((DB_PATH.parent / "secrets.json").read_text())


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
                  ((datetime.now(UTC) - timedelta(minutes=30)).isoformat(), anna))
    r = client.post("/api/v1/runs", json=run_payload(age_ms=3_600_000)).json()
    assert r["active_person_id"] == 1
    r2 = client.post("/api/v1/runs", json=run_payload(2, age_ms=1000)).json()
    assert r2["active_person_id"] == anna


def test_deleted_person_history_goes_to_unknown(client):
    a = client.post("/api/v1/persons", json={"name": "A", "activate": True}).json()["person_id"]
    t_a = datetime.now(UTC)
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


def test_hardware_config_roundtrip(client, runtime):
    cfg = {"pi_oled_rotation": 2, "pi_oled_driver": "sh1106", "power_save_after_minutes": 5, "auto_shutdown_after_minutes": 0,
           "screen_off_mode": "off", "screen_ddc_dim": False}
    assert client.post("/api/v1/config/hardware", json=cfg).status_code == 200
    assert client.get("/api/v1/config/hardware").json() == {**cfg, "screen_input": None}
    assert client.post("/api/v1/config/hardware", json={**cfg, "pi_oled_driver": "xyz"}).status_code == 422


def test_led_config_validation(client):
    base = {"pi_led_strip_sizes": "80,80", "led_brightness_rainbow": 1, "led_brightness_pulse_offline": 1,
            "led_brightness_wave": 1, "led_brightness_power_save": 1, "led_brightness_boot": 1, "led_brightness_error": 1}
    assert client.post("/api/v1/config/leds", json=base).status_code == 200
    assert client.post("/api/v1/config/leds", json={**base, "pi_led_strip_sizes": "0,5"}).status_code == 422
    assert client.get("/api/v1/config/leds").json()["pi_led_strip_sizes"] == "80,80"
    # Spiele-Helligkeit: Vorgabe 90, optional (aeltere Seiten ohne das Feld behalten den Wert)
    assert client.get("/api/v1/config/leds").json()["led_brightness_games"] == 90
    assert client.post("/api/v1/config/leds", json={**base, "led_brightness_games": 120}).status_code == 200
    assert client.post("/api/v1/config/leds", json=base).status_code == 200
    assert client.get("/api/v1/config/leds").json()["led_brightness_games"] == 120
    assert client.post("/api/v1/config/leds", json={**base, "led_brightness_games": 300}).status_code == 422


def test_network_config_validation(client):
    ok = {"network_mode": "ap", "ap_ssid": "wage-net", "ap_password": "geheim123", "ap_ip": "192.168.50.1",
          "ap_channel": "auto"}
    r = client.post("/api/v1/config/network", json=ok)
    assert r.status_code == 200
    cfg = r.json()["config"]
    assert cfg["dhcp_range"] == "192.168.50.150 – 192.168.50.199" and cfg["ap_channel"] == "auto"
    assert client.post("/api/v1/config/network", json={**ok, "ap_channel": "13"}).status_code == 400
    assert client.post("/api/v1/config/network", json={**ok, "network_mode": "client"}).status_code == 400
    assert client.post("/api/v1/config/network", json={**ok, "ap_ip": "8.8.8.8"}).status_code == 400
    # Erstes WLAN der Liste ueber die bisherigen Felder
    r = client.post("/api/v1/config/network", json={**ok, "network_mode": "ap_client", "client_ssid": "Home Wlan",
                                                    "client_password": "pass#wort!+"})
    nets = r.json()["config"]["wifi_networks"]
    assert [n["ssid"] for n in nets] == ["Home Wlan"] and nets[0]["password_set"]
    assert r.json()["config"]["wifi_selected"] == nets[0]["id"]
    assert client.post("/api/v1/config/network", json={**ok, "client_ssid": "wage-net"}).status_code == 400


def test_network_apply_creates_request(client, monkeypatch):
    from backend import api_network_config as api
    monkeypatch.setattr(api, "_service_active", lambda: True)
    client.post("/api/v1/config/network", json={"ap_password": "geheim123"})
    r = client.post("/api/v1/config/network/apply").json()
    assert r["ok"] and r["status"] == "requested"
    st = client.get("/api/v1/config/network/status").json()
    assert st["apply_pending"] and st["request_id"] == r["request_id"]
    # Netzwerkdienst meldet Vollzug
    with db() as c:
        c.execute("INSERT OR REPLACE INTO app_state(key, value) VALUES('network_apply_done', ?)", (r["request_id"],))
    assert client.get("/api/v1/config/network/status").json()["apply_pending"] is False
    monkeypatch.setattr(api, "_service_active", lambda: False)
    assert client.post("/api/v1/config/network/apply").json()["ok"] is False


def test_wifi_list_endpoints(client):
    base = "/api/v1/config/network"
    client.post(base, json={"ap_password": "geheim123"})
    r = client.post(f"{base}/wifi", json={"ssid": "Home Wlan", "password": "pass#wort!+"}).json()
    assert r["ok"] and r["request_id"] is None          # nur gespeichert, verbunden wird per Auswahl
    a = r["network"]["id"]
    b = client.post(f"{base}/wifi", json={"ssid": "Smarthome", "password": "12345678"}).json()["network"]["id"]
    assert client.post(f"{base}/wifi", json={"ssid": "Home Wlan", "password": "12345678"}).status_code == 400  # doppelt
    assert client.post(f"{base}/wifi", json={"ssid": "wage-net", "password": "12345678"}).status_code == 400   # eigener AP
    assert client.post(f"{base}/wifi", json={"ssid": "X", "password": "kurz"}).status_code == 400
    # Auswahl = verbinden (nur Stick)
    r = client.post(f"{base}/wifi/{a}/connect").json()
    assert r["request_id"].endswith(":wifi")
    assert client.get(base).json()["wifi_selected"] == a
    # Bearbeiten des nicht ausgewaehlten WLANs: nur speichern; leeres Passwort behaelt das alte
    assert client.put(f"{base}/wifi/{b}", json={"ssid": "Smarthome", "password": "", "hidden": True}).json()["request_id"] is None
    assert client.put(f"{base}/wifi/{a}", json={"ssid": "Home Wlan", "password": ""}).json()["request_id"].endswith(":wifi")
    with db() as c:
        nets = json.loads(c.execute("SELECT value FROM app_state WHERE key='wifi_networks'").fetchone()[0])
        ap_db = c.execute("SELECT value FROM app_state WHERE key='ap_password'").fetchone()[0]
    # Passwoerter nicht in der Datenbank, sondern in secrets.json (leeres Feld beim Bearbeiten: altes bleibt)
    assert all(n["password"] == "" for n in nets) and ap_db == ""
    stored = secrets_file()
    assert stored["settings"]["wifi"][a] == "pass#wort!+" and stored["settings"]["ap_password"] == "geheim123"
    assert next(n for n in nets if n["id"] == b)["hidden"] is True
    assert client.get(f"{base}/secret/wifi/{a}").status_code == 403        # nur lokal
    # Ausgewaehltes loeschen -> Stick getrennt
    r = client.delete(f"{base}/wifi/{a}").json()
    assert r["request_id"].endswith(":wifi") and client.get(base).json()["wifi_selected"] == ""
    assert client.delete(f"{base}/wifi/{a}").status_code == 404
    client.post(f"{base}/wifi/{b}/connect")
    assert client.post(f"{base}/wifi/disconnect").json()["request_id"].endswith(":wifi")
    assert client.get(base).json()["wifi_selected"] == ""
    # Laeuft noch ein "Jetzt anwenden" (z.B. Umzug der Waage), darf die WLAN-Auswahl es nicht ueberschreiben
    with db() as c:
        c.execute("UPDATE app_state SET value='r-full:transfer' WHERE key='network_apply_request'")
        c.commit()
    assert client.post(f"{base}/wifi/{b}/connect").status_code == 409
    assert client.put(f"{base}/wifi/{b}", json={"ssid": "Smarthome2"}).status_code == 200   # nur speichern geht
    with db() as c:
        c.execute("INSERT INTO app_state(key, value) VALUES('network_apply_done', 'r-full:transfer') "
                  "ON CONFLICT(key) DO UPDATE SET value=excluded.value")
        c.commit()
    assert client.post(f"{base}/wifi/{b}/connect").json()["request_id"].endswith(":wifi")


def test_wifi_test_action(client, runtime):
    import os
    from common import ramfile
    base = "/api/v1/config/network"
    client.post(base, json={"ap_password": "geheim123"})
    a = client.post(f"{base}/wifi", json={"ssid": "Home Wlan", "password": "pass#wort!+"}).json()["network"]["id"]
    r = client.post(f"{base}/wifi/test", json={"ssid": "Home Wlan", "password": "", "id": a}).json()
    with db() as c:
        req = json.loads(c.execute("SELECT value FROM app_state WHERE key='network_action_request'").fetchone()[0])
    # Passwort (gespeichertes) nicht in der Datenbank, sondern im Arbeitsspeicher, nur fuer den Eigentuemer lesbar
    assert req["id"] == r["action_id"] and req["network"]["password"] == ""
    test = ramfile.read_json(ramfile.WIFI_TEST_FILE)
    assert test["id"] == r["action_id"] and test["password"] == "pass#wort!+"
    assert os.stat(ramfile.path(ramfile.WIFI_TEST_FILE)).st_mode & 0o077 == 0
    assert client.get(f"{base}/action").json()["pending"] is True
    assert client.post(f"{base}/wifi/test", json={"ssid": "Home Wlan", "password": "12345678"}).status_code == 409
    with db() as c:
        c.execute("INSERT OR REPLACE INTO app_state(key, value) VALUES('network_action_done', ?)", (r["action_id"],))
    assert client.post(f"{base}/wifi/test", json={"ssid": "Home Wlan", "password": "12345678"}).json()["ok"]
    assert client.post(f"{base}/wifi/test", json={"ssid": "wage-net", "password": "12345678"}).status_code == 400


def test_apply_ap_change_needs_scale_or_confirmation(client, monkeypatch):
    from backend import api_network_config as api
    monkeypatch.setattr(api, "_service_active", lambda: True)
    base = "/api/v1/config/network"
    client.post(base, json={"ap_password": "geheim123"})
    with db() as c:   # angewendeter Stand wie vom Netzwerkdienst geschrieben
        c.execute("INSERT OR REPLACE INTO app_state(key, value) VALUES('network_applied', ?)",
                  (json.dumps({"ap_ssid": "wage-net", "ap_password": "geheim123", "ap_ip": "192.168.50.1"}),))
    client.post(base, json={"ap_password": "ganz-neu-123"})
    r = client.post(f"{base}/apply").json()
    assert r["ok"] is False and r["need_confirm"] and "nicht erreichbar" in r["message"]
    r = client.post(f"{base}/apply", json={"confirm_without_scale": True}).json()
    assert r["ok"] and r["request_id"].endswith(":confirmed")
    # Waage online mit passender Firmware -> Umzug
    client.post("/api/v1/runs/heartbeat", json={"device_id": "waage-01", "wifi_switch": 1, "wifi_switch_state": 0})
    r = client.post(f"{base}/apply").json()
    assert r["ok"] and r["transfer"] and r["request_id"].endswith(":transfer")
    # Online, aber alte Firmware (ohne wifi_switch im Heartbeat)
    with db() as c:
        c.execute("DELETE FROM app_state WHERE key IN ('esp_wifi_switch', 'esp_wifi_switch_at')")
    r = client.post(f"{base}/apply").json()
    assert r["need_confirm"] and "Firmware" in r["message"]
    # IP-Aenderung laesst sich nicht uebertragen
    client.post("/api/v1/runs/heartbeat", json={"device_id": "waage-01", "wifi_switch": 1, "wifi_switch_state": 0})
    client.post(base, json={"ap_ip": "192.168.60.1"})
    assert "IP" in client.post(f"{base}/apply").json()["message"]


def test_network_settings_migration(client):
    from backend.config_migration import ensure_config_defaults
    with db() as c:
        c.execute("DELETE FROM app_state WHERE key='network_settings_version'")
        for k, v in (("network_mode", "client"), ("client_ssid", "Smarthome"), ("client_password", "alt-passwort"),
                     ("ap_channel", "6"), ("ap_dhcp_start", "192.168.50.50")):
            c.execute("INSERT OR REPLACE INTO app_state(key, value) VALUES(?, ?)", (k, v))
    ensure_config_defaults()
    cfg = client.get("/api/v1/config/network").json()
    assert cfg["network_mode"] == "ap_client" and cfg["ap_channel"] == "auto"
    assert [n["ssid"] for n in cfg["wifi_networks"]] == ["Smarthome"]
    with db() as c:
        assert c.execute("SELECT COUNT(*) FROM app_state WHERE key IN ('client_ssid', 'ap_dhcp_start')").fetchone()[0] == 0


def test_ota_download_marks_guard(client, tmp_path, monkeypatch):
    from backend import api_esp_firmware as fw
    bin_path = tmp_path / "fw.bin"
    bin_path.write_bytes(b"x" * 10)
    monkeypatch.setattr(fw, "FIRMWARE_CACHE_PATH", bin_path)
    assert client.get("/api/v1/esp-firmware/latest.bin").status_code == 200
    with db() as c:
        until = c.execute("SELECT value FROM app_state WHERE key='esp_ota_active_until'").fetchone()[0]
    assert datetime.fromisoformat(until) > datetime.now(UTC)


def test_ota_download_records_installed_version(client, tmp_path, monkeypatch):
    # Grundlage fuer "Update wurde zurueckgenommen" auf der Firmware-Seite: welche Version ging zuletzt an die Waage
    from backend import api_esp_firmware as fw
    bin_path = tmp_path / "fw.bin"
    bin_path.write_bytes(b"x" * 200000)
    meta_path = tmp_path / "meta.json"
    meta_path.write_text(json.dumps({"version": "beta-abc1234", "sha256": "0" * 64}))
    monkeypatch.setattr(fw, "FIRMWARE_CACHE_PATH", bin_path)
    monkeypatch.setattr(fw, "FIRMWARE_META_PATH", meta_path)
    assert client.get("/api/v1/esp-firmware/last-install").json() == {"version": "", "at": ""}
    assert len(client.get("/api/v1/esp-firmware/latest.bin").content) == 200000
    info = client.get("/api/v1/esp-firmware/last-install").json()
    assert info["version"] == "beta-abc1234"
    assert datetime.now(UTC) - datetime.fromisoformat(info["at"]) < timedelta(minutes=1)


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
    now = datetime.now(UTC)
    age = seconds_since_latest((now - timedelta(minutes=30)).isoformat(), (now - timedelta(minutes=2)).isoformat(), None, "kaputt")
    assert 100 < age < 140
    assert seconds_since_latest(None, "") is None


@pytest.mark.parametrize("path,script", [("/", "page-dashboard.js"), ("/runs", "page-runs.js"), ("/persons", "page-runs.js"),
                                         ("/status", "page-status.js"), ("/config", "page-config.js"),
                                         ("/config/leds", "led-config.js"), ("/stats", "page-stats.js"),
                                         ("/ota", "page-ota.js"), ("/runs/new", "page-runs.js"), ("/games", "page-games.js")])
def test_pages_render(client, path, script):
    r = client.get(path)
    assert r.status_code == 200 and "core.js" in r.text and script in r.text and "keyboard.js" in r.text
    assert "fonts.googleapis" not in r.text and "app.js" not in r.text


def test_shell_navigation_and_tabs(client):
    """App-Rahmen: alle Seiten in der Seitenleiste, Handy-Leiste mit "Mehr"; Status und Einstellungen mit Reitern."""
    html = client.get("/").text
    for href in ("/", "/runs", "/stats", "/persons", "/games", "/status", "/config", "/esp-proxy/", "/ota"):
        assert f'href="{href}"' in html
    assert 'class="tabbar"' in html and 'onclick="toggleMenu()"' in html and 'id="side-scale"' in html
    status = client.get("/status").text
    for tab in ("health", "control", "logs", "backup", "network"):
        assert f'data-tab="{tab}"' in status and f'data-panel="{tab}"' in status
    config = client.get("/config").text
    for tab in ("network", "leds", "screen", "sound", "update"):
        assert f'data-tab="{tab}"' in config and f'data-panel="{tab}"' in config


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
    assert not is_user_activity("GET", "/static/core.js")
    assert not is_user_activity("GET", "/esp-proxy/ota/status")


def test_page_view_counts_as_activity(client, monkeypatch):
    from backend import activity
    from backend.api_update import _read_state
    monkeypatch.setattr(activity, "MIN_WRITE_INTERVAL_SECONDS", 0)
    client.get("/api/v1/status")
    assert _read_state(["last_activity_at"])["last_activity_at"] == ""
    client.get("/config")
    # wird nebenher geschrieben (die Seite wartet nicht darauf)
    import time
    deadline = time.monotonic() + 3
    while _read_state(["last_activity_at"])["last_activity_at"] == "" and time.monotonic() < deadline:
        time.sleep(0.02)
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


def _state_db(path):
    with sqlite3.connect(path) as c:
        c.execute("CREATE TABLE IF NOT EXISTS app_state(key TEXT PRIMARY KEY, value TEXT)")
    return path


def _state(db, key):
    row = sqlite3.connect(db).execute("SELECT value FROM app_state WHERE key=?", (key,)).fetchone()
    return row[0] if row else None


def test_screen_hdmi_uses_wlopm_with_wayland_env(tmp_path, monkeypatch, runtime):
    from screen import display
    ss = _load_screen_save()
    (tmp_path / "wayland-0").touch()
    (tmp_path / "wayland-0.lock").touch()
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.setattr(display, "BACKLIGHT", None)
    monkeypatch.setattr(display.shutil, "which", lambda name: f"/usr/bin/{name}")
    calls = []
    monkeypatch.setattr(ss.store, "path", tmp_path / "fehlt.sqlite3")
    monkeypatch.setattr(display.subprocess, "run",
                        lambda cmd, **kw: calls.append((cmd, kw["env"]["WAYLAND_DISPLAY"])) or _Done())
    ss._screen_off_cmd("off")
    ss._screen_on_cmd()
    assert calls == [(["wlopm", "--off", "*"], "wayland-0"), (["wlopm", "--on", "*"], "wayland-0")]
    assert not (tmp_path / "fehlt.sqlite3").exists()     # legt keine leere Datenbank an


def test_screen_black_mode_keeps_monitor_on(tmp_path, monkeypatch, runtime):
    """Schwarzbild: Monitor bleibt an (Touch aktiv), der Kiosk bekommt screen_blank_since."""
    from screen import display
    ss = _load_screen_save()
    (tmp_path / "wayland-0").touch()
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.setattr(display, "BACKLIGHT", None)
    monkeypatch.setattr(display.shutil, "which", lambda name: f"/usr/bin/{name}")
    db = _state_db(tmp_path / "wage_pi.sqlite3")
    monkeypatch.setattr(ss.store, "path", db)
    calls = []
    monkeypatch.setattr(display.subprocess, "run", lambda cmd, **kw: calls.append(cmd) or _Done())
    assert ss.screen_mode({}) == "black" and ss.screen_mode({"screen_off_mode": "off"}) == "off"
    assert ss.screen_mode({"screen_off_mode": "quatsch"}) == "black"
    ss._screen_off_cmd(ss.screen_mode({}))
    assert calls == [["wlopm", "--on", "*"]] and _state(db, "screen_blank_since")
    ss._screen_on_cmd()
    assert _state(db, "screen_blank_since") == "" and calls[-1] == ["wlopm", "--on", "*"]
    ss._screen_off_cmd("off")
    assert calls[-1] == ["wlopm", "--off", "*"] and _state(db, "screen_blank_since") == ""


def _ddc_setup(tmp_path, monkeypatch, responses):
    """Fake-ddcutil: responses[(befehl)] -> (returncode, stdout); merkt sich die Aufrufe."""
    from common.state import Store
    from screen import ddc
    store = Store(_state_db(tmp_path / "wage_pi.sqlite3"))
    monkeypatch.setattr(ddc.shutil, "which", lambda name: f"/usr/bin/{name}")
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        args = [a for a in cmd[1:] if not a.startswith("--bus=")]
        code, out = responses.get(args[0], (1, ""))
        if args[0] == "getvcp":
            out = out()
        return _Done(code, out)

    monkeypatch.setattr(ddc.subprocess, "run", fake_run)
    return store, calls, lambda: store.get("screen_ddc_restore")


def test_screen_ddc_dims_and_restores(tmp_path, monkeypatch):
    from screen.ddc import DdcDimmer
    level = {"v": 80}
    detect = "Display 1\n   I2C bus:  /dev/i2c-20\n   Monitor:  DZX:Z3:0\n\nInvalid display\n   I2C bus:  /dev/i2c-21\n"
    responses = {"detect": (0, detect), "getvcp": (0, lambda: f"VCP 10 C {level['v']} 100\n"), "setvcp": (0, "")}
    store, calls, restore = _ddc_setup(tmp_path, monkeypatch, responses)
    seen = []
    dim = DdcDimmer(store, seen.append)
    dim.apply(False)
    assert calls == []                                   # nichts gedimmt: kein ddcutil-Aufruf
    dim.apply(True)
    assert calls[-1] == ["ddcutil", "--bus=20", "setvcp", "10", "0"] and restore() == "80"
    level["v"] = 0
    dim.apply(True)                                      # nochmal dimmen: alter Wert bleibt 80, nicht 0
    assert restore() == "80"
    dim.apply(False)
    assert calls[-1] == ["ddcutil", "--bus=20", "setvcp", "10", "80"] and restore() == ""
    assert dim.status == "bereit (Helligkeit 80)" and seen[-1] == dim.status
    assert sum(1 for c in calls if "detect" in c) == 1   # Bus nur einmal suchen


def test_screen_ddc_restores_after_restart_and_reports_problems(tmp_path, monkeypatch):
    from screen import ddc
    responses = {"detect": (0, "Display 1\n   I2C bus:  /dev/i2c-20\n"), "getvcp": (0, lambda: "VCP 10 C 0 100"),
                 "setvcp": (0, "")}
    store, calls, restore = _ddc_setup(tmp_path, monkeypatch, responses)
    store.put("screen_ddc_restore", "65")                # Pi ging gedimmt aus
    ddc.DdcDimmer(store).apply(False)
    assert calls[-1][-1] == "65" and restore() == ""
    # Monitor ohne DDC/CI
    responses["detect"] = (1, "No displays found")
    nodd = ddc.DdcDimmer(store)
    nodd.apply(True)
    assert "antwortet nicht" in nodd.status and restore() == ""
    # ddcutil nicht installiert
    monkeypatch.setattr(ddc.shutil, "which", lambda name: None)
    missing = ddc.DdcDimmer(store)
    missing.apply(True)
    assert "sudo apt install ddcutil" in missing.status


def test_screen_black_mode_requests_ddc(monkeypatch, runtime):
    from screen import display
    ss = _load_screen_save()
    monkeypatch.setattr(display, "BACKLIGHT", None)
    monkeypatch.setattr(display, "power", lambda on: True)
    monkeypatch.setattr(ss, "_set_blank", lambda on: None)
    wanted = []
    monkeypatch.setattr(ss._ddc, "request", wanted.append)
    ss._screen_off_cmd("black", ddc_dim=True)
    ss._screen_on_cmd()
    ss._screen_off_cmd("black", ddc_dim=False)
    ss._screen_off_cmd("off", ddc_dim=True)
    assert wanted == [True, False]
    assert ss.ddc_dim_enabled({}) is True and ss.ddc_dim_enabled({"screen_ddc_dim": "0"}) is False


def test_kiosk_screen_blank_state(client):
    from datetime import timedelta
    from backend.api_mode import screen_blank
    from backend.database import db_cursor
    ago = lambda s: (datetime.now(UTC) - timedelta(seconds=s)).isoformat()
    assert screen_blank({"screen_blank_since": ago(60), "last_activity_at": ago(200)}) is True
    assert screen_blank({"screen_blank_since": ago(60), "last_activity_at": ago(5)}) is False      # beruehrt
    assert screen_blank({"screen_blank_since": ago(60), "last_run_received_at": ago(5)}) is False  # Lauf
    assert screen_blank({"screen_blank_since": "", "last_activity_at": ago(200)}) is False
    with db_cursor() as (_, cur):
        for k, v in (("screen_blank_since", ago(60)), ("last_activity_at", ago(300)), ("last_run_received_at", ago(300))):
            cur.execute("INSERT INTO app_state(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (k, v))
    assert client.get("/api/v1/mode").json()["screen_blank"] is True
    assert client.post("/api/v1/screen/wake").json()["ok"] is True
    assert client.get("/api/v1/mode").json()["screen_blank"] is False


def test_screen_hdmi_falls_back_to_wlr_randr(tmp_path, monkeypatch):
    from screen import display
    (tmp_path / "wayland-1").touch()
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.setattr(display, "BACKLIGHT", None)
    monkeypatch.setattr(display.shutil, "which", lambda name: None if name == "wlopm" else f"/usr/bin/{name}")
    listing = 'HDMI-A-1 "DZX Z3 0000000000000 (HDMI-A-1)"\n  Make: DZX\n  Enabled: yes\n'
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        return _Done(stdout=listing if cmd == ["wlr-randr"] else "")

    monkeypatch.setattr(display.subprocess, "run", fake_run)
    assert display.power(False) is True
    assert calls == [["wlr-randr"], ["wlr-randr", "--output", "HDMI-A-1", "--off"]]


def test_screen_without_wayland_does_nothing(tmp_path, monkeypatch):
    from screen import display
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))  # kein wayland-Socket
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.setattr(display, "BACKLIGHT", None)
    monkeypatch.setattr(display.subprocess, "run", lambda *a, **k: pytest.fail("kein Aufruf erwartet"))
    assert display.power(False) is False


def test_screen_backlight_preferred_over_hdmi(tmp_path, monkeypatch, runtime):
    from screen import display
    ss = _load_screen_save()
    brightness = tmp_path / "brightness"
    brightness.write_text("255\n")
    (tmp_path / "max_brightness").write_text("200\n")
    monkeypatch.setattr(display, "BACKLIGHT", brightness)
    monkeypatch.setattr(display, "power", lambda on: pytest.fail("HDMI-Weg nicht erwartet"))
    ss._screen_off_cmd()
    assert brightness.read_text() == "0\n"
    ss._screen_on_cmd()
    assert brightness.read_text() == "200\n"


def test_screen_decide_debug_mode_keeps_screen_on_and_pi_running():
    ss = _load_screen_save()
    up = ss.STARTUP_GRACE_SECONDS + 1

    def cfg(idle_min, **kw):
        ts = (datetime.now(UTC) - timedelta(minutes=idle_min)).isoformat()
        return {"last_activity_at": ts, "power_save_after_minutes": "1", "auto_shutdown_after_minutes": "10", **kw}

    assert ss.decide(cfg(2), up) == (True, False)                       # Bildschirm aus, noch kein Shutdown
    assert ss.decide(cfg(11), up) == (True, True)                       # Auto-Shutdown
    assert ss.decide(cfg(30, debug_mode="1"), up) == (False, False)     # Debug: Bildschirm an, kein Shutdown
    assert ss.decide(cfg(30), 10) == (False, False)                     # Schonzeit nach dem Start
    assert ss.decide({}, up) == (False, False)                          # Datenbank nicht lesbar -> nichts tun
    assert ss.decide(cfg(30, auto_shutdown_after_minutes="0"), up) == (True, False)
    assert ss.decide(cfg(30, power_save_after_minutes="0"), up) == (False, True)
    # Uhr springt nach dem Start vor (NTP, keine Batterie-Uhr): nach der monotonen Uhr erst 2 min Ruhe
    assert ss.decide(cfg(180), up, mono_idle=2.0) == (True, False)
    assert ss.decide(cfg(180), up, mono_idle=11.0) == (True, True)
    assert ss.decide({"power_save_after_minutes": "1"}, up, mono_idle=3.0) == (True, False)   # noch nie bedient
    assert ss.decide(cfg(-5), up, mono_idle=2.0) == (True, False)                            # Uhr zurueck


def test_screen_monotonic_idle_and_unreadable_db(tmp_path, monkeypatch, runtime):
    ss = _load_screen_save()
    assert ss.monotonic_idle_minutes({"last_activity_at": "a"}, 100.0) == 0.0
    assert ss.monotonic_idle_minutes({"last_activity_at": "a"}, 220.0) == 2.0
    assert ss.monotonic_idle_minutes({"last_activity_at": "b"}, 230.0) == 0.0          # neue Bedienung
    # Datenbank nicht lesbar: Bildschirm bleibt, wie er ist (frueher: ging an)
    monkeypatch.setattr(ss.store, "path", tmp_path / "fehlt.sqlite3")
    monkeypatch.setattr(ss, "_screen_off", True)
    monkeypatch.setattr(ss, "_screen_on_cmd", lambda: pytest.fail("nicht einschalten"))
    assert ss.step(ss._start_time + 1000) is False and ss._screen_off is True


def test_screen_step_publishes_shared_power_state(tmp_path, monkeypatch, runtime):
    """Der Bildschirm-Dienst entscheidet fuer alle: LEDs/OLED folgen; Bedienung danach weckt sie sofort."""
    from common import power
    ss = _load_screen_save()
    db = _state_db(tmp_path / "wage_pi.sqlite3")
    monkeypatch.setattr(ss.store, "path", db)
    actions = []
    monkeypatch.setattr(ss, "_screen_off_cmd", lambda *a: actions.append("off"))
    monkeypatch.setattr(ss, "_screen_on_cmd", lambda: actions.append("on"))
    idle = (datetime.now(UTC) - timedelta(minutes=3)).isoformat()
    ss.store.write({"last_activity_at": idle, "power_save_after_minutes": "1", "auto_shutdown_after_minutes": "0"})
    start = ss._start_time
    assert ss.step(start + 10) is False and power.shared_state()["power_save"] is False   # Schonzeit
    assert ss.step(start + ss.STARTUP_GRACE_SECONDS + 1) is False and actions == ["off"]
    state = power.shared_state()
    assert state["power_save"] is True and state["since"]
    assert power.follow({"last_activity_at": idle}, state) is True
    later = (datetime.now(UTC) + timedelta(seconds=1)).isoformat()
    assert power.follow({"last_activity_at": later}, state) is False      # Bedienung nach Beginn: sofort wach
    # Touch: Bildschirm an, Bedienung sofort gespeichert; weitere Bedienung erst nach 30 s wieder gespeichert
    ss._note_input()
    ss.step(start + ss.STARTUP_GRACE_SECONDS + 2)
    assert actions == ["off", "on"] and power.shared_state()["power_save"] is False
    first = _state(db, "last_activity_at")
    assert first != idle
    ss._note_input()
    ss.step(start + ss.STARTUP_GRACE_SECONDS + 3)
    assert _state(db, "last_activity_at") == first


def test_power_follow_and_fallback(runtime):
    from common import power
    old = (datetime.now(UTC) - timedelta(minutes=5)).isoformat()
    assert power.follow({}, None) is None or power.shared_state() is not None
    assert power.idle_power_save({"last_activity_at": old, "power_save_after_minutes": "2"}) is True
    assert power.idle_power_save({"last_activity_at": old, "power_save_after_minutes": "0"}) is False
    assert power.idle_power_save({}, fallback_idle=30) is False and power.idle_power_save({}, fallback_idle=61) is True
    assert power.follow({}) is None                                       # Bildschirm-Dienst laeuft nicht
    power.publish(True, old)
    assert power.follow({"last_run_received_at": old}) is True
    assert power.follow({"last_run_received_at": datetime.now(UTC).isoformat()}) is False
    power.publish(False, old)
    assert power.follow({}) is False and power.shared_state()["since"] == ""


class _Ecodes:
    # echte Linux-Werte (linux/input-event-codes.h)
    EV_SYN, EV_KEY, EV_REL, EV_ABS, EV_MSC = 0, 1, 2, 3, 4
    ABS_X, ABS_Y, ABS_VOLUME, ABS_MT_POSITION_X = 0x00, 0x01, 0x20, 0x35
    REL_X = 0x00
    KEY_A, KEY_SPACE, KEY_POWER, KEY_VOLUMEUP = 30, 57, 116, 115
    BTN_LEFT, BTN_TOUCH, BTN_STYLUS = 0x110, 0x14A, 0x14B


class _Ev:
    def __init__(self, type_, code=0, value=1):
        self.type, self.code, self.value = type_, code, value


def test_screen_classify_input_devices():
    from screen.inputwatch import classify_device, is_wake_event
    e = _Ecodes
    assert classify_device({e.EV_ABS: [e.ABS_X, e.ABS_MT_POSITION_X], e.EV_KEY: [e.BTN_TOUCH]}, e) == "touch"
    assert classify_device({e.EV_ABS: [e.ABS_X], e.EV_KEY: [e.BTN_TOUCH]}, e) == "touch"
    assert classify_device({e.EV_ABS: [e.ABS_X, 0x01], e.EV_KEY: [e.BTN_LEFT]}, e) == "touch"   # absolute Maus
    assert classify_device({e.EV_REL: [e.REL_X], e.EV_KEY: [e.BTN_LEFT]}, e) == "mouse"
    assert classify_device({e.EV_KEY: list(range(1, 120))}, e) == "keyboard"
    assert classify_device({e.EV_ABS: [e.ABS_VOLUME], e.EV_KEY: [e.KEY_VOLUMEUP]}, e) is None
    assert classify_device({e.EV_KEY: [e.KEY_POWER]}, e) is None                            # Ein/Aus-Taste
    assert is_wake_event(_Ev(e.EV_ABS), e) and is_wake_event(_Ev(e.EV_KEY, value=1), e)
    assert not is_wake_event(_Ev(e.EV_KEY, value=0), e) and not is_wake_event(_Ev(e.EV_SYN), e)


def test_screen_input_watcher_watches_all_devices(tmp_path, monkeypatch, runtime):
    """Touch auf dem zweiten Geraet weckt den Bildschirm; Geraete ohne Zugriff und Abstecken werden gemeldet."""
    import os
    import threading
    import types
    from common import ramfile
    ss = _load_screen_save()
    monkeypatch.setattr(ss._watcher, "retry_seconds", 0.2)
    e = _Ecodes
    pipes, events, present = {}, {}, {"event0", "event1", "event2"}
    caps = {"event0": ("Funkempfaenger Consumer Control", {e.EV_ABS: [e.ABS_VOLUME]}),
            "event1": ("ILITEK Multi-Touch", {e.EV_ABS: [e.ABS_X, e.ABS_MT_POSITION_X], e.EV_KEY: [e.BTN_TOUCH]})}

    class Dev:
        def __init__(self, path):
            key = path.rsplit("/", 1)[1]
            if key == "event2":
                raise PermissionError(13, "Permission denied")
            if key not in present:
                raise OSError(19, "No such device")
            self.path, self.key = path, key
            self.name, self._caps = caps[key]
            self.fd, self._w = os.pipe()
            pipes[key] = self
        def capabilities(self, absinfo=True):
            return self._caps
        def read(self):
            os.read(self.fd, 64)
            if self.key not in present:
                raise OSError(19, "No such device")
            return events.pop(self.key, [])
        def close(self):
            for fd in (self.fd, self._w):
                try:
                    os.close(fd)
                except OSError:
                    pass

    fake = types.SimpleNamespace(ecodes=e, InputDevice=Dev,
                                 list_devices=lambda: [f"/dev/input/{k}" for k in sorted(present)])
    monkeypatch.setitem(sys.modules, "evdev", fake)

    def wait_for(cond, timeout=3.0):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if cond():
                return True
            time.sleep(0.02)
        return False

    info = ss._watcher.info
    t = threading.Thread(target=ss._watcher.run, daemon=True)
    t.start()
    try:
        assert wait_for(lambda: info["devices"] == ["ILITEK Multi-Touch (touch)"])
        assert info["denied"] == 1
        ss._screen_off = True
        events["event1"] = [_Ev(e.EV_ABS, e.ABS_MT_POSITION_X, 300), _Ev(e.EV_SYN, 0, 0)]
        os.write(pipes["event1"]._w, b"x")
        assert wait_for(lambda: ss._touch_wakeup and ss._wake.is_set())
        stored = ramfile.read_json(ramfile.SCREEN_INPUT_FILE)        # im Arbeitsspeicher, nicht in der Datenbank
        assert stored["devices"] == ["ILITEK Multi-Touch (touch)"] and stored["last_input_at"]
        # Monitor schaltet den Touch im Standby ab: wird vermerkt
        present.discard("event1")
        os.write(pipes["event1"]._w, b"x")
        assert wait_for(lambda: info["lost_while_off"] == 1 and info["devices"] == [])
    finally:
        ss._watcher.stop.set()
        t.join(2)
        ss._screen_off = False


def test_hardware_config_reports_screen_input(client, runtime):
    from common import ramfile
    info = {"devices": ["ILITEK Multi-Touch (touch)"], "denied": 0, "error": "", "last_input_at": "", "lost_while_off": 0}
    ramfile.write_json(ramfile.SCREEN_INPUT_FILE, info)
    assert client.get("/api/v1/config/hardware").json()["screen_input"] == info
    assert client.get("/api/v1/screen/diagnostics").json()["screen_input"] == info


def test_screen_activity_throttled(client):
    from backend.database import db_cursor
    assert client.post("/api/v1/screen/activity").json()["ok"] is True
    with db_cursor() as (_, cur):
        first = cur.execute("SELECT value FROM app_state WHERE key='last_activity_at'").fetchone()["value"]
    time.sleep(0.01)
    client.post("/api/v1/screen/activity")                    # gleich danach: nicht erneut geschrieben
    with db_cursor() as (_, cur):
        assert cur.execute("SELECT value FROM app_state WHERE key='last_activity_at'").fetchone()["value"] == first
    client.post("/api/v1/screen/wake")                        # Wecken schreibt immer
    with db_cursor() as (_, cur):
        assert cur.execute("SELECT value FROM app_state WHERE key='last_activity_at'").fetchone()["value"] != first


def _fake_scale(monkeypatch, response=None, exc=None):
    from backend import api_scale
    posted = []

    class FakeClient:
        def __init__(self, *a, **k): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def post(self, url, **k):
            posted.append(url)
            if exc:
                raise exc
            return response
    monkeypatch.setattr(api_scale.httpx, "AsyncClient", FakeClient)
    return posted


def test_scale_restart(client, monkeypatch):
    import httpx
    from backend.database import db_cursor
    # Ohne Meldung der Waage ist die IP unbekannt
    assert client.post("/api/v1/scale/restart").json()["ok"] is False

    client.post("/api/v1/runs/heartbeat", json={"device_id": "waage-01", "boot_id": 7, "firmware_version": "x"})
    posted = _fake_scale(monkeypatch, httpx.Response(200, json={"ok": True, "message": "Neustart folgt"}))
    d = client.post("/api/v1/scale/restart").json()
    assert d["ok"] is True and d["boot_id"] == 7 and posted == ["http://testclient/api/restart"]

    q = {"requested_at": d["requested_at"], "boot_id": 7}
    assert client.get("/api/v1/scale/restart/status", params=q).json()["back"] is False
    # Gleiche Boot-ID kurz vor dem Neustart zaehlt nicht, erst die neue
    client.post("/api/v1/runs/heartbeat", json={"device_id": "waage-01", "boot_id": 7, "firmware_version": "x"})
    assert client.get("/api/v1/scale/restart/status", params=q).json()["back"] is False
    client.post("/api/v1/runs/heartbeat", json={"device_id": "waage-01", "boot_id": 8, "firmware_version": "x"})
    assert client.get("/api/v1/scale/restart/status", params=q).json()["back"] is True

    # Ablehnung durch die Waage, alte Firmware, keine Antwort
    _fake_scale(monkeypatch, httpx.Response(409, json={"ok": False, "message": "WLAN-Umzug laeuft"}))
    d = client.post("/api/v1/scale/restart").json()
    assert d["ok"] is False and "WLAN-Umzug" in d["message"]
    _fake_scale(monkeypatch, httpx.Response(404, text="Not found"))
    assert "aktualisieren" in client.post("/api/v1/scale/restart").json()["message"]
    _fake_scale(monkeypatch, exc=httpx.ReadTimeout("t"))
    assert "antwortet nicht" in client.post("/api/v1/scale/restart").json()["message"]

    # Gesperrt waehrend Netzwerkaenderung und Firmware-Update - dann geht keine Anfrage raus
    posted = _fake_scale(monkeypatch, httpx.Response(200, json={"ok": True}))
    with db_cursor() as (_, cur):
        cur.execute("INSERT INTO app_state(key, value) VALUES('network_apply_request', 'r1')")
    assert "Netzwerk" in client.post("/api/v1/scale/restart").json()["message"]
    with db_cursor() as (_, cur):
        cur.execute("INSERT INTO app_state(key, value) VALUES('network_apply_done', 'r1')")
        cur.execute("INSERT INTO app_state(key, value) VALUES('esp_ota_active_until', '2999-01-01T00:00:00+00:00')")
    assert "Firmware-Update" in client.post("/api/v1/scale/restart").json()["message"]
    assert posted == []


NMCLI_DEVICES = """GENERAL.DEVICE:wlan0
GENERAL.TYPE:wifi
GENERAL.CONNECTION:wage-wlan-home
IP4.ADDRESS[1]:192.168.1.150/24

GENERAL.DEVICE:wlan1
GENERAL.TYPE:wifi
GENERAL.CONNECTION:wage-net-ap
IP4.ADDRESS[1]:192.168.50.1/24

GENERAL.DEVICE:eth0
GENERAL.TYPE:ethernet
GENERAL.CONNECTION:Kabelgebundene Verbindung 1
IP4.ADDRESS[1]:192.168.1.112/24

GENERAL.DEVICE:lo
GENERAL.TYPE:loopback
GENERAL.CONNECTION:lo
IP4.ADDRESS[1]:127.0.0.1/8
"""


def test_pi_addresses_prefer_home_network():
    from common import runtime
    from network.profiles import AP_ID
    assert runtime.AP_CONNECTION == AP_ID
    addrs = runtime._parse_nmcli_devices(NMCLI_DEVICES)
    assert [(a["kind"], a["ip"]) for a in addrs] == [("lan", "192.168.1.112"), ("wifi", "192.168.1.150"), ("ap", "192.168.50.1")]
    # Ohne LAN-Kabel: nicht die Adresse des Waage-WLANs, auch wenn der AP-Adapter zuerst kommt
    no_lan = "\n".join(NMCLI_DEVICES.split("\n")[5:10] + NMCLI_DEVICES.split("\n")[0:5])
    assert runtime._parse_nmcli_devices(no_lan)[0]["ip"] == "192.168.1.150"


def test_status_lists_all_addresses(client, monkeypatch):
    import json as _json
    from backend import api_status
    from common import runtime
    monkeypatch.setattr(api_status, "get_pi_addresses", lambda: runtime._parse_nmcli_devices(NMCLI_DEVICES))
    from backend.database import db_cursor
    with db_cursor() as (_, cur):
        cur.execute("INSERT INTO app_state(key, value) VALUES('network_status', ?)",
                    (_json.dumps({"stick": {"ssid": "Home Wlan"}}),))
    api_status._status_cache = {}
    s = client.get("/api/v1/status").json()
    assert s["pi_url"] == "http://192.168.1.112:8000"
    assert [(a["label"], a["url"]) for a in s["pi_addresses"]] == [
        ("LAN", "http://192.168.1.112:8000"), ("WLAN „Home Wlan“", "http://192.168.1.150:8000"),
        ("Waage-WLAN", "http://192.168.50.1:8000")]


def test_esp_proxy_nav_full_width(client, monkeypatch):
    import httpx
    from backend import api_esp_proxy

    page = (b"<!doctype html><html><head><style>body{font-family:Arial;max-width:760px;margin:12px auto;}</style>"
            b"</head><body><h2>Waage Config</h2></body></html>")

    class FakeClient:
        def __init__(self, *a, **k): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def request(self, **k):
            return httpx.Response(200, headers={"content-type": "text/html"}, content=page)
    monkeypatch.setattr(api_esp_proxy.httpx, "AsyncClient", FakeClient)
    monkeypatch.setattr(api_esp_proxy, "_get_esp_ip", lambda: "127.0.0.1")
    html = client.get("/esp-proxy/").text
    assert "body{margin:0;padding:0}.wage-esp{font-family:Arial;max-width:760px" in html
    nav_end = html.index("</nav></header>")
    assert html.index("<div class='wage-esp'><h2>Waage Config</h2></div>") > nav_end


def test_favicon(client):
    r = client.get("/favicon.ico")
    assert r.status_code == 200 and r.headers["content-type"].startswith("image/svg+xml")


def _usb_section(tmp_path):
    """USB-Teil von hw_power_mgmt.sh (mit log/wr) als eigenes Skript, damit nichts am echten System geschieht."""
    src = (Path(__file__).resolve().parents[1] / "scripts" / "hw_power_mgmt.sh").read_text()
    head = src[src.index("log() {"):src.index("# === CPU Governor")]
    usb = src[src.index("# === USB: Stromsparen"):src.index("# === RAM / Swap")]
    script = tmp_path / "usb.sh"
    script.write_text("set -uo pipefail\n" + head + usb)
    return script


def _fake_sysfs(root):
    (root / "module/usbcore/parameters").mkdir(parents=True)
    (root / "module/usbcore/parameters/autosuspend").write_text("2\n")
    for dev in ("usb1", "1-1", "1-1.2", "1-1.3", "1-1.4"):
        (root / f"bus/usb/devices/{dev}/power").mkdir(parents=True)
        (root / f"bus/usb/devices/{dev}/power/control").write_text("auto\n")
    (root / "bus/usb/devices/1-1.2:1.0/net/wlan1").mkdir(parents=True)        # WLAN-Stick
    (root / "bus/usb/devices/1-1.3:1.0").mkdir(parents=True)
    (root / "bus/usb/devices/1-1.3:1.0/bInterfaceClass").write_text("03\n")   # Touch (HID)
    (root / "bus/usb/devices/1-1.4:1.0").mkdir(parents=True)
    (root / "bus/usb/devices/1-1.4:1.0/bInterfaceClass").write_text("08\n")   # Speicher


def test_hw_power_mgmt_usb_autosuspend_off(tmp_path):
    import os
    root = tmp_path / "sys"
    _fake_sysfs(root)
    script = _usb_section(tmp_path)
    control = lambda d: (root / f"bus/usb/devices/{d}/power/control").read_text().strip()
    out = subprocess.run(["bash", str(script)], env={**os.environ, "WAGE_SYS_ROOT": str(root)},
                         capture_output=True, text=True, check=True).stdout
    # Standard: Stromsparen komplett aus - alle Geraete (auch Hubs) an, neue Geraete ohne Auto-Suspend
    assert all(control(d) == "on" for d in ("usb1", "1-1", "1-1.2", "1-1.3", "1-1.4"))
    assert (root / "module/usbcore/parameters/autosuspend").read_text().strip() == "-1"
    assert "alle 5 USB-Geräte bleiben immer an" in out
    # Wieder einschaltbar: nur WLAN-Stick und Touch bleiben wach
    (root / "module/usbcore/parameters/autosuspend").write_text("2\n")
    out = subprocess.run(["bash", str(script)], env={**os.environ, "WAGE_SYS_ROOT": str(root), "WAGE_USB_AUTOSUSPEND": "1"},
                         capture_output=True, text=True, check=True).stdout
    assert [control(d) for d in ("1-1.2", "1-1.3", "1-1.4")] == ["on", "on", "auto"]
    assert (root / "module/usbcore/parameters/autosuspend").read_text().strip() == "2"


def test_sound_settings_roundtrip_and_test(client):
    d = client.get("/api/v1/config/sound").json()
    assert d == {"enabled": True, "volume": 60, "games": True, "scale": True, "system": True}   # Vorgaben
    cfg = {"enabled": True, "volume": 35, "games": False, "scale": True, "system": False}
    assert client.post("/api/v1/config/sound", json=cfg).json()["ok"] is True
    assert client.get("/api/v1/config/sound").json() == cfg
    assert client.post("/api/v1/config/sound", json={**cfg, "volume": 150}).status_code == 422
    m = client.get("/api/v1/mode").json()
    assert m["sound"] == cfg and m["sound_test"] == ""
    assert client.post("/api/v1/config/sound/test").json()["ok"] is True
    assert client.get("/api/v1/mode").json()["sound_test"]                 # Kiosk spielt bei neuem Zeitpunkt


def test_sound_settings_parse():
    from common import sound
    assert sound.settings({"sound_volume": "abc", "sound_games": "0"}) == {
        "enabled": True, "volume": 60, "games": False, "scale": True, "system": True}
    assert sound.settings({"sound_volume": "500"})["volume"] == 100
    assert sound.settings(sound.to_values({"enabled": False, "volume": 20, "games": True, "scale": False,
                                           "system": True}))["enabled"] is False

def test_screen_recently_touched_keeps_screen_on():
    """Selbst erkannte Bedienung haelt den Bildschirm an, auch wenn die Datenbank (noch) Inaktivitaet meldet."""
    ss = _load_screen_save()
    cfg = {"power_save_after_minutes": "2"}
    assert ss.recently_touched(cfg, now_mono=1000.0, last_input_mono=1000.0 - 60) is True
    assert ss.recently_touched(cfg, now_mono=1000.0, last_input_mono=1000.0 - 121) is False
    assert ss.recently_touched({"power_save_after_minutes": "0"}, 1000.0, 999.0) is False
    assert ss.recently_touched(cfg, 1000.0, ss._last_input_mono) is False     # noch nie bedient


def test_screen_ddc_does_not_dim_after_wake(tmp_path, monkeypatch):
    """Kommt waehrend des langsamen Dimmens das Aufwachen, wird nicht mehr gedimmt (frueher: kurz schwarz)."""
    from screen.ddc import DdcDimmer
    box = {}

    def getvcp():
        with box["dim"]._cond:
            box["dim"]._want = False             # Touch weckt, waehrend ddcutil noch die Helligkeit liest
        return "VCP 10 C 80 100"

    responses = {"detect": (0, "Display 1\n   I2C bus:  /dev/i2c-20\n"), "getvcp": (0, getvcp), "setvcp": (0, "")}
    store, calls, restore = _ddc_setup(tmp_path, monkeypatch, responses)
    dim = box["dim"] = DdcDimmer(store)
    dim.apply(True)
    assert not [c for c in calls if "setvcp" in c]          # nicht gedimmt
    assert restore() is None and dim.pending_restore() is False
    # ohne Aufwachen wird normal gedimmt und der alte Wert gemerkt
    dim._want = None
    responses["getvcp"] = (0, lambda: "VCP 10 C 80 100")
    dim.apply(True)
    assert calls[-1][-2:] == ["10", "0"] and dim.pending_restore() is True


PROC_DEVICES = """I: Bus=0019 Vendor=0001 Product=0001 Version=0100
N: Name="pwr_button"
H: Handlers=kbd event0
B: PROP=0
B: EV=3
B: KEY=10000000000000 0

I: Bus=0000 Vendor=0000 Product=0000 Version=0000
N: Name="vc4-hdmi-0"
H: Handlers=kbd event1
B: PROP=20
B: EV=100017
B: KEY=1000 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0
B: REL=0

I: Bus=0003 Vendor=222a Product=0001 Version=0110
N: Name="ILITEK ILITEK-TP"
H: Handlers=mouse0 event4
B: PROP=2
B: EV=1b
B: KEY=400 0 0 0 0 0
B: ABS=260800000000003
B: MSC=10

I: Bus=0003 Vendor=1a86 Product=e5e3 Version=0110
N: Name="wch.cn USB2IIC_CTP_CONTROL"
H: Handlers=mouse1 event5
B: PROP=0
B: EV=1b
B: KEY=1f0000 0 0 0 0
B: ABS=3
B: MSC=10

I: Bus=0003 Vendor=046d Product=c52b Version=0111
N: Name="Logitech USB Receiver Consumer Control"
H: Handlers=kbd event6
B: PROP=0
B: EV=1f
B: KEY=3f000303ff 0 0 483ffff17aff32d bfd4444600000000 1 130f938b17c000 677bfad941dfed 9ed68000004400 10000002
B: REL=1040
B: ABS=100000000
B: MSC=10
"""


def test_inputdev_parses_proc_devices():
    from common import inputdev
    devs = {d["name"]: d for d in inputdev.parse_proc_devices(PROC_DEVICES, bits=64)}
    assert devs["ILITEK ILITEK-TP"]["kind"] == "touch" and devs["ILITEK ILITEK-TP"]["events"] == ["event4"]
    assert devs["wch.cn USB2IIC_CTP_CONTROL"]["kind"] == "touch"       # meldet sich als absolute Maus (x/y + Tasten)
    assert devs["pwr_button"]["kind"] is None and devs["vc4-hdmi-0"]["kind"] is None
    assert devs["Logitech USB Receiver Consumer Control"]["kind"] is None   # nur Lautstaerke-Achse
    assert inputdev.classify({inputdev.Codes.EV_KEY: [inputdev.Codes.BTN_TOUCH]}) == "touch"


def test_screen_diagnostics_and_activity(client, tmp_path, monkeypatch):
    from backend import api_hardware_config as hw
    from backend.database import db_cursor
    proc = tmp_path / "devices"
    proc.write_text(PROC_DEVICES)
    boot = tmp_path / "config.txt"
    boot.write_text("dtparam=i2c_arm=on\n#dtoverlay=vc4-kms-dsi-7inch\ndtoverlay=vc4-kms-v3d\ndisplay_auto_detect=1\n")
    monkeypatch.setattr(hw, "PROC_INPUT", proc)
    monkeypatch.setattr(hw, "BOOT_CONFIGS", (tmp_path / "fehlt.txt", boot))
    d = client.get("/api/v1/screen/diagnostics").json()
    kinds = {x["name"]: x["kind"] for x in d["devices"]}
    assert kinds["ILITEK ILITEK-TP"] == "touch" and "ILITEK" in d["raw"]
    assert d["boot_config"] == ["dtoverlay=vc4-kms-v3d", "display_auto_detect=1"]   # auskommentierte Zeilen nicht
    assert client.post("/api/v1/screen/activity").json()["ok"] is True
    with db_cursor() as (_, cur):
        assert cur.execute("SELECT value FROM app_state WHERE key='last_activity_at'").fetchone()[0]


def test_run_from_earlier_scale_boot_without_time_stays_unknown(client):
    """Lauf aus einem frueheren Start der Waage ohne Messzeit (nach Neustart nachgereicht): nicht der gerade
    aktiven Person zuschreiben, sondern 'Unbekannt' mit Hinweis. Laeufe des aktuellen Starts wie bisher."""
    from backend.api_runs import UNKNOWN_TIME_NOTE
    import time
    b = client.post("/api/v1/persons", json={"name": "B", "activate": True}).json()["person_id"]
    time.sleep(0.5)
    hb = {"device_id": "waage-01", "boot_id": 8, "firmware_version": "t", "queue_depth": 1}
    client.post("/api/v1/runs/heartbeat", json=hb)                          # Waage ist neu gestartet (Boot 8)
    client.post("/api/v1/runs", json=run_payload(1, boot_id=7, event_id="waage-01-7-1"))       # aus Boot 7, ohne age_ms
    client.post("/api/v1/runs", json=run_payload(2, boot_id=7, event_id="waage-01-7-2", age_ms=200))  # Alter bekannt
    client.post("/api/v1/runs", json=run_payload(3, boot_id=8, event_id="waage-01-8-3"))       # aktueller Start
    runs = {r["run_number"]: r for r in client.get("/api/v1/runs?limit=10").json()["runs"]}
    assert runs[1]["person_id"] == 1 and runs[1]["note"] == UNKNOWN_TIME_NOTE
    assert runs[2]["person_id"] == b and runs[3]["person_id"] == b and runs[3]["note"] == ""
    # ohne Heartbeat-Boot (aeltere Firmware/erster Kontakt): wie bisher
    client.post("/api/v1/runs", json=run_payload(1, device_id="waage-02", boot_id=3, event_id="waage-02-3-1"))
    other = next(r for r in client.get("/api/v1/runs?limit=10").json()["runs"] if r["device_id"] == "waage-02")
    assert other["person_id"] == b
