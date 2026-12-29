#!/usr/bin/env python3
"""
wage-pi-screen-save: Schaltet den Pi-Bildschirm aus, wenn X Minuten weder ein Lauf
eingegangen ist noch der Bildschirm bedient wurde. Aktiviert ihn bei neuem Lauf, Touch, Maus oder Tastatur wieder.
Nach auto_shutdown_after_minutes (Standard 10, 0 = aus) faehrt der Pi herunter.
Debug-Modus: Bildschirm bleibt an und kein Auto-Shutdown (zum Arbeiten am Pi).
Spiele-Modus: Bildschirm bleibt an; Auto-Shutdown erst, wenn so lange niemand spielt.

Abschalten: DSI-Displays ueber ihr Backlight (/sys/class/backlight). HDMI-Monitore haben keins; dort gibt es zwei
Arten (Einstellung screen_off_mode):
- "black" (Vorgabe): Schwarzbild. Der Kiosk legt eine schwarze Flaeche ueber die Seite (app_state screen_blank_since),
  der Monitor bleibt an. Noetig fuer Monitore, die im Standby auch ihren Touch abschalten - sonst weckt keine
  Beruehrung den Bildschirm.
- "off": Ausgang unter Wayland (labwc) per wlopm (DPMS) bzw. wlr-randr abschalten.

Bedienung (Touch, Dienststart) wird als last_activity_at gespeichert, Laeufe als last_run_received_at
(frueher schrieb dieser Dienst die Bedienung in last_run_received_at).
"""
import json
import os
import select
import shutil
import sqlite3
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

# Der Dienst wird als "python <ordner>/<dienst>.py" gestartet; sys.path[0] ist dann der Unterordner,
# nicht pi/. Ohne das Elternverzeichnis liessen sich backend/ und common/ nicht importieren.
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common.runtime import seconds_since_latest  # noqa: E402
from common import mode as mode_mod  # noqa: E402

DB = Path(__file__).resolve().parents[1] / "data" / "wage_pi.sqlite3"
def _find_backlight() -> Path | None:
    """Backlight des Displays: WAGE_PI_BACKLIGHT oder das erste Gerät unter /sys/class/backlight.
    Vorher fest 10-0045 (offizielles 7"-DSI-Display); bei anderen Displays blieb der Bildschirm an."""
    override = os.getenv("WAGE_PI_BACKLIGHT")
    if override:
        return Path(override)
    found = sorted(Path("/sys/class/backlight").glob("*/brightness"))
    return found[0] if found else None


BACKLIGHT = _find_backlight()


def _max_brightness() -> int:
    try:
        return int((BACKLIGHT.parent / "max_brightness").read_text().strip())
    except (AttributeError, OSError, ValueError):
        return 255


SCREEN_MODES = ("black", "off")
BLANK_KEY = "screen_blank_since"      # Schwarzbild seit (ISO-Zeit), leer = Bildschirm normal

# HDMI-Ausgang fuer wlr-randr/wlopm, z.B. "HDMI-A-1"; leer = alle Ausgaenge
DISPLAY_OUTPUT = os.getenv("WAGE_PI_DISPLAY_OUTPUT", "").strip()
DISPLAY_CMD_TIMEOUT = 5

POLL_SECONDS = 10.0
TOUCH_RETRY_SECONDS = 10.0  # Touch-Geraet fehlt/abgesteckt -> erneut suchen
STARTUP_GRACE_SECONDS = 300  # 5 Minuten nach Boot kein Power-Save
DEFAULT_SHUTDOWN_AFTER_MINUTES = 10

_screen_off = False
_touch_wakeup = False
_wake = threading.Event()  # Touch bei dunklem Bildschirm -> Hauptschleife sofort wecken
_start_time = time.monotonic()


