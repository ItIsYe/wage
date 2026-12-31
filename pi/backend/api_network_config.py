"""Netzwerk-Konfiguration der Weboberflaeche.

Die Oberflaeche speichert hier nur Einstellungen. Angewendet werden sie vom Netzwerkdienst
wage-pi-network (network/service.py): "Jetzt anwenden" legt eine Anforderung in app_state ab,
der Dienst setzt sie um und meldet das Ergebnis in network_status / last_network_apply_status.
"""
from __future__ import annotations

import json
import secrets
import subprocess
from datetime import datetime, UTC

from fastapi import APIRouter, HTTPException, Request

from common import ramfile
from common.runtime import get_pi_ip
from network import adapters as adapters_mod
from network import settings as net
from network.nm import terse_fields

from .database import db_cursor
from .config import OFFLINE_THRESHOLD_SECONDS
from .schemas import NetworkApplyIn, NetworkConfigIn, WifiNetworkIn, WifiTestIn

router = APIRouter(prefix="/api/v1/config/network", tags=["network-config"])

AP_MODES = set(net.MODES)          # in allen Modi laeuft der AP fuer die Waage
MODE_LABELS = net.MODE_LABELS
SERVICE = "wage-pi-network"
STATE_KEYS = ("network_status", "network_apply_request", "network_apply_done",
              "last_network_apply_status", "last_network_apply_at",
              "network_action_request", "network_action_done", "network_action_result",
              "network_applied", "network_transfer", "esp_wifi_switch", "esp_wifi_switch_at")


def _load(with_secrets: bool = True) -> net.NetworkSettings:
    with db_cursor() as (conn, _):
        net.migrate(conn)
        return net.load(conn, with_secrets)


def load_public() -> net.NetworkSettings:
    """Ohne Passwoerter (Status-Stream: alle 2 s, braucht nur Modus, Name und IP des Waage-WLANs)."""
    with db_cursor() as (conn, _):
        return net.load(conn, with_secrets=False)


def _state() -> dict[str, str]:
    with db_cursor() as (conn, _):
        return net.read_state(conn, STATE_KEYS)


def _scale_ip(s: net.NetworkSettings) -> str | None:
    try:
        with db_cursor() as (_, cur):
            rows = cur.execute("SELECT last_ip FROM devices WHERE last_ip IS NOT NULL ORDER BY last_seen_at DESC").fetchall()
    except Exception:
        return None
    import ipaddress
    for r in rows:
        try:
            if ipaddress.IPv4Address(r["last_ip"]) in s.ap_network:
                return r["last_ip"]
        except ValueError:
            continue
    return None


def _wifi_interfaces() -> list[dict]:
    return [{"name": a.name, "usb": a.usb} for a in adapters_mod.detect()]


def _usb_wifi_iface() -> str | None:
    return next((a.name for a in adapters_mod.detect() if a.usb), None)


def _service_active() -> bool | None:
    """True/False laut systemd; None, wenn sich das nicht feststellen laesst (z.B. ohne systemd)."""
    try:
        p = subprocess.run(["systemctl", "is-active", SERVICE], capture_output=True, text=True, timeout=3)
    except (OSError, subprocess.SubprocessError):
        return None
    return p.stdout.strip() == "active"


def _to_public(s: net.NetworkSettings) -> dict:
    st = _state()
    wifi = _wifi_interfaces()
    first = s.selected_network or (s.wifi_networks[0] if s.wifi_networks else None)
    dhcp = net.dhcp_range(s, _scale_ip(s))
    return {
        "network_mode": s.mode,
        "network_mode_label": MODE_LABELS.get(s.mode, s.mode),
        "modes": MODE_LABELS,
        "wifi_interfaces": wifi,
        "usb_wifi_present": any(i["usb"] for i in wifi),
        "ap_ssid": s.ap_ssid,
        "ap_password_set": bool(s.ap_password),
        "ap_security": "WPA2-PSK",
        "ap_ip": s.ap_ip,
        "ap_channel": s.ap_channel,
        "ap_channels": list(net.AP_CHANNELS),
        "dhcp_range": f"{dhcp[0]} – {dhcp[1]}",
        "wifi_networks": [_public_wifi(n) for n in s.wifi_networks],
        "wifi_selected": s.wifi_selected,
        # aeltere Oberflaechen: ausgewaehltes (sonst erstes) WLAN
        "client_ssid": first.ssid if first else "",
        "client_password_set": bool(first and first.password),
        "last_network_apply_status": st.get("last_network_apply_status", "never"),
        "last_network_apply_at": st.get("last_network_apply_at", ""),
        "current_pi_ip": get_pi_ip(),
        "api_target": f"http://{s.ap_ip}:8000",
    }


