import os
import time
from functools import partial
from pathlib import Path

# Der Dienst wird als "python <ordner>/<dienst>.py" gestartet; sys.path[0] ist dann der Unterordner,
# nicht pi/. Ohne das Elternverzeichnis liessen sich backend/ und common/ nicht importieren.
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common import power  # noqa: E402
from common.runtime import ServiceStop, Watchdog, get_pi_ip, install_stop_handler, seconds_since, system_stop_kind  # noqa: E402
from common.state import CachedReader, ChangeWriter, Store  # noqa: E402
from datetime import UTC

OLED_ADDRESS = int(os.getenv("WAGE_PI_OLED_ADDRESS", "0x3c"), 16)
REINIT_SECONDS = 10
CONFIG_KEYS = ("pi_oled_rotation", "pi_oled_driver", "power_save_after_minutes", "last_run_received_at",
               "last_activity_at", "pi_mode", "pi_mode_boot", "pi_mode_since", "games_join", "active_person_id")

store = Store()
_config = CachedReader(store, CONFIG_KEYS, ttl=1.0)
_status_writer = ChangeWriter(store)


def _get_hw_config() -> dict:
    return _config.get()


_service_start = time.time()
STARTUP_GRACE_SECONDS = 120


def _games_join(hw: dict) -> dict | None:
    """Beitrittsdaten im Spiele-Modus, sonst None."""
    try:
        from games_screen import current_join
        return current_join(hw)
    except Exception:
        return None


def _is_power_save() -> bool:
    """Energiesparen wie der Bildschirm-Dienst (gemeinsamer Zustand, common/power.py); laeuft er nicht, selbst
    rechnen (ohne Lauf und ohne Bedienung: kein Energiesparen)."""
    if time.time() - _service_start < STARTUP_GRACE_SECONDS:
        return False
    try:
        hw = _get_hw_config()
        if _games_join(hw) is not None:
            return False  # Spiele-Modus: Raumcode bleibt sichtbar (wie der Bildschirm)
        followed = power.follow(hw)
        if followed is not None:
            return followed
        return power.idle_power_save(hw)
    except Exception:
        return False

def _games_qr(qrcode, cache: dict, size: tuple, text: str):
    """QR-Code fuer den Spiele-Modus (gecacht, hoechstens 8). None ohne qrcode-Paket oder auf zu kleinem Display."""
    if qrcode is None or min(size) < 64 or not text:
        return None
    if text not in cache:
        if len(cache) > 8:
            cache.clear()
        q = qrcode.QRCode(border=1, box_size=2)
        q.add_data(text)
        q.make(fit=True)
        cache[text] = q.make_image(fill_color="black", back_color="white").convert("1")
    return cache[text]


try:
    from backend.config import OFFLINE_THRESHOLD_SECONDS
except Exception:
    OFFLINE_THRESHOLD_SECONDS = 90


def _local_midnight_utc_iso() -> str:
    """Beginn des heutigen Tages (Ortszeit des Pi) als UTC-ISO, passend zu den gespeicherten Zeiten."""
    from datetime import datetime
    from zoneinfo import ZoneInfo
    try:
        tz = ZoneInfo(os.getenv("WAGE_PI_TIMEZONE", "Europe/Berlin"))  # wie die Statistik
    except Exception:
        tz = UTC
    local_midnight = datetime.now(tz).replace(hour=0, minute=0, second=0, microsecond=0)
    return local_midnight.astimezone(UTC).isoformat()


def set_status(v: str):
    """oled_status in die DB schreiben, aber nur bei Änderung (frueher alle 2 s: ~43.000 Schreibvorgänge am Tag)."""
    _status_writer.put("oled_status", v)


_runs_today: tuple | None = None   # (Tagesbeginn, neueste Lauf-ID, Anzahl)


def get_runtime_status() -> dict:
    """Anzeige-Daten. "Laeufe heute" wird nur neu gezaehlt, wenn ein Lauf dazukam oder ein neuer Tag beginnt
    (frueher alle 2 s eine Zaehlung ueber alle Laeufe, dazu die ganze Tabelle app_state)."""
    global _runs_today
    hw = _get_hw_config()
    try:
        active = int(hw.get("active_person_id", "1"))
    except (TypeError, ValueError):
        active = 1
    c = store.connect(readonly=True)
    try:
        person = c.execute("SELECT id,name FROM persons WHERE id=?", (active,)).fetchone()
        dev = c.execute("SELECT last_seen_at FROM devices ORDER BY last_seen_at DESC LIMIT 1").fetchone()
        last_id = (c.execute("SELECT MAX(id) FROM runs").fetchone() or (None,))[0]
        midnight = _local_midnight_utc_iso()
        if _runs_today is None or _runs_today[:2] != (midnight, last_id):
            count = c.execute("SELECT COUNT(*) FROM runs WHERE COALESCE(measured_at, received_at) >= ?",
                              (midnight,)).fetchone()[0]
            _runs_today = (midnight, last_id, count)
    finally:
        c.close()
    ip = get_pi_ip()
    last_seen = dev[0] if dev else None
    age = seconds_since(last_seen)
    online = age is not None and age <= OFFLINE_THRESHOLD_SECONDS
    return {
        "url": f"http://{ip}:8000",
        "ip": ip,
        "person": {"id": person[0], "name": person[1]} if person else {"id": 1, "name": "Unbekannt"},
        "last_seen": last_seen,
        "scale_online": online,
        "runs_today": _runs_today[2],
    }


