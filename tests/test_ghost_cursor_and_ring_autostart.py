"""Tests for Sprint 4: PyQt6 GhostCursorOverlay & BackgroundRingRecorder auto-start."""

from __future__ import annotations

import os
import time

import numpy as np
import pytest

from desktop_ambient_ai.config import RingBufferConfig
from desktop_ambient_ai.human_adapter import GhostCursorState, VisionOrganAdapter
from desktop_ambient_ai.vision.ring_buffer import BackgroundRingRecorder, RollingVideoBuffer


def test_ghost_cursor_overlay_widget_and_bridge_offscreen() -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtCore import Qt
    from PyQt6.QtWidgets import QApplication

    from desktop_ambient_ai.ui.ghost_cursor import GhostCursorBridge, GhostCursorOverlay

    app = QApplication.instance() or QApplication([])
    overlay = GhostCursorOverlay()
    bridge = GhostCursorBridge()
    bridge.state_changed.connect(overlay.apply_state)

    flags = overlay.windowFlags()
    assert bool(flags & Qt.WindowType.FramelessWindowHint)
    assert bool(flags & Qt.WindowType.WindowStaysOnTopHint)
    assert bool(flags & Qt.WindowType.WindowTransparentForInput)
    assert overlay.isVisible() is False

    adapter = VisionOrganAdapter(
        display_mode="wayland",
        on_ghost_cursor=bridge.state_changed.emit,
    )
    adapter.update_ghost_cursor(
        visible=True,
        x=320,
        y=240,
        label="hu.ma.n · clicking Export",
        target_rect={"x": 300, "y": 225, "width": 120, "height": 34},
    )
    app.processEvents()
    assert overlay.isVisible() is True
    assert overlay.current_state.x == 320
    assert overlay.current_state.label == "hu.ma.n · clicking Export"

    # Trigger paint path cleanly offscreen
    overlay.repaint()
    app.processEvents()

    # Hide cleanly on takeover or completion
    adapter.update_ghost_cursor(visible=False)
    app.processEvents()
    assert overlay.isVisible() is False
    overlay.close()


def test_background_ring_recorder_samples_and_yields_under_load() -> None:
    rb = RollingVideoBuffer(RingBufferConfig(max_memory_mb=5, sample_interval_s=0.5, diff_threshold=1.0))
    counter = {"n": 0}

    def _fake_capture():
        counter["n"] += 1
        img = np.zeros((120, 160, 3), dtype=np.uint8)
        img[:, :, 0] = (counter["n"] * 45) % 255
        return img

    rec = BackgroundRingRecorder(ring_buffer=rb, capture_fn=_fake_capture)
    rec.start()
    try:
        deadline = time.time() + 2.0
        while rb.stats()["frame_count"] < 1 and time.time() < deadline:
            time.sleep(0.05)
        assert rb.stats()["frame_count"] >= 1

        # Simulate heavy gaming/GPU load -> recorder yields cleanly
        rb.paused_for_load = True
        count_before = rb.stats()["frame_count"]
        time.sleep(0.6)
        assert rb.stats()["frame_count"] == count_before
    finally:
        rec.stop()
