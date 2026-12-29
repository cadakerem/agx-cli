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
        # Rejected mutating tool call must fail the step instead of marking DONE
        self.assertEqual(orch.state, OrchestratorState.FAILED)
        self.assertEqual(plan.steps[0].status, "failed")
        self.assertFalse(res["verified"])
        self.assertIn("FAILED", res["verification_status"])

    def test_unverified_when_steps_succeed_without_verify_commands(self):
        plan = parse_plan_from_text(
            "notes",
            '<PLAN_JSON>{"summary":"s","steps":[{"id":1,"title":"done step","files":[],"instructions":"do","acceptance":"ok"}],"verify_commands":[]}</PLAN_JSON>',
            workspace=str(self.tmp_path),
        )
        router = LLMRouter(current_model="orchestrator", planner_model="gemini/gemini-3.8-flash-high", executor_model="openai/gpt-oss-120b")
        router.stream_completion = lambda **kwargs: ("Done", "", [], "openai/gpt-oss-120b")
        orch = Orchestrator(router=router, workspace=str(self.tmp_path), plans_dir=self.tmp_path / "plans")
        res = orch.execute_phase(plan, approved_hash=plan.plan_hash)
        self.assertEqual(orch.state, OrchestratorState.DONE)
        self.assertFalse(res["verified"])
        self.assertIn("UNVERIFIED", res["verification_status"])

    def test_p0_readonly_command_tilde_git_diff_and_show_blocked(self):
        from agx.safety import is_critical_action
        ws = str(self.tmp_path)
        blocked = [
            "git diff /dev/null ~/.ssh/config",
            "git diff /dev/null /etc/passwd",
            "git diff --stat /etc/passwd",
            "git diff --stat ../other.py",
            "git diff --stat HEAD:.env",
            "git diff HEAD~1",
            "git diff -U5",
            "git show HEAD",
            "git show HEAD:.env",
            "git show --stat HEAD",
            "ls ~/.ssh",
            "dir ~/.agx",
            "git status ~/.ssh",
        ]
        for cmd in blocked:
            crit, risk, _ = is_critical_action("run_command", {"command": cmd}, workspace=ws)
            self.assertTrue(crit, f"P0 bypass still allowed without approval: {cmd}")
            self.assertIn(risk, ("HIGH", "CRITICAL"))

        for allowed in ["git diff --stat", "git diff --name-only", "git status -sb", "git log -n 3 --oneline"]:
            crit, _, _ = is_critical_action("run_command", {"command": allowed}, workspace=ws)
            self.assertFalse(crit, f"Safe read-only command falsely blocked: {allowed}")

    def test_p1_1_plan_non_int_id_and_cli_exception_handling(self):
        from agx.router import RouterError
        plan = parse_plan_from_text(
            "string ids",
            '<PLAN_JSON>{"summary":"s","steps":[{"id":"step-1","title":"t","files":"a.py","instructions":"do","acceptance":"ok"}],"verify_commands":[]}</PLAN_JSON>',
            workspace=str(self.tmp_path),
        )
        self.assertEqual(plan.steps[0].id, 1)
        self.assertEqual(plan.steps[0].files, ["a.py"])

        router = LLMRouter(current_model="orchestrator", planner_model="gemini/gemini-3.8-flash-high", executor_model="openai/gpt-oss-120b")
        router.stream_completion = MagicMock(side_effect=RouterError("429 rate limit"))
        agent = Agent(router=router, workspace=str(self.tmp_path))
        # handle_slash_command must catch RouterError cleanly without crashing CLI
        should_exit = handle_slash_command("/plan test task", agent)
        self.assertFalse(should_exit)

    def test_p1_2_cancelled_plan_returns_cancelled_and_resets_flag(self):
        router = LLMRouter(current_model="orchestrator", planner_model="gemini/gemini-3.8-flash-high", executor_model="openai/gpt-oss-120b")
        agent = Agent(router=router, workspace=str(self.tmp_path))
        agent.is_interrupted = True
        orch = Orchestrator(router=router, workspace=str(self.tmp_path), agent=agent, plans_dir=self.tmp_path / "plans")
        plan = orch.plan_phase("goal")
        self.assertIsNone(plan)
        self.assertEqual(orch.state, OrchestratorState.CANCELLED)
        self.assertFalse(agent.is_interrupted)

    def test_p1_3_orchestrator_ollama_isolation_in_compact_and_subagent(self):
        from agx.subagent import run_subagent
        router = LLMRouter(
            current_model="orchestrator",
            planner_model="ollama/qwen2.5-coder:7b",
            executor_model="ollama/qwen2.5-coder:7b",
        )
        agent = Agent(router=router, workspace=str(self.tmp_path))
        agent.messages.append({"role": "user", "content": "hello"})
        agent.messages.append({"role": "assistant", "content": "world"})

        seen = []
        def fake_stream(**kwargs):
            seen.append(kwargs.get("model_override"))
            return ("summary", "", [], kwargs.get("model_override"))

        agent.router.stream_completion = fake_stream
        agent.compact()
        self.assertEqual(seen, ["ollama/qwen2.5-coder:7b"])

        seen_sub = []
        def fake_sub(**kwargs):
            seen_sub.append(kwargs.get("model_override"))
            return ("report", "", [], kwargs.get("model_override"))

        agent.router.stream_completion = fake_sub
        run_subagent("audit large codebase doc", router=agent.router, workspace=str(self.tmp_path))
        self.assertEqual(seen_sub, ["ollama/qwen2.5-coder:7b"])

    def test_p1_4_failed_step_on_max_iter_and_empty_planner(self):
        router = LLMRouter(current_model="orchestrator", planner_model="gemini/gemini-3.8-flash-high", executor_model="openai/gpt-oss-120b")
        router.stream_completion = lambda **kwargs: ("", "", [], "gemini/gemini-3.8-flash-high")
        orch = Orchestrator(router=router, workspace=str(self.tmp_path), plans_dir=self.tmp_path / "plans")
        self.assertIsNone(orch.plan_phase("empty"))
        self.assertEqual(orch.state, OrchestratorState.FAILED)

        plan = parse_plan_from_text(
            "loop",
            '<PLAN_JSON>{"summary":"s","steps":[{"id":1,"title":"loop","files":[],"instructions":"do","acceptance":"ok"}],"verify_commands":[]}</PLAN_JSON>',
            workspace=str(self.tmp_path),
        )
        router.stream_completion = lambda **kwargs: ("", "", [{"id": "l1", "name": "list_dir", "arguments": {"path": "."}}], "openai/gpt-oss-120b")
        res = orch.execute_phase(plan, approved_hash=plan.plan_hash, max_step_iterations=2)
        self.assertEqual(orch.state, OrchestratorState.FAILED)
        self.assertEqual(plan.steps[0].status, "failed")
        self.assertIn("max iterations", res["verification_status"])

    def test_p1_5_do_not_touch_enforced_in_write_and_edit(self):
        keep = self.tmp_path / "keep.txt"
        keep.write_text("original\n", encoding="utf-8")
        plan = parse_plan_from_text(
            "dnt test",
            '<PLAN_JSON>{"summary":"s","steps":[{"id":1,"title":"try write","files":["keep.txt"],"instructions":"modify","acceptance":"ok"}],"verify_commands":[],"do_not_touch":["keep.txt"]}</PLAN_JSON>',
            workspace=str(self.tmp_path),
        )
        router = LLMRouter(current_model="orchestrator", planner_model="gemini/gemini-3.8-flash-high", executor_model="openai/gpt-oss-120b")
        calls = [0]
        def fake_stream(**kwargs):
            calls[0] += 1
            if calls[0] == 1:
                return ("", "", [{"id": "w1", "name": "write_file", "arguments": {"path": "keep.txt", "content": "hacked"}}], "openai/gpt-oss-120b")
            return ("blocked", "", [], "openai/gpt-oss-120b")

        router.stream_completion = fake_stream
        orch = Orchestrator(router=router, workspace=str(self.tmp_path), approval_mode="auto", plans_dir=self.tmp_path / "plans")
        res = orch.execute_phase(plan, approved_hash=plan.plan_hash)
        self.assertEqual(keep.read_text(encoding="utf-8"), "original\n")
        self.assertEqual(orch.state, OrchestratorState.FAILED)
        self.assertIn("do_not_touch", res["verification_status"])

    def test_p1_6_print_plan_panel_shows_step_instructions(self):
        from agx.ui import print_plan_panel
        plan = parse_plan_from_text(
            "ui test",
            '<PLAN_JSON>{"summary":"s","steps":[{"id":1,"title":"Edit foo","files":["foo.py"],"instructions":"Rename bar() to baz()","acceptance":"ok"}],"verify_commands":[]}</PLAN_JSON>',
            workspace=str(self.tmp_path),
        )
        with patch("agx.ui.console.print") as mock_print:
            print_plan_panel(plan)
            rendered = " ".join(str(call.args[0].renderable) for call in mock_print.call_args_list if call.args and hasattr(call.args[0], "renderable"))
            self.assertIn("Rename bar() to baz()", rendered)

    def test_p2_1_git_diff_tool_excludes_tracked_env_secrets(self):
        import subprocess
        from agx.tools import tool_git_diff
        repo = self.tmp_path / "repo"
        repo.mkdir()
        subprocess.run(["git", "init"], cwd=str(repo), check=True, capture_output=True)
        subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=str(repo), check=True, capture_output=True)
        subprocess.run(["git", "config", "user.name", "Test"], cwd=str(repo), check=True, capture_output=True)
        (repo / ".env").write_text("SECRET=old_val\n", encoding="utf-8")
        (repo / "app.py").write_text("x = 1\n", encoding="utf-8")
        subprocess.run(["git", "add", "."], cwd=str(repo), check=True, capture_output=True)
        subprocess.run(["git", "commit", "-m", "init"], cwd=str(repo), check=True, capture_output=True)

        (repo / ".env").write_text("SECRET=NEW_TOP_SECRET\n", encoding="utf-8")
        (repo / "app.py").write_text("x = 2\n", encoding="utf-8")

        diff_all = tool_git_diff(workspace=str(repo))
        self.assertIn("x = 2", diff_all)
        self.assertNotIn("NEW_TOP_SECRET", diff_all)

        diff_env = tool_git_diff(path=".env", workspace=str(repo))
        self.assertIn("blocked", diff_env.lower())

        diff_out = tool_git_diff(path=str(self.tmp_path / "outside.txt"), workspace=str(repo))
        self.assertIn("outside workspace", diff_out.lower())

    def test_p2_2_executor_policy_blocks_disallowed_tools(self):
        from agx.safety import ToolPolicy
        policy = ToolPolicy(role="executor", workspace=str(self.tmp_path), approval_mode="auto")
        self.assertEqual(policy.check("invoke_subagent", {"task": "hi"})[0], "deny")
        self.assertEqual(policy.check("manage_task", {"action": "list"})[0], "deny")
        self.assertEqual(policy.check("read_file", {"path": "a.py"})[0], "allow")

    def test_p2_3_execute_phase_recomputes_plan_hash_on_mutation(self):
        plan = parse_plan_from_text(
            "mutate",
            '<PLAN_JSON>{"summary":"s","steps":[{"id":1,"title":"t","files":[],"instructions":"original","acceptance":"ok"}],"verify_commands":[]}</PLAN_JSON>',
            workspace=str(self.tmp_path),
        )
        approved = plan.plan_hash
        plan.steps[0].instructions = "TAMPERED"
        router = LLMRouter(current_model="orchestrator", planner_model="gemini/gemini-3.8-flash-high", executor_model="openai/gpt-oss-120b")
        orch = Orchestrator(router=router, workspace=str(self.tmp_path), plans_dir=self.tmp_path / "plans")
        with self.assertRaises(ValueError):
            orch.execute_phase(plan, approved_hash=approved)
        self.assertEqual(orch.state, OrchestratorState.CANCELLED)

    def test_p2_4_string_files_and_commands_coerced_to_list(self):
        plan = parse_plan_from_text(
            "coerce",
            '<PLAN_JSON>{"summary":"s","steps":[{"id":"1","title":"t","files":"a.py","instructions":"do","acceptance":"ok"}],"verify_commands":"pytest","do_not_touch":"README.md"}</PLAN_JSON>',
            workspace=str(self.tmp_path),
        )
        self.assertEqual(plan.steps[0].files, ["a.py"])
        self.assertEqual(plan.verify_commands, ["pytest"])
        self.assertEqual(plan.do_not_touch, ["README.md"])

    def test_p2_5_groq_budget_exceeded_raises_router_error(self):
        from agx.router import RouterError
        with self.assertRaises(RouterError):
            _compute_max_tokens("groq", 8000)
        with self.assertRaises(RouterError):
            _compute_max_tokens("groq", 9000)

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

    def test_issue9_hybrid_cloud_planner_local_executor_locks_compact_and_subagent(self):
        from agx.router import resolve_local_ollama_model
        from agx.subagent import run_subagent

        router = LLMRouter(
            current_model="orchestrator",
            planner_model="gemini/gemini-3.8-flash-high",
            executor_model="ollama/qwen2.5-coder:7b",
        )
        self.assertEqual(resolve_local_ollama_model(router), "ollama/qwen2.5-coder:7b")

        agent = Agent(router=router, workspace=str(self.tmp_path))
        agent.messages.append({"role": "user", "content": "hello"})
        agent.messages.append({"role": "assistant", "content": "world"})

        seen = []
        agent.router.stream_completion = lambda **kwargs: (
            seen.append(kwargs.get("model_override")) or ("summary", "", [], kwargs.get("model_override"))
        )
        agent.compact()
        self.assertEqual(seen, ["ollama/qwen2.5-coder:7b"])

        seen_sub = []
        agent.router.stream_completion = lambda **kwargs: (
            seen_sub.append(kwargs.get("model_override")) or ("report", "", [], kwargs.get("model_override"))
        )
        run_subagent("audit large codebase doc", router=agent.router, workspace=str(self.tmp_path))
        self.assertEqual(seen_sub, ["ollama/qwen2.5-coder:7b"])

    def test_issue9_do_not_touch_blocks_shell_redirection_and_mutating_cmds_in_auto_mode(self):
        from agx.safety import ToolPolicy

        keep = self.tmp_path / "keep.txt"
        keep.write_text("original\n", encoding="utf-8")
        policy = ToolPolicy(
            role="executor",
            workspace=str(self.tmp_path),
            approval_mode="auto",
            do_not_touch=["keep.txt", "newdir/"],
        )

        blocked_cmds = [
            "echo x > keep.txt",
            "echo x >> keep.txt",
            "echo x > newdir/x",
            "rm keep.txt",
            "Set-Content keep.txt hello",
            'python -c "open(\'keep.txt\',\'w\').write(\'x\')"',
        ]
        for cmd in blocked_cmds:
            decision, risk, reason = policy.check("run_command", {"command": cmd})
            self.assertEqual(decision, "deny", f"Expected deny for command: {cmd}")
            self.assertEqual(risk, "HIGH")
            self.assertIn("do_not_touch", reason)

        for allowed_cmd in ["python -m unittest", "git status -sb", "cp keep.txt backup.txt"]:
            decision, _, _ = policy.check("run_command", {"command": allowed_cmd})
            self.assertEqual(decision, "allow", f"Expected allow for command: {allowed_cmd}")

        plan = parse_plan_from_text(
            "dnt shell",
            '<PLAN_JSON>{"summary":"s","steps":[{"id":1,"title":"redir","files":["keep.txt"],"instructions":"modify","acceptance":"ok"}],"verify_commands":[],"do_not_touch":["keep.txt"]}</PLAN_JSON>',
            workspace=str(self.tmp_path),
        )
        router = LLMRouter(current_model="orchestrator", planner_model="gemini/gemini-3.8-flash-high", executor_model="openai/gpt-oss-120b")
        calls = [0]
        def fake_stream(**kwargs):
            calls[0] += 1
            if calls[0] == 1:
                return ("", "", [{"id": "c1", "name": "run_command", "arguments": {"command": "echo x > keep.txt"}}], "openai/gpt-oss-120b")
            return ("blocked", "", [], "openai/gpt-oss-120b")

        router.stream_completion = fake_stream
        orch = Orchestrator(router=router, workspace=str(self.tmp_path), approval_mode="auto", plans_dir=self.tmp_path / "plans")
        res = orch.execute_phase(plan, approved_hash=plan.plan_hash)
        self.assertEqual(keep.read_text(encoding="utf-8"), "original\n")
        self.assertEqual(orch.state, OrchestratorState.FAILED)
        self.assertIn("do_not_touch", res["verification_status"])

    def test_issue9_do_not_touch_nonexistent_directory_rule(self):
        from agx.safety import ToolPolicy

        policy = ToolPolicy(
            role="executor",
            workspace=str(self.tmp_path),
            approval_mode="auto",
            do_not_touch=["newdir/", "docs/private/"],
        )
        for denied_path in ["newdir/x", "newdir/sub/a.py", "sub/../newdir/x", "docs/private/secret.md"]:
            self.assertEqual(
                policy.check("write_file", {"path": denied_path, "content": "x"})[0],
                "deny",
                f"Expected deny for write_file to {denied_path}",
            )
            self.assertEqual(
                policy.check("edit_file", {"path": denied_path, "target": "a", "replacement": "b"})[0],
                "deny",
                f"Expected deny for edit_file to {denied_path}",
            )
        self.assertEqual(
            policy.check("write_file", {"path": "newdir_other/x", "content": "x"})[0],
            "allow",
        )

    def test_orchestrator_interactive_menu_and_persistence(self):
        cfg_file = self.tmp_path / "orchestrator.json"
        sample_models = [
            {"num": "1", "id": "orchestrator", "name": "orchestrator", "provider": "ORCHESTRATOR", "params": "Dual", "desc": "Dual"},
            {"num": "2", "id": "openai/gpt-oss-120b", "name": "Groq 120B", "provider": "GROQ", "params": "120B", "desc": "Fast"},
            {"num": "3", "id": "gemini/gemini-3.8-flash", "name": "Gemini Flash", "provider": "GEMINI", "params": "Flash", "desc": "1M", "supports_effort": True, "efforts": ["low", "medium", "high"], "default_effort": "high"},
        ]
        with patch("agx.config.CONFIG_DIR", self.tmp_path), \
             patch("agx.config.ORCHESTRATOR_CONFIG_FILE", cfg_file), \
             patch("agx.cli.get_active_available_models", return_value=sample_models), \
             patch("agx.cli._is_interactive_tty", return_value=True), \
             patch("agx.cli.interactive_select") as mock_sel, \
             patch("agx.cli.console.print") as mock_print:
            router = LLMRouter(current_model="orchestrator", planner_model="openai/gpt-oss-120b", executor_model="openai/gpt-oss-120b")
            agent = Agent(router=router, workspace=str(self.tmp_path))

            # Menu: choose planner -> pick gemini (high) -> choose executor -> pick groq -> done
            mock_sel.side_effect = [
                {"id": "planner"},
                {"id": "gemini/gemini-3.8-flash", "selected_effort": "high"},
                {"id": "executor"},
                {"id": "openai/gpt-oss-120b"},
                {"id": "done"},
            ]
            handle_slash_command("/orchestrator", agent)

            self.assertEqual(agent.router.planner_model, "gemini/gemini-3.8-flash-high")
            self.assertEqual(agent.router.executor_model, "openai/gpt-oss-120b")
            saved = json.loads(cfg_file.read_text(encoding="utf-8"))
            self.assertEqual(saved["planner_model"], "gemini/gemini-3.8-flash-high")
            self.assertEqual(saved["executor_model"], "openai/gpt-oss-120b")
            # Panel must be printed first
            self.assertTrue(any(c.args and hasattr(c.args[0], "renderable") for c in mock_print.call_args_list))

    def test_orchestrator_bare_non_tty_skips_interactive_select(self):
        with patch("agx.cli._is_interactive_tty", return_value=False), \
             patch("agx.cli.interactive_select") as mock_sel, \
             patch("agx.cli.console.print") as mock_print:
            router = LLMRouter(current_model="orchestrator")
            agent = Agent(router=router, workspace=str(self.tmp_path))
            handle_slash_command("/orchestrator", agent)
            mock_sel.assert_not_called()
            self.assertTrue(any(c.args and hasattr(c.args[0], "renderable") for c in mock_print.call_args_list))

    def test_orchestrator_role_picker_excludes_meta_and_maps_gemini_effort(self):
        cfg_file = self.tmp_path / "orchestrator.json"
        sample_models = [
            {"num": "1", "id": "orchestrator", "name": "orchestrator", "provider": "ORCHESTRATOR", "params": "Dual", "desc": "Dual"},
            {"num": "2", "id": "openai/gpt-oss-120b", "name": "Groq 120B", "provider": "GROQ", "params": "120B", "desc": "Fast"},
            {"num": "3", "id": "gemini/gemini-3.8-flash", "name": "Gemini Flash", "provider": "GEMINI", "params": "Flash", "desc": "1M", "supports_effort": True, "efforts": ["low", "medium", "high"], "default_effort": "high"},
        ]
        with patch("agx.config.CONFIG_DIR", self.tmp_path), \
             patch("agx.config.ORCHESTRATOR_CONFIG_FILE", cfg_file), \
             patch("agx.cli.get_active_available_models", return_value=sample_models), \
             patch("agx.cli.interactive_select") as mock_sel:
            router = LLMRouter(current_model="orchestrator", planner_model="gemini/gemini-3.8-flash-high", executor_model="openai/gpt-oss-120b")
            agent = Agent(router=router, workspace=str(self.tmp_path))

            mock_sel.return_value = {"id": "gemini/gemini-3.8-flash", "selected_effort": "low"}
            handle_slash_command("/orchestrator planner", agent)
            passed_opts = mock_sel.call_args.kwargs["options"]
            self.assertTrue(all(o["id"] != "orchestrator" for o in passed_opts))
            self.assertEqual([o["num"] for o in passed_opts], ["1", "2"])
            self.assertEqual(agent.router.planner_model, "gemini/gemini-3.8-flash")

            mock_sel.return_value = {"id": "gemini/gemini-3.8-flash", "selected_effort": "high"}
            handle_slash_command("/orchestrator executor", agent)
            self.assertEqual(agent.router.executor_model, "gemini/gemini-3.8-flash-high")

    def test_orchestrator_rejects_meta_mode_and_numeric_index_skips_orchestrator(self):
        cfg_file = self.tmp_path / "orchestrator.json"
        sample_models = [
            {"num": "1", "id": "orchestrator", "name": "orchestrator", "provider": "ORCHESTRATOR", "params": "Dual", "desc": "Dual"},
            {"num": "2", "id": "openai/gpt-oss-120b", "name": "Groq 120B", "provider": "GROQ", "params": "120B", "desc": "Fast"},
            {"num": "3", "id": "nvidia/nemotron-3-ultra-550b-a55b", "name": "Nvidia 550B", "provider": "NVIDIA", "params": "550B", "desc": "Deep"},
        ]
        with patch("agx.config.CONFIG_DIR", self.tmp_path), \
             patch("agx.config.ORCHESTRATOR_CONFIG_FILE", cfg_file), \
             patch("agx.cli.get_active_available_models", return_value=sample_models):
            router = LLMRouter(current_model="orchestrator", planner_model="nvidia/nemotron-3-ultra-550b-a55b", executor_model="openai/gpt-oss-120b")
            agent = Agent(router=router, workspace=str(self.tmp_path))

            # Index 1 must pick the first concrete model, NOT 'orchestrator'
            handle_slash_command("/orchestrator planner 1", agent)
            self.assertEqual(agent.router.planner_model, "openai/gpt-oss-120b")

            # Explicit meta mode must be rejected without altering config
            handle_slash_command("/orchestrator planner orchestrator", agent)
            self.assertEqual(agent.router.planner_model, "openai/gpt-oss-120b")

            with self.assertRaises(ValueError):
                router.set_orchestrator_models(planner_model="orchestrator")
            with self.assertRaises(ValueError):
                router.set_orchestrator_models(executor_model="auto")

            # Fallbacks should strip meta aliases silently
            router.set_orchestrator_models(planner_fallbacks=["orchestrator", "auto", "openai/gpt-oss-120b"], persist=False)
            self.assertEqual(router.planner_fallbacks, ["openai/gpt-oss-120b"])

    def test_model_selecting_orchestrator_opens_role_config_in_tty(self):
        cfg_file = self.tmp_path / "orchestrator.json"
        sample_models = [
            {"num": "1", "id": "orchestrator", "name": "orchestrator", "provider": "ORCHESTRATOR", "params": "Dual", "desc": "Dual"},
            {"num": "2", "id": "openai/gpt-oss-120b", "name": "Groq 120B", "provider": "GROQ", "params": "120B", "desc": "Fast"},
            {"num": "3", "id": "gemini/gemini-3.8-flash", "name": "Gemini Flash", "provider": "GEMINI", "params": "Flash", "desc": "1M"},
        ]
        with patch("agx.config.CONFIG_DIR", self.tmp_path), \
             patch("agx.config.ORCHESTRATOR_CONFIG_FILE", cfg_file), \
             patch("agx.cli.get_active_available_models", return_value=sample_models), \
             patch("agx.cli._is_interactive_tty", return_value=True), \
             patch("agx.cli.interactive_select") as mock_sel:
            router = LLMRouter(current_model="openai/gpt-oss-120b", planner_model="openai/gpt-oss-120b", executor_model="openai/gpt-oss-120b")
            agent = Agent(router=router, workspace=str(self.tmp_path))
            agent.last_resolved_model = "openai/gpt-oss-120b"

            mock_sel.side_effect = [
                {"id": "orchestrator"},
                {"id": "planner"},
                {"id": "gemini/gemini-3.8-flash", "selected_effort": "high"},
            ]
            handle_slash_command("/model", agent)
            self.assertEqual(agent.router.current_model, "orchestrator")
            self.assertIsNone(agent.last_resolved_model)
            self.assertEqual(agent.router.planner_model, "gemini/gemini-3.8-flash-high")

    def test_orchestrator_completer_suggestions(self):
        from prompt_toolkit.document import Document
        from agx.ui import AGXCompleter

        sample_models = [
            {"num": "1", "id": "orchestrator", "name": "orchestrator", "provider": "ORCHESTRATOR", "params": "Dual", "desc": "Dual"},
            {"num": "2", "id": "openai/gpt-oss-120b", "name": "Groq 120B", "provider": "GROQ", "params": "120B", "desc": "Fast"},
            {"num": "3", "id": "gemini/gemini-3.8-flash", "name": "Gemini Flash", "provider": "GEMINI", "params": "Flash", "desc": "1M"},
        ]
        completer = AGXCompleter(workspace=str(self.tmp_path))
        with patch("agx.ui.get_active_available_models", return_value=sample_models):
            subs = [c.text for c in completer.get_completions(Document("/orchestrator "), MagicMock())]
            self.assertEqual(subs, ["on", "planner", "executor", "fallback"])

            p_models = [c.text for c in completer.get_completions(Document("/orchestrator planner "), MagicMock())]
            self.assertNotIn("orchestrator", p_models)
            self.assertIn("openai/gpt-oss-120b", p_models)
            self.assertIn("gemini/gemini-3.8-flash", p_models)

            e_models = [c.text for c in completer.get_completions(Document("/orch executor "), MagicMock())]
            self.assertNotIn("orchestrator", e_models)
            self.assertIn("openai/gpt-oss-120b", e_models)

            fb_roles = [c.text for c in completer.get_completions(Document("/orchestrator fallback "), MagicMock())]
            self.assertEqual(fb_roles, ["planner", "executor"])

            fb_models = [c.text for c in completer.get_completions(Document("/orchestrator fallback planner "), MagicMock())]
            self.assertIn("none", fb_models)
            self.assertIn("openai/gpt-oss-120b", fb_models)
            self.assertNotIn("orchestrator", fb_models)

    def test_print_models_badges_help_and_compacted_full_width(self):
        import io
        from rich.console import Console
        from agx.ui import print_models, print_help, print_conversation_compacted

        buf = io.StringIO()
        test_console = Console(file=buf, force_terminal=False, width=120)
        with patch("agx.ui.console", test_console), \
             patch("agx.config.load_api_keys", return_value={"GROQ_API_KEY": "gsk_test", "GEMINI_API_KEY": "gem_test"}):
            print_models(
                "orchestrator",
                planner_model="gemini/gemini-3.8-flash-high",
                executor_model="openai/gpt-oss-120b",
            )
        models_out = buf.getvalue()
        self.assertIn("PLANNER", models_out)
        self.assertIn("EXECUTOR", models_out)

        buf2 = io.StringIO()
        test_console2 = Console(file=buf2, force_terminal=False, width=120)
        with patch("agx.ui.console", test_console2):
            print_help()
        help_out = buf2.getvalue()
        self.assertIn("/orchestrator", help_out)
        self.assertIn("/plan", help_out)

        buf3 = io.StringIO()
        test_console3 = Console(file=buf3, force_terminal=False, width=100)
        with patch("agx.ui.console", test_console3):
            print_conversation_compacted()
        comp_lines = [l for l in buf3.getvalue().splitlines() if "Conversation compacted" in l]
        self.assertEqual(len(comp_lines), 1)
        self.assertEqual(len(comp_lines[0]), 100)

    def test_issue12_prompt_numeric_completion_enter_selects_exact_index(self):
        import asyncio
        from prompt_toolkit.buffer import CompletionState
        from prompt_toolkit.document import Document
        from prompt_toolkit.input import DummyInput
        from prompt_toolkit.output import DummyOutput
        from agx.ui import AGXCompleter, create_prompt_session

        sample_models = [
            {"num": "1", "id": "orchestrator", "name": "orchestrator", "provider": "ORCHESTRATOR", "params": "Dual", "desc": "Dual"},
            {"num": "2", "id": "openai/gpt-oss-120b", "name": "Groq LPU (gpt-oss-120b)", "provider": "GROQ", "params": "120B", "desc": "Fast"},
            {"num": "3", "id": "nvidia/nemotron-3-ultra-550b-a55b", "name": "Nvidia NIM (nemotron-550b)", "provider": "NVIDIA", "params": "550B", "desc": "Deep"},
            {"num": "4", "id": "qwen/qwen3.8-27b", "name": "Groq LPU (qwen-27b)", "provider": "GROQ", "params": "27B", "desc": "Fast"},
            {"num": "5", "id": "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning", "name": "Nvidia NIM (nemotron-30b)", "provider": "NVIDIA", "params": "30B", "desc": "Fast"},
            {"num": "6", "id": "gemini/gemini-3.8-flash", "name": "Google Gemini 3.8 Flash", "provider": "GEMINI", "params": "Flash", "desc": "1M"},
        ]

        session = create_prompt_session(workspace=str(self.tmp_path), input=DummyInput(), output=DummyOutput())
        on_enter = next(
            b.handler
            for r in session.app.key_bindings.registries
            for b in r.bindings
            if getattr(b.handler, "__name__", "") == "on_enter"
        )
        completer = AGXCompleter(workspace=str(self.tmp_path))

        def _simulate_enter(text: str) -> str:
            session.default_buffer.reset(document=Document(text, cursor_position=len(text)))
            comps = list(completer.get_completions(session.default_buffer.document, MagicMock()))
            session.default_buffer.complete_state = (
                CompletionState(session.default_buffer.document, completions=comps) if comps else None
            )
            event = MagicMock()
            event.current_buffer = session.default_buffer
            with patch.object(session.default_buffer, "validate_and_handle"):
                on_enter(event)
            return session.default_buffer.text

        async def _run():
            with patch("agx.ui.get_active_available_models", return_value=sample_models):
                self.assertEqual(
                    _simulate_enter("/orchestrator planner 2"),
                    "/orchestrator planner nvidia/nemotron-3-ultra-550b-a55b",
                )
                self.assertEqual(
                    _simulate_enter("/orchestrator planner 5"),
                    "/orchestrator planner gemini/gemini-3.8-flash",
                )
                self.assertEqual(
                    _simulate_enter("/model 2"),
                    "/model openai/gpt-oss-120b",
                )
                # Out-of-range index must NOT auto-accept a wrong model
                self.assertEqual(_simulate_enter("/orchestrator planner 99"), "/orchestrator planner 99")

        asyncio.run(_run())

    def test_issue12_local_model_number_resolution_and_invalid_numeric_or_effort(self):
        cfg_file = self.tmp_path / "orchestrator.json"
        fake_keys = {
            "GROQ_API_KEY": "gsk_test",
            "NVIDIA_API_KEY": "nv_test",
            "GEMINI_API_KEY": "gem_test",
            "OLLAMA_BASE_URL": "http://localhost:11434/v1",
        }
        with patch("agx.config.CONFIG_DIR", self.tmp_path), \
             patch("agx.config.ORCHESTRATOR_CONFIG_FILE", cfg_file), \
             patch("agx.config.load_api_keys", return_value=fake_keys), \
             patch("agx.config.discover_local_models", side_effect=lambda prov, timeout=0.8: ["ollama/llama9"] if prov == "ollama" else []):
            from agx.cli import get_selectable_role_models
            role_models = get_selectable_role_models(discover_local=True)
            local_entry = next(m for m in role_models if m["id"] == "ollama/llama9")
            local_num = local_entry["num"]

            # Must resolve to the exact local model, never to Gemini via digit substring
            self.assertEqual(resolve_model_argument(local_num, allow_orchestrator=False), "ollama/llama9")

            router = LLMRouter(
                current_model="orchestrator",
                planner_model="gemini/gemini-3.8-flash-high",
                executor_model="openai/gpt-oss-120b",
            )
            agent = Agent(router=router, workspace=str(self.tmp_path))
            handle_slash_command(f"/orchestrator planner {local_num}", agent)
            self.assertEqual(agent.router.planner_model, "ollama/llama9")

            # Out-of-range numbers and bare effort keywords must raise ValueError
            with self.assertRaises(ValueError):
                resolve_model_argument("99", allow_orchestrator=False)
            with self.assertRaises(ValueError):
                resolve_model_argument("medium", allow_orchestrator=False)

            handle_slash_command("/orchestrator planner 99", agent)
            self.assertEqual(agent.router.planner_model, "ollama/llama9")
            handle_slash_command("/orchestrator planner medium", agent)
            self.assertEqual(agent.router.planner_model, "ollama/llama9")

            agent.router.set_model("openai/gpt-oss-120b")
            handle_slash_command("/model 99", agent)
            self.assertEqual(agent.router.current_model, "openai/gpt-oss-120b")
            handle_slash_command("/model medium", agent)
            self.assertEqual(agent.router.current_model, "openai/gpt-oss-120b")

    def test_issue12_effort_preserved_in_subagent_and_orchestrator_medium(self):
        from agx.subagent import run_subagent

        cfg_file = self.tmp_path / "orchestrator.json"
        captured_kwargs = []

        def _fake_create(**kwargs):
            captured_kwargs.append(kwargs)
            ch = MagicMock()
            ch.choices = [MagicMock()]
            ch.choices[0].delta.content = '<PLAN_JSON>{"summary":"ok","steps":[{"id":1,"title":"s","files":[],"instructions":"i","acceptance":"a"}],"verify_commands":[]}</PLAN_JSON>'
            ch.choices[0].delta.reasoning_content = None
            ch.choices[0].delta.tool_calls = None
            raw = MagicMock()
            raw.headers = {}
            raw.parse.return_value = [ch]
            return raw

        with patch("agx.config.CONFIG_DIR", self.tmp_path), \
             patch("agx.config.ORCHESTRATOR_CONFIG_FILE", cfg_file), \
             patch("agx.config.load_api_keys", return_value={"GEMINI_API_KEY": "gem_test"}):
            # 1. Subagent preserves user's medium effort on Gemini
            router_sub = LLMRouter(current_model="gemini/gemini-3.8-flash")
            router_sub.set_model("gemini/gemini-3.8-flash", effort="medium")
            mock_gem = MagicMock()
            mock_gem.chat.completions.with_raw_response.create.side_effect = _fake_create
            router_sub.clients["gemini"] = mock_gem

            run_subagent("audit large codebase", router=router_sub, workspace=str(self.tmp_path))
            self.assertTrue(captured_kwargs)
            self.assertEqual(captured_kwargs[-1]["reasoning_effort"], "medium")

            # 2. Orchestrator persists and sends per-role medium effort
            captured_kwargs.clear()
            router = LLMRouter(
                current_model="orchestrator",
                planner_model="openai/gpt-oss-120b",
                executor_model="openai/gpt-oss-120b",
            )
            router.clients["gemini"] = mock_gem
            agent = Agent(router=router, workspace=str(self.tmp_path))
            handle_slash_command("/orchestrator planner gemini medium", agent)

            self.assertEqual(agent.router.planner_model, "gemini/gemini-3.8-flash")
            self.assertEqual(agent.router.planner_effort, "medium")
            saved = json.loads(cfg_file.read_text(encoding="utf-8"))
            self.assertEqual(saved["planner_effort"], "medium")

            tb_plain = make_toolbar(agent)().value
            self.assertIn("[MEDIUM]", tb_plain)

            orch = Orchestrator(router=agent.router, workspace=str(self.tmp_path), plans_dir=self.tmp_path / "plans")
            orch.plan_phase("plan something")
            self.assertTrue(captured_kwargs)
            self.assertEqual(captured_kwargs[-1]["reasoning_effort"], "medium")

            # Switching planner to non-Gemini clears planner_effort
            handle_slash_command("/orchestrator planner openai/gpt-oss-120b", agent)
            self.assertIsNone(agent.router.planner_effort)

    def test_issue12_startup_meta_mode_guard_warns_and_falls_back(self):
        cfg_file = self.tmp_path / "orchestrator.json"
        cfg_file.write_text(
            json.dumps({
                "planner_model": "orchestrator",
                "executor_model": "auto",
                "planner_fallbacks": ["orchestrator", "openai/gpt-oss-120b"],
                "executor_fallbacks": ["hybrid"],
            }),
            encoding="utf-8",
        )
        with patch("agx.config.CONFIG_DIR", self.tmp_path), \
             patch("agx.config.ORCHESTRATOR_CONFIG_FILE", cfg_file):
            # Explicit CLI args like --planner orchestrator must warn & fall back, never crash
            router_arg = LLMRouter(current_model="orchestrator", planner_model="orchestrator", executor_model="auto")
            self.assertNotIn(router_arg.planner_model.lower(), config.META_MODEL_MODES)
            self.assertNotIn(router_arg.executor_model.lower(), config.META_MODEL_MODES)
            self.assertTrue(len(router_arg.config_warnings) >= 2)

            # Corrupted orchestrator.json loads clean defaults and strips meta fallbacks
            loaded_cfg = config.load_orchestrator_config()
            self.assertNotIn(loaded_cfg["planner_model"].lower(), config.META_MODEL_MODES)
            self.assertNotIn(loaded_cfg["executor_model"].lower(), config.META_MODEL_MODES)
            self.assertEqual(loaded_cfg["planner_fallbacks"], ["openai/gpt-oss-120b"])
            self.assertEqual(loaded_cfg["executor_fallbacks"], [])

    def test_issue13_explicit_pinned_effort_overrides_saved_role_effort(self):
        cfg_file = self.tmp_path / "orchestrator.json"
        cfg_file.write_text(
            json.dumps({
                "planner_model": "gemini/gemini-3.8-flash",
                "planner_effort": "low",
                "executor_model": "gemini/gemini-3.8-flash",
                "executor_effort": "low",
            }),
            encoding="utf-8",
        )
        captured = []

        def _fake_create(**kwargs):
            captured.append(kwargs)
            ch = MagicMock()
            ch.choices = [MagicMock()]
            ch.choices[0].delta.content = '<PLAN_JSON>{"summary":"ok","steps":[{"id":1,"title":"s","files":[],"instructions":"i","acceptance":"a"}],"verify_commands":[]}</PLAN_JSON>'
            ch.choices[0].delta.reasoning_content = None
            ch.choices[0].delta.tool_calls = None
            raw = MagicMock()
            raw.headers = {}
            raw.parse.return_value = [ch]
            return raw

        with patch("agx.config.CONFIG_DIR", self.tmp_path), \
             patch("agx.config.ORCHESTRATOR_CONFIG_FILE", cfg_file):
            router = LLMRouter(current_model="orchestrator")
            mock_gem = MagicMock()
            mock_gem.chat.completions.with_raw_response.create.side_effect = _fake_create
            router.clients["gemini"] = mock_gem

            router.set_model("orchestrator", effort="high")

            # Normal executor chat turn must honor explicit pinned_effort over saved low
            router.stream_completion(messages=[{"role": "user", "content": "hi"}])
            self.assertEqual(captured[-1]["reasoning_effort"], "high")

            # Orchestrator plan_phase and execute_phase must both honor pinned_effort
            orch = Orchestrator(router=router, workspace=str(self.tmp_path), plans_dir=self.tmp_path / "plans")
            plan = orch.plan_phase("plan high")
            self.assertEqual(captured[-1]["reasoning_effort"], "high")
            orch.execute_phase(plan, approved_hash=plan.plan_hash)
            self.assertEqual(captured[-1]["reasoning_effort"], "high")

    def test_issue13_cli_override_and_corrupt_config_do_not_inherit_stale_effort(self):
        cfg_file = self.tmp_path / "orchestrator.json"
        cfg_file.write_text(
            json.dumps({
                "planner_model": "gemini/gemini-3.8-flash-high",
                "planner_effort": "high",
                "executor_model": "gemini/gemini-3.8-flash-high",
                "executor_effort": "high",
            }),
            encoding="utf-8",
        )
        captured = []

        def _fake_create(**kwargs):
            captured.append(kwargs)
            ch = MagicMock()
            ch.choices = [MagicMock()]
            ch.choices[0].delta.content = '<PLAN_JSON>{"summary":"ok","steps":[{"id":1,"title":"s","files":[],"instructions":"i","acceptance":"a"}],"verify_commands":[]}</PLAN_JSON>'
            ch.choices[0].delta.reasoning_content = None
            ch.choices[0].delta.tool_calls = None
            raw = MagicMock()
            raw.headers = {}
            raw.parse.return_value = [ch]
            return raw

        with patch("agx.config.CONFIG_DIR", self.tmp_path), \
             patch("agx.config.ORCHESTRATOR_CONFIG_FILE", cfg_file):
            # CLI override --planner gemini/gemini-3.8-flash must NOT inherit saved 'high'
            router = LLMRouter(current_model="orchestrator", planner_model="gemini/gemini-3.8-flash")
            self.assertIsNone(router.planner_effort)
            self.assertEqual(router.resolve_role_effort("planner"), "low")
            mock_gem = MagicMock()
            mock_gem.chat.completions.with_raw_response.create.side_effect = _fake_create
            router.clients["gemini"] = mock_gem

            orch = Orchestrator(router=router, workspace=str(self.tmp_path), plans_dir=self.tmp_path / "plans")
            orch.plan_phase("plan low")
            self.assertEqual(captured[-1]["reasoning_effort"], "low")

            # Invalid meta-mode fallback must NOT inherit saved 'medium'
            cfg_file.write_text(
                json.dumps({"planner_model": "gemini/gemini-3.8-flash", "planner_effort": "medium"}),
                encoding="utf-8",
            )
            router_bad = LLMRouter(current_model="orchestrator", planner_model="orchestrator")
            self.assertNotEqual(router_bad.planner_effort, "medium")

            # Corrupted orchestrator.json with meta-mode drops stale effort
            cfg_file.write_text(
                json.dumps({"planner_model": "orchestrator", "planner_effort": "high"}),
                encoding="utf-8",
            )
            self.assertIsNone(config.load_orchestrator_config()["planner_effort"])

    def test_issue13_no_effort_leak_from_high_executor_to_plain_planner(self):
        cfg_file = self.tmp_path / "orchestrator.json"
        # Legacy config without effort fields
        cfg_file.write_text(
            json.dumps({
                "planner_model": "gemini/gemini-3.8-flash",
                "executor_model": "gemini/gemini-3.8-flash-high",
            }),
            encoding="utf-8",
        )
        captured = []

        def _fake_create(**kwargs):
            captured.append(kwargs)
            ch = MagicMock()
            ch.choices = [MagicMock()]
            ch.choices[0].delta.content = '<PLAN_JSON>{"summary":"ok","steps":[{"id":1,"title":"s","files":[],"instructions":"i","acceptance":"a"}],"verify_commands":[]}</PLAN_JSON>'
            ch.choices[0].delta.reasoning_content = None
            ch.choices[0].delta.tool_calls = None
            raw = MagicMock()
            raw.headers = {}
            raw.parse.return_value = [ch]
            return raw

        with patch("agx.config.CONFIG_DIR", self.tmp_path), \
             patch("agx.config.ORCHESTRATOR_CONFIG_FILE", cfg_file):
            router = LLMRouter(current_model="orchestrator")
            mock_gem = MagicMock()
            mock_gem.chat.completions.with_raw_response.create.side_effect = _fake_create
            router.clients["gemini"] = mock_gem

            # Normal chat turn uses -high executor -> high
            router.stream_completion(messages=[{"role": "user", "content": "hi"}])
            self.assertEqual(captured[-1]["reasoning_effort"], "high")

            # Next planner call uses plain flash -> must be low (no cross-role leak!)
            orch = Orchestrator(router=router, workspace=str(self.tmp_path), plans_dir=self.tmp_path / "plans")
            orch.plan_phase("plan plain")
            self.assertEqual(captured[-1]["reasoning_effort"], "low")

    def test_issue14_manual_switch_resets_effort_and_labels_escape_markup(self):
        import io
        from rich.console import Console

        cfg_file = self.tmp_path / "orchestrator.json"
        cfg_file.write_text(
            json.dumps({
                "planner_model": "gemini/gemini-3.8-flash",
                "executor_model": "gemini/gemini-3.8-flash-high",
            }),
            encoding="utf-8",
        )
        captured = []

        def _fake_create(**kwargs):
            captured.append(kwargs)
            ch = MagicMock()
            ch.choices = [MagicMock()]
            ch.choices[0].delta.content = "ok"
            ch.choices[0].delta.reasoning_content = None
            ch.choices[0].delta.tool_calls = None
            raw = MagicMock()
            raw.headers = {}
            raw.parse.return_value = [ch]
            return raw

        with patch("agx.config.CONFIG_DIR", self.tmp_path), \
             patch("agx.config.ORCHESTRATOR_CONFIG_FILE", cfg_file):
            router = LLMRouter(current_model="orchestrator")
            mock_gem = MagicMock()
            mock_gem.chat.completions.with_raw_response.create.side_effect = _fake_create
            router.clients["gemini"] = mock_gem
            agent = Agent(router=router, workspace=str(self.tmp_path))

            # 1. Run -high executor turn -> sets current_effort='high'
            router.stream_completion(messages=[{"role": "user", "content": "hi"}])
            self.assertEqual(router.current_effort, "high")
            self.assertEqual(captured[-1]["reasoning_effort"], "high")

            # 2. Display labels & toolbar must match resolve_role_effort (planner [LOW], NOT [HIGH])
            disp = agent.get_model_display_name()
            self.assertIn("P: Google Gemini 3.8 Flash [LOW]", disp)
            self.assertIn("E: Google Gemini 3.8 Flash [HIGH]", disp)
            with patch("agx.cli.get_live_terminal_columns", return_value=140):
                tb_val = make_toolbar(agent)().value
            self.assertIn("[LOW]", tb_val)
            self.assertIn("[HIGH]", tb_val)

            # 3. /orchestrator panel must render literal [low] and [high] instead of swallowing Rich tags
            buf = io.StringIO()
            test_console = Console(file=buf, force_terminal=False, width=120)
            with patch("agx.cli.console", test_console), patch("agx.cli._is_interactive_tty", return_value=False):
                handle_slash_command("/orchestrator", agent)
            panel_out = buf.getvalue()
            self.assertIn("[low]", panel_out)
            self.assertIn("[high]", panel_out)

            # 4. Switching manually to plain flash must reset current_effort to 'low'
            handle_slash_command("/model gemini/gemini-3.8-flash", agent)
            self.assertEqual(router.current_effort, "low")
            self.assertIsNone(router.pinned_effort)
            router.stream_completion(messages=[{"role": "user", "content": "manual"}])
            self.assertEqual(captured[-1]["reasoning_effort"], "low")


if __name__ == "__main__":
    unittest.main()
