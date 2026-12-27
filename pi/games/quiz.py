"""Quiz & Schaetzfragen.

Ablauf: Frage (Countdown) -> Aufloesung (automatisch weiter nach REVEAL_SECONDS oder "Weiter") -> ...
-> Endstand. Die Frage endet frueher, wenn alle verbundenen Spieler geantwortet haben.

Punkte
- Auswahlfrage: richtig 500 + bis zu 500 fuer Tempo (je schneller, desto mehr), falsch/keine 0
- Schaetzfrage: nach Platzierung der Naehe: 1000 / 750 / 500 / 300, danach 200 fuer jede Antwort;
  exakt getroffen +250. Gleich nahe Schaetzungen bekommen die gleichen Punkte.
"""
from __future__ import annotations

import json
import math
import random
from pathlib import Path

from .engine import Game
from .rooms import Room

DATA = Path(__file__).resolve().parent / "data" / "quiz_de.json"
COUNTS = (5, 10, 15, 20)
TIMES = (15, 20, 30)
KINDS = {"mixed": "Gemischt", "choice": "Nur Auswahlfragen", "estimate": "Nur Schätzfragen"}
REVEAL_SECONDS = 12
ESTIMATE_POINTS = (1000, 750, 500, 300)
ESTIMATE_REST = 200
EXACT_BONUS = 250

_used: set[str] = set()   # schon gestellte Fragen (seit Dienststart), damit sich nichts schnell wiederholt


def load_questions(path: Path = DATA) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        return json.load(f)["questions"]


def pick_questions(pool: list[dict], count: int, kind: str, rng: random.Random) -> list[dict]:
    pool = [q for q in pool if kind == "mixed" or q["type"] == kind]
    fresh = [q for q in pool if q["id"] not in _used]
    if len(fresh) < count:
        _used.difference_update(q["id"] for q in pool)   # alle durch: wieder von vorn
        fresh = list(pool)
    if kind == "mixed":
        # etwa ein Viertel Schaetzfragen, der Rest Auswahl - gut gemischt
        est = [q for q in fresh if q["type"] == "estimate"]
        cho = [q for q in fresh if q["type"] == "choice"]
        n_est = min(len(est), max(1, round(count / 4))) if est else 0
        chosen = rng.sample(est, n_est) + rng.sample(cho, min(len(cho), count - n_est))
        rng.shuffle(chosen)
    else:
        chosen = rng.sample(fresh, min(len(fresh), count))
    _used.update(q["id"] for q in chosen)
    return chosen


