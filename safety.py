"""
safety.py - Human-in-the-Loop (HITL) Safety Guard for AGX.

Intercepts destructive or high-risk actions (e.g., recursive deletion, hard git resets,
process kills, secret/critical file overwrites) and prompts for explicit user approval
either via the local terminal console or via Telegram Inline Keyboards.
"""

import os
import re
import fnmatch
from pathlib import Path
from typing import Tuple, Dict, Any, Optional, Callable
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.box import ROUNDED

console = Console(legacy_windows=False)

# Destructive shell / PowerShell command patterns
DESTRUCTIVE_COMMAND_PATTERNS = [
    # Recursive or force file/dir deletions
    (r"\brm\s+-[a-zA-Z]*[rf][a-zA-Z]*\s+", "Yıkıcı dosya/dizin silme (rm -rf)"),
    (r"\bdel\s+[/a-zA-Z]*[fs][a-zA-Z]*\s+", "Yıkıcı dosya silme (del /f /s)"),
    (r"\b(Remove-Item|rmdir|rd)\s+.*(-Recurse|-r|/s)\b", "Özyinelemeli dizin silme (Remove-Item / rmdir /s)"),
    (r"\b(shred|wipe|srm)\s+", "Kalıcı dosya imha komutu"),
    
    # Destructive Git operations (data loss risk)
    (r"\bgit\s+reset\s+--hard\b", "Git tüm yerel değişiklikleri ve commitleri sıfırlar (git reset --hard)"),
    (r"\bgit\s+clean\s+-[a-zA-Z]*f", "Git izlenmeyen tüm dosyaları geri alınamaz şekilde siler (git clean -f)"),
    (r"\bgit\s+checkout\s+--\s+\.", "Git çalışma alanındaki tüm yerel değişiklikleri iptal eder"),
    (r"\bgit\s+restore\s+\.", "Git tüm dosyaları son commite geri döndürür (yerel emek kaybolur)"),
    (r"\bgit\s+branch\s+-[a-zA-Z]*D\b", "Git dalını zorla siler (git branch -D)"),
    (r"\bgit\s+push\s+.*--force\b", "Git uzak repoya zorla yazma (force push - geçmiş ezme riski)"),
    
    # Process / System termination
    (r"\b(taskkill|Stop-Process)\s+.*(/f|-Force)\b", "Sistem sürecini zorla sonlandırma (taskkill /f)"),
    (r"\bkill\s+-9\s+", "Süreç zorla sonlandırma (kill -9)"),
    (r"\b(shutdown|reboot|Restart-Computer|Stop-Computer)\b", "Sistem yeniden başlatma veya kapatma komutu"),
    
    # Disk / Database destruction
    (r"\bformat\s+[a-zA-Z]:", "Sürücü biçimlendirme komutu"),
    (r"\b(DROP\s+DATABASE|DROP\s+TABLE|TRUNCATE\s+TABLE)\b", "Veritabanı tablosu veya şema silme komutu"),
    (r"\bdd\s+if=.*of=", "Disk/Blok doğrudan yazma komutu (dd)"),
]

COMPILED_DESTRUCTIVE_COMMANDS = [
    (re.compile(p, re.IGNORECASE), reason) for p, reason in DESTRUCTIVE_COMMAND_PATTERNS
]

# Sensitive or critical files/globs that should require approval on overwrite/edit
CRITICAL_PATH_GLOBS = [
    ".env*",
    "*.key",
    "*.pem",
    "*.p12",
    "*.crt",
    "*.secret",
    "credentials.json",
    "keys.json",
    "telegram.json",
    "id_rsa*",
    "id_ed25519*",
    "package.json",
    "setup.py",
    "pyproject.toml",
    "Cargo.toml",
    "go.mod",
]

APPROVAL_MODES = {
    "smart": "🟡 Akıllı Güvenlik (Varsayılan: Yalnızca yıkıcı komut ve kritik dosya üzerine yazmalarda sorar)",
    "auto": "🟢 Otomatik Onay (YOLO Modu: Onay sorulmaz, tam otonom çalışır)",
    "strict": "🔴 Sıkı Denetim (Tüm dosya düzenleme ve komut yürütmelerinde onay sorar)"
}

def should_require_approval(
    name: str,
    args: Dict[str, Any],
    approval_mode: str = "smart",
    workspace: str = "."
) -> Tuple[bool, str, str]:
    """
    Determines whether a tool execution requires human approval based on the active approval_mode.
    approval_mode:
      - 'auto' / 'yolo' / 'accept-all': Never requires approval (returns False, 'LOW', '').
      - 'smart' (default): Intercepts destructive commands and critical file overwrites.
      - 'strict': Prompts for all file modifications and commands.
    Returns: (requires_approval: bool, risk_level: str, reason: str)
    """
    mode = (approval_mode or "smart").lower().strip()
    if mode in ["auto", "yolo", "accept-all", "all"]:
        return False, "LOW", ""

    if mode == "strict":
        if name in ["write_file", "edit_file", "run_command"]:
            target = args.get("path") or args.get("command") or name
            return True, "HIGH", f"Sıkı denetim modu: '{name}' eylemi onay gerektiriyor ({target})"
        return False, "LOW", ""

    # Default 'smart' mode: evaluate destructive/critical actions
    return is_critical_action(name, args, workspace=workspace)

