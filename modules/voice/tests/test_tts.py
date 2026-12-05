"""TTS: engine selection + Piper fallback, latents cache key, sentence streaming, interruption, worker protocol."""
import os
import subprocess
import sys
import textwrap
import threading
import time

import pytest

from va_voice.config import AudioSettings, TtsSettings, VoiceConfig, WakeSettings, XttsSettings, load_config
from va_voice.engine import VoiceEngine
from va_voice.refaudio import collect_reference_files, latents_cache_key, reference_spec, total_warnings
from va_voice.textsplit import split_sentences
from va_voice.tts import TextToSpeech, TtsUnavailable, XttsBackend, play_pipelined, preflight_xtts, resample_pcm16

# ---------- fakes ----------

class FakeBackend:
    def __init__(self, name, rate=24000, fail_on=None, delay=0.0, log=None):
        self.name, self.sample_rate, self.fail_on, self.delay = name, rate, fail_on, delay
        self.log = log if log is not None else []
        self.closed = False

    def synth(self, text, speed, cancel):
        self.log.append((self.name, "start", text, time.monotonic()))
        if self.fail_on and self.fail_on in text:
            raise TtsUnavailable("xtts_failed", "cuda_oom: boom")
        time.sleep(self.delay)
        yield bytes(int(self.sample_rate * 0.1) * 2)  # 100 ms
        self.log.append((self.name, "end", text, time.monotonic()))

    def close(self):
        self.closed = True

    def info(self):
        return {"fake": True}


def cfg_with(tmp_path, engine="auto", **x):
    models = tmp_path / "models"
    (models / "xtts_v2").mkdir(parents=True)
    (models / "xtts_v2" / "model.pth").write_bytes(b"x")
    return VoiceConfig(audio=AudioSettings(backend="null"), wake=WakeSettings(models=[]),
                       tts=TtsSettings(engine=engine, xtts=XttsSettings(**x)), models_dir=models)


def ref_dir(tmp_path):
    d = tmp_path / "refs"
    d.mkdir()
    (d / "a.wav").write_bytes(b"RIFFaaaa")
    (d / "b.flac").write_bytes(b"fLaCbbbb")
    (d / "notes.txt").write_text("x")
    return d


def make_tts(cfg, xtts=None, log=None):
    made = {}

    def xf(c, refs):
        made["refs"] = refs
        if isinstance(xtts, Exception):
            raise xtts
        return xtts or FakeBackend("xtts", log=log)

    def pf(c):
        made["piper"] = FakeBackend("piper", 22050, log=log)
        return made["piper"]

    return TextToSpeech(cfg, xtts_factory=xf, piper_factory=pf), made


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for k in ("VA_VOICE_REF", "VA_TTS_ENGINE"):
        monkeypatch.delenv(k, raising=False)


# ---------- config ----------

def test_config_defaults_male_piper_and_nested_xtts_table(tmp_path, monkeypatch):
    assert TtsSettings().model == "ru_RU-denis-medium.onnx" and TtsSettings().engine == "auto"
    p = tmp_path / "voice.toml"
    p.write_text('[tts]\nengine = "xtts"\n[tts.xtts]\ntemperature = 0.6\nreference = "C:/refs"\n', encoding="utf-8")
    cfg = load_config(p)
    assert cfg.tts.engine == "xtts" and cfg.tts.xtts.temperature == 0.6 and cfg.tts.xtts.reference == "C:/refs"
    assert cfg.tts.xtts.repetition_penalty == 5.0


def test_env_overrides_engine_with_aliases_and_ignores_typos(monkeypatch):
    monkeypatch.setenv("VA_TTS_ENGINE", "xtts-v2")
    assert TtsSettings(engine="piper").engine == "xtts"
    monkeypatch.setenv("VA_TTS_ENGINE", "silero")  # not supported in v1: keep the config value
    assert TtsSettings(engine="piper").engine == "piper"
    monkeypatch.delenv("VA_TTS_ENGINE")
    with pytest.raises(ValueError):
        TtsSettings(engine="bogus")


def test_reference_env_wins_and_collects_audio_only(tmp_path, monkeypatch):
    d = ref_dir(tmp_path)
    assert reference_spec("cfg/path") == "cfg/path"
    monkeypatch.setenv("VA_VOICE_REF", str(d))
    assert reference_spec("cfg/path") == str(d)
    files = collect_reference_files(str(d))
    assert [f.name for f in files] == ["a.wav", "b.flac"]
    both = collect_reference_files(os.pathsep.join([str(d / "a.wav"), str(d), str(tmp_path / "missing.wav")]))
    assert [f.name for f in both] == ["a.wav", "b.flac"]  # de-duplicated, missing skipped


