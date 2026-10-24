import sys
import time
import re
from typing import Optional
from rich.console import Console
from rich.text import Text

# Ensure UTF-8 on Windows
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')

console = Console(legacy_windows=False)

def format_inline_markup(line: str) -> str:
    # Escape brackets that are not markup
    escaped = line.replace('[', '\\[').replace(']', '\\]')
    # Bold **text** -> warm yellow
    escaped = re.sub(r'\*\*(.+?)\*\*', r'[bold #e5c07b]\1[/bold #e5c07b]', escaped)
    # Inline `code` -> cyan
    escaped = re.sub(r'`([^`]+)`', r'[bold cyan]\1[/bold cyan]', escaped)
    return escaped

class MarkdownStreamer:
    """
    Real-time ANSI-colored Markdown streamer.
    Parses and styles headers, bold words, inline code, code blocks, tables,
    and lists on the fly without monochrome walls of text or screen-flickering.
    """
    def __init__(self, target_console: Optional[Console] = None):
        self.console = target_console or console
        self.line_buffer = ""
        self.in_code_block = False

    def write_chunk(self, chunk: str):
        if not chunk:
            return

        self.line_buffer += chunk

        while "\n" in self.line_buffer:
            line, self.line_buffer = self.line_buffer.split("\n", 1)
            self._render_line(line)
            time.sleep(0.008)

    def _render_line(self, line: str):
        stripped = line.strip()

        # Check for code fence
        if stripped.startswith("```"):
            self.in_code_block = not self.in_code_block
            self.console.print(f"[dim cyan]{line}[/dim cyan]")
            return

        # If inside a code block, highlight python/bash syntax keywords
        if self.in_code_block:
            code_line = line.replace('[', '\\[').replace(']', '\\]')
            code_line = re.sub(
                r'\b(def|class|return|import|from|as|if|elif|else|for|while|try|except|with|async|await|const|let|var|function)\b',
                r'[bold magenta]\1[/bold magenta]',
                code_line
            )
            code_line = re.sub(r'(#.*$|//.*$)', r'[dim]\1[/dim]', code_line)
            try:
                self.console.print(Text.from_markup(code_line))
            except Exception:
                self.console.print(line)
            return

        # Empty lines
        if not stripped:
            sys.stdout.write("\n")
            sys.stdout.flush()
            return

        # Markdown Headings
        if line.startswith("# "):
            self.console.print(f"[bold cyan]{line}[/bold cyan]")
        elif line.startswith("## "):
            self.console.print(f"[bold #61afef]{line}[/bold #61afef]")
        elif line.startswith("### "):
            self.console.print(f"[bold #e5c07b]{line}[/bold #e5c07b]")
        # Table rows
        elif stripped.startswith("|"):
            formatted = format_inline_markup(line)
            try:
                self.console.print(f"[dim cyan]{formatted}[/dim cyan]")
            except Exception:
                self.console.print(line)
        # Lists (bullets and numbers)
        elif re.match(r'^\s*[-*•]\s+', line):
            indent_match = re.match(r'^(\s*)', line)
            indent = indent_match.group(1) if indent_match else ""
            rest = line.strip()[1:].strip()
            formatted = format_inline_markup(rest)
            try:
                self.console.print(f"{indent}[cyan]•[/cyan] {Text.from_markup(formatted)}")
            except Exception:
                self.console.print(f"{indent}• {rest}")
        elif re.match(r'^\s*\d+\.\s+', line):
            num_match = re.match(r'^(\s*\d+\.)\s+(.*)', line)
            if num_match:
                prefix = num_match.group(1)
                rest = num_match.group(2)
                formatted = format_inline_markup(rest)
                try:
                    self.console.print(f"[bold cyan]{prefix}[/bold cyan] {Text.from_markup(formatted)}")
                except Exception:
                    self.console.print(line)
            else:
                self.console.print(line)
        # Blockquotes
        elif stripped.startswith(">"):
            rest = stripped[1:].strip()
            formatted = format_inline_markup(rest)
            try:
                self.console.print(f"  [dim cyan]│[/dim cyan] [italic]{Text.from_markup(formatted)}[/italic]")
            except Exception:
                self.console.print(f"  │ {rest}")
        # Normal prose
        else:
            formatted = format_inline_markup(line)
            try:
                self.console.print(Text.from_markup(formatted))
            except Exception:
                self.console.print(line)

    def flush(self):
        if self.line_buffer:
            self._render_line(self.line_buffer)
            self.line_buffer = ""
        sys.stdout.flush()
