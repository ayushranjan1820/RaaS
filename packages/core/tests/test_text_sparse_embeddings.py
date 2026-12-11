"""Text normalisation, BM25 sparse encoding and embedders (no network)."""

from __future__ import annotations

import json
import math

import httpx
import pytest

from raas_core import embeddings
from raas_core.embeddings import EmbeddingError, HashEmbedder, LiteLLMEmbedder
from raas_core.settings import Settings
from raas_core.sparse import encode_document, encode_query, term_id
from raas_core.textproc import estimate_tokens, normalize, tokenize


def test_normalize_folds_typography_whitespace_and_case() -> None:
    raw = "  Acme\u2019s \u201cMFA\u201d \u2014 enforced\u00ad\n\tALWAYS "
    assert normalize(raw) == 'acme\'s "mfa" - enforced always'
    assert normalize("\ufb01le") == "file"  # NFKC ligature


def test_tokenize_keeps_identifiers_and_drops_stopwords() -> None:
    assert tokenize("Is TLS1.2 used for CC6.1 and ISO-27001 A.8.24?") == [
        "tls1.2",
        "used",
        "cc6.1",
        "iso-27001",
        "a.8.24",
    ]


def test_estimate_tokens() -> None:
    assert estimate_tokens("") == 0
    assert estimate_tokens("  ") == 0
    assert estimate_tokens("abc") == 1
    assert estimate_tokens("x" * 400) == 100


def test_term_ids_are_stable_31_bit() -> None:
    assert term_id("mfa") == term_id("mfa")
    assert 0 <= term_id("encryption") < 2**31
    assert term_id("mfa") != term_id("sso")


def test_document_vector_weights_follow_bm25_saturation() -> None:
    vec = encode_document("encryption encryption encryption keys")
    weights = dict(zip(vec.indices, vec.values, strict=True))
    assert vec.indices == sorted(vec.indices)
    assert weights[term_id("encryption")] > weights[term_id("keys")]
    # Saturation: three occurrences weigh less than three times one occurrence.
    assert weights[term_id("encryption")] < 3 * weights[term_id("keys")]
    assert encode_document("the and of").indices == []


def test_query_vector_is_binary_per_distinct_term() -> None:
    vec = encode_query("MFA mfa enforced")
    assert sorted(vec.values) == [1.0, 1.0]
    assert set(vec.indices) == {term_id("mfa"), term_id("enforced")}


async def test_hash_embedder_is_deterministic_normalised_and_lexical() -> None:
    emb = HashEmbedder(256)
    a, b, c = await emb.embed(
        [
            "MFA is enforced for all workforce accounts",
            "MFA is enforced for workforce accounts",
            "Backups are encrypted and replicated daily",
        ]
    )
    assert a == (await emb.embed(["MFA is enforced for all workforce accounts"]))[0]
    assert math.isclose(sum(x * x for x in a), 1.0)

    def cos(u: list[float], v: list[float]) -> float:
        return sum(x * y for x, y in zip(u, v, strict=True))

    assert cos(a, b) > cos(a, c)
    assert (await emb.embed(["the and"]))[0] == [0.0] * 256


def _settings(**overrides: object) -> Settings:
    return Settings(
        litellm_base_url="http://litellm.test",
        embedding_dim=3,
        embedding_batch_size=2,
        **overrides,  # type: ignore[arg-type]
    )


def _ok(request: httpx.Request) -> httpx.Response:
    body = json.loads(request.content)
    data = [{"index": i, "embedding": [3.0, 0.0, 4.0]} for i in range(len(body["input"]))]
    return httpx.Response(200, json={"data": list(reversed(data))})


async def test_litellm_embedder_batches_normalises_and_sends_alias() -> None:
    seen: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        assert request.url.path == "/v1/embeddings"
        return _ok(request)

    client = httpx.AsyncClient(
        base_url="http://litellm.test", transport=httpx.MockTransport(handler)
    )
    emb = LiteLLMEmbedder(_settings(), client=client)
    vectors = await emb.embed(["a", "b", "c"])
    assert vectors == [[0.6, 0.0, 0.8]] * 3
    assert [len(s["input"]) for s in seen] == [2, 1]  # type: ignore[arg-type]
    assert seen[0]["model"] == "text-embedding-3-large"
    assert seen[0]["dimensions"] == 3
    await emb.close()


async def test_litellm_embedder_retries_transient_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    async def no_sleep(_: float) -> None:
        return None

    monkeypatch.setattr(embeddings.asyncio, "sleep", no_sleep)
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(429) if calls < 3 else _ok(request)

    client = httpx.AsyncClient(
        base_url="http://litellm.test", transport=httpx.MockTransport(handler)
    )
    assert len(await LiteLLMEmbedder(_settings(), client=client).embed(["a"])) == 1
    assert calls == 3

    always_down = httpx.AsyncClient(
        base_url="http://litellm.test", transport=httpx.MockTransport(lambda r: httpx.Response(503))
    )
    with pytest.raises(EmbeddingError, match="unavailable"):
        await LiteLLMEmbedder(_settings(), client=always_down).embed(["a"])


async def test_litellm_embedder_fails_fast_on_client_errors_and_bad_shapes() -> None:
    calls = 0

    def bad_request(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(400)

    client = httpx.AsyncClient(
        base_url="http://litellm.test", transport=httpx.MockTransport(bad_request)
    )
    with pytest.raises(EmbeddingError, match="HTTP 400"):
        await LiteLLMEmbedder(_settings(), client=client).embed(["a"])
    assert calls == 1

    wrong_dim = httpx.AsyncClient(
        base_url="http://litellm.test",
        transport=httpx.MockTransport(
            lambda r: httpx.Response(200, json={"data": [{"index": 0, "embedding": [1.0]}]})
        ),
    )
    with pytest.raises(EmbeddingError, match="wrong shape"):
        await LiteLLMEmbedder(_settings(), client=wrong_dim).embed(["a"])


def test_create_embedder_selects_backend() -> None:
    assert isinstance(embeddings.create_embedder(_settings(embedding_backend="hash")), HashEmbedder)
    assert isinstance(embeddings.create_embedder(_settings()), LiteLLMEmbedder)
