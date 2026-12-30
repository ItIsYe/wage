"""LED-Rahmen: Modell, Pixelpositionen, raeumliche Muster, Testlicht, API der LED-Konfiguration."""
import importlib
import json
import sys
import time
from pathlib import Path

import pytest

from leds import effects
from leds import game_lights
from leds.layout import Layout, available_models, check_segments, load_model, model_segments, segments_from_strips

SIZES = [80, 80, 82, 82]
TOTAL = sum(SIZES)
LEDS_DIR = str(Path(__file__).resolve().parents[1] / "leds")


def _default():
    return Layout(TOTAL, segments_from_strips(SIZES))


def _seg_pixels(L, name):
    si = [s["name"] for s in L.config["segments"]].index(name)
    return [i for i in range(L.n) if L.seg[i] == si]


def _ring_pixels(L, ring_index):
    return [i for i in range(L.n) if L.ring[i] == ring_index]


def test_model_v42():
    assert "v42" in available_models()
    m = load_model("v42")
    assert [r["id"] for r in m["rings"]] == ["1", "2", "3", "4"]
    for ring in m["rings"]:
        lit = sum(s["length"] for s in ring["segments"])
        assert 0 < lit <= ring["loop"] + 0.01
        for seg in ring["segments"]:
            assert 0 <= seg["s0"] < ring["loop"] and len(seg["pts"]) >= 2
    # Ringe 2 und 3 bestehen aus drei Abschnitten mit Luecken, 1 und 4 sind geschlossen
    assert [len(r["segments"]) for r in m["rings"]] == [1, 3, 3, 1]
    assert m["plates"] and m["carriers"] and m["hardware"]


def test_model_segments_labels():
    specs = model_segments()
    assert [s["name"] for s in specs] == ["COB_1_1", "COB_2_1", "COB_2_2", "COB_2_3", "COB_3_1", "COB_3_2", "COB_3_3", "COB_4_1"]
    assert [s["side"] for s in specs[1:4]] == ["unten", "links", "oben"]
    assert specs[0]["closed"] and specs[-1]["closed"] and not specs[2]["closed"]
    from leds.layout import segment_label
    assert segment_label(specs[0]) == "Ring 1" and segment_label(specs[2]) == "Ring 2 · Abschnitt 2"


def test_default_segments_fixed_order():
    from leds.layout import default_segments, initial_segments
    d = default_segments(SIZES)
    got = [(e["name"], e["from"], e["to"], e["reverse"]) for e in d["segments"]]
    assert got[0] == ("COB_1_1", 1, 80, True) and got[-1] == ("COB_4_1", 243, 324, True)
    # Ring 2: Abschnitt 1, 2, 3 nacheinander, nach Laenge verteilt (zusammen 80 Pixel)
    assert [g[1:3] for g in got[1:4]] == [(81, 116), (117, 124), (125, 160)]
    L = Layout(TOTAL, d)
    assert not L.errors and L.free == 0
    # im Uhrzeigersinn: Abschnitt 1 (unten) laeuft von rechts nach links, Abschnitt 2 (links) nach oben,
    # Abschnitt 3 (oben) nach rechts - die Abschnitte schliessen ohne Sprung aneinander an
    a1, a2, a3 = _seg_pixels(L, "COB_2_1"), _seg_pixels(L, "COB_2_2"), _seg_pixels(L, "COB_2_3")
    assert L.x[a1[0]] > L.x[a1[-1]] and L.y[a2[-1]] > L.y[a2[0]] and L.x[a3[-1]] > L.x[a3[0]]
    assert initial_segments(SIZES) == d
    assert initial_segments(SIZES, '{"segments": []}') == '{"segments": []}'
    assert initial_segments(SIZES, "", '{"strips": [{"ring": "4"}]}')["segments"][0]["name"] == "COB_4_1"


def test_default_from_strips_matches_old_order():
    conv = segments_from_strips(SIZES)
    ranges = sorted((e["from"], e["to"]) for e in conv["segments"])
    assert ranges[0][0] == 1 and ranges[-1][1] == TOTAL
    assert all(b[0] == a[1] + 1 for a, b in zip(ranges, ranges[1:]))     # lueckenlos
    L = Layout(TOTAL, conv)
    assert not L.errors and L.free == 0
    r1 = _ring_pixels(L, 0)
    assert r1 == list(range(80))                                       # Streifen 1 = vorderer Ring
    assert L.x[0] > 90 and abs(L.y[0]) < 10 and L.y[1] > L.y[0]        # rechts Mitte, gegen den Uhrzeigersinn
    assert {L.depth[i] for i in _ring_pixels(L, 3)} == {1.0}


