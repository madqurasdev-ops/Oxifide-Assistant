"""voice-wake: the always-on «Артём» process. Light by design: stdlib-only MCP over stdio (no `mcp`/pydantic,
no torch/numpy for the default Vosk engine), one mic stream, one wake engine.

Flow: listening -> keyword -> event ``voice/wake`` {ts, phrase, score, utterance_id} -> (capture_followup) record the
command until silence -> WAV hand-off file (utterances.py) + event ``voice/vad`` {state: "silence", utterance_id,
duration_s} (duration_s = 0: nothing said) -> paused until the host re-arms with ``wake.set_enabled(true)`` (so the
assistant's own TTS never re-triggers it and only one process holds the mic during a turn). The host then calls
``transcribe(utterance_id)`` on the heavy voice process.

Contract: shared/contracts/voice.json, process "voice-wake": tools health, wake.set_enabled, wake.set_phrase,
wake.status (status "planned" in contract v1.0 — flipping them to implemented + a host/modules.json entry is the
docking step, see docs/WAKE-ARTEM.md). Only implemented events are emitted (voice/wake, voice/vad); errors go to
stderr and wake.status.error (voice/error is still "planned"). Events: notifications/message, data = {"event": ...}.
Run: python -m va_voice.wake_server  (env: VOICE_CONFIG, VA_MODELS_DIR, VA_WAKE_ENGINE, VA_WAKE_MODEL,
VOICE_AUDIO_BACKEND=null|file:<wav>).
"""
from __future__ import annotations

import json
import logging
import os
import sys
import threading
import time
import uuid
import wave
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from . import __version__
from .audio import BLOCK_BYTES, NullMic, build_audio
from .config import SAMPLE_RATE, VoiceConfig, load_config
from .segmenter import SegState, UtteranceSegmenter
from .utterances import save_utterance
from .vad import EnergyVad, build_vad
from .wake_engines import Hit, build_spotter

log = logging.getLogger("va_voice.wake_server")
PROTOCOL_VERSION = "2025-06-18"
SERVER_NAME = "va-voice-wake"
FRAME_MS = 20
FRAME_BYTES = SAMPLE_RATE * FRAME_MS // 1000 * 2
Emit = Callable[[str, dict[str, Any]], None]


def apply_env(cfg: VoiceConfig) -> VoiceConfig:
    """VA_WAKE_ENGINE / VA_WAKE_MODEL (path or dir name in models dir for the active engine)."""
    w = cfg.wake
    if engine := os.environ.get("VA_WAKE_ENGINE"):
        w.engine = engine
        w.threshold = None
        w.__post_init__()
    if model := os.environ.get("VA_WAKE_MODEL"):
        if w.engine == "vosk":
            w.vosk_model = model
        elif w.engine == "sherpa":
            w.sherpa_model = model
        else:
            w.models = [model]
    return cfg


class FileMic:
    """Plays a WAV file (16 kHz mono s16) in real time, then silence: for tests and RAM measurements."""

    def __init__(self, path: str, realtime: bool = True):
        with wave.open(path, "rb") as f:
            if (f.getframerate(), f.getnchannels(), f.getsampwidth()) != (SAMPLE_RATE, 1, 2):
                raise ValueError(f"{path}: need 16 kHz mono 16-bit WAV")
            self._data = f.readframes(f.getnframes())
        self._pos, self._realtime = 0, realtime

    def __enter__(self) -> "FileMic":
        return self

    def __exit__(self, *exc: Any) -> None:
        pass

    def read(self, timeout: float = 1.0) -> bytes | None:
        if self._realtime:
            time.sleep(BLOCK_BYTES / 2 / SAMPLE_RATE)
        block = self._data[self._pos:self._pos + BLOCK_BYTES]
        self._pos += BLOCK_BYTES
        return block.ljust(BLOCK_BYTES, b"\0")


def mic_factory(cfg: VoiceConfig) -> Callable[[], Any]:
    backend = os.environ.get("VOICE_AUDIO_BACKEND") or cfg.audio.backend
    if backend.startswith("file:"):
        path = backend[5:]
        return lambda: FileMic(path)
    if backend == "null":
        return NullMic
    factory, _speaker = build_audio(cfg.audio)
    return factory


