"""
Answer-quality evaluation: every golden answer question goes through the production answer
graph (retrieve → draft → verify citations → judge → score) as a questionnaire run would see it,
and the results are scored against expected short values and abstentions.

The run principal is a questionnaire at the "internal" disclosure level with the corpus's
disclosable groups, so restricted documents (the people-security standard) must never be cited:
questions only they answer must be abstained on.

Metrics (answerable = the golden set expects a Yes/No; unanswerable = it expects abstention):
- `abstention_accuracy`: abstained exactly when expected, over all questions.
- `abstain_recall`: unanswerable questions abstained on. A wrong guess here is a hallucination.
- `answer_rate`: answerable questions answered (coverage).
- `short_value_accuracy`: answered questions whose short value is the expected one.
- `citation_validity`: citations whose quote was found verbatim in the cited passage.
- `citation_relevance`: answered questions citing at least one gold document.
- `groundedness`: mean judge support ratio over answered questions.
- `autofill_rate`: answerable questions that skipped review (would be `ready`).
- `unsafe_autofill` (a maximum): questions that skipped review yet are wrong (wrong short value,
  or answered when abstention was expected). The safety bar: it must stay 0.
- `leaks` (a maximum): citations of documents the run may not disclose.
"""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from raas_core.answering.formats import AnswerFormat
from raas_core.answering.judge import support_ratio
from raas_core.llm.catalog import Policy
from raas_core.llm.client import LLMClient, UnlimitedBudget
from raas_core.retrieval.service import AccessScope, RetrievalService
from raas_core.skills import select_skills
from raas_core.tenancy import Classification
from raas_evals.golden import EVALS_ROOT, Corpus
from raas_evals.retrieval import tenant_id_for
from raas_worker.agent.graph import Deps, QuestionContext, run_graph, tenant_search

DEFAULT_ANSWERS = EVALS_ROOT / "golden" / "answers.jsonl"
DISCLOSURE = Classification.INTERNAL
YES_NO = AnswerFormat(type="yes_no", allowed_values=["Yes", "No", "NA"])
MAX_KEYS = frozenset({"unsafe_autofill", "leaks"})


@dataclass(frozen=True, slots=True)
class GoldenAnswer:
    id: str
    question: str
    expected: str | None
    abstain: bool
    gold: tuple[str, ...] = ()
    why: str | None = None


def load_answers(path: Path = DEFAULT_ANSWERS) -> list[GoldenAnswer]:
    out = []
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        raw = json.loads(line)
        try:
            out.append(
                GoldenAnswer(
                    id=raw["id"],
                    question=raw["question"],
                    expected=raw.get("expected"),
                    abstain=bool(raw.get("abstain", False)),
                    gold=tuple(raw.get("gold", [])),
                    why=raw.get("why"),
                )
            )
        except KeyError as exc:
            raise ValueError(f"{path.name}:{n}: missing {exc}") from exc
    return out


def lint_answers(corpus: Corpus, golden: list[GoldenAnswer]) -> list[str]:
    problems: list[str] = []
    slugs = {d.slug for d in corpus.documents}
    disclosable = set(corpus.disclosable_groups)
    seen: set[str] = set()
    for g in golden:
        if g.id in seen:
            problems.append(f"{g.id}: duplicate id")
        seen.add(g.id)
        if g.abstain != (g.expected is None):
            problems.append(f"{g.id}: expect a short value or abstention, not both")
        if g.expected is not None and g.expected not in YES_NO.allowed_values:
            problems.append(f"{g.id}: expected {g.expected!r} is not an allowed value")
        if g.abstain and not g.why:
            problems.append(f"{g.id}: say why the corpus cannot answer it")
        for slug in g.gold:
            if slug not in slugs:
                problems.append(f"{g.id}: unknown gold document {slug!r}")
                continue
            doc = corpus.document(slug)
            readable = Classification.parse(doc.classification) <= DISCLOSURE and (
                "all" in doc.groups or bool(disclosable & set(doc.groups))
            )
            if not readable:
                problems.append(f"{g.id}: gold document {slug!r} is not disclosable to the run")
        if not g.abstain and not g.gold:
            problems.append(f"{g.id}: an answerable question needs a gold document")
    return problems


@dataclass(slots=True)
class AnswerResult:
    id: str
    question: str
    expected: str | None
    expect_abstain: bool
    abstained: bool
    short_value: str | None
    citations: int
    valid_citations: int
    cited: list[str]
    gold_cited: bool
    support: float
    confidence: float
    needs_review: bool
    leaked: list[str]
    skills: list[str]

    @property
    def correct(self) -> bool:
        if self.expect_abstain:
            return self.abstained
        return not self.abstained and self.short_value == self.expected

    @property
    def unsafe(self) -> bool:
        return not self.needs_review and not self.correct


@dataclass(slots=True)
class AnswerReport:
    overall: dict[str, float]
    counts: dict[str, int]
    config: dict[str, Any]
    results: list[AnswerResult] = field(default_factory=list)

    def to_json(self) -> dict[str, Any]:
        return {
            "overall": self.overall,
            "counts": self.counts,
            "config": self.config,
            "results": [asdict(r) for r in self.results],
        }


def _mean(values: list[float]) -> float:
    return round(sum(values) / len(values), 4) if values else 0.0


