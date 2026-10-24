import os
import json
from pathlib import Path

# Paths
BASE_DIR = Path(__file__).resolve().parent
SKILLS_DIR = BASE_DIR / "skills"
RULES_DIR = BASE_DIR / "rules"
RULES_FILE = RULES_DIR / "Rules.md"
HISTORY_FILE = Path.home() / ".agx_history"
CONFIG_DIR = Path.home() / ".agx"
LOG_FILE = CONFIG_DIR / "agx.log"

os.makedirs(CONFIG_DIR, exist_ok=True)

# Helper to find API keys from llm-proxy-cli or environment
def load_api_keys() -> dict:
    keys = {
        "NVIDIA_API_KEY": os.environ.get("NVIDIA_API_KEY", ""),
        "GROQ_API_KEY": os.environ.get("GROQ_API_KEY", ""),
        "ANTHROPIC_API_KEY": os.environ.get("ANTHROPIC_API_KEY", ""),
        "OPENAI_API_KEY": os.environ.get("OPENAI_API_KEY", "")
    }

    # Check llm-proxy-cli keys.json
    llm_proxy_keys_path = Path.home() / "AppData" / "Local" / "llm-proxy-cli" / "llm-proxy-cli" / "keys.json"
    if llm_proxy_keys_path.exists():
        try:
            with open(llm_proxy_keys_path, "r", encoding="utf-8") as f:
                data = json.load(f)
                for k, v in data.items():
                    # Only override if not already set or if current is placeholder
                    if v and not v.startswith("buraya_") and not keys.get(k):
                        keys[k] = v
                    elif not keys.get(k):
                        keys[k] = v
        except Exception:
            pass

    return keys

KEYS = load_api_keys()

PROVIDERS = {
    "nvidia": {
        "base_url": "https://integrate.api.nvidia.com/v1",
        "api_key": KEYS.get("NVIDIA_API_KEY", "")
    },
    "groq": {
        "base_url": "https://api.groq.com/openai/v1",
        "api_key": KEYS.get("GROQ_API_KEY", "")
    }
}

# Verified elite coding and reasoning models (strictly NO "tırt" models for coding)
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
        "id": "llama-3.3-70b-versatile",
        "provider": "groq",
        "name": "Llama 3.3 70B Versatile",
        "type": "General Coding & Fast Chat",
        "params": "70B",
        "speed": "Ultra-Fast (300+ tok/s)",
        "features": ["Function Calling", "Full Tool Use", "High Speed"]
    },
    {
        "id": "qwen-2.5-coder-32b",
        "provider": "groq",
        "name": "Qwen 2.5 Coder 32B",
        "type": "Specialized Coding",
        "params": "32B",
        "speed": "Ultra-Fast (280+ tok/s)",
        "features": ["Code Synthesis", "Refactoring", "Syntax Precision"]
    },
    {
        "id": "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning",
        "provider": "nvidia",
        "name": "Nemotron-3 Nano Omni (30B)",
        "type": "Fast Reasoning",
        "params": "30B",
        "speed": "Very Fast",
        "features": ["Chain-of-Thought", "Lightweight Logic"]
    }
]

DEFAULT_MODEL = "nvidia/nemotron-3-ultra-550b-a55b"
