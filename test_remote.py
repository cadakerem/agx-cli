import unittest
from unittest.mock import MagicMock, patch
import json
import os
import sys

# Ensure agx dir is on sys.path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from remote import load_telegram_config, TelegramClient, TelegramRemoteBridge

class TestRemoteBridge(unittest.TestCase):
    def test_load_config(self):
        token, ids = load_telegram_config()
        self.assertTrue(len(token) > 0, "Bot token should not be empty")
        self.assertIn(5716841896, ids, "User chat ID 5716841896 should be in allowed IDs")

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

if __name__ == "__main__":
    unittest.main()