# ---------- latents cache key ----------

def test_cache_key_depends_on_content_and_params_not_names_or_order(tmp_path):
    d = ref_dir(tmp_path)
    a, b = d / "a.wav", d / "b.flac"
    k = latents_cache_key([a, b], {"gpt_cond_len": 30})
    renamed = d / "z.wav"
    renamed.write_bytes(a.read_bytes())
    assert latents_cache_key([b, renamed], {"gpt_cond_len": 30}) == k
    assert latents_cache_key([a, b], {"gpt_cond_len": 12}) != k
    a.write_bytes(b"RIFFchanged")
    assert latents_cache_key([a, b], {"gpt_cond_len": 30}) != k


def test_reference_length_warnings():
    assert "unstable" in total_warnings(4)[0]
    assert total_warnings(15) == []
    assert "first 30s" in total_warnings(45)[0]


# ---------- sentence splitting ----------

def test_split_sentences_ru():
    s = split_sentences("Здравствуй, путник. Я Артём, т.е. сталкер со станции ВДНХ! Наверху опасно? Да.")
    assert s == ["Здравствуй, путник.", "Я Артём, т.е. сталкер со станции ВДНХ!", "Наверху опасно? Да."]
    long = "слово, " * 80
    parts = split_sentences(long, max_chars=100)
    assert all(len(p) <= 100 for p in parts) and " ".join(parts).split() == long.split()
    assert split_sentences("   ") == []


# ---------- engine selection / fallback ----------

def test_piper_when_configured(tmp_path):
    tts, made = make_tts(cfg_with(tmp_path, engine="piper"))
    assert tts.get().name == "piper" and tts.fallback is None


def test_fallback_no_reference(tmp_path):
    tts, _ = make_tts(cfg_with(tmp_path))
    seen = []
    tts.on_fallback = seen.append
    assert tts.get().name == "piper"
    assert tts.fallback.code == "no_reference" and seen[0].code == "no_reference"
    assert tts.info()["fallback"]["code"] == "no_reference" and tts.info()["engine_active"] == "piper"


def test_fallback_coqui_missing_and_model_missing(tmp_path, monkeypatch):
    cfg = cfg_with(tmp_path, reference=str(ref_dir(tmp_path)))
    refs = collect_reference_files(cfg.tts.xtts.reference)
    with pytest.raises(TtsUnavailable) as e:
        preflight_xtts(cfg, refs, coqui_ok=False)
    assert e.value.code == "coqui_tts_missing"
    (cfg.models_dir / "xtts_v2" / "model.pth").unlink()
    with pytest.raises(TtsUnavailable) as e:
        preflight_xtts(cfg, refs, coqui_ok=True)
    assert e.value.code == "xtts_model_missing"


def test_fallback_when_worker_reports_no_cuda(tmp_path, monkeypatch):
    monkeypatch.setattr("va_voice.tts.coqui_installed", lambda: True)
    monkeypatch.setenv("VA_VOICE_REF", str(ref_dir(tmp_path)))
    tts, made = make_tts(cfg_with(tmp_path), xtts=TtsUnavailable("no_cuda", "CUDA is not available"))
    assert tts.get().name == "piper" and tts.fallback.code == "no_cuda"
    assert [p.name for p in made["refs"]] == ["a.wav", "b.flac"]


def test_xtts_selected_and_unload_closes_backend(tmp_path, monkeypatch):
    monkeypatch.setattr("va_voice.tts.coqui_installed", lambda: True)
    monkeypatch.setenv("VA_VOICE_REF", str(ref_dir(tmp_path)))
    tts, _ = make_tts(cfg_with(tmp_path, engine="xtts"))
    b = tts.get()
    assert b.name == "xtts" and tts.fallback is None
    assert tts.unload() and b.closed and not tts.loaded


def test_midstream_xtts_failure_switches_to_piper(tmp_path, monkeypatch):
    monkeypatch.setattr("va_voice.tts.coqui_installed", lambda: True)
    monkeypatch.setenv("VA_VOICE_REF", str(ref_dir(tmp_path)))
    log = []
    tts, _ = make_tts(cfg_with(tmp_path), xtts=FakeBackend("xtts", fail_on="Второе", log=log), log=log)
    chunks = list(tts.stream("Первое предложение тут. Второе предложение тут. Третье предложение тут."))
    assert [r for _, r in chunks] == [24000, 22050, 22050]
    assert tts.fallback.code == "xtts_failed" and tts.get().name == "piper"
    pcm, rate = tts.synthesize("Первое предложение тут.")
    assert rate == 22050 and len(pcm) == 2205 * 2


