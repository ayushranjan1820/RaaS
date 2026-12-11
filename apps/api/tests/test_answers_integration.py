"""Answer preview: retrieval scope, verified citations, ledger-backed daily budget."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from decimal import Decimal
from typing import Any

import httpx
import pytest
from sqlalchemy import select, text

from raas_api.auth import mint_dev_token
from raas_api.main import create_app
from raas_api.seed import ACME_TENANT_ID, _seed, subject
from raas_core import db, embeddings
from raas_core.embeddings import HashEmbedder
from raas_core.llm import client as llm
from raas_core.llm.budget import LedgerBudget
from raas_core.llm.client import Attempt, BudgetExceededError, CallRecord
from raas_core.llm.providers import Usage
from raas_core.models import UsageLedger
from raas_core.retrieval import rerank, vectorstore
from raas_core.retrieval.vectorstore import VectorStore, create_vector_store
from raas_core.settings import Settings, get_settings

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("db_engine")]

AES = "Customer data is encrypted at rest using AES-256 with keys held in Azure Key Vault."
LEGAL = "Customer data is encrypted at rest; legal hold keys are escrowed with outside counsel."


def _auth(handle: str) -> dict[str, str]:
    token = mint_dev_token(
        subject=subject(handle), tenant_id=ACME_TENANT_ID, email=f"{handle}@x.test", name=handle
    )
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
async def vectors() -> AsyncIterator[VectorStore]:
    async with db.tenant_session(ACME_TENANT_ID) as session:
        await _seed(session)
        await session.execute(text("DELETE FROM documents"))
        await session.commit()
    dim = get_settings().embedding_dim
    store = await create_vector_store(Settings(qdrant_url=":memory:", embedding_dim=dim)).ready()
    vectorstore.set_vector_store(store)
    embeddings.set_embedder(HashEmbedder(dim))
    rerank.set_reranker(rerank.NoopReranker())
    llm.set_llm_client(llm.LLMClient(Settings(llm_backend="offline")))
    yield store
    vectorstore.set_vector_store(None)
    embeddings.set_embedder(None)
    rerank.set_reranker(None)
    llm.set_llm_client(None)
    await store.close()


@pytest.fixture
async def client(vectors: VectorStore, index_chunks: Any) -> AsyncIterator[httpx.AsyncClient]:
    await index_chunks(vectors, ACME_TENANT_ID, [AES], title="Crypto", groups=("all",))
    await index_chunks(
        vectors, ACME_TENANT_ID, [LEGAL], title="Legal memo", groups=("legal",), classification=3
    )
    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


async def test_preview_returns_verified_citations(client: httpx.AsyncClient) -> None:
    res = await client.post(
        "/api/v1/answer-preview",
        json={"question": "Is customer data encrypted at rest using AES-256?"},
        headers=_auth("priya"),
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["short_value"] == "Yes"
    assert body["insufficient_evidence"] is False
    [citation] = body["citations"]
    assert citation["valid"] is True
    assert citation["reason"] == "ok"
    assert citation["document_title"] == "Crypto"
    assert citation["span"] == [0, len(AES)]
    assert body["usage"]["model"] == "offline-extractive"
    # External (default): the restricted legal memo is never a candidate.
    assert {p["document_title"] for p in body["passages"]} == {"Crypto"}


async def test_preview_abstains_without_evidence(client: httpx.AsyncClient) -> None:
    res = await client.post(
        "/api/v1/answer-preview",
        json={"question": "Do you operate a public bug bounty programme?"},
        headers=_auth("ana"),
    )
    body = res.json()
    assert body["insufficient_evidence"] is True
    assert body["citations"] == []
    assert "insufficient_evidence" in body["flags"]


async def test_preview_validates_format(client: httpx.AsyncClient) -> None:
    res = await client.post(
        "/api/v1/answer-preview",
        json={"question": "Which cloud?", "answer_format": "enum"},
        headers=_auth("ana"),
    )
    assert res.status_code == 422


async def test_ledger_budget_records_and_stops(vectors: VectorStore) -> None:
    run = uuid.uuid4()
    budget = LedgerBudget(ACME_TENANT_ID, Decimal("0.05"), run_id=run)
    attempt = Attempt("anthropic", "claude-opus-5-5", "ok", Usage(1000, 500), Decimal("0.03"), 9)
    await budget.check(Decimal("0.04"))
    await budget.record(CallRecord("draft_answer", "drafter", attempt))
    with pytest.raises(BudgetExceededError):
        await budget.check(Decimal("0.03"))
    await budget.check(Decimal("0.02"))
    async with db.tenant_session(ACME_TENANT_ID) as session:
        row = (await session.execute(select(UsageLedger).where(UsageLedger.run_id == run))).one()[0]
    assert row.kind == "actual"
    assert row.tokens_in == 1000
    assert row.tokens_out == 500
    assert row.meta["task"] == "draft_answer"
    assert row.meta["outcome"] == "ok"
