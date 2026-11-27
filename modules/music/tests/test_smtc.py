"""SMTC / DotyFi backends against a fake WinRT session manager (runs on Linux)."""
from datetime import timedelta

import pytest

from va_music.backends import BackendUnavailable, DotyfiBackend, NotSupported, SmtcBackend
from va_music.backends.smtc import load_session_manager_class


class Props:
    def __init__(self, title, artist, album=""):
        self.title, self.artist, self.album_title = title, artist, album


class Session:
    def __init__(self, app, title, artist, status=4):
        self.source_app_user_model_id = app
        self.props = Props(title, artist)
        self.status = status
        self.log = []

    def get_playback_info(self):
        return type("Info", (), {"playback_status": self.status})()

    def get_timeline_properties(self):
        return type("TL", (), {"position": timedelta(seconds=42), "end_time": timedelta(seconds=200)})()

    async def try_get_media_properties_async(self):
        return self.props

    def _act(name, new_status=None):
        async def f(self):
            self.log.append(name)
            if new_status is not None:
                self.status = new_status
            return True
        return f

    try_play_async = _act("play", 4)
    try_pause_async = _act("pause", 5)
    try_skip_next_async = _act("next")
    try_skip_previous_async = _act("prev")


def manager_cls(sessions, current=None):
    class Mgr:
        @staticmethod
        async def request_async():
            return Mgr()

        def get_sessions(self):
            return sessions

        def get_current_session(self):
            return current
    return Mgr


async def test_dotyfi_targets_only_dotify_session():
    other = Session("Spotify.exe", "Other", "X")
    dot = Session("com.dotify.app", "Кукла колдуна", "Король и Шут", status=5)
    b = DotyfiBackend(manager_cls=manager_cls([other, dot], current=other))
    ok, detail = await b.probe()
    assert ok and detail == "com.dotify.app"
    np = (await b.now_playing()).to_dict()
    assert np == {"status": "paused", "track": {"title": "Кукла колдуна", "artist": "Король и Шут", "duration_s": 200.0},
                  "position_s": 42.0, "app": "com.dotify.app"}
    r = await b.play()
    assert r["accepted"] and r["status"] == "playing" and dot.log == ["play"] and other.log == []
    await b.next()
    await b.prev()
    await b.pause()
    assert dot.log == ["play", "next", "prev", "pause"]


async def test_dotyfi_unavailable_without_its_session():
    b = DotyfiBackend(manager_cls=manager_cls([Session("Spotify.exe", "a", "b")]))
    ok, detail = await b.probe()
    assert not ok and "dotify" in detail
    with pytest.raises(BackendUnavailable):
        await b.pause()


async def test_dotyfi_search_and_play_query_not_supported():
    b = DotyfiBackend(manager_cls=manager_cls([Session("Dotify", "a", "b")]))
    with pytest.raises(NotSupported):
        await b.search("кино")
    with pytest.raises(NotSupported):
        await b.play(query="кино")


async def test_smtc_uses_current_session_or_preferred_app():
    a, c = Session("Chrome", "Video", "YT"), Session("Foobar2000", "Song", "Band")
    assert (await SmtcBackend(manager_cls=manager_cls([a, c], current=a)).now_playing()).app == "Chrome"
    assert (await SmtcBackend(prefer_app="foobar", manager_cls=manager_cls([a, c], current=a)).now_playing()).app == "Foobar2000"
    ok, _ = await SmtcBackend(manager_cls=manager_cls([], current=None)).probe()
    assert not ok


def test_real_winrt_import_reports_unavailable_off_windows():
    import sys
    if sys.platform != "win32":
        with pytest.raises(BackendUnavailable):
            load_session_manager_class()
