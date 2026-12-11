"""
The per-question answer graph (LangGraph): retrieve → verify_live → draft → judge → score, with
at most one redraft when verification fails.

`verify_live` runs read-only checks of the tenant's systems through the MCP gateway (Phase 3).
The evidence is shown to the drafter as data, attached to the answer, and compared with the
short value: an affirmative answer a failing check contradicts goes to a human.

The graph is pure computation over typed state: it reads (retrieval through the tenant's RLS
session) and calls models, but it writes nothing. `answer.py` persists the final state in one
transaction. It runs without a checkpointer: a crashed job simply re-runs the question from the
start (about a minute and a few cents), which is simpler and safer than resuming a half-written
checkpoint across deployments. Human review happens after the graph has finished, on the
persisted answer (P2.4), so no step needs to pause inside the graph.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from raas_core.answering import live
from raas_core.answering.confidence import Confidence, Signals, score
from raas_core.answering.formats import AnswerFormat
from raas_core.answering.judge import JUDGE_TASK, JudgeInput, JudgeOutput, support_ratio
from raas_core.answering.service import DraftedAnswer, draft_answer, to_passages
from raas_core.db import tenant_session
from raas_core.llm.catalog import Policy
from raas_core.llm.client import Budget, LLMClient, LLMResult
from raas_core.retrieval.service import (
    AccessScope,
    RetrievalService,
    RetrievedChunk,
    SearchResult,
)
from raas_worker.agent.verify import VerifyResult

MAX_DRAFTS = 2
RETRIEVE_LIMIT = 8


Search = Callable[["QuestionContext"], Awaitable[SearchResult]]
Verify = Callable[["QuestionContext"], Awaitable[VerifyResult]]


@dataclass(frozen=True, slots=True)
class Deps:
    llm: LLMClient
    search: Search
    budget: Budget
    policy: Policy
    threshold: float
    verify: Verify | None = None


@dataclass(frozen=True, slots=True)
class QuestionContext:
    tenant_id: uuid.UUID
    question: str
    section: str | None
    answer_format: AnswerFormat
    scope: AccessScope
    guidance: tuple[str, ...] = ()


class AnswerState(TypedDict, total=False):
    ctx: QuestionContext
    chunks: list[RetrievedChunk]
    queries: list[str]
    reranked: bool
    live: VerifyResult
    drafts: int
    feedback: list[str]
    drafted: DraftedAnswer
    judged: LLMResult[JudgeOutput]
    flags: list[str]
    confidence: Confidence
    llm_results: list[LLMResult[Any]]


def _verification_feedback(drafted: DraftedAnswer, judged: JudgeOutput) -> list[str]:
    notes: list[str] = []
    bad = [c for c in drafted.citations if not c.valid]
    if bad:
        refs = ", ".join(f"{c.ref} ({c.check.reason})" for c in bad)
        notes.append(
            f"A previous draft cited quotes that do not appear in the passage: {refs}. "
            "Copy quotes character for character from the passage text."
        )
    unsupported = [c.claim for c in judged.claims if c.support == "unsupported"]
    if unsupported:
        listed = "; ".join(u[:200] for u in unsupported[:5])
        notes.append(
            f"A reviewer found these claims unsupported by the passages: {listed}. "
            "Remove them or support them with a citation; abstain if the passages do not "
            "answer the question."
        )
    if not judged.short_value_supported:
        notes.append("A reviewer found the short value unsupported by the passages.")
    return notes


def build_graph(deps: Deps) -> Any:
    async def retrieve(state: AnswerState) -> AnswerState:
        found = await deps.search(state["ctx"])
        return {"chunks": found.chunks, "queries": found.queries, "reranked": found.reranked}

    async def verify_live(state: AnswerState) -> AnswerState:
        if deps.verify is None:
            return {"live": VerifyResult()}
        return {"live": await deps.verify(state["ctx"])}

    async def draft(state: AnswerState) -> AnswerState:
        ctx = state["ctx"]
        note = live.guidance(state["live"].evidence) if "live" in state else None
        drafted = await draft_answer(
            deps.llm,
            question=ctx.question,
            passages=state["chunks"],
            budget=deps.budget,
            answer_format=ctx.answer_format,
            section=ctx.section,
            guidance=[*ctx.guidance, *([note] if note else []), *state.get("feedback", [])],
            policy=deps.policy,
        )
        return {
            "drafted": drafted,
            "drafts": state.get("drafts", 0) + 1,
            "llm_results": [*state.get("llm_results", []), drafted.result],
        }

    async def judge(state: AnswerState) -> AnswerState:
        drafted = state["drafted"]
        out = drafted.output
        inp = JudgeInput(
            question=state["ctx"].question,
            short_value=out.short_value,
            answer=out.answer,
            passages=to_passages(drafted.passages),
            cited=[c.ref for c in drafted.citations],
        )
        judged = await deps.llm.run(JUDGE_TASK, inp, budget=deps.budget, policy=deps.policy)
        return {"judged": judged, "llm_results": [*state["llm_results"], judged]}

    async def score_answer(state: AnswerState) -> AnswerState:
        drafted, verdict = state["drafted"], state["judged"].output
        flags = list(drafted.flags)
        if verdict.contradiction and "contradiction" not in flags:
            flags.append("contradiction")
        if (
            drafted.output.short_value is not None
            and not drafted.abstained
            and not verdict.short_value_supported
        ):
            flags.append("unsupported_short_value")
        checked = live.compare(
            None if drafted.abstained else drafted.output.short_value,
            state["live"].evidence if "live" in state else (),
        )
        if checked.contradiction:
            flags.append("live_contradiction")
        top = state["chunks"][0].rerank_score if state["chunks"] and state["reranked"] else None
        confidence = score(
            Signals(
                citation_validity=drafted.citation_validity,
                support=support_ratio(verdict),
                abstained=drafted.abstained,
                flags=frozenset(flags),
                retrieval=top,
                live=checked.agreement,
            ),
            deps.threshold,
        )
        return {"flags": flags, "confidence": confidence}

    def route(state: AnswerState) -> str:
        drafted, verdict = state["drafted"], state["judged"].output
        if state["drafts"] >= MAX_DRAFTS or drafted.abstained:
            return END
        failed = (
            drafted.citation_validity < 1.0
            or support_ratio(verdict) < 0.5
            or not verdict.short_value_supported
        )
        return "redraft" if failed else END

    async def redraft(state: AnswerState) -> AnswerState:
        return {"feedback": _verification_feedback(state["drafted"], state["judged"].output)}

    graph = StateGraph(AnswerState)
    graph.add_node("retrieve", retrieve)
    graph.add_node("verify_live", verify_live)
    graph.add_node("draft", draft)
    graph.add_node("judge", judge)
    graph.add_node("score", score_answer)
    graph.add_node("redraft", redraft)
    graph.add_edge(START, "retrieve")
    graph.add_edge("retrieve", "verify_live")
    graph.add_edge("verify_live", "draft")
    graph.add_edge("draft", "judge")
    graph.add_edge("judge", "score")
    graph.add_conditional_edges("score", route, {"redraft": "redraft", END: END})
    graph.add_edge("redraft", "draft")
    return graph.compile()


def tenant_search(retrieval: RetrievalService) -> Search:
    """Retrieval through the tenant's RLS session with the run's disclosure scope."""

    async def search(ctx: QuestionContext) -> SearchResult:
        query = f"{ctx.section}: {ctx.question}" if ctx.section else ctx.question
        async with tenant_session(ctx.tenant_id) as session:
            return await retrieval.search(
                session, ctx.scope, ctx.question, rewrites=[query], limit=RETRIEVE_LIMIT
            )

    return search


async def run_graph(deps: Deps, ctx: QuestionContext) -> AnswerState:
    final: AnswerState = await build_graph(deps).ainvoke({"ctx": ctx})
    return final


def retrieval_summary(chunks: Sequence[RetrievedChunk]) -> list[dict[str, Any]]:
    return [
        {
            "ref": f"P{i}",
            "chunk_id": str(c.chunk_id),
            "document_id": str(c.document_id),
            "doc_version": c.doc_version,
            "score": round(c.score, 6),
            "rerank_score": round(c.rerank_score, 6) if c.rerank_score is not None else None,
        }
        for i, c in enumerate(chunks, start=1)
    ]
