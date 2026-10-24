"""
remote.py - On-Demand Telegram Remote Control Bridge for AGX.

Provides zero-overhead, strict on-demand mobile control of AGX via Telegram.
Active ONLY when invoked via '/remote-control' or '/remote'.
Clean teardown on '/stop' or Ctrl+C.
"""

import os
import sys
import json
import time
import shlex
import pathlib
import threading
import subprocess
import urllib.request
import urllib.error
import urllib.parse
from typing import Any, Dict, List, Optional, Tuple

from rich.console import Console
from rich.panel import Panel
from rich.box import ROUNDED
from usage import TRACKER

CONFIG_PATH = pathlib.Path.home() / ".agx" / "telegram.json"
console = Console(legacy_windows=False)

def load_telegram_config() -> Tuple[str, List[int]]:
    """Loads bot token and allowed chat IDs from config or environment."""
    bot_token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    allowed_chat_ids: List[int] = []

    env_chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if env_chat_id.isdigit():
        allowed_chat_ids.append(int(env_chat_id))

    if CONFIG_PATH.is_file():
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
                if not bot_token:
                    bot_token = data.get("bot_token", "").strip()
                cfg_ids = data.get("allowed_chat_ids", [])
                for cid in cfg_ids:
                    try:
                        cid_int = int(cid)
                        if cid_int not in allowed_chat_ids:
                            allowed_chat_ids.append(cid_int)
                    except Exception:
                        pass
        except Exception:
            pass

    return bot_token, allowed_chat_ids

class TelegramClient:
    """Lightweight pure-Python Telegram Bot API client."""
    _BASE_URL = "https://api.telegram.org/bot{token}/{method}"

    def __init__(self, bot_token: str):
        self.bot_token = bot_token
        self._lock = threading.Lock()

    def _post(self, method: str, data: Dict[str, Any], timeout: int = 15) -> Dict[str, Any]:
        url = self._BASE_URL.format(token=self.bot_token, method=method)
        payload = json.dumps(data).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=payload,
            headers={"Content-Type": "application/json"}
        )
        with self._lock:
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    raw = resp.read().decode("utf-8")
                    return json.loads(raw)
            except urllib.error.HTTPError as exc:
                raw_err = exc.read().decode("utf-8", errors="replace")
                raise RuntimeError(f"HTTP {exc.code}: {raw_err}") from exc
            except Exception as e:
                raise RuntimeError(f"Network error: {e}") from e

    def get_me(self) -> Dict[str, Any]:
        res = self._post("getMe", {})
        return res.get("result", {})

    def send_chat_action(self, chat_id: int, action: str = "typing"):
        try:
            self._post("sendChatAction", {"chat_id": chat_id, "action": action}, timeout=5)
        except Exception:
            pass

    def send_message(self, chat_id: int, text: str, parse_mode: Optional[str] = "Markdown"):
        """Sends message with automatic 4000-character chunking and fallback to plain text."""
        max_chunk = 4000
        chunks = [text[i:i + max_chunk] for i in range(0, max(1, len(text)), max_chunk)]

        for chunk in chunks:
            try:
                payload: Dict[str, Any] = {"chat_id": chat_id, "text": chunk}
                if parse_mode:
                    payload["parse_mode"] = parse_mode
                self._post("sendMessage", payload)
            except RuntimeError as exc:
                if parse_mode and ("parse" in str(exc).lower() or "400" in str(exc)):
                    # Fallback to plain text on Markdown parse error
                    payload = {"chat_id": chat_id, "text": chunk}
                    try:
                        self._post("sendMessage", payload)
                    except Exception:
                        pass
                else:
                    pass

    def get_updates(self, offset: Optional[int] = None, timeout: int = 2) -> List[Dict[str, Any]]:
        payload: Dict[str, Any] = {"timeout": timeout, "limit": 20}
        if offset is not None:
            payload["offset"] = offset
        try:
            res = self._post("getUpdates", payload, timeout=timeout + 5)
            return res.get("result", [])
        except Exception:
            return []

