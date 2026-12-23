"""
Main Application Entry Point and Lifecycle Supervisor with IPC Single-Instance Support.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import signal
import sys
import threading

from .config import AppConfig, load_config
from .human_adapter import VisionOrganAdapter
from .utils.environment import detect_display_mode, has_graphical_display
from .vision.ring_buffer import BackgroundRingRecorder, RollingVideoBuffer

IPC_SERVER_NAME = "vi_si_on_ipc_server"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="vi.si.on - Ambient Desktop AI Overlay (GUI & Headless)")
    parser.add_argument("--config", type=str, help="Custom configuration JSON path", default=None)
    parser.add_argument("--headless", action="store_true", help="Force headless vision organ mode (no PyQt6 GUI)")
    parser.add_argument("--wizard", "--reset-setup", action="store_true", help="Launch interactive setup wizard")
    parser.add_argument("--quick", action="store_true", help="Trigger quick query modal")
    parser.add_argument("--conversation", action="store_true", help="Trigger active conversation modal")
    parser.add_argument("--new", action="store_true", help="Trigger brand new conversation modal")
    parser.add_argument("--snip", action="store_true", help="Trigger interactive screen region snipping")
    parser.add_argument(
        "--replay",
        action="store_true",
        help="Trigger 'What just happened?' replay from the RAM rolling video buffer (Alt+4)",
    )
    parser.add_argument("--picker", action="store_true", help="Open conversation history picker")
    parser.add_argument("--enable-autostart", action="store_true", help="Configure vi.si.on to launch on system login")
    parser.add_argument("--disable-autostart", action="store_true", help="Remove vi.si.on from system login autostart")
    parser.add_argument("--setup-shortcuts", action="store_true", help="Configure native GNOME/Ubuntu desktop shortcuts")
    parser.add_argument("--remove-shortcuts", action="store_true", help="Remove native GNOME/Ubuntu desktop shortcuts")
    parser.add_argument("--quit", action="store_true", help="Stop running ambient daemon instance")
    return parser.parse_args(argv)


def _run_headless_daemon(config: AppConfig) -> int:
    """Run `vi.si.on` cleanly in zero-Qt headless mode (reports `display_mode=headless` to `hu.ma.n`)."""
    ring = RollingVideoBuffer(config.ring_buffer)
    adapter = VisionOrganAdapter(display_mode="headless", ring_buffer=ring)
    print("[vi.si.on] No graphical display detected (or --headless set); running in headless vision organ mode.")

    async def _serve() -> None:
        await adapter.start_background()
        try:
            while True:
                await asyncio.sleep(3600)
        except asyncio.CancelledError:
            pass
        finally:
            await adapter.stop_background()

    try:
        asyncio.run(_serve())
    except KeyboardInterrupt:
        pass
    return 0


def _start_adapter_thread(adapter: VisionOrganAdapter) -> tuple[threading.Thread, asyncio.AbstractEventLoop]:
    """Run the zero-config `hu.ma.n` auto-attach adapter on a lightweight background asyncio thread."""
    loop = asyncio.new_event_loop()

    def _runner() -> None:
        asyncio.set_event_loop(loop)
        loop.create_task(adapter.start_background())
        loop.run_forever()

    thread = threading.Thread(target=_runner, name="vision-human-adapter", daemon=True)
    thread.start()
    return thread, loop


def send_ipc_command(command: str) -> bool:
    """Sends command to an already running vi.si.on instance via local socket."""
    from PyQt6.QtNetwork import QLocalSocket

    socket = QLocalSocket()
    socket.connectToServer(IPC_SERVER_NAME)
    if socket.waitForConnected(500):
        socket.write(command.encode("utf-8"))
        socket.waitForBytesWritten(500)
        socket.disconnectFromServer()
        return True
    return False


def main() -> int:
    # Allow Ctrl+C to terminate application gracefully in terminal
    signal.signal(signal.SIGINT, signal.SIG_DFL)

    args = parse_args()

    # Handle Autostart and Shortcut management CLI commands
    if args.enable_autostart:
        from .utils.autostart import setup_autostart
        return 0 if setup_autostart() else 1
    if args.disable_autostart:
        from .utils.autostart import disable_autostart
        return 0 if disable_autostart() else 1
    if args.setup_shortcuts:
        from .utils.autostart import setup_gnome_shortcuts
        return 0 if setup_gnome_shortcuts() else 1
    if args.remove_shortcuts:
        from .utils.autostart import disable_gnome_shortcuts
        return 0 if disable_gnome_shortcuts() else 1

    # Determine command to dispatch
    command = "show"
    if args.wizard:
        command = "wizard"
    elif args.quick:
        command = "quick"
    elif args.conversation:
        command = "conversation"
    elif args.new:
        command = "new"
    elif args.snip:
        command = "snip"
    elif args.replay:
        command = "replay"
    elif args.picker:
        command = "picker"
    elif args.quit:
        command = "quit"

    # Auto-detect GUI vs. Headless BEFORE importing PyQt6
    display_mode = detect_display_mode(force_headless=args.headless)
    if not has_graphical_display(force_headless=args.headless):
        config = load_config(args.config)
        return _run_headless_daemon(config)

    # Ensure Qt handles Linux/Wayland/WSL2 display servers gracefully
    if sys.platform.startswith("linux") and "QT_QPA_PLATFORM" not in os.environ:
        if display_mode in ("wayland", "wsl2_wslg"):
            os.environ["QT_QPA_PLATFORM"] = "wayland;xcb"
        else:
            os.environ["QT_QPA_PLATFORM"] = "xcb;wayland"

    from PyQt6.QtCore import QTimer
    from PyQt6.QtNetwork import QLocalServer
    from PyQt6.QtWidgets import QApplication

    from .llm.provider_factory import create_llm_worker
    from .orchestrator import Orchestrator
    from .storage.conversation_store import ConversationStore
    from .tools.knowledge_base import KnowledgeBase
    from .tools.mcp_bridge import MCPBridge
    from .tools.tool_registry import ToolRegistry
    from .tools.web_search import SearXNGSearch
    from .ui.confirm_dialog import ConfirmPromptBridge, ConfirmPromptDialog
    from .ui.ghost_cursor import GhostCursorBridge, GhostCursorOverlay
    from .ui.setup_wizard import SetupWizard
    from .ui.tray import SystemTrayManager

    # Initialize Qt Application
    app = QApplication(sys.argv)
    app.setApplicationName("vi.si.on")
    app.setOrganizationName("vi.si.on")
    app.setQuitOnLastWindowClosed(False)

    # 1. Check if an instance is already running
    if send_ipc_command(command):
        print(f"[vi.si.on] Dispatched command '{command}' to running instance.")
        return 0

    # If --quit was requested but no instance was running
    if args.quit:
        print("[vi.si.on] No running instance found.")
        return 0

    # 2. Start Primary Instance
    config: AppConfig = load_config(args.config)

    # Launch Setup Wizard on first launch or if requested
    first_launch = not config.setup_complete or args.wizard
    if first_launch:
        wizard = SetupWizard(config)
        wizard.exec()

    # Initialize Storage Subsystem
    conversation_store = ConversationStore()

    # Initialize Tools Subsystems
    web_search = SearXNGSearch(config.web_search)
    knowledge_base = KnowledgeBase(config.knowledge_base)
    mcp_bridge = MCPBridge(config.mcp_servers)

    tool_registry = ToolRegistry(
        config=config,
        web_search=web_search,
        knowledge_base=knowledge_base,
        mcp_bridge=mcp_bridge,
    )

    # Zero-config `hu.ma.n` Organ Protocol auto-attach + translucent Ghost Cursor + RAM ring recorder
    ring_buffer = RollingVideoBuffer(config.ring_buffer)

    # Initialize Central Orchestrator Agent
    orchestrator = Orchestrator(
        config=config,
        store=conversation_store,
        tool_registry=tool_registry,
        knowledge_base=knowledge_base,
        ring_buffer=ring_buffer,
    )

    ghost_overlay = GhostCursorOverlay()
    ghost_bridge = GhostCursorBridge(app)
    ghost_bridge.state_changed.connect(ghost_overlay.apply_state)

    confirm_dialog = ConfirmPromptDialog()
    confirm_bridge = ConfirmPromptBridge(app)
    confirm_bridge.prompt_requested.connect(confirm_dialog.show_spec)

    human_adapter = VisionOrganAdapter(
        display_mode=display_mode,
        ring_buffer=ring_buffer,
        on_ghost_cursor=ghost_bridge.state_changed.emit,
        on_confirm_prompt=confirm_bridge.prompt_requested.emit,
    )
    orchestrator.human_adapter = human_adapter
    _adapter_thread, adapter_loop = _start_adapter_thread(human_adapter)

    def _on_confirm_decision(prompt_id: str, approved: bool) -> None:
        if adapter_loop is not None and not adapter_loop.is_closed():
            asyncio.run_coroutine_threadsafe(
                human_adapter.submit_approval_decision(prompt_id, approved),
                adapter_loop,
            )

    confirm_dialog.decision_made.connect(_on_confirm_decision)

    # Low-CPU non-interactive RAM ring recorder (auto-yields on heavy GPU / gaming load + privacy blocklist)
    ring_recorder: BackgroundRingRecorder | None = None
    if config.ring_buffer.enabled:
        def _capture_ring_frame():
            try:
                import mss
                import numpy as np

                with mss.mss() as sct:
                    if len(sct.monitors) < 2:
                        return None
                    raw = sct.grab(sct.monitors[1])
                    arr = np.asarray(raw)[:, :, :3]  # BGRA -> BGR
                    # Skip blank XWayland black frames so RAM is never polluted with empty frames
                    if arr.size == 0 or int(arr.max()) == 0:
                        return None
                    return arr
            except Exception:
                return None

        ring_recorder = BackgroundRingRecorder(
            ring_buffer=ring_buffer,
            capture_fn=_capture_ring_frame,
            window_title_fn=orchestrator.capture.get_active_window_title,
            is_fullscreen_fn=orchestrator.capture.is_exclusive_fullscreen,
        )
        ring_recorder.start()

    # Initialize System Tray
    tray_manager = SystemTrayManager()
    tray_manager.quick_chat_requested.connect(orchestrator.trigger_quick_chat)
    tray_manager.conversation_requested.connect(orchestrator.trigger_conversation)
    tray_manager.new_conversation_requested.connect(orchestrator.trigger_new_conversation)
    tray_manager.snip_requested.connect(orchestrator.trigger_ocr_selection)
    tray_manager.replay_requested.connect(orchestrator.trigger_replay_buffer)
    tray_manager.quit_requested.connect(app.quit)

    def _open_settings():
        wiz = SetupWizard(config)
        if wiz.exec():
            orchestrator.llm_worker = create_llm_worker(config.provider, parent=orchestrator)
            tray_manager.show_notification("Settings Updated", "Configuration changes have been applied.")

    tray_manager.settings_requested.connect(_open_settings)

    # 3. Setup IPC Server for receiving commands from external processes / keybinds
    ipc_server = QLocalServer(app)
    # Remove stale server socket if left from previous crash
    QLocalServer.removeServer(IPC_SERVER_NAME)
    if not ipc_server.listen(IPC_SERVER_NAME):
        print(f"[vi.si.on] Warning: Could not start IPC server: {ipc_server.errorString()}")

    def _handle_ipc_connection():
        client_socket = ipc_server.nextPendingConnection()
        if not client_socket:
            return

        def _read_data():
            cmd_bytes = client_socket.readAll().data().decode("utf-8").strip()
            if cmd_bytes == "wizard":
                _open_settings()
            elif cmd_bytes == "quick" or cmd_bytes == "show":
                orchestrator.trigger_quick_chat()
            elif cmd_bytes == "conversation":
                orchestrator.trigger_conversation()
            elif cmd_bytes == "new":
                orchestrator.trigger_new_conversation()
            elif cmd_bytes == "snip":
                orchestrator.trigger_ocr_selection()
            elif cmd_bytes == "replay":
                orchestrator.trigger_replay_buffer()
            elif cmd_bytes == "picker":
                orchestrator.show_conversation_picker()
            elif cmd_bytes == "quit":
                app.quit()

        client_socket.readyRead.connect(_read_data)

    ipc_server.newConnection.connect(_handle_ipc_connection)

    # On GNOME/Ubuntu Wayland, auto-register native desktop shortcuts once so <Alt>+1/<Alt>+3 work out-of-the-box
    if detect_display_mode() == "wayland":
        import shutil as _shutil
        import subprocess as _sp

        if _shutil.which("gsettings"):
            try:
                cur_kb = _sp.run(
                    ["gsettings", "get", "org.gnome.settings-daemon.plugins.media-keys", "custom-keybindings"],
                    capture_output=True,
                    text=True,
                    timeout=2.0,
                    check=False,
                ).stdout
                if "vision-quick" not in cur_kb:
                    from .utils.autostart import setup_gnome_shortcuts

                    setup_gnome_shortcuts()
            except Exception:
                pass

    print("=" * 60)
    print("🔮 vi.si.on is active and running in the background!")
    print("Global Hotkeys:")
    print(f"  • Quick Query:             {config.hotkeys.quick_chat}")
    print(f"  • Active Conversation:     {config.hotkeys.conversation}")
    print(f"  • New Conversation:        {config.hotkeys.new_conversation}")
    print(f"  • Region Snip (Vision):    {config.hotkeys.ocr_selection}")
    print(f"  • Replay Last 30s (RAM):   {config.hotkeys.replay_buffer}")
    print(f"  • Dismiss / Close:         {config.hotkeys.dismiss}")
    print("\nCLI Triggers:")
    print("  • uv run vi.si.on --quick")
    print("  • uv run vi.si.on --conversation")
    print("  • uv run vi.si.on --snip")
    print("  • uv run vi.si.on --replay")
    print("  • uv run vi.si.on --picker")
    print("  • uv run vi.si.on --wizard")
    print("  • uv run vi.si.on --quit")
    print("=" * 60)

    # 4. Cleanup on Application Exit: Detach from hu.ma.n & unload Ollama model from GPU/VRAM
    def _cleanup_on_quit():
        if ring_recorder is not None:
            ring_recorder.stop()
        ghost_overlay.hide()
        try:
            fut = asyncio.run_coroutine_threadsafe(human_adapter.stop_background(), adapter_loop)
            fut.result(timeout=2.0)
        except Exception:
            pass
        adapter_loop.call_soon_threadsafe(adapter_loop.stop)

        if knowledge_base:
            knowledge_base.stop_watcher()

        if config.provider.type == "ollama" and config.provider.model:
            try:
                import ollama
                client = ollama.Client(host=config.provider.ollama_host, timeout=5)
                # Setting keep_alive: 0 immediately evicts the model from VRAM/RAM
                client.generate(model=config.provider.model, keep_alive=0)
                print(f"[vi.si.on] Unloaded model '{config.provider.model}' from memory.")
            except Exception:
                pass

    app.aboutToQuit.connect(_cleanup_on_quit)

    # Open prompt immediately on startup if first launch or requested via CLI
    if args.quick or first_launch:
        QTimer.singleShot(250, orchestrator.trigger_quick_chat)
    elif args.conversation:
        QTimer.singleShot(250, orchestrator.trigger_conversation)
    elif args.picker:
        QTimer.singleShot(250, orchestrator.show_conversation_picker)

    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
