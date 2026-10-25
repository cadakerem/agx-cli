import json
import logging
import re
import time
from typing import List, Dict, Any, Callable, Optional, Tuple
from openai import OpenAI
from config import PROVIDERS, LOG_FILE, VERIFIED_CODING_MODELS, DEFAULT_MODEL
from usage import TRACKER

logger = logging.getLogger("agx_router")
logger.setLevel(logging.DEBUG)
file_handler = logging.FileHandler(LOG_FILE, encoding="utf-8")
file_handler.setFormatter(logging.Formatter("[%(asctime)s] [%(levelname)s] %(message)s"))
logger.addHandler(file_handler)

# Precise heavy-coding patterns that genuinely warrant Nvidia 550B reasoning & credits.
# Normal conversation, light questions, status checks, and prompts stay on Groq 120B (free, 250+ tok/s).
HEAVY_CODING_PATTERNS = [
    r'```',
    r'\b(def\s+\w+\(|class\s+\w+[\(:]|from\s+\w+\s+import|import\s+\w+)',
    r'\b(kod yaz|kodunu yaz|kodla|script yaz|scripti yaz|fonksiyon yaz|class yaz)\b',
    r'\b(refactor|refactoring|optimize et|optimizasyon yap)\b',
    r'\b(stacktrace|traceback|segmentation fault|core dump)\b',
    r'\b(dosyayı düzenle|dosyaya yaz|dosyayı değiştir|dosya oluştur)\b',
    r'\b(derin mimari|sistem mimarisi planla|algoritma tasarla)\b',
    r'\b(write_file|edit_file)\b',
    r'\b[\w\-_]+\.(py|js|ts|tsx|jsx|rs|go|cs|cpp|c|html|css|json)\b.*?\b(yaz|oluştur|ekle|düzenle|refactor|düzelt)\b'
]

def classify_intent(prompt: str) -> Tuple[str, str]:
    prompt_lower = prompt.lower().strip()

    # Check heavy coding patterns
    for pat in HEAVY_CODING_PATTERNS:
        if re.search(pat, prompt_lower):
            return "nvidia/nemotron-3-ultra-550b-a55b", "Heavy Coding & Architecture (Nvidia 550B)"

    # Default to Groq 120B LPU: ultra-fast (250+ tok/s), free, high-IQ reasoning, zero Nvidia credits
    return "openai/gpt-oss-120b", "Fast Chat & Reasoning (Groq 120B LPU)"

class RouterError(Exception):
    pass

class LLMRouter:
    def __init__(self, current_model: str = "auto"):
        self.current_model = current_model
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
            self.current_effort = effort
        return True

    def stream_completion(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        on_content: Optional[Callable[[str], None]] = None,
        on_reasoning: Optional[Callable[[str], None]] = None,
        on_route_selected: Optional[Callable[[str, str], None]] = None,
        on_tool_delta: Optional[Callable[[str, str, str], None]] = None,
        model_override: Optional[str] = None
    ) -> Tuple[str, str, List[Dict[str, Any]], str]:
        last_user_prompt = ""
        for m in reversed(messages):
            if m.get("role") == "user":
                last_user_prompt = m.get("content", "")
                break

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
            primary_model, route_reason = classify_intent(last_user_prompt)
            if on_route_selected:
                on_route_selected(primary_model, route_reason)
            candidate_models = [primary_model]
            for m in VERIFIED_CODING_MODELS:
                if m["id"] not in candidate_models:
                    candidate_models.append(m["id"])
        else:
            primary_model = self.current_model
            if on_route_selected:
                on_route_selected(primary_model, f"Manual Pin ({primary_model})")
            candidate_models = [primary_model]
            for m in VERIFIED_CODING_MODELS:
                if m["id"] not in candidate_models:
                    candidate_models.append(m["id"])

        last_error = None
        for model_id in candidate_models:
            provider = self.get_provider_for_model(model_id)
            client = self.clients.get(provider)
            if not client:
                logger.warning(f"No active API key or client for provider '{provider}'. Skipping '{model_id}'.")
                continue

            logger.info(f"Attempting inference with: {model_id} via {provider}")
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

                kwargs = {
                    "model": api_model,
                    "messages": messages,
                    "temperature": 0.2,
                    "max_tokens": 4096,
                    "stream": True
                }
                if provider == "gemini":
                    effort = self.current_effort or ("high" if "high" in model_id.lower() else "low")
                    kwargs["reasoning_effort"] = effort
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

                for chunk in stream:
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
                            on_content(delta.content)

                    if delta.tool_calls:
                        for tc_chunk in delta.tool_calls:
                            idx = tc_chunk.index
                            if idx not in tool_calls_map:
                                tool_calls_map[idx] = {
                                    "id": tc_chunk.id or f"call_{idx}",
                                    "name": tc_chunk.function.name if tc_chunk.function else "",
                                    "arguments": ""
                                }
                            else:
                                if tc_chunk.id:
                                    tool_calls_map[idx]["id"] = tc_chunk.id
                                if tc_chunk.function and tc_chunk.function.name:
                                    tool_calls_map[idx]["name"] = tc_chunk.function.name

                            if tc_chunk.function and tc_chunk.function.arguments:
                                tool_calls_map[idx]["arguments"] += tc_chunk.function.arguments
                                if on_tool_delta:
                                    on_tool_delta(
                                        tool_calls_map[idx]["name"],
                                        tc_chunk.function.arguments,
                                        tool_calls_map[idx]["arguments"]
                                    )

                final_tool_calls = []
                for idx in sorted(tool_calls_map.keys()):
                    item = tool_calls_map[idx]
                    try:
                        args = json.loads(item["arguments"]) if item["arguments"] else {}
                    except Exception:
                        args = {"raw_arguments": item["arguments"]}
                    final_tool_calls.append({
                        "id": item["id"],
                        "name": item["name"],
                        "arguments": args
                    })

                t_end = time.time()
                ttft_ms = max(1.0, ((t_first_token or t_end) - t_start) * 1000.0)
                total_duration = max(0.001, t_end - t_start)
                gen_duration = max(0.001, t_end - (t_first_token or t_start))

                est_prompt_tokens = max(1, len(last_user_prompt) // 4)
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
                logger.error(f"Inference failed on {model_id} ({provider}): {e}")
                continue

        raise RouterError(f"All configured model fallbacks failed. Last error: {last_error}")
