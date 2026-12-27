"""Partyspiele 2: Bluff-Quiz, Undercover, Tabu.

Bluff-Quiz
  Kuriose Frage auf dem Bildschirm. Jeder schreibt am Handy eine glaubhafte falsche Antwort (Phase "write"),
  dann waehlen alle unter allen Luegen und der echten Antwort (Phase "vote"; die eigene Luege ist gesperrt).
  Richtig getippt: TRUTH_POINTS. Fuer jeden, der auf die eigene Luege hereinfaellt: FOOL_POINTS.
  Zu wenige Luegen: der Katalog steuert ein paar eigene bei ("vom Pi").

Undercover (Hinweise werden laut gesagt)
  Alle bekommen dasselbe geheime Wort, die Undercover ein aehnliches. Reihum sagt jeder laut ein Hinweiswort
  (Reihenfolge auf dem Bildschirm), dann stimmen alle am Handy ab, wer Undercover ist. Wer die meisten Stimmen
  hat, fliegt raus und seine Rolle wird gezeigt (Gleichstand: niemand). Die Buerger gewinnen, wenn alle
  Undercover raus sind; die Undercover, sobald sie nicht mehr in der Unterzahl sind.

Tabu
  Zwei Teams (zufaellig, vor dem Start neu mischbar). Reihum erklaert einer seinem Team Begriffe, ohne die
  verbotenen Woerter zu sagen; sein Team raet laut. Am Handy des Erklaerers: Begriff, verbotene Woerter,
  "Erraten" / "Weiter". Das andere Team sieht dieselbe Karte und drueckt "Tabu!", wenn ein verbotenes Wort
  faellt. Erraten +1, Tabu -1 fuer das erklaerende Team. Am Ende: TEAM_POINTS je Punkt fuer jedes Teammitglied.
"""
from __future__ import annotations

import json
import random
from pathlib import Path

from . import teams as teams_mod
from .draw import distance, norm
from .engine import Game, ranking
from .rooms import Room

DATA_DIR = Path(__file__).resolve().parent / "data"


def _load(name: str, key: str) -> list:
    with open(DATA_DIR / name, encoding="utf-8") as f:
        return json.load(f)[key]


def _choice(value, allowed: tuple, default):
    try:
        value = type(default)(value)
    except (TypeError, ValueError):
        return default
    return value if value in allowed else default


def _pick(pool: list, count: int, used: set, key, rng: random.Random) -> list:
    fresh = [x for x in pool if key(x) not in used]
    if len(fresh) < count:
        used.difference_update(key(x) for x in pool)
        fresh = list(pool)
    chosen = rng.sample(fresh, min(count, len(fresh)))
    used.update(key(x) for x in chosen)
    return chosen


def _connected(room: Room) -> list[str]:
    return [p.id for p in room.players.values() if p.connected]


def _name(room: Room, pid: str | None) -> str:
    p = room.players.get(pid) if pid else None
    return p.name if p else "?"


# --- Bluff-Quiz ---------------------------------------------------------------------------------------
BLUFF_ROUNDS = (5, 8, 12)
BLUFF_TIMES = (45, 60, 90)
BLUFF_VOTE_SECONDS = 40
BLUFF_REVEAL_SECONDS = 15
TRUTH_POINTS, FOOL_POINTS = 500, 250
MIN_OPTIONS = 4
MAX_LIE = 40
_ARTICLES = ("der ", "die ", "das ", "ein ", "eine ", "einen ", "dem ", "den ")
_bluff_used: set[str] = set()


def _core(text: str) -> str:
    t = " ".join((text or "").split()).casefold()
    for a in _ARTICLES:
        if t.startswith(a):
            t = t[len(a):]
    return norm(t)


def too_close(lie: str, truth: str) -> bool:
    """Ist die "Luege" in Wahrheit (fast) die richtige Antwort?"""
    a, b = _core(lie), _core(truth)
    if not a:
        return False
    return a == b or (len(b) >= 5 and distance(a, b) <= 1)


