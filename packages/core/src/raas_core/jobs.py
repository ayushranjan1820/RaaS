"""
Background jobs (Procrastinate on Postgres).

`app` is shared by the API (to defer by name) and the worker (which registers the tasks).
`enqueue()` inserts a job **inside the caller's SQLAlchemy transaction**, so a job exists if and
only if the business write that caused it committed — no outbox, no double runs (ADR-0005).
"""

from __future__ import annotations

import json
import uuid
from enum import StrEnum
from typing import Any

from procrastinate import App, PsycopgConnector
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from raas_core.settings import get_settings


class Queue(StrEnum):
    INGEST = "ingest"
    AGENT = "agent"
    EXPORT = "export"
    MAINTENANCE = "maintenance"


app = App(
    connector=PsycopgConnector(conninfo=get_settings().psycopg_conninfo),
    import_paths=[
        "raas_worker.tasks",
        "raas_worker.ingest.tasks",
        "raas_worker.questionnaires.tasks",
        "raas_worker.agent.tasks",
        "raas_worker.export.tasks",
    ],
)


class AlreadyEnqueuedError(Exception):
    """A job with the same queueing lock is already waiting (e.g. one answer job per question)."""


# Pinned to the procrastinate schema applied by migrations; covered by an integration test.
_DEFER_SQL = text(
    """
    SELECT unnest(procrastinate_defer_jobs_v2(ARRAY[
        ROW(:queue, :task, :priority, :lock, :queueing_lock, CAST(:args AS jsonb),
            NULL::timestamptz, NULL::procrastinate_lock_mode)::procrastinate_job_to_defer_v2
    ])) AS id
    """
)


async def enqueue(
    session: AsyncSession,
    task_name: str,
    *,
    queue: Queue,
    tenant_id: uuid.UUID,
    args: dict[str, Any] | None = None,
    lock: str | None = None,
    queueing_lock: str | None = None,
    priority: int = 0,
) -> int:
    """Defer `task_name` in the current transaction. `tenant_id` is always passed to the task."""
    payload = {"tenant_id": str(tenant_id), **(args or {})}
    try:
        async with session.begin_nested():
            result = await session.execute(
                _DEFER_SQL,
                {
                    "queue": queue.value,
                    "task": task_name,
                    "priority": priority,
                    "lock": lock,
                    "queueing_lock": queueing_lock,
                    "args": json.dumps(payload),
                },
            )
            return int(result.scalar_one())
    except IntegrityError as exc:
        if queueing_lock and "procrastinate_jobs_queueing_lock_idx" in str(exc.orig):
            raise AlreadyEnqueuedError(queueing_lock) from exc
        raise
