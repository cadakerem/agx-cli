# AGX (`agx-cli`)

A multi-provider terminal coding agent with smart model routing, interactive diff approvals, background task management, and an optional Telegram remote bridge.

[![Python 3.10+](https://img.shields.io/badge/Python-3.10+-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Tests](https://img.shields.io/badge/Tests-211%20Passing-brightgreen.svg)](.github/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

---

## What It Does

* **Orchestrator Mode (Planner + Executor):** Code-driven `PLAN → AWAIT_APPROVAL → EXECUTE → VERIFY` state machine with separate per-role message histories, `ToolPolicy` runtime enforcement, hash-bound plan approvals, post-command `do_not_touch` SHA-256 checks, and deterministic verification (`/plan`, `/orchestrator`). Supports **Groq**, **Google Gemini (1M context)**, **OpenRouter**, **Nvidia NIM**, **Ollama**, and **LM Studio**.
  > **Privacy note:** Setting the **Executor** role to a local backend (`ollama/...` or `lmstudio/...`) keeps normal chat, `/compact`, and subagent calls strictly local. For 100% local/offline privacy (including `/plan`), configure **both** Planner and Executor roles to use local models.
  > **`do_not_touch` boundary:** Post-command SHA-256 checks detect shell modifications to protected files and fail the step, but do **not** automatically restore modified or deleted files (use Git or backups to recover).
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
│   ├── orchestrator.py # Code-driven Planner + Executor state machine
│   ├── config.py       # Provider definitions & multi-tier API key resolution
│   ├── safety.py       # Approval modes, path guards & unified diff previews
│   ├── tools.py        # Workspace file, git, shell, search & web tools
│   ├── remote.py       # Concurrent Telegram bridge, Whisper STT & Edge TTS
│   ├── subagent.py     # Read-only research subagent delegation
│   ├── tasks.py        # Background daemon process & log manager
│   ├── usage.py        # Token/quota tracking & /usage dashboard
│   ├── ui.py           # Terminal rendering, banners & interactive pickers
│   ├── pacer.py        # Markdown streaming & syntax highlighting
│   ├── mcp_client.py   # User-level stdio MCP client & rug-pull checks
│   └── symlinks.py     # Dynamic skill & rules loader
├── tests/              # 211 unit tests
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

### Local Models (Ollama & LM Studio)

No API key is required for local OpenAI-compatible servers. Explicit prefixes (`ollama/...`, `lmstudio/...`) always take precedence over cloud heuristics:

```bash
agx -m ollama/qwen2.5-coder:7b          # Default: http://localhost:11434/v1 (OLLAMA_BASE_URL)
agx -m lmstudio/qwen2.5-coder-7b        # Default: http://localhost:1234/v1  (LMSTUDIO_BASE_URL)
agx --planner ollama/qwen2.5-coder:7b --executor lmstudio/qwen2.5-coder-7b
```

* Live models discovered from `GET /v1/models` appear automatically in `/model` and `/models` when the local server is running.
* Default local timeout is **120s** (configurable via `AGX_LOCAL_TIMEOUT`). Workspace `.env` files cannot override `OLLAMA_BASE_URL` or `LMSTUDIO_BASE_URL`.
* **Context window requirement:** Local models require a context window large enough to fit AGX's tool schemas plus conversation history (recommended **>= 16k–32k tokens**).

```bash
agx                                 # Interactive session in current directory
agx -w /path/to/project             # Target a specific workspace
agx -m gemini --effort high         # Pick model and reasoning effort
agx --planner gemini/gemini-3.8-flash-high --executor openai/gpt-oss-120b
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
| `/plan <task>` | `/pl` | Run Orchestrator Mode (`PLAN → approval → EXECUTE → VERIFY`) |
| `/orchestrator [cmd]` | `/orch` | View/configure Orchestrator Planner & Executor roles and fallbacks |
| `/thinking [on\|off]` | | Toggle live reasoning stream |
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
| `/mcp [trust\|reload]` | | Inspect, trust, or reload user-level stdio MCP servers |
| `/git [cmd]` | `/g` | Run local git commands (`status`, `diff`, `log`) |
| `/github [cmd]` | `/gh` | List/view GitHub issues and PRs via `gh` CLI |
| `/queue` | `/q` | Show pending queued prompts |
| `/clear-queue` | `/cq` | Clear pending queued prompts |
| `/test-loop [cmd]` | `/tdd` | Run tests and auto-fix failures in a loop |
| `/sessions` | `/ses` | List saved sessions |
| `/resume [id]` | `/res` | Resume a saved session |
| `/stop` | `/abort` | Cancel the current streaming/tool turn |
| `/exit` | `/quit` | Exit AGX (double `Ctrl+C` also exits safely) |

---

## MCP Servers (stdio)

AGX supports external **Model Context Protocol (MCP)** stdio servers configured strictly at user level in `~/.agx/mcp_config.json` (never loaded from workspace repositories):

```json
{
  "servers": {
    "demo": {
      "command": ["python", "-u", "/path/to/server.py"],
      "env": {},
      "tools": ["ping"],
      "auto_approve_tools": [],
      "timeout": 30
    }
  }
}
```

Run `/mcp trust` after creating or editing `~/.agx/mcp_config.json` to approve its SHA-256 hash. Use `/mcp` to inspect status and `/mcp reload` to reload. Only tools explicitly listed in `tools` are exposed (default empty to preserve free-tier token budgets).

> **Security boundary:** `do_not_touch` rules and local-only model locks do **not** sandbox external MCP server processes — an MCP server can write files or make network calls on its own. AGX never passes cloud API keys into MCP subprocess environments, never trusts `readOnlyHint` annotations, prompts even in `auto` mode unless explicitly listed in `auto_approve_tools`, and forces re-approval if a tool's description or schema hash changes.

## Running Tests

```bash
pytest -v
```

## 🤝 Developer & Contributions
Developed by Kerem Barbaros Karnabat ([@cadakerem](https://github.com/cadakerem)).

> **Note on Repository Structure:** The core implementation is modularized under `src/agx/`, with unit tests in `tests/`.

Contributions, issues, and feature requests are welcome! Feel free to check the [Issues page](../../issues).

## 📜 License
This project is licensed under the [MIT License](LICENSE).
