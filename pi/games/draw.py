"""Montagsmaler: einer malt am Handy, das Bild erscheint live auf dem Pi-Bildschirm, die anderen raten.

Ablauf je Zug: Wort waehlen (3 Vorschlaege, CHOOSE_SECONDS, sonst zufaellig) -> Malen (Countdown; endet frueher,
wenn alle geraten haben) -> Aufloesung (REVEAL_SECONDS oder "Weiter") -> naechster Maler ... -> Endstand.

Raten: Gross/Klein, Umlaute und ein Tippfehler (ab 5 Buchstaben) werden verziehen; knapp daneben bekommt nur
der Ratende einen Hinweis. Punkte: Rater 100 + bis zu 300 fuers Tempo, Maler 50 je richtigem Rater.
Striche gehen als Live-Ereignisse an Bildschirm und Handys (nicht im ganzen Stand); wer neu verbindet,
bekommt alle Striche im Stand mit.
"""
from __future__ import annotations

import json
import random
from pathlib import Path

from .engine import Game
from .rooms import Room

DATA = Path(__file__).resolve().parent / "data" / "montagsmaler_de.json"
TIMES = (60, 90, 120)
TURNS = {1: "Jeder 1×", 2: "Jeder 2×"}
CHOOSE_SECONDS = 15
REVEAL_SECONDS = 7
COLORS = 8                 # Farbindex 0..7 (Palette in den Oberflaechen)
WIDTHS = 3
MAX_POINTS = 24000         # Koordinaten je Bild (begrenzt Speicher und Datenmenge)
GUESS_BASE, GUESS_SPEED, DRAWER_PER_GUESS = 100, 300, 50


def load_words(path: Path = DATA) -> list[str]:
    with open(path, encoding="utf-8") as f:
        return json.load(f)["words"]


def norm(text: str) -> str:
    t = (text or "").casefold().strip()
    for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        t = t.replace(a, b)
    return "".join(ch for ch in t if ch.isalnum())


def distance(a: str, b: str) -> int:
    """Levenshtein-Abstand (kurze Woerter, einfache Tabelle)."""
    if a == b:
        return 0
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def judge(guess: str, word: str) -> str:
    """"right", "close" oder "wrong"."""
    g, w = norm(guess), norm(word)
    if not g:
        return "wrong"
    d = distance(g, w)
    if d == 0 or (len(w) >= 5 and d == 1):
        return "right"
    if d <= 2 and len(w) >= 4:
        return "close"
    return "wrong"


