# ⚡ AGX — Autonomous Antigravity Terminal Agent & Remote Bridge

[![Python](https://img.shields.io/badge/Python-3.10+-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Groq LPU](https://img.shields.io/badge/Groq%20LPU-250%2B%20tok%2Fs-F55036?logo=groq&logoColor=white)](https://groq.com/)
[![Nvidia NIM](https://img.shields.io/badge/Nvidia%20Cloud-Nemotron%20550B-76B900?logo=nvidia&logoColor=white)](https://build.nvidia.com/)
[![Telegram](https://img.shields.io/badge/Telegram%20Remote-Dual--Screen-26A5E4?logo=telegram&logoColor=white)](https://telegram.org/)
[![Whisper](https://img.shields.io/badge/Groq%20Whisper-0.3s%20Voice-green)](https://groq.com/)
[![Tests](https://img.shields.io/badge/Tests-74%2F74%20Passing-brightgreen.svg)](https://github.com/cadakerem/Sandbox)
[![License](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

> **AGX** is an elite, high-throughput autonomous CLI pair-programming agent replicating and expanding upon the **Google Antigravity (`agy`)** terminal experience. Engineered with a credit-saving hybrid router (Nvidia 550B & Groq 120B), isolated sub-agent research workers (Qwen 27B), background process management, human-in-the-loop visual diff previews, and a concurrent dual-screen Telegram remote-control bridge with voice note transcription.

---

## 🌟 Core Highlights

* **🏎️ Ultra-Fast Hybrid Routing:** 
  * **Groq 120B LPU (`openai/gpt-oss-120b`):** 250+ tok/s, zero credit cost, high-IQ reasoning for conversation, architectural planning, and rapid code refactors.
  * **Nvidia Nemotron 550B MoE (`nvidia/nemotron-3-ultra-550b-a55b`):** Deep reasoning giant on Nvidia Cloud for complex multi-file implementations, heavy algorithms, and full-stack rewrites.
  * **Credit Shield:** Smart intent classifier detects queries requiring 550B and immediately reverts to free Groq 120B on subsequent turns, strictly protecting scarce Nvidia credits.
* **⏱️ Background Process & Daemon Management (`manage_task` / `/tasks`):**
  * Run dev servers (`npm run dev`, `uvicorn`, `vite`), file watchers, or long builds asynchronously in the background (`run_command(background=True)`).
  * Independent process supervision with stdout/stderr piped to `~/.agx/tasks/<task_id>.log`.
  * Dedicated inspection commands: `/tasks` (or `/task`, `/ps`) to inspect active PIDs and durations, and `/kill <task_id>` to cleanly terminate process trees across Windows and Unix.
* **🔍 Visual Unified Diff Preview (`accept-edits` UX):**
  * Before applying any file modification in `strict` or `smart` mode, AGX renders a colorized Monokai unified diff (`+ green` additions, `- red` deletions, `@@ cyan` hunk headers) in an interactive review panel.
  * Mirrored remotely on Telegram: approvals feature syntax-highlighted Markdown `diff` snippets above Inline Keyboard decision buttons.
* **🗜️ Intelligent Context Compaction (`/compact` & Auto-Compaction):**
  * **Manual Compaction (`/compact`, `/comp`):** Compresses extensive conversation history into a structured `<CONTEXT_SUMMARY>` block via Groq LPU, reclaiming **85%–95% of context tokens**.
  * **Autonomous Background Compaction:** Automatically triggers when context exceeds 8,000 tokens or 24 messages, ensuring uninterrupted long-running agent workflows without hitting TPM rate limits.
* **🔑 Universal Multi-Tier Credential Resolution (`/keys` & `/key`):**
  * Seamless credential resolution across 7 hierarchical tiers:
    1. `os.environ` *(Highest priority)*
    2. Active Workspace `.env`
    3. AGX Repository `.env`
    4. Global User Config `~/.agx/keys.json`
    5. Global User `.env` (`~/.agx/.env`)
    6. System `llm-proxy-cli` keys (`%LOCALAPPDATA%` on Windows, `~/.config` on Unix/macOS)
    7. `~/.agx/telegram.json` *(Telegram fallback)*
  * View credential status via `/keys` and persist new tokens immediately with `/key <provider> <value>`.
* **🐧 Cross-Platform Dynamic Shell Execution:**
  * Auto-detects runtime OS: uses `powershell -NoProfile -NonInteractive -Command` on Windows, and `$SHELL -c` / `/bin/bash -c` on Linux and macOS.
  * Dynamically populates host operating system and shell metadata in the agent's core system prompt.
* **🤖 Native Read-Only Sub-Agent Worker (`invoke_subagent`):**
  * Powered by **Qwen 27B (`qwen/qwen3.8-27b`)** on Groq LPU (300+ tok/s, **0 credits**).
  * Investigates multi-file codebases, audits error logs, and returns distilled Markdown summaries without polluting the parent context.
* **📡 Dual-Screen Telegram Remote Bridge (`/remote`):**
  * **True Concurrent Execution:** Desktop terminal input and mobile Telegram bot (`@your_agx_bot`) operate simultaneously via a non-blocking daemon thread.
  * **Full Live Mirroring:** Thoughts (`Thought for X.Xs`), tool execution indicators (`● Explored`, `● Edited`), and Markdown streams render on both terminal and Telegram in real-time.
  * **🎙️ Voice Note Input (0 LLM Tokens):** Send voice memos from Telegram; transcribed in ~0.3s using Groq Whisper (`whisper-large-v3`) with zero LLM text token consumption.
  * **Thread-Safe Turn Locking:** Thread-safe interruption (`__REMOTE_ACTIVE__`) protects user input buffers (`_interrupted_input`) from prompt collisions.
* **🛡️ Configurable Approval Modes & Human-in-the-Loop Shield:**
  * **Three Permission Tiers:**
    * **`smart` (Default):** Prompts only on destructive commands (`rm -rf`, `git reset --hard`, `taskkill`) and critical file overwrites.
    * **`auto` (YOLO / Accept-All):** Fully autonomous mode (`agx -y`, `/yolo`, `/approval auto`). Executes all tools, file writes, edits, and terminal commands automatically.
    * **`strict`:** Requires manual confirmation before every file edit and command execution.
  * **Interactive Arrow-Key Selector:** Select approval modes and AI models directly with Up/Down arrow keys and Enter.
* **🔄 Self-Healing Autonomous Test Loop (`/test-loop`, `/tdd`):**
  * Executes test commands (`pytest`, `npm test`, `unittest`), captures traceback failures, passes failure logs to the agent, applies surgical fixes, and verifies tests in an automated repair cycle.
* **🔎 Instant Regex Code Search (`search_files`) & Git Diff (`git_diff`):**
  * High-speed, in-memory regex scanner across entire workspaces, filtering noisy directories (`.git`, `node_modules`, `.venv`).
  * Dedicated `git_diff` tool allows the agent to inspect its own uncommitted modifications before concluding a turn.
* **🌐 Zero-Cost Web Search & Documentation Retrieval (`search_web` / `fetch_url`):**
  * Search live DuckDuckGo results and fetch stripped, clean Markdown documentation without external API keys or token penalties.

---

## 🏛️ System Architecture

```
                    ┌────────────────────────────┐
                    │      Desktop Terminal      │
                    │   (PromptToolkit + Rich)   │
                    └──────────────┬─────────────┘
                                   │
                ┌──────────────────┴───────────────────┐
                │                                       │
                ▼                                       ▼
     ┌──────────────────────┐               ┌──────────────────────┐
     │  Interactive Prompt  │               │   Telegram Bridge    │
     │  (@ Autocomplete)    │               │   (Groq Whisper)     │
     └──────────┬───────────┘               └──────────┬───────────┘
                │                                       │
                └───────────────────┬───────────────────┘
                                    │
                          [turn_lock Concurrency]
                                    │
                                    ▼
                    ┌───────────────────────────────┐
                    │       AGX Agent Core          │
                    │  (System Prompt + AI-Hafıza)  │
                    │  (Intelligent Auto-Compact)   │
                    └───────────────┬───────────────┘
                                    │
                ┌───────────────────┴───────────────────┐
                │                                       │
                ▼                                       ▼
   ┌─────────────────────────┐             ┌─────────────────────────┐
   │   Smart Intent Router   │             │   Sub-Agent Delegate    │
   │                         │             │   (invoke_subagent)     │
   │  • Groq 120B (Free LPU) │             │  • Qwen 27B (300+ t/s)  │
   │  • Nvidia 550B (Cloud)  │             │  • Read-Only Sandboxed  │
   │  • Automatic Revert     │             │  • Context Preserving   │
   └────────────┬────────────┘             └────────────┬────────────┘
                │                                       │
                └───────────────────┬───────────────────┘
                                    │
                                    ▼
       ┌─────────────────────────────────────────────────────────┐
       │                     Tool Dispatcher                     │
       │  read_file | write_file | edit_file | run_command       │
       │  manage_task | git_diff | search_files | search_web     │
       │  fetch_url | list_dir | invoke_subagent                 │
       └────────────────────────────┬────────────────────────────┘
                                    │
                                    ▼
       ┌─────────────────────────────────────────────────────────┐
       │             Human-in-the-Loop Safety Shield             │
       │  • Visual Unified Diff Preview (Monokai Syntax Box)     │
       │  • Destructive Command Interceptor (rm -rf, git reset)  │
       │  • Three Approval Modes: Safe (smart), YOLO, Strict     │
       └─────────────────────────────────────────────────────────┘
```

---

## 🚀 Quick Start

### 1. Prerequisites & Installation

AGX is built to be ultra-lean with only **3 lightweight pure-Python dependencies**:

```bash
# Clone the repository
git clone https://github.com/cadakerem/Sandbox.git
cd Sandbox/agx

# Install core dependencies
pip install -r requirements.txt
```

*(Dependencies: `openai>=1.0.0`, `prompt_toolkit>=3.0.0`, `rich>=13.0.0`)*

### 2. Environment Configuration

AGX automatically resolves your API keys from environment variables, workspace `.env`, `~/.agx/keys.json`, or existing `llm-proxy-cli` installations:

```bash
# Required: High-speed reasoning, fast chat, compaction & sub-agents (Free Tier)
export GROQ_API_KEY="gsk_..."

# Required: 550B deep reasoning, heavy coding & architecture (1000 Free Credits)
export NVIDIA_API_KEY="nvapi-..."

# Optional: Required for Telegram Remote Control Bridge
export TELEGRAM_BOT_TOKEN="1234567890:ABC..."
export TELEGRAM_CHAT_ID="5716841896"
```

You can also set or inspect keys directly from the AGX CLI:
```bash
python cli.py -p /keys
python cli.py -p "/key groq gsk_..."
```

### 3. Launching AGX

```bash
# Interactive REPL session
python cli.py

# Launch targeting a specific workspace folder
python cli.py -w /path/to/my/project

# Fully autonomous mode (Auto-Approve / YOLO)
python cli.py -y

# One-shot command execution
python cli.py -p "Audit router.py and write comprehensive test cases"

# Start directly with Telegram Remote Bridge active
python cli.py --remote
```

---

## ⌨️ Slash Commands Reference

| Command | Shortcut | Description |
|---|---|---|
| `/help` | `/h` | Display the interactive help manual and command table |
| `/remote` | `/rc`, `/tele` | Toggle concurrent Telegram remote bridge on/off |
| `/model [id]` | `/mod`, `/mo` | Open interactive arrow-key model selector or switch model directly |
| `/models` | `/mods` | List verified coding models table with specs and speed metrics |
| `/approval [mode]`| `/yolo`, `/safe`| Switch approval tier: `auto` (autonomous), `smart` (safe), `strict` (ask all) |
| `/tasks` | `/task`, `/ps` | List all active and recent background daemon tasks and PIDs |
| `/kill <id>` | | Terminate a running background task by ID (`/kill task_001` or `/kill 1`) |
| `/compact` | `/comp` | Manually compress dialogue history to reclaim 85%+ context tokens |
| `/keys` | `/apikeys` | Inspect configured API keys, masked values, and resolution source tiers |
| `/key <prov> <val>`| `/apikey` | Save an API key directly to `~/.agx/keys.json` and reload in memory |
| `/git [cmd]` | `/g` | Execute zero-token local git commands (`status`, `diff`, `log`, `commit`) |
| `/test-loop [cmd]`| `/loop`, `/tdd` | Run test suite and autonomously repair failures in a loop |
| `/usage` | `/u`, `/usa` | View session latency (TTFT), speed (tok/s), and credit quotas |
| `/thought` | `/th` | Expand and inspect the reasoning steps of the last answer |
| `/export [pr]` | `/exp` | Export session log to Markdown report or GitHub PR summary |
| `/skills` | `/sk` | List all dynamic agent skills (symlinked from Obsidian AI-Brain) |
| `/<skill-name>` | | Direct invocation of specialized agent skills (e.g. `/code-review`) |
| `/rules` | `/ru` | Display active global operating rules loaded from `Rules.md` |
| `/history` | `/hi`, `/hist` | View interactive session message log table |
| `/resume [id]` | `/res` | Restore previous session state from JSONL storage |
| `/clear` | `/cls`, `/cl` | Clear console screen and initialize a clean conversation turn |
| `/exit` | `/quit`, `/q` | Exit AGX session safely saving all state |

> **Interactive Prompt Controls:**
> * Type `@` anywhere in the prompt to search workspace files with byte sizes and line ranges (`@agent.py:10-50`).
> * Press **Up / Down Arrow Keys** and **Enter** in `/model` and `/approval` menus for seamless navigation.
> * View your active approval mode (`Safe`, `Auto-Approve`, `Strict`) pinned to the far left of the bottom toolbar.

---

## 🛠️ Built-in Agent Tools

AGX comes equipped with a comprehensive native toolset:

| Tool | Parameters | Description |
|---|---|---|
| `read_file` | `path`, `start_line`, `end_line` | Reads file contents with optional 1-based pagination. |
| `write_file` | `path`, `content`, `overwrite` | Creates or overwrites a file with UTF-8 encoding. |
| `edit_file` | `path`, `target`, `replacement` | Performs exact surgical substring replacement. |
| `run_command` | `command`, `timeout`, `background` | Executes shell commands synchronously or as background daemons. |
| `manage_task` | `action`, `task_id`, `tail` | Lists, inspects logs of, or terminates background processes. |
| `git_diff` | `path`, `staged` | Inspects uncommitted workspace diffs against git HEAD. |
| `search_files`| `pattern`, `path`, `max_matches` | Fast regex scanner across files, skipping noisy folders. |
| `search_web` | `query`, `max_results` | Zero-cost DuckDuckGo search for live specs and error solutions. |
| `fetch_url` | `url`, `max_length` | Fetches web pages and extracts clean, sanitized Markdown text. |
| `invoke_subagent`| `task`, `role` | Delegates research to an isolated Qwen 27B sub-agent (0 credits). |
| `list_dir` | `path` | Lists files and subdirectories with sizes and type indicators. |

---

## 🤖 Sub-Agent Delegation (`invoke_subagent`)

When tackling large inquiries across numerous files, the agent delegates exploratory searches to an isolated sub-agent:

```python
# Invoked autonomously by the Agent
invoke_subagent(
    task="Search the repository for all usages of load_api_keys and list caller functions",
    role="Code Auditor"
)
```

* **Speed & Zero Cost:** Powered by **Qwen 27B** via Groq at 300+ tok/s with **0 Nvidia credits**.
* **Sandboxed Permissions:** Strictly limited to `read_file`, `list_dir`, and `run_command`. Cannot modify files or trigger recursive sub-agents.
* **Context Isolation:** Reads hundreds of lines of code, extracts the exact findings, and returns a concise Markdown report back to the parent agent.

---

## ⏱️ Background Process Management (`manage_task`)

When running development servers or continuous watchers, AGX doesn't lock your console:

```python
# Launch background server
run_command(command="npm run dev", background=True)
# -> Returns: [BACKGROUND TASK STARTED] Task ID: task_001, Log: ~/.agx/tasks/task_001.log

# Inspect active status and recent output
manage_task(action="status", task_id="task_001")

# Cleanly stop process tree
manage_task(action="kill", task_id="task_001")
```

---

## 📡 Telegram Remote Bridge (`/remote`)

Step away from your desk while your coding agent continues working:

1. In your terminal, type `/remote` or run `agx --remote`.
2. Open Telegram and message your bot:
   * **Voice Note:** *"Testleri çalıştırıp sonucu bana söyler misin?"*
   * **Text Prompt:** *"TetherDisplay projesinde portu 8080 olarak güncelle"*
   * **Inspection:** `/status`, `/usage`, `/thought`, `/tasks`, `/git status`
   * **Approvals:** Visual diff preview with inline `[✅ Approve]` / `[❌ Reject]` buttons.
3. Both your terminal and your phone stay 100% synchronized in real-time.

---

## 🧪 Comprehensive Verification & Test Suite

AGX includes **74 unit tests** with 100% pass rate, covering every subsystem with mock providers for deterministic, zero-token CI testing:

```bash
# Run the complete test suite
python -m unittest discover -p "test_*.py"
```

```
..........................................................................
----------------------------------------------------------------------
Ran 74 tests in 16.918s

OK
```

| Test Suite | Tests | Component Covered |
|---|:---:|---|
| `test_approval_modes.py` | 9 | Approval modes (`smart`, `auto`/`yolo`, `strict`) & toolbar integration |
| `test_compact.py` | 7 | Dialogue compaction, threshold auto-trigger & Groq summary synthesis |
| `test_config_keys.py` | 9 | Multi-tier key resolution, alias normalization & cross-platform shell |
| `test_remote.py` | 9 | Concurrent Telegram daemon, voice transcription & turn locking |
| `test_safety.py` | 11 | Destructive command interception, HITL prompts & visual diff preview |
| `test_search_files.py` | 7 | Regex workspace search, noise filtering & sub-agent integration |
| `test_subagent.py` | 6 | Sub-agent permission sandboxing, model override & credit protection |
| `test_tasks.py` | 7 | Background task spawning, process tree termination & `git_diff` |
| `test_test_loop.py` | 3 | Autonomous test-and-repair loop with self-healing iterations |
| `test_web_tools.py` | 6 | DuckDuckGo search parsing & HTML content sanitation |

---

## 📂 Project Structure

```
agx/
├── agent.py               # Autonomous agent turn-loop, persistence & system prompt
├── cli.py                 # Interactive REPL, prompt_toolkit loop & slash command runner
├── config.py              # Multi-tier key resolution, models & directory paths
├── pacer.py               # Dracula/OneDark real-time Markdown streamer & typography
├── remote.py              # Concurrent Telegram bridge & Groq Whisper voice integration
├── requirements.txt       # Minimal pure-Python dependencies (openai, prompt_toolkit, rich)
├── router.py              # Smart intent classifier, credit shield & model fallback engine
├── safety.py              # Visual unified diff preview, safety classifier & approval dispatcher
├── subagent.py            # Qwen 27B read-only sub-agent delegation worker
├── symlinks.py            # NTFS junction manager for Obsidian rules & skills
├── tasks.py               # Background daemon process manager & task supervisor
├── tools.py               # Local tool implementations & function schemas
├── ui.py                  # Rich terminal panels, arrow-key selector & live indicators
├── usage.py               # Session metrics tracker (TTFT, tok/s, credit usage)
├── test_approval_modes.py # Tests for approval modes (auto/yolo, smart, strict)
├── test_compact.py        # Tests for manual and automatic context compaction
├── test_config_keys.py    # Tests for multi-tier key resolution & cross-platform shell
├── test_remote.py         # Tests for Telegram remote bridge & concurrency
├── test_safety.py         # Tests for safety interception & visual diff preview
├── test_search_files.py   # Tests for workspace regex code search
├── test_subagent.py       # Tests for subagent isolation & safety
├── test_tasks.py          # Tests for background daemon tasks & git_diff
├── test_test_loop.py      # Tests for autonomous test-and-repair loop
└── test_web_tools.py      # Tests for web search and url fetcher tools
```

---

## 📜 License

Distributed under the MIT License. Built with ❤️ for advanced autonomous pair-programming.
