import os
import re
import time
import fnmatch
import subprocess
import platform
import shutil
import urllib.parse
from pathlib import Path
from typing import Optional, Callable, Any, List, Dict

_SEARCH_SECRET_GLOBS = (
    ".env*", "*.key", "*.pem", "*.p12", "*.crt", "*.secret",
    "credentials.json", "keys.json", "telegram.json", "id_rsa*", "id_ed25519*",
)

def normalize_path_and_check_unsafe(raw_path: str, workspace: Optional[str] = None) -> tuple:
    """Normalizes file:/// URIs, detects Windows UNC/device/NT paths, and resolves relative to workspace."""
    raw = (raw_path or "").strip()
    if not raw:
        return None, None

    if raw.lower().startswith("file://"):
        parsed = urllib.parse.urlparse(raw)
        if parsed.netloc and parsed.netloc.lower() not in ("", "localhost"):
            return None, f"Access to remote file URI '{raw_path}' is blocked."
        uri_path = urllib.parse.unquote(parsed.path or "")
        if re.match(r"^/[a-zA-Z]:", uri_path):
            uri_path = uri_path[1:]
        raw = uri_path

    if raw.startswith("\\\\") or raw.startswith("//") or raw.startswith("\\??\\"):
        return None, f"Access to Windows UNC or device path '{raw_path}' is blocked."

    if os.name != "nt" and re.match(r"^[a-zA-Z]:[/\\]", raw):
        return None, f"Access to Windows drive path '{raw_path}' is blocked on POSIX."

    p = Path(raw) if raw else Path(".")
    if not p.is_absolute() and workspace:
        p = Path(workspace) / p
    return p, None


def resolve_workspace_path(path: str, workspace: Optional[str] = None) -> Path:
    """Resolves a file/dir path against workspace, normalizing file:/// URIs and blocking UNC/device paths."""
    p, unsafe_reason = normalize_path_and_check_unsafe(path, workspace=workspace)
    if unsafe_reason:
        raise ValueError(unsafe_reason)
    if p is None:
        return (Path(workspace) if workspace else Path(".")).resolve()
    return p.resolve()

