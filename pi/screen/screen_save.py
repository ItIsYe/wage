#!/usr/bin/env python3
"""
wage-pi-screen-save: Schaltet den Pi-Bildschirm aus, wenn X Minuten weder ein Lauf
eingegangen ist noch der Bildschirm bedient wurde. Aktiviert ihn bei neuem Lauf, Touch, Maus oder Tastatur wieder.
Nach auto_shutdown_after_minutes (Standard 10, 0 = aus) faehrt der Pi herunter.
Debug-Modus: Bildschirm bleibt an und kein Auto-Shutdown (zum Arbeiten am Pi).
Spiele-Modus: Bildschirm bleibt an; Auto-Shutdown erst, wenn so lange niemand spielt.

Dieser Dienst entscheidet auch fuer LEDs und OLED, ob Energiesparen gilt (common/power.py): sie folgen ihm, statt
mit eigenen Schonzeiten und Ausnahmen selbst zu rechnen.

Abschalten (screen/display.py): DSI-Displays ueber ihr Backlight. HDMI-Monitore haben keins; dort gibt es zwei
Arten (Einstellung screen_off_mode):
- "black" (Vorgabe): Schwarzbild. Der Kiosk legt eine schwarze Flaeche ueber die Seite (app_state screen_blank_since),
  der Monitor bleibt an. Noetig fuer Monitore, die im Standby auch ihren Touch abschalten - sonst weckt keine
  Beruehrung den Bildschirm.
  Zusaetzlich (screen_ddc_dim, Vorgabe an) dreht der Dienst die Helligkeit des Monitors per DDC/CI (screen/ddc.py)
  auf 0 und danach zurueck - falls der Monitor das kann.
- "off": Ausgang unter Wayland (labwc) per wlopm (DPMS) bzw. wlr-randr abschalten.

Bedienung (Touch, Dienststart) wird als last_activity_at gespeichert, Laeufe als last_run_received_at.
Erkannte Eingabegeraete und der DDC-Zustand stehen im Arbeitsspeicher (INPUT_FILE), nicht in der Datenbank:
sie aenderten sich bei jeder Bedienung und wurden alle paar Sekunden auf die SD-Karte geschrieben.
"""
import signal
import subprocess
import threading
import time
from pathlib import Path

# Der Dienst wird als "python <ordner>/<dienst>.py" gestartet; sys.path[0] ist dann der Unterordner,
# nicht pi/. Ohne das Elternverzeichnis liessen sich backend/ und common/ nicht importieren.
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common import mode as mode_mod  # noqa: E402
from common import power, ramfile  # noqa: E402
from common.runtime import Watchdog  # noqa: E402
from common.state import Store, now_iso  # noqa: E402
from screen import display  # noqa: E402
from screen.ddc import DdcDimmer  # noqa: E402
from screen.inputwatch import InputWatcher  # noqa: E402

SCREEN_MODES = ("black", "off")
BLANK_KEY = "screen_blank_since"      # Schwarzbild seit (ISO-Zeit), leer = Bildschirm normal
INPUT_FILE = ramfile.SCREEN_INPUT_FILE  # erkannte Eingabegeraete, letzte Bedienung, DDC-Zustand (Konfig-Seite)
CONFIG_KEYS = ("power_save_after_minutes", "auto_shutdown_after_minutes", "last_run_received_at", "last_activity_at",
               "debug_mode", "pi_mode", "pi_mode_boot", "screen_off_mode", "screen_ddc_dim")

POLL_SECONDS = 10.0
STARTUP_GRACE_SECONDS = 300  # 5 Minuten nach dem Start kein Energiesparen
DEFAULT_SHUTDOWN_AFTER_MINUTES = 10
ACTIVITY_WRITE_SECONDS = 30.0  # Bedienung bei hellem Bildschirm hoechstens so oft speichern (SD-Karte)
DDC_RETRY_SECONDS = 30.0

