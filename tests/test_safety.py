"""
test_safety.py - Comprehensive Unit Tests for AGX Safety & Human-in-the-Loop Confirmation.
"""

import os
import unittest
from unittest.mock import MagicMock, patch
from pathlib import Path

from agx.safety import is_critical_action, CRITICAL_PATH_GLOBS
from agx.agent import Agent
from agx.router import LLMRouter
from agx.remote import TelegramRemoteBridge, TelegramClient

class TestSafetyClassification(unittest.TestCase):
    def test_destructive_command_detection(self):
        critical_cmds = [
            "rm -rf ./temp_dir",
            "del /f /s C:\\test",
            "git reset --hard HEAD~1",
            "git clean -fd",
            "git push origin master --force",
            "git branch -D feature-branch",
            "taskkill /f /im node.exe",
            "kill -9 1234",
            "Remove-Item -Recurse -Force ./build",
            "format D:",
            "DROP TABLE users"
        ]
        for cmd in critical_cmds:
            is_crit, risk, reason = is_critical_action("run_command", {"command": cmd})
            self.assertTrue(is_crit, f"Command should be flagged as critical: {cmd}")
            self.assertEqual(risk, "CRITICAL")
            self.assertTrue(len(reason) > 0)

    def test_safe_command_detection(self):
        safe_cmds = [
            "git status -sb",
            "git diff --stat",
            "git diff --name-only",
            "git log -n 5 --oneline",
            "dir",
            "Get-ChildItem",
            "pwd",
        ]
        for cmd in safe_cmds:
            is_crit, risk, reason = is_critical_action("run_command", {"command": cmd})
            self.assertFalse(is_crit, f"Safe command was falsely flagged: {cmd}")
            self.assertEqual(risk, "LOW")

        # Test runners, tilde paths, git show, and content-showing git diff must require approval
        approval_cmds = [
            "pytest tests/",
            "npm run test",
            "python -m unittest",
            "git diff HEAD~1",
            "git diff /dev/null ~/.ssh/config",
            "git diff /dev/null /etc/passwd",
            "git show HEAD",
            "git show HEAD:.env",
            "ls ~/.ssh",
            "dir ~/.agx",
        ]
        for cmd in approval_cmds:
            is_crit, risk, reason = is_critical_action("run_command", {"command": cmd})
            self.assertTrue(is_crit, f"Command should require approval: {cmd}")
            self.assertEqual(risk, "HIGH")

    def test_critical_file_overwrite(self):
        # Sensitive file like .env
        is_crit, risk, reason = is_critical_action("write_file", {"path": ".env", "content": "SECRET=123"})
        # If file doesn't exist, check
        self.assertTrue(is_crit or not Path(".env").exists())

        # Test with mock existing sensitive file
        with patch.object(Path, "exists", return_value=True):
            is_crit, risk, reason = is_critical_action("write_file", {"path": "package.json", "content": "{}"})
            self.assertTrue(is_crit)
            self.assertEqual(risk, "HIGH")

            is_crit, risk, reason = is_critical_action("write_file", {"path": ".env.production", "content": "KEY=val"})
            self.assertTrue(is_crit)
            self.assertEqual(risk, "HIGH")

    def test_outside_workspace_traversal_detection(self):
        ws = os.path.abspath("./workspace_dir")
        outside_path = os.path.abspath("./workspace_dir_evil/secret.txt")
        is_crit, risk, reason = is_critical_action("write_file", {"path": outside_path, "content": "data"}, workspace=ws)
        self.assertTrue(is_crit)
        self.assertEqual(risk, "HIGH")
        self.assertIn("outside workspace", reason)

        is_crit_edit, risk_edit, reason_edit = is_critical_action("edit_file", {"path": outside_path, "target": "a", "replacement": "b"}, workspace=ws)
        self.assertTrue(is_crit_edit)
        self.assertEqual(risk_edit, "HIGH")
        self.assertIn("outside workspace", reason_edit)

class TestAgentSafetyInterception(unittest.TestCase):
    @patch.object(LLMRouter, "stream_completion")
    def test_critical_action_rejected_by_user(self, mock_stream):
        # Mock LLM requesting a destructive tool call
        mock_stream.side_effect = [
            (
                None,
                "Need to reset git repo",
                [{"id": "call_1", "name": "run_command", "arguments": {"command": "git reset --hard"}}],
                "mock-model"
            ),
            (
                "Understood, operation was cancelled.",
                "",
                [],
                "mock-model"
            )
        ]

        agent = Agent(workspace=os.getcwd(), session_id="test_safety_reject")
        
        # User rejects
        mock_confirmation = MagicMock(return_value=False)

        with patch("agx.tools.tool_run_command") as mock_exec:
            answer, model, dur, tokens = agent.run_turn(
                user_input="Reset everything",
                confirmation_handler=mock_confirmation
            )
            # Verify confirmation handler was called
            mock_confirmation.assert_called_once()
            args = mock_confirmation.call_args[0]
            self.assertEqual(args[0], "run_command")
            self.assertIn("git reset --hard", args[1]["command"])

            # Verify tool was NOT executed!
            mock_exec.assert_not_called()

            # Verify tool cancellation message in messages
            tool_msg = [m for m in agent.messages if m.get("role") == "tool"][0]
            self.assertIn("SAFETY CANCELLED", tool_msg["content"])
            self.assertIn("rejected or cancelled", tool_msg["content"])

    @patch.object(LLMRouter, "stream_completion")
    def test_critical_action_approved_by_user(self, mock_stream):
        mock_stream.side_effect = [
            (
                None,
                "Resetting git repo",
                [{"id": "call_1", "name": "run_command", "arguments": {"command": "git reset --hard"}}],
                "mock-model"
            ),
            (
                "Operation completed.",
                "",
                [],
                "mock-model"
            )
        ]

        agent = Agent(workspace=os.getcwd(), session_id="test_safety_approve")
        
        # User approves
        mock_confirmation = MagicMock(return_value=True)

        with patch("agx.tools.tool_run_command", return_value="HEAD is now at 1234567") as mock_exec:
            answer, model, dur, tokens = agent.run_turn(
                user_input="Reset everything",
                confirmation_handler=mock_confirmation
            )
            # Verify confirmation handler was called
            mock_confirmation.assert_called_once()

            # Verify tool was executed
            mock_exec.assert_called_once_with(command="git reset --hard")

            # Verify tool execution result recorded
            tool_msg = [m for m in agent.messages if m.get("role") == "tool"][0]
            self.assertEqual(tool_msg["content"], "HEAD is now at 1234567")