def tool_read_file(path: str, start_line: int = None, end_line: int = None, workspace: Optional[str] = None) -> str:
    try:
        p = resolve_workspace_path(path, workspace=workspace)
    except ValueError as ve:
        return f"Error: {ve}"
    if not p.exists():
        return f"Error: File '{path}' does not exist."
    if not p.is_file():
        return f"Error: '{path}' is a directory, not a file."
    
    try:
        with open(p, "r", encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
        total_lines = len(lines)
        
        start = max(1, start_line) if start_line else 1
        end = min(total_lines, end_line) if end_line else total_lines
        
        selected = lines[start - 1:end]
        output = [f"--- File: {p} (Lines {start}-{end} of {total_lines}) ---"]
        for idx, line in enumerate(selected, start=start):
            output.append(f"{idx:4d} | {line.rstrip()}")
        result = "\n".join(output)
        max_chars = 32000
        if len(result) > max_chars:
            result = result[:max_chars] + f"\n\n[... Output truncated at {max_chars} characters. Use start_line/end_line to read further ...]"
        return result
    except Exception as e:
        return f"Error reading file: {e}"

def tool_write_file(path: str, content: str, overwrite: bool = True, workspace: Optional[str] = None) -> str:
    try:
        p = resolve_workspace_path(path, workspace=workspace)
        p.parent.mkdir(parents=True, exist_ok=True)
        if p.exists() and not overwrite:
            return f"Error: File '{path}' already exists and overwrite=False."
        p.write_text(content, encoding="utf-8")
        return f"Success: File written successfully to {p} ({len(content)} characters)."
    except Exception as e:
        return f"Error writing file: {e}"

def tool_edit_file(path: str, target: str, replacement: str, workspace: Optional[str] = None) -> str:
    try:
        p = resolve_workspace_path(path, workspace=workspace)
    except ValueError as ve:
        return f"Error: {ve}"
    if not p.exists():
        return f"Error: File '{path}' does not exist."
    
    if not target:
        return "Error: 'target' cannot be empty."
    try:
        with open(p, "r", encoding="utf-8", newline="") as f:
            content = f.read()
        matched_target = target
        matched_repl = replacement
        if target not in content and "\r\n" in content:
            target_crlf = target.replace("\r\n", "\n").replace("\n", "\r\n")
            if target_crlf in content:
                matched_target = target_crlf
                matched_repl = replacement.replace("\r\n", "\n").replace("\n", "\r\n")
        if matched_target not in content:
            return f"Error: Exact target text not found in '{path}'. Please verify whitespace and line breaks."
        
        count = content.count(matched_target)
        new_content = content.replace(matched_target, matched_repl, 1)
        with open(p, "w", encoding="utf-8", newline="") as f:
            f.write(new_content)
        return f"Success: Replaced 1 occurrence of target in '{path}' (remaining matches: {count - 1})."
    except Exception as e:
        return f"Error editing file: {e}"

def get_shell_command(command: str) -> list:
    """Returns the platform-appropriate shell command invocation list."""
    if platform.system() == "Windows":
        cmd = command.strip()
        # If command starts with quotes (executable path with spaces), PowerShell requires '& ' to invoke
        if cmd.startswith(('"', "'")) and not cmd.startswith(('&', '.')):
            cmd = f"& {cmd}"
        return ["powershell", "-NoProfile", "-NonInteractive", "-Command", cmd]
    else:
        shell = os.environ.get("SHELL", "/bin/bash")
        return [shell, "-c", command]

def tool_run_command(command: str, timeout: int = 60, background: bool = False, cwd: Optional[str] = None) -> str:
    if background:
        from agx.tasks import TASK_MANAGER
        try:
            task = TASK_MANAGER.start_task(command, cwd=cwd)
            return (
                f"[BACKGROUND TASK STARTED]\n"
                f"Task ID: {task.task_id}\n"
                f"PID: {task.pid}\n"
                f"Command: {command}\n"
                f"Log File: {task.log_file}\n\n"
                f"The task is executing in the background. Use manage_task(action='status'|'logs', task_id='{task.task_id}') to inspect output or 'kill' to stop."
            )
        except Exception as e:
            return f"Error launching background task: {e}"

    try:
        proc = subprocess.run(
            get_shell_command(command),
            capture_output=True,
            text=True,
            timeout=timeout,
            encoding="utf-8",
            errors="replace",
            cwd=cwd
        )
        out = proc.stdout.strip()
        err = proc.stderr.strip()
        
        result = []
        if out:
            result.append(f"STDOUT:\n{out}")
        if err:
            result.append(f"STDERR:\n{err}")
        if not out and not err:
            result.append("(Command produced no output)")
        result.append(f"Exit Code: {proc.returncode}")
        joined = "\n\n".join(result)
        max_chars = 24000
        if len(joined) > max_chars:
            half = max_chars // 2
            joined = (
                f"{joined[:half]}\n\n"
                f"[... Output truncated ({len(joined)} chars total, showing first {half} and last {half}) ...]\n\n"
                f"{joined[-half:]}"
            )
        return joined
    except subprocess.TimeoutExpired:
        return f"Error: Command timed out after {timeout} seconds."
    except Exception as e:
        return f"Error executing command: {e}"

def tool_manage_task(action: str, task_id: Optional[str] = None, tail: int = 30) -> str:
    """Manages background processes: 'list', 'status', 'logs', or 'kill'."""
    from agx.tasks import TASK_MANAGER
    act = (action or "").strip().lower()

    if act == "list":
        tasks = TASK_MANAGER.list_tasks()
        if not tasks:
            return "No background tasks have been spawned in this session."
        lines = ["Active & Recent Background Tasks:"]
        for t in tasks:
            status = t.poll_status()
            exit_info = f", Exit Code: {t.exit_code}" if t.exit_code is not None else ""
            lines.append(
                f"- [{t.task_id}] Status: {status} (PID: {t.pid}, Duration: {t.get_duration_str()}{exit_info})\n"
                f"  Command: {t.command}\n"
                f"  Log: {t.log_file}"
            )
        return "\n".join(lines)

    if not task_id:
        return f"Error: Action '{action}' requires 'task_id'. Call manage_task(action='list') to see active task IDs."

    if act == "status":
        task = TASK_MANAGER.get_task(task_id)
        if not task:
            return f"Error: Task '{task_id}' not found."
        status = task.poll_status()
        exit_info = f"\nExit Code: {task.exit_code}" if task.exit_code is not None else ""
        recent_logs = TASK_MANAGER.get_task_logs(task.task_id, tail=15)
        return (
            f"Task Status for [{task.task_id}]:\n"
            f"Status: {status}\n"
            f"PID: {task.pid}\n"
            f"Duration: {task.get_duration_str()}{exit_info}\n"
            f"Command: {task.command}\n"
            f"Log File: {task.log_file}\n\n"
            f"--- Recent Log Output (Last 15 lines) ---\n"
            f"{recent_logs}"
        )

    if act == "logs":
        return TASK_MANAGER.get_task_logs(task_id, tail=tail)

    if act == "kill":
        ok, msg = TASK_MANAGER.kill_task(task_id)
        return msg

    return f"Error: Unknown action '{action}'. Valid actions are 'list', 'status', 'logs', 'kill'."

def _is_secret_path(rel_or_name: str) -> bool:
    """Returns True if the basename or any segment matches secret globs."""
    if not rel_or_name:
        return False
    norm = rel_or_name.replace("\\", "/")
    parts = [part for part in norm.split("/") if part]
    for part in parts:
        pl = part.lower()
        if any(fnmatch.fnmatch(pl, g.lower()) for g in _SEARCH_SECRET_GLOBS):
            return True
    return False


def tool_git_diff(path: Optional[str] = None, staged: bool = False, workspace: Optional[str] = None) -> str:
    """Inspects uncommitted git modifications against git HEAD, excluding sensitive/secret files."""
    ws = Path(workspace).resolve() if workspace else Path.cwd().resolve()
    cmd = ["git", "diff", "--no-color"]
    if staged:
        cmd.append("--staged")

    excludes: List[str] = []
    for g in _SEARCH_SECRET_GLOBS:
        excludes.extend([f":(exclude,glob){g}", f":(exclude,glob)**/{g}"])

    if path:
        try:
            p = resolve_workspace_path(path, workspace=str(ws))
        except ValueError as ve:
            return f"Error: {ve}"
        try:
            rel_p = p.relative_to(ws)
        except ValueError:
            return f"Error: Path '{path}' is outside workspace."
        if _is_secret_path(path) or _is_secret_path(rel_p.as_posix()) or _is_secret_path(p.name):
            return f"Error: Access to sensitive/secret file diff ('{path}') is blocked."
        cmd.extend(["--", rel_p.as_posix(), *excludes])
    else:
        cmd.extend(["--", ".", *excludes])

    try:
        proc = subprocess.run(
            cmd,
            cwd=str(ws),
            capture_output=True,
            text=True,
            timeout=15,
            encoding="utf-8",
            errors="replace"
        )
        if proc.returncode != 0:
            return f"Git diff error (exit code {proc.returncode}):\n{proc.stderr.strip()}"

        raw_diff = proc.stdout.strip()
        if raw_diff:
            # Belt-and-suspenders: strip any section referencing a secret path
            filtered_sections: List[str] = []
            parts = re.split(r"(?m)^(?=diff --git )", raw_diff)
            for sec in parts:
                if not sec.strip():
                    continue
                first_line = sec.splitlines()[0]
                m = re.match(r"^diff --git a/(.+?) b/(.+)$", first_line)
                if m and (_is_secret_path(m.group(1)) or _is_secret_path(m.group(2))):
                    continue
                filtered_sections.append(sec.rstrip())
            diff = "\n".join(filtered_sections).strip()
        else:
            diff = ""

        if not diff:
            scope = f" for '{path}'" if path else ""
            staged_label = "staged " if staged else "uncommitted "
            return f"(No {staged_label}git changes found{scope})"

        lines = diff.splitlines()
        if len(lines) > 400:
            truncated = "\n".join(lines[:400])
            return f"{truncated}\n\n[... Truncated after 400 lines ({len(lines)} total lines). Use path argument to scope specific files ...]"

        return diff
    except Exception as e:
        return f"Error executing git diff: {e}"

def tool_list_dir(path: str = ".", workspace: Optional[str] = None) -> str:
    try:
        p = resolve_workspace_path(path, workspace=workspace)
    except ValueError as ve:
        return f"Error: {ve}"
    if not p.exists():
        return f"Error: Directory '{path}' does not exist."
    if not p.is_dir():
        return f"Error: '{path}' is a file, not a directory."
    
    try:
        entries = sorted(p.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))
        output = [f"Directory listing of: {p}"]
        for e in entries:
            prefix = "[DIR] " if e.is_dir() else "[FILE]"
            size = f"{e.stat().st_size:>10} bytes" if e.is_file() else "          "
            output.append(f"{prefix} {size} {e.name}")
        return "\n".join(output)
    except Exception as e:
        return f"Error listing directory: {e}"

