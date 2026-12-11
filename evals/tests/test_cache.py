from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import pytest

from raas_evals.cache import CachingEmbedder, EmbeddingCacheMissError, cache_key


class CountingEmbedder:
    dim = 2

    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        self.calls.append(list(texts))
        return [[float(len(t)), 1.0] for t in texts]

    async def close(self) -> None:
        pass


async def test_records_then_replays_offline(tmp_path: Path) -> None:
    path = tmp_path / "cache.jsonl.gz"
    inner = CountingEmbedder()
    recorder = CachingEmbedder(inner, path, model="m1")
    assert await recorder.embed(["a", "bb", "a"]) == [[1.0, 1.0], [2.0, 1.0], [1.0, 1.0]]
    assert inner.calls == [["a", "bb"]]  # duplicates are embedded once
    await recorder.close()

    replay = CachingEmbedder(CountingEmbedder(), path, model="m1", offline=True)
    assert len(replay) == 2
    assert await replay.embed(["bb"]) == [[2.0, 1.0]]
    assert replay.hits == 1


async def test_offline_miss_fails_and_model_is_part_of_the_key(tmp_path: Path) -> None:
    path = tmp_path / "cache.jsonl.gz"
    recorder = CachingEmbedder(CountingEmbedder(), path, model="m1")
    await recorder.embed(["a"])
    await recorder.close()
    other_model = CachingEmbedder(CountingEmbedder(), path, model="m2", offline=True)
    with pytest.raises(EmbeddingCacheMissError):
        await other_model.embed(["a"])
    assert cache_key("m1", "a") != cache_key("m2", "a")
