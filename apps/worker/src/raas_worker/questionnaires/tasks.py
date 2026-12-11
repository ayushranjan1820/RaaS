"""
Questionnaire file tasks on the ingest queue (file-worker: it handles untrusted files).
Task names are the contract with the API's questionnaires router.
"""

from __future__ import annotations

import logging
import uuid

from procrastinate import JobContext, RetryStrategy

from raas_core.jobs import Queue, app
from raas_core.storage import blob_store
from raas_worker.ingest.scanning import create_scanner
from raas_worker.questionnaires import analyze as analyzing

log = logging.getLogger(__name__)

MAX_RETRIES = 8
RETRY = RetryStrategy(max_attempts=MAX_RETRIES, exponential_wait=2)


@app.task(name="questionnaire.analyze", queue=Queue.INGEST.value, pass_context=True, retry=RETRY)
async def analyze(context: JobContext, tenant_id: str, questionnaire_id: str) -> str:
    tenant, questionnaire = uuid.UUID(tenant_id), uuid.UUID(questionnaire_id)
    store = blob_store()
    try:
        return await analyzing.analyze(store, create_scanner(store), tenant, questionnaire)
    except analyzing.AnalyzeError as exc:
        await analyzing.mark_failed(tenant, questionnaire, str(exc))
        log.info("questionnaire=%s failed: %s", questionnaire, exc)
        return "failed"
    except Exception as exc:
        if context.job.attempts >= MAX_RETRIES:
            await analyzing.mark_failed(
                tenant, questionnaire, "Analysis failed repeatedly. Re-upload or contact support."
            )
        log.warning(
            "questionnaire=%s attempt=%s error=%r", questionnaire, context.job.attempts, exc
        )
        raise
