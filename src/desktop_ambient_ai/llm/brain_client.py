"""OpenAI-compatible `br.ai.n` provider for `vi.si.on` (both Qt streaming and headless async)."""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

import httpx

from ..config import ProviderConfig


def _build_brain_messages(
    messages: List[Dict[str, Any]],
    images: Optional[List[str]] = None,
) -> List[Dict[str, Any]]:
    """Attach optional base64 PNG/JPEG screenshots to the final user turn in OpenAI multimodal format."""
    prepared = [dict(m) for m in messages]
    if not images or not prepared:
        return prepared

    for idx in range(len(prepared) - 1, -1, -1):
        if prepared[idx].get("role") == "user":
            content = prepared[idx].get("content", "")
            parts: List[Dict[str, Any]] = []
            if isinstance(content, str):
                parts.append({"type": "text", "text": content})
            elif isinstance(content, list):
                parts.extend(content)
            for b64 in images:
                url = b64 if b64.startswith("data:") else f"data:image/jpeg;base64,{b64}"
                parts.append({"type": "image_url", "image_url": {"url": url}})
            prepared[idx]["content"] = parts
            break
    return prepared


async def query_brain_once(
    provider_config: ProviderConfig,
    messages: List[Dict[str, Any]],
    *,
    images: Optional[List[str]] = None,
    model: Optional[str] = None,
    transport: Optional[httpx.AsyncBaseTransport] = None,
) -> str:
    """Headless-safe async request to `br.ai.n` `/v1/chat/completions` (zero PyQt6 dependency)."""
    base_url = provider_config.brain_url.rstrip("/")
    chosen_model = model or (
        provider_config.brain_model_vision if images else provider_config.brain_model
    ) or "Bob"
    payload = {
        "model": chosen_model,
        "messages": _build_brain_messages(messages, images=images),
        "stream": False,
    }
    client_kwargs: Dict[str, Any] = {"timeout": float(provider_config.request_timeout_seconds)}
    if transport is not None:
        client_kwargs["transport"] = transport

    async with httpx.AsyncClient(**client_kwargs) as client:
        resp = await client.post(f"{base_url}/v1/chat/completions", json=payload)
        resp.raise_for_status()
        data = resp.json()
        choices = data.get("choices") or []
        if choices:
            return str(choices[0].get("message", {}).get("content", ""))
        return ""


def create_brain_qt_worker(provider_config: ProviderConfig, parent: Optional[Any] = None) -> Any:
    """Lazily instantiate the PyQt6 `BrainWorker` only when GUI mode is active."""
    from .base import BaseLLMWorker

    class BrainWorker(BaseLLMWorker):
        """Streams responses from `br.ai.n`'s `/v1/chat/completions` SSE endpoint."""

        def __init__(self, cfg: ProviderConfig, p: Optional[Any] = None):
            super().__init__(p)
            self.config = cfg

        def is_vision_capable(self, model: Optional[str] = None) -> bool:
            target = (model or self.config.brain_model_vision or self.config.brain_model or "").lower()
            return "vision" in target or target == "bob"

        def find_vision_models(self) -> List[str]:
            base_url = self.config.brain_url.rstrip("/")
            try:
                resp = httpx.get(f"{base_url}/v1/models", timeout=3.0)
                if resp.status_code == 200:
                    models = [str(m.get("id", "")) for m in resp.json().get("data", []) if m.get("id")]
                    vision = [m for m in models if "vision" in m.lower() or m.lower() == "bob"]
                    if vision:
                        return vision
            except Exception:
                pass
            return [self.config.brain_model_vision] if self.config.brain_model_vision else ["Bob"]

        def run(self) -> None:
            base_url = self.config.brain_url.rstrip("/")
            model = self.config.brain_model_vision if self._images else self.config.brain_model
            payload: Dict[str, Any] = {
                "model": model or "Bob",
                "messages": _build_brain_messages(self._messages, images=self._images),
                "stream": True,
            }
            if self._tools:
                payload["tools"] = self._tools

            try:
                with httpx.stream(
                    "POST",
                    f"{base_url}/v1/chat/completions",
                    json=payload,
                    timeout=float(self.config.request_timeout_seconds),
                ) as resp:
                    if resp.status_code != 200:
                        self.stream_error.emit(f"br.ai.n returned HTTP {resp.status_code}")
                        return
                    for line in resp.iter_lines():
                        if self._is_cancelled:
                            return
                        if not line or not line.startswith("data: "):
                            continue
                        raw = line[6:].strip()
                        if raw == "[DONE]":
                            break
                        try:
                            chunk = json.loads(raw)
                        except ValueError:
                            continue
                        delta = (chunk.get("choices") or [{}])[0].get("delta", {})
                        content = delta.get("content")
                        if content:
                            self.token_received.emit(str(content))
                self.stream_complete.emit()
            except Exception as exc:  # noqa: BLE001
                self.stream_error.emit(f"br.ai.n stream error: {exc}")

    return BrainWorker(provider_config, parent)
