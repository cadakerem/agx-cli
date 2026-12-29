import json
import logging
import re
import time
from typing import List, Dict, Any, Callable, Optional, Tuple
from openai import OpenAI
from agx.config import (
    PROVIDERS,
    LOG_FILE,
    VERIFIED_CODING_MODELS,
    DEFAULT_MODEL,
    META_MODEL_MODES,
    SUPPORTED_EFFORTS,
    get_default_role_models,
    normalize_model_mode,
    load_orchestrator_config,
    save_orchestrator_config,
    is_local_provider,
    get_local_timeout,
    is_loopback_url,
)

_UNSET = object()
from agx.usage import TRACKER
from agx.ui import sanitize_surrogates

logger = logging.getLogger("agx_router")
logger.setLevel(logging.DEBUG)
file_handler = logging.FileHandler(LOG_FILE, encoding="utf-8")
file_handler.setFormatter(logging.Formatter("[%(asctime)s] [%(levelname)s] %(message)s"))
logger.addHandler(file_handler)

class RouterError(Exception):
    pass

def _compute_max_tokens(provider: str, est_input_tokens: int) -> int:
    """Computes safe max_tokens strictly respecting provider TPM ceilings."""
    if provider == "groq":
        hard_budget = 8000 - est_input_tokens
        if hard_budget <= 0:
            raise RouterError(
                f"Estimated input ({est_input_tokens} tokens) exceeds Groq 8000 TPM budget."
            )
        soft_budget = 7950 - est_input_tokens
        effective = soft_budget if soft_budget > 0 else hard_budget
        return min(4096, max(1, min(hard_budget, effective)))
    return 8192


def resolve_local_model(router: Any) -> Optional[str]:
    """Returns the local model (Ollama/LM Studio) to pin if the router is using a local Executor or model."""
    if router is None:
        return None
    get_prov = getattr(router, "get_provider_for_model", None)
    if not callable(get_prov):
        return None
    current = getattr(router, "current_model", None)
    if not isinstance(current, str) or not current.strip():
        return None
    try:
        if current == "orchestrator":
            executor = getattr(router, "executor_model", None)
            if (
                isinstance(executor, str)
                and executor.strip()
                and is_local_provider(get_prov(executor))
            ):
                return executor
            return None
        if is_local_provider(get_prov(current)):
            return current
    except Exception:
        return None
    return None


def is_local_model(model_id: str, router: Any = None) -> bool:
    """Returns True if model_id routes to a registered local provider (Ollama, LM Studio, etc.)."""
    if not isinstance(model_id, str) or not model_id.strip():
        return False
    if router is not None and callable(getattr(router, "get_provider_for_model", None)):
        return is_local_provider(router.get_provider_for_model(model_id))
    m_lower = model_id.lower()
    for prov_name, cfg in PROVIDERS.items():
        prefix = cfg.get("prefix")
        if prefix and m_lower.startswith(prefix):
            return bool(cfg.get("local", False))
    return False


# Backwards-compatible alias
resolve_local_ollama_model = resolve_local_model


_ALLOWED_MSG_KEYS = {"role", "content", "name", "tool_calls", "tool_call_id"}


def _close_stream_if_cancelled(stream: Any, should_cancel: Optional[Callable[[], bool]]) -> bool:
    if should_cancel and should_cancel():
        if hasattr(stream, "close"):
            try:
                stream.close()
            except Exception:
                pass
        return True
    return False


