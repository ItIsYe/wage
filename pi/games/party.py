"""Partyspiele: Wer wuerde eher ...? und Reaktions-Buzzer.

Wer wuerde eher ...?
  Frage auf dem Bildschirm, jeder stimmt am Handy fuer einen Mitspieler (auch fuer sich selbst). Endet frueher,
  wenn alle abgestimmt haben. Aufloesung als Balken. Wer mit der Mehrheit stimmt (bei Gleichstand: fuer einen
  der Meistgenannten), bekommt MAJORITY_POINTS. Am Ende: Endstand und wer am haeufigsten genannt wurde.

Reaktions-Buzzer
  "Achtung" (LEDs rot), nach 2-6 s zufaellig das Startsignal: Bildschirm, LEDs und Handys werden gruen. Wer
  zuerst drueckt, gewinnt die Runde. Wer vorher drueckt, hat einen Fehlstart (Abzug). Gemessen wird beim Pi:
  Ankunft des Drucks minus Startsignal minus halbe Laufzeit des WLANs zu diesem Handy (per Ping gemessen),
  damit ein langsameres Handy keinen Nachteil hat.
"""
from __future__ import annotations

import json
import random
from pathlib import Path

from .engine import Game, ranking
from .rooms import Room

DATA_WWE = Path(__file__).resolve().parent / "data" / "werwuerde_de.json"

# --- Wer wuerde eher ...? -------------------------------------------------------------------------------
WWE_ROUNDS = (5, 10, 15)
WWE_TIMES = (15, 20, 30)
WWE_REVEAL_SECONDS = 10
MAJORITY_POINTS = 100

_wwe_used: set[str] = set()


def load_wwe(path: Path = DATA_WWE) -> list[str]:
    with open(path, encoding="utf-8") as f:
        return json.load(f)["questions"]


def _pick(pool: list[str], count: int, used: set[str], rng: random.Random) -> list[str]:
    fresh = [q for q in pool if q not in used]
    if len(fresh) < count:
        used.difference_update(pool)
        fresh = list(pool)
    chosen = rng.sample(fresh, min(count, len(fresh)))
    used.update(chosen)
    return chosen


def _choice(value, allowed: tuple, default):
    try:
        value = type(default)(value)
    except (TypeError, ValueError):
        return default
    return value if value in allowed else default