class WakeService:
    def __init__(self, cfg: VoiceConfig, emit: Emit, mic: Callable[[], Any] | None = None,
                 spotter_factory: Callable[[VoiceConfig], Any] = build_spotter):
        self.cfg = cfg
        self.emit = emit
        self._mic_factory = mic or mic_factory(cfg)
        self._spotter_factory = spotter_factory
        self._spotter: Any = None
        self._lock = threading.Lock()
        self._armed = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.state = "off"  # off | listening | capturing | paused | error
        self.error: str | None = None
        self.detections = 0

    # --- control ---
    def spotter(self) -> Any:
        with self._lock:
            if self._spotter is None:
                self._spotter = self._spotter_factory(self.cfg)
            return self._spotter

    def set_enabled(self, enabled: bool) -> dict[str, Any]:
        if enabled:
            try:
                self.spotter()  # fail fast with a clear message (missing package/model)
            except Exception as e:
                self.state, self.error = "error", f"{type(e).__name__}: {e}"
                log.error("wake engine not available: %s", self.error)
                raise
            self.error = None
            self._armed.set()
            if self._thread is None or not self._thread.is_alive():
                self._stop.clear()
                self._thread = threading.Thread(target=self._run, name="wake-loop", daemon=True)
                self._thread.start()
        else:
            self._armed.clear()
            self._stop.set()
        return {"enabled": enabled}

    def set_phrase(self, phrase: str) -> dict[str, Any]:
        words = [w.strip().lower() for w in phrase.replace(",", " ").split() if w.strip()]
        if not words or self.cfg.wake.engine == "openwakeword":
            return {"phrase": self.cfg.wake.phrase, "supported": False}
        was_armed = self._armed.is_set()
        self.cfg.wake.keywords = words
        with self._lock:
            self._spotter = None  # rebuilt with the new grammar/keywords on next use
        if was_armed:
            self.set_enabled(False)
            self._wait_stopped()
            self.set_enabled(True)
        return {"phrase": self.cfg.wake.phrase, "supported": True}

    def _wait_stopped(self, timeout: float = 3.0) -> None:
        if self._thread is not None:
            self._thread.join(timeout)

    def status(self) -> dict[str, Any]:
        w = self.cfg.wake
        return {"enabled": self._armed.is_set() or self.state in ("capturing", "paused"),
                "listening": self.state == "listening", "state": self.state, "engine": w.engine,
                "phrase": w.phrase, "threshold": w.threshold, "model": w.model,
                "model_loaded": self._spotter is not None, "detections": self.detections, "error": self.error,
                "capture_followup": w.capture_followup}

    def shutdown(self) -> None:
        self._stop.set()
        self._armed.clear()
        self._wait_stopped()

    # --- loop ---
    def _run(self) -> None:
        try:
            while not self._stop.is_set():
                if not self._armed.wait(timeout=0.2):
                    continue
                self._listen_once()
        except Exception as e:  # mic gone, engine crash: report and stop; host decides (restart / re-arm)
            log.exception("wake loop failed")
            self.state, self.error = "error", f"{type(e).__name__}: {e}"
        finally:
            if self.state != "error":
                self.state = "off"

    def _listen_once(self) -> None:
        spotter = self.spotter()
        spotter.reset()
        with self._mic_factory() as mic:
            self.state = "listening"
            hit: Hit | None = None
            while self._armed.is_set() and not self._stop.is_set():
                block = mic.read(timeout=0.5)
                if block and (hit := spotter.process(block)):
                    break
            if hit is None:
                return
            self.detections += 1
            self._armed.clear()  # one-shot: host re-arms after the turn
            utterance_id = uuid.uuid4().hex
            self.emit("voice/wake", {"ts": datetime.now(UTC).isoformat(timespec="milliseconds"),
                                     "phrase": hit.phrase, "score": hit.score, "utterance_id": utterance_id})
            if self.cfg.wake.capture_followup:
                self.state = "capturing"
                self._capture(mic, hit.tail, utterance_id)
        self.state = "paused"

    def _capture(self, mic: Any, tail: bytes, utterance_id: str) -> None:
        v = self.cfg.vad
        try:
            vad = build_vad(v)
        except Exception:  # webrtcvad not installed: the energy VAD needs no packages
            vad = EnergyVad(v.energy_threshold)
        seg = UtteranceSegmenter(FRAME_MS, v.silence_ms, v.min_speech_ms, v.pre_roll_ms,
                                 self.cfg.wake.followup_timeout_s, max_utterance_s=15.0)

        def feed(buf: bytes) -> None:
            for i in range(0, len(buf) - FRAME_BYTES + 1, FRAME_BYTES):
                seg.feed(buf[i:i + FRAME_BYTES], vad.is_speech(buf[i:i + FRAME_BYTES]))
                if seg.finished:
                    return

        feed(tail)
        while not seg.finished and not self._stop.is_set():
            block = mic.read(timeout=0.5)
            if block:
                feed(block)
        if seg.state is SegState.NO_SPEECH or not seg.audio():
            self.emit("voice/vad", {"state": "silence", "utterance_id": utterance_id, "duration_s": 0.0})
            return
        save_utterance(utterance_id, seg.audio(), SAMPLE_RATE)
        self.emit("voice/vad", {"state": "silence", "utterance_id": utterance_id,
                                "duration_s": round(seg.duration_s, 2)})


