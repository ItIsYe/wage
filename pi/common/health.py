"""Gesundheitswerte des Pi: Unterspannung/Drosselung, Temperatur, Speicher, SD-Karte, Laufzeit.

Nur Standardbibliothek; jeder Wert ist einzeln optional (None, wenn er auf diesem Geraet nicht lesbar ist -
z.B. in den Tests oder auf einem PC).
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

# Bits von get_throttled (Raspberry-Pi-Firmware)
UNDERVOLTAGE_NOW = 0x1
FREQ_CAPPED_NOW = 0x2
THROTTLED_NOW = 0x4
TEMP_LIMIT_NOW = 0x8
UNDERVOLTAGE_SINCE_BOOT = 0x10000
FREQ_CAPPED_SINCE_BOOT = 0x20000
THROTTLED_SINCE_BOOT = 0x40000
TEMP_LIMIT_SINCE_BOOT = 0x80000

THROTTLED_SYSFS = Path("/sys/devices/platform/soc/soc:firmware/get_throttled")
THERMAL = Path("/sys/class/thermal/thermal_zone0/temp")
HWMON = Path("/sys/class/hwmon")


def _undervoltage_alarm() -> bool | None:
    """Spannungswaechter des Kernels (hwmon "rpi_volt", in0_lcrit_alarm): 1 solange Unterspannung."""
    try:
        for dev in HWMON.iterdir():
            try:
                if (dev / "name").read_text().strip() == "rpi_volt":
                    return (dev / "in0_lcrit_alarm").read_text().strip() == "1"
            except OSError:
                continue
    except OSError:
        pass
    return None


def throttled() -> int | None:
    """Bits von get_throttled; None, wenn nicht lesbar (kein Pi). Reihenfolge: sysfs (ohne Prozessstart),
    vcgencmd, sonst nur der Spannungswaechter des Kernels (dann nur Bit 0)."""
    try:
        return int(THROTTLED_SYSFS.read_text().strip(), 16)
    except (OSError, ValueError):
        pass
    if shutil.which("vcgencmd"):
        try:
            out = subprocess.run(["vcgencmd", "get_throttled"], capture_output=True, text=True, timeout=3).stdout
            return int(out.strip().split("=", 1)[1], 16)
        except (OSError, subprocess.SubprocessError, IndexError, ValueError):
            pass
    alarm = _undervoltage_alarm()
    return None if alarm is None else (UNDERVOLTAGE_NOW if alarm else 0)


def decode_throttled(value: int | None) -> dict | None:
    if value is None:
        return None
    return {
        "raw": f"0x{value:x}",
        "undervoltage_now": bool(value & UNDERVOLTAGE_NOW),
        "undervoltage_since_boot": bool(value & UNDERVOLTAGE_SINCE_BOOT),
        "throttled_now": bool(value & (THROTTLED_NOW | FREQ_CAPPED_NOW)),
        "throttled_since_boot": bool(value & (THROTTLED_SINCE_BOOT | FREQ_CAPPED_SINCE_BOOT)),
        "temp_limit_now": bool(value & TEMP_LIMIT_NOW),
        "temp_limit_since_boot": bool(value & TEMP_LIMIT_SINCE_BOOT),
    }


def cpu_temp_c() -> float | None:
    try:
        return round(int(THERMAL.read_text().strip()) / 1000.0, 1)
    except (OSError, ValueError):
        return None


def memory() -> dict | None:
    """Arbeitsspeicher in MB (total, available)."""
    try:
        info = {}
        for line in Path("/proc/meminfo").read_text().splitlines():
            key, _, rest = line.partition(":")
            if key in ("MemTotal", "MemAvailable"):
                info[key] = int(rest.split()[0]) // 1024
        return {"total_mb": info["MemTotal"], "available_mb": info["MemAvailable"]}
    except (OSError, ValueError, KeyError, IndexError):
        return None


def disk(path: Path | str) -> dict | None:
    """Belegung des Dateisystems (SD-Karte) in GB und Prozent."""
    try:
        u = shutil.disk_usage(str(path))
    except OSError:
        return None
    return {"total_gb": round(u.total / 1e9, 1), "free_gb": round(u.free / 1e9, 1),
            "used_pct": round(100 * u.used / u.total, 1) if u.total else 0.0}


def uptime_s() -> float | None:
    try:
        return float(Path("/proc/uptime").read_text().split()[0])
    except (OSError, ValueError, IndexError):
        return None


def load_avg() -> list[float] | None:
    try:
        return [round(x, 2) for x in os.getloadavg()]
    except OSError:
        return None


def warning_items(throttle: dict | None, temp: float | None, mem: dict | None, sd: dict | None) -> list[tuple[str, str]]:
    """Hinweise mit festem Schluessel (zum Quittieren): [(schluessel, text)], leer = alles in Ordnung."""
    out = []
    if throttle:
        if throttle["undervoltage_now"]:
            out.append(("undervoltage_now", "Unterspannung – Netzteil zu schwach oder Kabel zu dünn (LED-Strom wird gesenkt)"))
        elif throttle["undervoltage_since_boot"]:
            out.append(("undervoltage_boot", "Seit dem Start gab es Unterspannung – Netzteil/Kabel prüfen"))
        if throttle["throttled_now"] and not throttle["undervoltage_now"]:
            out.append(("throttled", "Prozessor wird gedrosselt"))
    if temp is not None and temp >= 80:
        out.append(("temp", f"Prozessor sehr warm ({temp:.0f} °C)"))
    if mem and mem["total_mb"] and mem["available_mb"] < 0.1 * mem["total_mb"]:
        out.append(("memory", f"Arbeitsspeicher fast voll ({mem['available_mb']} MB frei)"))
    if sd and sd["used_pct"] >= 90:
        out.append(("sd", f"SD-Karte fast voll ({sd['free_gb']} GB frei)"))
    return out


# Quittieren deckt mit ab: wer "Unterspannung jetzt" quittiert, will danach nicht "seit dem Start" sehen
ACK_IMPLIES = {"undervoltage_now": ("undervoltage_boot",)}


def warnings(throttle: dict | None, temp: float | None, mem: dict | None, sd: dict | None) -> list[str]:
    """Kurze Hinweise fuer die Oberflaeche (leer = alles in Ordnung)."""
    return [text for _, text in warning_items(throttle, temp, mem, sd)]
