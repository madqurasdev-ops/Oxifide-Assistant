"""Last-resort Windows fallback: synthesize global media keys (VK_MEDIA_*).

Windows routes them to the active media session (or the app holding the media-key hook). There is
no feedback: we cannot know the state or the track, and play/pause is a single toggle key.
"""
from __future__ import annotations

import sys
from typing import Any

from .base import MusicBackend, NotSupported, Track

VK_MEDIA_NEXT_TRACK = 0xB0
VK_MEDIA_PREV_TRACK = 0xB1
VK_MEDIA_STOP = 0xB2
VK_MEDIA_PLAY_PAUSE = 0xB3
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
_NAMES = {VK_MEDIA_NEXT_TRACK: "VK_MEDIA_NEXT_TRACK", VK_MEDIA_PREV_TRACK: "VK_MEDIA_PREV_TRACK",
          VK_MEDIA_STOP: "VK_MEDIA_STOP", VK_MEDIA_PLAY_PAUSE: "VK_MEDIA_PLAY_PAUSE"}


def _send_vk_windows(vk: int) -> None:
    import ctypes

    user32 = ctypes.windll.user32  # type: ignore[attr-defined]
    user32.keybd_event(vk, 0, KEYEVENTF_EXTENDEDKEY, 0)
    user32.keybd_event(vk, 0, KEYEVENTF_EXTENDEDKEY | KEYEVENTF_KEYUP, 0)


class MediaKeysBackend(MusicBackend):
    name = "keys"
    capabilities = frozenset({"play", "resume", "pause", "next", "prev"})

    def __init__(self, sender: Any = None) -> None:
        self._send = sender or _send_vk_windows
        self._injected = sender is not None

    async def probe(self) -> tuple[bool, str]:
        if self._injected or sys.platform == "win32":
            return True, "медиаклавиши (без обратной связи)"
        return False, "медиаклавиши эмулируются только в Windows"

    def _key(self, vk: int, **extra: Any) -> dict[str, Any]:
        self._send(vk)
        return {"accepted": True, "status": "unknown", "sent": _NAMES[vk], **extra}

    async def play(self, query: str | None = None, uri: str | None = None) -> dict[str, Any]:
        if query or uri:
            raise NotSupported(self.name, "play_query" if query else "play_uri",
                               "медиаклавиши не умеют искать треки")
        return self._key(VK_MEDIA_PLAY_PAUSE,
                         note="play/pause — одна клавиша-переключатель; если музыка уже играла, она встанет на паузу")

    async def pause(self) -> dict[str, Any]:
        return self._key(VK_MEDIA_PLAY_PAUSE,
                         note="play/pause — одна клавиша-переключатель; если музыка уже стояла, она запустится")

    async def next(self) -> dict[str, Any]:
        return self._key(VK_MEDIA_NEXT_TRACK)

    async def prev(self) -> dict[str, Any]:
        return self._key(VK_MEDIA_PREV_TRACK)

    async def search(self, query: str, limit: int = 10) -> list[Track]:
        raise NotSupported(self.name, "search", "медиаклавиши не умеют искать треки")
