"""Helligkeit des HDMI-Monitors per DDC/CI (ddcutil, VCP-Code 10) herunter- und wieder hochdrehen."""
from __future__ import annotations

import re
import shutil
import subprocess
import threading
from collections.abc import Callable

from common.state import Store


class DdcDimmer:
    """ddcutil braucht je Befehl bis etwa eine Sekunde; request() gibt den Auftrag an einen eigenen Thread, der immer
    den zuletzt gewuenschten Stand herstellt. apply() arbeitet sofort (Beenden, Herunterfahren). Der Wert vor dem
    Dimmen steht in app_state (RESTORE_KEY), damit er auch nach einem Absturz oder Neustart zurueckkommt (der Monitor
    merkt sich die Helligkeit); er wird nie mit dem gedimmten Wert ueberschrieben."""

    RESTORE_KEY = "screen_ddc_restore"
    VCP_BRIGHTNESS = "10"
    TIMEOUT = 15
    DIM_TO = 0

    def __init__(self, store: Store, on_status: Callable[[str], None] | None = None):
        self.store = store
        self.on_status = on_status
        self._lock = threading.RLock()
        self._cond = threading.Condition()
        self._want = None
        self._bus = None
        self._thread = None
        self.status = ""

    def _set_status(self, text: str) -> None:
        if text != self.status:
            self.status = text
            print(f"screen-save: DDC: {text}", flush=True)
            if self.on_status:
                self.on_status(text)

    def _stored(self) -> str:
        return self.store.get(self.RESTORE_KEY) or ""

    def _run(self, *args) -> str | None:
        cmd = ["ddcutil", *([f"--bus={self._bus}"] if self._bus is not None else []), *args]
        try:
            done = subprocess.run(cmd, capture_output=True, text=True, timeout=self.TIMEOUT)
        except (OSError, subprocess.SubprocessError):
            return None
        return done.stdout if done.returncode == 0 else None

    def _find_bus(self) -> bool:
        if self._bus is not None:
            return True
        out = self._run("detect", "--terse")
        for block in (out or "").split("\n\n"):
            if block.lstrip().startswith("Display"):
                m = re.search(r"/dev/i2c-(\d+)", block)
                if m:
                    self._bus = int(m.group(1))
                    return True
        return False

    def _get_brightness(self) -> int | None:
        parts = (self._run("getvcp", self.VCP_BRIGHTNESS, "--brief") or "").split()   # "VCP 10 C 80 100"
        if len(parts) >= 4 and parts[0] == "VCP" and parts[2] == "C":
            try:
                return int(parts[3])
            except ValueError:
                return None
        return None

    def _set_brightness(self, value: int) -> bool:
        return self._run("setvcp", self.VCP_BRIGHTNESS, str(value)) is not None

    def apply(self, dim: bool) -> None:
        with self._lock:
            stored = self._stored()
            if not dim and not stored:
                return                              # nichts gedimmt: kein ddcutil-Aufruf noetig
            if not shutil.which("ddcutil"):
                self._set_status("ddcutil fehlt (einmal am Pi: sudo apt install ddcutil)")
                return
            if not self._find_bus():
                self._set_status("Monitor antwortet nicht über DDC/CI (oder kein Zugriff auf /dev/i2c-*)")
                return
            if dim:
                if self._superseded(dim):
                    return                          # inzwischen geweckt: nicht mehr dimmen
                if not stored:
                    current = self._get_brightness()
                    if current is None:
                        self._set_status("Monitor meldet keine Helligkeit über DDC/CI")
                        return
                    if self._superseded(dim):
                        return
                    stored = str(current)
                    self.store.put(self.RESTORE_KEY, stored)
                if self._superseded(dim):
                    return                          # wieder hoch macht der naechste Auftrag (Wert gespeichert)
                if self._set_brightness(self.DIM_TO):
                    self._set_status(f"gedimmt ({stored} → {self.DIM_TO})")
                else:
                    self._set_status("Monitor nimmt die Helligkeit über DDC/CI nicht an")
            else:
                if self._set_brightness(int(stored)):
                    self.store.put(self.RESTORE_KEY, "")
                    self._set_status(f"bereit (Helligkeit {stored})")
                else:
                    self._set_status(f"Zurücksetzen auf {stored} fehlgeschlagen – nächster Versuch beim Aufwachen")

    def _superseded(self, dim: bool) -> bool:
        """Wartet schon ein gegenteiliger Auftrag? ddcutil braucht je Befehl bis ~1 s (beim ersten Mal mit Suche
        nach dem Monitor deutlich laenger). Frueher dimmte ein spaeter Auftrag den Bildschirm noch, obwohl er
        gerade per Touch geweckt worden war - mitten in der Bedienung kurz schwarz."""
        with self._cond:
            return self._want is not None and self._want != dim

    def pending_restore(self) -> bool:
        return bool(self._stored())

    def request(self, dim: bool) -> None:
        with self._cond:
            self._want = dim
            if self._thread is None:
                self._thread = threading.Thread(target=self._worker, daemon=True)
                self._thread.start()
            self._cond.notify()

    def _worker(self) -> None:
        while True:
            with self._cond:
                while self._want is None:
                    self._cond.wait()
                dim, self._want = self._want, None
            try:
                self.apply(dim)
            except Exception as exc:
                print(f"screen-save: DDC: {exc}", flush=True)
