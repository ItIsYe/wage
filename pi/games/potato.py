"""Heisse Kartoffel: eine Bombe wandert von Handy zu Handy.

Jede Runde hat eine Kategorie und einen Anfangsbuchstaben (z.B. "Tier mit B"). Wer die Bombe hat, tippt ein
passendes Wort; der Pi prueft Anfangsbuchstaben und ob es in dieser Runde schon genannt wurde, dann wandert die
Bombe zufaellig weiter. Ob das Wort wirklich zur Kategorie passt, entscheidet die Runde: die Spielleitung kann
das letzte Wort am Bildschirm fuer ungueltig erklaeren, dann geht die Bombe zurueck.

Die Zuendschnur ist zufaellig lang (geheim; die LEDs pulsieren immer schneller). Wer die Bombe beim Knall hat,
geht leer aus; alle anderen bekommen SURVIVE_POINTS, dazu WORD_POINTS je gueltigem Wort.
"""
from __future__ import annotations

import random

from .engine import Game, ranking
from .rooms import Room
from .slf import normalize

POTATO_ROUNDS = (3, 5, 8)
FUSES = {"short": ("Kurz (20–40 s)", 20, 40), "mid": ("Mittel (30–60 s)", 30, 60), "long": ("Lang (45–90 s)", 45, 90)}
READY_SECONDS = 4
BOOM_SECONDS = 8
SURVIVE_POINTS, WORD_POINTS = 100, 20
MAX_WORD = 30
CATEGORIES = ("Tier", "Vorname", "Stadt oder Land", "Essen oder Trinken", "Beruf", "Gegenstand im Haus",
              "Pflanze", "Marke", "Sportart oder Hobby", "Körperteil oder Kleidung")
LETTERS = "ABDEFGHKLMNPRSTW"


