"""
test_test_loop.py - Unit Tests for Autonomous Self-Healing Test Loop (/test-loop).
"""

import unittest
from unittest.mock import MagicMock, patch
import subprocess

from agx.cli import run_test_loop

class TestSelfHealingLoop(unittest.TestCase):
    @patch("subprocess.run")
    def test_loop_passes_first_time(self, mock_subprocess):
        # First run succeeds
        mock_proc = MagicMock()
        mock_proc.returncode = 0
        mock_proc.stdout = "Ran 10 tests in 0.5s\nOK"
        mock_proc.stderr = ""
        mock_subprocess.return_value = mock_proc

        mock_agent = MagicMock()
        mock_agent.workspace = "."

        result = run_test_loop(mock_agent, "pytest", max_iterations=3)
        self.assertTrue(result)
        mock_subprocess.assert_called_once()
        mock_agent.run_turn.assert_not_called()

    @patch("subprocess.run")
    def test_loop_repairs_and_passes_second_time(self, mock_subprocess):
        # Attempt 1 fails, Attempt 2 succeeds
        proc_fail = MagicMock()
        proc_fail.returncode = 1
        proc_fail.stdout = "FAILED (errors=1)\nAssertionError: expected True but got False"
        proc_fail.stderr = ""

        proc_pass = MagicMock()
        proc_pass.returncode = 0
        proc_pass.stdout = "Ran 10 tests in 0.5s\nOK"
        proc_pass.stderr = ""

        mock_subprocess.side_effect = [proc_fail, proc_pass]

        mock_agent = MagicMock()
        mock_agent.workspace = "."

        result = run_test_loop(mock_agent, "python -m unittest", max_iterations=3)
        self.assertTrue(result)
        self.assertEqual(mock_subprocess.call_count, 2)
        mock_agent.run_turn.assert_called_once()
        call_args = mock_agent.run_turn.call_args[1]
        self.assertIn("AssertionError", call_args["user_input"])

    @patch("subprocess.run")
    def test_loop_exceeds_max_iterations(self, mock_subprocess):
        proc_fail = MagicMock()
        proc_fail.returncode = 1
        proc_fail.stdout = "Persistent syntax error in module"
        proc_fail.stderr = ""
        mock_subprocess.return_value = proc_fail

        mock_agent = MagicMock()
        mock_agent.workspace = "."

        result = run_test_loop(mock_agent, "npm test", max_iterations=2)
        self.assertFalse(result)
        self.assertEqual(mock_subprocess.call_count, 3)  # 2 loop runs + 1 final verification run
        self.assertEqual(mock_agent.run_turn.call_count, 2)

if __name__ == "__main__":
    unittest.main()
