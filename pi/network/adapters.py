"""WLAN-Adapter erkennen: eingebautes WLAN (AP fuer die Waage) und USB-Stick (WLAN-Liste).

Die Namen wlan0/wlan1 tauschen je nach Boot-Reihenfolge. Unterschieden wird deshalb ueber den
Geraetepfad (USB oder nicht), gebunden werden die Profile an die feste MAC des WLAN-Chips.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

SYSFS_NET = os.getenv("WAGE_SYSFS_NET", "/sys/class/net")
_MAC_RE = re.compile(r"^([0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}$")


@dataclass(frozen=True)
class Adapter:
    name: str
    usb: bool
    mac: str | None      # feste MAC (wiphy), None wenn nicht lesbar

    @property
    def label(self) -> str:
        return "USB-Stick" if self.usb else "eingebautes WLAN"


def _read(path: Path) -> str:
    try:
        return path.read_text().strip()
    except OSError:
        return ""


def detect(sysfs: str | None = None) -> list[Adapter]:
    base = Path(sysfs or SYSFS_NET)
    result: list[Adapter] = []
    try:
        entries = sorted(base.iterdir())
    except OSError:
        return result
    for entry in entries:
        if not ((entry / "phy80211").exists() or (entry / "wireless").exists()):
            continue
        try:
            device_path = os.path.realpath(entry / "device")
        except OSError:
            device_path = ""
        mac = _read(entry / "phy80211" / "macaddress")
        result.append(Adapter(
            name=entry.name,
            usb="/usb" in device_path,
            mac=mac.upper() if _MAC_RE.match(mac) else None,
        ))
    return result


def roles(adapters: list[Adapter]) -> tuple[Adapter | None, Adapter | None]:
    """(AP-Adapter, Stick). Der AP laeuft auf dem eingebauten WLAN; fehlt es, auf dem einzigen Adapter
    (dann gibt es keinen Stick fuer die WLAN-Liste)."""
    onboard = next((a for a in adapters if not a.usb), None)
    usb = next((a for a in adapters if a.usb), None)
    if onboard is None:
        return usb, None
    return onboard, usb
