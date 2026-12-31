"""Bedienung am Pi erkennen (Touch, Maus, Tastatur) ueber evdev.

Frueher wurde nur das ERSTE Eingabegeraet mit Absolutkoordinaten beobachtet. Ein HDMI-Touchmonitor meldet sich
aber oft mit mehreren Geraeten (z.B. "Touchscreen" und "Mouse"), und auch manche Tastatur-/Funkempfaenger haben
Absolutachsen (Lautstaerke). Erwischte es das falsche, weckte eine Beruehrung den Bildschirm nie. Jetzt werden alle
Touch-, Maus- und Tastaturgeraete gleichzeitig beobachtet; was erkannt wurde, steht in info (Konfig-Seite).
"""
from __future__ import annotations

import select
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime

from common import inputdev

RETRY_SECONDS = 10.0          # Touch-Geraet fehlt/abgesteckt -> erneut suchen
LAST_INPUT_NOTE_SECONDS = 5.0   # Zeitpunkt der letzten Bedienung hoechstens so oft weitergeben


def classify_device(caps: dict, ecodes) -> str | None:
    """Art eines Eingabegeraets (touch, mouse, keyboard oder None) - siehe common/inputdev.py."""
    return inputdev.classify(caps, ecodes)


def is_wake_event(event, ecodes) -> bool:
    """Beruehrung, Mausbewegung/-klick oder Tastendruck (kein Loslassen/Wiederholen, keine SYN/MSC)."""
    if event.type in (ecodes.EV_ABS, ecodes.EV_REL):
        return True
    return event.type == ecodes.EV_KEY and event.value == 1


class InputWatcher:
    """Beobachtet alle Eingabegeraete in einem eigenen Thread (run()).

    on_input(): bei jeder Bedienung (aus dem Thread heraus, muss schnell sein).
    on_change(info): wenn sich die Angaben fuer die Konfig-Seite geaendert haben.
    screen_off(): ist der Bildschirm gerade aus? (verschwundene Geraete werden dann vermerkt - typisch fuer
    Monitore, die im Standby auch ihren Touch abschalten)."""

    def __init__(self, on_input: Callable[[], None], on_change: Callable[[dict], None] | None = None,
                 screen_off: Callable[[], bool] = lambda: False, retry_seconds: float = RETRY_SECONDS):
        self.on_input = on_input
        self.on_change = on_change or (lambda info: None)
        self.screen_off = screen_off
        self.retry_seconds = retry_seconds
        self.info = {"devices": [], "denied": 0, "error": "", "last_input_at": "", "lost_while_off": 0, "ddc": ""}
        self.stop = threading.Event()
        self._last_note = -1e9

    def changed(self) -> None:
        try:
            self.on_change(self.info)
        except Exception as exc:
            print(f"screen-save: Eingabe-Angaben: {exc}", flush=True)

    def note_input(self) -> None:
        self.on_input()
        now = time.monotonic()
        if now - self._last_note >= LAST_INPUT_NOTE_SECONDS:
            self._last_note = now
            self.info["last_input_at"] = datetime.now(UTC).isoformat()
            self.changed()

    def _open(self, evdev, known: dict) -> dict:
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
        self.info["denied"] = denied
        return found

    def run(self) -> None:
        """Sucht alle retry_seconds neu: USB-Touch (HDMI-Monitor) meldet sich teils erst nach dem Dienststart an
        oder verschwindet zwischendurch."""
        try:
            import evdev
        except ImportError:
            self.info["error"] = "Python-Paket evdev fehlt"
            self.changed()
            print("screen-save: evdev fehlt - Bildschirm laesst sich nicht per Touch wecken", flush=True)
            return
        ecodes = evdev.ecodes
        devices: dict = {}
        names: list = []
        next_scan = 0.0
        while not self.stop.is_set():
            try:
                now = time.monotonic()
                if now >= next_scan:
                    next_scan = now + self.retry_seconds
                    devices = self._open(evdev, devices)
                    current = sorted(f"{dev.name} ({kind})" for dev, kind in devices.values())
                    if current != names:
                        lost = set(names) - set(current)
                        if lost and self.screen_off():
                            self.info["lost_while_off"] = self.info.get("lost_while_off", 0) + 1
                            print(f"screen-save: bei dunklem Bildschirm verschwunden: {', '.join(sorted(lost))}",
                                  flush=True)
                        names = current
                        self.info["devices"] = current
                        self.info["error"] = ""
                        self.changed()
                        denied = self.info["denied"]
                        print(f"screen-save: Eingabegeraete: {', '.join(current) or 'keine'}"
                              + (f" ({denied} ohne Zugriff - Gruppe input?)" if denied else ""), flush=True)
                if not devices:
                    self.stop.wait(max(0.5, next_scan - time.monotonic()))
                    continue
                by_fd = {dev.fd: (path, dev) for path, (dev, _) in devices.items()}
                ready, _, _ = select.select(list(by_fd), [], [], max(0.1, next_scan - time.monotonic()))
                for fd in ready:
                    path, dev = by_fd[fd]
                    try:
                        if any(is_wake_event(ev, ecodes) for ev in dev.read()):
                            self.note_input()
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
                time.sleep(self.retry_seconds)
