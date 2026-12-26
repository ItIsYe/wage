"""Gespraech mit der Waage beim Umzug in ein geaendertes Waage-WLAN (Firmware: wifi_switch.h).

Die Waage merkt neue Zugangsdaten nur vor und bestaetigt sie mit einer Pruefsumme, ohne das Passwort
zurueckzuschicken. Freigegeben wird erst, wenn sie sich ueber den umgestellten AP gemeldet hat.
"""
from __future__ import annotations

import hashlib
import json
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

TIMEOUT = 8


def checksum(ssid: str, password: str) -> str:
    """Wie die Firmware: SHA-256 ueber "SSID\\nPasswort" als Hex."""
    return hashlib.sha256(f"{ssid}\n{password}".encode("utf-8")).hexdigest()


@dataclass
class Reply:
    ok: bool
    status: int
    data: dict = field(default_factory=dict)
    error: str = ""

    @property
    def message(self) -> str:
        return str(self.data.get("message") or self.error or f"HTTP {self.status}")


class ScaleClient:
    def post(self, ip: str, path: str, form: dict[str, str]) -> Reply:
        body = urllib.parse.urlencode(form).encode("utf-8")
        req = urllib.request.Request(f"http://{ip}{path}", data=body, method="POST",
                                     headers={"Content-Type": "application/x-www-form-urlencoded"})
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
                return Reply(True, resp.status, _json(resp.read()))
        except urllib.error.HTTPError as e:
            return Reply(False, e.code, _json(e.read()))
        except (urllib.error.URLError, OSError, ValueError) as e:
            return Reply(False, 0, error=str(getattr(e, "reason", e)))


def _json(raw: bytes) -> dict:
    try:
        data = json.loads(raw.decode("utf-8", errors="replace") or "{}")
        return data if isinstance(data, dict) else {}
    except ValueError:
        return {}
