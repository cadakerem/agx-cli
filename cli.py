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

from config import DEFAULT_MODEL, VERIFIED_CODING_MODELS, save_api_key, mask_key
from router import LLMRouter
from agent import Agent
from symlinks import load_skills
from usage import TRACKER
from ui import (
    print_banner,
    print_help,
    print_agx_customizations,
    print_models,
    print_model_picker,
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
    interactive_select,
    enable_windows_vt,
    sanitize_surrogates,
    console
)

enable_windows_vt()

def make_toolbar(agent: Agent):
    def toolbar():
        try:
            cols = shutil.get_terminal_size().columns
            # Use cols - 3 to strictly prevent Windows console auto-wrap and ghost lines
            line = "─" * max(10, cols - 3)

            now = time.time()
            last_ctrl_c = getattr(agent, "_last_ctrl_c", 0.0)
            model_label = agent.get_model_display_name()

            # Antigravity double Ctrl+C exit protection warning in toolbar
            if (now - last_ctrl_c) < 3.0:
                left_msg = "press ctrl+c again to exit"
                right_msg = model_label
                gap = max(1, cols - len(left_msg) - len(right_msg) - 3)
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

            if is_auto:
                active_id = getattr(agent, "last_resolved_model", None) or "openai/gpt-oss-120b"
                sub_label = agent.format_model_label(active_id, is_auto=True)
                raw_text = f"{appr_label} · auto · {sub_label} · {quota_label}{raw_remote}{raw_queue}"
                mode_model_html = (
                    f'<style fg="#00d75f">auto</style>'
                    f'<style fg="#555555"> · </style>'
                    f'<style fg="#aaaaaa">{sub_label}</style>'
                )
            else:
                raw_text = f"{appr_label} · manual · {model_label} · {quota_label}{raw_remote}{raw_queue}"
                mode_model_html = (
                    f'<style fg="#00d75f">manual</style>'
                    f'<style fg="#555555"> · </style>'
                    f'<style fg="#aaaaaa">{model_label}</style>'
                )

            padding = max(1, cols - len(raw_text) - 3)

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

def resolve_model_argument(arg: str) -> str:
    arg_clean = arg.strip().lower()
    if not arg_clean:
        return "auto"

    active_models = get_active_available_models()
    # 1. Match by number [1-N] among active models first
    for m in active_models:
        if m["num"] == arg_clean:
            return m["id"]

    # 2. Match exact ID in active models or available models
    for m in active_models:
        if m["id"].lower() == arg_clean:
            return m["id"]
    for m in AVAILABLE_MODELS:
        if m["id"].lower() == arg_clean:
            return m["id"]

    if arg_clean in ["auto", "smart", "hybrid"]:
        return "auto"

    # 3. Match OpenRouter queries FIRST (strictly before Nvidia to prevent 550b/nemotron collision)
    if any(k in arg_clean for k in ["openrouter", ":free", "free"]):
        if any(k in arg_clean for k in ["30b", "nano", "small"]):
            return "openrouter/nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free"
        if any(k in arg_clean for k in ["gemma", "31b"]):
            return "openrouter/nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free"
        return "openrouter/nvidia/nemotron-3-ultra-550b-a55b:free"

    # 4. Nvidia NIM queries
    if any(k in arg_clean for k in ["550b", "ultra", "nemotron-3-ultra", "nemo-550b", "nemotron-550b"]):
        return "nvidia/nemotron-3-ultra-550b-a55b"
    if any(k in arg_clean for k in ["30b", "nano", "nano-omni", "nemotron-3-nano"]):
        return "nvidia/nemotron-3-nano-omni-30b-a30b"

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
            handler.finish_turn()
            console.print(f"\n[bold yellow]Re-running test command after AGX repair attempt {attempt}...[/bold yellow]\n")

        except subprocess.TimeoutExpired:
            console.print(f"[bold red]❌ Test command timed out after 120s.[/bold red]\n")
            return False
        except Exception as e:
            console.print(f"[bold red]❌ Test execution error: {e}[/bold red]\n")
            return False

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
            handler.finish_turn()
    elif cmd == "/thought":
        print_thought(agent)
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
        from tools import tool_github
        if sub_cmd in ["list", "issues"]:
            console.print(tool_github("list_issues"))
        elif sub_cmd in ["prs", "pulls"]:
            console.print(tool_github("list_prs"))
        elif sub_cmd in ["view", "issue"] and len(parts) > 1:
            console.print(tool_github("view_issue", issue_id=parts[1].strip()))
        else:
            console.print("[yellow]Usage: /github [list | prs | view <id>][/yellow]\n")
    elif cmd in ["/tasks", "/task", "/ps"]:
        print_tasks_status()
    elif cmd == "/kill":
        if not arg:
            console.print("[yellow]Usage: /kill <task_id>[/yellow] (e.g. /kill task_001 or /kill 1)\n")
            print_tasks_status()
        else:
            from tasks import TASK_MANAGER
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
        from remote import toggle_remote_bridge
        toggle_remote_bridge(agent, arg)
    elif cmd == "/usage":
        TRACKER.render_usage_panel()
    elif cmd == "/models":
        print_models(agent.router.current_model)
    elif cmd == "/model":
        effort = None
        if not arg:
            chosen = interactive_select(
                title="Select Active AI Model",
                options=get_active_available_models(),
                current_id=agent.router.current_model
            )
            if not chosen:
                console.print(f"[dim]Keeping active model:[/dim] [bold cyan]{agent.router.current_model}[/bold cyan]\n")
                return False

            model_arg = chosen["id"]
            effort = chosen.get("selected_effort")
        else:
            parts = arg.strip().split()
            if len(parts) > 1 and parts[-1].lower() in ["low", "medium", "high"]:
                effort = parts[-1].lower()
                model_query = " ".join(parts[:-1])
            else:
                model_query = arg
            model_arg = resolve_model_argument(model_query)

        agent.router.set_model(model_arg, effort=effort)
        agent.last_resolved_model = model_arg if model_arg != "auto" else None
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
            handler.finish_turn()
            return False

        console.print(f"[red]Unknown slash command: {raw_cmd}[/red]. Type /help for available commands or /skills for agent skills.\n")
    return False

