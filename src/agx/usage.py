import os
import sys
import json
import time
import shutil
import threading
from datetime import datetime
from pathlib import Path
from typing import Dict, Any, Optional, Tuple, List
from rich.console import Console
from rich.table import Table
from rich.text import Text
from rich.panel import Panel
from rich.box import ROUNDED

if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')
if hasattr(sys.stderr, 'reconfigure'):
    sys.stderr.reconfigure(encoding='utf-8')

if sys.platform == "win32":
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.GetStdHandle(-11)
        mode = ctypes.c_ulong()
        if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            kernel32.SetConsoleMode(handle, mode.value | 0x0004)
    except Exception:
        pass

def get_configured_keys() -> Dict[str, Any]:
    try:
        import agx.config as config
        return getattr(config, "KEYS", {})
    except Exception:
        return {}

USAGE_FILE = Path.home() / ".agx" / "usage.json"
console = Console(legacy_windows=False)

class UsageTracker:
    def __init__(self):
        self.file_path = USAGE_FILE
        self._lock = threading.Lock()
        self.data = self._load()
        self.session_metrics: Dict[str, Any] = {
            "turns": 0,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "ttft_samples": [],
            "speed_samples": [],
            "last_turn": None
        }

    def _today_str(self) -> str:
        return datetime.now().strftime("%Y-%m-%d")

    def _load(self) -> Dict[str, Any]:
        default_data = {
            "date": self._today_str(),
            "total_requests": 0,
            "total_tokens": 0,
            "providers": {
                "nvidia": {"requests": 0, "tokens": 0},
                "groq": {"requests": 0, "tokens": 0},
                "gemini": {"requests": 0, "tokens": 0},
                "openrouter": {"requests": 0, "tokens": 0}
            },
            "nvidia_credits": {
                "initial_credits": 1000,
                "used_credits": 0,
                "remaining_credits": 1000
            },
            "groq_rate_limits": {
                "remaining_requests": 1000,
                "limit_requests": 1000,
                "remaining_tokens": 8000,
                "limit_tokens": 8000,
                "reset_requests": "24h",
                "reset_tokens": "1m",
                "last_updated": 0
            }
        }

        if self.file_path.exists():
            try:
                with open(self.file_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    
                    # Ensure nvidia_credits structure exists
                    if "nvidia_credits" not in data:
                        used = data.get("providers", {}).get("nvidia", {}).get("requests", 0)
                        data["nvidia_credits"] = {
                            "initial_credits": 1000,
                            "used_credits": used,
                            "remaining_credits": max(0, 1000 - used)
                        }

                    # If today, keep daily stats; if new day, reset daily request counters but keep total nvidia used credits
                    if data.get("date") == self._today_str():
                        return data
                    else:
                        used_nvidia = data.get("nvidia_credits", {}).get("used_credits", 0)
                        default_data["nvidia_credits"] = {
                            "initial_credits": 1000,
                            "used_credits": used_nvidia,
                            "remaining_credits": max(0, 1000 - used_nvidia)
                        }
                        return default_data
            except Exception:
                pass

        return default_data

    def _save_unlocked(self):
        try:
            self.file_path.parent.mkdir(parents=True, exist_ok=True)
            tmp_path = self.file_path.with_name(f".{self.file_path.name}.{os.getpid()}.tmp")
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(self.data, f, indent=2)
            os.replace(tmp_path, self.file_path)
        except Exception:
            pass

    def _save(self):
        with self._lock:
            self._save_unlocked()

    def record_usage(self, provider: str, tokens: int):
        with self._lock:
            self.data["total_requests"] += 1
            self.data["total_tokens"] += tokens
            if provider not in self.data["providers"]:
                self.data["providers"][provider] = {"requests": 0, "tokens": 0}
            self.data["providers"][provider]["requests"] += 1
            self.data["providers"][provider]["tokens"] += tokens

            if provider == "nvidia":
                if "nvidia_credits" not in self.data:
                    self.data["nvidia_credits"] = {
                        "initial_credits": 1000,
                        "used_credits": 0,
                        "remaining_credits": 1000
                    }
                self.data["nvidia_credits"]["used_credits"] += 1
                init_c = self.data["nvidia_credits"].get("initial_credits", 1000)
                self.data["nvidia_credits"]["remaining_credits"] = max(0, init_c - self.data["nvidia_credits"]["used_credits"])

            self._save_unlocked()

    def record_turn_metrics(self, model_id: str, provider: str, prompt_tokens: int, completion_tokens: int, ttft_ms: float, tok_per_sec: float, duration_sec: float):
        self.record_usage(provider, prompt_tokens + completion_tokens)
        with self._lock:
            self.session_metrics["turns"] += 1
            self.session_metrics["prompt_tokens"] += prompt_tokens
            self.session_metrics["completion_tokens"] += completion_tokens
            self.session_metrics["ttft_samples"].append(ttft_ms)
            self.session_metrics["speed_samples"].append(tok_per_sec)
            self.session_metrics["last_turn"] = {
                "model_id": model_id,
                "provider": provider,
                "ttft_ms": round(ttft_ms, 1),
                "tok_per_sec": round(tok_per_sec, 1),
                "duration_sec": round(duration_sec, 2),
                "tokens": prompt_tokens + completion_tokens
            }

    def update_groq_headers(self, headers: Dict[str, str]):
        try:
            with self._lock:
                rem_req = headers.get("x-ratelimit-remaining-requests")
                lim_req = headers.get("x-ratelimit-limit-requests")
                rem_tok = headers.get("x-ratelimit-remaining-tokens")
                lim_tok = headers.get("x-ratelimit-limit-tokens")
                rst_req = headers.get("x-ratelimit-reset-requests")
                rst_tok = headers.get("x-ratelimit-reset-tokens")

                if rem_req is not None:
                    self.data["groq_rate_limits"]["remaining_requests"] = int(rem_req)
                if lim_req is not None:
                    self.data["groq_rate_limits"]["limit_requests"] = int(lim_req)
                if rem_tok is not None:
                    self.data["groq_rate_limits"]["remaining_tokens"] = int(rem_tok)
                if lim_tok is not None:
                    self.data["groq_rate_limits"]["limit_tokens"] = int(lim_tok)
                if rst_req is not None:
                    self.data["groq_rate_limits"]["reset_requests"] = str(rst_req)
                if rst_tok is not None:
                    self.data["groq_rate_limits"]["reset_tokens"] = str(rst_tok)
                self.data["groq_rate_limits"]["last_updated"] = time.time()
                self._save_unlocked()
        except Exception:
            pass

    def get_provider_quota(self, provider: str) -> Tuple[int, int, float]:
        """Returns (remaining, limit, percentage) for daily quota providers ('gemini', 'openrouter')."""
        limits = {"gemini": 1500, "openrouter": 200}
        limit = limits.get(provider, 1000)
        used = self.data.get("providers", {}).get(provider, {}).get("requests", 0)
        rem = max(0, limit - used)
        pct = (rem / limit * 100.0) if limit > 0 else 100.0
        return rem, limit, pct

    def _format_quota_block(self, label: str, percent: float, refresh_text: str, bar_len: int = 44) -> List[str]:
        percent = max(0.0, min(100.0, float(percent)))
        filled_len = int(round((percent / 100.0) * bar_len))
        empty_len = bar_len - filled_len

        # Antigravity/Claude palette: green for healthy, yellow for mid, red for depleted
        if percent >= 50.0:
            color = "green"
        elif percent >= 20.0:
            color = "yellow"
        else:
            color = "red"

        filled_str = "█" * filled_len
        empty_str = "░" * empty_len

        return [
            f"  {label}",
            f"    [[{color}]{filled_str}[/{color}][dim]{empty_str}[/dim]] [{color}]{percent:.2f}%[/{color}]",
            f"    [dim]{refresh_text}[/dim]"
        ]

    def _render_quota_bar(self, label: str, percent: float, refresh_text: str, bar_len: int = 50):
        lines = self._format_quota_block(label, percent, refresh_text, bar_len)
        console.print("\n".join(lines) + "\n")

    def render_usage_panel(self):
        cols = shutil.get_terminal_size().columns
        bar_len = min(44, max(20, cols - 26))
        keys = get_configured_keys()

        body: List[str] = []

        # 1. GROQ LPU (GPT-OSS & QWEN) MODELS (Shown if Groq key exists or fallback)
        if keys.get("GROQ_API_KEY") or not any(k in keys and keys[k] for k in ["NVIDIA_API_KEY", "GEMINI_API_KEY"]):
            body.append("⚡ [bold cyan]GROQ LPU CLOUD[/bold cyan] [dim](gpt-oss-120b, qwen-27b, llama-3.3-70b, whisper)[/dim]\n")

            grl = self.data.get("groq_rate_limits", {})
            rem_req = grl.get("remaining_requests", 1000)
            lim_req = grl.get("limit_requests", 1000)
            rst_req = grl.get("reset_requests", "24h")
            req_pct = (rem_req / lim_req * 100.0) if lim_req > 0 else 100.0

            rem_tok = grl.get("remaining_tokens", 8000)
            lim_tok = grl.get("limit_tokens", 8000)
            rst_tok = grl.get("reset_tokens", "1m")
            tok_pct = (rem_tok / lim_tok * 100.0) if lim_tok > 0 else 100.0

            req_refresh = f"Refreshes in {rst_req} • {rem_req:,} / {lim_req:,} requests remaining" if rem_req < lim_req else f"Refreshes in {rst_req} • Quota available"
            tok_refresh = f"Refreshes in {rst_tok} • {rem_tok:,} / {lim_tok:,} TPM" if rem_tok < lim_tok else f"Refreshes in {rst_tok} • Quota available"

            body.extend(self._format_quota_block("Daily Request Limit Remaining", req_pct, req_refresh, bar_len))
            body.append("")
            body.extend(self._format_quota_block("Tokens Per Minute (TPM) Limit Remaining", tok_pct, tok_refresh, bar_len))

        # 2. NVIDIA NIM MODELS (Shown if Nvidia key exists)
        if keys.get("NVIDIA_API_KEY"):
            if body:
                body.append("\n  " + "─" * min(bar_len + 16, cols - 16) + "\n")
            body.append("🟢 [bold green]NVIDIA NIM CLOUD[/bold green] [dim](nemotron-550b, nemotron-30b, deepseek-r1)[/dim]\n")

            nvc = self.data.get("nvidia_credits", {})
            rem_c = nvc.get("remaining_credits", 1000)
            lim_c = nvc.get("initial_credits", 1000)
            c_pct = (rem_c / lim_c * 100.0) if lim_c > 0 else 100.0

            body.extend(self._format_quota_block(
                "Evaluation Credits Remaining",
                c_pct,
                f"Refreshes with API key • {rem_c:,} / {lim_c:,} Credits (1 Credit/call)",
                bar_len
            ))
            body.append("")
            body.extend(self._format_quota_block(
                "Rate Limit (Requests Per Minute) Remaining",
                100.0,
                "Refreshes in 1m • 40 RPM Developer Tier • Quota available",
                bar_len
            ))

        # 3. GEMINI MODELS (Only shown if user has configured GEMINI_API_KEY)
        if keys.get("GEMINI_API_KEY"):
            if body:
                body.append("\n  " + "─" * min(bar_len + 16, cols - 16) + "\n")
            body.append("🔵 [bold blue]GOOGLE GEMINI CLOUD[/bold blue] [dim](gemini-3.8-flash, gemini-pro)[/dim]\n")

            gem_rem, gem_limit, gem_pct = self.get_provider_quota("gemini")

            body.extend(self._format_quota_block(
                "Daily Request Limit Remaining (RPD)",
                gem_pct,
                f"Refreshes in 24h • {gem_rem:,} / {gem_limit:,} RPD • Quota available",
                bar_len
            ))
            body.append("")
            body.extend(self._format_quota_block(
                "Rate Limit Window Remaining (RPM)",
                100.0,
                "Refreshes in 1m • 15 RPM Free Tier • Quota available",
                bar_len
            ))

        # 4. OPENROUTER (:free Community Tier)
        if keys.get("OPENROUTER_API_KEY"):
            if body:
                body.append("\n  " + "─" * min(bar_len + 16, cols - 16) + "\n")
            body.append("🌐 [bold cyan]OPENROUTER CLOUD (:free models)[/bold cyan] [dim](nemotron-550b:free, gemma-4-31b:free)[/dim]\n")

            or_rem, or_limit, or_pct = self.get_provider_quota("openrouter")

            or_refresh = f"Refreshes in 24h • {or_rem:,} / {or_limit:,} requests remaining" if or_rem < or_limit else f"Refreshes in 24h • {or_limit:,} Requests / day • Quota available"

            body.extend(self._format_quota_block(
                "Daily Free Tier Quota Remaining",
                or_pct,
                or_refresh,
                bar_len
            ))
            body.append("")
            body.extend(self._format_quota_block(
                "Rate Limit Window Remaining (RPM)",
                100.0,
                "Refreshes in 1m • 20 RPM Free Tier • Quota available",
                bar_len
            ))

        # 5. MISTRAL CODESTRAL
        if keys.get("MISTRAL_API_KEY"):
            if body:
                body.append("\n  " + "─" * min(bar_len + 16, cols - 16) + "\n")
            body.append("⚡ [bold yellow]MISTRAL CODESTRAL CLOUD[/bold yellow] [dim](codestral-latest)[/dim]\n")

            body.extend(self._format_quota_block(
                "Developer Free Tier Quota",
                100.0,
                "Refreshes in 1m • Specialized FIM Coding • Quota available",
                bar_len
            ))

        # 7. OLLAMA LOCAL
        if keys.get("OLLAMA_BASE_URL"):
            if body:
                body.append("\n  " + "─" * min(bar_len + 16, cols - 16) + "\n")
            body.append("💻 [bold magenta]OLLAMA LOCAL (OFFLINE)[/bold magenta] [dim](qwen2.5-coder:7b)[/dim]\n")

            body.extend(self._format_quota_block(
                "Hardware Resource Allocation",
                100.0,
                "100% Offline Local Inference • Zero Rate Limits",
                bar_len
            ))

        # 8. CLAUDE AND OPENAI MODELS (Only shown if user has configured ANTHROPIC_API_KEY or OPENAI_API_KEY)
        if keys.get("ANTHROPIC_API_KEY") or keys.get("OPENAI_API_KEY"):
            if body:
                body.append("\n  " + "─" * min(bar_len + 16, cols - 16) + "\n")
            body.append("🟣 [bold magenta]CLAUDE & OPENAI CLOUD[/bold magenta] [dim](claude-3.7-sonnet, gpt-4o)[/dim]\n")

            body.extend(self._format_quota_block(
                "Daily Request Limit Remaining",
                100.0,
                "Refreshes in 24h • Quota available",
                bar_len
            ))
            body.append("")
            body.extend(self._format_quota_block(
                "Tokens Per Minute (TPM) Limit Remaining",
                100.0,
                "Refreshes in 1m • Quota available",
                bar_len
            ))

        panel = Panel(
            "\n".join(body),
            title="[bold cyan]📊 AGX Cloud Quota & Rate Limits[/bold cyan]",
            subtitle="[dim]Tip: Switch with '/model' • Manage with '/keys'[/dim]",
            box=ROUNDED,
            border_style="cyan",
            expand=False,
            padding=(1, 2)
        )
        console.print()
        console.print(panel)
        console.print()

TRACKER = UsageTracker()
