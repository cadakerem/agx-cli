import sys
import os
import time
import shutil
import argparse
import threading

# Ensure AGX base directory is always on python sys.path
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from prompt_toolkit.formatted_text import HTML
from prompt_toolkit.patch_stdout import patch_stdout
from rich.console import Console
from rich.panel import Panel
from rich.box import ROUNDED

from agx.config import DEFAULT_MODEL, VERIFIED_CODING_MODELS, SUPPORTED_EFFORTS, save_api_key, mask_key
from agx.router import LLMRouter
from agx.agent import Agent
from agx.symlinks import load_skills
from agx.usage import TRACKER
from agx.safety import ask_confirmation_terminal
from agx.ui import (
    print_banner,
    print_help,
    print_agx_customizations,
    print_models,
    print_model_picker,
    print_plan_panel,
    print_skills,
    print_rules,
    print_sessions,
    print_history,
    print_thought,
    print_export,
    print_conversation_compacted,
    print_keys_status,
    print_tasks_status,
    run_git_command,
    create_prompt_session,
    UIStreamHandler,
    SLASH_COMMANDS,
    SLASH_ALIASES,
    AVAILABLE_MODELS,
    get_active_available_models,
    get_live_terminal_columns,
    interactive_select,
    enable_windows_vt,
    sanitize_surrogates,
    console
)

enable_windows_vt()

def get_prompt_msg():
    cols = get_live_terminal_columns()
    line = "─" * max(1, cols)
    return HTML(f'<style fg="#555555">{line}</style>\n<style fg="#00d7ff"><b>&gt; </b></style>')


def _is_interactive_tty() -> bool:
    return bool(sys.stdin.isatty() and sys.stdout.isatty())


def get_selectable_role_models(discover_local: bool = True) -> list:
    """Returns concrete active models (excluding meta 'orchestrator'), renumbered 1..N."""
    models = [m for m in get_active_available_models(discover_local=discover_local) if m.get("id") != "orchestrator"]
    renumbered = []
    for idx, m in enumerate(models, 1):
        m_copy = dict(m)
        m_copy["num"] = str(idx)
        renumbered.append(m_copy)
    return renumbered


def _apply_role_effort(model_id: str, effort: str | None) -> tuple[str, str | None]:
    if "gemini" in model_id.lower():
        if effort:
            eff = effort.lower().strip()
            if eff in ("high", "xhigh", "max"):
                return (f"{model_id}-high" if not model_id.lower().endswith("-high") else model_id, eff)
            if eff in ("low", "medium"):
                return (model_id[:-5] if model_id.lower().endswith("-high") else model_id, eff)
        return (model_id, "high" if model_id.lower().endswith("-high") else "low")
    return (model_id, None)


def _pick_orchestrator_role_model(agent: Agent, role: str) -> str | None:
    options = get_selectable_role_models(discover_local=True)
    current_model = agent.router.planner_model if role == "planner" else agent.router.executor_model
    current_effort = agent.router.get_role_effort(role) if hasattr(agent.router, "get_role_effort") else None
    match_id = current_model
    if "gemini" in current_model.lower():
        if current_model.lower() == "gemini/gemini-3.8-flash-high":
            match_id = "gemini/gemini-3.8-flash"
        target_eff = (
            current_effort
            if current_effort in ("low", "medium", "high")
            else ("high" if current_model.lower().endswith("-high") else "low")
        )
        for opt in options:
            if opt.get("id") == "gemini/gemini-3.8-flash":
                opt["default_effort"] = target_eff
                break

    chosen = interactive_select(
        title=f"Select Orchestrator {role.capitalize()} Model",
        options=options,
        current_id=match_id,
    )
    if not chosen:
        console.print(f"[dim]Keeping {role} model:[/dim] [cyan]{current_model}[/cyan]\n")
        return None

    model_id, role_effort = _apply_role_effort(chosen["id"], chosen.get("selected_effort"))
    if role == "planner":
        kwargs = {"planner_model": model_id, "planner_effort": role_effort}
    else:
        kwargs = {"executor_model": model_id, "executor_effort": role_effort}
    agent.router.set_orchestrator_models(**kwargs)
    eff_badge = f" [bold yellow][Effort: {role_effort.upper()}][/bold yellow]" if role_effort else ""
    console.print(f"[bold green]✔ Orchestrator {role.capitalize()} set to:[/bold green] [cyan]{model_id}[/cyan]{eff_badge}\n")
    return model_id


def _configure_orchestrator_interactive(agent: Agent, prompt_from_model_cmd: bool = False) -> None:
    if prompt_from_model_cmd:
        p_lbl = agent.format_model_label(agent.router.planner_model, is_auto=True)
        e_lbl = agent.format_model_label(agent.router.executor_model, is_auto=True)
        chosen = interactive_select(
            title="Configure Orchestrator Models",
            options=[
                {"id": "keep", "label": f"Keep Current (P: {p_lbl} | E: {e_lbl})", "desc": "Use existing Planner and Executor models"},
                {"id": "both", "label": "Select Planner & Executor Models", "desc": "Choose Planner first, then Executor"},
                {"id": "planner", "label": f"Change Planner Model ({p_lbl})", "desc": "Pick read-only architect model"},
                {"id": "executor", "label": f"Change Executor Model ({e_lbl})", "desc": "Pick coding & verification model"},
            ],
            current_id="keep",
        )
        if not chosen or chosen["id"] == "keep":
            return
        if chosen["id"] == "both":
            _pick_orchestrator_role_model(agent, "planner")
            _pick_orchestrator_role_model(agent, "executor")
        elif chosen["id"] in ("planner", "executor"):
            _pick_orchestrator_role_model(agent, chosen["id"])
        return

    while True:
        p_lbl = agent.format_model_label(agent.router.planner_model, is_auto=True)
        e_lbl = agent.format_model_label(agent.router.executor_model, is_auto=True)
        opts = [
            {"id": "planner", "label": f"Change Planner Model ({p_lbl})", "desc": "Pick read-only architect model"},
            {"id": "executor", "label": f"Change Executor Model ({e_lbl})", "desc": "Pick coding & verification model"},
            {"id": "both", "label": "Configure Both (Planner -> Executor)", "desc": "Select Planner and Executor sequentially"},
        ]
        if not agent.router.is_orchestrator_mode():
            opts.append({"id": "on", "label": "Enable Orchestrator Mode", "desc": "Switch active mode to orchestrator"})
        opts.append({"id": "done", "label": "Done", "desc": "Close orchestrator configuration"})
        chosen = interactive_select(
            title="Orchestrator Configuration",
            options=opts,
            current_id="planner",
        )
        if not chosen or chosen["id"] == "done":
            return
        if chosen["id"] == "planner":
            _pick_orchestrator_role_model(agent, "planner")
        elif chosen["id"] == "executor":
            _pick_orchestrator_role_model(agent, "executor")
        elif chosen["id"] == "both":
            _pick_orchestrator_role_model(agent, "planner")
            _pick_orchestrator_role_model(agent, "executor")
        elif chosen["id"] == "on":
            agent.router.set_model("orchestrator")
            agent.last_resolved_model = None
            console.print("[bold green]✔ Orchestrator Mode enabled.[/bold green]\n")


def parse_model_and_effort(arg: str, allow_orchestrator: bool = True):
    """Parses '<model_query> [effort]' using shared SUPPORTED_EFFORTS."""
    parts = arg.strip().split()
    effort = None
    if len(parts) > 1 and parts[-1].lower() in SUPPORTED_EFFORTS:
        effort = parts[-1].lower()
        model_query = " ".join(parts[:-1])
    else:
        model_query = arg
    return resolve_model_argument(model_query, allow_orchestrator=allow_orchestrator), effort


def get_active_prompt_app():
    try:
        from prompt_toolkit.application.current import get_app_or_none
        return get_app_or_none()
    except Exception:
        return None


