"""Deterministic citation verification and the TEI reranker client."""

from __future__ import annotations

import json
import uuid

import httpx
import pytest

from raas_core.retrieval.citations import (
    Citation,
    find_quote,
    normalize_with_map,
    verify_citation,
    verify_citations,
)
from raas_core.retrieval.rerank import (
    NoopReranker,
    RerankError,
    TEIReranker,
    create_reranker,
)
from raas_core.settings import Settings

CHUNK = uuid.uuid4()
TEXT = (
    "Access Control.\n\nMulti-factor authentication (MFA) is enforced for all workforce "
    "accounts using phishing\u2011resistant factors. Access reviews run quarterly."
)


def test_normalize_with_map_tracks_source_offsets() -> None:
    norm, origin = normalize_with_map("A\u2019B  \n C\ufb01")
    assert norm == "a'b cfi"
    assert len(origin) == len(norm)
    assert [origin[i] for i in range(len(norm))] == [
        0,
        1,
        2,
        7,
        7,
        8,
        8,
    ]  # a collapsed space maps to the next char


def test_exact_quote_after_normalisation_returns_original_span() -> None:
    quote = "MFA)   is ENFORCED for all workforce accounts"
    score, span, exact = find_quote(quote, TEXT)
    assert (score, exact) == (1.0, True)
    assert span is not None
    assert TEXT[span[0] : span[1]] == "MFA) is enforced for all workforce accounts"


def test_fuzzy_match_tolerates_parser_noise_but_not_omissions() -> None:
    noisy = "Multi-factor authentication (MFA) is enforced for all work-force accounts"
    check = verify_citation(Citation(CHUNK, noisy), {CHUNK: TEXT})
    assert check.valid
    assert check.reason == "fuzzy"
    assert check.score >= 0.9
    assert check.span is not None
    assert TEXT[check.span[0] : check.span[1]].startswith("Multi-factor")

    dropped_word = "MFA is enforced for all accounts using phishing-resistant factors"
    assert not verify_citation(Citation(CHUNK, dropped_word), {CHUNK: TEXT}).valid
    invented = "Hardware security keys are mandatory for every administrator account"
    result = verify_citation(Citation(CHUNK, invented), {CHUNK: TEXT})
    assert (result.valid, result.reason) == (False, "quote_not_found")


def test_short_quotes_must_match_exactly() -> None:
    assert verify_citation(Citation(CHUNK, "reviews run quarterly"), {CHUNK: TEXT}).valid
    assert not verify_citation(Citation(CHUNK, "reviews run yearly"), {CHUNK: TEXT}).valid


def test_chunk_must_have_been_retrieved_and_quote_non_empty() -> None:
    other = uuid.uuid4()
    checks = verify_citations(
        [Citation(other, "MFA is enforced"), Citation(CHUNK, "   ")], {CHUNK: TEXT}
    )
    assert [(c.valid, c.reason) for c in checks] == [
        (False, "not_retrieved"),
        (False, "empty_quote"),
    ]


async def test_tei_reranker_maps_scores_by_index() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert request.url.path == "/rerank"
        assert body["truncate"] is True
        assert body["query"] == "mfa"
        # TEI returns results sorted by score, not by input order.
        return httpx.Response(200, json=[{"index": 1, "score": 0.9}, {"index": 0, "score": 0.1}])

    client = httpx.AsyncClient(base_url="http://tei", transport=httpx.MockTransport(handler))
    reranker = TEIReranker("http://tei", client=client)
    assert await reranker.rerank("mfa", ["a", "b"]) == [0.1, 0.9]
    assert await reranker.rerank("mfa", []) == []
    await reranker.close()


async def test_tei_reranker_errors() -> None:
    for transport in (
        httpx.MockTransport(lambda r: httpx.Response(503)),
        httpx.MockTransport(lambda r: httpx.Response(200, json=[{"index": 0, "score": 1.0}])),
        httpx.MockTransport(lambda r: httpx.Response(200, json=[{"index": 7, "score": 1.0}])),
    ):
        client = httpx.AsyncClient(base_url="http://tei", transport=transport)
        with pytest.raises(RerankError):
            await TEIReranker("http://tei", client=client).rerank("q", ["a", "b"])


def test_create_reranker() -> None:
    assert isinstance(create_reranker(Settings(reranker_backend="none")), NoopReranker)
    assert isinstance(create_reranker(Settings(reranker_backend="tei")), TEIReranker)
