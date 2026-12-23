"""
safety.py - Human-in-the-Loop (HITL) Safety Guard for AGX.

Intercepts destructive or high-risk actions (e.g., recursive deletion, hard git resets,
process kills, secret/critical file overwrites) and prompts for explicit user approval
either via the local terminal console or via Telegram Inline Keyboards.
"""

import os
import re
import shlex
import fnmatch
from pathlib import Path
from typing import Tuple, Dict, Any, Optional, Callable
from agx.tools import normalize_path_and_check_unsafe
from rich.console import Console
from rich.markup import escape as rich_escape
from rich.panel import Panel
from rich.table import Table
from rich.box import ROUNDED
from rich.syntax import Syntax
import difflib

console = Console(legacy_windows=False)

# Destructive shell / PowerShell command patterns
DESTRUCTIVE_COMMAND_PATTERNS = [
    # Recursive or force file/dir deletions
    (r"\brm\s+-[a-zA-Z]*[rf][a-zA-Z]*\s+", "Destructive file/directory deletion (rm -rf)"),
    (r"\brm\s+.*(--recursive|--force)\b", "Destructive file/directory deletion (rm --recursive/--force)"),
    (r"\bdel\s+[/a-zA-Z]*[fs][a-zA-Z]*\s+", "Destructive file deletion (del /f /s)"),
    (r"\b(Remove-Item|rmdir|rd)\s+.*(-Recurse|-r|/s)\b", "Recursive directory deletion (Remove-Item / rmdir /s)"),
    (r"\b(shred|wipe|srm)\s+", "Permanent file shredding command"),
    (r"\bfind\s+.*(-delete|-exec)\b", "Destructive or arbitrary exec via find (-delete / -exec)"),
    
    # Destructive Git operations (data loss risk)
    (r"\bgit\s+reset\s+--hard\b", "Hard reset git working tree and commits (git reset --hard)"),
    (r"\bgit\s+clean\s+-[a-zA-Z]*f", "Permanently delete untracked git files (git clean -f)"),
    (r"\bgit\s+checkout\s+--\s+\.", "Discard all local working tree changes (git checkout -- .)"),
    (r"\bgit\s+restore\s+\.", "Restore all files to commit state (git restore .)"),
    (r"\bgit\s+branch\s+-[a-zA-Z]*D\b", "Force delete git branch (git branch -D)"),
    (r"\bgit\s+push\s+.*(-f\b|--force-with-lease|--force)\b", "Force push to remote repository (git push --force)"),
    
    # Remote code execution / secret overwrites
    (r"\b(curl|wget)\s+.*\|\s*(sh|bash|zsh|pwsh|powershell)\b", "Piping remote script directly into shell"),
    (r">\s*\.env\b", "Redirecting output into .env secret file"),
    
    # Process / System termination
    (r"\b(taskkill|Stop-Process)\s+.*(/f|-Force)\b", "Force terminate system process (taskkill /f)"),
    (r"\bkill\s+-9\s+", "Force terminate process (kill -9)"),
    (r"\b(shutdown|reboot|Restart-Computer|Stop-Computer)\b", "System shutdown or reboot command"),
    
    # Disk / Database destruction
    (r"\bformat\s+[a-zA-Z]:", "Drive format command"),
    (r"\b(DROP\s+DATABASE|DROP\s+TABLE|TRUNCATE\s+TABLE)\b", "Drop database or table command"),
    (r"\bdd\s+if=.*of=", "Raw block write command (dd)"),
]

COMPILED_DESTRUCTIVE_COMMANDS = [
    (re.compile(p, re.IGNORECASE), reason) for p, reason in DESTRUCTIVE_COMMAND_PATTERNS
]

# Secret file globs blocked from silent reads as well as writes
SECRET_READ_GLOBS = [
    ".env*",
    "*.key",
    "*.pem",
    "*.p12",
    "*.secret",
    "credentials.json",
    "keys.json",
    "telegram.json",
    "id_rsa*",
    "id_ed25519*",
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
    "hooks.json",
    "mcp_config.json",
    "settings.json",
    "config.json",
]

_SHELL_OPERATORS_RE = re.compile(r"[&|><;`$(){}\r\n*?\[\]~]")

_SAFE_LIST_FLAGS = {"-l", "-a", "-la", "-al", "-1", "--color", "/b", "/w", "-name"}

_GIT_FORBIDDEN_SUBSTRINGS = (
    "--output", "--ext-diff", "--textconv", "--git-dir",
    "--work-tree", "--exec-path", "--upload-pack",
)

