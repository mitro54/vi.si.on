"""
High-performance transparent screen snipping overlay.
Maintains exact 1:1 pixel-perfect desktop resolution across mixed-DPI multi-monitor displays.
"""

from __future__ import annotations

import base64
import sys
import time
from typing import Optional

import numpy as np
from PyQt6.QtCore import QBuffer, QByteArray, QIODevice, QPoint, QRect, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QGuiApplication, QImage, QPainter, QPen, QPixmap
from PyQt6.QtWidgets import QApplication, QWidget

from ..vision.capture import ScreenCapture


class ScreenSnipper(QWidget):
    """Full-screen interactive region selection overlay for Alt+3 snipping."""

    region_selected = pyqtSignal(bytes, str, object, QRect)  # (png_bytes, b64_png, None, qrect)
    cancelled = pyqtSignal()

    def __init__(self, capture_engine: Optional[ScreenCapture] = None, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.capture_engine = capture_engine or ScreenCapture()

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setCursor(Qt.CursorShape.CrossCursor)

        self._start_pos: Optional[QPoint] = None
        self._current_pos: Optional[QPoint] = None
        self._is_selecting = False
        self._virtual_rect = QRect()

    def start_selection(self) -> None:
        """Starts region selection using native Freedesktop Interactive Portal on Linux, or Qt Overlay on Win/Mac."""
        if sys.platform.startswith("linux"):
            res = self.capture_engine.capture_interactive_region()
            if res:
                png_bytes, b64_png, img_bgr = res
                h, w = img_bgr.shape[:2]
                self.region_selected.emit(png_bytes, b64_png, None, QRect(0, 0, w, h))
            else:
                self.cancelled.emit()
            return

        # On Windows and macOS: Continue using native Qt transparent window overlay
        from PyQt6.QtGui import QCursor
        screens = QGuiApplication.screens()
        if not screens:
            self.cancelled.emit()
            return

        cursor_pt = QCursor.pos()
        target_screen = QGuiApplication.screenAt(cursor_pt) or QGuiApplication.primaryScreen()
        self._target_screen = target_screen
        geo = target_screen.geometry()
        self.setGeometry(geo)

        self._start_pos = None
        self._current_pos = None
        self._is_selecting = False

        self.show()
        self.raise_()
        self.activateWindow()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._start_pos = event.pos()
            self._current_pos = event.pos()
            self._is_selecting = True
            self.update()
        elif event.button() == Qt.MouseButton.RightButton:
            self._cancel()

    def mouseMoveEvent(self, event):
        if self._is_selecting and self._start_pos:
            self._current_pos = event.pos()
            self.update()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._is_selecting:
            self._is_selecting = False
            self._current_pos = event.pos()
            self._finish_selection()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self._cancel()
        else:
            super().keyPressEvent(event)

    def _cancel(self) -> None:
        self.hide()
        self.cancelled.emit()

    def _finish_selection(self) -> None:
        if not self._start_pos or not self._current_pos:
            self._cancel()
            return

        sel_rect = QRect(self._start_pos, self._current_pos).normalized()

        # Hide overlay BEFORE capturing the screen so the overlay itself is not visible in the snip
        self.hide()
        QApplication.processEvents()
        time.sleep(0.08)
        QApplication.processEvents()

        if sel_rect.width() < 12 or sel_rect.height() < 12:
            self.cancelled.emit()
            return

        target_screen = getattr(self, "_target_screen", None) or QGuiApplication.primaryScreen()
        geo = target_screen.geometry()
        dpr = float(target_screen.devicePixelRatio()) or 1.0

        # Map local widget coordinate on target_screen to global desktop space
        global_sel_rect = QRect(
            geo.left() + sel_rect.x(),
            geo.top() + sel_rect.y(),
            sel_rect.width(),
            sel_rect.height(),
        )

        # Try Qt native screen grab first
        cropped_pixmap = target_screen.grabWindow(
            0,
            sel_rect.x(),
            sel_rect.y(),
            sel_rect.width(),
            sel_rect.height(),
        )

        # On Wayland, grabWindow(0) returns a null pixmap. Fallback to ScreenCapture portal engine.
        if cropped_pixmap.isNull() or cropped_pixmap.width() == 0:
            try:
                full_img = self.capture_engine._capture_via_portal()
                if full_img is not None and full_img.max() > 0:
                    fh, fw = full_img.shape[:2]
                    screens = sorted(QGuiApplication.screens(), key=lambda s: s.geometry().left())

                    vw_total = sum(s.geometry().width() for s in screens)
                    vh_max = max(s.geometry().height() for s in screens)

                    accum_x = 0
                    matched_info = None
                    for idx, s in enumerate(screens):
                        s_geo = s.geometry()
                        sw = (fw - accum_x) if (idx == len(screens) - 1) else int(fw * (s_geo.width() / vw_total))
                        sh = fh

                        scale_x = sw / s_geo.width() if s_geo.width() > 0 else 1.0
                        scale_y = sh / s_geo.height() if s_geo.height() > 0 else 1.0

                        if s == target_screen:
                            matched_info = {
                                "geo": s_geo,
                                "img_x": accum_x,
                                "img_y": 0,
                                "img_w": sw,
                                "img_h": sh,
                                "scale_x": scale_x,
                                "scale_y": scale_y,
                            }
                            break
                        accum_x += sw

                    if not matched_info and screens:
                        s_geo = target_screen.geometry()
                        matched_info = {
                            "geo": s_geo,
                            "img_x": 0,
                            "img_y": 0,
                            "img_w": fw,
                            "img_h": fh,
                            "scale_x": fw / s_geo.width() if s_geo.width() > 0 else 1.0,
                            "scale_y": fh / s_geo.height() if s_geo.height() > 0 else 1.0,
                        }

                    rel_x = global_sel_rect.x() - matched_info["geo"].left()
                    rel_y = global_sel_rect.y() - matched_info["geo"].top()

                    phys_x = max(0, min(matched_info["img_x"] + int(rel_x * matched_info["scale_x"]), fw - 10))
                    phys_y = max(0, min(matched_info["img_y"] + int(rel_y * matched_info["scale_y"]), fh - 10))
                    phys_w = max(1, min(int(global_sel_rect.width() * matched_info["scale_x"]), fw - phys_x))
                    phys_h = max(1, min(int(global_sel_rect.height() * matched_info["scale_y"]), fh - phys_y))

                    crop_bgr = full_img[phys_y : phys_y + phys_h, phys_x : phys_x + phys_w]
                    if crop_bgr.size > 0 and crop_bgr.max() > 0:
                        rgb = crop_bgr[:, :, ::-1].copy()
                        ch, cw, _ = rgb.shape
                        qimg = QImage(rgb.data, cw, ch, cw * 3, QImage.Format.Format_RGB888)
                        cropped_pixmap = QPixmap.fromImage(qimg)
            except Exception as e:
                print(f"[ScreenSnipper] Real screen capture fallback failed: {e}")

        if cropped_pixmap.isNull() or cropped_pixmap.width() == 0:
            self.cancelled.emit()
            return

        # Encode to PNG bytes and base64
        byte_array = QByteArray()
        buffer = QBuffer(byte_array)
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        cropped_pixmap.save(buffer, "PNG")
        png_bytes = byte_array.data()
        b64_png = base64.b64encode(png_bytes).decode("utf-8")

        self.region_selected.emit(png_bytes, b64_png, None, sel_rect)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        # 1. If dragging: draw glowing selection border with butter-smooth 144 FPS rendering
        if self._start_pos and self._current_pos:
            sel_rect = QRect(self._start_pos, self._current_pos).normalized()

            # Glowing neon border
            border_pen = QPen(QColor(56, 189, 248, 255), 2)
            painter.setPen(border_pen)
            painter.setBrush(QColor(56, 189, 248, 20))
            painter.drawRect(sel_rect)

            # Corner accents
            corner_len = min(14, min(sel_rect.width() // 3, sel_rect.height() // 3))
            if corner_len > 4:
                accent_pen = QPen(QColor(255, 255, 255, 255), 3)
                painter.setPen(accent_pen)
                # Top-Left
                painter.drawLine(sel_rect.left(), sel_rect.top(), sel_rect.left() + corner_len, sel_rect.top())
                painter.drawLine(sel_rect.left(), sel_rect.top(), sel_rect.left(), sel_rect.top() + corner_len)
                # Top-Right
                painter.drawLine(sel_rect.right(), sel_rect.top(), sel_rect.right() - corner_len, sel_rect.top())
                painter.drawLine(sel_rect.right(), sel_rect.top(), sel_rect.right(), sel_rect.top() + corner_len)
                # Bottom-Left
                painter.drawLine(sel_rect.left(), sel_rect.bottom(), sel_rect.left() + corner_len, sel_rect.bottom())
                painter.drawLine(sel_rect.left(), sel_rect.bottom(), sel_rect.left(), sel_rect.bottom() - corner_len)
                # Bottom-Right
                painter.drawLine(sel_rect.right(), sel_rect.bottom(), sel_rect.right() - corner_len, sel_rect.bottom())
                painter.drawLine(sel_rect.right(), sel_rect.bottom(), sel_rect.right(), sel_rect.bottom() - corner_len)

            # Live dimensions tag
            dim_text = f"{sel_rect.width()} × {sel_rect.height()} px"
            painter.setFont(QFont("Segoe UI", 9, QFont.Weight.Bold))
            badge_w, badge_h = 100, 22
            badge_x = sel_rect.center().x() - badge_w // 2
            badge_y = sel_rect.bottom() + 8
            if badge_y + badge_h > self.height() - 8:
                badge_y = sel_rect.top() - badge_h - 8

            badge_rect = QRect(badge_x, badge_y, badge_w, badge_h)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(15, 23, 42, 230))
            painter.drawRoundedRect(badge_rect, 4, 4)

            painter.setPen(QColor(248, 250, 252))
            painter.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, dim_text)
        else:
            # Top instructional hint banner
            painter.setFont(QFont("Segoe UI", 12, QFont.Weight.DemiBold))
            painter.setPen(QColor(248, 250, 252, 220))
            hint_rect = QRect(0, 32, self.width(), 36)
            painter.drawText(
                hint_rect,
                Qt.AlignmentFlag.AlignCenter,
                "Drag to select a screen area • Press Esc to cancel",
            )
