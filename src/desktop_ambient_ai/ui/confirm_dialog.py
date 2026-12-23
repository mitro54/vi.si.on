"""Translucent 1-Key (`Space` Approve / `Esc` Deny) HUD Confirmation Dialog for `vision.confirm_prompt`."""

from __future__ import annotations

import re
from collections import deque
from typing import Any

from PyQt6.QtCore import QObject, Qt, pyqtSignal
from PyQt6.QtGui import QKeyEvent
from PyQt6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

_CTRL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]+")


def _clean_plain(text: Any, max_len: int) -> str:
    return _CTRL_CHARS_RE.sub(" ", str(text or "")).strip()[:max_len]


class ConfirmPromptBridge(QObject):
    """Thread-safe signal bridge delivering `vision.confirm_prompt` events onto the Qt GUI thread."""

    prompt_requested = pyqtSignal(object)


class ConfirmPromptDialog(QDialog):
    """Lightweight frameless always-on-top confirmation prompt (`Space` = Approve, `Esc` = Deny) with FIFO queue."""

    decision_made = pyqtSignal(str, bool)

    def __init__(self, parent: Any | None = None) -> None:
        super().__init__(parent)
        self._prompt_id: str = ""
        self._queue: deque[Any] = deque(maxlen=16)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setStyleSheet(
            "QDialog { background-color: rgba(15, 23, 42, 240); border: 1px solid #38bdf8; border-radius: 10px; }"
            "QLabel { color: #e2e8f0; }"
            "QPushButton#ApproveBtn { background-color: #059669; color: white; border-radius: 6px; padding: 6px 14px; font-weight: bold; }"
            "QPushButton#DenyBtn { background-color: #9f1239; color: white; border-radius: 6px; padding: 6px 14px; font-weight: bold; }"
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(8)

        self.title_lbl = QLabel("hu.ma.n Approval Required", self)
        self.title_lbl.setTextFormat(Qt.TextFormat.PlainText)
        self.title_lbl.setStyleSheet("font-size: 14px; font-weight: bold; color: #38bdf8;")
        layout.addWidget(self.title_lbl)

        self.detail_lbl = QLabel("", self)
        self.detail_lbl.setTextFormat(Qt.TextFormat.PlainText)
        self.detail_lbl.setWordWrap(True)
        self.detail_lbl.setStyleSheet("font-size: 12px; color: #cbd5e1;")
        layout.addWidget(self.detail_lbl)

        btn_row = QHBoxLayout()
        self.approve_btn = QPushButton("Approve (Space)", self)
        self.approve_btn.setObjectName("ApproveBtn")
        self.approve_btn.clicked.connect(lambda: self._finish(True))
        self.deny_btn = QPushButton("Deny (Esc)", self)
        self.deny_btn.setObjectName("DenyBtn")
        self.deny_btn.clicked.connect(lambda: self._finish(False))
        btn_row.addWidget(self.approve_btn)
        btn_row.addWidget(self.deny_btn)
        layout.addLayout(btn_row)
        self.setFixedWidth(420)

    def _display_spec(self, spec: Any) -> None:
        self._prompt_id = _clean_plain(getattr(spec, "prompt_id", ""), 64)
        title = _clean_plain(getattr(spec, "title", "hu.ma.n Approval Required"), 120) or "hu.ma.n Approval Required"
        detail = _clean_plain(getattr(spec, "detail", ""), 320)
        cap = _clean_plain(getattr(spec, "capability", ""), 64)
        suffix = f" [{cap}]" if cap else ""
        queued_note = f" (+{len(self._queue)} queued)" if self._queue else ""
        self.title_lbl.setText(f"{title}{suffix}{queued_note}")
        self.detail_lbl.setText(detail)
        self.adjustSize()
        self.show()
        self.raise_()
        self.activateWindow()

    def show_spec(self, spec: Any) -> None:
        if self.isVisible() and self._prompt_id:
            self._queue.append(spec)
            return
        self._display_spec(spec)

    def _finish(self, approved: bool) -> None:
        finished_id = self._prompt_id
        self._prompt_id = ""
        self.hide()
        self.decision_made.emit(finished_id, approved)
        if self._queue:
            self._display_spec(self._queue.popleft())

    def keyPressEvent(self, event: QKeyEvent | None) -> None:
        if event is None:
            return
        if event.key() == Qt.Key.Key_Space:
            self._finish(True)
            return
        if event.key() == Qt.Key.Key_Escape:
            self._finish(False)
            return
        super().keyPressEvent(event)
