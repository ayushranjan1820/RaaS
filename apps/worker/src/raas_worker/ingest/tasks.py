"""
Ingest queue tasks (file-worker). Task names are the contract with the API's documents router.

Retry policy: `IngestError` (corrupt file, nothing extractable, ...) marks the document failed
at once. Anything else (scan pending, scanner/embedding/Qdrant outage, a bug) is retried with
exponential back-off; when the last attempt fails the document is marked failed too, so no
document stays in a transient status forever.
"""

from __future__ import annotations

import logging
import uuid

from procrastinate import JobContext, RetryStrategy

from raas_core.embeddings import embedder
from raas_core.jobs import Queue, app
from raas_core.retrieval.vectorstore import VectorStore, vector_store
from raas_core.storage import blob_store
from raas_worker.ingest import pipeline
from raas_worker.ingest.scanning import create_scanner

log = logging.getLogger(__name__)

# 8 retries at 2^n seconds: ~8.5 minutes of back-off, enough for a Defender verdict.
MAX_RETRIES = 8
RETRY = RetryStrategy(max_attempts=MAX_RETRIES, exponential_wait=2)


async def _vectors() -> VectorStore:
    return await vector_store().ready()


async def deps() -> pipeline.IngestDeps:
    store = blob_store()
    return pipeline.IngestDeps(
        store=store,
        scanner=create_scanner(store),
        embedder=embedder(),
        vectors=await _vectors(),
    )


def _final_attempt(context: JobContext) -> bool:
    return context.job.attempts >= MAX_RETRIES


@app.task(name="ingest.process_document", queue=Queue.INGEST.value, pass_context=True, retry=RETRY)
async def process_document(context: JobContext, tenant_id: str, document_id: str) -> str:
    tenant, document = uuid.UUID(tenant_id), uuid.UUID(document_id)
    try:
        return await pipeline.process_document(await deps(), tenant, document)
    except pipeline.IngestError as exc:
        await pipeline.mark_failed(tenant, document, str(exc))
        log.info("document=%s failed: %s", document, exc)
        return "failed"
    except Exception as exc:
        if _final_attempt(context):
            await pipeline.mark_failed(
                tenant, document, "Processing failed repeatedly. Re-upload or contact support."
            )
        log.warning("document=%s attempt=%s error=%r", document, context.job.attempts, exc)
        raise


@app.task(name="ingest.sync_document_payload", queue=Queue.INGEST.value, retry=RETRY)
async def sync_document_payload(tenant_id: str, document_id: str) -> bool:
    return await pipeline.sync_document_payload(
        await _vectors(), uuid.UUID(tenant_id), uuid.UUID(document_id)
    )


@app.task(name="ingest.delete_document", queue=Queue.INGEST.value, retry=RETRY)
async def delete_document(tenant_id: str, document_id: str) -> None:
    await pipeline.delete_document(
        blob_store(), await _vectors(), uuid.UUID(tenant_id), uuid.UUID(document_id)
    )
