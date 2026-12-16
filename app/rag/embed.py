"""Text -> vector, on this machine. The model name and size are settings, stored with every chunk."""
from __future__ import annotations

import hashlib
import math
import re
from functools import lru_cache
from typing import Protocol

from app.config import settings


class Embedder(Protocol):
    name: str
    dim: int

    def passages(self, texts: list[str]) -> list[list[float]]: ...
    def query(self, text: str) -> list[float]: ...


class LocalEmbedder:
    """fastembed (ONNX, CPU). e5 models need the "query: " / "passage: " prefixes they were trained with."""

    def __init__(self, name: str, dim: int) -> None:
        from fastembed import TextEmbedding
        self.name, self.dim = name, dim
        self._model = TextEmbedding(name, cache_dir=settings.embed_cache_dir or None)
        self._e5 = "e5" in name.lower()

    def passages(self, texts: list[str]) -> list[list[float]]:
        p = [f"passage: {t}" for t in texts] if self._e5 else texts
        return [v.tolist() for v in self._model.embed(p, batch_size=32)]

    def query(self, text: str) -> list[float]:
        return next(iter(self._model.embed([f"query: {text}" if self._e5 else text]))).tolist()


class HashEmbedder:
    """Deterministic word/character hashing: for tests without a model download. Not for production."""

    def __init__(self, dim: int) -> None:
        self.name, self.dim = "hash", dim

    def query(self, text: str) -> list[float]:
        v = [0.0] * self.dim
        for w in re.findall(r"\w+", text.lower()):
            for g in {w, *(w[i:i + 4] for i in range(max(1, len(w) - 3)))}:
                h = int.from_bytes(hashlib.md5(g.encode(), usedforsecurity=False).digest()[:6], "big")
                v[h % self.dim] += 1.0 if h & (1 << 40) else -1.0
        n = math.sqrt(sum(x * x for x in v)) or 1.0
        return [x / n for x in v]

    def passages(self, texts: list[str]) -> list[list[float]]:
        return [self.query(t) for t in texts]


@lru_cache(maxsize=2)
def _make(name: str, dim: int) -> Embedder:
    return HashEmbedder(dim) if name == "hash" else LocalEmbedder(name, dim)


def get_embedder() -> Embedder:
    return _make(settings.embed_model, settings.embed_dim)
