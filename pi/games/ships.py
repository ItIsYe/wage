"""Schiffe versenken: Duell zu zweit, die anderen schauen am Pi-Bildschirm zu.

Aufstellen: die Flotte wird zufaellig verteilt (Schiffe beruehren sich nicht), "Neu wuerfeln" bis es passt,
dann "Bereit" (nach PLACE_SECONDS automatisch). Schiessen: auf das Feld des Gegners tippen; Treffer = nochmal.
Wer zu lange braucht (TURN_SECONDS), bekommt einen Zufallsschuss. Gewonnen hat, wer alle Schiffe versenkt.
Der Bildschirm zeigt nur Schuesse und versenkte Schiffe, nie die Aufstellung.
Punkte: Sieger 1000.
"""
from __future__ import annotations

import random

from .engine import Game
from .rooms import Room

SIZES = {8: ("8×8 (schnell)", [4, 3, 3, 2, 2]), 10: ("10×10 (klassisch)", [5, 4, 3, 3, 2])}
PLACE_SECONDS = 60
TURN_SECONDS = 30
WIN_POINTS = 1000


def random_fleet(n: int, sizes: list[int], rng: random.Random) -> list[list[int]]:
    """Schiffe als Listen von Feldnummern (r*n+c); beruehren sich auch nicht schraeg."""
    for _ in range(500):
        taken: set[int] = set()
        blocked: set[int] = set()
        fleet = []
        ok = True
        for size in sizes:
            options = []
            for r in range(n):
                for c in range(n):
                    for dr, dc in ((0, 1), (1, 0)):
                        cells = [(r + dr * k, c + dc * k) for k in range(size)]
                        if all(0 <= rr < n and 0 <= cc < n and rr * n + cc not in blocked for rr, cc in cells):
                            options.append(cells)
            if not options:
                ok = False
                break
            cells = rng.choice(options)
            fleet.append([rr * n + cc for rr, cc in cells])
            for rr, cc in cells:
                taken.add(rr * n + cc)
                for ar in (-1, 0, 1):
                    for ac in (-1, 0, 1):
                        if 0 <= rr + ar < n and 0 <= cc + ac < n:
                            blocked.add((rr + ar) * n + cc + ac)
        if ok:
            return fleet
    raise RuntimeError("Flotte passt nicht aufs Feld")


