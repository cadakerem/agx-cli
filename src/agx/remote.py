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
import queue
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
from agx.usage import TRACKER
from agx.ui import UIStreamHandler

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

    def send_message_with_keyboard(
        self,
        chat_id: int,
        text: str,
        reply_markup: Dict[str, Any],
        parse_mode: Optional[str] = "Markdown"
    ) -> Dict[str, Any]:
        """Sends a message accompanied by an InlineKeyboardMarkup."""
        payload: Dict[str, Any] = {
            "chat_id": chat_id,
            "text": text,
            "reply_markup": reply_markup
        }
        if parse_mode:
            payload["parse_mode"] = parse_mode
        try:
            return self._post("sendMessage", payload)
        except RuntimeError as exc:
            if parse_mode and ("parse" in str(exc).lower() or "400" in str(exc)):
                payload.pop("parse_mode", None)
                return self._post("sendMessage", payload)
            raise

    def edit_message_text(
        self,
        chat_id: int,
        message_id: int,
        text: str,
        reply_markup: Optional[Dict[str, Any]] = None,
        parse_mode: Optional[str] = "Markdown"
    ) -> Dict[str, Any]:
        """Edits existing message text and optionally updates reply_markup."""
        payload: Dict[str, Any] = {
            "chat_id": chat_id,
            "message_id": message_id,
            "text": text
        }
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup
        if parse_mode:
            payload["parse_mode"] = parse_mode
        try:
            return self._post("editMessageText", payload)
        except RuntimeError as exc:
            if parse_mode and ("parse" in str(exc).lower() or "400" in str(exc)):
                payload.pop("parse_mode", None)
                try:
                    return self._post("editMessageText", payload)
                except Exception:
                    return {}
            return {}
        except Exception:
            return {}

    def answer_callback_query(self, callback_query_id: str, text: Optional[str] = None):
        """Acknowledges an inline keyboard callback query."""
        payload: Dict[str, Any] = {"callback_query_id": callback_query_id}
        if text:
            payload["text"] = text
        try:
            self._post("answerCallbackQuery", payload, timeout=5)
        except Exception:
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

    def get_file(self, file_id: str) -> Dict[str, Any]:
        """Gets Telegram file metadata including file_path."""
        res = self._post("getFile", {"file_id": file_id})
        return res.get("result", {})

    def download_file_bytes(self, file_path: str) -> bytes:
        """Downloads file binary bytes from Telegram Bot API."""
        url = f"https://api.telegram.org/file/bot{self.bot_token}/{file_path}"
        req = urllib.request.Request(url, headers={"User-Agent": "AGX-Telegram-Bridge"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.read()

    def send_voice(
        self,
        chat_id: int,
        voice_bytes: bytes,
        caption: Optional[str] = None,
        filename: str = "response.mp3"
    ) -> Dict[str, Any]:
        """Sends voice audio file via Telegram sendVoice endpoint using multipart/form-data."""
        import uuid, io
        boundary = f"----WebKitFormBoundary{uuid.uuid4().hex}"
        body = io.BytesIO()

        # chat_id field
        body.write(f"--{boundary}\r\n".encode("utf-8"))
        body.write(f'Content-Disposition: form-data; name="chat_id"\r\n\r\n{chat_id}\r\n'.encode("utf-8"))

        if caption:
            caption_short = caption[:1000]
            body.write(f"--{boundary}\r\n".encode("utf-8"))
            body.write(f'Content-Disposition: form-data; name="caption"\r\n\r\n{caption_short}\r\n'.encode("utf-8"))

        # voice field
        body.write(f"--{boundary}\r\n".encode("utf-8"))
        body.write(f'Content-Disposition: form-data; name="voice"; filename="{filename}"\r\n'.encode("utf-8"))
        body.write(b"Content-Type: audio/mpeg\r\n\r\n")
        body.write(voice_bytes)
        body.write(b"\r\n")

        body.write(f"--{boundary}--\r\n".encode("utf-8"))

        url = self._BASE_URL.format(token=self.bot_token, method="sendVoice")
        req = urllib.request.Request(
            url,
            data=body.getvalue(),
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"}
        )
        with self._lock:
            try:
                with urllib.request.urlopen(req, timeout=30) as resp:
                    raw = resp.read().decode("utf-8")
                    return json.loads(raw)
            except Exception as e:
                console.print(f"[bold red]Failed to send voice message:[/bold red] {e}")
                return {}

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
        self.worker_thread: Optional[threading.Thread] = None
        self._task_queue: queue.Queue = queue.Queue()
        self._task_worker_thread: Optional[threading.Thread] = None
        self.bot_info: Dict[str, Any] = {}
        self._pending_approvals: Dict[str, Dict[str, Any]] = {}
        self.tts_voice: str = "tr-TR-AhmetNeural"
        self.voice_reply_mode: str = "auto"  # 'auto', 'always', 'off'

    def is_active(self) -> bool:
        """Returns True if the background bridge thread is alive and running."""
        return not self.stop_requested.is_set() and self.worker_thread is not None and self.worker_thread.is_alive()

    def start_background(self) -> bool:
        """Starts the Telegram bridge listener in a background daemon thread."""
        if self.is_active():
            console.print("[yellow]Telegram Remote Bridge is already running in background.[/yellow]\n")
            return True

        try:
            self.bot_info = self.client.get_me()
        except Exception as e:
            console.print(f"[bold red]Failed to connect to Telegram Bot API:[/bold red] {e}\n")
            return False

        bot_username = self.bot_info.get("username", "UnknownBot")
        primary_chat = self.allowed_chat_ids[0] if self.allowed_chat_ids else 0

        self.stop_requested.clear()
        self._task_worker_thread = threading.Thread(target=self._task_worker_loop, daemon=True, name="AGX-TelegramWorker")
        self._task_worker_thread.start()
        self.worker_thread = threading.Thread(target=self._run_loop, daemon=True, name="AGX-TelegramBridge")
        self.worker_thread.start()

        panel = Panel(
            f"[bold green]● Telegram Remote Bridge is ACTIVE (Concurrent Mode)[/bold green]\n"
            f"[bold white]Bot:[/bold white] @{bot_username}\n"
            f"[bold white]Authorized Chat ID:[/bold white] {primary_chat}\n"
            f"[bold white]Workspace:[/bold white] {self.agent.workspace}\n"
            f"[bold white]Dual-Screen:[/bold white] [green]ON[/green] (Terminal & Telegram synchronized)\n\n"
            f"[dim]You can now type prompts from BOTH this terminal AND Telegram (@{bot_username}).\n"
            f"Type '/remote stop' or '/remote off' to detach at any time.[/dim]",
            title="[bold cyan]📡 AGX Remote Control Bridge[/bold cyan]",
            border_style="cyan",
            box=ROUNDED
        )
        console.print(panel)
        console.print()

        # Send greeting to authorized chat
        start_msg = (
            f"🟢 *AGX Remote Bridge Active (Concurrent Mode)*\n\n"
            f"📁 *Workspace*: `{self.agent.workspace}`\n"
            f"🧠 *Model*: `{self.agent.get_model_display_name()}`\n"
            f"🆔 *Session*: `{self.agent.session_id}`\n\n"
            f"🎙️ Send voice notes or text messages to command AGX.\n"
            f"💻 Dual-Screen active: use terminal and Telegram simultaneously!\n\n"
            f"Commands:\n"
            f"• `/status` – Session & model status\n"
            f"• `/model <id>` – Switch model\n"
            f"• `/git <status|diff|log>` – Inspect git status\n"
            f"• `/usage` – View quota & latency metrics\n"
            f"• `/thought` – View latest reasoning steps\n"
            f"• `/stop` – Detach remote bridge"
        )
        if primary_chat:
            self.client.send_message(primary_chat, start_msg)
        return True

    def start(self):
        """Blocking start for legacy or standalone invocation."""
        if self.start_background():
            try:
                while self.is_active():
                    time.sleep(0.5)
            except (KeyboardInterrupt, EOFError):
                console.print("\n[yellow]Ctrl+C received. Detaching Telegram bridge...[/yellow]")
            finally:
                self.stop()

    def _task_worker_loop(self):
        """Executes incoming Telegram prompts/commands off the polling thread so approval callbacks never deadlock."""
        while not self.stop_requested.is_set():
            try:
                task = self._task_queue.get(timeout=0.2)
            except queue.Empty:
                continue
            if task is None:
                break
            kind, chat_id, payload = task
            try:
                if kind == "voice":
                    self._handle_voice(chat_id, payload)
                elif kind == "message":
                    self._handle_message(chat_id, payload)
            except Exception as e:
                console.print(f"[bold red]Telegram worker error:[/bold red] {e}")
            finally:
                self._task_queue.task_done()

    def _run_loop(self):
        """Internal polling loop running on background thread (never blocks on agent turns or approvals)."""
        # Drop old pending updates and advance offset so stale messages never replay
        last_offset: Optional[int] = None
        try:
            stale = self.client.get_updates(offset=-1, timeout=0)
            if isinstance(stale, list) and stale:
                last_offset = stale[-1]["update_id"] + 1
        except Exception:
            last_offset = None

        while not self.stop_requested.is_set():
            try:
                updates = self.client.get_updates(offset=last_offset, timeout=2)
                for u in updates:
                    last_offset = u["update_id"] + 1

                    # Handle Inline Keyboard Callback Queries (Approve / Reject actions)
                    cb = u.get("callback_query")
                    if cb:
                        cb_id = cb.get("id")
                        cb_data = cb.get("data", "")
                        from_user = cb.get("from", {})
                        from_id = from_user.get("id")
                        if from_id not in self.allowed_chat_ids:
                            self.client.answer_callback_query(cb_id, text="⛔ Unauthorized action.")
                            continue

                        if cb_data.startswith("appr:") or cb_data.startswith("rejc:"):
                            action, req_id = cb_data.split(":", 1)
                            approved = (action == "appr")
                            if req_id in self._pending_approvals:
                                item = self._pending_approvals[req_id]
                                item["approved"] = approved
                                item["event"].set()

                                ans_text = "✔ Approved, executing action..." if approved else "✖ Rejected, action halted."
                                self.client.answer_callback_query(cb_id, text=ans_text)

                                cb_msg = cb.get("message", {})
                                m_chat_id = cb_msg.get("chat", {}).get("id")
                                m_id = cb_msg.get("message_id")
                                if m_chat_id and m_id:
                                    status_badge = "\n\n✅ *APPROVED (Executing...)*" if approved else "\n\n❌ *REJECTED (Cancelled)*"
                                    new_text = item.get("text", "") + status_badge
                                    self.client.edit_message_text(m_chat_id, m_id, new_text, reply_markup=None)
                        continue

                    msg = u.get("message")
                    if not msg:
                        continue

                    chat_id = msg.get("chat", {}).get("id")
                    from_id = (msg.get("from") or {}).get("id")
                    is_authorized = (chat_id in self.allowed_chat_ids) and (from_id is None or from_id in self.allowed_chat_ids)
                    if not is_authorized:
                        console.print(f"[bold red]⛔ Dropped unauthorized Telegram message from chat_id {chat_id}[/bold red]")
                        self.client.send_message(chat_id, "⛔ *Unauthorized*: This AGX instance is strictly private.")
                        continue

                    # Handle voice message via worker queue so polling never blocks
                    voice_obj = msg.get("voice") or msg.get("audio")
                    if voice_obj:
                        self._task_queue.put(("voice", chat_id, voice_obj))
                        continue

                    text = msg.get("text", "").strip()
                    if not text:
                        continue

                    # Handle /stop, /cancel, /abort immediately on polling thread so active turns can be interrupted
                    if text.lower().split(maxsplit=1)[0] in ("/stop", "/cancel", "/abort", "/detach", "/exit"):
                        if getattr(self.agent, "is_busy", False):
                            self.agent.is_interrupted = True
                        self._handle_command(chat_id, text)
                        continue

                    self._task_queue.put(("message", chat_id, text))
            except Exception:
                if not self.stop_requested.is_set():
                    time.sleep(1)

    def _cancel_pending_approvals(self):
        """Rejects and wakes all threads blocked in request_approval()."""
        for _req_id, item in list(self._pending_approvals.items()):
            try:
                item["approved"] = False
                ev = item.get("event")
                if ev is not None:
                    ev.set()
            except Exception:
                pass

    def stop(self):
        self.stop_requested.set()
        self._cancel_pending_approvals()
        try:
            self._task_queue.put_nowait(None)
        except Exception:
            pass
        if self._task_worker_thread and self._task_worker_thread.is_alive():
            self._task_worker_thread.join(timeout=1.0)
        primary_chat = self.allowed_chat_ids[0] if self.allowed_chat_ids else 0
        if primary_chat:
            try:
                self.client.send_message(primary_chat, "🔴 *AGX Remote Bridge Detached*. Back to local terminal only.")
            except Exception:
                pass
        console.print("[dim]● Telegram Remote Bridge stopped. Terminal prompt only.[/dim]\n")

    def notify_terminal_start(self, user_prompt: str):
        """Notifies Telegram that a prompt was started from the local terminal."""
        primary_chat = self.allowed_chat_ids[0] if self.allowed_chat_ids else 0
        if primary_chat:
            short_p = user_prompt[:200] + ("..." if len(user_prompt) > 200 else "")
            try:
                self.client.send_message(primary_chat, f"💻 *Terminal Prompt*: \"_{short_p}_\"")
            except Exception:
                pass

    def notify_auto_compact(self, old_tokens: int, new_tokens: int, reduction_pct: float):
        if not self.is_active():
            return
        for cid in self.allowed_chat_ids:
            try:
                self.client.send_message(
                    cid,
                    f"🗜️ *Auto-Compacted Context*\n"
                    f"`{old_tokens:,}` → `{new_tokens:,}` tokens (`{reduction_pct:.0f}%` reduction)"
                )
            except Exception:
                pass

    def notify_terminal_finish(self, answer: str, model_used: str, dur: float, tokens: int):
        """Mirrors local terminal response to Telegram so phone transcript remains in sync."""
        primary_chat = self.allowed_chat_ids[0] if self.allowed_chat_ids else 0
        if primary_chat:
            try:
                git_summary = self.get_git_change_summary()
                msg = answer
                if git_summary:
                    msg += f"\n\n{git_summary}"
                msg += f"\n\n_⚡ {dur:.1f}s • {tokens} tok • {model_used}_"
                self.client.send_message(primary_chat, f"💻 *Terminal Response*:\n\n{msg}")
            except Exception:
                pass

    def _handle_message(self, chat_id: int, text: str):
        if text.startswith("/"):
            self._handle_command(chat_id, text)
        else:
            self._handle_prompt(chat_id, text)

    def _handle_command(self, chat_id: int, cmd_str: str):
        parts = cmd_str.split(maxsplit=1)
        raw_cmd = parts[0].lower()
        arg = parts[1].strip() if len(parts) > 1 else ""

        if raw_cmd in ["/cancel", "/abort"]:
            self.agent.is_interrupted = True
            self._cancel_pending_approvals()
            self.client.send_message(chat_id, "🛑 Active turn and pending approvals cancelled.")

        elif raw_cmd in ["/stop", "/detach", "/exit"]:
            self.agent.is_interrupted = True
            self._cancel_pending_approvals()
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

        elif raw_cmd in ["/orchestrator", "/orch"]:
            r = self.agent.router
            msg = (
                f"🎛️ *Orchestrator Configuration*\n"
                f"• *Mode*: `{r.current_model}`\n"
                f"• *Planner*: `{getattr(r, 'planner_model', 'n/a')}`\n"
                f"• *Executor*: `{getattr(r, 'executor_model', 'n/a')}`"
            )
            self.client.send_message(chat_id, msg)

        elif raw_cmd in ["/model", "/models"]:
            if not arg:
                from agx.ui import get_active_available_models
                active = self.agent.get_model_display_name()
                lines = [f"🧠 *Active Model*: `{active}`\n", "Available models:"]
                for m in get_active_available_models():
                    lines.append(f"{m['num']}. `{m['id']}` – {m['name']}")
                lines.append("\nSwitch with: `/model <num or name>`")
                models_msg = "\n".join(lines)
                self.client.send_message(chat_id, models_msg)
            else:
                lock = getattr(self.agent, "turn_lock", None)
                acquired = lock.acquire(blocking=False) if lock is not None else False
                if lock is not None and not acquired:
                    self.client.send_message(chat_id, "⏳ *Agent Busy*: Cannot switch model while a turn is running.")
                    return
                try:
                    from agx.cli import parse_model_and_effort
                    try:
                        target, effort = parse_model_and_effort(arg)
                    except ValueError as e:
                        self.client.send_message(chat_id, f"❌ {e}")
                        return
                    self.agent.router.set_model(target, effort=effort)
                    self.agent.last_resolved_model = None if target in ("auto", "orchestrator") else target
                    new_name = self.agent.get_model_display_name()
                    console.print(f"[cyan]● Remote Model Switch:[/cyan] {target} ({new_name})")
                    self.client.send_message(chat_id, f"✔ *Active model set to*: `{new_name}` (`{target}`)")
                finally:
                    if acquired:
                        lock.release()

        elif raw_cmd == "/thought":
            thought = getattr(self.agent, "last_reasoning", "").strip()
            if not thought:
                self.client.send_message(chat_id, "🤔 No reasoning trace recorded for the latest response.")
            else:
                tokens = len(thought) // 4
                self.client.send_message(chat_id, f"🧠 *Reasoning Trace* (~{tokens} tokens):\n\n```\n{thought}\n```")

        elif raw_cmd in ["/tasks", "/task", "/ps"]:
            from agx.tasks import TASK_MANAGER
            tasks = TASK_MANAGER.list_tasks()
            if not tasks:
                self.client.send_message(chat_id, "ℹ️ No background tasks active in this session.")
            else:
                lines = ["⚙️ *AGX Background & Daemon Tasks*:"]
                for t in tasks:
                    status = t.poll_status()
                    lines.append(f"• `{t.task_id}` [{status}] PID: {t.pid} ({t.get_duration_str()})\n  `{t.command}`")
                self.client.send_message(chat_id, "\n".join(lines))

        elif raw_cmd == "/kill":
            if not arg:
                self.client.send_message(chat_id, "⚠️ Usage: `/kill <task_id>` (e.g. `/kill task_001`)")
            else:
                from agx.tasks import TASK_MANAGER
                ok, msg = TASK_MANAGER.kill_task(arg)
                prefix = "✔" if ok else "❌"
                self.client.send_message(chat_id, f"{prefix} {msg}")

        elif raw_cmd == "/usage":
            def _tg_bar(pct: float, length: int = 18) -> str:
                pct = max(0.0, min(100.0, float(pct)))
                filled = int(round((pct / 100.0) * length))
                return "█" * filled + "░" * (length - filled)

            from agx.config import KEYS
            nvc = TRACKER.data.get("nvidia_credits", {})
            grl = TRACKER.data.get("groq_rate_limits", {})
            sm = TRACKER.session_metrics

            rem_c = nvc.get("remaining_credits", 1000)
            lim_c = nvc.get("initial_credits", 1000)
            c_pct = (rem_c / lim_c * 100.0) if lim_c > 0 else 100.0

            rem_req = grl.get("remaining_requests", 1000)
            lim_req = grl.get("limit_requests", 1000)
            req_pct = (rem_req / lim_req * 100.0) if lim_req > 0 else 100.0

            rem_tok = grl.get("remaining_tokens", 8000)
            lim_tok = grl.get("limit_tokens", 8000)
            tok_pct = (rem_tok / lim_tok * 100.0) if lim_tok > 0 else 100.0

            sections = ["📊 *AGX Quotas & Limits*\n"]

            if KEYS.get("GROQ_API_KEY") or not KEYS:
                sections.append(
                    "*GROQ LPU (GPT-OSS & QWEN)*\n"
                    f"• Daily Requests (Resets in {grl.get('reset_requests', '24h')}):\n"
                    f"`[{_tg_bar(req_pct)}] {req_pct:6.2f}%` ({rem_req:,}/{lim_req:,})\n"
                    f"• Rate Limit (Resets in {grl.get('reset_tokens', '1m')}):\n"
                    f"`[{_tg_bar(tok_pct)}] {tok_pct:6.2f}%` ({rem_tok:,}/{lim_tok:,} TPM)\n"
                )

            if KEYS.get("NVIDIA_API_KEY"):
                sections.append(
                    "*NVIDIA NIM MODELS*\n"
                    "• Evaluation Credits (1 Credit/call):\n"
                    f"`[{_tg_bar(c_pct)}] {c_pct:6.2f}%` ({rem_c:,}/{lim_c:,} cred)\n"
                    "• Rate Limit (Resets in 1m):\n"
                    f"`[{_tg_bar(100.0)}] 100.00%` (40 RPM Tier)\n"
                )

            if KEYS.get("GEMINI_API_KEY"):
                gem_rem, gem_limit, gem_pct = TRACKER.get_provider_quota("gemini")
                sections.append(
                    "*GEMINI MODELS*\n"
                    "• Daily Requests (Resets in 24h):\n"
                    f"`[{_tg_bar(gem_pct)}] {gem_pct:6.2f}%` ({gem_rem:,}/{gem_limit:,} RPD)\n"
                )

            if KEYS.get("OPENROUTER_API_KEY"):
                or_rem, or_limit, or_pct = TRACKER.get_provider_quota("openrouter")
                sections.append(
                    "*OPENROUTER (:free)*\n"
                    "• Daily Requests (Resets in 24h):\n"
                    f"`[{_tg_bar(or_pct)}] {or_pct:6.2f}%` ({or_rem:,}/{or_limit:,} RPD)\n"
                )

            if KEYS.get("MISTRAL_API_KEY"):
                sections.append(
                    "*MISTRAL CODESTRAL*\n"
                    "• Rate Limit (Resets in 1m):\n"
                    f"`[{_tg_bar(100.0)}] 100.00%`\n"
                )

            if KEYS.get("ANTHROPIC_API_KEY") or KEYS.get("OPENAI_API_KEY"):
                sections.append(
                    "*CLAUDE & OPENAI MODELS*\n"
                    "• Daily Requests (Resets in 24h):\n"
                    f"`[{_tg_bar(100.0)}] 100.00%`\n"
                )


            if sm.get("ttft_samples"):
                avg_ttft = sum(sm["ttft_samples"]) / len(sm["ttft_samples"])
                avg_speed = sum(sm["speed_samples"]) / len(sm["speed_samples"])
                sections.append(f"\n⚡ *Latency*: {avg_ttft:.1f}ms TTFT • {avg_speed:.1f} tok/s")

            usage_msg = "\n".join(sections)
            self.client.send_message(chat_id, usage_msg)

        elif raw_cmd == "/git":
            git_args = shlex.split(arg) if arg else ["status", "-sb"]
            sub = git_args[0].lower() if git_args else "status"
            is_ro = sub in {"status", "diff", "log", "show", "rev-parse"} or (
                sub == "branch" and not any(t in {"-d", "-D", "-m", "-M", "--delete", "--move"} for t in git_args[1:])
            )
            if not is_ro:
                approved = self.request_approval(
                    chat_id,
                    "git",
                    {"command": f"git {' '.join(git_args)}"},
                    f"Non-read-only git subcommand: {sub}",
                    risk_level="HIGH",
                )
                if not approved:
                    self.client.send_message(chat_id, "✖ *Git command rejected.*")
                    return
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

        elif raw_cmd in ["/compact", "/comp"]:
            lock = getattr(self.agent, "turn_lock", None)
            acquired = lock.acquire(blocking=False) if lock is not None else False
            if lock is not None and not acquired:
                self.client.send_message(chat_id, "⏳ *Agent Busy*: Cannot compact context while a turn is running.")
                return
            try:
                if len(self.agent.messages) <= 2:
                    self.client.send_message(chat_id, "ℹ️ Conversation history is too short to compact.")
                else:
                    self.client.send_message(chat_id, "🗜️ *Compacting Conversation Context* via Groq LPU...")
                    old_tok, new_tok, pct = self.agent.compact()
                    self.client.send_message(
                        chat_id,
                        f"✔ *Context Compacted Successfully*\n\n"
                        f"• Before: `{old_tok:,}` tokens\n"
                        f"• After: `{new_tok:,}` tokens\n"
                        f"• Saved: `~{pct:.0f}%` context window"
                    )
            finally:
                if acquired:
                    lock.release()

        elif raw_cmd in ["/test-loop", "/loop", "/tdd"]:
            self.client.send_message(chat_id, f"🧪 *Starting Test-Loop* (`{arg or 'default tests'}`)...")
            clean_cmd = arg.strip()
            if not clean_cmd:
                ws = pathlib.Path(self.agent.workspace)
                if (ws / "pytest.ini").exists() or (ws / "tests").exists():
                    clean_cmd = "pytest"
                elif (ws / "package.json").exists():
                    clean_cmd = "npm test"
                else:
                    clean_cmd = f"{sys.executable} -m unittest"
            loop_prompt = f"Execute test command `{clean_cmd}` using run_command. If it fails, analyze the error trace, inspect and fix the code using your tools, and re-run tests until green."
            self._handle_prompt(chat_id, loop_prompt)

        elif raw_cmd in ["/approval", "/approvals", "/yolo", "/safe", "/permission"]:
            arg_lower = (arg or "").lower().strip()
            is_mutating = raw_cmd in ("/yolo", "/safe") or arg_lower in ("auto", "yolo", "all", "accept-all", "smart", "safe", "default", "strict", "ask", "ask-all")
            lock = getattr(self.agent, "turn_lock", None) if is_mutating else None
            acquired = lock.acquire(blocking=False) if lock is not None else False
            if lock is not None and not acquired:
                self.client.send_message(chat_id, "⏳ *Agent Busy*: Cannot change approval mode while a turn is running.")
                return
            try:
                if raw_cmd == "/yolo" or arg_lower in ["auto", "yolo", "all", "accept-all"]:
                    self.agent.approval_mode = "auto"
                    self.client.send_message(chat_id, "🟢 *Autonomous Mode (YOLO) Active*\nAll critical actions and file modifications will execute without confirmation.")
                elif raw_cmd == "/safe" or arg_lower in ["smart", "safe", "default"]:
                    self.agent.approval_mode = "smart"
                    self.client.send_message(chat_id, "🟡 *Smart Security Mode (Safe) Active*\nConfirmation buttons will only be prompted for destructive commands and critical files.")
                elif arg_lower in ["strict", "ask", "ask-all"]:
                    self.agent.approval_mode = "strict"
                    self.client.send_message(chat_id, "🔴 *Strict Review Mode Active*\nConfirmation buttons will be prompted for all file edits and commands.")
                else:
                    curr = getattr(self.agent, "approval_mode", "smart")
                    self.client.send_message(
                        chat_id,
                        f"🛡️ *AGX Approval Mode*: `{curr.upper()}`\n\n"
                        f"• `/yolo` or `/approval auto` – Autonomous execution\n"
                        f"• `/safe` or `/approval smart` – Prompts on critical actions only\n"
                        f"• `/approval strict` – Prompts on every action"
                    )
            finally:
                if acquired:
                    lock.release()

        elif raw_cmd in ["/voice", "/tts", "/speaker"]:
            arg_lower = (arg or "").lower().strip()
            if arg_lower in ["ahmet", "male", "erkek"]:
                self.tts_voice = "tr-TR-AhmetNeural"
                self.client.send_message(chat_id, "🎙️ *Konuşmacı Güncellendi*: Ahmet (Doğal Erkek Neural Sesi)")
            elif arg_lower in ["emel", "female", "kadin", "kadın"]:
                self.tts_voice = "tr-TR-EmelNeural"
                self.client.send_message(chat_id, "🎙️ *Konuşmacı Güncellendi*: Emel (Doğal Kadın Neural Sesi)")
            elif arg_lower in ["always", "on", "ac", "aç"]:
                self.voice_reply_mode = "always"
                self.client.send_message(chat_id, "🔊 *Sesli Yanıt Modu*: DAİMA SESLİ AÇIK (Yazsan da konuşsan da sesli yanıt gelir).")
            elif arg_lower in ["auto", "otomatik"]:
                self.voice_reply_mode = "auto"
                self.client.send_message(chat_id, "🎙️ *Sesli Yanıt Modu*: OTOMATİK (Sesli mesaj attığında sesle yanıt verir).")
            elif arg_lower in ["off", "kapat", "mute"]:
                self.voice_reply_mode = "off"
                self.client.send_message(chat_id, "🔇 *Sesli Yanıt Modu*: KAPALI (Sadece metin olarak yanıt verir).")
            else:
                curr_voice = "Ahmet (Erkek Neural)" if "Ahmet" in self.tts_voice else "Emel (Kadın Neural)"
                self.client.send_message(
                    chat_id,
                    f"🎙️ *AGX Sesli Yanıt Ayarları*\n\n"
                    f"• *Mevcut Konuşmacı*: `{curr_voice}` (`{self.tts_voice}`)\n"
                    f"• *Mod*: `{self.voice_reply_mode.upper()}`\n\n"
                    f"Komutlar:\n"
                    f"• `/voice ahmet` – Ahmet (Doğal Erkek Sesi)\n"
                    f"• `/voice emel` – Emel (Doğal Kadın Sesi)\n"
                    f"• `/voice auto` – Sesli mesaja sesle yanıt ver (varsayılan)\n"
                    f"• `/voice always` – Her yanıtta sesli özet gönder\n"
                    f"• `/voice off` – Sesli yanıtları kapat"
                )

        else:
            self.client.send_message(chat_id, f"❓ Unknown remote command: `{raw_cmd}`. Try /status, /model, /git, /usage, /thought, /test-loop, /approval, /voice, /stop")

    def transcribe_voice(self, audio_bytes: bytes, filename: str = "voice.ogg") -> str:
        """Transcribes voice audio using Groq Whisper LPU API with zero LLM text token cost."""
        from agx.config import PROVIDERS
        from openai import OpenAI
        import io

        api_key = PROVIDERS.get("groq", {}).get("api_key")
        if not api_key:
            raise RuntimeError("GROQ_API_KEY is missing. Configure it to enable Groq Whisper voice transcription.")

        client = OpenAI(base_url="https://api.groq.com/openai/v1", api_key=api_key)
        bio = io.BytesIO(audio_bytes)
        bio.name = filename

        transcription = client.audio.transcriptions.create(
            model="whisper-large-v3",
            file=(filename, bio)
        )
        return getattr(transcription, "text", "").strip()

    def _handle_voice(self, chat_id: int, voice_obj: Dict[str, Any]):
        """Downloads Telegram voice note and transcribes with Groq Whisper."""
        file_id = voice_obj.get("file_id")
        duration = voice_obj.get("duration", 0)
        console.print(f"[bold cyan]🎙️ Received Telegram Voice Note[/bold cyan] [dim]({duration}s)[/dim]")
        self.client.send_chat_action(chat_id, "typing")
        self.client.send_message(chat_id, f"🎙️ *Voice Note Received* ({duration}s), transcribing...")

        try:
            file_info = self.client.get_file(file_id)
            file_path = file_info.get("file_path")
            if not file_path:
                raise RuntimeError("Telegram getFile returned empty file_path.")

            audio_bytes = self.client.download_file_bytes(file_path)
            ext = os.path.splitext(file_path)[1] or ".ogg"
            transcribed = self.transcribe_voice(audio_bytes, filename=f"voice{ext}")

            if not transcribed:
                self.client.send_message(chat_id, "⚠️ Could not transcribe clear speech from voice note.")
                return

            console.print(f"[bold green]✔ Groq Whisper:[/bold green] \"{transcribed}\"")
            self.client.send_message(chat_id, f"🗣️ *Transkript*: \"_{transcribed}_\"")

            # Route transcribed speech as voice prompt (triggers spoken reply)
            self._handle_prompt(chat_id, transcribed, is_voice_prompt=True)
        except Exception as e:
            console.print(f"[bold red]Voice transcription error:[/bold red] {e}")
            self.client.send_message(chat_id, f"❌ *Transcription Error*: `{e}`")

    def get_git_change_summary(self) -> Optional[str]:
        """Returns brief post-turn git diff statistics if repository was modified."""
        workspace = getattr(self.agent, "workspace", os.getcwd())
        try:
            check = subprocess.run(
                ["git", "-C", workspace, "rev-parse", "--is-inside-work-tree"],
                capture_output=True,
                text=True,
                timeout=3
            )
            if check.returncode != 0:
                return None

            res_stat = subprocess.run(
                ["git", "-C", workspace, "diff", "--stat"],
                capture_output=True,
                text=True,
                timeout=5,
                encoding="utf-8",
                errors="replace"
            )
            raw_stat = res_stat.stdout.strip()
            if not raw_stat:
                return None

            lines = [l.strip() for l in raw_stat.splitlines() if l.strip()]
            if not lines:
                return None

            summary_line = lines[-1]
            file_lines = lines[:-1]
            short_files = []
            for fl in file_lines[:4]:
                f_name = fl.split("|")[0].strip()
                short_files.append(f"`{os.path.basename(f_name)}`")

            files_str = ", ".join(short_files)
            if len(file_lines) > 4:
                files_str += f" ve +{len(file_lines) - 4} dosya"

            return f"📂 *Changes*: {files_str} ({summary_line})"
        except Exception:
            return None

    def request_approval(
        self,
        chat_id: int,
        name: str,
        args: Dict[str, Any],
        reason: str,
        risk_level: str = "HIGH",
        timeout: float = 60.0
    ) -> bool:
        """
        Sends an Inline Keyboard with Approve / Reject buttons to Telegram and waits for user decision.
        """
        import uuid
        req_id = uuid.uuid4().hex[:8]
        raw_target = str(args.get("command") or args.get("path") or name)
        if len(raw_target) > 120:
            target_str = raw_target[:117] + "..."
        else:
            target_str = raw_target

        risk_badge = "🔴 *CRITICAL ACTION*" if risk_level == "CRITICAL" else "🟡 *HIGH RISK*"
        prompt_text = (
            f"🛡️ *SECURITY APPROVAL REQUIRED*\n\n"
            f"• *Tool*: `{name}`\n"
            f"• *Risk Level*: {risk_badge}\n"
            f"• *Reason*: _{reason}_\n"
            f"• *Target*: `{target_str}`"
        )

        from agx.safety import generate_diff_preview, format_tool_args_preview
        known_tg_keys = {"command", "path", "content", "target", "replacement"}
        if isinstance(args, dict) and args and ((isinstance(name, str) and name.startswith("mcp__")) or any(k not in known_tg_keys for k in args.keys())):
            prompt_text += f"\n\n*Arguments*:\n```json\n{format_tool_args_preview(args, max_chars=500)}\n```"
        ws = getattr(self.agent, "workspace", ".") if self.agent else "."
        diff_snippet = generate_diff_preview(name, args, workspace=ws)
        if diff_snippet:
            lines = diff_snippet.splitlines()
            trunc = "\n".join(lines[:20])
            if len(lines) > 20:
                trunc += f"\n... ({len(lines) - 20} more lines)"
            prompt_text += f"\n\n*Proposed Diff Preview*:\n```diff\n{trunc}\n```"

        prompt_text += "\n\n⚠️ _Do you approve executing this action? (60s timeout)_"

        keyboard = {
            "inline_keyboard": [
                [
                    {"text": "✅ Approve (Execute)", "callback_data": f"appr:{req_id}"},
                    {"text": "❌ Reject (Cancel)", "callback_data": f"rejc:{req_id}"}
                ]
            ]
        }

        ev = threading.Event()
        item = {
            "event": ev,
            "approved": False,
            "text": prompt_text
        }
        self._pending_approvals[req_id] = item

        console.print(f"[bold yellow]⚠️  Waiting for Telegram approval: {name} (Risk: {risk_level}, ID: {req_id})...[/bold yellow]")

        try:
            res = self.client.send_message_with_keyboard(chat_id, prompt_text, keyboard)
            msg_id = res.get("result", {}).get("message_id")

            signaled = ev.wait(timeout=timeout)
            if not signaled:
                console.print(f"[bold red]⏰ Telegram approval timed out ({req_id}). Auto-rejected.[/bold red]")
                if msg_id:
                    timeout_text = prompt_text + "\n\n⏰ *Timed Out (Auto-Rejected)*"
                    self.client.edit_message_text(chat_id, msg_id, timeout_text, reply_markup=None)
                return False

            approved = item.get("approved", False)
            res_str = "APPROVED" if approved else "REJECTED"
            color = "green" if approved else "red"
            console.print(f"[bold {color}]✔ Telegram approval result: {res_str}[/bold {color}]")
            return approved
        except Exception as e:
            console.print(f"[bold red]Telegram approval mechanism error:[/bold red] {e}")
            return False
        finally:
            self._pending_approvals.pop(req_id, None)

    def synthesize_voice(self, text: str, voice_name: Optional[str] = None) -> Optional[bytes]:
        """
        Synthesizes high-fidelity spoken audio using Microsoft Edge Neural TTS.
        Falls back to gTTS if Edge-TTS is temporarily unreachable.
        """
        import asyncio, tempfile, re

        clean = re.sub(r'```[\s\S]*?```', '', text)
        clean = re.sub(r'`[^`]*`', '', clean)
        clean = re.sub(r'\[([^\]]+)\]\([^\)]+\)', r'\1', clean)
        clean = re.sub(r'[*_#~>]', '', clean)
        clean = " ".join([l.strip() for l in clean.splitlines() if l.strip()])

        sentences = re.split(r'(?<=[.!?])\s+', clean)
        spoken = ""
        for s in sentences:
            if len(spoken) + len(s) < 280:
                spoken = f"{spoken} {s}".strip()
            else:
                break
        if not spoken:
            spoken = clean[:250].strip()
        if not spoken:
            spoken = "İşlem başarıyla tamamlandı."

        target_voice = voice_name or getattr(self, "tts_voice", "tr-TR-AhmetNeural")

        with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as f:
            tmp_path = f.name
        try:
            import edge_tts
            comm = edge_tts.Communicate(spoken, target_voice)
            asyncio.run(comm.save(tmp_path))
            if os.path.exists(tmp_path) and os.path.getsize(tmp_path) > 0:
                with open(tmp_path, "rb") as af:
                    return af.read()
        except Exception as e:
            console.print(f"[dim yellow]Edge-TTS fallback notice: {e}[/dim yellow]")
        finally:
            if os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except Exception:
                    pass

        try:
            from gtts import gTTS
            import io
            bio = io.BytesIO()
            gTTS(text=spoken, lang="tr").write_to_fp(bio)
            return bio.getvalue()
        except Exception:
            return None

    def _handle_prompt(self, chat_id: int, prompt: str, is_voice_prompt: bool = False):
        if hasattr(self.agent, "turn_lock"):
            if not self.agent.turn_lock.acquire(blocking=False):
                self.client.send_message(chat_id, "⏳ *Agent Busy*: Another task is currently running in the local terminal. Please wait...")
                return

        # Thread-safely clear and interrupt active terminal prompt session to prevent screen collision
        try:
            from prompt_toolkit.application.current import get_app
            app = get_app()
            if app and app.is_running:
                if app.current_buffer and app.current_buffer.text:
                    self.agent._interrupted_input = app.current_buffer.text
                if hasattr(app, "loop") and app.loop:
                    app.loop.call_soon_threadsafe(lambda: app.exit(result="__REMOTE_ACTIVE__"))
                else:
                    app.exit(result="__REMOTE_ACTIVE__")
                # Small pause to allow prompt_toolkit to clear lines and cursor
                time.sleep(0.08)
        except Exception:
            pass

        handler = UIStreamHandler(verbose_thought=getattr(self.agent, "verbose_thought", False))
        try:
            console.print(f"\n[bold cyan]📱 Telegram Prompt:[/bold cyan] {prompt}")
            self.client.send_chat_action(chat_id, "typing")

            def on_content(delta: str):
                handler.on_content(delta)

            def on_reasoning(delta: str):
                handler.on_reasoning(delta)

            def on_route(model_id: str, reason: str):
                handler.on_route_selected(model_id, reason)

            def on_thinking():
                handler.start_thinking()

            def on_tool(name: str, args: dict):
                handler.on_tool_start(name, args)
                icon_map = {
                    "read_file": "📖",
                    "write_file": "📝",
                    "edit_file": "🔨",
                    "run_command": "⚡",
                    "list_dir": "📂",
                    "search_files": "🔎",
                    "search_web": "🌐",
                    "fetch_url": "🔗",
                    "invoke_subagent": "🤖"
                }
                icon = icon_map.get(name, "⚙️")
                raw_target = str(args.get("path") or args.get("command") or args.get("query") or args.get("pattern") or args.get("url") or "")
                if name == "invoke_subagent":
                    role = args.get("role", "Worker")
                    task_str = args.get("task", "")[:35]
                    target = f"[{role}] {task_str}..."
                elif name == "run_command":
                    target = raw_target[:55] + ("..." if len(raw_target) > 55 else "")
                elif raw_target:
                    target = os.path.basename(raw_target) or raw_target[:45]
                else:
                    target = name

                self.client.send_chat_action(chat_id, "typing")
                self.client.send_message(chat_id, f"{icon} *{name}*: `{target}`")

            def on_tool_delta(name: str, delta: str, full_args: str):
                handler.on_tool_delta(name, delta, full_args)

            def on_tool_finish(name: str, result: str):
                handler.on_tool_finish(name, result)
                res_str = str(result).strip()
                if name == "run_command":
                    first_line = res_str.splitlines()[0] if res_str else "Done"
                    is_err = "error" in first_line.lower() or "failed" in first_line.lower()
                    status_icon = "⚠️" if is_err else "✔"
                    self.client.send_message(chat_id, f"{status_icon} *Output*: `{first_line[:80]}`")
                elif name in ["write_file", "edit_file"]:
                    self.client.send_message(chat_id, f"✔ *Kaydedildi*")
                elif name == "invoke_subagent":
                    self.client.send_message(chat_id, f"✔ *Sub-Agent Raporu Teslim Edildi*")

            def on_attached(files: List[str]):
                handler.on_attached_files(files)
                f_list = ", ".join([os.path.basename(f) for f in files])
                self.client.send_message(chat_id, f"📎 *Attached Context*: `{f_list}`")

            def on_confirm(t_name: str, t_args: dict, t_reason: str, t_risk: str = "HIGH") -> bool:
                return self.request_approval(chat_id, t_name, t_args, t_reason, risk_level=t_risk)

            try:
                self.agent.is_busy = True
                answer, model_used, dur, tokens = self.agent.run_turn(
                    user_input=prompt,
                    on_content=on_content,
                    on_reasoning=on_reasoning,
                    on_tool_start=on_tool,
                    on_tool_finish=on_tool_finish,
                    on_tool_delta=on_tool_delta,
                    on_route_selected=on_route,
                    on_thinking_start=on_thinking,
                    on_attached_files=on_attached,
                    confirmation_handler=on_confirm
                )
                handler.finish_turn()

                if not answer.strip():
                    answer = "*(Done with tool actions)*"

                # Append git diff change summary if repository was modified
                git_summary = self.get_git_change_summary()
                if git_summary:
                    answer += f"\n\n{git_summary}"

                # Append performance & model footer
                perf_footer = f"\n\n_⚡ {dur:.1f}s • {tokens} tok • {model_used}_"
                answer += perf_footer

                self.client.send_message(chat_id, answer)

                # Send high-fidelity spoken neural voice reply
                should_voice = is_voice_prompt or getattr(self, "voice_reply_mode", "auto") == "always"
                if should_voice and getattr(self, "voice_reply_mode", "auto") != "off":
                    self.client.send_chat_action(chat_id, "record_voice")
                    voice_bytes = self.synthesize_voice(answer)
                    if voice_bytes:
                        self.client.send_voice(chat_id, voice_bytes, caption="🎙️ AGX Sesli Yanıtı")

            except Exception as e:
                handler.finish_turn()
                console.print(f"[bold red]Error in remote turn:[/bold red] {e}\n")
                self.client.send_message(chat_id, f"❌ *Turn Error*: `{e}`")
            finally:
                self.agent.is_busy = False

        finally:
            if hasattr(self.agent, "turn_lock"):
                self.agent.turn_lock.release()

def start_remote_bridge(agent: Any) -> Optional[TelegramRemoteBridge]:
    """Starts the on-demand Telegram Remote Bridge in background concurrent mode."""
    bot_token, allowed_chat_ids = load_telegram_config()
    if not bot_token:
        console.print("[bold red]Telegram Bot Token not configured.[/bold red]")
        console.print("[dim]Save token and chat_id in ~/.agx/telegram.json or set TELEGRAM_BOT_TOKEN environment variable.[/dim]\n")
        return None
    if not allowed_chat_ids:
        console.print("[bold red]No allowed Telegram chat IDs configured.[/bold red]")
        console.print("[dim]Set allowed_chat_ids in ~/.agx/telegram.json or TELEGRAM_CHAT_ID.[/dim]\n")
        return None

    bridge = TelegramRemoteBridge(agent=agent, bot_token=bot_token, allowed_chat_ids=allowed_chat_ids)
    agent.remote_bridge = bridge
    success = bridge.start_background()
    return bridge if success else None

def toggle_remote_bridge(agent: Any, arg: str = ""):
    """Toggles or checks status of the background Telegram Remote Bridge."""
    subcmd = arg.strip().lower()
    bridge = getattr(agent, "remote_bridge", None)

    if subcmd in ["stop", "off", "detach", "close"]:
        if bridge and bridge.is_active():
            bridge.stop()
        else:
            console.print("[dim]Telegram Remote Bridge is not currently running.[/dim]\n")
    elif subcmd in ["status", "info"]:
        if bridge and bridge.is_active():
            console.print("[bold green]● Telegram Remote Bridge is ACTIVE (Background Concurrent Mode)[/bold green]\n")
        else:
            console.print("[dim]● Telegram Remote Bridge is STANDBY (Off). Use '/remote on' to activate.[/dim]\n")
    else:
        # Start or report active
        if bridge and bridge.is_active():
            console.print("[yellow]Telegram Remote Bridge is already running in background.[/yellow]")
            console.print("[dim]Type '/remote stop' to turn off.[/dim]\n")
        else:
            start_remote_bridge(agent)

def run_remote_bridge(agent: Any):
    """Backwards compatibility entrypoint: starts bridge in background."""
    start_remote_bridge(agent)
