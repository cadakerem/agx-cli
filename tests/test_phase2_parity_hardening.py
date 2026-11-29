"""
test_phase2_parity_hardening.py - Regression tests for Issue #108 (Antigravity 1.5.14-1.5.18 parity & hardening).
"""

import io
import os
import re
import sys
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock

sys.path.insert(0, str(Path(__file__).parent))

from rich.console import Console
from agx.agent import Agent
from agx.router import LLMRouter
from agx.cli import handle_slash_command, resolve_model_argument
from agx.config import VERIFIED_CODING_MODELS
from agx.ui import AVAILABLE_MODELS
from agx.tools import execute_tool, tool_fetch_url, TOOL_SCHEMAS
from agx.safety import is_critical_action
from agx.pacer import MarkdownStreamer
from agx.remote import TelegramRemoteBridge
from agx.usage import TRACKER
from agx.symlinks import load_skills


class TestPhase2ParityAndHardening(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def test_thinking_slash_command_toggles_runtime_verbose_thought(self):
        agent = Agent(workspace=self.test_dir)
        agent.verbose_thought = False

        handle_slash_command("/thinking on", agent)
        self.assertTrue(agent.verbose_thought)

        handle_slash_command("/thinking off", agent)
        self.assertFalse(agent.verbose_thought)

        handle_slash_command("/thinking", agent)
        self.assertTrue(agent.verbose_thought)

    def test_update_steps_tool_and_auto_hide_checklist(self):
        from agx.ui import format_steps_checklist_lines

        tool_names = [t["function"]["name"] for t in TOOL_SCHEMAS]
        self.assertIn("update_steps", tool_names)

        steps_10 = [{"title": f"Step {i}", "status": "done" if i < 6 else ("in_progress" if i == 6 else "pending")} for i in range(1, 11)]
        agent = Agent(workspace=self.test_dir)
        res = execute_tool("update_steps", {"steps": steps_10}, agent=agent, workspace=self.test_dir)
        self.assertIn("5/10", res)
        self.assertEqual(len(agent.active_steps), 10)

        lines = format_steps_checklist_lines(agent.active_steps, max_cols=80)
        rendered = "\n".join("".join(seg[1] for seg in l) for l in lines)
        self.assertIn("5/10", rendered)
        self.assertIn("earlier", rendered)
        self.assertIn("more", rendered)

        all_done = [{"title": f"Step {i}", "status": "done"} for i in range(1, 4)]
        execute_tool("update_steps", {"steps": all_done}, agent=agent, workspace=self.test_dir)
        self.assertEqual(format_steps_checklist_lines(agent.active_steps, max_cols=80), [])

    def test_pacer_buffered_table_alignment_and_clean_headings(self):
        buf = io.StringIO()
        test_console = Console(file=buf, force_terminal=False, width=100)
        streamer = MarkdownStreamer(target_console=test_console)

        streamer.write_chunk("## Clean Section Title\n")
        streamer.write_chunk("| Name | Status |\n|---|---|\n| alpha | ready |\n| longername | ok |\n")
        streamer.write_chunk("After table.\n")
        streamer.flush()

        out = buf.getvalue()
        self.assertIn("Clean Section Title", out)
        self.assertNotIn("## Clean Section Title", out)
        # Buffered Rich table uses box-drawing borders instead of raw markdown separator "|---|"
        self.assertNotIn("|---|---|", out)
        self.assertIn("alpha", out)
        self.assertIn("longername", out)

    def test_workspace_relative_path_resolution_for_file_tools(self):
        other_cwd = tempfile.mkdtemp()
        try:
            old_cwd = os.getcwd()
            os.chdir(other_cwd)
            try:
                res_w = execute_tool(
                    "write_file",
                    {"path": "sub/hello.txt", "content": "line1\nline2\n"},
                    workspace=self.test_dir,
                )
                self.assertIn("Success", res_w)
                target = Path(self.test_dir) / "sub" / "hello.txt"
                self.assertTrue(target.exists())
                self.assertFalse((Path(other_cwd) / "sub" / "hello.txt").exists())

                res_r = execute_tool("read_file", {"path": "sub/hello.txt"}, workspace=self.test_dir)
                self.assertIn("line1", res_r)

                res_e = execute_tool(
                    "edit_file",
                    {"path": "sub/hello.txt", "target": "line2", "replacement": "line2_edited"},
                    workspace=self.test_dir,
                )
                self.assertIn("Success", res_e)
                self.assertIn("line2_edited", target.read_text(encoding="utf-8"))

                res_l = execute_tool("list_dir", {"path": "sub"}, workspace=self.test_dir)
                self.assertIn("hello.txt", res_l)
            finally:
                os.chdir(old_cwd)
        finally:
            shutil.rmtree(other_cwd, ignore_errors=True)

    def test_security_hardening_file_uri_unc_protected_configs_and_ssrf_cidr(self):
        outside_uri = "file:///C:/outside_dir/secret.txt"
        is_crit, _, _ = is_critical_action("write_file", {"path": outside_uri, "content": "x"}, workspace=self.test_dir)
        self.assertTrue(is_crit)

        unc_path = "\\\\evil-server\\share\\secret.txt"
        is_crit_unc, _, _ = is_critical_action("read_file", {"path": unc_path}, workspace=self.test_dir)
        self.assertTrue(is_crit_unc)

        for rel in [".git/hooks/pre-commit", ".GIT/hooks/pre-commit", "hooks.json", "mcp_config.json", "settings.json", ".env"]:
            crit, _, _ = is_critical_action("write_file", {"path": rel, "content": "{}"}, workspace=self.test_dir)
            self.assertTrue(crit, f"Expected protected config/VCS path to require approval: {rel}")

        self.assertIn("blocked", tool_fetch_url("http://172.16.0.1/admin").lower())
        self.assertIn("blocked", tool_fetch_url("http://[::1]/secret").lower())
        with patch("socket.getaddrinfo", return_value=[(2, 1, 6, "", ("10.0.0.5", 0))]):
            self.assertIn("blocked", tool_fetch_url("https://rebind-test.example.com/").lower())

    def test_model_catalog_consistency_gemma_routing_and_xhigh_effort(self):
        avail_nv30 = next(m for m in AVAILABLE_MODELS if "30b" in m["id"] and m["provider"] == "NVIDIA")
        ver_nv30 = next(m for m in VERIFIED_CODING_MODELS if "30b" in m["id"] and m["provider"] == "nvidia")
        self.assertEqual(avail_nv30["id"], ver_nv30["id"])

        self.assertEqual(resolve_model_argument("openrouter gemma"), "openrouter/google/gemma-4-31b-it:free")

        agent = Agent(workspace=self.test_dir)
        handle_slash_command("/model gemini xhigh", agent)
        self.assertEqual(agent.router.current_model, "gemini/gemini-3.8-flash")
        self.assertEqual(agent.router.current_effort, "xhigh")

    def test_router_effort_does_not_leak_and_tool_schemas_counted(self):
        router = LLMRouter(current_model="auto")
        router.clients["gemini"] = MagicMock()
        router.clients["groq"] = MagicMock()
        router.clients["openrouter"] = MagicMock()

        def _mock_ok(text):
            ch = MagicMock()
            ch.choices = [MagicMock()]
            ch.choices[0].delta.content = text
            ch.choices[0].delta.reasoning_content = None
            ch.choices[0].delta.tool_calls = None
            raw = MagicMock()
            raw.headers = {}
            raw.parse.return_value = [ch]
            return raw

        router.clients["gemini"].chat.completions.with_raw_response.create.return_value = _mock_ok("Arch")
        router.clients["groq"].chat.completions.with_raw_response.create.return_value = _mock_ok("Hi")
        router.clients["openrouter"].chat.completions.with_raw_response.create.return_value = _mock_ok("Large")

        with patch("agx.config.load_api_keys", return_value={"GEMINI_API_KEY": "k1", "GROQ_API_KEY": "k2", "OPENROUTER_API_KEY": "k3"}):
            # Turn 1: deep reasoning -> sets high effort on Gemini
            router.stream_completion(messages=[{"role": "user", "content": "derin mimari tasarla"}])
            self.assertEqual(router.current_effort, "high")

            # Turn 2: simple chat -> Groq, effort must reset so it doesn't leak
            router.stream_completion(messages=[{"role": "user", "content": "merhaba"}])
            self.assertIsNone(router.current_effort)

            # Turn 3: ~5800 token message + TOOL_SCHEMAS (~1800 tokens) > 7000 -> must route away from 8k TPM Groq
            msgs = [{"role": "user", "content": "x" * 23200}]
            _, _, _, used = router.stream_completion(messages=msgs, tools=TOOL_SCHEMAS)
            self.assertEqual(used, "openrouter/nvidia/nemotron-3-ultra-550b-a55b:free")

    def test_system_prompt_query_isolation_and_remote_dynamic_usage(self):
        agent = Agent(workspace=self.test_dir)
        base_prompt = agent.build_system_prompt(force_refresh=True)
        q_prompt = agent.build_system_prompt(force_refresh=True, query="borsa hisse analiz et")
        # Subsequent call without query must return clean base cache, not polluted query prompt
        after_prompt = agent.build_system_prompt()
        self.assertEqual(base_prompt, after_prompt)
        if q_prompt != base_prompt:
            self.assertNotEqual(after_prompt, q_prompt)

        bridge = TelegramRemoteBridge(agent=agent, bot_token="fake", allowed_chat_ids=[5716841896])
        bridge.client.send_message = MagicMock()
        orig_providers = dict(TRACKER.data.get("providers", {}))
        try:
            TRACKER.data.setdefault("providers", {})["gemini"] = {"requests": 10, "tokens": 100}
            TRACKER.data.setdefault("providers", {})["openrouter"] = {"requests": 5, "tokens": 100}
            with patch.dict("agx.config.KEYS", {"GEMINI_API_KEY": "g", "OPENROUTER_API_KEY": "o"}, clear=True):
                bridge._handle_command(5716841896, "/usage")
        finally:
            TRACKER.data["providers"] = orig_providers
        sent = bridge.client.send_message.call_args[0][1]
        self.assertIn("1,490", sent)
        self.assertIn("195", sent)

    def test_symlinks_gemini_precedence_and_multiline_yaml(self):
        fake_home = Path(self.test_dir)
        gem_skill = fake_home / ".gemini" / "skills" / "dup-skill"
        agt_skill = fake_home / ".agents" / "skills" / "dup-skill"
        gem_skill.mkdir(parents=True)
        agt_skill.mkdir(parents=True)
        (gem_skill / "SKILL.md").write_text(
            "---\nname: dup-skill\ndescription: |\n  Gemini wins: line one\n  line two\n---\nBody",
            encoding="utf-8",
        )
        (agt_skill / "SKILL.md").write_text(
            "---\nname: dup-skill\ndescription: Agents version\n---\nBody",
            encoding="utf-8",
        )

        with patch("agx.symlinks.SKILLS_DIR", fake_home / "nonexistent_skills"), \
             patch("pathlib.Path.home", return_value=fake_home):
            skills = load_skills()
            dup = next(s for s in skills if s["name"] == "dup-skill")
            self.assertIn("Gemini wins: line one", dup["description"])

        # Plugin skills under ~/.gemini/config/plugins must also take precedence over ~/.agents/skills
        plugin_skill = fake_home / ".gemini" / "config" / "plugins" / "demo" / "skills" / "plugin-dup"
        agt_plugin = fake_home / ".agents" / "skills" / "plugin-dup"
        plugin_skill.mkdir(parents=True)
        agt_plugin.mkdir(parents=True)
        (plugin_skill / "SKILL.md").write_text("---\nname: plugin-dup\ndescription: Gemini plugin\n---\n", encoding="utf-8")
        (agt_plugin / "SKILL.md").write_text("---\nname: plugin-dup\ndescription: Agents fallback\n---\n", encoding="utf-8")
        with patch("agx.symlinks.SKILLS_DIR", fake_home / "nonexistent_skills"), \
             patch("pathlib.Path.home", return_value=fake_home):
            skills = load_skills()
            pdup = next(s for s in skills if s["name"] == "plugin-dup")
            self.assertEqual(pdup["description"], "Gemini plugin")

    def test_resolve_30b_alias_and_pinned_auto_effort_and_subagent_workspace(self):
        from agx.subagent import run_subagent
        from agx.ui import UIStreamHandler

        self.assertEqual(
            resolve_model_argument("nemotron 30b"),
            "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning",
        )

        router = LLMRouter(current_model="auto")
        router.set_model("auto", effort="xhigh")
        router.clients["groq"] = MagicMock()
        router.clients["gemini"] = MagicMock()
        ch = MagicMock()
        ch.choices = [MagicMock()]
        ch.choices[0].delta.content = "ok"
        ch.choices[0].delta.reasoning_content = None
        ch.choices[0].delta.tool_calls = None
        raw = MagicMock()
        raw.headers = {}
        raw.parse.return_value = [ch]
        router.clients["groq"].chat.completions.with_raw_response.create.return_value = raw
        router.clients["gemini"].chat.completions.with_raw_response.create.return_value = raw
        with patch("agx.config.load_api_keys", return_value={"GEMINI_API_KEY": "k1", "GROQ_API_KEY": "k2"}):
            router.stream_completion(messages=[{"role": "user", "content": "merhaba"}])
            self.assertEqual(router.current_effort, "xhigh")

        mock_router = MagicMock()
        mock_router.get_provider_for_model.return_value = "groq"
        mock_router.stream_completion.side_effect = [
            ("", "", [{"id": "tc1", "name": "read_file", "arguments": {"path": "rel.txt"}}], "qwen/qwen3.8-27b"),
            ("done", "", [], "qwen/qwen3.8-27b"),
        ]
        with patch("agx.subagent.tool_read_file", return_value="file data") as mock_rf:
            out = run_subagent("check rel.txt", router=mock_router, workspace=self.test_dir)
            self.assertIn("done", out)
            mock_rf.assert_called_once_with(path="rel.txt", start_line=None, end_line=None, workspace=self.test_dir)

        handler = UIStreamHandler()
        handler.thought_start_time = 100.0
        handler.first_reasoning_time = 105.0
        handler._is_thinking = True
        with patch("agx.ui.time.time", return_value=106.5):
            status = handler.get_live_status()
        self.assertIn("(1.5s)", status)


if __name__ == "__main__":
    unittest.main()
