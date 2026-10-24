import os
import sys
import time
import re
from datetime import datetime
from typing import Optional
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.markdown import Markdown
from rich.text import Text
from rich.box import ROUNDED, MINIMAL
from rich.live import Live
from prompt_toolkit import PromptSession
from prompt_toolkit.history import FileHistory
from prompt_toolkit.auto_suggest import AutoSuggestFromHistory
from prompt_toolkit.completion import Completer, Completion
from prompt_toolkit.styles import Style

from config import HISTORY_FILE, VERIFIED_CODING_MODELS
from symlinks import load_skills, get_system_rules
from usage import TRACKER
from pacer import SmoothPacer

# Always enforce UTF-8 on Windows Console
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')
if hasattr(sys.stderr, 'reconfigure'):
    sys.stderr.reconfigure(encoding='utf-8')

console = Console(color_system="auto")

SLASH_COMMANDS = [
    "/help",
    "/usage",
    "/model",
    "/models",
    "/skills",
    "/rules",
    "/clear",
    "/exit",
    "/quit"
]

class SlashCompleter(Completer):
    """
    STRICT COMPLETER: Only triggers when the user explicitly starts typing with '/'.
    Prevents the annoying autocomplete box from popping up during normal typing or chat.
    """
    def get_completions(self, document, complete_event):
        text = document.text_before_cursor
        if text.startswith("/"):
            for cmd in SLASH_COMMANDS:
                if cmd.startswith(text.lower()):
                    yield Completion(cmd, start_position=-len(text))

def print_banner(active_model: str, workspace: str):
    skills = load_skills()
    skills_count = len(skills)
    
    console.print()
    console.print("[bold cyan]▲ Antigravity-X (agy-free)[/bold cyan] [dim]•[/dim] [bold white]Local & Cloud Autonomous Coding Assistant[/bold white]")
    console.print(f"[dim]• Active Routing :[/dim] [bold green]{active_model}[/bold green] [dim](Smart Intent Router: Nvidia 550B & Groq 120B)[/dim]")
    console.print(f"[dim]• Workspace      :[/dim] [white]{workspace}[/white]")
    console.print(f"[dim]• Symlinks       :[/dim] [cyan]{skills_count} Obsidian Skills[/cyan] [dim]•[/dim] [yellow]AI-Brain/Rules.md[/yellow] [green]Linked[/green]")
    console.print("[dim]• Type[/dim] [bold yellow]/help[/bold yellow] [dim]for commands,[/dim] [bold yellow]/usage[/bold yellow] [dim]for live rate limits,[/dim] [bold yellow]/exit[/bold yellow] [dim]to quit[/dim]")
    console.print("[dim]─────────────────────────────────────────────────────────────────────────────────────────[/dim]")

def print_help():
    table = Table(title="[bold cyan]Antigravity-X Slash Commands[/bold cyan]", box=ROUNDED, border_style="cyan")
    table.add_column("Command", style="bold yellow", width=18)
    table.add_column("Description", style="white")
    
    table.add_row("/help", "Show this help table")
    table.add_row("/usage", "View live Groq & Nvidia API rate limits, tokens, and daily quota")
    table.add_row("/models", "List verified elite coding models (Strictly NO 'tırt' models)")
    table.add_row("/model <id>", "Switch active model (e.g. /model auto, /model openai/gpt-oss-120b)")
    table.add_row("/skills", "List all symlinked Obsidian agent skills")
    table.add_row("/rules", "View active persistent rules from Obsidian AI-Brain")
    table.add_row("/clear", "Clear terminal screen and reset conversation history")
    table.add_row("/exit, /quit", "Exit AGX session")
    console.print(table)

def print_models(current_model: str):
    table = Table(title="[bold green]Verified Elite Models (Strictly No 'Tırt' Models)[/bold green]", box=ROUNDED, border_style="green")
    table.add_column("Status", width=8, justify="center")
    table.add_column("Model ID", style="bold cyan")
    table.add_column("Provider", style="magenta")
    table.add_column("Params", style="yellow")
    table.add_column("Type", style="white")
    table.add_column("Speed & Features", style="dim")

    for m in VERIFIED_CODING_MODELS:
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
    console.print("[dim]Tip: Use '/model auto' for intelligent task-based routing, or '/model <id>' to pin a model.[/dim]")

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

