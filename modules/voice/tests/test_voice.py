import math
import struct
import threading
import time

import pytest

from va_voice.audio import BLOCK_SAMPLES
from va_voice.config import AudioSettings, VadSettings, VoiceConfig, WakeSettings
from va_voice.engine import VoiceEngine
from va_voice.lazy import LazyComponent, MissingDependency, require
from va_voice.segmenter import SegState, UtteranceSegmenter
from va_voice.vad import EnergyVad

SILENCE = bytes(640)
LOUD = struct.pack("<320h", *[int(8000 * math.sin(i / 3)) for i in range(320)])


def test_segmenter_detects_utterance_with_preroll():
    seg = UtteranceSegmenter(frame_ms=20, silence_ms=100, min_speech_ms=60, pre_roll_ms=40)
    for _ in range(5):
        seg.feed(SILENCE, False)
    for _ in range(10):
        assert seg.feed(LOUD, True) is SegState.SPEECH
    for _ in range(5):
        seg.feed(SILENCE, False)
    assert seg.state is SegState.DONE
    assert len(seg.audio()) == (2 + 10 + 5) * 640  # pre-roll + speech + trailing silence


def test_segmenter_ignores_short_blips_and_times_out():
    seg = UtteranceSegmenter(frame_ms=20, silence_ms=60, min_speech_ms=100, no_speech_timeout_s=1)
    seg.feed(LOUD, True)
    for _ in range(3):
        seg.feed(SILENCE, False)
    assert seg.state is SegState.WAITING
    for _ in range(60):
        seg.feed(SILENCE, False)
    assert seg.state is SegState.NO_SPEECH


def test_segmenter_max_length():
    seg = UtteranceSegmenter(frame_ms=20, max_utterance_s=0.2)
    for _ in range(20):
        seg.feed(LOUD, True)
    assert seg.state is SegState.MAX_LENGTH and seg.duration_s == pytest.approx(0.2)


def test_energy_vad():
    vad = EnergyVad(500)
    assert vad.is_speech(LOUD) and not vad.is_speech(SILENCE)


def test_require_gives_install_hint():
    with pytest.raises(MissingDependency, match=r"va-voice\[stt\]"):
        require("definitely_not_a_module_xyz", "stt")


def test_lazy_component_idle_unload():
    class C(LazyComponent):
        def _load(self):
            return object()

    c = C(unload_after_s=0.01)
    with c.use():
        time.sleep(0.02)
        assert not c.unload_if_idle()  # busy
    time.sleep(0.02)
    assert c.unload_if_idle() and not c.loaded


class ToneMic:
    """Silence, then ~0.5 s of 'speech', then silence."""

    def __init__(self):
        self.n = 0

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass

    def read(self, timeout=1.0):
        self.n += 1
        frame = LOUD if 3 <= self.n < 10 else SILENCE
        return frame * (BLOCK_SAMPLES // 320)


class FakeStt:
    def __init__(self):
        self.audio_len = 0

    def transcribe(self, audio, language=None):
        self.audio_len = len(audio)
        return {"text": "привет", "language": "ru", "duration_s": 0.5}


class FakeTts:
    def synthesize(self, text):
        return bytes(16000 * 2), 16000  # 1 s


def make_engine(**vad):
    cfg = VoiceConfig(audio=AudioSettings(backend="null"), wake=WakeSettings(models=[]),
                      vad=VadSettings(backend="energy", silence_ms=200, min_speech_ms=100, **vad))
    return VoiceEngine(cfg)


def test_listen_without_wake_transcribes():
    eng = make_engine()
    eng._mic_factory = ToneMic
    eng.stt = FakeStt()
    events = []
    res = eng.listen(wait_for_wake=False, emit=lambda e, d: events.append((e, d.get("state"))))
    assert res["status"] == "ok" and res["text"] == "привет" and res["utterance_id"]
    assert eng.stt.audio_len > 0
    assert events == [("voice/vad", "speech"), ("voice/vad", "silence"), ("voice/final_transcript", None)]
    # transcribe(utterance_id) re-runs STT on the stored utterance
    assert eng.transcribe_utterance(res["utterance_id"])["text"] == "привет"
    with pytest.raises(KeyError):
        eng.transcribe_utterance("nope")


def test_listen_no_speech_and_cancel():
    eng = make_engine(no_speech_timeout_s=0.3)
    assert eng.listen(wait_for_wake=False)["status"] == "no_speech"
    eng.cfg.vad.no_speech_timeout_s = 30
    threading.Timer(0.2, eng.cancel_listen).start()
    t0 = time.monotonic()
    assert eng.listen(wait_for_wake=False)["status"] == "cancelled"
    assert time.monotonic() - t0 < 2


def test_speak_and_stop():
    eng = make_engine()
    eng.tts = FakeTts()
    events = []
    res = eng.speak("x", emit=lambda e, d: events.append(e))
    assert res["status"] == "done" and res["utterance_id"]
    assert events == ["voice/tts_audio_start", "voice/tts_audio_end"]
    threading.Timer(0.2, eng.stop_speaking).start()
    assert eng.speak("x")["status"] == "stopped"
