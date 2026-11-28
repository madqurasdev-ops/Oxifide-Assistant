"""Fake Voice MCP server for the host chain test: `speak` appends the text to $FAKE_VOICE_LOG (no audio, no models)."""
import os

try:
    from mcp.server.mcpserver import MCPServer as Server
    from mcp.server.mcpserver.exceptions import ToolError
except ImportError:
    from mcp.server.fastmcp import FastMCP as Server
    from mcp.server.fastmcp.exceptions import ToolError

mcp = Server("fake-voice")


@mcp.tool(name="health")
def health() -> dict:
    return {"ok": True, "version": "fake", "rss_bytes": 0, "detail": "fake voice"}


@mcp.tool(name="speak")
def speak(text: str, voice: str | None = None, speed: float | None = None, interrupt: bool = False) -> dict:
    with open(os.environ["FAKE_VOICE_LOG"], "a", encoding="utf-8") as f:
        f.write(text.replace("\n", " ") + "\n")
    return {"utterance_id": "fake-1", "status": "done", "duration_s": 0.0}


@mcp.tool(name="listen.start")
def listen_start(followup: bool = False, timeout_ms: int | None = None, max_utterance_ms: int | None = None) -> dict:
    """$FAKE_MIC_FILE: "exposed" / "hidden" → the PortAudio error of a machine without an input device
    (exposed: the text reaches the host, like va_voice's expose_errors; hidden: the SDK hides it, because
    sounddevice.PortAudioError is not among va_voice EXPECTED). Anything else → the mic opened: wait for a wake
    word that never comes, like the real module."""
    import time
    path = os.environ.get("FAKE_MIC_FILE")
    mode = open(path, encoding="utf-8").read().strip() if path and os.path.exists(path) else "ok"
    if mode == "exposed":
        raise ToolError("PortAudioError: Error querying device -1")
    if mode == "hidden":
        raise RuntimeError("PortAudioError: Error querying device -1")
    time.sleep(120)
    return {"utterance_id": "x", "status": "timeout"}


if __name__ == "__main__":
    mcp.run()
