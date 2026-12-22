import os
import sys
import time
import atexit
import signal
import platform
import subprocess
import threading
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Any

from agx.config import CONFIG_DIR
from agx.tools import get_shell_command

TASKS_DIR = CONFIG_DIR / "tasks"
TASKS_DIR.mkdir(parents=True, exist_ok=True)


class TaskInfo:
    def __init__(self, task_id: str, command: str, pid: int, proc: subprocess.Popen, log_file: Path, log_handle: Any):
        self.task_id = task_id
        self.command = command
        self.pid = pid
        self.proc = proc
        self.log_file = log_file
        self.log_handle = log_handle
        self.start_time = datetime.now()
        self.end_time: Optional[datetime] = None
        self._status = "RUNNING"
        self.exit_code: Optional[int] = None

    def poll_status(self) -> str:
        if self._status == "KILLED":
            return "KILLED"

        ret = self.proc.poll()
        if ret is not None:
            self.exit_code = ret
            if self.end_time is None:
                self.end_time = datetime.now()
            if self.log_handle and not getattr(self.log_handle, "closed", False):
                try:
                    self.log_handle.flush()
                    self.log_handle.close()
                except Exception:
                    pass
            self._status = "COMPLETED" if ret == 0 else "FAILED"

        return self._status

    def get_duration_str(self) -> str:
        end = self.end_time or datetime.now()
        diff = int((end - self.start_time).total_seconds())
        if diff < 60:
            return f"{diff}s"
        mins, secs = divmod(diff, 60)
        if mins < 60:
            return f"{mins}m {secs}s"
        hrs, mins = divmod(mins, 60)
        return f"{hrs}h {mins}m"

    def close(self):
        try:
            if self.proc.poll() is None:
                if platform.system() != "Windows":
                    try:
                        os.killpg(os.getpgid(self.proc.pid), signal.SIGTERM)
                    except Exception:
                        self.proc.terminate()
                else:
                    self.proc.terminate()
                try:
                    self.proc.wait(timeout=1)
                except Exception:
                    try:
                        if platform.system() != "Windows":
                            os.killpg(os.getpgid(self.proc.pid), signal.SIGKILL)
                        else:
                            self.proc.kill()
                    except Exception:
                        pass
        except Exception:
            pass
        if self.log_handle and not getattr(self.log_handle, "closed", False):
            try:
                self.log_handle.close()
            except Exception:
                pass

    def to_dict(self) -> Dict[str, Any]:
        status = self.poll_status()
        return {
            "task_id": self.task_id,
            "pid": self.pid,
            "command": self.command,
            "status": status,
            "exit_code": self.exit_code,
            "uptime": self.get_duration_str(),
            "log_file": str(self.log_file),
            "start_time": self.start_time.isoformat(),
        }


