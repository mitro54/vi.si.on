"""Translucent click-through PyQt6 Ghost Cursor Overlay for `vi.si.on` (`vision.ghost_cursor`).

Renders `hu.ma.n`'s distinct cyan ghost pointer, optional target highlight box, and status
pill on top of the user's desktop WITHOUT stealing keyboard focus or intercepting mouse
clicks (`WindowTransparentForInput` + `WA_ShowWithoutActivating`).
"""

from __future__ import annotations

from typing import Optional

from PyQt6.QtCore import QObject, QPoint, QRect, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPolygon
from PyQt6.QtWidgets import QWidget

from ..human_adapter import GhostCursorState


class GhostCursorBridge(QObject):
    """Thread-safe Qt signal bridge forwarding `GhostCursorState` updates from asyncio RPC to GUI thread."""

    state_changed = pyqtSignal(object)


class GhostCursorOverlay(QWidget):
    """Frameless, click-through translucent desktop overlay showing where `hu.ma.n` is acting."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._state = GhostCursorState(visible=False)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowTransparentForInput
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.resize(260, 120)
        self.hide()

    @property
    def current_state(self) -> GhostCursorState:
        return self._state

    def apply_state(self, state: GhostCursorState) -> None:
        """Apply a new `GhostCursorState` (safe to connect directly to `GhostCursorBridge.state_changed`)."""
        self._state = state
        if not state.visible:
            self.hide()
            return

        rect = state.target_rect
        if rect and rect.get("width", 0) > 0 and rect.get("height", 0) > 0:
            x0 = min(state.x, int(rect["x"])) - 12
            y0 = min(state.y, int(rect["y"])) - 12
            x1 = max(state.x + 220, int(rect["x"]) + int(rect["width"]) + 16)
            y1 = max(state.y + 64, int(rect["y"]) + int(rect["height"]) + 36)
            self.setGeometry(max(0, x0), max(0, y0), max(220, x1 - x0), max(80, y1 - y0))
        else:
            self.setGeometry(max(0, state.x - 6), max(0, state.y - 6), 240, 72)

        self.show()
        self.update()

    def paintEvent(self, event) -> None:  # type: ignore[override]
        if not self._state.visible:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        origin = self.geometry().topLeft()
        px = max(6, self._state.x - origin.x())
        py = max(6, self._state.y - origin.y())

        # Optional translucent target highlight rectangle
        rect = self._state.target_rect
        if rect and rect.get("width", 0) > 0 and rect.get("height", 0) > 0:
            rx = int(rect["x"]) - origin.x()
            ry = int(rect["y"]) - origin.y()
            rw = int(rect["width"])
            rh = int(rect["height"])
            pen = QPen(QColor(6, 182, 212, 220), 2, Qt.PenStyle.DashLine)
            painter.setPen(pen)
            painter.setBrush(QColor(6, 182, 212, 36))
            painter.drawRoundedRect(QRect(rx, ry, rw, rh), 6, 6)

        # Distinct glowing cyan ghost pointer polygon
        arrow = QPolygon(
            [
                QPoint(px, py),
                QPoint(px, py + 22),
                QPoint(px + 6, py + 17),
                QPoint(px + 12, py + 25),
                QPoint(px + 15, py + 23),
                QPoint(px + 10, py + 15),
                QPoint(px + 17, py + 14),
            ]
        )
        painter.setPen(QPen(QColor(255, 255, 255, 235), 1.5))
        painter.setBrush(QColor(6, 182, 212, 230))
        painter.drawPolygon(arrow)

        # Compact floating label pill next to the ghost cursor
        label = (self._state.label or "hu.ma.n")[:36]
        font = QFont("Sans Serif", 9, QFont.Weight.DemiBold)
        painter.setFont(font)
        fm = painter.fontMetrics()
        tw = fm.horizontalAdvance(label)
        pill_rect = QRect(px + 20, py + 12, tw + 16, 22)
        path = QPainterPath()
        path.addRoundedRect(
            float(pill_rect.x()),
            float(pill_rect.y()),
            float(pill_rect.width()),
            float(pill_rect.height()),
            11.0,
            11.0,
        )
        painter.fillPath(path, QColor(15, 23, 42, 220))
        painter.setPen(QPen(QColor(6, 182, 212, 210), 1.2))
        painter.drawPath(path)
        painter.setPen(QColor(240, 249, 255, 255))
        painter.drawText(pill_rect, Qt.AlignmentFlag.AlignCenter, label)
        painter.end()
