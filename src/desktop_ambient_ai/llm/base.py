"""
Abstract base class for streaming LLM workers.
"""

from __future__ import annotations

from typing import Any

from PyQt6.QtCore import QThread, pyqtSignal


class BaseLLMWorker(QThread):
    """Base QThread worker for streaming LLM responses without blocking the Qt event loop."""

    token_received = pyqtSignal(str)
    stream_complete = pyqtSignal()
    stream_error = pyqtSignal(str)
    tool_call_requested = pyqtSignal(list)  # List of dicts with {"id": ..., "name": ..., "arguments": ...}

    def __init__(self, parent: Any | None = None):
        super().__init__(parent)
        self._is_cancelled = False
        self._messages: list[dict[str, Any]] = []
        self._tools: list[dict[str, Any]] | None = None
        self._mode: str = "quick"
        self._images: list[str] | None = None

    def start_stream(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        mode: str = "quick",
        images: list[str] | None = None,
    ) -> None:
        """Configures messages and starts the background execution thread."""
        self._is_cancelled = False
        self._messages = list(messages)
        self._tools = tools
        self._mode = mode
        self._images = images
        self.start()

    def is_vision_capable(self, model: str | None = None) -> bool:
        """Checks whether the currently active (or specified) model supports vision/multimodal input."""
        return False

    def find_vision_models(self) -> list[str]:
        """Discovers any vision-capable models available from the provider backend."""
        return []

    def cancel(self) -> None:
        """Sets cancellation flag to interrupt streaming."""
        self._is_cancelled = True

    def is_cancelled(self) -> bool:
        return self._is_cancelled

    def run(self) -> None:
        """Override in subclasses."""
        raise NotImplementedError
