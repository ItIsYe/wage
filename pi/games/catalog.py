"""Verzeichnis der Spiele. Ein neues Spiel: Klasse in einem eigenen Modul (Basis engine.Game), hier
eintragen und in den Oberflaechen (static/host.js, static/play.js) eine Ansicht fuer seine game_id anlegen.

uses_scale: Kombi-Spiel mit der Waage (dann waehlen Spieler eine Person der Waage oder legen eine an).
options: Einstellungen, die der Pi-Bildschirm vor dem Start anbietet (type "players": Spieler auswaehlen).
"""
from __future__ import annotations

from .board import MODES as DUEL_MODES, ConnectFour, TicTacToe
from .quiz import COUNTS, KINDS, TIMES, Quiz
from .scale_games import WHEEL_POOLS, ScaleDuel, Wheel

# Duelle: zwei Spieler auswaehlen (sonst zufaellig), 1 Runde oder Best of 3
_DUEL_OPTIONS = [
    {"key": "players", "label": "Spieler", "type": "players", "count": 2},
    {"key": "rounds", "label": "Runden", "choices": [[k, v] for k, v in DUEL_MODES.items()], "default": 1},
]

GAMES = [
    {"id": "quiz", "title": "Quiz & Schätzfragen", "icon": "❓", "players": "1–10", "uses_scale": False,
     "available": True, "min_players": 1,
     "options": [
         {"key": "count", "label": "Fragen", "choices": [[c, str(c)] for c in COUNTS], "default": 10},
         {"key": "seconds", "label": "Zeit pro Frage", "choices": [[t, f"{t} s"] for t in TIMES], "default": 20},
         {"key": "kind", "label": "Art", "choices": [[k, v] for k, v in KINDS.items()], "default": "mixed"},
     ]},
    {"id": "connect4", "title": "4 gewinnt", "icon": "🔴", "players": "2", "uses_scale": False,
     "available": True, "min_players": 2, "options": _DUEL_OPTIONS},
    {"id": "tictactoe", "title": "Tic-Tac-Toe", "icon": "❌", "players": "2", "uses_scale": False,
     "available": True, "min_players": 2, "options": _DUEL_OPTIONS},
    {"id": "wheel", "title": "Glücksrad", "icon": "🎡", "players": "1–10", "uses_scale": True,
     "available": True, "min_players": 1,
     "options": [{"key": "pool", "label": "Aufs Rad", "choices": [[k, v] for k, v in WHEEL_POOLS.items()],
                  "default": "all"}]},
    {"id": "scale_duel", "title": "Waagen-Duell", "icon": "⚖️", "players": "2", "uses_scale": True,
     "available": True, "min_players": 2,
     "options": [{"key": "players", "label": "Spieler", "type": "players", "count": 2}]},
]

FACTORIES = {"quiz": Quiz, "connect4": ConnectFour, "tictactoe": TicTacToe, "wheel": Wheel, "scale_duel": ScaleDuel}


def public() -> list[dict]:
    return [dict(g) for g in GAMES]


def get(game_id: str) -> dict | None:
    return next((g for g in GAMES if g["id"] == game_id), None)
