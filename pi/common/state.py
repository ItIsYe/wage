"""Gemeinsamer Zugriff auf app_state (Schluessel/Wert-Tabelle der Datenbank) fuer Backend und Dienste.

Vorher hatte jeder Dienst eigene Kopien derselben SQL-Zeilen (rund 25 Stellen), mit leicht unterschiedlichem
Verhalten bei Fehlern: mal wurde eine leere Datenbank angelegt, mal ein Fehler verschluckt, mal nicht.

- read_keys / write_values: auf einer offenen Verbindung (Backend, Netzwerkdienst).
- Store: Dienste ohne eigene Verbindung (LED, OLED, Bildschirm). Fehler liefern None/False statt Ausnahmen;
  eine fehlende Datenbank wird nie angelegt (mode=rw/ro).
- CachedReader: liest feste Schluessel hoechstens alle ttl Sekunden; bei einem Lesefehler bleibt der letzte Stand.
- ChangeWriter: schreibt nur, wenn sich ein Wert geaendert hat (schont die SD-Karte).

Nur Standardbibliothek: der Netzwerkdienst laeuft mit dem System-Python.
"""
from __future__ import annotations

import os
import sqlite3
import time
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path

PI_ROOT = Path(__file__).resolve().parents[1]
UPSERT = "INSERT INTO app_state(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value"


def default_db_path() -> Path:
    """Wie backend/config.py: WAGE_PI_DATA_DIR (Tests, Entwicklung), sonst pi/data."""
    return Path(os.getenv("WAGE_PI_DATA_DIR", str(PI_ROOT / "data"))) / "wage_pi.sqlite3"


def now_iso() -> str:
    return datetime.now(UTC).isoformat()


def read_keys(conn: sqlite3.Connection, keys: Iterable[str]) -> dict[str, str]:
    """Werte der Schluessel (fehlende fehlen auch im Ergebnis)."""
    keys = tuple(keys)
    if not keys:
        return {}
    rows = conn.execute(f"SELECT key, value FROM app_state WHERE key IN ({','.join('?' * len(keys))})", keys)
    return {r[0]: r[1] for r in rows}


def read_value(conn: sqlite3.Connection, key: str, default: str | None = None) -> str | None:
    """Ein Wert (oder default, wenn es den Schluessel nicht gibt)."""
    row = conn.execute("SELECT value FROM app_state WHERE key=?", (key,)).fetchone()
    return default if row is None else row[0]


def read_int(conn: sqlite3.Connection, key: str, default: int) -> int:
    """Ein Wert als Zahl; fehlend oder unlesbar -> default (z.B. active_person_id -> 1)."""
    try:
        return int(read_value(conn, key))
    except (TypeError, ValueError):
        return default


def write_values(conn: sqlite3.Connection, values: dict[str, str]) -> None:
    """Werte schreiben (anlegen oder ersetzen). Commit macht der Aufrufer."""
    if values:
        conn.executemany(UPSERT, [(k, "" if v is None else str(v)) for k, v in values.items()])


class Store:
    """app_state einer Datenbankdatei fuer die Hintergrunddienste."""

    def __init__(self, path: Path | str | None = None, timeout: float = 5.0):
        self.path = Path(path) if path else default_db_path()
        self.timeout = timeout

    def connect(self, readonly: bool = False) -> sqlite3.Connection:
        """Verbindung ohne Anlegen der Datei (wirft sqlite3.Error, wenn es sie nicht gibt)."""
        mode = "ro" if readonly else "rw"
        return sqlite3.connect(f"file:{self.path}?mode={mode}", uri=True, timeout=self.timeout)

    def read(self, keys: Iterable[str]) -> dict[str, str] | None:
        """Werte der Schluessel; None, wenn die Datenbank nicht lesbar ist (gesperrt, fehlt)."""
        try:
            conn = self.connect(readonly=True)
            try:
                return read_keys(conn, keys)
            finally:
                conn.close()
        except sqlite3.Error:
            return None

    def get(self, key: str, default: str | None = None) -> str | None:
        values = self.read((key,))
        return default if not values or key not in values else values[key]

    def write(self, values: dict[str, str]) -> bool:
        try:
            conn = self.connect()
            try:
                with conn:
                    write_values(conn, values)
            finally:
                conn.close()
            return True
        except sqlite3.Error:
            return False

    def put(self, key: str, value: str) -> bool:
        return self.write({key: value})


class CachedReader:
    """Feste Schluessel, hoechstens alle ttl Sekunden aus der Datenbank gelesen.

    Die Dienste fragen ihre Einstellungen in jedem Durchlauf mehrfach ab (LED: alle 40-80 ms); ohne Cache waren
    das Dutzende Verbindungen pro Sekunde. Ist die Datenbank kurz nicht lesbar, bleibt der letzte Stand erhalten
    (statt auf Vorgaben zurueckzufallen und z.B. den LED-Streifen mit falscher Pixelzahl neu zu starten)."""

    def __init__(self, store: Store, keys: Iterable[str], ttl: float = 1.0, clock=time.monotonic):
        self.store, self.keys, self.ttl, self.clock = store, tuple(keys), ttl, clock
        self._values: dict[str, str] = {}
        self._at: float | None = None
        self.ok = False                 # letzter Leseversuch erfolgreich?

    def get(self) -> dict[str, str]:
        now = self.clock()
        if self._at is None or now - self._at >= self.ttl:
            values = self.store.read(self.keys)
            self.ok = values is not None
            if values is not None:
                self._values = values
            self._at = now
        return self._values

    def invalidate(self) -> None:
        self._at = None

    def prime(self, values: dict[str, str], hold: float = 0.0) -> None:
        """Stand vorgeben (Tests): gilt hold Sekunden lang statt ttl."""
        self._values = dict(values)
        self._at = self.clock() + hold


class ChangeWriter:
    """Schreibt einen Wert nur, wenn er sich geaendert hat. Scheitert das Schreiben, wird es beim naechsten
    Aufruf wiederholt (der Wert gilt erst nach erfolgreichem Schreiben als gespeichert)."""

    def __init__(self, store: Store):
        self.store = store
        self._written: dict[str, str] = {}

    def put(self, key: str, value: str) -> bool:
        if self._written.get(key) == value:
            return True
        if self.store.put(key, value):
            self._written[key] = value
            return True
        return False

    def forget(self, key: str) -> None:
        self._written.pop(key, None)
