"""
Runs end to end against real Postgres and in-memory Qdrant with the offline models: estimate,
start (reservation, clustering, jobs), the worker's answer task, completion, cancel, retries.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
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
from raas_core.models import (
    Answer,
    Question,
    Questionnaire,
    ReviewTask,
    Run,
    RunEvent,
    UsageLedger,
)
from raas_core.retrieval import rerank, vectorstore
from raas_core.retrieval.service import retrieval_service
from raas_core.retrieval.vectorstore import VectorStore, create_vector_store
from raas_core.settings import Settings, get_settings
from raas_worker.agent import answer

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("db_engine")]

OTHER_TENANT = uuid.UUID("9b0f8a5e-4444-4c4c-8888-000000000004")
AES = "Customer data is encrypted at rest using AES-256 with keys held in Azure Key Vault."
YES_NO = {"type": "yes_no", "allowed_values": ["Yes", "No", "NA"]}
QUESTIONS = [
    ("CEK-03.1", "Is customer data encrypted at rest?"),
    ("CEK-03.2", "  is customer data ENCRYPTED at rest "),  # duplicate of the first
    ("TVM-07.1", "Do you operate a public bug bounty program?"),  # no evidence: abstains
]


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
        await session.execute(text("DELETE FROM questionnaires"))
        await session.commit()
    async with db.unscoped_session() as session:
        await session.execute(text("DELETE FROM procrastinate_jobs"))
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
    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


async def _questionnaire(status: str = "ready") -> uuid.UUID:
    qid = uuid.uuid4()
    async with db.tenant_session(ACME_TENANT_ID) as session, session.begin():
        session.add(
            Questionnaire(
                id=qid,
                tenant_id=ACME_TENANT_ID,
                name="Globex CAIQ",
                customer="Globex",
                disclosure_level=1,
                format="xlsx",
                filename="caiq.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                size_bytes=1,
                sha256="0" * 64,
                blob_key=f"tenants/{ACME_TENANT_ID}/questionnaires/{qid}/original.xlsx",
                status=status,
                structure_confirmed=True,
                question_count=len(QUESTIONS),
            )
        )
        await session.flush()
        for i, (ref, question) in enumerate(QUESTIONS, start=1):
            session.add(
                Question(
                    tenant_id=ACME_TENANT_ID,
                    questionnaire_id=qid,
                    ordinal=i,
                    ref=ref,
                    text=question,
                    locator={"sheet": "S", "row": i + 3, "answer_cell": f"C{i + 3}"},
                    answer_format=YES_NO,
                )
            )
    return qid


async def _jobs() -> list[dict[str, Any]]:
    async with db.unscoped_session() as session:
        rows = await session.execute(
            text(
                "SELECT args FROM procrastinate_jobs WHERE task_name = 'run.answer_question' "
                "ORDER BY id"
            )
        )
        return [r.args for r in rows]


async def _work(job: dict[str, Any]) -> str:
    return await answer.answer_question(
        llm.llm_client(),
        retrieval_service(),
        uuid.UUID(job["tenant_id"]),
        uuid.UUID(job["run_id"]),
        uuid.UUID(job["question_id"]),
    )


async def _questions(qid: uuid.UUID) -> list[Question]:
    async with db.tenant_session(ACME_TENANT_ID) as session:
        rows = await session.execute(
            select(Question).where(Question.questionnaire_id == qid).order_by(Question.ordinal)
        )
        return list(rows.scalars())


async def _start(client: httpx.AsyncClient, qid: uuid.UUID, **body: Any) -> httpx.Response:
    return await client.post(
        f"/api/v1/questionnaires/{qid}/runs", headers=_auth("priya"), json=body
    )


async def test_estimate_counts_unique_questions(client: httpx.AsyncClient) -> None:
    qid = await _questionnaire()
    res = await client.get(f"/api/v1/questionnaires/{qid}/estimate", headers=_auth("ana"))
    assert res.status_code == 200, res.text
    body = res.json()
    assert (body["questions"], body["unique"]) == (3, 2)
    assert body["policy"] == "standard"
    assert body["estimate_usd"] == "0.00"  # the offline backend costs nothing


async def test_full_run_drafts_clusters_routes_and_completes(client: httpx.AsyncClient) -> None:
    qid = await _questionnaire()
    res = await _start(client, qid, budget_usd="5.00")
    assert res.status_code == 201, res.text
    run = res.json()
    assert (run["status"], run["total"], run["completed"]) == ("running", 3, 0)
    run_id = uuid.UUID(run["id"])

    jobs = await _jobs()
    assert len(jobs) == 2  # the duplicate is not drafted separately
    qs = await _questions(qid)
    assert [q.status for q in qs] == ["queued"] * 3
    assert qs[1].cluster_id == qs[0].id
    async with db.tenant_session(ACME_TENANT_ID) as session:
        q = await session.get(Questionnaire, qid)
        assert q is not None
        assert q.status == "running"

    assert sorted([await _work(j) for j in jobs]) == ["needs_review", "ready"]

    qs = await _questions(qid)
    assert [q.status for q in qs] == ["ready", "ready", "needs_review"]
    assert all(q.answer_version == 1 for q in qs)
    async with db.tenant_session(ACME_TENANT_ID) as session:
        answers = {
            a.question_id: a for a in (await session.execute(select(Answer))).scalars().all()
        }
        lead = answers[qs[0].id]
        assert lead.short_value == "Yes"
        assert lead.citations[0]["valid"] is True
        assert lead.provenance["graph_version"] == "answer-v1"
        assert lead.provenance["judge"]["claims"][0]["support"] == "supported"
        assert {c["task"] for c in lead.provenance["calls"]} == {
            "draft_answer",
            "judge_groundedness",
        }
        assert answers[qs[1].id].provenance["copied_from"] == str(qs[0].id)
        abstained = answers[qs[2].id]
        assert abstained.insufficient_evidence
        assert "insufficient_evidence" in abstained.flags

        tasks = (await session.execute(select(ReviewTask))).scalars().all()
        assert [(t.question_id, t.answer_version) for t in tasks] == [(qs[2].id, 1)]
        assert "insufficient_evidence" in tasks[0].reason

        done = await session.get(Run, run_id)
        assert done is not None
        assert (done.status, done.completed, done.failed) == ("completed", 3, 0)
        assert done.finished_at is not None
        questionnaire = await session.get(Questionnaire, qid)
        assert questionnaire is not None
        assert questionnaire.status == "in_review"

        ledger = (
            await session.execute(
                select(UsageLedger.kind, UsageLedger.cost_usd).where(UsageLedger.run_id == run_id)
            )
        ).all()
        kinds = sorted(k for k, _ in ledger)
        assert kinds.count("reservation") == 1
        assert kinds.count("release") == 1  # nothing spent offline: all of it is released

        events = (
            (
                await session.execute(
                    select(RunEvent.type).where(RunEvent.run_id == run_id).order_by(RunEvent.id)
                )
            )
            .scalars()
            .all()
        )
        assert events[0] == "run_started"
        assert events[-1] == "run_finished"
        assert events.count("question_answered") == 3

    # A retried or duplicated job after success changes nothing.
    assert await _work(jobs[0]) == "run_closed"

    res = await client.get(f"/api/v1/questions/{qs[0].id}/answers", headers=_auth("ana"))
    assert res.status_code == 200
    [version] = res.json()
    assert version["version"] == 1
    assert version["confidence"] > 0.9

    res = await client.get(f"/api/v1/runs/{run_id}", headers=_auth("ana"))
    assert res.json()["status"] == "completed"
    assert res.json()["spent_usd"] == "0.000000"


async def test_scopes_and_restarts(client: httpx.AsyncClient) -> None:
    qid = await _questionnaire()
    await _start(client, qid)
    for job in await _jobs():
        await _work(job)
    # Everything has an answer: nothing is left "unanswered".
    res = await _start(client, qid)
    assert res.status_code == 409
    assert "no questions" in res.json()["detail"]
    # "all" redrafts every question that is not approved, as new answer versions.
    async with db.tenant_session(ACME_TENANT_ID) as session, session.begin():
        first = (await _questions(qid))[0]
        row = await session.get(Question, first.id)
        assert row is not None
        row.status = "approved"
    res = await _start(client, qid, scope="all")
    assert res.status_code == 201, res.text
    assert res.json()["total"] == 2
    run2 = res.json()["id"]
    for job in [j for j in await _jobs() if j["run_id"] == run2]:
        await _work(job)
    qs = await _questions(qid)
    assert [q.answer_version for q in qs] == [1, 2, 2]
    assert qs[0].status == "approved"


async def test_start_requires_a_ready_questionnaire_and_editor_role(
    client: httpx.AsyncClient,
) -> None:
    qid = await _questionnaire(status="mapping_review")
    assert (await _start(client, qid)).status_code == 409
    ready = await _questionnaire()
    res = await client.post(f"/api/v1/questionnaires/{ready}/runs", headers=_auth("lucas"), json={})
    assert res.status_code == 403
    res = await _start(client, ready, budget_usd="100000")
    assert res.status_code == 422 or res.status_code == 409
    await _start(client, ready)
    # A second run cannot start while one is running.
    assert (await _start(client, ready)).status_code == 409


async def test_cancel_returns_queued_questions_and_stale_jobs_do_nothing(
    client: httpx.AsyncClient,
) -> None:
    qid = await _questionnaire()
    run = (await _start(client, qid)).json()
    res = await client.post(f"/api/v1/runs/{run['id']}/cancel", headers=_auth("priya"))
    assert res.status_code == 200, res.text
    assert res.json()["status"] == "cancelled"
    assert [q.status for q in await _questions(qid)] == ["pending"] * 3
    async with db.tenant_session(ACME_TENANT_ID) as session:
        q = await session.get(Questionnaire, qid)
        assert q is not None
        assert q.status == "ready"
    for job in await _jobs():
        assert await _work(job) == "run_closed"
    assert (
        await client.post(f"/api/v1/runs/{run['id']}/cancel", headers=_auth("priya"))
    ).status_code == 409
    # The questionnaire can run again, with fresh jobs.
    assert (await _start(client, qid)).status_code == 201


async def test_crashed_attempt_resumes_from_drafting(client: httpx.AsyncClient) -> None:
    qid = await _questionnaire()
    await _start(client, qid)
    jobs = await _jobs()
    lead = uuid.UUID(jobs[0]["question_id"])
    async with db.tenant_session(ACME_TENANT_ID) as session, session.begin():
        row = await session.get(Question, lead)
        assert row is not None
        row.status = "drafting"  # the worker died after claiming the question
    assert await _work(jobs[0]) == "ready"


async def test_failed_questions_count_towards_completion(client: httpx.AsyncClient) -> None:
    qid = await _questionnaire()
    run = (await _start(client, qid)).json()
    jobs = await _jobs()
    run_id = uuid.UUID(run["id"])
    await answer.fail(
        ACME_TENANT_ID, run_id, uuid.UUID(jobs[0]["question_id"]), "Run budget reached"
    )
    await _work(jobs[1])
    qs = await _questions(qid)
    assert [q.status for q in qs] == ["failed", "failed", "needs_review"]
    assert qs[0].error == "Run budget reached"
    async with db.tenant_session(ACME_TENANT_ID) as session:
        done = await session.get(Run, run_id)
        assert done is not None
        assert (done.status, done.completed, done.failed) == ("completed", 1, 2)
    # Failed questions are "unanswered": a new run picks them up.
    res = await _start(client, qid)
    assert res.status_code == 201
    assert res.json()["total"] == 2


async def test_runs_are_tenant_scoped(client: httpx.AsyncClient) -> None:
    qid = await _questionnaire()
    run = (await _start(client, qid)).json()
    async with db.tenant_session(OTHER_TENANT) as session:
        assert await session.get(Run, uuid.UUID(run["id"])) is None
        assert (await session.execute(select(Answer))).first() is None