def test_layout_user_example_and_free_pixels():
    segs = {"segments": [
        {"name": "COB_1_1", "from": 1, "to": 100},
        {"name": "COB_2_1", "from": 101, "to": 150},
        {"name": "COB_2_2", "from": 151, "to": 160},
        {"name": "COB_2_3", "from": 161, "to": 200, "reverse": True},
    ]}
    L = Layout(300, segs)
    assert not L.errors and L.free == 100
    bottom = _seg_pixels(L, "COB_2_1")
    assert bottom == list(range(100, 150))
    assert L.x[100] < -80 and L.y[100] < -55                          # Anfang unten links (gegen den Uhrzeigersinn)
    assert L.x[149] > 90                                               # Ende rechts
    left = _seg_pixels(L, "COB_2_2")
    assert len(left) == 10 and all(L.x[i] < -90 for i in left) and L.y[150] > L.y[159]
    top = _seg_pixels(L, "COB_2_3")
    assert L.x[160] < -80 and L.x[199] > 90                           # umgekehrt: oben links -> rechts unten
    assert all(not L.mapped[i] and L.x[i] is None for i in range(200, 300))
    px = effects.render("solid", L, 0.0, (255, 255, 255))
    assert px[0] == (255, 255, 255) and all(px[i] == (0, 0, 0) for i in range(200, 300))
    assert top and len(L.pixels_json()) == 300


def test_layout_closed_ring_start_and_reverse():
    L = Layout(80, {"segments": [{"name": "COB_1_1", "from": 1, "to": 80, "start": 0.25, "reverse": True}]})
    assert L.y[0] > 55 and L.x[1] > L.x[0]                            # oben, im Uhrzeigersinn nach rechts
    L2 = Layout(80, {"segments": [{"name": "COB_4_1", "from": 1, "to": 80}]})
    assert L2.ring[0] == 3 and L2.x[0] > 90


def test_check_segments_errors():
    cfg, errors = check_segments({"segments": [
        {"name": "COB_1_1", "from": 1, "to": 100},
        {"name": "COB_2_1", "from": 90, "to": 150},          # ueberschneidet Ring 1
        {"name": "COB_2_2", "from": 160, "to": 151},         # verkehrt herum
        {"name": "COB_2_3", "from": 5},                      # nur von
        {"name": "COB_3_1", "from": 290, "to": 310},         # ausserhalb
        {"name": "GIBTSNICHT", "from": 1, "to": 2},
    ]}, 300)
    text = " | ".join(errors)
    assert "Unbekannter Abschnitt GIBTSNICHT" in text and "Pixel 90–100 sind schon Ring 1 zugeordnet" in text
    assert "„von“ (160) ist größer als „bis“ (151)" in text and "von und bis angeben" in text
    assert "290–310 liegt außerhalb von 1–300" in text and len(errors) == 5
    by = {e["name"]: e for e in cfg["segments"]}
    assert by["COB_1_1"]["from"] == 1 and by["COB_2_1"]["from"] is None and len(cfg["segments"]) == 8
    assert check_segments("{kaputt", 10)[0]["segments"][0]["from"] is None


def test_all_effects_valid():
    L = _default()
    for eid in effects.EFFECTS:
        for t in (0.0, 1.7, 33.3):
            px = effects.render(eid, L, t, (255, 120, 0))
            assert len(px) == L.n and all(len(p) == 3 and all(0 <= c <= 255 for c in p) for p in px), eid
    assert {e["id"] for e in effects.catalog()} == set(effects.EFFECTS)


def test_effects_are_spatial():
    L = _default()
    # Regenbogen: gleiche Stelle im Umlauf hat auf allen Ringen fast dieselbe Farbe
    rb = effects.render("rainbow", L, 0.0)
    front = min(_ring_pixels(L, 0), key=lambda i: abs(L.u[i] - 0.3))
    back = min(_ring_pixels(L, 3), key=lambda i: abs(L.u[i] - 0.3))
    assert sum(abs(a - b) for a, b in zip(rb[front], rb[back])) < 150
    # Fuellstand: unten hell, oben dunkel, solange der Pegel niedrig ist
    lv = effects.render("level", L, 7.0 * 0.15, (0, 0, 255))
    low = [lv[i][2] for i in range(L.n) if L.ny[i] < -0.9]
    high = [lv[i][2] for i in range(L.n) if L.ny[i] > 0.9]
    assert min(low) > max(high)
    # Tiefenwelle: vorne und hinten verschieden hell
    dw = effects.render("depth_wave", L, 0.4, (255, 255, 255))
    assert dw[_ring_pixels(L, 0)[0]] != dw[_ring_pixels(L, 3)[0]]


