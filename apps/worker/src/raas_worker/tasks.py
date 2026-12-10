"""
Task registry. Phase 0 ships the maintenance tasks that prove the wiring end to end; ingest,
agent and export tasks arrive with Phases 1-2. Every task receives `tenant_id` and opens its own
tenant-scoped session — tasks never run unscoped queries against tenant tables.
"""

from __future__ import annotations

import logging
import uuid

from procrastinate import JobContext, RetryStrategy
from sqlalchemy import func, select

from raas_core.db import tenant_session
from raas_core.jobs import Queue, app
from raas_core.models import AuditEvent

log = logging.getLogger(__name__)


@app.task(
    name="maintenance.tenant_probe",
    queue=Queue.MAINTENANCE.value,
    pass_context=True,
    retry=RetryStrategy(max_attempts=3, exponential_wait=2),
)
async def tenant_probe(context: JobContext, tenant_id: str) -> int:
    """Counts the tenant's audit events through RLS — a smoke test for worker → DB → RLS."""
    async with tenant_session(uuid.UUID(tenant_id)) as session:
        count = (await session.execute(select(func.count()).select_from(AuditEvent))).scalar_one()
    log.info("tenant_probe job=%s tenant=%s audit_events=%s", context.job.id, tenant_id, count)
    return int(count)


@app.periodic(cron="*/5 * * * *", periodic_id="watchdog")
@app.task(name="maintenance.watchdog", queue=Queue.MAINTENANCE.value, queueing_lock="watchdog")
async def watchdog(timestamp: int) -> None:
    """Retries jobs whose worker stopped heartbeating (crash, OOM, node drain)."""
    stalled = await app.job_manager.get_stalled_jobs()
    for job in stalled:
        log.warning("watchdog: retrying stalled job id=%s task=%s", job.id, job.task_name)
        await app.job_manager.retry_job(job)
