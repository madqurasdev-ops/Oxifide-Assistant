"""Ordered fallback between providers with per-provider cooldown."""
from __future__ import annotations

import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any, TypeVar

from .providers import ChatResult, EmbedResult, Message, Provider, ProviderError

log = logging.getLogger("va_brain.router")
T = TypeVar("T")


class AllProvidersFailed(Exception):
    def __init__(self, attempts: list[dict[str, Any]]):
        details = "; ".join(f"{a['provider']}: {a['error']}" for a in attempts) or (
            "no available providers (set NVIDIA_API_KEY / GEMINI_API_KEY / OPENROUTER_API_KEY or enable ollama)")
        super().__init__(f"All providers failed: {details}")
        self.attempts = attempts


class ProviderRouter:
    def __init__(self, providers: dict[str, Provider], order: list[str], cooldown_s: float = 60.0,
                 clock: Callable[[], float] = time.monotonic,
                 on_fallback: Callable[[str, str, str], None] | None = None):
        self.providers = providers
        self.order = order
        self.cooldown_s = cooldown_s
        self._clock = clock
        self._cooldown_until: dict[str, float] = {}
        self._last_error: dict[str, str] = {}
        self._on_fallback = on_fallback

    def _in_cooldown(self, name: str) -> bool:
        return self._cooldown_until.get(name, 0.0) > self._clock()

    def set_order(self, order: list[str]) -> list[str]:
        unknown = [n for n in order if n not in self.providers]
        if unknown or not order or len(set(order)) != len(order):
            raise ValueError(f"Invalid provider order {order!r}; known: {sorted(self.providers)}")
        self.order = list(order)
        return self.order

    def _candidates(self, forced: str | None, need_embed: bool, preferred: str | None = None) -> list[Provider]:
        if forced:
            if forced not in self.providers:
                raise ValueError(f"Unknown provider: {forced}")
            return [self.providers[forced]]
        order = self.order
        if preferred and preferred != "auto":
            if preferred not in self.providers:
                raise ValueError(f"Unknown provider: {preferred}")
            order = [preferred, *[n for n in self.order if n != preferred]]
        result = []
        for name in order:
            p = self.providers[name]
            if p.available and not self._in_cooldown(name) and (p.supports_embeddings or not need_embed):
                result.append(p)
        if not result:  # everything cooling down: retry available ones rather than fail fast
            result = [self.providers[n] for n in order
                      if self.providers[n].available and (self.providers[n].supports_embeddings or not need_embed)]
        return result

    async def _run(self, candidates: list[Provider], call: Callable[[Provider], Awaitable[T]]) -> tuple[T, list]:
        attempts: list[dict[str, Any]] = []
        for i, p in enumerate(candidates):
            try:
                result = await call(p)
                self._last_error.pop(p.name, None)
                attempts.append({"provider": p.name, "ok": True, "error": None})
                return result, attempts
            except ProviderError as e:
                log.warning("provider %s failed: %s", p.name, e)
                attempts.append({"provider": p.name, "ok": False, "error": str(e)})
                self._last_error[p.name] = str(e)
                if e.cooldown:
                    self._cooldown_until[p.name] = self._clock() + self.cooldown_s
                if self._on_fallback and i + 1 < len(candidates):
                    self._on_fallback(p.name, candidates[i + 1].name, str(e))
        raise AllProvidersFailed(attempts)

    async def chat(self, messages: list[Message], *, provider: str | None = None, model: str | None = None,
                   temperature: float | None = None, max_tokens: int | None = None,
                   preferred: str | None = None) -> ChatResult:
        """provider = forced (no fallback); preferred = tried first, the rest of `order` stays as fallback."""
        if model and not provider:  # a model name only makes sense for one provider
            provider = preferred if preferred and preferred != "auto" else (self.order[0] if self.order else None)
        result, attempts = await self._run(
            self._candidates(provider, need_embed=False, preferred=preferred),
            lambda p: p.chat(messages, model=model, temperature=temperature, max_tokens=max_tokens),
        )
        result.attempts = attempts
        return result

    async def embed(self, texts: list[str], *, provider: str | None = None) -> EmbedResult:
        result, _ = await self._run(self._candidates(provider, need_embed=True), lambda p: p.embed(texts))
        return result

    def models(self, provider: str | None = None) -> list[dict[str, str]]:
        if provider and provider not in self.providers:
            raise ValueError(f"Unknown provider: {provider}")
        out = []
        for n in self.order if not provider else [provider]:
            cfg = getattr(self.providers[n], "cfg", None)
            if cfg is None:
                continue
            if cfg.model:
                out.append({"provider": n, "model": cfg.model, "kind": "chat"})
            if cfg.embed_model:
                out.append({"provider": n, "model": cfg.embed_model, "kind": "embed"})
        return out

    def configured(self) -> list[str]:
        """Providers that could be tried at all (cloud: key set; local: enabled)."""
        return [n for n in self.order if self.providers[n].available]

    def status(self) -> dict[str, Any]:
        now = self._clock()
        return {
            "order": self.order,
            "providers": [
                {
                    "name": n,
                    "has_key": self.providers[n].available,
                    "embeddings": self.providers[n].supports_embeddings,
                    "cooldown_left_s": max(0.0, round(self._cooldown_until.get(n, 0.0) - now, 1)),
                    "circuit": "open" if self._in_cooldown(n) else "closed",
                    "last_error": self._last_error.get(n),
                    "model": getattr(getattr(self.providers[n], "cfg", None), "model", ""),
                    "local": bool(getattr(getattr(self.providers[n], "cfg", None), "is_local", False)),
                }
                for n in self.order
            ],
        }

    async def aclose(self) -> None:
        for p in self.providers.values():
            await p.aclose()
