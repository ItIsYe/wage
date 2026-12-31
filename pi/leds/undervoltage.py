"""LED-Strom bei Unterspannung automatisch senken.

Die LEDs haengen an derselben Versorgung wie der Pi. Meldet die Firmware Unterspannung (get_throttled, Bit 0),
reicht das Netzteil fuer die eingestellte Strombegrenzung nicht: der Pi droht neu zu starten oder die SD-Karte
nimmt Schaden. Dann senkt der LED-Dienst seine Strombegrenzung schrittweise (je Meldung auf 75 %, bis 30 %) und
hebt sie nach 5 Minuten ohne Unterspannung langsam wieder an (je Minute +10 %).
"""
from __future__ import annotations

import time
from collections.abc import Callable

from common import health

CHECK_SECONDS = 5.0
CUT_FACTOR = 0.75
MIN_FACTOR = 0.3
CUT_EVERY_SECONDS = 15.0        # nach einer Senkung erst wieder senken, wenn es dann noch Unterspannung gibt
RECOVER_AFTER_SECONDS = 300.0
RECOVER_STEP = 0.1
RECOVER_EVERY_SECONDS = 60.0
FALLBACK_BASE_MA = 1200         # Basis, wenn keine Strombegrenzung eingestellt ist (0 = unbegrenzt)


class UndervoltageGuard:
    def __init__(self, read: Callable[[], int | None] = health.throttled, clock=time.monotonic):
        self.read, self.clock = read, clock
        self.factor = 1.0
        self.events = 0                 # Senkungen seit dem Dienststart
        self.undervoltage = False       # beim letzten Blick
        self.available = True           # liefert das Geraet ueberhaupt einen Wert?
        self._next_check = 0.0
        self._last_low = None
        self._last_cut = -1e18
        self._last_raise = -1e18

    def update(self) -> float:
        now = self.clock()
        if now < self._next_check:
            return self.factor
        self._next_check = now + CHECK_SECONDS
        value = self.read()
        if value is None:
            self.available = False
            self.undervoltage = False
            return self.factor
        self.available = True
        self.undervoltage = bool(value & health.UNDERVOLTAGE_NOW)
        if self.undervoltage:
            self._last_low = now
            if self.factor > MIN_FACTOR and now - self._last_cut >= CUT_EVERY_SECONDS:
                self.factor = max(MIN_FACTOR, round(self.factor * CUT_FACTOR, 3))
                self._last_cut = now
                self.events += 1
                print(f"leds: Unterspannung - Strombegrenzung auf {self.factor:.0%}", flush=True)
        elif (self.factor < 1.0 and self._last_low is not None and now - self._last_low >= RECOVER_AFTER_SECONDS
              and now - self._last_raise >= RECOVER_EVERY_SECONDS):
            self.factor = min(1.0, round(self.factor + RECOVER_STEP, 3))
            self._last_raise = now
            if self.factor >= 1.0:
                print("leds: keine Unterspannung mehr - volle Strombegrenzung", flush=True)
        return self.factor

    def limit(self, configured_ma: int) -> int:
        """Wirksame Strombegrenzung in mA (0 = unbegrenzt, nur ohne Unterspannung)."""
        if self.factor >= 1.0:
            return configured_ma
        base = configured_ma if configured_ma > 0 else FALLBACK_BASE_MA
        return max(1, int(base * self.factor))

    def info(self, configured_ma: int) -> dict:
        return {"factor": self.factor, "configured_ma": configured_ma, "effective_ma": self.limit(configured_ma),
                "undervoltage": self.undervoltage, "events": self.events, "available": self.available}
