"""MCP server for the Brain module (stdio). Tool names/schemas: shared/contracts/brain.json."""
from __future__ import annotations

import asyncio
import logging
import sys
import uuid
from typing import Any

from . import __version__
from ._mcp_compat import ToolError, create_server, expose_errors, health_payload
from .config import load_config
from .providers import build_provider
from .router import AllProvidersFailed, ProviderRouter

EXPECTED = (AllProvidersFailed, ValueError, KeyError)

log = logging.getLogger("va_brain")


def build_router() -> ProviderRouter:
    cfg = load_config()
    providers = {name: build_provider(pc, cfg.timeout_s) for name, pc in cfg.providers.items()}
    return ProviderRouter(
        providers, cfg.order, cfg.cooldown_s,
        on_fallback=lambda a, b, why: log.warning("fallback %s -> %s (%s)", a, b, why),
    )


def create_app(router: ProviderRouter | None = None) -> Any:
    router = router or build_router()
    mcp = create_server("va-brain", "Cloud LLMs (NVIDIA, Gemini, OpenRouter) with automatic fallback.")
    running: dict[str, asyncio.Task] = {}
    cancelled: set[str] = set()

    @mcp.tool(name="health")
    def health() -> dict[str, Any]:
        """Liveness, version, RSS; detail lists providers with a key."""
        st = router.status()
        keyed = [p["name"] for p in st["providers"] if p["has_key"]]
        return health_payload(__version__, "providers with key: " + (", ".join(keyed) or "none"))

    @mcp.tool(name="complete")
    @expose_errors(*EXPECTED)
    async def complete(messages: list[dict[str, str]], system: str | None = None, stream: bool = False,
                       max_tokens: int | None = None, tools: list[dict[str, Any]] | None = None,
                       preferred_provider: str | None = None, request_id: str | None = None,
                       temperature: float | None = None, model: str | None = None) -> dict[str, Any]:
        """Chat completion with provider fallback. messages: [{role, content}]. stream: v1 returns the final text only."""
        if tools:
            raise ValueError("tool calling is not supported in v1 (contract: brain.complete.tools is planned)")
        rid = request_id or uuid.uuid4().hex
        if rid in running:
            raise ValueError(f"request_id already running: {rid}")
        msgs = ([{"role": "system", "content": system}] if system else []) + list(messages)
        task = asyncio.ensure_future(router.chat(msgs, model=model, temperature=temperature, max_tokens=max_tokens,
                                                 preferred=preferred_provider))
        running[rid] = task
        try:
            r = await task
        except asyncio.CancelledError:
            current = asyncio.current_task()
            if rid in cancelled and not (current and current.cancelling()):
                raise ToolError(f"Cancelled: request {rid} cancelled by complete.cancel") from None
            task.cancel()
            raise
        finally:
            running.pop(rid, None)
            cancelled.discard(rid)
        return {"request_id": rid, "text": r.text, "provider": r.provider, "model": r.model, "usage": r.usage,
                "finish_reason": None, "attempts": r.attempts}

    @mcp.tool(name="complete.cancel")
    def complete_cancel(request_id: str) -> dict[str, Any]:
        """Cancel a running complete by request_id."""
        task = running.get(request_id)
        if task is None or task.done():
            return {"cancelled": False}
        cancelled.add(request_id)
        task.cancel()
        return {"cancelled": True}

    @mcp.tool(name="providers.status")
    def providers_status() -> dict[str, Any]:
        """Provider order, key presence (never the key), cooldown/circuit state, last error."""
        return router.status()

    @mcp.tool(name="providers.set_order")
    @expose_errors(*EXPECTED)
    def providers_set_order(order: list[str]) -> dict[str, Any]:
        """Set the fallback order (runtime only; persistent order lives in brain.toml)."""
        return {"order": router.set_order(order)}

    @mcp.tool(name="models.list")
    @expose_errors(*EXPECTED)
    def models_list(provider: str | None = None) -> dict[str, Any]:
        """Configured chat/embedding models per provider."""
        return {"models": router.models(provider)}

    @mcp.tool(name="embed")
    @expose_errors(*EXPECTED)
    async def embed(texts: list[str], provider: str | None = None) -> dict[str, Any]:
        """Embeddings with fallback. Vectors are only comparable within the same 'space'."""
        r = await router.embed(texts, provider=provider)
        return {"vectors": r.vectors, "space": r.space, "dim": r.dim, "provider": r.provider, "model": r.model}

    return mcp


def main() -> None:
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    create_app().run()


if __name__ == "__main__":
    main()