@router.get("/scan")
def scan_wifi_networks():
    """Verfügbare WLAN-Netzwerke scannen (bevorzugt über den USB-Stick; der AP läuft weiter)."""
    try:
        devices = subprocess.check_output(["nmcli", "-t", "-f", "DEVICE,TYPE", "device", "status"], text=True, timeout=5)
        nm_wifi = [f[0] for f in (terse_fields(l) for l in devices.splitlines()) if len(f) >= 2 and f[1] == "wifi"]
        usb = _usb_wifi_iface()
        iface = usb if usb in nm_wifi else (nm_wifi[0] if nm_wifi else None)
        if not iface:
            return {"networks": [], "error": "Kein WLAN-Interface gefunden"}
        try:
            subprocess.run(["sudo", "nmcli", "device", "wifi", "rescan", "ifname", iface], timeout=8, capture_output=True)
        except (OSError, subprocess.SubprocessError):
            pass
        out = subprocess.check_output(
            ["nmcli", "-t", "-f", "SSID,SIGNAL,SECURITY", "device", "wifi", "list", "ifname", iface], text=True, timeout=10
        )
        own = _load().ap_ssid
        seen: set[str] = set()
        networks = []
        for line in out.splitlines():
            fields = terse_fields(line)
            if len(fields) < 2:
                continue
            ssid = fields[0].strip()
            if ssid and ssid not in seen and ssid != own:
                seen.add(ssid)
                networks.append({
                    "ssid": ssid,
                    "signal": int(fields[1]) if fields[1].isdigit() else 0,
                    "security": fields[2] if len(fields) > 2 else "",
                })
        networks.sort(key=lambda x: x["signal"], reverse=True)
        return {"networks": networks}
    except (OSError, subprocess.SubprocessError) as e:
        return {"networks": [], "error": f"WLAN-Scan fehlgeschlagen: {e}"}


@router.get("")
def get_network_config():
    return _to_public(_load())


@router.post("")
def set_network_config(payload: NetworkConfigIn):
    s = _load()
    upd = payload.model_dump(exclude_unset=True)
    for field, attr in (("network_mode", "mode"), ("ap_ssid", "ap_ssid"), ("ap_ip", "ap_ip"), ("ap_channel", "ap_channel")):
        if upd.get(field) is not None:
            setattr(s, attr, str(upd[field]).strip())
    if upd.get("ap_password"):
        s.ap_password = upd["ap_password"]
    if upd.get("client_ssid") is not None:
        # Uebergang bis zur Listen-Oberflaeche: das Feld bearbeitet das erste WLAN der Liste
        # aeltere Oberflaechen: Feld bearbeitet das ausgewaehlte WLAN
        ssid = upd["client_ssid"].strip()
        first = s.selected_network
        if not ssid:
            if first:
                s.wifi_networks.remove(first)
                s.wifi_selected = ""
        elif first:
            first.ssid = ssid
            if upd.get("client_password"):
                first.password = upd["client_password"]
        else:
            n = net.WifiNetwork(id=net.WifiNetwork.new_id(), ssid=ssid, password=upd.get("client_password") or "")
            s.wifi_networks.insert(0, n)
            s.wifi_selected = n.id
    elif upd.get("client_password") and s.selected_network:
        s.selected_network.password = upd["client_password"]
    try:
        with db_cursor() as (conn, _):
            net.save(conn, s)
    except net.SettingsError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"ok": True, "config": _to_public(s), "restart_recommended": False}


def _require_local(request: Request) -> None:
    client_ip = request.client.host if request.client else ""
    if client_ip not in ("127.0.0.1", "::1"):
        raise HTTPException(status_code=403, detail="Nur lokal erlaubt.")


