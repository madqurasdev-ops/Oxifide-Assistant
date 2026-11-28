"""Fake Brain MCP server for host integration tests (no network, no keys).

Exposes a subset of shared/contracts/brain.json (checked by scripts/check_contracts.py) + test helpers
emit/crash/freeze/env. complete: echoes the last message; with `tools` it first asks for one tool call
(planned `tool_calls` extension); "медленно" in the last message = slow request (for cancellation tests).
"""
import asyncio
import json
import os
import time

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


_running: dict[str, asyncio.Task] = {}


@mcp.tool(name="complete")
async def complete(messages: list[dict], system: str | None = None, temperature: float | None = None,
                   max_tokens: int | None = None, request_id: str | None = None,
                   tools: list[dict] | None = None) -> dict:
    msgs = ([{"role": "system", "content": system}] if system else []) + messages
    has_system = any(m["role"] == "system" for m in msgs)
    last = msgs[-1]["content"] if msgs else ""
    rid = request_id or "fake"
    if tools and not any(m["role"] == "tool" for m in msgs):
        user = next((m["content"] for m in reversed(msgs) if m["role"] == "user"), "")
        name = tools[0]["function"]["name"]
        return {"request_id": rid, "text": "", "provider": "fake", "model": "echo", "usage": None,
                "finish_reason": "tool_calls", "attempts": [],
                "tool_calls": [{"id": "call-1", "name": name, "arguments": json.dumps({"text": user})}]}
    if "медленно" in last:
        task = asyncio.ensure_future(asyncio.sleep(60))
        _running[rid] = task
        try:
            await task
        finally:
            _running.pop(rid, None)
    return {"request_id": rid, "text": f"echo: {last} (system={has_system}, n={len(msgs)})",
            "provider": "fake", "model": "echo", "usage": None, "finish_reason": "stop", "attempts": []}


@mcp.tool(name="complete.cancel")
def complete_cancel(request_id: str) -> dict:
    task = _running.get(request_id)
    if task is None:
        return {"cancelled": False}
    task.cancel()
    return {"cancelled": True}


@mcp.tool()
async def freeze(seconds: float = 30) -> dict:
    time.sleep(seconds)  # async def + blocking sleep = the event loop is blocked: the server stops answering ping
    return {"ok": True}


@mcp.tool()
def env(name: str) -> dict:
    return {"value": os.environ.get(name)}


@mcp.tool()
async def emit(ctx: Context, name: str) -> dict:
    await ctx.info(json.dumps({"event": name, "x": 1}))
    return {"ok": True}


@mcp.tool()
def crash() -> dict:
    os._exit(3)


if __name__ == "__main__":
    mcp.run()
