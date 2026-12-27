"""Verzeichnis der Spiele. Ein neues Spiel: Klasse in einem eigenen Modul (Basis engine.Game), hier
eintragen und in den Oberflaechen (static/host.js, static/play.js) eine Ansicht fuer seine game_id anlegen.

uses_scale: Kombi-Spiel mit der Waage (dann waehlen Spieler eine Person der Waage oder legen eine an).
options: Einstellungen, die der Pi-Bildschirm vor dem Start anbietet (type "players": Spieler auswaehlen).
"""
from __future__ import annotations

from .board import MODES as DUEL_MODES, ConnectFour, TicTacToe
from .draw import TIMES as DRAW_TIMES, TURNS as DRAW_TURNS, Montagsmaler
from .party import BUZZ_ROUNDS, WWE_ROUNDS, WWE_TIMES, Buzzer, WhoWouldRather
from .potato import FUSES, POTATO_ROUNDS, HotPotato
from .party2 import BLUFF_ROUNDS, BLUFF_TIMES, TABU_ROUNDS, TABU_TIMES, UC_COUNTS, BluffQuiz, Tabu, Undercover
from .quiz import COUNTS, KINDS, TIMES, Quiz
from .scale_games import BET_ROUNDS, RELAY_RUNS, WHEEL_POOLS, Relay, ScaleDuel, TimeBet, Wheel
from .ships import SIZES as SHIP_SIZES, Battleship
from .werwolf import Werwolf
from .slf import CATEGORY_SETS, ROUNDS as SLF_ROUNDS, TIMES as SLF_TIMES, StadtLandFluss

# Duelle: zwei Spieler auswaehlen (sonst zufaellig), 1 Runde oder Best of 3
_DUEL_OPTIONS = [
    {"key": "players", "label": "Spieler", "type": "players", "count": 2},
    {"key": "rounds", "label": "Runden", "choices": [[k, v] for k, v in DUEL_MODES.items()], "default": 1},
]

