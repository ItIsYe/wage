"""Sicherung der Datenbank (Laeufe, Personen, Einstellungen) - auch ausserhalb der SD-Karte.

Bisher gab es nur die Kopien von update.sh in pi/data/backups, also auf derselben SD-Karte: faellt sie aus, ist alles
weg. Jetzt:
- Herunterladen (Handy/Laptop) und Sichern auf einen USB-Stick (wird unter /media eingehaengt),
- automatisch einmal am Tag (beim Start des Pi und danach alle 6 h geprueft): lokal und, falls ein USB-Stick steckt,
  auch dort,
- Wiederherstellen aus einer heruntergeladenen Sicherung (vorher wird der aktuelle Stand lokal gesichert).

WLAN-Passwoerter stehen nicht in der Datenbank (pi/data/secrets.json), also auch in keiner Sicherung - ausser beim
ausdruecklichen Herunterladen "mit Passwoertern" (fuer eine neue SD-Karte): dann stehen sie nur in dieser einen
heruntergeladenen Datei (app_state backup_secrets). Beim Wiederherstellen werden sie wieder nach secrets.json gelegt.

Kopiert wird immer ueber die SQLite-Backup-Schnittstelle: im WAL-Modus stehen die neuesten Laeufe evtl. noch in der
-wal-Datei und fehlten in einer einfachen Dateikopie.
"""
from __future__ import annotations

import asyncio
import contextlib
import fcntl
import json
import os
import re
import sqlite3
import tempfile
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel

from common import secretstore
from common.runtime import seconds_since
from common.state import read_keys, write_values
from network import settings as net

from .config import DATA_DIR, DB_PATH
from .database import connection, utc_now_iso

router = APIRouter(prefix="/api/v1/system/backup", tags=["backup"])

BACKUP_DIR = DATA_DIR / "backups"
USB_ROOTS = (Path("/media"), Path("/mnt"))
USB_FOLDER = "wage-backups"
KEEP_LOCAL = 10            # wie update.sh
KEEP_USB = 30
AUTO_EVERY_HOURS = 20      # "einmal am Tag", auch wenn der Pi zu wechselnden Zeiten laeuft
AUTO_CHECK_SECONDS = 6 * 3600
AUTO_RETRY_SECONDS = 3600  # nach einem Fehler: in etwa einer Stunde erneut versuchen (nicht erst nach 20 h)
AUTO_FIRST_DELAY_SECONDS = 180  # erst wenn nach dem Booten alles laeuft (keine zusaetzliche Last beim Start)
MAX_RESTORE_BYTES = 500 * 1024 * 1024
NAME_RE = re.compile(r"^wage_pi_[A-Za-z0-9_]+\.sqlite3$")
REQUIRED_TABLES = {"runs", "persons", "app_state"}
K_AUTO_AT, K_AUTO_RESULT = "backup_auto_at", "backup_auto_result"   # letzter Versuch und sein Ergebnis
K_AUTO_OK_AT = "backup_auto_ok_at"                                         # letzte erfolgreiche Sicherung
K_BACKUP_SECRETS = "backup_secrets"     # nur in "mit Passwoertern" heruntergeladenen Dateien


def _stamp() -> str:
    return datetime.now().strftime("%Y%m%d_%H%M%S")


def snapshot(target: Path) -> Path:
    """Konsistente Kopie der laufenden Datenbank nach target."""
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".part")
    src = sqlite3.connect(DB_PATH, timeout=15)
    try:
        dst = sqlite3.connect(tmp)
        try:
            src.backup(dst)
            dst.execute("PRAGMA journal_mode=DELETE")   # eine einzige Datei (ohne -wal daneben)
        finally:
            dst.close()
    finally:
        src.close()
    os.replace(tmp, target)
    return target


def _prune(folder: Path, keep: int) -> None:
    files = sorted(folder.glob("wage_pi_*.sqlite3"), key=lambda p: p.stat().st_mtime, reverse=True)
    for old in files[keep:]:
        try:
            old.unlink()
        except OSError:
            pass


