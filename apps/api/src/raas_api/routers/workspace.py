"""Workspace endpoints: the caller, their tenant and its settings."""

from __future__ import annotations

import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select

from raas_api.deps import ContextDep, SessionDep, require_roles
from raas_api.problems import Problem
from raas_core import audit
from raas_core.models import DEFAULT_TENANT_SETTINGS, FeatureFlag, Group, GroupMember, Tenant, User
from raas_core.tenancy import Role, TenantContext

router = APIRouter(prefix="/api/v1", tags=["workspace"])

AdminDep = Annotated[TenantContext, Depends(require_roles(Role.ADMIN))]


class MeOut(BaseModel):
    id: uuid.UUID
    email: str
    name: str
    role: Role
    tenant_id: uuid.UUID
    tenant_name: str


class TenantSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confidence_threshold: float = Field(ge=0.5, le=0.99)
    require_signoff: bool
    auto_approve: bool
    model_policy: Literal["standard", "azure_only"]
    data_region: str
    disclosable_groups: list[str] = Field(min_length=1)


class GroupOut(BaseModel):
    name: str
    member_count: int


class TenantOut(BaseModel):
    id: uuid.UUID
    slug: str
    name: str
    plan: str
    settings: TenantSettings
    flags: dict[str, bool]


async def _tenant(session: SessionDep, ctx: TenantContext) -> Tenant:
    tenant = (
        await session.execute(select(Tenant).where(Tenant.id == ctx.tenant_id))
    ).scalar_one_or_none()
    if tenant is None:
        raise Problem(404, "Workspace not found")
    return tenant


def _settings(raw: dict[str, Any]) -> TenantSettings:
    return TenantSettings.model_validate({**DEFAULT_TENANT_SETTINGS, **raw})


@router.get("/me", response_model=MeOut)
async def me(ctx: ContextDep, session: SessionDep) -> MeOut:
    user = (await session.execute(select(User).where(User.id == ctx.user_id))).scalar_one()
    tenant = await _tenant(session, ctx)
    return MeOut(
        id=user.id,
        email=user.email,
        name=user.display_name,
        role=ctx.role,
        tenant_id=tenant.id,
        tenant_name=tenant.name,
    )


@router.get("/tenant", response_model=TenantOut)
async def get_tenant(ctx: ContextDep, session: SessionDep) -> TenantOut:
    tenant = await _tenant(session, ctx)
    flags = (await session.execute(select(FeatureFlag.key, FeatureFlag.enabled))).all()
    return TenantOut(
        id=tenant.id,
        slug=tenant.slug,
        name=tenant.name,
        plan=tenant.plan,
        settings=_settings(tenant.settings),
        flags={key: enabled for key, enabled in flags},
    )


@router.put("/tenant/settings", response_model=TenantSettings)
async def update_settings(
    body: TenantSettings,
    request: Request,
    session: SessionDep,
    ctx: AdminDep,
) -> TenantSettings:
    tenant = await _tenant(session, ctx)
    if body.auto_approve:
        raise Problem(
            409,
            "Auto-approve stays disabled until confidence is calibrated on reviewed answers",
            title="Conflict",
        )
    before = _settings(tenant.settings)
    tenant.settings = body.model_dump()
    await audit.record(
        session,
        ctx,
        "tenant.settings.updated",
        target_type="tenant",
        target_id=str(tenant.id),
        ip=request.client.host if request.client else None,
        meta={"before": before.model_dump(), "after": body.model_dump()},
    )
    await session.commit()
    return body


@router.get("/groups", response_model=list[GroupOut])
async def list_groups(ctx: ContextDep, session: SessionDep) -> list[GroupOut]:
    """Groups usable in document ACLs and topic ownership."""
    rows = await session.execute(
        select(Group.name, func.count(GroupMember.user_id))
        .outerjoin(GroupMember, GroupMember.group_id == Group.id)
        .group_by(Group.name)
        .order_by(Group.name)
    )
    return [GroupOut(name=name, member_count=count) for name, count in rows]
