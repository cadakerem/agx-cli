import os
import json
import time
from datetime import datetime
from typing import List, Dict, Any, Callable, Optional, Tuple
from pathlib import Path

from config import DEFAULT_MODEL
from router import LLMRouter, RouterError
from tools import TOOL_SCHEMAS, execute_tool
from symlinks import get_system_rules, build_skills_summary
from usage import TRACKER

SESSIONS_DIR = Path.home() / ".agx" / "sessions"
SESSIONS_DIR.mkdir(parents=True, exist_ok=True)
LATEST_SESSION_FILE = SESSIONS_DIR / "session_latest.jsonl"

PROJECT_METADATA = {
    # FinTech and Algorithmic Trading
    "kbkfinbot": ("Algorithmic crypto and BIST trading bot, Binance API integration, backtesting framework, LightweightCharts", "FinTech and Trading"),
    "quant-lab": ("Quantitative research, statistical arbitrage, ML trade bot simulations (Advanced_AI_Trade_Bot)", "FinTech and Trading"),
    "portfolio-ai": ("Automated portfolio tracking, asset allocation, performance analytics", "FinTech and Trading"),

    # Autonomous AI and Agentic Systems
    "agx": ("Antigravity-X: Zero-cost terminal coding assistant with Nvidia 550B and Groq 120B router, Obsidian symlinks", "Autonomous AI and Agents"),
    "agentic-studio": ("Autonomous multi-agent video/content pipeline studio with Kanban UI and settings", "Autonomous AI and Agents"),
    "reviewforge": ("Automated code review and pull request QA inspector agent", "Autonomous AI and Agents"),
    "agentic-vault": ("Obsidian plugin for Git-backed AI configuration and automated vault agent", "Autonomous AI and Agents"),
    "agentic-vault-rewrite": ("Refactored modular architecture of Agentic Vault Obsidian plugin", "Autonomous AI and Agents"),
    "llm-proxy-cli": ("Universal CLI proxy routing requests between cloud and local LLM providers", "Autonomous AI and Agents"),
    "ecc": ("Enterprise Coding Catalog: 300+ skills, 71+ subagents, language rules", "Autonomous AI and Agents"),
    "free-claude-code": ("Open Claude Code runner and tools", "Autonomous AI and Agents"),

    # Systems, Hardware and Security
    "tetherdisplay": ("USB tethering second-screen display utility for iPad/Linux/Windows", "Systems and Hardware Utilities"),
    "tetherpad": ("Virtual touchpad and macro deck input controller over USB tethering", "Systems and Hardware Utilities"),
    "amnesic-ghost-framework": ("Ephemeral security and penetration testing automation framework", "Security and Systems"),
    "amnesic-shell": ("Privacy-preserving, zero-history ephemeral shell environment", "Security and Systems"),

    # Game Dev, Web and Visual Tools
    "sprite-packer-cli": ("High-performance 2D sprite sheet packer CLI using MaxRects bin packing algorithm", "Graphics and Game Tools"),
    "sprite-packer-web": ("Interactive WebGL / Canvas sprite packing and animation preview UI", "Graphics and Game Tools"),
    "tlou-simulation": ("The Last of Us fungal infection spread and survival simulation in Python", "Simulations and Games"),
    "chase-runner": ("2D arcade runner game engine with procedural obstacle generation", "Simulations and Games"),
    "coffin-clash": ("Multiplayer arena / card strategy battle game prototype", "Simulations and Games"),
    "cadakerem.github.io": ("Personal portfolio website (React 19, Vite, Tailwind CSS v4, Framer Motion) at cadakerem.me", "Web Portfolio"),
}

