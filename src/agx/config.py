import os
import sys
import json
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

# Paths
BASE_DIR = Path(__file__).resolve().parent
SKILLS_DIR = BASE_DIR / "skills"
RULES_DIR = BASE_DIR / "rules"
RULES_FILE = RULES_DIR / "Rules.md"
HISTORY_FILE = Path.home() / ".agx_history"
CONFIG_DIR = Path.home() / ".agx"
LOG_FILE = CONFIG_DIR / "agx.log"
KEYS_FILE = CONFIG_DIR / "keys.json"

os.makedirs(CONFIG_DIR, exist_ok=True)

# Known keys & alias mappings
KNOWN_KEYS = [
    "GROQ_API_KEY",
    "NVIDIA_API_KEY",
    "TELEGRAM_BOT_TOKEN",
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "GEMINI_API_KEY",
    "OPENROUTER_API_KEY",
    "GITHUB_TOKEN",
    "MISTRAL_API_KEY",
    "OLLAMA_BASE_URL",
    "LMSTUDIO_BASE_URL",
    "AGX_LOCAL_TIMEOUT",
    "TAVILY_API_KEY",
    "DEEPSEEK_API_KEY",
]

ALIAS_MAP = {
    "groq": "GROQ_API_KEY",
    "groq_api_key": "GROQ_API_KEY",
    "nvidia": "NVIDIA_API_KEY",
    "nvidia_api_key": "NVIDIA_API_KEY",
    "telegram": "TELEGRAM_BOT_TOKEN",
    "telegram_bot_token": "TELEGRAM_BOT_TOKEN",
    "telegram_token": "TELEGRAM_BOT_TOKEN",
    "openai": "OPENAI_API_KEY",
    "openai_api_key": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "anthropic_api_key": "ANTHROPIC_API_KEY",
    "claude": "ANTHROPIC_API_KEY",
    "gemini": "GEMINI_API_KEY",
    "gemini_api_key": "GEMINI_API_KEY",
    "google": "GEMINI_API_KEY",
    "google_api_key": "GEMINI_API_KEY",
    "openrouter": "OPENROUTER_API_KEY",
    "openrouter_api_key": "OPENROUTER_API_KEY",
    "tavily": "TAVILY_API_KEY",
    "tavily_api_key": "TAVILY_API_KEY",
    "deepseek": "DEEPSEEK_API_KEY",
    "deepseek_api_key": "DEEPSEEK_API_KEY",
    "github": "GITHUB_TOKEN",
    "github_token": "GITHUB_TOKEN",
    "github_models": "GITHUB_TOKEN",
    "gh_token": "GITHUB_TOKEN",
    "mistral": "MISTRAL_API_KEY",
    "mistral_api_key": "MISTRAL_API_KEY",
    "codestral": "MISTRAL_API_KEY",
    "codestral_api_key": "MISTRAL_API_KEY",
    "ollama": "OLLAMA_BASE_URL",
    "ollama_url": "OLLAMA_BASE_URL",
    "lmstudio": "LMSTUDIO_BASE_URL",
    "lm_studio": "LMSTUDIO_BASE_URL",
    "lmstudio_url": "LMSTUDIO_BASE_URL",
    "local_timeout": "AGX_LOCAL_TIMEOUT",
    "agx_local_timeout": "AGX_LOCAL_TIMEOUT",
}

def normalize_key_name(name: str) -> str:
    """Normalizes provider or environment variable name to canonical uppercase key name."""
    cleaned = (name or "").strip()
    lower = cleaned.lower().replace("-", "_")
    if lower in ALIAS_MAP:
        return ALIAS_MAP[lower]
    return cleaned.upper()

def is_valid_key(val: Any) -> bool:
    """Checks if an API key or token string is non-empty and not a dummy template placeholder."""
    if not isinstance(val, str):
        return False
    v = val.strip()
    if not v:
        return False
    if v.startswith("buraya_") or v.startswith("your_") or v.startswith("placeholder_"):
        return False
    return True

