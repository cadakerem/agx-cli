"""
test_ui_pulse.py - Unit tests for UIStreamHandler pulsing animations and status updates.
"""

import unittest
import time
from unittest.mock import patch
import sys
from agx.ui import UIStreamHandler

class TestUIPulse(unittest.TestCase):
    def test_start_thinking_and_flush(self):
        handler = UIStreamHandler()
        handler.start_thinking()
        self.assertIsNotNone(handler.thought_start_time)
        self.assertTrue(handler.thought_rendered)

        # Update status
        handler.update_status("Evaluating reasoning chain...")
        self.assertEqual(handler.thinking_status, "Evaluating reasoning chain...")

        # Flush
        handler._flush_thought()
        self.assertIsNone(handler.thought_start_time)
        self.assertFalse(handler.thought_rendered)

    def test_tool_start_and_finish(self):
        handler = UIStreamHandler()
        handler.on_tool_start("read_file", {"path": "test.txt"})
        self.assertEqual(handler.current_tool_name, "read_file")
        self.assertEqual(handler.tool_verb, "Reading file")
        self.assertIn("test.txt", handler.current_tool_detail)

        time.sleep(0.05)
        handler.on_tool_finish("read_file", "File contents here")
        self.assertTrue(handler.tool_stop_event.is_set())

    def test_route_fallback_update(self):
        handler = UIStreamHandler()
        handler.start_thinking()
        
        # Fallback event
        handler.on_route_selected("openai/gpt-oss-120b", "Switching: Rate limit (429) on groq")
        if handler.thinking_thread and handler.thinking_thread.is_alive():
            self.assertIn("Rate limit", handler.thinking_status)

        handler.finish_turn()

if __name__ == "__main__":
    unittest.main()
