"""
Knowledge search (the playground) and chunk lookup (the citation viewer).

Both are scoped to what the signed-in user may see: curators see every document, other roles
see documents shared with "all" or one of their groups (the same rule as the documents list).
`external=true` previews what a questionnaire run could use: it further limits results to the
tenant's disclosable groups and drops expired evidence.
"""

from __future__ import annotations

import logging
import time
import uuid
from datetime import date
from typing import Annotated

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from raas_api.deps import ContextDep, SessionDep
from raas_api.problems import Problem
from raas_api.routers.documents import ClassificationName, DocumentKind, visible_documents
from raas_core.models import DEFAULT_TENANT_SETTINGS, Chunk, Document, Group, GroupMember, Tenant
from raas_core.retrieval.service import (
    AccessScope,
    RetrievalUnavailableError,
    RetrievedChunk,
    retrieval_service,
)
from raas_core.tenancy import Classification, Role, TenantContext

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1", tags=["search"])

ChunkKind = Annotated[str, Field(pattern="^(text|table|control_row)$")]


class SearchIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=1, max_length=1000)
    limit: int = Field(default=8, ge=1, le=20)
    max_classification: ClassificationName | None = None
    external: bool = False
    document_ids: list[uuid.UUID] | None = Field(default=None, max_length=50)
    kinds: list[ChunkKind] | None = None


class ChunkOut(BaseModel):
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    document_title: str
    document_kind: DocumentKind
    doc_version: int
    ordinal: int
    kind: str
    text: str
    heading_path: list[str]
    page_start: int | None
    page_end: int | None
    control_id: str | None
    tsc_refs: list[str]
    exception_noted: bool
    classification: ClassificationName
    valid_until: date | None
    expired: bool


class SearchHit(ChunkOut):
    score: float
    rerank_score: float | None


class SearchOut(BaseModel):
    query: str
    results: list[SearchHit]
    reranked: bool
    candidates: int
    took_ms: int


def _classification(value: int) -> ClassificationName:
    return Classification(value).name.lower()  # type: ignore[return-value]


def to_hit(c: RetrievedChunk) -> SearchHit:
    return SearchHit(
        chunk_id=c.chunk_id,
        document_id=c.document_id,
        document_title=c.document_title,
        document_kind=c.document_kind,
        doc_version=c.doc_version,
        ordinal=c.ordinal,
        kind=c.kind,
        text=c.text,
        heading_path=c.heading_path,
        page_start=c.page_start,
        page_end=c.page_end,
        control_id=c.control_id,
        tsc_refs=c.tsc_refs,
        exception_noted=c.exception_noted,
        classification=_classification(c.classification),
        valid_until=c.valid_until,
        expired=c.expired,
        score=c.score,
        rerank_score=c.rerank_score,
    )


async def _member_groups(session: AsyncSession, ctx: TenantContext) -> list[str]:
    rows = await session.execute(
        select(Group.name)
        .join(GroupMember, GroupMember.group_id == Group.id)
        .where(GroupMember.user_id == ctx.user_id)
    )
    return list(rows.scalars())


async def _disclosable_groups(session: AsyncSession, ctx: TenantContext) -> list[str]:
    raw = (
        await session.execute(select(Tenant.settings).where(Tenant.id == ctx.tenant_id))
    ).scalar_one_or_none() or {}
    groups = raw.get("disclosable_groups", DEFAULT_TENANT_SETTINGS["disclosable_groups"])
    return [str(g) for g in groups]


async def viewer_scope(
    session: AsyncSession,
    ctx: TenantContext,
    *,
    external: bool = False,
    max_classification: ClassificationName | None = None,
    document_ids: list[uuid.UUID] | None = None,
    kinds: list[str] | None = None,
) -> AccessScope:
    """What the signed-in user may retrieve; `external` narrows it to a questionnaire's view."""
    curator = ctx.has_any(Role.ADMIN, Role.KNOWLEDGE_MANAGER)
    return AccessScope.for_viewer(
        ctx.tenant_id,
        curator=curator,
        member_groups=[] if curator else await _member_groups(session, ctx),
    ).narrowed(
        max_classification=(
            Classification.parse(max_classification) if max_classification else None
        ),
        groups=await _disclosable_groups(session, ctx) if external else None,
        document_ids=document_ids,
        kinds=kinds,
        exclude_expired=external,
    )


@router.post("/search", response_model=SearchOut)
async def search(body: SearchIn, ctx: ContextDep, session: SessionDep) -> SearchOut:
    started = time.perf_counter()
    scope = await viewer_scope(
        session,
        ctx,
        external=body.external,
        max_classification=body.max_classification,
        document_ids=body.document_ids,
        kinds=body.kinds,
    )
    try:
        result = await retrieval_service().search(session, scope, body.query, limit=body.limit)
    except RetrievalUnavailableError as exc:
        log.warning("search unavailable: %s", exc)
        raise Problem(
            503, "Search is temporarily unavailable. Try again shortly.", title="Unavailable"
        ) from exc
    took = int((time.perf_counter() - started) * 1000)
    # Query text may be confidential: log sizes and timings only.
    log.info(
        "search tenant=%s results=%d candidates=%d reranked=%s took_ms=%d",
        ctx.tenant_id,
        len(result.chunks),
        result.candidates,
        result.reranked,
        took,
    )
    return SearchOut(
        query=body.query,
        results=[to_hit(c) for c in result.chunks],
        reranked=result.reranked,
        candidates=result.candidates,
        took_ms=took,
    )


@router.get("/chunks/{chunk_id}", response_model=ChunkOut)
async def get_chunk(chunk_id: uuid.UUID, ctx: ContextDep, session: SessionDep) -> ChunkOut:
    """A cited passage, if the viewer may see its document (404 otherwise: no existence leak)."""
    visible = visible_documents(ctx).subquery()
    row = (
        await session.execute(
            select(Chunk, Document)
            .join(Document, Document.id == Chunk.document_id)
            .where(Chunk.id == chunk_id, Document.id.in_(select(visible.c.id)))
        )
    ).first()
    if row is None:
        raise Problem(404, "Passage not found")
    chunk, doc = row
    return ChunkOut(
        chunk_id=chunk.id,
        document_id=doc.id,
        document_title=doc.title,
        document_kind=doc.kind,
        doc_version=chunk.doc_version,
        ordinal=chunk.ordinal,
        kind=chunk.kind,
        text=chunk.text,
        heading_path=list(chunk.heading_path),
        page_start=chunk.page_start,
        page_end=chunk.page_end,
        control_id=chunk.control_id,
        tsc_refs=list(chunk.tsc_refs),
        exception_noted=chunk.exception_noted,
        classification=_classification(doc.classification),
        valid_until=doc.valid_until,
        expired=doc.valid_until is not None and doc.valid_until < date.today(),
    )
