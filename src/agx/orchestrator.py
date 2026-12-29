"""
orchestrator.py - Code-driven Planner + Executor state machine for AGX Orchestrator Mode.

State transitions are controlled deterministically in code (never by LLM):
  PLAN -> AWAIT_APPROVAL -> EXECUTE -> VERIFY -> DONE | FAILED | CANCELLED

Key guarantees:
  1. Separate message histories per role and per step (no cross-model tool_calls / signatures).
  2. Minimal per-role tool schemas to stay within free-tier TPM budgets.
  3. Runtime enforcement via ToolPolicy(role, workspace, approval_mode).
  4. Plan approval is bound to plan_hash and never replaces per-tool safety approvals.
  5. Stale-plan file hash checks warn the Executor to re-read modified files.
  6. Deterministic VERIFY via command exit codes; bounded repair rounds (max 2, max 1 replan).
"""

import hashlib
import json
import os
import re
import subprocess
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from agx.config import PLANS_DIR
from agx.safety import ToolPolicy, ask_confirmation_terminal, _matches_do_not_touch
from agx.tools import TOOL_SCHEMAS, execute_tool, get_shell_command, resolve_workspace_path


class OrchestratorState(str, Enum):
    PLAN = "PLAN"
    AWAIT_APPROVAL = "AWAIT_APPROVAL"
    EXECUTE = "EXECUTE"
    VERIFY = "VERIFY"
    DONE = "DONE"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


PLANNER_TOOL_NAMES = {"read_file", "list_dir", "search_files", "git_diff", "search_web", "fetch_url", "update_steps"}
EXECUTOR_TOOL_NAMES = {"read_file", "write_file", "edit_file", "run_command", "git_diff", "list_dir", "search_files", "update_steps"}

PLANNER_TOOL_SCHEMAS = [s for s in TOOL_SCHEMAS if s["function"]["name"] in PLANNER_TOOL_NAMES]
EXECUTOR_TOOL_SCHEMAS = [s for s in TOOL_SCHEMAS if s["function"]["name"] in EXECUTOR_TOOL_NAMES]


def _coerce_str_list(val: Any) -> List[str]:
    if val is None:
        return []
    if isinstance(val, str):
        s = val.strip()
        return [s] if s else []
    if isinstance(val, (list, tuple, set)):
        return [str(x).strip() for x in val if str(x).strip()]
    s = str(val).strip()
    return [s] if s else []


def _parse_step_id(raw_id: Any, default_id: int = 1) -> int:
    if isinstance(raw_id, bool) or raw_id is None:
        return int(default_id)
    try:
        return int(raw_id)
    except (ValueError, TypeError):
        m = re.search(r"\d+", str(raw_id))
        return int(m.group(0)) if m else int(default_id)


@dataclass
class PlanStep:
    id: int
    title: str
    files: List[str] = field(default_factory=list)
    instructions: str = ""
    acceptance: str = ""
    status: str = "pending"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "files": list(self.files),
            "instructions": self.instructions,
            "acceptance": self.acceptance,
            "status": self.status,
        }

    @staticmethod
    def from_dict(data: Dict[str, Any], default_id: int = 1) -> "PlanStep":
        return PlanStep(
            id=_parse_step_id(data.get("id", default_id), default_id=default_id),
            title=str(data.get("title") or f"Step {default_id}").strip(),
            files=_coerce_str_list(data.get("files")),
            instructions=str(data.get("instructions") or "").strip(),
            acceptance=str(data.get("acceptance") or "").strip(),
            status=str(data.get("status") or "pending").strip(),
        )


