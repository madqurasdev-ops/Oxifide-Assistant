#!/usr/bin/env python3
"""Raw JSON-RPC smoke test of a module's MCP server over stdio (same wire protocol as the host).

Usage: smoke_mcp.py <python> <module> [tool json_args]...
Example: smoke_mcp.py modules/brain/.venv/bin/python va_brain list_providers '{}'
"""
import json
import subprocess
import sys
import time


def main() -> int:
    python, module, *calls = sys.argv[1:]
    proc = subprocess.Popen([python, "-m", module], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, bufsize=1)
    next_id = 0

    def request(method: str, params: dict | None = None) -> dict:
        nonlocal next_id
        next_id += 1
        proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": next_id, "method": method, "params": params or {}}) + "\n")
        proc.stdin.flush()
        while True:
            line = proc.stdout.readline()
            if not line:
                raise RuntimeError("server closed stdout:\n" + proc.stderr.read())
            msg = json.loads(line)
            if msg.get("id") == next_id:
                if "error" in msg:
                    raise RuntimeError(f"{method}: {msg['error']}")
                return msg["result"]

    t0 = time.monotonic()
    init = request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                  "clientInfo": {"name": "smoke", "version": "0"}})
    proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")
    proc.stdin.flush()
    print(f"initialize: {init['serverInfo']} protocol={init['protocolVersion']} ({time.monotonic() - t0:.2f}s)")
    tools = request("tools/list")["tools"]
    print("tools:", ", ".join(t["name"] for t in tools))
    for name, args in zip(calls[::2], calls[1::2], strict=False):
        res = request("tools/call", {"name": name, "arguments": json.loads(args)})
        body = res.get("structuredContent") or res.get("content")
        print(f"call {name}: isError={res.get('isError', False)} -> {json.dumps(body, ensure_ascii=False)[:400]}")
    proc.stdin.close()
    proc.wait(timeout=10)
    return 0


if __name__ == "__main__":
    sys.exit(main())
