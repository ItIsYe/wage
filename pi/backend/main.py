import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, UTC
import sqlite3

try:
    import uvloop
    uvloop.install()
except ImportError:
    pass

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from .api_persons import list_persons, router as persons_router
from .api_runs import list_runs, router as runs_router
from .api_status import router as status_router
from .api_network_config import router as network_config_router
from .api_update import router as update_router
from .api_esp_firmware import router as esp_firmware_router
from .api_hardware_config import router as hardware_config_router, screen_router
from .api_stats import get_stats, router as stats_router
from .api_led_config import router as led_config_router
from .api_sound import router as sound_router
from .api_health import router as health_router
from .api_backup import auto_backup_loop, router as backup_router
from .activity import ActivityMiddleware
from .web_perf import WebPerfMiddleware
from .games_guard import GamesWifiGuard
from .api_esp_proxy import router as esp_proxy_router
from .api_scale import router as scale_router
from .api_mode import router as mode_router
from common.state import read_int, write_values

from .config import APP_VERSION, PI_ROOT
from .config_migration import ensure_config_defaults
from . import update_state
from .database import connection, init_db, db_cursor
from .schemas import DebugModeIn


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    ensure_config_defaults()
    update_state.finish_pending()     # Update hat das Backend neu gestartet: Ergebnis erst jetzt melden
    backup_task = asyncio.create_task(auto_backup_loop())   # Tagessicherung (lokal + USB-Stick)
    try:
        yield
    finally:
        backup_task.cancel()


app = FastAPI(title="wage-pi", version=APP_VERSION, lifespan=lifespan)
app.add_middleware(ActivityMiddleware)  # Bedienung im Browser zählt für Power-Save/Auto-Shutdown
app.add_middleware(WebPerfMiddleware)   # gzip + Browser-Cache fuer Seiten und Seiten-Dateien
app.add_middleware(GamesWifiGuard)      # zuletzt hinzugefuegt = laeuft zuerst: Spiele-WLAN gesperrt
app.mount("/static", StaticFiles(directory=str(PI_ROOT / "frontend" / "static")), name="static")
templates = Jinja2Templates(directory=str(PI_ROOT / "frontend" / "templates"))


_FAVICON = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">'
            '<text y=".9em" font-size="90">\u2696</text></svg>')


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    """Symbol fuer den Browser-Tab; die Waage-Seiten ueber den Proxy fragen sonst ins Leere (404)."""
    from fastapi.responses import Response
    return Response(content=_FAVICON, media_type="image/svg+xml",
                    headers={"Cache-Control": "max-age=86400"})


@app.get("/api/v1/health")
def health():
    try:
        with connection() as conn:
            conn.execute("SELECT 1")
        db_ok = True
    except sqlite3.Error:
        db_ok = False
    return {
        "ok": True,
        "service": "wage-pi",
        "version": APP_VERSION,
        "time": datetime.now(UTC).isoformat(),
        "database_ok": db_ok,
    }

app.include_router(runs_router)
app.include_router(persons_router)
app.include_router(status_router)
app.include_router(network_config_router)
app.include_router(update_router)
app.include_router(esp_firmware_router)
app.include_router(hardware_config_router)
app.include_router(screen_router)
app.include_router(stats_router)
app.include_router(led_config_router)
app.include_router(sound_router)
app.include_router(health_router)
app.include_router(backup_router)
app.include_router(scale_router)
app.include_router(mode_router)


@app.get("/config/leds", response_class=HTMLResponse)
async def page_led_config(request: Request):
    return templates.TemplateResponse(request, "led_config.html")


# Seiten mit Daten: die ersten Daten stehen gleich in der Seite (page_data), die Seite zeigt sie sofort an, ohne erst
# nach dem Laden der Skripte eine zweite Anfrage zu stellen - am Pi-Bildschirm spuerbar schneller. Fehlt etwas
# (Fehler beim Lesen), laedt die Seite wie bisher selbst nach.
def _page_data(build) -> dict | None:
    try:
        return build()
    except Exception:
        return None


@app.get("/stats", response_class=HTMLResponse)
def page_stats(request: Request):
    return templates.TemplateResponse(request, "stats.html", {"page_data": _page_data(lambda: {"stats": get_stats("all")})})
app.include_router(esp_proxy_router)


@app.get("/", response_class=HTMLResponse)
def dashboard_page(request: Request):
    return templates.TemplateResponse(request, "dashboard.html")


@app.get("/games", response_class=HTMLResponse)
def games_page(request: Request):
    return templates.TemplateResponse(request, "games.html")


@app.get("/runs/new", response_class=HTMLResponse)
async def page_run_new(request: Request):
    return templates.TemplateResponse(request, "run_new.html")


@app.get("/runs/{run_id}", response_class=HTMLResponse)
async def page_run_detail(request: Request, run_id: int):
    return templates.TemplateResponse(request, "run_detail.html", {"run_id": run_id})


@app.get("/runs", response_class=HTMLResponse)
def runs_page(request: Request):
    return templates.TemplateResponse(request, "runs.html", {"page_data": _page_data(
        lambda: {"runs": list_runs(limit=100, sort="id_desc"), "persons": list_persons()})})


