"""LED-Rahmen: Modell, Pixelpositionen, raeumliche Muster, Testlicht, API der LED-Konfiguration."""
import importlib
import json
import math
import sys
import time
from pathlib import Path

import pytest

from leds import effects
from leds import game_lights
from leds.layout import Layout, available_models, load_model, normalize_layout

SIZES = [80, 80, 82, 82]
LEDS_DIR = str(Path(__file__).resolve().parents[1] / "leds")


def _strip(L, s):
    return [i for i in range(L.n) if L.strip[i] == s]


def test_model_v42():
    assert "v42" in available_models()
    m = load_model("v42")
    assert [r["id"] for r in m["rings"]] == ["1", "2", "3", "4"]
    assert [round(r["z"], 1) for r in m["rings"]] == sorted(round(r["z"], 1) for r in m["rings"])
    for ring in m["rings"]:
        lit = sum(s["length"] for s in ring["segments"])
        assert 0 < lit <= ring["loop"] + 0.01
        for seg in ring["segments"]:
            assert 0 <= seg["s0"] < ring["loop"] and len(seg["pts"]) >= 2
    # Ringe 2 und 3 bestehen aus drei Abschnitten mit Luecken, 1 und 4 sind geschlossen
    assert [len(r["segments"]) for r in m["rings"]] == [1, 3, 3, 1]
    assert m["plates"] and m["carriers"] and m["hardware"]


def test_layout_default_order_start_and_direction():
    L = Layout(SIZES)
    assert L.n == sum(SIZES) and L.ring_count == 4
    for s in range(4):
        idx = _strip(L, s)
        assert len(idx) == SIZES[s] and {L.ring[i] for i in idx} == {s}
        assert {L.depth[i] for i in idx} == {s / 3}
    first, second = _strip(L, 0)[:2]
    assert L.x[first] > 90 and abs(L.y[first]) < 10          # Start rechts Mitte
    assert L.y[second] > L.y[first]                          # gegen den Uhrzeigersinn: rechts nach oben
    us = [L.u[i] for i in _strip(L, 0)]
    assert us == sorted(us) and 0 <= us[0] < 0.02 and us[-1] > 0.98


def test_layout_reverse_and_start_point():
    L = Layout(SIZES, {"strips": [{"ring": "1", "start": 0.25, "reverse": True}]})
    a, b = _strip(L, 0)[:2]
    assert L.y[a] > 55                                       # oben
    assert L.x[b] > L.x[a]                                   # im Uhrzeigersinn: oben nach rechts
    # die anderen Streifen behalten die Vorgabe
    assert L.config["strips"][1] == {"ring": "2", "start": 0.0, "reverse": False}


