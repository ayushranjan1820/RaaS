"""
Ingestion pipeline: scan → parse → chunk → embed → index (ADR-0013, ADR-0014).

Status moves `uploaded → scanning → parsing → indexing → indexed`, or ends in `quarantined`
(malware) or `failed` (a deterministic problem such as a corrupt file, or retries exhausted).

Re-running is safe: chunk ids are `uuid5(document, version, ordinal)`, existing chunk rows and
points of the document are replaced, and artifacts are overwritten. The final transaction locks
the document row and re-reads its ACL, classification and status, so a concurrent PATCH (ACL
change) or DELETE can never leave points with stale access metadata or orphaned points.

Artifacts saved next to the original, so Qdrant can be rebuilt without re-parsing or
re-embedding: `v<n>/parsed.json.gz` and `v<n>/embeddings.jsonl.gz`.
"""

from __future__ import annotations

import asyncio
import gzip
import json
import logging
import uuid
from dataclasses import dataclass
from datetime import date
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from raas_core.db import tenant_session
from raas_core.embeddings import Embedder
from raas_core.models import AuditEvent, Document, DocumentAcl
from raas_core.models import Chunk as ChunkRow
from raas_core.retrieval.vectorstore import ChunkPoint, VectorStore
from raas_core.sparse import encode_document
from raas_core.storage import BlobNotFoundError, BlobStore, document_key, document_prefix
from raas_worker.ingest.chunking import Chunk, chunk_document
from raas_worker.ingest.parsing import ParsedDocument, ParseError, parse
from raas_worker.ingest.scanning import MalwareScanner
from raas_worker.ingest.soc2 import default_valid_until, extract_report_meta

log = logging.getLogger(__name__)

CHUNK_NAMESPACE = uuid.UUID("6f1d3c52-9a7e-4f0b-8a43-2b1c5d7e9f10")
SKIP_STATUSES = frozenset({"deleting", "superseded", "quarantined"})


class IngestError(Exception):
    """A deterministic failure: the document is marked failed and the job is not retried."""


@dataclass(frozen=True, slots=True)
class IngestDeps:
    store: BlobStore
    scanner: MalwareScanner
    embedder: Embedder
    vectors: VectorStore


def chunk_id(document_id: uuid.UUID, version: int, ordinal: int) -> uuid.UUID:
    return uuid.uuid5(CHUNK_NAMESPACE, f"{document_id}:{version}:{ordinal}")


def _event(tenant_id: uuid.UUID, document_id: uuid.UUID, action: str, **meta: Any) -> AuditEvent:
    return AuditEvent(
        tenant_id=tenant_id,
        actor_id=None,
        action=action,
        target_type="document",
        target_id=str(document_id),
        meta=meta,
    )


async def _load(
    session: AsyncSession, document_id: uuid.UUID, *, lock: bool = False
) -> Document | None:
    query = select(Document).where(Document.id == document_id)
    if lock:
        query = query.with_for_update()
    return (await session.execute(query)).scalar_one_or_none()


async def _acl(session: AsyncSession, document_id: uuid.UUID) -> list[str]:
    rows = await session.execute(
        select(DocumentAcl.group_name).where(DocumentAcl.document_id == document_id)
    )
    return sorted(rows.scalars())


def access_payload(doc: Document, acl_groups: list[str]) -> dict[str, Any]:
    """The access-control fields every point carries; kept in step by sync_document_payload."""
    return {
        "classification": doc.classification,
        "acl_groups": acl_groups,
        "valid_until": doc.valid_until.isoformat() if doc.valid_until else None,
    }


async def _set_status(
    tenant_id: uuid.UUID, document_id: uuid.UUID, status: str, *, error: str | None = None
) -> bool:
    """Move to `status` unless the document disappeared or is being deleted meanwhile."""
    async with tenant_session(tenant_id) as session, session.begin():
        doc = await _load(session, document_id, lock=True)
        if doc is None or doc.status in SKIP_STATUSES:
            return False
        doc.status = status
        doc.error = error
        if status in ("failed", "quarantined"):
            session.add(_event(tenant_id, document_id, f"document.{status}", error=error))
        return True


