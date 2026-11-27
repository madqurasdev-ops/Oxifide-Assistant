"""In-memory player for tests, CI and non-Windows machines. Fully deterministic."""
from __future__ import annotations

from typing import Any

from .base import MusicBackend, NowPlaying, Track

DEFAULT_LIBRARY = [
    Track("Кукла колдуна", "Король и Шут", "Акустический альбом", "stub://track/1", 203.0),
    Track("Группа крови", "Кино", "Группа крови", "stub://track/2", 286.0),
    Track("Numb", "Linkin Park", "Meteora", "stub://track/3", 185.0),
    Track("Bohemian Rhapsody", "Queen", "A Night at the Opera", "stub://track/4", 354.0),
]


class StubBackend(MusicBackend):
    name = "stub"
    capabilities = frozenset({"play", "resume", "pause", "next", "prev", "search", "play_query", "play_uri", "now_playing"})

    def __init__(self, library: list[Track] | None = None) -> None:
        self.library = list(library if library is not None else DEFAULT_LIBRARY)
        self.queue: list[Track] = list(self.library)
        self.index = 0
        self.status = "stopped"

    @property
    def current(self) -> Track | None:
        return self.queue[self.index] if self.queue else None

    def _match(self, query: str) -> list[Track]:
        q = query.casefold().strip()
        return [t for t in self.library if q in f"{t.title} {t.artist} {t.album}".casefold()]

    async def play(self, query: str | None = None, uri: str | None = None) -> dict[str, Any]:
        if uri:
            hits = [t for t in self.library if t.uri == uri]
            if not hits:
                return {"status": self.status, "found": False, "message": f"uri не найден: {uri}"}
            self.queue, self.index = hits, 0
        elif query:
            hits = self._match(query)
            if not hits:
                return {"status": self.status, "found": False, "message": f"ничего не найдено: {query}"}
            self.queue, self.index = hits, 0
        if not self.queue:
            return {"status": "stopped", "found": False, "message": "библиотека пуста"}
        self.status = "playing"
        return {"status": self.status, "found": True, "track": self.current.to_dict()}

    async def pause(self) -> dict[str, Any]:
        if self.status == "playing":
            self.status = "paused"
        return {"status": self.status}

    async def _step(self, d: int) -> dict[str, Any]:
        if self.queue:
            self.index = (self.index + d) % len(self.queue)
            self.status = "playing"
        return {"status": self.status, "track": self.current.to_dict() if self.current else None}

    async def next(self) -> dict[str, Any]:
        return await self._step(1)

    async def prev(self) -> dict[str, Any]:
        return await self._step(-1)

    async def search(self, query: str, limit: int = 10) -> list[Track]:
        return self._match(query)[:limit]

    async def now_playing(self) -> NowPlaying:
        cur = self.current if self.status != "stopped" else None
        return NowPlaying(status=self.status, track=cur, position_s=0.0 if cur else None, app="stub")