_GIT_DIFF_METADATA_FLAGS = {"--stat", "--name-only", "--name-status", "--shortstat", "--numstat"}

_GIT_SAFE_FLAGS = {
    "status": {"-s", "--short", "-b", "--branch", "-sb", "-bs", "--porcelain", "-u", "--untracked-files"},
    "diff": {"--stat", "--name-only", "--name-status", "--staged", "--cached", "--no-color", "--shortstat", "--numstat", "--"},
    "log": {"--oneline", "--stat", "--name-only", "--name-status", "--no-color", "--graph", "--decorate", "--all", "-n"},
    "rev-parse": {"--short", "--abbrev-ref", "--is-inside-work-tree", "--show-toplevel"},
    "branch": {"--list", "-a", "--all", "-r", "--remotes", "-v", "-vv", "--show-current", "--no-color"},
}


def _matches_secret_glob(name_or_path: str) -> bool:
    name = Path(name_or_path).name.lower()
    return any(fnmatch.fnmatch(name, pat.lower()) for pat in SECRET_READ_GLOBS)


def _is_within_workspace(raw_path: str, workspace: str) -> bool:
    if not raw_path or "~" in raw_path or _matches_secret_glob(raw_path):
        return False
    p, unsafe_reason = normalize_path_and_check_unsafe(raw_path, workspace=workspace)
    if unsafe_reason or p is None:
        return False
    try:
        p_resolved = p.resolve()
        ws_resolved = Path(workspace).resolve()
        p_resolved.relative_to(ws_resolved)
        return not _matches_secret_glob(p_resolved.name)
    except Exception:
        return False


def _is_safe_readonly_command(cmd: str, workspace: str = ".") -> bool:
    """Strict command + flag allow-list for read-only inspection commands without shell metacharacters."""
    if not cmd or _SHELL_OPERATORS_RE.search(cmd):
        return False
    try:
        tokens = shlex.split(cmd, posix=(os.name != "nt"))
    except ValueError:
        return False
    if not tokens:
        return False

    clean_tokens = [t.strip('"').strip("'") if os.name == "nt" else t for t in tokens]
    if any(_matches_secret_glob(tok) or "~" in tok for tok in clean_tokens):
        return False

    base = Path(clean_tokens[0]).name.lower()
    if base.endswith(".exe"):
        base = base[:-4]
    args = clean_tokens[1:]

    if base in {"pwd", "get-location", "whoami"}:
        return len(args) == 0

    if base in {"dir", "ls", "get-childitem"}:
        for tok in args:
            tl = tok.lower()
            if tok.startswith("-") or (base == "dir" and tok.startswith("/")):
                if tl not in _SAFE_LIST_FLAGS:
                    return False
            else:
                if not _is_within_workspace(tok, workspace):
                    return False
        return True

    if base == "git":
        if not args:
            return False
        sub = args[0].lower()
        if sub not in _GIT_SAFE_FLAGS:
            return False
        sub_args = args[1:]
        allowed_flags = _GIT_SAFE_FLAGS[sub]
        after_double_dash = False
        expect_int = False
        has_diff_metadata = False
        diff_ref_count = 0
        for tok in sub_args:
            if expect_int:
                if not tok.isdigit():
                    return False
                expect_int = False
                continue
            tl = tok.lower()
            if any(tl == bad or tl.startswith(bad + "=") for bad in _GIT_FORBIDDEN_SUBSTRINGS) or tok == "-c":
                return False
            if sub == "branch":
                if tok not in allowed_flags:
                    return False
                continue
            if sub == "rev-parse":
                if tok in allowed_flags or tok == "HEAD":
                    continue
                return False
            if not after_double_dash and tok == "--":
                after_double_dash = True
                continue
            if not after_double_dash and tok.startswith("-"):
                if tok in allowed_flags:
                    if sub == "log" and tok == "-n":
                        expect_int = True
                    if sub == "diff" and tok in _GIT_DIFF_METADATA_FLAGS:
                        has_diff_metadata = True
                    continue
                if sub == "log" and re.fullmatch(r"-n?\d+", tok):
                    continue
                return False

            # Positional arguments
            if sub == "diff":
                if (
                    ":" in tok
                    or "~" in tok
                    or tok.startswith(("/", "\\"))
                    or tok == ".."
                    or "../" in tok
                    or "..\\" in tok
                    or _matches_secret_glob(tok)
                ):
                    return False
                if after_double_dash:
                    if not _is_within_workspace(tok, workspace):
                        return False
                else:
                    looks_like_ref = bool(
                        re.fullmatch(r"[A-Za-z0-9_.\-]+(?:\.\.\.?[A-Za-z0-9_.\-]+)?", tok)
                        and tok != ".."
                        and "/" not in tok
                        and "\\" not in tok
                    )
                    if looks_like_ref and diff_ref_count == 0 and not (Path(workspace) / tok).exists():
                        diff_ref_count += 1
                    else:
                        if not _is_within_workspace(tok, workspace):
                            return False
            elif sub == "status":
                if not _is_within_workspace(tok, workspace):
                    return False
            elif sub == "log":
                if (
                    ":" in tok
                    or "~" in tok
                    or tok.startswith(("/", "\\"))
                    or tok == ".."
                    or "../" in tok
                    or "..\\" in tok
                    or _matches_secret_glob(tok)
                ):
                    return False
                if after_double_dash:
                    if not _is_within_workspace(tok, workspace):
                        return False
                else:
                    if not re.fullmatch(r"[A-Za-z0-9_.\-/]+", tok):
                        return False
                    if (Path(workspace) / tok).exists() and not _is_within_workspace(tok, workspace):
                        return False
        if sub == "diff" and not has_diff_metadata:
            return False
        return not expect_int

    return False


