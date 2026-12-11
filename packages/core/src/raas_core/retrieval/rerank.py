"""
Cross-encoder reranking.

`TEIReranker` calls Hugging Face Text Embeddings Inference serving `bge-reranker-v2-m3` (GPU
node pool, in-cluster, so confidential passages never leave the cluster). Inputs are truncated
server-side (`truncate: true`; TEI's max input length is set to 512 tokens in its deployment).
`NoopReranker` keeps the fused order for local development without a GPU.

A reranker failure is not fatal for search: the service falls back to the fused order and
reports `reranked: false`, so an outage degrades ranking quality instead of availability.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

import httpx

from raas_core.settings import Settings, get_settings


class RerankError(Exception):
    """The reranker could not score the candidates."""


class Reranker(Protocol):
    enabled: bool

    async def rerank(self, query: str, texts: Sequence[str]) -> list[float]: ...

    async def close(self) -> None: ...


class NoopReranker:
    enabled = False

    async def rerank(self, query: str, texts: Sequence[str]) -> list[float]:
        return [0.0] * len(texts)

    async def close(self) -> None:
        return None


class TEIReranker:
    enabled = True

    def __init__(self, base_url: str, client: httpx.AsyncClient | None = None) -> None:
        self._client = client or httpx.AsyncClient(
            base_url=base_url.rstrip("/"), timeout=httpx.Timeout(10.0, connect=2.0)
        )

    async def rerank(self, query: str, texts: Sequence[str]) -> list[float]:
        if not texts:
            return []
        try:
            res = await self._client.post(
                "/rerank",
                json={"query": query, "texts": list(texts), "truncate": True, "raw_scores": False},
            )
        except httpx.HTTPError as exc:
            raise RerankError(f"reranker unavailable: {exc}") from exc
        if res.status_code != 200:
            raise RerankError(f"reranker failed: HTTP {res.status_code}")
        scores = [0.0] * len(texts)
        seen = set()
        for item in res.json():
            index = int(item["index"])
            if not 0 <= index < len(texts):
                raise RerankError("reranker returned an unknown index")
            scores[index] = float(item["score"])
            seen.add(index)
        if len(seen) != len(texts):
            raise RerankError("reranker did not score every candidate")
        return scores

    async def close(self) -> None:
        await self._client.aclose()


def create_reranker(settings: Settings | None = None) -> Reranker:
    settings = settings or get_settings()
    if settings.reranker_backend == "tei":
        return TEIReranker(settings.reranker_url)
    return NoopReranker()


_reranker: Reranker | None = None


def reranker() -> Reranker:
    global _reranker
    if _reranker is None:
        _reranker = create_reranker()
    return _reranker


def set_reranker(value: Reranker | None) -> None:
    global _reranker
    _reranker = value


async def close_reranker() -> None:
    global _reranker
    if _reranker is not None:
        await _reranker.close()
    _reranker = None
