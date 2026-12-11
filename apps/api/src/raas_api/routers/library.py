"""
The answer library: approved answers kept for reuse (see `raas_core.library`).

Viewers see only entries they could read every source of: an entry's classification and groups
are inherited from its sources, and the same viewer scope as `/search` applies. Curators (admin,
knowledge manager) see everything and can archive an entry so runs stop reusing it.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel
from sqlalchemy import func, or_, select

from raas_api.deps import ContextDep, SessionDep, require_roles
from raas_api.problems import Problem
from raas_api.routers.documents import ClassificationName
from raas_api.routers.search import viewer_scope
from raas_core import audit
from raas_core.models import LibraryAnswer
from raas_core.retrieval.service import AccessScope
from raas_core.tenancy import Classification, Role, TenantContext

router = APIRouter(prefix="/api/v1/library", tags=["library"])

CuratorDep = Annotated[TenantContext, Depends(require_roles(Role.ADMIN, Role.KNOWLEDGE_MANAGER))]


class LibraryAnswerOut(BaseModel):
    id: uuid.UUID
    question: str
    answer_format: dict[str, Any]
    short_value: str | None
    answer_text: str
    citations: list[dict[str, Any]]
    topic: str | None
    classification: ClassificationName
    acl_groups: list[str]
    status: str
    version: int
    source_question_id: uuid.UUID | None
    approved_by: uuid.UUID | None
    approved_at: datetime
    updated_at: datetime


class LibraryPage(BaseModel):
    items: list[LibraryAnswerOut]
    total: int


def _out(e: LibraryAnswer) -> LibraryAnswerOut:
    return LibraryAnswerOut(
        id=e.id,
        question=e.question,
        answer_format=e.answer_format,
        short_value=e.short_value,
        answer_text=e.answer_text,
        citations=e.citations,
        topic=e.topic,
        classification=Classification(e.classification).name.lower(),
        acl_groups=list(e.acl_groups),
        status=e.status,
        version=e.version,
        source_question_id=e.source_question_id,
        approved_by=e.approved_by,
        approved_at=e.approved_at,
        updated_at=e.updated_at,
    )


def _visible(scope: AccessScope) -> list[Any]:
    conditions: list[Any] = [LibraryAnswer.classification <= scope.max_classification]
    if scope.groups is not None:
        conditions.append(LibraryAnswer.acl_groups.overlap(sorted(scope.groups)))
    return conditions


@router.get("/answers", response_model=LibraryPage)
async def list_library_answers(
    ctx: ContextDep,
    session: SessionDep,
    q: Annotated[str | None, Query(max_length=200)] = None,
    status: Literal["active", "stale", "archived"] | None = None,
    topic: Annotated[str | None, Query(max_length=100)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> LibraryPage:
    conditions = _visible(await viewer_scope(session, ctx))
    if status is not None:
        conditions.append(LibraryAnswer.status == status)
    if topic is not None:
        conditions.append(LibraryAnswer.topic == topic)
    if q:
        like = f"%{q.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')}%"
        conditions.append(
            or_(LibraryAnswer.question.ilike(like), LibraryAnswer.answer_text.ilike(like))
        )
    total = (
        await session.execute(select(func.count()).select_from(LibraryAnswer).where(*conditions))
    ).scalar_one()
    rows = (
        await session.execute(
            select(LibraryAnswer)
            .where(*conditions)
            .order_by(LibraryAnswer.updated_at.desc(), LibraryAnswer.id)
            .limit(limit)
            .offset(offset)
        )
    ).scalars()
    return LibraryPage(items=[_out(e) for e in rows], total=total)


async def _visible_entry(
    session: SessionDep, ctx: TenantContext, answer_id: uuid.UUID
) -> LibraryAnswer:
    entry = (
        await session.execute(
            select(LibraryAnswer).where(
                LibraryAnswer.id == answer_id, *_visible(await viewer_scope(session, ctx))
            )
        )
    ).scalar_one_or_none()
    if entry is None:
        raise Problem(404, "Library answer not found")
    return entry


@router.get("/answers/{answer_id}", response_model=LibraryAnswerOut)
async def read_library_answer(
    answer_id: uuid.UUID, ctx: ContextDep, session: SessionDep
) -> LibraryAnswerOut:
    return _out(await _visible_entry(session, ctx, answer_id))


@router.delete("/answers/{answer_id}", response_model=LibraryAnswerOut)
async def archive_library_answer(
    answer_id: uuid.UUID, request: Request, ctx: CuratorDep, session: SessionDep
) -> LibraryAnswerOut:
    """Archive (never hard-delete: answers already exported still point at it)."""
    entry = await _visible_entry(session, ctx, answer_id)
    entry.status = "archived"
    await audit.record(
        session,
        ctx,
        "library_answer.archived",
        target_type="library_answer",
        target_id=str(entry.id),
        ip=request.client.host if request.client else None,
        meta={"version": entry.version},
    )
    await session.commit()
    await session.refresh(entry)
    return _out(entry)