def test_test_frame_and_active_test():
    L = Layout(100, {"segments": [{"name": "COB_1_1", "from": 1, "to": 40}, {"name": "COB_2_2", "from": 51, "to": 60}]})
    one = effects.test_frame(L, {"segment": 2})                 # Index 2 = COB_2_2
    assert one[50] == (255, 255, 255) and one[51][1] > one[59][1]
    assert all(one[i] == (0, 0, 0) for i in range(100) if not 50 <= i < 60)
    every = effects.test_frame(L, {"segment": -1})
    assert every[0] == every[50] == (255, 255, 255) and every[45] == (0, 0, 0)
    # eingetragene Bereiche (unabhaengig von der Zuordnung, auch freie Pixel)
    rng = effects.test_frame(L, {"ranges": [[41, 45, 1], [98, 120, 3]]})
    assert rng[40] == (255, 255, 255) and rng[41][1] > rng[44][1] > 0 and rng[41][0] == 0
    assert rng[39] == (0, 0, 0) and rng[45] == (0, 0, 0) and rng[97] == (255, 255, 255) and rng[99][0] > 0
    assert len(rng) == 100                                       # ueber das Kettenende hinaus abgeschnitten
    assert effects.parse_ranges([[1, 5, 0]]) == [[1, 5, 0]]
    for bad in ([[5, 1, 0]], [[0, 3, 0]], [[1, 2]], "x", [[1, 2, 0]] * 17):
        with pytest.raises(ValueError):
            effects.parse_ranges(bad)
    finder = effects.test_frame(L, {"pixel": 45})                # Pixel suchen zeigt auch freie Pixel
    assert finder[44] == (255, 255, 255) and finder[43][0] > 0 and finder[45][1] > 0 and finder[30] == (0, 0, 0)
    now = time.time()
    assert effects.active_test({"led_test": json.dumps({"segment": 1, "until": now + 10})}, now) == {"segment": 1}
    assert effects.active_test({"led_test": json.dumps({"pixel": 7, "until": now + 10})}, now) == {"pixel": 7}
    assert effects.active_test({"led_test": json.dumps({"ranges": [[3, 9, 2]], "until": now + 10})}, now) == {"ranges": [[3, 9, 2]]}
    assert effects.active_test({"led_test": json.dumps({"ranges": [[9, 3, 2]], "until": now + 10})}, now) is None
    assert effects.active_test({"led_test": json.dumps({"segment": 1, "until": now - 1})}, now) is None
    assert effects.active_test({"led_test": ""}, now) is None
    assert effects.active_test({"led_test": "{kaputt"}, now) is None


def test_state_choice_defaults():
    assert effects.state_choice({}, "online") == ("rainbow", (0, 200, 255))
    vals = {"led_effect_offline": "orbit", "led_color_offline": "#ff0000"}
    assert effects.state_choice(vals, "offline") == ("orbit", (255, 0, 0))
    assert effects.state_choice({"led_effect_run": "gibtsnicht", "led_color_run": "lila"}, "run") == ("wave", (0, 255, 0))


def test_game_lights_spatial():
    L = _default()
    half = game_lights.frame({"effect": "countdown", "end": 110, "duration": 20}, L.n, 100.0, None, L)
    lit = [i for i in range(L.n) if max(half[i]) > 40]
    assert 0.4 * L.n < len(lit) < 0.6 * L.n
    assert min(L.y[i] for i in lit) > -5                      # der Bogen schrumpft zur Mitte oben
    # Blitz laeuft von vorne nach hinten
    fl = game_lights.frame({"effect": "flash"}, L.n, 100.05, 100.0, L)
    assert sum(fl[_ring_pixels(L, 0)[0]]) > sum(fl[_ring_pixels(L, 3)[0]])
    # ohne Layout wie bisher
    assert game_lights.strip_frame({"effect": "countdown", "end": 110, "duration": 20}, [10, 10], 100.0)[0] != (0, 0, 0)
    st = game_lights.GameLightState()
    assert len(st.frame({"effect": "spin", "until": 103}, L.sizes, 100.0, L)) == L.n
    # freie Pixel bleiben auch im Spiele-Modus dunkel
    part = Layout(50, {"segments": [{"name": "COB_1_1", "from": 1, "to": 20}]})
    lobby = game_lights.strip_frame({"effect": "lobby"}, part.sizes, 100.0, None, part)
    assert any(lobby[:20]) and all(c == (0, 0, 0) for c in lobby[20:])


def test_led_service_state_frame_and_show():
    sys.path.insert(0, LEDS_DIR)
    try:
        led = importlib.import_module("led_service")
        led._hw_config_cache, led._hw_config_cache_at = {
            "pi_led_brightness": "32", "led_brightness_rainbow": "70", "led_brightness_pulse_offline": "51",
            "led_effect_offline": "solid", "led_color_offline": "#ff0000",
        }, time.monotonic() + 999
        L = led._get_layout()
        assert L.n == TOTAL and L.free == 0 and led._get_layout() is L          # zwischengespeichert
        colors, bright, scale = led.state_frame("online", L, 1.0)
        assert bright == 70 and scale == 1.0 and len(colors) == L.n
        # alle Regler wirken direkt auf die Streifen-Helligkeit (frueher Offline = global x Regler)
        colors, bright, scale = led.state_frame("offline", L, 1.0)
        assert bright == 51 and scale == 1.0 and colors[0] == (255, 0, 0)
        # Pixel gesamt + Bereiche je Abschnitt
        led._hw_config_cache = {**led._hw_config_cache, "pi_led_total": "120",
                                "pi_led_segments": json.dumps({"segments": [{"name": "COB_4_1", "from": 11, "to": 100}]})}
        assert led._get_led_count() == 120
        L = led._get_layout()
        assert L.n == 120 and L.free == 30 and L.ring[10] == 3 and not L.mapped[0]
        colors, _, _ = led.state_frame("offline", L, 1.0)
        assert colors[0] == (0, 0, 0) and colors[10] == (255, 0, 0)

        class Strip:
            def __init__(self, n): self.px = [None] * n; self.shown = 0
            def numPixels(self): return len(self.px)
            def setPixelColor(self, i, c): self.px[i] = c
            def show(self): self.shown += 1

        s = Strip(3)
        sent = led.show_frame(s, lambda r, g, b: (r, g, b), [(255, 100, 0)] * 5, 0.2)
        assert sent == [(51, 20, 0)] * 3 and s.px[2] == (51, 20, 0) and s.shown == 1
    finally:
        sys.path.remove(LEDS_DIR)