store = Store()
_screen_off = False
_off_since = ""              # Beginn des Energiesparens (ISO-Zeit), fuer LEDs/OLED
_touch_wakeup = False
_last_input_mono = -1e9      # letzte erkannte Bedienung (time.monotonic), unabhaengig von Uhr und Datenbank
_last_activity_write = -1e9
_wake = threading.Event()    # Touch bei dunklem Bildschirm -> Hauptschleife sofort wecken
_start_time = time.monotonic()
_off_style = ("black", False)  # (Art, DDC dimmen) beim letzten Ausschalten
_seen_activity: tuple | None = None   # zuletzt gelesene (last_activity_at, last_run_received_at)
_activity_mono = time.monotonic()     # wann sie sich zuletzt geaendert haben (time.monotonic)


def _store_input_info(info: dict | None = None) -> None:
    ramfile.write_json(INPUT_FILE, dict(_watcher.info if info is None else info))


def _ddc_status(text: str) -> None:
    _watcher.info["ddc"] = text
    _store_input_info()


def _note_input() -> None:
    """Bedienung erkannt (aus dem Eingabe-Thread): Hauptschleife wecken."""
    global _touch_wakeup, _last_input_mono
    _touch_wakeup = True
    _last_input_mono = time.monotonic()
    if _screen_off:
        _wake.set()


_watcher = InputWatcher(_note_input, _store_input_info, screen_off=lambda: _screen_off)
_ddc = DdcDimmer(store, _ddc_status)


def _get_config() -> dict:
    """Einstellungen und Zeitstempel in EINER Abfrage; {} wenn die Datenbank nicht lesbar ist."""
    return store.read(CONFIG_KEYS) or {}


def _is_debug_mode(cfg: dict) -> bool:
    """Debug-Modus: Bildschirm bleibt an, kein Auto-Shutdown."""
    return str(cfg.get("debug_mode", "0")) == "1"


def save_after_minutes(cfg: dict) -> int:
    return power.save_after_minutes(cfg)


def _shutdown_after_minutes(cfg: dict) -> int:
    try:
        return int(cfg.get("auto_shutdown_after_minutes", DEFAULT_SHUTDOWN_AFTER_MINUTES))
    except (TypeError, ValueError):
        return DEFAULT_SHUTDOWN_AFTER_MINUTES


def _inactivity_minutes(cfg: dict) -> float | None:
    """Minuten seit dem letzten Lauf oder der letzten Bedienung; None, wenn beides unbekannt ist."""
    idle = power.idle_seconds(cfg)
    return None if idle is None else idle / 60


def monotonic_idle_minutes(cfg: dict, now_mono: float) -> float:
    """Minuten, seit sich Lauf- oder Bedienungszeit in der Datenbank zuletzt geaendert hat - gemessen mit der
    monotonen Uhr. Schuetzt vor Spruengen der Uhrzeit: der Pi hat keine Batterie-Uhr und startet mit der Zeit des
    letzten Herunterfahrens; stellt NTP die Uhr danach um Stunden vor, sah die letzte Bedienung (beim Dienststart
    gespeichert) uralt aus und der Pi fuhr schon nach der Schonzeit herunter statt nach der eingestellten Zeit."""
    global _seen_activity, _activity_mono
    key = (cfg.get("last_activity_at"), cfg.get("last_run_received_at"))
    if key != _seen_activity:
        _seen_activity, _activity_mono = key, now_mono
    return (now_mono - _activity_mono) / 60


def decide(cfg: dict, uptime_s: float, mono_idle: float | None = None) -> tuple[bool, bool]:
    """(Bildschirm aus?, herunterfahren?) aus EINER Konfigurations-Abfrage.

    Konnte die Datenbank nicht gelesen werden (cfg leer), passiert nichts: die Inaktivitaet ist dann
    unbekannt. Frueher wurde der Debug-Modus getrennt abgefragt - scheiterte nur diese zweite Abfrage
    (Datenbank kurz gesperrt), galt er als aus und der Pi fuhr trotzdem herunter.
    mono_idle: Ruhezeit nach der monotonen Uhr (monotonic_idle_minutes); es zaehlt die kleinere.
    """
    if not cfg or uptime_s < STARTUP_GRACE_SECONDS or _is_debug_mode(cfg):
        return False, False
    idle = _inactivity_minutes(cfg)
    if mono_idle is not None:
        idle = mono_idle if idle is None or idle < 0 else min(idle, mono_idle)
    if idle is None:
        return False, False
    save_after = save_after_minutes(cfg)
    shutdown_after = _shutdown_after_minutes(cfg)
    shutdown = shutdown_after > 0 and idle >= shutdown_after
    if mode_mod.effective_mode(cfg) == mode_mod.MODE_GAMES:
        # Spielbildschirm bleibt an (Lobby mit QR-Code); ausgeschaltet wird erst, wenn lange niemand
        # spielt - der Spieldienst meldet verbundene Spieler als Aktivitaet
        return False, shutdown
    return (save_after > 0 and idle >= save_after), shutdown


