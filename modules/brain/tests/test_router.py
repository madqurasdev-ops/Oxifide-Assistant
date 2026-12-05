import httpx
import pytest

from va_brain.config import ProviderConfig, load_config
from va_brain.providers import ChatResult, EmbedResult, GeminiProvider, OpenAICompatProvider, ProviderError
from va_brain.router import AllProvidersFailed, ProviderRouter


class FakeProvider:
    def __init__(self, name, *, fail=None, available=True, embeddings=True):
        self.name = name
        self.fail = fail
        self._available = available
        self._emb = embeddings
        self.calls = 0

    @property
    def available(self):
        return self._available

    @property
    def supports_embeddings(self):
        return self._emb

    async def chat(self, messages, *, model=None, temperature=None, max_tokens=None):
        self.calls += 1
        if self.fail:
            raise self.fail
        return ChatResult(text=f"hi from {self.name}", provider=self.name, model=model or "m")

    async def embed(self, texts):
        self.calls += 1
        if self.fail:
            raise self.fail
        return EmbedResult(vectors=[[1.0, 0.0]] * len(texts), provider=self.name, model="e")

    async def aclose(self):
        pass


class Clock:
    t = 0.0

    def __call__(self):
        return self.t


MSG = [{"role": "user", "content": "hello"}]


def make(*providers, clock=None):
    return ProviderRouter({p.name: p for p in providers}, [p.name for p in providers], cooldown_s=30,
                          clock=clock or Clock())


async def test_first_provider_wins():
    a, b = FakeProvider("a"), FakeProvider("b")
    r = await make(a, b).chat(MSG)
    assert r.provider == "a" and b.calls == 0
    assert r.attempts == [{"provider": "a", "ok": True, "error": None}]


async def test_fallback_on_error_and_cooldown():
    clock = Clock()
    a = FakeProvider("a", fail=ProviderError("a", "HTTP 429", status=429, cooldown=True))
    b = FakeProvider("b")
    router = make(a, b, clock=clock)
    r = await router.chat(MSG)
    assert r.provider == "b" and [x["ok"] for x in r.attempts] == [False, True]
    await router.chat(MSG)
    assert a.calls == 1  # skipped while cooling down
    clock.t = 31
    await router.chat(MSG)
    assert a.calls == 2


async def test_non_cooldown_error_still_falls_back_without_cooldown():
    a = FakeProvider("a", fail=ProviderError("a", "HTTP 400", status=400))
    b = FakeProvider("b")
    router = make(a, b)
    assert (await router.chat(MSG)).provider == "b"
    await router.chat(MSG)
    assert a.calls == 2


async def test_unavailable_provider_skipped():
    a, b = FakeProvider("a", available=False), FakeProvider("b")
    assert (await make(a, b).chat(MSG)).provider == "b"
    assert a.calls == 0


async def test_all_failed():
    a = FakeProvider("a", fail=ProviderError("a", "boom", cooldown=True))
    b = FakeProvider("b", fail=ProviderError("b", "boom", cooldown=True))
    with pytest.raises(AllProvidersFailed) as ei:
        await make(a, b).chat(MSG)
    assert len(ei.value.attempts) == 2


async def test_all_cooling_down_still_retries():
    clock = Clock()
    a = FakeProvider("a", fail=ProviderError("a", "x", cooldown=True))
    router = make(a, clock=clock)
    with pytest.raises(AllProvidersFailed):
        await router.chat(MSG)
    a.fail = None
    assert (await router.chat(MSG)).provider == "a"


async def test_forced_provider_no_fallback():
    a, b = FakeProvider("a"), FakeProvider("b", fail=ProviderError("b", "x"))
    with pytest.raises(AllProvidersFailed):
        await make(a, b).chat(MSG, provider="b")
    assert a.calls == 0


async def test_embed_skips_providers_without_embeddings():
    a, b = FakeProvider("a", embeddings=False), FakeProvider("b")
    r = await make(a, b).embed(["x", "y"])
    assert r.provider == "b" and r.dim == 2 and r.space == "b:e"


def test_gemini_message_conversion():
    system, contents = GeminiProvider.to_gemini(
        [{"role": "system", "content": "S"}, {"role": "user", "content": "u"}, {"role": "assistant", "content": "a"}])
    assert system == "S"
    assert [c["role"] for c in contents] == ["user", "model"]


async def test_openai_compat_provider_http(monkeypatch):
    monkeypatch.setenv("TEST_KEY", "secret")
    seen = {}

    def handler(request: httpx.Request):
        seen["auth"] = request.headers["authorization"]
        seen["url"] = str(request.url)
        if request.url.path.endswith("/chat/completions"):
            return httpx.Response(200, json={"choices": [{"message": {"content": " ok "}}], "usage": {"t": 1}})
        return httpx.Response(429, text="slow down")

    cfg = ProviderConfig("nv", "openai", "https://integrate.api.nvidia.com/v1", "TEST_KEY", "m1", "e1")
    p = OpenAICompatProvider(cfg, client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    r = await p.chat(MSG)
    assert r.text == "ok" and seen["auth"] == "Bearer secret" and seen["url"].endswith("/v1/chat/completions")
    with pytest.raises(ProviderError) as ei:
        await p.embed(["x"])
    assert ei.value.status == 429 and ei.value.cooldown


async def test_missing_key_raises(monkeypatch):
    monkeypatch.delenv("NOPE_KEY", raising=False)
    p = OpenAICompatProvider(ProviderConfig("x", "openai", "http://x", "NOPE_KEY", "m"))
    assert not p.available
    with pytest.raises(ProviderError):
        await p.chat(MSG)


def test_config_env_order(monkeypatch, tmp_path):
    monkeypatch.setenv("BRAIN_PROVIDER_ORDER", "gemini, nvidia")
    cfg_file = tmp_path / "brain.toml"
    cfg_file.write_text('[providers.gemini]\nmodel = "gemini-x"\n')
    cfg = load_config(cfg_file)
    assert cfg.order == ["gemini", "nvidia"]
    assert cfg.providers["gemini"].model == "gemini-x"
    assert cfg.providers["nvidia"].base_url.startswith("https://integrate.api.nvidia.com")


async def test_preferred_provider_first_then_fallback():
    a, b = FakeProvider("a"), FakeProvider("b", fail=ProviderError("b", "429", status=429, cooldown=True))
    r = await make(a, b).chat(MSG, preferred="b")
    assert r.provider == "a" and [x["provider"] for x in r.attempts] == ["b", "a"]


def test_status_reports_circuit_and_last_error():
    import asyncio

    clock = Clock()
    a, b = FakeProvider("a", fail=ProviderError("a", "429", status=429, cooldown=True)), FakeProvider("b")
    router = make(a, b, clock=clock)
    asyncio.run(router.chat(MSG))
    st = {p["name"]: p for p in router.status()["providers"]}
    assert st["a"]["circuit"] == "open" and "429" in st["a"]["last_error"]
    assert st["b"]["circuit"] == "closed" and st["b"]["last_error"] is None
