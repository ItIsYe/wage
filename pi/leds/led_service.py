import os
import sqlite3
import time
from pathlib import Path

# Der Dienst wird als "python <ordner>/<dienst>.py" gestartet; sys.path[0] ist dann der Unterordner,
# nicht pi/. Ohne das Elternverzeichnis liessen sich backend/ und common/ nicht importieren.
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common.runtime import ServiceStop, install_stop_handler, seconds_since, seconds_since_latest  # noqa: E402

# WAGE_PI_DATA_DIR wie beim Backend (Tests, Entwicklung); Standard pi/data
DB = Path(os.getenv("WAGE_PI_DATA_DIR", str(Path(__file__).resolve().parents[1] / "data"))) / "wage_pi.sqlite3"
POLL_SECONDS = 1.0           # DB-Status alle 1s abfragen
POLL_SECONDS_POWERSAVE = 10.0 # DB-Status im Power-Save alle 10s
ANIM_SECONDS = 0.08          # LED-Animation alle 80ms (12 FPS) - stabiler bei 322 Pixeln
ANIM_SECONDS_POWERSAVE = 0.12 # Power-Save: Sternenhimmel flimmert im Takt der Waage (120 ms)
# Strombegrenzung: bei atmenden/wandernden Mustern mit dem hellsten Bild der letzten Sekunden rechnen, damit das
# Muster als Ganzes gedimmt wird statt oben abgeschnitten (siehe power_limit.py). Blitze nicht festhalten.
LIMIT_HOLD_SECONDS = 15.0
SPIKE_GAME_EFFECTS = ("flash", "boom")
REINIT_SECONDS = 10.0
# Wartezeit nach Dienststart, bevor die LEDs eingeschaltet werden: in den ersten Sekunden
# nach dem Booten braucht der Pi selbst den meisten Strom (Desktop, Kiosk-Browser, WLAN).
START_DELAY_SECONDS = float(os.getenv("WAGE_PI_LED_START_DELAY", "20"))
DEFAULT_MAX_CURRENT_MA = 1200


# Die Hauptschleife fragt die Konfiguration mehrfach pro Animations-Tick (80 ms) ab.
# Ohne Cache waren das rund 50 DB-Verbindungen pro Sekunde. Eine Sekunde Verzögerung
# bei Konfigurationsänderungen ist unkritisch.
_HW_CONFIG_TTL_SECONDS = 1.0
_hw_config_cache: dict = {}
_hw_config_cache_at = None


def _get_hw_config() -> dict:
    global _hw_config_cache, _hw_config_cache_at
    now = time.monotonic()
    if _hw_config_cache_at is not None and (now - _hw_config_cache_at) < _HW_CONFIG_TTL_SECONDS:
        return _hw_config_cache
    try:
        with sqlite3.connect(DB) as c:
            rows = c.execute(
                "SELECT key, value FROM app_state WHERE key IN "
                "('pi_led_brightness','pi_led_strip_sizes','power_save_after_minutes','last_run_received_at','last_activity_at','led_brightness_rainbow','led_brightness_pulse_offline','led_brightness_wave','led_brightness_power_save','led_brightness_boot','led_brightness_error','led_brightness_games','pi_led_max_current_ma',"
                "'pi_mode','pi_mode_boot','pi_mode_since','games_light','pi_led_layout','led_test','pi_led_total','pi_led_segments',"
                "'led_effect_online','led_effect_offline','led_effect_run','led_effect_power_save',"
                "'led_color_online','led_color_offline','led_color_run','led_color_power_save')"
            ).fetchall()
        _hw_config_cache = {r[0]: r[1] for r in rows}
    except Exception:
        # DB kurz nicht lesbar (z.B. gesperrt): letzten bekannten Stand behalten statt
        # auf Defaults zurückzufallen (das würde den Strip mit falscher Pixelzahl neu
        # initialisieren). Gibt es noch keinen Stand, greifen die Defaults der Aufrufer.
        pass
    _hw_config_cache_at = now
    return _hw_config_cache


DEFAULT_STRIP_SIZES = [80, 80, 82, 82]


