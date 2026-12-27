"""Werwolf mit Seherin, Hexe und Jaeger. Der Pi ist Erzaehler, die Rollen stehen geheim auf den Handys.

Ablauf
  roles   jeder schaut sich seine Rolle an (antippen); Werwoelfe sehen ihre Rudelmitglieder
  night   alle tippen gleichzeitig: Werwoelfe waehlen ein Opfer, die Seherin prueft jemanden, alle anderen
          geben einen (zaehlt nicht) Verdacht ab - so verraet niemand durch Tippen seine Rolle
  witch   die Hexe sieht das Opfer und kann einmal heilen und einmal vergiften; die anderen tippen "Weiter"
  dawn    Bildschirm verkuendet, wer gestorben ist (Rolle wird gezeigt)
  hunter  stirbt der Jaeger, nimmt er jemanden mit
  day     Diskussion am Tisch, dann "Abstimmen"
  vote    alle Lebenden stimmen am Handy; Mehrheit scheidet aus (Gleichstand: niemand)
  verdict Ergebnis der Abstimmung
Sieg: keine Werwoelfe mehr -> Dorf; Werwoelfe mindestens so viele wie der Rest -> Werwoelfe.
Punkte: WIN_POINTS fuer jedes Mitglied des Siegerteams (auch die Toten).
"""
from __future__ import annotations

import random

from .engine import Game, ranking
from .rooms import Room

ROLES = {"wolf": "Werwolf", "seer": "Seherin", "witch": "Hexe", "hunter": "Jäger", "villager": "Dorfbewohner"}
NIGHT_SECONDS, WITCH_SECONDS, HUNTER_SECONDS, VOTE_SECONDS = 60, 40, 30, 90
WIN_POINTS = 500


def deal(n: int) -> list[str]:
    """Rollen fuer n Spieler (5-10): 1 Werwolf bis 6 Spieler, sonst 2; dazu Seherin, Hexe, Jaeger."""
    wolves = 1 if n <= 6 else 2
    roles = ["wolf"] * wolves + ["seer", "witch", "hunter"]
    return roles + ["villager"] * max(0, n - len(roles))


