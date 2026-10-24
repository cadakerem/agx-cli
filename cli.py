import sys
import os
import argparse
from rich.console import Console

from config import DEFAULT_MODEL, VERIFIED_CODING_MODELS
from router import LLMRouter
from agent import Agent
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

def run_interactive(agent: Agent):
    session = create_prompt_session()
    print_banner(agent.router.current_model, agent.workspace)

    while True:
        try:
            # Styled prompt indicator
            user_input = session.prompt("\nagx ❯ ").strip()
            if not user_input:
                continue

            # Handle Slash Commands
            if user_input.startswith("/"):
                cmd_parts = user_input.split(maxsplit=1)
                cmd = cmd_parts[0].lower()
                arg = cmd_parts[1].strip() if len(cmd_parts) > 1 else ""

                if cmd in ["/exit", "/quit"]:
                    console.print("[dim]Exiting AGX. Goodbye![/dim]")
                    break
                elif cmd == "/help":
                    print_help()
                    continue
                elif cmd == "/models":
                    print_models(agent.router.current_model)
                    continue
                elif cmd == "/model":
                    if not arg:
                        console.print(f"[yellow]Current model:[/yellow] {agent.router.current_model}")
                    else:
                        agent.router.set_model(arg)
                        console.print(f"[green]Switched active model to:[/green] {arg}")
                    continue
                elif cmd == "/skills":
                    print_skills()
                    continue
                elif cmd == "/rules":
                    print_rules()
                    continue
                elif cmd == "/clear":
                    console.clear()
                    agent.reset_session()
                    print_banner(agent.router.current_model, agent.workspace)
                    console.print("[green]Session reset and screen cleared.[/green]")
                    continue
                else:
                    console.print(f"[red]Unknown slash command: {cmd}[/red]. Type /help for available commands.")
                    continue

            # Run agent turn
            handler = UIStreamHandler()
            try:
                agent.run_turn(
                    user_input=user_input,
                    on_content=handler.on_content,
                    on_reasoning=handler.on_reasoning,
                    on_tool_start=handler.on_tool_start,
                    on_tool_finish=handler.on_tool_finish
                )
                sys.stdout.write("\n")
                sys.stdout.flush()
            except KeyboardInterrupt:
                console.print("\n[yellow][Interrupted by user][/yellow]")
            except Exception as e:
                console.print(f"\n[bold red]Error during turn:[/bold red] {e}")

        except (KeyboardInterrupt, EOFError):
            console.print("\n[dim]Session closed.[/dim]")
            break

def run_print_mode(agent: Agent, prompt: str):
    handler = UIStreamHandler()
    try:
        agent.run_turn(
            user_input=prompt,
            on_content=handler.on_content,
            on_reasoning=handler.on_reasoning,
            on_tool_start=handler.on_tool_start,
            on_tool_finish=handler.on_tool_finish
        )
        sys.stdout.write("\n")
        sys.stdout.flush()
    except Exception as e:
        console.print(f"[bold red]Error:[/bold red] {e}")
        sys.exit(1)

def main():
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    if hasattr(sys.stderr, 'reconfigure'):
        sys.stderr.reconfigure(encoding='utf-8')

    parser = argparse.ArgumentParser(description="AGX: Antigravity-Style AI Agent with Nvidia NIM and Groq Router")
    parser.add_argument("-p", "--print", "--prompt", dest="prompt", help="Run a single prompt non-interactively and exit.")
    parser.add_argument("-m", "--model", default=DEFAULT_MODEL, help="Model ID to use for inference.")

    args = parser.parse_args()

    router = LLMRouter(current_model=args.model)
    agent = Agent(router=router)

    if args.prompt:
        run_print_mode(agent, args.prompt)
    else:
        run_interactive(agent)

if __name__ == "__main__":
    main()
