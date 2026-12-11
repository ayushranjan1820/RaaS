"""
The answer library: approved answers written back for reuse, looked up before drafting.

Write-back happens when a reviewer approves or edits an answer. The entry inherits access from
its sources: its classification is the highest classification among the cited documents, and its
groups the intersection of their ACLs ("all" is neutral). So a reused answer can only reach a
questionnaire that could read every source behind it. An answer without sources (a human wrote
it from scratch) takes the questionnaire's disclosure level and is visible to "all".

Lookup is exact: the normalised question text plus the answer format (the same key that
clusters duplicates within a run) must match an active entry the run's scope may read. Then
every source chunk must still be current (same document version, still indexed, not expired);
otherwise the entry is marked `stale` and the question is drafted afresh. Near-duplicate reuse
(embedding similarity plus a fast-model equivalence check) is a later addition; exact reuse
already covers the bulk of repeated questions across customers' questionnaires.
"""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from raas_core.models import (
    Answer,
    Chunk,
    Document,
    DocumentAcl,
    LibraryAnswer,
    Question,
    Questionnaire,
    Tenant,
)
from raas_core.questionnaires.runs import cluster_key, tenant_settings
from raas_core.retrieval.service import ALL_GROUP, AccessScope


def library_key(question: str, answer_format: dict[str, Any]) -> str:
    return hashlib.sha256(cluster_key(question, answer_format).encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class LibraryHit:
    id: uuid.UUID
    version: int
    short_value: str | None
    answer_text: str
    citations: list[dict[str, Any]]
    approved_at: datetime


def inherit_acl(
    docs: list[tuple[int, set[str]]], fallback_classification: int
) -> tuple[int, list[str]]:
    """(classification, groups) for an answer built from these (classification, groups) docs."""
    if not docs:
        return fallback_classification, [ALL_GROUP]
    classification = max(c for c, _ in docs)
    restricted = [g for _, g in docs if ALL_GROUP not in g]
    if not restricted:
        return classification, [ALL_GROUP]
    groups = set.intersection(*restricted)
    return classification, sorted(groups)


async def write_back(
    session: AsyncSession,
    q: Question,
    a: Answer,
    *,
    user_id: uuid.UUID | None,
) -> LibraryAnswer | None:
    """Upsert the approved answer into the library (caller's transaction)."""
    tenant = await session.get(Tenant, q.tenant_id)
    if tenant is None or not tenant_settings(tenant.settings).get("library_writeback", True):
        return None
    questionnaire = await session.get(Questionnaire, q.questionnaire_id)
    assert questionnaire is not None
    chunk_ids = {
        uuid.UUID(c["chunk_id"]) for c in a.citations if c.get("chunk_id") and c.get("valid")
    }
    sources: list[dict[str, Any]] = []
    docs: list[tuple[int, set[str]]] = []
    if chunk_ids:
        rows = await session.execute(
            select(Chunk.id, Chunk.document_id, Chunk.doc_version, Document.classification)
            .join(Document, Document.id == Chunk.document_id)
            .where(Chunk.id.in_(chunk_ids))
        )
        doc_ids: dict[uuid.UUID, int] = {}
        for chunk_id, document_id, doc_version, classification in rows:
            sources.append(
                {
                    "chunk_id": str(chunk_id),
                    "document_id": str(document_id),
                    "doc_version": doc_version,
                }
            )
            doc_ids[document_id] = classification
        acl_rows = await session.execute(
            select(DocumentAcl.document_id, DocumentAcl.group_name).where(
                DocumentAcl.document_id.in_(list(doc_ids))
            )
        )
        groups: dict[uuid.UUID, set[str]] = {d: set() for d in doc_ids}
        for document_id, group in acl_rows:
            groups[document_id].add(group)
        docs = [(doc_ids[d], groups[d]) for d in doc_ids]
    classification, acl = inherit_acl(docs, questionnaire.disclosure_level)
    key = library_key(q.text, q.answer_format)
    entry = (
        await session.execute(
            select(LibraryAnswer)
            .where(LibraryAnswer.tenant_id == q.tenant_id, LibraryAnswer.key == key)
            .with_for_update()
        )
    ).scalar_one_or_none()
    fields: dict[str, Any] = {
        "question": q.text.strip(),
        "answer_format": q.answer_format,
        "short_value": a.short_value,
        "answer_text": a.answer_text,
        "citations": a.citations,
        "sources": sources,
        "topic": q.topic,
        "classification": classification,
        "acl_groups": acl,
        "status": "active",
        "source_question_id": q.id,
        "approved_by": user_id,
        "approved_at": datetime.now(UTC),
    }
    if entry is None:
        entry = LibraryAnswer(tenant_id=q.tenant_id, key=key, version=1, **fields)
        session.add(entry)
    else:
        unchanged = entry.answer_text == a.answer_text and entry.short_value == a.short_value
        for name, value in fields.items():
            setattr(entry, name, value)
        if not unchanged:
            entry.version += 1
    return entry


async def mark_stale(session: AsyncSession, library_id: str | None) -> None:
    if library_id:
        await session.execute(
            update(LibraryAnswer)
            .where(LibraryAnswer.id == uuid.UUID(library_id), LibraryAnswer.status == "active")
            .values(status="stale")
        )


async def _current(session: AsyncSession, sources: list[dict[str, Any]], today: date) -> bool:
    if not sources:
        return True
    ids = [uuid.UUID(s["chunk_id"]) for s in sources]
    rows = await session.execute(
        select(Chunk.id, Chunk.doc_version, Document.version, Document.status, Document.valid_until)
        .join(Document, Document.id == Chunk.document_id)
        .where(Chunk.id.in_(ids))
    )
    found = {cid: (cv, dv, st, vu) for cid, cv, dv, st, vu in rows}
    for s in sources:
        row = found.get(uuid.UUID(s["chunk_id"]))
        if row is None:
            return False
        chunk_version, doc_version, status, valid_until = row
        if status != "indexed" or chunk_version != s["doc_version"] or doc_version != chunk_version:
            return False
        if valid_until is not None and valid_until < today:
            return False
    return True


async def lookup(
    session: AsyncSession,
    scope: AccessScope,
    question: str,
    answer_format: dict[str, Any],
    *,
    today: date | None = None,
) -> LibraryHit | None:
    """An active, fresh library answer the scope may read; marks stale entries it finds."""
    query = select(LibraryAnswer).where(
        LibraryAnswer.tenant_id == scope.tenant_id,
        LibraryAnswer.key == library_key(question, answer_format),
        LibraryAnswer.status == "active",
        LibraryAnswer.classification <= scope.max_classification,
    )
    if scope.groups is not None:
        query = query.where(LibraryAnswer.acl_groups.overlap(sorted(scope.groups)))
    entry = (await session.execute(query)).scalar_one_or_none()
    if entry is None:
        return None
    if not await _current(session, entry.sources, today or date.today()):
        await session.execute(
            update(LibraryAnswer).where(LibraryAnswer.id == entry.id).values(status="stale")
        )
        return None
    return LibraryHit(
        id=entry.id,
        version=entry.version,
        short_value=entry.short_value,
        answer_text=entry.answer_text,
        citations=list(entry.citations),
        approved_at=entry.approved_at,
    )
