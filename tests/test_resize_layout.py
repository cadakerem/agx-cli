"""
test_resize_layout.py - Unit Tests for Terminal Window Resize Stability & Prompt Layout.
Verifies that maximizing and restoring terminal size (resizing width) never causes:
1. Duplicate prompt lines or ghost dividers.
2. Expanding empty input/writing margin ("yazma boşluğu").
3. Buffer window height extension issues.
"""

import os
import time
import re
import subprocess
import sys
import unittest
from pathlib import Path

try:
    import pty
    import fcntl
    import termios
    import struct
    HAS_PTY = True
except ImportError:
    HAS_PTY = False

from prompt_toolkit.layout.containers import Window
from agx.ui import create_prompt_session
from agx.agent import Agent
from agx.cli import make_toolbar

class TestResizeLayout(unittest.TestCase):
    def test_default_buffer_window_dont_extend_height(self):
        """Verify that create_prompt_session locates DEFAULT_BUFFER window and sets dont_extend_height=True."""
        agent = Agent(workspace=".")
        session = create_prompt_session(get_bottom_toolbar=make_toolbar(agent), agent=agent)

        def _find_default_buffer_window(container):
            for c in getattr(container, "children", []):
                res = _find_default_buffer_window(c)
                if res:
                    return res
            if hasattr(container, "get_container"):
                return _find_default_buffer_window(container.get_container())
            if hasattr(container, "content"):
                res = _find_default_buffer_window(container.content)
                if res:
                    return res
            if isinstance(container, Window) and hasattr(getattr(container, "content", None), "buffer"):
                if getattr(container.content.buffer, "name", None) == "DEFAULT_BUFFER":
                    return container
            return None

        buf_win = _find_default_buffer_window(session.layout.container)
        self.assertIsNotNone(buf_win, "DEFAULT_BUFFER window must be found in layout hierarchy")
        self.assertTrue(buf_win.dont_extend_height(), "dont_extend_height filter must evaluate to True")

    @unittest.skipUnless(HAS_PTY and sys.platform != "win32", "PTY and termios tests are Unix/Linux only")
    def test_pty_terminal_resize_cycles_stability(self):
        """Simulate real PTY window resizing (maximize 160x50 -> restore 80x24) and verify clean single-line prompt."""
        master, slave = pty.openpty()
        os.set_blocking(master, False)

        def set_pty_size(cols, rows):
            winsize = struct.pack("HHHH", rows, cols, 0, 0)
            fcntl.ioctl(slave, termios.TIOCSWINSZ, winsize)

        set_pty_size(80, 24)

        code = (
            "import sys, shutil\n"
            "sys.path.insert(0, r'" + str(Path(__file__).resolve().parent) + "')\n"
            "from agent import Agent\n"
            "from cli import make_toolbar\n"
            "from ui import create_prompt_session, HTML, console\n"
            "agent = Agent()\n"
            "session = create_prompt_session(get_bottom_toolbar=make_toolbar(agent), agent=agent)\n"
            "cols = shutil.get_terminal_size().columns\n"
            "console.print(f'[dim]{\"─\" * max(10, cols - 3)}[/dim]')\n"
            "prompt_msg = HTML('<style fg=\"#00d7ff\"><b>&gt; </b></style>')\n"
            "try:\n"
            "    session.prompt(prompt_msg)\n"
            "except Exception:\n"
            "    pass\n"
        )

        proc = subprocess.Popen(
            [sys.executable, "-c", code],
            stdin=slave, stdout=slave, stderr=slave,
            close_fds=True
        )

        time.sleep(1.0)
        try:
            os.read(master, 20000)
        except BlockingIOError:
            pass

        # Simulate typing some characters
        os.write(master, b"hello resize test")
        time.sleep(0.3)
        try:
            os.read(master, 20000)
        except BlockingIOError:
            pass

        # Perform 3 full maximize/shrink cycles
        for cycle in range(3):
            set_pty_size(160, 50)
            os.kill(proc.pid, 28) # SIGWINCH
            time.sleep(0.3)
            try:
                os.read(master, 20000)
            except BlockingIOError:
                pass

            set_pty_size(80, 24)
            os.kill(proc.pid, 28) # SIGWINCH
            time.sleep(0.3)
            try:
                raw = os.read(master, 20000).decode("utf-8", errors="replace")
                clean = re.sub(r"\x1b\[[0-9;]*[a-zA-Z]", "", raw)
                lines = [l for l in clean.splitlines() if l.strip()]
                # Must only contain the single prompt line with the typed text, no duplicates!
                self.assertLessEqual(len(lines), 1, f"Cycle {cycle+1} must not accumulate extra lines: {lines}")
                if lines:
                    self.assertIn("> hello resize test", lines[0])
            except BlockingIOError:
                pass

        proc.terminate()
        try:
            proc.wait(timeout=1.0)
        except Exception:
            proc.kill()
            proc.wait(timeout=1.0)
        os.close(master)
        os.close(slave)

if __name__ == "__main__":
    unittest.main()