def _get_strip_config() -> list[int]:
    """Pixel pro Streifen (aelterer Stand, z.B. "80,80,82,82"): Vorgabe fuer "Pixel gesamt" und fuer die
    Umrechnung einer aelteren Zuordnung je Streifen, solange keine Bereiche je Abschnitt gespeichert sind."""
    sizes_str = _get_hw_config().get("pi_led_strip_sizes", "")
    try:
        sizes = [max(1, int(x.strip())) for x in sizes_str.split(",") if x.strip()]
    except ValueError:
        sizes = []
    return sizes or list(DEFAULT_STRIP_SIZES)


def _get_led_count() -> int:
    """Pixel gesamt in der Kette ("pi_led_total"; ohne Wert die Summe der aelteren Streifengroessen)."""
    try:
        total = int(_get_hw_config().get("pi_led_total", ""))
        if 1 <= total <= 2000:
            return total
    except (TypeError, ValueError):
        pass
    return sum(_get_strip_config())


_layout_cache: tuple | None = None   # (Konfiguration als Schluessel, Layout)


def _get_layout():
    """Pixelpositionen aus dem Rahmen-Modell (layout.py); neu berechnet nur bei geaenderter Konfiguration.
    Ohne gespeicherte Bereiche gilt die Vorgabe bzw. die umgerechnete aeltere Zuordnung je Streifen."""
    global _layout_cache
    from layout import Layout, initial_segments
    hw = _get_hw_config()
    key = (_get_led_count(), hw.get("pi_led_segments", ""), tuple(_get_strip_config()), hw.get("pi_led_layout", ""))
    if _layout_cache is None or _layout_cache[0] != key:
        _layout_cache = (key, Layout(key[0], initial_segments(list(key[2]), key[1], key[3])))
    return _layout_cache[1]


def _get_max_current_ma() -> int:
    hw = _get_hw_config()
    try:
        return max(0, int(hw.get("pi_led_max_current_ma", DEFAULT_MAX_CURRENT_MA)))
    except (TypeError, ValueError):
        return DEFAULT_MAX_CURRENT_MA


def _as_brightness(value, default: int) -> int:
    """0..255 aus einem app_state-Wert; Unlesbares -> default (statt den Strip mit einem Fehler neu zu starten)."""
    try:
        return max(0, min(255, int(value)))
    except (TypeError, ValueError):
        return default


def _get_led_brightness() -> int:
    default = _as_brightness(os.getenv("WAGE_PI_LED_BRIGHTNESS", "32"), 32)
    return _as_brightness(_get_hw_config().get("pi_led_brightness", default), default)


class RunWatch:
    """Erkennt neue Laeufe an der hoechsten Lauf-ID. Die erste Abfrage nach dem Start legt nur den Stand fest;
    danach zaehlt jede neue ID - auch der allererste Lauf in einer bis dahin leeren Tabelle (frueher uebersehen,
    weil "keine Laeufe" und "noch nicht abgefragt" beide None waren)."""

    def __init__(self):
        self.known = False
        self.last_id = None

    def new_run(self, run_id) -> bool:
        fresh = self.known and run_id is not None and run_id != self.last_id
        self.known, self.last_id = True, run_id
        return fresh


_service_start = time.time()
STARTUP_GRACE_SECONDS = 120


def _games_light() -> dict | None:
    """Lichtzustand im Spiele-Modus (vom Spieldienst), sonst None."""
    try:
        from game_lights import current_light
        return current_light(_get_hw_config(), time.time())
    except Exception:
        return None


def _is_power_save() -> bool:
    if time.time() - _service_start < STARTUP_GRACE_SECONDS:
        return False
    if _games_light() is not None:
        return False  # Spiele-Modus: LEDs bleiben an (wie der Bildschirm)
    try:
        hw = _get_hw_config()
        minutes = int(hw.get("power_save_after_minutes", "1"))
        if minutes == 0:
            return False
        # Inaktivitaet = Zeit seit dem letzten Lauf ODER der letzten Bedienung (Touch, Start)
        age = seconds_since_latest(hw.get("last_run_received_at"), hw.get("last_activity_at"))
        if age is None:
            # Noch nie ein Lauf/eine Bedienung -> Service-Start als Referenz nehmen
            age = time.time() - _service_start
        return age / 60 >= minutes
    except Exception:
        return False

