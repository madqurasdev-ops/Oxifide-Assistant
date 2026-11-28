import sys
import types
from pathlib import Path

import pytest

from va_voice import stt as stt_mod
from va_voice.config import SttSettings, VoiceConfig, load_config, validate_whisper_model
from va_voice.stt import SpeechToText, resolve_device

EXAMPLE = Path(__file__).resolve().parents[1] / "voice.example.toml"


def test_whisper_default_is_base_auto_device():
    s = SttSettings()
    assert (s.model, s.device, s.compute_type) == ("base", "auto", "auto")


def test_whisper_choice_validation():
    for name in ("tiny", "base", "small", "Small"):
        assert SttSettings(model=name).model == name.lower()
    assert validate_whisper_model("C:\\models\\whisper-base") == "C:\\models\\whisper-base"
    for bad in ("medium", "large-v3", ""):
        with pytest.raises(ValueError, match="tiny"):
            SttSettings(model=bad)
    with pytest.raises(ValueError, match="device"):
        SttSettings(device="tpu")


def test_example_and_env_override(monkeypatch):
    monkeypatch.delenv("VA_STT_MODEL", raising=False)
    monkeypatch.delenv("VA_STT_DEVICE", raising=False)
    assert load_config(EXAMPLE).stt.model == "base"
    monkeypatch.setenv("VA_STT_MODEL", "small")
    monkeypatch.setenv("VA_STT_DEVICE", "cpu")
    cfg = load_config(EXAMPLE)
    assert (cfg.stt.model, cfg.stt.device) == ("small", "cpu")
    monkeypatch.setenv("VA_STT_MODEL", "huge")
    with pytest.raises(ValueError):
        load_config(EXAMPLE)


def test_resolve_device():
    assert resolve_device("auto", "auto", has_cuda=True) == ("cuda", "float16")
    assert resolve_device("auto", "auto", has_cuda=False) == ("cpu", "int8")
    assert resolve_device("cpu", "auto", has_cuda=True) == ("cpu", "int8")
    assert resolve_device("cuda", "int8_float16", has_cuda=True) == ("cuda", "int8_float16")


class _Seg:
    text = " привет "


class _Info:
    language, duration = "ru", 1.0


def _fake_whisper(monkeypatch, fail_load_on_cuda=False, fail_run_on_cuda=False):
    calls = []

    class WhisperModel:
        def __init__(self, ref, device, compute_type, download_root):
            calls.append((device, compute_type))
            if device == "cuda" and fail_load_on_cuda:
                raise RuntimeError("CUDA failed with error no CUDA-capable device is detected")
            self.device = device

        def transcribe(self, src, language=None, beam_size=1):
            if self.device == "cuda" and fail_run_on_cuda:
                raise RuntimeError("Library cublas64_12.dll is not found or cannot be loaded")
            return iter([_Seg()]), _Info()

    monkeypatch.setitem(sys.modules, "faster_whisper", types.SimpleNamespace(WhisperModel=WhisperModel))
    monkeypatch.setattr(stt_mod, "cuda_available", lambda: True)
    return calls


def test_cuda_load_failure_falls_back_to_cpu(monkeypatch, tmp_path):
    calls = _fake_whisper(monkeypatch, fail_load_on_cuda=True)
    s = SpeechToText(VoiceConfig(models_dir=tmp_path))
    assert s.transcribe("utt.wav")["text"] == "привет"
    assert calls == [("cuda", "float16"), ("cpu", "int8")]
    assert s.info()["device"] == "cpu"


def test_cuda_inference_failure_reloads_on_cpu(monkeypatch, tmp_path):
    calls = _fake_whisper(monkeypatch, fail_run_on_cuda=True)
    s = SpeechToText(VoiceConfig(models_dir=tmp_path))
    assert s.transcribe("utt.wav")["text"] == "привет"
    assert calls == [("cuda", "float16"), ("cpu", "int8")]
    assert s.info() == {"model": "base", "device": "cpu", "compute_type": "int8"}


def _guarded_whisper(monkeypatch):
    """First pass (with Whisper's no-speech guards) comes back empty; the pass with the guards off hears the phrase."""
    calls = []

    class WhisperModel:
        def __init__(self, ref, device, compute_type, download_root):
            pass

        def transcribe(self, src, language=None, beam_size=1, **kw):
            calls.append(kw)
            return iter([_Seg()] if kw.get("no_speech_threshold", 0.6) is None else []), _Info()

    monkeypatch.setitem(sys.modules, "faster_whisper", types.SimpleNamespace(WhisperModel=WhisperModel))
    monkeypatch.setattr(stt_mod, "cuda_available", lambda: False)
    return calls


def test_empty_result_of_a_vad_confirmed_utterance_is_retried_without_the_guards(monkeypatch, tmp_path):
    calls = _guarded_whisper(monkeypatch)
    s = SpeechToText(VoiceConfig(models_dir=tmp_path))
    assert s._run("utt", "ru", speech_confirmed=True)["text"] == "привет"
    assert calls == [{}, {"temperature": 0.0, "no_speech_threshold": None, "log_prob_threshold": None}]


def test_files_and_silence_are_never_retried(monkeypatch, tmp_path):
    calls = _guarded_whisper(monkeypatch)
    s = SpeechToText(VoiceConfig(models_dir=tmp_path))
    assert s.transcribe("silence.wav")["text"] == ""  # a path: no VAD confirmation -> no hallucination risk
    assert calls == [{}]