class TestTelegramApprovalFlow(unittest.TestCase):
    def test_telegram_request_approval_flow(self):
        mock_agent = MagicMock()
        mock_agent.workspace = os.getcwd()
        bridge = TelegramRemoteBridge(mock_agent, "mock_token", [12345])

        # Mock TelegramClient
        bridge.client.send_message_with_keyboard = MagicMock(return_value={"result": {"message_id": 999}})
        bridge.client.edit_message_text = MagicMock()
        bridge.client.answer_callback_query = MagicMock()

        import threading

        # Run request_approval in a thread
        result_holder = {}
        def approval_thread():
            approved = bridge.request_approval(
                chat_id=12345,
                name="run_command",
                args={"command": "rm -rf build"},
                reason="Recursive directory deletion",
                risk_level="CRITICAL",
                timeout=5.0
            )
            result_holder["approved"] = approved

        t = threading.Thread(target=approval_thread)
        t.start()

        # Small sleep to let request_approval send message and register pending item
        import time
        time.sleep(0.1)

        self.assertEqual(len(bridge._pending_approvals), 1)
        req_id = list(bridge._pending_approvals.keys())[0]

        # Simulate user pressing [✅ Onayla] in Telegram
        cb_update = {
            "update_id": 1,
            "callback_query": {
                "id": "cb_1",
                "data": f"appr:{req_id}",
                "from": {"id": 12345},
                "message": {"message_id": 999, "chat": {"id": 12345}}
            }
        }

        # Inject update into bridge update handling
        with patch.object(bridge.client, "get_updates", side_effect=[[cb_update], []]):
            # Simulate one pass of run_loop update handling
            cb = cb_update["callback_query"]
            cb_id = cb["id"]
            cb_data = cb["data"]
            action, r_id = cb_data.split(":", 1)
            item = bridge._pending_approvals[r_id]
            item["approved"] = (action == "appr")
            item["event"].set()
            bridge.client.answer_callback_query(cb_id, text="✔ Approved")

        t.join(timeout=2.0)
        self.assertTrue(result_holder.get("approved"))
        self.assertEqual(len(bridge._pending_approvals), 0)

class TestDiffPreviewAndRequirements(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.temp_dir = tempfile.TemporaryDirectory()
        self.temp_path = Path(self.temp_dir.name)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_requirements_file_exists(self):
        req_file = Path(__file__).parent.parent / "requirements.txt"
        self.assertTrue(req_file.exists(), "requirements.txt should exist")
        text = req_file.read_text(encoding="utf-8")
        self.assertIn("rich", text)
        self.assertIn("prompt_toolkit", text)
        self.assertIn("openai", text)

    def test_diff_preview_edit_file(self):
        from agx.safety import generate_diff_preview
        sample = self.temp_path / "code.py"
        sample.write_text("def hello():\n    print('old')\n", encoding="utf-8")

        diff = generate_diff_preview("edit_file", {
            "path": str(sample),
            "target": "print('old')",
            "replacement": "print('new')"
        })
        self.assertIsNotNone(diff)
        self.assertIn("-    print('old')", diff)
        self.assertIn("+    print('new')", diff)

    def test_diff_preview_write_file_existing(self):
        from agx.safety import generate_diff_preview
        sample = self.temp_path / "config.json"
        sample.write_text('{\n  "version": 1\n}\n', encoding="utf-8")

        diff = generate_diff_preview("write_file", {
            "path": str(sample),
            "content": '{\n  "version": 2\n}\n'
        })
        self.assertIsNotNone(diff)
        self.assertIn('-  "version": 1', diff)
        self.assertIn('+  "version": 2', diff)

    def test_diff_preview_write_file_new(self):
        from agx.safety import generate_diff_preview
        target = self.temp_path / "brand_new.py"
        diff = generate_diff_preview("write_file", {
            "path": str(target),
            "content": "print('first line')\n"
        })
        self.assertIsNotNone(diff)
        self.assertIn("--- /dev/null", diff)
        self.assertIn("+print('first line')", diff)

    def test_ask_confirmation_terminal_renders_diff(self):
        from agx.safety import ask_confirmation_terminal
        sample = self.temp_path / "mod.py"
        sample.write_text("line_1 = 1\n", encoding="utf-8")

        with patch("builtins.input", return_value="y"):
            approved = ask_confirmation_terminal(
                name="edit_file",
                args={"path": str(sample), "target": "1", "replacement": "2"},
                reason="Testing diff confirmation",
                risk_level="HIGH"
            )
            self.assertTrue(approved)


if __name__ == "__main__":
    unittest.main()
