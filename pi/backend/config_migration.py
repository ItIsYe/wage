from __future__ import annotations

from leds import effects as led_effects
from network.settings import migrate as migrate_network_settings

from .config_defaults import DEFAULTS
from .database import db_cursor


def ensure_config_defaults() -> dict[str, str]:
    """Stellt sicher, dass alle bekannten Konfigurationswerte in app_state existieren (ueberschreibt nichts)."""
    with db_cursor() as (conn, cur):
        # Alte Netzwerk-Einstellungen (Modus "client", einzelnes Haus-WLAN, DHCP-Felder) uebernehmen
        migrate_network_settings(conn)
        migrate_led_colors(cur)
        keys = tuple(DEFAULTS.keys())
        qmarks = ",".join(["?"] * len(keys))
        rows = cur.execute(f"SELECT key, value FROM app_state WHERE key IN ({qmarks})", keys).fetchall()
        cfg = DEFAULTS.copy()
        for row in rows:
            cfg[row["key"]] = row["value"]
        existing_keys = {row["key"] for row in rows}
        for key, default in DEFAULTS.items():
            if key not in existing_keys:
                cur.execute("INSERT OR IGNORE INTO app_state (key, value) VALUES (?, ?)", (key, default))
    return cfg


def migrate_led_colors(cur) -> None:
    """Fruehere Vorgabefarben der LED-Zustaende (z.B. Offline gelb) durch die neuen ersetzen - nur wo sie nie
    geaendert wurden. Die alten gingen auf dem kupferfarbenen Gehaeuse unter (leds/effects.py)."""
    for state, old_values in led_effects.OLD_DEFAULT_COLORS.items():
        new = led_effects.STATES[state]["color"]
        for old in old_values:
            cur.execute("UPDATE app_state SET value=? WHERE key=? AND lower(value)=?",
                        (new, led_effects.color_key(state), old.lower()))
