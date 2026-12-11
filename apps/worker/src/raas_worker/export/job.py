"""
`export.questionnaire`: fill the original file with the exported answers and store the copy.

Runs on the `export` queue in the file-worker (it opens the customer's original file). The
original is never modified; the filled copy is stored under the questionnaire's prefix, so
deleting the questionnaire removes its exports too.
"""

from __future__ import annotations

import hashlib
import logging
import uuid
from datetime import UTC, datetime

from sqlalchemy import select

from raas_core.db import tenant_session
from raas_core.models import Export, Questionnaire
from raas_core.questionnaires.events import emit
from raas_core.questionnaires.export import load_rows, plan
from raas_core.storage import BlobStore, questionnaire_key
from raas_worker.export.csvfile import patch_csv
from raas_worker.export.ooxml import ExportError, patch_xlsx

log = logging.getLogger(__name__)

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


async def _finish(
    tenant_id: uuid.UUID, export_id: uuid.UUID, *, error: str | None = None, **fields: object
) -> None:
    async with tenant_session(tenant_id) as session, session.begin():
        export = (
            await session.execute(select(Export).where(Export.id == export_id).with_for_update())
        ).scalar_one()
        export.status = "failed" if error else "ready"
        export.error = error[:500] if error else None
        export.finished_at = datetime.now(UTC)
        for key, value in fields.items():
            setattr(export, key, value)
        q = (
            await session.execute(
                select(Questionnaire)
                .where(Questionnaire.id == export.questionnaire_id)
                .with_for_update()
            )
        ).scalar_one()
        if not error and q.status == "completed" and not export.include_unapproved:
            q.status = "exported"
        emit(
            session,
            tenant_id,
            q.id,
            "export_failed" if error else "export_ready",
            {"export_id": str(export_id), "error": export.error},
        )


async def run_export(store: BlobStore, tenant_id: uuid.UUID, export_id: uuid.UUID) -> str:
    async with tenant_session(tenant_id) as session, session.begin():
        export = (
            await session.execute(select(Export).where(Export.id == export_id).with_for_update())
        ).scalar_one_or_none()
        if export is None or export.status not in ("queued", "running"):
            return "skipped"
        export.status = "running"
        q = await session.get(Questionnaire, export.questionnaire_id)
        assert q is not None
        rows = await load_rows(session, q.id)
        writes, left_out = plan(rows, include_unapproved=export.include_unapproved)
        source_key, fmt, filename = q.blob_key, q.format, export.filename
        target_key = questionnaire_key(tenant_id, q.id, f"exports/{export_id}/{filename}")

    try:
        original = await store.get(source_key)
        patched = patch_csv(original, writes) if fmt == "csv" else patch_xlsx(original, writes)
    except ExportError as exc:
        await _finish(tenant_id, export_id, error=str(exc))
        return "failed"
    await store.put(
        target_key, patched.data, content_type="text/csv" if fmt == "csv" else XLSX_MIME
    )
    skipped = left_out + [
        {"ref": s.ref, "cell": s.cell, "reason": s.reason} for s in patched.skipped
    ]
    await _finish(
        tenant_id,
        export_id,
        blob_key=target_key,
        sha256=hashlib.sha256(patched.data).hexdigest(),
        size_bytes=len(patched.data),
        cells_written=patched.written,
        skipped=skipped,
    )
    log.info("export=%s written=%d skipped=%d", export_id, patched.written, len(skipped))
    return "ready"