def run_interactive(agent: Agent):
    session = create_prompt_session(get_bottom_toolbar=make_toolbar(agent), workspace=agent.workspace, agent=agent)
    print_banner(agent.router.current_model, agent.workspace)

    def get_prompt_msg():
        cols = shutil.get_terminal_size().columns
        line = "─" * max(10, cols - 3)
        return HTML(f'<style fg="#555555">{line}</style>\n<style fg="#00d7ff"><b>&gt; </b></style>')

    last_ctrl_c = 0.0
    stop_worker = threading.Event()

    def turn_worker_loop():
        while not stop_worker.is_set():
            if not getattr(agent, "prompt_queue", None):
                time.sleep(0.04)
                continue

            current_prompt = agent.dequeue_prompt()
            if not current_prompt:
                continue

            agent.is_busy = True
            if hasattr(agent, "turn_lock"):
                agent.turn_lock.acquire()

            handler = None
            try:
                handler = UIStreamHandler(verbose_thought=getattr(agent, "verbose_thought", False))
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
                    on_attached_files=handler.on_attached_files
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
                if hasattr(agent, "turn_lock"):
                    agent.turn_lock.release()
                agent.is_busy = False

    worker_thread = threading.Thread(target=turn_worker_loop, daemon=True)
    worker_thread.start()

    while not stop_worker.is_set():
        try:
            pre_fill = getattr(agent, "_interrupted_input", "")
            if pre_fill:
                agent._interrupted_input = ""

            prompt_msg = get_prompt_msg()
            with patch_stdout(raw=True):
                raw_input = session.prompt(prompt_msg, default=pre_fill)

            if raw_input == "__EXIT__":
                console.print("\n[dim]Session closed.[/dim]")
                stop_worker.set()
                break
            agent._last_ctrl_c = 0.0
            last_ctrl_c = 0.0

            # Check if prompt was interrupted by incoming Telegram turn
            if raw_input in ["__REMOTE_ACTIVE__", "__CONFIRM__"]:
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
                should_exit = handle_slash_command(user_input, agent)
                if should_exit:
                    stop_worker.set()
                    break
                continue

            # Antigravity-style persistent prompt queue:
            # If agent is busy, queue prompt with live notice and keep prompt open
            if agent.is_busy:
                q_len = agent.queue_prompt(user_input)
                console.print(f"[bold cyan]📥 [Queued #{q_len}][/bold cyan] [dim]{user_input}[/dim]")
            else:
                agent.queue_prompt(user_input)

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
    parser.add_argument("-m", "--model", default=DEFAULT_MODEL, help="Model ID or 'auto' for task-based routing.")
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

    approval_mode = "auto" if args.auto_approve else "strict" if args.strict else "smart"
    router = LLMRouter(current_model=args.model)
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
        from remote import start_remote_bridge
        start_remote_bridge(agent)

    if args.prompt:
        run_print_mode(agent, args.prompt)
    else:
        run_interactive(agent)

if __name__ == "__main__":
    main()
