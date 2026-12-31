from __future__ import annotations

import fcntl
import hashlib
import json
import os
import time
from contextlib import contextmanager
from datetime import datetime, UTC
from pathlib import Path

import httpx
from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse

from common.state import read_keys, write_values

from .config import PI_ROOT
from .database import db_cursor

router = APIRouter(prefix="/api/v1/esp-firmware", tags=["esp-firmware"])

GITHUB_OWNER = os.getenv("WAGE_GITHUB_OWNER", "ItIsYe")
GITHUB_REPO = os.getenv("WAGE_GITHUB_REPO", "wage")
RELEASE_TAG = os.getenv("WAGE_ESP_RELEASE_TAG", "esp32-latest")
GITHUB_API_BASE = "https://api.github.com"
GITHUB_REQUEST_TIMEOUT = 15.0

CACHE_DIR = PI_ROOT / "firmware_cache"
MANIFEST_CACHE_PATH = CACHE_DIR / "manifest.json"
FIRMWARE_CACHE_PATH = CACHE_DIR / "firmware.bin"
# Beschreibt, welche firmware.bin tatsächlich im Cache liegt (Version + Prüfsummen). Das Manifest allein
# reicht nicht: GET /manifest legt es auch ohne Firmware im Cache ab.
FIRMWARE_META_PATH = CACHE_DIR / "firmware_meta.json"
LOCK_PATH = CACHE_DIR / "sync.lock"
# Läuft schon ein Sync (Cron, Oberfläche, Waage), wird so lange gewartet statt sofort 409 zu melden.
# Sonst brach das Update der Waage ab, wenn zufällig gleichzeitig der Cron lief. Kleiner als der
# Sync-Timeout der Waage (60 s).
LOCK_WAIT_SECONDS = 45


def _ensure_cache_dir() -> None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)


@contextmanager
def _sync_lock():
    """Verhindert parallele Syncs (Cron + Button + ESP, mehrere Worker) auf dieselben Dateien."""
    _ensure_cache_dir()
    with open(LOCK_PATH, "w") as lock:
        deadline = time.monotonic() + LOCK_WAIT_SECONDS
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise HTTPException(status_code=409, detail="Firmware-Sync läuft bereits")
                time.sleep(0.5)
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def _release_url() -> str:
    return f"{GITHUB_API_BASE}/repos/{GITHUB_OWNER}/{GITHUB_REPO}/releases/tags/{RELEASE_TAG}"


def _find_asset(assets: list[dict], name: str) -> dict | None:
    for asset in assets:
        if asset.get("name") == name:
            return asset
    return None


def _fetch_release() -> dict:
    try:
        resp = httpx.get(_release_url(), timeout=GITHUB_REQUEST_TIMEOUT, headers={"Accept": "application/vnd.github+json"})
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=f"GitHub nicht erreichbar: {exc}") from exc
    if resp.status_code == 404:
        raise HTTPException(status_code=404, detail=f"Kein Release mit Tag '{RELEASE_TAG}' gefunden")
    if resp.status_code != 200:
        raise HTTPException(status_code=502, detail=f"GitHub API Fehler ({resp.status_code})")
    return resp.json()


def _download_asset(asset: dict, dest: Path) -> None:
    """Lädt in eine Temp-Datei und ersetzt dest atomar; bei Fehlern bleibt keine halbe Datei zurück."""
    url = asset.get("browser_download_url")
    if not url:
        raise HTTPException(status_code=502, detail="Asset-URL fehlt im Release")
    tmp = dest.with_suffix(dest.suffix + f".{os.getpid()}.tmp")
    try:
        with httpx.stream("GET", url, timeout=GITHUB_REQUEST_TIMEOUT, follow_redirects=True) as resp:
            if resp.status_code != 200:
                raise HTTPException(status_code=502, detail=f"Download fehlgeschlagen ({resp.status_code})")
            with open(tmp, "wb") as f:
                for chunk in resp.iter_bytes(chunk_size=65536):
                    f.write(chunk)
        tmp.replace(dest)
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=f"Download fehlgeschlagen: {exc}") from exc
    finally:
        tmp.unlink(missing_ok=True)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            digest.update(chunk)
    return digest.hexdigest()


def _read_json(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text())
    except (json.JSONDecodeError, OSError):
        return None
    return data if isinstance(data, dict) else None


