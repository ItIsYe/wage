"""Spiele-Modus und Spieldienst: Raumlogik, Umschalten, Beitritt, Live-Verbindungen."""
import json
import time

import pytest

from common import mode as mode_mod
from games.rooms import MAX_PLAYERS, JoinError, Room
from datetime import UTC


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


def test_room_same_device_gets_place_back():
    # Handy erkannt (MAC): sofort zurueck, auch wenn die alte Verbindung noch als verbunden gilt
    r = Room("ABCD")
    p = r.join("ABCD", "Anna", device="aa:bb:cc:00:00:01")
    p.connected, p.score = True, 300
    old_token = p.token
    again = r.join("ABCD", "anna", device="aa:bb:cc:00:00:01")
    assert again is p and again.score == 300 and again.token != old_token
    assert r.by_device("aa:bb:cc:00:00:01") is p and r.by_device(None) is None and r.by_device("x") is None
    # anderes Geraet: Name bleibt vergeben, solange der Spieler verbunden ist
    with pytest.raises(JoinError, match="vergeben"):
        r.join("ABCD", "Anna", device="aa:bb:cc:00:00:02")
    with pytest.raises(JoinError, match="vergeben"):
        r.join("ABCD", "Anna")
    # getrennt: wie bisher darf ein anderes Geraet den Platz einnehmen und wird dann wiedererkannt
    p.connected = False
    assert r.join("ABCD", "Anna", device="aa:bb:cc:00:00:02") is p and p.device == "aa:bb:cc:00:00:02"
    # ohne bekannte MAC bleibt die gemerkte erhalten
    p.connected = False
    assert r.join("ABCD", "Anna") is p and p.device == "aa:bb:cc:00:00:02"


def test_device_of_reads_arp_table(tmp_path):
    from games.service import device_of
    arp = tmp_path / "arp"
    arp.write_text(
        "IP address       HW type     Flags       HW address            Mask     Device\n"
        "192.168.60.23    0x1         0x2         AA:BB:CC:DD:EE:FF     *        wlan1\n"
        "192.168.60.24    0x1         0x0         00:00:00:00:00:00     *        wlan1\n"
        "192.168.1.40     0x1         0x2         11:22:33:44:55:66     *        wlan0\n")
    assert device_of("192.168.60.23", str(arp)) == "aa:bb:cc:dd:ee:ff"
    assert device_of("::ffff:192.168.60.23", str(arp)) == "aa:bb:cc:dd:ee:ff"
    assert device_of("192.168.1.40", str(arp)) is None        # Haus-WLAN: Repeater koennen MACs teilen
    assert device_of("testclient", str(arp)) is None
    assert device_of("192.168.60.24", str(arp)) is None       # unvollstaendiger Eintrag
    assert device_of("192.168.60.99", str(arp)) is None
    assert device_of("192.168.60.23", str(tmp_path / "fehlt")) is None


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
    monkeypatch.setattr(api_mode, "games_service_ok", lambda: True)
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
    assert r["games_wifi"]["band"] == "5"                                   # Standard 5 GHz
    r = client.post("/api/v1/mode/games-wifi", json={"band": "2.4"}).json()
    assert r["games_wifi"]["band"] == "2.4" and r["games_wifi"]["ssid"] == "Party"   # Rest bleibt
    assert client.post("/api/v1/mode/games-wifi", json={"band": "6"}).status_code == 400
    client.post("/api/v1/mode", json={"mode": "scale"})
    assert client.post(f"{base}/wifi/{n}/connect").status_code == 200
    assert client.get("/games").status_code == 200


def test_screen_stays_on_in_games_mode(monkeypatch):
    import importlib
    from datetime import datetime, timedelta
    ss = importlib.import_module("screen.screen_save")
    monkeypatch.setattr(mode_mod, "current_boot_id", lambda: "b1")
    old = (datetime.now(UTC) - timedelta(minutes=30)).isoformat()
    cfg = {"power_save_after_minutes": "1", "auto_shutdown_after_minutes": "10", "last_activity_at": old,
           "pi_mode": "games", "pi_mode_boot": "b1"}
    assert ss.decide(cfg, 10_000) == (False, True)     # Bildschirm an; nach langer Ruhe trotzdem aus
    cfg["last_activity_at"] = datetime.now(UTC).isoformat()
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


class _DeadSocket:
    """Verbindung eines eingeschlafenen Handys: Senden geht ins Leere, Schliessen wartet auf eine Antwort, die nie
    kommt (mit uvicorn 0.30.6 bis zu 20 s)."""
    def __init__(self):
        self.closed = False

    async def send_text(self, text):
        pass

    async def close(self, *args, **kwargs):
        import asyncio
        await asyncio.sleep(5)
        self.closed = True


def test_reconnect_does_not_wait_for_dead_connection(games):
    # Handy wacht auf und verbindet sich neu, waehrend der Pi noch die tote alte Verbindung haelt: frueher bekam
    # es erst nach dem Schliessen der alten (bis 20 s) seinen Stand
    gc, service = games
    code = service.hub.room.code
    r = gc.post("/api/join", json={"code": code, "name": "Schlaf"}).json()
    service.hub.sockets[r["player_id"]] = _DeadSocket()
    service.hub.room.players[r["player_id"]].connected = True
    t0 = time.monotonic()
    with gc.websocket_connect(f"/ws/play?token={r['token']}") as phone:
        me = _recv(phone, "state")
        assert me["you"]["connected"] and time.monotonic() - t0 < 2
        # Lebenszeichen: das Handy fragt, ob die Verbindung noch lebt
        phone.send_text(json.dumps({"action": "ping"}))
        assert _recv(phone, "pong")


def test_same_phone_rejoins_by_name_and_whoami(games, monkeypatch):
    # Bildschirm war aus, Browser hat den Zugang verloren (z.B. Anmeldefenster neu): dasselbe Handy (MAC) kommt mit
    # seinem Namen sofort wieder rein, ein anderes Geraet nicht
    gc, service = games
    code = service.hub.room.code
    mac = {"value": "aa:bb:cc:00:00:07"}
    monkeypatch.setattr(service, "device_of", lambda ip, *a: mac["value"])
    assert gc.get("/api/whoami").json() == {}
    r = gc.post("/api/join", json={"code": code, "name": "Mia"}).json()
    assert gc.get("/api/whoami").json() == {"name": "Mia", "code": code}
    with gc.websocket_connect(f"/ws/play?token={r['token']}") as old_phone:
        _recv(old_phone, "state")
        mac["value"] = "aa:bb:cc:00:00:08"
        assert gc.get("/api/whoami").json() == {}
        other = gc.post("/api/join", json={"code": code, "name": "mia"})
        assert other.status_code == 400 and "vergeben" in other.json()["detail"]
        mac["value"] = "aa:bb:cc:00:00:07"
        again = gc.post("/api/join", json={"code": code, "name": "mia"})
        assert again.status_code == 200 and again.json()["player_id"] == r["player_id"]
        assert _recv(old_phone, "replaced")
    with gc.websocket_connect(f"/ws/play?token={again.json()['token']}") as phone:
        assert _recv(phone, "state")["you"]["name"] == "Mia"
    with gc.websocket_connect(f"/ws/play?token={r['token']}") as stale:
        assert _recv(stale, "invalid")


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


# --- Quiz ---------------------------------------------------------------------------------------
QUESTIONS = [
    {"id": "c1", "type": "choice", "cat": "Test", "q": "Hauptstadt von Australien?",
     "options": ["Canberra", "Sydney", "Melbourne", "Perth"]},
    {"id": "e1", "type": "estimate", "cat": "Test", "q": "Wie hoch ist die Zugspitze?", "answer": 2962, "unit": "m"},
]


def _quiz_room(n=3):
    r = Room("QUIZ")
    ps = [r.join("QUIZ", f"P{i}") for i in range(n)]
    for p in ps:
        p.connected = True
    return r, ps


def test_quiz_choice_scoring_and_early_reveal():
    import random
    from games.quiz import Quiz
    r, (a, b, c) = _quiz_room()
    q = Quiz(r, {"count": "5", "seconds": "20", "kind": "choice"}, now=100.0, questions=QUESTIONS,
             rng=random.Random(1))
    assert q.count == 5 and len(q.rounds) == 1 and q.phase == "question"
    right = q.rounds[0]["correct"]
    assert q.rounds[0]["shown"][right] == "Canberra"
    wrong = (right + 1) % 4
    assert q.on_player(a.id, {"answer": right}, 100.0)          # sofort richtig: volle Punkte
    assert not q.on_player(a.id, {"answer": wrong}, 101.0)      # nur eine Antwort
    assert not q.on_player(b.id, {"answer": 7}, 101.0)          # ungueltig
    assert q.on_player(b.id, {"answer": right}, 110.0)          # nach halber Zeit
    assert not q.tick(111.0)                                    # c fehlt noch
    assert q.on_player(c.id, {"answer": wrong}, 112.0)
    assert q.tick(112.1) and q.phase == "reveal"                # alle haben geantwortet -> aufloesen
    assert q.round_points == {a.id: 1000, b.id: 750, c.id: 0}
    hv = q.host_view(112.1)
    assert hv["counts"][right] == 2 and hv["correct_text"] == "Canberra" and hv["round"][0]["name"] == "P0"
    pv = q.player_view(c.id, 112.1)
    assert pv["my_correct"] is False and pv["my_points"] == 0 and pv["me"]["place"] == 3
    assert q.tick(112.1 + 12) and q.phase == "final" and q.finished
    assert [x["name"] for x in q.host_view(130)["ranking"]] == ["P0", "P1", "P2"]
    assert q.points() == {a.id: 1000, b.id: 750, c.id: 0}


def test_quiz_estimate_ranking_ties_and_timeout():
    import random
    from games.quiz import Quiz
    r, (a, b, c) = _quiz_room()
    c.connected = False                                         # getrennt: wird nicht erwartet
    q = Quiz(r, {"kind": "estimate", "seconds": "15"}, now=0.0, questions=QUESTIONS, rng=random.Random(2))
    assert q.on_player(a.id, {"estimate": "2.962"}, 1.0)        # deutsch mit Tausenderpunkt, exakt
    assert not q.on_player(b.id, {"estimate": "viel"}, 1.0)
    assert not q.tick(5.0)
    assert q.tick(15.1) and q.phase == "reveal"                 # Zeit abgelaufen
    assert q.round_points == {a.id: 1000 + 250}
    assert q.host_view(16)["correct_text"] == "2.962 m"
    # Gleichstand: gleiche Punkte
    q2 = Quiz(r, {"kind": "estimate"}, now=0.0, questions=QUESTIONS, rng=random.Random(2))
    c.connected = True
    q2.on_player(a.id, {"estimate": 3000}, 1)
    q2.on_player(b.id, {"estimate": "2924"}, 1)
    q2.on_player(c.id, {"estimate": "5000"}, 1)
    q2.tick(2)
    assert q2.round_points == {a.id: 1000, b.id: 1000, c.id: 500}


def test_quiz_host_skip_and_catalog_valid():
    import random
    from games.quiz import Quiz, load_questions
    r, (a, _, _) = _quiz_room()
    q = Quiz(r, {"kind": "mixed", "count": "5"}, now=0.0, questions=QUESTIONS, rng=random.Random(3))
    assert q.on_host({"cmd": "next"}, 1.0) and q.phase == "reveal"     # vorzeitig aufloesen
    assert q.on_host({"cmd": "next"}, 2.0) and q.phase == "question" and q.index == 1
    # Startkatalog: Pflichtfelder, eindeutige IDs, Auswahlfragen mit 4 verschiedenen Antworten
    qs = load_questions()
    assert len(qs) >= 60 and len({x["id"] for x in qs}) == len(qs)
    for x in qs:
        assert x["q"] and x["type"] in ("choice", "estimate")
        if x["type"] == "choice":
            assert len(x["options"]) == 4 and len(set(x["options"])) == 4
        else:
            assert isinstance(x["answer"], (int, float))
    mixed = Quiz(r, {"count": "20"}, now=0.0, rng=random.Random(4))
    kinds = [x["type"] for x in mixed.rounds]
    assert len(kinds) == 20 and 3 <= kinds.count("estimate") <= 7


