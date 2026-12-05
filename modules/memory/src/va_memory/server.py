"""MCP server for the Memory module (stdio). Tool names/schemas: shared/contracts/memory.json."""
from __future__ import annotations

import logging
import sys
from typing import Any

from . import __version__
from ._mcp_compat import create_server, expose_errors, health_payload
from .config import load_config
from .embeddings import build_embedder
from .service import MemoryService
from .store import MemoryStore

EXPECTED = (KeyError, ValueError, RuntimeError)


def build_service() -> MemoryService:
    cfg = load_config()
    return MemoryService(cfg, MemoryStore(cfg.db_path), build_embedder(cfg.embedding))


def create_app(service: MemoryService | None = None) -> Any:
    svc = service or build_service()
    mcp = create_server("va-memory", "Dialog log, vector memory (local-hash embeddings by default) and session summaries.")

    @mcp.tool(name="health")
    def health() -> dict[str, Any]:
        """Liveness, version, RSS."""
        st = svc.stats()
        return health_payload(__version__, f"memories={st['memories']} messages={st['messages']} space={st['embedding_space']}")

    @mcp.tool(name="search")
    @expose_errors(*EXPECTED)
    def search(query: str, k: int | None = None, kinds: list[str] | None = None,
               query_embedding: dict[str, Any] | None = None, min_score: float | None = None,
               exclude_ids: list[str] | None = None) -> dict[str, Any]:
        """Vector search over memories -> {hits: [{id, kind, text, score, ts}]}."""
        return svc.search(query, k, kinds, query_embedding, min_score, exclude_ids)

    @mcp.tool(name="get_profile")
    def get_profile() -> dict[str, Any]:
        """Facts about the user (kind=profile) + notes."""
        return svc.get_profile()

    @mcp.tool(name="ingest")
    @expose_errors(*EXPECTED)
    def ingest(role: str, text: str, session_id: str, ts: str | None = None) -> dict[str, Any]:
        """Append one dialog message; returns needs_summary when the host should call summarize_now."""
        return svc.ingest(role, text, session_id, ts)

    @mcp.tool(name="remember")
    @expose_errors(*EXPECTED)
    def remember(text: str, kind: str = "profile") -> dict[str, Any]:
        """Explicit 'remember that ...' (profile fact by default)."""
        return svc.remember(text, kind)

    @mcp.tool(name="forget")
    @expose_errors(*EXPECTED)
    def forget(id: str) -> dict[str, Any]:  # noqa: A002 (contract name)
        """Delete a memory by id."""
        return svc.forget(id)

    @mcp.tool(name="forget_last")
    @expose_errors(*EXPECTED)
    def forget_last(session_id: str | None = None) -> dict[str, Any]:
        """Delete the newest memory (of a session, or overall) -> {deleted, id, kind}."""
        return svc.forget_last(session_id)

    @mcp.tool(name="clear")
    @expose_errors(*EXPECTED)
    def clear(confirm: bool) -> dict[str, Any]:
        """Delete ALL memory (memories, summaries, dialog log). Requires confirm=true."""
        return svc.clear(confirm)

    @mcp.tool(name="summarize_now")
    @expose_errors(*EXPECTED)
    def summarize_now(session_id: str = "default", force: bool = False) -> dict[str, Any]:
        """Prepare a summarization request for the host (this module never calls the Brain)."""
        return svc.summarize_now(session_id, force)

    @mcp.tool(name="upsert_summary")
    @expose_errors(*EXPECTED)
    def upsert_summary(session_id: str, text: str, covers_from: str | None = None, covers_to: str | None = None,
                       request_id: str | None = None) -> dict[str, Any]:
        """Store a (rolling) session summary produced by the Brain."""
        return svc.upsert_summary(session_id, text, covers_from, covers_to, request_id)

    @mcp.tool(name="get_session")
    @expose_errors(*EXPECTED)
    def get_session(session_id: str = "default", limit: int | None = None) -> dict[str, Any]:
        """Latest summary + unsummarized recent messages of a session."""
        return svc.get_session(session_id, limit)

    @mcp.tool(name="store_embeddings")
    @expose_errors(*EXPECTED)
    def store_embeddings(items: list[dict[str, Any]], space: str) -> dict[str, Any]:
        """Attach external vectors: items=[{id, vector}]."""
        return svc.store_embeddings(items, space)

    @mcp.tool(name="stats")
    def stats() -> dict[str, Any]:
        """Memory counters and embedding space."""
        return svc.stats()

    return mcp


def main() -> None:
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    create_app().run()


if __name__ == "__main__":
    main()