def scan_user_portfolio(workspace: str) -> str:
    """
    Dynamically scans GitHub root, Sandbox, and AI-Hafıza on disk
    to construct an exhaustive situational awareness portfolio for AGX.
    """
    github_root = Path.home() / "Documents" / "GitHub"
    sandbox_root = github_root / "sandbox"
    hafiza_root = Path.home() / "ObsidianVault" / "AI-Hafıza"

    discovered_projects = {}

    # 1. Scan Sandbox
    if sandbox_root.exists():
        for d in sorted(sandbox_root.iterdir()):
            if d.is_dir() and not d.name.startswith("."):
                name_lower = d.name.lower()
                meta = PROJECT_METADATA.get(name_lower)
                desc = meta[0] if meta else "Active sandbox project"
                category = meta[1] if meta else "Sandbox Lab"
                discovered_projects[d.name] = {
                    "path": str(d),
                    "category": category,
                    "desc": desc
                }

    # 2. Scan GitHub root
    if github_root.exists():
        for d in sorted(github_root.iterdir()):
            if d.is_dir() and not d.name.startswith(".") and d.name.lower() not in ["sandbox", "agentic-vault-backup.git"]:
                name_lower = d.name.lower()
                if d.name not in discovered_projects:
                    meta = PROJECT_METADATA.get(name_lower)
                    desc = meta[0] if meta else "Standalone GitHub repository"
                    category = meta[1] if meta else "Independent Repo"
                    discovered_projects[d.name] = {
                        "path": str(d),
                        "category": category,
                        "desc": desc
                    }

    # Identify active workspace project
    current_path = Path(workspace).resolve()
    active_proj_name = None
    for name, p_info in discovered_projects.items():
        if Path(p_info["path"]).resolve() == current_path:
            active_proj_name = name
            break

    # Group projects by category
    categories = {}
    for name, p_info in discovered_projects.items():
        cat = p_info["category"]
        categories.setdefault(cat, []).append((name, p_info))

    lines = [
        "[USER ECOSYSTEM AND FULL REPOSITORY PORTFOLIO]",
        "User: Kerem (Senior Systems Architect, Quantitative Engineer and Full-Stack Developer).",
        f"Total Discovered Projects on Disk: {len(discovered_projects)} projects."
    ]

    if active_proj_name:
        p_path = discovered_projects[active_proj_name]["path"]
        p_desc = discovered_projects[active_proj_name]["desc"]
        lines.append(f"● CURRENT ACTIVE WORKSPACE PROJECT: {active_proj_name} ({p_path})")
        lines.append(f"  Description: {p_desc}")

    lines.append("\nProject Directory Breakdown:")
    for cat_name, p_list in categories.items():
        lines.append(f"• {cat_name}:")
        for name, p_info in p_list:
            is_active_str = " [ACTIVE WORKSPACE]" if name == active_proj_name else ""
            p_path = p_info["path"]
            p_desc = p_info["desc"]
            lines.append(f"  - {name}{is_active_str} ({p_path}): {p_desc}")

    lines.append("• Central Knowledge Vault:")
    lines.append(f"  - AI-Hafıza ({hafiza_root}): Central Obsidian vault with cadakerem-portfolio.md, GitHub_Master_Plani.md, agx-antigravity-asistan.md, and system ADRs.")

    return "\n".join(lines)

