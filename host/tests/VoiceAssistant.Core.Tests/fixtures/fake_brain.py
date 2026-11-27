"""Fake Brain MCP server for host integration tests (no network, no keys).

Exposes a subset of shared/contracts/brain.json (checked by scripts/check_contracts.py) + test helpers emit/crash.
"""
import json
import os

try:
    from mcp.server.mcpserver import Context
    from mcp.server.mcpserver import MCPServer as Server
except ImportError:
    from mcp.server.fastmcp import Context
    from mcp.server.fastmcp import FastMCP as Server

mcp = Server("fake-brain")


@mcp.tool(name="health")
def health() -> dict:
    return {"ok": True, "version": "fake", "rss_bytes": 0, "detail": "fake brain"}


@mcp.tool(name="complete")
def complete(messages: list[dict], system: str | None = None, temperature: float | None = None,
             max_tokens: int | None = None, request_id: str | None = None) -> dict:
    msgs = ([{"role": "system", "content": system}] if system else []) + messages
    has_system = any(m["role"] == "system" for m in msgs)
    last = msgs[-1]["content"] if msgs else ""
    return {"request_id": request_id or "fake", "text": f"echo: {last} (system={has_system}, n={len(msgs)})",
            "provider": "fake", "model": "echo", "usage": None, "finish_reason": "stop", "attempts": []}


@mcp.tool()
async def emit(ctx: Context, name: str) -> dict:
    await ctx.info(json.dumps({"event": name, "x": 1}))
    return {"ok": True}


@mcp.tool()
def crash() -> dict:
    os._exit(3)


if __name__ == "__main__":
    mcp.run()
