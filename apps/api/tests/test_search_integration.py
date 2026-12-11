"""Search and chunk endpoints: per-user visibility, external preview, errors, no leaks."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Sequence
from datetime import date
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from raas_api.auth import mint_dev_token
from raas_api.main import create_app
from raas_api.seed import ACME_TENANT_ID, _seed, subject
from raas_core import db, embeddings
from raas_core.embeddings import EmbeddingError, HashEmbedder
from raas_core.retrieval import rerank, vectorstore
from raas_core.retrieval.vectorstore import VectorStore, create_vector_store
from raas_core.settings import Settings, get_settings

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("db_engine")]


def _auth(handle: str, tenant: uuid.UUID = ACME_TENANT_ID) -> dict[str, str]:
    sub = subject(handle)
    token = mint_dev_token(subject=sub, tenant_id=tenant, email=f"{handle}@x.test", name=handle)
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
async def vectors() -> AsyncIterator[VectorStore]:
    async with db.tenant_session(ACME_TENANT_ID) as session:
        await _seed(session)
        await session.execute(text("DELETE FROM documents"))
        await session.commit()
    dim = get_settings().embedding_dim
    store = await create_vector_store(Settings(qdrant_url=":memory:", embedding_dim=dim)).ready()
    vectorstore.set_vector_store(store)
    embeddings.set_embedder(HashEmbedder(dim))
    rerank.set_reranker(rerank.NoopReranker())
    yield store
    vectorstore.set_vector_store(None)
    embeddings.set_embedder(None)
    rerank.set_reranker(None)
    await store.close()


@pytest.fixture
async def client(vectors: VectorStore) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


@pytest.fixture
async def library(vectors: VectorStore, index_chunks: Any) -> dict[str, uuid.UUID]:
    docs = {}
    for name, groups, classification, valid in (
        ("public", ("all",), 0, None),
        ("security", ("security",), 2, None),
        ("sales", ("sales-engineering",), 1, None),
        ("legal", ("legal",), 3, None),
        ("expired", ("all",), 0, date(2020, 1, 1)),
    ):
        _, chunk_ids = await index_chunks(
            vectors,
            ACME_TENANT_ID,
            [f"{name} encryption statement: data is encrypted at rest with AES-256."],
            title=f"{name} doc",
            groups=groups,
            classification=classification,
            valid_until=valid,
        )
        docs[name] = chunk_ids[0]
    return docs


async def _titles(client: httpx.AsyncClient, who: str, **body: Any) -> list[str]:
    res = await client.post(
        "/api/v1/search", json={"query": "encryption at rest", **body}, headers=_auth(who)
    )
    assert res.status_code == 200, res.text
    return sorted(r["document_title"] for r in res.json()["results"])


async def test_results_follow_document_visibility(
    client: httpx.AsyncClient, library: dict[str, uuid.UUID]
) -> None:
    assert await _titles(client, "ana") == ["expired doc", "public doc"]
    assert await _titles(client, "daniel") == ["expired doc", "public doc", "sales doc"]
    everything = ["expired doc", "legal doc", "public doc", "sales doc", "security doc"]
    assert await _titles(client, "priya") == everything
    assert await _titles(client, "priya", max_classification="nda") == [
        "expired doc",
        "public doc",
        "sales doc",
    ]


async def test_external_preview_uses_disclosable_groups_and_drops_expired(
    client: httpx.AsyncClient, library: dict[str, uuid.UUID]
) -> None:
    # Acme discloses all, security and sales-engineering: legal and expired evidence drop out.
    assert await _titles(client, "priya", external=True) == [
        "public doc",
        "sales doc",
        "security doc",
    ]
    assert await _titles(client, "ana", external=True) == ["public doc"]


async def test_result_shape(client: httpx.AsyncClient, library: dict[str, uuid.UUID]) -> None:
    res = await client.post(
        "/api/v1/search", json={"query": "encryption", "limit": 1}, headers=_auth("ana")
    )
    body = res.json()
    assert body["reranked"] is False
    assert len(body["results"]) == 1
    hit = body["results"][0]
    assert hit["classification"] == "public"
    assert hit["heading_path"][0].endswith("doc")
    assert hit["text"].endswith("AES-256.")
    assert set(hit) >= {"chunk_id", "document_id", "page_start", "score", "expired"}


async def test_validation_and_outage(
    client: httpx.AsyncClient, vectors: VectorStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    for body in ({"query": ""}, {"query": "x", "limit": 21}, {"query": "x", "kinds": ["bogus"]}):
        res = await client.post("/api/v1/search", json=body, headers=_auth("ana"))
        assert res.status_code == 422, body

    class Down(HashEmbedder):
        async def embed(self, texts: Sequence[str]) -> list[list[float]]:
            raise EmbeddingError("embedding service unavailable")

    embeddings.set_embedder(Down(vectors.dim))
    res = await client.post("/api/v1/search", json={"query": "x"}, headers=_auth("ana"))
    assert res.status_code == 503
    assert res.headers["content-type"].startswith("application/problem+json")
    assert (await client.post("/api/v1/search", json={"query": "x"})).status_code == 401


async def test_chunk_lookup_respects_visibility(
    client: httpx.AsyncClient, library: dict[str, uuid.UUID]
) -> None:
    res = await client.get(f"/api/v1/chunks/{library['security']}", headers=_auth("priya"))
    assert res.status_code == 200
    assert res.json()["document_title"] == "security doc"
    assert res.json()["classification"] == "internal"
    # A viewer outside the ACL gets the same 404 as for a passage that does not exist.
    hidden = await client.get(f"/api/v1/chunks/{library['security']}", headers=_auth("ana"))
    missing = await client.get(f"/api/v1/chunks/{uuid.uuid4()}", headers=_auth("ana"))
    assert hidden.status_code == missing.status_code == 404
    assert hidden.json()["detail"] == missing.json()["detail"]
    expired = await client.get(f"/api/v1/chunks/{library['expired']}", headers=_auth("ana"))
    assert expired.json()["expired"] is True
