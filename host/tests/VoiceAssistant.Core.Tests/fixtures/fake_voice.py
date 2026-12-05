"""Fake Voice MCP server for host integration tests: no microphone, no models.

Implements the part of shared/contracts/voice.json the pipeline uses. listen.start(followup=false) emits
voice/wake + voice/vad and returns FAKE_TRANSCRIPT once; later calls block until listen.stop (like waiting for a
wake word that never comes). Every call is appended to FAKE_VOICE_JSONL (one JSON line) for assertions.
FAKE_VOICE_LOG (ChainTests): only the spoken text of each `speak`, one plain line per call.
"""
import asyncio
import json
import os

try:
    from mcp.server.mcpserver import Context
    from mcp.server.mcpserver import MCPServer as Server
    from mcp.server.mcpserver.exceptions import ToolError
except ImportError:
    from mcp.server.fastmcp import Context
    from mcp.server.fastmcp import FastMCP as Server
    from mcp.server.fastmcp.exceptions import ToolError

mcp = Server("va-voice")
LOG = os.environ.get("FAKE_VOICE_JSONL")
SPEAK_LOG = os.environ.get("FAKE_VOICE_LOG")
state = {"transcripts": [t for t in os.environ.get("FAKE_TRANSCRIPT", "привет").split("|") if t], "stop": asyncio.Event()}


def log(call: str, **kw) -> None:
    if LOG:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps({"call": call, **kw}, ensure_ascii=False) + "\n")


async def event(ctx: Context, name: str, **data) -> None:
    await ctx.info(json.dumps({"event": name, **data}, ensure_ascii=False))


@mcp.tool(name="health")
def health() -> dict:
    return {"ok": True, "version": "fake", "rss_bytes": 0, "detail": "fake voice"}


@mcp.tool(name="transcribe")
def transcribe(utterance_id: str | None = None, path: str | None = None, language: str | None = None) -> dict:
    """Heavy STT: the wake process only sent utterance_id; audio stays in the module."""
    log("transcribe", utterance_id=utterance_id, path=path)
    return {"utterance_id": utterance_id, "text": "включи музыку", "language": language or "ru",
            "confidence": 0.99, "duration_s": 1.0}


@mcp.tool(name="listen.start")
async def listen_start(ctx: Context, timeout_ms: int | None = None, language: str | None = None,
                       followup: bool = False, max_utterance_ms: int = 15000) -> dict:
    log("listen.start", followup=followup)
    # $FAKE_MIC_FILE (ChainTests): "exposed" / "hidden" → the PortAudio error of a machine without an input device
    # (exposed: ToolError text reaches the host; hidden: the SDK hides a RuntimeError). Anything else → the mic opened:
    # wait for a wake word that never comes (until listen.stop), like the real module.
    mic = os.environ.get("FAKE_MIC_FILE")
    if mic:
        mode = open(mic, encoding="utf-8").read().strip() if os.path.exists(mic) else "ok"
        if mode == "exposed":
            raise ToolError("PortAudioError: Error querying device -1")
        if mode == "coded":  # current va_voice: voice/error {code: no_microphone} + coded ToolError
            await event(ctx, "voice/error", code="no_microphone", message="PortAudioError: Error querying device -1")
            raise ToolError("no_microphone: PortAudioError: Error querying device -1")
        if mode == "hidden":
            raise RuntimeError("PortAudioError: Error querying device -1")
        state["stop"].clear()
        await state["stop"].wait()
        return {"utterance_id": "x", "status": "cancelled", "wake_word": None, "text": "", "language": None,
                "duration_s": 0.0}
    if not state["transcripts"]:
        state["stop"].clear()
        await state["stop"].wait()
        return {"utterance_id": "u0", "status": "cancelled", "wake_word": None, "text": "", "language": None,
                "duration_s": 0.0}
    text = state["transcripts"].pop(0)
    if not followup:
        await event(ctx, "voice/wake", phrase="hey_jarvis", score=0.9)
    await event(ctx, "voice/vad", state="speech", utterance_id="u1")
    await event(ctx, "voice/vad", state="silence", utterance_id="u1", duration_s=1.0)
    await event(ctx, "voice/final_transcript", utterance_id="u1", text=text)
    return {"utterance_id": "u1", "status": "ok", "wake_word": None if followup else "hey_jarvis", "text": text,
            "language": "ru", "duration_s": 1.0}


@mcp.tool(name="listen.stop")
def listen_stop() -> dict:
    log("listen.stop")
    state["stop"].set()
    return {"stopped": True}


@mcp.tool(name="speak")
async def speak(ctx: Context, text: str, voice: str | None = None, speed: float | None = None,
                interrupt: bool = False) -> dict:
    log("speak", text=text)
    if SPEAK_LOG:
        with open(SPEAK_LOG, "a", encoding="utf-8") as f:
            f.write(text.replace("\n", " ") + "\n")
    await event(ctx, "voice/tts_audio_start", utterance_id="s1")
    await event(ctx, "voice/tts_audio_end", utterance_id="s1", status="done")
    return {"utterance_id": "s1", "status": "done", "duration_s": 0.1}


@mcp.tool(name="speak.stop")
def speak_stop() -> dict:
    log("speak.stop")
    return {"stopped": False}


@mcp.tool()
def env(name: str) -> dict:
    return {"value": os.environ.get(name)}


@mcp.tool(name="models.preload")
def models_preload(components: list[str] | None = None) -> dict:
    log("models.preload", components=components)
    return {"activity": "idle", "loaded": {c: True for c in components or []}}


if __name__ == "__main__":
    mcp.run()