def parse_number(value) -> float | None:
    """Zahl aus der Eingabe am Handy, deutsch geschrieben: "2,7", "1.500" (Tausenderpunkt), "1500"."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value) if math.isfinite(value) else None
    text = str(value or "").strip().replace(" ", "").replace("\u202f", "")
    if "," in text:
        text = text.replace(".", "").replace(",", ".")
    elif text.count(".") > 1 or (text.count(".") == 1 and len(text.split(".")[1]) == 3):
        text = text.replace(".", "")
    try:
        number = float(text)
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def fmt_number(x: float) -> str:
    if float(x).is_integer():
        return f"{int(x):,}".replace(",", ".")
    return f"{x:,.2f}".rstrip("0").rstrip(".").replace(",", "X").replace(".", ",").replace("X", ".")


class Quiz(Game):
    id = "quiz"
    title = "Quiz & Schätzfragen"

    def __init__(self, room: Room, options: dict | None = None, now: float = 0.0,
                 questions: list[dict] | None = None, rng: random.Random | None = None):
        super().__init__(room, options)
        rng = rng or random.Random()
        opts = options or {}
        count = int(opts.get("count", 10)) if str(opts.get("count", "")).isdigit() else 10
        self.count = count if count in COUNTS else 10
        secs = int(opts.get("seconds", 20)) if str(opts.get("seconds", "")).isdigit() else 20
        self.seconds = secs if secs in TIMES else 20
        self.kind = opts.get("kind") if opts.get("kind") in KINDS else "mixed"
        pool = questions if questions is not None else load_questions()
        self.rounds = []
        for q in pick_questions(pool, self.count, self.kind, rng):
            r = dict(q)
            if q["type"] == "choice":
                order = list(range(len(q["options"])))
                rng.shuffle(order)
                r["shown"] = [q["options"][i] for i in order]
                r["correct"] = order.index(0)   # im Katalog steht die richtige Antwort vorn
            self.rounds.append(r)
        self.index = -1
        self.phase = "question"
        self.deadline = 0.0
        self.started = 0.0
        self.reveal_until = 0.0
        self.answers: dict[str, dict] = {}       # aktuelle Frage: Spieler-ID -> {value, at}
        self.round_points: dict[str, int] = {}
        self.total: dict[str, int] = {}
        self.history: list[dict] = []
        self._next(now)

    # --- Ablauf -------------------------------------------------------------------------------
    def _next(self, now: float) -> None:
        self.index += 1
        if self.index >= len(self.rounds):
            self.phase = "final"
            self.finished = True
            return
        self.phase = "question"
        self.answers = {}
        self.round_points = {}
        self.started = now
        self.deadline = now + self.seconds

    def _expected(self) -> set[str]:
        return {p.id for p in self.room.players.values() if p.connected}

    def _reveal(self, now: float) -> None:
        q = self.rounds[self.index]
        self.round_points = self._score(q)
        for pid, pts in self.round_points.items():
            self.total[pid] = self.total.get(pid, 0) + pts
        self.history.append({"id": q["id"], "points": dict(self.round_points)})
        self.phase = "reveal"
        self.reveal_until = now + REVEAL_SECONDS

    def _score(self, q: dict) -> dict[str, int]:
        pts: dict[str, int] = {}
        if q["type"] == "choice":
            span = max(self.seconds, 1)
            for pid, a in self.answers.items():
                if a["value"] == q["correct"]:
                    left = max(0.0, min(1.0, 1 - (a["at"] - self.started) / span))
                    pts[pid] = 500 + round(500 * left)
                else:
                    pts[pid] = 0
            return pts
        dist = sorted((abs(a["value"] - float(q["answer"])), pid) for pid, a in self.answers.items())
        rank, prev = 0, None
        for i, (d, pid) in enumerate(dist):
            if prev is None or d != prev:
                rank, prev = i, d
            base = ESTIMATE_POINTS[rank] if rank < len(ESTIMATE_POINTS) else ESTIMATE_REST
            pts[pid] = base + (EXACT_BONUS if d == 0 else 0)
        return pts

    def tick(self, now: float) -> bool:
        if self.phase == "question":
            expected = self._expected()
            if now >= self.deadline or (expected and expected <= set(self.answers)):
                self._reveal(now)
                return True
        elif self.phase == "reveal" and now >= self.reveal_until:
            self._next(now)
            return True
        return False

    def on_host(self, msg: dict, now: float) -> bool:
        if msg.get("cmd") == "next":
            if self.phase == "question":
                self._reveal(now)          # Frage vorzeitig aufloesen
                return True
            if self.phase == "reveal":
                self._next(now)
                return True
        return False

    def on_player(self, player_id: str, msg: dict, now: float) -> bool:
        if self.phase != "question" or player_id in self.answers or now > self.deadline:
            return False
        q = self.rounds[self.index]
        if q["type"] == "choice":
            v = msg.get("answer")
            if not isinstance(v, int) or isinstance(v, bool) or not 0 <= v < len(q["shown"]):
                return False
            self.answers[player_id] = {"value": v, "at": now}
        else:
            v = parse_number(msg.get("estimate"))
            if v is None:
                return False
            self.answers[player_id] = {"value": v, "at": now}
        return True

    # --- Ansichten ----------------------------------------------------------------------------
    def _name(self, pid: str) -> str:
        p = self.room.players.get(pid)
        return p.name if p else "?"

    def _ranking(self) -> list[dict]:
        ids = set(self.total) | set(self.room.players)
        rows = [{"id": pid, "name": self._name(pid), "points": self.total.get(pid, 0)} for pid in ids
                if pid in self.room.players]
        rows.sort(key=lambda r: (-r["points"], r["name"].casefold()))
        place, prev = 0, None
        for i, r in enumerate(rows):
            if r["points"] != prev:
                place, prev = i + 1, r["points"]
            r["place"] = place
        return rows

    def _question(self, now: float) -> dict:
        q = self.rounds[self.index]
        v = {"phase": self.phase, "index": self.index + 1, "total": len(self.rounds), "type": q["type"],
             "category": q.get("cat", ""), "question": q["q"], "unit": q.get("unit", ""),
             "remaining_ms": max(0, int((self.deadline - now) * 1000)) if self.phase == "question" else 0,
             "duration_ms": self.seconds * 1000}
        if q["type"] == "choice":
            v["options"] = q["shown"]
        if self.phase == "reveal":
            v["reveal_ms"] = max(0, int((self.reveal_until - now) * 1000))
            if q["type"] == "choice":
                v["correct"] = q["correct"]
                v["correct_text"] = q["shown"][q["correct"]]
            else:
                v["answer"] = q["answer"]
                v["correct_text"] = f"{fmt_number(q['answer'])} {q.get('unit', '')}".strip()
                if q.get("note"):
                    v["note"] = q["note"]
        return v

    def host_view(self, now: float) -> dict:
        if self.phase == "final":
            return {"phase": "final", "ranking": self._ranking(), "total": len(self.rounds)}
        v = self._question(now)
        v["answered"] = len(self.answers)
        v["expected"] = len(self._expected() | set(self.answers))
        if self.phase == "reveal":
            q = self.rounds[self.index]
            if q["type"] == "choice":
                counts = [0] * len(q["shown"])
                for a in self.answers.values():
                    counts[a["value"]] += 1
                v["counts"] = counts
            rows = []
            for pid, a in self.answers.items():
                shown = q["shown"][a["value"]] if q["type"] == "choice" else \
                    f"{fmt_number(a['value'])} {q.get('unit', '')}".strip()
                rows.append({"name": self._name(pid), "answer": shown, "points": self.round_points.get(pid, 0),
                             "distance": abs(a["value"] - float(q["answer"])) if q["type"] == "estimate" else None})
            if q["type"] == "estimate":
                rows.sort(key=lambda r: (r["distance"], r["name"].casefold()))
            else:
                rows.sort(key=lambda r: (-r["points"], r["name"].casefold()))
            v["round"] = rows
            v["ranking"] = self._ranking()[:5]
        return v

    def player_view(self, player_id: str, now: float) -> dict:
        ranking = self._ranking()
        me = next((r for r in ranking if r["id"] == player_id), None)
        mine = {"points": me["points"] if me else 0, "place": me["place"] if me else None, "of": len(ranking)}
        if self.phase == "final":
            return {"phase": "final", "me": mine, "ranking": [{k: r[k] for k in ("name", "points", "place")}
                                                            for r in ranking]}
        v = self._question(now)
        q = self.rounds[self.index]
        a = self.answers.get(player_id)
        v["me"] = mine
        v["answered"] = a is not None
        if a is not None:
            v["my_answer"] = a["value"] if q["type"] == "choice" else fmt_number(a["value"])
        if self.phase == "reveal":
            v["my_points"] = self.round_points.get(player_id, 0) if a else None
            v["my_correct"] = (a["value"] == q["correct"]) if (a and q["type"] == "choice") else None
        return v

    def points(self) -> dict[str, int]:
        return dict(self.total)
