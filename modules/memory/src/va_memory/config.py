"""Memory configuration: defaults < memory.toml (MEMORY_CONFIG)."""
from __future__ import annotations

import os
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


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
class MemoryConfig:
    memory: MemorySettings = field(default_factory=MemorySettings)
    embedding: EmbeddingSettings = field(default_factory=EmbeddingSettings)
    data_dir: Path = field(default_factory=lambda: default_data_dir())

    @property
    def db_path(self) -> Path:
        return Path(self.memory.db_path).expanduser() if self.memory.db_path else self.data_dir / "memory.sqlite3"


def default_data_dir() -> Path:
    if env := os.environ.get("VA_DATA_DIR"):
        return Path(env).expanduser()
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA", Path.home())) / "VoiceAssistant"
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "voice-assistant"


def load_config(path: Path | None = None) -> MemoryConfig:
    if path is None:
        env = os.environ.get("MEMORY_CONFIG")
        local = Path.cwd() / "memory.toml"
        path = Path(env) if env else (local if local.exists() else None)
    data: dict[str, Any] = {}
    if path is not None:
        with open(path, "rb") as f:
            data = tomllib.load(f)
    return MemoryConfig(
        memory=MemorySettings(**data.get("memory", {})),
        embedding=EmbeddingSettings(**data.get("embedding", {})),
    )
