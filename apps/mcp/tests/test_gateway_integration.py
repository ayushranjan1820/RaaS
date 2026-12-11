"""
The gateway pipeline against real Postgres (RLS) and the vault.

Includes the CI gate from the gateway LLD: two tenants call the same tool concurrently with
different credentials, and neither ever sees the other's credential, cache entry or result.
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import httpx
import pytest
import respx
from sqlalchemy import select, update

from raas_core import db
from raas_core.models import Connector, Tenant, ToolCall
from raas_core.run_tokens import RunClaims
from raas_core.settings import Settings, get_settings
from raas_core.vault import Owner, create_vault
from raas_mcp.gateway import Gateway, GatewayError

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("db_engine")]

DIRECTORY = "11111111-2222-3333-4444-555555555555"


async def make_tenant(name: str) -> uuid.UUID:
    tenant_id = uuid.uuid4()
    async with db.tenant_session(tenant_id) as session:
        session.add(Tenant(id=tenant_id, slug=f"{name}-{tenant_id.hex[:8]}", name=name))
        await session.commit()
    return tenant_id


async def connect(
    tenant_id: uuid.UUID,
    kind: str,
    secret: dict[str, Any],
    config: dict[str, Any],
    *,
    enabled: bool = True,
) -> Connector:
    row_id = uuid.uuid4()
    sealed = await create_vault().seal(secret, Owner(tenant_id, kind, row_id, 1))
    async with db.tenant_session(tenant_id) as session:
        row = Connector(
            id=row_id,
            tenant_id=tenant_id,
            type=kind,
            auth=secret["auth"],
            config=config,
            credential=sealed,
            credential_version=1,
            enabled=enabled,
        )
        session.add(row)
        await session.commit()
        await session.refresh(row)
        return row


def claims(tenant_id: uuid.UUID, *connectors: str, run_id: uuid.UUID | None = None) -> RunClaims:
    return RunClaims(tenant_id, run_id, frozenset(connectors), "run")


async def calls(tenant_id: uuid.UUID) -> list[ToolCall]:
    async with db.tenant_session(tenant_id) as session:
        return list(
            (await session.execute(select(ToolCall).order_by(ToolCall.created_at))).scalars()
        )


async def test_only_connected_enabled_allowed_tools_are_visible() -> None:
    t = await make_tenant("vis")
    await connect(t, "entra", {"auth": "fixture"}, {"directory_id": DIRECTORY})
    await connect(t, "github", {"auth": "fixture"}, {"org": "acme"}, enabled=False)
    gw = Gateway()
    everything = claims(t, "github", "entra", "azure")
    assert await gw.visible_tools(everything) == {
        "entra.get_mfa_enforcement",
        "entra.list_conditional_access_policies",
        "entra.get_password_policy",
    }
    # A token limited to GitHub sees nothing: GitHub is disabled, Entra is not in the token.
    assert await gw.visible_tools(claims(t, "github")) == set()
    async with db.tenant_session(t) as session:
        await session.execute(
            update(Tenant)
            .where(Tenant.id == t)
            .values(settings={"disabled_tools": ["entra.get_password_policy"]})
        )
        await session.commit()
    assert "entra.get_password_policy" not in await gw.visible_tools(everything)


async def test_call_returns_evidence_caches_and_audits() -> None:
    t = await make_tenant("call")
    run = uuid.uuid4()
    question = uuid.uuid4()
    await connect(t, "entra", {"auth": "fixture", "scenario": "gaps"}, {"directory_id": DIRECTORY})
    gw = Gateway()
    first = await gw.call(
        claims(t, "entra", run_id=run), "entra.get_mfa_enforcement", question_id=question
    )
    assert not first.cached
    assert first.evidence[0].passing is False
    second = await gw.call(claims(t, "entra", run_id=run), "entra.get_mfa_enforcement")
    assert second.cached
    assert second.evidence == first.evidence

    rows = await calls(t)
    assert [(r.status, r.cached) for r in rows] == [("ok", False), ("ok", True)]
    assert rows[0].run_id == run
    assert rows[0].question_id == question
    assert rows[0].result_digest is not None
    assert rows[0].result_digest == rows[1].result_digest
    async with db.tenant_session(t) as session:
        row = (await session.execute(select(Connector))).scalar_one()
    assert row.status == "active"
    assert row.last_checked_at is not None


async def test_rotating_the_credential_misses_the_cache() -> None:
    t = await make_tenant("rotate")
    row = await connect(t, "entra", {"auth": "fixture"}, {"directory_id": DIRECTORY})
    gw = Gateway()
    await gw.call(claims(t, "entra"), "entra.get_mfa_enforcement")
    sealed = await create_vault().seal(
        {"auth": "fixture", "scenario": "gaps"}, Owner(t, "entra", row.id, 2)
    )
    async with db.tenant_session(t) as session:
        await session.execute(
            update(Connector)
            .where(Connector.id == row.id)
            .values(credential=sealed, credential_version=2)
        )
        await session.commit()
    after = await gw.call(claims(t, "entra"), "entra.get_mfa_enforcement")
    assert not after.cached
    assert after.evidence[0].passing is False


async def test_denied_calls_are_refused_and_audited() -> None:
    t = await make_tenant("deny")
    await connect(t, "entra", {"auth": "fixture"}, {"directory_id": DIRECTORY})
    gw = Gateway()
    cases = [
        (claims(t, "github"), "entra.get_mfa_enforcement", {}),  # connector not in token
        (claims(t, "entra", "azure"), "azure.get_policy_compliance", {}),  # not connected
        (claims(t, "entra"), "entra.delete_users", {}),  # no such tool
        (claims(t, "entra"), "entra.get_mfa_enforcement", {"filter": "x"}),  # unknown argument
    ]
    for c, tool, args in cases:
        with pytest.raises(GatewayError) as err:
            await gw.call(c, tool, args)
        assert err.value.status == "denied"
    assert [r.status for r in await calls(t)] == ["denied"] * 4


async def test_rate_limit_per_tenant_and_connector() -> None:
    t = await make_tenant("rate")
    other = await make_tenant("rate-other")
    for tenant in (t, other):
        await connect(tenant, "entra", {"auth": "fixture"}, {"directory_id": DIRECTORY})
    settings = Settings(**(get_settings().model_dump() | {"mcp_rate_per_minute": 2}))
    gw = Gateway(settings)
    for _ in range(2):
        await gw.call(claims(t, "entra"), "entra.get_mfa_enforcement")
    with pytest.raises(GatewayError) as err:
        await gw.call(claims(t, "entra"), "entra.get_mfa_enforcement")
    assert err.value.status == "rate_limited"
    # Another tenant has its own bucket.
    await gw.call(claims(other, "entra"), "entra.get_mfa_enforcement")
    assert [r.status for r in await calls(t)][-1] == "rate_limited"


@respx.mock
async def test_credential_failure_marks_the_connector_and_hides_the_secret() -> None:
    t = await make_tenant("fail")
    token = "github_pat_" + "f" * 30
    await connect(t, "github", {"auth": "token", "token": token}, {"org": "acme"})
    respx.get("https://api.github.com/orgs/acme").mock(return_value=httpx.Response(401))
    gw = Gateway()
    with pytest.raises(GatewayError, match="refused the credential") as err:
        await gw.call(claims(t, "github"), "github.get_org_security_settings")
    assert err.value.status == "error"
    assert token not in str(err.value)
    async with db.tenant_session(t) as session:
        row = (await session.execute(select(Connector))).scalar_one()
    assert row.status == "error"
    assert "refused the credential" in (row.last_error or "")
    [audit] = await calls(t)
    assert audit.status == "error"
    assert token not in str(audit.args) + str(audit.error)


@respx.mock
async def test_two_tenants_concurrently_never_cross_credentials_or_results() -> None:
    """CI gate: concurrent calls with different credentials stay separated end to end."""
    tenants = {}
    for name, org, two_factor in (("alpha", "alpha-org", True), ("bravo", "bravo-org", False)):
        tid = await make_tenant(name)
        token = f"github_pat_{name}_" + "x" * 30
        await connect(tid, "github", {"auth": "token", "token": token}, {"org": org})
        tenants[name] = (tid, org, token, two_factor)

    seen: list[tuple[str, str]] = []

    def org_route(request: httpx.Request) -> httpx.Response:
        org = request.url.path.rsplit("/", 1)[-1]
        auth = request.headers["authorization"]
        seen.append((org, auth))
        expected = {o: t for _, o, t, _ in tenants.values()}[org]
        if auth != f"Bearer {expected}":
            return httpx.Response(403)
        two_factor = {o: f for _, o, _, f in tenants.values()}[org]
        return httpx.Response(
            200,
            json={
                "two_factor_requirement_enabled": two_factor,
                "default_repository_permission": "read",
            },
        )

    respx.get(url__regex=r"https://api\.github\.com/orgs/[a-z-]+$").mock(side_effect=org_route)
    gw = Gateway()

    async def one(name: str) -> tuple[str, Any]:
        tid = tenants[name][0]
        result = await gw.call(claims(tid, "github"), "github.get_org_security_settings")
        return name, result

    results = await asyncio.gather(*[one(n) for n in ("alpha", "bravo") * 20])
    for name, result in results:
        _, org, _, two_factor = tenants[name]
        assert result.evidence[0].value is two_factor
        assert org in result.evidence[0].source_ref
    # Every upstream request carried the requesting tenant's own token (concurrent first calls
    # may each miss the cache, so the count is not fixed; the pairing is).
    assert set(seen) == {(org, f"Bearer {token}") for _, org, token, _ in tenants.values()}
    assert len(seen) < 40
    for tid, *_ in tenants.values():
        rows = await calls(tid)
        assert len(rows) == 20
        assert {r.tenant_id for r in rows} == {tid}
