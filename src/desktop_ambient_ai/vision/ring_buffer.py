"""Ultra-light RAM-only visual-diff rolling video ring buffer for `vi.si.on`.

Powers two signature `hu.ma.n` features with near-zero resource overhead:
1. "What just happened?" — retroactive diagnosis of vanished error popups or UI glitches.
2. Retroactive teaching — "Turn the last 2 minutes into a reusable skill."

Hard efficiency & privacy guarantees:
- Strictly RAM-only (0 SSD writes) with hard byte cap (`max_memory_mb`, default 25 MiB).
- Visual-diff deduplication: static screens store 0 new frames (~0% CPU/RAM growth).
- Privacy window blocklist: skips frames automatically when password managers / `.env` /
  private browsing windows have focus.
- Auto-yield: pauses capture automatically when `paused_for_load` is set (games / heavy GPU).
- Persistent Wayland `xdg-desktop-portal` ScreenCast `persist_mode=2` restore token helper.
"""

from __future__ import annotations

import base64
import contextlib
import os
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Deque, Dict, List, Optional

from ..config import RingBufferConfig, get_default_config_dir


@dataclass(frozen=True)
class BufferedFrame:
    """Single compressed keyframe held strictly in RAM."""

    ts: float
    jpeg_bytes: bytes
    width: int
    height: int
    window_title: str = ""
    diff_score: float = 0.0

    @property
    def size_bytes(self) -> int:
        return len(self.jpeg_bytes)

    def to_base64(self) -> str:
        return base64.b64encode(self.jpeg_bytes).decode("ascii")


def default_portal_token_path() -> Path:
    return get_default_config_dir() / "portal_restore.token"


def load_portal_restore_token(path: Optional[Path] = None) -> str:
    """Load saved `xdg-desktop-portal` ScreenCast `persist_mode=2` restore token (one-time prompt)."""
    target = path or default_portal_token_path()
    if target.is_file():
        return target.read_text(encoding="utf-8").strip()
    return ""


def save_portal_restore_token(token: str, path: Optional[Path] = None) -> Path:
    """Persist `xdg-desktop-portal` ScreenCast restore token with `chmod 600`."""
    target = path or default_portal_token_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(token.strip() + "\n", encoding="utf-8")
    with contextlib.suppress(OSError):
        os.chmod(target, 0o600)
    return target


class RollingVideoBuffer:
    """Thread-safe, strictly memory-capped RAM ring buffer storing visual-diff keyframes."""

    def __init__(self, config: Optional[RingBufferConfig] = None) -> None:
        self.config = config or RingBufferConfig()
        self._frames: Deque[BufferedFrame] = deque()
        self._total_bytes: int = 0
        self._last_thumb: Optional[Any] = None
        self._lock = threading.Lock()
        self.paused_for_load: bool = False
        self._skipped_privacy: int = 0
        self._skipped_static: int = 0

    @property
    def max_bytes(self) -> int:
        return max(1, int(self.config.max_memory_mb)) * 1024 * 1024

    def is_window_sensitive(self, window_title: str) -> bool:
        """Return True if the active window title matches any configured privacy blocklist pattern."""
        if not window_title:
            return False
        low = window_title.lower()
        return any(pat.lower() in low for pat in self.config.privacy_blocklist if pat.strip())

    def _compute_thumbnail(self, frame_bgr: Any) -> Any:
        import cv2
        import numpy as np

        gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY) if frame_bgr.ndim == 3 else frame_bgr
        return cv2.resize(gray, (96, 54), interpolation=cv2.INTER_AREA).astype(np.float32)

    def _encode_frame(self, frame_bgr: Any) -> bytes:
        import cv2

        h, w = frame_bgr.shape[:2]
        max_w = max(320, int(self.config.max_frame_width))
        if w > max_w:
            scale = max_w / float(w)
            frame_bgr = cv2.resize(frame_bgr, (max_w, max(1, int(h * scale))), interpolation=cv2.INTER_AREA)
        ok, buf = cv2.imencode(
            ".jpg",
            frame_bgr,
            [int(cv2.IMWRITE_JPEG_QUALITY), int(self.config.jpeg_quality)],
        )
        if not ok:
            raise ValueError("Failed to encode frame as JPEG.")
        return buf.tobytes()

    def _evict_locked(self, now: float) -> None:
        cutoff = now - float(self.config.max_duration_s)
        while self._frames and self._frames[0].ts < cutoff:
            old = self._frames.popleft()
            self._total_bytes = max(0, self._total_bytes - old.size_bytes)
        while self._frames and self._total_bytes > self.max_bytes:
            old = self._frames.popleft()
            self._total_bytes = max(0, self._total_bytes - old.size_bytes)

    def push_frame(
        self,
        frame_bgr: Any,
        *,
        window_title: str = "",
        ts: Optional[float] = None,
        force: bool = False,
    ) -> Optional[BufferedFrame]:
        """Accept a BGR frame if not paused, not privacy-masked, and visually changed from last frame."""
        import numpy as np
        if frame_bgr is None or getattr(frame_bgr, "size", 0) == 0:
            return None
        if len(getattr(frame_bgr, "shape", ())) < 2 or frame_bgr.shape[0] <= 0 or frame_bgr.shape[1] <= 0:
            return None
        if self.paused_for_load and not force:
            return None
        if self.is_window_sensitive(window_title):
            with self._lock:
                self._skipped_privacy += 1
            return None

        now = ts if ts is not None else time.time()
        thumb = self._compute_thumbnail(frame_bgr)

        with self._lock:
            diff_score = 100.0
            if self._last_thumb is not None:
                diff_score = float(np.mean(np.abs(thumb - self._last_thumb)))
                if not force and diff_score < float(self.config.diff_threshold):
                    self._skipped_static += 1
                    self._evict_locked(now)
                    return None

            jpeg = self._encode_frame(frame_bgr)
            h, w = frame_bgr.shape[:2]
            entry = BufferedFrame(
                ts=now,
                jpeg_bytes=jpeg,
                width=w,
                height=h,
                window_title=window_title,
                diff_score=round(diff_score, 2),
            )
            self._frames.append(entry)
            self._total_bytes += entry.size_bytes
            self._last_thumb = thumb
            self._evict_locked(now)
            return entry

    def get_recent_keyframes(
        self,
        seconds: float = 30.0,
        max_frames: int = 6,
        *,
        now: Optional[float] = None,
    ) -> List[BufferedFrame]:
        """Return up to `max_frames` evenly spaced keyframes from the last `seconds`."""
        ref_now = now if now is not None else time.time()
        cutoff = ref_now - max(1.0, seconds)
        with self._lock:
            window = [f for f in self._frames if f.ts >= cutoff]
        if len(window) <= max_frames:
            return window
        import numpy as np

        # Evenly sample including first and latest frames so start + end state are always captured
        indices = np.linspace(0, len(window) - 1, num=max_frames, dtype=int)
        return [window[int(i)] for i in indices]

    def stats(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "frame_count": len(self._frames),
                "memory_bytes": self._total_bytes,
                "memory_mb": round(self._total_bytes / (1024 * 1024), 3),
                "max_memory_mb": self.config.max_memory_mb,
                "max_duration_s": self.config.max_duration_s,
                "paused_for_load": self.paused_for_load,
                "skipped_static": self._skipped_static,
                "skipped_privacy": self._skipped_privacy,
            }

    def clear(self) -> None:
        with self._lock:
            self._frames.clear()
            self._total_bytes = 0
            self._last_thumb = None