class Battleship(Game):
    id = "ships"
    title = "Schiffe versenken"
    min_players = 2

    def __init__(self, room: Room, options: dict | None = None, now: float = 0.0, rng: random.Random | None = None):
        super().__init__(room, options)
        self.rng = rng or random.Random()
        opts = options or {}
        wanted = [pid for pid in (opts.get("players") or []) if pid in room.players]
        if len(set(wanted)) != 2:
            pool = [p.id for p in room.players.values() if p.connected] or list(room.players)
            wanted = self.rng.sample(pool, 2)
        self.duelists = list(dict.fromkeys(wanted))[:2]
        size = int(opts.get("size", 8)) if str(opts.get("size", "")).isdigit() else 8
        self.n = size if size in SIZES else 8
        self.sizes = SIZES[self.n][1]
        self.fleets = [random_fleet(self.n, self.sizes, self.rng) for _ in range(2)]
        self.ready = [False, False]
        self.shots: list[dict[int, bool]] = [{}, {}]      # Schuesse VON Spieler i: Feld -> Treffer
        self.phase = "place"
        self.deadline = now + PLACE_SECONDS
        self.turn = self.rng.randrange(2)
        self.last: dict | None = None
        self.winner: int | None = None
        self.auto_shot = False

    # --- Hilfen -------------------------------------------------------------------------------
    def _seat(self, pid: str) -> int | None:
        return self.duelists.index(pid) if pid in self.duelists else None

    def _sunk(self, shooter: int) -> list[list[int]]:
        """Versenkte Schiffe des Gegners aus Sicht des Schuetzen."""
        hits = {c for c, h in self.shots[shooter].items() if h}
        return [ship for ship in self.fleets[1 - shooter] if all(c in hits for c in ship)]

    def _start_play(self, now: float) -> None:
        self.phase = "play"
        self.deadline = now + TURN_SECONDS

    def _shoot(self, cell: int, now: float, auto: bool = False) -> bool:
        if self.phase != "play" or not 0 <= cell < self.n * self.n or cell in self.shots[self.turn]:
            return False
        enemy = {c for ship in self.fleets[1 - self.turn] for c in ship}
        hit = cell in enemy
        self.shots[self.turn][cell] = hit
        sunk_now = None
        if hit:
            for ship in self.fleets[1 - self.turn]:
                if cell in ship and all(self.shots[self.turn].get(c) for c in ship):
                    sunk_now = len(ship)
        self.last = {"by": self.turn, "cell": cell, "hit": hit, "sunk": sunk_now}
        self.auto_shot = auto
        if hit and len(self._sunk(self.turn)) == len(self.fleets[1 - self.turn]):
            self.winner = self.turn
            self.phase = "final"
            self.finished = True
            return True
        if not hit:
            self.turn = 1 - self.turn
        self.deadline = now + TURN_SECONDS
        return True

    # --- Ereignisse ---------------------------------------------------------------------------
    def tick(self, now: float) -> bool:
        if self.phase == "place" and now >= self.deadline:
            self._start_play(now)
            return True
        if self.phase == "play" and now >= self.deadline:
            free = [c for c in range(self.n * self.n) if c not in self.shots[self.turn]]
            return self._shoot(self.rng.choice(free), now, auto=True)
        return False

    def on_player(self, player_id: str, msg: dict, now: float) -> bool:
        seat = self._seat(player_id)
        if seat is None:
            return False
        if self.phase == "place":
            if msg.get("shuffle") and not self.ready[seat]:
                self.fleets[seat] = random_fleet(self.n, self.sizes, self.rng)
                return True
            if msg.get("ready"):
                self.ready[seat] = True
                if all(self.ready):
                    self._start_play(now)
                return True
            return False
        if self.phase == "play" and seat == self.turn:
            cell = msg.get("shot")
            if isinstance(cell, int) and not isinstance(cell, bool):
                return self._shoot(cell, now)
        return False

    def on_host(self, msg: dict, now: float) -> bool:
        if msg.get("cmd") == "next" and self.phase == "place":
            self._start_play(now)                # Aufstellen fuer beide beenden
            return True
        return False

    # --- Ansichten ----------------------------------------------------------------------------
    def _board(self, shooter: int) -> dict:
        """Zielfeld des Schuetzen: Schuesse und versenkte Schiffe (ohne Aufstellung)."""
        sunk = self._sunk(shooter)
        return {"shots": {str(c): h for c, h in self.shots[shooter].items()},
                "sunk": sunk, "left": len(self.fleets[1 - shooter]) - len(sunk)}

    def _view(self, now: float) -> dict:
        players = []
        for i, pid in enumerate(self.duelists):
            p = self.room.players.get(pid)
            players.append({"id": pid, "name": p.name if p else "?", "connected": bool(p and p.connected),
                            "ready": self.ready[i]})
        v = {"phase": self.phase, "n": self.n, "size_label": SIZES[self.n][0], "ships": self.sizes,
             "players": players, "boards": [self._board(0), self._board(1)],
             "turn": self.duelists[self.turn] if self.phase == "play" else None,
             "remaining_ms": max(0, int((self.deadline - now) * 1000)) if self.phase in ("place", "play") else 0,
             "duration_ms": (PLACE_SECONDS if self.phase == "place" else TURN_SECONDS) * 1000,
             "last": self.last, "auto_shot": self.auto_shot,
             "winner": self.duelists[self.winner] if self.winner is not None else None}
        if self.phase == "final":                 # am Ende alles aufdecken
            v["fleets"] = self.fleets
        return v

    def host_view(self, now: float) -> dict:
        return self._view(now)

    def player_view(self, player_id: str, now: float) -> dict:
        v = self._view(now)
        seat = self._seat(player_id)
        v["seat"] = seat
        if seat is not None:
            v["my_fleet"] = self.fleets[seat]
            v["your_turn"] = self.phase == "play" and seat == self.turn
        else:
            v["your_turn"] = False
        return v

    def points(self) -> dict[str, int]:
        return {self.duelists[self.winner]: WIN_POINTS} if self.winner is not None else {}
