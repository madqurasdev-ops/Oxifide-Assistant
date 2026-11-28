#!/usr/bin/env python3
"""MCP contract check. Exit code 1 on any divergence.

Source of truth: shared/contracts/{common,voice,personality,brain,memory}.json (docs/ARCHITECTURE.md §7).

Static checks (always):
  * contract files are well-formed, $refs resolve, versions agree;
  * every tool named in ARCHITECTURE.md §7 is in the contract (implemented or planned), origin=§7/extension is honest;
  * generated mcp-contracts.json and host ContractNames.g.cs are up to date;
  * host/modules.json registers the contract modules (plus optional secondary processes such as voice-wake);
  * host call sites use CallAsync(ModuleNames.X, XTools.Y, …) with an implemented tool of the same module;
  * module sources emit only implemented events and never import another module;
  * the host test fake brain only exposes brain contract tools (+ test helpers).
Runtime checks (unless --static): start every module's MCP server (modules/<m>/.venv), compare tools/list
(names, input properties, required) with the contract, check serverInfo.name and call `health`.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile

import contractlib as cl
import gen_contracts


def list_tools(module: str) -> tuple[str, list[tuple[str, dict]], dict]:
    mdir = cl.ROOT / "modules" / module
    python = mdir / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not python.exists():
        raise FileNotFoundError(f"{python} not found — run scripts/setup_dev.sh")
    env = {**os.environ, "VA_DATA_DIR": tempfile.mkdtemp(prefix="va-contracts-")}
    for k in ("NVIDIA_API_KEY", "GEMINI_API_KEY", "OPENROUTER_API_KEY"):
        env.pop(k, None)
    proc = subprocess.Popen([str(python), "-m", f"va_{module}"], cwd=mdir, env=env, text=True,
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)

    def rpc(i: int, method: str, params: dict) -> dict:
        proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": i, "method": method, "params": params}) + "\n")
        proc.stdin.flush()
        while True:
            line = proc.stdout.readline()
            if not line:
                raise RuntimeError(f"{module}: server closed stdout")
            msg = json.loads(line)
            if msg.get("id") == i:
                if "error" in msg:
                    raise RuntimeError(f"{module}: {method}: {msg['error']}")
                return msg["result"]

    try:
        init = rpc(1, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                     "clientInfo": {"name": "contracts", "version": "0"}})
        proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")
        listed = rpc(2, "tools/list", {})["tools"]
        health = rpc(3, "tools/call", {"name": "health", "arguments": {}})
        return init["serverInfo"]["name"], [(t["name"], t.get("inputSchema") or {}) for t in listed], health
    finally:
        proc.stdin.close()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()


def main(argv: list[str]) -> int:
    static_only = "--static" in argv
    contracts = cl.load_all()
    errors: list[str] = []
    errors += cl.validate_files()
    errors += cl.check_architecture(contracts)
    if gen_contracts.main(["--check"]) != 0:
        errors.append("generated contract artifacts are stale (python3 scripts/gen_contracts.py)")
    errors += cl.check_module_registry()
    errors += cl.check_host_calls(contracts)
    errors += cl.check_module_sources(contracts)
    errors += cl.check_fake_brain(contracts)
    print(f"static checks: {'OK' if not errors else f'{len(errors)} problem(s)'}")

    if not static_only:
        for module in cl.MODULES:
            c = contracts[module]
            try:
                server, listed, health = list_tools(module)
            except Exception as e:  # noqa: BLE001
                errors.append(f"{module}: cannot start/list server: {e}")
                print(f"{module:12} {'?':15} ERROR  {e}")
                continue
            errs = cl.compare_server(module, c, server, listed)
            hs = health.get("structuredContent") or {}
            if health.get("isError") or not isinstance(hs.get("ok"), bool) or "version" not in hs:
                errs.append(f"{module}: health returned {json.dumps(health, ensure_ascii=False)[:200]}")
            errors += errs
            planned = sorted(cl.tools(c, "planned"))
            print(f"{module:12} {server:15} {'OK' if not errs else 'MISMATCH'}  tools={sorted(n for n, _ in listed)}"
                  + (f"  planned={planned}" if planned else "") + f"  health.ok={hs.get('ok')}")

    for e in errors:
        print("  ✗ " + e)
    print("contracts: " + ("OK" if not errors else f"FAILED ({len(errors)})"))
    return 0 if not errors else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