ROLE_ALLOWED_TOOLS: Dict[str, Optional[set]] = {
    "main": None,
    "subagent": {"read_file", "list_dir", "search_files", "search_web", "fetch_url"},
    "planner": {"read_file", "list_dir", "search_files", "git_diff", "search_web", "fetch_url", "update_steps"},
    "executor": {"read_file", "write_file", "edit_file", "run_command", "git_diff", "list_dir", "search_files", "update_steps"},
}


def _is_path_under_dir(child: Path, parent: Path) -> bool:
    """Component-aware check whether child equals or resides inside parent (case-insensitive on Windows)."""
    if os.name == "nt":
        c_cmp = Path(str(child).lower())
        p_cmp = Path(str(parent).lower())
    else:
        c_cmp = child
        p_cmp = parent
    if c_cmp == p_cmp:
        return True
    try:
        c_cmp.relative_to(p_cmp)
        return True
    except ValueError:
        return False


def _matches_do_not_touch(raw_path: str, workspace: str, do_not_touch: list) -> Optional[str]:
    """Returns the matching do_not_touch rule if raw_path hits a protected file/dir/glob."""
    if not raw_path or not do_not_touch:
        return None
    p, unsafe_reason = normalize_path_and_check_unsafe(raw_path, workspace=workspace)
    if unsafe_reason or p is None:
        return None
    ws_resolved = Path(workspace).resolve()
    try:
        p_resolved = p.resolve()
    except Exception:
        p_resolved = p
    try:
        rel_posix = p_resolved.relative_to(ws_resolved).as_posix()
    except Exception:
        rel_posix = ""
    norm_raw = raw_path.replace("\\", "/").lstrip("./").rstrip("/")
    p_name = p_resolved.name

    for rule in do_not_touch:
        r = str(rule).strip()
        if not r:
            continue
        r_is_dir_hint = r.endswith("/") or r.endswith("\\")
        r_norm = r.replace("\\", "/").lstrip("./")
        r_norm_stripped = r_norm.rstrip("/")
        has_wildcards = any(ch in r_norm_stripped for ch in "*?[")
        r_p, _ = normalize_path_and_check_unsafe(r_norm_stripped or r, workspace=workspace)
        if r_p is not None and not has_wildcards:
            try:
                r_resolved = r_p.resolve()
                if _is_path_under_dir(p_resolved, r_resolved):
                    return r
            except Exception:
                pass
        if r_is_dir_hint and not has_wildcards and rel_posix:
            rp_l = rel_posix.lower()
            rn_l = r_norm_stripped.lower()
            if rn_l and (rp_l == rn_l or rp_l.startswith(rn_l + "/")):
                return r
        if (
            (rel_posix and fnmatch.fnmatch(rel_posix.lower(), r_norm_stripped.lower()))
            or fnmatch.fnmatch(p_name.lower(), r_norm_stripped.lower())
            or fnmatch.fnmatch(norm_raw.lower(), r_norm_stripped.lower())
        ):
            return r
    return None


