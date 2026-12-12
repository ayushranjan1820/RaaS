"""
Spend controls end to end:
- a run whose budget is spent stops as a whole (Phase 3 exit criterion "the budget cap stops a
  run"), whether our ledger or LiteLLM's team cap says so;
- each tenant gets its own LiteLLM team and derived virtual key, and drafting uses that key.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
import respx
from pydantic import BaseModel, SecretStr
from runkit import answer_jobs, auth, make_questionnaire, questions, work
from sqlalchemy import update

from raas_api.seed import ACME_TENANT_ID
from raas_core import db
from raas_core.llm import client as llm
from raas_core.llm import teams
from raas_core.llm.caller import Caller, current_caller
from raas_core.llm.client import BudgetExceededError, LLMClient, LLMResult
from raas_core.llm.task import Task
from raas_core.models import Run, Tenant
from raas_core.settings import Settings, get_settings
from raas_worker.agent import tasks as agent_tasks

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("db_engine")]

LITELLM = "http://litellm.test"
THREE = [
    ("A-1", "Is customer data encrypted at rest?"),
    ("A-2", "Do you operate a public bug bounty program?"),
    ("A-3", "Do you rotate encryption keys annually?"),
]


class _Spent(LLMClient):
    """Every model call hits the cap (as LiteLLM's team budget or our ledger would)."""

    async def run[I: BaseModel, O: BaseModel](
        self, task: Task[I, O], inp: I, **kwargs: Any
    ) -> LLMResult[O]:
        raise BudgetExceededError("spend cap reached")


class _Recording(LLMClient):
    """Offline drafting that records which caller each model call was made for."""

    def __init__(self) -> None:
        super().__init__(Settings(llm_backend="offline"))
        self.callers: list[Caller | None] = []

    async def run[I: BaseModel, O: BaseModel](
        self, task: Task[I, O], inp: I, **kwargs: Any
    ) -> LLMResult[O]:
        self.callers.append(current_caller())
        return await super().run(task, inp, **kwargs)


async def _start(client: httpx.AsyncClient, qid: uuid.UUID) -> dict[str, Any]:
    res = await client.post(f"/api/v1/questionnaires/{qid}/runs", headers=auth("priya"), json={})
    assert res.status_code == 201, res.text
    run: dict[str, Any] = res.json()
    return run


async def test_a_spent_budget_stops_the_whole_run(drafting_client: httpx.AsyncClient) -> None:
    qid = await make_questionnaire(questions=THREE)
    run = await _start(drafting_client, qid)
    jobs = await answer_jobs(run["id"])
    assert len(jobs) == 3

    llm.set_llm_client(_Spent(Settings(llm_backend="offline")))
    try:
        context = SimpleNamespace(job=SimpleNamespace(attempts=0))
        first = jobs[0]
        outcome = await agent_tasks.answer_question.func(  # type: ignore[attr-defined]
            context, first["tenant_id"], first["run_id"], first["question_id"]
        )
    finally:
        llm.set_llm_client(LLMClient(Settings(llm_backend="offline")))
    assert outcome == "failed"

    async with db.tenant_session(ACME_TENANT_ID) as session:
        row = await session.get(Run, uuid.UUID(run["id"]))
        assert row is not None
        assert row.status == "failed"
        assert row.error is not None
        assert row.error.startswith("Budget reached")
    statuses = {q.ref: q.status for q in await questions(qid)}
    assert statuses == {"A-1": "failed", "A-2": "pending", "A-3": "pending"}

    # The remaining queued jobs skip instead of failing one by one.
    assert [await work(job) for job in jobs[1:]] == ["run_closed", "run_closed"]

    res = await drafting_client.get(f"/api/v1/runs/{run['id']}", headers=auth("priya"))
    assert res.json()["status"] == "failed"


@pytest.fixture
def litellm(monkeypatch: pytest.MonkeyPatch) -> Iterator[respx.MockRouter]:
    settings = get_settings()
    monkeypatch.setattr(settings, "litellm_base_url", LITELLM)
    monkeypatch.setattr(settings, "litellm_master_key", SecretStr("sk-master-test"))
    monkeypatch.setattr(settings, "litellm_key_secret", SecretStr("derivation-secret-for-tests"))
    with respx.mock(assert_all_called=False) as router:
        router.get(f"{LITELLM}/team/info", name="team_info").respond(404)
        router.post(f"{LITELLM}/team/new", name="team_new").respond(json={"team_id": "x"})
        router.post(f"{LITELLM}/team/update", name="team_update").respond(json={})
        router.get(f"{LITELLM}/key/info", name="key_info").respond(404)
        router.post(f"{LITELLM}/key/generate", name="key_new").respond(json={"key": "hidden"})
        router.post(f"{LITELLM}/key/delete", name="key_delete").respond(json={})
        yield router


async def _reset_team() -> None:
    async with db.tenant_session(ACME_TENANT_ID) as session, session.begin():
        await session.execute(
            update(Tenant)
            .where(Tenant.id == ACME_TENANT_ID)
            .values(litellm_team_id=None, litellm_key_version=0)
        )


async def test_tenant_team_provisioning_rotation_and_use(
    drafting_client: httpx.AsyncClient, litellm: respx.MockRouter
) -> None:
    import json

    try:
        res = await drafting_client.get("/api/v1/tenant/llm-team", headers=auth("mei"))
        assert res.json() == {
            "enabled": True,
            "provisioned": False,
            "team_id": None,
            "key_version": 0,
            "max_budget_usd": None,
            "spend_usd": None,
            "budget_duration": None,
        }
        assert (
            await drafting_client.post("/api/v1/tenant/llm-team", headers=auth("priya"))
        ).status_code == 403

        res = await drafting_client.post("/api/v1/tenant/llm-team", headers=auth("mei"))
        assert res.status_code == 200, res.text
        team_id = f"raas-{ACME_TENANT_ID}"
        assert res.json()["provisioned"] is True
        assert res.json()["team_id"] == team_id
        assert res.json()["key_version"] == 1
        new_team = json.loads(litellm.routes["team_new"].calls.last.request.content)
        assert new_team["team_id"] == team_id
        assert new_team["max_budget"] == get_settings().litellm_team_budget_usd
        assert litellm.routes["team_new"].calls.last.request.headers["Authorization"] == (
            "Bearer sk-master-test"
        )
        key_v1 = teams.tenant_key(get_settings(), ACME_TENANT_ID, 1)
        generated = json.loads(litellm.routes["key_new"].calls.last.request.content)
        assert generated["key"] == key_v1.get_secret_value()
        assert generated["team_id"] == team_id
        assert key_v1.get_secret_value() not in res.text  # the key is never returned

        # Re-provisioning is idempotent: the team is updated, an existing key is kept.
        litellm.routes["team_info"].respond(
            json={"team_info": {"max_budget": 1000.0, "spend": 12.5, "budget_duration": "30d"}}
        )
        litellm.routes["key_info"].respond(json={"info": {}})
        res = await drafting_client.post("/api/v1/tenant/llm-team", headers=auth("mei"))
        assert res.json()["spend_usd"] == 12.5
        assert litellm.routes["team_update"].called
        assert litellm.routes["key_new"].call_count == 1

        # Drafting runs with the tenant's own key and tags.
        recorder = _Recording()
        llm.set_llm_client(recorder)
        try:
            qid = await make_questionnaire(questions=THREE[:1])
            run = await _start(drafting_client, qid)
            for job in await answer_jobs(run["id"]):
                await work(job)
        finally:
            llm.set_llm_client(LLMClient(Settings(llm_backend="offline")))
        assert recorder.callers
        caller = recorder.callers[0]
        assert caller is not None
        assert caller.api_key is not None
        assert caller.api_key.get_secret_value() == key_v1.get_secret_value()
        assert f"run:{run['id']}" in caller.tags()
        assert any(tag.startswith("question:") for tag in caller.tags())

        # Rotation registers v2 and deletes v1.
        litellm.routes["key_info"].respond(404)
        res = await drafting_client.post("/api/v1/tenant/llm-team/rotate", headers=auth("mei"))
        assert res.status_code == 200, res.text
        assert res.json()["key_version"] == 2
        deleted = json.loads(litellm.routes["key_delete"].calls.last.request.content)
        assert deleted == {"keys": [key_v1.get_secret_value()]}
        async with db.tenant_session(ACME_TENANT_ID) as session:
            caller = await teams.load_caller(session, ACME_TENANT_ID)
        assert caller.api_key is not None
        assert caller.api_key.get_secret_value() == (
            teams.tenant_key(get_settings(), ACME_TENANT_ID, 2).get_secret_value()
        )
    finally:
        await _reset_team()


async def test_litellm_outage_and_missing_setup_are_clear(
    drafting_client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    res = await drafting_client.post("/api/v1/tenant/llm-team", headers=auth("mei"))
    assert res.status_code == 409  # no master key configured in tests

    settings = get_settings()
    monkeypatch.setattr(settings, "litellm_base_url", "http://127.0.0.1:1")
    monkeypatch.setattr(settings, "litellm_master_key", SecretStr("sk-master-test"))
    monkeypatch.setattr(settings, "litellm_key_secret", SecretStr("derivation-secret-for-tests"))
    try:
        res = await drafting_client.post("/api/v1/tenant/llm-team", headers=auth("mei"))
        assert res.status_code == 503
        async with db.tenant_session(ACME_TENANT_ID) as session:
            tenant = await session.get(Tenant, ACME_TENANT_ID)
            assert tenant is not None
            assert tenant.litellm_team_id is None
    finally:
        await _reset_team()