def usb_targets() -> list[dict]:
    """Beschreibbare USB-Sticks/-Platten: Geraet /dev/sd* (USB-Speicher; die SD-Karte ist /dev/mmcblk*), eingehaengt
    unter /media (automatisch vom Desktop) oder /mnt. Netzlaufwerke und Systempartitionen zaehlen nicht."""
    found = []
    try:
        mounts = Path("/proc/mounts").read_text().splitlines()
    except OSError:
        mounts = []
    for line in mounts:
        parts = line.split()
        if len(parts) < 3:
            continue
        if not parts[0].startswith("/dev/sd"):
            continue
        mount = Path(parts[1].replace("\\040", " "))
        if not any(mount.is_relative_to(root) and mount != root for root in USB_ROOTS):
            continue
        if not os.access(mount, os.W_OK):
            continue
        try:
            st = os.statvfs(mount)
            free_gb = round(st.f_bavail * st.f_frsize / 1e9, 1)
        except OSError:
            free_gb = None
        found.append({"path": str(mount), "label": mount.name, "free_gb": free_gb, "fs": parts[2]})
    return found


def _usb_dir(path: str | None) -> Path:
    targets = usb_targets()
    if not targets:
        raise HTTPException(status_code=400, detail="Kein USB-Stick gefunden (eingesteckt und eingehängt?).")
    chosen = next((t for t in targets if t["path"] == path), None) if path else targets[0]
    if chosen is None:
        raise HTTPException(status_code=400, detail="Dieser USB-Stick ist nicht (mehr) eingehängt.")
    return Path(chosen["path"]) / USB_FOLDER