# --- API --------------------------------------------------------------------------------------------

BASE = {"led_brightness_rainbow": 1, "led_brightness_pulse_offline": 1, "led_brightness_wave": 1,
        "led_brightness_power_save": 1, "led_brightness_boot": 1, "led_brightness_error": 1}
EXAMPLE = {"model": "v42", "segments": [
    {"name": "COB_1_1", "from": 1, "to": 100, "start": 0.5, "reverse": True},
    {"name": "COB_2_1", "from": 101, "to": 150}, {"name": "COB_2_2", "from": 151, "to": 160},
    {"name": "COB_2_3", "from": 161, "to": 200}]}


def test_api_segments_and_states_roundtrip(client):
    cfg = client.get("/api/v1/config/leds").json()
    assert cfg["pi_led_total"] == TOTAL
    segs = {e["name"]: e for e in cfg["pi_led_segments"]["segments"]}
    assert (segs["COB_1_1"]["from"], segs["COB_1_1"]["to"]) == (1, 80)     # aus "80,80,82,82" umgerechnet
    assert cfg["led_states"]["online"] == {"effect": "rainbow", "color": "#00c8ff"}
    states = {"offline": {"effect": "orbit", "color": "#FF0000"}}
    r = client.post("/api/v1/config/leds", json={**BASE, "pi_led_total": 260, "pi_led_segments": EXAMPLE, "led_states": states})
    assert r.status_code == 200, r.text
    cfg = client.get("/api/v1/config/leds").json()
    segs = {e["name"]: e for e in cfg["pi_led_segments"]["segments"]}
    assert cfg["pi_led_total"] == 260 and len(segs) == 8
    assert segs["COB_1_1"] == {"name": "COB_1_1", "from": 1, "to": 100, "reverse": True, "start": 0.5}
    assert segs["COB_3_1"]["from"] is None
    assert cfg["led_states"]["offline"] == {"effect": "orbit", "color": "#ff0000"}
    # ohne Bereiche/Zustaende bleibt der Stand
    assert client.post("/api/v1/config/leds", json=BASE).status_code == 200
    assert client.get("/api/v1/config/leds").json()["pi_led_segments"]["segments"][0]["to"] == 100
    post = lambda **kw: client.post("/api/v1/config/leds", json={**BASE, **kw})
    bad = post(pi_led_segments={"segments": [{"name": "COB_1_1", "from": 1, "to": 50}, {"name": "COB_4_1", "from": 40, "to": 60}]})
    assert bad.status_code == 422 and "sind schon Ring 1 zugeordnet" in bad.json()["detail"]
    assert post(pi_led_total=150).status_code == 422          # gespeicherte Bereiche gehen bis 200
    assert post(pi_led_total=0).status_code == 422
    assert post(led_states={"offline": {"effect": "gibtsnicht", "color": "#ff0000"}}).status_code == 422
    assert post(led_states={"offline": {"effect": "orbit", "color": "rot"}}).status_code == 422
    assert post(led_states={"irgendwas": {"effect": "orbit", "color": "#ff0000"}}).status_code == 422


