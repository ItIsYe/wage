"""Verzeichnis der Spiele. Ein neues Spiel: Klasse in einem eigenen Modul (Basis engine.Game), hier
eintragen und in den Oberflaechen (static/host.js, static/play.js) eine Ansicht fuer seine game_id anlegen.

uses_scale: Kombi-Spiel mit der Waage (dann waehlen Spieler eine Person der Waage oder legen eine an).
options: Einstellungen, die der Pi-Bildschirm vor dem Start anbietet (type "players": Spieler auswaehlen).
RULES: Anleitung je Spiel (kurze Stichpunkte), am Pi-Bildschirm und am Handy ueber den Knopf "Anleitung".
Punkte und Zeiten darin muessen zu den Spielen passen (Konstanten in den Modulen).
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
    {"id": "quiz", "about": "Frage auf dem Bildschirm, Antwort am Handy. Schnell und richtig gibt die meisten Punkte, bei Schätzfragen zählt die Nähe.", "title": "Quiz & Schätzfragen", "short": "Quiz & Schätzen", "icon": "❓", "players": "1–10", "uses_scale": False,
     "available": True, "min_players": 1,
     "options": [
         {"key": "count", "label": "Fragen", "choices": [[c, str(c)] for c in COUNTS], "default": 10},
         {"key": "seconds", "label": "Zeit pro Frage", "choices": [[t, f"{t} s"] for t in TIMES], "default": 20},
         {"key": "kind", "label": "Art", "choices": [[k, v] for k, v in KINDS.items()], "default": "mixed"},
     ]},
    {"id": "slf", "about": "Buchstabe auf dem Bildschirm, alle füllen die Kategorien am Handy. Wer fertig ist, ruft Stopp – danach stimmen alle ab, was gilt.", "title": "Stadt-Land-Fluss", "icon": "🌍", "players": "1–10", "uses_scale": False,
     "available": True, "min_players": 1,
     "options": [
         {"key": "categories", "label": "Kategorien", "choices": [[k, v[0]] for k, v in CATEGORY_SETS.items()],
          "default": "classic"},
         {"key": "rounds", "label": "Runden", "choices": [[r, str(r)] for r in SLF_ROUNDS], "default": 3},
         {"key": "seconds", "label": "Zeit pro Runde", "choices": [[t, f"{t} s"] for t in SLF_TIMES], "default": 90},
     ]},
    {"id": "draw", "about": "Einer malt am Handy, das Bild erscheint live auf dem Bildschirm, die anderen raten am Handy.", "title": "Montagsmaler", "icon": "🎨", "players": "2–10", "uses_scale": False,
     "available": True, "min_players": 2,
     "options": [
         {"key": "turns", "label": "Malen", "choices": [[k, v] for k, v in DRAW_TURNS.items()], "default": 1},
         {"key": "seconds", "label": "Zeit pro Bild", "choices": [[t, f"{t} s"] for t in DRAW_TIMES], "default": 90},
     ]},
    {"id": "wwe", "about": "Frage auf dem Bildschirm, alle stimmen am Handy für einen Mitspieler. Wer mit der Mehrheit stimmt, bekommt Punkte.", "title": "Wer würde eher …?", "icon": "🤔", "players": "3–10", "uses_scale": False,
     "available": True, "min_players": 3,
     "options": [
         {"key": "rounds", "label": "Fragen", "choices": [[r, str(r)] for r in WWE_ROUNDS], "default": 10},
         {"key": "seconds", "label": "Zeit pro Frage", "choices": [[t, f"{t} s"] for t in WWE_TIMES], "default": 20},
     ]},
    {"id": "buzzer", "about": "Erst wenn Bildschirm, LEDs und Handys grün werden, drücken! Wer zu früh drückt, bekommt Abzug.", "title": "Reaktions-Buzzer", "icon": "⚡", "players": "1–10", "uses_scale": False,
     "available": True, "min_players": 1,
     "options": [{"key": "rounds", "label": "Runden", "choices": [[r, str(r)] for r in BUZZ_ROUNDS], "default": 10}]},
    {"id": "bluff", "about": "Jeder erfindet am Handy eine falsche Antwort, dann sucht ihr die echte. Punkte fürs Richtigliegen und für jeden, der auf eure Lüge reinfällt.", "title": "Bluff-Quiz", "icon": "🤥", "players": "2–10", "uses_scale": False,
     "available": True, "min_players": 2,
     "options": [
         {"key": "rounds", "label": "Fragen", "choices": [[r, str(r)] for r in BLUFF_ROUNDS], "default": 8},
         {"key": "seconds", "label": "Zeit zum Lügen", "choices": [[t, f"{t} s"] for t in BLUFF_TIMES], "default": 60},
     ]},
    {"id": "undercover", "about": "Alle haben dasselbe geheime Wort, die Undercover ein ähnliches. Reihum laut ein Hinweiswort sagen, dann abstimmen.", "title": "Undercover", "icon": "🕵️", "players": "4–10", "uses_scale": False,
     "available": True, "min_players": 4,
     "options": [{"key": "undercover", "label": "Undercover", "choices": [[k, v] for k, v in UC_COUNTS.items()],
                  "default": 1}]},
    {"id": "tabu", "about": "Zwei Teams. Einer erklärt Begriffe am Handy ohne die verbotenen Wörter, sein Team rät laut, das andere drückt „Tabu!“.", "title": "Tabu", "icon": "🤐", "players": "4–10", "uses_scale": False,
     "available": True, "min_players": 4,
     "options": [
         {"key": "seconds", "label": "Zeit pro Zug", "choices": [[t, f"{t} s"] for t in TABU_TIMES], "default": 90},
         {"key": "rounds", "label": "Erklären", "choices": [[k, v] for k, v in TABU_ROUNDS.items()], "default": 1},
     ]},
    {"id": "potato", "about": "Wer die Bombe hat, tippt ein Wort zur Kategorie mit dem Buchstaben – dann springt sie weiter. Wer sie beim Knall hat, verliert.", "title": "Heiße Kartoffel", "icon": "💣", "players": "2–10", "uses_scale": False,
     "available": True, "min_players": 2,
     "options": [
         {"key": "rounds", "label": "Runden", "choices": [[r, str(r)] for r in POTATO_ROUNDS], "default": 5},
         {"key": "fuse", "label": "Zündschnur", "choices": [[k, v[0]] for k, v in FUSES.items()], "default": "mid"},
     ]},
    {"id": "werwolf", "about": "Rollen geheim am Handy. Nachts schlagen die Werwölfe zu, tagsüber stimmt das Dorf ab. Seherin, Hexe und Jäger helfen dem Dorf.", "title": "Werwolf", "icon": "🐺", "players": "5–10", "uses_scale": False,
     "available": True, "min_players": 5, "options": []},
    {"id": "connect4", "about": "Zwei Spieler werfen abwechselnd am Handy ihre Steine ein – wer zuerst vier in einer Reihe hat, gewinnt.", "title": "4 gewinnt", "icon": "🔴", "players": "2", "uses_scale": False,
     "available": True, "min_players": 2, "options": _DUEL_OPTIONS},
    {"id": "tictactoe", "about": "Zwei Spieler, abwechselnd X und O am Handy – drei in einer Reihe gewinnt.", "title": "Tic-Tac-Toe", "icon": "❌", "players": "2", "uses_scale": False,
     "available": True, "min_players": 2, "options": _DUEL_OPTIONS},
    {"id": "ships", "about": "Duell zu zweit: Flotte am Handy aufstellen, dann abwechselnd schießen. Treffer = nochmal.", "title": "Schiffe versenken", "icon": "🚢", "players": "2", "uses_scale": False,
     "available": True, "min_players": 2,
     "options": [
         {"key": "players", "label": "Spieler", "type": "players", "count": 2},
         {"key": "size", "label": "Feld", "choices": [[k, v[0]] for k, v in SHIP_SIZES.items()], "default": 8},
     ]},
    {"id": "wheel", "about": "Das Rad entscheidet, wer an die Waage muss. Zeit und Bestzeit erscheinen auf dem Bildschirm.", "title": "Glücksrad", "icon": "🎡", "players": "1–10", "uses_scale": True,
     "available": True, "min_players": 1,
     "options": [{"key": "pool", "label": "Aufs Rad", "choices": [[k, v] for k, v in WHEEL_POOLS.items()],
                  "default": "all"}]},
    {"id": "scale_duel", "about": "Zwei Spieler messen nacheinander an der Waage – der Schnellere gewinnt.", "title": "Waagen-Duell", "icon": "⚖️", "players": "2", "uses_scale": True,
     "available": True, "min_players": 2,
     "options": [{"key": "players", "label": "Spieler", "type": "players", "count": 2}]},
    {"id": "timebet", "about": "Einer muss an die Waage, alle anderen tippen vorher seine Zeit. Wer am nächsten dran ist, gewinnt.", "title": "Zeit-Wette", "icon": "⏱️", "players": "2–10", "uses_scale": True,
     "available": True, "min_players": 2,
     "options": [{"key": "rounds", "label": "Läufe", "choices": [[r, str(r)] for r in BET_ROUNDS], "default": 5}]},
    {"id": "relay", "about": "Zwei Teams messen abwechselnd an der Waage. Es gewinnt die bessere Durchschnittszeit.", "title": "Team-Staffel", "icon": "🏃", "players": "2–10", "uses_scale": True,
     "available": True, "min_players": 2,
     "options": [{"key": "runs", "label": "Messen", "choices": [[k, v] for k, v in RELAY_RUNS.items()], "default": 1}]},
]

# Anleitung je Spiel: 3-6 kurze Stichpunkte (Ablauf, Punkte, wer gewinnt). "Spielleitung" = wer am Pi-Bildschirm tippt.
RULES = {
    "quiz": [
        "Die Frage steht auf dem Bildschirm, ihr antwortet am Handy.",
        "Auswahlfrage: richtig gibt 500 Punkte, dazu bis zu 500 fürs Tempo – je schneller, desto mehr.",
        "Schätzfrage: Zahl am Handy eintippen. Die nächste Schätzung bekommt 1000, dann 750, 500 und 300, "
        "jede weitere 200. Genau getroffen: +250.",
        "Die Frage endet früher, wenn alle geantwortet haben.",
        "Wer nach der letzten Frage die meisten Punkte hat, gewinnt.",
    ],
    "slf": [
        "Auf dem Bildschirm steht ein Buchstabe. Füllt am Handy alle Kategorien mit Wörtern, die damit anfangen.",
        "Wer alles ausgefüllt hat, kann „Stopp“ drücken – dann haben alle noch 10 Sekunden.",
        "Danach wird je Kategorie abgestimmt: Tippt am Handy bei Antworten, die nicht gelten, auf „raus?“. "
        "Raus ist eine Antwort, wenn mehr als die Hälfte der anderen sie rauswählt.",
        "Falscher Anfangsbuchstabe ist automatisch raus. Die Spielleitung kann am Bildschirm umentscheiden.",
        "Punkte je Kategorie: einzige gültige Antwort 20, eigene Antwort 10, dieselbe Antwort wie jemand anderes 5. "
        "Kleine Tippfehler zählen als dieselbe Antwort.",
    ],
    "draw": [
        "Reihum malt einer: Er sucht sich am Handy eins von drei Wörtern aus und malt es. "
        "Das Bild erscheint live auf dem Bildschirm.",
        "Keine Buchstaben oder Zahlen malen.",
        "Alle anderen raten am Handy. Groß/klein und kleine Tippfehler sind egal, knapp daneben gibt einen Hinweis.",
        "Richtig geraten: 100 Punkte plus bis zu 300 fürs Tempo. Der Maler bekommt 50 je richtigem Rater.",
        "Das Bild endet früher, wenn alle richtig geraten haben.",
    ],
    "wwe": [
        "Auf dem Bildschirm steht eine Frage wie „Wer würde eher …?“.",
        "Jeder stimmt am Handy für einen Mitspieler – auch für sich selbst ist erlaubt.",
        "Wer mit der Mehrheit stimmt, bekommt 100 Punkte. Bei Gleichstand zählt jeder der Meistgenannten.",
        "Am Ende: Endstand und wer am häufigsten genannt wurde.",
    ],
    "buzzer": [
        "Erst heißt es „Achtung“ (die LEDs pulsieren pink). Nach 2–6 Sekunden werden Bildschirm, LEDs und Handys grün.",
        "Dann so schnell wie möglich am Handy drücken – ihr habt 3 Sekunden.",
        "Die schnellsten fünf bekommen 300, 200, 150, 100 und 50 Punkte.",
        "Wer vor Grün drückt, hat einen Fehlstart: 100 Punkte Abzug.",
        "Die Laufzeit im WLAN wird herausgerechnet, ein langsameres Handy ist kein Nachteil.",
    ],
    "bluff": [
        "Auf dem Bildschirm steht eine kuriose Frage.",
        "Jeder denkt sich am Handy eine glaubhafte falsche Antwort aus. Zu nah an der Wahrheit geht nicht.",
        "Dann stehen alle Lügen und die echte Antwort zur Wahl. Tippt auf die, die ihr für echt haltet – "
        "die eigene Lüge ist gesperrt.",
        "Echte Antwort gefunden: 500 Punkte. Für jeden, der auf eure Lüge reinfällt: 250 Punkte.",
        "Sind zu wenige Lügen da, mischt der Pi eigene dazu.",
    ],
    "undercover": [
        "Jeder bekommt am Handy ein geheimes Wort. Fast alle haben dasselbe, die Undercover ein ähnliches – "
        "und keiner weiß, ob er Undercover ist.",
        "Reihum sagt jeder laut ein Hinweiswort zu seinem Wort (Reihenfolge auf dem Bildschirm), "
        "aber nicht das Wort selbst.",
        "Dann stimmen alle am Handy ab, wer Undercover ist. Wer die meisten Stimmen hat, fliegt raus und seine Rolle "
        "wird gezeigt (Gleichstand: niemand).",
        "Die Bürger gewinnen, wenn alle Undercover raus sind, die Undercover, sobald sie nicht mehr in der Unterzahl sind.",
        "Punkte für jeden im Siegerteam: Bürger 300, Undercover 500.",
    ],
    "tabu": [
        "Zwei Teams, zufällig gemischt (vor dem Start neu mischbar).",
        "Reihum erklärt einer seinem Team den Begriff auf seinem Handy – ohne die verbotenen Wörter darunter. "
        "Sein Team rät laut.",
        "Erraten: „Erraten“ drücken, +1 fürs Team. Zu schwer: „Weiter“, das kostet nichts.",
        "Das andere Team sieht dieselbe Karte und drückt „Tabu!“, wenn ein verbotenes Wort fällt: −1.",
        "Am Ende bekommt jedes Teammitglied 100 Punkte je Teampunkt.",
    ],
    "potato": [
        "Jede Runde hat eine Kategorie und einen Buchstaben, z. B. „Tier mit B“.",
        "Wer die Bombe hat, tippt am Handy ein passendes Wort – dann springt sie zu einem zufälligen Mitspieler.",
        "Schon genannte Wörter zählen nicht. Passt ein Wort nicht, kann die Spielleitung es am Bildschirm streichen, "
        "dann geht die Bombe zurück.",
        "Die Zündschnur ist geheim, die LEDs pulsieren immer schneller.",
        "Wer die Bombe beim Knall hat, geht leer aus, alle anderen bekommen 100 Punkte. "
        "Dazu gibt jedes gültige Wort 20 Punkte.",
    ],
    "werwolf": [
        "Jeder sieht am Handy geheim seine Rolle: Werwolf (ab 7 Spielern zwei), Seherin, Hexe, Jäger, "
        "der Rest Dorfbewohner.",
        "Nachts tippen alle gleichzeitig: Werwölfe wählen ein Opfer, die Seherin prüft jemanden, alle anderen geben "
        "einen Verdacht ab (zählt nicht – so verrät niemand seine Rolle).",
        "Die Hexe kann einmal heilen und einmal vergiften. Stirbt der Jäger, nimmt er jemanden mit.",
        "Tagsüber diskutiert ihr am Tisch und stimmt dann am Handy ab: Wer die meisten Stimmen hat, scheidet aus "
        "(Gleichstand: niemand).",
        "Das Dorf gewinnt, wenn alle Werwölfe tot sind, die Werwölfe, wenn sie mindestens so viele sind wie der Rest. "
        "Jeder im Siegerteam bekommt 500 Punkte, auch die Toten.",
    ],
    "connect4": [
        "Zwei Spieler, die anderen schauen am Bildschirm zu.",
        "Abwechselnd am Handy eine Spalte antippen – der Stein fällt nach unten.",
        "Wer zuerst vier in einer Reihe hat (waagerecht, senkrecht oder schräg), gewinnt die Runde.",
        "30 Sekunden pro Zug, sonst gibt es einen Zufallszug. Wer anfängt, wechselt jede Runde.",
        "Punkte: Rundensieg 500, Unentschieden je 200, Sieger des Duells +500. "
        "Bei „Best of 3“ gewinnt, wer zuerst 2 Runden holt.",
    ],
    "tictactoe": [
        "Zwei Spieler, die anderen schauen am Bildschirm zu.",
        "Abwechselnd am Handy ein freies Feld antippen: einer setzt X, der andere O.",
        "Wer zuerst drei in einer Reihe hat (waagerecht, senkrecht oder schräg), gewinnt die Runde.",
        "30 Sekunden pro Zug, sonst gibt es einen Zufallszug. Wer anfängt, wechselt jede Runde.",
        "Punkte: Rundensieg 500, Unentschieden je 200, Sieger des Duells +500. "
        "Bei „Best of 3“ gewinnt, wer zuerst 2 Runden holt.",
    ],
    "ships": [
        "Duell zu zweit, die anderen schauen am Bildschirm zu.",
        "Die Flotte wird am Handy zufällig aufgestellt: „Neu würfeln“, bis es passt, dann „Bereit“ "
        "(nach 60 Sekunden automatisch).",
        "Abwechselnd auf ein Feld des Gegners tippen. Treffer = nochmal schießen.",
        "30 Sekunden pro Schuss, sonst gibt es einen Zufallsschuss.",
        "Wer zuerst alle Schiffe des Gegners versenkt, gewinnt 1000 Punkte. "
        "Der Bildschirm zeigt nur die Schüsse, nie die Aufstellung.",
    ],
    "wheel": [
        "Zuerst wählt jeder am Handy seine Person der Waage aus oder legt sich neu an.",
        "Die Spielleitung dreht am Bildschirm das Rad. Wen es trifft, der muss an die Waage.",
        "Zeit und Bestzeit erscheinen auf dem Bildschirm.",
        "Wer dran war, kommt erst wieder aufs Rad, wenn alle einmal dran waren.",
        "Bei „Die 3 Letzten“ kommen nur die 3 mit den wenigsten Punkten aufs Rad. Das Rad selbst gibt keine Punkte.",
    ],
    "scale_duel": [
        "Zwei Spieler – von der Spielleitung gewählt oder zufällig.",
        "Jeder wählt am Handy seine Person der Waage aus oder legt sich neu an.",
        "Nacheinander macht jeder einen Lauf an der Waage.",
        "Der Schnellere gewinnt 500 Punkte, bei gleicher Zeit bekommen beide 200.",
    ],
    "timebet": [
        "Zuerst wählt jeder am Handy seine Person der Waage aus oder legt sich neu an.",
        "Pro Lauf muss einer an die Waage, reihum kommt jeder dran.",
        "Alle anderen tippen vorher am Handy, welche Zeit er schafft. Seine Bestzeit und letzte Zeit helfen dabei.",
        "Am nächsten dran: 300 Punkte, dann 200 und 100. Auf 0,1 Sekunden genau: +200.",
    ],
    "relay": [
        "Zwei Teams, zufällig gemischt (vor dem Start neu mischbar).",
        "Jeder wählt am Handy seine Person der Waage aus oder legt sich neu an.",
        "Die Teams messen abwechselnd an der Waage, jeder einmal oder zweimal.",
        "Es gewinnt das Team mit der besseren Durchschnittszeit – so sind auch ungleich große Teams fair.",
        "Jeder im Siegerteam bekommt 500 Punkte, die schnellste Einzelzeit +200.",
    ],
}

FACTORIES = {"quiz": Quiz, "slf": StadtLandFluss, "draw": Montagsmaler, "connect4": ConnectFour,
             "tictactoe": TicTacToe, "ships": Battleship, "wheel": Wheel, "scale_duel": ScaleDuel,
             "wwe": WhoWouldRather, "buzzer": Buzzer, "timebet": TimeBet,
             "bluff": BluffQuiz, "undercover": Undercover, "tabu": Tabu, "potato": HotPotato, "relay": Relay,
             "werwolf": Werwolf}


def public() -> list[dict]:
    return [dict(g) for g in GAMES]


def rules() -> dict[str, dict]:
    """Anleitungen aller Spiele fuer Bildschirm und Handys (eigener Abruf, nicht im Zustand: der geht bei jeder
    Aenderung raus)."""
    return {g["id"]: {"title": g["title"], "icon": g["icon"], "players": g["players"], "about": g["about"],
                      "rules": RULES.get(g["id"], [])} for g in GAMES}


def get(game_id: str) -> dict | None:
    return next((g for g in GAMES if g["id"] == game_id), None)
