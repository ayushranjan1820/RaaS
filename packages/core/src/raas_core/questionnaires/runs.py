"""
Run orchestration: estimate, start (cluster, reserve, fan out), count completions, cancel.

A run is one drafting pass over some of a questionnaire's questions. Starting one happens in the
caller's transaction: the run row, the budget reservation, the question status changes and every
`run.answer_question` job commit together or not at all.

Duplicate questions (same normalised text and answer format) form a cluster: only the leader is
drafted and its answer is copied to the others, which still count towards the run's progress.

Completion is a counter, not a chord: each finished question atomically bumps `runs.completed`
or `runs.failed`; the update that reaches `total` closes the run, releases the unspent part of
the reservation and moves the questionnaire to `in_review`.
"""

from __future__ import annotations

import math
import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import ROUND_UP, Decimal
from typing import Any, Literal

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from raas_core.answering.formats import AnswerFormat
from raas_core.connectors import CATALOG
from raas_core.jobs import Queue, enqueue
from raas_core.llm.budget import release, reserve
from raas_core.llm.catalog import Alias, Policy, cost_usd, price_of, routes_for
from raas_core.models import (
    DEFAULT_TENANT_SETTINGS,
    Connector,
    Question,
    Questionnaire,
    Run,
    UsageLedger,
)
from raas_core.questionnaires.events import emit
from raas_core.settings import Settings, get_settings

GRAPH_VERSION = "answer-v3"
GATEWAY_CONNECTORS = tuple(k for k, spec in CATALOG.items() if spec.gateway)
ANSWER_TASK = "run.answer_question"
Scope = Literal["unanswered", "all"]

# Questionnaire statuses from which a run may start.
STARTABLE = frozenset({"ready", "in_review", "completed"})
# Question statuses each scope (re)drafts. Approved answers are never overwritten by a run.
SCOPES: dict[Scope, frozenset[str]] = {
    "unanswered": frozenset({"pending", "failed"}),
    "all": frozenset({"pending", "failed", "ready", "needs_review", "rejected"}),
}

# Per-question token assumptions for the estimate: drafter prompt = stable system prefix + eight
# passages + question; output includes adaptive thinking. One redraft in four is budgeted.
DRAFT_TOKENS_IN = 7_000
DRAFT_TOKENS_OUT = 1_800
JUDGE_TOKENS_IN = 5_000
JUDGE_TOKENS_OUT = 600
REDRAFT_FACTOR = Decimal("1.25")
BUDGET_HEADROOM = Decimal("1.5")
MIN_BUDGET = Decimal("0.50")
CENT = Decimal("0.01")


class RunError(Exception):
    """The run cannot start (wrong status, nothing to draft, budget out of range)."""


def tenant_settings(raw: dict[str, Any] | None) -> dict[str, Any]:
    return {**DEFAULT_TENANT_SETTINGS, **(raw or {})}


def resolve_policy(raw: dict[str, Any] | None) -> Policy:
    value = tenant_settings(raw).get("model_policy")
    return Policy(value) if value in {p.value for p in Policy} else Policy.STANDARD


_SPACE = re.compile(r"\s+")
_TRAILING = re.compile(r"[\s?.!:;]+$")


def normalize(text: str) -> str:
    return _TRAILING.sub("", _SPACE.sub(" ", text).strip().casefold())


def cluster_key(text: str, answer_format: dict[str, Any]) -> str:
    fmt = AnswerFormat.model_validate(answer_format)
    return f"{fmt.type}|{'|'.join(v.casefold() for v in fmt.allowed_values)}|{normalize(text)}"


def leaders(questions: Sequence[Question]) -> dict[uuid.UUID, uuid.UUID]:
    """question id -> its cluster leader's id (the lowest ordinal with the same key)."""
    first: dict[str, Question] = {}
    out: dict[uuid.UUID, uuid.UUID] = {}
    for q in sorted(questions, key=lambda q: q.ordinal):
        leader = first.setdefault(cluster_key(q.text, q.answer_format), q)
        out[q.id] = leader.id
    return out