_DNT_REDIRECTION_RE = re.compile(r"(?:[0-9&*]?)>>?\|?\s*([^\s;&|<>()\"']+|\"[^\"]+\"|'[^']+')")
_DNT_SEGMENT_SPLIT_RE = re.compile(r"[;\r\n]|&&|\|\||\|")
_DNT_MUTATING_CMDS = {
    "tee", "touch", "rm", "del", "erase", "unlink", "rmdir", "rd", "truncate",
    "shred", "chmod", "chown", "attrib", "mv", "move", "rename", "ren",
    "set-content", "sc", "add-content", "ac", "out-file", "clear-content", "clc",
    "remove-item", "ri", "move-item", "mi", "rename-item", "rni", "new-item", "ni",
}
_DNT_COPY_CMDS = {"cp", "copy", "copy-item"}
_DNT_PS_PATH_FLAGS = {"-path", "-literalpath", "-destination", "-filepath"}
_DNT_INLINE_RUNNERS = {"python", "python3", "py", "node", "bash", "sh", "zsh", "pwsh", "powershell"}
_DNT_INLINE_WRITE_RE = re.compile(
    r"(write_text|write_bytes|open\s*\([^)]*['\"][wax+][^'\"]*['\"]|writeFile|unlink|remove|rename|replace|shutil\.|set-content|add-content|out-file|clear-content|remove-item|>>?)",
    re.IGNORECASE,
)

KNOWN_BUILTIN_TOOLS = {
    "read_file", "write_file", "edit_file", "run_command", "manage_task",
    "git_diff", "list_dir", "search_web", "fetch_url", "search_files",
    "invoke_subagent", "github", "obsidian_write", "update_steps",
}


def _strip_quotes(tok: str) -> str:
    t = (tok or "").strip()
    if len(t) >= 2 and ((t[0] == '"' and t[-1] == '"') or (t[0] == "'" and t[-1] == "'")):
        return t[1:-1]
    return t


def _command_touches_do_not_touch(cmd: str, workspace: str, do_not_touch: list) -> Optional[str]:
    """Best-effort guard blocking shell redirections and mutating commands targeting do_not_touch paths."""
    if not cmd or not do_not_touch:
        return None

    # 1. Shell redirections (>, >>, 1>, 2>, >|, etc.)
    for m in _DNT_REDIRECTION_RE.finditer(cmd):
        target = _strip_quotes(m.group(1))
        if not target or target.startswith("&"):
            continue
        matched = _matches_do_not_touch(target, workspace, do_not_touch)
        if matched:
            return matched

    # 2. Mutating shell / PowerShell commands per pipeline/command segment
    for seg in _DNT_SEGMENT_SPLIT_RE.split(cmd):
        seg_s = seg.strip()
        if not seg_s:
            continue
        try:
            tokens = shlex.split(seg_s, posix=(os.name != "nt"))
        except ValueError:
            tokens = seg_s.split()
        if not tokens:
            continue
        clean = [_strip_quotes(t) for t in tokens]
        base = Path(clean[0]).name.lower()
        if base.endswith(".exe"):
            base = base[:-4]
        args = clean[1:]

        if base in _DNT_MUTATING_CMDS:
            idx = 0
            while idx < len(args):
                tok = args[idx]
                tl = tok.lower()
                if tl in _DNT_PS_PATH_FLAGS and idx + 1 < len(args):
                    matched = _matches_do_not_touch(args[idx + 1], workspace, do_not_touch)
                    if matched:
                        return matched
                    idx += 2
                    continue
                if tok.startswith("-") or (base in {"del", "erase", "rmdir", "rd", "ren", "rename", "move", "attrib"} and tok.startswith("/")):
                    if "=" in tok:
                        val = _strip_quotes(tok.split("=", 1)[1])
                        matched = _matches_do_not_touch(val, workspace, do_not_touch)
                        if matched:
                            return matched
                    idx += 1
                    continue
                matched = _matches_do_not_touch(tok, workspace, do_not_touch)
                if matched:
                    return matched
                idx += 1
            continue

        if base in _DNT_COPY_CMDS:
            pos_args = []
            idx = 0
            while idx < len(args):
                tok = args[idx]
                tl = tok.lower()
                if tl == "-destination" and idx + 1 < len(args):
                    matched = _matches_do_not_touch(args[idx + 1], workspace, do_not_touch)
                    if matched:
                        return matched
                    idx += 2
                    continue
                if tok.startswith("-") or (base == "copy" and tok.startswith("/")):
                    idx += 1
                    continue
                pos_args.append(tok)
                idx += 1
            # For cp/copy, only check destination(s) so reading/backing up a protected file stays allowed
            if len(pos_args) >= 2:
                matched = _matches_do_not_touch(pos_args[-1], workspace, do_not_touch)
                if matched:
                    return matched
            continue

        if base in {"sed", "perl"}:
            has_inplace = any(t == "-i" or t.startswith("-i") or t == "--in-place" or t.startswith("--in-place=") for t in args)
            if has_inplace:
                for tok in args:
                    if tok.startswith("-"):
                        continue
                    matched = _matches_do_not_touch(tok, workspace, do_not_touch)
                    if matched:
                        return matched
            continue

        if base == "git" and args:
            sub = args[0].lower()
            if sub in {"rm", "mv", "restore", "checkout"}:
                sub_args = args[1:]
                after_dd = "--" in sub_args
                check_args = sub_args[sub_args.index("--") + 1:] if after_dd else sub_args
                for tok in check_args:
                    if not after_dd and tok.startswith("-"):
                        continue
                    matched = _matches_do_not_touch(tok, workspace, do_not_touch)
                    if matched:
                        return matched
            continue

        if base in _DNT_INLINE_RUNNERS and _DNT_INLINE_WRITE_RE.search(seg_s):
            candidates = re.findall(r'"([^"]+)"', seg_s) + re.findall(r"'([^']+)'", seg_s)
            candidates.extend(_strip_quotes(t) for t in args if not t.startswith("-"))
            for cand in candidates:
                c = cand.strip()
                if not c or len(c) > 260 or "\n" in c:
                    continue
                matched = _matches_do_not_touch(c, workspace, do_not_touch)
                if matched:
                    return matched

    return None


