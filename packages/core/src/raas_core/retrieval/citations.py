"""
Deterministic citation verification (no model involved).

A draft cites `{chunk_id, quote}`. A citation is valid only when:
1. the chunk was in the set retrieved for this question (a model cannot cite what it was not
   shown, nor reach for a chunk by guessing an id), and
2. the quote occurs in the chunk text: exactly after normalisation (typography, whitespace,
   case), or as a fuzzy alignment scoring >= `threshold` (default 0.9) to tolerate parser noise
   such as ligatures or hyphenation. Short quotes (< `MIN_FUZZY_CHARS`) must match exactly,
   because fuzzy scores on a few words are meaningless.

The matched span is returned as offsets into the *original* chunk text for highlighting.
"""

from __future__ import annotations

import unicodedata
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Literal

from rapidfuzz import fuzz

from raas_core.textproc import TYPOGRAPHY_FOLD

DEFAULT_THRESHOLD = 0.9
MIN_FUZZY_CHARS = 24


Reason = Literal["ok", "fuzzy", "not_retrieved", "quote_not_found", "empty_quote"]


@dataclass(frozen=True, slots=True)
class Citation:
    chunk_id: uuid.UUID
    quote: str


@dataclass(frozen=True, slots=True)
class CitationCheck:
    chunk_id: uuid.UUID
    quote: str
    valid: bool
    reason: Reason
    score: float
    span: tuple[int, int] | None = None


def normalize_with_map(text: str) -> tuple[str, list[int]]:
    """Normalised text plus, for each output character, the index of its source character."""
    out: list[str] = []
    origin: list[int] = []
    pending_space = False
    for index, char in enumerate(text):
        for piece in unicodedata.normalize("NFKC", char):
            folded = piece.translate(TYPOGRAPHY_FOLD)
            for c in folded.casefold():
                if c.isspace():
                    pending_space = bool(out)
                    continue
                if pending_space:
                    out.append(" ")
                    origin.append(index)
                    pending_space = False
                out.append(c)
                origin.append(index)
    return "".join(out), origin


def find_quote(
    quote: str, text: str, *, threshold: float = DEFAULT_THRESHOLD
) -> tuple[float, tuple[int, int] | None, bool]:
    """(score 0-1, span in `text`, exact?) for the best occurrence of `quote` in `text`."""
    q, _ = normalize_with_map(quote)
    t, origin = normalize_with_map(text)
    if not q or not t:
        return 0.0, None, False
    start = t.find(q)
    if start >= 0:
        return 1.0, (origin[start], origin[start + len(q) - 1] + 1), True
    if len(q) < MIN_FUZZY_CHARS:
        return 0.0, None, False
    alignment = fuzz.partial_ratio_alignment(q, t)
    if alignment is None:
        return 0.0, None, False
    score = alignment.score / 100
    if score < threshold or alignment.dest_end <= alignment.dest_start:
        return score, None, False
    return score, (origin[alignment.dest_start], origin[alignment.dest_end - 1] + 1), False


def verify_citation(
    citation: Citation,
    retrieved: Mapping[uuid.UUID, str],
    *,
    threshold: float = DEFAULT_THRESHOLD,
) -> CitationCheck:
    quote = citation.quote.strip()
    if not quote:
        return CitationCheck(citation.chunk_id, citation.quote, False, "empty_quote", 0.0)
    text = retrieved.get(citation.chunk_id)
    if text is None:
        return CitationCheck(citation.chunk_id, citation.quote, False, "not_retrieved", 0.0)
    score, span, exact = find_quote(quote, text, threshold=threshold)
    if span is None:
        return CitationCheck(citation.chunk_id, citation.quote, False, "quote_not_found", score)
    return CitationCheck(
        citation.chunk_id, citation.quote, True, "ok" if exact else "fuzzy", score, span
    )


def verify_citations(
    citations: Iterable[Citation],
    retrieved: Mapping[uuid.UUID, str],
    *,
    threshold: float = DEFAULT_THRESHOLD,
) -> list[CitationCheck]:
    return [verify_citation(c, retrieved, threshold=threshold) for c in citations]
