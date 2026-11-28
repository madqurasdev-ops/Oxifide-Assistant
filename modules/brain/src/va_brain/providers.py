"""LLM provider adapters: OpenAI-compatible (NVIDIA, OpenRouter) and Google Gemini."""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx

from .config import ProviderConfig

Message = dict[str, str]  # {"role": "system"|"user"|"assistant", "content": str}


@dataclass
class ChatResult:
    text: str
    provider: str
    model: str
    usage: dict[str, Any] | None = None
    attempts: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class EmbedResult:
    vectors: list[list[float]]
    provider: str
    model: str

    @property
    def space(self) -> str:
        return f"{self.provider}:{self.model}"

    @property
    def dim(self) -> int:
        return len(self.vectors[0]) if self.vectors else 0


class ProviderError(Exception):
    """Provider failure. `cooldown` = router should skip this provider for a while."""

    def __init__(self, provider: str, message: str, *, status: int | None = None, cooldown: bool = False):
        super().__init__(f"{provider}: {message}")
        self.provider = provider
        self.status = status
        self.cooldown = cooldown


class Provider(Protocol):
    name: str

    @property
    def available(self) -> bool: ...

    @property
    def supports_embeddings(self) -> bool: ...

    async def chat(self, messages: list[Message], *, model: str | None = None,
                   temperature: float | None = None, max_tokens: int | None = None) -> ChatResult: ...

    async def embed(self, texts: list[str]) -> EmbedResult: ...

    async def aclose(self) -> None: ...


class _HttpProvider:
    def __init__(self, cfg: ProviderConfig, timeout_s: float = 60.0, client: httpx.AsyncClient | None = None):
        self.cfg = cfg
        self.name = cfg.name
        self._timeout = timeout_s
        self._client = client

    @property
    def available(self) -> bool:
        return self.cfg.enabled and bool(self.cfg.api_key)

    @property
    def supports_embeddings(self) -> bool:
        return bool(self.cfg.embed_model)

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=self._timeout)
        return self._client

    def _key(self) -> str:
        key = self.cfg.api_key
        if not key:
            raise ProviderError(self.name, f"no API key (set {self.cfg.api_key_env})")
        return key

    async def _post(self, url: str, json: dict, headers: dict[str, str]) -> dict:
        try:
            resp = await self._http().post(url, json=json, headers=headers)
        except httpx.TimeoutException as e:
            raise ProviderError(self.name, f"timeout: {e}", cooldown=True) from e
        except httpx.HTTPError as e:
            raise ProviderError(self.name, f"network error: {e}", cooldown=True) from e
        if resp.status_code >= 400:
            body = resp.text[:300]
            transient = resp.status_code in (401, 403, 408, 429) or resp.status_code >= 500
            raise ProviderError(self.name, f"HTTP {resp.status_code}: {body}",
                                status=resp.status_code, cooldown=transient)
        try:
            return resp.json()
        except ValueError as e:
            raise ProviderError(self.name, "invalid JSON response") from e

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None


