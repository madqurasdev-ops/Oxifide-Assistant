"""Personality configuration: defaults < personality.toml < persona overrides saved at runtime."""
from __future__ import annotations

import logging
import os
import sys
import tomllib
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any

from .defaults import load_persona_defaults

log = logging.getLogger("va_personality.config")

_DEFAULTS = load_persona_defaults()  # Артём from defaults/artem.md (resolved relative to the package, not cwd)
DEFAULT_NAME = _DEFAULTS.name
DEFAULT_SYSTEM_PROMPT = _DEFAULTS.system_prompt
DEFAULT_STYLE = "спокойно, коротко, по делу; без эмодзи; удобно для озвучки"

# Pre-Артём defaults ("Мира"). Values equal to these in an old, unversioned persona.override.json are
# treated as stale defaults, not as an explicit user choice (see PersonalityService._load_persona).
LEGACY_DEFAULTS: dict[str, Any] = {
    "name": "Мира",
    "style": "дружелюбно, коротко, по делу; без эмодзи; удобно для озвучки",
    "system_prompt": (
        "Ты — {name}, голосовой ассистент-компаньон на компьютере пользователя.\n"
        "Язык ответа: {language}. Стиль: {style}.\n"
        "Не выдумывай факты о пользователе; если не знаешь — спроси."
    ),
}
LEGACY_STYLES = {LEGACY_DEFAULTS["style"],
                 "дружелюбно, коротко, по делу; без эмодзи; отвечай так, чтобы было удобно слушать голосом"}


@dataclass
class Persona:
    name: str = DEFAULT_NAME
    language: str = "ru"
    style: str = DEFAULT_STYLE
    system_prompt: str = DEFAULT_SYSTEM_PROMPT
    temperature: float = 0.7
    max_tokens: int = 400

    def render(self) -> str:
        # Plain replacement instead of str.format: user/markdown prompts may contain literal braces.
        out = self.system_prompt
        for key, value in (("name", self.name), ("language", self.language), ("style", self.style)):
            out = out.replace("{" + key + "}", str(value))
        return out

    def patched(self, patch: dict[str, Any]) -> "Persona":
        allowed = {f.name for f in fields(self)}
        unknown = set(patch) - allowed
        if unknown:
            raise ValueError(f"Unknown persona fields: {sorted(unknown)}")
        return Persona(**{**asdict(self), **patch})


@dataclass
class LoreSettings:
    """Optional world notes appended to the system prompt (defaults/artem_lore.md)."""

    enabled: str = "auto"  # auto (only while the persona is the default Артём) | always | off
    file: str = ""  # empty = <defaults dir>/artem_lore.md
    max_tokens: int = 600  # estimated (≈3 chars per token for Russian)
    select: str = "relevant"  # relevant (intro + sections/examples closest to the user's text) | truncate


@dataclass
class PersonalityConfig:
    persona: Persona = field(default_factory=Persona)
    lore: LoreSettings = field(default_factory=LoreSettings)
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
    return PersonalityConfig(persona=Persona(**data.get("persona", {})), lore=LoreSettings(**data.get("lore", {})))
