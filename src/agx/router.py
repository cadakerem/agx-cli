import json
import logging
import re
import time
from typing import List, Dict, Any, Callable, Optional, Tuple
from openai import OpenAI
from agx.config import PROVIDERS, LOG_FILE, VERIFIED_CODING_MODELS, DEFAULT_MODEL
from agx.usage import TRACKER
from agx.ui import sanitize_surrogates

logger = logging.getLogger("agx_router")
logger.setLevel(logging.DEBUG)
file_handler = logging.FileHandler(LOG_FILE, encoding="utf-8")
file_handler.setFormatter(logging.Formatter("[%(asctime)s] [%(levelname)s] %(message)s"))
logger.addHandler(file_handler)

# 1. Deep Reasoning & System Architecture Patterns
DEEP_REASONING_PATTERNS = [
    r'\b(derin mimari|sistem mimarisi|sistem tasarımı|architecture design)\b',
    r'\b(algoritma tasarla|complex algorithm|karmaşık algoritma)\b',
    r'\b(high effort|deep reasoning|chain-of-thought|deep logic)\b',
    r'\b(deadlock|race condition|concurrency bug|bellek sızıntısı|memory leak)\b',
    r'\b(kapsamlı plan|master plan|detaylı yol haritası)\b',
]

# 2. Large Context & Codebase Exploration Patterns (Gemini 1M Context)
LARGE_CONTEXT_PATTERNS = [
    r'@[\w\-_./\\]+',  # file context mentions (@file.py)
    r'\b(tüm dosyaları|tüm projeyi|bütün codebase|tüm kod tabanı)\b',
    r'\b(dosyaları oku|read_file|search_files|dosya içeriği|dosyaları incele)\b',
    r'\b(dokümantasyon hazırla|full documentation|kod tabanı analizi)\b',
    r'\b(diff incele|büyük değişiklik|çoklu dosya|multi-file)\b',
]

# 3. Direct Code Synthesis & Refactoring Patterns (Groq 120B LPU)
CODE_SYNTHESIS_PATTERNS = [
    r'```',
    r'\b(def\s+\w+\(|class\s+\w+[\(:]|from\s+\w+\s+import|import\s+\w+)',
    r'\b(kod yaz|kodunu yaz|kodla|script yaz|fonksiyon yaz|class yaz)\b',
    r'\b(refactor|refactoring|optimize et|düzelt|hata gider|bug fix)\b',
    r'\b(stacktrace|traceback|syntaxerror|typeerror|attributeerror)\b',
    r'\b(dosyayı düzenle|dosyaya yaz|dosyayı değiştir|dosya oluştur)\b',
    r'\b(write_file|edit_file)\b',
    r'\b[\w\-_]+\.(py|js|ts|tsx|jsx|rs|go|cs|cpp|c|html|css|json)\b.*?\b(yaz|oluştur|ekle|düzenle|refactor|düzelt)\b'
]

def classify_intent(prompt: str) -> Tuple[str, str]:
    """
    Ultra-Optimized Intent Router:
    1. Large Context / Multi-File -> Google Gemini 3.8 Flash (1M Context, 1,500 RPD)
    2. Deep Architecture / Logic -> Gemini 3.8 Flash (High CoT) or OpenRouter Nemotron 550B Free
    3. Code Synthesis / Refactor -> Groq 120B LPU (300+ tok/s, 1,000 RPD)
    4. Fast Chat & Commands      -> Groq 120B LPU (0.1s latency, 0 credits)
    """
    from agx.config import load_api_keys
    keys = load_api_keys()
    has_gemini = bool(keys.get("GEMINI_API_KEY"))
    has_groq = bool(keys.get("GROQ_API_KEY"))
    has_openrouter = bool(keys.get("OPENROUTER_API_KEY"))
    has_nvidia = bool(keys.get("NVIDIA_API_KEY"))

    prompt_lower = prompt.lower().strip()

    # 1. Large Context (>1500 chars or file exploration triggers)
    if len(prompt) > 1500 or any(re.search(pat, prompt_lower) for pat in LARGE_CONTEXT_PATTERNS):
        if has_gemini:
            return "gemini/gemini-3.8-flash", "Large Context & Code Exploration (Gemini 1M Context)"

    # 2. Deep Reasoning & Architecture
    for pat in DEEP_REASONING_PATTERNS:
        if re.search(pat, prompt_lower):
            if has_gemini:
                return "gemini/gemini-3.8-flash", "Deep Reasoning & System Architecture (Gemini Flash High CoT)"
            elif has_openrouter:
                return "openrouter/nvidia/nemotron-3-ultra-550b-a55b:free", "Deep Architecture & MoE Reasoning (Nemotron 550B Free)"
            elif has_nvidia:
                return "nvidia/nemotron-3-ultra-550b-a55b", "Heavy Reasoning & Architecture (Nvidia 550B NIM)"

    # 3. Code Synthesis & Refactoring
    for pat in CODE_SYNTHESIS_PATTERNS:
        if re.search(pat, prompt_lower):
            if has_groq:
                return "openai/gpt-oss-120b", "Instant Code Synthesis & Refactor (Groq 120B LPU)"
            elif has_gemini:
                return "gemini/gemini-3.8-flash", "Code Synthesis & Direct Editing (Gemini Flash)"

    # 4. Default: Fast Chat & Reasoning
    if has_groq:
        return "openai/gpt-oss-120b", "Fast Chat & Reasoning (Groq 120B LPU)"
    elif has_gemini:
        return "gemini/gemini-3.8-flash", "Fast Chat & Exploration (Gemini Flash)"
    return "openai/gpt-oss-120b", "Default Fallback (Groq 120B)"