class BluffQuiz(Game):
    id = "bluff"
    title = "Bluff-Quiz"
    min_players = 2

    def __init__(self, room: Room, options: dict | None = None, now: float = 0.0,
                 questions: list[dict] | None = None, rng: random.Random | None = None):
        super().__init__(room, options)
        self.rng = rng or random.Random()
        opts = options or {}
        self.count = _choice(opts.get("rounds"), BLUFF_ROUNDS, 8)
        self.seconds = _choice(opts.get("seconds"), BLUFF_TIMES, 60)
        pool = questions if questions is not None else _load("bluff_de.json", "questions")
        self.rounds = _pick(pool, self.count, _bluff_used, lambda q: q["q"], self.rng)
        self.index = -1
        self.total: dict[str, int] = {}
        self.lies: dict[str, str] = {}
        self.options: list[dict] = []           # {"text", "truth", "authors": [...], "house": bool}
        self.votes: dict[str, int] = {}
        self.gained: dict[str, int] = {}
        self.phase = "write"
        self.deadline = 0.0
        self.reveal_until = 0.0
        self._start(now)

    @property
    def q(self) -> dict:
        return self.rounds[self.index]

    def _start(self, now: float) -> None:
        self.index += 1
        self.lies, self.options, self.votes, self.gained = {}, [], {}, {}
        self.phase = "write"
        self.deadline = now + self.seconds

    def _to_vote(self, now: float) -> None:
        opts: list[dict] = [{"text": self.q["a"], "truth": True, "authors": [], "house": False}]
        for pid, lie in self.lies.items():
            same = next((o for o in opts if not o["truth"] and _core(o["text"]) == _core(lie)), None)
            if same:
                same["authors"].append(pid)              # gleiche Luege: beide Autoren
            else:
                opts.append({"text": lie, "truth": False, "authors": [pid], "house": False})
        house = [x for x in self.q.get("alt", []) if not any(_core(o["text"]) == _core(x) for o in opts)]
        self.rng.shuffle(house)
        while len(opts) < MIN_OPTIONS and house:
            opts.append({"text": house.pop(), "truth": False, "authors": [], "house": True})
        self.rng.shuffle(opts)
        self.options = opts
        self.phase = "vote"
        self.deadline = now + BLUFF_VOTE_SECONDS

    def _voters(self) -> list[str]:
        return [pid for pid in _connected(self.room)]

    def _reveal(self, now: float) -> None:
        gained: dict[str, int] = {}
        for voter, i in self.votes.items():
            o = self.options[i]
            if o["truth"]:
                gained[voter] = gained.get(voter, 0) + TRUTH_POINTS
            else:
                for author in o["authors"]:
                    if author != voter:
                        gained[author] = gained.get(author, 0) + FOOL_POINTS
        for pid, pts in gained.items():
            self.total[pid] = self.total.get(pid, 0) + pts
        self.gained = gained
        self.phase = "reveal"
        self.reveal_until = now + BLUFF_REVEAL_SECONDS

    def _next(self, now: float) -> None:
        if self.index + 1 >= len(self.rounds):
            self.phase = "final"
            self.finished = True
        else:
            self._start(now)

    def on_player(self, player_id: str, msg: dict, now: float) -> bool:
        if player_id not in self.room.players:
            return False
        if self.phase == "write" and "lie" in msg:
            lie = " ".join(str(msg.get("lie") or "").split())[:MAX_LIE]
            if not lie:
                return False
            if too_close(lie, self.q["a"]):
                self.emit({"kind": "notice", "to": [player_id],
                           "text": "Das ist (fast) die richtige Antwort – denk dir etwas anderes aus!"})
                return False
            self.lies[player_id] = lie
            if all(pid in self.lies for pid in _connected(self.room)):
                self._to_vote(now)
            return True
        if self.phase == "vote" and "pick" in msg:
            i = msg.get("pick")
            if not isinstance(i, int) or not 0 <= i < len(self.options) or player_id in self.options[i]["authors"]:
                return False
            self.votes[player_id] = i
            if all(pid in self.votes for pid in self._voters()):
                self._reveal(now)
            return True
        return False

    def on_host(self, msg: dict, now: float) -> bool:
        if msg.get("cmd") != "next":
            return False
        if self.phase == "write":
            self._to_vote(now)
        elif self.phase == "vote":
            self._reveal(now)
        elif self.phase == "reveal":
            self._next(now)
        else:
            return False
        return True

    def tick(self, now: float) -> bool:
        if self.phase == "write" and now >= self.deadline:
            self._to_vote(now)
            return True
        if self.phase == "vote" and now >= self.deadline:
            self._reveal(now)
            return True
        if self.phase == "reveal" and now >= self.reveal_until:
            self._next(now)
            return True
        return False

    def _base(self, now: float) -> dict:
        v = {"phase": self.phase, "index": self.index + 1, "total": len(self.rounds), "question": self.q["q"]}
        players = sorted(self.room.players.values(), key=lambda p: p.joined_at)
        if self.phase in ("write", "vote"):
            v["remaining_ms"] = max(0, int((self.deadline - now) * 1000))
            v["duration_ms"] = (self.seconds if self.phase == "write" else BLUFF_VOTE_SECONDS) * 1000
            done = self.lies if self.phase == "write" else self.votes
            v["progress"] = [{"name": p.name, "done": p.id in done, "connected": p.connected} for p in players]
        if self.phase == "vote":
            v["options"] = [o["text"] for o in self.options]
        if self.phase == "reveal":
            v["options"] = [{"text": o["text"], "truth": o["truth"], "house": o["house"],
                             "authors": [_name(self.room, a) for a in o["authors"]],
                             "voters": [_name(self.room, pid) for pid, i in self.votes.items() if i == k]}
                            for k, o in enumerate(self.options)]
            v["round"] = sorted(({"name": _name(self.room, pid), "points": pts} for pid, pts in self.gained.items()),
                                key=lambda r: -r["points"])
            v["next_ms"] = max(0, int((self.reveal_until - now) * 1000))
        return v

    def host_view(self, now: float) -> dict:
        if self.phase == "final":
            return {"phase": "final", "ranking": ranking(self.room, self.total), "total": len(self.rounds)}
        return self._base(now)

    def player_view(self, player_id: str, now: float) -> dict:
        if self.phase == "final":
            return self.host_view(now)
        v = self._base(now)
        v["me"] = player_id
        if self.phase == "write":
            v["my_lie"] = self.lies.get(player_id)
        if self.phase == "vote":
            v["mine"] = [k for k, o in enumerate(self.options) if player_id in o["authors"]]
            v["my_pick"] = self.votes.get(player_id)
        if self.phase == "reveal":
            pick = self.votes.get(player_id)
            v["my_pick"] = pick
            v["my_right"] = pick is not None and self.options[pick]["truth"]
            v["my_points"] = self.gained.get(player_id, 0)
            v["truth"] = self.q["a"]
        return v

    def points(self) -> dict[str, int]:
        return dict(self.total)