def tool_search_web(query: str, max_results: int = 5) -> str:
    """Searches DuckDuckGo and returns title, URL, and snippets in Markdown format."""
    import urllib.request
    import urllib.parse
    import re
    import html

    url = "https://html.duckduckgo.com/html/?q=" + urllib.parse.quote(query)
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"}
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            raw_html = resp.read().decode("utf-8", errors="replace")
    except Exception as e:
        return f"Error connecting to web search: {e}"

    items = []
    blocks = re.findall(r'<div class="result__body">(.*?)</div>\s*</div>', raw_html, re.DOTALL)
    if not blocks:
        blocks = re.findall(r'<div[^>]*class="[^"]*result[^"]*"[^>]*>(.*?)</div>', raw_html, re.DOTALL)

    for b in blocks:
        title_m = re.search(r'<a[^>]*class="[^"]*result__a[^"]*"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', b, re.DOTALL)
        if not title_m:
            continue
        raw_href, raw_title = title_m.groups()
        actual_url = raw_href
        if "uddg=" in raw_href:
            parsed = urllib.parse.parse_qs(urllib.parse.urlparse(raw_href).query)
            if "uddg" in parsed:
                actual_url = parsed["uddg"][0]

        clean_title = re.sub(r'<[^>]+>', '', html.unescape(raw_title)).strip()

        snippet_m = re.search(r'<a[^>]*class="[^"]*result__snippet[^"]*"[^>]*>(.*?)</a>', b, re.DOTALL)
        snippet = ""
        if snippet_m:
            snippet = re.sub(r'<[^>]+>', '', html.unescape(snippet_m.group(1))).strip()

        if clean_title and actual_url:
            items.append({
                "title": clean_title,
                "url": actual_url,
                "snippet": snippet
            })
        if len(items) >= max_results:
            break

    if not items:
        return f"No web search results found for query: '{query}'"

    out = [f"### Web Search Results for: '{query}'"]
    for i, it in enumerate(items, 1):
        snippet_text = f"\n   {it['snippet']}" if it['snippet'] else ""
        out.append(f"{i}. [{it['title']}]({it['url']}){snippet_text}")
    return "\n\n".join(out)

def _is_blocked_ip(ip_obj: Any) -> bool:
    import ipaddress
    cgnat = ipaddress.ip_network("100.64.0.0/10")
    return bool(
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_reserved
        or ip_obj.is_multicast
        or ip_obj.is_unspecified
        or (ip_obj.version == 4 and ip_obj in cgnat)
    )


def _validate_url_ssrf(url: str) -> Optional[str]:
    """Validates URL scheme and checks hostname/resolved IPs against private/local ranges. Returns error string or None."""
    import ipaddress
    import socket

    if not isinstance(url, str) or not (url.startswith("http://") or url.startswith("https://")):
        return f"Error: Invalid URL scheme. URL must start with http:// or https://: {url}"

    try:
        parsed = urllib.parse.urlparse(url)
        hostname = (parsed.hostname or "").lower().strip("[]")
        if not hostname:
            return f"Error: Missing hostname in URL: {url}"
        blocked_hosts = {"localhost", "127.0.0.1", "0.0.0.0", "::1", "169.254.169.254", "metadata.google.internal"}
        if hostname in blocked_hosts or hostname.endswith(".local") or hostname.endswith(".internal"):
            return f"Error: Access to private/local network or cloud metadata address is blocked: {url}"
        try:
            ip_obj = ipaddress.ip_address(hostname)
            if _is_blocked_ip(ip_obj):
                return f"Error: Access to private/local network or cloud metadata address is blocked: {url}"
        except ValueError:
            try:
                addr_infos = socket.getaddrinfo(hostname, None)
                for info in addr_infos:
                    ip_str = info[4][0].split("%")[0]
                    ip_obj = ipaddress.ip_address(ip_str)
                    if _is_blocked_ip(ip_obj):
                        return f"Error: Access to private/local network or cloud metadata address is blocked: {url}"
            except socket.gaierror:
                pass
    except Exception as e:
        return f"Error: Invalid or unsafe URL '{url}': {e}"
    return None


