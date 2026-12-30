"""Ton am Pi-Bildschirm: Einstellungen und Testton (siehe common/sound.py)."""
from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel, Field

from common import sound as sound_mod

from .database import db_cursor, utc_now_iso

router = APIRouter(prefix="/api/v1/config/sound", tags=["sound"])


class SoundConfig(BaseModel):
    enabled: bool = True
    volume: int = Field(default=60, ge=0, le=100)
    games: bool = True
    scale: bool = True
    system: bool = True


def _put(values: dict[str, str]) -> None:
    with db_cursor() as (_, cur):
        for key, value in values.items():
            cur.execute("INSERT INTO app_state(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                        (key, value))


@router.get("")
def get_sound():
    keys = sound_mod.KEYS
    with db_cursor() as (_, cur):
        rows = cur.execute(f"SELECT key, value FROM app_state WHERE key IN ({','.join('?' * len(keys))})", keys).fetchall()
    return sound_mod.settings({r["key"]: r["value"] for r in rows})


@router.post("")
def save_sound(cfg: SoundConfig):
    _put(sound_mod.to_values(cfg.model_dump()))
    return {"ok": True, "message": "Ton gespeichert. Der Pi-Bildschirm übernimmt es in wenigen Sekunden."}


@router.post("/test")
def test_sound():
    """Testton am Pi-Bildschirm (nicht am Gerät, an dem die Seite offen ist): der Kiosk fragt alle paar Sekunden
    /api/v1/mode und spielt bei neuem Zeitpunkt einen Ton."""
    _put({sound_mod.TEST_KEY: utc_now_iso()})
    return {"ok": True, "message": "Testton am Pi-Bildschirm kommt in wenigen Sekunden."}
