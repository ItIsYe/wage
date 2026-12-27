"""Kombi-Spiele mit der Waage: Gluecksrad und Waagen-Duell.

Hier ist der Pi Waage UND Spielleiter: das Spiel stellt die Person an der Waage ein und wartet auf ihren
naechsten Lauf (Status "ok"). Der Lauf landet ganz normal in Laeufen und Bestenliste der Waage.

Vor dem Start waehlt jeder Spieler am Handy seine Person der Waage oder legt sich neu an (Phase "link");
die Zuordnung bleibt fuer den ganzen Abend. Am Ende wird die vorher aktive Person wiederhergestellt.

Gluecksrad: dreht sich auf dem Pi-Bildschirm und bestimmt, wer an die Waage muss (keine Spielpunkte).
Waagen-Duell: zwei Spieler messen nacheinander, der Schnellere bekommt 500 Punkte (Gleichstand je 200).
Zeit-Wette: einer muss an die Waage, alle anderen schaetzen vorher seine Zeit; wer am naechsten liegt, gewinnt.
Team-Staffel: zwei Teams (zufaellig, neu mischbar), abwechselnd misst jeder; das Team mit der besseren
Durchschnittszeit gewinnt (Durchschnitt, damit ungleich grosse Teams fair sind).
"""
from __future__ import annotations

import random
import sqlite3
from datetime import datetime, timedelta, timezone

from . import teams as teams_mod
from .engine import Game, ranking
from .rooms import Room

SPIN_SECONDS = 5.0
RESULT_SECONDS = 6.0        # Duell: Zeit des ersten Spielers kurz zeigen, dann ist der zweite dran
POLL_SECONDS = 0.5          # so oft nach neuen Laeufen schauen
DUEL_WIN, DUEL_TIE = 500, 200
WHEEL_POOLS = {"all": "Alle", "last3": "Die 3 Letzten"}
OFFLINE_SECONDS = 90


class ScaleStore:
    """Zugriff auf Personen und Laeufe der Waage (gemeinsame Datenbank mit dem Backend)."""

    def _conn(self) -> sqlite3.Connection:
        from backend.database import get_connection
        return get_connection()

    def persons(self) -> list[dict]:
        conn = self._conn()
        try:
            return [{"id": r["id"], "name": r["name"]} for r in
                    conn.execute("SELECT id, name FROM persons WHERE id != 1 ORDER BY name COLLATE NOCASE")]
        finally:
            conn.close()

    def create_person(self, name: str) -> int:
        from backend.database import utc_now_iso
        conn = self._conn()
        try:
            with conn:
                row = conn.execute("SELECT id FROM persons WHERE name=? COLLATE NOCASE", (name,)).fetchone()
                if row:
                    return row["id"]
                return conn.execute("INSERT INTO persons (name, created_at) VALUES (?, ?)",
                                    (name, utc_now_iso())).lastrowid
        finally:
            conn.close()

    def active_person(self) -> int:
        conn = self._conn()
        try:
            row = conn.execute("SELECT value FROM app_state WHERE key='active_person_id'").fetchone()
            try:
                return int(row["value"]) if row else 1
            except (TypeError, ValueError):
                return 1
        finally:
            conn.close()

    def activate(self, person_id: int) -> None:
        """Wie "Person aktivieren" in der Oberflaeche (inkl. Historie fuer spaet eintreffende Laeufe)."""
        from backend.api_persons import _set_active_person
        conn = self._conn()
        try:
            with conn:
                _set_active_person(conn.cursor(), person_id)
        finally:
            conn.close()

    def last_run_id(self) -> int:
        conn = self._conn()
        try:
            row = conn.execute("SELECT MAX(id) AS m FROM runs").fetchone()
            return int(row["m"] or 0)
        finally:
            conn.close()

    def new_run(self, after_id: int, person_id: int) -> dict | None:
        conn = self._conn()
        try:
            row = conn.execute("SELECT id, time_ms FROM runs WHERE id > ? AND person_id = ? AND status = 'ok' "
                               "ORDER BY id LIMIT 1", (after_id, person_id)).fetchone()
            if not row:
                return None
            best = conn.execute("SELECT MIN(time_ms) AS b FROM runs WHERE person_id = ? AND status = 'ok' AND id < ?",
                                (person_id, row["id"])).fetchone()
            return {"id": row["id"], "time_ms": row["time_ms"],
                    "best_before": best["b"] if best and best["b"] is not None else None}
        finally:
            conn.close()

    def person_stats(self, person_id: int) -> dict:
        """Bestzeit, letzte Zeit und Anzahl gueltiger Laeufe einer Person (Hinweis fuer die Zeit-Wette)."""
        conn = self._conn()
        try:
            row = conn.execute("SELECT MIN(time_ms) AS best, COUNT(*) AS n FROM runs WHERE person_id = ? AND status = 'ok'",
                               (person_id,)).fetchone()
            last = conn.execute("SELECT time_ms FROM runs WHERE person_id = ? AND status = 'ok' ORDER BY id DESC LIMIT 1",
                                (person_id,)).fetchone()
        finally:
            conn.close()
        return {"best": row["best"] if row else None, "last": last["time_ms"] if last else None,
                "count": int(row["n"] or 0) if row else 0}

    def scale_online(self) -> bool:
        conn = self._conn()
        try:
            row = conn.execute("SELECT MAX(last_seen_at) AS s FROM devices").fetchone()
        finally:
            conn.close()
        try:
            seen = datetime.fromisoformat(row["s"]) if row and row["s"] else None
        except ValueError:
            return False
        return seen is not None and datetime.now(timezone.utc) - seen < timedelta(seconds=OFFLINE_SECONDS)