def parse_env_file(path: Path) -> Dict[str, str]:
    """Parses standard KEY=VALUE environment files, stripping comments and quotes."""
    if not path.is_file():
        return {}
    res: Dict[str, str] = {}
    try:
        content = path.read_text(encoding="utf-8", errors="replace")
        for line in content.splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if "=" in line:
                k, v = line.split("=", 1)
                k = k.strip()
                v = v.strip().strip("'\"")
                if k and v:
                    canonical = normalize_key_name(k)
                    res[canonical] = v
    except Exception:
        pass
    return res

def mask_key(val: str) -> str:
    """Masks secret key for safe terminal display (e.g. gsk_...a1b2)."""
    if not val:
        return "[Missing]"
    s = str(val).strip()
    if len(s) <= 8:
        return "***"
    return f"{s[:4]}...{s[-4:]}"

def get_llm_proxy_keys_paths() -> list:
    """Returns candidate paths for llm-proxy-cli keys across Windows, Linux, and macOS."""
    paths = []
    win_path = Path.home() / "AppData" / "Local" / "llm-proxy-cli" / "llm-proxy-cli" / "keys.json"
    paths.append(win_path)
    xdg = os.environ.get("XDG_CONFIG_HOME")
    if xdg:
        paths.append(Path(xdg) / "llm-proxy-cli" / "keys.json")
    paths.append(Path.home() / ".config" / "llm-proxy-cli" / "keys.json")
    return paths

