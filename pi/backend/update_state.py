"""Update-Zustand in der Datenbank (app_state), gemeinsam genutzt von der API und von scripts/update.sh.

update.sh läuft als eigener Prozess und meldet Fortschritt, Erfolg und Fehler selbst:
    python -m backend.update_state [--pending] <ui_state> <status> <ui_message> <progress_step> <progress_percent>
(aus dem Ordner pi/ aufrufen; --pending: Ergebnis erst beim naechsten Start des Backends eintragen). Schlägt das Schreiben fehl, bricht das Update NICHT ab (Exit-Code 0).
"""
from __future__ import annotations

import json
import sqlite3
import sys
from datetime import datetime, UTC

from common.state import write_values

from .config import DB_PATH


def write_state(entries: dict[str, str]) -> str:
    """Schreibt die Einträge in app_state und setzt last_update_at. Gibt den Zeitstempel zurück."""
    now = datetime.now(UTC).isoformat()
    values = {**entries, "last_update_at": now}
    conn = sqlite3.connect(DB_PATH, timeout=15)
    try:
        with conn:
            write_values(conn, values)
    finally:
        conn.close()
    return now


def progress_entries(ui_state: str, status: str, message: str, step: str, percent: int) -> dict[str, str]:
    return {
        "last_update_ui_state": ui_state,
        "last_update_status": status,
        "last_update_ui_message": message,
        "last_update_progress_step": step,
        "last_update_progress_percent": str(percent),
    }


# Startet update.sh das Backend neu, gehoert es selbst zum Backend und endet mit dem Neustart. Das Ergebnis
# meldet dann das neu gestartete Backend (finish_pending): erst wenn es wirklich laeuft, heisst es "abgeschlossen".
K_PENDING = "update_pending_finish"
PENDING_STALE_SECONDS = 10 * 60


def set_pending(ui_state: str, status: str, message: str, step: str, percent: int) -> None:
    conn = sqlite3.connect(DB_PATH, timeout=15)
    try:
        with conn:
            write_values(conn, {K_PENDING: json.dumps({"ui_state": ui_state, "status": status, "message": message,
                                                      "step": step, "percent": percent,
                                                      "at": datetime.now(UTC).isoformat()})})
    finally:
        conn.close()


def finish_pending() -> bool:
    """Beim Start des Backends: vorgemerktes Update-Ergebnis eintragen. True, wenn eins da war."""
    conn = sqlite3.connect(DB_PATH, timeout=15)
    try:
        with conn:
            row = conn.execute("SELECT value FROM app_state WHERE key=?", (K_PENDING,)).fetchone()
            if not row or not row[0]:
                return False
            try:
                d = json.loads(row[0])
                at = datetime.fromisoformat(d.get("at", ""))
            except (ValueError, TypeError, AttributeError):
                d, at = {}, None
            ui_state, status = d.get("ui_state", "success"), d.get("status", "update erfolgreich")
            message, step = d.get("message", "Update abgeschlossen"), d.get("step", "Update abgeschlossen")
            if at is None or (datetime.now(UTC) - at).total_seconds() > PENDING_STALE_SECONDS:
                ui_state, status = "error", "update: neustart verspaetet"
                message = "Update installiert, die Weboberfläche ist danach aber erst verspätet wieder gestartet – siehe pi/logs/update.log"
                step = "Update mit Fehlern"
            write_values(conn, {**progress_entries(ui_state, status, message, step, int(d.get("percent", 100))),
                                "last_update_at": datetime.now(UTC).isoformat(), K_PENDING: ""})
        return True
    except sqlite3.Error:
        return False
    finally:
        conn.close()


def main(argv: list[str]) -> int:
    pending = len(argv) > 1 and argv[1] == "--pending"
    args = argv[2:] if pending else argv[1:]
    if len(args) != 5:
        print("Aufruf: python -m backend.update_state [--pending] <ui_state> <status> <ui_message> <progress_step> <progress_percent>", file=sys.stderr)
        return 2
    ui_state, status, message, step, percent = args
    try:
        if pending:
            set_pending(ui_state, status, message, step, int(percent))
        else:
            write_state(progress_entries(ui_state, status, message, step, int(percent)))
    except (sqlite3.Error, ValueError, OSError) as exc:
        print(f"update_state: {exc}", file=sys.stderr)
    return 0  # das Update selbst soll nie an der Statusmeldung scheitern


if __name__ == "__main__":
    sys.exit(main(sys.argv))