def test_quiz_through_service(games):
    gc, service = games
    code = service.hub.room.code
    t1 = gc.post("/api/join", json={"code": code, "name": "Anna"}).json()["token"]
    t2 = gc.post("/api/join", json={"code": code, "name": "Ben"}).json()["token"]
    with gc.websocket_connect("/ws/host") as host, \
            gc.websocket_connect(f"/ws/play?token={t1}") as p1, gc.websocket_connect(f"/ws/play?token={t2}") as p2:
        _recv(p1, "state"), _recv(p2, "state")
        host.send_text(json.dumps({"action": "start_game", "game": "gibtsnicht"}))
        assert "nächsten Schritte" in _recv(host, "notice")["message"]
        host.send_text(json.dumps({"action": "start_game", "game": "quiz",
                                   "options": {"count": 5, "seconds": 15, "kind": "choice"}}))
        st = _recv(host, "state")
        while st["game_id"] != "quiz":
            st = _recv(host, "state")
        assert st["game"]["phase"] == "question" and st["game"]["total"] == 5 and len(st["game"]["options"]) == 4
        assert st["room"]["phase"] == "game"
        # beide antworten richtig -> Aufloesung
        right = service.hub.game.rounds[0]["correct"]
        for ws in (p1, p2):
            pv = _recv(ws, "state")
            while not pv.get("game"):
                pv = _recv(ws, "state")
            ws.send_text(json.dumps({"action": "game", "answer": right}))
        st = _recv(host, "state")
        while st["game"]["phase"] != "reveal":
            st = _recv(host, "state")
        assert st["game"]["answered"] == 2 and len(st["game"]["round"]) == 2
        # Pi-Bildschirm: weiter, dann Spiel beenden -> Punkte in die Gesamtwertung
        host.send_text(json.dumps({"action": "game", "cmd": "next"}))
        st = _recv(host, "state")
        while st["game"]["phase"] != "question":
            st = _recv(host, "state")
        assert st["game"]["index"] == 2
        host.send_text(json.dumps({"action": "end_game"}))
        st = _recv(host, "state")
        while st["game_id"]:
            st = _recv(host, "state")
        assert st["room"]["phase"] == "lobby"
        scores = {p["name"]: p["score"] for p in st["room"]["players"]}
        assert sum(scores.values()) == sum(service.hub.last_result["points"].values()) and max(scores.values()) >= 500


# --- Duelle: 4 gewinnt, Tic-Tac-Toe ------------------------------------------------------------
def test_connect4_win_detection_and_points():
    import random
    from games.board import ConnectFour
    r, (a, b, c) = _quiz_room()
    g = ConnectFour(r, {"players": [a.id, b.id], "rounds": 1}, now=0.0, rng=random.Random(5))
    assert set(g.duelists) == {a.id, b.id}
    first, second = g.duelists[g.turn], g.duelists[1 - g.turn]
    assert not g.on_player(second, {"move": 3}, 1)               # nicht dran
    assert not g.on_player(c.id, {"move": 3}, 1)                 # Zuschauer
    # erster Spieler baut senkrecht in Spalte 0, zweiter wirft in Spalte 1
    for _ in range(3):
        assert g.on_player(first, {"move": 0}, 1)
        assert g.on_player(second, {"move": 1}, 1)
    assert g.board[5][0] and g.board[5][1] and g.board[2][0] == 0
    assert g.on_player(first, {"move": 0}, 1)
    assert g.phase == "final" and g.finished
    v = g.host_view(2)
    assert v["match_winner"] == first and sorted(v["win_line"]) == [[2, 0], [3, 0], [4, 0], [5, 0]]
    assert g.points() == {first: 500 + 500}
    pv = g.player_view(c.id, 2)
    assert pv["seat"] is None and not pv["your_turn"] and pv["legal"] == []


def test_connect4_diagonal_and_full_column():
    import random
    from games.board import ConnectFour
    r, (a, b, _) = _quiz_room()
    g = ConnectFour(r, {"players": [a.id, b.id]}, now=0.0, rng=random.Random(1))
    # Brett direkt vorbereiten: Diagonale fuer Spieler 1 bis auf den letzten Stein
    g.board = [[0] * 7 for _ in range(6)]
    for col, height in ((0, 1), (1, 2), (2, 3), (3, 3)):
        for k in range(height):
            g.board[5 - k][col] = 2
    g.board[5][0] = g.board[4][1] = g.board[3][2] = 1
    g.turn = 0
    assert g._move(3, 1.0) and g.phase == "final"
    assert sorted(g.win_line) == [(2, 3), (3, 2), (4, 1), (5, 0)]
    g2 = ConnectFour(r, {"players": [a.id, b.id]}, now=0.0)
    for rr in range(6):
        g2.board[rr][6] = 1
    assert 6 not in g2.legal_moves() and not g2._move(6, 1.0)


def test_tictactoe_best_of_three_with_draw_and_timeout():
    import random
    from games.board import ROUND_PAUSE_SECONDS, TURN_SECONDS, TicTacToe
    r, (a, b, _) = _quiz_room()
    g = TicTacToe(r, {"players": [a.id, b.id], "rounds": 3}, now=0.0, rng=random.Random(2))
    assert g.mode == 3

    def play(moves):
        for m in moves:
            assert g.on_player(g.duelists[g.turn], {"move": m}, 1.0)

    starter = g.duelists[g.turn]
    play([0, 3, 1, 4, 2])                                        # Starter gewinnt oben
    assert g.phase == "round_over" and g.wins[g.duelists.index(starter)] == 1
    assert g.tick(1.0 + ROUND_PAUSE_SECONDS) and g.phase == "play" and g.duelists[g.turn] != starter  # Wechsel
    play([0, 1, 2, 4, 3, 5, 7, 6, 8])                            # Unentschieden
    assert g.phase == "round_over" and g.round_winner is None
    assert g.on_host({"cmd": "next"}, 2.0) and g.round == 3
    # Zeit abgelaufen: Zufallszug
    before = sum(cell != 0 for row in g.board for cell in row)
    assert g.tick(2.0 + TURN_SECONDS + 0.1)
    assert sum(cell != 0 for row in g.board for cell in row) == before + 1 and g.host_view(40)["auto_move"]
    pts = g.points()
    assert pts[starter] == 500 + 200 and sum(pts.values()) == 500 + 400


def test_duel_through_service(games):
    gc, service = games
    code = service.hub.room.code
    tokens = [gc.post("/api/join", json={"code": code, "name": n}).json()["token"] for n in ("Anna", "Ben")]
    with gc.websocket_connect("/ws/host") as host, gc.websocket_connect(f"/ws/play?token={tokens[0]}") as p1, \
            gc.websocket_connect(f"/ws/play?token={tokens[1]}") as p2:
        _recv(p1, "state"), _recv(p2, "state")
        st = _recv(host, "state")
        while sum(p["connected"] for p in st["room"]["players"]) < 2:
            st = _recv(host, "state")
        ids = [p["id"] for p in st["room"]["players"]]
        host.send_text(json.dumps({"action": "start_game", "game": "tictactoe", "options": {"players": ids}}))
        st = _recv(host, "state")
        while st["game_id"] != "tictactoe":
            st = _recv(host, "state")
        g = st["game"]
        assert g["rows"] == 3 and g["phase"] == "play" and {p["name"] for p in g["players"]} == {"Anna", "Ben"}
        mover = p1 if g["turn"] == ids[0] else p2
        mover.send_text(json.dumps({"action": "game", "move": 4}))
        st = _recv(host, "state")
        while st["game"]["board"][1][1] == 0:
            st = _recv(host, "state")
        assert st["game"]["last"] == [1, 1] and st["game"]["turn"] != g["turn"]



# --- Kombi-Spiele mit der Waage ------------------------------------------------------------------
def _wait_phase(ws, phase):
    for _ in range(50):
        st = _recv(ws, "state")
        if st.get("game") and st["game"].get("phase") == phase:
            return st
    raise AssertionError(f"Phase {phase} kam nicht")


class FakeScale:
    def __init__(self):
        self.people = [{"id": 2, "name": "Anna"}, {"id": 3, "name": "Opa"}]
        self.active = 1
        self.activations = []
        self.runs = []          # (id, person_id, time_ms)
        self.online = True

    def persons(self):
        return list(self.people)

    def create_person(self, name):
        hit = next((p for p in self.people if p["name"].lower() == name.lower()), None)
        if hit:
            return hit["id"]
        pid = max(p["id"] for p in self.people) + 1
        self.people.append({"id": pid, "name": name})
        return pid

    def active_person(self):
        return self.active

    def activate(self, pid):
        self.active = pid
        self.activations.append(pid)

    def last_run_id(self):
        return max((r[0] for r in self.runs), default=0)

    def add_run(self, time_ms, person=None):
        self.runs.append((self.last_run_id() + 1, self.active if person is None else person, time_ms))

    def new_run(self, after, pid, since=None):
        for rid, person, t in self.runs:
            if rid > after and person == pid:
                best = min((x[2] for x in self.runs if x[1] == pid and x[0] < rid), default=None)
                return {"id": rid, "time_ms": t, "best_before": best}
        return None

    def scale_online(self):
        return self.online


def test_wheel_link_spin_and_run():
    import random
    from games.scale_games import SPIN_SECONDS, Wheel
    r, (a, b, c) = _quiz_room()
    store = FakeScale()
    store.active = 3
    w = Wheel(r, {"pool": "all"}, now=0.0, store=store, rng=random.Random(7))
    assert w.phase == "link"
    pv = w.player_view(a.id, 0)
    assert pv["phase"] == "link" and [p["name"] for p in pv["persons"]] == ["Anna", "Opa"]
    assert w.on_player(a.id, {"link": 2}, 0)                     # Anna waehlt "Anna"
    assert not w.on_player(b.id, {"link": 2}, 0)                 # schon vergeben
    assert not w.on_player(b.id, {"link": 99}, 0)                # gibt es nicht
    assert w.on_player(b.id, {"link_new": True}, 0)              # legt "P1" neu an
    assert r.players[b.id].person_id == 4 and w.phase == "link"
    assert w.host_view(0)["ready"] is False                      # c fehlt noch
    assert w.on_host({"cmd": "start"}, 0) and w.phase == "ready" # Spielleitung startet ohne c
    assert {s["id"] for s in w.host_view(0)["segments"]} == {a.id, b.id}
    assert w.on_host({"cmd": "spin"}, 1.0) and w.phase == "spin"
    hv = w.host_view(1.0)
    assert hv["target"] in (a.id, b.id) and hv["spin_ms"] == int(SPIN_SECONDS * 1000) and len(hv["segments"]) == 2
    assert w.tick(1.0 + SPIN_SECONDS) and w.phase == "go"
    target_person = r.players[w.target].person_id
    assert store.active == target_person
    store.add_run(5000, person=3)                                # Lauf einer anderen Person zaehlt nicht
    assert not w.tick(7.0)
    store.add_run(4321)
    assert w.tick(8.0) and w.phase == "result"
    assert w.host_view(8)["result"]["time"] == "4,32 s" and w.host_view(8)["result"]["best"]
    w.finish()
    assert store.active == 3                                     # vorher aktive Person zurueck


def test_wheel_last3_pool():
    import random
    from games.scale_games import Wheel
    r = Room("WHEE")
    ps = [r.join("WHEE", f"S{i}") for i in range(5)]
    for i, p in enumerate(ps):
        p.connected, p.person_id, p.score = True, 10 + i, i * 100
    w = Wheel(r, {"pool": "last3"}, now=0.0, store=FakeScale(), rng=random.Random(1))
    assert w.phase == "ready"                                    # alle schon zugeordnet
    assert {s["id"] for s in w.host_view(0)["segments"]} == {ps[0].id, ps[1].id, ps[2].id}


def _wheel_turn(w, store, now, ms=4000, skip=False):
    """Einmal drehen und den Lauf des Ausgelosten abwarten (oder ueberspringen); gibt den Ausgelosten zurueck."""
    from games.scale_games import SPIN_SECONDS
    assert w.on_host({"cmd": "spin"}, now)
    target = w.target
    assert w.tick(now + SPIN_SECONDS) and w.phase == "go"
    if skip:
        assert w.on_host({"cmd": "skip"}, now + SPIN_SECONDS + 1) and w.phase == "ready"
    else:
        store.add_run(ms)
        assert w.tick(now + SPIN_SECONDS + 1) and w.phase == "result"
    return target


def test_wheel_player_who_ran_stays_off_until_everyone_had_a_turn():
    import random
    from games.scale_games import Wheel
    r = Room("WHEE")
    ps = [r.join("WHEE", f"S{i}") for i in range(4)]
    for i, p in enumerate(ps):
        p.connected, p.person_id = True, 10 + i
    store = FakeScale()
    w = Wheel(r, {"pool": "all"}, now=0.0, store=store, rng=random.Random(3))
    hv = w.host_view(0)
    assert (hv["round"], hv["open"], hv["total"]) == (1, 4, 4)
    # uebersprungen: bleibt auf dem Rad
    skipped = _wheel_turn(w, store, 0.0, skip=True)
    assert skipped in {seg["id"] for seg in w.host_view(10)["segments"]} and w.host_view(10)["open"] == 4
    # vier Laeufe: jeder genau einmal, das Rad wird jedes Mal kleiner
    seen = []
    for k in range(4):
        sizes = len(w.host_view(20 + k * 10)["segments"]) if w.phase == "ready" else None
        seen.append(_wheel_turn(w, store, 20.0 + k * 10))
        assert len(w.candidates) == 4 - k and seen[-1] in w.candidates
        assert sizes in (None, 4 - k)
    assert sorted(seen) == sorted(p.id for p in ps)
    hv = w.host_view(70)
    assert (hv["round"], hv["open"]) == (1, 0)
    # alle waren dran: naechstes Drehen beginnt Runde 2 mit allen
    _wheel_turn(w, store, 80.0)
    assert w.round == 2 and len(w.candidates) == 4 and w.host_view(90)["open"] == 3