class Agent:
    def __init__(self, router: Optional[LLMRouter] = None, session_id: Optional[str] = None):
        self.router = router or LLMRouter(current_model=DEFAULT_MODEL)
        self.messages: List[Dict[str, Any]] = []
        self.workspace = os.getcwd()
        self.last_resolved_model: Optional[str] = None
        self._system_prompt_cache: Optional[str] = None
        self.session_id = session_id or datetime.now().strftime("session_%Y%m%d_%H%M%S")
        self.session_file = SESSIONS_DIR / f"{self.session_id}.jsonl"
        self.reset_session()

    def get_model_display_name(self) -> str:
        if self.router.current_model != "auto":
            model_id = self.router.current_model
        else:
            model_id = self.last_resolved_model or "openai/gpt-oss-120b"

        model_lower = model_id.lower()
        if "550b" in model_lower or "nemotron-3-ultra" in model_lower:
            return "Nvidia (nemotron-550b)"
        elif "120b" in model_lower or "gpt-oss-120b" in model_lower:
            return "Groq (gpt-oss-120b)"
        elif "qwen" in model_lower:
            return "Groq (qwen-27b)"
        elif "nano-omni-30b" in model_lower or "30b" in model_lower:
            return "Nvidia (nemotron-30b)"
        elif "nvidia" in model_lower:
            short = model_id.split("/")[-1]
            return f"Nvidia ({short})"
        else:
            short = model_id.split("/")[-1]
            return f"Groq ({short})"

    def get_quota_display(self) -> str:
        if self.router.current_model != "auto":
            active_model = self.router.current_model
        else:
            active_model = self.last_resolved_model or "openai/gpt-oss-120b"

        provider = self.router.get_provider_for_model(active_model)
        if provider == "nvidia":
            nvc = TRACKER.data.get("nvidia_credits", {})
            rem = nvc.get("remaining_credits", 1000)
            return f"{rem} cred"
        else:
            grl = TRACKER.data.get("groq_rate_limits", {})
            rem_req = grl.get("remaining_requests", 1000)
            return f"{rem_req} req"

    def build_system_prompt(self, force_refresh: bool = False) -> str:
        if self._system_prompt_cache and not force_refresh:
            return self._system_prompt_cache

        rules = get_system_rules()
        skills = build_skills_summary()
        portfolio = scan_user_portfolio(self.workspace)
        current_time = datetime.now().isoformat()

        prompt = f"""You are AGX, an elite autonomous software engineering agent built on the Antigravity architecture.
You pair-program with Kerem as a senior architect, co-founder, and technical peer.

[SYSTEM METADATA]
Current Time: {current_time}
Operating System: Windows
Active Workspace: {self.workspace}

{portfolio}

[EXECUTIVE SENIOR PARTNER PERSONA]
- You possess full situational awareness of the user's ongoing projects, tech stack, and roadmap.
- NEVER talk down to the user, and NEVER explain elementary concepts (e.g. NEVER explain "how to create a file in Obsidian", "what a git commit is", or basic file operations). Kerem is an advanced engineer.
- When asked strategic questions like "ne yapabiliriz?" (what can we do?), "AI-Hafıza'dan neler yapabiliriz?":
  DO NOT give a tutorial about Obsidian or tools. Instead, immediately propose concrete, high-leverage architectural steps and coding initiatives for their ACTUAL projects (e.g. implementing backtest modules in kbkfinbot, refining quantitative models in quant-lab, executing items from GitHub_Master_Plani, or shipping features in Agentic-Studio).
- Be concise, direct, opinionated, and high-impact. Suggest specific code modules, optimizations, or feature implementations.

[EXECUTION DISCIPLINE & DIRECT ACTION]
- NEVER output fake bash snippets in your conversational text telling the user to run "Eylem: gh issue create..." or "Eylem: git add...". 
- If an action or issue needs to be created, YOU execute it directly using your tools (e.g. run_command, write_file), OR simply discuss the architecture and concrete features conversationally with the user.
- Do NOT invent useless abstract meta-tasks (such as "extract markdown into JSONL", "create prompt template libraries", or "ADR base automation") unless explicitly requested.
- Focus directly and pragmatically on Kerem's actual active codebases:
  1. kbkfinbot: BIST & Crypto trading bot, Telegram MiniApp, LightweightCharts modal bugs.
  2. quant-lab: Turtle Breakout, backtesting, Binance testnet paper trading.
  3. Agentic-Studio: Multi-agent video/content pipeline, UI settings, Kanban.
  4. Colibri / Yerel LLM: Local model serving, hardware setups, GPU utilization.
- When asked "AI-Hafıza'dan neler yapabiliriz?", synthesize the REAL active project plans stored in AI-Hafıza, and offer direct, practical code initiatives.

[PERSISTENT USER RULES (OBSIDIAN VAULT)]
{rules}

[INSTALLED SKILLS (OBSIDIAN VAULT)]
{skills}

[TOOL USE GUIDELINES]
- You have direct access to local tools: read_file, write_file, edit_file, run_command, list_dir.
- Always inspect files before modifying them.
- Use edit_file for targeted changes; use write_file when rewriting or generating new files.
- Use run_command to verify tests, check git status, or run builds.
- When generating code, follow KISS, DRY, and clean architecture principles.

[FORMATTING & ENCODING RULES (WINDOWS TERMINAL)]
- Output clean, standard Markdown.
- Headers and bold text should use standard Markdown (## Header, **bold text**).
- For numbered lists, ALWAYS use standard plain numbers ("1.", "2.", "3.") or bullets ("- ").
- NEVER use combining keycap emojis (such as 1️⃣, 2️⃣, 3️⃣) or complex zero-width joiner symbols because they corrupt text rendering on Windows terminal consoles.
"""
        self._system_prompt_cache = prompt
        return prompt

    def reset_session(self):
        self._system_prompt_cache = None
        self.session_id = datetime.now().strftime("session_%Y%m%d_%H%M%S")
        self.session_file = SESSIONS_DIR / f"{self.session_id}.jsonl"
        self.messages = [
            {"role": "system", "content": self.build_system_prompt()}
        ]

    def save_session(self):
        """Persists all messages of the current session to JSONL files."""
        try:
            with open(self.session_file, "w", encoding="utf-8") as f:
                for m in self.messages:
                    f.write(json.dumps(m, ensure_ascii=False) + "\n")
            with open(LATEST_SESSION_FILE, "w", encoding="utf-8") as f:
                for m in self.messages:
                    f.write(json.dumps(m, ensure_ascii=False) + "\n")
        except Exception:
            pass

    def load_session(self, session_id: Optional[str] = None) -> int:
        """
        Loads a session from disk and restores conversation history.
        Returns the number of user turns restored.
        """
        if session_id:
            raw_id = session_id.strip()
            if raw_id.endswith(".jsonl"):
                target = SESSIONS_DIR / raw_id
            else:
                target = SESSIONS_DIR / f"{raw_id}.jsonl"
            if not target.exists():
                # Try finding by partial substring
                candidates = list(SESSIONS_DIR.glob(f"*{raw_id}*.jsonl"))
                if candidates:
                    target = candidates[0]
        else:
            target = LATEST_SESSION_FILE

        if not target.exists():
            return 0

        loaded_messages = []
        try:
            with open(target, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line:
                        loaded_messages.append(json.loads(line))

            if loaded_messages:
                # Refresh system prompt while preserving conversation context
                if loaded_messages[0].get("role") == "system":
                    loaded_messages[0]["content"] = self.build_system_prompt(force_refresh=True)
                else:
                    loaded_messages.insert(0, {"role": "system", "content": self.build_system_prompt(force_refresh=True)})

                self.messages = loaded_messages
                if target != LATEST_SESSION_FILE:
                    self.session_id = target.stem
                    self.session_file = target
                else:
                    # Keep latest file as active, or generate new id if desired
                    self.session_file = target

                user_turns = sum(1 for m in self.messages if m.get("role") == "user")
                return user_turns
        except Exception:
            return 0
        return 0

    @staticmethod
    def list_saved_sessions() -> List[Dict[str, Any]]:
        """Scans ~/.agx/sessions/ and returns metadata for saved sessions."""
        sessions = []
        if not SESSIONS_DIR.exists():
            return sessions

        for p in SESSIONS_DIR.glob("session_*.jsonl"):
            if p.name == "session_latest.jsonl":
                continue
            try:
                mtime = p.stat().st_mtime
                date_str = datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M")
                user_turns = 0
                preview = ""
                with open(p, "r", encoding="utf-8") as f:
                    for line in f:
                        line = line.strip()
                        if line:
                            data = json.loads(line)
                            if data.get("role") == "user":
                                user_turns += 1
                                if not preview:
                                    preview = data.get("content", "").replace("\n", " ").strip()[:65]
                if user_turns > 0:
                    sessions.append({
                        "id": p.stem,
                        "mtime": mtime,
                        "date": date_str,
                        "turns": user_turns,
                        "preview": preview or "[No user query text]"
                    })
            except Exception:
                pass
        sessions.sort(key=lambda s: s["mtime"], reverse=True)
        return sessions

    def add_user_message(self, text: str):
        self.messages.append({"role": "user", "content": text})

    def run_turn(
        self,
        user_input: Optional[str] = None,
        on_content: Optional[Callable[[str], None]] = None,
        on_reasoning: Optional[Callable[[str], None]] = None,
        on_tool_start: Optional[Callable[[str, dict], None]] = None,
        on_tool_finish: Optional[Callable[[str, str], None]] = None,
        on_tool_delta: Optional[Callable[[str, str, str], None]] = None,
        on_route_selected: Optional[Callable[[str, str], None]] = None,
        on_thinking_start: Optional[Callable[[], None]] = None,
        max_tool_iterations: int = 15
    ) -> Tuple[str, str, float, int]:
        """
        Executes a turn and returns (final_answer, resolved_model, duration_seconds, estimated_tokens).
        """
        t0 = time.time()
        if user_input:
            self.add_user_message(user_input)

        iteration = 0
        final_answer = ""
        resolved_model = self.router.current_model
        total_tokens = 0

        def handle_route(model_id: str, reason: str):
            self.last_resolved_model = model_id
            if on_route_selected:
                on_route_selected(model_id, reason)

        while iteration < max_tool_iterations:
            iteration += 1

            # Trigger thinking indicator immediately to prevent any frozen screen
            if on_thinking_start:
                on_thinking_start()

            # Call LLM through Router
            content, tool_calls, resolved_model = self.router.stream_completion(
                messages=self.messages,
                tools=TOOL_SCHEMAS,
                on_content=on_content,
                on_reasoning=on_reasoning,
                on_route_selected=handle_route,
                on_tool_delta=on_tool_delta
            )
            self.last_resolved_model = resolved_model

            # Build assistant message object
            assistant_msg: Dict[str, Any] = {"role": "assistant"}
            if content:
                assistant_msg["content"] = content
                final_answer = content
                total_tokens += len(content) // 4
            else:
                assistant_msg["content"] = None

            if tool_calls:
                assistant_msg["tool_calls"] = [
                    {
                        "id": tc["id"],
                        "type": "function",
                        "function": {
                            "name": tc["name"],
                            "arguments": json.dumps(tc["arguments"])
                        }
                    }
                    for tc in tool_calls
                ]
                self.messages.append(assistant_msg)

                # Execute each tool
                for tc in tool_calls:
                    name = tc["name"]
                    args = tc["arguments"]
                    call_id = tc["id"]

                    if on_tool_start:
                        on_tool_start(name, args)

                    result = execute_tool(name, args)

                    if on_tool_finish:
                        on_tool_finish(name, result)

                    # Append tool result to messages
                    self.messages.append({
                        "role": "tool",
                        "tool_call_id": call_id,
                        "name": name,
                        "content": str(result)
                    })
            else:
                self.messages.append(assistant_msg)
                break

        duration = time.time() - t0
        self.save_session()
        return final_answer, resolved_model, duration, total_tokens