def _list(folder: Path) -> list[dict]:
    try:
        files = sorted(folder.glob("wage_pi_*.sqlite3"), key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        return []
    return [{"name": f.name, "size_kb": round(f.stat().st_size / 1024), "at": datetime.fromtimestamp(f.stat().st_mtime).isoformat()}
            for f in files]


def _state(keys) -> dict:
    with connection() as conn:
        return read_keys(conn, keys)


def _put_state(values: dict) -> None:
    with connection() as conn:
        write_values(conn, values)


def auto_backup(force: bool = False) -> str | None:
    """Tagessicherung: lokal und, wenn ein USB-Stick steckt, auch dort. Nur ein Prozess gleichzeitig (das Backend
    laeuft mit mehreren Workern). Rueckgabe: Ergebnis-Text oder None (nicht faellig / laeuft schon)."""
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    with open(BACKUP_DIR / ".auto.lock", "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return None
        if not force and not _auto_due():
            return None
        name = f"wage_pi_auto_{_stamp()}.sqlite3"
        parts = []
        try:
            snapshot(BACKUP_DIR / name)
            _prune(BACKUP_DIR, KEEP_LOCAL)
            parts.append("lokal")
            for target in usb_targets()[:1]:
                folder = Path(target["path"]) / USB_FOLDER
                snapshot(folder / name)
                _prune(folder, KEEP_USB)
                parts.append(f"USB-Stick „{target['label']}“")
            result = f"gesichert ({', '.join(parts)})"
        except (OSError, sqlite3.Error) as exc:
            result = f"Fehler: {exc}" + (f" (gesichert: {', '.join(parts)})" if parts else "")
        now = utc_now_iso()
        values = {K_AUTO_AT: now, K_AUTO_RESULT: result}
        if not result.startswith("Fehler"):
            values[K_AUTO_OK_AT] = now                 # nur eine gelungene Sicherung zaehlt fuer "heute schon gesichert"
        _put_state(values)
        return result


def _auto_due() -> bool:
    """Faellig, wenn seit der letzten GELUNGENEN Sicherung 20 h vergangen sind. Nach einem Fehler wird nach etwa
    einer Stunde erneut versucht (vorher zaehlte auch ein Fehlversuch als "heute gesichert")."""
    st = _state((K_AUTO_AT, K_AUTO_RESULT, K_AUTO_OK_AT))
    ok_at = st.get(K_AUTO_OK_AT) or (st.get(K_AUTO_AT) if st.get(K_AUTO_RESULT, "").startswith("gesichert") else "")
    ok_age = seconds_since(ok_at)
    if ok_age is not None and 0 <= ok_age < AUTO_EVERY_HOURS * 3600:
        return False
    try_age = seconds_since(st.get(K_AUTO_AT))
    return not (try_age is not None and 0 <= try_age < AUTO_RETRY_SECONDS)


async def auto_backup_loop() -> None:
    """Hintergrundaufgabe des Backends: kurz nach dem Start, danach alle 6 h pruefen, ob die Tagessicherung faellig ist
    (nach einem Fehler schon nach etwa einer Stunde)."""
    await asyncio.sleep(AUTO_FIRST_DELAY_SECONDS)
    while True:
        failed = False
        try:
            await asyncio.to_thread(auto_backup)
            failed = _state((K_AUTO_RESULT,)).get(K_AUTO_RESULT, "").startswith("Fehler")
        except Exception as exc:          # die Sicherung darf das Backend nie stoeren
            print(f"backup: {exc}", flush=True)
        await asyncio.sleep(AUTO_RETRY_SECONDS if failed else AUTO_CHECK_SECONDS)


@router.get("")
def backup_overview():
    state = _state((K_AUTO_AT, K_AUTO_RESULT, K_AUTO_OK_AT))
    usb = usb_targets()
    return {
        "local": _list(BACKUP_DIR),
        "usb": [{**t, "backups": _list(Path(t["path"]) / USB_FOLDER)[:5]} for t in usb],
        "auto_at": state.get(K_AUTO_AT, ""),
        "auto_result": state.get(K_AUTO_RESULT, ""),
        "auto_ok_at": state.get(K_AUTO_OK_AT, ""),
    }


def _remove(path: str) -> None:
    try:
        os.unlink(path)
    except OSError:
        pass


def _embed_secrets(path: Path) -> bool:
    """WLAN-Passwoerter in eine heruntergeladene Kopie legen (nie in die laufende Datenbank)."""
    data = secretstore.load(secretstore.path_for_db(DB_PATH))
    if not any(isinstance(data.get(name), dict) for name in secretstore.SECTIONS):
        return False
    with contextlib.closing(sqlite3.connect(path)) as conn:
        write_values(conn, {K_BACKUP_SECRETS: json.dumps(data, ensure_ascii=False)})
        conn.commit()
    return True


@router.get("/download")
def backup_download(background: BackgroundTasks, with_secrets: bool = False):
    """Aktueller Stand als Datei (Herunterladen auf Handy/Laptop). with_secrets: mit den WLAN-Passwoertern (fuer eine
    neue SD-Karte; die Datei dann gut aufbewahren)."""
    fd, tmp = tempfile.mkstemp(prefix="wage-backup-", suffix=".sqlite3")     # 0600, wird nach dem Senden geloescht
    os.close(fd)
    try:
        snapshot(Path(tmp))
        suffix = "_mit_passwoertern" if with_secrets and _embed_secrets(Path(tmp)) else ""
    except BaseException:
        _remove(tmp)
        raise
    background.add_task(_remove, tmp)
    return FileResponse(tmp, media_type="application/vnd.sqlite3", filename=f"wage_pi_{_stamp()}{suffix}.sqlite3")


@router.get("/file/{name}")
def backup_file(name: str):
    """Eine der lokalen Sicherungen herunterladen."""
    if not NAME_RE.match(name) or not (BACKUP_DIR / name).is_file():
        raise HTTPException(status_code=404, detail="Sicherung nicht gefunden.")
    return FileResponse(BACKUP_DIR / name, media_type="application/vnd.sqlite3", filename=name)


class UsbIn(BaseModel):
    path: str | None = None


@router.post("/local")
def backup_local():
    target = snapshot(BACKUP_DIR / f"wage_pi_{_stamp()}.sqlite3")
    _prune(BACKUP_DIR, KEEP_LOCAL)
    return {"ok": True, "message": f"Gesichert: {target.name} (auf der SD-Karte)"}


@router.post("/usb")
def backup_usb(payload: UsbIn | None = None):
    folder = _usb_dir(payload.path if payload else None)
    try:
        target = snapshot(folder / f"wage_pi_{_stamp()}.sqlite3")
        _prune(folder, KEEP_USB)
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"Schreiben auf den USB-Stick fehlgeschlagen: {exc}") from exc
    return {"ok": True, "message": f"Auf den USB-Stick gesichert: {folder.name}/{target.name}"}


def check_backup_file(path: Path) -> str | None:
    """Fehlermeldung oder None, wenn die Datei eine brauchbare wage-Datenbank ist."""
    try:
        with path.open("rb") as f:
            if f.read(16) != b"SQLite format 3\x00":
                return "Das ist keine SQLite-Datenbank."
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                return "Die Sicherung ist beschädigt (integrity_check)."
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        finally:
            conn.close()
    except (OSError, sqlite3.Error) as exc:
        return f"Die Datei lässt sich nicht lesen: {exc}"
    missing = REQUIRED_TABLES - tables
    return f"Keine wage-Sicherung (es fehlen: {', '.join(sorted(missing))})." if missing else None


@router.post("/restore")
async def backup_restore(request: Request):
    """Sicherung einspielen (Dateiinhalt als Body). Vorher wird der aktuelle Stand lokal gesichert."""
    try:
        announced = int(request.headers.get("content-length") or 0)
    except ValueError:
        announced = 0
    if announced > MAX_RESTORE_BYTES:            # gar nicht erst in den Speicher lesen
        raise HTTPException(status_code=413, detail="Datei zu groß.")
    body = await request.body()
    if not body:
        raise HTTPException(status_code=400, detail="Keine Datei erhalten.")
    if len(body) > MAX_RESTORE_BYTES:
        raise HTTPException(status_code=413, detail="Datei zu groß.")
    fd, tmp = tempfile.mkstemp(prefix="wage-restore-", suffix=".sqlite3")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(body)
        error = check_backup_file(Path(tmp))
        if error:
            raise HTTPException(status_code=400, detail=error)
        result = await asyncio.to_thread(_restore_from, Path(tmp))
    finally:
        _remove(tmp)
    return {"ok": True, "message": result}


def _restore_from(path: Path) -> str:
    from .config_migration import ensure_config_defaults
    from .database import init_db
    safety = snapshot(BACKUP_DIR / f"wage_pi_vor_wiederherstellung_{_stamp()}.sqlite3")
    _prune(BACKUP_DIR, KEEP_LOCAL)
    src = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        dst = sqlite3.connect(DB_PATH, timeout=30)
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()
    init_db()                    # neuere Spalten/Tabellen ergaenzen, falls die Sicherung aelter ist
    note = _restore_secrets()
    ensure_config_defaults()     # verschiebt auch Passwoerter aelterer Sicherungen und bereinigt die Datei
    return f"Wiederhergestellt. Der vorige Stand liegt als {safety.name} in den lokalen Sicherungen.{note}"


def _restore_secrets() -> str:
    """WLAN-Passwoerter nach dem Einspielen: aus einer Sicherung "mit Passwoertern" nach secrets.json (deren Stand
    gilt), Sicherungen aelterer Versionen (Passwoerter in der Datenbank) verschiebt ensure_config_defaults(). Eine
    Sicherung ohne Passwoerter behaelt die bisherigen dieses Pi. Rueckgabe: Hinweis fuer die Meldung."""
    with connection() as conn:
        raw = read_keys(conn, (K_BACKUP_SECRETS,)).get(K_BACKUP_SECRETS)
        if raw is None:
            return ""
        try:
            data = json.loads(raw)
        except ValueError:
            data = None
        if isinstance(data, dict):
            try:
                secretstore.update(secretstore.path_for_db(DB_PATH),
                                   lambda cur: secretstore.merged(cur, data, prefer_incoming=True))
            except OSError as exc:
                # Passwoerter bleiben in der Datenbank, bis sie geschrieben werden koennen - nichts geht verloren
                return f" Achtung: WLAN-Passwörter konnten nicht übernommen werden ({exc})."
        conn.execute("DELETE FROM app_state WHERE key=?", (K_BACKUP_SECRETS,))
        write_values(conn, {net.K_VACUUM: "1"})
    return " WLAN-Passwörter aus der Sicherung übernommen." if isinstance(data, dict) else ""
