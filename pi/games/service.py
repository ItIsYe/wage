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
import weakref
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from common import mode as mode_mod
from common import sound as sound_mod
from common.runtime import get_pi_addresses
from common.state import read_keys, read_value, write_values
from backend.database import connection, utc_now_iso
from backend.web_perf import WebPerfMiddleware

from . import catalog, portal
from .engine import Game
from .lights import light_for, same as same_light
from .rooms import JoinError, Room

STATIC = Path(__file__).resolve().parent / "static"
PORT = int(os.getenv("WAGE_GAMES_PORT", str(mode_mod.GAMES_PORT)))
UI_PORT = int(os.getenv("WAGE_PI_UI_PORT", "8000"))
# Anmeldefenster im Spiele-WLAN (games/portal.py, network/captive.py); 0 = aus
PORTAL_PORT = int(os.getenv("WAGE_GAMES_PORTAL_PORT", "80"))
# Spielleitung nur vom Pi-Bildschirm aus; zum Ausprobieren am Laptop: WAGE_GAMES_HOST_ANY=1
HOST_ANY = os.getenv("WAGE_GAMES_HOST_ANY", "") == "1"
WATCH_SECONDS = 2.0
TICK_SECONDS = 0.25        # Takt fuer Countdowns der Spiele
IDLE_WAIT_SECONDS = 5.0    # ohne laufendes Spiel: so lange schlafen (der Start eines Spiels weckt sofort)
ACTIVITY_SECONDS = 60.0
LOCAL = ("127.0.0.1", "::1", "localhost")


# --- Datenbank (gemeinsam mit der Waage) ---------------------------------------------------------
def _db_values(keys: tuple[str, ...]) -> dict[str, str]:
    with connection() as conn:
        return read_keys(conn, keys)


WATCH_KEYS = mode_mod.KEYS[:3] + (mode_mod.K_GAMES_SSID, mode_mod.K_GAMES_PASSWORD, "network_status")


def watch_state() -> tuple[str, tuple]:
    """Fuer die Schleife alle 2 s, mit EINER Datenbankverbindung: Betriebsart und ein Schluessel fuer alles, wovon die
    Beitrittsdaten abhaengen (Spiele-WLAN, WLAN-Zustand, Adressen des Pi). Nur wenn er sich aendert, werden sie neu
    ermittelt - frueher jedes Mal mit zwei Verbindungen."""
    values = _db_values(WATCH_KEYS)
    try:
        games_net = json.loads(values.get("network_status") or "{}").get("games") or {}
    except ValueError:
        games_net = {}
    addresses = tuple(a["ip"] for a in get_pi_addresses() if a["kind"] != "ap")
    key = (values.get(mode_mod.K_GAMES_SSID), values.get(mode_mod.K_GAMES_PASSWORD),
           json.dumps(games_net, sort_keys=True), addresses)
    return mode_mod.effective_mode(values), key


def write_scale_mode() -> None:
    with connection() as conn:
        mode_mod.set_mode(conn, mode_mod.MODE_SCALE)


def mark_activity() -> None:
    """Verbundene Spieler zaehlen als Bedienung: der Pi faehrt waehrend eines Spiels nicht herunter."""
    with connection() as conn:
        write_values(conn, {"last_activity_at": utc_now_iso()})


def join_info(code: str) -> dict:
    """Wie kommen Spieler ins Spiel? Spiele-WLAN (wenn es laeuft), sonst die Adresse im Haus-WLAN/LAN."""
    with connection() as conn:
        wifi = mode_mod.games_wifi(conn)          # legt beim ersten Mal ein Passwort an (wird mit committet)
        network_status = read_value(conn, "network_status")
    try:
        net = json.loads(network_status or "{}").get("games") or {}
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


def write_state(values: dict[str, str]) -> None:
    with connection() as conn:
        write_values(conn, values)


def scale_ap_network() -> ipaddress.IPv4Network | None:
    ap_ip = _db_values(("ap_ip",)).get("ap_ip") or "192.168.50.1"
    try:
        return ipaddress.IPv4Network(f"{ap_ip}/24", strict=False)
    except ValueError:
        return None