class TaskManager:
    """Manages long-running daemon and background processes across platforms."""

    def __init__(self, tasks_dir: Optional[Path] = None):
        self.tasks_dir = tasks_dir or TASKS_DIR
        self.tasks_dir.mkdir(parents=True, exist_ok=True)
        self.tasks: Dict[str, TaskInfo] = {}
        self._counter: int = 1
        self._lock = threading.Lock()

    def start_task(self, command: str, cwd: Optional[str] = None) -> TaskInfo:
        with self._lock:
            task_id = f"task_{self._counter:03d}"
            self._counter += 1

        log_file = self.tasks_dir / f"{task_id}_{os.getpid()}.log"
        log_handle = open(log_file, "w", encoding="utf-8", errors="replace")
        log_handle.write(f"=== AGX Background Task [{task_id}] ===\n")
        log_handle.write(f"Started: {datetime.now().isoformat()}\n")
        log_handle.write(f"Command: {command}\n")
        log_handle.write(f"Directory: {cwd or os.getcwd()}\n")
        log_handle.write("=" * 40 + "\n\n")
        log_handle.flush()

        cmd_args = get_shell_command(command)

        try:
            # If on Windows, CREATE_NEW_PROCESS_GROUP can be used for clean tree kill
            creation_flags = 0
            popen_kwargs: Dict[str, Any] = {
                "stdout": log_handle,
                "stderr": subprocess.STDOUT,
                "cwd": cwd,
            }
            if platform.system() == "Windows" and hasattr(subprocess, "CREATE_NEW_PROCESS_GROUP"):
                creation_flags = subprocess.CREATE_NEW_PROCESS_GROUP
                popen_kwargs["creationflags"] = creation_flags
            elif platform.system() != "Windows":
                popen_kwargs["start_new_session"] = True

            proc = subprocess.Popen(cmd_args, **popen_kwargs)
        except Exception as e:
            log_handle.write(f"\n[Error launching process: {e}]\n")
            try:
                log_handle.close()
            except Exception:
                pass
            raise RuntimeError(f"Failed to spawn background task: {e}")

        task_info = TaskInfo(
            task_id=task_id,
            command=command,
            pid=proc.pid,
            proc=proc,
            log_file=log_file,
            log_handle=log_handle
        )

        with self._lock:
            self.tasks[task_id] = task_info

        return task_info

    def resolve_task_id(self, task_id_or_num: str) -> Optional[str]:
        raw = str(task_id_or_num).strip().lower()
        if raw in self.tasks:
            return raw
        # Try matching numeric id like "1" -> "task_001"
        if raw.isdigit():
            cand = f"task_{int(raw):03d}"
            if cand in self.tasks:
                return cand
        return None

    def get_task(self, task_id: str) -> Optional[TaskInfo]:
        canonical = self.resolve_task_id(task_id)
        if not canonical:
            return None
        with self._lock:
            return self.tasks.get(canonical)

    def list_tasks(self) -> List[TaskInfo]:
        with self._lock:
            items = list(self.tasks.values())
        for t in items:
            t.poll_status()
        return sorted(items, key=lambda x: x.start_time)

    def get_task_logs(self, task_id: str, tail: int = 30) -> str:
        task = self.get_task(task_id)
        if not task:
            return f"Error: Task '{task_id}' not found."

        if not task.log_file.exists():
            return f"Error: Log file for '{task_id}' does not exist."

        try:
            # Flush handle if active
            if task.log_handle and not getattr(task.log_handle, "closed", False):
                task.log_handle.flush()

            content = task.log_file.read_text(encoding="utf-8", errors="replace")
            lines = content.splitlines()
            if not lines:
                return "(Log file is empty)"
            if tail > 0 and len(lines) > tail:
                header = f"[Showing last {tail} of {len(lines)} log lines from {task.task_id}]:\n"
                return header + "\n".join(lines[-tail:])
            return "\n".join(lines)
        except Exception as e:
            return f"Error reading log file: {e}"

    def kill_task(self, task_id: str) -> Tuple[bool, str]:
        task = self.get_task(task_id)
        if not task:
            return False, f"Task '{task_id}' not found."

        current_status = task.poll_status()
        if current_status in ["COMPLETED", "FAILED", "KILLED"]:
            return False, f"Task '{task_id}' is already terminated (status: {current_status}, exit code: {task.exit_code})."

        pid = task.pid
        task._status = "KILLED"
        task.end_time = datetime.now()

        # Platform-specific termination
        if platform.system() == "Windows":
            try:
                # Terminate process tree using taskkill
                subprocess.run(
                    ["taskkill", "/F", "/T", "/PID", str(pid)],
                    capture_output=True,
                    timeout=5
                )
            except Exception:
                try:
                    task.proc.terminate()
                except Exception:
                    pass
        else:
            try:
                try:
                    os.killpg(os.getpgid(pid), signal.SIGTERM)
                except Exception:
                    task.proc.terminate()
                task.proc.wait(timeout=2)
            except Exception:
                try:
                    os.killpg(os.getpgid(pid), signal.SIGKILL)
                except Exception:
                    try:
                        task.proc.kill()
                    except Exception:
                        pass

        if task.log_handle and not getattr(task.log_handle, "closed", False):
            try:
                task.log_handle.write(f"\n[Task terminated by user at {datetime.now().isoformat()}]\n")
                task.log_handle.flush()
                task.log_handle.close()
            except Exception:
                pass

        return True, f"Successfully terminated task '{task_id}' (PID: {pid})."

    def close_all(self):
        with self._lock:
            tasks = list(self.tasks.values())
        for t in tasks:
            t.close()


# Global Task Manager Singleton
TASK_MANAGER = TaskManager()
atexit.register(TASK_MANAGER.close_all)