def test_layout_skips_gaps():
    L = Layout(SIZES)
    idx = _strip(L, 1)                                       # Ring 2: rechts und links Luecken ohne LEDs
    assert not [i for i in idx if L.x[i] > 90 and abs(L.y[i]) < 17]
    assert not [i for i in idx if L.x[i] < -90 and 23 < L.y[i] < 53]
    gaps = [math.dist((L.x[a], L.y[a]), (L.x[b], L.y[b])) for a, b in zip(idx, idx[1:])]
    pitch = sorted(gaps)[len(gaps) // 2]
    assert sum(1 for g in gaps if g > 3 * pitch) == 2        # zwei Luecken innerhalb der Kette
    # alle Pixel liegen auf der LED-Mittellinie (Abstand zur Ringmitte wie der Ring)
    assert all(abs(L.z[i] - L.z[idx[0]]) < 1e-9 for i in idx)


def test_layout_unmapped_invalid_and_more_strips():
    L = Layout([10, 10, 10, 10, 5], {"strips": [{"ring": ""}, {"ring": "9", "start": "x"}, "kaputt"]})
    assert L.config["strips"][0]["ring"] == ""
    assert L.config["strips"][1] == {"ring": "2", "start": 0.0, "reverse": False}
    assert L.config["strips"][4]["ring"] == ""               # mehr Streifen als Ringe
    s0 = _strip(L, 0)
    assert all(L.x[i] is None and L.ring[i] == -1 for i in s0)
    assert [L.u[i] for i in s0] == [L.f[i] for i in s0]
    assert L.pixels_json()[0][:3] == [None, None, None] and len(L.pixels_json()) == L.n
    assert normalize_layout("{kaputt", [5])["strips"] == [{"ring": "1", "start": 0.0, "reverse": False}]
    assert normalize_layout({"model": "../etc/passwd"}, [5])["model"] == "v42"


def test_all_effects_valid():
    L = Layout(SIZES)
    for eid in effects.EFFECTS:
        for t in (0.0, 1.7, 33.3):
            px = effects.render(eid, L, t, (255, 120, 0))
            assert len(px) == L.n and all(len(p) == 3 and all(0 <= c <= 255 for c in p) for p in px), eid
    assert {e["id"] for e in effects.catalog()} == set(effects.EFFECTS)


def test_effects_are_spatial():
    L = Layout(SIZES)
    # Regenbogen: gleiche Stelle im Umlauf hat auf allen Ringen fast dieselbe Farbe
    rb = effects.render("rainbow", L, 0.0)
    front = min(_strip(L, 0), key=lambda i: abs(L.u[i] - 0.3))
    back = min(_strip(L, 3), key=lambda i: abs(L.u[i] - 0.3))
    assert sum(abs(a - b) for a, b in zip(rb[front], rb[back])) < 150
    # Fuellstand: unten hell, oben dunkel, solange der Pegel niedrig ist
    lv = effects.render("level", L, 7.0 * 0.15, (0, 0, 255))
    low = [lv[i][2] for i in range(L.n) if L.ny[i] < -0.9]
    high = [lv[i][2] for i in range(L.n) if L.ny[i] > 0.9]
    assert min(low) > max(high)
    # Tiefenwelle: vorne und hinten verschieden hell
    dw = effects.render("depth_wave", L, 0.4, (255, 255, 255))
    assert dw[_strip(L, 0)[0]] != dw[_strip(L, 3)[0]]


def test_test_frame_and_active_test():
    L = Layout(SIZES)
    one = effects.test_frame(L, 2)
    s2 = _strip(L, 2)
    assert one[s2[0]] == (255, 255, 255) and one[s2[1]][1] > one[s2[-1]][1]
    assert all(one[i] == (0, 0, 0) for i in range(L.n) if L.strip[i] != 2)
    every = effects.test_frame(L, -1)
    assert all(every[_strip(L, s)[0]] == (255, 255, 255) for s in range(4))
    now = time.time()
    assert effects.active_test({"led_test": json.dumps({"strip": 1, "until": now + 10})}, now) == 1
    assert effects.active_test({"led_test": json.dumps({"strip": 1, "until": now - 1})}, now) is None
    assert effects.active_test({"led_test": ""}, now) is None
    assert effects.active_test({"led_test": "{kaputt"}, now) is None


def test_state_choice_defaults():
    assert effects.state_choice({}, "online") == ("rainbow", (0, 200, 255))
    vals = {"led_effect_offline": "orbit", "led_color_offline": "#ff0000"}
    assert effects.state_choice(vals, "offline") == ("orbit", (255, 0, 0))
    assert effects.state_choice({"led_effect_run": "gibtsnicht", "led_color_run": "lila"}, "run") == ("wave", (0, 255, 0))


def test_game_lights_spatial():
    L = Layout(SIZES)
    half = game_lights.frame({"effect": "countdown", "end": 110, "duration": 20}, L.n, 100.0, None, L)
    lit = [i for i in range(L.n) if max(half[i]) > 40]
    assert 0.4 * L.n < len(lit) < 0.6 * L.n
    assert min(L.y[i] for i in lit) > -5                      # der Bogen schrumpft zur Mitte oben
    # Blitz laeuft von vorne nach hinten
    fl = game_lights.frame({"effect": "flash"}, L.n, 100.05, 100.0, L)
    assert sum(fl[_strip(L, 0)[0]]) > sum(fl[_strip(L, 3)[0]])
    # ohne Layout wie bisher
    assert game_lights.strip_frame({"effect": "countdown", "end": 110, "duration": 20}, [10, 10], 100.0)[0] != (0, 0, 0)
    st = game_lights.GameLightState()
    assert len(st.frame({"effect": "spin", "until": 103}, L.sizes, 100.0, L)) == L.n


def test_led_service_state_frame_and_show():
    sys.path.insert(0, LEDS_DIR)
    try:
        led = importlib.import_module("led_service")
        led._hw_config_cache, led._hw_config_cache_at = {
            "pi_led_brightness": "32", "led_brightness_rainbow": "70", "led_brightness_pulse_offline": "51",
            "led_effect_offline": "solid", "led_color_offline": "#ff0000",
        }, time.monotonic() + 999
        L = led._get_layout()
        assert L.n == sum(SIZES) and led._get_layout() is L          # zwischengespeichert
        colors, bright, scale = led.state_frame("online", L, 1.0)
        assert bright == 70 and scale == 1.0 and len(colors) == L.n
        colors, bright, scale = led.state_frame("offline", L, 1.0)
        assert bright == 32 and abs(scale - 0.2) < 1e-9 and colors[0] == (255, 0, 0)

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

BASE = {"pi_led_strip_sizes": "80,80,82,82", "led_brightness_rainbow": 1, "led_brightness_pulse_offline": 1,
        "led_brightness_wave": 1, "led_brightness_power_save": 1, "led_brightness_boot": 1, "led_brightness_error": 1}


def test_api_layout_and_states_roundtrip(client):
    cfg = client.get("/api/v1/config/leds").json()
    assert cfg["pi_led_layout"]["strips"][0] == {"ring": "1", "start": 0.0, "reverse": False}
    assert cfg["led_states"]["online"] == {"effect": "rainbow", "color": "#00c8ff"}
    layout = {"model": "v42", "strips": [{"ring": "4", "start": 0.5, "reverse": True}]}
    states = {"offline": {"effect": "orbit", "color": "#FF0000"}}
    assert client.post("/api/v1/config/leds", json={**BASE, "pi_led_layout": layout, "led_states": states}).status_code == 200
    cfg = client.get("/api/v1/config/leds").json()
    assert cfg["pi_led_layout"]["strips"][0] == {"ring": "4", "start": 0.5, "reverse": True}
    assert len(cfg["pi_led_layout"]["strips"]) == 4
    assert cfg["led_states"]["offline"] == {"effect": "orbit", "color": "#ff0000"}
    # ohne Layout/Zustaende bleibt der Stand
    assert client.post("/api/v1/config/leds", json=BASE).status_code == 200
    assert client.get("/api/v1/config/leds").json()["led_states"]["offline"]["effect"] == "orbit"
    bad = lambda **kw: client.post("/api/v1/config/leds", json={**BASE, **kw}).status_code
    assert bad(led_states={"offline": {"effect": "gibtsnicht", "color": "#ff0000"}}) == 422
    assert bad(led_states={"offline": {"effect": "orbit", "color": "rot"}}) == 422
    assert bad(led_states={"irgendwas": {"effect": "orbit", "color": "#ff0000"}}) == 422


def test_api_model_layout_preview(client):
    m = client.get("/api/v1/config/leds/model").json()
    assert m["model"]["name"] == "V42" and len(m["model"]["rings"]) == 4
    assert {e["id"] for e in m["effects"]} == set(effects.EFFECTS) and len(m["states"]) == 4
    assert client.get("/api/v1/config/leds/model?name=nix").status_code == 404
    lay = client.post("/api/v1/config/leds/layout", json={"pi_led_strip_sizes": "10,5", "pi_led_layout": {"strips": [{"ring": "3"}]}}).json()
    assert len(lay["pixels"]) == 15 and lay["config"]["strips"][0]["ring"] == "3"
    assert client.post("/api/v1/config/leds/layout", json={"pi_led_strip_sizes": "0"}).status_code == 422
    pv = client.post("/api/v1/config/leds/preview", json={"pi_led_strip_sizes": "10,5", "effect": "orbit", "color": "#00ff00", "frames": 4}).json()
    assert len(pv["frames"]) == 4 and all(len(f) == 15 * 6 for f in pv["frames"])
    tf = client.post("/api/v1/config/leds/preview", json={"pi_led_strip_sizes": "10,5", "test_strip": 1, "frames": 1}).json()
    assert tf["frames"][0][60:66] == "ffffff"                # erstes Pixel von Streifen 2 weiss
    for game in ("lobby", "countdown", "spin", "flash", "boom", "party"):
        g = client.post("/api/v1/config/leds/preview", json={"game": game, "t0": 1000.0, "frames": 3}).json()
        assert len(g["frames"]) == 3 and len(g["frames"][0]) == sum(SIZES) * 6
    assert client.post("/api/v1/config/leds/preview", json={"effect": "gibtsnicht"}).status_code == 422
    assert client.post("/api/v1/config/leds/preview", json={"effect": "orbit", "frames": 99}).status_code == 422


def test_api_test_light_and_live(client, tmp_path, monkeypatch):
    from backend.database import db_cursor
    from common import ledlive

    assert client.post("/api/v1/config/leds/test", json={"strip": 2, "seconds": 30}).status_code == 200
    with db_cursor() as (_, cur):
        value = cur.execute("SELECT value FROM app_state WHERE key='led_test'").fetchone()["value"]
    assert effects.active_test({"led_test": value}, time.time()) == 2
    assert client.post("/api/v1/config/leds/test", json={"strip": 2, "seconds": 999}).status_code == 422
    assert client.delete("/api/v1/config/leds/test").status_code == 200
    with db_cursor() as (_, cur):
        assert cur.execute("SELECT value FROM app_state WHERE key='led_test'").fetchone()["value"] == ""

    monkeypatch.setenv("WAGE_PI_RUNTIME_DIR", str(tmp_path))
    assert client.get("/api/v1/config/leds/live").json() == {"ok": False}
    assert ledlive.live_requested()                          # die Abfrage hat die Anfrage-Datei beruehrt
    ledlive.write_frame([(255, 0, 16), (1, 2, 3)], 40, "running:green")
    live = client.get("/api/v1/config/leds/live").json()
    assert live["ok"] and live["rgb"] == "ff0010010203" and live["brightness"] == 40 and live["status"] == "running:green"


def test_led_config_page_loads_script(client):
    html = client.get("/config/leds").text
    assert "led-config.js" in html and 'id="led3d"' in html
    assert client.get("/static/led-config.js").status_code == 200


@pytest.mark.parametrize("name", ["v42"])
def test_model_json_has_no_internal_fields(name):
    raw = json.loads((Path(LEDS_DIR) / "models" / f"{name}.json").read_text())
    assert "_cum" not in json.dumps(raw)
