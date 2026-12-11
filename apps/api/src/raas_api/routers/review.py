"""
Review: the queue of routed answers, per-question actions (approve, edit, reject, skip), bulk
approval, and the questionnaire's live event stream (SSE).

Actions carry the answer version the reviewer saw; a stale version is a 409 (see
`raas_core.questionnaires.review`). Admins, knowledge managers, editors and reviewers may review.
"""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select

from raas_api.deps import ContextDep, SessionDep, require_roles
from raas_api.problems import Problem
from raas_api.routers.questionnaires import AnswerSummary, get_questionnaire, summary
from raas_core import audit, db
from raas_core.models import Answer, Question, Questionnaire, ReviewTask, RunEvent
from raas_core.questionnaires import review as reviewing
from raas_core.tenancy import Role, TenantContext

router = APIRouter(prefix="/api/v1", tags=["review"])

ReviewerDep = Annotated[
    TenantContext,
    Depends(require_roles(Role.ADMIN, Role.KNOWLEDGE_MANAGER, Role.EDITOR, Role.REVIEWER)),
]

POLL_SECONDS = 1.0
HEARTBEAT_SECONDS = 15.0
STREAM_SECONDS = 300.0
BATCH = 200


class ReviewIn(BaseModel):
    action: reviewing.Action
    expected_version: int = Field(ge=0)
    note: str | None = Field(default=None, max_length=2000)
    short_value: str | None = Field(default=None, max_length=200)
    answer_text: str | None = Field(default=None, max_length=20_000)
    keep_citations: bool = True


class ReviewOut(BaseModel):
    question_id: uuid.UUID
    status: str
    answer_version: int
    questionnaire_status: str


class BulkItem(BaseModel):
    question_id: uuid.UUID
    expected_version: int = Field(ge=1)


class BulkApproveIn(BaseModel):
    items: list[BulkItem] = Field(min_length=1, max_length=1000)


class BulkApproveOut(BaseModel):
    approved: list[uuid.UUID]
    conflicts: list[dict[str, str]]
    questionnaire_status: str


class ReviewTaskOut(BaseModel):
    id: uuid.UUID
    status: str
    reason: list[str]
    group_name: str | None
    assignee_id: uuid.UUID | None
    answer_version: int
    created_at: datetime
    question_id: uuid.UUID
    question_ref: str
    question_text: str
    question_status: str
    answer_format: dict[str, Any]
    section: str | None
    topic: str | None
    questionnaire_id: uuid.UUID
    questionnaire_name: str
    customer: str
    answer: AnswerSummary | None


@router.get("/review-tasks", response_model=list[ReviewTaskOut])
async def list_review_tasks(
    ctx: ContextDep,
    session: SessionDep,
    status: Annotated[str, Query(pattern="^(open|resolved|superseded)$")] = "open",
    questionnaire_id: uuid.UUID | None = None,
    group: str | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
) -> list[ReviewTaskOut]:
    query = (
        select(ReviewTask, Question, Questionnaire, Answer)
        .join(Question, Question.id == ReviewTask.question_id)
        .join(Questionnaire, Questionnaire.id == Question.questionnaire_id)
        .outerjoin(
            Answer,
            (Answer.question_id == ReviewTask.question_id)
            & (Answer.version == ReviewTask.answer_version),
        )
        .where(ReviewTask.status == status)
    )
    if questionnaire_id is not None:
        query = query.where(Question.questionnaire_id == questionnaire_id)
    if group is not None:
        query = query.where(ReviewTask.group_name == group)
    rows = await session.execute(
        query.order_by(Questionnaire.due_date.asc().nulls_last(), Question.ordinal).limit(limit)
    )
    return [
        ReviewTaskOut(
            id=t.id,
            status=t.status,
            reason=list(t.reason),
            group_name=t.group_name,
            assignee_id=t.assignee_id,
            answer_version=t.answer_version,
            created_at=t.created_at,
            question_id=q.id,
            question_ref=q.ref,
            question_text=q.text,
            question_status=q.status,
            answer_format=q.answer_format,
            section=q.section,
            topic=q.topic,
            questionnaire_id=qn.id,
            questionnaire_name=qn.name,
            customer=qn.customer,
            answer=summary(a),
        )
        for t, q, qn, a in rows
    ]


