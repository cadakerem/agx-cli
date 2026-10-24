import os
import sys
import json
import time
from datetime import datetime
from pathlib import Path
from typing import Dict, Any, Optional
from rich.console import Console
from rich.table import Table
from rich.text import Text
from rich.box import ROUNDED

if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')
if hasattr(sys.stderr, 'reconfigure'):
    sys.stderr.reconfigure(encoding='utf-8')

USAGE_FILE = Path.home() / ".agx" / "usage.json"
console = Console(legacy_windows=False)

class UsageTracker:
    def __init__(self):
        self.file_path = USAGE_FILE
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
                "groq": {"requests": 0, "tokens": 0}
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

    def _save(self):
        try:
            self.file_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.file_path, "w", encoding="utf-8") as f:
                json.dump(self.data, f, indent=2)
        except Exception:
            pass

    def record_usage(self, provider: str, tokens: int):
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

        self._save()

    def record_turn_metrics(self, model_id: str, provider: str, prompt_tokens: int, completion_tokens: int, ttft_ms: float, tok_per_sec: float, duration_sec: float):
        self.record_usage(provider, prompt_tokens + completion_tokens)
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
            self._save()
        except Exception:
            pass

    def render_usage_panel(self):
        # 1. Nvidia NIM Panel
        nvc = self.data.get("nvidia_credits", {})
        rem_c = nvc.get("remaining_credits", 1000)
        lim_c = nvc.get("initial_credits", 1000)
        used_c = nvc.get("used_credits", 0)
        c_percent = (rem_c / lim_c * 100) if lim_c > 0 else 100

        bar_len = 20
        c_filled = max(0, min(bar_len, int(c_percent / 100 * bar_len)))
        c_style = "green" if c_percent > 30 else "red"
        c_bar = Text(f"[{'=' * c_filled}{'-' * (bar_len - c_filled)}]", style=c_style)

        nv_table = Table(title="[bold green]Nvidia NIM Cloud Quota & Evaluation Credits[/bold green]", box=ROUNDED, border_style="green")
        nv_table.add_column("Resource", style="bold white")
        nv_table.add_column("Remaining / Total", justify="right")
        nv_table.add_column("Capacity", width=25)
        nv_table.add_column("Policy / Tier", style="dim", justify="right")

        nv_table.add_row(
            "Evaluation Credits",
            f"{rem_c:,} / {lim_c:,}",
            c_bar,
            "Free Developer Tier (1,000 Credits)"
        )
        nv_table.add_row(
            "Requests Used",
            f"{used_c:,} calls",
            Text("[Nvidia API Key Account]", style="dim"),
            "1 Credit per API call"
        )
        console.print(nv_table)

        # 2. Groq Cloud Panel
        grl = self.data.get("groq_rate_limits", {})
        rem_tok = grl.get("remaining_tokens", 8000)
        lim_tok = grl.get("limit_tokens", 8000)
        rem_req = grl.get("remaining_requests", 1000)
        lim_req = grl.get("limit_requests", 1000)
        rst_tok = grl.get("reset_tokens", "1m")
        rst_req = grl.get("reset_requests", "24h")

        tok_percent = (rem_tok / lim_tok * 100) if lim_tok > 0 else 100
        req_percent = (rem_req / lim_req * 100) if lim_req > 0 else 100

        tok_filled = max(0, min(bar_len, int(tok_percent / 100 * bar_len)))
        req_filled = max(0, min(bar_len, int(req_percent / 100 * bar_len)))

        tok_style = "green" if tok_percent > 30 else "red"
        req_style = "green" if req_percent > 30 else "red"

        tok_bar = Text(f"[{'=' * tok_filled}{'-' * (bar_len - tok_filled)}]", style=tok_style)
        req_bar = Text(f"[{'=' * req_filled}{'-' * (bar_len - req_filled)}]", style=req_style)

        table = Table(title="[bold cyan]Groq Cloud Live Quota & Rate Limits (HTTP Headers)[/bold cyan]", box=ROUNDED, border_style="cyan")
        table.add_column("Resource", style="bold white")
        table.add_column("Remaining / Limit", justify="right")
        table.add_column("Capacity", width=25)
        table.add_column("Reset Window", style="dim", justify="right")

        table.add_row(
            "Tokens / Minute",
            f"{rem_tok:,} / {lim_tok:,}",
            tok_bar,
            f"in {rst_tok}"
        )
        table.add_row(
            "Requests / Day",
            f"{rem_req:,} / {lim_req:,}",
            req_bar,
            f"in {rst_req}"
        )
        console.print(table)

        # 3. Today's Activity Panel
        act_table = Table(title=f"[bold yellow]Today's Activity ({self.data['date']})[/bold yellow]", box=ROUNDED, border_style="yellow")
        act_table.add_column("Provider", style="bold magenta")
        act_table.add_column("Requests Today", justify="right")
        act_table.add_column("Tokens Processed", justify="right")

        for prov, stats in self.data.get("providers", {}).items():
            act_table.add_row(
                prov.upper(),
                f"{stats.get('requests', 0):,}",
                f"{stats.get('tokens', 0):,}"
            )
        act_table.add_row(
            Text("TOTAL", style="bold white"),
            Text(f"{self.data['total_requests']:,}", style="bold"),
            Text(f"{self.data['total_tokens']:,}", style="bold")
        )
        console.print(act_table)

        # 4. Session Latency & Throughput Panel
        sm = self.session_metrics
        turns = sm["turns"]
        if turns > 0:
            avg_ttft = sum(sm["ttft_samples"]) / len(sm["ttft_samples"])
            avg_speed = sum(sm["speed_samples"]) / len(sm["speed_samples"])
            last = sm["last_turn"]

            perf_table = Table(title="[bold blue]● Session Latency & Throughput (Live Performance)[/bold blue]", box=ROUNDED, border_style="blue")
            perf_table.add_column("Metric", style="bold white")
            perf_table.add_column("Value", style="bold cyan")
            perf_table.add_column("Detail / Context", style="dim")

            perf_table.add_row("Session Turns", str(turns), f"Prompt: {sm['prompt_tokens']:,} tok • Gen: {sm['completion_tokens']:,} tok")
            perf_table.add_row("Avg TTFT (Time to First Token)", f"{avg_ttft:.1f} ms", "Latency before first streamed token")
            perf_table.add_row("Avg Generation Speed", f"{avg_speed:.1f} tok/s", "Real-time token generation rate")
            if last:
                last_m_name = last["model_id"].split("/")[-1]
                perf_table.add_row("Latest Turn Performance", f"{last['tok_per_sec']:.1f} tok/s", f"{last_m_name} ({last['provider']}) • {last['ttft_ms']:.0f}ms TTFT • {last['tokens']:,} tok in {last['duration_sec']}s")

            console.print(perf_table)

TRACKER = UsageTracker()
