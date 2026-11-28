"""Fake Music MCP server for host integration tests (subset of shared/contracts/music.json).

FAKE_MUSIC_PLAYING=1 → starts "playing". Every call is appended to FAKE_VOICE_JSONL (shared with fake_voice.py) so tests can
assert the order pause → speak → play.
"""
import json
import os

try:
    from mcp.server.mcpserver import MCPServer as Server
except ImportError:
    from mcp.server.fastmcp import FastMCP as Server

mcp = Server("va-music")
LOG = os.environ.get("FAKE_VOICE_JSONL")
state = {"status": "playing" if os.environ.get("FAKE_MUSIC_PLAYING") == "1" else "paused"}


def log(call: str) -> None:
    if LOG:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps({"call": call}, ensure_ascii=False) + "\n")


@mcp.tool(name="health")
def health() -> dict:
    return {"ok": True, "version": "fake", "rss_bytes": 0, "detail": "fake music", "backend": "stub"}


@mcp.tool(name="now_playing")
def now_playing() -> dict:
    log("music.now_playing")
    return {"status": state["status"], "track": None}


@mcp.tool(name="pause")
def pause() -> dict:
    log("music.pause")
    state["status"] = "paused"
    return {"ok": True, "supported": True, "backend": "stub", "status": "paused"}  # like the stub backend: no `accepted`


@mcp.tool(name="play")
def play(query: str | None = None, uri: str | None = None) -> dict:
    log("music.play")
    state["status"] = "playing"
    return {"ok": True, "supported": True, "backend": "stub", "status": "playing"}


if __name__ == "__main__":
    mcp.run()
