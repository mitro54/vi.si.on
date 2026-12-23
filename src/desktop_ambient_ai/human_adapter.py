"""Zero-config `hu.ma.n` Organ Protocol adapter for `vi.si.on`.

Guarantees:
- Works 100% standalone with zero `hu.ma.n` dependency or manual config.
- Auto-discovers `$XDG_RUNTIME_DIR/human/body.sock` (Linux/WSL2) or `127.0.0.1:7700`
  (+ local key / `HUMAN_BUS_TOKEN` / `HUMAN_BODY_URL` for Windows <-> WSL2) and attaches live.
- Dynamically adapts advertised capabilities based on detected `display_mode`:
  - GUI active (`wayland` / `x11` / `wsl2_wslg` / `windows`): advertises
    `vision.screenshot`, `vision.ring_buffer`, `vision.hud_overlay`, `vision.confirm_prompt`, `vision.ghost_cursor`.
  - Headless (`headless`): omits GUI-only capabilities (`vision.hud_overlay`, etc.) so `hu.ma.n`
    automatically routes output to `vo.ic.e` / Telegram / CLI without trying to draw overlays!
- Automatically throttles the RAM rolling video buffer whenever `hu.ma.n` reports `shared_work`
  or `cloud_only` high-load profiles so user games/workloads never stutter.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import platform
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from .utils.environment import detect_display_mode
from .vision.ring_buffer import RollingVideoBuffer, build_what_happened_payload

logger = logging.getLogger("vision-human-adapter")


@dataclass
class GhostCursorState:
    """Visual overlay state rendered by `vi.si.on` when `h.an.ds` acts without hijacking the user's mouse."""

    visible: bool = False
    x: int = 0
    y: int = 0
    label: str = "hu.ma.n"
    target_rect: dict[str, int] | None = None
    updated_at: float = field(default_factory=time.time)


@dataclass
class ConfirmPromptSpec:
    """Lightweight 1-key HUD confirmation prompt shown on screen for tainted/privileged actions."""

    prompt_id: str
    title: str
    detail: str
    capability: str
    allow_key: str = "Space"
    deny_key: str = "Esc"


def _default_socket_path() -> Path:
    override = os.environ.get("HUMAN_BODY_SOCKET", "").strip()
    if override:
        return Path(override)
    xdg = os.environ.get("XDG_RUNTIME_DIR")
    if xdg:
        return Path(xdg) / "human" / "body.sock"
    if platform.system() == "Windows":
        local_app = os.environ.get("LOCALAPPDATA") or str(Path.home())
        return Path(local_app) / "human" / "run" / "body.sock"
    return Path(f"/tmp/human-{os.getuid()}/body.sock")


def _read_local_bus_token() -> str:
    env_tok = os.environ.get("HUMAN_BUS_TOKEN", "").strip()
    if env_tok:
        return env_tok
    override = os.environ.get("HUMAN_LOCAL_KEY_PATH", "").strip()
    if override:
        key_path = Path(override)
    elif platform.system() == "Windows":
        app_data = os.environ.get("APPDATA") or str(Path.home())
        key_path = Path(app_data) / "human" / "local.key"
    else:
        xdg_cfg = os.environ.get("XDG_CONFIG_HOME")
        base = Path(xdg_cfg) if xdg_cfg else Path.home() / ".config"
        key_path = base / "human" / "local.key"
    if key_path.is_file():
        return key_path.read_text(encoding="utf-8").strip()
    return ""


