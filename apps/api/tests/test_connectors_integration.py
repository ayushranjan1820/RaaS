"""Connectors API: sealed credentials, admin-only changes, consent state, the call audit."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
import respx
from runkit import auth
from sqlalchemy import select, text
from sqlalchemy.exc import ProgrammingError

from raas_api.main import create_app
from raas_api.seed import ACME_TENANT_ID, _seed
from raas_core import db, run_tokens
from raas_core.models import AuditEvent, Connector, ToolCall
from raas_core.settings import get_settings
from raas_core.vault import Owner, create_vault

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("db_engine")]

TOKEN = "github_pat_" + "a" * 40
DIRECTORY = "11111111-2222-3333-4444-555555555555"


@pytest.fixture
async def client() -> AsyncIterator[httpx.AsyncClient]:
    async with db.tenant_session(ACME_TENANT_ID) as session:
        await _seed(session)
        await session.execute(text("DELETE FROM connectors"))
        await session.commit()
    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


async def _row(kind: str) -> Connector | None:
    async with db.tenant_session(ACME_TENANT_ID) as session:
        return (
            await session.execute(select(Connector).where(Connector.type == kind))
        ).scalar_one_or_none()


async def test_lists_the_catalog_before_anything_is_connected(client: httpx.AsyncClient) -> None:
    res = await client.get("/api/v1/connectors", headers=auth("ana"))
    assert res.status_code == 200
    items = {c["type"]: c for c in res.json()}
    assert list(items) == ["github", "entra", "azure", "slack"]
    assert not any(c["configured"] for c in items.values())
    assert next(t["name"] for t in items["entra"]["tools"]) == "get_mfa_enforcement"
    assert "fixture" in items["github"]["auth_modes"]
    assert items["github"]["consent_available"] is False


async def test_admin_connects_with_a_sealed_token(client: httpx.AsyncClient) -> None:
    body = {"config": {"org": "acme-cloud"}, "credential": {"auth": "token", "token": TOKEN}}
    res = await client.put("/api/v1/connectors/github", headers=auth("mei"), json=body)
    assert res.status_code == 200, res.text
    out = res.json()
    assert out["configured"]
    assert out["status"] == "pending"
    assert out["auth"] == "token"
    assert out["credential_version"] == 1
    assert TOKEN not in res.text
    assert "credential" not in out

    row = await _row("github")
    assert row is not None
    assert TOKEN not in str(row.credential)
    owner = Owner(ACME_TENANT_ID, "github", row.id, row.credential_version)
    assert (await create_vault().open(row.credential, owner))["token"] == TOKEN

    # Replacing the credential bumps the version; the old blob no longer opens for the row.
    old = row.credential
    res = await client.put("/api/v1/connectors/github", headers=auth("mei"), json=body)
    assert res.json()["credential_version"] == 2
    with pytest.raises(Exception, match="decrypted"):
        await create_vault().open(old, Owner(ACME_TENANT_ID, "github", row.id, 2))

    async with db.tenant_session(ACME_TENANT_ID) as session:
        events = (
            (
                await session.execute(
                    select(AuditEvent).where(AuditEvent.action == "connector.configured")
                )
            )
            .scalars()
            .all()
        )
    assert len(events) >= 2
    assert all(TOKEN not in str(e.meta) for e in events)


async def test_only_admins_change_connectors(client: httpx.AsyncClient) -> None:
    body = {"config": {"org": "acme-cloud"}, "credential": {"auth": "fixture"}}
    for handle in ("priya", "daniel", "lucas", "ana"):
        res = await client.put("/api/v1/connectors/github", headers=auth(handle), json=body)
        assert res.status_code == 403, handle
    assert (await _row("github")) is None


async def test_rejects_invalid_config_credentials_and_platform_auth(
    client: httpx.AsyncClient,
) -> None:
    cases = [
        ({"org": "-bad-"}, {"auth": "fixture"}, "configuration"),
        ({"org": "acme"}, {"auth": "token", "token": "short"}, "credential"),
        ({"org": "acme"}, {"auth": "client_secret"}, "auth must be one of"),
        ({"org": "acme"}, {"auth": "app_installation", "installation_id": 5}, "consent flow"),
    ]
    for config, credential, message in cases:
        res = await client.put(
            "/api/v1/connectors/github",
            headers=auth("mei"),
            json={"config": config, "credential": credential},
        )
        assert res.status_code == 422, res.text
        assert message in res.json()["detail"]
    res = await client.put(
        "/api/v1/connectors/okta", headers=auth("mei"), json={"config": {}, "credential": {}}
    )
    assert res.status_code == 404


async def test_toggle_and_disconnect(client: httpx.AsyncClient) -> None:
    body = {
        "config": {"directory_id": DIRECTORY},
        "credential": {"auth": "fixture", "scenario": "gaps"},
    }
    assert (
        await client.put("/api/v1/connectors/entra", headers=auth("mei"), json=body)
    ).status_code == 200
    res = await client.patch(
        "/api/v1/connectors/entra", headers=auth("mei"), json={"enabled": False}
    )
    assert res.status_code == 200
    assert res.json()["enabled"] is False
    res = await client.delete("/api/v1/connectors/entra", headers=auth("mei"))
    assert res.status_code == 204
    assert (await _row("entra")) is None
    res = await client.delete("/api/v1/connectors/entra", headers=auth("mei"))
    assert res.status_code == 404


async def test_github_consent_round_trip(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    body = {"config": {"org": "acme-cloud"}}
    res = await client.post("/api/v1/connectors/github/consent", headers=auth("mei"), json=body)
    assert res.status_code == 409  # no platform app configured

    settings = get_settings()
    monkeypatch.setattr(settings, "github_app_slug", "raas-test")
    monkeypatch.setattr(settings, "github_app_id", "12345")
    res = await client.post("/api/v1/connectors/github/consent", headers=auth("mei"), json=body)
    assert res.status_code == 200
    url = urlparse(res.json()["url"])
    assert url.netloc == "github.com"
    assert url.path == "/apps/raas-test/installations/new"
    state = parse_qs(url.query)["state"][0]

    # The state is bound to this admin and this connector.
    other = await client.post(
        "/api/v1/connectors/entra/consent/complete",
        headers=auth("mei"),
        json={"state": state, "directory_id": DIRECTORY},
    )
    assert other.status_code == 400
    forged = await client.post(
        "/api/v1/connectors/github/consent/complete",
        headers=auth("mei"),
        json={"state": state[:-3] + "AAA", "installation_id": 42},
    )
    assert forged.status_code == 400

    done = await client.post(
        "/api/v1/connectors/github/consent/complete",
        headers=auth("mei"),
        json={"state": state, "installation_id": 42},
    )
    assert done.status_code == 200, done.text
    assert done.json()["auth"] == "app_installation"
    assert done.json()["config"] == {"org": "acme-cloud", "repos": []}


async def test_entra_consent_must_come_back_from_the_same_directory(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "entra_app_client_id", "aaaaaaaa-0000-0000-0000-000000000000")
    monkeypatch.setattr(settings, "entra_app_client_secret", "s3cret-value")
    res = await client.post(
        "/api/v1/connectors/entra/consent",
        headers=auth("mei"),
        json={"config": {"directory_id": DIRECTORY}},
    )
    url = urlparse(res.json()["url"])
    assert url.netloc == "login.microsoftonline.com"
    assert url.path == f"/{DIRECTORY}/adminconsent"
    query = parse_qs(url.query)
    assert query["redirect_uri"] == ["http://localhost:3000/connectors/callback/entra"]
    state = query["state"][0]
    wrong = await client.post(
        "/api/v1/connectors/entra/consent/complete",
        headers=auth("mei"),
        json={"state": state, "directory_id": str(uuid.uuid4())},
    )
    assert wrong.status_code == 400
    denied = await client.post(
        "/api/v1/connectors/entra/consent/complete",
        headers=auth("mei"),
        json={"state": state, "error": "access_denied"},
    )
    assert denied.status_code == 400
    ok = await client.post(
        "/api/v1/connectors/entra/consent/complete",
        headers=auth("mei"),
        json={"state": state, "directory_id": DIRECTORY.upper()},
    )
    assert ok.status_code == 200
    assert ok.json()["auth"] == "platform_app"


async def test_tool_call_audit_is_append_only_and_tenant_scoped(client: httpx.AsyncClient) -> None:
    async with db.tenant_session(ACME_TENANT_ID) as session:
        session.add(
            ToolCall(
                tenant_id=ACME_TENANT_ID,
                connector_type="github",
                tool="get_branch_protection",
                status="ok",
                evidence_count=2,
            )
        )
        await session.commit()
    res = await client.get("/api/v1/connectors/github/tool-calls", headers=auth("priya"))
    assert res.status_code == 200
    assert [c["tool"] for c in res.json()][:1] == ["get_branch_protection"]
    assert (
        await client.get("/api/v1/connectors/github/tool-calls", headers=auth("ana"))
    ).status_code == 403

    async with db.tenant_session(ACME_TENANT_ID) as session:
        with pytest.raises(ProgrammingError, match="permission denied"):
            await session.execute(text("UPDATE tool_calls SET status = 'error'"))
    async with db.tenant_session(ACME_TENANT_ID) as session:
        with pytest.raises(ProgrammingError, match="permission denied"):
            await session.execute(text("DELETE FROM tool_calls"))
    async with db.tenant_session(uuid.uuid4()) as session:
        assert (await session.execute(select(ToolCall))).scalars().all() == []


@respx.mock
async def test_connection_test_goes_through_the_gateway(client: httpx.AsyncClient) -> None:
    body = {"config": {"org": "acme-cloud"}, "credential": {"auth": "fixture"}}
    await client.put("/api/v1/connectors/github", headers=auth("mei"), json=body)
    route = respx.post("http://localhost:8090/internal/check").mock(
        return_value=httpx.Response(
            200,
            json={
                "ok": True,
                "result": {
                    "tool": "github.get_org_security_settings",
                    "evidence": [{"claim": "2FA", "passing": True}],
                },
            },
        )
    )
    res = await client.post("/api/v1/connectors/github/test", headers=auth("mei"))
    assert res.status_code == 200, res.text
    assert res.json()["ok"] is True
    assert res.json()["evidence"][0]["claim"] == "2FA"
    sent = route.calls[0].request
    claims = run_tokens.verify(sent.headers["authorization"].removeprefix("Bearer "))
    assert claims.purpose == "check"
    assert claims.connectors == {"github"}
    assert claims.tenant_id == ACME_TENANT_ID

    respx.post("http://localhost:8090/internal/check").mock(side_effect=httpx.ConnectError("down"))
    res = await client.post("/api/v1/connectors/github/test", headers=auth("mei"))
    assert res.status_code == 503
    # Slack is checked by the API itself (test_slack_integration); not connected here.
    assert (
        await client.post("/api/v1/connectors/slack/test", headers=auth("mei"))
    ).status_code == 404
    assert (
        await client.post("/api/v1/connectors/entra/test", headers=auth("mei"))
    ).status_code == 404
    assert (
        await client.post("/api/v1/connectors/github/test", headers=auth("ana"))
    ).status_code == 403