@dataclass
class ExecutionPlan:
    goal: str
    summary: str
    steps: List[PlanStep] = field(default_factory=list)
    verify_commands: List[str] = field(default_factory=list)
    do_not_touch: List[str] = field(default_factory=list)
    raw_plan_text: str = ""
    file_hashes: Dict[str, str] = field(default_factory=dict)
    plan_hash: str = ""

    def compute_hash(self) -> str:
        canonical = json.dumps(
            {
                "goal": self.goal,
                "summary": self.summary,
                "steps": [
                    {
                        "id": s.id,
                        "title": s.title,
                        "files": s.files,
                        "instructions": s.instructions,
                        "acceptance": s.acceptance,
                    }
                    for s in self.steps
                ],
                "verify_commands": self.verify_commands,
                "do_not_touch": self.do_not_touch,
            },
            sort_keys=True,
            ensure_ascii=False,
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "goal": self.goal,
            "summary": self.summary,
            "steps": [s.to_dict() for s in self.steps],
            "verify_commands": list(self.verify_commands),
            "do_not_touch": list(self.do_not_touch),
            "raw_plan_text": self.raw_plan_text,
            "file_hashes": dict(self.file_hashes),
            "plan_hash": self.plan_hash or self.compute_hash(),
        }

    @staticmethod
    def from_dict(data: Dict[str, Any]) -> "ExecutionPlan":
        steps = [
            PlanStep.from_dict(s, default_id=idx)
            for idx, s in enumerate(data.get("steps") or [], 1)
            if isinstance(s, dict)
        ]
        plan = ExecutionPlan(
            goal=str(data.get("goal") or "").strip(),
            summary=str(data.get("summary") or "").strip(),
            steps=steps,
            verify_commands=_coerce_str_list(data.get("verify_commands")),
            do_not_touch=_coerce_str_list(data.get("do_not_touch")),
            raw_plan_text=str(data.get("raw_plan_text") or ""),
            file_hashes=dict(data.get("file_hashes") or {}),
            plan_hash=str(data.get("plan_hash") or ""),
        )
        if not plan.plan_hash:
            plan.plan_hash = plan.compute_hash()
        return plan

    def save(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.to_dict(), f, indent=2, ensure_ascii=False)
        os.replace(tmp, path)
        return path

    @staticmethod
    def load(path: Path) -> "ExecutionPlan":
        data = json.loads(path.read_text(encoding="utf-8"))
        return ExecutionPlan.from_dict(data)


def _sha256_file(path_str: str, workspace: str) -> Optional[str]:
    try:
        p = resolve_workspace_path(path_str, workspace=workspace)
        ws = Path(workspace).resolve()
        p.relative_to(ws)
        if not p.is_file():
            return None
        return hashlib.sha256(p.read_bytes()).hexdigest()
    except Exception:
        return None


_DNT_SNAP_IGNORED_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv"}


def _snapshot_do_not_touch(workspace: str, do_not_touch: List[str]) -> Dict[str, str]:
    """Captures rel_posix -> sha256 for files matching plan do_not_touch rules.
    Walks the full workspace tree ONLY when glob rules (*, ?, [) are present.
    """
    if not do_not_touch:
        return {}
    ws = Path(workspace).resolve()
    snap: Dict[str, str] = {}

    def _record_file(fp: Path):
        try:
            rel_posix = fp.resolve().relative_to(ws).as_posix()
        except Exception:
            return
        if rel_posix in snap:
            return
        if _matches_do_not_touch(rel_posix, str(ws), do_not_touch):
            try:
                snap[rel_posix] = hashlib.sha256(fp.read_bytes()).hexdigest()
            except Exception:
                pass

    explicit_rules: List[str] = []
    glob_rules: List[str] = []
    for rule in do_not_touch:
        r = str(rule).strip()
        if not r:
            continue
        if any(ch in r for ch in "*?["):
            glob_rules.append(r)
        else:
            explicit_rules.append(r)

    for r in explicit_rules:
        r_clean = r.replace("\\", "/").lstrip("./").rstrip("/")
        if not r_clean:
            continue
        try:
            target = resolve_workspace_path(r_clean, workspace=str(ws))
            if target.is_file():
                _record_file(target)
            elif target.is_dir():
                for root, dirnames, filenames in os.walk(target, followlinks=False):
                    dirnames[:] = [d for d in dirnames if d not in _DNT_SNAP_IGNORED_DIRS]
                    rp = Path(root)
                    for fname in filenames:
                        _record_file(rp / fname)
        except Exception:
            continue

    if glob_rules:
        for root, dirnames, filenames in os.walk(ws, followlinks=False):
            dirnames[:] = [d for d in dirnames if d not in _DNT_SNAP_IGNORED_DIRS]
            rp = Path(root)
            for fname in filenames:
                _record_file(rp / fname)

    return snap