def test_api_model_layout_preview(client):
    m = client.get("/api/v1/config/leds/model").json()
    assert m["model"]["name"] == "V42" and len(m["model"]["rings"]) == 4
    assert [s["label"] for s in m["segments"]][:3] == ["Ring 1", "Ring 2 · Abschnitt 1", "Ring 2 · Abschnitt 2"]
    assert {e["id"] for e in m["effects"]} == set(effects.EFFECTS) and len(m["states"]) == 4
    assert client.get("/api/v1/config/leds/model?name=nix").status_code == 404
    lay = client.post("/api/v1/config/leds/layout", json={"pi_led_total": 220, "pi_led_segments": EXAMPLE}).json()
    assert len(lay["pixels"]) == 220 and lay["free"] == 20 and lay["errors"] == []
    assert lay["pixels"][219][:4] == [None, None, None, -1] and lay["pixels"][150][3] == 2
    clash = {"segments": [{"name": "COB_1_1", "from": 1, "to": 50}, {"name": "COB_4_1", "from": 40, "to": 60}]}
    lay = client.post("/api/v1/config/leds/layout", json={"pi_led_total": 100, "pi_led_segments": clash}).json()
    assert len(lay["errors"]) == 1 and lay["free"] == 50                  # Vorschau laeuft trotzdem
    assert client.post("/api/v1/config/leds/layout", json={"pi_led_total": 0}).status_code == 422
    body = {"pi_led_total": 220, "pi_led_segments": EXAMPLE}
    pv = client.post("/api/v1/config/leds/preview", json={**body, "effect": "orbit", "color": "#00ff00", "frames": 4}).json()
    assert len(pv["frames"]) == 4 and all(len(f) == 220 * 6 for f in pv["frames"])
    assert pv["frames"][0][-120:] == "0" * 120                            # freie Pixel dunkel
    tf = client.post("/api/v1/config/leds/preview", json={**body, "test": {"segment": 1}, "frames": 1}).json()
    assert tf["frames"][0][600:606] == "ffffff"                           # Pixel 101 = Anfang Ring 2 Abschnitt 1
    rf = client.post("/api/v1/config/leds/preview", json={**body, "test": {"ranges": [[205, 215, 0]]}, "frames": 1}).json()
    assert rf["frames"][0][204 * 6:205 * 6] == "ffffff" and rf["frames"][0][203 * 6:204 * 6] == "000000"
    assert client.post("/api/v1/config/leds/preview", json={**body, "test": {"ranges": [[5, 1, 0]]}}).status_code == 422
    pf = client.post("/api/v1/config/leds/preview", json={**body, "test": {"pixel": 210}, "frames": 1}).json()
    assert pf["frames"][0][209 * 6:210 * 6] == "ffffff"
    for game in ("lobby", "countdown", "spin", "flash", "boom", "party"):
        g = client.post("/api/v1/config/leds/preview", json={**body, "game": game, "t0": 1000.0, "frames": 3}).json()
        assert len(g["frames"]) == 3 and len(g["frames"][0]) == 220 * 6
    assert client.post("/api/v1/config/leds/preview", json={"effect": "gibtsnicht"}).status_code == 422
    assert client.post("/api/v1/config/leds/preview", json={"effect": "orbit", "frames": 99}).status_code == 422


def test_api_test_light_and_live(client, tmp_path, monkeypatch):
    from backend.database import db_cursor
    from common import ledlive

    def saved():
        with db_cursor() as (_, cur):
            return cur.execute("SELECT value FROM app_state WHERE key='led_test'").fetchone()["value"]

    assert client.post("/api/v1/config/leds/test", json={"segment": 2, "seconds": 30}).status_code == 200
    assert effects.active_test({"led_test": saved()}, time.time()) == {"segment": 2}
    assert client.post("/api/v1/config/leds/test", json={"pixel": 101, "seconds": 30}).status_code == 200
    assert effects.active_test({"led_test": saved()}, time.time()) == {"pixel": 101}
    r = client.post("/api/v1/config/leds/test", json={"ranges": [[101, 150, 1], [151, 160, 2]], "seconds": 30})
    assert r.status_code == 200
    assert effects.active_test({"led_test": saved()}, time.time()) == {"ranges": [[101, 150, 1], [151, 160, 2]]}
    assert client.post("/api/v1/config/leds/test", json={"ranges": [[150, 101, 1]]}).status_code == 422
    assert client.post("/api/v1/config/leds/test", json={"ranges": [[1, 3000, 1]]}).status_code == 422
    assert client.post("/api/v1/config/leds/test", json={"segment": 2, "seconds": 999}).status_code == 422
    assert client.post("/api/v1/config/leds/test", json={"pixel": 0}).status_code == 422
    assert client.delete("/api/v1/config/leds/test").status_code == 200
    assert saved() == ""

    monkeypatch.setenv("WAGE_PI_RUNTIME_DIR", str(tmp_path))
    assert client.get("/api/v1/config/leds/live").json() == {"ok": False}
    assert ledlive.live_requested()                          # die Abfrage hat die Anfrage-Datei beruehrt
    ledlive.write_frame([(255, 0, 16), (1, 2, 3)], 40, "running:green")
    live = client.get("/api/v1/config/leds/live").json()
    assert live["ok"] and live["rgb"] == "ff0010010203" and live["brightness"] == 40 and live["status"] == "running:green"
    assert live["limit"] is None
    ledlive.write_frame([(255, 0, 0)], 200, "running:green", {"target": 200, "applied": 49, "ma": 1199, "max": 1200})
    assert client.get("/api/v1/config/leds/live").json()["limit"] == {"target": 200, "applied": 49, "ma": 1199, "max": 1200}