def tool_fetch_url(url: str, max_length: int = 4000) -> str:
    """Fetches a webpage, cleans HTML boilerplate, and returns structured text."""
    import urllib.request
    import urllib.error
    import urllib.parse
    import re
    import html

    ssrf_err = _validate_url_ssrf(url)
    if ssrf_err:
        return ssrf_err

    class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None

    opener = urllib.request.build_opener(_NoRedirectHandler())
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"}
    current_url = url
    max_redirects = 5
    max_bytes = 1_048_576
    text = ""
    try:
        for _ in range(max_redirects + 1):
            req = urllib.request.Request(current_url, headers=headers)
            try:
                with opener.open(req, timeout=12) as resp:
                    content_type = resp.headers.get("Content-Type", "")
                    raw = resp.read(max_bytes)
                    charset = "utf-8"
                    if "charset=" in content_type:
                        charset = content_type.split("charset=")[-1].split(";")[0].strip()
                    text = raw.decode(charset, errors="replace")
                    break
            except urllib.error.HTTPError as he:
                if he.code in (301, 302, 303, 307, 308):
                    loc = he.headers.get("Location")
                    if not loc:
                        return f"Error fetching URL '{current_url}': Redirect ({he.code}) missing Location header."
                    next_url = urllib.parse.urljoin(current_url, loc)
                    redir_err = _validate_url_ssrf(next_url)
                    if redir_err:
                        return redir_err
                    current_url = next_url
                    continue
                return f"Error fetching URL '{current_url}': {he}"
        else:
            return f"Error fetching URL '{url}': Too many redirects (>{max_redirects})."
    except Exception as e:
        return f"Error fetching URL '{current_url}': {e}"

    # Clean HTML: remove scripts, styles, navigations, footers, svg, noscript
    text = re.sub(r'<(script|style|nav|footer|header|svg|noscript)[^>]*>.*?</\1>', '', text, flags=re.DOTALL | re.IGNORECASE)
    # Headings
    text = re.sub(r'<h[1-6][^>]*>(.*?)</h[1-6]>', r'\n\n### \1\n', text, flags=re.DOTALL | re.IGNORECASE)
    # Code blocks
    text = re.sub(r'<pre[^>]*><code[^>]*>(.*?)</code></pre>', r'\n```\n\1\n```\n', text, flags=re.DOTALL | re.IGNORECASE)
    text = re.sub(r'<code[^>]*>(.*?)</code>', r'`\1`', text, flags=re.DOTALL | re.IGNORECASE)
    # List items
    text = re.sub(r'<li[^>]*>(.*?)</li>', r'\n- \1', text, flags=re.DOTALL | re.IGNORECASE)
    # Paragraphs / linebreaks
    text = re.sub(r'<br\s*/?>', '\n', text, flags=re.IGNORECASE)
    text = re.sub(r'<p[^>]*>', '\n\n', text, flags=re.IGNORECASE)
    # Strip remaining tags
    text = re.sub(r'<[^>]+>', ' ', text)
    # Unescape HTML
    text = html.unescape(text)
    # Collapse multiple whitespace
    lines = [line.strip() for line in text.splitlines()]
    clean_text = "\n".join([l for l in lines if l])
    clean_text = re.sub(r'\n{3,}', '\n\n', clean_text)

    if len(clean_text) > max_length:
        clean_text = clean_text[:max_length] + f"\n\n... [Content truncated at {max_length} characters]"
    return clean_text

