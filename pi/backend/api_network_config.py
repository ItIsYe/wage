"""Netzwerk-Konfiguration der Weboberflaeche.

Die Oberflaeche speichert hier nur Einstellungen. Angewendet werden sie vom Netzwerkdienst
wage-pi-network (network/service.py): "Jetzt anwenden" legt eine Anforderung in app_state ab,
der Dienst setzt sie um und meldet das Ergebnis in network_status / last_network_apply_status.
"""
from __future__ import annotations

import json
import secrets
import subprocess
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Request

from common.runtime import get_pi_ip
from network import adapters as adapters_mod
from network import settings as net
from network.nm import terse_fields

from .database import db_cursor
from .schemas import NetworkConfigIn

router = APIRouter(prefix="/api/v1/config/network", tags=["network-config"])

AP_MODES = set(net.MODES)          # in allen Modi laeuft der AP fuer die Waage
MODE_LABELS = net.MODE_LABELS
SERVICE = "wage-pi-network"
STATE_KEYS = ("network_status", "network_apply_request", "network_apply_done",
              "last_network_apply_status", "last_network_apply_at")


def _load() -> net.NetworkSettings:
    with db_cursor() as (conn, _):
        net.migrate(conn)
        return net.load(conn)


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
    first = s.wifi_networks[0] if s.wifi_networks else None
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
        "wifi_networks": [{"id": n.id, "ssid": n.ssid, "password_set": bool(n.password), "security": n.security,
                           "autoconnect": n.autoconnect, "hidden": n.hidden} for n in s.wifi_networks],
        # Bis die WLAN-Liste eine eigene Oberflaeche hat: erstes WLAN der Liste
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
        ssid = upd["client_ssid"].strip()
        first = s.wifi_networks[0] if s.wifi_networks else None
        if not ssid:
            if first:
                s.wifi_networks.pop(0)
        elif first:
            first.ssid = ssid
            if upd.get("client_password"):
                first.password = upd["client_password"]
        else:
            s.wifi_networks.insert(0, net.WifiNetwork(id=net.WifiNetwork.new_id(), ssid=ssid,
                                                      password=upd.get("client_password") or ""))
    elif upd.get("client_password") and s.wifi_networks:
        s.wifi_networks[0].password = upd["client_password"]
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
    return {"ok": True, "value": s.wifi_networks[0].password if s.wifi_networks else ""}


@router.post("/apply")
def apply_network_config():
    """Gespeicherte Einstellungen anwenden lassen (asynchron durch den Netzwerkdienst)."""
    s = _load()
    try:
        net.validate(s)
    except net.SettingsError as e:
        raise HTTPException(status_code=400, detail=str(e))
    request_id = f"{datetime.now(timezone.utc).isoformat()}-{secrets.token_hex(3)}"
    with db_cursor() as (conn, _):
        net.write_state(conn, {"network_apply_request": request_id})
    active = _service_active()
    if active is False:
        return {"ok": False, "status": "error: Netzwerkdienst läuft nicht", "request_id": request_id,
                "message": "Netzwerkdienst wage-pi-network läuft nicht – Einstellungen werden beim nächsten Start angewendet."}
    return {"ok": True, "status": "requested", "request_id": request_id,
            "message": "Wird angewendet – die Verbindung kann kurz abbrechen."}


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
    return {
        "status": summary,
        "service_active": _service_active(),
        "apply_pending": bool(st.get("network_apply_request")) and st.get("network_apply_request") != st.get("network_apply_done"),
        "request_id": st.get("network_apply_request", ""),
        "network": live,
        **_to_public(s),
    }
