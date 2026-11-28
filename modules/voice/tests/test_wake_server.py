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
from va_voice.utterances import load_utterance, save_utterance, utterance_path
from va_voice.wake_engines import BUILTIN_GARBAGE, Hit, VoskSpotter, WakeModelMissing, read_words
from va_voice.wake_server import StdioMcpServer, WakeService, apply_env

EXAMPLE = Path(__file__).resolve().parents[1] / "voice.example.toml"
SILENCE = bytes(BLOCK_BYTES)
LOUD = struct.pack(f"<{BLOCK_BYTES // 2}h", *[int(8000 * math.sin(i / 3)) for i in range(BLOCK_BYTES // 2)])


def test_default_wake_is_vosk_artem(monkeypatch):
    w = WakeSettings()
    assert (w.engine, w.keywords, w.threshold) == ("vosk", ["артём"], 0.8)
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


@pytest.fixture(autouse=True)
def utterance_dir(tmp_path, monkeypatch):
    d = tmp_path / "utt"
    monkeypatch.setenv("VA_VOICE_UTTERANCE_DIR", str(d))
    return d


def is_end(e, d):
    return e == "voice/vad" and d.get("state") == "silence"


def test_wake_then_followup_utterance_then_pause_and_rearm(utterance_dir):
    events = []
    svc, spot = make_service(events)
    svc.set_enabled(True)
    assert wait_for(lambda: any(is_end(e, d) for e, d in events))
    (e1, wake), (e2, utt) = events[:2]
    assert e1 == "voice/wake" and wake["phrase"] == "артём" and wake["score"] == 0.97
    assert is_end(e2, utt) and utt["utterance_id"] == wake["utterance_id"] and utt["duration_s"] > 0.3
    assert (utterance_dir / f"{utt['utterance_id']}.wav").exists()
    assert load_utterance(utt["utterance_id"])  # what the heavy process reads in transcribe(utterance_id)
    assert wait_for(lambda: svc.status()["state"] == "paused")
    assert svc.status()["listening"] is False and svc.status()["detections"] == 1
    svc.set_enabled(True)  # host re-arms after the turn
    assert wait_for(lambda: sum(e == "voice/wake" for e, _ in events) == 2)
    svc.shutdown()


def test_same_breath_tail_is_used(tmp_path):
    events = []
    svc, _ = make_service(events, speech_blocks=0, tail=LOUD * 6 + SILENCE * 4)
    svc.set_enabled(True)
    assert wait_for(lambda: any(is_end(e, d) for e, d in events))
    assert events[1][1]["duration_s"] > 0
    svc.shutdown()


def test_no_followup_speech(tmp_path):
    events = []
    svc, _ = make_service(events, speech_blocks=0, followup_timeout_s=0.3)
    svc.set_enabled(True)
    assert wait_for(lambda: any(is_end(e, d) for e, d in events))
    assert events[1][1] == {"state": "silence", "utterance_id": events[0][1]["utterance_id"], "duration_s": 0.0}
    svc.shutdown()


def test_enable_error_is_reported(tmp_path):
    events = []
    svc = WakeService(VoiceConfig(models_dir=tmp_path), lambda e, d: events.append((e, d)), mic=ScriptMic)
    with pytest.raises(WakeModelMissing):
        svc.set_enabled(True)
    assert svc.status()["state"] == "error" and "download_wake_model" in svc.status()["error"]
    assert events == []  # voice/error is "planned" in the contract: reported via wake.status / health instead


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
        status = next(m for m in msgs if m.get("id") == 2)["result"]["structuredContent"]
        assert status["state"] == "error" and "WakeModelMissing" in status["error"]
    finally:
        p.stdin.close()
        p.wait(timeout=10)
    code = ("import sys, va_voice.wake_server; "
            "print(sorted(m for m in ('mcp', 'pydantic', 'numpy', 'torch') if m in sys.modules))")
    assert subprocess.check_output([sys.executable, "-c", code], text=True).strip() == "[]"


CONTRACT = Path(__file__).resolve().parents[3] / "shared" / "contracts" / "voice.json"


@pytest.mark.skipif(not CONTRACT.exists(), reason="shared/contracts not in this checkout")
def test_wake_tools_match_contract_voice_wake_process():
    """va-voice-wake registers exactly the voice.json tools of process "voice-wake" (+ health), same inputs."""
    contract = json.loads(CONTRACT.read_text(encoding="utf-8"))
    want = {n: t for n, t in contract["tools"].items() if t.get("process") == "voice-wake" or n == "health"}
    got = {t["name"]: t["inputSchema"] for t in StdioMcpServer.TOOLS}
    assert set(got) == set(want)
    for name, tool in want.items():
        assert set(got[name].get("properties", {})) == set(tool["input"].get("properties", {})), name
        assert set(got[name].get("required", [])) == set(tool["input"].get("required", [])), name
    events = []
    svc, _ = make_service(events)
    server = StdioMcpServer(io.StringIO(), io.StringIO())
    server.service = svc
    for name, tool in want.items():
        args = {"enabled": False} if name == "wake.set_enabled" else {"phrase": "артём"} if name == "wake.set_phrase" else {}
        out = server.call_tool(name, args)
        props = tool["output"].get("properties") or {"ok": 0, "version": 0, "rss_bytes": 0, "detail": 0}
        assert set(props) <= set(out), (name, out)
    # only implemented events are emitted (static check in scripts/check_contracts.py does the same on sources)
    implemented = {n.removeprefix("notifications/") for n, e in contract["notifications"].items()
                   if isinstance(e, dict) and e.get("status") == "implemented"}
    assert {"voice/wake", "voice/vad"} <= implemented


def test_utterance_handoff_roundtrip(utterance_dir):
    uid = "0123456789abcdef0123456789abcdef"
    save_utterance(uid, b"\x01\x00" * 1600, 16000)
    assert load_utterance(uid) == b"\x01\x00" * 1600
    assert load_utterance("ffffffffffffffff") is None
    with pytest.raises(ValueError):
        utterance_path("../../etc/passwd")


class FakeRec:
    """Stands in for vosk.KaldiRecognizer: partial says 'артём' from block 3 on; FinalResult carries the word conf."""

    def __init__(self, conf: float):
        self.conf, self.blocks, self.finalized = conf, 0, 0

    def AcceptWaveform(self, block: bytes) -> bool:  # noqa: N802
        self.blocks += 1
        return False

    def PartialResult(self) -> str:  # noqa: N802
        return json.dumps({"partial": "артём" if self.blocks >= 3 else ""})

    def FinalResult(self) -> str:  # noqa: N802
        self.finalized += 1
        return json.dumps({"text": "артём", "result": [{"word": "артём", "conf": self.conf, "start": 0.1, "end": 0.2}]})


def vosk_spotter(conf: float, confirm_ms: int):
    from va_voice.wake_engines import VoskSpotter
    sp = VoskSpotter.__new__(VoskSpotter)
    sp.keywords, sp.threshold = {"артём"}, 0.8
    sp.partial_confirm_bytes = confirm_ms * 32
    sp.rec, sp._fed, sp._buf, sp._buf_start, sp._partial_since = FakeRec(conf), 0, bytearray(), 0, None
    return sp


def test_vosk_partial_confirm_fires_before_end_of_utterance():
    sp, block = vosk_spotter(0.95, 160), bytes(2560)  # 80 ms blocks
    hits = [sp.process(block) for _ in range(5)]
    # partial appears at block 3, stays for 160 ms -> decided at block 5, long before any silence endpoint
    assert [i for i, h in enumerate(hits) if h] == [4]
    assert hits[4].phrase == "артём" and hits[4].score == 0.95 and sp.rec.finalized == 1


def test_vosk_partial_confirm_still_applies_word_confidence_and_can_be_off():
    low = vosk_spotter(0.5, 160)
    assert not any(low.process(bytes(2560)) for _ in range(8))  # conf < threshold: no wake
    off = vosk_spotter(0.95, 0)
    assert not any(off.process(bytes(2560)) for _ in range(8)) and off.rec.finalized == 0


# --- regression on real audio (Piper-synthesised acceptance corpus, 16 kHz mono; needs the Vosk model, else skipped) ---
WAVS = Path(__file__).parent / "wavs"


def _vosk_hit(wav_name: str) -> Hit | None:
    pytest.importorskip("vosk")
    import wave
    cfg = load_config()
    try:
        spotter = VoskSpotter(cfg)
    except WakeModelMissing:
        pytest.skip("Vosk model not downloaded (tools/download_wake_model.py vosk)")
    with wave.open(str(WAVS / wav_name)) as f:
        data = f.readframes(f.getnframes()) + bytes(3 * 32000)  # the word, then 3 s of silence
    block = BLOCK_BYTES
    for pos in range(0, len(data), block):
        if hit := spotter.process(data[pos:pos + block].ljust(block, b"\0")):
            return hit
    return None


def test_corpus_bare_artem_ruslan_wakes():
    assert _vosk_hit("wake_artem__ruslan_16k.wav") is not None  # conf was 0.876 < the old 0.9 threshold


@pytest.mark.parametrize("wav", ["false_artel__dmitri_16k.wav", "false_otyom__irina_16k.wav"])
def test_corpus_near_homophones_do_not_wake(wav):
    assert _vosk_hit(wav) is None  # «артель» (dmitri), «отём» (irina): fixed by the filler words + threshold 0.8


@pytest.mark.xfail(strict=True, reason="«артель» by Piper ruslan is «артём» for Vosk (grammar, free LM and alternatives) and for "
                   "sherpa-onnx alike, conf 1.0; separable only by a second model (Whisper hears «Артил»). Remove the mark "
                   "when fixed: strict xfail turns the first XPASS into a failure.")
def test_corpus_artel_ruslan_does_not_wake():
    assert _vosk_hit("false_artel__ruslan_16k.wav") is None
