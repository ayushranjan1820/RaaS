"""
Connectors: read-only links to a tenant's live systems, plus Slack for review cards.

Admins connect a system in one of two ways:
- **Consent** to the platform app: the GitHub App install, or Entra admin consent, which also
  covers Azure once the app is given Reader on the subscription. The redirect carries a signed,
  expiring `state` bound to the tenant, the admin and the config they entered.
- **Bring their own credential** (a read-only GitHub token or an Entra app secret).

Credentials are sealed by `raas_core.vault` before they touch the database and are never
returned. The API can seal but, in Azure, cannot unseal gateway credentials: only the MCP
gateway's identity can unwrap that key. Slack bot tokens are sealed under the separate notifier
key, which the API and worker can unwrap to post and check review cards.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
import uuid
from datetime import UTC, datetime
from typing import Annotated, Any, Literal
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from raas_api.deps import ContextDep, SessionDep, require_roles
from raas_api.problems import Problem
from raas_core import audit, review_cards, run_tokens
from raas_core.connectors import CATALOG, ConnectorType, parse_credential, reveal
from raas_core.models import Connector, ToolCall
from raas_core.settings import Settings, get_settings
from raas_core.tenancy import Role, TenantContext
from raas_core.vault import Owner, VaultError, create_vault, purpose_of

router = APIRouter(prefix="/api/v1/connectors", tags=["connectors"])

AdminDep = Annotated[TenantContext, Depends(require_roles(Role.ADMIN))]
CuratorDep = Annotated[TenantContext, Depends(require_roles(Role.ADMIN, Role.KNOWLEDGE_MANAGER))]

STATE_TTL_SECONDS = 15 * 60
CONSENT_AUTH: dict[str, str] = {
    "github": "app_installation",
    "entra": "platform_app",
    "azure": "platform_app",
}


class ToolOut(BaseModel):
    name: str
    description: str


class ConnectorOut(BaseModel):
    type: ConnectorType
    label: str
    description: str
    scopes: list[str]
    tools: list[ToolOut]
    auth_modes: list[str]
    consent_available: bool
    configured: bool
    id: uuid.UUID | None = None
    status: str | None = None
    enabled: bool | None = None
    auth: str | None = None
    config: dict[str, Any] = Field(default_factory=dict)
    credential_version: int | None = None
    last_checked_at: datetime | None = None
    last_error: str | None = None
    updated_at: datetime | None = None


class ConnectorIn(BaseModel):
    config: dict[str, Any]
    credential: dict[str, Any]
    enabled: bool = True


class ConnectorPatch(BaseModel):
    enabled: bool


class ConsentStartIn(BaseModel):
    config: dict[str, Any]


class ConsentStartOut(BaseModel):
    url: str


class ConsentCompleteIn(BaseModel):
    state: str = Field(max_length=4096)
    installation_id: int | None = Field(default=None, gt=0)
    directory_id: str | None = Field(default=None, max_length=64)
    error: str | None = Field(default=None, max_length=500)


class ToolCallOut(BaseModel):
    id: uuid.UUID
    run_id: uuid.UUID | None
    question_id: uuid.UUID | None
    tool: str
    status: str
    cached: bool
    evidence_count: int
    latency_ms: int
    error: str | None
    created_at: datetime


def _consent_available(kind: str, settings: Settings) -> bool:
    if kind == "github":
        return bool(settings.github_app_slug and settings.github_app_id)
    if kind in ("entra", "azure"):
        return bool(settings.entra_app_client_id and settings.entra_app_client_secret)
    return False


def _out(kind: ConnectorType, row: Connector | None, settings: Settings) -> ConnectorOut:
    spec = CATALOG[kind]
    modes = [m for m in spec.auth_models if m != "fixture" or settings.connectors_allow_fixtures]
    out = ConnectorOut(
        type=kind,
        label=spec.label,
        description=spec.description,
        scopes=list(spec.scopes),
        tools=[ToolOut(name=t.name, description=t.description) for t in spec.tools],
        auth_modes=modes,
        consent_available=_consent_available(kind, settings),
        configured=row is not None,
    )
    if row is not None:
        out = out.model_copy(
            update={
                "id": row.id,
                "status": row.status,
                "enabled": row.enabled,
                "auth": row.auth,
                "config": row.config,
                "credential_version": row.credential_version,
                "last_checked_at": row.last_checked_at,
                "last_error": row.last_error,
                "updated_at": row.updated_at,
            }
        )
    return out


def _kind(connector_type: str) -> ConnectorType:
    if connector_type not in CATALOG:
        raise Problem(404, f"Unknown connector {connector_type!r}")
    return connector_type


async def _row(session: AsyncSession, kind: str) -> Connector | None:
    return (
        await session.execute(select(Connector).where(Connector.type == kind))
    ).scalar_one_or_none()


def _ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def _config(kind: ConnectorType, raw: dict[str, Any]) -> dict[str, Any]:
    try:
        return CATALOG[kind].config_model.model_validate(raw).model_dump(mode="json")
    except ValidationError as exc:
        raise Problem(422, f"Invalid {kind} configuration: {_first_error(exc)}") from exc


def _first_error(exc: ValidationError) -> str:
    err = exc.errors()[0]
    where = ".".join(str(p) for p in err.get("loc", ())) or "value"
    return f"{where}: {err.get('msg', 'invalid')}"


async def _store(
    session: AsyncSession,
    ctx: TenantContext,
    kind: ConnectorType,
    config: dict[str, Any],
    credential: dict[str, Any],
    *,
    enabled: bool,
    request: Request,
    via: str,
) -> Connector:
    """Validate, seal and upsert. A new credential always bumps `credential_version`."""
    settings = get_settings()
    try:
        parsed = parse_credential(kind, credential)
    except (ValueError, ValidationError) as exc:
        detail = _first_error(exc) if isinstance(exc, ValidationError) else str(exc)
        raise Problem(422, f"Invalid {kind} credential: {detail}") from exc
    auth = str(parsed.model_dump()["auth"])
    if auth == "fixture" and not settings.connectors_allow_fixtures:
        raise Problem(422, "Fixture connectors are disabled in this environment")
    if auth in ("app_installation", "platform_app") and via != "consent":
        raise Problem(422, "Use the consent flow to connect with the platform app")

    row = await _row(session, kind)
    if row is None:
        row = Connector(
            id=uuid.uuid4(),
            tenant_id=ctx.tenant_id,
            type=kind,
            created_by=ctx.user_id,
            credential_version=1,
        )
        session.add(row)
    else:
        row.credential_version += 1
    owner = Owner(ctx.tenant_id, kind, row.id, row.credential_version)
    try:
        row.credential = await create_vault(purpose=purpose_of(kind)).seal(reveal(parsed), owner)
    except VaultError as exc:
        raise Problem(503, f"The credential vault is unavailable: {exc}") from exc
    row.auth = auth
    row.config = config
    row.enabled = enabled
    row.status = "pending"
    row.last_error = None
    row.last_checked_at = None
    await audit.record(
        session,
        ctx,
        "connector.configured",
        target_type="connector",
        target_id=kind,
        ip=_ip(request),
        meta={"auth": auth, "via": via, "credential_version": row.credential_version},
    )
    await session.commit()
    await session.refresh(row)
    return row


@router.get("", response_model=list[ConnectorOut])
async def list_connectors(ctx: ContextDep, session: SessionDep) -> list[ConnectorOut]:
    del ctx
    settings = get_settings()
    rows = {r.type: r for r in (await session.execute(select(Connector))).scalars()}
    return [_out(kind, rows.get(kind), settings) for kind in CATALOG]


@router.put("/{connector_type}", response_model=ConnectorOut)
async def configure_connector(
    connector_type: str, body: ConnectorIn, request: Request, ctx: AdminDep, session: SessionDep
) -> ConnectorOut:
    kind = _kind(connector_type)
    config = _config(kind, body.config)
    row = await _store(
        session,
        ctx,
        kind,
        config,
        body.credential,
        enabled=body.enabled,
        request=request,
        via="api",
    )
    return _out(kind, row, get_settings())


@router.patch("/{connector_type}", response_model=ConnectorOut)
async def toggle_connector(
    connector_type: str, body: ConnectorPatch, request: Request, ctx: AdminDep, session: SessionDep
) -> ConnectorOut:
    kind = _kind(connector_type)
    row = await _row(session, kind)
    if row is None:
        raise Problem(404, f"{CATALOG[kind].label} is not connected")
    row.enabled = body.enabled
    await audit.record(
        session,
        ctx,
        "connector.enabled" if body.enabled else "connector.disabled",
        target_type="connector",
        target_id=kind,
        ip=_ip(request),
    )
    await session.commit()
    await session.refresh(row)
    return _out(kind, row, get_settings())


@router.delete("/{connector_type}", status_code=204)
async def delete_connector(
    connector_type: str, request: Request, ctx: AdminDep, session: SessionDep
) -> None:
    """Disconnect: the sealed credential is destroyed with the row; the call audit stays."""
    kind = _kind(connector_type)
    row = await _row(session, kind)
    if row is None:
        raise Problem(404, f"{CATALOG[kind].label} is not connected")
    await session.delete(row)
    await audit.record(
        session, ctx, "connector.deleted", target_type="connector", target_id=kind, ip=_ip(request)
    )
    await session.commit()


# --- consent ------------------------------------------------------------------------------------


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64url(data: str) -> bytes:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))


def sign_state(payload: dict[str, Any], settings: Settings) -> str:
    body = _b64url(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode())
    key = settings.connector_state_secret.get_secret_value().encode()
    mac = hmac.new(key, body.encode(), hashlib.sha256).digest()
    return f"{body}.{_b64url(mac)}"


def verify_state(state: str, settings: Settings) -> dict[str, Any]:
    body, _, mac = state.partition(".")
    key = settings.connector_state_secret.get_secret_value().encode()
    expected = _b64url(hmac.new(key, body.encode(), hashlib.sha256).digest())
    if not mac or not hmac.compare_digest(mac, expected):
        raise Problem(400, "The consent link is invalid. Start again from Connectors.")
    try:
        payload: dict[str, Any] = json.loads(_unb64url(body))
    except ValueError as exc:
        raise Problem(400, "The consent link is invalid. Start again from Connectors.") from exc
    if int(payload.get("exp", 0)) < time.time():
        raise Problem(400, "The consent link has expired. Start again from Connectors.")
    return payload


def _consent_url(kind: str, state: str, config: dict[str, Any], settings: Settings) -> str:
    redirect = f"{settings.web_base_url.rstrip('/')}/connectors/callback/{kind}"
    if kind == "github":
        return f"https://github.com/apps/{settings.github_app_slug}/installations/new?" + urlencode(
            {"state": state}
        )
    query = {
        "client_id": settings.entra_app_client_id,
        "state": state,
        "redirect_uri": redirect,
    }
    return f"https://login.microsoftonline.com/{config['directory_id']}/adminconsent?" + urlencode(
        query
    )


@router.post("/{connector_type}/consent", response_model=ConsentStartOut)
async def start_consent(
    connector_type: str, body: ConsentStartIn, ctx: AdminDep
) -> ConsentStartOut:
    kind = _kind(connector_type)
    settings = get_settings()
    if kind not in CONSENT_AUTH or not _consent_available(kind, settings):
        raise Problem(409, f"{CATALOG[kind].label} consent is not set up in this environment")
    config = _config(kind, body.config)
    state = sign_state(
        {
            "t": str(ctx.tenant_id),
            "u": str(ctx.user_id),
            "c": kind,
            "cfg": config,
            "exp": int(time.time()) + STATE_TTL_SECONDS,
            "n": secrets.token_urlsafe(12),
        },
        settings,
    )
    return ConsentStartOut(url=_consent_url(kind, state, config, settings))


@router.post("/{connector_type}/consent/complete", response_model=ConnectorOut)
async def complete_consent(
    connector_type: str,
    body: ConsentCompleteIn,
    request: Request,
    ctx: AdminDep,
    session: SessionDep,
) -> ConnectorOut:
    kind = _kind(connector_type)
    settings = get_settings()
    payload = verify_state(body.state, settings)
    if (
        payload.get("t") != str(ctx.tenant_id)
        or payload.get("u") != str(ctx.user_id)
        or payload.get("c") != kind
    ):
        raise Problem(400, "This consent link was started by someone else or for another system.")
    if body.error:
        raise Problem(400, f"Consent was not granted: {body.error}")
    config = _config(kind, payload.get("cfg") or {})
    credential: dict[str, Any]
    if kind == "github":
        if body.installation_id is None:
            raise Problem(422, "GitHub did not return an installation id")
        credential = {"auth": "app_installation", "installation_id": body.installation_id}
    else:
        if (body.directory_id or "").lower() != str(config["directory_id"]).lower():
            raise Problem(400, "Consent was granted in a different directory than the one entered")
        credential = {"auth": "platform_app"}
    row = await _store(
        session, ctx, kind, config, credential, enabled=True, request=request, via="consent"
    )
    return _out(kind, row, settings)


# --- connection test ---------------------------------------------------------------------------


class CheckOut(BaseModel):
    ok: bool
    detail: str | None = None
    evidence: list[dict[str, Any]] = Field(default_factory=list)
    connector: ConnectorOut


@router.post("/{connector_type}/test", response_model=CheckOut)
async def test_connector(
    connector_type: str, request: Request, ctx: AdminDep, session: SessionDep
) -> CheckOut:
    """Run the connector's first read-only check through the MCP gateway.

    The gateway opens the credential (the API cannot, in Azure), records the call in
    `tool_calls` and sets the connector's status to active or error.
    """
    kind = _kind(connector_type)
    row = await _row(session, kind)
    if row is None:
        raise Problem(404, f"{CATALOG[kind].label} is not connected")
    if not row.enabled:
        raise Problem(409, f"{CATALOG[kind].label} is disabled")
    settings = get_settings()
    if not CATALOG[kind].gateway:
        return await _test_slack(row, kind, request, ctx, session)
    token = run_tokens.mint(ctx.tenant_id, {kind}, purpose="check", ttl_seconds=120)
    base = settings.mcp_gateway_url.rstrip("/").removesuffix("/mcp")
    try:
        async with httpx.AsyncClient(timeout=settings.mcp_tool_timeout_seconds + 10) as client:
            res = await client.post(
                f"{base}/internal/check",
                json={"connector": kind},
                headers={"Authorization": f"Bearer {token}"},
            )
    except httpx.HTTPError as exc:
        raise Problem(503, "The MCP gateway is unreachable") from exc
    if res.status_code != 200:
        raise Problem(502, f"The MCP gateway refused the check ({res.status_code})")
    body = res.json()
    await audit.record(
        session,
        ctx,
        "connector.tested",
        target_type="connector",
        target_id=kind,
        ip=_ip(request),
        meta={"ok": bool(body.get("ok"))},
    )
    await session.commit()
    await session.refresh(row)  # the gateway updated status and last_checked_at
    result = body.get("result") or {}
    return CheckOut(
        ok=bool(body.get("ok")),
        detail=body.get("detail"),
        evidence=list(result.get("evidence") or []),
        connector=_out(kind, row, settings),
    )


async def _test_slack(
    row: Connector, kind: ConnectorType, request: Request, ctx: TenantContext, session: SessionDep
) -> CheckOut:
    """Slack is used by the platform itself (review cards), so the API checks it directly."""
    settings = get_settings()
    ok, detail = await review_cards.check(row, settings)
    row.status = "active" if ok else "error"
    row.last_error = None if ok else detail
    row.last_checked_at = datetime.now(UTC)
    await audit.record(
        session,
        ctx,
        "connector.tested",
        target_type="connector",
        target_id=kind,
        ip=_ip(request),
        meta={"ok": ok},
    )
    await session.commit()
    await session.refresh(row)
    return CheckOut(ok=ok, detail=detail, connector=_out(kind, row, settings))


# --- call audit ---------------------------------------------------------------------------------


@router.get("/{connector_type}/tool-calls", response_model=list[ToolCallOut])
async def list_tool_calls(
    connector_type: str,
    ctx: CuratorDep,
    session: SessionDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    status: Literal["ok", "error", "denied", "rate_limited"] | None = None,
) -> list[ToolCallOut]:
    del ctx
    kind = _kind(connector_type)
    query = select(ToolCall).where(ToolCall.connector_type == kind)
    if status is not None:
        query = query.where(ToolCall.status == status)
    rows = (
        await session.execute(query.order_by(ToolCall.created_at.desc()).limit(limit))
    ).scalars()
    return [
        ToolCallOut(
            id=r.id,
            run_id=r.run_id,
            question_id=r.question_id,
            tool=r.tool,
            status=r.status,
            cached=r.cached,
            evidence_count=r.evidence_count,
            latency_ms=r.latency_ms,
            error=r.error,
            created_at=r.created_at,
        )
        for r in rows
    ]
