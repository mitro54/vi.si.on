# vi.si.on

**vi.si.on** is a standalone, transparent desktop AI overlay for Linux (Wayland / X11 / headless), Windows, and macOS, and the visual perception / HUD organ for [`hu.ma.n`](https://github.com/mitro54/hu.ma.n).

## Highlights
- **Standalone-First Design:** Works completely on its own with Ollama, LiteLLM cloud providers, or `br.ai.n` (`type = "brain"`), and auto-attaches to `hu.ma.n` over `$XDG_RUNTIME_DIR/human/body.sock` or `127.0.0.1:7700` when a Body is running.
- **Clutter-Avoiding Placement & Adaptive Contrast:** Uses $O(1)$ integral images over Canny edge density to place overlays over quiet desktop regions, with W3C luminance contrast switching and mixed-DPI calibration.
- **Strictly Ephemeral Quick Queries (`Alt+1`):** Disposable lookups stay in-memory only and never clutter local SQLite (`conversations.db`) or Open WebUI's sidebar; persistent threads (`Alt+2`) save cleanly to SQLite.
- **RAM-Only Rolling Video Buffer (`Alt+4` / `--replay` / `vision.ring_buffer`):** Visual-diff deduplicated, memory-capped (default 25 MiB, zero SSD writes) screen history with privacy masking and GPU-load throttling so you can press `Alt+4` (or click Replay in the system tray) and ask *"What just happened?"* after a transient popup disappears.
- **Translucent Ghost Cursor & HUD Confirmations:** Renders a click-through cyan pointer (`vision.ghost_cursor`) when `h.an.ds` acts in the background and 1-key confirmation overlays (`vision.confirm_prompt`).
- **Headless Server Safe:** Automatically detects headless environments, skips PyQt6 imports, and omits GUI-only capabilities so `hu.ma.n` routes output to voice, Telegram, or CLI.
