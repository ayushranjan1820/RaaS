"""
Draft one answer from retrieved passages and verify it deterministically.

`draft_answer` is shared by the playground (API) and the per-question graph (worker): it turns
retrieved chunks into labelled passages, runs the `draft` task through the LLMClient, maps the
cited labels back to chunks and checks every quote against the stored chunk text. Flags it
raises use the review vocabulary of the UI (`insufficient_evidence`, `soc2_exception`, ...).
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field

from raas_core.answering.drafting import DraftInput, DraftOutput, DraftTask, PassageIn
from raas_core.answering.formats import AnswerFormat
from raas_core.llm.catalog import Policy
from raas_core.llm.client import Budget, LLMClient, LLMResult
from raas_core.retrieval.citations import Citation, CitationCheck, verify_citation
from raas_core.retrieval.service import RetrievedChunk
from raas_core.tenancy import Classification

DRAFT_TASK = DraftTask()


def locator(chunk: RetrievedChunk) -> str:
    """Human-readable position, e.g. "CC6.1 · p.42" or "Encryption > At rest · p.3-4"."""
    parts: list[str] = []
    if chunk.control_id:
        parts.append(chunk.control_id)
    elif chunk.heading_path:
        parts.append(" > ".join(chunk.heading_path[-2:]))
    if chunk.page_start:
        pages = (
            f"p.{chunk.page_start}"
            if chunk.page_end in (None, chunk.page_start)
            else f"p.{chunk.page_start}-{chunk.page_end}"
        )
        parts.append(pages)
    return " · ".join(parts) or f"passage {chunk.ordinal + 1}"


def to_passages(chunks: Sequence[RetrievedChunk]) -> list[PassageIn]:
    return [
        PassageIn(
            ref=f"P{i}",
            document_title=c.document_title,
            locator=locator(c),
            classification=Classification(c.classification).name.lower(),
            control_id=c.control_id,
            exception_noted=c.exception_noted,
            expired=c.expired,
            text=c.text,
        )
        for i, c in enumerate(chunks, start=1)
    ]


@dataclass(frozen=True, slots=True)
class VerifiedCitation:
    ref: str
    chunk: RetrievedChunk | None
    quote: str
    check: CitationCheck

    @property
    def valid(self) -> bool:
        return self.check.valid


@dataclass(frozen=True, slots=True)
class DraftedAnswer:
    output: DraftOutput
    citations: list[VerifiedCitation]
    passages: list[RetrievedChunk]
    result: LLMResult[DraftOutput]
    flags: list[str] = field(default_factory=list)

    @property
    def abstained(self) -> bool:
        return self.output.insufficient_evidence

    @property
    def citation_validity(self) -> float:
        """Share of citations whose quote was found in a retrieved passage (0 without any)."""
        if not self.citations:
            return 0.0
        return sum(c.valid for c in self.citations) / len(self.citations)


_NIL = uuid.UUID(int=0)


def verify(output: DraftOutput, chunks: Sequence[RetrievedChunk]) -> list[VerifiedCitation]:
    by_ref = {f"P{i}": c for i, c in enumerate(chunks, start=1)}
    retrieved = {c.chunk_id: c.text for c in chunks}
    verified: list[VerifiedCitation] = []
    for cited in output.citations:
        chunk = by_ref.get(cited.passage.strip().upper())
        check = verify_citation(Citation(chunk.chunk_id if chunk else _NIL, cited.quote), retrieved)
        verified.append(VerifiedCitation(cited.passage, chunk, cited.quote, check))
    return verified


def review_flags(output: DraftOutput, citations: Sequence[VerifiedCitation]) -> list[str]:
    flags: list[str] = []
    if output.insufficient_evidence:
        flags.append("insufficient_evidence")
    if any(not c.valid for c in citations):
        flags.append("invalid_citation")
    if not output.insufficient_evidence and not citations:
        flags.append("uncited")
    if any(c.chunk is not None and c.chunk.exception_noted for c in citations):
        flags.append("soc2_exception")
    if any(c.chunk is not None and c.chunk.expired for c in citations):
        flags.append("expired_source")
    return flags


async def draft_answer(
    llm: LLMClient,
    *,
    question: str,
    passages: Sequence[RetrievedChunk],
    budget: Budget,
    answer_format: AnswerFormat | None = None,
    section: str | None = None,
    guidance: Sequence[str] = (),
    policy: Policy | str | None = None,
) -> DraftedAnswer:
    chunks = list(passages)
    inp = DraftInput(
        question=question,
        section=section,
        answer_format=answer_format or AnswerFormat(),
        passages=to_passages(chunks),
        guidance=list(guidance),
    )
    result = await llm.run(DRAFT_TASK, inp, budget=budget, policy=policy)
    citations = verify(result.output, chunks)
    return DraftedAnswer(
        result.output, citations, chunks, result, review_flags(result.output, citations)
    )
