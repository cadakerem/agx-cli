import sys
import time
import re
import shutil
from typing import Optional, List
from rich.console import Console
from rich.markup import escape as rich_escape
from rich.table import Table
from rich.box import ROUNDED
from rich.text import Text

# Ensure UTF-8 on Windows
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')

console = Console(legacy_windows=False)

_INLINE_TOKEN_RE = re.compile(
    r'`([^`]+)`'
    r'|\[([^\]]+)\]\((https?://[^)\s]+)\)'
    r'|\*\*(.+?)\*\*'
)

_CODE_TOKEN_RE = re.compile(
    r'(?P<comment>#.*$|//.*$)'
    r'|(?P<string>"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\')'
    r'|(?P<keyword>\b(?:def|class|return|import|from|as|if|elif|else|for|while|try|except|finally|raise|with|async|await|const|let|var|function|yield|lambda|pass|break|continue|True|False|None)\b)'
)

def _escape_plain_legacy(text: str) -> str:
    return text.replace('[', '\\[').replace(']', '\\]')

def _format_inline(line: str, escape_closing_brackets: bool = True) -> str:
    """Single-pass inline Markdown formatter that protects inline code from bold/link rewriting."""
    out: list[str] = []
    pos = 0
    esc = _escape_plain_legacy if escape_closing_brackets else rich_escape
    for m in _INLINE_TOKEN_RE.finditer(line):
        if m.start() > pos:
            out.append(esc(line[pos:m.start()]))
        if m.group(1) is not None:
            out.append(f"[bold #50fa7b]{esc(m.group(1))}[/bold #50fa7b]")
        elif m.group(2) is not None and m.group(3) is not None:
            label = esc(m.group(2))
            url = m.group(3)
            out.append(f"[underline #8be9fd][link={url}]{label}[/link][/underline #8be9fd]")
        elif m.group(4) is not None:
            out.append(f"[bold #f1fa8c]{esc(m.group(4))}[/bold #f1fa8c]")
        pos = m.end()
    if pos < len(line):
        out.append(esc(line[pos:]))
    return "".join(out)

def format_inline_markup(line: str) -> str:
    return _format_inline(line, escape_closing_brackets=True)

def _highlight_code_line(line: str) -> str:
    """Single-pass syntax highlighter so Rich color tags are never re-matched by comment/keyword regexes."""
    out: list[str] = []
    pos = 0
    for m in _CODE_TOKEN_RE.finditer(line):
        if m.start() > pos:
            out.append(rich_escape(line[pos:m.start()]))
        token = rich_escape(m.group(0))
        if m.group("comment") is not None:
            out.append(f"[#6272a4]{token}[/#6272a4]")
        elif m.group("string") is not None:
            out.append(f"[#f1fa8c]{token}[/#f1fa8c]")
        elif m.group("keyword") is not None:
            out.append(f"[bold #ff79c6]{token}[/bold #ff79c6]")
        pos = m.end()
    if pos < len(line):
        out.append(rich_escape(line[pos:]))
    return "".join(out)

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
        self._table_buffer: List[str] = []

    def write_chunk(self, chunk: str):
        if not chunk:
            return

        self.line_buffer += chunk

        while "\n" in self.line_buffer:
            line, self.line_buffer = self.line_buffer.split("\n", 1)
            self._render_line(line)
            time.sleep(0.005)

    def _flush_table(self):
        if not self._table_buffer:
            return
        rows = self._table_buffer
        self._table_buffer = []

        parsed_rows: List[List[str]] = []
        has_separator = False
        for raw in rows:
            cells = [c.strip() for c in raw.strip().strip("|").split("|")]
            if all(re.match(r'^:?-{2,}:?$', c or "--") for c in cells) and any("-" in c for c in cells):
                has_separator = True
                continue
            parsed_rows.append(cells)

        if not parsed_rows:
            for raw in rows:
                self.console.print(f"[#f8f8f2]{format_inline_markup(raw.strip())}[/#f8f8f2]")
            return

        col_count = max(len(r) for r in parsed_rows)
        table = Table(box=ROUNDED, border_style="#6272a4", show_header=has_separator, header_style="bold #8be9fd")
        headers = parsed_rows[0] if has_separator else [f"Col {i+1}" for i in range(col_count)]
        for i in range(col_count):
            hdr = _format_inline(headers[i], escape_closing_brackets=False) if i < len(headers) else ""
            table.add_column(hdr, style="#f8f8f2", overflow="fold")

        body_rows = parsed_rows[1:] if has_separator else parsed_rows
        for r in body_rows:
            padded = [_format_inline(r[i], escape_closing_brackets=False) if i < len(r) else "" for i in range(col_count)]
            table.add_row(*padded)

        self.console.print(table)

    def _render_line(self, line: str):
        stripped = line.strip()

        # Check for code fence
        if stripped.startswith("```"):
            self._flush_table()
            self.in_code_block = not self.in_code_block
            fence_lang = stripped[3:].strip()
            lang_label = f" ({fence_lang})" if fence_lang else ""
            self.console.print(f"[bold #6272a4]```{lang_label}[/bold #6272a4]")
            return

        # If inside a code block, highlight keywords and indentation cleanly in one pass
        if self.in_code_block:
            code_line = _highlight_code_line(line)
            try:
                self.console.print(f"  {code_line}")
            except Exception:
                self.console.print(Text(f"  {line}"))
            return

        # Buffer consecutive Markdown table rows for aligned rendering
        if stripped.startswith("|") and "|" in stripped[1:]:
            self._table_buffer.append(line)
            return
        elif self._table_buffer:
            self._flush_table()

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

        # Clean typographic Markdown Headings (strips raw '#' prefix like Antigravity 1.5.12+)
        if line.startswith("# "):
            heading = _format_inline(line[2:].strip(), escape_closing_brackets=False)
            self.console.print(f"\n[bold underline #bd93f9]{heading}[/bold underline #bd93f9]")
        elif line.startswith("## "):
            heading = _format_inline(line[3:].strip(), escape_closing_brackets=False)
            self.console.print(f"\n[bold #8be9fd]{heading}[/bold #8be9fd]")
        elif line.startswith("### "):
            heading = _format_inline(line[4:].strip(), escape_closing_brackets=False)
            self.console.print(f"[bold #50fa7b]{heading}[/bold #50fa7b]")
        elif line.startswith("#### "):
            heading = _format_inline(line[5:].strip(), escape_closing_brackets=False)
            self.console.print(f"[bold italic #ffb86c]{heading}[/bold italic #ffb86c]")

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
        self._flush_table()
        sys.stdout.flush()
