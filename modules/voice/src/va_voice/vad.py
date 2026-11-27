"""Voice activity detection backends operating on 16 kHz mono int16 frames of 10/20/30 ms."""
from __future__ import annotations

import math
from array import array
from typing import Protocol

from .config import SAMPLE_RATE, VadSettings
from .lazy import require


class Vad(Protocol):
    def is_speech(self, frame: bytes) -> bool: ...


def rms_int16(frame: bytes) -> float:
    samples = array("h")
    samples.frombytes(frame[: len(frame) // 2 * 2])
    if not samples:
        return 0.0
    return math.sqrt(sum(s * s for s in samples) / len(samples))


class EnergyVad:
    def __init__(self, threshold: float = 500.0):
        self.threshold = threshold

    def is_speech(self, frame: bytes) -> bool:
        return rms_int16(frame) >= self.threshold


class WebRtcVad:
    def __init__(self, aggressiveness: int = 2):
        self._vad = require("webrtcvad", "vad").Vad(aggressiveness)

    def is_speech(self, frame: bytes) -> bool:
        return bool(self._vad.is_speech(frame, SAMPLE_RATE))


def build_vad(cfg: VadSettings) -> Vad:
    if cfg.backend == "webrtc":
        return WebRtcVad(cfg.aggressiveness)
    if cfg.backend == "energy":
        return EnergyVad(cfg.energy_threshold)
    raise ValueError(f"Unknown vad.backend: {cfg.backend}")
