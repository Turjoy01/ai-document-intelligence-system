from __future__ import annotations

import hashlib
import math
import threading
from abc import ABC, abstractmethod
from typing import Any

from app.core.config import Settings


class EmbeddingProvider(ABC):
    """Abstract text embedding provider enforcing e5 query/passage prefixes."""

    @abstractmethod
    def embed_passages(self, texts: list[str]) -> list[list[float]]:
        """Embed document passages with the 'passage: ' prefix."""

    @abstractmethod
    def embed_query(self, query: str) -> list[float]:
        """Embed a search query with the 'query: ' prefix."""


class MockEmbeddingProvider(EmbeddingProvider):
    """Deterministic unit-normalized hash-based embeddings for offline tests."""

    def __init__(self, dim: int = 384) -> None:
        self._dim = dim

    def _encode_one(self, prefixed_text: str) -> list[float]:
        vec = [0.0] * self._dim
        tokens = prefixed_text.lower().split() or ["empty"]
        for tok in tokens:
            digest = hashlib.blake2b(tok.encode(), digest_size=8).digest()
            idx = int.from_bytes(digest[:4], "big") % self._dim
            sign = 1.0 if (digest[4] & 1) == 0 else -1.0
            vec[idx] += sign
        norm = math.sqrt(sum(v * v for v in vec))
        if norm == 0.0:
            vec[0] = 1.0
            return vec
        return [v / norm for v in vec]

    def embed_passages(self, texts: list[str]) -> list[list[float]]:
        return [self._encode_one(f"passage: {t}") for t in texts]

    def embed_query(self, query: str) -> list[float]:
        return self._encode_one(f"query: {query}")


class LocalE5EmbeddingProvider(EmbeddingProvider):
    """Lazy-singleton SentenceTransformer provider for multilingual-e5-small."""

    _lock = threading.Lock()
    _models: dict[str, Any] = {}

    def __init__(self, model_name: str = "intfloat/multilingual-e5-small") -> None:
        self._model_name = model_name

    def _get_model(self) -> Any:
        if self._model_name not in self._models:
            with self._lock:
                if self._model_name not in self._models:
                    from sentence_transformers import SentenceTransformer

                    self._models[self._model_name] = SentenceTransformer(self._model_name)
        return self._models[self._model_name]

    def embed_passages(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        model = self._get_model()
        prefixed = [f"passage: {t}" for t in texts]
        vectors = model.encode(prefixed, normalize_embeddings=True, batch_size=32)
        return [[float(x) for x in row] for row in vectors]

    def embed_query(self, query: str) -> list[float]:
        model = self._get_model()
        vec = model.encode([f"query: {query}"], normalize_embeddings=True)[0]
        return [float(x) for x in vec]


def get_embedding_provider(settings: Settings) -> EmbeddingProvider:
    if settings.embedding_provider.lower() == "mock":
        return MockEmbeddingProvider(dim=settings.embedding_dim)
    return LocalE5EmbeddingProvider(model_name=settings.embedding_model)