class ToolPolicy:
    """Unified runtime tool authorization gate shared across main agent, sub-agents, planner, and executor."""

    def __init__(
        self,
        role: str = "main",
        workspace: str = ".",
        approval_mode: str = "smart",
        do_not_touch: Optional[list] = None,
    ):
        self.role = (role or "main").lower().strip()
        self.workspace = workspace
        self.approval_mode = (approval_mode or "smart").lower().strip()
        self.do_not_touch = [str(d).strip() for d in (do_not_touch or []) if str(d).strip()]

    def check(self, name: str, args: Dict[str, Any]) -> Tuple[str, str, str]:
        """Returns (decision, risk_level, reason) where decision is 'allow' | 'approve' | 'deny'."""
        if not isinstance(args, dict):
            args = {}
        allowed = ROLE_ALLOWED_TOOLS.get(self.role)
        if allowed is not None and name not in allowed:
            return ("deny", "HIGH", f"Tool '{name}' is strictly disallowed for role '{self.role}'.")

        if name in ("write_file", "edit_file"):
            raw_path = str(args.get("path") or "").strip()
            if raw_path:
                from agx.mcp_client import (
                    PROTECTED_MCP_FILENAMES,
                    MCP_CONFIG_FILE,
                    MCP_CONFIG_HASH_FILE,
                    MCP_TOOL_HASHES_FILE,
                )
                p_check, _ = normalize_path_and_check_unsafe(raw_path, workspace=self.workspace)
                raw_name = (p_check.name if p_check is not None else Path(raw_path).name).lower()
                resolved_match = False
                if p_check is not None:
                    try:
                        p_res = p_check.resolve()
                        protected_paths = {
                            MCP_CONFIG_FILE.resolve(),
                            MCP_CONFIG_HASH_FILE.resolve(),
                            MCP_TOOL_HASHES_FILE.resolve(),
                        }
                        if p_res.name.lower() in PROTECTED_MCP_FILENAMES or p_res in protected_paths:
                            resolved_match = True
                    except Exception:
                        pass
                if raw_name in PROTECTED_MCP_FILENAMES or resolved_match:
                    return (
                        "deny",
                        "HIGH",
                        "Direct modification of MCP configuration/trust files is strictly blocked. Edit ~/.agx/mcp_config.json manually and run /mcp trust.",
                    )

        if self.do_not_touch and name in ("write_file", "edit_file"):
            raw_path = str(args.get("path") or "").strip()
            matched = _matches_do_not_touch(raw_path, self.workspace, self.do_not_touch)
            if matched:
                return ("deny", "HIGH", f"Path '{raw_path}' is protected by plan do_not_touch ('{matched}').")

        if self.do_not_touch and name == "run_command":
            if bool(args.get("background")):
                return ("deny", "HIGH", "Background commands are disallowed while plan do_not_touch rules are active.")
            cmd = str(args.get("command") or "").strip()
            matched = _command_touches_do_not_touch(cmd, self.workspace, self.do_not_touch)
            if matched:
                return ("deny", "HIGH", f"Command targets path protected by plan do_not_touch ('{matched}').")

        if self.role == "subagent":
            if name in ("read_file", "list_dir", "search_files"):
                req, risk, reason = is_critical_action(name, args, workspace=self.workspace)
                if req:
                    return ("deny", risk, reason)
            return ("allow", "LOW", "")

        if self.role == "planner" and name == "fetch_url":
            if self.approval_mode in ("auto", "yolo", "accept-all", "all"):
                return ("allow", "LOW", "")
            return ("approve", "HIGH", "Planner web fetch requires approval.")

        req, risk, reason = should_require_approval(name, args, approval_mode=self.approval_mode, workspace=self.workspace)
        return ("approve", risk, reason) if req else ("allow", "LOW", "")


