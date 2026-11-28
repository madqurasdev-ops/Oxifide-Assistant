import pytest

from va_music.backends import BackendUnavailable, MediaKeysBackend, MusicBackend, NotSupported, StubBackend
from va_music.config import load_config, normalize_backend
from va_music.service import MusicService, auto_order


class Fake(MusicBackend):
    capabilities = frozenset({"pause", "next"})

    def __init__(self, name, available=True):
        self.name, self.available, self.calls = name, available, 0

    async def probe(self):
        return self.available, f"{self.name} probe"

    async def pause(self):
        self.calls += 1
        if not self.available:
            raise BackendUnavailable("gone")
        return {"status": "paused"}


def svc(backend, platform, **fakes):
    cfg = load_config({"VA_MUSIC_BACKEND": backend})
    return MusicService(cfg, {n: (lambda b=b: b) for n, b in fakes.items()}, platform=platform)


def test_config_parsing_and_aliases():
    assert load_config({}).backend == "auto"
    assert normalize_backend("Dotify") == "dotyfi"
    assert normalize_backend("media_keys") == "keys"
    assert load_config({"VA_MUSIC_DOTYFI_APP_IDS": "Foo, bar"}).dotyfi_app_ids == ("foo", "bar")
    with pytest.raises(ValueError):
        normalize_backend("winamp")


def test_auto_order_by_platform():
    assert auto_order("win32") == ["dotyfi", "smtc", "keys"]
    assert auto_order("linux") == ["stub"]


async def test_auto_on_linux_picks_stub():
    s = MusicService(load_config({}), platform="linux")
    assert (await s.select()).name == "stub"


async def test_auto_on_windows_prefers_dotyfi_then_smtc_then_keys():
    d, m, k = Fake("dotyfi"), Fake("smtc"), Fake("keys")
    s = svc("auto", "win32", dotyfi=d, smtc=m, keys=k)
    assert (await s.select()).name == "dotyfi"
    d.available = False
    assert (await s.select(force=True)).name == "smtc"
    m.available = False
    assert (await s.select(force=True)).name == "keys"
    assert [c["available"] for c in s.last_probe] == [False, False, True]


async def test_auto_reprobes_each_call_so_starting_dotyfi_switches_live():
    d, m, k = Fake("dotyfi", available=False), Fake("smtc"), Fake("keys")
    s = svc("auto", "win32", dotyfi=d, smtc=m, keys=k)
    assert (await s.run("pause", lambda b: b.pause()))["backend"] == "smtc"
    d.available = True
    assert (await s.run("pause", lambda b: b.pause()))["backend"] == "dotyfi"


async def test_explicit_backend_is_kept_and_reports_unavailable():
    d = Fake("dotyfi", available=False)
    s = svc("dotyfi", "win32", dotyfi=d)
    r = await s.run("pause", lambda b: b.pause())
    assert r["ok"] is False and r["backend"] == "dotyfi" and r["error"]["code"] == "unavailable"


async def test_not_supported_envelope():
    s = svc("stub", "linux", stub=Fake("stub"))
    r = await s.run("search", lambda b: b.search("x"))
    assert r == {"ok": False, "supported": False, "backend": "stub",
                 "error": {"code": "not_supported", "message": str(NotSupported("stub", "search")), "retryable": False}}


async def test_media_keys_send_expected_vks():
    sent = []
    k = MediaKeysBackend(sender=sent.append)
    assert (await k.probe())[0]
    await k.play()
    await k.pause()
    await k.next()
    await k.prev()
    assert sent == [0xB3, 0xB3, 0xB0, 0xB1]
    with pytest.raises(NotSupported):
        await k.play(query="кино")
    with pytest.raises(NotSupported):
        await k.now_playing()


async def test_keys_unavailable_off_windows():
    import sys
    if sys.platform != "win32":
        assert (await MediaKeysBackend().probe())[0] is False


async def test_health_lists_candidates():
    s = MusicService(load_config({"VA_MUSIC_BACKEND": "stub"}), platform="linux")
    h = await s.health()
    assert h["ok"] and h["backend"] == "stub" and "search" in h["capabilities"] and h["version"]
    assert isinstance(StubBackend(), MusicBackend)
