import io
import json
import math
import os
import struct
import subprocess
import sys
import time
from pathlib import Path

import pytest

from va_voice.audio import BLOCK_BYTES
from va_voice.config import VadSettings, VoiceConfig, WakeSettings, load_config
from va_voice.lazy import MissingDependency
from va_voice.wake_engines import Hit, VoskSpotter, WakeModelMissing, read_words, BUILTIN_GARBAGE
from va_voice.wake_server import StdioMcpServer, WakeService, apply_env

EXAMPLE = Path(__file__).resolve().parents[1] / "voice.example.toml"
SILENCE = bytes(BLOCK_BYTES)
LOUD = struct.pack(f"<{BLOCK_BYTES // 2}h", *[int(8000 * math.sin(i / 3)) for i in range(BLOCK_BYTES // 2)])


def test_default_wake_is_vosk_artem(monkeypatch):
    w = WakeSettings()
    assert (w.engine, w.keywords, w.threshold) == ("vosk", ["артём"], 0.9)
    assert w.enabled_on_start and w.vosk_model == "vosk-model-small-ru-0.22"
    assert "hey_jarvis" not in w.models
    monkeypatch.delenv("VA_WAKE_ENGINE", raising=False)
    cfg = load_config(EXAMPLE)
    assert cfg.wake.engine == "vosk" and cfg.wake.keywords == ["артём"]


def test_engine_validation_and_env(monkeypatch):
    with pytest.raises(ValueError, match="wake.engine"):
        WakeSettings(engine="porcupine")
    assert WakeSettings(engine="sherpa").threshold == 0.25
    monkeypatch.setenv("VA_WAKE_ENGINE", "sherpa")
    monkeypatch.setenv("VA_WAKE_MODEL", "kws/artem-v2")
    cfg = apply_env(VoiceConfig())
    assert (cfg.wake.engine, cfg.wake.sherpa_model, cfg.wake.threshold) == ("sherpa", "kws/artem-v2", 0.25)


def test_missing_vosk_model_gives_download_hint(tmp_path):
    with pytest.raises(WakeModelMissing, match="download_wake_model.py vosk"):
        VoskSpotter(VoiceConfig(models_dir=tmp_path))


def test_missing_vosk_package_gives_install_hint(tmp_path, monkeypatch):
    (tmp_path / "vosk-model-small-ru-0.22" / "am").mkdir(parents=True)
    (tmp_path / "vosk-model-small-ru-0.22" / "am" / "final.mdl").write_bytes(b"")
    monkeypatch.setitem(sys.modules, "vosk", None)
    with pytest.raises(MissingDependency, match=r"va-voice\[wake\]"):
        VoskSpotter(VoiceConfig(models_dir=tmp_path))


def test_builtin_garbage_words():
    words = read_words(BUILTIN_GARBAGE)
    assert len(words) > 100 and "артём" not in words and "артемида" in words


class FakeSpotter:
    def __init__(self, fire_at=3, tail=b""):
        self.n, self.fire_at, self.tail, self.resets = 0, fire_at, tail, 0

    def process(self, block):
        self.n += 1
        return Hit("артём", 0.97, self.tail) if self.n == self.fire_at else None

    def reset(self):
        self.n = 0
        self.resets += 1


class ScriptMic:
    """Silence, then (after the wake) `speech_blocks` of tone, then silence."""

    def __init__(self, speech_from=5, speech_blocks=6):
        self.i, self.a, self.b = 0, speech_from, speech_from + speech_blocks

    def __enter__(self):
        return self

    def __exit__(self, *e):
        pass

    def read(self, timeout=1.0):
        self.i += 1
        time.sleep(0.001)
        return LOUD if self.a <= self.i < self.b else SILENCE


def make_service(events, speech_blocks=6, followup_timeout_s=1.0, tail=b""):
    cfg = VoiceConfig(vad=VadSettings(backend="energy", silence_ms=200, min_speech_ms=100),
                      wake=WakeSettings(followup_timeout_s=followup_timeout_s))
    spot = FakeSpotter(tail=tail)
    svc = WakeService(cfg, lambda e, d: events.append((e, d)), mic=lambda: ScriptMic(speech_blocks=speech_blocks),
                      spotter_factory=lambda c: spot)
    return svc, spot


def wait_for(cond, timeout=5.0):
    t = time.monotonic()
    while time.monotonic() - t < timeout:
        if cond():
            return True
        time.sleep(0.01)
    return False


def test_wake_then_followup_utterance_then_pause_and_rearm(tmp_path):
    events = []
    svc, spot = make_service(events)
    svc.out_dir = tmp_path
    svc.set_enabled(True)
    assert wait_for(lambda: any(e == "voice/utterance" for e, _ in events))
    (e1, wake), (e2, utt) = events[:2]
    assert e1 == "voice/wake" and wake["phrase"] == "артём" and wake["score"] == 0.97
    assert e2 == "voice/utterance" and utt["status"] == "ok" and utt["utterance_id"] == wake["utterance_id"]
    assert Path(utt["path"]).exists() and utt["duration_s"] > 0.3
    assert wait_for(lambda: svc.status()["state"] == "paused")
    assert svc.status()["listening"] is False and svc.status()["detections"] == 1
    svc.set_enabled(True)  # host re-arms after the turn
    assert wait_for(lambda: sum(e == "voice/wake" for e, _ in events) == 2)
    svc.shutdown()


def test_same_breath_tail_is_used(tmp_path):
    events = []
    svc, _ = make_service(events, speech_blocks=0, tail=LOUD * 6 + SILENCE * 4)
    svc.out_dir = tmp_path
    svc.set_enabled(True)
    assert wait_for(lambda: any(e == "voice/utterance" for e, _ in events))
    assert events[1][1]["status"] == "ok"
    svc.shutdown()


def test_no_followup_speech(tmp_path):
    events = []
    svc, _ = make_service(events, speech_blocks=0, followup_timeout_s=0.3)
    svc.set_enabled(True)
    assert wait_for(lambda: any(e == "voice/utterance" for e, _ in events))
    assert events[1][1] == {"utterance_id": events[0][1]["utterance_id"], "status": "no_speech", "path": None,
                            "duration_s": 0.0}
    svc.shutdown()


def test_enable_error_is_reported(tmp_path):
    events = []
    svc = WakeService(VoiceConfig(models_dir=tmp_path), lambda e, d: events.append((e, d)), mic=ScriptMic)
    with pytest.raises(WakeModelMissing):
        svc.set_enabled(True)
    assert svc.status()["state"] == "error" and "download_wake_model" in svc.status()["error"]
    assert events[0][0] == "voice/error"


def test_stdio_protocol_roundtrip():
    events = []
    svc, _ = make_service(events)
    reqs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "wake.status", "arguments": {}}},
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "nope", "arguments": {}}},
        {"jsonrpc": "2.0", "id": 5, "method": "tools/call",
         "params": {"name": "wake.set_phrase", "arguments": {"phrase": "Артём, Тёма"}}},
    ]
    out = io.StringIO()
    server = StdioMcpServer(io.StringIO("\n".join(json.dumps(r, ensure_ascii=False) for r in reqs) + "\n"), out)
    server.serve(svc)
    replies = {m["id"]: m for m in map(json.loads, out.getvalue().splitlines()) if "id" in m}
    assert replies[1]["result"]["serverInfo"]["name"] == "va-voice-wake"
    assert [t["name"] for t in replies[2]["result"]["tools"]] == ["health", "wake.set_enabled", "wake.set_phrase",
                                                                    "wake.status"]
    st = replies[3]["result"]["structuredContent"]
    assert st["engine"] == "vosk" and st["phrase"] == "артём" and st["listening"] is False
    assert replies[4]["result"]["isError"] is True
    assert replies[5]["result"]["structuredContent"] == {"phrase": "артём, тёма", "supported": True}