# --- Undercover ----------------------------------------------------------------------------------------
UC_VOTE_SECONDS = 60
UC_REVEAL_SECONDS = 8
UC_CIVIL_WIN, UC_UNDERCOVER_WIN = 300, 500
UC_COUNTS = {1: "1 Undercover", 2: "2 Undercover (ab 7 Spielern)"}
_uc_used: set[str] = set()


class Undercover(Game):
    id = "undercover"
    title = "Undercover"
    min_players = 4

    def __init__(self, room: Room, options: dict | None = None, now: float = 0.0,
                 pairs: list[list[str]] | None = None, rng: random.Random | None = None):
        super().__init__(room, options)
        self.rng = rng or random.Random()
        players = _connected(room) or list(room.players)
        wanted = _choice((options or {}).get("undercover"), tuple(UC_COUNTS), 1)
        n_uc = 2 if wanted == 2 and len(players) >= 7 else 1
        pool = pairs if pairs is not None else _load("undercover_de.json", "pairs")
        pair = _pick(pool, 1, _uc_used, lambda p: p[0], self.rng)[0]
        civil, under = (pair[0], pair[1]) if self.rng.random() < 0.5 else (pair[1], pair[0])
        self.words = {"civil": civil, "undercover": under}
        self.players = list(players)
        self.undercover = set(self.rng.sample(self.players, n_uc))
        self.alive = list(self.players)
        self.rng.shuffle(self.alive)                    # Sprechreihenfolge
        self.round = 1
        self.votes: dict[str, str] = {}
        self.out: list[dict] = []                       # {"id","name","role","round"}
        self.last: dict | None = None
        self.winner: str | None = None
        self.total: dict[str, int] = {}
        self.phase = "hints"
        self.deadline = 0.0
        self.reveal_until = 0.0

    def role(self, pid: str) -> str:
        return "undercover" if pid in self.undercover else "civil"

    def _alive_connected(self) -> list[str]:
        return [pid for pid in self.alive if pid in self.room.players and self.room.players[pid].connected]

    def _start_vote(self, now: float) -> None:
        self.votes = {}
        self.phase = "vote"
        self.deadline = now + UC_VOTE_SECONDS

    def _resolve(self, now: float) -> None:
        counts: dict[str, int] = {}
        for target in self.votes.values():
            counts[target] = counts.get(target, 0) + 1
        top = max(counts.values(), default=0)
        tied = [pid for pid, n in counts.items() if n == top and top > 0]
        if len(tied) == 1:
            pid = tied[0]
            self.alive.remove(pid)
            entry = {"id": pid, "name": _name(self.room, pid), "role": self.role(pid), "round": self.round,
                     "votes": top}
            self.out.append(entry)
            self.last = {"out": entry, "tie": False}
        else:
            self.last = {"out": None, "tie": bool(tied), "names": [_name(self.room, p) for p in tied]}
        self.last["counts"] = sorted(({"name": _name(self.room, p), "votes": n} for p, n in counts.items()),
                                     key=lambda r: -r["votes"])
        uc_left = sum(1 for pid in self.alive if pid in self.undercover)
        civil_left = len(self.alive) - uc_left
        if uc_left == 0:
            self.winner = "civil"
        elif uc_left >= civil_left:
            self.winner = "undercover"
        self.phase = "reveal"
        self.reveal_until = now + UC_REVEAL_SECONDS

    def _after_reveal(self) -> None:
        if self.winner:
            for pid in self.players:
                if self.role(pid) == self.winner:
                    self.total[pid] = UC_CIVIL_WIN if self.winner == "civil" else UC_UNDERCOVER_WIN
            self.phase = "final"
            self.finished = True
            return
        self.round += 1
        self.phase = "hints"

    def on_host(self, msg: dict, now: float) -> bool:
        cmd = msg.get("cmd")
        if cmd == "vote" and self.phase == "hints":
            self._start_vote(now)
            return True
        if cmd == "next" and self.phase == "vote":
            self._resolve(now)
            return True
        if cmd == "next" and self.phase == "reveal":
            self._after_reveal()
            return True
        return False

    def on_player(self, player_id: str, msg: dict, now: float) -> bool:
        if self.phase != "vote" or "vote" not in msg or player_id not in self.alive:
            return False
        target = msg.get("vote")
        if target == player_id or target not in self.alive:
            return False
        self.votes[player_id] = target
        if all(pid in self.votes for pid in self._alive_connected()):
            self._resolve(now)
        return True

    def tick(self, now: float) -> bool:
        if self.phase == "vote" and now >= self.deadline:
            self._resolve(now)
            return True
        if self.phase == "reveal" and now >= self.reveal_until:
            self._after_reveal()
            return True
        return False

    def _base(self, now: float) -> dict:
        v = {"phase": self.phase, "round": self.round,
             "order": [{"id": pid, "name": _name(self.room, pid),
                        "connected": pid in self.room.players and self.room.players[pid].connected,
                        "voted": pid in self.votes} for pid in self.alive],
             "out": [{k: e[k] for k in ("name", "role", "round")} for e in self.out],
             "undercover_count": len(self.undercover)}
        if self.phase == "vote":
            v["remaining_ms"] = max(0, int((self.deadline - now) * 1000))
            v["duration_ms"] = UC_VOTE_SECONDS * 1000
            v["answered"], v["expected"] = len(self.votes), len(self._alive_connected())
        if self.phase == "reveal":
            last = dict(self.last or {})
            if last.get("out"):
                last["out"] = {k: last["out"][k] for k in ("name", "role", "votes")}
            v["last"] = last
            v["winner"] = self.winner
            v["next_ms"] = max(0, int((self.reveal_until - now) * 1000))
        return v

    def _final(self) -> dict:
        return {"phase": "final", "winner": self.winner, "words": self.words,
                "undercover": [_name(self.room, p) for p in self.players if p in self.undercover],
                "out": [{k: e[k] for k in ("name", "role", "round")} for e in self.out],
                "ranking": ranking(self.room, self.total)}

    def host_view(self, now: float) -> dict:
        return self._final() if self.phase == "final" else self._base(now)

    def player_view(self, player_id: str, now: float) -> dict:
        if self.phase == "final":
            v = self._final()
            v["me"] = player_id
            v["my_role"] = self.role(player_id) if player_id in self.players else None
            return v
        v = self._base(now)
        v["me"] = player_id
        v["playing"] = player_id in self.players
        if player_id in self.players:
            # Die eigene Rolle kennt keiner – nur das eigene Wort
            v["word"] = self.words[self.role(player_id)]
            v["alive"] = player_id in self.alive
        if self.phase == "vote":
            v["my_vote"] = self.votes.get(player_id)
        return v

    def points(self) -> dict[str, int]:
        return dict(self.total)


