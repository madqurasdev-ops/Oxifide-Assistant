"""Personality configuration: defaults < personality.toml < persona overrides saved at runtime."""
from __future__ import annotations

import os
import sys
import tomllib
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any

DEFAULT_SYSTEM_PROMPT = (
    "Ты — {name}, голосовой ассистент-компаньон на компьютере пользователя.\n"
    "Язык ответа: {language}. Стиль: {style}.\n"
    "Не выдумывай факты о пользователе; если не знаешь — спроси."
)


@dataclass
class Persona:
    name: str = "Мира"
    language: str = "ru"
    style: str = "дружелюбно, коротко, по делу; без эмодзи; удобно для озвучки"
    system_prompt: str = DEFAULT_SYSTEM_PROMPT
    temperature: float = 0.7
    max_tokens: int = 400

    def render(self) -> str:
        return self.system_prompt.format(name=self.name, language=self.language, style=self.style)

    def patched(self, patch: dict[str, Any]) -> "Persona":
        allowed = {f.name for f in fields(self)}
        unknown = set(patch) - allowed
        if unknown:
            raise ValueError(f"Unknown persona fields: {sorted(unknown)}")
        return Persona(**{**asdict(self), **patch})


@dataclass
class MemorySettings:
    db_path: str = ""
    recent_messages: int = 12
    summarize_after: int = 24
    keep_recent: int = 8
    top_k: int = 4
    min_score: float = 0.25
    embed_turns: bool = True


@dataclass
class EmbeddingSettings:
    mode: str = "local-hash"  # local-hash | fastembed | external
    fastembed_model: str = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
    hash_dim: int = 256


@dataclass
class PersonalityConfig:
    persona: Persona = field(default_factory=Persona)
    memory: MemorySettings = field(default_factory=MemorySettings)
    embedding: EmbeddingSettings = field(default_factory=EmbeddingSettings)
    data_dir: Path = field(default_factory=lambda: default_data_dir())

    @property
    def db_path(self) -> Path:
        return Path(self.memory.db_path).expanduser() if self.memory.db_path else self.data_dir / "personality.sqlite3"

    @property
    def persona_override_path(self) -> Path:
        return self.data_dir / "persona.override.json"


def default_data_dir() -> Path:
    if env := os.environ.get("VA_DATA_DIR"):
        return Path(env).expanduser()
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA", Path.home())) / "VoiceAssistant"
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "voice-assistant"


def load_config(path: Path | None = None) -> PersonalityConfig:
    if path is None:
        env = os.environ.get("PERSONALITY_CONFIG")
        local = Path.cwd() / "personality.toml"
        path = Path(env) if env else (local if local.exists() else None)
    data: dict[str, Any] = {}
    if path is not None:
        with open(path, "rb") as f:
            data = tomllib.load(f)
    return PersonalityConfig(
        persona=Persona(**data.get("persona", {})),
        memory=MemorySettings(**data.get("memory", {})),
        embedding=EmbeddingSettings(**data.get("embedding", {})),
    )
