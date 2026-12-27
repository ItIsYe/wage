"""Was die LED-Streifen im Spiele-Modus zeigen sollen (fuer wage-pi-leds, ueber app_state "games_light").

light_for() leitet aus der Bildschirm-Ansicht eines Spiels einen kleinen Lichtzustand ab, z.B. Countdown mit
Endzeit. Zeiten sind Unix-Zeit (time.time()), weil der LED-Dienst ein eigener Prozess ist.
"""
from __future__ import annotations

COUNTDOWN_PHASES = {"question", "write", "draw", "play", "choose", "place", "bet", "vote"}
FLASH_PHASES = {"reveal", "round_over", "round_end", "between", "result", "summary"}


def light_for(game_id: str, view: dict | None, now: float) -> dict:
    if not game_id or not view:
        return {"effect": "lobby"}
    phase = view.get("phase")
    if phase == "final":
        return {"effect": "party"}
    if game_id == "wheel" and phase == "spin":
        return {"effect": "spin", "until": round(now + view.get("spin_ms", 0) / 1000, 1)}
    if game_id == "buzzer" and phase == "armed":
        return {"effect": "buzzer", "go": round(now + view.get("go_in_ms", 0) / 1000, 2)}
    if game_id == "buzzer" and phase == "go":
        return {"effect": "buzzer", "go": round(now - view.get("go_since_ms", 0) / 1000, 2)}
    if game_id == "potato" and phase == "play":
        return {"effect": "bomb", "start": round(now - view.get("fuse_elapsed_ms", 0) / 1000, 1),
                "end": round(now + view.get("fuse_left_ms", 0) / 1000, 1)}
    if game_id == "potato" and phase == "boom":
        return {"effect": "boom", "key": f"boom:{view.get('round')}"}
    if game_id == "werwolf" and phase in ("night", "witch", "roles"):
        return {"effect": "night"}
    if game_id == "werwolf" and phase in ("dawn", "verdict"):
        return {"effect": "flash", "key": f"{phase}:{view.get('night')}:{view.get('day')}"}
    if view.get("at_scale"):                       # jemand muss an die Waage (Kombi-Spiele)
        return {"effect": "scale"}
    if phase in COUNTDOWN_PHASES and view.get("remaining_ms") and view.get("duration_ms"):
        return {"effect": "countdown", "end": round(now + view["remaining_ms"] / 1000, 1),
                "duration": round(view["duration_ms"] / 1000, 1)}
    if phase in FLASH_PHASES:
        return {"effect": "flash", "key": f"{phase}:{view.get('index', view.get('round', view.get('turn', '')))}"}
    return {"effect": "game"}


def same(a: dict | None, b: dict) -> bool:
    """Gleicher Lichtzustand? Endzeiten duerfen um eine halbe Sekunde schwanken (jede Ansicht rechnet neu)."""
    if not a or a.get("effect") != b.get("effect"):
        return False
    for k in ("end", "until", "go"):
        if k in b and abs(float(a.get(k, 0)) - float(b[k])) > 0.5:
            return False
    return a.get("key") == b.get("key") and a.get("duration") == b.get("duration")
