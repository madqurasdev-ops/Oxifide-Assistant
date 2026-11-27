"""Fake Brain MCP server for host integration tests (no network, no keys)."""
import json
import os

try:
    from mcp.server.mcpserver import Context, MCPServer as Server
except ImportError:
    from mcp.server.fastmcp import Context, FastMCP as Server

mcp = Server("fake-brain")


@mcp.tool()
def chat(messages: list[dict], temperature: float | None = None, max_tokens: int | None = None) -> dict:
    has_system = any(m["role"] == "system" for m in messages)
    return {"text": f"echo: {messages[-1]['content']} (system={has_system}, n={len(messages)})",
            "provider": "fake", "model": "echo", "usage": None, "attempts": []}


@mcp.tool()
def summarize(messages: list[dict], instruction: str | None = None, max_words: int = 120,
              language: str | None = None) -> dict:
    return {"summary": f"{len(messages)} messages", "provider": "fake", "model": "echo"}


@mcp.tool()
async def emit(ctx: Context, name: str) -> dict:
    await ctx.info(json.dumps({"event": name, "x": 1}))
    return {"ok": True}


@mcp.tool()
def crash() -> dict:
    os._exit(3)


if __name__ == "__main__":
    mcp.run()
