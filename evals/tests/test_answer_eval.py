"""
The answer-quality evaluation, end to end, as the CI smoke: the corpus is ingested, every golden
answer question runs through the production answer graph with the offline (keyless) models, and
the "answers-offline" thresholds must hold, above all zero unsafe auto-fills and zero leaks.
"""

from __future__ import annotations

import os
import tomllib
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from raas_core.embeddings import HashEmbedder
from raas_core.llm.client import LLMClient
from raas_core.retrieval.rerank import NoopReranker
from raas_core.retrieval.service import RetrievalService
from raas_core.retrieval.vectorstore import VectorStore, create_vector_store
from raas_core.settings import Settings
from raas_core.storage import LocalBlobStore
from raas_evals.answers import (
    GoldenAnswer,
    answers_markdown,
    check_answers,
    evaluate_answers,
    lint_answers,
    load_answers,
)
from raas_evals.golden import EVALS_ROOT, load_corpus
from raas_evals.retrieval import index_corpus
from raas_worker.ingest.pipeline import IngestDeps
from raas_worker.ingest.scanning import NoopScanner

DIM = 1536


def test_golden_answers_lint_clean() -> None:
    corpus, golden = load_corpus(), load_answers()
    assert lint_answers(corpus, golden) == []
    assert sum(g.abstain for g in golden) >= 10
    assert sum(not g.abstain for g in golden) >= 40


def test_lint_catches_bad_entries() -> None:
    corpus = load_corpus()
    bad = [
        GoldenAnswer("a", "Q?", "Maybe", abstain=False, gold=("isp",)),
        GoldenAnswer("b", "Q?", None, abstain=True),
        GoldenAnswer("c", "Q?", "Yes", abstain=False, gold=("people",)),
        GoldenAnswer("c", "Q?", "Yes", abstain=True, gold=()),
    ]
    problems = "\n".join(lint_answers(corpus, bad))
    assert "not an allowed value" in problems
    assert "say why" in problems
    assert "not disclosable" in problems
    assert "duplicate id" in problems
    assert "not both" in problems


@pytest.fixture
async def vectors() -> AsyncIterator[VectorStore]:
    url = os.environ.get("RAAS_TEST_QDRANT_URL") or ":memory:"
    store = create_vector_store(
        Settings(qdrant_url=url, embedding_dim=DIM, qdrant_collection_prefix="test_answers_")
    )
    yield await store.ready()
    if url != ":memory:":
        await store.client.delete_collection(store.collection)
    await store.close()


@pytest.mark.integration
@pytest.mark.usefixtures("db_engine")
async def test_answer_eval_meets_the_offline_profile(vectors: VectorStore, tmp_path: Path) -> None:
    corpus, golden = load_corpus(), load_answers()
    embedder = HashEmbedder(DIM)
    deps = IngestDeps(LocalBlobStore(tmp_path), NoopScanner(), embedder, vectors)
    slugs = await index_corpus(corpus, deps)
    service = RetrievalService(vectors, embedder, NoopReranker(), Settings())
    report = await evaluate_answers(
        corpus,
        golden,
        service,
        LLMClient(Settings(llm_backend="offline")),
        slugs,
        config={"llm": "offline", "embedder": "hash"},
    )
    thresholds = tomllib.loads((EVALS_ROOT / "thresholds.toml").read_text())["answers-offline"]
    failures = check_answers(report, thresholds)
    assert failures == [], answers_markdown(report, failures)
    assert report.counts["leaks"] == 0
    assert report.counts["unsafe_autofill"] == 0
