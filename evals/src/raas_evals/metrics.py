"""
Ranking metrics over golden questions (pure functions).

* `recall@k`: share of questions with at least one supporting passage in the top k. Gold items
  are alternatives (any one supports an answer), so this is the hit rate the roadmap's
  "Recall@8 ≥ 0.85" exit criterion refers to.
* `mrr@k`: mean reciprocal rank of the first supporting passage (0 when none is in the top k).
* `leaks`: forbidden documents returned to a scope that must not see them; must be 0.
"""

from __future__ import annotations

from collections.abc import Sequence

KS = (1, 3, 5, 8)


def first_relevant(relevance: Sequence[bool]) -> int | None:
    """1-based rank of the first relevant result, or None."""
    for rank, relevant in enumerate(relevance, start=1):
        if relevant:
            return rank
    return None


def recall_at(ranks: Sequence[int | None], k: int) -> float:
    if not ranks:
        return 0.0
    return sum(1 for r in ranks if r is not None and r <= k) / len(ranks)


def mrr_at(ranks: Sequence[int | None], k: int) -> float:
    if not ranks:
        return 0.0
    return sum(1.0 / r for r in ranks if r is not None and r <= k) / len(ranks)


def summarize(ranks: Sequence[int | None], ks: Sequence[int] = KS) -> dict[str, float]:
    out = {f"recall@{k}": round(recall_at(ranks, k), 4) for k in ks}
    out[f"mrr@{max(ks)}"] = round(mrr_at(ranks, max(ks)), 4)
    return out