ARP_PATH = "/proc/net/arp"


def device_of(client_ip: str, arp_path: str = ARP_PATH) -> str | None:
    """MAC-Adresse eines Handys im Spiele-WLAN aus der ARP-Tabelle des Pi. Damit erkennt der Spieldienst dasselbe
    Handy wieder, auch wenn der Browser seinen Zugang verloren hat. Handys nutzen je WLAN eine eigene, aber feste
    Zufalls-MAC - fuer einen Spieleabend reicht das. None, wenn unbekannt.
    Nur im Spiele-WLAN (eigener Zugangspunkt des Pi, echte MACs): Im Haus-WLAN koennen Repeater mehreren Handys
    dieselbe MAC geben, dann wuerden sie verwechselt."""
    ip = (client_ip or "").removeprefix("::ffff:")
    try:
        if ipaddress.ip_address(ip) not in mode_mod.GAMES_NETWORK:
            return None
    except ValueError:
        return None
    try:
        with open(arp_path, encoding="ascii", errors="replace") as f:
            next(f, None)  # Kopfzeile
            for line in f:
                parts = line.split()
                if len(parts) >= 4 and parts[0] == ip and parts[2] != "0x0" and parts[3] != "00:00:00:00:00:00":
                    return parts[3].lower()
    except OSError:
        pass
    return None


def from_scale_wifi(client_ip: str) -> bool:
    net = scale_ap_network()
    try:
        return net is not None and ipaddress.ip_address(client_ip) in net
    except ValueError:
        return False


_sound_cache: tuple[float, dict] = (0.0, {})


def sound_settings() -> dict:
    """Ton-Einstellungen fuer den Spielbildschirm (common/sound.py); hoechstens alle 2 s aus der Datenbank."""
    global _sound_cache
    now = time.monotonic()
    if now - _sound_cache[0] > 2.0 or not _sound_cache[1]:
        try:
            _sound_cache = (now, sound_mod.settings(_db_values(sound_mod.KEYS)))
        except Exception:
            _sound_cache = (now, sound_mod.settings({}))
    return _sound_cache[1]


