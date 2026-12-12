"""
`run.answer_question`: claim a queued question, run the answer graph, persist the result.

Transactions are short and the graph runs between them, holding no locks:
1. claim: lock the question; skip unless its run is running and it is `queued` (or `drafting`:
   this job's own earlier attempt crashed); a cancelled run, a job retried after success, or a
   stale job from an earlier run all end here harmlessly. Mark it `drafting`.
   Skills are selected here (their bodies become drafting guidance and the first skill's topic
   becomes the question's topic), and the answer library is consulted: an approved, still
   current answer the run's scope may read is reused as is, and the graph does not run.
2. graph: retrieve, verify live (read-only checks through the MCP gateway, limited to the
   connectors snapshotted when the run started), draft, judge and score (model calls, no writes
   besides the usage ledger and the gateway's call audit).
3. persist: lock the question again; write the next answer version, provenance and, when the
   answer needs a human, a review task routed to the topic's owning group; copy the answer to
   cluster followers; bump the run.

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

from raas_core import review_cards
from raas_core.answering.confidence import Confidence, Signals, score
from raas_core.answering.formats import AnswerFormat
from raas_core.answering.service import locator
from raas_core.db import tenant_session
from raas_core.library import LibraryHit, lookup
from raas_core.llm import teams
from raas_core.llm.budget import LedgerBudget
from raas_core.llm.caller import calling_as
from raas_core.llm.catalog import Policy
from raas_core.llm.client import LLMClient
from raas_core.models import (
    Answer,
    Group,
    Question,
    Questionnaire,
    ReviewTask,
    Run,
    Tenant,
    TopicOwner,
)
from raas_core.questionnaires.events import emit
from raas_core.questionnaires.runs import (
    GRAPH_VERSION,
    count_finished,
    halt_run,
    tenant_settings,
)
from raas_core.retrieval.service import AccessScope, RetrievalService
from raas_core.skills import select_skills
from raas_worker.agent.graph import (
    AnswerState,
    Deps,
    QuestionContext,
    Verify,
    retrieval_summary,
    run_graph,
    tenant_search,
)
from raas_worker.agent.verify import Verifier, VerifyRequest, VerifyResult, verifier

log = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class Claim:
    ctx: QuestionContext
    run: Run
    threshold: float
    library: LibraryHit | None = None
    skills: tuple[str, ...] = ()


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
        skills = select_skills(q.text, q.section, questionnaire.template)
        if q.topic is None:
            q.topic = next((s.topic for s in skills if s.topic), None)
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
        scope = AccessScope.for_disclosure(
            tenant_id,
            disclosure_level=questionnaire.disclosure_level,
            disclosable_groups=settings["disclosable_groups"],
        )
        ctx = QuestionContext(
            tenant_id=tenant_id,
            question=q.text,
            section=q.section,
            answer_format=AnswerFormat.model_validate(q.answer_format),
            scope=scope,
            guidance=tuple(s.guidance() for s in skills),
        )
        hit = None
        if settings.get("library_reuse", True):
            hit = await lookup(session, scope, q.text, q.answer_format)
        session.expunge(run)
        return Claim(
            ctx,
            run,
            float(settings["confidence_threshold"]),
            library=hit,
            skills=tuple(s.name for s in skills),
        )


def _answer_fields(state: AnswerState, skills: tuple[str, ...] = ()) -> dict[str, Any]:
    drafted = state["drafted"]
    checked: VerifyResult = state.get("live") or VerifyResult()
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
        "evidence": [
            {"ref": f"E{i}", **e.model_dump(mode="json")}
            for i, e in enumerate(checked.evidence, start=1)
        ],
        "assumptions": list(out.assumptions),
        "flags": list(state["flags"]),
        "insufficient_evidence": out.insufficient_evidence,
        "confidence": Decimal(str(confidence.value)),
        "breakdown": {**confidence.breakdown, "value": confidence.value},
        "provenance": {
            "graph_version": GRAPH_VERSION,
            "skills": list(skills),
            "live": checked.provenance(),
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


def library_confidence(threshold: float) -> Confidence:
    """A reused answer was approved by a human against sources that are still current."""
    return score(
        Signals(citation_validity=1.0, support=1.0, abstained=False, retrieval=1.0), threshold
    )


def _library_fields(hit: LibraryHit, confidence: Confidence) -> dict[str, Any]:
    return {
        "source": "library",
        "short_value": hit.short_value,
        "answer_text": hit.answer_text,
        "citations": hit.citations,
        "assumptions": [],
        "flags": [],
        "insufficient_evidence": False,
        "confidence": Decimal(str(confidence.value)),
        "breakdown": {**confidence.breakdown, "value": confidence.value},
        "provenance": {
            "graph_version": GRAPH_VERSION,
            "library_id": str(hit.id),
            "library_version": hit.version,
            "approved_at": hit.approved_at.isoformat(),
            "review_reasons": confidence.reasons,
            "calls": [],
            "cost_usd": "0",
        },
    }


async def _review_group(session: Any, topic: str | None) -> str | None:
    if topic is None:
        return None
    name: str | None = (
        await session.execute(
            select(Group.name)
            .join(TopicOwner, TopicOwner.group_id == Group.id)
            .where(TopicOwner.topic == topic)
        )
    ).scalar_one_or_none()
    return name


async def persist(
    tenant_id: uuid.UUID,
    run_id: uuid.UUID,
    question_id: uuid.UUID,
    confidence: Confidence,
    fields: dict[str, Any],
) -> str:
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
        review_tasks: list[ReviewTask] = []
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
                task = ReviewTask(
                    tenant_id=tenant_id,
                    question_id=q.id,
                    answer_version=q.answer_version,
                    reason=confidence.reasons,
                    group_name=await _review_group(session, q.topic or leader.topic),
                )
                session.add(task)
                review_tasks.append(task)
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
                    "source": fields["source"],
                },
                run_id=run_id,
            )
        if review_tasks:
            await session.flush()
            await review_cards.schedule(session, tenant_id, [t.id for t in review_tasks])
        await count_finished(session, run_id, completed=len(group))
    return status


async def halt(tenant_id: uuid.UUID, run_id: uuid.UUID, error: str) -> int:
    """Stop the whole run (its budget is spent): queued questions go back to pending."""
    async with tenant_session(tenant_id) as session, session.begin():
        return await halt_run(session, run_id, error)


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


def _verify(
    live: Verifier, tenant_id: uuid.UUID, run: Run, question_id: uuid.UUID
) -> Verify | None:
    if not run.connectors:
        return None
    connectors = frozenset(run.connectors)

    async def verify(ctx: QuestionContext) -> VerifyResult:
        return await live.verify(
            VerifyRequest(tenant_id, run.id, question_id, ctx.question, connectors)
        )

    return verify


async def answer_question(
    llm: LLMClient,
    retrieval: RetrievalService,
    tenant_id: uuid.UUID,
    run_id: uuid.UUID,
    question_id: uuid.UUID,
    live: Verifier | None = None,
) -> str:
    claimed = await claim(tenant_id, run_id, question_id)
    if isinstance(claimed, str):
        log.info("question=%s run=%s skipped: %s", question_id, run_id, claimed)
        return claimed
    run = claimed.run
    if claimed.library is not None:
        confidence = library_confidence(claimed.threshold)
        status = await persist(
            tenant_id, run_id, question_id, confidence, _library_fields(claimed.library, confidence)
        )
        log.info("question=%s run=%s status=%s reused library", question_id, run_id, status)
        return status
    deps = Deps(
        llm=llm,
        search=tenant_search(retrieval),
        budget=LedgerBudget(tenant_id, run.budget_usd, run_id=run.id),
        policy=Policy(run.policy),
        threshold=claimed.threshold,
        verify=_verify(live or verifier(), tenant_id, run, question_id),
    )
    async with tenant_session(tenant_id) as session:
        caller = await teams.load_caller(session, tenant_id, run_id=run_id, question_id=question_id)
    with calling_as(caller):
        state = await run_graph(deps, claimed.ctx)
    fields = _answer_fields(state, claimed.skills)
    status = await persist(tenant_id, run_id, question_id, state["confidence"], fields)
    log.info(
        "question=%s run=%s status=%s confidence=%s drafts=%s",
        question_id,
        run_id,
        status,
        state["confidence"].value,
        state["drafts"],
    )
    return status