def test_wheel_last3_skips_players_who_ran():
    import random
    from games.scale_games import Wheel
    r = Room("WHEE")
    ps = [r.join("WHEE", f"S{i}") for i in range(5)]
    for i, p in enumerate(ps):
        p.connected, p.person_id, p.score = True, 10 + i, i * 100
    store = FakeScale()
    w = Wheel(r, {"pool": "last3"}, now=0.0, store=store, rng=random.Random(1))
    first = _wheel_turn(w, store, 0.0)
    assert first in {ps[0].id, ps[1].id, ps[2].id}
    # die 3 Letzten unter denen, die noch nicht dran waren
    expected = [p.id for p in ps if p.id != first][:3]
    w.phase = "ready"
    assert {seg["id"] for seg in w.host_view(10)["segments"]} == set(expected)


def test_scale_duel_order_points_and_skip():
    import random
    from games.scale_games import DUEL_WIN, RESULT_SECONDS, ScaleDuel
    r, (a, b, c) = _quiz_room()
    a.person_id, b.person_id = 2, 3
    store = FakeScale()
    d = ScaleDuel(r, {"players": [a.id, b.id]}, now=0.0, store=store, rng=random.Random(3))
    assert d.phase == "turn"                                     # beide zugeordnet: sofort los
    first, second = d.duelists
    assert store.active == r.players[first].person_id
    store.add_run(6000)
    assert d.tick(1.0) and d.phase == "between"
    assert d.host_view(1.0)["players"][0]["time"] == "6,00 s"
    assert d.tick(1.0 + RESULT_SECONDS) and d.phase == "turn" and store.active == r.players[second].person_id
    store.add_run(5500)
    assert d.tick(10.0) and d.phase == "final" and d.winner == second
    assert d.points() == {second: DUEL_WIN}
    assert d.player_view(c.id, 10)["playing"] is False
    # Zweiter kommt nicht: Spielleitung ueberspringt -> Erster gewinnt
    d2 = ScaleDuel(r, {"players": [a.id, b.id]}, now=0.0, store=store, rng=random.Random(3))
    store.add_run(7000)
    d2.tick(1.0)
    assert d2.on_host({"cmd": "next"}, 2.0) and d2.phase == "turn"
    assert d2.on_host({"cmd": "skip"}, 3.0) and d2.phase == "final" and d2.winner == d2.duelists[0]


def test_wheel_through_service_with_real_runs(games, client, monkeypatch):
    from games import scale_base, scale_wheel
    monkeypatch.setattr(scale_wheel, "SPIN_SECONDS", 0.05)
    monkeypatch.setattr(scale_base, "POLL_SECONDS", 0.0)
    gc, service = games
    code = service.hub.room.code
    client.post("/api/v1/persons", json={"name": "Anna"})
    before = client.get("/api/v1/persons").json()["active_person_id"]
    token = gc.post("/api/join", json={"code": code, "name": "Anna"}).json()["token"]
    with gc.websocket_connect("/ws/host") as host, gc.websocket_connect(f"/ws/play?token={token}") as phone:
        _recv(phone, "state")
        host.send_text(json.dumps({"action": "start_game", "game": "wheel", "options": {"pool": "all"}}))
        pv = _recv(phone, "state")
        while not (pv.get("game") and pv["game"]["phase"] == "link"):
            pv = _recv(phone, "state")
        anna = next(p["id"] for p in pv["game"]["persons"] if p["name"] == "Anna")
        phone.send_text(json.dumps({"action": "game", "link": anna}))
        _wait_phase(host, "ready")
        host.send_text(json.dumps({"action": "game", "cmd": "spin"}))
        _wait_phase(host, "go")
        assert client.get("/api/v1/persons").json()["active_person_id"] == anna
        # die Waage meldet einen Lauf -> landet bei Anna und im Spiel
        client.post("/api/v1/runs/heartbeat", json={"device_id": "waage-01", "boot_id": 1, "firmware_version": "x"})
        r = client.post("/api/v1/runs", json={
            "protocol_version": 1, "device_id": "waage-01", "boot_id": 1, "run_number": 1, "event_id": "w-1-1",
            "time_ms": 3456, "start_weight_g": 330.0, "status": "ok", "firmware_version": "x", "queue_depth": 0})
        assert r.status_code in (200, 201)
        st = _wait_phase(host, "result")
        assert st["game"]["result"]["time"] == "3,46 s" and st["game"]["result"]["name"] == "Anna"
        host.send_text(json.dumps({"action": "end_game"}))
        st = _recv(host, "state")
        while st["game_id"]:
            st = _recv(host, "state")
    assert client.get("/api/v1/persons").json()["active_person_id"] == before


# --- Stadt-Land-Fluss ---------------------------------------------------------------------------
def test_slf_scoring_stop_and_review():
    import random
    from games.slf import STOP_SECONDS, StadtLandFluss, starts_with
    assert starts_with("Ägypten", "A") and starts_with(" oslo", "O") and not starts_with("", "A")
    r, (a, b, c) = _quiz_room()
    g = StadtLandFluss(r, {"rounds": 3, "seconds": 60, "categories": "classic"}, now=0.0, rng=random.Random(1))
    g.letter = "B"                                          # fuer den Test festlegen
    assert g.phase == "write" and len(g.categories) == 6
    assert g.on_player(a.id, {"answers": ["Berlin", "Belgien", "", "", "", ""]}, 1)
    assert not g.on_player(a.id, {"answers": ["Berlin", "Belgien", "", "", "", ""]}, 2)   # nichts Neues
    assert not g.on_player(a.id, {"stop": True}, 3)          # noch nicht alles ausgefuellt
    g.on_player(a.id, {"answers": ["Berlin", "Belgien", "Bode", "Bert", "Bär", "Bäcker"]}, 4)
    g.on_player(b.id, {"answers": ["berlin", "Bulgarien", "Mosel", "Bernd", "", "Busfahrer"]}, 4)
    g.on_player(c.id, {"answers": ["Bonn", "", "", "", "Biene", ""]}, 4)
    assert g.on_player(a.id, {"stop": True}, 10)
    assert g.deadline == 10 + STOP_SECONDS and g.host_view(10)["stopped_by"] == "P0"
    assert not g.tick(10 + STOP_SECONDS)                     # kurze Gnadenfrist fuer letzte Eingaben
    assert g.tick(10 + STOP_SECONDS + 1.5) and g.phase == "review"
    e = {x["name"]: x for x in g.host_view(21)["entries"]}       # Kategorie "Stadt"
    assert e["P0"]["double"] and e["P1"]["double"] and not e["P2"]["double"]
    # Spielleitung: Bonn ist ungueltig (z.B. Tippfehler), Mosel war automatisch ungueltig (M)
    assert g.on_host({"cmd": "toggle", "player": c.id}, 21) and not g.host_view(21)["entries"][2]["valid"]
    for _ in range(6):
        g.on_host({"cmd": "next"}, 22)
    assert g.phase == "round_end"
    # Stadt: P0/P1 doppelt 5, Bonn ungueltig. Land: Belgien/Bulgarien je 10. Fluss: nur Bode 20.
    # Name: Bert/Bernd je 10. Tier: Baer/Biene je 10. Beruf: Baecker/Busfahrer je 10.
    assert g.round_points == {a.id: 5 + 10 + 20 + 10 + 10 + 10, b.id: 5 + 10 + 10 + 10, c.id: 10}
    assert g.on_host({"cmd": "next"}, 23) and g.phase == "write" and g.round == 2


class _FakeDictionary:
    """Kleines Woerterbuch fuer die Tests (wie pyspellchecker: in / correction, klein geschrieben)."""
    WORDS = {"tulpe", "tiger", "taube", "tischler", "toaster"}

    def __contains__(self, w):
        return w in self.WORDS

    def correction(self, w):
        from games.spelling import distance
        near = [x for x in self.WORDS if distance(x, w) <= 1]
        return near[0] if near else w


@pytest.fixture()
def fake_dictionary():
    from games import spelling
    spelling.set_checker(_FakeDictionary())
    yield
    spelling.set_checker(None)


def test_spelling_similar_and_hint(fake_dictionary):
    from games import spelling
    assert spelling.similar("Tulpe", "Tullpe") and spelling.similar("Hamburg", "Hambrug")   # doppelt / vertauscht
    assert spelling.similar("Bär", "Baer") and spelling.similar("new york", "New-York")
    assert not spelling.similar("Hund", "Hand") and not spelling.similar("Rom", "Rot")       # kurze Woerter exakt
    assert not spelling.similar("Tulpe", "Tulpenbaum") and not spelling.similar("", "Tulpe")
    assert spelling.hint("Tullpe") == "Tulpe" and spelling.hint("tullpe") == "tulpe"
    assert spelling.hint("Tulpe") is None and spelling.hint("Detmold") is None and spelling.hint("Tuc") is None
    assert spelling.hint("Bunte Tullpe") == "Bunte Tulpe"
    # zwei verschiedene Tippfehler desselben Worts: ueber das Woerterbuch gleich, ohne Woerterbuch nicht
    assert spelling.same_answer("Tullpe", "Tulpee") and not spelling.same_answer("Tullpe", "Tulpee", use_dictionary=False)


def test_slf_typo_counts_as_double_and_can_be_split(fake_dictionary):
    import random
    from games.slf import POINTS_DOUBLE, POINTS_UNIQUE, StadtLandFluss
    r = Room("SLFT")
    ps = [r.join("SLFT", n) for n in ("Anna", "Ben", "Carla", "Dora")]
    for p in ps:
        p.connected = True
    g = StadtLandFluss(r, {"rounds": 3, "categories": "classic"}, now=0.0, rng=random.Random(1))
    g.letter = "T"
    tier = g.categories.index("Tier")
    answers = {"Anna": "Tulpe", "Ben": "Tullpe", "Carla": "Tigre", "Dora": "tulpe"}
    for p in ps:
        row = [""] * len(g.categories)
        row[tier] = answers[p.name]
        g.on_player(p.id, {"answers": row}, 1)
    g.on_host({"cmd": "next"}, 2)                          # Schreiben beenden
    for _ in range(tier):
        g.on_host({"cmd": "next"}, 3)
    assert g.review_index == tier
    e = {x["name"]: x for x in g.host_view(3)["entries"]}
    assert e["Anna"]["double"] and e["Ben"]["double"] and e["Dora"]["double"] and not e["Carla"]["double"]
    # Ben: Variante von "Tulpe" (der Hinweis steckt schon darin, kein zweiter aus dem Woerterbuch)
    assert e["Ben"]["same_as"] == "Tulpe" and e["Ben"]["can_split"] and e["Ben"]["hint"] is None
    assert e["Dora"]["same_as"] is None and not e["Dora"]["can_split"] and e["Anna"]["same_as"] is None
    # Carla allein mit Tippfehler: Vorschlag aus dem Woerterbuch, Punkte unveraendert
    assert e["Carla"]["hint"] == "Tiger" and e["Carla"]["same_as"] is None
    assert g._score_round()[ps[1].id] == POINTS_DOUBLE
    # Spielleitung: "nicht gleich" -> Ben zaehlt einmalig, Anna und Dora bleiben doppelt (exakt gleich)
    assert g.on_host({"cmd": "split", "player": ps[1].id}, 4)
    e = {x["name"]: x for x in g.host_view(4)["entries"]}
    assert not e["Ben"]["double"] and e["Ben"]["separate"] and e["Ben"]["can_split"] and e["Anna"]["double"]
    pts = g._score_round()
    assert pts[ps[1].id] == POINTS_UNIQUE and pts[ps[0].id] == POINTS_DOUBLE and pts[ps[2].id] == POINTS_UNIQUE
    assert not g.on_host({"cmd": "split", "player": ps[2].id}, 5)   # Tiger ist mit niemandem zusammengefasst
    assert g.on_host({"cmd": "split", "player": ps[1].id}, 5)       # "doch gleich"
    assert g._score_round()[ps[1].id] == POINTS_DOUBLE


def test_slf_no_dictionary_for_names(fake_dictionary):
    import random
    from games.slf import StadtLandFluss
    r = Room("SLFN")
    a, b = r.join("SLFN", "Anna"), r.join("SLFN", "Ben")
    g = StadtLandFluss(r, {"rounds": 3, "categories": "classic"}, now=0.0, rng=random.Random(1))
    g.letter = "T"
    name = g.categories.index("Name")
    for p, ans in ((a, "Tullpe"), (b, "Tulpee")):
        row = [""] * len(g.categories)
        row[name] = ans
        g.on_player(p.id, {"answers": row}, 1)
    g.on_host({"cmd": "next"}, 2)
    for _ in range(name):
        g.on_host({"cmd": "next"}, 3)
    e = {x["name"]: x for x in g.host_view(3)["entries"]}
    assert e["Anna"]["hint"] is None and not e["Anna"]["double"]    # kein Woerterbuch bei Namen