@app.get("/persons", response_class=HTMLResponse)
def persons_page(request: Request):
    return templates.TemplateResponse(request, "persons.html", {"page_data": _page_data(lambda: {"persons": list_persons()})})


@app.get("/status", response_class=HTMLResponse)
def status_page(request: Request):
    return templates.TemplateResponse(request, "status.html")


@app.get("/ota", response_class=HTMLResponse)
async def page_ota(request: Request):
    return templates.TemplateResponse(request, "ota.html")


@app.post("/api/v1/system/restart-services")
def restart_services():
    """Startet den OLED-Dienst neu (OLED-Drehung/-Typ werden nur beim Start gelesen).
    Der LED-Dienst übernimmt Änderungen selbst innerhalb von ~1 s und wird nicht mehr neu gestartet."""
    import subprocess
    try:
        subprocess.Popen(
            ["sudo", "systemctl", "restart", "wage-pi-oled"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
        return {"ok": True}
    except Exception as e:
        return {"ok": False, "detail": str(e)}


KIOSK_SERVICE = "wage-pi-kiosk"
RESTART_SCRIPT = PI_ROOT / "scripts" / "restart_services.sh"


def _systemctl(*args: str, timeout: int = 10):
    import subprocess
    return subprocess.run(["sudo", "-n", "systemctl", *args], capture_output=True, text=True, timeout=timeout)


@app.get("/api/v1/system/kiosk")
def kiosk_state():
    """Läuft die Waage-Oberfläche (Kiosk-Browser) auf dem Pi-Bildschirm?"""
    import subprocess
    try:
        out = subprocess.run(["systemctl", "is-active", KIOSK_SERVICE], capture_output=True, text=True, timeout=5)
        state = out.stdout.strip() or "unknown"
    except (OSError, subprocess.SubprocessError):
        state = "unknown"
    return {"active": state == "active", "state": state}


@app.post("/api/v1/system/kiosk/stop")
def kiosk_stop():
    """Waage-Oberfläche auf dem Pi-Bildschirm beenden -> Pi-Desktop wird sichtbar.
    Zurück über das Desktop-Symbol "Waage-Oberfläche" oder POST /api/v1/system/kiosk/start."""
    try:
        proc = _systemctl("--no-block", "stop", KIOSK_SERVICE)
    except Exception as e:
        return {"ok": False, "message": str(e)}
    if proc.returncode != 0:
        return {"ok": False, "message": (proc.stderr or proc.stdout).strip() or "systemctl fehlgeschlagen"}
    return {"ok": True, "message": "Waage-Oberfläche wird beendet – der Pi-Desktop erscheint."}


@app.post("/api/v1/system/kiosk/start")
def kiosk_start():
    """Waage-Oberfläche auf dem Pi-Bildschirm (wieder) starten."""
    try:
        proc = _systemctl("--no-block", "start", KIOSK_SERVICE)
    except Exception as e:
        return {"ok": False, "message": str(e)}
    if proc.returncode != 0:
        return {"ok": False, "message": (proc.stderr or proc.stdout).strip() or "systemctl fehlgeschlagen"}
    return {"ok": True, "message": "Waage-Oberfläche wird auf dem Pi-Bildschirm gestartet."}


@app.post("/api/v1/system/restart-all")
def restart_all_services():
    """LEDs, OLED, Screen-Save und zuletzt das Backend neu starten (gleiches Skript wie auf dem Desktop).
    Das Backend ist danach einige Sekunden nicht erreichbar."""
    import subprocess
    try:
        subprocess.Popen(["bash", str(RESTART_SCRIPT)], start_new_session=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception as e:
        return {"ok": False, "message": str(e)}
    return {"ok": True, "message": "Dienste werden neu gestartet – die Seite lädt gleich neu."}


@app.get("/api/v1/system/debug-mode")
def get_debug_mode():
    with db_cursor() as (_, cur):
        return {"debug_mode": read_int(cur, "debug_mode", 0)}


@app.post("/api/v1/system/debug-mode")
def set_debug_mode(payload: DebugModeIn):
    val = "1" if payload.enabled else "0"
    with db_cursor() as (_, cur):
        write_values(cur, {"debug_mode": val})
    return {"ok": True, "debug_mode": int(val)}


@app.post("/api/v1/system/shutdown")
def system_shutdown():
    """Pi herunterfahren."""
    import subprocess
    try:
        # LED-Shutdown-Signal setzen
        with db_cursor() as (_, cur):
            write_values(cur, {"led_shutdown": "1"})
        subprocess.Popen(["sudo", "shutdown", "-h", "now"])
        return {"ok": True, "message": "Pi wird heruntergefahren..."}
    except Exception as e:
        return {"ok": False, "message": str(e)}


@app.post("/api/v1/system/reboot")
def system_reboot():
    """Pi neu starten."""
    import subprocess
    try:
        with db_cursor() as (_, cur):
            write_values(cur, {"led_shutdown": "1"})
        subprocess.Popen(["sudo", "reboot"])
        return {"ok": True, "message": "Pi wird neu gestartet..."}
    except Exception as e:
        return {"ok": False, "message": str(e)}

@app.get("/config", response_class=HTMLResponse)
def config_page(request: Request):
    return templates.TemplateResponse(request, "config.html")