# ---------- streaming playback / interruption ----------

class RecSpeaker:
    def __init__(self):
        self.played = []

    def play_stream(self, chunks, rate, stop):
        for pcm in chunks:
            if stop.wait(len(pcm) / 2 / rate):
                return False
            self.played.append((time.monotonic(), rate))
        return True


def test_pipeline_synthesizes_next_sentence_while_playing(tmp_path):
    log = []
    tts, _ = make_tts(cfg_with(tmp_path, engine="piper"), log=log)
    tts._piper_factory = lambda c: FakeBackend("piper", 22050, delay=0.05, log=log)
    sp, stop, started = RecSpeaker(), threading.Event(), []
    status, sec = play_pipelined(tts.stream("Раз предложение. Два предложение. Три предложение.", stop), sp, stop,
                                 on_start=lambda: started.append(time.monotonic()))
    assert status == "done" and sec == pytest.approx(0.3, abs=0.01) and len(sp.played) == 3
    second_start = [t for n, ev, txt, t in log if ev == "start" and txt.startswith("Два")][0]
    assert second_start < sp.played[0][0]  # sentence 2 was being synthesized before sentence 1 finished playing


def test_stop_interrupts_queue(tmp_path):
    log = []
    tts, _ = make_tts(cfg_with(tmp_path, engine="piper"), log=log)
    tts._piper_factory = lambda c: FakeBackend("piper", 22050, delay=0.05, log=log)
    stop = threading.Event()
    threading.Timer(0.12, stop.set).start()
    text = " ".join(f"Предложение номер {i}." for i in range(30))
    t0 = time.monotonic()
    status, _ = play_pipelined(tts.stream(text, stop), RecSpeaker(), stop)
    assert status == "stopped" and time.monotonic() - t0 < 1.0
    assert len([1 for _, ev, *_ in log if ev == "start"]) < 30


def test_voice_engine_speak_reports_fallback_and_stops(tmp_path):
    cfg = cfg_with(tmp_path)  # auto, no reference -> piper
    eng = VoiceEngine(cfg)
    eng.tts, _ = make_tts(cfg)
    eng.tts._piper_factory = lambda c: FakeBackend("piper", 22050, delay=0.02)
    events = []
    res = eng.speak("Привет, путник. Как дела наверху?", emit=lambda e, d: events.append((e, d)))
    assert res["status"] == "done"
    names = [e for e, _ in events]
    assert names == ["voice/tts_fallback", "voice/tts_audio_start", "voice/tts_audio_end"]
    fb = events[0][1]
    assert fb == {"from": "xtts", "to": "piper", "reason": "no_reference", "message": fb["message"]}
    assert "reference" in fb["message"]
    assert events[1][1]["utterance_id"] == events[2][1]["utterance_id"] == res["utterance_id"]
    tts = eng.status()["tts"]
    assert tts["engine_requested"] == "auto" and tts["engine_active"] == "piper"
    assert tts["fallback"]["code"] == "no_reference" and tts["fallback"]["message"] == fb["message"]
    assert tts["fallback"]["ts"] and tts["reference_set"] is False and tts["backend"]
    threading.Timer(0.1, eng.stop_speaking).start()
    assert eng.speak(" ".join(["Длинная фраза для остановки."] * 40))["status"] == "stopped"


def test_resample_pcm16():
    import array
    pcm = array.array("h", [0, 1000, 2000, 3000] * 100).tobytes()
    out = resample_pcm16(pcm, 24000, 12000)
    assert len(out) == len(pcm) // 2


# ---------- XTTS worker protocol (fake worker process, no torch) ----------

