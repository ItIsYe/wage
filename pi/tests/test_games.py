"""Spiele-Modus und Spieldienst: Raumlogik, Umschalten, Beitritt, Live-Verbindungen."""
import json
import time

import pytest

from common import mode as mode_mod
from games.rooms import MAX_PLAYERS, JoinError, Room


# --- Raumlogik --------------------------------------------------------------------------------
def test_room_join_rules():
    r = Room("ABCD")
    p = r.join("abcd", "  Anna  Lena ")
    assert p.name == "Anna Lena" and r.by_token(p.token) is p
    with pytest.raises(JoinError, match="Raumcode"):
        r.join("WXYZ", "Ben")
    with pytest.raises(JoinError, match="Namen"):
        r.join("ABCD", "   ")
    with pytest.raises(JoinError, match="zu lang"):
        r.join("ABCD", "x" * 17)
    # gleicher Name: vergeben, solange verbunden; danach Platz wieder einnehmen (Punkte bleiben)
    p.connected, p.score = True, 7
    with pytest.raises(JoinError, match="vergeben"):
        r.join("ABCD", "anna lena")
    p.connected = False
    old_token = p.token
    again = r.join("ABCD", "ANNA LENA")
    assert again is p and again.score == 7 and again.token != old_token and r.by_token(old_token) is None
    for i in range(MAX_PLAYERS - 1):
        r.join("ABCD", f"Spieler {i}")
    with pytest.raises(JoinError, match="voll"):
        r.join("ABCD", "Zu viel")
    assert len(r.public()["players"]) == MAX_PLAYERS and "I" not in Room().code and "O" not in Room().code


# --- Betriebsart ------------------------------------------------------------------------------
def test_mode_resets_after_reboot(monkeypatch):
    monkeypatch.setattr(mode_mod, "current_boot_id", lambda: "boot-1")
    assert mode_mod.effective_mode({}) == "scale"
    assert mode_mod.effective_mode({"pi_mode": "games", "pi_mode_boot": "boot-1"}) == "games"
    assert mode_mod.effective_mode({"pi_mode": "games", "pi_mode_boot": "boot-0"}) == "scale"   # nach Neustart
    assert mode_mod.effective_mode({"pi_mode": "quatsch"}) == "scale"
    assert mode_mod.wifi_qr_text("Wage;Spiele", 'pa:ss"1') == 'WIFI:T:WPA;S:Wage\\;Spiele;P:pa\\:ss\\"1;;'
    assert mode_mod.validate_games_wifi("wage-net", "12345678", "wage-net")
    assert mode_mod.validate_games_wifi("Spiele", "kurz", "wage-net")
    assert mode_mod.validate_games_wifi("Spiele", "12345678", "wage-net") is None


def test_mode_api_and_guards(client, monkeypatch):
    from backend import api_mode
    monkeypatch.setattr(api_mode, "_games_service_ok", lambda: True)
    m = client.get("/api/v1/mode").json()
    assert m["mode"] == "scale" and m["games_wifi"]["ssid"] == "Wage-Spiele"
    pw = m["games_wifi"]["password"]
    assert len(pw) == 8 and pw.isdigit() and client.get("/api/v1/mode").json()["games_wifi"]["password"] == pw
    assert m["games_service_ok"] is None
    m = client.post("/api/v1/mode", json={"mode": "games"}).json()
    assert m["mode"] == "games" and m["games_service_ok"] is True and "Spiele-WLAN" in m["message"]
    assert client.post("/api/v1/mode", json={"mode": "party"}).status_code == 400
    # im Spiele-Modus ist der Stick belegt: kein WLAN-Wechsel, kein Test
    base = "/api/v1/config/network"
    client.post(base, json={"ap_password": "geheim123"})
    n = client.post(f"{base}/wifi", json={"ssid": "Home Wlan", "password": "12345678"}).json()["network"]["id"]
    assert client.post(f"{base}/wifi/{n}/connect").status_code == 409
    assert client.post(f"{base}/wifi/test", json={"ssid": "Home Wlan", "password": "12345678"}).status_code == 409
    # Spiele-WLAN aendern
    assert client.post("/api/v1/mode/games-wifi", json={"ssid": "wage-net", "password": "12345678"}).status_code == 400
    r = client.post("/api/v1/mode/games-wifi", json={"ssid": "Party", "password": "partypass"}).json()
    assert r["games_wifi"]["ssid"] == "Party" and r["games_wifi"]["qr_text"] == "WIFI:T:WPA;S:Party;P:partypass;;"
    client.post("/api/v1/mode", json={"mode": "scale"})
    assert client.post(f"{base}/wifi/{n}/connect").status_code == 200
    assert client.get("/games").status_code == 200


