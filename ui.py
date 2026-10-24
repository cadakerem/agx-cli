import os
import sys
import time
import re
import shutil
from typing import Optional, Callable
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.markdown import Markdown
from rich.text import Text
from rich.box import ROUNDED
from rich.live import Live
from prompt_toolkit import PromptSession
from prompt_toolkit.history import FileHistory
from prompt_toolkit.auto_suggest import AutoSuggestFromHistory
from prompt_toolkit.completion import Completer, Completion
from prompt_toolkit.formatted_text import HTML
from prompt_toolkit.styles import Style

from config import HISTORY_FILE, VERIFIED_CODING_MODELS
from symlinks import load_skills, get_system_rules
from usage import TRACKER
from pacer import SmoothPacer

# Ensure UTF-8 on Windows Console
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
    Only activates when the user explicitly starts typing with '/'.
    Never pops up during normal chat or code entry.
    """
    def get_completions(self, document, complete_event):
        text = document.text_before_cursor
        if text.startswith("/"):
            for cmd in SLASH_COMMANDS:
                if cmd.startswith(text.lower()):
                    yield Completion(cmd, start_position=-len(text))

def print_banner(active_model: str, workspace: str):
    skills = load_skills()
    console.print(f"[bold cyan]▲ Antigravity-X[/bold cyan] [dim](agy-free) • {len(skills)} skills • AI-Brain active • Type /help[/dim]\n")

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
    console.print("[dim]Tip: Use '/model auto' for task-based routing, or '/model <id>' to pin a model.[/dim]")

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
        self.tool_start_time = 0
        self.thinking_live: Optional[Live] = None
        self.pacer = SmoothPacer()

    def on_route_selected(self, model_id: str, reason: str):
        # Model is shown on the bottom status toolbar; keep terminal stream clean
        pass

    def on_reasoning(self, chunk: str):
        clean_chunk = re.sub(r'(\d)[\uFE0E\uFE0F]?\u20E3', r'\1.', chunk)
        self.reasoning_buffer += clean_chunk
        
        panel = Panel(
            Text(self.reasoning_buffer, style="dim white"),
            title="[dim cyan]Thinking[/dim cyan]",
            title_align="left",
            border_style="dim cyan",
            box=ROUNDED
        )

        if self.thinking_live is None:
            self.thinking_live = Live(
                panel,
                console=console,
                transient=True,
                refresh_per_second=12,
                vertical_overflow="crop"
            )
            self.thinking_live.start()
        else:
            self.thinking_live.update(panel)

    def on_content(self, chunk: str):
        # The thinking panel MUST vanish the moment real content starts streaming
        if self.thinking_live is not None:
            try:
                self.thinking_live.stop()
            except Exception:
                pass
            self.thinking_live = None

        clean_chunk = re.sub(r'(\d)[\uFE0E\uFE0F]?\u20E3', r'\1.', chunk)
        self.content_buffer += clean_chunk
        self.pacer.write_smooth(clean_chunk)

    def on_tool_start(self, name: str, args: dict):
        if self.thinking_live is not None:
            try:
                self.thinking_live.stop()
            except Exception:
                pass
            self.thinking_live = None

        self.tool_start_time = time.time()
        import json
        args_str = json.dumps(args, ensure_ascii=False)
        if len(args_str) > 70:
            args_str = args_str[:67] + "..."
        console.print(f"[dim cyan]⚡ [tool] {name}[/dim cyan] [dim]{args_str}[/dim]")

    def on_tool_finish(self, name: str, result: str):
        duration = time.time() - self.tool_start_time
        lines = result.strip().splitlines()
        first_line = lines[0] if lines else "Done"
        if len(first_line) > 65:
            first_line = first_line[:62] + "..."
        console.print(f"[dim green]✔ [tool] {name} ({duration:.2f}s) -> {first_line}[/dim green]")

    def finish_turn(self):
        if self.thinking_live is not None:
            try:
                self.thinking_live.stop()
            except Exception:
                pass
            self.thinking_live = None

        sys.stdout.write("\n\n")
        sys.stdout.flush()

def create_prompt_session(get_bottom_toolbar: Optional[Callable] = None) -> PromptSession:
    style = Style.from_dict({
        "prompt": "bold #00d7ff",
        "bottom-toolbar": "bg:default default",
    })
    return PromptSession(
        history=FileHistory(str(HISTORY_FILE)),
        auto_suggest=AutoSuggestFromHistory(),
        completer=SlashCompleter(),
        bottom_toolbar=get_bottom_toolbar,
        style=style
    )
