import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from config import normalize_key_name, PROVIDERS, VERIFIED_CODING_MODELS
from router import LLMRouter
from ui import AVAILABLE_MODELS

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
        from ui import get_active_available_models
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
        from agent import Agent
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

    def test_resolve_model_argument_no_hijacking(self):
        """Ensure OpenRouter models with 550b/nemotron in name are never hijacked to Nvidia NIM."""
        from cli import resolve_model_argument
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

if __name__ == "__main__":
    unittest.main()