def test_process_is_light_and_speaks_mcp(tmp_path):
    """Real subprocess: no mcp/pydantic/numpy imported; missing model is reported via wake.status, not a crash."""
    env = {**os.environ, "VA_MODELS_DIR": str(tmp_path), "VOICE_AUDIO_BACKEND": "null"}
    p = subprocess.Popen([sys.executable, "-c", "import sys, runpy; runpy.run_module('va_voice.wake_server', "
                          "run_name='__main__')"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.DEVNULL, env=env, text=True, encoding="utf-8")
    try:
        p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}) + "\n")
        p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                                  "params": {"name": "wake.status", "arguments": {}}}) + "\n")
        p.stdin.flush()
        msgs = []
        while not any(m.get("id") == 2 for m in msgs):
            msgs.append(json.loads(p.stdout.readline()))
        assert any(m.get("method") == "notifications/message" and "voice/error" in m["params"]["data"] for m in msgs)
        status = next(m for m in msgs if m.get("id") == 2)["result"]["structuredContent"]
        assert status["state"] == "error" and "WakeModelMissing" in status["error"]
    finally:
        p.stdin.close()
        p.wait(timeout=10)
    code = ("import sys, va_voice.wake_server; "
            "print(sorted(m for m in ('mcp', 'pydantic', 'numpy', 'torch') if m in sys.modules))")
    assert subprocess.check_output([sys.executable, "-c", code], text=True).strip() == "[]"