def per_question_usd(policy: Policy, settings: Settings | None = None) -> Decimal:
    settings = settings or get_settings()
    if settings.llm_backend == "offline":
        return Decimal(0)
    overrides = settings.llm_price_overrides
    draft = routes_for(Alias.DRAFTER, policy)[0]
    judge = routes_for(Alias.JUDGE, policy)[0]
    total = cost_usd(
        price_of(draft.model, overrides),
        input_tokens=DRAFT_TOKENS_IN,
        output_tokens=DRAFT_TOKENS_OUT,
    ) + cost_usd(
        price_of(judge.model, overrides),
        input_tokens=JUDGE_TOKENS_IN,
        output_tokens=JUDGE_TOKENS_OUT,
    )
    return total * REDRAFT_FACTOR


@dataclass(frozen=True, slots=True)
class Estimate:
    questions: int
    unique: int
    per_question_usd: Decimal
    estimate_usd: Decimal
    suggested_budget_usd: Decimal
    minutes: int


def _round(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_UP)


def estimate(
    questions: Sequence[Question], policy: Policy, settings: Settings | None = None
) -> Estimate:
    settings = settings or get_settings()
    unique = len(set(leaders(questions).values()))
    each = per_question_usd(policy, settings)
    total = each * unique
    budget = max(MIN_BUDGET, _round(total * BUDGET_HEADROOM)) if unique else Decimal(0)
    # Wall-clock guess: ~40 s per drafted question at the worker's concurrency.
    concurrency = max(1, settings.run_concurrency)
    minutes = math.ceil(unique / concurrency * 40 / 60) if unique else 0
    return Estimate(len(questions), unique, each, _round(total), budget, minutes)


async def selectable(
    session: AsyncSession,
    questionnaire_id: uuid.UUID,
    scope: Scope,
    question_ids: Sequence[uuid.UUID] | None = None,
    *,
    lock: bool = False,
) -> list[Question]:
    query = select(Question).where(
        Question.questionnaire_id == questionnaire_id, Question.status.in_(SCOPES[scope])
    )
    if question_ids is not None:
        query = query.where(Question.id.in_(list(question_ids)))
    if lock:
        query = query.with_for_update()
    return list((await session.execute(query.order_by(Question.ordinal))).scalars())


async def start_run(
    session: AsyncSession,
    questionnaire: Questionnaire,
    *,
    tenant_settings_raw: dict[str, Any] | None,
    created_by: uuid.UUID | None,
    scope: Scope = "unanswered",
    question_ids: Sequence[uuid.UUID] | None = None,
    budget_usd: Decimal | None = None,
    settings: Settings | None = None,
) -> Run:
    """Create the run and enqueue its jobs in the caller's transaction (questionnaire locked)."""
    settings = settings or get_settings()
    if questionnaire.status not in STARTABLE:
        raise RunError(f"A run cannot start while the questionnaire is {questionnaire.status}")
    questions = await selectable(session, questionnaire.id, scope, question_ids, lock=True)
    if not questions:
        raise RunError("There are no questions to draft in this scope")
    policy = resolve_policy(tenant_settings_raw)
    est = estimate(questions, policy, settings)
    budget = est.suggested_budget_usd if budget_usd is None else budget_usd
    if budget < est.estimate_usd:
        raise RunError(f"The budget is below the estimate of {est.estimate_usd} USD")
    if budget > Decimal(str(settings.max_run_budget_usd)):
        raise RunError(f"The budget is above the {settings.max_run_budget_usd} USD limit")

    connectors: list[str] = []
    if (tenant_settings_raw or {}).get("live_verification", True):
        connectors = sorted(
            (
                await session.execute(
                    select(Connector.type).where(
                        Connector.enabled.is_(True), Connector.type.in_(GATEWAY_CONNECTORS)
                    )
                )
            ).scalars()
        )
    run = Run(
        id=uuid.uuid4(),
        tenant_id=questionnaire.tenant_id,
        questionnaire_id=questionnaire.id,
        status="running",
        total=len(questions),
        budget_usd=budget,
        estimate_usd=est.estimate_usd,
        policy=policy.value,
        graph_version=GRAPH_VERSION,
        connectors=connectors,
        created_by=created_by,
    )
    session.add(run)
    await session.flush()
    await reserve(session, questionnaire.tenant_id, run.id, budget)

    lead = leaders(questions)
    for q in questions:
        q.status = "queued"
        q.cluster_id = lead[q.id]
        q.error = None
    questionnaire.status = "running"
    for q in questions:
        if lead[q.id] != q.id:
            continue
        await enqueue(
            session,
            ANSWER_TASK,
            queue=Queue.AGENT,
            tenant_id=questionnaire.tenant_id,
            args={"run_id": str(run.id), "question_id": str(q.id)},
            queueing_lock=f"answer:{run.id}:{q.id}",
        )
    emit(
        session,
        questionnaire.tenant_id,
        questionnaire.id,
        "run_started",
        {"total": run.total, "unique": est.unique, "budget_usd": str(budget)},
        run_id=run.id,
    )
    return run