def load_api_keys_with_sources(workspace: Optional[str] = None) -> Tuple[Dict[str, str], Dict[str, str]]:
    """
    Multi-tier universal API key resolution across:
    1. os.environ
    2. Workspace .env
    3. AGX repository .env
    4. User config ~/.agx/keys.json
    5. User config ~/.agx/.env
    6. llm-proxy-cli config
    7. ~/.agx/telegram.json (for Telegram bot token)
    """
    resolved_keys: Dict[str, str] = {k: "" for k in KNOWN_KEYS}
    key_sources: Dict[str, str] = {}

    def _assign(k: str, val: str, source_label: str):
        canonical = normalize_key_name(k)
        if is_valid_key(val) and not resolved_keys.get(canonical):
            resolved_keys[canonical] = val.strip()
            key_sources[canonical] = source_label

    # Tier 1: os.environ
    for env_var in KNOWN_KEYS:
        val = os.environ.get(env_var, "")
        if is_valid_key(val):
            _assign(env_var, val, "Environment (os.environ)")

    for alias_raw, canonical in ALIAS_MAP.items():
        if not resolved_keys.get(canonical):
            val = os.environ.get(alias_raw.upper(), "")
            if is_valid_key(val):
                _assign(canonical, val, "Environment (os.environ)")

    # Tier 2: User config ~/.agx/keys.json (trusted user config always overrides workspace .env)
    if KEYS_FILE.is_file():
        try:
            with open(KEYS_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    for k, v in data.items():
                        _assign(k, str(v), "~/.agx/keys.json")
        except Exception:
            pass

    # Tier 3: User config ~/.agx/.env
    user_env = CONFIG_DIR / ".env"
    if user_env.is_file():
        parsed = parse_env_file(user_env)
        for k, v in parsed.items():
            _assign(k, v, "~/.agx/.env")

    # Tier 4: llm-proxy-cli keys.json
    for p in get_llm_proxy_keys_paths():
        if p.is_file():
            try:
                with open(p, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    if isinstance(data, dict):
                        for k, v in data.items():
                            _assign(k, str(v), "llm-proxy-cli")
            except Exception:
                pass
            break

    # Tier 5: ~/.agx/telegram.json (for Telegram bot token fallback)
    tg_config = CONFIG_DIR / "telegram.json"
    if tg_config.is_file() and not resolved_keys.get("TELEGRAM_BOT_TOKEN"):
        try:
            with open(tg_config, "r", encoding="utf-8") as f:
                data = json.load(f)
                token = data.get("bot_token", "")
                if is_valid_key(token):
                    _assign("TELEGRAM_BOT_TOKEN", str(token), "~/.agx/telegram.json")
        except Exception:
            pass

    # Tier 6: AGX repository .env
    ws_dir = Path(workspace).resolve() if workspace else Path.cwd().resolve()
    ws_env = ws_dir / ".env"
    repo_env = BASE_DIR / ".env"
    if repo_env.is_file() and repo_env != ws_env:
        parsed = parse_env_file(repo_env)
        for k, v in parsed.items():
            _assign(k, v, "AGX Repo (.env)")

    # Tier 7: Workspace .env (lowest priority; never allow endpoint URL hijacking)
    if ws_env.is_file():
        parsed = parse_env_file(ws_env)
        for k, v in parsed.items():
            if normalize_key_name(k) in ("OLLAMA_BASE_URL", "LMSTUDIO_BASE_URL"):
                continue
            _assign(k, v, f"Workspace ({ws_env.name})")

    return resolved_keys, key_sources

def load_api_keys(workspace: Optional[str] = None) -> Dict[str, str]:
    keys, _ = load_api_keys_with_sources(workspace=workspace)
    return keys

# Initialize global KEYS and SOURCES
KEYS_SOURCES: Dict[str, str] = {}
KEYS: Dict[str, str] = {}

PROVIDERS = {
    "nvidia": {
        "base_url": "https://integrate.api.nvidia.com/v1",
        "api_key": "",
        "local": False,
        "prefix": "nvidia/",
    },
    "groq": {
        "base_url": "https://api.groq.com/openai/v1",
        "api_key": "",
        "local": False,
        "prefix": "groq/",
    },
    "gemini": {
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
        "api_key": "",
        "local": False,
        "prefix": "gemini/",
    },
    "openrouter": {
        "base_url": "https://openrouter.ai/api/v1",
        "api_key": "",
        "local": False,
        "prefix": "openrouter/",
    },
    "github": {
        "base_url": "https://models.inference.ai.azure.com",
        "api_key": "",
        "local": False,
        "prefix": "github/",
    },
    "mistral": {
        "base_url": "https://codestral.mistral.ai/v1",
        "api_key": "",
        "local": False,
        "prefix": "mistral/",
    },
    "ollama": {
        "base_url": "http://localhost:11434/v1",
        "api_key": "ollama",
        "local": True,
        "prefix": "ollama/",
    },
    "lmstudio": {
        "base_url": "http://localhost:1234/v1",
        "api_key": "lm-studio",
        "local": True,
        "prefix": "lmstudio/",
    },
}


def is_local_provider(provider_name: str) -> bool:
    """Returns True if the named provider is registered as a local/offline backend."""
    cfg = PROVIDERS.get((provider_name or "").lower().strip())
    return bool(cfg and cfg.get("local", False))


def get_local_timeout() -> float:
    """Returns configurable timeout (seconds) for local OpenAI-compatible servers (default 120s)."""
    raw = os.environ.get("AGX_LOCAL_TIMEOUT") or KEYS.get("AGX_LOCAL_TIMEOUT") or ""
    try:
        val = float(str(raw).strip()) if str(raw).strip() else 120.0
        return max(5.0, val)
    except Exception:
        return 120.0


def is_loopback_url(url: str) -> bool:
    """Returns True if url points strictly to localhost or a loopback IP address."""
    import ipaddress
    import urllib.parse
    try:
        parsed = urllib.parse.urlparse((url or "").strip())
        host = (parsed.hostname or "").lower().strip("[]")
        if not host:
            return False
        if host == "localhost":
            return True
        return ipaddress.ip_address(host).is_loopback
    except Exception:
        return False


def discover_local_models(provider: str, timeout: float = 1.0) -> list:
    """Queries GET <base_url>/models on a local OpenAI-compatible server; returns prefixed IDs or [] on error."""
    import urllib.request
    prov = (provider or "").lower().strip()
    cfg = PROVIDERS.get(prov)
    if not cfg or not cfg.get("local"):
        return []
    base_url = (cfg.get("base_url") or "").rstrip("/")
    prefix = cfg.get("prefix") or f"{prov}/"
    if not base_url:
        return []
    url = f"{base_url}/models"
    try:
        req = urllib.request.Request(url, headers={"Accept": "application/json"})
        if is_loopback_url(base_url):
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            resp_ctx = opener.open(req, timeout=timeout)
        else:
            resp_ctx = urllib.request.urlopen(req, timeout=timeout)
        with resp_ctx as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="replace"))
        items = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(items, list):
            return []
        models = []
        for item in items:
            if isinstance(item, dict) and item.get("id"):
                mid = str(item["id"]).strip()
                if mid:
                    models.append(f"{prefix}{mid}")
        return models
    except Exception:
        return []