# --- Spielzustand -------------------------------------------------------------------------------
class Hub:
    """Ein Raum, der Bildschirm (Host) und die Handys; schickt jedem den passenden Stand."""

    def __init__(self):
        self.room: Room | None = None
        self.game: Game | None = None
        self.game_id = ""
        self.last_result: dict | None = None      # Endstand des letzten Spiels (fuer spaetere Kombi-Spiele)
        self.hosts: set[WebSocket] = set()
        self.sockets: dict[str, WebSocket] = {}     # Spieler-ID -> Verbindung
        self.lock = asyncio.Lock()
        self.mode = mode_mod.MODE_SCALE
        self.join: dict = {}
        self.light: dict | None = None      # zuletzt fuer die LEDs veroeffentlicht
        self._tick_wake: asyncio.Event | None = None   # weckt den Taktgeber beim Start eines Spiels
        # zuletzt an eine Verbindung geschickter Zustand (JSON): gleicher Zustand wird nicht noch einmal geschickt
        self._sent_state: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()
        self._closing: set[asyncio.Task] = set()     # laufende Hintergrund-Schliessungen (close_later)

    # Versand
    def close_later(self, ws: WebSocket) -> None:
        """Verbindung im Hintergrund schliessen. Ist das Handy eingeschlafen, wartet das Schliessen bis zu 20 s auf
        eine Antwort, die nie kommt - frueher direkt im Ablauf, und so lange bekam das wiederverbundene Handy nichts."""
        task = asyncio.create_task(self._close_quietly(ws))
        self._closing.add(task)
        task.add_done_callback(self._closing.discard)

    @staticmethod
    async def _close_quietly(ws: WebSocket) -> None:
        with contextlib.suppress(Exception):
            await ws.close()

    async def _send(self, ws: WebSocket, msg: dict) -> None:
        with contextlib.suppress(Exception):
            await ws.send_text(json.dumps(msg, ensure_ascii=False))

    async def _send_state(self, ws: WebSocket, msg: dict | str) -> None:
        """Zustand schicken, aber nur, wenn er sich fuer diese Verbindung geaendert hat. Frueher bekam bei jeder
        Aenderung jedes Handy seinen vollen Zustand, auch wenn sich nur am Spielbildschirm etwas geaendert hatte."""
        text = msg if isinstance(msg, str) else json.dumps(msg, ensure_ascii=False)
        if self._sent_state.get(ws) == text:
            return
        self._sent_state[ws] = text
        with contextlib.suppress(Exception):
            await ws.send_text(text)

    def host_state(self, view: dict | None = None) -> dict:
        """Zustand fuer den Spielbildschirm. view: schon berechnete host_view (pro Broadcast nur einmal)."""
        if self.game and view is None:
            view = self.game.host_view(time.monotonic())
        state = {"type": "state", "mode": self.mode, "room": self.room.public() if self.room else None,
                 "join": self.join, "game_id": self.game_id if self.game else "",
                 "game": view if self.game else None,
                 # Ton am Spielbildschirm: Lichtzustand (wie fuer die LEDs, Zeiten in Unix-Sekunden) und Einstellungen
                 "light": light_for(self.game_id if self.game else "", view, time.time()),
                 "sound": sound_settings()}
        if not self.game:
            state["games"] = catalog.public()      # Spieleauswahl nur in der Lobby (sonst ~7,5 KB je Update)
        return state

    def player_state(self, player_id: str) -> dict:
        p = self.room.players.get(player_id) if self.room else None
        return {"type": "state", "you": p.public() if p else None, "room": self.room.public() if self.room else None,
                "game_id": self.game_id if self.game else "",
                "game": self.game.player_view(player_id, time.monotonic()) if (self.game and p) else None}

    # Spiele
    async def start_game(self, game_id: str, options: dict) -> str | None:
        """Spiel starten; Fehlermeldung fuer den Bildschirm oder None."""
        info = catalog.get(game_id)
        if not info or not info.get("available") or game_id not in catalog.FACTORIES:
            return "Dieses Spiel kommt in einem der nächsten Schritte."
        async with self.lock:
            if not self.room:
                return "Kein Raum offen."
            if self.room.connected_count() < info.get("min_players", 1):
                return f"Für {info['title']} braucht es mindestens {info.get('min_players', 1)} Spieler."
            self.game = catalog.FACTORIES[game_id](self.room, options or {}, now=time.monotonic())
            self.game_id = game_id
            self.room.phase = "game"
        if self._tick_wake:
            self._tick_wake.set()
        await self.broadcast()
        return None

    async def end_game(self) -> None:
        """Zurueck zur Lobby; Punkte des Spiels kommen in die Gesamtwertung des Raums."""
        async with self.lock:
            game, self.game = self.game, None
            if game:
                await asyncio.to_thread(game.finish)
            if game and self.room:
                for pid, pts in game.points().items():
                    if pid in self.room.players:
                        self.room.players[pid].score += pts
                self.last_result = {"game_id": self.game_id, "points": game.points()}
                self.room.phase = "lobby"
            self.game_id = ""
        await self.broadcast()

    async def game_action(self, player_id: str | None, msg: dict) -> None:
        async with self.lock:
            game = self.game
            if not game:
                return
            now = time.monotonic()
            changed = game.on_host(msg, now) if player_id is None else game.on_player(player_id, msg, now)
            events = game.pop_events()
        await self.send_events(events)
        if changed:
            await self.broadcast()

    async def send_events(self, events: list[dict]) -> None:
        """Live-Ereignisse eines Spiels an Bildschirm und alle Handys (Feld "to": nur an diese Spieler-IDs)."""
        for e in events:
            to = e.pop("to", None)
            msg = {"type": "game_event", "event": e}
            if to is None:
                for ws in list(self.hosts):
                    await self._send(ws, msg)
            for pid, ws in list(self.sockets.items()):
                if to is None or pid in to:
                    await self._send(ws, msg)

    async def ticker(self) -> None:
        # Das Ereignis gehoert zur Ereignisschleife dieses Taktgebers (in den Tests startet jede Runde eine neue)
        self._tick_wake = asyncio.Event()
        while True:
            if self.game is None:
                # Lobby: nichts zu takten. Frueher lief der Takt auch hier alle 0,25 s.
                self._tick_wake.clear()
                with contextlib.suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(self._tick_wake.wait(), IDLE_WAIT_SECONDS)
                continue
            try:
                changed = False
                events: list[dict] = []
                async with self.lock:
                    if self.game:
                        changed = self.game.tick(time.monotonic())
                        events = self.game.pop_events()
                await self.send_events(events)
                if changed:
                    await self.broadcast()
            except Exception as e:  # ein fehlerhaftes Spiel darf den Dienst nicht anhalten
                print(f"games tick: {e}", flush=True)
            # Spiele mit genauem Zeitpunkt (Buzzer-Startsignal): bis dahin schlafen statt bis zum naechsten Takt
            delay = TICK_SECONDS
            try:
                wake = self.game.wake_at() if self.game else None
                if wake is not None:
                    delay = min(TICK_SECONDS, max(0.005, wake - time.monotonic()))
            except Exception:
                pass
            await asyncio.sleep(delay)

    async def broadcast(self) -> None:
        view = self.game.host_view(time.monotonic()) if self.game else None
        if self.hosts:
            state = json.dumps(self.host_state(view), ensure_ascii=False)     # einmal fuer alle Spielbildschirme
            for ws in list(self.hosts):
                await self._send_state(ws, state)
        for pid, ws in list(self.sockets.items()):
            await self._send_state(ws, self.player_state(pid))
        await self.publish_light(view)

    async def send_sync(self, ws: WebSocket, player_id: str | None) -> None:
        """Nach dem (Wieder-)Verbinden: Stand nachholen, den das Spiel sonst nur live verschickt."""
        if not self.game:
            return
        try:
            events = self.game.sync_events(player_id)
        except Exception as e:
            print(f"games sync: {e}", flush=True)
            return
        for event in events:
            await self._send(ws, {"type": "game_event", "event": event})

    async def publish_light(self, view: dict | None = None) -> None:
        """Lichtzustand fuer die LED-Streifen (nur bei Aenderung in die Datenbank)."""
        if self.mode != mode_mod.MODE_GAMES:
            return
        now = time.time()
        if self.game and view is None:
            view = self.game.host_view(time.monotonic())
        light = light_for(self.game_id if self.game else "", view, now)
        if same_light(self.light, light):
            return
        light["at"] = round(now, 2)
        self.light = light
        try:
            await asyncio.to_thread(write_state, {"games_light": json.dumps(light)})
        except Exception as e:
            print(f"games light: {e}", flush=True)

    async def publish_join(self) -> None:
        """Raumcode und Beitrittsdaten fuer das OLED."""
        if not self.room:
            return
        j = self.join or {}
        w = j.get("wifi") or {}
        data = {"code": self.room.code, "url": j.get("url", ""), "url_short": j.get("url_short", ""),
                "ssid": w.get("ssid", ""), "password": w.get("password", ""), "wifi_active": bool(w.get("active")),
                "wifi_qr": w.get("qr_text", ""), "at": round(time.time(), 2)}
        try:
            await asyncio.to_thread(write_state, {"games_join": json.dumps(data, ensure_ascii=False)})
        except Exception as e:
            print(f"games join: {e}", flush=True)

    # Raum
    async def open_room(self) -> None:
        async with self.lock:
            old = self.room
            self.room = Room()
            self.light = None               # neue Runde: Licht neu veroeffentlichen
            if self.game:
                await asyncio.to_thread(self.game.finish)
            self.game, self.game_id = None, ""
            sockets, self.sockets = self.sockets, {}
            self.join = await asyncio.to_thread(join_info, self.room.code)
        await self.publish_join()
        if old:
            for ws in sockets.values():
                await self._send(ws, {"type": "closed", "message": "Neue Runde – bitte mit dem neuen Code beitreten."})
                with contextlib.suppress(Exception):
                    await ws.close()
        await self.broadcast()

    async def close_room(self, message: str) -> None:
        async with self.lock:
            sockets, self.sockets, self.room = self.sockets, {}, None
            if self.game:
                await asyncio.to_thread(self.game.finish)
            self.game, self.game_id = None, ""
        for ws in sockets.values():
            await self._send(ws, {"type": "closed", "message": message})
            self.close_later(ws)

    async def kick(self, player_id: str) -> None:
        async with self.lock:
            p = self.room.remove(player_id) if self.room else None
            ws = self.sockets.pop(player_id, None)
        if ws:
            await self._send(ws, {"type": "kicked", "message": "Du wurdest aus dem Raum entfernt."})
            self.close_later(ws)
        if p:
            await self.broadcast()

    async def watch(self) -> None:
        """Spiele-Modus an/aus erkennen, Beitrittsdaten aktuell halten, Aktivitaet melden."""
        last_activity = 0.0
        join_key = None
        while True:
            try:
                mode, key = await asyncio.to_thread(watch_state)
                if mode != self.mode:
                    self.mode = mode
                    if mode == mode_mod.MODE_GAMES:
                        await self.open_room()
                    else:
                        await self.close_room("Der Spiele-Modus wurde beendet.")
                        for ws in list(self.hosts):
                            await self._send(ws, {"type": "mode", "mode": mode})
                elif self.room and key != join_key:
                    info = await asyncio.to_thread(join_info, self.room.code)
                    if info != self.join:
                        self.join = info
                        await self.publish_join()
                        await self.broadcast()
                join_key = key if self.room else None
                if self.room and self.room.connected_count() and time.monotonic() - last_activity >= ACTIVITY_SECONDS:
                    last_activity = time.monotonic()
                    await asyncio.to_thread(mark_activity)
            except Exception as e:  # der Waechter darf nie stehen bleiben
                print(f"games: {e}", flush=True)
            await asyncio.sleep(WATCH_SECONDS)


