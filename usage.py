import os
import json
import time
from datetime import datetime
from pathlib import Path
from typing import Dict, Any, Optional
from rich.console import Console
from rich.table import Table
from rich.text import Text
from rich.box import ROUNDED

USAGE_FILE = Path.home() / ".agx" / "usage.json"
console = Console()

class UsageTracker:
    def __init__(self):
        self.file_path = USAGE_FILE
        self.data = self._load()

    def _today_str(self) -> str:
        return datetime.now().strftime("%Y-%m-%d")

    def _load(self) -> Dict[str, Any]:
        if self.file_path.exists():
            try:
                with open(self.file_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    if data.get("date") == self._today_str():
                        return data
            except Exception:
                pass
        
        return {
            "date": self._today_str(),
            "total_requests": 0,
            "total_tokens": 0,
            "providers": {
                "nvidia": {"requests": 0, "tokens": 0},
                "groq": {"requests": 0, "tokens": 0}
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
        self._save()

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
        grl = self.data.get("groq_rate_limits", {})
        rem_tok = grl.get("remaining_tokens", 8000)
        lim_tok = grl.get("limit_tokens", 8000)
        rem_req = grl.get("remaining_requests", 1000)
        lim_req = grl.get("limit_requests", 1000)
        rst_tok = grl.get("reset_tokens", "1m")
        rst_req = grl.get("reset_requests", "24h")

        tok_percent = (rem_tok / lim_tok * 100) if lim_tok > 0 else 100
        req_percent = (rem_req / lim_req * 100) if lim_req > 0 else 100

        # Safe ASCII progress bar via Rich Text (No Markup parsing errors)
        bar_len = 20
        tok_filled = max(0, min(bar_len, int(tok_percent / 100 * bar_len)))
        req_filled = max(0, min(bar_len, int(req_percent / 100 * bar_len)))

        tok_style = "green" if tok_percent > 30 else "red"
        req_style = "green" if req_percent > 30 else "red"

        tok_bar = Text(f"[{'=' * tok_filled}{'-' * (bar_len - tok_filled)}]", style=tok_style)
        req_bar = Text(f"[{'=' * req_filled}{'-' * (bar_len - req_filled)}]", style=req_style)

        table = Table(title="[bold cyan]Groq Cloud Live Quota & Rate Limits[/bold cyan]", box=ROUNDED, border_style="cyan")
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

        act_table = Table(title=f"[bold green]Today's Activity ({self.data['date']})[/bold green]", box=ROUNDED, border_style="green")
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

TRACKER = UsageTracker()
