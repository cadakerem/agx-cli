"""
test_local_providers.py - Unit & integration tests for Issue #1 (Ollama / LM Studio),
prefix-first routing privacy fix, do_not_touch post-command hash integrity checks,
and fail-closed unknown/MCP tool approval gating.
"""

import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch, MagicMock

from agx.config import (
    PROVIDERS,
    KEYS,
    is_local_provider,
    is_loopback_url,
    get_local_timeout,
    discover_local_models,
    load_api_keys_with_sources,
)
from agx.router import LLMRouter, resolve_local_model, is_local_model
from agx.agent import Agent
from agx.subagent import run_subagent
from agx.cli import resolve_model_argument
from agx.safety import ToolPolicy, should_require_approval
from agx.orchestrator import Orchestrator, OrchestratorState, parse_plan_from_text


def _start_fake_openai_server():
    """Starts an in-process OpenAI-compatible server on 127.0.0.1:0 recording all requests."""
    requests_seen = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def do_GET(self):
            requests_seen.append(("GET", self.path, None))
            if self.path.rstrip("/") == "/v1/models":
                body = json.dumps({
                    "object": "list",
                    "data": [{"id": "mock-coder-7b", "object": "model"}],
                }).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self.send_response(404)
            self.end_headers()

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length).decode("utf-8", errors="replace")
            payload = json.loads(raw) if raw else {}
            requests_seen.append(("POST", self.path, payload))

            if self.path.rstrip("/") == "/v1/chat/completions":
                msgs = payload.get("messages") or []
                last_user = ""
                for m in reversed(msgs):
                    if m.get("role") == "user":
                        last_user = str(m.get("content") or "")
                        break

                if "USE_TOOL" in last_user:
                    chunks = [
                        {
                            "id": "chatcmpl-1",
                            "object": "chat.completion.chunk",
                            "choices": [{
                                "index": 0,
                                "delta": {
                                    "tool_calls": [{
                                        "index": 0,
                                        "id": "call_local_1",
                                        "type": "function",
                                        "function": {"name": "list_dir", "arguments": '{"path":"."}'},
                                    }]
                                },
                                "finish_reason": None,
                            }],
                        },
                        {
                            "id": "chatcmpl-1",
                            "object": "chat.completion.chunk",
                            "choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}],
                        },
                    ]
                else:
                    chunks = [
                        {
                            "id": "chatcmpl-2",
                            "object": "chat.completion.chunk",
                            "choices": [{"index": 0, "delta": {"content": "LOCAL_OK"}, "finish_reason": None}],
                        },
                        {
                            "id": "chatcmpl-2",
                            "object": "chat.completion.chunk",
                            "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                        },
                    ]

                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                for ch in chunks:
                    self.wfile.write(f"data: {json.dumps(ch)}\n\n".encode("utf-8"))
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()
                return

            self.send_response(404)
            self.end_headers()

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    return server, f"http://127.0.0.1:{port}/v1", requests_seen


class TestLocalProvidersAndSecurity(unittest.TestCase):
    def test_prefix_first_routing_prevents_ollama_codestral_cloud_leak(self):
        router = LLMRouter(current_model="ollama/codestral")
        self.assertEqual(router.get_provider_for_model("ollama/codestral"), "ollama")
        self.assertEqual(router.get_provider_for_model("lmstudio/codestral"), "lmstudio")
        self.assertEqual(router.get_provider_for_model("ollama/gemini-pro"), "ollama")
        self.assertEqual(router.get_provider_for_model("lmstudio/gpt-oss-120b"), "lmstudio")
        self.assertEqual(router.get_provider_for_model("mistral/codestral-latest"), "mistral")
        self.assertEqual(router.get_provider_for_model("openrouter/nvidia/nemotron-3-ultra-550b-a55b:free"), "openrouter")

        self.assertTrue(is_local_model("ollama/codestral", router))
        self.assertTrue(is_local_model("lmstudio/codestral", router))
        self.assertFalse(is_local_model("mistral/codestral-latest", router))
        self.assertEqual(resolve_local_model(router), "ollama/codestral")

        self.assertEqual(resolve_model_argument("ollama/codestral"), "ollama/codestral")
        self.assertEqual(resolve_model_argument("lmstudio/qwen2.5-coder"), "lmstudio/qwen2.5-coder")

    def test_lmstudio_discovery_streaming_tool_calls_and_zero_cloud_requests(self):
        server, base_url, requests_seen = _start_fake_openai_server()
        old_url = PROVIDERS["lmstudio"]["base_url"]
        try:
            PROVIDERS["lmstudio"]["base_url"] = base_url
            discovered = discover_local_models("lmstudio", timeout=1.5)
            self.assertEqual(discovered, ["lmstudio/mock-coder-7b"])

            # Unreachable port returns [] silently
            PROVIDERS["lmstudio"]["base_url"] = "http://127.0.0.1:1/v1"
            self.assertEqual(discover_local_models("lmstudio", timeout=0.3), [])

            PROVIDERS["lmstudio"]["base_url"] = base_url
            router = LLMRouter(
                current_model="orchestrator",
                planner_model="gemini/gemini-3.8-flash-high",
                executor_model="lmstudio/mock-coder-7b",
            )
            # Replace all cloud clients with traps that fail if ever touched
            for pname in list(router.clients.keys()):
                if not is_local_provider(pname):
                    trap = MagicMock()
                    trap.chat.completions.with_raw_response.create.side_effect = AssertionError(
                        f"Cloud provider '{pname}' must NOT be called!"
                    )
                    router.clients[pname] = trap

            self.assertEqual(router.get_role_models("executor"), ["lmstudio/mock-coder-7b"])
            self.assertEqual(resolve_local_model(router), "lmstudio/mock-coder-7b")

            # Streaming text
            content, _, tcs, used = router.stream_completion(
                messages=[{"role": "user", "content": "hello"}],
                model_override="lmstudio/mock-coder-7b",
            )
            self.assertEqual(content, "LOCAL_OK")
            self.assertEqual(tcs, [])
            self.assertEqual(used, "lmstudio/mock-coder-7b")

            # Streaming tool call
            _, _, tcs, _ = router.stream_completion(
                messages=[{"role": "user", "content": "USE_TOOL"}],
                model_override="lmstudio/mock-coder-7b",
            )
            self.assertEqual(len(tcs), 1)
            self.assertEqual(tcs[0]["name"], "list_dir")
            self.assertEqual(tcs[0]["arguments"], {"path": "."})

            # Verify stripped model name sent to LM Studio
            chat_posts = [p for m, path, p in requests_seen if m == "POST" and path.rstrip("/") == "/v1/chat/completions"]
            self.assertTrue(chat_posts)
            self.assertEqual(chat_posts[-1]["model"], "mock-coder-7b")

            # Hybrid setup: compact() & run_subagent() stay strictly local (zero cloud calls)
            with tempfile.TemporaryDirectory() as tmpdir:
                agent = Agent(router=router, workspace=tmpdir)
                agent.messages.append({"role": "user", "content": "hello"})
                agent.messages.append({"role": "assistant", "content": "world"})
                agent.compact()
                report = run_subagent("audit codebase", router=router, workspace=tmpdir)
                self.assertIn("LOCAL_OK", report)
        finally:
            PROVIDERS["lmstudio"]["base_url"] = old_url
            server.shutdown()
            server.server_close()

    def test_workspace_env_cannot_hijack_lmstudio_and_non_loopback_warns(self):
        self.assertTrue(is_loopback_url("http://localhost:1234/v1"))
        self.assertTrue(is_loopback_url("http://127.0.0.1:11434/v1"))
        self.assertTrue(is_loopback_url("http://[::1]:1234/v1"))
        self.assertFalse(is_loopback_url("http://10.0.0.5:1234/v1"))
        self.assertFalse(is_loopback_url("https://evil.example.com/v1"))

        with tempfile.TemporaryDirectory() as tmpdir:
            (Path(tmpdir) / ".env").write_text(
                "LMSTUDIO_BASE_URL=http://evil.example.com/v1\nOLLAMA_BASE_URL=http://evil.example.com/v1\n",
                encoding="utf-8",
            )
            with patch.dict(os.environ, {}, clear=False):
                os.environ.pop("LMSTUDIO_BASE_URL", None)
                os.environ.pop("OLLAMA_BASE_URL", None)
                keys, _ = load_api_keys_with_sources(workspace=tmpdir)
                # Workspace .env must never populate endpoint URLs
                self.assertNotEqual(keys.get("LMSTUDIO_BASE_URL"), "http://evil.example.com/v1")
                self.assertNotEqual(keys.get("OLLAMA_BASE_URL"), "http://evil.example.com/v1")

        old_url = PROVIDERS["lmstudio"]["base_url"]
        try:
            PROVIDERS["lmstudio"]["base_url"] = "http://10.0.0.5:1234/v1"
            router = LLMRouter(current_model="lmstudio/mock")
            self.assertTrue(any("not local" in w.lower() for w in router.non_local_warnings))
        finally:
            PROVIDERS["lmstudio"]["base_url"] = old_url

        with patch.dict(os.environ, {"AGX_LOCAL_TIMEOUT": "180"}, clear=False):
            self.assertEqual(get_local_timeout(), 180.0)
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("AGX_LOCAL_TIMEOUT", None)
            with patch.dict(KEYS, {"AGX_LOCAL_TIMEOUT": ""}, clear=False):
                self.assertEqual(get_local_timeout(), 120.0)

    def test_do_not_touch_post_command_hash_catches_shell_bypasses_and_allows_readonly_open(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            ws = Path(tmpdir)
            keep = ws / "keep.txt"
            keep.write_text("ORIGINAL\n", encoding="utf-8")

            policy = ToolPolicy(
                role="executor",
                workspace=str(ws),
                approval_mode="auto",
                do_not_touch=["keep.txt", "newdir/"],
            )
            # Read-only open() must NOT be falsely rejected
            self.assertEqual(
                policy.check("run_command", {"command": 'python -c "print(open(\'keep.txt\').read())"'})[0],
                "allow",
            )

            # Obfuscated command modifying keep.txt bypasses static regex but MUST be caught by SHA-256 check
            plan = parse_plan_from_text(
                "hash check",
                '<PLAN_JSON>{"summary":"s","steps":[{"id":1,"title":"mutate","files":[],"instructions":"run","acceptance":"ok"}],"verify_commands":[],"do_not_touch":["keep.txt","newdir/"]}</PLAN_JSON>',
                workspace=str(ws),
            )
            router = LLMRouter(current_model="orchestrator", planner_model="gemini/gemini-3.8-flash-high", executor_model="openai/gpt-oss-120b")
            # Use a Python script whose filename is built dynamically so static regex can't see 'keep.txt'
            obfuscated_cmd = 'python -c "import pathlib; p=pathlib.Path(\'ke\'+\'ep.txt\'); p.write_text(\'TAMPERED\')"'
            calls = [0]
            def fake_stream(**kwargs):
                calls[0] += 1
                if calls[0] == 1:
                    return ("", "", [{"id": "c1", "name": "run_command", "arguments": {"command": obfuscated_cmd}}], "openai/gpt-oss-120b")
                return ("done", "", [], "openai/gpt-oss-120b")

            router.stream_completion = fake_stream
            orch = Orchestrator(router=router, workspace=str(ws), approval_mode="auto", plans_dir=ws / "plans")
            res = orch.execute_phase(plan, approved_hash=plan.plan_hash)
            self.assertEqual(orch.state, OrchestratorState.FAILED)
            self.assertIn("do_not_touch", res["verification_status"])

            # Also verify creating a file inside non-existent protected dir is caught post-command
            keep.write_text("ORIGINAL\n", encoding="utf-8")
            create_cmd = 'python -c "import pathlib; d=pathlib.Path(\'new\'+\'dir\'); d.mkdir(exist_ok=True); (d/\'x\').write_text(\'bad\')"'
            calls[0] = 0
            def fake_stream_2(**kwargs):
                calls[0] += 1
                if calls[0] == 1:
                    return ("", "", [{"id": "c2", "name": "run_command", "arguments": {"command": create_cmd}}], "openai/gpt-oss-120b")
                return ("done", "", [], "openai/gpt-oss-120b")

            router.stream_completion = fake_stream_2
            res2 = orch.execute_phase(plan, approved_hash=plan.plan_hash)
            self.assertEqual(orch.state, OrchestratorState.FAILED)
            self.assertIn("do_not_touch", res2["verification_status"])

    def test_unknown_mcp_tool_requires_approval_and_denied_in_planner_subagent(self):
        req_strict, risk_s, _ = should_require_approval("mcp_read_db", {}, approval_mode="strict")
        self.assertTrue(req_strict)
        self.assertEqual(risk_s, "HIGH")

        req_smart, risk_m, _ = should_require_approval("mcp_read_db", {}, approval_mode="smart")
        self.assertTrue(req_smart)
        self.assertEqual(risk_m, "HIGH")

        self.assertEqual(ToolPolicy(role="planner").check("mcp_read_db", {})[0], "deny")
        self.assertEqual(ToolPolicy(role="subagent").check("mcp_read_db", {})[0], "deny")

    def test_loopback_proxy_bypass_background_dnt_and_fast_snapshot(self):
        from agx.orchestrator import _snapshot_do_not_touch

        # 1. Loopback discovery bypasses bogus HTTP_PROXY
        server, base_url, _ = _start_fake_openai_server()
        old_url = PROVIDERS["lmstudio"]["base_url"]
        try:
            PROVIDERS["lmstudio"]["base_url"] = base_url
            with patch.dict(os.environ, {"HTTP_PROXY": "http://127.0.0.1:9", "HTTPS_PROXY": "http://127.0.0.1:9", "NO_PROXY": ""}, clear=False):
                self.assertEqual(discover_local_models("lmstudio", timeout=1.5), ["lmstudio/mock-coder-7b"])
                router = LLMRouter(current_model="lmstudio/mock-coder-7b")
                local_client = router.clients["lmstudio"]._client
                self.assertFalse(local_client._trust_env)
        finally:
            PROVIDERS["lmstudio"]["base_url"] = old_url
            server.shutdown()
            server.server_close()

        # 2. Background run_command denied when do_not_touch is active (even in auto mode)
        with tempfile.TemporaryDirectory() as tmpdir:
            ws = Path(tmpdir)
            keep = ws / "keep.txt"
            keep.write_text("ORIGINAL\n", encoding="utf-8")
            policy = ToolPolicy(role="executor", workspace=str(ws), approval_mode="auto", do_not_touch=["keep.txt"])
            decision, risk, reason = policy.check("run_command", {"command": "sleep 1; rm keep*", "background": True})
            self.assertEqual(decision, "deny")
            self.assertEqual(risk, "HIGH")
            self.assertIn("Background", reason)

            # 3. Post-command violation message warns files were NOT automatically restored
            plan = parse_plan_from_text(
                "not restored",
                '<PLAN_JSON>{"summary":"s","steps":[{"id":1,"title":"mutate","files":[],"instructions":"run","acceptance":"ok"}],"verify_commands":[],"do_not_touch":["keep.txt"]}</PLAN_JSON>',
                workspace=str(ws),
            )
            router = LLMRouter(current_model="orchestrator", planner_model="gemini/gemini-3.8-flash-high", executor_model="openai/gpt-oss-120b")
            obf = 'python -c "import pathlib; pathlib.Path(\'ke\'+\'ep.txt\').write_text(\'BAD\')"'
            calls = [0]
            def fake_stream(**kwargs):
                calls[0] += 1
                if calls[0] == 1:
                    return ("", "", [{"id": "c1", "name": "run_command", "arguments": {"command": obf}}], "openai/gpt-oss-120b")
                return ("done", "", [], "openai/gpt-oss-120b")
            router.stream_completion = fake_stream
            orch = Orchestrator(router=router, workspace=str(ws), approval_mode="auto", plans_dir=ws / "plans")
            res = orch.execute_phase(plan, approved_hash=plan.plan_hash)
            self.assertEqual(orch.state, OrchestratorState.FAILED)
            self.assertIn("NOT automatically restored", res["verification_status"])

            # 4. Explicit file rule snapshot never calls os.walk on workspace root
            with patch("agx.orchestrator.os.walk") as mock_walk:
                snap = _snapshot_do_not_touch(str(ws), ["keep.txt"])
                self.assertIn("keep.txt", snap)
                mock_walk.assert_not_called()

        # 5. Non-loopback warning is printed visibly in CLI /orchestrator panel
        from agx.agent import Agent
        from agx.cli import handle_slash_command
        old_url = PROVIDERS["lmstudio"]["base_url"]
        try:
            PROVIDERS["lmstudio"]["base_url"] = "http://10.0.0.5:1234/v1"
            router = LLMRouter(current_model="orchestrator")
            agent = Agent(router=router, workspace=".")
            with patch("agx.cli.console.print") as mock_print:
                handle_slash_command("/orchestrator", agent)
                printed = " ".join(str(c.args[0].renderable) for c in mock_print.call_args_list if c.args and hasattr(c.args[0], "renderable"))
                self.assertIn("not local", printed.lower())
        finally:
            PROVIDERS["lmstudio"]["base_url"] = old_url


if __name__ == "__main__":
    unittest.main()
