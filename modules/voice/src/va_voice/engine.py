"""Voice engine: wake -> VAD-segmented utterance -> STT, and TTS playback. Blocking API (run in a thread)."""
from __future__ import annotations

import logging
import threading
import time
import uuid
from collections import OrderedDict
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from .audio import BLOCK_BYTES, build_audio
from .config import SAMPLE_RATE, VoiceConfig
from .lazy import LazyComponent
from .segmenter import SegState, UtteranceSegmenter
from .stt import SpeechToText
from .tts import TextToSpeech, play_pipelined, write_wav
from .vad import Vad, build_vad
from .wake import WakeWordDetector

log = logging.getLogger("va_voice.engine")
VAD_FRAME_MS = 20
VAD_FRAME_BYTES = SAMPLE_RATE * VAD_FRAME_MS // 1000 * 2
Emit = Callable[[str, dict[str, Any]], None]
KEEP_UTTERANCES = 4  # last recorded utterances kept in RAM for transcribe(utterance_id)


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
        self._utterances: OrderedDict[str, bytes] = OrderedDict()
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


    @staticmethod
    def tts_fallback_event(fb: Any) -> dict[str, Any]:
        """Payload of notifications/voice/tts_fallback (shared/contracts/voice.json)."""
        return {"from": "xtts", "to": "piper", "reason": fb.code, "message": fb.message}

    def _bind_tts_fallback(self, emit: Emit) -> tuple[Any, Any]:
        """Queue fallback notices and flush them on this thread (MCP notifications are not safe from the player)."""
        bucket: list[Any] = []
        tts: Any = self.tts
        if hasattr(tts, "on_fallback"):
            tts.on_fallback = bucket.append

        def flush() -> None:
            while bucket:
                fb = bucket.pop(0)
                log.warning("TTS fell back to Piper (%s): %s", fb.code, fb.message)
                emit("voice/tts_fallback", self.tts_fallback_event(fb))

        def unbind() -> None:
            if hasattr(tts, "on_fallback"):
                tts.on_fallback = None

        return flush, unbind

    def preload(self, names: list[str], emit: Emit | None = None) -> dict[str, Any]:
        emit = emit or (lambda e, d: None)
        flush, unbind = self._bind_tts_fallback(emit)
        try:
            for n in names:
                self.vad() if n == "vad" else self.components[n].get()
            flush()
            return self.status()
        finally:
            unbind()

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
            "wake_engine": self.cfg.wake.engine,
            "wake_models": self.cfg.wake.labels,
            "stt_model": self.cfg.stt.model,
            "stt": self.stt.info() if hasattr(self.stt, "info") else None,
            "tts_model": self.cfg.tts.model,
            "models_dir": str(self.cfg.models_dir),
            "tts": self.tts.info() if hasattr(self.tts, "info") else None,
        }

    # --- listening ---
    def cancel_listen(self) -> bool:
        running = self._listen_lock.locked()
        self._cancel_listen.set()
        return running

    def listen(self, wait_for_wake: bool = True, wake_timeout_s: float | None = None,
               max_utterance_s: float = 15.0, emit: Emit | None = None, language: str | None = None) -> dict[str, Any]:
        emit = emit or (lambda e, d: None)
        uid = uuid.uuid4().hex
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
                        return {"utterance_id": uid, "status": "cancelled" if self._cancel_listen.is_set() else "timeout",
                                "wake_word": None, "text": "", "language": None, "duration_s": 0.0}
                    wake_word = hit[0]
                    emit("voice/wake", {"ts": datetime.now(UTC).isoformat(), "phrase": hit[0],
                                        "score": round(hit[1], 3)})
                self.activity = "listening"
                seg = self._record(mic, vad, max_utterance_s, emit, uid)
            if self._cancel_listen.is_set():
                return {"utterance_id": uid, "status": "cancelled", "wake_word": wake_word, "text": "", "language": None,
                        "duration_s": 0.0}
            if seg.state is SegState.NO_SPEECH or not seg.audio():
                return {"utterance_id": uid, "status": "no_speech", "wake_word": wake_word, "text": "", "language": None,
                        "duration_s": 0.0}
            emit("voice/vad", {"state": "silence", "utterance_id": uid, "duration_s": seg.duration_s})
            audio = seg.audio()
            self._utterances[uid] = audio
            while len(self._utterances) > KEEP_UTTERANCES:
                self._utterances.popitem(last=False)
            self.activity = "transcribing"
            result = self.stt.transcribe(audio, language)
            status = "ok" if result["text"] else "no_speech"
            emit("voice/final_transcript", {"utterance_id": uid, "text": result["text"],
                                            "language": result.get("language"), "confidence": None})
            return {"utterance_id": uid, "status": status, "wake_word": wake_word, **result}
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

    def transcribe_utterance(self, utterance_id: str, language: str | None = None) -> dict[str, Any]:
        """Re-run STT on a recorded utterance kept in RAM (raw PCM never crosses MCP)."""
        audio = self._utterances.get(utterance_id)
        if audio is None:  # recorded by the voice-wake process after «Артём» (hand-off file, see utterances.py)
            from .utterances import load_utterance
            audio = load_utterance(utterance_id)
        if audio is None:
            raise KeyError(f"Unknown or expired utterance_id: {utterance_id}")
        return {"utterance_id": utterance_id, **self.stt.transcribe(audio, language)}

    def _record(self, mic: Any, vad: Vad, max_utterance_s: float, emit: Emit, uid: str = "") -> UtteranceSegmenter:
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
                    emit("voice/vad", {"state": "speech", "utterance_id": uid})
                if seg.finished:
                    break
        return seg

    # --- speaking ---
    def stop_speaking(self) -> bool:
        running = self._speak_lock.locked()
        self._stop_speaking.set()
        return running

    def speak(self, text: str, emit: Emit | None = None, speed: float | None = None) -> dict[str, Any]:
        """Sentence-streamed TTS: the first sentence plays while the next ones are synthesized."""
        emit = emit or (lambda e, d: None)
        uid = uuid.uuid4().hex
        with self._speak_lock:
            self._stop_speaking.clear()
            self.activity = "synthesizing"
            flush, unbind = self._bind_tts_fallback(emit)

            def started() -> None:
                self.activity = "speaking"
                flush()
                emit("voice/tts_audio_start", {"utterance_id": uid})

            try:
                tts: Any = self.tts
                if hasattr(tts, "stream"):
                    tts.get()  # load (or fall back) here so a fallback event goes out before audio
                    flush()
                    chunks = tts.stream(text, self._stop_speaking, speed)
                else:  # any object with synthesize(text) -> (pcm, rate)
                    chunks = iter([tts.synthesize(text)])
                status, seconds = play_pipelined(chunks, self._speaker, self._stop_speaking, on_start=started)
                flush()
                emit("voice/tts_audio_end", {"utterance_id": uid, "status": status})
                return {"utterance_id": uid, "status": status, "duration_s": seconds}
            finally:
                unbind()
                self.activity = "idle"

    def voices(self) -> list[dict[str, Any]]:
        """Local Piper voices: *.onnx with a matching .onnx.json in the models dir."""
        current = self.cfg.resolve_model(self.cfg.tts.model)
        found = sorted(p for p in self.cfg.models_dir.glob("**/*.onnx") if p.with_name(p.name + ".json").exists()) \
            if self.cfg.models_dir.exists() else []
        info = self.tts.info() if hasattr(self.tts, "info") else {}
        xtts_active = info.get("engine_active") == "xtts"
        voices = [{"id": p.stem, "path": str(p), "current": p == current and not xtts_active} for p in found]
        if self.cfg.tts.engine != "piper" and info.get("reference_set"):  # zero-shot clone from VA_VOICE_REF
            from .refaudio import reference_spec
            voices.insert(0, {"id": "xtts-clone", "path": reference_spec(self.cfg.tts.xtts.reference),
                              "current": xtts_active})
        return voices

    def synthesize_to_file(self, text: str, path: str, emit: Emit | None = None) -> dict[str, Any]:
        emit = emit or (lambda e, d: None)
        flush, unbind = self._bind_tts_fallback(emit)
        try:
            pcm, rate = self.tts.synthesize(text)
            flush()
            write_wav(path, pcm, rate)
            return {"path": path, "duration_s": round(len(pcm) / 2 / rate, 2)}
        finally:
            unbind()
