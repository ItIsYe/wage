import sqlite3
from contextlib import contextmanager
from datetime import datetime, UTC

from common.state import read_int

from .config import DB_PATH


def utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


def get_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=15, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA cache_size=-8000")    # 8MB Cache
    conn.execute("PRAGMA temp_store=MEMORY")   # Temp-Tabellen im RAM
    conn.execute("PRAGMA synchronous=NORMAL")  # Schneller als FULL, sicherer als OFF
    return conn


def init_db() -> None:
    conn = get_connection()
    try:
        # WAL ist eine Eigenschaft der Datenbankdatei und bleibt erhalten; einmal setzen genuegt
        # (vorher bei jeder Verbindung, also bei jeder API-Anfrage).
        conn.execute("PRAGMA journal_mode=WAL")
        with conn:  # Transaktion; schliesst die Verbindung NICHT
            _init_schema(conn)
    finally:
        conn.close()


def _init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS persons (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            created_at TEXT NOT NULL,
            tags TEXT DEFAULT '',
            note TEXT DEFAULT ''
        );

        CREATE TABLE IF NOT EXISTS devices (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            device_id TEXT NOT NULL UNIQUE,
            firmware_version TEXT,
            last_seen_at TEXT,
            last_boot_id INTEGER,
            last_queue_depth INTEGER,
            last_ip TEXT
        );

        CREATE TABLE IF NOT EXISTS runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            device_id TEXT NOT NULL,
            boot_id TEXT NOT NULL,
            run_number INTEGER NOT NULL,
            event_id TEXT NOT NULL,
            time_ms INTEGER NOT NULL,
            start_weight_g REAL NOT NULL,
            min_weight_g REAL,
            start_drop_threshold_g REAL,
            stop_rise_threshold_g REAL,
            status TEXT NOT NULL,
            firmware_version TEXT NOT NULL,
            queue_depth INTEGER,
            received_at TEXT NOT NULL,
            person_id INTEGER,
            person_name TEXT,
            note TEXT DEFAULT '',
            UNIQUE(device_id, event_id),
            FOREIGN KEY(person_id) REFERENCES persons(id) ON DELETE SET NULL
        );

        CREATE TABLE IF NOT EXISTS app_state (
            key TEXT PRIMARY KEY,
            value TEXT
        );

        -- Wer war wann aktiv? Laeufe aus der Warteschlange der Waage kommen verspaetet an und werden
        -- der Person zur MESSZEIT zugeordnet (siehe api_runs._person_at).
        CREATE TABLE IF NOT EXISTS person_activations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            person_id INTEGER NOT NULL,
            activated_at TEXT NOT NULL,
            FOREIGN KEY(person_id) REFERENCES persons(id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_person_activations_at ON person_activations(activated_at);

        CREATE INDEX IF NOT EXISTS idx_runs_received_at ON runs(received_at DESC);
        CREATE INDEX IF NOT EXISTS idx_runs_person_id ON runs(person_id);
        CREATE INDEX IF NOT EXISTS idx_runs_status ON runs(status);
        CREATE INDEX IF NOT EXISTS idx_runs_boot_run ON runs(device_id, boot_id, run_number);
        """
    )
    # Migration: neue Spalten für bestehende DBs ergänzen
    existing_cols = {row[1] for row in conn.execute("PRAGMA table_info(runs)").fetchall()}  # [1] = Name
    for col, typedef in [
        ("min_weight_g", "REAL"),
        ("start_drop_threshold_g", "REAL"),
        ("stop_rise_threshold_g", "REAL"),
        ("measured_at", "TEXT"),
    ]:
        if col not in existing_cols:
            try:
                conn.execute(f"ALTER TABLE runs ADD COLUMN {col} {typedef}")
            except sqlite3.OperationalError:
                pass
    dev_cols = {row[1] for row in conn.execute("PRAGMA table_info(devices)").fetchall()}  # [1] = Name
    if "last_ip" not in dev_cols:
        try:
            conn.execute("ALTER TABLE devices ADD COLUMN last_ip TEXT")
        except sqlite3.OperationalError:
            pass
    # Boot-ID laut Heartbeat (aktueller Start der Waage); last_boot_id setzen auch nachgereichte Laeufe
    if "hb_boot_id" not in dev_cols:
        try:
            conn.execute("ALTER TABLE devices ADD COLUMN hb_boot_id INTEGER")
        except sqlite3.OperationalError:
            pass
    per_cols = {row[1] for row in conn.execute("PRAGMA table_info(persons)").fetchall()}  # [1] = Name
    for col, typedef in [("tags", "TEXT DEFAULT ''"), ("note", "TEXT DEFAULT ''")]:
        if col not in per_cols:
            try:
                conn.execute(f"ALTER TABLE persons ADD COLUMN {col} {typedef}")
            except sqlite3.OperationalError:
                pass
    conn.execute("INSERT OR IGNORE INTO persons (id, name, created_at) VALUES (1, 'Unbekannt', ?)", (utc_now_iso(),))
    conn.execute("UPDATE runs SET measured_at=received_at WHERE measured_at IS NULL")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_runs_measured_at ON runs(measured_at)")
    conn.execute("INSERT OR IGNORE INTO app_state (key, value) VALUES ('active_person_id', '1')")
    conn.execute("INSERT OR IGNORE INTO app_state (key, value) VALUES ('led_status', 'init')")
    conn.execute("INSERT OR IGNORE INTO app_state (key, value) VALUES ('oled_status', 'init')")
    conn.execute("INSERT OR IGNORE INTO app_state (key, value) VALUES ('last_event', 'startup')")
    # Historie beginnt mit der aktuell aktiven Person ("schon immer"), damit auch Laeufe aus der Zeit
    # vor dieser Migration eine Zuordnung finden.
    if conn.execute("SELECT COUNT(*) FROM person_activations").fetchone()[0] == 0:
        pid = read_int(conn, "active_person_id", 1)
        if conn.execute("SELECT 1 FROM persons WHERE id=?", (pid,)).fetchone() is None:
            pid = 1
        conn.execute("INSERT INTO person_activations (person_id, activated_at) VALUES (?, '1970-01-01T00:00:00+00:00')", (pid,))


@contextmanager
def connection():
    """Verbindung fuer einen Block: am Ende Commit (bei Fehler Rollback) und immer geschlossen.
    Ersetzt das vielfach kopierte get_connection() / try / finally close()."""
    conn = get_connection()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@contextmanager
def db_cursor():
    conn = get_connection()
    cur = conn.cursor()
    try:
        yield conn, cur
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