def test_screen_stays_on_in_games_mode(monkeypatch):
    import importlib
    from datetime import datetime, timedelta, timezone
    ss = importlib.import_module("screen.screen_save")
    monkeypatch.setattr(mode_mod, "current_boot_id", lambda: "b1")
    old = (datetime.now(timezone.utc) - timedelta(minutes=30)).isoformat()
    cfg = {"power_save_after_minutes": "1", "auto_shutdown_after_minutes": "10", "last_activity_at": old,
           "pi_mode": "games", "pi_mode_boot": "b1"}
    assert ss.decide(cfg, 10_000) == (False, True)     # Bildschirm an; nach langer Ruhe trotzdem aus
    cfg["last_activity_at"] = datetime.now(timezone.utc).isoformat()
    assert ss.decide(cfg, 10_000) == (False, False)


# --- Spieldienst ------------------------------------------------------------------------------
@pytest.fixture()
def games(client, monkeypatch):
    """Spieldienst mit der Test-Datenbank; Spiele-Modus an."""
    from fastapi.testclient import TestClient
    from games import service
    monkeypatch.setattr(service, "WATCH_SECONDS", 0.05)
    monkeypatch.setattr(service, "HOST_ANY", True)        # TestClient ist nicht localhost
    monkeypatch.setattr(service, "get_pi_addresses", lambda: [
        {"kind": "ap", "ip": "192.168.50.1"}, {"kind": "wifi", "ip": "192.168.1.150"}])
    service.hub.__init__()
    client.post("/api/v1/mode", json={"mode": "games"})
    with TestClient(service.app) as gc:
        for _ in range(100):
            if service.hub.room:
                break
            time.sleep(0.02)
        yield gc, service


def _recv(ws, type_):
    for _ in range(20):
        msg = json.loads(ws.receive_text())
        if msg["type"] == type_:
            return msg
    raise AssertionError(f"keine Nachricht {type_}")


def test_games_join_lobby_and_reconnect(games, client):
    gc, service = games
    code = service.hub.room.code
    with gc.websocket_connect("/ws/host") as host:
        st = _recv(host, "state")
        assert st["room"]["code"] == code and st["room"]["players"] == []
        # Spiele-WLAN laeuft (noch) nicht -> Adresse im Haus-WLAN, nie die des Waage-WLANs
        assert st["join"]["url"] == f"http://192.168.1.150:8001/?code={code}"
        assert [g["id"] for g in st["games"]][:1] == ["quiz"]
        assert gc.post("/api/join", json={"code": "ZZZZ", "name": "Anna"}).status_code == 400
        r = gc.post("/api/join", json={"code": code.lower(), "name": "Anna"}).json()
        token = r["token"]
        with gc.websocket_connect(f"/ws/play?token={token}") as phone:
            me = _recv(phone, "state")
            assert me["you"]["name"] == "Anna" and me["you"]["connected"]
            st = _recv(host, "state")
            while not st["room"]["players"] or not st["room"]["players"][0]["connected"]:
                st = _recv(host, "state")
        # Handy weg -> als getrennt markiert, Wiedereintritt mit gleichem Token
        st = _recv(host, "state")
        while st["room"]["players"][0]["connected"]:
            st = _recv(host, "state")
        with gc.websocket_connect(f"/ws/play?token={token}") as phone:
            assert _recv(phone, "state")["you"]["name"] == "Anna"
        with gc.websocket_connect("/ws/play?token=falsch") as phone:
            assert _recv(phone, "invalid")
        # Spieler entfernen
        host.send_text(json.dumps({"action": "kick", "player": r["player_id"]}))
        st = _recv(host, "state")
        while st["room"]["players"]:
            st = _recv(host, "state")
    assert gc.get("/qr.svg", params={"text": "WIFI:T:WPA;S:x;P:12345678;;"}).text.startswith("<?xml")


def test_games_end_mode_closes_room(games, client):
    gc, service = games
    code = service.hub.room.code
    token = gc.post("/api/join", json={"code": code, "name": "Ben"}).json()["token"]
    with gc.websocket_connect("/ws/host") as host, gc.websocket_connect(f"/ws/play?token={token}") as phone:
        _recv(phone, "state")
        host.send_text(json.dumps({"action": "end_mode"}))
        assert _recv(phone, "closed")["message"].startswith("Der Spiele-Modus")
        assert _recv(host, "mode")["mode"] == "scale"
    assert client.get("/api/v1/mode").json()["mode"] == "scale" and service.hub.room is None
    assert gc.post("/api/join", json={"code": code, "name": "Ben"}).status_code == 409


def test_games_blocks_scale_wifi_and_remote_host(games, monkeypatch):
    gc, service = games
    monkeypatch.setattr(service, "from_scale_wifi", lambda ip: True)
    r = gc.post("/api/join", json={"code": service.hub.room.code, "name": "Cem"})
    assert r.status_code == 403 and "Waage-WLAN" in r.json()["detail"]
    monkeypatch.setattr(service, "HOST_ANY", False)
    with gc.websocket_connect("/ws/host") as host:
        assert _recv(host, "denied")
