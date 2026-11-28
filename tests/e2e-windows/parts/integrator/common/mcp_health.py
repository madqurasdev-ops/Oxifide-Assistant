#!/usr/bin/env python3
"""Generic MCP stdio session for the integrator e2e kit (stdlib only, Python 3.11, Windows + Linux).

Starts `<python> -m <module>`, does initialize -> notifications/initialized -> tools/list, then runs a list of steps
(default: one `health` call) and prints/writes ONE JSON document. Used for E07.01 (health of every module),
E07.02 (voice models.preload/unload + RSS), E07.05 (music status/pause/play), E01 (nothing; torch_check.py there).

Usage:
  mcp_health.py --python PY --module va_music [--cwd DIR] [--env K=V ...] [--steps JSON|@file] [--out FILE]
                [--startup-timeout 120] [--call-timeout 60]

Steps (JSON list):
  {"op":"call","tool":"health","args":{},"label":"health","timeout":30,"expect_ok_field":true}
  {"op":"sleep","seconds":2}
  {"op":"rss","label":"after-load"}                 # OS-level RSS/WorkingSet of the server process (MB)
A tool result counts as failed when isError=true or (expect_ok_field and structured result has ok=false).

Exit code: 0 all steps ok; 1 some step failed; 2 server did not start / initialize failed.
No secrets are read or printed: only the env passed with --env reaches the server.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import threading
import time
from typing import Any


def os_rss_mb(pid: int) -> dict[str, float | None]:
    """Working set / private bytes of one process in MB (no psutil)."""
    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes

            class PMC(ctypes.Structure):
                _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                            ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                            ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t),
                            ("PrivateUsage", ctypes.c_size_t)]

            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            psapi = ctypes.WinDLL("psapi", use_last_error=True)
            k32.OpenProcess.restype = wintypes.HANDLE
            h = k32.OpenProcess(0x1000 | 0x0010, False, pid)  # QUERY_LIMITED_INFORMATION | VM_READ
            if not h:
                return {"working_set_mb": None, "private_mb": None}
            try:
                pmc = PMC()
                pmc.cb = ctypes.sizeof(PMC)
                if not psapi.GetProcessMemoryInfo(h, ctypes.byref(pmc), pmc.cb):
                    return {"working_set_mb": None, "private_mb": None}
                return {"working_set_mb": round(pmc.WorkingSetSize / 1048576, 1),
                        "private_mb": round(pmc.PrivateUsage / 1048576, 1)}
            finally:
                k32.CloseHandle(h)
        except Exception:
            return {"working_set_mb": None, "private_mb": None}
    try:
        with open(f"/proc/{pid}/status", encoding="ascii", errors="replace") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    mb = round(int(line.split()[1]) / 1024, 1)
                    return {"working_set_mb": mb, "private_mb": None}
    except OSError:
        pass
    return {"working_set_mb": None, "private_mb": None}


class Session:
    def __init__(self, python: str, module: str, cwd: str | None, env: dict[str, str]):
        full = dict(os.environ)
        full.update(env)
        full.setdefault("PYTHONIOENCODING", "utf-8")
        full.setdefault("PYTHONUTF8", "1")
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
        self.proc = subprocess.Popen([python, "-m", module], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, env=full, cwd=cwd or None, creationflags=flags)
        self._id = 0
        self._send_lock = threading.Lock()
        self._cv = threading.Condition()
        self._replies: dict[int, dict[str, Any]] = {}
        self._closed = False
        self.stderr_tail = ""
        self.notifications: list[dict[str, Any]] = []
        threading.Thread(target=self._read_out, daemon=True).start()
        threading.Thread(target=self._read_err, daemon=True).start()

    @property
    def pid(self) -> int:
        return self.proc.pid

    def _read_out(self) -> None:
        assert self.proc.stdout is not None
        for raw in self.proc.stdout:
            try:
                msg = json.loads(raw.decode("utf-8", errors="replace"))
            except ValueError:
                continue
            with self._cv:
                if isinstance(msg, dict) and "id" in msg and ("result" in msg or "error" in msg):
                    self._replies[int(msg["id"])] = msg
                elif isinstance(msg, dict) and len(self.notifications) < 200:
                    self.notifications.append(msg)
                self._cv.notify_all()
        with self._cv:
            self._closed = True
            self._cv.notify_all()

    def _read_err(self) -> None:
        assert self.proc.stderr is not None
        for raw in self.proc.stderr:
            self.stderr_tail = (self.stderr_tail + raw.decode("utf-8", errors="replace"))[-4000:]

    def _send(self, msg: dict[str, Any]) -> None:
        data = (json.dumps(msg, ensure_ascii=False) + "\n").encode("utf-8")
        with self._send_lock:
            assert self.proc.stdin is not None
            self.proc.stdin.write(data)
            self.proc.stdin.flush()

    def request(self, method: str, params: dict[str, Any] | None, timeout: float) -> dict[str, Any]:
        self._id += 1
        rid = self._id
        self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}})
        deadline = time.monotonic() + timeout
        with self._cv:
            while rid not in self._replies:
                if self._closed:
                    raise RuntimeError("server closed stdout (process exited, code %s)" % self.proc.poll())
                left = deadline - time.monotonic()
                if left <= 0:
                    raise TimeoutError(f"{method}: no reply in {timeout:.0f}s")
                self._cv.wait(min(left, 0.5))
            msg = self._replies.pop(rid)
        if "error" in msg:
            raise RuntimeError(f"{method}: {json.dumps(msg['error'], ensure_ascii=False)}")
        return msg["result"]

    def notify(self, method: str) -> None:
        self._send({"jsonrpc": "2.0", "method": method})

    def close(self) -> None:
        try:
            if self.proc.stdin:
                self.proc.stdin.close()
        except OSError:
            pass
        try:
            self.proc.wait(timeout=8)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass


def tool_payload(res: dict[str, Any]) -> Any:
    sc = res.get("structuredContent")
    if sc is not None:
        return sc
    for item in res.get("content") or []:
        if item.get("type") == "text":
            try:
                return json.loads(item.get("text", ""))
            except ValueError:
                return {"text": item.get("text", "")}
    return None


def run(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    env: dict[str, str] = {}
    for kv in args.env or []:
        k, _, v = kv.partition("=")
        if k:
            env[k] = v
    steps: list[dict[str, Any]] = [{"op": "call", "tool": "health", "args": {}, "label": "health"}]
    if args.steps:
        raw = args.steps
        if raw.startswith("@"):
            with open(raw[1:], encoding="utf-8-sig") as f:
                raw = f.read()
        steps = json.loads(raw)

    out: dict[str, Any] = {"module": args.module, "python": args.python, "ok": False, "steps": [], "tools": [],
                           "started_at": time.strftime("%Y-%m-%dT%H:%M:%S")}
    t0 = time.monotonic()
    try:
        sess = Session(args.python, args.module, args.cwd, env)
    except OSError as e:
        out["error"] = f"cannot start server: {e}"
        return out, 2
    out["pid"] = sess.pid
    rc = 0
    try:
        try:
            init = sess.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                               "clientInfo": {"name": "oxifide-integrator-e2e", "version": "1"}},
                                args.startup_timeout)
            sess.notify("notifications/initialized")
            out["serverInfo"] = init.get("serverInfo")
            out["protocolVersion"] = init.get("protocolVersion")
            out["startup_seconds"] = round(time.monotonic() - t0, 2)
            out["tools"] = [t.get("name") for t in sess.request("tools/list", None, args.call_timeout).get("tools", [])]
        except Exception as e:  # noqa: BLE001 - report everything as a startup failure
            out["error"] = f"{type(e).__name__}: {e}"
            out["stderr_tail"] = sess.stderr_tail
            return out, 2
        all_ok = True
        for st in steps:
            op = st.get("op", "call")
            rec: dict[str, Any] = {"op": op, "label": st.get("label") or st.get("tool") or op}
            s0 = time.monotonic()
            try:
                if op == "sleep":
                    time.sleep(float(st.get("seconds", 1)))
                    rec["ok"] = True
                elif op == "rss":
                    rec["ok"] = True
                    rec.update(os_rss_mb(sess.pid))
                elif op == "call":
                    res = sess.request("tools/call", {"name": st["tool"], "arguments": st.get("args") or {}},
                                       float(st.get("timeout", args.call_timeout)))
                    payload = tool_payload(res)
                    ok = not res.get("isError", False)
                    if ok and st.get("expect_ok_field", True) and isinstance(payload, dict) and payload.get("ok") is False:
                        ok = False
                    rec["ok"] = ok
                    rec["is_error"] = bool(res.get("isError", False))
                    rec["result"] = payload
                    rec["os"] = os_rss_mb(sess.pid)
                else:
                    rec["ok"] = False
                    rec["error"] = f"unknown op {op!r}"
            except Exception as e:  # noqa: BLE001
                rec["ok"] = False
                rec["error"] = f"{type(e).__name__}: {e}"
            rec["seconds"] = round(time.monotonic() - s0, 2)
            out["steps"].append(rec)
            all_ok = all_ok and bool(rec["ok"])
        out["ok"] = all_ok
        rc = 0 if all_ok else 1
        out["stderr_tail"] = sess.stderr_tail
        out["notifications"] = sess.notifications[:50]
    finally:
        sess.close()
    out["total_seconds"] = round(time.monotonic() - t0, 2)
    return out, rc


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--python", required=True)
    ap.add_argument("--module", required=True)
    ap.add_argument("--cwd")
    ap.add_argument("--env", action="append")
    ap.add_argument("--steps")
    ap.add_argument("--out")
    ap.add_argument("--startup-timeout", type=float, default=120)
    ap.add_argument("--call-timeout", type=float, default=60)
    args = ap.parse_args()
    doc, rc = run(args)
    text = json.dumps(doc, ensure_ascii=True, indent=2)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(text)
    else:
        sys.stdout.write(text + "\n")
    return rc


if __name__ == "__main__":
    sys.exit(main())