class Montagsmaler(Game):
    id = "draw"
    title = "Montagsmaler"
    min_players = 2

    def __init__(self, room: Room, options: dict | None = None, now: float = 0.0,
                 words: list[str] | None = None, rng: random.Random | None = None):
        super().__init__(room, options)
        self.rng = rng or random.Random()
        opts = options or {}
        secs = int(opts.get("seconds", 90)) if str(opts.get("seconds", "")).isdigit() else 90
        self.seconds = secs if secs in TIMES else 90
        turns = int(opts.get("turns", 1)) if str(opts.get("turns", "")).isdigit() else 1
        self.turns = turns if turns in TURNS else 1
        pool = list(words if words is not None else load_words())
        self.rng.shuffle(pool)
        self.pool = pool
        players = sorted((p for p in room.players.values() if p.connected), key=lambda p: p.joined_at)
        self.order = [p.id for p in players] * self.turns
        self.turn = -1
        self.total: dict[str, int] = {}
        self._next_turn(now)

    # --- Ablauf -------------------------------------------------------------------------------
    def _take_words(self, n: int) -> list[str]:
        if len(self.pool) < n:
            self.pool += load_words() if not self.pool else list(self.pool)
            self.rng.shuffle(self.pool)
        out, self.pool = self.pool[:n], self.pool[n:]
        return out

    def _next_turn(self, now: float) -> None:
        while True:
            self.turn += 1
            if self.turn >= len(self.order):
                self.phase = "final"
                self.finished = True
                return
            pid = self.order[self.turn]
            p = self.room.players.get(pid)
            if p and p.connected:              # wer weg ist, wird uebersprungen
                break
        self.drawer = self.order[self.turn]
        self.choices = self._take_words(3)
        self.word = ""
        self.phase = "choose"
        self.deadline = now + CHOOSE_SECONDS
        self.strokes: list[dict] = []
        self.point_count = 0
        self.guessed: dict[str, int] = {}      # Spieler -> Punkte dieses Zugs
        self.drawer_points = 0
        self.reveal_until = 0.0
        self._hints_sent = 0

    def _start_draw(self, word: str, now: float) -> None:
        self.word = word
        self.phase = "draw"
        self.started = now
        self.deadline = now + self.seconds
        self.emit({"kind": "clear"})

    def _guessers(self) -> set[str]:
        return {p.id for p in self.room.players.values() if p.connected and p.id != self.drawer}

    def _reveal(self, now: float) -> None:
        self.phase = "reveal"
        self.reveal_until = now + REVEAL_SECONDS
        if self.drawer_points:
            self.total[self.drawer] = self.total.get(self.drawer, 0) + self.drawer_points

    def tick(self, now: float) -> bool:
        if self.phase == "choose" and now >= self.deadline:
            self._start_draw(self.rng.choice(self.choices), now)
            return True
        if self.phase == "draw":
            if now >= self.deadline or (self._guessers() and self._guessers() <= set(self.guessed)):
                self._reveal(now)
                return True
            # Buchstaben-Hinweise bei der Haelfte und bei drei Vierteln der Zeit
            frac = (now - self.started) / self.seconds
            hints = 2 if frac >= 0.75 else 1 if frac >= 0.5 else 0
            if hints != self._hints_sent:
                self._hints_sent = hints
                return True
        if self.phase == "reveal" and now >= self.reveal_until:
            self._next_turn(now)
            return True
        return False

    def on_host(self, msg: dict, now: float) -> bool:
        if msg.get("cmd") == "next":
            if self.phase == "draw":
                self._reveal(now)
                return True
            if self.phase == "reveal":
                self._next_turn(now)
                return True
            if self.phase == "choose":
                self._start_draw(self.rng.choice(self.choices), now)
                return True
        return False

    def on_player(self, player_id: str, msg: dict, now: float) -> bool:
        if player_id == self.drawer:
            return self._drawer_action(msg, now)
        if self.phase == "draw" and "guess" in msg and player_id not in self.guessed and now <= self.deadline:
            text = str(msg.get("guess") or "")[:40]
            verdict = judge(text, self.word)
            name = self.room.players[player_id].name if player_id in self.room.players else "?"
            if verdict == "right":
                left = max(0.0, min(1.0, 1 - (now - self.started) / self.seconds))
                pts = GUESS_BASE + round(GUESS_SPEED * left)
                self.guessed[player_id] = pts
                self.total[player_id] = self.total.get(player_id, 0) + pts
                self.drawer_points += DRAWER_PER_GUESS
                self.emit({"kind": "feed", "name": name, "right": True})
                return True
            if verdict == "close":
                # knapp daneben: nur der Ratende sieht es (sonst verriete der Tipp das Wort)
                self.emit({"kind": "close", "text": text.strip(), "to": [player_id]})
            elif text.strip():
                self.emit({"kind": "feed", "name": name, "text": text.strip()})
        return False

    def _drawer_action(self, msg: dict, now: float) -> bool:
        if self.phase == "choose" and isinstance(msg.get("choose"), int):
            i = msg["choose"]
            if 0 <= i < len(self.choices):
                self._start_draw(self.choices[i], now)
                return True
            return False
        if self.phase != "draw":
            return False
        if msg.get("clear"):
            self.strokes, self.point_count = [], 0
            self.emit({"kind": "clear"})
        elif msg.get("undo") and self.strokes:
            gone = self.strokes.pop()
            self.point_count -= len(gone["p"])
            self.emit({"kind": "undo"})
        elif isinstance(msg.get("stroke"), dict):
            s = msg["stroke"]
            pts = s.get("p")
            if not isinstance(pts, list) or len(pts) % 2 or not pts:
                return False
            pts = [max(0, min(1000, int(v))) for v in pts[:400] if isinstance(v, (int, float))]
            if len(pts) % 2 or self.point_count + len(pts) > MAX_POINTS:
                return False
            sid = s.get("id") if isinstance(s.get("id"), int) else 0
            last = self.strokes[-1] if self.strokes else None
            if last is not None and last["id"] == sid:
                last["p"].extend(pts)
                start = False
            else:
                c = s.get("c") if isinstance(s.get("c"), int) and 0 <= s.get("c") < COLORS else 0
                w = s.get("w") if isinstance(s.get("w"), int) and 0 <= s.get("w") < WIDTHS else 1
                self.strokes.append({"id": sid, "c": c, "w": w, "p": list(pts)})
                start = True
            self.point_count += len(pts)
            e = {"kind": "stroke", "id": sid, "p": pts, "start": start}
            if start:
                e.update({"c": self.strokes[-1]["c"], "w": self.strokes[-1]["w"]})
            self.emit(e)
        return False                       # Striche aendern den Stand nicht (nur Ereignisse)

    # --- Ansichten ----------------------------------------------------------------------------
    def _name(self, pid: str | None) -> str:
        p = self.room.players.get(pid) if pid else None
        return p.name if p else "?"

    def _hint(self) -> str:
        hints = self._hints_sent
        letters = [i for i, ch in enumerate(self.word) if ch.isalpha()]
        show = set()
        if hints and letters:
            rng = random.Random(self.word)       # immer dieselben Buchstaben fuer dieses Wort
            show = set(rng.sample(letters, min(hints, max(0, len(letters) - 2))))
        return " ".join(ch if (i in show or not ch.isalpha()) else "_" for i, ch in enumerate(self.word))

    def _ranking(self) -> list[dict]:
        rows = [{"id": pid, "name": p.name, "points": self.total.get(pid, 0)} for pid, p in self.room.players.items()]
        rows.sort(key=lambda r: (-r["points"], r["name"].casefold()))
        place, prev = 0, None
        for i, r in enumerate(rows):
            if r["points"] != prev:
                place, prev = i + 1, r["points"]
            r["place"] = place
        return rows

    def _base(self, now: float) -> dict:
        if self.phase == "final":
            return {"phase": "final", "ranking": self._ranking()}
        v = {"phase": self.phase, "turn": self.turn + 1, "turns": len(self.order), "drawer": self.drawer,
             "drawer_name": self._name(self.drawer),
             "guessed": [self._name(pid) for pid in self.guessed], "guessers": len(self._guessers())}
        if self.phase in ("choose", "draw"):
            v["remaining_ms"] = max(0, int((self.deadline - now) * 1000))
            v["duration_ms"] = (CHOOSE_SECONDS if self.phase == "choose" else self.seconds) * 1000
        if self.phase == "draw":
            v["hint"] = self._hint()
            v["strokes"] = self.strokes
        if self.phase == "reveal":
            v.update({"word": self.word, "strokes": self.strokes, "reveal_ms": max(0, int((self.reveal_until - now) * 1000)),
                      "round": [{"name": self._name(pid), "points": pts} for pid, pts in self.guessed.items()],
                      "drawer_points": self.drawer_points, "ranking": self._ranking()[:5]})
        return v

    def host_view(self, now: float) -> dict:
        return self._base(now)

    def player_view(self, player_id: str, now: float) -> dict:
        v = self._base(now)
        if self.phase == "final":
            me = next((r for r in v["ranking"] if r["id"] == player_id), None)
            v["me"] = me
            return v
        v["is_drawer"] = player_id == self.drawer
        if v["is_drawer"]:
            if self.phase == "choose":
                v["choices"] = self.choices
            if self.phase == "draw":
                v["word"] = self.word
        v["my_points"] = self.guessed.get(player_id)
        v["total"] = self.total.get(player_id, 0)
        return v

    def points(self) -> dict[str, int]:
        return dict(self.total)
