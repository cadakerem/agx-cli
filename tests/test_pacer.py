"""
test_pacer.py - Unit Tests for MarkdownStreamer and ANSI inline markup formatting.
"""

import unittest
from io import StringIO
from rich.console import Console
from agx.pacer import format_inline_markup, MarkdownStreamer

class TestMarkdownStreamer(unittest.TestCase):
    def test_format_inline_markup_bold_and_code(self):
        line = "Here is **bold text** and `code text`."
        formatted = format_inline_markup(line)
        self.assertIn("[bold #f1fa8c]bold text[/bold #f1fa8c]", formatted)
        self.assertIn("[bold #50fa7b]code text[/bold #50fa7b]", formatted)

    def test_format_inline_markup_escapes_brackets(self):
        line = "Array index [0] and [key]"
        formatted = format_inline_markup(line)
        self.assertIn("\\[0\\]", formatted)
        self.assertIn("\\[key\\]", formatted)

    def test_streamer_code_block_toggle_and_syntax(self):
        buf = StringIO()
        test_console = Console(file=buf, force_terminal=False, width=80)
        streamer = MarkdownStreamer(target_console=test_console)

        self.assertFalse(streamer.in_code_block)
        streamer.write_chunk("```python\n")
        self.assertTrue(streamer.in_code_block)

        streamer.write_chunk("def hello():\n    return 'world'\n")
        self.assertTrue(streamer.in_code_block)

        streamer.write_chunk("```\n")
        self.assertFalse(streamer.in_code_block)

        output = buf.getvalue()
        self.assertIn("``` (python)", output)

    def test_streamer_headings_and_divider(self):
        buf = StringIO()
        test_console = Console(file=buf, force_terminal=False, width=80)
        streamer = MarkdownStreamer(target_console=test_console)

        streamer.write_chunk("# Title Heading\n")
        streamer.write_chunk("## Subheading\n")
        streamer.write_chunk("---\n")

        output = buf.getvalue()
        self.assertIn("Title Heading", output)
        self.assertIn("Subheading", output)
        self.assertIn("─", output)

if __name__ == "__main__":
    unittest.main()
