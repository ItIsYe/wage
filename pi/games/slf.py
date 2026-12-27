"""Stadt-Land-Fluss.

Ablauf je Runde: Schreiben (Buchstabe, Countdown; wer alles ausgefuellt hat, kann "Stopp" rufen -> noch
STOP_SECONDS fuer alle) -> Pruefen je Kategorie am Pi-Bildschirm (Antippen = ungueltig/gueltig) ->
Rundenstand -> naechste Runde ... -> Endstand.

Gueltig ist zunaechst jede Antwort, die mit dem Buchstaben anfaengt (Ae/Oe/Ue zaehlen als A/O/U);
die Spielleitung kann am Pi-Bildschirm umentscheiden.
Punkte je Kategorie: einzige gueltige Antwort 20, sonst einmalige 10, doppelte 5, ungueltig/leer 0.
"""
from __future__ import annotations

import random

from .engine import Game
from .rooms import Room

LETTERS = "ABCDEFGHIJKLMNOPRSTUVWZ"          # ohne Q, X, Y
CATEGORY_SETS = {
    "classic": ("Klassisch", ["Stadt", "Land", "Fluss", "Name", "Tier", "Beruf"]),
    "party": ("Party", ["Stadt", "Land", "Getränk", "Essen", "Promi", "Marke"]),
}
ROUNDS = (3, 5, 8)
TIMES = (60, 90, 120)
STOP_SECONDS = 10
GRACE_SECONDS = 1.5      # letzte Eingaben der Handys duerfen noch ankommen, bevor geprueft wird
MAX_LEN = 40
POINTS_ALONE, POINTS_UNIQUE, POINTS_DOUBLE = 20, 10, 5


def normalize(text: str) -> str:
    t = " ".join((text or "").split()).casefold()
    return t.replace("ä", "a").replace("ö", "o").replace("ü", "u").replace("ß", "ss")


def starts_with(text: str, letter: str) -> bool:
    n = normalize(text)
    return bool(n) and n[0] == letter.casefold()


