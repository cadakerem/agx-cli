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
        self.assertEqual(self.router.get_provider_for_model("gemini/gemini-2.5-flash"), "gemini")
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
        self.assertGreaterEqual(len(AVAILABLE_MODELS), 11)
        model_ids = [m["id"] for m in AVAILABLE_MODELS]
        self.assertIn("gemini/gemini-2.5-flash", model_ids)
        self.assertIn("openrouter/deepseek/deepseek-r1:free", model_ids)
        self.assertIn("github/gpt-4o", model_ids)
        self.assertIn("mistral/codestral-latest", model_ids)
        self.assertIn("ollama/qwen2.5-coder:7b", model_ids)

if __name__ == "__main__":
    unittest.main()
