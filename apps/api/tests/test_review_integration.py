"""Review queue, version-guarded actions, bulk approval and the SSE event stream."""

from __future__ import annotations

import json
import uuid

import httpx
import pytest
from runkit import auth, make_questionnaire, questions, run_all
from sqlalchemy import select

from raas_api.seed import ACME_TENANT_ID
from raas_core import db
from raas_core.models import Answer, AuditEvent, Questionnaire, ReviewTask

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("db_engine")]


async def _review(
    client: httpx.AsyncClient, question_id: uuid.UUID, who: str = "lucas", **body: object
) -> httpx.Response:
    return await client.post(
        f"/api/v1/questions/{question_id}/review", headers=auth(who), json=body
    )


async def _status(qid: uuid.UUID) -> str:
    async with db.tenant_session(ACME_TENANT_ID) as session:
        q = await session.get(Questionnaire, qid)
        assert q is not None
        return q.status


async def test_review_queue_lists_routed_answers(drafting_client: httpx.AsyncClient) -> None:
    qid = await make_questionnaire()
    await run_all(drafting_client, qid)
    res = await drafting_client.get("/api/v1/review-tasks", headers=auth("ana"))
    assert res.status_code == 200, res.text
    [task] = res.json()
    assert task["question_ref"] == "TVM-07.1"
    assert task["questionnaire_name"] == "Globex CAIQ"
    assert task["answer_format"]["allowed_values"] == ["Yes", "No", "NA"]
    assert "insufficient_evidence" in task["reason"]
    assert task["answer"]["version"] == 1
    assert task["answer"]["citations"] == 0

    # The grid's question list carries each question's current answer.
    res = await drafting_client.get(f"/api/v1/questionnaires/{qid}/questions", headers=auth("ana"))
    first = res.json()[0]
    assert first["answer"]["short_value"] == "Yes"
    assert first["answer"]["valid_citations"] == 1


async def test_approve_edit_reject_skip_and_completion(drafting_client: httpx.AsyncClient) -> None:
    qid = await make_questionnaire()
    await run_all(drafting_client, qid)
    q1, q2, q3 = await questions(qid)

    res = await _review(drafting_client, q1.id, action="approve", expected_version=1)
    assert res.status_code == 200, res.text
    assert res.json()["status"] == "approved"

    # A reviewer on a stale version gets a conflict, never a silent overwrite.
    res = await _review(drafting_client, q3.id, action="approve", expected_version=0)
    assert res.status_code == 409
    # Rejecting needs a reason.
    res = await _review(drafting_client, q3.id, action="reject", expected_version=1)
    assert res.status_code == 422
    res = await _review(
        drafting_client, q3.id, action="reject", expected_version=1, note="We do have one."
    )
    assert res.json()["status"] == "rejected"

    # An edit writes a new human version, validates the short value and approves it.
    bad = await _review(
        drafting_client,
        q3.id,
        action="edit",
        expected_version=1,
        short_value="Maybe",
        answer_text="We run a private program.",
    )
    assert bad.status_code == 422
    assert "allowed values" in bad.json()["detail"]
    res = await _review(
        drafting_client,
        q3.id,
        action="edit",
        expected_version=1,
        short_value="yes",
        answer_text="We run a private bug bounty program with a managed provider.",
    )
    assert res.status_code == 200, res.text
    assert (res.json()["status"], res.json()["answer_version"]) == ("approved", 2)
    assert res.json()["questionnaire_status"] == "in_review"

    res = await _review(drafting_client, q2.id, action="skip", expected_version=1)
    assert res.json()["questionnaire_status"] == "completed"
    assert await _status(qid) == "completed"

    async with db.tenant_session(ACME_TENANT_ID) as session:
        edited = (
            await session.execute(
                select(Answer).where(Answer.question_id == q3.id, Answer.version == 2)
            )
        ).scalar_one()
        assert (edited.source, edited.short_value) == ("human", "Yes")
        assert edited.flags == ["human_edited"]
        tasks = (
            (await session.execute(select(ReviewTask).where(ReviewTask.question_id == q3.id)))
            .scalars()
            .all()
        )
        assert [(t.status, t.resolution) for t in tasks] == [("resolved", "reject")]
        actions = (
            (
                await session.execute(
                    select(AuditEvent.action).where(AuditEvent.action.like("answer.%"))
                )
            )
            .scalars()
            .all()
        )
        assert set(actions) >= {"answer.approve", "answer.reject", "answer.edit", "answer.skip"}

    # Reopening an approved answer (reject) takes the questionnaire back to review.
    res = await _review(
        drafting_client, q1.id, action="reject", expected_version=1, note="Out of date."
    )
    assert res.json()["questionnaire_status"] == "in_review"