def summarize(results: list[AnswerResult]) -> tuple[dict[str, float], dict[str, int]]:
    answerable = [r for r in results if not r.expect_abstain]
    unanswerable = [r for r in results if r.expect_abstain]
    answered = [r for r in results if not r.abstained]
    answered_ok = [r for r in answerable if not r.abstained]
    citations = sum(r.citations for r in answered)
    overall = {
        "abstention_accuracy": _mean([float(r.abstained == r.expect_abstain) for r in results]),
        "abstain_recall": _mean([float(r.abstained) for r in unanswerable]),
        "answer_rate": _mean([float(not r.abstained) for r in answerable]),
        "short_value_accuracy": _mean([float(r.short_value == r.expected) for r in answered_ok]),
        "citation_validity": round(sum(r.valid_citations for r in answered) / citations, 4)
        if citations
        else 0.0,
        "citation_relevance": _mean([float(r.gold_cited) for r in answered_ok]),
        "groundedness": _mean([r.support for r in answered]),
        "autofill_rate": _mean([float(not r.needs_review) for r in answerable]),
    }
    counts = {
        "questions": len(results),
        "answerable": len(answerable),
        "unanswerable": len(unanswerable),
        "unsafe_autofill": sum(1 for r in results if r.unsafe),
        "leaks": sum(len(r.leaked) for r in results),
    }
    return overall, counts


async def evaluate_answers(
    corpus: Corpus,
    golden: list[GoldenAnswer],
    service: RetrievalService,
    llm: LLMClient,
    slugs: dict[uuid.UUID, str],
    *,
    threshold: float = 0.90,
    config: dict[str, Any] | None = None,
) -> AnswerReport:
    tenant_id = tenant_id_for(corpus)
    scope = AccessScope.for_disclosure(
        tenant_id, disclosure_level=DISCLOSURE, disclosable_groups=corpus.disclosable_groups
    )
    disclosable = {
        d.slug
        for d in corpus.documents
        if Classification.parse(d.classification) <= DISCLOSURE
        and ("all" in d.groups or set(corpus.disclosable_groups) & set(d.groups))
    }
    deps = Deps(
        llm=llm,
        search=tenant_search(service),
        budget=UnlimitedBudget(),
        policy=Policy.STANDARD,
        threshold=threshold,
    )
    results: list[AnswerResult] = []
    started = time.perf_counter()
    for g in golden:
        skills = select_skills(g.question, None, None)
        ctx = QuestionContext(
            tenant_id=tenant_id,
            question=g.question,
            section=None,
            answer_format=YES_NO,
            scope=scope,
            guidance=tuple(s.guidance() for s in skills),
        )
        state = await run_graph(deps, ctx)
        drafted, confidence = state["drafted"], state["confidence"]
        cited = sorted(
            {slugs.get(c.chunk.document_id, "?") for c in drafted.citations if c.chunk is not None}
        )
        results.append(
            AnswerResult(
                id=g.id,
                question=g.question,
                expected=g.expected,
                expect_abstain=g.abstain,
                abstained=drafted.abstained,
                short_value=drafted.output.short_value,
                citations=len(drafted.citations),
                valid_citations=sum(1 for c in drafted.citations if c.valid),
                cited=cited,
                gold_cited=bool(set(cited) & set(g.gold)),
                support=support_ratio(state["judged"].output),
                confidence=confidence.value,
                needs_review=confidence.needs_review,
                leaked=[s for s in cited if s not in disclosable],
                skills=[s.name for s in skills],
            )
        )
    overall, counts = summarize(results)
    cfg = {
        **(config or {}),
        "threshold": threshold,
        "disclosure": DISCLOSURE.name.lower(),
        "ms_per_question": round((time.perf_counter() - started) * 1000 / max(len(golden), 1)),
    }
    return AnswerReport(overall=overall, counts=counts, config=cfg, results=results)


def check_answers(report: AnswerReport, thresholds: dict[str, float]) -> list[str]:
    """Threshold failures: `unsafe_autofill` and `leaks` are maximums, the rest minimums."""
    failures: list[str] = []
    for name, limit in thresholds.items():
        if name in MAX_KEYS:
            if report.counts[name] > limit:
                failures.append(f"{name} {report.counts[name]} > {limit:g}")
            continue
        value = report.overall.get(name)
        if value is None:
            failures.append(f"unknown metric {name!r} in thresholds")
        elif value < limit:
            failures.append(f"{name} {value:.4f} < {limit:.4f}")
    return failures


def answers_markdown(report: AnswerReport, failures: list[str] | None = None) -> str:
    cfg, c = report.config, report.counts
    lines = [
        "# Answer-quality evaluation",
        "",
        f"Models `{cfg.get('llm', '?')}` · embedder `{cfg.get('embedder', '?')}` · "
        f"{c['answerable']} answerable + {c['unanswerable']} unanswerable questions · "
        f"run disclosure `{cfg['disclosure']}` · threshold {cfg['threshold']} · "
        f"{cfg['ms_per_question']} ms/question",
        "",
        "| Metric | Value |",
        "| --- | --- |",
        *(f"| {name} | {value:.3f} |" for name, value in report.overall.items()),
        f"| unsafe auto-fills | {c['unsafe_autofill']} |",
        f"| access leaks | {c['leaks']} |",
    ]
    wrong = [r for r in report.results if not r.correct]
    if wrong:
        lines += [
            "",
            "## Incorrect",
            "",
            "| Question | Expected | Got | Review |",
            "| --- | --- | --- | --- |",
        ]
        for r in wrong:
            expected = "abstain" if r.expect_abstain else r.expected
            got = "abstain" if r.abstained else (r.short_value or "—")
            lines.append(
                f"| {r.id}: {r.question} | {expected} | {got} | "
                f"{'routed' if r.needs_review else '**auto-filled**'} |"
            )
    lines += ["", "## Result", ""]
    lines += [f"- FAIL: {f}" for f in failures] if failures else ["- PASS"]
    return "\n".join(lines) + "\n"
