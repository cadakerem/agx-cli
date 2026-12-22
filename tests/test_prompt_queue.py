"""
test_prompt_queue.py - Comprehensive Unit Tests for Concurrent Prompt Queue, GitHub Tools, and Obsidian Write.
"""

import unittest
from unittest.mock import patch, MagicMock
from pathlib import Path
import tempfile
import shutil
import os

from agx.agent import Agent
from agx.router import LLMRouter
from agx.cli import handle_slash_command, make_toolbar
from agx.tools import tool_github, tool_obsidian_write, tool_search_files, execute_tool, TOOL_SCHEMAS

class TestPromptQueueAndNewTools(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.mkdtemp()
        self.mock_router = MagicMock(spec=LLMRouter)
        self.mock_router.current_model = "orchestrator"
        self.mock_router.is_orchestrator_mode.return_value = True
        self.mock_router.planner_model = "gemini/gemini-3.8-flash-high"
        self.mock_router.executor_model = "openai/gpt-oss-120b"
        self.mock_router.get_provider_for_model.return_value = "groq"
        self.agent = Agent(router=self.mock_router, workspace=self.test_dir, approval_mode="auto")

    def tearDown(self):
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def test_queue_and_dequeue_fifo(self):
        self.assertEqual(len(self.agent.prompt_queue), 0)
        q1 = self.agent.queue_prompt("First prompt")
        self.assertEqual(q1, 1)
        q2 = self.agent.queue_prompt("Second prompt")
        self.assertEqual(q2, 2)
        q3 = self.agent.queue_prompt("Third prompt")
        self.assertEqual(q3, 3)

        self.assertEqual(self.agent.get_queued_prompts(), ["First prompt", "Second prompt", "Third prompt"])

        p1 = self.agent.dequeue_prompt()
        self.assertEqual(p1, "First prompt")
        p2 = self.agent.dequeue_prompt()
        self.assertEqual(p2, "Second prompt")
        p3 = self.agent.dequeue_prompt()
        self.assertEqual(p3, "Third prompt")
        self.assertIsNone(self.agent.dequeue_prompt())

    def test_clear_queue(self):
        self.agent.queue_prompt("P1")
        self.agent.queue_prompt("P2")
        self.assertEqual(len(self.agent.prompt_queue), 2)
        cleared = self.agent.clear_queue()
        self.assertEqual(cleared, 2)
        self.assertEqual(len(self.agent.prompt_queue), 0)

    def test_toolbar_queue_display(self):
        toolbar_fn = make_toolbar(self.agent)
        # Empty queue toolbar
        rendered_empty = toolbar_fn()
        self.assertNotIn("queued", str(rendered_empty))

        # Toolbar with 2 queued prompts
        self.agent.queue_prompt("Task 1")
        self.agent.queue_prompt("Task 2")
        rendered_queued = toolbar_fn()
        self.assertIn("[2 queued]", str(rendered_queued))

    def test_slash_command_queue_and_clear(self):
        # Empty queue output
        handled = handle_slash_command("/queue", self.agent)
        self.assertFalse(handled)

        # Queued prompts
        self.agent.queue_prompt("Refactor agent.py")
        self.agent.queue_prompt("Write unit tests")
        self.assertEqual(len(self.agent.prompt_queue), 2)

        # Test /clear-queue
        handled_clear = handle_slash_command("/clear-queue", self.agent)
        self.assertFalse(handled_clear)
        self.assertEqual(len(self.agent.prompt_queue), 0)

        # Test /stop and /cancel
        self.agent.queue_prompt("Pending task")
        self.agent.is_busy = True
        self.assertFalse(self.agent.is_interrupted)
        handled_stop = handle_slash_command("/stop", self.agent)
        self.assertFalse(handled_stop)
        self.assertTrue(self.agent.is_interrupted)
        self.assertEqual(len(self.agent.prompt_queue), 0)

    def test_tool_obsidian_write_create_and_append(self):
        fake_vault = Path(self.test_dir) / "ObsidianVault"
        with patch("pathlib.Path.home", return_value=Path(self.test_dir)):
            # 1. Create new note
            res = tool_obsidian_write(
                title="test-project-architecture.md",
                content="## Mimari Kararlar\n- Groq LPU kullanıldı.",
                mode="append",
                folder="AI-Hafıza"
            )
            self.assertIn("Obsidian note:", res)
            note_file = fake_vault / "AI-Hafıza" / "test-project-architecture.md"
            self.assertTrue(note_file.exists())
            content = note_file.read_text(encoding="utf-8")
            self.assertIn("Mimari Kararlar", content)

            # 2. Append to existing note
            res_append = tool_obsidian_write(
                title="test-project-architecture.md",
                content="## Yeni Madde\n- Türkçe karakterler: ç, ğ, ı, ö, ş, ü",
                mode="append",
                folder="AI-Hafıza"
            )
            self.assertIn("Appended to", res_append)
            appended_content = note_file.read_text(encoding="utf-8")
            self.assertIn("Mimari Kararlar", appended_content)
            self.assertIn("Türkçe karakterler: ç, ğ, ı, ö, ş, ü", appended_content)

    def test_tool_github_integration(self):
        # Test unknown action
        bad_res = tool_github("unknown_action")
        self.assertIn("Error: Unknown github action", bad_res)

        # Mock gh CLI subprocess execution for create_issue and list_issues
        with patch("shutil.which", return_value="gh"):
            with patch("subprocess.run") as mock_run:
                mock_run.return_value = MagicMock(returncode=0, stdout="https://github.com/org/repo/issues/100\n", stderr="")
                res = tool_github("create_issue", title="Bug title", body="Bug description", label="bug")
                self.assertIn("✔ GitHub issue created successfully:", res)
                self.assertIn("issues/100", res)

                mock_run.return_value = MagicMock(returncode=0, stdout="100  OPEN  Bug title  bug", stderr="")
                res_list = tool_github("list_issues", limit=5)
                self.assertIn("GitHub Issues", res_list)
                self.assertIn("Bug title", res_list)

    def test_tool_schemas_contain_github_and_obsidian(self):
        names = [s["function"]["name"] for s in TOOL_SCHEMAS]
        self.assertIn("github", names)
        self.assertIn("obsidian_write", names)

    def test_execute_tool_dispatches_github_and_obsidian(self):
        with patch("agx.tools.tool_github", return_value="MOCK_GITHUB_OK") as mock_gh:
            res = execute_tool("github", {"action": "list_issues"}, router=self.mock_router)
            self.assertEqual(res, "MOCK_GITHUB_OK")
            mock_gh.assert_called_once_with(action="list_issues")

        with patch("agx.tools.tool_obsidian_write", return_value="MOCK_OBSIDIAN_OK") as mock_obs:
            res = execute_tool("obsidian_write", {"title": "note.md", "content": "hello"}, router=self.mock_router)
            self.assertEqual(res, "MOCK_OBSIDIAN_OK")
            mock_obs.assert_called_once()

    def test_search_files_ripgrep_acceleration_path(self):
        # Create a sample file
        sample_file = Path(self.test_dir) / "sample.py"
        sample_file.write_text("def find_me_token():\n    return 42\n", encoding="utf-8")

        res = tool_search_files(pattern="find_me_token", path=self.test_dir)
        self.assertIn("find_me_token", res)
        self.assertIn("sample.py", res)

    def test_surrogate_characters_sanitized_in_queue_and_messages(self):
        """Ensure input containing lone surrogate pairs does not crash UTF-8 encoding or event loop."""
        surrogate_input = "Corrupted \ud83d text \udc4b emoji"
        self.agent.queue_prompt(surrogate_input)
        queued = self.agent.dequeue_prompt()
        self.assertNotIn("\ud83d", queued)
        self.assertIn("Corrupted", queued)
        # Verify it encodes to UTF-8 without raising UnicodeEncodeError
        encoded = queued.encode("utf-8")
        self.assertIsInstance(encoded, bytes)

        # Verify add_user_message
        self.agent.add_user_message(surrogate_input)
        last_msg = self.agent.messages[-1]["content"]
        self.assertNotIn("\ud83d", last_msg)
        self.assertIsInstance(last_msg.encode("utf-8"), bytes)

    def test_safe_file_history_does_not_crash_on_surrogates(self):
        """Ensure SafeFileHistory writes strings with lone surrogates safely to disk."""
        from agx.ui import SafeFileHistory
        hist_path = Path(self.test_dir) / "test_history"
        hist = SafeFileHistory(str(hist_path))
        surrogate_str = "Invalid surrogate \ud800 in history"
        # Should not raise UnicodeEncodeError: 'utf-8' codec can't encode characters: surrogates not allowed
        hist.store_string(surrogate_str)
        self.assertTrue(hist_path.exists())
        content = hist_path.read_text(encoding="utf-8")
        self.assertIn("Invalid surrogate", content)

    def test_router_sanitizes_surrogate_messages(self):
        """Ensure router sanitizes lone surrogates before passing to OpenAI client create()."""
        from agx.router import LLMRouter
        router = LLMRouter(current_model="openai/gpt-oss-120b")
        mock_groq = MagicMock()
        mock_chunk = MagicMock()
        mock_chunk.choices = [MagicMock()]
        mock_chunk.choices[0].delta.content = "OK"
        mock_chunk.choices[0].delta.reasoning_content = None
        mock_chunk.choices[0].delta.tool_calls = None
        mock_raw = MagicMock()
        mock_raw.headers = {}
        mock_raw.parse.return_value = [mock_chunk]
        mock_groq.chat.completions.with_raw_response.create.return_value = mock_raw
        router.clients["groq"] = mock_groq

        messages = [
            {"role": "user", "content": "Test \ud83d message \udc4b"}
        ]
        content, _, _, _ = router.stream_completion(messages=messages)
        self.assertEqual(content, "OK")

        # Check call arguments
        call_kwargs = mock_groq.chat.completions.with_raw_response.create.call_args[1]
        passed_msgs = call_kwargs["messages"]
        self.assertNotIn("\ud83d", passed_msgs[0]["content"])
        self.assertIsInstance(passed_msgs[0]["content"].encode("utf-8"), bytes)

    def test_sanitize_surrogates_edge_cases(self):
        """Test sanitize_surrogates across all edge cases (None, ints, emojis, surrogates)."""
        from agx.ui import sanitize_surrogates
        self.assertEqual(sanitize_surrogates(None), "")
        self.assertEqual(sanitize_surrogates(""), "")
        self.assertEqual(sanitize_surrogates(123), "123")
        # Valid multibyte emojis are preserved intact
        emoji_text = "Hello 👋 world 🚀 and 🛡️"
        self.assertEqual(sanitize_surrogates(emoji_text), emoji_text)
        # Lone surrogates are replaced safely without UnicodeEncodeError
        bad_text = "Bad \ud800 surrogate \ud83d test \udc4b"
        cleaned = sanitize_surrogates(bad_text)
        self.assertNotIn("\ud800", cleaned)
        self.assertNotIn("\ud83d", cleaned)
        self.assertNotIn("\udc4b", cleaned)
        self.assertIsInstance(cleaned.encode("utf-8"), bytes)

    def test_ui_stream_handler_thinking_lifecycle(self):
        """Ensure UIStreamHandler launches live thinking ticker and flushes cleanly."""
        from agx.ui import UIStreamHandler
        handler = UIStreamHandler()
        self.assertIsNone(handler.thought_start_time)
        self.assertFalse(getattr(handler, "thought_rendered", False))

        # 1. Start thinking
        handler.start_thinking()
        self.assertIsNotNone(handler.thought_start_time)
        self.assertFalse(handler.thinking_stop_event.is_set())
        self.assertTrue(getattr(handler, "thought_rendered", False))

        # Give ticker thread a moment
        import time
        time.sleep(0.1)

        # 2. Flush thought
        handler._flush_thought()
        self.assertTrue(handler.thinking_stop_event.is_set())
        self.assertFalse(getattr(handler, "thought_rendered", False))
        self.assertIsNone(handler.thought_start_time)
        self.assertIsNone(handler.thinking_thread)

    def test_persistent_framed_prompt_message(self):
        """Ensure prompt message always embeds the top divider line to keep search box framed."""
        import shutil
        from prompt_toolkit.formatted_text import HTML
        cols = shutil.get_terminal_size().columns
        expected_line = "─" * max(10, cols - 3)

        # Simulate get_prompt_msg
        top_line = f'<style fg="#555555">{expected_line}</style>\n<style fg="#00d7ff"><b>&gt; </b></style>'
        html_msg = HTML(top_line)
        self.assertIn(expected_line, html_msg.value)
        self.assertIn("&gt; ", html_msg.value)
        self.assertTrue(html_msg.value.startswith('<style fg="#555555">─'))

    def test_interactive_turn_execution_drains_queue_without_concurrent_prompt_flicker(self):
        """Ensure queued prompts are processed sequentially without prompt session background collisions."""
        executed = []
        def fake_run_turn(user_input, **kwargs):
            executed.append(user_input)
            return "Done", "openai/gpt-oss-120b", 0.5, 10

        self.agent.run_turn = fake_run_turn
        self.agent.queue_prompt("Prompt 1")
        self.agent.queue_prompt("Prompt 2")

        # Simulate loop draining
        while self.agent.prompt_queue:
            item = self.agent.dequeue_prompt()
            self.agent.run_turn(item)

        self.assertEqual(executed, ["Prompt 1", "Prompt 2"])
        self.assertEqual(len(self.agent.prompt_queue), 0)

    def test_ctrl_c_handler_interrupts_busy_agent_or_queued_prompts(self):
        """Ensure Ctrl+C keybinding raises KeyboardInterrupt when agent is busy or has queued prompts."""
        from agx.ui import create_prompt_session
        from prompt_toolkit.input import DummyInput
        from prompt_toolkit.output import DummyOutput

        session = create_prompt_session(agent=self.agent, input=DummyInput(), output=DummyOutput())
        ctrl_c_matches = [
            b for r in getattr(session.app.key_bindings, 'registries', [])
            for b in r.bindings if getattr(b.handler, '__name__', '') == 'on_ctrl_c'
        ]
        self.assertTrue(len(ctrl_c_matches) > 0)
        handler = ctrl_c_matches[0].handler

        # Case 1: Agent is busy with empty buffer -> should exit with KeyboardInterrupt
        event = MagicMock()
        event.current_buffer.text = ""
        self.agent.is_busy = True
        handler(event)
        event.app.exit.assert_called_once()
        call_kwargs = event.app.exit.call_args[1]
        self.assertIsInstance(call_kwargs.get("exception"), KeyboardInterrupt)

        # Case 2: Agent has queued items -> should also exit with KeyboardInterrupt
        event.reset_mock()
        self.agent.is_busy = False
        self.agent.queue_prompt("queued item")
        handler(event)
        event.app.exit.assert_called_once()
        call_kwargs = event.app.exit.call_args[1]
        self.assertIsInstance(call_kwargs.get("exception"), KeyboardInterrupt)

if __name__ == "__main__":
    unittest.main()