def _wayland_env() -> dict | None:
    """Umgebung fuer Wayland-Werkzeuge. Der Dienst laeuft als wage, aber ohne Desktop-Sitzung:
    XDG_RUNTIME_DIR und WAYLAND_DISPLAY werden aus /run/user/<uid> ergaenzt.
    None, wenn (noch) kein Wayland-Compositor laeuft."""
    env = dict(os.environ)
    runtime = env.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    env["XDG_RUNTIME_DIR"] = runtime
    if not env.get("WAYLAND_DISPLAY"):
        sockets = sorted(
            p.name for p in Path(runtime).glob("wayland-*") if not p.name.endswith(".lock")
        )
        if not sockets:
            return None
        env["WAYLAND_DISPLAY"] = sockets[0]
    return env


def _run_display_cmd(cmd: list[str], env: dict) -> bool:
    try:
        return subprocess.run(cmd, env=env, capture_output=True, timeout=DISPLAY_CMD_TIMEOUT).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _wayland_outputs(env: dict) -> list[str]:
    """Namen aller Ausgaenge laut wlr-randr (auch abgeschaltete), z.B. ["HDMI-A-1"]."""
    try:
        out = subprocess.run(
            ["wlr-randr"], env=env, capture_output=True, text=True, timeout=DISPLAY_CMD_TIMEOUT
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    return [line.split()[0] for line in out.splitlines() if line.strip() and not line[0].isspace()]


def _display_power(on: bool) -> bool:
    """Bildschirm ohne Backlight-Geraet (HDMI) ein-/ausschalten.
    Bevorzugt wlopm: schaltet nur das Signal ab (DPMS), Fensterlayout und Kiosk bleiben unberuehrt.
    Sonst wlr-randr --off/--on, das den Ausgang komplett deaktiviert."""
    env = _wayland_env()
    if env is None:
        return False
    state = "--on" if on else "--off"
    if shutil.which("wlopm") and _run_display_cmd(["wlopm", state, DISPLAY_OUTPUT or "*"], env):
        return True
    if shutil.which("wlr-randr"):
        outputs = [DISPLAY_OUTPUT] if DISPLAY_OUTPUT else _wayland_outputs(env)
        results = [_run_display_cmd(["wlr-randr", "--output", name, state], env) for name in outputs]
        return any(results)
    return False


def _get_config() -> dict:
    try:
        with sqlite3.connect(DB) as c:
            rows = c.execute(
                "SELECT key, value FROM app_state WHERE key IN "
                "('power_save_after_minutes','auto_shutdown_after_minutes','last_run_received_at','last_activity_at',"
                "'debug_mode','pi_mode','pi_mode_boot','screen_off_mode')"
            ).fetchall()
            return {r[0]: r[1] for r in rows}
    except Exception:
        return {}


def _is_debug_mode(cfg: dict) -> bool:
    """Debug-Modus: Bildschirm bleibt an, kein Auto-Shutdown."""
    return str(cfg.get("debug_mode", "0")) == "1"


def decide(cfg: dict, uptime_s: float) -> tuple[bool, bool]:
    """(Bildschirm aus?, herunterfahren?) aus EINER Konfigurations-Abfrage.

    Konnte die Datenbank nicht gelesen werden (cfg leer), passiert nichts: die Inaktivitaet ist dann
    unbekannt. Frueher wurde der Debug-Modus getrennt abgefragt - scheiterte nur diese zweite Abfrage
    (Datenbank kurz gesperrt), galt er als aus und der Pi fuhr trotzdem herunter.
    """
    if not cfg or uptime_s < STARTUP_GRACE_SECONDS or _is_debug_mode(cfg):
        return False, False
    idle = _inactivity_minutes(cfg)
    if idle is None:
        return False, False
    try:
        save_after = int(cfg.get("power_save_after_minutes", "1"))
    except (TypeError, ValueError):
        save_after = 1
    shutdown_after = _shutdown_after_minutes(cfg)
    shutdown = shutdown_after > 0 and idle >= shutdown_after
    if mode_mod.effective_mode(cfg) == mode_mod.MODE_GAMES:
        # Spielbildschirm bleibt an (Lobby mit QR-Code); ausgeschaltet wird erst, wenn lange niemand
        # spielt - der Spieldienst meldet verbundene Spieler als Aktivitaet
        return False, shutdown
    return (save_after > 0 and idle >= save_after), shutdown


def _inactivity_minutes(cfg: dict | None = None) -> float | None:
    """Minuten seit dem letzten Lauf oder der letzten Bedienung; None, wenn beides unbekannt ist."""
    try:
        cfg = _get_config() if cfg is None else cfg
        age = seconds_since_latest(cfg.get("last_run_received_at"), cfg.get("last_activity_at"))
        return None if age is None else age / 60
    except Exception:
        return None


def _shutdown_after_minutes(cfg: dict) -> int:
    try:
        return int(cfg.get("auto_shutdown_after_minutes", DEFAULT_SHUTDOWN_AFTER_MINUTES))
    except (TypeError, ValueError):
        return DEFAULT_SHUTDOWN_AFTER_MINUTES


def _mark_activity() -> None:
    try:
        with sqlite3.connect(DB) as c:
            c.execute(
                "INSERT INTO app_state(key,value) VALUES('last_activity_at',?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (datetime.now(timezone.utc).isoformat(),)
            )
            c.commit()
    except Exception:
        pass


def _shutdown():
    """Pi herunterfahren (gleicher Ablauf wie "Herunterfahren" in der Oberfläche)."""
    # LEDs ausschalten
    try:
        with sqlite3.connect(DB) as c:
            c.execute(
                "INSERT INTO app_state(key,value) VALUES('led_shutdown','1') "
                "ON CONFLICT(key) DO UPDATE SET value='1'"
            )
            c.commit()
    except Exception:
        pass
    # LEDs und OLED schalten ihre Dienste beim Herunterfahren selbst aus bzw. zeigen "Ausgeschaltet"
    # (SIGTERM-Handler in leds/led_service.py und oled/oled_service.py). Ein zweiter Zugriff auf das
    # OLED von hier aus konkurrierte mit dem OLED-Dienst um den I2C-Bus.
    # Bildschirm wirklich aus (nicht nur schwarz)
    _screen_off_cmd("off")
    time.sleep(1)
    try:
        subprocess.run(["sudo", "shutdown", "-h", "now"], timeout=10)
    except Exception:
        pass


def _set_backlight(value: str) -> bool:
    if BACKLIGHT is None:
        return False
    try:
        BACKLIGHT.write_text(value)
        return True
    except OSError:
        return False


def screen_mode(cfg: dict) -> str:
    mode = str(cfg.get("screen_off_mode") or "black")
    return mode if mode in SCREEN_MODES else "black"


def _set_blank(on: bool) -> None:
    """Schwarzbild im Kiosk an/aus (die Seite fragt alle paar Sekunden nach, siehe /api/v1/mode)."""
    try:
        # mode=rw: legt keine leere Datenbank an, falls es (noch) keine gibt
        with sqlite3.connect(f"file:{DB}?mode=rw", uri=True) as c:
            c.execute(
                "INSERT INTO app_state(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (BLANK_KEY, datetime.now(timezone.utc).isoformat() if on else ""),
            )
            c.commit()
    except Exception:
        pass


def _screen_off_cmd(mode: str = "black"):
    if _set_backlight("0\n"):
        return
    if mode == "off":
        _set_blank(False)
        _display_power(False)
    else:
        _display_power(True)        # Monitor bleibt an (falls er vorher per DPMS aus war), Touch bleibt aktiv
        _set_blank(True)


def _screen_on_cmd():
    if not _set_backlight(f"{_max_brightness()}\n"):
        _set_blank(False)
        _display_power(True)


# --- Bedienung erkennen (Touch, Maus, Tastatur) ----------------------------------------------------
# Frueher wurde nur das ERSTE Eingabegeraet mit Absolutkoordinaten beobachtet. Ein HDMI-Touchmonitor meldet sich
# aber oft mit mehreren Geraeten (z.B. "Touchscreen" und "Mouse"), und auch manche Tastatur-/Funkempfaenger haben
# Absolutachsen (Lautstaerke). Erwischte es das falsche, weckte eine Beruehrung den Bildschirm nie. Jetzt werden
# alle Touch-, Maus- und Tastaturgeraete gleichzeitig beobachtet; was erkannt wurde, steht in app_state
# (screen_input) und auf der Konfig-Seite.
INPUT_STATE_KEY = "screen_input"
LAST_INPUT_WRITE_SECONDS = 5.0
_input_info = {"devices": [], "denied": 0, "error": "", "last_input_at": "", "lost_while_off": 0}
_last_input_write = 0.0
_stop_watcher = threading.Event()    # nur fuer Tests


def classify_device(caps: dict, ecodes) -> str | None:
    """Art eines Eingabegeraets aus seinen Faehigkeiten (evdev capabilities ohne absinfo): touch, mouse, keyboard
    oder None (z.B. Ein/Aus-Taste, HDMI-CEC, Lautstaerke-Regler)."""
    abs_codes = set(caps.get(ecodes.EV_ABS, []))
    keys = set(caps.get(ecodes.EV_KEY, []))
    rel = set(caps.get(ecodes.EV_REL, []))
    if ecodes.ABS_MT_POSITION_X in abs_codes or (ecodes.ABS_X in abs_codes and ecodes.BTN_TOUCH in keys):
        return "touch"
    if ecodes.ABS_X in abs_codes and (ecodes.BTN_LEFT in keys or ecodes.BTN_STYLUS in keys):
        return "touch"                       # Touch, der sich als absolute Maus meldet
    if ecodes.REL_X in rel and ecodes.BTN_LEFT in keys:
        return "mouse"
    if ecodes.KEY_A in keys and ecodes.KEY_SPACE in keys:
        return "keyboard"
    return None


def is_wake_event(event, ecodes) -> bool:
    """Beruehrung, Mausbewegung/-klick oder Tastendruck (kein Loslassen/Wiederholen, keine SYN/MSC)."""
    if event.type in (ecodes.EV_ABS, ecodes.EV_REL):
        return True
    return event.type == ecodes.EV_KEY and event.value == 1


def _store_input_info() -> None:
    try:
        with sqlite3.connect(DB) as c:
            c.execute(
                "INSERT INTO app_state(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (INPUT_STATE_KEY, json.dumps(_input_info, ensure_ascii=False)),
            )
            c.commit()
    except Exception:
        pass


def _open_input_devices(evdev, known: dict) -> dict:
    """Alle Touch-/Maus-/Tastaturgeraete oeffnen (bereits offene bleiben). Liefert {Pfad: (Geraet, Art)}."""
    found, denied = {}, 0
    for path in evdev.list_devices():
        if path in known:
            found[path] = known[path]
            continue
        try:
            dev = evdev.InputDevice(path)
        except PermissionError:
            denied += 1
            continue
        except OSError:
            continue
        try:
            kind = classify_device(dev.capabilities(absinfo=False), evdev.ecodes)
        except OSError:
            kind = None
        if kind is None:
            dev.close()
            continue
        found[path] = (dev, kind)
    for path, (dev, _) in known.items():
        if path not in found:
            try:
                dev.close()
            except OSError:
                pass
    _input_info["denied"] = denied
    return found


def _note_input() -> None:
    """Bedienung erkannt: Hauptschleife wecken, Zeitpunkt fuer die Konfig-Seite merken (hoechstens alle 5 s)."""
    global _touch_wakeup, _last_input_write
    _touch_wakeup = True
    if _screen_off:
        _wake.set()
    now = time.monotonic()
    if now - _last_input_write >= LAST_INPUT_WRITE_SECONDS:
        _last_input_write = now
        _input_info["last_input_at"] = datetime.now(timezone.utc).isoformat()
        _store_input_info()


def _input_watcher():
    """Beobachtet alle Eingabegeraete und meldet Bedienung (_note_input). Sucht alle TOUCH_RETRY_SECONDS neu:
    USB-Touch (HDMI-Monitor) meldet sich teils erst nach dem Dienststart an oder verschwindet zwischendurch."""
    try:
        import evdev
    except ImportError:
        _input_info["error"] = "Python-Paket evdev fehlt"
        _store_input_info()
        print("screen-save: evdev fehlt - Bildschirm laesst sich nicht per Touch wecken", flush=True)
        return
    ecodes = evdev.ecodes
    devices: dict = {}
    names: list = []
    next_scan = 0.0
    while not _stop_watcher.is_set():
        try:
            now = time.monotonic()
            if now >= next_scan:
                next_scan = now + TOUCH_RETRY_SECONDS
                devices = _open_input_devices(evdev, devices)
                current = sorted(f"{dev.name} ({kind})" for dev, kind in devices.values())
                if current != names:
                    lost = set(names) - set(current)
                    if lost and _screen_off:
                        # Typisch fuer Monitore, die im Standby auch den Touch abschalten
                        _input_info["lost_while_off"] = _input_info.get("lost_while_off", 0) + 1
                        print(f"screen-save: bei dunklem Bildschirm verschwunden: {', '.join(sorted(lost))}", flush=True)
                    names = current
                    _input_info["devices"] = current
                    _input_info["error"] = ""
                    _store_input_info()
                    print(f"screen-save: Eingabegeraete: {', '.join(current) or 'keine'}"
                          + (f" ({_input_info['denied']} ohne Zugriff - Gruppe input?)" if _input_info["denied"] else ""),
                          flush=True)
            if not devices:
                time.sleep(max(0.5, next_scan - time.monotonic()))
                continue
            by_fd = {dev.fd: (path, dev) for path, (dev, _) in devices.items()}
            ready, _, _ = select.select(list(by_fd), [], [], max(0.1, next_scan - time.monotonic()))
            for fd in ready:
                path, dev = by_fd[fd]
                try:
                    if any(is_wake_event(ev, ecodes) for ev in dev.read()):
                        _note_input()
                except BlockingIOError:
                    pass
                except OSError:
                    devices.pop(path, None)       # abgesteckt / Monitor aus: beim naechsten Suchen neu
                    next_scan = 0.0
                    try:
                        dev.close()
                    except OSError:
                        pass
        except Exception as exc:                  # der Thread darf nie still sterben (sonst weckt nichts mehr)
            print(f"screen-save: Eingabe-Ueberwachung: {exc}", flush=True)
            time.sleep(TOUCH_RETRY_SECONDS)


def main():
    global _screen_off, _touch_wakeup

    # Beim Start: Bildschirm einschalten (auch ein altes Schwarzbild weg), Inaktivitaets-Zeit beginnt jetzt
    off_mode = "black"
    _screen_on_cmd()
    _mark_activity()

    # Eingabe-Ueberwachung (Touch, Maus, Tastatur) in Hintergrund-Thread starten
    t = threading.Thread(target=_input_watcher, daemon=True)
    t.start()

    while True:
        try:
            cfg = _get_config()
            should_save, should_shutdown = decide(cfg, time.monotonic() - _start_time)

            # Touch-Event: Bildschirm wecken und Timer zurücksetzen
            if _touch_wakeup:
                _touch_wakeup = False
                should_shutdown = False
                if _screen_off:
                    _screen_on_cmd()
                    _screen_off = False
                _mark_activity()  # Timer fuer Power-Save und Auto-Shutdown zuruecksetzen

            elif should_save and not _screen_off:
                off_mode = screen_mode(cfg)
                _screen_off_cmd(off_mode)
                _screen_off = True
            elif should_save and screen_mode(cfg) != off_mode:
                # Art des Ausschaltens geaendert, waehrend der Bildschirm aus ist
                _screen_on_cmd()
                off_mode = screen_mode(cfg)
                _screen_off_cmd(off_mode)
            elif not should_save and _screen_off:
                # auch: Debug-Modus eingeschaltet, waehrend der Bildschirm aus war
                _screen_on_cmd()
                _screen_off = False

            if should_shutdown:
                print(f"Auto-Shutdown: {_inactivity_minutes(cfg):.0f} Minuten ohne Lauf/Bedienung "
                      f"(Grenze {_shutdown_after_minutes(cfg)} min, Debug-Modus aus)", flush=True)
                _shutdown()

        except Exception as e:
            print(f"screen-save: {e}", flush=True)
        # Wartet POLL_SECONDS; ein Touch bei dunklem Bildschirm beendet das Warten sofort
        _wake.wait(POLL_SECONDS)
        _wake.clear()


if __name__ == "__main__":
    main()
