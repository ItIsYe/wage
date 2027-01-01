"""Stadt-Land-Fluss.

Ablauf je Runde: Schreiben (Buchstabe, Countdown; wer alles ausgefuellt hat, kann "Stopp" rufen -> noch
STOP_SECONDS fuer alle) -> Pruefen je Kategorie: alle stimmen am Handy ab, was raus ist -> Rundenstand ->
naechste Runde ... -> Endstand.

Pruefen: Antworten mit falschem Anfangsbuchstaben (oder leer) sind automatisch raus (Ae/Oe/Ue zaehlen als A/O/U).
Ueber alle anderen stimmen die Mitspieler am Handy ab: raus ist eine Antwort, wenn mehr als die Haelfte der anderen
Spieler der Runde "raus" tippt (die eigene Antwort zaehlt nicht mit, Gleichstand = bleibt). Die Spielleitung kann
am Pi-Bildschirm per Antippen umentscheiden; das gilt dann vor der Abstimmung.
Punkte je Kategorie: einzige gueltige Antwort 20, sonst einmalige 10, doppelte 5, ungueltig/leer 0.

Tippfehler (games/spelling.py): Antworten, die sich nur durch einen Tippfehler unterscheiden (Tulpe/Tullpe), zaehlen
als doppelt; die Spielleitung kann das mit "nicht gleich" trennen. Kennt das Woerterbuch eine sehr nahe Korrektur,
steht sie als Hinweis an der Antwort - die Punkte aendert das nicht. Das Woerterbuch nur bei Land, Tier, Beruf, Essen
und Getraenk (bei Eigennamen schlaegt es Unsinn vor).
"""
from __future__ import annotations

import random