@router.get("/secret/ap-password")
def get_ap_password_secret(request: Request):
    _require_local(request)
    return {"ok": True, "value": _load().ap_password}


@router.get("/secret/client-password")
def get_client_password_secret(request: Request):
    _require_local(request)
    s = _load()
    n = s.selected_network
    return {"ok": True, "value": n.password if n else ""}


def _new_request_id(suffix: str = "") -> str:
    return f"{datetime.now(UTC).isoformat()}-{secrets.token_hex(3)}{suffix}"


def _public_wifi(n: net.WifiNetwork) -> dict:
    return {"id": n.id, "ssid": n.ssid, "password_set": bool(n.password), "security": n.security, "hidden": n.hidden}


def _refuse_in_games_mode() -> None:
    from common import mode as mode_mod
    with db_cursor() as (conn, _):
        if mode_mod.get_mode(conn) == mode_mod.MODE_GAMES:
            raise HTTPException(status_code=409, detail="Im Spiele-Modus ist der USB-Stick mit dem Spiele-WLAN "
                                                        "belegt – das geht erst nach dem Spiele-Modus.")


def _save_wifi(s: net.NetworkSettings, apply: bool) -> str | None:
    """WLAN-Liste speichern; betrifft die Aenderung das ausgewaehlte WLAN, sofort uebernehmen lassen
    (nur Liste und Auswahl - der AP und vorgemerkte AP-Aenderungen bleiben unberuehrt)."""
    request_id = _new_request_id(":wifi") if apply else None
    if request_id:
        _refuse_in_games_mode()
        # Eine noch nicht fertige "Jetzt anwenden"-Anforderung (z.B. Umzug der Waage) nicht ueberschreiben -
        # sonst ginge die vorgemerkte Aenderung am Waage-WLAN verloren. Eine andere WLAN-Auswahl schon.
        st = _state()
        pending = st.get("network_apply_request", "")
        if pending and pending != st.get("network_apply_done") and not pending.endswith(":wifi"):
            raise HTTPException(status_code=409, detail="Gerade wird eine Netzwerkänderung angewendet – "
                                                        "bitte warten, bis sie fertig ist.")
    try:
        with db_cursor() as (conn, _):
            net.save(conn, s)
            if request_id:
                net.write_state(conn, {"network_apply_request": request_id})
    except net.SettingsError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return request_id


def _find(s: net.NetworkSettings, net_id: str) -> net.WifiNetwork:
    n = next((n for n in s.wifi_networks if n.id == net_id), None)
    if n is None:
        raise HTTPException(status_code=404, detail="WLAN nicht gefunden.")
    return n


def _apply_fields(n: net.WifiNetwork, payload: WifiNetworkIn) -> None:
    if payload.ssid is not None:
        n.ssid = payload.ssid.strip()
    if payload.password:
        n.password = payload.password
    if payload.security is not None:
        if payload.security not in net.SECURITY_CHOICES:
            raise HTTPException(status_code=400, detail="Unbekannte Verschlüsselung.")
        n.security = payload.security
        if payload.security == "open":
            n.password = ""
    if payload.hidden is not None:
        n.hidden = payload.hidden


@router.post("/wifi")
def add_wifi(payload: WifiNetworkIn):
    s = _load()
    n = net.WifiNetwork(id=net.WifiNetwork.new_id(), ssid="")
    _apply_fields(n, payload)
    s.wifi_networks.append(n)
    # Gespeichert wird nur; verbunden wird erst, wenn es im Dropdown ausgewaehlt wird
    return {"ok": True, "network": _public_wifi(n), "request_id": _save_wifi(s, apply=False)}


@router.post("/wifi/disconnect")
def disconnect_wifi():
    """Stick mit keinem WLAN verbinden (Auswahl "nicht verbinden")."""
    s = _load()
    s.wifi_selected = ""
    return {"ok": True, "request_id": _save_wifi(s, apply=True)}


def _action_pending(st: dict[str, str]) -> bool:
    try:
        action_id = json.loads(st.get("network_action_request") or "{}").get("id", "")
    except ValueError:
        action_id = ""
    return bool(action_id) and action_id != st.get("network_action_done")


