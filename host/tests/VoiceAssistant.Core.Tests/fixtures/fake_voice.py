"""Fake Voice MCP server for the host chain test: `speak` appends the text to $FAKE_VOICE_LOG (no audio, no models)."""
import os

try:
    from mcp.server.mcpserver import MCPServer as Server
except ImportError:
    from mcp.server.fastmcp import FastMCP as Server

mcp = Server("fake-voice")


@mcp.tool(name="health")
def health() -> dict:
    return {"ok": True, "version": "fake", "rss_bytes": 0, "detail": "fake voice"}


@mcp.tool(name="speak")
def speak(text: str, voice: str | None = None, speed: float | None = None, interrupt: bool = False) -> dict:
    with open(os.environ["FAKE_VOICE_LOG"], "a", encoding="utf-8") as f:
        f.write(text.replace("\n", " ") + "\n")
    return {"utterance_id": "fake-1", "status": "done", "duration_s": 0.0}


if __name__ == "__main__":
    mcp.run()
