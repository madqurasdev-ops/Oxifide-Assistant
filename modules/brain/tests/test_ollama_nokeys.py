import json

import httpx
import pytest

from va_brain.config import DEFAULT_ORDER, ProviderConfig, load_config
from va_brain.providers import OllamaProvider, ProviderError, build_provider
from va_brain.router import ProviderRouter
from va_brain.server import create_app, no_brain_result

KEYS = ("NVIDIA_API_KEY", "GEMINI_API_KEY", "OPENROUTER_API_KEY", "OLLAMA_API_KEY", "BRAIN_OLLAMA",
        "OLLAMA_BASE_URL", "OLLAMA_MODEL", "BRAIN_PROVIDER_ORDER", "BRAIN_CONFIG", "BRAIN_LOCAL_SKILLS")


@pytest.fixture(autouse=True)
def clean_env(monkeypatch, tmp_path):
    for k in KEYS:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.chdir(tmp_path)  # no stray brain.toml


def ollama_cfg(**kw):
    base = dict(name="ollama", kind="ollama", base_url="http://localhost:11434/v1", api_key_env="OLLAMA_API_KEY",
                model="qwen2.5:7b-instruct", enabled=True, probe_timeout_s=0.5)
    base.update(kw)
    return ProviderConfig(**base)


class Clock:
    t = 0.0

    def __call__(self):
        return self.t


# ---- config ------------------------------------------------------------------------------------

def test_ollama_disabled_by_default_and_order_unchanged():
    cfg = load_config(None)
    assert cfg.order == DEFAULT_ORDER == ["nvidia", "gemini", "openrouter"]
    assert cfg.providers["ollama"].enabled is False
    assert build_provider(cfg.providers["ollama"], 60).available is False


def test_ollama_enabled_by_env_goes_last(monkeypatch):
    monkeypatch.setenv("BRAIN_OLLAMA", "1")
    monkeypatch.setenv("OLLAMA_MODEL", "llama3.1:8b")
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://127.0.0.1:9999/v1")
    cfg = load_config(None)
    assert cfg.order == ["nvidia", "gemini", "openrouter", "ollama"]
    o = cfg.providers["ollama"]
    assert (o.model, o.base_url, o.is_local) == ("llama3.1:8b", "http://127.0.0.1:9999/v1", True)


def test_ollama_from_toml_keeps_explicit_position(tmp_path):
    p = tmp_path / "brain.toml"
    p.write_text('order = ["ollama", "gemini"]\n[providers.ollama]\nenabled = true\nmodel = "m"\n', encoding="utf-8")
    cfg = load_config(p)
    assert cfg.order == ["ollama", "gemini"] and cfg.providers["ollama"].model == "m"


# ---- provider (mocked HTTP) --------------------------------------------------------------------

def make_ollama(handler, clock=None):
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return OllamaProvider(ollama_cfg(), 60, client=client, clock=clock or Clock())


async def test_ollama_chat_without_key_after_probe():
    seen = []

    def handler(req: httpx.Request):
        seen.append((req.method, req.url.path, req.headers.get("authorization")))
        if req.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "qwen2.5:7b-instruct"}]})
        body = json.loads(req.content)
        assert body["model"] == "qwen2.5:7b-instruct"
        return httpx.Response(200, json={"choices": [{"message": {"content": " привет "}}]})

    p = make_ollama(handler)
    assert p.available
    r = await p.chat([{"role": "user", "content": "hi"}])
    assert (r.text, r.provider) == ("привет", "ollama")
    assert [s[:2] for s in seen] == [("GET", "/v1/models"), ("POST", "/v1/chat/completions")]
    assert all(s[2] is None for s in seen)  # no Authorization header without a key
    await p.chat([{"role": "user", "content": "again"}])
    assert sum(1 for s in seen if s[1].endswith("/models")) == 1  # probe cached


