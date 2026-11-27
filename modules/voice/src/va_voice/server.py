"""MCP server for the Voice module (stdio). Blocking audio work runs in worker threads."""
from __future__ import annotations

import json
import logging
import sys
from collections.abc import Callable
from typing import Any

import anyio
import anyio.from_thread
import anyio.to_thread

from ._mcp_compat import Context, create_server, expose_errors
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


def create_app(engine: VoiceEngine | None = None) -> Any:
    eng = engine or VoiceEngine(load_config())
    mcp = create_server("va-voice", "Local voice I/O: wake-word (openWakeWord), STT (faster-whisper), TTS (Piper).")

    @mcp.tool()
    @expose_errors(*EXPECTED)
    async def listen(ctx: Context, wait_for_wake: bool = True, wake_timeout_s: float | None = None,
                     max_utterance_s: float = 15.0) -> dict[str, Any]:
        """Wait for the wake word (optional), record one utterance until silence, transcribe it."""
        emit = _emitter(ctx)
        return await anyio.to_thread.run_sync(lambda: eng.listen(wait_for_wake, wake_timeout_s, max_utterance_s, emit))

    @mcp.tool()
    async def cancel_listen() -> dict[str, Any]:
        """Abort a running listen()."""
        return {"cancelled": eng.cancel_listen()}

    @mcp.tool()
    @expose_errors(*EXPECTED)
    async def transcribe_file(path: str, language: str | None = None) -> dict[str, Any]:
        """Speech-to-text for an audio file."""
        return await anyio.to_thread.run_sync(lambda: eng.stt.transcribe(path, language))

    @mcp.tool()
    @expose_errors(*EXPECTED)
    async def speak(ctx: Context, text: str) -> dict[str, Any]:
        """Synthesize and play text; returns when playback ends or stop_speaking() is called."""
        emit = _emitter(ctx)
        return await anyio.to_thread.run_sync(lambda: eng.speak(text, emit))

    @mcp.tool()
    async def stop_speaking() -> dict[str, Any]:
        """Interrupt playback."""
        return {"stopped": eng.stop_speaking()}

    @mcp.tool()
    @expose_errors(*EXPECTED)
    async def synthesize_to_file(text: str, path: str) -> dict[str, Any]:
        """TTS into a WAV file."""
        return await anyio.to_thread.run_sync(lambda: eng.synthesize_to_file(text, path))

    @mcp.tool()
    @expose_errors(*EXPECTED)
    async def preload(components: list[str] | None = None) -> dict[str, Any]:
        """Load models ahead of time: any of wake, vad, stt, tts (default: all)."""
        return await anyio.to_thread.run_sync(lambda: eng.preload(components or ALL))

    @mcp.tool()
    @expose_errors(*EXPECTED)
    async def unload(components: list[str] | None = None) -> dict[str, Any]:
        """Free model memory (default: all)."""
        return await anyio.to_thread.run_sync(lambda: eng.unload(components or ALL))

    @mcp.tool()
    async def status() -> dict[str, Any]:
        """Loaded components, current activity, config summary."""
        return eng.status()

    return mcp


def main() -> None:
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    create_app().run()


if __name__ == "__main__":
    main()
