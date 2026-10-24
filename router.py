import json
import logging
from typing import List, Dict, Any, Callable, Optional, Tuple
from openai import OpenAI
from config import PROVIDERS, LOG_FILE, VERIFIED_CODING_MODELS, DEFAULT_MODEL

# Configure logger
logger = logging.getLogger("agx_router")
logger.setLevel(logging.DEBUG)
file_handler = logging.FileHandler(LOG_FILE, encoding="utf-8")
file_handler.setFormatter(logging.Formatter("[%(asctime)s] [%(levelname)s] %(message)s"))
logger.addHandler(file_handler)

class RouterError(Exception):
    pass

class LLMRouter:
    def __init__(self, current_model: str = DEFAULT_MODEL):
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
        on_reasoning: Optional[Callable[[str], None]] = None
    ) -> Tuple[str, List[Dict[str, Any]]]:
        """
        Streams completion from the active model or fallback.
        Returns (full_content, list_of_tool_calls).
        """
        candidate_models = [self.current_model]
        
        # Add fallbacks
        for m in VERIFIED_CODING_MODELS:
            if m["id"] not in candidate_models:
                candidate_models.append(m["id"])

        last_error = None
        for model_id in candidate_models:
            provider = self.get_provider_for_model(model_id)
            client = self.clients.get(provider)
            if not client:
                logger.warning(f"No active API key or client for provider '{provider}'. Skipping model '{model_id}'.")
                continue

            logger.info(f"Attempting inference with: {model_id} via {provider}")
            try:
                full_content = ""
                full_reasoning = ""
                tool_calls_map = {}

                # Some models need extra_body for thinking/reasoning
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

                stream = client.chat.completions.create(**kwargs)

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

                # Process accumulated tool calls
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

                logger.info(f"Inference successful with {model_id} (content_len={len(full_content)}, tools={len(final_tool_calls)})")
                return full_content, final_tool_calls

            except Exception as e:
                last_error = e
                logger.error(f"Inference failed on {model_id} ({provider}): {e}")
                continue

        raise RouterError(f"All configured model fallbacks failed. Last error: {last_error}")
