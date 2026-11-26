# ⚡ AGX — Autonomous Antigravity Terminal Agent & Multi-Cloud Hub

[![Python](https://img.shields.io/badge/Python-3.10+-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Platform](https://img.shields.io/badge/Platform-Linux%20%7C%20macOS%20%7C%20Windows-blueviolet.svg)](https://github.com/cadakerem/Sandbox)
[![Groq LPU](https://img.shields.io/badge/Groq%20LPU-300%2B%20tok%2Fs-F55036?logo=groq&logoColor=white)](https://groq.com/)
[![Google Gemini](https://img.shields.io/badge/Google%20Gemini-1M%20Context%20%7C%201500%20RPD-4285F4?logo=google&logoColor=white)](https://aistudio.google.com/)
[![Nvidia NIM](https://img.shields.io/badge/Nvidia%20Cloud-Nemotron%20550B-76B900?logo=nvidia&logoColor=white)](https://build.nvidia.com/)
[![OpenRouter](https://img.shields.io/badge/OpenRouter-Free%20Community%20Tier-6366F1?logo=openrouter&logoColor=white)](https://openrouter.ai/)
[![Telegram](https://img.shields.io/badge/Telegram%20Remote-Dual--Screen-26A5E4?logo=telegram&logoColor=white)](https://telegram.org/)
[![Tests](https://img.shields.io/badge/Tests-151%20Suite%20(150%20Pass%2C%201%20Unix--Only%20Skip)-brightgreen.svg)](https://github.com/cadakerem/Sandbox)
[![License](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

> **AGX** is an elite, high-throughput autonomous CLI pair-programming agent replicating and expanding upon the **Google Antigravity (`agy`)** terminal experience with zero API cost. Engineered with a multi-cloud smart intent router (Google Gemini 1M Context, Groq 120B LPU, OpenRouter 550B Free, Nvidia NIM), Antigravity-style arrow key reasoning effort toggles (`LOW` / `MED` / `HIGH`), dynamic sub-agent research delegation, background daemon supervision, visual unified diff reviews, and a concurrent dual-screen Telegram remote bridge with Groq Whisper voice input and Microsoft Edge Neural voice synthesis.

---

## 🌟 Core Highlights

* **🧠 Multi-Cloud Smart Intent Router (Zero-Cost Optimization):**
  * **⚡ Fast Chat & Commands (Groq 120B LPU):** 250–300+ tok/s, 1,000 requests/day perpetual free tier. Instant response for conversation, shell tools, git, and quick refactors with zero latency.
  * **📚 Large Context & Codebase Exploration (Google Gemini 3.8 Flash):** **1,000,000 Token Context Window** with 1,500 requests/day free tier. Reads entire repositories, multi-file contexts, and extensive diffs without truncation or rate limits.
  * **🏗️ Deep Reasoning & System Architecture:** Tunable **Gemini 3.8 Flash High** (24,576 tokens Chain-of-Thought) and **OpenRouter Nemotron 550B MoE Free** (`nvidia/nemotron-3-ultra-550b-a55b:free`).
  * **🛡️ Credit Preservation Shield:** Conserves direct Nvidia NIM evaluation credits by defaulting heavy reasoning to free Gemini High CoT and OpenRouter 550B.
* **⚡ Native Global CLI Entrypoints (`agx` & `agy-free`):**
  * One-command universal installation on Linux, macOS, and Windows. Run `agx` from any directory in any shell.
* **🎛️ Antigravity Interactive Reasoning Effort Selector (`← / →`):**
  * In the `/model` interactive picker, navigate with `↑ / ↓` and press `← / →` (Left / Right arrow keys) on supported models (e.g. Gemini 3.8 Flash) to dynamically cycle reasoning effort:
    `[Effort: ◀ LOW ▶]` ⟷ `[Effort: ◀ MEDIUM ▶]` ⟷ `[Effort: ◀ HIGH ▶]`.
* **🛡️ Antigravity-Style Double Ctrl+C Exit Safety:**
  * Single Ctrl+C displays a clean inline toolbar notice (`press ctrl+c again to exit`), resetting typed input without ugly prompt line duplication. Pressing Ctrl+C again within 3 seconds gracefully shuts down.
* **🎙️ Neural Studio Voice Feedback (Edge TTS & Groq Whisper):**
  * Dual-screen Telegram bridge transcribes voice notes in 0.3s via Groq Whisper and synthesizes studio-grade natural voice responses via Microsoft Edge Neural (`tr-TR-AhmetNeural` & `tr-TR-EmelNeural`) with 0 LLM token cost.
* **✨ Centered Context Compaction Divider:**
  * Terminal-wide `────────────────── Conversation compacted ──────────────────` visual divider matching Antigravity 2.0 aesthetics with detailed token reduction analytics (`/compact` or automatic at 8,000+ tokens).
* **🤖 Dynamic Sub-Agent Delegation (`invoke_subagent`):**
  * Automatically matches sub-agent models to task characteristics:
    * **Large File / Codebase Audits:** Dispatches **Gemini 3.8 Flash** with 1M context to read massive file structures.
    * **Fast Regex / Web Searches:** Dispatches **Qwen 27B / Groq 120B** (300+ tok/s) for sub-second fact retrieval.
    * Keeps the parent conversation window pristine while preserving 100% credit safety.
* **📊 Unified Unicode Quota & Rate Limit Dashboard (`/usage`):**
  * Framed in an AGX signature rounded panel with colorized Unicode progress blocks (`[████████░░░░]`).
  * Real-time refresh countdowns (12h/24h daily resets, 1m TPM windows, credit tracking).
  * Dynamic provider filtering: displays only active providers with configured API keys.
* **⏱️ Background Process & Daemon Supervision (`manage_task` / `/tasks`):**
  * Spawns dev servers (`vite`, `uvicorn`, `npm run dev`), watchers, or compilers in the background.
  * Standard I/O logged to `~/.agx/tasks/<task_id>.log` with PID inspection (`/tasks`) and process tree termination (`/kill <task_id>`).
* **🔍 Visual Unified Diff Preview (Interactive Safe Mode):**
  * High-contrast Monokai syntax diffs before applying any file modifications (`+ green`, `- red`, `@@ cyan`).
  * Full human-in-the-loop protection across three modes: `smart` (default), `auto` (YOLO), and `strict`.
* **📡 Dual-Screen Concurrent Telegram Remote Bridge (`/remote`):**
  * Non-blocking daemon thread enabling simultaneous input from desktop terminal and mobile Telegram bot (`@your_agx_bot`).
  * Full live mirroring of thoughts, tool executions, and file diffs.
* **🔄 Self-Healing Autonomous Test Loop (`/test-loop`, `/tdd`):**
  * Executes test suites, intercepts stacktraces, passes logs to the agent, applies surgical fixes, and verifies resolution in an automated loop.

---

## 🏛️ Smart Router & Multi-Cloud Architecture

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
          ┌─────────────────────────┴─────────────────────────┐
          │                                                   │
          ▼                                                   ▼
┌───────────────────────────┐                       ┌─────────────────────────┐
│ Smart Intent Classifier   │                       │   Sub-Agent Delegate    │
│                           │                       │   (invoke_subagent)     │
│ 1. Large Context (>1.5k)  │ ──► Gemini 1M Context │ • File Audits: Gemini   │
│ 2. Deep Logic / CoT       │ ──► Gemini High / 550B│ • Fast Search: Qwen 27B │
│ 3. Code Synthesis         │ ──► Groq 120B LPU     │ • Read-Only Sandboxed   │
│ 4. Fast Chat & Tools      │ ──► Groq 120B LPU     │ • Zero Credit Drain     │
└──────────────┬────────────┘                       └────────────┬────────────┘
               │                                                 │
               └────────────────────┬────────────────────────────┘
                                    │
                                    ▼
       ┌─────────────────────────────────────────────────────────┐
       │                   Verified Model Backends               │
       │  • Groq LPU: gpt-oss-120b, qwen-27b (1,000 RPD)         │
       │  • Google Cloud: gemini-3.8-flash (1,500 RPD, 1M Ctx)   │
       │  • OpenRouter: nemotron-550b:free, gemma-4-31b:free     │
       │  • Nvidia NIM: nemotron-3-ultra-550b (914 Credits)      │
       └────────────────────────────┬────────────────────────────┘
                                    │
                                    ▼
       ┌─────────────────────────────────────────────────────────┐
       │                     Tool Dispatcher                     │
       │  read_file | write_file | edit_file | run_command       │
       │  manage_task | git_diff | search_files | search_web     │
       │  fetch_url | list_dir | invoke_subagent | update_steps  │
       └─────────────────────────────────────────────────────────┘
```

---

## ⚡ Verified Model Pool

| # | Model ID | Provider | Parameters | Speed & Context | Quota & Reset Window |
|---|----------|----------|------------|-----------------|----------------------|
| **1** | `auto` | Smart Router | Dynamic | Automatic Tier Selection | 0 Cost / Free Tier Shield |
| **2** | `openai/gpt-oss-120b` | Groq LPU | 120B | 250+ tok/s • Ultra-Fast | 1,000 Requests/day (Resets 24h) |
| **3** | `nvidia/nemotron-3-ultra-550b-a55b` | Nvidia NIM | 550B MoE | Heavy Architecture & Deep Logic | 1,000 Dev Credits (Shielded) |
| **4** | `qwen/qwen3.8-27b` | Groq LPU | 27B | 300+ tok/s • Instant Code | 1,000 Requests/day (Resets 24h) |
| **5** | `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning` | Nvidia NIM | 30B | Fast Chain-of-Thought | 1,000 Dev Credits Pool |
| **6** | `gemini/gemini-3.8-flash` | Google Cloud | Flash | **1M Context** • Tunable Effort | 1,500 Requests/day (Resets 24h) |
| **7** | `openrouter/nvidia/nemotron-3-ultra-550b-a55b:free`| OpenRouter | 550B MoE | Open-Source MoE Reasoning | 200 Requests/day (:free pool) |
| **8** | `openrouter/google/gemma-4-31b-it:free` | OpenRouter | 31B | Fast Instruction Following | 200 Requests/day (:free pool) |

---

## 🚀 Quick Start

### 1. Installation

AGX is engineered with zero bloat and only **3 lightweight pure-Python dependencies** (`openai`, `prompt_toolkit`, `rich`). You can install it on any platform in one command:

#### Linux & macOS (Bash)
```bash
git clone https://github.com/cadakerem/Sandbox.git
cd Sandbox/agx
./install.sh
```

#### Windows (PowerShell)
```powershell
git clone https://github.com/cadakerem/Sandbox.git
cd Sandbox/agx
.\install.ps1
```

#### Universal Pip Setup
```bash
pip install -e .
```
*(Automatically creates `agx` and `agy-free` executable commands in your PATH)*

### 2. Configure Credentials

Configure your free API keys once via environment variables or directly inside the AGX CLI:

```bash
# Save keys directly to ~/.agx/keys.json
agx -p "/key groq gsk_..."
agx -p "/key gemini AQ.Ab8..."
agx -p "/key openrouter sk-or-v1-..."
agx -p "/key nvidia nvapi-..."
```

### 3. Launching AGX

```bash
# Launch interactive REPL session anywhere
agx

# Launch targeting a specific workspace folder
agx -w /path/to/my/project

# Launch with extended reasoning effort level
agx -m gemini --effort xhigh

# Fully autonomous mode (Auto-Approve / YOLO)
agx -y

# One-shot command execution
agx -p "Audit router.py and write comprehensive tests"

# Resume previous conversation session
agx -r

# Start directly with Telegram Remote Bridge active
agx --remote

# Antigravity-Free alias
agy-free
```

---

## ⌨️ Slash Commands Reference

| Command | Shortcut | Description |
|---|---|---|
| `/help` | `/h` | Display the interactive help manual and command table |
| `/agx` | `/ag`, `/agy` | Show AGX architecture, customizations, and system overview |
| `/agx-customizations` | `/customizations` | Detailed guide to customizing AGX (rules, skills, models, hooks) |
| `/model [id]` | `/mod`, `/mo` | Open interactive model selector (`↑/↓` select, `←/→` toggle effort) |
| `/models` | `/mods` | List verified active coding models table with specs and speed metrics |
| `/remote-control` | `/remote`, `/rc` | Start/stop Telegram Remote Bridge with concurrent dual-screen sync |
| `/voice [mode]` | `/v`, `/tts` | Configure Edge Neural Voice (`ahmet`, `emel`, `auto`, `always`, `off`) |
| `/approval [mode]`| `/yolo`, `/safe`| Switch approval tier: `auto` (autonomous), `smart` (safe), `strict` (ask all) |
| `/tasks` | `/task`, `/ps` | List all active and recent background daemon tasks and PIDs |
| `/kill <id>` | | Terminate a running background task by ID (`/kill 1` or `/kill task_001`) |
| `/compact` | `/comp` | Manually compress dialogue history to reclaim 85%+ context tokens |
| `/keys` | `/apikeys` | Inspect configured API keys, masked values, and resolution source tiers |
| `/key <prov> <val>`| `/apikey` | Save an API key directly to `~/.agx/keys.json` and reload in memory |
| `/git [cmd]` | `/g` | Execute zero-token local git commands (`status`, `diff`, `log`, `commit`) |
| `/test-loop [cmd]`| `/loop`, `/tdd` | Run test suite and autonomously repair failures in a loop |
| `/usage` | `/u`, `/usa` | View quota block bars, rate limit countdowns, and TTFT/speed metrics |
| `/thought` | `/th` | Expand and inspect the reasoning steps of the last answer |
| `/thinking [on\|off]` | `/think` | Toggle live chain-of-thought streaming visibility at runtime |
| `/queue` | `/q` | View pending prompts queued while an active turn is running |
| `/clear-queue` | `/cq` | Clear all pending prompts from the prompt queue |
| `/stop` | `/cancel`, `/abort` | Cancel the active streaming/tool turn mid-flight and clear queued prompts |
| `/export [pr]` | `/exp` | Export session log to Markdown report or GitHub PR summary |
| `/skills` | `/sk` | List all dynamic agent skills (with `~/.gemini` priority over `~/.agents`) |
| `/<skill-name>` | | Direct invocation of specialized agent skills (e.g. `/code-review`) |
| `/rules` | `/ru` | Display active global operating rules loaded from `Rules.md` |
| `/sessions` | `/ses`, `/session`| List saved conversation sessions across all workspaces |
| `/resume [id]` | `/res` | Restore previous session state from JSONL storage |
| `/history` | `/hi`, `/hist` | View interactive session message log table |
| `/clear` | `/cls`, `/cl` | Clear console screen and initialize a clean conversation turn |
| `/exit` | `/quit` | Exit AGX session safely saving all state (double Ctrl+C protected) |

---

## 📡 Telegram Remote Bridge & Groq Whisper Voice Control

AGX includes a production-grade, concurrent **Telegram Remote Bridge** (`remote.py`) allowing you to code and supervise your local repository from anywhere in the world on your smartphone.

```
┌─────────────────────────────────┐                 ┌─────────────────────────────┐
│       Desktop / Terminal        │                 │    Telegram Mobile App      │
│  (CLI interactive prompt active)│ ◄─────────────► │   (Text, Voice Notes, UI)   │
└────────────────┬────────────────┘  Concurrent     └──────────────┬──────────────┘
                 │                   Dual-Screen                   │
                 ▼                                                 ▼
        ┌─────────────────────────────────────────────────────────────────┐
        │                 TelegramRemoteBridge Daemon                     │
        │  • Long-polling worker on daemon thread                         │
        │  • Groq Whisper LPU (whisper-large-v3) 0.3s Voice Transcription │
        │  • Inline Keyboard Security Approvals (APPROVE / DENY)          │
        │  • Post-turn Git Diff Summary Notifications                     │
        └─────────────────────────────────────────────────────────────────┘
```

### 1. 🎙️ Sending Voice Notes (Sesli Mesaj ile Kodlama)

You can speak naturally to AGX using Telegram voice notes (in Turkish or English):

1. Open your Telegram chat with your AGX bot (e.g. `@your_agx_bot`).
2. **Hold the microphone button**, speak your prompt (e.g., *"Tüm testleri çalıştır ve hataları düzelt"*, *"Router dosyasına yeni model ekle"*), and release.
3. AGX automatically:
   - Downloads the `.ogg`/`.opus` audio file from Telegram.
   - Transcribes it with **Groq Whisper LPU (`whisper-large-v3`)** in **~0.3 seconds**.
   - Echoes the transcription back to Telegram (`🗣️ Transkript: "..."`) and prints it on your terminal.
   - Executes the prompt immediately with autonomous tool calls, file editing, or git actions.
   - Replies to Telegram with the completed answer and a concise `git diff --stat` summary!

### 2. 🚀 Starting & Stopping Remote Control

* **From inside an active AGX session:**
  ```text
  /remote         # Start the Telegram Remote Bridge
  /remote stop    # Detach and stop the bridge at any time
  ```
* **At startup from your terminal:**
  ```bash
  agx --remote    # Or: agx -r --remote
  ```
* **Status Indicator:**
  When active, the bottom status bar renders a cyan `· [REMOTE ON]` badge.

### 3. 🔐 Security & Inline Approvals

* **Strict Whitelist:** Only Telegram chat IDs defined in `~/.agx/telegram.json` or `TELEGRAM_CHAT_ID` are processed. Unauthorized messages are immediately dropped.
* **Mobile Confirmation:** In `safe` or `strict` approval mode, high-risk bash commands and critical file overwrites pause execution and push **Inline Keyboard Buttons** (`[✔ Approve]` / `[✖ Deny]`) to your phone.

### 4. 📱 Remote Slash Commands

You can control AGX directly from Telegram chat:

| Telegram Command | Action |
|---|---|
| `/status` | View system status, active model, workspace, and loaded memory |
| `/model` | List all verified models or switch active model (`/model gemini high`, `/model 120b`) |
| `/voice` | Configure Edge Neural Voice (`/voice ahmet`, `/voice emel`, `/voice always`, `/voice off`) |
| `/thought` | Read full chain-of-thought / reasoning trace of the last turn |
| `/git` | Execute workspace git operations (`/git status`, `/git diff`) |
| `/usage` | Inspect live Groq, Gemini, OpenRouter, and Nvidia quotas |
| `/test-loop <cmd>` | Launch autonomous test and repair loop remotely (`/test-loop pytest`) |
| `/approval <mode>` | Switch security tier remotely (`/approval yolo`, `/approval safe`) |
| `/stop` | Disconnect the remote bridge session safely |

---

## 🛠️ Built-in Agent Tools

| Tool | Parameters | Description |
|---|---|---|
| `read_file` | `path`, `start_line`, `end_line` | Reads file contents with optional 1-based line pagination. |
| `write_file` | `path`, `content`, `overwrite` | Creates or overwrites a file with UTF-8 encoding. |
| `edit_file` | `path`, `target`, `replacement` | Performs exact surgical substring replacement. |
| `run_command` | `command`, `timeout`, `background` | Executes shell commands synchronously or as background daemons. |
| `manage_task` | `action`, `task_id`, `tail` | Lists, inspects logs of, or terminates background processes. |
| `git_diff` | `path`, `staged` | Inspects uncommitted workspace diffs against git HEAD. |
| `search_files`| `pattern`, `path`, `max_matches` | Fast regex scanner across files, skipping noisy directories. |
| `search_web` | `query`, `max_results` | Zero-cost DuckDuckGo search for live specs and error solutions. |
| `fetch_url` | `url`, `max_length` | Fetches web pages and extracts clean, sanitized Markdown text. |
| `invoke_subagent`| `task`, `role` | Delegates research to Gemini 1M or Qwen 27B sub-agent (0 credits). |
| `list_dir` | `path` | Lists files and subdirectories with sizes and type indicators. |
| `update_steps` | `steps` | Displays and auto-hides a live step progress checklist above the prompt. |
| `github` | `action`, `title`, `body` | Interacts with GitHub issues and PRs in the workspace via `gh`. |
| `obsidian_write` | `title`, `content`, `mode` | Writes or appends Markdown notes inside Obsidian `AI-Hafıza`. |

---

## 🧪 Test Coverage & Verification

AGX enforces strict Test-Driven Development with **151 comprehensive unit tests** (150 passed, 1 Unix/Linux-only PTY test skipped on Windows):

```bash
python -m unittest discover -s . -p "test_*.py"
```

| Test Suite | Tests | Verification Scope |
|---|---|---|
| `test_approval_modes.py` | 9 | Safe, YOLO/Auto, and Strict security modes & confirmation policies |
| `test_compact.py` | 8 | Manual & autonomous context compression without prompt corruption |
| `test_config_keys.py` | 9 | 7-tier hierarchical credential resolution & key persistence |
| `test_pacer.py` | 4 | Inline Markdown escaping, headings, dividers & syntax highlighting |
| `test_phase1_ui_fixes.py` | 12 | Live layout status, confirmation yield, cancellation, pacer & toolbar bounds |
| `test_phase2_parity_hardening.py` | 10 | `/thinking`, `update_steps`, buffered tables, `-w` workspace & SSRF/path safety |
| `test_prompt_queue.py` | 17 | Persistent framed prompt, concurrent queue, `/stop`, ripgrep & surrogates |
| `test_providers.py` | 11 | Multi-cloud endpoints, effort toggling, key normalization & dynamic filtering |
| `test_remote.py` | 13 | Telegram dual-screen bridge, Groq Whisper STT & Edge Neural Voice TTS |
| `test_resize_layout.py` | 2 | Terminal resize stability, prompt layout integrity & PTY cycle safety |
| `test_safety.py` | 12 | Unified diff previews, command interception & Antigravity double Ctrl+C |
| `test_search_files.py` | 7 | High-speed regex workspace indexing & noise filtering |
| `test_subagent.py` | 7 | Read-only sandboxing, multi-file audit routing & credit shield |
| `test_symlinks.py` | 4 | Dynamic intent-aware skill loader & `Rules.md` injection |
| `test_tasks.py` | 7 | Daemon process execution, log streaming & tree kill signals |
| `test_test_loop.py` | 3 | Autonomous test-and-repair loop cycles & failure healing |
| `test_ui_pulse.py` | 3 | Pulsing thinking dot lifecycle, tool ticker & route fallback updates |
| `test_usage.py` | 6 | Unicode block bars, rate limit countdowns & dynamic provider quotas |
| `test_web_tools.py` | 7 | Zero-cost DuckDuckGo search & clean web document extraction |

---

## 📄 License

AGX is licensed under the **MIT License**. Built for high-velocity local pair-programming.