hub = Hub()


@contextlib.asynccontextmanager
async def lifespan(_app: FastAPI):
    tasks = [asyncio.create_task(hub.watch()), asyncio.create_task(hub.ticker())]
    try:
        yield
    finally:
        for task in tasks:
            task.cancel()


app = FastAPI(title="wage-pi-games", lifespan=lifespan)
app.add_middleware(WebPerfMiddleware)      # gzip + Browser-Cache fuer Skripte und games.css
# Schrift der Pi-Oberflaeche (Inter, liegt im Backend) - Handys im Spiele-WLAN erreichen Port 8000 nicht
app.mount("/static/fonts", StaticFiles(directory=STATIC.parents[1] / "frontend" / "static" / "fonts"), name="fonts")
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


SOUNDS_JS = Path(__file__).resolve().parents[1] / "frontend" / "static" / "sounds.js"


@app.get("/sounds.js", include_in_schema=False)
def sounds_js():
    """Gemeinsame Ton-Erzeugung mit der Weboberflaeche (frontend/static/sounds.js)."""
    return FileResponse(SOUNDS_JS, media_type="text/javascript", headers={"Cache-Control": "no-cache"})


@app.get("/api/health")
def health():
    return {"ok": True, "mode": hub.mode, "room": hub.room.code if hub.room else None}