def _request_action(action: dict, action_id: str | None = None) -> str:
    if _action_pending(_state()):
        raise HTTPException(status_code=409, detail="Es läuft noch ein Test oder Verbindungsaufbau.")
    action_id = action_id or _new_request_id()
    with db_cursor() as (conn, _):
        net.write_state(conn, {"network_action_request": json.dumps({"id": action_id, **action}, ensure_ascii=False)})
    return action_id


@router.post("/wifi/test")
def test_wifi(payload: WifiTestIn):
    """Zugangsdaten auf dem USB-Stick ausprobieren, ohne zu speichern (dauert bis zu ~45 s)."""
    _refuse_in_games_mode()
    password = payload.password or ""
    if not password and payload.id:
        password = _find(_load(), payload.id).password
    candidate = net.WifiNetwork(id="test", ssid=payload.ssid.strip(), password=password,
                                security=payload.security or "auto", hidden=bool(payload.hidden))
    try:
        net.validate_network(candidate, _load().ap_ssid)
    except net.SettingsError as e:
        raise HTTPException(status_code=400, detail=str(e))
    # Das Passwort geht ueber eine Datei im Arbeitsspeicher an den Netzwerkdienst, nicht ueber die Datenbank
    action_id = _new_request_id()
    if _action_pending(_state()):
        raise HTTPException(status_code=409, detail="Es läuft noch ein Test oder Verbindungsaufbau.")
    if candidate.password and not ramfile.write_json(ramfile.WIFI_TEST_FILE,
                                                     {"id": action_id, "password": candidate.password}, mode=0o600):
        raise HTTPException(status_code=500, detail="Test konnte nicht vorbereitet werden.")
    try:
        _request_action({"type": "test", "network": {
            "ssid": candidate.ssid, "password": "", "security": candidate.security, "hidden": candidate.hidden}},
            action_id)
    except BaseException:
        ramfile.remove(ramfile.WIFI_TEST_FILE)
        raise
    return {"ok": True, "action_id": action_id}


@router.put("/wifi/{net_id}")
def update_wifi(net_id: str, payload: WifiNetworkIn):
    s = _load()
    n = _find(s, net_id)
    _apply_fields(n, payload)
    return {"ok": True, "network": _public_wifi(n), "request_id": _save_wifi(s, apply=n.id == s.wifi_selected)}


@router.delete("/wifi/{net_id}")
def delete_wifi(net_id: str):
    s = _load()
    n = _find(s, net_id)
    s.wifi_networks.remove(n)
    was_selected = s.wifi_selected == n.id
    if was_selected:
        s.wifi_selected = ""
    return {"ok": True, "request_id": _save_wifi(s, apply=was_selected)}


@router.post("/wifi/{net_id}/connect")
def connect_wifi(net_id: str):
    """Dieses WLAN auswaehlen: der Stick verbindet sich nur noch damit."""
    s = _load()
    _find(s, net_id)
    s.wifi_selected = net_id
    return {"ok": True, "request_id": _save_wifi(s, apply=True)}


@router.get("/action")
def action_status():
    st = _state()
    try:
        result = json.loads(st.get("network_action_result") or "{}")
    except ValueError:
        result = {}
    try:
        current = json.loads(st.get("network_action_request") or "{}").get("id", "")
    except ValueError:
        current = ""
    return {"pending": _action_pending(st), "action_id": current, "result": result}


@router.get("/secret/wifi/{net_id}")
def get_wifi_password_secret(net_id: str, request: Request):
    _require_local(request)
    return {"ok": True, "value": _find(_load(), net_id).password}


def _applied(st: dict[str, str]) -> net.NetworkSettings | None:
    """Angewendeter Stand mit Passwoertern (secrets.json, Abschnitt "applied")."""
    with db_cursor() as (conn, _):
        return net.applied_from_json(conn, st.get("network_applied"))