def rss_bytes() -> int:
    """Resident set size without psutil: /proc on Linux, GetProcessMemoryInfo on Windows; 0 if unknown."""
    try:
        with open("/proc/self/statm", encoding="ascii") as f:
            return int(f.read().split()[1]) * os.sysconf("SC_PAGE_SIZE")
    except (OSError, ValueError, IndexError, AttributeError):
        pass
    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes

            class Counters(ctypes.Structure):
                _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                            *[(n, ctypes.c_size_t) for n in ("PeakWorkingSetSize", "WorkingSetSize",
                              "QuotaPeakPagedPoolUsage", "QuotaPagedPoolUsage", "QuotaPeakNonPagedPoolUsage",
                              "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage")]]
            c = Counters()
            c.cb = ctypes.sizeof(c)
            proc = ctypes.windll.kernel32.GetCurrentProcess()
            if ctypes.windll.psapi.GetProcessMemoryInfo(proc, ctypes.byref(c), c.cb):
                return int(c.WorkingSetSize)
        except Exception:  # noqa: BLE001
            pass
    return 0


class StdioMcpServer:
    """Minimal MCP (JSON-RPC 2.0, newline-delimited) server: initialize, ping, tools/list, tools/call."""

    TOOLS = [
        {"name": "health", "description": "Liveness check.", "inputSchema": {"type": "object", "properties": {}}},
        {"name": "wake.set_enabled", "description": "Enable (arm / re-arm after a detection) or disable the "
         "always-on wake word.", "inputSchema": {"type": "object", "properties": {"enabled": {"type": "boolean"}},
                                                 "required": ["enabled"]}},
        {"name": "wake.set_phrase", "description": "Change the wake phrase (keywords for vosk/sherpa).",
         "inputSchema": {"type": "object", "properties": {"phrase": {"type": "string"}}, "required": ["phrase"]}},
        {"name": "wake.status", "description": "Wake-word status.",
         "inputSchema": {"type": "object", "properties": {}}},
    ]

    def __init__(self, stdin: Any = None, stdout: Any = None):
        self._in = stdin or sys.stdin
        self._out = stdout or sys.stdout
        self._wlock = threading.Lock()
        self.service: WakeService | None = None

    def send(self, msg: dict[str, Any]) -> None:
        line = json.dumps(msg, ensure_ascii=False)
        with self._wlock:
            self._out.write(line + "\n")
            self._out.flush()

    def emit(self, event: str, data: dict[str, Any]) -> None:
        log.info("event %s %s", event, data)
        self.send({"jsonrpc": "2.0", "method": "notifications/message",
                   "params": {"level": "info", "logger": SERVER_NAME,
                              "data": json.dumps({"event": event, **data}, ensure_ascii=False)}})

    def call_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        svc = self.service
        assert svc is not None
        if name == "health":
            st = svc.status()
            detail = f"engine={st['engine']} state={st['state']}" + (f" error={st['error']}" if st["error"] else "")
            return {"ok": st["state"] != "error", "version": __version__, "rss_bytes": rss_bytes(), "detail": detail}
        if name == "wake.set_enabled":
            return svc.set_enabled(bool(args["enabled"]))
        if name == "wake.set_phrase":
            return svc.set_phrase(str(args["phrase"]))
        if name == "wake.status":
            return svc.status()
        raise KeyError(f"Unknown tool: {name}")

    def handle(self, msg: dict[str, Any]) -> dict[str, Any] | None:
        method, mid = msg.get("method"), msg.get("id")
        if mid is None:  # notification (initialized, cancelled, ...)
            return None
        if method == "initialize":
            result: Any = {"protocolVersion": msg.get("params", {}).get("protocolVersion", PROTOCOL_VERSION),
                           "capabilities": {"tools": {}, "logging": {}},
                           "serverInfo": {"name": SERVER_NAME, "version": __version__},
                           "instructions": "Always-on wake word «Артём»; events voice/wake, voice/vad."}
        elif method == "ping":
            result = {}
        elif method == "tools/list":
            result = {"tools": self.TOOLS}
        elif method == "logging/setLevel":
            result = {}
        elif method == "tools/call":
            p = msg.get("params", {})
            try:
                out = self.call_tool(p.get("name", ""), p.get("arguments") or {})
                result = {"content": [{"type": "text", "text": json.dumps(out, ensure_ascii=False)}],
                          "structuredContent": out, "isError": False}
            except Exception as e:  # tool errors are results, not protocol errors
                text = f"{type(e).__name__}: {e}"
                result = {"content": [{"type": "text", "text": text}], "isError": True}
        else:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"Method not found: {method}"}}
        return {"jsonrpc": "2.0", "id": mid, "result": result}

    def serve(self, service: WakeService) -> None:
        self.service = service
        for line in self._in:
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                self.send({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}})
                continue
            if (reply := self.handle(msg)) is not None:
                self.send(reply)
        service.shutdown()  # stdin closed: host is gone or stopped us


def main() -> None:
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    # stdout is the protocol channel: make sure nothing else (native libs, prints) writes to it
    sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    sys.stdin.reconfigure(encoding="utf-8")
    cfg = apply_env(load_config())
    server = StdioMcpServer()
    service = WakeService(cfg, server.emit)
    if cfg.wake.enabled_on_start:
        try:
            service.set_enabled(True)
        except Exception as e:  # keep serving: status/error is visible to the host, it can retry later
            log.error("wake not started: %s", e)
    server.serve(service)


if __name__ == "__main__":
    main()