class LLMRouter:
    def __init__(
        self,
        current_model: str = DEFAULT_MODEL,
        planner_model: Optional[str] = None,
        executor_model: Optional[str] = None,
        planner_fallbacks: Optional[List[str]] = None,
        executor_fallbacks: Optional[List[str]] = None,
        planner_effort: Optional[str] = None,
        executor_effort: Optional[str] = None,
    ):
        self.current_model = normalize_model_mode(current_model)
        self.current_effort: Optional[str] = None
        self.pinned_effort: Optional[str] = None
        self.config_warnings: List[str] = []
        orch_cfg = load_orchestrator_config()
        default_planner, default_executor = get_default_role_models()

        planner_from_cfg = False
        raw_planner = (planner_model if planner_model is not None else orch_cfg["planner_model"]).strip()
        if not raw_planner or raw_planner.lower() in META_MODEL_MODES:
            warn_msg = f"Invalid planner model '{raw_planner}' ignored; falling back to default '{default_planner}'."
            logger.warning(warn_msg)
            self.config_warnings.append(warn_msg)
            self.planner_model = default_planner
        else:
            self.planner_model = raw_planner
            planner_from_cfg = planner_model is None

        executor_from_cfg = False
        raw_executor = (executor_model if executor_model is not None else orch_cfg["executor_model"]).strip()
        if not raw_executor or raw_executor.lower() in META_MODEL_MODES:
            warn_msg = f"Invalid executor model '{raw_executor}' ignored; falling back to default '{default_executor}'."
            logger.warning(warn_msg)
            self.config_warnings.append(warn_msg)
            self.executor_model = default_executor
        else:
            self.executor_model = raw_executor
            executor_from_cfg = executor_model is None

        raw_p_fbs = list(planner_fallbacks) if planner_fallbacks is not None else list(orch_cfg["planner_fallbacks"])
        self.planner_fallbacks = []
        for m in raw_p_fbs:
            ms = str(m).strip()
            if not ms:
                continue
            if ms.lower() in META_MODEL_MODES:
                warn_msg = f"Ignored invalid meta-mode fallback '{ms}' for planner."
                logger.warning(warn_msg)
                self.config_warnings.append(warn_msg)
                continue
            self.planner_fallbacks.append(ms)

        raw_e_fbs = list(executor_fallbacks) if executor_fallbacks is not None else list(orch_cfg["executor_fallbacks"])
        self.executor_fallbacks = []
        for m in raw_e_fbs:
            ms = str(m).strip()
            if not ms:
                continue
            if ms.lower() in META_MODEL_MODES:
                warn_msg = f"Ignored invalid meta-mode fallback '{ms}' for executor."
                logger.warning(warn_msg)
                self.config_warnings.append(warn_msg)
                continue
            self.executor_fallbacks.append(ms)

        raw_p_eff = (
            planner_effort
            if planner_effort is not None
            else (orch_cfg.get("planner_effort") if planner_from_cfg else None)
        )
        raw_e_eff = (
            executor_effort
            if executor_effort is not None
            else (orch_cfg.get("executor_effort") if executor_from_cfg else None)
        )
        self.planner_effort: Optional[str] = (
            raw_p_eff.strip().lower()
            if isinstance(raw_p_eff, str) and raw_p_eff.strip().lower() in SUPPORTED_EFFORTS
            else ("high" if self.planner_model.lower().endswith("-high") else None)
        )
        self.executor_effort: Optional[str] = (
            raw_e_eff.strip().lower()
            if isinstance(raw_e_eff, str) and raw_e_eff.strip().lower() in SUPPORTED_EFFORTS
            else ("high" if self.executor_model.lower().endswith("-high") else None)
        )

        self.clients: Dict[str, OpenAI] = {}
        self.non_local_warnings: List[str] = []
        self._init_clients()

    def resolve_role_effort(self, role: str, model_id: Optional[str] = None) -> Optional[str]:
        """Resolves effective effort: pinned_effort > saved role effort > model default."""
        r = (role or "executor").lower().strip()
        target_model = (model_id or (self.planner_model if r == "planner" else self.executor_model)).strip()
        pinned = getattr(self, "pinned_effort", None)
        if pinned:
            return pinned
        saved = self.planner_effort if r == "planner" else self.executor_effort
        if saved:
            return saved
        if target_model.lower().endswith("-high"):
            return "high"
        if self.get_provider_for_model(target_model) == "gemini":
            return "low"
        return None

    def get_role_effort(self, role: str) -> Optional[str]:
        r = (role or "executor").lower().strip()
        if r == "planner":
            return self.planner_effort or ("high" if self.planner_model.lower().endswith("-high") else None)
        return self.executor_effort or ("high" if self.executor_model.lower().endswith("-high") else None)

    def is_orchestrator_mode(self) -> bool:
        return self.current_model == "orchestrator"

    def set_orchestrator_models(
        self,
        planner_model: Optional[str] = None,
        executor_model: Optional[str] = None,
        planner_fallbacks: Optional[List[str]] = None,
        executor_fallbacks: Optional[List[str]] = None,
        planner_effort: Any = _UNSET,
        executor_effort: Any = _UNSET,
        persist: bool = True,
    ) -> Dict[str, Any]:
        if planner_model is not None and planner_model.strip():
            cleaned = planner_model.strip()
            if cleaned.lower() in META_MODEL_MODES:
                raise ValueError(
                    "Cannot assign meta mode 'orchestrator' as a Planner/Executor model; choose a concrete model ID."
                )
            self.planner_model = cleaned
            if planner_effort is _UNSET:
                self.planner_effort = "high" if cleaned.lower().endswith("-high") else None
        if executor_model is not None and executor_model.strip():
            cleaned = executor_model.strip()
            if cleaned.lower() in META_MODEL_MODES:
                raise ValueError(
                    "Cannot assign meta mode 'orchestrator' as a Planner/Executor model; choose a concrete model ID."
                )
            self.executor_model = cleaned
            if executor_effort is _UNSET:
                self.executor_effort = "high" if cleaned.lower().endswith("-high") else None
        if planner_effort is not _UNSET:
            if planner_effort is None:
                self.planner_effort = None
            elif isinstance(planner_effort, str) and planner_effort.strip().lower() in SUPPORTED_EFFORTS:
                self.planner_effort = planner_effort.strip().lower()
            else:
                raise ValueError(f"Unsupported effort '{planner_effort}'. Choose one of: {', '.join(SUPPORTED_EFFORTS)}.")
        if executor_effort is not _UNSET:
            if executor_effort is None:
                self.executor_effort = None
            elif isinstance(executor_effort, str) and executor_effort.strip().lower() in SUPPORTED_EFFORTS:
                self.executor_effort = executor_effort.strip().lower()
            else:
                raise ValueError(f"Unsupported effort '{executor_effort}'. Choose one of: {', '.join(SUPPORTED_EFFORTS)}.")
        if planner_fallbacks is not None:
            self.planner_fallbacks = [
                str(m).strip()
                for m in planner_fallbacks
                if str(m).strip() and str(m).strip().lower() not in META_MODEL_MODES
            ]
        if executor_fallbacks is not None:
            self.executor_fallbacks = [
                str(m).strip()
                for m in executor_fallbacks
                if str(m).strip() and str(m).strip().lower() not in META_MODEL_MODES
            ]
        cfg = {
            "planner_model": self.planner_model,
            "executor_model": self.executor_model,
            "planner_effort": self.planner_effort,
            "executor_effort": self.executor_effort,
            "planner_fallbacks": self.planner_fallbacks,
            "executor_fallbacks": self.executor_fallbacks,
        }
        if persist:
            save_orchestrator_config(cfg)
        return cfg

    def get_local_ollama_model(self) -> Optional[str]:
        return resolve_local_model(self)

    def get_role_models(self, role: str) -> List[str]:
        """Returns [primary, *explicit_fallbacks] for 'planner' or 'executor', isolating local providers."""
        r = (role or "executor").lower().strip()
        if r == "planner":
            primary = self.planner_model
            fbs = self.planner_fallbacks
        else:
            primary = self.executor_model
            fbs = self.executor_fallbacks
        if is_local_provider(self.get_provider_for_model(primary)):
            return [primary]
        seen = [primary]
        for m in fbs:
            if m and m not in seen:
                seen.append(m)
        return seen

    def _init_clients(self):
        self.non_local_warnings = []
        local_timeout = get_local_timeout()
        for provider_name, cfg in PROVIDERS.items():
            api_key = cfg.get("api_key")
            base_url = cfg.get("base_url")
            if cfg.get("local"):
                resolved_url = base_url or ("http://localhost:1234/v1" if provider_name == "lmstudio" else "http://localhost:11434/v1")
                if not is_loopback_url(resolved_url):
                    warn_msg = f"Warning: '{provider_name}' base URL '{resolved_url}' is NOT a loopback address (not local)."
                    logger.warning(warn_msg)
                    self.non_local_warnings.append(warn_msg)
                try:
                    client_kwargs: Dict[str, Any] = {
                        "base_url": resolved_url,
                        "api_key": api_key or "local",
                        "timeout": local_timeout,
                        "max_retries": 1,
                    }
                    if is_loopback_url(resolved_url):
                        import httpx
                        client_kwargs["http_client"] = httpx.Client(trust_env=False, timeout=local_timeout)
                    self.clients[provider_name] = OpenAI(**client_kwargs)
                    logger.info(f"Initialized local client for provider: {provider_name} ({resolved_url}, timeout={local_timeout}s)")
                except Exception as e:
                    logger.error(f"Failed to initialize local client for {provider_name}: {e}")
                continue

            if api_key and not api_key.startswith("buraya_"):
                try:
                    timeout = 65.0 if provider_name == "gemini" else 40.0
                    default_headers = None
                    if provider_name == "openrouter":
                        default_headers = {
                            "HTTP-Referer": "https://github.com/cadakerem/agx-cli",
                            "X-Title": "AGX Coding Assistant"
                        }
                    self.clients[provider_name] = OpenAI(
                        base_url=base_url,
                        api_key=api_key,
                        timeout=timeout,
                        max_retries=1,
                        default_headers=default_headers
                    )
                    logger.info(f"Initialized client for provider: {provider_name}")
                except Exception as e:
                    logger.error(f"Failed to initialize client for {provider_name}: {e}")

    def get_provider_for_model(self, model_id: str) -> str:
        m_lower = (model_id or "").lower().strip()
        # 1. Explicit provider prefix ALWAYS wins (prevents ollama/codestral -> mistral leaks)
        for prov_name, cfg in PROVIDERS.items():
            prefix = cfg.get("prefix")
            if prefix and m_lower.startswith(prefix):
                return prov_name
        if m_lower.startswith("codestral/"):
            return "mistral"

        # 2. Exact verified catalog ID match
        for m in VERIFIED_CODING_MODELS:
            if m["id"] == model_id:
                return m["provider"]

        # 3. Substring heuristics last
        if "lmstudio" in m_lower:
            return "lmstudio"
        if "ollama" in m_lower:
            return "ollama"
        if "gemini" in m_lower:
            return "gemini"
        if "openrouter" in m_lower:
            return "openrouter"
        if "github" in m_lower:
            return "github"
        if "codestral" in m_lower:
            return "mistral"
        if "nvidia" in m_lower or "nemotron" in m_lower:
            return "nvidia"
        return "groq"

    def set_model(self, model_id: str, effort: Optional[str] = None) -> bool:
        model_id = normalize_model_mode(model_id)
        self.current_model = model_id
        if effort:
            self.current_effort = effort.lower().strip()
            self.pinned_effort = self.current_effort
        elif "xhigh" in model_id.lower():
            self.current_effort = "xhigh"
            self.pinned_effort = "xhigh"
        elif "high" in model_id.lower():
            self.current_effort = "high"
            self.pinned_effort = "high"
        elif "gemini" in model_id.lower():
            self.pinned_effort = None
            if not getattr(self, "current_effort", None):
                self.current_effort = "low"
        else:
            self.current_effort = None
            self.pinned_effort = None
        return True

    def stream_completion(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        on_content: Optional[Callable[[str], None]] = None,
        on_reasoning: Optional[Callable[[str], None]] = None,
        on_route_selected: Optional[Callable[[str, str], None]] = None,
        on_tool_delta: Optional[Callable[[str, str, str], None]] = None,
        model_override: Optional[str] = None,
        fallback_models: Optional[List[str]] = None,
        effort_override: Optional[str] = None,
        should_cancel: Optional[Callable[[], bool]] = None
    ) -> Tuple[str, str, List[Dict[str, Any]], str]:
        tools_tokens = (len(json.dumps(tools)) // 4) if tools else 0

        if model_override:
            primary_model = model_override
            route_reason = f"Explicit Role/Override ({model_override})"
            if is_local_provider(self.get_provider_for_model(primary_model)):
                candidate_models = [primary_model]
            else:
                candidate_models = [primary_model]
                for fb in (fallback_models or []):
                    if fb and fb not in candidate_models:
                        candidate_models.append(fb)
            if on_route_selected:
                on_route_selected(primary_model, route_reason)
        elif self.current_model == "orchestrator":
            candidate_models = self.get_role_models("executor")
            primary_model = candidate_models[0]
            route_reason = f"Orchestrator Executor ({primary_model})"
            self.current_effort = self.resolve_role_effort("executor", primary_model)
            if on_route_selected:
                on_route_selected(primary_model, route_reason)
        else:
            primary_model = self.current_model
            if on_route_selected:
                on_route_selected(primary_model, f"Manual Pin ({primary_model})")
            # Respect explicit user pin: never silently fall back to cloud/other models
            candidate_models = [primary_model]

        last_error = None
        last_failure_reason: Optional[str] = None
        for model_id in candidate_models:
            if should_cancel and should_cancel():
                break

            provider = self.get_provider_for_model(model_id)
            client = self.clients.get(provider)
            if not client:
                logger.warning(f"No active API key or client for provider '{provider}'. Skipping '{model_id}'.")
                continue

            if model_id != primary_model and on_route_selected:
                reason_suffix = f" ({last_failure_reason})" if last_failure_reason else ""
                on_route_selected(model_id, f"Fallback from {primary_model}{reason_suffix}")

            logger.info(f"Attempting inference with: {model_id} via {provider}")
            emitted_content = False
            try:
                full_content = ""
                full_reasoning = ""
                tool_calls_map = {}

                extra_body = {}
                if provider == "nvidia" and "nemotron" in model_id.lower():
                    extra_body["chat_template_kwargs"] = {"enable_thinking": True}

                api_model = model_id
                if provider == "gemini" and model_id.startswith("gemini/"):
                    api_model = model_id[7:]
                    if api_model.endswith("-high"):
                        api_model = api_model[:-5]
                elif provider == "openrouter" and model_id.startswith("openrouter/"):
                    api_model = model_id[11:]
                elif provider == "github" and model_id.startswith("github/"):
                    api_model = model_id[7:]
                elif provider == "mistral" and (model_id.startswith("mistral/") or model_id.startswith("codestral/")):
                    api_model = model_id.split("/", 1)[-1]
                elif provider == "ollama" and model_id.startswith("ollama/"):
                    api_model = model_id[7:]
                elif provider == "lmstudio" and model_id.startswith("lmstudio/"):
                    api_model = model_id[9:]

                clean_messages = []
                for m in messages:
                    cm = {k: v for k, v in m.items() if k in _ALLOWED_MSG_KEYS}
                    if "content" in cm and isinstance(cm["content"], str):
                        cm["content"] = sanitize_surrogates(cm["content"])
                    if "tool_calls" in cm and isinstance(cm["tool_calls"], list):
                        sanitized_tcs = []
                        for tc in cm["tool_calls"]:
                            if not isinstance(tc, dict):
                                continue
                            tc_copy = dict(tc)
                            if provider != "gemini":
                                tc_copy.pop("extra_content", None)
                            sanitized_tcs.append(tc_copy)
                        cm["tool_calls"] = sanitized_tcs
                    clean_messages.append(cm)

                est_input_chars = 0
                for m in clean_messages:
                    est_input_chars += len(str(m.get("content", "") or ""))
                    for tc in m.get("tool_calls", []) or []:
                        fn = tc.get("function", {}) if isinstance(tc, dict) else {}
                        est_input_chars += len(str(fn.get("name", "") or ""))
                        est_input_chars += len(str(fn.get("arguments", "") or ""))
                est_input_tokens = (est_input_chars // 4) + tools_tokens

                kwargs = {
                    "model": api_model,
                    "messages": clean_messages,
                    "temperature": 0.2,
                    "max_tokens": _compute_max_tokens(provider, est_input_tokens),
                    "stream": True
                }
                if provider == "gemini":
                    if effort_override:
                        raw_effort = effort_override.lower().strip()
                    elif model_id.lower().endswith("-high"):
                        raw_effort = "high"
                    else:
                        raw_effort = self.current_effort or "low"
                    # Map extended effort levels cleanly if Gemini OpenAI endpoint expects low/medium/high
                    kwargs["reasoning_effort"] = "high" if raw_effort in ("xhigh", "max") else raw_effort
                if tools:
                    kwargs["tools"] = tools
                    kwargs["tool_choice"] = "auto"
                if extra_body:
                    kwargs["extra_body"] = extra_body

                t_start = time.time()
                t_first_token: Optional[float] = None

                raw_response = client.chat.completions.with_raw_response.create(**kwargs)
                
                if provider == "groq":
                    TRACKER.update_groq_headers(dict(raw_response.headers))

                stream = raw_response.parse()

                cancelled = False
                for chunk in stream:
                    if _close_stream_if_cancelled(stream, should_cancel):
                        cancelled = True
                        break
                    if not chunk.choices:
                        continue
                    delta = chunk.choices[0].delta

                    reasoning_chunk = getattr(delta, "reasoning_content", None) or getattr(delta, "reasoning", None)
                    if t_first_token is None and (delta.content or reasoning_chunk or delta.tool_calls):
                        t_first_token = time.time()

                    if reasoning_chunk:
                        full_reasoning += reasoning_chunk
                        if on_reasoning:
                            on_reasoning(reasoning_chunk)

                    if delta.content:
                        full_content += delta.content
                        if on_content:
                            emitted_content = True
                            on_content(delta.content)

                    if delta.tool_calls:
                        for tc_chunk in delta.tool_calls:
                            idx = tc_chunk.index
                            extra_content = getattr(tc_chunk, "extra_content", None)
                            if extra_content is None:
                                model_extra = getattr(tc_chunk, "model_extra", None)
                                if isinstance(model_extra, dict):
                                    extra_content = model_extra.get("extra_content")
                            if idx not in tool_calls_map:
                                tool_calls_map[idx] = {
                                    "id": tc_chunk.id or f"call_{idx}",
                                    "name": tc_chunk.function.name if tc_chunk.function else "",
                                    "arguments": "",
                                    "extra_content": extra_content,
                                }
                            else:
                                if tc_chunk.id:
                                    tool_calls_map[idx]["id"] = tc_chunk.id
                                if tc_chunk.function and tc_chunk.function.name:
                                    tool_calls_map[idx]["name"] = tc_chunk.function.name
                                if extra_content is not None:
                                    tool_calls_map[idx]["extra_content"] = extra_content

                            if tc_chunk.function and tc_chunk.function.arguments:
                                tool_calls_map[idx]["arguments"] += tc_chunk.function.arguments
                                if on_tool_delta:
                                    on_tool_delta(
                                        tool_calls_map[idx]["name"],
                                        tc_chunk.function.arguments,
                                        tool_calls_map[idx]["arguments"]
                                    )

                    if _close_stream_if_cancelled(stream, should_cancel):
                        cancelled = True
                        break

                final_tool_calls = []
                if not cancelled:
                    for idx in sorted(tool_calls_map.keys()):
                        item = tool_calls_map[idx]
                        try:
                            args = json.loads(item["arguments"]) if item["arguments"] else {}
                        except Exception:
                            args = {"raw_arguments": item["arguments"]}
                        tc_obj = {
                            "id": item["id"],
                            "name": item["name"],
                            "arguments": args
                        }
                        if item.get("extra_content") is not None:
                            tc_obj["extra_content"] = item["extra_content"]
                        final_tool_calls.append(tc_obj)

                t_end = time.time()
                ttft_ms = max(1.0, ((t_first_token or t_end) - t_start) * 1000.0)
                total_duration = max(0.001, t_end - t_start)
                gen_duration = max(0.001, t_end - (t_first_token or t_start))

                msg_chars = sum(len(str(m.get("content", "") or "")) for m in clean_messages)
                est_prompt_tokens = max(1, (msg_chars // 4) + tools_tokens)
                est_completion_tokens = max(1, (len(full_content) + len(full_reasoning)) // 4)
                tok_per_sec = est_completion_tokens / gen_duration

                TRACKER.record_turn_metrics(
                    model_id=model_id,
                    provider=provider,
                    prompt_tokens=est_prompt_tokens,
                    completion_tokens=est_completion_tokens,
                    ttft_ms=ttft_ms,
                    tok_per_sec=tok_per_sec,
                    duration_sec=total_duration
                )

                logger.info(f"Inference successful with {model_id} (content_len={len(full_content)}, reasoning_len={len(full_reasoning)}, tools={len(final_tool_calls)}, ttft={ttft_ms:.1f}ms, speed={tok_per_sec:.1f}t/s)")
                return full_content, full_reasoning, final_tool_calls, model_id

            except Exception as e:
                last_error = e
                err_str = str(e).lower()
                logger.error(f"Inference failed on {model_id} ({provider}): {e}")
                if emitted_content:
                    raise RouterError(f"Stream interrupted mid-response on {model_id}: {e}")

                if "429" in err_str or "rate limit" in err_str or "quota" in err_str or "tokens per minute" in err_str:
                    reason = f"Rate limit (429) on {provider}"
                elif "timeout" in err_str or "timed out" in err_str:
                    reason = f"Timeout on {provider}"
                else:
                    reason = f"{provider} failed ({type(e).__name__})"
                last_failure_reason = reason

                if on_route_selected:
                    try:
                        next_idx = candidate_models.index(model_id) + 1
                        if next_idx < len(candidate_models):
                            next_model = candidate_models[next_idx]
                            on_route_selected(next_model, f"Switching: {reason}")
                    except Exception:
                        pass
                continue

        if should_cancel and should_cancel():
            return "", "", [], primary_model

        raise RouterError(f"All configured model fallbacks failed. Last error: {last_error}")
