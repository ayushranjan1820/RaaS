"""API unit tests (no database)."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator

import httpx
import jwt
import pytest

from raas_api.auth import mint_dev_token
from raas_api.main import create_app


@pytest.fixture
async def client() -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


async def test_liveness(client: httpx.AsyncClient) -> None:
    res = await client.get("/healthz")
    assert res.status_code == 200
    assert res.json() == {"status": "ok"}


async def test_missing_token_is_a_problem_json_401(client: httpx.AsyncClient) -> None:
    res = await client.get("/api/v1/me")
    assert res.status_code == 401
    assert res.headers["content-type"].startswith("application/problem+json")
    assert res.json()["title"] == "Unauthorized"


async def test_tampered_token_is_rejected(client: httpx.AsyncClient) -> None:
    forged = jwt.encode(
        {
            "sub": "x",
            "aud": "raas-api",
            "iss": "raas-dev",
            "exp": 9999999999,
            "tenant_id": str(uuid.uuid4()),
        },
        "not-the-real-secret-but-long-enough-0000",
        algorithm="HS256",
    )
    res = await client.get("/api/v1/me", headers={"Authorization": f"Bearer {forged}"})
    assert res.status_code == 401
    assert res.json()["detail"] == "Invalid token"


async def test_token_without_tenant_is_forbidden(client: httpx.AsyncClient) -> None:
    from raas_core.settings import get_settings

    s = get_settings()
    token = jwt.encode(
        {"sub": "x", "aud": s.oidc_audience, "iss": "raas-dev", "exp": 9999999999},
        s.dev_auth_secret.get_secret_value(),
        algorithm="HS256",
    )
    res = await client.get("/api/v1/me", headers={"Authorization": f"Bearer {token}"})
    assert res.status_code == 403


def test_dev_tokens_carry_the_tenant_claim() -> None:
    tenant = uuid.uuid4()
    token = mint_dev_token(subject="dev|x", tenant_id=tenant, email="x@example.test", name="X")
    claims = jwt.decode(token, options={"verify_signature": False})
    assert claims["tenant_id"] == str(tenant)
    assert claims["iss"] == "raas-dev"