def test_led_config_page_loads_script(client):
    html = client.get("/config/leds").text
    assert "led-config.js" in html and 'id="led3d"' in html
    assert client.get("/static/led-config.js").status_code == 200


@pytest.mark.parametrize("name", ["v42"])
def test_model_json_has_no_internal_fields(name):
    raw = json.loads((Path(LEDS_DIR) / "models" / f"{name}.json").read_text())
    assert "_cum" not in json.dumps(raw)


def test_parse_preview():
    games = {"lobby", "countdown"}
    p = effects.parse_preview({"effect": "orbit", "color": "#FF0000", "brightness": 120, "mode": "strip"}, games)
    assert p == {"effect": "orbit", "color": "#ff0000", "mode": "strip", "brightness": 120, "global": 32}
    p = effects.parse_preview({"game": "countdown", "brightness": 90, "total": 50,
                               "segments": {"segments": [{"name": "COB_1_1", "from": 1, "to": 50}]}}, games)
    assert p["game"] == "countdown" and p["total"] == 50 and json.loads(p["segments"])["segments"][0]["to"] == 50
    for bad in ({"effect": "gibtsnicht"}, {"effect": "orbit", "color": "rot"}, {"game": "boom"},
                {"effect": "orbit", "brightness": 300}, {"effect": "orbit", "segments": [1]}, "x"):
        with pytest.raises(ValueError):
            effects.parse_preview(bad, games)


def test_led_service_preview_frame():
    sys.path.insert(0, LEDS_DIR)
    try:
        led = importlib.import_module("led_service")
        led._hw_config_cache, led._hw_config_cache_at = {"pi_led_brightness": "32"}, time.monotonic() + 999
        segs = json.dumps({"segments": [{"name": "COB_1_1", "from": 11, "to": 40}]})
        colors, bright, scale = led.preview_frame({"effect": "solid", "color": "#00ff00", "brightness": 150,
                                                   "mode": "strip", "segments": segs}, 50, 1.0)
        assert bright == 150 and scale == 1.0 and len(colors) == 50
        assert colors[10] == (0, 255, 0) and colors[0] == (0, 0, 0) and colors[45] == (0, 0, 0)
        colors, bright, scale = led.preview_frame({"effect": "solid", "color": "#ffffff", "brightness": 51,
                                                   "mode": "scale", "global": 40}, TOTAL, 1.0)
        assert bright == 40 and abs(scale - 0.2) < 1e-9 and len(colors) == TOTAL       # gespeicherte Zuordnung
        colors, bright, _ = led.preview_frame({"game": "countdown", "brightness": 90, "segments": segs}, 50, 1003.0)
        assert bright == 90 and any(colors[10:40]) and all(c == (0, 0, 0) for c in colors[40:])
    finally:
        sys.path.remove(LEDS_DIR)


def test_api_preview_on_real_leds(client):
    from backend.database import db_cursor
    spec = {"effect": "orbit", "color": "#00ff00", "brightness": 100, "mode": "strip",
            "total": 260, "segments": {"segments": [{"name": "COB_1_1", "from": 1, "to": 100}]}}
    assert client.post("/api/v1/config/leds/test", json={"preview": spec, "seconds": 30}).status_code == 200
    with db_cursor() as (_, cur):
        value = cur.execute("SELECT value FROM app_state WHERE key='led_test'").fetchone()["value"]
    active = effects.active_test({"led_test": value}, time.time())
    assert active["preview"]["effect"] == "orbit" and active["preview"]["total"] == 260
    assert client.post("/api/v1/config/leds/test", json={"preview": {"game": "countdown"}}).status_code == 200
    bad = client.post("/api/v1/config/leds/test", json={"preview": {"effect": "gibtsnicht"}})
    assert bad.status_code == 422 and "Vorschau" in bad.json()["detail"]
    assert client.post("/api/v1/config/leds/test", json={"preview": {"game": "nix"}}).status_code == 422
    assert client.delete("/api/v1/config/leds/test").status_code == 200


def test_led_service_run_watch_and_bad_brightness():
    sys.path.insert(0, LEDS_DIR)
    try:
        led = importlib.import_module("led_service")
        w = led.RunWatch()
        assert w.new_run(None) is False            # erste Abfrage: leere Tabelle, nur Stand merken
        assert w.new_run(1) is True                # allererster Lauf wird erkannt
        assert w.new_run(1) is False
        assert w.new_run(2) is True
        w2 = led.RunWatch()
        assert w2.new_run(57) is False             # Dienststart mit vorhandenen Laeufen: kein Lauf-Muster
        assert w2.new_run(58) is True
        led._hw_config_cache, led._hw_config_cache_at = {
            "pi_led_brightness": "hell", "led_brightness_rainbow": "", "led_brightness_wave": "300"}, time.monotonic() + 999
        assert led._get_led_brightness() == 32
        assert led._get_led_brightness_for("led_brightness_rainbow", 80) == 80
        assert led._get_led_brightness_for("led_brightness_wave", 120) == 255
        colors, bright, scale = led.state_frame("online", led._get_layout(), 1.0)
        assert bright == 80 and len(colors) == TOTAL
    finally:
        sys.path.remove(LEDS_DIR)


