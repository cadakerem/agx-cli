"""
test_search_files.py - Unit Tests for Workspace Regex Search Tool (search_files).
"""

import os
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock

from agx.tools import tool_search_files, execute_tool, TOOL_SCHEMAS, SUBAGENT_SCHEMAS
from agx.subagent import run_subagent
from agx.router import LLMRouter

class TestSearchFiles(unittest.TestCase):
    def setUp(self):
        self.agx_dir = str(Path(__file__).parent)

    def test_search_files_real_match(self):
        # Search for a known function in the agx directory
        res = tool_search_files(pattern="def stream_completion", path=self.agx_dir)
        self.assertIn("Found", res)
        self.assertIn("router.py", res)
        self.assertIn("def stream_completion", res)

    def test_search_files_no_match(self):
        pat = "NON_EXISTENT_" + "NEVER_MATCH_XYZ_88888"
        res = tool_search_files(pattern=pat, path=self.agx_dir)
        self.assertIn("No matches found", res)

    def test_search_files_invalid_regex(self):
        res = tool_search_files(pattern="[unclosed-regex", path=self.agx_dir)
        self.assertIn("Error: Invalid regex pattern", res)

    def test_search_files_nonexistent_path(self):
        res = tool_search_files(pattern="test", path="./non_existent_dir_999")
        self.assertIn("Error: Path", res)

    def test_schemas_contain_search_files(self):
        main_tools = [t["function"]["name"] for t in TOOL_SCHEMAS]
        self.assertIn("search_files", main_tools)

        sub_tools = [t["function"]["name"] for t in SUBAGENT_SCHEMAS]
        self.assertIn("search_files", sub_tools)

    def test_execute_tool_dispatch(self):
        with patch("agx.tools.tool_search_files", return_value="Mock search matches") as mock_fn:
            res = execute_tool("search_files", {"pattern": "def foo", "path": "."})
            self.assertEqual(res, "Mock search matches")
            mock_fn.assert_called_once_with(pattern="def foo", path=".", max_matches=30)

    @patch.object(LLMRouter, "stream_completion")
    @patch("agx.subagent.tool_search_files", return_value="router.py:50: def stream_completion")
    def test_subagent_uses_search_files(self, mock_tool, mock_stream):
        mock_router = MagicMock()
        mock_router.stream_completion.side_effect = [
            (
                None,
                "Searching for symbol",
                [{"id": "call_1", "name": "search_files", "arguments": {"pattern": "stream_completion"}}],
                "qwen/qwen3.8-27b"
            ),
            (
                "Found stream_completion in router.py line 50.",
                "",
                [],
                "qwen/qwen3.8-27b"
            )
        ]

        report = run_subagent(
            task="Find stream_completion definition",
            role="Code Searcher",
            router=mock_router
        )
        mock_tool.assert_called_once()
        self.assertIn("Sub-Agent Report [Code Searcher", report)
        self.assertIn("Found stream_completion in router.py", report)

if __name__ == "__main__":
    unittest.main()
