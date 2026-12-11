"""Export-queue tasks (file-worker)."""

from __future__ import annotations

import logging
import uuid

from procrastinate import JobContext, RetryStrategy

from raas_core.jobs import Queue, app
from raas_core.storage import blob_store
from raas_worker.export import job

log = logging.getLogger(__name__)

MAX_ATTEMPTS = 5
RETRY = RetryStrategy(max_attempts=MAX_ATTEMPTS, exponential_wait=2)


@app.task(name="export.questionnaire", queue=Queue.EXPORT.value, pass_context=True, retry=RETRY)
async def export_questionnaire(context: JobContext, tenant_id: str, export_id: str) -> str:
    tenant, export = uuid.UUID(tenant_id), uuid.UUID(export_id)
    try:
        return await job.run_export(blob_store(), tenant, export)
    except Exception:
        if context.job.attempts + 1 >= MAX_ATTEMPTS:
            await job._finish(tenant, export, error="Export failed repeatedly; try again")
        log.exception("export=%s attempt=%s failed", export, context.job.attempts)
        raise
