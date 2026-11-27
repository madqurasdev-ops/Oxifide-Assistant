#!/usr/bin/env python3
"""Start every module's MCP server and compare its tools/list with shared/contracts/mcp-contracts.json."""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PACKAGES = {"brain": "va_brain", "personality": "va_personality", "voice": "va_voice"}


def list_tools(module: str) -> tuple[str, set[str]]:
    mdir = ROOT / "modules" / module
    python = mdir / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    env = {**os.environ, "VA_DATA_DIR": tempfile.mkdtemp(prefix="va-contracts-")}
    proc = subprocess.Popen([str(python), "-m", PACKAGES[module]], cwd=mdir, env=env, text=True,
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)

    def rpc(i: int, method: str, params: dict) -> dict:
        proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": i, "method": method, "params": params}) + "\n")
        proc.stdin.flush()
        while True:
            msg = json.loads(proc.stdout.readline())
            if msg.get("id") == i:
                return msg["result"]

    try:
        init = rpc(1, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                     "clientInfo": {"name": "contracts", "version": "0"}})
        proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")
        tools = {t["name"] for t in rpc(2, "tools/list", {})["tools"]}
        return init["serverInfo"]["name"], tools
    finally:
        proc.stdin.close()
        proc.wait(timeout=10)


def main() -> int:
    contracts = json.loads((ROOT / "shared/contracts/mcp-contracts.json").read_text(encoding="utf-8"))["modules"]
    ok = True
    for module, spec in contracts.items():
        server, tools = list_tools(module)
        expected = set(spec["tools"])
        status = "OK" if (server == spec["serverName"] and tools == expected) else "MISMATCH"
        ok &= status == "OK"
        print(f"{module:12} {server:15} {status}  tools={sorted(tools)}")
        if tools != expected:
            print(f"   missing in server: {sorted(expected - tools)}; not in contract: {sorted(tools - expected)}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
