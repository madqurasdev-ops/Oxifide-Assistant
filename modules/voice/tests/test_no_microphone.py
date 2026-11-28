"""listen.start on a machine without (or with an unplugged) input device: voice/error {code: no_microphone}."""
import json

import anyio
import pytest

from va_voice._mcp_compat import ToolError
from va_voice.server import create_app, is_no_microphone, report_no_microphone


class PortAudioError(Exception):
    """Stand-in for sounddevice.PortAudioError (matched by type name; sounddevice is an optional extra)."""


class NoMicEngine:
    def listen(self, *args, **kwargs):
        raise PortAudioError("Error querying device -1")

    def status(self):
        return {"activity": "idle", "loaded": {}}


class FakeCtx:
    def __init__(self):
        self.messages = []

    async def info(self, data):
        self.messages.append(json.loads(data))


def test_is_no_microphone_matches_portaudio_error_also_when_wrapped():
    assert is_no_microphone(PortAudioError("x"))
    try:
        try:
            raise PortAudioError("Invalid number of channels")
        except PortAudioError as inner:
            raise RuntimeError("stream failed") from inner
    except RuntimeError as outer:
        assert is_no_microphone(outer)
    assert not is_no_microphone(RuntimeError("other"))


def test_report_emits_voice_error_event_and_returns_coded_tool_error():
    ctx = FakeCtx()
    err = anyio.run(report_no_microphone, ctx, PortAudioError("Error querying device -1"))
    assert isinstance(err, ToolError)
    assert str(err).startswith("no_microphone: PortAudioError")
    assert ctx.messages == [{"event": "voice/error", "code": "no_microphone",
                             "message": "PortAudioError: Error querying device -1"}]


def test_listen_start_tool_fails_with_no_microphone_code():
    app = create_app(NoMicEngine())

    async def call():
        await app.call_tool("listen.start", {"followup": True})

    with pytest.raises(Exception) as ei:
        anyio.run(call)
    assert "no_microphone" in str(ei.value)