def _diff_do_not_touch(before: Dict[str, str], after: Dict[str, str]) -> List[str]:
    """Returns sorted list of do_not_touch paths modified, deleted, or created."""
    violated = set()
    for k, old_h in before.items():
        if k not in after or after[k] != old_h:
            violated.add(k)
    for k in after:
        if k not in before:
            violated.add(k)
    return sorted(violated)


def _extract_json_block(text: str) -> Optional[Dict[str, Any]]:
    raw = (text or "").strip()
    m = re.search(r"<PLAN_JSON>\s*(.*?)\s*</PLAN_JSON>", raw, re.DOTALL | re.IGNORECASE)
    candidates = [m.group(1)] if m else []
    for fence in re.findall(r"```(?:json)?\s*(\{.*?\})\s*```", raw, re.DOTALL | re.IGNORECASE):
        candidates.append(fence)
    if raw.startswith("{") and raw.endswith("}"):
        candidates.append(raw)
    for cand in candidates:
        try:
            parsed = json.loads(cand.strip())
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            continue
    return None


def parse_plan_from_text(goal: str, text: str, workspace: str = ".") -> ExecutionPlan:
    clean_text = (text or "").strip()
    if not clean_text:
        return ExecutionPlan(
            goal=goal.strip(),
            summary="",
            steps=[],
            verify_commands=[],
            do_not_touch=[],
            raw_plan_text="",
            file_hashes={},
            plan_hash="",
        )

    parsed = _extract_json_block(clean_text)
    if parsed is not None:
        steps = [
            PlanStep.from_dict(s, default_id=idx)
            for idx, s in enumerate(parsed.get("steps") or [], 1)
            if isinstance(s, dict)
        ]
        summary = str(parsed.get("summary") or "").strip()
        verify_commands = _coerce_str_list(parsed.get("verify_commands"))
        do_not_touch = _coerce_str_list(parsed.get("do_not_touch"))
    else:
        summary = clean_text[:300]
        steps = [PlanStep(id=1, title="Execute plan", instructions=clean_text)]
        verify_commands = []
        do_not_touch = []

    file_hashes: Dict[str, str] = {}
    for s in steps:
        for f_rel in s.files:
            digest = _sha256_file(f_rel, workspace)
            if digest is not None:
                file_hashes[f_rel] = digest

    plan = ExecutionPlan(
        goal=goal.strip(),
        summary=summary,
        steps=steps,
        verify_commands=verify_commands,
        do_not_touch=do_not_touch,
        raw_plan_text=clean_text,
        file_hashes=file_hashes,
    )
    plan.plan_hash = plan.compute_hash()
    return plan


PLANNER_SYSTEM_PROMPT = """You are the AGX PLANNER (read-only architect).
Workspace: {workspace}

Rules:
1. You have READ-ONLY tools only (read_file, list_dir, search_files, git_diff, search_web, fetch_url). Never assume you can edit files or run shell commands.
2. Inspect only the files needed to produce a precise, minimal, actionable plan.
3. Return your final plan wrapped in <PLAN_JSON>...</PLAN_JSON> with this exact JSON schema:
{{
  "summary": "Brief high-level summary of changes",
  "steps": [
    {{
      "id": 1,
      "title": "Short imperative title",
      "files": ["relative/path.py"],
      "instructions": "Exact surgical edits with function names and snippets",
      "acceptance": "Concrete check for this step"
    }}
  ],
  "verify_commands": ["python -m unittest"],
  "do_not_touch": ["files or APIs not to modify"]
}}
4. If no test command applies, set "verify_commands": [].
"""

EXECUTOR_SYSTEM_PROMPT = """You are the AGX EXECUTOR (fast surgical coder).
Workspace: {workspace}

Rules:
1. Implement ONLY the single assigned step accurately and minimally.
2. Do NOT modify files listed in DO_NOT_TOUCH.
3. Use read_file / edit_file / write_file carefully. When done with the step, summarize what you changed in 1-2 concise sentences.
"""