async def spent(session: AsyncSession, run_id: uuid.UUID) -> Decimal:
    value = (
        await session.execute(
            select(func.coalesce(func.sum(UsageLedger.cost_usd), 0)).where(
                UsageLedger.run_id == run_id, UsageLedger.kind == "actual"
            )
        )
    ).scalar_one()
    return Decimal(value)


async def _close(session: AsyncSession, run: Run, status: str, questionnaire_status: str) -> None:
    run.status = status
    run.finished_at = datetime.now(UTC)
    unspent = run.budget_usd - await spent(session, run.id)
    if unspent > 0:
        await release(session, run.tenant_id, run.id, unspent)
    q = (
        await session.execute(
            select(Questionnaire).where(Questionnaire.id == run.questionnaire_id).with_for_update()
        )
    ).scalar_one()
    if q.status == "running":
        q.status = questionnaire_status
    emit(
        session,
        run.tenant_id,
        run.questionnaire_id,
        "run_finished",
        {
            "status": status,
            "completed": run.completed,
            "failed": run.failed,
            "total": run.total,
            "error": run.error,
        },
        run_id=run.id,
    )


async def count_finished(
    session: AsyncSession, run_id: uuid.UUID, *, completed: int = 0, failed: int = 0
) -> Run | None:
    """Bump the run's counters (caller's transaction); close it when every question is done."""
    row = (
        await session.execute(
            update(Run)
            .where(Run.id == run_id, Run.status == "running")
            .values(completed=Run.completed + completed, failed=Run.failed + failed)
            .returning(Run.id)
        )
    ).first()
    if row is None:
        return None  # cancelled or already closed: answers are kept, counters are not
    run = (
        await session.execute(
            select(Run).where(Run.id == run_id).execution_options(populate_existing=True)
        )
    ).scalar_one()
    if run.completed + run.failed >= run.total:
        await _close(session, run, "completed", "in_review")
    return run


async def _requeue_and_close(session: AsyncSession, run: Run, status: str) -> int:
    queued = list(
        (
            await session.execute(
                select(Question)
                .where(
                    Question.questionnaire_id == run.questionnaire_id, Question.status == "queued"
                )
                .with_for_update()
            )
        ).scalars()
    )
    for q in queued:
        q.status = "pending"
    answered = (
        await session.execute(
            select(func.count())
            .select_from(Question)
            .where(Question.questionnaire_id == run.questionnaire_id, Question.answer_version > 0)
        )
    ).scalar_one()
    await _close(session, run, status, "in_review" if answered else "ready")
    return len(queued)


async def cancel_run(session: AsyncSession, run: Run) -> int:
    """Stop a running run (caller's transaction). Queued questions go back to pending."""
    if run.status != "running":
        raise RunError(f"The run is already {run.status}")
    return await _requeue_and_close(session, run, "cancelled")


async def halt_run(session: AsyncSession, run_id: uuid.UUID, error: str) -> int:
    """Stop a run that cannot go on (its budget is spent). Idempotent; caller's transaction.

    Questions still queued go back to pending, so their jobs skip; answers already drafted
    are kept. Returns how many questions were requeued (0 if the run was not running).
    """
    run = (
        await session.execute(select(Run).where(Run.id == run_id).with_for_update())
    ).scalar_one_or_none()
    if run is None or run.status != "running":
        return 0
    run.error = error[:500]
    return await _requeue_and_close(session, run, "failed")
