"""
Multi-monitor screenshot grabber, window focus detector, and cross-platform cursor tracking.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass

import mss
import numpy as np

# Qt 6 automatically manages DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 on Windows.



@dataclass
class MonitorInfo:
    index: int
    left: int           # Logical desktop coordinates (Qt space)
    top: int            # Logical desktop coordinates (Qt space)
    width: int          # Logical width (Qt space)
    height: int         # Logical height (Qt space)
    dpr: float = 1.0    # Device pixel ratio (1.0 on 1080p, 1.5 or 2.0 on 4K)
    physical_left: int = 0
    physical_top: int = 0
    physical_width: int = 0
    physical_height: int = 0

    @property
    def right(self) -> int:
        return self.left + self.width

    @property
    def bottom(self) -> int:
        return self.top + self.height

    def contains(self, x: int, y: int) -> bool:
        return self.left <= x < self.right and self.top <= y < self.bottom

    def contains_physical(self, px: int, py: int) -> bool:
        """Tests containment in physical (MSS/X11) coordinate space."""
        phys_r = self.physical_left + self.physical_width
        phys_b = self.physical_top + self.physical_height
        return self.physical_left <= px < phys_r and self.physical_top <= py < phys_b


class ScreenCapture:
    """Handles cross-platform monitor enumeration, screenshot capture, and focus detection."""

    def __init__(self):
        try:
            self._sct = mss.MSS()
        except Exception:
            self._sct = None
        self._pynput_mouse: object | None = None

    @property
    def sct(self):
        return self._sct

    def _get_pynput_mouse(self):
        """Lazily creates a pynput mouse controller.

        Works on all platforms: X11/Xlib, Windows, macOS, and Wayland via XWayland.
        """
        if self._pynput_mouse is None:
            try:
                from pynput.mouse import Controller
                self._pynput_mouse = Controller()
            except Exception:
                pass
        return self._pynput_mouse

    def get_cursor_position(self) -> tuple[int, int] | None:
        """Returns cursor position in Qt logical coordinates.

        Platform behavior:
        - Windows / macOS / X11: QCursor.pos() works directly.
        - Wayland: QCursor.pos() returns (0,0). Returns None on Wayland when pos is (0,0)
          so the application can use compositor-assisted screen resolution.
        """
        try:
            from PyQt6.QtGui import QCursor
            pos = QCursor.pos()
            if pos.x() != 0 or pos.y() != 0:
                return (pos.x(), pos.y())
            # On Windows/macOS, (0,0) is a valid top-left cursor coordinate.
            # On Linux (Wayland or XWayland), (0,0) is returned when pointer focus is unavailable,
            # so return None to trigger compositor screen resolution.
            if sys.platform in ("win32", "darwin"):
                return (0, 0)
        except Exception:
            pass

        return None

    def get_monitor_for_screen(self, qscreen: Any | None) -> MonitorInfo:
        """Matches a Qt QScreen instance to MonitorInfo."""
        monitors = self.get_all_monitors()
        if not qscreen:
            return monitors[0] if monitors else MonitorInfo(index=1, left=0, top=0, width=1920, height=1080)
        geo = qscreen.geometry()
        for m in monitors:
            if m.left == geo.left() and m.top == geo.top():
                return m
        # Fallback by name
        if hasattr(qscreen, "name"):
            name = qscreen.name()
            for m in monitors:
                if getattr(m, "name", None) == name:
                    return m
        return monitors[0] if monitors else MonitorInfo(index=1, left=0, top=0, width=1920, height=1080)

    def get_monitor_at_cursor(self) -> MonitorInfo | None:
        """Returns the monitor under the current cursor position, or None if undetermined."""
        monitors = self.get_all_monitors()
        pos = self.get_cursor_position()
        if pos:
            cx, cy = pos
            for m in monitors:
                if m.contains(cx, cy):
                    return m
        return None

    def get_primary_monitor(self) -> MonitorInfo:
        """Returns the primary monitor info."""
        monitors = self.get_all_monitors()
        return monitors[0] if monitors else MonitorInfo(index=1, left=0, top=0, width=1920, height=1080)

    def get_all_monitors(self) -> list[MonitorInfo]:
        """Returns individual monitors synchronized with Qt logical space and physical grab bounds."""
        monitors = []
        sct_displays = (
            (self._sct.monitors[1:] if len(self._sct.monitors) > 1 else self._sct.monitors)
            if self._sct is not None
            else []
        )

        try:
            from PyQt6.QtGui import QGuiApplication
            screens = QGuiApplication.screens()
            if screens:
                for idx, screen in enumerate(screens, start=1):
                    geo = screen.geometry()
                    dpr = float(screen.devicePixelRatio()) or 1.0

                    phys_left = int(geo.left() * dpr)
                    phys_top = int(geo.top() * dpr)
                    phys_w = int(geo.width() * dpr)
                    phys_h = int(geo.height() * dpr)

                    # Match with MSS hardware monitor by physical coordinate alignment
                    matched_m = None
                    for m in sct_displays:
                        if abs(m["left"] - phys_left) <= 20 and abs(m["top"] - phys_top) <= 20:
                            matched_m = m
                            break
                    if matched_m:
                        phys_left = matched_m["left"]
                        phys_top = matched_m["top"]
                        phys_w = matched_m["width"]
                        phys_h = matched_m["height"]

                    monitors.append(
                        MonitorInfo(
                            index=idx,
                            left=geo.left(),
                            top=geo.top(),
                            width=geo.width(),
                            height=geo.height(),
                            dpr=dpr,
                            physical_left=phys_left,
                            physical_top=phys_top,
                            physical_width=phys_w,
                            physical_height=phys_h,
                        )
                    )
                return monitors
        except Exception:
            pass

        # Fallback to raw MSS enumeration if Qt GUI application is not initialized
        for idx, m in enumerate(sct_displays, start=1):
            monitors.append(
                MonitorInfo(
                    index=idx,
                    left=m["left"],
                    top=m["top"],
                    width=m["width"],
                    height=m["height"],
                    dpr=1.0,
                    physical_left=m["left"],
                    physical_top=m["top"],
                    physical_width=m["width"],
                    physical_height=m["height"],
                )
            )
        return monitors

    def get_monitor_under_cursor(self, mouse_x: int, mouse_y: int) -> MonitorInfo:
        """Finds which monitor contains the given cursor coordinates (Qt logical)."""
        monitors = self.get_all_monitors()
        for m in monitors:
            if m.contains(mouse_x, mouse_y):
                return m
        return monitors[0]

    def get_active_window_title(self) -> str:
        """Return the focused foreground window title (for privacy blocklist filtering)."""
        if sys.platform == "win32":
            try:
                import ctypes

                hwnd = ctypes.windll.user32.GetForegroundWindow()
                if hwnd:
                    buf = ctypes.create_unicode_buffer(512)
                    ctypes.windll.user32.GetWindowTextW(hwnd, buf, 512)
                    return str(buf.value or "")
            except Exception:
                return ""
        elif sys.platform == "darwin":
            try:
                import subprocess

                script = (
                    'tell application "System Events" to '
                    'get name of first window of (first application process whose frontmost is true)'
                )
                return subprocess.check_output(
                    ["osascript", "-e", script],
                    text=True,
                    stderr=subprocess.DEVNULL,
                    timeout=1.0,
                ).strip()
            except Exception:
                return ""
        elif sys.platform.startswith("linux"):
            import subprocess

            for cmd in (
                ["xdotool", "getactivewindow", "getwindowname"],
                ["hyprctl", "activewindow", "-j"],
            ):
                try:
                    out = subprocess.check_output(cmd, text=True, stderr=subprocess.DEVNULL, timeout=0.6).strip()
                    if not out:
                        continue
                    if cmd[0] == "hyprctl":
                        import json

                        data = json.loads(out)
                        return str(data.get("title") or data.get("class") or "")
                    return out
                except Exception:
                    continue
        return ""

    def get_focused_window_rect(self) -> tuple[int, int, int, int] | None:
        """
        Returns (left, top, width, height) of currently focused foreground window.
        Returns None if undetermined or on unsupported environments.
        """
        if sys.platform == "win32":
            try:
                import ctypes
                from ctypes import wintypes
                hwnd = ctypes.windll.user32.GetForegroundWindow()
                if hwnd:
                    rect = wintypes.RECT()
                    ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(rect))
                    return (
                        rect.left,
                        rect.top,
                        rect.right - rect.left,
                        rect.bottom - rect.top,
                    )
            except Exception:
                pass
        elif sys.platform == "darwin":
            try:
                import subprocess
                # AppleScript is the most reliable way to get frontmost window bounds on macOS
                script = (
                    'tell application "System Events" to '
                    'get {position, size} of first window of (first application process whose frontmost is true)'
                )
                out = subprocess.check_output(
                    ["osascript", "-e", script],
                    text=True, stderr=subprocess.DEVNULL, timeout=2,
                )
                # Output format: "x, y, w, h" or nested lists
                parts = [int(p.strip()) for p in out.replace("{", "").replace("}", "").split(",") if p.strip().lstrip("-").isdigit()]
                if len(parts) >= 4:
                    return (parts[0], parts[1], parts[2], parts[3])
            except Exception:
                pass
        elif sys.platform.startswith("linux"):
            try:
                import subprocess
                out = subprocess.check_output(
                    ["xdotool", "getactivewindow", "getwindowgeometry"],
                    text=True, stderr=subprocess.DEVNULL,
                )
                lines = out.strip().splitlines()
                pos_line = next((l for l in lines if "Position:" in l), None)
                geo_line = next((l for l in lines if "Geometry:" in l), None)
                if pos_line and geo_line:
                    pos = pos_line.split("Position:")[1].split()[0].split(",")
                    geo = geo_line.split("Geometry:")[1].split()[0].split("x")
                    return (int(pos[0]), int(pos[1]), int(geo[0]), int(geo[1]))
            except Exception:
                pass
        return None

    def get_focused_window_monitor(self) -> MonitorInfo | None:
        """Determines which monitor houses the active foreground window.

        Platform behavior:
        - Windows: Uses Win32 GetForegroundWindow + GetWindowRect.
        - macOS: Uses AppleScript via osascript.
        - Linux/X11: Uses xdotool.
        - Linux/Wayland: Returns None when unresolvable.
        """
        monitors = self.get_all_monitors()
        rect = self.get_focused_window_rect()
        if rect:
            x, y, w, h = rect
            center_x = x + w // 2
            center_y = y + h // 2
            for m in monitors:
                if m.contains(center_x, center_y):
                    return m

        return self.get_monitor_at_cursor()

    def is_exclusive_fullscreen(self) -> bool:
        """
        Heuristic to detect if focused window covers an entire monitor without margins.
        Helps protect games and avoid anti-cheat collision or game overlay flicker.
        """
        rect = self.get_focused_window_rect()
        if not rect:
            return False
        wx, wy, ww, wh = rect
        monitors = self.get_all_monitors()
        for m in monitors:
            # Check if window geometry matches full monitor bounds
            if abs(wx - m.left) <= 5 and abs(wy - m.top) <= 5 and abs(ww - m.width) <= 10 and abs(wh - m.height) <= 10:
                return True
        return False

    def _capture_via_portal(self) -> np.ndarray | None:
        """Captures desktop screenshot via Freedesktop Portal (Wayland-native)."""
        import sys, os
        if sys.platform.startswith("linux"):
            if "/usr/lib/python3/dist-packages" not in sys.path:
                sys.path.append("/usr/lib/python3/dist-packages")
            try:
                import dbus
                import dbus.mainloop.glib
                import cv2
                from gi.repository import GLib

                try:
                    dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
                except Exception:
                    pass

                bus = dbus.SessionBus()
                portal = bus.get_object('org.freedesktop.portal.Desktop', '/org/freedesktop/portal/desktop')
                iface = dbus.Interface(portal, 'org.freedesktop.portal.Screenshot')

                loop = GLib.MainLoop()
                result_path: list[str] = []

                def on_response(code, results):
                    if code == 0 and 'uri' in results:
                        import urllib.parse

                        uri = str(results['uri'])
                        if uri.startswith('file://'):
                            result_path.append(urllib.parse.unquote(uri[7:]))
                    loop.quit()

                options = {'interactive': dbus.Boolean(False), 'flash': dbus.Boolean(False)}
                req_path = iface.Screenshot('', options)
                req_obj = bus.get_object('org.freedesktop.portal.Desktop', req_path)
                req_obj.connect_to_signal('Response', on_response, dbus_interface='org.freedesktop.portal.Request')

                GLib.timeout_add(2000, loop.quit)
                loop.run()

                if result_path and os.path.exists(result_path[0]):
                    full_img = cv2.imread(result_path[0])
                    try:
                        os.unlink(result_path[0])
                    except Exception:
                        pass
                    if full_img is not None and full_img.max() > 0:
                        return full_img
            except Exception as e:
                print(f"[ScreenCapture] Portal capture exception: {e}")
        return None

    def capture_monitor(self, monitor: MonitorInfo) -> np.ndarray:
        """Captures a screenshot of the specified monitor and returns a BGR NumPy array."""
        bbox = {
            "left": monitor.physical_left if monitor.physical_width > 0 else monitor.left,
            "top": monitor.physical_top if monitor.physical_height > 0 else monitor.top,
            "width": monitor.physical_width if monitor.physical_width > 0 else monitor.width,
            "height": monitor.physical_height if monitor.physical_height > 0 else monitor.height,
        }
        if self._sct is not None:
            try:
                sct_img = self._sct.grab(bbox)
                img = np.array(sct_img)
                if img.shape[2] == 4:
                    img = img[:, :, :3]
                if img.max() > 0:
                    return img
            except Exception:
                pass

        # Wayland fallback: Freedesktop Portal screenshot
        full_img = self._capture_via_portal()
        if full_img is not None:
            fh, fw, fc = full_img.shape
            px = max(0, min(monitor.physical_left, fw - 10))
            py = max(0, min(monitor.physical_top, fh - 10))
            pw = min(monitor.physical_width, fw - px)
            ph = min(monitor.physical_height, fh - py)
            crop = full_img[py : py + ph, px : px + pw]
            if crop.size > 0:
                return crop

        return np.zeros((1080, 1920, 3), dtype=np.uint8)

    def capture_interactive_region(self) -> tuple[bytes, str, np.ndarray] | None:
        """
        Executes native interactive screen region capture via Freedesktop Portal.
        Returns (png_bytes, b64_png, cv2_bgr_array) or None if cancelled.
        """
        import sys, os, base64, cv2, urllib.parse

        if sys.platform.startswith("linux"):
            try:
                if "/usr/lib/python3/dist-packages" not in sys.path:
                    sys.path.append("/usr/lib/python3/dist-packages")
                import dbus, dbus.mainloop.glib
                from gi.repository import GLib

                try:
                    dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
                except Exception:
                    pass

                bus = dbus.SessionBus()
                portal = bus.get_object('org.freedesktop.portal.Desktop', '/org/freedesktop/portal/desktop')
                iface = dbus.Interface(portal, 'org.freedesktop.portal.Screenshot')

                loop = GLib.MainLoop()
                result_path: list[str] = []

                def on_response(code, results):
                    if code == 0 and 'uri' in results:
                        uri = str(results['uri'])
                        clean_path = urllib.parse.unquote(uri[7:]) if uri.startswith('file://') else uri
                        result_path.append(clean_path)
                    loop.quit()

                options = {'interactive': dbus.Boolean(True), 'modal': dbus.Boolean(True)}
                req_path = iface.Screenshot('', options)
                req_obj = bus.get_object('org.freedesktop.portal.Desktop', req_path)
                req_obj.connect_to_signal('Response', on_response, dbus_interface='org.freedesktop.portal.Request')

                GLib.timeout_add(30000, loop.quit)
                loop.run()

                if result_path and os.path.exists(result_path[0]):
                    file_path = result_path[0]
                    img_bgr = cv2.imread(file_path)
                    with open(file_path, "rb") as f:
                        png_bytes = f.read()
                    try:
                        os.unlink(file_path)
                    except Exception:
                        pass
                    if png_bytes and img_bgr is not None and img_bgr.max() > 0:
                        b64_png = base64.b64encode(png_bytes).decode("utf-8")
                        return (png_bytes, b64_png, img_bgr)
            except Exception as e:
                print(f"[ScreenCapture] Native Portal capture error: {e}")

        return None

    def get_all_window_rects(self, monitor: MonitorInfo | None = None) -> list[tuple[int, int, int, int]]:
        """
        Retrieves bounding boxes (x, y, width, height) of all visible application windows
        on the specified monitor using native OS window APIs (zero camera flash, < 1ms).
        """
        rects: list[tuple[int, int, int, int]] = []
        import sys

        if sys.platform.startswith("linux"):
            try:
                import ctypes
                x11 = ctypes.cdll.LoadLibrary("libX11.so.6")
                display = x11.XOpenDisplay(None)
                if display:
                    root = x11.XDefaultRootWindow(display)
                    root_ret, parent_ret = ctypes.c_ulong(), ctypes.c_ulong()
                    children_ret = ctypes.POINTER(ctypes.c_ulong)()
                    nchildren = ctypes.c_uint()

                    class XWindowAttributes(ctypes.Structure):
                        _fields_ = [
                            ('x', ctypes.c_int), ('y', ctypes.c_int),
                            ('width', ctypes.c_int), ('height', ctypes.c_int),
                            ('border_width', ctypes.c_int), ('depth', ctypes.c_int),
                            ('visual', ctypes.c_void_p), ('root', ctypes.c_ulong),
                            ('class', ctypes.c_int), ('bit_gravity', ctypes.c_int),
                            ('win_gravity', ctypes.c_int), ('backing_store', ctypes.c_int),
                            ('backing_planes', ctypes.c_ulong), ('backing_pixel', ctypes.c_ulong),
                            ('save_under', ctypes.c_int), ('colormap', ctypes.c_ulong),
                            ('map_installed', ctypes.c_int), ('map_state', ctypes.c_int),
                            ('all_event_masks', ctypes.c_long), ('your_event_mask', ctypes.c_long),
                            ('do_not_propagate_mask', ctypes.c_long), ('override_redirect', ctypes.c_int),
                            ('screen', ctypes.c_void_p)
                        ]

                    if x11.XQueryTree(display, root, ctypes.byref(root_ret), ctypes.byref(parent_ret), ctypes.byref(children_ret), ctypes.byref(nchildren)):
                        if nchildren.value > 0:
                            for i in range(nchildren.value):
                                win_id = children_ret[i]
                                attrs = XWindowAttributes()
                                if x11.XGetWindowAttributes(display, win_id, ctypes.byref(attrs)):
                                    if attrs.map_state == 2 and attrs.width > 100 and attrs.height > 100 and attrs.override_redirect == 0:
                                        rx, ry, child = ctypes.c_int(), ctypes.c_int(), ctypes.c_ulong()
                                        x11.XTranslateCoordinates(display, win_id, root, 0, 0, ctypes.byref(rx), ctypes.byref(ry), ctypes.byref(child))
                                        rects.append((rx.value, ry.value, attrs.width, attrs.height))
                            x11.XFree(children_ret)
                    x11.XCloseDisplay(display)
            except Exception as e:
                print(f"[ScreenCapture] Linux window rect enumeration error: {e}")

        elif sys.platform == "win32":
            try:
                import ctypes
                user32 = ctypes.windll.user32

                class RECT(ctypes.Structure):
                    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

                WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

                def _enum_proc(hwnd, lParam):
                    if user32.IsWindowVisible(hwnd):
                        r = RECT()
                        user32.GetWindowRect(hwnd, ctypes.byref(r))
                        w, h = r.right - r.left, r.bottom - r.top
                        if w > 100 and h > 100:
                            rects.append((r.left, r.top, w, h))
                    return True

                user32.EnumWindows(WNDENUMPROC(_enum_proc), 0)
            except Exception as e:
                print(f"[ScreenCapture] Win32 window rect enumeration error: {e}")

        if monitor:
            filtered = []
            m_l, m_t, m_r, m_b = monitor.left, monitor.top, monitor.left + monitor.width, monitor.top + monitor.height
            for x, y, w, h in rects:
                if not (x + w <= m_l or x >= m_r or y + h <= m_t or y >= m_b):
                    filtered.append((x, y, w, h))
            return filtered

        return rects
