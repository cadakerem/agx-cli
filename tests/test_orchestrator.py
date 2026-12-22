"""
Unit tests for Phase B: Orchestrator Mode (Planner + Executor state machine) and Round-3 leftovers.
"""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import agx.router as router_mod
from agx import config
from agx.agent import Agent
from agx.cli import handle_slash_command, make_toolbar, resolve_model_argument
from agx.orchestrator import (
    EXECUTOR_TOOL_SCHEMAS,
    PLANNER_TOOL_SCHEMAS,
    Orchestrator,
    OrchestratorState,
    parse_plan_from_text,
)
from agx.router import LLMRouter, _compute_max_tokens
from agx.tools import tool_search_files


class TestOrchestratorMode(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_legacy_auto_migration_and_regex_removed(self):
        self.assertFalse(hasattr(router_mod, "classify_intent"))
        for alias in ("auto", "smart", "hybrid", "orchestrator", "orch"):
            self.assertEqual(config.normalize_model_mode(alias), "orchestrator")
            self.assertEqual(resolve_model_argument(alias), "orchestrator")
        r = LLMRouter(current_model="auto")
        self.assertEqual(r.current_model, "orchestrator")
        self.assertTrue(r.is_orchestrator_mode())

    def test_groq_max_tokens_strict_ceiling_7990(self):
        self.assertEqual(_compute_max_tokens("groq", 3100), 4096)
        self.assertEqual(6000 + _compute_max_tokens("groq", 6000), 7950)
        self.assertEqual(7600 + _compute_max_tokens("groq", 7600), 7950)
        self.assertLessEqual(7990 + _compute_max_tokens("groq", 7990), 8000)

    def test_search_files_blocks_symlink_escape(self):
        ws = self.tmp_path / "ws"
        ws.mkdir()
        outside = self.tmp_path / "secret_out.txt"
        outside.write_text("ESCAPED_SECRET\n", encoding="utf-8")

        fake_entry = MagicMock(spec=Path)
        fake_entry.is_file.return_value = True
        fake_entry.name = "link.txt"
        fake_entry.resolve.return_value = outside.resolve()

        with patch("agx.tools.shutil.which", return_value=None), \
             patch.object(Path, "rglob", return_value=[fake_entry]):
            res = tool_search_files("ESCAPED_SECRET", path=str(ws))
            self.assertIn("across 0 files", res)
            self.assertIn("No matches found", res)

    def test_full_orchestrator_lifecycle_and_separate_histories(self):
        target = self.tmp_path / "hello.py"
        target.write_text("def greet(): return 'old'\n", encoding="utf-8")

        plan_json = json.dumps({
            "summary": "Update greet return value",
            "steps": [
                {
                    "id": 1,
                    "title": "Change greet string",
                    "files": ["hello.py"],
                    "instructions": "Replace 'old' with 'new'",
                    "acceptance": "greet() returns 'new'",
                }
            ],
            "verify_commands": ["git status -sb"],
            "do_not_touch": ["README.md"],
        })

        router = LLMRouter(
            current_model="orchestrator",
            planner_model="gemini/gemini-3.8-flash-high",
            executor_model="openai/gpt-oss-120b",
        )
        seen_calls = []

        def fake_stream(**kwargs):
            seen_calls.append(kwargs)
            override = kwargs.get("model_override")
            if override == "gemini/gemini-3.8-flash-high":
                return (f"<PLAN_JSON>{plan_json}</PLAN_JSON>", "", [], override)
            return ("Updated hello.py.", "", [], override)

        router.stream_completion = fake_stream
        orch = Orchestrator(router=router, workspace=str(self.tmp_path), plans_dir=self.tmp_path / "plans")

        plan = orch.plan_phase("Update greet")
        self.assertEqual(orch.state, OrchestratorState.AWAIT_APPROVAL)
        self.assertTrue(plan.plan_hash)
        self.assertEqual([s["function"]["name"] for s in seen_calls[0]["tools"]], [s["function"]["name"] for s in PLANNER_TOOL_SCHEMAS])

        # Hash mismatch must cancel execution
        with self.assertRaises(ValueError):
            orch.execute_phase(plan, approved_hash="badhash")
        self.assertEqual(orch.state, OrchestratorState.CANCELLED)

        # Valid hash executes step with fresh history and verifies
        ok_proc = MagicMock(returncode=0, stdout="## main\n", stderr="")
        with patch("agx.orchestrator.subprocess.run", return_value=ok_proc):
            res = orch.execute_phase(plan, approved_hash=plan.plan_hash)
        self.assertEqual(orch.state, OrchestratorState.DONE)
        self.assertTrue(res["verified"])
        exec_call = seen_calls[1]
        self.assertEqual([s["function"]["name"] for s in exec_call["tools"]], [s["function"]["name"] for s in EXECUTOR_TOOL_SCHEMAS])
        exec_roles = [m["role"] for m in exec_call["messages"]]
        self.assertEqual(exec_roles, ["system", "user", "assistant"])

    def test_planner_runtime_denies_write_and_approves_fetch_url(self):
        router = LLMRouter(current_model="orchestrator", planner_model="gemini/gemini-3.8-flash-high", executor_model="openai/gpt-oss-120b")
        call_num = [0]
        seen_msgs = []

        def fake_stream(**kwargs):
            call_num[0] += 1
            seen_msgs.append(list(kwargs["messages"]))
            if call_num[0] == 1:
                return ("", "", [
                    {"id": "p1", "name": "write_file", "arguments": {"path": "x.py", "content": "bad"}},
                    {"id": "p2", "name": "run_command", "arguments": {"command": "ls"}},
                    {"id": "p3", "name": "fetch_url", "arguments": {"url": "https://example.com"}},
                ], "gemini/gemini-3.8-flash-high")
            return ('<PLAN_JSON>{"summary":"s","steps":[],"verify_commands":[]}</PLAN_JSON>', "", [], "gemini/gemini-3.8-flash-high")

        router.stream_completion = fake_stream
        confirm = MagicMock(return_value=False)
        orch = Orchestrator(router=router, workspace=str(self.tmp_path), plans_dir=self.tmp_path / "plans")
        orch.plan_phase("inspect", confirmation_handler=confirm)

        tool_msgs = [m for m in seen_msgs[1] if m.get("role") == "tool"]
        by_id = {m["tool_call_id"]: m["content"] for m in tool_msgs}
        self.assertIn("strictly disallowed", by_id["p1"].lower())
        self.assertIn("strictly disallowed", by_id["p2"].lower())
        self.assertIn("rejected", by_id["p3"].lower())
        confirm.assert_called_once()

    def test_plan_approval_does_not_bypass_tool_approval_and_detects_stale_files(self):
        f = self.tmp_path / "a.py"
        f.write_text("v1\n", encoding="utf-8")
        plan = parse_plan_from_text(
            "edit a",
            '<PLAN_JSON>{"summary":"s","steps":[{"id":1,"title":"edit","files":["a.py"],"instructions":"do","acceptance":"ok"}],"verify_commands":[]}</PLAN_JSON>',
            workspace=str(self.tmp_path),
        )
        # Mutate file after planning -> stale notice must be injected
        f.write_text("v2_modified\n", encoding="utf-8")

        router = LLMRouter(current_model="orchestrator", planner_model="gemini/gemini-3.8-flash-high", executor_model="openai/gpt-oss-120b")
        seen_prompts = []
        calls = [0]

        def fake_stream(**kwargs):
            calls[0] += 1
            seen_prompts.append(kwargs["messages"][1]["content"])
            if calls[0] == 1:
                return ("", "", [{"id": "e1", "name": "run_command", "arguments": {"command": "rm -rf a.py"}}], "openai/gpt-oss-120b")
            return ("Done", "", [], "openai/gpt-oss-120b")

        router.stream_completion = fake_stream
        confirm = MagicMock(return_value=False)
        orch = Orchestrator(router=router, workspace=str(self.tmp_path), plans_dir=self.tmp_path / "plans")
        res = orch.execute_phase(plan, approved_hash=plan.plan_hash, confirmation_handler=confirm)

        self.assertIn("[STALE_FILE_NOTICE]", seen_prompts[0])
        confirm.assert_called_once()
        self.assertFalse(res["verified"])
        self.assertIn("UNVERIFIED", res["verification_status"])

    def test_verify_failure_triggers_bounded_repairs_and_single_replan(self):
        plan = parse_plan_from_text(
            "fix test",
            '<PLAN_JSON>{"summary":"s","steps":[{"id":1,"title":"edit","files":[],"instructions":"do","acceptance":"ok"}],"verify_commands":["git status -sb"]}</PLAN_JSON>',
            workspace=str(self.tmp_path),
        )
        router = LLMRouter(current_model="orchestrator", planner_model="gemini/gemini-3.8-flash-high", executor_model="openai/gpt-oss-120b")
        roles_called = []

        def fake_stream(**kwargs):
            roles_called.append(kwargs.get("model_override"))
            return ("attempted", "", [], kwargs.get("model_override"))

        router.stream_completion = fake_stream
        fail_proc = MagicMock(returncode=1, stdout="", stderr="boom")
        orch = Orchestrator(router=router, workspace=str(self.tmp_path), plans_dir=self.tmp_path / "plans")
        with patch("agx.orchestrator.subprocess.run", return_value=fail_proc):
            res = orch.execute_phase(plan, approved_hash=plan.plan_hash, max_repair_rounds=2)

        self.assertEqual(orch.state, OrchestratorState.FAILED)
        self.assertFalse(res["verified"])
        # 1 initial executor + repair1 executor + 1 planner replan + repair2 executor
        self.assertEqual(roles_called.count("gemini/gemini-3.8-flash-high"), 1)
        self.assertEqual(roles_called.count("openai/gpt-oss-120b"), 3)

    def test_ollama_role_isolation_and_config_persistence(self):
        cfg_file = self.tmp_path / "orchestrator.json"
        with patch("agx.config.CONFIG_DIR", self.tmp_path), \
             patch("agx.config.ORCHESTRATOR_CONFIG_FILE", cfg_file):
            router = LLMRouter(current_model="orchestrator")
            router.set_orchestrator_models(
                planner_model="ollama/qwen2.5-coder:7b",
                executor_model="ollama/qwen2.5-coder:7b",
                planner_fallbacks=["openai/gpt-oss-120b"],
                executor_fallbacks=["gemini/gemini-3.8-flash"],
            )
            self.assertEqual(router.get_role_models("planner"), ["ollama/qwen2.5-coder:7b"])
            self.assertEqual(router.get_role_models("executor"), ["ollama/qwen2.5-coder:7b"])

            agent = Agent(router=router, workspace=str(self.tmp_path))
            handle_slash_command("/orchestrator planner openai/gpt-oss-120b", agent)
            saved = json.loads(cfg_file.read_text(encoding="utf-8"))
            self.assertEqual(saved["planner_model"], "openai/gpt-oss-120b")

            tb = make_toolbar(agent)()
            self.assertIn("orch", tb.value)


if __name__ == "__main__":
    unittest.main()
