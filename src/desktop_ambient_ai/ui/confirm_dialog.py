"""Translucent 1-Key (`Space` Approve / `Esc` Deny) HUD Confirmation Dialog for `vision.confirm_prompt`."""

from __future__ import annotations

from typing import Any

from PyQt6.QtCore import QObject, Qt, pyqtSignal
from PyQt6.QtGui import QKeyEvent
from PyQt6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout


class ConfirmPromptBridge(QObject):
    """Thread-safe signal bridge delivering `vision.confirm_prompt` events onto the Qt GUI thread."""

    prompt_requested = pyqtSignal(object)


class ConfirmPromptDialog(QDialog):
    """Lightweight frameless always-on-top confirmation prompt (`Space` = Approve, `Esc` = Deny)."""

    decision_made = pyqtSignal(str, bool)

    def __init__(self, parent: Any | None = None) -> None:
        super().__init__(parent)
        self._prompt_id: str = ""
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
        self.title_lbl.setStyleSheet("font-size: 14px; font-weight: bold; color: #38bdf8;")
        layout.addWidget(self.title_lbl)

        self.detail_lbl = QLabel("", self)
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

    def show_spec(self, spec: Any) -> None:
        self._prompt_id = str(getattr(spec, "prompt_id", "") or "")
        title = str(getattr(spec, "title", "hu.ma.n Approval Required"))
        detail = str(getattr(spec, "detail", ""))
        risk = str(getattr(spec, "risk", "privileged"))
        self.title_lbl.setText(f"{title} [{risk}]")
        self.detail_lbl.setText(detail)
        self.adjustSize()
        self.show()
        self.raise_()
        self.activateWindow()

    def _finish(self, approved: bool) -> None:
        self.hide()
        self.decision_made.emit(self._prompt_id, approved)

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
