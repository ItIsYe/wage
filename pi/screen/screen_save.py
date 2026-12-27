#!/usr/bin/env python3
"""
wage-pi-screen-save: Schaltet den Pi-Bildschirm aus, wenn X Minuten weder ein Lauf
eingegangen ist noch der Bildschirm bedient wurde. Aktiviert ihn bei neuem Lauf oder Touch wieder.
Nach auto_shutdown_after_minutes (Standard 10, 0 = aus) faehrt der Pi herunter.
Debug-Modus: Bildschirm bleibt an und kein Auto-Shutdown (zum Arbeiten am Pi).
Spiele-Modus: Bildschirm bleibt an; Auto-Shutdown erst, wenn so lange niemand spielt.

Abschalten: DSI-Displays ueber ihr Backlight (/sys/class/backlight). HDMI-Monitore haben keins;
dort wird der Ausgang unter Wayland (labwc) per wlopm (DPMS) bzw. wlr-randr abgeschaltet.

Bedienung (Touch, Dienststart) wird als last_activity_at gespeichert, Laeufe als last_run_received_at
(frueher schrieb dieser Dienst die Bedienung in last_run_received_at).
"""
import os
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
                "'debug_mode','pi_mode','pi_mode_boot')"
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
    # Bildschirm aus
    _screen_off_cmd()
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


def _screen_off_cmd():
    if not _set_backlight("0\n"):
        _display_power(False)


def _screen_on_cmd():
    if not _set_backlight(f"{_max_brightness()}\n"):
        _display_power(True)


def _find_touch_device(evdev):
    """Erstes Eingabegeraet mit Absolutkoordinaten (Touchscreen), sonst None."""
    for path in evdev.list_devices():
        try:
            dev = evdev.InputDevice(path)
            caps = dev.capabilities()
        except OSError:
            continue
        if evdev.ecodes.EV_ABS in caps:
            return dev
        dev.close()
    return None


def _touch_watcher():
    """Überwacht Touch-Events und setzt _touch_wakeup=True bei Berührung.
    Sucht erneut, wenn kein Touch-Geraet da ist oder es verschwindet: USB-Touch (HDMI-Monitor)
    meldet sich teils erst nach dem Dienststart an."""
    global _touch_wakeup
    try:
        import evdev
    except ImportError:
        return
    while True:
        dev = None
        try:
            dev = _find_touch_device(evdev)
            if dev is not None:
                for event in dev.read_loop():
                    if event.type == evdev.ecodes.EV_ABS:
                        _touch_wakeup = True
                        if _screen_off:
                            _wake.set()
        except OSError:
            pass
        finally:
            if dev is not None:
                try:
                    dev.close()
                except OSError:
                    pass
        time.sleep(TOUCH_RETRY_SECONDS)


def main():
    global _screen_off, _touch_wakeup

    # Beim Start: Bildschirm einschalten, Inaktivitaets-Zeit beginnt jetzt
    _screen_on_cmd()
    _mark_activity()

    # Touch-Watcher in Hintergrund-Thread starten
    t = threading.Thread(target=_touch_watcher, daemon=True)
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
                _screen_off_cmd()
                _screen_off = True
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
