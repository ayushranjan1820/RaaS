"""
The workspace's model gateway identity: its LiteLLM team, spend cap and virtual key.

`POST /api/v1/tenant/llm-team` provisions (or re-syncs) the team and key; `.../rotate` replaces
the key. The key itself is derived, never stored and never returned (`raas_core.llm.teams`).
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel
from sqlalchemy import select

from raas_api.deps import SessionDep, require_roles
from raas_api.problems import Problem
from raas_core import audit
from raas_core.llm import teams
from raas_core.models import Tenant
from raas_core.settings import get_settings
from raas_core.tenancy import Role, TenantContext

router = APIRouter(prefix="/api/v1/tenant", tags=["workspace"])

AdminDep = Annotated[TenantContext, Depends(require_roles(Role.ADMIN))]


class TeamOut(BaseModel):
    enabled: bool
    provisioned: bool
    team_id: str | None
    key_version: int
    max_budget_usd: float | None = None
    spend_usd: float | None = None
    budget_duration: str | None = None


async def _tenant(session: SessionDep, ctx: TenantContext) -> Tenant:
    tenant = (
        await session.execute(select(Tenant).where(Tenant.id == ctx.tenant_id).with_for_update())
    ).scalar_one_or_none()
    if tenant is None:
        raise Problem(404, "Workspace not found")
    return tenant


def _out(tenant: Tenant, status: teams.TeamStatus | None = None) -> TeamOut:
    return TeamOut(
        enabled=teams.enabled(),
        provisioned=bool(tenant.litellm_team_id and tenant.litellm_key_version > 0),
        team_id=tenant.litellm_team_id,
        key_version=tenant.litellm_key_version,
        max_budget_usd=status.max_budget_usd if status else None,
        spend_usd=status.spend_usd if status else None,
        budget_duration=status.budget_duration if status else None,
    )


def _admin() -> teams.LiteLLMAdmin:
    try:
        return teams.LiteLLMAdmin(get_settings())
    except teams.TeamsError as exc:
        raise Problem(409, f"Per-workspace model teams are not set up: {exc.detail}") from exc


@router.get("/llm-team", response_model=TeamOut)
async def get_team(ctx: AdminDep, session: SessionDep) -> TeamOut:
    tenant = await _tenant(session, ctx)
    if not tenant.litellm_team_id or get_settings().litellm_master_key is None:
        return _out(tenant)
    try:
        status = await _admin().status(tenant)
    except teams.TeamsError:
        status = None  # spend is informative; the identity still answers
    return _out(tenant, status)


@router.post("/llm-team", response_model=TeamOut)
async def provision_team(ctx: AdminDep, session: SessionDep, request: Request) -> TeamOut:
    tenant = await _tenant(session, ctx)
    admin = _admin()
    try:
        status = await admin.provision(tenant)
    except teams.TeamsError as exc:
        raise Problem(exc.status, exc.detail) from exc
    await audit.record(
        session,
        ctx,
        "llm_team.provisioned",
        target_type="tenant",
        target_id=str(tenant.id),
        ip=request.client.host if request.client else None,
        meta={"team_id": status.team_id, "key_version": status.key_version},
    )
    await session.commit()
    return _out(tenant, status)


@router.post("/llm-team/rotate", response_model=TeamOut)
async def rotate_key(ctx: AdminDep, session: SessionDep, request: Request) -> TeamOut:
    tenant = await _tenant(session, ctx)
    admin = _admin()
    try:
        status = await admin.rotate(tenant)
    except teams.TeamsError as exc:
        raise Problem(exc.status, exc.detail) from exc
    await audit.record(
        session,
        ctx,
        "llm_team.key_rotated",
        target_type="tenant",
        target_id=str(tenant.id),
        ip=request.client.host if request.client else None,
        meta={"key_version": status.key_version},
    )
    await session.commit()
    return _out(tenant, status)