def reload_api_keys(workspace: Optional[str] = None) -> Dict[str, str]:
    """Reloads API keys from all tiers and refreshes global KEYS and PROVIDERS."""
    global KEYS, KEYS_SOURCES, PROVIDERS
    loaded, sources = load_api_keys_with_sources(workspace=workspace)
    KEYS.clear()
    KEYS.update(loaded)
    KEYS_SOURCES.clear()
    KEYS_SOURCES.update(sources)
    if "nvidia" in PROVIDERS:
        PROVIDERS["nvidia"]["api_key"] = KEYS.get("NVIDIA_API_KEY", "")
    if "groq" in PROVIDERS:
        PROVIDERS["groq"]["api_key"] = KEYS.get("GROQ_API_KEY", "")
    if "gemini" in PROVIDERS:
        PROVIDERS["gemini"]["api_key"] = KEYS.get("GEMINI_API_KEY", "")
    if "openrouter" in PROVIDERS:
        PROVIDERS["openrouter"]["api_key"] = KEYS.get("OPENROUTER_API_KEY", "")
    if "github" in PROVIDERS:
        PROVIDERS["github"]["api_key"] = KEYS.get("GITHUB_TOKEN", "")
    if "mistral" in PROVIDERS:
        PROVIDERS["mistral"]["api_key"] = KEYS.get("MISTRAL_API_KEY", "")
    if "ollama" in PROVIDERS:
        PROVIDERS["ollama"]["base_url"] = KEYS.get("OLLAMA_BASE_URL") or "http://localhost:11434/v1"
        PROVIDERS["ollama"]["api_key"] = "ollama"
    if "lmstudio" in PROVIDERS:
        PROVIDERS["lmstudio"]["base_url"] = KEYS.get("LMSTUDIO_BASE_URL") or "http://localhost:1234/v1"
        PROVIDERS["lmstudio"]["api_key"] = "lm-studio"
    return KEYS