class WhoWouldRather(Game):
    id = "wwe"
    title = "Wer würde eher …?"
    min_players = 3

    def __init__(self, room: Room, options: dict | None = None, now: float = 0.0,
                 questions: list[str] | None = None, rng: random.Random | None = None):
        super().__init__(room, options)
        self.rng = rng or random.Random()
        opts = options or {}
        self.count = _choice(opts.get("rounds"), WWE_ROUNDS, 10)
        self.seconds = _choice(opts.get("seconds"), WWE_TIMES, 20)
        self.rounds = _pick(questions if questions is not None else load_wwe(), self.count, _wwe_used, self.rng)
        self.index = -1
        self.total: dict[str, int] = {}
        self.received: dict[str, int] = {}      # wie oft jemand genannt wurde (ganzes Spiel)
        self.votes: dict[str, str] = {}
        self.result: dict | None = None
        self.phase = "question"
        self.deadline = 0.0
        self.reveal_until = 0.0
        self._start(now)

    def _connected(self) -> list[str]:
        return [p.id for p in self.room.players.values() if p.connected]

    def _start(self, now: float) -> None:
        self.index += 1
        self.votes = {}
        self.result = None
        self.phase = "question"
        self.deadline = now + self.seconds

    def _reveal(self, now: float) -> None:
        counts: dict[str, int] = {}
        for target in self.votes.values():
            counts[target] = counts.get(target, 0) + 1
            self.received[target] = self.received.get(target, 0) + 1
        top = max(counts.values(), default=0)
        winners = {pid for pid, n in counts.items() if n == top and top > 0}
        gained = {}
        for voter, target in self.votes.items():
            if target in winners:
                gained[voter] = MAJORITY_POINTS
                self.total[voter] = self.total.get(voter, 0) + MAJORITY_POINTS
        rows = [{"id": pid, "name": p.name, "votes": counts.get(pid, 0)} for pid, p in self.room.players.items()]
        rows.sort(key=lambda r: (-r["votes"], r["name"].casefold()))
        self.result = {"rows": rows, "top": [r["name"] for r in rows if r["id"] in winners], "top_votes": top,
                       "gained": gained, "votes": dict(self.votes)}
        self.phase = "reveal"
        self.reveal_until = now + WWE_REVEAL_SECONDS

    def _next(self, now: float) -> None:
        if self.index + 1 >= len(self.rounds):
            self.phase = "final"
            self.finished = True
        else:
            self._start(now)

    def on_player(self, player_id: str, msg: dict, now: float) -> bool:
        if self.phase != "question" or "vote" not in msg or player_id not in self.room.players:
            return False
        target = msg.get("vote")
        if target not in self.room.players:
            return False
        self.votes[player_id] = target
        if all(pid in self.votes for pid in self._connected()):
            self._reveal(now)
        return True

    def on_host(self, msg: dict, now: float) -> bool:
        if msg.get("cmd") != "next":
            return False
        if self.phase == "question":
            self._reveal(now)
            return True
        if self.phase == "reveal":
            self._next(now)
            return True
        return False

    def tick(self, now: float) -> bool:
        if self.phase == "question" and now >= self.deadline:
            self._reveal(now)
            return True
        if self.phase == "reveal" and now >= self.reveal_until:
            self._next(now)
            return True
        return False

    def _final(self) -> dict:
        most = max(self.received.values(), default=0)
        named = [self.room.players[pid].name for pid, n in self.received.items()
                 if n == most and most > 0 and pid in self.room.players]
        return {"phase": "final", "ranking": ranking(self.room, self.total), "most_named": sorted(named),
                "most_votes": most, "total": len(self.rounds)}

    def _base(self, now: float) -> dict:
        v = {"phase": self.phase, "index": self.index + 1, "total": len(self.rounds),
             "question": self.rounds[self.index],
             "players": [{"id": p.id, "name": p.name, "connected": p.connected, "voted": p.id in self.votes}
                         for p in sorted(self.room.players.values(), key=lambda x: x.joined_at)],
             "answered": len(self.votes), "expected": len(self._connected())}
        if self.phase == "question":
            v["remaining_ms"] = max(0, int((self.deadline - now) * 1000))
            v["duration_ms"] = self.seconds * 1000
        else:
            v["result"] = {k: self.result[k] for k in ("rows", "top", "top_votes")}
            v["next_ms"] = max(0, int((self.reveal_until - now) * 1000))
        return v

    def host_view(self, now: float) -> dict:
        return self._final() if self.phase == "final" else self._base(now)

    def player_view(self, player_id: str, now: float) -> dict:
        if self.phase == "final":
            return self._final()
        v = self._base(now)
        v["me"] = player_id
        v["my_vote"] = self.votes.get(player_id) if self.phase == "question" else (self.result or {}).get("votes", {}).get(player_id)
        if self.phase == "reveal":
            v["my_points"] = self.result["gained"].get(player_id, 0)
        return v

    def points(self) -> dict[str, int]:
        return dict(self.total)


# --- Reaktions-Buzzer ------------------------------------------------------------------------------------
BUZZ_ROUNDS = (5, 10, 15)
ARM_MIN, ARM_MAX = 2.0, 6.0         # Wartezeit bis zum Startsignal (zufaellig)
WINDOW_SECONDS = 3.0                # so lange nach dem Startsignal darf gedrueckt werden
BUZZ_RESULT_SECONDS = 6
PLACE_POINTS = (300, 200, 150, 100, 50)
FALSE_START = -100
PING_EVERY = 1.0                    # Laufzeit zu den Handys messen, solange "Achtung" ist
MAX_RTT = 1.0