class UIStreamHandler:
    def __init__(self):
        self.reasoning_buffer = ""
        self.content_buffer = ""
        self.in_reasoning = False
        self.tool_start_time = 0
        self.live: Optional[Live] = None
        self.pacer = SmoothPacer(target_stream=sys.stdout)

    def on_route_selected(self, model_id: str, reason: str):
        provider = "NVIDIA NIM" if "nvidia" in model_id.lower() else "GROQ LPU"
        console.print(f"\n[dim cyan]⚡ [Smart Router][/dim cyan] [dim white]{reason} ➔ [/dim white][bold cyan]{model_id}[/bold cyan] [dim]({provider})[/dim]")

    def on_reasoning(self, chunk: str):
        if not self.in_reasoning:
            self.in_reasoning = True
            console.print("\n[dim cyan]╭─ Thinking ───────────────────────────────────────────╮[/dim cyan]")
        
        # Normalize any combining keycap characters
        clean_chunk = re.sub(r'(\d)[\uFE0E\uFE0F]?\u20E3', r'\1.', chunk)
        sys.stderr.write(f"\033[90m{clean_chunk}\033[0m")
        sys.stderr.flush()
        self.reasoning_buffer += clean_chunk

    def on_content(self, chunk: str):
        if self.in_reasoning:
            self.in_reasoning = False
            sys.stderr.write("\n\033[90m╰──────────────────────────────────────────────────────╯\033[0m\n\n")
            sys.stderr.flush()

        # Sanitize any compound emoji keycaps that glitch Windows fonts
        clean_chunk = re.sub(r'(\d)[\uFE0E\uFE0F]?\u20E3', r'\1.', chunk)
        self.content_buffer += clean_chunk

        # Start live markdown container if not started
        if self.live is None:
            self.live = Live(
                Markdown(self.content_buffer, code_theme="monokai"),
                console=console,
                refresh_per_second=15,
                vertical_overflow="visible"
            )
            self.live.start()
        else:
            self.live.update(Markdown(self.content_buffer, code_theme="monokai"))

    def stop_live(self):
        if self.live is not None:
            try:
                self.live.update(Markdown(self.content_buffer, code_theme="monokai"))
                self.live.stop()
            except Exception:
                pass
            self.live = None

    def on_tool_start(self, name: str, args: dict):
        self.stop_live()
        self.tool_start_time = time.time()
        import json
        args_str = json.dumps(args, ensure_ascii=False)
        if len(args_str) > 100:
            args_str = args_str[:97] + "..."
        console.print(f"\n[bold yellow]⚡ [Tool Call][/bold yellow] [bold cyan]{name}[/bold cyan] [dim]{args_str}[/dim]")

    def on_tool_finish(self, name: str, result: str):
        duration = time.time() - self.tool_start_time
        lines = result.strip().splitlines()
        first_line = lines[0] if lines else "Empty output"
        if len(first_line) > 80:
            first_line = first_line[:77] + "..."
        summary = f"({len(lines)} lines, {duration:.2f}s) -> {first_line}"
        console.print(f"  [bold green]✔[/bold green] [dim]{name} finished: {summary}[/dim]\n")

    def print_turn_metrics(self, model_id: str, duration: float, tokens: int):
        self.stop_live()
        now_str = datetime.now().strftime("%H:%M:%S")
        provider = "Nvidia Cloud" if "nvidia" in model_id.lower() else "Groq LPU"
        console.print(
            f"\n[dim]⚡ Cooked in {duration:.1f}s • ~{tokens} tokens ({provider} • {model_id.split('/')[-1]}) • done {now_str}[/dim]\n"
        )

def create_prompt_session() -> PromptSession:
    # Uses STRICT SlashCompleter: never triggers on normal text
    style = Style.from_dict({
        "prompt": "bold #00f0ff",
    })
    return PromptSession(
        history=FileHistory(str(HISTORY_FILE)),
        auto_suggest=AutoSuggestFromHistory(),
        completer=SlashCompleter(),
        style=style
    )
