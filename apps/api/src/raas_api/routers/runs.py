"""
Drafting runs over a questionnaire: estimate, start, inspect, cancel; and answer versions.

Starting a run commits the run row, its budget reservation, the question status changes and
every `run.answer_question` job in one transaction (`raas_core.questionnaires.runs`).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy import select

from raas_api.deps import ContextDep, SessionDep, require_roles
from raas_api.problems import Problem
from raas_api.routers.questionnaires import get_questionnaire
from raas_core import audit
from raas_core.models import Answer, Question, Run, Tenant
from raas_core.questionnaires import runs
from raas_core.settings import get_settings
from raas_core.tenancy import Role, TenantContext

router = APIRouter(prefix="/api/v1", tags=["runs"])

EditorDep = Annotated[
    TenantContext, Depends(require_roles(Role.ADMIN, Role.KNOWLEDGE_MANAGER, Role.EDITOR))
]


class EstimateOut(BaseModel):
    scope: runs.Scope
    questions: int
    unique: int
    per_question_usd: Decimal
    estimate_usd: Decimal
    suggested_budget_usd: Decimal
    max_budget_usd: Decimal
    minutes: int
    policy: str


class RunIn(BaseModel):
    scope: runs.Scope = "unanswered"
    question_ids: list[uuid.UUID] | None = Field(default=None, max_length=5000)
    budget_usd: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=2)


class RunOut(BaseModel):
    id: uuid.UUID
    questionnaire_id: uuid.UUID
    status: str
    total: int
    completed: int
    failed: int
    budget_usd: Decimal
    estimate_usd: Decimal
    spent_usd: Decimal
    policy: str
    graph_version: str
    error: str | None
    created_by: uuid.UUID | None
    created_at: datetime
    finished_at: datetime | None


class AnswerOut(BaseModel):
    id: uuid.UUID
    version: int
    source: str
    short_value: str | None
    answer_text: str
    citations: list[dict[str, Any]]
    evidence: list[dict[str, Any]]
    assumptions: list[str]
    flags: list[str]
    insufficient_evidence: bool
    confidence: float | None
    breakdown: dict[str, Any]
    provenance: dict[str, Any]
    run_id: uuid.UUID | None
    created_by: uuid.UUID | None
    created_at: datetime


async def _run_out(session: SessionDep, run: Run) -> RunOut:
    return RunOut(
        id=run.id,
        questionnaire_id=run.questionnaire_id,
        status=run.status,
        total=run.total,
        completed=run.completed,
        failed=run.failed,
        budget_usd=run.budget_usd,
        estimate_usd=run.estimate_usd,
        spent_usd=(await runs.spent(session, run.id)).quantize(Decimal("0.000001")),
        policy=run.policy,
        graph_version=run.graph_version,
        error=run.error,
        created_by=run.created_by,
        created_at=run.created_at,
        finished_at=run.finished_at,
    )


async def _tenant_settings(session: SessionDep, ctx: TenantContext) -> dict[str, Any]:
    tenant = await session.get(Tenant, ctx.tenant_id)
    return tenant.settings if tenant else {}


@router.get("/questionnaires/{questionnaire_id}/estimate", response_model=EstimateOut)
async def estimate_run(
    questionnaire_id: uuid.UUID,
    ctx: ContextDep,
    session: SessionDep,
    scope: runs.Scope = "unanswered",
) -> EstimateOut:
    await get_questionnaire(session, questionnaire_id)
    questions = await runs.selectable(session, questionnaire_id, scope)
    policy = runs.resolve_policy(await _tenant_settings(session, ctx))
    est = runs.estimate(questions, policy)
    return EstimateOut(
        scope=scope,
        questions=est.questions,
        unique=est.unique,
        per_question_usd=est.per_question_usd.quantize(Decimal("0.000001")),
        estimate_usd=est.estimate_usd,
        suggested_budget_usd=est.suggested_budget_usd,
        max_budget_usd=Decimal(str(get_settings().max_run_budget_usd)),
        minutes=est.minutes,
        policy=policy.value,
    )


@router.post("/questionnaires/{questionnaire_id}/runs", response_model=RunOut, status_code=201)
async def start_run(
    questionnaire_id: uuid.UUID,
    body: RunIn,
    request: Request,
    session: SessionDep,
    ctx: EditorDep,
) -> RunOut:
    q = await get_questionnaire(session, questionnaire_id, lock=True)
    try:
        run = await runs.start_run(
            session,
            q,
            tenant_settings_raw=await _tenant_settings(session, ctx),
            created_by=ctx.user_id,
            scope=body.scope,
            question_ids=body.question_ids,
            budget_usd=body.budget_usd,
        )
    except runs.RunError as exc:
        raise Problem(409, str(exc), title="Run not started") from exc
    await audit.record(
        session,
        ctx,
        "run.started",
        target_type="questionnaire",
        target_id=str(q.id),
        ip=request.client.host if request.client else None,
        meta={"run_id": str(run.id), "total": run.total, "budget_usd": str(run.budget_usd)},
    )
    await session.commit()
    await session.refresh(run)
    return await _run_out(session, run)


@router.get("/questionnaires/{questionnaire_id}/runs", response_model=list[RunOut])
async def list_runs(
    questionnaire_id: uuid.UUID, ctx: ContextDep, session: SessionDep
) -> list[RunOut]:
    await get_questionnaire(session, questionnaire_id)
    rows = (
        await session.execute(
            select(Run)
            .where(Run.questionnaire_id == questionnaire_id)
            .order_by(Run.created_at.desc())
            .limit(50)
        )
    ).scalars()
    return [await _run_out(session, r) for r in rows]


async def _get_run(session: SessionDep, run_id: uuid.UUID, *, lock: bool = False) -> Run:
    query = select(Run).where(Run.id == run_id)
    if lock:
        query = query.with_for_update()
    run = (await session.execute(query)).scalar_one_or_none()
    if run is None:
        raise Problem(404, "Run not found")
    return run


@router.get("/runs/{run_id}", response_model=RunOut)
async def read_run(run_id: uuid.UUID, ctx: ContextDep, session: SessionDep) -> RunOut:
    return await _run_out(session, await _get_run(session, run_id))


@router.post("/runs/{run_id}/cancel", response_model=RunOut)
async def cancel_run(
    run_id: uuid.UUID, request: Request, session: SessionDep, ctx: EditorDep
) -> RunOut:
    run = await _get_run(session, run_id, lock=True)
    try:
        requeued = await runs.cancel_run(session, run)
    except runs.RunError as exc:
        raise Problem(409, str(exc), title="Conflict") from exc
    await audit.record(
        session,
        ctx,
        "run.cancelled",
        target_type="questionnaire",
        target_id=str(run.questionnaire_id),
        ip=request.client.host if request.client else None,
        meta={"run_id": str(run.id), "returned_to_pending": requeued},
    )
    await session.commit()
    await session.refresh(run)
    return await _run_out(session, run)


@router.get("/questions/{question_id}/answers", response_model=list[AnswerOut])
async def list_answers(
    question_id: uuid.UUID, ctx: ContextDep, session: SessionDep
) -> list[AnswerOut]:
    if await session.get(Question, question_id) is None:
        raise Problem(404, "Question not found")
    rows = (
        await session.execute(
            select(Answer).where(Answer.question_id == question_id).order_by(Answer.version.desc())
        )
    ).scalars()
    return [
        AnswerOut(
            id=a.id,
            version=a.version,
            source=a.source,
            short_value=a.short_value,
            answer_text=a.answer_text,
            citations=a.citations,
            evidence=a.evidence,
            assumptions=a.assumptions,
            flags=a.flags,
            insufficient_evidence=a.insufficient_evidence,
            confidence=float(a.confidence) if a.confidence is not None else None,
            breakdown=a.breakdown,
            provenance=a.provenance,
            run_id=a.run_id,
            created_by=a.created_by,
            created_at=a.created_at,
        )
        for a in rows
    ]