def _check_file_modification_safety(
    raw_path: str,
    workspace: str,
    action_label: str
) -> Tuple[Optional[Path], Optional[Tuple[bool, str, str]]]:
    """Shared path safety checks (UNC/device, .git metadata, workspace boundary, critical globs)."""
    if not raw_path:
        return None, None
    p, unsafe_reason = normalize_path_and_check_unsafe(raw_path, workspace=workspace)
    if unsafe_reason:
        return None, (True, "HIGH", unsafe_reason)
    if p is None:
        return None, (False, "LOW", "")

    try:
        p_resolved = p.resolve()
        ws_resolved = Path(workspace).resolve()
        if any(part.lower() == ".git" for part in p_resolved.parts):
            return p, (True, "HIGH", f"Attempting to modify VCS metadata (.git): {p_resolved}")
        try:
            p_resolved.relative_to(ws_resolved)
        except ValueError:
            return p, (True, "HIGH", f"Attempting to {action_label} file outside workspace: {p_resolved}")
    except Exception:
        pass

    file_name = p.name
    for glob_pat in CRITICAL_PATH_GLOBS:
        if fnmatch.fnmatch(file_name.lower(), glob_pat.lower()):
            return p, (True, "HIGH", f"{action_label.capitalize()} critical configuration/secret file: {file_name}")

    return p, None