def make_interactive_confirm_handler(agent: Agent):
    """Creates a thread-safe confirmation handler that pauses active PromptSession before reading stdin."""
    confirm_lock = getattr(agent, "_confirm_lock", None)
    if confirm_lock is None:
        confirm_lock = threading.Lock()
        agent._confirm_lock = confirm_lock

    def _confirm(name: str, args: dict, reason: str, risk_level: str = "HIGH") -> bool:
        with confirm_lock:
            ready_ev = getattr(agent, "_confirm_ready_event", None)
            done_ev = getattr(agent, "_confirm_done_event", None)
            app = get_active_prompt_app()
            paused_prompt = False
            if app is not None and getattr(app, "is_running", False) and ready_ev is not None and done_ev is not None:
                ready_ev.clear()
                done_ev.clear()
                try:
                    if getattr(app, "current_buffer", None) and app.current_buffer.text:
                        agent._interrupted_input = app.current_buffer.text
                except Exception:
                    pass
                try:
                    if getattr(app, "loop", None):
                        app.loop.call_soon_threadsafe(lambda: app.exit(result="__CONFIRM__"))
                    else:
                        app.exit(result="__CONFIRM__")
                    paused_prompt = ready_ev.wait(timeout=2.0)
                except Exception:
                    paused_prompt = False

            try:
                return ask_confirmation_terminal(name, args, reason, risk_level=risk_level, workspace=agent.workspace)
            finally:
                if paused_prompt and done_ev is not None:
                    done_ev.set()

    return _confirm


def make_toolbar(agent: Agent):
    def toolbar():
        try:
            cols = get_live_terminal_columns()
            # get_live_terminal_columns() already returns prompt_toolkit's safe screen width
            # (Win32Output.get_size() already reserves 1 column on Windows).
            max_line_len = max(1, cols)
            line = "─" * max_line_len

            now = time.time()
            last_ctrl_c = getattr(agent, "_last_ctrl_c", 0.0)
            model_label = agent.get_model_display_name()

            # Antigravity double Ctrl+C exit protection warning in toolbar
            if (now - last_ctrl_c) < 3.0:
                left_msg = "press ctrl+c again to exit"
                if len(left_msg) >= max_line_len:
                    left_msg = left_msg[:max_line_len]
                    return HTML(
                        f'<style fg="#555555">{line}</style>\n'
                        f'<style fg="#ffb86c"><b>{left_msg}</b></style>'
                    )
                avail_right = max_line_len - len(left_msg) - 1
                if avail_right < 4:
                    pad = " " * max(0, max_line_len - len(left_msg))
                    return HTML(
                        f'<style fg="#555555">{line}</style>\n'
                        f'<style fg="#ffb86c"><b>{left_msg}</b></style>{pad}'
                    )
                right_msg = model_label
                if len(right_msg) > avail_right:
                    right_msg = right_msg[:max(1, avail_right - 3)] + "..."
                gap = max(1, max_line_len - len(left_msg) - len(right_msg))
                return HTML(
                    f'<style fg="#555555">{line}</style>\n'
                    f'<style fg="#ffb86c"><b>{left_msg}</b></style>'
                    f'{" " * gap}'
                    f'<style fg="#8be9fd">{right_msg}</style>'
                )

            is_auto = agent.router.current_model == "auto"
            quota_label = agent.get_quota_display()

            is_remote_active = getattr(agent, "remote_bridge", None) and agent.remote_bridge.is_active()
            remote_tag = ' · <style fg="#00ffff"><b>[REMOTE ON]</b></style>' if is_remote_active else ""
            raw_remote = " · [REMOTE ON]" if is_remote_active else ""

            queued_count = len(getattr(agent, "prompt_queue", []))
            queue_tag = f' · <style fg="#f1fa8c"><b>[{queued_count} queued]</b></style>' if queued_count > 0 else ""
            raw_queue = f" · [{queued_count} queued]" if queued_count > 0 else ""

            appr_mode = getattr(agent, "approval_mode", "smart")
            if appr_mode in ["auto", "yolo", "accept-all", "all"]:
                appr_label = "Auto-Approve"
                appr_style = "#50fa7b"
            elif appr_mode == "strict":
                appr_label = "Strict"
                appr_style = "#ff5555"
            else:
                appr_label = "Safe"
                appr_style = "#8be9fd"

            is_orch = (
                (hasattr(agent.router, "is_orchestrator_mode") and agent.router.is_orchestrator_mode())
                or agent.router.current_model == "auto"
            )
            if is_orch:
                mode_name = "orch"
                if hasattr(agent.router, "resolve_role_effort"):
                    p_eff = agent.router.resolve_role_effort("planner")
                    e_eff = agent.router.resolve_role_effort("executor")
                else:
                    pinned = getattr(agent.router, "pinned_effort", None)
                    p_eff = pinned or (agent.router.get_role_effort("planner") if hasattr(agent.router, "get_role_effort") else None)
                    e_eff = pinned or (agent.router.get_role_effort("executor") if hasattr(agent.router, "get_role_effort") else None)
                p_short = agent.format_model_label(getattr(agent.router, "planner_model", "gemini/gemini-3.8-flash-high"), is_auto=True, effort=p_eff)
                e_short = agent.format_model_label(getattr(agent.router, "executor_model", "openai/gpt-oss-120b"), is_auto=True, effort=e_eff)
                shown_model = f"P:{p_short} / E:{e_short}"
            else:
                mode_name = "manual"
                shown_model = model_label

            # Ensure full status line never wraps past terminal width
            fixed_overhead = len(appr_label) + 3 + len(mode_name) + 3 + 3 + len(quota_label) + len(raw_queue) + len(raw_remote)
            if fixed_overhead + len(shown_model) > max_line_len:
                avail_model = max_line_len - fixed_overhead
                if avail_model >= 6:
                    shown_model = shown_model[:avail_model - 3] + "..."
                else:
                    shown_model = shown_model[:4] + ".."
                    avail_quota = max(4, max_line_len - (len(appr_label) + 3 + len(mode_name) + 3 + len(shown_model) + 3 + len(raw_queue) + len(raw_remote)))
                    if len(quota_label) > avail_quota:
                        quota_label = quota_label[:max(1, avail_quota - 2)] + ".."

            raw_text = f"{appr_label} · {mode_name} · {shown_model} · {quota_label}{raw_remote}{raw_queue}"
            if len(raw_text) > max_line_len:
                if raw_remote:
                    raw_remote = ""
                    remote_tag = ""
                    raw_text = f"{appr_label} · {mode_name} · {shown_model} · {quota_label}{raw_queue}"
                if len(raw_text) > max_line_len and raw_queue:
                    raw_queue = ""
                    queue_tag = ""
                    raw_text = f"{appr_label} · {mode_name} · {shown_model} · {quota_label}"
                if len(raw_text) > max_line_len and len(appr_label) > 6:
                    appr_label = "Auto" if appr_label == "Auto-Approve" else appr_label[:4]
                    raw_text = f"{appr_label} · {mode_name} · {shown_model} · {quota_label}"
                if len(raw_text) > max_line_len and len(mode_name) > 4:
                    mode_name = mode_name[:3]
                    raw_text = f"{appr_label} · {mode_name} · {shown_model} · {quota_label}"
                if len(raw_text) > max_line_len and len(quota_label) > 2:
                    avail_q = max(1, max_line_len - (len(appr_label) + 3 + len(mode_name) + 3 + len(shown_model) + 3))
                    quota_label = (quota_label[:max(1, avail_q - 2)] + "..") if avail_q >= 3 else quota_label[:avail_q]
                    raw_text = f"{appr_label} · {mode_name} · {shown_model} · {quota_label}"
                if len(raw_text) > max_line_len and len(shown_model) > 2:
                    avail_m = max(1, max_line_len - (len(appr_label) + 3 + len(mode_name) + 3 + 3 + len(quota_label)))
                    shown_model = (shown_model[:max(1, avail_m - 2)] + "..") if avail_m >= 3 else shown_model[:avail_m]
                    raw_text = f"{appr_label} · {mode_name} · {shown_model} · {quota_label}"

            mode_model_html = (
                f'<style fg="#00d75f">{mode_name}</style>'
                f'<style fg="#555555"> · </style>'
                f'<style fg="#aaaaaa">{shown_model}</style>'
            )

            padding = max(0, max_line_len - len(raw_text))

            return HTML(
                f'<style fg="#555555">{line}</style>\n'
                f'{" " * padding}'
                f'<style fg="{appr_style}"><b>{appr_label}</b></style>'
                f'<style fg="#555555"> · </style>'
                f'{mode_model_html}'
                f'<style fg="#555555"> · </style>'
                f'<style fg="#aaaaaa">{quota_label}</style>'
                f'{queue_tag}'
                f'{remote_tag}'
            )
        except Exception:
            return ""
    return toolbar

