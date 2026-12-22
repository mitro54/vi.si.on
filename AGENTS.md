# AGENTS.md - Agent-Optimized Guide to `vi.si.on`

## 1. System Overview
**vi.si.on** is an ambient, non-intrusive, transparent desktop AI overlay and the visual perception / HUD organ for `hu.ma.n`. It works 100% standalone (Ollama, LiteLLM, or `br.ai.n`) and auto-attaches to `hu.ma.n` over `$XDG_RUNTIME_DIR/human/body.sock` or `127.0.0.1:7700` when present.

- **Hard Invariant (Ephemeral Quick Queries):** `mode="quick"` (`Alt+1`) sessions MUST remain strictly in memory (`save_session()` refuses non-persistent sessions and `_init_db()` purges legacy quick rows), and `brain_client.py` calls `/v1/chat/completions` directly so quick queries never clutter Open WebUI.
- **Verification:** `uv run ruff check --select UP,F401 src tests && QT_QPA_PLATFORM=offscreen uv run pytest -v && uvx zensical build --clean --strict`

## 2. Agent Topography & Pipeline

```
[User Trigger / Hotkey (Alt+1 / Alt+2 / Alt+Shift+2)]
│
▼
┌──────────────────┐
│ Orchestrator     │ ◄── Dispatches query payload & coordinates state machine
└────────┬─────────┘
         │
         ├────────────────────────────────────────┐
         ▼                                        ▼
┌──────────────────┐                     ┌───────────────────────────┐
│ Spatial & Visual │                     │ Inference Worker          │
│ Analyzer Agent   │                     │ (Ollama / LiteLLM Bridge) │
└────────┬─────────┘                     └────────┬──────────────────┘
         │ (SpatialCoordinates,                   │ (Token Stream,
         │  ContrastScheme, ScaleFactor)          │  Tool Calls: Web/KB/MCP)
         ▼                                        ▼
┌───────────────────────────────────────────────────────────┐
│ Dynamic UI / Renderer Agent (PyQt6 Overlay Engine)        │
└───────────────────────────────────────────────────────────┘
```

---

## 3. Agent Specifications

### 3.1. Orchestrator Agent (`orchestrator.py`)
* **Role**: System state manager and event coordinator.
* **Responsibilities**:
  1. Listen for global keyboard shortcuts (`Alt+1` for quick chat, `Alt+2` for conversation/picker, `Alt+Shift+2` for fresh conversation).
  2. Spawn and focus the modal input prompt at the cursor location or screen center.
  3. Manage automatic quick-to-persistent conversation promotion if a follow-up query occurs within 60s of stream completion.
  4. Perform focus-aware monitor selection (preferring non-focused display if multi-monitor).
  5. Upon user query submission:
     - Instantly capture current screen buffer (before rendering changes).
     - Dispatch screen buffer to the **Spatial & Visual Analyzer Agent**.
     - Dispatch prompt string & context to the **Inference Worker Agent**.
  6. Coordinate auto-close countdown with hover pause, dismissal hotkeys (`Esc`), and smooth fade-out lifecycle.

### 3.2. Spatial & Visual Analyzer Agent (`spatial_finder.py`, `capture.py`)
* **Role**: Computer vision and perceptual heuristics processor.
* **Responsibilities**:
  1. **Region Detection**: Process raw screen captures (via `mss`) using edge-density convolutions (Canny + 2D Integral Images) to identify the global minimum for visual noise adhering to user-configured minimum dimensions.
  2. **Luminance Profiling**: Extract the chosen Region of Interest (ROI), compute Relative Luminance ($L$), and determine the optimal foreground/text contrast polarity.
  3. **Typography Adaptation**: Calculate baseline font sizing, line height, and max token boundaries based on the detected region dimensions.
* **Output Payload**:
  ```json
  {
    "target_rect": {"x": 1120, "y": 640, "width": 520, "height": 380},
    "theme": {
      "text_color": "#F8FAFC",
      "backing_tint": "rgba(15, 23, 42, 0.45)",
      "text_shadow": "0 1px 3px rgba(0, 0, 0, 0.9)"
    },
    "typography": {
      "base_font_size": 15,
      "min_font_size": 11,
      "line_height": 1.4
    }
  }
  ```

### 3.3. Inference Worker Agent (`ollama_client.py`, `litellm_client.py`)
* **Role**: Local/Cloud LLM execution and token streaming.
* **Responsibilities**:
  1. Connect to Ollama via local HTTP API (`localhost:11434`) or Cloud LLMs via LiteLLM.
  2. Maintain conversation context and delegate context window management to provider backend.
  3. Stream tokens asynchronously using thread-safe Qt signals to avoid UI blocking.
  4. Coordinate function/tool calling for SearXNG Web Search, ChromaDB Knowledge Base, and MCP servers.
  5. Manage cancel-tokens when queries are interrupted by the user.

### 3.4. Dynamic UI / Renderer Agent (`overlay_view.py`, `input_modal.py`, `conversation_picker.py`)
* **Role**: Frameless, transparent, hardware-accelerated desktop view.
* **Responsibilities**:
  1. Initialize with `FramelessWindowHint`, `WindowStaysOnTopHint`, and `WA_TranslucentBackground`.
  2. Reposition and resize to the bounds provided by the Spatial Analyzer, respecting user minimum dimensions.
  3. Apply dynamic CSS stylesheets for contrast and readability.
  4. Stream-render tokens with dynamic auto-scrolling and real-time font downsizing as character thresholds are crossed.
  5. Support click-through mode (`WA_TransparentForMouseEvents`) once output streaming completes if configured.

### 3.5. `hu.ma.n` Organ Protocol Adapter & Rolling Video Buffer (`human_adapter.py`, `vision/ring_buffer.py`)
* **Role**: Zero-config `hu.ma.n` attachment, RAM-only rolling screen buffer, and headless-safe RPC dispatch.
* **Responsibilities**:
  1. Work 100% standalone when no `hu.ma.n` Body is running; auto-attach over `$XDG_RUNTIME_DIR/human/body.sock` or loopback HTTP (`127.0.0.1:7700`) + bidirectional WebSocket RPC when `hu.ma.n` starts.
  2. Auto-detect `display_mode` (`wayland`, `x11`, `wsl2_wslg`, `windows`, `headless`); omit GUI-only capabilities when headless so `hu.ma.n` routes output to `vo.ic.e` / Telegram / CLI automatically.
  3. Serve live RPC calls for `vision.screenshot`, `vision.ring_buffer` ("What just happened?"), `vision.hud_overlay` (with `notify-send` fallback), `vision.confirm_prompt`, and `vision.ghost_cursor`.
  4. Auto-throttle background ring capture whenever `hu.ma.n` Homeostasis reports high GPU load (`shared_work`).
