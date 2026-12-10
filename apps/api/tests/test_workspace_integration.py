"""End-to-end API tests against real Postgres: auth → tenant context → RLS → audit."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator

import httpx
import pytest
from sqlalchemy import select

from raas_api.auth import mint_dev_token
from raas_api.main import create_app
from raas_api.seed import ACME_TENANT_ID, _seed, subject
from raas_core import db
from raas_core.models import AuditEvent, Membership, Tenant, User

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("db_engine")]


def _auth(sub: str, tenant: uuid.UUID = ACME_TENANT_ID) -> dict[str, str]:
    token = mint_dev_token(subject=sub, tenant_id=tenant, email=f"{sub}@example.test", name=sub)
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
async def client() -> AsyncIterator[httpx.AsyncClient]:
    async with db.tenant_session(ACME_TENANT_ID) as session:
        await _seed(session)
    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


async def test_me_returns_the_member_and_their_role(client: httpx.AsyncClient) -> None:
    res = await client.get("/api/v1/me", headers=_auth(subject("priya")))
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["role"] == "knowledge_manager"
    assert body["tenant_name"] == "Acme Cloud"


async def test_unknown_user_is_forbidden(client: httpx.AsyncClient) -> None:
    res = await client.get("/api/v1/me", headers=_auth("dev|nobody"))
    assert res.status_code == 403


async def test_member_of_another_tenant_cannot_enter_this_one(client: httpx.AsyncClient) -> None:
    other = uuid.uuid4()
    async with db.tenant_session(other) as session:
        session.add(Tenant(id=other, slug=f"other-{other.hex[:8]}", name="Other Co"))
        user = User(
            keycloak_sub=f"dev|other-{other.hex[:8]}", email="o@example.test", display_name="O"
        )
        session.add(user)
        await session.flush()
        session.add(Membership(tenant_id=other, user_id=user.id, role="admin"))
        await session.commit()
        sub = user.keycloak_sub
    # Valid identity, but the token names Acme: membership lookup runs under Acme's RLS scope.
    res = await client.get("/api/v1/me", headers=_auth(sub, ACME_TENANT_ID))
    assert res.status_code == 403
    res = await client.get("/api/v1/tenant", headers=_auth(sub, other))
    assert res.status_code == 200
    assert res.json()["name"] == "Other Co"


async def test_tenant_settings_are_admin_only_and_audited(client: httpx.AsyncClient) -> None:
    current = (await client.get("/api/v1/tenant", headers=_auth(subject("mei")))).json()["settings"]
    update = {**current, "confidence_threshold": 0.92}

    res = await client.put("/api/v1/tenant/settings", json=update, headers=_auth(subject("daniel")))
    assert res.status_code == 403

    res = await client.put("/api/v1/tenant/settings", json=update, headers=_auth(subject("mei")))
    assert res.status_code == 200, res.text
    assert res.json()["confidence_threshold"] == 0.92

    async with db.tenant_session(ACME_TENANT_ID) as session:
        actions = (
            (
                await session.execute(
                    select(AuditEvent.action).where(AuditEvent.action == "tenant.settings.updated")
                )
            )
            .scalars()
            .all()
        )
    assert actions


async def test_auto_approve_cannot_be_enabled_before_calibration(client: httpx.AsyncClient) -> None:
    current = (await client.get("/api/v1/tenant", headers=_auth(subject("mei")))).json()["settings"]
    res = await client.put(
        "/api/v1/tenant/settings",
        json={**current, "auto_approve": True},
        headers=_auth(subject("mei")),
    )
    assert res.status_code == 409


async def test_settings_validation_errors_are_problem_json(client: httpx.AsyncClient) -> None:
    res = await client.put(
        "/api/v1/tenant/settings", json={"confidence_threshold": 2}, headers=_auth(subject("mei"))
    )
    assert res.status_code == 422
    assert res.headers["content-type"].startswith("application/problem+json")
    assert res.json()["errors"]
