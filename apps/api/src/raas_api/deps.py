"""Request dependencies: principal → tenant context → tenant-scoped DB session."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Coroutine
from typing import Annotated, Any

from fastapi import Depends, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from raas_api.auth import Principal, bearer_principal
from raas_api.problems import Problem
from raas_core.db import tenant_session
from raas_core.models import Membership, User
from raas_core.tenancy import Role, TenantContext

PrincipalDep = Annotated[Principal, Depends(bearer_principal)]


async def db_session(principal: PrincipalDep, request: Request) -> AsyncIterator[AsyncSession]:
    """One tenant-scoped session per request; RLS limits every query to the token's tenant."""
    async with tenant_session(principal.tenant_id) as session:
        request.state.tenant_id = principal.tenant_id
        yield session


SessionDep = Annotated[AsyncSession, Depends(db_session)]


async def tenant_context(principal: PrincipalDep, session: SessionDep) -> TenantContext:
    row = (
        await session.execute(
            select(User.id, Membership.role)
            .join(Membership, Membership.user_id == User.id)
            .where(User.keycloak_sub == principal.subject)
        )
    ).first()
    if row is None:
        # Either the user does not exist or has no membership in the token's tenant (RLS hides it).
        raise Problem(403, "You are not a member of this workspace", title="Forbidden")
    return TenantContext(tenant_id=principal.tenant_id, user_id=row.id, role=Role(row.role))


ContextDep = Annotated[TenantContext, Depends(tenant_context)]


def require_roles(*roles: Role) -> Callable[[TenantContext], Coroutine[Any, Any, TenantContext]]:
    async def _check(ctx: ContextDep) -> TenantContext:
        if not ctx.has_any(*roles):
            raise Problem(403, "Your role does not allow this action", title="Forbidden")
        return ctx

    return _check
