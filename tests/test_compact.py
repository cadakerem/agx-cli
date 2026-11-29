import unittest
from unittest.mock import MagicMock, patch
import os

from agx.agent import Agent
from agx.router import LLMRouter
from agx.cli import handle_slash_command
from agx.remote import TelegramRemoteBridge

class TestContextCompaction(unittest.TestCase):
    def setUp(self):
        self.router = LLMRouter(current_model="openai/gpt-oss-120b")
        self.agent = Agent(router=self.router, session_id="test_compact_session")

    def test_get_estimated_tokens(self):
        tokens = self.agent.get_estimated_tokens()
        self.assertGreater(tokens, 50)

        # Add user message
        self.agent.messages.append({"role": "user", "content": "A" * 400})
        new_tokens = self.agent.get_estimated_tokens()
        self.assertGreaterEqual(new_tokens, tokens + 100)

    def test_should_auto_compact(self):
        self.assertFalse(self.agent.should_auto_compact(token_threshold=1000, min_messages=8))

        # Add 10 messages with low tokens
        for i in range(10):
            self.agent.messages.append({"role": "user", "content": f"msg {i}"})
        self.assertFalse(self.agent.should_auto_compact(token_threshold=50000, min_messages=8))

        # Add large token message
        self.agent.messages.append({"role": "tool", "content": "X" * 40000})
        self.assertTrue(self.agent.should_auto_compact(token_threshold=8000, min_messages=8))

    def test_compact_when_too_short(self):
        old_tok, new_tok, pct = self.agent.compact()
        self.assertEqual(old_tok, new_tok)
        self.assertEqual(pct, 0.0)

    @patch.object(LLMRouter, "stream_completion")
    def test_compact_reduces_context(self, mock_stream):
        mock_summary = "Technical Summary:\n- Checked router.py\n- Executed pytest successfully"
        mock_stream.return_value = (mock_summary, "", [], "openai/gpt-oss-120b")

        # Simulate a conversation history with multiple turns
        self.agent.messages.append({"role": "user", "content": "Inspect router.py"})
        self.agent.messages.append({
            "role": "assistant",
            "content": "Reading file",
            "tool_calls": [{"id": "c1", "function": {"name": "read_file", "arguments": '{"path": "router.py"}'}}]
        })
        self.agent.messages.append({"role": "tool", "name": "read_file", "content": "code content " * 300})
        self.agent.messages.append({"role": "assistant", "content": "File analyzed."})
        self.agent.messages.append({"role": "user", "content": "Run tests"})
        self.agent.messages.append({
            "role": "assistant",
            "content": "Running tests",
            "tool_calls": [{"id": "c2", "function": {"name": "run_command", "arguments": '{"command": "pytest"}'}}]
        })
        self.agent.messages.append({"role": "tool", "name": "run_command", "content": "passed in 0.2s " * 100})
        self.agent.messages.append({"role": "assistant", "content": "Tests passed successfully."})

        old_tokens = self.agent.get_estimated_tokens()
        self.assertGreater(len(self.agent.messages), 8)

        old_tok, new_tok, pct = self.agent.compact()

        self.assertEqual(old_tok, old_tokens)
        self.assertLess(new_tok, old_tok)
        self.assertGreater(pct, 50.0)

        # Verify compacted structure
        self.assertEqual(len(self.agent.messages), 3)
        self.assertEqual(self.agent.messages[0]["role"], "system")
        self.assertEqual(self.agent.messages[1]["role"], "user")
        self.assertIn("<CONTEXT_SUMMARY>", self.agent.messages[1]["content"])
        self.assertIn(mock_summary, self.agent.messages[1]["content"])
        self.assertEqual(self.agent.messages[2]["role"], "assistant")

    @patch.object(LLMRouter, "stream_completion")
    def test_auto_compaction_triggered_in_run_turn(self, mock_stream):
        mock_stream.return_value = ("Turn answered", "", [], "openai/gpt-oss-120b")

        # Configure agent with very low threshold to trigger auto-compact
        self.agent.auto_compact = True
        self.agent.compact_threshold = 200

        # Populate history
        for i in range(10):
            self.agent.messages.append({"role": "user", "content": "A" * 200})
            self.agent.messages.append({"role": "assistant", "content": "B" * 200})

        self.assertTrue(self.agent.should_auto_compact(token_threshold=200, min_messages=8))

        with patch.object(self.agent, "compact", wraps=self.agent.compact) as mock_compact:
            self.agent.run_turn(user_input="Next command")
            mock_compact.assert_called_once()

    @patch.object(LLMRouter, "stream_completion")
    def test_slash_command_compact(self, mock_stream):
        mock_stream.return_value = ("Summary text", "", [], "openai/gpt-oss-120b")

        # Few messages -> short notice
        handle_slash_command("/compact", self.agent)

        # Populate messages
        for i in range(5):
            self.agent.messages.append({"role": "user", "content": f"query {i}"})
            self.agent.messages.append({"role": "assistant", "content": f"response {i}"})

        # Run /compact
        handle_slash_command("/compact", self.agent)
        self.assertEqual(len(self.agent.messages), 3)
        self.assertIn("<CONTEXT_SUMMARY>", self.agent.messages[1]["content"])

        # Run alias /comp
        self.agent.messages.append({"role": "user", "content": "another turn"})
        self.agent.messages.append({"role": "assistant", "content": "another answer"})
        handle_slash_command("/comp", self.agent)
        self.assertEqual(len(self.agent.messages), 3)

    def test_remote_notify_auto_compact(self):
        bridge = TelegramRemoteBridge(agent=self.agent, bot_token="fake", allowed_chat_ids=[5716841896])
        bridge.client.send_message = MagicMock()
        bridge.is_active = MagicMock(return_value=True)

        bridge.notify_auto_compact(10000, 1500, 85.0)
        bridge.client.send_message.assert_called_once()
        msg_text = bridge.client.send_message.call_args[0][1]
        self.assertIn("Auto-Compacted Context", msg_text)
        self.assertIn("85%", msg_text)

    def test_print_conversation_compacted(self):
        """Verify Antigravity-style centered divider renders for compaction."""
        from agx.ui import print_conversation_compacted
        with patch("agx.ui.console.print") as mock_print:
            print_conversation_compacted(10000, 2000, 80.0)
            self.assertTrue(mock_print.called)
            # Find the line with Conversation compacted
            calls_str = " ".join(str(c) for c in mock_print.call_args_list)
            self.assertIn("Conversation compacted", calls_str)
            self.assertIn("─", calls_str)
            self.assertIn("80%", calls_str)

if __name__ == "__main__":
    unittest.main()
