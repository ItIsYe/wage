from __future__ import annotations

from common.state import read_keys, write_values
from leds import effects as led_effects
from network.settings import migrate as migrate_network_settings, vacuum_if_pending

from .config_defaults import DEFAULTS
from .config import DB_PATH
from .database import db_cursor


def ensure_config_defaults() -> dict[str, str]:
    """Stellt sicher, dass alle bekannten Konfigurationswerte in app_state existieren (ueberschreibt nichts)."""
    with db_cursor() as (conn, cur):
        # Alte Netzwerk-Einstellungen (Modus "client", einzelnes Haus-WLAN, DHCP-Felder) uebernehmen
        migrate_network_settings(conn)
        migrate_led_colors(cur)
        existing = read_keys(conn, DEFAULTS.keys())
        missing = {key: default for key, default in DEFAULTS.items() if key not in existing}
        write_values(conn, missing)          # fehlende Vorgaben ergaenzen, vorhandene Werte bleiben
    # Nach dem Verschieben der WLAN-Passwoerter (secrets.json) die alten Werte auch aus der Datei tilgen
    vacuum_if_pending(DB_PATH)
    return {**DEFAULTS, **existing}


def migrate_led_colors(cur) -> None:
    """Fruehere Vorgabefarben der LED-Zustaende (z.B. Offline gelb) durch die neuen ersetzen - nur wo sie nie
    geaendert wurden. Die alten gingen auf dem kupferfarbenen Gehaeuse unter (leds/effects.py)."""
    for state, old_values in led_effects.OLD_DEFAULT_COLORS.items():
        new = led_effects.STATES[state]["color"]
        for old in old_values:
            cur.execute("UPDATE app_state SET value=? WHERE key=? AND lower(value)=?",
                        (new, led_effects.color_key(state), old.lower()))
