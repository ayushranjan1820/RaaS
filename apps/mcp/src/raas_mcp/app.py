"""
The MCP gateway over Streamable HTTP (FastMCP). ClusterIP only: never exposed publicly.

- Every MCP request must carry a run token (EdDSA JWT, `scope=read`) minted by the backend.
- `tools/list` shows only the tools the token's tenant has connected, enabled and allowed.
- Every tool is read-only (`readOnlyHint`) and delegates to `Gateway.call`.
- `POST /internal/check` runs a connection test for the admin UI (`purpose=check` tokens).
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from typing import Any

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.server.auth.providers.jwt import JWTVerifier
from fastmcp.server.dependencies import get_access_token, get_http_headers
from fastmcp.server.middleware import Middleware, MiddlewareContext
from fastmcp.tools import Tool
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from raas_core import db
from raas_core.connectors import TOOLS, ToolSpec
from raas_core.run_tokens import (
    ALGORITHM,
    AUDIENCE,
    ISSUER,
    RunClaims,
    RunTokenError,
    claims_from,
    public_key_pem,
    verify,
)
from raas_mcp.gateway import Gateway, GatewayError

log = logging.getLogger("raas.mcp")

QUESTION_HEADER = "x-raas-question-id"


def _claims() -> RunClaims:
    token = get_access_token()
    if token is None:
        raise ToolError("A run token is required")
    try:
        return claims_from(token.claims)
    except RunTokenError as exc:
        raise ToolError(str(exc)) from exc


def _question_id() -> uuid.UUID | None:
    raw = get_http_headers(include={QUESTION_HEADER}).get(QUESTION_HEADER)
    try:
        return uuid.UUID(raw) if raw else None
    except ValueError:
        return None


class Visibility(Middleware):
    """Filter `tools/list` to what this token may use; disabled tools are invisible."""

    def __init__(self, gateway: Gateway) -> None:
        self.gateway = gateway

    async def on_list_tools(
        self, context: MiddlewareContext[Any], call_next: Any
    ) -> Sequence[Tool]:
        tools: Sequence[Tool] = await call_next(context)
        token = get_access_token()
        if token is None:
            return []
        try:
            visible = await self.gateway.visible_tools(claims_from(token.claims))
        except RunTokenError:
            return []
        return [t for t in tools if t.name in visible and "readonly" in (t.tags or set())]


def _register(mcp: FastMCP, gateway: Gateway, spec: ToolSpec) -> None:
    async def invoke(args: dict[str, Any]) -> dict[str, Any]:
        try:
            result = await gateway.call(_claims(), spec.qualified, args, question_id=_question_id())
        except GatewayError as exc:
            raise ToolError(str(exc)) from exc
        return result.model_dump(mode="json")

    if spec.qualified == "github.get_branch_protection":

        async def tool_with_repo(repo: str | None = None) -> dict[str, Any]:
            return await invoke({"repo": repo})

        fn: Any = tool_with_repo
    else:

        async def tool() -> dict[str, Any]:
            return await invoke({})

        fn = tool
    mcp.tool(
        fn,
        name=spec.qualified,
        description=spec.description,
        tags={"readonly", spec.connector},
        annotations={"readOnlyHint": True, "openWorldHint": True, "idempotentHint": True},
    )


def build_server(gateway: Gateway | None = None, *, manage_db: bool = True) -> FastMCP:
    gw = gateway or Gateway()

    @asynccontextmanager
    async def lifespan(_: FastMCP) -> AsyncIterator[None]:
        if not manage_db:  # tests share the session-wide engine
            yield
            return
        db.init_engine(gw.settings)
        try:
            yield
        finally:
            await db.dispose_engine()

    mcp = FastMCP(
        "raas-gateway",
        instructions="Read-only checks of a tenant's live systems. Every result is Evidence.",
        auth=JWTVerifier(
            public_key=public_key_pem(gw.settings),
            issuer=ISSUER,
            audience=AUDIENCE,
            algorithm=ALGORITHM,
            required_scopes=["read"],
        ),
        middleware=[Visibility(gw)],
        mask_error_details=True,
        lifespan=lifespan,
    )
    for spec in TOOLS.values():
        _register(mcp, gw, spec)

    @mcp.custom_route("/healthz", methods=["GET"], include_in_schema=False)
    async def healthz(_: Request) -> Response:
        return JSONResponse({"status": "ok"})

    @mcp.custom_route("/internal/check", methods=["POST"], include_in_schema=False)
    async def check(request: Request) -> Response:
        header = request.headers.get("authorization", "")
        scheme, _, token = header.partition(" ")
        try:
            if scheme.lower() != "bearer":
                raise RunTokenError("A bearer token is required")
            claims = verify(token, gw.settings)
        except RunTokenError as exc:
            return JSONResponse({"detail": str(exc)}, status_code=401)
        if claims.purpose != "check":
            return JSONResponse({"detail": "Not a connection-check token"}, status_code=403)
        body = await request.json()
        connector = str(body.get("connector", ""))
        if connector not in claims.connectors:
            return JSONResponse({"detail": "Connector not in token"}, status_code=403)
        try:
            result = await gw.check(claims, connector)
        except GatewayError as exc:
            return JSONResponse({"ok": False, "detail": str(exc), "status": exc.status})
        return JSONResponse({"ok": True, "result": result.model_dump(mode="json")})

    return mcp


def create_app(gateway: Gateway | None = None, *, manage_db: bool = True) -> Any:
    server = build_server(gateway, manage_db=manage_db)
    return server.http_app(path="/mcp", stateless_http=True, json_response=True)
