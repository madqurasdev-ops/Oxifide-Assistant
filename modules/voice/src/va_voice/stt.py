"""Speech-to-text with faster-whisper (loaded lazily, unloaded after idle).

device=auto: CUDA (float16) when CTranslate2 sees a GPU, otherwise CPU (int8). If CUDA fails — at load or at the
first transcription (typical on Windows when cuBLAS/cuDNN DLLs are missing) — the model is reloaded on CPU once.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from .config import VoiceConfig
from .lazy import LazyComponent, require

log = logging.getLogger("va_voice.stt")
CUDA_ERROR_HINTS = ("cuda", "cublas", "cudnn", "cufft", "nvrtc", "gpu")


def cuda_available() -> bool:
    try:
        ct2 = require("ctranslate2", "stt")
        return ct2.get_cuda_device_count() > 0
    except Exception:  # missing driver / package: just use CPU
        return False


def resolve_device(device: str, compute_type: str, has_cuda: bool) -> tuple[str, str]:
    dev = ("cuda" if has_cuda else "cpu") if device == "auto" else device
    ct = ("float16" if dev == "cuda" else "int8") if compute_type == "auto" else compute_type
    return dev, ct


def is_cuda_error(e: BaseException) -> bool:
    return any(h in str(e).lower() for h in CUDA_ERROR_HINTS)


class SpeechToText(LazyComponent):
    name = "stt"

    def __init__(self, cfg: VoiceConfig):
        super().__init__(cfg.stt.unload_after_s)
        self.cfg = cfg
        self.device: str | None = None
        self.compute_type: str | None = None
        self._force_cpu = False

    def _model_ref(self) -> str:
        local = self.cfg.resolve_model(self.cfg.stt.model)
        return str(local) if local.exists() else self.cfg.stt.model  # size name -> downloaded into models_dir/whisper

    def _load(self) -> Any:
        fw = require("faster_whisper", "stt")
        s = self.cfg.stt
        device = "cpu" if self._force_cpu else s.device
        dev, ct = resolve_device(device, s.compute_type if not self._force_cpu else "auto",
                                 has_cuda=device != "cpu" and cuda_available())
        try:
            model = fw.WhisperModel(self._model_ref(), device=dev, compute_type=ct,
                                    download_root=str(self.cfg.models_dir / "whisper"))
        except Exception as e:
            if dev != "cuda":
                raise
            log.warning("whisper on CUDA failed (%s); falling back to CPU int8", e)
            dev, ct = "cpu", "int8"
            model = fw.WhisperModel(self._model_ref(), device=dev, compute_type=ct,
                                    download_root=str(self.cfg.models_dir / "whisper"))
        self.device, self.compute_type = dev, ct
        log.info("whisper %s loaded on %s (%s)", s.model, dev, ct)
        return model

    def _run(self, src: Any, lang: str | None, speech_confirmed: bool = False) -> dict[str, Any]:
        def decode(model: Any, **kw: Any) -> tuple[str, Any]:
            segments, info = model.transcribe(src, language=lang, beam_size=self.cfg.stt.beam_size, **kw)
            return " ".join(seg.text.strip() for seg in segments).strip(), info  # decoding happens while iterating

        with self.use() as model:
            text, info = decode(model)
            if not text and speech_confirmed:
                # Whisper's own "no speech" / low-logprob guards sometimes drop a short, quiet phrase that the VAD did hear
                # (~6% of recorded commands on base): decode once more without them. Never for files/unknown audio —
                # without the guards silence and noise turn into hallucinated text.
                text, info = decode(model, temperature=0.0, no_speech_threshold=None, log_prob_threshold=None)
                if text:
                    log.info("whisper: empty first pass, recovered %d chars with the guards off", len(text))
        return {"text": text, "language": info.language, "duration_s": round(float(info.duration), 2)}

    def transcribe(self, audio: bytes | str | Path, language: str | None = None) -> dict[str, Any]:
        """audio: 16 kHz mono int16 PCM bytes (a VAD-confirmed utterance), or a path to an audio file."""
        lang = language if language is not None else (self.cfg.stt.language or None)
        speech_confirmed = isinstance(audio, bytes)
        if isinstance(audio, bytes):
            np = require("numpy", "audio")
            src: Any = np.frombuffer(audio, dtype=np.int16).astype(np.float32) / 32768.0
        else:
            src = str(audio)
        try:
            return self._run(src, lang, speech_confirmed)
        except Exception as e:
            if self.device != "cuda" or not is_cuda_error(e):
                raise
            log.warning("whisper CUDA inference failed (%s); reloading on CPU", e)
            self._force_cpu = True
            self.unload()
            return self._run(src, lang, speech_confirmed)

    def info(self) -> dict[str, Any]:
        return {"model": self.cfg.stt.model, "device": self.device or self.cfg.stt.device,
                "compute_type": self.compute_type or self.cfg.stt.compute_type}
