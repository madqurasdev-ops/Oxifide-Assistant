"""Personality logic, independent of MCP: prompt assembly, turn storage, summarization handshake."""
from __future__ import annotations

import json
import uuid
from dataclasses import asdict
from typing import Any

from .config import Persona, PersonalityConfig
from .embeddings import EmbeddingProvider
from .memory import Memory, MemoryStore

SUMMARY_INSTRUCTION = (
    "Сожми диалог пользователя и ассистента в краткую заметку на память. Сохрани факты о пользователе, "
    "его предпочтения, договорённости и незакрытые задачи. Без воды. Не более {max_words} слов, язык: {language}."
)
PENDING_TTL_S = 600.0


class PersonalityService:
    def __init__(self, cfg: PersonalityConfig, store: MemoryStore, embedder: EmbeddingProvider | None):
        self.cfg = cfg
        self.store = store
        self.embedder = embedder  # None => external mode (vectors via host -> Brain.embed)
        self.persona = self._load_persona()

    # --- persona ---
    def _load_persona(self) -> Persona:
        p = self.cfg.persona_override_path
        if p.exists():
            return self.cfg.persona.patched(json.loads(p.read_text(encoding="utf-8")))
        return self.cfg.persona

    def update_persona(self, patch: dict[str, Any]) -> Persona:
        self.persona = self.persona.patched(patch)
        p = self.cfg.persona_override_path
        p.parent.mkdir(parents=True, exist_ok=True)
        base = asdict(self.cfg.persona)
        diff = {k: v for k, v in asdict(self.persona).items() if base.get(k) != v}
        p.write_text(json.dumps(diff, ensure_ascii=False, indent=2), encoding="utf-8")
        return self.persona

    # --- memory helpers ---
    def _add_memory(self, kind: str, text: str, session_id: str | None) -> tuple[int, list[dict[str, Any]]]:
        """Store a memory; returns (id, embed_requests) — the latter only in external mode."""
        if self.embedder is not None:
            vec = self.embedder.embed([text])[0]
            return self.store.add_memory(kind, text, session_id, vec, self.embedder.space), []
        mid = self.store.add_memory(kind, text, session_id)
        return mid, [{"memory_id": mid, "text": text}]

    def _query_vector(self, text: str, external: dict[str, Any] | None) -> tuple[list[float], str] | None:
        if external and external.get("vector"):
            return list(external["vector"]), str(external["space"])
        if self.embedder is not None:
            return self.embedder.embed([text])[0], self.embedder.space
        return None  # external mode without a query vector: skip retrieval

    def search(self, query: str, k: int | None = None, query_embedding: dict[str, Any] | None = None,
               exclude_ids: set[int] | None = None) -> list[Memory]:
        qv = self._query_vector(query, query_embedding)
        if qv is None:
            return []
        m = self.cfg.memory
        return self.store.search(qv[0], qv[1], k or m.top_k, m.min_score, exclude_ids)

    # --- MCP-facing operations ---
    def build_context(self, user_text: str, session_id: str = "default",
                      query_embedding: dict[str, Any] | None = None) -> dict[str, Any]:
        m = self.cfg.memory
        summary = self.store.latest_summary(session_id)
        recent = self.store.unsummarized(session_id, limit=m.recent_messages)
        exclude = {summary.id} if summary else set()
        memories = self.search(user_text, query_embedding=query_embedding, exclude_ids=exclude)
        recent_text = {r.content for r in recent}
        # Turn-memories that are already verbatim in the recent window add nothing.
        memories = [x for x in memories if not (x.kind == "turn" and any(t in x.text for t in recent_text))]

        system = [self.persona.render()]
        if summary:
            system.append("Краткое содержание предыдущего разговора:\n" + summary.text)
        if memories:
            system.append("Что ты помнишь (может быть полезно):\n" + "\n".join(f"- {x.text}" for x in memories))

        messages = [{"role": "system", "content": "\n\n".join(system)}]
        messages += [{"role": r.role, "content": r.content} for r in recent]
        messages.append({"role": "user", "content": user_text})
        return {
            "messages": messages,
            "chat_options": {"temperature": self.persona.temperature, "max_tokens": self.persona.max_tokens},
            "memories_used": [{"memory_id": x.id, "kind": x.kind, "score": x.score} for x in memories],
        }

    def remember(self, user_text: str, assistant_text: str, session_id: str = "default") -> dict[str, Any]:
        ids = [self.store.add_message(session_id, "user", user_text),
               self.store.add_message(session_id, "assistant", assistant_text)]
        embed_requests: list[dict[str, Any]] = []
        if self.cfg.memory.embed_turns:
            _, reqs = self._add_memory("turn", f"Пользователь: {user_text}\nАссистент: {assistant_text}", session_id)
            embed_requests += reqs
        return {"stored_ids": ids, "summarize_request": self._maybe_summarize_request(session_id),
                "embed_requests": embed_requests}

    def _maybe_summarize_request(self, session_id: str) -> dict[str, Any] | None:
        m = self.cfg.memory
        if self.store.count_unsummarized(session_id) <= m.summarize_after:
            return None
        if self.store.has_fresh_pending(session_id, PENDING_TTL_S):
            return None
        pending = self.store.unsummarized(session_id, newest=False)
        chunk = pending[: max(0, len(pending) - m.keep_recent)]
        if not chunk:
            return None
        previous = self.store.latest_summary(session_id)
        msgs = [{"role": x.role, "content": x.content} for x in chunk]
        if previous:  # rolling summary: fold the previous one in
            msgs.insert(0, {"role": "system", "content": "Предыдущая заметка: " + previous.text})
        request_id = uuid.uuid4().hex
        self.store.add_pending(request_id, session_id, chunk[0].id, chunk[-1].id)
        return {
            "request_id": request_id,
            "session_id": session_id,
            "messages": msgs,
            "instruction": SUMMARY_INSTRUCTION,
            "max_words": 150,
            "language": self.persona.language,
        }

    def apply_summary(self, request_id: str, summary: str) -> dict[str, Any]:
        pending = self.store.get_pending(request_id)
        if pending is None:
            raise KeyError(f"Unknown or expired summarize request: {request_id}")
        session_id, first_id, last_id = pending
        mid, embed_requests = self._add_memory("summary", summary.strip(), session_id)
        count = self.store.mark_summarized(session_id, first_id, last_id)
        self.store.drop_pending(request_id)
        return {"memory_id": mid, "summarized_count": count, "embed_requests": embed_requests}

    def store_embeddings(self, items: list[dict[str, Any]], space: str) -> dict[str, Any]:
        updated = sum(self.store.set_vector(int(i["memory_id"]), list(i["vector"]), space) for i in items)
        return {"updated": updated}

    def memory_add(self, text: str, kind: str = "fact") -> dict[str, Any]:
        mid, reqs = self._add_memory(kind, text, None)
        return {"memory_id": mid, "embed_requests": reqs}

    def stats(self) -> dict[str, Any]:
        return {**self.store.stats(), "embedding_space": self.embedder.space if self.embedder else "external"}
