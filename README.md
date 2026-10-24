# ⚡ AGX — Autonomous Antigravity Terminal Agent & Remote Bridge

[![Python](https://img.shields.io/badge/Python-3.10+-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Groq LPU](https://img.shields.io/badge/Groq%20LPU-250%2B%20tok%2Fs-F55036?logo=groq&logoColor=white)](https://groq.com/)
[![Nvidia NIM](https://img.shields.io/badge/Nvidia%20Cloud-Nemotron%20550B-76B900?logo=nvidia&logoColor=white)](https://build.nvidia.com/)
[![Telegram](https://img.shields.io/badge/Telegram%20Remote-Dual--Screen-26A5E4?logo=telegram&logoColor=white)](https://telegram.org/)
[![Whisper](https://img.shields.io/badge/Groq%20Whisper-0.3s%20Voice-green)](https://groq.com/)
[![License](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

> **AGX** is a high-throughput, autonomous CLI pair-programming agent replicating the **Google Antigravity (`agy`)** terminal experience. Engineered with a credit-saving hybrid router (Nvidia 550B & Groq 120B), isolated sub-agent research workers (Qwen 27B), and a zero-latency, concurrent Telegram remote-control bridge with voice note transcription.

---

## 🌟 Highlights

* **🏎️ Ultra-Fast Hybrid Routing:** 
  * **Groq 120B LPU (`openai/gpt-oss-120b`):** 250+ tok/s, zero credit cost, high-IQ reasoning for general conversation, architectural planning, and light code edits.
  * **Nvidia Nemotron 550B MoE (`nvidia/nemotron-3-ultra-550b-a55b`):** Deep reasoning giant on Nvidia Cloud for complex multi-file implementations, heavy algorithms, and full-stack rewrites.
  * **Credit Shield:** Smart intent classifier detects queries requiring 550B and immediately reverts to free Groq 120B on subsequent turns, protecting scarce Nvidia credits.
* **🤖 Native Read-Only Sub-Agent Worker (`invoke_subagent`):**
  * Powered by **Qwen 27B (`qwen/qwen3.8-27b`)** on Groq LPU (300+ tok/s, 0 credits).
  * Investigates multi-file codebases, reads large log traces, and returns distilled 3-line summaries without polluting the parent agent's context or exceeding Groq's 8,000 TPM limit.
* **📡 Dual-Screen Telegram Remote Bridge (`/remote`):**
  * **True Concurrent Execution:** Desktop terminal input and mobile Telegram bot (`@your_agx_bot`) operate simultaneously via a non-blocking daemon thread.
  * **Full Live Mirroring:** Thoughts (`Thought for X.Xs`), tool execution indicators (`● Explored`, `● Edited`), and Markdown streams render on both the terminal and Telegram in real-time.
  * **🎙️ Voice Note Input (0 LLM Tokens):** Send voice memos from Telegram; transcribed in ~0.3s using Groq Whisper (`whisper-large-v3`) with zero LLM text token consumption.
  * **Thread-Safe Turn Locking:** Thread-safe interruption (`__REMOTE_ACTIVE__`) protects user input buffers (`_interrupted_input`) from cursor/prompt collisions.
* **🔎 Instant Regex Code Search (`search_files`):**
  * High-speed, in-memory regex scanner across entire workspaces, filtering `.git`, `node_modules`, and virtual environments. Returns compact file paths, line numbers, and snippets, eliminating huge file reads and reducing context token consumption by 90%.
* **🌐 Zero-Cost Web Search & Documentation Retrieval (`search_web` / `fetch_url`):**
  * **DuckDuckGo Integration:** Look up live API documentation, syntax examples, and error traces directly from the terminal or sub-agent with zero external API key requirements and zero token penalty.
  * **Sanitized Text Fetcher:** Extracts clean, readable Markdown from documentation URLs with full stripping of boilerplate scripts, styles, and headers.
* **🛡️ Configurable Approval Modes & Human-in-the-Loop Shield:**
  * **Three Permission Tiers:**
    * **`smart` (Default):** Intercepts destructive commands (`rm -rf`, `git reset --hard`, `git clean -f`, `git push --force`, `taskkill`) and sensitive file overwrites (`.env`, `package.json`, `setup.py`), prompting for user confirmation.
    * **`auto` (YOLO / Accept-All):** Fully autonomous mode (`agx -y`, `/yolo`, `/approval auto`). Executes all tools, file writes, edits, and terminal commands automatically without interruption.
    * **`strict`:** Requires manual confirmation before every single file edit and terminal command.
  * **Dual Interface Control:** Switch modes on the fly via slash commands (`/approval auto|smart|strict`, `/yolo`, `/safe`), CLI flags (`agx -y`), or remotely via Telegram (`/yolo`, `/safe`).
  * **Telegram Inline Keyboards:** Sends real-time `[✅ Onayla]` / `[❌ Reddet]` callback buttons with a 60-second timeout when in `smart` or `strict` modes.
* **🎨 Vibrant High-Contrast Antigravity Typography:**
  * High-contrast **Dracula / OneDark** palette (`#f8f8f2` body prose, `#f1fa8c` warm yellow bold, `#50fa7b` neon green code, `#8be9fd` cyan numbering, `#bd93f9` purple headers).
  * Multi-level bullet indentation and full-width terminal dividers.
* **🐙 Zero-Quota Git Integration (`/git`):**
  * Instant status tables, Monokai syntax-highlighted diffs, commit logs, and push commands executed locally without invoking LLM tokens.
* **📂 Workspace-Aware `@` File Autocomplete:**
  * Type `@` anywhere in the prompt to search workspace files with live byte sizes and optional line-range slicing (`@server.py:20-60`).
* **📊 Real-Time Telemetry & Quota Dashboard (`/usage`):**
  * Millisecond-accurate TTFT (Time-to-First-Token), throughput (tok/s), and live quota counters (`{rem_req} req · {rem_cred} cred`).

---

## 🏛️ System Architecture

```
                    ┌────────────────────────────┐
                    │      Desktop Terminal      │
                    │   (PromptToolkit + Rich)   │
                    └──────────────┬─────────────┘
                                   │
               ┌───────────────────┴───────────────────┐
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
                 ┌───────────────────────────────────┐
                 │          Tool Dispatcher          │
                 │  read_file | write_file | edit_file│
                 │     run_command | list_dir        │
                 └───────────────────────────────────┘
```

---

## 🚀 Quick Start

### 1. Prerequisites & Installation

```bash
# Clone the repository
git clone https://github.com/cadakerem/Sandbox.git
cd Sandbox/agx

# Install required dependencies
pip install openai rich prompt_toolkit requests python-dotenv
```

### 2. Environment Configuration

Create or populate `~/.agx/keys.json` or your system environment variables:

```bash
# Required for primary high-speed chat & sub-agents (Free Tier)
export GROQ_API_KEY="gsk_..."

# Required for 550B heavy coding & architecture (1000 Free Credits)
export NVIDIA_API_KEY="nvapi-..."

# Optional: Required for Telegram Remote Control Bridge
export TELEGRAM_BOT_TOKEN="1234567890:ABC..."
export TELEGRAM_CHAT_ID="5716841896"
```

### 3. Launching AGX

```bash
# Interactive REPL session
python cli.py

# One-shot command execution
python cli.py -p "Audit agx/router.py for error handling and summarize findings"

# Start directly with Telegram Remote Bridge active
python cli.py --remote
```

---

## ⌨️ Slash Commands & Hotkeys

| Command | Shortcut | Description |
|---|---|---|
| `/help` | `/h` | Display the interactive help manual and available commands |
| `/remote` | `/rc`, `/tele` | Toggle concurrent Telegram remote bridge on/off |
| `/model [id]` | `/mod`, `/mo` | Open verified model selection menu or switch model directly |
| `/git [status\|diff\|log]` | `/g` | Execute zero-token local git operations with Monokai diffs |
| `/usage` | `/u` | View session latency (TTFT), speed (tok/s), and credit quotas |
| `/thought` | `/th` | Expand and inspect the reasoning steps of the last answer |
| `/test-loop [cmd]` | `/loop`, `/tdd` | Run test suite and autonomously repair failures in a loop |
| `/approval [mode]` | `/yolo`, `/safe` | Configure permission tier (auto/yolo, smart, strict) |
| `/export [pr]` | `/exp` | Export session log to Markdown report or GitHub PR summary |
| `/skills` | `/sk` | List all dynamic agent skills (symlinked from Obsidian) |
| `/<skill-name>` | | Direct invocation of specialized agent skills (e.g. `/code-review`) |
| `/rules` | `/ru` | Display active global operating rules loaded from `Rules.md` |
| `/history` | `/hi` | View interactive session message log table |
| `/resume [id]` | `/res` | Restore previous session state from JSONL storage |
| `/clear` | `/cls` | Clear console screen and initialize a clean conversation turn |
| `/exit` | `/quit`, `/q` | Exit AGX session safely saving all state |

> **Interactive Tab-Completion:**
> * Type `/mo` and press **Enter** to instantly open the model selector.
> * Type `@` anywhere in the prompt to search and inject workspace files with line slicing (`@agent.py:10-50`).

---

## 🤖 Sub-Agent Delegation (`invoke_subagent`)

When tackling complex queries across multiple files, the parent agent delegates exploratory searches to an isolated sub-agent:

```python
# Invoked autonomously by the Agent
invoke_subagent(
    task="Inspect agx/router.py and find all references to model_override",
    role="Code Auditor"
)
```

* **Speed & Cost:** Runs on **Qwen 27B** via Groq at 300+ tok/s with **0 Nvidia credits**.
* **Sandboxed Security:** Strictly limited to `read_file`, `list_dir`, and `run_command`. Cannot modify files or trigger recursive sub-agents.
* **Context Isolation:** Reads hundreds of lines of code, extracts the exact 3 lines needed, and returns a clean Markdown report back to the parent agent.

---

## 📡 Telegram Remote Bridge (`/remote`)

Step away from your desk while your coding agent continues working.

1. In your terminal, type `/remote` or run with `--remote`.
2. Open Telegram and message your bot (`@your_agx_bot`):
   * Send a voice note: *"Testleri çalıştırıp sonucu bana söyler misin?"*
   * Send a prompt: *"TetherPad projesinde websocket portunu 8080 olarak ayarla"*
3. Both your terminal and your phone stay 100% synchronized in real-time.

---

## 🧪 Verification & Testing

AGX includes a comprehensive unit test suite with mock providers for deterministic, zero-cost CI/CD testing:

```bash
# Run Sub-Agent tests (permissions, model_override, credit protection)
python -m unittest test_subagent.py

# Run Remote Bridge tests (Telegram, voice transcription, turn locking)
python -m unittest test_remote.py
```

```
Ran 15 tests in 1.706s
OK
```

---

## 📂 Project Structure

```
agx/
├── agent.py         # Autonomous agent turn-loop, persistence & system prompt
├── cli.py           # Interactive REPL, prompt_toolkit loop & slash command runner
├── config.py        # Verified coding models, API keys & environment paths
├── pacer.py         # Dracula/OneDark real-time Markdown streamer & typography
├── remote.py        # Concurrent Telegram bridge & Groq Whisper voice integration
├── router.py        # Smart intent classifier, credit shield & model fallback engine
├── safety.py        # Human-in-the-loop safety classifier & approval dispatcher
├── subagent.py      # Qwen 27B read-only sub-agent delegation worker
├── symlinks.py      # NTFS junction manager for Obsidian rules & skills
├── tools.py         # Local tool implementations & function schemas
├── ui.py            # Rich terminal panels, autocomplete & live indicators
├── usage.py         # Session metrics tracker (TTFT, tok/s, credit usage)
├── test_approval_modes.py # Unit tests for approval modes (auto/yolo, smart, strict)
├── test_remote.py   # Unit tests for Telegram remote bridge & concurrency
├── test_safety.py   # Unit tests for safety interception & inline approvals
├── test_search_files.py # Unit tests for workspace regex code search
├── test_subagent.py # Unit tests for subagent isolation & safety
├── test_test_loop.py # Unit tests for autonomous test-and-repair loop
└── test_web_tools.py # Unit tests for web search and url fetcher tools
```

---

## 📜 License

Distributed under the MIT License. Built with ❤️ for advanced agentic pair-programming.
