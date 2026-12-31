import os
import sqlite3
import time
from pathlib import Path

# Der Dienst wird als "python <ordner>/<dienst>.py" gestartet; sys.path[0] ist dann der Unterordner,
# nicht pi/. Ohne das Elternverzeichnis liessen sich backend/ und common/ nicht importieren.
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common import power, ramfile  # noqa: E402
from common.runtime import ServiceStop, Watchdog, install_stop_handler, seconds_since, system_stop_kind  # noqa: E402
from common.state import CachedReader, ChangeWriter, Store  # noqa: E402

# WAGE_PI_DATA_DIR wie beim Backend (Tests, Entwicklung); Standard pi/data
DB = Path(os.getenv("WAGE_PI_DATA_DIR", str(Path(__file__).resolve().parents[1] / "data"))) / "wage_pi.sqlite3"
POLL_SECONDS = 1.0           # DB-Status alle 1s abfragen
POLL_SECONDS_POWERSAVE = 10.0 # DB-Status im Power-Save alle 10s
ANIM_SECONDS = 0.04          # LED-Animation 25 Bilder/s (frueher 12,5) - siehe FrameClock
ANIM_SECONDS_MAX = 0.08      # langsamster Takt, falls der Pi die 25 Bilder/s nicht schafft
ANIM_SECONDS_POWERSAVE = 0.12 # Power-Save: Sternenhimmel flimmert im Takt der Waage (120 ms)
# Strombegrenzung: bei atmenden/wandernden Mustern mit dem hellsten Bild der letzten Sekunden rechnen, damit das
# Muster als Ganzes gedimmt wird statt oben abgeschnitten (siehe power_limit.py). Blitze nicht festhalten.
LIMIT_HOLD_SECONDS = 15.0
SPIKE_GAME_EFFECTS = ("flash", "boom")
REINIT_SECONDS = 10.0
# Wartezeit nach Dienststart, bevor die LEDs eingeschaltet werden. Beim Booten wartet jetzt die Unit selbst
# (scripts/boot_gate.sh: ab 20 s und wenn die CPU zur Ruhe kommt) - frueher lagen hier fest 20 s, auch bei jedem
# Neustart des Dienstes (Update, Watchdog), und die LEDs waren dann jedes Mal 20 s dunkel.
START_DELAY_SECONDS = float(os.getenv("WAGE_PI_LED_START_DELAY", "0"))
DEFAULT_MAX_CURRENT_MA = 1200
# Abschalt-Signal (led_shutdown) gesetzt, aber der Pi faehrt nach so vielen Sekunden immer noch: wieder einschalten
SHUTDOWN_GIVEUP_SECONDS = 120.0
POWER_INFO_FILE = ramfile.LED_POWER_FILE   # Strombegrenzung und Unterspannung fuer die Gesundheits-Seite

CONFIG_KEYS = (
    "pi_led_brightness", "pi_led_strip_sizes", "power_save_after_minutes", "last_run_received_at", "last_activity_at",
    "led_brightness_rainbow", "led_brightness_pulse_offline", "led_brightness_wave", "led_brightness_power_save",
    "led_brightness_boot", "led_brightness_error", "led_brightness_games", "pi_led_max_current_ma",
    "pi_mode", "pi_mode_boot", "pi_mode_since", "games_light", "pi_led_layout", "led_test", "pi_led_total",
    "pi_led_segments", "led_effect_online", "led_effect_offline", "led_effect_run", "led_effect_power_save",
    "led_color_online", "led_color_offline", "led_color_run", "led_color_power_save",
)

store = Store(DB)
# Die Hauptschleife fragt die Konfiguration mehrfach pro Bild ab; gelesen wird hoechstens einmal pro Sekunde
# (eine Sekunde Verzoegerung bei Aenderungen ist unkritisch). Ist die Datenbank kurz nicht lesbar, bleibt der
# letzte Stand (sonst wuerde der Strip mit falscher Pixelzahl neu initialisiert).
_config = CachedReader(store, CONFIG_KEYS, ttl=1.0)
# Status nur bei Aenderung schreiben (frueher zusaetzlich jede Minute: ~1500 Schreibvorgaenge am Tag)
_status_writer = ChangeWriter(store)


