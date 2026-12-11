"""
Ingestion pipeline end to end against real Postgres (RLS), a local blob store, in-process Qdrant
and the deterministic embedder: statuses, chunk rows, points, artifacts, retries and races.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import uuid
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from sample_docs import SOC2_MD, make_pdf
from sqlalchemy import func, select, text

from raas_core import db
from raas_core.embeddings import HashEmbedder
from raas_core.models import AuditEvent, Chunk, Document, DocumentAcl, Group, Tenant
from raas_core.retrieval.vectorstore import VectorStore, create_vector_store
from raas_core.settings import Settings
from raas_core.sparse import encode_query
from raas_core.storage import BlobNotFoundError, LocalBlobStore, document_key, document_prefix
from raas_worker.ingest import pipeline
from raas_worker.ingest.scanning import NoopScanner, ScanResult

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("db_engine")]

TENANT = uuid.UUID("9b0f8a5e-1111-4c4c-8888-000000000001")
OTHER = uuid.UUID("9b0f8a5e-2222-4c4c-8888-000000000002")
DIM = 64
POLICY_MD = b"""# Access Control Policy

## Authentication

MFA is enforced for all workforce accounts using phishing-resistant factors.

## Encryption

Customer data at rest is encrypted with AES-256. Keys rotate every 12 months.
"""


@dataclass
class Env:
    deps: pipeline.IngestDeps
    store: LocalBlobStore
    vectors: VectorStore


class _Infected:
    async def scan(self, key: str, data: bytes) -> ScanResult:
        return ScanResult(clean=False, detail="Eicar-Test-Signature")


@pytest.fixture
async def env(tmp_path: Path) -> AsyncIterator[Env]:
    for tenant, slug in ((TENANT, "ingest-t1"), (OTHER, "ingest-t2")):
        async with db.tenant_session(tenant) as session, session.begin():
            if await session.get(Tenant, tenant) is None:
                session.add(Tenant(id=tenant, slug=slug, name=slug))
                await session.flush()
                session.add_all(
                    Group(tenant_id=tenant, name=name) for name in ("all", "security", "legal")
                )
            await session.execute(text("DELETE FROM documents"))
    store = LocalBlobStore(tmp_path / "blobs")
    vectors = create_vector_store(Settings(qdrant_url=":memory:", embedding_dim=DIM))
    await vectors.ensure_collections()
    yield Env(pipeline.IngestDeps(store, NoopScanner(), HashEmbedder(DIM), vectors), store, vectors)
    await vectors.close()


async def _document(
    env: Env,
    content: bytes,
    *,
    tenant: uuid.UUID = TENANT,
    mime: str = "text/markdown",
    kind: str = "policy",
    groups: Sequence[str] = ("security",),
    classification: int = 2,
) -> uuid.UUID:
    doc_id = uuid.uuid4()
    key = document_key(tenant, doc_id, 1, "file")
    await env.store.put(key, content, content_type=mime)
    async with db.tenant_session(tenant) as session, session.begin():
        session.add(
            Document(
                id=doc_id,
                tenant_id=tenant,
                title="Test",
                kind=kind,
                filename="file",
                mime=mime,
                size_bytes=len(content),
                sha256=hashlib.sha256(content).hexdigest(),
                blob_key=key,
                classification=classification,
                status="uploaded",
                version=1,
            )
        )
        await session.flush()
        session.add_all(
            DocumentAcl(tenant_id=tenant, document_id=doc_id, group_name=g) for g in groups
        )
    return doc_id


async def _doc(doc_id: uuid.UUID, tenant: uuid.UUID = TENANT) -> Document:
    async with db.tenant_session(tenant) as session:
        doc = await session.get(Document, doc_id)
        assert doc is not None
        return doc


async def _chunks(doc_id: uuid.UUID, tenant: uuid.UUID = TENANT) -> list[Chunk]:
    async with db.tenant_session(tenant) as session:
        rows = await session.execute(
            select(Chunk).where(Chunk.document_id == doc_id).order_by(Chunk.ordinal)
        )
        return list(rows.scalars())


async def _points(env: Env, tenant: uuid.UUID, doc_id: uuid.UUID) -> list[dict[str, Any]]:
    records, _ = await env.vectors.client.scroll(
        "chunks", limit=1000, with_payload=True, with_vectors=False
    )
    return [
        {**(r.payload or {}), "id": str(r.id)}
        for r in records
        if (r.payload or {}).get("tenant_id") == str(tenant)
        and (r.payload or {}).get("document_id") == str(doc_id)
    ]


async def _actions(doc_id: uuid.UUID, tenant: uuid.UUID = TENANT) -> list[str]:
    """Audit events are append-only (no role may delete them), so filter by document."""
    async with db.tenant_session(tenant) as session:
        rows = await session.execute(
            select(AuditEvent.action)
            .where(AuditEvent.target_id == str(doc_id))
            .order_by(AuditEvent.created_at)
        )
        return list(rows.scalars())


async def test_markdown_document_is_indexed_end_to_end(env: Env) -> None:
    doc_id = await _document(env, POLICY_MD)
    assert await pipeline.process_document(env.deps, TENANT, doc_id) == "indexed"

    doc = await _doc(doc_id)
    assert (doc.status, doc.error, doc.chunk_count) == ("indexed", None, 2)
    assert doc.meta["parser"] == "markdown"
    chunks = await _chunks(doc_id)
    assert [c.heading_path for c in chunks] == [
        ["Access Control Policy", "Authentication"],
        ["Access Control Policy", "Encryption"],
    ]
    assert chunks[0].id == pipeline.chunk_id(doc_id, 1, 0)
    assert chunks[0].text.startswith("MFA is enforced")

    points = await _points(env, TENANT, doc_id)
    assert sorted(p["id"] for p in points) == sorted(str(c.id) for c in chunks)
    payload = next(p for p in points if p["ordinal"] == 0)
    assert payload["acl_groups"] == ["security"]
    assert payload["classification"] == 2
    assert payload["status"] == "active"
    assert "text" not in payload  # chunk text lives only in Postgres

    # Artifacts for rebuilding Qdrant without re-parsing or re-embedding.
    parsed = json.loads(
        gzip.decompress(await env.store.get(document_key(TENANT, doc_id, 1, "parsed.json.gz")))
    )
    assert parsed["parser"] == "markdown"
    lines = gzip.decompress(
        await env.store.get(document_key(TENANT, doc_id, 1, "embeddings.jsonl.gz"))
    ).splitlines()
    assert [json.loads(line)["id"] for line in lines] == [str(c.id) for c in chunks]
    assert await _actions(doc_id) == ["document.indexed"]

    hits = await env.vectors.hybrid_query(
        TENANT,
        dense=(await HashEmbedder(DIM).embed(["AES-256 encryption at rest"]))[0],
        sparse=encode_query("AES-256 encryption at rest"),
        conditions=[],
        prefetch_limit=10,
        limit=1,
    )
    assert hits[0].id == chunks[1].id


async def test_reprocessing_is_idempotent(env: Env) -> None:
    doc_id = await _document(env, POLICY_MD)
    await pipeline.process_document(env.deps, TENANT, doc_id)
    first = [c.id for c in await _chunks(doc_id)]
    await pipeline.process_document(env.deps, TENANT, doc_id)
    assert [c.id for c in await _chunks(doc_id)] == first
    assert len(await _points(env, TENANT, doc_id)) == len(first)


async def test_soc2_pdf_gets_control_rows_and_report_metadata(env: Env) -> None:
    md_doc = await _document(env, SOC2_MD.encode(), kind="soc2_report")
    await pipeline.process_document(env.deps, TENANT, md_doc)
    doc = await _doc(md_doc)
    assert doc.meta["soc2"]["period_end"] == "2026-09-30"
    assert doc.meta["soc2"]["exceptions_noted"] == 1
    assert doc.meta["soc2"]["control_rows"] == 3
    assert str(doc.valid_until) == "2027-09-30"
    rows = [c for c in await _chunks(md_doc) if c.kind == "control_row"]
    assert [(c.control_id, c.exception_noted) for c in rows] == [
        ("CC6.1", False),
        ("CC6.7", False),
        ("CC7.2", True),
    ]
    points = {p["control_id"]: p for p in await _points(env, TENANT, md_doc) if p["control_id"]}
    assert points["CC7.2"]["exception_noted"] is True
    assert points["CC7.2"]["valid_until"] == "2027-09-30"

    pdf = make_pdf([["1. Overview", "Acme runs on Azure."], ["2. Backups", "Backups are daily."]])
    pdf_doc = await _document(env, pdf, mime="application/pdf")
    assert await pipeline.process_document(env.deps, TENANT, pdf_doc) == "indexed"
    pdf_chunks = await _chunks(pdf_doc)
    assert (await _doc(pdf_doc)).page_count == 2
    assert [(c.page_start, c.heading_path) for c in pdf_chunks] == [
        (1, ["1. Overview"]),
        (2, ["2. Backups"]),
    ]


async def test_infected_upload_is_quarantined_and_never_parsed(env: Env) -> None:
    doc_id = await _document(env, POLICY_MD)
    deps = pipeline.IngestDeps(env.store, _Infected(), env.deps.embedder, env.vectors)
    assert await pipeline.process_document(deps, TENANT, doc_id) == "quarantined"
    doc = await _doc(doc_id)
    assert doc.status == "quarantined"
    assert doc.error == "Malware detected: Eicar-Test-Signature"
    assert await _chunks(doc_id) == []
    assert await _actions(doc_id) == ["document.quarantined"]
    # A quarantined document is never picked up again.
    assert await pipeline.process_document(env.deps, TENANT, doc_id) == "skipped"


async def test_deterministic_failures_raise_ingest_error(env: Env) -> None:
    corrupt = await _document(env, b"%PDF-1.7 broken", mime="application/pdf")
    with pytest.raises(pipeline.IngestError, match="damaged"):
        await pipeline.process_document(env.deps, TENANT, corrupt)
    await pipeline.mark_failed(TENANT, corrupt, "The PDF is damaged or password-protected")
    doc = await _doc(corrupt)
    assert (doc.status, doc.error) == ("failed", "The PDF is damaged or password-protected")

    empty = await _document(env, make_pdf([[""]]), mime="application/pdf")
    with pytest.raises(pipeline.IngestError, match="No text could be extracted"):
        await pipeline.process_document(env.deps, TENANT, empty)

    missing = await _document(env, POLICY_MD)
    await env.store.delete_prefix(document_prefix(TENANT, missing))
    with pytest.raises(pipeline.IngestError, match="missing"):
        await pipeline.process_document(env.deps, TENANT, missing)


async def test_acl_changes_resync_points(env: Env) -> None:
    doc_id = await _document(env, POLICY_MD)
    await pipeline.process_document(env.deps, TENANT, doc_id)
    async with db.tenant_session(TENANT) as session, session.begin():
        await session.execute(
            text("DELETE FROM document_acl WHERE document_id = :d"), {"d": doc_id}
        )
        session.add(DocumentAcl(tenant_id=TENANT, document_id=doc_id, group_name="legal"))
        doc = await session.get(Document, doc_id)
        assert doc is not None
        doc.classification = 3
    assert await pipeline.sync_document_payload(env.vectors, TENANT, doc_id)
    for point in await _points(env, TENANT, doc_id):
        assert point["acl_groups"] == ["legal"]
        assert point["classification"] == 3


async def test_acl_change_during_embedding_is_not_lost(env: Env) -> None:
    doc_id = await _document(env, POLICY_MD)

    class ChangesAclWhileEmbedding(HashEmbedder):
        async def embed(self, texts: Sequence[str]) -> list[list[float]]:
            async with db.tenant_session(TENANT) as session, session.begin():
                session.add(DocumentAcl(tenant_id=TENANT, document_id=doc_id, group_name="legal"))
            return await super().embed(texts)

    deps = pipeline.IngestDeps(env.store, NoopScanner(), ChangesAclWhileEmbedding(DIM), env.vectors)
    await pipeline.process_document(deps, TENANT, doc_id)
    for point in await _points(env, TENANT, doc_id):
        assert point["acl_groups"] == ["legal", "security"]


async def test_delete_during_indexing_leaves_no_points(env: Env) -> None:
    doc_id = await _document(env, POLICY_MD)

    class DeletesWhileEmbedding(HashEmbedder):
        async def embed(self, texts: Sequence[str]) -> list[list[float]]:
            async with db.tenant_session(TENANT) as session, session.begin():
                doc = await session.get(Document, doc_id)
                assert doc is not None
                doc.status = "deleting"
            return await super().embed(texts)

    deps = pipeline.IngestDeps(env.store, NoopScanner(), DeletesWhileEmbedding(DIM), env.vectors)
    assert await pipeline.process_document(deps, TENANT, doc_id) == "skipped"
    assert await _points(env, TENANT, doc_id) == []
    assert (await _doc(doc_id)).status == "deleting"


async def test_delete_purges_points_blobs_and_rows_within_the_tenant(env: Env) -> None:
    mine = await _document(env, POLICY_MD)
    theirs = await _document(env, POLICY_MD, tenant=OTHER)
    await pipeline.process_document(env.deps, TENANT, mine)
    await pipeline.process_document(env.deps, OTHER, theirs)

    await pipeline.delete_document(env.store, env.vectors, TENANT, mine)
    assert await _points(env, TENANT, mine) == []
    with pytest.raises(BlobNotFoundError):
        await env.store.get(document_key(TENANT, mine, 1, "file"))
    async with db.tenant_session(TENANT) as session:
        assert await session.get(Document, mine) is None
        count = await session.execute(select(func.count()).select_from(Chunk))
        assert count.scalar_one() == 0
    assert "document.purged" in await _actions(mine)
    # The other tenant is untouched.
    assert len(await _points(env, OTHER, theirs)) == 2
    assert (await _doc(theirs, OTHER)).status == "indexed"
    # Purging twice is harmless (job retries).
    await pipeline.delete_document(env.store, env.vectors, TENANT, mine)


async def test_chunks_are_invisible_to_other_tenants(env: Env) -> None:
    doc_id = await _document(env, POLICY_MD)
    await pipeline.process_document(env.deps, TENANT, doc_id)
    assert await _chunks(doc_id, OTHER) == []
    assert await pipeline.process_document(env.deps, OTHER, doc_id) == "skipped"


async def test_task_failure_policy(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    from raas_core.embeddings import EmbeddingError
    from raas_worker.ingest import tasks

    current = env.deps

    async def fake_deps() -> pipeline.IngestDeps:
        return current

    monkeypatch.setattr(tasks, "deps", fake_deps)

    def context(attempts: int) -> Any:
        return SimpleNamespace(job=SimpleNamespace(id=1, attempts=attempts))

    # Deterministic error: failed at once, no retry.
    corrupt = await _document(env, b"%PDF-1.7 broken", mime="application/pdf")
    assert await tasks.process_document(context(0), str(TENANT), str(corrupt)) == "failed"
    assert (await _doc(corrupt)).status == "failed"

    # Transient error: retried (raised) and left in progress until the last attempt.
    class Down(HashEmbedder):
        async def embed(self, texts: Sequence[str]) -> list[list[float]]:
            raise EmbeddingError("embedding service unavailable")

    current = pipeline.IngestDeps(env.store, NoopScanner(), Down(DIM), env.vectors)
    flaky = await _document(env, POLICY_MD)
    with pytest.raises(EmbeddingError):
        await tasks.process_document(context(0), str(TENANT), str(flaky))
    assert (await _doc(flaky)).status == "indexing"
    with pytest.raises(EmbeddingError):
        await tasks.process_document(context(tasks.MAX_RETRIES), str(TENANT), str(flaky))
    doc = await _doc(flaky)
    assert doc.status == "failed"
    assert doc.error is not None
    assert "failed repeatedly" in doc.error
