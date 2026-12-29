import os
import sys
import time
import re
import shutil
import subprocess
import shlex
import threading
from pathlib import Path
from typing import Optional, Callable, List, Tuple, Dict, Any
from rich.console import Console
from rich.markup import escape as rich_escape
from rich.panel import Panel
from rich.table import Table
from rich.markdown import Markdown
from rich.text import Text
from rich.syntax import Syntax
from rich.box import ROUNDED
from rich.live import Live
from prompt_toolkit import PromptSession
from prompt_toolkit.history import FileHistory
from prompt_toolkit.auto_suggest import AutoSuggestFromHistory
from prompt_toolkit.completion import Completer, Completion
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.formatted_text import HTML
from prompt_toolkit.styles import Style
from prompt_toolkit.filters import to_filter
from prompt_toolkit.layout.containers import Window

from agx.config import HISTORY_FILE, VERIFIED_CODING_MODELS
from agx.symlinks import load_skills, get_system_rules
from agx.usage import TRACKER
from agx.pacer import MarkdownStreamer

# Ensure UTF-8 on Windows Console and enable Virtual Terminal Processing
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')
if hasattr(sys.stderr, 'reconfigure'):
    sys.stderr.reconfigure(encoding='utf-8')

def enable_windows_vt():
    """Initializes and enables native Virtual Terminal Processing on Windows console."""
    if sys.platform != "win32":
        return
    try:
        os.system("")
    except Exception:
        pass
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        kernel32.GetStdHandle.restype = ctypes.c_void_p
        for std_id in (-11, -12):  # STD_OUTPUT_HANDLE, STD_ERROR_HANDLE
            h = kernel32.GetStdHandle(std_id)
            if h and h != -1:
                mode = ctypes.c_ulong()
                if kernel32.GetConsoleMode(ctypes.c_void_p(h), ctypes.byref(mode)):
                    kernel32.SetConsoleMode(ctypes.c_void_p(h), mode.value | 0x0004 | 0x0008)

        kernel32.CreateFileW.restype = ctypes.c_void_p
        GENERIC_READ = 0x80000000
        GENERIC_WRITE = 0x40000000
        FILE_SHARE_READ = 1
        FILE_SHARE_WRITE = 2
        OPEN_EXISTING = 3
        h_conout = kernel32.CreateFileW("CONOUT$", GENERIC_READ | GENERIC_WRITE, FILE_SHARE_READ | FILE_SHARE_WRITE, None, OPEN_EXISTING, 0, None)
        if h_conout and h_conout != -1 and h_conout != 0xFFFFFFFFFFFFFFFF:
            mode = ctypes.c_ulong()
            if kernel32.GetConsoleMode(ctypes.c_void_p(h_conout), ctypes.byref(mode)):
                kernel32.SetConsoleMode(ctypes.c_void_p(h_conout), mode.value | 0x0004 | 0x0008)
            kernel32.CloseHandle(ctypes.c_void_p(h_conout))
    except Exception:
        pass

enable_windows_vt()

def sanitize_surrogates(text: Any) -> str:
    """Sanitizes text by replacing any lone surrogate code points that crash UTF-8 encoding."""
    if not isinstance(text, str):
        return "" if text is None else str(text)
    return text.encode("utf-8", "replace").decode("utf-8")

console = Console(color_system="auto")

SLASH_COMMAND_DEFS = {
    "/help": "Show commands and help table",
    "/agx": "Show AGX architecture, customizations, and system guide",
    "/agx-customizations": "Guide to customizing AGX (rules, skills, models)",
    "/usage": "View live Groq & Nvidia API quota and limits",
    "/model": "Switch or inspect active model (/model <id>)",
    "/models": "List verified elite coding models table",
    "/orchestrator": "Configure Planner & Executor models (/orchestrator [planner|executor|fallback])",
    "/plan": "Run read-only Planner -> Approve -> Executor -> Verify workflow (/plan <task>)",
    "/thought": "View full reasoning / chain-of-thought of the latest response",
    "/thinking": "Toggle or set live thinking stream (/thinking [on|off])",
    "/test-loop": "Run test command and autonomously repair failures in a loop (/test-loop <cmd>)",
    "/export": "Export session to Markdown report or PR template (/export, /export pr)",
    "/compact": "Compress and summarize prior dialogue to reclaim 80%+ context tokens (/compact, /comp)",
    "/keys": "Inspect configured API keys and credential resolution sources",
    "/key": "Save or update API key to ~/.agx/keys.json (/key <provider> <key>)",
    "/mcp": "Inspect, trust, or reload user-level stdio MCP servers (/mcp [trust|reload])",
    "/tasks": "List and inspect running daemon and background processes (/tasks, /task)",
    "/kill": "Terminate a running background process by task ID (/kill <task_id>)",
    "/approval": "Configure approval mode (/approval auto|smart|strict, /yolo, /safe)",
    "/queue": "View queued prompts waiting to execute (/queue, /q)",
    "/clear-queue": "Clear all pending prompts from the queue (/clear-queue, /cq)",
    "/stop": "Cancel current turn and clear prompt queue (/stop, /cancel)",
    "/cancel": "Cancel current turn and clear prompt queue (/cancel, /abort)",
    "/github": "Interact with GitHub issues and PRs (/github list|prs|view)",
    "/git": "Execute Git commands directly in workspace (/git status, diff, commit, log)",
    "/remote-control": "Start on-demand Telegram Remote Control bridge (/remote)",
    "/skills": "List all symlinked Obsidian agent skills",
    "/rules": "View active persistent rules from Obsidian AI-Brain",
    "/sessions": "List saved conversation sessions",
    "/resume": "Resume previous session conversation",
    "/history": "View recent exchanges in current session",
    "/clear": "Clear screen and start a fresh session",
    "/exit": "Exit AGX session",
    "/quit": "Exit AGX session",
}
SLASH_COMMANDS = list(SLASH_COMMAND_DEFS.keys())

SLASH_ALIASES = {
    "/ag": "/agx",
    "/agy": "/agx",
    "/agy-customizations": "/agx-customizations",
    "/customizations": "/agx-customizations",
    "/mo": "/model",
    "/mod": "/model",
    "/mods": "/models",
    "/orch": "/orchestrator",
    "/pl": "/plan",
    "/th": "/thought",
    "/think": "/thinking",
    "/q": "/queue",
    "/cq": "/clear-queue",
    "/gh": "/github",
    "/loop": "/test-loop",
    "/tdd": "/test-loop",
    "/usa": "/usage",
    "/us": "/usage",
    "/sk": "/skills",
    "/skill": "/skills",
    "/ru": "/rules",
    "/rule": "/rules",
    "/ses": "/sessions",
    "/session": "/sessions",
    "/res": "/resume",
    "/exp": "/export",
    "/comp": "/compact",
    "/apikey": "/key",
    "/apikeys": "/keys",
    "/task": "/tasks",
    "/ps": "/tasks",
    "/approvals": "/approval",
    "/permission": "/approval",
    "/perm": "/approval",
    "/yolo": "/approval auto",
    "/safe": "/approval smart",
    "/g": "/git",
    "/remote": "/remote-control",
    "/rc": "/remote-control",
    "/hi": "/history",
    "/hist": "/history",
    "/cl": "/clear",
    "/cls": "/clear",
    "/ex": "/exit",
    "/qu": "/exit",
    "/he": "/help",
    "/h": "/help",
}

AVAILABLE_MODELS = [
    {
        "num": "1",
        "id": "orchestrator",
        "name": "orchestrator (Planner + Executor)",
        "provider": "ORCHESTRATOR",
        "params": "Dual Role",
        "desc": "Dual-model workflow: Planner explores & plans (read-only), Executor codes & verifies"
    },
    {
        "num": "2",
        "id": "openai/gpt-oss-120b",
        "name": "Groq LPU (gpt-oss-120b)",
        "provider": "GROQ",
        "params": "120B",
        "desc": "Ultra-Fast LPU (250+ tok/s) • Heavy Reasoning & Coding, Deep Logic"
    },
    {
        "num": "3",
        "id": "nvidia/nemotron-3-ultra-550b-a55b",
        "name": "Nvidia NIM (nemotron-550b)",
        "provider": "NVIDIA",
        "params": "550B",
        "desc": "Heavy Reasoning & Architecture, Deep Thinking (Nvidia Cloud)"
    },
    {
        "num": "4",
        "id": "qwen/qwen3.8-27b",
        "name": "Groq LPU (qwen-27b)",
        "provider": "GROQ",
        "params": "27B",
        "desc": "Instant (300+ tok/s) • Code Synthesis & Direct Refactoring"
    },
    {
        "num": "5",
        "id": "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning",
        "name": "Nvidia NIM (nemotron-30b)",
        "provider": "NVIDIA",
        "params": "30B",
        "desc": "Very Fast • Chain-of-Thought & Lightweight Logic"
    },
    {
        "num": "6",
        "id": "gemini/gemini-3.8-flash",
        "name": "Google Gemini 3.8 Flash",
        "provider": "GEMINI",
        "params": "Flash",
        "desc": "Google AI Studio Free Tier (1,500 RPD) • 1M Context Window",
        "supports_effort": True,
        "efforts": ["low", "medium", "high"],
        "default_effort": "high"
    },
    {
        "num": "7",
        "id": "openrouter/nvidia/nemotron-3-ultra-550b-a55b:free",
        "name": "OpenRouter Nemotron 550B (:free)",
        "provider": "OPENROUTER",
        "params": "550B MoE",
        "desc": "OpenRouter Free Community Tier • Heavy 550B Reasoning"
    },
    {
        "num": "8",
        "id": "openrouter/nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free",
        "name": "OpenRouter Nemotron 30B (:free)",
        "provider": "OPENROUTER",
        "params": "30B",
        "desc": "OpenRouter Free Community Tier • Fast Chain-of-Thought Reasoning"
    },
    {
        "num": "9",
        "id": "mistral/codestral-latest",
        "name": "Mistral Codestral",
        "provider": "MISTRAL",
        "params": "22B",
        "desc": "Fill-In-The-Middle & Specialized Code Architecture"
    },
    {
        "num": "12",
        "id": "ollama/qwen2.5-coder:7b",
        "name": "Ollama Local (qwen2.5-coder:7b)",
        "provider": "OLLAMA",
        "params": "7B",
        "desc": "100% Offline Local Inference (Requires Ollama on localhost:11434)"
    },
    {
        "num": "13",
        "id": "lmstudio/local-model",
        "name": "LM Studio Local Model",
        "provider": "LMSTUDIO",
        "params": "Local",
        "desc": "100% Offline Local Inference (Requires LM Studio on localhost:1234)"
    }
]