@app.get("/api/rules")
def game_rules():
    """Anleitungen aller Spiele (Knopf "Anleitung" am Bildschirm und am Handy)."""
    return {"games": catalog.rules()}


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
    device = device_of(_client_ip(request))
    async with hub.lock:
        if hub.room is None:
            raise HTTPException(status_code=409, detail="Gerade läuft kein Spiel.")
        try:
            player = hub.room.join(payload.code, payload.name, device)
        except JoinError as e:
            raise HTTPException(status_code=400, detail=str(e))
        old_ws = hub.sockets.pop(player.id, None)
        if old_ws:
            player.connected = False     # bis das Handy mit dem neuen Zugang verbunden ist
        code = hub.room.code
    if old_ws:  # gleicher Name, neues Handy oder neues Fenster: die alte Verbindung fliegt raus
        await hub._send(old_ws, {"type": "replaced", "message": "Dein Platz wird jetzt von einem anderen Gerät genutzt."})
        hub.close_later(old_ws)
    await hub.broadcast()
    return {"ok": True, "token": player.token, "player_id": player.id, "code": code}


@app.get("/api/whoami")
def whoami(request: Request):
    """Gehoert dieses Handy (MAC-Adresse) schon zu einem Spieler im Raum? Dann traegt die Handy-Seite Namen und Code
    vor, und ein Tippen auf "Mitspielen" bringt den Platz samt Punkten zurueck."""
    ip = _client_ip(request)
    room = hub.room
    if room is None or from_scale_wifi(ip):
        return {}
    player = room.by_device(device_of(ip))
    return {"name": player.name, "code": room.code} if player else {}


