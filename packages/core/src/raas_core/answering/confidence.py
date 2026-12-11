"""
Confidence v1: a weighted logistic over verification signals, plus hard routing rules.

This score is uncalibrated: the tenant threshold (default 0.90) is a routing knob, not a
probability. v2 replaces the weights with isotonic calibration once ~500 reviewed answers exist
(agent-harness LLD). Auto-approve stays disabled until then.

Hard rules route an answer to review whatever its score: abstention, an invalid or missing
citation, a cited SOC 2 exception, an expired source, a judge-reported contradiction, a short
value the judge could not ground, or an affirmative answer that a live check contradicts.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

WEIGHTS = {
    "bias": -4.0,
    "retrieval": 2.0,
    "citation_validity": 3.0,
    "support": 3.5,
    "abstained": -3.0,
    "soc2_exception": -1.5,
    "expired_source": -1.0,
    "contradiction": -2.0,
    # Live evidence (Phase 3): agreement of affirmative answers with passing checks.
    "live": 1.0,
    "live_contradiction": -2.5,
}
NEUTRAL_RETRIEVAL = 0.5
ALWAYS_REVIEW = frozenset(
    {
        "insufficient_evidence",
        "invalid_citation",
        "uncited",
        "soc2_exception",
        "expired_source",
        "contradiction",
        "unsupported_short_value",
        "live_contradiction",
    }
)


@dataclass(frozen=True, slots=True)
class Signals:
    citation_validity: float
    support: float
    abstained: bool
    flags: frozenset[str] = field(default_factory=frozenset)
    # Top rerank score in [0, 1] when a reranker ran; None leaves this signal neutral.
    retrieval: float | None = None
    # Share of live checks that agree with an affirmative answer; None when none apply.
    live: float | None = None


@dataclass(frozen=True, slots=True)
class Confidence:
    value: float
    breakdown: dict[str, float]
    needs_review: bool
    reasons: list[str]


def score(signals: Signals, threshold: float) -> Confidence:
    retrieval = (
        NEUTRAL_RETRIEVAL if signals.retrieval is None else min(1.0, max(0.0, signals.retrieval))
    )
    terms = {
        "bias": WEIGHTS["bias"],
        "retrieval": WEIGHTS["retrieval"] * retrieval,
        "citation_validity": WEIGHTS["citation_validity"] * signals.citation_validity,
        "support": WEIGHTS["support"] * signals.support,
        "abstained": WEIGHTS["abstained"] * signals.abstained,
        "soc2_exception": WEIGHTS["soc2_exception"] * ("soc2_exception" in signals.flags),
        "expired_source": WEIGHTS["expired_source"] * ("expired_source" in signals.flags),
        "contradiction": WEIGHTS["contradiction"] * ("contradiction" in signals.flags),
        "live": WEIGHTS["live"] * (signals.live or 0.0),
        "live_contradiction": WEIGHTS["live_contradiction"]
        * ("live_contradiction" in signals.flags),
    }
    value = 1.0 / (1.0 + math.exp(-sum(terms.values())))
    reasons = sorted(signals.flags & ALWAYS_REVIEW)
    if value < threshold:
        reasons.append("low_confidence")
    return Confidence(
        value=round(value, 4),
        breakdown={k: round(v, 4) for k, v in terms.items()},
        needs_review=bool(reasons),
        reasons=reasons,
    )