def tool_search_files(pattern: str, path: str = ".", max_matches: int = 30, workspace: Optional[str] = None) -> str:
    """
    Fast regex search across files in path (filters out .git, node_modules, .venv, etc.).
    Returns compact matching file paths, line numbers, and matching lines.
    """
    import re

    try:
        p = resolve_workspace_path(path, workspace=workspace).resolve()
    except ValueError as ve:
        return f"Error: {ve}"
    if not p.exists():
        return f"Error: Path '{path}' does not exist."

    try:
        regex = re.compile(pattern, re.IGNORECASE)
    except Exception as e:
        return f"Error: Invalid regex pattern '{pattern}': {e}"

    # Fast ripgrep acceleration if available
    rg_bin = shutil.which("rg")
    if rg_bin and p.is_dir():
        try:
            cmd = [
                rg_bin,
                "--line-number",
                "--max-count", str(max_matches),
                "--max-filesize", "1500K",
                "--glob", "!{.git,node_modules,__pycache__,.venv,venv,.agx,.gemini,dist,build}/*",
            ]
            for g in _SEARCH_SECRET_GLOBS:
                cmd.extend(["--glob", f"!{g}", "--glob", f"!**/{g}"])
            cmd.extend([
                "-i",
                "-e",
                pattern,
                "--",
                str(p)
            ])
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=8, stdin=subprocess.DEVNULL)
            if res.returncode in [0, 1] and res.stdout.strip():
                lines = res.stdout.strip().splitlines()[:max_matches]
                out = [f"Found {len(lines)} match(es) for pattern '{pattern}' (ripgrep accelerated):"]
                for l in lines:
                    try:
                        if str(p) in l:
                            l = l.replace(str(p) + os.sep, "")
                    except Exception:
                        pass
                    out.append(f"- {l}")
                return "\n".join(out)
        except Exception:
            pass

    ignored_dirs = {".git", "node_modules", "__pycache__", ".venv", "venv", ".agx", ".gemini", "dist", "build", ".next", ".cache"}
    matches = []
    files_scanned = 0
    search_timeout = 8.0
    start_t = time.monotonic()
    timed_out = False

    def _iter_target_files():
        if p.is_file():
            yield p
            return
        for root, dirnames, filenames in os.walk(p, followlinks=False):
            dirnames[:] = [d for d in dirnames if d not in ignored_dirs]
            root_path = Path(root)
            for fname in filenames:
                yield root_path / fname

    for f in _iter_target_files():
        if time.monotonic() - start_t > search_timeout:
            timed_out = True
            break
        if not f.is_file():
            continue
        try:
            f_resolved = f.resolve()
            if p.is_dir():
                f_resolved.relative_to(p)
        except (ValueError, OSError):
            continue
        if any(
            fnmatch.fnmatch(f.name.lower(), g.lower()) or fnmatch.fnmatch(f_resolved.name.lower(), g.lower())
            for g in _SEARCH_SECRET_GLOBS
        ):
            continue
        rel_parts = f.relative_to(p).parts if p.is_dir() else (f.name,)
        if any(part in ignored_dirs for part in rel_parts):
            continue
        try:
            if f.stat().st_size > 1_500_000:
                continue
            files_scanned += 1
            lines = f.read_text(encoding="utf-8", errors="replace").splitlines()
            for idx, line in enumerate(lines, 1):
                if regex.search(line):
                    try:
                        rel = f.relative_to(p)
                    except Exception:
                        rel = f.name
                    matches.append(f"{rel}:{idx}: {line.strip()[:120]}")
                    if len(matches) >= max_matches:
                        break
        except Exception:
            continue

        if len(matches) >= max_matches:
            break

    if not matches:
        if timed_out:
            return f"No matches found for pattern '{pattern}' across {files_scanned} files in '{path}' (search timed out after 8s; narrow path or pattern)."
        return f"No matches found for pattern '{pattern}' across {files_scanned} files in '{path}'."

    res = [f"Found {len(matches)} match(es) for pattern '{pattern}' (scanned {files_scanned} files):"]
    res.extend(matches)
    if len(matches) >= max_matches:
        res.append(f"... (truncated at {max_matches} matches)")
    if timed_out:
        res.append("... (search timed out after 8s; narrow path or pattern)")
    return "\n".join(res)

def tool_github(action: str, **kwargs) -> str:
    """
    Interact with GitHub issues, pull requests, and repositories via the gh CLI.
    Actions supported:
      - 'create_issue': title (required), body (required), label (optional)
      - 'list_issues': limit (default 10), state ('open'|'closed'|'all')
      - 'view_issue': issue_id (required, e.g. '70' or '1')
      - 'create_pr': title (required), body (required), draft (optional bool)
      - 'list_prs': limit (default 5), state ('open'|'closed'|'all')
    """
    gh_bin = shutil.which("gh")
    if not gh_bin:
        return "Error: GitHub CLI ('gh') is not installed or not in system PATH."

    action = (action or "").lower().strip()
    cwd = kwargs.get("cwd") or None
    try:
        if action == "create_issue":
            title = str(kwargs.get("title", "")).strip()
            body = str(kwargs.get("body", "")).strip()
            label = kwargs.get("label", "")
            if not title or not body:
                return "Error: Both 'title' and 'body' are required to create a GitHub issue."
            cmd = [gh_bin, "issue", "create", "--title", title, "--body", body]
            if label:
                if isinstance(label, list):
                    for l in label:
                        cmd.extend(["--label", str(l)])
                else:
                    cmd.extend(["--label", str(label)])
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=15, cwd=cwd, encoding="utf-8", errors="replace")
            if res.returncode == 0:
                return f"✔ GitHub issue created successfully:\n{res.stdout.strip()}"
            return f"Error creating GitHub issue (exit {res.returncode}):\n{res.stderr.strip() or res.stdout.strip()}"

        elif action == "list_issues":
            limit = str(kwargs.get("limit", 10))
            state = str(kwargs.get("state", "open"))
            cmd = [gh_bin, "issue", "list", "--limit", limit, "--state", state]
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=15, cwd=cwd, encoding="utf-8", errors="replace")
            if res.returncode == 0:
                return f"### GitHub Issues ({state}):\n```\n{res.stdout.strip() or 'No issues found.'}\n```"
            return f"Error listing issues: {res.stderr.strip()}"

        elif action == "view_issue":
            issue_id = str(kwargs.get("issue_id") or kwargs.get("number") or "").strip()
            if not issue_id:
                return "Error: 'issue_id' is required (e.g. '70')."
            cmd = [gh_bin, "issue", "view", issue_id]
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=15, cwd=cwd, encoding="utf-8", errors="replace")
            if res.returncode == 0:
                return res.stdout.strip()
            return f"Error viewing issue #{issue_id}: {res.stderr.strip()}"

        elif action == "create_pr":
            title = str(kwargs.get("title", "")).strip()
            body = str(kwargs.get("body", "")).strip()
            draft = bool(kwargs.get("draft", False))
            if not title:
                return "Error: 'title' is required to create a pull request."
            cmd = [gh_bin, "pr", "create", "--title", title, "--body", body or "Automated PR from AGX"]
            if draft:
                cmd.append("--draft")
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=20, cwd=cwd, encoding="utf-8", errors="replace")
            if res.returncode == 0:
                return f"✔ GitHub Pull Request created:\n{res.stdout.strip()}"
            return f"Error creating PR: {res.stderr.strip() or res.stdout.strip()}"

        elif action == "list_prs":
            limit = str(kwargs.get("limit", 5))
            state = str(kwargs.get("state", "open"))
            cmd = [gh_bin, "pr", "list", "--limit", limit, "--state", state]
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=15, cwd=cwd, encoding="utf-8", errors="replace")
            if res.returncode == 0:
                return f"### GitHub Pull Requests ({state}):\n```\n{res.stdout.strip() or 'No PRs found.'}\n```"
            return f"Error listing PRs: {res.stderr.strip()}"

        else:
            return f"Error: Unknown github action '{action}'. Supported: create_issue, list_issues, view_issue, create_pr, list_prs."
    except Exception as e:
        return f"Error executing github action '{action}': {e}"

