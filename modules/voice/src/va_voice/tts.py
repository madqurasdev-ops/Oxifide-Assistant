"""Text-to-speech: XTTS-v2 zero-shot clone (child process) with automatic Piper fallback.

tts.engine = auto | xtts | piper. auto/xtts try XTTS first and fall back to Piper when there is no
reference audio, coqui-tts is not installed, CUDA is missing (device=auto/cuda), the model files are
missing, or loading/synthesis fails. The reason is kept in `fallback` (see info()) and reported via
the on_fallback callback (the engine turns it into a `voice.tts_fallback` event).
"""
from __future__ import annotations

import importlib.util
import json
import logging
import os
import queue
import subprocess
import sys
import threading
import time
import uuid
import wave
from collections.abc import Callable, Iterable, Iterator
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from .config import VoiceConfig
from .lazy import LazyComponent, MissingDependency, require
from .refaudio import collect_reference_files, latents_cache_key, reference_spec
from .textsplit import apply_pronunciations, split_sentences

log = logging.getLogger("va_voice.tts")
Chunk = tuple[bytes, int]  # (int16 mono PCM, sample rate)


class TtsUnavailable(RuntimeError):
    """A TTS engine cannot be used; `code` is a stable machine-readable reason."""

    def __init__(self, code: str, message: str):
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


@dataclass
class Fallback:
    code: str      # no_reference | coqui_tts_missing | no_cuda | xtts_model_missing | xtts_load_failed | xtts_failed
    message: str
    ts: float


# ---------------- worker process client ----------------

def _src_root() -> Path:
    return Path(__file__).resolve().parent.parent


# Codes the worker may report on load that already match the contract / preflight.
STABLE_LOAD_CODES = {"no_cuda", "coqui_tts_missing", "xtts_model_missing", "no_reference", "piper_missing"}


def classify_load_error(engine: str, code: str | None, message: str) -> tuple[str, str]:
    """Map a worker load failure onto a stable fallback code (never a raw 'exception')."""
    message = message or ""
    if "UnpicklingError" in message or "weights_only" in message:
        message = "model file is corrupt or truncated (torch UnpicklingError / weights_only)"
    if code in STABLE_LOAD_CODES:
        return code, message
    return f"{engine}_load_failed", message