APPROVAL_MODES = {
    "smart": "🟡 Smart Security (Default: Prompts on destructive commands & critical file overwrites)",
    "auto": "🟢 Auto-Approve (YOLO Mode: Never prompts, fully autonomous execution)",
    "strict": "🔴 Strict Review (Prompts before all file modifications and commands)"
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
    if not isinstance(args, dict):
        args = {}
    mode = (approval_mode or "smart").lower().strip()

    # External MCP tools: NEVER skip approval unless explicitly in auto_approve_tools & schema unchanged
    if isinstance(name, str) and name.startswith("mcp__"):
        try:
            from agx.mcp_client import MCP_MANAGER
            is_auto_ok, warn_reason = MCP_MANAGER.is_auto_approved(name)
        except Exception:
            is_auto_ok, warn_reason = (False, f"MCP external tool '{name}' requires human approval.")
        if mode in ["auto", "yolo", "accept-all", "all"] and is_auto_ok:
            return False, "LOW", ""
        return True, "HIGH", warn_reason or f"MCP external tool '{name}' requires human approval."

    if mode in ["auto", "yolo", "accept-all", "all"]:
        return False, "LOW", ""

    # Fail-closed default for unknown / external (e.g. MCP) tools in smart & strict modes
    if name not in KNOWN_BUILTIN_TOOLS:
        return True, "HIGH", f"Unknown/external tool '{name}' requires human approval."

    if mode == "strict":
        action = str(args.get("action") or "").lower().strip()
        if (
            name in ["write_file", "edit_file", "run_command", "obsidian_write", "fetch_url"]
            or (name == "manage_task" and action == "kill")
            or (name == "github" and action in ("create_issue", "create_pr"))
        ):
            target = args.get("path") or args.get("command") or args.get("url") or args.get("title") or action or name
            return True, "HIGH", f"Strict review mode: '{name}' requires human approval ({target})"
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
    if not isinstance(args, dict):
        args = {}

    if name == "run_command":
        cmd = str(args.get("command") or "").strip()
        for pattern, reason in COMPILED_DESTRUCTIVE_COMMANDS:
            if pattern.search(cmd):
                return True, "CRITICAL", reason
        if not _is_safe_readonly_command(cmd, workspace=workspace):
            return True, "HIGH", f"Shell command requires approval: {cmd[:80]}"

    elif name in ("read_file", "list_dir", "search_files"):
        raw_path = str(args.get("path") or ".").strip()
        p, unsafe_reason = normalize_path_and_check_unsafe(raw_path, workspace=workspace)
        if unsafe_reason:
            return True, "HIGH", unsafe_reason
        if p is not None:
            try:
                p_resolved = p.resolve()
                ws_resolved = Path(workspace).resolve()
                try:
                    p_resolved.relative_to(ws_resolved)
                except ValueError:
                    return True, "HIGH", f"Reading outside workspace: {p_resolved}"
                if _matches_secret_glob(p_resolved.name):
                    return True, "HIGH", f"Reading sensitive/secret file: {p_resolved.name}"
            except Exception:
                pass

    elif name == "obsidian_write":
        folder = str(args.get("folder") or "AI-Hafıza").strip()
        title = str(args.get("title") or "").strip()
        return True, "HIGH", f"Writing to Obsidian vault: {folder}/{title}"

    elif name == "github":
        action = str(args.get("action") or "").lower().strip()
        if action in ("create_issue", "create_pr"):
            return True, "HIGH", f"External GitHub write action: {action}"

    elif name == "write_file":
        raw_path = str(args.get("path") or "").strip()
        overwrite = args.get("overwrite", True)
        p, decision = _check_file_modification_safety(raw_path, workspace=workspace, action_label="write")
        if decision:
            return decision
        if p is not None and p.exists() and p.is_file() and overwrite:
            try:
                file_size = p.stat().st_size
                new_content = str(args.get("content") or "")
                if file_size > 200:
                    old_content = p.read_text(encoding="utf-8", errors="replace")
                    if old_content.strip() != new_content.strip():
                        return True, "HIGH", f"Overwriting substantial existing file ({file_size} bytes): {p.name}"
            except Exception:
                pass

    elif name == "edit_file":
        raw_path = str(args.get("path") or "").strip()
        _, decision = _check_file_modification_safety(raw_path, workspace=workspace, action_label="edit")
        if decision:
            return decision

    return False, "LOW", ""

def generate_diff_preview(name: str, args: Dict[str, Any], workspace: str = ".") -> Optional[str]:
    """Generates a colorable unified diff preview string for file modifications before approval."""
    if not isinstance(args, dict):
        return None
    if name == "edit_file":
        raw_path = str(args.get("path") or "").strip()
        target = str(args.get("target") or "")
        replacement = str(args.get("replacement") or "")
        if not raw_path or not target:
            return None
        p = Path(raw_path)
        if not p.is_absolute():
            p = Path(workspace) / p
        if not p.is_file():
            return None
        try:
            old_text = p.read_text(encoding="utf-8", errors="replace")
            if target not in old_text:
                return None
            new_text = old_text.replace(target, replacement, 1)
            diff_lines = list(difflib.unified_diff(
                old_text.splitlines(keepends=True),
                new_text.splitlines(keepends=True),
                fromfile=f"a/{p.name}",
                tofile=f"b/{p.name}",
                n=3
            ))
            if not diff_lines:
                return None
            return "".join(diff_lines)
        except Exception:
            return None

    elif name == "write_file":
        raw_path = str(args.get("path") or "").strip()
        new_content = str(args.get("content") or "")
        if not raw_path:
            return None
        p = Path(raw_path)
        if not p.is_absolute():
            p = Path(workspace) / p

        if not p.is_file():
            # New file preview
            lines = new_content.splitlines(keepends=True)
            diff_lines = [f"--- /dev/null\n", f"+++ b/{p.name}\n@@ -0,0 +1,{min(len(lines), 35)} @@\n"]
            for l in lines[:35]:
                diff_lines.append(f"+{l}")
            if len(lines) > 35:
                diff_lines.append(f"+[... Truncated {len(lines) - 35} additional lines ...]\n")
            return "".join(diff_lines)
        try:
            old_text = p.read_text(encoding="utf-8", errors="replace")
            diff_lines = list(difflib.unified_diff(
                old_text.splitlines(keepends=True),
                new_content.splitlines(keepends=True),
                fromfile=f"a/{p.name}",
                tofile=f"b/{p.name}",
                n=3
            ))
            if not diff_lines:
                return None
            return "".join(diff_lines)
        except Exception:
            return None

    return None

def format_tool_args_preview(args: Dict[str, Any], max_chars: int = 800) -> str:
    """Formats tool arguments as readable JSON for confirmation panels (truncating huge content fields)."""
    import json
    if not isinstance(args, dict):
        return str(args)[:max_chars]
    sanitized: Dict[str, Any] = {}
    for k, v in args.items():
        if k == "content" and isinstance(v, str) and len(v) > 200:
            sanitized[k] = f"<{len(v)} chars; see diff preview>"
        else:
            sanitized[k] = v
    try:
        rendered = json.dumps(sanitized, indent=2, ensure_ascii=False)
    except Exception:
        rendered = str(sanitized)
    if len(rendered) > max_chars:
        rendered = rendered[:max_chars] + f"\n... ({len(rendered) - max_chars} more chars)"
    return rendered


def ask_confirmation_terminal(name: str, args: Dict[str, Any], reason: str, risk_level: str = "HIGH", workspace: str = ".") -> bool:
    """
    Renders an interactive confirmation prompt on the local terminal console,
    including a visual unified diff preview for file changes and full arguments for MCP/generic tools.
    Returns True if confirmed by the user, False otherwise.
    """
    if not isinstance(args, dict):
        args = {}
    color = "bold red" if risk_level == "CRITICAL" else "bold yellow"
    target_str = str(args.get("command") or args.get("path") or args.get("url") or args.get("title") or name)

    known_preview_keys = {"command", "path", "url", "title", "content", "target", "replacement"}
    show_full_args = (isinstance(name, str) and name.startswith("mcp__")) or any(k not in known_preview_keys for k in args.keys())
    args_block = ""
    if show_full_args and args:
        args_block = f"\n[bold white]Arguments:[/]\n{rich_escape(format_tool_args_preview(args))}"

    content = (
        f"[{color}]⚠️  SECURITY WARNING: CONFIRMATION REQUIRED[/{color}]\n\n"
        f"[bold white]Tool:[/] [cyan]{rich_escape(str(name))}[/cyan]\n"
        f"[bold white]Risk Level:[/] [{color}]{rich_escape(str(risk_level))}[/{color}]\n"
        f"[bold white]Reason:[/] {rich_escape(str(reason))}\n"
        f"[bold white]Target:[/] [bold]{rich_escape(target_str)}[/bold]"
        f"{args_block}"
    )

    panel = Panel(
        content,
        title="[bold red]🛡️ AGX Human-in-the-Loop Confirmation[/bold red]",
        border_style="red" if risk_level == "CRITICAL" else "yellow",
        box=ROUNDED
    )
    console.print()
    console.print(panel)

    diff_str = generate_diff_preview(name, args, workspace=workspace)
    if diff_str:
        syntax = Syntax(diff_str, "diff", theme="monokai", word_wrap=True)
        diff_panel = Panel(
            syntax,
            title=f"[bold green]Proposed Diff Preview ({rich_escape(target_str)})[/bold green]",
            subtitle="[dim]Green (+): Added  |  Red (-): Deleted[/dim]",
            border_style="green",
            box=ROUNDED
        )
        console.print(diff_panel)

    try:
        prompt_text = f"\n[bold yellow]Do you approve executing this action? [y/N]:[/bold yellow] "
        console.print(prompt_text, end="")
        choice = input().strip().lower()
        if choice in ["y", "yes", "e", "evet"]:
            console.print("[bold green]✔ Action APPROVED by user.[/bold green]\n")
            return True
        else:
            console.print("[bold red]✖ Action REJECTED by user. Operation cancelled.[/bold red]\n")
            return False
    except (KeyboardInterrupt, EOFError):
        console.print("\n[bold red]✖ Cancelled.[/bold red]\n")
        return False

def print_approval_modes(current_mode: str = "smart"):
    """Displays an informative table of available approval and permission modes."""
    table = Table(title="[bold cyan]🛡️ AGX Approval & Permission Modes[/bold cyan]", box=ROUNDED, border_style="cyan")
    table.add_column("Mode", style="bold yellow", width=14)
    table.add_column("Status", width=12, justify="center")
    table.add_column("Description", style="white")

    norm_current = (current_mode or "smart").lower().strip()
    modes = [
        ("smart", "Safe (Default)", "Prompts only on destructive commands (rm -rf, git reset) & critical file overwrites."),
        ("auto", "Auto-Approve (YOLO)", "Never prompts for confirmation; executes all actions directly."),
        ("strict", "Strict Review", "Requires explicit confirmation before every file edit and command execution.")
    ]

    for m_id, m_label, desc in modes:
        is_active = (norm_current == m_id or (norm_current in ["yolo", "accept-all"] and m_id == "auto"))
        status = "[bold green]● ACTIVE[/bold green]" if is_active else "[dim]Standby[/dim]"
        table.add_row(f"{m_id}", status, desc)

    console.print(table)
    console.print("[dim]Usage: /approval [auto|smart|strict] or shortcuts: /yolo (autonomous), /safe (smart)[/dim]\n")