def tool_obsidian_write(title: str, content: str, mode: str = "append", folder: str = "AI-Hafıza") -> str:
    """
    Writes or appends memory, project documentation, or architecture decisions to Obsidian Vault.
    Targets ~/ObsidianVault/{folder}/{title}.md. Preserves UTF-8 encoding and wikilinks.
    mode: 'append' (default) or 'overwrite'
    """
    raw_title = (title or "").strip()
    raw_folder = (folder or "AI-Hafıza").strip()
    if not raw_title or "\x00" in raw_title or "\x00" in raw_folder:
        return "Error: Invalid Obsidian note title or folder."
    if Path(raw_title).is_absolute() or Path(raw_folder).is_absolute():
        return "Error: Absolute paths are not allowed in Obsidian vault title or folder."

    clean_title = raw_title
    if not clean_title.endswith(".md"):
        clean_title += ".md"

    vault_root = (Path.home() / "ObsidianVault").resolve()
    target_file = (vault_root / raw_folder / clean_title).resolve()
    try:
        target_file.relative_to(vault_root)
    except ValueError:
        return "Error: Access outside ObsidianVault is strictly blocked."

    target_file.parent.mkdir(parents=True, exist_ok=True)

    try:
        if mode == "append" and target_file.exists():
            existing = target_file.read_text(encoding="utf-8", errors="replace")
            updated = existing.rstrip() + "\n\n" + content.strip() + "\n"
            target_file.write_text(updated, encoding="utf-8")
            action_desc = "Appended to"
        else:
            if not target_file.exists() and not content.strip().startswith("#"):
                doc_title = clean_title[:-3].replace("-", " ").title()
                content = f"# {doc_title}\n\n" + content.strip() + "\n"
            target_file.write_text(content, encoding="utf-8")
            action_desc = "Created / Updated"

        return f"✔ {action_desc} Obsidian note: {target_file} ({target_file.stat().st_size} bytes)"
    except Exception as e:
        return f"Error writing to Obsidian vault: {e}"

# Read-only schemas permitted for Sub-Agents (No write/edit or sub-agent nesting)
SUBAGENT_SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read file contents with optional line range pagination.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Absolute or relative file path."},
                    "start_line": {"type": "integer", "description": "1-based starting line number."},
                    "end_line": {"type": "integer", "description": "1-based ending line number."}
                },
                "required": ["path"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "list_dir",
            "description": "List files and subdirectories in a directory path.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Directory path (default: '.')."}
                }
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "search_web",
            "description": "Search DuckDuckGo for live API documentation, syntax examples, error solutions, or library specifications.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Search keywords or question."},
                    "max_results": {"type": "integer", "description": "Maximum number of search results (default: 5)."}
                },
                "required": ["query"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "fetch_url",
            "description": "Fetch a web page or online documentation URL, strip HTML boilerplate, and return clean text.",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "Full HTTP or HTTPS URL to fetch."},
                    "max_length": {"type": "integer", "description": "Max character length (default: 4000)."}
                },
                "required": ["url"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "search_files",
            "description": "Fast regex search across workspace files. Returns matching file paths and line numbers without full file reads.",
            "parameters": {
                "type": "object",
                "properties": {
                    "pattern": {"type": "string", "description": "Regex pattern to search for."},
                    "path": {"type": "string", "description": "Search directory path (default: '.')."},
                    "max_matches": {"type": "integer", "description": "Max matching lines (default: 30)."}
                },
                "required": ["pattern"]
            }
        }
    }
]

