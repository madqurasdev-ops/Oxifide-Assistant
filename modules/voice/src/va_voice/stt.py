"""Speech-to-text with faster-whisper (loaded lazily, unloaded after idle)."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from .config import VoiceConfig
from .lazy import LazyComponent, require


class SpeechToText(LazyComponent):
    name = "stt"

    def __init__(self, cfg: VoiceConfig):
        super().__init__(cfg.stt.unload_after_s)
        self.cfg = cfg

    def _load(self) -> Any:
        fw = require("faster_whisper", "stt")
        s = self.cfg.stt
        local = self.cfg.resolve_model(s.model)
        model = str(local) if local.exists() else s.model  # size name -> downloaded into models_dir/whisper
        return fw.WhisperModel(model, device=s.device, compute_type=s.compute_type,
                               download_root=str(self.cfg.models_dir / "whisper"))

    def transcribe(self, audio: bytes | str | Path, language: str | None = None) -> dict[str, Any]:
        """audio: 16 kHz mono int16 PCM bytes, or a path to an audio file."""
        lang = language if language is not None else (self.cfg.stt.language or None)
        if isinstance(audio, bytes):
            np = require("numpy", "audio")
            src: Any = np.frombuffer(audio, dtype=np.int16).astype(np.float32) / 32768.0
        else:
            src = str(audio)
        with self.use() as model:
            segments, info = model.transcribe(src, language=lang, beam_size=self.cfg.stt.beam_size)
            text = " ".join(seg.text.strip() for seg in segments).strip()
        return {"text": text, "language": info.language, "duration_s": round(float(info.duration), 2)}