try:
    from backend.config import OFFLINE_THRESHOLD_SECONDS
except Exception:
    OFFLINE_THRESHOLD_SECONDS = 90


# set_state() wird in jedem Animations-Tick aufgerufen, der Wert ändert sich aber fast
# nie. Ohne Vergleich waren das rund 12 Schreib-Commits pro Sekunde (ca. 1 Mio. pro Tag)
# auf die SD-Karte. Geschrieben wird nur bei Änderung, sonst höchstens einmal pro Minute.
_STATE_REFRESH_SECONDS = 60.0
_last_written_state: dict = {}  # key -> (value, Zeitpunkt des letzten erfolgreichen Schreibens)


def set_state(key: str, value: str) -> None:
    now = time.monotonic()
    last = _last_written_state.get(key)
    if last is not None and last[0] == value and (now - last[1]) < _STATE_REFRESH_SECONDS:
        return
    try:
        with sqlite3.connect(DB) as c:
            c.execute(
                "INSERT INTO app_state(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value),
            )
            c.commit()
        _last_written_state[key] = (value, now)
    except Exception:
        pass


def get_status() -> dict:
    with sqlite3.connect(DB) as c:
        c.row_factory = sqlite3.Row
        app = {r["key"]: r["value"] for r in c.execute("SELECT key,value FROM app_state")}
        last_run = c.execute("SELECT id FROM runs ORDER BY id DESC LIMIT 1").fetchone()
        last_dev = c.execute("SELECT last_seen_at FROM devices ORDER BY last_seen_at DESC LIMIT 1").fetchone()
    return {
        "app": app,
        "last_run_id": int(last_run["id"]) if last_run else None,
        "last_seen": last_dev["last_seen_at"] if last_dev else None,
    }


def is_online(last_seen: str | None) -> bool:
    age = seconds_since(last_seen)
    return age is not None and age <= OFFLINE_THRESHOLD_SECONDS


# Aktuell am Strip eingestellte Helligkeit (rpi_ws281x skaliert beim Senden; ein Wechsel
# kostet nichts, wird aber nur bei Aenderung gesetzt).
_applied_brightness = None


def apply_brightness(strip, value: int) -> None:
    """Strip-Helligkeit (0-255) setzen. Jeder Zustand hat in der LED-Konfiguration seinen eigenen Regler, der
    diese Helligkeit direkt festlegt; die globale Helligkeit gilt nur noch fuer das Testlicht."""
    global _applied_brightness
    value = max(0, min(255, int(value)))
    if value != _applied_brightness:
        strip.setBrightness(value)
        _applied_brightness = value


def make_strip():
    global _applied_brightness
    _applied_brightness = None
    from rpi_ws281x import Color, PixelStrip

    from power_limit import LimitedStrip

    raw = PixelStrip(_get_led_count(), 18, brightness=_get_led_brightness())
    raw.begin()
    # Strombegrenzung: verhindert, dass der Strip die Versorgung des Pi in die Unterspannung zieht
    strip = LimitedStrip(raw, _get_max_current_ma())
    _applied_brightness = _get_led_brightness()
    return strip, Color


def release_strip(strip) -> None:
    """Hardware (DMA/PWM) des alten Strips freigeben. rpi_ws281x raeumt sonst erst beim Programmende auf
    (atexit, kein __del__): jede Neuinitialisierung liess den alten Treiber belegt zurueck."""
    if strip is None:
        return
    try:
        strip._cleanup()
    except Exception:
        pass


# So viele Status-Abfragen in Folge duerfen an der Datenbank scheitern (z.B. "database is locked" waehrend
# eines Backups), bevor die LEDs rot zeigen. Ein einzelner Fehler soll nicht kurz rot aufblitzen.
DB_ERROR_RED_AFTER = 5


