"""Personality configuration: defaults < personality.toml < persona overrides saved at runtime."""
from __future__ import annotations

import logging
import os
import sys
import tomllib
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any

log = logging.getLogger("va_personality.config")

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
class PersonalityConfig:
    persona: Persona = field(default_factory=Persona)
    data_dir: Path = field(default_factory=lambda: default_data_dir())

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
    for moved in ("memory", "embedding"):
        if moved in data:
            log.warning("[%s] in personality.toml is ignored: memory moved to modules/memory (memory.toml)", moved)
    return PersonalityConfig(persona=Persona(**data.get("persona", {})))