def build_what_happened_payload(
    ring_buffer: RollingVideoBuffer,
    *,
    question: str = "What just happened on my screen? Explain any error, popup, or state change.",
    seconds: float = 30.0,
    max_frames: int = 6,
    now: Optional[float] = None,
) -> Dict[str, Any]:
    """Extract keyframes from the rolling RAM buffer and format a multimodal request for `br.ai.n`."""
    frames = ring_buffer.get_recent_keyframes(seconds=seconds, max_frames=max_frames, now=now)
    images = [f.to_base64() for f in frames]
    timeline = [
        {
            "offset_s": round(f.ts - frames[-1].ts, 1) if frames else 0.0,
            "window_title": f.window_title,
            "diff_score": f.diff_score,
        }
        for f in frames
    ]
    timeline_text = (
        "\n".join(f"- t={t['offset_s']}s (window='{t['window_title']}', diff={t['diff_score']})" for t in timeline)
        or "- no keyframes captured yet"
    )
    messages = [
        {
            "role": "system",
            "content": (
                "You are analyzing a chronological sequence of desktop keyframes from vi.si.on's "
                "RAM rolling buffer. Identify clearly what changed, any error or notification that "
                "appeared, and the concrete next step to fix or automate it."
            ),
        },
        {
            "role": "user",
            "content": f"{question}\n\nCaptured keyframe timeline ({len(frames)} frames):\n{timeline_text}",
        },
    ]
    return {
        "messages": messages,
        "images": images,
        "frame_count": len(frames),
        "timeline": timeline,
    }


def _empty_title() -> str:
    return ""


def _not_fullscreen() -> bool:
    return False


@dataclass
class BackgroundRingRecorder:
    """Optional low-CPU background sampler feeding `RollingVideoBuffer` on a timer."""

    ring_buffer: RollingVideoBuffer
    capture_fn: Callable[[], Optional[Any]]
    window_title_fn: Callable[[], str] = _empty_title
    is_fullscreen_fn: Callable[[], bool] = _not_fullscreen
    _stop: threading.Event = field(default_factory=threading.Event, init=False)
    _thread: Optional[threading.Thread] = field(default=None, init=False)

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="vision-ring-buffer", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None

    def _loop(self) -> None:
        interval = max(0.5, float(self.ring_buffer.config.sample_interval_s))
        while not self._stop.is_set():
            try:
                if not self.ring_buffer.paused_for_load and not self.is_fullscreen_fn():
                    frame = self.capture_fn()
                    if frame is not None and frame.size > 0:
                        self.ring_buffer.push_frame(frame, window_title=self.window_title_fn())
            except Exception:
                pass
            self._stop.wait(interval)
