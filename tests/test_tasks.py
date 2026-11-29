import os
import sys
import time
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock

import agx.tasks as tasks
from agx.tasks import TaskManager, TaskInfo
from agx.tools import tool_run_command, tool_manage_task, tool_git_diff, execute_tool


class TestTasksAndGitDiff(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.temp_path = Path(self.temp_dir.name)
        self.manager = TaskManager(tasks_dir=self.temp_path / "tasks")

    def tearDown(self):
        self.manager.close_all()
        # Brief pause for Windows file system handle release
        time.sleep(0.15)
        try:
            self.temp_dir.cleanup()
        except Exception:
            pass

    def test_start_task_and_complete(self):
        task = self.manager.start_task(f'"{sys.executable}" -c "print(\'hello from background\')"')
        self.assertEqual(task.task_id, "task_001")
        self.assertTrue(task.log_file.exists())

        # Wait briefly for completion
        time.sleep(0.6)
        status = task.poll_status()
        self.assertEqual(status, "COMPLETED")
        self.assertEqual(task.exit_code, 0)

        logs = self.manager.get_task_logs(task.task_id)
        self.assertIn("hello from background", logs)

    def test_list_tasks(self):
        self.manager.start_task(f'"{sys.executable}" -c "print(\'task 1\')"')
        self.manager.start_task(f'"{sys.executable}" -c "print(\'task 2\')"')
        time.sleep(0.6)

        task_list = self.manager.list_tasks()
        self.assertEqual(len(task_list), 2)
        self.assertEqual(task_list[0].task_id, "task_001")
        self.assertEqual(task_list[1].task_id, "task_002")

    def test_kill_task(self):
        task = self.manager.start_task(f'"{sys.executable}" -c "import time; time.sleep(15)"')
        self.assertEqual(task.poll_status(), "RUNNING")

        ok, msg = self.manager.kill_task(task.task_id)
        self.assertTrue(ok)
        self.assertIn("Successfully terminated", msg)
        self.assertEqual(task.poll_status(), "KILLED")

    def test_tool_run_command_background(self):
        with patch.object(tasks, "TASK_MANAGER", self.manager):
            out = tool_run_command(f'"{sys.executable}" -c "print(\'bg_tool_test\')"', background=True)
            self.assertIn("[BACKGROUND TASK STARTED]", out)
            self.assertIn("Task ID: task_001", out)
            self.assertIn("Log File:", out)
            time.sleep(0.5)

    def test_tool_manage_task_actions(self):
        with patch.object(tasks, "TASK_MANAGER", self.manager):
            self.assertIn("No background tasks have been spawned", tool_manage_task(action="list"))

            task = self.manager.start_task(f'"{sys.executable}" -c "print(\'manage_output_line\')"')
            time.sleep(0.6)

            list_out = tool_manage_task(action="list")
            self.assertIn("task_001", list_out)
            self.assertIn("COMPLETED", list_out)

            status_out = tool_manage_task(action="status", task_id="task_001")
            self.assertIn("Task Status for [task_001]", status_out)
            self.assertIn("manage_output_line", status_out)

            logs_out = tool_manage_task(action="logs", task_id="task_001", tail=5)
            self.assertIn("manage_output_line", logs_out)

            err_out = tool_manage_task(action="status")
            self.assertIn("Error: Action 'status' requires 'task_id'", err_out)

    def test_execute_tool_dispatch(self):
        with patch.object(tasks, "TASK_MANAGER", self.manager):
            res = execute_tool("run_command", {"command": f'"{sys.executable}" -c "print(\'exec_test\')"', "background": True})
            self.assertIn("[BACKGROUND TASK STARTED]", res)
            time.sleep(0.5)

            res_list = execute_tool("manage_task", {"action": "list"})
            self.assertIn("task_001", res_list)

            res_diff = execute_tool("git_diff", {})
            self.assertIsInstance(res_diff, str)

    def test_tool_git_diff_clean_and_dirty(self):
        repo_dir = self.temp_path / "repo"
        repo_dir.mkdir()
        import subprocess
        subprocess.run(["git", "init"], cwd=str(repo_dir), capture_output=True)
        subprocess.run(["git", "config", "user.email", "test@test.com"], cwd=str(repo_dir), capture_output=True)
        subprocess.run(["git", "config", "user.name", "Test"], cwd=str(repo_dir), capture_output=True)

        f = repo_dir / "test.txt"
        f.write_text("initial content\n", encoding="utf-8")
        subprocess.run(["git", "add", "test.txt"], cwd=str(repo_dir), capture_output=True)
        subprocess.run(["git", "commit", "-m", "init"], cwd=str(repo_dir), capture_output=True)

        diff_clean = tool_git_diff(workspace=str(repo_dir))
        self.assertIn("No uncommitted git changes found", diff_clean)

        f.write_text("initial content\nmodified line\n", encoding="utf-8")
        diff_dirty = tool_git_diff(workspace=str(repo_dir))
        self.assertIn("+modified line", diff_dirty)


if __name__ == "__main__":
    unittest.main()
