"""
Unit tests for Orchestrator state machine, hotkey signals, and slot dispatching.
"""


from PyQt6.QtCore import QRect
from PyQt6.QtWidgets import QApplication

from desktop_ambient_ai.config import AppConfig
from desktop_ambient_ai.orchestrator import AppState, Orchestrator
from desktop_ambient_ai.storage.conversation_store import ConversationStore
from desktop_ambient_ai.tools.tool_registry import ToolRegistry


def test_orchestrator_initialization_and_slots(tmp_path):
    app = QApplication.instance() or QApplication([])

    cfg = AppConfig()
    store = ConversationStore(db_path=tmp_path / "test.db")
    tool_registry = ToolRegistry(config=cfg)

    orchestrator = Orchestrator(
        config=cfg,
        store=store,
        tool_registry=tool_registry,
    )

    assert orchestrator.state == AppState.IDLE

    # Test slots execution
    orchestrator.trigger_quick_chat()
    assert orchestrator.input_modal.isVisible()
    orchestrator.dismiss()

    orchestrator.trigger_conversation()
    assert orchestrator.input_modal.isVisible()
    orchestrator.dismiss()

    orchestrator.trigger_new_conversation()
    assert orchestrator.input_modal.isVisible()
    orchestrator.dismiss()

    # Test snipper slot invocation
    dummy_b64 = "dummy_base64"
    dummy_rect = QRect(100, 100, 400, 300)
    orchestrator.on_region_snipped(b"png", dummy_b64, None, dummy_rect)
    assert orchestrator.input_modal.get_attached_image() == dummy_b64
    orchestrator.input_modal.hide()

    orchestrator.dismiss()
    assert orchestrator.state == AppState.IDLE


def test_orchestrator_conversation_cycling(tmp_path):
    app = QApplication.instance() or QApplication([])

    cfg = AppConfig()
    store = ConversationStore(db_path=tmp_path / "test_cycle.db")
    tool_registry = ToolRegistry(config=cfg)

    # Create 3 distinct conversation threads
    s1 = store.create_session("persistent", title="Chat 1")
    s1.add_message("user", "Hello 1")
    s2 = store.create_session("persistent", title="Chat 2")
    s2.add_message("user", "Hello 2")
    s3 = store.create_session("persistent", title="Chat 3")
    s3.add_message("user", "Hello 3")

    orchestrator = Orchestrator(
        config=cfg,
        store=store,
        tool_registry=tool_registry,
    )

    orchestrator.trigger_conversation()
    assert orchestrator.input_modal.isVisible()

    # Cycle next
    orchestrator.cycle_conversation(1)
    assert orchestrator.input_modal.isVisible()

    # Cycle previous
    orchestrator.cycle_conversation(-1)
    assert orchestrator.input_modal.isVisible()

    orchestrator.dismiss()
    assert orchestrator.state == AppState.IDLE


def test_orchestrator_replay_buffer_trigger_and_cli_arg(tmp_path):
    import numpy as np

    from desktop_ambient_ai.main import parse_args
    from desktop_ambient_ai.vision.ring_buffer import RollingVideoBuffer

    app = QApplication.instance() or QApplication([])
    assert parse_args(["--replay"]).replay is True

    cfg = AppConfig()
    assert cfg.hotkeys.replay_buffer == "<alt>+4"
    ring = RollingVideoBuffer(cfg.ring_buffer)
    img1 = np.zeros((120, 160, 3), dtype=np.uint8)
    img2 = np.full((120, 160, 3), 240, dtype=np.uint8)
    assert ring.push_frame(img1, window_title="Terminal", force=True) is not None
    assert ring.push_frame(img2, window_title="Error Dialog", force=True) is not None

    store = ConversationStore(db_path=tmp_path / "test_replay.db")
    tool_registry = ToolRegistry(config=cfg)
    orchestrator = Orchestrator(
        config=cfg,
        store=store,
        tool_registry=tool_registry,
        ring_buffer=ring,
    )

    # 1. Vision-capable model path (isolated from live Ollama/br.ai.n daemons)
    orchestrator.llm_worker.is_vision_capable = lambda *_a, **_kw: True  # type: ignore[method-assign]
    orchestrator.llm_worker.find_vision_models = lambda *_a, **_kw: ["mock-vision"]  # type: ignore[method-assign]
    attached = orchestrator.trigger_replay_buffer(seconds=30)
    assert attached == 2
    assert len(orchestrator.input_modal.get_attached_images()) == 2
    assert "Replay: 2 frames" in orchestrator.input_modal.img_chip.text()
    assert orchestrator.input_modal.isVisible()
    orchestrator.dismiss()
    assert orchestrator.state == AppState.IDLE

    # 2. Non-vision model fallback warning path
    orchestrator.llm_worker.is_vision_capable = lambda *_a, **_kw: False  # type: ignore[method-assign]
    orchestrator.llm_worker.find_vision_models = lambda *_a, **_kw: []  # type: ignore[method-assign]
    attached_no_v = orchestrator.trigger_replay_buffer(seconds=30)
    assert attached_no_v == 2
    assert "Model lacks vision (2 replay frames)" in orchestrator.input_modal.img_chip.text()
    orchestrator.dismiss()
    assert orchestrator.state == AppState.IDLE


