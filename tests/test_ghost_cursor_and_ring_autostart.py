"""Tests for Sprint 4: PyQt6 GhostCursorOverlay & BackgroundRingRecorder auto-start."""

from __future__ import annotations

import os
import time

import numpy as np

from desktop_ambient_ai.config import RingBufferConfig
from desktop_ambient_ai.human_adapter import VisionOrganAdapter
from desktop_ambient_ai.vision.ring_buffer import (
    BackgroundRingRecorder,
    RollingVideoBuffer,
)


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


def test_confirm_prompt_dialog_space_approve_and_esc_deny_offscreen() -> None:
    import asyncio

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtCore import Qt
    from PyQt6.QtGui import QKeyEvent
    from PyQt6.QtWidgets import QApplication

    from desktop_ambient_ai.ui.confirm_dialog import (
        ConfirmPromptBridge,
        ConfirmPromptDialog,
    )

    app = QApplication.instance() or QApplication([])
    dlg = ConfirmPromptDialog()
    bridge = ConfirmPromptBridge()
    bridge.prompt_requested.connect(dlg.show_spec)

    decisions: list[tuple[str, bool]] = []
    dlg.decision_made.connect(lambda pid, ok: decisions.append((pid, ok)))

    adapter = VisionOrganAdapter(
        display_mode="wayland",
        on_confirm_prompt=bridge.prompt_requested.emit,
    )

    # 1. Dispatch vision.confirm_prompt -> Space approves
    res = asyncio.run(
        adapter.dispatch_capability(
            "vision.confirm_prompt",
            {
                "prompt_id": "apr-111111",
                "title": "Approve motor.host_shell?",
                "detail": "Run pytest",
                "capability": "motor.host_shell",
            },
        )
    )
    assert res["ok"] is True
    app.processEvents()
    assert dlg.isVisible() is True

    space_ev = QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_Space, Qt.KeyboardModifier.NoModifier)
    dlg.keyPressEvent(space_ev)
    app.processEvents()
    assert dlg.isVisible() is False
    assert decisions == [("apr-111111", True)]

    # 2. Dispatch second prompt -> Esc denies
    asyncio.run(
        adapter.dispatch_capability(
            "vision.confirm_prompt",
            {
                "prompt_id": "apr-222222",
                "title": "Approve comms.send_external?",
                "detail": "Upload file",
                "capability": "comms.send_external",
            },
        )
    )
    app.processEvents()
    esc_ev = QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier)
    dlg.keyPressEvent(esc_ev)
    app.processEvents()
    assert decisions == [("apr-111111", True), ("apr-222222", False)]
    dlg.close()


def test_adversarial_confirm_dialog_plaintext_queue_and_approval_path_traversal() -> None:
    import asyncio

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtCore import Qt
    from PyQt6.QtGui import QKeyEvent
    from PyQt6.QtWidgets import QApplication

    from desktop_ambient_ai.human_adapter import ConfirmPromptSpec
    from desktop_ambient_ai.ui.confirm_dialog import ConfirmPromptDialog

    app = QApplication.instance() or QApplication([])
    dlg = ConfirmPromptDialog()

    # 1. PlainText format enforced so attacker HTML cannot render/spoof approval dialog
    assert dlg.title_lbl.textFormat() == Qt.TextFormat.PlainText
    assert dlg.detail_lbl.textFormat() == Qt.TextFormat.PlainText

    # 2. Concurrent prompts queue FIFO instead of dropping the first approval
    decisions: list[tuple[str, bool]] = []
    dlg.decision_made.connect(lambda pid, ok: decisions.append((pid, ok)))
    dlg.show_spec(
        ConfirmPromptSpec(
            prompt_id="apr-aaaaaa",
            title="<b>Fake HTML</b>",
            detail="<a href='http://evil'>Click</a>",
            capability="motor.host_shell",
        )
    )
    dlg.show_spec(
        ConfirmPromptSpec(
            prompt_id="apr-bbbbbb",
            title="Second Prompt",
            detail="Details 2",
            capability="comms.send_external",
        )
    )
    app.processEvents()
    assert dlg.isVisible() is True

    # Approve first -> second automatically pops up from FIFO queue!
    dlg.keyPressEvent(QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_Space, Qt.KeyboardModifier.NoModifier))
    app.processEvents()
    assert dlg.isVisible() is True
    assert "Second Prompt" in dlg.title_lbl.text()

    # Deny second -> queue empty, dialog hides
    dlg.keyPressEvent(QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier))
    app.processEvents()
    assert dlg.isVisible() is False
    assert decisions == [("apr-aaaaaa", True), ("apr-bbbbbb", False)]
    dlg.close()

    # 3. Path traversal approval IDs MUST be rejected before making any HTTP call
    called = {"n": 0}

    import httpx

    def _fail_transport(_req: httpx.Request) -> httpx.Response:
        called["n"] += 1
        return httpx.Response(200)

    adapter = VisionOrganAdapter(
        display_mode="wayland",
        transport=httpx.MockTransport(_fail_transport),
    )
    for bad_id in ("apr-../../policy/actions", "apr-../x", "apr-ZZZZZZ", "not-an-apr", "apr-123456\n"):
        ok = asyncio.run(adapter.submit_approval_decision(bad_id, True))
        assert ok is False
    assert called["n"] == 0
