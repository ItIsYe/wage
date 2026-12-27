"""OLED-Anzeige im Spiele-Modus: wie kommen Spieler ins Spiel?

Wechselt alle paar Sekunden zwischen
  1. QR-Code fuer das Spiele-WLAN (nur wenn es laeuft) mit Name und Passwort,
  2. QR-Code fuer die Spielseite mit dem Raumcode,
  3. Text: Raumcode gross, Adresse, WLAN.
Die Daten schreibt der Spieldienst nach app_state "games_join" (games/service.py publish_join).
"""
from __future__ import annotations

import json

PAGE_SECONDS = 4


def current_join(values: dict) -> dict | None:
    """Beitrittsdaten aus app_state-Werten; None ausserhalb des Spiele-Modus.

    Daten aus einer frueheren Spiele-Runde (vor pi_mode_since) zaehlen nicht: {} (Spieldienst noch nicht bereit)."""
    import time

    from common.mode import K_MODE_SINCE, MODE_GAMES, effective_mode
    from common.runtime import seconds_since

    if effective_mode(values) != MODE_GAMES:
        return None
    try:
        join = json.loads(values.get("games_join") or "{}")
    except ValueError:
        return {}
    if not isinstance(join, dict) or not join.get("code"):
        return {}
    age = seconds_since(values.get(K_MODE_SINCE))
    if age is not None and float(join.get("at", 0)) < time.time() - age - 2:
        return {}
    return join


def pages(join: dict) -> list[str]:
    if not join:
        return ["wait"]
    out = []
    if join.get("wifi_active") and join.get("wifi_qr"):
        out.append("wifi")
    if join.get("url"):
        out.append("url")
    out.append("text")
    return out


def _font(ImageFont, size: int):
    try:
        return ImageFont.load_default(size=size)    # Pillow >= 10.1 mit FreeType
    except Exception:
        return ImageFont.load_default()


def _fit(draw, ImageFont, text: str, max_w: int):
    """Text in die Breite bringen: erst kleinere Schrift, dann kuerzen."""
    for size in (10, 9, 8):
        font = _font(ImageFont, size)
        try:
            if draw.textlength(text, font=font) <= max_w:
                return text, font
        except Exception:
            return text[: max(1, max_w // 6)], None
    while len(text) > 1 and draw.textlength(text + "…", font=font) > max_w:
        text = text[:-1]
    return text + "…", font


def render(Image, ImageDraw, ImageFont, size: tuple, join: dict, now: float, make_qr):
    """Bild fuer das OLED. make_qr(text) liefert ein 1-Bit-QR-Bild (oder None)."""
    img = Image.new("1", size)
    draw = ImageDraw.Draw(img)
    plist = pages(join)
    page = plist[int(now // PAGE_SECONDS) % len(plist)]
    w = size[0]
    if page == "wait":
        draw.text((0, 0), "Spiele-Modus", fill=255)
        draw.text((0, 20), "Spieldienst", fill=255)
        draw.text((0, 32), "startet ...", fill=255)
        return img
    code = join.get("code", "")
    qr_side = min(64, size[1])
    if page in ("wifi", "url"):
        qr = make_qr(join["wifi_qr"] if page == "wifi" else join["url"])
        if qr is not None:
            img.paste(qr.resize((qr_side, qr_side)), (0, 0))
            x = qr_side + 3
        else:
            x = 0
        if page == "wifi":
            draw.text((x, 0), "1. WLAN", fill=255)
            text, font = _fit(draw, ImageFont, join.get("ssid", ""), w - x)
            draw.text((x, 14), text, font=font, fill=255)
            draw.text((x, 30), "Passwort", fill=255)
            text, font = _fit(draw, ImageFont, join.get("password", ""), w - x)
            draw.text((x, 44), text, font=font, fill=255)
        else:
            step = "2. Spiel" if "wifi" in plist else "Spiel"
            draw.text((x, 0), step, fill=255)
            draw.text((x, 14), "Code", fill=255)
            draw.text((x, 28), code, font=_font(ImageFont, 22), fill=255)
        return img
    # Textseite
    draw.text((0, 0), "Spiele - Code", fill=255)
    big = _font(ImageFont, 26)
    try:
        tw = draw.textlength(code, font=big)
    except Exception:
        tw = 0
    draw.text((max(0, (w - tw) // 2), 11), code, font=big, fill=255)
    draw.text((0, 40), join.get("url_short", "")[:21], fill=255)
    if join.get("wifi_active"):
        text, font = _fit(draw, ImageFont, f"WLAN {join.get('ssid', '')}", w)
        draw.text((0, 52), text, font=font, fill=255)
    return img
