"""Helpers for questionnaire integration tests: seed a mapped questionnaire, run it offline."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
from sqlalchemy import select, text

from raas_api.auth import mint_dev_token
from raas_api.seed import ACME_TENANT_ID, subject
from raas_core import db
from raas_core.llm import client as llm
from raas_core.models import Question, Questionnaire
from raas_core.retrieval.service import retrieval_service
from raas_worker.agent import answer

YES_NO = {"type": "yes_no", "allowed_values": ["Yes", "No", "NA"]}
QUESTIONS: list[tuple[str, str]] = [
    ("CEK-03.1", "Is customer data encrypted at rest?"),
    ("CEK-03.2", "  is customer data ENCRYPTED at rest "),
    ("TVM-07.1", "Do you operate a public bug bounty program?"),
]


def auth(handle: str) -> dict[str, str]:
    token = mint_dev_token(
        subject=subject(handle), tenant_id=ACME_TENANT_ID, email=f"{handle}@x.test", name=handle
    )
    return {"Authorization": f"Bearer {token}"}


async def make_questionnaire(
    *,
    status: str = "ready",
    questions: list[tuple[str, str]] | None = None,
    blob_key: str | None = None,
    fmt: str = "xlsx",
    narrative: bool = True,
) -> uuid.UUID:
    qid = uuid.uuid4()
    items = questions or QUESTIONS
    async with db.tenant_session(ACME_TENANT_ID) as session, session.begin():
        session.add(
            Questionnaire(
                id=qid,
                tenant_id=ACME_TENANT_ID,
                name="Globex CAIQ",
                customer="Globex",
                disclosure_level=1,
                format=fmt,
                filename=f"caiq.{fmt}",
                mime="application/octet-stream",
                size_bytes=1,
                sha256="0" * 64,
                blob_key=blob_key or f"tenants/{ACME_TENANT_ID}/questionnaires/{qid}/original",
                status=status,
                structure_confirmed=True,
                question_count=len(items),
            )
        )
        await session.flush()
        for i, (ref, question) in enumerate(items, start=1):
            row = i + 3
            session.add(
                Question(
                    tenant_id=ACME_TENANT_ID,
                    questionnaire_id=qid,
                    ordinal=i,
                    ref=ref,
                    text=question,
                    locator={
                        "sheet": "CAIQv4.0.3",
                        "row": row,
                        "question_cell": f"B{row}",
                        "answer_cell": f"C{row}",
                        "narrative_cell": f"E{row}" if narrative else None,
                    },
                    answer_format=YES_NO,
                )
            )
    return qid


async def answer_jobs(run_id: str | None = None) -> list[dict[str, Any]]:
    async with db.unscoped_session() as session:
        rows = await session.execute(
            text(
                "SELECT args FROM procrastinate_jobs WHERE task_name = 'run.answer_question' "
                "ORDER BY id"
            )
        )
        jobs = [r.args for r in rows]
    return [j for j in jobs if run_id is None or j["run_id"] == run_id]


async def work(job: dict[str, Any]) -> str:
    return await answer.answer_question(
        llm.llm_client(),
        retrieval_service(),
        uuid.UUID(job["tenant_id"]),
        uuid.UUID(job["run_id"]),
        uuid.UUID(job["question_id"]),
    )


async def run_all(client: httpx.AsyncClient, qid: uuid.UUID, **body: Any) -> dict[str, Any]:
    res = await client.post(f"/api/v1/questionnaires/{qid}/runs", headers=auth("priya"), json=body)
    assert res.status_code == 201, res.text
    run: dict[str, Any] = res.json()
    for job in await answer_jobs(run["id"]):
        await work(job)
    return run


async def questions(qid: uuid.UUID) -> list[Question]:
    async with db.tenant_session(ACME_TENANT_ID) as session:
        rows = await session.execute(
            select(Question).where(Question.questionnaire_id == qid).order_by(Question.ordinal)
        )
        return list(rows.scalars())
