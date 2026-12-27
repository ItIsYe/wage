"""Verzeichnis der Spiele. Neue Spiele tragen sich hier ein (spaeter mit eigener Spiellogik je Modul).

uses_scale: Kombi-Spiel mit der Waage (dann waehlen Spieler eine Person der Waage oder legen eine an).
"""
from __future__ import annotations

GAMES = [
    {"id": "quiz", "title": "Quiz & Schätzfragen", "icon": "❓", "players": "2–10", "uses_scale": False,
     "available": False, "note": "kommt in Schritt 2"},
    {"id": "connect4", "title": "4 gewinnt", "icon": "🔴", "players": "2", "uses_scale": False,
     "available": False, "note": "kommt in Schritt 3"},
    {"id": "tictactoe", "title": "Tic-Tac-Toe", "icon": "❌", "players": "2", "uses_scale": False,
     "available": False, "note": "kommt in Schritt 3"},
    {"id": "wheel", "title": "Glücksrad", "icon": "🎡", "players": "2–10", "uses_scale": True,
     "available": False, "note": "kommt in Schritt 4"},
    {"id": "scale_duel", "title": "Waagen-Duell", "icon": "⚖️", "players": "2", "uses_scale": True,
     "available": False, "note": "kommt in Schritt 4"},
]


def public() -> list[dict]:
    return [dict(g) for g in GAMES]
