"""
Tenant isolation suite (CI gate). Runs against real Postgres as raas_app, so it exercises the
actual RLS policies, grants and the session listener rather than application-level filtering.
"""

from __future__ import annotations

import uuid

import psycopg
import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError, ProgrammingError

from conftest import ops_url
from raas_core import db
from raas_core.jobs import AlreadyEnqueuedError, Queue, enqueue
from raas_core.models import AuditEvent, Group, Tenant

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("db_engine")]


async def _make_tenant(name: str) -> uuid.UUID:
    tenant_id = uuid.uuid4()
    async with db.tenant_session(tenant_id) as session:
        session.add(Tenant(id=tenant_id, slug=f"{name}-{tenant_id.hex[:8]}", name=name))
        await session.flush()
        session.add(Group(tenant_id=tenant_id, name="security"))
        session.add(AuditEvent(tenant_id=tenant_id, action="tenant.created"))
        await session.commit()
    return tenant_id


async def test_each_tenant_sees_only_its_own_rows() -> None:
    a, b = await _make_tenant("alpha"), await _make_tenant("bravo")
    async with db.tenant_session(a) as session:
        tenants = (await session.execute(select(Tenant.id))).scalars().all()
        groups = (await session.execute(select(Group.tenant_id))).scalars().all()
    assert tenants == [a]
    assert set(groups) == {a}
    async with db.tenant_session(b) as session:
        assert (await session.execute(select(Tenant.id))).scalars().all() == [b]


async def test_unscoped_sessions_see_no_tenant_rows() -> None:
    await _make_tenant("charlie")
    async with db.unscoped_session() as session:
        assert (await session.execute(select(func.count()).select_from(Tenant))).scalar_one() == 0
        assert (
            await session.execute(select(func.count()).select_from(AuditEvent))
        ).scalar_one() == 0


async def test_writing_another_tenants_row_is_rejected() -> None:
    a, b = await _make_tenant("delta"), await _make_tenant("echo")
    async with db.tenant_session(a) as session:
        session.add(Group(tenant_id=b, name="smuggled"))
        with pytest.raises(ProgrammingError, match="row-level security"):
            await session.commit()


async def test_tenant_setting_does_not_leak_across_pooled_transactions() -> None:
    a = await _make_tenant("foxtrot")
    async with db.tenant_session(a) as session:
        assert (await session.execute(select(func.count()).select_from(Tenant))).scalar_one() == 1
        await session.commit()
    # The same pooled connection is reused here; the GUC must not carry over.
    for _ in range(3):
        async with db.unscoped_session() as session:
            setting = (
                await session.execute(text("SELECT current_setting('app.tenant_id', true)"))
            ).scalar()
            assert setting in ("", None)
            assert (
                await session.execute(select(func.count()).select_from(Tenant))
            ).scalar_one() == 0


async def test_audit_events_are_append_only_for_the_app_role() -> None:
    a = await _make_tenant("golf")
    async with db.tenant_session(a) as session:
        with pytest.raises(DBAPIError, match="permission denied"):
            await session.execute(text("UPDATE audit_events SET action = 'tampered'"))
    async with db.tenant_session(a) as session:
        with pytest.raises(DBAPIError, match="permission denied"):
            await session.execute(text("DELETE FROM audit_events"))


async def test_ops_role_reaches_all_tenants_through_explicit_policy() -> None:
    a, b = await _make_tenant("hotel"), await _make_tenant("india")
    async with await psycopg.AsyncConnection.connect(ops_url().replace("+psycopg", "")) as conn:
        rows = await (
            await conn.execute("SELECT id FROM tenants WHERE id = ANY(%s)", ([a, b],))
        ).fetchall()
    assert {r[0] for r in rows} == {a, b}


async def test_jobs_are_enqueued_only_when_the_business_write_commits() -> None:
    a = await _make_tenant("juliet")
    marker = uuid.uuid4().hex

    async with db.tenant_session(a) as session:
        await enqueue(
            session, "tests.marker", queue=Queue.MAINTENANCE, tenant_id=a, args={"m": marker}
        )
        await session.rollback()

    async with db.tenant_session(a) as session:
        job_id = await enqueue(
            session, "tests.marker", queue=Queue.MAINTENANCE, tenant_id=a, args={"m": marker}
        )
        await session.commit()

    async with db.unscoped_session() as session:
        rows = (
            await session.execute(
                text("SELECT id, args->>'tenant_id' FROM procrastinate_jobs WHERE args->>'m' = :m"),
                {"m": marker},
            )
        ).all()
    assert [(r[0], r[1]) for r in rows] == [(job_id, str(a))]


async def test_queueing_lock_prevents_duplicate_jobs() -> None:
    a = await _make_tenant("kilo")
    lock = f"question:{uuid.uuid4()}"
    async with db.tenant_session(a) as session:
        await enqueue(
            session,
            "maintenance.tenant_probe",
            queue=Queue.MAINTENANCE,
            tenant_id=a,
            queueing_lock=lock,
        )
        with pytest.raises(AlreadyEnqueuedError):
            await enqueue(
                session,
                "maintenance.tenant_probe",
                queue=Queue.MAINTENANCE,
                tenant_id=a,
                queueing_lock=lock,
            )
        # The savepoint keeps the outer transaction usable after the duplicate is rejected.
        await session.commit()