class VisionOrganAdapter:
    """Zero-config Organ Protocol lifecycle adapter for `vi.si.on` (GUI and headless)."""

    def __init__(
        self,
        *,
        organ_id: str = "vision-primary",
        display_mode: str | None = None,
        ring_buffer: RollingVideoBuffer | None = None,
        socket_path: Path | None = None,
        http_url: str | None = None,
        bus_token: str | None = None,
        probe_interval_s: float = 5.0,
        heartbeat_interval_s: float = 5.0,
        asgi_app: Any | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        on_ghost_cursor: Callable[[GhostCursorState], None] | None = None,
        on_hud_overlay: Callable[[dict[str, Any]], None] | None = None,
        on_confirm_prompt: Callable[[ConfirmPromptSpec], None] | None = None,
    ) -> None:
        self.organ_id = organ_id
        self.display_mode = display_mode or detect_display_mode()
        self.ring_buffer = ring_buffer or RollingVideoBuffer()
        self._socket_path = socket_path
        self._http_url = http_url
        self._bus_token = bus_token
        self._probe_interval_s = probe_interval_s
        self._heartbeat_interval_s = heartbeat_interval_s
        self._asgi_app = asgi_app
        self._transport = transport
        self._on_ghost_cursor = on_ghost_cursor
        self._on_hud_overlay = on_hud_overlay
        self._on_confirm_prompt = on_confirm_prompt

        self.mode: str = "standalone"  # "standalone" | "attached"
        self.ghost_cursor = GhostCursorState()
        self.last_hud_overlay: dict[str, Any] | None = None
        self.last_confirm_prompt: ConfirmPromptSpec | None = None
        self.last_proprioception: dict[str, Any] | None = None
        self.last_proprioception_prompt: str = ""
        self._loop_task: asyncio.Task[None] | None = None
        self._rpc_task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()

    @property
    def is_headless(self) -> bool:
        return self.display_mode == "headless"

    def build_manifest(self) -> dict[str, Any]:
        """Build `human-protocol` OrganManifest, dynamically omitting GUI capabilities when headless."""
        capabilities: list[dict[str, Any]] = [
            {
                "name": "vision.screenshot",
                "description": "Capture display or inspect visual image/virtual display input",
                "risk": "read_only",
            },
            {
                "name": "vision.ring_buffer",
                "description": "RAM-only visual-diff rolling buffer for 'What just happened?' & teaching",
                "risk": "read_only",
            },
        ]
        if not self.is_headless:
            capabilities.extend(
                [
                    {
                        "name": "vision.hud_overlay",
                        "description": "Render clutter-avoiding transparent overlay on user monitor",
                        "risk": "low_impact",
                    },
                    {
                        "name": "vision.confirm_prompt",
                        "description": "Display 1-key HUD confirmation prompt for privileged/tainted actions",
                        "risk": "low_impact",
                    },
                    {
                        "name": "vision.ghost_cursor",
                        "description": "Render distinct translucent hu.ma.n cursor/target highlight on desktop",
                        "risk": "low_impact",
                    },
                ]
            )

        return {
            "organ_id": self.organ_id,
            "organ_type": "vision",
            "version": "0.2.0",
            "protocol_version": "1.0",
            "host": platform.node() or "localhost",
            "scaling": "singleton",
            "footprint": {
                "ram_mb": int(self.ring_buffer.config.max_memory_mb) + 96,
                "vram_mb": 0,
                "cpu_weight": 0.1,
                "needs_gui": not self.is_headless,
            },
            "display_mode": self.display_mode,
            "capabilities": capabilities,
            "metadata": {
                "headless_capable": True,
                "ring_buffer_mb_cap": self.ring_buffer.config.max_memory_mb,
            },
        }

    def update_ghost_cursor(
        self,
        *,
        visible: bool,
        x: int = 0,
        y: int = 0,
        label: str = "hu.ma.n",
        target_rect: dict[str, int] | None = None,
    ) -> GhostCursorState:
        """Update ghost-cursor HUD state (no-op visually in headless mode, still tracked)."""
        self.ghost_cursor = GhostCursorState(
            visible=visible and not self.is_headless,
            x=x,
            y=y,
            label=label,
            target_rect=target_rect,
            updated_at=time.time(),
        )
        if self._on_ghost_cursor is not None and not self.is_headless:
            self._on_ghost_cursor(self.ghost_cursor)
        return self.ghost_cursor

    def what_just_happened_payload(
        self,
        question: str = "What just happened on my screen?",
        seconds: float = 30.0,
    ) -> dict[str, Any]:
        return build_what_happened_payload(self.ring_buffer, question=question, seconds=seconds)

    async def dispatch_capability(self, capability: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Dispatch live RPC capability requests from `hu.ma.n`."""
        if capability == "vision.ring_buffer":
            op = str(payload.get("op", "what_happened"))
            if op == "stats":
                return {"ok": True, **self.ring_buffer.stats()}
            return {
                "ok": True,
                **self.what_just_happened_payload(
                    question=str(payload.get("question", "What just happened on my screen?")),
                    seconds=float(payload.get("seconds", 30.0)),
                ),
            }
        if capability == "vision.ghost_cursor":
            st = self.update_ghost_cursor(
                visible=bool(payload.get("visible", True)),
                x=int(payload.get("x", 0)),
                y=int(payload.get("y", 0)),
                label=str(payload.get("label", "hu.ma.n")),
                target_rect=payload.get("target_rect"),
            )
            return {
                "ok": True,
                "visible": st.visible,
                "x": st.x,
                "y": st.y,
                "label": st.label,
                "headless": self.is_headless,
            }
        if capability == "vision.hud_overlay":
            text = str(payload.get("text", "")).strip()
            title = str(payload.get("title", "hu.ma.n")).strip() or "hu.ma.n"
            duration_ms = int(payload.get("duration_ms", 4500))
            if self.is_headless:
                return {
                    "ok": False,
                    "displayed": False,
                    "headless": True,
                    "error": "vision.hud_overlay unavailable in headless display mode; route output to voice/CLI.",
                }
            event = {
                "title": title,
                "text": text,
                "duration_ms": max(500, min(60000, duration_ms)),
                "display_mode": self.display_mode,
                "ts": time.time(),
            }
            self.last_hud_overlay = event
            if self._on_hud_overlay is not None:
                self._on_hud_overlay(event)
            else:
                # Lightweight desktop notification fallback when PyQt HUD callback is not bound directly
                import shutil
                import subprocess

                notify_bin = shutil.which("notify-send")
                if notify_bin and text:
                    with contextlib.suppress(OSError):
                        subprocess.Popen(
                            [notify_bin, "-t", str(event["duration_ms"]), "--", title[:120], text[:500]],
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL,
                        )
            return {"ok": True, "displayed": True, "headless": False, **event}
        if capability == "vision.confirm_prompt":
            if self.is_headless:
                return {
                    "ok": False,
                    "displayed": False,
                    "headless": True,
                    "error": "vision.confirm_prompt unavailable in headless display mode.",
                }
            spec = ConfirmPromptSpec(
                prompt_id=str(payload.get("prompt_id") or f"prm-{int(time.time() * 1000)}"),
                title=str(payload.get("title", "Confirm Action")),
                detail=str(payload.get("detail", "")),
                capability=str(payload.get("capability", "")),
                allow_key=str(payload.get("allow_key", "Space")),
                deny_key=str(payload.get("deny_key", "Esc")),
            )
            self.last_confirm_prompt = spec
            if self._on_confirm_prompt is not None:
                self._on_confirm_prompt(spec)
            return {
                "ok": True,
                "displayed": True,
                "prompt_id": spec.prompt_id,
                "title": spec.title,
                "capability": spec.capability,
            }
        if capability == "vision.screenshot":
            return {
                "ok": True,
                "display_mode": self.display_mode,
                "ring_stats": self.ring_buffer.stats(),
            }
        raise ValueError(f"Unsupported capability '{capability}' on {self.organ_id}.")

    def _build_client(self) -> httpx.AsyncClient | None:
        token = self._bus_token if self._bus_token is not None else _read_local_bus_token()
        headers: dict[str, str] = {"X-Human-Organ-Id": self.organ_id}
        if token:
            headers["X-Human-Bus-Token"] = token

        if self._transport is not None:
            return httpx.AsyncClient(
                transport=self._transport,
                base_url="http://human.test",
                headers=headers,
                timeout=5.0,
            )

        if self._asgi_app is not None:
            return httpx.AsyncClient(
                transport=httpx.ASGITransport(app=self._asgi_app),
                base_url="http://human.test",
                headers=headers,
                timeout=5.0,
            )

        explicit_url = (self._http_url or os.environ.get("HUMAN_BODY_URL", "")).strip()
        if explicit_url:
            return httpx.AsyncClient(base_url=explicit_url.rstrip("/"), headers=headers, timeout=5.0)

        if platform.system() != "Windows":
            sock = self._socket_path or _default_socket_path()
            if sock.exists():
                return httpx.AsyncClient(
                    transport=httpx.AsyncHTTPTransport(uds=str(sock)),
                    base_url="http://human.local",
                    headers=headers,
                    timeout=5.0,
                )

        if not token:
            return None
        return httpx.AsyncClient(base_url="http://127.0.0.1:7700", headers=headers, timeout=3.0)

    def _reset_to_standalone(self) -> None:
        self.mode = "standalone"
        self.last_proprioception = None
        self.ring_buffer.paused_for_load = False

    def _apply_homeostasis_throttling(self, proprioception: dict[str, Any]) -> None:
        """Auto-yield rolling capture when `hu.ma.n` reports heavy GPU load or headless mode."""
        hw = proprioception.get("hardware") or {}
        gpu_util = float(hw.get("gpu_util_pct", 0.0) or 0.0)
        profile = str(proprioception.get("resource_profile", "dedicated"))
        self.ring_buffer.paused_for_load = self.is_headless or (profile == "shared_work" and gpu_util >= 70.0)

    async def submit_approval_decision(self, prompt_id: str, approved: bool) -> bool:
        """Forward a 1-key (`Space`/`Esc`) HUD confirmation decision back to `hu.ma.n`."""
        import re

        if not isinstance(prompt_id, str) or not re.fullmatch(r"apr-[a-f0-9]{6,24}\Z", prompt_id):
            return False
        client = self._build_client()
        if client is None:
            return False
        try:
            async with client:
                resp = await client.post(
                    f"/v1/approvals/{prompt_id}/decide",
                    json={"decision": "approve" if approved else "deny", "decided_by": "vision_hud"},
                )
                return resp.status_code == 200
        except (httpx.HTTPError, OSError):
            return False

    def get_proprioception_prompt(self) -> str:
        """Return the cached `[hu.ma.n SELF-STATE]` prompt block when attached (empty in standalone mode)."""
        return self.last_proprioception_prompt if self.mode == "attached" else ""

    async def _refresh_proprioception(self, client: httpx.AsyncClient) -> None:
        r_prop = await client.get("/v1/proprioception")
        if r_prop.status_code == 200:
            self.last_proprioception = r_prop.json()
            self._apply_homeostasis_throttling(self.last_proprioception)
        r_prompt = await client.get("/v1/proprioception?format=prompt")
        if r_prompt.status_code == 200:
            self.last_proprioception_prompt = r_prompt.text.strip()

    async def try_attach(self) -> bool:
        """Zero-config attachment handshake; remains quietly standalone when no Body exists."""
        client = self._build_client()
        if client is None:
            self._reset_to_standalone()
            return False
        try:
            async with client:
                resp = await client.post("/v1/organs/attach", json=self.build_manifest())
                if resp.status_code == 200:
                    self.mode = "attached"
                    await self._refresh_proprioception(client)
                    return True
        except (httpx.HTTPError, OSError):
            pass
        self._reset_to_standalone()
        return False

    async def send_heartbeat(self) -> bool:
        client = self._build_client()
        if client is None:
            self._reset_to_standalone()
            return False
        stats = self.ring_buffer.stats()
        payload = {
            "organ_id": self.organ_id,
            "ts": time.time(),
            "healthy": True,
            "busy": False,
            "active_tasks": 0,
            "display_mode": self.display_mode,
            "ram_mb": float(stats["memory_mb"]),
            "note": f"ring_frames={stats['frame_count']}",
        }
        try:
            async with client:
                resp = await client.post("/v1/organs/heartbeat", json=payload)
                if resp.status_code == 200:
                    await self._refresh_proprioception(client)
                    return True
                if resp.status_code == 404:
                    return await self.try_attach()
        except (httpx.HTTPError, OSError):
            pass
        self._reset_to_standalone()
        return False

    async def detach(self, reason: str = "shutdown") -> None:
        if self.mode != "attached":
            return
        client = self._build_client()
        if client is not None:
            with contextlib.suppress(httpx.HTTPError, OSError):
                async with client:
                    await client.post(f"/v1/organs/{self.organ_id}/detach", json={"reason": reason})
        self._reset_to_standalone()

    async def _rpc_loop(self) -> None:
        """Maintain a live bidirectional WebSocket RPC channel to `hu.ma.n` if `websockets` is available."""
        try:
            from websockets.asyncio.client import connect, unix_connect
        except ImportError:
            return

        while not self._stop_event.is_set():
            token = self._bus_token if self._bus_token is not None else _read_local_bus_token()
            headers = {"X-Human-Bus-Token": token} if token else {}
            explicit_url = (self._http_url or os.environ.get("HUMAN_BODY_URL", "")).strip()
            sock = self._socket_path or _default_socket_path()

            try:
                if not explicit_url and platform.system() != "Windows" and sock.exists():
                    cm = unix_connect(
                        str(sock),
                        uri=f"ws://human.local/v1/organs/{self.organ_id}/rpc",
                        additional_headers=headers,
                    )
                else:
                    base = (explicit_url or "http://127.0.0.1:7700").rstrip("/")
                    ws_base = base.replace("https://", "wss://").replace("http://", "ws://")
                    cm = connect(
                        f"{ws_base}/v1/organs/{self.organ_id}/rpc",
                        additional_headers=headers,
                    )

                async with cm as ws:
                    async for raw in ws:
                        msg = json.loads(raw)
                        if msg.get("type") != "rpc_call":
                            continue
                        call_id = str(msg.get("call_id", ""))
                        cap = str(msg.get("capability", ""))
                        payload = msg.get("payload") or {}
                        try:
                            out = await self.dispatch_capability(cap, payload)
                            resp = {
                                "type": "rpc_result",
                                "call_id": call_id,
                                "ok": bool(out.get("ok", True)),
                                "output": out,
                                "error": str(out.get("error", "")),
                                "tainted_output": False,
                            }
                        except Exception as exc:  # noqa: BLE001
                            resp = {
                                "type": "rpc_result",
                                "call_id": call_id,
                                "ok": False,
                                "output": {},
                                "error": str(exc),
                                "tainted_output": False,
                            }
                        await ws.send(json.dumps(resp))
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                pass
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._stop_event.wait(), timeout=2.0)

    async def start_background(self) -> None:
        if os.environ.get("HUMAN_DISABLE_AUTO_ATTACH", "").strip().lower() in ("1", "true", "yes"):
            return
        if self._loop_task is not None and not self._loop_task.done():
            return
        self._stop_event.clear()
        self._loop_task = asyncio.create_task(self._lifecycle_loop(), name=f"vision-{self.organ_id}")
        self._rpc_task = asyncio.create_task(self._rpc_loop(), name=f"vision-rpc-{self.organ_id}")

    async def stop_background(self) -> None:
        self._stop_event.set()
        for t in (self._rpc_task, self._loop_task):
            if t is not None:
                t.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await t
        self._rpc_task = None
        self._loop_task = None
        await self.detach(reason="vision_stop")

    async def _lifecycle_loop(self) -> None:
        while not self._stop_event.is_set():
            if self.mode == "attached":
                ok = await self.send_heartbeat()
                wait_s = self._heartbeat_interval_s if ok else self._probe_interval_s
            else:
                attached = await self.try_attach()
                wait_s = self._heartbeat_interval_s if attached else self._probe_interval_s
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=wait_s)
            except TimeoutError:
                continue
