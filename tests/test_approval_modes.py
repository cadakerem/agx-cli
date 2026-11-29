"""
test_approval_modes.py - Unit Tests for Configurable Approval Modes (auto/yolo, smart, strict).
"""

import os
import unittest
from unittest.mock import MagicMock, patch

from agx.safety import should_require_approval
from agx.agent import Agent
from agx.router import LLMRouter
from agx.cli import handle_slash_command

class TestApprovalModes(unittest.TestCase):
    def test_should_require_approval_auto_mode(self):
        # Auto/YOLO mode should NEVER require approval, even for destructive commands
        req, risk, reason = should_require_approval(
            name="run_command",
            args={"command": "rm -rf /"},
            approval_mode="auto"
        )
        self.assertFalse(req)
        self.assertEqual(risk, "LOW")

        req_yolo, _, _ = should_require_approval(
            name="write_file",
            args={"path": ".env", "content": "SECRET=1"},
            approval_mode="yolo"
        )
        self.assertFalse(req_yolo)

    def test_should_require_approval_smart_mode(self):
        # Destructive command requires approval
        req_crit, risk, _ = should_require_approval(
            name="run_command",
            args={"command": "git reset --hard HEAD~1"},
            approval_mode="smart"
        )
        self.assertTrue(req_crit)
        self.assertEqual(risk, "CRITICAL")

        # Harmless command does NOT require approval
        req_safe, risk_safe, _ = should_require_approval(
            name="run_command",
            args={"command": "git status"},
            approval_mode="smart"
        )
        self.assertFalse(req_safe)
        self.assertEqual(risk_safe, "LOW")

    def test_should_require_approval_strict_mode(self):
        # Even completely harmless write_file requires approval in strict mode
        req, risk, reason = should_require_approval(
            name="write_file",
            args={"path": "hello.txt", "content": "world"},
            approval_mode="strict"
        )
        self.assertTrue(req)
        self.assertEqual(risk, "HIGH")
        self.assertIn("Strict review", reason)

        # Harmless run_command also requires approval
        req_cmd, risk_cmd, _ = should_require_approval(
            name="run_command",
            args={"command": "git status"},
            approval_mode="strict"
        )
        self.assertTrue(req_cmd)
        self.assertEqual(risk_cmd, "HIGH")

    @patch.object(LLMRouter, "stream_completion")
    def test_agent_auto_approve_execution(self, mock_stream):
        mock_stream.side_effect = [
            (
                None,
                "Deleting temp files",
                [{"id": "c1", "name": "run_command", "arguments": {"command": "rm -rf build"}}],
                "mock-model"
            ),
            ("Cleanup completed.", "", [], "mock-model")
        ]

        agent = Agent(approval_mode="auto", workspace=os.getcwd())
        mock_confirm = MagicMock(return_value=False)

        with patch("agx.tools.tool_run_command", return_value="Deleted") as mock_exec:
            answer, model, dur, tok = agent.run_turn(
                user_input="Clean build",
                confirmation_handler=mock_confirm
            )
            # Confirmation handler should NOT have been called in auto mode!
            mock_confirm.assert_not_called()
            # Tool was executed directly
            mock_exec.assert_called_once_with(command="rm -rf build")

    def test_slash_command_mode_switches(self):
        agent = Agent(approval_mode="smart")
        self.assertEqual(agent.approval_mode, "smart")

        # Switch to auto via /approval auto
        handle_slash_command("/approval auto", agent)
        self.assertEqual(agent.approval_mode, "auto")

        # Switch to smart via /safe
        handle_slash_command("/safe", agent)
        self.assertEqual(agent.approval_mode, "smart")

        # Switch to auto via /yolo
        handle_slash_command("/yolo", agent)
        self.assertEqual(agent.approval_mode, "auto")

        # Switch to strict via /approval strict
        handle_slash_command("/approval strict", agent)
        self.assertEqual(agent.approval_mode, "strict")

    def test_toolbar_approval_mode_display(self):
        from agx.cli import make_toolbar
        agent = Agent(approval_mode="smart")
        tb = make_toolbar(agent)()
        self.assertIn("Safe", tb.value)
        # Verify that Safe is left-aligned before the mode and model labels
        idx_safe = tb.value.find("Safe")
        idx_auto = tb.value.find("auto")
        self.assertLess(idx_safe, idx_auto)

        agent.approval_mode = "auto"
        tb_auto = make_toolbar(agent)()
        self.assertIn("Auto-Approve", tb_auto.value)
        idx_auto_appr = tb_auto.value.find("Auto-Approve")
        idx_mode = tb_auto.value.find("auto")
        self.assertLess(idx_auto_appr, idx_mode)

        agent.approval_mode = "strict"
        tb_strict = make_toolbar(agent)()
        self.assertIn("Strict", tb_strict.value)

    def test_interactive_approval_selection(self):
        agent = Agent(approval_mode="smart")
        with patch("agx.cli.interactive_select") as mock_sel:
            mock_sel.return_value = {"id": "auto", "label": "Auto-Approve"}
            handle_slash_command("/approval", agent)
            self.assertEqual(agent.approval_mode, "auto")
            mock_sel.assert_called_once()

        with patch("agx.cli.interactive_select") as mock_sel:
            mock_sel.return_value = {"id": "strict", "label": "Strict"}
            handle_slash_command("/approval", agent)
            self.assertEqual(agent.approval_mode, "strict")

    def test_interactive_model_selection(self):
        agent = Agent()
        with patch("agx.cli.interactive_select") as mock_sel:
            mock_sel.return_value = {"id": "openai/gpt-oss-120b"}
            handle_slash_command("/model", agent)
            self.assertEqual(agent.router.current_model, "openai/gpt-oss-120b")
            mock_sel.assert_called_once()

    def test_interactive_select_fallback(self):
        from agx.ui import interactive_select
        options = [
            {"id": "opt1", "label": "First"},
            {"id": "opt2", "label": "Second"}
        ]
        with patch("builtins.input", return_value="2"):
            chosen = interactive_select("Test", options)
            self.assertIsNotNone(chosen)
            self.assertEqual(chosen["id"], "opt2")

        with patch("builtins.input", return_value=""):
            chosen_cancel = interactive_select("Test", options)
            self.assertIsNone(chosen_cancel)

if __name__ == "__main__":
    unittest.main()
