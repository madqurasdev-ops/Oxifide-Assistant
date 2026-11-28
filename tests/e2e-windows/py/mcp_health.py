"""E07-01: health каждого модуля из host/modules.json (initialize -> tools/list -> tools/call health).

  python mcp_health.py --repo <RepoRoot> [--timeout 60]
Запускает каждый модуль его собственным venv (modules/<m>/.venv). Нет venv -> модуль в списке missing.
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from _kit import McpServer, emit, load_jsonc


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True)
    ap.add_argument("--timeout", type=float, default=60)
    ap.add_argument("--log-dir", default=".")
    a = ap.parse_args()
    repo = Path(a.repo)
    reg = load_jsonc(repo / "host" / "modules.json")
    rows = []
    win = sys.platform == "win32"
    for m in reg.get("modules", []):
        name = m["name"]
        wd = (repo / "host" / m.get("workingDirectory", ".")).resolve()
        cmd = m.get("commandWindows") if win and m.get("commandWindows") else m.get("command", "python")
        py = (wd / cmd) if ("/" in cmd or "\\" in cmd) else Path(cmd)
        row = {"module": name, "idle_timeout_s": m.get("idleTimeoutSeconds")}
        if ("/" in cmd or "\\" in cmd) and not py.exists():
            row.update(status="missing", detail=f"нет интерпретатора {py}")
            rows.append(row)
            continue
        t0 = time.monotonic()
        try:
            srv = McpServer(str(py), m["args"][1] if len(m.get("args", [])) > 1 and m["args"][0] == "-m" else name,
                            {}, Path(a.log_dir) / f"health-{name}.server.log", cwd=str(wd))
        except Exception as e:
            row.update(status="fail", detail=f"не стартовал: {type(e).__name__}: {e}")
            rows.append(row)
            continue
        try:
            tools = [t.get("name") for t in srv.request("tools/list", {}, timeout=a.timeout).get("tools", [])]
            h = srv.call("health", {}, timeout=a.timeout)
            ok = h.get("ok", True) is not False
            row.update(status="pass" if ok else "fail", tools=len(tools), seconds=round(time.monotonic() - t0, 2),
                       version=h.get("version"), rss_mib=round((h.get("rss_bytes") or 0) / 1048576, 1) or None,
                       detail=str(h.get("detail") or "")[:200])
        except Exception as e:
            row.update(status="fail", detail=f"{type(e).__name__}: {e}")
        finally:
            srv.close()
        rows.append(row)
    emit({"ok": True, "modules": rows})
    return 0


if __name__ == "__main__":
    sys.exit(main())
