# vi.si.on

[![CI](https://github.com/mitro54/vi.si.on/actions/workflows/ci.yml/badge.svg)](https://github.com/mitro54/vi.si.on/actions/workflows/ci.yml)
[![License: GPL-3.0](https://img.shields.io/badge/License-GPL--3.0-blue.svg)](LICENSE)

**vi.si.on** is a standalone, transparent desktop AI overlay for Linux (Ubuntu / Wayland / X11 / headless), Windows, and macOS, and the visual perception and HUD organ for [`hu.ma.n`](https://github.com/mitro54/hu.ma.n).

It runs **completely standalone** with local LLMs ([Ollama](https://ollama.com)), cloud providers ([LiteLLM](https://github.com/BerriAI/litellm)), or **`br.ai.n`** (`type = "brain"`), and attaches automatically to `hu.ma.n` over `$XDG_RUNTIME_DIR/human/body.sock` (or loopback HTTP `127.0.0.1:7700` on Windows/WSL2) with zero manual configuration.

---

## Key Features

- **Dual Interaction Modes:**
  - `Alt + 1` **Ephemeral Quick Query:** Low-latency disposable lookups kept strictly in memory (never written to `conversations.db` and never cluttering Open WebUI's sidebar).
  - `Alt + 2` **Persistent Conversation & Switcher:** Multi-turn SQLite-backed threads (`conversations.db`) with `Alt + Shift + 2` for fresh sessions.
  - `Alt + 3` **Multi-Region Visual Snipper:** Captures and stacks one or more screen regions for multimodal reasoning.
  - `Alt + 4` **Rolling Buffer Replay ("What just happened?"):** Attaches chronological keyframes from the last 30 seconds of the RAM-only video buffer directly into a quick query.
- **Clutter-Avoiding Spatial Placement & Adaptive Contrast:** Uses $O(1)$ integral images over Canny edge density to place overlays on quiet desktop regions, with W3C relative luminance contrast switching and mixed-DPI calibration.
- **RAM-Only Rolling Video Buffer (`vision.ring_buffer`):** Visual-diff deduplicated, memory-capped (default 25 MiB, zero SSD writes) screen history with automatic privacy masking and GPU-load pausing so you can ask *"What just happened?"* after a transient popup disappears.
- **Translucent Ghost Cursor & 1-Key HUD Confirmations:** Click-through cyan pointer (`vision.ghost_cursor`) showing where `h.an.ds` acts without hijacking your mouse, plus lightweight `Space`/`Esc` confirmation prompts (`vision.confirm_prompt`).
- **Automatic Headless Fallback:** Skips PyQt6 imports on headless Linux servers and omits GUI-only capabilities so `hu.ma.n` routes output cleanly to voice, Telegram, or CLI.
- **Standalone Built-In Tools:** Optional SearXNG web search, local ChromaDB RAG knowledge base, and MCP client bridge.

---

## Quick Start

### Prerequisites
- Linux (Wayland / X11 / headless), Windows, or macOS
- Python **3.11+** and [`uv`](https://docs.astral.sh/uv/)

### Install & Run
```bash
git clone https://github.com/mitro54/vi.si.on.git
cd vi.si.on
uv sync

# First-time setup wizard (models, hotkeys, Wayland GNOME shortcuts, autostart)
uv run vi.si.on --wizard

# Launch background overlay (standalone, or auto-attached to hu.ma.n when running)
uv run vi.si.on

# Register OS autostart & Ubuntu Wayland GNOME custom shortcuts
uv run vi.si.on --setup-shortcuts
```

### Hotkeys Reference

| Hotkey | CLI Trigger | Action |
| :--- | :--- | :--- |
| `Alt + 1` | `uv run vi.si.on --quick` | Ephemeral quick query (never persisted to disk or Open WebUI) |
| `Alt + 2` | `uv run vi.si.on --conversation` | Resume active persistent conversation or cycle history |
| `Alt + Shift + 2` | `uv run vi.si.on --new` | Start a new persistent conversation |
| `Alt + 3` | `uv run vi.si.on --snip` | Multi-region visual screenshot snipper |
| `Alt + 4` | `uv run vi.si.on --replay` | Attach recent RAM rolling video buffer keyframes ("What just happened?") |
| `Esc` | - | Dismiss active modal or overlay |

> **Ubuntu Wayland Note:** Run `uv run vi.si.on --setup-shortcuts` once to register native GNOME custom shortcuts via `gsettings`, and approve the Wayland ScreenCast portal once (`persist_mode=2` restore token is saved automatically).

---

## Capabilities (When Attached to `hu.ma.n`)

| Capability | Risk Tier | Description |
| :--- | :---: | :--- |
| `vision.screenshot` | `read_only` | Capture active monitor or region screenshot (Wayland/X11/Windows) |
| `vision.ring_buffer` | `read_only` | Inspect ephemeral RAM-only rolling video buffer keyframes |
| `vision.hud_overlay` | `low_impact` | Display clutter-avoiding desktop HUD notification (GUI mode only) |
| `vision.confirm_prompt` | `low_impact` | Display 1-key `Space`/`Esc` owner confirmation prompt (GUI mode only) |
| `vision.ghost_cursor` | `read_only` | Render translucent click-through automation cursor (GUI mode only) |

---

## Documentation & Verification

```bash
uv run ruff check --select UP,F401 src tests
QT_QPA_PLATFORM=offscreen uv run pytest -v
uvx zensical serve
```

- **[Overview](docs/index.md)** · **[Architecture](docs/architecture.md)** · **[SYSTEM_SPEC.md](SYSTEM_SPEC.md)**
- **For AI Coding Agents:** [`AGENTS.md`](AGENTS.md)

---

## License

Licensed under the [GNU General Public License v3.0 (GPL-3.0)](LICENSE).
