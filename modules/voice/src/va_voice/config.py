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


WAKE_ENGINES = ("vosk", "sherpa", "openwakeword")
DEFAULT_THRESHOLDS = {"vosk": 0.8, "sherpa": 0.25, "openwakeword": 0.5}


@dataclass
class WakeSettings:
    """Always-on wake word «Артём» (separate light process `python -m va_voice.wake_server`).

    Engines: vosk (v1 default: vosk-model-small-ru grammar mode) | sherpa (sherpa-onnx KWS, lighter, path to a
    fine-tuned model in v2) | openwakeword (optional; ~145 MB on import). Env overrides: VA_WAKE_ENGINE, VA_WAKE_MODEL.
    """

    engine: str = "vosk"
    keywords: list[str] = field(default_factory=lambda: ["артём"])  # "артем" is not in small-ru vocab (ignored)
    threshold: float | None = None  # vosk: word confidence 0..1 (0.8) | sherpa: keywords_threshold (0.25) | oww (0.5)
    enabled_on_start: bool = True  # start listening as soon as the process is up
    capture_followup: bool = True  # record the command after the wake word and hand it to the host as a WAV
    followup_timeout_s: float = 5.0  # wait this long for the command to start after the wake word
    # --- vosk ---
    vosk_model: str = "vosk-model-small-ru-0.22"  # dir in models dir (tools/download_wake_model.py)
    vosk_garbage: str = "builtin"  # builtin | none | path to a words file (grammar filler against false alarms)
    # Latency: do not wait for Vosk's end-of-utterance silence. When the partial result has contained a keyword for this
    # long (ms of audio) the recognizer is finalized early and the keyword's own per-word confidence is checked against
    # `threshold` as usual. 0 = off (decide on final results only; ~1 s later).
    partial_confirm_ms: int = 160
    # --- sherpa-onnx KWS ---
    sherpa_model: str = "kws/sherpa-onnx-streaming-zipformer-small-ru-vosk-int8-2025-08-16"
    keywords_file: str = ""  # optional ready sherpa-format keywords file (else tokenized with bpe.model)
    boost: float = 1.0  # sherpa keywords_score
    num_threads: int = 1
    # --- openWakeWord ---
    models: list[str] = field(default_factory=list)  # pretrained names or .onnx/.tflite paths
    inference_framework: str = "onnx"

    def __post_init__(self) -> None:
        if self.engine not in WAKE_ENGINES:
            raise ValueError(f"wake.engine must be one of {list(WAKE_ENGINES)}, got {self.engine!r}")
        if self.threshold is None:
            self.threshold = DEFAULT_THRESHOLDS[self.engine]

    @property
    def phrase(self) -> str:
        return ", ".join(self.labels)

    @property
    def labels(self) -> list[str]:
        return list(self.models) if self.engine == "openwakeword" else list(self.keywords)

    @property
    def model(self) -> str:
        return {"vosk": self.vosk_model, "sherpa": self.sherpa_model}.get(self.engine, ", ".join(self.models))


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