class _RawStrip:
    def __init__(self, n=324, b=200):
        self.n, self.b, self.px = n, b, [0] * n
    def numPixels(self): return self.n
    def getBrightness(self): return self.b
    def setBrightness(self, b): self.b = b
    def setPixelColor(self, i, c): self.px[i] = c
    def show(self): pass


def _red_mean(raw):
    return sum((c >> 16) & 255 for c in raw.px) / len(raw.px)


def test_limited_strip_limit_info():
    from leds.power_limit import LimitedStrip

    raw = _RawStrip()
    strip = LimitedStrip(raw, 1200)
    strip.setBrightness(200)
    for i in range(324):
        strip.setPixelColor(i, 0xFF0000)
    strip.show()
    info = strip.limit_info()
    assert info["target"] == 200 and info["applied"] < 60 and info["max"] == 1200 and info["ma"] <= 1200
    assert raw.b == 255                            # Helligkeit rechnet LimitedStrip selbst auf die Farben
    assert abs(_red_mean(raw) - 255 * strip._applied / 255) < 0.6
    strip.max_current_ma = 0                       # Begrenzung aus: volle Helligkeit
    strip.show()
    assert strip.limit_info()["applied"] == 200
    assert abs(_red_mean(raw) - 200) < 0.6


def test_limited_strip_dithers_fractional_brightness():
    """Zwischenstufen werden ueber die Pixel verteilt: im Mittel stimmt die Helligkeit genau, benachbarte Pixel
    unterscheiden sich hoechstens um eine Stufe."""
    from leds.power_limit import LimitedStrip

    raw = _RawStrip(b=0)
    strip = LimitedStrip(raw, 0)
    for i in range(324):
        strip.setPixelColor(i, 0xFFFF00)
    for target in (3, 10, 24, 60):
        strip.setBrightness(target)
        strip.show()
        reds = [(c >> 16) & 255 for c in raw.px]
        greens = [(c >> 8) & 255 for c in raw.px]
        assert abs(sum(reds) / 324 - target) < 0.1 and reds == greens and all(c & 255 == 0 for c in raw.px)
        assert max(reds) - min(reds) <= 1
    strip.setBrightness(0)
    strip.show()
    assert set(raw.px) == {0}                      # aus bleibt aus


def test_limited_strip_breathe_scaled_not_clipped():
    """Atmen ueber der Stromgrenze: wird als Ganzes gedimmt (gleichmaessige Kurve), nicht oben abgeschnitten
    mit Flackern an der Grenze. Die Grenze wird dabei nie ueberschritten."""
    from leds import effects, power_limit
    from leds.layout import Layout, default_segments
    from leds.power_limit import LimitedStrip

    layout = Layout(324, default_segments([80, 80, 82, 82]))
    raw = _RawStrip(b=60)
    strip = LimitedStrip(raw, 1200)
    strip.setBrightness(60)
    strip.set_pattern(("state", "offline", "breathe"), 15)
    means, clock = [], [1000.0]
    real = power_limit.time.monotonic
    power_limit.time.monotonic = lambda: clock[0]  # 12,5 Bilder je Sekunde ohne zu warten
    try:
        for k in range(320):
            t = k * 0.08
            clock[0] = 1000.0 + t
            c = effects.render("breathe", layout, t, (255, 255, 0))[0]
            for i in range(324):
                strip.setPixelColor(i, (c[0] << 16) | (c[1] << 8) | c[2])
            strip.show()
            assert strip.estimated_ma <= 1200 + 1
            means.append(_red_mean(raw))
    finally:
        power_limit.time.monotonic = real
    cycle = means[160:]
    turns = sum(1 for a, b, c in zip(cycle, cycle[1:], cycle[2:]) if (b - a) * (c - b) < 0)
    assert turns <= 2                              # nur oben und unten umkehren, kein Hin und Her
    assert min(cycle) < 0.2 * max(cycle)           # atmet weiter (vorher: oben lange gleich hell)
    plateau = sum(1 for v in cycle if v > 0.97 * max(cycle))
    assert plateau < 0.25 * len(cycle)


def test_limited_strip_pattern_change_forgets_peaks():
    from leds.power_limit import LimitedStrip

    raw = _RawStrip(b=255)
    strip = LimitedStrip(raw, 1200)
    strip.setBrightness(255)
    strip.set_pattern("weiss", 15)
    for i in range(324):
        strip.setPixelColor(i, 0xFFFFFF)
    low = strip.allowed_brightness(10.0)
    for i in range(324):
        strip.setPixelColor(i, 0x100000)
    assert strip.allowed_brightness(11.0) == low   # gleiches Muster: hellstes Bild zaehlt noch
    strip.set_pattern("dunkel", 15)
    assert strip.allowed_brightness(12.0) == 255   # neues Muster: volle Helligkeit