def _scale_can_follow(s: net.NetworkSettings, applied: net.NetworkSettings, st: dict[str, str]) -> tuple[bool, str]:
    """Kann die Waage die geaenderten Zugangsdaten des Waage-WLANs selbst uebernehmen?"""
    after = "Danach musst du die Waage über ihren Fallback-AP umstellen."
    if s.ap_ip != applied.ap_ip:
        return False, f"Die IP des Waage-WLANs ändert sich – die kann der Pi nicht an die Waage übertragen. {after}"
    from common.runtime import seconds_since
    with db_cursor() as (_, cur):
        row = cur.execute("SELECT last_seen_at FROM devices ORDER BY last_seen_at DESC LIMIT 1").fetchone()
    age = seconds_since(row["last_seen_at"]) if row else None
    if age is None or age > OFFLINE_THRESHOLD_SECONDS:
        return False, f"Die Waage ist nicht erreichbar und kann die neuen Zugangsdaten nicht übernehmen. {after}"
    try:
        feature = int(st.get("esp_wifi_switch") or 0)
    except ValueError:
        feature = 0
    switch_age = seconds_since(st.get("esp_wifi_switch_at"))
    if feature < 1 or switch_age is None or switch_age > OFFLINE_THRESHOLD_SECONDS:
        return False, ("Die Firmware der Waage kann neue Zugangsdaten noch nicht übernehmen – am besten zuerst "
                       f"die Waage aktualisieren. {after}")
    return True, ""


@router.post("/apply")
def apply_network_config(payload: NetworkApplyIn | None = None):
    """Gespeicherte Einstellungen anwenden lassen (asynchron durch den Netzwerkdienst).

    Aendern sich Name/Passwort des Waage-WLANs, zieht die Waage mit um (":transfer"). Kann sie das nicht,
    braucht es eine ausdrueckliche Bestaetigung (need_confirm), sonst verliert sie den Pi.
    """
    s = _load()
    try:
        net.validate(s)
    except net.SettingsError as e:
        raise HTTPException(status_code=400, detail=str(e))
    st = _state()
    applied = _applied(st)
    suffix = ""
    if applied and (s.ap_ssid, s.ap_password, s.ap_ip) != (applied.ap_ssid, applied.ap_password, applied.ap_ip):
        can, why = _scale_can_follow(s, applied, st)
        if can:
            suffix = ":transfer"
        elif payload and payload.confirm_without_scale:
            suffix = ":confirmed"
        else:
            return {"ok": False, "need_confirm": True, "status": "confirm", "message": why}
    request_id = _new_request_id(suffix)
    with db_cursor() as (conn, _):
        net.write_state(conn, {"network_apply_request": request_id})
    active = _service_active()
    if active is False:
        return {"ok": False, "status": "error: Netzwerkdienst läuft nicht", "request_id": request_id,
                "message": "Netzwerkdienst wage-pi-network läuft nicht – Einstellungen werden beim nächsten Start angewendet."}
    msg = ("Die Waage zieht mit ins geänderte Waage-WLAN – das dauert bis zu 3 Minuten."
           if suffix == ":transfer" else "Wird angewendet – die Verbindung kann kurz abbrechen.")
    return {"ok": True, "status": "requested", "request_id": request_id, "transfer": suffix == ":transfer", "message": msg}


@router.get("/status")
def network_status():
    s = _load()
    st = _state()
    try:
        live = json.loads(st.get("network_status") or "{}")
    except ValueError:
        live = {}
    ap, stick = live.get("ap") or {}, live.get("stick") or {}
    if not live:
        summary = "unbekannt (Netzwerkdienst hat noch nichts gemeldet)"
    elif ap.get("active") and stick.get("connected"):
        summary = f"AP aktiv, USB-Stick verbunden mit {stick.get('ssid')}"
    elif ap.get("active"):
        summary = "AP aktiv"
    else:
        summary = "AP nicht aktiv"
    try:
        transfer = json.loads(st.get("network_transfer") or "null")
    except ValueError:
        transfer = None
    return {
        "status": summary,
        "transfer": transfer,
        "service_active": _service_active(),
        "apply_pending": bool(st.get("network_apply_request")) and st.get("network_apply_request") != st.get("network_apply_done"),
        "request_id": st.get("network_apply_request", ""),
        "network": live,
        **_to_public(s),
    }
