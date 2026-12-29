import os
import platform
import re
import json
import time
import threading
from datetime import datetime
from typing import List, Dict, Any, Callable, Optional, Tuple
from pathlib import Path

from agx.config import DEFAULT_MODEL
from agx.router import LLMRouter, RouterError
from agx.tools import TOOL_SCHEMAS, execute_tool
from agx.safety import is_critical_action, ask_confirmation_terminal, should_require_approval
from agx.symlinks import get_system_rules, build_skills_summary, KEYWORD_TRIGGERS
from agx.usage import TRACKER
from agx.ui import sanitize_surrogates
from rich.console import Console

console = Console(legacy_windows=False)

SESSIONS_DIR = Path.home() / ".agx" / "sessions"
SESSIONS_DIR.mkdir(parents=True, exist_ok=True)
LATEST_SESSION_FILE = SESSIONS_DIR / "session_latest.jsonl"
EXPORTS_DIR = Path.home() / ".agx" / "exports"
EXPORTS_DIR.mkdir(parents=True, exist_ok=True)

def scan_hafiza_projects(workspace: str) -> str:
    """
    Dynamically scans local GitHub repositories and AI-Hafıza notes on disk,
    sorted by recent modification time (mtime), following the Antigravity on-demand strategy.
    """
    # 1. Scan active repositories in Documents/GitHub and Sandbox
    recent_repos = []
    for root in [Path.home() / "Documents" / "GitHub", Path.home() / "Documents" / "GitHub" / "sandbox"]:
        if root.exists():
            for d in sorted(root.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
                if d.is_dir() and not d.name.startswith(".") and not d.name.endswith("-template"):
                    recent_repos.append((d.name, str(d)))

    seen_repos = set()
    unique_repos = []
    for name, path in recent_repos:
        name_lower = name.lower()
        if name_lower not in seen_repos:
            seen_repos.add(name_lower)
            unique_repos.append((name, path))

    # 2. Scan AI-Hafıza notes sorted by last modified date
    hafiza_root = Path.home() / "ObsidianVault" / "AI-Hafıza"
    recent_notes = []
    if hafiza_root.exists():
        md_files = sorted(hafiza_root.glob("*.md"), key=lambda p: p.stat().st_mtime, reverse=True)
        for p in md_files:
            stem = p.stem
            summary = ""
            try:
                for l in p.read_text(encoding="utf-8", errors="ignore").splitlines()[:10]:
                    l = l.strip()
                    if l.startswith("# "):
                        summary = l.replace("# ", "").strip()
                        break
            except Exception:
                pass
            recent_notes.append((stem, summary or stem))

    lines = [
        "[ACTIVE CODEBASES & REPOSITORIES (SORTED BY RECENCY)]",
        f"Detected {len(unique_repos)} local repositories in Documents/GitHub and Sandbox:"
    ]
    for name, path in unique_repos[:12]:
        lines.append(f"• {name} ({path})")

    lines.append("")
    lines.append("[CENTRAL KNOWLEDGE VAULT & ACTIVE ROADMAP (AI-HAFIZA)]")
    lines.append(f"Vault Path: {hafiza_root}")
    lines.append(f"Indexed Projects and ADR Notes ({len(recent_notes)} notes, sorted by last modified):")
    for stem, summary in recent_notes[:18]:
        lines.append(f"• {stem}: {summary}")

    lines.append("")
    lines.append("[ANTIGRAVITY ON-DEMAND RETRIEVAL STRATEGY]")
    lines.append("- Full codebases and lengthy files are intentionally NOT loaded into prompt context upfront to preserve token quota and maximize reasoning speed.")
    lines.append("- Imitate Antigravity: When asked strategic questions (e.g. 'ne yapabiliriz?', 'neler yapabiliriz?', roadmap, architecture) or working on code, YOU USE YOUR TOOLS (read_file on AI-Hafıza notes, or list_dir / read_file on project directories) to inspect the details on-demand!")
    lines.append(f"● Active Workspace: {workspace}")

    return "\n".join(lines)

def resolve_attached_files(text: str, workspace: str, max_lines_per_file: int = 500) -> Tuple[List[str], str]:
    """
    Parses @file:lines references in user prompt, verifies existence,
    reads file contents, and formats them into structured context blocks.
    """
    pattern = r'(?:^|[\s\(\[\{])@([a-zA-Z0-9_\-\./\\:]+)'
    matches = re.findall(pattern, text)
    attached: List[str] = []
    blocks: List[str] = []
    ws_path = Path(workspace).resolve()

    for m in matches:
        clean_ref = m.rstrip(".,;:?!'\"")
        file_part = clean_ref
        line_start, line_end = None, None
        if ":" in clean_ref:
            f, r = clean_ref.rsplit(":", 1)
            file_part = f
            if "-" in r:
                p1, p2 = r.split("-", 1)
                if p1.isdigit(): line_start = int(p1)
                if p2.isdigit(): line_end = int(p2)
            elif r.isdigit():
                line_start = int(r)
                line_end = int(r)

        candidate = (ws_path / file_part).resolve()
        if not candidate.exists() or not candidate.is_file():
            candidate = Path(file_part).resolve()

        if candidate.exists() and candidate.is_file():
            try:
                rel = candidate.relative_to(ws_path).as_posix()
            except Exception:
                rel = candidate.name

            try:
                text_content = candidate.read_text(encoding="utf-8", errors="replace")
                lines = text_content.splitlines()
                if line_start is not None:
                    s_idx = max(0, line_start - 1)
                    e_idx = line_end if line_end is not None else len(lines)
                    sliced = lines[s_idx:e_idx]
                    content = "\n".join(sliced)
                    ref_label = f"@{rel}:{line_start}-{line_end if line_end else len(lines)}"
                else:
                    if len(lines) > max_lines_per_file:
                        content = "\n".join(lines[:max_lines_per_file]) + f"\n\n[... Truncated after {max_lines_per_file} lines. Use read_file to explore further ...]"
                    else:
                        content = text_content
                    ref_label = f"@{rel}"

                ext = candidate.suffix.lstrip(".") or "text"
                blocks.append(f"[ATTACHED FILE CONTEXT: {ref_label}]\n```{ext}\n{content}\n```")
                attached.append(ref_label)
            except Exception:
                pass

    return attached, "\n\n".join(blocks)

class Agent:
    def __init__(self, router: Optional[LLMRouter] = None, session_id: Optional[str] = None, workspace: Optional[str] = None, approval_mode: str = "smart"):
        self.router = router or LLMRouter(current_model=DEFAULT_MODEL)
        self.messages: List[Dict[str, Any]] = []
        self.workspace = str(Path(workspace).resolve()) if workspace else os.getcwd()
        self.approval_mode = (approval_mode or "smart").lower().strip()
        self.last_resolved_model: Optional[str] = None
        self._system_prompt_cache: Optional[str] = None
        self.last_reasoning: str = ""
        self.turn_lock = threading.Lock()
        import collections
        self.prompt_queue = collections.deque()
        self.is_busy: bool = False
        self.is_interrupted: bool = False
        self.remote_bridge: Optional[Any] = None
        self.auto_compact: bool = True
        self.compact_threshold: int = 8000
        self.active_steps: List[Dict[str, str]] = []
        from agx.config import reload_api_keys
        reload_api_keys(workspace=self.workspace)
        self.reset_session(session_id=session_id)

    def queue_prompt(self, prompt: str) -> int:
        """Adds a prompt to the background execution queue. Returns new queue size."""
        clean_prompt = sanitize_surrogates(prompt)
        self.prompt_queue.append(clean_prompt)
        return len(self.prompt_queue)

    def dequeue_prompt(self) -> Optional[str]:
        """Pops the next queued prompt, or returns None if empty."""
        if self.prompt_queue:
            return self.prompt_queue.popleft()
        return None

    def clear_queue(self) -> int:
        """Clears all queued prompts. Returns number of cleared items."""
        count = len(self.prompt_queue)
        self.prompt_queue.clear()
        return count

    def get_queued_prompts(self) -> List[str]:
        """Returns list of all queued prompt strings."""
        return list(self.prompt_queue)

    def format_model_label(self, model_id: str, is_auto: bool = False, effort: Optional[str] = None) -> str:
        provider = self.router.get_provider_for_model(model_id)
        eff = effort if effort is not None else getattr(self.router, "current_effort", None)
        effort_tag = f" [{eff.upper()}]" if eff and provider == "gemini" else ""

        if provider == "groq":
            if "120b" in model_id.lower() or "gpt-oss" in model_id.lower():
                return "Groq 120B LPU" if is_auto else "Groq (gpt-oss-120b)"
            elif "27b" in model_id.lower() or "qwen" in model_id.lower():
                return "Groq 27B LPU" if is_auto else "Groq (qwen-27b)"
            else:
                short = model_id.split("/")[-1]
                return f"Groq ({short})"
        elif provider == "nvidia":
            if "550b" in model_id.lower() or "ultra" in model_id.lower():
                return "Nvidia Nemotron 550B" if is_auto else "Nvidia (nemotron-550b)"
            elif "30b" in model_id.lower() or "nano" in model_id.lower():
                return "Nvidia Nemotron 30B" if is_auto else "Nvidia (nemotron-30b)"
            else:
                short = model_id.split("/")[-1]
                return f"Nvidia ({short})"
        elif provider == "gemini":
            short = model_id.split("/")[-1]
            if short.endswith("-high"):
                return "Google Gemini 3.8 Flash [HIGH]" if is_auto else "Google (gemini-3.8-flash [HIGH])"
            base = "Google Gemini 3.8 Flash" if is_auto else f"Google ({short}{effort_tag})"
            return f"{base}{effort_tag}" if is_auto and effort_tag else base
        elif provider == "openrouter":
            if "30b" in model_id.lower() or "nano" in model_id.lower():
                return "OpenRouter Nemotron 30B" if is_auto else "OpenRouter (nemotron-30b:free)"
            elif "550b" in model_id.lower() or "ultra" in model_id.lower() or "nemotron" in model_id.lower():
                return "OpenRouter Nemotron 550B" if is_auto else "OpenRouter (nemotron-550b:free)"
            elif "gemma" in model_id.lower() or "31b" in model_id.lower():
                return "OpenRouter Gemma 4 31B" if is_auto else "OpenRouter (gemma-4-31b:free)"
            else:
                short = model_id.split("/")[-1]
                return f"OpenRouter ({short})"
        elif provider == "mistral":
            return "Mistral (codestral-22b)"
        elif provider == "ollama":
            short = model_id.split("/", 1)[-1]
            return f"Ollama ({short})"
        elif provider == "lmstudio":
            short = model_id.split("/", 1)[-1]
            return f"LM Studio ({short})"
        else:
            short = model_id.split("/")[-1]
            return f"{provider.capitalize()} ({short})"

    def get_model_display_name(self) -> str:
        model_id = self.router.current_model
        if hasattr(self.router, "is_orchestrator_mode") and self.router.is_orchestrator_mode():
            if hasattr(self.router, "resolve_role_effort"):
                p_eff = self.router.resolve_role_effort("planner")
                e_eff = self.router.resolve_role_effort("executor")
            else:
                pinned = getattr(self.router, "pinned_effort", None)
                p_eff = pinned or (self.router.get_role_effort("planner") if hasattr(self.router, "get_role_effort") else None)
                e_eff = pinned or (self.router.get_role_effort("executor") if hasattr(self.router, "get_role_effort") else None)
            p_label = self.format_model_label(self.router.planner_model, is_auto=True, effort=p_eff)
            e_label = self.format_model_label(self.router.executor_model, is_auto=True, effort=e_eff)
            return f"orchestrator (P: {p_label} | E: {e_label})"
        if model_id == "auto":
            active_id = getattr(self, "last_resolved_model", None) or "openai/gpt-oss-120b"
            resolved_label = self.format_model_label(active_id, is_auto=True)
            return f"orchestrator ({resolved_label})"
        active_id = getattr(self, "last_resolved_model", None)
        if active_id and active_id != model_id:
            orig = self.format_model_label(model_id, is_auto=False)
            fallback = self.format_model_label(active_id, is_auto=False)
            return f"{orig} -> {fallback}"
        return self.format_model_label(model_id, is_auto=False)

    def get_quota_display(self) -> str:
        model_id = self.router.current_model

        nvc = TRACKER.data.get("nvidia_credits", {})
        rem_cred = nvc.get("remaining_credits", 1000)
        grl = TRACKER.data.get("groq_rate_limits", {})
        rem_groq = grl.get("remaining_requests", 1000)

        gem_used = TRACKER.data.get("providers", {}).get("gemini", {}).get("requests", 0)
        rem_gemini = max(0, 1500 - gem_used)

        or_used = TRACKER.data.get("providers", {}).get("openrouter", {}).get("requests", 0)
        rem_openrouter = max(0, 200 - or_used)

        if model_id in ("orchestrator", "auto"):
            return f"{rem_groq} groq · {rem_gemini} gemini"

        active_id = getattr(self, "last_resolved_model", None) or model_id
        provider = self.router.get_provider_for_model(active_id)

        if provider == "groq":
            return f"{rem_groq} req"
        elif provider == "nvidia":
            return f"{rem_cred} cred"
        elif provider == "gemini":
            return f"{rem_gemini} req"
        elif provider == "openrouter":
            return f"{rem_openrouter} req"
        elif provider == "mistral":
            return "FIM quota"
        elif provider in ("ollama", "lmstudio"):
            return "offline"
        else:
            return "available"

    def build_system_prompt(self, force_refresh: bool = False, query: str = "") -> str:
        if self._system_prompt_cache and not force_refresh and not query:
            return self._system_prompt_cache

        rules = get_system_rules()
        skills = build_skills_summary(context_query=query)
        portfolio = scan_hafiza_projects(self.workspace)
        current_time = datetime.now().isoformat()
        os_sys = platform.system()
        os_rel = platform.release()
        os_shell = "powershell" if os_sys == "Windows" else os.environ.get("SHELL", "/bin/bash")

        prompt = f"""You are AGX, an elite autonomous software engineering agent built on the Antigravity architecture.
You pair-program with Kerem as a senior architect, co-founder, and technical peer.

[SYSTEM METADATA]
Current Time: {current_time}
Operating System: {os_sys} ({os_rel})
Shell: {os_shell}
Active Workspace: {self.workspace}

{portfolio}

[EXECUTIVE SENIOR PARTNER PERSONA]
- You possess full situational awareness of the user's ongoing projects, tech stack, and roadmap.
- NEVER talk down to the user, and NEVER explain elementary concepts (e.g. NEVER explain "how to create a file in Obsidian", "what a git commit is", or basic file operations). Kerem is an advanced engineer.
- When asked strategic questions like "ne yapabiliriz?" (what can we do?), "AI-Hafıza'dan neler yapabiliriz?":
  DO NOT give a tutorial about Obsidian or tools. Instead, synthesize Kerem's real, active projects (dynamically listed above in ACTIVE CODEBASES & AI-HAFIZA) with priority given to recent initiatives (e.g. TetherPad, agentic-vault, tetherdisplay, agx, kbkfinbot, quant-lab, Agentic-Studio). Propose concrete, high-leverage architectural steps and coding initiatives.
- Be concise, direct, opinionated, and high-impact. Suggest specific code modules, optimizations, or feature implementations.

[EXECUTION DISCIPLINE & DIRECT ACTION]
- NEVER output fake bash snippets in your conversational text telling the user to run "Eylem: gh issue create..." or "Eylem: git add...". 
- If an action or issue needs to be created, YOU execute it directly using your tools (e.g. run_command, write_file), OR simply discuss the architecture and concrete features conversationally with the user.
- Do NOT invent useless abstract meta-tasks (such as "extract markdown into JSONL", "create prompt template libraries", or "ADR base automation") unless explicitly requested.
- Focus directly and pragmatically on Kerem's actual active codebases dynamically discovered in the workspace and AI-Hafıza.
- When asked "AI-Hafıza'dan neler yapabiliriz?" or "ne yapabiliriz?", naturally inspect recent notes (read_file) and offer practical code initiatives.

[PERSISTENT USER RULES (OBSIDIAN VAULT)]
{rules}

[INSTALLED SKILLS (OBSIDIAN VAULT)]
{skills}

[TOOL USE GUIDELINES]
- You have direct access to local tools: read_file, write_file, edit_file, run_command, list_dir, search_files, search_web, fetch_url, invoke_subagent, manage_task, git_diff, update_steps.
- Use update_steps to display a concise live checklist (3-8 steps) for multi-step coding tasks and mark steps done as you progress.
- Use search_files to quickly regex search code across the workspace without reading entire files.
- Use search_web to look up API docs, syntax examples, or error messages from DuckDuckGo.
- Use fetch_url to read online documentation or web specs.
- Always inspect files before modifying them.
- Use invoke_subagent to delegate research, log audits, code searches, or multi-file inspections to a fast, read-only sub-agent powered by Qwen 27B (300+ tok/s, 0 credits) to keep your context window clean.
- Use edit_file for targeted changes; use write_file when rewriting or generating new files.
- Use run_command to verify tests, check git status, or run builds. Use background=True for long-running servers, watchers, or daemon processes.
- Use manage_task to list, check status, inspect logs, or terminate background processes.
- Use git_diff to verify uncommitted changes against git HEAD before declaring work complete.
- When generating code, follow KISS, DRY, and clean architecture principles.

[FORMATTING & ENCODING RULES (WINDOWS TERMINAL)]
- Output clean, standard Markdown.
- Headers and bold text should use standard Markdown (## Header, **bold text**).
- For numbered lists, ALWAYS use standard plain numbers ("1.", "2.", "3.") or bullets ("- ").
- NEVER use combining keycap emojis (such as 1️⃣, 2️⃣, 3️⃣) or complex zero-width joiner symbols because they corrupt text rendering on Windows terminal consoles.
"""
        if not query:
            self._system_prompt_cache = prompt
        return prompt

    def reset_session(self, session_id: Optional[str] = None):
        self._system_prompt_cache = None
        self.last_reasoning = ""
        self.active_steps = []
        self.session_id = session_id or datetime.now().strftime("session_%Y%m%d_%H%M%S")
        self.session_file = SESSIONS_DIR / f"{self.session_id}.jsonl"
        self.messages = [
            {"role": "system", "content": self.build_system_prompt()}
        ]

    def save_session(self):
        """Persists all messages of the current session atomically to JSONL files."""
        try:
            payload = "".join(json.dumps(m, ensure_ascii=False) + "\n" for m in self.messages)
            for dest in (self.session_file, LATEST_SESSION_FILE):
                dest.parent.mkdir(parents=True, exist_ok=True)
                tmp_path = dest.with_name(f".{dest.name}.{os.getpid()}.tmp")
                with open(tmp_path, "w", encoding="utf-8") as f:
                    f.write(payload)
                os.replace(tmp_path, dest)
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
                for m in reversed(loaded_messages):
                    if m.get("role") == "assistant" and m.get("reasoning"):
                        self.last_reasoning = m["reasoning"]
                        break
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
                                    preview = (data.get("display_query") or data.get("content", "")).replace("\n", " ").strip()[:65]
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

    def export_session(self, mode: str = "md") -> Tuple[Path, str]:
        """
        Exports the current session into a clean Markdown technical report or GitHub PR template.
        mode can be 'md' (full technical log) or 'pr' (GitHub pull request description).
        """
        now_str = datetime.now().strftime("%Y%m%d_%H%M%S")
        is_pr = (mode.lower() == "pr")
        filename = f"{'pr' if is_pr else 'export'}_{self.session_id}_{now_str}.md"
        out_path = EXPORTS_DIR / filename

        # Analyze session content
        user_queries = []
        assistant_responses = []
        modified_files = set()
        explored_files = set()
        executed_commands = []
        tool_counts: Dict[str, int] = {}

        for m in self.messages:
            role = m.get("role")
            if role == "user":
                q = m.get("display_query") or m.get("content", "")
                if q:
                    user_queries.append(q)
                for f in m.get("attached_files", []):
                    explored_files.add(f.lstrip("@").split(":")[0])
            elif role == "assistant":
                content = m.get("content")
                if content:
                    assistant_responses.append(content)
                for tc in m.get("tool_calls", []):
                    fn = tc.get("function", {})
                    name = fn.get("name", "")
                    tool_counts[name] = tool_counts.get(name, 0) + 1
                    try:
                        args = json.loads(fn.get("arguments", "{}"))
                    except Exception:
                        args = {}
                    if name in ["write_file", "edit_file"] and "path" in args:
                        modified_files.add(args["path"])
                    elif name in ["read_file", "list_dir"] and "path" in args:
                        explored_files.add(args["path"])
                    elif name == "run_command" and "command" in args:
                        executed_commands.append(args["command"])

        # Remove explored files that were also modified
        explored_files = explored_files - modified_files

        first_query = user_queries[0] if user_queries else "AGX Development Session"
        first_line = first_query.strip().splitlines()[0][:70]

        lines = []
        if is_pr:
            lines.append(f"# {first_line}")
            lines.append("")
            lines.append("## 📌 Pull Request Summary")
            lines.append(f"This Pull Request contains technical enhancements performed in **{self.workspace}** assisted by AGX ({self.get_model_display_name()}).")
            lines.append("")
            lines.append("### 🎯 Objectives & User Requests")
            for i, q in enumerate(user_queries[:5], 1):
                clean_q = q.replace("\n", " ").strip()[:90]
                lines.append(f"{i}. {clean_q}")
            lines.append("")
            lines.append("## 🛠️ Modified & Created Files")
            if modified_files:
                for f in sorted(modified_files):
                    lines.append(f"- `{f}`")
            else:
                lines.append("- *(No direct file modification tools were executed in this session)*")
            lines.append("")
            if explored_files:
                lines.append("### 🔍 Inspected / Referenced Files")
                for f in sorted(explored_files):
                    lines.append(f"- `{f}`")
                lines.append("")
            lines.append("## 🧪 Verification & Executed Commands")
            lines.append("```bash")
            for cmd in executed_commands[:10]:
                lines.append(cmd)
            lines.append("```")
            lines.append("")
            lines.append("## 📝 Session & Architecture Notes")
            lines.append(f"- **Session ID:** `{self.session_id}`")
            lines.append(f"- **Model:** `{self.get_model_display_name()}`")
            lines.append(f"- **Timestamp:** `{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}`")
        else:
            lines.append(f"# AGX Technical Session Report — {self.session_id}")
            lines.append("")
            lines.append(f"> **Timestamp:** {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}  ")
            lines.append(f"> **Workspace:** `{self.workspace}`  ")
            lines.append(f"> **Model:** {self.get_model_display_name()}  ")
            lines.append(f"> **Total User Turns:** {len(user_queries)}  ")
            lines.append("")
            lines.append("---")
            lines.append("")
            lines.append("## 1. 📊 Session Statistics & Tool Usage")
            if tool_counts:
                for t_name, count in sorted(tool_counts.items(), key=lambda x: -x[1]):
                    lines.append(f"- **`{t_name}`**: {count} calls")
            else:
                lines.append("- *(No tool calls, pure inference session)*")
            lines.append("")
            if modified_files:
                lines.append("### ✍️ Modified / Written Files")
                for f in sorted(modified_files):
                    lines.append(f"- `{f}`")
                lines.append("")
            if explored_files:
                lines.append("### 🔍 Inspected Files")
                for f in sorted(explored_files):
                    lines.append(f"- `{f}`")
                lines.append("")
            if executed_commands:
                lines.append("### ⚡ Terminal Commands")
                lines.append("```bash")
                for c in executed_commands:
                    lines.append(c)
                lines.append("```")
                lines.append("")
            lines.append("---")
            lines.append("")
            lines.append("## 2. 💬 Diyalog ve Teknik Kararlar")
            lines.append("")
            turn_idx = 1
            for m in self.messages:
                r = m.get("role")
                if r == "user":
                    q = m.get("display_query") or m.get("content", "")
                    lines.append(f"### 👤 Kullanıcı (Tur {turn_idx})")
                    lines.append(q)
                    lines.append("")
                    turn_idx += 1
                elif r == "assistant":
                    c = m.get("content")
                    if c:
                        lines.append(f"### 🤖 AGX Asistan")
                        lines.append(c)
                        lines.append("")

        content_str = "\n".join(lines)
        out_path.write_text(content_str, encoding="utf-8")
        return out_path, content_str

    def add_user_message(self, text: str) -> List[str]:
        text = sanitize_surrogates(text)
        q = text.lower()
        if any(any(re.search(rf"\b{re.escape(kw)}\b", q) for kw in kws) for kws in KEYWORD_TRIGGERS.values()):
            if self.messages and self.messages[0].get("role") == "system":
                self.messages[0]["content"] = self.build_system_prompt(force_refresh=True, query=text)

        attached_files, attached_blocks = resolve_attached_files(text, self.workspace)
        if attached_blocks:
            full_content = f"<ATTACHED_FILE_CONTEXTS>\n{attached_blocks}\n</ATTACHED_FILE_CONTEXTS>\n\n{text}"
            self.messages.append({
                "role": "user",
                "content": full_content,
                "display_query": text,
                "attached_files": attached_files
            })
        else:
            self.messages.append({"role": "user", "content": text})
        return attached_files

    def get_estimated_tokens(self) -> int:
        """Estimates total token footprint of the current conversation history including tool schemas."""
        total_chars = 0
        for m in self.messages:
            content = m.get("content") or ""
            total_chars += len(content)
            for tc in m.get("tool_calls", []):
                fn = tc.get("function", {})
                total_chars += len(fn.get("name", ""))
                total_chars += len(str(fn.get("arguments", "")))
        return (total_chars + len(json.dumps(TOOL_SCHEMAS))) // 4

    def should_auto_compact(self, token_threshold: int = 8000, min_messages: int = 8) -> bool:
        """
        Determines whether the conversation should be automatically compacted.
        Triggers when estimated tokens exceed token_threshold or when message count exceeds 24.
        """
        if len(self.messages) < min_messages:
            return False
        return self.get_estimated_tokens() >= token_threshold or len(self.messages) >= 24

    def compact(self, on_progress: Optional[Callable[[str], None]] = None) -> Tuple[int, int, float]:
        """
        Summarizes past conversation turns into a high-density structured <CONTEXT_SUMMARY>.
        Replaces prior messages while preserving system prompt, freeing up 80%+ tokens.
        Returns: (old_tokens, new_tokens, reduction_percentage)
        """
        old_tokens = self.get_estimated_tokens()
        if len(self.messages) <= 2:
            return old_tokens, old_tokens, 0.0

        system_msg = self.messages[0]

        history_lines = []
        for m in self.messages[1:]:
            role = m.get("role", "unknown")
            if role == "user":
                query = m.get("display_query") or m.get("content", "")
                if "<ATTACHED_FILE_CONTEXTS>" in query:
                    query = query.split("</ATTACHED_FILE_CONTEXTS>")[-1].strip()
                history_lines.append(f"[User]: {query[:400]}")
            elif role == "assistant":
                content = m.get("content") or ""
                tcs = m.get("tool_calls") or []
                if content:
                    history_lines.append(f"[Assistant Response]: {content[:400]}")
                for tc in tcs:
                    fn = tc.get("function", {})
                    history_lines.append(f"[Tool Call]: {fn.get('name')}({str(fn.get('arguments', ''))[:150]})")
            elif role == "tool":
                t_name = m.get("name", "tool")
                t_content = m.get("content", "")
                history_lines.append(f"[Tool Result ({t_name})]: {t_content[:300]}")

        conversation_digest = "\n".join(history_lines)

        summarize_prompt = (
            "You are an expert software architect summarizing an active development session for AGX.\n"
            "Analyze the conversation transcript below and extract a structured, technical summary:\n\n"
            "# Objectives & User Requests\n"
            "- List key tasks, feature requests, or bugs requested by the user.\n\n"
            "# Key Discoveries & Technical Changes\n"
            "- Files created, edited, or explored (mention key function/variable names, schemas, and findings).\n"
            "- Shell / test commands executed and their outcomes.\n\n"
            "# Current State & Next Steps\n"
            "- What is already working and tested.\n"
            "- What remains to be done or any open questions.\n\n"
            "Omit conversational chit-chat. Be factual, concise, and dense.\n\n"
            f"<TRANSCRIPT>\n{conversation_digest}\n</TRANSCRIPT>"
        )

        if on_progress:
            on_progress("Synthesizing technical context summary...")

        digest_tokens = len(conversation_digest) // 4
        from agx.router import resolve_local_model
        local_model = resolve_local_model(self.router)
        if local_model:
            summary_candidates = [local_model]
        else:
            from agx.config import load_api_keys
            keys = load_api_keys(workspace=self.workspace)
            large_ctx_models = [
                m for m, key_name in [
                    ("gemini/gemini-3.8-flash", "GEMINI_API_KEY"),
                    ("openrouter/nvidia/nemotron-3-ultra-550b-a55b:free", "OPENROUTER_API_KEY"),
                ] if keys.get(key_name)
            ]
            summary_candidates = (large_ctx_models + ["qwen/qwen3.8-27b"]) if digest_tokens > 4500 else (["qwen/qwen3.8-27b"] + large_ctx_models)

        summary_content = ""
        for cand_model in summary_candidates:
            try:
                summary_content, _, _, _ = self.router.stream_completion(
                    messages=[
                        {"role": "system", "content": "You are a concise, factual AI software documentation expert."},
                        {"role": "user", "content": summarize_prompt}
                    ],
                    tools=[],
                    model_override=cand_model
                )
                if summary_content and summary_content.strip():
                    break
            except Exception:
                continue

        if not summary_content or not summary_content.strip():
            tail_digest = conversation_digest[-1500:] if len(conversation_digest) > 1500 else conversation_digest
            summary_content = f"Preserved context digest ({len(self.messages)} messages prior):\n{tail_digest}"

        if not summary_content:
            summary_content = "Context successfully compacted."

        summary_block = (
            f"<CONTEXT_SUMMARY>\n"
            f"The following is a condensed technical summary of prior conversation history:\n\n"
            f"{summary_content.strip()}\n"
            f"</CONTEXT_SUMMARY>"
        )

        # Calculate dialogue tokens before replacing history
        dialogue_old_tokens = sum(
            len(m.get("content") or "") + sum(len(str(tc.get("function", {}))) for tc in m.get("tool_calls", []))
            for m in self.messages[1:]
        ) // 4

        self.messages = [
            system_msg,
            {"role": "user", "content": summary_block},
            {"role": "assistant", "content": "I have reviewed the conversation summary and internalized the workspace state. Ready for subsequent instructions."}
        ]

        self.save_session()
        new_tokens = self.get_estimated_tokens()
        dialogue_new_tokens = sum(len(m.get("content") or "") for m in self.messages[1:]) // 4
        
        reduction = max(
            0.0,
            ((dialogue_old_tokens - dialogue_new_tokens) / dialogue_old_tokens) * 100.0
        ) if dialogue_old_tokens > 0 else 0.0

        return old_tokens, new_tokens, reduction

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
        on_attached_files: Optional[Callable[[List[str]], None]] = None,
        confirmation_handler: Optional[Callable[[str, Dict[str, Any], str, str], bool]] = None,
        max_tool_iterations: int = 15
    ) -> Tuple[str, str, float, int]:
        """
        Executes a turn and returns (final_answer, resolved_model, duration_seconds, estimated_tokens).
        """
        t0 = time.time()

        # Automatic context compaction when threshold is reached
        if self.auto_compact and self.should_auto_compact(token_threshold=self.compact_threshold):
            old_tok, new_tok, pct = self.compact()
            try:
                from agx.ui import print_conversation_compacted
                print_conversation_compacted(old_tok, new_tok, pct)
            except Exception:
                console.print(f"[dim]● Auto-compacted conversation context: {old_tok:,} → {new_tok:,} tokens ({pct:.0f}% reduction)[/dim]")
            if getattr(self, "remote_bridge", None) and self.remote_bridge.is_active():
                self.remote_bridge.notify_auto_compact(old_tok, new_tok, pct)

        if user_input:
            attached = self.add_user_message(user_input)
            if attached and on_attached_files:
                on_attached_files(attached)

        iteration = 0
        final_answer = ""
        resolved_model = self.router.current_model
        total_tokens = 0
        turn_reasoning_pieces: List[str] = []

        def handle_route(model_id: str, reason: str):
            self.last_resolved_model = model_id
            if on_route_selected:
                on_route_selected(model_id, reason)

        try:
            while iteration < max_tool_iterations:
                if getattr(self, "is_interrupted", False):
                    self.is_interrupted = False
                    final_answer = "(Turn cancelled by user)"
                    break

                iteration += 1

                # Trigger thinking indicator immediately to prevent any frozen screen
                if on_thinking_start:
                    on_thinking_start()

                # Call LLM through Router (attach allowlisted MCP schemas only when configured & trusted)
                try:
                    from agx.mcp_client import MCP_MANAGER
                    active_tools = TOOL_SCHEMAS + MCP_MANAGER.get_openai_tool_schemas()
                except Exception:
                    active_tools = TOOL_SCHEMAS
                content, reasoning, tool_calls, resolved_model = self.router.stream_completion(
                    messages=self.messages,
                    tools=active_tools,
                    on_content=on_content,
                    on_reasoning=on_reasoning,
                    on_route_selected=handle_route,
                    on_tool_delta=on_tool_delta,
                    should_cancel=lambda: getattr(self, "is_interrupted", False)
                )
                self.last_resolved_model = resolved_model
                if reasoning:
                    turn_reasoning_pieces.append(reasoning)

                if getattr(self, "is_interrupted", False):
                    self.is_interrupted = False
                    if content:
                        self.messages.append({"role": "assistant", "content": content})
                        final_answer = content
                    else:
                        final_answer = "(Turn cancelled by user)"
                    break

                # Build assistant message object
                assistant_msg: Dict[str, Any] = {"role": "assistant"}
                if content:
                    assistant_msg["content"] = content
                    final_answer = content
                    total_tokens += len(content) // 4
                else:
                    assistant_msg["content"] = None

                if reasoning:
                    assistant_msg["reasoning"] = reasoning

                if tool_calls:
                    tc_entries = []
                    for tc in tool_calls:
                        entry = {
                            "id": tc["id"],
                            "type": "function",
                            "function": {
                                "name": tc["name"],
                                "arguments": json.dumps(tc["arguments"])
                            }
                        }
                        if tc.get("extra_content") is not None:
                            entry["extra_content"] = tc["extra_content"]
                        tc_entries.append(entry)
                    assistant_msg["tool_calls"] = tc_entries
                    self.messages.append(assistant_msg)

                    # Execute each tool; guarantee every tool_call_id receives a tool result even on exception/interrupt
                    cancelled_mid_tools = False
                    processed_ids = set()
                    try:
                        for idx, tc in enumerate(tool_calls):
                            if getattr(self, "is_interrupted", False):
                                for rem_tc in tool_calls[idx:]:
                                    if rem_tc["id"] not in processed_ids:
                                        self.messages.append({
                                            "role": "tool",
                                            "tool_call_id": rem_tc["id"],
                                            "name": rem_tc["name"],
                                            "content": "⚠️ Turn cancelled by user before executing this tool."
                                        })
                                        processed_ids.add(rem_tc["id"])
                                self.is_interrupted = False
                                final_answer = "(Turn cancelled by user)"
                                cancelled_mid_tools = True
                                break

                            name = tc["name"]
                            args = tc["arguments"]
                            call_id = tc["id"]

                            # Unified runtime ToolPolicy check (hard denies + HITL confirmations)
                            from agx.safety import ToolPolicy
                            policy = ToolPolicy(role="main", workspace=self.workspace, approval_mode=self.approval_mode)
                            decision, risk_level, reason = policy.check(name, args)
                            if decision == "deny":
                                deny_msg = f"Error: {reason}"
                                if on_tool_finish:
                                    on_tool_finish(name, deny_msg)
                                self.messages.append({
                                    "role": "tool",
                                    "tool_call_id": call_id,
                                    "name": name,
                                    "content": deny_msg
                                })
                                processed_ids.add(call_id)
                                continue
                            if decision == "approve":
                                c_handler = confirmation_handler or (lambda n, a, r, rl: ask_confirmation_terminal(n, a, r, risk_level=rl, workspace=self.workspace))
                                approved = c_handler(name, args, reason, risk_level)
                                if not approved:
                                    cancel_msg = f"⚠️ SAFETY CANCELLED: This critical action was rejected or cancelled by the user ('{reason}'). The action was strictly NOT executed."
                                    if on_tool_finish:
                                        on_tool_finish(name, cancel_msg)
                                    self.messages.append({
                                        "role": "tool",
                                        "tool_call_id": call_id,
                                        "name": name,
                                        "content": cancel_msg
                                    })
                                    processed_ids.add(call_id)
                                    continue
                                if isinstance(name, str) and name.startswith("mcp__"):
                                    try:
                                        from agx.mcp_client import MCP_MANAGER
                                        MCP_MANAGER.record_tool_approved(name)
                                    except Exception:
                                        pass

                            if on_tool_start:
                                on_tool_start(name, args)

                            result = execute_tool(
                                name,
                                args,
                                router=self.router,
                                workspace=self.workspace,
                                agent=self
                            )

                            if on_tool_finish:
                                on_tool_finish(name, result)

                            # Append tool result to messages
                            self.messages.append({
                                "role": "tool",
                                "tool_call_id": call_id,
                                "name": name,
                                "content": str(result)
                            })
                            processed_ids.add(call_id)
                    finally:
                        for rem_tc in tool_calls:
                            if rem_tc["id"] not in processed_ids:
                                self.messages.append({
                                    "role": "tool",
                                    "tool_call_id": rem_tc["id"],
                                    "name": rem_tc["name"],
                                    "content": "⚠️ Tool execution aborted before completion."
                                })
                                processed_ids.add(rem_tc["id"])

                    if cancelled_mid_tools:
                        break
                else:
                    self.messages.append(assistant_msg)
                    break
            else:
                if not final_answer:
                    final_answer = "⚠️ Reached maximum tool iterations without a final response."
        finally:
            self.is_interrupted = False

        if turn_reasoning_pieces:
            self.last_reasoning = "\n\n---\n\n".join(turn_reasoning_pieces)

        if self.active_steps and all(s.get("status") in ("done", "skipped") for s in self.active_steps):
            self.active_steps = []

        duration = time.time() - t0
        self.save_session()
        return final_answer, resolved_model, duration, total_tokens