@router.post("/questions/{question_id}/review", response_model=ReviewOut)
async def review_question(
    question_id: uuid.UUID,
    body: ReviewIn,
    request: Request,
    session: SessionDep,
    ctx: ReviewerDep,
) -> ReviewOut:
    edit = (
        reviewing.Edit(body.answer_text or "", body.short_value, body.keep_citations)
        if body.action == "edit"
        else None
    )
    try:
        done = await reviewing.review(
            session,
            question_id,
            body.action,
            expected_version=body.expected_version,
            user_id=ctx.user_id,
            note=body.note,
            edit=edit,
        )
    except reviewing.ReviewError as exc:
        if exc.detail == "Question not found":
            raise Problem(404, exc.detail) from exc
        status = 409 if exc.conflict else 422
        title = "Conflict" if exc.conflict else "Unprocessable Content"
        raise Problem(status, exc.detail, title=title) from exc
    await audit.record(
        session,
        ctx,
        f"answer.{body.action}",
        target_type="question",
        target_id=str(question_id),
        ip=request.client.host if request.client else None,
        meta={"version": done.question.answer_version, "note": body.note},
    )
    qn = await session.get(Questionnaire, done.question.questionnaire_id)
    await session.commit()
    return ReviewOut(
        question_id=question_id,
        status=done.status,
        answer_version=done.question.answer_version,
        questionnaire_status=qn.status if qn else "unknown",
    )


@router.post("/questionnaires/{questionnaire_id}/approve", response_model=BulkApproveOut)
async def bulk_approve(
    questionnaire_id: uuid.UUID,
    body: BulkApproveIn,
    request: Request,
    session: SessionDep,
    ctx: ReviewerDep,
) -> BulkApproveOut:
    """Approve many answers at once; items whose version moved are reported, not applied."""
    await get_questionnaire(session, questionnaire_id)
    approved: list[uuid.UUID] = []
    conflicts: list[dict[str, str]] = []
    for item in body.items:
        try:
            async with session.begin_nested():
                done = await reviewing.review(
                    session,
                    item.question_id,
                    "approve",
                    expected_version=item.expected_version,
                    user_id=ctx.user_id,
                    sync=False,
                )
                if done.question.questionnaire_id != questionnaire_id:
                    raise reviewing.ReviewError("Not in this questionnaire", conflict=True)
        except reviewing.ReviewError as exc:
            conflicts.append({"question_id": str(item.question_id), "detail": exc.detail})
        else:
            approved.append(item.question_id)
    status = await reviewing.sync_questionnaire_status(session, questionnaire_id)
    await audit.record(
        session,
        ctx,
        "answer.bulk_approve",
        target_type="questionnaire",
        target_id=str(questionnaire_id),
        ip=request.client.host if request.client else None,
        meta={"approved": len(approved), "conflicts": len(conflicts)},
    )
    await session.commit()
    return BulkApproveOut(approved=approved, conflicts=conflicts, questionnaire_status=status)


def _sse(event: RunEvent) -> str:
    data = json.dumps(
        {
            "id": event.id,
            "type": event.type,
            "run_id": str(event.run_id) if event.run_id else None,
            "payload": event.payload,
            "at": event.created_at.isoformat(),
        },
        separators=(",", ":"),
    )
    return f"id: {event.id}\nevent: {event.type}\ndata: {data}\n\n"


async def _events_after(
    tenant_id: uuid.UUID, questionnaire_id: uuid.UUID, after: int
) -> list[RunEvent]:
    # A short session per poll: the stream must not hold a connection or transaction open.
    async with db.tenant_session(tenant_id) as session:
        rows = await session.execute(
            select(RunEvent)
            .where(RunEvent.questionnaire_id == questionnaire_id, RunEvent.id > after)
            .order_by(RunEvent.id)
            .limit(BATCH)
        )
        return list(rows.scalars())


@router.get("/questionnaires/{questionnaire_id}/events")
async def questionnaire_events(
    questionnaire_id: uuid.UUID,
    request: Request,
    ctx: ContextDep,
    session: SessionDep,
    after: Annotated[int | None, Query(ge=0)] = None,
    follow: bool = True,
    last_event_id: Annotated[str | None, Header(alias="Last-Event-ID")] = None,
) -> StreamingResponse:
    """Server-sent events from `run_events`, resumable with `Last-Event-ID` (or `?after=`).

    The stream polls Postgres (no Redis needed: events commit with the change they report),
    sends a heartbeat comment every 15 s and ends after 5 minutes with a `retry` hint; the
    browser's EventSource reconnects with `Last-Event-ID`. `follow=false` returns the backlog
    and closes (used by tests and simple clients).
    """
    await get_questionnaire(session, questionnaire_id)
    await session.commit()  # release the request's connection before streaming
    cursor = after if after is not None else 0
    if last_event_id and last_event_id.isdigit():
        cursor = max(cursor, int(last_event_id))
    tenant_id = ctx.tenant_id

    async def stream() -> AsyncIterator[str]:
        nonlocal cursor
        started = last_beat = time.monotonic()
        yield "retry: 3000\n\n"
        while True:
            events = await _events_after(tenant_id, questionnaire_id, cursor)
            for event in events:
                cursor = event.id
                yield _sse(event)
            if len(events) == BATCH:
                continue
            if not follow:
                return
            now = time.monotonic()
            if now - started > STREAM_SECONDS or await request.is_disconnected():
                return
            if now - last_beat >= HEARTBEAT_SECONDS:
                last_beat = now
                yield ": keep-alive\n\n"
            await asyncio.sleep(POLL_SECONDS)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
