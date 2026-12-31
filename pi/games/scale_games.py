"""Kombi-Spiele mit der Waage: Gluecksrad, Waagen-Duell, Zeit-Wette, Team-Staffel.

Hier ist der Pi Waage UND Spielleiter: das Spiel stellt die Person an der Waage ein und wartet auf ihren
naechsten Lauf (Status "ok"). Der Lauf landet ganz normal in Laeufen und Bestenliste der Waage.

Vor dem Start waehlt jeder Spieler am Handy seine Person der Waage oder legt sich neu an (Phase "link");
die Zuordnung bleibt fuer den ganzen Abend. Am Ende wird die vorher aktive Person wiederhergestellt.

Gluecksrad: dreht sich auf dem Pi-Bildschirm und bestimmt, wer an die Waage muss (keine Spielpunkte).
Waagen-Duell: zwei Spieler messen nacheinander, der Schnellere bekommt 500 Punkte (Gleichstand je 200).
Zeit-Wette: einer muss an die Waage, alle anderen schaetzen vorher seine Zeit; wer am naechsten liegt, gewinnt.
Team-Staffel: zwei Teams (zufaellig, neu mischbar), abwechselnd misst jeder; das Team mit der besseren
Durchschnittszeit gewinnt (Durchschnitt, damit ungleich grosse Teams fair sind).

Die Spiele stehen in eigenen Dateien (scale_base, scale_wheel, scale_duel, scale_bet, scale_relay); diese Datei
fasst sie fuer den Spielekatalog zusammen.
"""
from __future__ import annotations

from .scale_base import OFFLINE_SECONDS, POLL_SECONDS, ScaleGame, ScaleStore, fmt_time
from .scale_bet import (BET_EXACT_BONUS, BET_EXACT_MS, BET_MAX_S, BET_POINTS, BET_RESULT_SECONDS, BET_ROUNDS,
                        BET_SECONDS, TimeBet, parse_seconds)
from .scale_duel import DUEL_TIE, DUEL_WIN, RESULT_SECONDS, ScaleDuel
from .scale_relay import RELAY_BETWEEN_SECONDS, RELAY_FASTEST, RELAY_RUNS, RELAY_WIN, Relay
from .scale_wheel import SPIN_SECONDS, WHEEL_POOLS, Wheel

__all__ = ["OFFLINE_SECONDS", "POLL_SECONDS", "ScaleGame", "ScaleStore", "fmt_time", "BET_EXACT_BONUS", "BET_EXACT_MS",
           "BET_MAX_S", "BET_POINTS", "BET_RESULT_SECONDS", "BET_ROUNDS", "BET_SECONDS", "TimeBet", "parse_seconds",
           "DUEL_TIE", "DUEL_WIN", "RESULT_SECONDS", "ScaleDuel", "RELAY_BETWEEN_SECONDS", "RELAY_FASTEST", "RELAY_RUNS",
           "RELAY_WIN", "Relay", "SPIN_SECONDS", "WHEEL_POOLS", "Wheel"]
