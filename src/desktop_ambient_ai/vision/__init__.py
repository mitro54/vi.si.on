"""Vision, spatial analysis, and RAM rolling video ring buffer package (lazy imports for headless safety)."""

from __future__ import annotations

from typing import Any

__all__ = [
    "BackgroundRingRecorder",
    "BufferedFrame",
    "MonitorInfo",
    "RollingVideoBuffer",
    "ScreenCapture",
    "SpatialFinder",
    "SpatialResult",
    "ThemeConfig",
]


def __getattr__(name: str) -> Any:
    if name in ("MonitorInfo", "ScreenCapture"):
        from .capture import MonitorInfo, ScreenCapture

        return MonitorInfo if name == "MonitorInfo" else ScreenCapture
    if name in ("SpatialFinder", "SpatialResult", "ThemeConfig"):
        from .spatial_finder import SpatialFinder, SpatialResult, ThemeConfig

        return {"SpatialFinder": SpatialFinder, "SpatialResult": SpatialResult, "ThemeConfig": ThemeConfig}[name]
    if name in ("BackgroundRingRecorder", "BufferedFrame", "RollingVideoBuffer"):
        from .ring_buffer import BackgroundRingRecorder, BufferedFrame, RollingVideoBuffer

        return {
            "BackgroundRingRecorder": BackgroundRingRecorder,
            "BufferedFrame": BufferedFrame,
            "RollingVideoBuffer": RollingVideoBuffer,
        }[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
