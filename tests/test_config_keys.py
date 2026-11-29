import os
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock

import agx.config as config
from agx.tools import get_shell_command
from agx.agent import Agent


class TestConfigKeysAndPlatform(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.temp_path = Path(self.temp_dir.name)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_key_normalization(self):
        self.assertEqual(config.normalize_key_name("groq"), "GROQ_API_KEY")
        self.assertEqual(config.normalize_key_name("GROQ_API_KEY"), "GROQ_API_KEY")
        self.assertEqual(config.normalize_key_name("nvidia"), "NVIDIA_API_KEY")
        self.assertEqual(config.normalize_key_name("telegram"), "TELEGRAM_BOT_TOKEN")
        self.assertEqual(config.normalize_key_name("claude"), "ANTHROPIC_API_KEY")
        self.assertEqual(config.normalize_key_name("gemini"), "GEMINI_API_KEY")
        self.assertEqual(config.normalize_key_name("google"), "GEMINI_API_KEY")
        self.assertEqual(config.normalize_key_name("CUSTOM_PROVIDER"), "CUSTOM_PROVIDER")

    def test_parse_env_file(self):
        env_file = self.temp_path / ".env"
        env_file.write_text(
            "# Comment line\n"
            "GROQ_API_KEY=gsk_test1234\n"
            "\n"
            "NVIDIA_API_KEY=\"nvapi_test5678\"\n"
            "OPENAI_API_KEY='sk-test9012'\n"
            "INVALID_LINE_WITHOUT_EQUALS\n"
            "EMPTY_KEY=\n",
            encoding="utf-8"
        )
        parsed = config.parse_env_file(env_file)
        self.assertEqual(parsed.get("GROQ_API_KEY"), "gsk_test1234")
        self.assertEqual(parsed.get("NVIDIA_API_KEY"), "nvapi_test5678")
        self.assertEqual(parsed.get("OPENAI_API_KEY"), "sk-test9012")
        self.assertNotIn("EMPTY_KEY", parsed)
        self.assertNotIn("INVALID_LINE_WITHOUT_EQUALS", parsed)

    def test_mask_key(self):
        self.assertEqual(config.mask_key(""), "[Missing]")
        self.assertEqual(config.mask_key(None), "[Missing]")
        self.assertEqual(config.mask_key("short"), "***")
        self.assertEqual(config.mask_key("12345678"), "***")
        self.assertEqual(config.mask_key("gsk_1234567890abcdef"), "gsk_...cdef")

    def test_is_valid_key(self):
        self.assertFalse(config.is_valid_key(""))
        self.assertFalse(config.is_valid_key("   "))
        self.assertFalse(config.is_valid_key("buraya_api_keyinizi_yazin"))
        self.assertFalse(config.is_valid_key("your_api_key_here"))
        self.assertFalse(config.is_valid_key("placeholder_key"))
        self.assertTrue(config.is_valid_key("gsk_valid_key_12345"))

    def test_workspace_env_resolution(self):
        ws_dir = self.temp_path / "workspace_proj"
        ws_dir.mkdir()
        ws_env = ws_dir / ".env"
        ws_env.write_text("GROQ_API_KEY=gsk_workspace_secret_999\n", encoding="utf-8")

        with patch.dict(os.environ, {}, clear=True):
            with patch("agx.config.CONFIG_DIR", self.temp_path / "fake_agx"):
                with patch("agx.config.KEYS_FILE", self.temp_path / "fake_agx" / "keys.json"):
                    with patch("agx.config.get_llm_proxy_keys_paths", return_value=[]):
                        keys, sources = config.load_api_keys_with_sources(workspace=str(ws_dir))
                        self.assertEqual(keys.get("GROQ_API_KEY"), "gsk_workspace_secret_999")
                        self.assertIn("Workspace", sources.get("GROQ_API_KEY", ""))

    def test_environ_overrides_workspace_env(self):
        ws_dir = self.temp_path / "workspace_proj2"
        ws_dir.mkdir()
        ws_env = ws_dir / ".env"
        ws_env.write_text("GROQ_API_KEY=gsk_workspace_lower_priority\n", encoding="utf-8")

        with patch.dict(os.environ, {"GROQ_API_KEY": "gsk_env_top_priority"}, clear=True):
            with patch("agx.config.get_llm_proxy_keys_paths", return_value=[]):
                keys, sources = config.load_api_keys_with_sources(workspace=str(ws_dir))
                self.assertEqual(keys.get("GROQ_API_KEY"), "gsk_env_top_priority")
                self.assertIn("Environment", sources.get("GROQ_API_KEY", ""))

    def test_save_api_key_updates_file_and_memory(self):
        fake_agx_dir = self.temp_path / ".agx"
        fake_agx_dir.mkdir()
        fake_keys_file = fake_agx_dir / "keys.json"

        with patch("agx.config.CONFIG_DIR", fake_agx_dir):
            with patch("agx.config.KEYS_FILE", fake_keys_file):
                canonical, saved_path = config.save_api_key("groq", "gsk_saved_key_111")
                self.assertEqual(canonical, "GROQ_API_KEY")
                self.assertTrue(fake_keys_file.exists())
                file_content = json.loads(fake_keys_file.read_text(encoding="utf-8"))
                self.assertEqual(file_content.get("GROQ_API_KEY"), "gsk_saved_key_111")
                self.assertEqual(config.KEYS.get("GROQ_API_KEY"), "gsk_saved_key_111")
                self.assertEqual(config.PROVIDERS["groq"]["api_key"], "gsk_saved_key_111")

    def test_get_shell_command_cross_platform(self):
        # Windows behavior
        with patch("platform.system", return_value="Windows"):
            cmd = get_shell_command("dir")
            self.assertEqual(cmd[0], "powershell")
            self.assertIn("-NoProfile", cmd)
            self.assertEqual(cmd[-1], "dir")

        # Linux / Unix behavior
        with patch("platform.system", return_value="Linux"):
            with patch.dict(os.environ, {"SHELL": "/bin/zsh"}):
                cmd = get_shell_command("ls -la")
                self.assertEqual(cmd[0], "/bin/zsh")
                self.assertEqual(cmd[1], "-c")
                self.assertEqual(cmd[2], "ls -la")

    def test_agent_dynamic_os_prompt(self):
        with patch("platform.system", return_value="Darwin"):
            with patch("platform.release", return_value="23.4.0"):
                with patch.dict(os.environ, {"SHELL": "/bin/zsh"}):
                    agent = Agent()
                    prompt = agent.build_system_prompt(force_refresh=True)
                    self.assertIn("Operating System: Darwin (23.4.0)", prompt)
                    self.assertIn("Shell: /bin/zsh", prompt)


if __name__ == "__main__":
    unittest.main()
