"""Answer library: write-back on approval, reuse in later runs, staleness, ACLs, topic routing."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import httpx
import pytest
from runkit import auth, make_questionnaire, questions, run_all
from sqlalchemy import select, update

from raas_api.seed import ACME_TENANT_ID
from raas_core import db
from raas_core.models import Answer, Document, LibraryAnswer, ReviewTask

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("db_engine")]

ENCRYPTION = [("CEK-03.1", "Is customer data encrypted at rest?")]


async def _approve(client: httpx.AsyncClient, question_id: uuid.UUID, version: int = 1) -> None:
    res = await client.post(
        f"/api/v1/questions/{question_id}/review",
        headers=auth("lucas"),
        json={"action": "approve", "expected_version": version},
    )
    assert res.status_code == 200, res.text


async def _current_answer(question_id: uuid.UUID) -> Answer:
    async with db.tenant_session(ACME_TENANT_ID) as session:
        row = (
            await session.execute(
                select(Answer)
                .where(Answer.question_id == question_id)
                .order_by(Answer.version.desc())
                .limit(1)
            )
        ).scalar_one()
        return row


async def _library() -> list[LibraryAnswer]:
    async with db.tenant_session(ACME_TENANT_ID) as session:
        return list((await session.execute(select(LibraryAnswer))).scalars())


async def test_approved_answer_is_reused_by_the_next_questionnaire(
    drafting_client: httpx.AsyncClient,
) -> None:
    first = await make_questionnaire(questions=ENCRYPTION)
    await run_all(drafting_client, first)
    [q] = await questions(first)
    assert q.status == "ready"
    drafted = await _current_answer(q.id)
    assert drafted.provenance["graph_version"] == "answer-v3"
    await _approve(drafting_client, q.id)

    [entry] = await _library()
    assert entry.status == "active"
    assert entry.version == 1
    assert entry.short_value == "Yes"
    assert entry.classification == 0
    assert entry.acl_groups == ["all"]
    assert len(entry.sources) == 1
    assert entry.source_question_id == q.id

    # Approving the same answer again (e.g. another questionnaire) does not bump the version.
    second = await make_questionnaire(questions=[("X-1", "  IS customer data encrypted at rest")])
    await run_all(drafting_client, second)
    [reused] = await questions(second)
    assert reused.status == "ready"
    answer = await _current_answer(reused.id)
    assert answer.source == "library"
    assert answer.answer_text == drafted.answer_text
    assert answer.provenance["library_id"] == str(entry.id)
    assert answer.provenance["calls"] == []
    assert float(answer.confidence or 0) >= 0.9
    await _approve(drafting_client, reused.id)
    [entry] = await _library()
    assert entry.version == 1

    # Viewers see it through the API; curators can archive it, viewers cannot.
    res = await drafting_client.get("/api/v1/library/answers", headers=auth("ana"))
    assert res.status_code == 200, res.text
    page = res.json()
    assert page["total"] == 1
    assert page["items"][0]["classification"] == "public"
    res = await drafting_client.get(
        "/api/v1/library/answers", params={"q": "ENCRYPTED"}, headers=auth("ana")
    )
    assert res.json()["total"] == 1
    res = await drafting_client.delete(f"/api/v1/library/answers/{entry.id}", headers=auth("ana"))
    assert res.status_code == 403
    res = await drafting_client.delete(f"/api/v1/library/answers/{entry.id}", headers=auth("priya"))
    assert res.status_code == 200, res.text
    assert res.json()["status"] == "archived"

    # An archived entry is not reused: the third questionnaire is drafted afresh.
    third = await make_questionnaire(questions=ENCRYPTION)
    await run_all(drafting_client, third)
    [fresh] = await questions(third)
    assert (await _current_answer(fresh.id)).source == "draft"


async def test_changed_source_marks_the_entry_stale(drafting_client: httpx.AsyncClient) -> None:
    first = await make_questionnaire(questions=ENCRYPTION)
    await run_all(drafting_client, first)
    [q] = await questions(first)
    await _approve(drafting_client, q.id)
    [entry] = await _library()
    doc_id = uuid.UUID(entry.sources[0]["document_id"])

    # A new version of the source document supersedes the cited chunk.
    async with db.tenant_session(ACME_TENANT_ID) as session, session.begin():
        await session.execute(update(Document).where(Document.id == doc_id).values(version=2))

    second = await make_questionnaire(questions=ENCRYPTION)
    await run_all(drafting_client, second)
    [again] = await questions(second)
    assert (await _current_answer(again.id)).source == "draft"
    [entry] = await _library()
    assert entry.status == "stale"


async def test_rejecting_a_reused_answer_retires_it(drafting_client: httpx.AsyncClient) -> None:
    first = await make_questionnaire(questions=ENCRYPTION)
    await run_all(drafting_client, first)
    [q] = await questions(first)
    await _approve(drafting_client, q.id)
    second = await make_questionnaire(questions=ENCRYPTION)
    await run_all(drafting_client, second)
    [reused] = await questions(second)
    res = await drafting_client.post(
        f"/api/v1/questions/{reused.id}/review",
        headers=auth("lucas"),
        json={"action": "reject", "expected_version": 1, "note": "Out of date"},
    )
    assert res.status_code == 200, res.text
    [entry] = await _library()
    assert entry.status == "stale"


async def test_library_respects_disclosure_and_groups(drafting_client: httpx.AsyncClient) -> None:
    now = datetime.now(UTC)
    yes_no = {"type": "yes_no", "allowed_values": ["Yes", "No", "NA"]}
    from raas_core.library import library_key

    async with db.tenant_session(ACME_TENANT_ID) as session, session.begin():
        session.add(
            LibraryAnswer(
                tenant_id=ACME_TENANT_ID,
                key=library_key("Do you run red team exercises?", yes_no),
                question="Do you run red team exercises?",
                answer_format=yes_no,
                short_value="Yes",
                answer_text="Annual red team exercise.",
                citations=[],
                sources=[],
                classification=3,
                acl_groups=["security"],
                status="active",
                version=1,
                approved_at=now,
            )
        )

    # A viewer outside the "security" group cannot see it; a curator can.
    res = await drafting_client.get("/api/v1/library/answers", headers=auth("ana"))
    assert res.json()["total"] == 0
    res = await drafting_client.get("/api/v1/library/answers", headers=auth("priya"))
    assert res.json()["total"] == 1
    entry_id = res.json()["items"][0]["id"]
    res = await drafting_client.get(f"/api/v1/library/answers/{entry_id}", headers=auth("ana"))
    assert res.status_code == 404

    # A questionnaire at a lower disclosure level does not reuse a restricted answer.
    qid = await make_questionnaire(questions=[("RT-1", "Do you run red team exercises?")])
    await run_all(drafting_client, qid)
    [q] = await questions(qid)
    assert (await _current_answer(q.id)).source == "draft"


async def test_skills_set_topic_and_route_review_to_the_owner(
    drafting_client: httpx.AsyncClient,
) -> None:
    qid = await make_questionnaire(
        questions=[("DSP-10.1", "Do you sign a data processing agreement (DPA) with customers?")]
    )
    await run_all(drafting_client, qid)
    [q] = await questions(qid)
    assert q.topic == "Privacy"
    answer = await _current_answer(q.id)
    assert answer.provenance["skills"] == ["gdpr-privacy"]
    assert q.status == "needs_review"
    async with db.tenant_session(ACME_TENANT_ID) as session:
        [task] = (
            await session.execute(select(ReviewTask).where(ReviewTask.question_id == q.id))
        ).scalars()
    assert task.group_name == "legal"
