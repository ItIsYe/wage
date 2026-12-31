"""Bildschirm ein- und ausschalten.

- DSI-Displays: Backlight unter /sys/class/backlight (BACKLIGHT).
- HDMI-Monitore (kein Backlight-Geraet): unter Wayland (labwc) per wlopm (nur das Signal, DPMS), sonst wlr-randr
  (schaltet den Ausgang ab). Das Schwarzbild (Monitor bleibt an) steuert screen_save.py ueber den Kiosk.
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

# HDMI-Ausgang fuer wlr-randr/wlopm, z.B. "HDMI-A-1"; leer = alle Ausgaenge
DISPLAY_OUTPUT = os.getenv("WAGE_PI_DISPLAY_OUTPUT", "").strip()
DISPLAY_CMD_TIMEOUT = 5


def find_backlight() -> Path | None:
    """Backlight des Displays: WAGE_PI_BACKLIGHT oder das erste Geraet unter /sys/class/backlight.
    Vorher fest 10-0045 (offizielles 7"-DSI-Display); bei anderen Displays blieb der Bildschirm an."""
    override = os.getenv("WAGE_PI_BACKLIGHT")
    if override:
        return Path(override)
    found = sorted(Path("/sys/class/backlight").glob("*/brightness"))
    return found[0] if found else None


BACKLIGHT = find_backlight()


def max_brightness() -> int:
    try:
        return int((BACKLIGHT.parent / "max_brightness").read_text().strip())
    except (AttributeError, OSError, ValueError):
        return 255


def set_backlight(value: str) -> bool:
    """Wert ins Backlight schreiben; False ohne Backlight-Geraet (HDMI)."""
    if BACKLIGHT is None:
        return False
    try:
        BACKLIGHT.write_text(value)
        return True
    except OSError:
        return False


def wayland_env() -> dict | None:
    """Umgebung fuer Wayland-Werkzeuge. Der Dienst laeuft als wage, aber ohne Desktop-Sitzung:
    XDG_RUNTIME_DIR und WAYLAND_DISPLAY werden aus /run/user/<uid> ergaenzt.
    None, wenn (noch) kein Wayland-Compositor laeuft."""
    env = dict(os.environ)
    runtime = env.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    env["XDG_RUNTIME_DIR"] = runtime
    if not env.get("WAYLAND_DISPLAY"):
        sockets = sorted(p.name for p in Path(runtime).glob("wayland-*") if not p.name.endswith(".lock"))
        if not sockets:
            return None
        env["WAYLAND_DISPLAY"] = sockets[0]
    return env


def _run(cmd: list[str], env: dict) -> bool:
    try:
        return subprocess.run(cmd, env=env, capture_output=True, timeout=DISPLAY_CMD_TIMEOUT).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def wayland_outputs(env: dict) -> list[str]:
    """Namen aller Ausgaenge laut wlr-randr (auch abgeschaltete), z.B. ["HDMI-A-1"]."""
    try:
        out = subprocess.run(["wlr-randr"], env=env, capture_output=True, text=True,
                             timeout=DISPLAY_CMD_TIMEOUT).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    return [line.split()[0] for line in out.splitlines() if line.strip() and not line[0].isspace()]


def power(on: bool) -> bool:
    """HDMI-Bildschirm ein-/ausschalten. Bevorzugt wlopm: schaltet nur das Signal ab (DPMS), Fensterlayout und
    Kiosk bleiben unberuehrt. Sonst wlr-randr --off/--on, das den Ausgang komplett deaktiviert."""
    env = wayland_env()
    if env is None:
        return False
    state = "--on" if on else "--off"
    if shutil.which("wlopm") and _run(["wlopm", state, DISPLAY_OUTPUT or "*"], env):
        return True
    if shutil.which("wlr-randr"):
        outputs = [DISPLAY_OUTPUT] if DISPLAY_OUTPUT else wayland_outputs(env)
        results = [_run(["wlr-randr", "--output", name, state], env) for name in outputs]
        return any(results)
    return False