def resolve_model_argument(arg: str, allow_orchestrator: bool = True) -> str:
    arg_clean = arg.strip().lower()
    if not arg_clean:
        return "orchestrator"

    if arg_clean in ["auto", "smart", "hybrid", "orchestrator", "orch"]:
        return "orchestrator"

    active_models = (
        get_active_available_models(discover_local=False)
        if allow_orchestrator
        else get_selectable_role_models(discover_local=False)
    )
    # 1. Numeric selection MUST resolve strictly by numbered index (including live local models)
    if arg_clean.isdigit():
        for m in active_models:
            if m["num"] == arg_clean:
                return m["id"]
        full_models = (
            get_active_available_models(discover_local=True)
            if allow_orchestrator
            else get_selectable_role_models(discover_local=True)
        )
        for m in full_models:
            if m["num"] == arg_clean:
                return m["id"]
        raise ValueError(f"Invalid model number '{arg_clean}'. Valid range: 1-{len(full_models)}.")

    if arg_clean in ("low", "medium", "xhigh", "max"):
        raise ValueError(
            f"'{arg_clean}' is a reasoning effort level, not a model ID. Specify a model first (e.g. 'gemini {arg_clean}')."
        )

    # 2. Match exact ID in active models or available models
    for m in active_models:
        if m["id"].lower() == arg_clean:
            return m["id"]
    for m in AVAILABLE_MODELS:
        if not allow_orchestrator and m["id"] == "orchestrator":
            continue
        if m["id"].lower() == arg_clean:
            return m["id"]

    # Explicit provider prefixes ALWAYS win (prevent e.g. ollama/codestral -> mistral)
    if any(arg_clean.startswith(p) for p in (
        "ollama/", "lmstudio/", "openrouter/", "gemini/", "mistral/", "codestral/", "nvidia/", "groq/", "github/"
    )):
        return arg.strip()

    # 3. Match OpenRouter queries FIRST (strictly before Nvidia to prevent 550b/nemotron collision)
    if any(k in arg_clean for k in ["openrouter", ":free", "free"]):
        if any(k in arg_clean for k in ["gemma", "31b"]):
            return "openrouter/google/gemma-4-31b-it:free"
        if any(k in arg_clean for k in ["30b", "nano", "small"]):
            return "openrouter/nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free"
        return "openrouter/nvidia/nemotron-3-ultra-550b-a55b:free"

    # 4. Nvidia NIM queries
    if any(k in arg_clean for k in ["550b", "ultra", "nemotron-3-ultra", "nemo-550b", "nemotron-550b"]):
        return "nvidia/nemotron-3-ultra-550b-a55b"
    if any(k in arg_clean for k in ["30b", "nano", "nano-omni", "nemotron-3-nano"]):
        return "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning"

    # 5. Groq LPU queries
    if any(k in arg_clean for k in ["120b", "gpt-oss", "gpt-oss-120b", "groq-120b", "gpt"]):
        return "openai/gpt-oss-120b"
    if any(k in arg_clean for k in ["qwen", "27b", "qwen3.8", "qwen-27b"]):
        return "qwen/qwen3.8-27b"

    # 6. Gemini queries
    if any(k in arg_clean for k in ["flash-high", "gemini-high", "high"]):
        return "gemini/gemini-3.8-flash-high"
    if any(k in arg_clean for k in ["gemini", "flash"]):
        return "gemini/gemini-3.8-flash"

    # 7. Gemma fallback
    if "gemma" in arg_clean:
        return "openrouter/google/gemma-4-31b-it:free"

    # 8. Match by prefix in active models first, then all available
    for m in active_models:
        if m["id"].lower().startswith(arg_clean):
            return m["id"]
        if arg_clean in m["name"].lower():
            return m["id"]

    for m in AVAILABLE_MODELS:
        if m["id"].lower().startswith(arg_clean):
            return m["id"]
        if arg_clean in m["name"].lower():
            return m["id"]

    return arg.strip()

def run_test_loop(agent: Agent, test_cmd: str = "", max_iterations: int = 3) -> bool:
    """
    Executes an autonomous test-and-repair loop.
    Runs test_cmd, if it fails, feeds the traceback to AGX to fix the code,
    and re-runs the tests up to max_iterations.
    """
    import subprocess
    import time
    from pathlib import Path

    clean_cmd = test_cmd.strip()
    if not clean_cmd:
        ws = Path(agent.workspace)
        if (ws / "pytest.ini").exists() or (ws / "tests").exists():
            clean_cmd = "pytest"
        elif (ws / "package.json").exists():
            clean_cmd = "npm test"
        else:
            clean_cmd = f"{sys.executable} -m unittest"

    console.print(Panel(
        f"[bold cyan]🔄 Autonomous Test & Repair Loop Active[/bold cyan]\n"
        f"[bold white]Target Command:[/] [yellow]{clean_cmd}[/yellow]\n"
        f"[bold white]Workspace:[/] {agent.workspace}\n"
        f"[bold white]Max Repair Cycles:[/] {max_iterations}",
        title="[bold green]🧪 /test-loop[/bold green]",
        border_style="green",
        box=ROUNDED
    ))
    console.print()

    for attempt in range(1, max_iterations + 1):
        console.print(f"[bold yellow]● Running test command (Iteration {attempt}/{max_iterations}):[/bold yellow] [cyan]{clean_cmd}[/cyan]...")
        t0 = time.time()
        try:
            proc = subprocess.run(
                clean_cmd,
                shell=True,
                cwd=agent.workspace,
                capture_output=True,
                text=True,
                timeout=120,
                encoding="utf-8",
                errors="replace"
            )
            dur = time.time() - t0
            out = proc.stdout.strip()
            err = proc.stderr.strip()
            full_output = (out + "\n" + err).strip()

            if proc.returncode == 0:
                console.print(f"[bold green]✔ All tests PASSED in {dur:.2f}s![/bold green]")
                if attempt > 1:
                    console.print(f"[bold green]🎉 Code successfully repaired after {attempt - 1} fix iteration(s)![/bold green]\n")
                else:
                    console.print(f"[dim]Clean test run. No code repairs needed.[/dim]\n")
                return True

            # Test failed!
            console.print(f"[bold red]❌ Test failed (exit code {proc.returncode}) in {dur:.2f}s.[/bold red]")
            console.print(f"[dim]Passing failure log to AGX for autonomous repair...[/dim]\n")

            trunc_log = full_output[-3000:] if len(full_output) > 3000 else full_output
            repair_prompt = (
                f"<TEST_FAILURE_LOOP>\n"
                f"The test command `{clean_cmd}` failed with exit code {proc.returncode} (Attempt {attempt}/{max_iterations}).\n\n"
                f"Failure Output / Traceback:\n"
                f"```\n{trunc_log}\n```\n\n"
                f"Instructions:\n"
                f"1. Analyze the exact traceback and root cause.\n"
                f"2. Inspect the offending files using read_file.\n"
                f"3. Apply targeted fixes using edit_file or write_file.\n"
                f"4. Keep changes surgical, minimal, and correct.\n"
                f"</TEST_FAILURE_LOOP>"
            )

            handler = UIStreamHandler(verbose_thought=getattr(agent, "verbose_thought", False))
            agent.is_busy = True
            try:
                agent.run_turn(
                    user_input=repair_prompt,
                    on_content=handler.on_content,
                    on_reasoning=handler.on_reasoning,
                    on_tool_start=handler.on_tool_start,
                    on_tool_delta=handler.on_tool_delta,
                    on_tool_finish=handler.on_tool_finish,
                    on_route_selected=handler.on_route_selected,
                    on_thinking_start=handler.start_thinking,
                    on_attached_files=handler.on_attached_files
                )
            finally:
                agent.is_busy = False
            handler.finish_turn()
            console.print(f"\n[bold yellow]Re-running test command after AGX repair attempt {attempt}...[/bold yellow]\n")

        except subprocess.TimeoutExpired:
            console.print(f"[bold red]❌ Test command timed out after 120s.[/bold red]\n")
            return False
        except Exception as e:
            console.print(f"[bold red]❌ Test execution error: {e}[/bold red]\n")
            return False

    # Final verification pass after last repair attempt
    try:
        final_proc = subprocess.run(
            clean_cmd,
            shell=True,
            cwd=agent.workspace,
            capture_output=True,
            text=True,
            timeout=120,
            encoding="utf-8",
            errors="replace"
        )
        if final_proc.returncode == 0:
            console.print(f"[bold green]✔ All tests PASSED on final verification after {max_iterations} repair attempt(s)![/bold green]\n")
            return True
    except Exception:
        pass

    console.print(f"[bold red]⚠️  Maximum repair iterations reached ({max_iterations}). Tests are still failing.[/bold red]\n")
    return False

