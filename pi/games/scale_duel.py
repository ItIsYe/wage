"""Waagen-Duell: zwei Spieler messen nacheinander, der Schnellere bekommt 500 Punkte (Gleichstand je 200)."""
from __future__ import annotations

import random

from .rooms import Room
from .scale_base import ScaleGame, ScaleStore, fmt_time

RESULT_SECONDS = 6.0        # Zeit des ersten Spielers kurz zeigen, dann ist der zweite dran
DUEL_WIN, DUEL_TIE = 500, 200


class ScaleDuel(ScaleGame):
    id = "scale_duel"
    title = "Waagen-Duell"
    min_players = 2

    def __init__(self, room: Room, options: dict | None = None, now: float = 0.0,
                 store: ScaleStore | None = None, rng: random.Random | None = None):
        super().__init__(room, options, now, store, rng)
        wanted = [pid for pid in ((options or {}).get("players") or []) if pid in room.players]
        if len(set(wanted)) != 2:
            pool = [p.id for p in room.players.values() if p.connected] or list(room.players)
            wanted = self.rng.sample(pool, 2)
        self.duelists = list(dict.fromkeys(wanted))[:2]
        self.rng.shuffle(self.duelists)                     # wer zuerst an die Waage muss
        self.times: dict[str, int | None] = {}
        self.current = 0
        self.result_until = 0.0
        self.total: dict[str, int] = {}
        self.winner: str | None = None
        if self.link_ready():
            self._turn(now)

    def participants(self) -> list[str]:
        return [pid for pid in self.duelists if pid in self.room.players]

    def _turn(self, now: float) -> None:
        self.phase = "turn"
        self.send_to_scale(self.duelists[self.current], now)

    def _after_turn(self, now: float) -> None:
        if self.current == 0:
            self.phase = "between"
            self.result_until = now + RESULT_SECONDS
            return
        a, b = (self.times.get(pid) for pid in self.duelists)
        if a is not None and (b is None or a < b):
            self.winner = self.duelists[0]
        elif b is not None and (a is None or b < a):
            self.winner = self.duelists[1]
        if self.winner:
            self.total[self.winner] = DUEL_WIN
        elif a is not None:                                 # gleich schnell
            for pid in self.duelists:
                self.total[pid] = DUEL_TIE
        self.phase = "final"
        self.finished = True

    def on_host(self, msg: dict, now: float) -> bool:
        cmd = msg.get("cmd")
        if cmd == "start" and self.phase == "link" and self.link_ready():
            self._turn(now)
            return True
        if cmd == "skip" and self.phase == "turn":         # kommt nicht: zaehlt ohne Zeit
            self.times[self.duelists[self.current]] = None
            self.waiting = None
            self._after_turn(now)
            return True
        if cmd == "next" and self.phase == "between":
            self.current = 1
            self._turn(now)
            return True
        return False

    def on_player(self, player_id: str, msg: dict, now: float) -> bool:
        if self.phase == "link" and ("link" in msg or msg.get("link_new")):
            ok = self._link(player_id, msg)
            if ok and self.link_ready():
                self._turn(now)
            return ok
        return False

    def tick(self, now: float) -> bool:
        if self.phase == "turn":
            before = self.online
            run = self.poll_run(now)
            if run:
                self.times[self.duelists[self.current]] = run["time_ms"]
                self.waiting = None
                self._after_turn(now)
                return True
            return before != self.online
        if self.phase == "between" and now >= self.result_until:
            self.current = 1
            self._turn(now)
            return True
        return False

    def _view(self, now: float) -> dict:
        v = {"phase": self.phase, "online": self.online, "current": self.duelists[self.current]
             if self.phase in ("turn", "between") else None,
             "players": [{"id": pid, "name": self.room.players[pid].name if pid in self.room.players else "?",
                          "time": fmt_time(self.times.get(pid)) if pid in self.times else None,
                          "done": pid in self.times} for pid in self.duelists],
             "winner": self.winner,
             "next_ms": max(0, int((self.result_until - now) * 1000)) if self.phase == "between" else 0}
        v.update(self.waiting_view(now))
        return v

    def host_view(self, now: float) -> dict:
        return self.link_view(None) if self.phase == "link" else self._view(now)

    def player_view(self, player_id: str, now: float) -> dict:
        if self.phase == "link":
            v = self.link_view(player_id)
            v["playing"] = player_id in self.duelists
            return v
        v = self._view(now)
        v["me"] = player_id
        v["playing"] = player_id in self.duelists
        return v

    def points(self) -> dict[str, int]:
        return dict(self.total)
