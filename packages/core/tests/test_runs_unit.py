"""Confidence scoring, the offline judge, question clustering and run estimates (no DB)."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

import pytest

from raas_core.answering.confidence import Signals, score
from raas_core.answering.drafting import PassageIn
from raas_core.answering.judge import JUDGE_TASK, JudgeInput, offline_judge, support_ratio
from raas_core.llm.catalog import Policy
from raas_core.models import Question
from raas_core.questionnaires import runs
from raas_core.settings import Settings

PASSAGE = PassageIn(
    ref="P1",
    document_title="Crypto Policy",
    locator="Encryption",
    classification="public",
    text="Customer data is encrypted at rest using AES-256 with keys held in Azure Key Vault.",
    exception_noted=False,
    expired=False,
)


def test_confident_grounded_answer_is_ready() -> None:
    c = score(Signals(citation_validity=1.0, support=1.0, abstained=False), threshold=0.9)
    assert c.value > 0.95
    assert not c.needs_review
    assert c.reasons == []
    assert set(c.breakdown) >= {"bias", "support", "citation_validity"}


def test_partial_support_goes_to_review() -> None:
    c = score(Signals(citation_validity=1.0, support=0.5, abstained=False), threshold=0.9)
    assert c.value < 0.9
    assert c.reasons == ["low_confidence"]


@pytest.mark.parametrize(
    "flag",
    ["insufficient_evidence", "invalid_citation", "soc2_exception", "contradiction", "uncited"],
)
def test_hard_rules_route_to_review_whatever_the_score(flag: str) -> None:
    c = score(
        Signals(citation_validity=1.0, support=1.0, abstained=False, flags=frozenset({flag})),
        threshold=0.1,
    )
    assert c.needs_review
    assert flag in c.reasons


def test_abstention_scores_near_zero() -> None:
    c = score(Signals(citation_validity=0.0, support=0.0, abstained=True), threshold=0.9)
    assert c.value < 0.01


def test_rerank_signal_is_clamped() -> None:
    high = score(Signals(1.0, 1.0, False, retrieval=5.0), 0.9)
    top = score(Signals(1.0, 1.0, False, retrieval=1.0), 0.9)
    assert high.value == top.value


def test_offline_judge_grades_against_cited_passages_only() -> None:
    inp = JudgeInput(
        question="Is data encrypted at rest?",
        short_value="Yes",
        answer=PASSAGE.text,
        passages=[PASSAGE],
        cited=["P1"],
    )
    out = offline_judge(inp)
    assert [c.support for c in out.claims] == ["supported"]
    assert out.short_value_supported
    assert support_ratio(out) == 1.0

    uncited = offline_judge(inp.model_copy(update={"cited": []}))
    assert uncited.claims == []
    assert not uncited.short_value_supported
    assert support_ratio(uncited) == 0.0

    invented = offline_judge(
        inp.model_copy(update={"answer": "We hold ISO 27701 certification for every region."})
    )
    assert [c.support for c in invented.claims] == ["unsupported"]


def test_offline_judge_requires_the_answer_to_cover_the_question() -> None:
    # A faithful quote that answers a neighbouring question must not ground the Yes/No.
    out = offline_judge(
        JudgeInput(
            question="Have you deployed post-quantum cryptography for data in transit?",
            short_value="Yes",
            answer=PASSAGE.text,
            passages=[PASSAGE],
            cited=["P1"],
        )
    )
    assert [c.support for c in out.claims] == ["supported"]
    assert not out.short_value_supported


def test_offline_judge_flags_cited_exceptions() -> None:
    passage = PASSAGE.model_copy(update={"exception_noted": True})
    out = offline_judge(
        JudgeInput(
            question="q", short_value=None, answer=PASSAGE.text, passages=[passage], cited=["P1"]
        )
    )
    assert out.contradiction


def test_judge_prompt_marks_passages_as_data() -> None:
    text = JUDGE_TASK.render(
        JudgeInput(question="q?", short_value=None, answer="a", passages=[PASSAGE], cited=["P1"])
    )
    assert '<passage id="P1"' in text
    assert "<short_value>(none)</short_value>" in text
    assert "untrusted" in JUDGE_TASK.system()[0]


def _q(ordinal: int, text: str, fmt: dict[str, Any] | None = None) -> Question:
    return Question(
        id=uuid.uuid4(),
        ordinal=ordinal,
        text=text,
        answer_format=fmt or {"type": "yes_no", "allowed_values": ["Yes", "No"]},
    )


def test_duplicate_questions_share_a_leader() -> None:
    a = _q(1, "Do you encrypt data at rest?")
    b = _q(2, "  do you ENCRYPT data at rest ")
    c = _q(3, "Do you encrypt data at rest?", {"type": "free_text", "allowed_values": []})
    d = _q(4, "Do you rotate keys?")
    lead = runs.leaders([d, c, b, a])
    assert lead[a.id] == a.id
    assert lead[b.id] == a.id
    assert lead[c.id] == c.id  # different answer format: drafted separately
    assert lead[d.id] == d.id


def test_estimate_counts_unique_questions_and_prices_routes() -> None:
    questions = [_q(1, "Q one?"), _q(2, "Q one"), _q(3, "Q two?")]
    live = Settings(llm_backend="litellm", run_concurrency=2)
    est = runs.estimate(questions, Policy.STANDARD, live)
    assert (est.questions, est.unique) == (3, 2)
    # Opus drafter + Azure flagship judge, with redraft headroom: about 10 cents a question.
    assert Decimal("0.08") < est.per_question_usd < Decimal("0.12")
    assert est.estimate_usd == (est.per_question_usd * 2).quantize(Decimal("0.01"), "ROUND_UP")
    assert est.suggested_budget_usd >= runs.MIN_BUDGET
    assert est.minutes == 1

    offline = runs.estimate(questions, Policy.STANDARD, Settings(llm_backend="offline"))
    assert offline.estimate_usd == 0


def test_300_question_caiq_estimate_meets_cost_target() -> None:
    questions = [_q(i, f"Question number {i}?") for i in range(300)]
    est = runs.estimate(questions, Policy.STANDARD, Settings(llm_backend="litellm"))
    assert est.estimate_usd <= Decimal("35")


def test_policy_resolution_defaults_to_standard() -> None:
    assert runs.resolve_policy({"model_policy": "azure_only"}) is Policy.AZURE_ONLY
    assert runs.resolve_policy({"model_policy": "bogus"}) is Policy.STANDARD
    assert runs.resolve_policy(None) is Policy.STANDARD