class Werwolf(Game):
    id = "werwolf"
    title = "Werwolf"
    min_players = 5

    def __init__(self, room: Room, options: dict | None = None, now: float = 0.0, rng: random.Random | None = None):
        super().__init__(room, options)
        self.rng = rng or random.Random()
        players = [p.id for p in room.players.values() if p.connected] or list(room.players)
        roles = deal(len(players))
        self.rng.shuffle(roles)
        self.role = dict(zip(players, roles))
        self.players = players
        self.alive = list(players)
        self.night_no = 0
        self.day_no = 0
        self.phase = "roles"
        self.seen: set[str] = set()               # Rolle angeschaut
        self.acted: dict[str, str | bool] = {}    # wer in dieser Phase schon getippt hat
        self.wolf_votes: dict[str, str] = {}
        self.victim: str | None = None
        self.seer_checks: list[dict] = []          # {"target","name","wolf","night"}
        self.heal_left = True
        self.poison_left = True
        self.witch_heal = False
        self.witch_poison: str | None = None
        self.deaths: list[dict] = []               # {"id","name","role","how","when"}
        self.recent: list[dict] = []               # Tote seit Beginn der Nacht bzw. der Abstimmung
        self.votes: dict[str, str] = {}
        self.verdict: dict | None = None
        self.hunter_pending: str | None = None
        self.after_hunter = "day"
        self.winner: str | None = None
        self.total: dict[str, int] = {}
        self.deadline = 0.0

    # --- Hilfen ----------------------------------------------------------------------------------
    def _name(self, pid: str | None) -> str:
        p = self.room.players.get(pid) if pid else None
        return p.name if p else "?"

    def _alive_with(self, role: str) -> list[str]:
        return [pid for pid in self.alive if self.role.get(pid) == role]

    def _connected_alive(self) -> list[str]:
        return [pid for pid in self.alive if pid in self.room.players and self.room.players[pid].connected]

    def _kill(self, pid: str, how: str) -> dict | None:
        if pid not in self.alive:
            return None
        self.alive.remove(pid)
        d = {"id": pid, "name": self._name(pid), "role": self.role[pid], "how": how,
             "when": f"Nacht {self.night_no}" if how in ("wolf", "poison") else f"Tag {self.day_no}"}
        self.deaths.append(d)
        self.recent.append(d)
        return d

    def _check_win(self) -> bool:
        wolves = len(self._alive_with("wolf"))
        if wolves == 0:
            self.winner = "village"
        elif wolves >= len(self.alive) - wolves:
            self.winner = "wolves"
        if self.winner:
            for pid in self.players:
                if (self.role[pid] == "wolf") == (self.winner == "wolves"):
                    self.total[pid] = WIN_POINTS
            self.phase = "final"
            self.finished = True
            return True
        return False

    # --- Nacht -----------------------------------------------------------------------------------
    def _start_night(self, now: float) -> None:
        self.night_no += 1
        self.recent = []
        self.acted, self.wolf_votes = {}, {}
        self.victim, self.witch_heal, self.witch_poison = None, False, None
        self.phase = "night"
        self.deadline = now + NIGHT_SECONDS

    def _end_night_part1(self, now: float) -> None:
        counts: dict[str, int] = {}
        for target in self.wolf_votes.values():
            counts[target] = counts.get(target, 0) + 1
        top = max(counts.values(), default=0)
        tied = [pid for pid, n in counts.items() if n == top and top > 0]
        self.victim = self.rng.choice(tied) if tied else None
        self.acted = {}
        if self._alive_with("witch"):
            self.phase = "witch"
            self.deadline = now + WITCH_SECONDS
        else:
            self._dawn(now)

    def _dawn(self, now: float) -> None:
        dead = []
        if self.victim and not self.witch_heal:
            d = self._kill(self.victim, "wolf")
            if d:
                dead.append(d)
        if self.witch_poison:
            d = self._kill(self.witch_poison, "poison")
            if d:
                dead.append(d)
        self.phase = "dawn"
        self.after_hunter = "day"
        self.hunter_pending = next((d["id"] for d in dead if d["role"] == "hunter"), None)

    def _after_deaths(self, now: float, next_phase: str) -> None:
        """Nach Todesfaellen: Jaeger? Sieg? Sonst weiter."""
        if self.hunter_pending:
            self.after_hunter = next_phase
            self.acted = {}
            self.phase = "hunter"
            self.deadline = now + HUNTER_SECONDS
            return
        if self._check_win():
            return
        if next_phase == "day":
            self.day_no += 1
            self.phase = "day"
        else:
            self._start_night(now)

    def _hunter_shot(self, target: str | None, now: float) -> None:
        if target:
            self._kill(target, "hunter")
        self.hunter_pending = None
        self._after_deaths(now, self.after_hunter)

    # --- Tag ---------------------------------------------------------------------------------------
    def _start_vote(self, now: float) -> None:
        self.votes = {}
        self.recent = []
        self.phase = "vote"
        self.deadline = now + VOTE_SECONDS

    def _verdict(self, now: float) -> None:
        counts: dict[str, int] = {}
        for target in self.votes.values():
            counts[target] = counts.get(target, 0) + 1
        top = max(counts.values(), default=0)
        tied = [pid for pid, n in counts.items() if n == top and top > 0]
        out = self._kill(tied[0], "vote") if len(tied) == 1 else None
        self.verdict = {"out": out, "tie": len(tied) > 1, "names": [self._name(p) for p in tied],
                        "counts": sorted(({"name": self._name(p), "votes": n} for p, n in counts.items()),
                                         key=lambda r: -r["votes"])}
        self.hunter_pending = out["id"] if out and out["role"] == "hunter" else None
        self.phase = "verdict"

    # --- Ereignisse ------------------------------------------------------------------------------
    def on_host(self, msg: dict, now: float) -> bool:
        cmd = msg.get("cmd")
        if cmd == "night" and self.phase == "roles":
            self._start_night(now)
            return True
        if cmd == "next":
            if self.phase == "night":
                self._end_night_part1(now)
            elif self.phase == "witch":
                self._dawn(now)
            elif self.phase == "dawn":
                self._after_deaths(now, "day")
            elif self.phase == "hunter":
                self._hunter_shot(None, now)
            elif self.phase == "vote":
                self._verdict(now)
            elif self.phase == "verdict":
                self._after_deaths(now, "night")
            else:
                return False
            return True
        if cmd == "vote" and self.phase == "day":
            self._start_vote(now)
            return True
        return False

    def _everyone_acted(self) -> bool:
        return all(pid in self.acted for pid in self._connected_alive())

    def on_player(self, player_id: str, msg: dict, now: float) -> bool:
        if self.phase == "roles" and msg.get("seen") and player_id in self.role:
            self.seen.add(player_id)
            return True
        if self.phase == "hunter":
            return self._hunter_action(player_id, msg, now)
        if player_id not in self.alive:
            return False
        role = self.role.get(player_id)
        target = msg.get("target")
        if self.phase == "night" and "target" in msg:
            if target not in self.alive or target == player_id:
                return False
            if role == "wolf":
                if self.role.get(target) == "wolf":
                    return False
                self.wolf_votes[player_id] = target
            elif role == "seer":
                if player_id in self.acted:
                    return False                    # nur eine Pruefung pro Nacht
                self.seer_checks.append({"target": target, "name": self._name(target),
                                         "wolf": self.role[target] == "wolf", "night": self.night_no})
            self.acted[player_id] = target
            if self._everyone_acted():
                self._end_night_part1(now)
            return True
        if self.phase == "witch" and ("witch" in msg or msg.get("done")):
            if role == "witch" and "witch" in msg:
                action = msg.get("witch")
                if action == "heal" and self.heal_left and self.victim:
                    self.heal_left, self.witch_heal = False, True
                    return True
                if action == "poison" and self.poison_left and target in self.alive and target != player_id:
                    self.poison_left, self.witch_poison = False, target
                    return True
                if action == "done":
                    self.acted[player_id] = True
                else:
                    return False
            elif msg.get("done"):
                self.acted[player_id] = True
            if self._everyone_acted():
                self._dawn(now)
            return True
        if self.phase == "vote" and "target" in msg:
            if target not in self.alive or target == player_id:
                return False
            self.votes[player_id] = target
            if all(pid in self.votes for pid in self._connected_alive()):
                self._verdict(now)
            return True
        return False

    def _hunter_action(self, player_id: str, msg: dict, now: float) -> bool:
        """Der (gerade gestorbene) Jaeger nimmt jemanden mit."""
        if player_id != self.hunter_pending or "target" not in msg:
            return False
        target = msg.get("target")
        if target not in self.alive:
            return False
        self._hunter_shot(target, now)
        return True

    def tick(self, now: float) -> bool:
        if now < self.deadline:
            return False
        if self.phase == "night":
            self._end_night_part1(now)
            return True
        if self.phase == "witch":
            self._dawn(now)
            return True
        if self.phase == "hunter":
            self._hunter_shot(None, now)
            return True
        if self.phase == "vote":
            self._verdict(now)
            return True
        return False

    # --- Ansichten ----------------------------------------------------------------------------------
    def _timer(self, now: float, seconds: int) -> dict:
        return {"remaining_ms": max(0, int((self.deadline - now) * 1000)), "duration_ms": seconds * 1000}

    def _base(self, now: float) -> dict:
        v = {"phase": self.phase, "night": self.night_no, "day": self.day_no,
             "alive": [{"id": pid, "name": self._name(pid),
                        "connected": pid in self.room.players and self.room.players[pid].connected} for pid in self.alive],
             "dead": [{k: d[k] for k in ("name", "role", "how", "when")} for d in self.deaths],
             "counts": {"wolves": len([r for r in self.role.values() if r == "wolf"]), "players": len(self.players)}}
        if self.phase == "roles":
            v["seen"], v["expected"] = len(self.seen), len(self.players)
        if self.phase in ("night", "witch"):
            v.update(self._timer(now, NIGHT_SECONDS if self.phase == "night" else WITCH_SECONDS))
            v["acted"], v["expected"] = len(self.acted), len(self._connected_alive())
        if self.phase in ("dawn", "hunter", "day", "verdict"):
            v["recent"] = [{k: d[k] for k in ("name", "role", "how")} for d in self.recent]
        if self.phase == "hunter":
            v.update(self._timer(now, HUNTER_SECONDS))
            v["hunter_name"] = self._name(self.hunter_pending)
        if self.phase == "vote":
            v.update(self._timer(now, VOTE_SECONDS))
            v["voted"] = [self._name(pid) for pid in self.votes]
            v["answered"], v["expected"] = len(self.votes), len(self._connected_alive())
        if self.phase == "verdict":
            vd = dict(self.verdict or {})
            if vd.get("out"):
                vd["out"] = {k: vd["out"][k] for k in ("name", "role")}
            v["verdict"] = vd
        return v

    def _final(self) -> dict:
        return {"phase": "final", "winner": self.winner,
                "roles": [{"name": self._name(pid), "role": self.role[pid], "alive": pid in self.alive}
                          for pid in self.players],
                "ranking": ranking(self.room, self.total)}

    def host_view(self, now: float) -> dict:
        return self._final() if self.phase == "final" else self._base(now)

    def player_view(self, player_id: str, now: float) -> dict:
        if self.phase == "final":
            v = self._final()
            v["me"] = player_id
            v["my_role"] = self.role.get(player_id)
            return v
        v = self._base(now)
        v["me"] = player_id
        if player_id not in self.role:
            v["playing"] = False
            return v
        role = self.role[player_id]
        v.update({"playing": True, "my_role": role, "my_alive": player_id in self.alive,
                  "my_acted": player_id in self.acted, "seen_me": player_id in self.seen})
        if role == "wolf":
            v["pack"] = [self._name(pid) for pid in self.players if self.role[pid] == "wolf" and pid != player_id]
            if self.phase == "night":
                v["wolf_votes"] = [{"wolf": self._name(w), "target": self._name(t)} for w, t in self.wolf_votes.items()]
                v["my_target"] = self.wolf_votes.get(player_id)
        if role == "seer":
            v["checks"] = [{k: c[k] for k in ("name", "wolf", "night")} for c in self.seer_checks]
        if role == "witch" and self.phase == "witch":
            v.update({"victim_name": self._name(self.victim) if self.victim else None, "heal_left": self.heal_left,
                      "poison_left": self.poison_left, "healed": self.witch_heal,
                      "poisoned": self._name(self.witch_poison) if self.witch_poison else None})
        if self.phase == "vote":
            v["my_vote"] = self.votes.get(player_id)
        if self.phase == "hunter":
            v["i_am_hunter"] = player_id == self.hunter_pending
        return v

    def points(self) -> dict[str, int]:
        return dict(self.total)