GAMES = [
    {"id": "quiz", "title": "Quiz & Schätz\u00adfragen", "icon": "❓", "players": "1–10", "uses_scale": False,
     "available": True, "min_players": 1,
     "options": [
         {"key": "count", "label": "Fragen", "choices": [[c, str(c)] for c in COUNTS], "default": 10},
         {"key": "seconds", "label": "Zeit pro Frage", "choices": [[t, f"{t} s"] for t in TIMES], "default": 20},
         {"key": "kind", "label": "Art", "choices": [[k, v] for k, v in KINDS.items()], "default": "mixed"},
     ]},
    {"id": "slf", "title": "Stadt-Land-Fluss", "icon": "🌍", "players": "1–10", "uses_scale": False,
     "available": True, "min_players": 1,
     "options": [
         {"key": "categories", "label": "Kategorien", "choices": [[k, v[0]] for k, v in CATEGORY_SETS.items()],
          "default": "classic"},
         {"key": "rounds", "label": "Runden", "choices": [[r, str(r)] for r in SLF_ROUNDS], "default": 3},
         {"key": "seconds", "label": "Zeit pro Runde", "choices": [[t, f"{t} s"] for t in SLF_TIMES], "default": 90},
     ]},
    {"id": "draw", "title": "Montagsmaler", "icon": "🎨", "players": "2–10", "uses_scale": False,
     "available": True, "min_players": 2,
     "options": [
         {"key": "turns", "label": "Malen", "choices": [[k, v] for k, v in DRAW_TURNS.items()], "default": 1},
         {"key": "seconds", "label": "Zeit pro Bild", "choices": [[t, f"{t} s"] for t in DRAW_TIMES], "default": 90},
     ]},
    {"id": "wwe", "title": "Wer würde eher …?", "icon": "🤔", "players": "3–10", "uses_scale": False,
     "available": True, "min_players": 3,
     "options": [
         {"key": "rounds", "label": "Fragen", "choices": [[r, str(r)] for r in WWE_ROUNDS], "default": 10},
         {"key": "seconds", "label": "Zeit pro Frage", "choices": [[t, f"{t} s"] for t in WWE_TIMES], "default": 20},
     ]},
    {"id": "buzzer", "title": "Reaktions-Buzzer", "icon": "⚡", "players": "1–10", "uses_scale": False,
     "available": True, "min_players": 1,
     "options": [{"key": "rounds", "label": "Runden", "choices": [[r, str(r)] for r in BUZZ_ROUNDS], "default": 10}]},
    {"id": "bluff", "title": "Bluff-Quiz", "icon": "🤥", "players": "2–10", "uses_scale": False,
     "available": True, "min_players": 2,
     "options": [
         {"key": "rounds", "label": "Fragen", "choices": [[r, str(r)] for r in BLUFF_ROUNDS], "default": 8},
         {"key": "seconds", "label": "Zeit zum Lügen", "choices": [[t, f"{t} s"] for t in BLUFF_TIMES], "default": 60},
     ]},
    {"id": "undercover", "title": "Undercover", "icon": "🕵️", "players": "4–10", "uses_scale": False,
     "available": True, "min_players": 4,
     "options": [{"key": "undercover", "label": "Undercover", "choices": [[k, v] for k, v in UC_COUNTS.items()],
                  "default": 1}]},
    {"id": "tabu", "title": "Tabu", "icon": "🤐", "players": "4–10", "uses_scale": False,
     "available": True, "min_players": 4,
     "options": [
         {"key": "seconds", "label": "Zeit pro Zug", "choices": [[t, f"{t} s"] for t in TABU_TIMES], "default": 90},
         {"key": "rounds", "label": "Erklären", "choices": [[k, v] for k, v in TABU_ROUNDS.items()], "default": 1},
     ]},
    {"id": "potato", "title": "Heiße Kartoffel", "icon": "💣", "players": "2–10", "uses_scale": False,
     "available": True, "min_players": 2,
     "options": [
         {"key": "rounds", "label": "Runden", "choices": [[r, str(r)] for r in POTATO_ROUNDS], "default": 5},
         {"key": "fuse", "label": "Zündschnur", "choices": [[k, v[0]] for k, v in FUSES.items()], "default": "mid"},
     ]},
    {"id": "werwolf", "title": "Werwolf", "icon": "🐺", "players": "5–10", "uses_scale": False,
     "available": True, "min_players": 5, "options": []},
    {"id": "connect4", "title": "4 gewinnt", "icon": "🔴", "players": "2", "uses_scale": False,
     "available": True, "min_players": 2, "options": _DUEL_OPTIONS},
    {"id": "tictactoe", "title": "Tic-Tac-Toe", "icon": "❌", "players": "2", "uses_scale": False,
     "available": True, "min_players": 2, "options": _DUEL_OPTIONS},
    {"id": "ships", "title": "Schiffe versenken", "icon": "🚢", "players": "2", "uses_scale": False,
     "available": True, "min_players": 2,
     "options": [
         {"key": "players", "label": "Spieler", "type": "players", "count": 2},
         {"key": "size", "label": "Feld", "choices": [[k, v[0]] for k, v in SHIP_SIZES.items()], "default": 8},
     ]},
    {"id": "wheel", "title": "Glücksrad", "icon": "🎡", "players": "1–10", "uses_scale": True,
     "available": True, "min_players": 1,
     "options": [{"key": "pool", "label": "Aufs Rad", "choices": [[k, v] for k, v in WHEEL_POOLS.items()],
                  "default": "all"}]},
    {"id": "scale_duel", "title": "Waagen-Duell", "icon": "⚖️", "players": "2", "uses_scale": True,
     "available": True, "min_players": 2,
     "options": [{"key": "players", "label": "Spieler", "type": "players", "count": 2}]},
    {"id": "timebet", "title": "Zeit-Wette", "icon": "⏱️", "players": "2–10", "uses_scale": True,
     "available": True, "min_players": 2,
     "options": [{"key": "rounds", "label": "Läufe", "choices": [[r, str(r)] for r in BET_ROUNDS], "default": 5}]},
    {"id": "relay", "title": "Team-Staffel", "icon": "🏃", "players": "2–10", "uses_scale": True,
     "available": True, "min_players": 2,
     "options": [{"key": "runs", "label": "Messen", "choices": [[k, v] for k, v in RELAY_RUNS.items()], "default": 1}]},
]

FACTORIES = {"quiz": Quiz, "slf": StadtLandFluss, "draw": Montagsmaler, "connect4": ConnectFour,
             "tictactoe": TicTacToe, "ships": Battleship, "wheel": Wheel, "scale_duel": ScaleDuel,
             "wwe": WhoWouldRather, "buzzer": Buzzer, "timebet": TimeBet,
             "bluff": BluffQuiz, "undercover": Undercover, "tabu": Tabu, "potato": HotPotato, "relay": Relay,
             "werwolf": Werwolf}


def public() -> list[dict]:
    return [dict(g) for g in GAMES]


def get(game_id: str) -> dict | None:
    return next((g for g in GAMES if g["id"] == game_id), None)
