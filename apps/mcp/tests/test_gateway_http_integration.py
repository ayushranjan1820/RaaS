"""The gateway over real Streamable HTTP, driven by the FastMCP client the worker uses."""

from __future__ import annotations

import asyncio
import socket
import uuid
from collections.abc import AsyncIterator

import httpx
import pytest
import uvicorn
from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport
from fastmcp.exceptions import ToolError
from test_gateway_integration import DIRECTORY, calls, connect, make_tenant

from raas_core import run_tokens
from raas_core.settings import Settings, get_settings
from raas_mcp.app import QUESTION_HEADER, create_app

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("db_engine")]


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture
async def gateway_url() -> AsyncIterator[str]:
    port = _free_port()
    config = uvicorn.Config(
        create_app(manage_db=False), host="127.0.0.1", port=port, log_level="warning"
    )
    server = uvicorn.Server(config)
    task = asyncio.create_task(server.serve())
    for _ in range(100):
        if server.started:
            break
        await asyncio.sleep(0.05)
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        await task


def _client(url: str, token: str, question: uuid.UUID | None = None) -> Client:
    headers = {QUESTION_HEADER: str(question)} if question else None
    return Client(StreamableHttpTransport(f"{url}/mcp", auth=token, headers=headers))


async def test_tools_list_is_filtered_per_token_and_calls_return_evidence(gateway_url: str) -> None:
    t = await make_tenant("http")
    await connect(t, "entra", {"auth": "fixture", "scenario": "gaps"}, {"directory_id": DIRECTORY})
    run, question = uuid.uuid4(), uuid.uuid4()
    token = run_tokens.mint(t, {"entra", "github"}, run_id=run)
    async with _client(gateway_url, token, question) as client:
        names = sorted(tool.name for tool in await client.list_tools())
        assert names == [
            "entra.get_mfa_enforcement",
            "entra.get_password_policy",
            "entra.list_conditional_access_policies",
        ]
        result = await client.call_tool("entra.get_mfa_enforcement", {})
        payload = result.structured_content
        assert payload is not None
        assert payload["tool"] == "entra.get_mfa_enforcement"
        assert payload["evidence"][0]["passing"] is False
        with pytest.raises(ToolError, match="not available"):
            await client.call_tool("github.get_org_security_settings", {})
    [ok, denied] = await calls(t)
    assert (ok.status, ok.run_id, ok.question_id) == ("ok", run, question)
    assert denied.status == "denied"


async def test_requests_without_a_valid_run_token_are_rejected(gateway_url: str) -> None:
    t = await make_tenant("http-auth")
    async with httpx.AsyncClient() as http:
        res = await http.post(
            f"{gateway_url}/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
        )
        assert res.status_code == 401
    # Signed with another key (e.g. a token minted for a different environment).
    other = Settings(
        **(get_settings().model_dump() | {"dev_auth_secret": "another-dev-secret-0123456789abcdef"})
    )
    forged = run_tokens.mint(t, {"entra"}, settings=other)
    expired = run_tokens.mint(t, {"entra"}, ttl_seconds=-60)
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    async with httpx.AsyncClient() as http:
        for token in (forged, expired, "not-a-jwt"):
            res = await http.post(
                f"{gateway_url}/mcp", json=body, headers={"Authorization": f"Bearer {token}"}
            )
            assert res.status_code == 401


async def test_connection_check_endpoint(gateway_url: str) -> None:
    t = await make_tenant("http-check")
    await connect(
        t, "azure", {"auth": "fixture"}, {"directory_id": DIRECTORY, "subscription_id": DIRECTORY}
    )
    check = run_tokens.mint(t, {"azure"}, purpose="check")
    run = run_tokens.mint(t, {"azure"})
    async with httpx.AsyncClient() as http:
        ok = await http.post(
            f"{gateway_url}/internal/check",
            json={"connector": "azure"},
            headers={"Authorization": f"Bearer {check}"},
        )
        assert ok.status_code == 200
        assert ok.json()["ok"] is True
        assert ok.json()["result"]["tool"] == "azure.get_defender_secure_score"
        wrong_purpose = await http.post(
            f"{gateway_url}/internal/check",
            json={"connector": "azure"},
            headers={"Authorization": f"Bearer {run}"},
        )
        assert wrong_purpose.status_code == 403
        missing = await http.post(f"{gateway_url}/internal/check", json={"connector": "azure"})
        assert missing.status_code == 401
