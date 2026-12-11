"""
Live verification end to end: a run snapshots the enabled connectors, the worker's answer graph
calls the real MCP gateway over HTTP with a minted run token, evidence lands on the answer, and
an affirmative answer a failing check contradicts is routed to a human.
"""

from __future__ import annotations

import asyncio
import socket
import uuid
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
import uvicorn
from runkit import auth, make_questionnaire, questions, run_all
from sqlalchemy import select, update

from raas_api.seed import ACME_TENANT_ID
from raas_core import db
from raas_core.models import Answer, ReviewTask, Run, Tenant, ToolCall
from raas_core.settings import get_settings
from raas_mcp.app import create_app as create_gateway
from raas_worker.agent import verify

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("db_engine")]

SUBSCRIPTION = "99999999-8888-7777-6666-555555555555"
DIRECTORY = "11111111-2222-3333-4444-555555555555"
ENCRYPTION = [("CEK-03.1", "Is customer data encrypted at rest in storage?")]


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture
async def gateway(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[str]:
    port = _free_port()
    server = uvicorn.Server(
        uvicorn.Config(
            create_gateway(manage_db=False), host="127.0.0.1", port=port, log_level="warning"
        )
    )
    task = asyncio.create_task(server.serve())
    for _ in range(100):
        if server.started:
            break
        await asyncio.sleep(0.05)
    url = f"http://127.0.0.1:{port}/mcp"
    monkeypatch.setattr(get_settings(), "mcp_gateway_url", url)
    verify.set_verifier(verify.GatewayVerifier())
    try:
        yield url
    finally:
        verify.set_verifier(None)
        server.should_exit = True
        await task


async def _connect_azure(client: httpx.AsyncClient, scenario: str) -> None:
    res = await client.put(
        "/api/v1/connectors/azure",
        headers=auth("mei"),
        json={
            "config": {"directory_id": DIRECTORY, "subscription_id": SUBSCRIPTION},
            "credential": {"auth": "fixture", "scenario": scenario},
        },
    )
    assert res.status_code == 200, res.text


async def _answer(question_id: uuid.UUID) -> Answer:
    async with db.tenant_session(ACME_TENANT_ID) as session:
        return (
            (
                await session.execute(
                    select(Answer)
                    .where(Answer.question_id == question_id)
                    .order_by(Answer.version.desc())
                )
            )
            .scalars()
            .first()
        )  # type: ignore[return-value]


async def _run(run_id: str) -> Run:
    async with db.tenant_session(ACME_TENANT_ID) as session:
        row = await session.get(Run, uuid.UUID(run_id))
        assert row is not None
        return row


async def test_compliant_evidence_is_attached_and_audited(
    drafting_client: httpx.AsyncClient, gateway: str
) -> None:
    await _connect_azure(drafting_client, "compliant")
    qid = await make_questionnaire(questions=ENCRYPTION)
    run = await run_all(drafting_client, qid)
    assert (await _run(run["id"])).connectors == ["azure"]

    [q] = await questions(qid)
    answer = await _answer(q.id)
    assert answer.short_value == "Yes"
    assert [e["ref"] for e in answer.evidence] == ["E1", "E2"]
    assert all(e["tool"] == "get_storage_encryption_summary" for e in answer.evidence)
    assert all(e["passing"] is True for e in answer.evidence)
    assert answer.provenance["live"]["tools"] == ["azure.get_storage_encryption_summary"]
    assert answer.provenance["live"]["errors"] == []
    assert answer.breakdown["live"] == 1.0
    assert "live_contradiction" not in answer.flags

    async with db.tenant_session(ACME_TENANT_ID) as session:
        calls = list(
            (
                await session.execute(
                    select(ToolCall).where(ToolCall.run_id == uuid.UUID(run["id"]))
                )
            ).scalars()
        )
    assert [(c.tool, c.status, c.question_id) for c in calls] == [
        ("azure.get_storage_encryption_summary", "ok", q.id)
    ]


async def test_a_failing_check_routes_the_yes_to_review(
    drafting_client: httpx.AsyncClient, gateway: str
) -> None:
    await _connect_azure(drafting_client, "gaps")
    qid = await make_questionnaire(questions=ENCRYPTION)
    await run_all(drafting_client, qid)
    [q] = await questions(qid)
    assert q.status == "needs_review"
    answer = await _answer(q.id)
    assert "live_contradiction" in answer.flags
    assert [e["passing"] for e in answer.evidence] == [True, False]
    async with db.tenant_session(ACME_TENANT_ID) as session:
        task = (
            await session.execute(select(ReviewTask).where(ReviewTask.question_id == q.id))
        ).scalar_one()
    assert "live_contradiction" in task.reason

    # The reviewer sees the evidence through the API.
    res = await drafting_client.get(f"/api/v1/questions/{q.id}/answers", headers=auth("priya"))
    assert res.status_code == 200
    latest: dict[str, Any] = res.json()[-1] if isinstance(res.json(), list) else res.json()
    assert latest["evidence"][1]["passing"] is False


async def test_disabled_connectors_and_tenant_opt_out_skip_verification(
    drafting_client: httpx.AsyncClient, gateway: str
) -> None:
    await _connect_azure(drafting_client, "gaps")
    await drafting_client.patch(
        "/api/v1/connectors/azure", headers=auth("mei"), json={"enabled": False}
    )
    qid = await make_questionnaire(questions=ENCRYPTION)
    run = await run_all(drafting_client, qid)
    assert (await _run(run["id"])).connectors == []
    [q] = await questions(qid)
    assert (await _answer(q.id)).evidence == []

    await drafting_client.patch(
        "/api/v1/connectors/azure", headers=auth("mei"), json={"enabled": True}
    )
    async with db.tenant_session(ACME_TENANT_ID) as session:
        tenant = await session.get(Tenant, ACME_TENANT_ID)
        assert tenant is not None
        original = dict(tenant.settings)
        await session.execute(
            update(Tenant)
            .where(Tenant.id == ACME_TENANT_ID)
            .values(settings={**original, "live_verification": False})
        )
        await session.commit()
    try:
        qid = await make_questionnaire(questions=ENCRYPTION)
        run = await run_all(drafting_client, qid)
        assert (await _run(run["id"])).connectors == []
    finally:
        async with db.tenant_session(ACME_TENANT_ID) as session:
            await session.execute(
                update(Tenant).where(Tenant.id == ACME_TENANT_ID).values(settings=original)
            )
            await session.commit()


async def test_gateway_outage_never_fails_the_question(
    drafting_client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _connect_azure(drafting_client, "gaps")
    monkeypatch.setattr(get_settings(), "mcp_gateway_url", "http://127.0.0.1:1/mcp")
    verify.set_verifier(verify.GatewayVerifier())
    try:
        qid = await make_questionnaire(questions=ENCRYPTION)
        run = await run_all(drafting_client, qid)
        assert (await _run(run["id"])).connectors == ["azure"]
    finally:
        verify.set_verifier(None)
    [q] = await questions(qid)
    assert q.status in ("ready", "needs_review")
    answer = await _answer(q.id)
    assert answer.evidence == []
    assert answer.provenance["live"]["errors"][0].startswith("gateway unavailable")