async def mark_failed(tenant_id: uuid.UUID, document_id: uuid.UUID, error: str) -> None:
    await _set_status(tenant_id, document_id, "failed", error=error[:500])


def _gzip_json(obj: Any) -> bytes:
    return gzip.compress(json.dumps(obj, separators=(",", ":")).encode(), mtime=0)


def _gzip_jsonl(rows: list[dict[str, Any]]) -> bytes:
    body = "".join(json.dumps(r, separators=(",", ":")) + "\n" for r in rows)
    return gzip.compress(body.encode(), mtime=0)


def _point_payload(doc: Document, chunk: Chunk, acl_groups: list[str]) -> dict[str, Any]:
    return {
        "document_id": str(doc.id),
        "doc_version": doc.version,
        "ordinal": chunk.ordinal,
        "kind": chunk.kind,
        "status": "active",
        "heading_path": chunk.heading_path,
        "page_start": chunk.page_start,
        "page_end": chunk.page_end,
        "control_id": chunk.control_id,
        "tsc_refs": chunk.tsc_refs,
        "exception_noted": chunk.exception_noted,
        **access_payload(doc, acl_groups),
    }


async def process_document(deps: IngestDeps, tenant_id: uuid.UUID, document_id: uuid.UUID) -> str:
    """Run the pipeline; returns the final status (or "skipped"). Transient errors propagate."""
    async with tenant_session(tenant_id) as session:
        doc = await _load(session, document_id)
    if doc is None or doc.status in SKIP_STATUSES:
        return "skipped"
    version, blob_key, mime = doc.version, doc.blob_key, doc.mime

    # 1. Scan before any parser sees the bytes.
    if not await _set_status(tenant_id, document_id, "scanning"):
        return "skipped"
    try:
        data = await deps.store.get(blob_key)
    except BlobNotFoundError as exc:
        raise IngestError("The uploaded file is missing from storage") from exc
    verdict = await deps.scanner.scan(blob_key, data)
    if not verdict.clean:
        await _set_status(
            tenant_id, document_id, "quarantined", error=f"Malware detected: {verdict.detail}"[:500]
        )
        log.warning("quarantined document=%s detail=%s", document_id, verdict.detail)
        return "quarantined"

    # 2. Parse and chunk (CPU-bound: off the event loop).
    if not await _set_status(tenant_id, document_id, "parsing"):
        return "skipped"
    try:
        parsed: ParsedDocument = await asyncio.to_thread(parse, data, mime)
    except ParseError as exc:
        raise IngestError(str(exc)) from exc
    chunks = chunk_document(parsed)
    if not chunks:
        raise IngestError(
            "No text could be extracted. Scanned PDFs need OCR, which is not enabled yet."
        )
    await deps.store.put(
        document_key(tenant_id, document_id, version, "parsed.json.gz"),
        _gzip_json(parsed.to_json()),
        content_type="application/gzip",
    )
    meta: dict[str, Any] = {"parser": parsed.parser}
    if doc.kind == "soc2_report":
        full_text = "\n".join(b.text for b in parsed.blocks if b.text)
        soc2 = extract_report_meta(full_text)
        soc2["exceptions_noted"] = sum(1 for c in chunks if c.exception_noted)
        soc2["control_rows"] = sum(1 for c in chunks if c.kind == "control_row")
        meta["soc2"] = soc2

    # 3. Embed (dense + BM25) and keep the vectors for rebuilds.
    if not await _set_status(tenant_id, document_id, "indexing"):
        return "skipped"
    texts = [c.embedding_text for c in chunks]
    dense = await deps.embedder.embed(texts)
    ids = [chunk_id(document_id, version, c.ordinal) for c in chunks]
    await deps.store.put(
        document_key(tenant_id, document_id, version, "embeddings.jsonl.gz"),
        _gzip_jsonl(
            [
                {"id": str(i), "ordinal": c.ordinal, "dim": len(v), "dense": v}
                for i, c, v in zip(ids, chunks, dense, strict=True)
            ]
        ),
        content_type="application/gzip",
    )

    # 4. Index: replace points, then replace rows and publish under the row lock.
    async with tenant_session(tenant_id) as session:
        doc = await _load(session, document_id)
        if doc is None or doc.status in SKIP_STATUSES:
            return "skipped"
        acl_groups = await _acl(session, document_id)
    await deps.vectors.delete_document(tenant_id, document_id)
    await deps.vectors.upsert(
        tenant_id,
        [
            ChunkPoint(
                id=i,
                dense=v,
                sparse=encode_document(c.embedding_text),
                payload=_point_payload(doc, c, acl_groups),
            )
            for i, c, v in zip(ids, chunks, dense, strict=True)
        ],
    )

    async with tenant_session(tenant_id) as session, session.begin():
        doc = await _load(session, document_id, lock=True)
        if doc is None or doc.status in SKIP_STATUSES:
            # Deleted while we were indexing: the delete job may already have run.
            await deps.vectors.delete_document(tenant_id, document_id)
            return "skipped"
        await session.execute(delete(ChunkRow).where(ChunkRow.document_id == document_id))
        session.add_all(
            ChunkRow(
                id=i,
                tenant_id=tenant_id,
                document_id=document_id,
                doc_version=version,
                ordinal=c.ordinal,
                kind=c.kind,
                heading_path=c.heading_path,
                page_start=c.page_start,
                page_end=c.page_end,
                control_id=c.control_id[:32] if c.control_id else None,
                tsc_refs=c.tsc_refs,
                exception_noted=c.exception_noted,
                token_count=c.token_count,
                text=c.text,
            )
            for i, c in zip(ids, chunks, strict=True)
        )
        valid_until: date | None = doc.valid_until
        if valid_until is None and "soc2" in meta:
            valid_until = default_valid_until(meta["soc2"])
        doc.valid_until = valid_until
        doc.status = "indexed"
        doc.error = None
        doc.page_count = parsed.page_count
        doc.chunk_count = len(chunks)
        doc.meta = {**(doc.meta or {}), **meta}
        # Publish the access fields as they are now, under the lock: an ACL edit made while we
        # embedded (or a derived valid_until) must not leave stale values on the points.
        await deps.vectors.set_document_payload(
            tenant_id, document_id, access_payload(doc, await _acl(session, document_id))
        )
        session.add(
            _event(tenant_id, document_id, "document.indexed", chunks=len(chunks), version=version)
        )
    log.info("indexed document=%s chunks=%d", document_id, len(chunks))
    return "indexed"


async def sync_document_payload(
    vectors: VectorStore, tenant_id: uuid.UUID, document_id: uuid.UUID
) -> bool:
    """Copy the document's current classification, ACL and validity onto its points."""
    async with tenant_session(tenant_id) as session:
        doc = await _load(session, document_id)
        if doc is None or doc.status in SKIP_STATUSES:
            return False
        acl_groups = await _acl(session, document_id)
    await vectors.set_document_payload(tenant_id, document_id, access_payload(doc, acl_groups))
    return True


async def delete_document(
    store: BlobStore, vectors: VectorStore, tenant_id: uuid.UUID, document_id: uuid.UUID
) -> None:
    """Purge points, blobs (original + artifacts, all versions) and the row (chunks cascade)."""
    await vectors.delete_document(tenant_id, document_id)
    await store.delete_prefix(document_prefix(tenant_id, document_id))
    async with tenant_session(tenant_id) as session, session.begin():
        doc = await _load(session, document_id, lock=True)
        if doc is not None:
            await session.delete(doc)
            session.add(_event(tenant_id, document_id, "document.purged"))
