"""Team-Staffel: zwei Teams (zufaellig, neu mischbar), abwechselnd misst jeder; das Team mit der besseren
Durchschnittszeit gewinnt (Durchschnitt, damit ungleich grosse Teams fair sind)."""
from __future__ import annotations

import random

from . import teams as teams_mod
from .engine import ranking
from .rooms import Room
from .scale_base import ScaleGame, ScaleStore, fmt_time

RELAY_RUNS = {1: "Jeder 1×", 2: "Jeder 2×"}
RELAY_BETWEEN_SECONDS = 5
RELAY_WIN, RELAY_FASTEST = 500, 200


class Relay(ScaleGame):
    id = "relay"
    title = "Team-Staffel"
    min_players = 2

    def __init__(self, room: Room, options: dict | None = None, now: float = 0.0,
                 store: ScaleStore | None = None, rng: random.Random | None = None):
        super().__init__(room, options, now, store, rng)
        try:
            per = int((options or {}).get("runs", 1))
        except (TypeError, ValueError):
            per = 1
        self.per_player = per if per in RELAY_RUNS else 1
        self.teams: list[list[str]] = [[], []]
        self.order: list[tuple[int, str]] = []
        self.index = -1
        self.times: list[dict] = []             # {"team","pid","name","time_ms"|None}
        self.between_until = 0.0
        self.winner: int | None = None
        self.fastest: str | None = None
        self.total: dict[str, int] = {}
        if self.link_ready():
            self._to_teams()

    def _linked(self) -> list[str]:
        return [pid for pid in self.participants() if self.room.players[pid].person_id is not None]

    def _to_teams(self) -> None:
        self.teams = teams_mod.split(self._linked(), self.rng)
        self.phase = "teams"

    def _plan(self) -> None:
        a, b = self.teams
        order: list[tuple[int, str]] = []
        for _ in range(self.per_player):
            for i in range(max(len(a), len(b))):
                if i < len(a):
                    order.append((0, a[i]))
                if i < len(b):
                    order.append((1, b[i]))
        self.order = order

    def _next_runner(self, now: float) -> None:
        while True:
            self.index += 1
            if self.index >= len(self.order):
                self._finish()
                return
            team, pid = self.order[self.index]
            p = self.room.players.get(pid)
            if p and p.connected:
                break
            self.times.append({"team": team, "pid": pid, "name": p.name if p else "?", "time_ms": None})
        self.phase = "turn"
        self.send_to_scale(pid, now)

    def averages(self) -> list[int | None]:
        out = []
        for team in (0, 1):
            ts = [t["time_ms"] for t in self.times if t["team"] == team and t["time_ms"] is not None]
            out.append(int(round(sum(ts) / len(ts))) if ts else None)
        return out

    def _finish(self) -> None:
        a, b = self.averages()
        if a is not None and (b is None or a < b):
            self.winner = 0
        elif b is not None and (a is None or b < a):
            self.winner = 1
        if self.winner is not None:
            for pid in self.teams[self.winner]:
                self.total[pid] = self.total.get(pid, 0) + RELAY_WIN
        valid = [t for t in self.times if t["time_ms"] is not None]
        if valid:
            best = min(valid, key=lambda t: t["time_ms"])
            self.fastest = best["pid"]
            self.total[best["pid"]] = self.total.get(best["pid"], 0) + RELAY_FASTEST
        self.waiting = None
        self.phase = "final"
        self.finished = True

    def on_host(self, msg: dict, now: float) -> bool:
        cmd = msg.get("cmd")
        if cmd == "start" and self.phase == "link" and self._linked():
            self._to_teams()
            return True
        if cmd == "shuffle" and self.phase == "teams":
            self._to_teams()
            return True
        if cmd == "go" and self.phase == "teams" and all(self.teams):
            self._plan()
            self._next_runner(now)
            return True
        if cmd == "skip" and self.phase == "turn":           # kommt nicht: ohne Zeit weiter
            team, pid = self.order[self.index]
            self.times.append({"team": team, "pid": pid, "name": self.room.players[pid].name
                               if pid in self.room.players else "?", "time_ms": None})
            self.waiting = None
            self._next_runner(now)
            return True
        if cmd == "next" and self.phase == "between":
            self._next_runner(now)
            return True
        return False

    def on_player(self, player_id: str, msg: dict, now: float) -> bool:
        if self.phase == "link" and ("link" in msg or msg.get("link_new")):
            ok = self._link(player_id, msg)
            if ok and self.link_ready():
                self._to_teams()
            return ok
        return False

    def tick(self, now: float) -> bool:
        if self.phase == "turn":
            before = self.online
            run = self.poll_run(now)
            if run:
                team, pid = self.order[self.index]
                self.times.append({"team": team, "pid": pid, "name": self.room.players[pid].name
                                   if pid in self.room.players else "?", "time_ms": run["time_ms"]})
                self.waiting = None
                self.phase = "between"
                self.between_until = now + RELAY_BETWEEN_SECONDS
                return True
            return before != self.online
        if self.phase == "between" and now >= self.between_until:
            self._next_runner(now)
            return True
        return False

    def _teams_view(self) -> list[dict]:
        avg = self.averages()
        out = []
        for i, members in enumerate(self.teams):
            done = [t for t in self.times if t["team"] == i]
            out.append({"name": teams_mod.TEAM_NAMES[i], "avg": fmt_time(avg[i]) if avg[i] is not None else None,
                        "members": [{"id": pid, "name": self.room.players[pid].name if pid in self.room.players else "?"}
                                    for pid in members],
                        "times": [{"name": t["name"], "time": fmt_time(t["time_ms"]) if t["time_ms"] is not None else None}
                                  for t in done]})
        return out

    def _view(self, now: float) -> dict:
        v = {"phase": self.phase, "online": self.online, "teams": self._teams_view(),
             "run": max(0, self.index + 1), "runs": len(self.order)}
        if self.phase in ("turn", "between") and 0 <= self.index < len(self.order):
            team, pid = self.order[self.index]
            v.update({"team": team, "runner": pid, "runner_name": self.room.players[pid].name
                      if pid in self.room.players else "?"})
        if self.phase == "between":
            v["last"] = self.times[-1]["time_ms"] and fmt_time(self.times[-1]["time_ms"])
            v["next_ms"] = max(0, int((self.between_until - now) * 1000))
        if self.phase == "final":
            v.update({"winner": self.winner, "fastest_name": self.room.players[self.fastest].name
                      if self.fastest in self.room.players else None,
                      "ranking": ranking(self.room, self.total)})
        v.update(self.waiting_view(now))
        return v

    def host_view(self, now: float) -> dict:
        return self.link_view(None) if self.phase == "link" else self._view(now)

    def player_view(self, player_id: str, now: float) -> dict:
        if self.phase == "link":
            return self.link_view(player_id)
        v = self._view(now)
        v["me"] = player_id
        v["my_team"] = teams_mod.team_of(self.teams, player_id)
        return v

    def points(self) -> dict[str, int]:
        return dict(self.total)
