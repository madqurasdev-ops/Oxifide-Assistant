"""Wake-word detector used by the heavy voice process (listen(wait_for_wake=true), legacy single-process mode).

The always-on path is the separate light process `va_voice.wake_server`; both share `wake_engines`.
"""
from __future__ import annotations

from typing import Any

from .config import VoiceConfig
from .lazy import LazyComponent
from .wake_engines import WakeModelMissing, build_spotter

__all__ = ["WakeModelMissing", "WakeWordDetector"]


class WakeWordDetector(LazyComponent):
    name = "wake"

    def __init__(self, cfg: VoiceConfig):
        super().__init__(unload_after_s=0)  # needed continuously while listening; unloaded explicitly
        self.cfg = cfg

    def _load(self) -> Any:
        return build_spotter(self.cfg)

    def process(self, block: bytes) -> tuple[str, float] | None:
        """Feed one 80 ms int16 block; returns (wake_word, score) when triggered."""
        hit = self.get().process(block)
        return (hit.phrase, hit.score) if hit else None

    def reset(self) -> None:
        if self.loaded:
            self._model.reset()
