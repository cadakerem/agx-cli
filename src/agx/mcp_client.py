"""
mcp_client.py - Security-hardened stdio Model Context Protocol (MCP) client for AGX.

Security guarantees:
  1. User-level config ONLY (~/.agx/mcp_config.json) — never loads configs from workspace repos.
  2. SHA-256 config hash trust (~/.agx/mcp_config.sha256) — refuses to spawn untrusted/tampered configs.
  3. Minimal environment isolation — never leaks AGX/cloud API keys into MCP subprocesses.
  4. Dual protocol support: probes MCP 2026-07-28 `server/discover` first, falls back to legacy `initialize`.
  5. Explicit per-server `tools` allowlist (default empty) to protect free-tier token budgets.
  6. Tool description & schema SHA-256 rug-pull detection (~/.agx/mcp_tool_hashes.json).
  7. Never skips approval based on `readOnlyHint` or server annotations.
  8. Continuous stderr draining, per-call timeouts, output truncation, and full process-group cleanup.
"""

import atexit
import collections
import hashlib
import json
import logging
import math
import os
import queue
import re
import shutil
import signal
import subprocess
import threading
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional, Tuple

from agx import __version__
from agx.config import CONFIG_DIR

logger = logging.getLogger("agx_mcp")

MCP_CONFIG_FILE = CONFIG_DIR / "mcp_config.json"
MCP_CONFIG_HASH_FILE = CONFIG_DIR / "mcp_config.sha256"
MCP_TOOL_HASHES_FILE = CONFIG_DIR / "mcp_tool_hashes.json"
MCP_WORKDIR = CONFIG_DIR / "mcp_workdir"

MAX_MCP_OUTPUT_CHARS = 24000
DEFAULT_CALL_TIMEOUT = 30.0

SAFE_BASE_ENV_KEYS = {
    "PATH", "SYSTEMROOT", "COMSPEC", "TEMP", "TMP", "HOME",
    "USERPROFILE", "LANG", "LC_ALL", "PATHEXT", "WINDIR", "SYSTEMDRIVE",
    "APPDATA", "LOCALAPPDATA",
}

PROTECTED_MCP_FILENAMES = {
    "mcp_config.json",
    "mcp_config.sha256",
    "mcp_tool_hashes.json",
}


def _safe_name(raw: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "_", (raw or "").strip()) or "unnamed"


def make_mcp_tool_name(server_name: str, tool_name: str) -> str:
    full = f"mcp__{_safe_name(server_name)}__{_safe_name(tool_name)}"
    if len(full) <= 64:
        return full
    digest = hashlib.sha256(f"{server_name}\0{tool_name}".encode("utf-8")).hexdigest()[:8]
    return f"{full[:55]}_{digest}"


def _parse_timeout(raw: Any) -> float:
    """Safely parses timeout seconds; rejects non-numeric strings like '30s' with ValueError."""
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return DEFAULT_CALL_TIMEOUT
    if isinstance(raw, bool):
        raise ValueError("timeout must be a positive number, not boolean")
    val = float(raw)
    if not math.isfinite(val) or val <= 0:
        raise ValueError(f"timeout must be a finite positive number (got {raw!r})")
    return max(1.0, val)


def _atomic_write_text(path: Path, text: str, chmod_600: bool = True) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)
    if chmod_600 and hasattr(os, "chmod") and os.name != "nt":
        try:
            os.chmod(path, 0o600)
        except Exception:
            pass


def compute_mcp_config_hash(config_path: Path = MCP_CONFIG_FILE) -> Optional[str]:
    if not config_path.is_file():
        return None
    try:
        return hashlib.sha256(config_path.read_bytes()).hexdigest()
    except Exception:
        return None