def is_critical_action(
    name: str,
    args: Dict[str, Any],
    workspace: str = "."
) -> Tuple[bool, str, str]:
    """
    Evaluates whether an action requires explicit human confirmation.
    Returns: (is_critical: bool, risk_level: str, reason: str)
    risk_level can be 'CRITICAL', 'HIGH', or 'LOW'.
    """
    if name == "run_command":
        cmd = args.get("command", "").strip()
        for pattern, reason in COMPILED_DESTRUCTIVE_COMMANDS:
            if pattern.search(cmd):
                return True, "CRITICAL", reason

    elif name == "write_file":
        raw_path = args.get("path", "").strip()
        overwrite = args.get("overwrite", True)
        if raw_path:
            p = Path(raw_path)
            if not p.is_absolute():
                p = Path(workspace) / p
            
            # Check if writing outside workspace
            try:
                p_resolved = p.resolve()
                ws_resolved = Path(workspace).resolve()
                if not str(p_resolved).startswith(str(ws_resolved)):
                    return True, "HIGH", f"Çalışma alanı dışına dosya yazma girişimi: {p_resolved}"
            except Exception:
                pass

            # Check sensitive file globs
            file_name = p.name
            for glob_pat in CRITICAL_PATH_GLOBS:
                if fnmatch.fnmatch(file_name.lower(), glob_pat.lower()):
                    if p.exists():
                        return True, "HIGH", f"Kritik konfigürasyon/gizli dosya üzerine yazma: {file_name}"

            # Check existing file overwrite
            if p.exists() and p.is_file() and overwrite:
                try:
                    file_size = p.stat().st_size
                    new_content = args.get("content", "")
                    # If existing file has substantial content (>200 bytes) and content differs
                    if file_size > 200:
                        old_content = p.read_text(encoding="utf-8", errors="replace")
                        if old_content.strip() != new_content.strip():
                            return True, "HIGH", f"Mevcut dosyanın üzerine yazılıyor ({file_size} bayt): {file_name}"
                except Exception:
                    pass

    elif name == "edit_file":
        raw_path = args.get("path", "").strip()
        if raw_path:
            p = Path(raw_path)
            file_name = p.name
            for glob_pat in CRITICAL_PATH_GLOBS:
                if fnmatch.fnmatch(file_name.lower(), glob_pat.lower()):
                    return True, "HIGH", f"Kritik güvenlik/yapılandırma dosyasında değişiklik: {file_name}"

    return False, "LOW", ""

def ask_confirmation_terminal(name: str, args: Dict[str, Any], reason: str, risk_level: str = "HIGH") -> bool:
    """
    Renders an interactive confirmation prompt on the local terminal console.
    Returns True if confirmed by the user, False otherwise.
    """
    color = "bold red" if risk_level == "CRITICAL" else "bold yellow"
    target_str = str(args.get("command") or args.get("path") or name)

    content = (
        f"[{color}]⚠️  GÜVENLİK UYARISI: KRİTİK EYLEM TESPİT EDİLDİ[/{color}]\n\n"
        f"[bold white]Araç:[/] [cyan]{name}[/cyan]\n"
        f"[bold white]Risk Seviyesi:[/] [{color}]{risk_level}[/{color}]\n"
        f"[bold white]Neden:[/] {reason}\n"
        f"[bold white]Hedef:[/] [bold]{target_str}[/bold]"
    )

    panel = Panel(
        content,
        title="[bold red]🛡️ AGX Human-in-the-Loop Onayı[/bold red]",
        border_style="red" if risk_level == "CRITICAL" else "yellow",
        box=ROUNDED
    )
    console.print()
    console.print(panel)

    try:
        prompt_text = f"\n[bold yellow]Bu eylemin çalıştırılmasına onay veriyor musunuz? [e/H] (veya y/N):[/bold yellow] "
        console.print(prompt_text, end="")
        choice = input().strip().lower()
        if choice in ["e", "evet", "y", "yes"]:
            console.print("[bold green]✔ Eylem kullanıcı tarafından ONAYLANDI.[/bold green]\n")
            return True
        else:
            console.print("[bold red]✖ Eylem kullanıcı tarafından REDDİLDİ. İşlem iptal edildi.[/bold red]\n")
            return False
    except (KeyboardInterrupt, EOFError):
        console.print("\n[bold red]✖ İptal edildi.[/bold red]\n")
        return False

def print_approval_modes(current_mode: str = "smart"):
    """Displays an informative table of available approval and permission modes."""
    table = Table(title="[bold cyan]🛡️ AGX Onay ve İzin Modları (Approval Modes)[/bold cyan]", box=ROUNDED, border_style="cyan")
    table.add_column("Mod Adı", style="bold yellow", width=14)
    table.add_column("Durum", width=12, justify="center")
    table.add_column("Açıklama", style="white")

    norm_current = (current_mode or "smart").lower().strip()
    modes = [
        ("smart", "Akıllı (Varsayılan)", "Yalnızca yıkıcı komutlarda (rm -rf, git reset) ve kritik dosya üzerine yazmalarda onay sorar."),
        ("auto", "Tam Otonom (YOLO)", "Hiçbir eylemde onay sorulmaz; tüm dosya düzenlemeleri ve terminal komutları anında yürütülür."),
        ("strict", "Sıkı Denetim", "Tüm dosya oluşturma/düzenleme ve terminal komutları öncesinde açık onay talep eder.")
    ]

    for m_id, m_label, desc in modes:
        is_active = (norm_current == m_id or (norm_current in ["yolo", "accept-all"] and m_id == "auto"))
        status = "[bold green]● AKTİF[/bold green]" if is_active else "[dim]Pasif[/dim]"
        table.add_row(f"{m_id}", status, desc)

    console.print(table)
    console.print("[dim]Kullanım: /approval [auto|smart|strict] veya kısayollar: /yolo (tam otonom), /safe (akıllı)[/dim]\n")
