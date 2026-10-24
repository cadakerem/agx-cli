import os
import sys
import time
import re
import shutil
import threading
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
from prompt_toolkit.filters import to_filter

from config import HISTORY_FILE, VERIFIED_CODING_MODELS
from symlinks import load_skills, get_system_rules
from usage import TRACKER
from pacer import MarkdownStreamer

# Ensure UTF-8 on Windows Console
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')
if hasattr(sys.stderr, 'reconfigure'):
    sys.stderr.reconfigure(encoding='utf-8')

console = Console(color_system="auto", legacy_windows=False)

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
        self.thought_start_time: Optional[float] = None
        self.tool_start_time: float = 0
        self.current_tool_name: str = ""
        self.current_tool_detail: str = ""
        
        self.thinking_live: Optional[Live] = None
        self.thinking_stop_event = threading.Event()
        self.thinking_thread: Optional[threading.Thread] = None
        
        self.tool_live: Optional[Live] = None
        self.tool_stop_event = threading.Event()
        self.tool_thread: Optional[threading.Thread] = None
        
        self.streamer = MarkdownStreamer(console)

    def on_route_selected(self, model_id: str, reason: str):
        # Model is shown on the bottom status toolbar; keep terminal stream clean
        pass

    def start_thinking(self):
        """Called immediately when router initiates inference to prevent any frozen screen."""
        self.thought_start_time = time.time()
        self.thinking_stop_event.clear()
        
        # Initial transient thinking indicator with live ticker
        self.thinking_live = Live(
            Text.from_markup("[bold #6272a4]●[/bold #6272a4] [bold #e5c07b]Thinking...[/bold #e5c07b] [dim](0.0s)[/dim]"),
            console=console,
            refresh_per_second=10,
            transient=True
        )
        self.thinking_live.start()

        def ticker():
            while not self.thinking_stop_event.is_set():
                if self.thought_start_time and not self.reasoning_buffer:
                    elapsed = time.time() - self.thought_start_time
                    if self.thinking_live:
                        try:
                            self.thinking_live.update(
                                Text.from_markup(f"[bold #6272a4]●[/bold #6272a4] [bold #e5c07b]Thinking...[/bold #e5c07b] [dim]({elapsed:.1f}s)[/dim]")
                            )
                        except Exception:
                            pass
                time.sleep(0.1)

        self.thinking_thread = threading.Thread(target=ticker, daemon=True)
        self.thinking_thread.start()

    def _flush_thought(self):
        self.thinking_stop_event.set()
        if self.thinking_thread:
            self.thinking_thread.join(timeout=0.2)
            self.thinking_thread = None

        if self.thinking_live is not None:
            try:
                self.thinking_live.stop()
            except Exception:
                pass
            self.thinking_live = None

        if self.thought_start_time is not None:
            duration = max(0.1, time.time() - self.thought_start_time)
            console.print(f"[bold #6272a4]●[/bold #6272a4] [bold #e5c07b]Thought[/bold #e5c07b] [dim]for {duration:.1f}s[/dim]")
            self.reasoning_buffer = ""
            self.thought_start_time = None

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
        self._flush_thought()

        clean_chunk = re.sub(r'(\d)[\uFE0E\uFE0F]?\u20E3', r'\1.', chunk)
        self.content_buffer += clean_chunk
        self.streamer.write_chunk(clean_chunk)

    def on_tool_start(self, name: str, args: dict):
        self._flush_thought()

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
        else:
            verb = "Running"
            raw_detail = name

        short_detail = raw_detail.strip().replace("\n", " ")
        if len(short_detail) > 75:
            short_detail = short_detail[:72] + "..."
        self.current_tool_detail = short_detail

        self.tool_stop_event.clear()

        # Display orange live running status in that lower space while script is executing
        self.tool_live = Live(
            Text.from_markup(f"[bold #ffb86c]● {verb}[/bold #ffb86c] [white]{short_detail}[/white]"),
            console=console,
            refresh_per_second=10,
            transient=True
        )
        self.tool_live.start()

        def ticker():
            while not self.tool_stop_event.is_set():
                elapsed = time.time() - self.tool_start_time
                if self.tool_live:
                    try:
                        self.tool_live.update(
                            Text.from_markup(f"[bold #ffb86c]● {verb}[/bold #ffb86c] [white]{short_detail}[/white] [dim]({elapsed:.1f}s)[/dim]")
                        )
                    except Exception:
                        pass
                time.sleep(0.1)

        self.tool_thread = threading.Thread(target=ticker, daemon=True)
        self.tool_thread.start()

    def on_tool_finish(self, name: str, result: str):
        self.tool_stop_event.set()
        if self.tool_thread:
            self.tool_thread.join(timeout=0.3)
            self.tool_thread = None

        if self.tool_live:
            try:
                self.tool_live.stop()
            except Exception:
                pass
            self.tool_live = None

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
        else:
            dot_color = "bold green"
            verb = "Done"

        console.print(f"[{dot_color}]●[/{dot_color}] [bold #e5c07b]{verb}[/bold #e5c07b] [dim]{detail} ({duration:.1f}s)[/dim]")

        # If tool returned an explicit error, show a brief dim red hint
        lines = result.strip().splitlines()
        first_line = lines[0] if lines else ""
        if first_line.lower().startswith("error:"):
            console.print(f"  [dim red]{first_line[:85]}[/dim red]")

    def finish_turn(self):
        self._flush_thought()
        
        self.tool_stop_event.set()
        if self.tool_thread:
            self.tool_thread.join(timeout=0.2)
            self.tool_thread = None

        if self.tool_live:
            try:
                self.tool_live.stop()
            except Exception:
                pass
            self.tool_live = None

        self.streamer.flush()
        sys.stdout.write("\n")
        sys.stdout.flush()

def create_prompt_session(get_bottom_toolbar: Optional[Callable] = None) -> PromptSession:
    # Explicit noreverse prevents white background strip on Windows terminal
    style = Style.from_dict({
        "prompt": "bold #00d7ff",
        "bottom-toolbar": "noreverse bg:default fg:default",
        "bottom-toolbar.text": "noreverse bg:default fg:default",
    })
    session = PromptSession(
        history=FileHistory(str(HISTORY_FILE)),
        auto_suggest=AutoSuggestFromHistory(),
        completer=SlashCompleter(),
        bottom_toolbar=get_bottom_toolbar,
        reserve_space_for_menu=0,
        style=style
    )
    # Prevent default buffer window from expanding to the full terminal height,
    # ensuring the toolbar sits snugly inline right under the prompt!
    try:
        win = session.layout.container.children[0].content.children[1].content
        win.dont_extend_height = to_filter(True)
    except Exception:
        pass

    return session
