"""Backend selection and the uniform result envelope used by the MCP tools."""
from __future__ import annotations

import logging
import sys
from collections.abc import Awaitable, Callable
from typing import Any

from . import __version__
from .backends import (BackendUnavailable, DotyfiBackend, MediaKeysBackend, MusicBackend, NotSupported,
                       SmtcBackend, StubBackend)
from .config import MusicConfig

log = logging.getLogger("va_music")

Factory = Callable[[], MusicBackend]


def default_factories(cfg: MusicConfig) -> dict[str, Factory]:
    return {
        "dotyfi": lambda: DotyfiBackend(cfg.dotyfi_app_ids, cfg.timeout_s),
        "smtc": lambda: SmtcBackend(cfg.smtc_app, cfg.timeout_s),
        "keys": lambda: MediaKeysBackend(),
        "stub": lambda: StubBackend(),
    }


def auto_order(platform: str) -> list[str]:
    """Order tried by VA_MUSIC_BACKEND=auto. Stub is never picked silently on Windows."""
    return ["dotyfi", "smtc", "keys"] if platform == "win32" else ["stub"]


class MusicService:
    def __init__(self, cfg: MusicConfig, factories: dict[str, Factory] | None = None,
                 platform: str | None = None) -> None:
        self.cfg = cfg
        self.factories = factories or default_factories(cfg)
        self.platform = platform or sys.platform
        self._instances: dict[str, MusicBackend] = {}
        self.backend: MusicBackend | None = None
        self.last_probe: list[dict[str, Any]] = []

    def _get(self, name: str) -> MusicBackend:
        if name not in self._instances:
            self._instances[name] = self.factories[name]()
        return self._instances[name]

    def candidates(self) -> list[str]:
        return auto_order(self.platform) if self.cfg.backend == "auto" else [self.cfg.backend]

    async def select(self, force: bool = False) -> MusicBackend:
        if self.backend is not None and not force:
            return self.backend
        report: list[dict[str, Any]] = []
        chosen: MusicBackend | None = None
        for name in self.candidates():
            b = self._get(name)
            ok, detail = await b.probe()
            report.append({"name": name, "available": ok, "detail": detail})
            if ok and chosen is None:
                chosen = b
                break
        self.last_probe = report
        if chosen is None:
            # Explicit backend: keep it so calls report *why* it is unavailable. Auto: last resort.
            chosen = self._get(self.candidates()[-1])
        if self.backend is not chosen:
            log.info("music backend: %s (requested %s) %s", chosen.name, self.cfg.backend, report)
        self.backend = chosen
        log.debug("music backend: %s (requested %s) %s", chosen.name, self.cfg.backend, report)
        return chosen

    async def run(self, op: str, call: Callable[[MusicBackend], Awaitable[Any]]) -> dict[str, Any]:
        # auto: re-probe every call (cheap), so starting/closing DotyFi switches dotyfi <-> smtc <-> keys live.
        backend = await self.select(force=self.cfg.backend == "auto")
        try:
            try:
                result = await call(backend)
            except BackendUnavailable:
                if self.cfg.backend != "auto":
                    raise
                backend = await self.select(force=True)  # player closed / another one started
                result = await call(backend)
        except NotSupported as e:
            return {"ok": False, "supported": False, "backend": backend.name,
                    "error": {"code": "not_supported", "message": str(e), "retryable": False}}
        except BackendUnavailable as e:
            return {"ok": False, "supported": True, "backend": backend.name,
                    "error": {"code": "unavailable", "message": str(e), "retryable": True}}
        except TimeoutError:
            return {"ok": False, "supported": True, "backend": backend.name,
                    "error": {"code": "timeout", "message": f"{op}: плеер не ответил", "retryable": True}}
        body = result if isinstance(result, dict) else {"result": result}
        return {"ok": True, "supported": True, "backend": backend.name, **body}

    async def health(self) -> dict[str, Any]:
        backend = await self.select(force=True)
        return {
            "ok": True,
            "version": __version__,
            "rss_bytes": _rss_bytes(),
            "detail": f"backend={backend.name} requested={self.cfg.backend}",
            "backend": backend.name,
            "requested": self.cfg.backend,
            "capabilities": sorted(backend.capabilities),
            "candidates": self.last_probe,
        }


def _rss_bytes() -> int:
    try:
        if sys.platform == "win32":
            import ctypes
            from ctypes import wintypes

            class PMC(ctypes.Structure):
                _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                            ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                            ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]
            pmc = PMC(cb=ctypes.sizeof(PMC))
            psapi = ctypes.windll.psapi  # type: ignore[attr-defined]
            kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
            psapi.GetProcessMemoryInfo(kernel32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb)
            return int(pmc.WorkingSetSize)
        with open("/proc/self/statm") as f:
            import os
            return int(f.read().split()[1]) * os.sysconf("SC_PAGE_SIZE")
    except Exception:
        return 0