def _get_hw_config() -> dict:
    return _config.get()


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


_shared_power: tuple[float, dict | None] = (-1e9, None)


def _power_state(now_mono: float) -> dict | None:
    """Energiesparzustand des Bildschirm-Dienstes (common/power.py), hoechstens einmal pro Sekunde gelesen."""
    global _shared_power
    if now_mono - _shared_power[0] >= 1.0:
        _shared_power = (now_mono, power.shared_state())
    return _shared_power[1]


def _is_power_save(now: float | None = None) -> bool:
    """Energiesparen: wie der Bildschirm-Dienst entscheidet (gemeinsamer Zustand). Laeuft er nicht, selbst rechnen
    (Zeit seit dem letzten Lauf oder der letzten Bedienung; ohne beides seit dem Dienststart)."""
    now = time.time() if now is None else now
    if now - _service_start < STARTUP_GRACE_SECONDS:
        return False
    if _games_light() is not None:
        return False  # Spiele-Modus: LEDs bleiben an (wie der Bildschirm)
    try:
        hw = _get_hw_config()
        followed = power.follow(hw, _power_state(time.monotonic()))
        if followed is not None:
            return followed
        return power.idle_power_save(hw, fallback_idle=now - _service_start)
    except Exception:
        return False


try:
    from backend.config import OFFLINE_THRESHOLD_SECONDS
except Exception:
    OFFLINE_THRESHOLD_SECONDS = 90


def set_state(key: str, value: str) -> None:
    """Zustand fuer die Oberflaeche (led_status), nur bei Aenderung geschrieben."""
    _status_writer.put(key, value)


