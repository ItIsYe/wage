"""Ton am Pi-Bildschirm: Einstellungen und Testton (siehe common/sound.py)."""
from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel, Field

from common import sound as sound_mod
from common.state import read_keys, write_values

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
        write_values(cur, values)


@router.get("")
def get_sound():
    with db_cursor() as (conn, _):
        return sound_mod.settings(read_keys(conn, sound_mod.KEYS))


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
