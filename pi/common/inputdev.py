"""Eingabegeraete erkennen (Touch, Maus, Tastatur).

Gemeinsam fuer den Bildschirm-Dienst (screen/screen_save.py, liest die Geraete per evdev) und die Diagnose im
Backend (/api/v1/screen/diagnostics, liest /proc/bus/input/devices - dafuer braucht es keine Rechte).
"""
from __future__ import annotations

import os


class Codes:
    """Linux input-event-codes (dieselben Werte wie evdev.ecodes)."""
    EV_SYN, EV_KEY, EV_REL, EV_ABS = 0, 1, 2, 3
    ABS_X, ABS_Y, ABS_MT_POSITION_X = 0x00, 0x01, 0x35
    REL_X = 0x00
    KEY_A, KEY_SPACE = 30, 57
    BTN_LEFT, BTN_TOUCH, BTN_STYLUS = 0x110, 0x14A, 0x14B


def classify(caps: dict, ecodes=Codes) -> str | None:
    """Art eines Eingabegeraets aus seinen Faehigkeiten ({Ereignistyp: [Codes]}): touch, mouse, keyboard oder None
    (z.B. Ein/Aus-Taste, HDMI-CEC, Lautstaerke-Regler).

    Touch ist alles mit absoluter Position (x und y) oder Mehrfinger-Position oder BTN_TOUCH: Touchmonitore melden
    sich sehr unterschiedlich (als Touchscreen, als absolute Maus, mit oder ohne BTN_TOUCH)."""
    abs_codes = set(caps.get(ecodes.EV_ABS, []))
    keys = set(caps.get(ecodes.EV_KEY, []))
    rel = set(caps.get(ecodes.EV_REL, []))
    if (ecodes.ABS_MT_POSITION_X in abs_codes or {ecodes.ABS_X, ecodes.ABS_Y} <= abs_codes
            or ecodes.BTN_TOUCH in keys):
        return "touch"
    if ecodes.REL_X in rel and ecodes.BTN_LEFT in keys:
        return "mouse"
    if ecodes.KEY_A in keys and ecodes.KEY_SPACE in keys:
        return "keyboard"
    return None


def _bits(words: str, word_bits: int) -> list[int]:
    """Bitmaske aus /proc ("B: KEY=..."): hexadezimale Woerter, das hoechste zuerst."""
    out = []
    parts = words.split()
    for i, word in enumerate(reversed(parts)):
        try:
            value = int(word, 16)
        except ValueError:
            continue
        bit = 0
        while value:
            if value & 1:
                out.append(i * word_bits + bit)
            value >>= 1
            bit += 1
    return out


def word_bits() -> int:
    """Wortbreite des Kernels (64 auf einem 64-Bit-Kernel, sonst 32) - so breit sind die Woerter in /proc."""
    machine = os.uname().machine
    return 64 if machine in ("aarch64", "arm64", "x86_64") else 32


def parse_proc_devices(text: str, bits: int | None = None) -> list[dict]:
    """/proc/bus/input/devices -> [{name, handlers, events, kind}] (kind wie classify)."""
    bits = bits or word_bits()
    types = {"KEY": Codes.EV_KEY, "REL": Codes.EV_REL, "ABS": Codes.EV_ABS}
    devices = []
    for block in text.strip().split("\n\n"):
        name, handlers, caps = "", [], {}
        for line in block.splitlines():
            if line.startswith("N: Name="):
                name = line.split("=", 1)[1].strip().strip('"')
            elif line.startswith("H: Handlers="):
                handlers = line.split("=", 1)[1].split()
            elif line.startswith("B: "):
                key, _, value = line[3:].partition("=")
                if key in types:
                    caps[types[key]] = _bits(value, bits)
        if not name and not handlers:
            continue
        devices.append({"name": name, "handlers": handlers,
                        "events": [h for h in handlers if h.startswith("event")], "kind": classify(caps)})
    return devices