# --- Live-Verbindungen --------------------------------------------------------------------------
@app.websocket("/ws/play")
async def ws_play(ws: WebSocket, token: str = ""):
    await ws.accept()
    if from_scale_wifi(_client_ip(ws)):
        await hub._send(ws, {"type": "invalid", "message": "Das Waage-WLAN ist für Spieler gesperrt."})
        await ws.close()
        return
    device = device_of(_client_ip(ws))
    async with hub.lock:
        player = hub.room.by_token(token) if hub.room else None
        if player:
            old = hub.sockets.get(player.id)
            hub.sockets[player.id] = ws
            player.connected = True
            player.device = device or player.device
    if player is None:
        await hub._send(ws, {"type": "invalid", "message": "Bitte (neu) beitreten."})
        await ws.close()
        return
    if old is not None and old is not ws:
        # meist die tote Verbindung von vor dem Einschlafen: nicht darauf warten
        await hub._send(old, {"type": "replaced", "message": "Du spielst jetzt in einem anderen Fenster weiter."})
        hub.close_later(old)
    await hub.broadcast()
    await hub.send_sync(ws, player.id)
    try:
        while True:
            msg = json.loads(await ws.receive_text() or "{}")
            if msg.get("action") == "ping":
                # Lebenszeichen des Handys: es merkt so, ob seine Verbindung noch lebt (z.B. nach dem Aufwachen)
                await hub._send(ws, {"type": "pong"})
                continue
            if msg.get("action") == "leave":
                await hub.kick(player.id)
                return
            if msg.get("action") == "game":
                await hub.game_action(player.id, msg)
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
    await hub._send_state(ws, hub.host_state())
    await hub.send_sync(ws, None)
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
                error = await hub.start_game(str(msg.get("game", "")), msg.get("options") or {})
                if error:
                    await hub._send(ws, {"type": "notice", "message": error})
            elif action == "game":
                await hub.game_action(None, msg)
            elif action == "end_game":
                await hub.end_game()
    except (WebSocketDisconnect, ValueError, RuntimeError):
        pass
    finally:
        hub.hosts.discard(ws)


def portal_target() -> str:
    """Wohin das Anmeldefenster weiterleitet: Spielseite im Spiele-WLAN, mit Raumcode, wenn ein Raum offen ist."""
    room = hub.room
    url = f"http://{mode_mod.GAMES_IP}:{PORT}/"
    return f"{url}?code={room.code}" if room else url


def main() -> None:
    import uvicorn
    if PORTAL_PORT:
        portal.start(mode_mod.GAMES_IP, PORTAL_PORT, portal_target, log=lambda m: print(m, flush=True))
    uvicorn.run(app, host="0.0.0.0", port=PORT, ws_ping_interval=20, ws_ping_timeout=20, log_level="warning")


if __name__ == "__main__":
    main()
