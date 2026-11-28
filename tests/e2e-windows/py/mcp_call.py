"""Один вызов MCP-тула (или tools/list) модуля по stdio. Для Invoke-Mcp в PowerShell.

  python mcp_call.py --module va_brain --cwd modules/brain --tool health [--args-file a.json] [--timeout 120]
  python mcp_call.py --module va_voice --cwd modules/voice --list-tools

Запускать python из venv модуля. Печатает одну JSON-строку: {"ok": true, "result": ...} / {"ok": false, "error": ...}.
Ключи Brain в вывод не попадают: вызываются только тулы, которые их не возвращают.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from _kit import McpError, McpServer, emit


def vram_used() -> int | None:
    import subprocess
    try:
        o = subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                           capture_output=True, text=True, timeout=15)
        return int(o.stdout.strip().splitlines()[0]) if o.returncode == 0 and o.stdout.strip() else None
    except Exception:
        return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--module", required=True)
    ap.add_argument("--cwd", default=None)
    ap.add_argument("--tool", default="")
    ap.add_argument("--args-file", default=None)
    ap.add_argument("--list-tools", action="store_true")
    ap.add_argument("--script", default=None, help="JSON-файл: [{tool, args}, ...] — вызовы подряд в ОДНОЙ сессии сервера")
    ap.add_argument("--sample-vram", action="store_true", help="после каждого вызова записать memory.used из nvidia-smi")
    ap.add_argument("--timeout", type=float, default=120)
    ap.add_argument("--log", default=None)
    a = ap.parse_args()
    log = Path(a.log) if a.log else Path(".") / f"{a.module}.server.log"
    t0 = time.monotonic()
    try:
        srv = McpServer(sys.executable, a.module, {}, log, cwd=a.cwd)
    except Exception as e:  # не запустился процесс
        emit({"ok": False, "error": f"не стартовал {a.module}: {type(e).__name__}: {e}"})
        return 0
    try:
        started = time.monotonic() - t0
        if a.list_tools:
            res = srv.request("tools/list", {}, timeout=a.timeout)
            emit({"ok": True, "tools": [t.get("name") for t in res.get("tools", [])], "start_s": round(started, 2)})
            return 0
        if a.script:
            steps = json.loads(Path(a.script).read_text(encoding="utf-8"))
            out = []
            for st in steps:
                t1 = time.monotonic()
                row = {"tool": st["tool"]}
                try:
                    row["result"] = srv.call(st["tool"], st.get("args") or {}, timeout=st.get("timeout", a.timeout))
                    row["ok"] = True
                except McpError as e:
                    row["ok"] = False
                    row["error"] = str(e)
                row["seconds"] = round(time.monotonic() - t1, 2)
                if a.sample_vram:
                    row["vram_used_mib"] = vram_used()
                out.append(row)
            emit({"ok": True, "calls": out, "start_s": round(started, 2)})
            return 0
        args = {}
        if a.args_file:
            args = json.loads(Path(a.args_file).read_text(encoding="utf-8"))
        t1 = time.monotonic()
        res = srv.call(a.tool, args, timeout=a.timeout)
        emit({"ok": True, "result": res, "start_s": round(started, 2), "call_s": round(time.monotonic() - t1, 2)})
    except McpError as e:
        emit({"ok": False, "error": str(e)})
    except Exception as e:
        emit({"ok": False, "error": f"{type(e).__name__}: {e}"})
    finally:
        srv.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