async def test_viewers_cannot_review_and_drafting_questions_are_locked(
    drafting_client: httpx.AsyncClient,
) -> None:
    qid = await make_questionnaire()
    await run_all(drafting_client, qid)
    q1 = (await questions(qid))[0]
    assert (
        await _review(drafting_client, q1.id, who="ana", action="approve", expected_version=1)
    ).status_code == 403
    async with db.tenant_session(ACME_TENANT_ID) as session, session.begin():
        row = await session.get(type(q1), q1.id)
        assert row is not None
        row.status = "drafting"
    res = await _review(drafting_client, q1.id, action="approve", expected_version=1)
    assert res.status_code == 409
    assert "being drafted" in res.json()["detail"]
    assert (
        await _review(drafting_client, uuid.uuid4(), action="approve", expected_version=1)
    ).status_code == 404


async def test_bulk_approve_reports_conflicts(drafting_client: httpx.AsyncClient) -> None:
    qid = await make_questionnaire()
    await run_all(drafting_client, qid)
    q1, q2, q3 = await questions(qid)
    res = await drafting_client.post(
        f"/api/v1/questionnaires/{qid}/approve",
        headers=auth("priya"),
        json={
            "items": [
                {"question_id": str(q1.id), "expected_version": 1},
                {"question_id": str(q2.id), "expected_version": 2},
                {"question_id": str(q3.id), "expected_version": 1},
            ]
        },
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["approved"] == [str(q1.id), str(q3.id)]
    assert [c["question_id"] for c in body["conflicts"]] == [str(q2.id)]
    assert body["questionnaire_status"] == "in_review"
    assert [q.status for q in await questions(qid)] == ["approved", "ready", "approved"]


async def test_event_stream_replays_from_last_event_id(
    drafting_client: httpx.AsyncClient,
) -> None:
    qid = await make_questionnaire()
    await run_all(drafting_client, qid)
    url = f"/api/v1/questionnaires/{qid}/events?follow=false"
    res = await drafting_client.get(url, headers=auth("ana"))
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("text/event-stream")
    frames = [f for f in res.text.split("\n\n") if f.startswith("id: ")]
    types = [f.split("\n")[1].removeprefix("event: ") for f in frames]
    assert types[0] == "run_started"
    assert types[-1] == "run_finished"
    ids = [int(f.split("\n")[0].removeprefix("id: ")) for f in frames]
    assert ids == sorted(ids)
    data = json.loads(frames[0].split("\n")[2].removeprefix("data: "))
    assert data["payload"]["total"] == 3

    resumed = await drafting_client.get(url, headers={**auth("ana"), "Last-Event-ID": str(ids[-2])})
    again = [f for f in resumed.text.split("\n\n") if f.startswith("id: ")]
    assert [int(f.split("\n")[0].removeprefix("id: ")) for f in again] == [ids[-1]]

    other = await drafting_client.get(
        f"/api/v1/questionnaires/{uuid.uuid4()}/events?follow=false", headers=auth("ana")
    )
    assert other.status_code == 404
