"""Isolated tests for Phase 2 `vi.si.on` upgrades:
- GUI vs. Headless auto-detection (zero PyQt6 required)
- RAM-only visual-diff rolling video ring buffer + privacy masking + "What just happened?"
- `br.ai.n` OpenAI-compatible multimodal client
- Zero-config `hu.ma.n` Organ Protocol adapter (GUI & headless modes + homeostasis throttling)
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx
import numpy as np

from desktop_ambient_ai.config import AppConfig, ProviderConfig, RingBufferConfig, load_config, save_config
from desktop_ambient_ai.human_adapter import VisionOrganAdapter
from desktop_ambient_ai.llm.brain_client import query_brain_once
from desktop_ambient_ai.utils.environment import detect_display_mode, has_graphical_display
from desktop_ambient_ai.vision.ring_buffer import (
    RollingVideoBuffer,
    build_what_happened_payload,
    load_portal_restore_token,
    save_portal_restore_token,
)


def test_display_auto_detection_gui_vs_headless() -> None:
    assert detect_display_mode({"WAYLAND_DISPLAY": "wayland-0"}) in ("wayland", "wsl2_wslg")
    assert detect_display_mode({"DISPLAY": ":0"}) in ("x11", "wsl2_wslg")
    assert detect_display_mode({}) == "headless"
    assert has_graphical_display({}) is False
    assert detect_display_mode({"WAYLAND_DISPLAY": "wayland-0"}, force_headless=True) == "headless"


def test_ring_buffer_visual_diff_privacy_memory_cap_and_what_happened(tmp_path: Path) -> None:
    rb = RollingVideoBuffer(
        RingBufferConfig(
            max_memory_mb=1,
            max_duration_s=60,
            diff_threshold=3.0,
            max_frame_width=640,
            jpeg_quality=75,
        )
    )

    frame_a = np.full((360, 640, 3), 20, dtype=np.uint8)
    frame_b = np.full((360, 640, 3), 210, dtype=np.uint8)
    frame_c = np.zeros((360, 640, 3), dtype=np.uint8)
    frame_c[80:280, 120:520] = (0, 0, 240)  # Red error popup

    # First frame stored; identical static frame deduplicated!
    assert rb.push_frame(frame_a, window_title="Terminal", ts=1000.0) is not None
    assert rb.push_frame(frame_a, window_title="Terminal", ts=1001.0) is None
    assert rb.stats()["skipped_static"] == 1

    # Sensitive windows strictly masked / never stored
    assert rb.push_frame(frame_b, window_title="Bitwarden - Personal Vault", ts=1002.0) is None
    assert rb.push_frame(frame_b, window_title=".env - Visual Studio Code", ts=1003.0) is None
    assert rb.stats()["skipped_privacy"] == 2

    # Visually distinct frames stored and extracted chronologically
    assert rb.push_frame(frame_b, window_title="Browser", ts=1004.0) is not None
    assert rb.push_frame(frame_c, window_title="Crash Dialog", ts=1005.0) is not None
    assert rb.stats()["frame_count"] == 3
    assert rb.stats()["memory_bytes"] <= rb.max_bytes

    payload = build_what_happened_payload(rb, seconds=30.0, max_frames=6, now=1006.0)
    assert payload["frame_count"] == 3
    assert len(payload["images"]) == 3
    assert "Crash Dialog" in payload["messages"][1]["content"]

    # Wayland portal restore token roundtrip
    tok_path = tmp_path / "portal_restore.token"
    save_portal_restore_token("restore-tok-xyz", tok_path)
    assert load_portal_restore_token(tok_path) == "restore-tok-xyz"


def test_brain_provider_config_and_headless_multimodal_query(tmp_path: Path) -> None:
    cfg_path = tmp_path / "config.json"
    cfg = AppConfig(provider=ProviderConfig(type="brain", brain_url="http://127.0.0.1:8000", brain_model="Bob"))
    save_config(cfg, cfg_path)
    loaded = load_config(cfg_path)
    assert loaded.provider.type == "brain"
    assert loaded.provider.brain_url == "http://127.0.0.1:8000"
    assert loaded.ring_buffer.max_memory_mb == 25

    captured_body = {}

    def _mock_handler(request: httpx.Request) -> httpx.Response:
        nonlocal captured_body
        captured_body = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={"choices": [{"message": {"role": "assistant", "content": "CUDA OOM dialog detected."}}]},
        )

    reply = asyncio.run(
        query_brain_once(
            loaded.provider,
            [{"role": "user", "content": "What just happened?"}],
            images=["ZmFrZS1qcGVn"],
            transport=httpx.MockTransport(_mock_handler),
        )
    )
    assert reply == "CUDA OOM dialog detected."
    assert captured_body["model"] == (loaded.provider.brain_model_vision or loaded.provider.brain_model)
    parts = captured_body["messages"][-1]["content"]
    assert any(p.get("type") == "image_url" for p in parts)


def test_vision_organ_adapter_gui_vs_headless_and_throttling() -> None:
    store: dict = {"organs": {}, "gpu_util": 10.0, "profile": "dedicated"}

    def _mock_body_handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/v1/organs/attach":
            manifest = json.loads(request.content.decode("utf-8"))
            store["organs"][manifest["organ_id"]] = manifest
            return httpx.Response(200, json={"status": "attached"})
        if path == "/v1/organs/heartbeat":
            return httpx.Response(200, json={"status": "ok"})
        if path.startswith("/v1/organs/") and path.endswith("/detach"):
            oid = path.split("/")[3]
            store["organs"].pop(oid, None)
            return httpx.Response(200, json={"status": "detached"})
        if path == "/v1/proprioception":
            return httpx.Response(
                200,
                json={
                    "resource_profile": store["profile"],
                    "hardware": {"gpu_util_pct": store["gpu_util"]},
                },
            )
        return httpx.Response(404, json={"detail": "not found"})

    mock_transport = httpx.MockTransport(_mock_body_handler)

    async def _run() -> None:
        # 1. Standalone when offline
        offline = VisionOrganAdapter(display_mode="wayland", http_url="http://127.0.0.1:19996", bus_token="")
        assert await offline.try_attach() is False
        assert offline.mode == "standalone"

        # 2. GUI mode advertises all 5 capabilities including HUD & ghost cursor
        gui_adapter = VisionOrganAdapter(display_mode="wayland", bus_token="tok", transport=mock_transport)
        assert await gui_adapter.try_attach() is True
        gui_caps = {c["name"] for c in store["organs"]["vision-primary"]["capabilities"]}
        assert {"vision.screenshot", "vision.ring_buffer", "vision.hud_overlay", "vision.confirm_prompt", "vision.ghost_cursor"} <= gui_caps
        assert gui_adapter.ring_buffer.paused_for_load is False

        # Ghost cursor updates visibly in GUI mode
        gc = gui_adapter.update_ghost_cursor(visible=True, x=420, y=300, label="hu.ma.n clicking Submit")
        assert gc.visible is True and gc.x == 420

        # Homeostasis high-GPU shared_work automatically throttles background ring capture!
        store["profile"] = "shared_work"
        store["gpu_util"] = 85.0
        assert await gui_adapter.send_heartbeat() is True
        assert gui_adapter.ring_buffer.paused_for_load is True
        await gui_adapter.detach()

        # 3. Headless mode omits GUI-only capabilities & pauses capture automatically
        hl_adapter = VisionOrganAdapter(organ_id="vision-headless", display_mode="headless", bus_token="tok", transport=mock_transport)
        assert await hl_adapter.try_attach() is True
        hl_caps = {c["name"] for c in store["organs"]["vision-headless"]["capabilities"]}
        assert "vision.screenshot" in hl_caps
        assert "vision.ring_buffer" in hl_caps
        assert "vision.hud_overlay" not in hl_caps
        assert "vision.ghost_cursor" not in hl_caps
        assert hl_adapter.update_ghost_cursor(visible=True, x=10, y=10).visible is False
        assert hl_adapter.ring_buffer.paused_for_load is True
        await hl_adapter.detach()

    asyncio.run(_run())


def test_round8_vision_hud_notify_send_uses_option_terminator() -> None:
    from unittest.mock import patch

    adapter = VisionOrganAdapter(display_mode="wayland")

    async def _run() -> None:
        with (
            patch("shutil.which", return_value="/usr/bin/notify-send"),
            patch("subprocess.Popen") as mock_popen,
        ):
            res = await adapter.dispatch_capability(
                "vision.hud_overlay",
                {"title": "--urgency=critical", "text": "-i malicious"},
            )
            assert res["ok"] is True
            argv = mock_popen.call_args.args[0]
            assert "--" in argv
            sep = argv.index("--")
            assert argv[sep + 1] == "--urgency=critical"
            assert argv[sep + 2] == "-i malicious"

    asyncio.run(_run())
