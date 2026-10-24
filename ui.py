import os
import sys
import time
from typing import Optional
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.markdown import Markdown
from rich.text import Text
from rich.box import ROUNDED, HEAVY
from prompt_toolkit import PromptSession
from prompt_toolkit.history import FileHistory
from prompt_toolkit.auto_suggest import AutoSuggestFromHistory
from prompt_toolkit.completion import WordCompleter

from config import HISTORY_FILE, VERIFIED_CODING_MODELS
from symlinks import load_skills, get_system_rules

console = Console()

SLASH_COMMANDS = [
    "/help",
    "/model",
    "/models",
    "/skills",
    "/rules",
    "/clear",
    "/exit",
    "/quit"
]

def print_banner(active_model: str, workspace: str):
    skills = load_skills()
    skills_count = len(skills)
    
    banner_text = Text()
    banner_text.append("   ▲   ", style="bold cyan")
    banner_text.append("AGX TERMINAL AGENT\n", style="bold white")
    banner_text.append("       Antigravity Architecture (Nvidia NIM & Groq Hybrid)\n\n", style="dim white")
    
    banner_text.append("  • Active Model : ", style="bold green")
    banner_text.append(f"{active_model}\n", style="white")
    banner_text.append("  • Workspace    : ", style="bold green")
    banner_text.append(f"{workspace}\n", style="white")
    banner_text.append("  • Symlinks     : ", style="bold green")
    banner_text.append(f"{skills_count} Obsidian Skills, System Rules.md linked\n", style="white")
    banner_text.append("  • Type ", style="dim")
    banner_text.append("/help", style="bold yellow")
    banner_text.append(" for commands, ", style="dim")
    banner_text.append("/exit", style="bold yellow")
    banner_text.append(" or Ctrl+C to quit\n", style="dim")

    panel = Panel(
        banner_text,
        title="[bold cyan] Antigravity-X [/bold cyan]",
        subtitle="[dim]Zero-Cost Elite Coding Assistant[/dim]",
        border_style="cyan",
        box=ROUNDED,
        padding=(1, 2)
    )
    console.print(panel)

def print_help():
    table = Table(title="AGX Slash Commands", box=ROUNDED, border_style="cyan")
    table.add_column("Command", style="bold yellow", width=16)
    table.add_column("Description", style="white")
    
    table.add_row("/help", "Show this help table")
    table.add_row("/models", "List verified elite coding models (Nvidia NIM & Groq)")
    table.add_row("/model <id>", "Switch active model (e.g. /model groq:llama-3.3-70b-versatile)")
    table.add_row("/skills", "List all symlinked Obsidian agent skills")
    table.add_row("/rules", "View active persistent rules from Obsidian AI-Brain")
    table.add_row("/clear", "Clear terminal screen and reset conversation history")
    table.add_row("/exit, /quit", "Exit AGX session")
    console.print(table)

def print_models(current_model: str):
    table = Table(title="Verified Elite Coding Models (Strictly No 'Tırt' Models)", box=ROUNDED, border_style="green")
    table.add_column("Status", width=8, justify="center")
    table.add_column("Model ID", style="bold cyan")
    table.add_column("Provider", style="magenta")
    table.add_column("Params", style="yellow")
    table.add_column("Type", style="white")
    table.add_column("Features", style="dim")

    for m in VERIFIED_CODING_MODELS:
        status = "[bold green]ACTIVE[/bold green]" if m["id"] == current_model else "[dim]STANDBY[/dim]"
        table.add_row(
            status,
            m["id"],
            m["provider"].upper(),
            m["params"],
            m["type"],
            ", ".join(m["features"])
        )
    console.print(table)

def print_skills():
    skills = load_skills()
    table = Table(title=f"Symlinked Skills ({len(skills)} loaded from Obsidian)", box=ROUNDED, border_style="blue")
    table.add_column("Skill Name", style="bold cyan", width=26)
    table.add_column("Description", style="white")
    
    for s in skills:
        table.add_row(s["name"], s["description"][:80] + ("..." if len(s["description"]) > 80 else ""))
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

    def on_reasoning(self, chunk: str):
        if not self.in_reasoning:
            self.in_reasoning = True
            console.print("\n[dim cyan]╭─ Thinking ───────────────────────────────────────────╮[/dim cyan]")
        sys.stderr.write(f"\033[90m{chunk}\033[0m")
        sys.stderr.flush()
        self.reasoning_buffer += chunk

    def on_content(self, chunk: str):
        if self.in_reasoning:
            self.in_reasoning = False
            sys.stderr.write("\n\033[90m╰──────────────────────────────────────────────────────╯\033[0m\n\n")
            sys.stderr.flush()
        sys.stdout.write(chunk)
        sys.stdout.flush()
        self.content_buffer += chunk

    def on_tool_start(self, name: str, args: dict):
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

def create_prompt_session() -> PromptSession:
    completer = WordCompleter(SLASH_COMMANDS, ignore_case=True)
    return PromptSession(
        history=FileHistory(str(HISTORY_FILE)),
        auto_suggest=AutoSuggestFromHistory(),
        completer=completer
    )
