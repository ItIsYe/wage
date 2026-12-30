from common.sound import DEFAULTS as SOUND_DEFAULTS
from network.settings import DEFAULTS as NETWORK_DEFAULTS

DEFAULTS = {
    # Netzwerk: Vorgaben und Pruefung in network/settings.py (gemeinsam mit dem Netzwerkdienst)
    **NETWORK_DEFAULTS,
    "last_network_apply_status": "never",
    "last_network_apply_at": "",
    # Pi Hardware
    "pi_led_brightness": "32",
    # Pixel pro Streifen, kommagetrennt, in der Reihenfolge der Kette (frueher zusaetzlich
    # pi_led_count / pi_led_strip_count / pi_led_strip_pixels - nicht mehr benutzt)
    "pi_led_strip_sizes": "80,80,82,82",
    # LED Pattern Helligkeiten (0-255, bei 22W Powerbank empfohlen max ~80)
    "led_brightness_rainbow": "80",
    "led_brightness_pulse_offline": "60",
    "led_brightness_wave": "120",
    "led_brightness_power_save": "23",
    "led_brightness_boot": "40",
    "led_brightness_error": "100",
    "led_brightness_games": "90",
    # Höchster geschätzter LED-Strom in mA (0 = keine Begrenzung). Schützt den Pi vor Unterspannung,
    # wenn Pi und LEDs an derselben Stromquelle hängen.
    "pi_led_max_current_ma": "1200",
    # Pixel gesamt (pi_led_total, ohne Wert Summe von pi_led_strip_sizes), Pixelbereiche je Ring-Abschnitt
    # (pi_led_segments; ohne Wert umgerechnet aus der aelteren Zuordnung je Streifen pi_led_layout) und
    # Muster/Farbe je Zustand (led_effect_*, led_color_*): Vorgaben in leds/layout.py bzw. leds/effects.py.
    "pi_oled_rotation": "0",
    "pi_oled_driver": "ssd1306",  # ssd1306 oder sh1106 (lässt sich nicht automatisch erkennen)
    "power_save_after_minutes": "1",
    "auto_shutdown_after_minutes": "10",  # 0 = kein Auto-Shutdown; Debug-Modus schaltet ihn ebenfalls ab
    "debug_mode": "0",  # 0=aus, 1=an (Bildschirm bleibt an, kein Auto-Shutdown)
    # Ton am Pi-Bildschirm (common/sound.py)
    **SOUND_DEFAULTS,
}
