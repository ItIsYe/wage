"""Spieldienst wage-pi-games: Spielraum, Beitritt per Raumcode, Live-Verbindung zu Bildschirm und Handys.

- laeuft als eigener Prozess (Port 8001): haengt ein Spiel, laufen Waage und Oberflaeche weiter, und der
  Spielstand liegt an genau einer Stelle (die Waagen-Oberflaeche laeuft mit zwei Prozessen)
- der Pi-Bildschirm (Kiosk, localhost) ist der Spielleiter; Handys sind die Spieler
- aktiv nur im Spiele-Modus (common/mode.py); beim Verlassen wird der Raum geschlossen
- Spieler aus dem Waage-WLAN werden abgewiesen (es soll der Waage gehoeren)

Start: cd pi && python -m games.service
"""
from __future__ import annotations

import asyncio
import contextlib
import io
import ipaddress
import json
import os
import time
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from common import mode as mode_mod
from common.runtime import get_pi_addresses
from backend.database import get_connection, utc_now_iso

from . import catalog
from .rooms import JoinError, Room

STATIC = Path(__file__).resolve().parent / "static"
PORT = int(os.getenv("WAGE_GAMES_PORT", str(mode_mod.GAMES_PORT)))
UI_PORT = int(os.getenv("WAGE_PI_UI_PORT", "8000"))
# Spielleitung nur vom Pi-Bildschirm aus; zum Ausprobieren am Laptop: WAGE_GAMES_HOST_ANY=1
HOST_ANY = os.getenv("WAGE_GAMES_HOST_ANY", "") == "1"
WATCH_SECONDS = 2.0
ACTIVITY_SECONDS = 60.0
LOCAL = ("127.0.0.1", "::1", "localhost")


# --- Datenbank (gemeinsam mit der Waage) ---------------------------------------------------------
def _db_values(keys: tuple[str, ...]) -> dict[str, str]:
    conn = get_connection()
    try:
        marks = ",".join("?" for _ in keys)
        rows = conn.execute(f"SELECT key, value FROM app_state WHERE key IN ({marks})", keys).fetchall()
        return {r["key"]: r["value"] for r in rows}
    finally:
        conn.close()


def read_mode() -> str:
    return mode_mod.effective_mode(_db_values(mode_mod.KEYS[:3]))


def write_scale_mode() -> None:
    conn = get_connection()
    try:
        with conn:
            mode_mod.set_mode(conn, mode_mod.MODE_SCALE)
    finally:
        conn.close()