def test_all_states_brightness_direct():
    assert {spec["brightness_mode"] for spec in effects.STATES.values()} == {"strip"}
    # Sternenhimmel im Power-Save: Spitze auf 255 normiert, damit der Regler (Vorgabe 23) direkt wirkt
    L = Layout(TOTAL, segments_from_strips(SIZES))
    peak = max(max(c) for t in range(0, 600) for c in effects.render("twinkle", L, t / 5, (0, 0, 0)))
    assert peak >= 200
    assert effects.STATES["power_save"]["brightness_default"] == 23


def test_twinkle_like_scale():
    """Sternenhimmel wie an der Waage: Sterne aus 3 Pixeln, rund jeder zehnte an, sanfte Farben, Rest dunkel,
    Sterne gehen ab und zu an/aus und schimmern leicht (keine Spruenge von Bild zu Bild)."""
    L = Layout(TOTAL, segments_from_strips(SIZES))
    frames = [effects.render("twinkle", L, k * 0.12, (0, 0, 0)) for k in range(0, 1000)]  # 2 Minuten wie im Dienst
    shares = [sum(1 for c in f if c != (0, 0, 0)) / L.n for f in frames]
    assert 0.03 < sum(shares) / len(shares) < 0.2 and max(shares) < 0.3
    for f in frames[::40]:
        lit = [i for i, c in enumerate(f) if c != (0, 0, 0)]
        for i in lit:                                  # Sterne aus gleichfarbigen Dreiergruppen
            same = [j for j in lit if L.seg[j] == L.seg[i] and L.k[j] // 3 == L.k[i] // 3]
            assert all(f[j] == f[i] for j in same)
        for i in lit:                                  # sanfte Farben: kein Kanal ganz aus, wenn der Stern hell ist
            if max(f[i]) > 120:
                assert min(f[i]) > 0
    toggles = sum(1 for a, b in zip(frames, frames[1:]) for i in range(L.n)
                  if (a[i] == (0, 0, 0)) != (b[i] == (0, 0, 0))) / 3
    assert 0.3 < toggles / 120 < 4                     # Sterne an/aus je Sekunde (Waage: etwa 1)
    jumps = [abs(max(b[i]) - max(a[i])) for a, b in zip(frames, frames[1:]) for i in range(L.n)
             if a[i] != (0, 0, 0) and b[i] != (0, 0, 0)]
    assert max(jumps) < 70                             # leichtes Flimmern (Waage: +-4 je Bild), keine Farbspruenge


def _warm(c) -> bool:
    """Rot/Orange/Gelb (geht auf dem kupferfarbenen Gehaeuse unter)."""
    import colorsys
    if max(c) < 20:
        return False
    h, sat, _ = colorsys.rgb_to_hsv(*(x / 255 for x in c))
    return sat > 0.5 and (h * 360 <= 65 or h * 360 >= 345)


def test_fixed_colors_not_warm_on_copper_housing():
    from leds import effects, game_lights as gl
    for state, spec in effects.STATES.items():
        assert not _warm(effects.parse_color(spec["color"])), state
    assert not _warm(effects.ERROR_COLOR)
    assert not any(_warm(c) for c in gl.SPIN_COLORS)
    for k in range(0, 101):
        color, _ = gl._countdown_color(100.0, {"duration": 100, "end": 100.0 + k})
        assert not _warm(color), k
    assert not _warm(gl.frame({"effect": "buzzer", "go": 105}, 1, 100.0)[0])
    for t in range(0, 31):
        assert not _warm(gl.frame({"effect": "bomb", "start": 0, "end": 30}, 1, float(t))[0]), t
    for age in (0.0, 0.3, 1.0, 1.9, 3.0):
        assert not _warm(gl.frame({"effect": "boom"}, 1, 10 + age, flash_started=10)[0]), age


def test_old_default_led_color_migrated(client):
    from backend.config_migration import ensure_config_defaults
    from backend.database import db_cursor
    with db_cursor() as (_, cur):
        for k, v in (("led_color_offline", "#FFFF00"), ("led_color_run", "#ffff00")):
            cur.execute("INSERT INTO app_state(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (k, v))
    ensure_config_defaults()
    with db_cursor() as (_, cur):
        vals = dict(cur.execute("SELECT key, value FROM app_state WHERE key LIKE 'led_color_%'").fetchall())
    assert vals["led_color_offline"] == "#b400ff"          # alte Vorgabe -> neue
    assert vals["led_color_run"] == "#ffff00"              # selbst gewaehlt (Gelb fuer "Nach einem Lauf") bleibt
    with db_cursor() as (_, cur):
        cur.execute("UPDATE app_state SET value='#123456' WHERE key='led_color_offline'")
    ensure_config_defaults()
    with db_cursor() as (_, cur):
        assert cur.execute("SELECT value FROM app_state WHERE key='led_color_offline'").fetchone()[0] == "#123456"