FAKE_WORKER = textwrap.dedent('''
    import json, os, sys, threading, time
    out = os.fdopen(os.dup(1), "wb", buffering=0)
    def send(h, p=b""):
        h["n"] = len(p); out.write(json.dumps(h).encode() + b"\\n" + p)
    send({"type": "hello", "pid": os.getpid()})
    cancelled = set()
    lines = iter(sys.stdin.readline, "")
    for line in lines:
        req = json.loads(line)
        if req["op"] == "load":
            if req["device"] == "nocuda":
                send({"type": "error", "code": "no_cuda", "message": "no GPU"}); continue
            if req["device"] == "broken":
                send({"type": "error", "code": "exception", "message":
                      "UnpicklingError: Weights only load failed. weights_only=True. Unsupported operand 205"}); continue
            send({"type": "ready", "device": "cuda", "sample_rate": 24000, "latents": "computed",
                  "ref_seconds": 12.5, "warnings": [], "total_s": 0.1, "key": req["cache_key"]})
        elif req["op"] == "synth":
            for i in range(3):
                send({"type": "audio", "id": req["id"]}, bytes(480))
            send({"type": "done", "id": req["id"], "status": "ok"})
        elif req["op"] == "quit":
            break
''')


def fake_popen(tmp_path):
    script = tmp_path / "fake_worker.py"
    script.write_text(FAKE_WORKER)

    def popen(args, **kw):
        kw.pop("creationflags", None)
        return subprocess.Popen([sys.executable, str(script)], **kw)
    return popen


def test_xtts_backend_protocol_and_close(tmp_path):
    cfg = cfg_with(tmp_path, device="cuda")
    refs = collect_reference_files(str(ref_dir(tmp_path)))
    b = XttsBackend(cfg, refs, popen=fake_popen(tmp_path))
    assert b.ready["latents"] == "computed" and b.info()["references"] == 2 and b.info()["pid"]
    audio = list(b.synth("Привет.", 1.0, threading.Event()))
    assert len(audio) == 3 and all(len(a) == 480 for a in audio)
    b.close()
    assert b.proc.poll() is not None


def test_xtts_backend_load_error_maps_to_code(tmp_path):
    cfg = cfg_with(tmp_path, device="nocuda")
    with pytest.raises(TtsUnavailable) as e:
        XttsBackend(cfg, [], popen=fake_popen(tmp_path))
    assert e.value.code == "no_cuda"


# ---------- reference preprocessing (numpy + soundfile, as in the worker) ----------