def boot_sequence(strip, Color, layout=None):
    """Langsames Hochdimmen beim Start: 0 -> volle Helligkeit in 2 Sekunden (Pixel ohne Abschnitt bleiben aus)."""
    apply_brightness(strip, _get_led_brightness_for("led_brightness_boot", 40))
    steps = 20
    n = strip.numPixels()
    on = [layout is None or (j < layout.n and layout.mapped[j]) for j in range(n)]
    for i in range(steps + 1):
        v = int(255 * i / steps) // 3
        for j in range(n):
            strip.setPixelColor(j, Color(v, v, v) if on[j] else Color(0, 0, 0))
        strip.show()
        time.sleep(2.0 / steps)



def _get_led_brightness_for(key: str, default: int) -> int:
    """Liest Pattern-spezifische Helligkeit aus der DB."""
    return _as_brightness(_get_hw_config().get(key, default), default)



def fill(strip, value):
    for i in range(strip.numPixels()):
        strip.setPixelColor(i, value)
    strip.show()


def set_pattern(strip, key, hold: bool = True) -> None:
    """Der Strombegrenzung sagen, welches Muster laeuft (siehe LIMIT_HOLD_SECONDS)."""
    if hasattr(strip, "set_pattern"):
        strip.set_pattern(key, LIMIT_HOLD_SECONDS if hold else 0.0)


def show_frame(strip, Color, colors: list, color_scale: float = 1.0) -> list:
    """Farben (Kettenreihenfolge) an den Streifen geben; color_scale dimmt die Farben selbst (0..1).
    Liefert die gesetzten Farben (fuer das Live-Bild der Oberflaeche)."""
    n = strip.numPixels()
    sent = []
    for i in range(n):
        r, g, b = colors[i] if i < len(colors) else (0, 0, 0)
        if color_scale < 1.0:
            r, g, b = int(r * color_scale), int(g * color_scale), int(b * color_scale)
        strip.setPixelColor(i, Color(r, g, b))
        sent.append((r, g, b))
    strip.show()
    return sent


_preview_layout: tuple | None = None   # (Schluessel, Layout) fuer die Vorschau mit eingetragener Zuordnung


def preview_frame(spec: dict, total: int, t: float) -> tuple[list, int, float]:
    """Muster-Vorschau der LED-Konfiguration: (Farben, Streifen-Helligkeit, Farbskalierung).

    Nutzt die in der Seite eingetragene Zuordnung (spec["segments"]), sonst die gespeicherte. Die Pixelzahl
    bleibt die des laufenden Streifens (eine geaenderte Gesamtzahl gilt erst nach dem Speichern)."""
    global _preview_layout
    import effects
    from game_lights import preview_light, strip_frame
    from layout import Layout
    segments = spec.get("segments")
    if segments:
        key = (total, segments)
        if _preview_layout is None or _preview_layout[0] != key:
            _preview_layout = (key, Layout(total, segments))
        layout = _preview_layout[1]
    else:
        layout = _get_layout()
    if spec.get("game"):
        light = preview_light(spec["game"], t)
        colors = strip_frame(light, layout.sizes, t, light.get("at"), layout)
    else:
        colors = effects.render(spec.get("effect", "rainbow"), layout, t,
                                effects.parse_color(spec.get("color"), (255, 255, 255)))
    try:
        value, glob = int(spec.get("brightness", 80)), int(spec.get("global", 32))
    except (TypeError, ValueError):
        value, glob = 80, 32
    value, glob = max(0, min(255, value)), max(0, min(255, glob))
    if spec.get("mode") == "scale":
        return colors, glob, value / 255.0
    return colors, value, 1.0


def state_frame(state: str, layout, t: float) -> tuple[list, int, float]:
    """Muster eines Zustands (online/offline/run/power_save): (Farben, Streifen-Helligkeit, Farbskalierung).

    Der Regler des Zustands legt die Helligkeit des Streifens fest ("strip"); "scale" (Regler dimmt die Farben,
    Streifen mit globaler Helligkeit) gibt es nur noch fuer aeltere Aufrufer."""
    import effects
    spec = effects.STATES[state]
    effect, color = effects.state_choice(_get_hw_config(), state)
    value = _get_led_brightness_for(spec["brightness_key"], spec["brightness_default"])
    colors = effects.render(effect, layout, t, color)
    if spec["brightness_mode"] == "strip":
        return colors, value, 1.0
    return colors, _get_led_brightness(), value / 255.0