def recently_touched(cfg: dict, now_mono: float, last_input_mono: float) -> bool:
    """Wurde in den letzten Power-Save-Minuten bedient (Touch/Maus/Tastatur, selbst erkannt)? Dann bleibt der
    Bildschirm an - auch wenn die Datenbank anderes sagt (Schreibfehler, Sprung der Uhr nach einem Zeitabgleich)."""
    save_after = save_after_minutes(cfg)
    return save_after > 0 and now_mono - last_input_mono < save_after * 60


def screen_mode(cfg: dict) -> str:
    mode = str(cfg.get("screen_off_mode") or "black")
    return mode if mode in SCREEN_MODES else "black"


def ddc_dim_enabled(cfg: dict) -> bool:
    return str(cfg.get("screen_ddc_dim", "1")) != "0"


def _mark_activity(force: bool = False) -> None:
    """Bedienung speichern (Zeit fuer Power-Save und Auto-Shutdown beginnt neu). Bei hellem Bildschirm hoechstens alle
    ACTIVITY_WRITE_SECONDS: frueher wurde waehrend der Bedienung alle 10 s geschrieben. Die Hauptschleife haelt den
    Bildschirm ohnehin an, solange sie selbst Bedienung erkennt (recently_touched)."""
    global _last_activity_write
    now = time.monotonic()
    if not force and now - _last_activity_write < ACTIVITY_WRITE_SECONDS:
        return
    if store.put("last_activity_at", now_iso()):
        _last_activity_write = now


def _set_blank(on: bool) -> None:
    """Schwarzbild im Kiosk an/aus (die Seite erfaehrt es ueber den Status-Stream, siehe api_mode.screen_blank)."""
    store.put(BLANK_KEY, now_iso() if on else "")


def _publish_power() -> None:
    power.publish(_screen_off, _off_since, screen_off_mode=_off_style[0] if _screen_off else "")


def _shutdown():
    """Pi herunterfahren (gleicher Ablauf wie "Herunterfahren" in der Oberfläche)."""
    store.put("led_shutdown", "1")   # LEDs aus
    # LEDs und OLED schalten ihre Dienste beim Herunterfahren selbst aus bzw. zeigen "Ausgeschaltet"
    # (SIGTERM-Handler in leds/led_service.py und oled/oled_service.py). Ein zweiter Zugriff auf das
    # OLED von hier aus konkurrierte mit dem OLED-Dienst um den I2C-Bus.
    # Helligkeit zuruecksetzen (der Monitor merkt sie sich), dann Bildschirm wirklich aus (nicht nur schwarz)
    _ddc.apply(False)
    _screen_off_cmd("off")
    time.sleep(1)
    try:
        subprocess.run(["sudo", "shutdown", "-h", "now"], timeout=10)
    except Exception:
        pass


def _screen_off_cmd(mode: str = "black", ddc_dim: bool = False):
    if display.set_backlight("0\n"):
        return
    if mode == "off":
        _set_blank(False)
        display.power(False)
    else:
        display.power(True)         # Monitor bleibt an (falls er vorher per DPMS aus war), Touch bleibt aktiv
        _set_blank(True)
        if ddc_dim:
            _ddc.request(True)


def _screen_on_cmd():
    if not display.set_backlight(f"{display.max_brightness()}\n"):
        _set_blank(False)
        _ddc.request(False)
        display.power(True)



def _go_dark(cfg: dict) -> None:
    global _screen_off, _off_since, _off_style
    _off_style = (screen_mode(cfg), ddc_dim_enabled(cfg))
    idle = _inactivity_minutes(cfg) or 0.0
    print(f"screen-save: Bildschirm {'schwarz' if _off_style[0] == 'black' else 'aus'}: "
          f"{idle:.1f} min ohne Lauf/Bedienung (Grenze {save_after_minutes(cfg)} min)", flush=True)
    _screen_off_cmd(*_off_style)
    _screen_off, _off_since = True, now_iso()


