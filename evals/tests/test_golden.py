"""The shipped corpus and golden set stay consistent (runs without any services)."""

from __future__ import annotations

import json
from pathlib import Path

from raas_evals.golden import (
    GoldenQuestion,
    lint,
    load_corpus,
    load_golden,
    supports,
)


def test_shipped_golden_set_is_clean() -> None:
    corpus, questions = load_corpus(), load_golden()
    assert lint(corpus, questions) == []
    assert len(questions) >= 150
    assert sum(q.is_probe for q in questions) >= 10
    # Every document is the gold source of at least one question.
    gold_docs = {g.doc for q in questions for g in q.gold}
    assert gold_docs == {d.slug for d in corpus.documents}


def test_corpus_covers_every_access_case() -> None:
    corpus = load_corpus()
    levels = {d.classification for d in corpus.documents}
    assert levels == {"public", "nda", "internal", "restricted"}
    expired = [d for d in corpus.documents if d.valid_until and d.valid_until < corpus.as_of]
    assert [d.slug for d in expired] == ["pentest"]
    assert any(not set(d.groups) & set(corpus.disclosable_groups) for d in corpus.documents)


def test_supports_ignores_case_typography_and_spacing() -> None:
    assert supports("Keys are rotated\nevery 12 months.", "ROTATED every 12 months")
    assert supports("Customers\u2019 data", "customers' data")
    assert not supports("rotated every 24 months", "every 12 months")


def test_lint_reports_broken_entries(tmp_path: Path) -> None:
    corpus = load_corpus()
    rows = [
        {
            "id": "x-1",
            "topic": "t",
            "question": "q",
            "gold": [{"doc": "crypto", "evidence": "AES-512"}],
        },
        {"id": "x-1", "topic": "t", "question": "q", "gold": [{"doc": "nope", "evidence": "a"}]},
        {
            "id": "x-2",
            "topic": "t",
            "question": "q",
            "scope": "external:secret",
            "forbidden": ["iso"],
        },
        {"id": "x-3", "topic": "t", "question": "q"},
        {
            "id": "x-4",
            "topic": "t",
            "question": "q",
            "gold": [{"doc": "iso", "evidence": "ACME-ISMS-4471"}],
            "forbidden": ["iso"],
        },
    ]
    path = tmp_path / "golden.jsonl"
    path.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    problems = lint(corpus, load_golden(path))
    assert any("evidence 'AES-512' not found in crypto" in p for p in problems)
    assert any("x-1: duplicate id" in p for p in problems)
    assert any("gold document 'nope'" in p for p in problems)
    assert any("x-2: invalid scope" in p for p in problems)
    assert any("x-3: needs gold evidence" in p for p in problems)
    assert any("x-4: 'iso' is both gold and forbidden" in p for p in problems)


def test_probe_flag() -> None:
    assert GoldenQuestion("a", "t", "q", (), forbidden=("x",)).is_probe
    assert not GoldenQuestion("a", "t", "q", ()).is_probe
