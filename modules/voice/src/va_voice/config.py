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


WHISPER_MODELS = ("tiny", "base", "small")  # offered in settings; v1 default: base


@dataclass
class SttSettings:
    model: str = "base"  # tiny | base | small (or a path to a local CTranslate2 model dir)
    device: str = "auto"  # auto (CUDA if available, else CPU) | cuda | cpu
    compute_type: str = "auto"  # auto: float16 on CUDA, int8 on CPU; or any CTranslate2 type
    language: str = "ru"
    beam_size: int = 1
    unload_after_s: float = 300.0

    def __post_init__(self) -> None:
        self.model = validate_whisper_model(self.model)
        if self.device not in ("auto", "cuda", "cpu"):
            raise ValueError(f"stt.device must be auto, cuda or cpu, got {self.device!r}")


def validate_whisper_model(name: str) -> str:
    """tiny/base/small (case-insensitive) or an explicit local path; anything else is a config error."""
    value = (name or "").strip()
    if value.lower() in WHISPER_MODELS:
        return value.lower()
    if "/" in value or "\\" in value or value.startswith("~"):
        return value
    raise ValueError(f"stt.model must be one of {list(WHISPER_MODELS)} or a path to a local model, got {name!r}")


@dataclass
class XttsSettings:
    """XTTS-v2 zero-shot voice clone (coqui-tts, idiap fork). Runs in a child process: see tts_xtts.py."""
    model_dir: str = "xtts_v2"            # config.json + model.pth + vocab.json; relative to models dir
    reference: str = ""                   # file, folder or list joined by os.pathsep; env VA_VOICE_REF wins
    language: str = "ru"
    device: str = "auto"                  # auto (CUDA, else fall back to Piper) | cuda | cpu (slow, for tests)
    python: str = ""                      # interpreter for the worker; empty = the one running va-voice
    cache_dir: str = ""                   # speaker-latents cache; empty = <models dir>/../cache/xtts-latents
    temperature: float = 0.7
    repetition_penalty: float = 5.0
    top_k: int = 50
    top_p: float = 0.85
    length_penalty: float = 1.0
    speed: float = 1.0
    enable_text_splitting: bool = False   # we split into sentences ourselves (streaming)
    stream: bool = True                   # inference_stream inside a sentence: first audio sooner
    stream_chunk_size: int = 20
    gpt_cond_len: int = 30                # seconds of reference used for GPT latents
    gpt_cond_chunk_len: int = 6           # latents averaged over chunks of this length
    max_ref_length: int = 30              # seconds per clip
    ref_sample_rate: int = 22050
    ref_trim_db: float = 40.0             # silence below peak-40 dB is trimmed at edges / long pauses shortened
    load_timeout_s: float = 300.0
    use_deepspeed: bool = False


@dataclass
class TtsSettings:
    model: str = "ru_RU-denis-medium.onnx"   # Piper voice (+ .onnx.json next to it), relative to models dir
    length_scale: float = 1.0
    unload_after_s: float = 600.0
    engine: str = "auto"                  # auto (xtts if possible, else piper) | xtts | piper
    max_sentence_chars: int = 180         # XTTS ru limit is 182 chars per chunk
    piper_process: bool = True            # Piper in a worker process: unload really frees its RAM
    pronunciations: dict[str, str] = field(default_factory=dict)  # [tts.pronunciations] "ВДНХ" = "Вэ-Дэ-Эн-Ха"
    xtts: XttsSettings = field(default_factory=XttsSettings)

    def __post_init__(self) -> None:
        if isinstance(self.xtts, dict):  # [tts.xtts] table from voice.toml
            self.xtts = XttsSettings(**self.xtts)
        self.engine = normalize_tts_engine(self.engine)
        if self.engine not in TTS_ENGINES:
            raise ValueError(f"tts.engine must be one of {TTS_ENGINES}, got {self.engine!r}")
        if env := os.environ.get("VA_TTS_ENGINE", "").strip():  # env (.env / host settings) beats voice.toml
            engine = normalize_tts_engine(env)
            if engine in TTS_ENGINES:
                self.engine = engine
            else:  # a typo in .env must not kill the voice module
                print(f"va_voice: VA_TTS_ENGINE={env!r} is not one of {TTS_ENGINES}; using {self.engine!r}",
                      file=sys.stderr)


TTS_ENGINES = ("auto", "xtts", "piper")
_TTS_ALIASES = {"xtts-v2": "xtts", "xtts_v2": "xtts", "xttsv2": "xtts", "coqui": "xtts", "piper-tts": "piper"}


def normalize_tts_engine(value: str) -> str:
    v = (value or "").strip().lower()
    return _TTS_ALIASES.get(v, v)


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
        stt=SttSettings(**_stt_overrides(data.get("stt", {}))),
        tts=TtsSettings(**data.get("tts", {})),
    )
    if backend := os.environ.get("VOICE_AUDIO_BACKEND"):
        cfg.audio.backend = backend
    return cfg


def _stt_overrides(stt: dict[str, Any]) -> dict[str, Any]:
    """Host settings (Mainframe → Whisper) arrive as env: VA_STT_MODEL, VA_STT_DEVICE."""
    stt = dict(stt)
    if model := os.environ.get("VA_STT_MODEL"):
        stt["model"] = model
    if device := os.environ.get("VA_STT_DEVICE"):
        stt["device"] = device
    return stt
