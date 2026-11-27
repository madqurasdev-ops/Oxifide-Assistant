"""Brain MCP tools in-process: complete / complete.cancel / providers.* / models.list."""
import asyncio
import json

import pytest

from va_brain.config import ProviderConfig
from va_brain.providers import ChatResult
from va_brain.router import ProviderRouter
from va_brain.server import create_app


class Slow:
    def __init__(self, name, delay=0.0, model="m1"):
        self.name = name
        self.delay = delay
        self.cfg = ProviderConfig(name=name, kind="openai", base_url="http://x", api_key_env="X", model=model,
                                  embed_model="")
        self.seen = None

    available = True
    supports_embeddings = False

    async def chat(self, messages, *, model=None, temperature=None, max_tokens=None):
        self.seen = messages
        await asyncio.sleep(self.delay)
        return ChatResult(text=f"hi from {self.name}", provider=self.name, model=model or self.cfg.model)

    async def aclose(self):
        pass


def structured(result):
    """Structured tool result across SDK versions (mcp 2.x CallToolResult / mcp 1.x tuple)."""
    if isinstance(result, tuple):
        return result[1]
    sc = getattr(result, "structured_content", None) or getattr(result, "structuredContent", None)
    return sc if sc is not None else json.loads(result.content[0].text)


def app_with(*providers):
    return create_app(ProviderRouter({p.name: p for p in providers}, [p.name for p in providers], cooldown_s=30))


async def test_complete_system_and_preferred_provider():
    a, b = Slow("a"), Slow("b")
    app = app_with(a, b)
    out = structured(await app.call_tool("complete", {"messages": [{"role": "user", "content": "x"}], "system": "S",
                                                      "preferred_provider": "b", "request_id": "r1"}))
    assert out["provider"] == "b" and out["request_id"] == "r1" and out["finish_reason"] is None
    assert b.seen[0] == {"role": "system", "content": "S"}
    out = structured(await app.call_tool("complete", {"messages": [{"role": "user", "content": "x"}]}))
    assert out["provider"] == "a" and out["request_id"]


async def test_complete_rejects_tools():
    with pytest.raises(Exception, match="not supported"):
        await app_with(Slow("a")).call_tool("complete", {"messages": [], "tools": [{"name": "t"}]})


async def test_complete_cancel():
    app = app_with(Slow("a", delay=5))
    call = asyncio.create_task(app.call_tool("complete", {"messages": [], "request_id": "slow"}))
    await asyncio.sleep(0.1)
    assert structured(await app.call_tool("complete.cancel", {"request_id": "slow"})) == {"cancelled": True}
    with pytest.raises(Exception, match="Cancelled"):
        await asyncio.wait_for(call, 2)
    assert structured(await app.call_tool("complete.cancel", {"request_id": "slow"})) == {"cancelled": False}


async def test_providers_status_set_order_models():
    app = app_with(Slow("a", model="ma"), Slow("b", model="mb"))
    st = structured(await app.call_tool("providers.status", {}))
    assert st["order"] == ["a", "b"]
    assert st["providers"][0]["circuit"] == "closed" and st["providers"][0]["model"] == "ma"
    assert structured(await app.call_tool("providers.set_order", {"order": ["b", "a"]})) == {"order": ["b", "a"]}
    with pytest.raises(Exception, match="Invalid provider order"):
        await app.call_tool("providers.set_order", {"order": ["zzz"]})
    models = structured(await app.call_tool("models.list", {"provider": "b"}))["models"]
    assert models == [{"provider": "b", "model": "mb", "kind": "chat"}]
    health = structured(await app.call_tool("health", {}))
    assert health["ok"] is True and health["version"]
