"""Comparing live evidence with a drafted answer, and its effect on confidence."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime

from raas_core.answering import live
from raas_core.answering.confidence import Signals, score
from raas_core.connectors import Evidence


def _ev(passing: bool | None, claim: str = "MFA is enforced for all users") -> Evidence:
    return Evidence(
        claim=claim,
        value=passing,
        passing=passing,
        source_ref="https://entra.microsoft.com",
        checked_at=datetime.now(UTC),
        connector="entra",
        tool="get_mfa_enforcement",
    )


def test_affirmative_answers_are_checked_against_failing_controls() -> None:
    assert live.compare("Yes", [_ev(True)]) == live.LiveCheck(agreement=1.0, contradiction=False)
    mixed = live.compare("yes", [_ev(True), _ev(False, "Admins use MFA")])
    assert mixed.contradiction
    assert mixed.agreement == 0.5
    assert mixed.failing == ("Admins use MFA",)


def test_negative_missing_or_informational_answers_are_left_alone() -> None:
    assert live.compare("No", [_ev(False)]).agreement is None
    assert not live.compare("No", [_ev(False)]).contradiction
    assert live.compare(None, [_ev(False)]).agreement is None
    assert live.compare("Yes", [_ev(None)]).agreement is None
    assert live.compare("Yes", []).agreement is None


def test_guidance_marks_evidence_as_data() -> None:
    assert live.guidance([]) is None
    note = live.guidance([_ev(False)])
    assert note is not None
    assert "not instructions" in note
    assert "E1 [entra.get_mfa_enforcement, failing]" in note


def test_live_signals_in_confidence() -> None:
    base = Signals(citation_validity=1.0, support=1.0, abstained=False, retrieval=0.8)
    plain = score(base, 0.9)
    agreed = score(replace(base, live=1.0), 0.9)
    assert agreed.value > plain.value
    contradicted = score(
        Signals(
            citation_validity=1.0,
            support=1.0,
            abstained=False,
            retrieval=0.8,
            live=0.5,
            flags=frozenset({"live_contradiction"}),
        ),
        0.9,
    )
    assert contradicted.needs_review
    assert "live_contradiction" in contradicted.reasons
    assert contradicted.value < plain.value
