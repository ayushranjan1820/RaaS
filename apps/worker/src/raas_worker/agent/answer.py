"""
`run.answer_question`: claim a queued question, run the answer graph, persist the result.

Transactions are short and the graph runs between them, holding no locks:
1. claim: lock the question; skip unless its run is running and it is `queued` (or `drafting`:
   this job's own earlier attempt crashed); a cancelled run, a job retried after success, or a
   stale job from an earlier run all end here harmlessly. Mark it `drafting`.
2. graph: retrieve, draft, judge and score (model calls, no writes besides the usage ledger).
3. persist: lock the question again; write the next answer version, provenance and, when the
   answer needs a human, a review task; copy the answer to cluster followers; bump the run.

Failures are classified: deterministic ones (budget cap, model refusal, unusable output after
every route) fail the question now; transient ones (retrieval or providers unavailable) raise so
Procrastinate retries the job, and the last attempt fails the question.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from sqlalchemy import select

from raas_core.answering.formats import AnswerFormat
from raas_core.answering.service import locator
from raas_core.db import tenant_session
from raas_core.llm.budget import LedgerBudget
from raas_core.llm.catalog import Policy
from raas_core.llm.client import LLMClient
from raas_core.models import Answer, Question, Questionnaire, ReviewTask, Run, Tenant
from raas_core.questionnaires.events import emit
from raas_core.questionnaires.runs import count_finished, tenant_settings
from raas_core.retrieval.service import AccessScope, RetrievalService
from raas_worker.agent.graph import (
    AnswerState,
    Deps,
    QuestionContext,
    retrieval_summary,
    run_graph,
    tenant_search,
)

log = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class Claim:
    ctx: QuestionContext
    run: Run
    threshold: float


async def claim(tenant_id: uuid.UUID, run_id: uuid.UUID, question_id: uuid.UUID) -> Claim | str:
    async with tenant_session(tenant_id) as session, session.begin():
        q = (
            await session.execute(
                select(Question).where(Question.id == question_id).with_for_update()
            )
        ).scalar_one_or_none()
        run = await session.get(Run, run_id)
        if q is None or run is None:
            return "missing"
        if run.status != "running":
            return "run_closed"
        # `drafting` here means this same job is being retried (crash, stall or a transient
        # error): there is only ever one job per (run, question), so it is safe to resume.
        if q.status not in ("queued", "drafting"):
            return "not_queued"
        questionnaire = await session.get(Questionnaire, q.questionnaire_id)
        tenant = await session.get(Tenant, tenant_id)
        assert questionnaire is not None
        assert tenant is not None
        settings = tenant_settings(tenant.settings)
        q.status = "drafting"
        q.attempts += 1
        emit(
            session,
            tenant_id,
            q.questionnaire_id,
            "question_started",
            {"question_id": str(q.id), "ref": q.ref},
            run_id=run_id,
        )
        ctx = QuestionContext(
            tenant_id=tenant_id,
            question=q.text,
            section=q.section,
            answer_format=AnswerFormat.model_validate(q.answer_format),
            scope=AccessScope.for_disclosure(
                tenant_id,
                disclosure_level=questionnaire.disclosure_level,
                disclosable_groups=settings["disclosable_groups"],
            ),
        )
        session.expunge(run)
        return Claim(ctx, run, float(settings["confidence_threshold"]))


def _answer_fields(state: AnswerState) -> dict[str, Any]:
    drafted = state["drafted"]
    out = drafted.output
    confidence = state["confidence"]
    verdict = state["judged"].output
    results = state["llm_results"]
    return {
        "source": "draft",
        "short_value": out.short_value,
        "answer_text": out.answer,
        "citations": [
            {
                "ref": c.ref,
                "chunk_id": str(c.chunk.chunk_id) if c.chunk else None,
                "document_id": str(c.chunk.document_id) if c.chunk else None,
                "document_title": c.chunk.document_title if c.chunk else None,
                "doc_version": c.chunk.doc_version if c.chunk else None,
                "locator": locator(c.chunk) if c.chunk else None,
                "quote": c.quote,
                "valid": c.valid,
                "reason": c.check.reason,
                "span": list(c.check.span) if c.check.span else None,
            }
            for c in drafted.citations
        ],
        "assumptions": list(out.assumptions),
        "flags": list(state["flags"]),
        "insufficient_evidence": out.insufficient_evidence,
        "confidence": Decimal(str(confidence.value)),
        "breakdown": {**confidence.breakdown, "value": confidence.value},
        "provenance": {
            "graph_version": "answer-v1",
            "drafts": state["drafts"],
            "queries": state["queries"],
            "reranked": state["reranked"],
            "retrieval": retrieval_summary(state["chunks"]),
            "judge": verdict.model_dump(mode="json"),
            "review_reasons": confidence.reasons,
            "calls": [
                {
                    # The graph alternates draft and judge calls.
                    "task": "draft_answer" if i % 2 == 0 else "judge_groundedness",
                    "provider": r.route.provider,
                    "model": r.served_model,
                    "fell_back": r.fell_back,
                    "attempts": [
                        {"provider": a.provider, "model": a.model, "outcome": a.outcome}
                        for a in r.attempts
                    ],
                    "cost_usd": str(r.cost_usd),
                }
                for i, r in enumerate(results)
            ],
            "cost_usd": str(sum((r.cost_usd for r in results), Decimal(0))),
        },
    }


async def persist(
    tenant_id: uuid.UUID, run_id: uuid.UUID, question_id: uuid.UUID, state: AnswerState
) -> str:
    confidence = state["confidence"]
    fields = _answer_fields(state)
    status = "needs_review" if confidence.needs_review else "ready"
    async with tenant_session(tenant_id) as session, session.begin():
        leader = (
            await session.execute(
                select(Question).where(Question.id == question_id).with_for_update()
            )
        ).scalar_one_or_none()
        if leader is None or leader.status != "drafting":
            return "superseded"
        group = [leader]
        if leader.cluster_id is not None:
            group += list(
                (
                    await session.execute(
                        select(Question)
                        .where(
                            Question.questionnaire_id == leader.questionnaire_id,
                            Question.cluster_id == leader.cluster_id,
                            Question.id != leader.id,
                            Question.status == "queued",
                        )
                        .with_for_update()
                    )
                ).scalars()
            )
        for q in group:
            q.answer_version += 1
            q.status = status
            q.confidence = confidence.value
            q.error = None
            follower = q is not leader
            provenance = (
                {**fields["provenance"], "copied_from": str(leader.id)}
                if follower
                else fields["provenance"]
            )
            session.add(
                Answer(
                    tenant_id=tenant_id,
                    question_id=q.id,
                    version=q.answer_version,
                    run_id=run_id,
                    **{**fields, "provenance": provenance},
                )
            )
            if confidence.needs_review:
                session.add(
                    ReviewTask(
                        tenant_id=tenant_id,
                        question_id=q.id,
                        answer_version=q.answer_version,
                        reason=confidence.reasons,
                    )
                )
            emit(
                session,
                tenant_id,
                q.questionnaire_id,
                "question_answered",
                {
                    "question_id": str(q.id),
                    "ref": q.ref,
                    "status": status,
                    "confidence": confidence.value,
                    "version": q.answer_version,
                },
                run_id=run_id,
            )
        await count_finished(session, run_id, completed=len(group))
    return status


async def fail(tenant_id: uuid.UUID, run_id: uuid.UUID, question_id: uuid.UUID, error: str) -> None:
    async with tenant_session(tenant_id) as session, session.begin():
        leader = (
            await session.execute(
                select(Question).where(Question.id == question_id).with_for_update()
            )
        ).scalar_one_or_none()
        if leader is None or leader.status not in ("queued", "drafting"):
            return
        group = [leader]
        if leader.cluster_id is not None:
            group += list(
                (
                    await session.execute(
                        select(Question)
                        .where(
                            Question.questionnaire_id == leader.questionnaire_id,
                            Question.cluster_id == leader.cluster_id,
                            Question.id != leader.id,
                            Question.status == "queued",
                        )
                        .with_for_update()
                    )
                ).scalars()
            )
        for q in group:
            q.status = "failed"
            q.error = error[:500]
            emit(
                session,
                tenant_id,
                q.questionnaire_id,
                "question_failed",
                {"question_id": str(q.id), "ref": q.ref, "error": q.error},
                run_id=run_id,
            )
        await count_finished(session, run_id, failed=len(group))


async def answer_question(
    llm: LLMClient,
    retrieval: RetrievalService,
    tenant_id: uuid.UUID,
    run_id: uuid.UUID,
    question_id: uuid.UUID,
) -> str:
    claimed = await claim(tenant_id, run_id, question_id)
    if isinstance(claimed, str):
        log.info("question=%s run=%s skipped: %s", question_id, run_id, claimed)
        return claimed
    run = claimed.run
    deps = Deps(
        llm=llm,
        search=tenant_search(retrieval),
        budget=LedgerBudget(tenant_id, run.budget_usd, run_id=run.id),
        policy=Policy(run.policy),
        threshold=claimed.threshold,
    )
    state = await run_graph(deps, claimed.ctx)
    status = await persist(tenant_id, run_id, question_id, state)
    log.info(
        "question=%s run=%s status=%s confidence=%s drafts=%s",
        question_id,
        run_id,
        status,
        state["confidence"].value,
        state["drafts"],
    )
    return status
