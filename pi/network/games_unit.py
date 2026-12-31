"""Spieldienst (wage-pi-games) nur im Spiele-Modus laufen lassen.

Frueher lief er immer mit, ab dem Booten - im Waagen-Modus ohne Aufgabe, aber mit Rechenzeit beim Start und
Speicher. Der Netzwerkdienst (root) reagiert ohnehin auf das Umschalten der Betriebsart (Spiele-WLAN) und startet
bzw. stoppt dabei auch den Spieldienst. Gestoppt wird erst nach STOP_DELAY_SECONDS im Waagen-Modus: der
Spielbildschirm soll noch auf die Waage-Oberflaeche zurueckspringen koennen, bevor sein Dienst endet.
"""
from __future__ import annotations

import subprocess
import time
from collections.abc import Callable

UNIT = "wage-pi-games"
STOP_DELAY_SECONDS = 15.0


def _systemctl(*args: str) -> int:
    try:
        return subprocess.run(["systemctl", *args], capture_output=True, timeout=15).returncode
    except (OSError, subprocess.SubprocessError):
        return -1


class GamesUnit:
    def __init__(self, systemctl: Callable[..., int] = _systemctl, log: Callable[[str], None] = print,
                 clock=time.monotonic, stop_delay: float = STOP_DELAY_SECONDS):
        self.systemctl, self.log, self.clock, self.stop_delay = systemctl, log, clock, stop_delay
        self._stop_due: float | None = None

    def active(self) -> bool:
        return self.systemctl("is-active", "--quiet", UNIT) == 0

    def ensure(self, games: bool) -> None:
        """Soll-Zustand herstellen (beim Umschalten und im 30-s-Takt). Fragt systemd nur hier, nicht im 2-s-Takt."""
        if games:
            self._stop_due = None
            if not self.active():
                self.systemctl("start", "--no-block", UNIT)
                self.log("Spieldienst wird gestartet (Spiele-Modus)")
        elif self.active():
            if self._stop_due is None:
                self._stop_due = self.clock() + self.stop_delay
        else:
            self._stop_due = None

    def poll(self) -> None:
        """Im 2-s-Takt: faelliges Stoppen ausfuehren (ohne systemd zu fragen, solange nichts faellig ist)."""
        if self._stop_due is not None and self.clock() >= self._stop_due:
            self._stop_due = None
            self.systemctl("stop", "--no-block", UNIT)
            self.log("Spieldienst wird beendet (Waagen-Modus)")