def get_active_available_models(discover_local: bool = False) -> List[Dict[str, Any]]:
    """Returns only models whose providers have an active, configured API key (and optionally live local models)."""
    from agx.config import load_api_keys, discover_local_models
    keys = load_api_keys()

    active_models = []
    seen_ids = set()
    idx = 1
    for m in AVAILABLE_MODELS:
        p = m.get("provider", "").upper()
        is_active = False
        if p in ("ORCHESTRATOR", "HYBRID"):
            is_active = True
        elif p == "GROQ" and keys.get("GROQ_API_KEY"):
            is_active = True
        elif p == "NVIDIA" and keys.get("NVIDIA_API_KEY"):
            is_active = True
        elif p == "GEMINI" and keys.get("GEMINI_API_KEY"):
            is_active = True
        elif p == "OPENROUTER" and keys.get("OPENROUTER_API_KEY"):
            is_active = True
        elif p == "MISTRAL" and keys.get("MISTRAL_API_KEY"):
            is_active = True
        elif p == "OLLAMA" and keys.get("OLLAMA_BASE_URL"):
            is_active = True
        elif p == "LMSTUDIO" and keys.get("LMSTUDIO_BASE_URL"):
            is_active = True

        if is_active:
            m_copy = dict(m)
            m_copy["num"] = str(idx)
            active_models.append(m_copy)
            seen_ids.add(m_copy["id"])
            idx += 1

    if discover_local:
        for prov_key, prov_label in (("ollama", "OLLAMA"), ("lmstudio", "LMSTUDIO")):
            for local_id in discover_local_models(prov_key, timeout=0.8):
                if local_id in seen_ids:
                    continue
                short_name = local_id.split("/", 1)[-1]
                active_models.append({
                    "num": str(idx),
                    "id": local_id,
                    "name": f"{prov_label.title()} Local ({short_name})",
                    "provider": prov_label,
                    "params": "Local",
                    "desc": f"Discovered live from {prov_key} server",
                })
                seen_ids.add(local_id)
                idx += 1

    return active_models

def _matches_model_query(m: Dict[str, Any], num_str: str, query: str) -> bool:
    q = query.strip()
    if not q:
        return True
    if q.isdigit():
        return num_str == q
    q_lower = q.lower()
    return m["id"].lower().startswith(q_lower) or q_lower in m["name"].lower()


class AGXCompleter(Completer):
    """
    Unified Completer for AGX:
    1. Slash Commands & Skills: triggers when line starts with '/'
    2. Model Picker: triggers after '/model ' or '/mo '
    3. Workspace File Picker: triggers anywhere in prompt when typing '@'
    """
    def __init__(self, workspace: Optional[str] = None):
        super().__init__()
        self.workspace = workspace or os.getcwd()
        self._skills_cache = None
        self._files_cache: Optional[List[Tuple[str, int]]] = None
        self._files_cache_time: float = 0

    def get_skills(self):
        if self._skills_cache is None:
            try:
                self._skills_cache = load_skills()
            except Exception:
                self._skills_cache = []
        return self._skills_cache

    def get_workspace_files(self, max_files: int = 500) -> List[Tuple[str, int]]:
        now = time.time()
        if self._files_cache is not None and (now - self._files_cache_time) < 4.0:
            return self._files_cache

        ignored = {
            ".git", "node_modules", "__pycache__", ".venv", "venv", ".agx",
            ".gemini", "dist", "build", ".next", ".cache", ".idea", ".vscode"
        }
        results: List[Tuple[str, int]] = []
        ws = Path(self.workspace)
        if not ws.exists():
            return results

        try:
            for root, dirs, files in os.walk(str(ws)):
                dirs[:] = [d for d in dirs if d not in ignored and not d.startswith(".")]
                rel_dir = os.path.relpath(root, str(ws))
                for f in files:
                    if f.startswith("."):
                        continue
                    rel_p = f if rel_dir == "." else os.path.join(rel_dir, f).replace("\\", "/")
                    full_p = os.path.join(root, f)
                    try:
                        sz = os.path.getsize(full_p)
                    except Exception:
                        sz = 0
                    results.append((rel_p, sz))
                    if len(results) >= max_files:
                        break
                if len(results) >= max_files:
                    break
        except Exception:
            pass

        self._files_cache = results
        self._files_cache_time = now
        return results

    @staticmethod
    def _format_size(sz: int) -> str:
        if sz < 1024:
            return f"{sz} B"
        elif sz < 1024 * 1024:
            return f"{sz / 1024:.1f} KB"
        else:
            return f"{sz / (1024 * 1024):.1f} MB"

    def get_completions(self, document, complete_event):
        text = document.text_before_cursor

        # 1. Slash commands & skills
        if text.startswith("/"):
            # Model completion when typing /model or /mo
            if text.lower().startswith("/model ") or text.lower().startswith("/mo "):
                if "\n" in text:
                    return
                parts = text.split(maxsplit=1)
                arg = parts[1] if len(parts) > 1 else ""
                for m in get_active_available_models(discover_local=True):
                    if _matches_model_query(m, m["num"], arg):
                        yield Completion(m["id"], start_position=-len(arg), display=f"[{m['num']}] {m['id']}", display_meta=m["desc"])
                return

            # Orchestrator role/model completion when typing /orchestrator or /orch
            if text.lower().startswith("/orchestrator ") or text.lower().startswith("/orch "):
                if "\n" in text:
                    return
                tokens = text.split(" ")
                trailing_space = text.endswith(" ")
                # tokens[0] is /orchestrator or /orch
                if len(tokens) == 2:
                    sub_prefix = tokens[1].lower()
                    orch_subs = [
                        ("on", "Enable Orchestrator Mode"),
                        ("planner", "Select or set the read-only Planner model"),
                        ("executor", "Select or set the coding Executor model"),
                        ("fallback", "Configure fallback models for planner/executor"),
                    ]
                    for sub_name, sub_desc in orch_subs:
                        if sub_name.startswith(sub_prefix):
                            yield Completion(sub_name, start_position=-len(tokens[1]), display=sub_name, display_meta=sub_desc)
                    return

                sub_cmd = tokens[1].lower()
                if sub_cmd in ("planner", "executor") and len(tokens) == 3:
                    arg = tokens[2]
                    role_models = [m for m in get_active_available_models(discover_local=True) if m["id"] != "orchestrator"]
                    for idx, m in enumerate(role_models, 1):
                        num_str = str(idx)
                        if _matches_model_query(m, num_str, arg):
                            yield Completion(m["id"], start_position=-len(arg), display=f"[{num_str}] {m['id']}", display_meta=m["desc"])
                    return

                if sub_cmd == "fallback":
                    if len(tokens) == 3:
                        role_prefix = tokens[2].lower()
                        for r_name, r_desc in (
                            ("planner", "Set fallback chain for Planner"),
                            ("executor", "Set fallback chain for Executor"),
                        ):
                            if r_name.startswith(role_prefix):
                                yield Completion(r_name, start_position=-len(tokens[2]), display=r_name, display_meta=r_desc)
                        return
                    if len(tokens) >= 4 and tokens[2].lower() in ("planner", "executor"):
                        raw_list = "" if (len(tokens) == 4 and trailing_space and tokens[3] == "") else tokens[3]
                        cur_tok = raw_list.rsplit(",", 1)[-1]
                        if "none".startswith(cur_tok.lower()):
                            yield Completion("none", start_position=-len(cur_tok), display="none", display_meta="Clear all fallback models")
                        role_models = [m for m in get_active_available_models(discover_local=True) if m["id"] != "orchestrator"]
                        for idx, m in enumerate(role_models, 1):
                            num_str = str(idx)
                            if _matches_model_query(m, num_str, cur_tok):
                                yield Completion(m["id"], start_position=-len(cur_tok), display=f"[{num_str}] {m['id']}", display_meta=m["desc"])
                        return
                return

            if " " not in text and "\n" not in text:
                typed = text.lower()
                for cmd, desc in SLASH_COMMAND_DEFS.items():
                    if cmd.startswith(typed):
                        yield Completion(cmd, start_position=-len(text), display=cmd, display_meta=desc)

                for s in self.get_skills():
                    skill_cmd = f"/{s['name']}"
                    if skill_cmd.startswith(typed) and skill_cmd not in SLASH_COMMAND_DEFS:
                        desc = s.get("description", "Agent Skill")
                        if len(desc) > 60:
                            desc = desc[:57] + "..."
                        yield Completion(skill_cmd, start_position=-len(text), display=skill_cmd, display_meta=f"Skill • {desc}")
            return

        # 2. File picker completion with '@' only at token start (avoids false triggers on emails)
        at_match = re.search(r'(?:^|[\s\(\[\{])(@[^\s]*)$', text)
        if at_match:
            token = at_match.group(1)
            prefix = token[1:].lower()
            files = self.get_workspace_files()
            for rel_path, sz in files:
                rel_lower = rel_path.lower()
                if not prefix or prefix in rel_lower:
                    meta = f"File • {self._format_size(sz)}"
                    yield Completion(
                        f"@{rel_path}",
                        start_position=-len(token),
                        display=f"@{rel_path}",
                        display_meta=meta
                    )

