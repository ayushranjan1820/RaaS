"""
BM25 sparse vectors for Qdrant (ADR-0014).

Documents get BM25 term weights `tf·(k1+1) / (tf + k1·(1 - b + b·len/avg_len))`; queries get
1.0 per distinct term. Qdrant applies IDF itself (`modifier=idf`), so the collection's live
statistics are used. This mirrors fastembed's `Qdrant/bm25` model, which cannot be installed on
Python 3.15 (no onnxruntime wheel), without stemming.

Term ids are a stable 31-bit hash, so documents and queries encoded by different processes or
releases agree. Changing the tokenizer or hash requires re-indexing (new collection + alias swap).
"""

from __future__ import annotations

import hashlib
from collections import Counter
from dataclasses import dataclass

from raas_core.textproc import tokenize

K1 = 1.2
B = 0.75
AVG_LEN = 256.0


@dataclass(frozen=True, slots=True)
class SparseVector:
    indices: list[int]
    values: list[float]


def term_id(token: str) -> int:
    return int.from_bytes(hashlib.blake2b(token.encode(), digest_size=4).digest(), "big") >> 1


def _vector(weights: dict[int, float]) -> SparseVector:
    items = sorted(weights.items())
    return SparseVector(indices=[i for i, _ in items], values=[v for _, v in items])


def encode_document(text: str) -> SparseVector:
    tokens = tokenize(text)
    if not tokens:
        return SparseVector([], [])
    norm = K1 * (1 - B + B * len(tokens) / AVG_LEN)
    weights: dict[int, float] = {}
    for token, tf in Counter(tokens).items():
        tid = term_id(token)
        # A 31-bit collision merges two terms; add rather than overwrite.
        weights[tid] = weights.get(tid, 0.0) + tf * (K1 + 1) / (tf + norm)
    return _vector(weights)


def encode_query(text: str) -> SparseVector:
    return _vector({term_id(t): 1.0 for t in set(tokenize(text))})