def mark_activity() -> None:
    """Verbundene Spieler zaehlen als Bedienung: der Pi faehrt waehrend eines Spiels nicht herunter."""
    conn = get_connection()
    try:
        with conn:
            conn.execute("INSERT INTO app_state(key, value) VALUES('last_activity_at', ?) "
                         "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (utc_now_iso(),))
    finally:
        conn.close()


def join_info(code: str) -> dict:
    """Wie kommen Spieler ins Spiel? Spiele-WLAN (wenn es laeuft), sonst die Adresse im Haus-WLAN/LAN."""
    conn = get_connection()
    try:
        wifi = mode_mod.games_wifi(conn)
        conn.commit()
        row = conn.execute("SELECT value FROM app_state WHERE key='network_status'").fetchone()
    finally:
        conn.close()
    try:
        net = (json.loads(row["value"]) if row else {}).get("games") or {}
    except ValueError:
        net = {}
    if net.get("active"):
        host = wifi["ip"]
    else:
        addrs = [a for a in get_pi_addresses() if a["kind"] != "ap"]   # Waage-WLAN ist fuer Spieler gesperrt
        host = addrs[0]["ip"] if addrs else wifi["ip"]
    url = f"http://{host}:{PORT}/?code={code}" if code else f"http://{host}:{PORT}/"
    return {
        "url": url,
        "url_short": f"{host}:{PORT}",
        "wifi": {"ssid": wifi["ssid"], "password": wifi["password"], "active": bool(net.get("active")),
                 "band": net.get("band"), "channel": net.get("channel"), "clients": net.get("clients", 0),
                 "fallback": bool(net.get("fallback")), "error": net.get("error"),
                 "qr_text": mode_mod.wifi_qr_text(wifi["ssid"], wifi["password"])},
    }


def scale_ap_network() -> ipaddress.IPv4Network | None:
    ap_ip = _db_values(("ap_ip",)).get("ap_ip") or "192.168.50.1"
    try:
        return ipaddress.IPv4Network(f"{ap_ip}/24", strict=False)
    except ValueError:
        return None


def from_scale_wifi(client_ip: str) -> bool:
    net = scale_ap_network()
    try:
        return net is not None and ipaddress.ip_address(client_ip) in net
    except ValueError:
        return False


# --- Spielzustand -------------------------------------------------------------------------------
class Hub:
    """Ein Raum, der Bildschirm (Host) und die Handys; schickt jedem den passenden Stand."""

    def __init__(self):
        self.room: Room | None = None
        self.hosts: set[WebSocket] = set()
        self.sockets: dict[str, WebSocket] = {}     # Spieler-ID -> Verbindung
        self.lock = asyncio.Lock()
        self.mode = mode_mod.MODE_SCALE
        self.join: dict = {}

    # Versand
    async def _send(self, ws: WebSocket, msg: dict) -> None:
        with contextlib.suppress(Exception):
            await ws.send_text(json.dumps(msg, ensure_ascii=False))

    def host_state(self) -> dict:
        return {"type": "state", "mode": self.mode, "room": self.room.public() if self.room else None,
                "join": self.join, "games": catalog.public()}

    def player_state(self, player_id: str) -> dict:
        p = self.room.players.get(player_id) if self.room else None
        return {"type": "state", "you": p.public() if p else None, "room": self.room.public() if self.room else None}

    async def broadcast(self) -> None:
        for ws in list(self.hosts):
            await self._send(ws, self.host_state())
        for pid, ws in list(self.sockets.items()):
            await self._send(ws, self.player_state(pid))

    # Raum
    async def open_room(self) -> None:
        async with self.lock:
            old = self.room
            self.room = Room()
            sockets, self.sockets = self.sockets, {}
            self.join = await asyncio.to_thread(join_info, self.room.code)
        if old:
            for ws in sockets.values():
                await self._send(ws, {"type": "closed", "message": "Neue Runde – bitte mit dem neuen Code beitreten."})
                with contextlib.suppress(Exception):
                    await ws.close()
        await self.broadcast()

    async def close_room(self, message: str) -> None:
        async with self.lock:
            sockets, self.sockets, self.room = self.sockets, {}, None
        for ws in sockets.values():
            await self._send(ws, {"type": "closed", "message": message})
            with contextlib.suppress(Exception):
                await ws.close()

    async def kick(self, player_id: str) -> None:
        async with self.lock:
            p = self.room.remove(player_id) if self.room else None
            ws = self.sockets.pop(player_id, None)
        if ws:
            await self._send(ws, {"type": "kicked", "message": "Du wurdest aus dem Raum entfernt."})
            with contextlib.suppress(Exception):
                await ws.close()
        if p:
            await self.broadcast()

    async def watch(self) -> None:
        """Spiele-Modus an/aus erkennen, Beitrittsdaten aktuell halten, Aktivitaet melden."""
        last_activity = 0.0
        while True:
            try:
                mode = await asyncio.to_thread(read_mode)
                if mode != self.mode:
                    self.mode = mode
                    if mode == mode_mod.MODE_GAMES:
                        await self.open_room()
                    else:
                        await self.close_room("Der Spiele-Modus wurde beendet.")
                        for ws in list(self.hosts):
                            await self._send(ws, {"type": "mode", "mode": mode})
                elif self.room:
                    info = await asyncio.to_thread(join_info, self.room.code)
                    if info != self.join:
                        self.join = info
                        await self.broadcast()
                if self.room and self.room.connected_count() and time.monotonic() - last_activity >= ACTIVITY_SECONDS:
                    last_activity = time.monotonic()
                    await asyncio.to_thread(mark_activity)
            except Exception as e:  # der Waechter darf nie stehen bleiben
                print(f"games: {e}", flush=True)
            await asyncio.sleep(WATCH_SECONDS)


hub = Hub()


@contextlib.asynccontextmanager
async def lifespan(_app: FastAPI):
    task = asyncio.create_task(hub.watch())
    try:
        yield
    finally:
        task.cancel()


app = FastAPI(title="wage-pi-games", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


def _client_ip(conn) -> str:
    return conn.client.host if conn.client else ""


def _is_local(conn) -> bool:
    return HOST_ANY or _client_ip(conn) in LOCAL


# --- Seiten -------------------------------------------------------------------------------------
@app.get("/", include_in_schema=False)
def page_play():
    return FileResponse(STATIC / "play.html", headers={"Cache-Control": "no-cache"})


@app.get("/host", include_in_schema=False)
def page_host():
    return FileResponse(STATIC / "host.html", headers={"Cache-Control": "no-cache"})


@app.get("/api/health")
def health():
    return {"ok": True, "mode": hub.mode, "room": hub.room.code if hub.room else None}


@app.get("/qr.svg", include_in_schema=False)
def qr_svg(text: str):
    if not text or len(text) > 300:
        raise HTTPException(status_code=400, detail="Text fehlt oder ist zu lang.")
    import qrcode
    import qrcode.image.svg
    img = qrcode.make(text, image_factory=qrcode.image.svg.SvgPathFillImage, border=2)
    buf = io.BytesIO()
    img.save(buf)
    return Response(buf.getvalue(), media_type="image/svg+xml", headers={"Cache-Control": "max-age=300"})


# --- Beitritt -----------------------------------------------------------------------------------
class JoinIn(BaseModel):
    code: str
    name: str


@app.get("/api/info")
def info(request: Request):
    blocked = from_scale_wifi(_client_ip(request))
    room = hub.room
    return {"mode": hub.mode, "open": room is not None, "blocked": blocked,
            "players": len(room.players) if room else 0, "max": room.public()["max"] if room else 0}


@app.post("/api/join")
async def join(payload: JoinIn, request: Request):
    if from_scale_wifi(_client_ip(request)):
        raise HTTPException(status_code=403, detail="Das Waage-WLAN ist für Spieler gesperrt – "
                                                    "bitte ins Spiele-WLAN wechseln.")
    async with hub.lock:
        if hub.room is None:
            raise HTTPException(status_code=409, detail="Gerade läuft kein Spiel.")
        try:
            player = hub.room.join(payload.code, payload.name)
        except JoinError as e:
            raise HTTPException(status_code=400, detail=str(e))
        old_ws = hub.sockets.pop(player.id, None)
        code = hub.room.code
    if old_ws:  # gleicher Name, neues Handy: das alte fliegt raus
        await hub._send(old_ws, {"type": "replaced", "message": "Dein Platz wird jetzt von einem anderen Gerät genutzt."})
        with contextlib.suppress(Exception):
            await old_ws.close()
    await hub.broadcast()
    return {"ok": True, "token": player.token, "player_id": player.id, "code": code}


# --- Live-Verbindungen --------------------------------------------------------------------------
@app.websocket("/ws/play")
async def ws_play(ws: WebSocket, token: str = ""):
    await ws.accept()
    if from_scale_wifi(_client_ip(ws)):
        await hub._send(ws, {"type": "invalid", "message": "Das Waage-WLAN ist für Spieler gesperrt."})
        await ws.close()
        return
    async with hub.lock:
        player = hub.room.by_token(token) if hub.room else None
        if player:
            old = hub.sockets.get(player.id)
            hub.sockets[player.id] = ws
            player.connected = True
    if player is None:
        await hub._send(ws, {"type": "invalid", "message": "Bitte (neu) beitreten."})
        await ws.close()
        return
    if old is not None and old is not ws:
        await hub._send(old, {"type": "replaced", "message": "Du spielst jetzt in einem anderen Fenster weiter."})
        with contextlib.suppress(Exception):
            await old.close()
    await hub.broadcast()
    try:
        while True:
            msg = json.loads(await ws.receive_text() or "{}")
            if msg.get("action") == "leave":
                await hub.kick(player.id)
                return
            # weitere Aktionen kommen mit den Spielen
    except (WebSocketDisconnect, ValueError, RuntimeError):
        pass
    finally:
        changed = False
        async with hub.lock:
            if hub.sockets.get(player.id) is ws:
                del hub.sockets[player.id]
                player.connected = False
                changed = True
        if changed:
            await hub.broadcast()


@app.websocket("/ws/host")
async def ws_host(ws: WebSocket):
    await ws.accept()
    if not _is_local(ws):
        await hub._send(ws, {"type": "denied", "message": "Das Spiel wird am Pi-Bildschirm geleitet."})
        await ws.close()
        return
    hub.hosts.add(ws)
    await hub._send(ws, hub.host_state())
    try:
        while True:
            msg = json.loads(await ws.receive_text() or "{}")
            action = msg.get("action")
            if action == "new_room" and hub.mode == mode_mod.MODE_GAMES:
                await hub.open_room()
            elif action == "kick":
                await hub.kick(str(msg.get("player", "")))
            elif action == "end_mode":
                await asyncio.to_thread(write_scale_mode)
                # der Waechter schliesst den Raum und schickt den Bildschirm zur Waage zurueck
            elif action == "start_game":
                await hub._send(ws, {"type": "notice", "message": "Dieses Spiel kommt in einem der nächsten Schritte."})
    except (WebSocketDisconnect, ValueError, RuntimeError):
        pass
    finally:
        hub.hosts.discard(ws)


def main() -> None:
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=PORT, ws_ping_interval=20, ws_ping_timeout=20, log_level="warning")


if __name__ == "__main__":
    main()
