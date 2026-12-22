# Architecture (`vi.si.on`)

`vi.si.on` separates headless-safe perception/protocol modules from PyQt6 desktop UI components so it runs smoothly on both desktop Wayland/X11/Windows workstations and headless Linux servers:

## Core Modules (`src/desktop_ambient_ai/`)

| Path | Responsibility |
| :--- | :--- |
| `orchestrator.py` | Main state machine coordinating hotkeys (`Alt+1`, `Alt+2`, `Alt+Shift+2`, `Alt+3`, `Esc`), quick-to-persistent promotion, monitor affinity, and streaming lifecycle. |
| `config.py` | Typed `AppConfig` loader (`config.json`) covering hotkeys, provider routing (`ollama`, `litellm`, `brain`), overlay bounds, and tool settings. |
| `human_adapter.py` | Zero-config `hu.ma.n` Organ Protocol + WebSocket RPC adapter advertising `vision.screenshot`, `vision.ring_buffer`, `vision.hud_overlay`, `vision.confirm_prompt`, and `vision.ghost_cursor` (omitting GUI capabilities when headless). |
| `vision/capture.py` | Multi-monitor screen and region capture (`mss` + Wayland ScreenCast restore-token support). |
| `vision/spatial_finder.py` | $O(1)$ 2D integral image clutter-avoidance placement and W3C relative luminance contrast calculation. |
| `vision/ring_buffer.py` | Ephemeral RAM-only rolling video buffer with visual-diff deduplication, privacy masking, and GPU-load throttling. |
| `llm/` | `brain_client.py` (direct `/v1/chat/completions`, zero Open WebUI sidebar clutter), `ollama_client.py`, `litellm_client.py`, and `provider_factory.py`. |
| `storage/conversation_store.py` | SQLite WAL store for `mode="persistent"` conversations; strictly refuses to persist `mode="quick"` one-offs and purges legacy quick rows on startup. |
| `ui/` | PyQt6 frameless translucent widgets (`overlay_view.py`, `input_modal.py`, `conversation_picker.py`, `snip_overlay.py`, `ghost_cursor.py`, `setup_wizard.py`, `tray.py`). |
| `tools/` | Standalone web search (SearXNG), local ChromaDB knowledge base, and MCP bridge. |