# Full Function Calling Schemas for Main Agent
TOOL_SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read file contents with optional line range pagination.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Absolute or relative file path."},
                    "start_line": {"type": "integer", "description": "1-based starting line number."},
                    "end_line": {"type": "integer", "description": "1-based ending line number."}
                },
                "required": ["path"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "Create or overwrite a file with UTF-8 encoding.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Target file path."},
                    "content": {"type": "string", "description": "Full file content to write."},
                    "overwrite": {"type": "boolean", "description": "Whether to overwrite if file exists (default: true)."}
                },
                "required": ["path", "content"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "edit_file",
            "description": "Perform an exact substring replacement in a file.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Target file path."},
                    "target": {"type": "string", "description": "Exact text to find and replace."},
                    "replacement": {"type": "string", "description": "New replacement text."}
                },
                "required": ["path", "target", "replacement"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "run_command",
            "description": "Execute a shell command in the current workspace. Supports synchronous execution or background daemon tasks.",
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string", "description": "The command line string to execute."},
                    "background": {"type": "boolean", "description": "Set to true for long-running daemon processes, dev servers, or slow tests. Returns immediately with a task ID."}
                },
                "required": ["command"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "manage_task",
            "description": "Manage background processes started with run_command(background=True): list active tasks, check status, inspect recent logs, or kill a task.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["list", "status", "logs", "kill"],
                        "description": "Action to perform: 'list', 'status', 'logs', or 'kill'."
                    },
                    "task_id": {
                        "type": "string",
                        "description": "Task ID to inspect or kill (e.g. 'task_001'). Required for status, logs, kill."
                    },
                    "tail": {
                        "type": "integer",
                        "description": "Number of trailing log lines to return (default: 30)."
                    }
                },
                "required": ["action"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "git_diff",
            "description": "Inspect uncommitted code changes and diffs in the workspace or for a specific file against git HEAD.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Optional file path to inspect specific changes."},
                    "staged": {"type": "boolean", "description": "Inspect staged changes (--staged) instead of working tree."}
                }
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "list_dir",
            "description": "List files and subdirectories in a directory path.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Directory path (default: '.')."}
                }
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "invoke_subagent",
            "description": "Delegate a research, code-search, log-analysis, or multi-file inspection task to a fast, read-only sub-agent powered by Qwen 27B (300+ tok/s, 0 credits). Keeps parent context clean and returns a concise, distilled report.",
            "parameters": {
                "type": "object",
                "properties": {
                    "task": {
                        "type": "string",
                        "description": "Clear and specific task or research question for the sub-agent."
                    },
                    "role": {
                        "type": "string",
                        "description": "Short 2-3 word role title (e.g., 'Code Auditor', 'Log Investigator', 'Config Searcher'). Default: 'Research Specialist'."
                    }
                },
                "required": ["task"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "search_web",
            "description": "Search DuckDuckGo for live API documentation, syntax examples, error solutions, or library specifications.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Search keywords or question."},
                    "max_results": {"type": "integer", "description": "Maximum number of search results (default: 5)."}
                },
                "required": ["query"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "fetch_url",
            "description": "Fetch a web page or online documentation URL, strip HTML boilerplate, and return clean text.",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "Full HTTP or HTTPS URL to fetch."},
                    "max_length": {"type": "integer", "description": "Max character length (default: 4000)."}
                },
                "required": ["url"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "search_files",
            "description": "Fast regex search across workspace files. Returns matching file paths and line numbers without full file reads.",
            "parameters": {
                "type": "object",
                "properties": {
                    "pattern": {"type": "string", "description": "Regex pattern to search for."},
                    "path": {"type": "string", "description": "Search directory path (default: '.')."},
                    "max_matches": {"type": "integer", "description": "Max matching lines (default: 30)."}
                },
                "required": ["pattern"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "github",
            "description": "Interact with GitHub issues and pull requests via GitHub CLI (create_issue, list_issues, view_issue, create_pr, list_prs).",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["create_issue", "list_issues", "view_issue", "create_pr", "list_prs"], "description": "GitHub action to perform."},
                    "title": {"type": "string", "description": "Title for issue or PR."},
                    "body": {"type": "string", "description": "Body/description content."},
                    "label": {"type": "string", "description": "Issue label (e.g. 'bug', 'enhancement')."},
                    "issue_id": {"type": "string", "description": "Issue number to view (e.g. '70')."},
                    "limit": {"type": "integer", "description": "Max number of items to return (default: 10)."},
                    "state": {"type": "string", "enum": ["open", "closed", "all"], "description": "Filter by state."}
                },
                "required": ["action"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "obsidian_write",
            "description": "Record project summaries, notes, or architectural decisions directly into Obsidian Vault (~/ObsidianVault/AI-Hafıza).",
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string", "description": "Note title or filename (e.g. 'agx-antigravity-asistan.md')."},
                    "content": {"type": "string", "description": "Markdown content to write or append."},
                    "mode": {"type": "string", "enum": ["append", "overwrite"], "description": "Whether to append to existing note or overwrite (default: 'append')."},
                    "folder": {"type": "string", "description": "Subfolder within ObsidianVault (default: 'AI-Hafıza')."}
                },
                "required": ["title", "content"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "update_steps",
            "description": "Display and update a live multi-step progress checklist above the prompt (auto-hides once all steps finish).",
            "parameters": {
                "type": "object",
                "properties": {
                    "steps": {
                        "type": "array",
                        "description": "Ordered list of up to 12 checklist steps.",
                        "items": {
                            "type": "object",
                            "properties": {
                                "title": {"type": "string", "description": "Short imperative step title (2-6 words)."},
                                "status": {"type": "string", "enum": ["pending", "in_progress", "done", "skipped", "failed"]}
                            },
                            "required": ["title", "status"]
                        }
                    }
                },
                "required": ["steps"]
            }
        }
    }
]

def tool_update_steps(steps: List[Dict[str, Any]], agent: Optional[Any] = None) -> str:
    """Validates and updates the live multi-step checklist on the active agent."""
    valid_statuses = {"pending", "in_progress", "done", "skipped", "failed"}
    cleaned: List[Dict[str, str]] = []
    for item in (steps or [])[:12]:
        if isinstance(item, dict):
            title = str(item.get("title", "")).strip()
            status = str(item.get("status", "pending")).strip().lower()
            if status not in valid_statuses:
                status = "pending"
            if title:
                cleaned.append({"title": title, "status": status})

    if agent is not None:
        agent.active_steps = cleaned
        try:
            from agx.ui import _invalidate_active_prompt_app
            _invalidate_active_prompt_app()
        except Exception:
            pass

    done_count = sum(1 for s in cleaned if s["status"] in ("done", "skipped"))
    return f"Updated checklist: {done_count}/{len(cleaned)} steps done."