class TelegramRemoteBridge:
    """
    On-Demand Telegram bridge connecting an AGX Agent to mobile Telegram chat.
    Strictly on-demand lifecycle: active only while run() is executing.
    """
    def __init__(self, agent: Any, bot_token: str, allowed_chat_ids: List[int]):
        self.agent = agent
        self.bot_token = bot_token
        self.allowed_chat_ids = allowed_chat_ids
        self.client = TelegramClient(bot_token)
        self.stop_requested = threading.Event()
        self.bot_info: Dict[str, Any] = {}

    def start(self):
        try:
            self.bot_info = self.client.get_me()
        except Exception as e:
            console.print(f"[bold red]Failed to connect to Telegram Bot API:[/bold red] {e}\n")
            return

        bot_username = self.bot_info.get("username", "UnknownBot")
        primary_chat = self.allowed_chat_ids[0] if self.allowed_chat_ids else 0

        panel = Panel(
            f"[bold green]● Telegram Remote Bridge Active[/bold green]\n"
            f"[bold white]Bot:[/bold white] @{bot_username}\n"
            f"[bold white]Authorized Chat ID:[/bold white] {primary_chat}\n"
            f"[bold white]Workspace:[/bold white] {self.agent.workspace}\n"
            f"[bold white]Active Model:[/bold white] {self.agent.get_model_display_name()}\n\n"
            f"[dim]Listening for commands via Telegram...\nPress Ctrl+C or send /stop in Telegram to detach.[/dim]",
            title="[bold cyan]📡 AGX Remote Control Bridge[/bold cyan]",
            border_style="cyan",
            box=ROUNDED
        )
        console.print(panel)
        console.print()

        # Send greeting to authorized chat
        start_msg = (
            f"🟢 *AGX Remote Bridge Active*\n\n"
            f"📁 *Workspace*: `{self.agent.workspace}`\n"
            f"🧠 *Model*: `{self.agent.get_model_display_name()}`\n"
            f"🆔 *Session*: `{self.agent.session_id}`\n\n"
            f"Type your coding prompt directly, or use commands:\n"
            f"• `/status` – Session & model state\n"
            f"• `/model <id>` – Switch AI model\n"
            f"• `/git <status|diff|log>` – Run git\n"
            f"• `/usage` – View quota & speed\n"
            f"• `/thought` – View last reasoning trace\n"
            f"• `/stop` – Detach remote bridge"
        )
        if primary_chat:
            self.client.send_message(primary_chat, start_msg)

        # Drop old pending updates
        self.client.get_updates(offset=-1, timeout=0)
        last_offset: Optional[int] = None

        try:
            while not self.stop_requested.is_set():
                updates = self.client.get_updates(offset=last_offset, timeout=2)
                for u in updates:
                    last_offset = u["update_id"] + 1
                    msg = u.get("message")
                    if not msg:
                        continue

                    chat_id = msg.get("chat", {}).get("id")
                    if chat_id not in self.allowed_chat_ids:
                        console.print(f"[bold red]⛔ Dropped unauthorized Telegram message from chat_id {chat_id}[/bold red]")
                        self.client.send_message(chat_id, "⛔ *Unauthorized*: This AGX instance is strictly private.")
                        continue

                    text = msg.get("text", "").strip()
                    if not text:
                        continue

                    self._handle_message(chat_id, text)

        except (KeyboardInterrupt, EOFError):
            console.print("\n[yellow]Ctrl+C received. Detaching Telegram bridge...[/yellow]")
        finally:
            self.stop()

    def stop(self):
        self.stop_requested.set()
        primary_chat = self.allowed_chat_ids[0] if self.allowed_chat_ids else 0
        if primary_chat:
            try:
                self.client.send_message(primary_chat, "🔴 *AGX Remote Bridge Detached*. Back to local terminal.")
            except Exception:
                pass
        console.print("[dim]● Telegram Remote Bridge closed. Local prompt resumed.[/dim]\n")

    def _handle_message(self, chat_id: int, text: str):
        if text.startswith("/"):
            self._handle_command(chat_id, text)
        else:
            self._handle_prompt(chat_id, text)

    def _handle_command(self, chat_id: int, cmd_str: str):
        parts = cmd_str.split(maxsplit=1)
        raw_cmd = parts[0].lower()
        arg = parts[1].strip() if len(parts) > 1 else ""

        if raw_cmd in ["/stop", "/detach", "/exit"]:
            self.client.send_message(chat_id, "🛑 Stopping remote bridge and returning to local terminal...")
            self.stop_requested.set()

        elif raw_cmd == "/status":
            turns = sum(1 for m in self.agent.messages if m.get("role") == "user")
            status_text = (
                f"📊 *AGX Status*\n"
                f"• *Model*: `{self.agent.get_model_display_name()}`\n"
                f"• *Quota*: `{self.agent.get_quota_display()}`\n"
                f"• *Workspace*: `{self.agent.workspace}`\n"
                f"• *Session ID*: `{self.agent.session_id}`\n"
                f"• *User Turns*: {turns}"
            )
            self.client.send_message(chat_id, status_text)

        elif raw_cmd in ["/model", "/models"]:
            if not arg:
                active = self.agent.get_model_display_name()
                models_msg = (
                    f"🧠 *Active Model*: `{active}`\n\n"
                    f"Available models:\n"
                    f"1. `auto` – Smart Hybrid Router (550B & 120B)\n"
                    f"2. `120b` – Groq (gpt-oss-120b)\n"
                    f"3. `550b` – Nvidia (nemotron-550b)\n"
                    f"4. `27b` – Groq (qwen-27b)\n"
                    f"5. `30b` – Nvidia (nemotron-30b)\n\n"
                    f"Switch with: `/model <num or name>`"
                )
                self.client.send_message(chat_id, models_msg)
            else:
                from cli import resolve_model_argument
                target = resolve_model_argument(arg)
                self.agent.router.set_model(target)
                self.agent.last_resolved_model = target if target != "auto" else None
                new_name = self.agent.get_model_display_name()
                console.print(f"[cyan]● Remote Model Switch:[/cyan] {target} ({new_name})")
                self.client.send_message(chat_id, f"✔ *Active model set to*: `{new_name}` (`{target}`)")

        elif raw_cmd == "/thought":
            thought = getattr(self.agent, "last_reasoning", "").strip()
            if not thought:
                self.client.send_message(chat_id, "🤔 No reasoning trace recorded for the latest response.")
            else:
                tokens = len(thought) // 4
                self.client.send_message(chat_id, f"🧠 *Reasoning Trace* (~{tokens} tokens):\n\n```\n{thought}\n```")

        elif raw_cmd == "/usage":
            nvc = TRACKER.data.get("nvidia_credits", {})
            grl = TRACKER.data.get("groq_rate_limits", {})
            sm = TRACKER.session_metrics
            usage_msg = (
                f"📊 *AGX Usage & Limits*\n\n"
                f"🟢 *Nvidia NIM*: {nvc.get('remaining_credits', 1000)} / {nvc.get('initial_credits', 1000)} cred\n"
                f"⚡ *Groq LPU*: {grl.get('remaining_requests', 1000)} / {grl.get('limit_requests', 1000)} req/day\n"
                f"• Tokens/min: {grl.get('remaining_tokens', 8000)} / {grl.get('limit_tokens', 8000)}\n\n"
                f"📈 *Session Throughput*:\n"
                f"• Turns: {sm['turns']}\n"
                f"• Tokens: {sm['prompt_tokens']:,} in / {sm['completion_tokens']:,} out\n"
            )
            if sm["ttft_samples"]:
                avg_ttft = sum(sm["ttft_samples"]) / len(sm["ttft_samples"])
                avg_speed = sum(sm["speed_samples"]) / len(sm["speed_samples"])
                usage_msg += f"• Avg TTFT: {avg_ttft:.1f}ms • Speed: {avg_speed:.1f} tok/s\n"
            self.client.send_message(chat_id, usage_msg)

        elif raw_cmd == "/git":
            git_args = shlex.split(arg) if arg else ["status", "-sb"]
            try:
                res = subprocess.run(
                    ["git", "-C", self.agent.workspace] + git_args,
                    capture_output=True,
                    text=True,
                    timeout=15,
                    encoding="utf-8",
                    errors="replace"
                )
                output = (res.stdout or res.stderr).strip() or "No output."
                self.client.send_message(chat_id, f"🐙 *Git Output* (`git {' '.join(git_args)}`):\n```\n{output[:3500]}\n```")
            except Exception as e:
                self.client.send_message(chat_id, f"❌ Git execution error: `{e}`")

        else:
            self.client.send_message(chat_id, f"❓ Unknown remote command: `{raw_cmd}`. Try /status, /model, /git, /usage, /thought, /stop")

    def _handle_prompt(self, chat_id: int, prompt: str):
        console.print(f"[bold cyan]📱 Telegram Prompt:[/bold cyan] {prompt}")
        self.client.send_chat_action(chat_id, "typing")

        def on_tool(name: str, args: dict):
            detail = str(args.get("path") or args.get("command") or "")[:40]
            self.client.send_chat_action(chat_id, "typing")

        def on_attached(files: List[str]):
            f_list = ", ".join(files)
            self.client.send_message(chat_id, f"📎 *Loaded files*: `{f_list}`")

        try:
            answer, model_used, dur, tokens = self.agent.run_turn(
                user_input=prompt,
                on_tool_start=on_tool,
                on_attached_files=on_attached
            )
            console.print(f"[bold green]✔ Sent response to Telegram[/bold green] [dim]({dur:.1f}s • {tokens} tok • {model_used})[/dim]\n")
            if not answer.strip():
                answer = "*(Done with tool actions)*"
            self.client.send_message(chat_id, answer)
        except Exception as e:
            console.print(f"[bold red]Error in remote turn:[/bold red] {e}\n")
            self.client.send_message(chat_id, f"❌ *Turn Error*: `{e}`")

def run_remote_bridge(agent: Any):
    bot_token, allowed_chat_ids = load_telegram_config()
    if not bot_token:
        console.print("[bold red]Telegram Bot Token not configured.[/bold red]")
        console.print("[dim]Save token and chat_id in ~/.agx/telegram.json or set TELEGRAM_BOT_TOKEN environment variable.[/dim]\n")
        return
    if not allowed_chat_ids:
        console.print("[bold red]No allowed Telegram chat IDs configured.[/bold red]")
        console.print("[dim]Set allowed_chat_ids in ~/.agx/telegram.json or TELEGRAM_CHAT_ID.[/dim]\n")
        return

    bridge = TelegramRemoteBridge(agent=agent, bot_token=bot_token, allowed_chat_ids=allowed_chat_ids)
    bridge.start()