def _write_meta(manifest: dict, sha256: str) -> None:
    tmp = FIRMWARE_META_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps({"version": manifest.get("version", ""), "sha256": sha256}))
    tmp.replace(FIRMWARE_META_PATH)


def _record_check(manifest: dict) -> None:
    now = datetime.now(UTC).isoformat()
    with db_cursor() as (_, cur):
        write_values(cur, {"esp_firmware_last_check_at": now,
                           "esp_firmware_latest_version": str(manifest.get("version", ""))})


@router.get("/manifest")
def get_manifest(refresh: bool = False):
    """Liefert das Manifest der aktuellsten ESP-Firmware (Version, SHA256, etc.).

    Lädt das Manifest bei Bedarf frisch von GitHub Releases, sonst aus dem lokalen Cache,
    damit nicht bei jedem ESP-Poll ein GitHub-Request nötig ist.
    """
    cached = _read_json(MANIFEST_CACHE_PATH)
    if not refresh and cached is not None:
        return cached

    _ensure_cache_dir()
    release = _fetch_release()
    manifest_asset = _find_asset(release.get("assets", []), "manifest.json")
    if not manifest_asset:
        raise HTTPException(status_code=502, detail="manifest.json fehlt im Release")

    # Frisches Manifest nur dann in den Cache legen, wenn dort noch keins liegt. Sonst gehoert das
    # gecachte Manifest zur gecachten firmware.bin (siehe /sync) und darf nicht ersetzt werden,
    # sonst passen Version/Pruefsumme und Firmware nicht mehr zusammen.
    tmp = CACHE_DIR / "manifest.json.check"
    try:
        _download_asset(manifest_asset, tmp)
        manifest = _read_json(tmp)
        if manifest is None:
            raise HTTPException(status_code=502, detail="Manifest ungültig")
        if cached is None:
            tmp.replace(MANIFEST_CACHE_PATH)
    finally:
        tmp.unlink(missing_ok=True)

    _record_check(manifest)
    return manifest


@router.get("/cache")
def cache_status():
    """Welche Firmware liegt tatsächlich im Cache? (für den Cron-Sync)"""
    meta = _read_json(FIRMWARE_META_PATH)
    has_bin = FIRMWARE_CACHE_PATH.exists()
    return {
        "has_firmware": bool(meta and has_bin),
        "version": (meta or {}).get("version", ""),
        "sha256": (meta or {}).get("sha256", ""),
    }


def _cached_sync_result() -> dict | None:
    """Ergebnis für /sync aus dem Cache, wenn Firmware, Manifest und Prüfsumme zusammenpassen."""
    meta = _read_json(FIRMWARE_META_PATH) or {}
    manifest = _read_json(MANIFEST_CACHE_PATH)
    if not manifest or not FIRMWARE_CACHE_PATH.exists():
        return None
    expected = str(manifest.get("sha256", "")).strip().lower()
    if not expected or meta.get("sha256") != expected or _sha256(FIRMWARE_CACHE_PATH) != expected:
        return None
    return {"ok": True, "manifest": manifest, "sha256": expected, "cached": True, "offline": True}