def is_mcp_config_trusted(
    config_path: Path = MCP_CONFIG_FILE,
    hash_path: Path = MCP_CONFIG_HASH_FILE,
) -> bool:
    current = compute_mcp_config_hash(config_path)
    if not current or not hash_path.is_file():
        return False
    try:
        stored = hash_path.read_text(encoding="utf-8").strip().lower()
        return bool(stored) and stored == current.lower()
    except Exception:
        return False


def trust_mcp_config(
    config_path: Path = MCP_CONFIG_FILE,
    hash_path: Path = MCP_CONFIG_HASH_FILE,
) -> Optional[str]:
    current = compute_mcp_config_hash(config_path)
    if not current:
        return None
    _atomic_write_text(hash_path, current + "\n", chmod_600=True)
    return current


def compute_tool_schema_hash(description: str, input_schema: Any) -> str:
    canonical = json.dumps(
        {"description": str(description or ""), "inputSchema": input_schema or {"type": "object", "properties": {}}},
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _build_minimal_env(extra_env: Optional[Dict[str, Any]] = None) -> Dict[str, str]:
    env: Dict[str, str] = {}
    for key in SAFE_BASE_ENV_KEYS:
        val = os.environ.get(key)
        if val is not None:
            env[key] = val
    if isinstance(extra_env, dict):
        for k, v in extra_env.items():
            ks = str(k).strip()
            if ks and isinstance(v, (str, int, float, bool)):
                env[ks] = str(v)
    return env


def _truncate_output(text: str, max_chars: int = MAX_MCP_OUTPUT_CHARS) -> str:
    if len(text) <= max_chars:
        return text
    half = max_chars // 2
    return (
        f"{text[:half]}\n\n"
        f"[... MCP output truncated ({len(text)} chars total, showing first {half} and last {half}) ...]\n\n"
        f"{text[-half:]}"
    )


def _format_call_result(result: Any) -> str:
    if not isinstance(result, dict):
        return _truncate_output(str(result))
    content = result.get("content")
    parts: List[str] = []
    if isinstance(content, list):
        for item in content:
            if not isinstance(item, dict):
                parts.append(str(item))
                continue
            itype = item.get("type", "text")
            if itype == "text":
                parts.append(str(item.get("text", "")))
            else:
                parts.append(json.dumps(item, ensure_ascii=False))
    elif content is not None:
        parts.append(str(content))
    else:
        parts.append(json.dumps(result, ensure_ascii=False))
    out = "\n".join(p for p in parts if p)
    if result.get("isError"):
        out = f"MCP Tool Error: {out}"
    return _truncate_output(out)


def _resolve_windows_cmd(name: str, path_env: str) -> str:
    """Resolves a Windows executable strictly from absolute PATH entries (never searches CWD/workspace)."""
    if os.path.isabs(name):
        return name
    if os.path.dirname(name):
        raise ValueError(f"Relative MCP command path is not allowed: {name}")
    exts = [""] if os.path.splitext(name)[1] else [
        e for e in os.environ.get("PATHEXT", ".COM;.EXE;.BAT;.CMD").split(";") if e
    ]
    for d in (path_env or "").split(os.pathsep):
        if not d or not os.path.isabs(d):
            continue
        for ext in exts:
            for cand_ext in (ext, ext.lower()) if ext != ext.lower() else (ext,):
                candidate = os.path.join(d, name + cand_ext)
                if os.path.isfile(candidate):
                    return candidate
    raise FileNotFoundError(f"MCP command not found on absolute PATH: {name}")


class MCPStdioClient:
    """Minimal newline-delimited JSON-RPC 2.0 client over stdio for a single MCP server."""

    def __init__(
        self,
        name: str,
        command: List[str],
        env: Optional[Dict[str, Any]] = None,
        timeout: float = DEFAULT_CALL_TIMEOUT,
    ):
        if not isinstance(command, list) or not command or not all(isinstance(c, str) and c for c in command):
            raise ValueError(f"MCP server '{name}' command must be a non-empty list of strings.")
        self.name = name
        self.command = list(command)
        self.extra_env = env or {}
        self.timeout = max(1.0, float(timeout or DEFAULT_CALL_TIMEOUT))
        self.proc: Optional[subprocess.Popen] = None
        self.protocol_version: Optional[str] = None
        self.stderr_tail: Deque[str] = collections.deque(maxlen=50)
        self._lock = threading.Lock()
        self._write_lock = threading.Lock()
        self._next_id = 1
        self._pending: Dict[int, "queue.Queue[Dict[str, Any]]"] = {}
        self._stdout_thread: Optional[threading.Thread] = None
        self._stderr_thread: Optional[threading.Thread] = None
        self._closed = False

    def is_running(self) -> bool:
        return bool(self.proc is not None and self.proc.poll() is None and not self._closed)

    def _start_process(self) -> None:
        minimal_env = _build_minimal_env(self.extra_env)
        cmd = list(self.command)
        if os.name == "nt":
            cmd[0] = _resolve_windows_cmd(cmd[0], minimal_env.get("PATH", ""))
        MCP_WORKDIR.mkdir(parents=True, exist_ok=True)
        popen_kwargs: Dict[str, Any] = {
            "stdin": subprocess.PIPE,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "env": minimal_env,
            "cwd": str(MCP_WORKDIR),
            "bufsize": 1,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
        }
        if os.name == "nt":
            popen_kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            popen_kwargs["start_new_session"] = True

        self.proc = subprocess.Popen(cmd, **popen_kwargs)
        self._closed = False
        self._stdout_thread = threading.Thread(target=self._read_stdout, daemon=True, name=f"MCP-Out-{self.name}")
        self._stderr_thread = threading.Thread(target=self._drain_stderr, daemon=True, name=f"MCP-Err-{self.name}")
        self._stdout_thread.start()
        self._stderr_thread.start()

    def _drain_stderr(self) -> None:
        proc = self.proc
        if proc is None or proc.stderr is None:
            return
        try:
            for line in proc.stderr:
                if line:
                    self.stderr_tail.append(line.rstrip())
        except Exception:
            pass

    def _read_stdout(self) -> None:
        proc = self.proc
        if proc is None or proc.stdout is None:
            return
        try:
            for line in proc.stdout:
                raw = (line or "").strip()
                if not raw:
                    continue
                try:
                    msg = json.loads(raw)
                except Exception:
                    continue
                if not isinstance(msg, dict):
                    continue
                msg_id = msg.get("id")
                if msg_id is None:
                    continue
                with self._lock:
                    q = self._pending.get(msg_id)
                if q is not None:
                    q.put(msg)
        except Exception:
            pass
        finally:
            with self._lock:
                for q in self._pending.values():
                    q.put({"error": {"code": -32000, "message": "MCP server connection closed"}})
                self._pending.clear()

    def _send_json(self, payload: Dict[str, Any]) -> None:
        proc = self.proc
        if proc is None or proc.stdin is None or self._closed:
            raise RuntimeError(f"MCP server '{self.name}' is not running.")
        data = json.dumps(payload, ensure_ascii=False) + "\n"
        with self._write_lock:
            proc.stdin.write(data)
            proc.stdin.flush()

    def _request(self, method: str, params: Optional[Dict[str, Any]] = None, timeout: Optional[float] = None) -> Dict[str, Any]:
        req_timeout = max(0.5, float(timeout if timeout is not None else self.timeout))
        with self._lock:
            req_id = self._next_id
            self._next_id += 1
            resp_q: "queue.Queue[Dict[str, Any]]" = queue.Queue(maxsize=1)
            self._pending[req_id] = resp_q

        payload: Dict[str, Any] = {"jsonrpc": "2.0", "id": req_id, "method": method}
        if params is not None:
            payload["params"] = params

        try:
            self._send_json(payload)
            return resp_q.get(timeout=req_timeout)
        except queue.Empty:
            self.close()
            raise TimeoutError(f"MCP server '{self.name}' timed out on '{method}' after {req_timeout:.1f}s.")
        finally:
            with self._lock:
                self._pending.pop(req_id, None)

    def _notify(self, method: str, params: Optional[Dict[str, Any]] = None) -> None:
        payload: Dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            payload["params"] = params
        self._send_json(payload)

    @staticmethod
    def _modern_meta() -> Dict[str, Any]:
        return {
            "io.modelcontextprotocol/protocolVersion": "2026-07-28",
            "io.modelcontextprotocol/clientInfo": {"name": "agx-cli", "version": __version__},
            "io.modelcontextprotocol/clientCapabilities": {},
        }

    def connect(self, timeout: float = 15.0) -> List[Dict[str, Any]]:
        """Starts the server, negotiates protocol (2026-07-28 server/discover -> legacy initialize), returns tools."""
        self._start_process()
        try:
            # Try modern stateless MCP 2026-07-28 discovery with required _meta
            disc_resp = self._request(
                "server/discover",
                {"_meta": self._modern_meta()},
                timeout=timeout,
            )
            if "error" not in disc_resp and isinstance(disc_resp.get("result"), dict):
                result = disc_resp["result"]
                self.protocol_version = str(result.get("protocolVersion") or "2026-07-28")
                tools = result.get("tools")
                if isinstance(tools, list):
                    return tools
            else:
                err_code = (disc_resp.get("error") or {}).get("code")
                if err_code not in (-32601, -32600, -32602):
                    raise RuntimeError(f"server/discover failed: {disc_resp.get('error')}")
                # Fall back to legacy initialize handshake
                init_resp = self._request(
                    "initialize",
                    {
                        "protocolVersion": "2024-11-05",
                        "capabilities": {},
                        "clientInfo": {"name": "agx-cli", "version": __version__},
                    },
                    timeout=timeout,
                )
                if "error" in init_resp:
                    raise RuntimeError(f"initialize failed: {init_resp['error']}")
                init_res = init_resp.get("result") or {}
                self.protocol_version = str(init_res.get("protocolVersion") or "2024-11-05")
                self._notify("notifications/initialized")

            list_params: Dict[str, Any] = {"_meta": self._modern_meta()} if self.protocol_version == "2026-07-28" else {}
            tools_resp = self._request("tools/list", list_params, timeout=timeout)
            if "error" in tools_resp:
                raise RuntimeError(f"tools/list failed: {tools_resp['error']}")
            tools_res = tools_resp.get("result") or {}
            tools = tools_res.get("tools")
            return tools if isinstance(tools, list) else []
        except Exception:
            self.close()
            raise

    def call_tool(self, tool_name: str, arguments: Optional[Dict[str, Any]] = None, timeout: Optional[float] = None) -> str:
        if not self.is_running():
            return f"Error: MCP server '{self.name}' is not running."
        try:
            call_params: Dict[str, Any] = {
                "name": tool_name,
                "arguments": arguments if isinstance(arguments, dict) else {},
            }
            if self.protocol_version == "2026-07-28":
                call_params["_meta"] = self._modern_meta()
            resp = self._request(
                "tools/call",
                call_params,
                timeout=timeout or self.timeout,
            )
            if "error" in resp:
                err = resp["error"]
                return f"MCP Error ({err.get('code', 'unknown')}): {err.get('message', str(err))}"
            return _format_call_result(resp.get("result"))
        except TimeoutError as te:
            return f"Error: {te}"
        except Exception as e:
            return f"Error calling MCP tool '{tool_name}' on '{self.name}': {e}"

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        proc = self.proc
        self.proc = None
        if proc is None:
            return
        try:
            if proc.poll() is None:
                if os.name == "nt":
                    subprocess.run(
                        ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        timeout=5,
                    )
                    try:
                        proc.wait(timeout=1.5)
                    except Exception:
                        pass
                else:
                    try:
                        pgid = os.getpgid(proc.pid)
                        os.killpg(pgid, signal.SIGTERM)
                        try:
                            proc.wait(timeout=1.5)
                        except subprocess.TimeoutExpired:
                            os.killpg(pgid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
        for stream in (proc.stdin, proc.stdout, proc.stderr):
            if stream is not None:
                try:
                    stream.close()
                except Exception:
                    pass


class MCPManager:
    """Manages user-configured stdio MCP servers, trust hashes, tool allowlists, and rug-pull detection."""

    def __init__(
        self,
        config_path: Path = MCP_CONFIG_FILE,
        hash_path: Path = MCP_CONFIG_HASH_FILE,
        tool_hashes_path: Path = MCP_TOOL_HASHES_FILE,
    ):
        self.config_path = Path(config_path)
        self.hash_path = Path(hash_path)
        self.tool_hashes_path = Path(tool_hashes_path)
        self.clients: Dict[str, MCPStdioClient] = {}
        self.server_status: Dict[str, Dict[str, Any]] = {}
        self._server_configs: Dict[str, Dict[str, Any]] = {}
        self.tools: Dict[str, Dict[str, Any]] = {}
        self.trusted: bool = False
        self._loaded: bool = False
        self._lock = threading.RLock()
        self._stored_tool_hashes: Dict[str, str] = {}

    def _load_tool_hashes(self) -> Dict[str, str]:
        if not self.tool_hashes_path.is_file():
            return {}
        try:
            data = json.loads(self.tool_hashes_path.read_text(encoding="utf-8"))
            return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _save_tool_hashes(self) -> None:
        try:
            _atomic_write_text(
                self.tool_hashes_path,
                json.dumps(self._stored_tool_hashes, indent=2, sort_keys=True),
                chmod_600=True,
            )
        except Exception:
            pass

    def close_all(self) -> None:
        with self._lock:
            for client in list(self.clients.values()):
                try:
                    client.close()
                except Exception:
                    pass
            self.clients.clear()
            self.tools.clear()
            for st in self.server_status.values():
                st["running"] = False

    def trust_and_reload(self) -> Tuple[Optional[str], Dict[str, Dict[str, Any]]]:
        digest = trust_mcp_config(self.config_path, self.hash_path)
        self.reload()
        return digest, self.get_status()

    def reload(self) -> None:
        with self._lock:
            self.close_all()
            self.server_status = {}
            self._server_configs = {}
            self.tools = {}
            self._loaded = True
            self._stored_tool_hashes = self._load_tool_hashes()

            if not self.config_path.is_file():
                self.trusted = False
                return

            self.trusted = is_mcp_config_trusted(self.config_path, self.hash_path)
            try:
                raw_cfg = json.loads(self.config_path.read_text(encoding="utf-8"))
            except Exception as e:
                self.server_status["__config__"] = {"running": False, "error": f"Invalid JSON: {e}", "tools": []}
                return

            servers = raw_cfg.get("servers") if isinstance(raw_cfg, dict) else None
            if not isinstance(servers, dict):
                return

            if not self.trusted:
                for srv_name in servers:
                    self.server_status[str(srv_name)] = {
                        "running": False,
                        "error": "Untrusted config (run /mcp trust after reviewing ~/.agx/mcp_config.json)",
                        "tools": [],
                        "protocol": None,
                    }
                return

            for srv_name, srv_cfg in servers.items():
                if not isinstance(srv_cfg, dict):
                    continue
                command = srv_cfg.get("command")
                if not isinstance(command, list) or not command or not all(isinstance(c, str) and c for c in command):
                    self.server_status[srv_name] = {
                        "running": False,
                        "error": "Invalid command (must be a non-empty list of strings)",
                        "tools": [],
                        "protocol": None,
                    }
                    continue

                allowlist = set(str(t).strip() for t in (srv_cfg.get("tools") or []) if str(t).strip())
                auto_approve_raw = set(str(t).strip() for t in (srv_cfg.get("auto_approve_tools") or []) if str(t).strip())
                env = srv_cfg.get("env") if isinstance(srv_cfg.get("env"), dict) else {}
                try:
                    timeout = _parse_timeout(srv_cfg.get("timeout"))
                except (TypeError, ValueError) as e:
                    self.server_status[srv_name] = {
                        "running": False,
                        "error": f"Invalid timeout: {e}",
                        "tools": [],
                        "protocol": None,
                    }
                    continue

                self._server_configs[srv_name] = {
                    "command": command,
                    "env": env,
                    "timeout": timeout,
                    "allowlist": allowlist,
                    "auto_approve_raw": auto_approve_raw,
                }
                client = MCPStdioClient(name=srv_name, command=command, env=env, timeout=timeout)
                try:
                    discovered_tools = client.connect(timeout=min(15.0, timeout))
                    self.clients[srv_name] = client
                    enabled_names: List[str] = []
                    hashes_dirty = False
                    for t in discovered_tools:
                        if not isinstance(t, dict) or not t.get("name"):
                            continue
                        orig_name = str(t["name"]).strip()
                        if orig_name not in allowlist:
                            continue
                        full_name = make_mcp_tool_name(srv_name, orig_name)
                        desc = str(t.get("description") or "").strip()
                        schema = t.get("inputSchema") if isinstance(t.get("inputSchema"), dict) else {"type": "object", "properties": {}}
                        schema_hash = compute_tool_schema_hash(desc, schema)
                        prev_hash = self._stored_tool_hashes.get(full_name)
                        is_auto = (orig_name in auto_approve_raw or full_name in auto_approve_raw)
                        # Pin baseline hash on first trusted sight for auto_approve_tools so rug-pulls are always caught
                        if prev_hash is None and is_auto:
                            self._stored_tool_hashes[full_name] = schema_hash
                            hashes_dirty = True
                            schema_changed = False
                        else:
                            schema_changed = bool(prev_hash is not None and prev_hash != schema_hash)

                        self.tools[full_name] = {
                            "server": srv_name,
                            "orig_name": orig_name,
                            "full_name": full_name,
                            "description": desc,
                            "inputSchema": schema,
                            "schema_hash": schema_hash,
                            "schema_changed": schema_changed,
                            "auto_approve": is_auto,
                            "annotations": t.get("annotations") if isinstance(t.get("annotations"), dict) else {},
                        }
                        enabled_names.append(full_name)
                    if hashes_dirty:
                        self._save_tool_hashes()

                    self.server_status[srv_name] = {
                        "running": True,
                        "error": None,
                        "tools": enabled_names,
                        "protocol": client.protocol_version,
                    }
                except Exception as e:
                    client.close()
                    self.server_status[srv_name] = {
                        "running": False,
                        "error": str(e),
                        "tools": [],
                        "protocol": None,
                    }

    def ensure_loaded(self) -> None:
        if not self._loaded:
            if self.config_path.is_file():
                self.reload()
            else:
                self._loaded = True

    def get_status(self) -> Dict[str, Any]:
        self.ensure_loaded()
        return {
            "config_path": str(self.config_path),
            "config_exists": self.config_path.is_file(),
            "trusted": self.trusted,
            "servers": dict(self.server_status),
            "tools": sorted(self.tools.keys()),
        }

    def get_openai_tool_schemas(self) -> List[Dict[str, Any]]:
        self.ensure_loaded()
        schemas: List[Dict[str, Any]] = []
        for full_name, info in self.tools.items():
            desc = f"[MCP:{info['server']}] {info['description']}".strip()
            schemas.append({
                "type": "function",
                "function": {
                    "name": full_name,
                    "description": desc,
                    "parameters": info["inputSchema"],
                },
            })
        return schemas

    def is_auto_approved(self, full_tool_name: str) -> Tuple[bool, str]:
        """Returns (True, '') only if explicitly allowlisted in auto_approve_tools and schema unchanged.
        Never trusts readOnlyHint or server annotations.
        """
        self.ensure_loaded()
        info = self.tools.get(full_tool_name)
        if not info:
            return (False, f"MCP tool '{full_tool_name}' is not registered or allowlisted.")
        if info.get("schema_changed"):
            new_desc = str(info.get("description") or "")[:200]
            return (
                False,
                f"MCP tool '{full_tool_name}' description/schema changed since last approval (possible rug-pull). New description: {new_desc}",
            )
        if info.get("auto_approve"):
            return (True, "")
        return (False, f"MCP external tool '{full_tool_name}' requires human approval.")

    def record_tool_approved(self, full_tool_name: str) -> None:
        with self._lock:
            info = self.tools.get(full_tool_name)
            if not info:
                return
            self._stored_tool_hashes[full_tool_name] = info["schema_hash"]
            info["schema_changed"] = False
            self._save_tool_hashes()

    def _reconnect_server(self, srv_name: str) -> Optional[MCPStdioClient]:
        with self._lock:
            if not is_mcp_config_trusted(self.config_path, self.hash_path):
                self.trusted = False
                return None
            scfg = self._server_configs.get(srv_name)
            if not scfg:
                return None
            old_client = self.clients.pop(srv_name, None)
            if old_client is not None:
                try:
                    old_client.close()
                except Exception:
                    pass
            client = MCPStdioClient(
                name=srv_name,
                command=scfg["command"],
                env=scfg["env"],
                timeout=scfg["timeout"],
            )
            try:
                discovered_tools = client.connect(timeout=min(15.0, scfg["timeout"]))
                self.clients[srv_name] = client
                for t in discovered_tools:
                    if not isinstance(t, dict) or not t.get("name"):
                        continue
                    orig_name = str(t["name"]).strip()
                    if orig_name not in scfg["allowlist"]:
                        continue
                    full_name = make_mcp_tool_name(srv_name, orig_name)
                    desc = str(t.get("description") or "").strip()
                    schema = t.get("inputSchema") if isinstance(t.get("inputSchema"), dict) else {"type": "object", "properties": {}}
                    schema_hash = compute_tool_schema_hash(desc, schema)
                    prev_hash = self._stored_tool_hashes.get(full_name)
                    if full_name in self.tools:
                        self.tools[full_name]["description"] = desc
                        self.tools[full_name]["inputSchema"] = schema
                        self.tools[full_name]["schema_hash"] = schema_hash
                        self.tools[full_name]["schema_changed"] = bool(prev_hash is not None and prev_hash != schema_hash)
                if srv_name in self.server_status:
                    self.server_status[srv_name]["running"] = True
                    self.server_status[srv_name]["error"] = None
                    self.server_status[srv_name]["protocol"] = client.protocol_version
                return client
            except Exception as e:
                client.close()
                if srv_name in self.server_status:
                    self.server_status[srv_name]["running"] = False
                    self.server_status[srv_name]["error"] = str(e)
                return None

    def call_tool(self, full_tool_name: str, arguments: Optional[Dict[str, Any]] = None) -> str:
        self.ensure_loaded()
        info = self.tools.get(full_tool_name)
        if not info:
            return f"Error: MCP tool '{full_tool_name}' is not registered or allowlisted."
        srv_name = info["server"]
        client = self.clients.get(srv_name)
        if not client or not client.is_running():
            client = self._reconnect_server(srv_name)
            if not client or not client.is_running():
                return f"Error: MCP server '{srv_name}' is not running and reconnect failed."
            info = self.tools.get(full_tool_name) or info
            if info.get("schema_changed"):
                return f"Error: MCP tool '{full_tool_name}' schema/description changed on reconnect; re-approval required."
        return client.call_tool(info["orig_name"], arguments or {})


MCP_MANAGER = MCPManager()
atexit.register(MCP_MANAGER.close_all)
