"""Text utilities shared by ingestion, retrieval and citation checks (pure functions)."""

from __future__ import annotations

import math
import re
import unicodedata

# Words, numbers and identifiers such as CC6.1, A.8.24, ISO-27001 or TLS1.2 stay whole.
_TOKEN = re.compile(r"[a-z0-9]+(?:[.\-/][a-z0-9]+)*", re.IGNORECASE)
_SPACE = re.compile(r"\s+")

_STOPWORD_TEXT = """
a an and are as at be but by do does for from has have how if in into is it its no not of on or
our such that the their then there these they this to was we were what when where which who will
with your you
"""
STOPWORDS = frozenset(_STOPWORD_TEXT.split())

# Typographic quotes and dashes fold to ASCII; soft hyphens disappear.
TYPOGRAPHY_FOLD = str.maketrans(
    {
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u2013": "-",
        "\u2014": "-",
        "\u00ad": None,
    }
)


def normalize(text: str) -> str:
    """NFKC, unified quotes/dashes, collapsed whitespace, casefolded: for matching, not display."""
    text = unicodedata.normalize("NFKC", text).translate(TYPOGRAPHY_FOLD)
    return _SPACE.sub(" ", text).strip().casefold()


def tokenize(text: str) -> list[str]:
    """Lower-cased lexical tokens without stopwords (used for BM25 and the hash embedder)."""
    return [t for t in (m.group(0).lower() for m in _TOKEN.finditer(text)) if t not in STOPWORDS]


def estimate_tokens(text: str) -> int:
    """Model-token estimate (~4 characters per token for English prose); never zero for text."""
    stripped = text.strip()
    return max(1, math.ceil(len(stripped) / 4)) if stripped else 0