def fmt_time(ms: int | None) -> str:
    return "–" if ms is None else f"{ms / 1000:.2f} s".replace(".", ",")


class ScaleGame(Game):
    """Gemeinsam: Zuordnung Spieler -> Person, an die Waage schicken, auf den Lauf warten."""

    def __init__(self, room: Room, options: dict | None = None, now: float = 0.0,
                 store: ScaleStore | None = None, rng: random.Random | None = None):
        super().__init__(room, options)
        self.store = store or ScaleStore()
        self.rng = rng or random.Random()
        self.restore_person = self.store.active_person()
        self.person_list = self.store.persons()
        self.online = self.store.scale_online()
        self.waiting: dict | None = None        # {player, person, after, since}
        self.next_poll = 0.0
        self.phase = "link"

    # --- wer muss sich zuordnen ---------------------------------------------------------------
    def participants(self) -> list[str]:
        return [p.id for p in self.room.players.values() if p.connected]

    def unlinked(self) -> list[str]:
        return [pid for pid in self.participants() if self.room.players[pid].person_id is None]

    def link_ready(self) -> bool:
        return not self.unlinked()

    def _taken(self) -> dict[int, str]:
        return {p.person_id: p.id for p in self.room.players.values() if p.person_id is not None}

    def _link(self, player_id: str, msg: dict) -> bool:
        player = self.room.players.get(player_id)
        if not player:
            return False
        if msg.get("link_new"):
            person_id = self.store.create_person(player.name)
            self.person_list = self.store.persons()
        else:
            person_id = msg.get("link")
            if not isinstance(person_id, int) or person_id not in {p["id"] for p in self.person_list}:
                return False
        owner = self._taken().get(person_id)
        if owner and owner != player_id:
            return False                       # schon von jemand anderem gewaehlt
        player.person_id = person_id
        return True

    def person_name(self, person_id: int | None) -> str:
        return next((p["name"] for p in self.person_list if p["id"] == person_id), "?")

    # --- an die Waage -------------------------------------------------------------------------
    def send_to_scale(self, player_id: str, now: float) -> None:
        person = self.room.players[player_id].person_id
        self.store.activate(person)
        self.waiting = {"player": player_id, "person": person, "after": self.store.last_run_id(), "since": now}
        self.next_poll = now

    def poll_run(self, now: float) -> dict | None:
        if not self.waiting or now < self.next_poll:
            return None
        self.next_poll = now + POLL_SECONDS
        self.online = self.store.scale_online()
        return self.store.new_run(self.waiting["after"], self.waiting["person"])

    def finish(self) -> None:
        """Vorher aktive Person wieder einstellen (Spielende)."""
        if self.restore_person:
            try:
                self.store.activate(self.restore_person)
            except Exception:
                pass

    # --- Ansichten ----------------------------------------------------------------------------
    def link_view(self, player_id: str | None) -> dict:
        taken = self._taken()
        v = {"phase": "link", "players": [
            {"id": pid, "name": self.room.players[pid].name,
             "person": self.person_name(self.room.players[pid].person_id) if self.room.players[pid].person_id else None}
            for pid in self.participants()], "ready": self.link_ready()}
        if player_id is not None:
            me = self.room.players.get(player_id)
            v["persons"] = [{"id": p["id"], "name": p["name"], "taken": p["id"] in taken and taken[p["id"]] != player_id}
                            for p in self.person_list]
            v["my_person"] = me.person_id if me else None
            v["my_name"] = me.name if me else ""
        return v

    def waiting_view(self, now: float) -> dict:
        if not self.waiting:
            return {}
        return {"at_scale": self.waiting["player"], "at_scale_name": self.room.players[self.waiting["player"]].name
                if self.waiting["player"] in self.room.players else "?",
                "waiting_s": int(now - self.waiting["since"]), "online": self.online}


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
        if self.link_ready():
            self.phase = "ready"

    def _candidates(self) -> list[str]:
        linked = [pid for pid in self.participants() if self.room.players[pid].person_id is not None]
        if self.pool == "last3" and len(linked) > 3:
            linked.sort(key=lambda pid: (self.room.players[pid].score, self.room.players[pid].joined_at))
            linked = linked[:3]
        return linked

    def _spin(self, now: float) -> bool:
        cands = self._candidates()
        if not cands:
            return False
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
                self.waiting = None
                self.phase = "result"
                return True
            return before != self.online
        return False

    def _base(self, now: float) -> dict:
        v = {"phase": self.phase, "pool": self.pool, "pool_label": WHEEL_POOLS[self.pool],
             "history": self.history[:6], "online": self.online}
        if self.phase in ("spin", "go", "result") and self.candidates:
            v.update({"spin_id": self.spin_id,
                      "segments": [{"id": pid, "name": self.room.players[pid].name if pid in self.room.players else "?"}
                                   for pid in self.candidates],
                      "target": self.target, "offset": self.offset,
                      "spin_ms": max(0, int((self.spin_until - now) * 1000)) if self.phase == "spin" else 0,
                      "target_name": self.room.players[self.target].name if self.target in self.room.players else "?"})
        elif self.phase == "ready":
            v["segments"] = [{"id": pid, "name": self.room.players[pid].name} for pid in
                             sorted(self._candidates(), key=lambda pid: self.room.players[pid].joined_at)]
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


# --- Zeit-Wette ---------------------------------------------------------------------------------------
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


# --- Team-Staffel ------------------------------------------------------------------------------------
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
