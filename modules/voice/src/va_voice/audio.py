"""Microphone / speaker I/O. `sounddevice` is imported lazily; `null` backend is for headless dev and tests."""
from __future__ import annotations

import queue
import threading
import time
from collections.abc import Iterable
from typing import Any, Protocol

from .config import SAMPLE_RATE, AudioSettings
from .lazy import require

BLOCK_SAMPLES = 1280  # 80 ms @ 16 kHz: the frame size openWakeWord expects
BLOCK_BYTES = BLOCK_SAMPLES * 2


class MicStream(Protocol):
    def __enter__(self) -> "MicStream": ...
    def __exit__(self, *exc: Any) -> None: ...
    def read(self, timeout: float = 1.0) -> bytes | None: ...


class Speaker(Protocol):
    def play(self, pcm: bytes, sample_rate: int, stop: threading.Event) -> bool: ...


class SoundDeviceMic:
    def __init__(self, device: str | int | None = None):
        self._sd = require("sounddevice", "audio")
        self._device = device
        self._q: queue.Queue[bytes] = queue.Queue(maxsize=256)
        self._stream: Any = None

    def _callback(self, indata: Any, frames: int, time_info: Any, status: Any) -> None:
        try:
            self._q.put_nowait(bytes(indata))
        except queue.Full:  # consumer is too slow: drop the oldest audio
            try:
                self._q.get_nowait()
            except queue.Empty:
                pass

    def __enter__(self) -> "SoundDeviceMic":
        self._stream = self._sd.RawInputStream(samplerate=SAMPLE_RATE, channels=1, dtype="int16",
                                               blocksize=BLOCK_SAMPLES, device=self._device, callback=self._callback)
        self._stream.start()
        return self

    def __exit__(self, *exc: Any) -> None:
        if self._stream is not None:
            self._stream.stop()
            self._stream.close()
            self._stream = None

    def read(self, timeout: float = 1.0) -> bytes | None:
        try:
            return self._q.get(timeout=timeout)
        except queue.Empty:
            return None


class SoundDeviceSpeaker:
    def __init__(self, device: str | int | None = None):
        self._device = device

    def play(self, pcm: bytes, sample_rate: int, stop: threading.Event) -> bool:
        sd = require("sounddevice", "audio")
        chunk = sample_rate // 10 * 2  # 100 ms of int16 mono
        with sd.RawOutputStream(samplerate=sample_rate, channels=1, dtype="int16", device=self._device) as out:
            for i in range(0, len(pcm), chunk):
                if stop.is_set():
                    return False
                out.write(pcm[i:i + chunk])
        return True

    def play_stream(self, chunks: Iterable[bytes], sample_rate: int, stop: threading.Event) -> bool:
        """Play PCM chunks as they arrive through one open output stream (no gaps between sentences)."""
        sd = require("sounddevice", "audio")
        step = sample_rate // 10 * 2
        with sd.RawOutputStream(samplerate=sample_rate, channels=1, dtype="int16", device=self._device) as out:
            for pcm in chunks:
                for i in range(0, len(pcm), step):
                    if stop.is_set():
                        return False
                    out.write(pcm[i:i + step])
        return not stop.is_set()


class NullMic:
    """Silent microphone delivering real-time paced blocks."""

    def __enter__(self) -> "NullMic":
        return self

    def __exit__(self, *exc: Any) -> None:
        pass

    def read(self, timeout: float = 1.0) -> bytes | None:
        time.sleep(BLOCK_SAMPLES / SAMPLE_RATE)
        return bytes(BLOCK_BYTES)


class NullSpeaker:
    def play(self, pcm: bytes, sample_rate: int, stop: threading.Event) -> bool:
        return not stop.wait(len(pcm) / 2 / sample_rate)

    def play_stream(self, chunks: Iterable[bytes], sample_rate: int, stop: threading.Event) -> bool:
        for pcm in chunks:
            if stop.wait(len(pcm) / 2 / sample_rate):
                return False
        return True


def build_audio(cfg: AudioSettings) -> tuple[type[MicStream] | Any, Speaker]:
    """Returns (mic factory, speaker)."""
    if cfg.backend == "null":
        return NullMic, NullSpeaker()
    if cfg.backend == "sounddevice":
        return (lambda: SoundDeviceMic(cfg.input_device or None)), SoundDeviceSpeaker(cfg.output_device or None)
    raise ValueError(f"Unknown audio.backend: {cfg.backend}")
