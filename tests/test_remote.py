import unittest
from unittest.mock import MagicMock, patch
import json
import os
import sys

# Ensure agx dir is on sys.path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from agx.remote import load_telegram_config, TelegramClient, TelegramRemoteBridge

class TestRemoteBridge(unittest.TestCase):
    def test_load_config(self):
        from pathlib import Path
        with patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "123456:TEST_TOKEN", "TELEGRAM_CHAT_ID": "999999"}, clear=False):
            with patch("agx.remote.CONFIG_PATH", Path("/nonexistent/telegram.json")):
                token, ids = load_telegram_config()
        self.assertEqual(token, "123456:TEST_TOKEN")
        self.assertIn(999999, ids)

    def test_telegram_client_chunking(self):
        client = TelegramClient("test_token")
        client._post = MagicMock(return_value={"ok": True})
        
        # Send message longer than 4000 characters
        long_text = "A" * 9000
        client.send_message(12345, long_text)
        
        # Should be split into 3 chunks: 4000 + 4000 + 1000
        self.assertEqual(client._post.call_count, 3)

    def test_remote_bridge_commands(self):
        agent_mock = MagicMock()
        agent_mock.get_model_display_name.return_value = "Groq LPU (120B)"
        agent_mock.get_quota_display.return_value = "1000/1000"
        agent_mock.workspace = "C:/fake/workspace"
        agent_mock.session_id = "test-session-123"
        agent_mock.messages = [{"role": "user", "content": "hi"}]
        agent_mock.last_reasoning = "Step 1: thinking..."
        
        bridge = TelegramRemoteBridge(agent=agent_mock, bot_token="fake_token", allowed_chat_ids=[5716841896])
        bridge.client.get_me = MagicMock(return_value={"username": "agx_test_bot"})
        bridge.client.send_message = MagicMock()

        # Test /status
        bridge._handle_command(5716841896, "/status")
        self.assertTrue(bridge.client.send_message.called)
        msg_call = bridge.client.send_message.call_args[0][1]
        self.assertIn("AGX Status", msg_call)
        self.assertIn("Groq LPU", msg_call)

        # Test /thought
        bridge._handle_command(5716841896, "/thought")
        msg_call = bridge.client.send_message.call_args[0][1]
        self.assertIn("Step 1: thinking...", msg_call)

        # Test /stop
        self.assertFalse(bridge.stop_requested.is_set())
        bridge._handle_command(5716841896, "/stop")
        self.assertTrue(bridge.stop_requested.is_set())

    def test_remote_unauthorized_user(self):
        agent_mock = MagicMock()
        bridge = TelegramRemoteBridge(agent=agent_mock, bot_token="fake_token", allowed_chat_ids=[5716841896])
        bridge.client.get_me = MagicMock(return_value={"username": "agx_test_bot"})
        bridge.client.send_message = MagicMock()
        
        # Fake an update from an intruder chat_id 999999
        fake_updates = [
            {
                "update_id": 1,
                "message": {
                    "chat": {"id": 999999},
                    "text": "run bad script"
                }
            }
        ]
        bridge.client.get_updates = MagicMock(side_effect=[fake_updates, []])
        
        # Run one loop iteration by having stop_requested set on second call
        def mock_get_updates(offset=None, timeout=2):
            if offset == -1:
                return []
            bridge.stop_requested.set()
            return fake_updates
        bridge.client.get_updates = mock_get_updates

        bridge.start()
        # Ensure agent was NEVER called
        agent_mock.run_turn.assert_not_called()
        # Ensure unauthorized message was sent to the intruder
        unauth_calls = [call for call in bridge.client.send_message.call_args_list if call[0][0] == 999999]
        self.assertTrue(len(unauth_calls) > 0)
        self.assertIn("Unauthorized", unauth_calls[0][0][1])

    def test_voice_message_handling(self):
        agent_mock = MagicMock()
        agent_mock.run_turn.return_value = ("Test answer", "Groq LPU", 1.2, 50)
        bridge = TelegramRemoteBridge(agent=agent_mock, bot_token="fake_token", allowed_chat_ids=[5716841896])
        bridge.client.send_message = MagicMock()
        bridge.client.send_chat_action = MagicMock()
        bridge.client.send_voice = MagicMock()
        bridge.synthesize_voice = MagicMock(return_value=None)
        bridge.client.get_file = MagicMock(return_value={"file_path": "voice/test.oga"})
        bridge.client.download_file_bytes = MagicMock(return_value=b"fake_audio_bytes")
        bridge.transcribe_voice = MagicMock(return_value="testleri calistir")

        # Simulate voice message from authorized user
        voice_msg = {
            "file_id": "voice_123",
            "duration": 4,
            "mime_type": "audio/ogg"
        }
        bridge._handle_voice(5716841896, voice_msg)

        # Ensure transcript was announced
        transcript_call = [c for c in bridge.client.send_message.call_args_list if "Transkript" in c[0][1]]
        self.assertTrue(len(transcript_call) > 0)
        self.assertIn("testleri calistir", transcript_call[0][0][1])

        # Ensure agent.run_turn was called with the transcribed text
        agent_mock.run_turn.assert_called_once()
        self.assertEqual(agent_mock.run_turn.call_args[1]["user_input"], "testleri calistir")

    def test_live_tool_callbacks_and_git_summary(self):
        agent_mock = MagicMock()
        bridge = TelegramRemoteBridge(agent=agent_mock, bot_token="fake_token", allowed_chat_ids=[5716841896])
        bridge.client.send_message = MagicMock()
        bridge.client.send_chat_action = MagicMock()
        bridge.client.send_voice = MagicMock()
        bridge.synthesize_voice = MagicMock(return_value=None)
        bridge.get_git_change_summary = MagicMock(return_value="📂 *Changes*: `router.py` (1 file changed, 1 insertion(+))")

        # Simulate agent invoking callbacks during run_turn
        def fake_run_turn(**kwargs):
            on_tool_start = kwargs.get("on_tool_start")
            on_tool_finish = kwargs.get("on_tool_finish")
            if on_tool_start:
                on_tool_start("edit_file", {"path": "agx/router.py"})
            if on_tool_finish:
                on_tool_finish("edit_file", "success")
            return "Completed.", "Groq LPU (120B)", 0.8, 42

        agent_mock.run_turn = fake_run_turn
        bridge._handle_prompt(5716841896, "router'ı güncelle")

        # Verify tool notifications were sent
        tool_start_call = [c for c in bridge.client.send_message.call_args_list if "🔨 *edit_file*" in c[0][1]]
        self.assertTrue(len(tool_start_call) > 0)

        tool_finish_call = [c for c in bridge.client.send_message.call_args_list if "✔ *Kaydedildi*" in c[0][1]]
        self.assertTrue(len(tool_finish_call) > 0)

        # Verify final response contains git summary & performance footer
        final_call = bridge.client.send_message.call_args_list[-1][0][1]
        self.assertIn("Completed.", final_call)
        self.assertIn("📂 *Changes*", final_call)
        self.assertIn("Groq LPU (120B)", final_call)

    def test_background_thread_lifecycle(self):
        agent_mock = MagicMock()
        agent_mock.turn_lock = MagicMock()
        bridge = TelegramRemoteBridge(agent=agent_mock, bot_token="fake_token", allowed_chat_ids=[5716841896])
        bridge.client.get_me = MagicMock(return_value={"username": "agx_test_bot"})
        bridge.client.send_message = MagicMock()
        bridge.client.get_updates = MagicMock(return_value=[])

        self.assertFalse(bridge.is_active())
        started = bridge.start_background()
        self.assertTrue(started)
        self.assertTrue(bridge.is_active())

        # Stop bridge
        bridge.stop()
        self.assertFalse(bridge.is_active())

    def test_turn_locking_when_busy(self):
        import threading
        agent_mock = MagicMock()
        agent_mock.turn_lock = threading.Lock()
        bridge = TelegramRemoteBridge(agent=agent_mock, bot_token="fake_token", allowed_chat_ids=[5716841896])
        bridge.client.send_message = MagicMock()

        # Simulate terminal holding the lock
        agent_mock.turn_lock.acquire()
        bridge._handle_prompt(5716841896, "ikinci istek")

        # Telegram should get busy message
        busy_calls = [c for c in bridge.client.send_message.call_args_list if "Agent Busy" in c[0][1]]
        self.assertTrue(len(busy_calls) > 0)

        # Release lock
        agent_mock.turn_lock.release()

    def test_notify_terminal_events(self):
        agent_mock = MagicMock()
        bridge = TelegramRemoteBridge(agent=agent_mock, bot_token="fake_token", allowed_chat_ids=[5716841896])
        bridge.client.send_message = MagicMock()
        bridge.get_git_change_summary = MagicMock(return_value=None)

        bridge.notify_terminal_start("terminalden gelen prompt")
        self.assertTrue(any("Terminal Prompt" in c[0][1] for c in bridge.client.send_message.call_args_list))

        bridge.notify_terminal_finish("cevap metni", "Groq LPU", 1.5, 80)
        self.assertTrue(any("Terminal Response" in c[0][1] for c in bridge.client.send_message.call_args_list))

    def test_cli_remote_interruption_has_time_module(self):
        """Ensure cli.py imports time module so __REMOTE_ACTIVE__ interruptions never crash with NameError."""
        import agx.cli as cli
        self.assertTrue(hasattr(cli, "time"), "cli module must have 'time' imported at module level")
        self.assertTrue(callable(getattr(cli.time, "sleep", None)), "cli.time.sleep must be callable")

    def test_voice_commands_and_settings(self):
        """Verify /voice remote commands configure speakers and modes."""
        agent_mock = MagicMock()
        bridge = TelegramRemoteBridge(agent=agent_mock, bot_token="fake_token", allowed_chat_ids=[5716841896])
        bridge.client.send_message = MagicMock()

        # 1. Status overview
        bridge._handle_command(5716841896, "/voice")
        self.assertTrue(bridge.client.send_message.called)
        msg = bridge.client.send_message.call_args[0][1]
        self.assertIn("Sesli Yanıt Ayarları", msg)

        # 2. Switch to Emel
        bridge._handle_command(5716841896, "/voice emel")
        self.assertEqual(bridge.tts_voice, "tr-TR-EmelNeural")

        # 3. Switch to Ahmet
        bridge._handle_command(5716841896, "/voice ahmet")
        self.assertEqual(bridge.tts_voice, "tr-TR-AhmetNeural")

        # 4. Mode toggles
        bridge._handle_command(5716841896, "/voice always")
        self.assertEqual(bridge.voice_reply_mode, "always")

        bridge._handle_command(5716841896, "/voice off")
        self.assertEqual(bridge.voice_reply_mode, "off")

    def test_cli_double_ctrl_c_toolbar(self):
        """Verify Antigravity-style double Ctrl+C exit protection renders in toolbar."""
        import time
        from agx.agent import Agent
        from agx.cli import make_toolbar

        agent = Agent(workspace=".")
        tb = make_toolbar(agent)

        # Normal toolbar
        normal_out = tb()
        self.assertIn("Safe", str(normal_out))

        # First Ctrl+C sets timestamp
        agent._last_ctrl_c = time.time()
        warning_out = tb()
        self.assertIn("press ctrl+c again to exit", str(warning_out))
        self.assertIn("Groq 120B LPU", str(warning_out))

    def test_create_prompt_session_ctrl_c_keybinding(self):
        """Verify prompt session c-c handler clears buffer, sets warning, or exits on double Ctrl+C."""
        from agx.agent import Agent
        from agx.ui import create_prompt_session
        from unittest.mock import MagicMock

        agent = Agent(workspace=".")
        session = create_prompt_session(agent=agent)
        self.assertEqual(session.refresh_interval, 0.5)

        # Find the c-c key binding
        from prompt_toolkit.keys import Keys
        c_c_handlers = [b for b in session.key_bindings.bindings if Keys.ControlC in b.keys]
        self.assertTrue(len(c_c_handlers) > 0, "c-c key binding must be registered")
        handler = c_c_handlers[0].handler

        # Case 1: Buffer has text -> clears text without exiting
        mock_event = MagicMock()
        mock_event.current_buffer.text = "hello world"
        handler(mock_event)
        self.assertEqual(mock_event.current_buffer.text, "")
        mock_event.app.exit.assert_not_called()
        mock_event.app.invalidate.assert_called_once()

        # Case 2: Buffer empty -> First Ctrl+C sets _last_ctrl_c and invalidates without exiting
        mock_event.reset_mock()
        mock_event.current_buffer.text = ""
        agent._last_ctrl_c = 0.0
        handler(mock_event)
        self.assertGreater(agent._last_ctrl_c, 0.0)
        mock_event.app.exit.assert_not_called()
        mock_event.app.invalidate.assert_called_once()

        # Case 3: Buffer empty -> Second Ctrl+C within 3s triggers exit("__EXIT__")
        mock_event.reset_mock()
        mock_event.current_buffer.text = ""
        handler(mock_event)
        mock_event.app.exit.assert_called_once_with(result="__EXIT__")

if __name__ == "__main__":
    unittest.main()
