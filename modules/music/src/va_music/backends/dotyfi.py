"""DotyFi / Dotify desktop player (https://dotify.fun) backend.

Dotify has no documented public control API (see modules/music/README.md, "Разведка"), so this
backend drives the player through its Windows media session: SMTC, filtered to Dotify's app id.
It never touches other players. Search / play-by-name are reported as not supported until a real
Dotify API is confirmed — then implement them here without changing the MCP surface.
"""
from __future__ import annotations

from typing import Any

from .base import NotSupported, Track
from .smtc import SmtcBackend

HINT = "у DotyFi нет публичного API для поиска и запуска трека по названию; доступны play/pause/next/prev/now_playing"


class DotyfiBackend(SmtcBackend):
    name = "dotyfi"

    def __init__(self, app_ids: tuple[str, ...] = ("dotify", "dotyfi"), timeout_s: float = 5.0,
                 manager_cls: Any = None) -> None:
        super().__init__(prefer_app="", timeout_s=timeout_s, manager_cls=manager_cls)
        self.strict_app_ids = tuple(a.lower() for a in app_ids)

    async def play(self, query: str | None = None, uri: str | None = None) -> dict[str, Any]:
        if query or uri:
            raise NotSupported(self.name, "play_query" if query else "play_uri", HINT)
        return await super().play()

    async def search(self, query: str, limit: int = 10) -> list[Track]:
        raise NotSupported(self.name, "search", HINT)
