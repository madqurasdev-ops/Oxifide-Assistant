"""MCP server for the Music module (stdio)."""
from __future__ import annotations

import logging
import sys
from typing import Any

from ._mcp_compat import create_server
from .config import load_config
from .service import MusicService

log = logging.getLogger("va_music")


def create_app(service: MusicService | None = None) -> Any:
    service = service or MusicService(load_config())
    mcp = create_server(
        "va-music",
        "Music control: DotyFi (Dotify) player via Windows media session, generic SMTC, media keys or a stub. "
        "Results are {ok, supported, backend, ...}; supported=false means the active backend cannot do it.",
    )

    @mcp.tool()
    async def health() -> dict[str, Any]:
        """Module health, active backend, its capabilities and the probe result of every candidate."""
        return await service.health()

    @mcp.tool()
    async def play(query: str | None = None, uri: str | None = None) -> dict[str, Any]:
        """Resume playback; with query/uri start that track (only if the backend supports search/play by name)."""
        return await service.run("play", lambda b: b.play(query=query or None, uri=uri or None))

    @mcp.tool()
    async def pause() -> dict[str, Any]:
        """Pause playback."""
        return await service.run("pause", lambda b: b.pause())

    @mcp.tool(name="next")
    async def next_track() -> dict[str, Any]:
        """Skip to the next track."""
        return await service.run("next", lambda b: b.next())

    @mcp.tool()
    async def prev() -> dict[str, Any]:
        """Go to the previous track."""
        return await service.run("prev", lambda b: b.prev())

    @mcp.tool()
    async def search(query: str, limit: int = 10) -> dict[str, Any]:
        """Search the player's catalog. Returns {tracks:[{title, artist, album, uri}]} or supported=false."""
        async def call(b: Any) -> dict[str, Any]:
            return {"tracks": [t.to_dict() for t in await b.search(query, max(1, min(int(limit), 50)))]}
        return await service.run("search", call)

    @mcp.tool()
    async def now_playing() -> dict[str, Any]:
        """What is playing: {status: playing|paused|stopped|unknown, track{title, artist, album, duration_s}, position_s, app}."""
        async def call(b: Any) -> dict[str, Any]:
            return (await b.now_playing()).to_dict()
        return await service.run("now_playing", call)

    return mcp


def main() -> None:
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    create_app().run()


if __name__ == "__main__":
    main()
