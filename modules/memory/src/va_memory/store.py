"""SQLite-backed dialog log + vector memory (moved from modules/personality, logic unchanged + kinds/ts)."""
from __future__ import annotations

import sqlite3
import threading
import time
from array import array
from dataclasses import dataclass
from pathlib import Path

from .embeddings import cosine

SCHEMA = """
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    created_at REAL NOT NULL,
    summarized INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_messages_session ON messages(session_id, summarized, id);
CREATE TABLE IF NOT EXISTS memories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,              -- profile | episode | summary (§7 memoryKind)
    session_id TEXT,
    text TEXT NOT NULL,
    created_at REAL NOT NULL,
    space TEXT,
    dim INTEGER,
    vector BLOB
);
CREATE INDEX IF NOT EXISTS ix_memories_space ON memories(space);
CREATE TABLE IF NOT EXISTS pending_summaries (
    request_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    first_id INTEGER NOT NULL,
    last_id INTEGER NOT NULL,
    created_at REAL NOT NULL
);
"""


@dataclass
class StoredMessage:
    id: int
    session_id: str
    role: str
    content: str


@dataclass
class Memory:
    id: int
    kind: str
    session_id: str | None
    text: str
    score: float = 0.0
    created_at: float = 0.0


def _pack(vec: list[float]) -> bytes:
    return array("f", vec).tobytes()


def _unpack(blob: bytes) -> list[float]:
    a = array("f")
    a.frombytes(blob)
    return a.tolist()