class StadtLandFluss(Game):
    id = "slf"
    title = "Stadt-Land-Fluss"

    def __init__(self, room: Room, options: dict | None = None, now: float = 0.0, rng: random.Random | None = None):
        super().__init__(room, options)
        self.rng = rng or random.Random()
        opts = options or {}
        rounds = int(opts.get("rounds", 3)) if str(opts.get("rounds", "")).isdigit() else 3
        self.rounds = rounds if rounds in ROUNDS else 3
        secs = int(opts.get("seconds", 90)) if str(opts.get("seconds", "")).isdigit() else 90
        self.seconds = secs if secs in TIMES else 90
        self.set_id = opts.get("categories") if opts.get("categories") in CATEGORY_SETS else "classic"
        self.categories = list(CATEGORY_SETS[self.set_id][1])
        self.letters = self.rng.sample(LETTERS, self.rounds)
        self.round = 0
        self.total: dict[str, int] = {}
        self.round_points: dict[str, int] = {}
        self._start_round(now)

    # --- Ablauf -------------------------------------------------------------------------------
    def _start_round(self, now: float) -> None:
        self.round += 1
        self.letter = self.letters[self.round - 1]
        self.answers: dict[str, list[str]] = {}
        self.invalid: set[tuple[str, int]] = set()
        self.phase = "write"
        self.deadline = now + self.seconds
        self.stopped_by: str | None = None
        self.review_index = 0

    def _to_review(self) -> None:
        self.phase = "review"
        self.review_index = 0
        # automatisch ungueltig: leer oder falscher Anfangsbuchstabe
        self.invalid = {(pid, k) for pid, ans in self.answers.items() for k, a in enumerate(ans)
                        if not starts_with(a, self.letter)}

    def _valid(self, pid: str, k: int) -> bool:
        ans = self.answers.get(pid)
        return bool(ans and ans[k].strip()) and (pid, k) not in self.invalid

    def _score_round(self) -> dict[str, int]:
        pts = {pid: 0 for pid in self.answers}
        for k in range(len(self.categories)):
            valid = [pid for pid in self.answers if self._valid(pid, k)]
            counts: dict[str, int] = {}
            for pid in valid:
                key = normalize(self.answers[pid][k])
                counts[key] = counts.get(key, 0) + 1
            for pid in valid:
                if len(valid) == 1:
                    pts[pid] += POINTS_ALONE
                elif counts[normalize(self.answers[pid][k])] == 1:
                    pts[pid] += POINTS_UNIQUE
                else:
                    pts[pid] += POINTS_DOUBLE
        return pts

    def _finish_review(self) -> None:
        self.round_points = self._score_round()
        for pid, p in self.round_points.items():
            self.total[pid] = self.total.get(pid, 0) + p
        if self.round >= self.rounds:
            self.phase = "final"
            self.finished = True
        else:
            self.phase = "round_end"

    def tick(self, now: float) -> bool:
        if self.phase == "write" and now >= self.deadline + GRACE_SECONDS:
            self._to_review()
            return True
        return False

    def on_player(self, player_id: str, msg: dict, now: float) -> bool:
        if self.phase != "write" or now > self.deadline + GRACE_SECONDS:
            return False
        if msg.get("stop") and now > self.deadline:
            return False
        if isinstance(msg.get("answers"), list):
            raw = msg["answers"][:len(self.categories)]
            cleaned = [" ".join(str(a or "").split())[:MAX_LEN] for a in raw]
            cleaned += [""] * (len(self.categories) - len(cleaned))
            changed = self.answers.get(player_id) is None or \
                sum(1 for a in self.answers[player_id] if a) != sum(1 for a in cleaned if a)
            self.answers[player_id] = cleaned
            return changed                      # Fortschritt (Anzahl ausgefuellt) fuer den Bildschirm
        if msg.get("stop") and self.stopped_by is None:
            ans = self.answers.get(player_id) or []
            if len(ans) == len(self.categories) and all(a.strip() for a in ans):
                self.stopped_by = player_id
                self.deadline = min(self.deadline, now + STOP_SECONDS)
                return True
        return False

    def on_host(self, msg: dict, now: float) -> bool:
        cmd = msg.get("cmd")
        if cmd == "toggle" and self.phase == "review":
            key = (str(msg.get("player", "")), self.review_index)
            if key[0] in self.answers and self.answers[key[0]][key[1]].strip():
                self.invalid ^= {key}
                return True
        elif cmd == "next":
            if self.phase == "write":
                self._to_review()                # Runde vorzeitig beenden
                return True
            if self.phase == "review":
                if self.review_index + 1 < len(self.categories):
                    self.review_index += 1
                else:
                    self._finish_review()
                return True
            if self.phase == "round_end":
                self._start_round(now)
                return True
        return False

    # --- Ansichten ----------------------------------------------------------------------------
    def _name(self, pid: str) -> str:
        p = self.room.players.get(pid)
        return p.name if p else "?"

    def _ranking(self) -> list[dict]:
        rows = [{"id": pid, "name": p.name, "points": self.total.get(pid, 0),
                 "round": self.round_points.get(pid, 0)} for pid, p in self.room.players.items()]
        rows.sort(key=lambda r: (-r["points"], r["name"].casefold()))
        place, prev = 0, None
        for i, r in enumerate(rows):
            if r["points"] != prev:
                place, prev = i + 1, r["points"]
            r["place"] = place
        return rows

    def _review_entries(self) -> list[dict]:
        k = self.review_index
        counts: dict[str, int] = {}
        for pid in self.answers:
            if self._valid(pid, k):
                key = normalize(self.answers[pid][k])
                counts[key] = counts.get(key, 0) + 1
        out = []
        for pid in sorted(self.answers, key=lambda x: self._name(x).casefold()):
            a = self.answers[pid][k]
            valid = self._valid(pid, k)
            out.append({"player": pid, "name": self._name(pid), "answer": a, "valid": valid,
                        "double": valid and counts.get(normalize(a), 0) > 1})
        return out

    def _base(self, now: float) -> dict:
        v = {"phase": self.phase, "round": self.round, "rounds": self.rounds, "letter": self.letter,
             "categories": self.categories, "set_label": CATEGORY_SETS[self.set_id][0]}
        if self.phase == "write":
            v.update({"remaining_ms": max(0, int((self.deadline - now) * 1000)), "duration_ms": self.seconds * 1000,
                      "stopped_by": self._name(self.stopped_by) if self.stopped_by else None})
        elif self.phase == "review":
            v.update({"review_index": self.review_index, "category": self.categories[self.review_index],
                      "entries": self._review_entries()})
        else:
            v["ranking"] = self._ranking()
        return v

    def host_view(self, now: float) -> dict:
        v = self._base(now)
        if self.phase == "write":
            v["progress"] = [{"name": p.name, "filled": sum(1 for a in self.answers.get(pid, []) if a.strip()),
                              "connected": p.connected} for pid, p in self.room.players.items()]
        return v

    def player_view(self, player_id: str, now: float) -> dict:
        v = self._base(now)
        mine = self.answers.get(player_id)
        if self.phase == "write":
            v["my_answers"] = mine or [""] * len(self.categories)
            v["can_stop"] = self.stopped_by is None
        me = next((r for r in self._ranking() if r["id"] == player_id), None)
        v["me"] = {"points": me["points"] if me else 0, "round": me["round"] if me else 0,
                   "place": me["place"] if me else None, "of": len(self.room.players)}
        return v

    def points(self) -> dict[str, int]:
        return dict(self.total)
