"""Wake-word detection with openWakeWord (loaded lazily)."""
from __future__ import annotations

import contextlib
import logging
import sys
from typing import Any

from .config import VoiceConfig
from .lazy import LazyComponent, require

log = logging.getLogger("va_voice.wake")


class WakeWordDetector(LazyComponent):
    name = "wake"

    def __init__(self, cfg: VoiceConfig):
        super().__init__(unload_after_s=0)  # needed continuously while listening; unloaded explicitly
        self.cfg = cfg

    def _model_refs(self) -> list[str]:
        refs = []
        for m in self.cfg.wake.models:
            if m.endswith((".onnx", ".tflite")):
                refs.append(str(self.cfg.resolve_model(m)))
            else:
                refs.append(m)  # openWakeWord pretrained model name
        return refs

    def _load(self) -> Any:
        if not self.cfg.wake.models:
            raise ValueError("wake.models is empty: configure at least one wake-word model")
        oww_model = require("openwakeword.model", "wake")
        kwargs = dict(wakeword_models=self._model_refs(), inference_framework=self.cfg.wake.inference_framework)
        try:
            return oww_model.Model(**kwargs)
        except Exception as e:  # pretrained files are not downloaded on install; fetch once, then retry
            pretrained = [m for m in self.cfg.wake.models if not m.endswith((".onnx", ".tflite"))]
            if not pretrained:
                raise
            log.info("downloading openWakeWord models %s (%s)", pretrained, e)
            with contextlib.redirect_stdout(sys.stderr):  # stdout is the MCP channel
                require("openwakeword.utils", "wake").download_models(model_names=pretrained)
            return oww_model.Model(**kwargs)

    def process(self, block: bytes) -> tuple[str, float] | None:
        """Feed one 80 ms int16 block; returns (wake_word, score) when triggered."""
        np = require("numpy", "audio")
        scores: dict[str, float] = self.get().predict(np.frombuffer(block, dtype=np.int16))
        if not scores:
            return None
        name, score = max(scores.items(), key=lambda kv: kv[1])
        return (name, float(score)) if score >= self.cfg.wake.threshold else None

    def reset(self) -> None:
        if self.loaded:
            self._model.reset()
