"""Utterance segmentation from per-frame VAD decisions (pure logic, no audio deps)."""
from __future__ import annotations

from collections import deque
from enum import Enum


class SegState(Enum):
    WAITING = "waiting"      # no speech yet
    SPEECH = "speech"        # inside an utterance
    DONE = "done"            # utterance finished by trailing silence
    MAX_LENGTH = "max_length"
    NO_SPEECH = "no_speech"  # nothing said before the timeout


class UtteranceSegmenter:
    def __init__(self, frame_ms: int = 20, silence_ms: int = 800, min_speech_ms: int = 250,
                 pre_roll_ms: int = 300, no_speech_timeout_s: float = 6.0, max_utterance_s: float = 15.0):
        self.frame_ms = frame_ms
        self._silence_frames = max(1, silence_ms // frame_ms)
        self._min_speech_frames = max(1, min_speech_ms // frame_ms)
        self._no_speech_frames = int(no_speech_timeout_s * 1000 // frame_ms)
        self._max_frames = int(max_utterance_s * 1000 // frame_ms)
        self._pre_roll: deque[bytes] = deque(maxlen=max(1, pre_roll_ms // frame_ms))
        self._frames: list[bytes] = []
        self._waited = 0
        self._speech = 0
        self._trailing_silence = 0
        self.state = SegState.WAITING

    @property
    def finished(self) -> bool:
        return self.state in (SegState.DONE, SegState.MAX_LENGTH, SegState.NO_SPEECH)

    @property
    def duration_s(self) -> float:
        return len(self._frames) * self.frame_ms / 1000

    def audio(self) -> bytes:
        return b"".join(self._frames)

    def feed(self, frame: bytes, is_speech: bool) -> SegState:
        if self.finished:
            return self.state
        if self.state is SegState.WAITING:
            self._waited += 1
            if is_speech:
                self.state = SegState.SPEECH
                self._frames = [*self._pre_roll, frame]
                self._speech, self._trailing_silence = 1, 0
            else:
                self._pre_roll.append(frame)
                if self._no_speech_frames and self._waited >= self._no_speech_frames:
                    self.state = SegState.NO_SPEECH
            return self.state

        self._frames.append(frame)
        if is_speech:
            self._speech += 1
            self._trailing_silence = 0
        else:
            self._trailing_silence += 1
        if self._max_frames and len(self._frames) >= self._max_frames:
            self.state = SegState.MAX_LENGTH
        elif self._trailing_silence >= self._silence_frames:
            if self._speech >= self._min_speech_frames:
                self.state = SegState.DONE
            else:  # short noise blip: drop it and keep waiting
                self.state = SegState.WAITING
                self._pre_roll.clear()
                self._frames = []
        return self.state