def handle_slash_command(cmd_str: str, agent: Agent) -> bool:
    """Returns True if the command handled was /exit or /quit."""
    cmd_parts = cmd_str.split(maxsplit=1)
    raw_cmd = cmd_parts[0].lower()
    arg = cmd_parts[1].strip() if len(cmd_parts) > 1 else ""

    # Resolve aliases and fuzzy prefixes
    cmd = SLASH_ALIASES.get(raw_cmd)
    if not cmd:
        if raw_cmd in SLASH_COMMANDS:
            cmd = raw_cmd
        else:
            matches = [c for c in SLASH_COMMANDS if c.startswith(raw_cmd)]
            cmd = matches[0] if matches else raw_cmd

    if cmd in ["/exit", "/quit"]:
        console.print("[dim]Exiting AGX. Goodbye![/dim]")
        return True
    elif cmd == "/help":
        print_help()
    elif cmd in ["/agx", "/agx-customizations"]:
        if not arg:
            print_agx_customizations(agent)
        else:
            guide_prompt = f"<CUSTOMIZATION_QUERY>The user is asking about AGX / Antigravity customizations:\n{arg}\nProvide exact, practical guidance based on Rules.md, ~/.agents/skills, and agx-antigravity-asistan.md.</CUSTOMIZATION_QUERY>"
            handler = UIStreamHandler(verbose_thought=getattr(agent, "verbose_thought", False))
            agent.is_busy = True
            try:
                agent.run_turn(
                    user_input=guide_prompt,
                    on_content=handler.on_content,
                    on_reasoning=handler.on_reasoning,
                    on_tool_start=handler.on_tool_start,
                    on_tool_delta=handler.on_tool_delta,
                    on_tool_finish=handler.on_tool_finish,
                    on_route_selected=handler.on_route_selected,
                    on_thinking_start=handler.start_thinking,
                    on_attached_files=handler.on_attached_files
                )
            finally:
                agent.is_busy = False
            handler.finish_turn()
    elif cmd == "/thought":
        print_thought(agent)
    elif cmd == "/thinking":
        sub = (arg or "").lower().strip()
        if sub in ["on", "true", "1", "enable", "enabled"]:
            agent.verbose_thought = True
        elif sub in ["off", "false", "0", "disable", "disabled"]:
            agent.verbose_thought = False
        else:
            agent.verbose_thought = not getattr(agent, "verbose_thought", False)
        active_handler = getattr(agent, "_active_ui_handler", None)
        if active_handler is not None:
            active_handler.verbose_thought = agent.verbose_thought
        state_badge = "[bold green]ON[/bold green]" if agent.verbose_thought else "[dim]OFF[/dim]"
        console.print(f"● Live thinking stream: {state_badge}\n")
    elif cmd == "/export":
        mode = "pr" if arg.lower() in ["pr", "pull-request", "pull"] else "md"
        print_export(agent, mode=mode)
    elif cmd in ["/compact", "/comp"]:
        if len(agent.messages) <= 2:
            console.print("[dim]Conversation history is too short to compact.[/dim]\n")
        else:
            console.print("[dim]● Compacting conversation context with Groq...[/dim]")
            old_tok, new_tok, pct = agent.compact()
            print_conversation_compacted(old_tok, new_tok, pct)
    elif cmd in ["/keys", "/key"]:
        if cmd == "/keys" or not arg:
            print_keys_status(agent.workspace)
        else:
            parts = arg.split(maxsplit=1)
            if len(parts) < 2:
                console.print("[yellow]Usage: /key <provider> <api_key>[/yellow]")
                console.print("[dim]Examples: /key groq gsk_... or /key nvidia nvapi-... or /key telegram 123456:ABC...[/dim]\n")
                print_keys_status(agent.workspace)
            else:
                prov_or_name, key_val = parts[0], parts[1]
                canonical, path = save_api_key(prov_or_name, key_val)
                masked = mask_key(key_val)
                console.print(f"[bold green]✔ Saved API Key for [/bold green][bold cyan]{canonical}[/bold cyan]: [bold white]{masked}[/bold white]")
                console.print(f"[dim]Persisted to: {path}[/dim]\n")
                if hasattr(agent.router, "clients"):
                    agent.router.clients.clear()
                    agent.router._init_clients()
    elif cmd in ["/queue", "/q"]:
        queued = agent.get_queued_prompts()
        if not queued:
            console.print("[dim]Prompt queue is currently empty.[/dim]\n")
        else:
            console.print(f"[bold cyan]📥 Prompt Queue ({len(queued)} pending):[/bold cyan]")
            for idx, q_item in enumerate(queued, 1):
                preview = q_item.strip().replace("\n", " ")
                if len(preview) > 80:
                    preview = preview[:77] + "..."
                console.print(f"  [bold yellow][#{idx}][/bold yellow] [white]{preview}[/white]")
            console.print("[dim]Use /clear-queue or /cq to clear pending prompts.[/dim]\n")
    elif cmd in ["/clear-queue", "/cq"]:
        cleared = agent.clear_queue()
        console.print(f"[bold green]✔ Cleared {cleared} queued prompt(s).[/bold green]\n")
    elif cmd in ["/stop", "/cancel", "/abort"]:
        cleared = agent.clear_queue()
        if getattr(agent, "is_busy", False):
            agent.is_interrupted = True
            console.print("[bold yellow]🛑 Cancellation requested for active turn and queue cleared.[/bold yellow]\n")
        elif cleared > 0:
            console.print(f"[bold green]✔ Cleared {cleared} queued prompt(s).[/bold green]\n")
        else:
            console.print("[dim]No active task or queued prompts to cancel.[/dim]\n")
    elif cmd.startswith("/github") or cmd.startswith("/gh"):
        gh_arg = (arg or "").strip()
        parts = gh_arg.split(maxsplit=1)
        sub_cmd = parts[0].lower() if parts else "list"
        from agx.tools import tool_github
        gh_cwd = agent.workspace if getattr(agent, "workspace", ".") != "." else None
        if sub_cmd in ["list", "issues"]:
            console.print(tool_github("list_issues", cwd=gh_cwd))
        elif sub_cmd in ["prs", "pulls"]:
            console.print(tool_github("list_prs", cwd=gh_cwd))
        elif sub_cmd in ["view", "issue"] and len(parts) > 1:
            console.print(tool_github("view_issue", issue_id=parts[1].strip(), cwd=gh_cwd))
        else:
            console.print("[yellow]Usage: /github [list | prs | view <id>][/yellow]\n")
    elif cmd in ["/tasks", "/task", "/ps"]:
        print_tasks_status()
    elif cmd == "/kill":
        if not arg:
            console.print("[yellow]Usage: /kill <task_id>[/yellow] (e.g. /kill task_001 or /kill 1)\n")
            print_tasks_status()
        else:
            from agx.tasks import TASK_MANAGER
            ok, msg = TASK_MANAGER.kill_task(arg)
            if ok:
                console.print(f"[bold green]✔ {msg}[/bold green]\n")
            else:
                console.print(f"[bold red]❌ {msg}[/bold red]\n")
    elif cmd == "/test-loop":
        run_test_loop(agent, arg)
    elif cmd.startswith("/approval"):
        sub_arg = (arg or "").lower().strip()
        if cmd == "/approval auto" or sub_arg in ["auto", "yolo", "all", "accept-all"]:
            agent.approval_mode = "auto"
            console.print("[bold green]✔ Autonomous Mode (YOLO / Auto-Approve) activated.[/bold green] No confirmation will be required, all actions execute directly.\n")
        elif cmd == "/approval smart" or sub_arg in ["smart", "safe", "default"]:
            agent.approval_mode = "smart"
            console.print("[bold yellow]✔ Smart Security Mode (Safe) activated.[/bold yellow] Confirmation will only be required for destructive commands and critical file overwrites.\n")
        elif cmd == "/approval strict" or sub_arg in ["strict", "ask", "ask-all"]:
            agent.approval_mode = "strict"
            console.print("[bold red]✔ Strict Review Mode activated.[/bold red] Confirmation required for all file modifications and commands.\n")
        else:
            approval_options = [
                {
                    "id": "smart",
                    "num": "1",
                    "label": "Safe (Smart Security - Default)",
                    "desc": "Prompts only on destructive commands (rm -rf, git reset) & critical file overwrites.",
                    "style": "cyan"
                },
                {
                    "id": "auto",
                    "num": "2",
                    "label": "Auto-Approve (YOLO / Autonomous)",
                    "desc": "Never prompts for confirmation, executes all actions directly.",
                    "style": "green"
                },
                {
                    "id": "strict",
                    "num": "3",
                    "label": "Strict (Full Review)",
                    "desc": "Requires explicit confirmation before every file edit and command execution.",
                    "style": "red"
                }
            ]
            current_mode = getattr(agent, "approval_mode", "smart")
            chosen = interactive_select(
                title="Select Approval & Permission Mode",
                options=approval_options,
                current_id="auto" if current_mode in ["auto", "yolo"] else current_mode
            )
            if not chosen:
                console.print(f"[dim]Keeping active approval mode:[/dim] [bold cyan]{current_mode}[/bold cyan]\n")
                return False

            mode_id = chosen["id"]
            agent.approval_mode = mode_id
            if mode_id == "auto":
                console.print("[bold green]✔ Autonomous Mode (YOLO / Auto-Approve) activated.[/bold green] No confirmation will be required, all actions execute directly.\n")
            elif mode_id == "strict":
                console.print("[bold red]✔ Strict Review Mode activated.[/bold red] Confirmation required for all file modifications and commands.\n")
            else:
                console.print("[bold yellow]✔ Smart Security Mode (Safe) activated.[/bold yellow] Confirmation will only be required for destructive commands and critical file overwrites.\n")
    elif cmd == "/git":
        run_git_command(agent.workspace, arg)
    elif cmd == "/remote-control":
        from agx.remote import toggle_remote_bridge
        toggle_remote_bridge(agent, arg)
    elif cmd == "/usage":
        TRACKER.render_usage_panel()
    elif cmd == "/models":
        print_models(
            agent.router.current_model,
            planner_model=getattr(agent.router, "planner_model", None),
            executor_model=getattr(agent.router, "executor_model", None),
        )
    elif cmd == "/mcp":
        from agx.mcp_client import MCP_MANAGER
        sub = (arg or "").strip().lower()
        if sub == "trust":
            digest, st = MCP_MANAGER.trust_and_reload()
            if digest:
                console.print(f"[bold green]✔ Trusted ~/.agx/mcp_config.json[/bold green] [dim](sha256: {digest[:16]}...)[/dim]\n")
            else:
                console.print("[yellow]No ~/.agx/mcp_config.json file found to trust.[/yellow]\n")
        elif sub == "reload":
            MCP_MANAGER.reload()
            st = MCP_MANAGER.get_status()
            console.print("[bold green]✔ Reloaded MCP configuration.[/bold green]\n")
        else:
            st = MCP_MANAGER.get_status()
        lines = [
            f"[bold white]Config:[/] [dim]{st['config_path']}[/dim]",
            f"[bold white]Exists:[/] {'Yes' if st['config_exists'] else 'No'} | [bold white]Trusted:[/] {'[green]YES[/green]' if st['trusted'] else '[yellow]NO[/yellow]'}",
        ]
        if st["servers"]:
            for sname, sinfo in st["servers"].items():
                state = "[green]RUNNING[/green]" if sinfo.get("running") else "[red]STOPPED[/red]"
                proto = f" ({sinfo['protocol']})" if sinfo.get("protocol") else ""
                err = f" — [red]{sinfo['error']}[/red]" if sinfo.get("error") else ""
                tools_s = ", ".join(sinfo.get("tools") or []) or "(none)"
                lines.append(f"• [cyan]{sname}[/cyan]: {state}{proto} · tools: [dim]{tools_s}[/dim]{err}")
        else:
            lines.append("[dim]No MCP servers configured. Create ~/.agx/mcp_config.json and run /mcp trust.[/dim]")
        lines.append("\n[dim]Commands: /mcp | /mcp trust | /mcp reload[/dim]")
        console.print(Panel("\n".join(lines), title="[bold cyan]🔌 MCP Servers (stdio)[/bold cyan]", border_style="cyan", box=ROUNDED))
        console.print()
    elif cmd == "/orchestrator":
        parts = arg.split(maxsplit=1) if arg else []
        sub = parts[0].lower() if parts else ""
        rest = parts[1].strip() if len(parts) > 1 else ""
        if not sub:
            warnings_block = ""
            all_warns = list(getattr(agent.router, "non_local_warnings", []) or []) + list(getattr(agent.router, "config_warnings", []) or [])
            if all_warns:
                warnings_block = "\n" + "\n".join(f"[bold yellow]⚠️  {w}[/bold yellow]" for w in all_warns) + "\n"
            if hasattr(agent.router, "resolve_role_effort"):
                p_eff = agent.router.resolve_role_effort("planner")
                e_eff = agent.router.resolve_role_effort("executor")
            else:
                p_eff = agent.router.get_role_effort("planner") if hasattr(agent.router, "get_role_effort") else None
                e_eff = agent.router.get_role_effort("executor") if hasattr(agent.router, "get_role_effort") else None
            p_eff_str = f" \\[{p_eff}]" if p_eff and "gemini" in agent.router.planner_model.lower() else ""
            e_eff_str = f" \\[{e_eff}]" if e_eff and "gemini" in agent.router.executor_model.lower() else ""
            console.print(Panel(
                f"[bold white]Mode:[/] [cyan]{agent.router.current_model}[/cyan]\n"
                f"[bold white]Planner (read-only):[/] [green]{agent.router.planner_model}{p_eff_str}[/green]\n"
                f"[bold white]Planner Fallbacks:[/] [dim]{', '.join(agent.router.planner_fallbacks) or '(none)'}[/dim]\n"
                f"[bold white]Executor (coder):[/] [yellow]{agent.router.executor_model}{e_eff_str}[/yellow]\n"
                f"[bold white]Executor Fallbacks:[/] [dim]{', '.join(agent.router.executor_fallbacks) or '(none)'}[/dim]\n"
                f"{warnings_block}\n"
                f"[dim]Usage:\n"
                f"  /orchestrator on\n"
                f"  /orchestrator planner <model> [effort]\n"
                f"  /orchestrator executor <model> [effort]\n"
                f"  /orchestrator fallback planner|executor <m1,m2|none>\n"
                f"Privacy: Free cloud tiers may log prompts under provider terms; pin Ollama for offline privacy.[/dim]",
                title="[bold cyan]🎛️ Orchestrator Configuration[/bold cyan]",
                border_style="cyan",
                box=ROUNDED,
            ))
            console.print()
            if _is_interactive_tty():
                _configure_orchestrator_interactive(agent, prompt_from_model_cmd=False)
        elif sub == "on":
            agent.router.set_model("orchestrator")
            agent.last_resolved_model = None
            console.print("[bold green]✔ Orchestrator Mode enabled.[/bold green]\n")
        elif sub in ("planner", "executor"):
            if not rest:
                _pick_orchestrator_role_model(agent, sub)
            else:
                try:
                    model_id, effort = parse_model_and_effort(rest, allow_orchestrator=False)
                except ValueError as e:
                    console.print(f"[bold red]{e}[/bold red]\n")
                    return False
                if model_id == "orchestrator":
                    console.print(f"[bold red]Cannot assign 'orchestrator' as a {sub} model. Choose a concrete model.[/bold red]\n")
                else:
                    model_id, role_effort = _apply_role_effort(model_id, effort)
                    if sub == "planner":
                        kwargs = {"planner_model": model_id, "planner_effort": role_effort}
                    else:
                        kwargs = {"executor_model": model_id, "executor_effort": role_effort}
                    agent.router.set_orchestrator_models(**kwargs)
                    eff_badge = f" [bold yellow][Effort: {role_effort.upper()}][/bold yellow]" if role_effort else ""
                    console.print(f"[bold green]✔ Orchestrator {sub.capitalize()} set to:[/bold green] [cyan]{model_id}[/cyan]{eff_badge}\n")
        elif sub == "fallback":
            fb_parts = rest.split(maxsplit=1)
            if len(fb_parts) < 2 or fb_parts[0].lower() not in ("planner", "executor"):
                console.print("[yellow]Usage: /orchestrator fallback planner|executor <m1,m2|none>[/yellow]\n")
            else:
                role_name = fb_parts[0].lower()
                raw_list = fb_parts[1].strip()
                if raw_list.lower() in ("none", "-", "clear"):
                    fbs = []
                else:
                    fbs = []
                    for x in raw_list.split(","):
                        if not x.strip():
                            continue
                        try:
                            resolved_fb = resolve_model_argument(x.strip(), allow_orchestrator=False)
                        except ValueError as e:
                            console.print(f"[yellow]Skipping invalid fallback for {role_name}: {e}[/yellow]")
                            continue
                        if resolved_fb == "orchestrator":
                            console.print(f"[yellow]Skipping invalid fallback 'orchestrator' for {role_name}.[/yellow]")
                            continue
                        fbs.append(resolved_fb)
                kwargs = {"planner_fallbacks": fbs} if role_name == "planner" else {"executor_fallbacks": fbs}
                agent.router.set_orchestrator_models(**kwargs)
                console.print(f"[bold green]✔ {role_name.capitalize()} fallbacks set to:[/bold green] [dim]{', '.join(fbs) or '(none)'}[/dim]\n")
        else:
            console.print("[yellow]Usage: /orchestrator [on | planner <model> | executor <model> | fallback planner|executor <list>][/yellow]\n")
    elif cmd == "/plan":
        if not arg:
            console.print("[yellow]Usage: /plan <task description>[/yellow]\n")
        else:
            from agx.orchestrator import Orchestrator, OrchestratorState
            orch = Orchestrator(
                router=agent.router,
                workspace=agent.workspace,
                approval_mode=getattr(agent, "approval_mode", "smart"),
                session_id=agent.session_id,
                agent=agent,
            )
            handler = UIStreamHandler(verbose_thought=getattr(agent, "verbose_thought", False))
            plan = None
            agent.is_busy = True
            try:
                plan = orch.plan_phase(
                    goal=arg,
                    on_content=handler.on_content,
                    on_reasoning=handler.on_reasoning,
                    on_tool_start=handler.on_tool_start,
                    on_tool_delta=handler.on_tool_delta,
                    on_tool_finish=handler.on_tool_finish,
                    on_route_selected=handler.on_route_selected,
                )
            except KeyboardInterrupt:
                console.print("\n[yellow]✖ Plan cancelled by user.[/yellow]\n")
            except Exception as e:
                console.print(f"\n[bold red]Error during planning:[/bold red] {e}\n")
            finally:
                agent.is_busy = False
                handler.finish_turn()

            if orch.state == OrchestratorState.CANCELLED:
                console.print("[yellow]✖ Plan cancelled by user.[/yellow]\n")
            elif orch.state != OrchestratorState.AWAIT_APPROVAL or not plan:
                console.print("[bold red]✖ Planning failed (no executable plan produced).[/bold red]\n")
            else:
                print_plan_panel(plan)
                if getattr(agent, "approval_mode", "smart") in ("auto", "yolo", "accept-all", "all"):
                    exec_handler = UIStreamHandler(verbose_thought=getattr(agent, "verbose_thought", False))
                    agent.is_busy = True
                    try:
                        res = orch.execute_phase(
                            plan,
                            approved_hash=plan.plan_hash,
                            on_content=exec_handler.on_content,
                            on_reasoning=exec_handler.on_reasoning,
                            on_tool_start=exec_handler.on_tool_start,
                            on_tool_delta=exec_handler.on_tool_delta,
                            on_tool_finish=exec_handler.on_tool_finish,
                            on_route_selected=exec_handler.on_route_selected,
                        )
                        console.print(f"[bold cyan]● Orchestrator Result:[/bold cyan] {res['state']} • {res['verification_status']}\n")
                    except KeyboardInterrupt:
                        console.print("\n[yellow]✖ Plan execution cancelled by user.[/yellow]\n")
                    except Exception as e:
                        console.print(f"\n[bold red]Error during plan execution:[/bold red] {e}\n")
                    finally:
                        agent.is_busy = False
                        exec_handler.finish_turn()
                else:
                    console.print(f"[dim]Plan saved ({plan.plan_hash}). Run interactively to approve & execute.[/dim]\n")
    elif cmd == "/model":
        effort = None
        if not arg:
            chosen = interactive_select(
                title="Select Active AI Model",
                options=get_active_available_models(discover_local=True),
                current_id=agent.router.current_model
            )
            if not chosen:
                console.print(f"[dim]Keeping active model:[/dim] [bold cyan]{agent.router.current_model}[/bold cyan]\n")
                return False

            model_arg = chosen["id"]
            effort = chosen.get("selected_effort")
        else:
            try:
                model_arg, effort = parse_model_and_effort(arg)
            except ValueError as e:
                console.print(f"[bold red]{e}[/bold red]\n")
                return False

        agent.router.set_model(model_arg, effort=effort)
        agent.last_resolved_model = None if model_arg in ("auto", "orchestrator") else model_arg
        if not arg and model_arg == "orchestrator" and _is_interactive_tty():
            _configure_orchestrator_interactive(agent, prompt_from_model_cmd=True)
        display_name = agent.get_model_display_name()
        effort_badge = f" [bold yellow][Effort: {effort.upper()}][/bold yellow]" if effort else ""
        console.print(f"[bold green]✔ Active model set to:[/bold green] [bold cyan]{model_arg}[/bold cyan] [dim]({display_name})[/dim]{effort_badge}\n")
    elif cmd == "/skills":
        print_skills()
    elif cmd == "/rules":
        print_rules()
    elif cmd == "/sessions":
        print_sessions(agent)
    elif cmd == "/resume":
        target = arg if arg else None
        restored = agent.load_session(session_id=target)
        if restored > 0:
            console.print(f"[green]Resumed session '{agent.session_id}' with {restored} previous user turns.[/green]\n")
        else:
            console.print("[yellow]No previous session found to resume.[/yellow]\n")
    elif cmd == "/history":
        print_history(agent)
    elif cmd == "/clear":
        console.clear()
        agent.reset_session()
        print_banner(agent.router.current_model, agent.workspace)
        console.print("[green]Session reset and screen cleared.[/green]\n")
    else:
        # Check if raw_cmd matches an installed or builtin skill
        skills = load_skills()
        skill_match = None
        cmd_clean = raw_cmd.lstrip("/")
        for s in skills:
            if s["name"].lower() == cmd_clean:
                skill_match = s
                break

        if skill_match:
            console.print(f"[bold cyan]▲ Activated Skill:[/bold cyan] [bold yellow]{skill_match['name']}[/bold yellow] [dim]({skill_match.get('path', '')})[/dim]")
            if skill_match.get("description"):
                console.print(f"[dim]{skill_match['description']}[/dim]\n")

            user_query = arg if arg else f"Explain how to use the {skill_match['name']} skill and what capabilities it provides."
            skill_prompt = f"<SKILL>The user has explicitly invoked the ({skill_match['name']}) skill. You must strictly follow the instructions in this skill to process their request. Path: {skill_match['path']}\nQuery: {user_query}</SKILL>"

            handler = UIStreamHandler(verbose_thought=getattr(agent, "verbose_thought", False))
            agent.is_busy = True
            try:
                agent.run_turn(
                    user_input=skill_prompt,
                    on_content=handler.on_content,
                    on_reasoning=handler.on_reasoning,
                    on_tool_start=handler.on_tool_start,
                    on_tool_delta=handler.on_tool_delta,
                    on_tool_finish=handler.on_tool_finish,
                    on_route_selected=handler.on_route_selected,
                    on_thinking_start=handler.start_thinking,
                    on_attached_files=handler.on_attached_files
                )
            finally:
                agent.is_busy = False
            handler.finish_turn()
            return False

        console.print(f"[red]Unknown slash command: {raw_cmd}[/red]. Type /help for available commands or /skills for agent skills.\n")
    return False

