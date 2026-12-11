"""
Dense embeddings.

`LiteLLMEmbedder` calls the gateway's OpenAI-compatible `/v1/embeddings` for the configured
deployment (Azure text-embedding-3-large, shortened to 1536 dimensions). `HashEmbedder` is a
deterministic, offline feature-hashing embedder for tests and keyless local development;
settings refuse it in shared environments. Both return L2-normalised vectors of `dim` length.
"""

from __future__ import annotations

import asyncio
import hashlib
import itertools
import math
from collections.abc import Sequence
from typing import Protocol

import httpx

from raas_core.settings import Settings, get_settings
from raas_core.textproc import tokenize


class EmbeddingError(Exception):
    """The embedding service failed; callers retry the job."""


class Embedder(Protocol):
    dim: int

    async def embed(self, texts: Sequence[str]) -> list[list[float]]: ...

    async def close(self) -> None: ...


def _l2(vec: list[float]) -> list[float]:
    norm = math.sqrt(sum(v * v for v in vec))
    return [v / norm for v in vec] if norm else vec


class HashEmbedder:
    """Signed feature hashing of unigrams and bigrams. Lexical only: no semantics."""

    def __init__(self, dim: int) -> None:
        self.dim = dim

    def _one(self, text: str) -> list[float]:
        vec = [0.0] * self.dim
        tokens = tokenize(text)
        for feature in tokens + [f"{a} {b}" for a, b in itertools.pairwise(tokens)]:
            h = int.from_bytes(hashlib.blake2b(feature.encode(), digest_size=8).digest(), "big")
            vec[h % self.dim] += 1.0 if (h >> 63) & 1 else -1.0
        return _l2(vec)

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        return [self._one(t) for t in texts]

    async def close(self) -> None:
        return None


class LiteLLMEmbedder:
    def __init__(self, settings: Settings, client: httpx.AsyncClient | None = None) -> None:
        self.dim = settings.embedding_dim
        self._model = settings.embedding_model
        self._batch = settings.embedding_batch_size
        key = settings.litellm_api_key.get_secret_value() if settings.litellm_api_key else None
        self._client = client or httpx.AsyncClient(
            base_url=settings.litellm_base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {key}"} if key else {},
            timeout=httpx.Timeout(60.0, connect=5.0),
        )

    async def _batch_embed(self, texts: Sequence[str]) -> list[list[float]]:
        payload = {"model": self._model, "input": list(texts), "dimensions": self.dim}
        for attempt in range(3):
            try:
                res = await self._client.post("/v1/embeddings", json=payload)
            except httpx.TransportError as exc:
                error: Exception = exc
            else:
                if res.status_code == 200:
                    data = sorted(res.json()["data"], key=lambda d: d["index"])
                    vectors = [_l2([float(x) for x in d["embedding"]]) for d in data]
                    if len(vectors) != len(texts) or any(len(v) != self.dim for v in vectors):
                        raise EmbeddingError("embedding response has the wrong shape")
                    return vectors
                if res.status_code not in (408, 429, 500, 502, 503, 504):
                    raise EmbeddingError(f"embedding request failed: HTTP {res.status_code}")
                error = EmbeddingError(f"HTTP {res.status_code}")
            await asyncio.sleep(2**attempt)
        raise EmbeddingError(f"embedding service unavailable: {error}")

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for start in range(0, len(texts), self._batch):
            out.extend(await self._batch_embed(texts[start : start + self._batch]))
        return out

    async def close(self) -> None:
        await self._client.aclose()


def create_embedder(settings: Settings | None = None) -> Embedder:
    settings = settings or get_settings()
    if settings.embedding_backend == "hash":
        return HashEmbedder(settings.embedding_dim)
    return LiteLLMEmbedder(settings)


_embedder: Embedder | None = None


def embedder() -> Embedder:
    """Process-wide embedder (one HTTP connection pool per process)."""
    global _embedder
    if _embedder is None:
        _embedder = create_embedder()
    return _embedder


def set_embedder(value: Embedder | None) -> None:
    global _embedder
    _embedder = value


async def close_embedder() -> None:
    global _embedder
    if _embedder is not None:
        await _embedder.close()
    _embedder = None
