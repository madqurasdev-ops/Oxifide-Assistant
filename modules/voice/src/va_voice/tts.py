"""Text-to-speech with Piper (loaded lazily, unloaded after idle). Supports piper-tts 1.2 and 1.3+ APIs."""
from __future__ import annotations

import wave
from pathlib import Path
from typing import Any

from .config import VoiceConfig
from .lazy import LazyComponent, require


class TextToSpeech(LazyComponent):
    name = "tts"

    def __init__(self, cfg: VoiceConfig):
        super().__init__(cfg.tts.unload_after_s)
        self.cfg = cfg

    def _load(self) -> Any:
        piper = require("piper", "tts")
        path = self.cfg.resolve_model(self.cfg.tts.model)
        if not path.exists():
            raise FileNotFoundError(
                f"Piper voice not found: {path}. Download <voice>.onnx and <voice>.onnx.json from "
                "https://huggingface.co/rhasspy/piper-voices into the models dir (see modules/voice/README.md).")
        return piper.PiperVoice.load(str(path))

    def synthesize(self, text: str) -> tuple[bytes, int]:
        """Returns (int16 mono PCM, sample_rate)."""
        with self.use() as voice:
            piper = require("piper", "tts")
            if hasattr(piper, "SynthesisConfig"):  # piper-tts >= 1.3
                syn = piper.SynthesisConfig(length_scale=self.cfg.tts.length_scale)
                chunks = list(voice.synthesize(text, syn_config=syn))
                rate = chunks[0].sample_rate if chunks else voice.config.sample_rate
                return b"".join(c.audio_int16_bytes for c in chunks), rate
            pcm = b"".join(voice.synthesize_stream_raw(text, length_scale=self.cfg.tts.length_scale))
            return pcm, voice.config.sample_rate


def write_wav(path: str | Path, pcm: bytes, sample_rate: int) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        w.writeframes(pcm)
