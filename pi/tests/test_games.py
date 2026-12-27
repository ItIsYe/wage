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
        host.send_text(json.dumps({"action": "start_game", "game": "wheel"}))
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