class RouterError(Exception):
    pass

def _compute_max_tokens(provider: str, est_input_tokens: int) -> int:
    """Computes safe max_tokens respecting provider TPM limits."""
    if provider == "groq":
        remaining = 7950 - est_input_tokens
        if remaining > 64:
            return min(4096, remaining)
        return max(16, remaining)
    return 8192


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
    def __init__(self, current_model: str = "auto"):
        self.current_model = current_model
        self.current_effort: Optional[str] = None
        self.pinned_effort: Optional[str] = None
        self.clients: Dict[str, OpenAI] = {}
        self._init_clients()

    def _init_clients(self):
        for provider_name, cfg in PROVIDERS.items():
            api_key = cfg.get("api_key")
            base_url = cfg.get("base_url")
            if provider_name == "ollama":
                try:
                    self.clients[provider_name] = OpenAI(
                        base_url=base_url or "http://localhost:11434/v1",
                        api_key="ollama",
                        timeout=30.0,
                        max_retries=1
                    )
                    logger.info(f"Initialized client for provider: {provider_name}")
                except Exception:
                    pass
                continue

            if api_key and not api_key.startswith("buraya_"):
                try:
                    timeout = 65.0 if provider_name == "gemini" else 40.0
                    default_headers = None
                    if provider_name == "openrouter":
                        default_headers = {
                            "HTTP-Referer": "https://github.com/cadakerem/Sandbox",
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
        for m in VERIFIED_CODING_MODELS:
            if m["id"] == model_id:
                return m["provider"]
        m_lower = model_id.lower()
        if m_lower.startswith("gemini/") or "gemini" in m_lower:
            return "gemini"
        if m_lower.startswith("openrouter/") or "openrouter" in m_lower:
            return "openrouter"
        if m_lower.startswith("github/") or "github" in m_lower:
            return "github"
        if m_lower.startswith("mistral/") or "codestral" in m_lower:
            return "mistral"
        if m_lower.startswith("ollama/") or "ollama" in m_lower:
            return "ollama"
        if "nvidia" in m_lower or "nemotron" in m_lower:
            return "nvidia"
        return "groq"

    def set_model(self, model_id: str, effort: Optional[str] = None) -> bool:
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
        should_cancel: Optional[Callable[[], bool]] = None
    ) -> Tuple[str, str, List[Dict[str, Any]], str]:
        last_user_prompt = ""
        for m in reversed(messages):
            if m.get("role") == "user":
                last_user_prompt = m.get("content", "")
                break

        tools_tokens = (len(json.dumps(tools)) // 4) if tools else 0

        if model_override:
            primary_model = model_override
            route_reason = f"Explicit Override ({model_override})"
            if on_route_selected:
                on_route_selected(primary_model, route_reason)
            # When model_override is set (e.g. Sub-Agent), only allow free Groq fallback to protect Nvidia credits
            candidate_models = [primary_model]
            if "openai/gpt-oss-120b" not in candidate_models:
                candidate_models.append("openai/gpt-oss-120b")
        elif self.current_model == "auto":
            # Estimate total token size of full messages history + tool schemas
            total_chars = 0
            for m in messages:
                total_chars += len(str(m.get("content", "") or ""))
                if "tool_calls" in m and isinstance(m["tool_calls"], list):
                    for tc in m["tool_calls"]:
                        fn = tc.get("function", {})
                        total_chars += len(str(fn.get("arguments", "") or ""))
            est_tokens = (total_chars // 4) + tools_tokens

            if est_tokens > 7000:
                # Context exceeds Groq 8k TPM limit: proactively route to 1M context model
                primary_model = "openrouter/nvidia/nemotron-3-ultra-550b-a55b:free"
                route_reason = "Multi-Tool Large Context (1M OpenRouter Nemotron 550B Free)"
            else:
                primary_model, route_reason = classify_intent(last_user_prompt)

            pinned_effort = getattr(self, "pinned_effort", None)
            if pinned_effort:
                self.current_effort = pinned_effort
            elif "deep reasoning" in route_reason.lower() or "high cot" in route_reason.lower():
                self.current_effort = "high"
            elif primary_model == "gemini/gemini-3.8-flash":
                self.current_effort = "low"
            else:
                self.current_effort = None
            if on_route_selected:
                on_route_selected(primary_model, route_reason)
            candidate_models = [primary_model]
            priority_fallbacks = [
                "gemini/gemini-3.8-flash",
                "openai/gpt-oss-120b",
                "openrouter/nvidia/nemotron-3-ultra-550b-a55b:free",
                "qwen/qwen3.8-27b",
                "nvidia/nemotron-3-ultra-550b-a55b"
            ]
            for m_id in priority_fallbacks:
                if m_id not in candidate_models:
                    candidate_models.append(m_id)
            for m in VERIFIED_CODING_MODELS:
                if m["id"] not in candidate_models:
                    candidate_models.append(m["id"])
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
                    raw_effort = self.current_effort or ("high" if "high" in model_id.lower() else "low")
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
