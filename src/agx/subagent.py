import json
import logging
import time
from pathlib import Path
from typing import Optional, Callable, Dict, Any, List
from agx.tools import tool_read_file, tool_list_dir, tool_run_command, tool_search_web, tool_fetch_url, tool_search_files, SUBAGENT_SCHEMAS
from agx.safety import ToolPolicy

logger = logging.getLogger("agx_subagent")

SUBAGENT_SYSTEM_PROMPT = """You are an AGX Sub-Agent: an ultra-fast, read-only research and investigation specialist.
Role: {role}
Workspace: {workspace}

Directives:
1. You have strictly READ-ONLY tools: 'read_file', 'list_dir', 'search_files', 'search_web', 'fetch_url'.
2. You CANNOT create, modify, delete files, or execute shell commands. Any attempts to write, edit, or run commands will fail.
3. Your purpose is to investigate, locate information, regex search files, read logs, or search online documentation for the parent agent.
4. Execute 1 to 3 targeted tool calls to gather the necessary facts, then synthesize a concise, structured final report.
5. Do NOT repeat huge verbatim file dumps; distill the exact findings, file paths, line numbers, error traces, or logic relevant to the task.
"""

def run_subagent(
    task: str,
    role: str = "Research Specialist",
    router: Optional[Any] = None,
    workspace: str = ".",
    max_iterations: int = 3,
    on_progress: Optional[Callable[[str], None]] = None
) -> str:
    """
    Executes a bounded, read-only sub-agent powered by Qwen 27B (300+ tok/s, zero credits).
    Keeps the parent agent's context clean by isolating raw file reads and tool outputs.
    """
    if router is None:
        try:
            from agx.router import LLMRouter
            router = LLMRouter(current_model="qwen/qwen3.8-27b")
        except Exception as e:
            return f"Error initializing sub-agent router: {e}"

    system_prompt = SUBAGENT_SYSTEM_PROMPT.format(role=role, workspace=workspace)
    messages: List[Dict[str, Any]] = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": task}
    ]

    policy = ToolPolicy(role="subagent", workspace=workspace)
    iteration = 0
    final_report = ""
    last_used_model = "qwen/qwen3.8-27b"
    subagent_model = "qwen/qwen3.8-27b"
    t0 = time.time()

    # Respect offline/local pin: never route sub-agent calls to cloud when parent router is pinned to Ollama
    current_pin = getattr(router, "current_model", "") or ""
    is_local_ollama = False
    if current_pin and hasattr(router, "get_provider_for_model"):
        try:
            is_local_ollama = router.get_provider_for_model(current_pin) == "ollama"
        except Exception:
            is_local_ollama = False

    while iteration < max_iterations:
        iteration += 1
        if on_progress:
            on_progress(f"Sub-Agent [{role}] thinking (Step {iteration}/{max_iterations})...")

        if is_local_ollama:
            subagent_model = current_pin
        else:
            # Optimal subagent model selection:
            # Long context / file inspection -> Gemini Flash (1M Context)
            # Fast web search / regex -> Qwen 27B / Groq 120B (300+ tok/s)
            from agx.config import load_api_keys
            keys = load_api_keys()
            subagent_model = "qwen/qwen3.8-27b"
            task_lower = task.lower()
            if (len(task) > 1000 or any(k in task_lower for k in ["read", "audit", "search_files", "large", "dosya", "codebase", "doc", "tüm"])) and keys.get("GEMINI_API_KEY"):
                subagent_model = "gemini/gemini-3.8-flash"
            elif keys.get("GROQ_API_KEY"):
                subagent_model = "qwen/qwen3.8-27b"
            elif keys.get("OPENROUTER_API_KEY"):
                subagent_model = "openrouter/nvidia/nemotron-3-ultra-550b-a55b:free"

        try:
            content, reasoning, tool_calls, used_model = router.stream_completion(
                messages=messages,
                tools=SUBAGENT_SCHEMAS,
                model_override=subagent_model
            )
            if used_model:
                last_used_model = used_model
        except Exception as e:
            logger.error(f"Sub-agent inference error on {role}: {e}")
            return f"Error: Sub-agent execution failed: {e}"

        assistant_msg: Dict[str, Any] = {"role": "assistant"}
        if content:
            assistant_msg["content"] = content
            final_report = content
        else:
            assistant_msg["content"] = None

        if tool_calls:
            tc_entries = []
            for tc in tool_calls:
                entry = {
                    "id": tc["id"],
                    "type": "function",
                    "function": {
                        "name": tc["name"],
                        "arguments": json.dumps(tc["arguments"])
                    }
                }
                if tc.get("extra_content") is not None:
                    entry["extra_content"] = tc["extra_content"]
                tc_entries.append(entry)
            assistant_msg["tool_calls"] = tc_entries
            messages.append(assistant_msg)

            for tc in tool_calls:
                name = tc["name"]
                args = tc["arguments"]
                call_id = tc["id"]

                if on_progress:
                    preview = str(args.get("path") or args.get("command") or "")[:45]
                    on_progress(f"Sub-Agent [{role}] {name}: {preview}")

                use_ws = bool(workspace and workspace != ".")
                if use_ws:
                    try:
                        use_ws = Path(workspace).resolve() != Path.cwd().resolve()
                    except Exception:
                        use_ws = True

                decision, _risk, reason = policy.check(name, args)
                if decision != "allow":
                    res = f"Error: {reason}"
                elif name == "read_file":
                    rf_kwargs = {
                        "path": args.get("path"),
                        "start_line": args.get("start_line"),
                        "end_line": args.get("end_line"),
                    }
                    if use_ws:
                        rf_kwargs["workspace"] = workspace
                    res = tool_read_file(**rf_kwargs)
                elif name == "list_dir":
                    ld_kwargs = {"path": args.get("path", ".")}
                    if use_ws:
                        ld_kwargs["workspace"] = workspace
                    res = tool_list_dir(**ld_kwargs)
                elif name == "search_web":
                    res = tool_search_web(query=args.get("query", ""), max_results=args.get("max_results", 5))
                elif name == "fetch_url":
                    res = tool_fetch_url(url=args.get("url", ""), max_length=args.get("max_length", 4000))
                elif name == "search_files":
                    sf_kwargs = {
                        "pattern": args.get("pattern", ""),
                        "path": args.get("path", "." if use_ws else workspace),
                        "max_matches": args.get("max_matches", 30),
                    }
                    if use_ws:
                        sf_kwargs["workspace"] = workspace
                    res = tool_search_files(**sf_kwargs)
                else:
                    res = f"Error: Tool '{name}' is strictly disallowed for read-only sub-agents."

                messages.append({
                    "role": "tool",
                    "tool_call_id": call_id,
                    "name": name,
                    "content": str(res)
                })
        else:
            messages.append(assistant_msg)
            break

    if not final_report.strip() and messages and messages[-1].get("role") == "tool":
        try:
            messages.append({
                "role": "user",
                "content": "Synthesize a concise final report from the tool outputs above."
            })
            synth_content, _, _, synth_model = router.stream_completion(
                messages=messages,
                tools=[],
                model_override=subagent_model
            )
            if synth_model:
                last_used_model = synth_model
            if synth_content and synth_content.strip():
                final_report = synth_content
        except Exception as e:
            logger.warning(f"Sub-agent final synthesis failed for {role}: {e}")

    elapsed = time.time() - t0
    if not final_report.strip():
        final_report = "Sub-agent completed investigation without producing a final text summary."

    m_lower = (last_used_model or "").lower()
    if "qwen" in m_lower:
        model_label = "Qwen 27B"
    elif "gemini" in m_lower:
        model_label = "Gemini 3.8 Flash"
    else:
        model_label = last_used_model

    return (
        f"### 🤖 Sub-Agent Report [{role} • {model_label} ({elapsed:.1f}s)]\n\n"
        f"{final_report.strip()}"
    )
