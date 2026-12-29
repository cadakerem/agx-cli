"""
test_phase1_ui_fixes.py - Regression tests for Issue #107 (Phase 1 AGX UI, concurrency & pacer fixes).
"""

import io
import os
import re
import sys
import time
import shutil
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock

sys.path.insert(0, str(Path(__file__).parent))

from rich.console import Console
from prompt_toolkit.document import Document
from prompt_toolkit.input import DummyInput
from prompt_toolkit.output.vt100 import Vt100_Output
from prompt_toolkit.application.current import create_app_session
from prompt_toolkit.patch_stdout import StdoutProxy

from agx.agent import Agent
from agx.router import LLMRouter
from agx.cli import make_toolbar, handle_slash_command
from agx.ui import (
    UIStreamHandler,
    SLASH_ALIASES,
    AGXCompleter,
    print_help,
    create_prompt_session,
)
from agx.pacer import MarkdownStreamer, format_inline_markup


class TestPhase1UIFixes(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def test_pulse_does_not_write_partial_carriage_return_to_stdout_proxy(self):
        """When patch_stdout (StdoutProxy) is active, pulse threads must NOT write \\r\\033[K without \\n."""
        buf = io.StringIO()
        out = Vt100_Output(buf, lambda: (24, 100))

        with create_app_session(output=out):
            with StdoutProxy(sleep_between_writes=0.01, raw=True) as proxy:
                orig_stdout = sys.stdout
                sys.stdout = proxy
                try:
                    handler = UIStreamHandler()
                    handler.start_thinking()
                    time.sleep(0.22)
                    status_while_thinking = handler.get_live_status()
                    self.assertIn("Thinking...", status_while_thinking)

                    handler.on_tool_start("read_file", {"path": "cli.py"})
                    time.sleep(0.22)
                    status_while_tool = handler.get_live_status()
                    self.assertIn("Reading file", status_while_tool)

                    handler.on_tool_finish("read_file", "ok")
                    handler.finish_turn()
                    self.assertEqual(handler.get_live_status(), "")
                finally:
                    sys.stdout = orig_stdout

        emitted = buf.getvalue()
        plain_emitted = re.sub(r"\x1b\[[0-9;?]*[a-zA-Z]", "", emitted)
        self.assertNotIn("\r\033[K", emitted)
        self.assertNotIn("Thinking...", plain_emitted)
        self.assertNotIn("Reading file", plain_emitted)
        self.assertIn("Thought for", plain_emitted)
        self.assertIn("Explored", plain_emitted)

    def test_prompt_session_layout_has_live_status_and_dynamic_prompt_callable(self):
        """PromptSession layout must include a live status row above prompt and dynamic resize divider."""
        import agx.cli as cli

        agent = Agent(workspace=self.test_dir)
        buf = io.StringIO()
        out = Vt100_Output(buf, lambda: (24, 80))
        with create_app_session(output=out):
            session = create_prompt_session(
                get_bottom_toolbar=make_toolbar(agent),
                workspace=self.test_dir,
                agent=agent,
                input=DummyInput(),
                output=out,
            )
            handler = UIStreamHandler()
            agent._active_ui_handler = handler
            handler.start_thinking()

            self.assertTrue(hasattr(cli, "get_prompt_msg"), "cli.get_prompt_msg must be exposed as a dynamic callable")
            rendered_80 = cli.get_prompt_msg()
            self.assertIn("─" * 80, rendered_80.value)

            # Check live status control inside layout
            from prompt_toolkit.layout.controls import FormattedTextControl

            controls = []
            def _walk(c):
                for ch in getattr(c, "children", []):
                    _walk(ch)
                if hasattr(c, "get_container"):
                    _walk(c.get_container())
                if hasattr(c, "content"):
                    if isinstance(c.content, FormattedTextControl):
                        controls.append(c.content)
                    else:
                        _walk(c.content)

            _walk(session.layout.container)
            texts = []
            for ctrl in controls:
                txt = ctrl.text() if callable(ctrl.text) else ctrl.text
                if isinstance(txt, list):
                    texts.append("".join(seg[1] for seg in txt))
                elif hasattr(txt, "value"):
                    texts.append(txt.value)
                else:
                    texts.append(str(txt))

            self.assertTrue(
                any("Thinking..." in t for t in texts),
                f"Layout must expose live status text while thinking; got: {texts}",
            )
            handler.finish_turn()

    def test_verbose_thought_flushes_after_reasoning_with_clean_newline(self):
        """In verbose_thought mode, reasoning must not glue onto final content or prematurely print Thought for."""
        buf = io.StringIO()
        test_console = Console(file=buf, force_terminal=False, width=100)
        with patch("agx.ui.console", test_console):
            handler = UIStreamHandler(verbose_thought=True)
            handler.streamer = MarkdownStreamer(test_console)
            handler.start_thinking()
            handler.on_reasoning("Analyzing")
            handler.on_reasoning(" edge cases")
            handler.on_content("Final answer\n")
            handler.finish_turn()

        out = buf.getvalue()
        self.assertIn("Analyzing edge cases", out)
        self.assertIn("Final answer", out)
        self.assertNotIn("edge casesFinal answer", out)
        self.assertLess(out.index("Analyzing edge cases"), out.index("Thought for"))

    def test_slash_aliases_q_resolves_to_queue_not_exit(self):
        """'/q' must alias '/queue' as documented, never exiting AGX."""
        self.assertEqual(SLASH_ALIASES.get("/q"), "/queue")
        agent = Agent(workspace=self.test_dir)
        should_exit = handle_slash_command("/q", agent)
        self.assertFalse(should_exit)

    def test_print_help_includes_modern_commands(self):
        """'/help' table must document all active commands including /compact, /keys, /tasks, /kill, /approval, /test-loop, /stop."""
        buf = io.StringIO()
        test_console = Console(file=buf, force_terminal=False, width=120)
        with patch("agx.ui.console", test_console):
            print_help()
        out = buf.getvalue()
        for cmd in ["/compact", "/keys", "/tasks", "/kill", "/approval", "/test-loop", "/stop"]:
            self.assertIn(cmd, out)

    def test_completer_ignores_email_at_and_newline_slash(self):
        """'@' completion must only trigger at token start, and '/' completion must stop after newline."""
        sample = Path(self.test_dir) / "gmail.py"
        sample.write_text("x = 1\n", encoding="utf-8")
        completer = AGXCompleter(workspace=self.test_dir)

        email_comps = list(completer.get_completions(Document("send to user@gmail"), MagicMock()))
        self.assertEqual(email_comps, [])

        file_comps = list(completer.get_completions(Document("check @gmail"), MagicMock()))
        self.assertTrue(any(c.text == "@gmail.py" for c in file_comps))

        slash_nl_comps = list(completer.get_completions(Document("/help\nmore"), MagicMock()))
        self.assertEqual(slash_nl_comps, [])

    def test_make_toolbar_never_exceeds_terminal_width_on_narrow_screen(self):
        """Bottom toolbar status line must fill exact terminal width without exceeding it on narrow terminals."""
        agent = Agent(workspace=self.test_dir, approval_mode="auto")
        agent.last_resolved_model = "gemini/gemini-3.8-flash-high"
        agent.queue_prompt("One")
        agent.queue_prompt("Two")
        fake_bridge = MagicMock()
        fake_bridge.is_active.return_value = True
        agent.remote_bridge = fake_bridge

        tb_fn = make_toolbar(agent)
        with patch("shutil.get_terminal_size", return_value=os.terminal_size((50, 24))):
            html_out = tb_fn()
        plain = re.sub(r"<[^>]+>", "", html_out.value)
        lines = plain.splitlines()
        self.assertEqual(len(lines), 2)
        self.assertEqual(len(lines[0]), 50)
        self.assertEqual(len(lines[1]), 50)

    def test_pacer_code_block_string_and_heading_markup(self):
        """Code blocks must not corrupt Rich [#hex] tags on comment regex, and headings must escape brackets safely."""
        buf = io.StringIO()
        test_console = Console(file=buf, force_terminal=True, color_system="truecolor", width=100)
        streamer = MarkdownStreamer(target_console=test_console)

        streamer.write_chunk("```python\nx = \"hello\"\n# real comment\n```\n")
        streamer.write_chunk("## [TODO] **bold** `code`\n")
        streamer.flush()

        raw_ansi = buf.getvalue()
        plain = re.sub(r"\x1b\[[0-9;]*m", "", raw_ansi)
        # String color (#f1fa8c -> 241;250;140) must actually render instead of triggering MarkupError fallback
        self.assertIn("241;250;140", raw_ansi)
        self.assertNotIn("[#f1fa8c]", plain)
        # Literal [TODO] in heading must be preserved, not eaten as Rich style tag
        self.assertIn("[TODO]", plain)
        # Inline code containing ** must not inject bold markup inside code
        inline_fmt = format_inline_markup("Use `a ** b` safely")
        self.assertNotIn("[bold #f1fa8c]", inline_fmt)

    def test_mid_stream_and_mid_tool_cancellation_preserves_valid_history(self):
        """Setting is_interrupted mid-stream or mid-tool-loop must stop promptly and keep tool_calls paired."""
        router = LLMRouter(current_model="openai/gpt-oss-120b")
        mock_client = MagicMock()
        chunks_consumed = []

        def _make_chunk(text):
            ch = MagicMock()
            ch.choices = [MagicMock()]
            ch.choices[0].delta.content = text
            ch.choices[0].delta.reasoning_content = None
            ch.choices[0].delta.tool_calls = None
            return ch

        class FakeStream:
            def __init__(self):
                self.closed = False
                self._items = [_make_chunk("part1"), _make_chunk("part2"), _make_chunk("part3")]

            def __iter__(self):
                for item in self._items:
                    chunks_consumed.append(item.choices[0].delta.content)
                    yield item

            def close(self):
                self.closed = True

        fake_stream = FakeStream()
        mock_raw = MagicMock()
        mock_raw.headers = {}
        mock_raw.parse.return_value = fake_stream
        mock_client.chat.completions.with_raw_response.create.return_value = mock_raw
        router.clients["groq"] = mock_client

        stop_after_first = False
        def _should_cancel():
            return stop_after_first

        def _on_content(_delta):
            nonlocal stop_after_first
            stop_after_first = True

        content, _, _, _ = router.stream_completion(
            messages=[{"role": "user", "content": "hi"}],
            on_content=_on_content,
            should_cancel=_should_cancel,
        )
        self.assertEqual(chunks_consumed, ["part1"])
        self.assertTrue(fake_stream.closed)

        # Mid-tool-loop cancellation must emit tool replies for every pending tool_call_id
        agent = Agent(workspace=self.test_dir, approval_mode="auto")
        agent.router = MagicMock()
        agent.router.current_model = "auto"
        agent.router.get_provider_for_model.return_value = "groq"
        agent.router.stream_completion.return_value = (
            None,
            "",
            [
                {"id": "call_1", "name": "list_dir", "arguments": {"path": "."}},
                {"id": "call_2", "name": "list_dir", "arguments": {"path": "."}},
            ],
            "openai/gpt-oss-120b",
        )

        def _cancel_during_first_tool(name, args, **kwargs):
            agent.is_interrupted = True
            return "dir output"

        with patch("agx.agent.execute_tool", side_effect=_cancel_during_first_tool) as mock_exec:
            answer, _, _, _ = agent.run_turn(user_input="check")
            self.assertEqual(mock_exec.call_count, 1)
            tool_msgs = [m for m in agent.messages if m.get("role") == "tool"]
            self.assertEqual([m["tool_call_id"] for m in tool_msgs], ["call_1", "call_2"])
            self.assertIn("cancelled", tool_msgs[1]["content"].lower())

    def test_interactive_confirmation_coordinates_prompt_release(self):
        """Interactive confirmation helper must yield prompt before reading stdin and resume after."""
        from agx.cli import make_interactive_confirm_handler

        agent = Agent(workspace=self.test_dir)
        state = {"prompt_exited": False, "confirm_ran_after_exit": False}
        ready_ev = threading.Event()
        done_ev = threading.Event()

        class FakeLoop:
            def call_soon_threadsafe(self, fn):
                fn()

        fake_app = MagicMock()
        fake_app.is_running = True
        fake_app.loop = FakeLoop()
        fake_app.current_buffer.text = "typed draft"

        def _fake_exit(result=None):
            state["prompt_exited"] = True
            # Simulate main loop releasing prompt and waiting on done_ev
            ready_ev.set()

        fake_app.exit.side_effect = _fake_exit
        agent._confirm_ready_event = ready_ev
        agent._confirm_done_event = done_ev

        handler = make_interactive_confirm_handler(agent)

        def _fake_ask(*args, **kwargs):
            state["confirm_ran_after_exit"] = state["prompt_exited"] and ready_ev.is_set()
            return True

        with patch("agx.cli.get_active_prompt_app", return_value=fake_app), \
             patch("agx.cli.ask_confirmation_terminal", side_effect=_fake_ask):
            approved = handler("run_command", {"command": "git reset --hard"}, "Danger", "CRITICAL")

        self.assertTrue(approved)
        self.assertTrue(state["confirm_ran_after_exit"])
        self.assertTrue(done_ev.is_set())
        self.assertEqual(agent._interrupted_input, "typed draft")

    def test_make_toolbar_narrow_cols_and_ctrl_c_banner_clamp(self):
        """Ultra-narrow terminals and Ctrl+C exit banner must stay within exact terminal width without wrapping."""
        agent = Agent(workspace=self.test_dir, approval_mode="auto")
        agent.last_resolved_model = "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning"
        agent.queue_prompt("One")
        fake_bridge = MagicMock()
        fake_bridge.is_active.return_value = True
        agent.remote_bridge = fake_bridge

        tb_fn = make_toolbar(agent)
        with patch("shutil.get_terminal_size", return_value=os.terminal_size((30, 24))):
            plain = re.sub(r"<[^>]+>", "", tb_fn().value)
        lines = plain.splitlines()
        self.assertEqual(len(lines), 2)
        self.assertEqual(len(lines[0]), 30)
        self.assertLessEqual(len(lines[1]), 30)

        agent._last_ctrl_c = time.time()
        with patch("shutil.get_terminal_size", return_value=os.terminal_size((32, 24))):
            plain_cc = re.sub(r"<[^>]+>", "", tb_fn().value)
        cc_lines = plain_cc.splitlines()
        self.assertEqual(len(cc_lines), 2)
        self.assertEqual(len(cc_lines[0]), 32)
        self.assertLessEqual(len(cc_lines[1]), 32)

    def test_is_interrupted_before_run_turn_cancels_immediately(self):
        """Pre-set is_interrupted flag must cancel run_turn cleanly and reset afterwards."""
        agent = Agent(workspace=self.test_dir)
        agent.router = MagicMock()
        agent.router.current_model = "auto"
        agent.is_interrupted = True

        answer, _, _, _ = agent.run_turn(user_input="should cancel immediately")
        self.assertIn("cancelled", answer.lower())
        agent.router.stream_completion.assert_not_called()
        self.assertFalse(agent.is_interrupted)


if __name__ == "__main__":
    unittest.main()