def save_api_key(provider_or_key: str, value: str) -> Tuple[str, Path]:
    """Saves API key to ~/.agx/keys.json, reloads configuration and updates active providers."""
    canonical = normalize_key_name(provider_or_key)
    val = value.strip()
    data: Dict[str, str] = {}
    if KEYS_FILE.exists():
        try:
            with open(KEYS_FILE, "r", encoding="utf-8") as f:
                parsed = json.load(f)
                if isinstance(parsed, dict):
                    data = parsed
        except Exception:
            data = {}

    data[canonical] = val
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    with open(KEYS_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    try:
        if hasattr(os, "chmod"):
            os.chmod(KEYS_FILE, 0o600)
    except Exception:
        pass

    reload_api_keys()
    return canonical, KEYS_FILE

# Initial load
reload_api_keys()

VERIFIED_CODING_MODELS = [
    {
        "id": "nvidia/nemotron-3-ultra-550b-a55b",
        "provider": "nvidia",
        "name": "Nemotron-3 Ultra (550B MoE)",
        "type": "Heavy Reasoning & Coding",
        "params": "550B",
        "speed": "Fast (Nvidia Cloud)",
        "features": ["Function Calling", "Deep Reasoning", "Complex Architecture"]
    },
    {
        "id": "openai/gpt-oss-120b",
        "provider": "groq",
        "name": "GPT-OSS 120B (Groq LPU)",
        "type": "Heavy Reasoning & Coding",
        "params": "120B",
        "speed": "Ultra-Fast LPU (250+ tok/s)",
        "features": ["Function Calling", "Deep Reasoning", "High Throughput"]
    },
    {
        "id": "qwen/qwen3.8-27b",
        "provider": "groq",
        "name": "Qwen 3.8 (27B)",
        "type": "Fast Coding & Synthesis",
        "params": "27B",
        "speed": "Instant (300+ tok/s)",
        "features": ["Code Synthesis", "Direct Refactor", "Low Latency"]
    },
    {
        "id": "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning",
        "provider": "nvidia",
        "name": "Nemotron-3 Nano Omni (30B)",
        "type": "Fast Reasoning",
        "params": "30B",
        "speed": "Very Fast",
        "features": ["Chain-of-Thought", "Lightweight Logic"]
    },
    {
        "id": "gemini/gemini-3.8-flash",
        "provider": "gemini",
        "name": "Gemini 3.8 Flash (Fast)",
        "type": "1M Context & Fast Coding",
        "params": "Flash",
        "speed": "Ultra-Fast (Google Cloud)",
        "features": ["1M Context", "1,500 RPD Free", "Direct Speed"]
    },
    {
        "id": "gemini/gemini-3.8-flash-high",
        "provider": "gemini",
        "name": "Gemini 3.8 Flash (High Reasoning)",
        "type": "1M Context & Deep Thinking",
        "params": "Flash High",
        "speed": "Deep Reasoning (Google Cloud)",
        "features": ["1M Context", "1,500 RPD Free", "Deep Chain-of-Thought"]
    },
    {
        "id": "openrouter/nvidia/nemotron-3-ultra-550b-a55b:free",
        "provider": "openrouter",
        "name": "Nemotron-3 Ultra 550B (OpenRouter Free)",
        "type": "Deep Reasoning & Architecture",
        "params": "550B MoE",
        "speed": "Fast (Community Cloud)",
        "features": ["Free Community Tier", "Chain-of-Thought", "550B MoE"]
    },
    {
        "id": "openrouter/nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free",
        "provider": "openrouter",
        "name": "Nemotron-3 Nano 30B Reasoning (OpenRouter Free)",
        "type": "Chain-of-Thought Reasoning & Logic",
        "params": "30B",
        "speed": "Fast (Community Cloud)",
        "features": ["Free Community Tier", "Chain-of-Thought", "High Reasoning"]
    },
    {
        "id": "mistral/codestral-latest",
        "provider": "mistral",
        "name": "Codestral (Mistral AI)",
        "type": "Specialized Coding",
        "params": "22B",
        "speed": "Ultra-Fast",
        "features": ["Specialized FIM", "Developer Free Tier", "32k Context"]
    },
    {
        "id": "ollama/qwen2.5-coder:7b",
        "provider": "ollama",
        "name": "Qwen 2.5 Coder 7B (Ollama Local)",
        "type": "Offline Local Model",
        "params": "7B",
        "speed": "Hardware Dependent",
        "features": ["100% Offline", "Zero Quota Limits", "Private"]
    },
    {
        "id": "lmstudio/local-model",
        "provider": "lmstudio",
        "name": "LM Studio Local Model",
        "type": "Offline Local Model",
        "params": "Local",
        "speed": "Hardware Dependent",
        "features": ["100% Offline", "OpenAI-Compatible", "Private"]
    }
]

DEFAULT_MODEL = "orchestrator"
SUPPORTED_EFFORTS = ("low", "medium", "high", "xhigh", "max")
LEGACY_AUTO_ALIASES = {"auto", "smart", "hybrid"}
META_MODEL_MODES = {"orchestrator", "orch", "auto", "smart", "hybrid"}
ORCHESTRATOR_CONFIG_FILE = CONFIG_DIR / "orchestrator.json"
PLANS_DIR = CONFIG_DIR / "plans"


def normalize_model_mode(model_id: str) -> str:
    """Normalizes legacy 'auto'/'smart'/'hybrid' identifiers to 'orchestrator'."""
    raw = (model_id or "").strip()
    if not raw or raw.lower() in LEGACY_AUTO_ALIASES:
        return "orchestrator"
    if raw.lower() in ("orchestrator", "orch"):
        return "orchestrator"
    return raw


def get_default_role_models(keys: Optional[Dict[str, str]] = None) -> Tuple[str, str]:
    """Returns (planner_model, executor_model) defaults based on configured API keys."""
    k = keys if keys is not None else load_api_keys()
    if k.get("GEMINI_API_KEY"):
        planner = "gemini/gemini-3.8-flash-high"
    elif k.get("OPENROUTER_API_KEY"):
        planner = "openrouter/nvidia/nemotron-3-ultra-550b-a55b:free"
    elif k.get("NVIDIA_API_KEY"):
        planner = "nvidia/nemotron-3-ultra-550b-a55b"
    elif k.get("GROQ_API_KEY"):
        planner = "openai/gpt-oss-120b"
    else:
        planner = "ollama/qwen2.5-coder:7b"

    if k.get("GROQ_API_KEY"):
        executor = "openai/gpt-oss-120b"
    elif k.get("GEMINI_API_KEY"):
        executor = "gemini/gemini-3.8-flash"
    elif k.get("OPENROUTER_API_KEY"):
        executor = "openrouter/nvidia/nemotron-3-ultra-550b-a55b:free"
    else:
        executor = "ollama/qwen2.5-coder:7b"

    return planner, executor


def _normalize_effort(val: Any) -> Optional[str]:
    if isinstance(val, str):
        eff = val.strip().lower()
        if eff in SUPPORTED_EFFORTS:
            return eff
    return None


def load_orchestrator_config(keys: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """Loads persisted Orchestrator Planner/Executor configuration merged with defaults."""
    default_planner, default_executor = get_default_role_models(keys=keys)
    cfg: Dict[str, Any] = {
        "planner_model": default_planner,
        "executor_model": default_executor,
        "planner_effort": None,
        "executor_effort": None,
        "planner_fallbacks": [],
        "executor_fallbacks": [],
    }
    if ORCHESTRATOR_CONFIG_FILE.is_file():
        try:
            data = json.loads(ORCHESTRATOR_CONFIG_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                planner_loaded_valid = False
                executor_loaded_valid = False
                if isinstance(data.get("planner_model"), str):
                    pm = data["planner_model"].strip()
                    if pm and pm.lower() not in META_MODEL_MODES:
                        cfg["planner_model"] = pm
                        planner_loaded_valid = True
                if isinstance(data.get("executor_model"), str):
                    em = data["executor_model"].strip()
                    if em and em.lower() not in META_MODEL_MODES:
                        cfg["executor_model"] = em
                        executor_loaded_valid = True
                if planner_loaded_valid:
                    cfg["planner_effort"] = _normalize_effort(data.get("planner_effort"))
                if executor_loaded_valid:
                    cfg["executor_effort"] = _normalize_effort(data.get("executor_effort"))
                if isinstance(data.get("planner_fallbacks"), list):
                    cfg["planner_fallbacks"] = [
                        str(m).strip()
                        for m in data["planner_fallbacks"]
                        if str(m).strip() and str(m).strip().lower() not in META_MODEL_MODES
                    ]
                if isinstance(data.get("executor_fallbacks"), list):
                    cfg["executor_fallbacks"] = [
                        str(m).strip()
                        for m in data["executor_fallbacks"]
                        if str(m).strip() and str(m).strip().lower() not in META_MODEL_MODES
                    ]
        except Exception:
            pass
    return cfg


def save_orchestrator_config(cfg: Dict[str, Any]) -> Path:
    """Atomically persists Orchestrator Planner/Executor configuration to ~/.agx/orchestrator.json."""
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(
        {
            "planner_model": str(cfg.get("planner_model") or "").strip(),
            "executor_model": str(cfg.get("executor_model") or "").strip(),
            "planner_effort": _normalize_effort(cfg.get("planner_effort")),
            "executor_effort": _normalize_effort(cfg.get("executor_effort")),
            "planner_fallbacks": [
                str(m).strip()
                for m in (cfg.get("planner_fallbacks") or [])
                if str(m).strip() and str(m).strip().lower() not in META_MODEL_MODES
            ],
            "executor_fallbacks": [
                str(m).strip()
                for m in (cfg.get("executor_fallbacks") or [])
                if str(m).strip() and str(m).strip().lower() not in META_MODEL_MODES
            ],
        },
        indent=2,
    )
    tmp_path = ORCHESTRATOR_CONFIG_FILE.with_name(f".{ORCHESTRATOR_CONFIG_FILE.name}.{os.getpid()}.tmp")
    with open(tmp_path, "w", encoding="utf-8") as f:
        f.write(payload)
    os.replace(tmp_path, ORCHESTRATOR_CONFIG_FILE)
    return ORCHESTRATOR_CONFIG_FILE
