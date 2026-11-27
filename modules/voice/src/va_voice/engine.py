"""Voice engine: wake -> VAD-segmented utterance -> STT, and TTS playback. Blocking API (run in a thread)."""
from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from typing import Any

from .audio import BLOCK_BYTES, build_audio
from .config import SAMPLE_RATE, VoiceConfig
from .lazy import LazyComponent
from .segmenter import SegState, UtteranceSegmenter
from .stt import SpeechToText
from .tts import TextToSpeech, write_wav
from .vad import Vad, build_vad
from .wake import WakeWordDetector

log = logging.getLogger("va_voice.engine")
VAD_FRAME_MS = 20
VAD_FRAME_BYTES = SAMPLE_RATE * VAD_FRAME_MS // 1000 * 2
Emit = Callable[[str, dict[str, Any]], None]


class Busy(RuntimeError):
    pass


class VoiceEngine:
    def __init__(self, cfg: VoiceConfig):
        self.cfg = cfg
        self.wake = WakeWordDetector(cfg)
        self.stt = SpeechToText(cfg)
        self.tts = TextToSpeech(cfg)
        self._vad: Vad | None = None
        self._mic_factory, self._speaker = build_audio(cfg.audio)
        self._listen_lock = threading.Lock()
        self._speak_lock = threading.Lock()
        self._cancel_listen = threading.Event()
        self._stop_speaking = threading.Event()
        self.activity = "idle"
        self._reaper = threading.Thread(target=self._reap_idle, daemon=True)
        self._reaper.start()

    # --- components ---
    @property
    def components(self) -> dict[str, LazyComponent]:
        return {"wake": self.wake, "stt": self.stt, "tts": self.tts}

    def vad(self) -> Vad:
        if self._vad is None:
            self._vad = build_vad(self.cfg.vad)
        return self._vad

    def preload(self, names: list[str]) -> dict[str, Any]:
        for n in names:
            self.vad() if n == "vad" else self.components[n].get()
        return self.status()

    def unload(self, names: list[str]) -> dict[str, Any]:
        for n in names:
            if n == "vad":
                self._vad = None
            else:
                self.components[n].unload()
        return self.status()

    def _reap_idle(self) -> None:
        while True:
            time.sleep(15)
            for c in self.components.values():
                if c.unload_if_idle():
                    log.info("unloaded idle %s model", c.name)

    def status(self) -> dict[str, Any]:
        return {
            "activity": self.activity,
            "loaded": {**{n: c.loaded for n, c in self.components.items()}, "vad": self._vad is not None},
            "audio_backend": self.cfg.audio.backend,
            "wake_models": self.cfg.wake.models,
            "stt_model": self.cfg.stt.model,
            "tts_model": self.cfg.tts.model,
            "models_dir": str(self.cfg.models_dir),
        }

    # --- listening ---
    def cancel_listen(self) -> bool:
        running = self._listen_lock.locked()
        self._cancel_listen.set()
        return running

    def listen(self, wait_for_wake: bool = True, wake_timeout_s: float | None = None,
               max_utterance_s: float = 15.0, emit: Emit | None = None) -> dict[str, Any]:
        emit = emit or (lambda e, d: None)
        if not self._listen_lock.acquire(blocking=False):
            raise Busy("listen() is already running")
        self._cancel_listen.clear()
        try:
            vad = self.vad()  # fail fast on missing deps before opening the mic
            if wait_for_wake:
                self.wake.get()
            with self._mic_factory() as mic:
                wake_word = None
                if wait_for_wake:
                    self.activity = "waiting_wake"
                    hit = self._wait_wake(mic, wake_timeout_s)
                    if hit is None:
                        return {"status": "cancelled" if self._cancel_listen.is_set() else "timeout",
                                "wake_word": None, "text": "", "language": None, "duration_s": 0.0}
                    wake_word = hit[0]
                    emit("voice.wake_detected", {"wake_word": hit[0], "score": round(hit[1], 3)})
                self.activity = "listening"
                seg = self._record(mic, vad, max_utterance_s, emit)
            if self._cancel_listen.is_set():
                return {"status": "cancelled", "wake_word": wake_word, "text": "", "language": None, "duration_s": 0.0}
            if seg.state is SegState.NO_SPEECH or not seg.audio():
                return {"status": "no_speech", "wake_word": wake_word, "text": "", "language": None, "duration_s": 0.0}
            emit("voice.speech_ended", {"duration_s": seg.duration_s})
            self.activity = "transcribing"
            result = self.stt.transcribe(seg.audio())
            status = "ok" if result["text"] else "no_speech"
            return {"status": status, "wake_word": wake_word, **result}
        finally:
            self.activity = "idle"
            self.wake.reset()
            self._listen_lock.release()

    def _wait_wake(self, mic: Any, timeout_s: float | None) -> tuple[str, float] | None:
        deadline = time.monotonic() + timeout_s if timeout_s else None
        self.wake.reset()
        while not self._cancel_listen.is_set():
            if deadline and time.monotonic() > deadline:
                return None
            block = mic.read(timeout=0.5)
            if block and (hit := self.wake.process(block)):
                return hit
        return None

    def _record(self, mic: Any, vad: Vad, max_utterance_s: float, emit: Emit) -> UtteranceSegmenter:
        v = self.cfg.vad
        seg = UtteranceSegmenter(VAD_FRAME_MS, v.silence_ms, v.min_speech_ms, v.pre_roll_ms,
                                 v.no_speech_timeout_s, max_utterance_s)
        while not seg.finished and not self._cancel_listen.is_set():
            block = mic.read(timeout=0.5)
            if not block:
                continue
            for i in range(0, BLOCK_BYTES, VAD_FRAME_BYTES):
                frame = block[i:i + VAD_FRAME_BYTES]
                before = seg.state
                seg.feed(frame, vad.is_speech(frame))
                if before is SegState.WAITING and seg.state is SegState.SPEECH:
                    emit("voice.speech_started", {})
                if seg.finished:
                    break
        return seg

    # --- speaking ---
    def stop_speaking(self) -> bool:
        running = self._speak_lock.locked()
        self._stop_speaking.set()
        return running

    def speak(self, text: str, emit: Emit | None = None) -> dict[str, Any]:
        emit = emit or (lambda e, d: None)
        with self._speak_lock:
            self._stop_speaking.clear()
            self.activity = "synthesizing"
            try:
                pcm, rate = self.tts.synthesize(text)
                self.activity = "speaking"
                emit("voice.speaking_started", {})
                finished = self._speaker.play(pcm, rate, self._stop_speaking)
                status = "done" if finished else "stopped"
                emit("voice.speaking_ended", {"status": status})
                return {"status": status, "duration_s": round(len(pcm) / 2 / rate, 2)}
            finally:
                self.activity = "idle"

    def synthesize_to_file(self, text: str, path: str) -> dict[str, Any]:
        pcm, rate = self.tts.synthesize(text)
        write_wav(path, pcm, rate)
        return {"path": path, "duration_s": round(len(pcm) / 2 / rate, 2)}