SlashCompleter = AGXCompleter  # Backwards compatibility alias

def print_agx_customizations(agent):
    skills = load_skills()
    table = Table(title="[bold cyan]Antigravity-X (AGX) Customization & System Guide[/bold cyan]", box=ROUNDED, border_style="cyan")
    table.add_column("Component", style="bold yellow", width=18)
    table.add_column("Location / Source", style="white", width=42)
    table.add_column("Description", style="dim")

    mode_str = "orchestrator (Planner + Executor)" if agent.router.current_model in ("orchestrator", "auto") else f"manual ({agent.router.current_model})"
    table.add_row("Active Model", mode_str, f"{agent.get_model_display_name()} • {agent.get_quota_display()}")
    table.add_row("System Rules", "Obsidian AI-Brain/Rules.md", "Dynamic symlinks to system rules")
    table.add_row("Agent Skills", f"{len(skills)} Loaded Skills", "Obsidian & Antigravity native skills")
    table.add_row("Central Memory", "Obsidian AI-Hafıza/agx-antigravity-asistan.md", "Architectural decisions & project roadmap")
    table.add_row("Session Logs", "~/.agx/sessions/ (JSONL)", "Full conversation history & session resume")
    console.print(table)
    console.print("[dim]Customization Tips:[/dim] [cyan]/orchestrator[/cyan] to configure roles • [cyan]/plan <task>[/cyan] • [cyan]/model[/cyan] • [cyan]/skills[/cyan]\n")
    console.print("[dim]Privacy: Free cloud tiers (Groq, Gemini, OpenRouter) may log prompts under provider terms; pin Ollama for 100% offline privacy.[/dim]\n")


def print_plan_panel(plan: Any):
    """Renders an approved-pending ExecutionPlan with hash, steps, do-not-touch, and verify commands."""
    lines: List[str] = [
        f"[bold white]Goal:[/bold white] {rich_escape(str(plan.goal))}",
        f"[bold white]Summary:[/bold white] {rich_escape(str(plan.summary))}",
        f"[bold white]Plan Hash:[/bold white] [cyan]{rich_escape(str(plan.plan_hash))}[/cyan]",
        "",
        "[bold yellow]Steps:[/bold yellow]",
    ]
    for s in plan.steps:
        files_str = f" [dim]({rich_escape(', '.join(s.files))})[/dim]" if s.files else ""
        lines.append(f"  {s.id}. [bold]{rich_escape(s.title)}[/bold]{files_str}")
        if getattr(s, "instructions", ""):
            for inst_line in str(s.instructions).strip().splitlines():
                lines.append(f"     [white]{rich_escape(inst_line)}[/white]")
        if s.acceptance:
            lines.append(f"     [dim]Acceptance: {rich_escape(s.acceptance)}[/dim]")

    if plan.do_not_touch:
        lines.append("")
        lines.append("[bold red]Do Not Touch:[/bold red]")
        for d in plan.do_not_touch:
            lines.append(f"  - {rich_escape(str(d))}")

    lines.append("")
    if plan.verify_commands:
        lines.append("[bold green]Verify Commands (executed after approval):[/bold green]")
        for c in plan.verify_commands:
            lines.append(f"  $ {rich_escape(str(c))}")
    else:
        lines.append("[dim yellow]Verify Commands: none (result will be marked UNVERIFIED)[/dim yellow]")

    console.print(Panel(
        "\n".join(lines),
        title="[bold cyan]📋 Orchestrator Execution Plan[/bold cyan]",
        border_style="cyan",
        box=ROUNDED,
    ))
    console.print()

def print_banner(active_model: str, workspace: str):
    skills = load_skills()
    console.print(f"[bold cyan]▲ AGX (Antigravity-X)[/bold cyan] [dim]• {len(skills)} skills • AI-Brain active • Type /help[/dim]\n")

def print_conversation_compacted(old_tokens: int = 0, new_tokens: int = 0, pct: float = 0.0):
    """
    Renders an Antigravity-style centered full-width divider:
    ────────────────────────────────────── Conversation compacted ───────────────────────────────────────
    """
    cols = console.width
    safe_cols = max(20, cols)
    title = " Conversation compacted "
    total_dashes = max(4, safe_cols - len(title))
    left_dashes = total_dashes // 2
    right_dashes = total_dashes - left_dashes

    left_line = "─" * left_dashes
    right_line = "─" * right_dashes

    console.print()
    console.print(f"[dim]{left_line}[/dim][dim white]{title}[/dim white][dim]{right_line}[/dim]")
    if old_tokens and new_tokens and pct > 0:
        console.print(f"[dim]● Context compacted: {old_tokens:,} → {new_tokens:,} tokens ({pct:.0f}% reduction)[/dim]")
    console.print()

def print_help():
    table = Table(title="[bold cyan]Antigravity-X Slash Commands[/bold cyan]", box=ROUNDED, border_style="cyan")
    table.add_column("Command", style="bold yellow", width=22)
    table.add_column("Aliases", style="dim", width=14)
    table.add_column("Description", style="white")

    table.add_row("/help", "/h", "Show this help table")
    table.add_row("/agx, /agx-customizations", "/ag, /agy", "Show AGX architecture & customization guide")
    table.add_row("/usage", "/usa, /us", "View live Groq & Nvidia API quota and limits")
    table.add_row("/models", "/mods", "List verified elite coding models table")
    table.add_row("/model <id>", "/mo, /mod", "Switch active model (e.g. /model orchestrator, /model 550b)")
    table.add_row("/orchestrator", "/orch", "Configure Planner & Executor models interactively")
    table.add_row("/plan <task>", "/pl", "Run read-only Planner -> Approve -> Executor -> Verify workflow")
    table.add_row("/thought", "/th", "View reasoning / chain-of-thought trace of last turn")
    table.add_row("/thinking [on|off]", "/think", "Toggle live streaming of model thinking")
    table.add_row("/compact", "/comp", "Compact conversation history to reclaim context tokens")
    table.add_row("/test-loop [cmd]", "/loop, /tdd", "Run tests and autonomously repair failures in a loop")
    table.add_row("/approval [mode]", "/yolo, /safe", "Configure approval mode (auto, smart, strict)")
    table.add_row("/keys, /key <p> <v>", "/apikeys", "Inspect or save provider API keys")
    table.add_row("/mcp [trust|reload]", "", "Inspect, trust, or reload user-level stdio MCP servers")
    table.add_row("/tasks, /kill <id>", "/task, /ps", "List or terminate background tasks")
    table.add_row("/export [pr]", "/exp", "Export session to Markdown report or PR template")
    table.add_row("/queue", "/q", "View pending background prompt queue")
    table.add_row("/clear-queue", "/cq", "Clear all queued prompts")
    table.add_row("/stop, /cancel", "/abort", "Cancel current turn and clear prompt queue")
    table.add_row("/github [cmd]", "/gh", "Interact with GitHub issues & PRs (/gh list, prs, view)")
    table.add_row("/git [cmd]", "/g", "Direct Git integration (/git status, diff, commit, log)")
    table.add_row("/remote-control", "/remote, /rc", "Start on-demand Telegram Remote Control bridge")
    table.add_row("/skills", "/sk", "List all symlinked Obsidian agent skills")
    table.add_row("/rules", "/ru", "View active persistent rules from Obsidian AI-Brain")
    table.add_row("/sessions", "/ses", "List saved conversation sessions")
    table.add_row("/resume [id]", "/res", "Resume previous session (or start with agx --resume)")
    table.add_row("/history", "/hi", "View recent exchanges in current session")
    table.add_row("/clear", "/cls", "Clear terminal screen and start fresh session")
    table.add_row("/exit, /quit", "/ex", "Exit AGX session")
    console.print(table)

def print_sessions(agent):
    sessions = agent.list_saved_sessions()
    if not sessions:
        console.print("[dim]No saved sessions found in ~/.agx/sessions/.[/dim]")
        return

    table = Table(title="[bold cyan]Saved AGX Sessions (Persistence)[/bold cyan]", box=ROUNDED, border_style="cyan")
    table.add_column("Session ID", style="bold yellow")
    table.add_column("Last Modified", style="magenta")
    table.add_column("Turns", justify="right", style="green")
    table.add_column("First Query Preview", style="white")

    for s in sessions[:10]:
        is_current = (s["id"] == agent.session_id)
        id_str = f"● {s['id']}" if is_current else s["id"]
        table.add_row(
            id_str,
            s["date"],
            str(s["turns"]),
            s["preview"]
        )
    console.print(table)
    console.print("[dim]Tip: Use '/resume <session_id>' to switch, or start agx with 'agx --resume' / 'agx -r'.[/dim]")

def print_history(agent, max_turns: int = 5):
    user_turns = [m for m in agent.messages if m.get("role") in ["user", "assistant"]]
    if not user_turns:
        console.print("[dim]No conversation history in current session.[/dim]")
        return

    table = Table(title=f"[bold green]Current Session History ({agent.session_id})[/bold green]", box=ROUNDED, border_style="green")
    table.add_column("Role", width=12, style="bold")
    table.add_column("Message Preview", style="white")

    for m in user_turns[-(max_turns * 2):]:
        role = m.get("role", "")
        role_styled = "[cyan]User[/cyan]" if role == "user" else "[magenta]Assistant[/magenta]"
        raw_content = m.get("display_query") or m.get("content") or ""
        first_lines = " ".join([l.strip() for l in raw_content.splitlines() if l.strip()])[:90]
        table.add_row(role_styled, first_lines or "[tool call / execution]")
    console.print(table)