class WorkerClient:
    """Talks to `python -m va_voice.tts_worker` (framed JSON + PCM over pipes). close() kills it = frees RAM/VRAM."""

    name = "worker"
    failure_code = "tts_failed"

    def __init__(self, python: str, load: dict[str, Any], load_timeout_s: float,
                 popen: Callable[..., Any] = subprocess.Popen):
        self.sample_rate = 22050
        self.ready: dict[str, Any] = {}
        self._lock = threading.Lock()
        env = dict(os.environ)
        env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(_src_root()), env.get("PYTHONPATH", "")]))
        env.setdefault("PYTHONUNBUFFERED", "1")
        env.setdefault("PYTHONIOENCODING", "utf-8")
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
        log.info("starting %s TTS worker: %s -m va_voice.tts_worker", self.name, python)
        self.proc = popen([python, "-m", "va_voice.tts_worker"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=None, env=env, creationflags=flags)
        self._inbox: queue.Queue = queue.Queue()
        self._reader = threading.Thread(target=self._read_frames, name=f"{self.name}-stdout", daemon=True)
        self._reader.start()
        try:
            hello = self._recv(timeout=60)
            if hello[0].get("type") != "hello":
                raise TtsUnavailable(f"{self.name}_load_failed", f"unexpected worker greeting: {hello[0]}")
            self._send({"op": "load", **load})
            head, _ = self._recv(timeout=load_timeout_s)
        except TtsUnavailable as e:
            self.close()
            if e.code == self.failure_code:
                raise TtsUnavailable(f"{self.name}_load_failed", e.message) from e
            raise
        except Exception as e:
            self.close()
            raise TtsUnavailable(f"{self.name}_load_failed", f"{type(e).__name__}: {e}") from e
        if head.get("type") != "ready":
            self.close()
            code, message = classify_load_error(self.name, head.get("code"), head.get("message", str(head)))
            raise TtsUnavailable(code, message)
        self.ready = head
        self.sample_rate = int(head.get("sample_rate", self.sample_rate))

    def _send(self, obj: dict[str, Any]) -> None:
        try:
            assert self.proc.stdin is not None
            self.proc.stdin.write(json.dumps(obj, ensure_ascii=False).encode() + b"\n")
            self.proc.stdin.flush()
        except (BrokenPipeError, OSError) as e:
            raise TtsUnavailable(self.failure_code, self._dead_message(self.proc.poll()) + f" ({e})") from e

    def _dead_message(self, code: int | None) -> str:
        if code is None:
            # EOF/EPIPE can be seen a moment before the kernel/waitpid reports the exit status: give it a beat
            # instead of reporting "code None" and losing the SIGKILL/OOM hint.
            try:
                code = self.proc.wait(timeout=2)
            except Exception:  # still running (closed its pipes only) or a fake proc
                code = self.proc.poll()
        if code in (-9, 9, 137):
            return (f"{self.name} worker was killed (SIGKILL, exit {code}); "
                    "often out of memory — falling back")
        return f"{self.name} worker exited (code {code}); see log above"

    def _read_frames(self) -> None:
        """Own thread: blocking reads on the pipe, frames go to _inbox. Cross-platform (no select() on Windows pipes)."""
        out = self.proc.stdout
        try:
            while out is not None:
                line = out.readline()
                if not line:
                    break
                try:
                    head = json.loads(line)
                except ValueError:
                    self._inbox.put(("error", TtsUnavailable(
                        self.failure_code, f"{self.name} worker sent invalid JSON: {line[:200]!r}")))
                    continue
                n = int(head.get("n", 0))
                payload = out.read(n) if n else b""
                if n and len(payload) < n:
                    break
                self._inbox.put(("ok", (head, payload)))
        except Exception as e:  # pipe closed while we read
            self._inbox.put(("error", e))
        finally:
            self._inbox.put(("eof", self.proc.poll()))

    def _recv(self, timeout: float | None = None) -> tuple[dict[str, Any], bytes]:
        """Wait for one framed message. If the worker dies or the deadline passes, raise — do not hang."""
        deadline = time.monotonic() + timeout if timeout is not None else None
        while True:
            if deadline is not None:
                left = deadline - time.monotonic()
                if left <= 0:
                    self._kill()
                    raise TtsUnavailable(self.failure_code,
                                         f"{self.name} worker timed out after {timeout:.0f}s")
                wait = min(0.25, left)
            else:
                wait = 0.25
            try:
                kind, data = self._inbox.get(timeout=wait)
            except queue.Empty:
                rc = self.proc.poll()
                if rc is not None and self._inbox.empty():
                    raise TtsUnavailable(self.failure_code, self._dead_message(rc)) from None
                continue
            if kind == "ok":
                return data
            if kind == "eof":
                raise TtsUnavailable(self.failure_code, self._dead_message(data))
            if kind == "error":
                if isinstance(data, TtsUnavailable):
                    raise data
                raise TtsUnavailable(self.failure_code, f"{type(data).__name__}: {data}") from data

    def _synth(self, text: str, params: dict[str, Any], cancel: threading.Event, timeout: float) -> Iterator[bytes]:
        uid = uuid.uuid4().hex[:8]
        with self._lock:
            self._send({"op": "synth", "id": uid, "text": text, "params": params})
            sent_cancel = False
            while True:
                if cancel.is_set() and not sent_cancel:
                    self._send({"op": "cancel", "id": uid})
                    sent_cancel = True
                head, payload = self._recv(timeout=timeout)
                kind = head.get("type")
                if kind == "audio" and head.get("id") == uid:
                    if not cancel.is_set():
                        yield payload
                elif kind == "done" and head.get("id") == uid:
                    return
                elif kind == "error":
                    raise TtsUnavailable(self.failure_code, f"{head.get('code')}: {head.get('message')}")

    def _kill(self) -> None:
        try:
            self.proc.kill()
        except Exception:
            pass

    def close(self) -> None:
        proc = getattr(self, "proc", None)
        if proc is None or proc.poll() is not None:
            return
        try:
            self._send({"op": "quit"})
            proc.stdin.close()
            proc.wait(timeout=5)
        except Exception:
            self._kill()
            try:
                proc.wait(timeout=5)
            except Exception:
                pass

    @property
    def pid(self) -> int | None:
        return self.proc.pid if self.proc.poll() is None else None


# ---------------- Piper ----------------

def piper_model_path(cfg: VoiceConfig) -> Path:
    path = cfg.resolve_model(cfg.tts.model)
    if not path.exists():
        raise FileNotFoundError(
            f"Piper voice not found: {path}. Run: python modules/voice/scripts/fetch_voice_models.py --piper "
            "(downloads ru_RU-denis-medium from https://huggingface.co/rhasspy/piper-voices).")
    return path


class PiperBackend(WorkerClient):
    """Piper in a worker process (default): after unload the voice process is back to its idle RSS."""

    name = "piper"
    failure_code = "piper_failed"

    def __init__(self, cfg: VoiceConfig, popen: Callable[..., Any] = subprocess.Popen):
        self.cfg = cfg
        self.model = piper_model_path(cfg).name
        if importlib.util.find_spec("piper") is None:
            raise MissingDependency("Python package 'piper-tts' is not installed. Install: pip install 'va-voice[piper]'")
        super().__init__(sys.executable, {"engine": "piper", "model": str(piper_model_path(cfg))}, 60.0, popen)

    def synth(self, text: str, speed: float, cancel: threading.Event) -> Iterator[bytes]:
        length_scale = self.cfg.tts.length_scale / max(0.25, speed or 1.0)
        return self._synth(text, {"length_scale": length_scale}, cancel, timeout=120.0)

    def info(self) -> dict[str, Any]:
        return {"model": self.model, "sample_rate": self.sample_rate, "pid": self.pid}


class PiperInProcess:
    """Piper inside the voice process (tts.piper_process = false): no spawn, but onnxruntime RAM stays after unload."""

    name = "piper"

    def __init__(self, cfg: VoiceConfig):
        self.cfg = cfg
        piper = require("piper", "piper")
        path = piper_model_path(cfg)
        self._piper = piper
        self.voice = piper.PiperVoice.load(str(path))
        self.sample_rate = int(self.voice.config.sample_rate)
        self.model = path.name

    def synth(self, text: str, speed: float, cancel: threading.Event) -> Iterator[bytes]:
        length_scale = self.cfg.tts.length_scale / max(0.25, speed or 1.0)
        if hasattr(self._piper, "SynthesisConfig"):  # piper-tts >= 1.3
            syn = self._piper.SynthesisConfig(length_scale=length_scale)
            for c in self.voice.synthesize(text, syn_config=syn):
                if cancel.is_set():
                    return
                yield c.audio_int16_bytes
        else:  # piper-tts 1.2
            yield b"".join(self.voice.synthesize_stream_raw(text, length_scale=length_scale))

    def close(self) -> None:
        self.voice = None

    def info(self) -> dict[str, Any]:
        return {"model": self.model, "sample_rate": self.sample_rate, "pid": None}


def make_piper(cfg: VoiceConfig) -> Any:
    return PiperBackend(cfg) if cfg.tts.piper_process else PiperInProcess(cfg)


# ---------------- XTTS ----------------

class XttsBackend(WorkerClient):
    name = "xtts"
    failure_code = "xtts_failed"

    def __init__(self, cfg: VoiceConfig, references: list[Path], popen: Callable[..., Any] = subprocess.Popen):
        x = cfg.tts.xtts
        self.cfg = cfg
        self.references = references
        self.model_dir = cfg.resolve_model(x.model_dir)
        self.cache_dir = Path(x.cache_dir).expanduser() if x.cache_dir else cfg.models_dir.parent / "cache" / "xtts-latents"
        self.cond = {"gpt_cond_len": x.gpt_cond_len, "gpt_cond_chunk_len": x.gpt_cond_chunk_len,
                     "max_ref_length": x.max_ref_length, "load_sr": x.ref_sample_rate, "trim_db": x.ref_trim_db}
        self.cache_key = latents_cache_key(references, {**self.cond, "model": _model_fingerprint(self.model_dir)})
        load = {"engine": "xtts", "model_dir": str(self.model_dir), "device": x.device, "language": x.language,
                "references": [str(p) for p in references], "cache_dir": str(self.cache_dir),
                "cache_key": self.cache_key, "cond": self.cond, "use_deepspeed": x.use_deepspeed}
        super().__init__(x.python or sys.executable, load, x.load_timeout_s, popen)
        for w in self.ready.get("warnings", []):
            log.warning("XTTS reference: %s", w)
        log.info("XTTS ready on %s (latents %s, %.1fs of reference, %ss)", self.ready.get("device"),
                 self.ready.get("latents"), self.ready.get("ref_seconds") or 0, self.ready.get("total_s"))

    def synth(self, text: str, speed: float, cancel: threading.Event) -> Iterator[bytes]:
        x = self.cfg.tts.xtts
        params = {"language": x.language, "temperature": x.temperature, "repetition_penalty": x.repetition_penalty,
                  "top_k": x.top_k, "top_p": x.top_p, "length_penalty": x.length_penalty,
                  "speed": (speed or 1.0) * x.speed, "enable_text_splitting": x.enable_text_splitting,
                  "stream": x.stream, "stream_chunk_size": x.stream_chunk_size}
        return self._synth(text, params, cancel, timeout=max(60.0, x.load_timeout_s))

    def info(self) -> dict[str, Any]:
        return {"pid": self.pid, "device": self.ready.get("device"), "gpu": self.ready.get("gpu"),
                "latents": self.ready.get("latents"), "ref_seconds": self.ready.get("ref_seconds"),
                "references": len(self.references), "model_dir": str(self.model_dir),
                "load_s": self.ready.get("total_s")}


def _model_fingerprint(model_dir: Path) -> str:
    m = model_dir / "model.pth"
    try:
        st = m.stat()
        return f"{st.st_size}"
    except OSError:
        return "missing"


# ---------------- engine selection ----------------

def coqui_installed() -> bool:
    return importlib.util.find_spec("TTS") is not None


def preflight_xtts(cfg: VoiceConfig, references: list[Path], coqui_ok: bool | None = None) -> None:
    """Cheap checks before spawning the worker (no torch import). Raises TtsUnavailable."""
    x = cfg.tts.xtts
    if not references:
        raise TtsUnavailable("no_reference", "no reference audio: set VA_VOICE_REF (file or folder of clean clips, "
                                             "6-30 s total) or tts.xtts.reference")
    if not x.python and not (coqui_installed() if coqui_ok is None else coqui_ok):
        raise TtsUnavailable("coqui_tts_missing", "coqui-tts is not installed: see modules/voice/docs/TTS.md")
    model_dir = cfg.resolve_model(x.model_dir)
    if not (model_dir / "model.pth").is_file():
        raise TtsUnavailable("xtts_model_missing", f"XTTS-v2 not found in {model_dir}: run "
                                                   "scripts/fetch_voice_models.py --xtts (COQUI_TOS_AGREED=1)")


STICKY_FALLBACKS = {"no_cuda", "coqui_tts_missing"}  # cannot change while the process lives


class TextToSpeech(LazyComponent):
    """Lazy facade over the active backend. get() loads it; unload() closes it (kills the XTTS worker)."""

    name = "tts"

    def __init__(self, cfg: VoiceConfig,
                 xtts_factory: Callable[[VoiceConfig, list[Path]], Any] = XttsBackend,
                 piper_factory: Callable[[VoiceConfig], Any] = make_piper):
        super().__init__(cfg.tts.unload_after_s)
        self.cfg = cfg
        self._xtts_factory = xtts_factory
        self._piper_factory = piper_factory
        self.fallback: Fallback | None = None
        self.on_fallback: Callable[[Fallback], None] | None = None
        self._sticky: Fallback | None = None

    # selection
    def references(self) -> list[Path]:
        return collect_reference_files(reference_spec(self.cfg.tts.xtts.reference))

    def _load(self) -> Any:
        engine = self.cfg.tts.engine
        if engine != "piper" and self._sticky is not None:  # e.g. no CUDA: do not spawn torch again on every reload
            self._set_fallback(self._sticky.code, self._sticky.message)
        elif engine != "piper":
            try:
                refs = self.references()
                preflight_xtts(self.cfg, refs)
                backend = self._xtts_factory(self.cfg, refs)
                self.fallback = None
                return backend
            except TtsUnavailable as e:
                self._set_fallback(e.code, e.message)
            except MissingDependency as e:
                self._set_fallback("coqui_tts_missing", str(e))
            except Exception as e:  # anything else while starting XTTS
                log.exception("XTTS failed to start")
                self._set_fallback("xtts_load_failed", f"{type(e).__name__}: {e}")
        return self._piper_factory(self.cfg)

    def _set_fallback(self, code: str, message: str) -> None:
        changed = self.fallback is None or self.fallback.code != code
        self.fallback = Fallback(code, message, time.time())
        if code in STICKY_FALLBACKS:
            self._sticky = self.fallback
        log.warning("TTS fallback to Piper (%s): %s", code, message)
        if changed and self.on_fallback:
            try:
                self.on_fallback(self.fallback)
            except Exception:
                log.debug("on_fallback callback failed", exc_info=True)

    def _close(self, backend: Any) -> None:
        if backend is not None and hasattr(backend, "close"):
            backend.close()

    def unload(self) -> bool:
        with self._lock:
            if self._model is None or self._busy:
                return False
            backend, self._model = self._model, None
        self._close(backend)
        import gc
        gc.collect()
        return True

    def _switch_to_piper(self, code: str, message: str) -> Any:
        with self._lock:
            old = self._model
            self._set_fallback(code, message)
            self._model = self._piper_factory(self.cfg)
        self._close(old)
        return self._model

    # synthesis
    def stream(self, text: str, cancel: threading.Event | None = None, speed: float | None = None) -> Iterator[Chunk]:
        """Yield audio chunks sentence by sentence; each sentence is synthesized only when the consumer asks."""
        cancel = cancel or threading.Event()
        text = apply_pronunciations(text, self.cfg.tts.pronunciations)
        sentences = split_sentences(text, self.cfg.tts.max_sentence_chars)
        with self.use() as backend:
            for sentence in sentences:
                if cancel.is_set():
                    return
                try:
                    for pcm in backend.synth(sentence, speed or 1.0, cancel):
                        yield pcm, backend.sample_rate
                except TtsUnavailable as e:
                    if getattr(backend, "name", "") != "xtts":
                        raise
                    backend = self._switch_to_piper(e.code, e.message)
                    for pcm in backend.synth(sentence, speed or 1.0, cancel):
                        yield pcm, backend.sample_rate

    def synthesize(self, text: str, speed: float | None = None) -> tuple[bytes, int]:
        """Whole utterance as (int16 mono PCM, sample_rate); resamples if the engine changed mid-way."""
        parts: list[Chunk] = list(self.stream(text, speed=speed))
        if not parts:
            return b"", getattr(self._model, "sample_rate", 22050)
        rate = parts[-1][1]
        return b"".join(pcm if r == rate else resample_pcm16(pcm, r, rate) for pcm, r in parts), rate

    def info(self) -> dict[str, Any]:
        backend = self._model
        refs_spec = reference_spec(self.cfg.tts.xtts.reference)
        return {
            "engine_requested": self.cfg.tts.engine,
            "engine_active": getattr(backend, "name", None),
            "fallback": asdict(self.fallback) if self.fallback else None,
            "reference_set": bool(refs_spec),
            "backend": backend.info() if backend is not None and hasattr(backend, "info") else None,
        }


# ---------------- playback pipeline ----------------

_END = object()


def play_pipelined(chunks: Iterable[Chunk], speaker: Any, stop: threading.Event,
                   on_start: Callable[[], None] | None = None, max_queued: int = 256) -> tuple[str, float]:
    """Synthesize in a producer thread while the speaker plays what is ready.

    Returns (status, seconds_played_or_queued): status is done | stopped. Producer errors are re-raised.
    """
    q: queue.Queue[Any] = queue.Queue(maxsize=max_queued)
    err: list[BaseException] = []

    def produce() -> None:
        try:
            for c in chunks:
                if stop.is_set():
                    break
                while not stop.is_set():
                    try:
                        q.put(c, timeout=0.1)
                        break
                    except queue.Full:
                        continue
        except BaseException as e:  # noqa: BLE001 - re-raised in the caller thread
            err.append(e)
        finally:
            while True:
                try:
                    q.put(_END, timeout=0.1)
                    break
                except queue.Full:
                    if stop.is_set():
                        try:
                            q.get_nowait()
                        except queue.Empty:
                            pass

    t = threading.Thread(target=produce, name="tts-producer", daemon=True)
    t.start()
    seconds = 0.0
    started = False
    pending: Any = None
    finished = True
    while True:
        item = pending if pending is not None else q.get()
        pending = None
        if item is _END:
            break
        rate = item[1]
        if not started:
            started = True
            if on_start:
                on_start()

        def same_rate(first: Chunk = item) -> Iterator[bytes]:
            nonlocal pending, seconds
            cur: Any = first
            while True:
                seconds += len(cur[0]) / 2 / cur[1]
                yield cur[0]
                nxt = q.get()
                if nxt is _END or nxt[1] != first[1]:
                    pending = nxt
                    return
                cur = nxt

        if hasattr(speaker, "play_stream"):
            finished = speaker.play_stream(same_rate(), rate, stop)
        else:
            finished = all(speaker.play(pcm, rate, stop) for pcm in same_rate())
        if not finished or stop.is_set():
            stop.set()
            break
    t.join(timeout=5)
    if err:
        raise err[0]
    return ("done" if finished and not stop.is_set() else "stopped"), round(seconds, 2)


def resample_pcm16(pcm: bytes, src: int, dst: int) -> bytes:
    """Linear resampling of int16 mono PCM (only used when the engine changes mid-utterance)."""
    import array
    a = array.array("h")
    a.frombytes(pcm)
    if src == dst or not a:
        return pcm
    n = int(len(a) * dst / src)
    out = array.array("h", bytes(2 * n))
    step = (len(a) - 1) / max(1, n - 1)
    for i in range(n):
        pos = i * step
        j = int(pos)
        frac = pos - j
        nxt = a[j + 1] if j + 1 < len(a) else a[j]
        out[i] = int(a[j] + (nxt - a[j]) * frac)
    return out.tobytes()


def write_wav(path: str | Path, pcm: bytes, sample_rate: int) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        w.writeframes(pcm)
