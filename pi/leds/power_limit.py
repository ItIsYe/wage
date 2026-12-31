"""Strombegrenzung und Helligkeit für den WS2812-Strip am Pi.

Der Strip hängt an derselben Stromquelle wie der Pi. Zieht er zu viel Strom, bricht die
Spannung ein und der Pi startet neu (Unterspannung). LimitedStrip schätzt vor jedem
show() den Strom aus den gesetzten Farben und senkt die Helligkeit so weit, dass die
Schätzung unter dem eingestellten Maximum bleibt. Die gewünschte Helligkeit (setBrightness)
bleibt erhalten und wird wieder erreicht, sobald das Muster weniger Strom braucht.

Schätzung (WS2812B, 5 V): je Farbkanal bei Wert 255 ca. MA_PER_CHANNEL mA, dazu
IDLE_MA je Pixel Ruhestrom. Die Werte sind eher großzügig, damit die Schätzung
nicht unter dem echten Strom liegt.

Ruhige, feine Helligkeit:
- Die Helligkeit wird hier selbst auf die Farben gerechnet (der Treiber läuft fest auf 255), mit
  Nachkommastellen und räumlichem Dithering: liegt ein Pixel rechnerisch bei 2,4, zeigen 40 % der Pixel 3 und
  60 % zeigen 2 (über den Rahmen verteilt). So wird ein Muster auch bei wenig Helligkeit stufenlos heller und
  dunkler. Vorher sprang der ganze Rahmen auf einmal von Stufe zu Stufe; bei Helligkeit 24 sind das unten
  Sprünge von 30-50 % - beim Atmen sah das hakelig aus.
- hold_seconds > 0 (Muster der Zustände): gerechnet wird mit dem hellsten Bild der letzten hold_seconds statt
  mit dem aktuellen. Ein atmendes Muster wird so als Ganzes gedimmt und atmet weiter; ohne das wurde es oben
  abgeschnitten (lange gleich hell und dabei flackernd, dann kurzer Einbruch).
Die Begrenzung bleibt sicher: die Helligkeit liegt nie über dem, was das aktuelle Bild erlaubt.
"""

import time
from collections import deque

MA_PER_CHANNEL = 16.0
IDLE_MA = 0.6
GOLDEN = 0.6180339887498949


def _channel_sum(color: int) -> int:
    return ((color >> 16) & 255) + ((color >> 8) & 255) + (color & 255)


class LimitedStrip:
    """Hülle um rpi_ws281x.PixelStrip mit denselben Methoden, die der LED-Dienst nutzt."""

    def __init__(self, strip, max_current_ma: int):
        self._strip = strip
        self._n = strip.numPixels()
        self._colors = [0] * self._n
        self._sent = [-1] * self._n        # zuletzt an den Treiber gegebene Werte (nur Änderungen senden)
        self._sum = 0                      # Summe aller Kanalwerte (0..255) über alle Pixel
        self._target = strip.getBrightness()
        self._applied = float(self._target)
        self.max_current_ma = max(0, int(max_current_ma))
        self.estimated_ma = 0.0
        self.hold_seconds = 0.0            # siehe Modulbeschreibung; setzt der LED-Dienst je Bild (set_pattern)
        self._peaks: deque = deque()       # (Sekunde, groesste Kanalsumme in dieser Sekunde)
        self._pattern_key = None
        # Dither-Schwelle je Pixel: gleichmäßig verteilt, Nachbarn möglichst verschieden
        self._dither = [(i * GOLDEN) % 1.0 for i in range(self._n)]
        strip.setBrightness(255)           # Helligkeit rechnet show() selbst auf die Farben

    def set_pattern(self, key, hold_seconds: float) -> None:
        """Welches Muster gerade laeuft: bei einem Wechsel zaehlen die hellsten Bilder des vorigen Musters
        nicht mehr (sonst bliebe z.B. nach einem weissen Blitz alles 15 s gedimmt)."""
        if key != self._pattern_key:
            self._pattern_key = key
            self._peaks.clear()
        self.hold_seconds = max(0.0, float(hold_seconds))

    # --- Weitergereichte Methoden ---
    def numPixels(self) -> int:
        return self._n

    def setPixelColor(self, i: int, color: int) -> None:
        if not 0 <= i < self._n:
            return
        old = self._colors[i]
        if old != color:
            self._sum += _channel_sum(color) - _channel_sum(old)
            self._colors[i] = color

    def set_all(self, colors: list[int]) -> None:
        """Alle Pixel auf einmal (Farbwerte wie bei setPixelColor). Schneller als n einzelne Aufrufe: beim LED-Dienst
        mit 25 Bildern/s der groesste Teil der Rechenzeit je Bild."""
        n = self._n
        if len(colors) != n:
            colors = (list(colors) + [0] * n)[:n]
        else:
            colors = list(colors)
        self._colors = colors
        self._sum = sum([((c >> 16) & 255) + ((c >> 8) & 255) + (c & 255) for c in colors])

    def setBrightness(self, value: int) -> None:
        self._target = max(0, min(255, int(value)))

    def getBrightness(self) -> int:
        return self._target

    def _cleanup(self) -> None:
        cleanup = getattr(self._strip, "_cleanup", None)
        if cleanup:
            cleanup()

    # --- Begrenzung ---
    def _reference_sum(self, now: float) -> int:
        """Kanalsumme, mit der gerechnet wird: aktuelles Bild oder das hellste der letzten hold_seconds."""
        second = int(now)
        if self._peaks and self._peaks[-1][0] == second:
            if self._sum > self._peaks[-1][1]:
                self._peaks[-1] = (second, self._sum)
        else:
            self._peaks.append((second, self._sum))
        keep = max(1.0, self.hold_seconds)
        while self._peaks and self._peaks[0][0] < second - keep:
            self._peaks.popleft()
        if self.hold_seconds <= 0:
            return self._sum
        return max(self._sum, max(p for _, p in self._peaks))

    def allowed_brightness(self, now: float | None = None) -> float:
        """Erlaubte Helligkeit 0..255 (mit Nachkommastellen)."""
        now = time.monotonic() if now is None else now
        ref = self._reference_sum(now)
        if self.max_current_ma <= 0 or ref == 0:
            return float(self._target)
        budget = self.max_current_ma - self._n * IDLE_MA
        if budget <= 0:
            return 0.0
        cap = budget * 255 * 255 / (ref * MA_PER_CHANNEL)
        return max(0.0, min(float(self._target), cap))

    def limit_info(self) -> dict:
        """Gewuenschte und tatsaechliche Helligkeit, geschaetzter und erlaubter Strom (fuer die Oberflaeche)."""
        return {"target": self._target, "applied": int(round(self._applied)), "ma": int(round(self.estimated_ma)),
                "max": self.max_current_ma}

    def show(self) -> None:
        brightness = self.allowed_brightness()
        self._applied = brightness
        self.estimated_ma = self._n * IDLE_MA + self._sum * MA_PER_CHANNEL * brightness / (255 * 255)
        scale = brightness / 255.0
        set_px = self._strip.setPixelColor
        sent = self._sent
        dither = self._dither
        for i, col in enumerate(self._colors):
            if col == 0 or scale >= 1.0:
                out = col
            else:
                d = dither[i]
                out = ((int(((col >> 16) & 255) * scale + d) << 16) | (int(((col >> 8) & 255) * scale + d) << 8)
                       | int((col & 255) * scale + d))
            if out != sent[i]:
                set_px(i, out)
                sent[i] = out
        self._strip.show()
