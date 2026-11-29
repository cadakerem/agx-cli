# AGX (`agx-cli`)

A multi-provider terminal coding agent with smart model routing, interactive diff approvals, background task management, and an optional Telegram remote bridge.

[![Python 3.10+](https://img.shields.io/badge/Python-3.10+-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Tests](https://img.shields.io/badge/Tests-151%20Passing-brightgreen.svg)](.github/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

---

## What It Does

* **Multi-Provider Intent Routing:** Routes fast chat and shell commands to **Groq**, large-context codebase reads to **Google Gemini (1M context)**, and heavy reasoning to **Gemini High CoT**, **OpenRouter**, or **Nvidia NIM** based on task complexity and available keys.
* **Interactive Terminal UI:** Built with `prompt_toolkit` and `rich` — supports `@` file autocomplete, arrow-key reasoning effort selection (`LOW` / `MED` / `HIGH`), live thinking/tool status updates, and double `Ctrl+C` exit protection.
* **Human-in-the-Loop Safety:** Three approval modes (`smart`, `auto`, `strict`) with syntax-highlighted unified diff previews before modifying files or running destructive commands.
* **Background Tasks & Subagents:** Run dev servers or watchers in the background (`/tasks`, `/kill`) and delegate read-only research to subagents without cluttering the main context.
* **Telegram Remote Bridge (`/remote`):** Control your local session from your phone with text or voice notes (transcribed via Groq Whisper, with optional Edge TTS voice replies) and approve/deny risky actions via inline buttons.

---

## Project Structure

```text
agx-cli/
├── src/agx/
│   ├── cli.py          # Entrypoint, REPL loop, prompt layout & slash commands
│   ├── agent.py        # Core agent loop, tool execution & context compaction
│   ├── router.py       # Multi-provider model routing & fallback logic
│   ├── config.py       # Provider definitions & multi-tier API key resolution
│   ├── safety.py       # Approval modes, path guards & unified diff previews
│   ├── tools.py        # Workspace file, git, shell, search & web tools
│   ├── remote.py       # Concurrent Telegram bridge, Whisper STT & Edge TTS
│   ├── subagent.py     # Read-only research subagent delegation
│   ├── tasks.py        # Background daemon process & log manager
│   ├── usage.py        # Token/quota tracking & /usage dashboard
│   ├── ui.py           # Terminal rendering, banners & interactive pickers
│   ├── pacer.py        # Markdown streaming & syntax highlighting
│   └── symlinks.py     # Dynamic skill & rules loader
├── tests/              # 151 unit tests
├── install.sh          # Linux / macOS installer
├── install.ps1         # Windows PowerShell installer
├── pyproject.toml
└── requirements.txt
```

---

## Architecture

```text
┌────────────────────────┐        ┌────────────────────────┐
│   Desktop Terminal     │        │    Telegram Bridge     │
│ (prompt_toolkit + rich)│        │  (Optional /remote)    │
└───────────┬────────────┘        └───────────┬────────────┘
            │                                 │
            └──────────────┬──────────────────┘
                           ▼
                   ┌───────────────┐
                   │   AGX Core    │
                   └───────┬───────┘
                           │
         ┌─────────────────┼─────────────────┐
         ▼                 ▼                 ▼
  ┌─────────────┐   ┌─────────────┐   ┌─────────────┐
  │ Groq / NIM  │   │   Gemini    │   │ OpenRouter  │
  │ (Fast/CoT)  │   │ (1M Context)│   │ (Fallback)  │
  └─────────────┘   └─────────────┘   └─────────────┘
```

---

## Installation

### Linux / macOS
```bash
git clone https://github.com/cadakerem/agx-cli.git
cd agx-cli
chmod +x install.sh && ./install.sh
```

### Windows (PowerShell)
```powershell
git clone https://github.com/cadakerem/agx-cli.git
cd agx-cli
.\install.ps1
```

### Pip (Editable)
```bash
pip install -e .
```

---

## Configuration & Usage

Save your API keys once (stored locally in `~/.agx/keys.json`) or pass them via environment variables (`GROQ_API_KEY`, `GEMINI_API_KEY`, `OPENROUTER_API_KEY`, `NVIDIA_API_KEY`):

```bash
agx -p "/key groq gsk_..."
agx -p "/key gemini ..."
```

Common ways to launch `agx`:

```bash
agx                                 # Interactive session in current directory
agx -w /path/to/project             # Target a specific workspace
agx -m gemini --effort high         # Pick model and reasoning effort
agx -y                              # Auto-approve mode (no prompts)
agx -p "Inspect router.py"          # One-shot prompt
agx -r                              # Resume last session
agx --remote                        # Start with Telegram bridge active
```

---

## Slash Commands

| Command | Alias | Description |
|---|---|---|
| `/help` | `/h` | Show command reference |
| `/model [id]` | `/mod` | Interactive model & effort selector (`↑/↓`, `←/→`) |
| `/models` | `/mods` | List available models |
| `/approval [mode]` | `/yolo`, `/safe` | Switch between `smart`, `auto`, and `strict` |
| `/remote` | `/rc` | Start or stop the Telegram remote bridge |
| `/voice [mode]` | `/tts` | Configure Edge TTS replies (`ahmet`, `emel`, `auto`, `off`) |
| `/usage` | `/u` | Show provider quota and rate-limit status |
| `/tasks` | `/ps` | List active and recent background tasks |
| `/kill <id>` | | Stop a running background task |
| `/compact` | `/comp` | Compress conversation history |
| `/keys` | `/apikeys` | Show configured API keys (masked) |
| `/key <prov> <val>` | | Save an API key to `~/.agx/keys.json` |
| `/git [cmd]` | `/g` | Run local git commands (`status`, `diff`, `log`) |
| `/test-loop [cmd]` | `/tdd` | Run tests and auto-fix failures in a loop |
| `/sessions` | `/ses` | List saved sessions |
| `/resume [id]` | `/res` | Resume a saved session |
| `/stop` | `/abort` | Cancel the current streaming/tool turn |
| `/exit` | `/quit` | Exit AGX (double `Ctrl+C` also exits safely) |

---

## Running Tests

```bash
pytest -v
```

## 🧑‍💻 Developer & Contributions
Developed by Kerem Barbaros Karnabat ([@cadakerem](https://github.com/cadakerem)).

> **Note on Repository Structure:** The core implementation is modularized under `src/agx/`, with unit tests in `tests/`.

Contributions, issues, and feature requests are welcome! Feel free to check the [Issues page](../../issues).

## 📜 License
This project is licensed under the [MIT License](LICENSE).
