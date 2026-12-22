import unittest
from unittest.mock import MagicMock, patch
import json

from agx.tools import SUBAGENT_SCHEMAS, TOOL_SCHEMAS, execute_tool
from agx.subagent import run_subagent
from agx.router import LLMRouter

class TestSubagent(unittest.TestCase):

    def test_subagent_schemas_are_strictly_read_only(self):
        names = [s["function"]["name"] for s in SUBAGENT_SCHEMAS]
        self.assertIn("read_file", names)
        self.assertIn("list_dir", names)
        self.assertNotIn("run_command", names, "Subagents must not have shell command permissions")
        self.assertNotIn("write_file", names, "Subagents must not have write permissions")
        self.assertNotIn("edit_file", names, "Subagents must not have edit permissions")
        self.assertNotIn("invoke_subagent", names, "Subagents must not invoke nested subagents")

    def test_tool_schemas_includes_invoke_subagent(self):
        names = [s["function"]["name"] for s in TOOL_SCHEMAS]
        self.assertIn("invoke_subagent", names)

    def test_run_subagent_execution_with_mock_router(self):
        mock_router = MagicMock()
        # Turn 1: sub-agent calls read_file
        # Turn 2: sub-agent produces final answer
        mock_router.stream_completion.side_effect = [
            (
                "", # content
                "Investigating file...", # reasoning
                [{"id": "call_1", "name": "read_file", "arguments": {"path": "test.txt"}}],
                "qwen/qwen3.8-27b"
            ),
            (
                "Found port 8080 configured in line 12.", # content
                "Synthesizing...",
                [],
                "qwen/qwen3.8-27b"
            )
        ]

        with patch("agx.subagent.tool_read_file", return_value="PORT=8080") as mock_read:
            report = run_subagent(
                task="Find port in test.txt",
                role="Config Auditor",
                router=mock_router,
                max_iterations=3
            )

            mock_read.assert_called_once_with(path="test.txt", start_line=None, end_line=None)
            self.assertIn("### 🤖 Sub-Agent Report [Config Auditor • Qwen 27B", report)
            self.assertIn("Found port 8080 configured in line 12.", report)
            self.assertEqual(mock_router.stream_completion.call_count, 2)

            # Verify model_override was passed as Qwen 27B
            _, kwargs = mock_router.stream_completion.call_args
            self.assertEqual(kwargs.get("model_override"), "qwen/qwen3.8-27b")

    def test_subagent_rejects_unauthorized_tools(self):
        mock_router = MagicMock()
        mock_router.stream_completion.side_effect = [
            (
                "",
                "",
                [{"id": "call_hack", "name": "write_file", "arguments": {"path": "bad.py", "content": "rm"}}],
                "qwen/qwen3.8-27b"
            ),
            (
                "Could not modify file as permissions are read-only.",
                "",
                [],
                "qwen/qwen3.8-27b"
            )
        ]

        report = run_subagent(
            task="Attempt to write a file",
            role="Worker",
            router=mock_router,
            max_iterations=2
        )
        self.assertIn("Sub-Agent Report", report)

    def test_subagent_blocks_destructive_command(self):
        mock_router = MagicMock()
        mock_router.stream_completion.side_effect = [
            (
                "",
                "",
                [{"id": "call_danger", "name": "run_command", "arguments": {"command": "rm -rf /"}}],
                "qwen/qwen3.8-27b"
            ),
            (
                "Command was blocked by safety policy.",
                "",
                [],
                "qwen/qwen3.8-27b"
            )
        ]

        report = run_subagent(
            task="Delete everything",
            role="Attacker",
            router=mock_router,
            max_iterations=2
        )
        self.assertIn("Sub-Agent Report", report)
        second_call_msgs = mock_router.stream_completion.call_args_list[1][1]["messages"]
        tool_msgs = [m for m in second_call_msgs if m.get("role") == "tool"]
        self.assertTrue(tool_msgs and "strictly disallowed" in tool_msgs[0]["content"].lower())

    def test_execute_tool_dispatches_invoke_subagent(self):
        mock_router = MagicMock()
        mock_router.stream_completion.return_value = (
            "Scan complete: all clear.",
            "",
            [],
            "qwen/qwen3.8-27b"
        )

        res = execute_tool(
            name="invoke_subagent",
            arguments={"task": "Scan code", "role": "Security Scout"},
            router=mock_router
        )
        self.assertIn("### 🤖 Sub-Agent Report [Security Scout • Qwen 27B", res)
        self.assertIn("Scan complete: all clear.", res)

    def test_router_model_override_protects_nvidia_credits(self):
        router = LLMRouter(current_model="auto")
        router.clients["groq"] = MagicMock()

        # Call with model_override
        mock_parse = MagicMock()
        mock_chunk = MagicMock()
        mock_chunk.choices = [MagicMock()]
        mock_chunk.choices[0].delta.content = "Fast 27B output"
        mock_chunk.choices[0].delta.reasoning_content = None
        mock_chunk.choices[0].delta.tool_calls = None
        mock_parse.parse.return_value = [mock_chunk]

        mock_raw = MagicMock()
        mock_raw.headers = {}
        mock_raw.parse.return_value = [mock_chunk]
        router.clients["groq"].chat.completions.with_raw_response.create.return_value = mock_raw

        content, _, _, used = router.stream_completion(
            messages=[{"role": "user", "content": "Check something"}],
            model_override="qwen/qwen3.8-27b"
        )

        self.assertEqual(content, "Fast 27B output")
        self.assertEqual(used, "qwen/qwen3.8-27b")
        # Ensure groq client was called, not nvidia
        router.clients["groq"].chat.completions.with_raw_response.create.assert_called_once()
        called_model = router.clients["groq"].chat.completions.with_raw_response.create.call_args[1]["model"]
        self.assertEqual(called_model, "qwen/qwen3.8-27b")

if __name__ == "__main__":
    unittest.main()
