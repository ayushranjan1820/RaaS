"""
Database access — the single choke point for engines and sessions.

Tenant isolation is enforced by Postgres row-level security. Every session opened through
`tenant_session()` sets `app.tenant_id` transaction-locally at the start of each transaction
(`after_begin`), which is safe with PgBouncer in transaction mode. A session opened without a
tenant sees no tenant rows at all (policies compare against NULL).
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from sqlalchemy import event, text
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import Session, SessionTransaction

from raas_core.settings import Settings, get_settings

TENANT_KEY = "raas_tenant_id"


class TenantScopedSession(Session):
    """Sync session class behind AsyncSession; carries the tenant in `info`."""


@event.listens_for(TenantScopedSession, "after_begin")
def _set_tenant_guc(
    session: Session, transaction: SessionTransaction, connection: Connection
) -> None:
    tenant_id = session.info.get(TENANT_KEY)
    # Always set the GUC (empty string when unscoped) so a pooled connection can never carry a
    # previous transaction's tenant. Policies use NULLIF(..., '') so '' behaves like NULL.
    connection.execute(
        text("SELECT set_config('app.tenant_id', :tid, true)"),
        {"tid": str(tenant_id) if tenant_id else ""},
    )


_engine: AsyncEngine | None = None
_sessionmaker: async_sessionmaker[AsyncSession] | None = None


def create_engine(settings: Settings | None = None, *, url: str | None = None) -> AsyncEngine:
    settings = settings or get_settings()
    connect_args: dict[str, Any] = {}
    if settings.db_disable_prepared_statements:
        connect_args["prepare_threshold"] = None
    return create_async_engine(
        url or settings.database_url,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        pool_pre_ping=True,
        connect_args=connect_args,
    )


def init_engine(settings: Settings | None = None, *, url: str | None = None) -> AsyncEngine:
    """Create the process-wide engine (idempotent). Call from app/worker startup."""
    global _engine, _sessionmaker
    if _engine is None:
        _engine = create_engine(settings, url=url)
        _sessionmaker = async_sessionmaker(
            _engine, expire_on_commit=False, sync_session_class=TenantScopedSession
        )
    return _engine


async def dispose_engine() -> None:
    global _engine, _sessionmaker
    if _engine is not None:
        await _engine.dispose()
    _engine, _sessionmaker = None, None


def _maker() -> async_sessionmaker[AsyncSession]:
    if _sessionmaker is None:
        init_engine()
    assert _sessionmaker is not None
    return _sessionmaker


@asynccontextmanager
async def tenant_session(tenant_id: uuid.UUID) -> AsyncIterator[AsyncSession]:
    """Session whose every transaction is scoped to `tenant_id` by RLS."""
    async with _maker()() as session:
        session.sync_session.info[TENANT_KEY] = tenant_id
        yield session


@asynccontextmanager
async def unscoped_session() -> AsyncIterator[AsyncSession]:
    """Session with no tenant: only non-tenant tables (e.g. `users`) are visible."""
    async with _maker()() as session:
        yield session


async def ping() -> bool:
    async with unscoped_session() as session:
        value: int = (await session.execute(text("SELECT 1"))).scalar_one()
        return value == 1
