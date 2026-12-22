"""OpenAI-compatible `br.ai.n` provider for `vi.si.on` (both Qt streaming and headless async)."""

from __future__ import annotations

import json
from typing import Any

import httpx

from ..config import ProviderConfig


def sniff_image_data_url(b64_or_url: str) -> str:
    """Wrap raw base64 image payloads with the exact MIME type matching their magic bytes."""
    s = (b64_or_url or "").strip()
    if s.startswith(("data:", "http://", "https://")):
        return s
    if s.startswith("iVBOR"):
        mime = "image/png"
    elif s.startswith("/9j/"):
        mime = "image/jpeg"
    elif s.startswith("UklGR"):
        mime = "image/webp"
    elif s.startswith("R0lGOD"):
        mime = "image/gif"
    else:
        mime = "image/jpeg"
    return f"data:{mime};base64,{s}"


def _build_brain_messages(
    messages: list[dict[str, Any]],
    images: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Attach optional base64 PNG/JPEG screenshots to the final user turn in OpenAI multimodal format."""
    prepared = [dict(m) for m in messages]
    if not images or not prepared:
        return prepared

    for idx in range(len(prepared) - 1, -1, -1):
        if prepared[idx].get("role") == "user":
            content = prepared[idx].get("content", "")
            parts: list[dict[str, Any]] = []
            if isinstance(content, str):
                parts.append({"type": "text", "text": content})
            elif isinstance(content, list):
                parts.extend(content)
            for b64 in images:
                parts.append({"type": "image_url", "image_url": {"url": sniff_image_data_url(b64)}})
            prepared[idx]["content"] = parts
            break
    return prepared


async def query_brain_once(
    provider_config: ProviderConfig,
    messages: list[dict[str, Any]],
    *,
    images: list[str] | None = None,
    model: str | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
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
    client_kwargs: dict[str, Any] = {"timeout": float(provider_config.request_timeout_seconds)}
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


def create_brain_qt_worker(provider_config: ProviderConfig, parent: Any | None = None) -> Any:
    """Lazily instantiate the PyQt6 `BrainWorker` only when GUI mode is active."""
    from .base import BaseLLMWorker

    class BrainWorker(BaseLLMWorker):
        """Streams responses from `br.ai.n`'s `/v1/chat/completions` SSE endpoint."""

        def __init__(self, cfg: ProviderConfig, p: Any | None = None):
            super().__init__(p)
            self.config = cfg

        def is_vision_capable(self, model: str | None = None) -> bool:
            target = (model or self.config.brain_model_vision or self.config.brain_model or "").strip()
            if not target:
                return False
            base_url = self.config.brain_url.rstrip("/")
            try:
                resp = httpx.get(f"{base_url}/v1/models", timeout=2.5)
                if resp.status_code == 200:
                    for item in resp.json().get("data", []):
                        if isinstance(item, dict) and str(item.get("id", "")).lower() == target.lower():
                            if isinstance(item.get("supports_vision"), bool):
                                return bool(item["supports_vision"])
            except Exception:
                pass
            low = target.lower()
            return "vision" in low or low == "bob"

        def find_vision_models(self) -> list[str]:
            base_url = self.config.brain_url.rstrip("/")
            try:
                resp = httpx.get(f"{base_url}/v1/models", timeout=3.0)
                if resp.status_code == 200:
                    raw = [m for m in resp.json().get("data", []) if isinstance(m, dict) and m.get("id")]
                    explicit = [str(m["id"]) for m in raw if m.get("supports_vision") is True]
                    if explicit:
                        return explicit
                    fallback = [
                        str(m["id"])
                        for m in raw
                        if m.get("supports_vision") is not False
                        and ("vision" in str(m["id"]).lower() or str(m["id"]).lower() == "bob")
                    ]
                    if fallback:
                        return fallback
            except Exception:
                pass
            return [self.config.brain_model_vision] if self.config.brain_model_vision else ["Bob"]

        def run(self) -> None:
            base_url = self.config.brain_url.rstrip("/")
            if self._images:
                model = self.config.brain_model_vision.strip()
                if not model:
                    vmodels = self.find_vision_models()
                    model = vmodels[0] if vmodels else (self.config.brain_model or "Bob")
            else:
                model = self.config.brain_model or "Bob"
            payload: dict[str, Any] = {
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
