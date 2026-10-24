import sys
import os
import shutil
import argparse
from prompt_toolkit.formatted_text import HTML
from rich.console import Console

from config import DEFAULT_MODEL, VERIFIED_CODING_MODELS
from router import LLMRouter
from agent import Agent
from usage import TRACKER
from ui import (
    print_banner,
    print_help,
    print_models,
    print_skills,
    print_rules,
    create_prompt_session,
    UIStreamHandler,
    console
)

def make_toolbar(agent: Agent):
    def toolbar():
        try:
            cols = shutil.get_terminal_size().columns
            line = "─" * (cols - 1)

            mode_label = "auto" if agent.router.current_model == "auto" else "manual"
            model_label = agent.get_model_display_name()
            quota_label = agent.get_quota_display()

            raw_status = f"{mode_label} · {model_label} · {quota_label}"
            padding = max(0, cols - len(raw_status) - 2)

            return HTML(
                f'<style fg="#555555">{line}</style>\n'
                f'{" " * padding}'
                f'<style fg="#00d75f">{mode_label}</style>'
                f'<style fg="#555555"> · </style>'
                f'<style fg="#aaaaaa">{model_label}</style>'
                f'<style fg="#555555"> · </style>'
                f'<style fg="#aaaaaa">{quota_label}</style>'
            )
        except Exception:
            return ""
    return toolbar

def handle_slash_command(cmd_str: str, agent: Agent) -> bool:
    """Returns True if the command handled was /exit or /quit."""
    cmd_parts = cmd_str.split(maxsplit=1)
    cmd = cmd_parts[0].lower()
    arg = cmd_parts[1].strip() if len(cmd_parts) > 1 else ""

    if cmd in ["/exit", "/quit"]:
        console.print("[dim]Exiting AGX. Goodbye![/dim]")
        return True
    elif cmd == "/help":
        print_help()
    elif cmd == "/usage":
        TRACKER.render_usage_panel()
    elif cmd == "/models":
        print_models(agent.router.current_model)
    elif cmd == "/model":
        if not arg:
            console.print(f"[yellow]Current routing mode:[/yellow] {agent.router.current_model}")
        else:
            agent.router.set_model(arg)
            agent.last_resolved_model = arg if arg != "auto" else None
            console.print(f"[green]Active model set to:[/green] {arg}")
    elif cmd == "/skills":
        print_skills()
    elif cmd == "/rules":
        print_rules()
    elif cmd == "/clear":
        console.clear()
        agent.reset_session()
        print_banner(agent.router.current_model, agent.workspace)
        console.print("[green]Session reset and screen cleared.[/green]\n")
    else:
        console.print(f"[red]Unknown slash command: {cmd}[/red]. Type /help for available commands.")
    return False

def run_interactive(agent: Agent):
    session = create_prompt_session(get_bottom_toolbar=make_toolbar(agent))
    print_banner(agent.router.current_model, agent.workspace)

    def get_prompt_message():
        cols = shutil.get_terminal_size().columns
        line = "─" * (cols - 1)
        return HTML(f'<style fg="#555555">{line}</style>\n<style fg="#00d7ff"><b>&gt; </b></style>')

    while True:
        try:
            user_input = session.prompt(get_prompt_message).strip()
            if not user_input:
                continue

            # Handle Slash Commands
            if user_input.startswith("/"):
                should_exit = handle_slash_command(user_input, agent)
                if should_exit:
                    break
                continue

            # Run agent turn
            handler = UIStreamHandler()
            try:
                agent.run_turn(
                    user_input=user_input,
                    on_content=handler.on_content,
                    on_reasoning=handler.on_reasoning,
                    on_tool_start=handler.on_tool_start,
                    on_tool_finish=handler.on_tool_finish,
                    on_route_selected=handler.on_route_selected,
                    on_thinking_start=handler.start_thinking
                )
                handler.finish_turn()
            except KeyboardInterrupt:
                handler.finish_turn()
                console.print("\n[yellow][Turn interrupted by user][/yellow]\n")
            except Exception as e:
                handler.finish_turn()
                console.print(f"\n[bold red]Error during turn:[/bold red] {e}\n")

        except (KeyboardInterrupt, EOFError):
            console.print("\n[dim]Session closed.[/dim]")
            break

def run_print_mode(agent: Agent, prompt: str):
    if prompt.startswith("/"):
        handle_slash_command(prompt, agent)
        return

    handler = UIStreamHandler()
    try:
        agent.run_turn(
            user_input=prompt,
            on_content=handler.on_content,
            on_reasoning=handler.on_reasoning,
            on_tool_start=handler.on_tool_start,
            on_tool_finish=handler.on_tool_finish,
            on_route_selected=handler.on_route_selected,
            on_thinking_start=handler.start_thinking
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

    args = parser.parse_args()

    router = LLMRouter(current_model=args.model)
    agent = Agent(router=router)

    if args.prompt:
        run_print_mode(agent, args.prompt)
    else:
        run_interactive(agent)

if __name__ == "__main__":
    main()
