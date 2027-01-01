"""Gluecksrad: dreht sich auf dem Pi-Bildschirm und bestimmt, wer an die Waage muss (keine Spielpunkte).

Wer seinen Lauf gemacht hat, kommt nicht mehr aufs Rad, bis alle dran waren - dann beginnt von selbst eine neue
Runde mit allen. Wer uebersprungen wird, bleibt drauf. Gemerkt wird das nur, solange das Gluecksrad laeuft.
"""
from __future__ import annotations

import random

from .rooms import Room
from .scale_base import ScaleGame, ScaleStore, fmt_time

SPIN_SECONDS = 5.0
WHEEL_POOLS = {"all": "Alle", "last3": "Die 3 Letzten"}


class Wheel(ScaleGame):
    id = "wheel"
    title = "Glücksrad"

    def __init__(self, room: Room, options: dict | None = None, now: float = 0.0,
                 store: ScaleStore | None = None, rng: random.Random | None = None):
        super().__init__(room, options, now, store, rng)
        self.pool = (options or {}).get("pool") if (options or {}).get("pool") in WHEEL_POOLS else "all"
        self.spin_id = 0
        self.target: str | None = None
        self.candidates: list[str] = []
        self.offset = 0.5
        self.spin_until = 0.0
        self.result: dict | None = None
        self.history: list[dict] = []
        self.done: set[str] = set()        # Spieler, die in dieser Runde schon ihren Lauf gemacht haben
        self.round = 1
        if self.link_ready():
            self.phase = "ready"

    def _linked(self) -> list[str]:
        return [pid for pid in self.participants() if self.room.players[pid].person_id is not None]

    def _candidates(self) -> tuple[list[str], bool]:
        """Wer aufs Rad kommt: alle Zugeordneten, die in dieser Runde noch nicht dran waren ("Die 3 Letzten": davon
        die 3 mit den wenigsten Punkten). Waren alle dran, kommen alle wieder drauf; new_round sagt das an."""
        linked = self._linked()
        remaining = [pid for pid in linked if pid not in self.done]
        new_round = bool(linked) and not remaining
        pool = linked if new_round else remaining
        if self.pool == "last3" and len(pool) > 3:
            pool = sorted(pool, key=lambda pid: (self.room.players[pid].score, self.room.players[pid].joined_at))[:3]
        return pool, new_round

    def _spin(self, now: float) -> bool:
        cands, new_round = self._candidates()
        if not cands:
            return False
        if new_round:
            self.done.clear()
            self.round += 1
        self.candidates = sorted(cands, key=lambda pid: self.room.players[pid].joined_at)
        self.target = self.rng.choice(self.candidates)
        self.offset = self.rng.uniform(0.2, 0.8)            # wo im Feld der Zeiger landet
        self.spin_id += 1
        self.spin_until = now + SPIN_SECONDS
        self.result = None
        self.phase = "spin"
        return True

    def on_host(self, msg: dict, now: float) -> bool:
        cmd = msg.get("cmd")
        if cmd == "start" and self.phase == "link" and self.participants():
            self.phase = "ready"            # wer sich nicht zugeordnet hat, kommt nicht aufs Rad
            return True
        if cmd == "spin" and self.phase in ("ready", "result", "go"):
            self.waiting = None
            return self._spin(now)
        if cmd == "skip" and self.phase == "go":
            self.waiting = None
            self.phase = "ready"
            return True
        return False

    def on_player(self, player_id: str, msg: dict, now: float) -> bool:
        if self.phase == "link" and ("link" in msg or msg.get("link_new")):
            ok = self._link(player_id, msg)
            if ok and self.link_ready():
                self.phase = "ready"
            return ok
        return False

    def tick(self, now: float) -> bool:
        if self.phase == "spin" and now >= self.spin_until:
            if self.target not in self.room.players:      # ausgeloster Spieler ist weg: nochmal
                self.phase = "ready"
                return True
            self.send_to_scale(self.target, now)
            self.phase = "go"
            return True
        if self.phase == "go":
            before = self.online
            run = self.poll_run(now)
            if run:
                name = self.room.players[self.target].name if self.target in self.room.players else "?"
                self.result = {"player": self.target, "name": name, "time_ms": run["time_ms"],
                               "time": fmt_time(run["time_ms"]),
                               "best": run["best_before"] is None or run["time_ms"] < run["best_before"]}
                self.history.insert(0, {"name": name, "time": fmt_time(run["time_ms"])})
                self.done.add(self.target)
                self.waiting = None
                self.phase = "result"
                return True
            return before != self.online
        return False

    def _base(self, now: float) -> dict:
        linked = self._linked()
        v = {"phase": self.phase, "pool": self.pool, "pool_label": WHEEL_POOLS[self.pool],
             "history": self.history[:6], "online": self.online,
             # Runde und wer noch offen ist (fuer die Anzeige "Runde 2 · noch 3 von 6 auf dem Rad")
             "round": self.round, "total": len(linked), "open": sum(1 for pid in linked if pid not in self.done)}
        if self.phase in ("spin", "go", "result") and self.candidates:
            v.update({"spin_id": self.spin_id,
                      "segments": [{"id": pid, "name": self.room.players[pid].name if pid in self.room.players else "?"}
                                   for pid in self.candidates],
                      "target": self.target, "offset": self.offset,
                      "spin_ms": max(0, int((self.spin_until - now) * 1000)) if self.phase == "spin" else 0,
                      "target_name": self.room.players[self.target].name if self.target in self.room.players else "?"})
        elif self.phase == "ready":
            v["segments"] = [{"id": pid, "name": self.room.players[pid].name} for pid in
                             sorted(self._candidates()[0], key=lambda pid: self.room.players[pid].joined_at)]
        v.update(self.waiting_view(now))
        if self.result:
            v["result"] = self.result
        return v

    def host_view(self, now: float) -> dict:
        return self.link_view(None) if self.phase == "link" else self._base(now)

    def player_view(self, player_id: str, now: float) -> dict:
        if self.phase == "link":
            return self.link_view(player_id)
        v = self._base(now)
        v["me"] = player_id
        return v