def execute_tool(
    name: str,
    arguments: dict,
    router: Optional[Any] = None,
    workspace: str = ".",
    on_progress: Optional[Callable[[str], None]] = None,
    agent: Optional[Any] = None
) -> str:
    """Dispatches a tool call by name with validated arguments."""
    if not isinstance(arguments, dict):
        return f"Error: Invalid arguments for tool '{name}'; expected an object."

    required_str_args = {
        "read_file": "path",
        "write_file": "path",
        "edit_file": "path",
        "run_command": "command",
        "search_files": "pattern",
        "fetch_url": "url",
        "obsidian_write": "title",
    }
    req_key = required_str_args.get(name)
    if req_key is not None:
        val = arguments.get(req_key)
        if not isinstance(val, str) or not val.strip():
            return f"Error: Tool '{name}' requires a non-empty string argument '{req_key}'."

    try:
        if isinstance(name, str) and name.startswith("mcp__"):
            from agx.mcp_client import MCP_MANAGER
            return MCP_MANAGER.call_tool(name, arguments)
        if name == "read_file":
            kwargs = {
                "path": arguments.get("path"),
                "start_line": arguments.get("start_line"),
                "end_line": arguments.get("end_line"),
            }
            if workspace and workspace != ".":
                kwargs["workspace"] = workspace
            return tool_read_file(**kwargs)
        elif name == "write_file":
            kwargs = {
                "path": arguments.get("path"),
                "content": arguments.get("content", ""),
                "overwrite": arguments.get("overwrite", True),
            }
            if workspace and workspace != ".":
                kwargs["workspace"] = workspace
            return tool_write_file(**kwargs)
        elif name == "edit_file":
            kwargs = {
                "path": arguments.get("path"),
                "target": arguments.get("target", ""),
                "replacement": arguments.get("replacement", ""),
            }
            if workspace and workspace != ".":
                kwargs["workspace"] = workspace
            return tool_edit_file(**kwargs)
        elif name == "run_command":
            cmd_args = {"command": arguments.get("command", "")}
            if "timeout" in arguments:
                cmd_args["timeout"] = arguments["timeout"]
            if "background" in arguments:
                cmd_args["background"] = arguments["background"]
            if "cwd" in arguments:
                cmd_args["cwd"] = arguments["cwd"]
            elif workspace and workspace != ".":
                try:
                    if Path(workspace).resolve() != Path.cwd().resolve():
                        cmd_args["cwd"] = workspace
                except Exception:
                    cmd_args["cwd"] = workspace
            return tool_run_command(**cmd_args)
        elif name == "manage_task":
            return tool_manage_task(
                action=arguments.get("action", "list"),
                task_id=arguments.get("task_id"),
                tail=arguments.get("tail", 30)
            )
        elif name == "git_diff":
            return tool_git_diff(
                path=arguments.get("path"),
                staged=arguments.get("staged", False),
                workspace=workspace
            )
        elif name == "list_dir":
            raw_path = arguments.get("path")
            norm_path = raw_path.strip() if isinstance(raw_path, str) and raw_path.strip() else "."
            kwargs = {"path": norm_path}
            if workspace and workspace != ".":
                kwargs["workspace"] = workspace
            return tool_list_dir(**kwargs)
        elif name == "search_web":
            return tool_search_web(
                query=arguments.get("query", ""),
                max_results=arguments.get("max_results", 5)
            )
        elif name == "fetch_url":
            return tool_fetch_url(
                url=arguments.get("url", ""),
                max_length=arguments.get("max_length", 4000)
            )
        elif name == "search_files":
            raw_path = arguments.get("path")
            has_explicit_path = isinstance(raw_path, str) and bool(raw_path.strip())
            kwargs = {
                "pattern": arguments.get("pattern", ""),
                "path": raw_path.strip() if has_explicit_path else (workspace or "."),
                "max_matches": arguments.get("max_matches", 30)
            }
            if workspace and workspace != ".":
                try:
                    if Path(workspace).resolve() != Path.cwd().resolve():
                        kwargs["workspace"] = workspace
                        if not has_explicit_path:
                            kwargs["path"] = "."
                except Exception:
                    kwargs["workspace"] = workspace
                    if not has_explicit_path:
                        kwargs["path"] = "."
            return tool_search_files(**kwargs)
        elif name == "invoke_subagent":
            from agx.subagent import run_subagent
            return run_subagent(
                task=arguments.get("task", ""),
                role=arguments.get("role", "Research Specialist"),
                router=router,
                workspace=workspace,
                on_progress=on_progress
            )
        elif name == "github":
            gh_kwargs = {
                k: v for k, v in arguments.items()
                if k in ("title", "body", "label", "issue_id", "number", "limit", "state", "draft")
            }
            if workspace and workspace != ".":
                gh_kwargs["cwd"] = workspace
            return tool_github(action=arguments.get("action", ""), **gh_kwargs)
        elif name == "obsidian_write":
            return tool_obsidian_write(
                title=arguments.get("title", ""),
                content=arguments.get("content", ""),
                mode=arguments.get("mode", "append"),
                folder=arguments.get("folder", "AI-Hafıza")
            )
        elif name == "update_steps":
            return tool_update_steps(steps=arguments.get("steps", []), agent=agent)
        else:
            return f"Error: Unknown tool '{name}'."
    except Exception as e:
        return f"Tool execution exception: {e}"
