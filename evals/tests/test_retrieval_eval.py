"""
The retrieval evaluation, end to end, as the CI smoke: the corpus goes through the real ingest
pipeline into Postgres (RLS) and Qdrant, every golden question runs through RetrievalService,
and the keyless "hash" profile thresholds must hold. Uses the server Qdrant when
RAAS_TEST_QDRANT_URL is set, otherwise the in-process one.
"""

from __future__ import annotations

import os
import tomllib
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from sqlalchemy import func, select

from raas_core import db
from raas_core.embeddings import HashEmbedder
from raas_core.models import Document
from raas_core.retrieval.rerank import NoopReranker
from raas_core.retrieval.service import RetrievalService
from raas_core.retrieval.vectorstore import VectorStore, create_vector_store
from raas_core.settings import Settings
from raas_core.storage import LocalBlobStore
from raas_evals.golden import EVALS_ROOT, load_corpus, load_golden
from raas_evals.retrieval import check, evaluate, index_corpus, tenant_id_for, to_markdown
from raas_worker.ingest.pipeline import IngestDeps
from raas_worker.ingest.scanning import NoopScanner

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("db_engine")]

DIM = 1536  # the CLI default (settings.embedding_dim), so CI scores match local runs


@pytest.fixture
async def vectors() -> AsyncIterator[VectorStore]:
    url = os.environ.get("RAAS_TEST_QDRANT_URL") or ":memory:"
    store = create_vector_store(
        Settings(qdrant_url=url, embedding_dim=DIM, qdrant_collection_prefix="test_eval_")
    )
    yield await store.ready()
    if url != ":memory:":
        await store.client.delete_collection(store.collection)
    await store.close()


async def test_retrieval_eval_meets_the_hash_profile(vectors: VectorStore, tmp_path: Path) -> None:
    corpus, questions = load_corpus(), load_golden()
    embedder = HashEmbedder(DIM)
    deps = IngestDeps(LocalBlobStore(tmp_path), NoopScanner(), embedder, vectors)
    slugs = await index_corpus(corpus, deps)
    assert sorted(slugs.values()) == sorted(d.slug for d in corpus.documents)

    service = RetrievalService(vectors, embedder, NoopReranker(), Settings())
    report = await evaluate(corpus, questions, service, slugs, config={"embedder": "hash"})
    thresholds = tomllib.loads((EVALS_ROOT / "thresholds.toml").read_text())["hash"]
    failures = check(report, thresholds)
    assert failures == [], to_markdown(report, failures)
    assert report.probes == {"count": 10, "leaks": 0, "leaked": {}}

    # Re-indexing replaces the tenant's documents instead of piling up copies.
    await index_corpus(corpus, deps)
    async with db.tenant_session(tenant_id_for(corpus)) as session:
        count = (await session.execute(select(func.count()).select_from(Document))).scalar_one()
    assert count == len(corpus.documents)
