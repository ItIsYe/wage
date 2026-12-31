"""Zeit-Wette: einer muss an die Waage, alle anderen schaetzen vorher seine Zeit; wer am naechsten liegt, gewinnt."""
from __future__ import annotations

import random

from .engine import ranking
from .rooms import Room
from .scale_base import ScaleGame, ScaleStore, fmt_time

BET_SECONDS = 40
BET_ROUNDS = (3, 5, 10)
BET_POINTS = (300, 200, 100)
BET_EXACT_MS = 100            # so nah dran gilt als Volltreffer
BET_EXACT_BONUS = 200
BET_RESULT_SECONDS = 12
BET_MAX_S = 600


def parse_seconds(value) -> int | None:
    """Geschaetzte Zeit in Sekunden ("5,2", "5.2", "12") -> Millisekunden."""
    if isinstance(value, bool):
        return None
    text = str(value if value is not None else "").strip().lower().replace("s", "").replace(" ", "").replace(",", ".")
    try:
        sec = float(text)
    except ValueError:
        return None
    if not 0 < sec <= BET_MAX_S:
        return None
    return int(round(sec * 1000))


class TimeBet(ScaleGame):
    id = "timebet"
    title = "Zeit-Wette"
    min_players = 2

    def __init__(self, room: Room, options: dict | None = None, now: float = 0.0,
                 store: ScaleStore | None = None, rng: random.Random | None = None):
        super().__init__(room, options, now, store, rng)
        try:
            rounds = int((options or {}).get("rounds", 5))
        except (TypeError, ValueError):
            rounds = 5
        self.rounds = rounds if rounds in BET_ROUNDS else 5
        self.round = 0
        self.runner: str | None = None
        self.ran: dict[str, int] = {}
        self.bets: dict[str, int] = {}
        self.stats: dict = {}
        self.deadline = 0.0
        self.result_until = 0.0
        self.result: dict | None = None
        self.total: dict[str, int] = {}
        self.history: list[dict] = []
        if self.link_ready():
            self._next_round(now)

    def _linked(self) -> list[str]:
        return [pid for pid in self.participants() if self.room.players[pid].person_id is not None]

    def _pick_runner(self) -> str | None:
        cands = self._linked()
        if not cands:
            return None
        least = min(self.ran.get(pid, 0) for pid in cands)
        pool = [pid for pid in cands if self.ran.get(pid, 0) == least]
        if len(pool) > 1 and self.runner in pool:
            pool.remove(self.runner)               # nicht zweimal hintereinander
        return self.rng.choice(pool)

    def _bettors(self) -> list[str]:
        return [pid for pid in self.participants() if pid != self.runner]

    def _next_round(self, now: float, same_round: bool = False) -> None:
        runner = self._pick_runner()
        if runner is None:
            return
        if not same_round:
            self.round += 1
        self.runner = runner
        self.bets = {}
        self.result = None
        self.waiting = None
        self.stats = self.store.person_stats(self.room.players[runner].person_id)
        self.phase = "bet"
        self.deadline = now + BET_SECONDS

    def _go(self, now: float) -> None:
        self.phase = "go"
        self.send_to_scale(self.runner, now)

    def _score(self, run: dict, now: float) -> None:
        t = run["time_ms"]
        rows = sorted(({"id": pid, "name": self.room.players[pid].name if pid in self.room.players else "?",
                        "bet": ms, "diff": abs(ms - t)} for pid, ms in self.bets.items()),
                      key=lambda r: (r["diff"], r["name"].casefold()))
        place, prev = 0, None
        for i, r in enumerate(rows):
            if r["diff"] != prev:
                place, prev = i + 1, r["diff"]
            r["place"] = place
            pts = BET_POINTS[place - 1] if place - 1 < len(BET_POINTS) else 0
            r["exact"] = r["diff"] <= BET_EXACT_MS
            if r["exact"]:
                pts += BET_EXACT_BONUS
            r["points"] = pts
            r["bet_text"], r["diff_text"] = fmt_time(r["bet"]), fmt_time(r["diff"])
            self.total[r["id"]] = self.total.get(r["id"], 0) + pts
        name = self.room.players[self.runner].name if self.runner in self.room.players else "?"
        best = self.stats.get("best")
        self.result = {"runner": self.runner, "name": name, "time_ms": t, "time": fmt_time(t), "rows": rows,
                       "best": best is None or t < best}
        self.history.insert(0, {"name": name, "time": fmt_time(t)})
        self.ran[self.runner] = self.ran.get(self.runner, 0) + 1
        self.waiting = None
        self.phase = "result"
        self.result_until = now + BET_RESULT_SECONDS

    def _after_result(self, now: float) -> None:
        if self.round >= self.rounds:
            self.phase = "final"
            self.finished = True
        else:
            self._next_round(now)

    def on_host(self, msg: dict, now: float) -> bool:
        cmd = msg.get("cmd")
        if cmd == "start" and self.phase == "link" and self._linked():
            self._next_round(now)
            return self.phase == "bet"
        if cmd == "next" and self.phase == "bet":
            self._go(now)
            return True
        if cmd == "next" and self.phase == "result":
            self._after_result(now)
            return True
        if cmd == "skip" and self.phase in ("bet", "go"):     # Laeufer kommt nicht: anderer, neu wetten
            if self.runner:
                self.ran[self.runner] = self.ran.get(self.runner, 0) + 1
            self._next_round(now, same_round=True)
            return True
        return False

    def on_player(self, player_id: str, msg: dict, now: float) -> bool:
        if self.phase == "link" and ("link" in msg or msg.get("link_new")):
            ok = self._link(player_id, msg)
            if ok and self.link_ready():
                self._next_round(now)
            return ok
        if self.phase == "bet" and "bet" in msg and player_id != self.runner and player_id in self.room.players:
            ms = parse_seconds(msg.get("bet"))
            if ms is None:
                return False
            self.bets[player_id] = ms
            if all(pid in self.bets for pid in self._bettors()):
                self._go(now)
            return True
        return False

    def tick(self, now: float) -> bool:
        if self.phase == "bet" and now >= self.deadline:
            self._go(now)
            return True
        if self.phase == "go":
            before = self.online
            run = self.poll_run(now)
            if run:
                self._score(run, now)
                return True
            return before != self.online
        if self.phase == "result" and now >= self.result_until:
            self._after_result(now)
            return True
        return False

    def _view(self, now: float) -> dict:
        if self.phase == "final":
            return {"phase": "final", "ranking": ranking(self.room, self.total), "history": self.history,
                    "rounds": self.rounds}
        runner = self.room.players.get(self.runner) if self.runner else None
        v = {"phase": self.phase, "round": self.round, "rounds": self.rounds, "online": self.online,
             "runner": self.runner, "runner_name": runner.name if runner else "?",
             "best": fmt_time(self.stats.get("best")) if self.stats.get("best") else None,
             "last": fmt_time(self.stats.get("last")) if self.stats.get("last") else None,
             "bettors": [{"id": pid, "name": self.room.players[pid].name, "done": pid in self.bets}
                         for pid in self._bettors()],
             "history": self.history[:5]}
        if self.phase == "bet":
            v["remaining_ms"] = max(0, int((self.deadline - now) * 1000))
            v["duration_ms"] = BET_SECONDS * 1000
        if self.phase == "result":
            v["result"] = self.result
            v["next_ms"] = max(0, int((self.result_until - now) * 1000))
        v.update(self.waiting_view(now))
        return v

    def host_view(self, now: float) -> dict:
        return self.link_view(None) if self.phase == "link" else self._view(now)

    def player_view(self, player_id: str, now: float) -> dict:
        if self.phase == "link":
            return self.link_view(player_id)
        v = self._view(now)
        v["me"] = player_id
        if self.phase in ("bet", "go"):
            v["my_bet"] = fmt_time(self.bets[player_id]) if player_id in self.bets else None
        if self.phase == "result":
            v["mine"] = next((r for r in self.result["rows"] if r["id"] == player_id), None)
        return v

    def points(self) -> dict[str, int]:
        return dict(self.total)