class OpenAICompatProvider(_HttpProvider):
    """Any OpenAI-compatible /chat/completions + /embeddings endpoint (NVIDIA NIM, OpenRouter)."""

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._key()}", **self.cfg.extra_headers}

    async def chat(self, messages, *, model=None, temperature=None, max_tokens=None) -> ChatResult:
        model = model or self.cfg.model
        payload: dict[str, Any] = {"model": model, "messages": messages, "stream": False}
        if temperature is not None:
            payload["temperature"] = temperature
        if max_tokens is not None:
            payload["max_tokens"] = max_tokens
        data = await self._post(f"{self.cfg.base_url.rstrip('/')}/chat/completions", payload, self._headers())
        try:
            text = data["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError, TypeError) as e:
            raise ProviderError(self.name, f"unexpected response: {str(data)[:200]}") from e
        return ChatResult(text=text.strip(), provider=self.name, model=model, usage=data.get("usage"))

    async def embed(self, texts: list[str]) -> EmbedResult:
        if not self.supports_embeddings:
            raise ProviderError(self.name, "embeddings not configured")
        payload: dict[str, Any] = {"model": self.cfg.embed_model, "input": texts, "encoding_format": "float"}
        if "nvidia.com" in self.cfg.base_url:
            payload.update(input_type="passage", truncate="END")  # NVIDIA retrieval models need input_type
        data = await self._post(f"{self.cfg.base_url.rstrip('/')}/embeddings", payload, self._headers())
        items = sorted(data.get("data", []), key=lambda d: d.get("index", 0))
        return EmbedResult(vectors=[d["embedding"] for d in items], provider=self.name, model=self.cfg.embed_model)


class GeminiProvider(_HttpProvider):
    """Google Gemini REST API (generateContent / batchEmbedContents)."""

    def _headers(self) -> dict[str, str]:
        return {"x-goog-api-key": self._key(), **self.cfg.extra_headers}

    @staticmethod
    def to_gemini(messages: list[Message]) -> tuple[str | None, list[dict]]:
        system = "\n\n".join(m["content"] for m in messages if m["role"] == "system") or None
        contents = [
            {"role": "model" if m["role"] == "assistant" else "user", "parts": [{"text": m["content"]}]}
            for m in messages if m["role"] != "system"
        ]
        return system, contents

    async def chat(self, messages, *, model=None, temperature=None, max_tokens=None) -> ChatResult:
        model = model or self.cfg.model
        system, contents = self.to_gemini(messages)
        payload: dict[str, Any] = {"contents": contents}
        if system:
            payload["systemInstruction"] = {"parts": [{"text": system}]}
        gen: dict[str, Any] = {}
        if temperature is not None:
            gen["temperature"] = temperature
        if max_tokens is not None:
            gen["maxOutputTokens"] = max_tokens
        if gen:
            payload["generationConfig"] = gen
        url = f"{self.cfg.base_url.rstrip('/')}/models/{model}:generateContent"
        data = await self._post(url, payload, self._headers())
        try:
            parts = data["candidates"][0]["content"]["parts"]
            text = "".join(p.get("text", "") for p in parts)
        except (KeyError, IndexError, TypeError) as e:
            reason = data.get("promptFeedback") or data.get("candidates", [{}])[0].get("finishReason")
            raise ProviderError(self.name, f"no content (reason: {reason})") from e
        return ChatResult(text=text.strip(), provider=self.name, model=model, usage=data.get("usageMetadata"))

    async def embed(self, texts: list[str]) -> EmbedResult:
        if not self.supports_embeddings:
            raise ProviderError(self.name, "embeddings not configured")
        model = self.cfg.embed_model
        payload = {"requests": [{"model": f"models/{model}", "content": {"parts": [{"text": t}]}} for t in texts]}
        url = f"{self.cfg.base_url.rstrip('/')}/models/{model}:batchEmbedContents"
        data = await self._post(url, payload, self._headers())
        return EmbedResult(vectors=[e["values"] for e in data.get("embeddings", [])], provider=self.name, model=model)


class OllamaProvider(OpenAICompatProvider):
    """Local OpenAI-compatible server (Ollama /v1 by default). No key; quick reachability probe first."""

    PROBE_TTL_OK_S = 30.0
    PROBE_TTL_FAIL_S = 10.0

    def __init__(self, cfg: ProviderConfig, timeout_s: float = 60.0, client: httpx.AsyncClient | None = None,
                 clock=time.monotonic):
        super().__init__(cfg, timeout_s, client)
        self._clock = clock
        self._probe: tuple[bool, float, str] | None = None  # (ok, checked_at, error)

    @property
    def available(self) -> bool:
        return self.cfg.enabled  # configured; reachability is checked lazily by probe()

    def _headers(self) -> dict[str, str]:
        key = self.cfg.api_key
        return {**({"Authorization": f"Bearer {key}"} if key else {}), **self.cfg.extra_headers}

    @property
    def last_probe_error(self) -> str | None:
        return self._probe[2] if self._probe and not self._probe[0] else None

    async def probe(self) -> bool:
        """GET {base_url}/models with a short timeout; result cached for a few seconds."""
        now = self._clock()
        if self._probe is not None:
            ok, at, _ = self._probe
            if now - at < (self.PROBE_TTL_OK_S if ok else self.PROBE_TTL_FAIL_S):
                return ok
        err = ""
        try:
            resp = await self._http().get(f"{self.cfg.base_url.rstrip('/')}/models", headers=self._headers(),
                                          timeout=self.cfg.probe_timeout_s)
            ok = resp.status_code < 400
            if not ok:
                err = f"HTTP {resp.status_code}"
        except httpx.HTTPError as e:
            ok, err = False, f"{type(e).__name__}"
        self._probe = (ok, now, err)
        return ok

    async def _ensure_reachable(self) -> None:
        if not await self.probe():
            raise ProviderError(self.name, f"not reachable at {self.cfg.base_url} ({self.last_probe_error})",
                                cooldown=True)

    async def chat(self, messages, *, model=None, temperature=None, max_tokens=None) -> ChatResult:
        await self._ensure_reachable()
        try:
            return await super().chat(messages, model=model, temperature=temperature, max_tokens=max_tokens)
        except ProviderError:
            self._probe = None  # re-check next time
            raise

    async def embed(self, texts: list[str]) -> EmbedResult:
        await self._ensure_reachable()
        return await super().embed(texts)


def build_provider(cfg: ProviderConfig, timeout_s: float) -> Provider:
    if cfg.kind == "ollama":
        return OllamaProvider(cfg, timeout_s)
    if cfg.kind == "openai":
        return OpenAICompatProvider(cfg, timeout_s)
    if cfg.kind == "gemini":
        return GeminiProvider(cfg, timeout_s)
    raise ValueError(f"Unknown provider kind: {cfg.kind}")