from . import spelling
from .engine import Game, ranking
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
# Woerterbuch nur bei Kategorien, die es gut kennt. Bei Eigennamen schlaegt es mehr Unsinn vor, als es hilft
# (Kevin -> Kein, Bad Homburg -> Bad Hofburg); dort gilt nur der Tippfehler-Vergleich der Antworten untereinander.
DICTIONARY_CATEGORIES = {"Land", "Tier", "Beruf", "Essen", "Getränk"}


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
        spelling.warm_up()               # Woerterbuch im Hintergrund laden, bis zur ersten Pruefung ist es da
        self.round = 0
        self.total: dict[str, int] = {}
        self.round_points: dict[str, int] = {}
        self._start_round(now)

    # --- Ablauf -------------------------------------------------------------------------------
    def _start_round(self, now: float) -> None:
        self.round += 1
        self.letter = self.letters[self.round - 1]
        self.answers: dict[str, list[str]] = {}
        self.auto_out: set[tuple[str, int]] = set()     # leer oder falscher Anfangsbuchstabe
        self.votes: dict[tuple[str, int], set[str]] = {}  # (Spieler, Kategorie) -> wer "raus" gestimmt hat
        self.done: dict[int, set[str]] = {}               # Kategorie -> wer mit Abstimmen fertig ist
        self.override: dict[tuple[str, int], bool] = {}   # Entscheidung der Spielleitung (gilt vor der Abstimmung)
        self.separate: set[tuple[str, int]] = set()    # von der Spielleitung getrennt ("nicht gleich")
        self.phase = "write"
        self.deadline = now + self.seconds
        self.stopped_by: str | None = None
        self.review_index = 0

    def _to_review(self) -> None:
        self.phase = "review"
        self.review_index = 0
        # automatisch raus: leer oder falscher Anfangsbuchstabe
        self.auto_out = {(pid, k) for pid, ans in self.answers.items() for k, a in enumerate(ans)
                         if not starts_with(a, self.letter)}

    def _voters(self) -> list[str]:
        """Wer mitstimmt: alle, die in dieser Runde mitgeschrieben haben und noch im Raum sind."""
        return [pid for pid in self.answers if pid in self.room.players]

    def _needed(self, pid: str) -> int:
        """So viele "raus"-Stimmen braucht es: mehr als die Haelfte der anderen (Gleichstand = bleibt)."""
        others = sum(1 for v in self._voters() if v != pid)
        return others // 2 + 1

    def _voted_out(self, pid: str, k: int) -> bool:
        return len(self.votes.get((pid, k), ())) >= self._needed(pid)

    def _valid(self, pid: str, k: int) -> bool:
        ans = self.answers.get(pid)
        if not (ans and ans[k].strip()):
            return False
        if (pid, k) in self.override:
            return self.override[(pid, k)]
        return (pid, k) not in self.auto_out and not self._voted_out(pid, k)

    def _exact(self, a: str, b: str) -> bool:
        return normalize(a) == normalize(b) or spelling.fold(a) == spelling.fold(b)

    def _groups(self, k: int) -> dict[str, set[str]]:
        """Gleiche Antworten einer Kategorie: Spieler -> alle Spieler mit derselben Antwort (auch mit Tippfehler).
        Nur gueltige Antworten. Von der Spielleitung getrennte Antworten sind nur noch mit exakt gleichen gleich."""
        valid = [pid for pid in self.answers if self._valid(pid, k)]
        use_dict = self.categories[k] in DICTIONARY_CATEGORIES
        parent = {pid: pid for pid in valid}

        def root(p: str) -> str:
            while parent[p] != p:
                parent[p] = parent[parent[p]]
                p = parent[p]
            return p

        for i, a in enumerate(valid):
            for b in valid[i + 1:]:
                ta, tb = self.answers[a][k], self.answers[b][k]
                same = self._exact(ta, tb) or (
                    (a, k) not in self.separate and (b, k) not in self.separate
                    and spelling.same_answer(ta, tb, use_dict))
                if same:
                    parent[root(a)] = root(b)
        groups: dict[str, set[str]] = {}
        for pid in valid:
            groups.setdefault(root(pid), set()).add(pid)
        return {pid: groups[root(pid)] for pid in valid}

    def _score_round(self) -> dict[str, int]:
        pts = {pid: 0 for pid in self.answers}
        for k in range(len(self.categories)):
            groups = self._groups(k)
            for pid, members in groups.items():
                if len(groups) == 1:
                    pts[pid] += POINTS_ALONE
                elif len(members) == 1:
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

    def _vote(self, player_id: str, msg: dict) -> bool:
        """Abstimmen am Handy (nur beim Pruefen, nur ueber fremde Antworten der aktuellen Kategorie)."""
        k = self.review_index
        if player_id not in self._voters():
            return False
        if msg.get("vote_done") is not None:
            done = self.done.setdefault(k, set())
            before = player_id in done
            if msg.get("vote_done"):
                done.add(player_id)
            else:
                done.discard(player_id)
            return before != (player_id in done)
        author = str(msg.get("vote", ""))
        if author == player_id or author not in self.answers or not self.answers[author][k].strip() \
                or (author, k) in self.auto_out:
            return False
        voters = self.votes.setdefault((author, k), set())
        before = player_id in voters
        if msg.get("out"):
            voters.add(player_id)
        else:
            voters.discard(player_id)
        return before != (player_id in voters)

    def on_player(self, player_id: str, msg: dict, now: float) -> bool:
        if self.phase == "review":
            return self._vote(player_id, msg)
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
            # Spielleitung entscheidet um (gilt vor der Abstimmung); nochmal antippen dreht es wieder
            key = (str(msg.get("player", "")), self.review_index)
            if key[0] in self.answers and self.answers[key[0]][key[1]].strip():
                self.override[key] = not self._valid(*key)
                return True
        elif cmd == "split" and self.phase == "review":
            # "nicht gleich": als Tippfehler zusammengefasste Antwort wieder eigenstaendig (und zurueck)
            key = (str(msg.get("player", "")), self.review_index)
            if key in self.separate:
                self.separate.discard(key)
                return True
            if key[0] in self.answers and self._valid(*key) and self._fuzzy_partner(*key) is not None:
                self.separate.add(key)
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

    def _fuzzy_partner(self, pid: str, k: int) -> str | None:
        """Antwort eines anderen, die nur wegen eines Tippfehlers als gleich gilt (bzw. ohne Trennung gelten wuerde)."""
        mine = self.answers[pid][k]
        use_dict = self.categories[k] in DICTIONARY_CATEGORIES
        for other in self.answers:
            if other == pid or not self._valid(other, k):
                continue
            theirs = self.answers[other][k]
            if not self._exact(mine, theirs) and spelling.same_answer(mine, theirs, use_dict):
                return theirs
        return None

    @staticmethod
    def _main_spelling(texts: list[str]) -> str:
        """Haeufigste Schreibweise einer Gruppe; bei Gleichstand die ohne Tippfehler-Hinweis, gross vor klein."""
        keys = [spelling.fold(t) for t in texts]
        return min(texts, key=lambda t: (-keys.count(spelling.fold(t)), spelling.hint(t) is not None,
                                         not t[:1].isupper(), t))

    def _review_entries(self) -> list[dict]:
        k = self.review_index
        groups = self._groups(k)
        use_dict = self.categories[k] in DICTIONARY_CATEGORIES
        out = []
        for pid in sorted(self.answers, key=lambda x: self._name(x).casefold()):
            a = self.answers[pid][k]
            valid = self._valid(pid, k)
            members = groups.get(pid, set())
            # Tippfehler-Variante? Dann steht an ihr die Hauptschreibweise der Gruppe ("≈ wie Tulpe"); nur Varianten
            # lassen sich trennen, die Hauptschreibweise selbst zeigt nur "doppelt"
            main = self._main_spelling([self.answers[o][k] for o in members]) if len(members) > 1 else a
            same_as = main if spelling.fold(main) != spelling.fold(a) else None
            separate = (pid, k) in self.separate
            key = (pid, k)
            out.append({"player": pid, "name": self._name(pid), "answer": a, "valid": valid,
                        # Abstimmung: "raus"-Stimmen, wie viele noetig sind, automatisch raus, Spielleitung
                        "votes": len(self.votes.get(key, ())), "needed": self._needed(pid),
                        "auto_out": bool(a.strip()) and key in self.auto_out and key not in self.override,
                        "by_host": key in self.override,
                        "double": valid and len(members) > 1, "same_as": same_as, "separate": separate,
                        "can_split": valid and (same_as is not None or (separate and self._fuzzy_partner(pid, k) is not None)),
                        # Vorschlag aus dem Woerterbuch nur, wenn die Antwort nicht schon als Variante einer anderen
                        # gilt - sonst widersprechen sich die Hinweise (Tischer: "≈ wie Tischler", Woerterbuch: Fischer)
                        "hint": spelling.hint(a) if (use_dict and a.strip() and same_as is None) else None})
        return out

    def _base(self, now: float) -> dict:
        v = {"phase": self.phase, "round": self.round, "rounds": self.rounds, "letter": self.letter,
             "categories": self.categories, "set_label": CATEGORY_SETS[self.set_id][0]}
        if self.phase == "write":
            v.update({"remaining_ms": max(0, int((self.deadline - now) * 1000)), "duration_ms": self.seconds * 1000,
                      "stopped_by": self._name(self.stopped_by) if self.stopped_by else None})
        elif self.phase == "review":
            voters = self._voters()
            done = self.done.get(self.review_index, set())
            v.update({"review_index": self.review_index, "category": self.categories[self.review_index],
                      "entries": self._review_entries(),
                      "voters": len(voters), "voters_done": sum(1 for p in voters if p in done)})
        else:
            v["ranking"] = ranking(self.room, self.total, round=self.round_points)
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
        elif self.phase == "review":
            k = self.review_index
            can = player_id in self._voters()
            v["can_vote"] = can
            v["vote_done"] = player_id in self.done.get(k, set())
            for e in v["entries"]:
                e["my_vote"] = player_id in self.votes.get((e["player"], k), set())
                e["votable"] = can and e["player"] != player_id and bool(e["answer"].strip()) and not e["auto_out"] \
                    and (e["player"], k) not in self.auto_out
        me = next((r for r in ranking(self.room, self.total, round=self.round_points) if r["id"] == player_id), None)
        v["me"] = {"points": me["points"] if me else 0, "round": me["round"] if me else 0,
                   "place": me["place"] if me else None, "of": len(self.room.players)}
        return v

    def points(self) -> dict[str, int]:
        return dict(self.total)
