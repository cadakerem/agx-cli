import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from agx.config import normalize_key_name, PROVIDERS, VERIFIED_CODING_MODELS
from agx.router import LLMRouter
from agx.ui import AVAILABLE_MODELS

class TestMultiProviderArchitecture(unittest.TestCase):
    def setUp(self):
        self.router = LLMRouter(current_model="auto")

    def test_key_normalization_new_providers(self):
        """Test aliases for newly supported providers."""
        self.assertEqual(normalize_key_name("github"), "GITHUB_TOKEN")
        self.assertEqual(normalize_key_name("github_models"), "GITHUB_TOKEN")
        self.assertEqual(normalize_key_name("codestral"), "MISTRAL_API_KEY")
        self.assertEqual(normalize_key_name("mistral"), "MISTRAL_API_KEY")
        self.assertEqual(normalize_key_name("ollama"), "OLLAMA_BASE_URL")
        self.assertEqual(normalize_key_name("openrouter"), "OPENROUTER_API_KEY")

    def test_get_provider_for_model_resolution(self):
        """Test routing resolution for all 7 provider backends."""
        self.assertEqual(self.router.get_provider_for_model("gemini/gemini-3.8-flash"), "gemini")
        self.assertEqual(self.router.get_provider_for_model("gemini/gemini-3.8-flash-high"), "gemini")
        self.assertEqual(self.router.get_provider_for_model("openrouter/deepseek/deepseek-r1:free"), "openrouter")
        self.assertEqual(self.router.get_provider_for_model("github/gpt-4o"), "github")
        self.assertEqual(self.router.get_provider_for_model("mistral/codestral-latest"), "mistral")
        self.assertEqual(self.router.get_provider_for_model("ollama/qwen2.5-coder:7b"), "ollama")
        self.assertEqual(self.router.get_provider_for_model("nvidia/nemotron-3-ultra-550b-a55b"), "nvidia")
        self.assertEqual(self.router.get_provider_for_model("openai/gpt-oss-120b"), "groq")

    def test_providers_endpoints_registered(self):
        """Verify that all cloud and local endpoints are properly configured."""
        self.assertIn("gemini", PROVIDERS)
        self.assertIn("openrouter", PROVIDERS)
        self.assertIn("github", PROVIDERS)
        self.assertIn("mistral", PROVIDERS)
        self.assertIn("ollama", PROVIDERS)
        self.assertIn("groq", PROVIDERS)
        self.assertIn("nvidia", PROVIDERS)

        self.assertIn("generativelanguage.googleapis.com", PROVIDERS["gemini"]["base_url"])
        self.assertIn("openrouter.ai", PROVIDERS["openrouter"]["base_url"])
        self.assertIn("models.inference.ai.azure.com", PROVIDERS["github"]["base_url"])
        self.assertIn("codestral.mistral.ai", PROVIDERS["mistral"]["base_url"])
        self.assertIn("localhost:11434", PROVIDERS["ollama"]["base_url"])

    def test_available_models_completeness(self):
        """Ensure all available models have valid numbers, providers, and descriptions."""
        self.assertGreaterEqual(len(AVAILABLE_MODELS), 10)
        model_ids = [m["id"] for m in AVAILABLE_MODELS]
        self.assertIn("gemini/gemini-3.8-flash", model_ids)
        self.assertIn("openrouter/nvidia/nemotron-3-ultra-550b-a55b:free", model_ids)
        self.assertNotIn("github/gpt-4o", model_ids)
        self.assertIn("mistral/codestral-latest", model_ids)
        self.assertIn("ollama/qwen2.5-coder:7b", model_ids)

    def test_get_active_available_models_filtering(self):
        """Verify dynamic filtering: only models with configured keys are active."""
        from unittest.mock import patch
        from agx.ui import get_active_available_models
        with patch("agx.config.load_api_keys", return_value={"GEMINI_API_KEY": "g", "GROQ_API_KEY": "q", "OPENROUTER_API_KEY": "o"}):
            active = get_active_available_models()
        active_ids = [m["id"] for m in active]
        self.assertIn("auto", active_ids)
        self.assertIn("gemini/gemini-3.8-flash", active_ids)
        self.assertIn("openai/gpt-oss-120b", active_ids)
        # OpenRouter is configured with active key, retired GitHub models should not appear
        self.assertIn("openrouter/nvidia/nemotron-3-ultra-550b-a55b:free", active_ids)
        self.assertNotIn("github/gpt-4o", active_ids)
        # Gemini model supports interactive effort toggle
        gemini_model = next(m for m in active if m["id"] == "gemini/gemini-3.8-flash")
        self.assertTrue(gemini_model.get("supports_effort"))
        self.assertEqual(gemini_model.get("efforts"), ["low", "medium", "high"])
        # Providers without active keys should be filtered out
        self.assertNotIn("mistral/codestral-latest", active_ids)
        self.assertNotIn("ollama/qwen2.5-coder:7b", active_ids)
        # Sequential numbering check
        self.assertEqual(active[0]["num"], "1")
        self.assertEqual(active[1]["num"], "2")

    def test_model_display_names_and_quotas(self):
        """Verify prompt status bar correctly maps providers, efforts, and dynamic quotas."""
        from agx.agent import Agent
        agent = Agent(workspace=".")

        # 1. OpenRouter Nemotron Free
        agent.router.set_model("openrouter/nvidia/nemotron-3-ultra-550b-a55b:free")
        self.assertEqual(agent.get_model_display_name(), "OpenRouter (nemotron-550b:free)")
        self.assertIn("req", agent.get_quota_display())

        # 2. Gemini Flash with LOW effort
        agent.router.set_model("gemini/gemini-3.8-flash", effort="low")
        self.assertEqual(agent.get_model_display_name(), "Google (gemini-3.8-flash [LOW])")
        self.assertIn("req", agent.get_quota_display())

        # 3. Gemini Flash with HIGH effort
        agent.router.set_model("gemini/gemini-3.8-flash", effort="high")
        self.assertEqual(agent.get_model_display_name(), "Google (gemini-3.8-flash [HIGH])")

        # 4. Auto mode
        agent.router.set_model("auto")
        self.assertEqual(agent.get_model_display_name(), "auto (Groq 120B LPU)")
        agent.last_resolved_model = "gemini/gemini-3.8-flash"
        self.assertEqual(agent.get_model_display_name(), "auto (Google Gemini 3.8 Flash)")
        self.assertIn("groq", agent.get_quota_display())
        self.assertIn("gemini", agent.get_quota_display())

        # 5. Manual fallback indication
        agent.router.set_model("openrouter/nvidia/nemotron-3-ultra-550b-a55b:free")
        agent.last_resolved_model = "openai/gpt-oss-120b"
        self.assertEqual(
            agent.get_model_display_name(),
            "OpenRouter (nemotron-550b:free) -> Groq (gpt-oss-120b)"
        )
        self.assertIn("req", agent.get_quota_display())

    def test_manual_pin_protects_nvidia_credits_on_fallback(self):
        """Ensure manual pin of free/non-Nvidia model never falls back to paid Nvidia NIM."""
        from unittest.mock import MagicMock
        router = LLMRouter(current_model="openrouter/nvidia/nemotron-3-ultra-550b-a55b:free")
        
        # Setup mock clients: OpenRouter fails with 429, Groq succeeds
        mock_openrouter = MagicMock()
        mock_openrouter.chat.completions.with_raw_response.create.side_effect = Exception("429 Rate limited")
        router.clients["openrouter"] = mock_openrouter

        mock_groq = MagicMock()
        mock_chunk = MagicMock()
        mock_chunk.choices = [MagicMock()]
        mock_chunk.choices[0].delta.content = "Fallback success"
        mock_chunk.choices[0].delta.reasoning_content = None
        mock_chunk.choices[0].delta.tool_calls = None
        mock_raw = MagicMock()
        mock_raw.headers = {}
        mock_raw.parse.return_value = [mock_chunk]
        mock_groq.chat.completions.with_raw_response.create.return_value = mock_raw
        router.clients["groq"] = mock_groq

        # If Nvidia client was called, fail the test
        mock_nvidia = MagicMock()
        router.clients["nvidia"] = mock_nvidia

        content, _, _, resolved_id = router.stream_completion(
            messages=[{"role": "user", "content": "Hello"}]
        )

        self.assertEqual(content, "Fallback success")
        self.assertEqual(resolved_id, "openai/gpt-oss-120b")
        # Ensure Nvidia was never invoked
        mock_nvidia.chat.completions.with_raw_response.create.assert_not_called()

    def test_resolve_model_argument_no_hijacking(self):
        """Ensure OpenRouter models with 550b/nemotron in name are never hijacked to Nvidia NIM."""
        from agx.cli import resolve_model_argument
        self.assertEqual(
            resolve_model_argument("openrouter/nvidia/nemotron-3-ultra-550b-a55b:free"),
            "openrouter/nvidia/nemotron-3-ultra-550b-a55b:free"
        )
        self.assertEqual(
            resolve_model_argument("openrouter nemotron"),
            "openrouter/nvidia/nemotron-3-ultra-550b-a55b:free"
        )
        self.assertEqual(
            resolve_model_argument("openrouter"),
            "openrouter/nvidia/nemotron-3-ultra-550b-a55b:free"
        )
        self.assertEqual(
            resolve_model_argument("nemotron"),
            "nvidia/nemotron-3-ultra-550b-a55b"
        )

    def test_openrouter_nemotron_30b_free_registration(self):
        """Verify OpenRouter Nemotron 30B free model resolution, display label, and active status."""
        from agx.cli import resolve_model_argument
        from agx.agent import Agent

        self.assertEqual(
            resolve_model_argument("openrouter 30b"),
            "openrouter/nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free"
        )
        self.assertEqual(
            resolve_model_argument("openrouter nano"),
            "openrouter/nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free"
        )

        agent = Agent(workspace=".")
        agent.router.set_model("openrouter/nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free")
        self.assertEqual(agent.get_model_display_name(), "OpenRouter (nemotron-30b:free)")

    def test_patch_stdout_raw_preserves_ansi_escapes(self):
        """Ensure StdoutProxy with raw=True preserves VT/ANSI escape sequences without converting \\x1b to ?."""
        from prompt_toolkit.patch_stdout import StdoutProxy
        from prompt_toolkit.output.vt100 import Vt100_Output
        from prompt_toolkit.application.current import create_app_session
        from io import StringIO

        s = StringIO()
        out = Vt100_Output(s, lambda: (0, 0))

        with create_app_session(output=out):
            # raw=False (the old default bug) converts \x1b to ?
            proxy_false = StdoutProxy(raw=False)
            proxy_false._write("\033[38;2;98;114;164m●\033[0m\n")
            proxy_false._write_and_flush(None, proxy_false._flush_queue.get())
            corrupted = s.getvalue()
            self.assertIn("?[38;2", corrupted)

            # raw=True preserves ANSI sequences cleanly
            s.truncate(0)
            s.seek(0)
            proxy_true = StdoutProxy(raw=True)
            proxy_true._write("\033[38;2;98;114;164m●\033[0m\n")
            proxy_true._write_and_flush(None, proxy_true._flush_queue.get())
            clean = s.getvalue()
            self.assertIn("\033[38;2;98;114;164m", clean)
            self.assertNotIn("?[38;2", clean)

    def test_auto_route_large_context_to_1m_nemotron(self):
        """Ensure auto-mode routes multi-tool turns exceeding 7,000 tokens to 1M Nemotron 550B Free."""
        from unittest.mock import MagicMock
        router = LLMRouter(current_model="auto")

        # Create large messages list (>30,000 chars -> >7,500 tokens)
        large_content = "X" * 32000
        large_messages = [
            {"role": "user", "content": "What is status?"},
            {"role": "assistant", "content": "Checking..."},
            {"role": "tool", "content": large_content}
        ]

        mock_openrouter = MagicMock()
        mock_chunk = MagicMock()
        mock_chunk.choices = [MagicMock()]
        mock_chunk.choices[0].delta.content = "Summary of large codebase"
        mock_chunk.choices[0].delta.reasoning_content = None
        mock_chunk.choices[0].delta.tool_calls = None
        mock_raw = MagicMock()
        mock_raw.headers = {}
        mock_raw.parse.return_value = [mock_chunk]
        mock_openrouter.chat.completions.with_raw_response.create.return_value = mock_raw
        router.clients["openrouter"] = mock_openrouter

        content, _, _, resolved_id = router.stream_completion(
            messages=large_messages
        )

        self.assertEqual(content, "Summary of large codebase")
        self.assertEqual(resolved_id, "openrouter/nvidia/nemotron-3-ultra-550b-a55b:free")

if __name__ == "__main__":
    unittest.main()
