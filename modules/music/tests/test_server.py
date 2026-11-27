"""In-process MCP: tools are registered with the contract names and return the envelope."""
import json
from pathlib import Path

from va_music.config import load_config
from va_music.server import create_app
from va_music.service import MusicService

CONTRACT = json.loads((Path(__file__).resolve().parents[3] / "shared/contracts/music.json").read_text(encoding="utf-8"))


def _payload(res):
    if isinstance(res, tuple):  # mcp 1.x: (content, structured)
        return res[1]
    sc = getattr(res, "structured_content", None) or getattr(res, "structuredContent", None)
    if sc is not None:
        return sc
    return json.loads(res.content[0].text)


async def test_tool_names_match_contract():
    app = create_app(MusicService(load_config({"VA_MUSIC_BACKEND": "stub"}), platform="linux"))
    names = {t.name for t in await app.list_tools()}
    assert names == set(CONTRACT["tools"])


async def test_tool_calls_via_mcp():
    app = create_app(MusicService(load_config({"VA_MUSIC_BACKEND": "stub"}), platform="linux"))
    r = _payload(await app.call_tool("play", {"query": "queen"}))
    r = r.get("result", r)
    assert r["ok"] and r["backend"] == "stub" and r["track"]["title"] == "Bohemian Rhapsody"
    np = _payload(await app.call_tool("now_playing", {}))
    np = np.get("result", np)
    assert np["status"] == "playing"
    s = _payload(await app.call_tool("search", {"query": "кино"}))
    s = s.get("result", s)
    assert [t["artist"] for t in s["tracks"]] == ["Кино"]