def test_preprocess_references(tmp_path):
    np = pytest.importorskip("numpy")
    sf = pytest.importorskip("soundfile")
    from va_voice.refaudio import preprocess_references
    sr = 44100
    t = np.arange(int(sr * 2)) / sr
    tone = 0.1 * np.sin(2 * np.pi * 220 * t)
    sil = np.zeros(sr)
    stereo = np.stack([np.concatenate([sil, tone, sil * 2, tone, sil])] * 2, axis=1)  # 1s+2s+2s+2s+1s
    sf.write(tmp_path / "clip.wav", stereo, sr)
    sf.write(tmp_path / "blip.wav", np.zeros(sr // 2), sr)
    prepared, warnings = preprocess_references([tmp_path / "clip.wav", tmp_path / "blip.wav"], tmp_path / "out")
    assert len(prepared) == 1
    info = sf.info(prepared[0].path)
    assert info.samplerate == 22050 and info.channels == 1
    assert 4.2 < prepared[0].seconds < 4.8  # edges trimmed to 0.1 s, 2 s inner pause shortened to 0.3 s
    data, _ = sf.read(prepared[0].path)
    assert 0.05 < np.sqrt(np.mean(data ** 2)) < 0.2 and np.abs(data).max() <= 0.951
    assert any("skipped" in w for w in warnings) and any("unstable" in w for w in warnings)


def test_no_cuda_is_remembered_for_the_process(tmp_path, monkeypatch):
    monkeypatch.setattr("va_voice.tts.coqui_installed", lambda: True)
    monkeypatch.setenv("VA_VOICE_REF", str(ref_dir(tmp_path)))
    tries = []

    def xf(c, refs):
        tries.append(1)
        raise TtsUnavailable("no_cuda", "no GPU")

    tts = TextToSpeech(cfg_with(tmp_path), xtts_factory=xf, piper_factory=lambda c: FakeBackend("piper", 22050))
    tts.get()
    tts.unload()
    assert tts.get().name == "piper" and tts.fallback.code == "no_cuda" and len(tries) == 1


def test_pronunciations_whole_words_and_config_extra():
    from va_voice.textsplit import apply_pronunciations
    assert apply_pronunciations("Станция ВДНХ, АКМ и АК.") == "Станция Вэ-Дэ-Эн-Ха, АКМ и А-Ка."
    assert apply_pronunciations("Полис", {"Полис": "Пóлис"}) == "Пóлис"



def test_broken_model_maps_to_xtts_load_failed(tmp_path):
    """Truncated model.pth: worker may send code=exception (UnpicklingError); client must report xtts_load_failed."""
    cfg = cfg_with(tmp_path, device="broken")
    with pytest.raises(TtsUnavailable) as e:
        XttsBackend(cfg, collect_reference_files(str(ref_dir(tmp_path))), popen=fake_popen(tmp_path))
    assert e.value.code == "xtts_load_failed"
    assert "corrupt" in e.value.message or "UnpicklingError" in e.value.message


def test_broken_model_fallback_event_and_status(tmp_path, monkeypatch):
    monkeypatch.setattr("va_voice.tts.coqui_installed", lambda: True)
    monkeypatch.setenv("VA_VOICE_REF", str(ref_dir(tmp_path)))

    def xf(c, refs):
        raise TtsUnavailable("xtts_load_failed", "model file is corrupt or truncated (torch UnpicklingError / weights_only)")

    cfg = cfg_with(tmp_path, engine="xtts")
    eng = VoiceEngine(cfg)
    eng.tts, _ = make_tts(cfg, xtts=None)
    eng.tts._xtts_factory = xf
    eng.tts._piper_factory = lambda c: FakeBackend("piper", 22050, delay=0.01)
    events = []
    st = eng.preload(["tts"], emit=lambda e, d: events.append((e, d)))
    tts = st["tts"]
    assert tts["engine_active"] == "piper"
    assert tts["fallback"]["code"] == "xtts_load_failed"
    assert events == [("voice/tts_fallback",
                       {"from": "xtts", "to": "piper", "reason": "xtts_load_failed",
                        "message": tts["fallback"]["message"]})]


def test_models_status_tts_shape_without_load(tmp_path):
    eng = VoiceEngine(cfg_with(tmp_path, engine="auto"))
    tts = eng.status()["tts"]
    assert set(tts) >= {"engine_requested", "engine_active", "fallback", "reference_set", "backend"}
    assert tts["engine_requested"] == "auto" and tts["engine_active"] is None
    assert tts["fallback"] is None and tts["backend"] is None



def _popen_script(tmp_path, name, source):
    script = tmp_path / name
    script.write_text(source)

    def popen(args, **kw):
        kw.pop("creationflags", None)
        return subprocess.Popen([sys.executable, str(script)], **kw)
    return popen


def test_worker_killed_during_load_does_not_hang(tmp_path):
    src = textwrap.dedent("""
        import json, os, sys
        out = os.fdopen(os.dup(1), "wb", buffering=0)
        out.write(json.dumps({"type": "hello", "pid": os.getpid(), "n": 0}).encode() + b"\\n")
        out.flush()
        sys.stdin.readline()
        os._exit(9)
    """)
    cfg = cfg_with(tmp_path, device="cuda", load_timeout_s=5)
    t0 = time.monotonic()
    with pytest.raises(TtsUnavailable) as e:
        XttsBackend(cfg, collect_reference_files(str(ref_dir(tmp_path))),
                    popen=_popen_script(tmp_path, "die.py", src))
    assert time.monotonic() - t0 < 3
    assert e.value.code == "xtts_load_failed"
    assert "9" in e.value.message or "killed" in e.value.message


def test_dead_message_waits_for_exit_status_after_eof():
    """EOF on the pipe can arrive before the exit status is reapable (poll() is None): must still say 'killed'."""
    from va_voice.tts import WorkerClient

    class Proc:
        def poll(self):
            return None

        def wait(self, timeout=None):
            return -9

    w = WorkerClient.__new__(WorkerClient)
    w.proc = Proc()
    w.name = "xtts"
    assert "killed" in w._dead_message(None)


def test_worker_hang_during_load_times_out(tmp_path):
    src = textwrap.dedent("""
        import json, os, sys, time
        out = os.fdopen(os.dup(1), "wb", buffering=0)
        out.write(json.dumps({"type": "hello", "pid": os.getpid(), "n": 0}).encode() + b"\\n")
        out.flush()
        sys.stdin.readline()
        time.sleep(60)
    """)
    cfg = cfg_with(tmp_path, device="cuda", load_timeout_s=1)
    t0 = time.monotonic()
    with pytest.raises(TtsUnavailable) as e:
        XttsBackend(cfg, collect_reference_files(str(ref_dir(tmp_path))),
                    popen=_popen_script(tmp_path, "hang.py", src))
    assert time.monotonic() - t0 < 3
    assert e.value.code == "xtts_load_failed"
    assert "timed out" in e.value.message