def run_interactive(agent: Agent):
    session = create_prompt_session(get_bottom_toolbar=make_toolbar(agent), workspace=agent.workspace, agent=agent)
    print_banner(agent.router.current_model, agent.workspace)

    last_ctrl_c = 0.0
    stop_worker = threading.Event()
    agent._confirm_ready_event = threading.Event()
    agent._confirm_done_event = threading.Event()
    confirm_handler = make_interactive_confirm_handler(agent)

    def turn_worker_loop():
        while not stop_worker.is_set():
            if not getattr(agent, "prompt_queue", None):
                time.sleep(0.04)
                continue

            current_prompt = agent.dequeue_prompt()
            if not current_prompt:
                continue

            if hasattr(agent, "turn_lock"):
                agent.turn_lock.acquire()

            handler = None
            try:
                agent.is_busy = True
                handler = UIStreamHandler(verbose_thought=getattr(agent, "verbose_thought", False))
                agent._active_ui_handler = handler
                if getattr(agent, "remote_bridge", None) and agent.remote_bridge.is_active():
                    agent.remote_bridge.notify_terminal_start(current_prompt)

                answer, model_used, dur, tokens = agent.run_turn(
                    user_input=current_prompt,
                    on_content=handler.on_content,
                    on_reasoning=handler.on_reasoning,
                    on_tool_start=handler.on_tool_start,
                    on_tool_finish=handler.on_tool_finish,
                    on_tool_delta=handler.on_tool_delta,
                    on_route_selected=handler.on_route_selected,
                    on_thinking_start=handler.start_thinking,
                    on_attached_files=handler.on_attached_files,
                    confirmation_handler=confirm_handler
                )
                handler.finish_turn()

                if getattr(agent, "remote_bridge", None) and agent.remote_bridge.is_active():
                    agent.remote_bridge.notify_terminal_finish(answer, model_used, dur, tokens)

            except KeyboardInterrupt:
                if handler:
                    handler.finish_turn()
                console.print("\n[yellow][Turn interrupted by user][/yellow]\n")
            except Exception as e:
                if handler:
                    handler.finish_turn()
                console.print(f"\n[bold red]Error during turn:[/bold red] {e}\n")
            finally:
                agent._active_ui_handler = None
                agent.is_busy = False
                if hasattr(agent, "turn_lock"):
                    agent.turn_lock.release()

    worker_thread = threading.Thread(target=turn_worker_loop, daemon=True)
    worker_thread.start()

    while not stop_worker.is_set():
        try:
            pre_fill = getattr(agent, "_interrupted_input", "")
            if pre_fill:
                agent._interrupted_input = ""

            with patch_stdout(raw=True):
                raw_input = session.prompt(get_prompt_msg, default=pre_fill)

            if raw_input == "__EXIT__":
                console.print("\n[dim]Session closed.[/dim]")
                stop_worker.set()
                break
            agent._last_ctrl_c = 0.0
            last_ctrl_c = 0.0

            # Prompt yielded for interactive confirmation on stdin
            if raw_input == "__CONFIRM__":
                agent._confirm_ready_event.set()
                agent._confirm_done_event.wait(timeout=300.0)
                continue

            # Check if prompt was interrupted by incoming Telegram turn
            if raw_input == "__REMOTE_ACTIVE__":
                if hasattr(agent, "turn_lock"):
                    time.sleep(0.05)
                    with agent.turn_lock:
                        pass
                continue

            user_input = sanitize_surrogates(raw_input).strip()
            if not user_input:
                continue

            # Handle cancellation commands: /stop, /cancel
            if user_input.lower() in ["/stop", "/cancel", "/abort"]:
                cleared = agent.clear_queue()
                if getattr(agent, "is_busy", False):
                    agent.is_interrupted = True
                    console.print("[bold yellow]🛑 Cancellation requested for active turn and queue cleared.[/bold yellow]\n")
                elif cleared > 0:
                    console.print(f"[bold green]✔ Cleared {cleared} queued prompt(s).[/bold green]\n")
                else:
                    console.print("[dim]No active task or queued prompts to cancel.[/dim]\n")
                continue

            # Handle Slash Commands
            if user_input.startswith("/"):
                cmd_token = user_input.split(maxsplit=1)[0].lower()
                resolved_cmd = SLASH_ALIASES.get(cmd_token, cmd_token)

                # Special /plan flow: release turn_lock while awaiting user approval!
                if resolved_cmd == "/plan":
                    plan_arg = user_input.split(maxsplit=1)[1].strip() if " " in user_input else ""
                    if not plan_arg:
                        console.print("[yellow]Usage: /plan <task description>[/yellow]\n")
                        continue
                    lock = getattr(agent, "turn_lock", None)
                    acquired = lock.acquire(blocking=False) if lock is not None else False
                    if getattr(agent, "is_busy", False) or (lock is not None and not acquired):
                        if acquired:
                            lock.release()
                        console.print("[yellow]Agent is currently busy. Wait for the active turn to finish or run /stop first.[/yellow]\n")
                        continue
                    from agx.orchestrator import Orchestrator, OrchestratorState
                    orch = Orchestrator(
                        router=agent.router,
                        workspace=agent.workspace,
                        approval_mode=getattr(agent, "approval_mode", "smart"),
                        session_id=agent.session_id,
                        agent=agent,
                    )
                    plan = None
                    handler = UIStreamHandler(verbose_thought=getattr(agent, "verbose_thought", False))
                    plan_errored = False
                    try:
                        agent.is_busy = True
                        plan = orch.plan_phase(
                            goal=plan_arg,
                            on_content=handler.on_content,
                            on_reasoning=handler.on_reasoning,
                            on_tool_start=handler.on_tool_start,
                            on_tool_delta=handler.on_tool_delta,
                            on_tool_finish=handler.on_tool_finish,
                            on_route_selected=handler.on_route_selected,
                            confirmation_handler=confirm_handler,
                        )
                    except KeyboardInterrupt:
                        plan_errored = True
                        console.print("\n[yellow]✖ Plan cancelled by user.[/yellow]\n")
                    except Exception as e:
                        plan_errored = True
                        console.print(f"\n[bold red]Error during planning:[/bold red] {e}\n")
                    finally:
                        handler.finish_turn()
                        agent.is_busy = False
                        if acquired:
                            lock.release()

                    if plan_errored:
                        continue
                    if orch.state == OrchestratorState.CANCELLED:
                        console.print("[yellow]✖ Plan cancelled by user.[/yellow]\n")
                        continue
                    if orch.state != OrchestratorState.AWAIT_APPROVAL or not plan:
                        console.print("[bold red]✖ Planning failed (no executable plan produced).[/bold red]\n")
                        continue

                    print_plan_panel(plan)
                    try:
                        choice = input(f"Approve plan [{plan.plan_hash}] for execution? [y/N]: ").strip().lower()
                    except (KeyboardInterrupt, EOFError):
                        choice = "n"
                    if choice not in ("y", "yes", "e", "evet"):
                        console.print("[yellow]✖ Plan cancelled by user.[/yellow]\n")
                        continue

                    acquired = lock.acquire(blocking=False) if lock is not None else False
                    if lock is not None and not acquired:
                        console.print("[yellow]Agent became busy; plan execution deferred.[/yellow]\n")
                        continue
                    exec_handler = UIStreamHandler(verbose_thought=getattr(agent, "verbose_thought", False))
                    try:
                        agent.is_busy = True
                        res = orch.execute_phase(
                            plan,
                            approved_hash=plan.plan_hash,
                            on_content=exec_handler.on_content,
                            on_reasoning=exec_handler.on_reasoning,
                            on_tool_start=exec_handler.on_tool_start,
                            on_tool_delta=exec_handler.on_tool_delta,
                            on_tool_finish=exec_handler.on_tool_finish,
                            on_route_selected=exec_handler.on_route_selected,
                            confirmation_handler=confirm_handler,
                        )
                        console.print(f"[bold cyan]● Orchestrator Result:[/bold cyan] {res['state']} • {res['verification_status']}\n")
                    except KeyboardInterrupt:
                        console.print("\n[yellow]✖ Plan execution cancelled by user.[/yellow]\n")
                    except Exception as e:
                        console.print(f"\n[bold red]Error during plan execution:[/bold red] {e}\n")
                    finally:
                        exec_handler.finish_turn()
                        agent.is_busy = False
                        if acquired:
                            lock.release()
                    continue

                mutating_cmds = {"/clear", "/compact", "/resume", "/test-loop", "/agx", "/agx-customizations", "/model", "/orchestrator", "/approval"}
                is_unknown_or_skill = (resolved_cmd not in SLASH_COMMANDS and not resolved_cmd.startswith("/approval") and not resolved_cmd.startswith("/github"))
                needs_lock = (resolved_cmd in mutating_cmds or is_unknown_or_skill)
                if needs_lock:
                    lock = getattr(agent, "turn_lock", None)
                    acquired = lock.acquire(blocking=False) if lock is not None else False
                    if getattr(agent, "is_busy", False) or (lock is not None and not acquired):
                        if acquired:
                            lock.release()
                        console.print("[yellow]Agent is currently busy. Wait for the active turn to finish or run /stop first.[/yellow]\n")
                        continue
                    try:
                        should_exit = handle_slash_command(user_input, agent)
                    finally:
                        if acquired:
                            lock.release()
                else:
                    should_exit = handle_slash_command(user_input, agent)
                if should_exit:
                    stop_worker.set()
                    break
                continue

            # Antigravity-style persistent prompt queue:
            # If agent is busy, queue prompt with live notice and keep prompt open
            was_busy = getattr(agent, "is_busy", False) or (hasattr(agent, "turn_lock") and agent.turn_lock.locked()) or len(getattr(agent, "prompt_queue", [])) > 0
            q_len = agent.queue_prompt(user_input)
            if was_busy:
                console.print(f"[bold cyan]📥 [Queued #{q_len}][/bold cyan] [dim]{user_input}[/dim]")

        except KeyboardInterrupt:
            # If agent is currently busy or items are queued, clear queue / interrupt
            if agent.is_busy or len(getattr(agent, "prompt_queue", [])) > 0:
                cleared = agent.clear_queue()
                if cleared > 0:
                    console.print(f"\n[yellow][Cleared {cleared} queued prompt(s)][/yellow]")
                if agent.is_busy:
                    agent.is_interrupted = True
                    console.print("[yellow][Interrupting active task...][/yellow]")
                continue

            now = time.time()
            if now - last_ctrl_c < 3.0:
                console.print("\n[dim]Session closed.[/dim]")
                stop_worker.set()
                break
            else:
                last_ctrl_c = now
                agent._last_ctrl_c = now
                continue
        except EOFError:
            console.print("\n[dim]Session closed.[/dim]")
            stop_worker.set()
            break

