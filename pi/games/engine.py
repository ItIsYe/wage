"""Grundlage fuer alle Spiele: der Spieldienst (service.py) startet ein Spiel, reicht Aktionen von
Bildschirm und Handys weiter, ruft regelmaessig tick() auf (Countdowns) und verschickt die Ansichten.

Ein neues Spiel erbt von Game, traegt sich in catalog.py ein und liefert eigene Ansichten; die
Oberflaechen (static/host.js, static/play.js) zeigen sie je nach game_id an.
Alle Methoden laufen unter der Sperre des Spieldiensts - kein eigenes Locking noetig.
"""
from __future__ import annotations

import time

from .rooms import Room


class Game:
    id = ""
    title = ""
    min_players = 1

    def __init__(self, room: Room, options: dict | None = None, now: float | None = None):
        self.room = room
        self.options = options or {}
        self.finished = False
        self._events: list[dict] = []

    # --- kleine Live-Ereignisse (z.B. Striche beim Malen) ohne den ganzen Stand zu verschicken ----
    def emit(self, event: dict) -> None:
        self._events.append(event)

    def pop_events(self) -> list[dict]:
        events, self._events = self._events, []
        return events

    # --- Ereignisse: True = Ansicht hat sich geaendert (Spieldienst verschickt den neuen Stand) ----
    def on_player(self, player_id: str, msg: dict, now: float) -> bool:
        return False

    def on_host(self, msg: dict, now: float) -> bool:
        return False

    def tick(self, now: float) -> bool:
        return False

    def wake_at(self) -> float | None:
        """Naechster Zeitpunkt (monotonic), zu dem tick() genau laufen soll (z.B. Startsignal beim Buzzer).
        Ohne Angabe laeuft tick() im normalen Takt des Spieldienstes (TICK_SECONDS)."""
        return None

    # --- Ansichten --------------------------------------------------------------------------
    def host_view(self, now: float) -> dict:
        return {}

    def player_view(self, player_id: str, now: float) -> dict:
        return {}

    # --- Ende -------------------------------------------------------------------------------
    def finish(self) -> None:
        """Aufraeumen beim Verlassen des Spiels (z.B. vorher aktive Person der Waage wiederherstellen)."""

    def points(self) -> dict[str, int]:
        """Punkte dieses Spiels je Spieler-ID; werden beim Zurueckkehren zur Lobby gutgeschrieben."""
        return {}


def ranking(room: Room, totals: dict[str, int]) -> list[dict]:
    """Rangliste aller Spieler im Raum (gleiche Punkte = gleicher Platz)."""
    rows = [{"id": pid, "name": p.name, "points": totals.get(pid, 0)} for pid, p in room.players.items()]
    rows.sort(key=lambda r: (-r["points"], r["name"].casefold()))
    place, prev = 0, None
    for i, r in enumerate(rows):
        if r["points"] != prev:
            place, prev = i + 1, r["points"]
        r["place"] = place
    return rows


def monotonic() -> float:
    return time.monotonic()
