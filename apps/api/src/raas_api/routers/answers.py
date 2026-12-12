"""
Answer preview (the playground's "Draft answer"): retrieve, draft with citations, verify.

Retrieval uses the signed-in user's access (or, with `external=true`, what a questionnaire run
could disclose), exactly like `/search`. Spend counts against the tenant's daily playground
cap in `usage_ledger`; questionnaire runs have their own per-run budget.
"""

from __future__ import annotations

import logging
import time
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from raas_api.deps import ContextDep, SessionDep
from raas_api.problems import Problem
from raas_api.routers.documents import ClassificationName
from raas_api.routers.search import SearchHit, to_hit, viewer_scope
from raas_core.answering.formats import AnswerFormat
from raas_core.answering.service import draft_answer, locator
from raas_core.llm import teams
from raas_core.llm.budget import LedgerBudget
from raas_core.llm.caller import calling_as
from raas_core.llm.client import BudgetExceededError, LLMUnavailableError, llm_client
from raas_core.models import DEFAULT_TENANT_SETTINGS, Tenant
from raas_core.retrieval.service import RetrievalUnavailableError, retrieval_service
from raas_core.settings import get_settings

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1", tags=["answers"])


class AnswerPreviewIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=3, max_length=2000)
    answer_format: Literal["yes_no", "enum", "free_text"] = "yes_no"
    allowed_values: list[str] | None = Field(default=None, max_length=50)
    external: bool = True
    max_classification: ClassificationName | None = None
    limit: int = Field(default=8, ge=1, le=12)


class CitationOut(BaseModel):
    ref: str
    chunk_id: uuid.UUID | None
    document_id: uuid.UUID | None
    document_title: str | None
    locator: str | None
    quote: str
    valid: bool
    reason: str
    score: float
    span: tuple[int, int] | None


class UsageOut(BaseModel):
    provider: str
    model: str
    fell_back: bool
    attempts: int
    tokens_in: int
    tokens_out: int
    cost_usd: Decimal


class AnswerPreviewOut(BaseModel):
    question: str
    short_value: str | None
    answer: str
    insufficient_evidence: bool
    assumptions: list[str]
    flags: list[str]
    citations: list[CitationOut]
    passages: list[SearchHit]
    usage: UsageOut
    took_ms: int


@router.post("/answer-preview", response_model=AnswerPreviewOut)
async def answer_preview(
    body: AnswerPreviewIn, ctx: ContextDep, session: SessionDep
) -> AnswerPreviewOut:
    started = time.perf_counter()
    try:
        fmt = AnswerFormat(type=body.answer_format, allowed_values=tuple(body.allowed_values or ()))
    except ValueError as exc:
        raise Problem(422, str(exc).splitlines()[-1], title="Invalid answer format") from exc
    scope = await viewer_scope(
        session, ctx, external=body.external, max_classification=body.max_classification
    )
    tenant_settings = (
        await session.execute(select(Tenant.settings).where(Tenant.id == ctx.tenant_id))
    ).scalar_one_or_none() or {}
    caller = await teams.load_caller(session, ctx.tenant_id, purpose="playground")
    policy = tenant_settings.get("model_policy", DEFAULT_TENANT_SETTINGS["model_policy"])
    try:
        found = await retrieval_service().search(session, scope, body.question, limit=body.limit)
    except RetrievalUnavailableError as exc:
        raise Problem(503, "Search is temporarily unavailable.", title="Unavailable") from exc
    # The read transaction must not stay open across the model call.
    await session.commit()

    settings = get_settings()
    midnight = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    budget = LedgerBudget(
        ctx.tenant_id,
        Decimal(str(settings.playground_daily_budget_usd)),
        since=midnight,
        purpose="playground",
    )
    try:
        with calling_as(caller):
            drafted = await draft_answer(
                llm_client(),
                question=body.question,
                passages=found.chunks,
                budget=budget,
                answer_format=fmt,
                policy=policy if policy in ("standard", "azure_only") else None,
            )
    except BudgetExceededError as exc:
        raise Problem(
            429, "Today's drafting budget for this workspace is used up.", title="Budget reached"
        ) from exc
    except LLMUnavailableError as exc:
        log.warning("answer preview failed: %s", exc)
        detail = (
            "The model declined to answer this question."
            if exc.refused
            else "Drafting is temporarily unavailable. Try again shortly."
        )
        raise Problem(503, detail, title="Unavailable") from exc

    out = drafted.output
    result = drafted.result
    took = int((time.perf_counter() - started) * 1000)
    log.info(
        "answer-preview tenant=%s passages=%d citations=%d flags=%s model=%s took_ms=%d",
        ctx.tenant_id,
        len(found.chunks),
        len(drafted.citations),
        ",".join(drafted.flags) or "-",
        result.served_model,
        took,
    )
    return AnswerPreviewOut(
        question=body.question,
        short_value=out.short_value,
        answer=out.answer,
        insufficient_evidence=out.insufficient_evidence,
        assumptions=out.assumptions,
        flags=drafted.flags,
        citations=[
            CitationOut(
                ref=c.ref,
                chunk_id=c.chunk.chunk_id if c.chunk else None,
                document_id=c.chunk.document_id if c.chunk else None,
                document_title=c.chunk.document_title if c.chunk else None,
                locator=locator(c.chunk) if c.chunk else None,
                quote=c.quote,
                valid=c.valid,
                reason=c.check.reason,
                score=round(c.check.score, 4),
                span=c.check.span,
            )
            for c in drafted.citations
        ],
        passages=[to_hit(c) for c in found.chunks],
        usage=UsageOut(
            provider=result.route.provider,
            model=result.served_model,
            fell_back=result.fell_back,
            attempts=len(result.attempts),
            tokens_in=sum(
                a.usage.input_tokens + a.usage.cache_read_tokens + a.usage.cache_write_tokens
                for a in result.attempts
            ),
            tokens_out=sum(a.usage.output_tokens for a in result.attempts),
            cost_usd=result.cost_usd,
        ),
        took_ms=took,
    )