def print_thought(agent):
    reasoning = getattr(agent, "last_reasoning", "").strip()
    if not reasoning:
        console.print("[dim]No reasoning trace recorded for the latest response (model answered directly without chain-of-thought).[/dim]\n")
        return

    model_name = agent.get_model_display_name()
    char_count = len(reasoning)
    est_tokens = max(1, char_count // 4)

    panel = Panel(
        Markdown(reasoning),
        title=f"[bold #6272a4]🧠 Chain-of-Thought / Reasoning Trace[/bold #6272a4] [dim]({model_name} • ~{est_tokens} tokens)[/dim]",
        title_align="left",
        border_style="#6272a4",
        box=ROUNDED,
        padding=(1, 2)
    )
    console.print(panel)
    console.print()

def print_export(agent, mode: str = "md"):
    try:
        out_path, content = agent.export_session(mode=mode)
        size_kb = len(content.encode("utf-8")) / 1024
        mode_title = "GitHub PR Description" if mode.lower() == "pr" else "Technical Markdown Report"

        table = Table(title=f"[bold cyan]📄 Session Exported ({mode_title})[/bold cyan]", box=ROUNDED, border_style="cyan")
        table.add_column("Property", style="bold yellow", width=18)
        table.add_column("Value", style="white")

        table.add_row("Export Path", f"[link=file:///{out_path.as_posix()}]{out_path.as_posix()}[/link]")
        table.add_row("File Size", f"{size_kb:.1f} KB")
        table.add_row("Session ID", agent.session_id)
        table.add_row("Mode", mode.upper())

        console.print(table)
        console.print(f"[dim]Tip: You can open the file directly in Obsidian or VS Code: [cyan]{out_path.name}[/cyan][/dim]\n")
    except Exception as e:
        console.print(f"[bold red]Failed to export session:[/bold red] {e}\n")

def run_git_command(workspace: str, arg_str: str):
    # Check git presence and work-tree status
    try:
        check = subprocess.run(["git", "-C", workspace, "rev-parse", "--is-inside-work-tree"], capture_output=True, text=True)
        if check.returncode != 0:
            console.print(f"[yellow]Current workspace is not a Git repository:[/yellow] [dim]{workspace}[/dim]\n")
            return
    except Exception as e:
        console.print(f"[bold red]Git is not available in PATH:[/bold red] {e}\n")
        return

    raw_args = arg_str.strip()
    if not raw_args:
        raw_args = "status"

    try:
        args = shlex.split(raw_args, posix=False)
    except Exception:
        args = raw_args.split()

    subcmd = args[0].lower() if args else "status"

    if subcmd in ["status", "st"]:
        res = subprocess.run(["git", "-C", workspace, "status", "--short", "--branch"], capture_output=True, text=True, encoding="utf-8", errors="replace")
        lines = res.stdout.strip().splitlines()
        if not lines or (len(lines) == 1 and not lines[0].startswith("##")):
            console.print("[green]✔ Working tree clean (nothing to commit)[/green]\n")
            return

        branch_title = lines[0].replace("##", "").strip() if lines and lines[0].startswith("##") else "status"
        file_lines = lines[1:] if lines and lines[0].startswith("##") else lines

        if not file_lines:
            console.print(f"[green]✔ Branch {branch_title}: Working tree clean (nothing to commit)[/green]\n")
            return

        table = Table(title=f"[bold green]Git Status ({branch_title})[/bold green]", box=ROUNDED, border_style="green")
        table.add_column("Status", width=12, justify="center")
        table.add_column("File Path", style="white")

        for line in file_lines:
            if not line.strip():
                continue
            code = line[:2]
            path = line[3:].strip()
            if code == "??":
                table.add_row("[cyan]Untracked[/cyan]", path)
            elif "M" in code:
                if code[0] == "M":
                    table.add_row("[bold green]Staged[/bold green]", path)
                else:
                    table.add_row("[yellow]Modified[/yellow]", path)
            elif "A" in code:
                table.add_row("[bold green]Added[/bold green]", path)
            elif "D" in code:
                table.add_row("[bold red]Deleted[/bold red]", path)
            elif "R" in code:
                table.add_row("[magenta]Renamed[/magenta]", path)
            else:
                table.add_row(f"[dim]{code}[/dim]", path)

        console.print(table)
        console.print()
        return

    elif subcmd in ["diff", "df"]:
        cmd = ["git", "-C", workspace, "diff"] + args[1:]
        res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if not res.stdout.strip():
            console.print("[dim]No diff changes to show (working tree matches HEAD).[/dim]\n")
            return
        syntax = Syntax(res.stdout, "diff", theme="monokai", line_numbers=False)
        console.print(syntax)
        console.print()
        return

    elif subcmd in ["log", "lg"]:
        cmd = ["git", "-C", workspace, "log", "-n", "8", "--pretty=format:%h|%ad|%s|%an", "--date=short"]
        res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
        lines = res.stdout.strip().splitlines()
        if not lines:
            console.print("[dim]No commits found in repository.[/dim]\n")
            return

        table = Table(title="[bold cyan]Recent Git Commits[/bold cyan]", box=ROUNDED, border_style="cyan")
        table.add_column("Commit", style="bold yellow", width=9)
        table.add_column("Date", style="magenta", width=12)
        table.add_column("Message", style="white")
        table.add_column("Author", style="dim", width=16)

        for l in lines:
            parts = l.split("|", 3)
            if len(parts) == 4:
                table.add_row(parts[0], parts[1], parts[2][:75], parts[3])

        console.print(table)
        console.print()
        return

    else:
        cmd = ["git", "-C", workspace] + args
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
            if res.stdout:
                console.print(res.stdout.strip())
            if res.stderr:
                err_style = "dim" if res.returncode == 0 else "bold red"
                console.print(f"[{err_style}]{res.stderr.strip()}[/{err_style}]")
            console.print()
        except Exception as e:
            console.print(f"[bold red]Git execution error:[/bold red] {e}\n")

def print_keys_status(workspace: Optional[str] = None):
    from agx.config import KEYS, KEYS_SOURCES, mask_key, reload_api_keys
    reload_api_keys(workspace=workspace)

    table = Table(title="[bold cyan]AGX API Keys & Multi-Tier Resolution[/bold cyan]", box=ROUNDED, border_style="cyan")
    table.add_column("Provider / Key", style="bold yellow", width=22)
    table.add_column("Status", justify="center", width=14)
    table.add_column("Resolved Value", style="white", width=18)
    table.add_column("Resolution Source / Tier", style="dim", width=32)

    tracked = [
        ("Groq (LPU)", "GROQ_API_KEY"),
        ("Nvidia NIM", "NVIDIA_API_KEY"),
        ("Google Gemini", "GEMINI_API_KEY"),
        ("OpenRouter", "OPENROUTER_API_KEY"),
        ("GitHub Token (PAT)", "GITHUB_TOKEN"),
        ("Mistral / Codestral", "MISTRAL_API_KEY"),
        ("Ollama (Local URL)", "OLLAMA_BASE_URL"),
        ("Telegram Bot", "TELEGRAM_BOT_TOKEN"),
        ("OpenAI", "OPENAI_API_KEY"),
        ("Anthropic", "ANTHROPIC_API_KEY"),
        ("DeepSeek", "DEEPSEEK_API_KEY"),
        ("Tavily Search", "TAVILY_API_KEY"),
    ]

    for label, env_var in tracked:
        val = KEYS.get(env_var, "")
        source = KEYS_SOURCES.get(env_var, "")
        if val:
            status = "[bold green]Configured[/bold green]"
            masked = mask_key(val)
            source_display = source or "Active"
        else:
            status = "[dim red]Missing[/dim red]"
            masked = "[dim]-[/dim]"
            source_display = "[dim]-[/dim]"
        table.add_row(f"{label}\n[dim]{env_var}[/dim]", status, masked, source_display)

    console.print(table)
    console.print("[dim]Resolution Priority: Environment -> Workspace .env -> AGX Repo .env -> ~/.agx/keys.json -> ~/.agx/.env -> llm-proxy-cli[/dim]")
    console.print("[dim]Tip: Use '/usage' to check live quotas for active keys, or '/key <provider> <key>' to update credentials.[/dim]\n")

def print_tasks_status():
    from agx.tasks import TASK_MANAGER
    tasks = TASK_MANAGER.list_tasks()
    if not tasks:
        console.print("[dim]No background tasks have been spawned in this session.[/dim]")
        console.print("[dim]Tip: Use '/kill <task_id>' to terminate a task, or '/tasks' to refresh status.[/dim]\n")
        return

    table = Table(title="[bold cyan]AGX Background & Daemon Tasks[/bold cyan]", box=ROUNDED, border_style="cyan")
    table.add_column("Task ID", style="bold yellow", width=10, justify="center")
    table.add_column("PID", style="dim", width=8, justify="center")
    table.add_column("Status", width=14, justify="center")
    table.add_column("Duration", style="white", width=10, justify="center")
    table.add_column("Command", style="cyan")
    table.add_column("Log File", style="dim")

    for t in tasks:
        status = t.poll_status()
        if status == "RUNNING":
            status_styled = "[bold green]RUNNING[/bold green]"
        elif status == "COMPLETED":
            status_styled = "[green]COMPLETED[/green]"
        elif status == "KILLED":
            status_styled = "[yellow]KILLED[/yellow]"
        else:
            status_styled = f"[bold red]FAILED ({t.exit_code})[/bold red]"

        table.add_row(
            t.task_id,
            str(t.pid),
            status_styled,
            t.get_duration_str(),
            t.command,
            str(t.log_file)
        )

    console.print(table)
    console.print("[dim]Tip: Use '/kill <task_id>' to terminate a task, or manage_task in agent turns.[/dim]\n")

def print_models(
    current_model: str,
    planner_model: Optional[str] = None,
    executor_model: Optional[str] = None,
):
    from agx.config import load_api_keys
    keys = load_api_keys()

    table = Table(title="[bold green]Verified & Active AI Model Catalog[/bold green]", box=ROUNDED, border_style="green")
    table.add_column("Status", width=8, justify="center")
    table.add_column("Model ID", style="bold cyan")
    table.add_column("Provider", style="magenta")
    table.add_column("Params", style="yellow")
    table.add_column("Type", style="white")
    table.add_column("Speed & Features", style="dim")

    for m in VERIFIED_CODING_MODELS:
        p = m["provider"].lower()
        if p == "groq" and not keys.get("GROQ_API_KEY"):
            continue
        if p == "nvidia" and not keys.get("NVIDIA_API_KEY"):
            continue
        if p == "gemini" and not keys.get("GEMINI_API_KEY"):
            continue
        if p == "openrouter" and not keys.get("OPENROUTER_API_KEY"):
            continue
        if p == "mistral" and not keys.get("MISTRAL_API_KEY"):
            continue
        if p == "ollama" and not keys.get("OLLAMA_BASE_URL"):
            continue
        if p == "lmstudio" and not keys.get("LMSTUDIO_BASE_URL"):
            continue

        if current_model in ("auto", "orchestrator") and (planner_model or executor_model):
            is_p = (m["id"] == planner_model)
            is_e = (m["id"] == executor_model)
            if is_p and is_e:
                status = "[bold green]P+E[/bold green]"
            elif is_p:
                status = "[bold green]PLANNER[/bold green]"
            elif is_e:
                status = "[bold green]EXECUTOR[/bold green]"
            else:
                status = "[dim]STANDBY[/dim]"
        else:
            is_active = (current_model == "auto") or (m["id"] == current_model)
            status = "[bold green]ACTIVE[/bold green]" if is_active else "[dim]STANDBY[/dim]"
        table.add_row(
            status,
            m["id"],
            m["provider"].upper(),
            m["params"],
            m["type"],
            f"{m['speed']} • {', '.join(m['features'][:2])}"
        )
    console.print(table)
    console.print("[dim]Tip: Use '/model' to switch active model, '/usage' to check live quotas, or '/keys' for API credentials.[/dim]")

def print_model_picker(current_model: str):
    table = Table(title="[bold green]Select Active AI Model[/bold green]", box=ROUNDED, border_style="green")
    table.add_column("#", width=3, justify="center", style="bold yellow")
    table.add_column("Status", width=8, justify="center")
    table.add_column("Model ID / Target", style="bold cyan")
    table.add_column("Provider", style="magenta")
    table.add_column("Params", style="yellow")
    table.add_column("Description", style="white")

    for m in get_active_available_models(discover_local=True):
        is_active = (current_model == m["id"])
        status = "[bold green]ACTIVE[/bold green]" if is_active else "[dim]STANDBY[/dim]"
        table.add_row(
            m["num"],
            status,
            m["id"],
            m["provider"],
            m["params"],
            m["desc"]
        )
    console.print(table)

def read_terminal_key() -> str:
    """Reads a single keypress or arrow key sequence across Windows and Unix."""
    if sys.platform == "win32":
        import msvcrt
        ch = msvcrt.getwch()
        if ch in ("\x00", "\xe0"):
            ch2 = msvcrt.getwch()
            if ch2 == "H":
                return "up"
            elif ch2 == "P":
                return "down"
            elif ch2 == "K":
                return "left"
            elif ch2 == "M":
                return "right"
            elif ch2 == "G":
                return "home"
            elif ch2 == "O":
                return "end"
            return "special"
        elif ch in ("\r", "\n"):
            return "enter"
        elif ch == "\x1b":
            return "escape"
        elif ch == "\x03":
            return "interrupt"
        return ch
    else:
        import tty, termios
        fd = sys.stdin.fileno()
        old_settings = termios.tcgetattr(fd)
        try:
            tty.setraw(fd)
            ch = sys.stdin.read(1)
            if ch == "\x1b":
                ch2 = sys.stdin.read(1)
                if ch2 == "[":
                    ch3 = sys.stdin.read(1)
                    if ch3 == "A":
                        return "up"
                    elif ch3 == "B":
                        return "down"
                    elif ch3 == "C":
                        return "right"
                    elif ch3 == "D":
                        return "left"
                    elif ch3 == "H":
                        return "home"
                    elif ch3 == "F":
                        return "end"
                return "escape"
            elif ch in ("\r", "\n"):
                return "enter"
            elif ch == "\x03":
                return "interrupt"
            return ch
        finally:
            termios.tcsetattr(fd, termios.TCSADRAIN, old_settings)

def interactive_select(
    title: str,
    options: List[Dict[str, Any]],
    current_id: Optional[str] = None
) -> Optional[Dict[str, Any]]:
    """
    Renders an in-line interactive selector with arrow keys (Up/Down) and Enter.
    Supports 1-9 direct number selection, Esc/Ctrl+C to cancel.
    Falls back gracefully to standard input if not attached to a TTY.
    """
    if not options:
        return None

    default_idx = 0
    if current_id:
        for i, opt in enumerate(options):
            if opt.get("id") == current_id or opt.get("num") == current_id:
                default_idx = i
                break

    # Non-interactive fallback (e.g. tests, background, or pipe)
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        console.print(f"[bold cyan]{title}[/bold cyan]")
        for i, opt in enumerate(options):
            is_active = (opt.get("id") == current_id)
            active_mark = " (ACTIVE)" if is_active else ""
            console.print(f"  [{i+1}] {opt.get('label') or opt.get('name')}{active_mark}")
        try:
            choice = input("Select [number, id, or Enter to cancel]: ").strip()
            if not choice:
                return None
            if choice.isdigit():
                idx = int(choice) - 1
                if 0 <= idx < len(options):
                    return options[idx]
            for opt in options:
                if choice.lower() in [opt.get("id", "").lower(), opt.get("num", "")]:
                    return opt
        except (KeyboardInterrupt, EOFError):
            return None
        return None

    selected = default_idx
    n = len(options)

    # Initialize model reasoning efforts for options that support it
    model_efforts: Dict[int, str] = {}
    for i, opt in enumerate(options):
        if opt.get("supports_effort") and opt.get("efforts"):
            model_efforts[i] = opt.get("default_effort", opt["efforts"][0])

    has_effort_model = any(opt.get("supports_effort") for opt in options)
    nav_hint = "Use ↑/↓ to navigate, ←/→ to adjust reasoning effort, Enter to select, Esc to cancel" if has_effort_model else "Use ↑/↓ to navigate, Enter to select, Esc to cancel"
    console.print(f"\n[bold cyan]❯ {title}[/bold cyan] [dim]({nav_hint})[/dim]\n")

    def format_line(idx: int) -> str:
        cols = shutil.get_terminal_size().columns
        opt = options[idx]
        is_cur = (idx == selected)
        is_active = (opt.get("id") == current_id)
        active_tag = " [ACTIVE]" if is_active else ""
        num_str = f"[{idx+1}] "
        label = str(opt.get("label") or opt.get("name") or opt.get("id") or "")
        badge = str(opt.get("params") or opt.get("badge") or "")
        badge_str = f" ({badge})" if badge else ""
        desc = str(opt.get("desc") or "")

        effort_text = ""
        effort_ansi = ""
        if opt.get("supports_effort") and idx in model_efforts:
            eff = model_efforts[idx].upper()
            if is_cur:
                effort_text = f" [Effort: ◀ {eff} ▶]"
                effort_ansi = f" \033[1;33m[Effort: ◀ {eff} ▶]\033[0m"
            else:
                effort_text = f" [Effort: {eff}]"
                effort_ansi = f" \033[33m[Effort: {eff}]\033[0m"

        prefix = "  ❯ " if is_cur else "    "
        base_left = f"{prefix}{num_str}{label}{active_tag}{badge_str}{effort_text}"

        # Strictly clamp the visible line length to prevent terminal auto-wrap
        max_line_len = max(20, cols - 1)

        if len(base_left) > max_line_len:
            base_left = base_left[:max_line_len - 3] + "..."
            desc_part = ""
        else:
            avail_for_desc = max_line_len - len(base_left) - 3
            if desc and avail_for_desc >= 10:
                if len(desc) > avail_for_desc:
                    desc_part = f" - {desc[:avail_for_desc - 3]}..."
                else:
                    desc_part = f" - {desc}"
            else:
                desc_part = ""

        if is_cur:
            left_ansi = f"\033[1;36m{prefix}{num_str}{label}\033[0m"
            if is_active:
                left_ansi += " \033[1;32m[ACTIVE]\033[0m"
            if badge:
                left_ansi += f" \033[33m({badge})\033[0m"
            if effort_ansi:
                left_ansi += effort_ansi
        else:
            left_ansi = f"\033[37m{prefix}{num_str}{label}\033[0m"
            if is_active:
                left_ansi += " \033[32m[ACTIVE]\033[0m"
            if badge:
                left_ansi += f" \033[33m({badge})\033[0m"
            if effort_ansi:
                left_ansi += effort_ansi

        desc_ansi = f"\033[90m{desc_part}\033[0m" if desc_part else ""
        return f"{left_ansi}{desc_ansi}"

    def clean_exit(selected_idx: Optional[int]) -> Optional[Dict[str, Any]]:
        # Move back to start of menu list and erase all n lines cleanly
        sys.stdout.write(f"\033[{n}A")
        for _ in range(n):
            sys.stdout.write("\r\033[2K\n")
        sys.stdout.write(f"\033[{n}A")
        if selected_idx is not None and 0 <= selected_idx < n:
            chosen = dict(options[selected_idx])
            chosen_label = chosen.get("label") or chosen.get("name") or chosen.get("id")
            if chosen.get("supports_effort") and selected_idx in model_efforts:
                eff = model_efforts[selected_idx]
                chosen["selected_effort"] = eff
                sys.stdout.write(f"\r\033[2K\033[1;32m  ✔ {chosen_label} \033[1;33m[Effort: {eff.upper()}]\033[0m\n\n")
            else:
                sys.stdout.write(f"\r\033[2K\033[1;32m  ✔ {chosen_label}\033[0m\n\n")
            sys.stdout.flush()
            return chosen
        else:
            sys.stdout.write("\r\033[2K\033[90m  Selection cancelled.\033[0m\n\n")
            sys.stdout.flush()
            return None

    # Hide cursor
    sys.stdout.write("\033[?25l")
    sys.stdout.flush()

    try:
        for i in range(n):
            sys.stdout.write(format_line(i) + "\n")
        sys.stdout.flush()

        while True:
            key = read_terminal_key()
            if key == "up":
                selected = (selected - 1) % n
            elif key == "down":
                selected = (selected + 1) % n
            elif key == "left":
                cur_opt = options[selected]
                if cur_opt.get("supports_effort") and cur_opt.get("efforts"):
                    effs = cur_opt["efforts"]
                    cur_eff = model_efforts.get(selected, effs[0])
                    pos = effs.index(cur_eff) if cur_eff in effs else 0
                    model_efforts[selected] = effs[(pos - 1) % len(effs)]
            elif key == "right":
                cur_opt = options[selected]
                if cur_opt.get("supports_effort") and cur_opt.get("efforts"):
                    effs = cur_opt["efforts"]
                    cur_eff = model_efforts.get(selected, effs[0])
                    pos = effs.index(cur_eff) if cur_eff in effs else 0
                    model_efforts[selected] = effs[(pos + 1) % len(effs)]
            elif key == "home":
                selected = 0
            elif key == "end":
                selected = n - 1
            elif key == "enter":
                return clean_exit(selected)
            elif key in ("escape", "interrupt", "q"):
                return clean_exit(None)
            elif key.isdigit():
                val = int(key) - 1
                if 0 <= val < n:
                    return clean_exit(val)

            # Redraw lines
            sys.stdout.write(f"\033[{n}A")
            for i in range(n):
                sys.stdout.write("\r\033[2K" + format_line(i) + "\n")
            sys.stdout.flush()

    except Exception:
        return None
    finally:
        sys.stdout.write("\033[?25h")
        sys.stdout.flush()

def print_skills():
    skills = load_skills()
    table = Table(title=f"[bold blue]Symlinked Skills ({len(skills)} loaded from Obsidian)[/bold blue]", box=ROUNDED, border_style="blue")
    table.add_column("Skill Name", style="bold cyan", width=26)
    table.add_column("Description", style="white")
    
    for s in skills:
        table.add_row(s["name"], s["description"][:85] + ("..." if len(s["description"]) > 85 else ""))
    console.print(table)

def print_rules():
    rules_text = get_system_rules()
    panel = Panel(
        Markdown(rules_text),
        title="[bold yellow]Active Rules (Obsidian AI-Brain/Rules.md)[/bold yellow]",
        border_style="yellow",
        box=ROUNDED
    )
    console.print(panel)

def format_steps_checklist_lines(steps: List[Dict[str, str]], max_cols: int = 80) -> List[List[Tuple[str, str]]]:
    """Formats up to 7 active steps cleanly with summary header (auto-hides once all done/skipped)."""
    if not steps:
        return []
    if all(s.get("status") in ("done", "skipped") for s in steps):
        return []

    total = len(steps)
    done_count = sum(1 for s in steps if s.get("status") == "done")
    skipped_count = sum(1 for s in steps if s.get("status") == "skipped")
    failed_count = sum(1 for s in steps if s.get("status") == "failed")

    summary_parts = [f"{done_count}/{total} steps"]
    if skipped_count:
        summary_parts.append(f"{skipped_count} skipped")
    if failed_count:
        summary_parts.append(f"{failed_count} failed")
    header_line: List[Tuple[str, str]] = [
        ("fg:#8be9fd bold", "≡ "),
        ("fg:#aaaaaa bold", " · ".join(summary_parts)),
    ]

    max_visible = 7
    if total <= max_visible:
        start, end = 0, total
    else:
        focus = next((i for i, s in enumerate(steps) if s.get("status") == "in_progress"), None)
        if focus is None:
            focus = next((i for i, s in enumerate(steps) if s.get("status") == "pending"), 0)
        start = max(0, min(focus - 3, total - max_visible))
        end = start + max_visible

    lines: List[List[Tuple[str, str]]] = [header_line]
    if start > 0:
        lines.append([("fg:#6272a4", f"  ⋮ {start} earlier")])

    icon_map = {
        "in_progress": ("●", "fg:#8be9fd bold", "fg:#f8f8f2 bold"),
        "done": ("✔", "fg:#50fa7b bold", "fg:#6272a4"),
        "skipped": ("⊘", "fg:#f1fa8c", "fg:#6272a4"),
        "failed": ("✖", "fg:#ff5555 bold", "fg:#ff5555"),
        "pending": ("○", "fg:#6272a4", "fg:#aaaaaa"),
    }

    for s in steps[start:end]:
        st = s.get("status", "pending")
        icon, icon_style, text_style = icon_map.get(st, icon_map["pending"])
        title = str(s.get("title", ""))
        avail = max(12, max_cols - 6)
        if len(title) > avail:
            title = title[:avail - 3] + "..."
        lines.append([(icon_style, f"  {icon} "), (text_style, title)])

    if end < total:
        lines.append([("fg:#6272a4", f"  ⋮ {total - end} more")])

    return lines


def get_live_terminal_columns() -> int:
    """Returns live terminal width from active prompt_toolkit output, or falls back to shutil."""
    try:
        from prompt_toolkit.application.current import get_app_or_none
        app = get_app_or_none()
        if app is not None and app.output is not None and type(app.output).__name__ != "DummyOutput":
            return app.output.get_size().columns
    except Exception:
        pass
    return shutil.get_terminal_size().columns


def is_patch_stdout_active() -> bool:
    """Returns True when sys.stdout is currently wrapped by prompt_toolkit's StdoutProxy."""
    return hasattr(sys.stdout, "_flush_queue")


def _invalidate_active_prompt_app():
    """Thread-safely triggers prompt_toolkit redraw so live status renders inside the prompt layout."""
    try:
        from prompt_toolkit.application.current import get_app_or_none
        app = get_app_or_none()
        if app is not None and app.is_running and getattr(app, "loop", None):
            app.loop.call_soon_threadsafe(app.invalidate)
    except Exception:
        pass


class UIStreamHandler:
    _THINKING_FRAMES = [
        ("·", "#6272a4"),
        ("•", "#8be9fd"),
        ("●", "#bd93f9"),
        ("◉", "#ff79c6"),
        ("●", "#bd93f9"),
        ("•", "#8be9fd"),
    ]
    _TOOL_FRAMES = [
        ("·", "#ffb86c"),
        ("•", "#ffb86c"),
        ("●", "#ffd700"),
        ("◉", "#ffffff"),
        ("●", "#ffd700"),
        ("•", "#ffb86c"),
    ]

    def __init__(self, verbose_thought: bool = False):
        self.verbose_thought = verbose_thought
        self.reasoning_buffer = ""
        self.last_thought_text = ""
        self.content_buffer = ""
        self.thought_start_time: Optional[float] = None
        self.first_reasoning_time: Optional[float] = None
        self.thought_rendered: bool = False
        self.tool_start_time: float = 0
        self.current_tool_name: str = ""
        self.current_tool_detail: str = ""
        self.tool_verb: str = ""
        self.thinking_status: str = "Thinking..."
        self.thinking_stop_event = threading.Event()
        self.thinking_thread: Optional[threading.Thread] = None
        self.tool_stop_event = threading.Event()
        self.tool_thread: Optional[threading.Thread] = None
        self._is_thinking: bool = False
        self._is_tool_running: bool = False
        self._pulse_idx: int = 0
        self._verbose_line_buffer: str = ""
        self._verbose_has_output: bool = False
        self.streamer = MarkdownStreamer(console)

    @staticmethod
    def _hex_to_rgb(hex_color: str) -> Tuple[int, int, int]:
        h = hex_color.lstrip("#")
        return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)

    @staticmethod
    def _clamp(text: str, max_len: int) -> str:
        if max_len <= 0:
            return ""
        if len(text) <= max_len:
            return text
        return text[:max(1, max_len - 3)] + "..." if max_len > 3 else text[:max_len]

    def get_live_status_fragments(self, max_cols: Optional[int] = None) -> List[Tuple[str, str]]:
        """Returns prompt_toolkit formatted fragments for the live thinking/tool status line."""
        if max_cols is None:
            max_cols = max(20, get_live_terminal_columns())

        if self._is_thinking and self.thought_start_time is not None:
            char, hex_color = self._THINKING_FRAMES[self._pulse_idx % len(self._THINKING_FRAMES)]
            ref_start = self.first_reasoning_time or self.thought_start_time
            elapsed = max(0.0, time.time() - ref_start)
            suffix = f" ({elapsed:.1f}s)"
            status = self._clamp(self.thinking_status, max(8, max_cols - 2 - len(suffix)))
            return [
                (f"fg:{hex_color} bold", char),
                ("", " "),
                ("fg:#e5c07b bold", status),
                ("fg:#888888", suffix),
            ]

        if self._is_tool_running:
            char, hex_color = self._TOOL_FRAMES[self._pulse_idx % len(self._TOOL_FRAMES)]
            elapsed = max(0.0, time.time() - (self.tool_start_time or time.time()))
            suffix = f" ({elapsed:.1f}s)"
            verb = self.tool_verb or "Running"
            detail = self.current_tool_detail or ""
            avail_detail = max(0, max_cols - 2 - len(verb) - 1 - len(suffix))
            detail_seg = f" {self._clamp(detail, avail_detail)}" if (detail and avail_detail > 3) else ""
            return [
                (f"fg:{hex_color} bold", char),
                ("", " "),
                ("fg:#ffb86c bold", verb),
                ("fg:#e6edf3", detail_seg),
                ("fg:#888888", suffix),
            ]

        return []

    def get_live_status(self) -> str:
        """Returns plain-text representation of active live thinking/tool status, or '' if idle."""
        return "".join(text for _, text in self.get_live_status_fragments())

    def on_route_selected(self, model_id: str, reason: str):
        if "fallback" in reason.lower() or "switch" in reason.lower() or "limit" in reason.lower():
            if self.thinking_thread and self.thinking_thread.is_alive():
                self.update_status(f"⚠️ {reason} -> {model_id}")
            else:
                console.print(f"[bold yellow]⚠️ Primary model failed. Falling back to:[/bold yellow] [bold cyan]{model_id}[/bold cyan] [dim]({reason})[/dim]")

    def on_attached_files(self, files: List[str]):
        file_list = ", ".join(files)
        console.print(f"[bold cyan]● Loaded context from:[/bold cyan] [dim]{file_list}[/dim]")

    def update_status(self, new_status: str):
        """Dynamically updates the live thinking status message (e.g. rate limit, fallback, retry)."""
        self.thinking_status = new_status
        if is_patch_stdout_active():
            _invalidate_active_prompt_app()

    def _run_pulse_loop(self, stop_event: threading.Event, is_thinking: bool):
        """Shared live pulse loop: invalidates prompt layout under patch_stdout, or draws VT line on standalone TTY."""
        while not stop_event.is_set():
            self._pulse_idx += 1
            if is_patch_stdout_active():
                _invalidate_active_prompt_app()
            elif sys.stdout.isatty():
                max_cols = max(20, get_live_terminal_columns() - 1)
                if is_thinking:
                    char, hex_color = self._THINKING_FRAMES[self._pulse_idx % len(self._THINKING_FRAMES)]
                    r, g, b = self._hex_to_rgb(hex_color)
                    ref_start = self.first_reasoning_time or self.thought_start_time or time.time()
                    elapsed = max(0.0, time.time() - ref_start)
                    suffix = f" ({elapsed:.1f}s)"
                    status = self._clamp(self.thinking_status, max(8, max_cols - 2 - len(suffix)))
                    line_ansi = f"\r\033[K\033[1;38;2;{r};{g};{b}m{char}\033[0m \033[1;38;2;229;192;123m{status}\033[0m \033[2m{suffix}\033[0m"
                else:
                    char, hex_color = self._TOOL_FRAMES[self._pulse_idx % len(self._TOOL_FRAMES)]
                    r, g, b = self._hex_to_rgb(hex_color)
                    elapsed = time.time() - (self.tool_start_time or time.time())
                    suffix = f" ({elapsed:.1f}s)"
                    avail_detail = max(0, max_cols - 2 - len(self.tool_verb) - 1 - len(suffix))
                    detail_seg = f" {self._clamp(self.current_tool_detail, avail_detail)}" if (self.current_tool_detail and avail_detail > 3) else ""
                    line_ansi = f"\r\033[K\033[1;38;2;{r};{g};{b}m{char}\033[0m \033[1;38;2;255;184;108m{self.tool_verb}\033[0m\033[37m{detail_seg}\033[0m\033[2m{suffix}\033[0m"
                try:
                    sys.stdout.write(line_ansi)
                    sys.stdout.flush()
                except Exception:
                    break
            stop_event.wait(0.08)

    def _run_thinking_pulse(self):
        self._run_pulse_loop(self.thinking_stop_event, is_thinking=True)

    def _stop_thinking_spinner(self):
        self._is_thinking = False
        self.thinking_stop_event.set()
        if self.thinking_thread:
            try:
                self.thinking_thread.join(timeout=0.25)
            except Exception:
                pass
            self.thinking_thread = None

    def start_thinking(self):
        """Called immediately when router initiates inference to provide live feedback."""
        self._flush_thought()
        self._flush_tool()
        self.thought_start_time = time.time()
        self.first_reasoning_time = None
        self.thinking_status = "Thinking..."
        self.thinking_stop_event.clear()
        self.thought_rendered = True
        self._is_thinking = True
        self._pulse_idx = 0

        if is_patch_stdout_active():
            self.thinking_thread = threading.Thread(target=self._run_thinking_pulse, daemon=True)
            self.thinking_thread.start()
            _invalidate_active_prompt_app()
        elif sys.stdout.isatty():
            self.thinking_thread = threading.Thread(target=self._run_thinking_pulse, daemon=True)
            self.thinking_thread.start()
        else:
            try:
                sys.stdout.write("\033[1;38;2;98;114;164m●\033[0m \033[1;38;2;229;192;123mThinking...\033[0m\n")
                sys.stdout.flush()
            except Exception:
                pass

    def _flush_verbose_reasoning(self):
        if self._verbose_line_buffer:
            console.print(Text(self._verbose_line_buffer, style="dim italic #8be9fd"))
            self._verbose_line_buffer = ""
        self._verbose_has_output = False

    def _flush_thought(self):
        self._stop_thinking_spinner()
        self._flush_verbose_reasoning()

        if self.thought_start_time is not None:
            ref_start = self.first_reasoning_time or self.thought_start_time
            duration = max(0.1, time.time() - ref_start)
            patch_active = is_patch_stdout_active()
            try:
                if sys.stdout.isatty() and not patch_active:
                    sys.stdout.write("\r\033[K")
                    sys.stdout.flush()
                console.print(f"[bold #6272a4]●[/bold #6272a4] [bold #e5c07b]Thought[/bold #e5c07b] [dim]for {duration:.1f}s[/dim]")
            except Exception:
                sys.stdout.write(f"● Thought for {duration:.1f}s\n")
                sys.stdout.flush()
            self.reasoning_buffer = ""
            self.thought_start_time = None
            self.first_reasoning_time = None
            self.thought_rendered = False
            if patch_active:
                _invalidate_active_prompt_app()

    def _flush_tool(self):
        self._is_tool_running = False
        self.tool_stop_event.set()
        if self.tool_thread:
            try:
                self.tool_thread.join(timeout=0.25)
            except Exception:
                pass
            self.tool_thread = None
        if is_patch_stdout_active():
            _invalidate_active_prompt_app()

    def on_reasoning(self, chunk: str):
        if self.first_reasoning_time is None and chunk:
            self.first_reasoning_time = time.time()
        clean_chunk = re.sub(r'(\d)[\uFE0E\uFE0F]?\u20E3', r'\1.', chunk)
        clean_chunk = sanitize_surrogates(clean_chunk)
        self.reasoning_buffer += clean_chunk
        self.last_thought_text += clean_chunk

        if self.verbose_thought:
            if self._is_thinking:
                self._stop_thinking_spinner()
                if sys.stdout.isatty() and not is_patch_stdout_active():
                    try:
                        sys.stdout.write("\r\033[K")
                        sys.stdout.flush()
                    except Exception:
                        pass
                elif is_patch_stdout_active():
                    _invalidate_active_prompt_app()

            self._verbose_has_output = True
            self._verbose_line_buffer += clean_chunk
            while "\n" in self._verbose_line_buffer:
                line, self._verbose_line_buffer = self._verbose_line_buffer.split("\n", 1)
                console.print(Text(line, style="dim italic #8be9fd"))

    def on_content(self, chunk: str):
        # The thinking indicator flushes the moment real content starts streaming
        self._flush_thought()

        clean_chunk = re.sub(r'(\d)[\uFE0E\uFE0F]?\u20E3', r'\1.', chunk)
        clean_chunk = sanitize_surrogates(clean_chunk)
        self.content_buffer += clean_chunk
        self.streamer.write_chunk(clean_chunk)

    def on_tool_delta(self, name: str, chunk: str, full_args: str):
        self._flush_thought()

    def _run_tool_pulse(self):
        self._run_pulse_loop(self.tool_stop_event, is_thinking=False)

    def on_tool_start(self, name: str, args: dict):
        self._flush_thought()
        self._flush_tool()
        self.tool_start_time = time.time()
        self.current_tool_name = name

        # Map to authentic Antigravity action verbs and details
        if name == "run_command":
            verb = "Running"
            raw_detail = args.get("command", "")
        elif name == "read_file":
            verb = "Reading file"
            raw_detail = args.get("path", "")
        elif name == "list_dir":
            verb = "Listing"
            raw_detail = args.get("path", "")
        elif name == "write_file":
            verb = "Writing"
            raw_detail = args.get("path", "")
        elif name == "edit_file":
            verb = "Editing"
            raw_detail = args.get("path", "")
        elif name == "search_web":
            verb = "Searching web"
            raw_detail = args.get("query", "")
        elif name == "search_files":
            verb = "Searching files"
            raw_detail = args.get("pattern", "")
        elif name == "fetch_url":
            verb = "Fetching URL"
            raw_detail = args.get("url", "")
        elif name == "invoke_subagent":
            role = args.get("role", "Worker")
            verb = f"Sub-Agent [{role}]"
            raw_detail = args.get("task", "")
        else:
            verb = "Running"
            raw_detail = name

        short_detail = raw_detail.strip().replace("\n", " ")
        if len(short_detail) > 75:
            short_detail = short_detail[:72] + "..."
        self.current_tool_detail = short_detail
        self.tool_verb = verb

        self.tool_stop_event.clear()
        self._is_tool_running = True
        self._pulse_idx = 0
        if is_patch_stdout_active():
            self.tool_thread = threading.Thread(target=self._run_tool_pulse, daemon=True)
            self.tool_thread.start()
            _invalidate_active_prompt_app()
        elif sys.stdout.isatty():
            self.tool_thread = threading.Thread(target=self._run_tool_pulse, daemon=True)
            self.tool_thread.start()
        else:
            console.print(f"[bold #ffb86c]● {rich_escape(verb)}[/bold #ffb86c] [white]{rich_escape(short_detail)}[/white]")

    def on_tool_finish(self, name: str, result: str):
        patch_active = is_patch_stdout_active()
        self._flush_tool()
        duration = max(0.1, time.time() - self.tool_start_time)
        detail = self.current_tool_detail

        if name == "run_command":
            dot_color = "bold red"
            verb = "Ran"
        elif name in ["read_file", "list_dir"]:
            dot_color = "bold green"
            verb = "Explored"
        elif name == "write_file":
            dot_color = "bold green"
            verb = "Wrote"
        elif name == "edit_file":
            dot_color = "bold green"
            verb = "Edited"
        elif name == "invoke_subagent":
            dot_color = "bold cyan"
            verb = "Sub-Agent Done"
        elif name == "search_web":
            dot_color = "bold cyan"
            verb = "Searched web"
        elif name == "search_files":
            dot_color = "bold green"
            verb = "Searched"
        elif name == "fetch_url":
            dot_color = "bold cyan"
            verb = "Fetched URL"
        else:
            dot_color = "bold green"
            verb = "Done"

        if sys.stdout.isatty() and not patch_active:
            try:
                sys.stdout.write("\r\033[K")
                sys.stdout.flush()
            except Exception:
                pass

        console.print(f"[{dot_color}]●[/{dot_color}] [bold #e5c07b]{rich_escape(verb)}[/bold #e5c07b] [dim]{rich_escape(detail)} ({duration:.1f}s)[/dim]")

        # If tool returned an explicit error, show a brief dim red hint
        lines = result.strip().splitlines()
        first_line = lines[0] if lines else ""
        if first_line.lower().startswith("error:"):
            console.print(f"  [dim red]{rich_escape(first_line[:85])}[/dim red]")

    def finish_turn(self):
        self._flush_thought()
        self._flush_tool()
        self.streamer.flush()
        sys.stdout.write("\n")
        sys.stdout.flush()
        _invalidate_active_prompt_app()

