"""Zero-Qt display and platform environment auto-detector for `vi.si.on`.

Runs BEFORE PyQt6 is imported so `vi.si.on` never crashes on headless Linux servers,
SSH sessions, Raspberry Pis, or Ubuntu headless GPU mode (`gdm3` stopped).
"""

from __future__ import annotations

import os
import platform
from pathlib import Path
from collections.abc import Mapping


def is_wsl2() -> bool:
    if platform.system().lower() != "linux":
        return False
    if os.environ.get("WSL_DISTRO_NAME") or os.environ.get("WSL_INTEROP"):
        return True
    try:
        txt = Path("/proc/version").read_text(encoding="utf-8", errors="ignore").lower()
        return "microsoft" in txt or "wsl" in txt
    except OSError:
        return False


def detect_display_mode(
    env: Mapping[str, str] | None = None,
    *,
    force_headless: bool = False,
) -> str:
    """Return one of: 'wayland', 'x11', 'wsl2_wslg', 'windows', 'headless'."""
    if force_headless:
        return "headless"
    mapping = env if env is not None else os.environ
    sys_name = platform.system().lower()
    if sys_name == "windows":
        return "windows"
    if sys_name == "darwin":
        return "x11"  # Graphical macOS desktop

    wayland = bool(mapping.get("WAYLAND_DISPLAY", "").strip())
    x11 = bool(mapping.get("DISPLAY", "").strip())
    xdg_type = mapping.get("XDG_SESSION_TYPE", "").strip().lower()

    if is_wsl2() and (wayland or x11):
        return "wsl2_wslg"
    if wayland or xdg_type == "wayland":
        return "wayland"
    if x11 or xdg_type == "x11":
        return "x11"
    return "headless"


def has_graphical_display(
    env: Mapping[str, str] | None = None,
    *,
    force_headless: bool = False,
) -> bool:
    """Return True when a graphical desktop is available for PyQt6 overlays."""
    return detect_display_mode(env=env, force_headless=force_headless) != "headless"