def test_vision_mime_sniffing_and_ring_privacy_enforcement() -> None:
    import time

    import numpy as np

    from desktop_ambient_ai.llm.brain_client import sniff_image_data_url
    from desktop_ambient_ai.vision.ring_buffer import BackgroundRingRecorder, RollingVideoBuffer

    # JPEG replay frames must get image/jpeg, PNG snips must get image/png (never mismatched!)
    assert sniff_image_data_url("/9j/4AAQSkZJRgABAQ").startswith("data:image/jpeg;base64,")
    assert sniff_image_data_url("iVBORw0KGgoAAAANSUhEUg").startswith("data:image/png;base64,")
    assert sniff_image_data_url("UklGRh4AAABXRUJQ").startswith("data:image/webp;base64,")
    assert sniff_image_data_url("data:image/png;base64,abc") == "data:image/png;base64,abc"

    # Privacy leak test: sensitive active window must drop 100% of captured frames
    cfg = AppConfig()
    cfg.ring_buffer.sample_interval_s = 0.05
    ring = RollingVideoBuffer(cfg.ring_buffer)
    frame = np.full((120, 160, 3), 180, dtype=np.uint8)
    rec = BackgroundRingRecorder(
        ring_buffer=ring,
        capture_fn=lambda: frame,
        window_title_fn=lambda: "1Password - Personal Vault",
        is_fullscreen_fn=lambda: False,
    )
    rec.start()
    time.sleep(0.18)
    rec.stop()
    st = ring.stats()
    assert st["frame_count"] == 0
    assert st["skipped_privacy"] >= 1

    # Fullscreen game safety test: fullscreen app must record 0 frames
    ring2 = RollingVideoBuffer(cfg.ring_buffer)
    rec2 = BackgroundRingRecorder(
        ring_buffer=ring2,
        capture_fn=lambda: frame,
        window_title_fn=lambda: "Cyberpunk 2077",
        is_fullscreen_fn=lambda: True,
    )
    rec2.start()
    time.sleep(0.18)
    rec2.stop()
    assert ring2.stats()["frame_count"] == 0


def test_quick_query_injects_live_human_proprioception(tmp_path):
    """When attached to hu.ma.n, vi.si.on quick queries must know attached organs & capabilities."""
    app = QApplication.instance() or QApplication([])
    cfg = AppConfig()
    store = ConversationStore(db_path=tmp_path / "test_prop.db")
    orchestrator = Orchestrator(config=cfg, store=store, tool_registry=ToolRegistry(config=cfg))

    # Standalone (no adapter / not attached): plain system prompt only
    msgs = orchestrator._build_messages_payload("What organs are attached?")
    assert "[hu.ma.n SELF-STATE]" not in msgs[0]["content"]

    class _FakeHumanAdapter:
        def get_proprioception_prompt(self) -> str:
            return "[hu.ma.n SELF-STATE]\nattached_organs: brain-desktop, vision-primary, hands-primary\n[/hu.ma.n SELF-STATE]"

    orchestrator.human_adapter = _FakeHumanAdapter()
    msgs = orchestrator._build_messages_payload("What organs are attached?")
    assert msgs[0]["role"] == "system"
    assert "[hu.ma.n SELF-STATE]" in msgs[0]["content"]
    assert "vision-primary" in msgs[0]["content"]
