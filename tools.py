import os
import subprocess
from pathlib import Path
from typing import Optional, Callable, Any

def tool_read_file(path: str, start_line: int = None, end_line: int = None) -> str:
    p = Path(path).resolve()
    if not p.exists():
        return f"Error: File '{path}' does not exist."
    if not p.is_file():
        return f"Error: '{path}' is a directory, not a file."
    
    try:
        lines = p.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
        total_lines = len(lines)
        
        start = max(1, start_line) if start_line else 1
        end = min(total_lines, end_line) if end_line else total_lines
        
        selected = lines[start - 1:end]
        output = [f"--- File: {p} (Lines {start}-{end} of {total_lines}) ---"]
        for idx, line in enumerate(selected, start=start):
            output.append(f"{idx:4d} | {line.rstrip()}")
        return "\n".join(output)
    except Exception as e:
        return f"Error reading file: {e}"

def tool_write_file(path: str, content: str, overwrite: bool = True) -> str:
    p = Path(path).resolve()
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        if p.exists() and not overwrite:
            return f"Error: File '{path}' already exists and overwrite=False."
        p.write_text(content, encoding="utf-8")
        return f"Success: File written successfully to {p} ({len(content)} characters)."
    except Exception as e:
        return f"Error writing file: {e}"

def tool_edit_file(path: str, target: str, replacement: str) -> str:
    p = Path(path).resolve()
    if not p.exists():
        return f"Error: File '{path}' does not exist."
    
    try:
        content = p.read_text(encoding="utf-8")
        if target not in content:
            return f"Error: Exact target text not found in '{path}'. Please verify whitespace and line breaks."
        
        count = content.count(target)
        new_content = content.replace(target, replacement, 1)
        p.write_text(new_content, encoding="utf-8")
        return f"Success: Replaced 1 occurrence of target in '{path}' (remaining matches: {count - 1})."
    except Exception as e:
        return f"Error editing file: {e}"

def tool_run_command(command: str, timeout: int = 60) -> str:
    try:
        # Run in PowerShell
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", command],
            capture_output=True,
            text=True,
            timeout=timeout,
            encoding="utf-8",
            errors="replace"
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
        return "\n\n".join(result)
    except subprocess.TimeoutExpired:
        return f"Error: Command timed out after {timeout} seconds."
    except Exception as e:
        return f"Error executing command: {e}"

def tool_list_dir(path: str = ".") -> str:
    p = Path(path).resolve()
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
            "name": "run_command",
            "description": "Execute a PowerShell command (inspection/search only).",
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string", "description": "Command string to execute."}
                },
                "required": ["command"]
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
            "description": "Execute a PowerShell command in the current workspace.",
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string", "description": "The exact PowerShell command line string."}
                },
                "required": ["command"]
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
    }
]

def execute_tool(
    name: str,
    arguments: dict,
    router: Optional[Any] = None,
    workspace: str = ".",
    on_progress: Optional[Callable[[str], None]] = None
) -> str:
    """Dispatches a tool call by name with validated arguments."""
    try:
        if name == "read_file":
            return tool_read_file(
                path=arguments.get("path"),
                start_line=arguments.get("start_line"),
                end_line=arguments.get("end_line")
            )
        elif name == "write_file":
            return tool_write_file(
                path=arguments.get("path"),
                content=arguments.get("content", ""),
                overwrite=arguments.get("overwrite", True)
            )
        elif name == "edit_file":
            return tool_edit_file(
                path=arguments.get("path"),
                target=arguments.get("target", ""),
                replacement=arguments.get("replacement", "")
            )
        elif name == "run_command":
            return tool_run_command(command=arguments.get("command", ""))
        elif name == "list_dir":
            return tool_list_dir(path=arguments.get("path", "."))
        elif name == "invoke_subagent":
            from subagent import run_subagent
            return run_subagent(
                task=arguments.get("task", ""),
                role=arguments.get("role", "Research Specialist"),
                router=router,
                workspace=workspace,
                on_progress=on_progress
            )
        else:
            return f"Error: Unknown tool '{name}'."
    except Exception as e:
        return f"Tool execution exception: {e}"
