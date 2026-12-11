"""RetrievalService against Postgres (RLS) + in-process Qdrant: scopes, re-checks, reranking."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Sequence
from datetime import date
from typing import Any

import pytest
from sqlalchemy import text

from raas_core import db
from raas_core.embeddings import EmbeddingError, HashEmbedder
from raas_core.models import Document, Group, Tenant
from raas_core.retrieval.rerank import NoopReranker, RerankError
from raas_core.retrieval.service import (
    AccessScope,
    RetrievalService,
    RetrievalUnavailableError,
)
from raas_core.retrieval.vectorstore import VectorStore, create_vector_store
from raas_core.settings import Settings

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("db_engine")]

T1 = uuid.UUID("7c1d0000-0000-4000-8000-000000000001")
T2 = uuid.UUID("7c1d0000-0000-4000-8000-000000000002")
DIM = 64
SETTINGS = Settings(retrieval_prefetch=20, rerank_candidates=5)


@pytest.fixture
async def vectors() -> AsyncIterator[VectorStore]:
    for tenant, slug in ((T1, "retr-t1"), (T2, "retr-t2")):
        async with db.tenant_session(tenant) as session, session.begin():
            if await session.get(Tenant, tenant) is None:
                session.add(Tenant(id=tenant, slug=slug, name=slug))
                await session.flush()
                session.add_all(
                    Group(tenant_id=tenant, name=n) for n in ("all", "security", "legal")
                )
            await session.execute(text("DELETE FROM documents"))
    store = create_vector_store(Settings(qdrant_url=":memory:", embedding_dim=DIM))
    yield await store.ready()
    await store.close()


def _service(vectors: VectorStore, reranker: Any = None) -> RetrievalService:
    return RetrievalService(vectors, HashEmbedder(DIM), reranker or NoopReranker(), SETTINGS)


def _viewer(tenant: uuid.UUID = T1, groups: Sequence[str] = ()) -> AccessScope:
    return AccessScope.for_viewer(tenant, curator=False, member_groups=groups)


async def _search(vectors: VectorStore, scope: AccessScope, query: str, **kw: Any) -> list[str]:
    async with db.tenant_session(scope.tenant_id) as session:
        result = await _service(vectors, kw.pop("reranker", None)).search(
            session, scope, query, **kw
        )
    return [c.text for c in result.chunks]


async def test_results_are_ranked_and_resolved_from_postgres(
    vectors: VectorStore, index_chunks: Any
) -> None:
    await index_chunks(
        vectors,
        T1,
        [
            "Customer data at rest is encrypted with AES-256 and keys rotate yearly.",
            "Employees complete security awareness training every year.",
            "Backups are replicated to a second region daily.",
        ],
        title="Security Policy",
    )
    scope = _viewer()
    async with db.tenant_session(T1) as session:
        result = await _service(vectors).search(session, scope, "AES-256 encryption at rest")
    top = result.chunks[0]
    assert top.text.startswith("Customer data at rest")
    assert top.document_title == "Security Policy"
    assert top.heading_path == ["Security Policy", "Section"]
    assert top.page_start == 1
    assert result.reranked is False
    assert result.dropped == 0


async def test_acl_and_classification_scopes(vectors: VectorStore, index_chunks: Any) -> None:
    await index_chunks(vectors, T1, ["Public encryption overview: TLS 1.2 everywhere."])
    await index_chunks(
        vectors,
        T1,
        ["Restricted encryption runbook: HSM key ceremony steps."],
        groups=("security",),
        classification=3,
    )
    q = "encryption"
    assert len(await _search(vectors, _viewer(), q)) == 1
    assert len(await _search(vectors, _viewer(groups=["security"]), q)) == 2
    curator = AccessScope.for_viewer(T1, curator=True, member_groups=[])
    assert len(await _search(vectors, curator, q)) == 2
    assert len(await _search(vectors, curator.narrowed(max_classification=1), q)) == 1
    # Narrowing can never widen: a viewer asking for "security" still lacks it.
    assert len(await _search(vectors, _viewer().narrowed(groups=["security"]), q)) == 1
    run = AccessScope.for_disclosure(T1, disclosure_level=1, disclosable_groups=["security"])
    assert await _search(vectors, run, q) == ["Public encryption overview: TLS 1.2 everywhere."]


async def test_other_tenants_are_never_returned(vectors: VectorStore, index_chunks: Any) -> None:
    await index_chunks(vectors, T2, ["Tenant two secret: MFA via hardware keys."])
    assert await _search(vectors, _viewer(T1), "MFA hardware keys") == []
    assert len(await _search(vectors, _viewer(T2), "MFA hardware keys")) == 1


async def test_postgres_recheck_drops_drifted_points(
    vectors: VectorStore, index_chunks: Any
) -> None:
    doc_id, _ = await index_chunks(vectors, T1, ["Incident response plan is tested yearly."])
    # The ACL was narrowed in Postgres but the payload sync has not run yet.
    async with db.tenant_session(T1) as session, session.begin():
        await session.execute(
            text("UPDATE document_acl SET group_name = 'legal' WHERE document_id = :d"),
            {"d": doc_id},
        )
    async with db.tenant_session(T1) as session:
        result = await _service(vectors).search(session, _viewer(), "incident response")
    assert result.chunks == []
    assert result.dropped == 1
    # Documents being deleted or re-indexed drop out too.
    async with db.tenant_session(T1) as session, session.begin():
        doc = await session.get(Document, doc_id)
        assert doc is not None
        doc.status = "deleting"
    curator = AccessScope.for_viewer(T1, curator=True, member_groups=[])
    assert await _search(vectors, curator, "incident response") == []


async def test_expired_evidence_is_flagged_and_excluded_for_runs(
    vectors: VectorStore, index_chunks: Any
) -> None:
    await index_chunks(
        vectors, T1, ["SOC 2 report covers availability."], valid_until=date(2026, 1, 31)
    )
    async with db.tenant_session(T1) as session:
        viewer = await _service(vectors).search(
            session, _viewer(), "SOC 2 availability", today=date(2026, 6, 1)
        )
    assert viewer.chunks[0].expired is True
    run = AccessScope.for_disclosure(T1, disclosure_level=3, disclosable_groups=[])
    assert await _search(vectors, run, "SOC 2 availability", today=date(2026, 6, 1)) == []


async def test_reranker_reorders_and_failures_fall_back(
    vectors: VectorStore, index_chunks: Any
) -> None:
    await index_chunks(
        vectors,
        T1,
        ["Password policy: twelve characters minimum.", "Password managers are provided."],
    )

    class Reverse:
        enabled = True

        async def rerank(self, query: str, texts: Sequence[str]) -> list[float]:
            return [float(i) for i in range(len(texts))]

        async def close(self) -> None:
            return None

    class Broken(Reverse):
        async def rerank(self, query: str, texts: Sequence[str]) -> list[float]:
            raise RerankError("down")

    plain = await _search(vectors, _viewer(), "password policy characters")
    reordered = await _search(vectors, _viewer(), "password policy characters", reranker=Reverse())
    assert reordered == list(reversed(plain))
    async with db.tenant_session(T1) as session:
        fallback = await _service(vectors, Broken()).search(session, _viewer(), "password policy")
    assert fallback.reranked is False
    assert len(fallback.chunks) == 2


async def test_rewrites_are_fused_and_limit_applies(
    vectors: VectorStore, index_chunks: Any
) -> None:
    await index_chunks(
        vectors,
        T1,
        ["Vulnerability scans run weekly.", "Penetration tests are performed annually."],
    )
    async with db.tenant_session(T1) as session:
        result = await _service(vectors).search(
            session, _viewer(), "vulnerability scans", rewrites=["penetration tests"], limit=2
        )
    assert {c.text for c in result.chunks} == {
        "Vulnerability scans run weekly.",
        "Penetration tests are performed annually.",
    }
    assert result.queries == ["vulnerability scans", "penetration tests"]
    async with db.tenant_session(T1) as session:
        assert (await _service(vectors).search(session, _viewer(), "   ")).chunks == []


async def test_embedding_outage_is_reported_as_unavailable(vectors: VectorStore) -> None:
    class Down(HashEmbedder):
        async def embed(self, texts: Sequence[str]) -> list[list[float]]:
            raise EmbeddingError("embedding service unavailable")

    service = RetrievalService(vectors, Down(DIM), NoopReranker(), SETTINGS)
    async with db.tenant_session(T1) as session:
        with pytest.raises(RetrievalUnavailableError):
            await service.search(session, _viewer(), "anything")
