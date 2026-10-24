import json
import logging
import re
from typing import List, Dict, Any, Callable, Optional, Tuple
from openai import OpenAI
from config import PROVIDERS, LOG_FILE, VERIFIED_CODING_MODELS, DEFAULT_MODEL
from usage import TRACKER

# Configure logger
logger = logging.getLogger("agx_router")
logger.setLevel(logging.DEBUG)
file_handler = logging.FileHandler(LOG_FILE, encoding="utf-8")
file_handler.setFormatter(logging.Formatter("[%(asctime)s] [%(levelname)s] %(message)s"))
logger.addHandler(file_handler)

CODING_PATTERNS = [
    r"\b(kod|yaz|refactor|debug|hata|fix|bug|test|fonksiyon|function|class|method)\b",
    r"\b(script|def\s+|import\s+|dosya|file|write_file|edit_file|read_file|run_command)\b",
    r"\b(algoritma|algorithm|database|veritabanı|sql|query|api|endpoint|architecture|mimari)\b",
    r"\b(regex|powershell|bash|sh|cmd|curl|npm|pip|pnpm|cargo|git|commit|pull|push)\b",
    r"```[a-zA-Z0-9_-]*\n",
    r"(\{|\}|\=\>|===|!==|def\s+\w+\(|class\s+\w+:)"
]

def classify_intent(prompt: str) -> Tuple[str, str]:
    """
    Intelligently routes task based on intent:
    Heavy Coding -> Nvidia Nemotron-3 Ultra 550B
    Fast Chat / General Q&A -> Groq GPT-OSS 120B
    """
    prompt_lower = prompt.lower()
    
    # Check for coding patterns
    for pat in CODING_PATTERNS:
        if re.search(pat, prompt_lower):
            return "nvidia/nemotron-3-ultra-550b-a55b", "Heavy Coding / Architecture (Nvidia 550B)"
    
    # Default to fast chat on Groq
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
            if api_key and not api_key.startswith("buraya_"):
                try:
                    self.clients[provider_name] = OpenAI(
                        base_url=cfg["base_url"],
                        api_key=api_key,
                        timeout=90.0,
                        max_retries=1
                    )
                    logger.info(f"Initialized client for provider: {provider_name}")
                except Exception as e:
                    logger.error(f"Failed to initialize client for {provider_name}: {e}")

    def get_provider_for_model(self, model_id: str) -> str:
        for m in VERIFIED_CODING_MODELS:
            if m["id"] == model_id:
                return m["provider"]
        if "nvidia" in model_id.lower() or "nemotron" in model_id.lower():
            return "nvidia"
        return "groq"

    def set_model(self, model_id: str) -> bool:
        self.current_model = model_id
        return True

    def stream_completion(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        on_content: Optional[Callable[[str], None]] = None,
        on_reasoning: Optional[Callable[[str], None]] = None,
        on_route_selected: Optional[Callable[[str, str], None]] = None
    ) -> Tuple[str, List[Dict[str, Any]], str]:
        """
        Streams completion from the active model or fallback.
        Returns (full_content, list_of_tool_calls, resolved_model_id).
        """
        # Extract last user prompt for intent classification if in auto mode
        last_user_prompt = ""
        for m in reversed(messages):
            if m.get("role") == "user":
                last_user_prompt = m.get("content", "")
                break

        if self.current_model == "auto":
            primary_model, route_reason = classify_intent(last_user_prompt)
            if on_route_selected:
                on_route_selected(primary_model, route_reason)
        else:
            primary_model = self.current_model

        candidate_models = [primary_model]
        # Fallbacks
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

                kwargs = {
                    "model": model_id,
                    "messages": messages,
                    "temperature": 0.2,
                    "max_tokens": 4096,
                    "stream": True
                }
                if tools:
                    kwargs["tools"] = tools
                    kwargs["tool_choice"] = "auto"
                if extra_body:
                    kwargs["extra_body"] = extra_body

                # Use with_raw_response to intercept rate limit headers from Groq
                raw_response = client.chat.completions.with_raw_response.create(**kwargs)
                
                # Update live rate limits if provider is Groq
                if provider == "groq":
                    TRACKER.update_groq_headers(dict(raw_response.headers))

                stream = raw_response.parse()

                for chunk in stream:
                    if not chunk.choices:
                        continue
                    delta = chunk.choices[0].delta

                    # Reasoning (Nemotron / DeepSeek R1 / Groq GPT-OSS)
                    reasoning_chunk = getattr(delta, "reasoning_content", None) or getattr(delta, "reasoning", None)
                    if reasoning_chunk:
                        full_reasoning += reasoning_chunk
                        if on_reasoning:
                            on_reasoning(reasoning_chunk)

                    # Content
                    if delta.content:
                        full_content += delta.content
                        if on_content:
                            on_content(delta.content)

                    # Tool Calls accumulation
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

                # Process tool calls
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

                # Estimate tokens and record usage
                est_tokens = max(1, (len(last_user_prompt) + len(full_content) + len(full_reasoning)) // 4)
                TRACKER.record_usage(provider, est_tokens)

                logger.info(f"Inference successful with {model_id} (content_len={len(full_content)}, tools={len(final_tool_calls)})")
                return full_content, final_tool_calls, model_id

            except Exception as e:
                last_error = e
                logger.error(f"Inference failed on {model_id} ({provider}): {e}")
                continue

        raise RouterError(f"All configured model fallbacks failed. Last error: {last_error}")