def get_status() -> dict:
    """Neuester Lauf, letzter Kontakt der Waage und Abschalt-Signal in einer Verbindung.
    (Frueher wurde dazu jede Sekunde die ganze Tabelle app_state gelesen - samt LED-Modell - und nicht benutzt.)"""
    c = store.connect(readonly=True)
    try:
        last_run = c.execute("SELECT id FROM runs ORDER BY id DESC LIMIT 1").fetchone()
        last_dev = c.execute("SELECT last_seen_at FROM devices ORDER BY last_seen_at DESC LIMIT 1").fetchone()
        shutdown = c.execute("SELECT value FROM app_state WHERE key='led_shutdown'").fetchone()
    finally:
        c.close()
    return {
        "last_run_id": int(last_run[0]) if last_run else None,
        "last_seen": last_dev[0] if last_dev else None,
        "shutdown": bool(shutdown and shutdown[0] == "1"),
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


def show_frame(strip, Color, colors: list, color_scale: float = 1.0, collect: bool = True) -> list:
    """Farben (Kettenreihenfolge) an den Streifen geben; color_scale dimmt die Farben selbst (0..1).
    Liefert die gesetzten Farben (fuer das Live-Bild der Oberflaeche; collect=False: leere Liste, spart Arbeit)."""
    n = strip.numPixels()
    m = min(n, len(colors))
    if color_scale < 1.0:
        rgb = [(int(c[0] * color_scale), int(c[1] * color_scale), int(c[2] * color_scale)) for c in colors[:m]]
    else:
        rgb = colors[:m]
    if hasattr(strip, "set_all"):
        # LimitedStrip: alle Pixel in einem Aufruf (Farbwert wie rpi_ws281x.Color: rot<<16 | gruen<<8 | blau)
        strip.set_all([(int(c[0]) << 16) | (int(c[1]) << 8) | int(c[2]) for c in rgb])
    else:
        set_px = strip.setPixelColor
        for i, c in enumerate(rgb):
            set_px(i, Color(c[0], c[1], c[2]))
        black = Color(0, 0, 0)
        for i in range(m, n):
            set_px(i, black)
    strip.show()
    if not collect:
        return []
    return [tuple(c) for c in rgb] + [(0, 0, 0)] * (n - m)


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


class FrameClock:
    """Takt der Animation: 25 Bilder/s, solange der Pi das locker schafft. Braucht ein Bild laenger (viele Pixel,
    Pi unter Last), wird der Takt langsamer (bis ANIM_SECONDS_MAX), damit der LED-Dienst hoechstens etwa 40 % eines
    Kerns belegt. Fester Takt statt "Arbeitszeit + Pause": gleichmaessige Abstaende zwischen den Bildern."""

    def __init__(self, fast: float = ANIM_SECONDS, slow: float = ANIM_SECONDS_MAX, clock=time.monotonic):
        self.fast, self.slow, self.clock = fast, slow, clock
        self.work = 0.0                 # gleitender Mittelwert der Rechenzeit je Bild
        self.next_tick = clock()
        self._started = self.next_tick

    def begin(self) -> None:
        self._started = self.clock()

    def period(self, power_save: bool) -> float:
        if power_save:
            return ANIM_SECONDS_POWERSAVE
        return min(self.slow, max(self.fast, self.work * 2.5))

    def wait(self, power_save: bool, sleep=time.sleep) -> None:
        now = self.clock()
        self.work = 0.9 * self.work + 0.1 * (now - self._started)
        self.next_tick += self.period(power_save)
        delay = self.next_tick - now
        if delay > 0:
            sleep(delay)
        else:
            self.next_tick = now            # zu spaet dran (z.B. Neuinitialisierung): nicht aufholen


def _publish_power_info(guard, configured_ma: int, strip) -> None:
    info = guard.info(configured_ma)
    if strip is not None and hasattr(strip, "limit_info"):
        info["limit"] = strip.limit_info()
    ramfile.write_json(POWER_INFO_FILE, info)


if __name__ == "__main__":
    import effects
    from common import ledlive
    from undervoltage import UndervoltageGuard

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
    last_power_info = 0.0
    status = "running:blue"
    online = False
    from game_lights import GameLightState
    game_light_state = GameLightState()
    db_errors = 0
    watchdog = Watchdog()
    guard = UndervoltageGuard()

    install_stop_handler()

    if START_DELAY_SECONDS > 0:
        set_state("led_status", "starting:delay")
        watchdog.ping()
        time.sleep(START_DELAY_SECONDS)

    # Das Abschalt-Signal vom letzten Herunterfahren setzt hw_power_mgmt.sh beim Booten zurueck. Hier nicht: startet der
    # Dienst neu, waehrend der Pi gerade herunterfaehrt (z.B. Auto-Shutdown wartet noch auf den Monitor), gingen die
    # LEDs sonst kurz wieder an.
    shutdown_since = None

    frames = FrameClock()
    try:
        while True:
            watchdog.ping()
            frames.begin()
            now = time.time()
            power_save = _is_power_save(now)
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
            configured_ma = _get_max_current_ma()
            guard.update()
            if strip is not None:
                # wirkt sofort, ohne Neuinitialisierung; bei Unterspannung gesenkt (undervoltage.py)
                strip.max_current_ma = guard.limit(configured_ma)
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
            if now - last_power_info >= 5.0:
                last_power_info = now
                _publish_power_info(guard, configured_ma, strip)

            # DB-Status alle POLL_SECONDS abfragen
            _poll_interval = POLL_SECONDS_POWERSAVE if power_save else POLL_SECONDS
            if now - last_db_poll >= _poll_interval:
                last_db_poll = now
                try:
                    s = get_status()
                    if s["shutdown"]:
                        # Herunterfahren ueber die Oberflaeche / Auto-Shutdown: LEDs aus und aus bleiben. Frueher
                        # beendete sich der Dienst; systemd startete ihn nach 5 s neu, und die LEDs gingen wieder an.
                        if shutdown_since is None:
                            shutdown_since = time.monotonic()
                            if strip and Color:
                                fill(strip, Color(0, 0, 0))
                            set_state("led_status", "shutdown")
                        elif time.monotonic() - shutdown_since > SHUTDOWN_GIVEUP_SECONDS and system_stop_kind() is None:
                            store.put("led_shutdown", "0")      # das Herunterfahren kam nicht (z.B. sudo fehlt)
                            shutdown_since = None
                    else:
                        shutdown_since = None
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

            # Ein Bild rendern (nicht beim Herunterfahren: dann bleiben die LEDs aus)
            if strip and Color and shutdown_since is None:
                try:
                    total = strip.numPixels()
                    layout = _get_layout()
                    status_shown = None
                    live = now - last_live_write >= ledlive.WRITE_EVERY_SECONDS and ledlive.live_requested(now)
                    test = effects.active_test(_get_hw_config(), now)
                    if test is not None and "preview" in test:
                        # Muster-Vorschau aus der LED-Konfiguration (auch ungespeicherte Einstellungen)
                        spec = test["preview"]
                        colors, bright, cscale = preview_frame(spec, total, now)
                        set_pattern(strip, ("preview", spec.get("game") or spec.get("effect")),
                                    spec.get("game") not in SPIKE_GAME_EFFECTS)
                        apply_brightness(strip, bright)
                        sent = show_frame(strip, Color, colors, cscale, live)
                        status_shown = "preview"
                    elif test is not None:
                        # Testlicht aus der LED-Konfiguration: zeigt Anfang und Laufrichtung der Streifen
                        set_pattern(strip, ("test",), hold=False)
                        apply_brightness(strip, max(40, _get_led_brightness()))
                        sent = show_frame(strip, Color, effects.test_frame(layout, test), 1.0, live)
                        status_shown = "test"
                    elif now < blink_until:
                        colors, bright, cscale = state_frame("run", layout, now - run_started)
                        set_pattern(strip, ("state", "run"))
                        apply_brightness(strip, bright)
                        sent = show_frame(strip, Color, colors, cscale, live)
                    elif power_save:
                        colors, bright, cscale = state_frame("power_save", layout, now)
                        set_pattern(strip, ("state", "power_save"))
                        apply_brightness(strip, bright)
                        sent = show_frame(strip, Color, colors, cscale, live)
                        status_shown = "power_save"
                    elif status == "error:red":
                        # Regler "Fehler" = Helligkeit des Streifens (wie bei allen Zustaenden)
                        set_pattern(strip, ("error",), hold=False)
                        apply_brightness(strip, _get_led_brightness_for("led_brightness_error", 100))
                        sent = show_frame(strip, Color, layout.apply_mask([effects.ERROR_COLOR] * total), 1.0, live)
                    elif (game_light := _games_light()) is not None:
                        effect = game_light.get("effect", "lobby")
                        set_pattern(strip, ("games", effect), effect not in SPIKE_GAME_EFFECTS)
                        apply_brightness(strip, _get_led_brightness_for("led_brightness_games", 90))
                        sent = show_frame(strip, Color, game_light_state.frame(game_light, layout.sizes, now, layout)[:total],
                                          1.0, live)
                        status_shown = f"games:{game_light.get('effect', 'lobby')}"
                    else:
                        state_id = "online" if online else "offline"
                        colors, bright, cscale = state_frame(state_id, layout, now)
                        set_pattern(strip, ("state", state_id, effects.state_choice(_get_hw_config(), state_id)[0]))
                        apply_brightness(strip, bright)
                        sent = show_frame(strip, Color, colors, cscale, live)
                    set_state("led_status", status_shown or status)
                    # Live-Bild fuer die Oberflaeche, nur solange jemand zuschaut
                    if live:
                        last_live_write = now
                        limit = strip.limit_info() if hasattr(strip, "limit_info") else None
                        ledlive.write_frame(sent, _applied_brightness or 0, status_shown or status, limit)
                except Exception as exc:
                    set_state("led_status", f"degraded:{type(exc).__name__}")
                    release_strip(strip)
                    strip = None
                    Color = None

            # Bis zum naechsten Bild warten (im Power-Save langsamer, das spart CPU)
            frames.wait(power_save or shutdown_since is not None)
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
