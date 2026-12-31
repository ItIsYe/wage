"""WLAN-Passwoerter ausserhalb der Datenbank: Datei secrets.json neben der Datenbank (pi/data), nur fuer den
Eigentuemer lesbar (0600, Benutzer wage; root liest sie auch).

Vorher standen die Passwoerter von Waage-WLAN und Haus-WLANs im Klartext in der Datenbank - und damit in jeder
Sicherung (Download, USB-Stick, Kopien vor Updates). Jetzt steht dort nur noch, DASS ein Passwort gesetzt ist.

Aufbau: {"settings": {...}, "applied": {...}} - gespeicherte und angewendete Einstellungen getrennt, denn die
Oberflaeche speichert nur; erst "Jetzt anwenden" macht ein neues Passwort zum Soll-Zustand des Netzwerkdienstes.
Je Abschnitt: {"ap_password": "...", "wifi": {"<WLAN-ID>": "..."}}.

Sicher schreiben: Sperre (mehrere Prozesse: Backend-Worker, Netzwerkdienst), neue Datei schreiben, auf die Karte
zwingen (fsync), dann atomar ersetzen. Der vorige Stand bleibt als secrets.json.bak - ist die Datei kaputt, wird
die Sicherungskopie gelesen. Nur Standardbibliothek (der Netzwerkdienst laeuft mit dem System-Python).
"""
from __future__ import annotations

import contextlib
import copy
import fcntl
import json
import os
import sqlite3
import tempfile
from collections.abc import Callable
from pathlib import Path

from common.state import default_db_path

FILE_NAME = "secrets.json"
LOCK_NAME = ".secrets.lock"
SECTIONS = ("settings", "applied")


def path_for_db(db_path: Path | str) -> Path:
    return Path(db_path).parent / FILE_NAME


def path_for_conn(conn: sqlite3.Connection) -> Path:
    """Geheimnis-Datei zur Datenbank dieser Verbindung (Tests haben eigene Datenbanken in eigenen Ordnern)."""
    try:
        row = next((r for r in conn.execute("PRAGMA database_list") if r[1] == "main"), None)
    except sqlite3.Error:
        row = None
    file = row[2] if row else ""
    return path_for_db(file or default_db_path())


def _parse(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def load(path: Path) -> dict:
    """Inhalt der Datei; fehlt sie oder ist sie kaputt, die Sicherungskopie; sonst {}."""
    data = _parse(path)
    if data is None:
        data = _parse(path.with_name(path.name + ".bak"))
    return data or {}


def section(path: Path, name: str) -> dict:
    value = load(path).get(name)
    return value if isinstance(value, dict) else {}


def merged(data: dict, incoming: dict, prefer_incoming: bool) -> dict:
    """Passwoerter aus incoming ({"settings": {...}, "applied": {...}}) in data uebernehmen. Leere Werte zaehlen
    nicht. prefer_incoming: vorhandene werden ueberschrieben (Wiederherstellen), sonst nur Luecken gefuellt."""
    for name in SECTIONS:
        inc = incoming.get(name)
        if not isinstance(inc, dict):
            continue
        cur = dict(data.get(name) or {}) if isinstance(data.get(name), dict) else {}
        if inc.get("ap_password") and (prefer_incoming or not cur.get("ap_password")):
            cur["ap_password"] = str(inc["ap_password"])
        wifi = dict(cur.get("wifi") or {}) if isinstance(cur.get("wifi"), dict) else {}
        for net_id, pw in (inc.get("wifi") if isinstance(inc.get("wifi"), dict) else {}).items():
            if pw and (prefer_incoming or not wifi.get(str(net_id))):
                wifi[str(net_id)] = str(pw)
        cur["wifi"] = wifi
        data[name] = cur
    return data


@contextlib.contextmanager
def locked(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = path.parent / LOCK_NAME
    try:
        fd = os.open(lock, os.O_RDWR | os.O_CREAT, 0o600)
    except OSError:
        fd = None           # Sperrdatei nicht nutzbar: trotzdem speichern (das Ersetzen selbst bleibt atomar)
    if fd is None:
        yield
        return
    _match_owner(lock)      # von root angelegt: sonst kaeme das Backend (wage) nicht mehr an die Sperre
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def _match_owner(target: Path) -> None:
    """Als root geschrieben (Netzwerkdienst ohne Benutzerwechsel, Update von Hand): dem Eigentuemer des Ordners
    geben, sonst koennte das Backend (wage) die Datei nicht mehr lesen."""
    if os.geteuid() != 0:
        return
    try:
        st = target.parent.stat()
        if st.st_uid != 0:
            os.chown(target, st.st_uid, st.st_gid)
    except OSError:
        pass


def _atomic_write(target: Path, payload: bytes) -> None:
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=".secrets.")      # mkstemp: Rechte 0600
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, target)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise
    with contextlib.suppress(OSError):
        dfd = os.open(target.parent, os.O_RDONLY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    _match_owner(target)


def update(path: Path, change: Callable[[dict], dict]) -> dict:
    """Lesen, aendern, sicher schreiben - unter Sperre. Wirft OSError, wenn nicht geschrieben werden konnte."""
    with locked(path):
        old = load(path)
        new = change(copy.deepcopy(old))
        if new != old:
            if path.exists() and _parse(path) is not None:
                _atomic_write(path.with_name(path.name + ".bak"), path.read_bytes())
            _atomic_write(path, json.dumps(new, ensure_ascii=False, indent=1).encode("utf-8"))
        return new
