"""
Maintenance tasks: the tenant probe, the stalled-job watchdog and Slack review cards. Every
task receives `tenant_id` and opens its own tenant-scoped session — tasks never run unscoped
queries against tenant tables.
"""

from __future__ import annotations

import logging
import uuid

from procrastinate import JobContext, RetryStrategy
from sqlalchemy import func, select

from raas_core import review_cards, slack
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


class _SlackBusyError(Exception):
    """Slack rate-limited or was unreachable; retried with backoff."""


@app.task(
    name=review_cards.CARD_TASK,
    queue=Queue.MAINTENANCE.value,
    retry=RetryStrategy(max_attempts=5, exponential_wait=5, retry_exceptions={_SlackBusyError}),
)
async def slack_card(tenant_id: str, task_id: str) -> str:
    """Post or update a review task's Slack card (see `raas_core.review_cards`)."""
    try:
        outcome = await review_cards.sync_card(uuid.UUID(tenant_id), uuid.UUID(task_id))
    except slack.SlackError as exc:
        log.warning("slack card task=%s: %s; will retry", task_id, exc.code)
        raise _SlackBusyError(exc.code) from exc
    log.info("slack card task=%s: %s", task_id, outcome)
    return outcome
