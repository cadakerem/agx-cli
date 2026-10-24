import sys
import time
import re
import shutil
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
    # Bold **text** -> vibrant warm yellow (#f1fa8c)
    escaped = re.sub(r'\*\*(.+?)\*\*', r'[bold #f1fa8c]\1[/bold #f1fa8c]', escaped)
    # Inline `code` -> crisp green (#50fa7b)
    escaped = re.sub(r'`([^`]+)`', r'[bold #50fa7b]\1[/bold #50fa7b]', escaped)
    return escaped

class MarkdownStreamer:
    """
    Real-time high-contrast ANSI Markdown streamer.
    Renders headers, code blocks, lists, and tables with vibrant,
    eye-pleasing Antigravity-grade typography (Dracula / OneDark palette).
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
            time.sleep(0.005)

    def _render_line(self, line: str):
        stripped = line.strip()

        # Check for code fence
        if stripped.startswith("```"):
            self.in_code_block = not self.in_code_block
            fence_lang = stripped[3:].strip()
            lang_label = f" ({fence_lang})" if fence_lang else ""
            self.console.print(f"[bold #6272a4]```{lang_label}[/bold #6272a4]")
            return

        # If inside a code block, highlight keywords and indentation
        if self.in_code_block:
            code_line = line.replace('[', '\\[').replace(']', '\\]')
            # Strings
            code_line = re.sub(r'("[^"]*"|\'[^\']*\')', r'[#f1fa8c]\1[/#f1fa8c]', code_line)
            # Syntax Keywords
            code_line = re.sub(
                r'\b(def|class|return|import|from|as|if|elif|else|for|while|try|except|with|async|await|const|let|var|function)\b',
                r'[bold #ff79c6]\1[/bold #ff79c6]',
                code_line
            )
            # Comments
            code_line = re.sub(r'(#.*$|//.*$)', r'[#6272a4]\1[/#6272a4]', code_line)
            try:
                self.console.print(f"  {code_line}")
            except Exception:
                self.console.print(line)
            return

        # Empty lines
        if not stripped:
            sys.stdout.write("\n")
            sys.stdout.flush()
            return

        # Horizontal Divider (--- or ***)
        if stripped in ["---", "***", "___"]:
            cols = shutil.get_terminal_size().columns
            divider_len = max(20, min(80, cols - 4))
            self.console.print(f"[#44475a]{'─' * divider_len}[/#44475a]")
            return

        # Markdown Headings
        if line.startswith("# "):
            self.console.print(f"\n[bold #bd93f9]{line}[/bold #bd93f9]")
        elif line.startswith("## "):
            self.console.print(f"\n[bold #8be9fd]{line}[/bold #8be9fd]")
        elif line.startswith("### "):
            self.console.print(f"[bold #50fa7b]{line}[/bold #50fa7b]")

        # Table rows
        elif stripped.startswith("|"):
            if re.match(r'^\|[\s\-:|]+\|$', stripped):
                # Header divider row
                self.console.print(f"[#6272a4]{stripped}[/#6272a4]")
            else:
                formatted = format_inline_markup(stripped)
                # Style pipe separators distinctly from text
                table_row = formatted.replace("|", "[bold #6272a4]|[/bold #6272a4]")
                self.console.print(f"[#f8f8f2]{table_row}[/#f8f8f2]")

        # Lists (bullets with nested indentation)
        elif re.match(r'^\s*[-*•]\s+', line):
            m = re.match(r'^(\s*)[-*•]\s+(.*)', line)
            if m:
                indent, rest = m.group(1), m.group(2)
                formatted = format_inline_markup(rest)
                # Level 1 bullet: cyan, Level 2+ bullet: green
                bullet_color = "#50fa7b" if len(indent) >= 2 else "#8be9fd"
                self.console.print(f"{indent}[bold {bullet_color}]•[/bold {bullet_color}] [#f8f8f2]{formatted}[/#f8f8f2]")
            else:
                formatted = format_inline_markup(line)
                self.console.print(f"[#f8f8f2]{formatted}[/#f8f8f2]")

        # Numbered lists
        elif re.match(r'^\s*\d+\.\s+', line):
            m = re.match(r'^(\s*)(\d+\.)\s+(.*)', line)
            if m:
                indent, num, rest = m.group(1), m.group(2), m.group(3)
                formatted = format_inline_markup(rest)
                self.console.print(f"{indent}[bold #8be9fd]{num}[/bold #8be9fd] [#f8f8f2]{formatted}[/#f8f8f2]")
            else:
                formatted = format_inline_markup(line)
                self.console.print(f"[#f8f8f2]{formatted}[/#f8f8f2]")

        # Blockquotes
        elif stripped.startswith(">"):
            rest = stripped[1:].strip()
            formatted = format_inline_markup(rest)
            self.console.print(f"  [bold #8be9fd]│[/bold #8be9fd] [italic #e6edf3]{formatted}[/italic #e6edf3]")

        # Normal prose
        else:
            formatted = format_inline_markup(line)
            self.console.print(f"[#f8f8f2]{formatted}[/#f8f8f2]")

    def flush(self):
        if self.line_buffer:
            self._render_line(self.line_buffer)
            self.line_buffer = ""
        sys.stdout.flush()