def _go_bright(reason: str) -> None:
    global _screen_off, _off_since
    _screen_on_cmd()
    _screen_off, _off_since = False, ""
    print(f"screen-save: Bildschirm an ({reason})", flush=True)


def step(now_mono: float) -> bool:
    """Ein Durchlauf der Hauptschleife. Rueckgabe: herunterfahren?"""
    global _touch_wakeup, _off_style
    cfg = _get_config()
    if not cfg:
        # Datenbank gerade nicht lesbar (gesperrt): nichts aendern - frueher ging der Bildschirm dann an
        _publish_power()
        return False
    should_save, should_shutdown = decide(cfg, now_mono - _start_time, monotonic_idle_minutes(cfg, now_mono))
    if should_save and not _screen_off and recently_touched(cfg, now_mono, _last_input_mono):
        should_save = False           # gerade erst bedient (die Datenbank hinkt hinterher)

    if _touch_wakeup:
        # Bedienung am Bildschirm: wecken und Timer zuruecksetzen
        _touch_wakeup = False
        should_shutdown = False
        woke = _screen_off
        if woke:
            _go_bright("Bedienung am Bildschirm")
        _mark_activity(force=woke)
    elif should_save and not _screen_off:
        _go_dark(cfg)
    elif should_save and (screen_mode(cfg), ddc_dim_enabled(cfg)) != _off_style:
        # Art des Ausschaltens geaendert, waehrend der Bildschirm aus ist
        _screen_on_cmd()
        _off_style = (screen_mode(cfg), ddc_dim_enabled(cfg))
        _screen_off_cmd(*_off_style)
    elif not should_save and _screen_off:
        # auch: Debug-Modus eingeschaltet, waehrend der Bildschirm aus war
        _go_bright("Lauf, Bedienung über die Oberfläche oder Debug-Modus")
    if should_shutdown and now_mono - _last_input_mono < 2 * ACTIVITY_WRITE_SECONDS:
        should_shutdown = False       # gerade bedient, die gespeicherte Zeit hinkt bis zu 30 s hinterher
    _publish_power()
    if should_shutdown:
        print(f"Auto-Shutdown: {_inactivity_minutes(cfg):.0f} Minuten ohne Lauf/Bedienung "
              f"(Grenze {_shutdown_after_minutes(cfg)} min, Debug-Modus aus)", flush=True)
    return should_shutdown


def main():
    # Beim Start: Bildschirm einschalten (auch ein altes Schwarzbild und eine gedimmte Helligkeit weg),
    # Inaktivitaets-Zeit beginnt jetzt
    _screen_on_cmd()
    _mark_activity(force=True)
    _store_input_info()
    _publish_power()
    watchdog = Watchdog()
    ddc_retry_at = 0.0

    def _stop(signum, frame):
        # Dienst gestoppt (Update, Neustart, Herunterfahren): Helligkeit und Schwarzbild zuruecksetzen
        try:
            _ddc.apply(False)
            _set_blank(False)
            power.publish(False)
        finally:
            raise SystemExit(0)

    signal.signal(signal.SIGTERM, _stop)

    # Eingabe-Ueberwachung (Touch, Maus, Tastatur) in Hintergrund-Thread starten
    threading.Thread(target=_watcher.run, daemon=True).start()

    while True:
        watchdog.ping()
        try:
            if step(time.monotonic()):
                _shutdown()
            # Helligkeit noch nicht zurueck (DDC hat beim Aufwachen nicht geantwortet)? Alle 30 s erneut versuchen,
            # sonst bliebe der Bildschirm bis zum naechsten Aufwachen dunkel
            if not _screen_off and time.monotonic() >= ddc_retry_at and _ddc.pending_restore():
                ddc_retry_at = time.monotonic() + DDC_RETRY_SECONDS
                _ddc.request(False)
        except Exception as e:
            print(f"screen-save: {e}", flush=True)
        # Wartet POLL_SECONDS; ein Touch bei dunklem Bildschirm beendet das Warten sofort
        _wake.wait(POLL_SECONDS)
        _wake.clear()


if __name__ == "__main__":
    main()
