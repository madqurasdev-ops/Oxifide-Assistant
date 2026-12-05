"""Brain configuration: defaults < brain.toml < env vars. API keys are read from env only."""
from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_PROVIDERS: dict[str, dict] = {
    "nvidia": {
        "kind": "openai",
        "base_url": "https://integrate.api.nvidia.com/v1",
        "api_key_env": "NVIDIA_API_KEY",
        "model": "meta/llama-3.3-70b-instruct",
        "embed_model": "nvidia/nv-embedqa-e5-v5",
    },
    "gemini": {
        "kind": "gemini",
        "base_url": "https://generativelanguage.googleapis.com/v1beta",
        "api_key_env": "GEMINI_API_KEY",
        "model": "gemini-2.5-flash",
        "embed_model": "gemini-embedding-001",
    },
    "openrouter": {
        "kind": "openai",
        "base_url": "https://openrouter.ai/api/v1",
        "api_key_env": "OPENROUTER_API_KEY",
        "model": "meta-llama/llama-3.3-70b-instruct:free",
        "embed_model": "",
    },
    # Optional local OpenAI-compatible server (Ollama, LM Studio, llama.cpp server). No key needed.
    # Off by default; when enabled and not listed in `order`, it is appended LAST (after the cloud).
    "ollama": {
        "kind": "ollama",
        "base_url": "http://localhost:11434/v1",
        "api_key_env": "OLLAMA_API_KEY",  # optional (e.g. a proxy in front of Ollama)
        "model": "qwen2.5:7b-instruct",
        "embed_model": "",
        "enabled": False,
        "probe_timeout_s": 1.5,
    },
}
DEFAULT_ORDER = ["nvidia", "gemini", "openrouter"]
LOCAL_KINDS = {"ollama"}


@dataclass
class ProviderConfig:
    name: str
    kind: str  # "openai" (OpenAI-compatible) | "gemini"
    base_url: str
    api_key_env: str
    model: str
    embed_model: str = ""
    extra_headers: dict[str, str] = field(default_factory=dict)
    enabled: bool = True
    probe_timeout_s: float = 1.5  # local providers: quick reachability check before a chat

    @property
    def is_local(self) -> bool:
        return self.kind in LOCAL_KINDS

    @property
    def api_key(self) -> str | None:
        return os.environ.get(self.api_key_env) or None


@dataclass
class BrainConfig:
    order: list[str]
    providers: dict[str, ProviderConfig]
    timeout_s: float = 60.0
    cooldown_s: float = 60.0
    local_skills: bool = True  # time/date/weekday/timer/calculator answered without an LLM


def _env_flag(name: str, default: bool) -> bool:
    v = os.environ.get(name)
    if v is None or not v.strip():
        return default
    return v.strip().lower() not in ("0", "false", "no", "off")


def _find_config_file() -> Path | None:
    env = os.environ.get("BRAIN_CONFIG")
    if env:
        return Path(env)
    local = Path.cwd() / "brain.toml"
    return local if local.exists() else None


def load_config(path: Path | None = None) -> BrainConfig:
    path = path or _find_config_file()
    data: dict = {}
    if path is not None:
        with open(path, "rb") as f:
            data = tomllib.load(f)

    raw = {k: dict(v) for k, v in DEFAULT_PROVIDERS.items()}
    for name, override in data.get("providers", {}).items():
        raw.setdefault(name, {}).update(override)

    ollama = raw["ollama"]
    ollama["enabled"] = _env_flag("BRAIN_OLLAMA", bool(ollama.get("enabled", False)))
    if url := os.environ.get("OLLAMA_BASE_URL", "").strip():
        ollama["base_url"] = url
    if model := os.environ.get("OLLAMA_MODEL", "").strip():
        ollama["model"] = model

    providers = {name: ProviderConfig(name=name, **cfg) for name, cfg in raw.items()}
    order = list(data.get("order", DEFAULT_ORDER))
    if env_order := os.environ.get("BRAIN_PROVIDER_ORDER"):
        order = [p.strip() for p in env_order.split(",") if p.strip()]
    for name, pc in providers.items():  # enabled local providers go last unless placed explicitly
        if pc.is_local and pc.enabled and name not in order:
            order.append(name)
    unknown = [p for p in order if p not in providers]
    if unknown:
        raise ValueError(f"Unknown providers in order: {unknown}")
    return BrainConfig(
        order=order,
        providers=providers,
        timeout_s=float(data.get("timeout_s", 60)),
        cooldown_s=float(data.get("cooldown_s", 60)),
        local_skills=_env_flag("BRAIN_LOCAL_SKILLS", bool(data.get("skills", {}).get("enabled", True))),
    )
