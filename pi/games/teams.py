"""Zwei Teams fuer Teamspiele (Tabu, Team-Staffel): zufaellig, von der Spielleitung neu mischbar."""
from __future__ import annotations

import random

TEAM_NAMES = ("Team Blau", "Team Orange")


def split(player_ids: list[str], rng: random.Random) -> list[list[str]]:
    """Zufaellig in zwei moeglichst gleich grosse Teams teilen (bei ungerader Zahl ist A groesser)."""
    ids = list(player_ids)
    rng.shuffle(ids)
    half = (len(ids) + 1) // 2
    return [ids[:half], ids[half:]]


def team_of(teams: list[list[str]], player_id: str) -> int | None:
    for i, members in enumerate(teams):
        if player_id in members:
            return i
    return None
