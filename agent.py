import os
import json
from datetime import datetime
from typing import List, Dict, Any, Callable, Optional
from config import DEFAULT_MODEL
from router import LLMRouter, RouterError
from tools import TOOL_SCHEMAS, execute_tool
from symlinks import get_system_rules, build_skills_summary

class Agent:
    def __init__(self, router: Optional[LLMRouter] = None):
        self.router = router or LLMRouter(current_model=DEFAULT_MODEL)
        self.messages: List[Dict[str, Any]] = []
        self.workspace = os.getcwd()
        self.reset_session()

    def build_system_prompt(self) -> str:
        rules = get_system_rules()
        skills = build_skills_summary()
        current_time = datetime.now().isoformat()

        prompt = f"""You are AGX, an advanced autonomous coding agent engineered with the Antigravity architecture.
You assist the user with software engineering, file management, terminal commands, debugging, and system architecture.

[SYSTEM METADATA]
Current Time: {current_time}
Operating System: Windows
Active Workspace: {self.workspace}

[PERSISTENT USER RULES (OBSIDIAN VAULT)]
{rules}

[INSTALLED SKILLS (OBSIDIAN VAULT)]
{skills}

[TOOL USE GUIDELINES]
- You have direct access to local tools: read_file, write_file, edit_file, run_command, list_dir.
- Always inspect files before modifying them.
- Use edit_file for targeted changes; use write_file when generating or rewriting entire files.
- Use run_command to verify tests, check git status, or run builds.
- When generating code, prioritize clean, modular, and well-tested implementations following KISS and DRY principles.
"""
        return prompt

    def reset_session(self):
        self.messages = [
            {"role": "system", "content": self.build_system_prompt()}
        ]

    def add_user_message(self, text: str):
        self.messages.append({"role": "user", "content": text})

    def run_turn(
        self,
        user_input: Optional[str] = None,
        on_content: Optional[Callable[[str], None]] = None,
        on_reasoning: Optional[Callable[[str], None]] = None,
        on_tool_start: Optional[Callable[[str, dict], None]] = None,
        on_tool_finish: Optional[Callable[[str, str], None]] = None,
        max_tool_iterations: int = 15
    ) -> str:
        if user_input:
            self.add_user_message(user_input)

        iteration = 0
        final_answer = ""

        while iteration < max_tool_iterations:
            iteration += 1

            # Call LLM
            content, tool_calls = self.router.stream_completion(
                messages=self.messages,
                tools=TOOL_SCHEMAS,
                on_content=on_content,
                on_reasoning=on_reasoning
            )

            # Build assistant message object
            assistant_msg: Dict[str, Any] = {"role": "assistant"}
            if content:
                assistant_msg["content"] = content
                final_answer = content
            else:
                assistant_msg["content"] = None

            if tool_calls:
                assistant_msg["tool_calls"] = [
                    {
                        "id": tc["id"],
                        "type": "function",
                        "function": {
                            "name": tc["name"],
                            "arguments": json.dumps(tc["arguments"])
                        }
                    }
                    for tc in tool_calls
                ]
                self.messages.append(assistant_msg)

                # Execute each tool
                for tc in tool_calls:
                    name = tc["name"]
                    args = tc["arguments"]
                    call_id = tc["id"]

                    if on_tool_start:
                        on_tool_start(name, args)

                    result = execute_tool(name, args)

                    if on_tool_finish:
                        on_tool_finish(name, result)

                    # Append tool result to messages
                    self.messages.append({
                        "role": "tool",
                        "tool_call_id": call_id,
                        "name": name,
                        "content": str(result)
                    })
            else:
                # No tool calls, turn is done
                self.messages.append(assistant_msg)
                break

        return final_answer