def run_print_mode(agent: Agent, prompt: str):
    if prompt.startswith("/"):
        handle_slash_command(prompt, agent)
        return

    handler = UIStreamHandler(verbose_thought=getattr(agent, "verbose_thought", False))
    try:
        agent.run_turn(
            user_input=prompt,
            on_content=handler.on_content,
            on_reasoning=handler.on_reasoning,
            on_tool_start=handler.on_tool_start,
            on_tool_finish=handler.on_tool_finish,
            on_tool_delta=handler.on_tool_delta,
            on_route_selected=handler.on_route_selected,
            on_thinking_start=handler.start_thinking,
            on_attached_files=handler.on_attached_files
        )
        handler.finish_turn()
    except Exception as e:
        handler.finish_turn()
        console.print(f"[bold red]Error:[/bold red] {e}")
        sys.exit(1)

def main():
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    if hasattr(sys.stderr, 'reconfigure'):
        sys.stderr.reconfigure(encoding='utf-8')

    parser = argparse.ArgumentParser(description="AGX: Antigravity-Style AI Agent with Nvidia NIM and Groq Router")
    parser.add_argument("-p", "--print", "--prompt", dest="prompt", help="Run a single prompt non-interactively and exit.")
    parser.add_argument("-m", "--model", default=DEFAULT_MODEL, help="Model ID or 'orchestrator' (legacy 'auto' maps to 'orchestrator').")
    parser.add_argument("--planner", default=None, help="Planner model ID for Orchestrator Mode (read-only architect).")
    parser.add_argument("--executor", default=None, help="Executor model ID for Orchestrator Mode (fast coder).")
    parser.add_argument("--effort", default=None, choices=["low", "medium", "high", "xhigh", "max"], help="Reasoning effort level for supported models.")
    parser.add_argument("-w", "--workspace", default=None, help="Path to active workspace directory.")
    parser.add_argument("-r", "--resume", action="store_true", help="Resume latest saved session conversation.")
    parser.add_argument("-y", "--auto-approve", "--yolo", action="store_true", help="Auto-approve all actions and tool calls without asking.")
    parser.add_argument("--strict", action="store_true", help="Strict mode: require manual confirmation for all tool calls and edits.")
    parser.add_argument("--remote", action="store_true", help="Start directly in on-demand Telegram Remote Control bridge mode.")
    parser.add_argument("--verbose-thought", action="store_true", help="Stream full reasoning/chain-of-thought tokens directly to console.")
    parser.add_argument("--no-auto-compact", action="store_true", help="Disable automatic conversation context compaction.")
    parser.add_argument("--key", action="append", help="Set API key dynamically on startup (e.g. --key groq=gsk_...)")

    args = parser.parse_args()

    if args.key:
        for item in args.key:
            if "=" in item:
                k, v = item.split("=", 1)
                save_api_key(k, v)

    from agx.config import reload_api_keys
    reload_api_keys(workspace=args.workspace)
    approval_mode = "auto" if args.auto_approve else "strict" if args.strict else "smart"
    router = LLMRouter(current_model=args.model, planner_model=args.planner, executor_model=args.executor)
    for warn in list(getattr(router, "non_local_warnings", []) or []) + list(getattr(router, "config_warnings", []) or []):
        console.print(f"[bold yellow]⚠️  {warn}[/bold yellow]")
    if args.effort:
        router.set_model(args.model, effort=args.effort)
    agent = Agent(router=router, workspace=args.workspace, approval_mode=approval_mode)
    agent.verbose_thought = args.verbose_thought
    agent.auto_compact = not args.no_auto_compact

    if args.resume:
        restored = agent.load_session()
        if restored > 0:
            console.print(f"[bold green]● Resumed previous session[/bold green] [dim]({agent.session_id} • {restored} turns restored)[/dim]\n")
        else:
            console.print("[dim]No previous session found to resume; starting fresh session.[/dim]\n")

    if args.remote:
        from agx.remote import start_remote_bridge
        start_remote_bridge(agent)

    if args.prompt:
        run_print_mode(agent, args.prompt)
    else:
        run_interactive(agent)

if __name__ == "__main__":
    main()
