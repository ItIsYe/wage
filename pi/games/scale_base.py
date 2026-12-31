"""Grundlage der Kombi-Spiele mit der Waage (siehe scale_games.py): Zugriff auf Personen und Laeufe,
gemeinsamer Ablauf (Person an der Waage einstellen, auf ihren Lauf warten, am Ende zuruecksetzen)."""
from __future__ import annotations

import random
from datetime import datetime, timedelta, UTC

from common.state import read_int

from .engine import Game
from .rooms import Room

POLL_SECONDS = 0.5          # so oft nach neuen Laeufen schauen
OFFLINE_SECONDS = 90
MEASURE_TOLERANCE_S = 0.5  # Lauf zaehlt, wenn er nach Beginn des Spielzugs gemessen wurde (Messzeit auf ~0,1 s genau)


class ScaleStore:
    """Zugriff auf Personen und Laeufe der Waage (gemeinsame Datenbank mit dem Backend)."""

    def _conn(self):
        """Verbindung fuer einen Block (Commit am Ende, immer geschlossen)."""
        from backend.database import connection
        return connection()

    def persons(self) -> list[dict]:
        with self._conn() as conn:
            return [{"id": r["id"], "name": r["name"]} for r in
                    conn.execute("SELECT id, name FROM persons WHERE id != 1 ORDER BY name COLLATE NOCASE")]

    def create_person(self, name: str) -> int:
        from backend.database import utc_now_iso
        with self._conn() as conn:
            row = conn.execute("SELECT id FROM persons WHERE name=? COLLATE NOCASE", (name,)).fetchone()
            if row:
                return row["id"]
            return conn.execute("INSERT INTO persons (name, created_at) VALUES (?, ?)",
                                (name, utc_now_iso())).lastrowid

    def active_person(self) -> int:
        with self._conn() as conn:
            return read_int(conn, "active_person_id", 1)

    def activate(self, person_id: int) -> None:
        """Wie "Person aktivieren" in der Oberflaeche (inkl. Historie fuer spaet eintreffende Laeufe)."""
        from backend.api_persons import _set_active_person
        with self._conn() as conn:
            _set_active_person(conn.cursor(), person_id)

    def last_run_id(self) -> int:
        with self._conn() as conn:
            row = conn.execute("SELECT MAX(id) AS m FROM runs").fetchone()
            return int(row["m"] or 0)

    def new_run(self, after_id: int, person_id: int, since: str | None = None) -> dict | None:
        """Erster neuer gueltiger Lauf der Person. since (ISO-Zeit, Beginn des Spielzugs): nur Laeufe, die danach
        gemessen wurden - ein nachgereichter aelterer Lauf (Warteschlange der Waage, von Hand nachgetragen) zaehlt nicht."""
        sql = "SELECT id, time_ms FROM runs WHERE id > ? AND person_id = ? AND status = 'ok'"
        params: list = [after_id, person_id]
        if since:
            sql += " AND julianday(measured_at) >= julianday(?) - ?"
            params += [since, MEASURE_TOLERANCE_S / 86400.0]
        with self._conn() as conn:
            row = conn.execute(sql + " ORDER BY id LIMIT 1", params).fetchone()
            if not row:
                return None
            best = conn.execute("SELECT MIN(time_ms) AS b FROM runs WHERE person_id = ? AND status = 'ok' AND id < ?",
                                (person_id, row["id"])).fetchone()
            return {"id": row["id"], "time_ms": row["time_ms"],
                    "best_before": best["b"] if best and best["b"] is not None else None}

    def person_stats(self, person_id: int) -> dict:
        """Bestzeit, letzte Zeit und Anzahl gueltiger Laeufe einer Person (Hinweis fuer die Zeit-Wette)."""
        with self._conn() as conn:
            row = conn.execute("SELECT MIN(time_ms) AS best, COUNT(*) AS n FROM runs WHERE person_id = ? AND status = 'ok'",
                               (person_id,)).fetchone()
            last = conn.execute("SELECT time_ms FROM runs WHERE person_id = ? AND status = 'ok' ORDER BY id DESC LIMIT 1",
                                (person_id,)).fetchone()
        return {"best": row["best"] if row else None, "last": last["time_ms"] if last else None,
                "count": int(row["n"] or 0) if row else 0}

    def scale_online(self) -> bool:
        with self._conn() as conn:
            row = conn.execute("SELECT MAX(last_seen_at) AS s FROM devices").fetchone()
        try:
            seen = datetime.fromisoformat(row["s"]) if row and row["s"] else None
        except ValueError:
            return False
        return seen is not None and datetime.now(UTC) - seen < timedelta(seconds=OFFLINE_SECONDS)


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
        # since: Spieluhr (Anzeige "wartet seit"), since_at: Uhrzeit fuer die Auswahl des Laufs (nach Beginn gemessen)
        self.waiting = {"player": player_id, "person": person, "after": self.store.last_run_id(), "since": now,
                        "since_at": datetime.now(UTC).isoformat()}
        self.next_poll = now

    def poll_run(self, now: float) -> dict | None:
        if not self.waiting or now < self.next_poll:
            return None
        self.next_poll = now + POLL_SECONDS
        self.online = self.store.scale_online()
        return self.store.new_run(self.waiting["after"], self.waiting["person"], since=self.waiting.get("since_at"))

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