if __name__ == "__main__":
    import effects
    from common import ledlive

    set_state("led_status", "starting:white")

    strip = None
    Color = None
    last_init_try = 0.0
    last_led_count = None
    runs = RunWatch()
    blink_until = 0.0
    run_started = 0.0
    last_db_poll = 0.0
    last_live_write = 0.0
    status = "running:blue"
    online = False
    from game_lights import GameLightState
    game_light_state = GameLightState()
    db_errors = 0

    install_stop_handler()

    if START_DELAY_SECONDS > 0:
        set_state("led_status", "starting:delay")
        time.sleep(START_DELAY_SECONDS)

    # led_shutdown Flag beim Start zurücksetzen
    try:
        with __import__('sqlite3').connect(DB) as _c:
            _c.execute("INSERT INTO app_state(key,value) VALUES('led_shutdown','0') "
                      "ON CONFLICT(key) DO UPDATE SET value='0'")
            _c.commit()
    except Exception:
        pass

    next_tick = time.monotonic()
    try:
        while True:
            now = time.time()
            if strip is None and now - last_init_try >= REINIT_SECONDS:
                last_init_try = now
                try:
                    strip, Color = make_strip()
                    last_led_count = _get_led_count()
                    boot_sequence(strip, Color, _get_layout())
                    set_state("led_status", "starting:white")
                except Exception as exc:
                    set_state("led_status", f"degraded:{type(exc).__name__}")

            # Geänderte Pixelzahl -> Strip neu initialisieren. Helligkeitsänderungen braucht es dafür nicht:
            # apply_brightness() setzt sie im nächsten Tick (früher: Neuinitialisierung mit Hochdimmen).
            if strip is not None:
                strip.max_current_ma = _get_max_current_ma()  # wirkt sofort, ohne Neuinitialisierung
                current_count = _get_led_count()
                if current_count != last_led_count:
                    try:
                        fill(strip, Color(0, 0, 0))
                    except Exception:
                        pass
                    release_strip(strip)
                    strip = None
                    last_init_try = 0.0
                    continue

            # DB-Status alle POLL_SECONDS abfragen
            _poll_interval = POLL_SECONDS_POWERSAVE if _is_power_save() else POLL_SECONDS
            if now - last_db_poll >= _poll_interval:
                last_db_poll = now
                try:
                    # Shutdown-Signal prüfen
                    with __import__('sqlite3').connect(DB) as _c:
                        _sd = _c.execute("SELECT value FROM app_state WHERE key='led_shutdown'").fetchone()
                        if _sd and _sd[0] == '1':
                            if strip and Color:
                                fill(strip, Color(0, 0, 0))
                            break
                    s = get_status()
                    db_errors = 0
                    online = is_online(s["last_seen"])
                    current_status = "running:blue" if not s["last_seen"] else ("running:green" if online else "running:yellow")

                    # Im Spiele-Modus zeigt das Spiel selbst das Ergebnis an (kein eigenes Lauf-Muster)
                    if runs.new_run(s["last_run_id"]) and _games_light() is None:
                        run_started = now
                        blink_until = now + effects.RUN_EFFECT_SECONDS

                    if now < blink_until:
                        current_status = "event:run_received"
                    status = current_status
                except sqlite3.Error:
                    # Datenbank nicht lesbar: erst nach mehreren Fehlern in Folge rot anzeigen (Strip bleibt in Betrieb)
                    db_errors += 1
                    if db_errors >= DB_ERROR_RED_AFTER:
                        status = "error:red"
                except Exception as exc:
                    set_state("led_status", f"degraded:{type(exc).__name__}")
                    release_strip(strip)
                    strip = None
                    Color = None

            # LED-Animation bei jedem ANIM_SECONDS Tick rendern
            if strip and Color:
                try:
                    total = strip.numPixels()
                    layout = _get_layout()
                    power_save = _is_power_save()
                    status_shown = None
                    test = effects.active_test(_get_hw_config(), now)
                    if test is not None and "preview" in test:
                        # Muster-Vorschau aus der LED-Konfiguration (auch ungespeicherte Einstellungen)
                        spec = test["preview"]
                        colors, bright, cscale = preview_frame(spec, total, now)
                        set_pattern(strip, ("preview", spec.get("game") or spec.get("effect")),
                                    spec.get("game") not in SPIKE_GAME_EFFECTS)
                        apply_brightness(strip, bright)
                        sent = show_frame(strip, Color, colors, cscale)
                        status_shown = "preview"
                    elif test is not None:
                        # Testlicht aus der LED-Konfiguration: zeigt Anfang und Laufrichtung der Streifen
                        set_pattern(strip, ("test",), hold=False)
                        apply_brightness(strip, max(40, _get_led_brightness()))
                        sent = show_frame(strip, Color, effects.test_frame(layout, test))
                        status_shown = "test"
                    elif now < blink_until:
                        colors, bright, cscale = state_frame("run", layout, now - run_started)
                        set_pattern(strip, ("state", "run"))
                        apply_brightness(strip, bright)
                        sent = show_frame(strip, Color, colors, cscale)
                    elif power_save:
                        colors, bright, cscale = state_frame("power_save", layout, now)
                        set_pattern(strip, ("state", "power_save"))
                        apply_brightness(strip, bright)
                        sent = show_frame(strip, Color, colors, cscale)
                        status_shown = "power_save"
                    elif status == "error:red":
                        # Regler "Fehler" = Helligkeit des Streifens (wie bei allen Zustaenden)
                        set_pattern(strip, ("error",), hold=False)
                        apply_brightness(strip, _get_led_brightness_for("led_brightness_error", 100))
                        sent = show_frame(strip, Color, layout.apply_mask([effects.ERROR_COLOR] * total))
                    elif (game_light := _games_light()) is not None:
                        effect = game_light.get("effect", "lobby")
                        set_pattern(strip, ("games", effect), effect not in SPIKE_GAME_EFFECTS)
                        apply_brightness(strip, _get_led_brightness_for("led_brightness_games", 90))
                        sent = show_frame(strip, Color, game_light_state.frame(game_light, layout.sizes, now, layout)[:total])
                        status_shown = f"games:{game_light.get('effect', 'lobby')}"
                    else:
                        state_id = "online" if online else "offline"
                        colors, bright, cscale = state_frame(state_id, layout, now)
                        set_pattern(strip, ("state", state_id, effects.state_choice(_get_hw_config(), state_id)[0]))
                        apply_brightness(strip, bright)
                        sent = show_frame(strip, Color, colors, cscale)
                    set_state("led_status", status_shown or status)
                    # Live-Bild fuer die Oberflaeche, nur solange jemand zuschaut
                    if now - last_live_write >= ledlive.WRITE_EVERY_SECONDS and ledlive.live_requested(now):
                        last_live_write = now
                        limit = strip.limit_info() if hasattr(strip, "limit_info") else None
                        ledlive.write_frame(sent, _applied_brightness or 0, status_shown or status, limit)
                except Exception as exc:
                    set_state("led_status", f"degraded:{type(exc).__name__}")
                    release_strip(strip)
                    strip = None
                    Color = None

            # Fester Takt: bis zum naechsten Bild-Zeitpunkt schlafen (frueher: Arbeitszeit + 80 ms, dadurch
            # ungleichmaessige Abstaende). Im Power-Save langsamer, das spart CPU.
            period = ANIM_SECONDS_POWERSAVE if _is_power_save() else ANIM_SECONDS
            next_tick += period
            wait = next_tick - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            else:
                next_tick = time.monotonic()      # zu spaet dran (z.B. Neuinitialisierung): nicht aufholen
    except ServiceStop:
        # Dienst wird gestoppt (Herunterfahren, Neustart, Update): LEDs ausschalten. Ohne das behielt der
        # Streifen die letzte Farbe, auch wenn der Pi schon aus war (die LEDs haben eigene Versorgung).
        if strip is not None and Color is not None:
            try:
                fill(strip, Color(0, 0, 0))
            except Exception:
                pass
        release_strip(strip)
        set_state("led_status", "stopped")
        raise
