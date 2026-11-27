"""Create an MCP server with whatever high-level API the installed `mcp` SDK offers."""
from __future__ import annotations

import functools
import inspect
from collections.abc import Callable
from typing import Any

try:  # mcp >= 2: FastMCP was renamed to MCPServer
    from mcp.server.mcpserver import MCPServer as _Server
    from mcp.server.mcpserver.exceptions import ToolError
except ImportError:  # mcp 1.x
    from mcp.server.fastmcp import FastMCP as _Server  # type: ignore[no-redef]
    from mcp.server.fastmcp.exceptions import ToolError  # type: ignore[no-redef]

__all__ = ["Context", "ToolError", "create_server", "expose_errors", "health_payload"]


def create_server(name: str, instructions: str) -> Any:
    return _Server(name, instructions=instructions)


def expose_errors(*types: type[BaseException]) -> Callable:
    """Re-raise expected exceptions as ToolError so the client sees the message (SDK hides others)."""
    types = types or (Exception,)

    def wrap(fn: Callable) -> Callable:
        if inspect.iscoroutinefunction(fn):
            @functools.wraps(fn)
            async def a(*args: Any, **kwargs: Any) -> Any:
                try:
                    return await fn(*args, **kwargs)
                except ToolError:
                    raise
                except types as e:
                    raise ToolError(f"{type(e).__name__}: {e}") from e
            return a

        @functools.wraps(fn)
        def s(*args: Any, **kwargs: Any) -> Any:
            try:
                return fn(*args, **kwargs)
            except ToolError:
                raise
            except types as e:
                raise ToolError(f"{type(e).__name__}: {e}") from e
        return s

    return wrap


try:
    from mcp.server.mcpserver import Context
except ImportError:  # mcp 1.x
    from mcp.server.fastmcp import Context  # type: ignore[no-redef]


def rss_bytes() -> int:
    """Current resident set size of this process (Linux /proc; elsewhere peak RSS via resource, 0 if unknown)."""
    try:
        with open("/proc/self/statm", encoding="ascii") as f:
            import os
            return int(f.read().split()[1]) * os.sysconf("SC_PAGE_SIZE")
    except (OSError, ValueError, IndexError):
        pass
    try:
        import resource
        import sys
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return int(peak if sys.platform == "darwin" else peak * 1024)
    except Exception:  # noqa: BLE001  (Windows: no resource module)
        return 0


def health_payload(version: str, detail: str = "", ok: bool = True) -> dict[str, Any]:
    """Common `health` result (shared/contracts/common.json#/$defs/healthResult)."""
    return {"ok": ok, "version": version, "rss_bytes": rss_bytes(), "detail": detail}
