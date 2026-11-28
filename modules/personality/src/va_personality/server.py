"""MCP server for the Personality module (stdio). Tool names/schemas: shared/contracts/personality.json."""
from __future__ import annotations

import logging
import sys
from typing import Any

from . import __version__
from ._mcp_compat import create_server, expose_errors, health_payload
from .config import load_config
from .service import PersonalityService

EXPECTED = (KeyError, ValueError, RuntimeError)


def create_app(service: PersonalityService | None = None) -> Any:
    svc = service or PersonalityService(load_config())
    mcp = create_server("va-personality", "Persona and prompt composition. Memory is provided by the host (modules/memory).")

    @mcp.tool(name="health")
    def health() -> dict[str, Any]:
        """Liveness, version, RSS."""
        return health_payload(__version__, f"persona={svc.persona.name}")

    @mcp.tool(name="persona.get")
    def persona_get() -> dict[str, Any]:
        """Current persona."""
        return svc.persona_dict()

    @mcp.tool(name="persona.set")
    @expose_errors(*EXPECTED)
    def persona_set(name: str | None = None, style: str | None = None, system_prompt: str | None = None,
                    language: str | None = None, temperature: float | None = None,
                    max_tokens: int | None = None) -> dict[str, Any]:
        """Override persona fields (only the given ones); persisted."""
        patch = {k: v for k, v in {"name": name, "style": style, "system_prompt": system_prompt, "language": language,
                                   "temperature": temperature, "max_tokens": max_tokens}.items() if v is not None}
        svc.update_persona(patch)
        return svc.persona_dict()

    @mcp.tool(name="persona.compose")
    @expose_errors(*EXPECTED)
    def persona_compose(user_text: str, profile: dict[str, Any] | None = None,
                        memories: list[dict[str, Any]] | None = None, locale: str | None = None,
                        summary: str | None = None, history: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        """System prompt + messages for brain.complete from persona + memory data supplied by the host."""
        return svc.compose(user_text, profile, memories, locale, summary, history)

    @mcp.tool(name="persona.reset")
    def persona_reset() -> dict[str, Any]:
        """Back to the default persona (drops the override)."""
        svc.reset_persona()
        return svc.persona_dict()

    return mcp


def main() -> None:
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    create_app().run()


if __name__ == "__main__":
    main()
