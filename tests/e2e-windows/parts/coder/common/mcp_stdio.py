"""Minimal MCP stdio client for the e2e kit (no dependency on the mcp client API; Python 3.11, Windows/Linux).

Starts `python -m va_voice`, speaks JSON-RPC 2.0 over newline-delimited stdin/stdout, records every
notification with a monotonic timestamp (the voice module sends events as notifications/message with
data = JSON {"event": "voice/...", ...}). Server stderr goes to a log file.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any


class McpError(RuntimeError):
    pass


class McpServer:
    def __init__(self, python: str, module: str, env: dict[str, str], log_path: Path, cwd: str | None = None):
        self.log_path = log_path
        log_path.parent.mkdir(parents=True, exist_ok=True)
        self._log = open(log_path, "ab")
        full_env = dict(os.environ)
        full_env.update(env)
        full_env.setdefault("PYTHONIOENCODING", "utf-8")
        full_env.setdefault("PYTHONUTF8", "1")
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
        self.proc = subprocess.Popen([python, "-m", module], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=self._log, env=full_env, cwd=cwd, creationflags=flags)
        self._id = 0
        self._lock = threading.Lock()
        self._pending: dict[int, dict[str, Any]] = {}
        self._cv = threading.Condition()
        self.events: list[tuple[float, dict[str, Any]]] = []
        self._reader = threading.Thread(target=self._read, daemon=True)
        self._reader.start()
        self.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                    "clientInfo": {"name": "oxifide-e2e", "version": "1"}}, timeout=120)
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    @property
    def pid(self) -> int:
        return self.proc.pid

    def _send(self, msg: dict[str, Any]) -> None:
        data = (json.dumps(msg, ensure_ascii=False) + "\n").encode("utf-8")
        with self._lock:
            assert self.proc.stdin is not None
            self.proc.stdin.write(data)
            self.proc.stdin.flush()

    def _read(self) -> None:
        assert self.proc.stdout is not None
        for raw in self.proc.stdout:
            try:
                msg = json.loads(raw.decode("utf-8"))
            except ValueError:
                continue
            now = time.monotonic()
            if "id" in msg and ("result" in msg or "error" in msg):
                with self._cv:
                    self._pending[msg["id"]] = {**msg, "_t": now}
                    self._cv.notify_all()
            elif msg.get("method") == "notifications/message":
                data = msg.get("params", {}).get("data")
                if isinstance(data, str):
                    try:
                        data = json.loads(data)
                    except ValueError:
                        data = {"text": data}
                with self._cv:
                    self.events.append((now, data if isinstance(data, dict) else {"data": data}))
                    self._cv.notify_all()
        with self._cv:
            self._cv.notify_all()

    def request_async(self, method: str, params: dict[str, Any] | None = None) -> int:
        with self._lock:
            self._id += 1
            rid = self._id
        self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}})
        return rid

    def wait(self, rid: int, timeout: float = 600) -> dict[str, Any]:
        deadline = time.monotonic() + timeout
        with self._cv:
            while rid not in self._pending:
                left = deadline - time.monotonic()
                if left <= 0:
                    raise McpError(f"timeout waiting for response {rid}")
                if self.proc.poll() is not None:
                    raise McpError(f"server exited with code {self.proc.returncode}; see {self.log_path}")
                self._cv.wait(min(left, 0.5))
            msg = self._pending.pop(rid)
        if "error" in msg:
            raise McpError(f"JSON-RPC error: {msg['error']}")
        return msg

    def request(self, method: str, params: dict[str, Any] | None = None, timeout: float = 600) -> dict[str, Any]:
        return self.wait(self.request_async(method, params), timeout)["result"]

    def call_async(self, tool: str, args: dict[str, Any] | None = None) -> int:
        return self.request_async("tools/call", {"name": tool, "arguments": args or {}})

    @staticmethod
    def parse_tool_result(result: dict[str, Any]) -> dict[str, Any]:
        if result.get("isError"):
            text = " ".join(c.get("text", "") for c in result.get("content", []))
            raise McpError(f"tool error: {text}")
        if isinstance(result.get("structuredContent"), dict):
            sc = result["structuredContent"]
            return sc.get("result", sc) if set(sc) == {"result"} else sc
        for c in result.get("content", []):
            if c.get("type") == "text":
                try:
                    return json.loads(c["text"])
                except ValueError:
                    return {"text": c["text"]}
        return {}

    def call(self, tool: str, args: dict[str, Any] | None = None, timeout: float = 600) -> dict[str, Any]:
        return self.parse_tool_result(self.request("tools/call", {"name": tool, "arguments": args or {}}, timeout))

    def call_timed(self, tool: str, args: dict[str, Any] | None = None, timeout: float = 600
                   ) -> tuple[dict[str, Any], float, float]:
        """Returns (result, t_sent, t_received) in time.monotonic()."""
        t0 = time.monotonic()
        rid = self.call_async(tool, args)
        msg = self.wait(rid, timeout)
        return self.parse_tool_result(msg["result"]), t0, msg["_t"]

    def first_event_after(self, name: str, t0: float, key: str | None = None, value: Any = None) -> tuple[float, dict] | None:
        with self._cv:
            for t, ev in self.events:
                if t >= t0 and ev.get("event") == name and (key is None or ev.get(key) == value):
                    return t, ev
        return None

    def wait_event(self, name: str, t0: float, timeout: float) -> tuple[float, dict] | None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            hit = self.first_event_after(name, t0)
            if hit:
                return hit
            with self._cv:
                self._cv.wait(0.05)
        return None

    def close(self) -> None:
        try:
            if self.proc.stdin:
                self.proc.stdin.close()
            self.proc.wait(timeout=10)
        except Exception:
            self.proc.kill()
            try:
                self.proc.wait(timeout=5)
            except Exception:
                pass
        self._log.close()


def kill_pid(pid: int) -> None:
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True)
    else:
        import signal
        os.kill(pid, signal.SIGKILL)


class Report:
    """Collects checks; writes results/<name>.json and .txt. status: PASS | FAIL | SKIP | WARN | INFO."""

    def __init__(self, scenario: str, out_dir: Path):
        self.scenario = scenario
        self.out_dir = out_dir
        out_dir.mkdir(parents=True, exist_ok=True)
        self.checks: list[dict[str, Any]] = []
        self.meta: dict[str, Any] = {"started": time.strftime("%Y-%m-%d %H:%M:%S %z"),
                                     "platform": sys.platform, "python": sys.version.split()[0]}

    def add(self, check_id: str, status: str, title: str, **details: Any) -> None:
        self.checks.append({"id": check_id, "status": status, "title": title, **details})
        extra = ", ".join(f"{k}={v}" for k, v in details.items() if k not in ("traceback",))
        line = f"[{status:4}] {check_id} {title}" + (f" ({extra})" if extra else "")
        print(line, flush=True)

    def overall(self) -> str:
        st = [c["status"] for c in self.checks]
        if "FAIL" in st:
            return "FAIL"
        if "PASS" in st:
            return "PASS" if "SKIP" not in st else "PARTIAL"
        return "SKIP"

    def write(self) -> tuple[Path, Path]:
        self.meta["finished"] = time.strftime("%Y-%m-%d %H:%M:%S %z")
        data = {"scenario": self.scenario, "overall": self.overall(), "meta": self.meta,
                "summary": {s: sum(1 for c in self.checks if c["status"] == s)
                            for s in ("PASS", "FAIL", "SKIP", "WARN", "INFO")},
                "checks": self.checks}
        jp = self.out_dir / f"{self.scenario}.json"
        tp = self.out_dir / f"{self.scenario}.txt"
        jp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        lines = [f"{self.scenario}: {data['overall']}  {data['summary']}"]
        for c in self.checks:
            extra = ", ".join(f"{k}={v}" for k, v in c.items() if k not in ("id", "status", "title", "traceback"))
            lines.append(f"[{c['status']:4}] {c['id']} {c['title']}" + (f" ({extra})" if extra else ""))
        tp.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return jp, tp
