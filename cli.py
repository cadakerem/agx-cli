import sys
import os
import shutil
import argparse
from prompt_toolkit.formatted_text import HTML
from rich.console import Console

from config import DEFAULT_MODEL, VERIFIED_CODING_MODELS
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
    run_git_command,
    create_prompt_session,
    UIStreamHandler,
    SLASH_COMMANDS,
    SLASH_ALIASES,
    AVAILABLE_MODELS,
    console
)

def make_toolbar(agent: Agent):
    def toolbar():
        try:
            cols = shutil.get_terminal_size().columns
            # Use cols - 3 to strictly prevent Windows console auto-wrap and ghost lines
            line = "─" * max(10, cols - 3)

            mode_label = "auto" if agent.router.current_model == "auto" else "manual"
            model_label = agent.get_model_display_name()
            quota_label = agent.get_quota_display()

            is_remote_active = getattr(agent, "remote_bridge", None) and agent.remote_bridge.is_active()
            remote_tag = ' · <style fg="#00ffff"><b>[REMOTE ON]</b></style>' if is_remote_active else ""
            raw_remote = " · [REMOTE ON]" if is_remote_active else ""

            raw_status = f"{mode_label} · {model_label} · {quota_label}{raw_remote}"
            padding = max(0, cols - len(raw_status) - 4)

            return HTML(
                f'<style fg="#555555">{line}</style>\n'
                f'{" " * padding}'
                f'<style fg="#00d75f">{mode_label}</style>'
                f'<style fg="#555555"> · </style>'
                f'<style fg="#aaaaaa">{model_label}</style>'
                f'<style fg="#555555"> · </style>'
                f'<style fg="#aaaaaa">{quota_label}</style>'
                f'{remote_tag}'
            )
        except Exception:
            return ""
    return toolbar

def resolve_model_argument(arg: str) -> str:
    arg_clean = arg.strip().lower()
    if not arg_clean:
        return "auto"

    # Match by number [1-5]
    for m in AVAILABLE_MODELS:
        if m["num"] == arg_clean:
            return m["id"]

    if arg_clean in ["auto", "smart", "hybrid"]:
        return "auto"
    if any(k in arg_clean for k in ["550b", "ultra", "nemotron-3-ultra", "nemo-550b", "nemotron-550b"]):
        return "nvidia/nemotron-3-ultra-550b-a55b"
    if any(k in arg_clean for k in ["120b", "gpt-oss", "gpt-oss-120b", "groq-120b", "gpt"]):
        return "openai/gpt-oss-120b"
    if any(k in arg_clean for k in ["qwen", "27b", "qwen3.8", "qwen-27b"]):
        return "qwen/qwen3.8-27b"
    if any(k in arg_clean for k in ["30b", "nano", "nano-omni", "nemotron-3-nano"]):
        return "nvidia/nemotron-3-nano-omni-30b-a30b"

    # Match by prefix in IDs or names
    for m in AVAILABLE_MODELS:
        if m["id"].lower().startswith(arg_clean):
            return m["id"]
        if arg_clean in m["name"].lower():
            return m["id"]

    return arg.strip()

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
        if not arg:
            print_model_picker(agent.router.current_model)
            try:
                choice = input("Select model [1-5, name, or Enter to cancel]: ").strip()
            except (KeyboardInterrupt, EOFError):
                console.print("\n[dim]Model change cancelled.[/dim]\n")
                return False

            if not choice:
                console.print(f"[dim]Keeping active model:[/dim] [bold cyan]{agent.router.current_model}[/bold cyan]\n")
                return False

            model_arg = resolve_model_argument(choice)
        else:
            model_arg = resolve_model_argument(arg)

        agent.router.set_model(model_arg)
        agent.last_resolved_model = model_arg if model_arg != "auto" else None
        display_name = agent.get_model_display_name()
        console.print(f"[bold green]✔ Active model set to:[/bold green] [bold cyan]{model_arg}[/bold cyan] [dim]({display_name})[/dim]\n")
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
    session = create_prompt_session(get_bottom_toolbar=make_toolbar(agent), workspace=agent.workspace)
    print_banner(agent.router.current_model, agent.workspace)

    def get_prompt_message():
        cols = shutil.get_terminal_size().columns
        line = "─" * max(10, cols - 3)
        return HTML(f'<style fg="#555555">{line}</style>\n<style fg="#00d7ff"><b>&gt; </b></style>')

    while True:
        try:
            pre_fill = getattr(agent, "_interrupted_input", "")
            if pre_fill:
                agent._interrupted_input = ""

            raw_input = session.prompt(get_prompt_message, default=pre_fill)

            # Check if prompt was interrupted by incoming Telegram turn
            if raw_input == "__REMOTE_ACTIVE__":
                if hasattr(agent, "turn_lock"):
                    time.sleep(0.05)
                    with agent.turn_lock:
                        pass
                continue

            user_input = raw_input.strip()
            if not user_input:
                continue

            # Handle Slash Commands
            if user_input.startswith("/"):
                should_exit = handle_slash_command(user_input, agent)
                if should_exit:
                    break
                continue

            # Run agent turn
            if hasattr(agent, "turn_lock"):
                agent.turn_lock.acquire()
            handler = UIStreamHandler(verbose_thought=getattr(agent, "verbose_thought", False))
            try:
                if getattr(agent, "remote_bridge", None) and agent.remote_bridge.is_active():
                    agent.remote_bridge.notify_terminal_start(user_input)

                answer, model_used, dur, tokens = agent.run_turn(
                    user_input=user_input,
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
                handler.finish_turn()
                console.print("\n[yellow][Turn interrupted by user][/yellow]\n")
            except Exception as e:
                handler.finish_turn()
                console.print(f"\n[bold red]Error during turn:[/bold red] {e}\n")
            finally:
                if hasattr(agent, "turn_lock"):
                    agent.turn_lock.release()

        except (KeyboardInterrupt, EOFError):
            console.print("\n[dim]Session closed.[/dim]")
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
    parser.add_argument("-r", "--resume", action="store_true", help="Resume latest saved session conversation.")
    parser.add_argument("--remote", action="store_true", help="Start directly in on-demand Telegram Remote Control bridge mode.")
    parser.add_argument("--verbose-thought", action="store_true", help="Stream full reasoning/chain-of-thought tokens directly to console.")

    args = parser.parse_args()

    router = LLMRouter(current_model=args.model)
    agent = Agent(router=router)
    agent.verbose_thought = args.verbose_thought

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
