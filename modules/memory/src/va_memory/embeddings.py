"""Embedding providers for memory. Vectors are tagged with a `space`; only same-space vectors are compared."""
from __future__ import annotations

import hashlib
import math
import re
from typing import Any, Protocol

from .config import EmbeddingSettings


class EmbeddingProvider(Protocol):
    space: str

    def embed(self, texts: list[str]) -> list[list[float]]: ...


_WORD = re.compile(r"\w+", re.UNICODE)


class HashingEmbedder:
    """Zero-dependency local embedder: hashed words + char trigrams, L2-normalized.

    Lexical, not semantic, but good enough for v1 recall and offline/test use.
    """

    def __init__(self, dim: int = 256):
        self.dim = dim
        self.space = f"local:hash{dim}"

    def _features(self, text: str) -> list[tuple[str, float]]:
        feats: list[tuple[str, float]] = []
        for w in _WORD.findall(text.lower()):
            feats.append(("w:" + w, 1.0))
            padded = f"#{w}#"
            feats.extend(("c:" + padded[i:i + 3], 0.5) for i in range(len(padded) - 2))
        return feats

    def embed(self, texts: list[str]) -> list[list[float]]:
        out = []
        for text in texts:
            v = [0.0] * self.dim
            for feat, weight in self._features(text):
                h = int.from_bytes(hashlib.blake2b(feat.encode(), digest_size=8).digest(), "little")
                v[h % self.dim] += weight if (h >> 63) & 1 else -weight
            n = math.sqrt(sum(x * x for x in v)) or 1.0
            out.append([x / n for x in v])
        return out


class FastEmbedEmbedder:
    """Local ONNX sentence embeddings via `fastembed` (loaded lazily on first use)."""

    def __init__(self, model: str):
        self.model_name = model
        self.space = f"fastembed:{model}"
        self._model: Any = None

    def embed(self, texts: list[str]) -> list[list[float]]:
        if self._model is None:
            try:
                from fastembed import TextEmbedding
            except ImportError as e:
                raise RuntimeError("embedding.mode=fastembed needs `pip install va-memory[fastembed]`") from e
            self._model = TextEmbedding(self.model_name)
        return [list(map(float, v)) for v in self._model.embed(texts)]


def build_embedder(cfg: EmbeddingSettings) -> EmbeddingProvider | None:
    """None means `external` mode: vectors come from Brain.embed through the host."""
    if cfg.mode == "local-hash":
        return HashingEmbedder(cfg.hash_dim)
    if cfg.mode == "fastembed":
        return FastEmbedEmbedder(cfg.fastembed_model)
    if cfg.mode == "external":
        return None
    raise ValueError(f"Unknown embedding.mode: {cfg.mode}")


def cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0