async def test_ollama_unreachable_fails_fast_with_cooldown():
    calls = []

    def handler(req):
        calls.append(req.url.path)
        raise httpx.ConnectError("refused", request=req)

    clock = Clock()
    p = make_ollama(handler, clock)
    with pytest.raises(ProviderError) as e:
        await p.chat([{"role": "user", "content": "hi"}])
    assert e.value.cooldown and "not reachable" in str(e.value)
    assert calls == ["/v1/models"]  # never tried the slow chat endpoint
    with pytest.raises(ProviderError):
        await p.chat([{"role": "user", "content": "hi"}])
    assert len(calls) == 1  # failed probe cached
    clock.t = 60
    with pytest.raises(ProviderError):
        await p.chat([{"role": "user", "content": "hi"}])
    assert len(calls) == 2


async def test_ollama_probe_timeout_is_short():
    seen = {}

    def handler(req):
        seen["timeout"] = req.extensions.get("timeout")
        raise httpx.ReadTimeout("slow", request=req)

    p = make_ollama(handler)
    assert await p.probe() is False
    assert seen["timeout"]["connect"] == 0.5


# ---- no keys -> honest in-character answer, not an error ---------------------------------------

def tool_payload(result):
    if isinstance(result, tuple):
        result = result[1] if isinstance(result[1], dict) else result[0]
    structured = getattr(result, "structuredContent", None)
    if structured:
        result = structured
    elif hasattr(result, "content"):
        assert not getattr(result, "isError", False), result
        result = result.content
    if isinstance(result, list):
        result = json.loads(result[0].text)
    if isinstance(result, dict) and "result" in result and "text" not in result:
        result = result["result"]
    return result


async def chat(text):
    app = create_app()
    return tool_payload(await app.call_tool("complete", {"messages": [{"role": "user", "content": text}]}))


async def test_no_keys_chat_says_brain_not_configured():
    r = await chat("Расскажи про себя")
    assert r["provider"] == "none" and r["skill"]["name"] == "brain_not_configured"
    assert "Мозги" in r["text"] and "ключ" in r["text"]
    assert "NVIDIA_API_KEY" in r["skill"]["display"] and ".env" in r["skill"]["display"]
    assert "Error" not in r["text"] and "API_KEY" not in r["text"]  # spoken text: no env var names


async def test_no_keys_local_skill_still_works():
    r = await chat("Который час?")
    assert r["provider"] == "local" and r["skill"]["name"] == "time"


async def test_only_ollama_enabled_but_down(monkeypatch):
    monkeypatch.setenv("BRAIN_OLLAMA", "1")
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://127.0.0.1:9/v1")  # discard port: nothing listens
    r = await chat("Расскажи про себя")
    assert r["skill"]["name"] == "brain_unavailable" and "Ollama" in r["text"]
    assert "127.0.0.1:9" in r["skill"]["display"]


class Failing:
    def __init__(self, name):
        self.name = name

    available = True
    supports_embeddings = False

    async def chat(self, *a, **k):
        raise ProviderError(self.name, "HTTP 401: bad key nvapi-SECRETSECRETSECRET", status=401, cooldown=True)

    async def aclose(self):
        pass


async def test_keys_set_but_all_fail_gives_unavailable_and_hides_secrets():
    router = ProviderRouter({"nvidia": Failing("nvidia")}, ["nvidia"])
    app = create_app(router=router, local_skills=True)
    r = tool_payload(await app.call_tool("complete", {"messages": [{"role": "user", "content": "привет"}]}))
    assert r["skill"]["name"] == "brain_unavailable" and r["provider"] == "none"
    assert "SECRETSECRET" not in r["skill"]["display"] and "nvidia" in r["skill"]["display"]
    assert r["attempts"][0]["ok"] is False


def test_no_brain_result_shape():
    router = ProviderRouter({}, [])
    r = no_brain_result(router, [])
    assert set(r) >= {"text", "provider", "model", "usage", "attempts", "skill"}
