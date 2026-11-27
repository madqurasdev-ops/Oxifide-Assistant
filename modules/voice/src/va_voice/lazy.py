"""Helpers for optional heavy dependencies and models that load on demand and unload when idle."""
from __future__ import annotations

import importlib
import threading
import time
from types import ModuleType
from typing import Any


class MissingDependency(RuntimeError):
    pass


def require(module: str, extra: str) -> ModuleType:
    try:
        return importlib.import_module(module)
    except ImportError as e:
        raise MissingDependency(
            f"Python package for '{module}' is not installed. Install: pip install 'va-voice[{extra}]'") from e


class LazyComponent:
    """Base for a model that is loaded on first use and can be unloaded after `unload_after_s` idle."""

    name = "component"

    def __init__(self, unload_after_s: float = 0.0):
        self.unload_after_s = unload_after_s
        self._model: Any = None
        self._lock = threading.RLock()
        self._last_used = 0.0
        self._busy = 0

    @property
    def loaded(self) -> bool:
        return self._model is not None

    def _load(self) -> Any:
        raise NotImplementedError

    def get(self) -> Any:
        with self._lock:
            if self._model is None:
                self._model = self._load()
            self._last_used = time.monotonic()
            return self._model

    def use(self) -> "_Use":
        return _Use(self)

    def unload(self) -> bool:
        with self._lock:
            if self._model is None or self._busy:
                return False
            self._model = None
        import gc
        gc.collect()
        return True

    def unload_if_idle(self) -> bool:
        if not self.unload_after_s or self._model is None or self._busy:
            return False
        if time.monotonic() - self._last_used < self.unload_after_s:
            return False
        return self.unload()


class _Use:
    def __init__(self, c: LazyComponent):
        self.c = c

    def __enter__(self) -> Any:
        with self.c._lock:
            self.c._busy += 1
        return self.c.get()

    def __exit__(self, *exc: Any) -> None:
        with self.c._lock:
            self.c._busy -= 1
            self.c._last_used = time.monotonic()