class HotPotato(Game):
    id = "potato"
    title = "Heiße Kartoffel"
    min_players = 2

    def __init__(self, room: Room, options: dict | None = None, now: float = 0.0, rng: random.Random | None = None):
        super().__init__(room, options)
        self.rng = rng or random.Random()
        opts = options or {}
        try:
            rounds = int(opts.get("rounds", 5))
        except (TypeError, ValueError):
            rounds = 5
        self.rounds = rounds if rounds in POTATO_ROUNDS else 5
        self.fuse = opts.get("fuse") if opts.get("fuse") in FUSES else "mid"
        self.round = 0
        self.total: dict[str, int] = {}
        self.losses: dict[str, int] = {}
        self.used_pairs: set[tuple[str, str]] = set()
        self.phase = "ready"
        self.category = ""
        self.letter = ""
        self.holder: str | None = None
        self.prev: str | None = None
        self.words: list[dict] = []             # {"pid","name","word"}
        self.boom_at = 0.0
        self.started = 0.0
        self.ready_until = 0.0
        self.boom_until = 0.0
        self.loser: str | None = None
        self.gained: dict[str, int] = {}
        self._new_round(now)

    def _connected(self) -> list[str]:
        return [p.id for p in self.room.players.values() if p.connected]

    def _name(self, pid: str | None) -> str:
        p = self.room.players.get(pid) if pid else None
        return p.name if p else "?"

    def _new_round(self, now: float) -> None:
        self.round += 1
        for _ in range(20):
            pair = (self.rng.choice(CATEGORIES), self.rng.choice(LETTERS))
            if pair not in self.used_pairs:
                break
        self.used_pairs.add(pair)
        self.category, self.letter = pair
        self.words = []
        self.loser = None
        players = self._connected() or list(self.room.players)
        self.holder = self.rng.choice(players)
        self.prev = None
        self.phase = "ready"
        self.ready_until = now + READY_SECONDS

    def _light(self, now: float) -> None:
        _, lo, hi = FUSES[self.fuse]
        self.started = now
        self.boom_at = now + self.rng.uniform(lo, hi)
        self.phase = "play"

    def _pass_on(self) -> None:
        others = [pid for pid in self._connected() if pid != self.holder]
        if not others:
            return
        choice = [pid for pid in others if pid != self.prev] or others
        self.prev, self.holder = self.holder, self.rng.choice(choice)

    def _boom(self, now: float) -> None:
        self.loser = self.holder
        self.losses[self.loser] = self.losses.get(self.loser, 0) + 1
        gained: dict[str, int] = {}
        for pid in self._connected():
            if pid != self.loser:
                gained[pid] = SURVIVE_POINTS
        for w in self.words:
            if w.get("valid", True):
                gained[w["pid"]] = gained.get(w["pid"], 0) + WORD_POINTS
        for pid, pts in gained.items():
            self.total[pid] = self.total.get(pid, 0) + pts
        self.gained = gained
        self.phase = "boom"
        self.boom_until = now + BOOM_SECONDS

    def _check(self, word: str) -> str | None:
        n = normalize(word)
        if len(n.replace(" ", "")) < 2:
            return "Zu kurz."
        if n[0] != self.letter.casefold():
            return f"Muss mit {self.letter} anfangen."
        if any(normalize(w["word"]) == n for w in self.words):
            return "Schon genannt – etwas anderes!"
        return None

    def wake_at(self) -> float | None:
        return self.boom_at if self.phase == "play" else None

    def tick(self, now: float) -> bool:
        if self.phase == "ready" and now >= self.ready_until:
            self._light(now)
            return True
        if self.phase == "play":
            if now >= self.boom_at:
                self._boom(now)
                return True
            if self.holder not in self.room.players or not self.room.players[self.holder].connected:
                self._pass_on()                  # Halter ist weg: Bombe springt weiter
                return True
        if self.phase == "boom" and now >= self.boom_until:
            self._next(now)
            return True
        return False

    def _next(self, now: float) -> None:
        if self.round >= self.rounds:
            self.phase = "final"
            self.finished = True
        else:
            self._new_round(now)

    def on_player(self, player_id: str, msg: dict, now: float) -> bool:
        if self.phase != "play" or player_id != self.holder or "word" not in msg:
            return False
        word = " ".join(str(msg.get("word") or "").split())[:MAX_WORD]
        err = self._check(word)
        if err:
            self.emit({"kind": "notice", "to": [player_id], "text": err})
            return False
        self.words.append({"pid": player_id, "name": self._name(player_id), "word": word})
        self._pass_on()
        return True

    def on_host(self, msg: dict, now: float) -> bool:
        cmd = msg.get("cmd")
        if cmd == "reject" and self.phase == "play" and self.words:
            last = self.words.pop()            # Bombe zurueck zu dem, der das Wort genannt hat
            self.prev, self.holder = None, last["pid"] if last["pid"] in self.room.players else self.holder
            self.emit({"kind": "notice", "to": [self.holder], "text": f"„{last['word']}“ zählt nicht – nochmal!"})
            return True
        if cmd == "go" and self.phase == "ready":
            self._light(now)
            return True
        if cmd == "next" and self.phase == "boom":
            self._next(now)
            return True
        return False

    def _view(self, now: float) -> dict:
        if self.phase == "final":
            most = max(self.losses.values(), default=0)
            return {"phase": "final", "ranking": ranking(self.room, self.total), "rounds": self.rounds,
                    "most_boom": sorted(self._name(p) for p, n in self.losses.items() if n == most and most > 0),
                    "most_boom_n": most}
        v = {"phase": self.phase, "round": self.round, "rounds": self.rounds, "category": self.category,
             "letter": self.letter, "holder": self.holder, "holder_name": self._name(self.holder),
             "words": [{"name": w["name"], "word": w["word"]} for w in self.words][-12:], "count": len(self.words)}
        if self.phase == "ready":
            v["ready_ms"] = max(0, int((self.ready_until - now) * 1000))
        if self.phase == "boom":
            v["loser"], v["loser_name"] = self.loser, self._name(self.loser)
            v["next_ms"] = max(0, int((self.boom_until - now) * 1000))
        return v

    def host_view(self, now: float) -> dict:
        v = self._view(now)
        if self.phase == "play":
            # nur fuer die LEDs (immer schneller pulsieren); der Bildschirm zeigt die Restzeit nicht
            v["fuse_elapsed_ms"] = int((now - self.started) * 1000)
            v["fuse_left_ms"] = max(0, int((self.boom_at - now) * 1000))
        return v

    def player_view(self, player_id: str, now: float) -> dict:
        v = self._view(now)
        v["me"] = player_id
        if self.phase == "boom":
            v["my_points"] = self.gained.get(player_id, 0)
        return v

    def points(self) -> dict[str, int]:
        return dict(self.total)