class Buzzer(Game):
    id = "buzzer"
    title = "Reaktions-Buzzer"
    min_players = 1

    def __init__(self, room: Room, options: dict | None = None, now: float = 0.0, rng: random.Random | None = None):
        super().__init__(room, options)
        self.rng = rng or random.Random()
        self.rounds = _choice((options or {}).get("rounds"), BUZZ_ROUNDS, 10)
        self.round = 0
        self.total: dict[str, int] = {}
        self.rtt: dict[str, list[float]] = {}
        self.history: list[dict] = []       # schnellste Zeit je Runde
        self.phase = "armed"
        self.go_at = 0.0
        self.go_time = 0.0
        self.window_until = 0.0
        self.result_until = 0.0
        self.next_ping = 0.0
        self.expected: list[str] = []
        self.presses: dict[str, float] = {}
        self.false: list[str] = []
        self.results: list[dict] = []
        self._arm(now)

    def _connected(self) -> list[str]:
        return [p.id for p in self.room.players.values() if p.connected]

    def _arm(self, now: float) -> None:
        self.round += 1
        self.phase = "armed"
        self.go_at = now + self.rng.uniform(ARM_MIN, ARM_MAX)
        self.presses = {}
        self.false = []
        self.results = []
        self.expected = self._connected()
        self.next_ping = now
        self._ping(now)

    def _ping(self, now: float) -> None:
        if self.expected:
            self.emit({"kind": "ping", "t": round(now, 4), "to": list(self.expected)})
        self.next_ping = now + PING_EVERY

    def latency(self, pid: str) -> float:
        samples = self.rtt.get(pid) or []
        return min(samples) / 2 if samples else 0.0

    def _done(self) -> bool:
        return all(pid in self.presses or pid in self.false or not self.room.players.get(pid)
                   or not self.room.players[pid].connected for pid in self.expected)

    def _score(self, now: float) -> None:
        order = sorted(self.presses.items(), key=lambda kv: kv[1])
        self.results = []
        for i, (pid, reaction) in enumerate(order):
            pts = PLACE_POINTS[i] if i < len(PLACE_POINTS) else 0
            self.total[pid] = self.total.get(pid, 0) + pts
            self.results.append({"id": pid, "name": self._name(pid), "ms": int(round(reaction * 1000)),
                                 "place": i + 1, "points": pts})
        for pid in self.false:
            self.total[pid] = max(0, self.total.get(pid, 0) + FALSE_START)
            self.results.append({"id": pid, "name": self._name(pid), "ms": None, "place": None,
                                 "points": FALSE_START, "false": True})
        if order:
            self.history.append({"round": self.round, "name": self._name(order[0][0]),
                                 "ms": int(round(order[0][1] * 1000))})
        self.phase = "result"
        self.result_until = now + BUZZ_RESULT_SECONDS

    def _next(self, now: float) -> None:
        if self.round >= self.rounds:
            self.phase = "final"
            self.finished = True
        else:
            self._arm(now)

    def _name(self, pid: str) -> str:
        p = self.room.players.get(pid)
        return p.name if p else "?"

    def wake_at(self) -> float | None:
        return self.go_at if self.phase == "armed" else None

    def tick(self, now: float) -> bool:
        if self.phase == "armed":
            if now >= self.go_at:
                self.phase = "go"
                self.go_time = now
                self.window_until = now + WINDOW_SECONDS
                return True
            if now >= self.next_ping:
                self._ping(now)
            return False
        if self.phase == "go" and (now >= self.window_until or self._done()):
            self._score(now)
            return True
        if self.phase == "result" and now >= self.result_until:
            self._next(now)
            return True
        return False

    def on_player(self, player_id: str, msg: dict, now: float) -> bool:
        if "pong" in msg:
            try:
                sample = now - float(msg["pong"])
            except (TypeError, ValueError):
                return False
            if 0 <= sample <= MAX_RTT:
                self.rtt[player_id] = (self.rtt.get(player_id, []) + [sample])[-6:]
            return False
        if not msg.get("buzz") or player_id not in self.room.players:
            return False
        if player_id in self.presses or player_id in self.false:
            return False
        if self.phase == "armed":
            self.false.append(player_id)
            if player_id not in self.expected:
                self.expected.append(player_id)
            return True
        if self.phase == "go":
            if player_id not in self.expected:
                self.expected.append(player_id)
            self.presses[player_id] = max(0.0, now - self.go_time - self.latency(player_id))
            if self._done():
                self._score(now)
            return True
        return False

    def on_host(self, msg: dict, now: float) -> bool:
        if msg.get("cmd") != "next":
            return False
        if self.phase == "go":
            self._score(now)
            return True
        if self.phase == "result":
            self._next(now)
            return True
        return False

    def _view(self, now: float) -> dict:
        if self.phase == "final":
            best = min(self.history, key=lambda h: h["ms"]) if self.history else None
            return {"phase": "final", "ranking": ranking(self.room, self.total), "best": best, "rounds": self.rounds}
        v = {"phase": self.phase, "round": self.round, "rounds": self.rounds,
             "false_starts": [self._name(pid) for pid in self.false],
             "pressed": len(self.presses), "expected": len(self.expected)}
        if self.phase == "result":
            v["results"] = self.results
            v["next_ms"] = max(0, int((self.result_until - now) * 1000))
        return v

    def host_view(self, now: float) -> dict:
        v = self._view(now)
        # nur fuer die LEDs (Startsignal zur selben Zeit wie der Bildschirm); die Handys bekommen das nicht
        if self.phase == "armed":
            v["go_in_ms"] = max(0, int((self.go_at - now) * 1000))
        elif self.phase == "go":
            v["go_since_ms"] = max(0, int((now - self.go_time) * 1000))
        return v

    def player_view(self, player_id: str, now: float) -> dict:
        v = self._view(now)
        if self.phase == "final":
            return v
        v["me"] = player_id
        v["false_start"] = player_id in self.false
        v["pressed_me"] = player_id in self.presses
        if self.phase == "result":
            v["mine"] = next((r for r in self.results if r["id"] == player_id), None)
        return v

    def points(self) -> dict[str, int]:
        return {pid: max(0, pts) for pid, pts in self.total.items()}