def _led_shutdown_flag() -> bool:
    return store.get("led_shutdown") == "1"


def show_stop_screen(dev, Image, ImageDraw) -> None:
    """Beim Stoppen des Dienstes: bei Herunterfahren/Neustart eine Meldung stehen lassen, sonst leeren.
    Das OLED behält das Bild auch nach dem Halt des Pi (Versorgung bleibt meist an)."""
    if dev is None or Image is None:
        return
    kind = system_stop_kind()
    if kind is None and _led_shutdown_flag():
        kind = "poweroff"  # Herunterfahren über die Oberfläche / Auto-Shutdown
    try:
        if kind is None:
            dev.clear()  # nur der Dienst wird neu gestartet (z.B. Update)
            return
        dev.show()
        img = Image.new("1", dev.size)
        draw = ImageDraw.Draw(img)
        draw.text((0, 0), "wage-pi", fill=255)
        if kind == "reboot":
            draw.text((0, 20), "Neustart ...", fill=255)
        else:
            draw.text((0, 16), "Ausgeschaltet", fill=255)
            draw.text((0, 34), "Strom kann nach", fill=255)
            draw.text((0, 46), "10 s getrennt werden", fill=255)
        dev.display(img)
        dev.persist = True  # luma loescht das Display sonst beim Beenden
    except Exception:
        pass


if __name__ == "__main__":
    set_status("starting")
    dev = None
    Image = ImageDraw = ImageFont = qrcode = None
    games_qr: dict = {}
    driver = "unknown"
    qr_cache_url = None
    qr_cache_img = None
    last_try = 0.0

    install_stop_handler()
    watchdog = Watchdog()
    try:
        while True:
            watchdog.ping()
            now = time.time()
            if dev is None and now - last_try >= REINIT_SECONDS:
                last_try = now
                try:
                    from PIL import Image, ImageDraw, ImageFont
                    from luma.core.interface.serial import i2c
                    from luma.oled.device import sh1106, ssd1306
                    try:
                        import qrcode
                    except Exception:
                        qrcode = None

                    serial = i2c(port=1, address=OLED_ADDRESS)
                    hw = _get_hw_config()
                    rotation = int(hw.get("pi_oled_rotation", "0"))
                    # Der Typ ist einstellbar (Konfiguration -> Pi Hardware): die SSD1306-Initialisierung
                    # gelingt auch bei einem SH1106, ein automatischer Fallback kann also nie greifen.
                    driver = "sh1106" if hw.get("pi_oled_driver") == "sh1106" else "ssd1306"
                    dev = (sh1106 if driver == "sh1106" else ssd1306)(serial, rotate=rotation)
                    set_status(f"running:{driver}")
                except Exception as exc:
                    set_status(f"degraded:{type(exc).__name__}")
                    dev = None

            try:
                if dev is None:
                    time.sleep(2)
                    continue

                # Energiesparmodus: Display aus
                if _is_power_save():
                    dev.hide()
                    set_status("power_save")
                    time.sleep(3)  # Im Power-Save seltener prüfen (Aufwachen nach Bedienung/Lauf: hoechstens 3 s)
                    continue
                else:
                    dev.show()

                join = _games_join(_get_hw_config())
                if join is not None:
                    # Spiele-Modus: Raumcode, WLAN und QR-Codes statt Waagen-Status
                    from games_screen import render as render_games
                    make_qr = partial(_games_qr, qrcode, games_qr, dev.size)
                    dev.display(render_games(Image, ImageDraw, ImageFont, dev.size, join, now, make_qr))
                    set_status(f"games:{driver}")
                    time.sleep(1)
                    continue

                s = get_runtime_status()
                img = Image.new("1", dev.size)
                draw = ImageDraw.Draw(img)

                can_qr = qrcode is not None and min(dev.size) >= 64
                if can_qr and (qr_cache_img is None or qr_cache_url != s["url"]):
                    qr = qrcode.QRCode(border=1, box_size=2)
                    qr.add_data(s["url"])
                    qr.make(fit=True)
                    qr_cache_img = qr.make_image(fill_color="black", back_color="white").convert("1")
                    qr_cache_url = s["url"]

                show_qr = can_qr and int(now) % 10 < 4
                if show_qr and qr_cache_img is not None:
                    img.paste(qr_cache_img.resize((64, 64)), (0, 0))
                    draw.text((68, 0), "wage-pi", fill=255)
                    draw.text((68, 14), s["ip"][:15], fill=255)
                    draw.text((68, 28), "Web :8000", fill=255)
                    draw.text((68, 42), driver, fill=255)
                else:
                    draw.text((0, 0), "wage-pi", fill=255)
                    draw.text((0, 12), s["url"][:22], fill=255)
                    draw.text((0, 24), f"Aktiv: {s['person']['name'][:12]}", fill=255)
                    draw.text((0, 36), f"Waage: {'online' if s['scale_online'] else 'offline'}", fill=255)
                    draw.text((0, 48), f"Laeufe heute: {s['runs_today']}", fill=255)

                dev.display(img)
                set_status(f"running:{driver}")
                time.sleep(2)
            except Exception as exc:
                set_status(f"degraded:{type(exc).__name__}")
                dev = None
                time.sleep(2)
    except ServiceStop:
        show_stop_screen(dev, Image, ImageDraw)
        set_status("stopped")
        raise
