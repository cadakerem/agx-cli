# AGX — Antigravity Terminal Agent (Nvidia NIM & Groq Router)

> Autonomous, zero-cost CLI coding agent replicating Google Antigravity (`agy`) terminal experience, powered by 550B Nvidia NIM & Groq models with local tool calling and symlinked Obsidian skills.

---

## ⚡ Overview

When your Gemini 3.1 Pro or cloud quota runs out, running large coding models (32B–70B) locally on an 8 GB VRAM GPU (like RTX 3060 Ti) causes severe PCIe/system RAM bottlenecks (dropping inference to 2–3 tokens/second). 

**AGX** solves this completely:
1. **Antigravity CLI (`agy`) Look & Feel:** Interactive REPL, Rich streaming markdown, syntax highlighting, separate collapsible thinking/reasoning panels, and slash commands.
2. **Elite Verified Models (No "Tırt" Models):**
   - **Primary Heavy Coding:** `nvidia/nemotron-3-ultra-550b-a55b` (550B MoE giant running on Nvidia Cloud, full OpenAI function calling, proven O(N) algorithmic coding).
   - **Fast High-Throughput Fallback:** `groq:llama-3.3-70b-versatile` (300+ tok/s).
3. **Autonomous Local Tools:**
   - `read_file`: Line range pagination and inspection.
   - `write_file`: UTF-8 safe file creation/rewrite.
   - `edit_file`: Precise substring replacement.
   - `run_command`: Subprocess PowerShell command execution.
   - `list_dir`: Directory exploration.
4. **Symlinked Obsidian Ecosystem:**
   - `skills/` linked to `~/ObsidianVault/AI-Agent-System/skills` via NTFS junction.
   - `rules/` linked to `~/ObsidianVault/AI-Brain` via NTFS junction.
   - Rules and skills update in real-time without syncing or manual copies.

---

## 🚀 Usage

### 1. Launch Interactive Session (like `agy`)
From any directory or terminal:
```bash
agx
```
or
```bash
agy-free
```

### 2. Print / One-Shot Mode (like `agy -p`)
```bash
agx -p "Refactor src/utils.py to use generator expressions"
```

### 3. Switch Models On The Fly
```bash
agx -m "groq:llama-3.3-70b-versatile"
```

---

## ⌨️ Slash Commands

| Command | Action |
|---|---|
| `/help` | Display available commands |
| `/models` | View verified coding models and live status |
| `/model <id>` | Switch active model on the fly |
| `/skills` | Inspect all symlinked Obsidian agent skills |
| `/rules` | View active rules from `Rules.md` |
| `/clear` | Clear terminal and reset session |
| `/exit` or `/quit` | Exit session |

---

## 🛠️ Architecture

```
[User Terminal: agx]
        │
        ├── UI Engine (Rich + PromptToolkit)
        │       ├── Antigravity Banner & Status
        │       ├── Thinking/Reasoning Stream Panel
        │       └── Streaming Markdown Output
        │
        ├── Agent Orchestrator
        │       ├── Context & History Manager
        │       ├── Dynamic System Prompt (Rules.md + Skills)
        │       └── Multi-Turn Tool Execution Loop
        │
        ├── Router Engine
        │       ├── Primary: Nvidia NIM (Nemotron-3 Ultra 550B)
        │       └── Fallback: Groq (Llama 3.3 70B / Qwen 2.5 Coder 32B)
        │
        └── Local Tool Dispatcher
                └── read_file | write_file | edit_file | run_command | list_dir
```

---

## 📜 License
MIT License.
