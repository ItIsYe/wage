"""Spielraum: Raumcode, Spieler, Beitritt und Wiederbeitritt. Reine Logik ohne Netzwerk (testbar).

Es gibt immer hoechstens einen Raum: der Pi leitet ein Spiel fuer alle, die vor seinem Bildschirm stehen.
"""
from __future__ import annotations

import secrets
import time
from dataclasses import dataclass, field

CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ"   # ohne I und O (Verwechslung mit 1 und 0)
CODE_LENGTH = 4
MAX_PLAYERS = 10
NAME_MAX = 16


class JoinError(Exception):
    """Beitritt abgelehnt; die Meldung ist fuer das Handy gedacht."""


def new_code() -> str:
    return "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))


def clean_name(name: str) -> str:
    return " ".join((name or "").split())


@dataclass
class Player:
    id: str
    name: str
    token: str
    score: int = 0
    connected: bool = False
    joined_at: float = field(default_factory=time.time)
    person_id: int | None = None      # Person der Waage (Kombi-Spiele), gilt fuer den ganzen Abend
    device: str | None = None         # MAC-Adresse des Handys (nur im Speicher), erkennt dasselbe Geraet wieder

    def public(self) -> dict:
        return {"id": self.id, "name": self.name, "score": self.score, "connected": self.connected}


class Room:
    def __init__(self, code: str | None = None):
        self.code = code or new_code()
        self.players: dict[str, Player] = {}
        self.phase = "lobby"

    def join(self, code: str, name: str, device: str | None = None) -> Player:
        """device: MAC-Adresse des Handys, falls bekannt. Dasselbe Handy bekommt seinen Platz sofort zurueck (z.B.
        Bildschirm war aus, Anmeldefenster neu geoeffnet, Browser-Daten weg) - auch wenn der Pi die alte Verbindung
        noch fuer lebendig haelt. Ein anderes Geraet bekommt einen belegten Namen erst, wenn der Spieler getrennt ist."""
        if (code or "").strip().upper() != self.code:
            raise JoinError("Falscher Raumcode – schau auf den Bildschirm.")
        name = clean_name(name)
        if not name:
            raise JoinError("Bitte einen Namen eingeben.")
        if len(name) > NAME_MAX:
            raise JoinError(f"Der Name ist zu lang (höchstens {NAME_MAX} Zeichen).")
        same = next((p for p in self.players.values() if p.name.casefold() == name.casefold()), None)
        if same is not None:
            same_device = device is not None and same.device == device
            if same.connected and not same_device:
                raise JoinError("Der Name ist schon vergeben – nimm einen anderen.")
            # Platz mit gleichem Namen wieder einnehmen (z.B. anderes Handy oder Browser-Daten weg);
            # Punkte bleiben, das alte Handy bzw. Fenster kommt nicht mehr hinein
            same.token = secrets.token_urlsafe(16)
            same.device = device or same.device
            return same
        if len(self.players) >= MAX_PLAYERS:
            raise JoinError(f"Der Raum ist voll ({MAX_PLAYERS} Spieler).")
        player = Player(id=secrets.token_hex(4), name=name, token=secrets.token_urlsafe(16), device=device)
        self.players[player.id] = player
        return player

    def by_token(self, token: str) -> Player | None:
        if not token:
            return None
        return next((p for p in self.players.values() if secrets.compare_digest(p.token, token)), None)

    def by_device(self, device: str | None) -> Player | None:
        if not device:
            return None
        return next((p for p in self.players.values() if p.device == device), None)

    def remove(self, player_id: str) -> Player | None:
        return self.players.pop(player_id, None)

    def connected_count(self) -> int:
        return sum(1 for p in self.players.values() if p.connected)

    def public(self) -> dict:
        players = sorted(self.players.values(), key=lambda p: p.joined_at)
        return {"code": self.code, "phase": self.phase, "max": MAX_PLAYERS,
                "players": [p.public() for p in players]}
