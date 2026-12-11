"""
Embedding cache for evaluation runs.

Real embeddings cost money and need credentials, so a run can record every vector it computes
in a gzip JSONL file (one `{"k": key, "v": vector}` per line) and replay it later. The key is a
hash of the model identity and the exact text, so a changed chunker or golden question simply
misses the cache. With `offline=True` a miss is an error: CI replays a recorded cache without
any provider credentials and fails loudly if the cache is stale.
"""

from __future__ import annotations

import gzip
import hashlib
import json
from collections.abc import Sequence
from pathlib import Path

from raas_core.embeddings import Embedder, EmbeddingError


class EmbeddingCacheMissError(EmbeddingError):
    """An offline run needed a vector the cache does not hold."""


def cache_key(model: str, text: str) -> str:
    return hashlib.sha256(f"{model}\x00{text}".encode()).hexdigest()


class CachingEmbedder:
    def __init__(self, inner: Embedder, path: Path, *, model: str, offline: bool = False) -> None:
        self._inner = inner
        self.dim = inner.dim
        self._path = path
        self._model = model
        self._offline = offline
        self._vectors: dict[str, list[float]] = {}
        self._dirty = False
        self.hits = 0
        self.misses = 0
        if path.is_file():
            with gzip.open(path, "rt", encoding="utf-8") as fh:
                for line in fh:
                    if line.strip():
                        row = json.loads(line)
                        self._vectors[row["k"]] = row["v"]

    def __len__(self) -> int:
        return len(self._vectors)

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        keys = [cache_key(self._model, t) for t in texts]
        todo: dict[str, str] = {}
        for key, text in zip(keys, texts, strict=True):
            if key not in self._vectors:
                todo.setdefault(key, text)
        self.hits += sum(1 for k in keys if k not in todo)
        missing = list(todo.items())
        if missing:
            if self._offline:
                raise EmbeddingCacheMissError(
                    f"{len(missing)} text(s) are not in the embedding cache {self._path} "
                    f"(model {self._model}); re-record it with a live embedder"
                )
            self.misses += len(missing)
            vectors = await self._inner.embed([t for _, t in missing])
            for (key, _), vec in zip(missing, vectors, strict=True):
                self._vectors[key] = vec
            self._dirty = True
        return [self._vectors[k] for k in keys]

    def save(self) -> None:
        if not self._dirty:
            return
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_suffix(self._path.suffix + ".tmp")
        with gzip.open(tmp, "wt", encoding="utf-8") as fh:
            for key in sorted(self._vectors):
                fh.write(json.dumps({"k": key, "v": self._vectors[key]}, separators=(",", ":")))
                fh.write("\n")
        tmp.replace(self._path)
        self._dirty = False

    async def close(self) -> None:
        self.save()
        await self._inner.close()