class SafeFileHistory(FileHistory):
    """FileHistory that sanitizes surrogates and never persists plaintext API keys."""
    def store_string(self, string: str) -> None:
        safe_string = sanitize_surrogates(string)
        stripped = safe_string.lstrip().lower()
        if stripped.startswith("/key ") or stripped.startswith("/apikey "):
            return
        super().store_string(safe_string)

def create_prompt_session(
    get_bottom_toolbar: Optional[Callable] = None,
    workspace: Optional[str] = None,
    agent: Optional[Any] = None,
    input: Optional[Any] = None,
    output: Optional[Any] = None
) -> PromptSession:
    # Explicit noreverse prevents white background strip on Windows terminal
    style = Style.from_dict({
        "prompt": "bold #00d7ff",
        "bottom-toolbar": "noreverse bg:default fg:default",
        "bottom-toolbar.text": "noreverse bg:default fg:default",
    })

    kb = KeyBindings()

    @kb.add('tab')
    def on_tab(event):
        b = event.current_buffer
        if b.complete_state:
            comps = getattr(b.complete_state, "completions", [])
            if len(comps) == 1:
                b.apply_completion(comps[0])
                b.cancel_completion()
            else:
                b.complete_next()
        else:
            b.start_completion(select_first=True)

    @kb.add('s-tab')
    def on_s_tab(event):
        b = event.current_buffer
        if b.complete_state:
            b.complete_previous()

    @kb.add('enter')
    def on_enter(event):
        b = event.current_buffer
        # 1. If an autocomplete suggestion dropdown is active
        if b.complete_state and b.complete_state.completions:
            if b.complete_state.current_completion is not None:
                # User explicitly selected an item with arrow keys
                chosen = b.complete_state.current_completion
                b.apply_completion(chosen)
                b.cancel_completion()
                if "@" in chosen.text:
                    b.insert_text(" ")
                    return
            else:
                top_cand = b.complete_state.completions[0]
                cand_text = top_cand.text.lower()
                typed = b.text.lower()

                # If user was completing a file with @ at token boundary, accept top cand and keep prompt open
                if top_cand.text.startswith("@") and re.search(r'(?:^|[\s\(\[\{])@[^\s]*$', b.document.text_before_cursor):
                    b.apply_completion(top_cand)
                    b.cancel_completion()
                    b.insert_text(" ")
                    return

                # Strictly verify prefix match before auto-accepting top completion
                should_accept = False
                if ' ' not in typed:
                    if cand_text.startswith(typed):
                        should_accept = True
                elif not typed.endswith(" "):
                    last_token = typed.rsplit(" ", 1)[-1]
                    sub_token = last_token.rsplit(",", 1)[-1]
                    if sub_token.isdigit():
                        disp = getattr(top_cand, "display_text", "") or ""
                        if disp.startswith(f"[{sub_token}] "):
                            should_accept = True
                    elif sub_token and (cand_text.startswith(sub_token) or sub_token in cand_text):
                        should_accept = True

                if should_accept:
                    b.apply_completion(top_cand)
                b.cancel_completion()

        # 2. Or if buffer starts with '/' without space (e.g. user typed /mo or /usa directly)
        if b.text.startswith('/') and ' ' not in b.text and '\n' not in b.text:
            typed = b.text.lower()
            if typed in SLASH_ALIASES:
                b.text = SLASH_ALIASES[typed]
                b.cursor_position = len(b.text)
            else:
                matches = [cmd for cmd in SLASH_COMMANDS if cmd.startswith(typed)]
                if matches:
                    b.text = matches[0]
                    b.cursor_position = len(b.text)

        # 3. Always sanitize surrogate characters and validate/handle (execute) on Enter!
        if b.text:
            b.text = sanitize_surrogates(b.text)
            b.cursor_position = min(b.cursor_position, len(b.text))
        b.validate_and_handle()

    @kb.add('escape', 'enter')
    def on_alt_enter(event):
        """Insert newline for multi-line editing (Alt+Enter / Esc+Enter)."""
        event.current_buffer.insert_text('\n')

    @kb.add('c-j')
    def on_ctrl_j(event):
        """Insert newline for multi-line editing (Ctrl+J / Ctrl+Enter)."""
        event.current_buffer.insert_text('\n')

    local_ctrl_c = [0.0]

    @kb.add('c-c')
    def on_ctrl_c(event):
        """Antigravity double Ctrl+C handler without dropping prompt line."""
        b = event.current_buffer
        if b.text:
            b.text = ""
            b.cursor_position = 0
            if agent:
                agent._last_ctrl_c = 0.0
            local_ctrl_c[0] = 0.0
            event.app.invalidate()
            return

        # If agent is busy executing a turn or items are queued, propagate KeyboardInterrupt to cancel
        if agent and (getattr(agent, "is_busy", False) or len(getattr(agent, "prompt_queue", [])) > 0):
            event.app.exit(exception=KeyboardInterrupt())
            return

        now = time.time()
        last = getattr(agent, "_last_ctrl_c", local_ctrl_c[0]) if agent else local_ctrl_c[0]
        if (now - last) < 3.0:
            event.app.exit(result="__EXIT__")
        else:
            if agent:
                agent._last_ctrl_c = now
            local_ctrl_c[0] = now
            event.app.invalidate()

    if output is None:
        try:
            from prompt_toolkit.output.defaults import create_output
            output = create_output()
        except Exception:
            from prompt_toolkit.output import DummyOutput
            output = DummyOutput()

    session = PromptSession(
        history=SafeFileHistory(str(HISTORY_FILE)),
        auto_suggest=AutoSuggestFromHistory(),
        completer=AGXCompleter(workspace=workspace),
        key_bindings=kb,
        complete_while_typing=True,
        bottom_toolbar=get_bottom_toolbar,
        reserve_space_for_menu=0,
        multiline=True,
        refresh_interval=0.5,
        prompt_continuation=lambda w, l, s: HTML('<style fg="#555555">... </style>'),
        style=style,
        input=input,
        output=output
    )
    # Prevent default buffer window from expanding to the full terminal height,
    # and mount live thinking/tool status line above the prompt box to avoid patch_stdout bleed.
    try:
        def _find_default_buffer_window(container):
            for c in getattr(container, 'children', []):
                res = _find_default_buffer_window(c)
                if res:
                    return res
            if hasattr(container, 'get_container'):
                return _find_default_buffer_window(container.get_container())
            if hasattr(container, 'content'):
                res = _find_default_buffer_window(container.content)
                if res:
                    return res
            if isinstance(container, Window) and hasattr(getattr(container, 'content', None), 'buffer'):
                if getattr(container.content.buffer, 'name', None) == 'DEFAULT_BUFFER':
                    return container
            return None

        win = _find_default_buffer_window(session.layout.container)
        if win:
            win.dont_extend_height = to_filter(True)

        if agent is not None and hasattr(session.layout.container, 'children'):
            from prompt_toolkit.layout.containers import ConditionalContainer
            from prompt_toolkit.layout.controls import FormattedTextControl
            from prompt_toolkit.filters import Condition
            from prompt_toolkit.application.current import get_app_or_none

            def _get_live_status_fragments():
                handler = getattr(agent, "_active_ui_handler", None)
                if not handler:
                    return []
                cols = get_live_terminal_columns()
                return handler.get_live_status_fragments(max_cols=max(20, cols))

            live_status_row = ConditionalContainer(
                Window(
                    FormattedTextControl(_get_live_status_fragments),
                    height=1,
                    dont_extend_height=True,
                ),
                filter=Condition(
                    lambda: bool(
                        getattr(agent, "_active_ui_handler", None)
                        and agent._active_ui_handler.get_live_status()
                    )
                ),
            )

            def _get_steps_fragments():
                steps = getattr(agent, "active_steps", None) or []
                if not steps:
                    return []
                cols = get_live_terminal_columns()
                lines = format_steps_checklist_lines(steps, max_cols=max(20, cols))
                frags: List[Tuple[str, str]] = []
                for idx_l, line_frags in enumerate(lines):
                    if idx_l > 0:
                        frags.append(("", "\n"))
                    frags.extend(line_frags)
                return frags

            steps_checklist_row = ConditionalContainer(
                Window(
                    FormattedTextControl(_get_steps_fragments),
                    dont_extend_height=True,
                ),
                filter=Condition(
                    lambda: bool(
                        format_steps_checklist_lines(getattr(agent, "active_steps", None) or [])
                    )
                ),
            )
            session.layout.container.children.insert(0, steps_checklist_row)
            session.layout.container.children.insert(0, live_status_row)
    except Exception:
        pass

    return session
