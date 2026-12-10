"""Audit trail helper. Writes in the caller's transaction so the event commits with the change."""

from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from raas_core.models import AuditEvent
from raas_core.tenancy import TenantContext


async def record(
    session: AsyncSession,
    ctx: TenantContext,
    action: str,
    *,
    target_type: str | None = None,
    target_id: str | None = None,
    ip: str | None = None,
    meta: dict[str, Any] | None = None,
) -> None:
    session.add(
        AuditEvent(
            tenant_id=ctx.tenant_id,
            actor_id=ctx.user_id,
            action=action,
            target_type=target_type,
            target_id=target_id,
            ip=ip,
            meta=meta or {},
        )
    )
