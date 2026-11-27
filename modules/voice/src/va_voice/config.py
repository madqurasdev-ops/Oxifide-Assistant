"""Voice configuration (defaults < voice.toml)."""
from __future__ import annotations

import os
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

SAMPLE_RATE = 16000


@dataclass
class AudioSettings:
    backend: str = "sounddevice"  # sounddevice | null
    input_device: str | int | None = None
    output_device: str | int | None = None


@dataclass
class WakeSettings:
    models: list[str] = field(default_factory=lambda: ["hey_jarvis"])
    threshold: float = 0.5
    inference_framework: str = "onnx"


@dataclass
class VadSettings:
    backend: str = "webrtc"  # webrtc | energy
    aggressiveness: int = 2
    energy_threshold: float = 500.0
    silence_ms: int = 800
    min_speech_ms: int = 250
    pre_roll_ms: int = 300
    no_speech_timeout_s: float = 6.0


@dataclass
class SttSettings:
    model: str = "small"
    device: str = "cpu"
    compute_type: str = "int8"
    language: str = "ru"
    beam_size: int = 1
    unload_after_s: float = 300.0


@dataclass
class TtsSettings:
    model: str = "ru_RU-irina-medium.onnx"
    length_scale: float = 1.0
    unload_after_s: float = 600.0


@dataclass
class VoiceConfig:
    audio: AudioSettings = field(default_factory=AudioSettings)
    wake: WakeSettings = field(default_factory=WakeSettings)
    vad: VadSettings = field(default_factory=VadSettings)
    stt: SttSettings = field(default_factory=SttSettings)
    tts: TtsSettings = field(default_factory=TtsSettings)
    models_dir: Path = field(default_factory=lambda: default_models_dir())

    def resolve_model(self, name: str) -> Path:
        p = Path(name).expanduser()
        return p if p.is_absolute() else self.models_dir / p


def default_models_dir() -> Path:
    if env := os.environ.get("VA_MODELS_DIR"):
        return Path(env).expanduser()
    if env := os.environ.get("VA_DATA_DIR"):
        return Path(env).expanduser() / "models"
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA", Path.home())) / "VoiceAssistant" / "models"
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "voice-assistant" / "models"


def load_config(path: Path | None = None) -> VoiceConfig:
    if path is None:
        env = os.environ.get("VOICE_CONFIG")
        local = Path.cwd() / "voice.toml"
        path = Path(env) if env else (local if local.exists() else None)
    data: dict[str, Any] = {}
    if path is not None:
        with open(path, "rb") as f:
            data = tomllib.load(f)
    cfg = VoiceConfig(
        audio=AudioSettings(**data.get("audio", {})),
        wake=WakeSettings(**data.get("wake", {})),
        vad=VadSettings(**data.get("vad", {})),
        stt=SttSettings(**data.get("stt", {})),
        tts=TtsSettings(**data.get("tts", {})),
    )
    if backend := os.environ.get("VOICE_AUDIO_BACKEND"):
        cfg.audio.backend = backend
    return cfg
