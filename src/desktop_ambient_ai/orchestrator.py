"""
Central Orchestrator Agent: coordinates hotkeys, vision pipeline, state machine, and LLM streaming.
"""

from __future__ import annotations

import sys
import threading
import time
from enum import Enum
from typing import Any

import numpy as np
from PyQt6.QtCore import QObject, QPoint, QRect, pyqtSignal, pyqtSlot

from .config import AppConfig
from .llm.base import BaseLLMWorker
from .llm.provider_factory import create_llm_worker
from .storage.conversation_store import ConversationSession, ConversationStore
from .tools.knowledge_base import KnowledgeBase
from .tools.tool_registry import ToolRegistry
from .ui.conversation_picker import ConversationPicker
from .ui.input_modal import InputModal
from .ui.overlay_view import OverlayView
from .ui.snip_overlay import ScreenSnipper
from .vision.capture import MonitorInfo, ScreenCapture
from .vision.spatial_finder import SpatialFinder


class AppState(Enum):
    IDLE = "IDLE"
    INPUT_ACTIVE = "INPUT_ACTIVE"
    ANALYZING = "ANALYZING"
    STREAMING = "STREAMING"
    DISPLAY = "DISPLAY"


class Orchestrator(QObject):
    """Central event coordinator and multi-agent lifecycle orchestrator."""

    # Internal thread-safe signals emitted from pynput listener
    _sig_quick_chat = pyqtSignal()
    _sig_conversation = pyqtSignal()
    _sig_new_conversation = pyqtSignal()
    _sig_ocr_selection = pyqtSignal()
    _sig_replay_buffer = pyqtSignal()
    _sig_dismiss = pyqtSignal()
    _sig_global_scroll = pyqtSignal(int)
    _sig_cycle_conv = pyqtSignal(int)

    def __init__(
        self,
        config: AppConfig,
        store: ConversationStore,
        tool_registry: ToolRegistry,
        knowledge_base: KnowledgeBase | None = None,
        ring_buffer: Any | None = None,
        human_adapter: Any | None = None,
        parent: QObject | None = None,
    ):
        super().__init__(parent)
        self.config = config
        self.store = store
        self.tool_registry = tool_registry
        self.knowledge_base = knowledge_base
        self.ring_buffer = ring_buffer
        self.human_adapter = human_adapter

        self.state = AppState.IDLE
        self._current_session: ConversationSession | None = None
        self._last_quick_session: ConversationSession | None = None
        self._promotion_deadline: float = 0.0
        self._snipping_from_modal: bool = False

        # Subsystems
        self.capture = ScreenCapture()
        self.spatial_finder = SpatialFinder(config)

        # UI Components
        self.input_modal = InputModal()
        self.overlay_view = OverlayView(config)
        self.conversation_picker = ConversationPicker(store)
        self.screen_snipper = ScreenSnipper(capture_engine=self.capture)

        # LLM Worker
        self.llm_worker: BaseLLMWorker = create_llm_worker(config.provider, parent=self)

        self._active_prompt_monitor: MonitorInfo | None = None
        self._active_prompt_rect: Any | None = None
        self._last_session_monitor: MonitorInfo | None = None

        self._setup_signals()
        self._start_input_listeners()

    def _setup_signals(self) -> None:
        """Connects UI and LLM signals to orchestrator handlers."""
        self._sig_quick_chat.connect(self.trigger_quick_chat)
        self._sig_conversation.connect(self.trigger_conversation)
        self._sig_new_conversation.connect(self.trigger_new_conversation)
        self._sig_ocr_selection.connect(self.trigger_ocr_selection)
        self._sig_replay_buffer.connect(self.trigger_replay_buffer)
        self._sig_dismiss.connect(self.dismiss)
        self._sig_global_scroll.connect(self.overlay_view.scroll_by_delta)
        self._sig_cycle_conv.connect(self.cycle_conversation)

        # Screen Snipper events
        self.screen_snipper.region_selected.connect(self.on_region_snipped)
        self.screen_snipper.cancelled.connect(self.on_snip_cancelled)

        # Input modal events
        self.input_modal.query_submitted.connect(self.on_query_submitted)
        self.input_modal.dismissed.connect(self.on_input_dismissed)
        self.input_modal.cycle_conv_requested.connect(self.cycle_conversation)
        self.input_modal.screen_resolved.connect(self._on_modal_screen_resolved)

        # Overlay events
        self.overlay_view.dismissed.connect(self.on_overlay_dismissed)

        # Conversation picker events
        self.conversation_picker.conversation_selected.connect(self.on_conversation_selected)
        self.conversation_picker.dismissed.connect(self.on_picker_dismissed)

        # LLM Worker events
        self.llm_worker.token_received.connect(self.overlay_view.append_token)
        self.llm_worker.stream_complete.connect(self.on_stream_complete)
        self.llm_worker.stream_error.connect(self.on_stream_error)
        self.llm_worker.tool_call_requested.connect(self.on_tool_call_requested)

    def _start_input_listeners(self) -> None:
        """Initializes global keyboard shortcuts and mouse scroll listener in daemon threads."""
        try:
            from pynput import keyboard, mouse

            hotkeys_map = {
                self.config.hotkeys.quick_chat: lambda: self._sig_quick_chat.emit(),
                self.config.hotkeys.conversation: lambda: self._sig_conversation.emit(),
                self.config.hotkeys.new_conversation: lambda: self._sig_new_conversation.emit(),
                self.config.hotkeys.ocr_selection: lambda: self._sig_ocr_selection.emit(),
                self.config.hotkeys.replay_buffer: lambda: self._sig_replay_buffer.emit(),
                self.config.hotkeys.dismiss: lambda: self._sig_dismiss.emit(),
                "<alt>+<up>": lambda: self._sig_cycle_conv.emit(-1),
                "<alt>+<down>": lambda: self._sig_cycle_conv.emit(1),
            }

            self._hotkey_listener = keyboard.GlobalHotKeys(hotkeys_map)
            self._hotkey_thread = threading.Thread(target=self._hotkey_listener.run, daemon=True)
            self._hotkey_thread.start()

            def _on_mouse_scroll(x, y, dx, dy):
                if self.overlay_view.isVisible():
                    self._sig_global_scroll.emit(int(dy))

            self._mouse_listener = mouse.Listener(on_scroll=_on_mouse_scroll)
            self._mouse_thread = threading.Thread(target=self._mouse_listener.run, daemon=True)
            self._mouse_thread.start()
        except Exception as e:
            print(f"[Orchestrator] Global input hook initialization failed: {e}", file=sys.stderr)

    def _get_cursor_pos(self) -> tuple[int, int] | None:
        """Returns current cursor position in Qt logical coordinates (Wayland-safe)."""
        return self.capture.get_cursor_position()

    def _get_target_monitor(self) -> MonitorInfo | None:
        """Determines target monitor based on screen_target preference.

        Uses focused-window / cursor detection on Windows/macOS/X11.
        Returns None on Wayland if unresolvable before window show.
        """
        all_monitors = self.capture.get_all_monitors()
        active_monitor = self.capture.get_focused_window_monitor()

        if not active_monitor:
            return None

        use_alternate = (
            self.config.overlay.screen_target == "alternate_screen"
            or self.config.overlay.prefer_alternate_monitor
        )

        if len(all_monitors) > 1 and use_alternate:
            alternates = [m for m in all_monitors if m.index != active_monitor.index]
            return alternates[0] if alternates else active_monitor
        return active_monitor

    @pyqtSlot(object)
    def _on_modal_screen_resolved(self, qscreen: Any) -> None:
        """Triggered on Wayland when input modal resolves its assigned active screen."""
        target_mon = self.capture.get_monitor_for_screen(qscreen)
        self._active_prompt_monitor = target_mon
        self._active_prompt_rect = self.input_modal.geometry()

    def _show_input_prompt(
        self,
        mode: str = "quick",
        turn_count: int = 1,
        title: str | None = None,
        clear_text: bool = True,
        target_monitor: MonitorInfo | None = None,
        exact_pos: QPoint | None = None,
    ) -> None:
        """Helper to show modal with user configured placement, screen target, and adaptive luminance contrast."""
        self.state = AppState.INPUT_ACTIVE
        self.input_modal.set_mode(mode, turn_count=turn_count, title=title)
        target_mon = target_monitor or self._get_target_monitor()
        self._active_prompt_monitor = target_mon

        # Determine prompt coordinates and adaptive contrast theme
        modal_w, modal_h = self.input_modal.width(), self.input_modal.height()
        placement = self.config.overlay.prompt_placement
        use_clutter_avoidance = getattr(self.config.overlay, "prompt_clutter_avoidance", True)

        theme = None
        chosen_pos: QPoint | None = None

        if target_mon:
            if exact_pos:
                chosen_pos = exact_pos
            else:
                cursor_pos = self._get_cursor_pos()
                if placement == "cursor" and cursor_pos:
                    target_x = cursor_pos[0] - modal_w // 2
                    target_y = cursor_pos[1] - modal_h // 2
                elif placement == "clearest_area":
                    win_rects = self.capture.get_all_window_rects(target_mon)
                    dummy_frame = np.zeros((target_mon.physical_height or 1080, target_mon.physical_width or 1920, 3), dtype=np.uint8)
                    spatial_res = self.spatial_finder.analyze(
                        frame=dummy_frame,
                        monitor=target_mon,
                        desired_width=modal_w,
                        desired_height=modal_h,
                        cursor_pos=cursor_pos,
                        window_rects=win_rects,
                    )
                    target_x = spatial_res.target_rect.x
                    target_y = spatial_res.target_rect.y
                else:
                    # Default: "center"
                    target_x = target_mon.left + (target_mon.width - modal_w) // 2
                    target_y = target_mon.top + (target_mon.height - modal_h) // 2

                margin = 24
                clamped_x = max(target_mon.left + margin, min(target_x, target_mon.right - modal_w - margin))
                clamped_y = max(target_mon.top + margin, min(target_y, target_mon.bottom - modal_h - margin))
                chosen_pos = QPoint(clamped_x, clamped_y)

        self.input_modal.show_modal(
            monitor=target_mon,
            placement=placement,
            theme=None,
            clear_text=clear_text,
            exact_pos=chosen_pos,
            cursor_pos=self._get_cursor_pos(),
        )
        self._active_prompt_rect = self.input_modal.geometry()

    @pyqtSlot()
    def trigger_quick_chat(self) -> None:
        """Handles Alt+1 trigger for quick query. Retains fast model & warm KV cache across quick follow-ups."""
        if self.state == AppState.INPUT_ACTIVE:
            self.input_modal.hide()
            self.state = AppState.IDLE
            return

        now = time.monotonic()
        is_followup = bool(
            self._last_quick_session
            and (self.overlay_view.isVisible() or now < self._promotion_deadline)
        )

        if is_followup and self._last_quick_session:
            # Keep on fast quick model with existing KV cache / context window for instant follow-up response!
            self._current_session = self._last_quick_session
            turn_count = len([m for m in self._current_session.messages if m.get("role") == "user"]) + 1
            followup_mon = self._last_session_monitor or self._active_prompt_monitor
            self._show_input_prompt(
                mode="quick",
                turn_count=turn_count,
                title="Quick Follow-up",
                target_monitor=followup_mon,
            )
        else:
            self._current_session = self.store.create_session(mode="quick")
            self._last_quick_session = self._current_session
            self._show_input_prompt(mode="quick", turn_count=1)

    @pyqtSlot()
    def trigger_conversation(self) -> None:
        """Handles Alt+2 trigger: opens active persistent conversation or promotes quick chat with deep reasoning model."""
        if self.state == AppState.INPUT_ACTIVE:
            self.input_modal.hide()
            self.state = AppState.IDLE
            return

        # If user was in a quick session and explicitly presses Alt+2: promote to persistent & load deep model!
        if self._last_quick_session and self._current_session == self._last_quick_session and self._current_session.mode == "quick":
            self._last_quick_session.promote_to_persistent()
            turn_count = len([m for m in self._current_session.messages if m.get("role") == "user"]) + 1
            followup_mon = self._last_session_monitor or self._active_prompt_monitor
            self._show_input_prompt(
                mode="conversation",
                turn_count=turn_count,
                title=self._last_quick_session.title,
                target_monitor=followup_mon,
            )
            return

        latest = self.store.get_latest_persistent()
        if latest:
            self._current_session = latest
            turn_count = len([m for m in latest.messages if m.get("role") == "user"]) + 1
            followup_mon = self._last_session_monitor or self._active_prompt_monitor
            self._show_input_prompt(mode="conversation", turn_count=turn_count, title=latest.title, target_monitor=followup_mon)
        else:
            self._current_session = self.store.create_session(mode="persistent")
            self._show_input_prompt(mode="conversation", turn_count=1, title="New Conversation")

    @pyqtSlot()
    def trigger_new_conversation(self) -> None:
        """Handles Alt+Shift+2: starts a brand new persistent conversation."""
        self._current_session = self.store.create_session(mode="persistent")
        self._last_session_monitor = None
        self._show_input_prompt(mode="conversation", turn_count=1, title="New Conversation")

    @pyqtSlot()
    def trigger_ocr_selection(self) -> None:
        """Handles Alt+3 trigger for interactive screen region snipping."""
        if self.screen_snipper.isVisible():
            self.screen_snipper._cancel()
            return

        if self.input_modal.isVisible():
            self._snipping_from_modal = True
            self._saved_prompt_pos = self.input_modal.pos()
            self._saved_prompt_monitor = self._active_prompt_monitor
            # If a trailing '3' was accidentally captured in the text input, clean it
            txt = self.input_modal.input_edit.text()
            if txt.endswith("3"):
                self.input_modal.input_edit.setText(txt[:-1])
            self.input_modal.hide()
        else:
            self._snipping_from_modal = False
            self._saved_prompt_pos = None
            self._saved_prompt_monitor = None

        self.screen_snipper.start_selection()

    @pyqtSlot()
    def trigger_replay_buffer(self, seconds: float | None = None) -> int:
        """Handles Alt+4 / --replay: attaches recent keyframes from the RAM rolling video buffer."""
        secs = float(seconds if seconds is not None else self.config.ring_buffer.replay_default_seconds)
        max_frames = int(self.config.ring_buffer.replay_max_frames)
        frames_b64: list[str] = []
        if self.ring_buffer is not None:
            recent = self.ring_buffer.get_recent_keyframes(seconds=secs, max_frames=max_frames)
            frames_b64 = [f.to_base64() for f in recent]

        is_capable = self.llm_worker.is_vision_capable()
        if not is_capable:
            vision_models = self.llm_worker.find_vision_models()
            is_capable = bool(vision_models)

        self.input_modal.attach_replay_frames(frames_b64, seconds=secs, is_vision_capable=is_capable)
        self._current_session = self.store.create_session(mode="quick")
        self._last_quick_session = self._current_session
        self._show_input_prompt(
            mode="quick",
            turn_count=1,
            title=f"Replay ({int(round(secs))}s)",
            clear_text=False,
        )
        return len(frames_b64)

    @pyqtSlot(bytes, str, object, QRect)
    def on_region_snipped(self, png_bytes: bytes, b64_png: str, crop_bgr: Any, rect: QRect) -> None:
        """Attaches snipped image to active or newly opened prompt box."""
        is_capable = self.llm_worker.is_vision_capable()
        if not is_capable:
            vision_models = self.llm_worker.find_vision_models()
            is_capable = bool(vision_models)

        self.input_modal.attach_image_snip(b64_png, rect.width(), rect.height(), is_vision_capable=is_capable)

        if self._snipping_from_modal:
            self._show_input_prompt(
                mode=self.input_modal.mode,
                turn_count=self.input_modal.turn_count,
                clear_text=False,
                target_monitor=self._saved_prompt_monitor,
                exact_pos=self._saved_prompt_pos,
            )
        else:
            now = time.monotonic()
            is_followup = bool(
                self._last_quick_session
                and (self.overlay_view.isVisible() or now < self._promotion_deadline)
            )
            if is_followup and self._last_quick_session:
                self._last_quick_session.promote_to_persistent()
                self._current_session = self._last_quick_session
                turn_count = len([m for m in self._current_session.messages if m.get("role") == "user"]) + 1
                self._show_input_prompt(mode="conversation", turn_count=turn_count, title="Follow-up", clear_text=False)
            else:
                self._current_session = self.store.create_session(mode="quick")
                self._last_quick_session = self._current_session
                self._show_input_prompt(mode="quick", turn_count=1, clear_text=False)

    @pyqtSlot()
    def on_snip_cancelled(self) -> None:
        """Restores modal if snipper is cancelled."""
        if self._snipping_from_modal:
            self._show_input_prompt(
                mode=self.input_modal.mode,
                turn_count=self.input_modal.turn_count,
                clear_text=False,
                target_monitor=self._saved_prompt_monitor,
                exact_pos=self._saved_prompt_pos,
            )
        else:
            self.state = AppState.IDLE

    @pyqtSlot(int)
    def cycle_conversation(self, delta: int) -> None:
        """Cycles through past persistent conversation sessions in real time."""
        if self.conversation_picker.isVisible():
            if delta > 0:
                self.conversation_picker.select_next()
            else:
                self.conversation_picker.select_previous()
            return

        summaries = self.store.list_persistent(limit=30)
        if not summaries:
            return

        current_idx = 0
        if self._current_session and self._current_session.mode == "persistent":
            for idx, s in enumerate(summaries):
                if s.id == self._current_session.id:
                    current_idx = idx
                    break
            next_idx = (current_idx + delta) % len(summaries)
        else:
            next_idx = 0 if delta >= 0 else len(summaries) - 1

        target_summary = summaries[next_idx]
        session = self.store.get_session(target_summary.id)
        if session:
            self._current_session = session
            turn_count = len([m for m in session.messages if m.get("role") == "user"]) + 1
            if self.input_modal.isVisible():
                self.input_modal.set_mode("conversation", turn_count=turn_count, title=session.title)
            else:
                followup_mon = self._last_session_monitor or self._active_prompt_monitor
                self._show_input_prompt(
                    mode="conversation",
                    turn_count=turn_count,
                    title=session.title,
                    clear_text=False,
                    target_monitor=followup_mon,
                )

    @pyqtSlot()
    def show_conversation_picker(self) -> None:
        """Displays conversation picker popup."""
        self.conversation_picker.show_picker(cursor_pos=self._get_cursor_pos())

    @pyqtSlot(str)
    def on_conversation_selected(self, conv_id: str) -> None:
        """Loads selected conversation from store and opens prompt for follow-up."""
        session = self.store.get_session(conv_id)
        if session:
            self._current_session = session
            turn_count = len([m for m in session.messages if m.get("role") == "user"]) + 1
            followup_mon = self._last_session_monitor or self._active_prompt_monitor
            self._show_input_prompt(mode="conversation", turn_count=turn_count, title=session.title, target_monitor=followup_mon)

    @pyqtSlot()
    def on_picker_dismissed(self) -> None:
        self.state = AppState.IDLE

    @pyqtSlot()
    def dismiss(self) -> None:
        """Dismisses any active input modal or floating overlay."""
        if self.llm_worker.isRunning():
            self.llm_worker.cancel()

        if self.screen_snipper.isVisible():
            self.screen_snipper.hide()

        if self.input_modal.isVisible():
            self.input_modal.hide()

        if self.conversation_picker.isVisible():
            self.conversation_picker.hide()

        if self.overlay_view.isVisible():
            self.overlay_view.dismiss_smoothly()

        self.state = AppState.IDLE

    @pyqtSlot(str, str)
    def on_query_submitted(self, query: str, mode: str) -> None:
        """Processes submitted query with spatial analysis and LLM inference."""
        self.state = AppState.ANALYZING

        if not self._current_session:
            self._current_session = self.store.create_session(mode="quick")
            self._last_quick_session = self._current_session

        effective_mode = "conversation" if self._current_session.mode == "persistent" else "quick"
        is_promoted = (
            effective_mode == "conversation"
            and len([m for m in self._current_session.messages if m.get("role") == "user"]) > 0
        )

        attached_imgs = self.input_modal.get_attached_images()
        self.input_modal.detach_image()

        self._active_prompt_rect = self.input_modal.geometry()
        target_monitor = self._active_prompt_monitor or self._get_target_monitor() or self.capture.get_primary_monitor()
        if sys.platform.startswith("linux"):
            frame = np.zeros((target_monitor.physical_height or 1080, target_monitor.physical_width or 1920, 3), dtype=np.uint8)
        else:
            frame = self.capture.capture_monitor(target_monitor)

        # Check exclusive fullscreen game safety
        if self.capture.is_exclusive_fullscreen():
            print("[Orchestrator] Exclusive fullscreen detected. Suppressing overlay to protect application.")

        # 2. Run Spatial Analysis (on target monitor, using flash-free window clutter bounds)
        cursor_pos = self._get_cursor_pos()
        window_rects = self.capture.get_all_window_rects(target_monitor)
        spatial = self.spatial_finder.analyze(
            frame=frame,
            monitor=target_monitor,
            prompt_rect=self._active_prompt_rect,
            cursor_pos=cursor_pos,
            window_rects=window_rects,
        )

        # 3. Prepare Overlay View
        turn_count = len([m for m in self._current_session.messages if m.get("role") == "user"]) + 1
        self.overlay_view.prepare_for_stream(spatial, mode=effective_mode, turn_count=turn_count)
        if is_promoted:
            self.overlay_view.mark_promoted()

        # 4. Prepare Context & Message History
        self._current_session.add_message("user", query)

        messages_payload = self._build_messages_payload(query)
        tools = self.tool_registry.get_tool_definitions()

        # 5. Start LLM Streaming
        self.state = AppState.STREAMING
        self.llm_worker.start_stream(
            messages_payload,
            tools=tools if tools else None,
            mode=effective_mode,
            images=attached_imgs if attached_imgs else None,
        )

    def _select_target_monitor_and_frame(self) -> tuple[MonitorInfo, np.ndarray]:
        """Chooses target monitor (based on screen_target preference) and takes capture."""
        target_monitor = self._get_target_monitor()
        frame = self.capture.capture_monitor(target_monitor)
        return target_monitor, frame

    def _build_messages_payload(self, current_query: str) -> list[dict[str, Any]]:
        """Constructs LLM message payload with system prompt, live hu.ma.n proprioception, RAG, and history."""
        system_content = self.config.system_prompt

        # Inject live `[hu.ma.n SELF-STATE]` when attached so vi.si.on quick queries know all attached organs & capabilities
        if self.human_adapter is not None and hasattr(self.human_adapter, "get_proprioception_prompt"):
            prop_block = str(self.human_adapter.get_proprioception_prompt() or "").strip()
            if prop_block:
                system_content += (
                    "\n\nYou are the `vi.si.on` overlay organ currently attached to the `hu.ma.n` ecosystem. "
                    "Answer questions about your attached organs, active/missing capabilities, hardware, and sandbox mode "
                    "strictly from the live self-state snapshot below:\n\n"
                    f"{prop_block}"
                )

        # Inject RAG Knowledge Base context if available
        if self.knowledge_base and self.config.knowledge_base.enabled:
            rag_context = self.knowledge_base.format_context_for_prompt(current_query)
            if rag_context:
                system_content += f"\n\n{rag_context}"

        payload: list[dict[str, Any]] = [{"role": "system", "content": system_content}]

        # Append session messages
        if self._current_session:
            for m in self._current_session.messages:
                payload.append({"role": m["role"], "content": m["content"]})

        return payload

    @pyqtSlot()
    def on_stream_complete(self) -> None:
        """Triggered when LLM token stream finishes."""
        self.state = AppState.DISPLAY
        self.overlay_view.finalize_display()

        # Save assistant message
        full_text = self.overlay_view.content_edit.toPlainText()
        if self._current_session and full_text:
            self._current_session.add_message("assistant", full_text)

        # Set promotion deadline (60 seconds after completion)
        self._promotion_deadline = time.monotonic() + self.config.conversation.promotion_timeout_seconds

    @pyqtSlot(str)
    def on_stream_error(self, error_msg: str) -> None:
        """Handles streaming failure."""
        self.state = AppState.DISPLAY
        self.overlay_view.append_token(f"\n\n[Error: {error_msg}]")
        self.overlay_view.finalize_display()

    @pyqtSlot(list)
    def on_tool_call_requested(self, tool_calls: list) -> None:
        """Executes requested tool calls and sends results back to LLM to resume generation."""
        self.overlay_view.append_token("\n*Executing tool calls...*\n")
        tool_results = []
        for tc in tool_calls:
            name = tc.get("name", "")
            args = tc.get("arguments", {})
            result_str = self.tool_registry.execute(name, args)
            tool_results.append({
                "role": "tool",
                "name": name,
                "content": result_str,
            })

        # Append tool interactions to conversation messages and resume stream
        if self._current_session:
            self._current_session.messages.extend(tool_results)
            messages_payload = self._build_messages_payload("")
            self.llm_worker.start_stream(messages_payload)

    @pyqtSlot()
    def on_input_dismissed(self) -> None:
        self.state = AppState.IDLE

    @pyqtSlot()
    def on_overlay_dismissed(self) -> None:
        self.state = AppState.IDLE
        # The promotion grace period timer starts from the moment the overlay disappears
        self._promotion_deadline = time.monotonic() + self.config.conversation.promotion_timeout_seconds
