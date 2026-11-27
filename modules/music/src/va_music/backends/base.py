"""Player backend interface. Every backend is async; unsupported operations raise NotSupported."""
from __future__ import annotations

import abc
from dataclasses import asdict, dataclass, field
from typing import Any

CAPABILITIES = ("play", "resume", "pause", "next", "prev", "search", "play_query", "play_uri", "now_playing")


class NotSupported(Exception):
    """The operation is not available in this backend (reported to the client as supported=false)."""

    def __init__(self, backend: str, op: str, hint: str = "") -> None:
        self.backend, self.op, self.hint = backend, op, hint
        super().__init__(f"'{op}' не поддерживается backend '{backend}'" + (f": {hint}" if hint else ""))


class BackendUnavailable(Exception):
    """The backend cannot work right now (no Windows, player not running, no media session...)."""


@dataclass
class Track:
    title: str = ""
    artist: str = ""
    album: str = ""
    uri: str = ""
    duration_s: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {k: v for k, v in asdict(self).items() if v not in ("", None)}


@dataclass
class NowPlaying:
    status: str = "unknown"  # playing | paused | stopped | unknown
    track: Track | None = None
    position_s: float | None = None
    app: str = ""
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {"status": self.status, "track": self.track.to_dict() if self.track else None}
        if self.position_s is not None:
            d["position_s"] = round(self.position_s, 1)
        if self.app:
            d["app"] = self.app
        d.update(self.extra)
        return d


class MusicBackend(abc.ABC):  # noqa: B024 - every operation has a "not supported" default
    name: str = "base"
    capabilities: frozenset[str] = frozenset()

    async def probe(self) -> tuple[bool, str]:
        """(available, detail). Must be cheap and never raise."""
        return True, ""

    def require(self, op: str, hint: str = "") -> None:
        if op not in self.capabilities:
            raise NotSupported(self.name, op, hint)

    async def play(self, query: str | None = None, uri: str | None = None) -> dict[str, Any]:
        raise NotSupported(self.name, "play")

    async def pause(self) -> dict[str, Any]:
        raise NotSupported(self.name, "pause")

    async def next(self) -> dict[str, Any]:
        raise NotSupported(self.name, "next")

    async def prev(self) -> dict[str, Any]:
        raise NotSupported(self.name, "prev")

    async def search(self, query: str, limit: int = 10) -> list[Track]:
        raise NotSupported(self.name, "search")

    async def now_playing(self) -> NowPlaying:
        raise NotSupported(self.name, "now_playing")

    async def aclose(self) -> None:  # pragma: no cover - nothing to release by default
        return None