def test_real_dictionary_hints():
    pytest.importorskip("spellchecker")
    from spellchecker import SpellChecker
    from games import spelling
    spelling.set_checker(SpellChecker(language="de", distance=1))
    try:
        assert spelling.hint("Tullpe") == "Tulpe" and spelling.hint("Fankreich") == "Frankreich"
        assert spelling.hint("Elefnat") == "Elefant" and spelling.hint("Tulpe") is None
    finally:
        spelling.set_checker(None)


def _slf_review(names, rows, letter="B"):
    """SLF-Runde mit festen Antworten bis zur Pruefung der ersten Kategorie (Stadt)."""
    import random
    from games.slf import StadtLandFluss
    r = Room("VOTE")
    ps = [r.join("VOTE", n) for n in names]
    for p in ps:
        p.connected = True
    g = StadtLandFluss(r, {"rounds": 3, "categories": "classic"}, now=0.0, rng=random.Random(1))
    g.letter = letter
    for p, row in zip(ps, rows):
        if row is not None:
            g.on_player(p.id, {"answers": row + [""] * (len(g.categories) - len(row))}, 1)
    g.on_host({"cmd": "next"}, 2)
    assert g.phase == "review" and g.review_index == 0
    return g, ps


def test_slf_vote_majority_of_others(fake_dictionary):
    g, (a, b, c, d) = _slf_review(["Anna", "Ben", "Carla", "Dora"],
                                  [["Berlin"], ["Bonn"], ["Bremen"], ["Mosel"]])
    # 4 Spieler: 3 andere -> raus ab 2 Stimmen
    assert g.on_player(b.id, {"vote": a.id, "out": True}, 3)
    assert g._valid(a.id, 0) and {e["name"]: e for e in g.host_view(3)["entries"]}["Anna"]["votes"] == 1
    assert not g.on_player(b.id, {"vote": a.id, "out": True}, 3)        # doppelt gestimmt: nichts Neues
    assert g.on_player(c.id, {"vote": a.id, "out": True}, 3)
    assert not g._valid(a.id, 0)
    e = {x["name"]: x for x in g.host_view(3)["entries"]}
    assert (e["Anna"]["votes"], e["Anna"]["needed"], e["Anna"]["valid"]) == (2, 2, False)
    assert g.on_player(c.id, {"vote": a.id, "out": False}, 3) and g._valid(a.id, 0)   # Stimme zurueck
    # nicht erlaubt: eigene Antwort, automatisch raus (falscher Buchstabe), leer
    assert not g.on_player(a.id, {"vote": a.id, "out": True}, 3)
    assert not g.on_player(a.id, {"vote": d.id, "out": True}, 3) and e["Dora"]["auto_out"]
    # Handy-Ansicht: was man abstimmen kann und wie man gestimmt hat
    pv = {x["name"]: x for x in g.player_view(b.id, 3)["entries"]}
    assert pv["Anna"]["votable"] and pv["Anna"]["my_vote"] and not pv["Ben"]["votable"] and not pv["Dora"]["votable"]
    # Punkte: Anna raus (2 Stimmen) -> Ben und Carla je 10, Anna 0
    g.on_player(d.id, {"vote": a.id, "out": True}, 3)
    pts = g._score_round()
    assert pts[a.id] == 0 and pts[b.id] == 10 and pts[c.id] == 10 and pts[d.id] == 0


def test_slf_vote_tie_stays_and_host_decides(fake_dictionary):
    g, (a, b, c) = _slf_review(["Anna", "Ben", "Carla"], [["Berlin"], ["Bonn"], ["Bremen"]])
    # 3 Spieler: 2 andere -> Gleichstand (1:1) bleibt, raus erst mit beiden
    assert g.on_player(b.id, {"vote": a.id, "out": True}, 3) and g._valid(a.id, 0)
    assert g.on_player(c.id, {"vote": a.id, "out": True}, 3) and not g._valid(a.id, 0)
    # Spielleitung entscheidet um, gilt vor der Abstimmung; nochmal antippen dreht es wieder
    assert g.on_host({"cmd": "toggle", "player": a.id}, 4) and g._valid(a.id, 0)
    assert {e["name"]: e for e in g.host_view(4)["entries"]}["Anna"]["by_host"]
    assert g.on_host({"cmd": "toggle", "player": a.id}, 4) and not g._valid(a.id, 0)
    # Fertig-Meldung: Bildschirm zeigt, wie viele durch sind
    assert g.on_player(a.id, {"vote_done": True}, 5) and g.on_player(b.id, {"vote_done": True}, 5)
    hv = g.host_view(5)
    assert (hv["voters_done"], hv["voters"]) == (2, 3) and g.player_view(a.id, 5)["vote_done"]
    assert g.on_player(a.id, {"vote_done": False}, 5) and g.host_view(5)["voters_done"] == 1
    # naechste Kategorie: Fertig-Meldungen gelten je Kategorie
    g.on_host({"cmd": "next"}, 6)
    assert g.review_index == 1 and g.host_view(6)["voters_done"] == 0


def test_slf_vote_only_for_players_of_the_round(fake_dictionary):
    g, (a, b, late) = _slf_review(["Anna", "Ben", "Spaet"], [["Berlin"], ["Bonn"], None])
    assert not g.on_player(late.id, {"vote": a.id, "out": True}, 3)       # hat nicht mitgeschrieben
    assert not g.player_view(late.id, 3)["can_vote"]
    # 2 Spieler der Runde: 1 anderer -> eine Stimme reicht
    assert g.on_player(b.id, {"vote": a.id, "out": True}, 3) and not g._valid(a.id, 0)
    # Abstimmen geht nur beim Pruefen
    for _ in range(6):
        g.on_host({"cmd": "next"}, 4)
    assert g.phase == "round_end" and not g.on_player(a.id, {"vote": b.id, "out": True}, 5)


def test_slf_final_after_rounds():
    import random
    from games.slf import StadtLandFluss
    r, (a, _, _) = _quiz_room()
    g = StadtLandFluss(r, {"rounds": 3}, now=0.0, rng=random.Random(2))
    for rnd in range(3):
        g.on_player(a.id, {"answers": [g.letter + "x"] * 6}, 1)
        g.on_host({"cmd": "next"}, 2)                        # Schreiben vorzeitig beenden
        for _ in range(6):
            g.on_host({"cmd": "next"}, 3)
        if rnd < 2:
            g.on_host({"cmd": "next"}, 4)
    assert g.phase == "final" and g.points()[a.id] == 3 * 6 * 20
    assert len(set(g.letters)) == 3


# --- Montagsmaler -------------------------------------------------------------------------------
def test_draw_judge_and_round():
    import random
    from games.draw import DRAWER_PER_GUESS, Montagsmaler, judge
    assert judge("giraffe", "Giraffe") == "right" and judge("Girafe", "Giraffe") == "right"
    assert judge("Giraf", "Giraffe") == "close" and judge("Hund", "Giraffe") == "wrong"
    assert judge("Baer", "Bär") == "right" and judge("Ei", "Ei") == "right" and judge("Eis", "Ei") == "wrong"
    r, (a, b, c) = _quiz_room()
    g = Montagsmaler(r, {"seconds": 60, "turns": 1}, now=0.0, words=["Giraffe", "Haus", "Baum", "Auto", "Hund", "Ei"],
                     rng=random.Random(3))
    assert g.phase == "choose" and g.drawer == a.id and len(g.order) == 3
    pv = g.player_view(a.id, 0)
    assert len(pv["choices"]) == 3 and "choices" not in g.player_view(b.id, 0)
    word = pv["choices"][0]
    assert g.on_player(a.id, {"choose": 0}, 1) and g.phase == "draw" and g.word == word
    assert g.pop_events() == [{"kind": "clear"}]
    assert "word" in g.player_view(a.id, 2) and "word" not in g.player_view(b.id, 2)
    assert set(g.host_view(2)["hint"].replace(" ", "")) == {"_"}
    # Striche: neue Linie, Fortsetzung, ungueltig
    assert not g.on_player(a.id, {"stroke": {"id": 1, "c": 2, "w": 1, "p": [10, 10, 20, 20]}}, 3)
    g.on_player(a.id, {"stroke": {"id": 1, "p": [30, 30]}}, 3)
    g.on_player(a.id, {"stroke": {"id": 2, "p": [5]}}, 3)
    ev = g.pop_events()
    assert [e["start"] for e in ev] == [True, False] and ev[0]["c"] == 2
    assert g.strokes == [{"id": 1, "c": 2, "w": 1, "p": [10, 10, 20, 20, 30, 30]}]
    # Raten: falsch (fuer alle sichtbar), knapp (nur fuer den Ratenden), richtig
    g.on_player(b.id, {"guess": "Katze"}, 4)
    g.on_player(b.id, {"guess": word[:-1] + ("x" if word[-1] != "x" else "y") + "zz"}, 4)
    assert g.on_player(b.id, {"guess": word.upper()}, 4)
    ev = g.pop_events()
    assert ev[0] == {"kind": "feed", "name": "P1", "text": "Katze"} and ev[-1]["right"]
    assert not g.on_player(b.id, {"guess": word}, 5)                 # nur einmal
    assert g.player_view(b.id, 5)["my_points"] > 300
    assert not g.on_player(a.id, {"guess": word}, 5)                 # Maler raet nicht
    assert g.on_player(c.id, {"guess": word}, 30)
    assert g.tick(30.1) and g.phase == "reveal"                     # alle haben geraten
    assert g.total[a.id] == 2 * DRAWER_PER_GUESS and g.host_view(31)["word"] == word
    assert g.on_host({"cmd": "next"}, 32) and g.phase == "choose" and g.drawer == b.id


def test_draw_skips_absent_drawer_and_timeouts():
    import random
    from games.draw import CHOOSE_SECONDS, Montagsmaler
    r, (a, b, c) = _quiz_room()
    g = Montagsmaler(r, {"seconds": 60}, now=0.0, words=["Haus", "Baum", "Auto", "Hund", "Ei", "Ball", "Hut", "Uhr", "Zug"],
                     rng=random.Random(4))
    assert g.tick(CHOOSE_SECONDS) and g.phase == "draw"              # Wort automatisch
    b.connected = False
    assert g.tick(CHOOSE_SECONDS + 61) and g.phase == "reveal"       # Zeit um
    assert g.tick(CHOOSE_SECONDS + 61 + 8) and g.drawer == c.id      # b ist weg -> c malt