class MemoryStore:
    def __init__(self, path: Path | str):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(path), check_same_thread=False)
        self._db.executescript(SCHEMA)
        self._lock = threading.Lock()

    def close(self) -> None:
        self._db.close()

    # --- dialog log ---
    def add_message(self, session_id: str, role: str, content: str, created_at: float | None = None) -> int:
        with self._lock, self._db:
            cur = self._db.execute(
                "INSERT INTO messages(session_id, role, content, created_at) VALUES (?,?,?,?)",
                (session_id, role, content, created_at if created_at is not None else time.time()))
            return int(cur.lastrowid)

    def previous_message(self, session_id: str, before_id: int) -> StoredMessage | None:
        with self._lock:
            row = self._db.execute(
                "SELECT id, session_id, role, content FROM messages WHERE session_id=? AND id<? ORDER BY id DESC LIMIT 1",
                (session_id, before_id)).fetchone()
        return StoredMessage(*row) if row else None

    def unsummarized(self, session_id: str, limit: int | None = None, newest: bool = True) -> list[StoredMessage]:
        order = "DESC" if newest else "ASC"
        sql = f"SELECT id, session_id, role, content FROM messages WHERE session_id=? AND summarized=0 ORDER BY id {order}"
        params: tuple = (session_id,)
        if limit is not None:
            sql += " LIMIT ?"
            params += (limit,)
        with self._lock:
            rows = [StoredMessage(*r) for r in self._db.execute(sql, params)]
        return list(reversed(rows)) if newest else rows

    def count_unsummarized(self, session_id: str) -> int:
        with self._lock:
            return self._db.execute(
                "SELECT COUNT(*) FROM messages WHERE session_id=? AND summarized=0", (session_id,)).fetchone()[0]

    def mark_summarized(self, session_id: str, first_id: int, last_id: int) -> int:
        with self._lock, self._db:
            return self._db.execute(
                "UPDATE messages SET summarized=1 WHERE session_id=? AND id BETWEEN ? AND ?",
                (session_id, first_id, last_id)).rowcount

    # --- pending summarize requests ---
    def add_pending(self, request_id: str, session_id: str, first_id: int, last_id: int) -> None:
        with self._lock, self._db:
            self._db.execute("INSERT INTO pending_summaries VALUES (?,?,?,?,?)",
                             (request_id, session_id, first_id, last_id, time.time()))

    def get_pending(self, request_id: str) -> tuple[str, int, int] | None:
        with self._lock:
            row = self._db.execute("SELECT session_id, first_id, last_id FROM pending_summaries WHERE request_id=?",
                                   (request_id,)).fetchone()
        return tuple(row) if row else None  # type: ignore[return-value]

    def has_fresh_pending(self, session_id: str, max_age_s: float) -> bool:
        with self._lock:
            return self._db.execute(
                "SELECT 1 FROM pending_summaries WHERE session_id=? AND created_at>?",
                (session_id, time.time() - max_age_s)).fetchone() is not None

    def drop_pending(self, request_id: str) -> None:
        with self._lock, self._db:
            self._db.execute("DELETE FROM pending_summaries WHERE request_id=?", (request_id,))

    # --- vector memory ---
    def add_memory(self, kind: str, text: str, session_id: str | None = None,
                   vector: list[float] | None = None, space: str | None = None) -> int:
        with self._lock, self._db:
            cur = self._db.execute(
                "INSERT INTO memories(kind, session_id, text, created_at, space, dim, vector) VALUES (?,?,?,?,?,?,?)",
                (kind, session_id, text, time.time(), space if vector else None,
                 len(vector) if vector else None, _pack(vector) if vector else None))
            return int(cur.lastrowid)

    def set_vector(self, memory_id: int, vector: list[float], space: str) -> bool:
        with self._lock, self._db:
            return self._db.execute("UPDATE memories SET vector=?, dim=?, space=? WHERE id=?",
                                    (_pack(vector), len(vector), space, memory_id)).rowcount > 0

    def get_memory(self, memory_id: int) -> Memory | None:
        with self._lock:
            row = self._db.execute("SELECT id, kind, session_id, text, 0.0, created_at FROM memories WHERE id=?",
                                   (memory_id,)).fetchone()
        return Memory(*row) if row else None

    def memories_by_kind(self, kind: str, limit: int = 200) -> list[Memory]:
        with self._lock:
            rows = self._db.execute(
                "SELECT id, kind, session_id, text, 0.0, created_at FROM memories WHERE kind=? ORDER BY id LIMIT ?",
                (kind, limit)).fetchall()
        return [Memory(*r) for r in rows]

    def latest_summary(self, session_id: str) -> Memory | None:
        with self._lock:
            row = self._db.execute(
                "SELECT id, kind, session_id, text, 0.0, created_at FROM memories WHERE kind='summary' AND session_id=? "
                "ORDER BY id DESC LIMIT 1", (session_id,)).fetchone()
        return Memory(*row) if row else None

    def delete_memory(self, memory_id: int) -> bool:
        with self._lock, self._db:
            return self._db.execute("DELETE FROM memories WHERE id=?", (memory_id,)).rowcount > 0

    def latest_memory(self, session_id: str | None = None) -> Memory | None:
        """Newest memory row (any kind); with session_id — newest of that session."""
        sql = "SELECT id, kind, session_id, text, 0.0, created_at FROM memories"
        args: tuple = ()
        if session_id is not None:
            sql += " WHERE session_id=?"
            args = (session_id,)
        with self._lock:
            row = self._db.execute(sql + " ORDER BY id DESC LIMIT 1", args).fetchone()
        return Memory(*row) if row else None

    def last_summary_ts(self) -> float | None:
        with self._lock:
            row = self._db.execute("SELECT MAX(created_at) FROM memories WHERE kind='summary'").fetchone()
        return row[0] if row and row[0] is not None else None

    def clear_all(self) -> dict[str, int]:
        """Delete every memory, summary, dialog message and pending summarize request (one transaction)."""
        with self._lock, self._db:
            summaries = self._db.execute("SELECT COUNT(*) FROM memories WHERE kind='summary'").fetchone()[0]
            memories = self._db.execute("DELETE FROM memories").rowcount
            messages = self._db.execute("DELETE FROM messages").rowcount
            self._db.execute("DELETE FROM pending_summaries")
        return {"deleted_memories": memories, "deleted_summaries": summaries, "deleted_messages": messages}

    def search(self, query_vec: list[float], space: str, k: int = 5, min_score: float = 0.0,
               exclude_ids: set[int] | None = None, kinds: list[str] | None = None) -> list[Memory]:
        """Brute-force cosine search (fine for v1 scale; TODO: sqlite-vec when memory grows)."""
        exclude_ids = exclude_ids or set()
        with self._lock:
            rows = self._db.execute(
                "SELECT id, kind, session_id, text, vector, created_at FROM memories WHERE space=? AND vector IS NOT NULL",
                (space,)).fetchall()
        scored = []
        for mid, kind, sid, text, blob, created in rows:
            if mid in exclude_ids or (kinds and kind not in kinds):
                continue
            score = cosine(query_vec, _unpack(blob))
            if score >= min_score:
                scored.append(Memory(mid, kind, sid, text, round(score, 4), created))
        scored.sort(key=lambda m: m.score, reverse=True)
        return scored[:k]

    def stats(self) -> dict[str, int]:
        with self._lock:
            q = lambda sql: self._db.execute(sql).fetchone()[0]  # noqa: E731
            return {
                "messages": q("SELECT COUNT(*) FROM messages"),
                "unsummarized": q("SELECT COUNT(*) FROM messages WHERE summarized=0"),
                "memories": q("SELECT COUNT(*) FROM memories"),
                "memories_without_vector": q("SELECT COUNT(*) FROM memories WHERE vector IS NULL"),
                "pending_summaries": q("SELECT COUNT(*) FROM pending_summaries"),
            }
