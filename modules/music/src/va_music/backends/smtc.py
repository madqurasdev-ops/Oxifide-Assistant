"""Windows System Media Transport Controls (SMTC) backend via PyWinRT.

Controls whatever app exposes a media session to Windows (the same thing the volume flyout / Win+A
media panel shows). Works for any player that registers with SMTC; it cannot search or start a track
by name — SMTC has no such API.
"""
from __future__ import annotations

import asyncio
import sys
from datetime import timedelta
from typing import Any

from .base import BackendUnavailable, MusicBackend, NotSupported, NowPlaying, Track

# GlobalSystemMediaTransportControlsSessionPlaybackStatus
_STATUS = {0: "stopped", 1: "stopped", 2: "unknown", 3: "stopped", 4: "playing", 5: "paused"}


def load_session_manager_class() -> Any:
    """Import the WinRT session manager class. Raises BackendUnavailable off Windows / without PyWinRT."""
    if sys.platform != "win32":
        raise BackendUnavailable("SMTC доступен только в Windows")
    try:
        from winrt.windows.media.control import (  # type: ignore[import-not-found]
            GlobalSystemMediaTransportControlsSessionManager as manager_cls,
        )
    except ImportError:
        try:  # legacy monolithic package
            from winsdk.windows.media.control import (  # type: ignore[import-not-found]
                GlobalSystemMediaTransportControlsSessionManager as manager_cls,
            )
        except ImportError as e:
            raise BackendUnavailable(f"PyWinRT не установлен (winrt-Windows.Media.Control): {e}") from e
    return manager_cls


def _seconds(v: Any) -> float | None:
    if v is None:
        return None
    if isinstance(v, timedelta):
        return v.total_seconds()
    if hasattr(v, "duration"):  # very old pywinrt: TimeSpan in 100 ns ticks
        return v.duration / 10_000_000
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


class SmtcBackend(MusicBackend):
    name = "smtc"
    capabilities = frozenset({"play", "resume", "pause", "next", "prev", "now_playing"})
    #: if set, only sessions whose app id contains one of these substrings are used
    strict_app_ids: tuple[str, ...] = ()

    def __init__(self, prefer_app: str = "", timeout_s: float = 5.0, manager_cls: Any = None) -> None:
        self.prefer_app = prefer_app.lower()
        self.timeout_s = timeout_s
        self._manager_cls = manager_cls
        self._manager: Any = None

    async def _get_manager(self) -> Any:
        if self._manager is None:
            cls = self._manager_cls or load_session_manager_class()
            self._manager = await asyncio.wait_for(cls.request_async(), self.timeout_s)
        return self._manager

    @staticmethod
    def _app_id(session: Any) -> str:
        return str(getattr(session, "source_app_user_model_id", "") or "")

    def _matches(self, session: Any, needles: tuple[str, ...]) -> bool:
        app = self._app_id(session).lower()
        return any(n in app for n in needles)

    async def _session(self) -> Any:
        mgr = await self._get_manager()
        sessions = list(mgr.get_sessions() or [])
        if self.strict_app_ids:
            for s in sessions:
                if self._matches(s, self.strict_app_ids):
                    return s
            raise BackendUnavailable(
                f"нет медиасессии {'/'.join(self.strict_app_ids)} в SMTC (плеер не запущен или ещё ничего не играл)")
        if self.prefer_app:
            for s in sessions:
                if self._matches(s, (self.prefer_app,)):
                    return s
        cur = mgr.get_current_session()
        if cur is None and sessions:
            cur = sessions[0]
        if cur is None:
            raise BackendUnavailable("в Windows нет активной медиасессии")
        return cur

    async def probe(self) -> tuple[bool, str]:
        try:
            s = await self._session()
            return True, self._app_id(s)
        except BackendUnavailable as e:
            return False, str(e)
        except Exception as e:  # WinRT errors surface as OSError etc.
            return False, f"{type(e).__name__}: {e}"

    async def _call(self, method: str) -> dict[str, Any]:
        s = await self._session()
        ok = await asyncio.wait_for(getattr(s, method)(), self.timeout_s)
        np = await self._now(s)
        return {"accepted": bool(ok), "status": np.status, "app": self._app_id(s),
                "track": np.track.to_dict() if np.track else None}

    async def play(self, query: str | None = None, uri: str | None = None) -> dict[str, Any]:
        if query or uri:
            raise NotSupported(self.name, "play_query" if query else "play_uri",
                               "SMTC умеет только продолжить текущий трек; поиск и запуск по названию недоступны")
        return await self._call("try_play_async")

    async def pause(self) -> dict[str, Any]:
        return await self._call("try_pause_async")

    async def next(self) -> dict[str, Any]:
        return await self._call("try_skip_next_async")

    async def prev(self) -> dict[str, Any]:
        return await self._call("try_skip_previous_async")

    async def _now(self, s: Any) -> NowPlaying:
        info = s.get_playback_info()
        raw = getattr(info, "playback_status", None)
        try:
            status = _STATUS.get(int(raw), "unknown")
        except (TypeError, ValueError):
            status = "unknown"
        track = None
        try:
            props = await asyncio.wait_for(s.try_get_media_properties_async(), self.timeout_s)
            if props is not None:
                track = Track(title=str(props.title or ""), artist=str(props.artist or ""),
                              album=str(getattr(props, "album_title", "") or ""))
        except Exception:  # some apps refuse media properties; status is still useful
            track = None
        position = duration = None
        try:
            tl = s.get_timeline_properties()
            position, duration = _seconds(tl.position), _seconds(tl.end_time)
        except Exception:
            pass
        if track is not None and duration:
            track.duration_s = round(duration, 1)
        return NowPlaying(status=status, track=track, position_s=position, app=self._app_id(s))

    async def now_playing(self) -> NowPlaying:
        return await self._now(await self._session())

    async def search(self, query: str, limit: int = 10) -> list[Track]:
        raise NotSupported(self.name, "search", "у SMTC нет поиска по каталогу")
