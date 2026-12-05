"""Memory logic, independent of MCP: dialog log, vector memories, host-orchestrated summarization (§7.4).

Moved out of modules/personality (PersonalityService memory part). Kinds follow §7: profile | episode | summary.
Ids cross the MCP boundary as strings.
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from .config import MemoryConfig
from .embeddings import EmbeddingProvider
from .store import Memory, MemoryStore

SUMMARY_INSTRUCTION = (
    "Сожми диалог пользователя и ассистента в краткую заметку на память. Сохрани факты о пользователе, "
    "его предпочтения, договорённости и незакрытые задачи. Без воды. Не более {max_words} слов, на языке диалога."
)
SUMMARY_MAX_WORDS = 150
PENDING_TTL_S = 600.0
KINDS = ("profile", "episode", "summary")
ROLE_LABEL = {"user": "Пользователь", "assistant": "Ассистент", "system": "Система"}


def iso(ts: float | None) -> str | None:
    return datetime.fromtimestamp(ts, UTC).isoformat() if ts else None


def parse_ts(ts: str | None) -> float | None:
    if not ts:
        return None
    return datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp()


def _id(value: str | int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        raise ValueError(f"Invalid memory id: {value!r}") from None


class MemoryService:
    def __init__(self, cfg: MemoryConfig, store: MemoryStore, embedder: EmbeddingProvider | None):
        self.cfg = cfg
        self.store = store
        self.embedder = embedder  # None => external mode (vectors via host -> brain.embed -> store_embeddings)

    # --- helpers ---
    def _add_memory(self, kind: str, text: str, session_id: str | None) -> tuple[int, list[dict[str, Any]]]:
        """Store a memory; returns (id, embed_requests) — the latter only in external mode."""
        if kind not in KINDS:
            raise ValueError(f"Unknown memory kind: {kind!r} (expected one of {KINDS})")
        if self.embedder is not None:
            vec = self.embedder.embed([text])[0]
            return self.store.add_memory(kind, text, session_id, vec, self.embedder.space), []
        mid = self.store.add_memory(kind, text, session_id)
        return mid, [{"id": str(mid), "text": text}]

    def _query_vector(self, text: str, external: dict[str, Any] | None) -> tuple[list[float], str] | None:
        if external and external.get("vector"):
            return list(external["vector"]), str(external["space"])
        if self.embedder is not None:
            return self.embedder.embed([text])[0], self.embedder.space
        return None  # external mode without a query vector: skip retrieval

    @staticmethod
    def _hit(m: Memory) -> dict[str, Any]:
        return {"id": str(m.id), "kind": m.kind, "text": m.text, "score": m.score, "ts": iso(m.created_at),
                "session_id": m.session_id}

    # --- §7 tools ---
    def search(self, query: str, k: int | None = None, kinds: list[str] | None = None,
               query_embedding: dict[str, Any] | None = None, min_score: float | None = None,
               exclude_ids: list[str] | None = None) -> dict[str, Any]:
        qv = self._query_vector(query, query_embedding)
        if qv is None:
            return {"hits": []}
        m = self.cfg.memory
        hits = self.store.search(qv[0], qv[1], k or m.top_k, m.min_score if min_score is None else min_score,
                                 {_id(x) for x in exclude_ids or []}, kinds)
        return {"hits": [self._hit(h) for h in hits]}

    def get_profile(self) -> dict[str, Any]:
        facts = self.store.memories_by_kind("profile")
        return {"facts": [{"id": str(f.id), "text": f.text, "ts": iso(f.created_at)} for f in facts], "notes": ""}

    def ingest(self, role: str, text: str, session_id: str = "default", ts: str | None = None) -> dict[str, Any]:
        if role not in ROLE_LABEL:
            raise ValueError(f"Unknown role: {role!r}")
        mid = self.store.add_message(session_id, role, text, parse_ts(ts))
        memory_id, embed_requests = None, []
        if role == "assistant" and self.cfg.memory.embed_turns:
            prev = self.store.previous_message(session_id, mid)
            if prev is not None and prev.role == "user":
                memory_id, embed_requests = self._add_memory(
                    "episode", f"Пользователь: {prev.content}\nАссистент: {text}", session_id)
        return {"message_id": str(mid), "memory_id": str(memory_id) if memory_id is not None else None,
                "needs_summary": self._summary_due(session_id), "embed_requests": embed_requests}

    def remember(self, text: str, kind: str = "profile") -> dict[str, Any]:
        if kind not in ("profile", "episode"):
            raise ValueError("remember: kind must be 'profile' or 'episode'")
        mid, reqs = self._add_memory(kind, text.strip(), None)
        return {"id": str(mid), "embed_requests": reqs}

    def forget(self, id: str) -> dict[str, Any]:  # noqa: A002 (contract name)
        return {"deleted": self.store.delete_memory(_id(id))}

    def _summary_due(self, session_id: str) -> bool:
        return self.store.count_unsummarized(session_id) > self.cfg.memory.summarize_after

    def summarize_now(self, session_id: str = "default", force: bool = False) -> dict[str, Any]:
        m = self.cfg.memory
        idle = {"needs_llm": False, "prompt": "", "session_id": session_id, "request_id": None, "system": "",
                "max_tokens": 0, "covers_from": None, "covers_to": None}
        if not force and (not self._summary_due(session_id) or self.store.has_fresh_pending(session_id, PENDING_TTL_S)):
            return idle
        pending = self.store.unsummarized(session_id, newest=False)
        chunk = pending[: max(0, len(pending) - (0 if force else m.keep_recent))]
        if not chunk:
            return idle
        lines = []
        previous = self.store.latest_summary(session_id)
        if previous:  # rolling summary: fold the previous one in
            lines.append("Предыдущая заметка: " + previous.text)
        lines += [f"{ROLE_LABEL.get(x.role, x.role)}: {x.content}" for x in chunk]
        request_id = uuid.uuid4().hex
        self.store.add_pending(request_id, session_id, chunk[0].id, chunk[-1].id)
        return {"needs_llm": True, "prompt": "\n".join(lines), "session_id": session_id, "request_id": request_id,
                "system": SUMMARY_INSTRUCTION.format(max_words=SUMMARY_MAX_WORDS),
                "max_tokens": SUMMARY_MAX_WORDS * 3, "covers_from": str(chunk[0].id), "covers_to": str(chunk[-1].id)}

    def upsert_summary(self, session_id: str, text: str, covers_from: str | None = None, covers_to: str | None = None,
                       request_id: str | None = None) -> dict[str, Any]:
        first = last = None
        if request_id:
            pending = self.store.get_pending(request_id)
            if pending is None:
                raise KeyError(f"Unknown or expired summarize request: {request_id}")
            psession, first, last = pending
            if psession != session_id:
                raise ValueError(f"request {request_id} belongs to session {psession!r}, not {session_id!r}")
        elif covers_from is not None and covers_to is not None:
            first, last = _id(covers_from), _id(covers_to)
        mid, embed_requests = self._add_memory("summary", text.strip(), session_id)
        count = self.store.mark_summarized(session_id, first, last) if first is not None else 0
        if request_id:
            self.store.drop_pending(request_id)
        return {"id": str(mid), "summarized_count": count, "embed_requests": embed_requests}

    # --- v1 extensions ---
    def get_session(self, session_id: str = "default", limit: int | None = None) -> dict[str, Any]:
        summary = self.store.latest_summary(session_id)
        recent = self.store.unsummarized(session_id, limit=limit or self.cfg.memory.recent_messages)
        return {
            "session_id": session_id,
            "summary": {"id": str(summary.id), "text": summary.text, "ts": iso(summary.created_at)} if summary else None,
            "messages": [{"role": r.role, "content": r.content} for r in recent],
        }

    def store_embeddings(self, items: list[dict[str, Any]], space: str) -> dict[str, Any]:
        updated = sum(self.store.set_vector(_id(i["id"]), list(i["vector"]), space) for i in items)
        return {"updated": updated}

    def stats(self) -> dict[str, Any]:
        return {**self.store.stats(), "embedding_space": self.embedder.space if self.embedder else "external",
                "last_summary_at": iso(self.store.last_summary_ts())}

    def forget_last(self, session_id: str | None = None) -> dict[str, Any]:
        m = self.store.latest_memory(session_id)
        if m is None:
            return {"deleted": False, "id": None, "kind": None}
        return {"deleted": self.store.delete_memory(m.id), "id": str(m.id), "kind": m.kind}

    def clear(self, confirm: bool = False) -> dict[str, Any]:
        if confirm is not True:
            raise ValueError("clear удаляет всю память: нужен confirm=true")
        return self.store.clear_all()
