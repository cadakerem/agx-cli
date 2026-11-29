import io
import re
import unittest
from unittest.mock import MagicMock, patch
import sys
from pathlib import Path

# Add agx to path
sys.path.insert(0, str(Path(__file__).parent))

from agx.usage import UsageTracker
from rich.console import Console

def strip_ansi(text: str) -> str:
    return re.sub(r"\x1b\[[0-9;]*[a-zA-Z]", "", text)

class TestUsageQuotaBars(unittest.TestCase):
    def setUp(self):
        self.tracker = UsageTracker()

    def test_quota_bar_formatting(self):
        """Verify that _render_quota_bar outputs the expected Unicode blocks and formatting."""
        buf = io.StringIO()
        test_console = Console(file=buf, legacy_windows=False, force_terminal=True, width=100)

        with patch("agx.usage.console", test_console):
            self.tracker._render_quota_bar(
                label="Weekly Limit Remaining",
                percent=68.04,
                refresh_text="Refreshes in 144h 12m",
                bar_len=50
            )

        output = strip_ansi(buf.getvalue())
        self.assertIn("Weekly Limit Remaining", output)
        self.assertIn("68.04%", output)
        self.assertIn("Refreshes in 144h 12m", output)
        # Verify Unicode block characters
        self.assertIn("█", output)
        self.assertIn("░", output)

    def test_render_usage_panel_groups(self):
        """Verify that render_usage_panel prints configured groups and omits unconfigured ones."""
        buf = io.StringIO()
        test_console = Console(file=buf, legacy_windows=False, force_terminal=True, width=100)

        # Case 1: Standard environment with Groq & Nvidia keys (Gemini not configured)
        with patch("agx.usage.console", test_console), \
             patch("agx.usage.get_configured_keys", return_value={"GROQ_API_KEY": "gsk_test", "NVIDIA_API_KEY": "nvapi_test", "GEMINI_API_KEY": None}):
            self.tracker.render_usage_panel()

        output = strip_ansi(buf.getvalue())
        self.assertIn("AGX Cloud Quota & Rate Limits", output)
        self.assertIn("GROQ LPU CLOUD", output)
        self.assertIn("NVIDIA NIM CLOUD", output)
        self.assertNotIn("GOOGLE GEMINI CLOUD", output)
        self.assertIn("Daily Request Limit Remaining", output)
        self.assertIn("Tokens Per Minute (TPM) Limit Remaining", output)
        self.assertIn("Evaluation Credits Remaining", output)

    def test_render_usage_panel_dynamic_gemini(self):
        """Verify that Gemini models appear dynamically when GEMINI_API_KEY is configured."""
        buf = io.StringIO()
        test_console = Console(file=buf, legacy_windows=False, force_terminal=True, width=100)

        with patch("agx.usage.console", test_console), \
             patch("agx.usage.get_configured_keys", return_value={"GROQ_API_KEY": "gsk_test", "GEMINI_API_KEY": "AIzaSyTest"}):
            self.tracker.render_usage_panel()

        output = strip_ansi(buf.getvalue())
        self.assertIn("GOOGLE GEMINI CLOUD", output)
        self.assertIn("Daily Request Limit Remaining (RPD)", output)

    def test_record_usage_and_credits(self):
        """Test recording usage decrements Nvidia credits and increments request count."""
        init_credits = self.tracker.data.get("nvidia_credits", {}).get("remaining_credits", 1000)
        init_reqs = self.tracker.data.get("total_requests", 0)

        self.tracker.record_usage("nvidia", 150)

        self.assertEqual(self.tracker.data["total_requests"], init_reqs + 1)
        self.assertEqual(
            self.tracker.data["nvidia_credits"]["remaining_credits"],
            max(0, init_credits - 1)
        )

    def test_render_usage_panel_dynamic_openrouter(self):
        """Verify that OpenRouter models compute dynamic quota based on tracked requests."""
        buf = io.StringIO()
        test_console = Console(file=buf, legacy_windows=False, force_terminal=True, width=100)

        self.tracker.data.setdefault("providers", {})["openrouter"] = {"requests": 1, "tokens": 500}

        with patch("agx.usage.console", test_console), \
             patch("agx.usage.get_configured_keys", return_value={"OPENROUTER_API_KEY": "sk-or-v1-test"}):
            self.tracker.render_usage_panel()

        output = strip_ansi(buf.getvalue())
        self.assertIn("OPENROUTER CLOUD", output)
        self.assertIn("Daily Free Tier Quota Remaining", output)
        self.assertIn("199 / 200 requests remaining", output)

    def test_groq_headers_update(self):
        """Test rate limit header parsing updates live capacity metrics."""
        headers = {
            "x-ratelimit-remaining-requests": "950",
            "x-ratelimit-limit-requests": "1000",
            "x-ratelimit-remaining-tokens": "7200",
            "x-ratelimit-limit-tokens": "8000",
            "x-ratelimit-reset-requests": "12h",
            "x-ratelimit-reset-tokens": "30s"
        }
        self.tracker.update_groq_headers(headers)
        grl = self.tracker.data["groq_rate_limits"]
        self.assertEqual(grl["remaining_requests"], 950)
        self.assertEqual(grl["remaining_tokens"], 7200)
        self.assertEqual(grl["reset_requests"], "12h")
        self.assertEqual(grl["reset_tokens"], "30s")

if __name__ == "__main__":
    unittest.main()
