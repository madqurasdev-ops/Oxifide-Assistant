"""MCP server for the Personality module (stdio)."""
from __future__ import annotations

import logging
import sys
from dataclasses import asdict
from typing import Any

from ._mcp_compat import create_server, expose_errors
from .config import load_config
from .embeddings import build_embedder
from .memory import MemoryStore
from .service import PersonalityService

EXPECTED = (KeyError, ValueError, RuntimeError)


def build_service() -> PersonalityService:
    cfg = load_config()
    return PersonalityService(cfg, MemoryStore(cfg.db_path), build_embedder(cfg.embedding))


def create_app(service: PersonalityService | None = None) -> Any:
    svc = service or build_service()
    mcp = create_server("va-personality", "Persona, dialog memory (vector + summaries) and prompt context building.")

    @mcp.tool()
    @expose_errors(*EXPECTED)
    def build_context(user_text: str, session_id: str = "default",
                      query_embedding: dict[str, Any] | None = None) -> dict[str, Any]:
        """Messages for Brain.chat: persona + summary + relevant memories + recent turns + user_text."""
        return svc.build_context(user_text, session_id, query_embedding)

    @mcp.tool()
    @expose_errors(*EXPECTED)
    def remember(user_text: str, assistant_text: str, session_id: str = "default") -> dict[str, Any]:
        """Store a finished turn; may return summarize_request for the host to fulfil."""
        return svc.remember(user_text, assistant_text, session_id)

    @mcp.tool()
    @expose_errors(*EXPECTED)
    def apply_summary(request_id: str, summary: str) -> dict[str, Any]:
        """Save the Brain's summary for a summarize_request."""
        return svc.apply_summary(request_id, summary)

    @mcp.tool()
    @expose_errors(*EXPECTED)
    def store_embeddings(items: list[dict[str, Any]], space: str) -> dict[str, Any]:
        """Attach external vectors: items=[{memory_id, vector}]."""
        return svc.store_embeddings(items, space)

    @mcp.tool()
    @expose_errors(*EXPECTED)
    def memory_add(text: str, kind: str = "fact") -> dict[str, Any]:
        """Add a long-term memory (fact about the user, preference, ...)."""
        return svc.memory_add(text, kind)

    @mcp.tool()
    @expose_errors(*EXPECTED)
    def memory_search(query: str, k: int = 5, query_embedding: dict[str, Any] | None = None) -> dict[str, Any]:
        """Vector search over long-term memories."""
        hits = svc.search(query, k, query_embedding)
        return {"results": [{"memory_id": h.id, "kind": h.kind, "text": h.text, "score": h.score} for h in hits]}

    @mcp.tool()
    def memory_forget(memory_id: int) -> dict[str, Any]:
        """Delete a memory by id."""
        return {"deleted": svc.store.delete_memory(memory_id)}

    @mcp.tool()
    def get_persona() -> dict[str, Any]:
        """Current persona."""
        return asdict(svc.persona)

    @mcp.tool()
    @expose_errors(*EXPECTED)
    def update_persona(patch: dict[str, Any]) -> dict[str, Any]:
        """Patch persona fields (name, language, style, system_prompt, temperature, max_tokens); persisted."""
        return asdict(svc.update_persona(patch))

    @mcp.tool()
    def stats() -> dict[str, Any]:
        """Memory counters and embedding space."""
        return svc.stats()

    return mcp


def main() -> None:
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    create_app().run()


if __name__ == "__main__":
    main()
