"""MCP server for the Brain module (stdio)."""
from __future__ import annotations

import logging
import sys
from typing import Any

from ._mcp_compat import create_server, expose_errors
from .config import load_config
from .providers import build_provider
from .router import AllProvidersFailed, ProviderRouter

EXPECTED = (AllProvidersFailed, ValueError, KeyError)

log = logging.getLogger("va_brain")

SUMMARY_INSTRUCTION = (
    "Summarize the dialog below between the user and the assistant. Keep facts about the user, "
    "their preferences, decisions, open tasks and promises. Omit small talk. "
    "Write at most {max_words} words in {language}."
)


def build_router() -> ProviderRouter:
    cfg = load_config()
    providers = {name: build_provider(pc, cfg.timeout_s) for name, pc in cfg.providers.items()}
    return ProviderRouter(
        providers, cfg.order, cfg.cooldown_s,
        on_fallback=lambda a, b, why: log.warning("fallback %s -> %s (%s)", a, b, why),
    )


def format_dialog(messages: list[dict[str, str]]) -> str:
    return "\n".join(f"{m['role']}: {m['content']}" for m in messages if m.get("role") != "system")


def create_app(router: ProviderRouter | None = None) -> Any:
    router = router or build_router()
    mcp = create_server("va-brain", "Cloud LLMs (NVIDIA, Gemini, OpenRouter) with automatic fallback.")

    @mcp.tool()
    @expose_errors(*EXPECTED)
    async def chat(messages: list[dict[str, str]], provider: str | None = None, model: str | None = None,
                   temperature: float | None = None, max_tokens: int | None = None) -> dict[str, Any]:
        """Chat completion with provider fallback. messages: [{role, content}]."""
        r = await router.chat(messages, provider=provider, model=model,
                              temperature=temperature, max_tokens=max_tokens)
        return {"text": r.text, "provider": r.provider, "model": r.model, "usage": r.usage, "attempts": r.attempts}

    @mcp.tool()
    @expose_errors(*EXPECTED)
    async def embed(texts: list[str], provider: str | None = None) -> dict[str, Any]:
        """Embeddings with fallback. Vectors are only comparable within the same 'space'."""
        r = await router.embed(texts, provider=provider)
        return {"vectors": r.vectors, "space": r.space, "dim": r.dim, "provider": r.provider, "model": r.model}

    @mcp.tool()
    @expose_errors(*EXPECTED)
    async def summarize(messages: list[dict[str, str]], instruction: str | None = None,
                        max_words: int = 120, language: str | None = None) -> dict[str, Any]:
        """Summarize dialog messages (for memory compaction)."""
        prompt = (instruction or SUMMARY_INSTRUCTION).format(max_words=max_words, language=language or "the dialog's language")
        r = await router.chat(
            [{"role": "system", "content": prompt}, {"role": "user", "content": format_dialog(messages)}],
            temperature=0.2, max_tokens=max(64, max_words * 3),
        )
        return {"summary": r.text, "provider": r.provider, "model": r.model}

    @mcp.tool()
    @expose_errors(*EXPECTED)
    def list_providers() -> dict[str, Any]:
        """Provider order, key presence and cooldown state."""
        return router.status()

    return mcp


def main() -> None:
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    create_app().run()


if __name__ == "__main__":
    main()