# --- Tabu ------------------------------------------------------------------------------------------------
TABU_TIMES = (60, 90, 120)
TABU_ROUNDS = {1: "Jeder 1×", 2: "Jeder 2×"}
TEAM_POINTS = 100
_tabu_used: set[str] = set()


class Tabu(Game):
    id = "tabu"
    title = "Tabu"
    min_players = 4

    def __init__(self, room: Room, options: dict | None = None, now: float = 0.0,
                 cards: list[dict] | None = None, rng: random.Random | None = None):
        super().__init__(room, options)
        self.rng = rng or random.Random()
        opts = options or {}
        self.seconds = _choice(opts.get("seconds"), TABU_TIMES, 90)
        self.per_player = _choice(opts.get("rounds"), tuple(TABU_ROUNDS), 1)
        self.pool = list(cards if cards is not None else _load("tabu_de.json", "cards"))
        self.teams = teams_mod.split(_connected(room) or list(room.players), self.rng)
        self.score = [0, 0]
        self.turns: list[tuple[int, str]] = []
        self.turn_index = -1
        self.card: dict | None = None
        self.log: list[dict] = []                 # Karten dieses Zugs: {"w", "result"}
        self.history: list[dict] = []             # Zusammenfassung je Zug
        self.phase = "teams"
        self.deadline = 0.0

    # --- Teams und Reihenfolge ------------------------------------------------------------------
    def _plan(self) -> None:
        a, b = (list(t) for t in self.teams)
        order: list[tuple[int, str]] = []
        for _ in range(self.per_player):
            n = max(len(a), len(b))
            for i in range(n):
                if a:
                    order.append((0, a[i % len(a)]))
                if b:
                    order.append((1, b[i % len(b)]))
        self.turns = order

    def _draw(self) -> None:
        fresh = [c for c in self.pool if c["w"] not in _tabu_used]
        if not fresh:
            _tabu_used.difference_update(c["w"] for c in self.pool)
            fresh = list(self.pool)
        self.card = self.rng.choice(fresh)
        _tabu_used.add(self.card["w"])

    def _next_turn(self) -> None:
        while True:
            self.turn_index += 1
            if self.turn_index >= len(self.turns):
                self.phase = "final"
                self.finished = True
                self.card = None
                return
            team, pid = self.turns[self.turn_index]
            p = self.room.players.get(pid)
            if p and p.connected:                    # wer nicht da ist, wird uebersprungen
                break
        self.log = []
        self.card = None
        self.phase = "ready"

    def explainer(self) -> tuple[int, str] | None:
        if 0 <= self.turn_index < len(self.turns):
            return self.turns[self.turn_index]
        return None

    def _start_turn(self, now: float) -> None:
        self._draw()
        self.phase = "play"
        self.deadline = now + self.seconds

    def _card_result(self, result: str) -> None:
        team = self.explainer()[0]
        self.log.append({"w": self.card["w"], "result": result})
        if result == "right":
            self.score[team] += 1
        elif result == "tabu":
            self.score[team] -= 1
        self._draw()

    def _end_turn(self) -> None:
        team, pid = self.explainer()
        self.history.append({"team": team, "name": _name(self.room, pid),
                             "right": sum(1 for x in self.log if x["result"] == "right"),
                             "tabu": sum(1 for x in self.log if x["result"] == "tabu"),
                             "skip": sum(1 for x in self.log if x["result"] == "skip")})
        self.card = None
        self.phase = "summary"

    # --- Ereignisse ---------------------------------------------------------------------------------
    def on_host(self, msg: dict, now: float) -> bool:
        cmd = msg.get("cmd")
        if cmd == "shuffle" and self.phase == "teams":
            self.teams = teams_mod.split(_connected(self.room) or list(self.room.players), self.rng)
            return True
        if cmd == "start" and self.phase == "teams" and all(self.teams):
            self._plan()
            self._next_turn()
            return True
        if cmd == "go" and self.phase == "ready":
            self._start_turn(now)
            return True
        if cmd == "next" and self.phase == "summary":
            self._next_turn()
            return True
        if cmd == "skip_turn" and self.phase in ("ready", "play"):
            if self.phase == "play":
                self._end_turn()
            else:
                self._next_turn()
            return True
        return False

    def on_player(self, player_id: str, msg: dict, now: float) -> bool:
        ex = self.explainer()
        if self.phase == "ready" and msg.get("go") and ex and ex[1] == player_id:
            self._start_turn(now)
            return True
        if self.phase != "play" or not ex:
            return False
        team, explainer = ex
        if player_id == explainer and msg.get("card") in ("right", "skip"):
            self._card_result(msg["card"])
            return True
        if msg.get("card") == "tabu" and teams_mod.team_of(self.teams, player_id) == 1 - team:
            if msg.get("w") and msg.get("w") != self.card["w"]:
                return False                       # Tabu fuer eine schon erledigte Karte
            self._card_result("tabu")
            return True
        return False

    def tick(self, now: float) -> bool:
        if self.phase == "play" and now >= self.deadline:
            self._end_turn()
            return True
        return False

    # --- Ansichten -----------------------------------------------------------------------------------
    def _teams_view(self) -> list[dict]:
        return [{"name": teams_mod.TEAM_NAMES[i], "score": self.score[i],
                 "members": [{"id": pid, "name": _name(self.room, pid)} for pid in members]}
                for i, members in enumerate(self.teams)]

    def _base(self, now: float) -> dict:
        v = {"phase": self.phase, "teams": self._teams_view(), "turn": self.turn_index + 1,
             "turns": len(self.turns), "history": self.history[-6:]}
        ex = self.explainer()
        if ex and self.phase in ("ready", "play", "summary"):
            v["team"], v["explainer"], v["explainer_name"] = ex[0], ex[1], _name(self.room, ex[1])
        if self.phase == "play":
            v["remaining_ms"] = max(0, int((self.deadline - now) * 1000))
            v["duration_ms"] = self.seconds * 1000
        if self.phase in ("play", "summary"):
            # erledigte Karten zeigen (die aktuelle Karte sieht der Bildschirm nicht: das Team schaut hin)
            v["log"] = list(self.log)
        return v

    def _final(self) -> dict:
        a, b = self.score
        winner = 0 if a > b else 1 if b > a else None
        return {"phase": "final", "teams": self._teams_view(), "winner": winner,
                "ranking": ranking(self.room, self.points()), "history": self.history}

    def host_view(self, now: float) -> dict:
        return self._final() if self.phase == "final" else self._base(now)

    def player_view(self, player_id: str, now: float) -> dict:
        v = self._final() if self.phase == "final" else self._base(now)
        v["me"] = player_id
        v["my_team"] = teams_mod.team_of(self.teams, player_id)
        if self.phase == "play" and self.card:
            ex = self.explainer()
            role = "explainer" if ex[1] == player_id else (
                "guesser" if v["my_team"] == ex[0] else ("watcher" if v["my_team"] is not None else "spectator"))
            v["role"] = role
            if role in ("explainer", "watcher"):
                v["card"] = self.card
        return v

    def points(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for i, members in enumerate(self.teams):
            for pid in members:
                out[pid] = max(0, self.score[i]) * TEAM_POINTS
        return out