@router.post("/sync")
def sync_firmware():
    """Lädt Manifest + firmware.bin frisch von GitHub Releases, prüft die SHA256-Summe gegen das Manifest
    und legt beides erst nach erfolgreicher Prüfung im Cache ab.

    Wird vom Pi-Webinterface (Button), vom Cron und vom ESP selbst aufgerufen; danach holt der ESP
    /api/v1/esp-firmware/latest.bin vom Pi, ohne selbst GitHub erreichen zu müssen.
    """
    with _sync_lock():
        try:
            release = _fetch_release()
        except HTTPException as exc:
            # Ohne Internet (AP-Modus ohne LAN/Stick) mit der zuletzt geladenen, geprüften Firmware weiterarbeiten
            cached = _cached_sync_result()
            if exc.status_code == 502 and cached is not None:
                return cached
            raise
        assets = release.get("assets", [])
        manifest_asset = _find_asset(assets, "manifest.json")
        firmware_asset = _find_asset(assets, "firmware.bin")
        if not manifest_asset or not firmware_asset:
            raise HTTPException(status_code=502, detail="Release unvollständig (manifest.json oder firmware.bin fehlt)")

        _ensure_cache_dir()
        new_manifest = CACHE_DIR / "manifest.json.new"
        new_firmware = CACHE_DIR / "firmware.bin.new"
        try:
            _download_asset(manifest_asset, new_manifest)
            manifest = _read_json(new_manifest)
            if manifest is None:
                raise HTTPException(status_code=502, detail="Manifest ungültig")
            expected = str(manifest.get("sha256", "")).strip().lower()
            meta = _read_json(FIRMWARE_META_PATH) or {}
            if expected and meta.get("sha256") == expected and FIRMWARE_CACHE_PATH.exists() and _sha256(FIRMWARE_CACHE_PATH) == expected:
                # Diese Firmware liegt schon im Cache (z.B. Oberflaeche und ESP synchronisieren nacheinander):
                # nicht erneut von GitHub laden.
                new_manifest.replace(MANIFEST_CACHE_PATH)
                _write_meta(manifest, expected)
                _record_check(manifest)
                return {"ok": True, "manifest": manifest, "sha256": expected, "cached": True}
            _download_asset(firmware_asset, new_firmware)
            sha256 = _sha256(new_firmware)
            if expected and expected != sha256:
                raise HTTPException(status_code=502, detail="SHA256 der Firmware passt nicht zum Manifest (Download beschädigt?)")
            # Erst nach erfolgreicher Prüfung austauschen: Firmware und Manifest bleiben zusammenpassend.
            new_firmware.replace(FIRMWARE_CACHE_PATH)
            new_manifest.replace(MANIFEST_CACHE_PATH)
        finally:
            new_manifest.unlink(missing_ok=True)
            new_firmware.unlink(missing_ok=True)

        _write_meta(manifest, sha256)
        _record_check(manifest)
        return {"ok": True, "manifest": manifest, "sha256": sha256}


OTA_DOWNLOAD_GUARD_SECONDS = 600   # laengstens so lange darf der Download dauern
OTA_FLASH_GUARD_SECONDS = 180      # Flashen, Neustart und Wiederverbinden der Waage


def _mark_ota_active(seconds: int) -> None:
    until = datetime.fromtimestamp(time.time() + seconds, UTC).isoformat()
    try:
        with db_cursor() as (_, cur):
            write_values(cur, {"esp_ota_active_until": until})
    except Exception:
        pass


@router.get("/latest.bin")
def get_latest_bin():
    """Streamt die zwischengespeicherte Firmware an den ESP32 (zuvor /sync aufrufen)."""
    if not FIRMWARE_CACHE_PATH.exists():
        raise HTTPException(status_code=404, detail="Keine Firmware im Cache – zuerst /sync aufrufen")

    # Netzwerkdienst: waehrend die Waage die Firmware laedt (und danach neu startet), wartet eine
    # AP-Aenderung - ein AP-Neustart mitten im Update liesse es scheitern
    _mark_ota_active(OTA_DOWNLOAD_GUARD_SECONDS)

    size = FIRMWARE_CACHE_PATH.stat().st_size
    meta = _read_json(FIRMWARE_META_PATH)

    def iterfile():
        sent = 0
        try:
            with open(FIRMWARE_CACHE_PATH, "rb") as f:
                while chunk := f.read(65536):
                    sent += len(chunk)
                    yield chunk
        finally:
            _mark_ota_active(OTA_FLASH_GUARD_SECONDS)
            if sent == size:
                _record_install((meta or {}).get("version", ""))

    headers = {"Content-Length": str(size), "Content-Disposition": "attachment; filename=firmware.bin"}
    if meta:
        headers["X-Firmware-SHA256"] = str(meta.get("sha256", ""))
    return StreamingResponse(iterfile(), media_type="application/octet-stream", headers=headers)


def _record_install(version: str) -> None:
    """Merkt, welche Version zuletzt vollständig an die Waage ging. Meldet die Waage danach dauerhaft eine
    andere Version, wurde das Update zurückgenommen (Probezeit nicht bestanden oder Knopf an der Waage)."""
    try:
        with db_cursor() as (_, cur):
            write_values(cur, {"esp_ota_installed_version": str(version),
                               "esp_ota_installed_at": datetime.now(UTC).isoformat()})
    except Exception:
        pass


@router.get("/last-install")
def last_install():
    """Zuletzt an die Waage ausgelieferte Firmware (für die Firmware-Seite)."""
    with db_cursor() as (conn, _):
        rows = read_keys(conn, ("esp_ota_installed_version", "esp_ota_installed_at"))
    return {"version": rows.get("esp_ota_installed_version", ""), "at": rows.get("esp_ota_installed_at", "")}