class Orchestrator:
    def __init__(
        self,
        router: Any,
        workspace: str = ".",
        approval_mode: str = "smart",
        session_id: str = "default",
        agent: Optional[Any] = None,
        plans_dir: Optional[Path] = None,
    ):
        self.router = router
        self.workspace = str(Path(workspace).resolve()) if workspace else os.getcwd()
        self.approval_mode = (approval_mode or "smart").lower().strip()
        self.session_id = session_id or "default"
        self.agent = agent
        self.plans_dir = plans_dir or PLANS_DIR
        self.plan_file = self.plans_dir / f"{self.session_id}_plan.json"
        self.state = OrchestratorState.PLAN
        self.active_plan: Optional[ExecutionPlan] = None
        self.is_interrupted = False

    def _cancelled(self) -> bool:
        return bool(self.is_interrupted or (self.agent is not None and getattr(self.agent, "is_interrupted", False)))

    def _clear_cancel_flag(self) -> None:
        self.is_interrupted = False
        if self.agent is not None and hasattr(self.agent, "is_interrupted"):
            self.agent.is_interrupted = False

    def _run_role_loop(
        self,
        role: str,
        messages: List[Dict[str, Any]],
        schemas: List[Dict[str, Any]],
        policy: ToolPolicy,
        max_iterations: int = 8,
        on_content: Optional[Callable[[str], None]] = None,
        on_reasoning: Optional[Callable[[str], None]] = None,
        on_tool_start: Optional[Callable[[str, dict], None]] = None,
        on_tool_finish: Optional[Callable[[str, str], None]] = None,
        on_tool_delta: Optional[Callable[[str, str, str], None]] = None,
        on_route_selected: Optional[Callable[[str, str], None]] = None,
        confirmation_handler: Optional[Callable[[str, Dict[str, Any], str, str], bool]] = None,
        dnt_rules: Optional[List[str]] = None,
        dnt_baseline: Optional[Dict[str, str]] = None,
    ) -> tuple[str, Dict[str, Any]]:
        role_models = self.router.get_role_models(role)
        primary_model = role_models[0]
        fallbacks = role_models[1:]
        final_text = ""
        meta: Dict[str, Any] = {
            "status": "ok",
            "exhausted_iterations": False,
            "blocked_tools": [],
            "rejected_tools": [],
        }

        for _ in range(max_iterations):
            if self._cancelled():
                self.state = OrchestratorState.CANCELLED
                meta["status"] = "cancelled"
                return "", meta

            if hasattr(self.router, "resolve_role_effort"):
                role_effort = self.router.resolve_role_effort(role, primary_model)
            elif hasattr(self.router, "get_role_effort"):
                role_effort = self.router.get_role_effort(role)
            else:
                role_effort = None
            content, reasoning, tool_calls, _used = self.router.stream_completion(
                messages=messages,
                tools=schemas,
                on_content=on_content,
                on_reasoning=on_reasoning,
                on_route_selected=on_route_selected,
                on_tool_delta=on_tool_delta,
                model_override=primary_model,
                fallback_models=fallbacks,
                effort_override=role_effort,
                should_cancel=self._cancelled,
            )

            if self._cancelled():
                self.state = OrchestratorState.CANCELLED
                meta["status"] = "cancelled"
                return "", meta

            assistant_msg: Dict[str, Any] = {"role": "assistant", "content": content or None}
            if content:
                final_text = content
            if reasoning:
                assistant_msg["reasoning"] = reasoning

            if not tool_calls:
                messages.append(assistant_msg)
                break

            tc_entries = []
            for tc in tool_calls:
                entry = {
                    "id": tc["id"],
                    "type": "function",
                    "function": {"name": tc["name"], "arguments": json.dumps(tc["arguments"])},
                }
                if tc.get("extra_content") is not None:
                    entry["extra_content"] = tc["extra_content"]
                tc_entries.append(entry)
            assistant_msg["tool_calls"] = tc_entries
            messages.append(assistant_msg)

            processed_ids = set()
            try:
                for tc in tool_calls:
                    if self._cancelled():
                        self.state = OrchestratorState.CANCELLED
                        meta["status"] = "cancelled"
                        return "", meta

                    name = tc["name"]
                    args = tc["arguments"]
                    call_id = tc["id"]

                    decision, risk, reason = policy.check(name, args)
                    if decision == "deny":
                        msg = f"Error: {reason}"
                        meta["blocked_tools"].append(f"{name}: {reason}")
                        if on_tool_finish:
                            on_tool_finish(name, msg)
                        messages.append({"role": "tool", "tool_call_id": call_id, "name": name, "content": msg})
                        processed_ids.add(call_id)
                        continue

                    if decision == "approve":
                        c_handler = confirmation_handler or (
                            lambda n, a, r, rl: ask_confirmation_terminal(n, a, r, risk_level=rl, workspace=self.workspace)
                        )
                        if not c_handler(name, args, reason, risk):
                            cancel_msg = f"⚠️ SAFETY CANCELLED: Action rejected by user ('{reason}')."
                            meta["rejected_tools"].append(f"{name}: {reason}")
                            if on_tool_finish:
                                on_tool_finish(name, cancel_msg)
                            messages.append({"role": "tool", "tool_call_id": call_id, "name": name, "content": cancel_msg})
                            processed_ids.add(call_id)
                            continue

                    if on_tool_start:
                        on_tool_start(name, args)
                    result = execute_tool(name, args, router=self.router, workspace=self.workspace, agent=self.agent)
                    if name == "run_command" and dnt_rules and dnt_baseline is not None:
                        violations = _diff_do_not_touch(dnt_baseline, _snapshot_do_not_touch(self.workspace, dnt_rules))
                        if violations:
                            viol_msg = (
                                f"Error: do_not_touch integrity violation after run_command ({', '.join(violations)}). "
                                "Files were NOT automatically restored; inspect or revert manually (e.g. git restore)."
                            )
                            meta["blocked_tools"].append(
                                f"run_command: do_not_touch integrity violation ({', '.join(violations)}). "
                                "Files were NOT automatically restored; inspect or revert manually (e.g. git restore)."
                            )
                            meta["status"] = "failed"
                            if on_tool_finish:
                                on_tool_finish(name, viol_msg)
                            messages.append({"role": "tool", "tool_call_id": call_id, "name": name, "content": viol_msg})
                            processed_ids.add(call_id)
                            return final_text, meta
                    if on_tool_finish:
                        on_tool_finish(name, result)
                    messages.append({"role": "tool", "tool_call_id": call_id, "name": name, "content": str(result)})
                    processed_ids.add(call_id)
            finally:
                for rem_tc in tool_calls:
                    if rem_tc["id"] not in processed_ids:
                        messages.append({
                            "role": "tool",
                            "tool_call_id": rem_tc["id"],
                            "name": rem_tc["name"],
                            "content": "⚠️ Tool execution aborted before completion.",
                        })
        else:
            meta["exhausted_iterations"] = True
            meta["status"] = "failed"

        return final_text, meta

    def plan_phase(
        self,
        goal: str,
        max_iterations: int = 8,
        on_content: Optional[Callable[[str], None]] = None,
        on_reasoning: Optional[Callable[[str], None]] = None,
        on_tool_start: Optional[Callable[[str, dict], None]] = None,
        on_tool_finish: Optional[Callable[[str, str], None]] = None,
        on_tool_delta: Optional[Callable[[str, str, str], None]] = None,
        on_route_selected: Optional[Callable[[str, str], None]] = None,
        confirmation_handler: Optional[Callable[[str, Dict[str, Any], str, str], bool]] = None,
    ) -> Optional[ExecutionPlan]:
        if self._cancelled():
            self.state = OrchestratorState.CANCELLED
            self.active_plan = None
            self._clear_cancel_flag()
            return None

        self.state = OrchestratorState.PLAN
        policy = ToolPolicy(role="planner", workspace=self.workspace, approval_mode=self.approval_mode)
        messages = [
            {"role": "system", "content": PLANNER_SYSTEM_PROMPT.format(workspace=self.workspace)},
            {"role": "user", "content": goal},
        ]
        plan_text, meta = self._run_role_loop(
            role="planner",
            messages=messages,
            schemas=PLANNER_TOOL_SCHEMAS,
            policy=policy,
            max_iterations=max_iterations,
            on_content=on_content,
            on_reasoning=on_reasoning,
            on_tool_start=on_tool_start,
            on_tool_finish=on_tool_finish,
            on_tool_delta=on_tool_delta,
            on_route_selected=on_route_selected,
            confirmation_handler=confirmation_handler,
        )
        if meta["status"] == "cancelled" or self._cancelled():
            self.state = OrchestratorState.CANCELLED
            self.active_plan = None
            self._clear_cancel_flag()
            return None
        if meta["exhausted_iterations"] or not (plan_text or "").strip():
            self.state = OrchestratorState.FAILED
            self.active_plan = None
            return None

        plan = parse_plan_from_text(goal, plan_text, workspace=self.workspace)
        if not plan.steps:
            self.state = OrchestratorState.FAILED
            self.active_plan = None
            return None

        plan.save(self.plan_file)
        self.active_plan = plan
        self.state = OrchestratorState.AWAIT_APPROVAL
        return plan

    def _stale_file_notice(self, step: PlanStep, plan: ExecutionPlan) -> str:
        changed = []
        for f_rel in step.files:
            old_hash = plan.file_hashes.get(f_rel)
            if old_hash is None:
                continue
            new_hash = _sha256_file(f_rel, self.workspace)
            if new_hash != old_hash:
                changed.append(f_rel)
        if not changed:
            return ""
        return (
            "[STALE_FILE_NOTICE] The following files changed since planning and MUST be re-read before editing: "
            + ", ".join(changed)
            + "\n\n"
        )

    def _run_verify_commands(
        self,
        commands: List[str],
        exec_policy: ToolPolicy,
        confirmation_handler: Optional[Callable[[str, Dict[str, Any], str, str], bool]] = None,
        dnt_rules: Optional[List[str]] = None,
        dnt_baseline: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        for cmd in commands:
            if self._cancelled():
                return {"status": "CANCELLED", "command": cmd, "output": "Cancelled by user", "returncode": -1}

            decision, risk, reason = exec_policy.check("run_command", {"command": cmd})
            if decision == "deny":
                return {"status": "FAILED", "command": cmd, "output": reason, "returncode": -1}
            if decision == "approve":
                c_handler = confirmation_handler or (
                    lambda n, a, r, rl: ask_confirmation_terminal(n, a, r, risk_level=rl, workspace=self.workspace)
                )
                if not c_handler("run_command", {"command": cmd}, reason, risk):
                    return {"status": "CANCELLED", "command": cmd, "output": "Verification command rejected by user", "returncode": -1}

            try:
                proc = subprocess.run(
                    get_shell_command(cmd),
                    cwd=self.workspace,
                    capture_output=True,
                    text=True,
                    timeout=120,
                    encoding="utf-8",
                    errors="replace",
                )
                if dnt_rules and dnt_baseline is not None:
                    violations = _diff_do_not_touch(dnt_baseline, _snapshot_do_not_touch(self.workspace, dnt_rules))
                    if violations:
                        return {
                            "status": "FAILED",
                            "command": cmd,
                            "output": (
                                f"do_not_touch integrity violation ({', '.join(violations)}). "
                                "Files were NOT automatically restored; inspect or revert manually (e.g. git restore)."
                            ),
                            "returncode": -1,
                        }
                out = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
                if proc.returncode != 0:
                    return {"status": "FAILED", "command": cmd, "output": out[-3000:], "returncode": proc.returncode}
            except Exception as e:
                return {"status": "FAILED", "command": cmd, "output": str(e), "returncode": -1}

        return {"status": "PASSED", "command": "", "output": "", "returncode": 0}

    def execute_phase(
        self,
        plan: ExecutionPlan,
        approved_hash: str,
        max_step_iterations: int = 8,
        max_repair_rounds: int = 2,
        on_content: Optional[Callable[[str], None]] = None,
        on_reasoning: Optional[Callable[[str], None]] = None,
        on_tool_start: Optional[Callable[[str, dict], None]] = None,
        on_tool_finish: Optional[Callable[[str, str], None]] = None,
        on_tool_delta: Optional[Callable[[str, str, str], None]] = None,
        on_route_selected: Optional[Callable[[str, str], None]] = None,
        confirmation_handler: Optional[Callable[[str, Dict[str, Any], str, str], bool]] = None,
    ) -> Dict[str, Any]:
        actual_hash = plan.compute_hash()
        if not approved_hash or approved_hash != actual_hash or (plan.plan_hash and plan.plan_hash != actual_hash):
            self.state = OrchestratorState.CANCELLED
            raise ValueError("Plan approval hash mismatch")

        self.active_plan = plan
        self.state = OrchestratorState.EXECUTE
        exec_policy = ToolPolicy(
            role="executor",
            workspace=self.workspace,
            approval_mode=self.approval_mode,
            do_not_touch=plan.do_not_touch,
        )
        planner_policy = ToolPolicy(role="planner", workspace=self.workspace, approval_mode=self.approval_mode)

        dnt_block = "\n".join(f"- {d}" for d in plan.do_not_touch) if plan.do_not_touch else "- (none)"
        dnt_baseline = _snapshot_do_not_touch(self.workspace, plan.do_not_touch)
        step_reports: List[str] = []

        for step in plan.steps:
            if self._cancelled():
                self.state = OrchestratorState.CANCELLED
                self._clear_cancel_flag()
                return {"state": self.state.value, "verified": False, "verification_status": "CANCELLED", "steps": step_reports}

            stale_notice = self._stale_file_notice(step, plan)
            files_list = ", ".join(step.files) if step.files else "(unspecified)"
            step_prompt = (
                f"{stale_notice}"
                f"PLAN_SUMMARY: {plan.summary}\n"
                f"DO_NOT_TOUCH:\n{dnt_block}\n\n"
                f"ASSIGNED STEP #{step.id}: {step.title}\n"
                f"TARGET_FILES: {files_list}\n"
                f"INSTRUCTIONS:\n{step.instructions}\n"
                f"ACCEPTANCE: {step.acceptance}\n"
            )
            # Completely fresh history per step (no Planner tool_calls / thought_signature leakage)
            executor_messages: List[Dict[str, Any]] = [
                {"role": "system", "content": EXECUTOR_SYSTEM_PROMPT.format(workspace=self.workspace)},
                {"role": "user", "content": step_prompt},
            ]
            step_out, step_meta = self._run_role_loop(
                role="executor",
                messages=executor_messages,
                schemas=EXECUTOR_TOOL_SCHEMAS,
                policy=exec_policy,
                max_iterations=max_step_iterations,
                on_content=on_content,
                on_reasoning=on_reasoning,
                on_tool_start=on_tool_start,
                on_tool_finish=on_tool_finish,
                on_tool_delta=on_tool_delta,
                on_route_selected=on_route_selected,
                confirmation_handler=confirmation_handler,
                dnt_rules=plan.do_not_touch,
                dnt_baseline=dnt_baseline,
            )
            if step_meta["status"] == "cancelled" or self._cancelled():
                step.status = "cancelled"
                plan.save(self.plan_file)
                self.state = OrchestratorState.CANCELLED
                self._clear_cancel_flag()
                return {"state": self.state.value, "verified": False, "verification_status": "CANCELLED", "steps": step_reports}

            mutating_blocked = [
                x for x in (step_meta["rejected_tools"] + step_meta["blocked_tools"])
                if x.split(":", 1)[0].strip() in ("write_file", "edit_file", "run_command")
            ]
            if step_meta["exhausted_iterations"] or mutating_blocked:
                step.status = "failed"
                plan.save(self.plan_file)
                self.state = OrchestratorState.FAILED
                reason = "max iterations reached" if step_meta["exhausted_iterations"] else "; ".join(mutating_blocked)
                step_reports.append(f"Step {step.id} ({step.title}): FAILED ({reason})")
                return {
                    "state": self.state.value,
                    "verified": False,
                    "verification_status": f"FAILED (Step {step.id}: {reason})",
                    "steps": step_reports,
                }

            step.status = "done"
            step_reports.append(f"Step {step.id} ({step.title}): {step_out.strip()[:200]}")
            plan.save(self.plan_file)

        # VERIFY phase
        self.state = OrchestratorState.VERIFY
        if not plan.verify_commands:
            self.state = OrchestratorState.DONE
            return {
                "state": self.state.value,
                "verified": False,
                "verification_status": "UNVERIFIED (no verify_commands in plan)",
                "steps": step_reports,
            }

        replan_count = 0
        verify_res = self._run_verify_commands(
            plan.verify_commands,
            exec_policy,
            confirmation_handler=confirmation_handler,
            dnt_rules=plan.do_not_touch,
            dnt_baseline=dnt_baseline,
        )
        for repair_round in range(1, max_repair_rounds + 1):
            if verify_res["status"] == "PASSED":
                break
            if verify_res["status"] == "CANCELLED":
                self.state = OrchestratorState.CANCELLED
                self._clear_cancel_flag()
                return {"state": self.state.value, "verified": False, "verification_status": "CANCELLED", "steps": step_reports}

            fix_guidance = f"Fix the failure for command `{verify_res['command']}`."
            if repair_round >= 2 and replan_count < 1:
                replan_count += 1
                replan_msgs = [
                    {"role": "system", "content": PLANNER_SYSTEM_PROMPT.format(workspace=self.workspace)},
                    {
                        "role": "user",
                        "content": (
                            f"Verification failed after repair attempt 1.\n"
                            f"Command: {verify_res['command']}\n"
                            f"Exit Code: {verify_res['returncode']}\n"
                            f"Output:\n{verify_res['output']}\n\n"
                            f"Provide a concise revised repair plan."
                        ),
                    },
                ]
                fix_guidance, replan_meta = self._run_role_loop(
                    role="planner",
                    messages=replan_msgs,
                    schemas=PLANNER_TOOL_SCHEMAS,
                    policy=planner_policy,
                    max_iterations=4,
                    on_content=on_content,
                    on_reasoning=on_reasoning,
                    on_tool_start=on_tool_start,
                    on_tool_finish=on_tool_finish,
                    on_tool_delta=on_tool_delta,
                    on_route_selected=on_route_selected,
                    confirmation_handler=confirmation_handler,
                )
                if replan_meta["status"] == "cancelled" or self._cancelled():
                    self.state = OrchestratorState.CANCELLED
                    self._clear_cancel_flag()
                    return {"state": self.state.value, "verified": False, "verification_status": "CANCELLED", "steps": step_reports}

            repair_msgs = [
                {"role": "system", "content": EXECUTOR_SYSTEM_PROMPT.format(workspace=self.workspace)},
                {
                    "role": "user",
                    "content": (
                        f"Verification command `{verify_res['command']}` failed (exit {verify_res['returncode']}).\n"
                        f"Output:\n{verify_res['output']}\n\n"
                        f"Guidance:\n{fix_guidance}\n"
                        f"DO_NOT_TOUCH:\n{dnt_block}"
                    ),
                },
            ]
            _, repair_meta = self._run_role_loop(
                role="executor",
                messages=repair_msgs,
                schemas=EXECUTOR_TOOL_SCHEMAS,
                policy=exec_policy,
                max_iterations=max_step_iterations,
                on_content=on_content,
                on_reasoning=on_reasoning,
                on_tool_start=on_tool_start,
                on_tool_finish=on_tool_finish,
                on_tool_delta=on_tool_delta,
                on_route_selected=on_route_selected,
                confirmation_handler=confirmation_handler,
                dnt_rules=plan.do_not_touch,
                dnt_baseline=dnt_baseline,
            )
            if repair_meta["status"] == "cancelled" or self._cancelled():
                self.state = OrchestratorState.CANCELLED
                self._clear_cancel_flag()
                return {"state": self.state.value, "verified": False, "verification_status": "CANCELLED", "steps": step_reports}
            verify_res = self._run_verify_commands(
                plan.verify_commands,
                exec_policy,
                confirmation_handler=confirmation_handler,
                dnt_rules=plan.do_not_touch,
                dnt_baseline=dnt_baseline,
            )

        if verify_res["status"] == "PASSED":
            self.state = OrchestratorState.DONE
            return {"state": self.state.value, "verified": True, "verification_status": "PASSED", "steps": step_reports}
        if verify_res["status"] == "CANCELLED":
            self.state = OrchestratorState.CANCELLED
            self._clear_cancel_flag()
            return {"state": self.state.value, "verified": False, "verification_status": "CANCELLED", "steps": step_reports}

        self.state = OrchestratorState.FAILED
        return {
            "state": self.state.value,
            "verified": False,
            "verification_status": f"FAILED ({verify_res['command']}: exit {verify_res['returncode']})",
            "steps": step_reports,
        }
