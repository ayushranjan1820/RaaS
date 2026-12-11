"""The per-question graph with scripted model providers and a fake retriever (no DB)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from raas_core.answering.formats import AnswerFormat
from raas_core.llm.catalog import Policy, Route
from raas_core.llm.client import CallRecord, LLMClient
from raas_core.llm.providers import Prompt, ProviderError, ProviderResult, Usage
from raas_core.retrieval.service import AccessScope, RetrievedChunk, SearchResult
from raas_core.settings import Settings
from raas_worker.agent.graph import Deps, QuestionContext, run_graph

TENANT = uuid.UUID("9b0f8a5e-1111-4c4c-8888-0000000000aa")
AES = "Customer data is encrypted at rest using AES-256 with keys held in Azure Key Vault."


@dataclass
class Scripted:
    script: list[ProviderResult | ProviderError]
    calls: list[Prompt] = field(default_factory=list)

    async def complete(self, route: Route, prompt: Prompt) -> ProviderResult:
        self.calls.append(prompt)
        item = self.script.pop(0)
        if isinstance(item, ProviderError):
            raise item
        return item

    async def close(self) -> None:
        return None


@dataclass
class Budget:
    records: list[CallRecord] = field(default_factory=list)

    async def check(self, estimate_usd: Decimal) -> None:
        return None

    async def record(self, call: CallRecord) -> None:
        self.records.append(call)


def _chunk(text: str, *, exception: bool = False) -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=uuid.uuid4(),
        document_id=uuid.uuid4(),
        document_title="Crypto Policy",
        document_kind="policy",
        doc_version=1,
        ordinal=0,
        kind="text",
        text=text,
        heading_path=["Encryption"],
        page_start=None,
        page_end=None,
        control_id=None,
        tsc_refs=[],
        exception_noted=exception,
        classification=0,
        valid_until=None,
        expired=False,
        score=0.5,
    )


def _draft(quote: str, short: str | None = "Yes") -> ProviderResult:
    return ProviderResult(
        {
            "short_value": short,
            "answer": AES,
            "citations": [{"passage": "P1", "quote": quote}],
            "assumptions": [],
            "insufficient_evidence": False,
        },
        Usage(1000, 200),
        "claude-opus-5-5",
    )


def _verdict(support: str, *, short_ok: bool = True) -> ProviderResult:
    return ProviderResult(
        {
            "claims": [{"claim": AES, "support": support, "passages": ["P1"]}],
            "short_value_supported": short_ok,
            "contradiction": False,
            "notes": "",
        },
        Usage(800, 100),
        "azure-chat-flagship",
    )


def _deps(anthropic: Scripted, openai: Scripted, chunks: list[RetrievedChunk]) -> Deps:
    async def search(ctx: QuestionContext) -> SearchResult:
        return SearchResult(chunks, reranked=False, candidates=len(chunks), queries=[ctx.question])

    llm = LLMClient(
        Settings(llm_backend="litellm"), providers={"anthropic": anthropic, "openai": openai}
    )
    return Deps(llm=llm, search=search, budget=Budget(), policy=Policy.STANDARD, threshold=0.9)


def _ctx(fmt: AnswerFormat | None = None) -> QuestionContext:
    return QuestionContext(
        tenant_id=TENANT,
        question="Is customer data encrypted at rest?",
        section="Encryption",
        answer_format=fmt or AnswerFormat(type="yes_no"),
        scope=AccessScope.for_disclosure(TENANT, disclosure_level=1, disclosable_groups=["all"]),
    )


async def test_grounded_draft_is_ready_in_one_pass() -> None:
    anthropic, openai = Scripted([_draft(AES)]), Scripted([_verdict("supported")])
    state = await run_graph(_deps(anthropic, openai, [_chunk(AES)]), _ctx())
    assert state["drafts"] == 1
    assert state["drafted"].citation_validity == 1.0
    assert state["flags"] == []
    assert not state["confidence"].needs_review
    assert len(state["llm_results"]) == 2
    # The judge sees the passages and the draft, never instructions to trust them.
    assert '<passage id="P1"' in openai.calls[0].user
    assert "<short_value>Yes</short_value>" in openai.calls[0].user


async def test_invalid_quote_triggers_one_redraft_with_feedback() -> None:
    anthropic = Scripted([_draft("Data is encrypted with ROT13."), _draft(AES)])
    openai = Scripted([_verdict("unsupported"), _verdict("supported")])
    state = await run_graph(_deps(anthropic, openai, [_chunk(AES)]), _ctx())
    assert state["drafts"] == 2
    second = anthropic.calls[1].user
    assert "<guidance>" in second
    assert "do not appear in the passage" in second
    assert "unsupported by the passages" in second
    assert state["drafted"].citation_validity == 1.0
    assert not state["confidence"].needs_review
    assert len(state["llm_results"]) == 4


async def test_still_failing_after_redraft_goes_to_review() -> None:
    bad = "Data is encrypted with ROT13."
    anthropic = Scripted([_draft(bad), _draft(bad)])
    openai = Scripted([_verdict("unsupported"), _verdict("unsupported")])
    state = await run_graph(_deps(anthropic, openai, [_chunk(AES)]), _ctx())
    assert state["drafts"] == 2
    assert "invalid_citation" in state["confidence"].reasons
    assert state["confidence"].needs_review


async def test_unsupported_short_value_is_flagged() -> None:
    anthropic = Scripted([_draft(AES, short="Yes"), _draft(AES, short="Yes")])
    openai = Scripted(
        [_verdict("supported", short_ok=False), _verdict("supported", short_ok=False)]
    )
    state = await run_graph(_deps(anthropic, openai, [_chunk(AES)]), _ctx())
    assert "unsupported_short_value" in state["flags"]
    assert state["confidence"].needs_review


async def test_soc2_exception_and_contradiction_route_to_review() -> None:
    anthropic = Scripted([_draft(AES)])
    verdict = _verdict("supported")
    verdict.data["contradiction"] = True
    openai = Scripted([verdict])
    state = await run_graph(_deps(anthropic, openai, [_chunk(AES, exception=True)]), _ctx())
    assert {"soc2_exception", "contradiction"} <= set(state["flags"])
    assert state["confidence"].needs_review


async def test_offline_backend_abstains_without_passages() -> None:
    async def search(ctx: QuestionContext) -> SearchResult:
        return SearchResult([], reranked=False, candidates=0)

    deps = Deps(
        llm=LLMClient(Settings(llm_backend="offline")),
        search=search,
        budget=Budget(),
        policy=Policy.STANDARD,
        threshold=0.9,
    )
    state: Any = await run_graph(deps, _ctx())
    assert state["drafted"].abstained
    assert state["drafts"] == 1  # abstentions are not redrafted
    assert "insufficient_evidence" in state["confidence"].reasons


def _evidence(passing: bool | None, claim: str = "Customer storage is encrypted at rest") -> Any:
    from datetime import UTC, datetime

    from raas_core.connectors import Evidence

    return Evidence(
        claim=claim,
        value=passing,
        passing=passing,
        source_ref="https://portal.azure.com/x",
        checked_at=datetime.now(UTC),
        connector="azure",
        tool="get_storage_encryption_summary",
    )


def _verify_with(*evidence: Any) -> Any:
    from raas_worker.agent.verify import VerifyResult

    async def verify(ctx: QuestionContext) -> VerifyResult:
        return VerifyResult(
            evidence=tuple(evidence), tools=("azure.get_storage_encryption_summary",)
        )

    return verify


async def test_live_evidence_is_shown_to_the_drafter_and_raises_confidence() -> None:
    from dataclasses import replace

    anthropic, openai = Scripted([_draft(AES)]), Scripted([_verdict("supported")])
    base = _deps(anthropic, openai, [_chunk(AES)])
    state = await run_graph(replace(base, verify=_verify_with(_evidence(True))), _ctx())
    prompt = anthropic.calls[0].user
    assert "Live checks of the company's own systems" in prompt
    assert "E1 [azure.get_storage_encryption_summary, passing]" in prompt
    assert state["flags"] == []
    assert state["confidence"].breakdown["live"] == 1.0

    anthropic2, openai2 = Scripted([_draft(AES)]), Scripted([_verdict("supported")])
    without = await run_graph(_deps(anthropic2, openai2, [_chunk(AES)]), _ctx())
    assert without["confidence"].value < state["confidence"].value
    assert "Live checks" not in anthropic2.calls[0].user


async def test_a_yes_contradicted_by_a_failing_check_goes_to_review() -> None:
    from dataclasses import replace

    anthropic, openai = Scripted([_draft(AES)]), Scripted([_verdict("supported")])
    deps = replace(
        _deps(anthropic, openai, [_chunk(AES)]),
        verify=_verify_with(_evidence(True), _evidence(False, "All storage requires TLS 1.2")),
    )
    state = await run_graph(deps, _ctx())
    assert "live_contradiction" in state["flags"]
    assert state["confidence"].needs_review
    assert "live_contradiction" in state["confidence"].reasons
    # A contradiction is a human's call: no redraft to talk the answer out of it.
    assert state["drafts"] == 1


async def test_a_no_answer_is_not_second_guessed_by_live_checks() -> None:
    from dataclasses import replace

    anthropic = Scripted([_draft(AES, short="No")])
    openai = Scripted([_verdict("supported")])
    deps = replace(_deps(anthropic, openai, [_chunk(AES)]), verify=_verify_with(_evidence(False)))
    state = await run_graph(deps, _ctx())
    assert "live_contradiction" not in state["flags"]
    assert state["confidence"].breakdown["live"] == 0.0