# --- Schiffe versenken --------------------------------------------------------------------------
def test_ships_fleet_rules_and_game():
    import random
    from games.ships import Battleship, random_fleet
    rng = random.Random(5)
    for n, sizes in ((8, [4, 3, 3, 2, 2]), (10, [5, 4, 3, 3, 2])):
        fleet = random_fleet(n, sizes, rng)
        assert sorted(len(s) for s in fleet) == sorted(sizes)
        cells = [c for s in fleet for c in s]
        assert len(cells) == len(set(cells))
        for i, s1 in enumerate(fleet):                              # beruehren sich nicht
            for s2 in fleet[i + 1:]:
                for x in s1:
                    for y in s2:
                        assert max(abs(x // n - y // n), abs(x % n - y % n)) > 1
    r, (a, b, c) = _quiz_room()
    g = Battleship(r, {"players": [a.id, b.id], "size": 8}, now=0.0, rng=random.Random(6))
    assert g.phase == "place" and g.n == 8
    before = g.fleets[0]
    assert g.on_player(a.id, {"shuffle": True}, 1) and g.fleets[0] != before
    assert not g.on_player(c.id, {"ready": True}, 1)                 # Zuschauer
    g.on_player(a.id, {"ready": True}, 2)
    assert not g.on_player(a.id, {"shuffle": True}, 2)               # bereit = fest
    g.on_player(b.id, {"ready": True}, 3)
    assert g.phase == "play"
    assert "my_fleet" not in g.player_view(c.id, 3) and g.player_view(a.id, 3)["my_fleet"] == g.fleets[0]
    assert "fleets" not in g.host_view(3)                             # Aufstellung bleibt geheim
    shooter = g.turn
    other_cells = {x for s in g.fleets[1 - shooter] for x in s}
    miss = next(x for x in range(64) if x not in other_cells)
    hit = next(iter(other_cells))
    pid = g.duelists[shooter]
    assert g.on_player(pid, {"shot": hit}, 4) and g.turn == shooter   # Treffer: nochmal
    assert not g.on_player(pid, {"shot": hit}, 4)                     # schon beschossen
    assert g.on_player(pid, {"shot": miss}, 5) and g.turn == 1 - shooter
    # Gegner versenkt alles -> gewinnt
    pid2 = g.duelists[1 - shooter]
    for x in sorted({y for s in g.fleets[shooter] for y in s}):
        g.on_player(pid2, {"shot": x}, 6)
    assert g.phase == "final" and g.winner == 1 - shooter and g.points() == {pid2: 1000}
    assert "fleets" in g.host_view(7)                                 # am Ende aufgedeckt


def test_ships_timeouts():
    import random
    from games.ships import PLACE_SECONDS, TURN_SECONDS, Battleship
    r, (a, b, _) = _quiz_room()
    g = Battleship(r, {"players": [a.id, b.id]}, now=0.0, rng=random.Random(7))
    assert g.tick(PLACE_SECONDS) and g.phase == "play"
    t = PLACE_SECONDS
    assert g.tick(t + TURN_SECONDS + 0.1) and g.auto_shot and len(g.shots[0]) + len(g.shots[1]) == 1


def test_draw_strokes_reach_screen_live(games):
    gc, service = games
    code = service.hub.room.code
    t1 = gc.post("/api/join", json={"code": code, "name": "Anna"}).json()["token"]
    t2 = gc.post("/api/join", json={"code": code, "name": "Ben"}).json()["token"]
    with gc.websocket_connect("/ws/host") as host, gc.websocket_connect(f"/ws/play?token={t1}") as p1, \
            gc.websocket_connect(f"/ws/play?token={t2}") as p2:
        _recv(p1, "state"), _recv(p2, "state")
        st = _recv(host, "state")
        while sum(p["connected"] for p in st["room"]["players"]) < 2:
            st = _recv(host, "state")
        host.send_text(json.dumps({"action": "start_game", "game": "draw", "options": {"seconds": 60}}))
        st = _wait_phase(host, "choose")
        drawer = p1 if st["game"]["drawer_name"] == "Anna" else p2
        drawer.send_text(json.dumps({"action": "game", "choose": 1}))
        _wait_phase(host, "draw")
        drawer.send_text(json.dumps({"action": "game", "stroke": {"id": 7, "c": 1, "w": 0, "p": [1, 2, 3, 4]}}))
        ev = _recv(host, "game_event")["event"]
        while ev["kind"] != "stroke":
            ev = _recv(host, "game_event")["event"]
        assert ev == {"kind": "stroke", "id": 7, "p": [1, 2, 3, 4], "start": True, "c": 1, "w": 0}
        # Die Zeichnung steht nicht mehr in jedem Zustand ...
        assert "strokes" not in service.hub.game.host_view(time.monotonic())
        # ... ein neu verbundener Bildschirm bekommt sie einmal als "sync"
        with gc.websocket_connect("/ws/host") as host2:
            assert "games" not in _recv(host2, "state")             # Spieleauswahl nur in der Lobby
            ev = _recv(host2, "game_event")["event"]
            assert ev["kind"] == "sync" and ev["strokes"] == [{"id": 7, "c": 1, "w": 0, "p": [1, 2, 3, 4]}]


# --- LEDs und OLED im Spiele-Modus ------------------------------------------------------------
def test_light_for_phases():
    from games.lights import light_for, same
    assert light_for("", None, 100) == {"effect": "lobby"}
    cd = light_for("quiz", {"phase": "question", "remaining_ms": 12000, "duration_ms": 20000}, 100)
    assert cd == {"effect": "countdown", "end": 112.0, "duration": 20.0}
    assert same(cd, light_for("quiz", {"phase": "question", "remaining_ms": 11800, "duration_ms": 20000}, 100))
    assert not same(cd, light_for("quiz", {"phase": "question", "remaining_ms": 20000, "duration_ms": 20000}, 100))
    a = light_for("quiz", {"phase": "reveal", "index": 1}, 100)
    b = light_for("quiz", {"phase": "reveal", "index": 2}, 100)
    assert a["effect"] == "flash" and not same(a, b)
    assert light_for("wheel", {"phase": "spin", "spin_ms": 5000}, 100) == {"effect": "spin", "until": 105.0}
    assert light_for("scale_duel", {"phase": "turn", "at_scale": "p1"}, 100) == {"effect": "scale"}
    assert light_for("timebet", {"phase": "go", "at_scale": "p1"}, 100) == {"effect": "scale"}
    assert light_for("buzzer", {"phase": "armed", "go_in_ms": 3000}, 100) == {"effect": "buzzer", "go": 103.0}
    assert same(light_for("buzzer", {"phase": "armed", "go_in_ms": 3000}, 100),
                light_for("buzzer", {"phase": "go", "go_since_ms": 100}, 103.1))
    assert light_for("timebet", {"phase": "bet", "remaining_ms": 5000, "duration_ms": 40000}, 100)["effect"] == "countdown"
    assert light_for("slf", {"phase": "review"}, 100) == {"effect": "game"}
    assert light_for("ships", {"phase": "final"}, 100) == {"effect": "party"}


def test_led_game_frames():
    from leds.game_lights import GameLightState, current_light, frame, strip_frame
    n = 40
    for light in ({"effect": "lobby"}, {"effect": "game"}, {"effect": "scale"}, {"effect": "party"},
                  {"effect": "spin", "until": 200}, {"effect": "unbekannt"}, None):
        px = frame(light, n, 100.0)
        assert len(px) == n and all(len(p) == 3 and all(0 <= c <= 255 for c in p) for p in px)
    # Countdown: Balken wird kuerzer, Farbe gruen -> rot
    full = frame({"effect": "countdown", "end": 120, "duration": 20}, n, 100.0)
    half = frame({"effect": "countdown", "end": 110, "duration": 20}, n, 100.0)
    lit = lambda px: sum(1 for p in px if max(p) > 40)
    assert lit(full) == n and lit(half) == n // 2
    assert full[0][1] > full[0][0]                       # gruen
    late = frame({"effect": "countdown", "end": 100.5, "duration": 20}, n, 100.0)
    assert late[0][0] > late[0][1]                       # rot
    # jeder Streifen bekommt seinen eigenen Balken
    per = strip_frame({"effect": "countdown", "end": 110, "duration": 20}, [10, 10], 100.0)
    assert lit(per[:10]) == 5 and lit(per[10:]) == 5
    # Blitz: einmal pro neuem Schluessel, dann ruhig
    st = GameLightState()
    fl = {"effect": "flash", "key": "reveal:1", "at": 1}
    assert st.frame(fl, [n], 100.0)[0] == (255, 255, 255)
    assert max(st.frame(fl, [n], 102.0)[0]) < 255
    assert st.frame({**fl, "key": "reveal:2"}, [n], 103.0)[0] == (255, 255, 255)
    # Zustand aus app_state: nur im Spiele-Modus, alte Runde zaehlt nicht
    from datetime import datetime
    boot = mode_mod.current_boot_id()
    now = time.time()
    since = datetime.fromtimestamp(now - 30, UTC).isoformat()
    vals = {"pi_mode": "games", "pi_mode_boot": boot, "pi_mode_since": since,
            "games_light": json.dumps({"effect": "party", "at": now - 5})}
    assert current_light({**vals, "pi_mode": "scale"}, now) is None
    assert current_light(vals, now)["effect"] == "party"
    assert current_light({**vals, "games_light": json.dumps({"effect": "party", "at": now - 300})}, now) == {"effect": "lobby"}
    assert current_light({**vals, "games_light": "kaputt"}, now) == {"effect": "lobby"}


def test_oled_games_screen():
    pytest.importorskip("PIL")
    from PIL import Image, ImageDraw, ImageFont
    from oled import games_screen as gs
    join = {"code": "ABCD", "url": "http://192.168.60.1:8001/?code=ABCD", "url_short": "192.168.60.1:8001",
            "ssid": "Wage-Spiele", "password": "12345678", "wifi_active": True,
            "wifi_qr": "WIFI:T:WPA;S:Wage-Spiele;P:12345678;;"}
    assert gs.pages(join) == ["wifi", "url", "text"]
    assert gs.pages({**join, "wifi_active": False}) == ["url", "text"]
    assert gs.pages({}) == ["wait"]
    seen = []
    def make_qr(text):
        seen.append(text)
        return Image.new("1", (58, 58), 255)
    for t in (0, 4, 8):
        img = gs.render(Image, ImageDraw, ImageFont, (128, 64), join, t, make_qr)
        assert img.size == (128, 64) and img.getbbox() is not None
    assert seen == [join["wifi_qr"], join["url"]]
    assert gs.render(Image, ImageDraw, ImageFont, (128, 64), {}, 0, make_qr).getbbox() is not None
    # Daten aus app_state
    from datetime import datetime
    boot = mode_mod.current_boot_id()
    since = datetime.fromtimestamp(time.time() - 30, UTC).isoformat()
    vals = {"pi_mode": "games", "pi_mode_boot": boot, "pi_mode_since": since,
            "games_join": json.dumps({**join, "at": time.time() - 3})}
    assert gs.current_join(vals)["code"] == "ABCD"
    assert gs.current_join({**vals, "pi_mode": "scale"}) is None
    assert gs.current_join({**vals, "games_join": json.dumps({**join, "at": time.time() - 600})}) == {}


def test_service_publishes_light_and_join(games):
    gc, service = games
    from backend.database import get_connection

    def state(key):
        conn = get_connection()
        try:
            row = conn.execute("SELECT value FROM app_state WHERE key=?", (key,)).fetchone()
        finally:
            conn.close()
        return json.loads(row["value"]) if row else None

    code = service.hub.room.code
    for _ in range(100):
        if (state("games_join") or {}).get("code") == code and (state("games_light") or {}).get("effect"):
            break
        time.sleep(0.02)
    j = state("games_join")
    assert j["code"] == code and j["url"].endswith(f"?code={code}") and j["ssid"] and j["password"]
    assert state("games_light")["effect"] == "lobby"
    t1 = gc.post("/api/join", json={"code": code, "name": "Anna"}).json()["token"]
    with gc.websocket_connect("/ws/host") as host, gc.websocket_connect(f"/ws/play?token={t1}") as p1:
        _recv(p1, "state")
        st = _recv(host, "state")
        while not any(p["connected"] for p in st["room"]["players"]):
            st = _recv(host, "state")
        host.send_text(json.dumps({"action": "start_game", "game": "quiz", "options": {}}))
        _wait_phase(host, "question")
        for _ in range(100):
            if state("games_light")["effect"] == "countdown":
                break
            time.sleep(0.02)
        light = state("games_light")
        assert light["effect"] == "countdown" and light["end"] > time.time() and light["duration"] > 0


def test_mode_api_shows_join_and_qr(games, client):
    gc, service = games
    code = service.hub.room.code
    for _ in range(100):
        j = client.get("/api/v1/mode").json()["join"]
        if j and j.get("code") == code:
            break
        time.sleep(0.02)
    assert j["code"] == code and j["url"].endswith(f"?code={code}") and j["wifi_qr"].startswith("WIFI:")
    r = client.get("/api/v1/mode/qr.svg", params={"text": j["url"]})
    assert r.status_code == 200 and r.headers["content-type"].startswith("image/svg+xml") and b"<svg" in r.content
    assert client.get("/api/v1/mode/qr.svg", params={"text": ""}).status_code == 400
    client.post("/api/v1/mode", json={"mode": "scale"})
    assert client.get("/api/v1/mode").json()["join"] is None


def test_published_join_ignores_old_round():
    from datetime import datetime
    boot = mode_mod.current_boot_id()
    since = datetime.now(UTC).isoformat()
    base = {"pi_mode": "games", "pi_mode_boot": boot, "pi_mode_since": since}
    assert mode_mod.published_join(base) == {}
    assert mode_mod.published_join({**base, "games_join": json.dumps({"code": "ABCD", "at": time.time()})})["code"] == "ABCD"
    assert mode_mod.published_join({**base, "games_join": json.dumps({"code": "ABCD", "at": time.time() - 60})}) == {}
    assert mode_mod.published_join({**base, "pi_mode_boot": "anderer-start", "games_join": "{}"}) is None


# --- Partyspiele 1: Wer wuerde eher, Buzzer, Zeit-Wette ------------------------------------------------
def test_wwe_votes_majority_and_final():
    import random
    from games.party import MAJORITY_POINTS, WhoWouldRather, load_wwe
    assert len(load_wwe()) >= 60 and all(q.startswith("… ") and q.endswith("?") for q in load_wwe())
    r, (a, b, c) = _quiz_room()
    g = WhoWouldRather(r, {"rounds": 5, "seconds": 20}, now=0.0, questions=[f"… Frage {i}?" for i in range(8)],
                       rng=random.Random(2))
    assert g.phase == "question" and len(g.rounds) == 5
    assert not g.on_player(a.id, {"vote": "gibtsnicht"}, 1)
    assert g.on_player(a.id, {"vote": c.id}, 1) and g.on_player(b.id, {"vote": a.id}, 1)
    assert g.on_player(b.id, {"vote": c.id}, 2)                  # Stimme geaendert
    assert g.phase == "question"
    assert g.on_player(c.id, {"vote": a.id}, 2)                  # alle abgestimmt -> Aufloesung
    assert g.phase == "reveal"
    res = g.host_view(2)["result"]
    assert res["top"] == ["P2"] and res["top_votes"] == 2 and res["rows"][0]["votes"] == 2
    assert g.player_view(a.id, 2)["my_points"] == MAJORITY_POINTS and g.player_view(c.id, 2)["my_points"] == 0
    # Gleichstand: beide Meistgenannten zaehlen; Zeitablauf loest auf
    g.on_host({"cmd": "next"}, 3)
    g.on_player(a.id, {"vote": b.id}, 4)
    g.on_player(b.id, {"vote": a.id}, 4)
    assert g.tick(30)
    assert g.phase == "reveal" and sorted(g.result["top"]) == ["P0", "P1"]
    assert g.points() == {a.id: 2 * MAJORITY_POINTS, b.id: 2 * MAJORITY_POINTS}
    for t in range(3):
        g.on_host({"cmd": "next"}, 40 + t)
        g.on_host({"cmd": "next"}, 40 + t)
    g.on_host({"cmd": "next"}, 45)
    assert g.phase == "final" and g.finished
    f = g.host_view(50)
    assert f["ranking"][0]["points"] == 200 and f["most_named"] == ["P0", "P2"] and f["most_votes"] == 2


def test_buzzer_false_start_latency_and_scoring():
    import random
    from games.party import FALSE_START, PLACE_POINTS, Buzzer
    r, (a, b, c) = _quiz_room()
    g = Buzzer(r, {"rounds": 5}, now=0.0, rng=random.Random(3))
    assert g.phase == "armed" and 2 <= g.go_at <= 6 and g.wake_at() == g.go_at
    ev = g.pop_events()
    assert ev and ev[0]["kind"] == "ping" and sorted(ev[0]["to"]) == sorted([a.id, b.id, c.id])
    assert "go_in_ms" in g.host_view(0) and "go_in_ms" not in g.player_view(a.id, 0)
    g.on_player(b.id, {"pong": 0.0}, 0.2)                        # 200 ms Laufzeit hin und zurueck
    assert g.latency(b.id) == pytest.approx(0.1)
    assert g.on_player(c.id, {"buzz": True}, 1.0)                # zu frueh
    assert g.player_view(c.id, 1.0)["false_start"]
    assert not g.on_player(c.id, {"buzz": True}, 1.1)
    go = g.go_at
    assert g.tick(go) and g.phase == "go" and g.wake_at() is None
    assert g.on_player(a.id, {"buzz": True}, go + 0.30)
    assert g.on_player(b.id, {"buzz": True}, go + 0.35)          # 350 - 100 ms Laufzeit = 250 ms -> schneller
    assert g.phase == "result"                                   # alle durch (c Fehlstart)
    res = g.host_view(go + 1)["results"]
    assert [x["name"] for x in res] == ["P1", "P0", "P2"]
    assert res[0]["ms"] == 250 and res[0]["points"] == PLACE_POINTS[0] and res[2]["points"] == FALSE_START
    assert g.points() == {b.id: PLACE_POINTS[0], a.id: PLACE_POINTS[1], c.id: 0}     # nie unter 0
    # ohne Druck: nach dem Zeitfenster auswerten; nach dem Ergebnis automatisch weiter
    assert g.tick(go + 100) and g.phase == "armed" and g.round == 2
    assert g.tick(g.go_at) and g.phase == "go"
    assert g.tick(g.go_time + 3.1) and g.phase == "result" and g.results == []
    g.round = 5
    g.on_host({"cmd": "next"}, 200)
    f = g.host_view(200)
    assert f["phase"] == "final" and f["best"] == {"round": 1, "name": "P1", "ms": 250}


def _scale_people(store, room):
    for i, p in enumerate(room.players.values()):
        store.people.append({"id": 10 + i, "name": p.name})


def test_timebet_rounds_scoring_and_skip():
    import random
    from games.scale_games import BET_EXACT_BONUS, BET_POINTS, TimeBet, parse_seconds
    assert parse_seconds("5,2") == 5200 and parse_seconds("5.25 s") == 5250 and parse_seconds("12") == 12000
    assert parse_seconds("0") is None and parse_seconds("abc") is None and parse_seconds("9999") is None
    r, (a, b, c) = _quiz_room()
    store = FakeScale()
    _scale_people(store, r)
    store.person_stats = lambda pid: {"best": 4800, "last": 5100, "count": 3}
    g = TimeBet(r, {"rounds": 3}, now=0.0, store=store, rng=random.Random(4))
    assert g.phase == "link"
    for i, p in enumerate((a, b, c)):
        assert g.on_player(p.id, {"link": 10 + i}, 0)
    assert g.phase == "bet" and g.round == 1
    runner = g.runner
    others = [p for p in (a, b, c) if p.id != runner]
    v = g.host_view(0)
    assert v["best"] == "4,80 s" and v["last"] == "5,10 s" and v["remaining_ms"] == 40000
    assert not g.on_player(runner, {"bet": "5"}, 1)              # Laeufer wettet nicht
    assert not g.on_player(others[0].id, {"bet": "quatsch"}, 1)
    assert g.on_player(others[0].id, {"bet": "5,0"}, 1)
    assert g.phase == "bet"
    assert g.on_player(others[1].id, {"bet": "6"}, 2)            # alle getippt -> an die Waage
    assert g.phase == "go" and store.active == r.players[runner].person_id
    assert g.host_view(2)["at_scale"] == runner
    store.add_run(5050)
    assert g.tick(3) and g.phase == "result"
    rows = g.result["rows"]
    assert rows[0]["id"] == others[0].id and rows[0]["exact"] and rows[0]["points"] == BET_POINTS[0] + BET_EXACT_BONUS
    assert rows[1]["points"] == BET_POINTS[1] and rows[1]["diff_text"] == "0,95 s"
    assert g.player_view(others[1].id, 3)["mine"]["place"] == 2
    # naechster Lauf: anderer Laeufer; "Anderer Laeufer" waehlt neu ohne die Runde zu zaehlen
    assert g.tick(3 + 13) and g.phase == "bet" and g.round == 2 and g.runner != runner
    second = g.runner
    assert g.on_host({"cmd": "skip"}, 20) and g.round == 2 and g.runner not in (second,)
    assert g.on_host({"cmd": "next"}, 21) and g.phase == "go"       # Wetten schliessen
    store.add_run(7000)
    g.tick(22)
    g.on_host({"cmd": "next"}, 23)
    g.on_host({"cmd": "next"}, 24)
    store.add_run(6000)
    g.tick(25)
    g.on_host({"cmd": "next"}, 26)
    assert g.phase == "final" and g.finished and g.host_view(26)["ranking"][0]["points"] == BET_POINTS[0] + BET_EXACT_BONUS


def test_led_buzzer_frames():
    from leds.game_lights import frame
    armed = frame({"effect": "buzzer", "go": 105}, 10, 100.0)      # "Achtung": pink pulsierend, kein Gruen
    assert armed[0][0] > 0 and armed[0][1] == 0
    green = frame({"effect": "buzzer", "go": 105}, 10, 105.1)
    assert green[0] == (0, 255, 40)
    later = frame({"effect": "buzzer", "go": 105}, 10, 110)
    assert 0 < later[0][1] < 255


def test_buzzer_through_service_ping_and_go(games):
    gc, service = games
    code = service.hub.room.code
    t1 = gc.post("/api/join", json={"code": code, "name": "Anna"}).json()["token"]
    with gc.websocket_connect("/ws/host") as host, gc.websocket_connect(f"/ws/play?token={t1}") as p1:
        _recv(p1, "state")
        st = _recv(host, "state")
        while not any(p["connected"] for p in st["room"]["players"]):
            st = _recv(host, "state")
        host.send_text(json.dumps({"action": "start_game", "game": "buzzer", "options": {"rounds": 5}}))
        ev = _recv(p1, "game_event")["event"]
        assert ev["kind"] == "ping"
        p1.send_text(json.dumps({"action": "game", "pong": ev["t"]}))
        go_at = service.hub.game.go_at
        st = _wait_phase(p1, "go")
        late = service.hub.game.go_time - go_at
        assert 0 <= late < 0.1                                      # Startsignal puenktlich, nicht erst im naechsten Takt
        assert service.hub.game.rtt.get(service.hub.room.by_token(t1).id)
        p1.send_text(json.dumps({"action": "game", "buzz": True}))
        st = _wait_phase(p1, "result")
        assert st["game"]["mine"]["place"] == 1 and st["game"]["mine"]["ms"] >= 0


# --- Partyspiele 2: Bluff-Quiz, Undercover, Tabu ----------------------------------------------------
def _room4(n=4):
    r = Room("ABCD")
    ps = [r.join("ABCD", f"P{i}") for i in range(n)]
    for p in ps:
        p.connected = True
    return r, ps


def test_bluff_data_and_close_answers():
    from games.party2 import _load, too_close
    qs = _load("bluff_de.json", "questions")
    assert len(qs) >= 40 and all(q["q"] and q["a"] and len(q["alt"]) >= 2 for q in qs)
    for q in qs:                       # die Pi-Luegen duerfen nicht die Wahrheit sein
        assert not any(too_close(a, q["a"]) for a in q["alt"]), q
    assert too_close("die leber", "Die Leber") and too_close("Leberr", "Die Leber") and not too_close("Milz", "Die Leber")


def test_bluff_round_scoring():
    import random
    from games.party2 import FOOL_POINTS, TRUTH_POINTS, BluffQuiz
    r, (a, b, c) = _quiz_room()
    qs = [{"q": "Wie viele Herzen hat ein Oktopus?", "a": "Drei", "alt": ["Zwei", "Acht"]}] * 6
    g = BluffQuiz(r, {"rounds": 5, "seconds": 60}, now=0.0, questions=qs, rng=random.Random(5))
    assert g.phase == "write"
    assert not g.on_player(a.id, {"lie": "drei"}, 1)              # zu nah an der Wahrheit
    assert g.pop_events() == [{"kind": "notice", "to": [a.id], "text": "Das ist (fast) die richtige Antwort – denk dir etwas anderes aus!"}]
    assert g.on_player(a.id, {"lie": "Vier"}, 1) and g.on_player(b.id, {"lie": "vier"}, 1)   # gleiche Luege
    assert g.on_player(c.id, {"lie": "Neun"}, 2)
    assert g.phase == "vote"
    texts = [o["text"] for o in g.options]
    assert "Drei" in texts and len(g.options) == 4                 # Wahrheit, Vier, Neun + eine vom Pi
    four = next(i for i, o in enumerate(g.options) if o["text"] == "Vier")
    nine = next(i for i, o in enumerate(g.options) if o["text"] == "Neun")
    truth = next(i for i, o in enumerate(g.options) if o["truth"])
    assert sorted(g.options[four]["authors"]) == sorted([a.id, b.id])
    assert not g.on_player(a.id, {"pick": four}, 3)                # eigene Luege gesperrt
    assert g.player_view(a.id, 3)["mine"] == [four]
    assert g.on_player(a.id, {"pick": nine}, 3) and g.on_player(b.id, {"pick": truth}, 3)
    assert g.on_player(c.id, {"pick": four}, 4)
    assert g.phase == "reveal"
    assert g.points() == {c.id: FOOL_POINTS, b.id: TRUTH_POINTS + FOOL_POINTS, a.id: FOOL_POINTS}
    v = g.player_view(b.id, 4)
    assert v["my_right"] and v["truth"] == "Drei"
    rev = g.host_view(4)["options"]
    assert next(o for o in rev if o["truth"])["voters"] == ["P1"]


def test_undercover_flow_and_wins():
    import random
    from games.party2 import UC_CIVIL_WIN, UC_UNDERCOVER_WIN, Undercover, _load
    assert len(_load("undercover_de.json", "pairs")) >= 50
    r, ps = _room4(5)
    g = Undercover(r, {"undercover": 1}, now=0.0, pairs=[["Kaffee", "Tee"]], rng=random.Random(6))
    uc = next(iter(g.undercover))
    civ = [p.id for p in ps if p.id != uc]
    assert g.phase == "hints" and len(g.alive) == 5
    words = {g.player_view(p.id, 0)["word"] for p in ps}
    assert words == {"Kaffee", "Tee"}
    pv = g.player_view(civ[0], 0)
    other_word = g.words["undercover"]
    assert other_word not in json.dumps(pv, ensure_ascii=False) and "role" not in json.dumps(pv)   # geheim
    assert g.on_host({"cmd": "vote"}, 1) and g.phase == "vote"
    assert not g.on_player(civ[0], {"vote": civ[0]}, 1)                     # nicht fuer sich selbst
    # Runde 1: Buerger civ[0] fliegt raus
    for pid in civ[1:] + [uc]:
        g.on_player(pid, {"vote": civ[0]}, 2)
    assert g.phase == "vote"
    g.on_player(civ[0], {"vote": uc}, 2)
    assert g.phase == "reveal" and g.last["out"]["role"] == "civil" and g.winner is None
    assert g.tick(20) and g.phase == "hints" and g.round == 2 and civ[0] not in g.alive
    assert not g.player_view(civ[0], 20)["alive"]
    # Runde 2: Gleichstand -> niemand fliegt
    g.on_host({"cmd": "vote"}, 21)
    g.on_player(civ[1], {"vote": uc}, 22)
    g.on_player(uc, {"vote": civ[1]}, 22)
    g.on_host({"cmd": "next"}, 23)
    assert g.last["out"] is None and g.last["tie"]
    g.on_host({"cmd": "next"}, 24)
    # Runde 3: Undercover fliegt -> Buerger gewinnen
    g.on_host({"cmd": "vote"}, 25)
    for pid in civ[1:]:
        g.on_player(pid, {"vote": uc}, 26)
    g.on_player(uc, {"vote": civ[1]}, 26)
    assert g.winner == "civil"
    g.on_host({"cmd": "next"}, 27)
    assert g.phase == "final" and g.finished
    assert g.points() == {pid: UC_CIVIL_WIN for pid in civ}
    f = g.player_view(uc, 27)
    assert f["my_role"] == "undercover" and f["words"]["undercover"] in ("Kaffee", "Tee")
    # Undercover gewinnt, sobald nicht mehr in der Unterzahl
    r2, ps2 = _room4(4)
    g2 = Undercover(r2, {}, now=0.0, pairs=[["A", "B"]], rng=random.Random(1))
    uc2 = next(iter(g2.undercover))
    civ2 = [p.id for p in ps2 if p.id != uc2]
    for out in civ2[:2]:
        g2.on_host({"cmd": "vote"}, 0)
        for pid in g2.alive:
            g2.on_player(pid, {"vote": out if pid != out else uc2}, 1)
        g2.on_host({"cmd": "next"}, 2)
        if g2.phase == "reveal":
            g2.on_host({"cmd": "next"}, 3)
    assert g2.winner == "undercover" and g2.points() == {uc2: UC_UNDERCOVER_WIN}


def test_tabu_teams_turns_and_scoring():
    import random
    from games.party2 import TEAM_POINTS, Tabu, _load
    cards = _load("tabu_de.json", "cards")
    assert len(cards) >= 80 and all(len(c["t"]) == 5 for c in cards)
    r, ps = _room4(5)
    g = Tabu(r, {"seconds": 60, "rounds": 1}, now=0.0, cards=cards, rng=random.Random(8))
    assert g.phase == "teams" and sorted(len(t) for t in g.teams) == [2, 3]
    before = [list(t) for t in g.teams]
    for _ in range(5):
        g.on_host({"cmd": "shuffle"}, 0)
        if g.teams != before:
            break
    assert g.teams != before and sorted(sum(g.teams, [])) == sorted(p.id for p in ps)
    assert g.on_host({"cmd": "start"}, 0) and g.phase == "ready" and len(g.turns) == 6
    team, ex = g.explainer()
    other = g.teams[1 - team][0]
    mate = next((pid for pid in g.teams[team] if pid != ex), None)
    assert not g.on_player(other, {"go": True}, 1)                  # nur der Erklaerer startet
    assert g.on_player(ex, {"go": True}, 1) and g.phase == "play"
    assert g.player_view(ex, 1)["role"] == "explainer" and g.player_view(ex, 1)["card"]
    assert g.player_view(other, 1)["role"] == "watcher" and g.player_view(other, 1)["card"]
    if mate:
        assert g.player_view(mate, 1)["role"] == "guesser" and "card" not in g.player_view(mate, 1)
    assert "card" not in g.host_view(1)                             # Bildschirm zeigt die Karte nicht
    w1 = g.card["w"]
    assert g.on_player(ex, {"card": "right"}, 2) and g.card["w"] != w1
    assert not g.on_player(ex, {"card": "tabu"}, 2)                 # Tabu nur vom anderen Team
    assert not g.on_player(other, {"card": "tabu", "w": w1}, 3)      # alte Karte zaehlt nicht
    assert g.on_player(other, {"card": "tabu", "w": g.card["w"]}, 3)
    assert g.on_player(ex, {"card": "right"}, 4) and g.on_player(ex, {"card": "skip"}, 4)
    assert g.score[team] == 1 and [x["result"] for x in g.log] == ["right", "tabu", "right", "skip"]
    assert g.tick(61) and g.phase == "summary" and g.history[-1]["right"] == 2
    # Abwesende werden uebersprungen; danach Endstand
    r.players[g.turns[1][1]].connected = False
    g.on_host({"cmd": "next"}, 62)
    assert g.turn_index == 2
    while g.phase != "final":
        if g.phase == "ready":
            g.on_host({"cmd": "go"}, 70)
        elif g.phase == "play":
            g.on_host({"cmd": "skip_turn"}, 71)
        else:
            g.on_host({"cmd": "next"}, 72)
    f = g.host_view(80)
    assert f["winner"] == team and g.points()[ex] == TEAM_POINTS and g.points()[other] == 0


# --- Partyspiele 3: Heisse Kartoffel, Team-Staffel ---------------------------------------------------
def test_potato_words_pass_reject_and_boom():
    import random
    from games.potato import READY_SECONDS, SURVIVE_POINTS, WORD_POINTS, HotPotato
    r, (a, b, c) = _quiz_room()
    g = HotPotato(r, {"rounds": 3, "fuse": "short"}, now=0.0, rng=random.Random(9))
    assert g.phase == "ready" and g.holder in r.players and g.category and g.letter
    assert g.wake_at() is None
    assert g.tick(READY_SECONDS) and g.phase == "play" and 20 <= g.boom_at - READY_SECONDS <= 40
    assert g.wake_at() == g.boom_at
    assert "fuse_left_ms" in g.host_view(5) and "fuse_left_ms" not in g.player_view(a.id, 5)
    h = g.holder
    other = next(p.id for p in (a, b, c) if p.id != h)
    L = g.letter
    assert not g.on_player(other, {"word": f"{L}xyz"}, 5)           # nur wer die Bombe hat
    assert not g.on_player(h, {"word": "Qqq" if L != "Q" else "Zzz"}, 5)
    assert g.pop_events()[0]["text"].startswith("Muss mit")
    assert g.on_player(h, {"word": f"{L}aum"}, 6) and g.holder != h
    h2 = g.holder
    assert not g.on_player(h2, {"word": f"{L.lower()}AUM"}, 7)     # schon genannt (Gross/Klein egal)
    assert g.pop_events()[0]["text"].startswith("Schon")
    assert g.on_player(h2, {"word": f"{L}onne"}, 7)
    assert g.on_host({"cmd": "reject"}, 8) and g.holder == h2 and len(g.words) == 1
    assert g.on_player(h2, {"word": f"{L}ilie"}, 9)
    loser = g.holder
    assert g.tick(g.boom_at) and g.phase == "boom" and g.loser == loser
    pts = g.points()
    assert pts.get(loser, 0) == (WORD_POINTS if loser in (h, h2) else 0)
    assert pts[h] >= WORD_POINTS
    for pid in (a.id, b.id, c.id):
        if pid != loser:
            assert pts[pid] >= SURVIVE_POINTS
    g.on_host({"cmd": "next"}, 60)
    assert g.phase == "ready" and g.round == 2 and (g.category, g.letter) in g.used_pairs
    for _ in range(2):
        g.on_host({"cmd": "go"}, 61)
        g.tick(g.boom_at)
        g.on_host({"cmd": "next"}, 200)
    f = g.host_view(200)
    assert f["phase"] == "final" and f["most_boom_n"] >= 1


def test_relay_teams_runs_and_average():
    import random
    from games.scale_games import RELAY_FASTEST, RELAY_WIN, Relay
    r, ps = _room4(4)
    store = FakeScale()
    _scale_people(store, r)
    g = Relay(r, {"runs": 1}, now=0.0, store=store, rng=random.Random(10))
    assert g.phase == "link"
    for i, p in enumerate(ps[:3]):
        g.on_player(p.id, {"link": 10 + i}, 0)
    assert g.phase == "link"
    assert g.on_host({"cmd": "start"}, 1) and g.phase == "teams"     # ohne den vierten los
    assert sorted(len(t) for t in g.teams) == [1, 2] and ps[3].id not in sum(g.teams, [])
    g.on_host({"cmd": "shuffle"}, 1)
    assert g.on_host({"cmd": "go"}, 2) and g.phase == "turn" and len(g.order) == 3
    first_team, first = g.order[0]
    assert g.host_view(2)["at_scale"] == first and store.active == r.players[first].person_id
    times = {}
    for k, ms in enumerate((5000, 6000, 4000)):
        team, pid = g.order[g.index]
        if k == 1:
            assert g.on_host({"cmd": "skip"}, 10 + k)                  # einer kommt nicht
            continue
        store.add_run(ms)
        assert g.tick(10 + k) and g.phase == "between"
        times[pid] = (team, ms)
        g.on_host({"cmd": "next"}, 11 + k)                          # nach dem letzten Lauf: Endstand
    assert g.phase == "final" and g.finished
    avg = g.averages()
    team_times = {0: [], 1: []}
    for team, ms in times.values():
        team_times[team].append(ms)
    for t in (0, 1):
        expect = int(round(sum(team_times[t]) / len(team_times[t]))) if team_times[t] else None
        assert avg[t] == expect
    fastest = min(times, key=lambda pid: times[pid][1])
    pts = g.points()
    assert pts[fastest] >= RELAY_FASTEST
    if g.winner is not None:
        assert all(pts[pid] >= RELAY_WIN for pid in g.teams[g.winner])


def test_led_bomb_speeds_up():
    from leds.game_lights import frame
    light = {"effect": "bomb", "start": 0, "end": 30}
    early = [sum(frame(light, 1, t / 50)[0]) for t in range(100)]         # erste 2 s (Helligkeit aller Kanaele)
    late = [sum(frame(light, 1, 28 + t / 50)[0]) for t in range(100)]     # letzte 2 s
    swings = lambda xs: sum(1 for i in range(1, len(xs) - 1) if xs[i] > xs[i - 1] and xs[i] >= xs[i + 1])
    assert swings(late) > swings(early)
    assert frame({"effect": "boom"}, 3, 10, flash_started=10)[0][0] > 200


# --- Partyspiele 4: Werwolf ----------------------------------------------------------------------------
def _ww(n=6, seed=11):
    import random
    from games.werwolf import Werwolf
    r, ps = _room4(n)
    g = Werwolf(r, {}, now=0.0, rng=random.Random(seed))
    by_role = {}
    for pid, role in g.role.items():
        by_role.setdefault(role, []).append(pid)
    return r, ps, g, by_role


def _night_all(g, by_role, wolf_target, seer_target, t):
    for pid in list(g.alive):
        if g.phase != "night":
            break
        role = g.role[pid]
        if role == "wolf":
            g.on_player(pid, {"target": wolf_target}, t)
        elif role == "seer":
            g.on_player(pid, {"target": seer_target}, t)
        else:
            g.on_player(pid, {"target": next(x for x in g.alive if x != pid)}, t)


def test_werwolf_deal_and_secrecy():
    from games.werwolf import deal
    assert sorted(deal(5)) == sorted(["wolf", "seer", "witch", "hunter", "villager"])
    assert deal(7).count("wolf") == 2 and deal(10).count("villager") == 5
    r, ps, g, by_role = _ww(6)
    assert g.phase == "roles" and len(by_role["wolf"]) == 1
    villager = by_role["villager"][0]
    pv = g.player_view(villager, 0)
    assert pv["my_role"] == "villager" and "pack" not in pv and "checks" not in pv
    assert "role" not in json.dumps(g.host_view(0)["alive"])                 # Bildschirm verraet nichts
    assert g.on_player(villager, {"seen": True}, 0) and g.host_view(0)["seen"] == 1


def test_werwolf_night_witch_day_vote_village_wins():
    from games.werwolf import WIN_POINTS
    r, ps, g, by_role = _ww(6)
    wolf, seer, witch = by_role["wolf"][0], by_role["seer"][0], by_role["witch"][0]
    villager = by_role["villager"][0]
    assert g.on_host({"cmd": "night"}, 1) and g.phase == "night"
    assert not g.on_player(wolf, {"target": wolf}, 2)                        # nicht sich selbst
    _night_all(g, by_role, villager, wolf, 2)
    assert g.phase == "witch" and g.victim == villager
    sv = g.player_view(seer, 2)
    assert sv["checks"][-1] == {"name": r.players[wolf].name, "wolf": True, "night": 1}
    wv = g.player_view(witch, 2)
    assert wv["victim_name"] == r.players[villager].name and wv["heal_left"]
    assert g.on_player(witch, {"witch": "heal"}, 3) and not g.heal_left
    for pid in g.alive:
        if pid != witch:
            g.on_player(pid, {"done": True}, 3)
    assert g.phase == "witch"
    g.on_player(witch, {"witch": "done"}, 3)
    assert g.phase == "dawn" and g.recent == [] and villager in g.alive    # geheilt
    g.on_host({"cmd": "next"}, 4)
    assert g.phase == "day" and g.day_no == 1
    g.on_host({"cmd": "vote"}, 5)
    for pid in g.alive:
        g.on_player(pid, {"target": wolf if pid != wolf else seer}, 6)
    assert g.phase == "verdict" and g.verdict["out"]["role"] == "wolf"
    g.on_host({"cmd": "next"}, 7)
    assert g.phase == "final" and g.winner == "village"
    assert g.points()[seer] == WIN_POINTS and wolf not in g.points()
    assert {x["role"] for x in g.player_view(wolf, 7)["roles"]} >= {"wolf", "seer", "witch", "hunter"}


def test_werwolf_hunter_and_poison_and_wolves_win():
    r, ps, g, by_role = _ww(5, seed=3)
    wolf, seer, witch, hunter = by_role["wolf"][0], by_role["seer"][0], by_role["witch"][0], by_role["hunter"][0]
    villager = by_role["villager"][0]
    g.on_host({"cmd": "night"}, 1)
    _night_all(g, by_role, hunter, villager, 2)
    assert g.phase == "witch"
    assert g.on_player(witch, {"witch": "poison", "target": villager}, 3)
    assert not g.on_player(witch, {"witch": "poison", "target": seer}, 3)     # Gift nur einmal
    g.on_host({"cmd": "next"}, 4)                                            # Zeit abgelaufen
    assert g.phase == "dawn" and {d["name"] for d in g.recent} == {r.players[hunter].name, r.players[villager].name}
    g.on_host({"cmd": "next"}, 5)
    assert g.phase == "hunter" and g.player_view(hunter, 5)["i_am_hunter"]
    assert not g.on_player(seer, {"target": wolf}, 6)                        # nur der Jaeger
    assert g.on_player(hunter, {"target": seer}, 6)                          # trifft die Seherin
    # uebrig: Werwolf + Hexe -> Werwoelfe nicht mehr in der Unterzahl
    assert g.phase == "final" and g.winner == "wolves" and g.points() == {wolf: 500}



# --- Optimierungen -----------------------------------------------------------------------------------
def test_engine_helpers():
    import random
    from games.engine import option, pick_fresh, ranking
    assert option("10", (5, 10), 8) == 10 and option("x", (5, 10), 8) == 8 and option(7, (5, 10), 8) == 8
    used = set()
    rng = random.Random(1)
    a = pick_fresh(list(range(5)), 3, used, rng)
    b = pick_fresh(list(range(5)), 2, used, rng)
    assert len(set(a) | set(b)) == 5                                  # erst alle, dann von vorn
    c = pick_fresh(list(range(5)), 3, used, rng)
    assert len(c) == 3
    r, (a1, b1, c1) = _quiz_room()
    rows = ranking(r, {a1.id: 10, b1.id: 10}, round={a1.id: 3})
    assert [x["place"] for x in rows] == [1, 1, 3] and rows[0]["round"] in (0, 3) and rows[2]["points"] == 0


def test_every_game_has_rules(games):
    """Jedes Spiel hat eine Anleitung (3-6 Stichpunkte); Bildschirm und Handys holen sie ueber /api/rules."""
    gc, service = games
    from games import catalog
    assert set(catalog.RULES) == {g["id"] for g in catalog.GAMES}
    for gid, items in catalog.RULES.items():
        assert 3 <= len(items) <= 6 and all(isinstance(t, str) and 10 < len(t) < 240 for t in items), gid
    data = gc.get("/api/rules").json()["games"]
    assert set(data) == set(catalog.RULES)
    assert data["slf"]["title"] == "Stadt-Land-Fluss" and data["slf"]["rules"] == catalog.RULES["slf"]
    assert "rules" not in catalog.public()[0]           # nicht im Lobby-Zustand, der bei jeder Aenderung rausgeht


def test_rules_match_game_constants():
    """Zahlen in den Anleitungen passen zu den Spielen (damit sie beim Aendern der Punkte nicht veralten)."""
    from games import board, draw, party, party2, potato, quiz, scale_bet, scale_duel, scale_relay, ships, slf, werwolf
    from games.catalog import RULES

    def has(gid, *numbers):
        text = " ".join(RULES[gid])
        for n in numbers:
            assert str(n) in text, (gid, n)

    has("quiz", 500, *quiz.ESTIMATE_POINTS, quiz.ESTIMATE_REST, quiz.EXACT_BONUS)
    has("slf", slf.POINTS_ALONE, slf.POINTS_UNIQUE, slf.POINTS_DOUBLE, slf.STOP_SECONDS)
    has("draw", draw.GUESS_BASE, draw.GUESS_SPEED, draw.DRAWER_PER_GUESS)
    has("wwe", party.MAJORITY_POINTS)
    has("buzzer", *party.PLACE_POINTS, -party.FALSE_START, int(party.WINDOW_SECONDS))
    has("bluff", party2.TRUTH_POINTS, party2.FOOL_POINTS)
    has("undercover", party2.UC_CIVIL_WIN, party2.UC_UNDERCOVER_WIN)
    has("tabu", party2.TEAM_POINTS)
    has("potato", potato.SURVIVE_POINTS, potato.WORD_POINTS)
    has("werwolf", werwolf.WIN_POINTS)
    for gid in ("connect4", "tictactoe"):
        has(gid, board.TURN_SECONDS, board.ROUND_POINTS, board.DRAW_POINTS, board.MATCH_BONUS)
    has("ships", ships.WIN_POINTS, ships.PLACE_SECONDS, ships.TURN_SECONDS)
    has("scale_duel", scale_duel.DUEL_WIN, scale_duel.DUEL_TIE)
    has("timebet", *scale_bet.BET_POINTS, scale_bet.BET_EXACT_BONUS)
    has("relay", scale_relay.RELAY_WIN, scale_relay.RELAY_FASTEST)
    assert werwolf.deal(7).count("wolf") == 2 and werwolf.deal(6).count("wolf") == 1


def test_host_state_without_catalog_during_game(games):
    gc, service = games
    hub = service.hub
    assert "games" in hub.host_state()
    code = hub.room.code
    t1 = gc.post("/api/join", json={"code": code, "name": "Anna"}).json()["token"]
    with gc.websocket_connect("/ws/host") as host, gc.websocket_connect(f"/ws/play?token={t1}") as p1:
        _recv(p1, "state")
        st = _recv(host, "state")
        while not any(p["connected"] for p in st["room"]["players"]):
            st = _recv(host, "state")
        host.send_text(json.dumps({"action": "start_game", "game": "buzzer", "options": {}}))
        st = _wait_phase(host, "armed")
        assert "games" not in st and st["game"]["phase"] == "armed"
        host.send_text(json.dumps({"action": "end_game"}))
        st = _recv(host, "state")
        while st.get("game"):
            st = _recv(host, "state")
        assert st["games"]


def test_web_perf_gzip_and_cache(client):
    r = client.get("/static/page-config.js?v=1", headers={"accept-encoding": "gzip"})
    assert r.status_code == 200 and r.headers["content-encoding"] == "gzip"
    assert "immutable" in r.headers["cache-control"]
    r = client.get("/static/page-config.js", headers={"accept-encoding": "gzip"})
    assert r.headers["cache-control"] == "no-cache"
    assert client.get("/", headers={"accept-encoding": "gzip"}).headers.get("content-encoding") == "gzip"
    assert client.get("/api/v1/status", headers={"accept-encoding": "gzip"}).headers.get("content-encoding") is None
    from backend.web_perf import _compressible
    assert not _compressible("/api/v1/status/stream") and not _compressible("/esp-proxy/")
    assert not _compressible("/api/v1/esp-firmware/latest.bin") and _compressible("/api/v1/runs")


def test_games_static_gzip(games):
    gc, _ = games
    r = gc.get("/static/host-party.js?v=12", headers={"accept-encoding": "gzip"})
    assert r.status_code == 200 and r.headers["content-encoding"] == "gzip" and "immutable" in r.headers["cache-control"]
    assert "renderWerwolf" in r.text
    for f in ("common.js", "host.js", "host-games.js", "play.js", "play-games.js", "play-party.js"):
        assert gc.get(f"/static/{f}").status_code == 200
    html = gc.get("/host").text
    assert html.index("common.js") < html.index("host-games.js") < html.index("host-party.js") < html.index("/static/host.js")


def test_led_strip_sizes_default():
    import importlib, sys as _sys
    from pathlib import Path
    leds_dir = str(Path(__file__).resolve().parents[1] / "leds")
    _sys.path.insert(0, leds_dir)
    try:
        led = importlib.import_module("led_service")
        led._config.prime({"pi_led_strip_sizes": "10, 20,5"}, hold=999)
        assert led._get_strip_config() == [10, 20, 5] and led._get_led_count() == 35
        led._config.prime({"pi_led_strip_sizes": "kaputt"}, hold=999)
        assert led._get_strip_config() == [80, 80, 82, 82]
        led._config.prime({}, hold=999)
        assert led._get_strip_config() == [80, 80, 82, 82]
    finally:
        _sys.path.remove(leds_dir)


def test_captive_portal_redirects_any_request_to_game():
    """Pruefanfragen der Handys (beliebige Adresse/Host) bekommen eine Weiterleitung zum Spiel."""
    import http.client
    import threading
    from games import portal
    srv = portal.PortalServer(("127.0.0.1", 0), portal.make_handler(lambda: "http://192.168.60.1:8001/?code=FUWM"))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        for method, path, host in (("GET", "/generate_204", "connectivitycheck.gstatic.com"),
                                   ("GET", "/hotspot-detect.html", "captive.apple.com"),
                                   ("HEAD", "/", "www.msftconnecttest.com")):
            c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=5)
            c.request(method, path, headers={"Host": host})
            r = c.getresponse()
            body = r.read()
            assert r.status == 302 and r.getheader("Location") == "http://192.168.60.1:8001/?code=FUWM"
            assert r.getheader("Cache-Control") == "no-store"
            assert (method == "HEAD") == (body == b"")
            c.close()
    finally:
        srv.shutdown()


def test_captive_portal_target_uses_room_code(monkeypatch):
    from games import service
    monkeypatch.setattr(service.hub, "room", None)
    assert service.portal_target() == f"http://192.168.60.1:{service.PORT}/"
    monkeypatch.setattr(service.hub, "room", type("R", (), {"code": "AB12"})())
    assert service.portal_target() == f"http://192.168.60.1:{service.PORT}/?code=AB12"


def test_host_state_has_light_and_sound(monkeypatch):
    from games import service
    monkeypatch.setattr(service, "sound_settings", lambda: {"enabled": True, "volume": 40, "games": True,
                                                             "scale": True, "system": True})
    st = service.hub.host_state()
    assert st["light"] == {"effect": "lobby"} and st["sound"]["volume"] == 40


def test_games_serves_sounds_js():
    from fastapi.testclient import TestClient
    from games import service
    r = TestClient(service.app).get("/sounds.js")
    assert r.status_code == 200 and "window.Sound" in r.text and r.headers["content-type"].startswith("text/javascript")


def test_ui_font_served_by_backend_and_games(client, games):
    """Schrift der Oberflaeche liegt bei (offline) - auch fuer Handys im Spiele-WLAN, die Port 8000 nicht erreichen."""
    gc, _ = games
    for c in (client, gc):
        r = c.get("/static/fonts/inter-latin-wght.woff2?v=1")
        assert r.status_code == 200 and r.content[:4] == b"wOF2" and "immutable" in r.headers["cache-control"]
    assert 'url("/static/fonts/inter-latin-wght.woff2?v=1")' in client.get("/static/style.css").text
    assert 'url("/static/fonts/inter-latin-wght.woff2?v=1")' in gc.get("/static/games.css").text
    assert gc.get("/static/host.html").status_code == 200       # die eigenen Dateien bleiben erreichbar


def test_scale_turn_ignores_runs_measured_before_turn(client):
    """Spielzug: ein nachgereichter Lauf, der VOR Beginn gemessen wurde, zaehlt nicht - erst ein neuer."""
    from datetime import UTC, datetime
    from games.scale_base import ScaleStore
    st = ScaleStore()
    import time
    p = client.post("/api/v1/persons", json={"name": "Spieler", "activate": True}).json()["person_id"]
    base = {"protocol_version": 1, "device_id": "waage-01", "boot_id": 7, "time_ms": 4000, "start_weight_g": 300.0,
            "status": "ok", "firmware_version": "t", "queue_depth": 0}
    time.sleep(1.5)                                                     # Spieler ist schon eine Weile aktiv
    after = st.last_run_id()
    since = datetime.now(UTC).isoformat()                               # Beginn des Spielzugs
    client.post("/api/v1/runs", json={**base, "run_number": 1, "event_id": "e1", "age_ms": 1000})   # vor 1 s gemessen
    assert st.new_run(after, p, since=since) is None
    assert st.new_run(after, p) is not None                              # ohne Beginn (alt): haette gezaehlt
    client.post("/api/v1/runs", json={**base, "run_number": 2, "event_id": "e2", "time_ms": 3500, "age_ms": 0})
    got = st.new_run(after, p, since=since)
    assert got and got["time_ms"] == 3500
