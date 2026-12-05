"""MCP server for the Voice module (stdio). Tool names/schemas: shared/contracts/voice.json.
Blocking audio work runs in worker threads."""
from __future__ import annotations

import json
import logging
import sys
from collections.abc import Callable
from typing import Any

import anyio
import anyio.from_thread
import anyio.to_thread

from . import __version__
from ._mcp_compat import Context, ToolError, create_server, expose_errors, health_payload
from .config import load_config
from .engine import Busy, VoiceEngine
from .lazy import MissingDependency

log = logging.getLogger("va_voice")
EXPECTED = (MissingDependency, FileNotFoundError, Busy, ValueError, KeyError, RuntimeError, OSError)
ALL = ["wake", "vad", "stt", "tts"]


def _emitter(ctx: Context | None) -> Callable[[str, dict[str, Any]], None]:
    """Event callback usable from a worker thread: sends MCP notifications/message with JSON {event, ...}."""
    def emit(event: str, data: dict[str, Any]) -> None:
        log.info("event %s %s", event, data)
        if ctx is None:
            return
        try:
            anyio.from_thread.run(ctx.info, json.dumps({"event": event, **data}, ensure_ascii=False))
        except Exception as e:  # never break audio work because of a notification
            log.debug("emit failed: %s", e)
    return emit


def is_no_microphone(exc: BaseException) -> bool:
    """sounddevice.PortAudioError (opening or reading the input stream), also when wrapped by our own code.
    Detected by type name so sounddevice is not imported here (it is an optional extra)."""
    seen: set[int] = set()
    e: BaseException | None = exc
    while e is not None and id(e) not in seen:
        seen.add(id(e))
        if type(e).__name__ == "PortAudioError":
            return True
        e = e.__cause__ or e.__context__
    return False


async def report_no_microphone(ctx: Context | None, exc: BaseException) -> ToolError:
    """notifications/voice/error {code: no_microphone} (voice.json) + a ToolError whose text starts with the code."""
    message = f"{type(exc).__name__}: {exc}"
    log.warning("no microphone: %s", message)
    if ctx is not None:
        try:
            await ctx.info(json.dumps({"event": "voice/error", "code": "no_microphone", "message": message}, ensure_ascii=False))
        except Exception as e:  # the tool error below still carries the code
            log.debug("emit voice/error failed: %s", e)
    return ToolError(f"no_microphone: {message}")


def create_app(engine: VoiceEngine | None = None) -> Any:
    eng = engine or VoiceEngine(load_config())
    mcp = create_server("va-voice", "Local voice I/O: wake-word (openWakeWord), STT (faster-whisper), TTS (Piper).")

    @mcp.tool(name="health")
    async def health() -> dict[str, Any]:
        """Liveness, version, RSS; detail = current activity and loaded components."""
        st = eng.status()
        loaded = ",".join(n for n, v in st["loaded"].items() if v) or "none"
        return health_payload(__version__, f"activity={st['activity']} loaded={loaded}")

    @mcp.tool(name="listen.start")
    @expose_errors(*EXPECTED)
    async def listen_start(ctx: Context, timeout_ms: int | None = None, language: str | None = None,
                           followup: bool = False, max_utterance_ms: int = 15000) -> dict[str, Any]:
        """Record one utterance until silence and transcribe it. followup=false: wait for the wake word first;
        followup=true: listen right away (follow-up window / push-to-talk)."""
        emit = _emitter(ctx)
        lang = None if language in (None, "", "auto") else language
        wake_timeout_s = timeout_ms / 1000 if timeout_ms else None
        try:
            return await anyio.to_thread.run_sync(
                lambda: eng.listen(not followup, wake_timeout_s, max_utterance_ms / 1000, emit, lang))
        except Exception as e:
            if is_no_microphone(e):
                raise await report_no_microphone(ctx, e) from e
            raise

    @mcp.tool(name="listen.stop")
    async def listen_stop() -> dict[str, Any]:
        """Abort a running listen.start."""
        return {"stopped": eng.cancel_listen()}

    @mcp.tool(name="transcribe")
    @expose_errors(*EXPECTED)
    async def transcribe(utterance_id: str | None = None, path: str | None = None,
                         language: str | None = None) -> dict[str, Any]:
        """STT for a recorded utterance (utterance_id) or, v1 extension, an audio file on disk (path)."""
        lang = None if language in (None, "", "auto") else language
        if utterance_id:
            res = await anyio.to_thread.run_sync(lambda: eng.transcribe_utterance(utterance_id, lang))
        elif path:
            res = {"utterance_id": None, **await anyio.to_thread.run_sync(lambda: eng.stt.transcribe(path, lang))}
        else:
            raise ValueError("transcribe needs utterance_id or path")
        return {"confidence": None, **res}

    @mcp.tool(name="speak")
    @expose_errors(*EXPECTED)
    async def speak(ctx: Context, text: str, voice: str | None = None, speed: float | None = None,
                    interrupt: bool = False) -> dict[str, Any]:
        """Synthesize and play text; returns when playback ends or speak.stop is called.
        interrupt=true stops current speech first. speed scales the tempo; voice is ignored in v1
        (engine from voice.toml / VA_TTS_ENGINE: XTTS-v2 clone or Piper fallback)."""
        if interrupt:
            eng.stop_speaking()
        emit = _emitter(ctx)
        return await anyio.to_thread.run_sync(lambda: eng.speak(text, emit, speed))

    @mcp.tool(name="speak.stop")
    async def speak_stop() -> dict[str, Any]:
        """Interrupt playback."""
        return {"stopped": eng.stop_speaking()}

    @mcp.tool(name="voice.list")
    async def voice_list() -> dict[str, Any]:
        """Local TTS voices (*.onnx + .onnx.json in the models dir)."""
        return {"voices": eng.voices()}

    @mcp.tool(name="models.status")
    async def models_status() -> dict[str, Any]:
        """Loaded components, current activity, config summary."""
        return eng.status()

    @mcp.tool(name="models.preload")
    @expose_errors(*EXPECTED)
    async def models_preload(ctx: Context, components: list[str] | None = None) -> dict[str, Any]:
        """Load models ahead of time: any of wake, vad, stt, tts (default: all)."""
        emit = _emitter(ctx)
        return await anyio.to_thread.run_sync(lambda: eng.preload(components or ALL, emit))

    @mcp.tool(name="models.unload")
    @expose_errors(*EXPECTED)
    async def models_unload(components: list[str] | None = None) -> dict[str, Any]:
        """Free model memory (default: all)."""
        return await anyio.to_thread.run_sync(lambda: eng.unload(components or ALL))

    @mcp.tool(name="speak.to_file")
    @expose_errors(*EXPECTED)
    async def speak_to_file(ctx: Context, text: str, path: str) -> dict[str, Any]:
        """TTS into a WAV file (no playback)."""
        emit = _emitter(ctx)
        return await anyio.to_thread.run_sync(lambda: eng.synthesize_to_file(text, path, emit))

    return mcp


def main() -> None:
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    create_app().run()


if __name__ == "__main__":
    main()
